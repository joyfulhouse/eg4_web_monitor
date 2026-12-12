"""Parallel counters must not feed partial sums or placeholder zeros to HA (#619)."""

from datetime import timedelta
from unittest.mock import Mock, patch

import pytest
from homeassistant.components.sensor import SensorExtraStoredData, recorder
from homeassistant.core import State
from pylxpweb.devices import ParallelGroup
from pylxpweb.models import EnergyInfo
from pylxpweb.transports.data import InverterEnergyData, InverterRuntimeData
from pytest_homeassistant.common import (
    MockConfigEntry,
    MockEntityPlatform,
    mock_restore_cache_with_extra_data,
)

from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.coordinator_mappings import (
    _build_energy_sensor_mapping,
)
from custom_components.eg4_web_monitor.coordinator_mixins import (
    apply_gridboss_to_parallel_group,
)
from custom_components.eg4_web_monitor.sensor import EG4InverterSensor
from tests.conftest import make_real_inverter


async def _recorded_delta(hass, states, previous):
    """Run HA's statistics compiler with only the storage inputs mocked."""
    entity_id = states[0].entity_id
    start = states[0].last_updated
    with (
        patch.object(recorder, "get_instance", return_value=Mock(entity_filter=None)),
        patch.object(
            recorder.history,
            "get_full_significant_states_with_session",
            return_value={entity_id: states},
        ),
        patch.object(recorder.statistics, "get_metadata_with_session", return_value={}),
        patch.object(
            recorder.statistics,
            "get_latest_short_term_statistics_with_session",
            return_value={
                entity_id: [{"state": previous, "sum": 0, "last_reset": None}]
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


def _snapshot(value):
    return InverterEnergyData(
        pv_energy_today=value,
        pv_energy_total=None if value is None else value * 10,
        charge_energy_today=0,
        discharge_energy_today=1,
        grid_import_today=0,
        grid_export_today=0,
        charge_energy_total=0,
        discharge_energy_total=10,
        grid_import_total=0,
        grid_export_total=0,
    )


@pytest.mark.parametrize(
    "mode,gap_type",
    [
        ("local", "field"),
        ("local", "snapshot"),
        ("hybrid", "field"),
        ("http", "snapshot"),
    ],
)
async def test_incomplete_group_after_restart_does_not_reset_recorder(
    hass, mode, gap_type
):
    """A 100 kWh baseline, gap, then 110 kWh must contribute 10, not 110."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"connection_type": mode, "username": "test", "password": "test"},
    )
    entry.add_to_hass(hass)
    coord = EG4DataUpdateCoordinator(hass, entry)
    coord.update_interval = None
    coord.get_device_info = Mock(return_value=None)
    group = ParallelGroup(Mock(), Mock(), "A", "SYNTH00001")
    group.inverters = [
        make_real_inverter(serial, runtime=InverterRuntimeData(pv_total_power=500))
        for serial in ("SYNTH00001", "SYNTH00002")
    ]

    async def publish(second, *, ct=None, lifetime_gap=False):
        devices = {}
        if mode == "http":
            if second is None:
                group._energy = None
            else:
                group._energy = EnergyInfo(
                    success=True,
                    todayYielding=110,
                    totalYielding=1100,
                    **{
                        period + field: 0
                        for period in ("today", "total")
                        for field in (
                            "Charging",
                            "Discharging",
                            "Import",
                            "Export",
                            "Usage",
                        )
                    },
                )
        else:
            for member, value in zip(group.inverters, (4, second), strict=True):
                snapshot = (
                    None
                    if value is None and gap_type == "snapshot"
                    else _snapshot(value)
                )
                if lifetime_gap and member is group.inverters[1]:
                    snapshot.pv_energy_total = None
                member._transport_energy = snapshot
                devices[member.serial_number] = {
                    "type": "inverter",
                    "parallel_number": 1,
                    "sensors": {
                        "pv_total_power": 500,
                        **(_build_energy_sensor_mapping(snapshot) if snapshot else {}),
                    },
                }
            if mode == "hybrid":
                group._energy = group._compute_energy_from_inverters()
        if mode == "local":
            if ct:
                devices["SYNTH00003"] = {"type": "gridboss", "sensors": ct}
            await coord._process_local_parallel_groups({"devices": devices})
        else:
            devices["parallel_group_a"] = await coord._process_parallel_group_object(
                group
            )
            if ct:
                apply_gridboss_to_parallel_group(
                    devices["parallel_group_a"]["sensors"],
                    ct,
                    "A",
                    include_ac_couple=False,
                    recompute_consumption=False,
                )
        coord.async_set_updated_data({"devices": devices})
        return devices["parallel_group_a"]["sensors"]

    gap = await publish(None)
    sensor = EG4InverterSensor(
        coord, "parallel_group_a", "yield_lifetime", "parallel_group"
    )
    sensor.entity_id = "sensor.group_lifetime"
    sensor._attr_entity_registry_enabled_default = True
    baseline = State(sensor.entity_id, "100")
    mock_restore_cache_with_extra_data(
        hass, [(baseline, SensorExtraStoredData(100, "kWh").as_dict())]
    )
    platform = MockEntityPlatform(hass, domain="sensor", platform_name=DOMAIN)
    platform.config_entry = entry
    await platform.async_add_entities([sensor])
    states = [hass.states.get(sensor.entity_id)]
    recovered = await publish(7)
    states.append(hass.states.get(sensor.entity_id))
    assert await _recorded_delta(hass, states, 100) == 10
    assert states[0].state == "unknown"
    assert gap["pv_total_power"] == 1000
    for key in ("yield", "yield_lifetime", "consumption", "consumption_lifetime"):
        assert gap[key] is None
    if gap_type == "field":
        assert gap["charging"] == 0
        assert gap["discharging_lifetime"] == 20
    assert recovered["yield"] == 11
    assert recovered["yield_lifetime"] == 110
    await platform.async_remove_entity(sensor.entity_id)
    if gap_type == "field":
        split = await publish(7, lifetime_gap=True)
        assert split["yield"] == 11
        assert split["consumption"] == 13
        assert split["yield_lifetime"] is None
        assert split["consumption_lifetime"] is None
    overlaid = await publish(
        None,
        ct={
            "ups_today": 3,
            "load_today": 5,
            "ups_total": 30,
            "load_total": 50,
            "grid_import_total": 25,
        },
    )
    assert overlaid["yield"] is None
    assert overlaid["yield_lifetime"] is None
    assert overlaid["consumption"] == 8
    assert overlaid["consumption_lifetime"] == 80
    assert overlaid["grid_import_lifetime"] == 25
    await coord.async_shutdown()


async def test_lost_member_recovery_with_reordered_group(hass):
    """Reordering the same members on recovery must not reset statistics."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"connection_type": "hybrid", "username": "test", "password": "test"},
    )
    entry.add_to_hass(hass)
    coord = EG4DataUpdateCoordinator(hass, entry)
    coord.update_interval = None
    group = ParallelGroup(Mock(), Mock(), "A", "SYNTH00001")
    first, second = [
        make_real_inverter(
            serial,
            runtime=InverterRuntimeData(pv_total_power=500),
            energy=_snapshot(value),
        )
        for serial, value in (("SYNTH00001", 4), ("SYNTH00002", 6))
    ]
    sensor = EG4InverterSensor(
        coord, "parallel_group_a", "yield_lifetime", "parallel_group"
    )
    sensor.entity_id = "sensor.group_lifetime"
    states = []

    async def sample(*members):
        group.inverters = list(members)
        group._energy = group._compute_energy_from_inverters()
        data = await coord._process_parallel_group_object(group)
        coord.async_set_updated_data({"devices": {"parallel_group_a": data}})
        value = sensor.native_value
        hass.states.async_set(
            sensor.entity_id,
            str(value) if value is not None else "unknown",
            {
                "state_class": sensor.state_class,
                "unit_of_measurement": "kWh",
                "device_class": "energy",
            },
        )
        states.append(hass.states.get(sensor.entity_id))

    await sample(first, second)
    second._transport_runtime = None
    await sample(first, second)
    second._transport_runtime = InverterRuntimeData(pv_total_power=500)
    second._transport_energy = _snapshot(7)
    await sample(second, first)
    assert [state.state for state in states] == ["100.0", "unknown", "110.0"]
    assert await _recorded_delta(hass, states, 100) == 10
    await coord.async_shutdown()
