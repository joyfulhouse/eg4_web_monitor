"""Observe-only inverter clock discipline wiring (#728 Phase 0).

Everything here is offline. The fake capability answers H12-H14 from a
virtual inverter clock and fails the test if anything tries to write.
"""

from __future__ import annotations

import asyncio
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
from homeassistant.util import dt as dt_util
from pylxpweb.clock import (
    CLOCK_WRITE_SCOPE,
    ClockUnavailable,
    ClockWriteNotPermitted,
    DeviceClockState,
    Phase,
    TransportKind,
    encode_clock,
)
from pytest_homeassistant.common import (
    MockConfigEntry,
    MockEntityPlatform,
    async_fire_time_changed,
)

from custom_components.eg4_web_monitor import diagnostics

from custom_components.eg4_web_monitor.clock_discipline import (
    CLOCK_FAMILIES,
    CLOCK_STORAGE_KEY,
    ClockObserver,
    ClockScope,
    EndpointBusClockPort,
    async_remove_clock_store,
    clock_scopes,
)
from custom_components.eg4_web_monitor.const import (
    CONF_PLANT_ID,
    CONNECTION_TYPE_DONGLE,
    CONNECTION_TYPE_HTTP,
    CONNECTION_TYPE_HYBRID,
    CONNECTION_TYPE_LOCAL,
    DOMAIN,
    INVERTER_FAMILY_EG4_HYBRID,
    INVERTER_FAMILY_EG4_OFFGRID,
    INVERTER_FAMILY_LXP,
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
        self.in_poll_turn = False
        self.in_priority_transaction = False
        # (start, count, inside a poll-class turn, inside a priority transaction)
        self.reads: list[tuple[int, int, bool, bool]] = []
        self.fail: Exception | None = None
        # Drops the link once the turn is held (the queued-behind-a-poll race).
        self.drop_in_turn = False

    @asynccontextmanager
    async def _poll_turn(self) -> AsyncIterator[None]:
        self.in_poll_turn = True
        if self.drop_in_turn:
            self.is_connected = False
        try:
            yield
        finally:
            self.in_poll_turn = False

    @asynccontextmanager
    async def _priority(self) -> AsyncIterator[None]:
        self.in_priority_transaction = True
        try:
            yield
        finally:
            self.in_priority_transaction = False

    def poll_transaction(self) -> Any:
        return self._poll_turn()

    def transaction(self) -> Any:
        return self._priority()

    async def read_parameters(self, start: int, count: int) -> dict[int, int]:
        self.reads.append(
            (start, count, self.in_poll_turn, self.in_priority_transaction)
        )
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


async def test_port_times_the_read_inside_a_poll_class_turn() -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    capability = FakeCapability(time_)
    port = EndpointBusClockPort(
        lambda: capability, wall=time_.wall, monotonic=time_.monotonic
    )
    raw = await port.read_words()
    # Inside a poll-class turn, never the write-priority transaction.
    assert capability.reads == [(12, 3, True, False)]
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


async def test_port_rechecks_the_link_inside_the_turn() -> None:
    """The link can drop while the read queues; it must not read (reconnect)."""
    time_ = VirtualTime(datetime(2027, 6, 10, 16, tzinfo=UTC))
    capability = FakeCapability(time_)
    capability.drop_in_turn = True
    port = EndpointBusClockPort(lambda: capability, wall=time_.wall)
    with pytest.raises(ClockUnavailable, match="not connected"):
        await port.read_words()
    assert capability.reads == []


async def test_port_contains_a_closed_capability_and_resolver_faults() -> None:
    """``is_connected`` on a closed capability raises; so can the resolver."""

    class Closed:
        transport_type = "modbus_tcp"

        @property
        def is_connected(self) -> bool:
            raise RuntimeError("Endpoint capability is closed")

    port = EndpointBusClockPort(lambda: Closed())  # type: ignore[arg-type,return-value]
    with pytest.raises(ClockUnavailable, match="RuntimeError"):
        await port.read_words()

    def broken() -> Any:
        raise RuntimeError("registry gone")

    assert EndpointBusClockPort(broken).transport_kind is TransportKind.UNKNOWN
    with pytest.raises(ClockUnavailable, match="RuntimeError"):
        await EndpointBusClockPort(broken).read_words()


async def test_port_missing_words_and_readback_admission() -> None:
    capability = MagicMock()
    capability.is_connected = True
    fake = FakeCapability(VirtualTime(datetime(2027, 1, 1, tzinfo=UTC)))
    capability.transaction = fake.transaction
    capability.poll_transaction = fake.poll_transaction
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


def test_scopes_cover_documented_family_local_inverters_and_groups() -> None:
    devices = {
        SERIAL: _inverter(),
        SERIAL_B: _inverter(),
        "2222222222": _inverter(),
        "3333333333": _inverter(INVERTER_FAMILY_EG4_OFFGRID),
        "4444444444": _inverter(INVERTER_FAMILY_LXP),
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
            group_members=(SERIAL, SERIAL_B),
        ),
        ClockScope(key="2222222222", kind="inverter", members=("2222222222",)),
        ClockScope(key="3333333333", kind="inverter", members=("3333333333",)),
        ClockScope(key="4444444444", kind="inverter", members=("4444444444",)),
    ]


