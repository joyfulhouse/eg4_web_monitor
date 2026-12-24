"""An 18kPV that reports type code 44 has AC Charge Start Battery SOC (#859)."""

from typing import Any

from homeassistant.exceptions import HomeAssistantError
import pytest

from custom_components.eg4_web_monitor import coordinator_local
from custom_components.eg4_web_monitor.control_families import (
    NUMBER_FAMILIES,
    SCHEDULE_FAMILIES,
    control_shown,
    local_write_allowed,
)
from custom_components.eg4_web_monitor.utils import apply_firmware_rules
from tests.product_baseline_harness import (
    BETWEEN_REFRESHES,
    NOW,
    FakeSite,
    build_entry,
    fake_wire,
    load_device,
    start,
)
from tests.test_issue_728_type_44_eps_apparent_power import _Site, _type_44

KEY = "ac_charge_start_battery_soc"
PARAM = "HOLD_AC_CHARGE_START_BATTERY_SOC"
LOCAL_VALUE, PORTAL_VALUE = 88, 5


def _device(code: int, family: str, firmware: str | None) -> dict[str, Any]:
    features = {"inverter_family": family, "device_type_code": code}
    apply_firmware_rules({}, "1234567890", features, firmware)
    return {"type": "inverter", "firmware_version": firmware, "features": features}


@pytest.mark.parametrize(
    ("code", "family", "firmware", "shown"),
    [
        (44, "LXP", "fAAB-2727", True),
        (44, "LXP", "FAAB-1F2727", True),  # as the portal spells it
        (44, "LXP", "FAAB-2525", False),
        (44, "LXP", "EAAB-2728", False),
        (44, "LXP", "EAAB-2A2B", False),
        (44, "LXP", "Unknown", False),
        (44, "LXP", None, False),
        (12, "LXP", "FAAB-2727", False),
        (2092, "EG4_HYBRID", None, True),
    ],
)
def test_which_inverters_get_it(code, family, firmware, shown) -> None:
    device = _device(code, family, firmware)
    assert control_shown(NUMBER_FAMILIES[KEY], device) is shown


def test_nothing_else_is_allowed_by_the_firmware() -> None:
    """No local write, and none of the schedules that are not confirmed there."""
    device = _device(44, "LXP", "FAAB-2727")
    assert not local_write_allowed(NUMBER_FAMILIES[KEY], device)
    for key in ("peak_shaving", "gen_charge", "off_grid"):
        assert not control_shown(SCHEDULE_FAMILIES[key], device)


def test_an_unknown_family_does_not_get_it() -> None:
    device = _device(44, "LXP", "FAAB-2727")
    device["features"]["inverter_family"] = "UNKNOWN"
    assert not control_shown(NUMBER_FAMILIES[KEY], device)


def _site() -> _Site:
    site = _type_44()
    device = site.devices[0]
    device["holding"][160] = LOCAL_VALUE
    assert any(
        values.get(PARAM) == str(PORTAL_VALUE) for _, _, values in device["portal"]
    )
    return site


def _state(hass, running) -> str | None:
    """Return the state, or None while the control doesn't exist."""
    component = hass.data["entity_components"]["number"]
    unique_id = f"{running.site.devices[0]['serial']}_{KEY}"
    return next(
        (
            hass.states.get(entity.entity_id).state
            for entity in component.entities
            if entity.unique_id == unique_id
        ),
        None,
    )


async def _set(hass, running, value: int) -> None:
    component = hass.data["entity_components"]["number"]
    unique_id = f"{running.site.devices[0]['serial']}_{KEY}"
    entity_id = next(
        entity.entity_id
        for entity in component.entities
        if entity.unique_id == unique_id
    )
    await hass.services.async_call(
        "number", "set_value", {"entity_id": entity_id, "value": value}, blocking=True
    )


async def _stop(hass, entry) -> None:
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    ("mode", "value"),
    [
        ("cloud", PORTAL_VALUE),
        ("hybrid", LOCAL_VALUE),
        ("hybrid-dongle", LOCAL_VALUE),
    ],
)
async def test_written_through_the_cloud_only(hass, freezer, mode, value) -> None:
    freezer.move_to(NOW)
    site = _site()
    with fake_wire(site):
        entry = await build_entry(site, mode)
        running = await start(hass, site, entry, freezer)
        assert _state(hass, running) == str(value)
        site.writes.clear()
        await _set(hass, running, 45)
        await hass.async_block_till_done(wait_background_tasks=True)
        serial = site.devices[0]["serial"]
        assert site.writes == [f"{serial} write holdParam={PARAM} valueText=45"]
        assert _state(hass, running) == "45"
        await _stop(hass, entry)


@pytest.mark.parametrize("mode", ["modbus", "dongle"])
async def test_read_but_not_written_without_the_cloud(hass, freezer, mode) -> None:
    freezer.move_to(NOW)
    site = _site()
    with fake_wire(site):
        entry = await build_entry(site, mode)
        running = await start(hass, site, entry, freezer)
        assert _state(hass, running) == str(LOCAL_VALUE)
        with pytest.raises(HomeAssistantError, match="add cloud credentials"):
            await _set(hass, running, 45)
        assert site.writes == []
        assert _state(hass, running) == str(LOCAL_VALUE)
        await _stop(hass, entry)


@pytest.mark.parametrize("mode", ["modbus", "hybrid"])
async def test_a_failed_firmware_read_keeps_it(hass, freezer, mode) -> None:
    """The version in the config entry is enough to offer it."""
    freezer.move_to(NOW)
    site = _site()
    with fake_wire(site):
        entry = await build_entry(site, mode)
        site.silent = True
        running = await start(hass, site, entry, freezer)
        assert _state(hass, running) == str(LOCAL_VALUE)
        await _stop(hass, entry)


async def test_added_once_the_firmware_is_known(hass, freezer, monkeypatch) -> None:
    """A local entry without a version, whose first firmware read fails (#850)."""
    monkeypatch.setattr(coordinator_local, "FIRMWARE_RETRY_SECONDS", 0)
    freezer.move_to(NOW)
    site = _site()
    with fake_wire(site):
        entry = await build_entry(site, "modbus")
        entry.data["local_transports"][0]["firmware_version"] = "Unknown"
        site.silent = True
        running = await start(hass, site, entry, freezer)
        assert _state(hass, running) is None

        site.silent = False
        freezer.tick(BETWEEN_REFRESHES)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert _state(hass, running) is not None
        await _stop(hass, entry)


async def test_not_on_other_units_with_code_44(hass, freezer) -> None:
    freezer.move_to(NOW)
    site = FakeSite([load_device("LXP-LB-BR")])
    assert site.devices[0]["holding"][19] == 44
    with fake_wire(site):
        entry = await build_entry(site, "modbus")
        running = await start(hass, site, entry, freezer)
        assert _state(hass, running) is None
        parameters = entry.runtime_data.data["parameters"]
        assert PARAM not in parameters[site.devices[0]["serial"]]
        await _stop(hass, entry)
