"""Tests for EG4 select entities."""

import asyncio
from decimal import Decimal

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pylxpweb import OperatingMode
from pylxpweb.exceptions import LuxpowerAPIError

from custom_components.eg4_web_monitor.select import (
    async_setup_entry,
    decode_pv_input_mode,
    EG4OperatingModeSelect,
    EG4PVInputModeSelect,
    EG4SmartPortModeSelect,
    OPERATING_MODE_OPTIONS,
    SMART_PORT_MODE_OPTIONS,
)
from custom_components.eg4_web_monitor.cloud_requests import (
    install_cloud_request_limiter,
)
from custom_components.eg4_web_monitor.const import DOMAIN
from tests.conftest import (
    LoopbackCloudClient,
    recorded_cloud_attempts,
    wire_coordinator_write_helpers,
)


PV_MODES = [
    "NO PV",
    "PV1",
    "PV2",
    "PV3",
    "PV1 & PV2",
    "PV1 & PV3",
    "PV2 & PV3",
    "PV1 & PV2 & PV3",
]


# ── Helpers ──────────────────────────────────────────────────────────


def _mock_coordinator(
    *,
    serial: str = "1234567890",
    model: str = "FlexBOSS21",
    parameters: dict | None = None,
) -> MagicMock:
    """Build a mock EG4DataUpdateCoordinator for select tests."""
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.has_http_api = MagicMock(return_value=True)
    coordinator.is_transport_link_down = MagicMock(return_value=False)
    coordinator.async_add_listener = MagicMock(return_value=lambda: None)
    coordinator.async_refresh_device_parameters = AsyncMock()

    coordinator.data = {
        "devices": {
            serial: {
                "type": "inverter",
                "model": model,
                "features": {"inverter_family": "EG4_HYBRID"}
                if model == "FlexBOSS21"
                else {},
            }
        },
        "parameters": {serial: parameters or {}},
    }
    coordinator.get_device_info = MagicMock(return_value=None)

    # Mock inverter
    mock_inverter = MagicMock()
    mock_inverter.set_operating_mode = AsyncMock(return_value=True)
    mock_inverter.refresh = AsyncMock()
    coordinator.get_inverter_object = MagicMock(return_value=mock_inverter)

    wire_coordinator_write_helpers(coordinator)
    return coordinator


# ── Platform setup ───────────────────────────────────────────────────


class TestSelectPlatformSetup:
    """Test select platform setup."""

    @pytest.mark.asyncio
    async def test_setup_with_inverter(self, hass):
        """FlexBOSS inverter creates operating, PV input, and battery control selects."""
        coordinator = _mock_coordinator()
        entry = MagicMock()
        entry.runtime_data = coordinator

        entities = []
        await async_setup_entry(hass, entry, lambda e, **kw: entities.extend(e))

        assert len(entities) == 4
        type_names = [type(e).__name__ for e in entities]
        assert "EG4OperatingModeSelect" in type_names
        assert "EG4PVInputModeSelect" in type_names
        assert "EG4BatteryChargeControlSelect" in type_names
        assert "EG4BatteryDischargeControlSelect" in type_names

    @pytest.mark.asyncio
    @pytest.mark.parametrize("local", [False, True])
    async def test_setup_creates_gridboss_selects(self, hass, local):
        """GridBOSS devices get 4 smart port mode selects, plus 4 based-on
        selects when the GridBOSS has a local transport."""
        coordinator = _mock_coordinator()
        coordinator.data["devices"] = {
            "gb123": {"type": "gridboss", "model": "GridBOSS"}
        }
        coordinator.has_configured_local_transport = MagicMock(return_value=local)
        entry = MagicMock()
        entry.runtime_data = coordinator

        entities = []
        await async_setup_entry(hass, entry, lambda e, **kw: entities.extend(e))

        type_names = [type(e).__name__ for e in entities]
        assert type_names.count("EG4SmartPortModeSelect") == 4
        assert type_names.count("EG4SmartPortBasedOnSelect") == (4 if local else 0)
        assert len(entities) == (8 if local else 4)

    @pytest.mark.asyncio
    async def test_setup_skips_unsupported_model(self, hass):
        """Unknown model should not get select entities."""
        coordinator = _mock_coordinator(model="UnknownInverter")
        entry = MagicMock()
        entry.runtime_data = coordinator

        entities = []
        await async_setup_entry(hass, entry, lambda e, **kw: entities.extend(e))

        assert len(entities) == 0

    @pytest.mark.asyncio
    async def test_setup_sna_15k_offgrid_creates_mode_select(self, hass):
        """#259: cloud "SNA-US 15K" (EG4_OFFGRID) gets the operating-mode select.

        This is the "set mode" action the issue explicitly asked for; the
        family decides, not the model string.
        """
        coordinator = _mock_coordinator(model="SNA-US 15K")
        coordinator.data["devices"]["1234567890"]["features"] = {
            "inverter_family": "EG4_OFFGRID"
        }
        entry = MagicMock()
        entry.runtime_data = coordinator

        entities = []
        await async_setup_entry(hass, entry, lambda e, **kw: entities.extend(e))

        type_names = [type(e).__name__ for e in entities]
        assert "EG4OperatingModeSelect" in type_names
        assert "EG4PVInputModeSelect" in type_names


# ── OperatingModeSelect ──────────────────────────────────────────────


