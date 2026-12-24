"""Offline presentation boundary and lifecycle checks."""

from copy import deepcopy
import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from pylxpweb.devices.inverters import DEVICE_TYPE_CODE_TO_FAMILY
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor import repair_registry
from custom_components.eg4_web_monitor.config_flow import EG4OptionsFlow
from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.eg4_web_monitor.model_selection import (
    MODEL_LABELS,
    observe,
    overlaps,
    presentation,
    selections,
    status,
    watch_labels,
)
from custom_components.eg4_web_monitor.number import ACChargePowerNumber
from custom_components.eg4_web_monitor.utils import is_supported_control_model
from tests.test_control_discovery import SERIAL, _coordinator_for, _setup_for

PEER = "9999999999"


def inventory(hass, mode="http", code=16391, options=None):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "connection_type": mode,
            "plant_id": "77777",
            "username": "test",
            "password": "test",
            "local_transports": [{"serial": SERIAL, "transport_type": "wifi_dongle"}]
            if mode != "http"
            else [],
        },
        options=options or {"library_debug": False},
    )
    entry.add_to_hass(hass)
    co = entry.runtime_data = EG4DataUpdateCoordinator(hass, entry)
    co.async_write_battery_control_mode = AsyncMock()
    inv = MagicMock(
        serial_number=SERIAL,
        device_type_code=code,
        is_lost=False,
        has_data=True,
        parameters_complete=True,
        parameters={"HOLD_DEVICE_TYPE_CODE": str(code), "HOLD_MODEL": "0x11AE5"},
    )
    inv.transport_link_down = False
    co._inverter_cache = {SERIAL: inv}
    family = DEVICE_TYPE_CODE_TO_FAMILY.get(code)
    co.data = {
        "devices": {
            SERIAL: {
                "serial": SERIAL,
                "type": "inverter",
                "model": "Unknown",
                "firmware_version": "CHAA-0606",
                "features": {
                    "device_type_code": code,
                    "grid_type": "single_phase",
                    "inverter_family": family.value if family else "UNKNOWN",
                },
                "sensors": {"energy_generation_lifetime": 123.4},
            },
            PEER: {"type": "gridboss", "model": "GridBOSS"},
            "parallel_group_1": {"type": "parallel_group"},
        }
    }
    return entry


def flow_for(hass, entry):
    flow = EG4OptionsFlow()
    flow.hass, flow.handler = hass, entry.entry_id
    return flow


async def preview(hass, entry):
    flow = flow_for(hass, entry)
    assert (await flow.async_step_init())["menu_options"] == [
        "settings",
        "model_device",
        "share_model",
    ]
    picker = await flow.async_step_model_device()
    assert SERIAL not in str(picker["data_schema"].schema)
    assert list(flow._choices.values()) == [SERIAL]
    form = await flow.async_step_model_device({"device": "1"})
    assert "(6885, 1)" in form["description_placeholders"]["identity"]
    assert form["data_schema"]({})["label"] == "automatic"
    confirm = await flow.async_step_model_label({"label": "xp6"})
    assert confirm["description_placeholders"]["label"] == "6000XP"
    return flow


@pytest.mark.parametrize("mode", ["local", "http", "hybrid"])
async def test_ui_lifecycle(hass, mode):
    await repair_registry.async_initialize(hass)
    entry = inventory(hass, mode)
    co = entry.runtime_data
    initial = deepcopy(co.data)
    registry = dr.async_get(hass)
    device = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, SERIAL)},
        model="Unknown",
        name="Original",
    )
    registry.async_update_device(device.id, name_by_user="Mine")
    watch_labels(hass, entry)
    flow = await preview(hass, entry)
    assert (await flow.async_step_model_cancel())["reason"] == "model_cancelled"
    assert MODEL_LABELS not in entry.options
    flow = await preview(hass, entry)
    result = await flow.async_step_model_save()
    hass.config_entries.async_update_entry(entry, options=result["data"])
    await hass.async_block_till_done()
    assert registry.async_get(device.id).model == "6000XP"
    assert registry.async_get(device.id).name_by_user == "Mine"
    assert registry.async_get(device.id).name == "Original"
    assert co.get_device_info(SERIAL).model == "6000XP"
    assert not is_supported_control_model(co.data["devices"][SERIAL])
    assert entry.options[MODEL_LABELS] == {
        SERIAL: {
            "catalog": "xp6",
            "version": 1,
            "h19": 16391,
            "rating": 7,
            "firmware": "CHAA-0606",
        }
    }
    assert co.data == initial
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert SERIAL not in json.dumps(diag)
    assert {
        "effective": "6000XP",
        "detected": "Unknown",
        "state": "active",
        "observed_h19": 16391,
    } in diag["coordinator"]["model_presentation"].values()

    ordinary = flow_for(hass, entry)
    await ordinary.async_step_settings()
    assert (await ordinary.async_step_init({"library_debug": True}))["data"][
        MODEL_LABELS
    ] == entry.options[MODEL_LABELS]

    co._consecutive_update_failures = 1
    co.async_update_listeners()
    assert registry.async_get(device.id).model == "Unknown"
    assert any(
        i.translation_key == "model_label_missing"
        for i in ir.async_get(hass).issues.values()
    )
    co._consecutive_update_failures = 0
    co.async_update_listeners()
    assert registry.async_get(device.id).model == "6000XP"
    co.data["devices"][SERIAL]["firmware_version"] = "CHAA-0707"
    co.async_update_listeners()
    assert registry.async_get(device.id).model == "Unknown"
    assert presentation(hass, entry)[SERIAL]["state"] == "changed"
    reset = flow_for(hass, entry)
    await reset.async_step_model_reset()
    result = await reset.async_step_model_reset({"device": "1"})
    assert result["data"] == {"library_debug": False}
    hass.config_entries.async_update_entry(entry, options=result["data"])
    await hass.async_block_till_done()
    assert not any(
        i.translation_key.startswith("model_label")
        for i in ir.async_get(hass).issues.values()
    )
    assert not co.get_inverter_object(SERIAL).transport.mock_calls
    co.async_write_battery_control_mode.assert_not_called()
    await entry._async_process_on_unload(hass)


