"""An 18kPV can report type code 44; its FAAB-27 has no EPS power per leg (#548)."""

from homeassistant.helpers import entity_registry as er, issue_registry as ir
import pytest
from pylxpweb.exceptions import LuxpowerAPIError
from pylxpweb.transports.exceptions import TransportReadError

from custom_components.eg4_web_monitor import repair_registry
from custom_components.eg4_web_monitor.const import DOMAIN, HYBRID_EXCLUDED_SENSORS
from custom_components.eg4_web_monitor.utils import is_type_44_with_faab_27
from tests.product_baseline_harness import (
    BETWEEN_REFRESHES,
    NOW,
    FakeSite,
    build_entry,
    fake_wire,
    load_device,
    start,
)

BOTH = {f"{key}" for key in HYBRID_EXCLUDED_SENSORS}


@pytest.mark.parametrize(
    ("code", "firmware", "expected"),
    [
        (44, "fAAB-2727", True),
        (44, "FAAB-2725", True),
        (44, "FAAB-1F2727", True),
        (44, "FAAB-2525", False),
        (44, "FAAB-272525", False),
        (44, "EAAB-2728", False),
        (44, "EAAB-2A2B", False),
        (44, "Unknown", None),
        (44, "", None),
        (44, None, None),
        (12, "FAAB-2727", False),
        (2092, "FAAB-2727", False),
        (54, "ceaa-0709", False),
        (0, "FAAB-2727", None),
        (None, "FAAB-2727", None),
    ],
)
def test_which_inverters_match(code, firmware, expected) -> None:
    features = {"device_type_code": code}
    assert is_type_44_with_faab_27(features, firmware) is expected


class _Site(FakeSite):
    """A site that can leave the firmware reads unanswered."""

    silent = False

    def read(self, host, space, address, count):
        if self.silent and (space, address, count) == ("holding", 7, 4):
            raise TransportReadError("No answer")
        return super().read(host, space, address, count)

    def request(self, endpoint, data):
        if self.silent and endpoint.endswith("getInverterRuntime"):
            raise LuxpowerAPIError("No answer")
        return super().request(endpoint, data)


def _type_44() -> _Site:
    device = load_device("18KPV")
    device["type_code"] = device["holding"][19] = 44
    for _, _, values in device["portal"]:
        if "HOLD_DEVICE_TYPE_CODE" in values:
            values["HOLD_DEVICE_TYPE_CODE"] = "44"
    return _Site([device])


def _registered(hass, entry) -> set[str]:
    keys = {
        item.unique_id.split("_", 1)[1]
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }
    return keys & BOTH


def _notice(hass, serial: str) -> bool:
    issue_id = f"hybrid_eps_apparent_power_sensors_removed_{serial}"
    return (
        ir.async_get(hass).async_get_issue(
            DOMAIN, repair_registry.repair_issue_id(hass, issue_id)
        )
        is not None
    )


async def _run(
    hass, freezer, site, mode, *, stored=None, existing=True, stored_code=44
) -> list[tuple[set[str], bool]]:
    """Return the two sensors and the notice after the start and three cycles."""
    freezer.move_to(NOW)
    serial = site.devices[0]["serial"]
    seen = []
    with fake_wire(site):
        silent, site.silent = site.silent, False
        entry = await build_entry(site, mode)
        site.silent = silent
        if stored is not None:
            entry.data["local_transports"][0]["firmware_version"] = stored
        if stored_code is None:
            del entry.data["local_transports"][0]["device_type_code"]
        entry.add_to_hass(hass)
        if existing:
            for key in BOTH:
                er.async_get(hass).async_get_or_create(
                    "sensor", DOMAIN, f"{serial}_{key}", config_entry=entry
                )
        await start(hass, site, entry, freezer, refreshes=0)
        seen.append((_registered(hass, entry), _notice(hass, serial)))
        for _ in range(3):
            freezer.tick(BETWEEN_REFRESHES)
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done(wait_background_tasks=True)
            seen.append((_registered(hass, entry), _notice(hass, serial)))
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    return seen


@pytest.mark.parametrize("stored_code", [44, None])
@pytest.mark.parametrize("stored", ["FAAB-2727", "FAAB-2525", "Unknown"])
async def test_removed_after_the_live_read(hass, freezer, stored, stored_code) -> None:
    """The stored version may be old or missing; the live one decides."""
    seen = await _run(
        hass, freezer, _type_44(), "modbus", stored=stored, stored_code=stored_code
    )
    assert seen[-1] == (set(), True)
    assert all(state in ((BOTH, False), (set(), True)) for state in seen)


@pytest.mark.parametrize("mode", ["modbus", "dongle", "hybrid"])
@pytest.mark.parametrize("stored", ["FAAB-2727", "FAAB-2525"])
async def test_a_new_entry_never_gets_them(hass, freezer, mode, stored) -> None:
    """Otherwise every start would create, remove and report them again."""
    seen = await _run(hass, freezer, _type_44(), mode, stored=stored, existing=False)
    assert seen == [(set(), False)] * 4


@pytest.mark.parametrize("mode", ["modbus", "hybrid"])
async def test_nothing_is_removed_without_a_live_firmware_version(
    hass, freezer, mode
) -> None:
    site = _type_44()
    site.silent = True
    seen = await _run(hass, freezer, site, mode)
    assert seen == [(BOTH, False)] * 4


async def test_unknown_firmware_keeps_the_sensors(hass, freezer) -> None:
    """Neither the entry nor the inverter gives a version: as before."""
    site = _type_44()
    site.silent = True
    seen = await _run(hass, freezer, site, "modbus", stored="Unknown", existing=False)
    assert seen[-1] == (BOTH, False)


async def test_other_units_with_code_44_keep_them(hass, freezer) -> None:
    site = _Site([load_device("LXP-LB-BR")])
    assert site.devices[0]["holding"][19] == 44
    seen = await _run(hass, freezer, site, "modbus")
    assert seen == [(BOTH, False)] * 4


@pytest.mark.parametrize("mode", ["modbus", "dongle"])
async def test_they_stay_away_when_the_type_code_cannot_be_stored(
    hass, freezer, mode
) -> None:
    """The entry has another serial number and the off-grid family (#850)."""
    freezer.move_to(NOW)
    site = _type_44()
    device = site.devices[0]
    serial = device["serial"]
    for index in range(5):  # the library falls back to H2-H6
        device["input"][115 + index] = device["holding"][2 + index] = 0x3939
    with fake_wire(site):
        entry = await build_entry(site, mode)
        transport = entry.data["local_transports"][0]
        for key in ("device_type_code", "firmware_version"):
            del transport[key]
        transport["inverter_family"] = "EG4_OFFGRID"
        await start(hass, site, entry, freezer)
        # The first start creates them, and the live reading removes them once.
        assert _registered(hass, entry) == set()
        assert _notice(hass, serial)
        issue_id = f"hybrid_eps_apparent_power_sensors_removed_{serial}"
        ir.async_delete_issue(
            hass, DOMAIN, repair_registry.repair_issue_id(hass, issue_id)
        )
        for _ in range(2):
            await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done(wait_background_tasks=True)
            assert (_registered(hass, entry), _notice(hass, serial)) == (set(), False)
            for _ in range(2):
                freezer.tick(BETWEEN_REFRESHES)
                await entry.runtime_data.async_refresh()
                await hass.async_block_till_done(wait_background_tasks=True)
            assert (_registered(hass, entry), _notice(hass, serial)) == (set(), False)
        assert "device_type_code" not in entry.data["local_transports"][0]
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
