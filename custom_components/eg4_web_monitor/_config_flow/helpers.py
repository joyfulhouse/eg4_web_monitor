"""Utility functions for config flow operations."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from yarl import URL

from pylxpweb.constants import DEVICE_TYPE_CODE_SNA_PRO_EU

from ..const import (
    BRAND_NAME,
    CONF_CLOUD_DEVICE_SERIALS,
    CONF_CONNECTION_TYPE,
    CONF_DONGLE_HOST,
    CONF_DONGLE_PORT,
    CONF_DONGLE_SERIAL,
    CONF_INVERTER_FAMILY,
    CONF_INVERTER_SERIAL,
    CONF_LOCAL_TRANSPORTS,
    CONF_MODBUS_HOST,
    CONF_MODBUS_PORT,
    CONF_MODBUS_UNIT_ID,
    CONF_PLANT_ID,
    CONNECTION_TYPE_LOCAL,
    DEFAULT_INVERTER_FAMILY,
    DOMAIN,
    INVERTER_FAMILY_UNKNOWN,
    LEGACY_FAMILY_MAP,
)
from ..utils import known_firmware_version

_LOGGER = logging.getLogger(__name__)


def timezone_observes_dst(timezone_name: str | None) -> bool:
    """Check if a timezone observes Daylight Saving Time.

    Args:
        timezone_name: IANA timezone name (e.g., 'America/New_York', 'UTC')

    Returns:
        True if the timezone observes DST, False otherwise.
    """
    if not timezone_name:
        return False

    try:
        tz = ZoneInfo(timezone_name)
    except (KeyError, ValueError):
        # Invalid timezone name, default to False
        _LOGGER.debug("Invalid timezone name: %s", timezone_name)
        return False

    # Check UTC offsets at two different times in the year
    # January 15 and July 15 are typically in different DST states for most zones
    current_year = datetime.now().year
    winter = datetime(current_year, 1, 15, 12, 0, 0, tzinfo=tz)
    summer = datetime(current_year, 7, 15, 12, 0, 0, tzinfo=tz)

    # If UTC offsets differ, the timezone observes DST
    return winter.utcoffset() != summer.utcoffset()


def get_ha_timezone(hass: HomeAssistant) -> str | None:
    """Get the Home Assistant timezone name."""
    # Typed local: hass.config.time_zone became Any-typed in HA 2026.1.
    time_zone: str | None = hass.config.time_zone
    return time_zone


def https_server_address(address: str) -> str | None:
    """Return a typed server address in its stored form, or None if it isn't https."""
    address = address.strip()
    if ":/" not in address:
        address = f"https://{address}"
    try:
        url = URL(address)
    except ValueError:
        return None
    return address.rstrip("/") if url.scheme == "https" and url.host else None


def format_entry_title(_mode: str, name: str) -> str:
    """Format the config entry title."""
    return f"{BRAND_NAME} - {name}"


def build_unique_id(
    mode: str,
    username: str | None = None,
    plant_id: str | int | None = None,
    serial: str | None = None,
    station_name: str | None = None,
) -> str:
    """Build a unique ID for a config entry.

    Raises ValueError if required parameters are missing for the mode.
    """
    if mode in ("http", "hybrid"):
        normalized_plant_id = str(plant_id) if plant_id is not None else ""
        if not username or not normalized_plant_id:
            raise ValueError(
                f"{'HTTP' if mode == 'http' else 'Hybrid'} mode requires username and plant_id"
            )
        # Cloud ownership is the account+plant pair. Connection mode is mutable
        # and must not allow HTTP and HYBRID entries for the same remote plant.
        return f"{username}_{normalized_plant_id}"

    if mode in ("modbus", "dongle"):
        if not serial:
            raise ValueError(f"{mode.title()} mode requires serial")
        return f"{mode}_{serial}"

    if mode == "local":
        if not station_name:
            raise ValueError("Local mode requires station_name")
        normalized = station_name.lower().replace(" ", "_")
        return f"local_{normalized}"

    raise ValueError(f"Unknown mode: {mode}")


def cloud_unique_id_from_data(data: Mapping[str, Any]) -> str | None:
    """Return the canonical cloud account+plant identity stored in entry data."""
    username = data.get(CONF_USERNAME)
    plant_id = data.get(CONF_PLANT_ID)
    if not isinstance(username, str) or not username or plant_id is None:
        return None

    normalized_plant_id = str(plant_id)
    if not normalized_plant_id:
        return None
    return build_unique_id("http", username=username, plant_id=normalized_plant_id)