class TestOperatingModeSelect:
    """Test OperatingModeSelect entity."""

    def test_current_option_normal(self):
        """FUNC_SET_TO_STANDBY=True -> Normal."""
        coordinator = _mock_coordinator(parameters={"FUNC_SET_TO_STANDBY": True})
        device_data = coordinator.data["devices"]["1234567890"]
        select = EG4OperatingModeSelect(coordinator, "1234567890", device_data)
        assert select.current_option == "Normal"

    def test_current_option_standby(self):
        """FUNC_SET_TO_STANDBY=False -> Standby."""
        coordinator = _mock_coordinator(parameters={"FUNC_SET_TO_STANDBY": False})
        device_data = coordinator.data["devices"]["1234567890"]
        select = EG4OperatingModeSelect(coordinator, "1234567890", device_data)
        assert select.current_option == "Standby"

    def test_current_option_unknown_when_missing(self):
        """Missing parameter -> unknown, never a fabricated Normal (#765)."""
        coordinator = _mock_coordinator()
        device_data = coordinator.data["devices"]["1234567890"]
        select = EG4OperatingModeSelect(coordinator, "1234567890", device_data)
        assert select.current_option is None

    def test_optimistic_state_overrides(self):
        """Optimistic state takes precedence."""
        coordinator = _mock_coordinator(parameters={"FUNC_SET_TO_STANDBY": True})
        device_data = coordinator.data["devices"]["1234567890"]
        select = EG4OperatingModeSelect(coordinator, "1234567890", device_data)
        select._optimistic_state = "Standby"
        assert select.current_option == "Standby"

    def test_options_list(self):
        """Options should be Normal and Standby."""
        coordinator = _mock_coordinator()
        device_data = coordinator.data["devices"]["1234567890"]
        select = EG4OperatingModeSelect(coordinator, "1234567890", device_data)
        assert select.options == OPERATING_MODE_OPTIONS
        assert "Normal" in select.options
        assert "Standby" in select.options

    def test_available(self):
        """Available when device type is inverter."""
        coordinator = _mock_coordinator()
        device_data = coordinator.data["devices"]["1234567890"]
        select = EG4OperatingModeSelect(coordinator, "1234567890", device_data)
        assert select.available is True

    def test_unavailable_on_coordinator_failure(self):
        """Coordinator failure makes the select unavailable (parity with
        number/time entities)."""
        coordinator = _mock_coordinator()
        coordinator.last_update_success = False
        device_data = coordinator.data["devices"]["1234567890"]
        select = EG4OperatingModeSelect(coordinator, "1234567890", device_data)
        assert select.available is False

    @pytest.mark.asyncio
    async def test_select_normal(self):
        """Select Normal calls set_operating_mode(NORMAL)."""
        coordinator = _mock_coordinator()
        device_data = coordinator.data["devices"]["1234567890"]
        select = EG4OperatingModeSelect(coordinator, "1234567890", device_data)
        select.hass = MagicMock()
        select.entity_id = "select.test_operating_mode"
        select.async_write_ha_state = MagicMock()
        await select.async_select_option("Normal")

        inverter = coordinator.get_inverter_object("1234567890")
        inverter.set_operating_mode.assert_called_once_with(OperatingMode.NORMAL)
        inverter.refresh.assert_not_awaited()
        coordinator.async_refresh_device_parameters.assert_awaited_once_with(
            "1234567890"
        )

    @pytest.mark.asyncio
    async def test_select_standby(self):
        """Select Standby calls set_operating_mode(STANDBY)."""
        coordinator = _mock_coordinator()
        device_data = coordinator.data["devices"]["1234567890"]
        select = EG4OperatingModeSelect(coordinator, "1234567890", device_data)
        select.hass = MagicMock()
        select.entity_id = "select.test_operating_mode"
        select.async_write_ha_state = MagicMock()
        await select.async_select_option("Standby")

        inverter = coordinator.get_inverter_object("1234567890")
        inverter.set_operating_mode.assert_called_once_with(OperatingMode.STANDBY)

    @pytest.mark.asyncio
    async def test_select_failure_raises(self):
        """set_operating_mode returning False raises HomeAssistantError."""
        coordinator = _mock_coordinator()
        mock_inverter = coordinator.get_inverter_object("1234567890")
        mock_inverter.set_operating_mode = AsyncMock(return_value=False)

        device_data = coordinator.data["devices"]["1234567890"]
        select = EG4OperatingModeSelect(coordinator, "1234567890", device_data)
        select.hass = MagicMock()
        select.entity_id = "select.test_operating_mode"
        select.async_write_ha_state = MagicMock()

        with pytest.raises(HomeAssistantError, match="Failed to set"):
            await select.async_select_option("Standby")

    def test_extra_state_attributes(self):
        """Extra attributes include device_serial and standby parameter."""
        coordinator = _mock_coordinator(parameters={"FUNC_SET_TO_STANDBY": True})
        device_data = coordinator.data["devices"]["1234567890"]
        select = EG4OperatingModeSelect(coordinator, "1234567890", device_data)
        attrs = select.extra_state_attributes
        assert attrs["device_serial"] == "1234567890"
        assert attrs["standby_parameter"] is True


# ── SmartPortModeSelect ──────────────────────────────────────────────


def _mock_gridboss_coordinator(
    *,
    serial: str = "gb123",
    sensors: dict | None = None,
) -> MagicMock:
    """Build a mock coordinator with a GridBOSS device for smart port tests."""
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.has_http_api = MagicMock(return_value=True)
    coordinator.is_transport_link_down = MagicMock(return_value=False)
    coordinator.async_add_listener = MagicMock(return_value=lambda: None)
    coordinator.async_request_refresh = AsyncMock()
    coordinator.write_named_parameter = AsyncMock()

    coordinator.data = {
        "devices": {
            serial: {
                "type": "gridboss",
                "model": "GridBOSS",
                "sensors": sensors or {},
            }
        },
    }
    coordinator.get_device_info = MagicMock(return_value=None)

    # Mock client for cloud API path
    coordinator.client = MagicMock()
    coordinator.client.api.control.set_smart_port_mode = AsyncMock()

    wire_coordinator_write_helpers(coordinator)
    return coordinator


