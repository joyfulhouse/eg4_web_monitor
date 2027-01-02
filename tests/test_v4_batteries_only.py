"""Tests for the v4 standalone Batteries-Only (No Inverter) mode."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.data_entry_flow import FlowResultType
from pylxpweb.transports.data import BatteryData
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor._config_flow.battery import (
    parse_optional_unit_ids,
)
from custom_components.eg4_web_monitor.battery_bus import (
    CONF_BATTERY_BANK_NAME,
    CONF_BATTERY_INTERVAL,
    CONF_BATTERY_TOPOLOGY_COMPLETE,
    CONF_BATTERY_UNITS,
    CONNECTION_TYPE_BATTERY,
    BatteryBusBankSensor,
    BatteryBusCoordinator,
    BatteryBusSensor,
    _bank_descriptions,
    _descriptions,
    async_setup_battery_sensors,
    build_bank_summary,
)
from custom_components.eg4_web_monitor.const import (
    CONF_CONNECTION_TYPE,
    CONF_MODBUS_HOST,
    CONF_MODBUS_PORT,
    DOMAIN,
)


def _bat(unit: int, **kwargs: object) -> BatteryData:
    defaults: dict[str, object] = {
        "battery_index": unit - 1,
        "voltage": 53.2,
        "current": 10.0,
        "soc": 80,
        "soh": 100,
        "temperature": 25.0,
        "max_capacity": 280.0,
        "current_capacity": 224.0,
        "min_cell_voltage": 3.315,
        "max_cell_voltage": 3.330,
    }
    defaults.update(kwargs)
    return BatteryData(**defaults)  # type: ignore[arg-type]


class TestBatteriesOnlyAutoDiscoveryAndSetup:
    @pytest.mark.parametrize("raw", [None, "", "   ", "auto", "AUTO"])
    def test_parse_optional_unit_ids_supports_auto(self, raw: str | None) -> None:
        assert parse_optional_unit_ids(raw) is None

    def test_parse_optional_unit_ids_parses_explicit(self) -> None:
        assert parse_optional_unit_ids("1, 2, 4") == [1, 2, 4]

    @pytest.mark.asyncio
    async def test_onboarding_auto_discovers_units_with_no_inverter(self, hass) -> None:
        bus = MagicMock()
        bus.is_connected = False
        bus.connect = AsyncMock()
        bus.disconnect = AsyncMock()
        bus.read_all = AsyncMock(return_value=[_bat(3), _bat(1), _bat(2)])

        with (
            patch(
                "custom_components.eg4_web_monitor._config_flow.battery.BatteryModbusTransport",
                return_value=bus,
            ) as transport_cls,
            patch(
                "custom_components.eg4_web_monitor.async_setup_entry",
                return_value=True,
            ),
        ):
            flow = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": "user"}
            )
            step = await hass.config_entries.flow.async_configure(
                flow["flow_id"], {"next_step_id": "battery_bridge"}
            )
            assert step["type"] is FlowResultType.FORM
            created = await hass.config_entries.flow.async_configure(
                step["flow_id"],
                {
                    CONF_MODBUS_HOST: "192.0.2.55",
                    CONF_MODBUS_PORT: 502,
                    CONF_BATTERY_UNITS: "",  # Auto-discover!
                    CONF_BATTERY_BANK_NAME: "Shop PowerWall Bank",
                    CONF_BATTERY_INTERVAL: 20,
                    CONF_BATTERY_TOPOLOGY_COMPLETE: True,
                    "dedicated_bus": True,
                },
            )

        assert created["type"] is FlowResultType.CREATE_ENTRY
        assert created["title"] == "Shop PowerWall Bank"
        assert created["data"][CONF_CONNECTION_TYPE] == CONNECTION_TYPE_BATTERY
        assert created["data"][CONF_BATTERY_UNITS] == [1, 2, 3]
        assert created["data"][CONF_BATTERY_BANK_NAME] == "Shop PowerWall Bank"
        assert created["data"][CONF_BATTERY_TOPOLOGY_COMPLETE] is True
        # Auto-discovery passed unit_ids=None & max_units=16
        assert transport_cls.call_args.kwargs["unit_ids"] is None
        assert transport_cls.call_args.kwargs["max_units"] == 16
        bus.connect.assert_awaited_once()
        bus.disconnect.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_no_inverters_detected_offers_batteries_only_fallback(
        self, hass
    ) -> None:
        """When local setup or network scan detects no inverters, offer Batteries Only."""
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
        local_menu = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"next_step_id": "local_device_type"}
        )
        assert local_menu["step_id"] == "local_device_type"
        assert "battery_bridge" in local_menu["menu_options"]

        # Empty network scan (0 inverters detected) also offers battery_bridge
        scan_cfg = await hass.config_entries.flow.async_configure(
            local_menu["flow_id"], {"next_step_id": "network_scan_config"}
        )
        mock_scanner = MagicMock()

        async def empty_scan():
            return
            yield

        mock_scanner.scan = empty_scan
        with patch(
            "pylxpweb.scanner.NetworkScanner",
            return_value=mock_scanner,
        ):
            scan_res = await hass.config_entries.flow.async_configure(
                scan_cfg["flow_id"],
                {
                    "ip_range": "192.168.1.1-192.168.1.2",
                    "scan_modbus": True,
                    "scan_dongle": False,
                    "timeout": 0.5,
                },
            )
            await hass.async_block_till_done()
            if scan_res["type"] is FlowResultType.SHOW_PROGRESS:
                scan_res = await hass.config_entries.flow.async_configure(
                    scan_res["flow_id"]
                )

        assert scan_res["step_id"] == "network_scan_empty"
        assert "battery_bridge" in scan_res["menu_options"]

        # Choosing Batteries Only from network_scan_empty opens battery_bridge directly
        bat_form = await hass.config_entries.flow.async_configure(
            scan_res["flow_id"], {"next_step_id": "battery_bridge"}
        )
        assert bat_form["type"] is FlowResultType.FORM
        assert bat_form["step_id"] == "battery_bridge"

    @pytest.mark.asyncio
    async def test_standalone_battery_detected_prefills_battery_bridge(
        self, hass
    ) -> None:
        from custom_components.eg4_web_monitor._config_flow import EG4ConfigFlow
        from custom_components.eg4_web_monitor._config_flow.discovery import (
            StandaloneBatteryDetectedError,
        )

        flow = EG4ConfigFlow()
        flow.hass = hass
        flow.context = {}
        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(side_effect=StandaloneBatteryDetectedError("eg4_slave")),
        ):
            err_res = await flow.async_step_local_modbus(
                {"modbus_host": "192.0.2.77", "modbus_port": 1502, "modbus_unit_id": 2}
            )
        assert err_res["errors"] == {"base": "standalone_battery_not_supported"}

        bat_form = await flow.async_step_battery_bridge(None)
        assert bat_form["step_id"] == "battery_bridge"
        schema_defaults = bat_form["data_schema"]({})
        assert schema_defaults[CONF_MODBUS_HOST] == "192.0.2.77"
        assert schema_defaults[CONF_MODBUS_PORT] == 1502


class TestBatteriesOnlyBankDeviceAndTopology:
    def test_bank_summary_uses_master_aggregate_current_and_computes_power(
        self,
    ) -> None:
        protocols = {
            1: SimpleNamespace(name="eg4_master"),
            2: SimpleNamespace(name="eg4_slave"),
        }
        # Master reg-23 is already aggregate current (-40 A); slave is -20 A
        bats = [
            _bat(
                1,
                voltage=53.0,
                current=-40.0,
                soc=80,
                max_capacity=280.0,
                current_capacity=224.0,
                min_cell_voltage=3.300,
                max_cell_voltage=3.320,
                temperature=28.0,
            ),
            _bat(
                2,
                voltage=53.2,
                current=-20.0,
                soc=60,
                max_capacity=280.0,
                current_capacity=168.0,
                min_cell_voltage=3.310,
                max_cell_voltage=3.335,
                temperature=24.0,
            ),
        ]
        summary = build_bank_summary(bats, protocols)
        assert summary["battery_count"] == 2
        assert summary["voltage"] == pytest.approx(53.1)
        assert summary["current"] == pytest.approx(-40.0)
        assert summary["power"] == pytest.approx(-2124.0)
        assert summary["capacity"] == pytest.approx(560.0)
        assert summary["remaining_capacity"] == pytest.approx(392.0)
        assert summary["soc"] == pytest.approx(70.0)
        assert summary["min_cell_voltage"] == pytest.approx(3.300)
        assert summary["max_cell_voltage"] == pytest.approx(3.335)
        assert summary["cell_voltage_delta"] == pytest.approx(0.035)
        assert summary["max_temperature"] == pytest.approx(28.0)

    def test_bank_summary_sums_slave_only_bank(self) -> None:
        protocols = {
            2: SimpleNamespace(name="eg4_slave"),
            3: SimpleNamespace(name="eg4_slave"),
        }
        bats = [
            _bat(
                2,
                voltage=52.0,
                current=15.0,
                soc=50,
                max_capacity=100.0,
                current_capacity=50.0,
            ),
            _bat(
                3,
                voltage=52.0,
                current=10.0,
                soc=90,
                max_capacity=100.0,
                current_capacity=90.0,
            ),
        ]
        summary = build_bank_summary(bats, protocols)
        assert summary["current"] == pytest.approx(25.0)
        assert summary["power"] == pytest.approx(1300.0)
        assert summary["soc"] == pytest.approx(70.0)

    @pytest.mark.asyncio
    async def test_coordinator_bank_sensors_serial_sanitization_and_opt_in_master(
        self, hass
    ) -> None:
        config_entry = MockConfigEntry(
            domain=DOMAIN,
            version=3,
            minor_version=2,
            title="Garage Bank",
            unique_id="battery_bus_192.0.2.99_502",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_BATTERY,
                CONF_MODBUS_HOST: "192.0.2.99",
                CONF_MODBUS_PORT: 502,
                CONF_BATTERY_UNITS: [1, 2],
                CONF_BATTERY_BANK_NAME: "Garage Bank",
                CONF_BATTERY_INTERVAL: 30,
                CONF_BATTERY_TOPOLOGY_COMPLETE: True,
            },
        )
        config_entry.add_to_hass(hass)

        bus = MagicMock()
        bus.is_connected = True
        bus.connect = AsyncMock()
        bus.disconnect = AsyncMock()
        bus.master_reconstruction = "reconstructed"
        bus.master_reconstruction_missing_units = ()
        bus._detected_protocols = {
            1: SimpleNamespace(name="eg4_master"),
            2: SimpleNamespace(name="eg4_slave"),
        }
        bus.read_all = AsyncMock(
            return_value=[
                _bat(
                    1,
                    serial_number="A\ufffd\ufffd\ufffd\ufffd\ufffd",
                    soc=75,
                    current_capacity=210.0,
                ),
                _bat(2, serial_number="EG4BAT0002", soc=85, current_capacity=238.0),
            ]
        )

        with patch(
            "custom_components.eg4_web_monitor.battery_bus.BatteryModbusTransport",
            return_value=bus,
        ) as transport_cls:
            coordinator = BatteryBusCoordinator(hass, config_entry)

        config_entry.runtime_data = coordinator
        try:
            assert transport_cls.call_args.kwargs["topology_complete"] is True
            await coordinator.async_refresh()

            # Master SOC exposed ONLY because topology_complete=True AND reconstructed
            assert coordinator.data[1]["soc"] == 75
            assert coordinator.data[1]["remaining_capacity"] == pytest.approx(210.0)
            # Garbage serial rejected (#574); valid slave serial preserved
            assert "serial_number" not in coordinator.data[1]
            assert coordinator.data[2]["serial_number"] == "EG4BAT0002"

            # Verify both Bank summary sensors and per-unit sensors are created
            added: list[object] = []
            async_setup_battery_sensors(config_entry, added.extend)
            bank_sensors = [e for e in added if isinstance(e, BatteryBusBankSensor)]
            unit_sensors = [e for e in added if isinstance(e, BatteryBusSensor)]
            assert len(bank_sensors) == len(_bank_descriptions())
            assert len(unit_sensors) == 2 * len(_descriptions())

            soc_bank = next(
                e for e in bank_sensors if e.entity_description.key == "soc"
            )
            assert soc_bank.native_value == pytest.approx(80.0)
            assert soc_bank._attr_device_info is not None
            assert soc_bank._attr_device_info.name == "Garage Bank"

            unit2_soc = next(
                e
                for e in unit_sensors
                if e.unit == 2 and e.entity_description.key == "soc"
            )
            assert unit2_soc.extra_state_attributes["serial_number"] == "EG4BAT0002"
        finally:
            await coordinator.async_shutdown()

    @pytest.mark.asyncio
    async def test_battery_bus_options_updates_topology_complete(self, hass) -> None:
        config_entry = MockConfigEntry(
            domain=DOMAIN,
            version=3,
            minor_version=2,
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_BATTERY,
                CONF_MODBUS_HOST: "192.0.2.88",
                CONF_MODBUS_PORT: 502,
                CONF_BATTERY_UNITS: [1, 2],
                CONF_BATTERY_INTERVAL: 30,
            },
        )
        config_entry.add_to_hass(hass)
        form = await hass.config_entries.options.async_init(config_entry.entry_id)
        assert form["step_id"] == "battery_bus"
        done = await hass.config_entries.options.async_configure(
            form["flow_id"],
            {
                CONF_BATTERY_INTERVAL: 15,
                CONF_BATTERY_TOPOLOGY_COMPLETE: True,
            },
        )
        assert done["type"] is FlowResultType.CREATE_ENTRY
        assert config_entry.options[CONF_BATTERY_INTERVAL] == 15
        assert config_entry.options[CONF_BATTERY_TOPOLOGY_COMPLETE] is True
