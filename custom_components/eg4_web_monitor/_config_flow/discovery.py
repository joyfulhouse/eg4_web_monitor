"""Device discovery utilities for config flow auto-detection.

This module provides functions to auto-detect device information
from Modbus TCP and WiFi dongle connections, minimizing the manual
input required during onboarding.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from pylxpweb.battery_protocols import detect_protocol
from pylxpweb.constants import (
    DEVICE_TYPE_CODE_FLEXBOSS,
    DEVICE_TYPE_CODE_GRIDBOSS,
    DEVICE_TYPE_CODE_LXP_EU,
    DEVICE_TYPE_CODE_LXP_LB,
    DEVICE_TYPE_CODE_PV_SERIES,
    DEVICE_TYPE_CODE_SNA,
    DEVICE_TYPE_CODE_SNA_6000XP,
    DEVICE_TYPE_CODE_SNA_PRO_EU,
)
from pylxpweb.transports import TransportError
from pylxpweb.transports.config import TransportConfig, TransportType

from ..const import (
    DEFAULT_DONGLE_PORT,
    DEFAULT_DONGLE_TIMEOUT,
    DEFAULT_MODBUS_PORT,
    DEFAULT_MODBUS_TIMEOUT,
    DEFAULT_MODBUS_UNIT_ID,
    DEFAULT_SERIAL_BAUDRATE,
    DEFAULT_SERIAL_PARITY,
    DEFAULT_SERIAL_STOPBITS,
    DEFAULT_SERIAL_TIMEOUT,
    GRID_TYPE_SINGLE_PHASE,
    GRID_TYPE_SPLIT_PHASE,
    GRID_TYPE_THREE_PHASE,
    INVERTER_FAMILY_DEFAULT_MODELS,
    INVERTER_FAMILY_EG4_HYBRID,
    INVERTER_FAMILY_EG4_OFFGRID,
    INVERTER_FAMILY_LXP,
    INVERTER_FAMILY_UNKNOWN,
)
from ..endpoint_bus import EndpointBusCapability, EndpointBusRegistry
from .helpers import family_from_device_type_code

_LOGGER = logging.getLogger(__name__)

_BATTERY_DETECTION_REGISTER_COUNT = 42
_BATTERY_CELL_COUNT = 16
_BATTERY_VOLTAGE_RAW_RANGE = range(4000, 6501)
_BATTERY_CELL_VOLTAGE_RAW_RANGE = range(2000, 4501)


class StandaloneBatteryDetectedError(Exception):
    """Raised when inverter discovery reaches a standalone battery BMS."""

    def __init__(self, protocol_name: str) -> None:
        super().__init__(
            f"Detected unsupported standalone battery protocol: {protocol_name}"
        )
        self.protocol_name = protocol_name


def _detect_standalone_battery_protocol(registers: dict[int, int]) -> str | None:
    """Return the EG4 battery protocol name for one plausible BMS register block.

    ``detect_protocol`` classifies any dictionary, including an empty one, so
    discovery also checks the physical fields that distinguish the two known
    battery maps. This keeps an unrelated holding-register-only device from
    being mislabeled as a battery.
    """
    if not all(
        address in registers for address in range(_BATTERY_DETECTION_REGISTER_COUNT)
    ):
        return None

    protocol_name = detect_protocol(registers).name
    if protocol_name == "eg4_master":
        if (
            registers[41] == _BATTERY_CELL_COUNT
            and registers[22] in _BATTERY_VOLTAGE_RAW_RANGE
            and 0 <= registers[21] <= 100
        ):
            return protocol_name
        return None

    if protocol_name == "eg4_slave":
        plausible_cells = sum(
            registers[address] in _BATTERY_CELL_VOLTAGE_RAW_RANGE
            for address in range(2, 18)
        )
        if (
            registers[36] == _BATTERY_CELL_COUNT
            and registers[0] in _BATTERY_VOLTAGE_RAW_RANGE
            and 0 <= registers[24] <= 100
            and plausible_cells == _BATTERY_CELL_COUNT
        ):
            return protocol_name

    return None


@dataclass
class DiscoveredDevice:
    """Information discovered from a local transport connection.

    Attributes:
        serial: Device serial number (auto-detected from registers)
        model: Human-readable model name (e.g., "FlexBOSS21", "18kPV")
        family: Inverter family constant for register mapping
        device_type_code: Raw device type code from register 19
        firmware_version: Firmware version string if available
        is_gridboss: True if device is a GridBOSS/MID controller
        pv_power: Current PV power reading (for verification)
        battery_soc: Current battery SOC (for verification)
        parallel_number: Parallel group number (0=standalone, 1-n=group)
        parallel_master_slave: Role in group (0=standalone, 1=master, 2=slave)
        parallel_phase: Phase assignment in group (0=R, 1=S, 2=T)
    """

    serial: str
    model: str
    family: str
    device_type_code: int
    firmware_version: str
    is_gridboss: bool
    pv_power: float = 0.0
    battery_soc: int = 0
    parallel_number: int = 0
    parallel_master_slave: int = 0
    parallel_phase: int = 0
    grid_voltage_r: float | None = None
    grid_voltage_s: float | None = None
    grid_voltage_t: float | None = None
    grid_l1_voltage: float | None = None
    grid_l2_voltage: float | None = None
    grid_frequency: float | None = None
    eps_voltage_r: float | None = None
    eps_voltage_s: float | None = None
    eps_voltage_t: float | None = None
    eps_l1_voltage: float | None = None
    eps_l2_voltage: float | None = None
    eps_frequency: float | None = None


def _get_model_from_device_type(device_type_code: int) -> tuple[str, str]:
    """Derive model name and family from device type code.

    Args:
        device_type_code: Value from holding register 19.

    Returns:
        Tuple of (model_name, inverter_family).
        For GridBOSS, inverter_family is "MID" (Microgrid Interconnect Device).
    """
    if device_type_code == DEVICE_TYPE_CODE_GRIDBOSS:
        return ("GridBOSS", "MID_DEVICE")

    # The family comes from pylxpweb's own device-type table, the one it uses
    # to auto-correct the transport register map at runtime, so discovery
    # cannot store a family the library contradicts (issue #739: code 38 was
    # absent from a local copy of the table and fell through to EG4_HYBRID).
    family = family_from_device_type_code(device_type_code)
    if family is None:
        if device_type_code == DEVICE_TYPE_CODE_SNA_PRO_EU:
            # Keep b18's transport read map separate from control identity.
            return ("SNA PRO-EU", INVERTER_FAMILY_UNKNOWN)
        # Codes pylxpweb does not map keep the historical default register map.
        return ("Unknown", INVERTER_FAMILY_EG4_HYBRID)

    # Generic model names only; HOLD_MODEL usually refines them below.
    model_names = {
        DEVICE_TYPE_CODE_SNA: "12000XP",
        DEVICE_TYPE_CODE_SNA_6000XP: "6000XP",
        DEVICE_TYPE_CODE_PV_SERIES: "18kPV",
        DEVICE_TYPE_CODE_FLEXBOSS: "FlexBOSS21",
        DEVICE_TYPE_CODE_LXP_EU: "LXP-EU 12K",
        DEVICE_TYPE_CODE_LXP_LB: "LXP-LB-BR 10K",
    }
    model = model_names.get(device_type_code) or INVERTER_FAMILY_DEFAULT_MODELS.get(
        family, "Unknown"
    )
    return (model, family)


async def _read_device_info_from_transport(
    transport: EndpointBusCapability,
    serial: str,
) -> DiscoveredDevice:
    """Read device information from an already-connected transport.

    Extracts device type, firmware, runtime, and parallel config from registers.
    This shared helper eliminates duplication across modbus/dongle/serial discovery.

    Args:
        transport: Connected transport object with read methods.
        serial: Device serial number (either auto-detected or provided).

    Returns:
        DiscoveredDevice with all extracted information.
    """
    # Read device type code from holding register 19
    device_type_code = await transport.read_device_type()
    model, family = _get_model_from_device_type(device_type_code)
    is_gridboss = device_type_code == DEVICE_TYPE_CODE_GRIDBOSS

    # Read HOLD_MODEL (registers 0-1) for power-level-specific model name.
    # This replaces the generic default (e.g., "FlexBOSS21" → "FlexBOSS18")
    # by decoding power_rating from the register bitfield.
    # Uses getattr() duck-typing for from_registers() (added in pylxpweb >0.9.0).
    if not is_gridboss:
        from pylxpweb.devices.inverters import InverterModelInfo

        from_registers = getattr(InverterModelInfo, "from_registers", None)
        if from_registers is not None:
            try:
                model_params = await transport.read_parameters(0, 2)
                model_info = from_registers(model_params[0], model_params[1])
                specific_model = model_info.get_model_name(device_type_code)
                if specific_model and "Unknown" not in specific_model:
                    model = specific_model
                    _LOGGER.debug(
                        "Model from HOLD_MODEL for %s: %s (power_rating=%d)",
                        serial,
                        model,
                        model_info.power_rating,
                    )
            except Exception as err:
                _LOGGER.debug("Could not read HOLD_MODEL for model name: %s", err)

    # Read firmware version
    firmware_version = ""
    try:
        firmware_version = await transport.read_firmware_version()
    except Exception as err:
        _LOGGER.debug("Could not read firmware version: %s", err)

    # Read runtime data for verification and grid/phase corroboration (skip for GridBOSS)
    pv_power = 0.0
    battery_soc = 0
    grid_voltage_r: float | None = None
    grid_voltage_s: float | None = None
    grid_voltage_t: float | None = None
    grid_l1_voltage: float | None = None
    grid_l2_voltage: float | None = None
    grid_frequency: float | None = None
    eps_voltage_r: float | None = None
    eps_voltage_s: float | None = None
    eps_voltage_t: float | None = None
    eps_l1_voltage: float | None = None
    eps_l2_voltage: float | None = None
    eps_frequency: float | None = None
    if not is_gridboss:
        try:
            runtime = await transport.read_runtime()
            pv_power = runtime.pv_total_power or 0.0
            battery_soc = runtime.battery_soc or 0
            grid_voltage_r = runtime.grid_voltage_r
            grid_voltage_s = runtime.grid_voltage_s
            grid_voltage_t = runtime.grid_voltage_t
            grid_l1_voltage = runtime.grid_l1_voltage
            grid_l2_voltage = runtime.grid_l2_voltage
            grid_frequency = runtime.grid_frequency
            eps_voltage_r = runtime.eps_voltage_r
            eps_voltage_s = runtime.eps_voltage_s
            eps_voltage_t = runtime.eps_voltage_t
            eps_l1_voltage = runtime.eps_l1_voltage
            eps_l2_voltage = runtime.eps_l2_voltage
            eps_frequency = runtime.eps_frequency
        except Exception as err:
            _LOGGER.debug("Could not read runtime data: %s", err)

    # Read parallel group configuration from input register 113 (skip for
    # GridBOSS: on MID devices input registers 112-113 hold the
    # ac_couple3_energy_total_l1 lifetime energy counter, not parallel
    # config, so decoding it would fabricate a parallel role/phase/group
    # once the counter crosses 6553.6 kWh — issue #596).
    parallel_number = 0
    parallel_master_slave = 0
    parallel_phase = 0
    if not is_gridboss:
        try:
            reg113_raw = await transport.read_parallel_config()
            if reg113_raw > 0:
                parallel_master_slave = reg113_raw & 0x03
                parallel_phase = (reg113_raw >> 2) & 0x03
                parallel_number = (reg113_raw >> 8) & 0xFF
                _LOGGER.debug(
                    "Parallel config for %s: raw=0x%04X, role=%d, phase=%d, group=%d",
                    serial,
                    reg113_raw,
                    parallel_master_slave,
                    parallel_phase,
                    parallel_number,
                )
        except Exception as err:
            _LOGGER.debug("Could not read parallel config: %s", err)

    return DiscoveredDevice(
        serial=serial,
        model=model,
        family=family,
        device_type_code=device_type_code,
        firmware_version=firmware_version or "Unknown",
        is_gridboss=is_gridboss,
        pv_power=pv_power,
        battery_soc=battery_soc,
        parallel_number=parallel_number,
        parallel_master_slave=parallel_master_slave,
        parallel_phase=parallel_phase,
        grid_voltage_r=grid_voltage_r,
        grid_voltage_s=grid_voltage_s,
        grid_voltage_t=grid_voltage_t,
        grid_l1_voltage=grid_l1_voltage,
        grid_l2_voltage=grid_l2_voltage,
        grid_frequency=grid_frequency,
        eps_voltage_r=eps_voltage_r,
        eps_voltage_s=eps_voltage_s,
        eps_voltage_t=eps_voltage_t,
        eps_l1_voltage=eps_l1_voltage,
        eps_l2_voltage=eps_l2_voltage,
        eps_frequency=eps_frequency,
    )


async def read_serial_at_address(
    device: dict[str, Any], host: str, registry: EndpointBusRegistry
) -> str:
    """Verify a replacement address using the device's actual serial registers."""
    dongle = device["transport_type"] == "wifi_dongle"
    config = TransportConfig(
        host=host,
        port=device.get("port", DEFAULT_DONGLE_PORT if dongle else DEFAULT_MODBUS_PORT),
        transport_type=TransportType.WIFI_DONGLE
        if dongle
        else TransportType.MODBUS_TCP,
        serial=device["serial"] if dongle else "discovery",
        dongle_serial=device.get("dongle_serial"),
        unit_id=device.get("unit_id", DEFAULT_MODBUS_UNIT_ID),
        timeout=DEFAULT_DONGLE_TIMEOUT if dongle else DEFAULT_MODBUS_TIMEOUT,
    )
    await registry.async_retry_failed_shutdowns((config,))
    transport = registry.create_discovery_capability(config)
    try:
        await transport.async_ensure_connected()
        return await transport.read_serial_number()
    finally:
        await registry.async_shutdown_capabilities((transport,))


