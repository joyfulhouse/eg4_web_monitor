"""Run the real integration against one recorded device and describe the result.

Home Assistant, the coordinator, the entity platforms and pylxpweb are all real.
Only the wire is replaced: register reads and writes on the two network
transports, and ``LuxpowerClient._request`` for the portal. So a snapshot shows
what a user with that device gets, and what each control puts on the wire.

Device data lives in ``fixtures/product_baseline/devices``. ``sources`` in each
file says for every block whether it was recorded or is synthetic.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import time as dt_time, timedelta
import importlib
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pylxpweb.client import LuxpowerClient
from pylxpweb.exceptions import LuxpowerAPIError
from pylxpweb.transports.config import TransportConfig, TransportType
from pylxpweb.transports.dongle import DongleTransport
from pylxpweb.transports.exceptions import TransportWriteError
from pylxpweb.transports.factory import create_transport_from_config
from pylxpweb.transports.modbus import ModbusTransport
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor import PLATFORMS
from custom_components.eg4_web_monitor._config_flow.discovery import (
    _read_device_info_from_transport,
    build_device_config,
    detect_grid_type,
)
from custom_components.eg4_web_monitor.const import DOMAIN

FIXTURES = Path(__file__).parent / "fixtures" / "product_baseline"
MODES = ("cloud", "modbus", "dongle", "hybrid", "hybrid-dongle")
PLANT_ID = 10001
NOW = "2026-01-15 20:00:00+00:00"  # noon in the test time zone
# Longer than every poll interval, so each refresh reads everything again.
BETWEEN_REFRESHES = timedelta(minutes=70)
CONTROL_PLATFORMS = ("number", "select", "switch", "time", "button")
_LOCAL = {
    "modbus": "modbus_tcp",
    "dongle": "wifi_dongle",
    "hybrid": "modbus_tcp",
    "hybrid-dongle": "wifi_dongle",
}
_CONNECTION = {"cloud": "http", "hybrid": "hybrid", "hybrid-dongle": "hybrid"}
_REAL_SLEEP = asyncio.sleep
# Home Assistant imports missing platforms in a thread while the first refresh
# runs. Importing them here makes the order the same in every run.
for _platform in PLATFORMS:
    importlib.import_module(f"custom_components.eg4_web_monitor.{_platform}")


def load_device(device_id: str) -> dict[str, Any]:
    """Return one device fixture with integer register addresses."""
    data: dict[str, Any] = json.loads(
        (FIXTURES / "devices" / f"{device_id}.json").read_text()
    )
    for space in ("holding", "input"):
        data[space] = {int(address): word for address, word in data[space].items()}
    return data


def dongle_serial(number: int) -> str:
    """Return the made-up dongle serial of the site's nth device."""
    return f"BASELINE{number:02d}"


