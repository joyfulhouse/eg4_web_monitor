"""Schema builders for config flow forms."""

from typing import Any

import probatio
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME

from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from ..const import (
    CLOUD_SERVERS,
    CONF_BASE_URL,
    CONF_DONGLE_HOST,
    CONF_DONGLE_PORT,
    CONF_DONGLE_SERIAL,
    CONF_DST_SYNC,
    CONF_GRID_TYPE,
    CONF_INVERTER_SERIAL,
    CONF_MODBUS_HOST,
    CONF_MODBUS_PORT,
    CONF_MODBUS_UNIT_ID,
    CONF_PLANT_ID,
    CONF_SERIAL_BAUDRATE,
    CONF_SERIAL_PARITY,
    CONF_SERIAL_PORT,
    CONF_SERIAL_STOPBITS,
    CONF_VERIFY_SSL,
    DEFAULT_BASE_URL,
    DEFAULT_DONGLE_PORT,
    DEFAULT_MODBUS_PORT,
    DEFAULT_MODBUS_UNIT_ID,
    DEFAULT_SERIAL_BAUDRATE,
    DEFAULT_SERIAL_PARITY,
    DEFAULT_SERIAL_STOPBITS,
    DEFAULT_VERIFY_SSL,
    GRID_TYPE_SINGLE_PHASE,
    GRID_TYPE_SPLIT_PHASE,
    GRID_TYPE_THREE_PHASE,
)

# Serial parity options
SERIAL_PARITY_OPTIONS: dict[str, str] = {
    "N": "None",
    "E": "Even",
    "O": "Odd",
}

# Serial stopbits options
SERIAL_STOPBITS_OPTIONS: dict[int, str] = {
    1: "1 bit",
    2: "2 bits",
}

# Common baudrate options for EG4 inverters
SERIAL_BAUDRATE_OPTIONS: list[int] = [9600, 19200, 38400, 57600, 115200]

# Suggests the known servers and accepts any other address. The flow checks it.
CLOUD_SERVER_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=[
            SelectOptionDict(value=address, label=label)
            for address, label in CLOUD_SERVERS.items()
        ],
        custom_value=True,
        mode=SelectSelectorMode.DROPDOWN,
    )
)


def build_http_credentials_schema(dst_sync_default: bool = True) -> probatio.Schema:
    """Build the HTTP credentials schema with dynamic DST sync default.

    The server has no default: the owner must choose where the login is sent.

    Args:
        dst_sync_default: Default value for DST sync checkbox.

    Returns:
        Voluptuous schema for HTTP credentials step.
    """
    return probatio.Schema(
        {
            probatio.Required(CONF_USERNAME): str,
            probatio.Required(CONF_PASSWORD): str,
            # Without the empty suggestion, the frontend preselects the first option
            # of a required select.
            probatio.Required(
                CONF_BASE_URL, description={"suggested_value": ""}
            ): CLOUD_SERVER_SELECTOR,
            probatio.Optional(CONF_VERIFY_SSL, default=DEFAULT_VERIFY_SSL): bool,
            probatio.Optional(CONF_DST_SYNC, default=dst_sync_default): bool,
        }
    )


def build_modbus_schema(defaults: dict[str, Any] | None = None) -> probatio.Schema:
    """Build schema for Modbus TCP configuration.

    Args:
        defaults: Optional dict of default values for reconfiguration.

    Returns:
        Voluptuous schema for Modbus step.
    """
    defaults = defaults or {}
    return probatio.Schema(
        {
            probatio.Required(
                CONF_MODBUS_HOST, default=defaults.get(CONF_MODBUS_HOST, "")
            ): str,
            probatio.Optional(
                CONF_MODBUS_PORT,
                default=defaults.get(CONF_MODBUS_PORT, DEFAULT_MODBUS_PORT),
            ): int,
            probatio.Optional(
                CONF_MODBUS_UNIT_ID,
                default=defaults.get(CONF_MODBUS_UNIT_ID, DEFAULT_MODBUS_UNIT_ID),
            ): int,
        }
    )


