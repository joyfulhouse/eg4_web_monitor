"""Observe-only inverter clock discipline wiring (#728 Phase 0).

Everything here is offline. The fake capability answers H12-H14 from a
virtual inverter clock and fails the test if anything tries to write.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pylxpweb.clock import (
    ClockUnavailable,
    ClockWriteNotPermitted,
    DeviceClockState,
    Phase,
    TransportKind,
    encode_clock,
)

from custom_components.eg4_web_monitor.clock_discipline import (
    CLOCK_STORAGE_KEY,
    ClockObserver,
    ClockScope,
    EndpointBusClockPort,
    async_remove_clock_store,
    clock_scopes,
)
from custom_components.eg4_web_monitor.const import (
    CONNECTION_TYPE_HTTP,
    CONNECTION_TYPE_HYBRID,
    CONNECTION_TYPE_LOCAL,
    DOMAIN,
    INVERTER_FAMILY_EG4_HYBRID,
    INVERTER_FAMILY_EG4_OFFGRID,
)
from custom_components.eg4_web_monitor.endpoint_bus import control_admission_active
from custom_components.eg4_web_monitor.sensor import (
    EG4InverterClockOffsetSensor,
    _create_clock_offset_sensors,
)

LA = ZoneInfo("America/Los_Angeles")
SERIAL = "1234567890"
SERIAL_B = "1234A56789"
ENTRY_ID = "clock_entry"
HOUR = timedelta(hours=1)


class VirtualTime:
    """Host wall and monotonic clocks the test advances."""

    def __init__(self, start: datetime) -> None:
        self.now = start
        self.mono = 5.0  # small: a 0.0 "never ran" default would look throttled

    def advance(self, delta: timedelta) -> None:
        self.now += delta
        self.mono += delta.total_seconds()

    def wall(self) -> datetime:
        return self.now

    def monotonic(self) -> float:
        return self.mono


class FakeCapability:
    """An owner-issued capability stand-in; writing fails the test."""

    def __init__(self, time_: VirtualTime, error: timedelta = timedelta(0)) -> None:
        self.time = time_
        self.error = error  # inverter wall minus HA local wall
        self.is_connected = True
        self.transport_type = "modbus_tcp"
        self.in_transaction = False
        self.reads: list[tuple[int, int, bool]] = []
        self.fail: Exception | None = None

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        self.in_transaction = True
        try:
            yield
        finally:
            self.in_transaction = False

    def transaction(self) -> Any:
        return self._transaction()

    async def read_parameters(self, start: int, count: int) -> dict[int, int]:
        self.reads.append((start, count, self.in_transaction))
        if self.fail is not None:
            raise self.fail
        local = self.time.now.astimezone(LA).replace(tzinfo=None) + self.error
        words = encode_clock(local.replace(microsecond=0))
        return {start + i: words[i] for i in range(count)}

    async def write_parameters(self, parameters: dict[int, int]) -> bool:
        raise AssertionError(f"observe mode wrote {parameters}")

    async def write_named_parameters(self, parameters: dict[str, Any]) -> bool:
        raise AssertionError(f"observe mode wrote {parameters}")


def _inverter(family: str = INVERTER_FAMILY_EG4_HYBRID) -> dict[str, Any]:
    return {
        "type": "inverter",
        "features": {"inverter_family": family},
        "sensors": {"firmware_version": "FAAB-2727"},
    }


def _coordinator(
    hass: HomeAssistant,
    devices: dict[str, Any],
    capabilities: dict[str, FakeCapability],
    *,
    connection_type: str = CONNECTION_TYPE_LOCAL,
) -> Any:
    coordinator = SimpleNamespace(
        connection_type=connection_type,
        data={"devices": devices},
        _background_scheduling_stopped=False,
        _background_tasks=set(),
    )
    coordinator._remove_task_from_set = coordinator._background_tasks.discard
    coordinator._log_task_exception = lambda task: None
    coordinator.has_local_register_path = lambda serial: serial in capabilities
    coordinator.get_local_transport = capabilities.get
    coordinator._endpoint_bus_registry = SimpleNamespace(
        validate_capability=lambda candidate, **kwargs: candidate
    )
    coordinator._expected_bus_config = lambda serial: None
    return coordinator


async def _observer(
    hass: HomeAssistant,
    time_: VirtualTime,
    devices: dict[str, Any],
    capabilities: dict[str, FakeCapability],
    **kw: Any,
) -> tuple[ClockObserver, Any]:
    await hass.config.async_set_time_zone("America/Los_Angeles")
    coordinator = _coordinator(hass, devices, capabilities, **kw)
    observer = ClockObserver(
        hass, coordinator, ENTRY_ID, wall=time_.wall, monotonic=time_.monotonic
    )
    return observer, coordinator


async def _tick(hass: HomeAssistant, observer: ClockObserver) -> bool:
    """Run one scheduling attempt; return whether a tick ran."""
    before = observer._ticks
    observer.maybe_schedule()
    await hass.async_block_till_done()
    return observer._ticks > before


# ---------------------------------------------------------------------------
# Port
# ---------------------------------------------------------------------------


async def test_port_times_the_read_inside_the_transaction() -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    capability = FakeCapability(time_)
    port = EndpointBusClockPort(
        lambda: capability, wall=time_.wall, monotonic=time_.monotonic
    )
    raw = await port.read_words()
    assert capability.reads == [(12, 3, True)]
    assert raw.sent_utc == time_.now
    assert port.transport_kind is TransportKind.MODBUS_TCP
    capability.transport_type = "wifi_dongle"
    assert port.transport_kind is TransportKind.DONGLE
    capability.transport_type = "esphome"
    assert port.transport_kind is TransportKind.UNKNOWN


async def test_port_refuses_writes_and_unusable_capabilities() -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, tzinfo=UTC))
    capability = FakeCapability(time_)
    port = EndpointBusClockPort(lambda: capability, wall=time_.wall)
    with pytest.raises(ClockWriteNotPermitted):
        await port.write_words((1, 2, 3))
    capability.is_connected = False
    with pytest.raises(ClockUnavailable, match="not connected"):
        await port.read_words()
    assert capability.reads == []  # a clock read never starts a reconnect
    with pytest.raises(ClockUnavailable):
        await EndpointBusClockPort(lambda: None).read_words()
    assert EndpointBusClockPort(lambda: None).transport_kind is TransportKind.UNKNOWN
    capability.is_connected = True
    capability.fail = RuntimeError("capability closed")
    with pytest.raises(ClockUnavailable, match="RuntimeError"):
        await port.read_words()


async def test_port_missing_words_and_readback_admission() -> None:
    capability = MagicMock()
    capability.is_connected = True
    capability.transaction = FakeCapability(
        VirtualTime(datetime(2027, 1, 1, tzinfo=UTC))
    ).transaction
    capability.read_parameters = AsyncMock(return_value={12: 1})
    port = EndpointBusClockPort(lambda: capability)
    with pytest.raises(ClockUnavailable, match="missing"):
        await port.read_words()
    assert not control_admission_active()
    async with port.readback_admission():
        assert control_admission_active()
    assert not control_admission_active()
    async with port.transaction():
        pass


# ---------------------------------------------------------------------------
# Scopes
# ---------------------------------------------------------------------------


def test_scopes_cover_eg4_hybrid_local_inverters_and_groups() -> None:
    devices = {
        SERIAL: _inverter(),
        SERIAL_B: _inverter(),
        "2222222222": _inverter(),
        "3333333333": _inverter(INVERTER_FAMILY_EG4_OFFGRID),
        "4444444444": _inverter("LXP"),
        "5555555555": {"type": "gridboss"},
        "6666666666": _inverter(),  # no local register path
        "parallel_group_a": {
            "type": "parallel_group",
            "member_serials": [SERIAL_B, SERIAL],
            "first_device_serial": SERIAL_B,
        },
    }
    local = {SERIAL, SERIAL_B, "2222222222", "3333333333", "4444444444", "5555555555"}
    scopes = clock_scopes(devices, lambda serial: serial in local)
    assert scopes == [
        ClockScope(
            key="parallel_group_a",
            kind="parallel_group",
            members=(SERIAL, SERIAL_B),
            primary=SERIAL_B,
        ),
        ClockScope(key="2222222222", kind="inverter", members=("2222222222",)),
    ]


async def test_http_entry_builds_no_manager(hass: HomeAssistant) -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, tzinfo=UTC))
    capability = FakeCapability(time_)
    observer, coordinator = await _observer(
        hass,
        time_,
        {SERIAL: _inverter()},
        {SERIAL: capability},
        connection_type=CONNECTION_TYPE_HTTP,
    )
    assert not observer.enabled
    assert not await _tick(hass, observer)
    assert capability.reads == []
    assert coordinator._background_tasks == set()


# ---------------------------------------------------------------------------
# Observer
# ---------------------------------------------------------------------------


async def test_first_poll_ticks_then_waits_for_the_cadence(hass: HomeAssistant) -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    capability = FakeCapability(time_)
    observer, coordinator = await _observer(
        hass, time_, {SERIAL: _inverter()}, {SERIAL: capability}
    )
    assert await _tick(hass, observer)  # None sentinel: the first poll ticks
    assert capability.reads == [(12, 3, True)]
    assert coordinator._background_tasks == set()  # tracked, then removed
    view = observer.member_view(SERIAL)
    assert view is not None
    assert view["bucket"] == "in_sync"
    assert abs(view["offset_s"]) < 1
    time_.advance(timedelta(minutes=10))
    assert not await _tick(hass, observer)  # not due yet
    time_.advance(timedelta(hours=1))
    assert await _tick(hass, observer)
    assert len(capability.reads) == 2


async def test_stopped_coordinator_schedules_nothing(hass: HomeAssistant) -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, tzinfo=UTC))
    capability = FakeCapability(time_)
    observer, coordinator = await _observer(
        hass, time_, {SERIAL: _inverter()}, {SERIAL: capability}
    )
    coordinator._background_scheduling_stopped = True
    assert not await _tick(hass, observer)
    assert capability.reads == []


async def test_failures_are_contained(hass: HomeAssistant) -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, tzinfo=UTC))
    good = FakeCapability(time_)
    bad = FakeCapability(time_)
    bad.fail = RuntimeError("bus closed")
    observer, _ = await _observer(
        hass,
        time_,
        {SERIAL: _inverter(), "2222222222": _inverter()},
        {SERIAL: good, "2222222222": bad},
    )
    assert await _tick(hass, observer)
    assert observer.member_view(SERIAL) is not None
    assert observer.member_view("2222222222") is None
    section, _ = observer.diagnostics(lambda serial: serial)
    errors = {
        m: e["read_error"] for s in section["scopes"] for m, e in s["members"].items()
    }
    assert errors == {"2222222222": "ClockUnavailable", SERIAL: None}

    # A fault outside the managers is logged, never raised into the poll.
    observer._sync_managers = MagicMock(side_effect=ValueError("boom"))
    time_.advance(2 * HOUR)
    observer.maybe_schedule()
    await hass.async_block_till_done()
    assert observer._next_due_mono == pytest.approx(time_.mono + 15 * 60)


async def test_store_round_trip_across_reload(
    hass: HomeAssistant, hass_storage
) -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    stale = FakeCapability(time_, error=-HOUR)  # still on standard time
    observer, _ = await _observer(hass, time_, {SERIAL: _inverter()}, {SERIAL: stale})
    assert await _tick(hass, observer)
    state = observer._managers[SERIAL].states[SERIAL]
    assert state.phase is Phase.DST_GRACE
    key = f"{CLOCK_STORAGE_KEY}_{ENTRY_ID}"
    assert key in hass_storage

    # Reload: a new observer restores the persisted state, not a fresh one.
    time_.advance(timedelta(minutes=20))
    again, _ = await _observer(hass, time_, {SERIAL: _inverter()}, {SERIAL: stale})
    assert await _tick(hass, again)
    restored = again._managers[SERIAL].states[SERIAL]
    assert restored.manager_start == state.manager_start
    assert restored.grace_until == state.grace_until
    assert restored.trim_suspend_reason is None  # not treated as state loss

    await async_remove_clock_store(hass, ENTRY_ID)
    await hass.async_block_till_done()
    assert key not in hass_storage


async def test_unreadable_store_restarts_as_state_loss(
    hass: HomeAssistant, hass_storage
) -> None:
    hass_storage[f"{CLOCK_STORAGE_KEY}_{ENTRY_ID}"] = {
        "version": 1,
        "minor_version": 1,
        "key": f"{CLOCK_STORAGE_KEY}_{ENTRY_ID}",
        "data": {"members": "garbage"},
    }
    time_ = VirtualTime(datetime(2027, 6, 10, 16, tzinfo=UTC))
    observer, _ = await _observer(
        hass, time_, {SERIAL: _inverter()}, {SERIAL: FakeCapability(time_)}
    )
    assert await _tick(hass, observer)
    state = observer._managers[SERIAL].states[SERIAL]
    assert state.trim_suspend_reason == "state_lost"
    assert state.correct_back_forbidden


async def test_first_install_is_a_fresh_start_not_state_loss(
    hass: HomeAssistant,
) -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, tzinfo=UTC))
    observer, _ = await _observer(
        hass, time_, {SERIAL: _inverter()}, {SERIAL: FakeCapability(time_)}
    )
    assert await _tick(hass, observer)
    state = observer._managers[SERIAL].states[SERIAL]
    assert state.trim_suspend_reason is None
    assert not state.correct_back_forbidden


async def test_cloud_flip_hint_extends_grace(hass: HomeAssistant) -> None:
    start = datetime(2027, 6, 10, 16, tzinfo=UTC)
    time_ = VirtualTime(start)
    observer, _ = await _observer(
        hass, time_, {SERIAL: _inverter()}, {SERIAL: FakeCapability(time_, -HOUR)}
    )
    assert await _tick(hass, observer)
    assert observer._managers[SERIAL].states[SERIAL].grace_until == start + 2 * HOUR
    observer.note_cloud_dst_flip(start + 90 * timedelta(minutes=1))
    state = observer._managers[SERIAL].states[SERIAL]
    assert state.cloud_flip_utc == start + 90 * timedelta(minutes=1)
    assert observer._dirty


async def test_group_dry_run_records_preflight_and_order(hass: HomeAssistant) -> None:
    start = datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC)
    time_ = VirtualTime(start)
    devices = {
        SERIAL: _inverter(),
        SERIAL_B: _inverter(),
        "parallel_group_a": {
            "type": "parallel_group",
            "member_serials": [SERIAL, SERIAL_B],
            "first_device_serial": SERIAL_B,
        },
    }
    caps = {
        SERIAL: FakeCapability(time_, -HOUR),
        SERIAL_B: FakeCapability(time_, -HOUR),
    }
    # The grace started two hours ago, so the stale clocks have settled.
    observer, _ = await _observer(hass, time_, devices, caps)
    old = DeviceClockState.initial(start - 3 * HOUR).to_dict()
    observer._persisted = {"members": {SERIAL: old, SERIAL_B: old}}
    observer._loaded = True
    assert await _tick(hass, observer)
    time_.advance(timedelta(minutes=11))
    observer._next_due_mono = None
    assert await _tick(hass, observer)
    dry_run = observer._group_dry_runs["parallel_group_a"]
    assert dry_run["proposed_by"] == [SERIAL, SERIAL_B]
    # Phase 0: CLOCK_WRITE_SCOPE is empty, so no group step could run.
    assert dry_run["preflight"]["ok"] is False
    assert dry_run["preflight"]["reason"] == "member_out_of_scope"
    assert dry_run["would_order"] == [SERIAL_B, SERIAL]
    assert dry_run["started_on"] == "2027-06-10"
    assert all(
        (start_, count) == (12, 3)
        for c in caps.values()
        for start_, count, _ in c.reads
    )


async def test_simulated_year_makes_no_writes_and_no_repairs(
    hass: HomeAssistant,
) -> None:
    """A year across both 2027 transitions, with the inverter never applying
    DST itself: the policy proposes steps, the observer never writes, and
    Phase 0 raises no Repairs issue."""
    time_ = VirtualTime(datetime(2027, 1, 1, 8, 0, 20, tzinfo=UTC))
    # The inverter runs on standard time all year, drifting slowly.
    capability = FakeCapability(time_)
    observer, _ = await _observer(
        hass, time_, {SERIAL: _inverter()}, {SERIAL: capability}
    )
    # Persistence is covered by the Store round-trip test; here it would only
    # spend minutes in the mock Store. Ticks are driven directly (the cadence
    # gate is covered elsewhere) so asyncio debug task bookkeeping stays out.
    saves = AsyncMock()
    observer._async_save = saves
    end = datetime(2028, 1, 1, tzinfo=UTC)
    proposals = 0
    ticks = 0
    while time_.now < end:
        winter = time_.now.astimezone(LA).utcoffset() == timedelta(hours=-8)
        capability.error = timedelta(0) if winter else -HOUR
        await observer._async_tick()
        ticks += 1
        assert observer._ticks == ticks
        report = observer._reports[SERIAL]
        proposals += sum(
            1 for m in report.members if type(m.decision).__name__ == "WriteRequest"
        )
        time_.advance(max(report.next_tick_due - time_.now, timedelta(seconds=60)))
    assert proposals > 0  # it would have stepped; observe mode never does
    assert saves.await_count > 0
    assert all(start == 12 and count == 3 for start, count, _ in capability.reads)
    issues = ir.async_get(hass).issues
    assert not [key for key in issues if key[0] == DOMAIN]


async def test_diagnostics_section_aliases_members_and_attaches_words(
    hass: HomeAssistant,
) -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    observer, _ = await _observer(
        hass, time_, {SERIAL: _inverter()}, {SERIAL: FakeCapability(time_)}
    )
    assert await _tick(hass, observer)
    section, words = observer.diagnostics(
        lambda serial: "SN_1" if serial == SERIAL else None
    )
    dump = json.dumps(section)
    assert SERIAL not in dump
    assert section["mode"] == "observe"
    member = section["scopes"][0]["members"]["SN_1"]
    assert member["reading"]["bucket"] == "in_sync"
    assert member["state"]["version"] == 1
    assert words == {"SN_1": list(encode_clock(datetime(2027, 6, 10, 9, 0, 20)))}


async def test_hybrid_entry_is_observed_as_hybrid(hass: HomeAssistant) -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, tzinfo=UTC))
    observer, _ = await _observer(
        hass,
        time_,
        {SERIAL: _inverter()},
        {SERIAL: FakeCapability(time_)},
        connection_type=CONNECTION_TYPE_HYBRID,
    )
    assert await _tick(hass, observer)
    assert observer._managers[SERIAL]._hybrid is True


# ---------------------------------------------------------------------------
# Sensor
# ---------------------------------------------------------------------------


def _sensor_coordinator(local_path: Any, observer: Any = None) -> MagicMock:
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.get_device_info.return_value = None
    coordinator.has_local_register_path.return_value = local_path
    coordinator.data = {"devices": {SERIAL: _inverter()}}
    coordinator._clock_observer = observer
    return coordinator


@pytest.mark.parametrize(
    ("local_path", "created"),
    [(True, 1), (False, 0), (None, 0), (MagicMock(), 0)],
)
def test_clock_offset_sensor_needs_a_configured_local_path(
    local_path: Any, created: int
) -> None:
    sensors = _create_clock_offset_sensors(_sensor_coordinator(local_path), SERIAL)
    assert len(sensors) == created


async def test_clock_offset_sensor_reports_the_observer_view(
    hass: HomeAssistant,
) -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    capability = FakeCapability(time_, error=timedelta(seconds=42))
    observer, _ = await _observer(
        hass, time_, {SERIAL: _inverter()}, {SERIAL: capability}
    )
    coordinator = _sensor_coordinator(True, observer)
    (sensor,) = _create_clock_offset_sensors(coordinator, SERIAL)

    assert isinstance(sensor, EG4InverterClockOffsetSensor)
    assert sensor.unique_id == f"{SERIAL}_inverter_clock_offset"
    assert sensor.entity_registry_enabled_default is False
    assert sensor.entity_category is EntityCategory.DIAGNOSTIC
    assert sensor.translation_key == "inverter_clock_offset"
    assert not hasattr(sensor, "_attr_entity_id")
    # No reading yet: unavailable, not zero.
    assert sensor.available is False
    assert sensor.native_value is None

    assert await _tick(hass, observer)
    assert sensor.available is True
    assert sensor.native_value == pytest.approx(42, abs=1.5)
    attributes = sensor.extra_state_attributes
    assert attributes is not None
    assert "offset_s" not in attributes
    assert {"bucket", "rtt_s", "read_at", "drift_s_per_day"} <= set(attributes)
    assert {"projected_trims_per_year", "projection_threshold_s"} <= set(attributes)

    # A stale reading is withdrawn rather than shown as current.
    time_.advance(timedelta(hours=4))
    assert sensor.available is False
    # A device error makes it unavailable even with a fresh reading.
    time_.advance(-timedelta(hours=4))
    coordinator.data["devices"][SERIAL]["error"] = "offline"
    assert sensor.available is False


def test_clock_offset_sensor_ignores_a_missing_or_foreign_observer() -> None:
    for observer in (None, MagicMock()):
        (sensor,) = _create_clock_offset_sensors(
            _sensor_coordinator(True, observer), SERIAL
        )
        assert sensor.available is False
        assert sensor.native_value is None
        assert sensor.extra_state_attributes is None
