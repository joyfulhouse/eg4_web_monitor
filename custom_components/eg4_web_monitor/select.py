"""Select platform for EG4 Web Monitor integration."""

import asyncio
import logging
from typing import Any

from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from pylxpweb import OperatingMode

from . import EG4ConfigEntry
from .const import (
    DEVICE_TYPE_GRIDBOSS,
    INVERTER_FAMILY_EG4_OFFGRID,
    PARAM_FUNC_BAT_CHARGE_CONTROL,
    PARAM_FUNC_BAT_DISCHARGE_CONTROL,
    PARAM_HOLD_PV_INPUT_MODE,
)
from .control_discovery import setup_control_entity_discovery
from .coordinator import EG4DataUpdateCoordinator
from .base_entity import EG4BaseSelect, _get_model_from_coordinator
from .smart_port_devices import PORT_MODE_SELECT_NAME, note_port_mode_written
from .smart_port_options import create_port_option_entities
from .utils import (
    PVInputModeObservation,
    async_write_with_cloud_fallback,
    PV_INPUT_MODE_OFFGRID_REFUSAL,
    PV_INPUT_MODE_PORTAL_HINT,
    PV_INPUT_MODE_REGISTER,
    PV_INPUT_MODE_UNKNOWN_OUTCOME,
    control_target,
    decode_pv_input_mode,
    displayed_pv_input_mode,
    create_device_info,
    generate_unique_id,
    is_supported_control_model,
)

_LOGGER = logging.getLogger(__name__)


def _get_model(
    coordinator: EG4DataUpdateCoordinator, serial: str, default: str = "Unknown"
) -> str:
    """Get device model from coordinator, with custom default."""
    model = _get_model_from_coordinator(coordinator, serial)
    return model if model != "Unknown" else default


# Silver tier requirement: Specify parallel update count
MAX_PARALLEL_UPDATES = 2

# Operating mode options (FUNC_SET_TO_STANDBY: true = Normal, false = Standby)
OPERATING_MODE_OPTIONS = ["Normal", "Standby"]

# PV Input Mode options (register 20, HOLD_PV_INPUT_MODE)
# Maps display label -> raw register value
PV_INPUT_MODE_OPTIONS = [
    "NO PV",
    "PV1",
    "PV2",
    "PV3",
    "PV1 & PV2",
    "PV1 & PV3",
    "PV2 & PV3",
    "PV1 & PV2 & PV3",
]
# Bidirectional mapping: label <-> register value
PV_INPUT_MODE_TO_VALUE = {label: idx for idx, label in enumerate(PV_INPUT_MODE_OPTIONS)}
PV_INPUT_VALUE_TO_MODE = {idx: label for idx, label in enumerate(PV_INPUT_MODE_OPTIONS)}

# Off-grid inverters, display only. 4 means two separate inputs in Luxpower's list
# for two-input models and in the 12000XP's menu. The other names are the 12000XP's own
# (firmware CEAA); 1 and 2 have none. See PV_INPUT_MODE_OFFGRID_REFUSAL.
PV_INPUT_OFFGRID_VALUE_TO_MODE = {4: "PV1 & PV2"}
PV_INPUT_12000XP_VALUE_TO_MODE = {
    0: "DC source input",
    3: "Same for 2 MPPTs",
    4: "PV1 & PV2",
}


# Smart Port mode options (GridBOSS holding register 20, bit-packed 2 bits per port)
SMART_PORT_MODE_OPTIONS = ["Unused", "Smart Load", "AC Couple"]
SMART_PORT_MODE_TO_VALUE = {
    label: idx for idx, label in enumerate(SMART_PORT_MODE_OPTIONS)
}
# Sensor status labels → select display labels
_STATUS_TO_SELECT = {
    "unused": "Unused",
    "smart_load": "Smart Load",
    "ac_couple": "AC Couple",
}
_SELECT_TO_STATUS = {label: status for status, label in _STATUS_TO_SELECT.items()}


