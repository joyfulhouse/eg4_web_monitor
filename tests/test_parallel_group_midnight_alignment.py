"""Group daily sums must not mix members on different counter days.

Production replay (HYBRID, 3.5.2-beta.4, three consecutive local midnights):
the FlexBOSS21's daily counters reset about ten seconds before the 18kPV's.
For one poll the group published ``0 + <18kPV previous-day value>``. HA's
recorder treats both the drop to that value and the later drop to 0 as meter
resets, so the intermediate value was added to the statistics sum each night
(+10 to +14 kWh on charging and discharging). Values below are the 12-16
sequence: 14.4 + 14.3 = 28.7, then 0 + 14.3, then 0 + 0.
"""

from datetime import timedelta
from unittest.mock import Mock, patch

import pytest
from homeassistant.components.sensor import recorder
from homeassistant.core import State
from homeassistant.util import dt as dt_util
from pylxpweb.devices import ParallelGroup
from pylxpweb.transports.data import InverterEnergyData, InverterRuntimeData
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.coordinator_mappings import (
    _build_energy_sensor_mapping,
)
from tests.conftest import make_real_inverter

SERIALS = ("SYNTH00001", "SYNTH00002")


def _energy(charge, discharge=0.0):
    return InverterEnergyData(
        pv_energy_today=0.0,
        pv_energy_total=100.0,
        charge_energy_today=charge,
        discharge_energy_today=discharge,
        grid_import_today=0.0,
        grid_export_today=0.0,
        charge_energy_total=1000.0 + charge,
        discharge_energy_total=900.0 + discharge,
        grid_import_total=10.0,
        grid_export_total=10.0,
    )


