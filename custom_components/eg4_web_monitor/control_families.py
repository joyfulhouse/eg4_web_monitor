"""Which inverter families get a control, and which may write it locally.

One row per control. A row answers only the question "which family?". Whether a
write goes out also depends on the connection, the firmware and live reads;
those checks stay where the write happens.

A device with an unknown family has no controls and no local writes, and so
does every family that a row does not name. ``is_supported_control_model``
decides whether a family counts as known. The family comes from detection and the
type code, never from the model name at the control (#259).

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
        evidence="HYBRID: read back on a FlexBOSS21 (#312); no local write test "
        "found. OFFGRID: names only, in a portal dump; cloud only.",
    ),
    # EG4_HYBRID only: seen on a FlexBOSS21, never verified on another family. Writes
    # were not tried, because they can take a live home off the grid.
    "off_grid": ControlFamilies(
        shown=_families(HYBRID),
        local_write=_families(HYBRID),
        evidence="HYBRID: one value matched on a FlexBOSS21; writes not tested.",
    ),
}


_EVERY = _families(HYBRID, LXP, OFFGRID)
_GRID_TIED = _families(HYBRID, LXP)

# One row per number, by the key at the end of its unique ID. No row allows a
# local off-grid write. For every register but H234, no local test on that family
# is on record (#558, #570). H234 was tested on a 6000XP (#745), and that is why it
# stays blocked here: writing it while idle starts a charge. number.py
# `_offgrid_cloud_only_reason` has the details.
NUMBER_FAMILIES: dict[str, ControlFamilies] = {
    # H233 and H234. `uses_h233_quick_charge` also looks at model and firmware.
    # On EG4_OFFGRID the number is only stored for the next start (#570).
    "quick_charge_duration": ControlFamilies(
        shown=_EVERY,
        local_write=_GRID_TIED,
        evidence="HYBRID: portal values match H233, H234. LXP: H234 works on "
        "an LXP-LB (#251). OFFGRID: H234 alone starts a charge on a 6000XP (#745).",
    ),
    # Cloud only: no local register is known. Not limited by family: the values
    # answer on an off-grid 12000XP v2 and on grid-tied hardware (factory pairs
    # END=255/START=100 in 12KPV and FlexBOSS18/21 dumps; an on-grid LXP runs
    # live thresholds of 90 and 95, #352).
    **{
        key: ControlFamilies(
            shown=_EVERY,
            local_write=_families(),
            evidence="LXP, OFFGRID: used through the portal (#352). HYBRID: only "
            "factory values seen.",
        )
        for key in ("ac_couple_start_soc", "ac_couple_end_soc")
    },
    # Cloud only, the same as AC couple. Not limited by family: the values answer
    # on an 18kPV and a FlexBOSS21, and the request came from a 12000XP owner.
    **{
        key: ControlFamilies(
            shown=_EVERY,
            local_write=_families(),
            evidence="HYBRID: values read through the portal (#499). OFFGRID: "
            "requested for a 12000XP, where only the switch was confirmed (#499). "
            "LXP: none. No write test of these numbers found.",
        )
        for key in (
            "smart_load_start_soc",
            "smart_load_end_soc",
            "smart_load_start_pv_power",
            "smart_load_start_volt",
            "smart_load_end_volt",
        )
    },
    # Peak shaving and forced discharge blend grid import and export. EG4_OFFGRID
    # has no sell-back and never runs parallel to the grid, so they do nothing
    # there (#197, PR #220). switch.py GRID_TIED_ONLY_WORKING_MODE_PARAMS follows
    # the same decision.
    **{
        key: ControlFamilies(
            shown=_GRID_TIED,
            local_write=_GRID_TIED,
            evidence=f"HYBRID: {hybrid}. LXP: none.",
        )
        for key, hybrid in (
            (
                "grid_peak_shaving_power",
                "local writes of H206 were kept on two 18kPVs (#328) and a "
                "FlexBOSS21 (#707)",
            ),
            (
                "grid_peak_shaving_power_2",
                "local writes of H232 were kept on two 18kPVs (#328)",
            ),
            ("grid_peak_shaving_soc", "portal values match H207"),
            ("grid_peak_shaving_soc_2", "portal values match H218"),
            ("grid_peak_shaving_volt", "portal values match H208"),
            ("grid_peak_shaving_volt_2", "portal values match H219"),
        )
    },
    "forced_discharge_power": ControlFamilies(
        shown=_GRID_TIED,
        local_write=_GRID_TIED,
        evidence="HYBRID: portal values match H82. LXP: its unit there is open.",
    ),
    "forced_discharge_soc_limit": ControlFamilies(
        shown=_GRID_TIED,
        local_write=_GRID_TIED,
        evidence="HYBRID, LXP: portal values match H83.",
    ),
    # Not on EG4_OFFGRID: a 12000XP v2 rejects it (REMOTE_SET_ERROR), it reads 0
    # in the reference dump, and the off-grid portal page does not have it
    # (#331). That family uses H160 and H161 instead.
    "ac_charge_soc_limit": ControlFamilies(
        shown=_GRID_TIED,
        local_write=_GRID_TIED,
        evidence="HYBRID, LXP: portal values match H67. One LXP refused the value 4.",
    ),
    # Also on EG4_HYBRID: a FlexBOSS21 (FAAB-2727) starts AC charging whenever the
    # SOC is below H160, in or out of the AC charge windows and with any H120
    # charge type. The portal shows it as "Start AC Charge SOC(%)". Without this
    # control it silently overrides a schedule: its factory value 90 kept a
    # battery full around the clock. Not on LXP until it is verified there.
    "ac_charge_start_battery_soc": ControlFamilies(
        shown=_families(HYBRID, OFFGRID),
        local_write=_families(HYBRID),
        evidence="HYBRID: a cloud write changed H160 on a FlexBOSS21 and an 18kPV "
        "(#570). OFFGRID: portal (#331); limits proven in firmware.",
    ),
    # Not on EG4_HYBRID: the stop there is H67 (pylxpweb set_ac_charge_soc_limits
    # pairs it with H160), and H161 is noted as read-only on grid-tied hardware
    # (#332).
    "ac_charge_end_battery_soc": ControlFamilies(
        shown=_families(OFFGRID),
        local_write=_families(),
        evidence="OFFGRID: portal (#331); limits proven in firmware.",
    ),
    "ac_charge_power": ControlFamilies(
        shown=_EVERY,
        local_write=_GRID_TIED,
        evidence="HYBRID: portal values match H66. LXP: its unit there is open. "
        "OFFGRID: percent fits better than kW (#817).",
    ),
    "pv_charge_power": ControlFamilies(
        shown=_EVERY,
        local_write=_GRID_TIED,
        evidence="HYBRID, LXP: portal values match H74. OFFGRID: none.",
    ),
    "battery_charge_current": ControlFamilies(
        shown=_EVERY,
        local_write=_GRID_TIED,
        evidence="None on any family; the address H101 is inferred.",
    ),
    "battery_discharge_current": ControlFamilies(
        shown=_EVERY,
        local_write=_GRID_TIED,
        evidence="None on any family; the address H102 is inferred.",
    ),
    "system_charge_soc_limit": ControlFamilies(
        shown=_EVERY,
        local_write=_GRID_TIED,
        evidence="HYBRID: 80, 101 and back seen in H227 on an 18kPV. LXP, OFFGRID: none.",
    ),
    "on_grid_soc_cutoff": ControlFamilies(
        shown=_EVERY,
        local_write=_GRID_TIED,
        evidence="HYBRID, LXP: portal values stored in H105 on a FlexBOSS21 (#713) "
        "and an LXP-LB (#603). OFFGRID: none.",
    ),
    "off_grid_soc_cutoff": ControlFamilies(
        shown=_EVERY,
        local_write=_GRID_TIED,
        evidence="None on any family; the address H125 is inferred.",
    ),
    "system_charge_volt_limit": ControlFamilies(
        shown=_EVERY,
        local_write=_GRID_TIED,
        evidence="Portal values match H228; the family was not recorded.",
    ),
    "on_grid_cutoff_voltage": ControlFamilies(
        shown=_EVERY,
        local_write=_GRID_TIED,
        evidence="None on any family; the address H169 is inferred.",
    ),
    "off_grid_cutoff_voltage": ControlFamilies(
        shown=_EVERY,
        local_write=_GRID_TIED,
        evidence="None on any family; the address H100 is inferred.",
    ),
    "ac_charge_start_voltage": ControlFamilies(
        shown=_EVERY,
        local_write=_GRID_TIED,
        evidence="HYBRID: a cloud write changed H158 on a FlexBOSS21 and an 18kPV "
        "(#570). LXP: none. OFFGRID: address and limits proven in firmware.",
    ),
    "ac_charge_end_voltage": ControlFamilies(
        shown=_EVERY,
        local_write=_GRID_TIED,
        evidence="HYBRID: a cloud write changed H159 on a FlexBOSS21 and an 18kPV "
        "(#570). LXP: none. OFFGRID: address and limits proven in firmware.",
    ),
    "pv_start_voltage": ControlFamilies(
        shown=_EVERY,
        local_write=_GRID_TIED,
        evidence="HYBRID, LXP: portal values match H22. OFFGRID: the XP firmware "
        "has no code that writes it.",
    ),
    "stop_discharge_voltage": ControlFamilies(
        shown=_EVERY,
        local_write=_GRID_TIED,
        evidence="Portal values match H202; the family was not recorded. "
        "OFFGRID: none.",
    ),
    # EG4_OFFGRID has no sell-back (#135).
    "grid_sell_back_power": ControlFamilies(
        shown=_GRID_TIED,
        local_write=_GRID_TIED,
        evidence="HYBRID, LXP: portal values match H103.",
    ),
    # H116 and H117 steer grid import by the CT, which needs a grid connection in
    # parallel. EG4_OFFGRID has none (#272).
    "start_discharge_power_threshold": ControlFamilies(
        shown=_GRID_TIED,
        local_write=_GRID_TIED,
        evidence="LXP: H116 works in both directions in one hybrid setup (#272), and "
        "the portal accepts 0 W (#628). HYBRID: none.",
    ),
    "start_charge_power_threshold": ControlFamilies(
        shown=_GRID_TIED,
        local_write=_GRID_TIED,
        evidence="LXP: one unit reads -50 W and rejects every write (#272). HYBRID: "
        "none. H117 has no portal name, so there is no cloud write either.",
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