def _create_select_entities(
    coordinator: EG4DataUpdateCoordinator,
) -> list[EG4BaseSelect]:
    """Build controls applicable to the coordinator's current capabilities."""
    entities: list[EG4BaseSelect] = []

    if not coordinator.data or "devices" not in coordinator.data:
        return entities

    # Create select entities for compatible devices
    for serial, device_data in coordinator.data["devices"].items():
        device_type = device_data.get("type", "unknown")
        _LOGGER.debug("Processing device %s with type: %s", serial, device_type)

        # Only create selects for standard inverters (not GridBOSS)
        if device_type == "inverter":
            # Get device model for compatibility check
            model = device_data.get("model", "Unknown")

            _LOGGER.debug(
                "Evaluating select compatibility: device=%s, model=%s, family=%s",
                serial,
                model,
                (device_data.get("features") or {}).get("inverter_family"),
            )

            # By detected family and type code, never by model name (#259).
            if is_supported_control_model(device_data):
                # Add operating mode select
                entities.append(
                    EG4OperatingModeSelect(coordinator, serial, device_data)
                )
                # Add PV input mode select
                entities.append(EG4PVInputModeSelect(coordinator, serial, device_data))
                # Add battery charge/discharge control mode selects (SOC vs Voltage)
                entities.append(
                    EG4BatteryChargeControlSelect(coordinator, serial, device_data)
                )
                entities.append(
                    EG4BatteryDischargeControlSelect(coordinator, serial, device_data)
                )
                _LOGGER.debug(
                    "Added operating mode, PV input mode, and battery control "
                    "selects for device %s (%s)",
                    serial,
                    model,
                )
            else:
                _LOGGER.debug(
                    "Skipping select for device %s (%s) - unsupported model",
                    serial,
                    model,
                )
        elif device_type == DEVICE_TYPE_GRIDBOSS:
            for port in range(1, 5):
                entities.append(
                    EG4SmartPortModeSelect(coordinator, serial, device_data, port)
                )
            _LOGGER.debug("Added 4 smart port mode selects for GridBOSS %s", serial)
        else:
            _LOGGER.debug(
                "Skipping device %s - not an inverter or GridBOSS (type: %s)",
                serial,
                device_type,
            )

    # Per-port smart port options (GridBOSS with a local transport only).
    entities.extend(create_port_option_entities(coordinator, "select"))

    return entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EG4ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up and continuously converge EG4 select entities."""
    coordinator: EG4DataUpdateCoordinator = entry.runtime_data
    setup_control_entity_discovery(
        hass,
        entry,
        coordinator,
        async_add_entities,
        lambda: _create_select_entities(coordinator),
        platform="select",
    )


class EG4OperatingModeSelect(EG4BaseSelect):
    """Select to control operating mode (Normal/Standby)."""

    def __init__(
        self,
        coordinator: EG4DataUpdateCoordinator,
        serial: str,
        device_data: dict[str, Any],
    ) -> None:
        """Initialize the operating mode select."""
        super().__init__(coordinator, serial)

        # Get device model using shared utility
        self._model = _get_model(coordinator, serial)

        # Unique ID
        self._attr_unique_id = generate_unique_id(serial, "operating_mode")

        # Set device attributes
        # Modern entity naming - let Home Assistant combine device name + entity name
        self._attr_has_entity_name = True
        self._attr_name = "Operating Mode"
        self._attr_icon = "mdi:power-settings"
        self._attr_options = OPERATING_MODE_OPTIONS

        # Device info for grouping using consolidated utility
        self._attr_device_info = create_device_info(serial, self._model)

    @property
    def current_option(self) -> str | None:
        """Return the current operating mode."""
        # Use optimistic state if available (for immediate UI feedback)
        if self._optimistic_state is not None:
            return self._optimistic_state

        # Try to get the current mode from coordinator data
        # Based on user clarification: FUNC_SET_TO_STANDBY parameter mapping:
        # - true = Normal mode
        # - false = Standby mode
        if self.coordinator.data and "parameters" in self.coordinator.data:
            device_params = self.coordinator.data["parameters"].get(self._serial, {})
            standby_status = device_params.get("FUNC_SET_TO_STANDBY")
            if standby_status is not None:
                # FUNC_SET_TO_STANDBY true = Normal, false = Standby
                return "Normal" if standby_status else "Standby"

        # Unknown until FUNC_SET_TO_STANDBY has been read (#765): a missing
        # or partial parameter block must not present a confident "Normal".
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra state attributes."""
        attributes = {}

        # Add device serial for reference
        attributes["device_serial"] = self._serial

        # Add optimistic state indicator for debugging
        if self._optimistic_state is not None:
            attributes["optimistic_state"] = self._optimistic_state

        # Add any relevant parameter information if available
        if self.coordinator.data and "parameters" in self.coordinator.data:
            device_params = self.coordinator.data["parameters"].get(self._serial, {})
            standby_status = device_params.get("FUNC_SET_TO_STANDBY")
            if standby_status is not None:
                attributes["standby_parameter"] = standby_status

        return attributes if attributes else None

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self._control_device_available()

    async def async_select_option(self, option: str) -> None:
        """Change the operating mode using device object method."""
        if option not in OPERATING_MODE_OPTIONS:
            _LOGGER.error("Invalid operating mode option: %s", option)
            return

        _LOGGER.debug(
            "Setting operating mode to %s for device %s", option, self._serial
        )

        # Set optimistic state immediately for UI responsiveness
        pre_write_state = self._begin_optimistic_write(option)

        try:
            # Get inverter device object
            inverter = self.coordinator.get_inverter_object(self._serial)
            if not inverter:
                raise HomeAssistantError(f"Inverter {self._serial} not found")

            # Use device object convenience method
            # Convert string to OperatingMode enum
            mode_value = OperatingMode[
                option.upper()
            ]  # "Normal" -> NORMAL, "Standby" -> STANDBY
            success = await inverter.set_operating_mode(mode_value)
            if not success:
                raise HomeAssistantError(f"Failed to set operating mode to {option}")

        except Exception as e:
            _LOGGER.error(
                "Failed to set operating mode to %s for device %s: %s",
                option,
                self._serial,
                e,
            )
            # Revert optimistic state on error
            self._end_retention()
            self.async_write_ha_state()
            raise

        _LOGGER.info(
            "Successfully set operating mode to %s for device %s",
            option,
            self._serial,
        )
        await self._settle_acknowledged_write(
            f"operating mode to {option}",
            pre_write_state,
            lambda: self.coordinator.async_refresh_device_parameters(self._serial),
        )


