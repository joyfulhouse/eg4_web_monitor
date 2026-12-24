"""Old local entries learn the type code of their inverter for the next start."""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pylxpweb.transports.exceptions import TransportReadError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor._config_flow.helpers import store_type_codes
from custom_components.eg4_web_monitor.const import DOMAIN, LOAD_ENERGY_SENSORS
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

PV4_TO_6 = {
    f"pv{number}_{key}"
    for number in (4, 5, 6)
    for key in ("voltage", "power", "current", "yield", "yield_lifetime")
}
THREE_PHASE = {
    *(f"{kind}_voltage_{phase}" for kind in ("grid", "eps") for phase in "rst"),
    *(f"grid_current_l{number}" for number in (1, 2, 3)),
}


class _Site(FakeSite):
    """Answers the single-register reads of H19 from a list, if there is one."""

    second_reads: list = []

    def read(self, host, space, address, count):
        if self.second_reads and (space, address, count) == ("holding", 19, 1):
            if self.second_reads[0] is None:  # also for the library's own retries
                raise TransportReadError("No answer")
            return [self.second_reads.pop(0)]
        return super().read(host, space, address, count)


def _loaded(hass, entry) -> set[str]:
    """Return the sensor keys that have an entity behind them."""
    return {
        item.unique_id.split("_", 1)[1]
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if item.domain == "sensor"
        and (state := hass.states.get(item.entity_id))
        and not state.attributes.get("restored")
    }


def _registered(hass, entry) -> set[str]:
    return {
        item.entity_id
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


async def _cycle(hass, freezer, entry, count: int = 1) -> None:
    for _ in range(count):
        freezer.tick(BETWEEN_REFRESHES)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)


async def _stop(hass, entry) -> None:
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


def _stored(entry, index: int = 0) -> tuple:
    item = entry.data["local_transports"][index]
    return (
        item.get("device_type_code"),
        item.get("inverter_family"),
        item.get("firmware_version"),
    )


@pytest.mark.parametrize("mode", ["modbus", "dongle"])
@pytest.mark.parametrize(
    ("device_id", "expected", "gone"),
    [
        ("18KPV", (2092, "EG4_HYBRID", "FAAB-2727"), PV4_TO_6 | THREE_PHASE),
        (
            "12000XP",
            (54, "EG4_OFFGRID", "ceaa-0709"),
            PV4_TO_6 | THREE_PHASE | LOAD_ENERGY_SENSORS,  # #818
        ),
        ("LXP-EU-12K", (12, "LXP", "FAAB-2525"), None),
    ],
)
async def test_the_second_start_knows_the_inverter(
    hass, freezer, mode, device_id, expected, gone
) -> None:
    freezer.move_to(NOW)
    site = _Site([load_device(device_id)])
    entry = _legacy_entry(mode, site.devices[0]["serial"])
    with fake_wire(site):
        await start(hass, site, entry, freezer, refreshes=0)
        coordinator = entry.runtime_data
        await _cycle(hass, freezer, entry, 3)
        assert _stored(entry) == expected
        assert "family" not in entry.data["local_transports"][0]
        assert entry.runtime_data is coordinator, "saving reloaded the entry"
        before, registered = _loaded(hass, entry), _registered(hass, entry)

        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        at_start = _loaded(hass, entry)
        coordinator, data = entry.runtime_data, entry.data
        await _cycle(hass, freezer, entry, 3)
        after = _loaded(hass, entry)
        assert entry.runtime_data is coordinator and entry.data is data
        assert _registered(hass, entry) >= registered, "a registry entry is gone"
        await _stop(hass, entry)
    if gone is None:
        assert len(before - after) == 37
        assert PV4_TO_6 | {"grid_voltage", "eps_voltage"} <= before - after
        assert {"grid_voltage_r", "grid_voltage_s", "grid_voltage_t"} <= after
    else:
        assert before - after == gone
    assert after - before == set()
    assert not gone or not at_start & gone


@pytest.mark.parametrize("answer", [None, 0, 2092, 9999])
async def test_a_code_is_stored_only_after_a_matching_second_read(
    hass, freezer, answer
) -> None:
    freezer.move_to(NOW)
    site = _Site([load_device("12000XP")])
    entry = _legacy_entry("modbus", site.devices[0]["serial"])
    # The first single read of H19 belongs to the creation of the inverter.
    site.second_reads = [54, answer]
    with fake_wire(site):
        await start(hass, site, entry, freezer, refreshes=0)
        await _cycle(hass, freezer, entry)
        assert site.second_reads == ([None] if answer is None else [])
        assert _stored(entry) == (None, None, None)
        site.second_reads = []
        await _cycle(hass, freezer, entry)
        assert _stored(entry)[:2] == (54, "EG4_OFFGRID")
        await _stop(hass, entry)


