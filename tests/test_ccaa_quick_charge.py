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

from pylxpweb.transports.config import TransportConfig, TransportType
from custom_components.eg4_web_monitor.const import (
    DOMAIN,
    INVERTER_FAMILY_EG4_OFFGRID,
    CONNECTION_TYPE_LOCAL,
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
    firmware: Any = "ccaa-1515", family: str | None = INVERTER_FAMILY_EG4_OFFGRID
) -> dict[str, Any]:
    return {
        "type": "inverter",
        "model": "6000XP",
        "serial": SERIAL,
        "features": {"inverter_family": family, "device_type_code": 38},
        "firmware_version": firmware,
    }


NOT_CCAA = [
    pytest.param(_device("ccaa-1415"), id="other-build"),
    pytest.param(_device("ccaa-1515garbage"), id="suffix"),
    pytest.param(_device("ccaa"), id="prefix"),
    pytest.param({**_device(), "model": "12000XP"}, id="wrong-model"),
    pytest.param(
        {
            **_device(),
            "features": {**_device()["features"], "family_source": "model_fallback"},
        },
        id="inferred",
    ),
    pytest.param(
        {**_device(), "features": {**_device()["features"], "device_type_code": 2102}},
        id="wrong-code",
    ),
    pytest.param(
        {**_device(), "features": {"inverter_family": "EG4_OFFGRID"}}, id="absent-code"
    ),
    pytest.param(
        {
            **_device(family="EG4_HYBRID"),
            "features": {"inverter_family": "EG4_HYBRID", "device_type_code": 2092},
        },
        id="stale-hybrid",
    ),
    pytest.param(_device("ceaa-0709"), id="ceaa"),
    pytest.param(_device(""), id="no-firmware"),
    pytest.param(_device(None), id="none-firmware"),
    pytest.param(_device("Unknown"), id="unknown-firmware"),
    pytest.param(_device(family="UNKNOWN"), id="unknown-family"),
    pytest.param(_device(family=None), id="missing-family"),
    pytest.param({"firmware_version": "ccaa-1415"}, id="no-features"),
]


@pytest.mark.parametrize("firmware", ["ccaa-1515", "CCAA-1E1515"])
def test_gate_accepts_ccaa(firmware: str) -> None:
    """Local (H7-H10) and cloud firmware strings both match, in any case."""
    assert uses_h234_quick_charge(_device(firmware)) is True


@pytest.mark.parametrize(
    "device", [*NOT_CCAA, pytest.param(_device(family="EG4_HYBRID"), id="hybrid")]
)
def test_gate_fails_closed(device: dict[str, Any]) -> None:
    """Both the family and the firmware lineage must be positively known."""
    assert uses_h234_quick_charge(device) is False


@pytest.fixture
async def local(hass, mock_config_entry, monkeypatch):
    """Real coordinator, registry, endpoint gate and capability on a fake wire."""
    # HA runs on one loop, while pytest creates a fresh loop per case.
    monkeypatch.setattr(
        "custom_components.eg4_web_monitor.coordinator._CONTROL_TRANSACTION_LOCKS", {}
    )
    mock_config_entry.add_to_hass(hass)
    coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
    coordinator.connection_type = CONNECTION_TYPE_LOCAL
    coordinator.client = None
    coordinator.data = {"devices": {SERIAL: _device()}}
    coordinator.async_refresh = AsyncMock()
    wire = MagicMock(serial=SERIAL)
    wire.read_serial_number = AsyncMock(return_value=SERIAL)
    wire.read_device_type = AsyncMock(return_value=38)
    wire.read_firmware_version = AsyncMock(return_value="ccaa-1515")
    wire.write_parameters = AsyncMock(return_value=True)
    wire.write_named_parameters = AsyncMock()
    coordinator._raw_transport_factory = lambda config: wire
    capability = coordinator._create_bus_capability(
        TransportConfig(
            host="test.invalid",
            port=8000,
            serial=SERIAL,
            transport_type=TransportType.WIFI_DONGLE,
            dongle_serial="SYNTH00001",
        )
    )
    inverter = MagicMock(
        serial_number=SERIAL, transport=capability, transport_link_down=False
    )
    inverter.refresh = AsyncMock()
    inverter.enable_quick_charge = AsyncMock()
    inverter.disable_quick_charge = AsyncMock()
    coordinator._inverter_cache[SERIAL] = inverter
    switch = EG4QuickChargeSwitch(coordinator, SERIAL)
    _prep(switch)
    return coordinator, wire, inverter, switch