def find_config_entry_identity_conflicts(
    hass: HomeAssistant,
    unique_id: str,
    *,
    cloud_unique_id: str | None = None,
    exclude_entry_id: str | None = None,
    include_ignored: bool = True,
) -> list[ConfigEntry]:
    """Find entries that already own a prospective local or cloud identity.

    Exact unique-ID matching protects every connection mode. For cloud entries,
    comparing canonical identity derived from data also catches legacy HYBRID IDs
    that still carry the old ``hybrid_`` prefix.

    ``include_ignored=False`` skips ``SOURCE_IGNORE`` entries. A user-started
    setup passes it, as Home Assistant's ``_abort_if_unique_id_configured``
    does, because an ignored entry is replaced by that setup rather than
    owning the identity.
    """
    conflicts: list[ConfigEntry] = []
    for entry in hass.config_entries.async_entries(
        DOMAIN, include_ignore=include_ignored
    ):
        if entry.entry_id == exclude_entry_id:
            continue
        if entry.unique_id == unique_id or (
            cloud_unique_id is not None
            and cloud_unique_id_from_data(entry.data) == cloud_unique_id
        ):
            conflicts.append(entry)
    return conflicts


def config_entry_device_serials(hass: HomeAssistant, entry: ConfigEntry) -> set[str]:
    """Recover device ownership even when an older cloud entry is not loaded."""
    serials = {
        serial
        for serial in entry.data.get(CONF_CLOUD_DEVICE_SERIALS, [])
        if isinstance(serial, str) and serial
    }
    serials.update(
        transport["serial"]
        for transport in entry.data.get(CONF_LOCAL_TRANSPORTS, [])
        if transport.get("serial")
    )
    if serial := entry.data.get(CONF_INVERTER_SERIAL):
        serials.add(serial)
    for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id):
        serials.update(
            identifier for domain, identifier in device.identifiers if domain == DOMAIN
        )
    return serials


