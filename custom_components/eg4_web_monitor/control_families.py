"""Which inverter families get a control, and which may write it locally.

One row per control. A row answers only the question "which family?". Whether a
write goes out also depends on the connection, the firmware and live reads;
those checks stay where the write happens.

A device with an unknown family has no controls and no local writes, and so
does every family that a row does not name. ``is_supported_control_model``
decides whether a family counts as known.

GridBOSS controls are chosen by device type, not by family, and are not here.
"""

from dataclasses import dataclass
from typing import Any

from .const import (
    INVERTER_FAMILY_EG4_HYBRID,
    INVERTER_FAMILY_EG4_OFFGRID,
    INVERTER_FAMILY_LXP,
)
from .utils import is_supported_control_model

HYBRID = INVERTER_FAMILY_EG4_HYBRID
LXP = INVERTER_FAMILY_LXP
OFFGRID = INVERTER_FAMILY_EG4_OFFGRID


@dataclass(frozen=True)
class ControlFamilies:
    """The families of one control.

    Attributes:
        shown: Families that get the control.
        local_write: Families whose registers may be written over a local
            connection. The others write through the cloud.
        evidence: What is on record, per family. "Portal values match" is about
            reading only. A row names the write tests that were found in the wiki
            and the cited issues; most local writes have none. That is not a
            reason to add or remove a family.
    """

    shown: frozenset[str]
    local_write: frozenset[str]
    evidence: str


def _families(*names: str) -> frozenset[str]:
    return frozenset(names)


# No schedule row allows a local off-grid write (#558, #570). The one exception,
# H68 on the exact unit of #766, is checked in time.py next to its live reads.
SCHEDULE_FAMILIES: dict[str, ControlFamilies] = {
    "ac_charge": ControlFamilies(
        shown=_families(HYBRID, LXP, OFFGRID),
        local_write=_families(HYBRID, LXP),
        evidence="HYBRID, LXP: portal values match H68-H73; no local write test "
        "found. OFFGRID: cloud writes work on a 12000XP (#277).",
    ),
    # The portal shows the AC First section only on the SNA working-mode page
    # (#295).
    "ac_first": ControlFamilies(
        shown=_families(OFFGRID),
        local_write=_families(),
        evidence="OFFGRID: portal values match H152-H157; cloud writes work on a "
        "12000XP (#295).",
    ),
    # Not on EG4_OFFGRID: the cloud rejects HOLD_FORCED_CHARGE_* writes on a
    # 12000XP v2 (REMOTE_SET_ERROR, serial SYNTH30005, #295 live report), and the
    # SNA working-mode portal page has no HOLD_FORCED_CHARGE parameter at all,
    # but a full Forced Discharge schedule. Same standard of evidence as for
    # Battery Backup Mode (#307).
    "forced_charge": ControlFamilies(
        shown=_families(HYBRID, LXP),
        local_write=_families(HYBRID, LXP),
        evidence="HYBRID, LXP: portal values match H76-H81; no local write test found.",
    ),
    # Not on EG4_OFFGRID: forced discharge has no effect on the SNA platform, the
    # same as the forced discharge power and SOC numbers (#197, PR #220).
    "forced_discharge": ControlFamilies(
        shown=_families(HYBRID, LXP),
        local_write=_families(HYBRID, LXP),
        evidence="HYBRID, LXP: portal values match H84-H89; no local write test found.",
    ),
    # EG4_HYBRID only: verified on a FlexBOSS21, absent on the SNA12K-US probe, and
    # never verified on LXP.
    "peak_shaving": ControlFamilies(
        shown=_families(HYBRID),
        local_write=_families(HYBRID),
        evidence="HYBRID: a portal write read back on a FlexBOSS21 (H211); no local "
        "write test found.",
    ),
    # Also on EG4_OFFGRID: the SNA12K-US probe has the same HOLD_GEN parameters
    # as the FlexBOSS21. Never verified on LXP.
    "gen_charge": ControlFamilies(
        shown=_families(HYBRID, OFFGRID),
        local_write=_families(HYBRID),
        evidence="HYBRID: read back on a FlexBOSS21. OFFGRID: names only, in a "
        "portal dump; cloud only.",
    ),
    # EG4_HYBRID only: seen on a FlexBOSS21, never verified on another family. Writes
    # were not tried, because they can take a live home off the grid.
    "off_grid": ControlFamilies(
        shown=_families(HYBRID),
        local_write=_families(HYBRID),
        evidence="HYBRID: one value matched on a FlexBOSS21; writes not tested.",
    ),
}


def _known_family(device_data: dict[str, Any]) -> str | None:
    """Return the detected family, or None when it is not certain."""
    if not is_supported_control_model(device_data):
        return None
    return str(device_data["features"]["inverter_family"])


def control_shown(row: ControlFamilies, device_data: dict[str, Any]) -> bool:
    """Whether this device gets the control."""
    return _known_family(device_data) in row.shown


def local_write_allowed(row: ControlFamilies, device_data: dict[str, Any]) -> bool:
    """Whether this device's family may be written over a local connection."""
    return _known_family(device_data) in row.local_write
