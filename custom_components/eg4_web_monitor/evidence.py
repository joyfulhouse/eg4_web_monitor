"""One evidence bundle for bug reports, built only from state already in memory.

Several open reports need the same handful of facts, and each thread used to
ask for them one at a time: the raw register words a local poll returned and
when, which reader (local or cloud) last supplied each setting and whether the
two representations of one register disagree, when parameters were last
refreshed, what the daily-energy dip guard did around an outage or midnight,
which parallel-group members were reporting, and whether another config entry
claims the same device.

:func:`build_evidence` collects those facts. It never reads from a device or
the portal: every value comes from coordinator state the integration already
holds, so capturing evidence cannot change device state, compete for a local
bus or spend a cloud request. It returns the bundle unredacted, split into a
structured part and the raw register words; ``diagnostics.py`` redacts the
structured part with the same pipeline as the diagnostics download and
scrubs the raw words separately (:func:`scrub_register_words`).

What the bundle cannot show, by construction:

- Raw words exist only for local endpoints whose bus owner publishes complete
  snapshots (``bus_owner.eligible``). Cloud-only entries have no register
  words, only the portal's named parameters.
- A frame's wall-clock time is derived from its monotonic age at capture
  time, so it is approximate to the poll's duration.
- The guard trace records publication phase changes since the entry was last
  loaded; a reload or restart clears it.
- Transport timing (:func:`transport_timing_section`) is cumulative since the
  endpoint owner and raw transport were created. It says where time went on
  average and at worst, never which operation was slow at a given moment.
  Admission waits are per physical endpoint gate, so capabilities sharing a
  gate report the same counters under the same ``endpoint`` label. Waits
  outside the gate (the per-serial parameter refresh lock, pylxpweb's
  parameter cache lock) are not in it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta
import time
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import CONF_CONNECTION_TYPE, CONF_PLANT_ID, CONNECTION_TYPE_HTTP, DOMAIN
from .entry_overlap import local_claims, station_claims

if TYPE_CHECKING:
    from .coordinator import EG4DataUpdateCoordinator

EVIDENCE_SCHEMA = "eg4_web_monitor.evidence/1"

# Device-dict keys copied verbatim into the per-device identity section.
_DEVICE_IDENTITY_KEYS = (
    "type",
    "model",
    "features",
    "error",
    "cloud_runtime_lost",
    "energy_sample_times",
    "energy_evidence",
)
_SENSOR_IDENTITY_KEYS = ("firmware_version", "device_type_code", "inverter_family")
_GROUP_KEYS = (
    "first_device_serial",
    "member_serials",
    "member_count",
    "available_member_count",
    "has_lost_member",
)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def _device_section(devices: Mapping[str, Any]) -> dict[str, Any]:
    """Identity, acquisition lineage and lost-cloud flags per device."""
    section: dict[str, Any] = {}
    for serial, device in devices.items():
        if not isinstance(device, Mapping):
            continue
        record = {key: device[key] for key in _DEVICE_IDENTITY_KEYS if key in device}
        sensors = device.get("sensors")
        if isinstance(sensors, Mapping):
            record["identity_sensors"] = {
                key: sensors[key] for key in _SENSOR_IDENTITY_KEYS if key in sensors
            }
        section[str(serial)] = record
    return section


def _group_section(devices: Mapping[str, Any]) -> dict[str, Any]:
    """Membership and withheld counters for every parallel group (#619)."""
    section: dict[str, Any] = {}
    for key, device in devices.items():
        if not isinstance(device, Mapping) or device.get("type") != "parallel_group":
            continue
        record: dict[str, Any] = {name: device.get(name) for name in _GROUP_KEYS}
        sensors = device.get("sensors")
        if isinstance(sensors, Mapping):
            record["withheld_sensors"] = sorted(
                str(name) for name, value in sensors.items() if value is None
            )
            record["reported_sensor_count"] = sum(
                1 for value in sensors.values() if value is not None
            )
        section[str(key)] = record
    return section


def _parameter_section(
    coordinator: EG4DataUpdateCoordinator, parameters: Mapping[str, Any]
) -> dict[str, Any]:
    """Last read result, per-key source, and local/cloud pairs per register."""
    section: dict[str, Any] = {}
    for serial, values in parameters.items():
        if not isinstance(values, Mapping):
            continue
        record: dict[str, Any] = {"key_count": len(values)}
        freshness = coordinator.parameter_freshness(str(serial))
        if freshness is None:
            # Older pylxpweb, no read yet, or the published dict was replaced
            # outside the library: no per-key source can be stated.
            record["freshness"] = None
            record["keys"] = {
                str(key): {"value": values[key], "source": None, "current": None}
                for key in sorted(values, key=str)
            }
            section[str(serial)] = record
            continue
        last = freshness.last_read
        record["freshness"] = {
            "generation": last.generation,
            "source": last.source,
            "complete": last.complete,
            "acquired_at": last.acquired_at,
            "failed_ranges": list(last.failed_ranges),
            "write_during_read": last.write_during_read,
            "registers_refreshed": len(last.registers),
            "keys_returned": len(last.keys),
        }
        keys: dict[str, Any] = {}
        by_register: dict[int, dict[str, dict[str, Any]]] = {}
        for key in sorted(str(name) for name in values):
            observation = freshness.observation(key)
            if observation is None:
                keys[key] = {"value": values.get(key), "source": None, "current": False}
                continue
            current = freshness.is_current(key)
            keys[key] = {
                "value": values.get(key),
                "source": observation.source,
                "generation": observation.generation,
                "register": observation.register,
                "current": current,
            }
            if observation.register is not None:
                by_register.setdefault(observation.register, {}).setdefault(
                    observation.source, {}
                )[key] = {"value": values.get(key), "current": current}
        record["keys"] = keys
        # A register present in both spellings is the portal-vs-local pair a
        # HYBRID report needs (#724): which one is current, and do they agree.
        record["source_pairs"] = {
            str(register): sources
            for register, sources in sorted(by_register.items())
            if len(sources) > 1
        }
        section[str(serial)] = record
    return section


def _refresh_section(coordinator: EG4DataUpdateCoordinator) -> dict[str, Any]:
    interval = getattr(coordinator, "_parameter_refresh_interval", None)
    return {
        "last_parameter_refresh": _iso(
            getattr(coordinator, "_last_parameter_refresh", None)
        ),
        "last_parameter_attempt": _iso(
            getattr(coordinator, "_last_parameter_attempt", None)
        ),
        "parameter_refresh_interval_seconds": interval.total_seconds()
        if isinstance(interval, timedelta)
        else None,
        "retry_pending": sorted(
            str(serial) for serial in getattr(coordinator, "_param_retry_pending", ())
        ),
        "last_update_success": coordinator.last_update_success,
    }


def _raw_frames(
    coordinator: EG4DataUpdateCoordinator,
    monotonic_now: float,
    captured: datetime,
    alias: Callable[[str], str | None],
) -> tuple[dict[str, Any], dict[str, list[list[int]]]]:
    """Latest complete raw frame per local endpoint, words held apart.

    Returns ``(section, words)``: the section carries frame identity, age and
    block layout; ``words[serial][i]`` holds block ``i``'s register words so
    the caller can scrub them without running them through serial aliasing,
    which would rewrite a word that happens to equal a numeric plant id.
    Endpoint keys (host/port) are deliberately omitted, and an endpoint whose
    serial has no alias is keyed by position instead of by serial.
    """
    section: dict[str, Any] = {}
    words: dict[str, list[list[int]]] = {}
    for index, capability in enumerate(
        sorted(
            getattr(coordinator, "_bus_capabilities", ()),
            key=lambda item: str(getattr(item, "serial", "")),
        ),
        start=1,
    ):
        serial = alias(str(getattr(capability, "serial", ""))) or f"endpoint_{index}"
        try:
            frame = capability.latest_complete_snapshot
            metrics = capability.snapshot_metrics(monotonic_now=monotonic_now)
        except Exception:  # noqa: BLE001 - a closed capability must not abort capture
            section[serial] = {"available": False, "reason": "capability_closed"}
            continue
        record: dict[str, Any] = {
            "available": frame is not None,
            "fresh": metrics.fresh,
            "age_seconds": metrics.age_seconds,
            "suppressed_incomplete": metrics.suppressed_incomplete,
            "observer_failures": metrics.observer_failures,
        }
        if frame is None:
            record["reason"] = (
                "snapshots_disabled"
                if not coordinator._bus_owner_eligibility.eligible
                else "no_complete_refresh_yet"
            )
            section[serial] = record
            continue
        age = max(0.0, monotonic_now - frame.acquired_monotonic_end)
        record.update(
            {
                "generation": frame.generation,
                "poll_cycle": frame.poll_cycle,
                "acquired_approx": captured - timedelta(seconds=age),
                "acquisition_seconds": frame.acquired_monotonic_end
                - frame.acquired_monotonic_start,
                "blocks": [
                    {
                        "register_space": str(block.register_space.value)
                        if hasattr(block.register_space, "value")
                        else str(block.register_space),
                        "unit": block.unit,
                        "start_address": block.start_address,
                        "count": block.count,
                    }
                    for block in frame.blocks
                ],
            }
        )
        words[serial] = [list(block.words) for block in frame.blocks]
        section[serial] = record
    return section, words


def _duration(stats: Any) -> dict[str, Any]:
    """One pylxpweb ``DurationStats`` as plain numbers."""
    return {
        "count": stats.count,
        "total_seconds": stats.total_seconds,
        "mean_seconds": stats.mean_seconds,
        "max_seconds": stats.max_seconds,
        "last_seconds": stats.last_seconds,
    }


_ADMISSION_CLASSES = ("write", "poll", "ordinary")
_TRANSPORT_TIMING_FIELDS = (
    "operation_wait",
    "operation_hold",
    "frame_round_trip",
    "frame_failure",
)


def transport_timing_section(
    coordinator: EG4DataUpdateCoordinator, alias: Callable[[str], str | None]
) -> dict[str, Any]:
    """Endpoint admission waits by class and raw transport timing (#794).

    Read from in-memory counters only. ``admission`` is the endpoint gate's
    wait before a turn was granted, by class (``write``: writes, control
    transactions and control readbacks; ``poll``: background reads;
    ``ordinary``: the rest), split into turns ``admitted`` and waits that
    ``expired`` at the admission deadline. ``transport`` is pylxpweb's own
    counters for the raw transport (#350): lock wait and hold per operation,
    and per-frame round trips and failures; ``None`` when the transport has
    none. ``endpoint`` is a positional label, equal for capabilities that share
    one physical endpoint gate; the host and port are never included.

    Every value is a plain number, so the caller attaches this outside
    serial/plant aliasing (a count equal to a numeric plant id must not be
    rewritten). Keys follow :func:`_raw_frames`: the serial's alias, or the
    capability's position when it has none.
    """
    section: dict[str, Any] = {}
    endpoints: dict[int, str] = {}
    for index, capability in enumerate(
        sorted(
            getattr(coordinator, "_bus_capabilities", ()),
            key=lambda item: str(getattr(item, "serial", "")),
        ),
        start=1,
    ):
        key = alias(str(getattr(capability, "serial", ""))) or f"endpoint_{index}"
        try:
            identity = capability.status.owner_identity
            admission = capability.admission_timing
            transport = capability.transport_timing
        except Exception:  # noqa: BLE001 - a closed capability must not abort capture
            section[key] = {"available": False, "reason": "capability_closed"}
            continue
        endpoint = endpoints.setdefault(identity, f"endpoint_{len(endpoints) + 1}")
        section[key] = {
            "available": True,
            "endpoint": endpoint,
            "admission": {
                name: {
                    "admitted": _duration(getattr(admission, name).admitted),
                    "expired": _duration(getattr(admission, name).expired),
                }
                for name in _ADMISSION_CLASSES
            },
            "transport": None
            if transport is None
            else {
                name: _duration(getattr(transport, name))
                for name in _TRANSPORT_TIMING_FIELDS
            },
        }
    return section


def _overlap_section(
    hass: HomeAssistant, entry: ConfigEntry, own_serials: Iterable[str]
) -> dict[str, Any]:
    """Which other enabled entries claim this entry's devices (#730).

    Other entries are labelled by position and connection type only; their
    titles and IDs are not evidence and may be personal.
    """
    own = {serial.upper() for serial in own_serials}
    claims: dict[str, list[str]] = {}
    others = [
        other
        for other in hass.config_entries.async_entries(
            DOMAIN, include_ignore=False, include_disabled=False
        )
        if other.entry_id != entry.entry_id
    ]
    for index, other in enumerate(others, start=1):
        mode = other.data.get(CONF_CONNECTION_TYPE, CONNECTION_TYPE_HTTP)
        serials = local_claims(other, mode)
        plant = other.data.get(CONF_PLANT_ID)
        if plant is not None:
            serials |= station_claims(other, str(plant)) or set()
        label = f"other_entry_{index} ({mode}, {other.state.value})"
        for serial in sorted(serials & own):
            claims.setdefault(serial, []).append(label)
    return {
        "other_enabled_entries": len(others),
        "loaded_other_entries": sum(
            1 for other in others if other.state is ConfigEntryState.LOADED
        ),
        "shared_devices": claims,
    }


def _trace(
    events: Iterable[tuple[str, dict[str, Any]]], alias: Callable[[str], str | None]
) -> list[dict[str, Any]]:
    # A device that has since left the inventory has no alias: report None
    # rather than its serial (same rule as the diagnostics expirations list).
    return [{**event, "device": alias(serial)} for serial, event in events]


def build_evidence(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: EG4DataUpdateCoordinator,
    alias: Callable[[str], str | None],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, list[list[int]]]]:
    """Build the bundle, the raw register section and its words, separately.

    ``alias`` maps a serial to its diagnostics alias, or None when it has
    none; it is applied to fields the redaction pass cannot recognise (trace
    and endpoint keys). The raw register section is returned outside the
    bundle because it must NOT go through serial/plant aliasing: its block
    metadata and words are plain integers, and integer aliasing would rewrite
    any that equal a numeric plant id. It holds no identifier other than its
    (already aliased) keys. The caller must redact the bundle and scrub the
    words before anything leaves Home Assistant
    (``diagnostics._redacted_evidence``).
    """
    captured = dt_util.utcnow()
    monotonic_now = time.monotonic()
    data = coordinator.data or {}
    devices = data.get("devices") or {}
    parameters = data.get("parameters") or {}
    raw_section, words = _raw_frames(coordinator, monotonic_now, captured, alias)
    bundle: dict[str, Any] = {
        "schema": EVIDENCE_SCHEMA,
        "clock": {
            "captured_at": captured,
            "captured_at_local": dt_util.as_local(captured),
            "time_zone": hass.config.time_zone,
        },
        "connection_type": coordinator.connection_type,
        "devices": _device_section(devices),
        "parallel_groups": _group_section(devices),
        "parameter_refresh": _refresh_section(coordinator),
        "parameters": _parameter_section(coordinator, parameters),
        "daily_guard": {
            "trace": _trace(getattr(coordinator, "daily_guard_trace", ()), alias),
            "expirations": _trace(coordinator.daily_guard_expirations, alias),
        },
        "entry_overlap": _overlap_section(hass, entry, devices),
    }
    return bundle, raw_section, words


