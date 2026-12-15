"""Consumer checks for #740 and the three #760 readings in comment 7725545883."""

from datetime import time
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
    _apply_grid_type_override,
    _build_runtime_sensor_mapping,
    _features_from_family,
    alias_common_voltage_sensors,
)
from custom_components.eg4_web_monitor.coordinator_mixins import DeviceProcessingMixin
from custom_components.eg4_web_monitor.number import (
    ACChargePowerNumber,
    QuickChargeDurationNumber,
)
from custom_components.eg4_web_monitor.switch import (
    EG4SmartLoadSwitch,
    EG4ACCoupleSwitch,
)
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
    _apply_grid_type_override(features, "three_phase")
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


@pytest.mark.parametrize("code", [None, 9999])
def test_static_fallback_never_reports_a_synthetic_code(code):
    features = _features_from_family("UNKNOWN", code, model="6000XP")
    assert features["family_source"] == "model_fallback"
    assert features["device_type_code"] == code
    assert not is_supported_control_model({"features": features})


@pytest.mark.parametrize("platform", ["switch", "number", "select", "time"])
@pytest.mark.parametrize("replacement", [None, {}, {"inverter_family": "UNKNOWN"}])
async def test_service_action_rechecks_before_discovery(hass, platform, replacement):
    """An action already queued when metadata disappears must not reach either route."""
    coordinator = _coordinator_for(platform)
    device = coordinator.data["devices"][SERIAL]
    device["features"] = {"inverter_family": "EG4_HYBRID", "device_type_code": 2092}
    setup, entity_class = _setup_for(platform)
    entities = []
    await setup(
        hass,
        MagicMock(runtime_data=coordinator),
        lambda batch, **kw: entities.extend(batch),
    )
    entity = next(item for item in entities if isinstance(item, entity_class))
    coordinator.get_inverter_object.reset_mock()
    entity.async_write_ha_state = MagicMock()
    if replacement is None:
        coordinator.data["devices"].pop(SERIAL)
    else:
        device["features"] = replacement
    with pytest.raises(HomeAssistantError, match="no longer supported"):
        if platform == "switch":
            await entity.async_turn_on()
        elif platform == "number":
            await entity.async_set_native_value(1)
        elif platform == "select":
            await entity.async_select_option("Normal")
        else:
            await entity.async_set_value(time(6, 30))
    coordinator.write_register.assert_not_called()
    coordinator.write_named_parameter.assert_not_called()
    coordinator.get_inverter_object.assert_not_called()
    coordinator.require_client.assert_not_called()
    entity.async_write_ha_state.assert_not_called()


@pytest.mark.parametrize("switch_class", [EG4SmartLoadSwitch, EG4ACCoupleSwitch])
async def test_cloud_store_switch_cannot_bypass_revocation(switch_class):
    coordinator = _coordinator_for("switch")
    coordinator.has_local_transport.return_value = False
    device = coordinator.data["devices"][SERIAL]
    device["features"] = {"inverter_family": "EG4_HYBRID", "device_type_code": 2092}
    switch = switch_class(coordinator, SERIAL)
    device["features"]["family_source"] = "model_fallback"
    for action in (switch.async_turn_on, switch.async_turn_off):
        with pytest.raises(HomeAssistantError, match="no longer supported"):
            await action()
    coordinator.require_client.assert_not_called()
    assert switch._optimistic_state is None


@pytest.mark.parametrize("platform", ["number", "switch"])
async def test_local_failure_cannot_retry_against_changed_family(platform):
    coordinator = _coordinator_for(platform)
    coordinator.has_local_transport.return_value = True
    device = coordinator.data["devices"][SERIAL]
    device["features"] = {"inverter_family": "EG4_HYBRID", "device_type_code": 2092}
    entity = _setup_for(platform)[1](coordinator, SERIAL)
    entity.async_write_ha_state = MagicMock()

    def fail(*args, **kwargs):
        device["features"] = {"inverter_family": "EG4_OFFGRID", "device_type_code": 38}
        raise HomeAssistantError("local timeout")

    coordinator.write_named_parameter.side_effect = fail
    with pytest.raises(HomeAssistantError, match="target changed"):
        if platform == "number":
            await entity.async_set_native_value(1)
        else:
            await entity.async_turn_on()
    coordinator.write_named_parameter.assert_awaited_once()
    assert entity._published_optimistic() is None
    coordinator.note_parameters_written.assert_not_called()
    coordinator.get_inverter_object.return_value.set_ac_charge_power.assert_not_called()
    coordinator.get_inverter_object.return_value.enable_green_mode.assert_not_called()


async def test_live_duration_rechecks_after_active_probe():
    coordinator = _coordinator_for("number")
    coordinator.has_local_transport.return_value = True
    device = coordinator.data["devices"][SERIAL]
    device["features"] = {"inverter_family": "EG4_HYBRID", "device_type_code": 2092}
    entity = QuickChargeDurationNumber(coordinator, SERIAL)

    def resolve_offgrid(serial):
        device["features"] = {"inverter_family": "EG4_OFFGRID", "device_type_code": 54}
        entity._set_control_discovery_supported(True)
        return True

    coordinator.is_quick_charge_active_live.side_effect = resolve_offgrid
    with pytest.raises(HomeAssistantError, match="family changed"):
        await entity.async_set_native_value(45)
    coordinator.write_named_parameter.assert_not_called()
    assert SERIAL not in coordinator._quick_charge_minutes
