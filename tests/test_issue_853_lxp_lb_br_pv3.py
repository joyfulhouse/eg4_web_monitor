"""An LXP-LB-BR has two PV inputs. An 18kPV with the same type code has three (#853)."""

from typing import Any

from homeassistant.helpers import entity_registry as er
import pytest

from custom_components.eg4_web_monitor.const import DOMAIN, PV3_SENSORS
from custom_components.eg4_web_monitor.utils import (
    apply_firmware_rules,
    is_lxp_lb_br,
    stored_firmware_answers,
)
from tests.product_baseline_harness import (
    NOW,
    build_entry,
    fake_wire,
    load_device,
    start,
)
from tests.test_12kpv_two_pv_inputs import _cycles, _issue, _pv3, _register_all, _unload
from tests.test_issue_821_12000xp_pv3 import _FailingSite, _firmware_read

BR_SERIAL = "12340T5678"
KV18_SERIAL = "1234675678"


@pytest.mark.parametrize(
    ("code", "firmware", "serial", "expected"),
    [
        (44, "EAAB-2A2B", BR_SERIAL, True),
        (44, "eaab-2728", BR_SERIAL.lower(), True),
        # The 18kPV of #728, and units that match only in part.
        (44, "fAAB-2727", KV18_SERIAL, False),
        (44, "EAAB-2A2B", KV18_SERIAL, False),
        (44, "FAAB-2727", BR_SERIAL, False),
        (2092, "EAAB-2A2B", BR_SERIAL, False),
        (44, "EAAB-2A2B", "", False),
        # Not read (yet).
        (44, "Unknown", BR_SERIAL, None),
        (44, None, BR_SERIAL, None),
        (0, "EAAB-2A2B", BR_SERIAL, None),
        (None, "EAAB-2A2B", BR_SERIAL, None),
    ],
)
def test_which_inverters_are_an_lxp_lb_br(code, firmware, serial, expected) -> None:
    assert is_lxp_lb_br({"device_type_code": code}, firmware, serial) is expected


def test_only_a_complete_reading_changes_the_answer() -> None:
    answers = stored_firmware_answers(
        [
            {
                "serial": BR_SERIAL,
                "device_type_code": 44,
                "firmware_version": "EAAB-2A2B",
            }
        ]
    )
    for code, firmware, count in (
        (44, "Unknown", 2),
        (0, "EAAB-2A2B", 2),
        (None, None, 2),
        (2092, "FAAB-2727", 3),
        (44, "EAAB-2A2B", 2),
    ):
        features = {"device_type_code": code, "pv_string_count": 3}
        result = apply_firmware_rules(answers, BR_SERIAL, features, firmware)
        assert features["pv_string_count"] == count, (code, firmware)
        # This one would select the consumption formula of a 12000XP.
        assert not result["two_pv_inputs"]


def _device(serial: str) -> dict[str, Any]:
    device = load_device("LXP-LB-BR")
    device["serial"] = serial
    for index in range(5):
        low, high = serial[2 * index : 2 * index + 2].encode()
        device["input"][115 + index] = device["holding"][2 + index] = low | high << 8
    return device


@pytest.mark.parametrize("firmware_fails", [False, True])
@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("mode", ["cloud", "modbus", "dongle", "hybrid"])
async def test_lxp_lb_br_has_no_pv3(
    hass, freezer, mode, existing, firmware_fails
) -> None:
    freezer.move_to(NOW)
    site = _FailingSite([_device(BR_SERIAL)])
    with fake_wire(site):
        entry = await build_entry(site, mode)
        entry.add_to_hass(hass)
        if existing:
            _register_all(hass, entry, BR_SERIAL)
        if firmware_fails:
            site.fails, site.left = _firmware_read, 1000
        await start(hass, site, entry, freezer)
        assert _pv3(hass, entry) == set()
        assert er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, f"{BR_SERIAL}_pv2_power"
        )
        issue = _issue(hass, BR_SERIAL)
        assert (issue is not None) is existing
        if issue is not None:
            assert issue.translation_placeholders["model"] == "LXP-LB-BR"

        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        await _cycles(hass, freezer, entry, 2)
        assert _pv3(hass, entry) == set()
        await _unload(hass, entry)


async def test_pv3_waits_for_the_firmware_version(hass, freezer) -> None:
    """Without a stored version, no sensor is created that would go again."""
    freezer.move_to(NOW)
    site = _FailingSite([_device(BR_SERIAL)])
    with fake_wire(site):
        entry = await build_entry(site, "modbus")
        entry.data["local_transports"][0]["firmware_version"] = "Unknown"
        await start(hass, site, entry, freezer, refreshes=0)
        assert _pv3(hass, entry) == set()
        await _cycles(hass, freezer, entry, 2)
        assert _pv3(hass, entry) == set()
        assert _issue(hass, BR_SERIAL) is None
        await _unload(hass, entry)


@pytest.mark.parametrize("mode", ["cloud", "modbus", "dongle", "hybrid"])
async def test_another_product_code_keeps_pv3(hass, freezer, mode) -> None:
    freezer.move_to(NOW)
    site = _FailingSite([_device(KV18_SERIAL)])
    with fake_wire(site):
        entry = await build_entry(site, mode)
        entry.add_to_hass(hass)
        _register_all(hass, entry, KV18_SERIAL)
        await start(hass, site, entry, freezer)
        assert _pv3(hass, entry) == PV3_SENSORS
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        await _cycles(hass, freezer, entry, 1)
        assert _pv3(hass, entry) == PV3_SENSORS
        assert _issue(hass, KV18_SERIAL) is None
        await _unload(hass, entry)
