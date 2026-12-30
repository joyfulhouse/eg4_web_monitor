"""A battery that now reports through another inverter gets a notice (#836)."""

from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace

from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from pytest_homeassistant.common import MockConfigEntry
from pylxpweb.exceptions import LuxpowerAPIError
from pylxpweb.registers import BATTERY_BASE_ADDRESS, BATTERY_REGISTER_COUNT
from pylxpweb.registers.battery import BATTERY_REGISTERS
from pylxpweb.transports.exceptions import TransportReadError
import pytest

from custom_components.eg4_web_monitor import repair_registry
from custom_components.eg4_web_monitor.battery_moves import (
    CONFIRMING_READS,
    async_check_moved_batteries,
)
from custom_components.eg4_web_monitor.const import DOMAIN
from tests.product_baseline_harness import (
    NOW,
    FakeSite,
    build_entry,
    fake_wire,
    load_device,
    start,
)

STAYS_OLD, STAYS_NEW, MOVES = "BAT0000001", "BAT0000002", "BAT0000003"
# Longer than the library's cache of a cloud battery read.
BETWEEN_READS = timedelta(minutes=6)


class _Site(FakeSite):
    """Two inverters whose batteries have serial numbers."""

    def __init__(self) -> None:
        super().__init__([load_device("18KPV"), load_device("FlexBOSS21")])
        self.row = deepcopy(self.devices[0]["api"]["battery"]["batteryArray"][0])
        self.failing: set[str] = set()
        self.old, self.new = (device["serial"] for device in self.devices)
        self.connect({self.old: [STAYS_OLD, MOVES], self.new: [STAYS_NEW]})

    def connect(self, batteries: dict[str, list[str]]) -> None:
        for device in self.devices:
            serials = batteries[device["serial"]]
            device["api"]["battery"]["batteryArray"] = [
                self.row
                | {
                    "batteryKey": f"{device['serial']}_{battery}",
                    "batterySn": battery,
                    "batIndex": index,
                }
                for index, battery in enumerate(serials)
            ]
            device["api"]["battery"]["totalNumber"] = len(serials)
            words = device["input"]
            words[96] = len(serials)
            for address in [item for item in words if item >= BATTERY_BASE_ADDRESS]:
                del words[address]
            for slot, battery in enumerate(serials):
                self._fill_slot(words, slot, battery)

    @staticmethod
    def _fill_slot(words: dict[int, int], slot: int, battery: str) -> None:
        base = BATTERY_BASE_ADDRESS + slot * BATTERY_REGISTER_COUNT
        offsets = {item.canonical_name: item.offset for item in BATTERY_REGISTERS}
        words[base] = 0xC003
        words[base + offsets["battery_voltage"]] = 5350
        words[base + offsets["battery_soc"]] = 80 | 100 << 8
        for index in range(0, len(battery), 2):
            low, high = battery[index : index + 2].encode()
            words[base + offsets["battery_serial_number"] + index // 2] = (
                low | high << 8
            )

    def read(self, host, space, address, count):
        if self.by_host(host)["serial"] in self.failing:
            raise TransportReadError("No answer")
        return super().read(host, space, address, count)

    def request(self, endpoint, data):
        if (
            endpoint.endswith("getBatteryInfo")
            and data.get("serialNum") in self.failing
        ):
            raise LuxpowerAPIError("No answer")
        return super().request(endpoint, data)


def _issue(hass, inverter: str, battery: str = MOVES) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(
        DOMAIN,
        repair_registry.repair_issue_id(hass, f"battery_moved_{inverter}-{battery}"),
    )


def _all_issues(hass) -> list[ir.IssueEntry]:
    return [
        issue
        for issue in ir.async_get(hass).issues.values()
        if issue.translation_key == "battery_moved"
    ]


def _device(hass, entry, key: str) -> dr.DeviceEntry | None:
    return dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, key), entry.entry_id
    )


def _registered(hass, entry) -> tuple[set[str], set[str]]:
    """Every device and entity of the entry."""
    return (
        {
            device.id
            for device in dr.async_entries_for_config_entry(
                dr.async_get(hass), entry.entry_id
            )
        },
        {
            item.entity_id
            for item in er.async_entries_for_config_entry(
                er.async_get(hass), entry.entry_id
            )
        },
    )


