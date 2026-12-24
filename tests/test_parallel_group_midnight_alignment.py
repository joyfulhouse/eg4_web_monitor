"""Group daily sums must not mix members on different counter days (#779).

Production replay (HYBRID, 3.5.2-beta.4, three consecutive local midnights):
HA saw the FlexBOSS21's daily counters drop to 0 about ten seconds before the
18kPV's. For one poll the group published ``0 + <18kPV previous-day value>``.
HA's recorder treats both the drop to that value and the later drop to 0 as
meter resets, so the intermediate value was added to the statistics sum each
night (+10 to +14 kWh on charging and discharging on that install). Values
below are the 12-16 sequence: 14.4 + 14.3 = 28.7, then 0 + 14.3, then 0 + 0.

The scenarios after the replay come from two rounds of independent review of
PR #780.
"""

from datetime import timedelta
from unittest.mock import Mock, patch

import pytest
from homeassistant.components.sensor import recorder
from pylxpweb.devices import ParallelGroup
from pylxpweb.transports.data import InverterEnergyData, InverterRuntimeData
from pytest_homeassistant.common import MockConfigEntry, MockEntityPlatform

from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.coordinator_mappings import (
    _build_energy_sensor_mapping,
)
from custom_components.eg4_web_monitor.group_day_alignment import (
    HISTORY_TTL,
    MAX_HOLD,
    GroupDayState,
    withhold_staggered_daily_resets,
)
from custom_components.eg4_web_monitor.sensor import EG4InverterSensor
from tests.conftest import make_real_inverter

SERIALS = ("SYNTH00001", "SYNTH00002")
BALANCE = ("yield", "discharging", "grid_import", "charging", "grid_export")


def _energy(charge, discharge=0.0, pv=0.0):
    return InverterEnergyData(
        pv_energy_today=pv,
        pv_energy_total=100.0 + pv,
        charge_energy_today=charge,
        discharge_energy_today=discharge,
        grid_import_today=0.0,
        grid_export_today=0.0,
        charge_energy_total=1000.0 + charge,
        discharge_energy_total=900.0 + discharge,
        grid_import_total=10.0,
        grid_export_total=10.0,
    )


@pytest.fixture
def clock():
    """Drive the alignment module's clock without touching HA's event loop."""
    now = [100.0]
    with patch(
        "custom_components.eg4_web_monitor.group_day_alignment.monotonic",
        side_effect=lambda: now[0],
    ):
        yield now


class _Group:
    """The real coordinator group path for one mode, with two members."""

    def __init__(self, hass, mode):
        self.mode = mode
        self.entry = MockConfigEntry(
            domain=DOMAIN,
            data={"connection_type": mode, "username": "test", "password": "test"},
        )
        self.entry.add_to_hass(hass)
        self.coord = EG4DataUpdateCoordinator(hass, self.entry)
        self.coord.update_interval = None
        self.coord.get_device_info = Mock(return_value=None)
        self.group = ParallelGroup(Mock(), Mock(), "A", SERIALS[0])
        self.group.inverters = [
            make_real_inverter(serial, runtime=InverterRuntimeData(pv_total_power=0))
            for serial in SERIALS
        ]

    async def publish(self, *members, unhealthy=None):
        """Publish ``(charge, discharge[, pv])`` per member.

        ``unhealthy`` marks a member error (LOCAL) or lost (HYBRID) for the poll.
        """
        devices = {}
        for inverter, values in zip(self.group.inverters, members, strict=True):
            snapshot = _energy(*values)
            inverter._transport_energy = snapshot
            inverter._transport_runtime = (
                None
                if inverter.serial_number == unhealthy
                else InverterRuntimeData(pv_total_power=0)
            )
            devices[inverter.serial_number] = {
                "type": "inverter",
                "parallel_number": 1,
                "sensors": {
                    "pv_total_power": 0,
                    **_build_energy_sensor_mapping(snapshot),
                },
            }
            if inverter.serial_number == unhealthy:
                devices[inverter.serial_number]["error"] = "link down"
        if self.mode == "local":
            await self.coord._process_local_parallel_groups({"devices": devices})
        else:
            self.group._energy = self.group._compute_energy_from_inverters()
            devices[
                "parallel_group_a"
            ] = await self.coord._process_parallel_group_object(self.group)
        self.coord.async_set_updated_data({"devices": devices})
        return devices["parallel_group_a"]["sensors"]