@pytest.mark.parametrize("code", [16390, 38, 20, 2102])
async def test_supported_or_profile_wins(hass, code):
    entry = inventory(hass, code=code)
    flow = flow_for(hass, entry)
    await flow.async_step_model_device()
    form = await flow.async_step_model_device({"device": "1"})
    assert form["data_schema"].schema["label"].config["options"] == ["automatic"]
    assert (await flow.async_step_model_label({"label": "xp6"}))[
        "reason"
    ] == "model_changed"
    obs = observe(entry, SERIAL)
    assert status(obs.record("xp6"), obs, False) == "conflict"
    assert is_supported_control_model(entry.runtime_data.data["devices"][SERIAL]) == (
        code != 16390
    )


@pytest.mark.parametrize("mode", ["local", "http", "hybrid"])
async def test_restart_replacement_late_detection(hass, mode):
    await repair_registry.async_initialize(hass)
    entry = inventory(
        hass,
        mode,
        options={
            MODEL_LABELS: {
                SERIAL: {
                    "catalog": "xp6",
                    "version": 1,
                    "h19": 16391,
                    "rating": 7,
                    "firmware": "CHAA-0606",
                }
            }
        },
    )
    co = entry.runtime_data
    device = co.data["devices"][SERIAL]
    device["identity_unavailable"] = True
    watch_labels(hass, entry)
    assert not co.display_models
    del device["identity_unavailable"]
    co.async_update_listeners()
    assert co.display_models == {SERIAL: "6000XP"}
    inv = co.get_inverter_object(SERIAL)
    for code in (16389, 38):
        inv.device_type_code = inv.parameters["HOLD_DEVICE_TYPE_CODE"] = device[
            "features"
        ]["device_type_code"] = code
        if code == 38:
            device["model"] = "EG4-6KXP"
            device["features"]["inverter_family"] = "EG4_OFFGRID"
        co.async_update_listeners()
        assert not co.display_models
        if code == 16389:
            assert presentation(hass, entry)[SERIAL]["state"] == "changed"
    assert not selections(entry)
    await entry._async_process_on_unload(hass)


async def test_duplicate_or_unavailable_during_confirmation(hass):
    entry = inventory(hass)
    flow = await preview(hass, entry)
    inv = entry.runtime_data.get_inverter_object(SERIAL)
    inv.has_data = False
    assert (await flow.async_step_model_save())["reason"] == "model_changed"
    inv.has_data = True
    peer = MockConfigEntry(
        domain=DOMAIN,
        data={"connection_type": "local", "local_transports": [{"serial": SERIAL}]},
    )
    peer.add_to_hass(hass)
    assert overlaps(hass, entry, SERIAL)
    assert not flow._candidates()
    assert (await flow.async_step_model_save())["reason"] == "model_changed"
    assert not selections(entry)


async def test_invalid_or_orphaned(hass):
    entry = inventory(hass)
    obs = observe(entry, SERIAL)
    for invalid in [
        {"version": 2},
        {"version": True},
        {"catalog": "bogus"},
        {"catalog": []},
        {"rating": False},
    ]:
        assert status({**obs.record("xp6"), **invalid}, obs, False) == "invalid"
    entry.runtime_data = None
    hass.config_entries.async_update_entry(
        entry, options={MODEL_LABELS: {SERIAL: obs.record("xp6")}}
    )
    assert SERIAL not in json.dumps(
        await async_get_config_entry_diagnostics(hass, entry)
    )