@dataclass
class FakeSite:
    """The devices of one config entry, as the wire and the portal see them."""

    devices: list[dict[str, Any]]
    group: str = ""
    writes: list[str] = field(default_factory=list)
    reads: list[tuple[str, str, int, int]] = field(default_factory=list)
    requests: list[str] = field(default_factory=list)
    local_writes_fail: bool = False
    # Connections made with another unit ID or dongle serial than the device has.
    misaddressed: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._initial = deepcopy(self.devices)

    def restore(self) -> None:
        """Undo every write, so each control probe starts from the recording."""
        for device, initial in zip(self.devices, self._initial, strict=True):
            for key in ("holding", "portal"):
                device[key] = deepcopy(initial[key])
        self.writes.clear()

    def by_host(self, host: str) -> dict[str, Any]:
        return self.devices[int(host.rsplit(".", 1)[1]) - 1]

    def check_address(self, host: str, address: int | str) -> None:
        """Note a connection that a real gateway would pass to another device."""
        number = int(host.rsplit(".", 1)[1])
        if address not in (number, dongle_serial(number)):
            self.misaddressed.append(f"{host}: {address}")

    def by_serial(self, serial: str) -> dict[str, Any]:
        return next(d for d in self.devices if d["serial"] == serial)

    # -- wire ---------------------------------------------------------------

    def read(self, host: str, space: str, address: int, count: int) -> list[int]:
        device = self.by_host(host)
        self.reads.append((device["serial"], space, address, count))
        words = device[space]
        return [words.get(address + offset, 0) for offset in range(count)]

    def write(self, host: str, address: int, values: list[int]) -> None:
        device = self.by_host(host)
        self.writes.append(
            f"{device['serial']} H{address}={','.join(map(str, values))}"
            + (" (failed)" if self.local_writes_fail else "")
        )
        if self.local_writes_fail:
            raise TransportWriteError("No answer")
        device["holding"].update(enumerate(values, start=address))

    # -- portal -------------------------------------------------------------

    def portal_parameters(self, serial: str, start: int, count: int) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for address, size, values in self.by_serial(serial)["portal"]:
            if start <= address and address + size <= start + count:
                result.update(values)
        return result

    def _set_portal(self, serial: str, name: str, value: Any) -> None:
        for _, _, values in self.by_serial(serial)["portal"]:
            if name in values:
                values[name] = value

    def overview(self) -> list[dict[str, Any]]:
        rows = []
        for device in self.devices:
            gridboss = device["type_code"] == 50
            zero = {
                key: 0
                for key in (
                    "ppv pCharge pDisCharge pConsumption vBat totalYielding "
                    "totalDischarging totalExport totalUsage"
                ).split()
            }
            rows.append(
                {
                    "serialNum": device["serial"],
                    "statusText": "normal",
                    "deviceType": 9 if gridboss else 6,
                    "deviceTypeText": device["cloud_model"],
                    "phase": 1,
                    "plantId": PLANT_ID,
                    "plantName": "Baseline",
                    **zero,
                    **{f"{key}Text": "0" for key in zero},
                    "soc": "50 %",
                    "parallelGroup": self.group,
                    "parallelIndex": "",
                    "parallelInfo": "",
                    "parallelModel": "",
                }
            )
        return rows

    def group_details(self) -> dict[str, Any]:
        midbox = [d["serial"] for d in self.devices if d["type_code"] == 50]
        return {
            "success": True,
            "deviceType": 6,
            "parallelMidboxSn": midbox[0] if midbox else None,
            "total": len(self.devices) if self.group else 0,
            "devices": [
                {
                    "serialNum": device["serial"],
                    "deviceType": 9 if device["type_code"] == 50 else 6,
                    "subDeviceType": 0,
                    "phase": 1,
                    "dtc": 1,
                    "machineType": 1,
                    "parallelIndex": str(index),
                    "parallelNumText": str(len(self.devices)),
                    "lost": False,
                    "roleText": "Primary" if index == 1 else "Subordinate",
                }
                for index, device in enumerate(self.devices, start=1)
            ]
            if self.group
            else [],
        }

    def request(self, endpoint: str, data: dict[str, Any]) -> dict[str, Any]:
        """Answer one portal request, recording it when it is a command."""
        path = endpoint.removeprefix("/WManage/")
        serial = str(data.get("inverterSn") or data.get("serialNum") or "")
        self.requests.append(f"{serial or 'station'} {path.rsplit('/', 1)[1]}")
        account = json.loads((FIXTURES / "account.json").read_text())
        if path == "api/login":
            return account["login"]
        if path.startswith("web/config/plant/list"):
            return {"total": 1, "rows": [account["plant"]]}
        if path == "api/inverterOverview/list":
            rows = self.overview()
            return {"success": True, "total": len(rows), "rows": rows}
        if path == "api/inverterOverview/getParallelGroupDetails":
            return self.group_details()
        if path == "api/inverter/getInverterRuntime":
            return deepcopy(self.by_serial(serial)["api"]["runtime"])
        if path.startswith("api/inverter/getInverterEnergyInfo"):
            return deepcopy(self.by_serial(serial)["api"]["energy"])
        if path == "api/battery/getBatteryInfo":
            return deepcopy(self.by_serial(serial)["api"]["battery"])
        if path == "api/midbox/getMidboxRuntime":
            midbox = self.by_serial(serial)["api"].get("midbox")
            if midbox is None:
                raise LuxpowerAPIError("DEVICE_ERROR_UNSUPPORT_DEVICE_TYPE")
            return deepcopy(midbox)
        if path == "web/maintain/remoteRead/read":
            start, count = int(data["startRegister"]), int(data["pointNumber"])
            return {
                "success": True,
                "inverterSn": serial,
                "deviceType": 6,
                "startRegister": start,
                "pointNumber": count,
                "valueFrame": "",
                **self.portal_parameters(serial, start, count),
            }
        if path == "web/config/quickCharge/getStatusInfo":
            charging = self.by_serial(serial)["api"]["runtime"].get(
                "hasUnclosedQuickChargeTask", False
            )
            return {
                "success": True,
                "hasUnclosedQuickChargeTask": charging,
                "remainTimeBeforeQuickChargeStop": 1800 if charging else 0,
            }
        if path.startswith(
            ("web/maintain/remoteSet/", "web/config/quick", "web/config/plant/edit")
        ):
            shown = {
                key: value
                for key, value in data.items()
                if key not in ("inverterSn", "clientType", "remoteSetType")
            }
            self.writes.append(
                f"{serial or 'station'} {path.rsplit('/', 1)[1]} "
                + " ".join(f"{key}={value}" for key, value in sorted(shown.items()))
            )
            if "holdParam" in data:
                self._set_portal(serial, data["holdParam"], data["valueText"])
            if "functionParam" in data:
                self._set_portal(
                    serial, data["functionParam"], data["enable"] == "true"
                )
            if "bitParam" in data:
                self._set_portal(serial, data["bitParam"], data["value"])
            return {"success": True}
        raise LuxpowerAPIError(f"Not available in the baseline: {path}")