def test_clock_families_are_the_documented_inverter_families() -> None:
    """#728: exactly the families whose dumps document H12-H14 as HOLD_TIME."""
    assert (
        frozenset(
            {
                INVERTER_FAMILY_EG4_HYBRID,
                INVERTER_FAMILY_LXP,
                INVERTER_FAMILY_EG4_OFFGRID,
            }
        )
        == CLOCK_FAMILIES
    )


async def test_lxp_18kpv_on_a_local_dongle_is_observed(hass: HomeAssistant) -> None:
    """#728 (pjv): an 18kPV reported as LXP, code 44, gets a scope and ticks.

    Before the fix the family gate admitted EG4_HYBRID only, so this unit had
    ``scopes: []`` and ``ticks: 0`` in diagnostics. The read stays observe-only:
    the fake inverter raises on any write.
    """
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    capability = FakeCapability(time_)
    device = {
        "type": "inverter",
        "model": "18kPV",
        "features": {"inverter_family": INVERTER_FAMILY_LXP, "device_type_code": 44},
        "sensors": {"firmware_version": "fAAB-2727"},
    }
    observer, _ = await _observer(
        hass,
        time_,
        {SERIAL: device},
        {SERIAL: capability},
        connection_type=CONNECTION_TYPE_DONGLE,
    )
    assert clock_scopes({SERIAL: device}, lambda serial: True) == [
        ClockScope(key=SERIAL, kind="inverter", members=(SERIAL,))
    ]
    assert await _tick(hass, observer)
    assert capability.reads == [(12, 3, True, False)]
    view = observer.member_view(SERIAL)
    assert view is not None
    assert view["bucket"] == "in_sync"
    assert abs(view["offset_s"]) < 1


