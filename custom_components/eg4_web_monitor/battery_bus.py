"""Read-only devices on a dedicated EG4 battery Modbus TCP bridge."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from typing import Any, TYPE_CHECKING, cast

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    Platform,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)
from pylxpweb.batteries import sanitize_bank_serials
from pylxpweb.transports import BatteryModbusTransport
from pylxpweb.transports.config import TransportConfig, TransportType
from pylxpweb.transports.data import BatteryData

from .const import CONF_MODBUS_HOST, CONF_MODBUS_PORT, DOMAIN
from .endpoint_bus import get_endpoint_bus_registry

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

_LOGGER = logging.getLogger(__name__)
CONNECTION_TYPE_BATTERY = "battery_bus"
CONF_BATTERY_UNITS = "battery_unit_ids"
CONF_BATTERY_INTERVAL = "battery_poll_interval"
CONF_BATTERY_BANK_NAME = "battery_bank_name"
CONF_BATTERY_TOPOLOGY_COMPLETE = "battery_topology_complete"
DEFAULT_BATTERY_INTERVAL = 30
DEFAULT_BATTERY_BANK_NAME = "EG4 Battery Bank"


async def close_battery_bus(
    bus: BatteryModbusTransport, release: Callable[[], None]
) -> None:
    """Release ownership only after disconnect completes, including cancellation."""
    close = asyncio.create_task(bus.disconnect())
    try:
        await asyncio.shield(close)
    except asyncio.CancelledError:
        await close
        release()
        raise
    release()


def battery_endpoint(data: Mapping[str, Any]) -> TransportConfig:
    """Build an endpoint identity without issuing an inverter-protocol probe."""
    return TransportConfig(
        transport_type=TransportType.MODBUS_TCP,
        host=data[CONF_MODBUS_HOST],
        port=data.get(CONF_MODBUS_PORT, 502),
        serial="battery_bus",
        unit_id=1,
    )


def project_battery(
    data: BatteryData,
    protocol: str,
    *,
    allow_master_reconstructed: bool = False,
    validated_serial: str | None = None,
) -> dict[str, Any]:
    """Keep aggregate master measurements out of per-pack sensors.

    When ``allow_master_reconstructed=True`` (user attested complete physical
    topology and pylxpweb verified register-27 consistency), exposes the
    reconstructed master ``soc`` and ``remaining_capacity``; otherwise withholds
    them to avoid presenting bank aggregates as individual pack measurements.
    """
    master = protocol == "eg4_master"
    known = protocol in {"eg4_master", "eg4_slave"}
    result: dict[str, Any] = {"protocol": protocol, "firmware": data.firmware_version}
    if validated_serial:
        result["serial_number"] = validated_serial
    if not known:
        return result
    expose_master_soc = allow_master_reconstructed and data.soc is not None
    expose_master_cap = allow_master_reconstructed and data.current_capacity is not None
    result.update(
        voltage=data.voltage if data.voltage > 0 else None,
        current=None if master else data.current,
        soc=data.soc if (not master or expose_master_soc) else None,
        soh=data.soh,
        temperature=None if master else data.temperature,
        capacity=data.max_capacity if data.max_capacity > 0 else None,
        remaining_capacity=(
            data.current_capacity if (not master or expose_master_cap) else None
        ),
        cycle_count=None if master else data.cycle_count,
        min_cell_voltage=data.min_cell_voltage if data.min_cell_voltage > 0 else None,
        max_cell_voltage=data.max_cell_voltage if data.max_cell_voltage > 0 else None,
    )
    for index, value in enumerate(data.cell_voltages[:16], 1):
        result[f"cell_{index}_voltage"] = value if value > 0 else None
    for index, value in enumerate(data.cell_temperatures[:6], 1):
        result[f"temperature_{index}"] = value
    return result


def build_bank_summary(
    batteries: list[BatteryData],
    protocols: Mapping[int, Any],
) -> dict[str, Any]:
    """Build honest bank-level summary metrics for standalone battery-only systems.

    Used when no inverter is present so users still receive total bank voltage,
    aggregate current/power, total capacity, cell extremes/delta, and (when
    known for all responding packs) bank SOC and remaining capacity.
    """
    summary: dict[str, Any] = {"battery_count": len(batteries)}
    if not batteries:
        return summary

    voltages = [b.voltage for b in batteries if b.voltage > 0]
    avg_voltage = round(sum(voltages) / len(voltages), 2) if voltages else None
    summary["voltage"] = avg_voltage

    master_batteries = [
        b
        for b in batteries
        if str(getattr(protocols.get(b.battery_index + 1), "name", "")) == "eg4_master"
    ]
    slave_batteries = [
        b
        for b in batteries
        if str(getattr(protocols.get(b.battery_index + 1), "name", "")) == "eg4_slave"
    ]

    # Master reg-23 is already the bank aggregate current; otherwise sum slaves.
    bank_current: float | None = None
    if master_batteries:
        bank_current = round(master_batteries[0].current, 2)
    elif slave_batteries:
        bank_current = round(sum(b.current for b in slave_batteries), 2)
    summary["current"] = bank_current
    summary["power"] = (
        round(avg_voltage * bank_current, 1)
        if avg_voltage is not None and bank_current is not None
        else None
    )

    capacities = [b.max_capacity for b in batteries if b.max_capacity > 0]
    summary["capacity"] = round(sum(capacities), 2) if capacities else None

    if all(b.current_capacity is not None for b in batteries):
        summary["remaining_capacity"] = round(
            sum(
                b.current_capacity for b in batteries if b.current_capacity is not None
            ),
            2,
        )
    else:
        summary["remaining_capacity"] = None

    if all(b.soc is not None for b in batteries):
        total_weight = sum(b.max_capacity for b in batteries if b.max_capacity > 0)
        if total_weight > 0 and all(b.max_capacity > 0 for b in batteries):
            weighted = (
                sum((b.soc or 0) * b.max_capacity for b in batteries) / total_weight
            )
            summary["soc"] = round(weighted, 1)
        else:
            summary["soc"] = round(
                sum(b.soc or 0 for b in batteries) / len(batteries), 1
            )
    else:
        summary["soc"] = None

    min_cells = [b.min_cell_voltage for b in batteries if b.min_cell_voltage > 0]
    max_cells = [b.max_cell_voltage for b in batteries if b.max_cell_voltage > 0]
    min_v = min(min_cells) if min_cells else None
    max_v = max(max_cells) if max_cells else None
    summary["min_cell_voltage"] = min_v
    summary["max_cell_voltage"] = max_v
    summary["cell_voltage_delta"] = (
        round(max_v - min_v, 4) if min_v is not None and max_v is not None else None
    )

    temps = [b.temperature for b in batteries if b.temperature is not None]
    summary["max_temperature"] = max(temps) if temps else None
    return summary


def master_reconstruction_snapshot(bus: object) -> dict[str, Any] | None:
    """Copy the library's master reconstruction outcome after one ``read_all``.

    pylxpweb 0.10.0b22 (#384) reports why the master's own SOC and remaining
    capacity were recovered or withheld. This integration never attests
    ``topology_complete``, so the outcome is diagnostic only; ``project_battery``
    still withholds those master values. The attributes are read defensively, so
    a transport without them, or with values that are not the documented
    ``str``/``tuple`` (such as a test double), yields None. A non-JSON value never
    reaches the diagnostics download and is never mistaken for an outcome.
    """
    outcome = getattr(bus, "master_reconstruction", None)
    missing = getattr(bus, "master_reconstruction_missing_units", None)
    if not isinstance(outcome, str) or not isinstance(missing, tuple):
        return None
    # bool is an int subclass, and a unit ID is never True/False.
    if not all(type(unit) is int for unit in missing):
        return None
    return {"outcome": outcome, "missing_units": list(missing)}


class BatteryBusCoordinator(DataUpdateCoordinator[dict[int, dict[str, Any]]]):
    """Own one dedicated bridge and publish each responding unit independently."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        self._poll_lock = asyncio.Lock()
        self._closing = False
        self.unit_ids: list[int] = list(entry.data[CONF_BATTERY_UNITS])
        self.topology_complete: bool = bool(
            entry.options.get(
                CONF_BATTERY_TOPOLOGY_COMPLETE,
                entry.data.get(CONF_BATTERY_TOPOLOGY_COMPLETE, False),
            )
        )
        self.bank_name: str = str(
            entry.data.get(CONF_BATTERY_BANK_NAME)
            or entry.title
            or DEFAULT_BATTERY_BANK_NAME
        )
        self.master_reconstruction: dict[str, Any] | None = None
        self.bank_summary: dict[str, Any] = {}
        transport_kwargs: dict[str, Any] = {
            "host": entry.data[CONF_MODBUS_HOST],
            "port": entry.data.get(CONF_MODBUS_PORT, 502),
            "unit_ids": self.unit_ids,
        }
        if self.topology_complete:
            transport_kwargs["topology_complete"] = True
        self.bus = BatteryModbusTransport(**transport_kwargs)
        self._release_endpoint = get_endpoint_bus_registry(
            hass
        ).reserve_external_endpoint(battery_endpoint(entry.data))
        super().__init__(
            hass,
            _LOGGER,
            name="EG4 battery bus",
            config_entry=entry,
            update_interval=timedelta(
                seconds=entry.options.get(
                    CONF_BATTERY_INTERVAL,
                    entry.data.get(CONF_BATTERY_INTERVAL, DEFAULT_BATTERY_INTERVAL),
                )
            ),
        )

    async def _async_update_data(self) -> dict[int, dict[str, Any]]:
        async with self._poll_lock:
            if self._closing:
                raise UpdateFailed("Battery bridge is shutting down")
            return await self._read_batteries()

    async def _read_batteries(self) -> dict[int, dict[str, Any]]:
        # Describe only the latest poll. A read that raises leaves None; a read
        # that returns no units still records the library's outcome (for
        # example "no_master") before the empty poll fails below.
        self.master_reconstruction = None
        try:
            if not self.bus.is_connected:
                await self.bus.connect()
            batteries = await self.bus.read_all()
        except Exception as err:
            raise UpdateFailed(f"Battery bridge read failed: {err}") from err
        self.master_reconstruction = master_reconstruction_snapshot(self.bus)
        if not batteries:
            raise UpdateFailed("No configured battery units responded")
        # The pinned library exposes detected protocol objects only in this
        # cache. Fail closed if that seam changes; unit ID alone is not a map.
        protocols = getattr(self.bus, "_detected_protocols", {})
        configured_batteries = [
            battery
            for battery in batteries
            if battery.battery_index + 1 in self.unit_ids
        ]
        sanitized_serials = sanitize_bank_serials(configured_batteries)
        allow_master = (
            self.topology_complete
            and isinstance(self.master_reconstruction, dict)
            and self.master_reconstruction.get("outcome") == "reconstructed"
        )
        self.bank_summary = build_bank_summary(configured_batteries, protocols)
        return {
            battery.battery_index + 1: project_battery(
                battery,
                str(
                    getattr(protocols.get(battery.battery_index + 1), "name", "unknown")
                ),
                allow_master_reconstructed=allow_master,
                validated_serial=sanitized_serials.get(battery.battery_index),
            )
            for battery in configured_batteries
        }

    async def async_shutdown(self) -> None:
        self._closing = True
        try:
            await super().async_shutdown()
        finally:
            close = asyncio.create_task(self._close_after_poll())
            try:
                await asyncio.shield(close)
            except asyncio.CancelledError:
                await close
                raise

    async def _close_after_poll(self) -> None:
        # HA stops scheduled refreshes but does not drain an in-flight update.
        # The library locks each unit read, so fence the entire multi-unit poll
        # before disconnecting and allowing another owner onto this endpoint.
        async with self._poll_lock:
            await close_battery_bus(self.bus, self._release_endpoint)


async def async_setup_battery_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator = BatteryBusCoordinator(hass, entry)
    entry.runtime_data = coordinator
    started = False
    try:
        await coordinator.async_config_entry_first_refresh()
        started = True
        await hass.config_entries.async_forward_entry_setups(entry, [Platform.SENSOR])
    except BaseException:
        try:
            if started:
                await hass.config_entries.async_unload_platforms(
                    entry, [Platform.SENSOR]
                )
        finally:
            await coordinator.async_shutdown()
        raise
    entry.async_on_unload(entry.add_update_listener(_async_reload_battery))
    return True


async def _async_reload_battery(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_battery_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, [Platform.SENSOR]):
        return False
    await cast(BatteryBusCoordinator, entry.runtime_data).async_shutdown()
    return True


def _descriptions() -> list[SensorEntityDescription]:
    fields: list[tuple[str, str, str | None, SensorDeviceClass | None]] = [
        ("voltage", "Voltage", UnitOfElectricPotential.VOLT, SensorDeviceClass.VOLTAGE),
        ("current", "Current", UnitOfElectricCurrent.AMPERE, SensorDeviceClass.CURRENT),
        ("soc", "State of charge", "%", SensorDeviceClass.BATTERY),
        ("soh", "State of health", "%", None),
        (
            "temperature",
            "Temperature",
            UnitOfTemperature.CELSIUS,
            SensorDeviceClass.TEMPERATURE,
        ),
        ("capacity", "Capacity", "Ah", None),
        ("remaining_capacity", "Remaining capacity", "Ah", None),
        ("cycle_count", "Cycle count", None, None),
        (
            "min_cell_voltage",
            "Minimum cell voltage",
            UnitOfElectricPotential.VOLT,
            SensorDeviceClass.VOLTAGE,
        ),
        (
            "max_cell_voltage",
            "Maximum cell voltage",
            UnitOfElectricPotential.VOLT,
            SensorDeviceClass.VOLTAGE,
        ),
    ]
    fields.extend(
        (
            f"cell_{i}_voltage",
            f"Cell {i} voltage",
            UnitOfElectricPotential.VOLT,
            SensorDeviceClass.VOLTAGE,
        )
        for i in range(1, 17)
    )
    fields.extend(
        (
            f"temperature_{i}",
            f"Temperature {i}",
            UnitOfTemperature.CELSIUS,
            SensorDeviceClass.TEMPERATURE,
        )
        for i in range(1, 7)
    )
    return [
        SensorEntityDescription(
            key=key,
            name=name,
            native_unit_of_measurement=unit,
            device_class=device_class,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=3 if key.endswith("_voltage") else None,
            entity_registry_enabled_default=not key.startswith(
                ("cell_", "temperature_")
            ),
        )
        for key, name, unit, device_class in fields
    ]


def _bank_descriptions() -> list[SensorEntityDescription]:
    """Bank-level summary sensors for standalone batteries-only setups (no inverter)."""
    fields: list[tuple[str, str, str | None, SensorDeviceClass | None, int | None]] = [
        ("soc", "Bank state of charge", "%", SensorDeviceClass.BATTERY, 1),
        (
            "voltage",
            "Bank voltage",
            UnitOfElectricPotential.VOLT,
            SensorDeviceClass.VOLTAGE,
            2,
        ),
        (
            "current",
            "Bank current",
            UnitOfElectricCurrent.AMPERE,
            SensorDeviceClass.CURRENT,
            2,
        ),
        ("power", "Bank power", "W", SensorDeviceClass.POWER, 1),
        ("capacity", "Bank capacity", "Ah", None, 1),
        ("remaining_capacity", "Bank remaining capacity", "Ah", None, 1),
        (
            "min_cell_voltage",
            "Bank minimum cell voltage",
            UnitOfElectricPotential.VOLT,
            SensorDeviceClass.VOLTAGE,
            3,
        ),
        (
            "max_cell_voltage",
            "Bank maximum cell voltage",
            UnitOfElectricPotential.VOLT,
            SensorDeviceClass.VOLTAGE,
            3,
        ),
        (
            "cell_voltage_delta",
            "Bank cell voltage delta",
            UnitOfElectricPotential.VOLT,
            SensorDeviceClass.VOLTAGE,
            3,
        ),
        (
            "max_temperature",
            "Bank maximum temperature",
            UnitOfTemperature.CELSIUS,
            SensorDeviceClass.TEMPERATURE,
            1,
        ),
        ("battery_count", "Online batteries", None, None, None),
    ]
    return [
        SensorEntityDescription(
            key=key,
            name=name,
            native_unit_of_measurement=unit,
            device_class=device_class,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=precision,
        )
        for key, name, unit, device_class, precision in fields
    ]


class BatteryBusBankSensor(CoordinatorEntity[BatteryBusCoordinator], SensorEntity):
    """Aggregate bank sensor for standalone batteries-only entries (no inverter)."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: BatteryBusCoordinator,
        description: SensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        bank_id = f"battery_bus_{coordinator.entry.entry_id}_bank"
        self._attr_unique_id = f"{bank_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, bank_id)},
            name=coordinator.bank_name,
            manufacturer="EG4",
            model="Direct RS485 battery bank",
        )

    @property
    def available(self) -> bool:
        return super().available and bool(self.coordinator.bank_summary)

    @property
    def native_value(self) -> float | int | None:
        value = self.coordinator.bank_summary.get(self.entity_description.key)
        return value if isinstance(value, (int, float)) else None


class BatteryBusSensor(CoordinatorEntity[BatteryBusCoordinator], SensorEntity):
    """A stable bus/unit entity, independent of unavailable BMS serial strings."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: BatteryBusCoordinator,
        unit: int,
        description: SensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.unit = unit
        self.entity_description = description
        identity = f"battery_bus_{coordinator.entry.entry_id}_unit_{unit}"
        self._attr_unique_id = f"{identity}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, identity)},
            name=f"Battery unit {unit}",
            manufacturer="EG4",
            model="Direct RS485 battery",
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs: dict[str, Any] = {"modbus_unit_id": self.unit}
        unit_data = (self.coordinator.data or {}).get(self.unit) or {}
        if unit_data.get("serial_number"):
            attrs["serial_number"] = unit_data["serial_number"]
        if unit_data.get("protocol"):
            attrs["protocol"] = unit_data["protocol"]
        return attrs

    @property
    def available(self) -> bool:
        return super().available and self.unit in (self.coordinator.data or {})

    @property
    def native_value(self) -> float | int | None:
        value = (
            (self.coordinator.data or {})
            .get(self.unit, {})
            .get(self.entity_description.key)
        )
        return value if isinstance(value, (int, float)) else None


def async_setup_battery_sensors(
    entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = cast(BatteryBusCoordinator, entry.runtime_data)
    entities: list[SensorEntity] = [
        BatteryBusBankSensor(coordinator, description)
        for description in _bank_descriptions()
    ]
    entities.extend(
        BatteryBusSensor(coordinator, unit, description)
        for unit in coordinator.unit_ids
        for description in _descriptions()
    )
    async_add_entities(entities)
