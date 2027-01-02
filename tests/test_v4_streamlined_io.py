"""v4 tests for streamlined serial/bus reads, idempotent writes & selective updates."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.eg4_web_monitor.button import EG4ClearScheduleButton
from custom_components.eg4_web_monitor.const import (
    INVERTER_FAMILY_EG4_OFFGRID,
    SCHEDULE_TIME_TYPES,
)
from custom_components.eg4_web_monitor.coordinator_mixins import (
    ParameterManagementMixin,
)

SERIAL = "1234567890"
SPECS = {spec.key: spec for spec in SCHEDULE_TIME_TYPES}


class _DummyCoordinator(ParameterManagementMixin):
    """Minimal harness exercising async_refresh_register_targets directly."""

    def __init__(self, transport: MagicMock | None, *, link_down: bool = False) -> None:
        self._transport = transport
        self._link_down = link_down
        self.data: dict[str, object] = {
            "devices": {SERIAL: {"type": "inverter"}},
            "parameters": {SERIAL: {"EXISTING_KEY": 1}},
        }
        self.published: list[str] = []
        self.full_refresh_calls: list[str] = []

    def get_local_transport(self, serial: str | None = None):  # type: ignore[override]
        return self._transport

    def is_transport_link_down(self, serial: str) -> bool:
        return self._link_down

    def _publish_device_parameter_update(self, serial: str) -> None:
        self.published.append(serial)

    async def async_refresh_device_parameters(self, serial: str) -> bool:
        self.full_refresh_calls.append(serial)
        return True


class TestTargetedRegisterRefresh:
    @pytest.mark.asyncio
    async def test_reads_only_coalesced_target_span_and_publishes_selectively(
        self,
    ) -> None:
        transport = MagicMock()
        transport.read_named_parameters = AsyncMock(
            return_value={"68": 0, "69": 0, "HOLD_AC_CHARGE_START_HOUR": 0}
        )
        coord = _DummyCoordinator(transport)

        ok = await coord.async_refresh_register_targets(SERIAL, [68, 69])

        assert ok is True
        transport.read_named_parameters.assert_awaited_once_with(68, 2)
        assert coord.full_refresh_calls == []
        assert coord.published == [SERIAL]
        params = coord.data["parameters"][SERIAL]  # type: ignore[index]
        assert params["EXISTING_KEY"] == 1
        assert params["68"] == 0
        assert params["69"] == 0

    @pytest.mark.asyncio
    async def test_falls_back_to_full_refresh_on_local_error_or_cloud_only(
        self,
    ) -> None:
        transport = MagicMock()
        transport.read_named_parameters = AsyncMock(side_effect=OSError("timeout"))
        coord = _DummyCoordinator(transport)

        assert await coord.async_refresh_register_targets(SERIAL, [101]) is True
        assert coord.full_refresh_calls == [SERIAL]

        cloud_only = _DummyCoordinator(None)
        assert await cloud_only.async_refresh_register_targets(SERIAL, [101]) is True
        assert cloud_only.full_refresh_calls == [SERIAL]


class TestIdempotentLocalScheduleClear:
    @pytest.mark.asyncio
    async def test_skips_already_zero_windows_and_uses_targeted_readback(self) -> None:
        """Clearing Window 1 only (W2/W3 already 0) issues 2 FC06 writes instead of 6."""
        coordinator = MagicMock()
        coordinator.last_update_success = True
        coordinator.has_local_transport = MagicMock(return_value=True)
        coordinator.has_http_api = MagicMock(return_value=False)
        coordinator.params_are_local_raw = MagicMock(return_value=True)
        coordinator.write_register = AsyncMock(return_value=True)
        coordinator.async_refresh_register_targets = AsyncMock(return_value=True)
        coordinator.async_refresh_device_parameters = AsyncMock(return_value=True)
        coordinator.control_transaction_lock = MagicMock(
            side_effect=lambda _s, _c: asyncio.Lock()
        )
        coordinator.data = {
            "devices": {
                SERIAL: {
                    "type": "inverter",
                    "model": "12000XP",
                    "features": {
                        "inverter_family": INVERTER_FAMILY_EG4_OFFGRID,
                        "device_type_code": 54,
                    },
                }
            },
            "parameters": {
                SERIAL: {
                    "68": 0x0517,
                    "69": 0x3706,
                    "70": 0,
                    "71": 0,
                    "72": 0,
                    "73": 0,
                }
            },
        }

        btn = EG4ClearScheduleButton(coordinator, SERIAL, SPECS["ac_charge"])
        await btn.async_press()

        assert [c.args for c in coordinator.write_register.await_args_list] == [
            (68, 0),
            (69, 0),
        ]
        coordinator.async_refresh_register_targets.assert_awaited_once_with(
            SERIAL, [68, 69]
        )
        coordinator.async_refresh_device_parameters.assert_not_awaited()
