"""Binary sensor platform for the EG4 Web Monitor integration.

Provides an "Off-Grid" binary sensor that is ON whenever the inverter's
operating-mode code (status_code / INPUT reg 0 / cloud ``status``) is an
off-grid state. This gives automations a single boolean to detect islanded
operation instead of matching individual ``operating_state`` slugs (issue #262).

Also provides the schedule-state binary sensors (issue #563): on the
EG4_OFFGRID family the portal models AC Charge / AC First as schedule-defined
working modes with no master enable toggle, so "is any window of the schedule
configured" is the only honest state signal the integration can publish.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import EG4ConfigEntry
from .base_entity import EG4DeviceEntity, device_present_and_healthy
from .const import (
    CONNECTION_TYPE_HTTP,
    DEVICE_TYPE_GRIDBOSS,
    DEVICE_TYPE_INVERTER,
    ScheduleTimeSpec,
    is_off_grid,
)
from .const.midbox import SMART_PORT_NUMBERS
from .coordinator import (
    DISCOVERY_LISTENER_CONTEXT,
    EG4DataUpdateCoordinator,
)
from .smart_port_devices import (
    gridboss_device_registered,
    gridboss_sensors,
    port_sensor_unique_id,
)
from .time import decode_schedule_window, offgrid_schedule_devices
from .utils import is_offgrid_family

_LOGGER = logging.getLogger(__name__)

# Silver tier requirement: Specify parallel update count
# Coordinator handles all data polling; read-only entities need no platform semaphore.
PARALLEL_UPDATES = 0
MAX_PARALLEL_UPDATES = 2


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EG4ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up EG4 Web Monitor binary sensor entities."""
    coordinator: EG4DataUpdateCoordinator = entry.runtime_data

    # A first refresh without data must NOT skip setup: the discovery
    # listener below is the only path by which later-arriving (or
    # late-resolved) off-grid inverters gain their schedule-state sensors
    # without a reload. Entity creation simply degrades to an empty list.
    if not coordinator.data or "devices" not in coordinator.data:
        _LOGGER.warning(
            "No device data available for binary sensor setup yet; the "
            "binary sensor discovery listener stays armed"
        )

    entities: list[BinarySensorEntity] = []
    for serial, device_data in (coordinator.data or {}).get("devices", {}).items():
        # Off-grid state comes from the inverter operating-mode register;
        # GridBOSS / batteries do not have it.
        if device_data.get("type") == DEVICE_TYPE_INVERTER:
            entities.append(EG4OffGridBinarySensor(coordinator, serial, device_data))

    # Schedule-state sensors (#563) for inverters whose family is already
    # positively resolved as EG4_OFFGRID at setup.
    schedule_sensors, known_schedule_sensors = _new_schedule_state_sensors(
        coordinator, set()
    )
    entities.extend(schedule_sensors)
    known_cloud_mids: set[str] = set()

    def new_cloud_sensors(*, late: bool = False) -> list[EG4CloudSmartLoadEnable]:
        if coordinator.connection_type != CONNECTION_TYPE_HTTP:
            return []
        sensors: list[EG4CloudSmartLoadEnable] = []
        for serial in gridboss_sensors(coordinator.data):
            if serial in known_cloud_mids:
                continue
            if late and not gridboss_device_registered(hass, entry, serial):
                continue
            known_cloud_mids.add(serial)
            sensors.extend(
                EG4CloudSmartLoadEnable(coordinator, serial, port)
                for port in SMART_PORT_NUMBERS
            )
        return sensors

    entities.extend(new_cloud_sensors())

    if entities:
        _LOGGER.info("Setup complete: %d binary sensor entities created", len(entities))
        async_add_entities(entities)
    else:
        _LOGGER.debug("No binary sensor entities created - no compatible devices")

    # The inverter family can resolve to EG4_OFFGRID only on a later refresh
    # (UNKNOWN while the parameter fetch fails), so re-check on each update —
    # the same late-registration pattern as the button platform's batteries.
    @callback
    def _async_discover_binary_sensors() -> None:
        """Add sensors for newly resolved off-grid inverters and cloud MIDs."""
        schedules, _ = _new_schedule_state_sensors(coordinator, known_schedule_sensors)
        new_entities: list[BinarySensorEntity] = [
            *schedules,
            *new_cloud_sensors(late=True),
        ]
        if new_entities:
            _LOGGER.info(
                "Late binary sensor registration: adding %d entities",
                len(new_entities),
            )
            async_add_entities(new_entities)

    entry.async_on_unload(
        coordinator.async_add_listener(
            _async_discover_binary_sensors, DISCOVERY_LISTENER_CONTEXT
        )
    )


