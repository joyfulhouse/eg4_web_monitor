"""Utility functions for EG4 Inverter integration."""

import logging
import re
import time
import zoneinfo
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, Protocol

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.util import dt as dt_util
from pylxpweb.constants import (
    DEVICE_TYPE_CODE_LXP_LB,
    DEVICE_TYPE_CODE_PV_SERIES,
    DEVICE_TYPE_CODE_SNA,
    DEVICE_TYPE_CODE_SNA_12000XP,
    DEVICE_TYPE_CODE_SNA_6000XP,
)
from pylxpweb.exceptions import LuxpowerError, WrongDeviceKindError

from . import repair_registry as ir

if TYPE_CHECKING:
    from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
    from .coordinator import EG4DataUpdateCoordinator

from .const import (
    BATTERY_KEY_PREFIX,
    BATTERY_KEY_SEPARATOR,
    BATTERY_KEY_SHORT_PREFIX,
    DEVICE_TYPE_GRIDBOSS,
    DEVICE_TYPE_INVERTER,
    DOMAIN,
    INVERTER_FAMILY_EG4_HYBRID,
    INVERTER_FAMILY_EG4_OFFGRID,
    INVERTER_FAMILY_LXP,
    LOAD_ENERGY_SENSORS,
    MANUFACTURER,
)

_LOGGER = logging.getLogger(__name__)


class _StatisticsTimezoneCoordinator(Protocol):
    """Coordinator surface required for station-timezone resolution."""

    station: Any


def _get_station_timezone(coordinator: _StatisticsTimezoneCoordinator) -> Any:
    """Get station timezone from coordinator.

    Args:
        coordinator: The coordinator

    Returns:
        Timezone object or None
    """
    # Try to get timezone from station data
    if coordinator.station:
        tz_str = getattr(coordinator.station, "timezone", None)
        if tz_str:
            try:
                # Parse timezone string like "GMT -8" or "America/Los_Angeles"
                if tz_str.startswith("GMT"):
                    # Convert "GMT -8" to UTC offset
                    offset_str = tz_str.replace("GMT", "").strip()
                    offset_hours = int(offset_str)
                    return dt_util.get_time_zone(f"Etc/GMT{-offset_hours:+d}")
                return zoneinfo.ZoneInfo(tz_str)
            except Exception:
                pass

    return None


def _is_fixed_offset_timezone(tz: Any) -> bool:
    """Return True for zones without DST rules.

    ``_get_station_timezone()`` parses cloud strings like "GMT -8" into
    ``Etc/GMT±N`` zoneinfo zones; plain ``datetime.timezone`` offsets have
    no ``key`` attribute at all. Genuine IANA zones (e.g.
    "America/Los_Angeles", "Asia/Kathmandu") keep their own key and are
    not considered fixed.
    """
    key = getattr(tz, "key", None)
    return key is None or str(key).startswith("Etc/")


def _resolve_statistics_timezone(coordinator: _StatisticsTimezoneCoordinator) -> Any:
    """Pick the timezone used to place daily statistics rows.

    Prefer Home Assistant's configured (IANA, DST-aware) timezone whenever
    the station timezone is unknown, unparsable (e.g. "GMT +5:30"), or a
    fixed offset — fixed offsets would drift daily rows to 01:00 local
    for half the year under DST. The HA instance lives at the plant in
    essentially all deployments, so its timezone is the best DST-aware
    proxy. A genuine IANA station timezone is used as-is.
    """
    station_tz = _get_station_timezone(coordinator)
    if station_tz is None or _is_fixed_offset_timezone(station_tz):
        return dt_util.DEFAULT_TIME_ZONE
    return station_tz


def _resolve_chart_day_timezone(coordinator: _StatisticsTimezoneCoordinator) -> Any:
    """Pick the timezone used to select cloud chart calendar dates.

    Unlike the statistics resolver, a fixed station offset defines the plant's
    calendar day without causing DST row-placement drift, so prefer every valid
    station timezone and use Home Assistant's timezone only as a fallback.
    Keep these resolvers separate: they solve different timezone problems.
    """
    return _get_station_timezone(coordinator) or dt_util.DEFAULT_TIME_ZONE


# Only detected families may grant inverter controls.
CONTROL_CAPABLE_FAMILIES: frozenset[str] = frozenset(
    {
        INVERTER_FAMILY_EG4_OFFGRID,
        INVERTER_FAMILY_EG4_HYBRID,
        INVERTER_FAMILY_LXP,
    }
)


def _wrong_device_cause(err: BaseException) -> Exception | None:
    """Return pylxpweb's wrong-device error if it is what caused ``err``.

    pylxpweb raises it before it sends a named write that belongs to the other
    kind of device (GridBOSS or inverter).
    """
    cause: BaseException | None = err
    while cause is not None:
        if isinstance(cause, WrongDeviceKindError):
            return cause
        cause = cause.__cause__
    return None


def _emit_v4_write_telemetry(
    coordinator: Any,
    serial: str,
    action_name: str,
    *,
    route_used: str,
    status: str,
    start_ns: int,
) -> None:
    """Emit a bounded opt-in OTel write span when v4 telemetry is enabled."""
    from .telemetry import EG4TelemetryPipeline

    telemetry = getattr(coordinator, "telemetry", None)
    if not isinstance(telemetry, EG4TelemetryPipeline) or not telemetry.enabled:
        return
    get_profile = getattr(coordinator, "get_device_profile", None)
    if not callable(get_profile):
        return
    try:
        profile = get_profile(serial)
        telemetry.record_control_write(
            serial=serial,
            profile=profile,
            field_key=action_name,
            address=None,
            before_raw=None,
            after_raw=None,
            route_used=route_used,
            status=status,
            verified=status in ("ok", "fallback_cloud"),
            latency_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
        )
    except Exception:  # noqa: BLE001 - telemetry must never interfere with control writes
        return


