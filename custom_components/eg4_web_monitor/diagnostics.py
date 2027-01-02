"""Diagnostics support for the EG4 Web Monitor integration.

Settings -> Devices & Services -> EG4 Web Monitor -> Download diagnostics.

The download exists so a bug report can show exactly what the cloud or the
local transport returned, without a round-trip asking the reporter to capture
it by hand. Credentials, hosts, the plant name/title and station location
fields are redacted outright; device, dongle and battery serial numbers are
replaced with aliases (``SN_1``, ``SN_2``, ...) everywhere they appear — as
dict keys, as values, and embedded inside longer strings such as unique IDs —
and the plant id likewise becomes ``PLANT_1``, so the structure stays
correlatable across the whole dump without exposing identifying values.
Aliases are deterministic for a given inventory but may renumber if devices
are added or removed between downloads.
"""

from __future__ import annotations

from datetime import datetime
from importlib.metadata import PackageNotFoundError, version
import json
import logging
import re
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import (
    CONF_DONGLE_HOST,
    CONF_MODBUS_HOST,
    CONF_PLANT_ID,
    CONF_PLANT_NAME,
)
from .coordinator import EG4DataUpdateCoordinator
from .battery_bus import BatteryBusCoordinator
from .evidence import EVIDENCE_SCHEMA, build_evidence, scrub_register_words
from .model_selection import presentation, selections

_LOGGER = logging.getLogger(__name__)

TO_REDACT = {
    "username",
    "password",
    CONF_PLANT_NAME,
    CONF_MODBUS_HOST,
    CONF_DONGLE_HOST,
    "host",
    "transport_host",
    "serial_port",
    # Station/location fields (HA treats location and personal data as
    # sensitive diagnostics content); nested occurrences are covered because
    # async_redact_data walks the whole tree.
    "name",
    "address",
    "phone",
    "latitude",
    "longitude",
    "lat",
    "lng",
    "country",
    "city",
}

# The default portal URLs are public knowledge and useful evidence; anything
# else (a proxy, an internal hostname) is the reporter's private topology.
_PUBLIC_BASE_URLS = {
    "https://monitor.eg4electronics.com",
    "https://us.luxpowertek.com",
    "https://eu.luxpowertek.com",
}

# Config-entry keys whose values are device serials and must join the alias
# map before the entry data is dumped.
_SERIAL_ENTRY_KEYS = ("inverter_serial", "dongle_serial")

# A shorter string is more likely to be a coincidental substring than a
# serial; real EG4/dongle/battery serials are 10+ characters.
_MIN_SERIAL_LEN = 4


def _walk_serials(obj: Any, serials: set[str]) -> None:
    """Recursively collect serial-shaped values from the data tree.

    Two sources beyond the top-level device keys: any dict stored under a
    ``batteries`` key is keyed by battery serial (serial-first identity,
    #252), and any value whose key mentions ``serial`` or is ``battery_sn``
    is a serial regardless of where it sits (e.g. the
    ``battery_serial_number`` sensor value).
    """
    if isinstance(obj, dict):
        for key, value in obj.items():
            if isinstance(key, str):
                lowered = key.lower()
                if lowered == "batteries" and isinstance(value, dict):
                    serials.update(str(k) for k in value)
                if (
                    ("serial" in lowered or lowered == "battery_sn")
                    and isinstance(value, (str, int))
                    and not isinstance(value, bool)
                ):
                    serials.add(str(value))
            _walk_serials(value, serials)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _walk_serials(item, serials)


def _collect_serials(
    coordinator: EG4DataUpdateCoordinator | BatteryBusCoordinator | None,
    entry: ConfigEntry,
) -> list[str]:
    """Collect every device serial the dump could contain, deterministically.

    Device dict keys are the authoritative inventory; the recursive walk adds
    battery serials (both as ``batteries`` dict keys and as serial-valued
    fields anywhere in the tree); entry data can add local device serials
    that predate a successful poll. Sorted so aliasing is deterministic for
    a given inventory.
    """
    serials: set[str] = set()
    if isinstance(coordinator, EG4DataUpdateCoordinator):
        serials.update(str(key) for key in (coordinator.data or {}).get("devices", {}))
    if coordinator is not None:
        _walk_serials(coordinator.data or {}, serials)

    entry_data = entry.data
    _walk_serials(dict(entry_data), serials)
    _walk_serials(dict(entry.options), serials)
    serials.update(selections(entry))
    for key in _SERIAL_ENTRY_KEYS:
        value = entry_data.get(key)
        if value:
            serials.add(str(value))
    for transport in entry_data.get("local_transports", []) or []:
        if isinstance(transport, dict):
            for key in _SERIAL_ENTRY_KEYS:
                value = transport.get(key)
                if value:
                    serials.add(str(value))

    # A too-short "serial" (or an empty one) would corrupt the dump through
    # coincidental substring hits; drop them rather than alias them.
    serials = {s for s in serials if len(s) >= _MIN_SERIAL_LEN}

    # Longest first, so a serial that happens to contain another as a
    # substring is replaced before its fragment can be.
    return sorted(serials, key=lambda s: (-len(s), s))