@pytest.fixture
async def group(hass, request):
    built = _Group(hass, request.param)
    yield built
    await built.coord.async_shutdown()


BOTH = pytest.mark.parametrize("group", ["local", "hybrid"], indirect=True)


@BOTH
async def test_staggered_member_reset_is_withheld(hass, group):
    """One member reset, one still on yesterday: no mixed-day group value."""
    before = await group.publish((14.4, 11.5), (14.3, 11.6))
    assert before["charging"] == pytest.approx(28.7)
    assert before["discharging"] == pytest.approx(23.1)

    mixed = await group.publish((0.0, 0.0), (14.3, 11.6))
    for key in (*BALANCE, "consumption"):
        assert mixed[key] is None, key
    # Lifetime counters never reset at midnight and stay published.
    assert mixed["charging_lifetime"] == pytest.approx(2014.3)

    aligned = await group.publish((0.0, 0.0), (0.1, 0.0))
    assert aligned["charging"] == pytest.approx(0.1)
    assert aligned["discharging"] == 0
    assert aligned["grid_import"] == 0

    later = await group.publish((0.3, 0.2), (0.4, 0.1))
    assert later["charging"] == pytest.approx(0.7)


@BOTH
async def test_withheld_sum_survives_several_polls(hass, group):
    """The lagging member may need several polls; new-day energy keeps it held."""
    await group.publish((14.4, 0.0), (14.3, 0.0))
    for early in (0.0, 0.1, 0.2):
        held = await group.publish((early, 0.0), (14.3, 0.0))
        assert held["charging"] is None
    # The lagging member's own day can still advance before it resets.
    held = await group.publish((0.2, 0.0), (14.4, 0.0))
    assert held["charging"] is None
    aligned = await group.publish((0.2, 0.0), (0.0, 0.0))
    assert aligned["charging"] == pytest.approx(0.2)


@BOTH
async def test_reset_member_that_ticks_up_is_remembered(hass, group):
    """Review 1A and 2-2: a reset member stays reset while it counts up again.

    Even back at its pre-drop value, it must not be expected to reset twice.
    """
    await group.publish((0.1, 0.0), (10.0, 0.0))
    assert (await group.publish((0.0, 0.0), (10.0, 0.0)))["charging"] is None
    for _ in range(2):
        assert (await group.publish((0.1, 0.0), (10.0, 0.0)))["charging"] is None
    aligned = await group.publish((0.1, 0.0), (0.0, 0.0))
    assert aligned["charging"] == pytest.approx(0.1)