async def async_write_with_cloud_fallback(
    coordinator: "EG4DataUpdateCoordinator",
    serial: str,
    action_name: str,
    *,
    local_write: Callable[[], Awaitable[Any]],
    cloud_write: Callable[[], Awaitable[Any]] | None = None,
    local_values: dict[str, Any] | None = None,
    local_write_blocked_reason: str | None = None,
    skip_if_unchanged: bool = False,
) -> None:
    """Attempt a local register write, falling back to the cloud API.

    Shared by switch, time, number, select, and coordinator control paths so
    transport attachment, link-down short-circuiting, and cloud fallback use
    one policy. pylxpweb keeps a transport attached while its link is down
    (``transport_link_down`` — ordinary reads keep probing for recovery), so
    attachment alone cannot safely choose the write route.

    Semantics:

    - Local transport attached, link believed up: try ``local_write`` first;
      on ``HomeAssistantError`` retry via ``cloud_write`` when a cloud client
      exists (both paths set absolute state, so a double-write is safe).
      Without a cloud client the local error propagates unchanged, so
      LOCAL-only installs keep their existing error behavior.
      The one exception: pylxpweb refused the setting because it belongs to
      the other kind of device (#827). The cloud would write the same wrong
      setting without that check.
    - Local transport attached but pylxpweb reports the link DOWN: go straight
      to the cloud instead of waiting out a doomed Modbus timeout. Reads keep
      probing the link each poll cycle, so recovery re-enables local writes.
    - No local transport: cloud path, or the standard no-transport error.
    - ``local_write_blocked_reason`` set: the local path is never attempted,
      regardless of transport state — the write lands via the cloud (with the
      usual ``local_values`` cache seed) or raises the given reason. This is
      the cloud-only route for parameters whose local register write is
      hardware-unverified on the target family (#558): a wrong-but-writable
      register is firmware-ACKed and reads back the written value, so no
      post-write readback can detect a wrong name→register mapping (#476) —
      not attempting the write is the only safe policy until it is
      hardware-confirmed.

    Args:
        coordinator: The data update coordinator (transport + cloud access).
        serial: Device serial number the write targets.
        action_name: Human-readable action label for log messages.
        local_write: Coroutine factory performing the local register write.
        cloud_write: Coroutine factory performing the equivalent cloud write,
            or None when the action has no cloud path (raw-register-only
            controls) — local errors then propagate unchanged.
        local_write_blocked_reason: When not None, the local write path is
            disabled and this string becomes the ``HomeAssistantError`` raised
            if no cloud path exists (actionable, caller-crafted — it should
            say WHY the local route is unsafe and what the user can do).
        local_values: The written parameters in the LOCAL-RAW representation
            the attached-transport cache uses. When the write lands via the
            cloud path while a local transport is attached, these are merged
            into the coordinator's parameter cache
            (:meth:`EG4DataUpdateCoordinator.note_parameters_written`) so the
            entity converges on the written value — the follow-up parameter
            refresh cannot read locally on a down link (LOCAL-only: skipped
            by pylxpweb; HYBRID: cloud re-read can lag or fail), and without
            the seed the entity would revert to the stale pre-write cache
            value once its optimistic state clears. A setting whose cloud
            form lives under another name may add that form as a ``str``
            (or a ``DualFormSeed`` where one name carries both); the
            coordinator merges each value only over a value of the same
            representation (``resolve_parameter_seed``, #724).

    Raises:
        HomeAssistantError: If all available write paths fail, or none exist.
    """
    start_ns = time.monotonic_ns()
    target = control_target(coordinator, serial)
    if target is None:
        raise HomeAssistantError("Inverter control is no longer supported")
    if (
        skip_if_unchanged
        and local_values
        and getattr(coordinator, "params_are_local_raw", lambda _s: False)(serial)
        is True
    ):
        cached_params = (coordinator.data or {}).get("parameters", {}).get(serial)
        if isinstance(cached_params, Mapping) and all(
            key in cached_params
            and type(cached_params[key]) is type(expected)
            and cached_params[key] == expected
            for key, expected in local_values.items()
        ):
            _LOGGER.debug(
                "Skipping unchanged write for %s on device %s (cached raw already matches)",
                action_name,
                serial,
            )
            _emit_v4_write_telemetry(
                coordinator,
                serial,
                action_name,
                route_used="noop",
                status="unchanged",
                start_ns=start_ns,
            )
            return
    local_attached = coordinator.has_local_transport(serial)
    cloud_available = cloud_write is not None and coordinator.has_http_api()
    local_failed = False
    if local_write_blocked_reason is not None:
        if not cloud_available:
            raise HomeAssistantError(local_write_blocked_reason)
        _LOGGER.debug(
            "Local write path disabled for %s on device %s; using the cloud API: %s",
            action_name,
            serial,
            local_write_blocked_reason,
        )
    elif local_attached:
        if cloud_available and coordinator.is_transport_link_down(serial):
            local_failed = True
            _LOGGER.warning(
                "Local transport link is down for device %s; writing %s via "
                "the cloud API",
                serial,
                action_name,
            )
        else:
            try:
                await local_write()
                _emit_v4_write_telemetry(
                    coordinator,
                    serial,
                    action_name,
                    route_used="local",
                    status="ok",
                    start_ns=start_ns,
                )
                return
            except HomeAssistantError as err:
                if (wrong_device := _wrong_device_cause(err)) is not None:
                    raise HomeAssistantError(
                        f"{wrong_device} Check that the local connection of "
                        f"{serial} leads to that device."
                    ) from err
                if not cloud_available:
                    raise
                if control_target(coordinator, serial) != target:
                    raise HomeAssistantError(
                        "Control target changed during local write"
                    )
                local_failed = True
                _LOGGER.warning(
                    "Local transport write failed for %s on device %s, "
                    "falling back to cloud API",
                    action_name,
                    serial,
                )
    if cloud_available and cloud_write is not None:
        # The link may recover while the portal is acknowledging the edit.
        link_was_down = (
            local_attached
            and bool(local_values)
            and coordinator.is_transport_link_down(serial)
        )
        try:
            await cloud_write()
        except LuxpowerError as err:
            raise HomeAssistantError(
                f"Failed to set {action_name} via cloud API: {err}"
            ) from err
        _emit_v4_write_telemetry(
            coordinator,
            serial,
            action_name,
            route_used="cloud",
            status="fallback_cloud" if local_failed else "ok",
            start_ns=start_ns,
        )
        if local_attached and local_values:
            # Cloud fallback with an attached local transport: seed the
            # (local-raw) parameter cache with the acknowledged write so
            # the entity shows the new value even though the local param
            # re-read is skipped/unreliable while the link is down.
            coordinator.note_parameters_written(serial, local_values)
            if link_was_down or coordinator.is_transport_link_down(serial):
                coordinator.note_outage_parameter_write(serial)
        return
    raise HomeAssistantError(
        "No local transport or cloud API available for parameter write."
    )


