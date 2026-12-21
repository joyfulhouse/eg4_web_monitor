"""The capture_evidence bundle and the daily guard trace (#666, #694, #702).

The bundle is assembled from in-memory coordinator state only. These tests
pin what reporters are told it contains — raw register frames, per-setting
local/cloud provenance, guard trace, group membership, entry overlap — and
that it goes through the same redaction as the diagnostics download: serials
aliased everywhere and blanked from raw register words carried as ASCII.

The replay tests drive real sensor entities through synthetic sample
sequences (no hardware): the #666 missed-reset rollover and a #702-shaped
local outage, asserting both the published states and what the trace shows.
"""

from datetime import datetime, timedelta
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, SupportsResponse
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.util import dt as dt_util
from pylxpweb.parameter_freshness import ParameterFreshness
from pylxpweb.provenance import EnergyProvenance
from pylxpweb.transports import DurationStats, RegisterSpace, TransportTiming
from pytest_homeassistant.common import MockConfigEntry, MockEntityPlatform

from custom_components.eg4_web_monitor import async_setup
from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.diagnostics import (
    async_capture_evidence,
    async_get_config_entry_diagnostics,
)
from custom_components.eg4_web_monitor.endpoint_bus import (
    AdmissionClassTiming,
    EndpointAdmissionTiming,
)
from custom_components.eg4_web_monitor.energy_provenance import local_daily_sample_times
from custom_components.eg4_web_monitor.evidence import (
    EVIDENCE_SCHEMA,
    scrub_register_words,
)
from custom_components.eg4_web_monitor.raw_snapshot import (
    CrcValidationState,
    RawRegisterBlock,
    RawSnapshotFrame,
    SnapshotMetrics,
    SnapshotValidationState,
)
from custom_components.eg4_web_monitor.sensor import EG4InverterSensor

SERIAL = "AB12CD34EF"  # synthetic, letter-bearing
OTHER_SERIAL = "9876543210"
PLANT_ID = "4321"  # small enough to coincide with a 16-bit register word


def _ascii_words(text: str, byteorder: str) -> list[int]:
    raw = text.encode("ascii")
    return [int.from_bytes(raw[i : i + 2], byteorder) for i in range(0, len(raw), 2)]


def _frame(blocks: list[tuple[RegisterSpace, int, list[int]]]) -> RawSnapshotFrame:
    epoch = uuid4()
    return RawSnapshotFrame(
        owner_epoch=epoch,
        generation=3,
        poll_cycle=7,
        acquired_monotonic_start=100.0,
        acquired_monotonic_end=101.5,
        blocks=tuple(
            RawRegisterBlock(
                endpoint_key="tcp:192.0.2.10:502",
                unit=1,
                family_scope=None,
                firmware_scope=None,
                register_space=space,
                start_address=start,
                count=len(words),
                words=tuple(words),
                owner_epoch=epoch,
                generation=3,
                poll_cycle=7,
                acquired_monotonic_start=100.0,
                acquired_monotonic_end=101.5,
                validation_state=SnapshotValidationState.VALID,
                crc_state=CrcValidationState.NOT_APPLICABLE,
            )
            for space, start, words in blocks
        ),
    )


class _Capability:
    """Only the read-only surface the evidence builder touches."""

    def __init__(self, serial: str, frame: RawSnapshotFrame | None) -> None:
        self.serial = serial
        self.latest_complete_snapshot = frame

    async def async_shutdown(self) -> None:
        """Coordinator teardown closes tracked capabilities."""

    def begin_shutdown(self) -> None:
        """Coordinator teardown may announce shutdown first."""

    def snapshot_metrics(self, *, monotonic_now: float | None = None):
        return SnapshotMetrics(
            age_seconds=None if self.latest_complete_snapshot is None else 4.0,
            fresh=self.latest_complete_snapshot is not None,
            suppressed_incomplete=1,
            observer_failures=0,
        )


