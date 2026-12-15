"""Entry-scoped display labels. Never feed these values back into discovery."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import re
from typing import Any

from homeassistant.config_entries import ConfigEntry, SIGNAL_CONFIG_ENTRY_CHANGED
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from pylxpweb.devices.inverters import DEVICE_TYPE_CODE_TO_FAMILY, InverterModelInfo

from . import repair_registry as ir
from .const import CONF_CONNECTION_TYPE, CONNECTION_TYPE_HTTP, DOMAIN
from .const.device_types import DEVICE_TYPE_CODE_SNA_PRO_EU
from .entry_overlap import _local_claims, _serials

MODEL_LABELS = "model_labels"
CATALOG = {
    "xp6": "6000XP",
    "xp12": "12000XP",
    "pv12": "12kPV",
    "pv18": "18kPV",
    "flex18": "FlexBOSS18",
    "flex21": "FlexBOSS21",
    "sna_eu": "SNA PRO-EU 6.5K",
    "gen_eu": "GEN-LB-EU 3.6K",
    "lxp": "LXP",
}


def selections(entry: ConfigEntry) -> dict[str, Any]:
    """Read physical keys only. Invalid records can still be reset."""
    raw = entry.options.get(MODEL_LABELS)
    if not isinstance(raw, Mapping):
        return {}
    return {key: value for key, value in raw.items() if _serials([key])}


def with_selections(entry: ConfigEntry, labels: dict[str, Any]) -> dict[str, Any]:
    """Keep ordinary options and omit the map entirely in automatic mode."""
    options = dict(entry.options)
    if labels:
        options[MODEL_LABELS] = labels
    else:
        options.pop(MODEL_LABELS, None)
    return options


def _number(value: Any) -> int | None:
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(
        r"(?:0[xX][0-9A-Fa-f]{1,8}|[0-9]{1,10})", value
    ):
        return int(value, 16 if value.lower().startswith("0x") else 10)
    return None


@dataclass(frozen=True)
class Observation:
    """Projected from the running inverter, never a config-entry default."""

    h19: int
    firmware: str
    rating: int | None
    words: tuple[int, int] | None
    family: str
    phase: str
    source: str
    detected: str

    @property
    def automatic(self) -> bool:
        return (
            self.h19 in DEVICE_TYPE_CODE_TO_FAMILY
            or self.h19 == DEVICE_TYPE_CODE_SNA_PRO_EU
        )

    def record(self, catalog: str) -> dict[str, Any]:
        return {
            "version": 1,
            "catalog": catalog,
            "h19": self.h19,
            "rating": self.rating,
            "firmware": self.firmware,
        }


def observe(entry: ConfigEntry, serial: str) -> Observation | None:
    """Check both the published frame and the library's detection evidence."""
    co = getattr(entry, "runtime_data", None)
    if (
        co is None
        or co.last_update_success is not True
        or co._consecutive_update_failures
    ):
        return None
    device = (co.data or {}).get("devices", {}).get(serial, {})
    if (
        device.get("type") != "inverter"
        or device.get("serial") != serial
        or "error" in device
        or device.get("identity_unavailable")
    ):
        return None
    inv = co.get_inverter_object(serial)
    if (
        inv is None
        or inv.serial_number != serial
        or inv.has_data is not True
        or inv.is_lost
        or co.is_transport_link_down(serial)
    ):
        return None
    features = device.get("features") or {}
    code = features.get("device_type_code")
    firmware = device.get("firmware_version")
    if (
        type(code) is not int
        or not 0 < code < 65535
        or code == 50
        or inv.device_type_code != code
        or not isinstance(firmware, str)
        or not re.fullmatch(r"[a-zA-Z]{4}-?[0-9a-fA-F]{4,12}", firmware)
    ):
        return None

    params = inv.parameters or {}
    if (
        inv.parameters_complete is not True
        or _number(params.get("HOLD_DEVICE_TYPE_CODE")) != code
    ):
        return None
    raw = _number(params.get("HOLD_MODEL"))
    words = None
    rating = _number(params.get("HOLD_MODEL_powerRating"))
    if raw is not None and 0 <= raw <= 0xFFFFFFFF:
        words = (raw & 0xFFFF, raw >> 16)
    elif all(
        type(params.get(k)) is int and 0 <= params[k] <= 65535 for k in ("0", "1")
    ):
        words = (params["0"], params["1"])
    if words:
        decoded = InverterModelInfo.from_registers(*words).power_rating
        if rating is not None and rating != decoded:
            return None
        rating = decoded
    if rating is not None and not 0 <= rating <= 15:
        return None

    family = DEVICE_TYPE_CODE_TO_FAMILY.get(code)
    if family and (
        features.get("inverter_family") != family.value or features.get("family_source")
    ):
        return None
    if (
        not family
        and not features.get("family_source")
        and features.get("inverter_family") not in (None, "UNKNOWN")
    ):
        return None
    source = (
        "override"
        if co._get_device_grid_type(serial)
        else features.get("family_source") or "H19"
    )
    if code == DEVICE_TYPE_CODE_SNA_PRO_EU:
        source = "H19"
    return Observation(
        code,
        firmware,
        rating,
        words,
        family.value if family else "UNKNOWN",
        features.get("grid_type", "?"),
        source,
        device.get("model") or "Unknown",
    )


