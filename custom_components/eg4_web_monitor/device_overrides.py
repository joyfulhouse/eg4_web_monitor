"""Real user-configured device profile overrides for v4.

Unlike v3.6's display-only ``model_selection.MODEL_LABELS``, overrides stored
under ``entry.options[CONF_DEVICE_OVERRIDES]`` feed directly into
``pylxpweb.schema.resolve_profile()`` so users can override detected inverter
model/family, grid phases (single/split/three-phase), PV/MPPT count, and
optional custom nameplate or disruptive-control opt-in during setup or
reconfigure.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import ConfigEntry
from pylxpweb.catalog import CatalogDevice, DeviceCatalog
from pylxpweb.devices.inverters._features import GridType, InverterFamily
from pylxpweb.schema import DeviceKind, DeviceOverride, DeviceProfile, resolve_profile

from .const import CONF_DEVICE_OVERRIDES

_VALID_GRID_TYPES: dict[str, GridType] = {
    "single_phase": GridType.SINGLE_PHASE,
    "split_phase": GridType.SPLIT_PHASE,
    "three_phase": GridType.THREE_PHASE,
}

_VALID_FAMILIES: dict[str, InverterFamily] = {
    "EG4_HYBRID": InverterFamily.EG4_HYBRID,
    "EG4_OFFGRID": InverterFamily.EG4_OFFGRID,
    "LXP": InverterFamily.LXP,
}


def catalog_model_choices(catalog: DeviceCatalog | None = None) -> dict[str, str]:
    """Return ``{model_id: human_label}`` choices for Config/Options UI dropdowns."""
    cat = catalog or DeviceCatalog.bundled()
    choices: dict[str, str] = {"auto": "Automatic (detect from device registers)"}
    for dev in cat.devices:
        choices[dev.id] = f"{dev.model} ({dev.brand})" if dev.brand else dev.model
    return choices


def raw_device_overrides(entry: ConfigEntry) -> dict[str, dict[str, Any]]:
    """Return the normalized per-serial override mapping from config entry options."""
    raw = entry.options.get(CONF_DEVICE_OVERRIDES)
    if not isinstance(raw, Mapping):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for serial, cfg in raw.items():
        if isinstance(serial, str) and serial and isinstance(cfg, Mapping):
            result[serial] = dict(cfg)
    return result


def build_device_override(
    raw_cfg: Mapping[str, Any] | None,
    *,
    catalog: DeviceCatalog | None = None,
) -> DeviceOverride | None:
    """Convert one per-serial option dict into an executable ``DeviceOverride``."""
    if not raw_cfg:
        return None

    cat = catalog or DeviceCatalog.bundled()
    model_id_raw = raw_cfg.get("model_id")
    model_id = (
        model_id_raw.strip()
        if isinstance(model_id_raw, str)
        and model_id_raw.strip()
        and model_id_raw.strip().lower() != "auto"
        else None
    )

    cat_device: CatalogDevice | None = (
        cat.get_device_by_id(model_id) if model_id is not None else None
    )

    family_raw = raw_cfg.get("family")
    family: InverterFamily | None = None
    if isinstance(family_raw, str) and family_raw in _VALID_FAMILIES:
        family = _VALID_FAMILIES[family_raw]
    elif cat_device and cat_device.family and cat_device.family in _VALID_FAMILIES:
        family = _VALID_FAMILIES[cat_device.family]

    grid_raw = raw_cfg.get("grid_type")
    grid_type: GridType | None = None
    if isinstance(grid_raw, str) and grid_raw in _VALID_GRID_TYPES:
        grid_type = _VALID_GRID_TYPES[grid_raw]
    elif cat_device and cat_device.grid_type in _VALID_GRID_TYPES:
        grid_type = _VALID_GRID_TYPES[cat_device.grid_type]

    pv_raw = raw_cfg.get("pv_string_count")
    pv_string_count: int | None = None
    if isinstance(pv_raw, int) and not isinstance(pv_raw, bool) and 0 <= pv_raw <= 4:
        pv_string_count = pv_raw
    elif cat_device is not None and cat_device.kind == "inverter":
        pv_string_count = cat_device.pv_string_count

    nameplate_raw = raw_cfg.get("custom_nameplate")
    custom_nameplate = (
        nameplate_raw.strip()
        if isinstance(nameplate_raw, str) and nameplate_raw.strip()
        else (cat_device.model if cat_device is not None else None)
    )

    allow_disruptive = bool(raw_cfg.get("allow_disruptive_opt_in", False))

    if (
        model_id is None
        and family is None
        and grid_type is None
        and pv_string_count is None
        and custom_nameplate is None
        and not allow_disruptive
    ):
        return None

    return DeviceOverride(
        model_id=model_id,
        family=family,
        grid_type=grid_type,
        pv_string_count=pv_string_count,
        allow_disruptive_opt_in=allow_disruptive,
        custom_nameplate=custom_nameplate,
    )


def get_device_override(
    entry: ConfigEntry,
    serial: str,
    *,
    catalog: DeviceCatalog | None = None,
) -> DeviceOverride | None:
    """Resolve the active ``DeviceOverride`` for ``serial`` on ``entry``."""
    overrides = raw_device_overrides(entry)
    return build_device_override(overrides.get(serial), catalog=catalog)


def resolve_entry_device_profile(
    entry: ConfigEntry,
    serial: str,
    *,
    device_type: str,
    family_name: str | None = None,
    type_code: int | None = None,
    firmware_version: str | None = None,
    hold_model_words: tuple[int, int] | None = None,
    model_name: str | None = None,
    catalog: DeviceCatalog | None = None,
) -> DeviceProfile:
    """Resolve the full v4 ``DeviceProfile`` for a device in ``entry``."""
    kind = DeviceKind.MID if device_type in ("gridboss", "mid") else DeviceKind.INVERTER
    family = _VALID_FAMILIES.get(family_name) if family_name else None
    override = get_device_override(entry, serial, catalog=catalog)
    return resolve_profile(
        kind=kind,
        family=family,
        type_code=type_code,
        firmware_version=firmware_version,
        hold_model_words=hold_model_words,
        model_name=model_name,
        override=override,
    )


def apply_profile_input_masks(
    profile: DeviceProfile,
    sensors: dict[str, Any],
) -> list[str]:
    """Remove FC04 input sensors marked ``Absent`` by ``profile``'s overlays.

    Single source of truth from ``pylxpweb.schema``:
    - ``CEAA``: masks ``generator_power`` (I123 1 Hz counter), ``generator_energy_*``
      (I124-I126 status bits), and ``load_energy_*`` (I171-I173 absent, #818).
    - ``EG4_HYBRID``: masks ``eps_apparent_power_l1/l2`` (I131-I132 DSP words).
    - ``CHAA``: masks ``eps_voltage_l1`` (I127 1 Hz counter).

    Returns the list of sensor keys removed.
    """
    # Map schema field keys to any HA sensor key aliases used in coordinator payloads.
    key_aliases: dict[str, tuple[str, ...]] = {
        "generator_power": ("generator_power",),
        "generator_energy_today": ("generator_energy_today",),
        "generator_energy_total": ("generator_energy_total",),
        "load_energy_today": ("load_energy_today", "consumption_today"),
        "load_energy_total": ("load_energy_total", "consumption_total"),
        "eps_apparent_power_l1": ("eps_apparent_power_l1", "eps_l1_apparent_power"),
        "eps_apparent_power_l2": ("eps_apparent_power_l2", "eps_l2_apparent_power"),
        "eps_voltage_l1": ("eps_voltage_l1", "eps_l1_voltage"),
    }
    removed: list[str] = []
    for absent_key, spec in profile.fields.items():
        if not spec.absent:
            continue
        for sensor_key in key_aliases.get(absent_key, (absent_key,)):
            if sensor_key in sensors:
                sensors.pop(sensor_key, None)
                removed.append(sensor_key)
    return removed


def with_device_override(
    entry: ConfigEntry,
    serial: str,
    override_cfg: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Return a new ``options`` dict with ``serial``'s override updated or cleared."""
    options = dict(entry.options)
    overrides = raw_device_overrides(entry)
    cleaned: dict[str, Any] = {}
    if override_cfg:
        for key in (
            "model_id",
            "family",
            "grid_type",
            "pv_string_count",
            "custom_nameplate",
            "allow_disruptive_opt_in",
        ):
            val = override_cfg.get(key)
            if val is None or val == "" or val == "auto":
                continue
            if key == "allow_disruptive_opt_in" and not val:
                continue
            cleaned[key] = val

    if cleaned:
        overrides[serial] = cleaned
    else:
        overrides.pop(serial, None)

    if overrides:
        options[CONF_DEVICE_OVERRIDES] = overrides
    else:
        options.pop(CONF_DEVICE_OVERRIDES, None)
    return options
