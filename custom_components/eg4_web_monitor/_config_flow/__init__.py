"""Unified config flow for EG4 Web Monitor integration.

Supports three connection modes (auto-derived from configured data):
- cloud: HTTP API only (username + plant_id, no local transports)
- local: Local transports only (1-N Modbus/Dongle devices, no cloud)
- hybrid: Both cloud API + local transports

Users don't pick a mode upfront. They start with either cloud credentials
or local devices, and can add the other at any time via reconfigure.

Directory Structure:
    config_flow/
    ├── __init__.py      # This file - unified EG4ConfigFlow class
    ├── discovery.py     # Device auto-discovery via Modbus/Dongle
    ├── schemas.py       # Voluptuous schema builders
    ├── helpers.py       # Utility functions (unique IDs, migration, etc.)
    └── options.py       # EG4OptionsFlow for interval configuration
"""

from __future__ import annotations

import logging
from copy import deepcopy
from ipaddress import ip_address
from typing import TYPE_CHECKING, Any

import probatio
from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers import aiohttp_client
from pylxpweb import LuxpowerClient
from pylxpweb.constants import DEVICE_TYPE_CODE_SNA_PRO_EU
from pylxpweb.exceptions import (
    LuxpowerAPIError,
    LuxpowerAuthError,
    LuxpowerConnectionError,
)
from pylxpweb.transports import (
    TransportError,
    TransportReadError,
    TransportTimeoutError,
)