#: How messages name the portal. Luxpower owners have their own.
PORTAL = "EG4 or Luxpower portal"

#: Holding register 20 (``HOLD_PV_INPUT_MODE``): the eight known PV input modes.
PV_INPUT_MODE_REGISTER = 20
PV_INPUT_MODE_MAX = 7
PV_INPUT_MODE_PORTAL_HINT = f"You can change it in the {PORTAL}."
PV_INPUT_MODE_UNKNOWN_OUTCOME = (
    "PV input mode may or may not have changed: the write was sent but not "
    f"confirmed, and it will not be repeated. Check the mode in the {PORTAL}"
)


def decode_pv_input_mode(raw: Any) -> int | None:
    """Return the PV input mode for a raw register-20 value, or None.

    Fail-closed decode (#798). Only the two wire forms are accepted: a local
    register ``int`` and the portal's decimal ``str`` (e.g. ``"4"``). Only an
    exact 0-7 is a known mode. Anything else is unrecognized: an
    out-of-range word such as the 512 (0x0200) that LXP-LB-BR units read (only
    :func:`displayed_pv_input_mode` interprets it, and only for display), a
    bool, a float or Decimal, a non-decimal string. Register 20's per-model
    layout is ungraded, so a value outside 0-7 may carry bits this
    integration does not understand; it is never masked or guessed.
    """
    if type(raw) is int:
        value = raw
    elif type(raw) is str:
        text = raw.strip()
        # Bounded: a mode needs one digit; a long digit string must not reach
        # int() (Python's int max str digits limit raises ValueError).
        if not (0 < len(text) <= 5 and text.isascii() and text.isdecimal()):
            return None
        value = int(text)
    else:
        return None
    return value if 0 <= value <= PV_INPUT_MODE_MAX else None


def displayed_pv_input_mode(
    raw: Any, target: tuple[str, int | None] | None, firmware: Any
) -> int | None:
    """The mode to SHOW for a raw word :func:`decode_pv_input_mode` rejects.

    Never use this to allow a write. ``target`` is :func:`control_target`'s.

    The conditions are where this was seen, not a known cause. In #798 an
    LXP-LB-BR (type code 44, firmware EAAB-2A2B) read 0x0200-0x0207 for the
    portal's modes 0-7, so the low byte is the mode there. A second unit at the
    site also reads 0x0200. Both read plain 0 on EAAB-2728 (#603). What the 0x02
    means is unknown. Other type codes, firmware and high bytes stay unknown.
    """
    if (
        type(raw) is not int
        or target != (INVERTER_FAMILY_LXP, DEVICE_TYPE_CODE_LXP_LB)
        or not isinstance(firmware, str)
        or firmware.upper() != "EAAB-2A2B"
        or raw >> 8 != 0x02
    ):
        return None
    return decode_pv_input_mode(raw & 0xFF)


#: Why no off-grid inverter's mode is changed from Home Assistant, on any route.
#: Off-grid firmware gives the values other meanings than the eight modes above:
#: in one 12000XP image (CEAA-05) and one 6000XP image (CCAA-xx15), a settings
#: check later turns a stored 1 or 2 into 4, and 5 or more is refused; the
#: 12000XP's own menu calls 0 "DC source input" and 3 "Same for 2 MPPTs"
#: (static analysis, pylxpweb #454). Nothing was tried on a real XP, and no
#: SNA PRO-EU firmware was checked. Bringing 0, 3 and 4 back: #815.
PV_INPUT_MODE_OFFGRID_REFUSAL = (
    "Home Assistant can't change it on EG4 off-grid inverters, because the "
    "setting's values have different or unconfirmed meanings on these models"
)


def pv_input_mode_local_refusal(
    target: tuple[str, int | None], firmware: str
) -> str | None:
    """Why the mode may not be written locally to ``target``, or None.

    ``target`` is :func:`control_target`'s (family, device type code).
    ``firmware`` is the code just read from the inverter; it only matters for
    LXP units, and "" means unknown.

    - EG4 hybrids: the vendor documents all eight modes.
    - LXP: only with a known device type code and FAAB application 0x27
      firmware (the first two digits). Code
      analysis of such an image shows register 20 is exactly 0-7 there and
      refuses anything else (pylxpweb #454). Some 18kPVs run it while
      reporting LXP type code 44. Other LXP units are refused: the LXP-LB-BR
      units in #798 keep 0x02 above the mode, whose meaning is unknown (see
      :func:`displayed_pv_input_mode`), and three published lists
      give the values different meanings, with nothing tying a list to a type
      code (pylxpweb docs/registers/REGISTERS.md, H20). US units can't be told
      from BR ones: the portal calls a BR unit "LXP-LB-US 10K" too, and no
      capture is known to come from a US unit.
    - EG4 off-grid: never (``PV_INPUT_MODE_OFFGRID_REFUSAL``).

    To allow another LXP model we need, from a confirmed unit, its firmware
    code, model word (registers 0-1), and raw register 20 before and after
    mode changes made in the EG4 portal.
    """
    family, code = target
    if family == INVERTER_FAMILY_EG4_HYBRID:
        return None
    if family == INVERTER_FAMILY_LXP:
        if code is None:
            return (
                "it can't be changed locally on this Luxpower inverter, because "
                "its device type code isn't known"
            )
        if re.fullmatch(r"(?i)FAAB-27[0-9A-F]{2}", firmware):
            return None
        return (
            "it can't be changed locally on Luxpower inverters with this "
            f"firmware ({firmware or 'unknown'}), because what the setting's "
            "values mean on them isn't known well enough"
        )
    return PV_INPUT_MODE_OFFGRID_REFUSAL