def build_dongle_schema(defaults: dict[str, Any] | None = None) -> probatio.Schema:
    """Build schema for WiFi Dongle TCP configuration.

    Args:
        defaults: Optional dict of default values for reconfiguration.

    Returns:
        Voluptuous schema for dongle step.
    """
    defaults = defaults or {}
    return probatio.Schema(
        {
            probatio.Required(
                CONF_DONGLE_HOST, default=defaults.get(CONF_DONGLE_HOST, "")
            ): str,
            probatio.Optional(
                CONF_DONGLE_PORT,
                default=defaults.get(CONF_DONGLE_PORT, DEFAULT_DONGLE_PORT),
            ): int,
            probatio.Required(
                CONF_DONGLE_SERIAL, default=defaults.get(CONF_DONGLE_SERIAL, "")
            ): str,
            probatio.Required(
                CONF_INVERTER_SERIAL, default=defaults.get(CONF_INVERTER_SERIAL, "")
            ): str,
        }
    )


def build_plant_selection_schema(
    plants: list[dict[str, Any]],
    current: str | None = None,
) -> probatio.Schema:
    """Build schema for plant/station selection.

    Args:
        plants: List of plant dicts with plantId and name keys.
        current: Currently selected plant ID (for reconfigure).

    Returns:
        Voluptuous schema for plant selection step.
    """
    plant_options = {str(plant["plantId"]): plant["name"] for plant in plants}

    if current:
        return probatio.Schema(
            {
                probatio.Required(CONF_PLANT_ID, default=str(current)): probatio.All(
                    probatio.Coerce(str), probatio.In(plant_options)
                ),
            }
        )

    return probatio.Schema(
        {
            probatio.Required(CONF_PLANT_ID): probatio.All(
                probatio.Coerce(str), probatio.In(plant_options)
            ),
        }
    )


def build_reauth_schema() -> probatio.Schema:
    """Build schema for reauthentication.

    Returns:
        Voluptuous schema for reauth confirmation step.
    """
    return probatio.Schema(
        {
            probatio.Required(CONF_PASSWORD): str,
        }
    )


def build_http_reconfigure_schema(
    current_username: str | None = None,
    current_base_url: str = DEFAULT_BASE_URL,
    current_verify_ssl: bool = True,
    current_dst_sync: bool = True,
) -> probatio.Schema:
    """Build schema for HTTP reconfiguration.

    Args:
        current_username: Current username.
        current_base_url: Current base URL.
        current_verify_ssl: Current SSL verification setting.
        current_dst_sync: Current DST sync setting.

    Returns:
        Voluptuous schema for HTTP reconfigure step.
    """
    return probatio.Schema(
        {
            probatio.Required(CONF_USERNAME, default=current_username): str,
            probatio.Required(CONF_PASSWORD): str,
            probatio.Required(
                CONF_BASE_URL, default=current_base_url
            ): CLOUD_SERVER_SELECTOR,
            probatio.Optional(CONF_VERIFY_SSL, default=current_verify_ssl): bool,
            probatio.Optional(CONF_DST_SYNC, default=current_dst_sync): bool,
        }
    )


def build_network_scan_schema(
    default_ip_range: str | None = None,
) -> probatio.Schema:
    """Build schema for network scan configuration.

    Args:
        default_ip_range: Auto-detected from HA network adapters.

    Returns:
        Voluptuous schema for scan config step.
    """
    return probatio.Schema(
        {
            probatio.Required(
                "ip_range", default=default_ip_range or "192.168.1.0/24"
            ): str,
            probatio.Optional("scan_modbus", default=True): bool,
            probatio.Optional("scan_dongle", default=True): bool,
            probatio.Optional("timeout", default=0.5): probatio.All(
                probatio.Coerce(float),
                probatio.Range(min=0.3, max=5.0),
            ),
        }
    )


