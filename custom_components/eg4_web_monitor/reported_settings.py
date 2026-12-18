"""Read-only holding-register settings shown as reported (#626, #617).

Each spec describes one holding register exposed as a disabled-by-default
diagnostic sensor. The value is decoded by the representation the parameter
cache actually holds, never by a guess:

- a LOCAL read (Modbus/dongle) stores the raw register word as an ``int``
  under pylxpweb's local name, or under ``str(address)`` when pylxpweb has no
  local name for the register (``read_named_parameters`` fallback);
- a CLOUD named-parameter read stores the portal's already-scaled value,
  normally as a string.

Provenance comes from pylxpweb's per-register freshness record when the
coordinator has one for the published dict (HTTP and attached-transport
HYBRID reads). Without it (LOCAL-only reads, which the coordinator performs
itself), the value's type decides: a string only ever comes from the cloud
reader; an ``int`` is a raw register word only when the cache is local-raw
(:meth:`EG4DataUpdateCoordinator.params_are_local_raw`), else a cloud value.
Anything else — both spellings present without freshness, a value in the
wrong representation for the register's newest read, a bool, a float in a
local-raw cache, a non-numeric string — decodes to ``None`` so the entity is
unavailable instead of showing a fabricated number.

Known blind spots, kept deliberately:

- Register 22 local raw words are divided by ten without masking. pylxpweb's
  table notes the register "also carries LSP function bits"; the shipped PV
  Start Voltage number does not mask either, so a set high bit shows as an
  implausibly large value flagged ``outside_control_range`` rather than as a
  silently cleaned one.
- The cloud representation of register 99 is not captured anywhere in this
  repo. A cloud magnitude of 100 or more is treated as decivolts, the same
  convention the battery-voltage numbers apply to the sibling
  ``HOLD_LEAD_ACID_*`` cloud fields; the ``reported_value`` attribute keeps
  the untouched cloud value so a reader can check it.
- Nothing here asserts what register 99 *means*. Its name follows
  pylxpweb's canonical definition (``charge_voltage_ref``); any association
  with a portal control is unproven (#626).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from typing import Any

from .const.limits import PV_START_VOLTAGE_READ_MAX, PV_START_VOLTAGE_READ_MIN
from .const.modbus import PARAM_HOLD_START_PV_VOLT
from .parameter_settings import ParameterSourceName


@dataclass(frozen=True)
class ReportedSettingSpec:
    """One holding register exposed read-only as reported.

    Attributes:
        key: Sensor key: translation key and unique-id suffix.
        register: Holding register address.
        local_key: Key a local raw read stores the register word under.
        cloud_key: The cloud named parameter for the register.
        cloud_decivolt_threshold: Cloud magnitudes at or above this are
            decivolts; None when the cloud value is always volts.
        control_range: The matching control's display window ``(min, max)``
            in volts, for the ``outside_control_range`` flag; None when there
            is no such control.
        icon: MDI icon.
    """

    key: str
    register: int
    local_key: str
    cloud_key: str
    cloud_decivolt_threshold: float | None
    control_range: tuple[float, float] | None
    icon: str


@dataclass(frozen=True)
class ReportedSetting:
    """A decoded reading: volts, where it came from, and the value as stored."""

    value: float
    source: ParameterSourceName
    reported: Any


CHARGE_VOLTAGE_REFERENCE = ReportedSettingSpec(
    key="register_99_charge_voltage_reference",
    register=99,
    # pylxpweb has no local name for register 99, so local reads surface it
    # under the raw address key (guarded by tests).
    local_key="99",
    cloud_key="HOLD_LEAD_ACID_CHARGE_VOLTAGE_REF",
    cloud_decivolt_threshold=100.0,
    control_range=None,
    icon="mdi:battery-charging-outline",
)

PV_START_VOLTAGE_REPORTED = ReportedSettingSpec(
    key="reported_pv_start_voltage",
    register=22,
    local_key=PARAM_HOLD_START_PV_VOLT,
    cloud_key=PARAM_HOLD_START_PV_VOLT,
    # The cloud returns already-scaled volts (registers.md H22), and legit
    # values reach 500 V, so no magnitude split is applied to cloud values.
    cloud_decivolt_threshold=None,
    control_range=(PV_START_VOLTAGE_READ_MIN, PV_START_VOLTAGE_READ_MAX),
    icon="mdi:solar-power-variant",
)

REPORTED_SETTING_SPECS: tuple[ReportedSettingSpec, ...] = (
    CHARGE_VOLTAGE_REFERENCE,
    PV_START_VOLTAGE_REPORTED,
)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_cloud_form(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, (str, int, float))


def _library_source(freshness: Any, register: int) -> ParameterSourceName | None:
    """The source of the register's newest read per pylxpweb, if recorded."""
    register_source = getattr(freshness, "register_source", None)
    if not callable(register_source):
        return None
    source = register_source(register)
    if source == "local":
        return "local"
    if source == "cloud":
        return "cloud"
    return None


def _observed_as(freshness: Any, key: str, source: ParameterSourceName) -> bool:
    """Whether the key's recorded provenance (if any) is ``source``."""
    observation_of = getattr(freshness, "observation", None)
    if not callable(observation_of):
        return True
    observation = observation_of(key)
    if observation is None:
        return True
    return bool(getattr(observation, "source", None) == source)


def _volts(
    raw: Any, source: ParameterSourceName, spec: ReportedSettingSpec
) -> float | None:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    if source == "local":
        return round(value / 10.0, 1)
    threshold = spec.cloud_decivolt_threshold
    if threshold is not None and value >= threshold:
        value /= 10.0
    return round(value, 1)


def decode_reported_setting(
    params: Mapping[str, Any] | None,
    spec: ReportedSettingSpec,
    *,
    freshness: Any,
    local_raw: bool,
) -> ReportedSetting | None:
    """Decode ``spec``'s register from a published parameter dict, or None.

    Args:
        params: The serial's published parameter cache.
        spec: The register to decode.
        freshness: pylxpweb's freshness snapshot for ``params``, or None.
        local_raw: Whether the coordinator treats the cache as raw register
            values (consulted only without a freshness record).
    """
    if not params:
        return None
    local_value = params.get(spec.local_key)
    cloud_value = params.get(spec.cloud_key)

    source = _library_source(freshness, spec.register)
    if source == "local":
        if _is_int(local_value) and _observed_as(freshness, spec.local_key, "local"):
            raw: Any = local_value
        else:
            return None
    elif source == "cloud":
        if _is_cloud_form(cloud_value) and _observed_as(
            freshness, spec.cloud_key, "cloud"
        ):
            raw = cloud_value
        else:
            return None
    elif spec.local_key == spec.cloud_key:
        # One spelling for both sources: the value's type decides.
        raw = local_value
        if isinstance(raw, str):
            source = "cloud"
        elif _is_int(raw):
            source = "local" if local_raw else "cloud"
        elif isinstance(raw, float) and not local_raw:
            source = "cloud"
        else:
            return None
    else:
        has_local = _is_int(local_value) and local_raw
        has_cloud = _is_cloud_form(cloud_value) and (
            isinstance(cloud_value, str) or not local_raw
        )
        if has_local == has_cloud:  # both spellings, or neither
            return None
        source, raw = ("local", local_value) if has_local else ("cloud", cloud_value)

    value = _volts(raw, source, spec)
    if value is None:
        return None
    return ReportedSetting(value=value, source=source, reported=raw)