class TestSwitch:
    async def test_start_and_stop_write_h234(self, local):
        coordinator, wire, inverter, switch = local
        coordinator._quick_charge_minutes[SERIAL] = 5
        assert switch.available
        await switch.async_turn_on()
        await switch.async_turn_off()
        assert [c.args for c in wire.write_parameters.await_args_list] == [
            ({234: 5},),
            ({234: 0},),
        ]
        assert wire.read_serial_number.await_count == 2
        wire.write_named_parameters.assert_not_awaited()
        inverter.enable_quick_charge.assert_not_awaited()
        inverter.disable_quick_charge.assert_not_awaited()

    @pytest.mark.parametrize(
        ("method", "result"),
        [
            ("read_serial_number", "SYNTH00002"),
            ("read_device_type", 2102),
            ("read_firmware_version", "ceaa-1515"),
            ("read_firmware_version", "ccaa-1514"),
        ],
    )
    async def test_wrong_live_target(self, local, method, result):
        _, wire, inverter, switch = local
        getattr(wire, method).return_value = result
        with pytest.raises(HomeAssistantError):
            await switch.async_turn_on()
        wire.write_parameters.assert_not_awaited()
        inverter.enable_quick_charge.assert_not_awaited()

    @pytest.mark.parametrize("change", ["family", "transport", "serial", "link"])
    async def test_recheck_after_live_reads(self, local, change):
        coordinator, wire, inverter, switch = local

        async def change_target():
            if change == "family":
                coordinator.data["devices"][SERIAL]["features"]["inverter_family"] = (
                    "EG4_HYBRID"
                )
            elif change == "transport":
                inverter.transport = object()
            elif change == "serial":
                inverter.serial_number = "SYNTH00002"
            else:
                inverter.transport_link_down = True
            return "ccaa-1515"

        wire.read_firmware_version.side_effect = change_target
        with pytest.raises(HomeAssistantError):
            await switch.async_turn_off()
        wire.write_parameters.assert_not_awaited()
        inverter.disable_quick_charge.assert_not_awaited()

    @pytest.mark.parametrize("minutes", [True, 0, -1, 61, 1.5])
    async def test_bad_preference_never_starts_or_stops(self, local, minutes):
        coordinator, wire, _, switch = local
        coordinator._quick_charge_minutes[SERIAL] = minutes
        with pytest.raises(HomeAssistantError):
            await switch.async_turn_on()
        wire.write_parameters.assert_not_awaited()

    @pytest.mark.parametrize("failure", [False, TimeoutError()])
    async def test_no_replay(self, local, failure):
        _, wire, inverter, switch = local
        wire.write_parameters.side_effect = [failure]
        with pytest.raises(HomeAssistantError):
            await switch.async_turn_on()
        wire.write_parameters.assert_awaited_once_with({234: 60})
        inverter.enable_quick_charge.assert_not_awaited()
        assert switch._pending_state is None

    @pytest.mark.parametrize("link_down", [False, True])
    async def test_hybrid_cloud_direct(self, link_down):
        coordinator = _mock_coordinator(has_local=True, device_data=_device())
        coordinator.is_transport_link_down.return_value = link_down
        switch = EG4QuickChargeSwitch(coordinator, SERIAL)
        _prep(switch)
        await switch.async_turn_on()
        await switch.async_turn_off()
        coordinator.client.api.control.start_quick_charge.assert_awaited_once_with(
            SERIAL, minute=60
        )
        coordinator.client.api.control.stop_quick_charge.assert_awaited_once_with(
            SERIAL
        )
        coordinator.write_quick_charge_dongle.assert_not_called()
        coordinator.get_inverter_object(SERIAL).enable_quick_charge.assert_not_awaited()

    @pytest.mark.parametrize("device", NOT_CCAA)
    async def test_other_units_stay_on_cloud(self, device: dict[str, Any]) -> None:
        coordinator = _mock_coordinator(has_local=True, device_data=device)
        switch = EG4QuickChargeSwitch(coordinator, SERIAL)
        _prep(switch)

        features = device.get("features", {})
        if features.get("family_source") or (
            "device_type_code" in features
            and features.get("inverter_family") in (None, "UNKNOWN")
        ):
            with pytest.raises(HomeAssistantError, match="no longer supported"):
                await switch.async_turn_on()
            coordinator.client.api.control.start_quick_charge.assert_not_awaited()
        else:
            await switch.async_turn_on()
            coordinator.client.api.control.start_quick_charge.assert_awaited_once()
        coordinator.write_quick_charge_dongle.assert_not_called()
        coordinator.write_named_parameter.assert_not_awaited()
        coordinator.get_inverter_object(SERIAL).enable_quick_charge.assert_not_awaited()

    @pytest.mark.parametrize("device", NOT_CCAA)
    def test_other_units_unavailable_without_cloud(
        self, device: dict[str, Any]
    ) -> None:
        coordinator = _mock_coordinator(
            has_http=False, has_local=True, local_only=True, device_data=device
        )
        assert EG4QuickChargeSwitch(coordinator, SERIAL).available is False