def overlaps(hass: HomeAssistant, entry: ConfigEntry, serial: str) -> bool:
    devices_for_id = dr.async_get(hass).async_get_devices(
        identifiers={(DOMAIN, serial)}
    )
    if any(device.config_entry_id != entry.entry_id for device in devices_for_id):
        return True
    for peer in hass.config_entries.async_entries(
        DOMAIN, include_ignore=False, include_disabled=False
    ):
        if peer.entry_id == entry.entry_id:
            continue
        mode = peer.data.get(CONF_CONNECTION_TYPE, CONNECTION_TYPE_HTTP)
        runtime = getattr(peer, "runtime_data", None)
        devices = (getattr(runtime, "data", None) or {}).get("devices", {})
        if serial.upper() in _local_claims(peer, mode) | _serials(devices):
            return True
    return False


def status(record: Any, obs: Observation | None, shared: bool) -> str:
    """Resolve precedence without changing the device's capabilities."""
    if (
        not isinstance(record, Mapping)
        or type(record.get("version")) is not int
        or record["version"] != 1
        or not isinstance(record.get("catalog"), str)
        or record["catalog"] not in CATALOG
        or type(record.get("h19")) is not int
        or (record.get("rating") is not None and type(record["rating"]) is not int)
    ):
        return "invalid"
    if (
        record.keys() != {"version", "catalog", "h19", "rating", "firmware"}
        or not isinstance(record["firmware"], str)
        or not 0 < record["h19"] < 65535
        or (record["rating"] is not None and not 0 <= record["rating"] <= 15)
    ):
        return "invalid"
    if shared:
        return "overlap"
    if obs is None:
        return "missing"
    if obs.automatic:
        model = obs.detected.upper().removeprefix("EG4-").replace("KXP", "000XP")
        return "retired" if model == CATALOG[record["catalog"]].upper() else "conflict"
    return "active" if record == obs.record(record["catalog"]) else "changed"


def presentation(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """Expose decisions separately from the raw diagnostic inventory."""
    hints = selections(entry)
    devices = (entry.runtime_data.data or {}).get("devices", {})
    result = {}
    for serial in hints.keys() | {
        s for s, d in devices.items() if d.get("type") == "inverter"
    }:
        obs = observe(entry, serial)
        state = (
            status(hints[serial], obs, overlaps(hass, entry, serial))
            if serial in hints
            else "automatic"
        )
        detected = devices.get(serial, {}).get("model") or "Unknown"
        result[serial] = {
            "detected": detected,
            "effective": CATALOG[hints[serial]["catalog"]]
            if state == "active"
            else detected,
            "state": state,
            "observed_h19": obs.h19 if obs else None,
        }
    return result


@callback
def watch_labels(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reconcile after publication, option edits and peer ownership changes."""
    co = entry.runtime_data
    registry = dr.async_get(hass)
    warnings: dict[str, str] = {}
    applied = co.display_models

    @callback
    def reconcile() -> None:
        hints = selections(entry)
        if not (hints or applied or warnings):
            return
        rows = presentation(hass, entry)
        for serial in set(applied) | set(warnings) | hints.keys():
            row = rows.get(serial, {})
            state = row.get("state", "automatic")
            if state == "retired":
                del hints[serial]
            issue = f"model_label_{entry.entry_id}_{serial}"
            if state != warnings.get(serial):
                if serial in warnings:
                    ir.async_delete_issue(hass, DOMAIN, issue)
                    del warnings[serial]
                if state not in ("active", "automatic", "retired"):
                    ir.async_create_issue(
                        hass,
                        DOMAIN,
                        issue,
                        is_fixable=False,
                        severity=ir.IssueSeverity.WARNING,
                        translation_key=f"model_label_{state}",
                        translation_placeholders={"device": f"…{serial[-4:]}"},
                    )
                    warnings[serial] = state

            device = registry.async_get_device_by_identifier(
                (DOMAIN, serial), entry.entry_id
            )
            old = applied.pop(serial, None)
            if state == "active":
                applied[serial] = row["effective"]
            if old != applied.get(serial):
                co.clear_device_info_caches()
            if device and device.config_entry_id == entry.entry_id:
                target = applied.get(serial, row.get("detected", "Unknown"))
                if device.model != target and (
                    state == "active" or (old and device.model == old)
                ):
                    registry.async_update_device(device.id, model=target)

        if hints != selections(entry):
            hass.config_entries.async_update_entry(
                entry, options=with_selections(entry, hints)
            )

    @callback
    def changed(change: Any, peer: ConfigEntry) -> None:
        if peer.domain == DOMAIN:
            reconcile()

    @callback
    def cleanup() -> None:
        for serial in warnings:
            ir.async_delete_issue(
                hass, DOMAIN, f"model_label_{entry.entry_id}_{serial}"
            )
        for serial, label in applied.items():
            device = registry.async_get_device_by_identifier(
                (DOMAIN, serial), entry.entry_id
            )
            if device and device.model == label:
                model = (
                    (co.data or {})
                    .get("devices", {})
                    .get(serial, {})
                    .get("model", "Unknown")
                )
                registry.async_update_device(device.id, model=model)

    entry.async_on_unload(co.async_add_listener(reconcile))
    entry.async_on_unload(
        async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, changed)
    )
    entry.async_on_unload(cleanup)
    reconcile()
