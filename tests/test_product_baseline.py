"""Every product line, on every connection type, compared with a stored snapshot.

A cleanup must leave these snapshots unchanged. After an intended change, run

    EG4_UPDATE_BASELINE=1 pytest tests/test_product_baseline.py

and review the diff of ``tests/fixtures/product_baseline/snapshots``: one line is
one entity or one control, on the connection types named at its start.
"""

from __future__ import annotations

from collections.abc import Mapping
import json
import os
import re
from typing import Any

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor.const import DOMAIN
from tests.product_baseline_harness import (
    FIXTURES,
    MODES,
    NOW,
    FakeSite,
    build_entry,
    describe_controls,
    describe_devices,
    describe_entities,
    dongle_serial,
    fake_wire,
    load_device,
    start,
)

DEVICES = (
    "18KPV",
    "12KPV",
    "FlexBOSS21",
    "FlexBOSS18",
    "12000XP",
    "12000XP-2102",
    "6000XP",
    "SNA-PRO-EU",
    "LXP-EU-12K",
    "LXP-LB-BR",
    "GEN-LB-EU",
    "LXP-3.6K",
    "UNKNOWN",
    "GridBOSS",
)
SNAPSHOTS = FIXTURES / "snapshots"
UPDATE = bool(os.environ.get("EG4_UPDATE_BASELINE"))
LOCAL_MODES = [mode for mode in MODES if mode != "cloud"]
SMART_LOAD, AC_COUPLE = 1, 2
SECTIONS = ("config", "devices", "entities", "controls")

Snapshot = dict[str, dict[str, Any]]


def _load(name: str) -> dict[str, Snapshot]:
    """Return the stored snapshot of each connection type."""
    result: dict[str, Snapshot] = {mode: {s: {} for s in SECTIONS} for mode in MODES}
    path = SNAPSHOTS / f"{name}.json"
    if path.exists():
        for section, items in json.loads(path.read_text()).items():
            for key, variants in items.items():
                for modes, value in variants.items():
                    for mode in modes.split(" "):
                        result[mode][section][key] = value
    return result


def _dump(name: str, snapshots: Mapping[str, Snapshot]) -> None:
    """Write one line per entity and value, shared by the modes that agree."""
    sections = []
    for section in SECTIONS:
        lines = []
        for key in sorted({k for mode in MODES for k in snapshots[mode][section]}):
            variants: dict[str, list[str]] = {}
            for mode in MODES:
                if key in snapshots[mode][section]:
                    text = json.dumps(snapshots[mode][section][key], ensure_ascii=False)
                    variants.setdefault(text, []).append(mode)
            shown = ",\n   ".join(
                f"{json.dumps(' '.join(modes))}: {text}"
                for text, modes in variants.items()
            )
            lines.append(f"  {json.dumps(key)}: {{\n   {shown}}}")
        sections.append(f" {json.dumps(section)}: {{\n" + ",\n".join(lines) + "\n }")
    SNAPSHOTS.mkdir(exist_ok=True)
    (SNAPSHOTS / f"{name}.json").write_text("{\n" + ",\n".join(sections) + "\n}\n")


def differences(label: str, expected: Snapshot, actual: Snapshot) -> list[str]:
    """Name each device, entity and field that moved."""
    found = []
    for section in SECTIONS:
        old, new = expected[section], actual[section]
        for key in sorted(old.keys() | new.keys()):
            where = f"{label} {section} {key}"
            if key not in new:
                found.append(f"{where}: MISSING (was {old[key]})")
            elif key not in old:
                found.append(f"{where}: NEW {new[key]}")
            else:
                for name in sorted(old[key].keys() | new[key].keys()):
                    before = old[key].get(name, "<absent>")
                    after = new[key].get(name, "<absent>")
                    if before != after:
                        found.append(f"{where}: {name}: {before!r} -> {after!r}")
    return found


