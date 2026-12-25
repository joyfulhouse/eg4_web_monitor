"""A 12000XP has two PV inputs, so it gets no PV3 sensors (#821)."""

from homeassistant.helpers import entity_registry as er, issue_registry as ir
from pylxpweb.exceptions import LuxpowerAPIError
from pylxpweb.transports.exceptions import TransportReadError
import pytest

from custom_components.eg4_web_monitor import repair_registry
from custom_components.eg4_web_monitor.const import DOMAIN, PV3_SENSORS
from custom_components.eg4_web_monitor.utils import (
    apply_firmware_rules,
    has_two_pv_inputs,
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
        # Not read (yet).
        (0, "ceaa-0709", None),
        (None, "ceaa-0709", None),
    ],
)
def test_which_inverters_have_two_inputs(code, firmware, expected) -> None:
    assert has_two_pv_inputs({"device_type_code": code}, firmware) is expected


def test_only_a_complete_reading_changes_the_answer() -> None:
    answers = stored_firmware_answers(
        [
            {"serial": "A", "device_type_code": 54, "firmware_version": "ceaa-0709"},
            {"serial": "B", "device_type_code": 54, "firmware_version": "Unknown"},
            {"serial": "C", "firmware_version": "ceaa-0709"},
        ]
    )
    assert {
        serial: known["two_pv_inputs"]
        for serial, known in answers.items()
        if "two_pv_inputs" in known
    } == {"A": True}
    for code, firmware, count in (
        (54, "Unknown", 2),
        (0, "ceaa-0709", 2),
        (0, "Unknown", 2),
        (38, "Unknown", 2),
        (54, "ccaa-1515", 3),
        (54, "Unknown", 3),
        (54, "ceaa-0709", 2),
    ):
        features = {"device_type_code": code, "pv_string_count": 3}
        apply_firmware_rules(answers, "A", features, firmware)
        assert features["pv_string_count"] == count, (code, firmware)


class _FailingSite(FakeSite):
    """The first ``left`` requests that match ``fails`` get no answer."""

    fails = staticmethod(lambda *request: False)
    left = 0

    def _fail(self, *request) -> bool:
        if not self.left or not self.fails(*request):
            return False
        self.left -= 1
        return True

    def read(self, host, space, address, count):
        if self._fail(space, address, count):
            raise TransportReadError("No answer")
        return super().read(host, space, address, count)

    def request(self, endpoint, data):
        if self._fail(endpoint):
            raise LuxpowerAPIError("No answer")
        return super().request(endpoint, data)


def _firmware_read(*request) -> bool:
    return request == ("holding", 7, 4)


def _type_code_read(*request) -> bool:
    return request[0] == "holding" and request[1] <= 19 < request[1] + request[2]


def _portal_runtime(*request) -> bool:
    return request[0].endswith("getInverterRuntime")


@pytest.mark.parametrize("existing", [True, False])
@pytest.mark.parametrize(
    ("mode", "fails", "left"),
    [
        ("dongle", _firmware_read, 1),
        ("modbus", _firmware_read, 20),
        ("modbus", _type_code_read, 3),
        ("hybrid", _portal_runtime, 2),
        ("hybrid", _portal_runtime, 6),
    ],
)
async def test_failed_reads_do_not_bring_pv3_back(
    hass, freezer, mode, fails, left, existing
) -> None:
    """The entry knows the model, so no cycle after a failure may forget it."""
    freezer.move_to(NOW)
    site = _FailingSite([load_device("12000XP")])
    serial = site.devices[0]["serial"]
    with fake_wire(site):
        entry = await build_entry(site, mode)
        entry.add_to_hass(hass)
        if existing:
            for key in PV3_SENSORS:
                er.async_get(hass).async_get_or_create(
                    "sensor", DOMAIN, f"{serial}_{key}", config_entry=entry
                )
        site.fails, site.left = fails, left
        await start(hass, site, entry, freezer, refreshes=0)
        for cycle in range(5):
            assert _pv3(hass, entry) == set(), cycle
            notice = ir.async_get(hass).async_get_issue(
                DOMAIN,
                repair_registry.repair_issue_id(hass, f"pv3_sensors_removed_{serial}"),
            )
            assert (notice is not None) is existing, cycle
            freezer.tick(BETWEEN_REFRESHES)
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done(wait_background_tasks=True)
        assert site.left < left
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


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