@pytest.mark.parametrize("family", ["UNKNOWN", "EG4_FUTURE", "lxp", ["LXP"]])
async def test_an_undocumented_family_is_never_read(
    hass: HomeAssistant, family: Any
) -> None:
    """Fail closed: a family without documented H12-H14 gets no scope or read."""
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    capability = FakeCapability(time_)
    devices = {SERIAL: _inverter(family)}
    assert clock_scopes(devices, lambda serial: True) == []
    observer, _ = await _observer(hass, time_, devices, {SERIAL: capability})
    await _tick(hass, observer)
    assert capability.reads == []
    assert observer.member_view(SERIAL) is None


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
    assert capability.reads == [(12, 3, True, False)]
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
    section, _ = observer.diagnostics(lambda serial: serial, str)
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
        for start_, count, _, _ in c.reads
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
    assert all(start == 12 and count == 3 for start, count, *_ in capability.reads)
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
    section, raw = observer.diagnostics(
        lambda serial: "SN_1" if serial == SERIAL else None, str
    )
    dump = json.dumps(section, default=str)
    assert SERIAL not in dump
    assert section["mode"] == "observe"
    assert section["time_zone"] == "America/Los_Angeles"
    member = section["scopes"][0]["members"]["SN_1"]
    assert member["reading"]["bucket"] == "in_sync"
    assert member["state"]["version"] == 1
    assert section["scopes"][0]["scope"] == "SN_1"
    assert raw == {
        "SN_1": {
            "words": list(encode_clock(datetime(2027, 6, 10, 9, 0, 20))),
            "inverter_wall": "2027-06-10T09:00:20.500000",  # +0.5 s centring
        }
    }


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


# ---------------------------------------------------------------------------
# Review round 1 regressions (#788)
# ---------------------------------------------------------------------------


def test_clock_write_scope_is_empty_in_this_release() -> None:
    """The keeper row's 'nothing writes them' rests on this, so assert it."""
    assert dict(CLOCK_WRITE_SCOPE) == {}


@pytest.mark.parametrize(
    "features",
    [
        {"inverter_family": None},
        {"inverter_family": "UNKNOWN"},
        {},
        None,
    ],
)
def test_scopes_skip_an_unresolved_family(features: Any) -> None:
    device: dict[str, Any] = {"type": "inverter", "sensors": {}}
    if features is not None:
        device["features"] = features
    assert clock_scopes({SERIAL: device}, lambda serial: True) == []


def test_partial_group_keeps_the_whole_group_and_its_primary() -> None:
    """Indep #4: an uncovered member is never dropped from the group."""
    devices = {
        SERIAL: _inverter(),
        SERIAL_B: _inverter("UNKNOWN"),
        "parallel_group_a": {
            "type": "parallel_group",
            "member_serials": [SERIAL, SERIAL_B],
            "first_device_serial": SERIAL_B,
        },
    }
    (scope,) = clock_scopes(devices, lambda serial: True)
    assert scope.members == (SERIAL,)  # only the covered member is read
    assert scope.group_members == (SERIAL, SERIAL_B)
    assert scope.primary == SERIAL_B


async def _settled_group(
    hass: HomeAssistant, devices: dict[str, Any], caps: dict[str, FakeCapability]
) -> tuple[ClockObserver, VirtualTime, Any]:
    """An observer whose stale group has settled, so a DST step is proposed."""
    time_ = next(iter(caps.values())).time
    observer, coordinator = await _observer(hass, time_, devices, caps)
    old = DeviceClockState.initial(time_.now - 3 * HOUR).to_dict()
    observer._persisted = {"members": dict.fromkeys(caps, old)}
    observer._loaded = True
    assert await _tick(hass, observer)
    time_.advance(timedelta(minutes=11))
    observer._next_due_mono = None
    assert await _tick(hass, observer)
    return observer, time_, coordinator


async def test_partial_group_dry_run_fails_preflight_over_the_whole_group(
    hass: HomeAssistant,
) -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    devices = {
        SERIAL: _inverter(),
        SERIAL_B: _inverter("UNKNOWN"),
        "parallel_group_a": {
            "type": "parallel_group",
            "member_serials": [SERIAL, SERIAL_B],
            "first_device_serial": SERIAL_B,
        },
    }
    caps = {SERIAL: FakeCapability(time_, -HOUR), SERIAL_B: FakeCapability(time_)}
    observer, _, _ = await _settled_group(hass, devices, caps)
    dry_run = observer._group_dry_runs["parallel_group_a"]
    assert dry_run["proposed_by"] == [SERIAL]
    assert dry_run["preflight"]["ok"] is False
    assert SERIAL_B in dry_run["preflight"]["members"]
    # The order covers the whole group, primary first.
    assert dry_run["would_order"] == [SERIAL_B, SERIAL]
    assert caps[SERIAL_B].reads == []  # an out-of-scope family is never read


