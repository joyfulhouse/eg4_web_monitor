"""Tests for HA location + inverter register grid/phase/voltage corroboration."""

from __future__ import annotations

import pytest

from custom_components.eg4_web_monitor._config_flow import EG4ConfigFlow
from custom_components.eg4_web_monitor._config_flow.discovery import DiscoveredDevice
from custom_components.eg4_web_monitor.const import (
    CONF_GRID_TYPE,
    GRID_TYPE_SINGLE_PHASE,
    GRID_TYPE_SPLIT_PHASE,
    GRID_TYPE_THREE_PHASE,
    INVERTER_FAMILY_LXP,
)
from custom_components.eg4_web_monitor.grid_inference import infer_grid_from_hass
from pylxpweb.devices.inverters._features import GridType


class TestHassLocationAndRegisterCorroboration:
    def test_brazil_mixed_voltage_selects_single_vs_split_from_live_registers(
        self, hass
    ) -> None:
        hass.config.country = "BR"
        hass.config.time_zone = "America/Sao_Paulo"

        # Brazil 220V monofásico LXP-LB (type 44): previously defaulted to split_phase!
        mono_br = DiscoveredDevice(
            serial="BR00000001",
            model="LXP-LB-BR 10K",
            family=INVERTER_FAMILY_LXP,
            device_type_code=44,
            firmware_version="EAAB-2A2B",
            is_gridboss=False,
            grid_voltage_r=221.4,
            grid_voltage_s=0.0,
            grid_voltage_t=0.0,
            grid_frequency=60.0,
        )
        res_mono = infer_grid_from_hass(
            hass, device=mono_br, device_default=GRID_TYPE_SPLIT_PHASE
        )
        assert res_mono.grid_type == GridType.SINGLE_PHASE
        assert res_mono.nominal_voltage_v == 220
        assert res_mono.nominal_frequency_hz == 60
        assert res_mono.mixed_voltage_region is True
        assert res_mono.corroborated is True

        # Brazil 127/220V bifásico LXP-LB: L1=127V, L2=127V, L-L=220V
        split_br = DiscoveredDevice(
            serial="BR00000002",
            model="LXP-LB-BR 10K",
            family=INVERTER_FAMILY_LXP,
            device_type_code=44,
            firmware_version="EAAB-2A2B",
            is_gridboss=False,
            grid_voltage_r=220.8,
            grid_l1_voltage=127.1,
            grid_l2_voltage=126.9,
            grid_frequency=60.0,
        )
        res_split = infer_grid_from_hass(
            hass, device=split_br, device_default=GRID_TYPE_SINGLE_PHASE
        )
        assert res_split.grid_type == GridType.SPLIT_PHASE
        assert res_split.nominal_voltage_v == 220
        assert res_split.corroborated is True

    @pytest.mark.asyncio
    async def test_local_device_confirmed_prefills_corroborated_grid_type(
        self, hass
    ) -> None:
        hass.config.country = "BR"
        hass.config.time_zone = "America/Fortaleza"

        flow = EG4ConfigFlow()
        flow.hass = hass
        flow._pending_device = DiscoveredDevice(
            serial="BR00000003",
            model="LXP-LB-BR 10K",
            family=INVERTER_FAMILY_LXP,
            device_type_code=44,
            firmware_version="EAAB-2A2B",
            is_gridboss=False,
            grid_voltage_r=220.0,
            grid_voltage_s=0.0,
            grid_voltage_t=0.0,
            grid_frequency=60.0,
        )
        res = await flow.async_step_local_device_confirmed(None)
        assert res["step_id"] == "local_device_confirmed"
        defaults = res["data_schema"]({})
        assert defaults[CONF_GRID_TYPE] == GRID_TYPE_SINGLE_PHASE

        # Now test three-phase Germany
        hass.config.country = "DE"
        hass.config.time_zone = "Europe/Berlin"
        flow._pending_device = DiscoveredDevice(
            serial="DE00000001",
            model="LXP-EU 12K",
            family=INVERTER_FAMILY_LXP,
            device_type_code=12,
            firmware_version="EAAB-2728",
            is_gridboss=False,
            grid_voltage_r=230.5,
            grid_voltage_s=231.0,
            grid_voltage_t=229.8,
            grid_frequency=50.0,
        )
        res_de = await flow.async_step_local_device_confirmed(None)
        assert res_de["data_schema"]({})[CONF_GRID_TYPE] == GRID_TYPE_THREE_PHASE