async def test_a_restart_before_the_second_read_changes_nothing(hass, freezer) -> None:
    freezer.move_to(NOW)
    site = _Site([load_device("12000XP")])
    entry = _legacy_entry("modbus", site.devices[0]["serial"])
    with fake_wire(site):
        await start(hass, site, entry, freezer, refreshes=0)
        assert _stored(entry) == (None, None, None)
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        await _cycle(hass, freezer, entry, 2)
        assert _stored(entry) == (54, "EG4_OFFGRID", "ceaa-0709")
        assert PV4_TO_6 | THREE_PHASE <= _loaded(hass, entry)
        await _stop(hass, entry)


@pytest.mark.parametrize("live", [0, 9999, 50])
@pytest.mark.parametrize("stored", [None, 54])
async def test_a_code_without_a_family_is_never_stored(
    hass, freezer, stored, live
) -> None:
    """Zero, unknown, and a GridBOSS."""
    freezer.move_to(NOW)
    site = _Site([load_device("12000XP")])
    serial = site.devices[0]["serial"]
    with fake_wire(site):
        if stored:
            entry = await build_entry(site, "modbus")
        else:
            entry = _legacy_entry("modbus", serial)
        site.devices[0]["holding"][19] = live
        await start(hass, site, entry, freezer, refreshes=0)
        before = entry.data
        await _cycle(hass, freezer, entry, 4)
        assert entry.data is before
        assert _stored(entry)[0] == stored
        await _stop(hass, entry)


async def test_a_wrong_stored_code_is_corrected(hass, freezer) -> None:
    """With the firmware version, which belongs to the other inverter too."""
    freezer.move_to(NOW)
    site = _Site([load_device("12000XP")])
    with fake_wire(site):
        entry = await build_entry(site, "modbus")
        entry.data["local_transports"][0].update(
            device_type_code=2092,
            inverter_family="EG4_HYBRID",
            firmware_version="FAAB-2727",
        )
        await start(hass, site, entry, freezer)
        assert _stored(entry) == (54, "EG4_OFFGRID", "ceaa-0709")
        await _stop(hass, entry)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (None, (54, "EG4_OFFGRID", "old")),
        (0, (54, "EG4_OFFGRID", "old")),
        (54, (54, "EG4_OFFGRID", "old")),
        (2092, (54, "EG4_OFFGRID", None)),
    ],
)
def test_an_old_version_does_not_stay_with_a_new_code(code, expected) -> None:
    """While the live version is unknown, only the same inverter keeps its own."""
    transport = {"serial": "A", "device_type_code": code, "firmware_version": "old"}
    data = store_type_codes({"local_transports": [transport]}, {"A": (54, "Unknown")})
    item = data["local_transports"][0]
    assert (
        item["device_type_code"],
        item["inverter_family"],
        item.get("firmware_version"),
    ) == expected


@pytest.mark.parametrize("stored", [None, 54])
async def test_a_firmware_version_that_is_read_later_is_stored(
    hass, freezer, stored
) -> None:
    """The code may be stored in a session that can't read the firmware."""
    freezer.move_to(NOW)
    site = _Site([load_device("12000XP")])
    registers = site.devices[0]["holding"]
    version = {address: registers[address] for address in range(7, 11)}
    with fake_wire(site):
        entry = await build_entry(site, "modbus")
        transport = entry.data["local_transports"][0]
        del transport["firmware_version"]
        if stored is None:
            del transport["device_type_code"]
        registers.update(dict.fromkeys(version, 0))
        await start(hass, site, entry, freezer)
        assert _stored(entry) == (54, "EG4_OFFGRID", None)
        registers.update(version)
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        await _cycle(hass, freezer, entry, 2)
        assert _stored(entry) == (54, "EG4_OFFGRID", "ceaa-0709")
        await _stop(hass, entry)


@pytest.mark.parametrize("stored", [None, 54])
async def test_an_address_that_leads_to_another_inverter(hass, freezer, stored) -> None:
    """Its code is not stored, although two readings of it match."""
    freezer.move_to(NOW)
    site = _Site([load_device("12000XP")])
    with fake_wire(site):
        entry = await build_entry(site, "modbus")
        if stored is None:
            del entry.data["local_transports"][0]["device_type_code"]
        await start(hass, site, entry, freezer, refreshes=0)
        other = load_device("18KPV")
        site.devices[0]["holding"] = other["holding"]
        site.devices[0]["input"] = other["input"]
        await _cycle(hass, freezer, entry, 3)
        assert _stored(entry)[0] == stored
        await _stop(hass, entry)