def _freshness() -> tuple[dict, ParameterFreshness]:
    """A cloud read of register 116, then a local read of the same register."""
    cloud = {"HOLD_P_TO_USER_START_DISCHG": "1.5"}
    first = ParameterFreshness.from_read(
        None,
        generation=1,
        source="cloud",
        range_results=[(116, 1, cloud)],
        failed_ranges=[],
        installed=cloud,
    )
    local_values = {"HOLD_PTOUSER_START_DISCHARGE": 20}
    installed = {**cloud, **local_values}
    second = ParameterFreshness.from_read(
        first,
        generation=2,
        source="local",
        range_results=[(116, 1, local_values)],
        failed_ranges=["127-253"],
        installed=installed,
    )
    return installed, second


@pytest.fixture
def entry(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Private Street Station",
        data={
            "connection_type": "hybrid",
            "plant_id": PLANT_ID,
            "username": "real_user",
            "password": "real_pass",
            "local_transports": [
                {"serial": SERIAL, "host": "192.0.2.10", "transport_type": "modbus_tcp"}
            ],
        },
    )
    entry.add_to_hass(hass)
    return entry


def _coordinator(hass, entry, *, frame=True):
    coordinator = EG4DataUpdateCoordinator(hass, entry)
    coordinator.client = None
    parameters, freshness = _freshness()
    coordinator.data = {
        "devices": {
            SERIAL: {
                "type": "inverter",
                "model": "18kPV",
                "features": {"inverter_family": "EG4_HYBRID", "device_type_code": 2092},
                "sensors": {"firmware_version": "FAAB-2727", "yield": 5.1},
            },
            OTHER_SERIAL: {"type": "inverter", "model": "18kPV", "sensors": {}},
            "parallel_group_a": {
                "type": "parallel_group",
                "member_serials": [SERIAL, OTHER_SERIAL],
                "member_count": 2,
                "available_member_count": 1,
                "has_lost_member": True,
                "sensors": {"yield": None, "pv_total_power": 900},
            },
        },
        "parameters": {SERIAL: parameters},
    }
    coordinator.note_parameter_freshness(SERIAL, parameters, freshness)
    words = [*_ascii_words(SERIAL, "big"), int(PLANT_ID), 512]
    coordinator._bus_capabilities = {
        _Capability(
            SERIAL,
            _frame(
                [
                    (RegisterSpace.INPUT, 115, words),
                    # A serial split across two contiguous holding blocks
                    # (little-endian byte order) is the harder case.
                    (RegisterSpace.HOLDING, 2, _ascii_words(SERIAL[:4], "little")),
                    (
                        RegisterSpace.HOLDING,
                        4,
                        [*_ascii_words(SERIAL[4:], "little"), 77],
                    ),
                ]
            )
            if frame
            else None,
        )
    }
    coordinator.daily_guard_trace.append(
        (SERIAL, {"kind": "phase_change", "sensor_key": "yield", "raw_value": 1.0})
    )
    return coordinator