async def discover_modbus_device(
    host: str,
    port: int = DEFAULT_MODBUS_PORT,
    unit_id: int = DEFAULT_MODBUS_UNIT_ID,
    *,
    endpoint_bus_registry: EndpointBusRegistry,
) -> DiscoveredDevice:
    """Connect to Modbus TCP and auto-detect device information.

    Only requires the host IP address. Everything else is auto-detected:
    - Serial number (from input registers 115-119)
    - Device type/model (from holding register 19)
    - Firmware version (from holding registers 7-10)
    - Inverter family (derived from device type)

    Args:
        host: IP address of the Modbus TCP gateway.
        port: TCP port (default 502).
        unit_id: Modbus unit/slave ID (default 1).

    Returns:
        DiscoveredDevice with all auto-detected information.

    Raises:
        TimeoutError: If connection times out.
        OSError: If connection fails.
        Exception: If device discovery fails.
    """
    config = TransportConfig(
        host=host,
        port=port,
        unit_id=unit_id,
        serial="discovery",
        timeout=DEFAULT_MODBUS_TIMEOUT,
        transport_type=TransportType.MODBUS_TCP,
    )
    await endpoint_bus_registry.async_retry_failed_shutdowns((config,))
    transport = endpoint_bus_registry.create_discovery_capability(config)

    try:
        await transport.async_ensure_connected()

        # Read serial number from input registers 115-119
        try:
            serial = await transport.read_serial_number()
        except (TimeoutError, OSError, TransportError):
            # Standalone EG4 batteries serve the BMS map through holding
            # registers only, so the inverter serial probe (input 115-119)
            # times out. A bounded signature check turns that known mismatch
            # into an actionable config-flow error while #176 is pending.
            try:
                battery_registers = await transport.read_parameters(
                    0, _BATTERY_DETECTION_REGISTER_COUNT
                )
            except Exception as err:
                _LOGGER.debug("Battery protocol fallback probe failed: %s", err)
            else:
                protocol_name = _detect_standalone_battery_protocol(battery_registers)
                if protocol_name is not None:
                    raise StandaloneBatteryDetectedError(protocol_name) from None
            raise
        if not serial:
            raise ValueError("Failed to read serial number from device")

        device = await _read_device_info_from_transport(transport, serial)

        _LOGGER.info(
            "Discovered %s device: serial=%s, model=%s, family=%s, fw=%s, parallel=%s",
            "GridBOSS" if device.is_gridboss else "inverter",
            device.serial,
            device.model,
            device.family,
            device.firmware_version,
            f"group {device.parallel_number}"
            if device.parallel_number > 0
            else "standalone",
        )

        return device

    finally:
        await endpoint_bus_registry.async_shutdown_capabilities((transport,))