class TestSmartPortModeSelect:
    """Test SmartPortModeSelect entity."""

    def test_current_option_smart_load(self):
        """smart_load status maps to Smart Load."""
        coordinator = _mock_gridboss_coordinator(
            sensors={"smart_port1_status": "smart_load"}
        )
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=1)
        assert select.current_option == "Smart Load"

    def test_current_option_ac_couple(self):
        """ac_couple status maps to AC Couple."""
        coordinator = _mock_gridboss_coordinator(
            sensors={"smart_port2_status": "ac_couple"}
        )
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=2)
        assert select.current_option == "AC Couple"

    def test_current_option_unused(self):
        """unused status maps to Unused."""
        coordinator = _mock_gridboss_coordinator(
            sensors={"smart_port3_status": "unused"}
        )
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=3)
        assert select.current_option == "Unused"

    def test_current_option_missing(self):
        """Missing sensor returns None."""
        coordinator = _mock_gridboss_coordinator()
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=4)
        assert select.current_option is None

    def test_optimistic_state_overrides(self):
        """Optimistic state takes precedence over sensor data."""
        coordinator = _mock_gridboss_coordinator(
            sensors={"smart_port1_status": "unused"}
        )
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=1)
        select._optimistic_state = "AC Couple"
        assert select.current_option == "AC Couple"

    def test_options_list(self):
        """Unused stays representable for modes configured outside HA."""
        coordinator = _mock_gridboss_coordinator()
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=1)
        assert select.options == SMART_PORT_MODE_OPTIONS

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("local", "pointer"),
        [
            (True, "the port device's Smart Load Enable switch to turn"),
            (False, "the same portal to turn"),
        ],
    )
    async def test_unused_rejection_names_the_enable_control(self, local, pointer):
        """The Smart Load Enable switch exists only with a local transport."""
        coordinator = _mock_gridboss_coordinator(
            sensors={"smart_port1_status": "smart_load"}
        )
        coordinator.has_configured_local_transport.return_value = local
        select = EG4SmartPortModeSelect(
            coordinator, "gb123", coordinator.data["devices"]["gb123"], port=1
        )

        with pytest.raises(HomeAssistantError) as raised:
            await select.async_select_option("Unused")

        assert pointer in str(raised.value)
        coordinator.has_configured_local_transport.assert_called_once_with("gb123")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("port", [1, 2, 3, 4])
    @pytest.mark.parametrize("transport", ["cloud", "local", "hybrid"])
    @pytest.mark.parametrize("status", ["smart_load", "ac_couple", "unused", None])
    async def test_unused_rejected_before_any_side_effect(
        self, port, transport, status
    ):
        """A pause automation must fail before a destructive mode write (#629)."""
        coordinator = _mock_gridboss_coordinator(
            sensors={f"smart_port{port}_status": status}
        )
        coordinator.has_local_transport.return_value = transport != "cloud"
        coordinator.has_http_api.return_value = transport != "local"
        # Even if the local path would fail, no cloud fallback may run.
        coordinator.write_named_parameter.side_effect = HomeAssistantError("timeout")
        select = EG4SmartPortModeSelect(
            coordinator, "gb123", coordinator.data["devices"]["gb123"], port=port
        )
        select.async_write_ha_state = MagicMock()
        before = select.current_option

        with (
            patch.object(select, "_begin_optimistic_write") as begin_write,
            patch(
                "custom_components.eg4_web_monitor.select.note_port_mode_written"
            ) as note_written,
            pytest.raises(HomeAssistantError, match="separate Smart Load Enable flag"),
        ):
            await select.async_select_option("Unused")

        begin_write.assert_not_called()
        note_written.assert_not_called()
        coordinator.write_named_parameter.assert_not_awaited()
        coordinator.client.api.control.set_smart_port_mode.assert_not_awaited()
        coordinator.async_request_refresh.assert_not_awaited()
        select.async_write_ha_state.assert_not_called()
        assert select.current_option == before

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("method", "status"),
        [
            ("async_first", "smart_load"),
            ("async_previous", "smart_load"),
            ("async_next", "ac_couple"),
        ],
    )
    async def test_index_selection_cannot_bypass_unused_guard(self, method, status):
        """HA index/cycle services also reach the guard before transport writes."""
        coordinator = _mock_gridboss_coordinator(sensors={"smart_port1_status": status})
        select = EG4SmartPortModeSelect(
            coordinator, "gb123", coordinator.data["devices"]["gb123"], port=1
        )
        with pytest.raises(HomeAssistantError, match="separate Smart Load Enable flag"):
            if method == "async_first":
                await select.async_first()
            else:
                await getattr(select, method)(cycle=True)

        coordinator.write_named_parameter.assert_not_awaited()
        coordinator.client.api.control.set_smart_port_mode.assert_not_awaited()
        assert select._optimistic_state is None

    def test_available_gridboss(self):
        """Available when device type is gridboss."""
        coordinator = _mock_gridboss_coordinator()
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=1)
        assert select.available is True

    def test_unavailable_non_gridboss(self):
        """Unavailable when device type is not gridboss."""
        coordinator = _mock_gridboss_coordinator()
        coordinator.data["devices"]["gb123"]["type"] = "inverter"
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=1)
        assert select.available is False

    def test_unavailable_on_coordinator_failure(self):
        """Coordinator failure makes the smart port select unavailable
        (parity with number/time entities)."""
        coordinator = _mock_gridboss_coordinator()
        coordinator.last_update_success = False
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=1)
        assert select.available is False

    def test_lives_on_port_device(self):
        """The select sits on its port's own device, named just "Mode"."""
        coordinator = _mock_gridboss_coordinator()
        port_info = {"identifiers": {(DOMAIN, "gb123_smart_port_3")}}
        coordinator.get_smart_port_device_info = MagicMock(return_value=port_info)
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=3)
        assert select.name == "Mode"
        assert select.device_info == port_info
        coordinator.get_smart_port_device_info.assert_called_with("gb123", 3)
        # Unique ID unchanged from the GridBOSS-device era: upgrades re-parent.
        assert select.unique_id.endswith("gb123_smart_port3_mode")

    def test_gridboss_fallback_without_port_device(self):
        """No port device info (GridBOSS not reported): stay on the GridBOSS."""
        coordinator = _mock_gridboss_coordinator()
        coordinator.get_smart_port_device_info = MagicMock(return_value=None)
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=3)
        assert select.name == "Smart Port 3 Mode"
        assert select.device_info is not None
        assert select.device_info.identifiers == {(DOMAIN, "gb123")}

    @pytest.mark.asyncio
    async def test_select_option_local(self):
        """Local path writes via write_named_parameter."""
        coordinator = _mock_gridboss_coordinator()
        coordinator.has_local_transport = MagicMock(return_value=True)
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=2)
        select.hass = MagicMock()
        select.entity_id = "select.test_smart_port_2_mode"
        select.async_write_ha_state = MagicMock()

        await select.async_select_option("AC Couple")

        coordinator.write_named_parameter.assert_called_once_with(
            "BIT_MIDBOX_SP_MODE_2", 2, serial="gb123"
        )
        coordinator.async_request_refresh.assert_called_once()

    @pytest.mark.asyncio
    async def test_select_option_cloud(self):
        """Cloud path writes via set_smart_port_mode."""
        coordinator = _mock_gridboss_coordinator()
        coordinator.has_local_transport = MagicMock(return_value=False)
        result_mock = MagicMock()
        result_mock.success = True
        coordinator.client.api.control.set_smart_port_mode = AsyncMock(
            return_value=result_mock
        )
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=1)
        select.hass = MagicMock()
        select.entity_id = "select.test_smart_port_1_mode"
        select.async_write_ha_state = MagicMock()

        await select.async_select_option("Smart Load")

        coordinator.client.api.control.set_smart_port_mode.assert_called_once_with(
            "gb123", 1, 1
        )
        coordinator.async_request_refresh.assert_called_once()

    @pytest.mark.asyncio
    async def test_select_option_cloud_failure(self):
        """Cloud API failure raises HomeAssistantError."""
        coordinator = _mock_gridboss_coordinator()
        coordinator.has_local_transport = MagicMock(return_value=False)
        result_mock = MagicMock()
        result_mock.success = False
        coordinator.client.api.control.set_smart_port_mode = AsyncMock(
            return_value=result_mock
        )
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=1)
        select.hass = MagicMock()
        select.entity_id = "select.test_smart_port_1_mode"
        select.async_write_ha_state = MagicMock()

        with pytest.raises(HomeAssistantError, match="Failed to set smart port"):
            await select.async_select_option("Smart Load")

    @pytest.mark.asyncio
    async def test_select_invalid_option(self):
        """Invalid option raises HomeAssistantError."""
        coordinator = _mock_gridboss_coordinator()
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=1)
        select.hass = MagicMock()
        select.entity_id = "select.test_smart_port_1_mode"
        select.async_write_ha_state = MagicMock()

        with pytest.raises(HomeAssistantError, match="Invalid smart port mode"):
            await select.async_select_option("Invalid")

    @pytest.mark.asyncio
    async def test_select_no_transport(self):
        """No transport raises HomeAssistantError."""
        coordinator = _mock_gridboss_coordinator()
        coordinator.has_local_transport = MagicMock(return_value=False)
        coordinator.has_http_api = MagicMock(return_value=False)
        coordinator.client = None
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=1)
        select.hass = MagicMock()
        select.entity_id = "select.test_smart_port_1_mode"
        select.async_write_ha_state = MagicMock()

        with pytest.raises(HomeAssistantError, match="No local transport"):
            await select.async_select_option("Smart Load")

    @pytest.mark.asyncio
    async def test_select_hybrid_local_failure_falls_back_to_cloud(self):
        """HYBRID: local write fails -> cloud set_smart_port_mode used."""
        coordinator = _mock_gridboss_coordinator()
        coordinator.has_local_transport = MagicMock(return_value=True)
        coordinator.write_named_parameter = AsyncMock(
            side_effect=HomeAssistantError("Failed to write parameter: timeout")
        )
        result_mock = MagicMock()
        result_mock.success = True
        coordinator.client.api.control.set_smart_port_mode = AsyncMock(
            return_value=result_mock
        )
        device_data = coordinator.data["devices"]["gb123"]
        select = EG4SmartPortModeSelect(coordinator, "gb123", device_data, port=2)
        select.hass = MagicMock()
        select.entity_id = "select.test_smart_port_2_mode"
        select.async_write_ha_state = MagicMock()

        await select.async_select_option("AC Couple")

        coordinator.write_named_parameter.assert_awaited_once()
        coordinator.client.api.control.set_smart_port_mode.assert_called_once_with(
            "gb123", 2, 2
        )


class TestPVInputModeSelectAvailability:
    """PV input select availability gates on coordinator health."""

    def test_available_on_healthy_coordinator(self):
        """Available with healthy coordinator + inverter device."""
        coordinator = _mock_coordinator()
        device_data = coordinator.data["devices"]["1234567890"]
        select = EG4PVInputModeSelect(coordinator, "1234567890", device_data)
        assert select.available is True

    def test_unavailable_on_coordinator_failure(self):
        """Coordinator failure makes the select unavailable (parity with
        number/time entities)."""
        coordinator = _mock_coordinator()
        coordinator.last_update_success = False
        device_data = coordinator.data["devices"]["1234567890"]
        select = EG4PVInputModeSelect(coordinator, "1234567890", device_data)
        assert select.available is False


