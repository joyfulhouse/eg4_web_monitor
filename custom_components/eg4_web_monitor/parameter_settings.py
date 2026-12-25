"""Logical parameter settings whose local and cloud spellings differ (#724).

pylxpweb's parameter cache for a HYBRID inverter holds whichever reader ran
last — the local transport's raw registers or the cloud's named parameters —
and a partial read carries the other representation forward. For most
settings both readers use the same name, so one cache key is one setting.
Two families of settings are spelled differently per source:

- packed schedule boundaries: one packed register locally (under a legacy
  alias chain), separate hour/minute strings from the cloud — and AC Charge
  registers 68-71's local names are ALSO the cloud's window-2 fields;
- the Start Discharge P_import threshold (register 116):
  ``HOLD_PTOUSER_START_DISCHARGE`` locally, ``HOLD_P_TO_USER_START_DISCHG``
  from the cloud.

With pylxpweb's per-setting freshness metadata (``parameter_freshness``)
the coordinator tracks acknowledged writes to these settings per REGISTER
(seed id :func:`setting_seed_id`), reads the setting from whichever
representation a read actually returned (:func:`read_setting`) and writes a
retained value back in the representation the published cache currently
holds (:func:`write_setting`). Without the metadata (older pylxpweb) none of
this is used and the per-key, type-guarded seeds apply.
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass
import importlib
import math
from typing import Any, Literal

from pylxpweb.constants import pack_time, unpack_time

from .const import SCHEDULE_TIME_TYPES, ScheduleTimeSpec
from .const.modbus import (
    PARAM_HOLD_P_TO_USER_START_DISCHG,
    PARAM_HOLD_PTOUSER_START_DISCHARGE,
)


def _freshness_type() -> type | None:
    """pylxpweb's ``ParameterFreshness``; None before that release (0.10.0b15)."""
    try:
        module = importlib.import_module("pylxpweb.parameter_freshness")
    except ImportError:
        return None
    freshness_type = getattr(module, "ParameterFreshness", None)
    return freshness_type if isinstance(freshness_type, type) else None


_FRESHNESS_TYPE = _freshness_type()

ParameterSourceName = Literal["local", "cloud"]

START_DISCHARGE_REGISTER = 116


def _schedule_window_suffix(spec: ScheduleTimeSpec, window: int) -> str:
    """Return the cloud parameter suffix for a schedule window.

    Classic families leave window 1 unsuffixed and suffix windows 2/3
    ``_1``/``_2``; the writeTime families number ALL windows ``_1..._N``
    (portal holdParam convention, live register probes). Single source for
    the scheme, shared by ``schedule_boundary_params`` and the writeTime
    composite param in ``EG4ScheduleTimeEntity``.
    """
    if spec.bare_first_window:
        return "" if window == 1 else f"_{window - 1}"
    return f"_{window}"


def schedule_boundary_params(
    spec: ScheduleTimeSpec, window: int, *, is_end: bool
) -> tuple[int, str, str]:
    """Return ``(register, cloud hour param, cloud minute param)`` for a boundary.

    Single source for the packed-register arithmetic and cloud param naming
    (window suffix scheme, Peak Shaving's interleaved LSP reads) shared by the
    schedule time entities, the schedule-state binary sensors, the
    clear-schedule buttons (#563) and the setting table below.

    Args:
        spec: The schedule type's declarative table entry.
        window: User-facing window number (1-N).
        is_end: False for the window start boundary, True for the end.

    Returns:
        The holding register address, the cloud hour parameter name and the
        cloud minute parameter name for the boundary.
    """
    register = spec.base_register + (window - 1) * 2 + (1 if is_end else 0)

    # Peak Shaving reports its schedule under the interleaved
    # LSP_HOLD_DIS_CHG_POWER_TIME_{n} params rather than the
    # {prefix}_{START|END}_{HOUR|MINUTE} convention.
    if spec.read_lsp_base is not None:
        lsp_base = spec.read_lsp_base + (window - 1) * 4 + (2 if is_end else 0)
        return (
            register,
            f"LSP_HOLD_DIS_CHG_POWER_TIME_{lsp_base}",
            f"LSP_HOLD_DIS_CHG_POWER_TIME_{lsp_base + 1}",
        )

    boundary = "END" if is_end else "START"
    suffix = _schedule_window_suffix(spec, window)
    return (
        register,
        f"{spec.cloud_prefix}_{boundary}_HOUR{suffix}",
        f"{spec.cloud_prefix}_{boundary}_MINUTE{suffix}",
    )