# A serial fragment at a frame edge shorter than this is not treated as a
# serial: two bytes would match ordinary register values constantly.
_MIN_EDGE_BYTES = 4


def _serial_byte_patterns(serials: Iterable[str]) -> list[bytes]:
    patterns: list[bytes] = []
    for serial in serials:
        try:
            encoded = serial.encode("ascii")
        except UnicodeEncodeError:
            continue
        patterns.extend({encoded, encoded.upper(), encoded.lower()})
    return patterns


def scrub_register_words(
    layout: list[dict[str, Any]], words: list[list[int]], serials: Iterable[str]
) -> tuple[list[list[int | None]], int]:
    """Blank every word that carries part of a known serial as ASCII.

    Inverters store their own serial (and battery modules theirs) as ASCII in
    register words, in either byte order. Contiguous blocks of one register
    space are joined before matching so a serial split across a block
    boundary is still found, and a serial cut off by the edge of a run (only
    its head or tail captured, at least ``_MIN_EDGE_BYTES`` bytes) is blanked
    too. ``layout`` must be the unredacted block layout. Returns the scrubbed
    words and how many were blanked.
    """
    patterns = _serial_byte_patterns(serials)
    scrubbed: list[list[int | None]] = [list(block) for block in words]
    if not patterns:
        return scrubbed, 0
    # Group block indexes into runs of contiguous addresses per space/unit.
    order = sorted(
        range(len(layout)),
        key=lambda i: (
            layout[i]["register_space"],
            layout[i]["unit"],
            layout[i]["start_address"],
        ),
    )
    runs: list[list[int]] = []
    for index in order:
        block = layout[index]
        if runs:
            prev = layout[runs[-1][-1]]
            if (
                prev["register_space"] == block["register_space"]
                and prev["unit"] == block["unit"]
                and prev["start_address"] + prev["count"] == block["start_address"]
            ):
                runs[-1].append(index)
                continue
        runs.append([index])
    blanked = 0
    for run in runs:
        positions = [(i, j) for i in run for j in range(len(words[i]))]
        values = [words[i][j] for i, j in positions]
        for byteorder in ("big", "little"):
            stream = b"".join(value.to_bytes(2, byteorder) for value in values)
            spans: list[tuple[int, int]] = []
            for pattern in patterns:
                start = stream.find(pattern)
                while start != -1:
                    spans.append((start, start + len(pattern)))
                    start = stream.find(pattern, start + 1)
                # A serial cut off by the run's edges: its tail at the start
                # or its head at the end, down to _MIN_EDGE_BYTES.
                for size in range(len(pattern) - 1, _MIN_EDGE_BYTES - 1, -1):
                    if stream.startswith(pattern[-size:]):
                        spans.append((0, size))
                        break
                for size in range(len(pattern) - 1, _MIN_EDGE_BYTES - 1, -1):
                    if stream.endswith(pattern[:size]):
                        spans.append((len(stream) - size, len(stream)))
                        break
            # A run lying entirely inside one serial (no edge has 4+ bytes of
            # head or tail, e.g. the middle words only).
            if len(stream) >= _MIN_EDGE_BYTES and any(
                stream in pattern for pattern in patterns
            ):
                spans.append((0, len(stream)))
            for begin, end in spans:
                for word in range(begin // 2, (end - 1) // 2 + 1):
                    i, j = positions[word]
                    if scrubbed[i][j] is not None:
                        scrubbed[i][j] = None
                        blanked += 1
    return scrubbed, blanked
