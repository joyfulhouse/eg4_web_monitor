"""Consumer checks for #740 and the three #760 readings in comment 7725545883."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from pylxpweb.devices import HybridInverter
from pylxpweb.transports.data import InverterRuntimeData
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor._config_flow.discovery import (
    _get_model_from_device_type,
    detect_grid_type,
)
from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.coordinator_local import _refresh_6000xp_model
from custom_components.eg4_web_monitor.coordinator_mappings import (
    _build_runtime_sensor_mapping,
    _features_from_family,
    alias_common_voltage_sensors,
)
from custom_components.eg4_web_monitor.coordinator_mixins import DeviceProcessingMixin
from custom_components.eg4_web_monitor.number import ACChargePowerNumber
from custom_components.eg4_web_monitor.utils import (
    is_positively_non_offgrid_family,
    is_supported_control_model,
)
from tests.test_control_discovery import SERIAL, _coordinator_for, _setup_for


@pytest.mark.parametrize("word127", [6760, 6782, 6803])
def test_single_phase_eps_mapping(word127):
    assert _get_model_from_device_type(16390) == ("SNA PRO-EU", "UNKNOWN")
    assert detect_grid_type(SimpleNamespace(device_type_code=16390)) == "single_phase"
    features = _features_from_family("EG4_HYBRID", 16390, "split_phase", "18kPV")
    assert features["device_type_code"] == 16390
    assert features["grid_type"] == "single_phase"
    assert not features["supports_split_phase"]
    assert features["inverter_family"] == "UNKNOWN"
    runtime = InverterRuntimeData.from_modbus_registers(
        {20: 2301, 21: 10048, 22: 4172, 127: word127, 128: 0}
    )
    sensors = _build_runtime_sensor_mapping(runtime, supports_three_phase=False)
    alias_common_voltage_sensors(sensors, features)
    assert sensors["eps_voltage"] == 230.1
    for suffix in ("s", "t", "l1", "l2"):
        assert sensors.get("eps_voltage_" + suffix) is None


@pytest.mark.parametrize("platform", ["number", "switch", "select", "time"])
@pytest.mark.parametrize(
    "model,code", [("18kPV", 16390), ("FlexBOSS21", 16391), ("6000XP", 999)]
)
async def test_model_guess_cannot_create_controls(hass, platform, model, code):
    inverter = HybridInverter(SimpleNamespace(), SERIAL, model)
    inverter.parameters = {"HOLD_DEVICE_TYPE_CODE": code}
    await inverter.detect_features()
    features = DeviceProcessingMixin._extract_inverter_features(inverter)
    assert features["device_type_code"] == code
    if code == 16390:
        assert features["grid_type"] == "single_phase"
    else:
        assert features["family_source"] == "model_fallback"
    coordinator = _coordinator_for(platform)
    device = {"type": "inverter", "model": model, "features": features}
    coordinator.data["devices"][SERIAL] = device
    assert not is_supported_control_model(device)
    assert not is_positively_non_offgrid_family(device)
    entry = MagicMock(runtime_data=coordinator)
    setup, _ = _setup_for(platform)
    entities = []
    await setup(hass, entry, lambda batch, **kwargs: entities.extend(batch))
    assert not entities


@pytest.mark.parametrize("code", [None, 16390, 38, 9999, "2092", True])
async def test_stale_hybrid_identity_cannot_write(code):
    coordinator = _coordinator_for("number")
    device = coordinator.data["devices"][SERIAL]
    device["features"] = {"inverter_family": "EG4_HYBRID", "device_type_code": code}
    entity = ACChargePowerNumber(coordinator, SERIAL)
    with pytest.raises(HomeAssistantError, match="no longer supported"):
        await entity.async_set_native_value(1)
    coordinator.write_named_parameter.assert_not_called()
    coordinator.get_inverter_object.assert_not_called()


async def test_registry_metadata_only(hass):
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    registry = dr.async_get(hass)
    device = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, SERIAL)},
        model="EG4-12KXP",
        name="Original",
    )
    registry.async_update_device(device.id, name_by_user="My inverter")
    _refresh_6000xp_model(registry, "other-entry", SERIAL)
    assert registry.async_get(device.id).model == "EG4-12KXP"
    _refresh_6000xp_model(registry, entry.entry_id, SERIAL)
    updated = registry.async_get(device.id)
    assert updated.model == "EG4-6KXP"
    assert updated.name_by_user == "My inverter"
    assert updated.name == "Original"