@dataclass(frozen=True)
class ParameterSetting:
    """One holding-register setting with per-source spellings.

    Attributes:
        register: Holding register address.
        local_keys: Local alias chain (first present int wins, like the
            schedule decoder).
        cloud_keys: Cloud names: ``(hour, minute)`` for a packed time, a
            single name for a plain integer.
        packed_time: True for a packed hour|minute schedule boundary.
        cloud_decimal: True when the portal's value can have decimals, for
            example ``"57.4"``. Read it with :func:`read_cloud_decimal`.
    """

    register: int
    local_keys: tuple[str, ...]
    cloud_keys: tuple[str, ...]
    packed_time: bool
    cloud_decimal: bool = False


def _build_settings() -> dict[int, ParameterSetting]:
    settings: dict[int, ParameterSetting] = {}
    for spec in SCHEDULE_TIME_TYPES:
        for window in range(1, spec.windows + 1):
            for is_end in (False, True):
                register, hour, minute = schedule_boundary_params(
                    spec, window, is_end=is_end
                )
                settings[register] = ParameterSetting(
                    register, spec.local_param_keys[register], (hour, minute), True
                )
    settings[START_DISCHARGE_REGISTER] = ParameterSetting(
        START_DISCHARGE_REGISTER,
        (PARAM_HOLD_PTOUSER_START_DISCHARGE,),
        (PARAM_HOLD_P_TO_USER_START_DISCHG,),
        False,
    )
    return settings


PARAMETER_SETTINGS: Mapping[int, ParameterSetting] = _build_settings()

# Name -> register, per naming. The same name can mean different registers
# (reg 68's local name is the cloud's window-2 start hour, reg 70).
LOCAL_SETTING_KEYS: Mapping[str, int] = {
    key: setting.register
    for setting in PARAMETER_SETTINGS.values()
    for key in setting.local_keys
}
CLOUD_SETTING_KEYS: Mapping[str, int] = {
    key: setting.register
    for setting in PARAMETER_SETTINGS.values()
    for key in setting.cloud_keys
}

_SEED_PREFIX = "@register:"


def setting_seed_id(register: int) -> str:
    """Write-seed id of a register-tracked setting (never a cache key)."""
    return f"{_SEED_PREFIX}{register}"


def setting_seed_register(seed_id: str) -> int | None:
    """Register of a register-tracked seed id, None for a plain cache key."""
    if not seed_id.startswith(_SEED_PREFIX):
        return None
    return int(seed_id[len(_SEED_PREFIX) :])


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def freshness_snapshot(inverter: Any) -> Any:
    """The inverter's freshness snapshot, or None (older pylxpweb / mocks)."""
    if _FRESHNESS_TYPE is None:
        return None
    freshness = getattr(inverter, "parameter_freshness", None)
    return freshness if isinstance(freshness, _FRESHNESS_TYPE) else None


def setting_source(
    freshness: Any, values: Mapping[str, Any], setting: ParameterSetting
) -> ParameterSourceName | None:
    """Representation the cache holds for ``setting``, or None when unknown.

    The library's record of the newest read of the register decides. Without
    it (metadata invalidated, register never read) the cache CONTENT decides:
    a readable cloud form or a readable local form, but not both. Whether a
    transport is attached says nothing about which form the cache holds, so
    it is never used. None can mean either both forms or neither.
    """
    source = (
        freshness.register_source(setting.register) if freshness is not None else None
    )
    if source == "local":
        return "local"
    if source == "cloud":
        return "cloud"
    if setting.cloud_decimal:
        cloud = read_cloud_decimal(values, setting) is not None
    else:
        cloud = read_setting(values, setting, "cloud") is not None
    local = read_setting(values, setting, "local") is not None
    if cloud and not local:
        return "cloud"
    if local and not cloud:
        return "local"
    return None


def _means(freshness: Any, key: str, source: str, register: int) -> bool:
    """Whether ``key``'s value is ``register`` in ``source`` naming (if known)."""
    if freshness is None:
        return True
    observation = freshness.observation(key)
    if observation is None:  # a seed-written key: the writer chose the naming
        return True
    return bool(
        observation.source == source and observation.register in (register, None)
    )