async def discover_dongle_device(
    host: str,
    dongle_serial: str,
    inverter_serial: str,
    port: int = DEFAULT_DONGLE_PORT,
    *,
    endpoint_bus_registry: EndpointBusRegistry,
) -> DiscoveredDevice:
    """Connect to WiFi dongle and auto-detect device information.

    Requires host IP, dongle serial, AND inverter serial. The inverter serial
    is needed because the dongle protocol includes it in the authentication
    header of every packet - we cannot connect without it.

    Auto-detected from registers:
    - Device type/model (from holding register 19)
    - Firmware version (from holding registers 7-10)
    - Inverter family (derived from device type)

    Args:
        host: IP address of the WiFi dongle.
        dongle_serial: Serial number printed on the dongle (e.g., "SYNTH10009").
        inverter_serial: Serial number of the inverter (e.g., "SYNTH10002").
        port: TCP port (default 8000).

    Returns:
        DiscoveredDevice with all auto-detected information.

    Raises:
        TimeoutError: If connection times out.
        OSError: If connection fails.
        Exception: If device discovery fails.
    """
    config = TransportConfig(
        host=host,
        serial=inverter_serial,
        transport_type=TransportType.WIFI_DONGLE,
        dongle_serial=dongle_serial,
        port=port,
        timeout=DEFAULT_DONGLE_TIMEOUT,
    )
    await endpoint_bus_registry.async_retry_failed_shutdowns((config,))
    transport = endpoint_bus_registry.create_discovery_capability(config)

    try:
        await transport.async_ensure_connected()

        # Use the provided serial (we can't auto-detect it for dongle)
        serial = inverter_serial

        device = await _read_device_info_from_transport(transport, serial)

        _LOGGER.info(
            "Discovered %s device via dongle: serial=%s, model=%s, family=%s, fw=%s, parallel=%s",
            "GridBOSS" if device.is_gridboss else "inverter",
            device.serial,
            device.model,
            device.family,
            device.firmware_version,
            f"group {device.parallel_number}"
            if device.parallel_number > 0
            else "standalone",
        )

        return device

    finally:
        await endpoint_bus_registry.async_shutdown_capabilities((transport,))


