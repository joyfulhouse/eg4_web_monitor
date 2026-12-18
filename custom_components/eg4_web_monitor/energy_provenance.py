"""Conservative HA-local daily guard policy for released library provenance."""

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any, cast

from homeassistant.util import dt as dt_util
from pylxpweb.provenance import EnergyProvenance, derived_provenance

from .const import INVERTER_FAMILY_EG4_OFFGRID, INVERTER_FAMILY_UNKNOWN, SENSOR_TYPES

BALANCE_KEYS = ("yield", "discharging", "grid_import", "charging", "grid_export")
# EG4_OFFGRID load-side consumption (#659): inverter output + EPS output +
# grid import - grid export - AC charge. Signs live in
# coordinator_mappings.offgrid_load_energy; this tuple only names the operands.
OFFGRID_LOAD_KEYS = (
    "inverter_energy",
    "eps_energy",
    "grid_import",
    "grid_export",
    "ac_charge_energy",
)
# ``consumption_basis`` on a device record names the formula behind a locally
# derived ``consumption``; the lifetime continuity offset reads only this key
# (#659). Absent means cloud usage or a GridBOSS CT series, never changed.
CONSUMPTION_BASIS_OFFGRID_LOAD = "offgrid_load"
CONSUMPTION_BASIS_BALANCE = "balance"
# The family is not resolved yet, so the formula may still change.
CONSUMPTION_BASIS_UNRESOLVED = "unresolved"


def family_unresolved(inverter_family: object) -> bool:
    """Whether a detected family cannot yet select a consumption formula."""
    return inverter_family in (None, "", INVERTER_FAMILY_UNKNOWN)


def consumption_operand_keys(inverter_family: object) -> tuple[str, ...]:
    """Return the daily operands behind locally derived inverter consumption."""
    if inverter_family == INVERTER_FAMILY_EG4_OFFGRID:
        return OFFGRID_LOAD_KEYS
    return BALANCE_KEYS


def local_consumption_basis(inverter_family: object) -> str:
    """Basis of an inverter's locally derived consumption (LOCAL/HYBRID)."""
    if family_unresolved(inverter_family):
        return CONSUMPTION_BASIS_UNRESOLVED
    if consumption_operand_keys(inverter_family) is OFFGRID_LOAD_KEYS:
        return CONSUMPTION_BASIS_OFFGRID_LOAD
    return CONSUMPTION_BASIS_BALANCE


def group_consumption_basis(member_bases: Iterable[object]) -> str:
    """Basis of a LOCAL group that sums its members' consumption.

    Any unresolved (or unknown) member keeps the group unresolved: its sum can
    still step when that member's formula is selected.
    """
    bases = list(member_bases)
    if not bases or any(
        basis not in (CONSUMPTION_BASIS_OFFGRID_LOAD, CONSUMPTION_BASIS_BALANCE)
        for basis in bases
    ):
        return CONSUMPTION_BASIS_UNRESOLVED
    if CONSUMPTION_BASIS_OFFGRID_LOAD in bases:
        return CONSUMPTION_BASIS_OFFGRID_LOAD
    return CONSUMPTION_BASIS_BALANCE


# Mirrors the numeric transport mapper; consumption requires all five operands.
_INVERTER_FIELDS = {
    "yield": "pv_energy_today",
    "charging": "charge_energy_today",
    "discharging": "discharge_energy_today",
    "grid_import": "grid_import_today",
    "grid_export": "grid_export_today",
    "load_energy": "load_energy_today",
    "eps_energy_today_l1": "eps_l1_energy_today",
    "eps_energy_today_l2": "eps_l2_energy_today",
    **{f"pv{i}_yield": f"pv{i}_energy_today" for i in range(1, 7)},
    **{
        f"{name}_energy": f"{name}_energy_today"
        for name in ("inverter", "ac_charge", "eps", "generator")
    },
}


def _local_leaves(record: EnergyProvenance | None) -> list[datetime]:
    if not isinstance(record, EnergyProvenance):
        return []
    if record.source == "derived":
        leaves = [_local_leaves(component) for component in record.components]
        if not leaves or not all(leaves):
            return []
        return [stamp for component in leaves for stamp in component]
    if record.source != "local" or record.acquired_at is None:
        return []
    return [record.acquired_at]


def same_day_sample_time(times: Iterable[datetime | None]) -> datetime | None:
    """Require every contributor on one HA day; preserve the earliest receipt."""
    stamps = list(times)
    if not stamps or any(stamp is None for stamp in stamps):
        return None
    known = [stamp for stamp in stamps if stamp is not None]
    if len({dt_util.as_local(stamp).date() for stamp in known}) != 1:
        return None
    return min(known)


def daily_sample_times(
    sensors: Mapping[str, Any], provenance: Mapping[str, EnergyProvenance]
) -> dict[str, datetime]:
    """Accept only entirely LOCAL field lineage, never HTTP receipt or legacy time.

    This is an acquisition-day policy, not evidence of device reset timezone or
    counter day. Unknown and missing contributors invalidate the whole field.
    """
    result = {}
    for key, value in sensors.items():
        if (
            value is None
            or cast("dict[str, Any]", SENSOR_TYPES.get(key, {})).get("reset_period")
            != "daily"
        ):
            continue
        stamp = same_day_sample_time(_local_leaves(provenance.get(key)))
        if stamp is not None:
            result[key] = stamp
    return result


def mapped_daily_sample_times(
    sensors: Mapping[str, Any],
    provenance: Mapping[str, EnergyProvenance] | None,
    property_map: Mapping[str, str],
    *,
    balance: bool = False,
    consumption_keys: tuple[str, ...] = BALANCE_KEYS,
) -> dict[str, datetime]:
    """Follow the public property mapper, including its consumption override."""
    if not isinstance(provenance, Mapping):
        return {}
    records = {
        key: provenance[prop]
        for prop, key in property_map.items()
        if prop in provenance
    }
    if balance:
        records["consumption"] = derived_provenance(
            "integration:balance", (records.get(key) for key in consumption_keys)
        )
    return daily_sample_times(sensors, records)


def local_daily_sample_times(
    sensors: dict[str, Any],
    snapshot: Any,
    *,
    consumption_keys: tuple[str, ...] = BALANCE_KEYS,
) -> dict[str, datetime]:
    """Map accepted inverter snapshot fields without trusting conversion time."""
    provenance = getattr(snapshot, "provenance", {})
    return mapped_daily_sample_times(
        sensors,
        provenance,
        {field: key for key, field in _INVERTER_FIELDS.items()},
        balance=True,
        consumption_keys=consumption_keys,
    )


def aggregate_daily_sample_times(
    sensors: Mapping[str, Any], members: Iterable[Mapping[str, Any]]
) -> dict[str, datetime]:
    """Combine already-qualified field times, retaining every group member."""
    members = list(members)
    result = {}
    for key, value in sensors.items():
        if value is None:
            continue
        stamp = same_day_sample_time(
            member.get("energy_sample_times", {}).get(key)
            if member.get("sensors", {}).get(key) is not None
            else None
            for member in members
        )
        if stamp is not None:
            result[key] = stamp
    return result