def _verified_write(coordinator, *, before=0, after=None, error=None, refused=False):
    """Stand in for ``write_pv_input_mode_verified``: fill the observation."""

    async def _write(serial, value, observation):
        observation.before = before
        if refused:
            observation.refused = True
            raise HomeAssistantError(
                f"Failed to write register 20: PV input mode not changed: "
                f"register 20 reads {before!r}, not a known mode 0-7"
            )
        if error is not None:
            raise error
        observation.dispatched = True
        observation.written = True
        observation.after = value if after is None else after
        return True

    coordinator.write_pv_input_mode_verified = AsyncMock(side_effect=_write)
    return coordinator.write_pv_input_mode_verified


class TestPVInputModeSelectFallback:
    """PV input mode writes: local path, HYBRID cloud fallback, LOCAL-only
    error propagation (GH hybrid link-down parity with switches)."""

    def _select(self, coordinator) -> EG4PVInputModeSelect:
        # A recognized current value: writes are refused over an unknown or
        # unread register (#798, covered in TestPVInputModeFailClosed).
        coordinator.data["parameters"]["1234567890"].setdefault("HOLD_PV_INPUT_MODE", 0)
        device_data = coordinator.data["devices"]["1234567890"]
        select = EG4PVInputModeSelect(coordinator, "1234567890", device_data)
        select.hass = MagicMock()
        select.entity_id = "select.test_pv_input_mode"
        select.async_write_ha_state = MagicMock()
        return select

    @pytest.mark.asyncio
    async def test_local_write_success(self):
        """Local path uses the verified same-lease register write."""
        coordinator = _mock_coordinator()
        coordinator.has_local_transport = MagicMock(return_value=True)
        write = _verified_write(coordinator)
        select = self._select(coordinator)

        await select.async_select_option("PV1 & PV2")

        write.assert_awaited_once()
        assert write.await_args.args[:2] == ("1234567890", 4)

    @pytest.mark.asyncio
    async def test_hybrid_local_failure_does_not_fall_back_to_cloud(self):
        """HYBRID (#798): the cloud path cannot re-check register 20's
        current word, so a local failure propagates instead of retrying."""
        coordinator = _mock_coordinator()
        coordinator.has_local_transport = MagicMock(return_value=True)
        write = _verified_write(
            coordinator,
            error=HomeAssistantError("Failed to write register 20: timeout"),
        )
        coordinator.client = MagicMock()
        coordinator.client.api.control.write_parameter = AsyncMock()
        select = self._select(coordinator)

        with pytest.raises(HomeAssistantError, match="timeout"):
            await select.async_select_option("PV1")

        write.assert_awaited_once()
        coordinator.client.api.control.write_parameter.assert_not_awaited()
        assert select._optimistic_state is None

    @pytest.mark.asyncio
    async def test_local_only_failure_still_raises(self):
        """LOCAL-only: no cloud client -> the local error propagates."""
        coordinator = _mock_coordinator()
        coordinator.has_local_transport = MagicMock(return_value=True)
        coordinator.has_http_api = MagicMock(return_value=False)
        coordinator.client = None
        _verified_write(
            coordinator,
            error=HomeAssistantError("Failed to write register 20: timeout"),
        )
        select = self._select(coordinator)

        with pytest.raises(HomeAssistantError, match="timeout"):
            await select.async_select_option("PV1")

    @pytest.mark.asyncio
    async def test_link_down_still_writes_locally_only(self):
        """Known-down link in HYBRID: no cloud shortcut for this control."""
        coordinator = _mock_coordinator()
        coordinator.has_local_transport = MagicMock(return_value=True)
        coordinator.is_transport_link_down = MagicMock(return_value=True)
        write = _verified_write(
            coordinator,
            error=HomeAssistantError("Failed to write register 20: link down"),
        )
        coordinator.client = MagicMock()
        coordinator.client.api.control.write_parameter = AsyncMock()
        select = self._select(coordinator)

        with pytest.raises(HomeAssistantError, match="link down"):
            await select.async_select_option("PV2")

        write.assert_awaited_once()
        coordinator.client.api.control.write_parameter.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_configured_but_unattached_local_refuses_without_writing(self):
        coordinator = _mock_coordinator()
        coordinator.has_local_transport = MagicMock(return_value=False)
        coordinator.has_configured_local_transport = MagicMock(return_value=True)
        write = _verified_write(coordinator)
        coordinator.client = MagicMock()
        coordinator.client.api.control.write_parameter = AsyncMock()
        select = self._select(coordinator)

        with pytest.raises(HomeAssistantError, match="local connection"):
            await select.async_select_option("PV2")

        write.assert_not_awaited()
        coordinator.client.api.control.write_parameter.assert_not_awaited()
        assert select._optimistic_state is None

    @pytest.mark.asyncio
    async def test_cloud_only_writes_via_portal_without_seeding(self):
        """Cloud-only: the portal path, with its decimal-string values."""
        coordinator = _mock_coordinator(parameters={"HOLD_PV_INPUT_MODE": "4"})
        coordinator.has_local_transport = MagicMock(return_value=False)
        coordinator.has_configured_local_transport = MagicMock(return_value=False)
        write = _verified_write(coordinator)
        result_mock = MagicMock()
        result_mock.success = True
        coordinator.client = MagicMock()
        coordinator.client.api.control.write_parameter = AsyncMock(
            return_value=result_mock
        )
        coordinator.client.api.control.read_parameters = AsyncMock(
            return_value=MagicMock(parameters={"HOLD_PV_INPUT_MODE": "4"})
        )
        select = self._select(coordinator)
        assert select.current_option == "PV1 & PV2"

        await select.async_select_option("PV2")

        write.assert_not_awaited()
        coordinator.client.api.control.write_parameter.assert_called_once_with(
            "1234567890", "HOLD_PV_INPUT_MODE", "2", single_attempt=True
        )
        coordinator.note_parameters_written.assert_not_called()


LOGIN_REPLY = {
    "success": True,
    "userId": 1,
    "parentUserId": 1,
    "username": "user",
    "readonly": False,
    "role": "VIEWER",
    "realName": "User",
    "email": "user@example.invalid",
    "countryText": "",
    "currentContinentIndex": 0,
    "currentRegionIndex": 0,
    "regions": [],
    "currentCountryIndex": 0,
    "countrys": [],
    "timezone": "WEST8",
    "timezoneText": "GMT -8",
    "language": "ENGLISH",
    "telNumber": "",
    "address": "",
    "platform": "EG4",
    "plants": [],
    "clusterId": 1,
    "needHideDisChgEnergy": False,
    "allowRemoteSupport": False,
    "allowViewerVisitOptimalSet": False,
    "allowViewerVisitWeatherSet": False,
    "chartColorValues": "",
    "tempUnit": "CELSIUS",
    "tempUnitText": "",
    "dateFormat": "",
    "userChartRecord": "",
    "firewallNotificationEnable": "",
    "userCreateDate": "",
    "userCreatedDays": 0,
}