class _FakeUnit:
    """The register client a connected ``ModbusTransport`` talks to."""

    owns_link = True
    released = True

    def __init__(self, site: FakeSite, host: str) -> None:
        self._site = site
        self._host = host

    async def read_input_registers(self, address: int, count: int) -> list[int]:
        return self._site.read(self._host, "input", address, count)

    async def read_holding_registers(self, address: int, count: int) -> list[int]:
        return self._site.read(self._host, "holding", address, count)

    async def write_register(self, address: int, value: int) -> None:
        self._site.write(self._host, address, [value])

    async def write_registers(self, address: int, values: list[int]) -> None:
        self._site.write(self._host, address, list(values))

    def close(self) -> None:
        """Nothing to close."""

    async def aclose(self) -> None:
        """Nothing to close."""


@contextmanager
def fake_wire(site: FakeSite) -> Iterator[None]:
    """Route both network transports and the portal client to ``site``."""

    async def modbus_connect(self: ModbusTransport) -> None:
        site.check_address(self.host, self.unit_id)
        self._unit = _FakeUnit(site, self.host)
        self._mark_connected()

    async def dongle_dial(self: DongleTransport, channel: Any) -> None:
        site.check_address(self.host, self.dongle_serial)
        channel.connected = True

    async def dongle_input(
        self: DongleTransport, address: int, count: int
    ) -> list[int]:
        return site.read(self.host, "input", address, count)

    async def dongle_holding(
        self: DongleTransport, address: int, count: int
    ) -> list[int]:
        return site.read(self.host, "holding", address, count)

    async def dongle_write(
        self: DongleTransport, address: int, values: list[int]
    ) -> bool:
        site.write(self.host, address, values)
        return True

    async def portal(
        self: LuxpowerClient,
        method: str,
        endpoint: str,
        *,
        data: dict[str, Any] | None = None,
        cache_key: str | None = None,
        cache_endpoint: str | None = None,
        single_attempt: bool = False,
        _retry_count: int = 0,
    ) -> dict[str, Any]:
        return site.request(endpoint, data or {})

    async def no_wait(delay: float, result: Any = None) -> Any:
        """Settle delays and retry pauses have nothing to wait for here."""
        return await _REAL_SLEEP(0, result)

    with (
        patch.object(ModbusTransport, "_connect_locked", modbus_connect),
        patch.object(DongleTransport, "_dial", dongle_dial),
        patch.object(DongleTransport, "_read_input_registers", dongle_input),
        patch.object(DongleTransport, "_read_holding_registers", dongle_holding),
        patch.object(DongleTransport, "_write_holding_registers", dongle_write),
        patch.object(LuxpowerClient, "_request", portal),
        patch("asyncio.sleep", no_wait),
    ):
        yield


