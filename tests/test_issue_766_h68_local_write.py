"""Local H68 (AC Charge Start Time 1) on the one display-verified unit (#766).

The evidence is one EG4_OFFGRID 12000XP 15 kW unit (type 54, EG4-15KXP,
ceaa-0709). A display edit moved raw H68 and was restored. A guarded local
FC06 write appeared on the unit's own display. Published model and firmware
are cached, so the write re-reads serial, H19, H0-H1 and H7-H10 on the bus
before the single FC06. Everything else keeps the #558 fail-closed routing.
"""

from datetime import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.exceptions import HomeAssistantError

from pylxpweb.transports._register_readers import decode_firmware_from_registers
from pylxpweb.transports.config import TransportConfig, TransportType
from custom_components.eg4_web_monitor.const import (
    CONNECTION_TYPE_LOCAL,
    DOMAIN,
    INVERTER_FAMILY_EG4_OFFGRID,
    SCHEDULE_TIME_TYPES,
)
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.time import EG4ScheduleTimeEntity
from custom_components.eg4_web_monitor.utils import (
    ac_charge_start_1_local_allowed,
    allows_local_ac_charge_start_1_write,
)
from tests.test_offgrid_write_routing import SERIAL, _prep

# HOLD_MODEL low byte bits 5-7 carry the power rating; 7 decodes to 15 kW.
H0_15KW = 7 << 5
BLOCKED = r"register {}\b.*not hardware-verified.*cloud API only.*558"


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        data={"username": "user", "password": "pass", "plant_id": "12345"},
    )


def _device(**overrides: Any) -> dict[str, Any]:
    device: dict[str, Any] = {
        "type": "inverter",
        "model": "EG4-15KXP",
        "serial": SERIAL,
        "firmware_version": "ceaa-0709",
        "features": {
            "inverter_family": INVERTER_FAMILY_EG4_OFFGRID,
            "device_type_code": 54,
        },
    }
    for key, value in overrides.items():
        if key in ("inverter_family", "device_type_code", "family_source"):
            device["features"][key] = value
        else:
            device[key] = value
    return device


def _spec(key: str) -> Any:
    return next(spec for spec in SCHEDULE_TIME_TYPES if spec.key == key)


def test_reporter_raw_words_decode_to_gated_firmware() -> None:
    """The reporter's FC03 H7-H10 words give the gated string.

    The decode keeps H9's high byte and H10's low byte only, so this pins the
    string match, not the full build identity.
    """
    assert decode_firmware_from_registers([0x6563, 0x6161, 0x0700, 0x0109]) == (
        "ceaa-0709"
    )


class TestPredicate:
    @pytest.mark.parametrize("firmware", ["ceaa-0709", "CEAA-0709"])
    def test_tested_identity_matches(self, firmware: str) -> None:
        assert allows_local_ac_charge_start_1_write(_device(firmware_version=firmware))

    @pytest.mark.parametrize(
        "overrides",
        [
            pytest.param({"firmware_version": "ceaa-0710"}, id="other-ceaa-build"),
            pytest.param({"firmware_version": "ccaa-1515"}, id="ccaa"),
            pytest.param({"firmware_version": "Unknown"}, id="unknown-firmware"),
            pytest.param({"firmware_version": None}, id="no-firmware"),
            pytest.param({"model": "EG4-12KXP"}, id="12k-rating"),
            pytest.param({"model": "EG4-6KXP"}, id="6000xp"),
            pytest.param({"model": "12000XP"}, id="cloud-model-name"),
            pytest.param({"model": None}, id="no-model"),
            pytest.param({"device_type_code": 38}, id="type-38"),
            pytest.param({"device_type_code": 2102}, id="type-2102"),
            pytest.param(
                {"inverter_family": "EG4_HYBRID", "device_type_code": 2092},
                id="hybrid-family",
            ),
            pytest.param({"family_source": "model_fallback"}, id="model-fallback"),
            pytest.param({"family_source": "configured"}, id="configured-family"),
            pytest.param({"identity_unavailable": True}, id="identity-unavailable"),
            pytest.param({"error": "read failed"}, id="error"),
            pytest.param({"type": "gridboss"}, id="not-inverter"),
        ],
    )
    def test_mismatch_rejects(self, overrides: dict[str, Any]) -> None:
        assert allows_local_ac_charge_start_1_write(_device(**overrides)) is False

    def test_absent_features_reject(self) -> None:
        device = _device()
        del device["features"]
        assert allows_local_ac_charge_start_1_write(device) is False