async def test_bundle_sections_and_redaction(hass, entry):
    coordinator = _coordinator(hass, entry)
    entry.runtime_data = coordinator
    bundle = await async_capture_evidence(hass, entry)

    assert bundle["schema"] == EVIDENCE_SCHEMA
    dump = json.dumps(bundle)
    for private in (SERIAL, SERIAL.lower(), OTHER_SERIAL, "192.0.2.10", "real_pass"):
        assert private not in dump
    assert set(bundle) >= {
        "clock",
        "devices",
        "parallel_groups",
        "parameter_refresh",
        "parameters",
        "raw_registers",
        "daily_guard",
        "entry_overlap",
    }
    assert bundle["clock"]["time_zone"] == hass.config.time_zone

    # Aliases are assigned longest-first over every device key (the existing
    # diagnostics rule), so the group key is SN_1, then OTHER, then SERIAL.
    device = bundle["devices"]["SN_3"]
    assert device["features"]["device_type_code"] == 2092
    assert device["identity_sensors"] == {"firmware_version": "FAAB-2727"}

    group = bundle["parallel_groups"]["SN_1"]
    assert group["member_serials"] == ["SN_3", "SN_2"]
    assert group["available_member_count"] == 1
    assert group["withheld_sensors"] == ["yield"]

    params = bundle["parameters"]["SN_3"]
    assert params["freshness"]["source"] == "local"
    assert params["freshness"]["failed_ranges"] == ["127-253"]
    pair = params["source_pairs"]["116"]
    assert pair["local"]["HOLD_PTOUSER_START_DISCHARGE"] == {
        "value": 20,
        "current": True,
    }
    assert pair["cloud"]["HOLD_P_TO_USER_START_DISCHG"]["current"] is False
    # Every key carries its value, so a register with no local/cloud pair
    # (e.g. a cloud-only setting) is still captured.
    assert params["keys"]["HOLD_P_TO_USER_START_DISCHG"]["value"] == "1.5"
    assert params["keys"]["HOLD_PTOUSER_START_DISCHARGE"] == {
        "value": 20,
        "source": "local",
        "generation": 2,
        "register": 116,
        "current": True,
    }

    raw = bundle["raw_registers"]["SN_3"]
    assert raw["generation"] == 3 and raw["available"] is True
    assert "endpoint_key" not in json.dumps(raw)
    input_words, split_head, split_tail = (block["words"] for block in raw["blocks"])
    # Serial ASCII words are blanked; a word equal to the numeric plant id is
    # register data and must survive (it bypasses serial aliasing).
    assert input_words == [None] * 5 + [int(PLANT_ID), 512]
    assert split_head == [None, None]
    assert split_tail == [None, None, None, 77]
    assert raw["words_blanked_for_serials"] == 10

    assert bundle["daily_guard"]["trace"][0]["device"] == "SN_3"


async def test_missing_frame_states_why(hass, entry):
    coordinator = _coordinator(hass, entry, frame=False)
    entry.runtime_data = coordinator
    bundle = await async_capture_evidence(hass, entry)
    record = bundle["raw_registers"]["SN_3"]
    assert record["available"] is False
    assert record["reason"] in {"snapshots_disabled", "no_complete_refresh_yet"}
    assert "blocks" not in record


async def test_overlap_lists_other_entries_without_titles(hass, entry):
    other = MockConfigEntry(
        domain=DOMAIN,
        title="Neighbour's Private Title",
        data={
            "connection_type": "local",
            "local_transports": [{"serial": SERIAL, "host": "192.0.2.99"}],
        },
    )
    other.add_to_hass(hass)
    entry.runtime_data = _coordinator(hass, entry)
    bundle = await async_capture_evidence(hass, entry)
    overlap = bundle["entry_overlap"]
    assert overlap["other_enabled_entries"] == 1
    (labels,) = overlap["shared_devices"].values()
    assert labels[0].startswith("other_entry_1 (local, ")
    assert "Neighbour" not in json.dumps(bundle)


async def test_diagnostics_download_carries_the_same_bundle(hass, entry):
    entry.runtime_data = _coordinator(hass, entry)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    evidence = diagnostics["evidence"]
    direct = await async_capture_evidence(hass, entry)
    for key in ("parameters", "parallel_groups", "entry_overlap"):
        assert evidence[key] == direct[key]
    assert (
        evidence["raw_registers"]["SN_3"]["blocks"]
        == direct["raw_registers"]["SN_3"]["blocks"]
    )


async def test_service_is_admin_only(hass, entry, hass_read_only_user):
    """The diagnostics download is admin-only; so is the same bundle here."""
    entry.runtime_data = _coordinator(hass, entry)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    assert await async_setup(hass, {})
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            "capture_evidence",
            {"config_entry": entry.entry_id},
            blocking=True,
            return_response=True,
            context=Context(user_id=hass_read_only_user.id),
        )


