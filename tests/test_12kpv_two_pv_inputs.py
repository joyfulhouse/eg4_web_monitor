"""A 12kPV has two PV inputs, so it gets no PV3 sensors. An 18kPV keeps them."""

from homeassistant.helpers import entity_registry as er, issue_registry as ir
import pytest

from custom_components.eg4_web_monitor import repair_registry
from custom_components.eg4_web_monitor.const import DOMAIN, PV3_SENSORS
from custom_components.eg4_web_monitor.utils import (
    apply_firmware_rules,
    is_12kpv,
    stored_firmware_answers,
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
from tests.test_issue_821_12000xp_pv3 import _FailingSite


@pytest.mark.parametrize(
    ("features", "model", "expected"),
    [
        ({"device_type_code": 2092}, "12KPV", True),
        ({"device_type_code": 2092}, "12kPV", True),
        ({"device_type_code": 2092, "pv_string_count": 2}, "18KPV", True),
        ({"device_type_code": 2092, "pv_string_count": 3}, "18KPV", False),
        ({"device_type_code": 2092, "pv_string_count": 3}, None, False),
        # An old entry without a type code: only the rating gives this name.
        ({}, "12KPV", True),
        ({"device_type_code": 0}, "12KPV", True),
        ({"pv_string_count": 2}, "", False),
        # Another model, whatever the name says.
        ({"device_type_code": 54, "pv_string_count": 2}, "12KPV", False),
        ({"device_type_code": 10284, "pv_string_count": 2}, "FlexBOSS21", False),
    ],
)
def test_which_inverters_are_a_12kpv(features, model, expected) -> None:
    assert is_12kpv(features, model) is expected


def test_only_another_type_code_changes_the_answer() -> None:
    answers = stored_firmware_answers(
        [{"serial": "A", "device_type_code": 2092, "model": "12KPV"}]
    )
    for code, count in ((2092, 2), (0, 2), (None, 2), (10284, 3), (2092, 3)):
        # What a failed read of the rating looks like.
        features = {"device_type_code": code, "pv_string_count": 3}
        result = apply_firmware_rules(answers, "A", features, "Unknown", "18KPV")
        assert features["pv_string_count"] == count, code
        # This one would select the consumption formula of a 12000XP.
        assert not result["two_pv_inputs"]
        assert "two_pv_inputs" not in features


def _pv3(hass, entry) -> set[str]:
    return {
        item.unique_id.split("_", 1)[1]
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if "_pv3_" in item.unique_id
    }


def _issue(hass, serial: str) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, repair_registry.repair_issue_id(hass, f"pv3_sensors_removed_{serial}")
    )


async def _cycles(hass, freezer, entry, count: int) -> None:
    for _ in range(count):
        freezer.tick(BETWEEN_REFRESHES)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)


async def _unload(hass, entry) -> None:
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


def _register_all(hass, entry, serial: str) -> None:
    """What an entry from an earlier version has in the registry."""
    for key in (*PV3_SENSORS, "pv2_power"):
        er.async_get(hass).async_get_or_create(
            "sensor", DOMAIN, f"{serial}_{key}", config_entry=entry
        )


def _model_read(*request) -> bool:
    return request[0] == "holding" and request[1] == 0


@pytest.mark.parametrize("mode", ["cloud", "modbus", "dongle", "hybrid"])
async def test_a_new_12kpv_never_gets_pv3(hass, freezer, mode) -> None:
    freezer.move_to(NOW)
    site = FakeSite([load_device("12KPV")])
    serial = site.devices[0]["serial"]
    with fake_wire(site):
        entry = await build_entry(site, mode)
        await start(hass, site, entry, freezer, refreshes=0)
        assert _pv3(hass, entry) == set()
        await _cycles(hass, freezer, entry, 2)
        assert _pv3(hass, entry) == set()
        assert _issue(hass, serial) is None
        await _unload(hass, entry)


@pytest.mark.parametrize("rating_fails", [False, True])
@pytest.mark.parametrize("mode", ["cloud", "modbus", "dongle", "hybrid"])
async def test_existing_pv3_sensors_go_once_with_a_notice(
    hass, freezer, mode, rating_fails
) -> None:
    freezer.move_to(NOW)
    site = _FailingSite([load_device("12KPV")])
    serial = site.devices[0]["serial"]
    with fake_wire(site):
        entry = await build_entry(site, mode)
        entry.add_to_hass(hass)
        _register_all(hass, entry, serial)
        if rating_fails:
            site.fails, site.left = _model_read, 1000
        await start(hass, site, entry, freezer)
        assert _pv3(hass, entry) == set()
        assert er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, f"{serial}_pv2_power"
        )
        issue = _issue(hass, serial)
        assert issue is not None
        assert issue.translation_placeholders["model"] == "12KPV"
        ir.async_delete_issue(hass, DOMAIN, issue.issue_id)

        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert _pv3(hass, entry) == set()
        await _cycles(hass, freezer, entry, 2)
        assert _pv3(hass, entry) == set()
        assert _issue(hass, serial) is None
        await _unload(hass, entry)


@pytest.mark.parametrize("mode", ["modbus", "dongle"])
async def test_stored_as_an_18kpv(hass, freezer, mode) -> None:
    """The rating couldn't be read when the inverter was added."""
    freezer.move_to(NOW)
    site = FakeSite([load_device("12KPV")])
    serial = site.devices[0]["serial"]
    with fake_wire(site):
        entry = await build_entry(site, mode)
        entry.data["local_transports"][0]["model"] = "18KPV"
        await start(hass, site, entry, freezer, refreshes=0)
        # Nothing tells it from an 18kPV before the first live read.
        assert _pv3(hass, entry) == PV3_SENSORS
        await _cycles(hass, freezer, entry, 2)
        assert _pv3(hass, entry) == set()
        issue = _issue(hass, serial)
        assert issue is not None
        assert issue.translation_placeholders["model"] == "12KPV"
        ir.async_delete_issue(hass, DOMAIN, issue.issue_id)

        for _ in range(2):
            await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done(wait_background_tasks=True)
            assert _pv3(hass, entry) == set()
            await _cycles(hass, freezer, entry, 2)
            assert _pv3(hass, entry) == set()
            assert _issue(hass, serial) is None
        await _unload(hass, entry)


@pytest.mark.parametrize("rating_fails", [False, True])
@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("mode", ["cloud", "modbus", "dongle", "hybrid"])
async def test_an_18kpv_keeps_pv3(hass, freezer, mode, existing, rating_fails) -> None:
    freezer.move_to(NOW)
    site = _FailingSite([load_device("18KPV")])
    serial = site.devices[0]["serial"]
    with fake_wire(site):
        entry = await build_entry(site, mode)
        entry.add_to_hass(hass)
        if existing:
            _register_all(hass, entry, serial)
        if rating_fails:
            site.fails, site.left = _model_read, 1000
        # The simulated portal has no chart, where a new cloud entry gets the yields.
        kept = PV3_SENSORS
        if mode == "cloud" and not existing:
            kept = PV3_SENSORS - {"pv3_yield", "pv3_yield_lifetime"}
        await start(hass, site, entry, freezer)
        assert _pv3(hass, entry) == kept
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        await _cycles(hass, freezer, entry, 1)
        assert _pv3(hass, entry) == kept
        assert _issue(hass, serial) is None
        await _unload(hass, entry)