async def _cycles(hass, freezer, entry, count: int) -> None:
    for _ in range(count):
        freezer.tick(BETWEEN_REFRESHES)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize("mode", ["modbus", "dongle"])
@pytest.mark.parametrize("stored", [None, 0])
async def test_without_a_stored_type_code_pv3_goes_once(
    hass, freezer, mode, stored
) -> None:
    """The first start creates PV3 again. After it, the entry knows the model."""
    freezer.move_to(NOW)
    site = _FailingSite([load_device("12000XP")])
    serial = site.devices[0]["serial"]
    with fake_wire(site):
        entry = await build_entry(site, mode)
        transport = entry.data["local_transports"][0]
        for key in ("device_type_code", "firmware_version", "inverter_family"):
            del transport[key]
        if stored is not None:
            transport |= {"device_type_code": stored, "inverter_family": "EG4_HYBRID"}
        await start(hass, site, entry, freezer, refreshes=0)
        assert _pv3(hass, entry) == PV3_SENSORS
        issue = repair_registry.repair_issue_id(hass, f"pv3_sensors_removed_{serial}")
        await _cycles(hass, freezer, entry, 2)
        assert _pv3(hass, entry) == set()
        notice = ir.async_get(hass).async_get_issue(DOMAIN, issue)
        assert notice.translation_placeholders["model"] == "12000XP"
        ir.async_delete_issue(hass, DOMAIN, issue)

        # Also when neither the code nor the firmware version can be read then.
        for fails in (None, _type_code_read, _firmware_read):
            site.fails, site.left = fails, 20 if fails else 0
            await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done(wait_background_tasks=True)
            assert _pv3(hass, entry) == set()
            await _cycles(hass, freezer, entry, 3)
            assert _pv3(hass, entry) == set()
            assert not ir.async_get(hass).async_get_issue(DOMAIN, issue)
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize("mode", ["modbus", "dongle"])
@pytest.mark.parametrize(
    "actual", ["BA12345679", "\0" * 10], ids=["wrong digit", "empty registers"]
)
async def test_pv3_stays_away_when_the_type_code_cannot_be_stored(
    hass, freezer, mode, actual
) -> None:
    """The code of an inverter with another serial number is never stored."""
    freezer.move_to(NOW)
    device = load_device("12000XP")
    serial = device["serial"]
    assert serial != actual
    for index in range(5):
        low, high = actual[2 * index : 2 * index + 2].encode()
        # The library falls back to H2-H6 if the first five are empty.
        device["input"][115 + index] = device["holding"][2 + index] = low | high << 8
    site = FakeSite([device])
    with fake_wire(site):
        entry = await build_entry(site, mode)
        transport = entry.data["local_transports"][0]
        for key in ("device_type_code", "firmware_version", "inverter_family"):
            del transport[key]
        await start(hass, site, entry, freezer, refreshes=0)
        assert _pv3(hass, entry) == PV3_SENSORS
        issue = repair_registry.repair_issue_id(hass, f"pv3_sensors_removed_{serial}")
        await _cycles(hass, freezer, entry, 2)
        assert _pv3(hass, entry) == set()
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue)
        ir.async_delete_issue(hass, DOMAIN, issue)
        for _ in range(3):
            await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done(wait_background_tasks=True)
            assert _pv3(hass, entry) == set()
            await _cycles(hass, freezer, entry, 2)
            assert _pv3(hass, entry) == set()
            assert not ir.async_get(hass).async_get_issue(DOMAIN, issue)
        assert "device_type_code" not in entry.data["local_transports"][0]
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
