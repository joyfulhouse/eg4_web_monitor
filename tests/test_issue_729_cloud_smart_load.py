"""Read-only GridBOSS Smart Load enable flags for HTTP entries (#729)."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.helpers import device_registry as dr
from pylxpweb.devices import MIDDevice
from pylxpweb.models import ParameterReadResponse
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor.binary_sensor import async_setup_entry
from custom_components.eg4_web_monitor.const import (
    CONF_CONNECTION_TYPE,
    CONNECTION_TYPE_HTTP,
    CONNECTION_TYPE_HYBRID,
    CONNECTION_TYPE_LOCAL,
    DOMAIN,
)

from .test_issue_479_cloud_lost_blanking import _make_coordinator, _mid_cloud_payload

SERIAL = "9876543210"


def _response(**fields):
    return ParameterReadResponse.model_validate(
        {
            "success": True,
            "inverterSn": SERIAL,
            "deviceType": 50,
            "startRegister": 229,
            "pointNumber": 1,
            "valueFrame": "",
            **fields,
        }
    )


@pytest.fixture
async def cloud(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_CONNECTION_TYPE: CONNECTION_TYPE_HTTP,
            "username": "test",
            "password": "test",
            "plant_id": "12345",
        },
    )
    entry.add_to_hass(hass)
    coordinator = _make_coordinator(hass, entry)
    entry.runtime_data = coordinator
    client = coordinator.client = MagicMock()
    read = client.api.control.read_parameters = AsyncMock(
        return_value=_response(
            FUNC_SMART_LOAD_EN_1=True,
            FUNC_SMART_LOAD_EN_2=True,
            FUNC_SMART_LOAD_EN_3=False,
            FUNC_SMART_LOAD_EN_4=False,
        )
    )
    client.api.devices.get_midbox_runtime = AsyncMock(
        return_value=_mid_cloud_payload(lost=False)
    )
    mid = MIDDevice(client, SERIAL)
    await mid.refresh()
    coordinator.station = SimpleNamespace(
        id="12345",
        name="Station",
        all_inverters=[],
        all_mid_devices=[mid],
        standalone_mid_devices=[mid],
        parallel_groups=[],
    )
    coordinator._parameter_refresh_interval = timedelta(minutes=5)
    with (
        patch.object(
            coordinator, "_poll_firmware_update_info", AsyncMock(return_value=None)
        ),
        patch.object(coordinator, "_fetch_last_event", AsyncMock()),
    ):
        yield coordinator, entry, mid, read


async def test_one_cloud_read_and_four_read_only_port_entities(hass, cloud):
    """Boolean sample: pylxpweb 79be983 docs/inverters/GridBoss_44xxxxxx64.json, H229."""
    coordinator, entry, mid, read = cloud
    coordinator.data = await coordinator._process_station_data()
    entities = []
    await async_setup_entry(hass, entry, entities.extend)
    read.assert_awaited_once_with(SERIAL, 229, 1)
    assert [sensor.is_on for sensor in entities] == [True, True, False, False]
    assert SERIAL not in coordinator.data["parameters"]
    for port, sensor in enumerate(entities, 1):
        assert sensor.available
        assert not sensor.entity_registry_enabled_default
        assert sensor.unique_id == f"{SERIAL}_smart_port{port}_cloud_smart_load_enable"
        assert sensor.device_info["identifiers"] == {
            (DOMAIN, f"{SERIAL}_smart_port_{port}")
        }
    assert len(coordinator.client.api.control.mock_calls) == 1
    mid._runtime = _mid_cloud_payload(lost=True)
    coordinator.data = await coordinator._process_station_data()
    assert all(not sensor.available for sensor in entities)
    assert read.await_count == 1


async def test_missing_or_malformed_flags_never_become_off(hass, cloud):
    coordinator, entry, _, read = cloud
    read.return_value = _response(
        FUNC_SMART_LOAD_EN_2=False,
        FUNC_SMART_LOAD_EN_3="false",
        FUNC_SMART_LOAD_EN_4=0,
        FUNC_SMART_LOAD_GRID_ON_1=True,
    )
    coordinator.data = await coordinator._process_station_data()
    entities = []
    await async_setup_entry(hass, entry, entities.extend)
    assert [entity.is_on for entity in entities] == [None, False, None, None]
    assert [entity.available for entity in entities] == [False, True, False, False]


@pytest.mark.parametrize(
    "invalid",
    [
        {"success": False},
        {"inverterSn": "1234567890"},
        {"startRegister": 228},
        {"pointNumber": 2},
    ],
)
async def test_unsolicited_or_failed_response_rejected(cloud, invalid):
    coordinator, _, _, read = cloud
    read.return_value = _response(FUNC_SMART_LOAD_EN_1=False, **invalid)
    assert await coordinator._cloud_smart_load_enables(SERIAL) == {}


async def test_throttle_failure_and_recovery(cloud):
    coordinator, _, _, read = cloud
    with patch("custom_components.eg4_web_monitor.coordinator_mixins.time") as clock:
        clock.monotonic.return_value = 1
        assert (await coordinator._cloud_smart_load_enables(SERIAL))[1] is True
        clock.monotonic.return_value = 300
        assert (await coordinator._cloud_smart_load_enables(SERIAL))[1] is True
        assert read.await_count == 1
        read.side_effect = TimeoutError
        clock.monotonic.return_value = 301
        assert await coordinator._cloud_smart_load_enables(SERIAL) == {}
        assert await coordinator._cloud_smart_load_enables(SERIAL) == {}
        assert read.await_count == 2
        read.side_effect = None
        read.return_value = _response(FUNC_SMART_LOAD_EN_1=False)
        clock.monotonic.return_value = 420
        assert await coordinator._cloud_smart_load_enables(SERIAL) == {}
        assert read.await_count == 2
        clock.monotonic.return_value = 421
        assert await coordinator._cloud_smart_load_enables(SERIAL) == {1: False}


@pytest.mark.parametrize("mode", [CONNECTION_TYPE_HYBRID, CONNECTION_TYPE_LOCAL])
async def test_no_new_entities_or_calls_outside_cloud_only(hass, cloud, mode):
    coordinator, entry, mid, read = cloud
    coordinator.connection_type = mode
    coordinator.data = {
        "devices": {SERIAL: await coordinator._process_mid_device_object(mid)}
    }
    entities = []
    await async_setup_entry(hass, entry, entities.extend)
    assert not entities
    read.assert_not_called()


async def test_late_gridboss_registration_is_idempotent(hass, cloud):
    coordinator, entry, _, _ = cloud
    coordinator.data = {"devices": {}}
    entities = []
    await async_setup_entry(hass, entry, entities.extend)
    assert not entities
    coordinator.data = await coordinator._process_station_data()
    coordinator.async_update_listeners()
    assert not entities
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, SERIAL)}, name="GridBOSS"
    )
    coordinator.async_update_listeners()
    coordinator.async_update_listeners()
    assert len(entities) == 4