@BOTH
async def test_asymmetric_members_withhold_consumption(hass, group):
    """Review 2A: PV on one member, discharge on the other, no shared key."""
    before = await group.publish((0.0, 0.0, 15.0), (0.0, 10.0, 0.0))
    assert before["consumption"] == pytest.approx(25.0)
    mixed = await group.publish((0.0, 0.0, 0.0), (0.0, 10.0, 0.0))
    assert mixed["consumption"] is None
    assert mixed["discharging"] is None
    aligned = await group.publish((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
    assert aligned["consumption"] == 0


@BOTH
async def test_unhealthy_poll_does_not_move_the_history(hass, group):
    """Review 3: values from an unpublished lost or stale poll are ignored."""
    await group.publish((0.0, 0.0), (14.3, 0.0))
    await group.publish((0.1, 0.0), (14.3, 0.0), unhealthy=SERIALS[1])
    recovered = await group.publish((0.1, 0.0), (0.0, 0.0))
    assert recovered["charging"] == pytest.approx(0.1)


@BOTH
async def test_mid_day_drop_then_other_member_resets_first(hass, group, clock):
    """Review 4: a stale mid-day drop must not pass a mixed midnight value."""
    await group.publish((6.0, 0.0), (8.0, 0.0))
    assert (await group.publish((0.0, 0.0), (8.0, 0.0)))["charging"] is None
    clock[0] += MAX_HOLD + 1
    # The hold expired: the member's restarted counter is accepted.
    assert (await group.publish((3.0, 0.0), (12.0, 0.0)))["charging"] == 15.0
    # Midnight: the other member resets first. That is a fresh rollover.
    clock[0] += 60
    assert (await group.publish((3.0, 0.0), (0.0, 0.0)))["charging"] is None
    assert (await group.publish((0.0, 0.0), (0.1, 0.0)))["charging"] == 0.1


@BOTH
async def test_simultaneous_reset_and_idle_member_publish(hass, group):
    """Ordinary rollovers, and members with nothing to reset, are unaffected."""
    await group.publish((14.4, 0.0), (14.3, 0.0))
    both = await group.publish((0.0, 0.0), (0.0, 0.0))
    assert both["charging"] == 0

    # A member whose counters stayed at 0 all day has nothing to reset.
    await group.publish((5.0, 0.0), (0.0, 0.0))
    alone = await group.publish((0.0, 0.0), (0.0, 0.0))
    assert alone["charging"] == 0


@BOTH
async def test_one_counter_stepping_down_is_not_a_reset(hass, group):
    """Review 2-1: a member's other counters holding means it has not reset."""
    await group.publish((14.0, 0.8), (5.0, 0.0))
    published = await group.publish((14.0, 0.7), (5.1, 0.0))
    assert published["charging"] == pytest.approx(19.1)
    assert published["discharging"] == pytest.approx(0.7)


@BOTH
async def test_a_trickle_counter_does_not_hide_a_reset(hass, group):
    """A near-zero counter that does not drop still lets the member reset."""
    await group.publish((14.4, 0.1), (14.3, 0.0))
    assert (await group.publish((0.0, 0.1), (14.3, 0.0)))["charging"] is None
    assert (await group.publish((0.0, 0.1), (0.0, 0.0)))["charging"] == 0


@BOTH
async def test_stale_history_after_a_long_gap_does_not_hold(hass, group, clock):
    """History from before a long outage cannot start a rollover."""
    await group.publish((10.0, 0.0), (9.0, 0.0))
    clock[0] += 14 * 3600
    published = await group.publish((3.0, 0.0), (12.0, 0.0))
    assert published["charging"] == pytest.approx(15.0)


@BOTH
async def test_hold_is_bounded(hass, group, clock):
    """A member that never catches up is accepted after the hold window."""
    await group.publish((6.0, 0.0), (5.0, 0.0))
    assert (await group.publish((0.0, 0.0), (5.1, 0.0)))["charging"] is None
    # A member back at its old level does not release the hold early.
    clock[0] += MAX_HOLD - 1
    assert (await group.publish((6.1, 0.0), (5.2, 0.0)))["charging"] is None
    clock[0] += 2
    accepted = await group.publish((6.2, 0.0), (5.3, 0.0))
    assert accepted["charging"] == pytest.approx(11.5)
    assert (await group.publish((6.3, 0.0), (5.4, 0.0)))["charging"] == (
        pytest.approx(11.7)
    )


def _members(*rows):
    return {
        f"M{index}": dict(zip(BALANCE, row, strict=True))
        for index, row in enumerate(rows)
    }


def _sums(members):
    return {key: sum(member[key] for member in members.values()) for key in BALANCE} | {
        "consumption": 1.0
    }


def test_three_members_close_only_when_all_have_reset(clock):
    """Review 1A, three members: every member with energy must reset first."""
    state = GroupDayState()
    sequence = [
        ((0, 0, 0, 0.1, 0), (0, 0, 0, 10, 0), (0, 0, 0, 10, 0), False),
        ((0, 0, 0, 0.0, 0), (0, 0, 0, 10, 0), (0, 0, 0, 10, 0), True),
        ((0, 0, 0, 0.1, 0), (0, 0, 0, 0.0, 0), (0, 0, 0, 10, 0), True),
        ((0, 0, 0, 0.1, 0), (0, 0, 0, 0.0, 0), (0, 0, 0, 0.0, 0), False),
    ]
    for *rows, withheld in sequence:
        members = _members(*rows)
        sensors = _sums(members)
        withhold_staggered_daily_resets(state, sensors, members)
        assert (sensors["charging"] is None) is withheld, rows
        assert (sensors["consumption"] is None) is withheld, rows


def test_missing_member_value_is_not_history(clock):
    """A ``None`` reading neither starts a rollover nor erases history."""
    state = GroupDayState()
    members = _members((0, 0, 0, 14.4, 0), (0, 0, 0, 14.3, 0))
    withhold_staggered_daily_resets(state, _sums(members), members)
    gap = _members((0, 0, 0, 0.0, 0), (0, 0, 0, 14.3, 0))
    gap["M1"]["charging"] = None
    sensors = {key: None for key in BALANCE} | {"consumption": None}
    withhold_staggered_daily_resets(state, sensors, gap)
    mixed = _members((0, 0, 0, 0.0, 0), (0, 0, 0, 14.3, 0))
    sensors = _sums(mixed)
    withhold_staggered_daily_resets(state, sensors, mixed)
    assert sensors["charging"] is None


@pytest.mark.parametrize("group", ["hybrid"], indirect=True)
async def test_recorder_sum_counts_one_reset(hass, group):
    """HA's statistics compiler on the published entity: no phantom kWh."""
    sensor = EG4InverterSensor(
        group.coord, "parallel_group_a", "charging", "parallel_group"
    )
    sensor.entity_id = "sensor.group_charging"
    sensor._attr_entity_registry_enabled_default = True
    await group.publish((14.4, 0.0), (14.3, 0.0))
    platform = MockEntityPlatform(hass, domain="sensor", platform_name=DOMAIN)
    platform.config_entry = group.entry
    await platform.async_add_entities([sensor])
    states = [hass.states.get(sensor.entity_id)]
    for values in (((0.0, 0.0), (14.3, 0.0)), ((0.0, 0.0), (0.0, 0.0))):
        await group.publish(*values)
        states.append(hass.states.get(sensor.entity_id))
    assert [state.state for state in states] == ["28.7", "unknown", "0.0"]

    start = states[0].last_updated
    with (
        patch.object(recorder, "get_instance", return_value=Mock(entity_filter=None)),
        patch.object(
            recorder.history,
            "get_full_significant_states_with_session",
            return_value={sensor.entity_id: states},
        ),
        patch.object(recorder.statistics, "get_metadata_with_session", return_value={}),
        patch.object(
            recorder.statistics,
            "get_latest_short_term_statistics_with_session",
            return_value={
                sensor.entity_id: [{"state": 28.7, "sum": 0, "last_reset": None}]
            },
        ),
    ):
        result = await hass.async_add_executor_job(
            recorder.compile_statistics,
            hass,
            Mock(),
            start,
            start + timedelta(minutes=5),
            {},
        )
    # Without the fix the published series is 28.7, 14.3, 0.0 and adds 14.3.
    assert result.platform_stats[0]["stat"]["sum"] == pytest.approx(0.0)
    await platform.async_remove_entity(sensor.entity_id)


def test_member_first_reported_this_poll_is_expected(clock):
    """Review 2-3: a counter missing from the previous poll still counts."""
    state = GroupDayState()
    first = _members((0, 0, 0, 14.4, 0), (0, 0, 0, 14.3, 0))
    first["M1"]["charging"] = None
    withhold_staggered_daily_resets(state, {}, first)
    clock[0] += 5
    mixed = _members((0, 0, 0, 0.0, 0), (0, 0, 0, 14.3, 0))
    sensors = _sums(mixed)
    withhold_staggered_daily_resets(state, sensors, mixed)
    assert sensors["charging"] is None


def test_unreported_counter_expires(clock):
    """Review 2-3: a counter unreported past the TTL cannot register a drop."""
    state = GroupDayState()
    members = _members((0, 0, 0, 5.0, 0), (0, 0, 0, 14.3, 0))
    withhold_staggered_daily_resets(state, _sums(members), members)
    gap = _members((0, 0, 0, 5.0, 0), (0, 0, 0, 14.3, 0))
    gap["M1"]["charging"] = None
    for _ in range(HISTORY_TTL // 60 + 1):
        clock[0] += 60
        withhold_staggered_daily_resets(state, {}, gap)
    clock[0] += 60
    later = _members((0, 0, 0, 5.0, 0), (0, 0, 0, 2.0, 0))
    sensors = _sums(later)
    withhold_staggered_daily_resets(state, sensors, later)
    assert sensors["charging"] == pytest.approx(7.0)


def test_member_leaving_during_a_rollover_is_not_awaited(clock):
    """A member that left the group cannot hold the window open."""
    state = GroupDayState()
    rows = ((0, 0, 0, 9.0, 0), (0, 0, 0, 8.0, 0), (0, 0, 0, 7.0, 0))
    for rows, withheld in (
        (rows, False),
        (((0, 0, 0, 0.0, 0), rows[1], rows[2]), True),
        (((0, 0, 0, 0.0, 0), (0, 0, 0, 0.0, 0)), False),
    ):
        clock[0] += 5
        members = _members(*rows)
        sensors = _sums(members)
        withhold_staggered_daily_resets(state, sensors, members)
        assert (sensors["charging"] is None) is withheld, rows
