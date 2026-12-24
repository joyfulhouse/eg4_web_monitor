"""Sensor platform for EG4 Web Monitor integration."""

import logging
import re
from collections.abc import Callable, Collection, Mapping
from typing import TYPE_CHECKING, Any, cast

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorExtraStoredData,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfElectricPotential, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later

if TYPE_CHECKING:
    from homeassistant.components.sensor import SensorEntity
else:
    from homeassistant.components.sensor import SensorEntity  # type: ignore[assignment]

from . import EG4ConfigEntry
from .base_entity import (
    _RESET_DETECTION_THRESHOLD,
    EG4BaseBatterySensor,
    EG4BaseSensor,
    EG4BatteryBankEntity,
    EG4DeviceEntity,
    EG4RegistrySyncedEntity,
    EG4StationEntity,
    device_present_and_healthy,
)
from .clock_discipline import ClockObserver
from .const import (
    DISCHARGE_RECOVERY_SENSORS,
    DOMAIN,
    HYBRID_EXCLUDED_SENSORS,
    LOAD_ENERGY_SENSORS,
    INVERTER_FAMILY_EG4_HYBRID,
    INVERTER_FAMILY_EG4_OFFGRID,
    INVERTER_FAMILY_UNKNOWN,
    NON_THREE_PHASE_SENSORS,
    OFFGRID_EXCLUDED_SENSORS,
    OFFGRID_ONLY_SENSORS,
    SENSOR_TYPES,
    SPLIT_PHASE_ONLY_SENSORS,
    STATION_SENSOR_TYPES,
    THREE_PHASE_ONLY_SENSORS,
    VOLT_WATT_SENSORS,
)
from .coordinator import (
    DISCOVERY_LISTENER_CONTEXT,
    EG4DataUpdateCoordinator,
    listener_changed_device_items,
)
from .consumption_continuity import (
    CONTINUITY_SENSOR_KEY,
    ContinuityStoredData,
    async_recorded_state,
    decide_offset,
    restored_continuity,
)
from .coordinator_mappings import (
    GRIDBOSS_SMART_PORT_DYNAMIC_KEYS,
    GRIDBOSS_SMART_PORT_KEY_TO_PORT,
    _supports_three_phase_context,
)
from .smart_port_devices import (
    ACTIVE_PORT_MODES,
    CURRENT_KEY_SUFFIXES,
    PORT_SENSOR_SPECS,
    PORT_SENSOR_SPECS_BY_ID,
    PortSensorEnablement,
    PortSensorSpec,
    async_migrate_to_port_sensors,
    deferred_port_sensors,
    gridboss_device_registered,
    gridboss_sensors,
    port_sensor_keys,
    port_status_signature,
    port_sensor_unique_id,
    reports_port_currents,
    resolve_port_mode,
    serials_resolving_unvalidated,
    set_deferred_port_sensors,
    spec_serves,
)
from .gridboss_topology import entry_has_known_gridboss
from .reported_settings import (
    REPORTED_SETTING_SPECS,
    ReportedSetting,
    ReportedSettingSpec,
    decode_reported_setting,
)
from .generator_charge import create_generator_charge_entities
from .utils import is_supported_control_model

_LOGGER = logging.getLogger(__name__)

# Matches per-string PV sensor keys: pv1_voltage, pv2_power, pv3_current,
# pv1_yield, pv1_yield_lifetime, ...
# Sensor creation for these is driven by the inverter model's pv_string_count
# (0..n): a key pvN_* is created only when N <= pv_string_count.
_PV_STRING_SENSOR = re.compile(
    r"^pv(\d+)_(?:voltage|power|current|yield)(?:_lifetime)?$"
)

# Default PV string count when the inverter model did not report one
# (conservative residential norm — keeps the canonical pv1-3 set).
_DEFAULT_PV_STRING_COUNT = 3

# I25 changes meaning with phase topology: phase-neutral for known
# non-three-phase systems, R-phase for known three-phase systems. Unlike the
# older broad phase sets, ambiguity must fail closed rather than create both
# contradictory entities.
_I25_PHASE_CONTEXT_KEYS = frozenset({"eps_apparent_power", "eps_apparent_power_r"})


def _should_create_sensor(
    sensor_key: str,
    features: dict[str, Any] | None,
    device_type: str = "inverter",
) -> bool:
    """Determine if a sensor should be created based on device features.

    This function implements feature-based sensor filtering to avoid creating
    sensors for capabilities that the inverter doesn't support.

    Args:
        sensor_key: The sensor key to check
        features: Device features dictionary from feature detection, or None
        device_type: Device type ("inverter", "gridboss", "parallel_group").
            Family gating applies to inverters; other device types share some
            key names without carrying inverter features.

    Returns:
        True if the sensor should be created, False if it should be skipped
    """
    if (
        sensor_key in _I25_PHASE_CONTEXT_KEYS
        and _supports_three_phase_context(features) is None
    ):
        return False

    # EG4_OFFGRID-only sensors are FAIL-CLOSED for inverters: registers
    # confirmed working on 12000XP/6000XP only (issue #197).  Without a
    # positively detected/derived EG4_OFFGRID family these must not exist —
    # the previous no-features create-all fallback leaked them onto
    # EG4_HYBRID/LXP installs whose feature detection failed (review).
    # GridBOSS / parallel-group load_power passes via device_type instead.
    if device_type == "inverter" and sensor_key in OFFGRID_ONLY_SENSORS:
        if not features:
            return False
        return features.get("inverter_family") == INVERTER_FAMILY_EG4_OFFGRID

    # Inverse family gates (#544/#548): sensors whose backing registers are NOT
    # measurements on one positively identified family.  These are the opposite
    # membership test to the gate above, but use the SAME fail-closed posture:
    # an UNRESOLVED family creates nothing.
    #
    # Unresolved must include the literal "UNKNOWN" string, not just a missing
    # features dict — pylxpweb emits UNKNOWN (a truthy value) whenever the
    # parameter fetch fails, so treating it as "not off-grid" would recreate the
    # bogus 1 Hz-counter sensor on the very hardware this gate exists to protect.
    #
    # Failing closed costs nothing permanent: a key filtered out here stays
    # eligible for late registration, and _async_discover_device_sensors
    # re-evaluates this function with fresh features on every changed cycle.
    # Non-inverter namespaces pass through via device_type.
    excluded_family: str | None = None
    if device_type == "inverter":
        if sensor_key in OFFGRID_EXCLUDED_SENSORS:
            excluded_family = INVERTER_FAMILY_EG4_OFFGRID
        elif sensor_key in HYBRID_EXCLUDED_SENSORS:
            excluded_family = INVERTER_FAMILY_EG4_HYBRID

    if excluded_family is not None:
        family = (features or {}).get("inverter_family")
        if not family or family == INVERTER_FAMILY_UNKNOWN:
            _LOGGER.debug(
                "Deferring %s: inverter family unresolved (%s); it will be "
                "created on a later cycle if the family resolves to a "
                "non-excluded one (#544/#548)",
                sensor_key,
                family or "absent",
            )
            return False
        if family == excluded_family:
            return False
        if sensor_key in HYBRID_EXCLUDED_SENSORS and (features or {}).get(
            "no_eps_apparent_power_per_leg"
        ):
            return False

    # If no features detected, create all sensors (conservative fallback)
    if not features:
        return True

    if sensor_key in LOAD_ENERGY_SENSORS and features.get("no_local_load_energy"):
        return False

    # Per-string PV sensors are created based on the model's pv_string_count
    # (0..n).  A 3-string model (18kPV, FlexBOSS21) creates pv1-3 only; a
    # 0-string model (battery-only / AC-coupled-only) creates none; a 5-string
    # model would create pv1-5.  The count comes from the inverter model in
    # pylxpweb (DEVICE_TYPE_CODE_PV_STRING_COUNT) via feature detection.
    pv_match = _PV_STRING_SENSOR.match(sensor_key)
    if pv_match:
        string_index = int(pv_match.group(1))
        pv_string_count = features.get("pv_string_count", _DEFAULT_PV_STRING_COUNT)
        return string_index <= int(pv_string_count)

    # Check split-phase sensors (EG4_OFFGRID + EG4_HYBRID split-phase systems)
    if sensor_key in SPLIT_PHASE_ONLY_SENSORS:
        return bool(features.get("supports_split_phase", True))

    # Check three-phase sensors (only for EG4_HYBRID, LXP)
    if sensor_key in THREE_PHASE_ONLY_SENSORS:
        return bool(features.get("supports_three_phase", True))

    # Check common voltage sensors (only for single/split-phase, not three-phase)
    if sensor_key in NON_THREE_PHASE_SENSORS:
        return not bool(features.get("supports_three_phase", False))

    # Check discharge recovery sensors (only for EG4_OFFGRID series)
    if sensor_key in DISCHARGE_RECOVERY_SENSORS:
        return bool(features.get("supports_discharge_recovery_hysteresis", True))

    # Check Volt-Watt sensors (only for EG4_HYBRID, LXP)
    if sensor_key in VOLT_WATT_SENSORS:
        return bool(features.get("supports_volt_watt_curve", True))

    # Default: create the sensor
    return True