def find_serial_conflict(
    hass: HomeAssistant,
    serials: set[str],
    exclude_entry_id: str | None = None,
) -> tuple[str, str] | None:
    """Check if any serial is already configured in another config entry."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.entry_id == exclude_entry_id:
            continue

        # Check single-inverter entries (Modbus/Dongle)
        entry_serial = entry.data.get(CONF_INVERTER_SERIAL, "")
        if entry_serial and entry_serial in serials:
            return (entry_serial, entry.title)

        # Check multi-inverter entries (Hybrid/Local with transport list)
        local_transports = entry.data.get(CONF_LOCAL_TRANSPORTS, [])
        for transport in local_transports:
            transport_serial = transport.get("serial", "")
            if transport_serial and transport_serial in serials:
                return (transport_serial, entry.title)

    return None


def find_plant_by_id(
    plants: list[dict[str, Any]] | None, plant_id: str
) -> dict[str, Any] | None:
    """Find a plant in the plants list by its ID."""
    if not plants:
        return None
    return next((p for p in plants if str(p.get("plantId")) == str(plant_id)), None)


def migrate_legacy_entry(data: dict[str, Any]) -> dict[str, Any]:
    """Migrate a legacy modbus/dongle config entry to the unified local format."""
    connection_type = data.get(CONF_CONNECTION_TYPE, "")
    if connection_type not in ("modbus", "dongle"):
        return data

    migrated = dict(data)
    serial = migrated.pop(CONF_INVERTER_SERIAL, "")
    # Picked by hand in version 1, often left at the default. The integration
    # stores the family of the live type code instead (store_type_codes).
    migrated.pop(CONF_INVERTER_FAMILY, None)

    if connection_type == "modbus":
        transport: dict[str, Any] = {
            "transport_type": "modbus_tcp",
            "serial": serial,
            "host": migrated.pop(CONF_MODBUS_HOST, ""),
            "port": migrated.pop(CONF_MODBUS_PORT, 502),
            "unit_id": migrated.pop(CONF_MODBUS_UNIT_ID, 1),
        }
    else:
        # dongle
        transport = {
            "transport_type": "wifi_dongle",
            "serial": serial,
            "host": migrated.pop(CONF_DONGLE_HOST, ""),
            "port": migrated.pop(CONF_DONGLE_PORT, 8000),
            "dongle_serial": migrated.pop(CONF_DONGLE_SERIAL, ""),
        }

    migrated[CONF_CONNECTION_TYPE] = CONNECTION_TYPE_LOCAL
    migrated[CONF_LOCAL_TRANSPORTS] = [transport]

    _LOGGER.info(
        "Migrated legacy %s entry (serial=%s) to unified local format",
        connection_type,
        serial,
    )
    return migrated


def family_from_device_type_code(device_type_code: Any) -> str | None:
    """Return pylxpweb's inverter family for a raw device type code.

    The device type code (holding register 19) is classified by pylxpweb's
    ``DEVICE_TYPE_CODE_TO_FAMILY`` — the same table pylxpweb uses at runtime
    to auto-correct a transport's register map. Deriving the family here,
    instead of keeping a second hard-coded list, keeps local discovery and the
    stored config entry in step with the library (issue #739: code 38, a
    6000XP variant, was missing from the integration's own table).

    Args:
        device_type_code: Raw HOLD_DEVICE_TYPE_CODE value.

    Returns:
        Family string (e.g. ``"EG4_OFFGRID"``), or None when the code is not
        an int or pylxpweb does not map it (GridBOSS, unknown variants).
    """
    if isinstance(device_type_code, bool) or not isinstance(device_type_code, int):
        return None

    from pylxpweb.devices.inverters import DEVICE_TYPE_CODE_TO_FAMILY

    family = DEVICE_TYPE_CODE_TO_FAMILY.get(device_type_code)
    return None if family is None else str(family.value)


def family_to_store(device_type_code: Any) -> str | None:
    """Return the family to store with a live type code, or None to store neither.

    Only codes that are known to belong to an inverter count: 0, a GridBOSS and
    codes that pylxpweb does not know must never replace a stored code.
    """
    if device_type_code == DEVICE_TYPE_CODE_SNA_PRO_EU:
        return INVERTER_FAMILY_UNKNOWN  # known, but without a family on purpose
    return family_from_device_type_code(device_type_code)


def store_type_codes(
    data: Mapping[str, Any], type_codes: Mapping[str, tuple[int, str]]
) -> dict[str, Any]:
    """Return entry data with these live type codes and their families.

    Each comes with the live firmware version, because some rules need both. An
    older version stays only if the live one is unknown and the code is the same.
    """
    transports = []
    for transport in data.get(CONF_LOCAL_TRANSPORTS, []):
        code, firmware = type_codes.get(str(transport.get("serial", "")), (None, ""))
        family = family_to_store(code)
        if family is not None and not transport.get("is_gridboss"):
            other_device = transport.get("device_type_code") not in (None, 0, code)
            transport = {
                **transport,
                "device_type_code": code,
                CONF_INVERTER_FAMILY: family,
            }
            transport.pop("family", None)  # an unused key of older migrations
            if known_firmware_version({"firmware_version": firmware}):
                transport["firmware_version"] = firmware
            elif other_device:
                transport.pop("firmware_version", None)
        transports.append(transport)
    return {**data, CONF_LOCAL_TRANSPORTS: transports}


def correct_stored_inverter_families(
    data: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, list[tuple[str, str, str, int]]]:
    """Correct stored local-transport families that contradict their type code.

    Entries discovered before issue #739 was fixed stored ``EG4_HYBRID`` (the
    discovery default for unrecognized codes) for devices pylxpweb classifies
    differently, e.g. a 6000XP reporting device type code 38. pylxpweb fixes
    the register map at runtime, but the integration's static first refresh,
    entity creation and registry cleanups read the stored family.

    Only the ``inverter_family`` value of a transport whose stored
    ``device_type_code`` pylxpweb positively maps is rewritten. Serials,
    models, unique IDs and every other key are left untouched, so devices,
    entities and history are preserved. Codes pylxpweb does not map, GridBOSS
    transports, and transports without a stored code are never changed. A
    legacy alias of the correct family (``SNA`` for ``EG4_OFFGRID``) is not a
    contradiction and is left as stored.

    Args:
        data: Config entry data.

    Returns:
        ``(new_data, corrections)`` where ``new_data`` is None when nothing
        needs to change and ``corrections`` lists
        ``(serial, stored_family, corrected_family, device_type_code)``.
    """
    transports = data.get(CONF_LOCAL_TRANSPORTS)
    if not isinstance(transports, list):
        return None, []

    corrections: list[tuple[str, str, str, int]] = []
    new_transports: list[Any] = []
    for transport in transports:
        if not isinstance(transport, Mapping) or transport.get("is_gridboss"):
            new_transports.append(transport)
            continue
        device_type_code = transport.get("device_type_code")
        expected = family_from_device_type_code(device_type_code)
        stored = str(transport.get(CONF_INVERTER_FAMILY) or DEFAULT_INVERTER_FAMILY)
        if (
            expected is None
            or not isinstance(device_type_code, int)
            or LEGACY_FAMILY_MAP.get(stored, stored) == expected
        ):
            new_transports.append(transport)
            continue
        corrected = dict(transport)
        corrected[CONF_INVERTER_FAMILY] = expected
        new_transports.append(corrected)
        corrections.append(
            (
                str(transport.get("serial", "")),
                stored,
                expected,
                device_type_code,
            )
        )

    if not corrections:
        return None, []

    new_data = dict(data)
    new_data[CONF_LOCAL_TRANSPORTS] = new_transports
    return new_data, corrections
