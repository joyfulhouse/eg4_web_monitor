"""Local Quick Charge on the CCAA firmware lineage (6000XP) through H234 only.

On a CCAA 6000XP the cloud start changes H234 (0 -> 60) and leaves H233 alone.
A local H234=60 write starts the countdown and H234=0 stops it. CEAA firmware
and unresolved families have no such evidence and stay on the cloud route.
"""

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.exceptions import HomeAssistantError

from custom_components.eg4_web_monitor import number
from custom_components.eg4_web_monitor.const import (
    DOMAIN,
    INVERTER_FAMILY_EG4_OFFGRID,
    PARAM_SNA_QUICK_CHARGE_MINUTE,
)
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.number import QuickChargeDurationNumber
from custom_components.eg4_web_monitor.switch import EG4QuickChargeSwitch
from custom_components.eg4_web_monitor.utils import uses_h234_quick_charge
from tests.test_offgrid_write_routing import SERIAL, _mock_coordinator, _prep


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """Minimal cloud entry; tests attach transports and clients themselves."""
    return MockConfigEntry(
        domain=DOMAIN,
        data={"username": "user", "password": "pass", "plant_id": "12345"},
    )


def _device(
    firmware: Any = "ccaa-1415", family: str | None = INVERTER_FAMILY_EG4_OFFGRID
) -> dict[str, Any]:
    return {"features": {"inverter_family": family}, "firmware_version": firmware}


NOT_CCAA = [
    pytest.param(_device("ceaa-0709"), id="ceaa"),
    pytest.param(_device(""), id="no-firmware"),
    pytest.param(_device(None), id="none-firmware"),
    pytest.param(_device("Unknown"), id="unknown-firmware"),
    pytest.param(_device(family="UNKNOWN"), id="unknown-family"),
    pytest.param(_device(family=None), id="missing-family"),
    pytest.param({"firmware_version": "ccaa-1415"}, id="no-features"),
]


@pytest.mark.parametrize("firmware", ["ccaa-1415", "CCAA-1E1515"])
def test_gate_accepts_ccaa(firmware: str) -> None:
    """Local (H7-H10) and cloud firmware strings both match, in any case."""
    assert uses_h234_quick_charge(_device(firmware)) is True


@pytest.mark.parametrize(
    "device", [*NOT_CCAA, pytest.param(_device(family="EG4_HYBRID"), id="hybrid")]
)
def test_gate_fails_closed(device: dict[str, Any]) -> None:
    """Both the family and the firmware lineage must be positively known."""
    assert uses_h234_quick_charge(device) is False