@pytest.mark.parametrize("plant_id", ["4321", "115", "4", "3", "1", "7"])
async def test_plant_id_equal_to_frame_integers_keeps_layout(hass, plant_id):
    """Frame metadata and words are never plant-aliased (review of #778).

    A plant id equal to a block start, count, unit, generation or poll cycle
    used to be rewritten to PLANT_1, corrupting the layout and the scrub,
    and with "4" the whole diagnostics download raised.
    """
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "connection_type": "hybrid",
            "plant_id": plant_id,
            "username": "real_user",
            "password": "real_pass",
            "local_transports": [{"serial": SERIAL, "host": "192.0.2.10"}],
        },
    )
    entry.add_to_hass(hass)
    entry.runtime_data = _coordinator(hass, entry)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    raw = diagnostics["evidence"]["raw_registers"]["SN_3"]
    assert (raw["generation"], raw["poll_cycle"]) == (3, 7)
    assert [
        (block["start_address"], block["count"], block["unit"])
        for block in raw["blocks"]
    ] == [(115, 7, 1), (2, 2, 1), (4, 4, 1)]
    assert raw["blocks"][0]["words"][5:] == [4321, 512]
    assert raw["words_blanked_for_serials"] == 10
    assert SERIAL not in json.dumps(diagnostics)


class _TimedCapability(_Capability):
    """A capability with #794 admission and transport timing counters."""

    def __init__(
        self, serial: str, identity: int, admission: Any, transport: Any
    ) -> None:
        super().__init__(serial, None)
        self.status = SimpleNamespace(owner_identity=identity)
        self.admission_timing = admission
        self.transport_timing = transport


async def test_transport_timing_section_in_evidence_and_diagnostics(hass, entry):
    """#794: admission waits by class and transport timing reach the bundle.

    Two capabilities on one gate share an endpoint label, a third gets its
    own, and a capability without the counters reports why. Counts equal to
    the numeric plant id are not rewritten, and no serial or host leaks.
    """
    shared = EndpointAdmissionTiming(
        write=AdmissionClassTiming(
            admitted=DurationStats().add(3.5).add(0.5),
            expired=DurationStats().add(10.0),
        ),
        poll=AdmissionClassTiming(
            admitted=DurationStats(count=int(PLANT_ID), total_seconds=43.21)
        ),
    )
    coordinator = _coordinator(hass, entry, frame=False)
    coordinator._bus_capabilities = {
        _TimedCapability(
            SERIAL,
            11,
            shared,
            TransportTiming(frame_round_trip=DurationStats().add(0.25)),
        ),
        _TimedCapability(OTHER_SERIAL, 11, shared, None),
        _TimedCapability("ZZ99YY88XX", 12, EndpointAdmissionTiming(), None),
        _Capability("QQ77RR66SS", None),
    }
    entry.runtime_data = coordinator

    bundle = await async_capture_evidence(hass, entry)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    section = bundle["transport_timing"]
    assert diagnostics["evidence"]["transport_timing"] == section

    mine, sibling = section["SN_3"], section["SN_2"]
    assert mine["endpoint"] == sibling["endpoint"]
    # Unaliased capabilities are keyed by position, like raw_registers.
    others = [value for key, value in section.items() if key not in {"SN_2", "SN_3"}]
    assert {"available": False, "reason": "capability_closed"} in others
    (lone,) = [value for value in others if value.get("available")]
    assert lone["endpoint"] != mine["endpoint"]
    assert lone["admission"]["write"]["admitted"]["count"] == 0

    write = mine["admission"]["write"]
    assert write["admitted"] == {
        "count": 2,
        "total_seconds": 4.0,
        "mean_seconds": 2.0,
        "max_seconds": 3.5,
        "last_seconds": 0.5,
    }
    assert write["expired"]["count"] == 1
    assert write["expired"]["max_seconds"] == 10.0
    assert mine["admission"]["poll"]["admitted"]["count"] == int(PLANT_ID)
    assert mine["admission"]["ordinary"]["admitted"]["mean_seconds"] is None
    assert mine["transport"]["frame_round_trip"]["count"] == 1
    assert mine["transport"]["operation_wait"]["count"] == 0
    assert sibling["transport"] is None

    dump = json.dumps(bundle)
    for private in (SERIAL, OTHER_SERIAL, "192.0.2.10"):
        assert private not in dump