class TestDuration:
    @pytest.mark.parametrize("remaining", [0, 1, 30, None])
    async def test_edit_is_always_a_preference(self, local, remaining):
        coordinator, wire, _, _ = local
        coordinator.data["devices"][SERIAL]["quick_charge_status"] = {
            "hasUnclosedQuickChargeTask": True,
            "quickChargeMinute": remaining,
        }
        entity = QuickChargeDurationNumber(coordinator, SERIAL)
        _prep(entity)
        await entity.async_set_native_value(10)
        assert entity.native_value == 10
        wire.write_parameters.assert_not_awaited()
        wire.write_named_parameters.assert_not_awaited()

    async def test_stale_hybrid_after_read(self):
        coordinator = _mock_coordinator(
            has_local=True,
            model="FlexBOSS21",
            device_data={"features": {"inverter_family": "EG4_HYBRID"}},
        )

        async def changed(serial):
            coordinator.data["devices"][serial] = _device()
            return True

        coordinator.is_quick_charge_active_live.side_effect = changed
        entity = QuickChargeDurationNumber(coordinator, SERIAL)
        _prep(entity)
        with pytest.raises(HomeAssistantError):
            await entity.async_set_native_value(10)
        coordinator.write_named_parameter.assert_not_awaited()

    @pytest.mark.parametrize("action", ["start", "edit"])
    async def test_queued_action_cannot_change_family(self, local, action):
        coordinator, wire, inverter, switch = local
        entity = QuickChargeDurationNumber(coordinator, SERIAL)
        _prep(entity)
        async with coordinator.control_transaction_lock(SERIAL, "quick_charge"):
            pending = asyncio.create_task(
                switch.async_turn_on()
                if action == "start"
                else entity.async_set_native_value(10)
            )
            await asyncio.sleep(0)
            coordinator.data["devices"][SERIAL] = {
                "type": "inverter",
                "serial": SERIAL,
                "model": "FlexBOSS21",
                "features": {"inverter_family": "EG4_HYBRID"},
            }
        with pytest.raises(HomeAssistantError, match="changed"):
            await pending
        wire.write_parameters.assert_not_awaited()
        wire.write_named_parameters.assert_not_awaited()
        inverter.enable_quick_charge.assert_not_awaited()

    async def test_local_limit(self, local):
        coordinator, wire, _, _ = local
        entity = QuickChargeDurationNumber(coordinator, SERIAL)
        _prep(entity)
        assert entity.native_max_value == 60
        with pytest.raises(HomeAssistantError):
            await entity.async_set_native_value(61)
        wire.write_parameters.assert_not_awaited()

    async def test_queued_start_reads_new_preference(self, local):
        coordinator, wire, _, switch = local
        entity = QuickChargeDurationNumber(coordinator, SERIAL)
        _prep(entity)
        async with coordinator.control_transaction_lock(SERIAL, "quick_charge"):
            edit = asyncio.create_task(entity.async_set_native_value(5))
            start = asyncio.create_task(switch.async_turn_on())
            await asyncio.sleep(0)
            assert not edit.done() and not start.done()
        await asyncio.gather(edit, start)
        wire.write_parameters.assert_awaited_once_with({234: 5})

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

    @pytest.mark.parametrize("minutes", [59, 0])
    async def test_h234_gives_state_and_countdown(
        self, hass, mock_config_entry, minutes: int
    ) -> None:
        coordinator, inverter = self._setup(
            hass, mock_config_entry, minutes=minutes, cloud=False, device=_device()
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

    async def test_hybrid_uses_cloud_status(self, hass, mock_config_entry) -> None:
        coordinator, inverter = self._setup(
            hass, mock_config_entry, minutes=OSError(), cloud=True, device=_device()
        )
        target = _device()

        await coordinator._fetch_quick_charge_status(inverter, target)

        assert target["quick_charge_status"]["hasUnclosedQuickChargeTask"] is True
        assert target["quick_charge_status"]["quickChargeMinute"] is None
        inverter.transport.read_parameters.assert_not_awaited()

    @pytest.mark.parametrize("invalid", [OSError(), -1, 65535, True, 1.5, "5", None])
    async def test_local_read_failure_keeps_previous_status(
        self, hass, mock_config_entry, invalid
    ) -> None:
        previous = {"hasUnclosedQuickChargeTask": True, "fetched_at": 1.0}
        coordinator, inverter = self._setup(
            hass,
            mock_config_entry,
            minutes=invalid,
            cloud=False,
            device={**_device(), "quick_charge_status": previous},
        )
        target = _device()

        await coordinator._fetch_quick_charge_status(inverter, target)

        assert target["quick_charge_status"] is previous
        inverter.get_quick_charge_detail.assert_not_awaited()

    async def test_unreadable_local_active_is_unknown(
        self, hass, mock_config_entry
    ) -> None:

        coordinator, _ = self._setup(
            hass, mock_config_entry, minutes=OSError(), cloud=False, device=_device()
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