def _build_alias_pattern(aliases: dict[str, str]) -> re.Pattern[str] | None:
    """Compile one case-insensitive pattern over all serials, longest first.

    A purely numeric serial (or the plant id) gets digit-boundary guards so
    it only matches where it is not part of a longer number — otherwise an
    energy reading that happens to contain the plant id as a substring would
    be corrupted by the replacement.
    """
    if not aliases:
        return None
    parts = []
    for serial in aliases:
        escaped = re.escape(serial)
        if serial.isdigit():
            escaped = rf"(?<!\d){escaped}(?!\d)"
        parts.append(escaped)
    return re.compile("|".join(parts), re.IGNORECASE)


def _alias_serials(
    obj: Any, aliases: dict[str, str], pattern: re.Pattern[str] | None
) -> Any:
    """Recursively replace serials in keys, values and embedded strings.

    Matching is case-insensitive (letter-bearing dongle/battery serials can
    appear lowercased in derived strings such as entity IDs); the longest
    serial wins where one embeds another because the pattern lists serials
    longest first.
    """
    if pattern is None:
        return obj
    if isinstance(obj, dict):
        return {
            _alias_serials(key, aliases, pattern): _alias_serials(
                value, aliases, pattern
            )
            for key, value in obj.items()
        }
    if isinstance(obj, (list, tuple)):
        return [_alias_serials(item, aliases, pattern) for item in obj]
    if isinstance(obj, str):
        return pattern.sub(lambda m: aliases[m.group(0).upper()], obj)
    # An int-typed serial or plant id (the cloud returns plantId as a
    # number) would otherwise sail past the string replacement.
    if isinstance(obj, int) and not isinstance(obj, bool) and str(obj) in aliases:
        return aliases[str(obj)]
    return obj


def _jsonable(obj: Any, *, preserve_datetimes: bool = False) -> Any:
    """Reduce arbitrary values to JSON-serializable primitives.

    Unknown objects become a bounded ``<TypeName>`` placeholder rather than
    ``repr()`` — a repr can embed credentials, hosts or tokens (e.g. an
    aiohttp exception carrying the connection target), and nothing
    downstream could redact free-form repr text reliably.

    The first cleaning pass retains aware datetimes so identity substitution
    cannot corrupt them; the final pass emits their timezone-bearing ISO strings.
    """
    if isinstance(obj, datetime) and obj.utcoffset() is not None:
        return obj if preserve_datetimes else obj.isoformat()
    if isinstance(obj, dict):
        return {
            str(key): _jsonable(value, preserve_datetimes=preserve_datetimes)
            for key, value in obj.items()
        }
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [_jsonable(item, preserve_datetimes=preserve_datetimes) for item in obj]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return f"<{type(obj).__name__}>"


def _coordinator_for(
    entry: ConfigEntry,
) -> EG4DataUpdateCoordinator | BatteryBusCoordinator | None:
    candidate = getattr(entry, "runtime_data", None)
    return (
        candidate
        if isinstance(candidate, (EG4DataUpdateCoordinator, BatteryBusCoordinator))
        else None
    )


class _Redactor:
    """The single redaction pipeline shared by diagnostics and evidence."""

    def __init__(
        self,
        entry: ConfigEntry,
        coordinator: EG4DataUpdateCoordinator | BatteryBusCoordinator | None,
    ) -> None:
        self.serials = _collect_serials(coordinator, entry)
        self.aliases = {
            serial.upper(): f"SN_{index}"
            for index, serial in enumerate(self.serials, start=1)
        }
        plant_id = entry.data.get(CONF_PLANT_ID)
        if plant_id:
            self.aliases[str(plant_id).upper()] = "PLANT_1"
        self._pattern = _build_alias_pattern(self.aliases)

    def clean(self, obj: Any) -> Any:
        # Keep typed timestamps out of substring aliasing: a plant ID can
        # coincide with a year or fractional second. Ordinary strings still alias.
        return _jsonable(
            _alias_serials(
                async_redact_data(_jsonable(obj, preserve_datetimes=True), TO_REDACT),
                self.aliases,
                self._pattern,
            )
        )