class _ClockObserverStub:
    """Shapes like ``ClockObserver.diagnostics``: aliases its own keys.

    ``leaky`` skips ``clean_text`` for its free text, which is what the
    diagnostics backstop (a known serial still in the section) must catch.
    """

    def __init__(
        self, words: list[int], *, fail: bool = False, leaky: bool = False
    ) -> None:
        self.words = words
        self.fail = fail
        self.leaky = leaky

    async def async_shutdown(self) -> None:
        """Coordinator teardown awaits this."""

    def diagnostics(self, alias, clean_text):
        if self.fail:
            raise RuntimeError(f"boom {SERIAL}")
        name = alias(SERIAL) or "unaliased_1"
        error = f"x {SERIAL}"
        section = {
            "mode": "observe",
            "writes": "never (Phase 0)",
            "tick_at": datetime(4321, 1, 2, 3, 4, 5, tzinfo=dt_util.UTC),
            "scopes": [
                {
                    "members": {
                        name: {"read_error": error if self.leaky else clean_text(error)}
                    }
                }
            ],
        }
        return section, {name: {"words": list(self.words), "inverter_wall": None}}


@pytest.mark.parametrize("leaky", [False, True])
async def test_inverter_clock_section_in_evidence_and_diagnostics(hass, entry, leaky):
    """#728: the observe-only clock section reaches both downloads, without a
    serial, and its raw H12-H14 words bypass integer aliasing."""
    coordinator = _coordinator(hass, entry)
    # The middle word equals the numeric plant id: aliasing must not touch it.
    coordinator._clock_observer = _ClockObserverStub(
        [1050, int(PLANT_ID), 8986], leaky=leaky
    )
    entry.runtime_data = coordinator

    bundle = await async_capture_evidence(hass, entry)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)

    for section in (
        bundle["inverter_clock"],
        diagnostics["coordinator"]["inverter_clock"],
    ):
        assert section["mode"] == "observe"
        assert section["raw_readings"] == {
            "SN_3": {"words": [1050, int(PLANT_ID), 8986], "inverter_wall": None}
        }
        assert section["scopes"][0]["members"]["SN_3"]["read_error"] == "x SN_3"
        assert SERIAL not in json.dumps(section)
        # The year equals the plant id; a typed timestamp keeps it either way.
        assert section["tick_at"].startswith("4321-")
    assert SERIAL not in json.dumps(bundle)


async def test_inverter_clock_failure_keeps_the_download(hass, entry):
    coordinator = _coordinator(hass, entry)
    coordinator._clock_observer = _ClockObserverStub([], fail=True)
    entry.runtime_data = coordinator

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)

    assert diagnostics["coordinator"]["inverter_clock"] == {
        "available": False,
        "reason": "<RuntimeError>",
    }
    assert diagnostics["evidence"]["inverter_clock"]["available"] is False


async def test_evidence_failure_keeps_the_diagnostics_download(hass, entry):
    entry.runtime_data = _coordinator(hass, entry)
    with patch(
        "custom_components.eg4_web_monitor.diagnostics.build_evidence",
        side_effect=RuntimeError("boom 192.0.2.10"),
    ):
        diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["coordinator"]["device_count"] == 3
    assert diagnostics["evidence"] == {
        "schema": EVIDENCE_SCHEMA,
        "available": False,
        "reason": "<RuntimeError>",
    }


async def test_service_is_response_only_and_read_only(hass, entry):
    coordinator = _coordinator(hass, entry)
    entry.runtime_data = coordinator
    entry.mock_state(hass, ConfigEntryState.LOADED)
    assert await async_setup(hass, {})
    assert (
        hass.services.supports_response(DOMAIN, "capture_evidence")
        is SupportsResponse.ONLY
    )
    # The fake capability exposes no read or write method at all, so any
    # device I/O attempted by the builder would raise rather than pass.
    with patch.object(coordinator, "async_request_refresh") as refresh:
        response = await hass.services.async_call(
            DOMAIN,
            "capture_evidence",
            {"config_entry": entry.entry_id},
            blocking=True,
            return_response=True,
        )
    refresh.assert_not_called()
    assert response["schema"] == EVIDENCE_SCHEMA
    assert SERIAL not in json.dumps(response)

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "capture_evidence",
            {"config_entry": "missing"},
            blocking=True,
            return_response=True,
        )


