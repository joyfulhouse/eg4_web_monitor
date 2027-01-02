"""Tests for v4 decoupled battery association (#574/#836/#176) and pure-local catalog updates."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.components.update import UpdateEntityFeature
from homeassistant.helpers import device_registry as dr
from pylxpweb.transports.data import BatteryData
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor.battery_association import (
    BatteryAssociationManager,
)
from custom_components.eg4_web_monitor.catalog_service import CatalogUpdateService
from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.update import EG4FirmwareUpdateEntity


class TestBatteryAssociationManager:
    def test_rejects_garbage_and_duplicate_rs485_serials(self) -> None:
        mgr = BatteryAssociationManager()
        packs = [
            BatteryData(battery_index=0, serial_number="A" + "\ufffd" * 15),
            BatteryData(battery_index=1, serial_number="DUP9999999"),
            BatteryData(battery_index=2, serial_number="DUP9999999"),
            BatteryData(battery_index=3, serial_number="GOOD123456"),
        ]
        records = mgr.register_inverter_bank("INV001", packs)
        assert records[0].validated_serial is None
        assert records[0].primary_device_key == "INV001-01"
        assert records[1].validated_serial is None
        assert records[2].validated_serial is None
        assert records[3].validated_serial == "GOOD123456"
        assert records[3].primary_device_key == "INV001-GOOD123456"

    def test_moved_battery_preserves_key_and_updates_via_device(self, hass) -> None:
        entry = MockConfigEntry(domain=DOMAIN, data={})
        entry.add_to_hass(hass)
        dev_reg = dr.async_get(hass)
        inv1 = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, "INV001")},
            name="Inverter 1",
        )
        inv2 = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, "INV002")},
            name="Inverter 2",
        )
        bat_dev = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, "INV001-BAT1234567")},
            via_device_id=inv1.id,
            name="Battery 1",
        )
        assert bat_dev.via_device_id == inv1.id

        mgr = BatteryAssociationManager()
        rec1 = mgr.register_inverter_bank(
            "INV001", [BatteryData(battery_index=0, serial_number="BAT1234567")]
        )[0]
        rec2 = mgr.register_inverter_bank(
            "INV002", [BatteryData(battery_index=0, serial_number="BAT1234567")]
        )[0]

        assert rec1 is rec2
        assert rec2.primary_device_key == "INV001-BAT1234567"
        assert rec2.current_inverter_serial == "INV002"
        assert len(mgr.moves_observed) == 1

        changed = mgr.async_sync_via_device(hass, entry.entry_id, rec2)
        assert changed is True
        updated = dev_reg.async_get(bat_dev.id)
        assert updated is not None
        assert updated.via_device_id == inv2.id

    def test_fuses_direct_rs485_cells_onto_inverter_battery(self) -> None:
        mgr = BatteryAssociationManager()
        inv_bat = BatteryData(
            battery_index=0,
            serial_number="BAT1234567",
            voltage=53.1,
            soc=82,
            firmware_version="Z02T11",
        )
        rs485_bat = BatteryData(
            battery_index=0,
            serial_number="BAT1234567",
            voltage=53.18,
            current=-12.5,
            soc=82,
            cell_count=16,
            cell_voltages=[3.32] * 16,
            min_cell_voltage=3.31,
            max_cell_voltage=3.33,
            cell_temperatures=[24.0, 25.0],
            min_cell_temperature=24.0,
            max_cell_temperature=25.0,
        )
        r_inv = mgr.register_inverter_bank("INV001", [inv_bat])[0]
        r_rs485 = mgr.register_direct_rs485_bank([rs485_bat], inverter_serial="INV001")[
            0
        ]
        assert r_inv is r_rs485
        assert r_inv.source_kinds == {"inverter_bms", "direct_rs485"}

        fused = mgr.fuse_battery_data(
            inverter_battery=inv_bat, direct_rs485_battery=rs485_bat
        )
        assert fused is not None
        assert fused.serial_number == "BAT1234567"
        assert fused.voltage == pytest.approx(53.18)
        assert len(fused.cell_voltages) == 16
        assert fused.firmware_version == "Z02T11"


class TestPureLocalCatalogUpdates:
    def _make_entity(
        self, hass, device_data: dict[str, object]
    ) -> EG4FirmwareUpdateEntity:
        co = MagicMock()
        co.has_http_api = False
        co.catalog_service = CatalogUpdateService(hass, allow_remote_refresh=False)
        co.data = {"devices": {"SN1": device_data}}
        co.get_device_info = MagicMock(return_value=None)
        co.async_add_listener = MagicMock(return_value=lambda: None)
        return EG4FirmwareUpdateEntity(co, "SN1")

    def test_pure_local_detects_catalog_update(self, hass) -> None:
        entity = self._make_entity(
            hass,
            {
                "type": "inverter",
                "model": "EG4 18kPV",
                "firmware_version": "FAAB-2525",
                "features": {"device_type_code": 2092},
            },
        )
        assert entity.latest_version == "FAAB-2727"
        assert entity.release_summary is not None
        assert entity.release_url == "https://res.solarcloudsystem.com:8443/"
        assert not (entity.supported_features & UpdateEntityFeature.INSTALL)
        assert entity.supported_features & UpdateEntityFeature.RELEASE_NOTES

    def test_pure_local_current_and_unknown(self, hass) -> None:
        current = self._make_entity(
            hass,
            {
                "type": "inverter",
                "model": "EG4 18kPV",
                "firmware_version": "FAAB-2727",
                "features": {"device_type_code": 2092},
            },
        )
        assert current.latest_version == "FAAB-2727"

        unknown = self._make_entity(
            hass,
            {
                "type": "inverter",
                "model": "Mystery Inverter",
                "firmware_version": "ZZZZ-0101",
                "features": {"device_type_code": 9999},
            },
        )
        # Unknown channel MUST return None (never false 'Up to date')
        assert unknown.latest_version is None
