"""Home Assistant location + live inverter register grid inference wrapper.

Combines Home Assistant's configured country / timezone (``hass.config.country``,
``hass.config.time_zone``) with live AC register readings from discovery or the
coordinator to determine phase layout, nominal voltage, and frequency —
explicitly handling mixed-voltage countries such as Brazil (127 V / 220 V / 240 V).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from pylxpweb.devices.inverters._features import GridType
from pylxpweb.schema import (
    GridInferenceResult,
    RegisterGridReadings,
    infer_grid_configuration,
)

if TYPE_CHECKING:
    from ._config_flow.discovery import DiscoveredDevice

_STR_TO_GRID_TYPE: dict[str, GridType] = {
    "split_phase": GridType.SPLIT_PHASE,
    "single_phase": GridType.SINGLE_PHASE,
    "three_phase": GridType.THREE_PHASE,
}


def _float_or_none(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def readings_from_source(source: Any | None) -> RegisterGridReadings | None:
    """Extract ``RegisterGridReadings`` from a ``DiscoveredDevice`` or runtime object."""
    if source is None:
        return None
    parallel_raw = getattr(source, "parallel_master_slave", 0)
    parallel_role = int(parallel_raw) if isinstance(parallel_raw, int) else 0
    readings = RegisterGridReadings(
        grid_voltage_r=_float_or_none(getattr(source, "grid_voltage_r", None)),
        grid_voltage_s=_float_or_none(getattr(source, "grid_voltage_s", None)),
        grid_voltage_t=_float_or_none(getattr(source, "grid_voltage_t", None)),
        grid_l1_voltage=_float_or_none(getattr(source, "grid_l1_voltage", None)),
        grid_l2_voltage=_float_or_none(getattr(source, "grid_l2_voltage", None)),
        grid_frequency=_float_or_none(getattr(source, "grid_frequency", None)),
        eps_voltage_r=_float_or_none(getattr(source, "eps_voltage_r", None)),
        eps_voltage_s=_float_or_none(getattr(source, "eps_voltage_s", None)),
        eps_voltage_t=_float_or_none(getattr(source, "eps_voltage_t", None)),
        eps_l1_voltage=_float_or_none(getattr(source, "eps_l1_voltage", None)),
        eps_l2_voltage=_float_or_none(getattr(source, "eps_l2_voltage", None)),
        eps_frequency=_float_or_none(getattr(source, "eps_frequency", None)),
        parallel_master_slave=parallel_role,
    )
    if (
        readings.grid_voltage_r is None
        and readings.grid_voltage_s is None
        and readings.grid_voltage_t is None
        and readings.grid_l1_voltage is None
        and readings.grid_l2_voltage is None
        and readings.grid_frequency is None
        and readings.eps_voltage_r is None
        and readings.eps_l1_voltage is None
        and readings.eps_l2_voltage is None
        and readings.eps_frequency is None
        and readings.parallel_master_slave == 0
    ):
        return None
    return readings


def infer_grid_from_hass(
    hass: HomeAssistant,
    *,
    device: DiscoveredDevice | Any | None = None,
    device_default: str | GridType | None = None,
    user_override: str | GridType | None = None,
) -> GridInferenceResult:
    """Infer corroborated grid configuration using HA country/timezone + live registers."""
    country = getattr(hass.config, "country", None)
    time_zone = getattr(hass.config, "time_zone", None)
    country_str = str(country) if isinstance(country, str) and country else None
    tz_str = str(time_zone) if isinstance(time_zone, str) and time_zone else None

    default_gt = (
        device_default
        if isinstance(device_default, GridType)
        else _STR_TO_GRID_TYPE.get(device_default)
        if isinstance(device_default, str)
        else None
    )
    override_gt = (
        user_override
        if isinstance(user_override, GridType)
        else _STR_TO_GRID_TYPE.get(user_override)
        if isinstance(user_override, str)
        else None
    )

    return infer_grid_configuration(
        country_code=country_str,
        time_zone=tz_str,
        readings=readings_from_source(device),
        device_default_grid_type=default_gt,
        user_override_grid_type=override_gt,
    )