class PVInputModeObservation:
    """Raw register-20 words seen by one verified local write (#798).

    Filled in by ``EG4DataUpdateCoordinator.write_pv_input_mode_verified``
    from reads made on the same bus lease as the write, so the caller can
    tell a safety refusal from a transport failure (the coordinator's write
    shell re-raises both as ``HomeAssistantError``) and verify the write
    without consulting the shared parameter cache.
    """

    def __init__(self) -> None:
        """Start with nothing observed."""
        #: Raw word read on the lease before the write (None: not read).
        self.before: int | None = None
        #: Another type of device answered, the fresh word was unrecognized, or
        #: the target changed: no write.
        self.refused: bool = False
        #: The FC06 frame was handed to the transport. From here on the
        #: inverter may have applied it, even if no acknowledgement arrives.
        self.dispatched: bool = False
        #: The transport reported the write acknowledged.
        self.written: bool = False
        #: Raw word read back on the lease after the write (None: unread).
        self.after: int | None = None


def control_target(
    coordinator: "DataUpdateCoordinator[dict[str, Any]]", serial: str
) -> tuple[str, int | None] | None:
    """Identify the current write target independently of model labels."""
    device = (coordinator.data or {}).get("devices", {}).get(serial, {})
    if device.get("type") == DEVICE_TYPE_GRIDBOSS:
        return DEVICE_TYPE_GRIDBOSS, None
    if device.get("type") != DEVICE_TYPE_INVERTER or not is_supported_control_model(
        device
    ):
        return None
    features = device["features"]
    return features["inverter_family"], features.get("device_type_code")


def is_supported_control_model(device_data: dict[str, Any]) -> bool:
    """Require a detected control family. Model names only inform sensors."""
    features = device_data.get("features") or {}
    family = features.get("inverter_family")
    if family not in CONTROL_CAPABLE_FAMILIES or features.get("family_source"):
        return False
    if "device_type_code" in features:
        from pylxpweb.devices.inverters import DEVICE_TYPE_CODE_TO_FAMILY

        code = features["device_type_code"]
        return type(code) is int and DEVICE_TYPE_CODE_TO_FAMILY.get(code) == family
    return True


def is_offgrid_family(device_data: dict[str, Any]) -> bool:
    """Return True when a device is positively identified as EG4_OFFGRID.

    Fails open (False) when features are missing or the family is unknown, so
    family-based suppression never removes entities from devices that were
    not positively identified as 12000XP/6000XP-class hardware.
    """
    features = device_data.get("features") or {}
    return bool(features.get("inverter_family") == INVERTER_FAMILY_EG4_OFFGRID)


def is_positively_non_offgrid_family(device_data: dict[str, Any]) -> bool:
    """True only when the family is positively resolved as NOT EG4_OFFGRID.

    Fails CLOSED: missing features, an empty value, or UNKNOWN all return
    False. This is the write-routing polarity for the #558 protected
    registers — hardware-unverified local writes are permitted only on a
    unit positively identified as a family where the write is safe; an
    unidentified unit might BE an off-grid inverter, so it degrades to the
    cloud-only route (#476 precedent). Contrast :func:`is_offgrid_family`,
    which fails OPEN and gates entity CREATION/suppression — removing
    entities needs positive identification, refusing an unverified write
    needs the opposite.
    """
    features = device_data.get("features") or {}
    family = str(features.get("inverter_family") or "")
    return (
        is_supported_control_model(device_data)
        and family != INVERTER_FAMILY_EG4_OFFGRID
    )


# The largest captured CCAA start was 60 minutes (#745).
CCAA_START_MAX = 60


@asynccontextmanager
async def quick_charge_transaction(
    coordinator: "EG4DataUpdateCoordinator", serial: str
) -> AsyncIterator[None]:
    """A queued action must never migrate to another device or write path."""

    def identity() -> tuple[Any, ...]:
        device = (coordinator.data or {}).get("devices", {}).get(serial, {})
        features = device.get("features") or {}
        inverter = coordinator.get_inverter_object(serial)
        if device.get("serial", serial) != serial or device.get("error"):
            raise HomeAssistantError("Quick Charge device identity unavailable")
        return (
            features.get("inverter_family"),
            features.get("device_type_code"),
            features.get("family_source"),
            device.get("model"),
            device.get("firmware_version"),
            inverter,
            getattr(inverter, "transport", None),
            coordinator.has_http_api(),
        )

    before = identity()
    async with coordinator.control_transaction_lock(serial, "quick_charge"):
        if identity() != before:
            raise HomeAssistantError("Quick Charge device changed while waiting")
        yield


_FAAB_27 = re.compile(r"FAAB-(?:[0-9A-F]{2})?27[0-9A-F]{2}", re.IGNORECASE)


def has_two_pv_inputs(
    features: Mapping[str, Any] | None, firmware: str | None
) -> bool | None:
    """Whether an inverter is a 12000XP, which has two PV inputs (#821).

    Its CEAA firmware always reads 0 for the PV3 voltage, and its menu calls PV
    input mode 3 "Same for 2 MPPTs". The type code alone is not enough: code 54
    may cover other units. The 6000XP runs CCAA firmware and is not included.

    Returns:
        None while the type code, or the firmware that has to confirm it, is not
        known (yet).
    """
    code = (features or {}).get("device_type_code")
    if not code:
        return None
    if code not in (DEVICE_TYPE_CODE_SNA, DEVICE_TYPE_CODE_SNA_12000XP):
        return False
    version = known_firmware_version({"firmware_version": firmware})
    return None if version is None else version.upper().startswith("CEAA-")


def is_12kpv(features: Mapping[str, Any] | None, model: object) -> bool:
    """Whether an inverter is known to be a 12kPV, which has two PV inputs.

    It shares type code 2092 with the 18kPV, which has three. Only the power rating
    in HOLD_MODEL tells them apart. pylxpweb derives the model name and, from 0.11,
    the number of PV inputs from it; the portal sends the name. False also means
    "not known": without a rating, the name is the default, 18KPV.
    """
    device = features or {}
    code = device.get("device_type_code")
    if code and code != DEVICE_TYPE_CODE_PV_SERIES:
        return False
    if str(model or "").upper() == "12KPV":
        return True
    return bool(code) and device.get("pv_string_count") == 2


