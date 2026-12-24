"""Keep lifetime consumption continuous when a 12000XP changes its formula (#659).

Up to v3.5.2, ``consumption_lifetime`` of a locally read 12000XP was the energy
balance, which also counts losses. The load-side counters are 7 to 15 % lower.
Publishing them directly would step a ``total_increasing`` series down: Home
Assistant's recorder takes a drop of more than 10 % for a meter reset and adds
the *entire* new value to the statistics, and the dip guard would hold a smaller
one for weeks.

So the first load-side value after the upgrade decides one fixed offset, the last
recorded value minus the new one. It is kept in HA's restore data under
``CONTINUITY_STORE_KEY``, as ``offset`` once decided and as ``pending_baseline``
before that. v3.5.2 drops the key, so an upgrade after a rollback starts again
from the last value that v3.5.2 published.

A new entity, and a series whose formula did not change, get offset 0. The offset
ends when the counters are reset, because the recorder then starts over as well.
"""

from collections.abc import Mapping
from dataclasses import dataclass
import logging
from typing import Any, override

from homeassistant.components.sensor import SensorExtraStoredData
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.unit_conversion import EnergyConverter

from .base_entity import _finite_number
from .coordinator_mappings import _energy_balance
from .energy_provenance import BALANCE_KEYS, BASIS_LOAD_SIDE

_LOGGER = logging.getLogger(__name__)

CONTINUITY_SENSOR_KEY = "consumption_lifetime"
CONTINUITY_STORE_KEY = "eg4_consumption_continuity"


@dataclass
class ContinuityStoredData(SensorExtraStoredData):
    """Native sensor restore data plus the continuity record."""

    continuity: dict[str, float]

    @override
    def as_dict(self) -> dict[str, Any]:
        """Add the continuity record beside HA's native restore fields."""
        return {**super().as_dict(), CONTINUITY_STORE_KEY: self.continuity}


@dataclass(frozen=True)
class RestoredContinuity:
    """What the restore data says about the offset."""

    offset: float = 0.0
    pending: float | None = None
    # A record exists, so the recorder must not replace its decision.
    recorded: bool = False


def restored_continuity(
    data: Mapping[str, Any] | None, native_unit: str | None
) -> RestoredContinuity:
    """Read the continuity record, or the value that v3.5.2 or older published.

    A malformed record counts as decided without an offset: only a version that
    already used the new formula can have written it.
    """
    if not data:
        return RestoredContinuity()
    stored = data.get(CONTINUITY_STORE_KEY)
    if isinstance(stored, Mapping):
        offset = _finite_number(stored.get("offset"))
        if offset is not None and offset >= 0:
            return RestoredContinuity(offset=offset, recorded=True)
        return RestoredContinuity(
            pending=_finite_number(stored.get("pending_baseline")), recorded=True
        )
    restored = SensorExtraStoredData.from_dict(dict(data))
    if restored is None or restored.native_unit_of_measurement != native_unit:
        return RestoredContinuity()
    return RestoredContinuity(pending=_finite_number(restored.native_value))


def decide_offset(device: Mapping[str, Any], raw: float, baseline: float) -> float:
    """Return the offset that continues a series from ``baseline``.

    The balance that v3.5.2 would publish now, from the same counters, tells a
    changed formula from counters that were reset: the balance only grows, so a
    baseline above it does not come from these counters.
    """
    if device.get("consumption_basis") != BASIS_LOAD_SIDE or raw >= baseline:
        return 0.0
    sensors = device.get("sensors", {})
    counters = [sensors.get(f"{key}_lifetime") for key in BALANCE_KEYS]
    if None not in counters:
        balance = _energy_balance(*counters)
        if balance is not None and baseline > 1.01 * balance:
            return 0.0
    return baseline - raw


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