class _Portal:
    """A loopback portal that counts reads, writes and logins."""

    READ = "/WManage/web/maintain/remoteRead/read"
    WRITE = "/WManage/web/maintain/remoteSet/write"
    LOGIN = "/WManage/api/login"

    def __init__(self) -> None:
        self.seen: list[str] = []
        self.session_valid = True
        self.mode = "0"
        self.write_reply = {"success": True}
        self.redirect_reads_to: str | None = None

    async def handle(self, request: web.Request) -> web.StreamResponse:
        self.seen.append(request.path)
        if request.path == self.LOGIN:
            self.session_valid = True
            return web.json_response(LOGIN_REPLY)
        if request.path not in (self.READ, self.WRITE):
            return web.json_response({"success": True, "rows": [], "total": 0})
        if not self.session_valid:
            return web.Response(text="<html>login</html>", content_type="text/html")
        if request.path == self.WRITE:
            return web.json_response(self.write_reply)
        if self.redirect_reads_to is not None:
            return web.Response(
                status=307, headers={"Location": self.redirect_reads_to}
            )
        return web.json_response(
            {
                "success": True,
                "inverterSn": "1234567890",
                "deviceType": 6,
                "startRegister": 20,
                "pointNumber": 1,
                "valueFrame": "",
                "HOLD_PV_INPUT_MODE": self.mode,
            }
        )

    def control_requests(self) -> list[str]:
        """Reads and writes in order, without the login's own requests."""
        return [path for path in self.seen if path in (self.READ, self.WRITE)]


@pytest.fixture
async def portal(socket_enabled):
    fake = _Portal()
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", fake.handle)
    server = TestServer(app)
    await server.start_server()
    client = LoopbackCloudClient(str(server.make_url("")))
    # As in production: every request goes through the shared limiter.
    install_cloud_request_limiter(client, limit=1)
    await client.login()
    fake.seen.clear()
    coordinator = _mock_coordinator(parameters={"HOLD_PV_INPUT_MODE": "0"})
    coordinator.has_local_transport = MagicMock(return_value=False)
    coordinator.has_configured_local_transport = MagicMock(return_value=False)
    coordinator.client = client
    yield fake, TestPVInputModeSelectFallback()._select(coordinator)
    await client.close()
    await server.close()


class TestPVInputModePortalWrite:
    """Cloud-only writes, counted at a real HTTP server."""

    @pytest.mark.asyncio
    async def test_expired_session_is_renewed_before_the_only_write(self, portal):
        """The client still believes in its session; the portal does not."""
        fake, select = portal
        fake.session_valid = False

        await select.async_select_option("PV2")

        assert fake.seen.count(fake.LOGIN) == 1
        assert fake.control_requests() == [fake.READ, fake.READ, fake.WRITE]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("message", ["DATAFRAME_TIMEOUT", "DEVICE_BUSY"])
    async def test_transient_error_is_unknown_and_not_repeated(self, portal, message):
        fake, select = portal
        fake.write_reply = {"success": False, "msg": message}

        with pytest.raises(HomeAssistantError, match="may or may not have changed"):
            await select.async_select_option("PV2")

        assert fake.control_requests() == [fake.READ, fake.WRITE]
        assert select._optimistic_state is None

    @pytest.mark.asyncio
    async def test_unknown_current_mode_blocks_the_write(self, portal):
        """The cached mode is known, but the portal now reports another value."""
        fake, select = portal
        fake.mode = "512"

        with pytest.raises(HomeAssistantError, match="512"):
            await select.async_select_option("PV2")

        assert fake.control_requests() == [fake.READ]

    @pytest.mark.asyncio
    async def test_failed_read_sends_no_write(self, portal):
        fake, select = portal
        select.coordinator.client.api.control.read_parameters = AsyncMock(
            side_effect=LuxpowerAPIError("offline")
        )

        with pytest.raises(HomeAssistantError, match="not changed.*offline"):
            await select.async_select_option("PV2")

        assert fake.control_requests() == []

    @pytest.mark.asyncio
    @pytest.mark.allow_real_cloud_request_path
    async def test_redirected_read_stays_on_the_test_server(self, portal, dns_lookups):
        """pylxpweb 0.10.0 doesn't follow a redirect to another server (#861).

        The select turns that refusal into its own error, so the empty record of
        connection attempts is what shows that the client stayed here."""
        fake, select = portal
        fake.redirect_reads_to = "http://example.invalid/blocked"

        with pytest.raises(HomeAssistantError, match="not changed"):
            await select.async_select_option("PV2")

        assert dns_lookups == []
        assert recorded_cloud_attempts() == []
        assert fake.control_requests() == [fake.READ]


class TestPVInputModeOffGrid:
    """Off-grid firmware gives register 20 other meanings (pylxpweb #454).

    The 12000XP image (CEAA) names 0 "DC source input", 3 "Same for 2 MPPTs"
    and 4 "PV1,PV2,independent", and later turns a stored 1 or 2 into 4.
    """

    SERIAL = "1234567890"

    def _select(self, raw, *, code=54, firmware="ceaa-0709", local=True):
        coordinator = _mock_coordinator(parameters={"HOLD_PV_INPUT_MODE": raw})
        coordinator.data["devices"][self.SERIAL].update(
            model="12000XP",
            features={"inverter_family": "EG4_OFFGRID", "device_type_code": code},
            firmware_version=firmware,
        )
        coordinator.has_local_transport = MagicMock(return_value=local)
        coordinator.has_configured_local_transport = MagicMock(return_value=local)
        _verified_write(coordinator, before=raw)
        coordinator.client = MagicMock()
        control = coordinator.client.api.control
        control.read_parameters = AsyncMock(
            return_value=MagicMock(parameters={"HOLD_PV_INPUT_MODE": str(raw)})
        )
        control.write_parameter = AsyncMock(return_value=MagicMock(success=True))
        select = TestPVInputModeSelectFallback()._select(coordinator)
        return coordinator, select

    @pytest.mark.parametrize(
        ("raw", "option"),
        [
            (0, "DC source input"),
            (1, None),
            (2, None),
            (3, "Same for 2 MPPTs"),
            (4, "PV1 & PV2"),
            ("4", "PV1 & PV2"),
            (5, None),
            (512, None),
        ],
    )
    def test_12000xp_shows_the_firmware_meaning(self, raw, option):
        _, select = self._select(raw)

        assert select.current_option == option
        assert option is None or option in select.options
        attributes = select.extra_state_attributes
        assert attributes["raw_value"] == raw
        assert attributes["raw_value_recognized"] is (option is not None)

    @pytest.mark.parametrize(
        ("code", "firmware"),
        [
            (54, "ccaa-1515"),  # 6000XP
            (38, "ccaa-1515"),
            (16390, "CHAA-0606"),  # SNA PRO-EU (#760), if its code gets mapped
            (54, None),
        ],
    )
    @pytest.mark.parametrize("raw", [0, 1, 2, 3, 4, 7])
    def test_other_off_grid_models_show_only_the_undisputed_mode(
        self, code, firmware, raw
    ):
        _, select = self._select(raw, code=code, firmware=firmware)

        assert select.options == ["PV1 & PV2"]
        assert select.current_option == ("PV1 & PV2" if raw == 4 else None)
        assert select.extra_state_attributes["raw_value"] == raw

    @pytest.mark.asyncio
    @pytest.mark.parametrize("local", [True, False], ids=["local", "cloud-only"])
    @pytest.mark.parametrize("code", [54, 38, 2102, 16390])
    @pytest.mark.parametrize("option", ["DC source input", *PV_MODES])
    async def test_every_change_fails_and_sends_nothing(self, option, code, local):
        """Through Home Assistant's own entry point, as an automation does."""
        coordinator, select = self._select(4, code=code, local=local)

        with pytest.raises(HomeAssistantError) as err:
            await select.async_handle_select_option(option)

        if option in select.options:
            assert "off-grid" in str(err.value)
            assert "EG4 or Luxpower portal" in str(err.value)
        else:
            assert isinstance(err.value, ServiceValidationError)
        coordinator.write_pv_input_mode_verified.assert_not_awaited()
        coordinator.client.api.control.read_parameters.assert_not_awaited()
        coordinator.client.api.control.write_parameter.assert_not_awaited()
        assert select.current_option == "PV1 & PV2"
        assert select._optimistic_state is None

    @pytest.mark.asyncio
    async def test_family_found_during_the_portal_read_stops_the_write(self):
        coordinator, select = self._select(4, local=False)
        features = coordinator.data["devices"][self.SERIAL]["features"]
        features.update(inverter_family="EG4_HYBRID", device_type_code=2092)
        select = TestPVInputModeSelectFallback()._select(coordinator)

        async def _read(*args, **kwargs):
            features.update(inverter_family="EG4_OFFGRID", device_type_code=54)
            return MagicMock(parameters={"HOLD_PV_INPUT_MODE": "4"})

        coordinator.client.api.control.read_parameters = AsyncMock(side_effect=_read)

        with pytest.raises(
            HomeAssistantError, match="off-grid.*EG4 or Luxpower portal"
        ):
            await select.async_select_option("PV1")

        coordinator.client.api.control.write_parameter.assert_not_awaited()

    def test_hybrid_labels_are_unchanged(self):
        coordinator = _mock_coordinator(parameters={"HOLD_PV_INPUT_MODE": 0})
        select = TestPVInputModeSelectFallback()._select(coordinator)

        assert select.options == PV_MODES
        assert select.current_option == "NO PV"