async def _reads(hass, freezer, entry, count: int) -> None:
    for _ in range(count):
        freezer.tick(BETWEEN_READS)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)


async def _restart(hass, entry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.fixture(params=["cloud", "modbus", "dongle", "hybrid"])
def mode(request) -> str:
    return request.param


@pytest.fixture
async def moved(hass, freezer, mode):
    """An entry that knew MOVES under the old inverter, after the move."""
    freezer.move_to(NOW)
    site = _Site()
    with fake_wire(site):
        entry = await build_entry(site, mode)
        await start(hass, site, entry, freezer)
        before = _registered(hass, entry)
        for inverter, battery in (
            (site.old, STAYS_OLD),
            (site.old, MOVES),
            (site.new, STAYS_NEW),
        ):
            assert _device(hass, entry, f"{inverter}-{battery}")
        assert not _all_issues(hass)
        site.connect({site.old: [STAYS_OLD], site.new: [STAYS_NEW, MOVES]})
        yield site, entry, before
        if hass.config_entries.async_get_entry(entry.entry_id):
            await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


async def test_both_sets_stay_and_a_notice_names_them(hass, freezer, moved) -> None:
    site, entry, (devices, entities) = moved
    await _restart(hass, entry)
    await _reads(hass, freezer, entry, CONFIRMING_READS + 3)

    [issue] = _all_issues(hass)
    assert issue == _issue(hass, site.old)
    assert issue.translation_placeholders == {
        "battery": MOVES,
        "old_inverter": site.old,
        "new_inverter": site.new,
    }
    now_devices, now_entities = _registered(hass, entry)
    assert devices < now_devices
    assert entities < now_entities
    assert _device(hass, entry, f"{site.new}-{MOVES}")


async def test_a_single_read_is_not_enough(hass, freezer, moved) -> None:
    _, entry, _ = moved
    await _restart(hass, entry)
    await _reads(hass, freezer, entry, 2)
    assert not _all_issues(hass)


async def test_failed_reads_of_the_old_inverter_do_not_count(
    hass, freezer, moved, mode
) -> None:
    """It can't say that the battery is gone as long as it doesn't answer."""
    site, entry, _ = moved
    site.failing = {site.old}
    await _restart(hass, entry)
    await _reads(hass, freezer, entry, CONFIRMING_READS + 5)
    assert not _all_issues(hass)

    if mode == "dongle":
        return  # The simulated dongle doesn't answer the probe of a down link.
    site.failing = set()
    await _reads(hass, freezer, entry, CONFIRMING_READS + 3)
    assert _issue(hass, site.old)


async def test_a_battery_that_both_report_has_not_moved(hass, freezer, moved) -> None:
    site, entry, _ = moved
    site.connect({site.old: [STAYS_OLD, MOVES], site.new: [STAYS_NEW, MOVES]})
    await _restart(hass, entry)
    await _reads(hass, freezer, entry, CONFIRMING_READS + 3)
    assert not _all_issues(hass)


async def test_the_notice_goes_when_the_old_inverter_reports_it_again(
    hass, freezer, moved
) -> None:
    site, entry, _ = moved
    await _restart(hass, entry)
    await _reads(hass, freezer, entry, CONFIRMING_READS + 3)
    assert _issue(hass, site.old)

    site.connect({site.old: [STAYS_OLD, MOVES], site.new: [STAYS_NEW]})
    await _reads(hass, freezer, entry, 3)
    assert not _all_issues(hass)


async def test_a_battery_that_moves_back_leaves_one_notice(
    hass, freezer, moved
) -> None:
    """Also when a restart hides that the old inverter reports it again."""
    site, entry, _ = moved
    await _restart(hass, entry)
    await _reads(hass, freezer, entry, CONFIRMING_READS + 3)
    assert _issue(hass, site.old)

    site.connect({site.old: [STAYS_OLD, MOVES], site.new: [STAYS_NEW]})
    await _restart(hass, entry)
    await _reads(hass, freezer, entry, CONFIRMING_READS + 3)
    assert _all_issues(hass) == [_issue(hass, site.new)]


async def test_a_move_while_home_assistant_runs(hass, freezer, moved) -> None:
    """The last values under the old inverter are kept for up to 6 hours."""
    site, entry, _ = moved
    await _reads(hass, freezer, entry, 30)
    assert not _all_issues(hass)
    await _reads(hass, freezer, entry, 40)
    assert _issue(hass, site.old)


async def test_hybrid_new_battery_appears_at_one_minute_cadence_without_restart(
    hass, freezer
) -> None:
    """A battery connected or moved onto a hybrid inverter appears without a reload (#885)."""
    freezer.move_to(NOW)
    site = _Site()
    with fake_wire(site):
        entry = await build_entry(site, "hybrid")
        await start(hass, site, entry, freezer)
        assert not _device(hass, entry, f"{site.new}-{MOVES}")
        site.connect({site.old: [STAYS_OLD], site.new: [STAYS_NEW, MOVES]})
        for _ in range(10):
            freezer.tick(timedelta(minutes=1))
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done(wait_background_tasks=True)
            if _device(hass, entry, f"{site.new}-{MOVES}"):
                break
        assert _device(hass, entry, f"{site.new}-{MOVES}")
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize("restart", [True, False])
async def test_an_old_inverter_without_any_battery(
    hass, freezer, moved, restart
) -> None:
    """On cloud entries, this needs pylxpweb 0.11.0 (pylxpweb#505).

    Before, the last cloud batteries stayed while HA ran, and after a restart an
    inverter without batteries was not asked for them again.
    """
    site, entry, _ = moved
    site.by_serial(site.old)["api"]["runtime"]["batParallelNum"] = "0"
    site.connect({site.old: [], site.new: [STAYS_NEW, STAYS_OLD, MOVES]})
    if restart:
        await _restart(hass, entry)
    await _reads(hass, freezer, entry, 2 * CONFIRMING_READS if restart else 75)
    assert _issue(hass, site.old)
    assert _issue(hass, site.old, STAYS_OLD)


@pytest.mark.parametrize("removed", ["inverter", "entry"])
async def test_the_notice_goes_with_the_inverter_or_the_entry(
    hass, freezer, moved, mode, removed
) -> None:
    site, entry, _ = moved
    await _restart(hass, entry)
    await _reads(hass, freezer, entry, CONFIRMING_READS + 3)
    assert _issue(hass, site.old)
    if removed == "entry":
        await hass.config_entries.async_remove(entry.entry_id)
    else:
        # What is left of an inverter that was taken out of the entry.
        device = _device(hass, entry, f"{site.old}-{MOVES}")
        dr.async_get(hass).async_remove_device(device.id)
        coordinator = entry.runtime_data
        data = coordinator.data["devices"]
        async_check_moved_batteries(
            coordinator, {"devices": {site.new: data[site.new]}}
        )
    await hass.async_block_till_done()
    assert not _all_issues(hass)


async def test_the_notice_goes_with_the_old_device(hass, freezer, moved) -> None:
    site, entry, _ = moved
    await _restart(hass, entry)
    await _reads(hass, freezer, entry, CONFIRMING_READS + 3)
    device = _device(hass, entry, f"{site.old}-{MOVES}")
    dr.async_get(hass).async_remove_device(device.id)
    await _reads(hass, freezer, entry, 1)
    assert not _all_issues(hass)


class _Fake:
    """A coordinator with inverters A, B and C, whose reads the test controls."""

    def __init__(self, hass, *batteries: str) -> None:
        self.hass = hass
        self.entry = MockConfigEntry(domain=DOMAIN)
        self.entry.add_to_hass(hass)
        self.battery_moves: dict = {}
        self.down: set[str] = set()
        now = datetime.now()
        self.read = dict.fromkeys("ABC", now)
        self.seen = dict.fromkeys("ABC", now)
        for inverter in "ABC":
            for battery in batteries:
                dr.async_get(hass).async_get_or_create(
                    config_entry_id=self.entry.entry_id,
                    identifiers={(DOMAIN, f"{inverter}-{battery}")},
                )

    def get_inverter_object(self, serial):
        return SimpleNamespace(_battery_cache_time=self.read[serial])

    def is_transport_link_down(self, serial) -> bool:
        return serial in self.down

    def check(self, *, reads: str = "ABC", times: int = 1, **batteries: str) -> None:
        """Refresh ``times`` times; only the inverters in ``reads`` answer."""
        for _ in range(times):
            for inverter in reads:
                self.read[inverter] += timedelta(seconds=30)
                self.seen[inverter] += timedelta(seconds=30)
            devices = {
                inverter: {
                    "type": "inverter",
                    "batteries": {
                        f"{inverter}-{name}": {"battery_last_seen": self.seen[inverter]}
                        for name in batteries.get(inverter, "").split()
                    },
                }
                for inverter in "ABC"
            }
            async_check_moved_batteries(self, {"devices": devices})


@pytest.fixture
async def repairs(hass):
    await repair_registry.async_initialize(hass)


@pytest.mark.usefixtures("repairs")
async def test_only_reads_of_both_inverters_count(hass) -> None:
    fake = _Fake(hass, MOVES)
    # C has a device too, but doesn't answer, so only A can lose the battery.
    fake.down = {"C"}
    fake.check(B=MOVES)
    fake.check(B=MOVES, reads="A", times=9)  # B's values are carried forward.
    # One answer of each since the first check, so this counts once, not nine times.
    fake.check(B=MOVES, reads="B", times=9)
    fake.check(B=MOVES, times=CONFIRMING_READS - 3)
    assert not _all_issues(hass)
    fake.check(B=MOVES)
    assert _all_issues(hass) == [_issue(hass, "A")]


@pytest.mark.usefixtures("repairs")
@pytest.mark.parametrize("down", ["AC", "B"])
async def test_a_down_inverter_never_counts(hass, down) -> None:
    """Neither the old nor the new one, even if its last read looks new."""
    fake = _Fake(hass, MOVES)
    fake.down = set(down)
    fake.check(B=MOVES, times=CONFIRMING_READS + 5)
    assert not _all_issues(hass)


@pytest.mark.usefixtures("repairs")
async def test_the_reads_have_to_agree_on_the_inverter(hass) -> None:
    fake = _Fake(hass, MOVES)
    fake.check(B=MOVES, times=CONFIRMING_READS - 1)
    fake.check(C=MOVES, times=CONFIRMING_READS - 1)
    assert not _all_issues(hass)
    fake.check(C=MOVES)
    issue = _issue(hass, "A")
    assert issue.translation_placeholders["new_inverter"] == "C"


@pytest.mark.usefixtures("repairs")
async def test_a_return_starts_the_count_again(hass) -> None:
    fake = _Fake(hass, MOVES)
    fake.check(B=MOVES, times=CONFIRMING_READS - 1)
    fake.check(A=MOVES, B=MOVES)
    fake.check(B=MOVES, times=CONFIRMING_READS - 1)
    assert not _issue(hass, "A")


@pytest.mark.usefixtures("repairs")
async def test_no_notice_without_a_device_under_another_inverter(hass) -> None:
    """Checked after each read, because the next one would withdraw it."""
    fake = _Fake(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=fake.entry.entry_id,
        identifiers={(DOMAIN, f"B-{MOVES}")},
    )
    for _ in range(CONFIRMING_READS + 2):
        fake.check(B=MOVES)
        assert not _all_issues(hass)


@pytest.mark.usefixtures("repairs")
async def test_a_second_move_gets_a_notice_again(hass) -> None:
    """Also if no read ever found the battery under both inverters."""
    fake = _Fake(hass, MOVES)
    fake.check(B=MOVES, times=CONFIRMING_READS + 1)
    assert _issue(hass, "A")
    fake.check(A=MOVES)
    assert not _issue(hass, "A")
    fake.check(B=MOVES, times=CONFIRMING_READS - 1)
    assert not _issue(hass, "A")
    fake.check(B=MOVES)
    assert _issue(hass, "A")


@pytest.mark.usefixtures("repairs")
async def test_the_notice_goes_with_the_new_device(hass) -> None:
    fake = _Fake(hass, MOVES)
    fake.check(B=MOVES, times=CONFIRMING_READS)
    assert _issue(hass, "A")
    device = _device(hass, fake.entry, f"B-{MOVES}")
    dr.async_get(hass).async_remove_device(device.id)
    fake.check()
    assert not _all_issues(hass)


@pytest.mark.usefixtures("repairs")
@pytest.mark.parametrize("name", ["03", "Battery-1"])
async def test_a_position_is_not_a_serial_number(hass, name) -> None:
    """The third battery of one inverter is not the third one of another."""
    fake = _Fake(hass, name)
    fake.check(B=name, times=CONFIRMING_READS + 5)
    assert not _all_issues(hass)
