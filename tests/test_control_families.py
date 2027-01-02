"""The table that says which inverter families get and may write a control."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.eg4_web_monitor.const import SCHEDULE_TIME_TYPES
from custom_components.eg4_web_monitor.control_families import (
    BUTTON_FAMILIES,
    NUMBER_FAMILIES,
    SCHEDULE_FAMILIES,
    SELECT_FAMILIES,
    SWITCH_FAMILIES,
    ControlFamilies,
    control_shown,
    local_write_allowed,
)
from custom_components.eg4_web_monitor.switch import EG4OffGridModeSwitch
from custom_components.eg4_web_monitor.utils import (
    CONTROL_CAPABLE_FAMILIES,
    pv_input_mode_local_refusal,
    uses_h233_quick_charge,
)
from tests.product_baseline_harness import FIXTURES
from tests.test_switch_entities import _mock_coordinator

TYPE_CODES = {"EG4_HYBRID": 2092, "LXP": 44, "EG4_OFFGRID": 54}
EVERYWHERE = ControlFamilies(
    shown=frozenset(CONTROL_CAPABLE_FAMILIES),
    local_write=frozenset(CONTROL_CAPABLE_FAMILIES),
    evidence="A made-up row.",
)


def _device(family: str, **features: Any) -> dict[str, Any]:
    return {
        "type": "inverter",
        "features": {
            "inverter_family": family,
            "device_type_code": TYPE_CODES.get(family),
            **features,
        },
    }


def test_every_schedule_has_one_row_and_every_row_a_schedule() -> None:
    assert [spec.key for spec in SCHEDULE_TIME_TYPES] == list(SCHEDULE_FAMILIES)


@pytest.mark.parametrize(
    ("platform", "table"),
    [
        ("button", BUTTON_FAMILIES),
        ("number", NUMBER_FAMILIES),
        ("select", SELECT_FAMILIES),
        ("switch", SWITCH_FAMILIES),
    ],
    ids=["button", "number", "select", "switch"],
)
def test_every_row_has_a_control(
    platform: str, table: dict[str, ControlFamilies]
) -> None:
    """The other way round, a control without a row fails when it is created."""
    found = set()
    for path in (FIXTURES / "snapshots").glob("*.json"):
        for name in json.loads(path.read_text())["entities"]:
            found_on, _, unique_id = name.partition("|")
            if found_on == platform:
                found.add(unique_id.partition("_")[2])
    assert table.keys() <= found


@pytest.mark.parametrize(
    "row",
    [
        pytest.param(row, id=key)
        for table in (
            SCHEDULE_FAMILIES,
            NUMBER_FAMILIES,
            SWITCH_FAMILIES,
            BUTTON_FAMILIES,
            SELECT_FAMILIES,
        )
        for key, row in table.items()
    ],
)
def test_rows_name_known_families_and_their_evidence(row: ControlFamilies) -> None:
    assert row.shown
    assert row.shown <= CONTROL_CAPABLE_FAMILIES
    assert row.local_write <= row.shown
    assert row.evidence


def _check_rows(
    table: dict[str, ControlFamilies], expected: list[tuple[str, str, str]]
) -> None:
    """Every row must be expected, so a new or changed one needs a change here."""
    actual = {
        key: (
            [f for f in TYPE_CODES if control_shown(row, _device(f))],
            [f for f in TYPE_CODES if local_write_allowed(row, _device(f))],
        )
        for key, row in table.items()
    }
    assert actual == {
        key: (
            [f for f in TYPE_CODES if f in shown.split()],
            [f for f in TYPE_CODES if f in local.split()],
        )
        for keys, shown, local in expected
        for key in keys.split()
    }


def test_schedule_families() -> None:
    _check_rows(
        SCHEDULE_FAMILIES,
        [
            ("ac_charge", "EG4_HYBRID LXP EG4_OFFGRID", "EG4_HYBRID LXP EG4_OFFGRID"),
            ("ac_first", "EG4_OFFGRID", "EG4_OFFGRID"),
            ("forced_charge forced_discharge", "EG4_HYBRID LXP", "EG4_HYBRID LXP"),
            ("peak_shaving off_grid", "EG4_HYBRID", "EG4_HYBRID"),
            ("gen_charge", "EG4_HYBRID EG4_OFFGRID", "EG4_HYBRID EG4_OFFGRID"),
        ],
    )


def test_number_families() -> None:
    _check_rows(
        NUMBER_FAMILIES,
        [
            (
                "pv_charge_power battery_charge_current battery_discharge_current "
                "system_charge_soc_limit on_grid_soc_cutoff off_grid_soc_cutoff "
                "system_charge_volt_limit on_grid_cutoff_voltage "
                "off_grid_cutoff_voltage ac_charge_start_voltage "
                "ac_charge_end_voltage stop_discharge_voltage",
                "EG4_HYBRID LXP EG4_OFFGRID",
                "EG4_HYBRID LXP EG4_OFFGRID",
            ),
            (
                "quick_charge_duration ac_charge_power pv_start_voltage",
                "EG4_HYBRID LXP EG4_OFFGRID",
                "EG4_HYBRID LXP",
            ),
            (
                "ac_couple_start_soc ac_couple_end_soc smart_load_start_soc "
                "smart_load_end_soc smart_load_start_pv_power "
                "smart_load_start_volt smart_load_end_volt",
                "EG4_HYBRID LXP EG4_OFFGRID",
                "",
            ),
            (
                "grid_peak_shaving_power grid_peak_shaving_power_2 "
                "grid_peak_shaving_soc grid_peak_shaving_soc_2 "
                "grid_peak_shaving_volt grid_peak_shaving_volt_2 "
                "forced_discharge_power forced_discharge_soc_limit "
                "ac_charge_soc_limit grid_sell_back_power "
                "start_discharge_power_threshold start_charge_power_threshold",
                "EG4_HYBRID LXP",
                "EG4_HYBRID LXP",
            ),
            (
                "ac_charge_start_battery_soc",
                "EG4_HYBRID EG4_OFFGRID",
                "EG4_HYBRID EG4_OFFGRID",
            ),
            ("ac_charge_end_battery_soc", "EG4_OFFGRID", "EG4_OFFGRID"),
        ],
    )


def test_switch_families() -> None:
    _check_rows(
        SWITCH_FAMILIES,
        [
            ("quick_charge", "EG4_HYBRID LXP EG4_OFFGRID", "EG4_HYBRID LXP"),
            ("smart_load", "EG4_HYBRID LXP EG4_OFFGRID", ""),
            (
                "ac_couple battery_backup off_grid_mode charge_last forced_chg_en "
                "share_battery grid_always_on",
                "EG4_HYBRID LXP EG4_OFFGRID",
                "EG4_HYBRID LXP EG4_OFFGRID",
            ),
            (
                "ac_charge forced_dischg_en grid_peak_shaving battery_backup_ctrl "
                "feed_in_grid_en pv_sell_to_grid_en fast_zero_export",
                "EG4_HYBRID LXP",
                "EG4_HYBRID LXP",
            ),
        ],
    )


def test_select_families() -> None:
    """The write paths of the first line check the family, but not their row."""
    _check_rows(
        SELECT_FAMILIES,
        [
            (
                "operating_mode battery_charge_control battery_discharge_control",
                "EG4_HYBRID LXP EG4_OFFGRID",
                "EG4_HYBRID LXP EG4_OFFGRID",
            ),
            ("pv_input_mode", "EG4_HYBRID LXP EG4_OFFGRID", "EG4_HYBRID LXP"),
        ],
    )


@pytest.mark.parametrize("family", TYPE_CODES)
def test_local_pv_input_mode_writes_follow_their_row(family: str) -> None:
    """Its own check decides, because LXP also depends on the firmware."""
    refusal = pv_input_mode_local_refusal((family, TYPE_CODES[family]), "FAAB-2727")
    allowed = local_write_allowed(SELECT_FAMILIES["pv_input_mode"], _device(family))
    assert (refusal is None) is allowed


def test_button_families() -> None:
    _check_rows(
        BUTTON_FAMILIES,
        [
            (
                "clear_ac_charge_schedule clear_ac_first_schedule",
                "EG4_OFFGRID",
                "EG4_OFFGRID",
            )
        ],
    )


@pytest.mark.parametrize("cloud", [True, False])
@pytest.mark.parametrize("allowed", [True, False])
async def test_a_switch_is_written_locally_only_where_its_row_says_so(
    monkeypatch: pytest.MonkeyPatch, allowed: bool, cloud: bool
) -> None:
    """No row differs from ``shown`` here yet, so a made-up one shows the check."""
    monkeypatch.setitem(
        SWITCH_FAMILIES,
        "off_grid_mode",
        ControlFamilies(
            EVERYWHERE.shown, frozenset({"EG4_HYBRID"} if allowed else ()), "None."
        ),
    )
    coordinator = _mock_coordinator(has_local=True, has_http=cloud)
    switch = EG4OffGridModeSwitch(coordinator, "1234567890")
    switch.hass = MagicMock()
    switch.async_write_ha_state = MagicMock()
    cloud_write = coordinator.get_inverter_object("1234567890").enable_green_mode
    if allowed or cloud:
        await switch.async_turn_on()
    else:
        with pytest.raises(HomeAssistantError, match="no local write"):
            await switch.async_turn_on()
    assert coordinator.write_named_parameter.await_count == allowed
    assert cloud_write.await_count == (cloud and not allowed)


@pytest.mark.parametrize("family", [*TYPE_CODES, "UNKNOWN"])
@pytest.mark.parametrize(
    "row",
    [
        pytest.param(NUMBER_FAMILIES["quick_charge_duration"], id="number"),
        pytest.param(SWITCH_FAMILIES["quick_charge"], id="switch"),
    ],
)
def test_live_quick_charge_writes_follow_their_row(
    row: ControlFamilies, family: str
) -> None:
    """Its own check decides, because it also looks at model and firmware."""
    device = _device(family)
    assert uses_h233_quick_charge(device) is local_write_allowed(row, device)


@pytest.mark.parametrize(
    "device",
    [
        {},
        {"features": None},
        {"features": {}},
        _device("UNKNOWN"),
        _device("A_NEW_FAMILY"),
        _device("EG4_HYBRID", family_source="model_fallback"),
        _device("EG4_HYBRID", device_type_code=None),
        _device("EG4_HYBRID", device_type_code=9999),
        _device("EG4_HYBRID", device_type_code=54),
        _device("EG4_HYBRID", device_type_code="2092"),
    ],
)
def test_an_uncertain_family_gets_no_control_and_no_local_write(device) -> None:
    assert not control_shown(EVERYWHERE, device)
    assert not local_write_allowed(EVERYWHERE, device)


@pytest.mark.parametrize("family", TYPE_CODES)
def test_a_known_family_without_a_type_code_keeps_its_controls(family: str) -> None:
    """Old config entries store a family but no type code."""
    device = _device(family)
    del device["features"]["device_type_code"]
    assert control_shown(EVERYWHERE, device)
    assert local_write_allowed(EVERYWHERE, device)


def test_a_family_that_a_row_does_not_name_is_refused() -> None:
    row = ControlFamilies(frozenset({"LXP"}), frozenset(), "None.")
    assert control_shown(row, _device("LXP"))
    assert not local_write_allowed(row, _device("LXP"))
    assert not control_shown(row, _device("EG4_HYBRID"))