def _inverter_clock(
    coordinator: EG4DataUpdateCoordinator, redactor: _Redactor
) -> dict[str, Any] | None:
    """The observe-only clock section (#728), redacted, raw readings attached.

    The observer aliases every serial it places in the section with this
    redactor's aliases, and passes its free text through ``redactor.clean``.
    The rest is identifier-free by construction, so the section skips the
    substring aliasing pass, which would rewrite a year equal to a numeric
    plant id inside its many timestamps. As a backstop, if any known serial
    still appears in the section, the shared pass runs anyway. The raw H12-H14
    words and naive inverter wall times are attached afterwards, for the same
    reason as the raw register section.
    """
    observer = getattr(coordinator, "_clock_observer", None)
    if observer is None:
        return None
    try:
        section, raw = observer.diagnostics(
            lambda serial: redactor.aliases.get(serial.upper()),
            lambda text: str(redactor.clean(text)),
        )
    except Exception as err:  # noqa: BLE001 - never cost the download
        return {"available": False, "reason": f"<{type(err).__name__}>"}
    cleaned: dict[str, Any] = _jsonable(section)
    dump = json.dumps(cleaned).upper()
    if any(serial.upper() in dump for serial in redactor.serials):
        cleaned = redactor.clean(section)
    cleaned["raw_readings"] = _jsonable(raw)
    return cleaned


def _redacted_evidence(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: EG4DataUpdateCoordinator,
    redactor: _Redactor,
) -> dict[str, Any]:
    """Redact the evidence bundle, then attach the scrubbed raw section.

    The raw register section bypasses serial/plant aliasing on purpose: its
    block metadata and words are integers, and a value equal to a numeric
    plant id would otherwise be rewritten to ``PLANT_1`` (corrupting the
    layout and the scrub that depends on it). Its keys are already aliased;
    its words are scrubbed of any known serial carried as ASCII, against the
    unredacted layout (``evidence.scrub_register_words``).
    """
    bundle, raw_section, words = build_evidence(
        hass, entry, coordinator, lambda serial: redactor.aliases.get(serial.upper())
    )
    cleaned: dict[str, Any] = redactor.clean(bundle)
    for key, block_words in words.items():
        record = raw_section.get(key)
        if not isinstance(record, dict) or "blocks" not in record:
            continue
        scrubbed, blanked = scrub_register_words(
            record["blocks"], block_words, redactor.serials
        )
        for block, values in zip(record["blocks"], scrubbed, strict=True):
            block["words"] = values
        record["words_blanked_for_serials"] = blanked
    cleaned["raw_registers"] = _jsonable(raw_section)
    cleaned["inverter_clock"] = _inverter_clock(coordinator, redactor)
    return cleaned