async def discover(device: dict[str, Any], number: int, kind: str) -> dict[str, Any]:
    """Store the site's nth device the way the local config flow does."""
    host = f"192.0.2.{number}"
    dongle = dongle_serial(number) if kind == "wifi_dongle" else None
    port = 8000 if dongle else 502
    config = TransportConfig(
        host=host,
        port=port,
        serial=device["serial"],
        transport_type=TransportType(kind),
        dongle_serial=dongle,
        **({} if dongle else {"unit_id": number}),
    )
    transport: Any = create_transport_from_config(config)
    await transport.connect()
    try:
        found = await _read_device_info_from_transport(transport, device["serial"])
    finally:
        await transport.disconnect()
    return build_device_config(
        found,
        kind,
        host=host,
        port=port,
        dongle_serial=dongle,
        unit_id=None if dongle else number,
        grid_type=detect_grid_type(found),
    )


async def build_entry(
    site: FakeSite,
    mode: str,
    options: dict[str, Any] | None = None,
    kinds: Sequence[str] | None = None,
) -> MockConfigEntry:
    """Return the config entry a user of ``mode`` has for ``site``.

    ``kinds`` gives each device its own kind of local connection.
    """
    data: dict[str, Any] = {
        "connection_type": _CONNECTION.get(mode, "local"),
        "dst_sync": False,
    }
    if mode in _CONNECTION:
        data |= {
            "username": "baseline",
            "password": "baseline",
            "base_url": "https://monitor.eg4electronics.com",
            "verify_ssl": True,
            "plant_id": str(PLANT_ID),
            "plant_name": "Baseline",
        }
    if mode in _LOCAL:
        data["local_transports"] = [
            await discover(device, index, kind)
            for index, (device, kind) in enumerate(
                zip(
                    site.devices,
                    kinds or [_LOCAL[mode]] * len(site.devices),
                    strict=True,
                ),
                start=1,
            )
        ]
    return MockConfigEntry(
        domain=DOMAIN, data=data, options=options or {}, title="Baseline", version=3
    )


@dataclass
class Running:
    """A loaded entry plus the enabled-by-default flags the registry hides."""

    hass: HomeAssistant
    entry: MockConfigEntry
    site: FakeSite
    default_enabled: dict[str, bool]

    @property
    def coordinator(self) -> Any:
        return self.entry.runtime_data


@contextmanager
def enable_everything(defaults: dict[str, bool]) -> Iterator[None]:
    """Load entities that are disabled by default too, and note which they are."""
    original = er.EntityRegistry.async_get_or_create

    def get_or_create(
        self: er.EntityRegistry,
        domain: str,
        platform: str,
        unique_id: str,
        **kwargs: Any,
    ) -> er.RegistryEntry:
        if platform == DOMAIN and "disabled_by" in kwargs:
            defaults[f"{domain}|{unique_id}"] = kwargs["disabled_by"] is None
            kwargs["disabled_by"] = None
        return original(self, domain, platform, unique_id, **kwargs)

    with patch.object(er.EntityRegistry, "async_get_or_create", get_or_create):
        yield


def _enabled_but_not_loaded(hass: HomeAssistant, entry: MockConfigEntry) -> bool:
    return any(
        item.disabled_by is None and hass.states.get(item.entity_id) is None
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    )