async def discover_serial_device(
    port: str,
    baudrate: int = DEFAULT_SERIAL_BAUDRATE,
    unit_id: int = DEFAULT_MODBUS_UNIT_ID,
    parity: str = DEFAULT_SERIAL_PARITY,
    stopbits: int = DEFAULT_SERIAL_STOPBITS,
    *,
    endpoint_bus_registry: EndpointBusRegistry,
) -> DiscoveredDevice:
    """Connect to Modbus RTU over serial and auto-detect device information.

    Similar to discover_modbus_device() but uses USB/RS485 serial transport.

    Args:
        port: Serial port path (e.g., /dev/ttyUSB0, COM3).
        baudrate: Serial baudrate (default 19200 for EG4 inverters).
        unit_id: Modbus unit/slave ID (default 1).
        parity: Parity setting ('N', 'E', 'O').
        stopbits: Stop bits (1 or 2).

    Returns:
        DiscoveredDevice with all auto-detected information.

    Raises:
        TimeoutError: If connection times out.
        PermissionError: If serial port access is denied.
        OSError: If serial port cannot be opened.
        Exception: If device discovery fails.
    """
    config = TransportConfig(
        host="",
        port=0,
        serial="discovery",
        transport_type=TransportType.MODBUS_SERIAL,
        serial_port=port,
        serial_baudrate=baudrate,
        serial_parity=parity,
        serial_stopbits=stopbits,
        unit_id=unit_id,
        timeout=DEFAULT_SERIAL_TIMEOUT,
    )
    await endpoint_bus_registry.async_retry_failed_shutdowns((config,))
    transport = endpoint_bus_registry.create_discovery_capability(config)

    try:
        await transport.async_ensure_connected()

        # Read serial number from input registers 115-119
        serial = await transport.read_serial_number()
        if not serial:
            raise ValueError("Failed to read serial number from device")

        device = await _read_device_info_from_transport(transport, serial)

        _LOGGER.info(
            "Discovered %s device via serial: port=%s, serial=%s, model=%s, family=%s, fw=%s, parallel=%s",
            "GridBOSS" if device.is_gridboss else "inverter",
            port,
            device.serial,
            device.model,
            device.family,
            device.firmware_version,
            f"group {device.parallel_number}"
            if device.parallel_number > 0
            else "standalone",
        )

        return device

    finally:
        await endpoint_bus_registry.async_shutdown_capabilities((transport,))