def _device_sensor_class(sensor_key: str) -> "type[EG4InverterSensor]":
    """Pick the entity class for a device sensor key.

    ``last_event`` needs its own class to expose the normalized event detail
    as attributes (#327); every other key uses the generic sensor.
    """
    return EG4LastEventSensor if sensor_key == "last_event" else EG4InverterSensor


# Silver tier requirement: Specify parallel update count
# Limit concurrent sensor updates to prevent overwhelming the coordinator
MAX_PARALLEL_UPDATES = 5


def _seed_registered_hybrid_sensor_keys(
    hass: HomeAssistant, entry: EG4ConfigEntry, coordinator: EG4DataUpdateCoordinator
) -> None:
    """Publish unknown for previously registered local measurements during startup."""
    if not coordinator.has_http_api() or not coordinator.data:
        return
    registered = {
        entity.unique_id
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if entity.domain == "sensor" and entity.platform == DOMAIN
    }
    for serial, device in coordinator.data.get("devices", {}).items():
        if device.get(
            "type"
        ) != "inverter" or not coordinator.has_configured_local_transport(serial):
            continue
        sensors = device.setdefault("sensors", {})
        for key in SENSOR_TYPES:
            bank = key.startswith("battery_bank_")
            unique_id = f"{serial}_battery_bank_{key}" if bank else f"{serial}_{key}"
            if unique_id in registered and (
                bank or _should_create_sensor(key, device.get("features"))
            ):
                sensors.setdefault(key, None)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EG4ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up EG4 Web Monitor sensor entities.

    Entity registration is split into three phases to ensure proper device hierarchy:
    1. Phase 1: Station + parallel group entities (root devices, no via_device)
    2. Phase 2: Inverter, gridboss, and battery bank entities (via_device → parallel group)
    3. Phase 3: Individual battery entities (via_device → battery bank) and
       GridBOSS smart port sensors (via_device → GridBOSS)

    This ordering is load-bearing: a parent device must be registered before a
    child is added, or the child is created without its parent link (on HA
    2026.8+ the via_device_id lookup cannot resolve an unregistered parent).
    See: https://github.com/joyfulhouse/eg4_web_monitor/issues/81
    See: https://github.com/joyfulhouse/eg4_web_monitor/issues/154
    """
    if entry.data.get("connection_type") == "battery_bus":
        from .battery_bus import async_setup_battery_sensors

        async_setup_battery_sensors(entry, async_add_entities)
        return

    coordinator: EG4DataUpdateCoordinator = entry.runtime_data

    # Phase 1 entities: root devices (station, parallel groups) - no via_device
    phase1_entities: list[SensorEntity] = []
    # Phase 2 entities: inverters, gridboss, battery banks (via_device → parallel group)
    phase2_entities: list[SensorEntity] = list(
        create_generator_charge_entities(coordinator)
    )
    # Phase 3 entities: individual batteries (via_device → battery bank) and
    # smart port sensors (via_device → GridBOSS)
    phase3_entities: list[SensorEntity] = []
    # Port sensors added so far, as (serial, port, id_suffix); the rest are
    # added by _async_register_port_sensors below.
    registered_port_sensors: set[tuple[str, int, str]] = set()

    if not coordinator.data:
        _LOGGER.warning("No coordinator data available for sensor setup")
        return

    # Create station sensors if station data is available
    if "station" in coordinator.data:
        phase1_entities.extend(_create_station_sensors(coordinator))
        station_count = len(
            [e for e in phase1_entities if isinstance(e, EG4StationSensor)]
        )
        _LOGGER.info("Created %d station sensors", station_count)

    # Skip device sensors if no devices data
    if "devices" not in coordinator.data:
        _LOGGER.warning(
            "No device data available for sensor setup, only creating station sensors"
        )
        if phase1_entities:
            async_add_entities(phase1_entities)
        return

    # Adopt legacy per-mode entries against THIS data before creating port
    # sensors from it: the first real LOCAL read can land between the entry
    # setup's own migration and here, turning a placeholder device into a
    # GridBOSS that migration never looked at.
    set_deferred_port_sensors(
        coordinator,
        async_migrate_to_port_sensors(hass, entry, coordinator.data),
    )

    _seed_registered_hybrid_sensor_keys(hass, entry, coordinator)

    # Create sensor entities for each device
    for serial, device_data in coordinator.data["devices"].items():
        device_type = device_data.get("type", "unknown")
        battery_count = len(device_data.get("batteries", {}))

        _LOGGER.debug(
            "Sensor setup for device %s: type=%s, batteries=%d",
            serial,
            device_type,
            battery_count,
        )

        if device_type == "inverter":
            inverter_entities, battery_entities = _create_inverter_sensors(
                coordinator, serial, device_data
            )
            _LOGGER.debug(
                "Created %d inverter/battery-bank entities and %d individual battery "
                "entities for inverter %s",
                len(inverter_entities),
                len(battery_entities),
                serial,
            )
            phase2_entities.extend(inverter_entities)
            phase2_entities.extend(
                _create_reported_setting_sensors(coordinator, serial)
            )
            phase2_entities.extend(_create_clock_offset_sensors(coordinator, serial))
            phase3_entities.extend(battery_entities)
        elif device_type == "parallel_group":
            phase1_entities.extend(
                _create_simple_device_sensors(
                    coordinator, serial, device_data, device_type
                )
            )
        elif device_type == "gridboss":
            phase2_entities.extend(
                _create_simple_device_sensors(
                    coordinator,
                    serial,
                    device_data,
                    device_type,
                    # The per-mode port keys are served by each port device's
                    # mode-neutral sensors (created below).
                    exclude=GRIDBOSS_SMART_PORT_KEY_TO_PORT.keys(),
                )
            )
            # Phase 3: port devices hang off the GridBOSS device.
            port_entities = _create_smart_port_sensors(coordinator, serial, device_data)
            registered_port_sensors.update(e.port_key for e in port_entities)
            phase3_entities.extend(port_entities)
        else:
            _LOGGER.warning(
                "Unknown device type '%s' for device %s", device_type, serial
            )

    # Phase 1: Register root devices (station + parallel groups)
    if phase1_entities:
        async_add_entities(phase1_entities)
        _LOGGER.info(
            "Phase 1: Added %d root entities (station, parallel groups)",
            len(phase1_entities),
        )

    # Phase 2: Register child devices (inverters, gridboss, battery banks)
    # These reference parallel groups via via_device
    if phase2_entities:
        async_add_entities(phase2_entities)
        _LOGGER.info(
            "Phase 2: Added %d device entities (inverters, gridboss, battery banks)",
            len(phase2_entities),
        )

    # Phase 3: Register entities of devices nested under a Phase 2 device
    # (individual batteries, smart ports) via via_device
    if phase3_entities:
        async_add_entities(phase3_entities)
        port_count = sum(isinstance(e, EG4SmartPortSensor) for e in phase3_entities)
        _LOGGER.info(
            "Phase 3: Added %d individual battery and %d smart port sensor entities",
            len(phase3_entities) - port_count,
            port_count,
        )

    if not phase1_entities and not phase2_entities and not phase3_entities:
        _LOGGER.warning("No sensor entities created")

    # Track known battery sensor keys for late registration.
    # Individual batteries are discovered only when real Modbus reads complete
    # (after the static-data first refresh). Additionally, some sensor keys
    # (e.g. discharge_rate) may only appear once transport data is available,
    # so we track at the sensor-key level to catch new keys on known batteries.
    known_battery_sensor_keys: dict[str, set[str]] = {}
    for serial, device_data in coordinator.data.get("devices", {}).items():
        for battery_key, battery_sensors in device_data.get("batteries", {}).items():
            known_battery_sensor_keys[battery_key] = {
                k for k in battery_sensors if k in SENSOR_TYPES
            }

    @callback
    def _async_discover_new_batteries() -> None:
        """Register battery entities that appear after initial setup."""
        if not coordinator.data or "devices" not in coordinator.data:
            return
        new_entities: list[SensorEntity] = []
        for serial, device_data in listener_changed_device_items(coordinator):
            if device_data.get("type") != "inverter":
                continue
            for battery_key, battery_sensors in device_data.get(
                "batteries", {}
            ).items():
                known_keys = known_battery_sensor_keys.get(battery_key, set())
                for sensor_key in battery_sensors:
                    if sensor_key in SENSOR_TYPES and sensor_key not in known_keys:
                        known_keys.add(sensor_key)
                        new_entities.append(
                            EG4BatterySensor(
                                coordinator, serial, battery_key, sensor_key
                            )
                        )
                known_battery_sensor_keys[battery_key] = known_keys
        if new_entities:
            _LOGGER.info(
                "Late battery registration: adding %d entities for new batteries/sensors",
                len(new_entities),
            )
            async_add_entities(new_entities)

    # Track known smart port sensor keys for late registration.
    # Smart port power keys are excluded from static entity creation because
    # port statuses are unknown until the first real Modbus/API read. Once
    # _filter_unused_smart_port_sensors() populates keys for active ports,
    # this listener registers the corresponding entities.
    known_smart_port_keys: dict[str, set[str]] = {}
    for serial, device_data in coordinator.data.get("devices", {}).items():
        if device_data.get("type") == "gridboss":
            known_smart_port_keys[serial] = {
                k
                for k in device_data.get("sensors", {})
                if k in GRIDBOSS_SMART_PORT_DYNAMIC_KEYS
            }

    @callback
    def _async_discover_smart_port_sensors() -> None:
        """Register smart port entities that appear after initial setup."""
        if not coordinator.data or "devices" not in coordinator.data:
            return
        new_entities: list[SensorEntity] = []
        for serial, device_data in listener_changed_device_items(coordinator):
            if device_data.get("type") != "gridboss":
                continue
            known = known_smart_port_keys.setdefault(serial, set())
            for sensor_key in device_data.get("sensors", {}):
                if sensor_key not in GRIDBOSS_SMART_PORT_DYNAMIC_KEYS:
                    continue
                if sensor_key in known:
                    continue
                if sensor_key in GRIDBOSS_SMART_PORT_KEY_TO_PORT:
                    continue  # served by the static port-device sensors
                known.add(sensor_key)
                if sensor_key in SENSOR_TYPES:
                    new_entities.append(
                        EG4InverterSensor(
                            coordinator=coordinator,
                            serial=serial,
                            sensor_key=sensor_key,
                            device_type="gridboss",
                        )
                    )
        if new_entities:
            _LOGGER.info(
                "Late smart port registration: adding %d entities", len(new_entities)
            )
            async_add_entities(new_entities)

    entry.async_on_unload(
        coordinator.async_add_listener(
            _async_discover_smart_port_sensors, DISCOVERY_LISTENER_CONTEXT
        )
    )

    # Track known device sensor keys for late registration.
    # In HYBRID mode, transport-only sensors (per-leg power, overlay sensors)
    # only appear after local transports are attached — typically on the second
    # coordinator update cycle; parallel-group aggregates derived from member
    # bank data (parallel_battery_*) appear late the same way when the first
    # cycle had no bank data.  Entities created during async_setup_entry()
    # only cover keys present in the first update.  This listener registers
    # new device sensor entities that appear in subsequent updates.
    known_quick_charge_serials = {
        entity._serial
        for entity in phase2_entities
        if isinstance(entity, EG4QuickChargeRemainingSensor)
    }
    known_reported_setting_serials = {
        entity._serial
        for entity in phase2_entities
        if isinstance(entity, EG4ReportedSettingSensor)
    }
    known_device_sensor_keys: dict[str, set[str]] = {}
    for serial, device_data in coordinator.data.get("devices", {}).items():
        dtype = device_data.get("type", "unknown")
        if dtype == "inverter":
            # Seed with only the keys for which an entity was actually created
            # (i.e. that passed the feature filter), NOT every key present.  A
            # key filtered out at setup — e.g. a split-phase per-leg sensor seen
            # before feature detection resolved supports_split_phase — must stay
            # eligible for late registration once features settle.  Pre-seeding
            # every key as "known" is exactly what stranded the FlexBOSS21's real
            # eps_voltage_l1/l2 sensors until a manual reload (issue #243).
            features = device_data.get("features")
            known_device_sensor_keys[serial] = {
                k
                for k in device_data.get("sensors", {})
                if k in SENSOR_TYPES
                and not k.startswith("battery_bank_")
                and k != "quick_charge_remaining"
                and _should_create_sensor(k, features)
            }
        elif dtype in ("gridboss", "parallel_group"):
            known_device_sensor_keys[serial] = {
                k for k in device_data.get("sensors", {}) if k in SENSOR_TYPES
            }

    @callback
    def _async_discover_device_sensors() -> None:
        """Register device sensors that appear after initial setup."""
        if not coordinator.data or "devices" not in coordinator.data:
            return
        new_entities: list[SensorEntity] = []
        for serial, device_data in listener_changed_device_items(coordinator):
            dtype = device_data.get("type", "unknown")
            if dtype not in ("inverter", "gridboss", "parallel_group"):
                continue
            features = device_data.get("features")
            known = known_device_sensor_keys.setdefault(serial, set())
            if dtype == "inverter" and serial not in known_quick_charge_serials:
                countdown = _create_quick_charge_remaining_sensor(
                    coordinator, serial, device_data
                )
                if countdown is not None:
                    known_quick_charge_serials.add(serial)
                    new_entities.append(countdown)
            if dtype == "inverter" and serial not in known_reported_setting_serials:
                known_reported_setting_serials.add(serial)
                new_entities.extend(
                    _create_reported_setting_sensors(coordinator, serial)
                )
                new_entities.extend(_create_clock_offset_sensors(coordinator, serial))
            for sensor_key in device_data.get("sensors", {}):
                if sensor_key not in SENSOR_TYPES or sensor_key in known:
                    continue
                # The countdown has its own status source and eligibility gate.
                if dtype == "inverter" and sensor_key == "quick_charge_remaining":
                    continue
                # Skip battery_bank sensors (handled by their own entity class)
                if sensor_key.startswith("battery_bank_"):
                    continue
                # GridBOSS smart-port dynamic keys are owned by the dedicated
                # smart-port listener above; adding them here too would call
                # async_add_entities twice for the same unique ID on the first
                # real poll after a static LOCAL setup ("does not generate
                # unique IDs" boot errors — #217 codex review).  Inverter and
                # parallel-group sensors sharing these key names (EG4_OFFGRID
                # smart_load_power #222, GridBOSS CT overlay) keep using this
                # listener.
                if (
                    dtype == "gridboss"
                    and sensor_key in GRIDBOSS_SMART_PORT_DYNAMIC_KEYS
                ):
                    continue
                if not _should_create_sensor(sensor_key, features, dtype):
                    continue
                known.add(sensor_key)
                new_entities.append(
                    _device_sensor_class(sensor_key)(
                        coordinator=coordinator,
                        serial=serial,
                        sensor_key=sensor_key,
                        device_type=dtype,
                    )
                )
        if new_entities:
            _LOGGER.info(
                "Late device sensor registration: adding %d entities "
                "(transport-only sensors now available)",
                len(new_entities),
            )
            async_add_entities(new_entities)

    entry.async_on_unload(
        coordinator.async_add_listener(
            _async_discover_device_sensors, DISCOVERY_LISTENER_CONTEXT
        )
    )

    # Track known battery bank sensor keys for late registration.
    # In HYBRID mode the first refresh is cloud-only (no forced local read by
    # design), so LOCAL-register bank keys (BMS limits, cycle count, inverter
    # voltage sample) only appear once a later cycle has read the transport
    # battery data.  Whether those keys are present during async_setup_entry()
    # is therefore a race against the second coordinator cycle — and the
    # device-sensor listener above deliberately skips battery_bank_ keys
    # (they need their own entity class).  Without this listener, a lost race
    # strands the bank register sensors as unavailable until reload (eg4-68y).
    # CAN-dependent bank diagnostics (soc_delta etc.) appear late the same way.
    known_bank_sensor_keys: dict[str, set[str]] = {}
    for serial, device_data in coordinator.data.get("devices", {}).items():
        if device_data.get("type") == "inverter":
            known_bank_sensor_keys[serial] = {
                k
                for k in device_data.get("sensors", {})
                if k.startswith("battery_bank_") and k in SENSOR_TYPES
            }

    @callback
    def _async_discover_battery_bank_sensors() -> None:
        """Register battery bank sensors that appear after initial setup."""
        if not coordinator.data or "devices" not in coordinator.data:
            return
        new_entities: list[SensorEntity] = []
        for serial, device_data in listener_changed_device_items(coordinator):
            if device_data.get("type") != "inverter":
                continue
            known = known_bank_sensor_keys.setdefault(serial, set())
            for sensor_key in device_data.get("sensors", {}):
                if not sensor_key.startswith("battery_bank_"):
                    continue
                if sensor_key not in SENSOR_TYPES or sensor_key in known:
                    continue
                known.add(sensor_key)
                new_entities.append(
                    EG4BatteryBankSensor(
                        coordinator=coordinator,
                        serial=serial,
                        sensor_key=sensor_key,
                    )
                )
        if new_entities:
            _LOGGER.info(
                "Late battery bank registration: adding %d entities",
                len(new_entities),
            )
            async_add_entities(new_entities)

    entry.async_on_unload(
        coordinator.async_add_listener(
            _async_discover_battery_bank_sensors, DISCOVERY_LISTENER_CONTEXT
        )
    )
    # A LOCAL secondary's first real bank and its children can arrive together.
    entry.async_on_unload(
        coordinator.async_add_listener(
            _async_discover_new_batteries, DISCOVERY_LISTENER_CONTEXT
        )
    )

    # Port sensors not added at setup: a contested sensor whose adoption was
    # deferred, and the whole set of a GridBOSS that was not one yet (absent,
    # or a LOCAL device only identified as a GridBOSS by its first real read).
    # A sensor is added only for a GridBOSS present in this update's data and
    # only once adoption has settled its legacy entries -- so a GridBOSS
    # missing from one update keeps its sensors pending instead of having
    # them created fresh next to the entries they should have adopted.  The
    # GridBOSS device must be registered first (the port devices link to it):
    # for a GridBOSS new in this update, that is the update after.  Adoption
    # is retried only when a GridBOSS read changed what it decides by.
    last_attempt: Any = None

    @callback
    def _async_register_port_sensors() -> None:
        nonlocal last_attempt
        data = coordinator.data
        wanted = {
            key
            for serial, sensors in gridboss_sensors(data).items()
            if gridboss_device_registered(hass, entry, serial)
            for key in port_sensor_keys(
                serial,
                reports_port_currents(
                    sensors, coordinator.has_configured_local_transport(serial)
                ),
            )
        } - registered_port_sensors
        if not wanted:
            return
        resolving = serials_resolving_unvalidated(coordinator, data)
        attempt = (wanted, port_status_signature(data), resolving)
        if attempt == last_attempt:
            return
        last_attempt = attempt
        deferred = async_migrate_to_port_sensors(hass, entry, data, resolving)
        ready = sorted(wanted - deferred)
        if not ready:
            return
        registered_port_sensors.update(ready)
        _LOGGER.info("Late smart port registration: adding %d sensors", len(ready))
        async_add_entities(
            [
                EG4SmartPortSensor(
                    coordinator, serial, port, PORT_SENSOR_SPECS_BY_ID[suffix]
                )
                for serial, port, suffix in ready
            ],
        )

    entry.async_on_unload(coordinator.async_add_listener(_async_register_port_sensors))

    # Port sensors follow their port's mode: disabled while they don't serve it.
    port_sync = PortSensorEnablement(hass, entry, coordinator)

    @callback
    def _async_sync_port_sensors() -> None:
        port_sync.async_sync(coordinator.data)

    _async_sync_port_sensors()
    entry.async_on_unload(coordinator.async_add_listener(_async_sync_port_sensors))


def _create_quick_charge_remaining_sensor(
    coordinator: EG4DataUpdateCoordinator, serial: str, device_data: dict[str, Any]
) -> "EG4QuickChargeRemainingSensor | None":
    """Create the status-backed countdown when its control model is supported."""
    if is_supported_control_model(device_data) and (
        coordinator.has_http_api() or coordinator.has_configured_local_transport(serial)
    ):
        return EG4QuickChargeRemainingSensor(
            coordinator=coordinator,
            serial=serial,
            sensor_key="quick_charge_remaining",
            device_type="inverter",
        )
    return None


def _create_reported_setting_sensors(
    coordinator: EG4DataUpdateCoordinator, serial: str
) -> "list[EG4ReportedSettingSensor]":
    """Create the read-only reported holding-register sensors for an inverter.

    Created on every inverter, disabled by default: whether the register is
    reported at all is decided per read, and an unreported register is
    unavailable rather than hidden by a capability guess.
    """
    return [
        EG4ReportedSettingSensor(coordinator, serial, spec)
        for spec in REPORTED_SETTING_SPECS
    ]


def _create_clock_offset_sensors(
    coordinator: EG4DataUpdateCoordinator, serial: str
) -> "list[EG4InverterClockOffsetSensor]":
    """Create the observe-only inverter clock offset sensor (#728).

    Created wherever a config-based local register path exists, disabled by
    default. Whether the clock is observed at all (the families in
    ``clock_discipline.CLOCK_FAMILIES``) is decided by the clock observer; an unobserved inverter's sensor
    is unavailable rather than hidden by a capability guess.
    """
    if coordinator.has_local_register_path(serial) is not True:
        return []
    return [EG4InverterClockOffsetSensor(coordinator, serial)]


def _create_inverter_sensors(
    coordinator: EG4DataUpdateCoordinator, serial: str, device_data: dict[str, Any]
) -> tuple[list[SensorEntity], list[SensorEntity]]:
    """Create sensor entities for an inverter device.

    Returns a tuple of two lists:
    - First list: Inverter and battery bank entities (phase 2)
    - Second list: Individual battery entities (phase 3)

    This separation ensures battery bank devices are registered before individual
    batteries that reference them via via_device.
    """
    # Inverter sensors and battery bank sensors (phase 2)
    inverter_entities: list[SensorEntity] = []
    # Individual battery sensors (phase 3 - reference battery bank via via_device)
    battery_entities: list[SensorEntity] = []

    # Get device features for capability-based filtering
    features = device_data.get("features")
    skipped_sensors: list[str] = []

    # Create main inverter sensors (excluding battery_bank sensors)
    for sensor_key in device_data.get("sensors", {}):
        if sensor_key == "quick_charge_remaining":
            continue
        if sensor_key in SENSOR_TYPES:
            # Skip battery_bank sensors - they'll be created separately
            if not sensor_key.startswith("battery_bank_"):
                # Check if sensor should be created based on device features
                if _should_create_sensor(sensor_key, features):
                    inverter_entities.append(
                        _device_sensor_class(sensor_key)(
                            coordinator=coordinator,
                            serial=serial,
                            sensor_key=sensor_key,
                            device_type="inverter",
                        )
                    )
                else:
                    skipped_sensors.append(sensor_key)

    if skipped_sensors:
        _LOGGER.debug(
            "Skipped %d sensors for %s based on feature detection: %s",
            len(skipped_sensors),
            serial,
            skipped_sensors,
        )

    countdown = _create_quick_charge_remaining_sensor(coordinator, serial, device_data)
    if countdown is not None:
        inverter_entities.append(countdown)

    # Create battery bank sensors (separate device, phase 2)
    # Battery bank is a parent device for individual batteries
    battery_bank_sensor_count = 0
    for sensor_key in device_data.get("sensors", {}):
        if sensor_key.startswith("battery_bank_") and sensor_key in SENSOR_TYPES:
            inverter_entities.append(
                EG4BatteryBankSensor(
                    coordinator=coordinator,
                    serial=serial,
                    sensor_key=sensor_key,
                )
            )
            battery_bank_sensor_count += 1

    if battery_bank_sensor_count > 0:
        _LOGGER.debug(
            "Created %d battery bank sensors for %s", battery_bank_sensor_count, serial
        )

    # Create individual battery sensors (phase 3 - these reference battery bank)
    batteries = device_data.get("batteries", {})
    _LOGGER.debug(
        "Creating battery sensors for %s: found %d batteries",
        serial,
        len(batteries),
    )

    for battery_key, battery_sensors in batteries.items():
        for sensor_key in battery_sensors:
            if sensor_key in SENSOR_TYPES:
                battery_entities.append(
                    EG4BatterySensor(
                        coordinator=coordinator,
                        serial=serial,
                        battery_key=battery_key,
                        sensor_key=sensor_key,
                    )
                )

    _LOGGER.debug(
        "Total entities for inverter %s: %d inverter/battery-bank + %d individual battery",
        serial,
        len(inverter_entities),
        len(battery_entities),
    )
    return inverter_entities, battery_entities


def _create_simple_device_sensors(
    coordinator: EG4DataUpdateCoordinator,
    serial: str,
    device_data: dict[str, Any],
    device_type: str,
    exclude: Collection[str] = (),
) -> list[SensorEntity]:
    """Create sensor entities for a GridBOSS or Parallel Group device."""
    return [
        _device_sensor_class(sensor_key)(
            coordinator=coordinator,
            serial=serial,
            sensor_key=sensor_key,
            device_type=device_type,
        )
        for sensor_key in device_data.get("sensors", {})
        if sensor_key in SENSOR_TYPES and sensor_key not in exclude
    ]


def _create_smart_port_sensors(
    coordinator: EG4DataUpdateCoordinator, serial: str, device_data: dict[str, Any]
) -> "list[EG4SmartPortSensor]":
    """Create the fixed sensor set for each GridBOSS smart port.

    Sensors whose adoption waits for a validated read (a contested power or
    current sensor, see async_migrate_to_port_sensors) are created later.
    """
    currents = reports_port_currents(
        device_data.get("sensors", {}),
        coordinator.has_configured_local_transport(serial),
    )
    deferred = deferred_port_sensors(coordinator)
    return [
        EG4SmartPortSensor(coordinator, serial, port, spec)
        for port in range(1, 5)
        for spec in PORT_SENSOR_SPECS
        if (currents or spec.key_suffix not in CURRENT_KEY_SUFFIXES)
        and (serial, port, spec.id_suffix) not in deferred
    ]


class EG4InverterSensor(EG4BaseSensor, SensorEntity):
    """Representation of an EG4 Web Monitor sensor.

    Inherits common functionality from EG4BaseSensor including:
    - Sensor configuration from SENSOR_TYPES
    - Display precision handling
    - Monotonic state tracking for lifetime sensors
    - Diagnostic entity category detection
    """

    _consumption_statistics_disabled = False
    # One-time lifetime offset of the 12000XP; see consumption_continuity (#659).
    _continuity_tracked = False
    _continuity_offset = 0.0
    _continuity_pending: float | None = None
    _continuity_preview = False

    async def async_added_to_hass(self) -> None:
        """Restore known topology before the first statistics metadata publish.

        Registry ownership survives reloads and failed discovery. Deliberate
        removal uses the existing guarded device deletion (or LOCAL config
        cleanup); reload then re-evaluates the remaining topology.
        """
        if self._device_type == "inverter" and self._sensor_key in {
            "consumption",
            "consumption_lifetime",
        }:
            self._consumption_statistics_disabled = (
                self._consumption_statistics_disabled
                or entry_has_known_gridboss(self.hass, self.coordinator.entry)
            )
        if self._sensor_key == CONTINUITY_SENSOR_KEY:
            # Read before super() publishes the first state, which would
            # otherwise decide without the pre-upgrade baseline.
            extra = await self.async_get_last_extra_data()
            restored = restored_continuity(
                extra.as_dict() if extra is not None else None,
                self.native_unit_of_measurement,
            )
            self._continuity_offset = restored.offset
            self._continuity_pending = restored.pending
            if not restored.recorded:
                recorded = await async_recorded_state(
                    self.hass, self.entity_id, self.native_unit_of_measurement
                )
                candidates = [v for v in (restored.pending, recorded) if v is not None]
                self._continuity_pending = max(candidates) if candidates else None
            self._continuity_tracked = True
        await super().async_added_to_hass()

    def _get_raw_value(self) -> Any:
        """Add the lifetime-consumption offset to the counters (#659)."""
        raw = super()._get_raw_value()
        if (
            not self._continuity_tracked
            or isinstance(raw, bool)
            or not isinstance(raw, (int, float))
        ):
            return raw
        offset = self._continuity_offset
        if self._continuity_pending is not None:
            offset = 0.0
            if self.state_class == SensorStateClass.TOTAL_INCREASING:
                devices = (self.coordinator.data or {}).get("devices", {})
                offset = decide_offset(
                    devices.get(self._serial, {}), raw, self._continuity_pending
                )
        elif (
            offset
            and (last := self._last_reported_value)
            and raw + offset < _RESET_DETECTION_THRESHOLD * last
        ):
            # The counters were reset, and the recorder starts over with them.
            offset = 0.0
        if not self._continuity_preview:
            if offset != self._continuity_offset:
                _LOGGER.info(
                    "%s: lifetime consumption offset is now %.1f kWh (#659)",
                    self.entity_id,
                    offset,
                )
            self._continuity_offset = offset
            self._continuity_pending = None
        return raw + offset if offset else raw

    @property
    def extra_restore_state_data(self) -> SensorExtraStoredData:
        """Store the offset, without deciding it.

        HA also calls this every 15 minutes, even for an unavailable entity.
        """
        if not self._continuity_tracked:
            return super().extra_restore_state_data
        self._continuity_preview = True
        try:
            value = self._guarded_value(update_baseline=False)
        finally:
            self._continuity_preview = False
        pending = self._continuity_pending
        return ContinuityStoredData(
            value,
            self.native_unit_of_measurement,
            {"offset": self._continuity_offset}
            if pending is None
            else {"pending_baseline": pending},
        )

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Identify runtime readings that describe only responding group members."""
        if self._device_type != "parallel_group":
            return super().extra_state_attributes
        group = (self.coordinator.data or {}).get("devices", {}).get(self._serial, {})
        attributes = {
            key: group[key]
            for key in ("member_count", "available_member_count", "has_lost_member")
            if key in group
        }
        return attributes or None

    @property
    def state_class(self) -> SensorStateClass | None:
        """Exclude GridBOSS inverter energy balances from energy statistics."""
        if self._device_type == "inverter" and self._sensor_key in {
            "consumption",
            "consumption_lifetime",
        }:
            # Independent counters can produce real decreases (#648). Latch
            # the exclusion so a missing GridBOSS during a failed poll cannot
            # briefly re-enable reset accounting. Apply to the whole entry:
            # local discovery does not always know the electrical topology.
            devices = (self.coordinator.data or {}).get("devices", {})
            if any(device.get("type") == "gridboss" for device in devices.values()):
                self._consumption_statistics_disabled = True
            if self._consumption_statistics_disabled:
                return None
        state_class = self._attr_state_class
        return SensorStateClass(state_class) if state_class is not None else None


class EG4SmartPortSensor(EG4RegistrySyncedEntity, EG4BaseSensor, SensorEntity):
    """One sensor of a GridBOSS smart port device.

    A mode-neutral sensor (power, current) reads the key of whichever mode the
    port is in (the status label is the key prefix); an energy sensor serves
    one mode and reads only that mode's counter, so no ``total_increasing``
    entity ever switches counters.  Unavailable while it doesn't serve the
    port's mode; the registry sync in smart_port_devices disables it then.
    """

    def __init__(
        self,
        coordinator: EG4DataUpdateCoordinator,
        serial: str,
        port: int,
        spec: PortSensorSpec,
    ) -> None:
        """Initialize the smart port sensor."""
        # Unit / device class / state class are identical for both modes, so
        # a mode-neutral sensor takes them from the Smart Load key.
        super().__init__(
            coordinator=coordinator,
            serial=serial,
            sensor_key=f"{spec.mode or 'smart_load'}{port}_{spec.key_suffix}",
            device_type="gridboss",
        )
        self._port = port
        self._spec = spec
        self._attr_unique_id = port_sensor_unique_id(serial, port, spec.id_suffix)
        self._attr_name = spec.name

    @property
    def port_key(self) -> tuple[str, int, str]:
        """Return (serial, port, id_suffix), the key adoption defers by."""
        return (self._serial, self._port, self._spec.id_suffix)

    def _port_sensors(self) -> dict[str, Any]:
        devices = (self.coordinator.data or {}).get("devices", {})
        sensors: dict[str, Any] = devices.get(self._serial, {}).get("sensors", {})
        return sensors

    def _get_raw_value(self) -> Any:
        """Return the value for the port's mode, or None when not served."""
        sensors = self._port_sensors()
        if not spec_serves(self._spec, sensors, self._port):
            return None
        mode = self._spec.mode or resolve_port_mode(sensors, self._port)
        return sensors.get(f"{mode}{self._port}_{self._spec.key_suffix}")

    @property
    def available(self) -> bool:
        """Available only while the sensor serves the port's mode."""
        return device_present_and_healthy(self.coordinator, self._serial) and (
            spec_serves(self._spec, self._port_sensors(), self._port)
        )

    @property
    def icon(self) -> str | None:
        """Use the icon of the mode being read (mode-neutral sensors)."""
        mode = resolve_port_mode(self._port_sensors(), self._port)
        if self._spec.mode is None and mode in ACTIVE_PORT_MODES:
            config = cast(
                "dict[str, Any]",
                SENSOR_TYPES.get(f"{mode}{self._port}_{self._spec.key_suffix}", {}),
            )
            if config.get("icon"):
                return str(config["icon"])
        return self._attr_icon

    @property
    def device_info(self) -> DeviceInfo | None:
        """Return the port's own device."""
        return self.coordinator.get_smart_port_device_info(self._serial, self._port)


class EG4LastEventSensor(EG4InverterSensor):
    """Latest portal event-log entry for a device (issue #327).

    CLOUD/HYBRID only: the coordinator publishes the ``last_event`` sensor key
    only when a cloud client exists, so pure LOCAL entries never create this
    entity. State = newest event text (or unknown when the device has no
    events); the normalized event detail (code, type, start/end time,
    ACTIVE/RESOLVED status) rides as attributes so automations can trigger on
    the state change and inspect the specifics.
    """

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the normalized event detail as attributes."""
        if not self.coordinator.data or "devices" not in self.coordinator.data:
            return None
        device_data = self.coordinator.data["devices"].get(self._serial)
        if not device_data:
            return None
        detail = device_data.get("last_event_detail")
        if not isinstance(detail, dict):
            return None
        return {
            # Monotonic portal record id — the exact new-event dedupe key:
            # two distinct events with identical text produce no state
            # change, so automations trigger on this attribute instead.
            "record_id": detail.get("record_id"),
            "event_code": detail.get("event_code"),
            "event_type": detail.get("event_type"),
            "start_time": detail.get("start_time"),
            "end_time": detail.get("end_time"),
            "status": detail.get("status"),
        }


class EG4QuickChargeRemainingSensor(EG4InverterSensor):
    """Quick Charge remaining time in seconds.

    Sourced from the device's ``quick_charge_status`` (not the sensors dict):
    the coordinator populates it from the cloud getStatusInfo (HTTP/HYBRID) or,
    locally, from input register 210 (seconds) with a holding-register 234
    (minute-resolution) fallback. Reads 0 when no timed charge is running. The
    duration device class renders the seconds value human-readably.
    """

    def _get_raw_value(self) -> Any:
        """Return remaining seconds from quick_charge_status (0 when idle)."""
        if not self.coordinator.data or "devices" not in self.coordinator.data:
            return None
        device_data = self.coordinator.data["devices"].get(self._serial)
        if not device_data:
            return None
        status = device_data.get("quick_charge_status")
        if not isinstance(status, dict):
            return 0
        remain = status.get("remainTimeBeforeQuickChargeStop")
        return remain if remain else 0


class EG4ReportedSettingSensor(EG4DeviceEntity, SensorEntity):
    """A holding register shown read-only as the device or portal reported it.

    Decoded by the representation the parameter cache holds for the register
    (see :mod:`.reported_settings`); unknown or ambiguous provenance, or no
    value, makes the entity unavailable. Diagnostic and disabled by default
    (#626 register 99, #617 PV start voltage). There is no write path: this
    is a plain sensor, not a control.
    """

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_device_class = SensorDeviceClass.VOLTAGE
    _attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
    _attr_suggested_display_precision = 1

    def __init__(
        self,
        coordinator: EG4DataUpdateCoordinator,
        serial: str,
        spec: ReportedSettingSpec,
    ) -> None:
        """Initialize the reported-setting sensor from its spec."""
        super().__init__(coordinator, serial)
        self._spec = spec
        # Same attribute name the other device sensors carry; the key is not
        # a SENSOR_TYPES key, so generic discovery never creates it again.
        self._sensor_key = spec.key
        self._attr_translation_key = spec.key
        self._attr_unique_id = f"{serial}_{spec.key}"
        self._attr_icon = spec.icon

    def _reading(self) -> ReportedSetting | None:
        params = (self.coordinator.data or {}).get("parameters", {}).get(self._serial)
        if not isinstance(params, Mapping):
            return None
        return decode_reported_setting(
            params,
            self._spec,
            freshness=self.coordinator.parameter_freshness(self._serial),
            local_raw=self.coordinator.params_are_local_raw(self._serial) is True,
        )

    @property
    def available(self) -> bool:
        """Available only while the device is healthy and the value decodes."""
        return (
            device_present_and_healthy(self.coordinator, self._serial)
            and self._reading() is not None
        )

    @property
    def native_value(self) -> float | None:
        """Return the reported value in volts, or None when undecodable."""
        reading = self._reading()
        return reading.value if reading is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose the source, register and untouched reported value."""
        reading = self._reading()
        if reading is None:
            return None
        attributes: dict[str, Any] = {
            "source": reading.source,
            "register": self._spec.register,
            "reported_value": reading.reported,
        }
        control_range = self._spec.control_range
        if control_range is not None:
            low, high = control_range
            attributes["outside_control_range"] = not low <= reading.value <= high
            attributes["control_range_min"] = low
            attributes["control_range_max"] = high
        return attributes


class EG4InverterClockOffsetSensor(EG4DeviceEntity, SensorEntity):
    """Inverter clock minus Home Assistant local time, observed only (#728).

    The value is the clock-discipline observer's latest timed read of holding
    registers 12-14 (never the parameter cache, whose words carry no
    acquisition time). Diagnostic and disabled by default. There is no write
    path: Phase 0 only observes.
    """

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_suggested_display_precision = 1
    _attr_translation_key = "inverter_clock_offset"
    _attr_icon = "mdi:clock-alert-outline"

    def __init__(self, coordinator: EG4DataUpdateCoordinator, serial: str) -> None:
        """Initialize the clock offset sensor."""
        super().__init__(coordinator, serial)
        self._sensor_key = "inverter_clock_offset"
        self._attr_unique_id = f"{serial}_inverter_clock_offset"
        self._cancel_expiry: Callable[[], None] | None = None

    def _observer(self) -> ClockObserver | None:
        observer = getattr(self.coordinator, "_clock_observer", None)
        return observer if isinstance(observer, ClockObserver) else None

    def _view(self) -> dict[str, Any] | None:
        observer = self._observer()
        return observer.member_view(self._serial) if observer is not None else None

    async def async_added_to_hass(self) -> None:
        """Follow the observer: its ticks run after the coordinator update."""
        await super().async_added_to_hass()
        observer = self._observer()
        if observer is not None:
            self.async_on_remove(observer.async_add_listener(self._handle_clock_tick))
        self.async_on_remove(self._clear_expiry)
        self._arm_expiry()

    @callback
    def _handle_clock_tick(self) -> None:
        self._arm_expiry()
        self.async_write_ha_state()

    @callback
    def _clear_expiry(self) -> None:
        if self._cancel_expiry is not None:
            self._cancel_expiry()
            self._cancel_expiry = None

    @callback
    def _arm_expiry(self) -> None:
        """Re-evaluate when the shown reading ages out, even with no update."""
        self._clear_expiry()
        observer = self._observer()
        remaining = (
            observer.seconds_until_stale(self._serial) if observer is not None else None
        )
        if remaining is None:
            return

        @callback
        def _expired(_now: Any) -> None:
            self._cancel_expiry = None
            self.async_write_ha_state()

        self._cancel_expiry = async_call_later(self.hass, remaining + 1, _expired)

    @property
    def available(self) -> bool:
        """Available while the device is healthy and a fresh reading exists."""
        view = self._view()
        return (
            device_present_and_healthy(self.coordinator, self._serial)
            and view is not None
            and view.get("offset_s") is not None
        )

    @property
    def native_value(self) -> float | None:
        """Return the offset in seconds (positive: the inverter runs ahead)."""
        view = self._view()
        return view.get("offset_s") if view is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose the bucket, round trip, read time and drift projection."""
        view = self._view()
        if view is None:
            return None
        return {key: value for key, value in view.items() if key != "offset_s"}


class EG4BatteryBankSensor(EG4BatteryBankEntity, SensorEntity):
    """Representation of an EG4 Battery Bank sensor (aggregate of all batteries).

    Inherits common functionality from EG4BatteryBankEntity including:
    - Sensor configuration from SENSOR_TYPES
    - Battery bank device info
    - Availability checking
    """

    pass  # All functionality provided by EG4BatteryBankEntity


class EG4BatterySensor(EG4BaseBatterySensor, SensorEntity):
    """Representation of an EG4 Battery sensor.

    Inherits common functionality from EG4BaseBatterySensor including:
    - Sensor configuration from SENSOR_TYPES
    - Display precision handling
    - Monotonic state tracking for lifetime sensors
    - Battery-specific entity category detection
    """

    pass  # All functionality provided by EG4BaseBatterySensor


def _create_station_sensors(
    coordinator: EG4DataUpdateCoordinator,
) -> list[SensorEntity]:
    """Create sensor entities for station/plant configuration."""
    entities: list[SensorEntity] = []

    for sensor_key in STATION_SENSOR_TYPES:
        entities.append(
            EG4StationSensor(
                coordinator=coordinator,
                sensor_key=sensor_key,
            )
        )

    _LOGGER.debug("Created %d station sensors", len(entities))
    return entities


class EG4StationSensor(EG4StationEntity, SensorEntity):
    """Sensor entity for station/plant configuration data."""

    def __init__(
        self,
        coordinator: EG4DataUpdateCoordinator,
        sensor_key: str,
    ) -> None:
        """Initialize the station sensor."""
        super().__init__(coordinator)
        self._sensor_key = sensor_key
        self._attr_has_entity_name = True

        # Get sensor configuration
        sensor_config = STATION_SENSOR_TYPES[sensor_key]
        self._attr_name = sensor_config["name"]
        self._attr_icon = sensor_config.get("icon")
        entity_category = sensor_config.get("entity_category")
        if entity_category:
            self._attr_entity_category = EntityCategory(entity_category)

        device_class = sensor_config.get("device_class")
        if device_class:
            self._attr_device_class = SensorDeviceClass(device_class)

        state_class = sensor_config.get("state_class")
        if state_class:
            self._attr_state_class = SensorStateClass(state_class)

        if uom := sensor_config.get("unit_of_measurement"):
            self._attr_native_unit_of_measurement = uom

        # Allow sensors to be disabled by default (e.g. noisy last_polled
        # timestamps). Truthiness, not an ``is False`` identity check, so a
        # non-bool falsy value can't silently ship the entity enabled (#310).
        if not sensor_config.get("enabled_default", True):
            self._attr_entity_registry_enabled_default = False

        # Build unique ID
        self._attr_unique_id = f"station_{coordinator.plant_id}_{sensor_key}"

    @property
    def native_value(self) -> Any:
        """Return the state of the sensor."""
        if not self.coordinator.data or "station" not in self.coordinator.data:
            return None

        station_data = self.coordinator.data["station"]

        # Map sensor keys to station data fields
        if self._sensor_key == "station_name":
            return station_data.get("name")
        if self._sensor_key == "station_country":
            return station_data.get("country")
        if self._sensor_key == "station_timezone":
            return station_data.get("timezone")
        if self._sensor_key == "station_create_date":
            return station_data.get("createDate")
        if self._sensor_key == "station_address":
            return station_data.get("address")
        if self._sensor_key == "station_last_polled":
            return station_data.get("station_last_polled")
        if self._sensor_key == "api_request_rate":
            return station_data.get("api_request_rate")
        if self._sensor_key == "api_peak_request_rate":
            return station_data.get("api_peak_request_rate")
        if self._sensor_key == "api_requests_today":
            return station_data.get("api_requests_today")

        return None