@pytest.mark.parametrize("name", [None, "", "Invalid/Zone"])
async def test_unresolvable_time_zone_suspends_observation(
    hass: HomeAssistant, name: str | None
) -> None:
    """Indep #1: fail closed, never evaluate against UTC."""
    time_ = VirtualTime(datetime(2027, 6, 10, 16, tzinfo=UTC))
    capability = FakeCapability(time_)
    observer, _ = await _observer(
        hass, time_, {SERIAL: _inverter()}, {SERIAL: capability}
    )
    hass.config.time_zone = name  # type: ignore[assignment]  # bypasses HA's check
    assert await _tick(hass, observer) is False  # no tick counted
    assert observer._managers == {}
    assert capability.reads == []
    section, _ = observer.diagnostics(lambda serial: "SN_1", str)
    assert section["suspended"] == "time_zone_unavailable"
    assert observer._next_due_mono == pytest.approx(time_.mono + 15 * 60)

    await hass.config.async_set_time_zone("America/Los_Angeles")
    observer._next_due_mono = None
    assert await _tick(hass, observer)
    assert observer.member_view(SERIAL) is not None


async def test_runtime_time_zone_change_rebuilds_with_the_new_zone(
    hass: HomeAssistant,
) -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    capability = FakeCapability(time_, -HOUR)
    observer, _ = await _observer(
        hass, time_, {SERIAL: _inverter()}, {SERIAL: capability}
    )
    assert await _tick(hass, observer)
    start = observer._managers[SERIAL].states[SERIAL].manager_start
    await hass.config.async_set_time_zone("America/New_York")
    time_.advance(2 * HOUR)
    assert await _tick(hass, observer)
    manager = observer._managers[SERIAL]
    assert str(manager._tz) == "America/New_York"
    assert observer._tz is manager._tz  # the dry run uses the same zone
    assert manager.states[SERIAL].manager_start == start  # state carried over


async def test_unchanged_scope_keeps_its_manager_when_another_appears(
    hass: HomeAssistant,
) -> None:
    """Indep #7: a topology change does not reset unchanged scopes."""
    time_ = VirtualTime(datetime(2027, 6, 10, 16, tzinfo=UTC))
    devices: dict[str, Any] = {SERIAL: _inverter()}
    caps = {SERIAL: FakeCapability(time_), "2222222222": FakeCapability(time_)}
    observer, _ = await _observer(hass, time_, devices, caps)
    assert await _tick(hass, observer)
    first = observer._managers[SERIAL]
    devices["2222222222"] = _inverter()
    time_.advance(2 * HOUR)
    assert await _tick(hass, observer)
    assert observer._managers[SERIAL] is first


async def test_member_that_leaves_and_returns_keeps_its_state(
    hass: HomeAssistant,
) -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    devices: dict[str, Any] = {SERIAL: _inverter()}
    observer, _ = await _observer(
        hass, time_, devices, {SERIAL: FakeCapability(time_, -HOUR)}
    )
    observer._async_save = AsyncMock()  # nothing persisted: memory must hold it
    assert await _tick(hass, observer)
    grace = observer._managers[SERIAL].states[SERIAL].grace_until
    assert grace is not None
    del devices[SERIAL]
    time_.advance(timedelta(minutes=20))
    assert not await _tick(hass, observer)  # no scope: nothing to tick
    devices[SERIAL] = _inverter()
    observer._next_due_mono = None
    assert await _tick(hass, observer)
    state = observer._managers[SERIAL].states[SERIAL]
    assert state.grace_until == grace
    assert state.trim_suspend_reason is None


