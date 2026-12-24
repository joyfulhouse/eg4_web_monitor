"""Report competing physical device claims without changing ownership."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
import re

from homeassistant.config_entries import (
    SIGNAL_CONFIG_ENTRY_CHANGED,
    ConfigEntry,
    ConfigEntryChange,
    ConfigEntryState,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from . import repair_registry as ir
from .const import (
    CONF_CONNECTION_TYPE,
    CONF_INVERTER_SERIAL,
    CONF_LOCAL_TRANSPORTS,
    CONF_PLANT_ID,
    CONNECTION_TYPE_DONGLE,
    CONNECTION_TYPE_HTTP,
    CONNECTION_TYPE_HYBRID,
    CONNECTION_TYPE_LOCAL,
    CONNECTION_TYPE_MODBUS,
    DOMAIN,
)

_ISSUE = "overlapping_entries"
_SERIAL = re.compile(r"[A-Za-z0-9]{10}")
_LEGACY = (CONNECTION_TYPE_DONGLE, CONNECTION_TYPE_MODBUS)


def _serials(values: Iterable[object]) -> set[str]:
    """Only accept physical serials, never a group, station or bank identifier."""
    return {
        value.upper()
        for value in values
        if isinstance(value, str) and _SERIAL.fullmatch(value)
    }


def _local_claims(entry: ConfigEntry, mode: str) -> set[str]:
    """Prefer current transport rows over obsolete flat keys."""
    if mode not in (*_LEGACY, CONNECTION_TYPE_LOCAL, CONNECTION_TYPE_HYBRID):
        return set()
    transports = entry.data.get(CONF_LOCAL_TRANSPORTS)
    if isinstance(transports, (list, tuple)) and transports:
        return _serials(
            row.get("serial") for row in transports if isinstance(row, Mapping)
        )
    if mode in (*_LEGACY, CONNECTION_TYPE_HYBRID):
        return _serials([entry.data.get(CONF_INVERTER_SERIAL)])
    return set()


def _station_claims(entry: ConfigEntry, plant: str) -> set[str] | None:
    """Only a loaded station for the current plant can confirm cloud membership."""
    if entry.state is not ConfigEntryState.LOADED:
        return None
    station = getattr(getattr(entry, "runtime_data", None), "station", None)
    if station is None or str(station.id) != plant:
        return None
    return _serials(
        device.serial_number
        for device in (*station.all_inverters, *station.all_mid_devices)
    )


def _entry_label(entry: ConfigEntry) -> str:
    """Keep user-supplied titles inside a single Markdown code span."""
    title = " ".join(entry.title.replace("`", "'").split())
    return f"`{title} ({entry.entry_id[-6:]})`"


@callback
def async_watch_entry_overlap(hass: HomeAssistant) -> None:
    """Watch entry lifecycle changes once for the lifetime of the integration."""
    confirmed: dict[tuple[str, str], set[str]] = {}
    warned = False

    @callback
    def reconcile() -> None:
        """Use station membership, not stale discovery snapshots or shared registry rows."""
        nonlocal warned
        owners: dict[str, list[str]] = defaultdict(list)
        enabled_cloud: set[tuple[str, str]] = set()
        entries = hass.config_entries.async_entries(
            DOMAIN, include_ignore=False, include_disabled=False
        )
        for entry in entries:
            mode = entry.data.get(CONF_CONNECTION_TYPE, CONNECTION_TYPE_HTTP)
            serials = _local_claims(entry, mode)
            if mode in (CONNECTION_TYPE_HTTP, CONNECTION_TYPE_HYBRID):
                plant = str(entry.data.get(CONF_PLANT_ID))
                key = (entry.entry_id, plant)
                enabled_cloud.add(key)
                if (claims := _station_claims(entry, plant)) is not None:
                    confirmed[key] = claims
                serials.update(confirmed.get(key, ()))
            for serial in serials:
                owners[serial].append(_entry_label(entry))

        for stale in confirmed.keys() - enabled_cloud:
            del confirmed[stale]
        conflicts = [
            f"- `{serial}`: {', '.join(sorted(labels))}"
            for serial, labels in sorted(owners.items())
            if len(labels) > 1
        ]
        if conflicts:
            ir.async_create_issue(
                hass,
                DOMAIN,
                _ISSUE,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=_ISSUE,
                translation_placeholders={"conflicts": "\n".join(conflicts)},
            )
        elif warned or len(entries) < 2 or not enabled_cloud - confirmed.keys():
            # Preserve HA's restored dismissal during initial cloud discovery,
            # but discard it once the absence of an overlap is known.
            ir.async_delete_issue(hass, DOMAIN, _ISSUE)
        warned = bool(conflicts)

    @callback
    def entry_changed(change: ConfigEntryChange, entry: ConfigEntry) -> None:
        """Include setup completion, reconfiguration, disable and removal."""
        if entry.domain == DOMAIN:
            reconcile()

    async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, entry_changed)
    reconcile()


# Read-only views for the evidence bundle (evidence.py), which reports the
# same claims this watcher compares without creating or deleting issues.
local_claims = _local_claims
station_claims = _station_claims
