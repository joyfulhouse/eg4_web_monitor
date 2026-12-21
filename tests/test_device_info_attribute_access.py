"""Device infos are built and read by attribute, never as mappings (#796).

``DeviceInfo`` is a dataclass with a compatibility mapping layer in Home
Assistant 2026.11, the minimum in ``hacs.json``, where the mapping methods
(``update()``, ``info[key]`` reads and writes, ``in``, ``get()``, ``keys()``,
``items()``) are silent. HA 2026.12 makes each of them log a deprecation
warning, and they stop working in 2027.12. Attribute access and constructor
keywords work on both. These tests make every mapping method raise and then build each kind of
device info the integration publishes, so a reintroduced dict-style access
fails here instead of warning in a user's log.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.helpers.device_registry import DeviceInfo

from custom_components.eg4_web_monitor import coordinator_mixins
from custom_components.eg4_web_monitor.base_entity import EG4BatteryBankEntity
from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.coordinator_mixins import DeviceInfoMixin
from custom_components.eg4_web_monitor.gridboss_topology import (
    GRIDBOSS_GROUP_MODEL_ID,
    GRIDBOSS_MODEL_ID,
)

SERIAL = "1234567890"
GRIDBOSS = "9876543210"
GROUP = "parallel_group_a"
BATTERY = f"{SERIAL}-01"

#: The DeviceInfo mapping methods HA 2026.12 deprecates.
_MAPPING_METHODS = (
    "__getitem__",
    "__setitem__",
    "__contains__",
    "get",
    "update",
    "keys",
    "items",
)


@pytest.fixture
def strict_device_info(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make every DeviceInfo mapping method raise."""

    def _forbidden(name: str) -> Any:
        def method(self: Any, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError(f"dict-style DeviceInfo access: {name}{args}")

        return method

    for name in _MAPPING_METHODS:
        monkeypatch.setattr(DeviceInfo, name, _forbidden(name))
    yield


@pytest.fixture
def linked(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every parent is registered, so each child carries a via_device_id."""
    monkeypatch.setattr(
        coordinator_mixins,
        "_get_device_id_by_identifier",
        lambda hass, identifier, *, config_entry_id: f"id-{identifier[1]}",
    )
    # A parallel group not yet claimed by any entry.
    monkeypatch.setattr(
        coordinator_mixins, "get_topology_device", lambda *args, **kwargs: None
    )


def _mixin() -> DeviceInfoMixin:
    mixin = DeviceInfoMixin.__new__(DeviceInfoMixin)
    mixin.hass = MagicMock()  # type: ignore[attr-defined]
    mixin.entry = MagicMock(entry_id="entry1")  # type: ignore[attr-defined]
    mixin.plant_id = "12345"  # type: ignore[attr-defined]
    mixin.station = None  # type: ignore[attr-defined]
    mixin.client = SimpleNamespace(base_url="https://monitor.example")  # type: ignore[attr-defined]
    mixin.display_models = {SERIAL: "18kPV"}  # type: ignore[attr-defined]
    mixin.data = {  # type: ignore[attr-defined]
        "station": {"name": "Home"},
        "devices": {
            SERIAL: {
                "type": "inverter",
                "model": "18KPV",
                "firmware_version": "FAAB-2727",
                "sensors": {"battery_bank_count": 1, "battery_bank_soc": 50},
                "batteries": {BATTERY: {"battery_model": "LL"}},
            },
            GRIDBOSS: {"type": "gridboss", "model": "GridBOSS"},
            GROUP: {
                "type": "parallel_group",
                "name": "Parallel Group A",
                "model": "Parallel Group",
                "member_serials": [SERIAL, GRIDBOSS],
                "consumption_source": "gridboss",
            },
        },
    }
    return mixin


def test_strict_fixture_catches_dict_style_access(strict_device_info: None) -> None:
    """Guard the guard: each deprecated access really raises."""
    info = DeviceInfo(identifiers={(DOMAIN, SERIAL)}, name="x")
    with pytest.raises(AssertionError):
        info.update({"model": "y"})
    with pytest.raises(AssertionError):
        _ = info["name"]
    with pytest.raises(AssertionError):
        info["configuration_url"] = "https://example"
    with pytest.raises(AssertionError):
        _ = "name" in info


def test_every_device_info_builds_by_attribute(
    strict_device_info: None, linked: None
) -> None:
    mixin = _mixin()

    inverter = mixin.get_device_info(SERIAL)
    gridboss = mixin.get_device_info(GRIDBOSS)
    group = mixin.get_device_info(GROUP)
    bank = mixin.get_battery_bank_device_info(SERIAL)
    battery = mixin.get_battery_device_info(SERIAL, BATTERY)
    port = mixin.get_smart_port_device_info(GRIDBOSS, 1)
    station = mixin.get_station_device_info()

    infos = (inverter, gridboss, group, bank, battery, port, station)
    for info in infos:
        # A real DeviceInfo, not a plain dict cast to one.
        assert isinstance(info, DeviceInfo)

    assert inverter is not None and gridboss is not None and group is not None
    assert inverter.name == f"18KPV {SERIAL}"
    assert inverter.model == "18kPV"
    assert inverter.serial_number == SERIAL
    assert inverter.sw_version == "FAAB-2727"
    assert group.model_id == GRIDBOSS_GROUP_MODEL_ID
    assert gridboss.model_id == GRIDBOSS_MODEL_ID
    assert bank is not None and battery is not None and port is not None
    assert bank.name == f"Battery Bank {SERIAL}"
    assert bank.model == "18KPV Battery Bank"
    assert bank.via_device_id == f"id-{SERIAL}"
    assert battery.via_device_id == f"id-{SERIAL}_battery_bank"
    assert port.via_device_id == f"id-{GRIDBOSS}"
    assert station is not None
    assert station.configuration_url == (
        "https://monitor.example/WManage/web/config/plant/edit/12345"
    )

    # Cached results are reused, and read by attribute on the way out.
    assert mixin.get_device_info(SERIAL) is inverter
    assert mixin.get_battery_bank_device_info(SERIAL) is bank


def test_battery_bank_fallback_builds_by_attribute(
    strict_device_info: None, linked: None
) -> None:
    """The entity's own fallback, used before the bank device data exists."""
    coordinator = _mixin()
    coordinator.data["devices"][SERIAL]["sensors"] = {}  # type: ignore[attr-defined]
    entity = EG4BatteryBankEntity.__new__(EG4BatteryBankEntity)
    entity.coordinator = coordinator  # type: ignore[assignment]
    entity._serial = SERIAL
    info = entity.device_info
    assert isinstance(info, DeviceInfo)
    assert info.name == f"Battery Bank ({SERIAL})"
    assert info.via_device_id == f"id-{SERIAL}"
