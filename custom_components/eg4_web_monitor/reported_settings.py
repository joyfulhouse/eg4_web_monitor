"""Read-only holding-register settings shown as reported (#626, #617).

Each spec describes one holding register exposed as a disabled-by-default
diagnostic sensor. The value is decoded with the #724 parameter-setting
machinery (:mod:`.parameter_settings`), so the sensor reads the parameter
cache the way the register-tracked settings do:

- the source is :func:`~.parameter_settings.setting_source`: pylxpweb's
  record of the register's newest read when the coordinator has one for the
  published dict (HTTP and attached-transport HYBRID reads), else the cache
  content (a readable cloud form or a readable local form, not both);
- the value is :func:`~.parameter_settings.read_setting` in that source's
  representation: a LOCAL read is the raw register word as an ``int`` (under
  pylxpweb's local name, or ``str(address)`` when it has none); a CLOUD read
  is the portal's value as a ``str`` and never an ``int``, because
  acknowledged write seeds (``note_parameters_written``) put raw local ints
  into the cache in place, including over a cloud-sourced value (review of
  #781);
- with freshness, a key that a newer read superseded, or one with no
  recorded provenance (for example a key a write seed added), is not used;
- without freshness, a content-derived LOCAL source also needs the
  coordinator to treat the cache as local-raw
  (:meth:`EG4DataUpdateCoordinator.params_are_local_raw`).

Anything else decodes to ``None`` and the entity is unavailable: no value is
shown whose representation is not established.

Known blind spots, kept deliberately:

- Cloud register 99 is never decoded. Its cloud representation (volts or
  decivolts, integer or decimal) has not been captured, so a cloud-sourced
  register 99 is unavailable rather than scaled by a guess. Local raw reads
  (÷10) are unaffected. A captured portal value of
  ``HOLD_LEAD_ACID_CHARGE_VOLTAGE_REF`` next to the portal's displayed value
  would establish the format; cloud-only users can attach the
  ``capture_evidence`` bundle (PR #778), whose ``parameters.<serial>.keys``
  section carries the raw portal value with that PR's per-key values.
- A cloud value is parsed as an integer string, as :func:`read_setting` does
  for every register-tracked setting. A decimal cloud string such as
  ``"140.0"`` is unavailable rather than reinterpreted.
- Register 22 local raw words are divided by ten without masking. pylxpweb's
  table notes the register "also carries LSP function bits"; the shipped PV
  Start Voltage number does not mask either, so a set high bit shows as an
  implausibly large value flagged ``outside_control_range`` rather than as a
  silently cleaned one.
- While a cloud-fallback write seed overlays a cloud-sourced register 22,
  the sensor is unavailable (the raw seed is not cloud form).
- Nothing here asserts what register 99 *means*. Its name follows
  pylxpweb's canonical definition (``charge_voltage_ref``); any association
  with a portal control is unproven (#626).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .const.limits import PV_START_VOLTAGE_READ_MAX, PV_START_VOLTAGE_READ_MIN
from .const.modbus import PARAM_HOLD_START_PV_VOLT
from .parameter_settings import (
    ParameterSetting,
    ParameterSourceName,
    read_setting,
    setting_source,
)


@dataclass(frozen=True)
class ReportedSettingSpec:
    """One holding register exposed read-only as reported.

    Attributes:
        key: Sensor key: translation key and unique-id suffix.
        setting: The register and its per-source spellings.
        cloud_decodable: Whether a cloud-sourced value has an established
            representation. False shows a cloud-sourced register as
            unavailable.
        control_range: The matching control's display window ``(min, max)``
            in volts, for the ``outside_control_range`` flag; None when there
            is no such control.
        icon: MDI icon.
    """

    key: str
    setting: ParameterSetting
    cloud_decodable: bool
    control_range: tuple[float, float] | None
    icon: str

    @property
    def register(self) -> int:
        """Holding register address."""
        return self.setting.register

    @property
    def local_key(self) -> str:
        """Key a local raw read stores the register word under."""
        return self.setting.local_keys[0]

    @property
    def cloud_key(self) -> str:
        """The cloud named parameter for the register."""
        return self.setting.cloud_keys[0]


@dataclass(frozen=True)
class ReportedSetting:
    """A decoded reading: volts, where it came from, and the value as stored."""

    value: float
    source: ParameterSourceName
    reported: Any


CHARGE_VOLTAGE_REFERENCE = ReportedSettingSpec(
    key="register_99_charge_voltage_reference",
    # pylxpweb has no local name for register 99, so local reads surface it
    # under the raw address key (guarded by tests).
    setting=ParameterSetting(
        99, ("99",), ("HOLD_LEAD_ACID_CHARGE_VOLTAGE_REF",), packed_time=False
    ),
    cloud_decodable=False,
    control_range=None,
    icon="mdi:battery-charging-outline",
)

PV_START_VOLTAGE_REPORTED = ReportedSettingSpec(
    key="reported_pv_start_voltage",
    # One spelling in both sources: the local raw int and the cloud string.
    # The cloud returns already-scaled volts (registers.md H22).
    setting=ParameterSetting(
        22,
        (PARAM_HOLD_START_PV_VOLT,),
        (PARAM_HOLD_START_PV_VOLT,),
        packed_time=False,
    ),
    cloud_decodable=True,
    control_range=(PV_START_VOLTAGE_READ_MIN, PV_START_VOLTAGE_READ_MAX),
    icon="mdi:solar-power-variant",
)

REPORTED_SETTING_SPECS: tuple[ReportedSettingSpec, ...] = (
    CHARGE_VOLTAGE_REFERENCE,
    PV_START_VOLTAGE_REPORTED,
)


def _library_freshness(freshness: Any) -> Any:
    """``freshness`` when it is a usable library record, else None."""
    if freshness is None or not callable(getattr(freshness, "register_source", None)):
        return None
    return freshness


def _is_current(freshness: Any, key: str) -> bool:
    """Whether pylxpweb records ``key`` as the newest read of its register."""
    is_current = getattr(freshness, "is_current", None)
    return callable(is_current) and is_current(key) is True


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
    library = _library_freshness(freshness)
    setting = spec.setting

    source = setting_source(library, params, setting)
    if source is None:
        return None
    if source == "cloud" and not spec.cloud_decodable:
        return None
    if source == "local" and library is None and not local_raw:
        return None

    raw = read_setting(params, setting, source, library)
    if raw is None:
        return None
    key = spec.local_key if source == "local" else spec.cloud_key
    if library is not None and not _is_current(library, key):
        return None

    value = round(raw / 10.0, 1) if source == "local" else float(raw)
    return ReportedSetting(value=value, source=source, reported=params.get(key))
