"""Onboard dedicated batteries-only EG4 RS485 / Modbus TCP bridges (no inverter required)."""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

import probatio
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.data_entry_flow import AbortFlow
from pylxpweb.transports import BatteryModbusTransport

from ..battery_bus import (
    CONF_BATTERY_BANK_NAME,
    CONF_BATTERY_INTERVAL,
    CONF_BATTERY_TOPOLOGY_COMPLETE,
    CONF_BATTERY_UNITS,
    CONNECTION_TYPE_BATTERY,
    DEFAULT_BATTERY_INTERVAL,
    battery_endpoint,
    close_battery_bus,
)
from ..const import CONF_CONNECTION_TYPE, CONF_MODBUS_HOST, CONF_MODBUS_PORT, DOMAIN
from ..endpoint_bus import EndpointOwnerInUseError, get_endpoint_bus_registry

if TYPE_CHECKING:
    from . import EG4ConfigFlow

# Default upper bound when auto-scanning responding Modbus unit IDs (1..16).
_AUTO_DISCOVERY_MAX_UNITS = 16


def parse_unit_ids(value: str) -> list[int]:
    """Require explicit, unique Modbus slave addresses, never broadcast zero."""
    units = [int(part.strip()) for part in value.split(",")]
    if not units or len(units) > 32 or len(set(units)) != len(units):
        raise ValueError("Provide 1-32 distinct unit IDs")
    if any(unit < 1 or unit > 247 for unit in units):
        raise ValueError("Unit IDs must be between 1 and 247")
    return units