async def test_state_loss_covers_members_discovered_later(
    hass: HomeAssistant, hass_storage
) -> None:
    """Indep #7 / spec L2: the Store loss holds for later discoveries too."""
    hass_storage[f"{CLOCK_STORAGE_KEY}_{ENTRY_ID}"] = {
        "version": 1,
        "minor_version": 1,
        "key": f"{CLOCK_STORAGE_KEY}_{ENTRY_ID}",
        "data": "garbage",
    }
    time_ = VirtualTime(datetime(2027, 6, 10, 16, tzinfo=UTC))
    devices: dict[str, Any] = {SERIAL: _inverter()}
    caps = {SERIAL: FakeCapability(time_), SERIAL_B: FakeCapability(time_)}
    observer, _ = await _observer(hass, time_, devices, caps)
    assert await _tick(hass, observer)
    devices[SERIAL_B] = _inverter()  # family resolved one tick later
    time_.advance(2 * HOUR)
    assert await _tick(hass, observer)
    late = observer._managers[SERIAL_B].states[SERIAL_B]
    assert late.trim_suspend_reason == "state_lost"
    assert late.correct_back_forbidden


async def test_errors_are_pruned_with_their_scope(hass: HomeAssistant) -> None:
    time_ = VirtualTime(datetime(2027, 6, 10, 16, tzinfo=UTC))
    devices: dict[str, Any] = {SERIAL: _inverter()}
    observer, _ = await _observer(hass, time_, devices, {SERIAL: FakeCapability(time_)})
    observer._errors[SERIAL] = "ValueError"
    observer._errors["gone"] = "ValueError"
    del devices[SERIAL]
    assert not await _tick(hass, observer)
    assert observer._errors == {}


async def test_state_change_survives_a_cancelled_tick_via_shutdown(
    hass: HomeAssistant, hass_storage
) -> None:
    """Indep #2 / spec M2: a changed state is dirty at once, not at loop end."""
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    first = FakeCapability(time_)
    hang = FakeCapability(time_)
    observer, coordinator = await _observer(
        hass,
        time_,
        {SERIAL: _inverter(), "2222222222": _inverter()},
        {SERIAL: first, "2222222222": hang},
    )
    assert await _tick(hass, observer)
    assert observer._dirty is False  # saved

    gate = asyncio.Event()
    real_read = hang.read_parameters

    async def stuck(start: int, count: int) -> dict[int, int]:
        await gate.wait()
        return await real_read(start, count)

    hang.read_parameters = stuck  # type: ignore[method-assign]
    first.error = -HOUR  # the first scope enters DST grace this tick
    time_.advance(2 * HOUR)
    observer.maybe_schedule()
    task = observer._task
    assert task is not None
    for _ in range(50):
        if observer._dirty:
            break
        await asyncio.sleep(0)
    assert observer._dirty  # marked before the second scope finished
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await observer.async_shutdown()
    await hass.async_block_till_done()
    saved = hass_storage[f"{CLOCK_STORAGE_KEY}_{ENTRY_ID}"]["data"]["members"]
    assert saved[SERIAL]["phase"] == Phase.DST_GRACE.value


async def test_failed_save_after_a_state_change_is_retried(
    hass: HomeAssistant,
) -> None:
    """The save fails on a tick whose only dirt is its own state change, so
    only the per-scope ``_dirty`` mark can get it persisted later."""
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    capability = FakeCapability(time_)
    observer, _ = await _observer(
        hass, time_, {SERIAL: _inverter()}, {SERIAL: capability}
    )
    saved: list[Any] = []
    fail = False

    async def flaky(data: Any) -> None:
        if fail:
            raise OSError("disk full")
        saved.append(json.loads(json.dumps(data)))

    observer._store.async_save = flaky  # type: ignore[method-assign]
    await observer._async_tick()  # tick 1: build, read, saved
    assert observer._dirty is False
    assert saved[-1]["members"][SERIAL]["phase"] == Phase.IDLE.value

    fail = True
    capability.error = -HOUR  # tick 2: this state change is the only dirt
    time_.advance(2 * HOUR)
    observer._next_due_mono = None
    await observer._async_tick()  # the save fails; logged, not raised
    assert observer._managers[SERIAL].states[SERIAL].phase is Phase.DST_GRACE
    assert observer._dirty is True

    fail = False
    await observer.async_shutdown()  # saves only because _dirty survived
    assert saved[-1]["members"][SERIAL]["phase"] == Phase.DST_GRACE.value
    assert observer._dirty is False