from .discovery import (
    DiscoveredDevice,
    StandaloneBatteryDetectedError,
    build_device_config,
    detect_grid_type,
    discover_dongle_device,
    discover_modbus_device,
    discover_serial_device,
    read_serial_at_address,
)
from .helpers import (
    build_unique_id,
    cloud_unique_id_from_data,
    config_entry_device_serials,
    correct_stored_inverter_families,
    find_config_entry_identity_conflicts,
    find_plant_by_id,
    find_serial_conflict,
    format_entry_title,
    get_ha_timezone,
    https_server_address,
    migrate_legacy_entry,
    timezone_observes_dst,
)
from ..model_selection import selections, with_selections
from .options import EG4OptionsFlow
from .schemas import (
    build_dongle_schema,
    build_grid_type_schema,
    build_http_credentials_schema,
    build_http_reconfigure_schema,
    build_modbus_schema,
    build_network_scan_schema,
    build_plant_selection_schema,
    build_reauth_schema,
    build_serial_manual_entry_schema,
    build_serial_schema,
)
from .serial_ports import build_port_selector_options, list_serial_ports
from ..cloud_session import async_close_client_session
from ..endpoint_bus import EndpointOwnerInUseError, get_endpoint_bus_registry
from ..const import (
    BRAND_NAME,
    CLOUD_BRAND_NAMES,
    CONF_BASE_URL,
    CONF_CONNECTION_TYPE,
    CONF_CLOUD_DEVICE_SERIALS,
    CONF_DATA_VALIDATION,
    CONF_DONGLE_HOST,
    CONF_DONGLE_PORT,
    CONF_DONGLE_SERIAL,
    CONF_DST_SYNC,
    CONF_GRID_TYPE,
    CONF_INVERTER_SERIAL,
    CONF_LOCAL_TRANSPORTS,
    CONF_MODBUS_HOST,
    CONF_MODBUS_PORT,
    CONF_MODBUS_UNIT_ID,
    CONF_PLANT_ID,
    CONF_PLANT_NAME,
    CONF_SERIAL_BAUDRATE,
    CONF_SERIAL_PARITY,
    CONF_SERIAL_PORT,
    CONF_SERIAL_STOPBITS,
    CONF_VERIFY_SSL,
    CONNECTION_TYPE_HTTP,
    CONNECTION_TYPE_HYBRID,
    CONNECTION_TYPE_LOCAL,
    DEFAULT_BASE_URL,
    DEFAULT_DONGLE_PORT,
    DEFAULT_MODBUS_PORT,
    DEFAULT_MODBUS_UNIT_ID,
    DEFAULT_SERIAL_BAUDRATE,
    DEFAULT_SERIAL_PARITY,
    DEFAULT_SERIAL_STOPBITS,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigFlowResult
    from pylxpweb.scanner import ScanResult

_LOGGER = logging.getLogger(__name__)


def _derive_connection_type(has_cloud: bool, has_local: bool) -> str:
    """Derive connection type from what's configured."""
    if has_cloud and has_local:
        return CONNECTION_TYPE_HYBRID
    if has_cloud:
        return CONNECTION_TYPE_HTTP
    return CONNECTION_TYPE_LOCAL


# =============================================================================
# CONFIG FLOW
# =============================================================================


class EG4ConfigFlow(
    config_entries.ConfigFlow,
    domain=DOMAIN,
):
    """Unified config flow for EG4 Web Monitor.

    Replaces the previous 12-mixin architecture with a single class.
    Connection type is derived from configured data, not chosen upfront.
    """

    VERSION = 3
    MINOR_VERSION = 2

    def __init__(self) -> None:
        """Initialize flow state."""
        # Cloud state
        self._username: str | None = None
        self._password: str | None = None
        self._base_url: str = DEFAULT_BASE_URL
        self._verify_ssl: bool = DEFAULT_VERIFY_SSL
        self._dst_sync: bool = True
        self._plant_id: str | None = None
        self._plant_name: str | None = None
        self._plants: list[dict[str, Any]] | None = None
        self._cloud_serials_by_plant: dict[str, set[str]] = {}
        self._hybrid_target_id: str | None = None
        self._hybrid_target_data: dict[str, Any] | None = None

        # Local device state
        self._local_transports: list[dict[str, Any]] = []
        self._phase_serial = ""
        self._pending_device: DiscoveredDevice | None = None
        self._pending_transport_type: str | None = None
        self._pending_host: str | None = None
        self._pending_port: int | None = None
        self._pending_unit_id: int | None = None
        self._pending_dongle_serial: str | None = None

        # Serial device state
        self._pending_serial_port: str | None = None
        self._pending_serial_baudrate: int | None = None
        self._pending_serial_parity: str | None = None
        self._pending_serial_stopbits: int | None = None

        # Network scan state
        self._scan_ip_range: str | None = None
        self._scan_ports: list[int] = [502, 8000]
        self._scan_timeout: float = 0.5
        self._scan_results: list[ScanResult] = []
        self._scan_context: str = "onboard"  # "onboard" or "reconfigure"

        # Pre-fill host/port if inverter Modbus discovery detects a standalone battery
        self._pending_battery_host: str | None = None
        self._pending_battery_port: int | None = None

        # Reconfigure context flag: when True, device confirmation returns
        # to reconfigure_devices instead of the onboarding menu
        self._reconfigure_after_device: bool = False

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> EG4OptionsFlow:
        """Get the options flow for this handler."""
        return EG4OptionsFlow()

    # =========================================================================
    # PROPERTIES
    # =========================================================================

    @property
    def _has_cloud(self) -> bool:
        """Check if cloud credentials are configured."""
        return bool(self._username and self._plant_id)

    @property
    def _has_local(self) -> bool:
        """Check if local transports are configured."""
        return bool(self._local_transports)

    @property
    def _all_serials(self) -> set[str]:
        """Get all configured serial numbers."""
        return {t["serial"] for t in self._local_transports if t.get("serial")}

    def _has_duplicate_transport(self, host: str, port: int) -> bool:
        """Check if a transport with this host:port already exists."""
        return any(
            t.get("host") == host and t.get("port") == port
            for t in self._local_transports
        )

    def _has_duplicate_local_serial(self, serial: str) -> bool:
        """Check if an inverter with this serial is already in local transports."""
        return serial in self._all_serials

    @property
    def _is_reconfigure_flow(self) -> bool:
        """Return True when this flow edits an existing entry.

        Derived from the flow source rather than per-step flags, so a shared
        step reached from reconfigure can never fall through to the
        new-setup Finish Setup path, which would hit the station identity
        abort (#725).
        """
        return self.source == config_entries.SOURCE_RECONFIGURE

    @property
    def _include_ignored_entries(self) -> bool:
        """Whether ignored entries own an identity for this flow.

        Mirrors Home Assistant's ``_abort_if_unique_id_configured``: a
        user-started setup may configure over an ignored entry, which Home
        Assistant then replaces. Pointing that user at the ignored entry's
        Reconfigure would be a dead end.
        """
        return self.source != config_entries.SOURCE_USER

    def _existing_station_abort(self) -> ConfigFlowResult | None:
        """Abort early when the chosen cloud station already has an entry.

        New setup cannot add devices to an existing installation; that is
        Reconfigure -> Manage Local Devices on the owning entry. Name that entry
        so the user knows where to go (#725). Ownership itself is unchanged:
        the same canonical account+plant identity check runs again in
        ``_create_entry`` before any entry is written.
        """
        if not self._has_cloud:
            return None
        unique_id = build_unique_id(
            "http", username=self._username, plant_id=self._plant_id
        )
        conflicts = find_config_entry_identity_conflicts(
            self.hass,
            unique_id,
            cloud_unique_id=unique_id,
            include_ignored=self._include_ignored_entries,
        )
        if not conflicts:
            return None
        return self.async_abort(
            reason="station_already_configured",
            description_placeholders={"entry_title": conflicts[0].title},
        )

    # =========================================================================
    # ONBOARDING: Entry point
    # =========================================================================

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Initial step - cloud-first menu with local-only skip option."""
        return self.async_show_menu(
            step_id="user",
            menu_options=["cloud_credentials", "local_device_type", "battery_bridge"],
            description_placeholders={"brand_name": BRAND_NAME},
        )

    # =========================================================================
    # ONBOARDING: Cloud-first path
    # =========================================================================

    async def async_step_battery_bridge(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure a dedicated read-only battery bridge."""
        from .battery import async_battery_bridge_step

        return await async_battery_bridge_step(self, user_input)

    async def async_step_cloud_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Collect cloud API credentials."""
        errors: dict[str, str] = {}

        if user_input is not None:
            errors = await self._submit_cloud_input(user_input)

            if not errors:
                assert self._plants is not None
                if len(self._plants) == 1:
                    self._plant_id = self._plants[0]["plantId"]
                    self._plant_name = self._plants[0]["name"]
                    if abort := self._existing_station_abort():
                        return abort
                    return await self.async_step_cloud_add_local()
                return await self.async_step_cloud_station()

        dst_default = timezone_observes_dst(get_ha_timezone(self.hass))
        return self.async_show_form(
            step_id="cloud_credentials",
            data_schema=build_http_credentials_schema(dst_sync_default=dst_default),
            errors=errors,
            description_placeholders={"brand_name": CLOUD_BRAND_NAMES},
        )

    async def async_step_cloud_station(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Select station/plant."""
        if user_input is not None:
            self._plant_id = user_input[CONF_PLANT_ID]
            plant = find_plant_by_id(self._plants, self._plant_id)
            self._plant_name = plant["name"] if plant else self._plant_id
            if abort := self._existing_station_abort():
                return abort
            return await self.async_step_cloud_add_local()

        assert self._plants is not None
        return self.async_show_form(
            step_id="cloud_station",
            data_schema=build_plant_selection_schema(self._plants),
        )

    async def async_step_cloud_add_local(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask whether to add local devices."""
        return self.async_show_menu(
            step_id="cloud_add_local",
            menu_options=["local_device_type", "cloud_finish"],
            description_placeholders={"brand_name": BRAND_NAME},
        )

    async def async_step_cloud_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Create cloud-only entry."""
        return await self._create_entry()

    # =========================================================================
    # ONBOARDING: Local device loop (shared by cloud-first and local-first)
    # =========================================================================

    async def async_step_local_device_type(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Select local transport type (Modbus, Serial, Dongle, Scan, or Batteries Only)."""
        menu_options = [
            "network_scan_config",
            "local_modbus",
            "local_serial",
            "local_dongle",
        ]
        if (
            not self._has_cloud
            and not self._has_local
            and not self._is_reconfigure_flow
        ):
            menu_options.append("battery_bridge")
        return self.async_show_menu(
            step_id="local_device_type",
            menu_options=menu_options,
        )

    # =========================================================================
    # NETWORK SCAN STEPS (shared by onboarding and reconfigure)
    # =========================================================================

    async def _get_default_ip_range(self) -> str:
        """Auto-detect default IP range from HA network adapters."""
        from ipaddress import ip_network

        from homeassistant.components import network

        try:
            adapters = await network.async_get_adapters(self.hass)
            for adapter in adapters:
                if not adapter.get("enabled", False):
                    continue
                for ip_info in adapter.get("ipv4", []):
                    ip_addr = ip_info.get("address", "")
                    prefix = ip_info.get("network_prefix", 24)
                    if ip_addr.startswith("169.254."):
                        continue
                    net = ip_network(f"{ip_addr}/{prefix}", strict=False)
                    return str(net)
        except Exception as err:
            _LOGGER.warning("Failed to detect network adapters: %s", err)

        return "192.168.1.0/24"

    async def async_step_network_scan_config(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure network scan parameters."""
        errors: dict[str, str] = {}

        if user_input is not None:
            ip_range = user_input.get("ip_range", "192.168.1.0/24")
            scan_modbus = user_input.get("scan_modbus", True)
            scan_dongle = user_input.get("scan_dongle", True)

            # Validate IP range
            try:
                from pylxpweb.scanner import parse_ip_range

                hosts = parse_ip_range(ip_range)
                if not hosts:
                    errors["ip_range"] = "invalid_ip_range"
            except ValueError:
                errors["ip_range"] = "invalid_ip_range"

            if not errors:
                ports = [
                    p
                    for p, enabled in ((502, scan_modbus), (8000, scan_dongle))
                    if enabled
                ]
                if not ports:
                    errors["base"] = "no_scan_type_selected"
                else:
                    self._scan_ip_range = ip_range
                    self._scan_ports = ports
                    self._scan_timeout = user_input.get("timeout", 0.5)
                    return await self.async_step_network_scan_progress()

        default_range = await self._get_default_ip_range()
        return self.async_show_form(
            step_id="network_scan_config",
            data_schema=build_network_scan_schema(default_ip_range=default_range),
            errors=errors,
            description_placeholders={"brand_name": BRAND_NAME},
        )

    async def async_step_network_scan_progress(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Execute network scan in background and show progress spinner."""
        if not self.async_get_progress_task():
            return self.async_show_progress(
                step_id="network_scan_progress",
                progress_action="network_scan",
                progress_task=self.hass.async_create_task(
                    self._run_scan(), "eg4_network_scan"
                ),
            )

        return self.async_show_progress_done(
            next_step_id=(
                "network_scan_results" if self._scan_results else "network_scan_empty"
            ),
        )

    async def _run_scan(self) -> None:
        """Background task: run the network scanner."""
        try:
            from pylxpweb.scanner import NetworkScanner, ScanConfig

            config = ScanConfig(
                ip_range=self._scan_ip_range or "192.168.1.0/24",
                ports=self._scan_ports,
                timeout=self._scan_timeout,
                concurrency=50,
                verify_modbus=True,
                lookup_mac=8000 in self._scan_ports,
            )

            scanner = NetworkScanner(config)
            results: list[ScanResult] = []
            async for result in scanner.scan():
                results.append(result)

            self._scan_results = results
        except Exception:
            _LOGGER.exception("Network scan failed")
            self._scan_results = []

    async def async_step_network_scan_results(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show scan results and let user select a device."""
        if user_input is not None:
            selected_ip = user_input.get("device", "")

            device = next(
                (d for d in self._scan_results if d.ip == selected_ip),
                None,
            )
            if device is None:
                return self.async_abort(reason="device_not_found")

            if device.port == 502:
                # Pre-fill Modbus form — go to the appropriate step
                prefilled = {
                    CONF_MODBUS_HOST: device.ip,
                    CONF_MODBUS_PORT: device.port,
                    CONF_MODBUS_UNIT_ID: DEFAULT_MODBUS_UNIT_ID,
                }
                if self._scan_context == "reconfigure" or self._is_reconfigure_flow:
                    return await self.async_step_reconfigure_add_modbus(prefilled)
                return await self.async_step_local_modbus(prefilled)

            # Dongle candidate — pre-fill IP only, user enters serials
            prefilled = {
                CONF_DONGLE_HOST: device.ip,
                CONF_DONGLE_PORT: device.port,
            }
            if self._scan_context == "reconfigure" or self._is_reconfigure_flow:
                return await self.async_step_reconfigure_add_dongle(prefilled)
            return await self.async_step_local_dongle(prefilled)

        if not self._scan_results:
            return self._show_scan_empty_menu()

        # Build device options for selection
        device_options: dict[str, str] = {}
        for dev in self._scan_results:
            device_options[dev.ip] = dev.display_label

        return self.async_show_form(
            step_id="network_scan_results",
            data_schema=probatio.Schema(
                {probatio.Required("device"): probatio.In(device_options)}
            ),
            description_placeholders={
                "device_count": str(len(self._scan_results)),
                "scanned_range": self._scan_ip_range or "",
            },
        )

    async def async_step_network_scan_empty(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle empty scan — redirect to manual entry menu."""
        return self._show_scan_empty_menu()

    def _show_scan_empty_menu(self) -> ConfigFlowResult:
        """Show manual entry menu after empty scan results.

        Reconfigure must stay on its own add steps: the onboarding steps end at
        the new-setup "Device added" menu, whose Finish Setup tries to create a
        second entry for this station and aborts (#725).
        """
        if self._scan_context == "reconfigure" or self._is_reconfigure_flow:
            menu_options = ["reconfigure_add_modbus", "reconfigure_add_dongle"]
        else:
            menu_options = ["local_modbus", "local_dongle"]
            if not self._has_cloud and not self._has_local:
                menu_options.append("battery_bridge")
        return self.async_show_menu(
            step_id="network_scan_empty",
            menu_options=menu_options,
            description_placeholders={
                "brand_name": BRAND_NAME,
                "scanned_range": self._scan_ip_range or "",
            },
        )

    async def async_step_local_modbus(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure Modbus TCP connection."""
        if self._is_reconfigure_flow:
            # Keep reconfigure's ownership checks and return path (#725).
            return await self.async_step_reconfigure_add_modbus(user_input)
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_MODBUS_HOST]
            port = user_input.get(CONF_MODBUS_PORT, DEFAULT_MODBUS_PORT)
            unit_id = user_input.get(CONF_MODBUS_UNIT_ID, DEFAULT_MODBUS_UNIT_ID)

            if self._has_duplicate_transport(host, port):
                errors["base"] = "duplicate_transport"

            if not errors:
                try:
                    device = await discover_modbus_device(
                        host,
                        port,
                        unit_id,
                        endpoint_bus_registry=get_endpoint_bus_registry(self.hass),
                    )
                except StandaloneBatteryDetectedError:
                    self._pending_battery_host = host
                    self._pending_battery_port = port
                    errors["base"] = "standalone_battery_not_supported"
                except (TimeoutError, TransportTimeoutError):
                    errors["base"] = "modbus_timeout"
                except EndpointOwnerInUseError:
                    errors["base"] = "endpoint_in_use"
                except TransportReadError as err:
                    # The gateway accepted TCP but no valid reply came back for
                    # this unit ID; IP/port advice would be misleading (#719).
                    _LOGGER.warning(
                        "Modbus gateway %s:%s connected but unit ID %s returned no "
                        "valid response: %s",
                        host,
                        port,
                        unit_id,
                        err,
                    )
                    errors["base"] = "modbus_no_response"
                except (OSError, TransportError) as err:
                    _LOGGER.warning("Modbus discovery failed: %s", err)
                    errors["base"] = "modbus_connection_failed"
                except Exception:
                    _LOGGER.exception("Unexpected Modbus discovery error")
                    errors["base"] = "unknown"

            if not errors:
                if self._has_duplicate_local_serial(device.serial):
                    errors["base"] = "duplicate_serial"

            if not errors:
                conflict = find_serial_conflict(
                    self.hass,
                    {device.serial} | self._all_serials,
                )
                if conflict and device.serial == conflict[0]:
                    errors["base"] = "duplicate_serial"

                if not errors:
                    self._pending_device = device
                    self._pending_transport_type = "modbus_tcp"
                    self._pending_host = host
                    self._pending_port = port
                    self._pending_unit_id = unit_id
                    return await self.async_step_local_device_confirmed()

        return self.async_show_form(
            step_id="local_modbus",
            data_schema=build_modbus_schema(),
            errors=errors,
            description_placeholders={"brand_name": BRAND_NAME},
        )

    async def async_step_local_dongle(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure WiFi Dongle connection."""
        if self._is_reconfigure_flow:
            # Keep reconfigure's ownership checks and return path (#725).
            return await self.async_step_reconfigure_add_dongle(user_input)
        errors: dict[str, str] = {}

        if user_input is not None:
            # When called from network scan, user_input has host/port only.
            # Show the form pre-filled so the user can enter serials.
            if CONF_DONGLE_SERIAL not in user_input:
                return self.async_show_form(
                    step_id="local_dongle",
                    data_schema=build_dongle_schema(defaults=user_input),
                    errors=errors,
                    description_placeholders={"brand_name": BRAND_NAME},
                )

            host = user_input[CONF_DONGLE_HOST]
            port = user_input.get(CONF_DONGLE_PORT, DEFAULT_DONGLE_PORT)
            dongle_serial = user_input[CONF_DONGLE_SERIAL]
            inverter_serial = user_input[CONF_INVERTER_SERIAL]

            if self._has_duplicate_transport(host, port):
                errors["base"] = "duplicate_transport"

            if not errors:
                try:
                    device = await discover_dongle_device(
                        host,
                        dongle_serial,
                        inverter_serial,
                        port,
                        endpoint_bus_registry=get_endpoint_bus_registry(self.hass),
                    )
                except (TimeoutError, TransportTimeoutError):
                    errors["base"] = "dongle_timeout"
                except EndpointOwnerInUseError:
                    errors["base"] = "endpoint_in_use"
                except (OSError, TransportError) as err:
                    _LOGGER.warning("Dongle discovery failed: %s", err)
                    errors["base"] = "dongle_connection_failed"
                except Exception:
                    _LOGGER.exception("Unexpected dongle discovery error")
                    errors["base"] = "unknown"

            if not errors:
                if self._has_duplicate_local_serial(device.serial):
                    errors["base"] = "duplicate_serial"

            if not errors:
                conflict = find_serial_conflict(
                    self.hass,
                    {device.serial} | self._all_serials,
                )
                if conflict and device.serial == conflict[0]:
                    errors["base"] = "duplicate_serial"

                if not errors:
                    self._pending_device = device
                    self._pending_transport_type = "wifi_dongle"
                    self._pending_host = host
                    self._pending_port = port
                    self._pending_dongle_serial = dongle_serial
                    return await self.async_step_local_device_confirmed()

        return self.async_show_form(
            step_id="local_dongle",
            data_schema=build_dongle_schema(),
            errors=errors,
            description_placeholders={"brand_name": BRAND_NAME},
        )

    async def async_step_local_serial(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure Modbus Serial (USB/RS485) connection."""
        if self._is_reconfigure_flow:
            # Keep reconfigure's ownership checks and return path (#725).
            return await self.async_step_reconfigure_add_serial(user_input)
        errors: dict[str, str] = {}

        if user_input is not None:
            serial_port = user_input.get(CONF_SERIAL_PORT, "")

            # Check if user selected "manual_entry" option
            if serial_port == "manual_entry":
                return await self.async_step_local_serial_manual()

            baudrate = user_input.get(CONF_SERIAL_BAUDRATE, DEFAULT_SERIAL_BAUDRATE)
            parity = user_input.get(CONF_SERIAL_PARITY, DEFAULT_SERIAL_PARITY)
            stopbits = user_input.get(CONF_SERIAL_STOPBITS, DEFAULT_SERIAL_STOPBITS)
            unit_id = user_input.get(CONF_MODBUS_UNIT_ID, DEFAULT_MODBUS_UNIT_ID)

            device, errors = await self._discover_serial_device_with_errors(
                serial_port, baudrate, parity, stopbits, unit_id
            )

            if device is not None:
                self._pending_device = device
                self._pending_transport_type = "modbus_serial"
                self._pending_serial_port = serial_port
                self._pending_serial_baudrate = baudrate
                self._pending_serial_parity = parity
                self._pending_serial_stopbits = stopbits
                self._pending_unit_id = unit_id
                return await self.async_step_local_device_confirmed()

        # Detect available serial ports
        ports = await list_serial_ports(self.hass)
        port_options = build_port_selector_options(ports) if ports else None

        return self.async_show_form(
            step_id="local_serial",
            data_schema=build_serial_schema(port_options=port_options),
            errors=errors,
            description_placeholders={"brand_name": BRAND_NAME},
        )

    async def async_step_local_serial_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manual serial port entry when user selects 'Enter manually...'."""
        if self._is_reconfigure_flow:
            return await self.async_step_reconfigure_add_serial_manual(user_input)
        if user_input is not None:
            serial_port = user_input.get(CONF_SERIAL_PORT, "")
            return await self.async_step_local_serial(
                {
                    CONF_SERIAL_PORT: serial_port,
                    CONF_SERIAL_BAUDRATE: DEFAULT_SERIAL_BAUDRATE,
                    CONF_SERIAL_PARITY: DEFAULT_SERIAL_PARITY,
                    CONF_SERIAL_STOPBITS: DEFAULT_SERIAL_STOPBITS,
                    CONF_MODBUS_UNIT_ID: DEFAULT_MODBUS_UNIT_ID,
                }
            )

        return self.async_show_form(
            step_id="local_serial_manual",
            data_schema=build_serial_manual_entry_schema(),
            description_placeholders={"brand_name": BRAND_NAME},
        )

    async def async_step_local_device_confirmed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show discovered device info and collect grid type selection.

        For GridBOSS devices, skip the grid type form and go straight to
        the device-added menu (GridBOSS doesn't have phase-specific sensors).
        For inverters, show a form with auto-detected grid type pre-selected.
        """
        assert self._pending_device is not None
        device = self._pending_device

        # GridBOSS devices skip grid type selection
        if device.is_gridboss:
            return await self._build_and_store_device_config(grid_type=None)

        if user_input is not None:
            grid_type = user_input.get(CONF_GRID_TYPE)
            return await self._build_and_store_device_config(grid_type=grid_type)

        # Auto-detect best default grid type by corroborating HA location
        # (country/timezone, including mixed-voltage regions like Brazil)
        # with live AC voltage/frequency registers from the inverter.
        from ..grid_inference import infer_grid_from_hass

        base_default = detect_grid_type(device)
        inferred = infer_grid_from_hass(
            self.hass,
            device=device,
            device_default=base_default,
        )
        default_grid_type = (
            inferred.grid_type.value
            if inferred.grid_type.value != "unknown"
            else base_default
        )

        return self.async_show_form(
            step_id="local_device_confirmed",
            data_schema=build_grid_type_schema(default_grid_type=default_grid_type),
            description_placeholders={
                "device_type": "Inverter",
                "device_model": device.model,
                "device_serial": device.serial,
                "device_family": device.family,
                "device_firmware": device.firmware_version,
                "device_pv_power": str(int(device.pv_power)),
                "device_battery_soc": str(device.battery_soc),
            },
        )

    async def _build_and_store_device_config(
        self, grid_type: str | None
    ) -> ConfigFlowResult:
        """Build device config from pending state, store it, and show next step.

        After storing the config, routes to either the onboarding menu
        (local_device_added) or back to the reconfigure device list,
        depending on the _reconfigure_after_device flag.
        """
        assert self._pending_device is not None

        config = build_device_config(
            discovered=self._pending_device,
            transport_type=self._pending_transport_type or "modbus_tcp",
            host=self._pending_host,
            port=self._pending_port,
            dongle_serial=self._pending_dongle_serial,
            unit_id=self._pending_unit_id,
            serial_port=self._pending_serial_port,
            serial_baudrate=self._pending_serial_baudrate,
            serial_parity=self._pending_serial_parity,
            serial_stopbits=self._pending_serial_stopbits,
            grid_type=grid_type,
        )
        self._local_transports.append(config)

        is_reconfigure = self._reconfigure_after_device or self._is_reconfigure_flow
        self._clear_pending_state()

        if is_reconfigure:
            return await self.async_step_reconfigure_devices()

        return self._show_device_added_menu()

    def _show_device_added_menu(self) -> ConfigFlowResult:
        """Show the post-device-added menu with next step options."""
        menu_options = ["local_device_type", "local_finish"]
        if not self._has_cloud:
            menu_options = ["local_device_type", "local_add_cloud", "local_finish"]

        return self.async_show_menu(
            step_id="local_device_added",
            menu_options=menu_options,
            description_placeholders={
                "device_count": str(len(self._local_transports)),
            },
        )

    async def async_step_local_device_added(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle menu selection after device was added.

        This step is needed because HA menu steps require an async_step_* handler.
        The menu itself is shown by _show_device_added_menu().
        """
        return self._show_device_added_menu()

    async def async_step_local_add_cloud(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Redirect to cloud credentials from local-first flow."""
        return await self.async_step_cloud_credentials(user_input)

    async def async_step_local_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Finish local setup - ask for installation name if no cloud."""
        if self._has_cloud:
            return await self._create_entry()

        if user_input is not None:
            station_name = user_input.get("station_name", "").strip()
            if not station_name:
                first = self._local_transports[0]
                station_name = (
                    f"{first.get('model', 'Device')} {first.get('serial', '')}"
                )
            self._plant_name = station_name
            return await self._create_entry()

        return self.async_show_form(
            step_id="local_finish",
            data_schema=probatio.Schema(
                {probatio.Optional("station_name", default=""): str}
            ),
            description_placeholders={
                "device_summary": ", ".join(
                    f"{t.get('model', '?')} ({t.get('serial', '?')})"
                    for t in self._local_transports
                ),
            },
        )

    # =========================================================================
    # REAUTHENTICATION
    # =========================================================================

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Handle reauthentication trigger."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm new password for reauthentication."""
        errors: dict[str, str] = {}

        entry = self.hass.config_entries.async_get_entry(
            self.context.get("entry_id", "")
        )
        if entry is None:
            return self.async_abort(reason="entry_not_found")

        if user_input is not None:
            self._username = entry.data.get(CONF_USERNAME)
            self._password = user_input[CONF_PASSWORD]
            self._base_url = entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL)
            self._verify_ssl = entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)

            try:
                await self._test_cloud_credentials()
            except LuxpowerAuthError:
                errors["base"] = "invalid_auth"
            except Exception:
                errors["base"] = "unknown"

            if not errors:
                new_data = {**entry.data, CONF_PASSWORD: self._password}
                self.hass.config_entries.async_update_entry(entry, data=new_data)
                await self.hass.config_entries.async_reload(entry.entry_id)
                return self.async_abort(
                    reason="reauth_successful",
                    description_placeholders={"brand_name": CLOUD_BRAND_NAMES},
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=build_reauth_schema(),
            errors=errors,
            description_placeholders={
                "brand_name": CLOUD_BRAND_NAMES,
                "server": entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
            },
        )

    # =========================================================================
    # RECONFIGURE: Entry point
    # =========================================================================

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Reconfigure entry point - load state and show menu."""
        entry = self.hass.config_entries.async_get_entry(
            self.context.get("entry_id", "")
        )
        if entry is None:
            return self.async_abort(reason="entry_not_found")

        if entry.data.get(CONF_CONNECTION_TYPE) == "battery_bus":
            return await self.async_step_battery_bridge(user_input)

        # Auto-migrate legacy entries (modbus/dongle -> local)
        connection_type = entry.data.get(CONF_CONNECTION_TYPE, CONNECTION_TYPE_HTTP)
        if connection_type in ("modbus", "dongle"):
            migrated = migrate_legacy_entry(dict(entry.data))
            self.hass.config_entries.async_update_entry(entry, data=migrated)
            _LOGGER.info("Migrated legacy %s entry to unified format", connection_type)

        # Load current state from entry
        self._username = entry.data.get(CONF_USERNAME)
        self._password = entry.data.get(CONF_PASSWORD)
        self._base_url = entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL)
        self._verify_ssl = entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)
        self._dst_sync = entry.data.get(CONF_DST_SYNC, True)
        # library_debug now in options flow, not loaded here
        # Entries created before the #275 fix may store the plant id as int
        # (single-station auto-select path); normalize to str before deriving
        # the canonical account+plant identity on update.
        plant_id = entry.data.get(CONF_PLANT_ID)
        self._plant_id = str(plant_id) if plant_id is not None else None
        self._plant_name = entry.data.get(CONF_PLANT_NAME)
        self._local_transports = list(entry.data.get(CONF_LOCAL_TRANSPORTS, []))
        if self._plant_id and CONF_CLOUD_DEVICE_SERIALS in entry.data:
            self._cloud_serials_by_plant[self._plant_id] = set(
                entry.data[CONF_CLOUD_DEVICE_SERIALS]
            )

        return await self.async_step_reconfigure_menu()

    async def async_step_reconfigure_menu(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show reconfigure options menu."""
        menu_options: list[str] = []

        if self._has_cloud:
            menu_options.append("reconfigure_cloud_update")
            if self._has_local:
                menu_options.append("reconfigure_cloud_remove")
        else:
            menu_options.append("reconfigure_cloud_add")

        menu_options.append("reconfigure_devices")
        if self._address_options():
            menu_options.append("reconfigure_address")
        if self._phase_devices():
            menu_options.append("reconfigure_phase")

        return self.async_show_menu(
            step_id="reconfigure_menu",
            menu_options=menu_options,
            description_placeholders={
                "brand_name": BRAND_NAME,
                "entry_title": self._plant_name or "Local Installation",
            },
        )

    # =========================================================================
    # RECONFIGURE: Cloud credential management
    # =========================================================================

    async def async_step_reconfigure_cloud_update(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Update existing cloud credentials."""
        errors: dict[str, str] = {}

        if user_input is not None:
            errors = await self._submit_cloud_input(user_input)

            if not errors:
                return self._update_entry()

        return self.async_show_form(
            step_id="reconfigure_cloud_update",
            data_schema=build_http_reconfigure_schema(
                current_username=self._username,
                current_base_url=self._base_url,
                current_verify_ssl=self._verify_ssl,
                current_dst_sync=self._dst_sync,
            ),
            errors=errors,
            description_placeholders={"brand_name": CLOUD_BRAND_NAMES},
        )

    async def async_step_reconfigure_cloud_add(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add cloud credentials to a local-only entry."""
        errors: dict[str, str] = {}

        if user_input is not None:
            errors = await self._submit_cloud_input(user_input)

            if not errors:
                assert self._plants is not None
                if len(self._plants) == 1:
                    self._plant_id = self._plants[0]["plantId"]
                    self._plant_name = self._plants[0]["name"]
                    return self._update_entry()
                return await self.async_step_reconfigure_cloud_station()

        dst_default = timezone_observes_dst(get_ha_timezone(self.hass))
        return self.async_show_form(
            step_id="reconfigure_cloud_add",
            data_schema=build_http_credentials_schema(dst_sync_default=dst_default),
            errors=errors,
            description_placeholders={"brand_name": CLOUD_BRAND_NAMES},
        )

    async def async_step_reconfigure_cloud_station(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Select station during reconfigure cloud change."""
        errors: dict[str, str] = {}

        if user_input is not None:
            self._plant_id = user_input[CONF_PLANT_ID]
            plant = find_plant_by_id(self._plants, self._plant_id)
            self._plant_name = plant["name"] if plant else self._plant_id
            return self._update_entry()

        # Fetch stations list if not already loaded
        if self._plants is None:
            errors = await self._validate_cloud_credentials()
            if errors:
                return self.async_abort(reason="invalid_auth")

        assert self._plants is not None
        return self.async_show_form(
            step_id="reconfigure_cloud_station",
            data_schema=build_plant_selection_schema(
                self._plants, current=self._plant_id
            ),
            errors=errors,
        )

    async def async_step_reconfigure_cloud_remove(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Remove cloud credentials (hybrid -> local)."""
        if user_input is not None:
            self._username = None
            self._password = None
            self._base_url = DEFAULT_BASE_URL
            self._verify_ssl = DEFAULT_VERIFY_SSL
            self._plant_id = None
            self._plant_name = self._plant_name or "Local"
            self._dst_sync = False
            return self._update_entry()

        return self.async_show_form(
            step_id="reconfigure_cloud_remove",
            data_schema=probatio.Schema({}),
            description_placeholders={"brand_name": BRAND_NAME},
        )

    # =========================================================================
    # RECONFIGURE: Device management
    # =========================================================================

    def _address_options(self) -> dict[str, str]:
        """Offer only network devices with the identifiers needed to reconnect."""
        return {
            device["serial"]: f"{device['serial']} - {device['host']}"
            for device in self._local_transports
            if device.get("serial")
            and device.get("host")
            and (
                device.get("transport_type") == "modbus_tcp"
                or (
                    device.get("transport_type") == "wifi_dongle"
                    and device.get("dongle_serial")
                )
            )
        }

    def _address_form(self, errors: dict[str, str] | None = None) -> ConfigFlowResult:
        return self.async_show_form(
            step_id="reconfigure_address",
            data_schema=probatio.Schema(
                {
                    probatio.Required("device"): probatio.In(self._address_options()),
                    probatio.Required("host"): str,
                }
            ),
            errors=errors or {},
        )

    async def async_step_reconfigure_address(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change only the IP of an existing network device after serial verification."""
        if user_input is None:
            return self._address_form()
        serial = user_input["device"]
        device = next(
            item for item in self._local_transports if item.get("serial") == serial
        )
        dongle = device["transport_type"] == "wifi_dongle"
        port = device.get(
            "port", DEFAULT_DONGLE_PORT if dongle else DEFAULT_MODBUS_PORT
        )
        try:
            address = ip_address(user_input["host"].strip())
        except ValueError:
            return self._address_form({"host": "invalid_ip_address"})
        if address.is_unspecified or address.is_multicast or address.is_loopback:
            return self._address_form({"host": "invalid_ip_address"})
        host = str(address)
        if self._has_duplicate_transport(host, port):
            return self._address_form({"base": "duplicate_transport"})
        try:
            actual = await read_serial_at_address(
                device, host, get_endpoint_bus_registry(self.hass)
            )
        except EndpointOwnerInUseError:
            return self._address_form({"base": "endpoint_in_use"})
        except (TimeoutError, TransportTimeoutError):
            return self._address_form(
                {"base": "dongle_timeout" if dongle else "modbus_timeout"}
            )
        except (OSError, TransportError):
            return self._address_form(
                {
                    "base": "dongle_connection_failed"
                    if dongle
                    else "modbus_connection_failed"
                }
            )
        except Exception:
            _LOGGER.exception("Unexpected error verifying replacement address")
            return self._address_form({"base": "unknown"})
        if actual != serial:
            return self._address_form({"base": "serial_mismatch"})

        entry = self.hass.config_entries.async_get_entry(
            self.context.get("entry_id", "")
        )
        if entry is None:
            return self.async_abort(reason="entry_not_found")
        if entry.data.get(CONF_LOCAL_TRANSPORTS) != self._local_transports:
            return await self.async_step_reconfigure()
        updated = [
            {**item, "host": host} if item is device else item
            for item in self._local_transports
        ]
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_LOCAL_TRANSPORTS: updated}
        )
        return self.async_abort(
            reason="reconfigure_successful",
            description_placeholders={"brand_name": BRAND_NAME},
        )

    def _phase_devices(self) -> dict[str, dict[str, Any]]:
        """Return the local inverters by serial for which the phase is a choice.

        A GridBOSS has no phase setting, and an SNA PRO-EU is always single-phase.
        """
        return {
            device["serial"]: device
            for device in self._local_transports
            if device.get("serial")
            and not device.get("is_gridboss")
            and device.get("device_type_code") != DEVICE_TYPE_CODE_SNA_PRO_EU
        }

    async def async_step_reconfigure_phase(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the inverter whose phase setting changes."""
        devices = self._phase_devices()
        if user_input is None and len(devices) > 1:
            options = {
                serial: f"{device.get('model') or 'Inverter'} ({serial})"
                for serial, device in devices.items()
            }
            return self.async_show_form(
                step_id="reconfigure_phase",
                data_schema=probatio.Schema(
                    {probatio.Required("device"): probatio.In(options)}
                ),
            )
        self._phase_serial = user_input["device"] if user_input else next(iter(devices))
        return await self.async_step_reconfigure_phase_type()

    async def async_step_reconfigure_phase_type(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change only the phase setting of that inverter. Nothing is sent to it."""
        serial = self._phase_serial
        if user_input is None:
            device = self._phase_devices()[serial]
            return self.async_show_form(
                step_id="reconfigure_phase_type",
                data_schema=build_grid_type_schema(device.get(CONF_GRID_TYPE)),
                description_placeholders={
                    "device": f"{device.get('model') or 'Inverter'} ({serial})"
                },
            )
        entry = self.hass.config_entries.async_get_entry(
            self.context.get("entry_id", "")
        )
        if entry is None:
            return self.async_abort(reason="entry_not_found")
        # The current entry, not the copy from the start of this flow: the
        # coordinator may have stored a type code in the meantime.
        transports = entry.data.get(CONF_LOCAL_TRANSPORTS, [])
        if not any(item.get("serial") == serial for item in transports):
            return await self.async_step_reconfigure()
        updated = [
            {**item, CONF_GRID_TYPE: user_input[CONF_GRID_TYPE]}
            if item.get("serial") == serial
            else item
            for item in transports
        ]
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_LOCAL_TRANSPORTS: updated}
        )
        return self.async_abort(
            reason="reconfigure_successful",
            description_placeholders={"brand_name": BRAND_NAME},
        )

    async def async_step_reconfigure_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show device list with management options."""
        device_lines = []
        for i, t in enumerate(self._local_transports):
            tt = t.get("transport_type", "")
            if tt == "modbus_tcp":
                transport_label = f"Modbus @ {t.get('host', '?')}"
            elif tt == "modbus_serial":
                transport_label = f"Serial @ {t.get('serial_port', '?')}"
            else:
                transport_label = f"Dongle @ {t.get('host', '?')}"
            device_lines.append(
                f"{i + 1}. {t.get('model', '?')} ({t.get('serial', '?')}) "
                f"- {transport_label}"
            )
        device_list = (
            "\n".join(device_lines) if device_lines else "No devices configured"
        )

        menu_options = ["reconfigure_device_add"]
        if self._local_transports:
            menu_options.append("reconfigure_device_remove")
        menu_options.append("reconfigure_devices_save")

        return self.async_show_menu(
            step_id="reconfigure_devices",
            menu_options=menu_options,
            description_placeholders={
                "device_count": str(len(self._local_transports)),
                "device_list": device_list,
            },
        )

    async def async_step_reconfigure_device_remove(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Remove a local device during reconfigure."""
        if user_input is not None:
            serial_to_remove = user_input.get("device")
            self._local_transports = [
                t for t in self._local_transports if t.get("serial") != serial_to_remove
            ]
            return await self.async_step_reconfigure_devices()

        # Build selection schema from current devices
        transport_names = {"modbus_tcp": "Modbus", "modbus_serial": "Serial"}
        device_options = {
            t.get("serial", f"unknown_{i}"): (
                f"{t.get('model', '?')} ({t.get('serial', '?')}) - "
                f"{transport_names.get(t.get('transport_type', ''), 'Dongle')}"
            )
            for i, t in enumerate(self._local_transports)
        }
        return self.async_show_form(
            step_id="reconfigure_device_remove",
            data_schema=probatio.Schema(
                {probatio.Required("device"): probatio.In(device_options)}
            ),
        )

    async def async_step_reconfigure_devices_save(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Save device changes and close reconfigure flow."""
        return self._update_entry()

    async def async_step_reconfigure_device_add(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add a new local device during reconfigure."""
        self._scan_context = "reconfigure"
        return self.async_show_menu(
            step_id="reconfigure_device_add",
            menu_options=[
                "network_scan_config",
                "reconfigure_add_modbus",
                "reconfigure_add_serial",
                "reconfigure_add_dongle",
            ],
        )

    async def async_step_reconfigure_add_modbus(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add Modbus device during reconfigure."""
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_MODBUS_HOST]
            port = user_input.get(CONF_MODBUS_PORT, DEFAULT_MODBUS_PORT)
            unit_id = user_input.get(CONF_MODBUS_UNIT_ID, DEFAULT_MODBUS_UNIT_ID)

            if self._has_duplicate_transport(host, port):
                errors["base"] = "duplicate_transport"

            if not errors:
                try:
                    device = await discover_modbus_device(
                        host,
                        port,
                        unit_id,
                        endpoint_bus_registry=get_endpoint_bus_registry(self.hass),
                    )
                except StandaloneBatteryDetectedError:
                    self._pending_battery_host = host
                    self._pending_battery_port = port
                    errors["base"] = "standalone_battery_not_supported"
                except (TimeoutError, TransportTimeoutError):
                    errors["base"] = "modbus_timeout"
                except EndpointOwnerInUseError:
                    errors["base"] = "endpoint_in_use"
                except TransportReadError as err:
                    # The gateway accepted TCP but no valid reply came back for
                    # this unit ID; IP/port advice would be misleading (#719).
                    _LOGGER.warning(
                        "Modbus gateway %s:%s connected but unit ID %s returned no "
                        "valid response: %s",
                        host,
                        port,
                        unit_id,
                        err,
                    )
                    errors["base"] = "modbus_no_response"
                except (OSError, TransportError) as err:
                    _LOGGER.warning("Modbus discovery failed: %s", err)
                    errors["base"] = "modbus_connection_failed"
                except Exception:
                    _LOGGER.exception("Unexpected Modbus discovery error")
                    errors["base"] = "unknown"

            if not errors:
                if self._has_duplicate_local_serial(device.serial):
                    errors["base"] = "duplicate_serial"

            if not errors:
                entry = self.hass.config_entries.async_get_entry(
                    self.context.get("entry_id", "")
                )
                exclude_id = entry.entry_id if entry else None
                conflict = find_serial_conflict(
                    self.hass, {device.serial} | self._all_serials, exclude_id
                )
                if conflict and device.serial == conflict[0]:
                    errors["base"] = "duplicate_serial"

            if not errors:
                self._pending_device = device
                self._pending_transport_type = "modbus_tcp"
                self._pending_host = host
                self._pending_port = port
                self._pending_unit_id = unit_id
                self._reconfigure_after_device = True
                return await self.async_step_local_device_confirmed()

        return self.async_show_form(
            step_id="reconfigure_add_modbus",
            data_schema=build_modbus_schema(),
            errors=errors,
            description_placeholders={"brand_name": BRAND_NAME},
        )

    async def async_step_reconfigure_add_dongle(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add Dongle device during reconfigure."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"brand_name": BRAND_NAME}

        if user_input is not None:
            # When called from network scan, user_input has host/port only.
            # Show the form pre-filled so the user can enter serials.
            if CONF_DONGLE_SERIAL not in user_input:
                return self.async_show_form(
                    step_id="reconfigure_add_dongle",
                    data_schema=build_dongle_schema(defaults=user_input),
                    errors=errors,
                    description_placeholders={"brand_name": BRAND_NAME},
                )

            host = user_input[CONF_DONGLE_HOST]
            port = user_input.get(CONF_DONGLE_PORT, DEFAULT_DONGLE_PORT)
            dongle_serial = user_input[CONF_DONGLE_SERIAL]
            inverter_serial = user_input[CONF_INVERTER_SERIAL]

            if self._has_duplicate_transport(host, port):
                errors["base"] = "duplicate_transport"

            entry = self.hass.config_entries.async_get_entry(
                self.context.get("entry_id", "")
            )
            exclude_id = entry.entry_id if entry else None

            # Ownership preflight (#726). Dongle discovery reports the entered
            # inverter serial, so ownership is known before connecting. Check
            # it first: a loaded owning entry holds the dongle endpoint, and
            # discovery would fail with a generic endpoint_in_use instead.
            if not errors and self._has_duplicate_local_serial(inverter_serial):
                errors["base"] = "duplicate_serial"

            if not errors:
                conflict = find_serial_conflict(
                    self.hass, {inverter_serial}, exclude_id
                )
                if conflict:
                    errors["base"] = "serial_in_other_entry"
                    placeholders["entry_title"] = conflict[1]

            if not errors:
                try:
                    device = await discover_dongle_device(
                        host,
                        dongle_serial,
                        inverter_serial,
                        port,
                        endpoint_bus_registry=get_endpoint_bus_registry(self.hass),
                    )
                except (TimeoutError, TransportTimeoutError):
                    errors["base"] = "dongle_timeout"
                except EndpointOwnerInUseError:
                    errors["base"] = "endpoint_in_use"
                except (OSError, TransportError) as err:
                    _LOGGER.warning("Dongle discovery failed: %s", err)
                    errors["base"] = "dongle_connection_failed"
                except Exception:
                    _LOGGER.exception("Unexpected dongle discovery error")
                    errors["base"] = "unknown"

            if not errors:
                if self._has_duplicate_local_serial(device.serial):
                    errors["base"] = "duplicate_serial"

            if not errors:
                # Recheck with the discovered serial (normally the entered one).
                conflict = find_serial_conflict(
                    self.hass, {device.serial} | self._all_serials, exclude_id
                )
                if conflict and device.serial == conflict[0]:
                    # Another entry owns this inverter; name it rather than
                    # implying a duplicate within this installation (#726).
                    errors["base"] = "serial_in_other_entry"
                    placeholders["entry_title"] = conflict[1]

            if not errors:
                self._pending_device = device
                self._pending_transport_type = "wifi_dongle"
                self._pending_host = host
                self._pending_port = port
                self._pending_dongle_serial = dongle_serial
                self._reconfigure_after_device = True
                return await self.async_step_local_device_confirmed()

        return self.async_show_form(
            step_id="reconfigure_add_dongle",
            data_schema=build_dongle_schema(),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_reconfigure_add_serial(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add Serial device during reconfigure."""
        errors: dict[str, str] = {}

        if user_input is not None:
            serial_port = user_input[CONF_SERIAL_PORT]

            # Check if user selected manual entry
            if serial_port == "manual_entry":
                return await self.async_step_reconfigure_add_serial_manual()

            baudrate = user_input.get(CONF_SERIAL_BAUDRATE, DEFAULT_SERIAL_BAUDRATE)
            parity = user_input.get(CONF_SERIAL_PARITY, DEFAULT_SERIAL_PARITY)
            stopbits = user_input.get(CONF_SERIAL_STOPBITS, DEFAULT_SERIAL_STOPBITS)
            unit_id = user_input.get(CONF_MODBUS_UNIT_ID, DEFAULT_MODBUS_UNIT_ID)

            entry = self.hass.config_entries.async_get_entry(
                self.context.get("entry_id", "")
            )
            exclude_id = entry.entry_id if entry else None

            device, errors = await self._discover_serial_device_with_errors(
                serial_port, baudrate, parity, stopbits, unit_id, exclude_id
            )

            if device is not None:
                self._pending_device = device
                self._pending_transport_type = "modbus_serial"
                self._pending_serial_port = serial_port
                self._pending_serial_baudrate = baudrate
                self._pending_serial_parity = parity
                self._pending_serial_stopbits = stopbits
                self._pending_unit_id = unit_id
                self._reconfigure_after_device = True
                return await self.async_step_local_device_confirmed()

        ports = await list_serial_ports(self.hass)
        port_options = build_port_selector_options(ports) if ports else None

        return self.async_show_form(
            step_id="reconfigure_add_serial",
            data_schema=build_serial_schema(port_options),
            errors=errors,
            description_placeholders={"brand_name": BRAND_NAME},
        )

    async def async_step_reconfigure_add_serial_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manual serial port entry during reconfigure."""
        if user_input is not None:
            serial_port = user_input.get(CONF_SERIAL_PORT, "")
            if serial_port:
                return await self.async_step_reconfigure_add_serial(
                    {
                        CONF_SERIAL_PORT: serial_port,
                        CONF_SERIAL_BAUDRATE: DEFAULT_SERIAL_BAUDRATE,
                        CONF_SERIAL_PARITY: DEFAULT_SERIAL_PARITY,
                        CONF_SERIAL_STOPBITS: DEFAULT_SERIAL_STOPBITS,
                        CONF_MODBUS_UNIT_ID: DEFAULT_MODBUS_UNIT_ID,
                    }
                )

        return self.async_show_form(
            step_id="reconfigure_add_serial_manual",
            data_schema=build_serial_manual_entry_schema(),
            description_placeholders={"brand_name": BRAND_NAME},
        )

    # =========================================================================
    # HELPER METHODS
    # =========================================================================

    async def _discover_serial_device_with_errors(
        self,
        serial_port: str,
        baudrate: int,
        parity: str,
        stopbits: int,
        unit_id: int,
        exclude_entry_id: str | None = None,
    ) -> tuple[DiscoveredDevice | None, dict[str, str]]:
        """Discover serial device and return (device, errors) tuple.

        Shared helper for onboarding and reconfigure serial flows.
        Returns (device, {}) on success or (None, errors) on failure.
        """
        errors: dict[str, str] = {}
        device: DiscoveredDevice | None = None

        try:
            device = await discover_serial_device(
                port=serial_port,
                baudrate=baudrate,
                unit_id=unit_id,
                parity=parity,
                stopbits=stopbits,
                endpoint_bus_registry=get_endpoint_bus_registry(self.hass),
            )
        except TimeoutError:
            errors["base"] = "serial_timeout"
        except EndpointOwnerInUseError:
            errors["base"] = "endpoint_in_use"
        except PermissionError:
            errors["base"] = "serial_permission_denied"
        except OSError as ex:
            if "already in use" in str(ex).lower():
                errors["base"] = "serial_port_in_use"
            else:
                errors["base"] = "serial_port_error"
        except Exception:
            _LOGGER.exception("Unexpected serial discovery error")
            errors["base"] = "unknown"

        if not errors and device is not None:
            conflict = find_serial_conflict(
                self.hass,
                {device.serial} | self._all_serials,
                exclude_entry_id,
            )
            if conflict and device.serial == conflict[0]:
                errors["base"] = "duplicate_serial"
                device = None

        return device, errors

    def _clear_pending_state(self) -> None:
        """Reset all pending device discovery state."""
        self._pending_device = None
        self._pending_transport_type = None
        self._pending_host = None
        self._pending_port = None
        self._pending_unit_id = None
        self._pending_dongle_serial = None
        # Serial state
        self._pending_serial_port = None
        self._pending_serial_baudrate = None
        self._pending_serial_parity = None
        self._pending_serial_stopbits = None
        # Reconfigure context
        self._reconfigure_after_device = False

    async def _submit_cloud_input(self, user_input: dict[str, Any]) -> dict[str, str]:
        """Store the cloud form and test the login, unless the server isn't https."""
        server: str = user_input[CONF_BASE_URL]
        # The address an entry already uses is kept exactly as it is, also with
        # http: refusing it would keep its owner from entering a new password.
        if not self._is_stored_server(server):
            https_server = https_server_address(server)
            if https_server is None:
                return {CONF_BASE_URL: "server_not_https"}
            server = https_server
        self._username = user_input[CONF_USERNAME]
        self._password = user_input[CONF_PASSWORD]
        self._base_url = server
        self._verify_ssl = user_input.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)
        self._dst_sync = user_input.get(CONF_DST_SYNC, True)
        # library_debug moved to options flow; no longer in cloud credentials form
        return await self._validate_cloud_credentials()

    def _is_stored_server(self, server: str) -> bool:
        """Check if the entry being reconfigured already signs in to this server."""
        if not self._is_reconfigure_flow:
            return False
        entry = self.hass.config_entries.async_get_entry(
            self.context.get("entry_id", "")
        )
        return entry is not None and entry.data.get(CONF_BASE_URL) == server

    async def _validate_cloud_credentials(self) -> dict[str, str]:
        """Test cloud credentials and return errors dict (empty on success)."""
        errors: dict[str, str] = {}
        try:
            await self._test_cloud_credentials()
        except LuxpowerAuthError:
            errors["base"] = "invalid_auth"
        except TimeoutError:
            errors["base"] = "timeout"
        except (OSError, LuxpowerAPIError, LuxpowerConnectionError):
            errors["base"] = "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error testing credentials")
            errors["base"] = "unknown"
        return errors

    async def _test_cloud_credentials(self) -> None:
        """Test cloud credentials and load stations list."""
        assert self._username is not None
        assert self._password is not None
        # Cookie-authenticated clients cannot use HA's process-wide default
        # session: another account on the same origin would overwrite its
        # domain cookie. The dedicated session still reuses HA's connector,
        # resolver, SSL context, and user-agent. Config flows are not config
        # entry setup, so explicitly detach instead of retaining the wrapper
        # until Home Assistant stops.
        session = aiohttp_client.async_create_clientsession(
            self.hass,
            verify_ssl=self._verify_ssl,
            auto_cleanup=False,
        )
        client: LuxpowerClient | None = None
        try:
            client = LuxpowerClient(
                username=self._username,
                password=self._password,
                base_url=self._base_url,
                verify_ssl=self._verify_ssl,
                session=session,
            )
            await client.login()

            from pylxpweb.devices import Station

            stations = await Station.load_all(client)
            # Normalize plant ids to str at the API boundary: pylxpweb returns
            # Station.id as int, but the HA frontend submits form selections as
            # str and CONF_PLANT_ID is stored as str (#275).
            self._plants = [
                {"plantId": str(station.id), "name": station.name}
                for station in stations
            ]
            self._cloud_serials_by_plant = {
                str(station.id): {
                    device.serial_number
                    for device in [*station.all_inverters, *station.all_mid_devices]
                    if isinstance(device.serial_number, str) and device.serial_number
                }
                for station in stations
            }
            if not self._plants:
                raise LuxpowerAPIError("No plants found for this account")
        finally:
            # Bind the client before login: cancellation during its shielded
            # authentication must still drain client-owned work before this
            # account-private cookie jar is detached.
            await async_close_client_session(client, session)

    def _build_entry_data(self) -> dict[str, Any]:
        """Build config entry data from current flow state."""
        connection_type = _derive_connection_type(self._has_cloud, self._has_local)

        # Every flow writer (create, reconfigure, hybrid conversion) serializes
        # local transports here. Apply the setup-time family correction too, so
        # a flow that snapshotted pre-#739 transports before setup corrected
        # the entry cannot write the contradicted family back.
        corrected, _ = correct_stored_inverter_families(
            {CONF_LOCAL_TRANSPORTS: self._local_transports}
        )
        local_transports = (
            self._local_transports
            if corrected is None
            else corrected[CONF_LOCAL_TRANSPORTS]
        )

        data: dict[str, Any] = {
            CONF_CONNECTION_TYPE: connection_type,
            CONF_LOCAL_TRANSPORTS: local_transports,
            CONF_VERIFY_SSL: self._verify_ssl,
            CONF_DST_SYNC: self._dst_sync,
            # CONF_LIBRARY_DEBUG moved to options flow
        }

        if self._has_cloud:
            data[CONF_USERNAME] = self._username
            data[CONF_PASSWORD] = self._password
            data[CONF_BASE_URL] = self._base_url
            data[CONF_PLANT_ID] = self._plant_id
            data[CONF_PLANT_NAME] = self._plant_name
            if self._plant_id in self._cloud_serials_by_plant:
                data[CONF_CLOUD_DEVICE_SERIALS] = sorted(
                    self._cloud_serials_by_plant[self._plant_id]
                )

        return data

    def _build_unique_id(self) -> str:
        """Build unique ID from current state."""
        if self._has_cloud:
            mode = "hybrid" if self._has_local else "http"
            return build_unique_id(
                mode, username=self._username, plant_id=self._plant_id
            )
        name = self._plant_name or "local"
        return build_unique_id("local", station_name=name)

    def _build_title(self) -> str:
        """Build entry title from current state."""
        connection_type = _derive_connection_type(self._has_cloud, self._has_local)
        return format_entry_title(connection_type, self._plant_name or "Local")

    @property
    def _has_dongle(self) -> bool:
        """Check if any configured local transport is a WiFi dongle."""
        return any(
            t.get("transport_type") == "wifi_dongle" for t in self._local_transports
        )

    async def _create_entry(self) -> ConfigFlowResult:
        """Create a new config entry from current flow state."""
        unique_id = self._build_unique_id()
        await self.async_set_unique_id(unique_id)

        if abort := self._existing_station_abort():
            return abort
        cloud_unique_id = unique_id if self._has_cloud else None
        if find_config_entry_identity_conflicts(
            self.hass,
            unique_id,
            cloud_unique_id=cloud_unique_id,
            include_ignored=self._include_ignored_entries,
        ):
            return self.async_abort(
                reason="already_configured",
                description_placeholders={"brand_name": BRAND_NAME},
            )
        self._abort_if_unique_id_configured(
            description_placeholders={"brand_name": BRAND_NAME},
        )

        matches = self._physical_device_matches()
        if matches:
            if len(matches) != 1 or not self._can_convert_to_hybrid(matches[0]):
                return self.async_abort(reason="hybrid_merge_conflict")
            self._hybrid_target_id = matches[0].entry_id
            self._hybrid_target_data = deepcopy(dict(matches[0].data))
            return await self.async_step_convert_hybrid()

        # Auto-enable data validation when a WiFi dongle is configured.
        # Dongle transports share a Modbus bus with the coordinator, so
        # concurrent reads cause TID mismatches and corrupt register data.
        options: dict[str, Any] | None = None
        if self._has_dongle:
            options = {CONF_DATA_VALIDATION: True}

        return self.async_create_entry(
            title=self._build_title(),
            data=self._build_entry_data(),
            options=options,
        )

    def _physical_device_matches(self) -> list[config_entries.ConfigEntry]:
        """Match discovered physical serials, never station display names."""
        serials = self._all_serials | self._cloud_serials_by_plant.get(
            self._plant_id or "", set()
        )
        return [
            entry
            for entry in self.hass.config_entries.async_entries(DOMAIN)
            if serials & config_entry_device_serials(self.hass, entry)
        ]

    def _can_convert_to_hybrid(self, entry: config_entries.ConfigEntry) -> bool:
        """Require complementary transports without changing an existing endpoint."""
        existing_cloud = cloud_unique_id_from_data(entry.data) is not None
        if existing_cloud == self._has_cloud:
            return False
        if existing_cloud and not self._all_serials.issubset(
            config_entry_device_serials(self.hass, entry)
        ):
            return False
        existing = migrate_legacy_entry(dict(entry.data))
        old_transports = existing.get(CONF_LOCAL_TRANSPORTS, [])
        # Do not silently absorb unrelated local installations into a cloud plant.
        if self._has_cloud and not {
            t["serial"] for t in old_transports if t.get("serial")
        }.issubset(self._cloud_serials_by_plant.get(self._plant_id or "", set())):
            return False
        for old in old_transports:
            for new in self._local_transports:
                if old.get("serial") == new.get("serial") and old != new:
                    return False
        return bool(old_transports or self._local_transports)

    async def async_step_convert_hybrid(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm adding a complementary transport to its existing config entry."""
        entry = self.hass.config_entries.async_get_entry(self._hybrid_target_id or "")
        if entry is None:
            return self.async_abort(reason="entry_not_found")
        if user_input is None:
            return self.async_show_form(
                step_id="convert_hybrid",
                data_schema=probatio.Schema(
                    {probatio.Required("confirm", default=False): bool}
                ),
                description_placeholders={"entry_title": entry.title},
            )
        if not user_input.get("confirm"):
            return self.async_abort(reason="hybrid_conversion_cancelled")
        # Recheck ownership after the user-facing pause, before any mutation.
        matches = self._physical_device_matches()
        if (
            [match.entry_id for match in matches] != [entry.entry_id]
            or dict(entry.data) != self._hybrid_target_data
            or not self._can_convert_to_hybrid(entry)
        ):
            return self.async_abort(reason="hybrid_merge_conflict")

        existing = migrate_legacy_entry(dict(entry.data))
        if not self._has_cloud:
            self._username = existing.get(CONF_USERNAME)
            self._password = existing.get(CONF_PASSWORD)
            self._plant_id = str(existing[CONF_PLANT_ID])
            self._plant_name = existing.get(CONF_PLANT_NAME)
            self._base_url = existing.get(CONF_BASE_URL, DEFAULT_BASE_URL)
            self._verify_ssl = existing.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)
            self._dst_sync = existing.get(CONF_DST_SYNC, True)
        old_transports = list(existing.get(CONF_LOCAL_TRANSPORTS, []))
        self._local_transports = old_transports + [
            t for t in self._local_transports if t not in old_transports
        ]
        unique_id = self._build_unique_id()
        if find_config_entry_identity_conflicts(
            self.hass,
            unique_id,
            cloud_unique_id=unique_id,
            exclude_entry_id=entry.entry_id,
        ):
            return self.async_abort(reason="hybrid_merge_conflict")
        options = dict(entry.options)
        if self._has_dongle:
            options[CONF_DATA_VALIDATION] = True
        self.hass.config_entries.async_update_entry(
            entry,
            data={**existing, **self._build_entry_data()},
            title=self._build_title(),
            unique_id=unique_id,
            options=options,
        )
        return self.async_abort(reason="hybrid_conversion_successful")

    def _update_entry(self) -> ConfigFlowResult:
        """Update existing config entry during reconfigure."""
        entry = self.hass.config_entries.async_get_entry(
            self.context.get("entry_id", "")
        )
        if entry is None:
            return self.async_abort(reason="entry_not_found")

        new_data = self._build_entry_data()
        # Preserve an established local-only identity: local display names were
        # not historically persisted in entry data, so recomputing would collapse
        # unrelated installs to ``local_local``. A cloud -> local transition must
        # still release its cloud identity and therefore derives a new local ID.
        if (
            not self._has_cloud
            and cloud_unique_id_from_data(entry.data) is None
            and entry.unique_id is not None
        ):
            unique_id = entry.unique_id
        else:
            unique_id = self._build_unique_id()
        cloud_unique_id = unique_id if self._has_cloud else None
        conflicts = find_config_entry_identity_conflicts(
            self.hass,
            unique_id,
            cloud_unique_id=cloud_unique_id,
            exclude_entry_id=entry.entry_id,
        )
        # A canonical owner remains usable while a legacy data-only duplicate is
        # left in migration error. Only another exact canonical owner can block
        # an update that retains the current identity.
        blocking_conflicts = (
            [conflict for conflict in conflicts if conflict.unique_id == unique_id]
            if entry.unique_id == unique_id
            else conflicts
        )
        if blocking_conflicts:
            _LOGGER.warning(
                "Refusing to reconfigure entry %s because its identity is owned by "
                "entry %s",
                entry.entry_id,
                blocking_conflicts[0].entry_id,
            )
            return self.async_abort(
                reason="already_configured",
                description_placeholders={"brand_name": BRAND_NAME},
            )

        old_serials = {
            t["serial"]
            for t in entry.data.get(CONF_LOCAL_TRANSPORTS, [])
            if t.get("serial")
        }
        adding_transport = (
            self._has_cloud and cloud_unique_id_from_data(entry.data) is None
        ) or bool(self._all_serials - old_serials)
        if adding_transport and any(
            match.entry_id != entry.entry_id
            for match in self._physical_device_matches()
        ):
            return self.async_abort(reason="hybrid_merge_conflict")

        # Auto-enable data validation when a WiFi dongle is added during
        # reconfigure (if not already explicitly set by the user).
        labels = selections(entry)
        for removed in old_serials - self._all_serials:
            labels.pop(removed, None)
        new_options = with_selections(entry, labels)
        if self._has_dongle and not entry.options.get(CONF_DATA_VALIDATION):
            new_options[CONF_DATA_VALIDATION] = True

        self.hass.config_entries.async_update_entry(
            entry,
            data=new_data,
            title=self._build_title(),
            options=new_options,
            unique_id=unique_id,
        )
        return self.async_abort(
            reason="reconfigure_successful",
            description_placeholders={"brand_name": BRAND_NAME},
        )


__all__ = [
    "EG4ConfigFlow",
    "EG4OptionsFlow",
]