class TestPVInputModeFailClosed:
    """#798: an unrecognized register-20 value surfaces raw, blocks writes
    (including the cloud fallback), and the local write is verified by its
    own same-lease readback rather than the shared cache."""

    SERIAL = "1234567890"

    def _select(
        self, raw, *, cloud=True, device=None
    ) -> tuple[MagicMock, EG4PVInputModeSelect]:
        params = {} if raw is None else {"HOLD_PV_INPUT_MODE": raw}
        coordinator = _mock_coordinator(parameters=params)
        coordinator.data["devices"][self.SERIAL].update(device or {})
        coordinator.has_local_transport = MagicMock(return_value=True)
        _verified_write(coordinator, before=raw)
        if cloud:
            result = MagicMock()
            result.success = True
            coordinator.client = MagicMock()
            coordinator.client.api.control.write_parameter = AsyncMock(
                return_value=result
            )
        else:
            coordinator.has_http_api = MagicMock(return_value=False)
            coordinator.client = None
        coordinator.async_refresh_device_parameters = AsyncMock(return_value=True)
        device_data = coordinator.data["devices"][self.SERIAL]
        select = EG4PVInputModeSelect(coordinator, self.SERIAL, device_data)
        select.hass = MagicMock()
        select.entity_id = "select.test_pv_input_mode"
        select.async_write_ha_state = MagicMock()
        return coordinator, select

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (0, 0),
            (7, 7),
            ("4", 4),
            (" 4 ", 4),
            (512, None),  # LXP-LB-BR field value (#798)
            (8, None),
            (-1, None),
            ("-1", None),
            ("512", None),
            (4.0, None),
            (4.5, None),
            (float("inf"), None),
            (Decimal("4.5"), None),
            (Decimal("4"), None),
            (True, None),
            ("PV1", None),
            ("9" * 5000, None),  # past int()'s digit limit: must not raise
            ("\uff14", None),  # fullwidth 4: decimal, but not a wire form
            ("", None),
            (None, None),
        ],
    )
    def test_decode_only_accepts_exact_known_modes(self, raw, expected):
        assert decode_pv_input_mode(raw) == expected

    def test_unrecognized_value_is_unknown_with_raw_attributes(self):
        _, select = self._select(512)

        assert select.current_option is None
        assert select.extra_state_attributes == {
            "raw_value": 512,
            "raw_value_recognized": False,
            "raw_value_source": "cache",
            "raw_value_hex": "0x0200",
        }

    def test_recognized_value_decodes_and_reports_raw(self):
        _, select = self._select(4)

        assert select.current_option == "PV1 & PV2"
        assert select.extra_state_attributes["raw_value_recognized"] is True

    def _lxp_lb_br(
        self, raw, *, code=44, firmware="EAAB-2A2B", family="LXP", cloud=True
    ):
        """The select on a unit like those in #798."""
        device = {
            "features": {"inverter_family": family, "device_type_code": code},
            "firmware_version": firmware,
        }
        return self._select(raw, cloud=cloud, device=device)

    # The labels the reporter's portal lists for these values (#798).
    @pytest.mark.parametrize(
        ("raw", "option"),
        [
            (0x0200, "NO PV"),
            (0x0201, "PV1"),
            (0x0202, "PV2"),
            (0x0203, "PV3"),
            (0x0204, "PV1 & PV2"),
            (0x0205, "PV1 & PV3"),
            (0x0206, "PV2 & PV3"),
            (0x0207, "PV1 & PV2 & PV3"),
        ],
    )
    def test_observed_lxp_lb_br_words_show_the_mode(self, raw, option):
        _, select = self._lxp_lb_br(raw)

        assert select.current_option == option
        # The word as a whole is still not understood.
        assert select.extra_state_attributes == {
            "raw_value": raw,
            "raw_value_recognized": False,
            "raw_value_source": "cache",
            "raw_value_hex": f"0x{raw:04X}",
        }

    @pytest.mark.parametrize(
        ("raw", "unit"),
        [
            (0x0208, {}),
            (0x0104, {}),
            (0x0304, {}),
            (0x0A04, {}),
            (0x10204, {}),
            (-508, {}),
            ("516", {}),  # the portal's decoded form, never a raw word
            (516.0, {}),
            (0x0204, {"code": 12}),
            (0x0204, {"code": None}),
            (0x0204, {"firmware": "EAAB-2A2C"}),
            (0x0204, {"firmware": "EAAB-2728"}),
            (0x0204, {"firmware": "FAAB-2A2B"}),
            (0x0204, {"firmware": None}),
            (0x0204, {"family": "EG4_HYBRID", "code": 2092}),
        ],
    )
    def test_anything_else_stays_unknown(self, raw, unit):
        _, select = self._lxp_lb_br(raw, **unit)

        assert select.current_option is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize("cloud", [True, False], ids=["hybrid", "local"])
    @pytest.mark.parametrize("option", PV_MODES)
    @pytest.mark.parametrize("mode", range(8))
    async def test_a_shown_lxp_lb_br_mode_does_not_allow_a_write(
        self, mode, option, cloud
    ):
        """Writing the mode alone could lose the 0x02, so nothing is sent.

        This includes the option already shown. Called through Home Assistant's
        own entry point, as an automation does.
        """
        coordinator, select = self._lxp_lb_br(0x0200 + mode, cloud=cloud)
        assert select.current_option == PV_MODES[mode]

        with pytest.raises(
            HomeAssistantError, match=f"0x020{mode}.*EG4 or Luxpower portal"
        ):
            await select.async_handle_select_option(option)

        coordinator.write_pv_input_mode_verified.assert_not_awaited()
        if cloud:
            assert coordinator.client.mock_calls == []
        assert select.current_option == PV_MODES[mode]
        assert select._optimistic_state is None

    @pytest.mark.asyncio
    async def test_cloud_only_lxp_lb_br_is_unchanged(self):
        """The portal reports the plain mode, which can still be changed."""
        coordinator, select = self._lxp_lb_br("4")
        coordinator.has_local_transport = MagicMock(return_value=False)
        coordinator.has_configured_local_transport = MagicMock(return_value=False)
        control = coordinator.client.api.control
        control.read_parameters = AsyncMock(
            return_value=MagicMock(parameters={"HOLD_PV_INPUT_MODE": "4"})
        )
        assert select.current_option == "PV1 & PV2"
        assert select.extra_state_attributes["raw_value_recognized"] is True

        await select.async_select_option("PV2")

        control.write_parameter.assert_awaited_once_with(
            self.SERIAL, "HOLD_PV_INPUT_MODE", "2", single_attempt=True
        )
        coordinator.write_pv_input_mode_verified.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("raw", [512, None])
    async def test_unrecognized_or_unread_cache_blocks_every_write(self, raw):
        coordinator, select = self._select(raw)

        with pytest.raises(HomeAssistantError, match="PV input mode not changed"):
            await select.async_select_option("NO PV")

        coordinator.write_pv_input_mode_verified.assert_not_awaited()
        coordinator.client.api.control.write_parameter.assert_not_awaited()
        assert select.current_option is None
        assert select._optimistic_state is None

    @pytest.mark.asyncio
    async def test_fresh_local_refusal_suppresses_cloud_fallback(self):
        """Cache says 4, but the same-lease read sees 512: no write anywhere."""
        coordinator, select = self._select(4)
        _verified_write(coordinator, before=512, refused=True)

        with pytest.raises(HomeAssistantError, match="512"):
            await select.async_select_option("NO PV")

        coordinator.client.api.control.write_parameter.assert_not_awaited()
        assert select._optimistic_state is None

    @pytest.mark.asyncio
    async def test_unknown_value_published_during_failed_local_blocks_cloud(self):
        """A refresh publishes 512 while the local attempt is pending; the
        attempt then times out. The cloud fallback must re-check and refuse."""
        coordinator, select = self._select(4)

        async def _timeout(serial, value, observation):
            coordinator.data["parameters"][serial]["HOLD_PV_INPUT_MODE"] = 512
            raise HomeAssistantError("Failed to write register 20: timeout")

        coordinator.write_pv_input_mode_verified = AsyncMock(side_effect=_timeout)

        with pytest.raises(HomeAssistantError, match="timeout"):
            await select.async_select_option("NO PV")

        coordinator.client.api.control.write_parameter.assert_not_awaited()
        # The published 512 now blocks the next call before any write.
        with pytest.raises(HomeAssistantError, match="unrecognized raw value 512"):
            await select.async_select_option("NO PV")
        assert coordinator.write_pv_input_mode_verified.await_count == 1

    @pytest.mark.asyncio
    async def test_local_readback_mismatch_raises_not_success(self, caplog):
        """The #798 field log: wrote 0, read back 512, logged as success."""
        coordinator, select = self._select(4)
        write = _verified_write(coordinator, before=4, after=512)

        with caplog.at_level("INFO"):
            with pytest.raises(HomeAssistantError, match="reads back 512"):
                await select.async_select_option("NO PV")

        assert write.await_args.args[:2] == (self.SERIAL, 0)
        assert "Successfully set" not in caplog.text
        assert select._optimistic_state is None
        # The device's actual value is re-read for display.
        coordinator.async_refresh_device_parameters.assert_awaited_once_with(
            self.SERIAL
        )
        coordinator.client.api.control.write_parameter.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_success_is_judged_by_readback_not_cache(self, caplog):
        """A refresh that reports a (cloud) "0" while the local readback says
        512 must not turn into a false success, and vice versa."""
        coordinator, select = self._select(4)
        _verified_write(coordinator, before=4, after=512)

        async def _cloud_refresh(serial: str) -> bool:
            coordinator.data["parameters"][serial]["HOLD_PV_INPUT_MODE"] = "0"
            return True

        coordinator.async_refresh_device_parameters = AsyncMock(
            side_effect=_cloud_refresh
        )

        with caplog.at_level("INFO"):
            with pytest.raises(HomeAssistantError, match="reads back 512"):
                await select.async_select_option("NO PV")
        assert "Successfully set" not in caplog.text

    @pytest.mark.asyncio
    async def test_local_readback_match_logs_success(self, caplog):
        coordinator, select = self._select(4, cloud=False)
        _verified_write(coordinator, before=4, after=0)

        async def _refresh(serial: str) -> bool:
            coordinator.data["parameters"][serial]["HOLD_PV_INPUT_MODE"] = 0
            return True

        coordinator.async_refresh_device_parameters = AsyncMock(side_effect=_refresh)

        with caplog.at_level("INFO"):
            await select.async_select_option("NO PV")

        assert "Successfully set PV input mode to NO PV" in caplog.text
        assert select.current_option == "NO PV"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("failure", ["incomplete", "error"])
    async def test_failed_refresh_does_not_question_a_verified_write(
        self, caplog, failure
    ):
        """The readback already confirmed the mode; only the refresh failed."""
        coordinator, select = self._select(4, cloud=False)
        _verified_write(coordinator, before=4, after=0)
        coordinator.async_refresh_device_parameters = AsyncMock(
            **(
                {"return_value": False}
                if failure == "incomplete"
                else {"side_effect": HomeAssistantError("link down")}
            )
        )

        with caplog.at_level("INFO"):
            await select.async_select_option("NO PV")

        assert "Successfully set PV input mode to NO PV" in caplog.text
        assert "not confirmed" not in caplog.text
        assert "the new mode was read back" in caplog.text
        assert select.current_option == "NO PV"

    @pytest.mark.asyncio
    async def test_refusal_points_to_the_portal(self):
        coordinator, select = self._select(512, cloud=False)
        with pytest.raises(HomeAssistantError, match="EG4 or Luxpower portal"):
            await select.async_select_option("NO PV")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("refresh_error", [None, HomeAssistantError("down")])
    async def test_unreadable_readback_is_an_unknown_outcome(
        self, caplog, refresh_error
    ):
        coordinator, select = self._select(4, cloud=False)

        async def _no_readback(serial, value, observation):
            observation.before = 4
            observation.dispatched = True
            observation.written = True
            return True

        coordinator.write_pv_input_mode_verified = AsyncMock(side_effect=_no_readback)
        coordinator.async_refresh_device_parameters = AsyncMock(
            return_value=False, side_effect=refresh_error
        )

        with caplog.at_level("INFO"):
            with pytest.raises(HomeAssistantError, match="may or may not have changed"):
                await select.async_select_option("NO PV")

        assert "Successfully set" not in caplog.text
        assert coordinator.write_pv_input_mode_verified.await_count == 1
        # The device's last known value is shown, not the requested one.
        assert select.current_option == "PV1 & PV2"
        assert select._optimistic_state is None

    @pytest.mark.asyncio
    async def test_live_unknown_from_refusal_survives_into_the_next_call(self):
        """Cache 4, same-lease 512: refused, shown unknown, and a second call
        (link now down, so cloud-only) is refused without a new read."""
        coordinator, select = self._select(4)
        _verified_write(coordinator, before=512, refused=True)

        with pytest.raises(HomeAssistantError, match="512"):
            await select.async_select_option("NO PV")

        assert select.current_option is None
        assert select.extra_state_attributes == {
            "raw_value": 512,
            "raw_value_recognized": False,
            "raw_value_source": "write_read",
            "raw_value_hex": "0x0200",
        }
        coordinator.is_transport_link_down = MagicMock(return_value=True)
        with pytest.raises(HomeAssistantError, match="unrecognized raw value 512"):
            await select.async_select_option("NO PV")
        coordinator.client.api.control.write_parameter.assert_not_awaited()
        assert coordinator.write_pv_input_mode_verified.await_count == 1

    @pytest.mark.asyncio
    async def test_live_unknown_from_readback_survives_a_failed_refresh(self):
        coordinator, select = self._select(4)
        _verified_write(coordinator, before=4, after=512)
        coordinator.async_refresh_device_parameters = AsyncMock(return_value=False)

        with pytest.raises(HomeAssistantError, match="reads back 512"):
            await select.async_select_option("NO PV")

        assert select.current_option is None
        assert select.extra_state_attributes["raw_value"] == 512
        with pytest.raises(HomeAssistantError, match="PV input mode not changed"):
            await select.async_select_option("PV1")

    @staticmethod
    def _freshness(source: str, generation: int, *, write_during_read=False):
        freshness = MagicMock()
        freshness.observation = MagicMock(
            return_value=MagicMock(source=source, generation=generation)
        )
        freshness.is_current = MagicMock(return_value=True)
        freshness.last_read = MagicMock(
            generation=generation, write_during_read=write_during_read
        )
        return freshness

    @pytest.mark.asyncio
    async def test_live_unknown_is_superseded_only_by_a_newer_local_read(self):
        coordinator, select = self._select(4)
        coordinator.parameter_freshness = MagicMock(
            return_value=self._freshness("local", 3)
        )
        _verified_write(coordinator, before=512, refused=True)
        with pytest.raises(HomeAssistantError):
            await select.async_select_option("NO PV")
        assert select.current_option is None

        # Same local generation, a cloud read, or a read that overlapped a
        # write: still unknown.
        for fresh in (
            self._freshness("local", 3),
            self._freshness("cloud", 9),
            self._freshness("local", 9, write_during_read=True),
        ):
            coordinator.parameter_freshness = MagicMock(return_value=fresh)
            assert select.current_option is None

        # A newer local read wins.
        coordinator.parameter_freshness = MagicMock(
            return_value=self._freshness("local", 4)
        )
        assert select.current_option == "PV1 & PV2"
        assert select.extra_state_attributes["raw_value_source"] == "cache"

    @pytest.mark.asyncio
    async def test_dispatched_but_unacknowledged_write_is_not_retried_via_cloud(
        self,
    ):
        coordinator, select = self._select(4)

        async def _lost_ack(serial, value, observation):
            observation.before = 4
            observation.dispatched = True
            raise HomeAssistantError("Failed to write register 20: timeout")

        coordinator.write_pv_input_mode_verified = AsyncMock(side_effect=_lost_ack)

        with pytest.raises(HomeAssistantError, match="timeout"):
            await select.async_select_option("NO PV")

        coordinator.client.api.control.write_parameter.assert_not_awaited()
        assert select._optimistic_state is None

    @pytest.mark.asyncio
    async def test_unknown_published_by_partial_refresh_beats_optimism(self, caplog):
        """Readback unreadable; the follow-up refresh is partial (False) but
        publishes 512. It is shown as unknown, not as the requested option."""
        coordinator, select = self._select(4, cloud=False)

        async def _no_readback(serial, value, observation):
            observation.before = 4
            observation.dispatched = True
            observation.written = True
            return True

        async def _partial(serial: str) -> bool:
            coordinator.data["parameters"][serial]["HOLD_PV_INPUT_MODE"] = 512
            return False

        coordinator.write_pv_input_mode_verified = AsyncMock(side_effect=_no_readback)
        coordinator.async_refresh_device_parameters = AsyncMock(side_effect=_partial)

        with caplog.at_level("INFO"):
            with pytest.raises(HomeAssistantError, match="may or may not have changed"):
                await select.async_select_option("NO PV")

        assert "Successfully set" not in caplog.text

        assert select.current_option is None
        assert select._optimistic_state is None
        assert select._optimistic_retained is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize("stage", ["write", "refresh"])
    async def test_cancellation_clears_optimism_and_propagates(self, stage):
        coordinator, select = self._select(4, cloud=False)
        if stage == "write":
            coordinator.write_pv_input_mode_verified = AsyncMock(
                side_effect=asyncio.CancelledError
            )
        else:
            _verified_write(coordinator, before=4, after=0)
            coordinator.async_refresh_device_parameters = AsyncMock(
                side_effect=asyncio.CancelledError
            )

        with pytest.raises(asyncio.CancelledError):
            await select.async_select_option("NO PV")

        assert select._optimistic_state is None
        assert select.current_option == "PV1 & PV2"

    @pytest.mark.asyncio
    async def test_polled_local_unknown_survives_a_later_cloud_read(self):
        """Round 3 #1: a local poll reads 512; a cloud refresh then reports
        "0". The select stays unknown and refuses before any write."""
        coordinator, select = self._select(512)
        coordinator.parameter_freshness = MagicMock(
            return_value=self._freshness("local", 2)
        )
        assert select.current_option is None

        coordinator.data["parameters"][self.SERIAL]["HOLD_PV_INPUT_MODE"] = "0"
        coordinator.parameter_freshness = MagicMock(
            return_value=self._freshness("cloud", 3)
        )
        assert select.current_option is None
        assert select.extra_state_attributes["raw_value"] == 512
        assert select.extra_state_attributes["raw_value_source"] == "poll"
        with pytest.raises(HomeAssistantError, match="512"):
            await select.async_select_option("NO PV")
        coordinator.write_pv_input_mode_verified.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_shown_mode_ends_when_the_portal_reports_another(self):
        """HYBRID with the local link down: the kept word is no longer current.

        It still blocks every write.
        """
        coordinator, select = self._lxp_lb_br(0x0204)
        parameters = coordinator.data["parameters"][self.SERIAL]

        def _read(source, generation, value):
            parameters["HOLD_PV_INPUT_MODE"] = value
            coordinator.parameter_freshness = MagicMock(
                return_value=self._freshness(source, generation)
            )

        _read("local", 2, 0x0204)
        assert select.current_option == "PV1 & PV2"
        # The portal reports the same mode, then another, then nothing usable.
        _read("cloud", 3, "4")
        assert select.current_option == "PV1 & PV2"
        for generation, value in ((4, "0"), (5, "9"), (6, None)):
            _read("cloud", generation, value)
            assert select.current_option is None
            assert select.extra_state_attributes["raw_value"] == 0x0204

        for option in ("NO PV", "PV1 & PV2"):
            with pytest.raises(HomeAssistantError, match="0x0204"):
                await select.async_select_option(option)
        coordinator.write_pv_input_mode_verified.assert_not_awaited()
        assert coordinator.client.mock_calls == []

        _read("local", 7, 0x0200)
        assert select.current_option == "NO PV"

    @pytest.mark.asyncio
    async def test_newer_local_read_that_is_still_unknown_keeps_blocking(self):
        coordinator, select = self._select(4)
        coordinator.parameter_freshness = MagicMock(
            return_value=self._freshness("local", 1)
        )
        _verified_write(coordinator, before=512, refused=True)
        with pytest.raises(HomeAssistantError):
            await select.async_select_option("NO PV")

        coordinator.data["parameters"][self.SERIAL]["HOLD_PV_INPUT_MODE"] = 513
        coordinator.parameter_freshness = MagicMock(
            return_value=self._freshness("local", 2)
        )
        assert select.current_option is None
        coordinator.data["parameters"][self.SERIAL]["HOLD_PV_INPUT_MODE"] = "0"
        coordinator.parameter_freshness = MagicMock(
            return_value=self._freshness("cloud", 3)
        )
        assert select.current_option is None
        assert select.extra_state_attributes["raw_value"] == 513

    @pytest.mark.asyncio
    async def test_target_change_refusal_over_a_known_word_is_not_kept(self):
        """Round 3 #3: only an unrecognized refusing word is retained."""
        coordinator, select = self._select(4)
        _verified_write(coordinator, before=4, refused=True)

        with pytest.raises(HomeAssistantError):
            await select.async_select_option("NO PV")

        assert select.current_option == "PV1 & PV2"
        assert select._live_unknown_raw is None