async def _observe(
    hass,
    freezer,
    site: FakeSite,
    mode: str,
    *,
    entry: MockConfigEntry | None = None,
    refreshes: int = 3,
) -> Snapshot:
    freezer.move_to(NOW)
    with fake_wire(site):
        entry = entry or await build_entry(site, mode)
        running = await start(hass, site, entry, freezer, refreshes=refreshes)
        config = {
            item["serial"]: {
                key: value for key, value in item.items() if key != "serial"
            }
            for item in entry.data.get("local_transports", [])
        }
        try:
            observed = {
                "config": config,
                "devices": describe_devices(running),
                "entities": describe_entities(running),
                "controls": await describe_controls(running),
            }
        finally:
            await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done(wait_background_tasks=True)
    if site.misaddressed:
        wrong = ", ".join(sorted(set(site.misaddressed)))
        pytest.fail(f"Connected with the wrong unit ID or dongle serial: {wrong}")
    normalized: Snapshot = json.loads(json.dumps(observed))
    return normalized


def _check(name: str, mode: str, observed: Snapshot) -> None:
    stored = _load(name)
    if UPDATE:
        stored[mode] = observed
        _dump(name, stored)
        return
    moved = differences(f"{name} [{mode}]", stored[mode], observed)
    assert not moved, f"{len(moved)} change(s) from the baseline:\n" + "\n".join(moved)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("device_id", DEVICES)
async def test_product_line(hass, freezer, device_id: str, mode: str) -> None:
    """One device of each product line, alone on its station."""
    site = FakeSite([load_device(device_id)])
    _check(device_id, mode, await _observe(hass, freezer, site, mode))


def _parallel_system(*names: str) -> FakeSite:
    """Two inverters in one parallel group behind a GridBOSS."""
    devices = [load_device(name) for name in names]
    for number, device in enumerate(devices[:2], start=1):
        # Input 113: role in bits 0-1, phase in bits 2-3, position from bit 8.
        device["input"][113] = number | number << 8
    return FakeSite(devices, group="A")


@pytest.mark.parametrize("mode", MODES)
async def test_parallel_system(hass, freezer, mode: str) -> None:
    """All three devices on the same kind of connection."""
    site = _parallel_system("FlexBOSS21", "FlexBOSS18", "GridBOSS")
    _check("system", mode, await _observe(hass, freezer, site, mode))


async def test_parallel_system_with_mixed_connections(hass, freezer) -> None:
    """Both inverters on Modbus TCP and the GridBOSS on a WiFi dongle."""
    site = _parallel_system("18KPV", "FlexBOSS21", "GridBOSS")
    kinds = ("modbus_tcp", "modbus_tcp", "wifi_dongle")
    freezer.move_to(NOW)
    with fake_wire(site):
        entry = await build_entry(site, "hybrid", kinds=kinds)
    stored = [item["transport_type"] for item in entry.data["local_transports"]]
    assert stored == list(kinds)
    observed = await _observe(hass, freezer, site, "hybrid", entry=entry)
    _check("system-mixed", "hybrid", observed)


# -- entries and devices that take another path ------------------------------


def _legacy_entry(mode: str, serial: str) -> MockConfigEntry:
    """A version 1 local entry: one device, its family picked by hand."""
    data = {"inverter_serial": serial, "inverter_family": "EG4_HYBRID"}
    if mode == "modbus":
        data |= {"modbus_host": "192.0.2.1", "modbus_port": 502, "modbus_unit_id": 1}
    else:
        data |= {
            "dongle_host": "192.0.2.1",
            "dongle_port": 8000,
            "dongle_serial": "BASELINE01",
        }
    return MockConfigEntry(
        domain=DOMAIN, data={"connection_type": mode, **data}, version=1
    )


@pytest.mark.parametrize("mode", ["modbus", "dongle"])
@pytest.mark.parametrize("device_id", ["18KPV", "12000XP"])
async def test_migrated_version_1_entry(hass, freezer, device_id: str, mode: str):
    """The hand-picked family is right for the 18KPV and wrong for the 12000XP."""
    site = FakeSite([load_device(device_id)])
    entry = _legacy_entry(mode, site.devices[0]["serial"])
    observed = await _observe(hass, freezer, site, mode, entry=entry)
    assert entry.version == 3
    _check(f"migrated-{device_id}", mode, observed)


@pytest.mark.parametrize("mode", ["modbus", "dongle"])
async def test_legacy_lxp_lv_entry_without_model(hass, freezer, mode: str) -> None:
    """An entry that stores an old family name and no model or type code."""
    site = FakeSite([load_device("LXP-LB-BR")])
    freezer.move_to(NOW)
    with fake_wire(site):
        entry = await build_entry(site, mode)
    stored = dict(entry.data["local_transports"][0], inverter_family="LXP_LV")
    for key in ("model", "device_type_code"):
        stored.pop(key, None)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**entry.data, "local_transports": [stored]},
        version=3,
    )
    observed = await _observe(hass, freezer, site, mode, entry=entry)
    _check("legacy-LXP_LV", mode, observed)