def test_scrub_finds_serial_in_either_byte_order_across_blocks():
    layout = [
        {"register_space": "input", "unit": 1, "start_address": 10, "count": 3},
        {"register_space": "input", "unit": 1, "start_address": 13, "count": 3},
        {"register_space": "holding", "unit": 1, "start_address": 13, "count": 1},
    ]
    serial_words = _ascii_words("SNABCDEFGH", "little")
    words = [serial_words[:3], [*serial_words[3:], 9], [serial_words[3]]]
    scrubbed, blanked = scrub_register_words(layout, words, ["SNABCDEFGH"])
    assert scrubbed[0] == [None, None, None]
    assert scrubbed[1] == [None, None, 9]
    # A different register space is never joined to the input run.
    assert scrubbed[2] == words[2]
    assert blanked == 5


def test_scrub_blanks_a_run_lying_inside_a_serial():
    layout = [{"register_space": "input", "unit": 1, "start_address": 116, "count": 3}]
    middle = _ascii_words("SNABCDEFGHIJ", "big")[1:4]  # "ABCDEFGH" only
    scrubbed, blanked = scrub_register_words(layout, [middle], ["SNABCDEFGHIJ"])
    assert scrubbed == [[None, None, None]]
    assert blanked == 3


async def test_coordinator_wide_failure_is_not_traced_per_sensor(hass, freezer, entry):
    """A whole-coordinator blip must not flood the bounded trace."""
    tz = ZoneInfo("UTC")
    dt_util.set_default_time_zone(tz)
    start = datetime(2026, 12, 18, 9, 0, tzinfo=tz)
    freezer.move_to(start)
    coordinator, entity, platform, sample = await _daily_entity(hass, entry, tz, start)
    sample(start, 5.0)
    await platform.async_add_entities([entity])
    entity.async_write_ha_state()
    for _ in range(3):
        coordinator.async_set_update_error(RuntimeError("portal blip"))
        assert hass.states.get(entity.entity_id).state == "unavailable"
        sample(start, 5.0)
    assert not coordinator.daily_guard_trace
    await coordinator.async_shutdown()


async def test_service_failure_names_only_the_exception_type(hass, entry):
    entry.runtime_data = _coordinator(hass, entry)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    assert await async_setup(hass, {})
    with (
        patch(
            "custom_components.eg4_web_monitor.diagnostics.build_evidence",
            side_effect=RuntimeError("boom 192.0.2.10"),
        ),
        pytest.raises(HomeAssistantError, match=r"\(RuntimeError\)$") as err,
    ):
        await hass.services.async_call(
            DOMAIN,
            "capture_evidence",
            {"config_entry": entry.entry_id},
            blocking=True,
            return_response=True,
        )
    assert "192.0.2.10" not in str(err.value)


def test_scrub_blanks_a_serial_cut_off_by_the_frame_edge():
    layout = [{"register_space": "input", "unit": 1, "start_address": 0, "count": 4}]
    tail = _ascii_words("SNABCDEFGH", "big")[2:]  # "CDEFGH" at the run start
    head = _ascii_words("SNABCDEFGH", "big")[:2]  # "SNAB" at the run end
    scrubbed, _ = scrub_register_words(layout, [[*tail, *head][1:5]], ["SNABCDEFGH"])
    # "EFGH" leads the run, "SNAB" ends it: both are serial fragments of 4+.
    assert scrubbed == [[None, None, None, None]]
    short = scrub_register_words(layout, [[0x4748, 1, 2, 3]], ["SNABCDEFGH"])[0]
    assert short == [[0x4748, 1, 2, 3]]  # two bytes ("GH") are not a serial


# ---------------------------------------------------------------------------
# Synthetic replay: real entities, real guard, trace assertions.
# ---------------------------------------------------------------------------


def _local(at):
    fields = (
        "pv_energy_today",
        "discharge_energy_today",
        "grid_import_today",
        "charge_energy_today",
        "grid_export_today",
    )
    return SimpleNamespace(
        timestamp=at,
        provenance={
            field: EnergyProvenance(
                source="local", source_id="test:local", acquired_at=at
            )
            for field in fields
        },
    )


