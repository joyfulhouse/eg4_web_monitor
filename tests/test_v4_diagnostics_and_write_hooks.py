"""v4 tests for DeviceProfile FC04 input masking, OTel write hook & diagnostics."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant
from pylxpweb.devices.inverters._features import InverterFamily
from pylxpweb.schema import DeviceKind, resolve_profile

from custom_components.eg4_web_monitor.device_overrides import apply_profile_input_masks
from custom_components.eg4_web_monitor.diagnostics import _v4_diagnostics_summary
from custom_components.eg4_web_monitor.telemetry import (
    EG4TelemetryPipeline,
    TelemetryConfig,
)
from custom_components.eg4_web_monitor.utils import async_write_with_cloud_fallback


class TestApplyProfileInputMasks:
    def test_ceaa_masks_generator_and_load_energy_sensors(self) -> None:
        profile = resolve_profile(
            kind=DeviceKind.INVERTER,
            family=InverterFamily.EG4_OFFGRID,
            type_code=54,
            firmware_version="ceaa-0709",
        )
        sensors = {
            "generator_power": 1234,
            "generator_energy_today": 0.1,
            "generator_energy_total": 99.9,
            "load_energy_today": 0.0,
            "load_energy_total": 0.0,
            "pv_total_power": 4500,
        }
        removed = apply_profile_input_masks(profile, sensors)
        assert "generator_power" in removed
        assert "generator_energy_today" in removed
        assert "load_energy_today" in removed
        assert sensors == {"pv_total_power": 4500}

    def test_faab_hybrid_masks_eps_apparent_power_only(self) -> None:
        profile = resolve_profile(
            kind=DeviceKind.INVERTER,
            family=InverterFamily.EG4_HYBRID,
            type_code=2092,
            firmware_version="FAAB-2727",
        )
        sensors = {
            "eps_apparent_power_l1": 111,
            "eps_l2_apparent_power": 222,
            "generator_power": 500,
            "pv_total_power": 3200,
        }
        removed = apply_profile_input_masks(profile, sensors)
        assert set(removed) == {"eps_apparent_power_l1", "eps_l2_apparent_power"}
        assert sensors == {"generator_power": 500, "pv_total_power": 3200}


class TestOTelWriteFallbackHook:
    @pytest.mark.asyncio
    async def test_emits_write_span_when_telemetry_enabled(
        self, hass: HomeAssistant
    ) -> None:
        profile = resolve_profile(
            kind=DeviceKind.INVERTER,
            family=InverterFamily.EG4_HYBRID,
            type_code=2092,
            firmware_version="FAAB-2727",
        )
        telemetry = EG4TelemetryPipeline(
            hass,
            TelemetryConfig(
                tier="register_evidence",
                integration_version="4.0.0-beta.1",
                library_version="1.0.0-beta.1",
            ),
        )
        coordinator = MagicMock()
        coordinator.telemetry = telemetry
        coordinator.get_device_profile = MagicMock(return_value=profile)
        coordinator.has_local_transport = MagicMock(return_value=True)
        coordinator.has_http_api = MagicMock(return_value=True)
        coordinator.is_transport_link_down = MagicMock(return_value=False)
        coordinator.data = {
            "devices": {
                "5412345678": {
                    "type": "inverter",
                    "features": {
                        "inverter_family": "EG4_HYBRID",
                        "device_type_code": 2092,
                    },
                }
            }
        }

        local_write = AsyncMock()
        await async_write_with_cloud_fallback(
            coordinator,
            "5412345678",
            "battery_charge_current",
            local_write=local_write,
            cloud_write=AsyncMock(),
        )
        local_write.assert_awaited_once()
        assert len(telemetry._span_queue) == 1
        assert telemetry._span_queue[0]["name"] == "eg4.control.write"


class TestV4DiagnosticsSummary:
    def test_v4_diagnostics_aliases_serials_and_reports_overlays(self) -> None:
        profile = resolve_profile(
            kind=DeviceKind.INVERTER,
            family=InverterFamily.EG4_OFFGRID,
            type_code=54,
            firmware_version="ceaa-0709",
        )
        coordinator = MagicMock()
        coordinator.data = {"devices": {"5412345678": {"type": "inverter"}}}
        coordinator.get_device_profile = MagicMock(return_value=profile)
        coordinator.catalog_service.catalog.catalog_version = "2027.01.0"
        coordinator.telemetry.enabled = False
        coordinator.telemetry.config.tier = "off"

        summary = _v4_diagnostics_summary(coordinator, {"5412345678": "SN_1"})
        assert summary["catalog_version"] == "2027.01.0"
        assert summary["telemetry"] == {"enabled": False, "tier": "off"}
        assert "5412345678" not in summary["profiles"]
        assert "SN_1" in summary["profiles"]
        assert summary["profiles"]["SN_1"]["firmware_line"] == "CEAA"
        assert "fw_line:CEAA" in summary["profiles"]["SN_1"]["overlays"]
        assert "quick_charge" in summary["profiles"]["SN_1"]["absent_fields"]