def is_type_44_with_faab_27(
    features: Mapping[str, Any] | None, firmware: str | None
) -> bool | None:
    """Whether an inverter reports Luxpower's code 44 but runs FAAB-27 firmware.

    Some 18kPVs do (#728). Their family is LXP, but in this firmware I131 is a
    directional power and I132 a counter, not the apparent power per leg (#548).
    The other known units with code 44 run EAAB firmware. FAAB-25 is not
    included, because only a FAAB-27 image was analysed.

    Returns:
        None while the type code, or the firmware of a unit with code 44, is not
        known (yet).
    """
    code = (features or {}).get("device_type_code")
    if not code:
        return None
    if code != DEVICE_TYPE_CODE_LXP_LB:
        return False
    version = known_firmware_version({"firmware_version": firmware})
    # Four digits, or six from the portal; the last four start with the version.
    return None if version is None else bool(_FAAB_27.fullmatch(version))


_LXP_LB_BR_SERIAL = re.compile(r"[0-9A-Z]{4}0T[0-9A-Z]{4}", re.ASCII | re.IGNORECASE)


def has_lxp_lb_br_serial(serial: str) -> bool:
    """Whether a complete serial number has the product code of an LXP-LB-BR.

    Old entries can hold a serial that was typed by hand, with spaces around it.
    """
    return bool(_LXP_LB_BR_SERIAL.fullmatch(serial.strip()))


def is_lxp_lb_br(
    features: Mapping[str, Any] | None, firmware: str | None, serial: str
) -> bool | None:
    """Whether an inverter is an LXP-LB-BR, which has two PV inputs (#853).

    Some 18kPVs, which have three, report type code 44 too (#728). They run FAAB
    firmware, and characters 5 and 6 of their serial number are 67, not 0T. The
    portal calls an LXP-LB-BR "LXP-LB-US 10K", so the name doesn't help. All three
    have to match, because a wrong answer would remove sensors that work.

    Returns:
        None while the type code, or the firmware that has to confirm it, is not
        known (yet).
    """
    code = (features or {}).get("device_type_code")
    if not code:
        return None
    if code != DEVICE_TYPE_CODE_LXP_LB or not has_lxp_lb_br_serial(serial):
        return False
    version = known_firmware_version({"firmware_version": firmware})
    return None if version is None else version.upper().startswith("EAAB-")


_CEAA_0709 = re.compile(r"CEAA-(?:[0-9A-F]{2})?0709", re.IGNORECASE)


def lacks_load_energy_registers(
    features: Mapping[str, Any] | None, firmware: str | None
) -> bool | None:
    """Whether I171-I173 (served load energy) are missing locally (#818).

    The 12000XP firmware ceaa-0709 has no such registers, but answers 0 instead
    of an error. Other off-grid firmware was not checked.
    """
    version = known_firmware_version({"firmware_version": firmware})
    return None if version is None else bool(_CEAA_0709.fullmatch(version))


def drop_missing_load_energy(
    sensors: dict[str, Any], features: Mapping[str, Any]
) -> None:
    """Take out the 0 that stands for a missing register."""
    if features.get("no_local_load_energy"):
        for key in LOAD_ENERGY_SENSORS:
            sensors[key] = None


# What the family does not tell, but the type code and the firmware together do.
# The name of each rule is also the feature that apply_firmware_rules sets.
FIRMWARE_RULES: dict[
    str, Callable[[Mapping[str, Any] | None, str | None], bool | None]
] = {
    "two_pv_inputs": has_two_pv_inputs,
    "no_eps_apparent_power_per_leg": is_type_44_with_faab_27,
    # The same answer once more, because the first poll of a local entry also sets
    # the one above for every unit with code 44.
    "type_44_with_faab_27": is_type_44_with_faab_27,
    "no_local_load_energy": lacks_load_energy_registers,
}


def _all_answers(
    device: Mapping[str, Any] | None, firmware: str | None, serial: str
) -> dict[str, bool | None]:
    """Return the answer of each rule. None means not known (yet)."""
    return {name: rule(device, firmware) for name, rule in FIRMWARE_RULES.items()} | {
        "is_lxp_lb_br": is_lxp_lb_br(device, firmware, serial)
    }


def _complete_answers(
    device: Mapping[str, Any] | None, firmware: str | None, serial: str
) -> dict[str, bool]:
    """Return the answers for which type code and firmware are both known."""
    if known_firmware_version({"firmware_version": firmware}) is None:
        return {}
    answers = _all_answers(device, firmware, serial)
    return {name: answer for name, answer in answers.items() if answer is not None}


def has_no_pv3(features: Mapping[str, Any] | None) -> bool:
    """Whether apply_firmware_rules found a model with only two PV inputs."""
    known = features or {}
    return any(
        known.get(name) for name in ("two_pv_inputs", "is_12kpv", "is_lxp_lb_br")
    )


def stored_firmware_answers(
    transports: Iterable[Mapping[str, Any]],
) -> dict[str, dict[str, bool]]:
    """Return the answers that the config entry already gives, by serial."""
    return {
        str(item.get("serial")): _complete_answers(
            item, item.get("firmware_version"), str(item.get("serial"))
        )
        | ({"is_12kpv": True} if is_12kpv(item, item.get("model")) else {})
        for item in transports
    }


def apply_firmware_rules(
    answers: dict[str, dict[str, bool]],
    serial: str,
    features: dict[str, Any],
    firmware: str | None,
    model: object = None,
) -> dict[str, bool | None]:
    """Set the features that the rules confirm, and return every answer.

    ``answers`` holds the last answers for each serial. Only a type code and a
    firmware version that are both known replace them, so a failed read of either
    changes nothing. A 12kPV stays one until another type code is read, because a
    failed read of its rating looks like an 18kPV. It has its own answer, because
    ``two_pv_inputs`` also selects how the consumption of a 12000XP is calculated.
    """
    known = answers.setdefault(serial, {})
    known.update(_complete_answers(features, firmware, serial))
    if is_12kpv(features, model):
        known["is_12kpv"] = True
    elif features.get("device_type_code") not in (None, 0, DEVICE_TYPE_CODE_PV_SERIES):
        known.pop("is_12kpv", None)
    result = {
        name: known.get(name, answer)
        for name, answer in _all_answers(features, firmware, serial).items()
    }
    result["is_12kpv"] = known.get("is_12kpv", False)
    features.update({name: True for name, answer in result.items() if answer})
    if has_no_pv3(features):
        features["pv_string_count"] = 2  # pylxpweb may assume three (#821)
    return result


