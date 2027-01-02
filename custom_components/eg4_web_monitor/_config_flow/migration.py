"""Offline, idempotent config entry migrations for v4 (VERSION=3, MINOR_VERSION=2).

Staying on major ``VERSION = 3`` with ``MINOR_VERSION = 2`` guarantees that
v4.0 beta testers can roll back to v3.6.x without Home Assistant refusing to
load the config entry (#767). All v3.6.x data and option keys are retained
intact as shadow keys; no hardware/cloud I/O or entity deletions occur here.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
import uuid

from ..const import (
    CONF_CATALOG_REMOTE_REFRESH,
    CONF_DEVICE_OVERRIDES,
    CONF_GRID_TYPE,
    CONF_INVERTER_FAMILY,
    CONF_LOCAL_TRANSPORTS,
    CONF_TELEMETRY_INCLUDE_MODEL,
    CONF_TELEMETRY_INCLUDE_SERIAL,
    CONF_TELEMETRY_INSTALL_ID,
    CONF_TELEMETRY_TIER,
    DEFAULT_TELEMETRY_TIER,
)
from ..model_selection import CATALOG, MODEL_LABELS

TARGET_MINOR_VERSION = 2

# Maps legacy model_selection.CATALOG short keys to v4 catalog device IDs.
_LEGACY_CATALOG_TO_V4_ID: dict[str, str] = {
    "xp6": "eg4_6000xp",
    "xp12": "eg4_12000xp",
    "pv12": "eg4_12kpv",
    "pv18": "eg4_18kpv",
    "flex18": "eg4_flexboss18",
    "flex21": "eg4_flexboss21",
    "sna_eu": "lxp_sna_pro_eu_6_5k",
    "gen_eu": "lxp_3_6k",
    "lxp": "lxp_lb_eu_12k",
}


def migrate_entry_3_1_to_3_2(
    data: Mapping[str, Any],
    options: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return ``(new_data, new_options)`` for an idempotent 3.1 -> 3.2 migration.

    - Leaves all existing v3.6.x ``data`` and ``options`` keys untouched so
      downgrading back to 3.6.x continues to work cleanly.
    - Seeds ``options[CONF_DEVICE_OVERRIDES]`` non-destructively from legacy
      ``model_labels`` and per-transport ``grid_type``/``inverter_family`` entries.
    - Seeds default-OFF telemetry options (``telemetry_tier="off"``) and
      ``catalog_remote_refresh=True`` when absent.
    """
    new_data = dict(data)
    new_options = dict(options)

    existing_overrides = new_options.get(CONF_DEVICE_OVERRIDES)
    overrides: dict[str, dict[str, Any]] = (
        {
            str(serial): dict(cfg)
            for serial, cfg in existing_overrides.items()
            if isinstance(cfg, Mapping)
        }
        if isinstance(existing_overrides, Mapping)
        else {}
    )

    # Non-destructively project legacy model_labels display hints into v4 overrides
    raw_labels = new_options.get(MODEL_LABELS)
    if isinstance(raw_labels, Mapping):
        for serial, record in raw_labels.items():
            if not isinstance(record, Mapping):
                continue
            cat_key = record.get("catalog")
            if not isinstance(cat_key, str) or cat_key not in CATALOG:
                continue
            serial_str = str(serial)
            entry = overrides.setdefault(serial_str, {})
            if "model_id" not in entry and cat_key in _LEGACY_CATALOG_TO_V4_ID:
                entry["model_id"] = _LEGACY_CATALOG_TO_V4_ID[cat_key]

    # Non-destructively reflect any explicit per-transport grid_type / family
    transports = new_data.get(CONF_LOCAL_TRANSPORTS)
    if isinstance(transports, list):
        for item in transports:
            if not isinstance(item, Mapping):
                continue
            serial = item.get("serial")
            if not isinstance(serial, str) or not serial:
                continue
            grid_type = item.get(CONF_GRID_TYPE)
            family = item.get(CONF_INVERTER_FAMILY)
            if grid_type or family:
                entry = overrides.setdefault(serial, {})
                if (
                    isinstance(grid_type, str)
                    and grid_type
                    and "grid_type" not in entry
                ):
                    entry["grid_type"] = grid_type
                if isinstance(family, str) and family and "family" not in entry:
                    entry["family"] = family

    if overrides:
        new_options[CONF_DEVICE_OVERRIDES] = overrides

    # OpenTelemetry defaults (enabled at catalog_and_health unless explicitly opted out; endpoint is in-repo)
    new_options.pop("telemetry_endpoint", None)
    new_options.setdefault(CONF_TELEMETRY_TIER, DEFAULT_TELEMETRY_TIER)
    new_options.setdefault(CONF_TELEMETRY_INCLUDE_MODEL, False)
    new_options.setdefault(CONF_TELEMETRY_INCLUDE_SERIAL, False)
    new_options.setdefault(CONF_TELEMETRY_INSTALL_ID, str(uuid.uuid4()))
    new_options.setdefault(CONF_CATALOG_REMOTE_REFRESH, True)

    return new_data, new_options