async def test_policy_rejected_read_keeps_the_last_accepted_reading(
    hass: HomeAssistant,
) -> None:
    """Round 2 #1: a 2.5 s round trip is deferred (rtt_too_high) with no
    offset; it must not replace the accepted reading an hour old."""
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    capability = FakeCapability(time_, error=timedelta(seconds=42))
    observer, _ = await _observer(
        hass, time_, {SERIAL: _inverter()}, {SERIAL: capability}
    )
    assert await _tick(hass, observer)
    time_.advance(HOUR)
    real_read = capability.read_parameters

    async def slow(start: int, count: int) -> dict[int, int]:
        result = await real_read(start, count)
        time_.advance(timedelta(seconds=2.5))
        return result

    capability.read_parameters = slow  # type: ignore[method-assign]
    assert await _tick(hass, observer)
    (member,) = observer._reports[SERIAL].members
    assert member.reading is not None and member.offset is None  # rejected
    view = observer.member_view(SERIAL)
    assert view is not None
    assert view["offset_s"] == pytest.approx(42, abs=1.5)
    assert observer.seconds_until_stale(SERIAL) == pytest.approx(2 * 3600, abs=10)
    section, raw = observer.diagnostics(lambda serial: "SN_1", str)
    assert section["scopes"][0]["members"]["SN_1"]["reading"]["offset_s"] == (
        pytest.approx(42, abs=1.5)
    )
    assert "SN_1" in raw


async def test_time_zone_change_drops_the_old_zones_cached_readings(
    hass: HomeAssistant,
) -> None:
    """Round 2 #2: an offset computed for Los Angeles is never served for
    New York, even if the first New York read fails."""
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    capability = FakeCapability(time_)
    observer, _ = await _observer(
        hass, time_, {SERIAL: _inverter()}, {SERIAL: capability}
    )
    assert await _tick(hass, observer)
    assert observer.member_view(SERIAL) is not None
    observer._errors[SERIAL] = "ValueError"
    await hass.config.async_set_time_zone("America/New_York")
    ny = dt_util.get_time_zone("America/New_York")
    observer._sync_managers(observer._scopes and list(observer._scopes), ny)
    assert observer._reports == {}
    assert observer._last_good == {}
    assert observer._errors == {}
    assert observer.member_view(SERIAL) is None

    capability.fail = TimeoutError()
    time_.advance(timedelta(minutes=5))
    observer._next_due_mono = None
    assert await _tick(hass, observer)
    assert observer.member_view(SERIAL) is None


async def test_group_membership_change_drops_the_old_groups_caches(
    hass: HomeAssistant,
) -> None:
    """Round 2 #2: same scope key, new membership: the old dry run, report
    and readings do not carry over; an unchanged scope keeps its caches."""
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    devices: dict[str, Any] = {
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
        "2222222222": FakeCapability(time_),
        "3333333333": FakeCapability(time_),
    }
    observer, _, _ = await _settled_group(hass, devices, caps)
    devices["2222222222"] = _inverter()  # a standalone scope joins
    time_.advance(timedelta(minutes=5))
    observer._next_due_mono = None
    assert await _tick(hass, observer)
    assert "parallel_group_a" in observer._group_dry_runs
    standalone = observer._reports["2222222222"]
    assert "2222222222" in observer._last_good

    devices["3333333333"] = _inverter()
    devices["parallel_group_a"]["member_serials"] = [SERIAL, SERIAL_B, "3333333333"]
    observer._sync_managers(clock_scopes(devices, observer._eligible), observer._tz)
    assert "parallel_group_a" not in observer._group_dry_runs
    assert "parallel_group_a" not in observer._reports
    assert SERIAL not in observer._last_good and SERIAL_B not in observer._last_good
    # The unchanged standalone scope kept its manager, report and reading.
    assert observer._reports["2222222222"] is standalone
    assert "2222222222" in observer._last_good


