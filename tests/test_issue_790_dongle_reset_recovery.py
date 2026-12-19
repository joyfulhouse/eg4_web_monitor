"""Issue #790: one dongle peer reset must not trip local link-down.

Since the endpoint bus (#582) every local inverter reads through an
``EndpointBusCapability``. pylxpweb's ``BaseInverter.refresh()`` uses the
combined input read only when ``getattr(transport, "read_all_input_data",
None)`` is set; otherwise it fans runtime, energy and battery out as three
tracked reads that queue on the endpoint's admission gate. A dongle that resets
the session and then stays mute for the reconnect stalls the first read; the
two queued siblings then exceed the admission deadline without touching the
wire, and the three failures trip ``TRANSPORT_LINK_DOWN_THRESHOLD`` in a single
cycle. Before #582 the raw transports exposed the combined read directly, so a
reset cost at most one failure per cycle.

The same queueing starves the battery read whenever runtime alone outlasts the
admission deadline. A stale bank hides that until link-down clears it; then the
bank never repopulates while runtime keeps recovering.

These tests drive the real gate and a real pylxpweb inverter.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pylxpweb.devices import HybridInverter
from pylxpweb.devices.base import TRANSPORT_LINK_DOWN_THRESHOLD
from pylxpweb.transports import DongleTransport, ModbusSerialTransport, ModbusTransport
from pylxpweb.transports.capabilities import TransportCapabilities
from pylxpweb.transports.config import TransportConfig, TransportType
from pylxpweb.transports.data import (
    BatteryBankData,
    InverterEnergyData,
    InverterRuntimeData,
)
from pylxpweb.transports.exceptions import TransportTimeoutError

from custom_components.eg4_web_monitor import endpoint_bus
from custom_components.eg4_web_monitor.endpoint_bus import (
    EndpointBusCapability,
    EndpointBusRegistry,
)

SERIAL = "SYNTH07900"
# Long enough that a sibling queued behind it misses the patched admission
# deadline, as a real dongle reconnect + response timeout misses the 10 s one.
STALL_SECONDS = 0.2


class _ResettingRaw:
    """Raw transport that answers, or stalls then times out like a muted dongle."""

    def __init__(self, config: TransportConfig) -> None:
        self.serial = config.serial
        self.transport_type = config.transport_type.value
        self.inverter_family = config.inverter_family
        self.split_phase = False
        self.pv_string_count = 3
        self.is_midbox_device = False
        self.is_connected = True
        self.capabilities = TransportCapabilities()
        self.register_observation_error_count = 0
        self.muted = False
        self.wire_calls: list[str] = []

    async def _answer(self, name: str) -> None:
        self.wire_calls.append(name)
        if self.muted:
            await asyncio.sleep(STALL_SECONDS)
            raise TransportTimeoutError("synthetic: dongle mute after peer reset")

    async def connect(self) -> None:
        self.is_connected = True

    async def disconnect(self) -> None:
        self.is_connected = False

    async def read_runtime(self) -> InverterRuntimeData:
        await self._answer("read_runtime")
        return InverterRuntimeData()

    async def read_energy(self) -> InverterEnergyData:
        await self._answer("read_energy")
        return InverterEnergyData()

    async def read_battery(self) -> None:
        await self._answer("read_battery")

    async def read_midbox_runtime(self) -> Any:
        raise NotImplementedError

    async def read_parameters(self, start: int, count: int) -> dict[int, int]:
        return {}

    async def write_parameters(self, parameters: dict[int, int]) -> bool:
        return True

    async def read_named_parameters(self, start: int, count: int) -> dict[str, Any]:
        return {}

    async def write_named_parameters(self, parameters: dict[str, Any]) -> bool:
        return True

    async def read_device_type(self) -> int:
        return 2092

    async def read_firmware_version(self) -> str:
        return "SYNTHETIC"

    async def read_parallel_config(self) -> int:
        return 0

    async def read_serial_number(self) -> str:
        return self.serial

    def set_register_observer(self, observer: Any) -> None:
        return None


class _CombinedRaw(_ResettingRaw):
    """The shape of every pinned factory raw transport: has the combined read."""

    async def read_all_input_data(
        self,
    ) -> tuple[InverterRuntimeData, InverterEnergyData, None]:
        await self._answer("read_all_input_data")
        return InverterRuntimeData(), InverterEnergyData(), None


def _config() -> TransportConfig:
    return TransportConfig(
        host="dongle.example.invalid",
        port=8000,
        serial=SERIAL,
        transport_type=TransportType.WIFI_DONGLE,
        dongle_serial="SYNTHDNGL1",
    )


def _capability(raw_class: type[_ResettingRaw]) -> tuple[EndpointBusCapability, Any]:
    raws: list[_ResettingRaw] = []

    def factory(config: TransportConfig) -> _ResettingRaw:
        raw = raw_class(config)
        raws.append(raw)
        return raw

    capability = EndpointBusRegistry(raw_transport_factory=factory).create_capability(
        _config()
    )
    return capability, raws[0]


def _inverter(capability: EndpointBusCapability) -> HybridInverter:
    # Local only: no cloud client, so no HTTP fallback leg runs.
    inverter = HybridInverter(None, SERIAL, "18kPV")  # type: ignore[arg-type]
    inverter._transport = capability
    return inverter


@pytest.fixture
def short_admission(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(endpoint_bus, "ENDPOINT_ACQUIRE_TIMEOUT_SECONDS", 0.05)


@pytest.mark.parametrize(
    "raw_class", [ModbusTransport, ModbusSerialTransport, DongleTransport]
)
def test_every_factory_raw_transport_offers_combined_read(raw_class: type) -> None:
    """The forwarded method exists on every raw transport the factory builds."""
    assert callable(getattr(raw_class, "read_all_input_data", None))


def _expire_all(inverter: HybridInverter) -> None:
    """Make runtime, energy and battery all due, as a cold or long-idle poll is."""
    inverter._runtime_cache_time = inverter._energy_cache_time = None
    inverter._battery_cache_time = inverter._battery_read_attempt_time = None


@pytest.mark.asyncio
async def test_capability_forwards_combined_read_through_the_gate() -> None:
    capability, raw = _capability(_CombinedRaw)

    combined = getattr(capability, "read_all_input_data", None)
    assert combined is not None
    runtime, energy, battery = await combined()

    assert isinstance(runtime, InverterRuntimeData)
    assert isinstance(energy, InverterEnergyData)
    assert battery is None
    assert raw.wire_calls == ["read_all_input_data"]


class _GatedRaw(_CombinedRaw):
    """Records wire order; each operation parks until ``release`` is set."""

    def __init__(self, config: TransportConfig) -> None:
        super().__init__(config)
        self.release = asyncio.Event()
        self.started = asyncio.Event()

    async def _answer(self, name: str) -> None:
        self.wire_calls.append(name)
        self.started.set()
        await self.release.wait()

    async def write_parameters(self, parameters: dict[int, int]) -> bool:
        await self._answer("write_parameters")
        return True


@pytest.mark.asyncio
async def test_queued_combined_read_is_poll_class_behind_a_write() -> None:
    """The combined read queues as a poll, so a queued write alternates past it.

    An ordinary (non-poll) operation is an ordering barrier in
    ``_TaskReentrantGate._grant_next``; a poll yields to a waiting write.
    """
    capability, raw = _capability(_GatedRaw)
    combined = capability.read_all_input_data
    assert combined is not None

    active = asyncio.create_task(capability.read_runtime())
    await raw.started.wait()
    queued_poll = asyncio.create_task(combined())
    await asyncio.sleep(0)
    queued_write = asyncio.create_task(capability.write_parameters({21: 1}))
    await asyncio.sleep(0)
    raw.release.set()
    await asyncio.gather(active, queued_poll, queued_write)

    assert raw.wire_calls == ["read_runtime", "write_parameters", "read_all_input_data"]


@pytest.mark.asyncio
async def test_capability_hides_combined_read_the_raw_lacks() -> None:
    """``getattr(..., None)`` must stay None so refresh() keeps its fallback."""
    capability, _ = _capability(_ResettingRaw)

    assert getattr(capability, "read_all_input_data", None) is None


@pytest.mark.asyncio
async def test_closed_capability_fails_combined_read_as_one_failure() -> None:
    """A closed capability keeps the forwarder: one failed read, not three."""
    capability, raw = _capability(_CombinedRaw)
    inverter = _inverter(capability)
    await capability.async_shutdown()

    assert getattr(capability, "read_all_input_data", None) is not None
    _expire_all(inverter)
    await inverter.refresh()

    assert inverter.transport_consecutive_failures == 1
    assert raw.wire_calls == []


@pytest.mark.asyncio
async def test_close_between_lookups_still_counts_the_failed_read() -> None:
    """refresh() and _fetch_combined_input_data look the method up separately.

    A close between the two lookups must not turn the cycle into a silent
    no-op (zero failures with a stamped refresh).
    """
    capability, _ = _capability(_CombinedRaw)
    inverter = _inverter(capability)
    original = inverter._fetch_combined_input_data

    async def close_then_fetch() -> None:
        await capability.async_shutdown()
        await original()

    inverter._fetch_combined_input_data = close_then_fetch  # type: ignore[method-assign]
    _expire_all(inverter)
    await inverter.refresh()

    assert inverter.transport_consecutive_failures == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("short_admission")
async def test_individual_fanout_trips_link_down_in_one_cycle() -> None:
    """Control: the pre-fix shape, one stalled cycle reaches the threshold."""
    capability, raw = _capability(_ResettingRaw)
    inverter = _inverter(capability)
    await inverter.refresh()
    assert not inverter.transport_link_down

    raw.muted = True
    _expire_all(inverter)
    await inverter.refresh()

    assert inverter.transport_consecutive_failures >= TRANSPORT_LINK_DOWN_THRESHOLD
    assert inverter.transport_link_down
    # Only the first read reached the wire; the siblings failed in the queue.
    assert raw.wire_calls.count("read_runtime") == 2
    assert raw.wire_calls.count("read_energy") == 1
    assert raw.wire_calls.count("read_battery") == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("short_admission")
async def test_one_stalled_cycle_costs_one_failure_with_combined_read() -> None:
    capability, raw = _capability(_CombinedRaw)
    inverter = _inverter(capability)
    await inverter.refresh()
    assert inverter.transport_runtime is not None

    raw.muted = True
    _expire_all(inverter)
    await inverter.refresh()

    assert inverter.transport_consecutive_failures == 1
    assert not inverter.transport_link_down
    # The last good read is still served through the reset window.
    assert inverter.transport_runtime is not None

    raw.muted = False
    _expire_all(inverter)
    await inverter.refresh()

    assert inverter.transport_consecutive_failures == 0
    assert raw.wire_calls == ["read_all_input_data"] * 3


@pytest.mark.asyncio
@pytest.mark.usefixtures("short_admission")
async def test_dead_link_still_goes_down_after_threshold_cycles() -> None:
    """The fix must not hide a real outage: N failed cycles still trip it."""
    capability, raw = _capability(_CombinedRaw)
    inverter = _inverter(capability)
    await inverter.refresh()

    raw.muted = True
    for cycle in range(1, TRANSPORT_LINK_DOWN_THRESHOLD + 1):
        _expire_all(inverter)
        await inverter.refresh()
        assert inverter.transport_consecutive_failures == cycle

    assert inverter.transport_link_down
    assert inverter.transport_runtime is None


class _SlowRaw(_ResettingRaw):
    """Every read succeeds, but runtime holds the gate past the admission deadline."""

    async def read_runtime(self) -> InverterRuntimeData:
        self.wire_calls.append("read_runtime")
        await asyncio.sleep(STALL_SECONDS)
        return InverterRuntimeData()

    async def read_battery(self) -> BatteryBankData:
        await self._answer("read_battery")
        return BatteryBankData(battery_count=1)


class _SlowCombinedRaw(_SlowRaw):
    async def read_all_input_data(
        self,
    ) -> tuple[InverterRuntimeData, InverterEnergyData, BatteryBankData]:
        self.wire_calls.append("read_all_input_data")
        await asyncio.sleep(STALL_SECONDS)
        return (
            InverterRuntimeData(),
            InverterEnergyData(),
            BatteryBankData(battery_count=1),
        )


async def _refresh_after_link_down(inverter: HybridInverter) -> None:
    """Clear caches as link-down does, then run one healthy, all-expired cycle."""
    inverter._on_transport_link_down()
    _expire_all(inverter)
    await inverter.refresh()


@pytest.mark.asyncio
@pytest.mark.usefixtures("short_admission")
async def test_fanout_starves_battery_after_link_down() -> None:
    """Control: the pre-fix shape never repopulates the bank once it is cleared.

    A runtime read longer than the admission deadline makes the queued battery
    read fail every cycle without touching the wire. Before link-down the
    stale bank hides that; after link-down clears it, it never comes back.
    """
    capability, raw = _capability(_SlowRaw)
    inverter = _inverter(capability)

    for _ in range(3):
        await _refresh_after_link_down(inverter)
        assert inverter.transport_runtime is not None
        assert inverter.transport_battery is None
    assert "read_battery" not in raw.wire_calls


@pytest.mark.asyncio
@pytest.mark.usefixtures("short_admission")
async def test_combined_read_repopulates_battery_after_link_down() -> None:
    capability, raw = _capability(_SlowCombinedRaw)
    inverter = _inverter(capability)

    await _refresh_after_link_down(inverter)

    assert inverter.transport_runtime is not None
    assert inverter.transport_battery is not None
    assert inverter.transport_consecutive_failures == 0
    assert raw.wire_calls == ["read_all_input_data"]