def detect_grid_type(device: DiscoveredDevice) -> str:
    """Auto-detect the most likely grid type for a discovered device.

    Uses device family, type code, and parallel config to determine
    the best default grid type. The user can override this selection
    in the config flow form.

    Args:
        device: Discovered device information.

    Returns:
        The phase layout, including single-phase for the #760 capture.
    """
    if device.device_type_code == DEVICE_TYPE_CODE_SNA_PRO_EU:
        return GRID_TYPE_SINGLE_PHASE

    # Three-phase parallel configuration (role=3 means three-phase master)
    if device.parallel_master_slave == 3:
        return GRID_TYPE_THREE_PHASE

    # EG4-branded devices are always US split-phase
    if device.family in (INVERTER_FAMILY_EG4_OFFGRID, INVERTER_FAMILY_EG4_HYBRID):
        return GRID_TYPE_SPLIT_PHASE

    # LXP-EU (device_type_code 12) is European three-phase
    if device.family == INVERTER_FAMILY_LXP:
        if device.device_type_code == DEVICE_TYPE_CODE_LXP_EU:
            return GRID_TYPE_THREE_PHASE
        # LXP-LB (device_type_code 44) - Americas platform, default split-phase
        # Brazilian users will override to single_phase in the form
        if device.device_type_code == DEVICE_TYPE_CODE_LXP_LB:
            return GRID_TYPE_SPLIT_PHASE

    # Fallback: split-phase (most common in the US market)
    return GRID_TYPE_SPLIT_PHASE