@pytest.mark.parametrize("mode", ["modbus", "dongle"])
async def test_unknown_type_code_before_its_first_read(hass, freezer, mode: str):
    """What exists while only the config entry is known."""
    site = FakeSite([load_device("UNKNOWN")])
    observed = await _observe(hass, freezer, site, mode, refreshes=0)
    _check("UNKNOWN-first-refresh", mode, observed)


@pytest.mark.parametrize("mode", MODES)
async def test_18kpv_that_reports_type_44(hass, freezer, mode: str) -> None:
    """An 18KPV with FAAB-27 firmware and Luxpower's type code (#728, #798)."""
    device = load_device("18KPV")
    device["type_code"] = device["holding"][19] = 44
    for _, _, values in device["portal"]:
        if "HOLD_DEVICE_TYPE_CODE" in values:
            values["HOLD_DEVICE_TYPE_CODE"] = "44"
    observed = await _observe(hass, freezer, FakeSite([device]), mode)
    _check("18KPV-type-44", mode, observed)


def _gridboss_with_ports(*modes: int) -> dict[str, Any]:
    """Synthetic: the recorded GridBOSS has no port in use, so no port options."""
    device = load_device("GridBOSS")
    device["holding"][20] = sum(m << 2 * port for port, m in enumerate(modes))
    # Smart Load and Shedding on for each port, so their options are available.
    device["holding"][229] = 0xFFFF
    return device


@pytest.mark.parametrize("mode", LOCAL_MODES)
@pytest.mark.parametrize(
    ("name", "modes"),
    [
        ("GridBOSS-ports", (SMART_LOAD, AC_COUPLE, SMART_LOAD, AC_COUPLE)),
        ("GridBOSS-ports-swapped", (AC_COUPLE, SMART_LOAD, AC_COUPLE, SMART_LOAD)),
    ],
)
async def test_gridboss_with_ports_in_use(
    hass, freezer, name: str, modes: tuple[int, ...], mode: str
) -> None:
    """Between them, the two show every port in both modes."""
    site = FakeSite([_gridboss_with_ports(*modes)])
    _check(name, mode, await _observe(hass, freezer, site, mode))


@pytest.mark.parametrize("mode", LOCAL_MODES)
async def test_gridboss_ports_with_voltage_control(hass, freezer, mode: str) -> None:
    """The port voltages replace the port SOC settings when these options say so."""
    site = FakeSite(
        [_gridboss_with_ports(SMART_LOAD, AC_COUPLE, SMART_LOAD, AC_COUPLE)]
    )
    freezer.move_to(NOW)
    with fake_wire(site):
        options = {
            "charge_control_mode": "voltage",
            "discharge_control_mode": "voltage",
        }
        entry = await build_entry(site, mode, options)
    observed = await _observe(hass, freezer, site, mode, entry=entry)
    _check("GridBOSS-ports-voltage", mode, observed)


@pytest.mark.parametrize("mode", LOCAL_MODES)
@pytest.mark.parametrize(
    ("name", "device_id", "charging"),
    [
        ("6000XP-ccaa-1515", "6000XP", {}),
        ("6000XP-ccaa-1515-charging", "6000XP", {234: 30}),
        ("18KPV-charging", "18KPV", {233: 1, 234: 30}),
        ("LXP-EU-12K-charging", "LXP-EU-12K", {233: 1, 234: 30}),
    ],
)
async def test_quick_charge(
    hass, freezer, name: str, device_id: str, charging: dict[int, int], mode: str
) -> None:
    """Local quick charge: the one 6000XP firmware that has it, and while it runs."""
    device = load_device(device_id)
    device["holding"].update(charging)
    device["api"]["runtime"]["hasUnclosedQuickChargeTask"] = bool(charging)
    if device_id == "6000XP":
        # Synthetic: the 6000XP of #745 has firmware ccaa-1515.
        device["holding"].update({9: 0x1500, 10: 0x0A15})
        device["api"]["runtime"]["fwCode"] = "ccaa-1E1515"
    observed = await _observe(hass, freezer, FakeSite([device]), mode)
    for section in ("entities", "controls"):
        observed[section] = {
            key: value for key, value in observed[section].items() if "quick" in key
        }
    _check(f"quick-charge-{name}", mode, observed)


