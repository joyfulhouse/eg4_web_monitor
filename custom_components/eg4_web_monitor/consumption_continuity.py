"""One-time lifetime-consumption continuity for the EG4_OFFGRID formula (#659).

Before #659, LOCAL/HYBRID EG4_OFFGRID ``consumption_lifetime`` was the DC-side
energy balance, which overstated the load-side counter by roughly 11 % in the
reporter's captures. Publishing the corrected counter directly would step a
``total_increasing`` series down by that amount. Home Assistant's recorder
treats a drop below 90 % of the previous value as a meter reset and adds the
*entire* new value to the statistics sum (a one-hour spike of the full lifetime
counter); smaller drops would be pinned by the entity dip guard until the
corrected counter caught up, flattening weeks of consumption.

Instead, the first eligible publication after the upgrade keeps the restored
pre-upgrade value as a fixed offset. Growth from then on follows the corrected
counter, so statistics deltas are right immediately and no reset is recorded.
The absolute lifetime value stays at the level already recorded in Home
Assistant. Entities without pre-upgrade restore data (new installs) publish the
corrected counter with no offset.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
import math
from typing import Any, override

from homeassistant.components.sensor import SensorExtraStoredData

from .const import INVERTER_FAMILY_EG4_OFFGRID, INVERTER_FAMILY_UNKNOWN
from .energy_provenance import CONSUMPTION_BASIS_OFFGRID_LOAD

CONTINUITY_SENSOR_KEY = "consumption_lifetime"
CONTINUITY_STORE_KEY = "eg4_consumption_continuity"
# The reporter's corrected/legacy ratio was 0.897 in both captures. A larger
# drop is treated as a genuine reset or replacement, never as a formula change.
CONTINUITY_MIN_RATIO = 0.7


@dataclass
class ContinuityStoredData(SensorExtraStoredData):
    """Native sensor restore data plus the continuity decision."""

    continuity: dict[str, float] | None = None

    @override
    def as_dict(self) -> dict[str, Any]:
        """Add the continuity record beside HA's native restore fields."""
        data = super().as_dict()
        if self.continuity is not None:
            data[CONTINUITY_STORE_KEY] = dict(self.continuity)
        return data


def finite_number(value: Any) -> float | None:
    """Return a finite float for numeric restore values, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def restored_continuity(
    data: Mapping[str, Any] | None, native_unit: str | None
) -> tuple[float, float | None]:
    """Return ``(offset, pending_legacy_baseline)`` from restored extra data.

    A stored record is authoritative. Restore data without one predates #659,
    so its native value is the legacy baseline awaiting the first decision.
    """
    if not data:
        return 0.0, None
    stored = data.get(CONTINUITY_STORE_KEY)
    if isinstance(stored, Mapping):
        offset = finite_number(stored.get("offset"))
        if offset is not None and offset >= 0:
            return offset, None
        return 0.0, finite_number(stored.get("pending_baseline"))
    restored = SensorExtraStoredData.from_dict(dict(data))
    if restored is None or restored.native_unit_of_measurement != native_unit:
        return 0.0, None
    return 0.0, finite_number(restored.native_value)


def continuity_record(offset: float, pending: float | None) -> dict[str, float]:
    """Serialize the decision (or the still-pending legacy baseline)."""
    if pending is not None:
        return {"pending_baseline": pending}
    return {"offset": offset}


def decide_offset(
    device: Mapping[str, Any],
    device_type: str,
    raw: float,
    legacy_baseline: float,
    *,
    statistics_enabled: bool,
) -> float | None:
    """Return the offset to keep, or None while the decision must wait.

    Inverters wait until their family is resolved, so a transient UNKNOWN poll
    cannot finalize "no offset" before the off-grid formula is selected. A
    parallel group decides on its first numeric value: LOCAL groups inherit the
    member basis in the same cycle that produces their sum.
    """
    eligible = device.get("consumption_basis") == CONSUMPTION_BASIS_OFFGRID_LOAD
    if device_type == "inverter" and not eligible:
        family = device.get("sensors", {}).get("inverter_family")
        if family in (None, "", INVERTER_FAMILY_UNKNOWN):
            return None
        eligible = family == INVERTER_FAMILY_EG4_OFFGRID
    if (
        eligible
        and statistics_enabled
        and legacy_baseline > 0
        and CONTINUITY_MIN_RATIO * legacy_baseline <= raw < legacy_baseline
    ):
        return legacy_baseline - raw
    return 0.0