async def start(
    hass: HomeAssistant,
    site: FakeSite,
    entry: MockConfigEntry,
    clock: Any,
    *,
    refreshes: int = 3,
) -> Running:
    """Set the entry up and let its deferred reads finish.

    A LOCAL entry publishes static data first, then reads the registers, then
    the parameters, so it needs three refreshes to settle.
    """
    defaults: dict[str, bool] = {}
    entry.add_to_hass(hass)
    with enable_everything(defaults):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

        async def settle() -> None:
            for _ in range(refreshes):
                clock.tick(BETWEEN_REFRESHES)
                await entry.runtime_data.async_refresh()
                await hass.async_block_till_done(wait_background_tasks=True)

        await settle()
        if refreshes and _enabled_but_not_loaded(hass, entry):
            # The integration enables a port's entities once it knows the port's
            # mode. Home Assistant then reloads the entry after 30 seconds.
            assert await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done(wait_background_tasks=True)
            await settle()
    return Running(hass, entry, site, defaults)


# -- what the user sees ------------------------------------------------------

_ATTRIBUTES = {
    "unit_of_measurement": "unit",
    "device_class": "device_class",
    "state_class": "state_class",
    "options": "options",
    "min": "min",
    "max": "max",
    "step": "step",
    "icon": "icon",
}
# Values that depend on when the test runs, or on how often it polls.
VOLATILE_STATE = (
    "last_polled",
    "last_update",
    "api_request_rate",
    "api_peak_request_rate",
    "api_requests_today",
    "energy_sample_time",
)


def describe_entities(running: Running) -> dict[str, dict[str, Any]]:
    """Describe every entity of the entry, keyed by platform and unique ID."""
    registry = er.async_get(running.hass)
    devices = dr.async_get(running.hass)
    result: dict[str, dict[str, Any]] = {}
    for item in er.async_entries_for_config_entry(registry, running.entry.entry_id):
        key = f"{item.domain}|{item.unique_id}"
        state = running.hass.states.get(item.entity_id)
        device = devices.async_get(item.device_id) if item.device_id else None
        described: dict[str, Any] = {
            "entity_id": item.entity_id,
            "name": item.original_name,
            "translation_key": item.translation_key,
            "category": item.entity_category and str(item.entity_category),
            "device": device and sorted(i[1] for i in device.identifiers)[0],
            "enabled_by_default": running.default_enabled.get(key, True),
            "disabled_by": item.disabled_by and str(item.disabled_by),
            "precision": item.options.get("sensor", {}).get(
                "suggested_display_precision"
            ),
        }
        if state is not None:
            described["available"] = state.state != STATE_UNAVAILABLE
            for attribute, name in _ATTRIBUTES.items():
                if attribute in state.attributes:
                    value = state.attributes[attribute]
                    described[name] = (
                        list(map(str, value))
                        if isinstance(value, (list, tuple))
                        else value
                        if isinstance(value, (int, float))
                        else str(value)
                    )
            described["state"] = (
                "<volatile>"
                if any(part in item.unique_id for part in VOLATILE_STATE)
                else state.state
            )
        result[key] = {k: v for k, v in described.items() if v is not None}
    return result


def describe_devices(running: Running) -> dict[str, dict[str, Any]]:
    """Describe the device registry entries of the entry."""
    devices = dr.async_get(running.hass)
    result = {}
    for device in dr.async_entries_for_config_entry(devices, running.entry.entry_id):
        parent = device.via_device_id and devices.async_get(device.via_device_id)
        serial = sorted(i[1] for i in device.identifiers)[0]
        result[serial] = {
            "name": device.name,
            "model": device.model,
            "manufacturer": device.manufacturer,
            "sw_version": device.sw_version,
            "via": sorted(i[1] for i in parent.identifiers)[0] if parent else None,
        }
    return result


# -- what each control does --------------------------------------------------


def _probes(platform: str, entity: Any) -> Iterable[tuple[str, str, dict[str, Any]]]:
    """Yield (label, service, data) for each value worth trying."""
    if platform == "number":
        low, high = entity.min_value, entity.max_value
        step = entity.step or 1
        middle = low + round((high - low) / 2 / step) * step
        # One step above the lowest shows whether decimals reach the write.
        values = (low, round(low + step, 6), round(middle, 6), high)
        for value in dict.fromkeys(values):
            yield f"{value:g}", "set_value", {"value": value}
    elif platform == "select":
        for option in entity.options:
            yield option, "select_option", {"option": option}
    elif platform == "switch":
        yield "on", "turn_on", {}
        yield "off", "turn_off", {}
    elif platform == "time":
        yield "06:30", "set_value", {"time": dt_time(6, 30)}
    elif platform == "button":
        yield "press", "press", {}


