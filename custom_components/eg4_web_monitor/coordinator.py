"""Data update coordinator for EG4 Web Monitor integration using pylxpweb device objects."""

import asyncio
from collections import deque
from dataclasses import dataclass
import logging
import time
from datetime import datetime, timedelta
from collections.abc import Awaitable, Callable, Collection, Mapping
from typing import TYPE_CHECKING, Any, NoReturn, cast

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

if TYPE_CHECKING:
    from homeassistant.helpers.update_coordinator import (
        DataUpdateCoordinator,
        UpdateFailed,
    )

else:
    from homeassistant.helpers.update_coordinator import (  # type: ignore[assignment]
        DataUpdateCoordinator,
        UpdateFailed,
    )

from pylxpweb import LuxpowerClient
from pylxpweb.constants import (
    DEVICE_TYPE_CODE_GRIDBOSS,
    DEVICE_TYPE_CODE_SNA,
    DEVICE_TYPE_CODE_SNA_6000XP,
)
from pylxpweb.devices import Station
from pylxpweb.devices.inverters import InverterModelInfo
from pylxpweb.devices.inverters.base import BaseInverter
from pylxpweb.exceptions import WrongDeviceKindError
from pylxpweb.schema import DeviceProfile
from pylxpweb.transports.config import TransportConfig, TransportType
from .const import (
    INVERTER_FAMILY_LXP,
    BLOCK_SIZE_PRESET_REGISTERS,
    CONF_BASE_URL,
    CONF_CATALOG_REMOTE_REFRESH,
    CONF_CHARGE_CONTROL_MODE,
    CONF_CONNECTION_TYPE,
    CONF_DATA_VALIDATION,
    CONF_DEVICE_OVERRIDES,
    CONF_DISCHARGE_CONTROL_MODE,
    CONF_DONGLE_HOST,
    CONF_MODBUS_BLOCK_SIZE,
    CONF_TELEMETRY_INCLUDE_MODEL,
    CONF_TELEMETRY_INCLUDE_SERIAL,
    CONF_TELEMETRY_INSTALL_ID,
    CONF_TELEMETRY_TIER,
    CONTROL_MODE_SOC,
    CONTROL_MODE_VOLTAGE,
    DEFAULT_CATALOG_REMOTE_REFRESH,
    DEFAULT_CONTROL_MODE,
    DEFAULT_BASE_URL,
    DEFAULT_MODBUS_BLOCK_SIZE,
    DEFAULT_TELEMETRY_TIER,
    PARAM_FUNC_BAT_CHARGE_CONTROL,
    PARAM_FUNC_BAT_DISCHARGE_CONTROL,
    CONF_DONGLE_PORT,
    CONF_DONGLE_SERIAL,
    CONF_DONGLE_UPDATE_INTERVAL,
    CONF_DST_SYNC,
    CONF_HTTP_POLLING_INTERVAL,
    CONF_HYBRID_LOCAL_TYPE,
    CONF_INVERTER_FAMILY,
    CONF_INVERTER_MODEL,
    CONF_INVERTER_SERIAL,
    CONF_LOCAL_TRANSPORTS,
    CONF_MODBUS_HOST,
    CONF_MODBUS_PORT,
    CONF_MODBUS_UNIT_ID,
    CONF_MODBUS_UPDATE_INTERVAL,
    CONF_PARAMETER_REFRESH_INTERVAL,
    CONF_PLANT_ID,
    CONF_SENSOR_UPDATE_INTERVAL,
    CONF_VERIFY_SSL,
    CONNECTION_TYPE_DONGLE,
    CONNECTION_TYPE_HTTP,
    CONNECTION_TYPE_HYBRID,
    CONNECTION_TYPE_LOCAL,
    CONNECTION_TYPE_MODBUS,
    DEFAULT_DONGLE_PORT,
    DEFAULT_DONGLE_UPDATE_INTERVAL,
    DEFAULT_HTTP_POLLING_INTERVAL,
    DEFAULT_INVERTER_FAMILY,
    DEFAULT_MODBUS_PORT,
    DEFAULT_MODBUS_UNIT_ID,
    DEFAULT_MODBUS_UPDATE_INTERVAL,
    DEFAULT_PARAMETER_REFRESH_INTERVAL,
    DEFAULT_SENSOR_UPDATE_INTERVAL_HTTP,
    DEFAULT_SENSOR_UPDATE_INTERVAL_LOCAL,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    HYBRID_LOCAL_DONGLE,
    HYBRID_LOCAL_MODBUS,
    PARAMETER_KEYS_WITH_TWO_MEANINGS,
)
from .battery_association import BatteryAssociationManager
from .battery_migration import async_migrate_battery_keys
from .battery_moves import MoveEvidence, async_check_moved_batteries
from .catalog_service import CatalogUpdateService
from .clock_discipline import ClockObserver
from .device_overrides import get_device_override, resolve_entry_device_profile
from .telemetry import EG4TelemetryPipeline, TelemetryConfig
from .write_engine import ControlWriteEngine, WriteResult
from .bus_eligibility import evaluate_bus_owner_eligibility
from .cloud_requests import (
    CloudRequestLimiter,
    SharedCloudRequestBudget,
    SharedFirmwareStatusFlight,
    acquire_shared_cloud_request_budget,
    acquire_shared_firmware_status,
    install_cloud_request_limiter,
    release_shared_cloud_request_budget,
)
from .cloud_session import async_close_client_session
from .parameter_settings import (
    PARAMETER_SETTINGS,
    CLOUD_SETTING_KEYS,
    ParameterSourceName,
    LOCAL_SETTING_KEYS,
    canonical_setting_seeds,
    read_setting,
    setting_seed_id,
    setting_seed_register,
    setting_source,
    write_setting,
)
from .group_day_alignment import GroupDayState
from .device_removal import (
    assess_discovery_completeness,
    record_provided_identifiers,
)
from .coordinator_mappings import (
    _build_transport_configs,
    _derive_model_from_family,
)
from .coordinator_http import HTTPUpdateMixin
from .coordinator_local import LocalTransportMixin
from .coordinator_mixins import (
    AC_COUPLE_SOC_STORE,
    SMART_LOAD_STORE,
    BackgroundTaskMixin,
    CloudParamStoreSpec,
    DeviceInfoMixin,
    DeviceProcessingMixin,
    DSTSyncMixin,
    FirmwareUpdateMixin,
    ParameterBackoff,
    ParameterManagementMixin,
    is_transport_link_down as _device_transport_link_down,
)
from .const.midbox import (
    MIDBOX_OPTION_FIELDS,
    decode_midbox_field,
    decode_midbox_options,
    encode_midbox_field,
)
from .const.sensors import SENSOR_TYPES
from .endpoint_bus import (
    EndpointBusCapability,
    get_endpoint_bus_registry,
)
from .ha_modbus import build_shared_unit_factory
from .utils import (
    CCAA_START_MAX,
    CONTROL_CAPABLE_FAMILIES,
    stored_firmware_answers,
    H68_TESTED_FIRMWARE_PREFIX,
    H68_TESTED_FIRMWARE_VERSION_WORDS,
    H68_TESTED_MODEL,
    PV_INPUT_MODE_REGISTER,
    PVInputModeObservation,
    ac_charge_start_1_local_allowed,
    PORTAL,
    PV_INPUT_MODE_PORTAL_HINT,
    PV_INPUT_MODE_UNKNOWN_OUTCOME,
    decode_pv_input_mode,
    pv_input_mode_local_refusal,
    is_packed_schedule_time,
    async_write_with_cloud_fallback,
    control_target,
    uses_h234_quick_charge,
)

_LOGGER = logging.getLogger(__name__)

# GridBOSS option writes: wait this long before the verify read, so a bit the
# firmware reverts (it does so within a second) reads back reverted.
_MIDBOX_VERIFY_DELAY = 1.5

# PV input mode writes (#798): settle before the same-lease readback, as the
# library's own post-write verification does between write and read codes.
_PV_INPUT_MODE_VERIFY_DELAY = 0.5

#: Holding register 19: the type code that says what device this is.
_DEVICE_TYPE_REGISTER = 19


async def _refuse_other_device_type(
    read_type_code: Callable[[], Awaitable[int]], expected: int | None
) -> None:
    """Refuse a write by register address to another type of device (#846).

    An address can lead to another device than before. A GridBOSS and an
    inverter have different settings in the same registers, and pylxpweb only
    checks writes by name. Call this in the bus turn of the write.

    ``expected`` is the type code this device reported before. If it isn't
    known, only a GridBOSS is refused: some inverters report 0 or a code that
    is not listed, so such a code alone does not show another device.

    Raises:
        WrongDeviceKindError: Another type of device answered. The router does
            not try the cloud after it, as for writes by name (#827).
        HomeAssistantError: The type code could not be read.
    """
    try:
        code = await read_type_code()
    except Exception as err:
        raise HomeAssistantError(
            f"Nothing was sent, because the device type could not be read ({err})"
        ) from err
    if code == expected or (expected is None and code != DEVICE_TYPE_CODE_GRIDBOSS):
        return
    wanted = "a GridBOSS" if expected == DEVICE_TYPE_CODE_GRIDBOSS else "an inverter"
    if expected is not None:
        wanted += f" with type code {expected}"
    found = " (GridBOSS)" if code == DEVICE_TYPE_CODE_GRIDBOSS else ""
    raise WrongDeviceKindError(
        f"Nothing was sent, because the device that answered has type code "
        f"{code}{found}. This setting is for {wanted}."
    )


# Acknowledged local-raw parameter writes are retained (as overlay seeds)
# until an authoritative read observes them — but never longer than this.
PARAMETER_WRITE_SEED_TTL = 1800.0  # seconds

# After an authoritative read confirms a seeded key, the seed is kept (at the
# confirmed value) for this grace window so an OLDER update cycle still in
# flight cannot publish its pre-write snapshot after retirement (codex P1).
PARAMETER_SEED_CONFIRMED_GRACE = 120.0  # seconds

# A cloud-ACKed write takes seconds to propagate portal -> dongle -> register,
# so a fresh local read inside this window that DISAGREES with a seeded key is
# treated as pre-propagation stale data and does NOT retire the seed — the
# post-write refresh otherwise "confirmed" the pre-write value, cleared the
# optimistic state onto it, and visibly reverted the entity (#570 review
# round 7; the cloud-only off-grid/unresolved routes made the race the
# common path). A read that AGREES with the seed confirms it immediately
# (grace above); once this window passes, fresh reads are authoritative
# again regardless of agreement. The window is PER PARAMETER (#570 round
# 8): each seeded key runs on its own write stamp and retires on its own
# confirmation — a sibling write must not re-arm another key's protection
# or mask a fresh external change to it.
PARAMETER_WRITE_SEED_SETTLE = 30.0  # seconds


@dataclass(frozen=True)
class DualFormSeed:
    """A write seed for a key that names the SAME setting in both formats.

    pylxpweb's local name for AC Charge reg 71 (window-2 end, packed) is
    also the cloud's window-2 end MINUTE (#724): both meanings belong to the
    one boundary, so the seed carries both forms and the merge picks the
    one matching the value it replaces (``resolve_parameter_seed``).
    """

    raw: int
    cloud: str


_SEED_SKIP: Any = object()


def resolve_parameter_seed(key: str, seed_value: Any, current: Any) -> Any:
    """The value a write seed merges as over ``current``, or ``_SEED_SKIP`` (#724).

    A HYBRID cache with an attached transport can hold either format, and
    pylxpweb's local read and the cloud name some settings identically
    (``PARAMETER_KEYS_WITH_TWO_MEANINGS``). The rule is applied wherever a
    seed is MERGED — on the acknowledgement, at read reconciliation and at
    the publish overlay — so it holds for a seed created before the cache
    changed format:

    - A str seed is the cloud representation (schedule hour/minute fields)
      and only replaces an existing cloud str. No other seed producer emits
      str values.
    - A raw seed under a two-meaning key only replaces an existing raw int:
      over a cloud str it would be another setting's value.
    - A :class:`DualFormSeed` merges as whichever form matches ``current``.
    - Every other seed applies as before.
    """
    if isinstance(seed_value, DualFormSeed):
        if isinstance(current, str):
            return seed_value.cloud
        if isinstance(current, int) and not isinstance(current, bool):
            return seed_value.raw
        return _SEED_SKIP
    if isinstance(seed_value, str):
        return seed_value if isinstance(current, str) else _SEED_SKIP
    if key in PARAMETER_KEYS_WITH_TWO_MEANINGS:
        if (
            isinstance(seed_value, int)
            and not isinstance(seed_value, bool)
            and isinstance(current, int)
            and not isinstance(current, bool)
        ):
            return seed_value
        return _SEED_SKIP
    return seed_value


# Reload-safe logical-control locks, keyed (serial, control). Survives the
# coordinator across config-entry reloads so a mid-write reload cannot let a
# second writer interleave a schedule hour/minute or battery-mode bit pair.
_CONTROL_TRANSACTION_LOCKS: dict[tuple[str, str], asyncio.Lock] = {}