async def _recorded_sum(hass, values, previous):
    """Feed one published state series through HA's statistics compiler."""
    start = dt_util.utcnow().replace(second=0, microsecond=0)
    attrs = {
        "state_class": "total_increasing",
        "unit_of_measurement": "kWh",
        "device_class": "energy",
    }
    states = [
        State(
            "sensor.group_charging",
            "unknown" if value is None else str(value),
            attrs,
            last_changed=start + timedelta(seconds=10 * index),
            last_updated=start + timedelta(seconds=10 * index),
        )
        for index, value in enumerate(values)
    ]
    # The compiler discovers candidate entities from the live state machine.
    hass.states.async_set("sensor.group_charging", states[-1].state, attrs)
    with (
        patch.object(recorder, "get_instance", return_value=Mock(entity_filter=None)),
        patch.object(
            recorder.history,
            "get_full_significant_states_with_session",
            return_value={"sensor.group_charging": states},
        ),
        patch.object(recorder.statistics, "get_metadata_with_session", return_value={}),
        patch.object(
            recorder.statistics,
            "get_latest_short_term_statistics_with_session",
            return_value={
                "sensor.group_charging": [
                    {"state": previous, "sum": 0, "last_reset": None}
                ]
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
    return result.platform_stats[0]["stat"]["sum"]


@pytest.fixture
async def group_publisher(hass, request):
    """Return ``publish(values)`` running the real group path for ``mode``."""
    mode = request.param
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"connection_type": mode, "username": "test", "password": "test"},
    )
    entry.add_to_hass(hass)
    coord = EG4DataUpdateCoordinator(hass, entry)
    coord.update_interval = None
    coord.get_device_info = Mock(return_value=None)
    group = ParallelGroup(Mock(), Mock(), "A", SERIALS[0])
    group.inverters = [
        make_real_inverter(serial, runtime=InverterRuntimeData(pv_total_power=0))
        for serial in SERIALS
    ]

    async def publish(*members):
        devices = {}
        for inverter, (charge, discharge) in zip(group.inverters, members, strict=True):
            snapshot = _energy(charge, discharge)
            inverter._transport_energy = snapshot
            devices[inverter.serial_number] = {
                "type": "inverter",
                "parallel_number": 1,
                "sensors": {
                    "pv_total_power": 0,
                    **_build_energy_sensor_mapping(snapshot),
                },
            }
        if mode == "local":
            await coord._process_local_parallel_groups({"devices": devices})
        else:
            group._energy = group._compute_energy_from_inverters()
            devices["parallel_group_a"] = await coord._process_parallel_group_object(
                group
            )
        coord.async_set_updated_data({"devices": devices})
        return devices["parallel_group_a"]["sensors"]

    yield publish
    await coord.async_shutdown()


@pytest.mark.parametrize("group_publisher", ["local", "hybrid"], indirect=True)
async def test_staggered_member_reset_is_withheld(hass, group_publisher):
    """One member reset, one still on yesterday: no mixed-day group value."""
    before = await group_publisher((14.4, 11.5), (14.3, 11.6))
    assert before["charging"] == pytest.approx(28.7)
    assert before["discharging"] == pytest.approx(23.1)

    mixed = await group_publisher((0.0, 0.0), (14.3, 11.6))
    assert mixed["charging"] is None
    assert mixed["discharging"] is None
    assert mixed["consumption"] is None
    # Lifetime counters never reset at midnight and stay published.
    assert mixed["charging_lifetime"] == pytest.approx(2014.3)
    # A counter neither member has moved is not withheld.
    assert mixed["grid_import"] == 0

    aligned = await group_publisher((0.0, 0.0), (0.1, 0.0))
    assert aligned["charging"] == pytest.approx(0.1)
    assert aligned["discharging"] == 0

    later = await group_publisher((0.3, 0.2), (0.4, 0.1))
    assert later["charging"] == pytest.approx(0.7)


@pytest.mark.parametrize("group_publisher", ["local", "hybrid"], indirect=True)
async def test_withheld_sum_survives_several_polls(hass, group_publisher):
    """The lagging member may need several polls; new-day energy keeps it held."""
    await group_publisher((14.4, 0.0), (14.3, 0.0))
    for early in (0.0, 0.1, 0.2):
        held = await group_publisher((early, 0.0), (14.3, 0.0))
        assert held["charging"] is None
    # The lagging member's own day can still advance before it resets.
    held = await group_publisher((0.2, 0.0), (14.4, 0.0))
    assert held["charging"] is None
    aligned = await group_publisher((0.2, 0.0), (0.0, 0.0))
    assert aligned["charging"] == pytest.approx(0.2)


@pytest.mark.parametrize("group_publisher", ["local", "hybrid"], indirect=True)
async def test_simultaneous_reset_and_idle_member_publish(hass, group_publisher):
    """Ordinary rollovers, and members with nothing to reset, are unaffected."""
    await group_publisher((14.4, 0.0), (14.3, 0.0))
    both = await group_publisher((0.0, 0.0), (0.0, 0.0))
    assert both["charging"] == 0

    # A member whose counter stayed at 0 all day has nothing to reset.
    await group_publisher((5.0, 0.0), (0.0, 0.0))
    alone = await group_publisher((0.0, 0.0), (0.0, 0.0))
    assert alone["charging"] == 0


@pytest.mark.parametrize("group_publisher", ["local", "hybrid"], indirect=True)
async def test_mid_day_member_drop_is_not_published(hass, group_publisher):
    """A member briefly reading low must not reset the group's day either."""
    await group_publisher((6.0, 0.0), (5.0, 0.0))
    dropped = await group_publisher((0.0, 0.0), (5.1, 0.0))
    assert dropped["charging"] is None
    recovered = await group_publisher((6.1, 0.0), (5.1, 0.0))
    assert recovered["charging"] == pytest.approx(11.2)


async def test_withholding_removes_the_phantom_statistics_sum(hass):
    """HA's compiler: the mixed value added 14.3 kWh; unknown adds nothing."""
    assert await _recorded_sum(hass, [28.7, 14.3, 0.0], 28.7) == pytest.approx(14.3)
    assert await _recorded_sum(hass, [28.7, None, 0.0], 28.7) == pytest.approx(0.0)