class TestSwitch:
    """Start and stop write H234 and never reach pylxpweb's H233 methods."""

    @pytest.mark.parametrize("has_http", [False, True], ids=["local", "hybrid"])
    async def test_start_and_stop_write_h234(self, has_http: bool) -> None:
        coordinator = _mock_coordinator(
            has_http=has_http,
            has_local=True,
            local_only=not has_http,
            model="6000XP",
            device_data=_device(),
        )
        coordinator._quick_charge_minutes[SERIAL] = 45
        switch = EG4QuickChargeSwitch(coordinator, SERIAL)
        _prep(switch)
        assert switch.available is True

        await switch.async_turn_on()
        await switch.async_turn_off()

        assert [c.args for c in coordinator.write_named_parameter.await_args_list] == [
            (PARAM_SNA_QUICK_CHARGE_MINUTE, 45),
            (PARAM_SNA_QUICK_CHARGE_MINUTE, 0),
        ]
        inverter = coordinator.get_inverter_object(SERIAL)
        inverter.enable_quick_charge.assert_not_called()
        inverter.disable_quick_charge.assert_not_called()
        if has_http:
            coordinator.client.api.control.start_quick_charge.assert_not_awaited()
            coordinator.client.api.control.stop_quick_charge.assert_not_awaited()

    @pytest.mark.parametrize("link_down", [False, True])
    async def test_hybrid_falls_back_to_cloud(self, link_down: bool) -> None:
        coordinator = _mock_coordinator(has_local=True, device_data=_device())
        coordinator.is_transport_link_down.return_value = link_down
        coordinator.write_named_parameter.side_effect = HomeAssistantError("timeout")
        switch = EG4QuickChargeSwitch(coordinator, SERIAL)
        _prep(switch)

        await switch.async_turn_on()
        await switch.async_turn_off()

        control = coordinator.client.api.control
        control.start_quick_charge.assert_awaited_once_with(SERIAL, minute=60)
        control.stop_quick_charge.assert_awaited_once_with(SERIAL)
        assert coordinator.write_named_parameter.await_count == (0 if link_down else 2)

    async def test_rejected_cloud_fallback_raises(self) -> None:
        coordinator = _mock_coordinator(has_local=True, device_data=_device())
        coordinator.write_named_parameter.side_effect = HomeAssistantError("timeout")
        coordinator.client.api.control.start_quick_charge.return_value = MagicMock(
            success=False
        )
        switch = EG4QuickChargeSwitch(coordinator, SERIAL)
        _prep(switch)

        with pytest.raises(HomeAssistantError):
            await switch.async_turn_on()
        assert switch._pending_state is None

    async def test_local_failure_without_cloud_raises(self) -> None:
        coordinator = _mock_coordinator(
            has_http=False, has_local=True, local_only=True, device_data=_device()
        )
        coordinator.write_named_parameter.side_effect = HomeAssistantError("timeout")
        switch = EG4QuickChargeSwitch(coordinator, SERIAL)
        _prep(switch)

        with pytest.raises(HomeAssistantError, match="timeout"):
            await switch.async_turn_on()

    @pytest.mark.parametrize("device", NOT_CCAA)
    async def test_other_units_stay_on_cloud(self, device: dict[str, Any]) -> None:
        coordinator = _mock_coordinator(has_local=True, device_data=device)
        switch = EG4QuickChargeSwitch(coordinator, SERIAL)
        _prep(switch)

        await switch.async_turn_on()

        coordinator.write_named_parameter.assert_not_awaited()
        coordinator.client.api.control.start_quick_charge.assert_awaited_once()

    @pytest.mark.parametrize("device", NOT_CCAA)
    def test_other_units_unavailable_without_cloud(
        self, device: dict[str, Any]
    ) -> None:
        coordinator = _mock_coordinator(
            has_http=False, has_local=True, local_only=True, device_data=device
        )
        assert EG4QuickChargeSwitch(coordinator, SERIAL).available is False


