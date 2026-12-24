"""Keep lifetime consumption continuous when a 12000XP changes its formula (#659).

Up to v3.5.2, ``consumption_lifetime`` of a locally read 12000XP was the energy
balance, which also counts losses. The load-side counters are 7 to 15 % lower.
Publishing them directly would step a ``total_increasing`` series down: Home
Assistant's recorder takes a drop of more than 10 % for a meter reset and adds
the *entire* new value to the statistics, and the dip guard would hold a smaller
one for weeks.

So the sensor adds a fixed offset: the last published value minus the first one
of the new formula. The same happens when the formula changes later, because the
type code or the firmware version was read late or wrong. Offset and formula are
kept in HA's restore data under ``CONTINUITY_STORE_KEY``. v3.5.2 drops them, so
an upgrade after a rollback starts again from the last value v3.5.2 published.
"""

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import logging
from typing import Any, override

from homeassistant.components.sensor import SensorExtraStoredData
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.unit_conversion import EnergyConverter

from .base_entity import _RESET_DETECTION_THRESHOLD, _finite_number
from .coordinator_mappings import _energy_balance
from .energy_provenance import BALANCE_KEYS, BASIS_BALANCE, BASIS_LOAD_SIDE

_LOGGER = logging.getLogger(__name__)

CONTINUITY_SENSOR_KEY = "consumption_lifetime"
CONTINUITY_STORE_KEY = "eg4_consumption_continuity"
BASIS_PORTAL = "portal"


@dataclass(frozen=True)
class Continuity:
    """The offset of a series, and the formula it belongs to."""

    offset: float = 0.0
    # None until the first value is published.
    basis: str | None = None


@dataclass
class ContinuityStoredData(SensorExtraStoredData):
    """Native sensor restore data plus the offset and the last published value."""

    continuity: Continuity
    last: float | None

    @override
    def as_dict(self) -> dict[str, Any]:
        """Add the record beside HA's native restore fields."""
        record = {**asdict(self.continuity), "last": self.last}
        return {**super().as_dict(), CONTINUITY_STORE_KEY: record}


def restored_continuity(
    data: Mapping[str, Any] | None,
) -> tuple[Continuity, float | None]:
    """Read the record: the offset, and the last published value."""
    record = (data or {}).get(CONTINUITY_STORE_KEY)
    if not isinstance(record, Mapping):
        return Continuity(), None
    last = _finite_number(record.get("last"))
    offset = _finite_number(record.get("offset"))
    basis = record.get("basis")
    if offset is None or basis not in (BASIS_LOAD_SIDE, BASIS_BALANCE, BASIS_PORTAL):
        return Continuity(), last
    return Continuity(offset, basis), last


def next_continuity(
    current: Continuity, device: Mapping[str, Any], raw: float, last: float | None
) -> Continuity:
    """Return the offset for the counter ``raw`` after the published ``last``."""
    basis = device.get("consumption_basis")
    offset = current.offset
    if last is None:
        pass  # A new entity, or one without statistics.
    elif current.basis is None:
        if basis == BASIS_LOAD_SIDE and raw < last and _same_counters(device, last):
            offset = last - raw
    elif {current.basis, basis} == {BASIS_LOAD_SIDE, BASIS_BALANCE}:
        offset = last - raw
    elif offset and raw + offset < _RESET_DETECTION_THRESHOLD * last:
        # The counters were reset, and the recorder starts over with them.
        offset = 0.0
    # The portal's counter equals the load side, so it keeps the offset.
    return Continuity(offset, basis or current.basis or BASIS_PORTAL)


def _same_counters(device: Mapping[str, Any], last: float) -> bool:
    """Whether v3.5.2 can have published ``last`` from the present counters.

    Its balance only grows, so a higher value is from before a counter reset.
    """
    sensors = device.get("sensors", {})
    counters = [sensors.get(f"{key}_lifetime") for key in BALANCE_KEYS]
    balance = None if None in counters else _energy_balance(*counters)
    return balance is None or last <= 1.01 * balance


async def async_recorded_state(
    hass: HomeAssistant, entity_id: str | None, native_unit: str | None
) -> float | None:
    """Return the latest short-term statistic state in ``native_unit``.

    The statistics compiler compares the next state with this one. It is the
    baseline when the restore data has no number, for example because HA stopped
    while the inverter did not answer. Any failure returns None.
    """
    if not entity_id or "recorder" not in hass.config.components:
        return None
    # Imported lazily: the recorder (and its SQLAlchemy dependency) is an
    # optional runtime component, already loaded when the check above passes.
    from homeassistant.components.recorder import get_instance, statistics
    from sqlalchemy.exc import SQLAlchemyError

    def _read() -> tuple[Any, Any]:
        meta = statistics.get_metadata(hass, statistic_ids={entity_id})
        rows = statistics.get_last_short_term_statistics(
            hass, 1, entity_id, False, {"state"}
        )
        return meta, rows

    try:
        meta, rows = await get_instance(hass).async_add_executor_job(_read)
        if entity_id not in meta or not rows.get(entity_id):
            return None
        state = _finite_number(rows[entity_id][0].get("state"))
        unit = meta[entity_id][1]["unit_of_measurement"]
        if state is None or unit == native_unit:
            return state
        return EnergyConverter.convert(state, unit, native_unit)
    except (HomeAssistantError, SQLAlchemyError, LookupError, TypeError) as err:
        # A missing baseline must not block entity setup.
        _LOGGER.debug("No recorded consumption baseline for %s: %s", entity_id, err)
        return None