def _entry_transport_dicts(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Select the current or supported legacy local transports for an entry."""
    configured = data.get(CONF_LOCAL_TRANSPORTS, [])
    if configured:
        return list(configured)
    connection_type = data.get(CONF_CONNECTION_TYPE, CONNECTION_TYPE_HTTP)
    hybrid_type = data.get(CONF_HYBRID_LOCAL_TYPE, HYBRID_LOCAL_MODBUS)
    use_modbus = connection_type == CONNECTION_TYPE_MODBUS or (
        connection_type == CONNECTION_TYPE_HYBRID and hybrid_type == HYBRID_LOCAL_MODBUS
    )
    use_dongle = connection_type == CONNECTION_TYPE_DONGLE or (
        connection_type == CONNECTION_TYPE_HYBRID and hybrid_type == HYBRID_LOCAL_DONGLE
    )
    if use_modbus and CONF_MODBUS_HOST in data:
        return [
            {
                "transport_type": "modbus_tcp",
                "host": data[CONF_MODBUS_HOST],
                "port": data.get(CONF_MODBUS_PORT, DEFAULT_MODBUS_PORT),
                "serial": data.get(CONF_INVERTER_SERIAL, ""),
                "unit_id": data.get(CONF_MODBUS_UNIT_ID, DEFAULT_MODBUS_UNIT_ID),
                "inverter_family": data.get(
                    CONF_INVERTER_FAMILY, DEFAULT_INVERTER_FAMILY
                ),
            }
        ]
    if use_dongle and CONF_DONGLE_HOST in data:
        return [
            {
                "transport_type": "wifi_dongle",
                "host": data[CONF_DONGLE_HOST],
                "port": data.get(CONF_DONGLE_PORT, DEFAULT_DONGLE_PORT),
                "serial": data.get(CONF_INVERTER_SERIAL, ""),
                "dongle_serial": data[CONF_DONGLE_SERIAL],
                "inverter_family": data.get(
                    CONF_INVERTER_FAMILY, DEFAULT_INVERTER_FAMILY
                ),
            }
        ]
    return []


def _build_entry_transport_configs(
    data: Mapping[str, Any],
    max_input_block_size: int | None = None,
) -> list[TransportConfig]:
    """Build the selected local transport configurations for an entry."""
    return cast(
        list[TransportConfig],
        _build_transport_configs(_entry_transport_dicts(data), max_input_block_size),
    )


@dataclass(frozen=True, slots=True)
class _ListenerContext:
    """Private runtime key for listener scopes owned by this integration."""

    kind: str
    serial: str = ""


STATION_LISTENER_CONTEXT = _ListenerContext("station")
DISCOVERY_LISTENER_CONTEXT = _ListenerContext("discovery")


def device_listener_context(serial: str) -> _ListenerContext:
    """Return the listener context shared by one device and its descendants."""
    return _ListenerContext("device", str(serial))


def _fast_data_snapshot(data: dict[str, Any] | None) -> dict[str, Any] | None:
    """Create a fast structural snapshot of coordinator data for change diffing.

    Replaces general-purpose ``copy.deepcopy()`` on the 5-second local poll hot
    path while copying every mutable container that ``_listener_contexts_for_data_change``
    compares (``devices``, each device's ``sensors``/``features``/``batteries``/
    ``battery_bank``/``firmware_update_info``, ``parameters`` per serial,
    ``station``, and any unscoped top-level collections).
    """
    if data is None:
        return None
    snapshot: dict[str, Any] = {}
    for key, val in data.items():
        if key == "devices" and isinstance(val, dict):
            devices_copy: dict[str, Any] = {}
            for serial, dev in val.items():
                if not isinstance(dev, dict):
                    devices_copy[serial] = dev
                    continue
                dev_copy = dev.copy()
                for sub_key in ("sensors", "battery_bank", "firmware_update_info"):
                    sub = dev_copy.get(sub_key)
                    if isinstance(sub, dict):
                        dev_copy[sub_key] = sub.copy()
                features = dev_copy.get("features")
                if isinstance(features, dict):
                    dev_copy["features"] = {
                        fk: (fv.copy() if isinstance(fv, (dict, list, set)) else fv)
                        for fk, fv in features.items()
                    }
                batteries = dev_copy.get("batteries")
                if isinstance(batteries, dict):
                    dev_copy["batteries"] = {
                        bk: (bv.copy() if isinstance(bv, dict) else bv)
                        for bk, bv in batteries.items()
                    }
                devices_copy[serial] = dev_copy
            snapshot["devices"] = devices_copy
        elif key == "parameters" and isinstance(val, dict):
            snapshot["parameters"] = {
                serial: (params.copy() if isinstance(params, dict) else params)
                for serial, params in val.items()
            }
        elif key == "station" and isinstance(val, dict):
            snapshot["station"] = {
                sk: (sv.copy() if isinstance(sv, (dict, list, set)) else sv)
                for sk, sv in val.items()
            }
        elif isinstance(val, (dict, list, set)):
            snapshot[key] = val.copy()
        else:
            snapshot[key] = val
    return snapshot


def _listener_contexts_for_data_change(
    old: dict[str, Any] | None,
    new: dict[str, Any],
) -> set[_ListenerContext] | None:
    """Return scoped listeners affected by a coordinator data transition.

    ``None`` means an unclassified/initial transition and therefore requests a
    full dispatch. The coordinator-level ``last_update`` timestamp is ignored:
    it changes on every fastest-transport tick but no entity reads it directly.
    Device timestamps remain inside their device records and are compared.
    """
    if old is None:
        return None

    contexts: set[_ListenerContext] = set()
    old_devices = old.get("devices") or {}
    new_devices = new.get("devices") or {}
    changed_serials = {
        str(serial)
        for serial in old_devices.keys() | new_devices.keys()
        if old_devices.get(serial) != new_devices.get(serial)
    }

    old_parameters = old.get("parameters") or {}
    new_parameters = new.get("parameters") or {}
    changed_serials.update(
        str(serial)
        for serial in old_parameters.keys() | new_parameters.keys()
        if old_parameters.get(serial) != new_parameters.get(serial)
    )

    # Inverter consumption metadata depends on entry-wide GridBOSS topology.
    # Notify unchanged inverters on recognition so their entity-lifetime latch
    # is evaluated before a later poll can omit the GridBOSS (#665).
    if any(
        device.get("type") == "gridboss" for device in new_devices.values()
    ) and not any(device.get("type") == "gridboss" for device in old_devices.values()):
        contexts.update(
            device_listener_context(serial)
            for serial, device in new_devices.items()
            if device.get("type") == "inverter"
        )

    contexts.update(device_listener_context(serial) for serial in changed_serials)
    if changed_serials:
        contexts.add(DISCOVERY_LISTENER_CONTEXT)

    if old.get("station") != new.get("station"):
        contexts.add(STATION_LISTENER_CONTEXT)

    scoped_keys = {"devices", "parameters", "station", "last_update"}
    old_unscoped = {key: value for key, value in old.items() if key not in scoped_keys}
    new_unscoped = {key: value for key, value in new.items() if key not in scoped_keys}
    if old_unscoped != new_unscoped:
        return None

    return contexts


def listener_changed_device_items(
    coordinator: "EG4DataUpdateCoordinator",
) -> list[tuple[str, dict[str, Any]]]:
    """Return only device records selected for the active listener dispatch.

    Outside a filtered dispatch (including simple coordinator doubles in unit
    tests), return every device to preserve the historical discovery contract.
    """
    devices = (coordinator.data or {}).get("devices", {})
    active_contexts = getattr(coordinator, "_active_listener_contexts", None)
    if not isinstance(active_contexts, set):
        return list(devices.items())
    changed_serials = {
        context.serial
        for context in active_contexts
        if context.kind == "device" and context.serial in devices
    }
    return [(serial, devices[serial]) for serial in sorted(changed_serials)]


PV_STRING_LIFETIME_STORAGE_VERSION = 1
PV_STRING_LIFETIME_STORAGE_KEY = f"{DOMAIN}_pv_string_lifetime"

# Sensor keys with state_class=total_increasing.  On startup (self.data is
# None), zeros for these keys are replaced with None in the coordinator cache
# to prevent HA's statistics from recording false counter resets.
_TOTAL_INCREASING_KEYS: frozenset[str] = frozenset(
    k
    for k, v in SENSOR_TYPES.items()
    if isinstance(v, dict) and v.get("state_class") == "total_increasing"
)


class EG4DataUpdateCoordinator(
    HTTPUpdateMixin,
    LocalTransportMixin,
    DeviceProcessingMixin,
    DeviceInfoMixin,
    ParameterManagementMixin,
    DSTSyncMixin,
    BackgroundTaskMixin,
    FirmwareUpdateMixin,
    DataUpdateCoordinator[dict[str, Any]],
):
    """Class to manage fetching EG4 Web Monitor data from the API using device objects.

    This coordinator inherits from several mixins to separate concerns:
    - HTTPUpdateMixin: HTTP/cloud API data fetching and processing
    - LocalTransportMixin: Local transport (Modbus/Dongle) operations
    - DeviceProcessingMixin: Processing inverters, batteries, MID devices, parallel groups
    - DeviceInfoMixin: Device info retrieval methods
    - ParameterManagementMixin: Parameter refresh operations
    - DSTSyncMixin: Daylight saving time synchronization
    - BackgroundTaskMixin: Background task management
    - FirmwareUpdateMixin: Firmware update information extraction
    """

    # Home Assistant sets this without an annotation, and mypy cannot infer it
    # from the 2026.12 source.
    config_entry: ConfigEntry | None

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        self.entry = entry
        self.daily_guard_expirations: deque[tuple[str, dict[str, Any]]] = deque(
            maxlen=128
        )
        # Per-group member history, so a staggered midnight reset is not
        # published as a mixed-day total (#779).
        self._group_day_states: dict[str, GroupDayState] = {}
        # Publication-phase transitions of daily counters (numeric / pinned
        # by the dip guard / withheld), surfaced by diagnostics and the
        # capture_evidence service (#666, #702).
        self.daily_guard_trace: deque[tuple[str, dict[str, Any]]] = deque(maxlen=256)

        # Determine connection type (default to HTTP for backwards compatibility)
        self.connection_type: str = entry.data.get(
            CONF_CONNECTION_TYPE, CONNECTION_TYPE_HTTP
        )

        # Plant ID (only used for HTTP and Hybrid modes). Entries created
        # before the #275 fix may store it as int; normalize to str so all
        # derived identifiers (f-string based) stay identical either way.
        plant_id = entry.data.get(CONF_PLANT_ID)
        self.plant_id: str | None = str(plant_id) if plant_id is not None else None

        # Get Home Assistant timezone as IANA timezone string for DST detection
        iana_timezone = str(hass.config.time_zone) if hass.config.time_zone else None

        # Initialize HTTP client for HTTP and Hybrid modes
        self.client: LuxpowerClient | None = None
        self._cloud_request_limiter: CloudRequestLimiter | None = None
        self._cloud_request_budget: SharedCloudRequestBudget | None = None
        self._cloud_request_budget_released = True
        self._cloud_session: aiohttp.ClientSession | None = None
        cloud_base_url = entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL)
        cloud_verify_ssl = entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)
        if self.connection_type in (CONNECTION_TYPE_HTTP, CONNECTION_TYPE_HYBRID):
            cloud_session = aiohttp_client.async_create_clientsession(
                hass,
                verify_ssl=cloud_verify_ssl,
                auto_cleanup=True,
            )
            self._cloud_session = cloud_session
            try:
                self.client = LuxpowerClient(
                    username=entry.data[CONF_USERNAME],
                    password=entry.data[CONF_PASSWORD],
                    base_url=cloud_base_url,
                    verify_ssl=cloud_verify_ssl,
                    session=cloud_session,
                    iana_timezone=iana_timezone,
                )
            except BaseException:
                # pylxpweb does not own injected sessions. If its synchronous
                # constructor fails, no client exists to participate in later
                # cleanup, so release this wrapper without closing HA's shared
                # connector.
                cloud_session.detach()
                self._cloud_session = None
                raise

        # Modbus input-register read block size (#254): preset option mapped
        # to pylxpweb's max registers per coalesced read. Conservative (40)
        # keeps the plain grouped reads; Fast (120) consolidates them on
        # hardware that supports large reads. Passed to every local transport
        # via input_block_size_kwargs() (feature-detected, so released
        # pylxpweb without the parameter stays silently conservative).
        self._max_input_block_size: int = BLOCK_SIZE_PRESET_REGISTERS.get(
            entry.options.get(CONF_MODBUS_BLOCK_SIZE, DEFAULT_MODBUS_BLOCK_SIZE),
            BLOCK_SIZE_PRESET_REGISTERS[DEFAULT_MODBUS_BLOCK_SIZE],
        )

        self._endpoint_bus_registry = get_endpoint_bus_registry(hass)
        # Runtime transports whose backend resolves to modbus_connection run
        # on Home Assistant's shared Modbus connection where core provides
        # one (2026.9+); everything else keeps the registry's owned factory.
        self._raw_transport_factory = build_shared_unit_factory(
            hass, entry, self._endpoint_bus_registry.raw_transport_factory
        )
        self._bus_capabilities: set[EndpointBusCapability] = set()
        self._bus_capability_configs: dict[EndpointBusCapability, TransportConfig] = {}

        # Initialize local transports from local_transports list (new format)
        # or fall back to flat keys (old format for backward compatibility)
        self._modbus_transport: EndpointBusCapability | None = None
        self._dongle_transport: EndpointBusCapability | None = None
        self._hybrid_local_type: str | None = None
        local_transports: list[dict[str, Any]] = entry.data.get(
            CONF_LOCAL_TRANSPORTS, []
        )

        if not local_transports:
            # DEPRECATED: Old flat-key config format (pre-v3.2).
            # Remove in v4.0 — all new configs use local_transports list.
            # This path only supports single Modbus or Dongle transport
            # and does NOT support GridBOSS devices.
            if self.connection_type == CONNECTION_TYPE_HYBRID:
                self._hybrid_local_type = entry.data.get(
                    CONF_HYBRID_LOCAL_TYPE, HYBRID_LOCAL_MODBUS
                )
            legacy_transport_dicts = _entry_transport_dicts(entry.data)
            legacy_configs = _build_entry_transport_configs(
                entry.data, self._max_input_block_size
            )
            if legacy_transport_dicts:
                transport_type = legacy_transport_dicts[0]["transport_type"]
                family_str = entry.data.get(
                    CONF_INVERTER_FAMILY, DEFAULT_INVERTER_FAMILY
                )
                if transport_type == TransportType.MODBUS_TCP.value:
                    if legacy_configs:
                        self._modbus_transport = self._create_bus_capability(
                            legacy_configs[0]
                        )
                    self._modbus_serial = entry.data.get(CONF_INVERTER_SERIAL, "")
                    self._modbus_model = _derive_model_from_family(
                        entry.data.get(CONF_INVERTER_MODEL, ""), family_str
                    )
                elif transport_type == TransportType.WIFI_DONGLE.value:
                    if legacy_configs:
                        self._dongle_transport = self._create_bus_capability(
                            legacy_configs[0]
                        )
                    self._dongle_serial = entry.data.get(CONF_INVERTER_SERIAL, "")
                    self._dongle_model = _derive_model_from_family(
                        entry.data.get(CONF_INVERTER_MODEL, ""), family_str
                    )

        # DST sync configuration (only for HTTP/Hybrid)
        self.dst_sync_enabled = entry.data.get(CONF_DST_SYNC, True)

        # Station object for device hierarchy (HTTP/Hybrid only)
        self.station: Station | None = None

        # Local transport configs for hybrid mode (new format from CONF_LOCAL_TRANSPORTS)
        # When present, these will be used with Station.attach_local_transports()
        self._local_transport_configs: list[dict[str, Any]] = entry.data.get(
            CONF_LOCAL_TRANSPORTS, []
        )
        self._bus_owner_eligibility = evaluate_bus_owner_eligibility(
            connection_type=self.connection_type,
            local_transports=self._local_transport_configs,
        )
        self._local_transports_attached = False
        # Serials whose local-transport attach failed (commonly: the dongle's
        # single TCP slot still held by the previous session right after an
        # HA restart). Retried with a bounded interval each update cycle and
        # cleared on success — without this, a transient boot-time failure
        # parked the device on cloud data until a manual reload (eg4-05l).
        self._failed_attach_serials: set[str] = set()
        self._last_attach_retry: float | None = None
        # Per-serial monotonic stamps for DEGRADED cloud refreshes: a hybrid
        # coordinator can tick at the fastest LOCAL interval (5s) — degraded
        # devices' cloud fallback must stay throttled to the cloud-safe HTTP
        # interval regardless (review HIGH on eg4-o5m).
        self._last_degraded_cloud_refresh: dict[str, float] = {}
        # ``None`` means the cloud parallel-group energy fetch has never run.
        # Numeric zero is a valid monotonic timestamp and would suppress the
        # first fetch while process uptime is under the throttle interval.
        self._last_pg_energy_fetch: float | None = None
        # Serials with an open transport_link_down Repairs issue (eg4-57g):
        # one-shot per down transition, cleared when the link recovers.
        self._link_down_notified: set[str] = set()

        # Parameter refresh tracking - read from options or use default
        self._last_parameter_refresh: datetime | None = None
        param_refresh_minutes = entry.options.get(
            CONF_PARAMETER_REFRESH_INTERVAL, DEFAULT_PARAMETER_REFRESH_INTERVAL
        )
        self._parameter_refresh_interval = timedelta(minutes=param_refresh_minutes)
        # Sticky-parameter retry tracking (#282): ``_last_parameter_attempt``
        # rate-floors the early retries a failed/partial/missed read re-arms.
        self._last_parameter_attempt: datetime | None = None
        # Per-device parameter retry queue (#282 P1-A): inverters that did not
        # COMPLETE their targeted parameter read on a due cycle (transport-
        # interval skip, pre-param failure, or partial read).  Retried on
        # floored cycles without re-reading healthy siblings; drained on each
        # device's own successful read.
        self._param_retry_pending: set[str] = set()
        # Per-cycle state for the retry queue (reset in the local update loop).
        self._param_retry_due: bool = False
        self._param_completed_this_cycle: set[str] = set()
        self._param_attempted_this_cycle: bool = False
        # Acknowledged parameter writes must survive an older local parameter
        # poll already in flight. Raw reads capture this generation at start;
        # newer seeds remain authoritative until a later read observes them.
        self._parameter_write_generation: int = 0
        self._verify_on_link_recovery: set[str] = set()
        self._parameter_refresh_locks: dict[str, asyncio.Lock] = {}
        self._parameter_write_seeds: dict[str, dict[str, tuple[Any, int]]] = {}
        # #724: pylxpweb's per-setting freshness snapshot for each serial's
        # PUBLISHED parameter dict, paired with that dict object. Only used
        # while ``data["parameters"][serial]`` is still that object; absent
        # on pylxpweb releases without ``parameter_freshness``.
        self._published_parameter_freshness: dict[str, tuple[dict[str, Any], Any]] = {}
        # Wall-clock bound on retained ACK seeds: a device whose local
        # parameter reads never complete again (dead adapter) must not keep
        # overlaying a possibly raw-scaled value onto cloud-fed publishes
        # forever (#527 review). Per-serial monotonic stamp of the newest seed.
        self._parameter_write_seed_stamps: dict[str, float] = {}
        # (serial, key) -> monotonic stamp of THAT key's own write. The
        # settle window is PER PARAMETER (#570 review round 8): keying it on
        # the serial-wide newest write let a sibling write (H102) re-arm
        # another key's (H101) stale-read protection, masking a fresh
        # external H101 change — and repeated sibling writes could extend
        # the masking indefinitely.
        self._parameter_write_seed_key_stamps: dict[tuple[str, str], float] = {}
        # (serial, key) -> monotonic stamp of the confirming observation.
        self._parameter_seed_confirmed: dict[tuple[str, str], float] = {}
        # Per-serial cancel handles for the one-shot settle-expiry recheck
        # (#570 review round 9): a disagreeing post-write read retains the
        # seed, so a follow-up targeted refresh is scheduled at settle
        # expiry — otherwise a never-propagating cloud write (or an
        # immediate external change) showed the seeded value until the
        # next HOURLY parameter poll. The companion deadline map (round 10)
        # keeps the EARLIEST per-key settle expiry: dedup by serial alone
        # let a later-expiring key's pending recheck mask an
        # earlier-expiring key's genuine external change for the rest of
        # the later window.
        self._parameter_seed_recheck_unsub: dict[str, CALLBACK_TYPE] = {}
        self._parameter_seed_recheck_at: dict[str, float] = {}
        # One-way latch (round 11): both teardown paths cancel the timers
        # BEFORE awaiting the base-class teardown, so an in-flight
        # reconciliation landing during that await could re-arm one; the
        # latch makes scheduling a no-op once teardown has begun.
        self._parameter_seed_recheck_closed = False

        # DST sync tracking
        self._last_dst_sync: datetime | None = None
        self._dst_sync_interval = timedelta(hours=1)

        # v4 services: offline-first Versions & Device Catalog, opt-in OTel
        # pipeline (default OFF), unified local-first write engine, and
        # decoupled battery association manager.
        self.catalog_service = CatalogUpdateService(
            hass,
            allow_remote_refresh=bool(
                entry.options.get(
                    CONF_CATALOG_REMOTE_REFRESH, DEFAULT_CATALOG_REMOTE_REFRESH
                )
            ),
        )
        self.telemetry = EG4TelemetryPipeline(
            hass,
            TelemetryConfig(
                tier=str(
                    entry.options.get(CONF_TELEMETRY_TIER, DEFAULT_TELEMETRY_TIER)
                ),
                include_model=bool(
                    entry.options.get(CONF_TELEMETRY_INCLUDE_MODEL, False)
                ),
                include_serial=bool(
                    entry.options.get(CONF_TELEMETRY_INCLUDE_SERIAL, False)
                ),
                ha_version=str(getattr(hass.config, "version", "unknown")),
                install_id=str(entry.options.get(CONF_TELEMETRY_INSTALL_ID, "")),
            ),
        )
        self.write_engine = ControlWriteEngine(telemetry=self.telemetry)
        self.battery_associations = BatteryAssociationManager()
        self._v4_profile_cache: dict[str, tuple[tuple[Any, ...], DeviceProfile]] = {}
        # Grace window after startup (~60s) before the first background OTel
        # flush so Home Assistant boot stays instant and never bursts the collector.
        self._last_v4_telemetry_flush: float = time.monotonic() - 240.0

        # Background task tracking for proper cleanup
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._background_scheduling_stopped = False
        self._shutdown_listener_fired: bool = False
        # Entry setup sets this immediately before forwarding the first
        # platform.  Failed setup uses it to avoid unloading platforms that
        # were never started while still rolling back partial forwarding.
        self._platform_setup_started: bool = False
        # Platform groups whose forward was at least attempted; failed-setup
        # rollback unloads exactly these (#520 review).
        self._forwarded_platforms: list[Platform] = []

        # Multi-call controls must be serialized as one logical transaction.
        # The low-level transport lock protects each individual request, but it
        # cannot stop another service call from interleaving between (for
        # example) a schedule's hour/minute writes or the battery regime's
        # charge/discharge writes.  Coordinator ownership shares the lock across
        # separate entity instances while the control key keeps unrelated
        # controls on the same inverter independent.
        # Module-level (see _CONTROL_TRANSACTION_LOCKS): a config-entry
        # reload must not hand out a fresh lock while the old coordinator's
        # write still holds the previous one — same reload-safety rationale
        # as update.py's per-serial _INSTALL_LOCKS (#526 review).

        # One missing-parameter loader per coordinator. Repeated update cycles
        # reuse this task instead of queuing identical forced reads behind the
        # dependency's parameter locks.
        self._missing_parameter_refresh_task: asyncio.Task[None] | None = None
        self._missing_parameter_active_serials: set[str] = set()
        self._missing_parameter_pending_serials: set[str] = set()
        self._missing_parameter_pending_data: dict[str, Any] | None = None
        # Per-inverter backoff shared by the automatic parameter paths (the
        # missing-parameter loader and the periodic refresh) after failed
        # reads (#734). Explicit and post-write reads are never gated.
        self._parameter_backoff: dict[str, ParameterBackoff] = {}
        # Inverters whose cloud parameter reads the portal refused with
        # ``apiBlocked``; each clears only on its own successful cloud read.
        self._parameter_reads_blocked: set[str] = set()

        # Firmware progress is an account-wide endpoint even though pylxpweb
        # exposes it on every device. Entries for separate plants on the same
        # account share a cancellation-shielded, refcounted single flight.
        self._firmware_status_flight: SharedFirmwareStatusFlight | None = None
        self._firmware_status_owner: object | None = None
        self._firmware_status_released = True
        self._firmware_prefetched_device_ids: set[int] = set()
        # Per-serial anchor of the firmware carry-forward window (#573):
        # last successful refresh, or the first failure when none ever
        # succeeded. Missing key = never polled (the None sentinel).
        self._firmware_poll_fresh_at: dict[str, float] = {}

        # Track availability state for Silver tier logging requirement
        self._last_available_state: bool = True

        # Inverter lookup cache for O(1) access (rebuilt when station loads)
        self._inverter_cache: dict[str, BaseInverter] = {}
        self._firmware_cache: dict[str, str] = {}
        # When the firmware of a local device was last asked for, as long as no
        # answer is cached; see _local_firmware_version.
        self._firmware_read_attempts: dict[str, float] = {}
        # What type code and firmware together say; see apply_firmware_rules.
        self._firmware_answers = stored_firmware_answers(
            entry.data.get(CONF_LOCAL_TRANSPORTS, [])
        )
        # Live type codes that a second read confirmed, and the entry data that
        # this coordinator saved with them; see _confirm_type_code.
        self._confirmed_type_codes: dict[str, tuple[int, str]] = {}
        self._type_codes_to_save = False
        # Serials whose second read or serial number did not match; the second
        # kind is not checked again before the next start or reload.
        self._type_code_doubts: set[str] = set()
        self._type_code_refused: set[str] = set()
        self.saved_entry_data: dict[str, Any] | None = None

        # Cloud per-string lifetime totals are reconstructed by summing yearly
        # chart rows. Persist their accepted response shape and floor so a
        # truncated payload after an HA restart cannot establish a lower baseline.
        self._pv_string_lifetime_year_counts: dict[tuple[str, int], int] = {}
        self._pv_string_lifetime_floors: dict[tuple[str, int], float] = {}
        self._pv_string_lifetime_store = Store[dict[str, list[float | int]]](
            hass,
            PV_STRING_LIFETIME_STORAGE_VERSION,
            f"{PV_STRING_LIFETIME_STORAGE_KEY}_{entry.entry_id}",
        )
        self._pv_string_lifetime_store_lock = asyncio.Lock()

        # Observe-only inverter clock discipline (#728 Phase 0): reads H12-H14
        # on a tracked background tick, never writes. Idle on HTTP entries.
        self._clock_observer = ClockObserver(hass, self, entry.entry_id)

        # Per-serial Quick Charge duration preference (minutes), set via the
        # Quick Charge Duration number entity. Defaults to
        # QUICK_CHARGE_DURATION_DEFAULT when a serial has no stored value.
        self._quick_charge_minutes: dict[str, int] = {}

        # MID device (GridBOSS) cache for LOCAL mode
        self._mid_device_cache: dict[str, Any] = {}

        # Per-device-removal observation ledger (device_removal.py):
        # identifier -> (monotonic last-seen, class), stamped once per
        # successful refresh. Each class has its own observed-since clock,
        # marking the start of the CURRENT contiguous run of cycles that
        # observed that class COMPLETELY (restarted after any failed,
        # cached, or silently-incomplete cycle) -- it gates the
        # class-specific continuous-absence windows so neither blind outage
        # time nor a swallowed discovery failure counts as absence. In-memory
        # on purpose: the observed-coverage requirement is the cold-start
        # safety.
        self._removal_identifier_last_seen: dict[
            str, tuple[float, str, str | None]
        ] = {}
        self._removal_device_observed_since: float | None = None
        self._removal_battery_observed_since: float | None = None
        self._removal_battery_parent_since: dict[str, float | None] = {}

        # GridBOSS smart port options (const/midbox.py): the monotonic
        # deadline of each GridBOSS's next full option read, and the count
        # of consecutive failed full reads (retry backoff).
        self._midbox_option_next_read: dict[str, float] = {}
        self._midbox_option_failures: dict[str, int] = {}
        self._cloud_smart_load_cache: dict[str, tuple[float, dict[int, bool]]] = {}

        # Round-robin battery cache for LOCAL/HYBRID Modbus.
        # Some inverter firmware rotates which physical batteries appear in the
        # fixed register slots (5002+) on each CAN bus poll.  We accumulate
        # readings keyed by battery serial so that all batteries eventually
        # appear as entities regardless of which slot they occupied.
        # Outer key = inverter serial, inner key = battery serial.
        self._battery_rr_cache: dict[str, dict[str, dict[str, Any]]] = {}
        # Legacy positional key shadow: battery serial → "inverter-NN" key in
        # first-seen order — the exact assignment the pre-#252 LOCAL path used.
        # Kept only so existing registry entries can be migrated to the
        # canonical serial-based keys (see battery_migration.py).
        self._battery_serial_to_key: dict[str, dict[str, str]] = {}
        # Next available index per inverter for the legacy shadow assignment.
        self._battery_next_index: dict[str, int] = {}
        # Batteries that report through another inverter than before, by their old
        # key; see battery_moves.py.
        self.battery_moves: dict[str, MoveEvidence] = {}
        # One-shot guard for #252 battery-identity registry migrations:
        # (inverter serial, legacy key) pairs already migrated this session.
        self._battery_key_migrations_done: set[tuple[str, str]] = set()
        # Cache keys created by the no-serial positional fallback (per
        # inverter).  When a serial later claims the same slot, the fallback
        # entry is retired — it was the same physical battery (#252 P0).
        self._battery_fallback_keys: dict[str, set[str]] = {}
        # Consecutive serial-less polls per (inverter, slot).  A positional
        # fallback entity is only exposed after _NO_SERIAL_EXPOSE_POLLS so a
        # slow-to-arrive serial can claim the identity before any positional
        # entity is instantiated (#252 cold start).
        self._battery_noserial_polls: dict[str, dict[int, int]] = {}
        # Inverters whose battery-identity migration is disabled this session
        # (rotating pack with unattributable positional history, or a
        # duplicate/misreported battery serial).  Sticky until restart;
        # positional registry rows are left untouched as orphans.
        self._battery_migration_suppressed: set[str] = set()
        # Positional fallback keys already announced by the shifted-slot
        # retirement sweep (#302).  The retired key's registry rows can
        # survive as orphans (the #252 migration renames first-seen-order
        # legacy keys, which need not match the slot-position fallback), so
        # the retirement is logged at INFO once per key — repeats from a
        # flapping serial fall back to DEBUG.
        self._battery_shift_retire_logged: set[str] = set()
        # Last published battery mapping per inverter (#258 beta.18): battery
        # entity availability is key-presence in device_data["batteries"], and
        # the HYBRID/CLOUD paths rebuild that dict from the cloud payload as
        # the BASELINE every cycle — a battery the cloud momentarily omits
        # (rotating >4 packs feed the cloud through the same firmware page
        # rotation) vanished and its entities flipped unavailable.  A battery
        # once published is carried forward with its last-known data instead;
        # staleness stays visible via battery_last_seen, never via
        # availability flapping.  Outer key = inverter serial.
        self._battery_carry_forward: dict[str, dict[str, dict[str, Any]]] = {}

        # Shared-battery secondary inverters: in parallel systems the CAN bus
        # connects only to the primary.  Secondaries (role >= 2) with
        # battery_count=0 get their battery bank sensors mirrored from the
        # primary.  This set tracks serials we've already logged about (one-shot).
        self._shared_battery_logged: set[str] = set()

        # Track whether local parameters have been loaded (deferred from first refresh
        # to avoid Modbus traffic overload during HA setup timeout window)
        self._local_parameters_loaded: bool = False

        # Static-data phase: first local refresh returns pre-populated sensor keys
        # with None values for immediate entity creation (zero Modbus reads).
        self._local_static_phase_done: bool = False

        # Data validation: opt-in corruption detection for local register reads.
        # When enabled, corrupt Modbus reads are rejected at two levels:
        # 1. Transport: canary-field checks (SoC>100, freq out-of-range) discard bad reads
        # 2. Device: lifetime energy monotonicity checks reject decreasing counters
        #    (validated in pylxpweb device refresh methods, not coordinator)
        self._data_validation_enabled: bool = entry.options.get(
            CONF_DATA_VALIDATION, False
        )

        # Bound per-device mapping/side-fetch processing. Raw pylxpweb request
        # chains have their own account budget installed above; this semaphore
        # alone cannot see refresh()'s nested gather() calls.
        self._api_semaphore = asyncio.Semaphore(3)

        # Consecutive update failure counter for stale data tolerance
        self.display_models: dict[str, str] = {}
        self._consecutive_update_failures: int = 0

        # Read both polling intervals from options
        is_local_connection = self.connection_type in (
            CONNECTION_TYPE_MODBUS,
            CONNECTION_TYPE_DONGLE,
            CONNECTION_TYPE_HYBRID,
            CONNECTION_TYPE_LOCAL,
        )
        default_sensor_interval = (
            DEFAULT_SENSOR_UPDATE_INTERVAL_LOCAL
            if is_local_connection
            else DEFAULT_SENSOR_UPDATE_INTERVAL_HTTP
        )
        sensor_interval_seconds = entry.options.get(
            CONF_SENSOR_UPDATE_INTERVAL, default_sensor_interval
        )
        http_interval_seconds = entry.options.get(
            CONF_HTTP_POLLING_INTERVAL, DEFAULT_HTTP_POLLING_INTERVAL
        )

        # Per-transport intervals for LOCAL mode with mixed transports.
        # Fallback chain: per-transport key → legacy sensor_update_interval → default.
        legacy_sensor_interval = entry.options.get(CONF_SENSOR_UPDATE_INTERVAL)
        self._modbus_interval: int = entry.options.get(
            CONF_MODBUS_UPDATE_INTERVAL,
            legacy_sensor_interval
            if legacy_sensor_interval is not None
            else DEFAULT_MODBUS_UPDATE_INTERVAL,
        )
        self._dongle_interval: int = entry.options.get(
            CONF_DONGLE_UPDATE_INTERVAL,
            legacy_sensor_interval
            if legacy_sensor_interval is not None
            else DEFAULT_DONGLE_UPDATE_INTERVAL,
        )

        # Per-transport last-poll timestamps (monotonic).  ``None`` means the
        # transport gate has never fired; a numeric zero is not a safe sentinel
        # because monotonic time is host uptime and may still be below the poll
        # interval immediately after boot.
        self._last_modbus_poll: float | None = None
        self._last_dongle_poll: float | None = None

        # Store HTTP polling interval for client cache alignment
        self._http_polling_interval: int = http_interval_seconds

        # Daily API counter persistence — survives config entry reloads via
        # hass.data (client instance gets destroyed/recreated on reload).
        # On reload: offset = stored total, client starts at 0, coordinator
        # returns offset + client_today. On day change: both reset to 0.
        today_ymd = time.localtime()[:3]
        daily_store = hass.data.get(f"{DOMAIN}_daily_api_count_{self.plant_id}")
        if daily_store and daily_store.get("ymd") == today_ymd:
            self._daily_api_offset: int = daily_store["count"]
        else:
            self._daily_api_offset = 0
        self._daily_api_ymd: tuple[int, int, int] = today_ymd

        # Coordinator interval depends on connection type:
        # HTTP-only: runs at HTTP polling interval (no local transport)
        # LOCAL with mixed transports: tick at fastest transport rate
        # Other local modes: use sensor interval directly
        if self.connection_type == CONNECTION_TYPE_HTTP:
            update_interval = timedelta(seconds=http_interval_seconds)
        elif self.connection_type in (CONNECTION_TYPE_LOCAL, CONNECTION_TYPE_HYBRID):
            # Both LOCAL and HYBRID use per-transport intervals.
            # HYBRID: coordinator ticks at fastest transport rate;
            # _should_poll_hybrid_local() gates MID refresh per dongle interval.
            transport_intervals = self._get_active_transport_intervals()
            fastest = (
                min(transport_intervals)
                if transport_intervals
                else sensor_interval_seconds
            )
            update_interval = timedelta(seconds=fastest)
        else:
            # MODBUS, DONGLE: single transport, use its interval directly
            update_interval = timedelta(seconds=sensor_interval_seconds)

        super().__init__(
            hass,
            _LOGGER,
            # Delay ConfigEntry's unload callback until every fallible setup
            # step succeeds. Passing the entry here would retain a partially
            # constructed coordinator if the listener/shared registration
            # below raised.
            config_entry=None,
            name=DOMAIN,
            update_interval=update_interval,
        )

        # Listener fan-out accounting. Device/station entities register the
        # smallest context they consume. Each refresh compares against a deep
        # pre-route snapshot because LOCAL carry-forward deliberately reuses
        # device dict objects and may mutate them while marking link failures.
        self._pending_listener_contexts: set[_ListenerContext] | None = None
        self._active_listener_contexts: set[_ListenerContext] | None = None
        self._last_listener_update_success: bool | None = None

        # Register shutdown listener to cancel background tasks on Home Assistant stop
        # Initialize flag before registering to ensure it exists
        self._shutdown_listener_fired = False
        self._shutdown_listener_remove: Callable[[], None] | None = (
            hass.bus.async_listen_once(
                "homeassistant_stop", self._async_handle_shutdown
            )
        )

        # Account-scoped registrations are deliberately the final constructor
        # step. DataUpdateCoordinator initialization and event-bus listener
        # setup can raise; acquiring shared owners before those operations
        # leaked an unreachable owner into hass.data after setup failed.
        if self.client is not None:
            budget: SharedCloudRequestBudget | None = None
            limiter: CloudRequestLimiter | None = None
            try:
                firmware_endpoint = self.client.api.firmware
                firmware_fetch = firmware_endpoint.get_firmware_update_status
                budget = acquire_shared_cloud_request_budget(
                    hass,
                    username=str(entry.data[CONF_USERNAME]),
                    base_url=cloud_base_url,
                    verify_ssl=cloud_verify_ssl,
                    limit=3,
                )
                # pylxpweb's Station and device refresh methods create their
                # own nested gather() fanout. Bound the common request boundary
                # so all plants on this exact account share three request
                # chains across startup, parameters, and supplemental reads.
                limiter = install_cloud_request_limiter(
                    self.client,
                    budget=budget,
                )
                setattr(
                    firmware_endpoint,
                    "get_firmware_update_status",
                    self._get_firmware_update_status_shared,
                )
                firmware_flight, firmware_owner = acquire_shared_firmware_status(
                    hass,
                    username=str(entry.data[CONF_USERNAME]),
                    base_url=cloud_base_url,
                    verify_ssl=cloud_verify_ssl,
                    fetch=firmware_fetch,
                )
            except BaseException:
                if limiter is not None:
                    limiter.close()
                if budget is not None:
                    release_shared_cloud_request_budget(hass, budget)
                remove_listener = self._shutdown_listener_remove
                if remove_listener is not None:
                    try:
                        remove_listener()
                    except ValueError:
                        pass
                    self._shutdown_listener_remove = None
                raise

            # No operation that can fail follows the firmware-owner acquire.
            # This makes construction transactional without needing async
            # cleanup from this synchronous initializer.
            self._cloud_request_budget = budget
            self._cloud_request_limiter = limiter
            self._cloud_request_budget_released = False
            self._firmware_status_flight = firmware_flight
            self._firmware_status_owner = firmware_owner
            self._firmware_status_released = False

        # Match DataUpdateCoordinator's normal ownership contract only after
        # construction is complete; ConfigEntry.async_on_unload is a plain
        # in-memory append and this is intentionally the final operation.
        self.config_entry = entry
        entry.async_on_unload(self.async_shutdown)

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from appropriate transport based on connection type.

        This is the main data update method called by Home Assistant's coordinator
        at regular intervals. Implements stale data tolerance: on transport failure,
        returns last-known-good data for up to 3 consecutive failures before marking
        entities unavailable.

        Returns:
            Dictionary containing all device data, sensors, and station information.

        Raises:
            ConfigEntryAuthFailed: If authentication fails (always immediate).
            UpdateFailed: If connection or API errors occur after 3 consecutive failures.
        """
        try:
            previous_data = _fast_data_snapshot(self.data)
        except Exception:  # pragma: no cover - defensive for future opaque values
            previous_data = None
        # Clear device_info caches at the start of each update cycle
        # so fresh data is used for any new entity registrations
        self.clear_device_info_caches()

        poll_start = time.monotonic()
        conn_mode = (
            "cloud"
            if self.connection_type == CONNECTION_TYPE_HTTP
            else (
                "hybrid" if self.connection_type == CONNECTION_TYPE_HYBRID else "local"
            )
        )
        try:
            data = await self._route_update_by_connection_type()
            self.telemetry.record_poll_duration(
                time.monotonic() - poll_start, connection_mode=conn_mode
            )
            # A write can be acknowledged after one endpoint's parameter read
            # completes while another endpoint/group is still awaited. Apply
            # retained seeds at the final no-await publish boundary too.
            self._overlay_parameter_write_seeds(data)
            self._consecutive_update_failures = 0

            # On startup (no prior cache), suppress 0 values for
            # total_increasing sensors.  These zeros are not real readings —
            # they come from default-initialized device models before the
            # first genuine Modbus/API response.  Publishing 0 causes HA's
            # statistics to record a false counter reset, permanently
            # inflating long-term energy totals.
            if self.data is None:
                for device_data in data.get("devices", {}).values():
                    sensors = device_data.get("sensors")
                    if not sensors:
                        continue
                    for key in _TOTAL_INCREASING_KEYS:
                        if key in sensors and sensors[key] == 0:
                            sensors[key] = None

            self._pending_listener_contexts = _listener_contexts_for_data_change(
                previous_data, data
            )

            # Stamp the per-device-removal observation ledger with this
            # cycle's provided identifiers, gated by whether discovery was
            # actually COMPLETE (a cycle can report success while pylxpweb
            # swallowed a device-list or battery fetch failure -- PR #489
            # fix round). Deliberately NOT on the 3-strike cached-fallback
            # path below -- served cache is old evidence, not a fresh
            # sighting. Peripheral bookkeeping: a fault here must never fail
            # the data update every sensor depends on, and clearing the
            # clocks fails safe (deletion refused) rather than open.
            try:
                device_list_ok, battery_ok = await assess_discovery_completeness(
                    self, data
                )
                record_provided_identifiers(self, data, device_list_ok, battery_ok)
            except Exception:  # noqa: BLE001
                self._removal_device_observed_since = None
                self._removal_battery_observed_since = None
                self._removal_battery_parent_since.clear()
                _LOGGER.warning(
                    "Device-removal observation bookkeeping failed this cycle; "
                    "deletions stay refused until it recovers",
                    exc_info=True,
                )

            try:
                async_check_moved_batteries(self, data)
            except Exception:  # noqa: BLE001 -- a notice must not fail the update
                _LOGGER.warning("Checking for moved batteries failed", exc_info=True)

            # Inverter clock observation (#728): a tracked background task
            # when due; it never delays or fails this update.
            observer = getattr(self, "_clock_observer", None)
            if observer is not None:
                observer.maybe_schedule()

            # v4 peripheral hooks: opt-in OTel evidence recording & daily
            # catalog ETag refresh (purely non-blocking, never fails update).
            try:
                self._run_v4_post_refresh(data)
            except Exception:  # noqa: BLE001
                _LOGGER.debug("v4 post-refresh hook skipped", exc_info=True)

            return data
        except ConfigEntryAuthFailed:
            self.telemetry.record_poll_error("auth")
            raise
        except UpdateFailed as err:
            err_lower = str(err).lower()
            err_cat = (
                "timeout"
                if "timeout" in err_lower
                else (
                    "api_blocked"
                    if "apiblocked" in err_lower
                    else ("connection" if "connect" in err_lower else "api_error")
                )
            )
            self.telemetry.record_poll_error(err_cat)
            self._consecutive_update_failures += 1
            if self._consecutive_update_failures < 3 and self.data is not None:
                # Serving cached data is not a fresh observation: break the
                # per-class removal observation runs so absence cannot
                # accumulate across the outage while last_update_success is
                # still True (PR #489 finding 3).
                self._removal_device_observed_since = None
                self._removal_battery_observed_since = None
                self._removal_battery_parent_since.clear()
                _LOGGER.warning(
                    "Update failure %d/3, serving cached data: %s",
                    self._consecutive_update_failures,
                    err,
                )
                cached_data = cast(dict[str, Any], self.data)
                self._pending_listener_contexts = _listener_contexts_for_data_change(
                    previous_data, cached_data
                )
                return cached_data
            raise

    @callback
    def async_update_listeners(self) -> None:
        """Notify only listeners whose consumed coordinator scope changed.

        Unscoped and foreign-context listeners retain Home Assistant's default
        always-notify contract. Initial data and availability transitions always
        notify the full graph. Only this integration's private scoped contexts
        are filtered, including on a repeated failure after their unavailable
        state was already published.
        """
        contexts = self._pending_listener_contexts
        availability_changed = (
            self._last_listener_update_success is None
            or self._last_listener_update_success != self.last_update_success
        )
        notify_all = availability_changed or contexts is None
        self._active_listener_contexts = None if notify_all else contexts
        selected_contexts = contexts if contexts is not None else set()
        try:
            for update_callback, context in list(self._listeners.values()):
                if (
                    notify_all
                    or not isinstance(context, _ListenerContext)
                    or context in selected_contexts
                ):
                    update_callback()
        finally:
            self._last_listener_update_success = self.last_update_success
            self._pending_listener_contexts = None
            self._active_listener_contexts = None

    @callback
    def async_set_updated_data(self, data: dict[str, Any]) -> None:
        """Set externally supplied data while retaining scoped dispatch semantics."""
        try:
            previous_data = _fast_data_snapshot(self.data)
        except Exception:  # pragma: no cover - defensive for future opaque values
            previous_data = None
        self._pending_listener_contexts = _listener_contexts_for_data_change(
            previous_data, data
        )
        super().async_set_updated_data(data)

    async def _route_update_by_connection_type(self) -> dict[str, Any]:
        """Route to the appropriate update method based on connection type."""
        if self.connection_type == CONNECTION_TYPE_MODBUS:
            return await self._async_update_modbus_data()
        if self.connection_type == CONNECTION_TYPE_DONGLE:
            return await self._async_update_dongle_data()
        if self.connection_type == CONNECTION_TYPE_HYBRID:
            return await self._async_update_hybrid_data()
        if self.connection_type == CONNECTION_TYPE_LOCAL:
            return await self._async_update_local_data()
        # Default to HTTP
        return await self._async_update_http_data()

    def _rebuild_inverter_cache(self) -> None:
        """Rebuild inverter lookup cache after station load."""
        self._inverter_cache = {}
        if self.station:
            for inverter in self.station.all_inverters:
                self._inverter_cache[inverter.serial_number] = inverter
            _LOGGER.debug(
                "Rebuilt inverter cache with %d inverters",
                len(self._inverter_cache),
            )

    def get_inverter_object(self, serial: str) -> BaseInverter | None:
        """Get inverter device object by serial number (O(1) cached lookup)."""
        return self._inverter_cache.get(serial)

    def has_http_api(self) -> bool:
        """Check if HTTP API is available (HTTP or Hybrid mode).

        Used to determine if HTTP-only features like Quick Charge are available.

        Returns:
            True if HTTP client is configured (HTTP or Hybrid mode).
        """
        return self.client is not None

    def is_transport_link_down(self, serial: str) -> bool:
        """Whether pylxpweb has declared this device's local transport link down.

        pylxpweb keeps the transport ATTACHED while the link is down (reads
        keep probing every cycle), so ``has_local_transport()`` stays True
        during an outage. Control writes use this to prefer the cloud
        immediately instead of waiting out a doomed Modbus timeout, and
        parameter refreshes use it to skip local reads that would hang.

        Delegates to :func:`coordinator_mixins.is_transport_link_down` — the
        single implementation, whose strict guards (transport must be
        attached, ``transport_link_down`` must be a real bool) keep stale
        attributes without a transport and older pylxpweb versions from ever
        reporting a down link.

        Args:
            serial: Device serial to check.

        Returns:
            True only when the device reports an attached-but-dead link.
        """
        device: Any = self.get_inverter_object(serial) or self._get_device_object(
            serial
        )
        if device is None:
            device = self._mid_device_cache.get(serial)
        return _device_transport_link_down(device)

    def require_client(self) -> LuxpowerClient:
        """Return the cloud API client or raise if no write path is available.

        Cloud-leg parameter writes need the HTTP client; when neither a local
        transport nor a cloud session is configured there is nowhere to write.

        Raises:
            HomeAssistantError: If no cloud API client is configured.
        """
        client = self.client
        if client is None:
            raise HomeAssistantError(
                "No local transport or cloud API available for parameter write."
            )
        return client

    async def _async_close_cloud_session(self) -> None:
        """Stop dependency-owned work, then detach the injected session."""
        cloud_session = self._cloud_session
        self._cloud_session = None
        await async_close_client_session(self.client, cloud_session)

    def _cancel_seed_settle_rechecks(self) -> None:
        """Cancel every pending seed-settle recheck timer (round 10).

        Shared by both teardown paths: HA's base ``_async_handle_shutdown``
        does not cancel our timers, so without this a pending recheck could
        fire its targeted refresh after the transports and cloud session
        were already shut down. Also latches scheduling closed (round 11):
        the cancel runs before the awaited base-class teardown, so an
        in-flight reconciliation completing during that await must not
        re-arm a timer. The latch is one-way — both callers are terminal
        for this coordinator instance.
        """
        self._parameter_seed_recheck_closed = True
        for cancel_recheck in self._parameter_seed_recheck_unsub.values():
            cancel_recheck()
        self._parameter_seed_recheck_unsub.clear()
        self._parameter_seed_recheck_at.clear()

    async def _async_handle_shutdown(self, event: Any) -> None:
        """Release the cloud wrapper when Home Assistant stops without unload."""
        self._cancel_seed_settle_rechecks()
        try:
            await super()._async_handle_shutdown(event)
        finally:
            await self._async_close_cloud_session()

    async def async_shutdown(self) -> None:
        """Shut down the coordinator and release its cookie-bearing session."""
        try:
            self._background_scheduling_stopped = True
            self._cancel_seed_settle_rechecks()
            pending_tasks = [t for t in list(self._background_tasks) if not t.done()]
            for task in pending_tasks:
                task.cancel()
            if pending_tasks:
                try:
                    await asyncio.wait_for(
                        asyncio.gather(*pending_tasks, return_exceptions=True),
                        timeout=5.0,
                    )
                except TimeoutError:
                    _LOGGER.debug(
                        "Timed out waiting for %d background task(s) to cancel",
                        len(pending_tasks),
                    )
            self._background_tasks.clear()
            if self.telemetry.enabled:
                try:
                    await asyncio.wait_for(self.telemetry.async_flush(), timeout=2.0)
                except Exception:  # noqa: BLE001
                    _LOGGER.debug("Final telemetry flush on shutdown skipped")
            await super().async_shutdown()
        finally:
            await self._async_close_cloud_session()

    async def refresh_inverter_params_if_linked(self, serial: str) -> None:
        """Refresh a device's parameters after a cloud write, unless link is down.

        Skipped on a down link: pylxpweb's parameter fetch has no link gate and
        the local reads would hang; the cloud-fallback cache seed (local_values)
        converges the entity instead.
        """
        inverter = self.get_inverter_object(serial)
        if inverter and not self.is_transport_link_down(serial):
            async with self._parameter_refresh_locks.setdefault(serial, asyncio.Lock()):
                await inverter._fetch_parameters()

    def params_are_local_raw(
        self, serial: str, *, include_configured: bool = False
    ) -> bool:
        """Whether this serial's parameter cache holds raw register values.

        True in local-only modes (the coordinator reads registers itself) and
        when the pylxpweb inverter object has a local transport attached
        (HYBRID ``local_transports``) — pylxpweb routes the parameter read
        through that transport, so the cache holds raw register values instead
        of the cloud's already-scaled/separated fields. The deprecated
        global-transport fallback inside ``has_local_transport()`` deliberately
        does NOT count: legacy flat HYBRID entries populate the cache from the
        cloud (scaled/decoded), and treating them as raw would mis-scale the
        display (12 kW would show 1.2) or hide packed schedule registers.

        Args:
            serial: Device serial to check.
            include_configured: Also treat a CONFIGURED-but-not-yet-attached
                local transport as local-raw. Used by setup-time gates
                (evaluated once, before a hybrid attach that fails at startup
                can recover) so a cloud-param-only entity is not slipped
                through; per-update entity reads leave this False and rely on
                the live transport instead.
        """
        if self.is_local_only():
            return True
        if include_configured and self.has_configured_local_transport(serial):
            return True
        inverter = self.get_inverter_object(serial)
        return getattr(inverter, "transport", None) is not None

    def note_parameters_written(
        self, serial: str, values: dict[str, Any], *, seed: bool | None = None
    ) -> None:
        """Merge acknowledged written parameter values into the cache and notify.

        Convergence for cloud-fallback writes while a local transport is
        attached: the follow-up local parameter refresh is skipped (link
        down) or may fail, and the #282 sticky carry-forward would otherwise
        pin the stale pre-write value until link recovery — visually
        reverting the entity after its optimistic value clears. The written
        value IS device truth (the cloud write was acknowledged), expressed
        in the same local-raw representation the attached-transport cache
        uses. A later successful parameter read that starts after the write
        overwrites it with fresh device data. Reads already in flight retain
        this acknowledged value instead of publishing their stale snapshot.

        ``seed`` overrides whether the values are armed as write seeds
        (default: when the serial's cache is local-raw). GridBOSS option
        writes pass True: their cache is filled by raw register reads in
        HYBRID too, where no pylxpweb inverter object marks it local-raw.
        """
        if not self.data:
            return
        freshness = self.parameter_freshness(serial)
        if freshness is not None:
            # #724: with library freshness, settings spelled differently per
            # source are tracked once per register (raw value) and written
            # back only in the representation the cache holds.
            values = canonical_setting_seeds(values)
        # Cloud-fed parameter caches get their own authoritative refresh and
        # must not retain a local-raw seed indefinitely. The generation
        # envelope is only needed when raw local register reads can race the
        # acknowledged write.
        if seed if seed is not None else self.params_are_local_raw(serial):
            self._parameter_write_generation += 1
            generation = self._parameter_write_generation
            seeds = self._parameter_write_seeds.setdefault(serial, {})
            now = time.monotonic()
            for key, value in values.items():
                seeds[key] = (value, generation)
                self._parameter_seed_confirmed.pop((serial, key), None)
                # Per-key settle stamp (#570 r8): only THIS key's window
                # re-arms; sibling keys keep their own clocks.
                self._parameter_write_seed_key_stamps[(serial, key)] = now
            self._parameter_write_seed_stamps[serial] = now
        params = self.data.setdefault("parameters", {}).setdefault(serial, {})
        for key, value in values.items():
            register = setting_seed_register(key)
            if register is not None:
                self._write_setting_seed(params, register, value, freshness)
                continue
            merged = resolve_parameter_seed(key, value, params.get(key))
            if merged is not _SEED_SKIP:
                params[key] = merged
        self._pending_listener_contexts = {
            device_listener_context(serial),
            DISCOVERY_LISTENER_CONTEXT,
        }
        self.async_update_listeners()

    def _schedule_seed_settle_recheck(
        self, serial: str, stamp: float, now: float
    ) -> None:
        """One-shot targeted refresh once the settle window expires (#570 r9).

        A disagreeing post-write read retains the seed but previously
        scheduled NO follow-up, so a never-propagating cloud write (or an
        immediate external change) left schedules and params-first numbers
        showing the seeded value until the default hourly parameter poll.
        Reuses the existing targeted per-device refresh
        (``async_refresh_device_parameters``) as a single deferred shot,
        deduplicated per serial — no new polling loop, at most one extra
        read per disagreement episode, respecting the read-budget
        conventions. The refresh reconciles through the normal pipeline:
        past the window an authoritative observation retires the seed to
        device truth (and the entity's optimistic/seeded value corrects);
        keys still inside their own windows re-arm this recheck naturally
        from that refresh's own reconciliation.

        The per-serial dedup keeps the EARLIEST deadline (round 10): the
        windows are per key, so when a later-expiring key's recheck is
        already pending, an earlier-expiring key's disagreement must pull
        the shot forward — otherwise that key's retained seed masks a
        genuine external change until the later window runs out.

        No-op once teardown has begun (round 11): a reconciliation still in
        flight during the awaited base-class teardown must not re-arm a
        timer that would refresh against closed transports. Once the timer
        FIRES (round 12) the latch is re-checked and the refresh runs as a
        coordinator-owned background task, so teardown starting mid-refresh
        cancels and awaits it instead of leaving unowned parameter I/O.
        """
        if self._parameter_seed_recheck_closed:
            return
        deadline = max(stamp + PARAMETER_WRITE_SEED_SETTLE, now) + 1.0
        pending_at = self._parameter_seed_recheck_at.get(serial)
        if pending_at is not None:
            if pending_at <= deadline:
                return
            cancel_pending = self._parameter_seed_recheck_unsub.pop(serial, None)
            if cancel_pending is not None:
                cancel_pending()

        async def _recheck_refresh() -> None:
            await self.async_refresh_device_parameters(serial)

        @callback
        def _recheck(_fire_time: datetime) -> None:
            self._parameter_seed_recheck_unsub.pop(serial, None)
            self._parameter_seed_recheck_at.pop(serial, None)
            # Fire-vs-teardown race (round 12): firing consumed the only
            # coordinator-owned cancel handle, so an unowned refresh here
            # would keep doing parameter I/O against detached transports /
            # a closing cloud session. Re-check the latch AFTER the fire,
            # and run the refresh as a tracked background task so
            # _cancel_background_tasks cancels and awaits it on teardown.
            if (
                self._parameter_seed_recheck_closed
                or self._background_scheduling_stopped
            ):
                return
            task = self.hass.async_create_task(_recheck_refresh())
            self._background_tasks.add(task)
            task.add_done_callback(self._remove_task_from_set)
            task.add_done_callback(self._log_task_exception)

        self._parameter_seed_recheck_at[serial] = deadline
        self._parameter_seed_recheck_unsub[serial] = async_call_later(
            self.hass, deadline - now, _recheck
        )

    def note_parameter_freshness(
        self, serial: str, published: dict[str, Any], freshness: Any
    ) -> None:
        """Record the library freshness snapshot for a published dict (#724)."""
        store = getattr(self, "_published_parameter_freshness", None)
        if store is None:  # coordinator stubs built without __init__
            if freshness is None:
                return
            store = self._published_parameter_freshness = {}
        if freshness is None:
            store.pop(serial, None)
        else:
            store[serial] = (published, freshness)

    def parameter_freshness(self, serial: str) -> Any:
        """pylxpweb freshness for ``serial``'s published parameters, or None.

        None on pylxpweb releases without per-setting freshness, before the
        first read, or once another path published a different dict.
        """
        entry = getattr(self, "_published_parameter_freshness", {}).get(serial)
        if entry is None:
            return None
        published, freshness = entry
        params = (self.data or {}).get("parameters", {}).get(serial)
        return freshness if params is published else None

    def _write_setting_seed(
        self,
        values: dict[str, Any],
        register: int,
        raw: int,
        freshness: Any,
    ) -> bool:
        """Write a register seed in the cache's form; False when unknown (#724).

        With invalidated metadata, overlay both forms if both already exist.
        If neither is readable, defer rather than inventing a new alias.
        """
        setting = PARAMETER_SETTINGS[register]
        source: ParameterSourceName | None = setting_source(freshness, values, setting)
        if source is None:
            if (
                read_setting(values, setting, "local") is None
                or read_setting(values, setting, "cloud") is None
            ):
                return False
            write_setting(values, setting, raw, "local")
            source = "cloud"
        write_setting(values, setting, raw, source)
        return True

    def has_active_parameter_write_seed(self, serial: str, key: str) -> bool:
        """True while an acknowledged-write seed overlays ``key`` for ``serial``.

        The read side of the #570 r7 convergence contract: while a seed is
        live (armed by :meth:`note_parameters_written`, retired by
        confirmation/settle/TTL in ``_reconcile_parameter_read`` /
        ``_overlay_parameter_write_seeds``), inverter-attribute-first number
        reads must prefer the seeded params-cache value — the pylxpweb
        object's attribute is refreshed from the still-stale local register
        and would otherwise shadow the acknowledged write.
        """
        seeds = self._parameter_write_seeds.get(serial)
        if not seeds:
            return False
        if key in seeds:
            return True
        # #724: a register-tracked setting is seeded by register, whichever
        # spelling the entity asks about.
        for register in (LOCAL_SETTING_KEYS.get(key), CLOUD_SETTING_KEYS.get(key)):
            if register is not None and setting_seed_id(register) in seeds:
                return True
        return False

    def _reconcile_parameter_read(
        self,
        serial: str,
        values: dict[str, Any],
        *,
        read_complete: bool,
        read_generation: int,
        observed_keys: Collection[str] | None = None,
        freshness: Any = None,
        fresh_read: Any = None,
    ) -> dict[str, Any]:
        """Reconcile a raw read with acknowledged writes around its lifetime.

        A complete read, or a partial read that contains a seeded key, may
        retire seeds that existed before the read began. A seed written after
        the read began is overlaid and retained for the next read. Partial
        reads keep seeds for ranges they did not observe. ``observed_keys``
        must contain only freshly read keys, never sticky carry-forward keys.

        ``freshness`` is pylxpweb's snapshot describing ``values`` (#724) and
        ``fresh_read`` its ``last_read`` ONLY when this fetch installed a new
        read (None after a failed fetch, whose snapshot still describes the
        previous read). A register-tracked seed (``parameter_settings``) is
        observed only when that new read refreshed its register, in whichever
        representation it returned — an alias the read did not return is
        never taken as confirming the seed — and a retained value is written
        back in the cache's representation only (deferred when unknown).
        """
        seeds = self._parameter_write_seeds.get(serial)
        if not seeds:
            return values

        reconciled = dict(values)
        remaining: dict[str, tuple[Any, int]] = {}
        now = time.monotonic()
        for key, (stored_seed, seed_generation) in seeds.items():
            register = setting_seed_register(key)
            if register is not None:
                self._reconcile_setting_seed(
                    serial,
                    key,
                    register,
                    (stored_seed, seed_generation),
                    values,
                    reconciled,
                    remaining,
                    read_generation=read_generation,
                    freshness=freshness,
                    fresh_read=fresh_read,
                    now=now,
                )
                continue
            seed_value = resolve_parameter_seed(key, stored_seed, values.get(key))
            if seed_value is _SEED_SKIP:
                # #724: this read holds the key in the other representation
                # (or not at all, for a format-guarded seed), so it neither
                # observes nor may carry the seed — keep it for a read in
                # the seed's own format, bounded by the seed TTL.
                remaining[key] = (stored_seed, seed_generation)
                continue
            observed_by_read = read_complete or (
                observed_keys is not None and key in observed_keys
            )
            if seed_generation <= read_generation and observed_by_read:
                observed_value = values.get(key, seed_value)
                if (
                    observed_value != seed_value
                    and (serial, key) not in self._parameter_seed_confirmed
                ):
                    # #570 r7: a fresh read that DISAGREES with the seed
                    # inside the settle window is pre-propagation stale
                    # data (the cloud ACKed the write; the register has
                    # not caught up) — keep the seed instead of
                    # "confirming" the pre-write value and reverting the
                    # entity. After the window, disagreement is
                    # authoritative device truth again.
                    # r8: the window is PER KEY — this key's own write
                    # stamp, never the serial-wide newest (a sibling write
                    # must not re-arm it) — and a key already CONFIRMED by
                    # an agreeing observation is exempt: its protection
                    # retired with the confirmation, so a later external
                    # change stays visible while siblings are written.
                    stamp = self._parameter_write_seed_key_stamps.get((serial, key))
                    if stamp is not None and now - stamp <= PARAMETER_WRITE_SEED_SETTLE:
                        # r9: the retained seed must resolve against
                        # reality within ~one settle window, not at the
                        # next hourly poll — schedule the one-shot
                        # targeted recheck at this key's settle expiry.
                        self._schedule_seed_settle_recheck(serial, stamp, now)
                        reconciled[key] = seed_value
                        remaining[key] = (stored_seed, seed_generation)
                        continue
                # Confirmed by an authoritative observation — but an OLDER
                # update cycle may still hold a pre-write snapshot it has not
                # published yet. Keep the seed at the freshly observed value
                # for a grace window so the final overlay repairs that
                # publication too, then let it expire.
                confirmed_key = (serial, key)
                confirmed_at = self._parameter_seed_confirmed.setdefault(
                    confirmed_key, now
                )
                if now - confirmed_at > PARAMETER_SEED_CONFIRMED_GRACE:
                    self._parameter_seed_confirmed.pop(confirmed_key, None)
                    self._parameter_write_seed_key_stamps.pop(confirmed_key, None)
                    continue
                reconciled[key] = observed_value
                remaining[key] = (observed_value, seed_generation)
                continue
            reconciled[key] = seed_value
            remaining[key] = (stored_seed, seed_generation)

        for key in seeds:
            if key not in remaining:
                self._parameter_write_seed_key_stamps.pop((serial, key), None)
        if remaining:
            self._parameter_write_seeds[serial] = remaining
        else:
            self._parameter_write_seeds.pop(serial, None)
            self._parameter_write_seed_stamps.pop(serial, None)
        return reconciled

    def _reconcile_setting_seed(
        self,
        serial: str,
        key: str,
        register: int,
        seed: tuple[Any, int],
        values: Mapping[str, Any],
        reconciled: dict[str, Any],
        remaining: dict[str, tuple[Any, int]],
        *,
        read_generation: int,
        freshness: Any,
        fresh_read: Any,
        now: float,
    ) -> None:
        """Reconcile one register-tracked seed against a read (#724).

        Same settle / confirmation / grace rules as a per-key seed, but the
        observation is the REGISTER as the read returned it: the packed
        alias for a local read, the hour/minute (or cloud-spelled) fields
        for a cloud read.
        """
        seed_value, seed_generation = seed
        setting = PARAMETER_SETTINGS[register]
        observed: int | None = None
        if (
            fresh_read is not None
            and seed_generation <= read_generation
            and register in fresh_read.registers
        ):
            observed = read_setting(values, setting, fresh_read.source, freshness)
        if observed is None:
            # Not re-read by a NEW read (or not in a readable form): keep the
            # acknowledged value, in the representation the cache holds.
            self._write_setting_seed(reconciled, register, seed_value, freshness)
            remaining[key] = seed
            return
        confirmed_key = (serial, key)
        if (
            observed != seed_value
            and confirmed_key not in self._parameter_seed_confirmed
        ):
            stamp = self._parameter_write_seed_key_stamps.get(confirmed_key)
            if stamp is not None and now - stamp <= PARAMETER_WRITE_SEED_SETTLE:
                # Inside the settle window a disagreeing read is
                # pre-propagation data (#570 r7): keep the seed.
                self._schedule_seed_settle_recheck(serial, stamp, now)
                self._write_setting_seed(reconciled, register, seed_value, freshness)
                remaining[key] = seed
                return
        confirmed_at = self._parameter_seed_confirmed.setdefault(confirmed_key, now)
        if now - confirmed_at > PARAMETER_SEED_CONFIRMED_GRACE:
            self._parameter_seed_confirmed.pop(confirmed_key, None)
            self._parameter_write_seed_key_stamps.pop(confirmed_key, None)
            return
        # Authoritative: hold the OBSERVED value through the grace window so
        # an older in-flight cycle cannot publish its pre-write snapshot.
        self._write_setting_seed(reconciled, register, observed, freshness)
        remaining[key] = (observed, seed_generation)

    def _overlay_parameter_write_seeds(self, data: dict[str, Any]) -> None:
        """Overlay retained parameter ACKs immediately before publishing data."""
        if not self._parameter_write_seeds:
            return

        # Expire whole-serial seed sets whose newest write is older than the
        # retention bound: past that point an unobserved seed is more likely
        # to mask real device state than to protect an acknowledged write.
        now = time.monotonic()
        for serial in list(self._parameter_write_seeds):
            stamp = self._parameter_write_seed_stamps.get(serial)
            if stamp is None or now - stamp > PARAMETER_WRITE_SEED_TTL:
                for key in self._parameter_write_seeds.get(serial, {}):
                    self._parameter_write_seed_key_stamps.pop((serial, key), None)
                self._parameter_write_seeds.pop(serial, None)
                self._parameter_write_seed_stamps.pop(serial, None)
                continue
            seeds = self._parameter_write_seeds[serial]
            for key in list(seeds):
                confirmed_at = self._parameter_seed_confirmed.get((serial, key))
                if (
                    confirmed_at is not None
                    and now - confirmed_at > PARAMETER_SEED_CONFIRMED_GRACE
                ):
                    seeds.pop(key, None)
                    self._parameter_seed_confirmed.pop((serial, key), None)
                    self._parameter_write_seed_key_stamps.pop((serial, key), None)
            if not seeds:
                self._parameter_write_seeds.pop(serial, None)
                self._parameter_write_seed_stamps.pop(serial, None)
        if not self._parameter_write_seeds:
            return

        devices = data.get("devices")
        device_serials = set(devices) if isinstance(devices, dict) else set()
        parameters = data.get("parameters")
        if not isinstance(parameters, dict):
            parameters = {}
            data["parameters"] = parameters

        for serial, seeds in self._parameter_write_seeds.items():
            serial_parameters = parameters.get(serial)
            if serial_parameters is None:
                # Do not resurrect a device removed from this coordinator.
                if serial not in device_serials:
                    continue
                serial_parameters = {}
                parameters[serial] = serial_parameters
            if not isinstance(serial_parameters, dict):
                continue
            freshness = self.parameter_freshness(serial)
            for key, (value, _generation) in seeds.items():
                register = setting_seed_register(key)
                if register is not None:
                    self._write_setting_seed(
                        serial_parameters, register, value, freshness
                    )
                    continue
                merged = resolve_parameter_seed(key, value, serial_parameters.get(key))
                if merged is not _SEED_SKIP:
                    serial_parameters[key] = merged

    def note_ac_couple_soc_written(
        self, serial: str, key: str, value: float | bool
    ) -> None:
        """Merge an acknowledged AC Couple write into its store (GH #352/#471).

        ``key`` is ``"start_soc"``, ``"end_soc"`` or ``"enabled"``; ``value``
        is the acknowledged whole-percent value or FUNC_AC_COUPLING_FUNCTION
        state.
        """
        self.note_cloud_param_store_written(AC_COUPLE_SOC_STORE, serial, key, value)

    def note_smart_load_written(
        self, serial: str, key: str, value: float | bool
    ) -> None:
        """Merge an acknowledged Smart Load write into its store (GH #499).

        ``key`` is one of the six ``SMART_LOAD_STORE`` fields; ``value`` is the
        acknowledged percent / kW / volt value, or the FUNC_SMART_LOAD_ENABLE
        state for ``"enabled"``.
        """
        self.note_cloud_param_store_written(SMART_LOAD_STORE, serial, key, value)

    def note_cloud_param_store_written(
        self,
        spec: CloudParamStoreSpec,
        serial: str,
        key: str,
        value: float | bool,
    ) -> None:
        """Merge an acknowledged cloud-only write into its dedicated store.

        These controls' values live in a per-family device-data store, NOT the
        parameter cache (GH #352 — no local register, so a HYBRID parameter
        refresh would wipe cache-seeded values). The written value IS device
        truth (the cloud write was acknowledged); merging it keeps the UI
        converged until the next throttled getter read confirms.

        Sibling-preserving by design: the store dict is copied and only
        ``key`` is replaced, so writing Start never blanks a known End value
        (and vice versa) — PR #380 review P1.

        Persistent write-seed registry (PR #471 review): the acknowledged
        write is ALSO recorded in the spec's seed registry — a per-serial dict
        that lives OUTSIDE ``self.data`` and therefore survives the wholesale
        ``self.data`` replacement at the end of a refresh cycle. Seeding only
        ``self.data`` is not enough: a refresh cycle already in flight
        snapshots the store (throttled carry-forward) BEFORE this write lands,
        then publishes that stale snapshot on completion — reverting the UI
        until the next 5-minute cloud read. Every carry-forward path re-applies
        the registry (:meth:`_overlay_cloud_param_store_seeds`), and a cloud
        read initiated AFTER the write clears it
        (:meth:`_fetch_cloud_param_store`).

        Each field carries its OWN timestamp (PR #471 round-2 review): a later
        write to one key must NOT renew an older key's seed, or an in-flight
        read fetching a legitimate external portal change to that older key
        would be clobbered by the stale seed. Seeds are keyed
        ``{serial: {store_key: {"value": ..., "at": monotonic}}}`` and each
        field's seed is applied/cleared independently.

        Args:
            spec: The cloud-only store the write belongs to.
            serial: Inverter serial number.
            key: Store key — one of ``spec.fields``.
            value: Acknowledged value, or the acknowledged function-param state
                for a boolean field.
        """
        now = time.monotonic()
        # Registry accessed directly rather than through
        # cloud_param_store_seeds(): this method is the one the entity write
        # paths reach on a MagicMock coordinator in tests, and every extra
        # self-call is a hop those tests must re-bind to prove the wiring.
        seeds: dict[str, dict[str, dict[str, Any]]] | None = getattr(
            self, spec.seeds_attr, None
        )
        if seeds is None:
            seeds = {}
            setattr(self, spec.seeds_attr, seeds)
        seeds.setdefault(serial, {})[key] = {
            "value": value,
            "at": now,
        }

        if not self.data:
            return
        device = self.data.get("devices", {}).get(serial)
        if device is None:
            return
        store = dict(device.get(spec.store_key) or {})
        store[key] = value
        store["fetched_at"] = now
        device[spec.store_key] = store
        self._pending_listener_contexts = {
            device_listener_context(serial),
            DISCOVERY_LISTENER_CONTEXT,
        }
        self.async_update_listeners()

    def _has_modbus_transport(self) -> bool:
        """Check if any Modbus TCP/Serial transport is configured."""
        if self._modbus_transport is not None:
            return True
        return any(
            c.get("transport_type") in ("modbus_tcp", "modbus_serial")
            for c in self._local_transport_configs
        )

    def _has_dongle_transport(self) -> bool:
        """Check if any WiFi Dongle transport is configured."""
        if self._dongle_transport is not None:
            return True
        return any(
            c.get("transport_type") == "wifi_dongle"
            for c in self._local_transport_configs
        )

    def _get_active_transport_intervals(self) -> list[int]:
        """Return per-transport intervals for all configured transport types."""
        intervals: list[int] = []
        if self._has_modbus_transport():
            intervals.append(self._modbus_interval)
        if self._has_dongle_transport():
            intervals.append(self._dongle_interval)
        return intervals

    def _align_inverter_cache_ttls(
        self, inverter: BaseInverter, transport_type: str
    ) -> None:
        """Set inverter cache TTLs to match coordinator's configured intervals.

        pylxpweb's ``set_transport_cache_ttls()`` uses hardcoded values, but the
        coordinator's intervals are user-configurable via the options flow.  This
        method overrides the pylxpweb defaults so the cache TTLs honour the
        user's settings.

        Args:
            inverter: BaseInverter instance whose cache TTLs should be set.
            transport_type: Transport type string (``modbus_tcp``, ``wifi_dongle``, etc.).
        """
        interval_map: dict[str, int] = {
            "modbus_tcp": self._modbus_interval,
            "modbus_serial": self._modbus_interval,
            "wifi_dongle": self._dongle_interval,
        }
        interval = interval_map.get(transport_type)
        if interval is None:
            return
        ttl = timedelta(seconds=interval)
        inverter.set_cache_ttls(runtime=ttl, energy=ttl, battery=ttl)

    @staticmethod
    def _poll_gate_key(transport_type: str) -> str:
        """Return the interval-gate key for a concrete transport type.

        Modbus TCP and serial intentionally share one configured interval and
        timestamp.  Callers that pre-compute due transports must therefore ask
        the gate once for the normalized key and apply that decision to both
        concrete types in the same coordinator tick.
        """
        if transport_type in ("modbus_tcp", "modbus_serial"):
            return "modbus"
        return transport_type

    def _should_poll_transport(self, transport_type: str) -> bool:
        """Check whether enough time has elapsed to poll this transport type.

        Uses monotonic timestamps. Returns True on the first call (timestamp is
        ``None``), including immediately after a fresh host boot.
        Updates the timestamp when returning True.
        """
        gate_key = self._poll_gate_key(transport_type)
        interval_map: dict[str, tuple[str, str]] = {
            "modbus": ("_last_modbus_poll", "_modbus_interval"),
            "wifi_dongle": ("_last_dongle_poll", "_dongle_interval"),
        }
        attrs = interval_map.get(gate_key)
        if attrs is None:
            return True  # Unknown type: always poll

        ts_attr, interval_attr = attrs
        now = time.monotonic()
        last_poll: float | None = getattr(self, ts_attr)
        interval: int = getattr(self, interval_attr)

        if last_poll is not None and now - last_poll < interval:
            return False

        setattr(self, ts_attr, now)
        return True

    def _suppress_battery_migration(
        self, inverter_serial: str, reason: str, *, level: int = logging.INFO
    ) -> None:
        """Disable #252 battery-identity migration for an inverter (sticky).

        Used when the legacy positional history cannot be attributed safely:
        rotating packs (positional keys were assigned in an order this
        session cannot reconstruct) or duplicate/misreported battery serials.
        Positional registry rows are left untouched as orphans — safe beats
        clever.  Logged once per inverter per session.
        """
        if inverter_serial in self._battery_migration_suppressed:
            return
        self._battery_migration_suppressed.add(inverter_serial)
        _LOGGER.log(
            level,
            "Battery identity migration disabled for inverter %s this "
            "session: %s. Existing positional battery entities are left "
            "untouched; stale ones can be removed manually from the device "
            "page (#252)",
            inverter_serial,
            reason,
        )

    def _register_battery_key_migrations(
        self,
        inverter_serial: str,
        pairs: dict[str, str],
        active_keys: Collection[str],
    ) -> None:
        """Run the #252 legacy→canonical battery-key registry migration.

        Called from the battery processing paths (LOCAL round-robin merge,
        HYBRID cloud baseline, CLOUD fallback) once the legacy positional key
        each battery *would* have had is known alongside its canonical
        serial-based key.

        Args:
            inverter_serial: Parent inverter serial number.
            pairs: Mapping of legacy positional key → canonical key.
            active_keys: Battery keys currently in use for this inverter
                (including debounced no-serial fallback slots).  A legacy key
                that is still an active key belongs to a live battery (mixed
                serial/no-serial pack) and is never migrated.
        """
        if inverter_serial in self._battery_migration_suppressed:
            return

        active = set(active_keys)
        pending: dict[str, str] = {}
        for old_key, new_key in pairs.items():
            if old_key == new_key:
                continue
            if (inverter_serial, old_key) in self._battery_key_migrations_done:
                continue
            if old_key in active:
                _LOGGER.debug(
                    "Skipping battery key migration %s -> %s for %s: "
                    "legacy key still active (mixed serial/no-serial pack)",
                    old_key,
                    new_key,
                    inverter_serial,
                )
                continue
            pending[old_key] = new_key

        if not pending:
            return

        # Same-inverter canonical-key collision safety: two legacy keys
        # resolving to one canonical target means two physical batteries
        # claim one identity — renaming would misbind history and the
        # duplicate-removal branch could delete a live battery's rows.
        # Drop the colliding pairs and warn.
        targets = list(pending.values())
        colliding = {t for t in targets if targets.count(t) > 1}
        if colliding:
            _LOGGER.warning(
                "Skipping battery key migration for inverter %s: multiple "
                "legacy keys resolve to the same canonical key(s) %s "
                "(duplicate battery identity in the payload?)",
                inverter_serial,
                sorted(colliding),
            )
            pending = {o: n for o, n in pending.items() if n not in colliding}
            if not pending:
                return

        # The done-guard is intentionally in-memory only: after a restart the
        # migration re-runs once per battery and finds nothing left to rename
        # (a proven no-op), so a persistent marker isn't warranted.  Retiring
        # the legacy shadow map entirely is deferred to 3.5.0.
        try:
            migrated = async_migrate_battery_keys(
                self.hass, self.entry.entry_id, inverter_serial, pending
            )
        except Exception:
            # Never let a registry problem take down the refresh; the pairs
            # are re-derived and retried (HYBRID/CLOUD: next refresh; LOCAL:
            # next restart/reload).
            _LOGGER.exception(
                "Battery identity migration failed for inverter %s; "
                "data refresh continues",
                inverter_serial,
            )
            return
        # Mark only the keys whose registry operations completed, so a
        # per-key failure or live-entity deferral is retried instead of
        # being lost for the session.
        for old_key in migrated:
            self._battery_key_migrations_done.add((inverter_serial, old_key))

    async def _write_with_local_transport(
        self,
        *,
        serial: str | None,
        no_transport_message: str,
        reconnect_message: str,
        reconnect_args: tuple[Any, ...],
        write: Callable[[Any], Awaitable[None]],
        success_message: str,
        success_args: tuple[Any, ...],
        failure_message: str,
        failure_args: tuple[Any, ...],
        translated_error: Callable[[Exception], str],
    ) -> bool:
        """Run the shared local-transport write and error-translation shell."""
        candidate = self.get_local_transport(serial)
        if candidate is None:
            raise HomeAssistantError(no_transport_message)

        try:
            transport = self._endpoint_bus_registry.validate_capability(
                candidate,
                serial=serial,
                expected_config=self._expected_bus_config(serial),
            )
            if transport is None:
                raise RuntimeError("Local transport is not owner-issued")

            target = control_target(self, serial) if serial else None
            requested = time.monotonic()
            async with transport.transaction():
                admitted = time.monotonic()
                if not transport.is_connected:
                    _LOGGER.debug(reconnect_message, *reconnect_args)
                    await transport.async_ensure_connected()
                # Bus acquisition and reconnect can both outlive discovery.
                if serial and control_target(self, serial) != target:
                    raise HomeAssistantError(
                        "Control target changed before local write"
                    )
                await write(transport)
            _LOGGER.debug(success_message, *success_args)
            # #738: split a slow control call into bus admission and wire time.
            _LOGGER.debug(
                "Local write timing for %s: admitted after %.2f s, "
                "acknowledged %.2f s later",
                serial,
                admitted - requested,
                time.monotonic() - admitted,
            )
            return True

        except Exception as err:
            _LOGGER.error(failure_message, *failure_args, err)
            raise HomeAssistantError(translated_error(err)) from err

    def _create_bus_capability(self, config: TransportConfig) -> EndpointBusCapability:
        """Create and track an owner-issued local capability."""
        eligibility = getattr(self, "_bus_owner_eligibility", None)
        snapshot_enabled = getattr(self, "connection_type", "") in (
            CONNECTION_TYPE_LOCAL,
            CONNECTION_TYPE_HYBRID,
        ) and bool(getattr(eligibility, "eligible", False))
        poll_interval = (
            getattr(self, "_modbus_interval", DEFAULT_MODBUS_UPDATE_INTERVAL)
            if config.transport_type
            in (TransportType.MODBUS_TCP, TransportType.MODBUS_SERIAL)
            else getattr(self, "_dongle_interval", DEFAULT_DONGLE_UPDATE_INTERVAL)
        )
        capability = self._endpoint_bus_registry.create_capability(
            config,
            snapshot_enabled=snapshot_enabled,
            poll_interval_seconds=poll_interval,
            raw_transport_factory=getattr(self, "_raw_transport_factory", None),
        )
        self._bus_capabilities.add(capability)
        self._bus_capability_configs[capability] = config
        return capability

    def _prune_bus_capability_tracking(self) -> None:
        """Retain only live or terminally retryable capabilities."""
        self._bus_capabilities.intersection_update(
            capability
            for capability in self._bus_capabilities
            if self._endpoint_bus_registry.is_retained_capability(capability)
        )
        for capability in self._bus_capability_configs.keys() - self._bus_capabilities:
            del self._bus_capability_configs[capability]

    def _expected_bus_config(self, serial: str | None) -> TransportConfig | None:
        """Return the one live configured endpoint for a device serial."""
        if serial is None:
            return None
        configs = [
            config
            for capability, config in self._bus_capability_configs.items()
            if config.serial == serial
            and self._endpoint_bus_registry.is_retained_capability(capability)
        ]
        return configs[0] if len(configs) == 1 else None

    def quick_charge_dongle(self, serial: str) -> EndpointBusCapability | None:
        """Resolve one attached, owner-issued LOCAL dongle for the tested unit."""
        device = (self.data or {}).get("devices", {}).get(serial, {})
        if (
            not self.is_local_only()
            or self.has_http_api()
            or not self.last_update_success
            or device.get("error")
            or device.get("type") != "inverter"
            or device.get("serial") != serial
            or not uses_h234_quick_charge(device)
        ):
            return None
        inverter = self.get_inverter_object(serial)
        config = self._expected_bus_config(serial)
        if (
            inverter is None
            or inverter.serial_number != serial
            or not isinstance(inverter.transport, EndpointBusCapability)
            or inverter.transport is not self.get_local_transport(serial)
            or _device_transport_link_down(inverter)
            or config is None
            or config.transport_type != TransportType.WIFI_DONGLE
        ):
            return None
        capability = self._endpoint_bus_registry.validate_capability(
            inverter.transport, serial=serial, expected_config=config
        )
        if (
            capability is None
            or self._bus_capability_configs.get(capability) is not config
        ):
            return None
        return capability

    def _inverter_register_write(
        self, serial: str | None, register: int, value: int
    ) -> Callable[[EndpointBusCapability], Awaitable[None]]:
        """Return a write by address that first checks the device type (#846)."""

        async def write(transport: EndpointBusCapability) -> None:
            target = control_target(self, serial) if serial else None
            await _refuse_other_device_type(
                transport.read_device_type, target[1] if target else None
            )
            # The bus lease does not stop discovery during that read.
            if serial and control_target(self, serial) != target:
                raise HomeAssistantError("Control target changed before local write")
            await transport.write_parameters({register: value})

        return write

    async def write_quick_charge_dongle(self, serial: str, minutes: int) -> bool:
        """Send one explicit switch command. Never replay an ambiguous start."""
        if type(minutes) is not int or not 0 <= minutes <= CCAA_START_MAX:
            raise HomeAssistantError("Local Quick Charge supports up to 60 minutes")
        dongle: EndpointBusCapability | None = self.quick_charge_dongle(serial)
        if dongle is None:
            raise HomeAssistantError("No verified local Quick Charge connection")
        inverter = self.get_inverter_object(serial)
        async with dongle.transaction():
            # Discovery and firmware are cached. Verify the wire target again
            # under the same endpoint lease used for the single FC06 command.
            if (
                await dongle.read_serial_number() != serial
                or await dongle.read_device_type() != DEVICE_TYPE_CODE_SNA_6000XP
                or (await dongle.read_firmware_version()).lower() != "ccaa-1515"
                or self.get_inverter_object(serial) is not inverter
                or self.quick_charge_dongle(serial) is not dongle
            ):
                raise HomeAssistantError("Quick Charge device identity changed")
            # The named dongle writer retries the entire sequence on ACK loss.
            # A second H234 write could restart a charge another controller stopped.
            return await dongle.write_parameters({234: minutes})

    def ac_charge_start_1_capability(self, serial: str) -> EndpointBusCapability | None:
        """Resolve the attached, owner-issued LOCAL capability for the #766 unit.

        Mirrors :meth:`quick_charge_dongle`: the cached gate, the live inverter
        object, its transport, the link state and the expected bus config must
        all agree, or there is no capability to write through.
        """
        if not ac_charge_start_1_local_allowed(self, serial):
            return None
        inverter = self.get_inverter_object(serial)
        config = self._expected_bus_config(serial)
        if (
            inverter is None
            or inverter.serial_number != serial
            or not isinstance(inverter.transport, EndpointBusCapability)
            or inverter.transport is not self.get_local_transport(serial)
            or _device_transport_link_down(inverter)
            or config is None
        ):
            return None
        capability = self._endpoint_bus_registry.validate_capability(
            inverter.transport, serial=serial, expected_config=config
        )
        if (
            capability is None
            or self._bus_capability_configs.get(capability) is not config
        ):
            return None
        return capability

    async def write_ac_charge_start_1_verified(self, serial: str, value: int) -> bool:
        """Write H68 only after re-reading the #766 identity on the same bus lease.

        Published model and firmware are cached, so they are only a pre-check.
        Inside the transaction the serial, H19, H0-H1 model decode and raw
        H7-H10 words are read live. The attachment is resolved before and after
        those reads. Any mismatch, read failure or unacknowledged write raises.
        """
        if not is_packed_schedule_time(value):
            raise HomeAssistantError("Invalid AC charge start time value")
        expected = self.ac_charge_start_1_capability(serial)
        if expected is None:
            raise HomeAssistantError(
                "Local AC charge start time writes are not verified for this device"
            )
        inverter = self.get_inverter_object(serial)

        def attached(transport: EndpointBusCapability) -> bool:
            return (
                transport is expected
                and self.get_inverter_object(serial) is inverter
                and self.ac_charge_start_1_capability(serial) is transport
            )

        async def write(transport: EndpointBusCapability) -> None:
            if not attached(transport):
                raise HomeAssistantError("AC charge start device identity changed")
            serial_ok = await transport.read_serial_number() == serial
            type_ok = await transport.read_device_type() == DEVICE_TYPE_CODE_SNA
            model_words = await transport.read_parameters(0, 2)
            model = (
                InverterModelInfo.from_registers(
                    model_words[0], model_words[1]
                ).get_model_name(DEVICE_TYPE_CODE_SNA)
                if isinstance(model_words, dict)
                and all(type(model_words.get(r)) is int for r in (0, 1))
                else None
            )
            fw = await transport.read_parameters(7, 4)
            firmware_ok = (
                isinstance(fw, dict)
                and all(type(fw.get(r)) is int for r in (7, 8, 9, 10))
                and "".join(
                    chr(b)
                    for word in (fw[7], fw[8])
                    for b in (word & 0xFF, (word >> 8) & 0xFF)
                ).lower()
                == H68_TESTED_FIRMWARE_PREFIX
                and (fw[9], fw[10]) == H68_TESTED_FIRMWARE_VERSION_WORDS
            )
            if not (
                serial_ok
                and type_ok
                and model == H68_TESTED_MODEL
                and firmware_ok
                and attached(transport)
            ):
                raise HomeAssistantError("AC charge start device identity changed")
            if not await transport.write_parameters({68: value}):
                raise HomeAssistantError("AC charge start write was not acknowledged")

        return await self._write_with_local_transport(
            serial=serial,
            no_transport_message="No local transport available for register write",
            reconnect_message="Reconnecting transport for %s before writing register %d",
            reconnect_args=(serial, 68),
            write=write,
            success_message="Wrote verified register %d = %s",
            success_args=(68, value),
            failure_message="Failed to write register %d: %s",
            failure_args=(68,),
            translated_error=lambda err: f"Failed to write register 68: {err}",
        )

    async def write_pv_input_mode_verified(
        self,
        serial: str,
        value: int,
        observation: PVInputModeObservation,
    ) -> bool:
        """Write H20 only over a freshly read, recognized value (#798).

        A write replaces the whole register, so the current raw word is read
        live on the same bus lease immediately before the write. The device
        type is read before that: register 20 holds the smart port modes of a
        GridBOSS, and those can look like a PV input mode (#846). An
        unrecognized word (outside 0-7) refuses the write: bits this
        integration does not understand must not be overwritten. The control
        target captured before admission is re-checked after that read, since
        the lease serializes the endpoint, not discovery. After the FC06
        write the register is read back on the same lease. Only that readback
        can show success, and the caller judges it: ``observation.after`` is
        None when it failed.

        A dongle reply does not say which request it answers. pylxpweb
        therefore never sends a request on a connection that still
        owes the reply to an earlier one (pylxpweb #464), so a late reply
        cannot authorize or confirm this write. Two things remain assumed, not
        checked on hardware: the dongle does not answer on a new connection
        what was asked on the old one, and no stray reply arrives for exactly
        this inverter, function and register.

        ``observation`` records what happened, so the caller can tell a
        refusal (``refused``) or an ambiguous dispatch (``dispatched`` without
        ``written``) from a failure before anything was sent, and can verify
        the write without the shared parameter cache. The coordinator's write
        shell re-raises every failure as ``HomeAssistantError``, so these
        flags are the only reliable distinction.

        Only WiFi dongle connections are allowed: their write path sends each
        FC06 exactly once (no request-level resend), so the pre-read is the
        last observation before the only frame. Modbus TCP/serial connections
        are refused because the library lets pymodbus resend an
        unacknowledged write within one call.

        Raises:
            HomeAssistantError: non-dongle or untracked connection, no
                transport, unsupported or changed target, refusal, read or
                write failure, or an unacknowledged write.
        """
        if type(value) is not int or decode_pv_input_mode(value) is None:
            raise HomeAssistantError(f"Invalid PV input mode value: {value!r}")
        # Single-attempt FC06 only. The WiFi dongle transport sends a write
        # with no request-level resend; the Modbus TCP/serial transports let
        # pymodbus resend an unacknowledged frame inside one call, which
        # could rewrite H20 after it changed, without a fresh pre-read. A
        # single-attempt write was tried and shelved, because a buffered frame
        # can still leave after the call has ended (pylxpweb #453).
        config = self._expected_bus_config(serial)
        if config is None or config.transport_type != TransportType.WIFI_DONGLE:
            raise HomeAssistantError(
                "PV input mode can only be changed locally over a WiFi dongle "
                "connection. A Modbus connection may send a write late or more "
                "than once, which this register does not allow. "
                f"{PV_INPUT_MODE_PORTAL_HINT}"
            )
        target = control_target(self, serial)
        if target is None:
            raise HomeAssistantError("Inverter control is no longer supported")

        async def write(transport: EndpointBusCapability) -> None:
            try:
                await _refuse_other_device_type(transport.read_device_type, target[1])
            except WrongDeviceKindError as err:
                observation.refused = True
                raise HomeAssistantError(
                    f"PV input mode not changed: {err} {PV_INPUT_MODE_PORTAL_HINT}"
                ) from err
            firmware = (
                await transport.read_firmware_version()
                if target[0] == INVERTER_FAMILY_LXP
                else ""
            )
            if refusal := pv_input_mode_local_refusal(target, firmware):
                observation.refused = True
                raise HomeAssistantError(
                    f"PV input mode not changed: {refusal}. {PV_INPUT_MODE_PORTAL_HINT}"
                )
            words = await transport.read_parameters(PV_INPUT_MODE_REGISTER, 1)
            raw = words.get(PV_INPUT_MODE_REGISTER) if isinstance(words, dict) else None
            observation.before = raw if type(raw) is int else None
            if decode_pv_input_mode(raw) is None:
                observation.refused = True
                raise HomeAssistantError(
                    "PV input mode not changed: register 20 reads "
                    f"{raw!r}, not a known mode 0-7"
                )
            if control_target(self, serial) != target:
                observation.refused = True
                raise HomeAssistantError("Control target changed before local write")
            observation.dispatched = True
            try:
                acknowledged = await transport.write_parameters(
                    {PV_INPUT_MODE_REGISTER: value}
                )
            except Exception as err:
                raise HomeAssistantError(
                    f"{PV_INPUT_MODE_UNKNOWN_OUTCOME} ({err})"
                ) from err
            if not acknowledged:
                raise HomeAssistantError(PV_INPUT_MODE_UNKNOWN_OUTCOME)
            observation.written = True
            try:
                await asyncio.sleep(_PV_INPUT_MODE_VERIFY_DELAY)
                words = await transport.read_parameters(PV_INPUT_MODE_REGISTER, 1)
            except Exception as err:  # noqa: BLE001 - readback is diagnostic
                _LOGGER.debug("PV input mode readback failed for %s: %s", serial, err)
                return
            raw = words.get(PV_INPUT_MODE_REGISTER) if isinstance(words, dict) else None
            observation.after = raw if type(raw) is int else None

        return await self._write_with_local_transport(
            serial=serial,
            no_transport_message="No local transport available for register write",
            reconnect_message="Reconnecting transport for %s before writing register %d",
            reconnect_args=(serial, PV_INPUT_MODE_REGISTER),
            write=write,
            # ACK only: the caller compares the readback.
            success_message="Register %d write of %s acknowledged",
            success_args=(PV_INPUT_MODE_REGISTER, value),
            failure_message="Failed to write register %d: %s",
            failure_args=(PV_INPUT_MODE_REGISTER,),
            translated_error=lambda err: (
                f"Failed to write register {PV_INPUT_MODE_REGISTER}: {err}"
                + ("" if PORTAL in str(err) else f". {PV_INPUT_MODE_PORTAL_HINT}")
            ),
        )

    async def write_named_parameter(
        self,
        parameter: str,
        value: Any,
        serial: str | None = None,
    ) -> bool:
        """Write a parameter using its HTTP API-style name.

        Uses pylxpweb's write_named_parameters() which handles:
        - Mapping parameter names to register addresses
        - Combining bit fields into register values
        - Inverter family-specific register layouts

        Args:
            parameter: Parameter name (e.g., "FUNC_EPS_EN", "HOLD_AC_CHARGE_SOC_LIMIT")
            value: Value to write (bool for FUNC_*/BIT_* params, int for others)
            serial: Device serial for LOCAL mode with multiple devices

        Returns:
            True if write succeeded, False otherwise.

        Raises:
            HomeAssistantError: If no local transport or write fails.

        Example:
            # Write a boolean bit field
            await coordinator.write_named_parameter("FUNC_EPS_EN", True)

            # Write an integer value
            await coordinator.write_named_parameter("HOLD_AC_CHARGE_SOC_LIMIT", 95)
        """
        return await self._write_with_local_transport(
            serial=serial,
            no_transport_message="No local transport available for parameter write",
            reconnect_message="Reconnecting transport for %s before writing %s",
            reconnect_args=(serial, parameter),
            write=lambda transport: transport.write_named_parameters(
                {parameter: value}
            ),
            success_message="Wrote parameter %s = %s",
            success_args=(parameter, value),
            failure_message="Failed to write parameter %s: %s",
            failure_args=(parameter,),
            translated_error=lambda err: (
                f"Failed to write parameter {parameter}: {err}"
            ),
        )

    async def write_raw_parameter(
        self,
        address: int,
        value: int,
        serial: str | None = None,
    ) -> bool:
        """Write a single holding register by raw address via the local transport.

        For registers with no pylxpweb name-map entry AND no cloud parameter
        name — e.g. HOLD 117 (PtoUserStartchg, GH #272), which the cloud
        remoteRead names ``<EMPTY>`` on every scanned model. Named writes
        (:meth:`write_named_parameter`) remain the path for any register
        pylxpweb knows; raw writes bypass the name map entirely, so callers
        must pass the exact unsigned 16-bit register value (mask signed
        values with ``& 0xFFFF``).

        For inverters only: the device type is read first, and another type of
        device is refused (#846).

        Args:
            address: Holding register address.
            value: Unsigned 16-bit register value to write.
            serial: Device serial for LOCAL mode with multiple devices.

        Returns:
            True if write succeeded.

        Raises:
            HomeAssistantError: If no local transport or write fails.
        """
        return await self._write_with_local_transport(
            serial=serial,
            no_transport_message="No local transport available for parameter write",
            reconnect_message="Reconnecting transport for %s before writing register %d",
            reconnect_args=(serial, address),
            write=self._inverter_register_write(serial, address, value),
            success_message="Wrote raw register %d = %s",
            success_args=(address, value),
            failure_message="Failed to write register %d: %s",
            failure_args=(address,),
            translated_error=lambda err: f"Failed to write register {address}: {err}",
        )

    async def write_register(
        self,
        register: int,
        value: int,
        serial: str | None = None,
    ) -> bool:
        """Write a raw holding register through the local transport.

        The raw-register sibling of :meth:`write_named_parameter`, for
        registers whose local name mapping is absent or wrong (e.g. the
        packed AC-charge schedule registers 68-73, issue #277 — their
        pylxpweb names misdescribe the packed hour|minute layout). A single
        register is written per call, which the transports send as a Modbus
        FC06 single-register write — schedule registers reject FC16
        multi-register writes.

        For inverters only: the device type is read first, and another type of
        device is refused (#846).

        NOTE: functionally overlaps :meth:`write_raw_parameter` (GH #272);
        consolidating the two is a documented deferred cleanup — do not
        merge them piecemeal.

        Args:
            register: Holding register address.
            value: Raw 16-bit register value to write.
            serial: Device serial for LOCAL mode with multiple devices.

        Returns:
            True if write succeeded.

        Raises:
            HomeAssistantError: If no local transport or write fails.
        """
        return await self._write_with_local_transport(
            serial=serial,
            no_transport_message="No local transport available for register write",
            reconnect_message="Reconnecting transport for %s before writing register %d",
            reconnect_args=(serial, register),
            write=self._inverter_register_write(serial, register, value),
            success_message="Wrote register %d = %s",
            success_args=(register, value),
            failure_message="Failed to write register %d: %s",
            failure_args=(register,),
            translated_error=lambda err: f"Failed to write register {register}: {err}",
        )

    async def write_midbox_options(self, serial: str, values: dict[str, Any]) -> None:
        """Write GridBOSS smart port option fields via the local transport.

        ``values`` maps option names from ``MIDBOX_OPTION_FIELDS`` (layout
        and evidence in const/midbox.py) to new values; all of them must
        live in the same holding register. The register is unmapped in
        pylxpweb's MIDBOX name map, so this is a read-modify-write against a
        FRESH read — a cached base could clobber sibling fields changed in
        the portal since the last poll — under a per-register transaction
        lock (reload-safe, like the other multi-call controls), so two rapid
        writes cannot interleave their read/write pairs. Only the named
        fields' bits change.

        The device type, that read and the write share one bus turn, so all
        three go to the same device. If it is not a GridBOSS, nothing is
        written (#846).

        The verify read waits ``_MIDBOX_VERIFY_DELAY`` first: the GridBOSS
        reverts a function bit that does not match the port's mode within a
        second, and an immediate read-back would still show the written
        value. Its decode is the state source: it seeds the parameter cache
        (entities converge without waiting for the next option read), and a
        field that does not read back as written raises — the firmware-NAK
        class where a write echoes OK but silently does not stick
        (#251/#331 precedent).

        The seed is marked confirmed at once. It still repairs a read that
        was in flight during the write, but the next fresh read wins
        outright: the 30 s settle window exists for cloud writes still
        propagating, and would hide a later revert or portal change here.

        Raises:
            HomeAssistantError: If no local transport is available, a value
                does not fit its field, any read/write fails, or the device
                does not keep the written value.
        """
        fields = {name: MIDBOX_OPTION_FIELDS[name] for name in values}
        registers = {field.register for field in fields.values()}
        if len(registers) != 1:
            raise ValueError(f"Options span more than one register: {sorted(values)}")
        register = registers.pop()
        names = ", ".join(sorted(values))
        async with self.control_transaction_lock(serial, f"midbox_{register}"):
            transport: EndpointBusCapability | None = self._midbox_transport(serial)
            if not transport:
                raise HomeAssistantError(
                    "No local transport available for GridBOSS smart port write"
                )

            async def read_register(address: int) -> int:
                block = await self._read_midbox_block(transport, address, 1)
                return block[address]

            try:
                async with transport.transaction():
                    if not transport.is_connected:
                        await transport.connect()
                    await _refuse_other_device_type(
                        lambda: read_register(_DEVICE_TYPE_REGISTER),
                        DEVICE_TYPE_CODE_GRIDBOSS,
                    )
                    raw = await read_register(register)
                    new_raw = raw
                    for name, value in values.items():
                        new_raw = encode_midbox_field(fields[name], new_raw, value)
                    if new_raw != raw:
                        await transport.write_parameters({register: new_raw})
                if new_raw != raw:
                    await asyncio.sleep(_MIDBOX_VERIFY_DELAY)
                verified_raw = await read_register(register)
            except WrongDeviceKindError as err:
                _LOGGER.error("Refused to write %s for %s: %s", names, serial, err)
                raise HomeAssistantError(f"Failed to write {names}: {err}") from err
            except ValueError as err:
                raise HomeAssistantError(f"Invalid value for {names}: {err}") from err
            except Exception as err:
                _LOGGER.error("Failed to write %s for %s: %s", names, serial, err)
                raise HomeAssistantError(f"Failed to write {names}: {err}") from err

        # Post-write truth for every field in the register — a concurrent
        # portal-side change of a sibling field lands here too.
        verified = decode_midbox_options({register: verified_raw})
        self.note_parameters_written(serial, verified, seed=True)
        confirmed_at = time.monotonic()
        for key in verified:
            self._parameter_seed_confirmed[(serial, key)] = confirmed_at
        rejected = [
            name
            for name, field in fields.items()
            if decode_midbox_field(field, verified_raw)
            != decode_midbox_field(field, new_raw)
        ]
        if rejected:
            raise HomeAssistantError(
                f"{', '.join(rejected)} write was rejected by the device "
                f"(register {register} reads 0x{verified_raw:04x})"
            )
        _LOGGER.debug("Wrote %s for %s (register %s)", values, serial, register)

    def _midbox_transport(self, serial: str) -> Any | None:
        """The GridBOSS's local transport: LOCAL device cache, else the station MID.

        ``get_local_transport`` does not cover a HYBRID GridBOSS (its
        transport hangs off ``station.all_mid_devices``, which that lookup
        never searches) and falls back to a legacy single-device transport
        that belongs to an inverter, so GridBOSS option I/O resolves here.
        """
        mid_device = self._mid_device_cache.get(serial)
        candidate = getattr(mid_device, "transport", None)
        if candidate is not None:
            return candidate
        station = self.station
        for mid in getattr(station, "all_mid_devices", None) or []:
            if str(mid.serial_number) == serial:
                candidate = getattr(mid, "transport", None)
                return candidate
        return None

    # ── Battery control regime (SOC vs Voltage, register 179 bits 9/10) ──────

    def control_transaction_lock(self, serial: str, control: str) -> asyncio.Lock:
        """Return the lock for one device's logical multi-call control.

        Locks live for the coordinator lifetime.  Both key components come from
        the configured device/control tables, so this dictionary is bounded by
        the number of entities rather than by user-provided values.
        """
        key = (serial, control)
        lock = _CONTROL_TRANSACTION_LOCKS.get(key)
        if lock is None:
            lock = asyncio.Lock()
            _CONTROL_TRANSACTION_LOCKS[key] = lock
        return lock

    def get_configured_control_modes(self) -> tuple[str, str]:
        """Return the configured ``(charge_mode, discharge_mode)`` for entity gating.

        Reads the stored options, defaulting to SOC (closed-loop) so existing
        installs keep their historical behavior (only SOC limit controls
        enabled). Used to compute ``entity_registry_enabled_default``.
        """
        options = self.entry.options
        charge = options.get(CONF_CHARGE_CONTROL_MODE, DEFAULT_CONTROL_MODE)
        discharge = options.get(CONF_DISCHARGE_CONTROL_MODE, DEFAULT_CONTROL_MODE)
        return str(charge), str(discharge)

    def get_live_control_mode(self, serial: str, *, discharge: bool = False) -> str:
        """Return the live battery control regime for a device from polled params.

        Reads register 179 bit 9 (charge) or bit 10 (discharge) as surfaced in
        ``data["parameters"][serial]``. Returns ``CONTROL_MODE_VOLTAGE`` or
        ``CONTROL_MODE_SOC``; defaults to SOC when the parameter is not (yet)
        available. This reflects what the inverter is actually honoring, used
        for the "is this control effective?" indicator and config pre-fill.
        """
        params = (self.data or {}).get("parameters", {}).get(serial, {})
        key = (
            PARAM_FUNC_BAT_DISCHARGE_CONTROL
            if discharge
            else PARAM_FUNC_BAT_CHARGE_CONTROL
        )
        raw = params.get(key)
        if raw is None:
            return CONTROL_MODE_SOC
        return CONTROL_MODE_VOLTAGE if bool(raw) else CONTROL_MODE_SOC

    async def async_write_battery_control_mode(
        self, serial: str, charge_mode: str, discharge_mode: str
    ) -> None:
        """Write the battery charge/discharge control regime to the inverter.

        Sets register 179 bit 9 (charge) and bit 10 (discharge): SOC clears the
        bit, Voltage sets it. Routes through the local transport when available,
        falling back to the cloud function-control API on local write failure
        (both paths set absolute bit state, so a double-write is safe).

        Raises:
            HomeAssistantError: If no write path is available or a write fails.
        """
        async with self.control_transaction_lock(serial, "battery_control_mode"):
            await self._async_write_battery_control_mode(
                serial, charge_mode, discharge_mode
            )

    async def _async_write_battery_control_mode(
        self, serial: str, charge_mode: str, discharge_mode: str
    ) -> None:
        """Execute a battery regime write with its logical lock already held."""
        target = control_target(self, serial)
        if target is None or target[0] not in CONTROL_CAPABLE_FAMILIES:
            raise HomeAssistantError(
                "Battery control mode is unavailable for this inverter"
            )

        def check_target() -> None:
            if control_target(self, serial) != target:
                raise HomeAssistantError("Battery control target changed during write")

        charge_voltage = charge_mode == CONTROL_MODE_VOLTAGE
        discharge_voltage = discharge_mode == CONTROL_MODE_VOLTAGE

        async def _local_write() -> None:
            await self.write_named_parameter(
                PARAM_FUNC_BAT_CHARGE_CONTROL, charge_voltage, serial=serial
            )
            try:
                check_target()
                await self.write_named_parameter(
                    PARAM_FUNC_BAT_DISCHARGE_CONTROL, discharge_voltage, serial=serial
                )
            except asyncio.CancelledError as err:
                # Cancellation of the in-flight request is ambiguous: it may
                # have landed before the response coroutine was interrupted.
                # Re-read while holding the logical lock, then preserve the
                # caller's cancellation.
                await self._converge_partial_battery_mode_write(
                    serial, charge_voltage, err
                )
                raise
            except HomeAssistantError:
                # Charge bit landed but the discharge bit did not — register
                # 179 holds a MIXED regime (cloud-path parity with
                # _raise_partial_battery_mode_write). Seed the cache with the
                # KNOWN-succeeded charge bit so entities converge on what
                # actually landed instead of reverting to the stale pre-write
                # value, then re-raise: in HYBRID the cloud fallback rewrites
                # BOTH bits (absolute state) and fully converges the partial;
                # LOCAL-only surfaces the error with an accurate cache.
                self.note_parameters_written(
                    serial, {PARAM_FUNC_BAT_CHARGE_CONTROL: charge_voltage}
                )
                raise

        async def _cloud_write() -> None:
            client = self.client
            if client is None:
                raise HomeAssistantError(
                    "No local transport or cloud API available to set "
                    "battery control mode."
                )
            charge_result = await client.api.control.control_function(
                serial, PARAM_FUNC_BAT_CHARGE_CONTROL, charge_voltage
            )
            if not charge_result.success:
                # Nothing written yet — no partial state to converge on.
                raise HomeAssistantError(
                    f"Failed to set battery control mode for {serial}"
                )
            try:
                check_target()
                discharge_result = await client.api.control.control_function(
                    serial, PARAM_FUNC_BAT_DISCHARGE_CONTROL, discharge_voltage
                )
            except asyncio.CancelledError as err:
                await self._converge_partial_battery_mode_write(
                    serial, charge_voltage, err
                )
                raise
            except Exception as err:
                await self._raise_partial_battery_mode_write(
                    serial, charge_voltage, err
                )
            if not discharge_result.success:
                await self._raise_partial_battery_mode_write(
                    serial, charge_voltage, None
                )

        await async_write_with_cloud_fallback(
            self,
            serial,
            "battery control mode",
            local_write=_local_write,
            cloud_write=_cloud_write,
            local_values={
                PARAM_FUNC_BAT_CHARGE_CONTROL: charge_voltage,
                PARAM_FUNC_BAT_DISCHARGE_CONTROL: discharge_voltage,
            },
        )

    async def _raise_partial_battery_mode_write(
        self, serial: str, charge_voltage: bool, err: Exception | None
    ) -> NoReturn:
        """Re-read parameters after a partial battery-mode cloud write, then raise.

        The charge bit was written but the discharge bit was not — register
        179 holds a MIXED regime (same convergence pattern as the schedule
        time entities' partial hour/minute cloud writes). A best-effort
        parameter refresh re-reads the device so entities reflect the actual
        state. When the local link is DOWN the KNOWN-succeeded charge bit is
        seeded into the cache instead of a full re-read (pylxpweb would route
        the re-read via its cloud fallback, but this write just came over the
        cloud path anyway — seeding the acknowledged bit converges instantly
        without a 3-range cloud read) — the failed discharge bit is left
        untouched (the device still holds its previous value) — so the cache
        converges on what actually landed while the error still surfaces.
        """
        await self._converge_partial_battery_mode_write(serial, charge_voltage, err)
        raise HomeAssistantError(
            f"Failed to set battery control mode for {serial}: the regime may "
            "be partially applied (charge and discharge bits are written "
            "separately) — device state was re-read"
        ) from err

    async def _converge_partial_battery_mode_write(
        self, serial: str, charge_voltage: bool, err: BaseException | None
    ) -> None:
        """Best-effort convergence after the charge bit was acknowledged.

        Returning instead of translating the error lets cancellation callers
        preserve ``CancelledError`` after the cache is made honest. The
        logical-control lock remains held until this cleanup finishes.
        """
        _LOGGER.warning(
            "Battery control mode write for %s partially applied (discharge "
            "bit failed%s); re-reading device parameters to reflect the "
            "actual state",
            serial,
            f": {err}" if err else "",
        )
        if self.is_transport_link_down(serial):
            self.note_parameters_written(
                serial, {PARAM_FUNC_BAT_CHARGE_CONTROL: charge_voltage}
            )
        else:
            try:
                await self._refresh_device_parameters(serial)
            except Exception:
                _LOGGER.debug(
                    "Best-effort parameter re-read after partial battery mode "
                    "write failed for %s",
                    serial,
                )

    def _get_device_object(self, serial: str) -> BaseInverter | Any | None:
        """Get device object (inverter or MID device) by serial number.

        Used by Update platform to get device objects for firmware updates.
        Returns BaseInverter for inverters, or MIDDevice (typed as Any) for MID devices.
        """
        if not self.station:
            return None

        for inverter in self.station.all_inverters:
            if inverter.serial_number == serial:
                return inverter

        if hasattr(self.station, "parallel_groups"):
            for group in self.station.parallel_groups:
                if hasattr(group, "mid_device") and group.mid_device:
                    if group.mid_device.serial_number == serial:
                        return group.mid_device

        # Check standalone MID devices (GridBOSS without inverters)
        if hasattr(self.station, "standalone_mid_devices"):
            for mid_device in self.station.standalone_mid_devices:
                if mid_device.serial_number == serial:
                    return mid_device

        return None

    def _run_v4_post_refresh(self, data: Mapping[str, Any]) -> None:
        """Record opt-in OTel signals and trigger background daily catalog refresh."""
        # 1. Pure-local daily ETag catalog refresh (non-blocking, internally 24h throttled)
        if self.is_local_only() and self.catalog_service.allow_remote_refresh:
            last_attempt = getattr(self.catalog_service, "_last_refresh_attempt", None)
            if last_attempt is None and hasattr(self.hass, "async_create_task"):
                task = self.hass.async_create_task(
                    self.catalog_service.async_maybe_refresh(),
                    name="eg4_v4_catalog_refresh",
                )
                self._background_tasks.add(task)
                task.add_done_callback(self._remove_task_from_set)

        # 2. Opt-in OpenTelemetry recording (zero-cost no-op when tier == 'off')
        if not self.telemetry.enabled:
            return

        from .grid_inference import infer_grid_from_hass

        devices = data.get("devices") or {}
        parameters = data.get("parameters") or {}
        inverter_count = 0
        battery_count = 0
        has_gridboss = False
        primary_model: str | None = None
        primary_type_code: int | None = None
        primary_fw_family: str | None = None
        primary_fw_version: str | None = None

        for serial, device_data in devices.items():
            if not isinstance(device_data, Mapping):
                continue
            dev_type = device_data.get("type")
            if dev_type == "gridboss":
                has_gridboss = True
            elif dev_type == "inverter":
                inverter_count += 1
                bats = device_data.get("batteries")
                if isinstance(bats, Mapping):
                    battery_count += len(bats)
            if dev_type not in ("inverter", "gridboss"):
                continue

            profile = self.get_device_profile(str(serial))
            if dev_type == "inverter" and primary_model is None:
                primary_model = profile.model_name or (
                    str(device_data["model"]) if device_data.get("model") else None
                )
                primary_type_code = profile.type_code
                primary_fw_family = profile.firmware_line
                primary_fw_version = profile.firmware_version
            params = parameters.get(serial)
            hold_words: tuple[int, int] | None = None
            if isinstance(params, Mapping):
                raw_model = params.get("HOLD_MODEL")
                if isinstance(raw_model, int) and 0 <= raw_model <= 0xFFFFFFFF:
                    hold_words = (raw_model & 0xFFFF, raw_model >> 16)

            self.telemetry.record_device_fingerprint(
                serial=str(serial),
                profile=profile,
                hold_model_words=hold_words,
                connection_type=self.connection_type,
            )

            features = device_data.get("features") or {}
            if profile.user_override is not None:
                self.telemetry.record_override_applied(
                    serial=str(serial),
                    profile=profile,
                    detected_family=(
                        str(features["inverter_family"])
                        if isinstance(features.get("inverter_family"), str)
                        else None
                    ),
                    detected_grid_type=(
                        str(features["grid_type"])
                        if isinstance(features.get("grid_type"), str)
                        else None
                    ),
                )

            if dev_type == "inverter":
                inv_obj = self.get_inverter_object(str(serial))
                runtime_src = getattr(inv_obj, "_transport_runtime", None)
                grid_res = infer_grid_from_hass(
                    self.hass,
                    device=runtime_src,
                    device_default=profile.grid_type,
                    user_override=(
                        profile.user_override.grid_type
                        if profile.user_override is not None
                        else None
                    ),
                )
                self.telemetry.record_grid_inference(
                    serial=str(serial),
                    profile=profile,
                    grid_type=grid_res.grid_type.value,
                    nominal_voltage_v=grid_res.nominal_voltage_v,
                    nominal_frequency_hz=grid_res.nominal_frequency_hz,
                    mixed_voltage_region=grid_res.mixed_voltage_region,
                    corroborated=grid_res.corroborated,
                    source=grid_res.source,
                )

            fw_info = device_data.get("firmware_update_info")
            if isinstance(fw_info, Mapping) and fw_info.get("latest_version"):
                self.telemetry.record_firmware_offer(
                    serial=str(serial),
                    profile=profile,
                    installed_version=(
                        str(device_data["firmware_version"])
                        if device_data.get("firmware_version")
                        else None
                    ),
                    offered_version=str(fw_info["latest_version"]),
                    download_url=(
                        str(fw_info["download_url"])
                        if fw_info.get("download_url")
                        else None
                    ),
                    release_notes_url=(
                        str(fw_info["release_url"])
                        if fw_info.get("release_url")
                        else None
                    ),
                )

        # Record hourly install heartbeat & counts (feeds otel.joyful.house Grafana)
        transport_label = (
            str(self._local_transport_configs[0].get("transport_type", "local"))
            if getattr(self, "_local_transport_configs", None)
            else (
                "http"
                if self.connection_type == CONNECTION_TYPE_HTTP
                else self.connection_type
            )
        )
        conn_mode = (
            "cloud"
            if self.connection_type == CONNECTION_TYPE_HTTP
            else (
                "hybrid" if self.connection_type == CONNECTION_TYPE_HYBRID else "local"
            )
        )
        self.telemetry.record_install_heartbeat(
            connection_mode=conn_mode,
            transport=transport_label,
            inverter_count=inverter_count,
            battery_count=battery_count,
            has_gridboss=has_gridboss,
            inverter_model=primary_model,
            device_type_code=primary_type_code,
            firmware_family=primary_fw_family,
            firmware_version=primary_fw_version,
        )
        self.telemetry.record_setup_event(
            connection_mode=conn_mode,
            transport=transport_label,
            inverter_count=inverter_count,
            battery_count=battery_count,
            has_gridboss=has_gridboss,
        )

        if (
            self.telemetry.has_pending_metrics
            or self.telemetry.queued_log_count > 0
            or self.telemetry.queued_span_count > 0
        ):
            now = time.monotonic()
            last_flush = getattr(self, "_last_v4_telemetry_flush", 0.0)
            if now - last_flush >= 300.0:
                self._last_v4_telemetry_flush = now
                if hasattr(self.hass, "async_create_background_task"):
                    flush_task = self.hass.async_create_background_task(
                        self.telemetry.async_flush(),
                        name="eg4_v4_telemetry_flush",
                    )
                    self._background_tasks.add(flush_task)
                    flush_task.add_done_callback(self._remove_task_from_set)
                elif hasattr(self.hass, "async_create_task"):
                    flush_task = self.hass.async_create_task(
                        self.telemetry.async_flush(),
                        name="eg4_v4_telemetry_flush",
                    )
                    self._background_tasks.add(flush_task)
                    flush_task.add_done_callback(self._remove_task_from_set)

    def get_device_profile(self, serial: str) -> DeviceProfile:
        """Resolve the v4 executable ``DeviceProfile`` for ``serial``.

        Combines the device's detected type code / family / firmware with any
        explicit user ``DeviceOverride`` stored in ``entry.options`` and syncs
        the override onto the live ``pylxpweb`` device object when present.
        Memoized per-serial on the resolved inputs and catalog version.
        """
        device_data = (self.data or {}).get("devices", {}).get(serial, {})
        device_type = str(device_data.get("type", "inverter"))
        features = device_data.get("features") or {}
        family_name = features.get("inverter_family")
        family_str = str(family_name) if isinstance(family_name, str) else None
        type_code = features.get("device_type_code")
        if not isinstance(type_code, int) or isinstance(type_code, bool):
            type_code = DEVICE_TYPE_CODE_GRIDBOSS if device_type == "gridboss" else None

        params = (self.data or {}).get("parameters", {}).get(serial, {})
        hold_words: tuple[int, int] | None = None
        if isinstance(params, Mapping):
            raw_model = params.get("HOLD_MODEL")
            if isinstance(raw_model, int) and 0 <= raw_model <= 0xFFFFFFFF:
                hold_words = (raw_model & 0xFFFF, raw_model >> 16)

        firmware_version = (
            str(device_data["firmware_version"])
            if device_data.get("firmware_version")
            else None
        )
        model_name = str(device_data["model"]) if device_data.get("model") else None
        catalog = self.catalog_service.catalog

        raw_overrides = self.entry.options.get(CONF_DEVICE_OVERRIDES)
        override_entry = (
            raw_overrides.get(serial) if isinstance(raw_overrides, Mapping) else None
        )
        override_key = (
            tuple(sorted(override_entry.items()))
            if isinstance(override_entry, Mapping)
            else None
        )
        cache_key = (
            device_type,
            family_str,
            type_code,
            firmware_version,
            hold_words,
            model_name,
            override_key,
            catalog.catalog_version,
        )
        cache: dict[str, tuple[tuple[Any, ...], DeviceProfile]] | None = getattr(
            self, "_v4_profile_cache", None
        )
        if cache is not None:
            cached = cache.get(serial)
            if cached is not None and cached[0] == cache_key:
                return cached[1]

        override = get_device_override(self.entry, serial, catalog=catalog)
        device_obj = self._get_device_object(serial)
        if device_obj is not None and hasattr(device_obj, "apply_device_override"):
            device_obj.apply_device_override(override)

        profile = resolve_entry_device_profile(
            self.entry,
            serial,
            device_type=device_type,
            family_name=family_str,
            type_code=type_code,
            firmware_version=firmware_version,
            hold_model_words=hold_words,
            model_name=model_name,
            catalog=catalog,
        )
        if cache is not None:
            cache[serial] = (cache_key, profile)
        return profile

    async def async_execute_profile_write(
        self,
        *,
        serial: str,
        field_key: str,
        value: Any,
        local_write: Callable[[int, int], Awaitable[bool]] | None = None,
        cloud_write: Callable[[], Awaitable[bool]] | None = None,
        read_current_raw: Callable[[int], Awaitable[int | None]] | None = None,
        seed_cache: Callable[[int], None] | None = None,
        allow_opt_in: bool = False,
        force: bool = False,
    ) -> WriteResult:
        """Execute a profile-authorized, strictly local-first write with cloud fallback."""
        profile = self.get_device_profile(serial)
        return await self.write_engine.execute(
            serial=serial,
            profile=profile,
            field_key=field_key,
            value=value,
            local_write=local_write,
            cloud_write=cloud_write,
            read_current_raw=read_current_raw,
            seed_cache=seed_cache,
            allow_opt_in=allow_opt_in,
            force=force,
        )
