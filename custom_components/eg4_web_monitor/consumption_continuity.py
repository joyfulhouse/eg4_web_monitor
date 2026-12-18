"""One-time lifetime-consumption continuity for the EG4_OFFGRID formula (#659).

Before #659, LOCAL/HYBRID EG4_OFFGRID ``consumption_lifetime`` was the DC-side
energy balance, which overstated the load-side counter by roughly 11 % in the
reporter's captures. Publishing the corrected counter directly would step a
``total_increasing`` series down by that amount. Home Assistant's recorder
treats a drop below 90 % of the previous value as a meter reset and adds the
*entire* new value to the statistics sum (a one-hour spike of the full lifetime
counter); smaller drops would be pinned by the entity dip guard until the
corrected counter caught up, flattening weeks of consumption.

Instead, the first eligible publication after the upgrade keeps the previous
recorded value as a fixed offset. Growth from then on follows the corrected
counter, so statistics deltas are right immediately and no reset is recorded.

State machine, persisted as ``CONTINUITY_STORE_KEY`` in native restore data:

* No record (entity predates #659 or is new): the baseline is the larger of
  the restored native value and the recorder's latest short-term statistic
  state, which is what the statistics compiler compares the next state
  against. No baseline at all means a new entity: offset 0.
* ``pending_baseline``: the device record's ``consumption_basis`` is
  unresolved. Published values follow the old formula, and the baseline
  advances with them so the eventual offset is measured from the last
  published value.
* ``offset``: decided once; applied in every connection mode thereafter.

Only ``consumption_basis == offgrid_load`` (set by the LOCAL/HYBRID mappers)
can produce a non-zero offset. Cloud-only, GridBOSS CT and grid-tied series
did not change and always decide 0.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
import logging
import math
from typing import Any, override

from homeassistant.components.sensor import SensorExtraStoredData
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.unit_conversion import EnergyConverter

from .energy_provenance import (
    CONSUMPTION_BASIS_OFFGRID_LOAD,
    CONSUMPTION_BASIS_UNRESOLVED,
)

_LOGGER = logging.getLogger(__name__)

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


@dataclass(frozen=True)
class RestoredContinuity:
    """What restore data established before any baseline fallback."""

    offset: float = 0.0
    pending: float | None = None
    # A record exists, so no recorder fallback may replace its decision.
    recorded: bool = False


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
) -> RestoredContinuity:
    """Read the continuity record, or the pre-#659 native baseline.

    A malformed record is treated as decided with no offset: it can only come
    from a build that already applied the corrected formula.
    """
    if not data:
        return RestoredContinuity()
    stored = data.get(CONTINUITY_STORE_KEY)
    if isinstance(stored, Mapping):
        offset = finite_number(stored.get("offset"))
        if offset is not None and offset >= 0:
            return RestoredContinuity(offset=offset, recorded=True)
        return RestoredContinuity(
            pending=finite_number(stored.get("pending_baseline")), recorded=True
        )
    restored = SensorExtraStoredData.from_dict(dict(data))
    if restored is None or restored.native_unit_of_measurement != native_unit:
        return RestoredContinuity()
    return RestoredContinuity(pending=finite_number(restored.native_value))


def continuity_record(offset: float, pending: float | None) -> dict[str, float]:
    """Serialize the decision (or the still-pending baseline)."""
    if pending is not None:
        return {"pending_baseline": pending}
    return {"offset": offset}


def decide_offset(
    device: Mapping[str, Any],
    raw: float,
    baseline: float,
    *,
    statistics_enabled: bool,
) -> float | None:
    """Return the offset to keep, or None while the formula may still change."""
    basis = device.get("consumption_basis")
    if basis == CONSUMPTION_BASIS_UNRESOLVED:
        return None
    if (
        basis == CONSUMPTION_BASIS_OFFGRID_LOAD
        and statistics_enabled
        and baseline > 0
        and CONTINUITY_MIN_RATIO * baseline <= raw < baseline
    ):
        return baseline - raw
    return 0.0


async def async_recorded_state(
    hass: HomeAssistant, entity_id: str | None, native_unit: str | None
) -> float | None:
    """Return the latest short-term statistic state in ``native_unit``.

    The sensor statistics compiler detects resets against this value, so it
    is the baseline when restore data has no numeric value (for example HA
    stopped while the sensor was unknown). Any failure returns None.
    """
    if not entity_id or "recorder" not in hass.config.components:
        return None
    # Imported lazily: the recorder (and its SQLAlchemy dependency) is an
    # optional runtime component, already loaded when the check above passes.
    from homeassistant.components.recorder import get_instance, statistics
    from sqlalchemy.exc import SQLAlchemyError

    try:

        def _read() -> tuple[Any, Any]:
            meta = statistics.get_metadata(hass, statistic_ids={entity_id})
            rows = statistics.get_last_short_term_statistics(
                hass, 1, entity_id, False, {"state"}
            )
            return meta, rows

        meta, rows = await get_instance(hass).async_add_executor_job(_read)
        state = finite_number((rows.get(entity_id) or [{}])[0].get("state"))
        unit = meta[entity_id][1]["unit_of_measurement"] if entity_id in meta else None
        if state is None or unit is None:
            return None
        if unit != native_unit:
            if (
                unit not in EnergyConverter.VALID_UNITS
                or native_unit not in EnergyConverter.VALID_UNITS
            ):
                return None
            state = EnergyConverter.convert(state, unit, native_unit)
    except (HomeAssistantError, SQLAlchemyError, LookupError, TypeError) as err:
        # A missing baseline must not block entity setup.
        _LOGGER.debug("No recorded consumption baseline for %s: %s", entity_id, err)
        return None
    return finite_number(state)