@pytest.mark.parametrize("platform", ["number", "switch", "select", "time"])
async def test_no_added_controls(hass, platform):
    entry = inventory(hass)
    co = _coordinator_for(platform)
    co.data["devices"][SERIAL] = entry.runtime_data.data["devices"][SERIAL]
    batches = []
    setup, _ = _setup_for(platform)
    for labels in ({}, {SERIAL: "6000XP"}):
        co.display_models = labels
        await setup(
            hass, MagicMock(runtime_data=co), lambda batch, **kw: batches.extend(batch)
        )
    assert not batches
    if platform == "number":
        with pytest.raises(HomeAssistantError, match="no longer supported"):
            await ACChargePowerNumber(co, SERIAL).async_set_native_value(1)
        co.write_named_parameter.assert_not_called()


async def test_ha_manager_save_is_local(hass):
    """Exercise HA menu routing, persistence, cache refresh and reload listener."""
    from unittest.mock import patch
    from custom_components.eg4_web_monitor import async_setup_entry

    entry = inventory(hass)
    co = entry.runtime_data
    co._async_load_pv_string_lifetime_state = AsyncMock()
    co.async_config_entry_first_refresh = AsyncMock()
    co.async_wait_for_missing_parameters = AsyncMock(return_value=True)
    with (
        patch(
            "custom_components.eg4_web_monitor.EG4DataUpdateCoordinator",
            return_value=co,
        ),
        patch.object(
            hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
        ),
        patch.object(hass.config_entries, "async_reload", new=AsyncMock()) as reload,
    ):
        assert await async_setup_entry(hass, entry)
        manager = hass.config_entries.options
        result = await manager.async_init(entry.entry_id)
        for values in (
            {"next_step_id": "model_device"},
            {"device": "1"},
            {"label": "xp6"},
            {"next_step_id": "model_save"},
        ):
            result = await manager.async_configure(result["flow_id"], values)
        await hass.async_block_till_done()
        assert entry.options[MODEL_LABELS][SERIAL]["catalog"] == "xp6"
        assert co.display_models == {SERIAL: "6000XP"}
        reload.assert_not_called()
        co.async_write_battery_control_mode.assert_not_called()
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, "library_debug": True}
        )
        await hass.async_block_till_done()
        reload.assert_awaited_once_with(entry.entry_id)
    await entry._async_process_on_unload(hass)


@pytest.mark.parametrize("code", [16389, 16391, 9999])
async def test_parameter_evidence_required(hass, code):
    entry = inventory(hass, code=code)
    inv = entry.runtime_data.get_inverter_object(SERIAL)
    assert observe(entry, SERIAL).h19 == code
    inv.parameters_complete = False
    assert observe(entry, SERIAL) is None
    inv.parameters_complete = True
    inv.parameters = {}
    assert observe(entry, SERIAL) is None
    inv.parameters = {"HOLD_DEVICE_TYPE_CODE": 38}
    assert observe(entry, SERIAL) is None


async def test_previously_supported_action_cannot_use_display_identity():
    co = _coordinator_for("number")
    device = co.data["devices"][SERIAL]
    device["features"] = {"inverter_family": "EG4_HYBRID", "device_type_code": 2092}
    assert is_supported_control_model(device)
    entity = ACChargePowerNumber(co, SERIAL)
    device["features"] = {"inverter_family": "UNKNOWN", "device_type_code": 16391}
    co.display_models = {SERIAL: "18kPV"}
    with pytest.raises(HomeAssistantError, match="no longer supported"):
        await entity.async_set_native_value(1)
    co.write_named_parameter.assert_not_called()
    co.get_inverter_object.assert_not_called()


async def test_selecting_one_member_preserves_peer(hass):
    entry = inventory(hass)
    co = entry.runtime_data
    co.data["devices"][PEER] = {**deepcopy(co.data["devices"][SERIAL]), "serial": PEER}
    peer = co._inverter_cache[PEER] = deepcopy(co.get_inverter_object(SERIAL))
    peer.serial_number = PEER
    prior = observe(entry, PEER).record("pv18")
    hass.config_entries.async_update_entry(entry, options={MODEL_LABELS: {PEER: prior}})
    watch_labels(hass, entry)
    flow = flow_for(hass, entry)
    await flow.async_step_model_device()
    await flow.async_step_model_device({"device": "1"})
    await flow.async_step_model_label({"label": "xp6"})
    result = await flow.async_step_model_save()
    hass.config_entries.async_update_entry(entry, options=result["data"])
    await hass.async_block_till_done()
    assert selections(entry)[PEER] == prior
    assert co.display_models == {PEER: "18kPV", SERIAL: "6000XP"}
    assert not peer.transport.mock_calls
    await entry._async_process_on_unload(hass)