class EG4PVInputModeSelect(EG4BaseSelect):
    """Select to control PV Input Mode (which MPPT channels are active).

    Controls holding register 20 (HOLD_PV_INPUT_MODE), values 0-7.
    Model-dependent — not all inverters have 3 MPPT channels.
    Written over a WiFi dongle, or through the portal on cloud-only installs.
    Never written on EG4 off-grid inverters, whose values mean other things
    (``PV_INPUT_MODE_OFFGRID_REFUSAL``); they show only names known to be right.

    Fail-closed (#798). A write replaces the whole register, and on some
    units (LXP-LB-BR) the register holds values outside 0-7 whose layout is
    undocumented, so:

    - an unrecognized or unread value shows as unknown (ahead of any
      optimistic value), exposes the raw word as attributes, and blocks
      every write, local and cloud;
    - with a local transport configured (LOCAL or HYBRID) the mode is
      written ONLY locally, over a WiFi dongle, which sends each write once
      (Modbus connections are refused), and only to models whose register
      layout is known (``pv_input_mode_local_refusal``). Each local write re-reads the register on its bus lease right before writing, so
      no cached or displayed value ever authorizes a write;
    - there is no cloud fallback: a portal read of the raw word is not shown
      to be current when the inverter's local link has just failed, and only
      a current raw word may authorize a write;
    - the local write is verified by a readback on that lease, never by the
      shared parameter cache; anything but a match raises, and is never
      retried;
    - an unrecognized word from a local read (a poll or a write's own
      read) is kept for display and the pre-check until a newer local read
      returns a known mode; a cloud read never clears it. This is display
      and early refusal only: it can lag (a refresh that sampled the
      register before the write may install after it), which is why it
      never authorizes anything;
    - cloud-only installs write through the portal, which encodes the
      register itself. The portal is asked for the current mode first, which
      also renews an expired session, and then gets exactly one write request.
      If that fails, the outcome is unknown and it is not repeated.
    """

    def __init__(
        self,
        coordinator: EG4DataUpdateCoordinator,
        serial: str,
        device_data: dict[str, Any],
    ) -> None:
        """Initialize the PV input mode select."""
        super().__init__(coordinator, serial)

        # Get device model using shared utility
        self._model = _get_model(coordinator, serial)

        # Unique ID
        self._attr_unique_id = generate_unique_id(serial, "pv_input_mode")

        # Set device attributes
        self._attr_has_entity_name = True
        self._attr_name = "PV Input Mode"
        self._attr_entity_category = EntityCategory.CONFIG
        self._attr_icon = "mdi:solar-panel"

        # Device info for grouping using consolidated utility
        self._attr_device_info = create_device_info(serial, self._model)

        # Unrecognized word from a same-lease read, and the newest local
        # parameter read generation when it was seen (0: none known).
        self._live_unknown_raw: int | None = None
        self._live_unknown_generation = 0
        # Where the kept word came from: "poll" (a local parameter read) or
        # "write_read" (a write's own same-lease read or readback).
        self._live_unknown_source = "poll"

    def _device(self) -> dict[str, Any]:
        """This inverter's current coordinator data."""
        devices = (self.coordinator.data or {}).get("devices") or {}
        return devices.get(self._serial) or {}

    def _is_off_grid(self) -> bool:
        """Whether this is an EG4 off-grid inverter, by its detected family."""
        features = self._device().get("features") or {}
        return bool(features.get("inverter_family") == INVERTER_FAMILY_EG4_OFFGRID)

    def _labels(self) -> dict[int, str]:
        """The register values with a known name on this inverter."""
        if not self._is_off_grid():
            return PV_INPUT_VALUE_TO_MODE
        if str(self._device().get("firmware_version")).upper().startswith("CEAA-"):
            return PV_INPUT_12000XP_VALUE_TO_MODE
        return PV_INPUT_OFFGRID_VALUE_TO_MODE

    @property
    def options(self) -> list[str]:
        """The names this inverter's values can have."""
        return list(self._labels().values())

    def _raw_mode_value(self) -> Any:
        """Return the cached raw HOLD_PV_INPUT_MODE value, or None."""
        if self.coordinator.data and "parameters" in self.coordinator.data:
            device_params = self.coordinator.data["parameters"].get(self._serial) or {}
            return device_params.get(PARAM_HOLD_PV_INPUT_MODE)
        return None

    def _local_read_generation(self) -> int | None:
        """Generation of a current, local-sourced cached H20, or None.

        Uses pylxpweb's parameter freshness, which vouches only for the dict
        the library installed (None once anything else changed it). A read
        flagged ``write_during_read`` may predate a write, so it does not
        count.
        """
        freshness_of = getattr(self.coordinator, "parameter_freshness", None)
        freshness: Any = freshness_of(self._serial) if callable(freshness_of) else None
        observe = getattr(freshness, "observation", None)
        if not callable(observe):
            return None
        observation = observe(PARAM_HOLD_PV_INPUT_MODE)
        if observation is None or getattr(observation, "source", None) != "local":
            return None
        if not freshness.is_current(PARAM_HOLD_PV_INPUT_MODE):
            return None
        generation = getattr(observation, "generation", None)
        last = freshness.last_read
        if type(generation) is not int or (
            last.generation == generation and last.write_during_read
        ):
            return None
        return generation

    def _note_live_unknown(self, raw: int) -> None:
        """Keep an unrecognized same-lease word until a newer local read."""
        self._live_unknown_raw = raw
        self._live_unknown_source = "write_read"
        self._live_unknown_generation = self._local_read_generation() or 0

    def _live_unknown(self) -> int | None:
        """The kept unrecognized local word, until a newer local known mode.

        A current local read that is itself unrecognized (a poll as well as
        a write's own read) becomes the kept word. Only a newer local read
        with a known mode clears it; cloud reads are ignored.
        """
        generation = self._local_read_generation()
        if generation is not None and generation > self._live_unknown_generation:
            raw = self._raw_mode_value()
            if decode_pv_input_mode(raw) is None:
                if type(raw) is int:
                    self._live_unknown_raw = raw
                    self._live_unknown_source = "poll"
                    self._live_unknown_generation = generation
            else:
                self._live_unknown_raw = None
                self._live_unknown_generation = generation
        return self._live_unknown_raw

    def _unknown_raw(self) -> tuple[bool, Any]:
        """``(True, raw)`` when the current value is unknown, else (False, raw)."""
        live = self._live_unknown()
        if live is not None:
            return True, live
        raw = self._raw_mode_value()
        return decode_pv_input_mode(raw) is None, raw

    def _displayed_mode(self, raw: Any) -> int | None:
        """The mode to show for an unrecognized word, or None."""
        return displayed_pv_input_mode(
            raw,
            control_target(self.coordinator, self._serial),
            self._device().get("firmware_version"),
        )

    @property
    def current_option(self) -> str | None:
        """Return the current PV input mode (None when unrecognized).

        A word that blocks writes can still have a known mode for display
        (``displayed_pv_input_mode``). The word may be an older local read that
        cloud reads don't clear, so its mode is shown only while the cached
        value agrees: the mode can have been changed in the portal since.

        An unknown device value takes precedence over an optimistic option:
        the pre-write check saw a recognized value, so an unknown one now
        came from a read after it.
        """
        unknown, raw = self._unknown_raw()
        if unknown:
            shown = self._displayed_mode(raw)
            cached = self._raw_mode_value()
            cached_mode = decode_pv_input_mode(cached)
            if cached_mode is None:
                cached_mode = self._displayed_mode(cached)
            if shown is None or shown != cached_mode:
                return None
            return PV_INPUT_VALUE_TO_MODE[shown]
        if self._optimistic_state is not None:
            return self._optimistic_state
        mode = decode_pv_input_mode(raw)
        return None if mode is None else self._labels().get(mode)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose the raw word so an unknown state is diagnosable.

        ``raw_value_recognized`` is about the whole word, so it stays False
        for one whose mode is known but whose other bits are not.

        None when nothing has been read. ``raw_value_source`` says whether
        the word is the cached parameter or a write's own same-lease read.
        """
        live = self._live_unknown()
        raw = live if live is not None else self._raw_mode_value()
        if raw is None:
            return None
        attributes: dict[str, Any] = {
            "raw_value": raw,
            "raw_value_recognized": decode_pv_input_mode(raw) in self._labels(),
            "raw_value_source": (
                self._live_unknown_source if live is not None else "cache"
            ),
        }
        if type(raw) is int:
            attributes["raw_value_hex"] = f"0x{raw & 0xFFFF:04X}"
        return attributes

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self._control_device_available()

    def _refusal(self, option: str, raw: Any) -> HomeAssistantError:
        """Log and build the fail-closed refusal for an unknown current value."""
        if raw is None:
            reason = "its current value has not been read yet"
        elif self._displayed_mode(raw) is not None:
            reason = (
                f"register 20 holds {raw} (0x{raw:04X}), the mode plus a value "
                "whose meaning is not known"
            )
        else:
            reason = (
                f"register 20 holds unrecognized raw value {raw!r} "
                "(not a known mode 0-7)"
            )
        _LOGGER.warning(
            "Refusing to set PV input mode to %s for device %s: %s; writes "
            "stay blocked until the value is understood (#798)",
            option,
            self._serial,
            reason,
        )
        return HomeAssistantError(
            f"PV input mode not changed: {reason}. Writing would replace the "
            "whole register and could overwrite settings this integration "
            f"does not understand. {PV_INPUT_MODE_PORTAL_HINT}"
        )

    def _refuse_off_grid(self) -> None:
        """Raise on an off-grid inverter: no route may change its mode."""
        if self._is_off_grid():
            raise HomeAssistantError(
                f"PV input mode not changed: {PV_INPUT_MODE_OFFGRID_REFUSAL}. "
                f"{PV_INPUT_MODE_PORTAL_HINT}"
            )

    def _local_configured(self) -> bool:
        """Whether this inverter has a local transport, attached or configured."""
        return bool(
            self.coordinator.has_local_transport(self._serial)
            or self.coordinator.has_configured_local_transport(self._serial)
        )

    def _abandon_optimism(self) -> None:
        """Drop the optimistic option and publish the device's value."""
        self._end_retention()
        self.async_write_ha_state()

    async def _settle(
        self, option: str, pre_write_state: str | None, *, verified: bool = False
    ) -> None:
        """Post-write refresh, claiming no more than ``verified`` established.

        ``verified`` means the write's own readback matched. A failed refresh
        then leaves only other values stale, and the log must not question the
        write. Otherwise the portal accepted the write but nothing confirmed it;
        the shared
        ``_settle_acknowledged_write`` would log "the write itself succeeded",
        which is not established here. An
        unknown value after the refresh clears any optimism; a completed
        refresh publishes device data; otherwise the requested option is
        retained (bounded TTL) as acknowledged-but-unconfirmed.
        """
        action = f"PV input mode to {option}"
        try:
            refreshed = (
                await self.coordinator.async_refresh_device_parameters(self._serial)
            ) is True
        except Exception as err:  # noqa: BLE001 - never fail an acked write
            refreshed = False
            _LOGGER.warning(
                "Parameter refresh after %s for device %s failed: %s",
                action,
                self._serial,
                err,
            )
        if self._unknown_raw()[0]:
            self._abandon_optimism()
            return
        if refreshed:
            self._clear_optimistic()
        else:
            _LOGGER.warning(
                "Parameter refresh after %s for device %s did not complete; %s",
                action,
                self._serial,
                "the new mode was read back, but other values may be out of date"
                if verified
                else "the write was acknowledged but is not confirmed",
            )
            self._arm_retention(action, pre_write_state)
        self.async_write_ha_state()

    async def async_select_option(self, option: str) -> None:
        """Change the PV input mode over a WiFi dongle or through the portal."""
        self._refuse_off_grid()
        if option not in PV_INPUT_MODE_TO_VALUE:
            raise HomeAssistantError(f"Invalid PV input mode: {option}")

        int_value = PV_INPUT_MODE_TO_VALUE[option]

        # Cheap pre-check on the kept and cached values; the local path
        # re-checks a fresh read under the bus lease, the cloud path
        # re-checks here again.
        unknown, current_raw = self._unknown_raw()
        if unknown:
            raise self._refusal(option, current_raw)

        if self._local_configured() and not self.coordinator.has_local_transport(
            self._serial
        ):
            raise HomeAssistantError(
                "PV input mode can only be changed over this inverter's local "
                "connection, which is not attached right now. "
                f"{PV_INPUT_MODE_PORTAL_HINT}"
            )

        _LOGGER.info(
            "Setting PV input mode to %s (%d) for device %s",
            option,
            int_value,
            self._serial,
        )

        # Set optimistic state immediately for UI responsiveness
        pre_write_state = self._begin_optimistic_write(option)
        try:
            await self._write_and_verify(option, int_value, pre_write_state)
        except asyncio.CancelledError:
            # Retention is only armed by a completed settle; a cancelled call
            # would otherwise leave an optimistic option nothing clears.
            self._abandon_optimism()
            raise

    async def _write_and_verify(
        self, option: str, int_value: int, pre_write_state: str | None
    ) -> None:
        """Route the write, then verify or settle it (see the class doc)."""
        observation = PVInputModeObservation()
        cloud_written = False
        local_configured = self._local_configured()

        async def _local_write() -> None:
            await self.coordinator.write_pv_input_mode_verified(
                self._serial, int_value, observation
            )

        async def _cloud_write() -> None:
            nonlocal cloud_written
            if observation.refused:
                raise self._refusal(option, observation.before)
            if observation.dispatched:
                # The frame went out; without an acknowledgement the
                # inverter may still have applied it. Never write twice.
                raise HomeAssistantError(PV_INPUT_MODE_UNKNOWN_OUTCOME)
            # A refresh during a failed local attempt may have published an
            # unrecognized value since the pre-check.
            unknown, latest_raw = self._unknown_raw()
            if unknown:
                raise self._refusal(option, latest_raw)
            client = self.coordinator.require_client()
            # A single-attempt write does not log in again when the portal
            # rejects the session, so this read comes first: it does.
            try:
                current = await client.api.control.read_parameters(
                    self._serial, PV_INPUT_MODE_REGISTER, 1, use_cache=False
                )
            except Exception as err:
                raise HomeAssistantError(
                    "PV input mode not changed: its current value could not be "
                    f"read from the portal ({err})"
                ) from err
            current_raw = current.parameters.get(PARAM_HOLD_PV_INPUT_MODE)
            if decode_pv_input_mode(current_raw) is None:
                raise self._refusal(option, current_raw)
            # The family may have been detected during that read.
            self._refuse_off_grid()
            try:
                result = await client.api.control.write_parameter(
                    self._serial,
                    PARAM_HOLD_PV_INPUT_MODE,
                    str(int_value),
                    single_attempt=True,
                )
            except Exception as err:
                raise HomeAssistantError(
                    f"{PV_INPUT_MODE_UNKNOWN_OUTCOME} ({err})"
                ) from err
            if not result.success:
                raise HomeAssistantError(PV_INPUT_MODE_UNKNOWN_OUTCOME)
            cloud_written = True

        try:
            # No ``local_values``: a cloud fallback must not seed the shared
            # cache with the written value, where it could mask a fresh local
            # read of an unrecognized word during the seed settle window.
            await async_write_with_cloud_fallback(
                self.coordinator,
                self._serial,
                f"PV input mode to {option}",
                local_write=_local_write,
                # LOCAL/HYBRID: no cloud fallback (see the class doc).
                cloud_write=None if local_configured else _cloud_write,
            )
        except Exception as e:
            if (
                observation.refused
                and observation.before is not None
                and decode_pv_input_mode(observation.before) is None
            ):
                self._note_live_unknown(observation.before)
            _LOGGER.error(
                "Failed to set PV input mode to %s for device %s: %s",
                option,
                self._serial,
                e,
            )
            self._abandon_optimism()
            raise

        if cloud_written:
            # The portal acknowledged the edit. It encodes the register
            # itself, and nothing local was read on this route.
            _LOGGER.info(
                "Cloud API accepted PV input mode %s for device %s",
                option,
                self._serial,
            )
            await self._settle(option, pre_write_state)
            return

        # Only a matching readback is success on an enumerated select: no
        # quiet firmware clamp (#798), and no trust in the acknowledgement.
        readback = observation.after
        if readback is None or decode_pv_input_mode(readback) != int_value:
            if readback is not None and decode_pv_input_mode(readback) is None:
                self._note_live_unknown(readback)
            self._abandon_optimism()
            message = (
                PV_INPUT_MODE_UNKNOWN_OUTCOME
                if readback is None
                else f"PV input mode not applied: wrote {int_value} ({option}) but "
                f"register 20 reads back {readback!r}"
            )
            _LOGGER.warning("Device %s: %s", self._serial, message)
            # Best effort: publish the device's actual value.
            try:
                await self.coordinator.async_refresh_device_parameters(self._serial)
            except Exception as err:  # noqa: BLE001 - must not hide the outcome
                _LOGGER.debug("Refresh for %s failed: %s", self._serial, err)
            self.async_write_ha_state()
            raise HomeAssistantError(message)

        _LOGGER.info(
            "Successfully set PV input mode to %s for device %s (read back %d)",
            option,
            self._serial,
            readback,
        )
        await self._settle(option, pre_write_state, verified=True)