@pytest.mark.parametrize("mode", LOCAL_MODES)
@pytest.mark.parametrize("device_id", ["18KPV", "12000XP", "LXP-EU-12K", "GridBOSS"])
async def test_controls_while_local_writes_fail(
    hass, freezer, device_id: str, mode: str
) -> None:
    """Which controls then use the portal, and which report the failure."""
    if device_id == "GridBOSS":
        device = _gridboss_with_ports(SMART_LOAD, AC_COUPLE, SMART_LOAD, AC_COUPLE)
    else:
        device = load_device(device_id)
    site = FakeSite([device], local_writes_fail=True)
    observed = await _observe(hass, freezer, site, mode)
    only_controls: Snapshot = {section: {} for section in SECTIONS}
    only_controls["controls"] = observed["controls"]
    _check(f"failing-local-writes-{device_id}", mode, only_controls)


# -- the stored files --------------------------------------------------------


def _controls(name: str, serial: str) -> dict[str, set[str]]:
    """Return what each control of one device writes, on any connection type."""
    found: dict[str, set[str]] = {}
    for snapshot in _load(name).values():
        for key, outcomes in snapshot["controls"].items():
            if key.split("|")[1].startswith(serial):
                found.setdefault(key.replace(serial, ""), set()).update(
                    outcomes.values()
                )
    return found


@pytest.mark.parametrize("device_id", [d for d in DEVICES if d != "GridBOSS"])
def test_gridboss_and_inverters_share_no_control(device_id: str) -> None:
    gridboss = _controls("GridBOSS-ports", load_device("GridBOSS")["serial"])
    inverter = _controls(device_id, load_device(device_id)["serial"])
    assert gridboss and inverter
    assert gridboss.keys() & inverter.keys() <= {"button|_refresh_data"}


@pytest.mark.parametrize(
    ("snapshot", "names"),
    [
        ("system", ("FlexBOSS21", "FlexBOSS18", "GridBOSS")),
        ("system-mixed", ("18KPV", "FlexBOSS21", "GridBOSS")),
    ],
)
def test_parallel_system_writes_only_to_the_controlled_device(
    snapshot: str, names: tuple[str, ...]
) -> None:
    for name in names:
        serial = load_device(name)["serial"]
        controls = _controls(snapshot, serial)
        assert controls, name
        for key, outcomes in controls.items():
            for outcome in outcomes:
                if not outcome.startswith(("no write", "refused")):
                    targets = {part.split(" ")[0] for part in outcome.split("; ")}
                    assert targets == {serial}, f"{name} {key}: {outcome}"


def _spelled(words: Mapping[int, int], first: int) -> str:
    """Return the ten characters that five registers hold."""
    text = b"".join(
        words.get(address, 0).to_bytes(2, "little")
        for address in range(first, first + 5)
    )
    return text.strip(b"\0").decode("latin-1")


def test_fixtures_hold_only_made_up_identifiers() -> None:
    """Captures come from users' devices; their identifiers do not belong here."""
    serials = {load_device(name)["serial"] for name in DEVICES}
    dongles = {dongle_serial(number) for number in (1, 2, 3)}
    # Ten characters with a digit, like a serial number, but not one.
    other = {"FLEXBOSS18", "FLEXBOSS21", "TRADIATOR1", "TRADIATOR2", "0X400900C0"}
    for path in sorted(FIXTURES.rglob("*.json")):
        text = path.read_text()
        words = re.findall(r"(?<![0-9A-Za-z])[0-9A-Za-z]{10}(?![0-9A-Za-z])", text)
        found = {word.upper() for word in words if re.search(r"\d", word)}
        assert found <= serials | dongles | other, path
        hosts = re.findall(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])", text)
        assert all(host.startswith("192.0.2.") for host in hosts), path
        assert "@" not in text.replace("baseline@example.com", ""), path
        for key in ("plantName", "username", "realName"):
            names = re.findall(rf'"{key}": "([^"]*)"', text)
            assert {name.lower() for name in names} <= {"", "baseline"}, path
    for name in DEVICES:
        device = load_device(name)
        assert device["serial"] == _spelled(device["holding"], 2), name
        assert _spelled(device["input"], 115) in (device["serial"], ""), name
