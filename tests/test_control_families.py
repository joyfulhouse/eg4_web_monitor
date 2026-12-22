"""The table that says which inverter families get and may write a control."""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.eg4_web_monitor.const import SCHEDULE_TIME_TYPES
from custom_components.eg4_web_monitor.const.device_types import (
    CONTROL_CAPABLE_FAMILIES,
)
from custom_components.eg4_web_monitor.control_families import (
    SCHEDULE_FAMILIES,
    ControlFamilies,
    control_shown,
    local_write_allowed,
)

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


@pytest.mark.parametrize("key", SCHEDULE_FAMILIES)
def test_rows_name_known_families_and_their_evidence(key: str) -> None:
    row = SCHEDULE_FAMILIES[key]
    assert row.shown
    assert row.shown <= CONTROL_CAPABLE_FAMILIES
    assert row.local_write <= row.shown
    assert row.evidence


@pytest.mark.parametrize(
    ("key", "shown", "local"),
    [
        ("ac_charge", "EG4_HYBRID LXP EG4_OFFGRID", "EG4_HYBRID LXP"),
        ("ac_first", "EG4_OFFGRID", ""),
        ("forced_charge", "EG4_HYBRID LXP", "EG4_HYBRID LXP"),
        ("forced_discharge", "EG4_HYBRID LXP", "EG4_HYBRID LXP"),
        ("peak_shaving", "EG4_HYBRID", "EG4_HYBRID"),
        ("gen_charge", "EG4_HYBRID EG4_OFFGRID", "EG4_HYBRID"),
        ("off_grid", "EG4_HYBRID", "EG4_HYBRID"),
    ],
)
def test_schedule_families(key: str, shown: str, local: str) -> None:
    """Written out again, so a changed row needs a changed expectation."""
    row = SCHEDULE_FAMILIES[key]
    for family in TYPE_CODES:
        device = _device(family)
        assert control_shown(row, device) is (family in shown.split())
        assert local_write_allowed(row, device) is (family in local.split())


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