class EG4SmartPortModeSelect(EG4BaseSelect):
    """Select for GridBOSS port configuration, not load pause/resume.

    Controls holding register 20 (bit-packed, 2 bits per port).
    Supports both local Modbus and cloud API write paths.
    """

    def __init__(
        self,
        coordinator: EG4DataUpdateCoordinator,
        serial: str,
        device_data: dict[str, Any],
        port: int,
    ) -> None:
        """Initialize the smart port mode select."""
        super().__init__(coordinator, serial)
        self._port = port

        # Get device model using shared utility
        self._model = _get_model(coordinator, serial, default="GridBOSS")

        self._attr_unique_id = generate_unique_id(serial, f"smart_port{port}_mode")

        self._attr_has_entity_name = True
        self._attr_entity_category = EntityCategory.CONFIG
        self._attr_icon = "mdi:electric-switch"
        self._attr_options = SMART_PORT_MODE_OPTIONS

        # The select lives on its port's own device, where the port number in
        # the name would be redundant; the GridBOSS device is only a fallback
        # for a GridBOSS the coordinator no longer reports.
        self._use_port_device = (
            coordinator.get_smart_port_device_info(serial, port) is not None
        )
        self._gridboss_device_info = create_device_info(serial, self._model)
        if self._use_port_device:
            self._attr_name = PORT_MODE_SELECT_NAME
        else:
            self._attr_name = f"Smart Port {port} Mode"

    @property
    def device_info(self) -> DeviceInfo | None:
        """Return the port device (resolved per add), else the GridBOSS."""
        if self._use_port_device:
            return self.coordinator.get_smart_port_device_info(self._serial, self._port)
        return self._gridboss_device_info

    @property
    def current_option(self) -> str | None:
        """Return the current smart port mode."""
        if self._optimistic_state is not None:
            return self._optimistic_state

        if self.coordinator.data and "devices" in self.coordinator.data:
            sensors = (
                self.coordinator.data["devices"]
                .get(self._serial, {})
                .get("sensors", {})
            )
            status_label = sensors.get(f"smart_port{self._port}_status")
            if status_label is not None:
                return _STATUS_TO_SELECT.get(str(status_label))

        return None

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self._control_device_available(DEVICE_TYPE_GRIDBOSS)

    async def async_select_option(self, option: str) -> None:
        """Change the smart port mode via local Modbus or cloud API."""
        if option not in SMART_PORT_MODE_TO_VALUE:
            raise HomeAssistantError(f"Invalid smart port mode: {option}")

        # Keep Unused readable, but reject its write before optimistic state or
        # routing: mode readback cannot detect the separate enable flag (#629).
        if option == "Unused":
            # The Smart Load Enable switch exists only with a configured local
            # transport (smart_port_options.create_port_option_entities).
            enable_control = (
                "the port device's Smart Load Enable switch"
                if self.coordinator.has_configured_local_transport(self._serial)
                else "the EG4 portal"
            )
            raise HomeAssistantError(
                f"Cannot set smart port {self._port} to Unused: this can clear "
                "the port's separate Smart Load Enable flag, which changing "
                "back to Smart Load does not restore. Use the EG4 portal for "
                f"Unused configuration and {enable_control} to turn the load "
                "on or off; the mode select is not a load pause/resume control."
            )

        int_value = SMART_PORT_MODE_TO_VALUE[option]

        _LOGGER.info(
            "Setting smart port %d mode to %s (%d) for device %s",
            self._port,
            option,
            int_value,
            self._serial,
        )

        pre_write_state = self._begin_optimistic_write(option)

        try:

            async def _local_write() -> None:
                await self.coordinator.write_named_parameter(
                    f"BIT_MIDBOX_SP_MODE_{self._port}",
                    int_value,
                    serial=self._serial,
                )

            async def _cloud_write() -> None:
                client = self.coordinator.require_client()
                result = await client.api.control.set_smart_port_mode(
                    self._serial, self._port, int_value
                )
                if not result.success:
                    raise HomeAssistantError(
                        f"Failed to set smart port {self._port} mode to {option}"
                    )

            await async_write_with_cloud_fallback(
                self.coordinator,
                self._serial,
                f"smart port {self._port} mode to {option}",
                local_write=_local_write,
                cloud_write=_cloud_write,
            )
        except Exception as e:
            _LOGGER.error(
                "Failed to set smart port %d mode to %s for device %s: %s",
                self._port,
                option,
                self._serial,
                e,
            )
            self._optimistic_state = None
            self.async_write_ha_state()
            raise

        # Have the coordinator read the GridBOSS promptly (not once per dongle
        # interval) until a read confirms this mode.
        note_port_mode_written(
            self.coordinator,
            self._serial,
            self._port,
            _SELECT_TO_STATUS[option],
        )

        _LOGGER.info(
            "Successfully set smart port %d mode to %s for device %s",
            self._port,
            option,
            self._serial,
        )
        # ``async_request_refresh`` is DEBOUNCED: it returns before any new
        # data exists, so at this point the cache still holds the pre-write
        # mode with certainty. Clearing here would republish that stale value
        # for at least one transition (#362/#379), so arm retention and let
        # the refreshed tick converge it (or the TTL expire it if the port
        # never takes the mode).
        self._arm_retention(
            f"smart port {self._port} mode to {option}", pre_write_state
        )
        self.async_write_ha_state()
        await self.coordinator.async_request_refresh()