def _gate_coordinator(**kw: Any) -> MagicMock:
    coordinator = MagicMock()
    coordinator.is_local_only = MagicMock(return_value=kw.get("local_only", True))
    coordinator.has_http_api = MagicMock(return_value=kw.get("http", False))
    coordinator.last_update_success = kw.get("success", True)
    coordinator.data = {"devices": {SERIAL: _device(serial=kw.get("serial", SERIAL))}}
    return coordinator


class TestModeGate:
    def test_pure_local_allows(self) -> None:
        assert ac_charge_start_1_local_allowed(_gate_coordinator(), SERIAL)

    @pytest.mark.parametrize(
        "kw",
        [
            pytest.param({"local_only": False}, id="not-local-only"),
            pytest.param({"http": True}, id="cloud-client"),
            pytest.param({"success": False}, id="last-update-failed"),
            pytest.param({"serial": "SYNTH00002"}, id="serial-mismatch"),
        ],
    )
    def test_rejects(self, kw: dict[str, Any]) -> None:
        assert ac_charge_start_1_local_allowed(_gate_coordinator(**kw), SERIAL) is False


@pytest.fixture
async def local(hass, mock_config_entry, monkeypatch):
    """Real coordinator, endpoint gate and capability on a fake wire."""
    monkeypatch.setattr(
        "custom_components.eg4_web_monitor.coordinator._CONTROL_TRANSACTION_LOCKS", {}
    )
    mock_config_entry.add_to_hass(hass)
    coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
    coordinator.connection_type = CONNECTION_TYPE_LOCAL
    coordinator.client = None
    coordinator.last_update_success = True
    coordinator.data = {"devices": {SERIAL: _device()}, "parameters": {SERIAL: {}}}
    wire = MagicMock(serial=SERIAL)
    wire.read_serial_number = AsyncMock(return_value=SERIAL)
    wire.read_device_type = AsyncMock(return_value=54)
    wire.read_parameters = AsyncMock(return_value={0: H0_15KW, 1: 0})
    wire.read_firmware_version = AsyncMock(return_value="ceaa-0709")
    wire.write_parameters = AsyncMock(return_value=True)
    coordinator._raw_transport_factory = lambda config: wire
    capability = coordinator._create_bus_capability(
        TransportConfig(
            host="test.invalid",
            port=502,
            serial=SERIAL,
            transport_type=TransportType.MODBUS_TCP,
        )
    )
    inverter = MagicMock(
        serial_number=SERIAL, transport=capability, transport_link_down=False
    )
    coordinator._inverter_cache[SERIAL] = inverter
    entity = EG4ScheduleTimeEntity(
        coordinator, SERIAL, _spec("ac_charge"), 1, is_end=False
    )
    _prep(entity)
    entity._async_refresh_parameters = AsyncMock(return_value=True)
    return coordinator, wire, inverter, entity