class TestDuration:
    """The duration number writes H234 only while a charge is running."""

    async def test_active_charge_is_adjusted_locally(self) -> None:
        coordinator = _mock_coordinator(has_local=True, device_data=_device())
        coordinator.read_h234_quick_charge_minutes = AsyncMock(return_value=2)
        entity = QuickChargeDurationNumber(coordinator, SERIAL)
        _prep(entity)

        await entity.async_set_native_value(45)

        coordinator.write_named_parameter.assert_awaited_once_with(
            PARAM_SNA_QUICK_CHARGE_MINUTE, 45, serial=SERIAL
        )

    async def test_idle_set_does_not_start_a_charge(self) -> None:
        """An idle H234 write starts a charge on CCAA, so only store the value."""
        coordinator = _mock_coordinator(has_local=True, device_data=_device())
        coordinator.read_h234_quick_charge_minutes = AsyncMock(return_value=0)
        entity = QuickChargeDurationNumber(coordinator, SERIAL)
        _prep(entity)

        await entity.async_set_native_value(45)

        coordinator.write_named_parameter.assert_not_awaited()
        assert coordinator._quick_charge_minutes[SERIAL] == 45

    @pytest.mark.parametrize("left", [1, None], ids=["ending", "unreadable"])
    async def test_no_write_when_ending_or_unknown(self, left: int | None) -> None:
        coordinator = _mock_coordinator(has_local=True, device_data=_device())
        coordinator.read_h234_quick_charge_minutes = AsyncMock(return_value=left)
        entity = QuickChargeDurationNumber(coordinator, SERIAL)
        _prep(entity)

        with pytest.raises(HomeAssistantError):
            await entity.async_set_native_value(45)

        coordinator.write_named_parameter.assert_not_awaited()

    async def test_slow_read_abandons_the_write(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A read that outlives the deadline must not be followed by a write."""
        monkeypatch.setattr(number, "QUICK_CHARGE_ADJUST_TIMEOUT", 0.01)
        coordinator = _mock_coordinator(has_local=True, device_data=_device())

        async def never(serial: str) -> int:
            await asyncio.Event().wait()
            return 30

        coordinator.read_h234_quick_charge_minutes = never
        entity = QuickChargeDurationNumber(coordinator, SERIAL)
        _prep(entity)

        with pytest.raises(HomeAssistantError, match="Timed out"):
            await entity.async_set_native_value(45)

        coordinator.write_named_parameter.assert_not_awaited()

    @pytest.mark.parametrize("fallback", [False, True], ids=["local", "cloud"])
    async def test_stop_during_live_check_stays_stopped(self, fallback: bool) -> None:
        """A stop issued mid-check runs after the adjustment, so it wins."""
        coordinator = _mock_coordinator(has_local=True, device_data=_device())
        read_started, release_read = asyncio.Event(), asyncio.Event()
        writes: list[int] = []

        async def delayed_read(serial: str) -> int:
            read_started.set()
            await release_read.wait()
            return 30

        async def local_write(parameter: str, value: int, serial: str) -> None:
            if fallback and value == 0:
                raise HomeAssistantError("timeout")
            writes.append(value)

        async def cloud_stop(serial: str) -> MagicMock:
            writes.append(0)
            return MagicMock(success=True)

        coordinator.read_h234_quick_charge_minutes = delayed_read
        coordinator.write_named_parameter.side_effect = local_write
        coordinator.client.api.control.stop_quick_charge.side_effect = cloud_stop
        entity = QuickChargeDurationNumber(coordinator, SERIAL)
        switch = EG4QuickChargeSwitch(coordinator, SERIAL)
        _prep(entity)
        _prep(switch)

        adjust = asyncio.create_task(entity.async_set_native_value(45))
        await read_started.wait()
        stop = asyncio.create_task(switch.async_turn_off())
        for _ in range(10):
            await asyncio.sleep(0)
        assert writes == []  # the stop is waiting on the adjustment

        release_read.set()
        await asyncio.gather(adjust, stop)

        assert writes == [45, 0]

    @pytest.mark.parametrize("device", NOT_CCAA)
    async def test_other_units_store_preference(self, device: dict[str, Any]) -> None:
        coordinator = _mock_coordinator(has_local=True, device_data=device)
        coordinator.is_quick_charge_active_live.return_value = True
        entity = QuickChargeDurationNumber(coordinator, SERIAL)
        _prep(entity)

        await entity.async_set_native_value(45)

        coordinator.write_named_parameter.assert_not_awaited()
        assert coordinator._quick_charge_minutes[SERIAL] == 45


class TestStatus:
    """State comes from H234 alone; H233 is never read on CCAA."""

    @staticmethod
    def _setup(
        hass, entry, *, minutes: int | Exception, cloud: bool, device: dict[str, Any]
    ) -> tuple[EG4DataUpdateCoordinator, MagicMock]:
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._endpoint_bus_registry.validate_capability = MagicMock(
            side_effect=lambda candidate, **kwargs: candidate
        )
        coordinator.client = None
        if cloud:
            coordinator.client = MagicMock()
            coordinator.client.api.control.get_quick_charge_status = AsyncMock(
                return_value=MagicMock(
                    hasUnclosedQuickChargeTask=True,
                    remainTimeBeforeQuickChargeStop=3540,
                )
            )
        inverter = MagicMock(serial_number=SERIAL, transport_link_down=False)
        inverter.transport.read_parameters = AsyncMock(
            side_effect=minutes if isinstance(minutes, Exception) else None,
            return_value={234: minutes},
        )
        inverter.get_quick_charge_detail = AsyncMock()
        coordinator.get_inverter_object = MagicMock(return_value=inverter)
        coordinator.data = {"devices": {SERIAL: device}}
        return coordinator, inverter

    @pytest.mark.parametrize("cloud", [False, True], ids=["local", "hybrid"])
    @pytest.mark.parametrize("minutes", [59, 0])
    async def test_h234_gives_state_and_countdown(
        self, hass, mock_config_entry, minutes: int, cloud: bool
    ) -> None:
        coordinator, inverter = self._setup(
            hass, mock_config_entry, minutes=minutes, cloud=cloud, device=_device()
        )
        target = _device()

        await coordinator._fetch_quick_charge_status(inverter, target)

        status = target["quick_charge_status"]
        assert status["hasUnclosedQuickChargeTask"] is (minutes > 0)
        assert status["remainTimeBeforeQuickChargeStop"] == minutes * 60
        assert status["quickChargeMinute"] == minutes
        assert await coordinator.is_quick_charge_active_live(SERIAL) is (minutes > 0)
        assert {c.args for c in inverter.transport.read_parameters.await_args_list} == {
            (234, 1)
        }
        inverter.get_quick_charge_detail.assert_not_awaited()
        if cloud:
            status_read = coordinator.client.api.control.get_quick_charge_status
            status_read.assert_not_awaited()

    async def test_hybrid_read_failure_uses_cloud_status(
        self, hass, mock_config_entry
    ) -> None:
        coordinator, inverter = self._setup(
            hass, mock_config_entry, minutes=OSError(), cloud=True, device=_device()
        )
        target = _device()

        await coordinator._fetch_quick_charge_status(inverter, target)

        assert target["quick_charge_status"]["hasUnclosedQuickChargeTask"] is True
        assert target["quick_charge_status"]["quickChargeMinute"] is None
        inverter.transport.read_parameters.assert_awaited_once()

    async def test_local_read_failure_keeps_previous_status(
        self, hass, mock_config_entry
    ) -> None:
        previous = {"hasUnclosedQuickChargeTask": True, "fetched_at": 1.0}
        coordinator, inverter = self._setup(
            hass,
            mock_config_entry,
            minutes=OSError(),
            cloud=False,
            device={**_device(), "quick_charge_status": previous},
        )
        target = _device()

        await coordinator._fetch_quick_charge_status(inverter, target)

        assert target["quick_charge_status"] is previous
        inverter.get_quick_charge_detail.assert_not_awaited()

    async def test_live_check_never_trusts_cloud_for_an_h234_write(
        self, hass, mock_config_entry
    ) -> None:
        """A stale cloud "active" would turn a duration change into a start."""
        coordinator, _ = self._setup(
            hass, mock_config_entry, minutes=OSError(), cloud=True, device=_device()
        )

        assert await coordinator.is_quick_charge_active_live(SERIAL) is None

    async def test_ceaa_hybrid_status_stays_on_cloud(
        self, hass, mock_config_entry
    ) -> None:
        device = _device("ceaa-0709")
        coordinator, inverter = self._setup(
            hass, mock_config_entry, minutes=0, cloud=True, device=device
        )
        target = _device("ceaa-0709")

        await coordinator._fetch_quick_charge_status(inverter, target)

        status_read = coordinator.client.api.control.get_quick_charge_status
        status_read.assert_awaited_once_with(SERIAL)
        assert target["quick_charge_status"]["hasUnclosedQuickChargeTask"] is True