class EG4CloudSmartLoadEnable(EG4DeviceEntity, BinarySensorEntity):
    """Portal enable setting, not the mode or the port's physical power state."""

    _attr_has_entity_name = True
    _attr_name = "Smart Load Enable"
    _attr_entity_registry_enabled_default = False

    def __init__(
        self, coordinator: EG4DataUpdateCoordinator, serial: str, port: int
    ) -> None:
        super().__init__(coordinator, serial)
        self._port = port
        self._attr_unique_id = port_sensor_unique_id(
            serial, port, "cloud_smart_load_enable"
        )

    @property
    def device_info(self) -> DeviceInfo | None:
        return self.coordinator.get_smart_port_device_info(self._serial, self._port)

    @property
    def is_on(self) -> bool | None:
        device = (self.coordinator.data or {}).get("devices", {}).get(self._serial, {})
        value = device.get("cloud_smart_load_enables", {}).get(self._port)
        return value if isinstance(value, bool) else None

    @property
    def available(self) -> bool:
        if not device_present_and_healthy(self.coordinator, self._serial):
            return False
        device = self.coordinator.data["devices"][self._serial]
        return bool(
            self.coordinator.connection_type == CONNECTION_TYPE_HTTP
            and device.get("type") == DEVICE_TYPE_GRIDBOSS
            and not device.get("cloud_runtime_lost")
            and self.is_on is not None
        )


def _new_schedule_state_sensors(
    coordinator: EG4DataUpdateCoordinator,
    known: set[tuple[str, str]],
) -> tuple[list[EG4ScheduleActiveBinarySensor], set[tuple[str, str]]]:
    """Build schedule-state sensors for off-grid inverters not in ``known``.

    The device iteration and family gate live in
    ``time.offgrid_schedule_devices`` (shared with the clear-schedule
    buttons): gated on a POSITIVELY resolved EG4_OFFGRID family, failing
    closed on UNKNOWN/missing.

    Args:
        coordinator: The data update coordinator.
        known: ``(serial, schedule key)`` pairs already registered; updated
            in place with every pair this call returns.

    Returns:
        The newly built entities and the updated known set.
    """
    entities: list[EG4ScheduleActiveBinarySensor] = []
    for serial, spec in offgrid_schedule_devices(coordinator):
        if (serial, spec.key) in known:
            continue
        known.add((serial, spec.key))
        entities.append(EG4ScheduleActiveBinarySensor(coordinator, serial, spec))
    return entities, known


