"""Tests for network scan config flow steps."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant import config_entries, data_entry_flow
from homeassistant.core import HomeAssistant

from custom_components.eg4_web_monitor.const import DOMAIN

# Patch targets: local imports inside config_flow methods
_PATCH_NETWORK = "homeassistant.components.network.async_get_adapters"
_PATCH_SCANNER = "pylxpweb.scanner.NetworkScanner"
_PATCH_DISCOVER_MODBUS = (
    "custom_components.eg4_web_monitor._config_flow.discover_modbus_device"
)

_MOCK_ADAPTERS = [
    {
        "enabled": True,
        "ipv4": [{"address": "192.168.1.100", "network_prefix": 24}],
    }
]


def _make_scan_result(
    ip: str = "192.168.1.50",
    port: int = 502,
    device_type_name: str = "MODBUS_VERIFIED",
    serial: str | None = "SYNTH10000",
    model_family: str | None = "EG4_HYBRID",
    mac_vendor: str | None = None,
):
    """Create a mock ScanResult."""
    from pylxpweb.scanner.types import DeviceType

    mock = MagicMock()
    mock.ip = ip
    mock.port = port
    mock.device_type = DeviceType[device_type_name]
    mock.serial = serial
    mock.model_family = model_family
    mock.mac_vendor = mac_vendor
    mock.display_label = (
        f"{model_family or 'Unknown'} ({serial or 'N/A'}) @ {ip}:{port}"
    )
    mock.is_verified = device_type_name == "MODBUS_VERIFIED"
    mock.is_dongle_candidate = device_type_name == "DONGLE_CANDIDATE"
    return mock


async def _navigate_to_scan_config(hass: HomeAssistant):
    """Init flow and navigate to network_scan_config step."""
    with patch(_PATCH_NETWORK, new_callable=AsyncMock, return_value=_MOCK_ADAPTERS):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        assert result["step_id"] == "user"

        # Select local path
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"next_step_id": "local_device_type"},
        )
        assert result["step_id"] == "local_device_type"

        # Select scan network
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"next_step_id": "network_scan_config"},
        )
        assert result["type"] == data_entry_flow.FlowResultType.FORM
        assert result["step_id"] == "network_scan_config"
    return result


async def _submit_scan_and_wait(hass: HomeAssistant, flow_id: str, scanner_mock):
    """Submit scan config, wait for background task, and return the result step."""
    with patch(_PATCH_SCANNER, return_value=scanner_mock):
        # Submit scan config → shows progress spinner
        result = await hass.config_entries.flow.async_configure(
            flow_id,
            {
                "ip_range": "192.168.1.0/24",
                "scan_modbus": True,
                "scan_dongle": False,
                "timeout": 0.5,
            },
        )
        assert result["type"] == data_entry_flow.FlowResultType.SHOW_PROGRESS

        # Wait for background scan task to complete and flow to auto-advance
        await hass.async_block_till_done()

        # HA auto-advances through progress_done → next step
        result = await hass.config_entries.flow.async_configure(flow_id)
    return result


class TestNetworkScanConfig:
    """Tests for network_scan_config step."""

    async def test_scan_config_shows_form(self, hass: HomeAssistant):
        """Scan config step shows form with default IP range."""
        result = await _navigate_to_scan_config(hass)
        assert result["type"] == data_entry_flow.FlowResultType.FORM
        assert "ip_range" in result["data_schema"].schema

    async def test_scan_config_invalid_range(self, hass: HomeAssistant):
        """Invalid IP range shows error."""
        result = await _navigate_to_scan_config(hass)

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"ip_range": "not-valid", "scan_modbus": True, "scan_dongle": False},
        )
        assert result["type"] == data_entry_flow.FlowResultType.FORM
        assert result["errors"]["ip_range"] == "invalid_ip_range"


class TestNetworkScanResults:
    """Tests for network scan results step."""

    async def test_scan_finds_modbus_device(self, hass: HomeAssistant):
        """Scan finds a Modbus device → shows results with selection."""
        mock_result = _make_scan_result()

        mock_scanner_instance = MagicMock()

        async def mock_scan_gen():
            yield mock_result

        mock_scanner_instance.scan = mock_scan_gen

        result = await _navigate_to_scan_config(hass)
        result = await _submit_scan_and_wait(
            hass, result["flow_id"], mock_scanner_instance
        )

        assert result["step_id"] == "network_scan_results"
        assert result["type"] == data_entry_flow.FlowResultType.FORM

    async def test_scan_finds_nothing(self, hass: HomeAssistant):
        """Empty scan results → shows empty menu."""
        mock_scanner_instance = MagicMock()

        async def mock_scan_gen():
            return
            yield  # makes this an async generator

        mock_scanner_instance.scan = mock_scan_gen

        result = await _navigate_to_scan_config(hass)
        result = await _submit_scan_and_wait(
            hass, result["flow_id"], mock_scanner_instance
        )

        assert result["step_id"] == "network_scan_empty"
        assert result["type"] == data_entry_flow.FlowResultType.MENU
        # New setup keeps the onboarding manual-entry steps plus the batteries-only
        # fallback when no inverters are detected; reconfigure gets its own
        # (tests/test_config_flow_existing_installation.py, #725).
        assert result["menu_options"] == [
            "local_modbus",
            "local_dongle",
            "battery_bridge",
        ]

    async def test_select_modbus_device_prefills_form(self, hass: HomeAssistant):
        """Selecting a Modbus device pre-fills the modbus form."""
        mock_result = _make_scan_result(ip="192.168.1.50", port=502)

        mock_scanner_instance = MagicMock()

        async def mock_scan_gen():
            yield mock_result

        mock_scanner_instance.scan = mock_scan_gen

        result = await _navigate_to_scan_config(hass)

        mock_device = MagicMock()
        mock_device.serial = "SYNTH10000"

        result = await _submit_scan_and_wait(
            hass, result["flow_id"], mock_scanner_instance
        )
        assert result["step_id"] == "network_scan_results"

        with patch(_PATCH_DISCOVER_MODBUS, return_value=mock_device) as mock_discover:
            # Select the discovered device → pre-fills modbus form → calls discover
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"device": "192.168.1.50"},
            )

        # The modbus step should have been called with pre-filled IP
        assert mock_discover.called
        call_args = mock_discover.call_args
        assert call_args[0][0] == "192.168.1.50"
        assert call_args[0][1] == 502

    async def test_scan_finds_dongle_candidate(self, hass: HomeAssistant):
        """Scan finds a dongle candidate → shows results."""
        mock_result = _make_scan_result(
            ip="192.168.1.100",
            port=8000,
            device_type_name="DONGLE_CANDIDATE",
            serial=None,
            model_family=None,
            mac_vendor="Espressif",
        )

        mock_scanner_instance = MagicMock()

        async def mock_scan_gen():
            yield mock_result

        mock_scanner_instance.scan = mock_scan_gen

        result = await _navigate_to_scan_config(hass)
        result = await _submit_scan_and_wait(
            hass, result["flow_id"], mock_scanner_instance
        )

        assert result["step_id"] == "network_scan_results"
        assert result["type"] == data_entry_flow.FlowResultType.FORM


# =============================================================================
# Discovery Model Info Tests — _read_device_info_from_transport()
# =============================================================================


def _has_from_registers() -> bool:
    """Check if pylxpweb has InverterModelInfo.from_registers (added post-0.9.0)."""
    try:
        from pylxpweb.devices.inverters import InverterModelInfo

        return hasattr(InverterModelInfo, "from_registers")
    except ImportError:
        return False


_needs_from_registers = pytest.mark.skipif(
    not _has_from_registers(),
    reason="Requires pylxpweb with InverterModelInfo.from_registers() (>0.9.0)",
)


class TestDiscoveryModelInfo:
    """Test that discovery reads HOLD_MODEL for accurate model names."""

    @staticmethod
    def _make_transport(
        device_type_code: int = 10284,
        power_rating: int | None = None,
    ) -> MagicMock:
        """Build a mock transport with optional HOLD_MODEL register data.

        When power_rating is provided, read_parameters(0, 2) returns
        register values that encode power_rating in bits 5-7 of the low
        byte of reg0, plus bit 8 of reg1 for the FlexBOSS offset (+8).
        When power_rating is None, read_parameters raises to simulate
        a transport that cannot read HOLD_MODEL.
        """
        transport = MagicMock()
        transport.read_device_type = AsyncMock(return_value=device_type_code)
        transport.read_firmware_version = AsyncMock(return_value="FAAB-2525")
        transport.read_parallel_config = AsyncMock(return_value=0)

        runtime = MagicMock()
        runtime.pv_total_power = 100.0
        runtime.battery_soc = 50
        transport.read_runtime = AsyncMock(return_value=runtime)

        if power_rating is not None:
            # Encode power_rating: base in bits 5-7 of low byte of reg0,
            # offset of 8 via bit 8 of reg1 (FlexBOSS family).
            if power_rating >= 8:
                base = power_rating - 8
                reg1 = 0x0109  # bit 8 set → +8 offset
            else:
                base = power_rating
                reg1 = 0x0009
            reg0 = 0x8600 | (base << 5)
            transport.read_parameters = AsyncMock(return_value={0: reg0, 1: reg1})
        else:
            # Simulate transport that can't read registers 0-1
            transport.read_parameters = AsyncMock(
                side_effect=Exception("Cannot read registers")
            )

        return transport

    async def test_flexboss21_model_from_hold_model(self):
        """Discovery resolves FlexBOSS21 via HOLD_MODEL powerRating=8."""
        from custom_components.eg4_web_monitor._config_flow.discovery import (
            _read_device_info_from_transport,
        )

        transport = self._make_transport(device_type_code=10284, power_rating=8)
        device = await _read_device_info_from_transport(transport, "SYNTH10000")

        assert device.model == "FlexBOSS21"

    @_needs_from_registers
    async def test_flexboss18_model_from_hold_model(self):
        """Discovery resolves FlexBOSS18 via HOLD_MODEL powerRating=9."""
        from custom_components.eg4_web_monitor._config_flow.discovery import (
            _read_device_info_from_transport,
        )

        transport = self._make_transport(device_type_code=10284, power_rating=9)
        device = await _read_device_info_from_transport(transport, "SYNTH10000")

        assert device.model == "FlexBOSS18"

    @_needs_from_registers
    async def test_18kpv_model_from_hold_model(self):
        """Discovery resolves 18KPV via HOLD_MODEL powerRating=6."""
        from custom_components.eg4_web_monitor._config_flow.discovery import (
            _read_device_info_from_transport,
        )

        transport = self._make_transport(device_type_code=2092, power_rating=6)
        device = await _read_device_info_from_transport(transport, "SYNTH00004")

        assert device.model == "18KPV"

    async def test_fallback_when_hold_model_unreadable(self):
        """Discovery falls back to default name when HOLD_MODEL registers unreadable."""
        from custom_components.eg4_web_monitor._config_flow.discovery import (
            _read_device_info_from_transport,
        )

        transport = self._make_transport(device_type_code=10284)
        device = await _read_device_info_from_transport(transport, "SYNTH10000")

        assert device.model == "FlexBOSS21"

    async def test_gridboss_skips_model_info_read(self):
        """Discovery skips HOLD_MODEL read for GridBOSS devices."""
        from custom_components.eg4_web_monitor._config_flow.discovery import (
            _read_device_info_from_transport,
        )

        transport = self._make_transport(device_type_code=50, power_rating=0)
        device = await _read_device_info_from_transport(transport, "5012345678")

        assert device.model == "GridBOSS"
        assert device.is_gridboss is True

    async def test_gridboss_skips_parallel_config_read(self):
        """Discovery never reads input register 113 on GridBOSS (issue #596).

        On MID devices input registers 112-113 hold the
        ac_couple3_energy_total_l1 lifetime counter; decoding it as
        parallel config fabricates a parallel role once the counter
        exceeds 6553.6 kWh. GridBOSS must report standalone defaults.
        """
        from custom_components.eg4_web_monitor._config_flow.discovery import (
            _read_device_info_from_transport,
        )

        transport = self._make_transport(device_type_code=50, power_rating=0)
        # Energy counter high word nonzero — would decode as role=master
        # (0x0001 & 0x03 = 1).
        transport.read_parallel_config = AsyncMock(return_value=0x0001)
        device = await _read_device_info_from_transport(transport, "5012345678")

        transport.read_parallel_config.assert_not_called()
        assert device.parallel_number == 0
        assert device.parallel_master_slave == 0
        assert device.parallel_phase == 0

    async def test_inverter_reads_parallel_config(self):
        """Discovery still reads and decodes parallel config for inverters."""
        from custom_components.eg4_web_monitor._config_flow.discovery import (
            _read_device_info_from_transport,
        )

        transport = self._make_transport(device_type_code=10284, power_rating=8)
        transport.read_parallel_config = AsyncMock(return_value=0x0205)
        device = await _read_device_info_from_transport(transport, "SYNTH10000")

        transport.read_parallel_config.assert_awaited_once()
        assert device.parallel_number == 2
        assert device.parallel_master_slave == 1  # master
        assert device.parallel_phase == 1


class TestStandaloneBatteryDetection:
    """Regression coverage for holding-register-only batteries (#574)."""

    @pytest.mark.parametrize(
        ("registers", "protocol_name"),
        [
            (
                {
                    **{address: 0 for address in range(42)},
                    19: 97,
                    21: 59,
                    22: 5254,
                    24: 26,
                    25: 30000,
                    30: 19,
                    32: 100,
                    37: 3288,
                    38: 3283,
                    41: 16,
                },
                "eg4_master",
            ),
            (
                {
                    **{address: 0 for address in range(42)},
                    0: 5259,
                    1: 0,
                    **{address: 3286 + (address % 4) for address in range(2, 18)},
                    18: 26,
                    21: 171,
                    22: 140,
                    23: 100,
                    24: 61,
                    30: 18,
                    36: 16,
                    37: 2800,
                },
                "eg4_slave",
            ),
        ],
    )
    async def test_modbus_discovery_identifies_battery_after_inverter_probe_fails(
        self,
        registers: dict[int, int],
        protocol_name: str,
    ) -> None:
        from custom_components.eg4_web_monitor._config_flow.discovery import (
            StandaloneBatteryDetectedError,
            discover_modbus_device,
        )

        transport = MagicMock()
        transport.async_ensure_connected = AsyncMock()
        transport.read_serial_number = AsyncMock(
            side_effect=TimeoutError("input registers not served")
        )
        transport.read_parameters = AsyncMock(return_value=registers)
        registry = MagicMock()
        registry.async_retry_failed_shutdowns = AsyncMock()
        registry.create_discovery_capability.return_value = transport
        registry.async_shutdown_capabilities = AsyncMock()

        with pytest.raises(StandaloneBatteryDetectedError) as error:
            await discover_modbus_device(
                "192.0.2.10",
                unit_id=3,
                endpoint_bus_registry=registry,
            )

        assert error.value.protocol_name == protocol_name
        transport.read_parameters.assert_awaited_once_with(0, 42)
        registry.async_shutdown_capabilities.assert_awaited_once_with((transport,))

    async def test_non_battery_holding_registers_preserve_original_failure(
        self,
    ) -> None:
        from custom_components.eg4_web_monitor._config_flow.discovery import (
            discover_modbus_device,
        )

        original_error = TimeoutError("input registers not served")
        transport = MagicMock()
        transport.async_ensure_connected = AsyncMock()
        transport.read_serial_number = AsyncMock(side_effect=original_error)
        transport.read_parameters = AsyncMock(
            return_value={address: 0 for address in range(42)}
        )
        registry = MagicMock()
        registry.async_retry_failed_shutdowns = AsyncMock()
        registry.create_discovery_capability.return_value = transport
        registry.async_shutdown_capabilities = AsyncMock()

        with pytest.raises(TimeoutError) as error:
            await discover_modbus_device(
                "192.0.2.10",
                endpoint_bus_registry=registry,
            )

        assert error.value is original_error