def read_setting(
    values: Mapping[str, Any],
    setting: ParameterSetting,
    source: ParameterSourceName,
    freshness: Any = None,
) -> int | None:
    """The setting's raw register value in ``source``'s representation.

    Returns None when ``values`` holds no plausible value in that
    representation. Packed times are returned packed.
    """
    try:
        if source == "local":
            for key in setting.local_keys:
                value: Any = values.get(key)
                if _is_int(value) and _means(freshness, key, "local", setting.register):
                    if setting.packed_time:
                        hour, minute = unpack_time(int(value))
                        if not (0 <= hour <= 23 and 0 <= minute <= 59):
                            return None
                    return int(value)
            return None
        fields: list[Any] = [values.get(key) for key in setting.cloud_keys]
        if not all(isinstance(field, str) for field in fields) or not all(
            _means(freshness, key, "cloud", setting.register)
            for key in setting.cloud_keys
        ):
            return None
        if setting.packed_time:
            hour, minute = int(fields[0]), int(fields[1])
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                return None
            return int(pack_time(hour, minute))
        return int(fields[0])
    except (TypeError, ValueError):
        return None


def read_cloud_decimal(
    values: Mapping[str, Any], setting: ParameterSetting, freshness: Any = None
) -> float | None:
    """The portal's value of a ``cloud_decimal`` setting, in the portal's unit.

    Like :func:`read_setting`, only a string counts as a portal value.
    """
    key = setting.cloud_keys[0]
    value = values.get(key)
    if not isinstance(value, str) or not _means(
        freshness, key, "cloud", setting.register
    ):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def write_setting(
    values: MutableMapping[str, Any],
    setting: ParameterSetting,
    raw: int,
    source: ParameterSourceName,
) -> None:
    """Write ``raw`` into ``values`` in ``source``'s representation only.

    Never writes the other representation, so no stale alias is created.
    A local packed value goes under every alias in the chain that holds an
    int (the decoder reads the first), else under the first alias not
    holding a cloud string (reg 68-71's first alias can be a cloud field).
    """
    if source == "cloud":
        if setting.packed_time:
            hour, minute = unpack_time(raw)
            values[setting.cloud_keys[0]] = f"{hour:02d}"
            values[setting.cloud_keys[1]] = f"{minute:02d}"
        else:
            values[setting.cloud_keys[0]] = str(raw)
        return
    holding = [key for key in setting.local_keys if _is_int(values.get(key))]
    if not holding:
        holding = [
            next(
                (
                    key
                    for key in setting.local_keys
                    if not isinstance(values.get(key), str)
                ),
                setting.local_keys[-1],
            )
        ]
    for key in holding:
        values[key] = raw


def canonical_setting_seeds(values: Mapping[str, Any]) -> dict[str, Any]:
    """Re-key a write's seed values: register-tracked settings by register.

    A schedule or Start Discharge write seeds its value in BOTH spellings
    (b15 path). With freshness metadata the setting is tracked once, by
    register, as its raw value: a raw int under a local alias wins; a cloud
    form is only used when no raw form came with the write. Every other key
    passes through unchanged.
    """
    raw_by_register: dict[int, int] = {}
    cloud_by_register: dict[int, dict[str, Any]] = {}
    passthrough: dict[str, Any] = {}
    for key, value in values.items():
        raw = getattr(value, "raw", value)  # DualFormSeed carries both forms
        register = LOCAL_SETTING_KEYS.get(key)
        if register is not None and _is_int(raw):
            raw_by_register.setdefault(register, int(raw))
            continue
        register = CLOUD_SETTING_KEYS.get(key)
        if register is not None and isinstance(value, str):
            cloud_by_register.setdefault(register, {})[key] = value
            continue
        passthrough[key] = value
    for register, fields in cloud_by_register.items():
        if register in raw_by_register:
            continue
        cloud_raw = read_setting(fields, PARAMETER_SETTINGS[register], "cloud")
        if cloud_raw is not None:
            raw_by_register[register] = cloud_raw
        else:
            passthrough.update(fields)
    return {
        **passthrough,
        **{setting_seed_id(reg): raw for reg, raw in raw_by_register.items()},
    }