async def _daily_entity(hass, entry, tz, start, key="yield"):
    coordinator = EG4DataUpdateCoordinator(hass, entry)
    coordinator.update_interval = None
    coordinator.get_device_info = MagicMock(return_value=None)
    values: dict = {key: None}
    device = {"type": "inverter", "sensors": values}

    def sample(at, value):
        values[key] = value
        device["energy_sample_times"] = (
            local_daily_sample_times(values, _local(at)) if value is not None else {}
        )
        coordinator.async_set_updated_data({"devices": {SERIAL: device}})

    entity = EG4InverterSensor(coordinator, SERIAL, key, "inverter")
    entity.entity_id = f"sensor.replay_{key}"
    platform = MockEntityPlatform(hass, domain="sensor", platform_name=DOMAIN)
    platform.config_entry = entry
    return coordinator, entity, platform, sample


@pytest.mark.parametrize("zone", ["UTC", "America/Los_Angeles", "Asia/Kolkata"])
async def test_replay_missed_reset_rollover_666(hass, freezer, entry, zone):
    """Yesterday's high-water mark must not pin the first new-day sample."""
    tz = ZoneInfo(zone)
    dt_util.set_default_time_zone(tz)
    evening = datetime(2026, 12, 17, 23, 40, tzinfo=tz)
    freezer.move_to(evening)
    coordinator, entity, platform, sample = await _daily_entity(
        hass, entry, tz, evening
    )
    sequence = [
        # (minutes after 23:40, value, expected published state)
        (0, 14.3, "14.3"),
        (5, 14.2, "14.3"),  # rounding dip: pinned
        (10, 14.2, "14.3"),  # still pinned: no new trace entry
        # Outage across midnight: the low post-reset samples are never seen.
        (12 * 60, 13.5, "13.5"),  # first sample of the new local day
        (12 * 60 + 1, 13.4, "13.5"),  # same-day dip is still guarded
        (12 * 60 + 2, 13.9, "13.9"),
    ]
    for index, (minutes, value, expected) in enumerate(sequence):
        at = evening + timedelta(minutes=minutes)
        freezer.move_to(at)
        sample(at, value)
        if index == 0:
            await platform.async_add_entities([entity])
        entity.async_write_ha_state()
        assert hass.states.get(entity.entity_id).state == expected, (minutes, value)

    trace = [event for _, event in coordinator.daily_guard_trace]
    assert [(e["from_phase"], e["to_phase"]) for e in trace] == [
        ("numeric", "pinned"),
        ("pinned", "numeric"),
        ("numeric", "pinned"),
        ("pinned", "numeric"),
    ]
    assert trace[0]["raw_value"] == 14.2 and trace[0]["published_value"] == 14.3
    assert trace[0]["previous_phase_evaluations"] >= 1
    assert trace[1]["published_value"] == 13.5
    assert trace[1]["last_published_value"] == 14.3
    assert trace[1]["sample_at"].date() == (evening + timedelta(hours=12)).date()
    (expiry,) = coordinator.daily_guard_expirations
    assert expiry[1]["sample_value"] == 13.5
    await coordinator.async_shutdown()


