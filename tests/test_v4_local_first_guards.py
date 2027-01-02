"""v4 tests for local-first clear-schedule buttons and profile overlay write guards."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import HomeAssistantError
from pylxpweb.devices.inverters._features import InverterFamily
from pylxpweb.schema import DeviceKind, resolve_profile

from custom_components.eg4_web_monitor.button import (
    EG4ClearScheduleButton,
    async_setup_entry as async_setup_button,
)
from custom_components.eg4_web_monitor.const import (
    INVERTER_FAMILY_EG4_OFFGRID,
    INVERTER_FAMILY_LXP,
    SCHEDULE_TIME_TYPES,
)
from custom_components.eg4_web_monitor.number import (
    BatteryChargeCurrentNumber,
    PVChargePowerNumber,
)
from tests.test_offgrid_write_routing import SERIAL, _mock_coordinator, _prep

SPECS = {spec.key: spec for spec in SCHEDULE_TIME_TYPES}


def _button_coordinator(
    *, has_local: bool, has_http: bool, family: str = INVERTER_FAMILY_EG4_OFFGRID
) -> MagicMock:
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.has_local_transport = MagicMock(return_value=has_local)
    coordinator.has_http_api = MagicMock(return_value=has_http)
    coordinator.write_register = AsyncMock(return_value=True)
    coordinator.params_are_local_raw = MagicMock(return_value=False)
    coordinator.async_refresh_device_parameters = AsyncMock(return_value=True)
    coordinator.async_refresh_register_targets = AsyncMock(return_value=True)
    coordinator.async_add_listener = MagicMock(return_value=lambda: None)
    coordinator.control_transaction_lock = MagicMock(
        side_effect=lambda _s, _c: asyncio.Lock()
    )
    coordinator.data = {
        "devices": {
            SERIAL: {
                "type": "inverter",
                "model": "12000XP",
                "features": {"inverter_family": family, "device_type_code": 54},
            }
        },
        "parameters": {SERIAL: {}},
    }
    client = MagicMock()
    ok = MagicMock(success=True)
    client.api.control.write_parameter = AsyncMock(return_value=ok)
    coordinator.require_client = MagicMock(return_value=client)
    return coordinator


class TestV4LocalFirstClearScheduleButton:
    @pytest.mark.asyncio
    async def test_pure_local_offgrid_creates_and_clears_via_registers(
        self, hass
    ) -> None:
        """Pure-local off-grid installs get clear-schedule buttons and write 0 to H68..H73."""
        coordinator = _button_coordinator(has_local=True, has_http=False)
        entry = MagicMock()
        entry.runtime_data = coordinator
        entry.async_on_unload = MagicMock()

        entities: list[object] = []
        await async_setup_button(hass, entry, lambda e, **kw: entities.extend(e))
        buttons = [e for e in entities if isinstance(e, EG4ClearScheduleButton)]
        assert {b._spec.key for b in buttons} == {"ac_charge", "ac_first"}

        ac_charge_btn = next(b for b in buttons if b._spec.key == "ac_charge")
        assert ac_charge_btn.available is True
        await ac_charge_btn.async_press()

        assert [c.args for c in coordinator.write_register.await_args_list] == [
            (reg, 0) for reg in range(68, 74)
        ]
        coordinator.require_client.assert_not_called()
        coordinator.async_refresh_register_targets.assert_awaited_once_with(
            SERIAL, list(range(68, 74))
        )

    @pytest.mark.asyncio
    async def test_hybrid_clear_schedule_falls_back_to_cloud_on_local_error(
        self,
    ) -> None:
        """Hybrid off-grid attempts local clear first and falls back to cloud on error."""
        coordinator = _button_coordinator(has_local=True, has_http=True)
        coordinator.write_register = AsyncMock(side_effect=OSError("modbus timeout"))
        btn = EG4ClearScheduleButton(coordinator, SERIAL, SPECS["ac_first"])

        await btn.async_press()

        coordinator.write_register.assert_awaited_once_with(152, 0, serial=SERIAL)
        cloud_write = coordinator.require_client().api.control.write_parameter
        assert cloud_write.await_count == 12
        coordinator.async_refresh_device_parameters.assert_awaited_once_with(SERIAL)


class TestV4FirmwareOverlayGuards:
    @pytest.mark.asyncio
    async def test_aaaa_overlay_blocks_disputed_h74_without_blocking_h101(self) -> None:
        """LXP 3.6K AAAA overlay blocks disputed H74 locally while allowing H101."""
        aaaa_profile = resolve_profile(
            kind=DeviceKind.INVERTER,
            family=InverterFamily.LXP,
            type_code=0,
            firmware_version="AAAA-221D",
        )
        coordinator = _mock_coordinator(
            has_local=True,
            has_http=False,
            local_only=True,
            model="LXP-3.6K",
            device_data={
                "firmware_version": "AAAA-221D",
                "features": {
                    "inverter_family": INVERTER_FAMILY_LXP,
                    "device_type_code": 44,
                },
            },
        )
        coordinator.get_device_profile = MagicMock(return_value=aaaa_profile)

        pv_power = PVChargePowerNumber(coordinator, SERIAL)
        _prep(pv_power)
        with pytest.raises(HomeAssistantError, match=r"overlay.*#767"):
            await pv_power.async_set_native_value(3)
        coordinator.write_named_parameter.assert_not_awaited()

        chg_current = BatteryChargeCurrentNumber(coordinator, SERIAL)
        _prep(chg_current)
        await chg_current.async_set_native_value(60)
        coordinator.write_named_parameter.assert_awaited_once_with(
            "HOLD_LEAD_ACID_CHARGE_RATE", 60, serial=SERIAL
        )