def uses_h233_quick_charge(device_data: dict[str, Any]) -> bool:
    """A stale hybrid family must never override XP identity (#739)."""
    firmware = str(device_data.get("firmware_version") or "").strip().lower()
    model = str(device_data.get("model") or "").upper()
    return (
        is_positively_non_offgrid_family(device_data)
        and not firmware.startswith(("ccaa", "ceaa"))
        and not re.search(r"\d+K?XP\b", model)
    )


# The one unit whose own display confirmed a local H68 write (#766). Live
# reads must return exactly these before the FC06 is sent.
H68_TESTED_MODEL = "EG4-15KXP"
H68_TESTED_FIRMWARE = "ceaa-0709"
# The reporter's raw H7-H10. The string decode drops H9's low byte and H10's
# high byte, so the live check compares the words themselves.
H68_TESTED_FIRMWARE_PREFIX = "ceaa"
H68_TESTED_FIRMWARE_VERSION_WORDS = (0x0700, 0x0109)


def is_packed_schedule_time(value: object) -> bool:
    """A packed schedule word: hour (0-23) low byte, minute (0-59) high byte."""
    return (
        type(value) is int
        and 0 <= value <= 0xFFFF
        and value & 0xFF <= 23
        and value >> 8 <= 59
    )


def allows_local_ac_charge_start_1_write(device_data: dict[str, Any]) -> bool:
    """Cached pre-check for the #766 H68 exception. Never sufficient alone.

    Matches published device data for the tested identity: EG4_OFFGRID with
    type 54 and no family fallback, plus the stored model string and the
    session-cached firmware string. In LOCAL mode the model is the entry's
    stored discovery result and the firmware is read once per session, so
    the write re-reads serial, H19, H0-H1 and H7-H10 on the bus first
    (``EG4DataUpdateCoordinator.write_ac_charge_start_1_verified``).
    """
    features = device_data.get("features")
    firmware = device_data.get("firmware_version")
    model = device_data.get("model")
    return (
        device_data.get("type") == DEVICE_TYPE_INVERTER
        and "error" not in device_data
        and not device_data.get("identity_unavailable")
        and isinstance(features, dict)
        and features.get("inverter_family") == INVERTER_FAMILY_EG4_OFFGRID
        and is_supported_control_model(device_data)
        and features.get("device_type_code") == DEVICE_TYPE_CODE_SNA
        and isinstance(model, str)
        and model.upper() == H68_TESTED_MODEL
        and isinstance(firmware, str)
        and firmware.lower() == H68_TESTED_FIRMWARE
    )


def ac_charge_start_1_local_allowed(
    coordinator: "EG4DataUpdateCoordinator", serial: str
) -> bool:
    """Whether a pure-LOCAL entry may attempt the verified H68 write (#766)."""
    device = (coordinator.data or {}).get("devices", {}).get(serial, {})
    return (
        coordinator.is_local_only()
        and not coordinator.has_http_api()
        and coordinator.last_update_success is True
        and device.get("serial") == serial
        and allows_local_ac_charge_start_1_write(device)
    )


def uses_h234_quick_charge(device_data: dict[str, Any]) -> bool:
    """Match the reported 6000XP only. A write also requires live bus checks."""
    features = device_data.get("features")
    firmware = device_data.get("firmware_version")
    model = device_data.get("model")
    return (
        isinstance(features, dict)
        and is_offgrid_family(device_data)
        and is_supported_control_model(device_data)
        and features.get("device_type_code") == DEVICE_TYPE_CODE_SNA_6000XP
        and isinstance(model, str)
        and model.upper() in {"6000XP", "EG4-6000XP", "EG4-6KXP", "6KXP"}
        and isinstance(firmware, str)
        and firmware.lower() in {"ccaa-1515", "ccaa-1e1515"}
    )


def is_hybrid_family(device_data: dict[str, Any]) -> bool:
    """Return True when a device is positively identified as EG4_HYBRID.

    Fails closed (False) when features are missing or the family is unknown —
    the Generator/Off-Grid/Peak Shaving schedules were verified on EG4_HYBRID
    hardware and are only created there (plus EG4_OFFGRID for Generator).
    """
    features = device_data.get("features") or {}
    return bool(features.get("inverter_family") == INVERTER_FAMILY_EG4_HYBRID)


