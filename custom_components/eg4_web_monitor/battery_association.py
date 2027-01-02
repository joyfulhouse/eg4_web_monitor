"""Decoupled battery identity, dynamic parent-inverter association, and RS485 fusion.

Solves three longstanding v3.6 pain points in one cohesive layer while
preserving 100% of existing Home Assistant entity ``unique_id``s and recorder
history:
- ``#574``: Rejects garbage / duplicate RS485 slave serials via
  ``pylxpweb.batteries.validate_battery_serial`` / ``sanitize_bank_serials``
  before keying devices.
- ``#836``: Tracks physical batteries by validated serial independent of their
  parent inverter so moving a battery between inverters updates ``via_device``
  instead of minting duplicate entities when a canonical handle exists.
- ``#176``: Fuses direct RS485 cell-level telemetry onto the same logical
  battery record (or runs standalone battery-only without an inverter).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from pylxpweb.batteries import sanitize_bank_serials, validate_battery_serial
from pylxpweb.transports.data import BatteryData

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class BatteryAssociationRecord:
    """Canonical physical battery tracked independently of its parent inverter."""

    handle: str
    validated_serial: str | None
    primary_device_key: str
    current_inverter_serial: str | None = None
    direct_rs485_unit_id: int | None = None
    legacy_keys: set[str] = field(default_factory=set)
    source_kinds: set[str] = field(default_factory=set)


class BatteryAssociationManager:
    """Maintains physical battery identity and dynamic inverter ``via_device`` links."""

    def __init__(self) -> None:
        self._by_serial: dict[str, BatteryAssociationRecord] = {}
        self._by_legacy_key: dict[str, BatteryAssociationRecord] = {}
        self._by_handle: dict[str, BatteryAssociationRecord] = {}
        self._moves_observed: list[tuple[str, str, str]] = []

    @property
    def records(self) -> dict[str, BatteryAssociationRecord]:
        return dict(self._by_handle)

    @property
    def moves_observed(self) -> list[tuple[str, str, str]]:
        """List of ``(handle, old_inverter, new_inverter)`` transitions observed."""
        return list(self._moves_observed)

    def register_inverter_bank(
        self,
        inverter_serial: str,
        batteries: list[BatteryData],
        *,
        source_kind: str = "inverter_bms",
    ) -> dict[int, BatteryAssociationRecord]:
        """Associate batteries reported through ``inverter_serial``.

        Validates every pack serial across the bank first (#574) so garbage or
        duplicate slave serials cleanly fall back to positional keys without
        corrupting serial-keyed records.
        """
        sanitized = sanitize_bank_serials(batteries)
        resolved: dict[int, BatteryAssociationRecord] = {}

        for bat in batteries:
            valid_serial = sanitized.get(bat.battery_index)
            legacy_key = (
                f"{inverter_serial}-{valid_serial}"
                if valid_serial
                else f"{inverter_serial}-{bat.battery_index + 1:02d}"
            )
            record = self._bind_or_create(
                validated_serial=valid_serial,
                legacy_key=legacy_key,
                inverter_serial=inverter_serial,
                source_kind=source_kind,
            )
            resolved[bat.battery_index] = record
        return resolved

    def register_direct_rs485_bank(
        self,
        batteries: list[BatteryData],
        *,
        unit_ids_by_index: dict[int, int] | None = None,
        inverter_serial: str | None = None,
        bus_id: str = "rs485",
    ) -> dict[int, BatteryAssociationRecord]:
        """Fuse direct RS485 packs onto existing inverter-reported records or standalone."""
        sanitized = sanitize_bank_serials(batteries)
        resolved: dict[int, BatteryAssociationRecord] = {}

        for bat in batteries:
            valid_serial = sanitized.get(bat.battery_index)
            unit_id = (
                unit_ids_by_index.get(bat.battery_index, bat.battery_index + 1)
                if unit_ids_by_index
                else bat.battery_index + 1
            )
            if valid_serial:
                legacy_key = (
                    f"{inverter_serial}-{valid_serial}"
                    if inverter_serial
                    else f"{bus_id}-{valid_serial}"
                )
            else:
                legacy_key = (
                    f"{inverter_serial}-{unit_id:02d}"
                    if inverter_serial
                    else f"{bus_id}-u{unit_id:02d}"
                )

            record = self._bind_or_create(
                validated_serial=valid_serial,
                legacy_key=legacy_key,
                inverter_serial=inverter_serial,
                direct_rs485_unit_id=unit_id,
                source_kind="direct_rs485",
            )
            resolved[bat.battery_index] = record
        return resolved

    def _bind_or_create(
        self,
        *,
        validated_serial: str | None,
        legacy_key: str,
        inverter_serial: str | None,
        source_kind: str,
        direct_rs485_unit_id: int | None = None,
    ) -> BatteryAssociationRecord:
        serial_key = validated_serial.upper() if validated_serial else None
        record: BatteryAssociationRecord | None = None
        if serial_key is not None:
            record = self._by_serial.get(serial_key)
        if record is None:
            record = self._by_legacy_key.get(legacy_key)

        if record is None:
            handle = f"bat:{serial_key}" if serial_key else f"pos:{legacy_key}"
            record = BatteryAssociationRecord(
                handle=handle,
                validated_serial=validated_serial,
                primary_device_key=legacy_key,
                current_inverter_serial=inverter_serial,
                direct_rs485_unit_id=direct_rs485_unit_id,
                legacy_keys={legacy_key},
                source_kinds={source_kind},
            )
            self._by_handle[handle] = record
            if serial_key is not None:
                self._by_serial[serial_key] = record
            self._by_legacy_key[legacy_key] = record
            return record

        # Update existing record (preserves primary_device_key -> preserves 3.6 unique_ids!)
        record.legacy_keys.add(legacy_key)
        self._by_legacy_key[legacy_key] = record
        record.source_kinds.add(source_kind)
        if direct_rs485_unit_id is not None:
            record.direct_rs485_unit_id = direct_rs485_unit_id

        if (
            inverter_serial is not None
            and record.current_inverter_serial is not None
            and record.current_inverter_serial != inverter_serial
        ):
            old_inv = record.current_inverter_serial
            record.current_inverter_serial = inverter_serial
            self._moves_observed.append((record.handle, old_inv, inverter_serial))
            _LOGGER.info(
                "Battery %s moved parent inverter %s -> %s (preserving device key %s)",
                record.handle,
                old_inv,
                inverter_serial,
                record.primary_device_key,
            )
        elif inverter_serial is not None and record.current_inverter_serial is None:
            record.current_inverter_serial = inverter_serial

        return record

    def fuse_battery_data(
        self,
        *,
        inverter_battery: BatteryData | None,
        direct_rs485_battery: BatteryData | None,
    ) -> BatteryData | None:
        """Merge direct RS485 cell-level telemetry with inverter-reported data (#176).

        Direct RS485 wins for per-cell voltages, per-cell temperatures, and
        high-frequency pack electricals; inverter CAN/cloud fills missing
        metadata (serial, firmware, bank-level fields) when RS485 lacks them.
        """
        if inverter_battery is None:
            return direct_rs485_battery
        if direct_rs485_battery is None:
            return inverter_battery

        inv_serial = validate_battery_serial(inverter_battery.serial_number)
        rs485_serial = validate_battery_serial(direct_rs485_battery.serial_number)
        chosen_serial = inv_serial or rs485_serial or ""

        return BatteryData(
            battery_index=inverter_battery.battery_index,
            serial_number=chosen_serial,
            voltage=(
                direct_rs485_battery.voltage
                if direct_rs485_battery.voltage > 0
                else inverter_battery.voltage
            ),
            current=direct_rs485_battery.current,
            soc=(
                direct_rs485_battery.soc
                if direct_rs485_battery.soc is not None
                else inverter_battery.soc
            ),
            soh=(
                direct_rs485_battery.soh
                if direct_rs485_battery.soh is not None
                else inverter_battery.soh
            ),
            temperature=direct_rs485_battery.temperature,
            max_capacity=(
                direct_rs485_battery.max_capacity
                if direct_rs485_battery.max_capacity > 0
                else inverter_battery.max_capacity
            ),
            current_capacity=(
                direct_rs485_battery.current_capacity
                if direct_rs485_battery.current_capacity is not None
                else inverter_battery.current_capacity
            ),
            cycle_count=direct_rs485_battery.cycle_count
            or inverter_battery.cycle_count,
            cell_count=direct_rs485_battery.cell_count or inverter_battery.cell_count,
            cell_voltages=(
                direct_rs485_battery.cell_voltages or inverter_battery.cell_voltages
            ),
            min_cell_voltage=(
                direct_rs485_battery.min_cell_voltage
                or inverter_battery.min_cell_voltage
            ),
            max_cell_voltage=(
                direct_rs485_battery.max_cell_voltage
                or inverter_battery.max_cell_voltage
            ),
            cell_temperatures=(
                direct_rs485_battery.cell_temperatures
                or inverter_battery.cell_temperatures
            ),
            min_cell_temperature=(
                direct_rs485_battery.min_cell_temperature
                if direct_rs485_battery.cell_temperatures
                else inverter_battery.min_cell_temperature
            ),
            max_cell_temperature=(
                direct_rs485_battery.max_cell_temperature
                if direct_rs485_battery.cell_temperatures
                else inverter_battery.max_cell_temperature
            ),
            charge_current_limit=(
                direct_rs485_battery.charge_current_limit
                or inverter_battery.charge_current_limit
            ),
            model=direct_rs485_battery.model or inverter_battery.model,
            firmware_version=(
                direct_rs485_battery.firmware_version
                or inverter_battery.firmware_version
            ),
            status=direct_rs485_battery.status,
            warning_code=direct_rs485_battery.warning_code,
            fault_code=direct_rs485_battery.fault_code,
        )

    @callback
    def async_sync_via_device(
        self,
        hass: HomeAssistant,
        entry_id: str,
        record: BatteryAssociationRecord,
    ) -> bool:
        """Update the HA Device Registry ``via_device`` link when a battery moves (#836)."""
        if record.current_inverter_serial is None:
            return False
        device_registry = dr.async_get(hass)
        battery_dev = device_registry.async_get_device(
            identifiers={(DOMAIN, record.primary_device_key)}
        )
        parent_dev = device_registry.async_get_device(
            identifiers={(DOMAIN, record.current_inverter_serial)}
        )
        if battery_dev is None or parent_dev is None:
            return False
        if battery_dev.via_device_id == parent_dev.id:
            return False
        device_registry.async_update_device(
            battery_dev.id,
            via_device_id=parent_dev.id,
        )
        _LOGGER.info(
            "Updated via_device for battery %s -> inverter %s (entry %s)",
            record.primary_device_key,
            record.current_inverter_serial,
            entry_id,
        )
        return True