class EG4OffGridBinarySensor(EG4DeviceEntity, BinarySensorEntity):
    """Binary sensor indicating the inverter is running off-grid (islanded)."""

    _attr_has_entity_name = True
    _attr_translation_key = "off_grid"
    _attr_icon = "mdi:transmission-tower-off"

    def __init__(
        self,
        coordinator: EG4DataUpdateCoordinator,
        serial: str,
        _device_data: dict[str, Any],
    ) -> None:
        """Initialize the off-grid binary sensor."""
        super().__init__(coordinator, serial)
        # Name comes from the translation key (entity.binary_sensor.off_grid.name)
        # so it localizes; setting _attr_name here would override translations.
        self._attr_unique_id = f"{serial}_off_grid"

    def _status_code(self) -> int | None:
        """Return the inverter operating-mode code from coordinator data."""
        if not self.coordinator.data or "devices" not in self.coordinator.data:
            return None
        device_data = self.coordinator.data["devices"].get(self._serial)
        if not device_data:
            return None
        code = device_data.get("sensors", {}).get("status_code")
        return code if isinstance(code, int) else None

    @property
    def is_on(self) -> bool | None:
        """Return True if off-grid, False if on-grid, None if unknown."""
        return is_off_grid(self._status_code())

    @property
    def available(self) -> bool:
        """Return if entity is available.

        Intentionally mirrors ``EG4BaseSensor.available`` (not the looser
        ``EG4DeviceEntity.available``) so the off-grid sensor follows the same
        availability rules as the inverter's other sensors: present-but-unknown
        when the device is online without a status code (#256), unavailable only
        when the device is gone or errored.
        """
        return device_present_and_healthy(self.coordinator, self._serial)


class EG4ScheduleActiveBinarySensor(EG4DeviceEntity, BinarySensorEntity):
    """Whether any window of an off-grid schedule is configured (#563).

    On the EG4_OFFGRID family AC Charge / AC First are schedule-defined
    working modes: the inverter charges from the grid (or passes AC through)
    whenever the clock is inside a configured window, and there is no master
    enable toggle for the integration to mirror. This sensor is named as
    SCHEDULE state on purpose — "configured" never means "charging right
    now"; it answers the question the removed AC Charge switch could not
    answer honestly.
    """

    _attr_has_entity_name = True
    _attr_icon = "mdi:calendar-clock"

    def __init__(
        self,
        coordinator: EG4DataUpdateCoordinator,
        serial: str,
        spec: ScheduleTimeSpec,
    ) -> None:
        """Initialize the schedule-state binary sensor.

        Args:
            coordinator: The data update coordinator.
            serial: Inverter serial number.
            spec: The schedule type's declarative table entry.
        """
        super().__init__(coordinator, serial)
        self._spec = spec
        # Name comes from the translation key
        # (entity.binary_sensor.{key}_schedule_active.name) so it localizes.
        self._attr_translation_key = f"{spec.key}_schedule_active"
        self._attr_unique_id = f"{serial}_{spec.key}_schedule_active"

    @property
    def is_on(self) -> bool | None:
        """Return True when at least one window has a non-zero duration.

        A window whose start equals its end spans zero minutes and cannot
        run, so the structural ``start != end`` test is the configuration
        signal. The portal convention that an all-00:00 window DISABLES the
        schedule (#277/#295 live reports) remains asserted-unverified and is
        deliberately NOT load-bearing here. Returns None when any boundary is
        undecodable — the schedule state is then unknown, never assumed clear.
        """
        if not self.coordinator.data:
            return None
        params = self.coordinator.data.get("parameters", {}).get(self._serial, {})
        if not params:
            return None
        local_raw = self.coordinator.params_are_local_raw(self._serial)
        configured = False
        for window in range(1, self._spec.windows + 1):
            decoded = decode_schedule_window(
                self._spec, window, params, local_raw=local_raw
            )
            if decoded is None:
                return None
            start, end = decoded
            if start != end:
                configured = True
        return configured

    @property
    def available(self) -> bool:
        """Available only while the device is healthy AND still off-grid.

        Discovery is add-only: a device whose family re-resolves away from
        EG4_OFFGRID (e.g. an initial misclassification corrected by a later
        parameter fetch) keeps the entity registered, but it must go
        unavailable rather than stay actionable — the schedule-defined
        working modes this sensor mirrors do not exist on other families.
        Recovers automatically if the family resolves back to EG4_OFFGRID.
        """
        if not device_present_and_healthy(self.coordinator, self._serial):
            return False
        device_data = (
            (self.coordinator.data or {}).get("devices", {}).get(self._serial, {})
        )
        return is_offgrid_family(device_data)
