"""The 12000XP firmware ceaa-0709 has no local load energy counters (#818)."""

from datetime import timedelta

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
import pytest
from pylxpweb.exceptions import LuxpowerAPIError
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
    do_adhoc_statistics,
)

from custom_components.eg4_web_monitor import utils
from custom_components.eg4_web_monitor.const import DOMAIN, LOAD_ENERGY_SENSORS
from custom_components.eg4_web_monitor.utils import lacks_load_energy_registers
from tests.product_baseline_harness import (
    BETWEEN_REFRESHES,
    NOW,
    FakeSite,
    build_entry,
    fake_wire,
    load_device,
    start,
)

RULE = "no_local_load_energy"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(request):
    """Replace the shared fixture: the recorder has to be prepared before hass."""
    if "recorder_mock" in request.fixturenames:
        request.getfixturevalue("recorder_db_url")
    request.getfixturevalue("enable_custom_integrations")


@pytest.mark.parametrize(
    ("firmware", "expected"),
    [
        ("ceaa-0709", True),
        ("CEAA-000709", True),
        ("CEAA-000507", False),
        ("ceaa-0710", False),
        ("ccaa-1515", False),
        ("FAAB-2727", False),
        ("Unknown", None),
        ("", None),
        (None, None),
    ],
)
def test_which_firmware_lacks_the_counters(firmware, expected) -> None:
    assert lacks_load_energy_registers({"device_type_code": 54}, firmware) is expected


class _Site(FakeSite):
    portal_fails = False

    def request(self, endpoint, data):
        if self.portal_fails:
            raise LuxpowerAPIError("No answer")
        return super().request(endpoint, data)


def _site() -> _Site:
    device = load_device("12000XP")
    # As on the real units: an answer of 0, not an error.
    device["input"].update({171: 0, 172: 0, 173: 0})
    return _Site([device])


def _states(hass, serial: str) -> dict[str, str | None]:
    registry = er.async_get(hass)
    result = {}
    for key in ("consumption", "consumption_lifetime", *sorted(LOAD_ENERGY_SENSORS)):
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{serial}_{key}")
        state = hass.states.get(entity_id) if entity_id else None
        result[key] = state.state if state else None
    return result


async def _refresh(hass, freezer, entry) -> None:
    freezer.tick(BETWEEN_REFRESHES)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize("mode", ["cloud", "modbus", "dongle", "hybrid"])
async def test_values_before_and_after(hass, freezer, monkeypatch, mode) -> None:
    """The two sensors go, the portal's values and Consumption stay."""
    freezer.move_to(NOW)
    site = _site()
    serial = site.devices[0]["serial"]
    with fake_wire(site):
        entry = await build_entry(site, mode)
        with monkeypatch.context() as before:
            before.delitem(utils.FIRMWARE_RULES, RULE)
            await start(hass, site, entry, freezer)
            old = _states(hass, serial)
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        for _ in range(3):
            await _refresh(hass, freezer, entry)
        new = _states(hass, serial)
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    if mode == "cloud":
        assert old["load_energy_lifetime"] == "32225.8"
        assert new == old
        return
    assert {old.pop(key) for key in LOAD_ENERGY_SENSORS} == {"0.0"}
    assert {new.pop(key) for key in LOAD_ENERGY_SENSORS} == {STATE_UNAVAILABLE}
    assert new == old
    assert float(new["consumption_lifetime"]) > 0


async def test_only_the_inverter_with_a_local_connection_loses_them(
    hass, freezer
) -> None:
    """The other one in the same entry never recorded a false 0."""
    freezer.move_to(NOW)
    site = _site()
    local = site.devices[0]["serial"]
    cloud = "1000000099"
    site.devices.append(_site().devices[0] | {"serial": cloud})
    with fake_wire(site):
        entry = await build_entry(site, "hybrid")
        del entry.data["local_transports"][1]
        await start(hass, site, entry, freezer)
        for fails in (False, True):
            site.portal_fails = fails
            await _refresh(hass, freezer, entry)
            states = _states(hass, local)
            assert {states[key] for key in LOAD_ENERGY_SENSORS} == {None}
            states = _states(hass, cloud)
            assert states["load_energy"] == "24.7"
            assert states["load_energy_lifetime"] == "32225.8"
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


async def test_a_new_entry_does_not_get_them(hass, freezer) -> None:
    site = _site()
    freezer.move_to(NOW)
    with fake_wire(site):
        entry = await build_entry(site, "hybrid")
        await start(hass, site, entry, freezer)
        states = _states(hass, site.devices[0]["serial"])
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert {states[key] for key in LOAD_ENERGY_SENSORS} == {None}


async def _compile(hass, freezer) -> None:
    """Compile the five minutes of the current state, and then the hour."""
    await async_wait_recording_done(hass)
    now = dt_util.utcnow().replace(second=0, microsecond=0)
    for minute in sorted({now.minute - now.minute % 5, 55}):
        do_adhoc_statistics(hass, start=now.replace(minute=minute))
    await async_wait_recording_done(hass)


async def _sums(hass, entity_id: str) -> list[tuple[float, float]]:
    """Return state and sum of every hourly row."""
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        dt_util.parse_datetime(NOW) - timedelta(days=1),
        None,
        {entity_id},
        "hour",
        None,
        {"state", "sum"},
    )
    return [(row["state"], row["sum"]) for row in rows.get(entity_id, [])]


@pytest.mark.parametrize("key", sorted(LOAD_ENERGY_SENSORS))
async def test_statistics_do_not_jump(
    recorder_mock, hass, freezer, monkeypatch, key
) -> None:
    """0.0 before the update; then a restart, a lost portal, midnight."""
    freezer.move_to(NOW)
    site = _site()
    serial = site.devices[0]["serial"]
    with fake_wire(site):
        entry = await build_entry(site, "hybrid")
        with monkeypatch.context() as before:
            before.delitem(utils.FIRMWARE_RULES, RULE)
            await start(hass, site, entry, freezer)
            entity_id = er.async_get(hass).async_get_entity_id(
                "sensor", DOMAIN, f"{serial}_{key}"
            )
            assert hass.states.get(entity_id).state == "0.0"
            await _compile(hass, freezer)
        recorded = await _sums(hass, entity_id)
        assert recorded and set(recorded) == {(0.0, 0.0)}

        freezer.tick(BETWEEN_REFRESHES)
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        first_day = dt_util.now().date()
        for cycle in range(6):
            site.portal_fails = cycle in (1, 2)
            if cycle == 4:
                freezer.tick(timedelta(hours=8))
            await _refresh(hass, freezer, entry)
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE, cycle
            await _compile(hass, freezer)
        assert dt_util.now().date() > first_day
        assert await _sums(hass, entity_id) == recorded
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


async def test_why_the_portal_total_is_not_shown(recorder_mock, hass, freezer) -> None:
    """Home Assistant would add the whole total, even after a gap."""
    freezer.move_to(NOW)
    assert await async_setup_component(hass, "sensor", {})
    attributes = {
        "device_class": "energy",
        "state_class": "total_increasing",
        "unit_of_measurement": "kWh",
    }
    for state in ("0.0", STATE_UNAVAILABLE, "11761.8"):
        hass.states.async_set("sensor.load_energy_lifetime", state, attributes)
        await _compile(hass, freezer)
        freezer.tick(timedelta(hours=1))
    rows = await _sums(hass, "sensor.load_energy_lifetime")
    assert set(rows[:-1]) == {(0.0, 0.0)}
    assert rows[-1] == (11761.8, 11761.8)
