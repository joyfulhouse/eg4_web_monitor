"""Direct battery bus ownership, identity and missing-data regressions."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.sensor import async_rounded_state
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.update_coordinator import UpdateFailed
from pylxpweb.transports.data import BatteryData
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor.battery_bus import (
    BatteryBusCoordinator,
    BatteryBusSensor,
    CONF_BATTERY_INTERVAL,
    CONF_BATTERY_UNITS,
    _descriptions,
    async_setup_battery_entry,
    async_unload_battery_entry,
    battery_endpoint,
    close_battery_bus,
    master_reconstruction_snapshot,
    project_battery,
)
from custom_components.eg4_web_monitor._config_flow.battery import parse_unit_ids
from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.endpoint_bus import (
    EndpointBusRegistry,
    EndpointOwnerInUseError,
    get_endpoint_bus_registry,
)


DATA = {
    "connection_type": "battery_bus",
    "modbus_host": "192.0.2.3",
    "modbus_port": 502,
    CONF_BATTERY_UNITS: [1, 2, 3],
    CONF_BATTERY_INTERVAL: 30,
}


def battery(unit, **kwargs):
    return BatteryData(battery_index=unit - 1, voltage=52.56, soc=57, **kwargs)


def mock_bus():
    bus = MagicMock()
    bus.is_connected = False
    bus.connect = AsyncMock()
    bus.disconnect = AsyncMock()
    bus.read_all = AsyncMock(
        return_value=[battery(1, current_capacity=160), battery(2), battery(3)]
    )
    bus._detected_protocols = {
        1: SimpleNamespace(name="eg4_master"),
        2: SimpleNamespace(name="eg4_slave"),
        3: SimpleNamespace(name="eg4_slave"),
    }
    return bus


def entry(hass):
    result = MockConfigEntry(
        domain=DOMAIN, data=DATA, unique_id="battery_bus_192.0.2.3_502", version=3
    )
    result.add_to_hass(hass)
    return result


@pytest.mark.parametrize("text", ["", "0", "248", "1,1", "1,no", ",1"])
def test_invalid_units(text):
    with pytest.raises(ValueError):
        parse_unit_ids(text)


def test_explicit_units_preserve_address_identity():
    assert parse_unit_ids("16, 3, 2") == [16, 3, 2]


def test_master_aggregate_fields_are_never_per_pack():
    data = battery(1, current=-30, temperature=35, current_capacity=167, cycle_count=99)
    complete = project_battery(data, "eg4_master")
    assert complete["soc"] is None
    assert complete["remaining_capacity"] is None
    assert complete["current"] is None
    assert complete["temperature"] is None
    assert complete["cycle_count"] is None
    partial = project_battery(data, "eg4_master")
    assert partial["soc"] is None
    assert partial["remaining_capacity"] is None
    assert partial["voltage"] == 52.56
    assert "soc" not in project_battery(data, "unknown")


def test_slave_zero_current_and_missing_cells_are_distinct():
    data = battery(
        2,
        current=0,
        current_capacity=None,
        cell_voltages=[3.28, 0],
        cell_temperatures=[0, 25],
    )
    result = project_battery(data, "eg4_slave")
    assert result["current"] == 0
    assert result["soc"] == 57
    assert result["remaining_capacity"] is None
    assert result["cell_1_voltage"] == 3.28
    assert result["cell_2_voltage"] is None
    assert result["temperature_1"] == 0


def test_incomplete_topology_keeps_master_bank_soc_unknown():
    from pylxpweb.battery_protocols.eg4_master import EG4MasterProtocol

    data = EG4MasterProtocol().decode_with_slaves({21: 59, 33: 5600}, [])
    assert data.soc is None
    assert data.current_capacity is None
    result = project_battery(data, "eg4_master")
    assert result["soc"] is None
    assert result["remaining_capacity"] is None


def test_external_endpoint_reservation_excludes_all_protocol_owners():
    registry = EndpointBusRegistry(raw_transport_factory=MagicMock())
    config = battery_endpoint(DATA)
    release = registry.reserve_external_endpoint(config)
    with pytest.raises(EndpointOwnerInUseError):
        registry.reserve_external_endpoint(config)
    with pytest.raises(EndpointOwnerInUseError):
        registry.create_capability(config)
    with pytest.raises(EndpointOwnerInUseError):
        registry.create_discovery_capability(config)
    registry.raw_transport_factory.assert_not_called()
    release()
    replacement = registry.reserve_external_endpoint(config)
    release()  # A stale release must not release a newer owner's reservation.
    with pytest.raises(EndpointOwnerInUseError):
        registry.reserve_external_endpoint(config)
    replacement()


async def test_partial_bus_keeps_slave_and_withholds_master_soc(hass):
    config_entry = entry(hass)
    bus = mock_bus()
    with patch(
        "custom_components.eg4_web_monitor.battery_bus.BatteryModbusTransport",
        return_value=bus,
    ):
        coordinator = BatteryBusCoordinator(hass, config_entry)
    try:
        await coordinator.async_refresh()
        assert coordinator.data[1]["soc"] is None
        bus.read_all.return_value = [battery(1), battery(2)]
        await coordinator.async_refresh()
        assert 3 not in coordinator.data
        assert coordinator.data[1]["soc"] is None
        assert coordinator.data[2]["soc"] == 57
        bus.read_all.return_value = []
        with pytest.raises(UpdateFailed, match="No configured"):
            await coordinator._async_update_data()
    finally:
        await coordinator.async_shutdown()
    bus.disconnect.assert_awaited_once()
    release = get_endpoint_bus_registry(hass).reserve_external_endpoint(
        battery_endpoint(DATA)
    )
    release()


async def test_sensor_identity_survives_missing_serial_and_unit_outage(hass):
    config_entry = entry(hass)
    bus = mock_bus()
    with patch(
        "custom_components.eg4_web_monitor.battery_bus.BatteryModbusTransport",
        return_value=bus,
    ):
        coordinator = BatteryBusCoordinator(hass, config_entry)
    try:
        await coordinator.async_refresh()
        description = next(d for d in _descriptions() if d.key == "soc")
        sensor = BatteryBusSensor(coordinator, 2, description)
        assert sensor.unique_id == f"battery_bus_{config_entry.entry_id}_unit_2_soc"
        assert sensor.native_value == 57
        assert sensor.available
        bus.read_all.return_value = [battery(1)]
        await coordinator.async_refresh()
        assert not sensor.available
        assert sensor.native_value is None
        assert all(
            not d.entity_registry_enabled_default
            for d in _descriptions()
            if d.key.startswith("cell_")
        )
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("protocol", ["eg4_master", "eg4_slave"])
async def test_cell_voltage_precision_preserves_native_measurements(hass, protocol):
    config_entry = entry(hass)
    bus = mock_bus()
    bus._detected_protocols[2] = SimpleNamespace(name=protocol)
    bus.read_all.return_value = [
        battery(
            2,
            cell_voltages=[3.286] * 16,
            min_cell_voltage=3.281,
            max_cell_voltage=3.289,
        )
    ]
    with patch(
        "custom_components.eg4_web_monitor.battery_bus.BatteryModbusTransport",
        return_value=bus,
    ):
        coordinator = BatteryBusCoordinator(hass, config_entry)
    try:
        await coordinator.async_refresh()
        for description in _descriptions():
            sensor = BatteryBusSensor(coordinator, 2, description)
            if description.key.startswith("cell_"):
                assert sensor.suggested_display_precision == 3
                assert sensor.native_value == 3.286
                assert not description.entity_registry_enabled_default
            elif description.key in ("min_cell_voltage", "max_cell_voltage"):
                assert sensor.suggested_display_precision == 3
                assert sensor.native_value == (
                    3.281 if description.key == "min_cell_voltage" else 3.289
                )
            else:
                assert sensor.suggested_display_precision is None
        assert coordinator.data[2]["voltage"] == 52.56
    finally:
        await coordinator.async_shutdown()


async def test_cell_precision_reaches_ha_registry(hass, entity_registry):
    config_entry = entry(hass)
    existing = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"battery_bus_{config_entry.entry_id}_unit_2_cell_1_voltage",
        config_entry=config_entry,
        disabled_by=None,
    )
    entity_registry.async_update_entity_options(
        existing.entity_id, "sensor", {"suggested_display_precision": 0}
    )
    bus = mock_bus()
    bus.read_all.return_value = [
        battery(
            2,
            cell_voltages=[3.286] * 16,
            min_cell_voltage=3.281,
            max_cell_voltage=3.289,
        )
    ]
    with patch(
        "custom_components.eg4_web_monitor.battery_bus.BatteryModbusTransport",
        return_value=bus,
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        for key, value in (
            ("cell_1_voltage", "3.286"),
            ("min_cell_voltage", "3.281"),
            ("max_cell_voltage", "3.289"),
        ):
            entity_id = entity_registry.async_get_entity_id(
                "sensor", DOMAIN, f"battery_bus_{config_entry.entry_id}_unit_2_{key}"
            )
            assert hass.states.get(entity_id).state == value
            assert (
                async_rounded_state(hass, entity_id, hass.states.get(entity_id))
                == value
            )
            registered = entity_registry.async_get(entity_id)
            assert registered.options["sensor"]["suggested_display_precision"] == 3
            entity_registry.async_update_entity_options(
                entity_id,
                "sensor",
                {**registered.options["sensor"], "display_precision": 1},
            )
            await hass.async_block_till_done()
            assert entity_registry.async_get(entity_id).options["sensor"] == {
                "suggested_display_precision": 3,
                "display_precision": 1,
            }
            assert hass.states.get(entity_id).state == value
            assert (
                async_rounded_state(hass, entity_id, hass.states.get(entity_id))
                == "3.3"
            )
        assert await hass.config_entries.async_unload(config_entry.entry_id)


async def test_onboarding_uses_battery_protocol_and_closes_probe(hass):
    bus = mock_bus()
    with (
        patch(
            "custom_components.eg4_web_monitor._config_flow.battery.BatteryModbusTransport",
            return_value=bus,
        ) as transport,
        patch("custom_components.eg4_web_monitor.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "battery_bridge"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "modbus_host": "192.0.2.3",
                "modbus_port": 502,
                CONF_BATTERY_UNITS: "1,2,3",
                CONF_BATTERY_INTERVAL: 30,
                "dedicated_bus": True,
            },
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_BATTERY_UNITS] == [1, 2, 3]
    # The onboarding probe never attests a complete inventory (pylxpweb#384).
    assert not transport.call_args.kwargs.get("topology_complete", False)
    bus.connect.assert_awaited_once()
    bus.disconnect.assert_awaited_once()


async def test_failed_onboarding_releases_probe(hass):
    bus = mock_bus()
    bus.read_all.side_effect = OSError("offline")
    with patch(
        "custom_components.eg4_web_monitor._config_flow.battery.BatteryModbusTransport",
        return_value=bus,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "battery_bridge"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "modbus_host": "192.0.2.3",
                "modbus_port": 502,
                CONF_BATTERY_UNITS: "1,2,3",
                CONF_BATTERY_INTERVAL: 30,
                "dedicated_bus": True,
            },
        )
    assert result["errors"] == {"base": "battery_cannot_connect"}
    bus.disconnect.assert_awaited_once()
    release = get_endpoint_bus_registry(hass).reserve_external_endpoint(
        battery_endpoint(DATA)
    )
    release()


async def test_cancelled_disconnect_retains_ownership_until_socket_closes(hass):
    registry = get_endpoint_bus_registry(hass)
    config = battery_endpoint(DATA)
    release = registry.reserve_external_endpoint(config)
    closing = asyncio.Event()
    closed = asyncio.Event()

    async def disconnect():
        closing.set()
        await closed.wait()

    bus = mock_bus()
    bus.disconnect.side_effect = disconnect
    task = asyncio.create_task(close_battery_bus(bus, release))
    await closing.wait()
    task.cancel()
    await asyncio.sleep(0)
    with pytest.raises(EndpointOwnerInUseError):
        registry.reserve_external_endpoint(config)
    closed.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    registry.reserve_external_endpoint(config)()


async def test_failed_disconnect_does_not_allow_second_master(hass):
    registry = get_endpoint_bus_registry(hass)
    config = battery_endpoint(DATA)
    release = registry.reserve_external_endpoint(config)
    bus = mock_bus()
    bus.disconnect.side_effect = OSError("socket close failed")
    with pytest.raises(OSError):
        await close_battery_bus(bus, release)
    with pytest.raises(EndpointOwnerInUseError):
        registry.reserve_external_endpoint(config)
    release()


async def test_setup_failure_cleans_transport_and_reservation(hass):
    config_entry = entry(hass)
    config_entry._async_set_state(hass, ConfigEntryState.SETUP_IN_PROGRESS, None)
    bus = mock_bus()
    bus.read_all.return_value = []
    with patch(
        "custom_components.eg4_web_monitor.battery_bus.BatteryModbusTransport",
        return_value=bus,
    ):
        with pytest.raises(ConfigEntryNotReady, match="No configured"):
            await async_setup_battery_entry(hass, config_entry)
    bus.disconnect.assert_awaited_once()
    get_endpoint_bus_registry(hass).reserve_external_endpoint(battery_endpoint(DATA))()


async def test_failed_platform_unload_preserves_active_owner(hass):
    config_entry = entry(hass)
    bus = mock_bus()
    with patch(
        "custom_components.eg4_web_monitor.battery_bus.BatteryModbusTransport",
        return_value=bus,
    ):
        coordinator = BatteryBusCoordinator(hass, config_entry)
    config_entry.runtime_data = coordinator
    try:
        with patch.object(
            hass.config_entries, "async_unload_platforms", return_value=False
        ):
            assert not await async_unload_battery_entry(hass, config_entry)
        bus.disconnect.assert_not_awaited()
        with pytest.raises(EndpointOwnerInUseError):
            get_endpoint_bus_registry(hass).reserve_external_endpoint(
                battery_endpoint(DATA)
            )
    finally:
        await coordinator.async_shutdown()


async def test_diagnostics_redacts_host_and_preserves_unit_measurements(hass):
    from custom_components.eg4_web_monitor.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    config_entry = entry(hass)
    with patch(
        "custom_components.eg4_web_monitor.battery_bus.BatteryModbusTransport",
        return_value=mock_bus(),
    ):
        coordinator = BatteryBusCoordinator(hass, config_entry)
    config_entry.runtime_data = coordinator
    try:
        await coordinator.async_refresh()
        result = await async_get_config_entry_diagnostics(hass, config_entry)
        assert result["entry"]["data"]["modbus_host"] == "**REDACTED**"
        assert result["coordinator"]["data"]["2"]["soc"] == 57
    finally:
        await coordinator.async_shutdown()


def test_low_soc_master_capacity_unwrap_is_not_published():
    from pylxpweb.battery_protocols.eg4_master import EG4MasterProtocol

    slaves = [
        BatteryData(
            battery_index=unit - 1, soc=10, current_capacity=28, max_capacity=280
        )
        for unit in (2, 3)
    ]
    data = EG4MasterProtocol().decode_with_slaves(
        {21: 10, 26: 8400, 27: 18464, 33: 5600}, slaves
    )
    # This released decoder can choose the wrong uint16 overflow multiple.
    # Regardless of library behavior, do not expose reconstructed master values.
    result = project_battery(data, "eg4_master")
    assert result["soc"] is None
    assert result["remaining_capacity"] is None


async def test_reconfigure_updates_effective_interval_without_reprobing_own_bus(hass):
    config_entry = entry(hass)
    hass.config_entries.async_update_entry(
        config_entry, options={CONF_BATTERY_INTERVAL: 60}
    )
    release = get_endpoint_bus_registry(hass).reserve_external_endpoint(
        battery_endpoint(DATA)
    )
    try:
        with (
            patch.object(hass.config_entries, "async_schedule_reload") as reload_entry,
            patch(
                "custom_components.eg4_web_monitor._config_flow.battery.BatteryModbusTransport"
            ) as transport,
        ):
            result = await hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": "reconfigure", "entry_id": config_entry.entry_id},
            )
            assert result["step_id"] == "battery_bridge"
            interval_key = next(
                key
                for key in result["data_schema"].schema
                if key.schema == CONF_BATTERY_INTERVAL
            )
            assert interval_key.default() == 60
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    **{
                        key: value
                        for key, value in DATA.items()
                        if key != "connection_type"
                    },
                    CONF_BATTERY_UNITS: "1,2,3",
                    CONF_BATTERY_INTERVAL: 120,
                    "dedicated_bus": True,
                },
            )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "reconfigure_successful"
        assert config_entry.options[CONF_BATTERY_INTERVAL] == 120
        assert config_entry.data[CONF_BATTERY_INTERVAL] == 120
        reload_entry.assert_called_once_with(config_entry.entry_id)
        transport.assert_not_called()
    finally:
        release()


async def test_reconfigure_owned_new_endpoint_preserves_existing_entry(hass):
    config_entry = entry(hass)
    changed = {**DATA, "modbus_host": "192.0.2.4"}
    release = get_endpoint_bus_registry(hass).reserve_external_endpoint(
        battery_endpoint(changed)
    )
    try:
        with patch.object(hass.config_entries, "async_schedule_reload") as reload_entry:
            result = await hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": "reconfigure", "entry_id": config_entry.entry_id},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    **{
                        key: value
                        for key, value in changed.items()
                        if key != "connection_type"
                    },
                    CONF_BATTERY_UNITS: "1,2,3",
                    "dedicated_bus": True,
                },
            )
        assert result["errors"] == {"base": "endpoint_in_use"}
        assert config_entry.data == DATA
        assert config_entry.unique_id == "battery_bus_192.0.2.3_502"
        reload_entry.assert_not_called()
    finally:
        release()


async def test_device_removal_requires_unit_removed_from_configuration(hass):
    from homeassistant.helpers import device_registry as dr
    from custom_components.eg4_web_monitor import async_remove_config_entry_device

    config_entry = entry(hass)
    with patch(
        "custom_components.eg4_web_monitor.battery_bus.BatteryModbusTransport",
        return_value=mock_bus(),
    ):
        coordinator = BatteryBusCoordinator(hass, config_entry)
    config_entry.runtime_data = coordinator
    registry = dr.async_get(hass)
    device = registry.async_get_or_create(
        config_entry_id=config_entry.entry_id,
        identifiers={(DOMAIN, f"battery_bus_{config_entry.entry_id}_unit_2")},
    )
    try:
        await coordinator.async_refresh()
        assert not await async_remove_config_entry_device(hass, config_entry, device)
        coordinator.data.pop(2)
        assert not await async_remove_config_entry_device(hass, config_entry, device)
        coordinator.unit_ids.remove(2)
        assert await async_remove_config_entry_device(hass, config_entry, device)
    finally:
        await coordinator.async_shutdown()


async def test_shutdown_drains_entire_poll_before_endpoint_handoff(hass):
    config_entry = entry(hass)
    bus = mock_bus()
    in_poll = asyncio.Event()
    finish_poll = asyncio.Event()

    async def read_all():
        in_poll.set()
        await finish_poll.wait()
        return [battery(2)]

    bus.read_all.side_effect = read_all
    with patch(
        "custom_components.eg4_web_monitor.battery_bus.BatteryModbusTransport",
        return_value=bus,
    ):
        coordinator = BatteryBusCoordinator(hass, config_entry)
    poll = asyncio.create_task(coordinator._async_update_data())
    await in_poll.wait()
    shutdown = asyncio.create_task(coordinator.async_shutdown())
    await asyncio.sleep(0)
    bus.disconnect.assert_not_awaited()
    registry = get_endpoint_bus_registry(hass)
    with pytest.raises(EndpointOwnerInUseError):
        registry.reserve_external_endpoint(battery_endpoint(DATA))
    shutdown.cancel()
    await asyncio.sleep(0)
    bus.disconnect.assert_not_awaited()
    finish_poll.set()
    await poll
    with pytest.raises(asyncio.CancelledError):
        await shutdown
    bus.disconnect.assert_awaited_once()
    release = registry.reserve_external_endpoint(battery_endpoint(DATA))
    try:
        with pytest.raises(UpdateFailed, match="shutting down"):
            await coordinator._async_update_data()
        bus.read_all.assert_awaited_once()
    finally:
        release()


async def test_bridge_never_attests_complete_topology(hass):
    """Configured polling IDs are not a physical inventory (pylxpweb#384)."""
    coordinator = BatteryBusCoordinator(hass, entry(hass))
    try:
        assert coordinator.bus.topology_complete is False
        assert coordinator.master_reconstruction is None
    finally:
        coordinator._release_endpoint()


@pytest.mark.parametrize(
    "bus",
    [
        SimpleNamespace(),  # pylxpweb before 0.10.0b22
        SimpleNamespace(
            master_reconstruction=None, master_reconstruction_missing_units=()
        ),
        SimpleNamespace(master_reconstruction="not_attested"),
        SimpleNamespace(
            master_reconstruction="units_missing",
            master_reconstruction_missing_units=(True,),
        ),
        SimpleNamespace(
            master_reconstruction="units_missing",
            master_reconstruction_missing_units=("3",),
        ),
        MagicMock(),
    ],
)
def test_master_reconstruction_snapshot_requires_library_outcome(bus):
    assert master_reconstruction_snapshot(bus) is None


async def test_master_reconstruction_tracks_latest_poll(hass):
    config_entry = entry(hass)
    bus = mock_bus()
    bus.master_reconstruction = "not_attested"
    bus.master_reconstruction_missing_units = (3,)
    with patch(
        "custom_components.eg4_web_monitor.battery_bus.BatteryModbusTransport",
        return_value=bus,
    ):
        coordinator = BatteryBusCoordinator(hass, config_entry)
    try:
        await coordinator.async_refresh()
        assert coordinator.master_reconstruction == {
            "outcome": "not_attested",
            "missing_units": [3],
        }
        # The master SOC stays withheld whatever the library reports.
        assert coordinator.data[1]["soc"] is None
        assert coordinator.data[1]["remaining_capacity"] is None
        bus.read_all.side_effect = OSError("bridge down")
        await coordinator.async_refresh()
        assert coordinator.master_reconstruction is None
    finally:
        await coordinator.async_shutdown()


async def test_diagnostics_reports_master_reconstruction(hass):
    from custom_components.eg4_web_monitor.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    config_entry = entry(hass)
    bus = mock_bus()
    bus.master_reconstruction = "no_master"
    bus.master_reconstruction_missing_units = ()
    with patch(
        "custom_components.eg4_web_monitor.battery_bus.BatteryModbusTransport",
        return_value=bus,
    ):
        coordinator = BatteryBusCoordinator(hass, config_entry)
    config_entry.runtime_data = coordinator
    try:
        await coordinator.async_refresh()
        result = await async_get_config_entry_diagnostics(hass, config_entry)
        assert result["coordinator"]["master_reconstruction"] == {
            "outcome": "no_master",
            "missing_units": [],
        }
    finally:
        await coordinator.async_shutdown()


async def test_empty_poll_records_outcome_but_raising_poll_clears_it(hass):
    """read_all() returning [] still reports why; only a raise leaves None."""
    config_entry = entry(hass)
    bus = mock_bus()
    bus.read_all.return_value = []
    bus.master_reconstruction = "no_master"
    bus.master_reconstruction_missing_units = ()
    with patch(
        "custom_components.eg4_web_monitor.battery_bus.BatteryModbusTransport",
        return_value=bus,
    ):
        coordinator = BatteryBusCoordinator(hass, config_entry)
    try:
        with pytest.raises(UpdateFailed, match="No configured"):
            await coordinator._async_update_data()
        assert coordinator.master_reconstruction == {
            "outcome": "no_master",
            "missing_units": [],
        }
        bus.read_all.side_effect = OSError("bridge down")
        with pytest.raises(UpdateFailed, match="read failed"):
            await coordinator._async_update_data()
        assert coordinator.master_reconstruction is None
    finally:
        await coordinator.async_shutdown()


async def test_diagnostics_copy_does_not_alias_coordinator_state(hass):
    from custom_components.eg4_web_monitor.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    config_entry = entry(hass)
    with patch(
        "custom_components.eg4_web_monitor.battery_bus.BatteryModbusTransport",
        return_value=mock_bus(),
    ):
        coordinator = BatteryBusCoordinator(hass, config_entry)
    config_entry.runtime_data = coordinator
    coordinator.master_reconstruction = {
        "outcome": "not_attested",
        "missing_units": [3],
    }
    try:
        result = await async_get_config_entry_diagnostics(hass, config_entry)
        copied = result["coordinator"]["master_reconstruction"]
        assert copied == {"outcome": "not_attested", "missing_units": [3]}
        copied["missing_units"].append(9)
        copied["outcome"] = "changed"
        assert coordinator.master_reconstruction == {
            "outcome": "not_attested",
            "missing_units": [3],
        }
    finally:
        coordinator._release_endpoint()


def _slave_regs(remaining):
    regs = [0] * 42
    regs[0] = 5294
    regs[1] = 100
    regs[2] = 3310
    regs[18] = 18
    regs[20] = 19
    regs[21] = remaining
    regs[24] = 80
    regs[33] = 0x1312
    regs[34] = 0x1211
    regs[35] = 0x1312
    regs[36] = 16
    regs[37] = 2800
    return regs


def _master_regs():
    regs = [0] * 42
    regs[21] = 79
    regs[22] = 5294
    regs[24] = 19
    regs[26] = 464
    regs[27] = 18464
    regs[33] = 5600
    regs[41] = 16
    return regs


def _register_stub(answering):
    """Serve synthetic EG4 master (unit 1) and slave registers by unit ID."""

    async def read_registers(start, count, unit_id, minimum=None, probe=False):
        if unit_id not in answering:
            return None
        if start == 0:
            return _master_regs() if unit_id == 1 else _slave_regs(224)
        return [3310] * count if unit_id == 1 else [0] * count

    return read_registers


@pytest.mark.parametrize(
    ("answering", "expected"),
    [
        # Master answered, slave 3 silent: the library lists the missing unit.
        ({1, 2}, {"outcome": "not_attested", "missing_units": [3]}),
        # No master answered: the library reports no missing units at all.
        ({2}, {"outcome": "no_master", "missing_units": []}),
    ],
)
async def test_real_transport_outcomes_reach_diagnostics(hass, answering, expected):
    """Exercise the pinned library's read_all(), not a mock of its outcome."""
    from custom_components.eg4_web_monitor.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    config_entry = entry(hass)
    coordinator = BatteryBusCoordinator(hass, config_entry)
    config_entry.runtime_data = coordinator
    bus = coordinator.bus
    try:
        with (
            patch.object(bus, "connect", AsyncMock()),
            patch.object(bus, "_read_registers", _register_stub(answering)),
            patch("pylxpweb.transports.battery_modbus.asyncio.sleep", AsyncMock()),
        ):
            await coordinator.async_refresh()
        assert coordinator.master_reconstruction == expected
        result = await async_get_config_entry_diagnostics(hass, config_entry)
        assert result["coordinator"]["master_reconstruction"] == expected
        if 1 in answering:
            # The library decoded a master, and the integration still withholds it.
            assert coordinator.data[1]["protocol"] == "eg4_master"
            assert coordinator.data[1]["soc"] is None
            assert coordinator.data[1]["remaining_capacity"] is None
    finally:
        coordinator._release_endpoint()