async def async_capture_evidence(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return the redacted evidence bundle for ``capture_evidence``."""
    coordinator = _coordinator_for(entry)
    if not isinstance(coordinator, EG4DataUpdateCoordinator):
        return {
            "schema": EVIDENCE_SCHEMA,
            "captured_at": dt_util.utcnow().isoformat(),
            "available": False,
            "reason": "battery_bus_entry"
            if isinstance(coordinator, BatteryBusCoordinator)
            else "entry_not_running",
        }
    return _redacted_evidence(hass, entry, coordinator, _Redactor(entry, coordinator))


def _master_reconstruction(coordinator: BatteryBusCoordinator) -> dict[str, Any] | None:
    """Copy the latest outcome so the download never aliases coordinator state."""
    snapshot = coordinator.master_reconstruction
    if snapshot is None:
        return None
    return {
        "outcome": snapshot["outcome"],
        "missing_units": list(snapshot["missing_units"]),
    }


def _v4_diagnostics_summary(
    coordinator: EG4DataUpdateCoordinator,
    aliases: dict[str, str],
) -> dict[str, Any]:
    """Build a redacted v4 profile, catalog & telemetry diagnostic block."""
    profiles: dict[str, dict[str, Any]] = {}
    devices = (coordinator.data or {}).get("devices") or {}
    for serial in sorted(devices):
        alias = aliases.get(serial.upper(), "SN_UNKNOWN")
        try:
            profile = coordinator.get_device_profile(serial)
        except Exception:  # noqa: BLE001
            continue
        profiles[alias] = {
            "kind": profile.kind.value,
            "family": profile.family.value if profile.family else None,
            "type_code": profile.type_code,
            "firmware_line": profile.firmware_line,
            "firmware_version": profile.firmware_version,
            "overlays": list(profile.applied_overlays),
            "has_user_override": profile.user_override is not None,
            "grid_type": profile.grid_type.value,
            "pv_string_count": profile.pv_string_count,
            "absent_fields": sorted(
                k for k, spec in profile.fields.items() if spec.absent
            ),
        }

    catalog_version = "unknown"
    catalog_svc = getattr(coordinator, "catalog_service", None)
    if catalog_svc is not None and hasattr(catalog_svc, "catalog"):
        catalog_version = str(
            getattr(catalog_svc.catalog, "catalog_version", "unknown")
        )

    telemetry = getattr(coordinator, "telemetry", None)
    telemetry_info = {
        "enabled": bool(getattr(telemetry, "enabled", False)),
        "tier": getattr(getattr(telemetry, "config", None), "tier", "off"),
    }
    return {
        "catalog_version": catalog_version,
        "telemetry": telemetry_info,
        "profiles": profiles,
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry.

    Works on a failed-setup or unloaded entry too: ``runtime_data`` is only
    assigned after the first successful refresh, and a reporter whose setup
    fails is exactly the reporter who needs to attach evidence — so the dump
    degrades to a config-only snapshot instead of raising.
    """
    try:
        pylxpweb_version = await hass.async_add_executor_job(version, "pylxpweb")
    except PackageNotFoundError:
        pylxpweb_version = "unknown"

    coordinator = _coordinator_for(entry)
    redactor = _Redactor(entry, coordinator)
    aliases = redactor.aliases
    _clean = redactor.clean

    base_url = entry.data.get("base_url")
    entry_data = dict(entry.data)
    if base_url and base_url.rstrip("/") not in _PUBLIC_BASE_URLS:
        entry_data["base_url"] = "**REDACTED**"

    result: dict[str, Any] = {
        "captured_at": dt_util.utcnow().isoformat(),
        "entry": {
            "data": _clean(entry_data),
            "options": _clean(dict(entry.options)),
        },
        "versions": {
            "pylxpweb": pylxpweb_version,
        },
    }

    if isinstance(coordinator, BatteryBusCoordinator):
        result["coordinator"] = {
            "connection_type": "battery_bus",
            "last_update_success": coordinator.last_update_success,
            "update_interval": str(coordinator.update_interval),
            "data": _clean(coordinator.data or {}),
            # Diagnostic only: the integration never attests topology_complete.
            "master_reconstruction": _master_reconstruction(coordinator),
        }
        return result

    if coordinator is None:
        result["coordinator"] = None
        return result

    result["coordinator"] = {
        "connection_type": coordinator.connection_type,
        "model_presentation": _clean(presentation(hass, entry)),
        "last_update_success": coordinator.last_update_success,
        "update_interval": str(coordinator.update_interval),
        "device_count": len((coordinator.data or {}).get("devices", {})),
        "serial_aliases": sorted(aliases.values()),
        "daily_guard_expirations": [
            {"device": aliases.get(serial.upper()), **_clean(event)}
            for serial, event in coordinator.daily_guard_expirations
        ],
        "bus_owner": {
            "eligible": coordinator._bus_owner_eligibility.eligible,
            "reason": coordinator._bus_owner_eligibility.reason.value,
            "provenance": coordinator._bus_owner_eligibility.provenance.value,
        },
        "data": _clean(coordinator.data or {}),
        "inverter_clock": _inverter_clock(coordinator, redactor),
        "v4": _v4_diagnostics_summary(coordinator, aliases),
    }
    try:
        result["evidence"] = _redacted_evidence(hass, entry, coordinator, redactor)
    except Exception as err:  # noqa: BLE001 - the download must survive evidence bugs
        # The evidence bundle is an addition; it must never cost a reporter
        # the diagnostics download that worked without it.
        _LOGGER.warning("Evidence bundle failed: %s", type(err).__name__)
        result["evidence"] = {
            "schema": EVIDENCE_SCHEMA,
            "available": False,
            "reason": f"<{type(err).__name__}>",
        }
    return result