# Battery control regime options (SOC vs Voltage). Label → voltage_mode bool.
BATTERY_CONTROL_OPTIONS = ["SOC", "Voltage"]
_BATTERY_CONTROL_TO_VOLTAGE = {"SOC": False, "Voltage": True}


class EG4BatteryControlModeSelect(EG4BaseSelect):
    """Base select for the battery charge/discharge control regime.

    Controls register 179 bit 9 (charge) or bit 10 (discharge): SOC
    (closed-loop) vs Voltage (open-loop). Live read/write in all connection
    modes — usable in automations. Always created (it is the regime knob),
    unlike the SOC/Voltage limit entities which are gated by the chosen mode.
    """

    # Overridden by subclasses.
    _param_key: str = ""
    _control_name: str = ""
    _id_suffix: str = ""

    def __init__(
        self,
        coordinator: EG4DataUpdateCoordinator,
        serial: str,
        device_data: dict[str, Any],
    ) -> None:
        """Initialize the battery control mode select."""
        super().__init__(coordinator, serial)
        self._model = _get_model(coordinator, serial)

        self._attr_unique_id = generate_unique_id(serial, self._id_suffix)

        self._attr_has_entity_name = True
        self._attr_name = self._control_name
        self._attr_entity_category = EntityCategory.CONFIG
        self._attr_icon = "mdi:battery-sync"
        self._attr_options = BATTERY_CONTROL_OPTIONS

        self._attr_device_info = create_device_info(serial, self._model)

    @property
    def current_option(self) -> str | None:
        """Return the current control mode (SOC/Voltage) from polled params.

        Returns None (unknown) until reg 179 has been polled, rather than a
        misleading default — the regime mirrors live hardware state.
        """
        if self._optimistic_state is not None:
            return self._optimistic_state

        if self.coordinator.data and "parameters" in self.coordinator.data:
            params = self.coordinator.data["parameters"].get(self._serial, {})
            raw = params.get(self._param_key)
            if raw is not None:
                return "Voltage" if bool(raw) else "SOC"

        return None

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self._control_device_available()

    async def async_select_option(self, option: str) -> None:
        """Change the battery control mode via local Modbus or cloud API."""
        if option not in BATTERY_CONTROL_OPTIONS:
            raise HomeAssistantError(f"Invalid battery control mode: {option}")

        voltage_mode = _BATTERY_CONTROL_TO_VOLTAGE[option]

        _LOGGER.info(
            "Setting %s to %s for device %s",
            self._control_name,
            option,
            self._serial,
        )
        pre_write_state = self._begin_optimistic_write(option)

        try:

            async def _local_write() -> None:
                await self.coordinator.write_named_parameter(
                    self._param_key, voltage_mode, serial=self._serial
                )

            async def _cloud_write() -> None:
                client = self.coordinator.require_client()
                result = await client.api.control.control_function(
                    self._serial, self._param_key, voltage_mode
                )
                if not result.success:
                    raise HomeAssistantError(
                        f"Failed to set {self._control_name} to {option}"
                    )

            await async_write_with_cloud_fallback(
                self.coordinator,
                self._serial,
                f"{self._control_name} to {option}",
                local_write=_local_write,
                cloud_write=_cloud_write,
                local_values={self._param_key: voltage_mode},
            )
        except Exception as e:
            _LOGGER.error(
                "Failed to set %s to %s for device %s: %s",
                self._control_name,
                option,
                self._serial,
                e,
            )
            self._end_retention()
            self.async_write_ha_state()
            raise

        # The inverter firmware syncs the battery control regime across the
        # whole parallel group, so refresh ALL inverters' parameters (not
        # just this serial) so sibling Select entities and the SOC/Voltage
        # limit "is_effective" indicators reflect the propagated change
        # promptly instead of waiting for the throttled poll.
        await self._settle_acknowledged_write(
            f"{self._control_name} to {option}",
            pre_write_state,
            self.coordinator.refresh_all_device_parameters,
        )


class EG4BatteryChargeControlSelect(EG4BatteryControlModeSelect):
    """Select for battery charge control mode (register 179 bit 9)."""

    _param_key = PARAM_FUNC_BAT_CHARGE_CONTROL
    _control_name = "Battery Charge Control"
    _id_suffix = "battery_charge_control"


class EG4BatteryDischargeControlSelect(EG4BatteryControlModeSelect):
    """Select for battery discharge control mode (register 179 bit 10)."""

    _param_key = PARAM_FUNC_BAT_DISCHARGE_CONTROL
    _control_name = "Battery Discharge Control"
    _id_suffix = "battery_discharge_control"