def build_serial_schema(
    port_options: dict[str, str] | None = None,
    defaults: dict[str, Any] | None = None,
) -> probatio.Schema:
    """Build schema for Modbus Serial (RS485) configuration.

    Args:
        port_options: Dict of {device_path: description} from list_serial_ports().
            If None, shows text input only.
        defaults: Optional dict of default values for reconfiguration.

    Returns:
        Voluptuous schema for serial Modbus step.
    """
    defaults = defaults or {}

    schema_fields: dict[Any, Any] = {}

    # Port selector - dropdown if ports detected, text input otherwise
    if port_options:
        schema_fields[
            probatio.Required(
                CONF_SERIAL_PORT, default=defaults.get(CONF_SERIAL_PORT, "")
            )
        ] = probatio.In(port_options)
    else:
        schema_fields[
            probatio.Required(
                CONF_SERIAL_PORT, default=defaults.get(CONF_SERIAL_PORT, "")
            )
        ] = str

    # Baudrate selector
    schema_fields[
        probatio.Optional(
            CONF_SERIAL_BAUDRATE,
            default=defaults.get(CONF_SERIAL_BAUDRATE, DEFAULT_SERIAL_BAUDRATE),
        )
    ] = probatio.All(probatio.Coerce(int), probatio.In(SERIAL_BAUDRATE_OPTIONS))

    # Parity selector
    schema_fields[
        probatio.Optional(
            CONF_SERIAL_PARITY,
            default=defaults.get(CONF_SERIAL_PARITY, DEFAULT_SERIAL_PARITY),
        )
    ] = probatio.In(SERIAL_PARITY_OPTIONS)

    # Stopbits selector
    schema_fields[
        probatio.Optional(
            CONF_SERIAL_STOPBITS,
            default=defaults.get(CONF_SERIAL_STOPBITS, DEFAULT_SERIAL_STOPBITS),
        )
    ] = probatio.All(probatio.Coerce(int), probatio.In(SERIAL_STOPBITS_OPTIONS))

    # Unit ID
    schema_fields[
        probatio.Optional(
            CONF_MODBUS_UNIT_ID,
            default=defaults.get(CONF_MODBUS_UNIT_ID, DEFAULT_MODBUS_UNIT_ID),
        )
    ] = int

    return probatio.Schema(schema_fields)


def build_serial_manual_entry_schema(
    defaults: dict[str, Any] | None = None,
) -> probatio.Schema:
    """Build schema for manual serial port entry.

    Args:
        defaults: Optional dict of default values.

    Returns:
        Voluptuous schema for manual serial port entry step.
    """
    defaults = defaults or {}

    return probatio.Schema(
        {
            probatio.Required(
                CONF_SERIAL_PORT,
                default=defaults.get(CONF_SERIAL_PORT, "/dev/ttyUSB0"),
            ): str,
        }
    )


def build_grid_type_schema(
    default_grid_type: str | None = GRID_TYPE_SPLIT_PHASE,
) -> probatio.Schema:
    """Build schema for grid type selection during device confirmation.

    Uses a SelectSelector dropdown with three options: Split Phase (US),
    Single Phase (Brazil/EU), and Three Phase (R/S/T systems).

    Args:
        default_grid_type: Pre-selected grid type, or None to select none.

    Returns:
        Voluptuous schema for grid type selection step.
    """
    return probatio.Schema(
        {
            probatio.Required(
                CONF_GRID_TYPE, default=default_grid_type or probatio.UNDEFINED
            ): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(
                            value=GRID_TYPE_SPLIT_PHASE,
                            label="Split Phase (L1/L2)",
                        ),
                        SelectOptionDict(
                            value=GRID_TYPE_SINGLE_PHASE,
                            label="Single Phase",
                        ),
                        SelectOptionDict(
                            value=GRID_TYPE_THREE_PHASE,
                            label="Three Phase (R/S/T)",
                        ),
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
        }
    )