_METHODS = {
    "set_value": "async_set_native_value",
    "set_time": "async_set_value",
    "select_option": "async_select_option",
    "turn_on": "async_turn_on",
    "turn_off": "async_turn_off",
    "press": "async_press",
}


def _raise_if_broken(err: BaseException) -> None:
    """A programming error is not a refusal, also when an entity wrapped it."""
    cause: BaseException | None = err
    while cause is not None:
        if isinstance(cause, (TypeError, AttributeError, NameError, AssertionError)):
            raise err
        cause = cause.__cause__ or cause.__context__


def _refusal(err: BaseException) -> str:
    key = getattr(err, "translation_key", None)
    return f"refused: {type(err).__name__} {key or str(err).splitlines()[0]}"


def _asked_for(site: FakeSite, refreshes: int) -> str:
    """Describe what a refresh button asked the portal and the registers for."""
    parts = ["coordinator refresh"] if refreshes else []
    parts += sorted(set(site.requests))
    parts += sorted(
        {
            f"{serial} reads {space} {address}-{address + count - 1}"
            for serial, space, address, count in site.reads
        }
    )
    return ", ".join(parts) or "nothing"


async def describe_controls(running: Running) -> dict[str, dict[str, str]]:
    """Operate every control and describe the write or the refusal.

    Home Assistant silently skips an unavailable entity. The entity's own method
    is called for those, so the snapshot also shows whether a write that gets
    past that check is still refused.
    """
    hass, coordinator = running.hass, running.coordinator
    clean = deepcopy(coordinator.data)
    refreshed = AsyncMock(wraps=coordinator._async_update_data)
    coordinator._async_update_data = refreshed
    result: dict[str, dict[str, str]] = {}
    for item in sorted(
        er.async_entries_for_config_entry(er.async_get(hass), running.entry.entry_id),
        key=lambda entry: (entry.domain, entry.unique_id),
    ):
        platform = item.domain
        if platform not in CONTROL_PLATFORMS:
            continue
        entity = hass.data["entity_components"][platform].get_entity(item.entity_id)
        if entity is None:
            continue
        state = hass.states.get(item.entity_id)
        offline = state is None or state.state == STATE_UNAVAILABLE
        described: dict[str, str] = {}
        for label, service, data in _probes(platform, entity):
            running.site.restore()
            coordinator.data = deepcopy(clean)
            # The duration number stores its value here for the next start.
            coordinator._quick_charge_minutes.clear()
            if platform == "button":
                # A press shortly after another one would only be postponed.
                coordinator._debounced_refresh.async_cancel()
                running.site.reads.clear()
                running.site.requests.clear()
                refreshed.reset_mock()
            try:
                if offline:
                    method = _METHODS["set_time" if platform == "time" else service]
                    await getattr(entity, method)(*data.values())
                else:
                    await hass.services.async_call(
                        platform,
                        service,
                        {"entity_id": item.entity_id, **data},
                        blocking=True,
                    )
                outcome = "; ".join(running.site.writes) or "no write"
                if platform == "button":
                    await hass.async_block_till_done(wait_background_tasks=True)
                    asked = _asked_for(running.site, refreshed.await_count)
                    outcome += f"; asked for: {asked}"
            except Exception as err:  # noqa: BLE001 - every refusal is a result
                _raise_if_broken(err)
                sent = "; ".join(running.site.writes)
                outcome = _refusal(err) + (f" after {sent}" if sent else "")
            described[("unavailable " if offline else "") + label] = outcome
        result[f"{platform}|{item.unique_id}"] = described
    running.site.restore()
    coordinator.data = clean
    del coordinator._async_update_data
    return result