async def test_cloud_flip_before_the_first_tick_is_kept(hass: HomeAssistant) -> None:
    """Indep #6 / spec M3: HYBRID's first refresh syncs DST before any tick."""
    start = datetime(2027, 6, 10, 16, tzinfo=UTC)
    time_ = VirtualTime(start)
    observer, _ = await _observer(
        hass,
        time_,
        {SERIAL: _inverter()},
        {SERIAL: FakeCapability(time_, -HOUR)},
        connection_type=CONNECTION_TYPE_HYBRID,
    )
    flip = start - timedelta(minutes=5)
    observer.note_cloud_dst_flip(flip)
    assert observer._managers == {}
    assert await _tick(hass, observer)
    assert observer._managers[SERIAL].states[SERIAL].cloud_flip_utc == flip
    assert observer._pending_flip is None


async def test_backward_wall_step_cannot_stall_the_next_tick(
    hass: HomeAssistant,
) -> None:
    """Indep #9: the gap is clamped to the manager's longest cadence."""
    time_ = VirtualTime(datetime(2027, 6, 10, 16, tzinfo=UTC))
    jumper = FakeCapability(time_)
    real_read = jumper.read_parameters

    async def step_back(start: int, count: int) -> dict[int, int]:
        result = await real_read(start, count)
        time_.now -= timedelta(days=30)  # NTP steps the wall, mono unchanged
        return result

    jumper.read_parameters = step_back  # type: ignore[method-assign]
    observer, _ = await _observer(
        hass,
        time_,
        {SERIAL: _inverter(), "2222222222": _inverter()},
        {SERIAL: FakeCapability(time_), "2222222222": jumper},
    )
    assert await _tick(hass, observer)
    assert observer._next_due_mono is not None
    assert observer._next_due_mono - time_.mono <= 3600


async def test_port_uses_the_observer_monotonic_clock(hass: HomeAssistant) -> None:
    """Indep #10b / spec L1: a read during which time advances is accepted."""
    time_ = VirtualTime(datetime(2027, 6, 10, 16, tzinfo=UTC))
    slow = FakeCapability(time_)
    real_read = slow.read_parameters

    async def takes_time(start: int, count: int) -> dict[int, int]:
        result = await real_read(start, count)
        time_.advance(timedelta(milliseconds=300))
        return result

    slow.read_parameters = takes_time  # type: ignore[method-assign]
    observer, _ = await _observer(hass, time_, {SERIAL: _inverter()}, {SERIAL: slow})
    assert await _tick(hass, observer)
    member = observer._reports[SERIAL].members[0]
    assert member.read_error is None
    assert member.reading is not None
    assert member.reading.rtt_s == pytest.approx(0.3)


async def test_one_failed_read_keeps_the_last_fresh_reading(
    hass: HomeAssistant,
) -> None:
    """Indep #8: availability follows reading age, not the last attempt."""
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    capability = FakeCapability(time_, error=timedelta(seconds=42))
    observer, _ = await _observer(
        hass, time_, {SERIAL: _inverter()}, {SERIAL: capability}
    )
    assert await _tick(hass, observer)
    time_.advance(HOUR)
    capability.fail = TimeoutError()
    assert await _tick(hass, observer)
    assert observer._reports[SERIAL].members[0].reading is None
    view = observer.member_view(SERIAL)
    assert view is not None
    assert view["offset_s"] == pytest.approx(42, abs=1.5)
    assert observer.seconds_until_stale(SERIAL) == pytest.approx(2 * 3600, abs=5)
    # A host wall step backward does not keep it alive: age is monotonic.
    time_.mono += 2 * 3600 + 10
    time_.now -= timedelta(days=1)
    assert observer.member_view(SERIAL) is None


