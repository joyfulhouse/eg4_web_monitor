"""A 12000XP has two PV inputs, so it gets no PV3 sensors (#821)."""

from homeassistant.helpers import entity_registry as er, issue_registry as ir
import pytest

from custom_components.eg4_web_monitor import repair_registry
from custom_components.eg4_web_monitor.const import DOMAIN, PV3_SENSORS
from custom_components.eg4_web_monitor.utils import (
    apply_pv_input_count,
    has_two_pv_inputs,
)
from tests.product_baseline_harness import (
    BETWEEN_REFRESHES,
    NOW,
    FakeSite,
    build_entry,
    fake_wire,
    load_device,
    start,
)


@pytest.mark.parametrize(
    ("code", "firmware", "expected"),
    [
        (54, "ceaa-0709", True),
        (54, "CEAA-000507", True),
        (2102, "ceaa-0709", True),
        (54, "Unknown", None),
        (54, "", None),
        (2102, None, None),
        # The 6000XP, and a unit with code 54 that is not a 12000XP.
        (38, "ccaa-1515", False),
        (38, "ceaa-0709", False),
        (54, "ccaa-1515", False),
        (16390, "chaa-0606", False),
        (2092, "fAAB-2727", False),
        (0, "ceaa-0709", False),
        (None, "ceaa-0709", False),
    ],
)
def test_which_inverters_have_two_inputs(code, firmware, expected) -> None:
    assert has_two_pv_inputs({"device_type_code": code}, firmware) is expected


def test_unreadable_firmware_keeps_the_last_answer() -> None:
    known = {"features": {"device_type_code": 54}, "firmware_version": "ceaa-0709"}
    never_read = {**known, "firmware_version": "Unknown"}
    for previous, count in ((known, 2), (never_read, 3), (None, 3)):
        features = {"device_type_code": 54, "pv_string_count": 3}
        apply_pv_input_count(features, "Unknown", previous)
        assert features["pv_string_count"] == count, previous


def _pv3(hass, entry) -> set[str]:
    return {
        item.unique_id.split("_", 1)[1]
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if "_pv3_" in item.unique_id
    }


@pytest.mark.parametrize("mode", ["cloud", "modbus", "hybrid"])
async def test_existing_pv3_sensors_are_removed_with_a_notice(
    hass, freezer, mode
) -> None:
    freezer.move_to(NOW)
    site = FakeSite([load_device("12000XP")])
    serial = site.devices[0]["serial"]
    with fake_wire(site):
        entry = await build_entry(site, mode)
        entry.add_to_hass(hass)
        registry = er.async_get(hass)
        for key in (*PV3_SENSORS, "pv2_power"):
            registry.async_get_or_create(
                "sensor", DOMAIN, f"{serial}_{key}", config_entry=entry
            )
        await start(hass, site, entry, freezer)
        assert _pv3(hass, entry) == set()
        assert registry.async_get_entity_id("sensor", DOMAIN, f"{serial}_pv2_power")
        assert ir.async_get(hass).async_get_issue(
            DOMAIN,
            repair_registry.repair_issue_id(hass, f"pv3_sensors_removed_{serial}"),
        )
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize("readable", [True, False])
async def test_entry_without_a_stored_firmware_version(hass, freezer, readable) -> None:
    """PV3 waits for the first live read. If that fails too, it is kept."""
    freezer.move_to(NOW)
    site = FakeSite([load_device("12000XP")])
    with fake_wire(site):
        entry = await build_entry(site, "modbus")
        entry.data["local_transports"][0]["firmware_version"] = "Unknown"
        if not readable:
            for register in range(7, 11):
                site.devices[0]["holding"][register] = 0
        await start(hass, site, entry, freezer, refreshes=0)
        assert _pv3(hass, entry) == set()
        for _ in range(3):
            freezer.tick(BETWEEN_REFRESHES)
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done(wait_background_tasks=True)
        assert _pv3(hass, entry) == (set() if readable else PV3_SENSORS)
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