async def test_replay_hybrid_outage_702(hass, freezer, entry):
    """HYBRID: LOCAL energy is withheld while the device stays available.

    This is the shape the #703 fix produces when cloud runtime continues:
    the daily counter publishes unknown, and the trace keeps the values on
    both sides of the gap.
    """
    tz = ZoneInfo("America/Los_Angeles")
    dt_util.set_default_time_zone(tz)
    start = datetime(2026, 10, 26, 15, 10, tzinfo=tz)
    freezer.move_to(start)
    coordinator, entity, platform, sample = await _daily_entity(hass, entry, tz, start)
    sequence = [
        (0, 16.5, "16.5"),
        (1, None, "unknown"),  # link down: no LOCAL value
        (2, None, "unknown"),
        (3, None, "unknown"),
        (6, 16.9, "16.9"),  # recovery
    ]
    for index, (minutes, value, expected) in enumerate(sequence):
        at = start + timedelta(minutes=minutes)
        freezer.move_to(at)
        sample(at, value)
        if index == 0:
            await platform.async_add_entities([entity])
        entity.async_write_ha_state()
        assert hass.states.get(entity.entity_id).state == expected, minutes

    trace = [event for _, event in coordinator.daily_guard_trace]
    assert [(e["from_phase"], e["to_phase"]) for e in trace] == [
        ("numeric", "withheld"),
        ("withheld", "numeric"),
    ]
    withheld, resumed = trace
    assert withheld["last_published_value"] == 16.5
    assert withheld["published_value"] is None
    assert resumed["last_published_value"] == 16.5
    assert resumed["published_value"] == 16.9
    assert resumed["previous_phase_evaluations"] >= 3
    assert resumed["previous_phase_since"] == withheld["at"]

    # A #702-shaped regression (a stale setup-time value republished) is a
    # large drop the guard lets through; the trace must show it.
    later = start + timedelta(minutes=8)
    freezer.move_to(later)
    sample(later, 2.6)
    entity.async_write_ha_state()
    drop = coordinator.daily_guard_trace[-1][1]
    assert drop["kind"] == "drop"
    assert (drop["last_published_value"], drop["published_value"]) == (16.9, 2.6)

    entry.runtime_data = coordinator
    bundle = await async_capture_evidence(hass, entry)
    kinds = [event["kind"] for event in bundle["daily_guard"]["trace"]]
    assert kinds == ["phase_change", "phase_change", "drop"]
    assert all(event["device"] == "SN_1" for event in bundle["daily_guard"]["trace"])
    await coordinator.async_shutdown()


async def test_replay_local_link_down_702(hass, freezer, entry):
    """LOCAL: a link-down marks the device with error, so HA publishes
    unavailable without evaluating the value; the update hook traces it."""
    tz = ZoneInfo("America/Los_Angeles")
    dt_util.set_default_time_zone(tz)
    start = datetime(2026, 10, 26, 17, 13, tzinfo=tz)
    freezer.move_to(start)
    coordinator, entity, platform, sample = await _daily_entity(hass, entry, tz, start)
    sample(start, 20.6)
    await platform.async_add_entities([entity])
    entity.async_write_ha_state()
    device = coordinator.data["devices"][SERIAL]
    for minutes in (1, 2):
        freezer.move_to(start + timedelta(minutes=minutes))
        down = {**device, "error": f"Local transport link down ({minutes})"}
        coordinator.async_set_updated_data({"devices": {SERIAL: down}})
        assert hass.states.get(entity.entity_id).state == "unavailable"
    recovered = start + timedelta(minutes=3)
    freezer.move_to(recovered)
    sample(recovered, 20.7)
    assert hass.states.get(entity.entity_id).state == "20.7"

    trace = [event for _, event in coordinator.daily_guard_trace]
    assert [(e["from_phase"], e["to_phase"]) for e in trace] == [
        ("numeric", "unavailable"),
        ("unavailable", "numeric"),
    ]
    down, up = trace
    assert down["last_published_value"] == 20.6
    assert down["previous_phase_since"] is not None
    assert up["last_published_value"] == 20.6
    assert up["published_value"] == 20.7
    assert up["previous_phase_evaluations"] == 2
    await coordinator.async_shutdown()


async def test_first_publication_is_not_a_transition(hass, freezer, entry):
    tz = ZoneInfo("UTC")
    dt_util.set_default_time_zone(tz)
    start = datetime(2026, 12, 18, 9, 0, tzinfo=tz)
    freezer.move_to(start)
    coordinator, entity, platform, sample = await _daily_entity(hass, entry, tz, start)
    sample(start, None)
    await platform.async_add_entities([entity])
    entity.async_write_ha_state()
    assert not coordinator.daily_guard_trace
    await coordinator.async_shutdown()


async def test_departed_device_in_trace_is_not_exposed(hass, entry):
    """A trace entry for a serial no longer in the inventory reports None."""
    coordinator = _coordinator(hass, entry)
    coordinator.daily_guard_trace.append(
        ("GONE000001", {"kind": "drop", "sensor_key": "yield"})
    )
    entry.runtime_data = coordinator
    bundle = await async_capture_evidence(hass, entry)
    assert bundle["daily_guard"]["trace"][-1]["device"] is None
    assert "GONE000001" not in json.dumps(bundle)