@pytest.mark.parametrize("mode", ["modbus", "dongle"])
@pytest.mark.parametrize(
    ("typed", "actual", "stored"),
    [
        ("ba12345678", "BA12345678", 54),
        ("BA12345678 ", "BA12345678", 54),
        ("BA12345679", "BA12345678", None),
        ("BA12345678", "\0" * 10, None),
    ],
    ids=["lower case", "space", "wrong digit", "empty registers"],
)
async def test_a_serial_number_that_was_typed_by_hand(
    hass, freezer, caplog, mode, typed, actual, stored
) -> None:
    """If it does not match, one check and one warning, not one per refresh."""
    freezer.move_to(NOW)
    device = load_device("12000XP")
    device["serial"] = typed
    for index in range(5):
        low, high = actual[2 * index : 2 * index + 2].encode()
        device["input"][115 + index] = low | high << 8
    site = _Site([device])
    entry = _legacy_entry(mode, typed)
    with fake_wire(site):
        await start(hass, site, entry, freezer, refreshes=0)
        await _cycle(hass, freezer, entry, 2)
        reads = [item[1:] for item in site.reads].count(("holding", 19, 1))
        await _cycle(hass, freezer, entry, 3)
        assert reads == [item[1:] for item in site.reads].count(("holding", 19, 1))
        assert _stored(entry)[0] == stored
        assert caplog.text.count("its type code is not stored") == (stored is None)
        await _stop(hass, entry)


async def test_two_readings_that_keep_differing_warn_once(
    hass, freezer, caplog
) -> None:
    freezer.move_to(NOW)
    site = _Site([load_device("12000XP")])
    entry = _legacy_entry("modbus", site.devices[0]["serial"])
    site.second_reads = [54, 2092, 2092, 2092, 54]
    with fake_wire(site):
        await start(hass, site, entry, freezer, refreshes=0)
        await _cycle(hass, freezer, entry, 3)
        assert _stored(entry)[0] is None
        assert [
            record.levelname
            for record in caplog.records
            if "Type code of" in record.getMessage()
        ].count("WARNING") == 1
        await _cycle(hass, freezer, entry)
        assert _stored(entry)[0] == 54
        await _stop(hass, entry)


async def test_several_inverters_and_a_later_change(hass, freezer) -> None:
    """One save for all, no reload; a real change still reloads the entry."""
    freezer.move_to(NOW)
    site = _Site([load_device(name) for name in ("18KPV", "FlexBOSS21", "GridBOSS")])
    with fake_wire(site):
        built = await build_entry(site, "modbus")
        transports = [dict(item) for item in built.data["local_transports"]]
        for item in transports[:2]:
            del item["device_type_code"]
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={**built.data, "local_transports": transports},
            version=3,
        )
        saves = []
        entry.add_to_hass(hass)
        update = hass.config_entries.async_update_entry

        def count(changed, **kwargs):
            if "data" in kwargs:
                saves.append(kwargs["data"])
            return update(changed, **kwargs)

        hass.config_entries.async_update_entry = count
        await start(hass, site, entry, freezer, refreshes=0)
        coordinator = entry.runtime_data
        await _cycle(hass, freezer, entry, 3)
        assert [_stored(entry, index)[0] for index in range(3)] == [2092, 10284, 50]
        assert entry.data["local_transports"][2] == transports[2]
        assert len(saves) == 1
        assert entry.runtime_data is coordinator

        changed = [dict(item) for item in entry.data["local_transports"]]
        changed[0]["grid_type"] = "three_phase"
        update(entry, data={**entry.data, "local_transports": changed})
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.runtime_data is not coordinator
        assert entry.state is ConfigEntryState.LOADED
        await _cycle(hass, freezer, entry, 3)
        serial = site.devices[0]["serial"]
        entity_id = er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, f"{serial}_grid_voltage_r"
        )
        assert not hass.states.get(entity_id).attributes.get("restored")
        await _stop(hass, entry)


@pytest.mark.parametrize(
    ("device_id", "first_start", "later_starts"),
    [
        ("18KPV", "18kPV", "18kPV"),
        ("LXP-LB-BR", "18kPV", "LXP"),
        # The family picked by hand was wrong; the stored code corrects it.
        ("12000XP", "18kPV", "12000XP"),
    ],
)
async def test_device_is_not_renamed_to_unknown(
    hass, freezer, device_id: str, first_start: str, later_starts: str
) -> None:
    """These entries store no model. v3.5.1 named the device after its family."""
    site = FakeSite([load_device(device_id)])
    serial = site.devices[0]["serial"]
    freezer.move_to(NOW)
    entry = _legacy_entry("modbus", serial)

    def name() -> str:
        [device] = [
            device
            for device in dr.async_entries_for_config_entry(
                dr.async_get(hass), entry.entry_id
            )
            if (DOMAIN, serial) in device.identifiers
        ]
        return str(device.name)

    with fake_wire(site):
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert name() == f"{first_start} {serial}"
        for _ in range(2):
            await _cycle(hass, freezer, entry, 2)
            assert await hass.config_entries.async_reload(entry.entry_id)
            assert name() == f"{later_starts} {serial}"
        await _cycle(hass, freezer, entry, 2)
        assert name() == f"{later_starts} {serial}"
        await _stop(hass, entry)
