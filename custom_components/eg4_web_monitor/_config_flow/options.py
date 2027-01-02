"""Options flow for EG4 Web Monitor integration.

This module provides the OptionsFlow class for configuring integration settings
after initial setup, such as polling intervals and refresh rates.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import probatio
from homeassistant import config_entries
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from ..const import (
    BLOCK_SIZE_CONSERVATIVE,
    BLOCK_SIZE_FAST,
    BRAND_NAME,
    CONF_CATALOG_REMOTE_REFRESH,
    CONF_CHARGE_CONTROL_MODE,
    CONF_CONNECTION_TYPE,
    CONF_DATA_VALIDATION,
    CONF_DISCHARGE_CONTROL_MODE,
    CONF_MODBUS_BLOCK_SIZE,
    CONF_TELEMETRY_ENDPOINT,
    CONF_TELEMETRY_INCLUDE_MODEL,
    CONF_TELEMETRY_INCLUDE_SERIAL,
    CONF_TELEMETRY_TIER,
    CONTROL_MODE_SOC,
    CONTROL_MODE_VOLTAGE,
    DEFAULT_CATALOG_REMOTE_REFRESH,
    DEFAULT_MODBUS_BLOCK_SIZE,
    DEFAULT_TELEMETRY_TIER,
    DEVICE_TYPE_INVERTER,
    GRID_TYPE_SINGLE_PHASE,
    GRID_TYPE_SPLIT_PHASE,
    GRID_TYPE_THREE_PHASE,
    PARAM_FUNC_BAT_CHARGE_CONTROL,
    PARAM_FUNC_BAT_DISCHARGE_CONTROL,
    TELEMETRY_TIER_CATALOG_AND_HEALTH,
    TELEMETRY_TIER_OFF,
    TELEMETRY_TIER_REGISTER_EVIDENCE,
    CONF_DONGLE_UPDATE_INTERVAL,
    # TODO: Re-enable when AC-coupled PV feature is implemented
    # CONF_INCLUDE_AC_COUPLE_PV,
    CONF_HTTP_POLLING_INTERVAL,
    CONF_LIBRARY_DEBUG,
    CONF_LOCAL_TRANSPORTS,
    CONF_MODBUS_UPDATE_INTERVAL,
    CONF_PARAMETER_REFRESH_INTERVAL,
    CONF_SENSOR_UPDATE_INTERVAL,
    CONNECTION_TYPE_DONGLE,
    CONNECTION_TYPE_HTTP,
    CONNECTION_TYPE_HYBRID,
    CONNECTION_TYPE_LOCAL,
    CONNECTION_TYPE_MODBUS,
    # TODO: Re-enable when AC-coupled PV feature is implemented
    # DEFAULT_INCLUDE_AC_COUPLE_PV,
    DEFAULT_DONGLE_UPDATE_INTERVAL,
    DEFAULT_HTTP_POLLING_INTERVAL,
    DEFAULT_MODBUS_UPDATE_INTERVAL,
    DEFAULT_PARAMETER_REFRESH_INTERVAL,
    DEFAULT_SENSOR_UPDATE_INTERVAL_HTTP,
    DEFAULT_SENSOR_UPDATE_INTERVAL_LOCAL,
    MAX_DONGLE_UPDATE_INTERVAL,
    MAX_HTTP_POLLING_INTERVAL,
    MAX_MODBUS_UPDATE_INTERVAL,
    MAX_PARAMETER_REFRESH_INTERVAL,
    MAX_SENSOR_UPDATE_INTERVAL,
    MIN_DONGLE_UPDATE_INTERVAL,
    MIN_HTTP_POLLING_INTERVAL,
    MIN_MODBUS_UPDATE_INTERVAL,
    MIN_PARAMETER_REFRESH_INTERVAL,
    MIN_SENSOR_UPDATE_INTERVAL,
)

from ..device_overrides import (
    catalog_model_choices,
    raw_device_overrides,
    with_device_override,
)
from ..device_sample import sample_answers, sample_preview, sample_url
from ..utils import is_supported_control_model
from ..model_selection import (
    MODEL_LABELS,
    CATALOG,
    Observation,
    observe,
    overlaps,
    selections,
    with_selections,
)
from ..entry_overlap import _serials
from .helpers import config_entry_device_serials

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigFlowResult

_LOGGER = logging.getLogger(__name__)


class EG4OptionsFlow(config_entries.OptionsFlow):
    """Handle options flow for EG4 Web Monitor.

    Gold tier requirement: Configurable options through UI.

    Shows connection-type-aware polling interval fields:
    - HTTP-only: HTTP polling interval
    - MODBUS-only: Modbus update interval
    - DONGLE-only: Dongle update interval
    - LOCAL (mixed): Modbus and/or Dongle intervals based on configured transports
    - HYBRID: Relevant local interval(s) + HTTP polling interval
    - Always: Parameter refresh interval, Library debug
    """

    # Battery-control-mode picker values the form was pre-filled with, set
    # when the form is built; the submit handler compares against these so an
    # untouched picker never triggers an inverter write.
    _control_mode_prefill: tuple[str, str] | None = None
    # Whether that form could show the live modes, and not only the stored ones.
    _form_built_while_loaded = False
    _form_had_known_control_mode = False
    # Pending options and skipped inverters when a partial control-mode write
    # awaits the user acknowledging the skipped-inverter notice (#878).
    _pending_options: dict[str, Any] | None = None
    _skipped_control_inverters: list[str] = []

    async def async_step_battery_bus(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Update battery polling without exposing inverter control options."""
        return await self.async_step_init(user_input)

    def _has_transport_type(self, transport_type: str) -> bool:
        """Check if a specific transport type exists in local_transports config."""
        transports: list[dict[str, Any]] = self.config_entry.data.get(
            CONF_LOCAL_TRANSPORTS, []
        )
        return any(c.get("transport_type") == transport_type for c in transports)

    def _current_option(
        self, key: str, default: Any, fallback_key: str | None = None
    ) -> Any:
        """Read current option value with optional fallback to a legacy key.

        Checks options[key] first, then options[fallback_key] (if given),
        then returns default.
        """
        value = self.config_entry.options.get(key)
        if value is not None:
            return value
        if fallback_key is not None:
            fallback = self.config_entry.options.get(fallback_key)
            if fallback is not None:
                return fallback
        return default

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> "ConfigFlowResult":
        """Handle the initial options step.

        Shows a connection-type-aware form for configuring polling intervals.

        Args:
            user_input: Form data from user, or None for initial display.

        Returns:
            ConfigFlowResult - form or create_entry result.
        """
        if self.config_entry.data.get(CONF_CONNECTION_TYPE) == "battery_bus":
            from ..battery_bus import (
                CONF_BATTERY_INTERVAL,
                CONF_BATTERY_TOPOLOGY_COMPLETE,
                DEFAULT_BATTERY_INTERVAL,
            )

            if user_input is not None:
                return self.async_create_entry(title="", data=user_input)
            return self.async_show_form(
                step_id="battery_bus",
                data_schema=probatio.Schema(
                    {
                        probatio.Required(
                            CONF_BATTERY_INTERVAL,
                            default=self.config_entry.options.get(
                                CONF_BATTERY_INTERVAL,
                                self.config_entry.data.get(
                                    CONF_BATTERY_INTERVAL, DEFAULT_BATTERY_INTERVAL
                                ),
                            ),
                        ): probatio.All(
                            probatio.Coerce(int), probatio.Range(min=10, max=3600)
                        ),
                        probatio.Optional(
                            CONF_BATTERY_TOPOLOGY_COMPLETE,
                            default=bool(
                                self.config_entry.options.get(
                                    CONF_BATTERY_TOPOLOGY_COMPLETE,
                                    self.config_entry.data.get(
                                        CONF_BATTERY_TOPOLOGY_COMPLETE, False
                                    ),
                                )
                            ),
                        ): bool,
                    }
                ),
            )

        if user_input is None:
            return await self.async_step_options_menu()
        return await self.async_step_settings(user_input)

    async def async_step_options_menu(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        items = ["settings"]
        version = getattr(self.config_entry, "version", 1)
        minor_version = getattr(self.config_entry, "minor_version", 1)
        is_v4_entry = (
            isinstance(version, int)
            and version >= 3
            and isinstance(minor_version, int)
            and minor_version >= 2
        )
        if is_v4_entry and self._overridable_devices():
            items.append("device_override")
        if self._candidates():
            items.append("model_device")
        if selections(self.config_entry):
            items.append("model_reset")
        if self._observed():
            items.append("share_model")
        if is_v4_entry:
            items.append("telemetry_settings")
        if len(items) == 1:
            return await self.async_step_settings()
        return self.async_show_menu(step_id="options_menu", menu_options=items)

    def _overridable_devices(self) -> dict[str, dict[str, Any]]:
        return {
            serial: data
            for serial, data in self._devices().items()
            if isinstance(data, dict)
            and data.get("type") in (DEVICE_TYPE_INVERTER, "gridboss")
        }

    _override_serial: str = ""

    async def async_step_device_override(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Select a device whose detected profile/phases/MPPTs to override."""
        devices = self._overridable_devices()
        if not devices:
            return self.async_abort(reason="model_changed")
        if user_input is None and len(devices) > 1:
            return self._picker(
                "device_override",
                {
                    serial: str(data.get("model") or "Unknown")
                    for serial, data in devices.items()
                },
            )
        self._override_serial = (
            self._choices[user_input["device"]]
            if user_input is not None
            else next(iter(sorted(devices)))
        )
        return await self.async_step_device_override_edit()

    async def async_step_device_override_edit(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit executable v4 DeviceOverride (model, phases, PV count, nameplate)."""
        serial = self._override_serial
        if not serial:
            return self.async_abort(reason="model_changed")

        if user_input is not None:
            pv_choice = user_input.get("pv_string_count", "auto")
            pv_int = int(pv_choice) if pv_choice != "auto" else None
            override_cfg: dict[str, Any] = {
                "model_id": user_input.get("model_id", "auto"),
                "grid_type": user_input.get("grid_type", "auto"),
                "pv_string_count": pv_int,
                "custom_nameplate": str(user_input.get("custom_nameplate", "")).strip(),
                "allow_disruptive_opt_in": bool(
                    user_input.get("allow_disruptive_opt_in", False)
                ),
            }
            return self.async_create_entry(
                title="",
                data=with_device_override(self.config_entry, serial, override_cfg),
            )

        current = raw_device_overrides(self.config_entry).get(serial, {})
        model_choices = catalog_model_choices()
        current_model = str(current.get("model_id", "auto"))
        if current_model not in model_choices:
            current_model = "auto"
        current_grid = str(current.get("grid_type", "auto"))
        current_pv = (
            str(current["pv_string_count"])
            if isinstance(current.get("pv_string_count"), int)
            else "auto"
        )
        current_nameplate = str(current.get("custom_nameplate", ""))
        current_disruptive = bool(current.get("allow_disruptive_opt_in", False))

        schema = probatio.Schema(
            {
                probatio.Required("model_id", default=current_model): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value=k, label=v)
                            for k, v in model_choices.items()
                        ],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                probatio.Required("grid_type", default=current_grid): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value="auto", label="Automatic"),
                            SelectOptionDict(
                                value=GRID_TYPE_SPLIT_PHASE,
                                label="Split-phase (US 120/240V)",
                            ),
                            SelectOptionDict(
                                value=GRID_TYPE_SINGLE_PHASE,
                                label="Single-phase (230V)",
                            ),
                            SelectOptionDict(
                                value=GRID_TYPE_THREE_PHASE, label="Three-phase"
                            ),
                        ],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                probatio.Required(
                    "pv_string_count", default=current_pv
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value="auto", label="Automatic"),
                            SelectOptionDict(value="0", label="0 (MID / no PV)"),
                            SelectOptionDict(value="1", label="1 MPPT"),
                            SelectOptionDict(value="2", label="2 MPPTs"),
                            SelectOptionDict(value="3", label="3 MPPTs"),
                            SelectOptionDict(value="4", label="4 MPPTs"),
                        ],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                probatio.Optional("custom_nameplate", default=current_nameplate): str,
                probatio.Optional(
                    "allow_disruptive_opt_in", default=current_disruptive
                ): bool,
            }
        )
        return self.async_show_form(
            step_id="device_override_edit",
            data_schema=schema,
            description_placeholders={"device": f"…{serial[-4:]}"},
        )

    async def async_step_telemetry_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure opt-in OpenTelemetry & GitHub Catalog refresh."""
        if user_input is not None:
            options = dict(self.config_entry.options)
            options[CONF_TELEMETRY_TIER] = user_input[CONF_TELEMETRY_TIER]
            endpoint = str(user_input.get(CONF_TELEMETRY_ENDPOINT, "")).strip()
            if endpoint:
                options[CONF_TELEMETRY_ENDPOINT] = endpoint
            else:
                options.pop(CONF_TELEMETRY_ENDPOINT, None)
            options[CONF_TELEMETRY_INCLUDE_MODEL] = bool(
                user_input.get(CONF_TELEMETRY_INCLUDE_MODEL, False)
            )
            options[CONF_TELEMETRY_INCLUDE_SERIAL] = bool(
                user_input.get(CONF_TELEMETRY_INCLUDE_SERIAL, False)
            )
            options[CONF_CATALOG_REMOTE_REFRESH] = bool(
                user_input.get(
                    CONF_CATALOG_REMOTE_REFRESH, DEFAULT_CATALOG_REMOTE_REFRESH
                )
            )
            return self.async_create_entry(title="", data=options)

        opts = self.config_entry.options
        schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_TELEMETRY_TIER,
                    default=opts.get(CONF_TELEMETRY_TIER, DEFAULT_TELEMETRY_TIER),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(
                                value=TELEMETRY_TIER_OFF,
                                label="Off (send nothing)",
                            ),
                            SelectOptionDict(
                                value=TELEMETRY_TIER_CATALOG_AND_HEALTH,
                                label="Catalog & health (device fingerprints, firmware offers, transport health)",
                            ),
                            SelectOptionDict(
                                value=TELEMETRY_TIER_REGISTER_EVIDENCE,
                                label="Register evidence (adds sampled FC03/FC04 before/after write deltas & unknown registers)",
                            ),
                        ],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                probatio.Optional(
                    CONF_TELEMETRY_ENDPOINT,
                    default=str(opts.get(CONF_TELEMETRY_ENDPOINT, "")),
                ): str,
                probatio.Optional(
                    CONF_TELEMETRY_INCLUDE_MODEL,
                    default=bool(opts.get(CONF_TELEMETRY_INCLUDE_MODEL, False)),
                ): bool,
                probatio.Optional(
                    CONF_TELEMETRY_INCLUDE_SERIAL,
                    default=bool(opts.get(CONF_TELEMETRY_INCLUDE_SERIAL, False)),
                ): bool,
                probatio.Optional(
                    CONF_CATALOG_REMOTE_REFRESH,
                    default=bool(
                        opts.get(
                            CONF_CATALOG_REMOTE_REFRESH, DEFAULT_CATALOG_REMOTE_REFRESH
                        )
                    ),
                ): bool,
            }
        )
        return self.async_show_form(
            step_id="telemetry_settings",
            data_schema=schema,
        )

    def _devices(self) -> dict[str, Any]:
        co = getattr(self.config_entry, "runtime_data", None)
        devices: dict[str, Any] = (co.data or {}).get("devices", {}) if co else {}
        return devices

    def _observed(self) -> dict[str, Observation]:
        return {
            serial: obs
            for serial in self._devices()
            if _serials([serial])
            and (obs := observe(self.config_entry, serial)) is not None
        }

    def _candidates(self) -> dict[str, Observation]:
        return {
            serial: obs
            for serial, obs in self._observed().items()
            if not overlaps(self.hass, self.config_entry, serial)
        }

    async def async_step_share_model(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the prefilled public form; nothing is sent from here."""
        observed = self._observed()
        if user_input is None and len(observed) != 1:
            return self._picker(
                "share_model",
                {
                    serial: f"H19 {obs.h19} · {obs.firmware}"
                    for serial, obs in observed.items()
                },
            )
        serial = self._choices[user_input["device"]] if user_input else [*observed][0]
        if serial not in observed:
            return self.async_abort(reason="model_changed")
        answers = sample_answers(
            self.config_entry.data,
            self._devices()[serial],
            observed[serial],
            config_entry_device_serials(self.hass, self.config_entry)
            | set(self._devices()),
        )
        return self.async_show_form(
            step_id="share_form",
            data_schema=probatio.Schema({}),
            description_placeholders={
                "url": sample_url(answers),
                "answers": sample_preview(answers),
            },
            last_step=False,
        )

    async def async_step_share_form(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Go back to the menu, so that nothing is saved."""
        return await self.async_step_options_menu()

    _choices: dict[str, str]
    _serial: str
    _observation: Observation
    _catalog: str

    def _picker(self, step: str, choices: dict[str, str]) -> ConfigFlowResult:
        if not choices:
            return self.async_abort(reason="model_changed")
        self._choices = {str(i): serial for i, serial in enumerate(sorted(choices), 1)}
        return self.async_show_form(
            step_id=step,
            data_schema=probatio.Schema(
                {
                    probatio.Required("device"): probatio.In(
                        {
                            key: f"{key} · …{serial[-4:]} · {choices[serial]}"
                            for key, serial in self._choices.items()
                        }
                    )
                }
            ),
        )

    def _finish_label(
        self, serial: str, value: dict[str, Any] | None
    ) -> ConfigFlowResult:
        hints = selections(self.config_entry)
        if value is None:
            hints.pop(serial, None)
        else:
            hints[serial] = value
        return self.async_create_entry(
            title="", data=with_selections(self.config_entry, hints)
        )

    async def async_step_model_reset(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow removal even while an observation is unavailable or disputed."""
        if user_input is None:
            return self._picker(
                "model_reset",
                {
                    serial: CATALOG.get(str(hint.get("catalog")), "?")
                    if isinstance(hint, dict)
                    else "?"
                    for serial, hint in selections(self.config_entry).items()
                },
            )
        return self._finish_label(self._choices[user_input["device"]], None)

    async def async_step_model_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        candidates = self._candidates()
        if user_input is None:
            return self._picker(
                "model_device",
                {
                    serial: f"{self.config_entry.data.get(CONF_CONNECTION_TYPE, CONNECTION_TYPE_HTTP)} · H19 {obs.h19} · {obs.firmware}"
                    for serial, obs in candidates.items()
                },
            )
        self._serial = self._choices[user_input["device"]]
        if self._serial not in candidates:
            return self.async_abort(reason="model_changed")
        self._observation = candidates[self._serial]
        return await self.async_step_model_label()

    def _details(self) -> dict[str, str]:
        obs = self._observation
        hint = selections(self.config_entry).get(self._serial)
        label = (
            CATALOG.get(str(hint.get("catalog"))) if isinstance(hint, dict) else None
        )
        return {
            "device": f"…{self._serial[-4:]} · {self.config_entry.data.get(CONF_CONNECTION_TYPE, CONNECTION_TYPE_HTTP)}",
            "identity": f"H19 {obs.h19} (0x{obs.h19:04X}) · HOLD_MODEL {obs.words or '—'} · {obs.firmware}",
            "phase": f"{obs.family} · {obs.phase} ({obs.source})",
            "current": f"{obs.detected} → {label or '—'}",
        }

    async def async_step_model_label(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            options = ["automatic"]
            if not self._observation.automatic:
                options.extend(CATALOG)
            return self.async_show_form(
                step_id="model_label",
                description_placeholders=self._details(),
                data_schema=probatio.Schema(
                    {
                        probatio.Required("label", default="automatic"): SelectSelector(
                            SelectSelectorConfig(
                                options=options,
                                translation_key="model_label",
                                mode=SelectSelectorMode.DROPDOWN,
                            )
                        )
                    }
                ),
            )
        self._catalog = user_input["label"]
        if self._catalog == "automatic":
            return self._finish_label(self._serial, None)
        if self._observation.automatic or self._catalog not in CATALOG:
            return self.async_abort(reason="model_changed")
        return await self.async_step_model_confirm()

    async def async_step_model_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="model_confirm",
            menu_options=["model_save", "model_cancel"],
            description_placeholders={
                **self._details(),
                "label": CATALOG[self._catalog],
            },
        )

    async def async_step_model_cancel(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_abort(reason="model_cancelled")

    async def async_step_model_save(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if self._candidates().get(self._serial) != self._observation:
            return self.async_abort(reason="model_changed")
        return self._finish_label(self._serial, self._observation.record(self._catalog))

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle ordinary settings independently of display-only actions."""
        errors: dict[str, str] = {}
        if user_input is not None:
            # Only write the regime when the user actually CHANGED a picker
            # from the value the form pre-filled. The pickers are always
            # present, pre-filled from the FIRST inverter's live regime, so an
            # unconditional apply would let an unrelated options save (e.g. a
            # polling-interval tweak) silently rewrite any other inverter
            # whose regime differs from inverter #1's. When no form was shown
            # (prefill is None — a programmatic submit), nothing can be
            # "untouched": treat the payload as intentional and apply it (the
            # per-inverter live-regime check inside the apply still skips
            # no-op writes).
            prefill = self._control_mode_prefill
            submitted = (
                user_input.get(CONF_CHARGE_CONTROL_MODE, CONTROL_MODE_SOC),
                user_input.get(CONF_DISCHARGE_CONTROL_MODE, CONTROL_MODE_SOC),
            )
            skipped_inverters: list[str] = []
            if prefill is None or submitted != prefill:
                try:
                    skipped_inverters = await self._apply_battery_control_mode(
                        user_input
                    )
                except Exception as err:
                    _LOGGER.warning("Failed to apply battery control mode: %s", err)
                    errors["base"] = "control_mode_write_failed"

            if not errors:
                _LOGGER.debug(
                    "Options updated for %s: %s",
                    self.config_entry.entry_id,
                    user_input,
                )
                options = dict(user_input)
                if MODEL_LABELS in self.config_entry.options:
                    options[MODEL_LABELS] = self.config_entry.options[MODEL_LABELS]
                if skipped_inverters:
                    _LOGGER.warning(
                        "Battery control mode applied to known inverters; "
                        "skipped inverters whose current mode is unknown: %s",
                        ", ".join(skipped_inverters),
                    )
                    self._pending_options = options
                    self._skipped_control_inverters = skipped_inverters
                    return self.async_show_form(
                        step_id="control_mode_skipped",
                        description_placeholders={
                            "skipped_inverters": ", ".join(skipped_inverters)
                        },
                    )
                return self.async_create_entry(title="", data=options)

        connection_type = self.config_entry.data.get(
            CONF_CONNECTION_TYPE, CONNECTION_TYPE_HTTP
        )

        # Library debug: check options first, fall back to data for migration
        current_library_debug = self.config_entry.options.get(
            CONF_LIBRARY_DEBUG,
            self.config_entry.data.get(CONF_LIBRARY_DEBUG, False),
        )

        current_param_interval = self.config_entry.options.get(
            CONF_PARAMETER_REFRESH_INTERVAL, DEFAULT_PARAMETER_REFRESH_INTERVAL
        )

        # Build schema fields based on connection type
        schema_fields: dict[Any, Any] = {}
        placeholders: dict[str, str] = {"brand_name": BRAND_NAME}

        # Determine which polling interval fields to show based on connection type
        # and configured transports. LOCAL/HYBRID modes check local_transports list.
        has_local_transports = connection_type in (
            CONNECTION_TYPE_LOCAL,
            CONNECTION_TYPE_HYBRID,
        )
        show_http = connection_type in (CONNECTION_TYPE_HTTP, CONNECTION_TYPE_HYBRID)
        show_modbus = connection_type == CONNECTION_TYPE_MODBUS or (
            has_local_transports
            and (
                self._has_transport_type("modbus_tcp")
                or self._has_transport_type("modbus_serial")
            )
        )
        show_dongle = connection_type == CONNECTION_TYPE_DONGLE or (
            has_local_transports and self._has_transport_type("wifi_dongle")
        )
        show_legacy_sensor = not show_modbus and not show_dongle and not show_http

        if show_modbus:
            current_modbus = self._current_option(
                CONF_MODBUS_UPDATE_INTERVAL,
                DEFAULT_MODBUS_UPDATE_INTERVAL,
                fallback_key=CONF_SENSOR_UPDATE_INTERVAL,
            )
            schema_fields[
                probatio.Required(CONF_MODBUS_UPDATE_INTERVAL, default=current_modbus)
            ] = probatio.All(
                probatio.Coerce(int),
                probatio.Range(
                    min=MIN_MODBUS_UPDATE_INTERVAL, max=MAX_MODBUS_UPDATE_INTERVAL
                ),
            )
            placeholders["min_modbus_interval"] = str(MIN_MODBUS_UPDATE_INTERVAL)
            placeholders["max_modbus_interval"] = str(MAX_MODBUS_UPDATE_INTERVAL)

        if show_dongle:
            current_dongle = self._current_option(
                CONF_DONGLE_UPDATE_INTERVAL,
                DEFAULT_DONGLE_UPDATE_INTERVAL,
                fallback_key=CONF_SENSOR_UPDATE_INTERVAL,
            )
            schema_fields[
                probatio.Required(CONF_DONGLE_UPDATE_INTERVAL, default=current_dongle)
            ] = probatio.All(
                probatio.Coerce(int),
                probatio.Range(
                    min=MIN_DONGLE_UPDATE_INTERVAL, max=MAX_DONGLE_UPDATE_INTERVAL
                ),
            )
            placeholders["min_dongle_interval"] = str(MIN_DONGLE_UPDATE_INTERVAL)
            placeholders["max_dongle_interval"] = str(MAX_DONGLE_UPDATE_INTERVAL)

        if show_http:
            current_http = self._current_option(
                CONF_HTTP_POLLING_INTERVAL,
                DEFAULT_HTTP_POLLING_INTERVAL,
            )
            schema_fields[
                probatio.Required(CONF_HTTP_POLLING_INTERVAL, default=current_http)
            ] = probatio.All(
                probatio.Coerce(int),
                probatio.Range(
                    min=MIN_HTTP_POLLING_INTERVAL, max=MAX_HTTP_POLLING_INTERVAL
                ),
            )
            placeholders["min_http_interval"] = str(MIN_HTTP_POLLING_INTERVAL)
            placeholders["max_http_interval"] = str(MAX_HTTP_POLLING_INTERVAL)

        if show_legacy_sensor:
            # Fallback: show generic sensor_update_interval for edge cases
            is_local = connection_type in (
                CONNECTION_TYPE_MODBUS,
                CONNECTION_TYPE_DONGLE,
                CONNECTION_TYPE_HYBRID,
                CONNECTION_TYPE_LOCAL,
            )
            default_sensor = (
                DEFAULT_SENSOR_UPDATE_INTERVAL_LOCAL
                if is_local
                else DEFAULT_SENSOR_UPDATE_INTERVAL_HTTP
            )
            current_sensor = self.config_entry.options.get(
                CONF_SENSOR_UPDATE_INTERVAL, default_sensor
            )
            schema_fields[
                probatio.Required(CONF_SENSOR_UPDATE_INTERVAL, default=current_sensor)
            ] = probatio.All(
                probatio.Coerce(int),
                probatio.Range(
                    min=MIN_SENSOR_UPDATE_INTERVAL,
                    max=MAX_SENSOR_UPDATE_INTERVAL,
                ),
            )
            placeholders["min_sensor_interval"] = str(MIN_SENSOR_UPDATE_INTERVAL)
            placeholders["max_sensor_interval"] = str(MAX_SENSOR_UPDATE_INTERVAL)

        # Always show parameter refresh and library debug
        schema_fields[
            probatio.Required(
                CONF_PARAMETER_REFRESH_INTERVAL,
                default=current_param_interval,
            )
        ] = probatio.All(
            probatio.Coerce(int),
            probatio.Range(
                min=MIN_PARAMETER_REFRESH_INTERVAL,
                max=MAX_PARAMETER_REFRESH_INTERVAL,
            ),
        )
        placeholders["min_param_interval"] = str(MIN_PARAMETER_REFRESH_INTERVAL)
        placeholders["max_param_interval"] = str(MAX_PARAMETER_REFRESH_INTERVAL)

        schema_fields[
            probatio.Optional(CONF_LIBRARY_DEBUG, default=current_library_debug)
        ] = bool

        # Data validation toggle: only shown when local transports are configured
        if show_modbus or show_dongle:
            current_data_validation = self.config_entry.options.get(
                CONF_DATA_VALIDATION, False
            )
            schema_fields[
                probatio.Optional(CONF_DATA_VALIDATION, default=current_data_validation)
            ] = bool

            # Modbus read block size (#254): Conservative = the plain grouped
            # register reads every dongle/firmware handles; Fast = coalesced
            # reads up to 120 registers (fewer round-trips -> faster polls) on
            # hardware that supports large reads. Older dongle firmware caps
            # reads at ~40 registers — on those, Fast fails its first large
            # read and pylxpweb falls back to the conservative reads with a
            # warning (see the field description in strings.json).
            current_block_size = self.config_entry.options.get(
                CONF_MODBUS_BLOCK_SIZE, DEFAULT_MODBUS_BLOCK_SIZE
            )
            schema_fields[
                probatio.Required(CONF_MODBUS_BLOCK_SIZE, default=current_block_size)
            ] = SelectSelector(
                SelectSelectorConfig(
                    options=[BLOCK_SIZE_CONSERVATIVE, BLOCK_SIZE_FAST],
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="modbus_block_size",
                )
            )

        # Battery control mode (SOC vs Voltage) — always shown. Pre-filled from
        # the inverter's live regime so the user sees their actual setting.
        # Changing it reconfigures the inverter (see field description).
        self._form_built_while_loaded = self._is_loaded()
        self._form_had_known_control_mode = self._has_known_control_mode()
        charge_default, discharge_default = self._current_control_modes()
        # Remember the pre-filled values so the submit handler can tell an
        # intentional regime change apart from an untouched picker.
        self._control_mode_prefill = (charge_default, discharge_default)
        schema_fields[
            probatio.Required(CONF_CHARGE_CONTROL_MODE, default=charge_default)
        ] = self._control_mode_selector()
        schema_fields[
            probatio.Required(CONF_DISCHARGE_CONTROL_MODE, default=discharge_default)
        ] = self._control_mode_selector()

        # TODO: Re-enable when AC-coupled PV feature is implemented
        # schema_fields[
        #     probatio.Optional(
        #         CONF_INCLUDE_AC_COUPLE_PV,
        #         default=current_include_ac_couple,
        #     )
        # ] = bool

        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(schema_fields),
            description_placeholders=placeholders,
            errors=errors,
        )

    # ── Battery control mode (SOC vs Voltage) helpers ───────────────────────

    @staticmethod
    def _control_mode_selector() -> SelectSelector:
        """Build the SOC/Voltage dropdown selector for a control mode field."""
        return SelectSelector(
            SelectSelectorConfig(
                options=[
                    SelectOptionDict(value=CONTROL_MODE_SOC, label="SOC (closed-loop)"),
                    SelectOptionDict(
                        value=CONTROL_MODE_VOLTAGE, label="Voltage (open-loop)"
                    ),
                ],
                mode=SelectSelectorMode.DROPDOWN,
            )
        )

    def _is_loaded(self) -> bool:
        """Whether setup is complete; runtime_data exists before that."""
        return self.config_entry.state is config_entries.ConfigEntryState.LOADED

    def _has_known_control_mode(self) -> bool:
        """Whether at least one supported inverter has reg 179 polled (or none exist)."""
        if not self._is_loaded():
            return False
        coordinator = getattr(self.config_entry, "runtime_data", None)
        supported_found = False
        for serial, device_data in self._devices().items():
            if device_data.get(
                "type"
            ) != DEVICE_TYPE_INVERTER or not is_supported_control_model(device_data):
                continue
            supported_found = True
            params = (
                ((coordinator.data or {}).get("parameters", {}).get(serial, {}))
                if coordinator is not None
                else {}
            )
            if (
                PARAM_FUNC_BAT_CHARGE_CONTROL in params
                or PARAM_FUNC_BAT_DISCHARGE_CONTROL in params
            ):
                return True
        return not supported_found

    def _first_inverter_serial(self) -> str | None:
        """Return the first inverter serial in the station, or None."""
        for serial, device_data in self._devices().items():
            if device_data.get(
                "type"
            ) == DEVICE_TYPE_INVERTER and is_supported_control_model(device_data):
                return str(serial)
        return None

    async def async_step_control_mode_skipped(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm saving options after skipping inverters with unknown live mode (#878)."""
        if user_input is not None and self._pending_options is not None:
            options = self._pending_options
            self._pending_options = None
            self._skipped_control_inverters = []
            return self.async_create_entry(title="", data=options)
        return self.async_show_form(
            step_id="control_mode_skipped",
            description_placeholders={
                "skipped_inverters": ", ".join(self._skipped_control_inverters)
            },
        )

    def _current_control_modes(self) -> tuple[str, str]:
        """Return display defaults for the control-mode pickers.

        Prefers the inverter's live regime (reg 179) so the form reflects the
        user's actual setting — but ONLY when that register has actually been
        polled. If the live value is unknown (e.g. inverter momentarily
        unreachable), falls back to the next supported inverter with known
        register 179, or to the stored option instead of a misleading SOC
        default, so saving the form cannot silently overwrite the user's mode.
        The same goes for an entry that isn't loaded.
        """
        coordinator = getattr(self.config_entry, "runtime_data", None)
        charge = self.config_entry.options.get(
            CONF_CHARGE_CONTROL_MODE, CONTROL_MODE_SOC
        )
        discharge = self.config_entry.options.get(
            CONF_DISCHARGE_CONTROL_MODE, CONTROL_MODE_SOC
        )
        if coordinator is not None:
            for serial, device_data in self._devices().items():
                if device_data.get(
                    "type"
                ) != DEVICE_TYPE_INVERTER or not is_supported_control_model(
                    device_data
                ):
                    continue
                params = (coordinator.data or {}).get("parameters", {}).get(serial, {})
                if (
                    PARAM_FUNC_BAT_CHARGE_CONTROL not in params
                    and PARAM_FUNC_BAT_DISCHARGE_CONTROL not in params
                ):
                    continue
                if PARAM_FUNC_BAT_CHARGE_CONTROL in params:
                    charge = coordinator.get_live_control_mode(str(serial))
                if PARAM_FUNC_BAT_DISCHARGE_CONTROL in params:
                    discharge = coordinator.get_live_control_mode(
                        str(serial), discharge=True
                    )
                break
        return charge, discharge

    async def _apply_battery_control_mode(
        self, user_input: dict[str, Any]
    ) -> list[str]:
        """Write the chosen control mode to each inverter when it differs from live.

        Refuses with ``HomeAssistantError`` when supported inverters exist and
        none of them have a known live regime (reg 179 not yet polled), so a
        change is never stored as if it had been written (#878). When only some
        inverters have an unknown regime, writes the known ones and returns the
        serial numbers of the skipped inverters so the caller can report them.

        Raises:
            HomeAssistantError: If a write fails, no supported inverter has a
                known live regime, or the entry isn't loaded now or wasn't when
                the form was built (surfaced as a form error).
        """
        charge_mode = user_input.get(CONF_CHARGE_CONTROL_MODE, CONTROL_MODE_SOC)
        discharge_mode = user_input.get(CONF_DISCHARGE_CONTROL_MODE, CONTROL_MODE_SOC)
        if not self._is_loaded():
            # Nothing reaches the inverter, so don't store a mode it doesn't have.
            raise HomeAssistantError("the integration is not loaded")
        if self._control_mode_prefill and (
            not self._form_built_while_loaded or not self._form_had_known_control_mode
        ):
            # The other picker may show a mode that the inverter doesn't have. The
            # form comes back with the live modes.
            raise HomeAssistantError(
                "the form was opened before the live control mode was known"
            )
        coordinator = self.config_entry.runtime_data
        known: list[str] = []
        skipped: list[str] = []
        for serial, device_data in (coordinator.data or {}).get("devices", {}).items():
            if device_data.get(
                "type"
            ) != DEVICE_TYPE_INVERTER or not is_supported_control_model(device_data):
                continue
            params = (coordinator.data or {}).get("parameters", {}).get(serial, {})
            if (
                PARAM_FUNC_BAT_CHARGE_CONTROL not in params
                and PARAM_FUNC_BAT_DISCHARGE_CONTROL not in params
            ):
                # Live regime unknown — don't guess and write.
                skipped.append(str(serial))
                continue
            known.append(str(serial))
        if not known and skipped:
            raise HomeAssistantError(
                f"current battery control mode is unknown for {', '.join(skipped)}"
            )
        for serial in known:
            live_charge = coordinator.get_live_control_mode(serial)
            live_discharge = coordinator.get_live_control_mode(serial, discharge=True)
            if charge_mode == live_charge and discharge_mode == live_discharge:
                continue
            await coordinator.async_write_battery_control_mode(
                serial, charge_mode, discharge_mode
            )
        return skipped