@callback
def flag_offgrid_control_suppression(
    hass: HomeAssistant,
    serial: str,
    model: str,
    platform: str,
    unique_id_suffixes: Iterable[str],
    issue_key: str = "offgrid_grid_controls_removed",
) -> None:
    """Raise a Repairs issue when family-gated controls vanish from a device.

    Peak Shaving and Forced Discharge controls are suppressed for the
    EG4_OFFGRID family (PR #220 / issue #197 adjudication), the Battery
    Backup Mode switch followed per the #289 capability map, and the Forced
    Charge schedule times per the #295 live report. Users who already
    had those entities registered should learn why they disappeared instead
    of finding dead automations — same precedent as the #219 family-profile
    pruning. The issue is one per (issue_key, serial); re-creating it with
    the same issue_id is an idempotent update.

    Matching is suffix-based rather than exact: current control identities are
    ``{serial}_{key}``, while number/time entities registered before the stable
    identity migration can retain a model prefix (including the pre-beta.2
    ``unknown`` model era, #219/#222). The serial boundary is enforced (PR
    #332 review): a suffix matches only as the whole unique ID or preceded by
    ``_``, so a serial that happens to be the tail of a longer sibling's serial
    (``1234567890`` vs ``91234567890``) cannot false-positive another device's
    entities.

    Args:
        hass: Home Assistant instance.
        serial: Inverter serial number.
        model: Inverter model string (for the issue text).
        platform: Entity platform domain the unique IDs belong to
            (``"switch"``, ``"number"`` or ``"time"``).
        unique_id_suffixes: Case-insensitive unique-ID suffixes of the
            suppressed entities (``{serial}_{control_key}``). The issue is
            only raised if at least one matching entity was previously
            registered.
        issue_key: Translation key in ``strings.json`` ``issues`` describing
            WHICH controls were removed and why; also prefixes the per-serial
            issue id.
    """
    registry = er.async_get(hass)
    suffixes = tuple(suffix.lower() for suffix in unique_id_suffixes)

    def _matches(unique_id: str) -> bool:
        # Whole-ID match (bare ``{serial}_{key}``) or an ``_`` boundary
        # before the serial (``{any_prefix}_{serial}_{key}``) — never a
        # partial-serial tail match.
        return any(
            unique_id == suffix or unique_id.endswith(f"_{suffix}")
            for suffix in suffixes
        )

    def _was_registered() -> bool:
        for entry in registry.entities.values():
            if entry.domain != platform or entry.platform != DOMAIN:
                continue
            if _matches(str(entry.unique_id).lower()):
                return True
        return False

    if not _was_registered():
        return

    ir.async_create_issue(
        hass,
        DOMAIN,
        f"{issue_key}_{serial}",
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=issue_key,
        translation_placeholders={
            "serial": str(serial),
            "model": str(model),
        },
    )


def clean_battery_display_name(battery_key: str, serial: str) -> str:
    """Clean up battery key for display in entity names.

    Args:
        battery_key: Raw battery key from API (e.g., "1234567890_Battery_ID_01")
        serial: Parent device serial number

    Returns:
        Cleaned battery display name for UI

    Examples:
        "1234567890_Battery_ID_01" -> "1234567890-01"
        "Battery_ID_01" -> "SERIAL-01"
        "BAT001" -> "BAT001"
    """
    if not battery_key:
        return "01"

    # Handle keys like "1234567890_Battery_ID_01" -> "1234567890-01"
    if BATTERY_KEY_SEPARATOR in battery_key:
        parts = battery_key.split(BATTERY_KEY_SEPARATOR)
        if len(parts) == 2:
            device_serial = parts[0]
            battery_num = parts[1]
            return f"{device_serial}-{battery_num}"

    # Handle keys like "Battery_ID_01" -> "01"
    if battery_key.startswith(BATTERY_KEY_PREFIX):
        battery_num = battery_key.replace(BATTERY_KEY_PREFIX, "")
        return f"{serial}-{battery_num}"

    # Handle keys like "BAT001" -> "BAT001"
    if battery_key.startswith(BATTERY_KEY_SHORT_PREFIX):
        return battery_key

    # If it already looks clean (like "01", "02"), use it with serial
    if battery_key.isdigit() and len(battery_key) <= 2:
        return f"{serial}-{battery_key.zfill(2)}"

    # Fallback: use the raw key but try to make it cleaner
    return battery_key.replace("_", "-")


def local_battery_key(
    inverter_serial: str, battery_serial: str | None, battery_index: int
) -> str:
    """Derive the canonical battery key from locally-read (CAN bus) identity.

    Produces the same key the CLOUD path derives for the same battery: the
    cloud ``batteryKey`` is ``{inverterSn}_{batterySn}`` and the cloud
    ``batterySn`` equals the CAN-reported serial (the same equality the #258
    hybrid overlay matches on).  Placeholder serials (``Battery_ID_NN``)
    therefore collapse to the historical ``{inv}-NN`` form, and real serials
    yield ``{inv}-{serial}`` — identical across CLOUD/LOCAL/HYBRID (#252).

    Args:
        inverter_serial: Parent inverter serial number.
        battery_serial: Per-battery serial from the BMS/CAN bus, if any.
        battery_index: Zero-based register slot index (positional fallback).

    Returns:
        Canonical battery key.
    """
    if battery_serial:
        return clean_battery_display_name(
            f"{inverter_serial}_{battery_serial}", inverter_serial
        )
    return f"{inverter_serial}-{battery_index + 1:02d}"


# One-shot dedup for the batteryKey/batterySn divergence warning below.
# Module-level because cloud_battery_key() is a pure helper called from
# several coordinator paths every refresh; tests may clear it.
_battery_key_divergence_warned: set[tuple[str, str]] = set()


def cloud_battery_key(inverter_serial: str, battery: Any) -> str:
    """Derive the canonical battery key from a cloud battery object.

    Shared by the CLOUD and HYBRID paths so a mode migration never re-keys a
    battery (#252).  Uses the cloud ``batteryKey`` exactly like the stable
    3.3.0 CLOUD path always has (existing cloud-created entities keep their
    ids), falling back to the battery serial and finally the positional index.

    The LOCAL path derives its key from the battery serial on the assumption
    that ``batteryKey == {inverterSn}_{batterySn}``.  When a cloud battery
    carries a real (non-placeholder) serial whose derived key differs from
    the ``batteryKey``-derived one, that API invariant is broken and LOCAL
    and CLOUD identities would split — a one-shot WARNING per (inverter,
    battery) surfaces it in the field.

    Args:
        inverter_serial: Parent inverter serial number.
        battery: Cloud battery object (pylxpweb ``Battery``) exposing
            ``battery_key``/``battery_sn``/``battery_index``.

    Returns:
        Canonical battery key.
    """
    raw_key = getattr(battery, "battery_key", None)
    battery_sn = getattr(battery, "battery_sn", None)
    index = getattr(battery, "battery_index", 0) or 0
    if isinstance(raw_key, str) and raw_key:
        key = clean_battery_display_name(raw_key, inverter_serial)
        if (
            isinstance(battery_sn, str)
            and battery_sn
            and not battery_sn.startswith(BATTERY_KEY_PREFIX)
        ):
            sn_key = local_battery_key(inverter_serial, battery_sn, index)
            if (
                sn_key != key
                and (dedup := (inverter_serial, battery_sn))
                not in _battery_key_divergence_warned
            ):
                _battery_key_divergence_warned.add(dedup)
                _LOGGER.warning(
                    "Cloud batteryKey %r for inverter %s yields key %s but its "
                    "batterySn %r yields %s — the batteryKey format deviates "
                    "from '{inverterSn}_{batterySn}', so LOCAL-derived battery "
                    "identity would differ from CLOUD for this battery. "
                    "Please report this at "
                    "https://github.com/joyfulhouse/eg4_web_monitor/issues/252",
                    raw_key,
                    inverter_serial,
                    key,
                    battery_sn,
                    sn_key,
                )
        return key
    if isinstance(battery_sn, str) and battery_sn:
        return local_battery_key(inverter_serial, battery_sn, index)
    return f"{inverter_serial}-{index + 1:02d}"


