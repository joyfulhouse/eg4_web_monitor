"""Reconfigure > Change Grid Type (Phase), with the real flow on a running entry."""

from copy import deepcopy

from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
import pytest

from custom_components.eg4_web_monitor.const import DOMAIN
from tests.product_baseline_harness import (
    BETWEEN_REFRESHES,
    NOW,
    FakeSite,
    build_entry,
    fake_wire,
    load_device,
    start,
)
from tests.test_product_baseline import _legacy_entry

ONE = ("18KPV",)
SEVERAL = ("18KPV", "FlexBOSS21", "GridBOSS")


async def _open(hass, entry) -> dict:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )
    if "reconfigure_phase" not in result["menu_options"]:
        return result
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "reconfigure_phase"}
    )


def _default(result) -> str | None:
    assert result["step_id"] == "reconfigure_phase_type"
    [field] = result["data_schema"].schema
    return None if callable(field.default) is False else field.default()


async def _cycles(hass, freezer, entry, count: int) -> None:
    for _ in range(count):
        freezer.tick(BETWEEN_REFRESHES)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)


def _shown(hass, serial: str, *keys: str) -> set[str]:
    registry = er.async_get(hass)
    return {
        key
        for key in keys
        if (entity := registry.async_get_entity_id("sensor", DOMAIN, f"{serial}_{key}"))
        and (state := hass.states.get(entity))
        and not state.attributes.get("restored")
    }


@pytest.mark.parametrize("mode", ["modbus", "dongle", "hybrid"])
@pytest.mark.parametrize("devices", [ONE, SEVERAL], ids=["one", "several"])
async def test_only_the_phase_of_the_chosen_inverter_changes(
    hass, freezer, mode, devices
) -> None:
    freezer.move_to(NOW)
    site = FakeSite([load_device(name) for name in devices])
    serial = site.devices[len(devices) > 1]["serial"]
    with fake_wire(site):
        entry = await build_entry(site, mode)
        await start(hass, site, entry, freezer)
        before, options = deepcopy(dict(entry.data)), dict(entry.options)
        title, unique_id = entry.title, entry.unique_id
        coordinator, writes = entry.runtime_data, len(site.writes)
        registry = {
            item.entity_id: item.unique_id
            for item in er.async_entries_for_config_entry(
                er.async_get(hass), entry.entry_id
            )
        }

        result = await _open(hass, entry)
        if len(devices) > 1:
            assert result["step_id"] == "reconfigure_phase"
            [field] = result["data_schema"].schema.values()
            assert set(field.container) == {
                device["serial"] for device in site.devices[:2]
            }, "a GridBOSS has no phase setting"
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"device": serial}
            )
        assert _default(result) == "split_phase"
        assert serial in result["description_placeholders"]["device"]
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"grid_type": "three_phase"}
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "reconfigure_successful"

        for item in before["local_transports"]:
            if item["serial"] == serial:
                item["grid_type"] = "three_phase"
        assert dict(entry.data) == before
        assert dict(entry.options) == options
        assert (entry.title, entry.unique_id) == (title, unique_id)
        assert entry.runtime_data is not coordinator, "the entry was not reloaded"
        assert entry.state is ConfigEntryState.LOADED
        await _cycles(hass, freezer, entry, 2)
        assert len(site.writes) == writes
        assert _shown(hass, serial, "grid_voltage_s", "grid_voltage_l1") == {
            "grid_voltage_s"
        }
        now = {
            item.entity_id: item.unique_id
            for item in er.async_entries_for_config_entry(
                er.async_get(hass), entry.entry_id
            )
        }
        assert registry.items() <= now.items()
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    ("device_id", "phase", "lost", "useless"),
    [
        # The sensors that come back, and some of the ones that don't fit.
        ("18KPV", "three_phase", "grid_voltage_s", "grid_voltage_l1"),
        ("LXP-EU-12K", "split_phase", "grid_voltage_l1", "grid_voltage_s"),
    ],
)
async def test_the_phase_of_an_old_entry(
    hass, freezer, device_id, phase, lost, useless
) -> None:
    """The way that the changelog gives to the owners who need another phase."""
    freezer.move_to(NOW)
    site = FakeSite([load_device(device_id)])
    serial = site.devices[0]["serial"]
    entry = _legacy_entry("modbus", serial)
    with fake_wire(site):
        await start(hass, site, entry, freezer)
        assert _shown(hass, serial, lost) == {lost}
        await hass.config_entries.async_reload(entry.entry_id)
        await _cycles(hass, freezer, entry, 2)
        assert _shown(hass, serial, lost) == set()

        result = await _open(hass, entry)
        assert _default(result) is None  # not set
        data = entry.data
        hass.config_entries.flow.async_abort(result["flow_id"])
        assert entry.data is data, "cancelling changed the entry"

        result = await _open(hass, entry)
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"grid_type": phase}
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        await _cycles(hass, freezer, entry, 2)
        assert _shown(hass, serial, lost, useless) == {lost}
        assert entry.data["local_transports"] == [
            {**data["local_transports"][0], "grid_type": phase}
        ]
        assert _default(await _open(hass, entry)) == phase
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    ("device_id", "mode"),
    [("18KPV", "cloud"), ("GridBOSS", "modbus"), ("SNA-PRO-EU", "modbus")],
)
async def test_not_offered_where_it_has_no_effect(
    hass, freezer, device_id, mode
) -> None:
    freezer.move_to(NOW)
    site = FakeSite([load_device(device_id)])
    with fake_wire(site):
        entry = await build_entry(site, mode)
        entry.add_to_hass(hass)
        result = await _open(hass, entry)
        assert result["step_id"] == "reconfigure_menu"


async def test_a_type_code_that_was_stored_during_the_flow_stays(hass, freezer) -> None:
    freezer.move_to(NOW)
    site = FakeSite([load_device("18KPV")])
    entry = _legacy_entry("modbus", site.devices[0]["serial"])
    with fake_wire(site):
        await start(hass, site, entry, freezer, refreshes=0)
        assert "device_type_code" not in entry.data["local_transports"][0]
        result = await _open(hass, entry)
        await _cycles(hass, freezer, entry, 1)
        assert entry.data["local_transports"][0]["device_type_code"] == 2092
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"grid_type": "three_phase"}
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.data["local_transports"][0]["device_type_code"] == 2092
        assert entry.data["local_transports"][0]["grid_type"] == "three_phase"
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