class TestVerifiedWrite:
    async def test_writes_h68_after_live_reads(self, local) -> None:
        _, wire, _, entity = local
        await entity.async_set_value(time(14, 30))
        # The reporter's own capture: 14:30 packs to 0x1E0E.
        wire.write_parameters.assert_awaited_once_with({68: 0x1E0E})
        wire.read_serial_number.assert_awaited_once()
        wire.read_device_type.assert_awaited_once()
        wire.read_parameters.assert_awaited_once_with(0, 2)
        wire.read_firmware_version.assert_awaited_once()

    @pytest.mark.parametrize(
        ("method", "result"),
        [
            pytest.param("read_serial_number", "SYNTH00002", id="serial"),
            pytest.param("read_device_type", 38, id="type-38"),
            pytest.param("read_device_type", 2102, id="type-2102"),
            pytest.param("read_parameters", {0: 6 << 5, 1: 0}, id="12kw-model"),
            pytest.param("read_parameters", {}, id="model-unreadable"),
            pytest.param("read_firmware_version", "ceaa-0710", id="firmware"),
            pytest.param("read_firmware_version", "", id="no-firmware"),
        ],
    )
    async def test_live_mismatch_never_writes(self, local, method, result) -> None:
        _, wire, _, entity = local
        getattr(wire, method).return_value = result
        with pytest.raises(HomeAssistantError, match="identity changed"):
            await entity.async_set_value(time(14, 30))
        wire.write_parameters.assert_not_awaited()

    @pytest.mark.parametrize("change", ["family", "inverter", "cloud", "serial"])
    async def test_recheck_after_live_reads(self, local, change) -> None:
        coordinator, wire, _, entity = local

        async def change_target() -> str:
            device = coordinator.data["devices"][SERIAL]
            if change == "family":
                device["features"]["family_source"] = "model_fallback"
            elif change == "inverter":
                coordinator._inverter_cache[SERIAL] = MagicMock(serial_number=SERIAL)
            elif change == "cloud":
                coordinator.has_http_api = MagicMock(return_value=True)
            else:
                device["serial"] = "SYNTH00002"
            return "ceaa-0709"

        wire.read_firmware_version.side_effect = change_target
        with pytest.raises(HomeAssistantError):
            await entity.async_set_value(time(14, 30))
        wire.write_parameters.assert_not_awaited()

    @pytest.mark.parametrize(
        ("schedule", "window", "is_end", "register"),
        [
            ("ac_charge", 1, True, 69),
            ("ac_charge", 2, False, 70),
            ("ac_charge", 3, True, 73),
            ("ac_first", 1, False, 152),
        ],
    )
    async def test_other_schedule_registers_stay_blocked(
        self, local, schedule, window, is_end, register
    ) -> None:
        """H69-H73 were only read; the exception does not extend by packing."""
        coordinator, wire, _, _ = local
        entity = EG4ScheduleTimeEntity(
            coordinator, SERIAL, _spec(schedule), window, is_end=is_end
        )
        _prep(entity)
        with pytest.raises(HomeAssistantError, match=BLOCKED.format(register)):
            await entity.async_set_value(time(14, 30))
        wire.write_parameters.assert_not_awaited()
        wire.read_serial_number.assert_not_awaited()

    @pytest.mark.parametrize(
        "overrides",
        [
            pytest.param({"identity_unavailable": True}, id="static-config-data"),
            pytest.param({"firmware_version": "ceaa-0710"}, id="cached-firmware"),
            pytest.param({"model": "EG4-12KXP"}, id="cached-model"),
        ],
    )
    async def test_cached_precheck_blocks_without_bus_reads(
        self, local, overrides
    ) -> None:
        coordinator, wire, _, entity = local
        coordinator.data["devices"][SERIAL] = _device(**overrides)
        with pytest.raises(HomeAssistantError, match=BLOCKED.format(68)):
            await entity.async_set_value(time(14, 30))
        wire.read_serial_number.assert_not_awaited()
        wire.write_parameters.assert_not_awaited()

    async def test_direct_call_rechecks_gate(self, local) -> None:
        """The coordinator method refuses on its own when the gate is closed."""
        coordinator, wire, _, _ = local
        coordinator.data["devices"][SERIAL]["model"] = "EG4-12KXP"
        with pytest.raises(HomeAssistantError, match="not verified"):
            await coordinator.write_ac_charge_start_1_verified(SERIAL, 0x1E0E)
        wire.write_parameters.assert_not_awaited()

    @pytest.mark.parametrize("value", [-1, 0x10000, True])
    async def test_rejects_out_of_range_value(self, local, value) -> None:
        coordinator, wire, _, _ = local
        with pytest.raises(HomeAssistantError, match="Invalid"):
            await coordinator.write_ac_charge_start_1_verified(SERIAL, value)
        wire.write_parameters.assert_not_awaited()