def battery_row_is_absent(battery: Any) -> bool:
    """Return whether a transport battery row is an empty register slot (#506).

    Delegates to pylxpweb's canonical ``BatteryData.is_absent()``, which treats
    zero voltage and zero SOC as insufficient on their own: an EG4 master can
    lose its cell block while still reporting live current, temperature, or
    topology, and that row is present-but-degraded rather than absent
    (pylxpweb #249/#248).  Every caller that decides whether a slot is real
    must route through here so the three sites cannot drift apart again.

    ``is_absent()`` ships in pylxpweb 0.9.39b6; against an older pin the
    fallback keeps the integration's previous voltage/SOC-only behaviour, so
    the widened definition takes effect exactly when the pin bump lands.
    ``getattr`` also tolerates the partial battery stand-ins the HYBRID
    freshness probe is deliberately defensive about.

    Only a genuine ``bool`` verdict is honoured, matching the ``is True``
    guard on the cloud-lost blanking check: an unbound ``Mock`` attribute is
    callable and returns a truthy ``Mock``, which would otherwise classify
    every row as an empty slot and silently empty the bank.
    """
    is_absent = getattr(battery, "is_absent", None)
    if callable(is_absent):
        verdict = is_absent()
        if isinstance(verdict, bool):
            return verdict
    return getattr(battery, "voltage", 0) == 0 and getattr(battery, "soc", 0) == 0


# ========== CONSOLIDATED UTILITY FUNCTIONS ==========
# These functions eliminate code duplication across multiple platform files


def known_firmware_version(device_data: Mapping[str, Any]) -> str | None:
    """Return the firmware version of a device, or None while it is not known.

    Until a read succeeds, the version is missing, empty (cloud) or "Unknown"
    (local), or NUL characters from empty registers. None of these may replace
    a version on the device page or in the config entry.
    """
    version = str(device_data.get("firmware_version") or "").strip()
    if version.lower() in ("", "unknown") or not version.isprintable():
        return None
    return version


def device_page_firmware(
    hass: HomeAssistant, entry_id: str, serial: str, device_data: Mapping[str, Any]
) -> str | None:
    """Return the firmware version for the device page, or None to keep it.

    A local entry starts with the version from its configuration, which can be
    older than the inverter's last update. It only fills an empty page (#835).
    """
    version = known_firmware_version(device_data)
    if version and device_data.get("identity_unavailable"):
        page = dr.async_get(hass).async_get_device_by_identifier(
            (DOMAIN, serial), entry_id
        )
        if page is not None and page.sw_version:
            return None
    return version


def create_device_info(serial: str, model: str) -> DeviceInfo:
    """Create standardized device info dictionary for Home Assistant entities.

    It leaves the firmware version out: any version given here would replace
    the one that the other entities of the device have registered.

    Args:
        serial: Device serial number
        model: Device model name

    Returns:
        Device info dictionary for Home Assistant
    """
    return DeviceInfo(
        identifiers={(DOMAIN, serial)},
        name=f"{model} {serial}",
        manufacturer=MANUFACTURER,
        model=model,
        serial_number=serial,
    )


def generate_unique_id(serial: str, entity_type: str, suffix: str | None = None) -> str:
    """Generate standardized unique IDs for entity registry.

    Args:
        serial: Device serial number
        entity_type: Type of entity
        suffix: Optional suffix for multi-part entities

    Returns:
        Standardized unique ID
    """
    base_id = f"{serial}_{entity_type}"

    if suffix:
        base_id = f"{base_id}_{suffix}"

    return base_id


# Portal event-log ``status`` values mapped to the friendly form exposed on
# the Last Event sensor / fetch_events service (#327). OPEN = still active,
# CLOSE = returned to normal. Unknown values pass through verbatim.
_EVENT_STATUS_MAP = {"OPEN": "ACTIVE", "CLOSE": "RESOLVED"}


def normalize_event_row(row: Any) -> dict[str, Any] | None:
    """Normalize one portal event-log row to the integration's schema.

    Field names follow the live-validated /WManage/api/analyze/event/list
    response (docs/api/openapi.yaml, 2026-07-15): ``recordId`` is the
    monotonic portal record id (the dedupe key — two distinct events can share
    identical text, so automations key on this), ``event`` is the code
    (E###=fault, W###=warning), ``eventText`` the human-readable message,
    ``eventType`` the category (FAULT/WARNING/INFO — GridBOSS devices report
    MIDBOX_WARNING, so the value passes through verbatim), ``startTime`` the
    onset and ``renormalTime`` the return-to-normal (None while ongoing).

    Args:
        row: Raw event row from the cloud response. The row schema is
            effectively unvalidated upstream, so a non-dict row (malformed
            payload) is tolerated and reported as None rather than raising —
            callers treat None as a parse failure and degrade gracefully.

    Returns:
        Dict with record_id, event_code, event_text, event_type, start_time,
        end_time and status (ACTIVE/RESOLVED) keys, or None for a non-dict
        row.
    """
    if not isinstance(row, dict):
        return None
    status = row.get("status")
    if isinstance(status, str):
        status = _EVENT_STATUS_MAP.get(status, status)
    return {
        "record_id": row.get("recordId"),
        "event_code": row.get("event"),
        "event_text": row.get("eventText"),
        "event_type": row.get("eventType"),
        "start_time": row.get("startTime"),
        "end_time": row.get("renormalTime"),
        "status": status,
    }
