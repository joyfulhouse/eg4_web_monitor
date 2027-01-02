"""Tests for v4 rollback-safe migration (3.1 -> 3.2) and executable device overrides."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor import async_migrate_entry
from custom_components.eg4_web_monitor._config_flow.migration import (
    TARGET_MINOR_VERSION,
    migrate_entry_3_1_to_3_2,
)
from custom_components.eg4_web_monitor.const import (
    CONF_CATALOG_REMOTE_REFRESH,
    CONF_CONNECTION_TYPE,
    CONF_DEVICE_OVERRIDES,
    CONF_GRID_TYPE,
    CONF_INVERTER_FAMILY,
    CONF_LOCAL_TRANSPORTS,
    CONF_TELEMETRY_INCLUDE_MODEL,
    CONF_TELEMETRY_INCLUDE_SERIAL,
    CONF_TELEMETRY_TIER,
    CONNECTION_TYPE_LOCAL,
    DOMAIN,
    GRID_TYPE_THREE_PHASE,
    TELEMETRY_TIER_CATALOG_AND_HEALTH,
    TELEMETRY_TIER_OFF,
)
from custom_components.eg4_web_monitor.device_overrides import (
    catalog_model_choices,
    resolve_entry_device_profile,
    with_device_override,
)
from custom_components.eg4_web_monitor.model_selection import MODEL_LABELS
from pylxpweb.devices.inverters._features import GridType, InverterFamily


class TestMigration31To32:
    def test_idempotent_and_preserves_36_keys(self) -> None:
        data = {
            CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
            CONF_LOCAL_TRANSPORTS: [
                {
                    "serial": "SN12345678",
                    "transport_type": "modbus_tcp",
                    CONF_GRID_TYPE: "three_phase",
                    CONF_INVERTER_FAMILY: "EG4_HYBRID",
                }
            ],
        }
        options = {
            MODEL_LABELS: {
                "SN12345678": {
                    "version": 1,
                    "catalog": "pv18",
                    "h19": 2092,
                    "rating": 8,
                    "firmware": "FAAB-2525",
                }
            }
        }
        new_data, new_options = migrate_entry_3_1_to_3_2(data, options)
        # All 3.6 keys preserved intact for rollback
        assert new_data == data
        assert new_options[MODEL_LABELS] == options[MODEL_LABELS]
        # Additive v4 keys populated
        assert new_options[CONF_DEVICE_OVERRIDES]["SN12345678"] == {
            "model_id": "eg4_18kpv",
            "grid_type": "three_phase",
            "family": "EG4_HYBRID",
        }
        assert new_options[CONF_TELEMETRY_TIER] == TELEMETRY_TIER_CATALOG_AND_HEALTH
        assert new_options[CONF_TELEMETRY_INCLUDE_MODEL] is False
        assert new_options[CONF_TELEMETRY_INCLUDE_SERIAL] is False
        assert new_options[CONF_CATALOG_REMOTE_REFRESH] is True

        # Idempotent on second run, and explicit opt-out is preserved
        again_data, again_options = migrate_entry_3_1_to_3_2(new_data, new_options)
        assert again_data == new_data
        assert again_options == new_options
        _, opted_out_options = migrate_entry_3_1_to_3_2(
            data, {CONF_TELEMETRY_TIER: TELEMETRY_TIER_OFF}
        )
        assert opted_out_options[CONF_TELEMETRY_TIER] == TELEMETRY_TIER_OFF

    @pytest.mark.asyncio
    async def test_async_migrate_entry_3_1_to_3_2_offline(self, hass) -> None:
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=3,
            minor_version=1,
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [],
            },
            options={},
        )
        entry.add_to_hass(hass)
        ok = await async_migrate_entry(hass, entry)
        assert ok is True
        assert entry.version == 3
        assert entry.minor_version == TARGET_MINOR_VERSION
        assert entry.options[CONF_TELEMETRY_TIER] == TELEMETRY_TIER_CATALOG_AND_HEALTH


class TestDeviceOverridesAndOptionsUI:
    def test_override_feeds_executable_device_profile(self, hass) -> None:
        choices = catalog_model_choices()
        assert "auto" in choices
        assert "eg4_18kpv" in choices
        assert "mid_gridboss_powerhub" in choices

        entry = MockConfigEntry(
            domain=DOMAIN,
            version=3,
            minor_version=2,
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [],
            },
            options={},
        )
        updated_opts = with_device_override(
            entry,
            "SN99999999",
            {
                "model_id": "eg4_18kpv",
                "grid_type": GRID_TYPE_THREE_PHASE,
                "pv_string_count": 3,
                "custom_nameplate": "My Lab 18kPV",
                "allow_disruptive_opt_in": True,
            },
        )
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=3,
            minor_version=2,
            data=entry.data,
            options=updated_opts,
        )

        profile = resolve_entry_device_profile(
            entry,
            "SN99999999",
            device_type="inverter",
            type_code=9999,
            firmware_version="ZZZZ-0101",
        )
        assert profile.identity_source == "user_override"
        assert profile.family == InverterFamily.EG4_HYBRID
        assert profile.grid_type == GridType.THREE_PHASE
        assert profile.pv_string_count == 3
        assert profile.model_name == "My Lab 18kPV"
        assert profile.authorize_write("eps_voltage_set", 240).allowed

    @pytest.mark.asyncio
    async def test_options_flow_device_override_and_telemetry_steps(self, hass) -> None:
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=3,
            minor_version=2,
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [],
            },
            options={},
        )
        entry.add_to_hass(hass)
        entry.mock_state(hass, ConfigEntryState.LOADED)
        co = MagicMock()
        co.data = {
            "devices": {
                "1234567890": {
                    "type": "inverter",
                    "serial": "1234567890",
                    "model": "Unknown",
                }
            }
        }
        entry.runtime_data = co

        # Open options menu -> should include device_override and telemetry_settings
        menu = await hass.config_entries.options.async_init(entry.entry_id)
        assert menu["type"] == "menu"
        assert "device_override" in menu["menu_options"]
        assert "telemetry_settings" in menu["menu_options"]

        # Choose device_override (single device goes straight to edit form)
        form = await hass.config_entries.options.async_configure(
            menu["flow_id"], {"next_step_id": "device_override"}
        )
        assert form["type"] == "form"
        assert form["step_id"] == "device_override_edit"

        done = await hass.config_entries.options.async_configure(
            form["flow_id"],
            {
                "model_id": "eg4_12000xp",
                "grid_type": "split_phase",
                "pv_string_count": "2",
                "custom_nameplate": "Garage 12000XP",
                "allow_disruptive_opt_in": False,
            },
        )
        assert done["type"] == "create_entry"
        assert entry.options[CONF_DEVICE_OVERRIDES]["1234567890"] == {
            "model_id": "eg4_12000xp",
            "grid_type": "split_phase",
            "pv_string_count": 2,
            "custom_nameplate": "Garage 12000XP",
        }

        # Now open telemetry_settings and opt in
        menu2 = await hass.config_entries.options.async_init(entry.entry_id)
        tform = await hass.config_entries.options.async_configure(
            menu2["flow_id"], {"next_step_id": "telemetry_settings"}
        )
        assert tform["type"] == "form"
        assert tform["step_id"] == "telemetry_settings"

        # Telemetry endpoint must NOT be exposed or configurable in the UI
        schema_keys = {str(k) for k in tform["data_schema"].schema}
        assert "telemetry_endpoint" not in schema_keys

        tdone = await hass.config_entries.options.async_configure(
            tform["flow_id"],
            {
                CONF_TELEMETRY_TIER: TELEMETRY_TIER_CATALOG_AND_HEALTH,
                CONF_TELEMETRY_INCLUDE_MODEL: True,
                CONF_TELEMETRY_INCLUDE_SERIAL: False,
                CONF_CATALOG_REMOTE_REFRESH: True,
            },
        )
        assert tdone["type"] == "create_entry"
        assert entry.options[CONF_TELEMETRY_TIER] == TELEMETRY_TIER_CATALOG_AND_HEALTH
        assert "telemetry_endpoint" not in entry.options
        assert entry.options[CONF_TELEMETRY_INCLUDE_MODEL] is True
        assert entry.options[CONF_TELEMETRY_INCLUDE_SERIAL] is False