def build_device_config(
    discovered: DiscoveredDevice,
    transport_type: str,
    host: str | None = None,
    port: int | None = None,
    dongle_serial: str | None = None,
    unit_id: int | None = None,
    serial_port: str | None = None,
    serial_baudrate: int | None = None,
    serial_parity: str | None = None,
    serial_stopbits: int | None = None,
    grid_type: str | None = None,
) -> dict[str, Any]:
    """Build a device configuration dict from discovered info.

    Args:
        discovered: Auto-detected device information.
        transport_type: "modbus_tcp", "wifi_dongle", or "modbus_serial".
        host: IP address of the device/gateway (TCP transports).
        port: TCP port (TCP transports).
        dongle_serial: Dongle serial (for wifi_dongle only).
        unit_id: Modbus unit ID (for modbus_tcp and modbus_serial).
        serial_port: Serial port path (for modbus_serial only).
        serial_baudrate: Serial baudrate (for modbus_serial only).
        serial_parity: Serial parity (for modbus_serial only).
        serial_stopbits: Serial stop bits (for modbus_serial only).
        grid_type: User-selected grid type (split_phase/single_phase/three_phase).

    Returns:
        Configuration dict ready for storage.
    """
    config: dict[str, Any] = {
        "transport_type": transport_type,
        "serial": discovered.serial,
        "model": discovered.model,
        "inverter_family": discovered.family,
        "device_type_code": discovered.device_type_code,
        "firmware_version": discovered.firmware_version,
        "is_gridboss": discovered.is_gridboss,
        # Parallel group configuration
        "parallel_number": discovered.parallel_number,
        "parallel_master_slave": discovered.parallel_master_slave,
        "parallel_phase": discovered.parallel_phase,
    }

    # Store grid type if provided (non-GridBOSS devices only)
    if grid_type and not discovered.is_gridboss:
        config["grid_type"] = grid_type

    if transport_type == "modbus_tcp":
        config["host"] = host
        config["port"] = port
        if unit_id is not None:
            config["unit_id"] = unit_id
    elif transport_type == "wifi_dongle":
        config["host"] = host
        config["port"] = port
        if dongle_serial:
            config["dongle_serial"] = dongle_serial
    elif transport_type == "modbus_serial":
        config["serial_port"] = serial_port
        if serial_baudrate is not None:
            config["serial_baudrate"] = serial_baudrate
        if serial_parity is not None:
            config["serial_parity"] = serial_parity
        if serial_stopbits is not None:
            config["serial_stopbits"] = serial_stopbits
        if unit_id is not None:
            config["unit_id"] = unit_id

    return config