async def test_diagnostics_alias_every_serial_and_keep_timestamps(
    hass: HomeAssistant,
) -> None:
    """Indep #5 / spec L3: dry-run serials, unique fallbacks, plant-id years."""
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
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
    observer, _, coordinator = await _settled_group(hass, devices, caps)
    assert "parallel_group_a" in observer._group_dry_runs

    # The real diagnostics pipeline, with a plant id equal to the year.
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_PLANT_ID: "2027"})
    coordinator._clock_observer = observer
    section = diagnostics._inverter_clock(
        coordinator, diagnostics._Redactor(entry, coordinator)
    )
    assert section is not None
    dump = json.dumps(section)
    assert SERIAL not in dump and SERIAL_B not in dump
    assert "parallel_group_a" not in dump
    (scope,) = section["scopes"]
    dry_run = scope["group_dry_run"]
    names = set(scope["members"])
    assert set(dry_run["proposed_by"]) == names
    assert set(dry_run["preflight"]["members"]) == names
    assert set(dry_run["would_order"]) == names
    assert dry_run["at"].startswith("2027-06-10T")  # not "PLANT_1-06-10..."
    assert scope["tick_at"].startswith("2027-")
    first = next(iter(scope["members"].values()))
    assert first["state"]["manager_start"].startswith("2027-")
    assert set(section["raw_readings"]) == names

    # Unaliased serials never collide.
    plain, raw = observer.diagnostics(lambda serial: None, str)
    fallback = [*plain["scopes"][0]["members"], plain["scopes"][0]["scope"]]
    assert len(set(fallback)) == 3
    assert all(n.startswith("unaliased_") for n in fallback)
    assert len(raw) == 2


async def test_offset_sensor_follows_ticks_and_expires(hass: HomeAssistant) -> None:
    """Indep #8: a registered entity updates after a tick and at expiry."""
    time_ = VirtualTime(datetime(2027, 6, 10, 16, 0, 20, tzinfo=UTC))
    capability = FakeCapability(time_, error=timedelta(seconds=42))
    observer, _ = await _observer(
        hass, time_, {SERIAL: _inverter()}, {SERIAL: capability}
    )
    coordinator = _sensor_coordinator(True, observer)
    (sensor,) = _create_clock_offset_sensors(coordinator, SERIAL)
    sensor._attr_entity_registry_enabled_default = True
    platform = MockEntityPlatform(hass, domain="sensor", platform_name=DOMAIN)
    await platform.async_add_entities([sensor])
    await hass.async_block_till_done()
    assert hass.states.get(sensor.entity_id).state == "unavailable"

    assert await _tick(hass, observer)  # no coordinator update in between
    state = hass.states.get(sensor.entity_id)
    assert float(state.state) == pytest.approx(42, abs=1.5)
    assert sensor._cancel_expiry is not None  # armed for the reading's expiry

    # Age the reading past 3 h with no further tick: the timer re-evaluates.
    time_.advance(timedelta(hours=3, seconds=5))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=3, seconds=5))
    await hass.async_block_till_done()
    assert hass.states.get(sensor.entity_id).state == "unavailable"
    assert sensor._cancel_expiry is None  # fired

    # Removed mid-window: the pending expiry timer is cancelled too.
    observer._next_due_mono = None
    assert await _tick(hass, observer)
    assert sensor._cancel_expiry is not None
    await platform.async_reset()
    assert observer._listeners == []
    assert sensor._cancel_expiry is None
