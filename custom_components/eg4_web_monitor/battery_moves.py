"""Tell the owner when a battery now reports through another inverter (#836).

A battery's device and entities carry the serial number of its inverter, so a
battery that moves gets a second set of them. Home Assistant can't merge two
histories, so both sets stay and a Repairs notice names them. Nothing here
changes or deletes a device, an entity or its history.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, issue_registry

from . import repair_registry as ir
from .const import DEVICE_TYPE_INVERTER, DOMAIN
from .device_removal import parent_battery_ok

if TYPE_CHECKING:
    from .coordinator import EG4DataUpdateCoordinator

# How many good battery reads in a row have to agree.
CONFIRMING_READS = 5
# Shorter names are positions or truncated reads, not serial numbers.
_MIN_SERIAL_LENGTH = 10


@dataclass
class MoveEvidence:
    """Good reads in a row that found a battery under the new inverter only."""

    new_inverter: str
    old_read: datetime
    new_read: datetime
    count: int = 0


@callback
def async_check_moved_batteries(
    coordinator: "EG4DataUpdateCoordinator", data: dict[str, Any]
) -> None:
    """Create or withdraw the notices, once per successful refresh.

    A battery has moved if one inverter reports its serial number, another one of
    this entry still has a device for it, and that one's battery reads succeed
    without it. A failed read, a connection that is down and a value that is only
    carried forward add nothing. A battery that both report has not moved.
    """
    batteries = {
        str(serial): device.get("batteries") or {}
        for serial, device in (data.get("devices") or {}).items()
        if isinstance(device, dict) and device.get("type") == DEVICE_TYPE_INVERTER
    }
    _withdraw_outdated(coordinator.hass, batteries)
    # A battery that is back starts from zero if it moves again.
    for reported in batteries.values():
        for key in reported:
            coordinator.battery_moves.pop(key, None)
    if len(batteries) < 2:
        return
    readable = parent_battery_ok(coordinator, data)
    for new, reported in batteries.items():
        for key, values in reported.items():
            battery = key.removeprefix(f"{new}-")
            if battery == key or len(battery) < _MIN_SERIAL_LENGTH:
                continue
            for old, others in batteries.items():
                if old == new:
                    continue
                if f"{old}-{battery}" in others or not _both_registered(
                    coordinator, f"{old}-{battery}", key
                ):
                    coordinator.battery_moves.pop(f"{old}-{battery}", None)
                elif readable.get(old) and readable.get(new):
                    _count(coordinator, battery, old, new, values)


def _both_registered(coordinator: "EG4DataUpdateCoordinator", *keys: str) -> bool:
    registry = dr.async_get(coordinator.hass)
    return all(
        registry.async_get_device_by_identifier(
            (DOMAIN, key), coordinator.entry.entry_id
        )
        for key in keys
    )


@callback
def async_withdraw_without_devices(hass: HomeAssistant) -> None:
    """Withdraw the notices whose devices are gone, after an entry was removed."""
    _withdraw_outdated(hass, {})


def _withdraw_outdated(
    hass: HomeAssistant, batteries: dict[str, dict[str, Any]]
) -> None:
    """Withdraw a notice when the old inverter reports the battery, or a device is gone.

    This starts from the notices, not from the inverters: the old inverter or its
    whole entry may be gone. A notice outlives a reload, but not a restart.
    """
    devices = dr.async_get(hass)
    for issue in list(issue_registry.async_get(hass).issues.values()):
        if issue.domain != DOMAIN or issue.translation_key != "battery_moved":
            continue
        names = issue.translation_placeholders or {}
        old, new, battery = (
            names.get(name, "") for name in ("old_inverter", "new_inverter", "battery")
        )
        if f"{old}-{battery}" in batteries.get(old, {}) or not all(
            devices.async_get_devices(identifiers={(DOMAIN, f"{inverter}-{battery}")})
            for inverter in (old, new)
        ):
            ir.async_delete_issue(hass, DOMAIN, issue.issue_id)


def _count(
    coordinator: "EG4DataUpdateCoordinator",
    battery: str,
    old: str,
    new: str,
    values: dict[str, Any],
) -> None:
    """Count a read if both inverters answered since the last one."""
    old_read = getattr(
        coordinator.get_inverter_object(old), "_battery_cache_time", None
    )
    new_read = values.get("battery_last_seen")
    if not isinstance(old_read, datetime) or not isinstance(new_read, datetime):
        return
    old_key = f"{old}-{battery}"
    evidence = coordinator.battery_moves.get(old_key)
    if evidence is None or evidence.new_inverter != new:
        evidence = MoveEvidence(new, old_read, new_read)
        coordinator.battery_moves[old_key] = evidence
    elif old_read <= evidence.old_read or new_read <= evidence.new_read:
        return
    evidence.old_read, evidence.new_read = old_read, new_read
    evidence.count += 1
    if evidence.count != CONFIRMING_READS:
        return
    ir.async_create_issue(
        coordinator.hass,
        DOMAIN,
        f"battery_moved_{old_key}",
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="battery_moved",
        translation_placeholders={
            "battery": battery,
            "old_inverter": old,
            "new_inverter": new,
        },
    )