def parse_optional_unit_ids(value: str | None) -> list[int] | None:
    """Parse explicit unit IDs, or return ``None`` to auto-discover units on the bus."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    return parse_unit_ids(cleaned)


async def async_battery_bridge_step(
    flow: EG4ConfigFlow, user_input: dict[str, Any] | None
) -> ConfigFlowResult:
    entry = flow.hass.config_entries.async_get_entry(flow.context.get("entry_id", ""))
    defaults = dict(entry.data) if entry is not None else {}
    if entry is None:
        if getattr(flow, "_pending_battery_host", None):
            defaults.setdefault(CONF_MODBUS_HOST, flow._pending_battery_host)
        if getattr(flow, "_pending_battery_port", None):
            defaults.setdefault(CONF_MODBUS_PORT, flow._pending_battery_port)
    if entry is not None and CONF_BATTERY_INTERVAL in entry.options:
        defaults[CONF_BATTERY_INTERVAL] = entry.options[CONF_BATTERY_INTERVAL]
    if entry is not None and CONF_BATTERY_TOPOLOGY_COMPLETE in entry.options:
        defaults[CONF_BATTERY_TOPOLOGY_COMPLETE] = entry.options[
            CONF_BATTERY_TOPOLOGY_COMPLETE
        ]
    errors: dict[str, str] = {}
    if user_input is not None:
        defaults.update(user_input)
        try:
            units = parse_optional_unit_ids(user_input.get(CONF_BATTERY_UNITS))
            host = str(user_input[CONF_MODBUS_HOST]).strip().lower().rstrip(".")
            if not host or not user_input.get("dedicated_bus"):
                raise ValueError("A dedicated bridge is required")
            bank_name = str(user_input.get(CONF_BATTERY_BANK_NAME, "")).strip()
            topology_complete = bool(
                user_input.get(CONF_BATTERY_TOPOLOGY_COMPLETE, False)
            )
            port = int(user_input.get(CONF_MODBUS_PORT, 502))
            interval = int(
                user_input.get(CONF_BATTERY_INTERVAL, DEFAULT_BATTERY_INTERVAL)
            )
            data: dict[str, Any] = {
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_BATTERY,
                CONF_MODBUS_HOST: host,
                CONF_MODBUS_PORT: port,
                CONF_BATTERY_UNITS: units if units is not None else [],
                CONF_BATTERY_INTERVAL: interval,
            }
            if bank_name:
                data[CONF_BATTERY_BANK_NAME] = bank_name
            if topology_complete:
                data[CONF_BATTERY_TOPOLOGY_COMPLETE] = True

            identity = f"battery_bus_{host}_{port}"
            if any(
                other.entry_id != (entry.entry_id if entry else None)
                and other.unique_id == identity
                for other in flow.hass.config_entries.async_entries(DOMAIN)
            ):
                return flow.async_abort(reason="already_configured")
            if entry is None:
                await flow.async_set_unique_id(identity)
                flow._abort_if_unique_id_configured()
            # Probe on new setup, endpoint change, or auto-discovery (units is None).
            if entry is None or identity != entry.unique_id or units is None:
                transport_kwargs: dict[str, Any] = {
                    "host": host,
                    "port": port,
                    "unit_ids": units,
                }
                if units is None:
                    transport_kwargs["max_units"] = _AUTO_DISCOVERY_MAX_UNITS
                bus = BatteryModbusTransport(**transport_kwargs)
                release = get_endpoint_bus_registry(
                    flow.hass
                ).reserve_external_endpoint(battery_endpoint(data))
                try:
                    await bus.connect()
                    batteries = await bus.read_all()
                    if not batteries:
                        errors["base"] = "battery_no_response"
                    elif units is None:
                        discovered = sorted(
                            {bat.battery_index + 1 for bat in batteries}
                        )
                        if not discovered:
                            errors["base"] = "battery_no_response"
                        else:
                            data[CONF_BATTERY_UNITS] = discovered
                finally:
                    await close_battery_bus(bus, release)
            if not errors:
                if entry is not None:
                    options = dict(entry.options)
                    options[CONF_BATTERY_INTERVAL] = interval
                    if CONF_BATTERY_TOPOLOGY_COMPLETE in user_input:
                        options[CONF_BATTERY_TOPOLOGY_COMPLETE] = topology_complete
                    return flow.async_update_reload_and_abort(
                        entry,
                        title=bank_name or entry.title,
                        unique_id=identity,
                        data_updates=data,
                        options=options,
                    )
                return flow.async_create_entry(
                    title=bank_name or "EG4 battery bridge", data=data
                )
        except AbortFlow:
            raise
        except (ValueError, TypeError):
            errors["base"] = "invalid_battery_units"
        except EndpointOwnerInUseError:
            errors["base"] = "endpoint_in_use"
        except Exception:
            errors["base"] = "battery_cannot_connect"
    unit_default = defaults.get(CONF_BATTERY_UNITS, "")
    if isinstance(unit_default, list):
        unit_default = ",".join(str(unit) for unit in unit_default)
    return flow.async_show_form(
        step_id="battery_bridge",
        data_schema=probatio.Schema(
            {
                probatio.Required(
                    CONF_MODBUS_HOST, default=defaults.get(CONF_MODBUS_HOST, "")
                ): str,
                probatio.Required(
                    CONF_MODBUS_PORT, default=defaults.get(CONF_MODBUS_PORT, 502)
                ): probatio.All(probatio.Coerce(int), probatio.Range(min=1, max=65535)),
                probatio.Optional(CONF_BATTERY_UNITS, default=unit_default): str,
                probatio.Optional(
                    CONF_BATTERY_BANK_NAME,
                    default=defaults.get(CONF_BATTERY_BANK_NAME, ""),
                ): str,
                probatio.Required(
                    CONF_BATTERY_INTERVAL,
                    default=defaults.get(
                        CONF_BATTERY_INTERVAL, DEFAULT_BATTERY_INTERVAL
                    ),
                ): probatio.All(probatio.Coerce(int), probatio.Range(min=10, max=3600)),
                probatio.Optional(
                    CONF_BATTERY_TOPOLOGY_COMPLETE,
                    default=bool(defaults.get(CONF_BATTERY_TOPOLOGY_COMPLETE, False)),
                ): bool,
                probatio.Required("dedicated_bus", default=False): bool,
            }
        ),
        errors=errors,
    )
