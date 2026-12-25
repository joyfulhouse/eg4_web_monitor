"""The prefilled "Device Sample" link and the options steps that show it."""

from urllib.parse import parse_qs, urlsplit

import pylxpweb
import pytest

from custom_components.eg4_web_monitor.const import CONF_PLANT_NAME, DOMAIN
from custom_components.eg4_web_monitor.model_selection import observe
from pytest_homeassistant.common import MockConfigEntry
from tests.test_control_discovery import SERIAL
from tests.test_model_selection import flow_for, inventory

SECOND = "1234A56789"


def _query(url: str) -> dict[str, str]:
    return {key: value[0] for key, value in parse_qs(urlsplit(url).query).items()}


async def _open(hass, entry):
    form = await flow_for(hass, entry).async_step_share_model()
    assert form["step_id"] == "share_form"
    return form["description_placeholders"]


async def test_link_fills_the_form(hass):
    entry = inventory(hass, "http")
    device = entry.runtime_data.data["devices"][SERIAL]
    device["model"] = "LXP-LB-EU 10K"
    device["features"]["pv_string_count"] = 2
    shown = await _open(hass, entry)

    url = urlsplit(shown["url"])
    assert (url.scheme, url.netloc, url.path) == (
        "https",
        "github.com",
        "/joyfulhouse/pylxpweb/issues/new",
    )
    # The parameter names are the field ids of the form in pylxpweb.
    assert _query(shown["url"]) == {
        "template": "device_sample.yml",
        "title": "Device sample: type code 16391, CHAA-0606",
        "firmware": "CHAA-0606",
        "type_code": "16391",
        "portal_model": "LXP-LB-EU 10K",
        "sample": "HOLD_MODEL: 0x00011AE5\n"
        f"Power rating code: {observe(entry, SERIAL).rating}\n"
        "PV inputs assumed by the integration: 2\n"
        "Connection: http\n"
        f"pylxpweb: {pylxpweb.__version__}",
    }
    # Characters that would end the Markdown link must be encoded.
    assert not set(" ()\n<>") & set(shown["url"])


@pytest.mark.parametrize("mode", ["http", "local", "hybrid"])
async def test_nothing_identifies_the_installation(hass, mode):
    entry = inventory(hass, mode)
    entry.runtime_data.data["devices"][SERIAL]["model"] = f"My {SERIAL.lower()}"
    shown = await _open(hass, entry)
    for text in (shown["url"], shown["answers"]):
        for private in (SERIAL, SERIAL.lower(), SERIAL[-4:], "77777", "test"):
            assert private not in text


async def test_preview_shows_every_answer(hass):
    entry = inventory(hass)
    entry.runtime_data.data["devices"][SERIAL]["model"] = "LXP 6K (EU)"
    shown = await _open(hass, entry)
    answers = _query(shown["url"])
    for key in ("firmware", "type_code", "portal_model", "sample"):
        assert answers[key] in shown["answers"]


@pytest.mark.parametrize(
    ("mode", "model"),
    [
        ("local", "18kPV"),  # derived by the library, not named by the portal
        ("http", "Unknown"),
        ("http", "```\n[x](https://example.com)"),
        ("http", "x" * 61),
        ("http", f"LXP {SECOND}"),
        ("http", f"LXP {SECOND.lower()}"),
        ("hybrid", "12345-67890"),
        ("http", "BA 1234 5678"),
        ("http", "192.168.1.50"),
        ("http", "10.0.0.5"),
        ("http", "eg4.example.com"),
        ("http", "host1.lan"),
        ("http", "48.1371, 11.5753"),
        ("http", "smith family-farm 2"),
    ],
)
async def test_portal_model_is_left_empty(hass, mode, model):
    entry = inventory(hass, mode)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_PLANT_NAME: "Smith Family Farm"}
    )
    entry.runtime_data.data["devices"][SERIAL]["model"] = model
    assert "portal_model" not in _query((await _open(hass, entry))["url"])


@pytest.mark.parametrize("model", ["ABCDE12345", "LXP abcde-12345", "FGHIJ67890"])
async def test_serials_of_the_entry_are_left_out(hass, model):
    """These have as few digits as a model name, so only the comparison finds them."""
    entry = inventory(hass, "hybrid")
    transport = {**entry.data["local_transports"][0], "dongle_serial": "FGHIJ67890"}
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "local_transports": [transport]}
    )
    devices = entry.runtime_data.data["devices"]
    devices["ABCDE12345"] = {"type": "gridboss", "model": "GridBOSS"}
    devices[SERIAL]["model"] = model
    assert "portal_model" not in _query((await _open(hass, entry))["url"])


@pytest.mark.parametrize(
    "model", ["SNA-US 15K", "12KPV-US 8-12K", "FlexBOSS21", "LXP-LB-EU 10K", "LXP 3.6K"]
)
async def test_real_model_names_are_kept(hass, model):
    entry = inventory(hass, "http")
    entry.runtime_data.data["devices"][SERIAL]["model"] = model
    assert _query((await _open(hass, entry))["url"])["portal_model"] == model


async def test_picker_with_two_inverters(hass):
    entry = inventory(hass)
    co = entry.runtime_data
    first = co.data["devices"][SERIAL]
    co.data["devices"][SECOND] = {
        **first,
        "serial": SECOND,
        "firmware_version": "FAAB-2525",
    }
    inverter = type(co._inverter_cache[SERIAL])(
        serial_number=SECOND,
        device_type_code=16391,
        is_lost=False,
        has_data=True,
        parameters_complete=True,
        parameters={"HOLD_DEVICE_TYPE_CODE": "16391"},
        transport_link_down=False,
    )
    co._inverter_cache[SECOND] = inverter

    flow = flow_for(hass, entry)
    picker = await flow.async_step_share_model()
    assert picker["step_id"] == "share_model"
    key = next(key for key, serial in flow._choices.items() if serial == SECOND)
    form = await flow.async_step_share_model({"device": key})
    answers = _query(form["description_placeholders"]["url"])
    assert answers["firmware"] == "FAAB-2525"
    assert "HOLD_MODEL" not in answers["sample"]

    inverter.is_lost = True
    result = await flow.async_step_share_model({"device": key})
    assert result["reason"] == "model_changed"


async def test_offered_only_with_a_reading_and_saves_nothing(hass):
    entry = inventory(hass)
    options = dict(entry.options)
    manager = hass.config_entries.options
    menu = await manager.async_init(entry.entry_id)
    assert "share_model" in menu["menu_options"]
    form = await manager.async_configure(
        menu["flow_id"], {"next_step_id": "share_model"}
    )
    assert form["step_id"] == "share_form"
    back = await manager.async_configure(menu["flow_id"], {})
    assert back["step_id"] == "options_menu"
    assert dict(entry.options) == options

    entry.runtime_data._inverter_cache[SERIAL].is_lost = True
    settings = await flow_for(hass, entry).async_step_options_menu()
    assert settings["type"] == "form"


async def test_offered_when_two_entries_share_the_inverter(hass):
    """Two entries block a display label, not a report."""
    entry = inventory(hass)
    MockConfigEntry(
        domain=DOMAIN,
        data={"connection_type": "local", "local_transports": [{"serial": SERIAL}]},
    ).add_to_hass(hass)
    menu = await flow_for(hass, entry).async_step_options_menu()
    assert menu["menu_options"] == ["settings", "share_model"]
