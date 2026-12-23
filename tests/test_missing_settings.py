"""A setting that the portal's answer lacks is not shown as a real value (#833).

pylxpweb used to report 0, off or 10 % for it.
"""

from typing import Any

from homeassistant.helpers import entity_registry as er
import pytest

from tests.product_baseline_harness import (
    BETWEEN_REFRESHES,
    NOW,
    FakeSite,
    build_entry,
    fake_wire,
    load_device,
    start,
)

# Entity: platform, portal name, state in the cloud, state in a hybrid entry.
# The portal and the registers of this 18KPV were recorded at different times.
SETTINGS = {
    "battery_backup": ("switch", "FUNC_EPS_EN", "on", "on"),
    "ac_charge_power": ("number", "HOLD_AC_CHARGE_POWER_CMD", "12.0", "12.0"),
    "pv_charge_power": ("number", "HOLD_FORCED_CHG_POWER_CMD", "12", "12"),
    "battery_charge_current": ("number", "HOLD_LEAD_ACID_CHARGE_RATE", "250", "125"),
    "battery_discharge_current": (
        "number",
        "HOLD_LEAD_ACID_DISCHARGE_RATE",
        "250",
        "250",
    ),
    "on_grid_soc_cutoff": ("number", "HOLD_DISCHG_CUT_OFF_SOC_EOD", "20", "60"),
    "off_grid_soc_cutoff": ("number", "HOLD_SOC_LOW_LIMIT_EPS_DISCHG", "20", "10"),
}
RECORDED = {key: cloud for key, (_, _, cloud, _) in SETTINGS.items()}
FROM_REGISTERS = {key: local for key, (_, _, _, local) in SETTINGS.items()}
UNKNOWN = dict.fromkeys(SETTINGS, "unknown")
ZERO = {
    **dict.fromkeys(SETTINGS, "0"),
    "ac_charge_power": "0.0",
    "battery_backup": "off",
}


def _change_portal(site: FakeSite, change: Any) -> None:
    names = {name for _, name, _, _ in SETTINGS.values()}
    for _, _, values in site.devices[0]["portal"]:
        for name in names & values.keys():
            change(values, name)


def _remove(values: dict[str, Any], name: str) -> None:
    del values[name]


def _zero(values: dict[str, Any], name: str) -> None:
    values[name] = 0 if name == "FUNC_EPS_EN" else "0"


def _zero_or_false(values: dict[str, Any], name: str) -> None:
    values[name] = False if name == "FUNC_EPS_EN" else "0"


def _states(hass, entry, serial: str) -> dict[str, str]:
    entities = {
        (item.domain, item.unique_id): item.entity_id
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }
    return {
        key: hass.states.get(entities[platform, f"{serial}_{key}"]).state
        for key, (platform, _, _, _) in SETTINGS.items()
    }


@pytest.mark.parametrize(
    ("mode", "before", "later", "expected"),
    [
        ("cloud", None, None, RECORDED),
        ("cloud", _remove, None, UNKNOWN),
        ("cloud", _zero, None, ZERO),
        ("cloud", _zero_or_false, None, ZERO),
        # Only the switch keeps an earlier value.
        ("cloud", None, _remove, {**UNKNOWN, "battery_backup": "on"}),
        ("cloud", _zero_or_false, _remove, {**UNKNOWN, "battery_backup": "off"}),
        # A hybrid entry reads these settings from the registers.
        ("hybrid", _remove, None, FROM_REGISTERS),
        ("hybrid", None, _remove, FROM_REGISTERS),
    ],
    ids=[
        "present",
        "missing",
        "zero",
        "zero, switch false",
        "missing later",
        "missing later, was zero",
        "hybrid, missing",
        "hybrid, missing later",
    ],
)
async def test_a_missing_setting_is_unknown(
    hass, freezer, mode, before, later, expected
) -> None:
    freezer.move_to(NOW)
    site = FakeSite([load_device("18KPV")])
    if before:
        _change_portal(site, before)
    with fake_wire(site):
        entry = await build_entry(site, mode)
        await start(hass, site, entry, freezer)
        if later:
            _change_portal(site, later)
            for _ in range(2):
                freezer.tick(BETWEEN_REFRESHES)
                await entry.runtime_data.async_refresh()
                await hass.async_block_till_done(wait_background_tasks=True)
        assert _states(hass, entry, site.devices[0]["serial"]) == expected
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
