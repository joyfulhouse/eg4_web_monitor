"""Conservative HA-local daily guard policy for released library provenance."""

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any, cast

from homeassistant.util import dt as dt_util
from pylxpweb.provenance import EnergyProvenance, derived_provenance

from .const import INVERTER_FAMILY_EG4_OFFGRID, INVERTER_FAMILY_UNKNOWN, SENSOR_TYPES
from .utils import known_firmware_version

BALANCE_KEYS = ("yield", "discharging", "grid_import", "charging", "grid_export")
# Load-side consumption of a 12000XP (#659): inverter output + EPS output +
# grid import - grid export - AC charge. Signs live in
# coordinator_mappings.load_side_energy; this tuple only names the operands.
LOAD_SIDE_KEYS = (
    "inverter_energy",
    "eps_energy",
    "grid_import",
    "grid_export",
    "ac_charge_energy",
)
# ``consumption_basis`` on a device record names the formula behind a locally
# derived ``consumption``. Absent on cloud usage and GridBOSS CT series.
BASIS_LOAD_SIDE = "load_side"
BASIS_BALANCE = "balance"


def local_consumption_basis(
    features: Mapping[str, Any], is_12000xp: bool | None, firmware: str | None
) -> str | None:
    """Return the formula for an inverter's locally derived consumption (#659).

    Only the 12000XP was compared with the portal. The 6000XP and the SNA PRO-EU
    keep the balance until somebody has done that for them.

    Returns:
        None while it is not known whether the inverter is a 12000XP. Consumption
        then stays unknown: the two formulas are about 10 % apart, and changing
        from one to the other would add false energy to the statistics.
    """
    if is_12000xp:
        return BASIS_LOAD_SIDE
    # An LXP 3.6K never reports a type code (#767), but its firmware is not CEAA.
    version = known_firmware_version({"firmware_version": firmware})
    other_firmware = version is not None and not version.upper().startswith("CEAA-")
    if (
        is_12000xp is False
        or other_firmware
        or features.get("inverter_family")
        not in (
            None,
            "",
            INVERTER_FAMILY_UNKNOWN,
            INVERTER_FAMILY_EG4_OFFGRID,
        )
    ):
        return BASIS_BALANCE
    return None


def consumption_operand_keys(basis: str | None) -> tuple[str, ...]:
    """Return the daily operands behind locally derived inverter consumption."""
    return LOAD_SIDE_KEYS if basis == BASIS_LOAD_SIDE else BALANCE_KEYS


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
