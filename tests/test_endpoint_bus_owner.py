"""Endpoint-scoped local bus ownership contracts for Phase A2 (#581)."""

from __future__ import annotations

import ast
import asyncio
from builtins import BaseExceptionGroup, ExceptionGroup
from pathlib import Path
from types import SimpleNamespace
from typing import Any, get_protocol_members
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError
from pylxpweb.devices.inverters.base import BaseInverter
from pylxpweb.transports import (
    DongleTransport,
    DurationStats,
    ModbusSerialTransport,
    ModbusTransport,
    TerminalInverterTransport,
    TransportTiming,
)
from pylxpweb.transports.capabilities import TransportCapabilities
from pylxpweb.transports.config import TransportConfig, TransportType

from custom_components.eg4_web_monitor.bus_eligibility import (
    BusEligibilityReason,
    LocalBusProvenance,
    evaluate_bus_owner_eligibility,
)
import custom_components.eg4_web_monitor as integration
from custom_components.eg4_web_monitor import endpoint_bus
from custom_components.eg4_web_monitor._config_flow.discovery import (
    discover_dongle_device,
    discover_modbus_device,
    discover_serial_device,
)
from custom_components.eg4_web_monitor.const import (
    CONF_CONNECTION_TYPE,
    CONF_DONGLE_HOST,
    CONF_DONGLE_PORT,
    CONF_DONGLE_SERIAL,
    CONF_HTTP_POLLING_INTERVAL,
    CONF_INVERTER_SERIAL,
    CONF_LOCAL_TRANSPORTS,
    CONF_MODBUS_HOST,
    CONF_MODBUS_PORT,
    CONF_MODBUS_UNIT_ID,
    CONNECTION_TYPE_DONGLE,
    CONNECTION_TYPE_MODBUS,
)
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.endpoint_bus import (
    EndpointBusCapability,
    EndpointBusRegistry,
    EndpointOwnerClosingError,
)


#: Upper bound on waiting for a condition a test expects to happen. A passing
#: test never comes near it; it only turns a regression's hang into a failure,
#: so a loaded host cannot make a correct run fail (#785).
_HANG_GUARD_SECONDS = 30.0


class _WireProbe:
    """Deterministic endpoint-wide concurrency and operation recorder."""

    def __init__(self) -> None:
        self.in_flight = 0
        self.max_in_flight = 0
        self.operations: list[tuple[str, tuple[Any, ...]]] = []
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()
        self.cancelled = 0

    async def run(self, name: str, *args: Any) -> Any:
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        self.operations.append((name, args))
        self.started.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        finally:
            self.in_flight -= 1
        if name.startswith("write"):
            return True
        if name == "read_parameters":
            start, count = args
            return {address: 0 for address in range(start, start + count)}
        if name == "read_named_parameters":
            return {}
        if name in {"read_device_type", "read_parallel_config"}:
            return 0
        if name in {"read_firmware_version", "read_serial_number"}:
            return "SYNTHETIC"
        return object()


class _FakeRawTransport:
    """Shape-faithful raw transport visible only to the injected owner factory."""

    def __init__(self, config: TransportConfig, probe: _WireProbe) -> None:
        self.serial = config.serial
        self.host = config.host
        self.port = config.port
        self.transport_type = config.transport_type.value
        self.inverter_family = config.inverter_family
        self.split_phase = False
        self.pv_string_count = 3
        self.is_midbox_device = False
        self.is_connected = False
        self.capabilities = TransportCapabilities()
        self._probe = probe

    async def connect(self) -> None:
        await self._probe.run("connect")
        self.is_connected = True

    async def async_ensure_connected(self) -> None:
        if not self.is_connected:
            await self.connect()

    async def disconnect(self) -> None:
        await self._probe.run("disconnect")
        self.is_connected = False

    async def read_runtime(self) -> Any:
        return await self._probe.run("read_runtime")

    async def read_energy(self) -> Any:
        return await self._probe.run("read_energy")

    async def read_battery(self) -> Any:
        return await self._probe.run("read_battery")

    async def read_parameters(self, start: int, count: int) -> dict[int, int]:
        return await self._probe.run("read_parameters", start, count)

    async def write_parameters(self, parameters: dict[int, int]) -> bool:
        return await self._probe.run("write_parameters", tuple(parameters.items()))

    async def read_named_parameters(self, start: int, count: int) -> dict[str, Any]:
        return await self._probe.run("read_named_parameters", start, count)

    async def write_named_parameters(self, parameters: dict[str, Any]) -> bool:
        return await self._probe.run(
            "write_named_parameters", tuple(parameters.items())
        )

    async def read_device_type(self) -> int:
        return await self._probe.run("read_device_type")

    async def read_firmware_version(self) -> str:
        return await self._probe.run("read_firmware_version")

    async def read_parallel_config(self) -> int:
        return await self._probe.run("read_parallel_config")

    async def read_serial_number(self) -> str:
        return await self._probe.run("read_serial_number")

    async def read_midbox_runtime(self) -> Any:
        return await self._probe.run("read_midbox_runtime")


class _LinkProbeFakeRawTransport(_FakeRawTransport):
    """Raw transport with the pinned wheel's bool-returning ``check_link``."""

    link_up = True

    async def check_link(self) -> bool:
        await self._probe.run("check_link")
        return self.link_up


class _TerminalFakeRawTransport(_FakeRawTransport):
    def __init__(self, config: TransportConfig, probe: _WireProbe) -> None:
        super().__init__(config, probe)
        self.shutdown_calls = 0
        self.shutdown_release = asyncio.Event()
        self.shutdown_release.set()

    async def async_shutdown(self) -> None:
        self.shutdown_calls += 1
        await self.shutdown_release.wait()
        self.is_connected = False


class _InstrumentedTerminalFakeRawTransport(_FakeRawTransport):
    async def async_shutdown(self) -> None:
        await self._probe.run("async_shutdown")


def _config(
    serial: str,
    *,
    host: str = "gateway.example.invalid",
    port: int = 1502,
    transport_type: TransportType = TransportType.MODBUS_TCP,
    serial_port: str = "loop://synthetic",
) -> TransportConfig:
    return TransportConfig(
        host=host,
        port=port,
        serial=serial,
        transport_type=transport_type,
        serial_port=serial_port
        if transport_type is TransportType.MODBUS_SERIAL
        else None,
    )


def _registry(probes: dict[str, _WireProbe]) -> EndpointBusRegistry:
    def factory(config: TransportConfig) -> _FakeRawTransport:
        key = (
            config.host
            if config.transport_type is not TransportType.MODBUS_SERIAL
            else config.serial_port
        )
        return _FakeRawTransport(config, probes[str(key)])

    return EndpointBusRegistry(raw_transport_factory=factory)


def _poll_coordinator(transport: Any) -> tuple[Any, Any]:
    inverter = SimpleNamespace(
        transport_runtime=SimpleNamespace(
            pv_total_power=0,
            battery_soc=0,
            rectifier_power=0,
        )
    )

    async def refresh(*, include_parameters: bool) -> None:
        await transport.read_parameters(0, 2)
        await transport.read_parameters(20, 1)
        await transport.read_parameters(40, 3)

    inverter.refresh = refresh
    coordinator = SimpleNamespace(
        _inverter_cache={},
        _align_inverter_cache_ttls=lambda *args: None,
        _local_parameters_loaded=True,
        _firmware_cache={},
        _build_local_device_data=lambda **kwargs: {},
        _read_modbus_parameters=AsyncMock(return_value=({}, True)),
        _parameter_write_generation=0,
        _reconcile_parameter_read=lambda serial, data, **kwargs: data,
        data={},
        _last_available_state=True,
    )
    return coordinator, inverter


@pytest.mark.asyncio
async def test_serializes_shared_endpoint_and_allows_independent_endpoints() -> None:
    shared = _WireProbe()
    independent = _WireProbe()
    registry = _registry(
        {"gateway.example.invalid": shared, "other.example.invalid": independent}
    )
    first = registry.create_capability(_config("SYNTH00001"))
    second = registry.create_capability(_config("SYNTH00002"))
    other = registry.create_capability(
        _config("SYNTH00003", host="other.example.invalid")
    )

    shared.release.clear()
    independent.release.clear()
    poll = asyncio.create_task(first.read_runtime())
    await shared.started.wait()
    control = asyncio.create_task(second.write_parameters({1: 2}))
    reconnect = asyncio.create_task(second.connect())
    overlap = asyncio.create_task(other.read_energy())
    await independent.started.wait()
    await asyncio.sleep(0)

    assert shared.in_flight == 1
    assert independent.in_flight == 1
    shared.release.set()
    independent.release.set()
    await asyncio.gather(poll, control, reconnect, overlap)
    assert shared.max_in_flight == 1
    assert independent.max_in_flight == 1
    assert registry.owner_count == 2


@pytest.mark.asyncio
async def test_coordinator_poll_control_reconnect_across_entries_and_endpoints() -> (
    None
):
    shared = _WireProbe()
    independent = _WireProbe()
    registry = _registry(
        {"gateway.example.invalid": shared, "other.example.invalid": independent}
    )
    poll_capability = registry.create_capability(_config("SYNTH00001"))
    control_capability = registry.create_capability(_config("SYNTH00002"))
    independent_capability = registry.create_capability(
        _config("SYNTH00003", host="other.example.invalid")
    )
    poll_coordinator, poll_inverter = _poll_coordinator(poll_capability)
    other_coordinator, other_inverter = _poll_coordinator(independent_capability)
    control_coordinator = SimpleNamespace(
        data={
            "devices": {
                "SYNTH00002": {
                    "type": "inverter",
                    "features": {"inverter_family": "EG4_HYBRID"},
                }
            }
        },
        get_local_transport=lambda serial: control_capability,
        _endpoint_bus_registry=registry,
        _expected_bus_config=lambda serial: _config(str(serial)),
    )

    shared.release.clear()
    independent.release.clear()

    async def write_control() -> bool:
        return await EG4DataUpdateCoordinator._write_with_local_transport(
            control_coordinator,
            serial="SYNTH00002",
            no_transport_message="missing",
            reconnect_message="reconnect %s %s",
            reconnect_args=("SYNTH00002", "control"),
            write=lambda transport: transport.write_parameters({1: 2}),
            success_message="success %s",
            success_args=("control",),
            failure_message="failure %s: %s",
            failure_args=("control",),
            translated_error=str,
        )

    retry_submitted = asyncio.Event()

    async def cancel_then_retry_control() -> bool:
        try:
            return await write_control()
        except asyncio.CancelledError:
            retry_submitted.set()
            return await write_control()

    with patch.object(
        BaseInverter,
        "from_modbus_transport",
        side_effect=[poll_inverter, other_inverter],
    ):
        control = asyncio.create_task(cancel_then_retry_control())
        await shared.started.wait()
        control.cancel()
        await retry_submitted.wait()
        poll = asyncio.create_task(
            EG4DataUpdateCoordinator._async_update_local_transport_data(
                poll_coordinator,
                transport=poll_capability,
                serial="SYNTH00001",
                model="synthetic",
                connection_type="modbus",
            )
        )
        independent_poll = asyncio.create_task(
            EG4DataUpdateCoordinator._async_update_local_transport_data(
                other_coordinator,
                transport=independent_capability,
                serial="SYNTH00003",
                model="synthetic",
                connection_type="modbus",
            )
        )
        await independent.started.wait()
        await asyncio.sleep(0)
        shared_overlap = shared.in_flight
        independent_overlap = independent.in_flight
        shared.release.set()
        independent.release.set()
        await asyncio.gather(poll, control, independent_poll)

    assert shared_overlap == 1
    assert independent_overlap == 1
    assert shared.max_in_flight == 1
    assert independent.max_in_flight == 1


@pytest.mark.asyncio
async def test_task_reentrant_transaction_keeps_schedule_atomic() -> None:
    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    schedule = registry.create_capability(_config("SYNTH00001"))
    poller = registry.create_capability(_config("SYNTH00002"))

    async def write_schedule() -> None:
        async with schedule.transaction():
            await schedule.write_parameters({10: 20})
            await asyncio.sleep(0)
            await schedule.write_parameters({11: 21})

    await asyncio.gather(write_schedule(), poller.read_runtime())
    assert probe.operations[:2] == [
        ("write_parameters", (((10, 20),),)),
        ("write_parameters", (((11, 21),),)),
    ]
    assert probe.max_in_flight == 1


@pytest.mark.asyncio
async def test_pre_wire_cancellation_removes_waiting_operation() -> None:
    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    holder = registry.create_capability(_config("SYNTH00001"))
    waiter = registry.create_capability(_config("SYNTH00002"))
    probe.release.clear()
    active = asyncio.create_task(holder.read_runtime())
    await probe.started.wait()
    queued = asyncio.create_task(waiter.write_parameters({1: 2}))
    await asyncio.sleep(0)
    queued.cancel()
    with pytest.raises(asyncio.CancelledError):
        await queued
    probe.release.set()
    await active

    assert [name for name, _ in probe.operations] == ["read_runtime"]


def _link_probe_registry(
    probe: _WireProbe, *, link_up: bool = True
) -> EndpointBusRegistry:
    def factory(config: TransportConfig) -> _LinkProbeFakeRawTransport:
        raw = _LinkProbeFakeRawTransport(config, probe)
        raw.link_up = link_up
        return raw

    return EndpointBusRegistry(raw_transport_factory=factory)


@pytest.mark.asyncio
async def test_check_link_forwards_through_gate_serialized() -> None:
    """The cheap #587 link probe reaches the raw transport behind the gate."""
    probe = _WireProbe()
    registry = _link_probe_registry(probe)
    holder = registry.create_capability(_config("SYNTH00001"))
    prober = registry.create_capability(_config("SYNTH00002"))
    probe.release.clear()
    active = asyncio.create_task(holder.read_runtime())
    await probe.started.wait()
    queued = asyncio.create_task(prober.check_link())
    await asyncio.sleep(0)

    assert [name for name, _ in probe.operations] == ["read_runtime"]
    probe.release.set()
    await active
    assert await queued is True
    assert [name for name, _ in probe.operations] == ["read_runtime", "check_link"]
    assert probe.max_in_flight == 1


@pytest.mark.asyncio
async def test_check_link_preserves_raw_down_result() -> None:
    probe = _WireProbe()
    capability = _link_probe_registry(probe, link_up=False).create_capability(
        _config("SYNTH00001")
    )

    assert await capability.check_link() is False
    assert [name for name, _ in probe.operations] == ["check_link"]


@pytest.mark.asyncio
async def test_check_link_reports_down_when_gate_refuses_admission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Device probes await check_link unguarded, so gate refusal is False."""
    monkeypatch.setattr(endpoint_bus, "ENDPOINT_ACQUIRE_TIMEOUT_SECONDS", 0.01)
    probe = _WireProbe()
    registry = _link_probe_registry(probe)
    holder = registry.create_capability(_config("SYNTH00001"))
    prober = registry.create_capability(_config("SYNTH00002"))
    probe.release.clear()
    active = asyncio.create_task(holder.read_runtime())
    await probe.started.wait()

    assert await prober.check_link() is False

    probe.release.set()
    await active
    registry.begin_shutdown_capabilities([prober])
    assert await prober.check_link() is False
    assert [name for name, _ in probe.operations] == ["read_runtime"]


@pytest.mark.asyncio
async def test_check_link_without_raw_probe_keeps_full_read_fallback() -> None:
    """A raw transport lacking check_link must not turn into AttributeError."""
    probe = _WireProbe()
    capability = _registry({"gateway.example.invalid": probe}).create_capability(
        _config("SYNTH00001")
    )

    assert await capability.check_link() is True
    assert probe.operations == []


@pytest.mark.parametrize(
    "raw_class", [ModbusTransport, ModbusSerialTransport, DongleTransport]
)
def test_every_factory_raw_transport_offers_check_link(raw_class: type) -> None:
    """The pinned factory's raw transports all implement the probe."""
    assert callable(getattr(raw_class, "check_link", None))


@pytest.mark.asyncio
async def test_post_wire_cancellation_detaches_without_cancel_or_replay() -> None:
    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    capability = registry.create_capability(_config("SYNTH00001"))
    probe.release.clear()
    write = asyncio.create_task(capability.write_parameters({1: 2}))
    await probe.started.wait()
    write.cancel()
    with pytest.raises(asyncio.CancelledError):
        await write

    assert probe.in_flight == 1
    assert probe.cancelled == 0
    probe.release.set()
    await registry.async_wait_idle()
    assert probe.operations == [("write_parameters", (((1, 2),),))]
    assert probe.cancelled == 0


@pytest.mark.asyncio
async def test_cancelled_caller_immediate_retry_waits_for_detached_wire() -> None:
    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    capability = registry.create_capability(_config("SYNTH00001"))
    retry_submitted = asyncio.Event()

    async def cancel_then_retry() -> Any:
        try:
            await capability.write_parameters({1: 2})
        except asyncio.CancelledError:
            retry_submitted.set()
            return await capability.read_energy()

    probe.release.clear()
    caller = asyncio.create_task(cancel_then_retry())
    await probe.started.wait()
    caller.cancel()
    await retry_submitted.wait()
    await asyncio.sleep(0)

    in_flight_before_release = probe.in_flight
    operations_before_release = [name for name, _ in probe.operations]
    probe.release.set()
    await caller
    assert in_flight_before_release == 1
    assert operations_before_release == ["write_parameters"]
    assert probe.max_in_flight == 1


@pytest.mark.asyncio
async def test_capability_set_enters_closing_before_terminal_shutdown_waits() -> None:
    probe = _WireProbe()
    raw_transports: list[_TerminalFakeRawTransport] = []

    def factory(config: TransportConfig) -> _TerminalFakeRawTransport:
        raw = _TerminalFakeRawTransport(config, probe)
        raw.shutdown_release.clear()
        raw_transports.append(raw)
        return raw

    registry = EndpointBusRegistry(raw_transport_factory=factory)
    first = registry.create_capability(_config("SYNTH00001"))
    second = registry.create_capability(_config("SYNTH00002"))

    shutdown_capabilities = getattr(registry, "async_shutdown_capabilities", None)
    assert callable(shutdown_capabilities)
    closing = asyncio.create_task(shutdown_capabilities((first, second)))
    await asyncio.sleep(0)

    with pytest.raises(EndpointOwnerClosingError):
        registry.create_capability(_config("SYNTH00003"))
    assert registry.tombstone_count == 1

    for raw in raw_transports:
        raw.shutdown_release.set()
    await closing
    assert registry.owner_count == 0


@pytest.mark.asyncio
async def test_terminal_shutdown_interrupts_nonreturning_wire_operation() -> None:
    probe = _WireProbe()
    raw_transports: list[_TerminalFakeRawTransport] = []

    def factory(config: TransportConfig) -> _TerminalFakeRawTransport:
        raw = _TerminalFakeRawTransport(config, probe)
        raw_transports.append(raw)
        return raw

    registry = EndpointBusRegistry(raw_transport_factory=factory)
    capability = registry.create_capability(_config("SYNTH00001"))
    probe.release.clear()
    read = asyncio.create_task(capability.read_runtime())
    await probe.started.wait()

    closing = asyncio.create_task(capability.async_shutdown())
    # The probe is not released while shutdown runs, so the wire operation can
    # only end by being interrupted: shutdown completing at all is the condition
    # under test, with no wall-clock budget (#785). The guard only bounds a
    # regression's hang; asyncio.wait does not cancel ``closing`` when it expires.
    done, _ = await asyncio.wait({closing}, timeout=_HANG_GUARD_SECONDS)
    probe.release.set()
    if not done:
        await closing

    assert done == {closing}, "terminal shutdown did not interrupt the wire read"
    assert probe.cancelled == 1  # the wire operation was interrupted
    assert probe.in_flight == 0
    assert raw_transports[0].shutdown_calls == 1
    with pytest.raises(asyncio.CancelledError):
        await read
    assert registry.owner_count == 0


@pytest.mark.asyncio
async def test_unrelated_terminal_close_waits_for_active_endpoint_wire() -> None:
    probe = _WireProbe()
    registry = EndpointBusRegistry(
        raw_transport_factory=lambda config: _InstrumentedTerminalFakeRawTransport(
            config, probe
        )
    )
    active_capability = registry.create_capability(_config("SYNTH00001"))
    closing_capability = registry.create_capability(_config("SYNTH00002"))
    probe.release.clear()
    active = asyncio.create_task(active_capability.read_runtime())
    await probe.started.wait()

    closing = asyncio.create_task(closing_capability.async_shutdown())
    await asyncio.sleep(0)
    operations_before_release = [name for name, _ in probe.operations]
    max_before_release = probe.max_in_flight
    probe.release.set()
    await asyncio.gather(active, closing)
    await active_capability.async_shutdown()

    assert operations_before_release == ["read_runtime"]
    assert max_before_release == 1
    assert probe.max_in_flight == 1


@pytest.mark.asyncio
async def test_batch_terminal_closes_are_endpoint_serialized() -> None:
    probe = _WireProbe()
    registry = EndpointBusRegistry(
        raw_transport_factory=lambda config: _InstrumentedTerminalFakeRawTransport(
            config, probe
        )
    )
    first = registry.create_capability(_config("SYNTH00001"))
    second = registry.create_capability(_config("SYNTH00002"))
    probe.release.clear()

    closing = asyncio.create_task(registry.async_shutdown_capabilities((first, second)))
    await probe.started.wait()
    await asyncio.sleep(0)
    operations_before_release = [name for name, _ in probe.operations]
    max_before_release = probe.max_in_flight
    probe.release.set()
    await closing

    assert operations_before_release == ["async_shutdown"]
    assert max_before_release == 1
    assert probe.max_in_flight == 1


@pytest.mark.asyncio
async def test_batch_shutdown_settles_siblings_before_aggregating_failure() -> None:
    probe = _WireProbe()
    delayed_release = asyncio.Event()
    delayed_started = asyncio.Event()
    delayed_finished = False
    failed_attempts = 0

    class OutcomeTransport(_FakeRawTransport):
        async def async_shutdown(self) -> None:
            nonlocal delayed_finished, failed_attempts
            if self.serial == "SYNTH00001" and failed_attempts == 0:
                failed_attempts += 1
                raise RuntimeError("synthetic terminal failure")
            delayed_started.set()
            await delayed_release.wait()
            delayed_finished = True

    registry = EndpointBusRegistry(
        raw_transport_factory=lambda config: OutcomeTransport(config, probe)
    )
    failing = registry.create_capability(_config("SYNTH00001"))
    delayed = registry.create_capability(_config("SYNTH00002"))
    closing = asyncio.create_task(
        registry.async_shutdown_capabilities((failing, delayed))
    )
    await delayed_started.wait()
    await asyncio.sleep(0)
    completed_before_release = closing.done()
    delayed_release.set()

    with pytest.raises(ExceptionGroup, match="Endpoint shutdown failures"):
        await closing

    assert completed_before_release is False
    assert delayed_finished is True
    assert registry.owner_count == 1
    assert registry.tombstone_count == 1

    await registry.async_shutdown_capabilities((failing, delayed))

    assert failed_attempts == 1
    assert registry.owner_count == 0
    assert registry.tombstone_count == 0


@pytest.mark.asyncio
async def test_failed_terminal_close_keeps_tombstone_until_retry() -> None:
    probe = _WireProbe()
    attempts = 0

    class FailOnceTransport(_FakeRawTransport):
        async def async_shutdown(self) -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("synthetic terminal failure")

    registry = EndpointBusRegistry(
        raw_transport_factory=lambda config: FailOnceTransport(config, probe)
    )
    capability = registry.create_capability(_config("SYNTH00001"))

    with pytest.raises(RuntimeError, match="synthetic terminal failure"):
        await capability.async_shutdown()

    assert registry.owner_count == 1
    assert registry.tombstone_count == 1
    with pytest.raises(EndpointOwnerClosingError):
        registry.create_capability(_config("SYNTH00002"))

    await capability.async_shutdown()

    assert attempts == 2
    assert registry.owner_count == 0
    assert registry.tombstone_count == 0


@pytest.mark.asyncio
async def test_batch_shutdown_preserves_cancellation_and_terminal_failure() -> None:
    probe = _WireProbe()
    terminal_started = asyncio.Event()
    terminal_release = asyncio.Event()

    class DelayedFailureTransport(_FakeRawTransport):
        async def async_shutdown(self) -> None:
            terminal_started.set()
            await terminal_release.wait()
            raise RuntimeError("synthetic terminal failure")

    registry = EndpointBusRegistry(
        raw_transport_factory=lambda config: DelayedFailureTransport(config, probe)
    )
    capability = registry.create_capability(_config("SYNTH00001"))
    closing = asyncio.create_task(registry.async_shutdown_capabilities((capability,)))
    await terminal_started.wait()
    closing.cancel()
    terminal_release.set()

    with pytest.raises(BaseExceptionGroup) as raised:
        await closing

    assert [type(error) for error in raised.value.exceptions] == [
        asyncio.CancelledError,
        RuntimeError,
    ]
    assert registry.owner_count == 1
    assert registry.tombstone_count == 1


@pytest.mark.asyncio
async def test_registry_validates_owner_provenance_and_endpoint_identity() -> None:
    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    expected_config = _config("SYNTH00001")
    owned = registry.create_capability(expected_config)
    wrong_endpoint = registry.create_capability(_config("SYNTH00002"))
    foreign_registry = _registry({"gateway.example.invalid": probe})
    foreign = foreign_registry.create_capability(_config("SYNTH00001"))

    assert (
        registry.validate_capability(
            owned,
            serial="SYNTH00001",
            expected_config=expected_config,
        )
        is owned
    )
    assert (
        registry.validate_capability(
            wrong_endpoint,
            serial="SYNTH00001",
            expected_config=expected_config,
        )
        is None
    )
    assert (
        registry.validate_capability(
            foreign,
            serial="SYNTH00001",
            expected_config=expected_config,
        )
        is None
    )
    owned.provenance = object()
    assert (
        registry.validate_capability(
            owned,
            serial="SYNTH00001",
            expected_config=expected_config,
        )
        is None
    )
    del owned.provenance

    await registry.async_shutdown_capabilities((owned, wrong_endpoint))
    await foreign.async_shutdown()


@pytest.mark.asyncio
async def test_expired_endpoint_waiter_never_reaches_wire_and_slot_recovers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(endpoint_bus, "ENDPOINT_ACQUIRE_TIMEOUT_SECONDS", 0.01)
    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    active_capability = registry.create_capability(_config("SYNTH00001"))
    waiting_capability = registry.create_capability(_config("SYNTH00002"))
    probe.release.clear()
    active = asyncio.create_task(active_capability.read_runtime())
    await probe.started.wait()

    # The admission deadline (patched to 0.01 s) is what expires the waiter;
    # the outer guard is only a hang bound, not a budget it must beat (#785).
    with pytest.raises(endpoint_bus.EndpointAdmissionError):
        await asyncio.wait_for(
            waiting_capability.read_energy(), timeout=_HANG_GUARD_SECONDS
        )

    probe.release.set()
    await active
    await waiting_capability.read_battery()

    assert [name for name, _ in probe.operations] == [
        "read_runtime",
        "read_battery",
    ]


@pytest.mark.asyncio
async def test_writes_pass_poll_backlog_without_starving_reads() -> None:
    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    capability = registry.create_capability(_config("SYNTH00001"))
    control = registry.create_capability(_config("SYNTH00002"))
    probe.release.clear()
    active = asyncio.create_task(capability.read_runtime())
    await probe.started.wait()

    async def transaction() -> None:
        async with control.transaction():
            await control.read_parameters(1, 1)
            await control.write_parameters({1: 1})

    queued = [
        asyncio.create_task(capability.read_energy()),
        asyncio.create_task(capability.read_battery()),
        asyncio.create_task(capability.read_named_parameters(0, 125)),
        asyncio.create_task(control.write_named_parameters({"power": 50})),
        asyncio.create_task(transaction()),
        asyncio.create_task(control.write_parameters({1: 2})),
    ]
    await asyncio.sleep(0)
    probe.release.set()
    await asyncio.gather(active, *queued)
    assert [name for name, _ in probe.operations] == [
        "read_runtime",
        "write_named_parameters",
        "read_energy",
        "read_parameters",
        "write_parameters",
        "read_battery",
        "write_parameters",
        "read_named_parameters",
    ]
    assert probe.max_in_flight == 1


@pytest.mark.asyncio
async def test_control_readback_alternates_with_poll_backlog() -> None:
    """#738: a control's post-write readback is not queued behind polls.

    The control path writes, then reads two parameter ranges back. The
    readback used to share the poll FIFO, so it waited for every queued
    runtime/energy/battery read. With control admission it alternates with
    the polls the way the write does. Polls keep every other turn.
    """
    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    poller = registry.create_capability(_config("SYNTH00001"))
    control = registry.create_capability(_config("SYNTH00002"))
    probe.release.clear()
    active = asyncio.create_task(poller.read_runtime())
    await probe.started.wait()

    async def set_value() -> None:
        async with control.transaction():
            await control.write_named_parameters({"HOLD_LEAD_ACID_CHARGE_RATE": 50})
        with endpoint_bus.control_admission():
            await control.read_named_parameters(0, 125)
            await control.read_named_parameters(125, 125)

    polls = [
        poller.read_energy,
        poller.read_battery,
        poller.read_runtime,
        poller.read_energy,
        poller.read_battery,
    ]
    queued = [asyncio.create_task(read()) for read in polls]
    await asyncio.sleep(0)
    write = asyncio.create_task(set_value())
    await asyncio.sleep(0)
    probe.release.set()
    await asyncio.gather(active, write, *queued)

    assert [name for name, _ in probe.operations] == [
        "read_runtime",
        "write_named_parameters",
        "read_energy",
        "read_named_parameters",
        "read_battery",
        "read_named_parameters",
        "read_runtime",
        "read_energy",
        "read_battery",
    ]
    assert probe.max_in_flight == 1


@pytest.mark.asyncio
async def test_control_admission_is_scoped_and_leaves_polls_renewable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only reads inside the context are promoted; others keep poll renewal."""
    seen: list[tuple[bool, bool]] = []
    original = endpoint_bus._TaskReentrantGate.acquire

    async def spy(self: Any, **kwargs: Any) -> None:
        seen.append((kwargs.get("priority", False), kwargs.get("poll", False)))
        await original(self, **kwargs)

    monkeypatch.setattr(endpoint_bus._TaskReentrantGate, "acquire", spy)
    probe = _WireProbe()
    capability = _registry({"gateway.example.invalid": probe}).create_capability(
        _config("SYNTH00001")
    )
    assert endpoint_bus.control_admission_active() is False
    with endpoint_bus.control_admission():
        assert endpoint_bus.control_admission_active() is True
        await capability.read_named_parameters(0, 125)
        await capability.read_serial_number()
    assert endpoint_bus.control_admission_active() is False
    await capability.read_named_parameters(0, 125)

    assert seen == [(True, False), (False, False), (False, True)]


@pytest.mark.asyncio
async def test_promoted_readback_keeps_fixed_deadline_while_polls_renew(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A control readback never renews; a poll queued with it still does."""
    monkeypatch.setattr(endpoint_bus, "ENDPOINT_ACQUIRE_TIMEOUT_SECONDS", 0.5)
    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    poller = registry.create_capability(_config("SYNTH00001"))
    control = registry.create_capability(_config("SYNTH00002"))
    probe.release.clear()
    write = asyncio.create_task(control.write_parameters({1: 1}))
    await probe.started.wait()
    energy = asyncio.create_task(poller.read_energy())
    with endpoint_bus.control_admission():
        readback = asyncio.create_task(control.read_named_parameters(0, 125))
    battery = asyncio.create_task(poller.read_battery())
    await asyncio.sleep(0.3)
    # The write completes: energy (a poll, after a write turn) is admitted
    # and the queued battery poll renews. The readback is not renewed.
    probe.release.set()
    probe.release.clear()
    await write
    await asyncio.sleep(0.3)

    with pytest.raises(endpoint_bus.EndpointAdmissionError):
        await readback
    probe.release.set()
    await asyncio.gather(energy, battery)
    assert [name for name, _ in probe.operations] == [
        "write_parameters",
        "read_energy",
        "read_battery",
    ]
    assert probe.max_in_flight == 1


@pytest.mark.asyncio
async def test_control_admission_resets_after_exception_and_cancellation() -> None:
    """The scope never leaks into later reads in the same task."""
    with pytest.raises(ValueError), endpoint_bus.control_admission():
        raise ValueError("synthetic")
    assert endpoint_bus.control_admission_active() is False

    entered = asyncio.Event()
    after: list[bool] = []

    async def cancelled_readback() -> None:
        try:
            with endpoint_bus.control_admission():
                entered.set()
                await asyncio.Event().wait()
        except asyncio.CancelledError:
            after.append(endpoint_bus.control_admission_active())
            raise

    task = asyncio.create_task(cancelled_readback())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert after == [False]
    assert endpoint_bus.control_admission_active() is False


@pytest.mark.asyncio
async def test_cancelled_grant_passes_to_next_waiter() -> None:
    gate = endpoint_bus._TaskReentrantGate()
    await gate.acquire()
    first = asyncio.create_task(gate.acquire())
    second = asyncio.create_task(gate.acquire())
    await asyncio.sleep(0)
    gate.release()
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    await asyncio.wait_for(second, timeout=2)
    gate.release()
    await gate.acquire()
    gate.release()


@pytest.mark.asyncio
async def test_poll_admission_renews_on_progress_but_not_on_a_stall(
    monkeypatch,
) -> None:
    monkeypatch.setattr(endpoint_bus, "ENDPOINT_ACQUIRE_TIMEOUT_SECONDS", 0.5)
    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    capability = registry.create_capability(_config("SYNTH00001"))
    probe.release.clear()
    active = asyncio.create_task(capability.read_runtime())
    await probe.started.wait()
    energy = asyncio.create_task(capability.read_energy())
    battery = asyncio.create_task(capability.read_battery())
    await asyncio.sleep(0.3)
    probe.release.set()
    probe.release.clear()
    await active
    await asyncio.sleep(0.3)
    probe.release.set()
    await asyncio.gather(energy, battery)
    assert [name for name, _ in probe.operations] == [
        "read_runtime",
        "read_energy",
        "read_battery",
    ]


@pytest.mark.asyncio
async def test_endpoint_admission_fails_fast_after_bounded_waiters() -> None:
    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    capability = registry.create_capability(_config("SYNTH00001"))
    probe.release.clear()
    active = asyncio.create_task(capability.read_runtime())
    await probe.started.wait()
    waiters = [
        asyncio.create_task(capability.read_energy())
        for _ in range(endpoint_bus.MAX_ENDPOINT_WAITERS)
    ]
    await asyncio.sleep(0)

    with pytest.raises(endpoint_bus.EndpointAdmissionError):
        await capability.read_battery()

    for waiter in waiters:
        waiter.cancel()
    await asyncio.gather(*waiters, return_exceptions=True)
    probe.release.set()
    await active


def test_discovery_cannot_open_second_capability_on_live_endpoint() -> None:
    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    registry.create_capability(_config("SYNTH00001"))

    with pytest.raises(endpoint_bus.EndpointOwnerInUseError):
        registry.create_discovery_capability(_config("SYNTH00002"))


@pytest.mark.asyncio
async def test_coordinator_unload_marks_all_capabilities_before_immediate_reload() -> (
    None
):
    probe = _WireProbe()
    raw_transports: list[_TerminalFakeRawTransport] = []

    def factory(config: TransportConfig) -> _TerminalFakeRawTransport:
        raw = _TerminalFakeRawTransport(config, probe)
        raw.shutdown_release.clear()
        raw_transports.append(raw)
        return raw

    registry = EndpointBusRegistry(raw_transport_factory=factory)
    first = registry.create_capability(_config("SYNTH00001"))
    second = registry.create_capability(_config("SYNTH00002"))

    class DetachingDevice:
        async def detach_local_transport(self) -> None:
            await detach_release.wait()

    detach_release = asyncio.Event()
    coordinator = SimpleNamespace(
        _inverter_cache={},
        _mid_device_cache={},
        station=SimpleNamespace(all_inverters=[DetachingDevice()], all_mid_devices=[]),
        _bus_capabilities={first, second},
        _bus_capability_configs={
            first: _config("SYNTH00001"),
            second: _config("SYNTH00002"),
        },
        _endpoint_bus_registry=registry,
    )
    coordinator._prune_bus_capability_tracking = lambda: (
        EG4DataUpdateCoordinator._prune_bus_capability_tracking(coordinator)
    )

    unloading = asyncio.create_task(
        EG4DataUpdateCoordinator._disconnect_all_transports(coordinator)
    )
    await asyncio.sleep(0)
    replacement = None
    try:
        replacement = registry.create_capability(_config("SYNTH00003"))
    except EndpointOwnerClosingError:
        pass

    for raw in raw_transports:
        raw.shutdown_release.set()
    detach_release.set()
    await unloading
    if replacement is not None:
        await replacement.async_shutdown()

    assert replacement is None
    assert registry.owner_count == 0


@pytest.mark.asyncio
async def test_unload_cancellation_waits_for_detach_and_terminal_close() -> None:
    probe = _WireProbe()
    raw_transports: list[_TerminalFakeRawTransport] = []
    detach_started = asyncio.Event()
    detach_release = asyncio.Event()

    def factory(config: TransportConfig) -> _TerminalFakeRawTransport:
        raw = _TerminalFakeRawTransport(config, probe)
        raw_transports.append(raw)
        return raw

    class DetachingDevice:
        async def detach_local_transport(self) -> None:
            detach_started.set()
            await detach_release.wait()

    registry = EndpointBusRegistry(raw_transport_factory=factory)
    capability = registry.create_capability(_config("SYNTH00001"))
    capabilities = {capability}
    coordinator = SimpleNamespace(
        _inverter_cache={},
        _mid_device_cache={},
        station=SimpleNamespace(all_inverters=[DetachingDevice()], all_mid_devices=[]),
        _bus_capabilities=capabilities,
        _bus_capability_configs={capability: _config("SYNTH00001")},
        _endpoint_bus_registry=registry,
    )
    coordinator._prune_bus_capability_tracking = lambda: (
        EG4DataUpdateCoordinator._prune_bus_capability_tracking(coordinator)
    )
    unloading = asyncio.create_task(
        EG4DataUpdateCoordinator._disconnect_all_transports(coordinator)
    )
    await detach_started.wait()
    unloading.cancel()
    detach_release.set()

    with pytest.raises(asyncio.CancelledError):
        await unloading

    assert raw_transports[0].shutdown_calls == 1
    assert capabilities == set()
    assert registry.owner_count == 0


@pytest.mark.asyncio
async def test_unload_preserves_native_cancellation_with_terminal_failure() -> None:
    probe = _WireProbe()
    detach_started = asyncio.Event()
    detach_release = asyncio.Event()

    class FailingTerminalTransport(_FakeRawTransport):
        async def async_shutdown(self) -> None:
            raise RuntimeError("synthetic terminal failure")

    class DetachingDevice:
        async def detach_local_transport(self) -> None:
            detach_started.set()
            await detach_release.wait()

    registry = EndpointBusRegistry(
        raw_transport_factory=lambda config: FailingTerminalTransport(config, probe)
    )
    config = _config("SYNTH00001")
    capability = registry.create_capability(config)
    coordinator = SimpleNamespace(
        _inverter_cache={},
        _mid_device_cache={},
        station=SimpleNamespace(all_inverters=[DetachingDevice()], all_mid_devices=[]),
        _bus_capabilities={capability},
        _bus_capability_configs={capability: config},
        _endpoint_bus_registry=registry,
    )
    coordinator._prune_bus_capability_tracking = lambda: (
        EG4DataUpdateCoordinator._prune_bus_capability_tracking(coordinator)
    )
    unloading = asyncio.create_task(
        EG4DataUpdateCoordinator._disconnect_all_transports(coordinator)
    )
    await detach_started.wait()
    unloading.cancel()
    detach_release.set()

    with pytest.raises(asyncio.CancelledError) as raised:
        await unloading

    assert unloading.cancelled() is True
    terminal_failures = raised.value.__cause__
    assert isinstance(terminal_failures, BaseExceptionGroup)
    assert [type(error) for error in terminal_failures.exceptions] == [RuntimeError]
    assert registry.owner_count == 1
    assert registry.tombstone_count == 1


@pytest.mark.asyncio
async def test_ha_registry_retries_failed_unload_after_coordinator_disposal() -> None:
    probe = _WireProbe()
    attempts = 0

    class FailOnceTransport(_FakeRawTransport):
        async def async_shutdown(self) -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("synthetic terminal failure")

    hass = SimpleNamespace(data={})
    registry = EndpointBusRegistry(
        raw_transport_factory=lambda config: FailOnceTransport(config, probe)
    )
    hass.data[endpoint_bus.ENDPOINT_BUS_REGISTRY_DATA] = registry
    assert endpoint_bus.get_endpoint_bus_registry(hass) is registry
    config = _config("SYNTH00001")
    capability = registry.create_capability(config)
    coordinator = SimpleNamespace(
        _inverter_cache={},
        _mid_device_cache={},
        station=None,
        _bus_capabilities={capability},
        _bus_capability_configs={capability: config},
        _endpoint_bus_registry=registry,
    )
    coordinator._prune_bus_capability_tracking = lambda coordinator=coordinator: (
        EG4DataUpdateCoordinator._prune_bus_capability_tracking(coordinator)
    )

    # Terminal shutdown failures are contained (codex round-1 MED): the real
    # unload caller (async_unload_entry -> coordinator.async_shutdown) runs
    # bare, so a raise here would skip listener removal, background-task
    # cancellation, and the HTTP-client close.  The failed capability is
    # FORCE-RELEASED (codex round-3 MED): after unload nothing re-drives the
    # registry retry, so retention would leak the tombstoned owner and raw
    # transport in the HA-scoped registry indefinitely.
    await EG4DataUpdateCoordinator._disconnect_all_transports(coordinator)
    assert capability not in registry._failed_shutdown_capabilities
    assert registry.owner_count == 0
    assert registry.tombstone_count == 0
    del coordinator

    # No tombstone blocks a later setup on the same endpoint; the retained
    # retry is an idle no-op.
    replacement = registry.create_capability(_config("SYNTH00002"))
    await registry.async_retry_failed_shutdowns((config,))
    await replacement.async_shutdown()

    assert attempts == 2
    assert registry.owner_count == 0
    assert registry.tombstone_count == 0


@pytest.mark.asyncio
async def test_setup_retries_ha_scoped_terminal_failure_before_coordinator() -> None:
    retry = AsyncMock(side_effect=RuntimeError("synthetic retry failure"))
    registry = SimpleNamespace(async_retry_failed_shutdowns=retry)
    hass = SimpleNamespace()
    local_config = {
        "host": "gateway.example.invalid",
        "port": 1502,
        "serial": "SYNTH00001",
        "transport_type": "modbus_tcp",
    }
    entry = SimpleNamespace(
        entry_id="synthetic-entry",
        runtime_data=object(),
        data={CONF_LOCAL_TRANSPORTS: [local_config]},
    )

    with (
        patch.object(integration, "get_endpoint_bus_registry", return_value=registry),
        patch.object(
            integration,
            "EG4DataUpdateCoordinator",
            side_effect=AssertionError("coordinator constructed before retry"),
        ),
        pytest.raises(RuntimeError, match="synthetic retry failure"),
    ):
        await integration._async_setup_entry(hass, entry)

    retry.assert_awaited_once()
    (configs,) = retry.await_args.args
    assert len(configs) == 1
    assert configs[0].host == "gateway.example.invalid"
    assert configs[0].port == 1502
    assert entry.runtime_data is None


@pytest.mark.asyncio
async def test_failed_shutdown_retry_is_isolated_to_requested_endpoint() -> None:
    probe = _WireProbe()
    attempts: dict[str, int] = {}

    class EndpointOutcomeTransport(_FakeRawTransport):
        async def async_shutdown(self) -> None:
            host = str(self.host)
            attempts[host] = attempts.get(host, 0) + 1
            if host == "blocked.example.invalid" or attempts[host] == 1:
                raise RuntimeError("synthetic terminal failure")

    registry = EndpointBusRegistry(
        raw_transport_factory=lambda config: EndpointOutcomeTransport(config, probe)
    )
    blocked_config = _config("SYNTH00001", host="blocked.example.invalid")
    recoverable_config = _config("SYNTH00002", host="ready.example.invalid")
    blocked = registry.create_capability(blocked_config)
    recoverable = registry.create_capability(recoverable_config)

    with pytest.raises(ExceptionGroup, match="Endpoint shutdown failures"):
        await registry.async_shutdown_capabilities((blocked, recoverable))

    await registry.async_retry_failed_shutdowns((recoverable_config,))

    assert attempts == {
        "blocked.example.invalid": 1,
        "ready.example.invalid": 2,
    }
    assert registry.owner_count == 1
    assert registry.tombstone_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("discovery", "kwargs"),
    [
        (
            discover_modbus_device,
            {"host": "gateway.example.invalid", "port": 1502},
        ),
        (
            discover_dongle_device,
            {
                "host": "gateway.example.invalid",
                "port": 1502,
                "dongle_serial": "SYNTH-DONGLE",
                "inverter_serial": "SYNTH00001",
            },
        ),
        (
            discover_serial_device,
            {"port": "loop://synthetic"},
        ),
    ],
)
async def test_discovery_terminal_failure_remains_ha_retryable(
    discovery: Any,
    kwargs: dict[str, Any],
) -> None:
    probe = _WireProbe()
    attempts = 0

    class FailOnceTerminalTransport(_FakeRawTransport):
        async def async_shutdown(self) -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("synthetic terminal failure")

    registry = EndpointBusRegistry(
        raw_transport_factory=lambda config: FailOnceTerminalTransport(config, probe)
    )

    with pytest.raises(ExceptionGroup, match="Endpoint shutdown failures"):
        await discovery(endpoint_bus_registry=registry, **kwargs)

    assert registry.owner_count == 1
    assert registry.tombstone_count == 1
    discovered = await discovery(endpoint_bus_registry=registry, **kwargs)
    assert discovered.serial == "SYNTHETIC" or discovered.serial == "SYNTH00001"
    assert attempts == 3
    assert registry.owner_count == 0
    assert registry.tombstone_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("entry_data", "transport_config"),
    [
        (
            {
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_MODBUS,
                CONF_MODBUS_HOST: "gateway.example.invalid",
                CONF_MODBUS_PORT: 1502,
                CONF_MODBUS_UNIT_ID: 1,
                CONF_INVERTER_SERIAL: "SYNTH00001",
            },
            _config("SYNTH00001"),
        ),
        (
            {
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_DONGLE,
                CONF_DONGLE_HOST: "gateway.example.invalid",
                CONF_DONGLE_PORT: 1502,
                CONF_DONGLE_SERIAL: "SYNTH-DONGLE",
                CONF_INVERTER_SERIAL: "SYNTH00001",
            },
            TransportConfig(
                host="gateway.example.invalid",
                port=1502,
                serial="SYNTH00001",
                transport_type=TransportType.WIFI_DONGLE,
                dongle_serial="SYNTH-DONGLE",
            ),
        ),
    ],
)
async def test_legacy_setup_retries_matching_terminal_failure_before_reload(
    entry_data: dict[str, Any],
    transport_config: TransportConfig,
) -> None:
    probe = _WireProbe()
    attempts: dict[str, int] = {}

    class FailOnceTerminalTransport(_FakeRawTransport):
        async def async_shutdown(self) -> None:
            host = str(self.host)
            attempts[host] = attempts.get(host, 0) + 1
            if attempts[host] == 1:
                raise RuntimeError("synthetic terminal failure")

    registry = EndpointBusRegistry(
        raw_transport_factory=lambda config: FailOnceTerminalTransport(config, probe)
    )
    capability = registry.create_capability(transport_config)
    unrelated_config = _config("SYNTH00002", host="blocked.example.invalid")
    unrelated = registry.create_capability(unrelated_config)
    with pytest.raises(ExceptionGroup, match="Endpoint shutdown failures"):
        await registry.async_shutdown_capabilities((capability, unrelated))

    hass = SimpleNamespace(
        data={endpoint_bus.ENDPOINT_BUS_REGISTRY_DATA: registry},
    )
    entry = SimpleNamespace(
        entry_id="synthetic-entry",
        runtime_data=object(),
        data=entry_data,
        options={CONF_HTTP_POLLING_INTERVAL: 60},
    )

    class SetupReached(RuntimeError):
        pass

    def construct_after_retry(*args: Any) -> Any:
        assert registry.owner_count == 1
        assert registry.tombstone_count == 1
        raise SetupReached

    with (
        patch.object(integration.dr, "async_get", return_value=object()),
        patch.object(
            integration.dr,
            "async_entries_for_config_entry",
            return_value=[],
        ),
        patch.object(
            integration,
            "EG4DataUpdateCoordinator",
            side_effect=construct_after_retry,
        ),
        pytest.raises(SetupReached),
    ):
        await integration._async_setup_entry(hass, entry)

    assert attempts == {
        "gateway.example.invalid": 2,
        "blocked.example.invalid": 1,
    }
    assert registry.owner_count == 1
    assert registry.tombstone_count == 1
    await registry.async_retry_failed_shutdowns((unrelated_config,))
    assert registry.owner_count == 0
    assert registry.tombstone_count == 0


@pytest.mark.asyncio
async def test_control_rejects_foreign_transport_before_capability_access() -> None:
    accesses: list[str] = []
    probe = _WireProbe()

    class ForeignTransport:
        provenance = LocalBusProvenance.LOCAL_BUS

        @property
        def is_connected(self) -> bool:
            accesses.append("is_connected")
            return True

        def transaction(self) -> Any:
            accesses.append("transaction")
            raise AssertionError("foreign capability reached")

    registry = EndpointBusRegistry(
        raw_transport_factory=lambda config: _FakeRawTransport(config, probe)
    )
    expected_config = _config("SYNTH00001")
    expected = registry.create_capability(expected_config)
    coordinator = SimpleNamespace(
        get_local_transport=lambda serial: ForeignTransport(),
        _endpoint_bus_registry=registry,
        _bus_capability_configs={expected: expected_config},
    )
    coordinator._expected_bus_config = lambda serial: (
        EG4DataUpdateCoordinator._expected_bus_config(coordinator, serial)
    )

    with pytest.raises(HomeAssistantError):
        await EG4DataUpdateCoordinator._write_with_local_transport(
            coordinator,
            serial="SYNTH00001",
            no_transport_message="unavailable",
            reconnect_message="reconnect",
            reconnect_args=(),
            write=AsyncMock(),
            success_message="success",
            success_args=(),
            failure_message="failure: %s",
            failure_args=(),
            translated_error=lambda error: "rejected",
        )

    assert accesses == []
    await expected.async_shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("expected_config", "substituted_config"),
    [
        (
            _config("SYNTH00001", host="first.example.invalid"),
            _config("SYNTH00001", host="second.example.invalid"),
        ),
        (
            _config("SYNTH00001", port=1502),
            _config("SYNTH00001", port=2502),
        ),
        (
            _config(
                "SYNTH00001",
                transport_type=TransportType.MODBUS_SERIAL,
                serial_port="loop://first",
            ),
            _config(
                "SYNTH00001",
                transport_type=TransportType.MODBUS_SERIAL,
                serial_port="loop://second",
            ),
        ),
    ],
)
async def test_control_rejects_same_serial_from_wrong_physical_endpoint(
    expected_config: TransportConfig,
    substituted_config: TransportConfig,
) -> None:
    first_probe = _WireProbe()
    second_probe = _WireProbe()
    probes = iter((first_probe, second_probe))
    registry = EndpointBusRegistry(
        raw_transport_factory=lambda config: _FakeRawTransport(config, next(probes))
    )
    expected = registry.create_capability(expected_config)
    substituted = registry.create_capability(substituted_config)
    coordinator = SimpleNamespace(
        get_local_transport=lambda serial: substituted,
        _endpoint_bus_registry=registry,
        _bus_capability_configs={expected: expected_config},
    )
    coordinator._expected_bus_config = lambda serial: (
        EG4DataUpdateCoordinator._expected_bus_config(coordinator, serial)
    )

    with pytest.raises(HomeAssistantError):
        await EG4DataUpdateCoordinator._write_with_local_transport(
            coordinator,
            serial="SYNTH00001",
            no_transport_message="unavailable",
            reconnect_message="reconnect",
            reconnect_args=(),
            write=lambda transport: transport.write_parameters({1: 2}),
            success_message="success",
            success_args=(),
            failure_message="failure: %s",
            failure_args=(),
            translated_error=lambda error: "rejected",
        )

    assert second_probe.operations == []
    await registry.async_shutdown_capabilities((expected, substituted))


@pytest.mark.asyncio
async def test_live_owner_discovery_fails_closed_without_second_connection() -> None:
    probe = _WireProbe()
    raw_transports: list[_FakeRawTransport] = []

    def factory(config: TransportConfig) -> _FakeRawTransport:
        raw = _FakeRawTransport(config, probe)
        raw_transports.append(raw)
        return raw

    registry = EndpointBusRegistry(raw_transport_factory=factory)
    live = registry.create_capability(_config("SYNTH00001"))
    try:
        with pytest.raises(endpoint_bus.EndpointOwnerInUseError):
            await discover_modbus_device(
                "gateway.example.invalid",
                port=1502,
                endpoint_bus_registry=registry,
            )
    finally:
        await live.async_shutdown()

    assert len(raw_transports) == 1


@pytest.mark.asyncio
async def test_repeated_failed_hybrid_attach_discards_every_attempt() -> None:
    probe = _WireProbe()
    raw_transports: list[_TerminalFakeRawTransport] = []

    def factory(config: TransportConfig) -> _TerminalFakeRawTransport:
        raw = _TerminalFakeRawTransport(config, probe)
        raw_transports.append(raw)
        return raw

    registry = EndpointBusRegistry(raw_transport_factory=factory)
    capabilities: set[EndpointBusCapability] = set()
    capability_configs: dict[EndpointBusCapability, TransportConfig] = {}

    async def fail_attach(configs: list[Any], *, transport_factory: Any) -> Any:
        capability = transport_factory(configs[0])
        await capability.async_shutdown()
        return SimpleNamespace(
            matched=0,
            failed=1,
            failed_serials=[configs[0].serial],
            unmatched_serials=[],
        )

    coordinator = SimpleNamespace(
        station=SimpleNamespace(
            all_inverters=[],
            all_mid_devices=[],
            attach_local_transports=fail_attach,
        ),
        _endpoint_bus_registry=registry,
        _bus_capabilities=capabilities,
        _bus_capability_configs=capability_configs,
    )
    coordinator._create_bus_capability = lambda config: (
        EG4DataUpdateCoordinator._create_bus_capability(coordinator, config)
    )
    coordinator._prune_bus_capability_tracking = lambda: (
        EG4DataUpdateCoordinator._prune_bus_capability_tracking(coordinator)
    )
    config = _config("SYNTH00001")

    await EG4DataUpdateCoordinator._attach_owned_transports(coordinator, [config])
    await EG4DataUpdateCoordinator._attach_owned_transports(coordinator, [config])

    assert capabilities == set()
    assert capability_configs == {}
    assert registry.owner_count == 0
    assert [raw.shutdown_calls for raw in raw_transports] == [1, 1]

    async def adopt(configs: list[Any], *, transport_factory: Any) -> Any:
        capability = transport_factory(configs[0])
        coordinator.station.all_inverters = [SimpleNamespace(transport=capability)]
        return SimpleNamespace(
            matched=1,
            failed=0,
            failed_serials=[],
            unmatched_serials=[],
        )

    coordinator.station.attach_local_transports = adopt
    await EG4DataUpdateCoordinator._attach_owned_transports(coordinator, [config])

    assert len(capabilities) == 1
    assert set(capability_configs) == capabilities
    assert registry.owner_count == 1
    await registry.async_shutdown_capabilities(capabilities)
    coordinator._prune_bus_capability_tracking()
    assert capabilities == set()
    assert capability_configs == {}


@pytest.mark.asyncio
async def test_failed_hybrid_cleanup_settles_and_discards_tracking() -> None:
    probe = _WireProbe()
    delayed_release = asyncio.Event()
    delayed_started = asyncio.Event()
    failed_attempts = 0

    class OutcomeTransport(_FakeRawTransport):
        async def async_shutdown(self) -> None:
            nonlocal failed_attempts
            if self.serial == "SYNTH00001" and failed_attempts == 0:
                failed_attempts += 1
                raise RuntimeError("synthetic terminal failure")
            delayed_started.set()
            await delayed_release.wait()

    registry = EndpointBusRegistry(
        raw_transport_factory=lambda config: OutcomeTransport(config, probe)
    )
    capabilities: set[EndpointBusCapability] = set()
    capability_configs: dict[EndpointBusCapability, TransportConfig] = {}

    async def attach(configs: list[Any], *, transport_factory: Any) -> Any:
        for config in configs:
            transport_factory(config)
        return SimpleNamespace(
            matched=0,
            failed=2,
            failed_serials=[config.serial for config in configs],
            unmatched_serials=[],
        )

    coordinator = SimpleNamespace(
        station=SimpleNamespace(
            all_inverters=[],
            all_mid_devices=[],
            attach_local_transports=attach,
        ),
        _endpoint_bus_registry=registry,
        _bus_capabilities=capabilities,
        _bus_capability_configs=capability_configs,
    )
    coordinator._create_bus_capability = lambda config: (
        EG4DataUpdateCoordinator._create_bus_capability(coordinator, config)
    )
    coordinator._prune_bus_capability_tracking = lambda: (
        EG4DataUpdateCoordinator._prune_bus_capability_tracking(coordinator)
    )
    cleanup = asyncio.create_task(
        EG4DataUpdateCoordinator._attach_owned_transports(
            coordinator,
            [_config("SYNTH00001"), _config("SYNTH00002")],
        )
    )
    await delayed_started.wait()
    await asyncio.sleep(0)
    completed_before_release = cleanup.done()
    delayed_release.set()

    with pytest.raises(ExceptionGroup, match="Endpoint shutdown failures"):
        await cleanup

    assert completed_before_release is False
    assert len(capabilities) == 1
    assert set(capability_configs) == capabilities
    assert next(iter(capabilities)).serial == "SYNTH00001"
    assert registry.owner_count == 1
    assert registry.tombstone_count == 1

    await registry.async_shutdown_capabilities(capabilities)
    coordinator._prune_bus_capability_tracking()

    assert capabilities == set()
    assert capability_configs == {}
    assert registry.owner_count == 0


@pytest.mark.asyncio
async def test_closing_tombstone_blocks_replacement_until_terminal_close() -> None:
    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    capability = registry.create_capability(_config("SYNTH00001"))
    owner_identity = capability.status.owner_identity
    probe.release.clear()
    closing = asyncio.create_task(capability.async_shutdown())
    await probe.started.wait()

    with pytest.raises(EndpointOwnerClosingError):
        registry.create_capability(_config("SYNTH00002"))
    assert registry.tombstone_count == 1

    probe.release.set()
    await closing
    replacement = registry.create_capability(_config("SYNTH00002"))
    assert replacement.status.owner_identity != owner_identity
    await replacement.async_shutdown()
    assert registry.owner_count == 0
    assert registry.tombstone_count == 0
    assert registry.active_task_count == 0


def test_constructor_failure_leaves_no_owner_lease_or_tombstone() -> None:
    def failing_factory(config: TransportConfig) -> _FakeRawTransport:
        raise OSError("synthetic construction failure")

    registry = EndpointBusRegistry(raw_transport_factory=failing_factory)
    with pytest.raises(OSError, match="synthetic construction failure"):
        registry.create_capability(_config("SYNTH00001"))

    assert registry.owner_count == 0
    assert registry.tombstone_count == 0
    assert registry.active_task_count == 0


@pytest.mark.parametrize(
    ("connection_type", "transports", "available", "eligible", "reason"),
    [
        (
            "local",
            [
                {
                    "transport_type": "modbus_tcp",
                    "serial": "SYNTH00001",
                    "host": "gateway.example.invalid",
                    "port": 1502,
                }
            ],
            {"SYNTH00001"},
            True,
            BusEligibilityReason.ELIGIBLE,
        ),
        (
            "hybrid",
            [
                {
                    "transport_type": "modbus_serial",
                    "serial": "SYNTH00001",
                    "serial_port": "loop://synthetic",
                }
            ],
            {"SYNTH00001"},
            True,
            BusEligibilityReason.ELIGIBLE,
        ),
        ("http", [], set(), False, BusEligibilityReason.CLOUD_ONLY),
        ("local", [], set(), False, BusEligibilityReason.EMPTY_LOCAL),
        ("modbus", [], set(), False, BusEligibilityReason.LEGACY_AMBIGUOUS),
        (
            "local",
            [{"transport_type": "modbus_tcp", "serial": "SYNTH00001"}],
            set(),
            False,
            BusEligibilityReason.AMBIGUOUS_ENDPOINT,
        ),
        (
            "hybrid",
            [
                {
                    "transport_type": "modbus_tcp",
                    "serial": "SYNTH00001",
                    "host": "gateway.example.invalid",
                    "port": 1502,
                }
            ],
            set(),
            False,
            BusEligibilityReason.UNCOVERED_BUS,
        ),
        (
            "local",
            [
                {
                    "transport_type": "modbus_tcp",
                    "serial": "SYNTH00001",
                    "host": "gateway.example.invalid",
                    "port": 1502,
                },
                {
                    "transport_type": "wifi_dongle",
                    "serial": "SYNTH00001",
                    "host": "dongle.example.invalid",
                    "port": 18000,
                },
            ],
            {"SYNTH00001"},
            False,
            BusEligibilityReason.OVERLAPPING_WIFI_DONGLE,
        ),
    ],
)
def test_fail_closed_eligibility_and_local_only_provenance(
    connection_type: str,
    transports: list[dict[str, Any]],
    available: set[str],
    eligible: bool,
    reason: BusEligibilityReason,
) -> None:
    result = evaluate_bus_owner_eligibility(
        connection_type=connection_type,
        local_transports=transports,
        available_serials=available,
    )
    assert result.eligible is eligible
    assert result.reason is reason
    assert result.provenance is LocalBusProvenance.LOCAL_BUS
    assert not hasattr(result, "host")


@pytest.mark.asyncio
async def test_foundation_preserves_exact_read_count_order_and_ranges() -> None:
    direct_probe = _WireProbe()
    direct = _FakeRawTransport(_config("SYNTH00001"), direct_probe)
    direct_coordinator, direct_inverter = _poll_coordinator(direct)
    with patch.object(
        BaseInverter,
        "from_modbus_transport",
        return_value=direct_inverter,
    ):
        await EG4DataUpdateCoordinator._async_update_local_transport_data(
            direct_coordinator,
            transport=direct,
            serial="SYNTH00001",
            model="synthetic",
            connection_type="modbus",
        )

    owned_probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": owned_probe})
    capability = registry.create_capability(_config("SYNTH00001"))
    owned_coordinator, owned_inverter = _poll_coordinator(capability)
    with patch.object(
        BaseInverter,
        "from_modbus_transport",
        return_value=owned_inverter,
    ):
        await EG4DataUpdateCoordinator._async_update_local_transport_data(
            owned_coordinator,
            transport=capability,
            serial="SYNTH00001",
            model="synthetic",
            connection_type="modbus",
        )

    assert owned_probe.operations == direct_probe.operations
    assert owned_probe.operations == [
        ("connect", ()),
        ("read_parameters", (0, 2)),
        ("read_parameters", (20, 1)),
        ("read_parameters", (40, 3)),
        ("read_firmware_version", ()),
    ]


_RAW_CONSTRUCTORS = {
    "create_transport",
    "create_transport_from_config",
    "create_modbus_transport",
    "create_dongle_transport",
    "create_serial_transport",
}
_LOCAL_IO_METHODS = {
    "connect",
    "disconnect",
    "read_battery",
    "read_device_type",
    "read_energy",
    "read_firmware_version",
    "read_midbox_runtime",
    "read_named_parameters",
    "read_parallel_config",
    "read_parameters",
    "read_runtime",
    "read_serial_number",
    "write_named_parameters",
    "write_parameters",
}
_RAW_ESCAPE_ATTRIBUTES = {
    "_op_lock",
    "_raw",
    "_raw_transport",
    "_transport",
    "raw_transport",
}


def _audit_supported_source(
    source: str,
    *,
    owner_module: bool,
    reserved_battery_io: frozenset[tuple[str, str, str]] = frozenset(),
) -> list[str]:
    """Audit statically supported escape shapes, not dynamic Python execution."""
    tree = ast.parse(source)
    if owner_module:
        return []
    aliases: dict[str, str] = {}
    violations: list[str] = []
    parents = {
        child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)
    }

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                aliases[alias.asname or alias.name.split(".")[0]] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"

    def qualified_name(node: ast.expr) -> str | None:
        if isinstance(node, ast.Name):
            return aliases.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            parent = qualified_name(node.value)
            return f"{parent}.{node.attr}" if parent else node.attr
        return None

    function_types = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)

    def enclosing_function(node: ast.AST) -> ast.AST | None:
        parent = parents.get(node)
        while parent is not None and not isinstance(parent, function_types):
            parent = parents.get(parent)
        return parent

    capability_names: dict[ast.AST, set[str]] = {}
    raw_names: dict[ast.AST | None, set[str]] = {}

    for node in ast.walk(tree):
        if not isinstance(node, function_types):
            continue
        names = capability_names.setdefault(node, set())
        for argument in (
            *node.args.posonlyargs,
            *node.args.args,
            *node.args.kwonlyargs,
        ):
            if (
                argument.annotation is not None
                and "EndpointBusCapability" in ast.unparse(argument.annotation)
            ):
                names.add(argument.arg)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        called = qualified_name(node.func)
        called_name = called.rsplit(".", 1)[-1] if called else ""
        scope = enclosing_function(node)
        checked_type = qualified_name(node.args[1]) if len(node.args) >= 2 else None
        if (
            called_name == "isinstance"
            and len(node.args) >= 2
            and isinstance(node.args[0], ast.Name)
            and checked_type is not None
            and checked_type.endswith("EndpointBusCapability")
        ):
            capability_names.setdefault(scope, set()).add(node.args[0].id)

    def is_raw_expression(node: ast.expr, scope: ast.AST | None) -> bool:
        if isinstance(node, ast.Name):
            return node.id in raw_names.get(scope, set())
        if isinstance(node, ast.Attribute):
            return node.attr == "transport" or node.attr in _RAW_ESCAPE_ATTRIBUTES
        if not isinstance(node, ast.Call):
            return False
        called = qualified_name(node.func)
        called_name = called.rsplit(".", 1)[-1] if called else ""
        if called_name in _RAW_CONSTRUCTORS:
            return True
        if called_name == "cast" and len(node.args) >= 2:
            return is_raw_expression(node.args[1], scope)
        return (
            called_name == "getattr"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and node.args[1].value in _RAW_ESCAPE_ATTRIBUTES
        )

    assignments = [
        node for node in ast.walk(tree) if isinstance(node, (ast.Assign, ast.AnnAssign))
    ]
    changed = True
    while changed:
        changed = False
        for node in assignments:
            value = node.value
            if value is None:
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            scope = enclosing_function(node)
            value_is_raw = is_raw_expression(value, scope)
            if (
                isinstance(node, ast.AnnAssign)
                and node.annotation is not None
                and "EndpointBusCapability" in ast.unparse(node.annotation)
                and not value_is_raw
            ):
                for target in targets:
                    if isinstance(target, ast.Name):
                        capability_names.setdefault(scope, set()).add(target.id)
            if isinstance(value, ast.Call):
                called = qualified_name(value.func)
                called_name = called.rsplit(".", 1)[-1] if called else ""
                if called_name in {
                    "create_capability",
                    "create_discovery_capability",
                    "get_local_transport",
                    "validate_capability",
                }:
                    for target in targets:
                        if isinstance(target, ast.Name):
                            capability_names.setdefault(scope, set()).add(target.id)
            if value_is_raw:
                names = raw_names.setdefault(scope, set())
                for target in targets:
                    if isinstance(target, ast.Name) and target.id not in names:
                        names.add(target.id)
                        changed = True

    def lambda_capability_call(node: ast.Call, receiver: ast.Name) -> bool:
        scope = enclosing_function(node)
        if not isinstance(scope, ast.Lambda):
            return False
        if receiver.id not in {argument.arg for argument in scope.args.args}:
            return False
        keyword = parents.get(scope)
        outer_call = parents.get(keyword) if isinstance(keyword, ast.keyword) else None
        if not isinstance(keyword, ast.keyword) or keyword.arg != "write":
            return False
        outer_name = (
            qualified_name(outer_call.func)
            if isinstance(outer_call, ast.Call)
            else None
        )
        return outer_name is not None and outer_name.endswith(
            "_write_with_local_transport"
        )

    def is_capability_receiver(node: ast.Call) -> bool:
        if not isinstance(node.func, ast.Attribute):
            return False
        receiver = node.func.value
        called = qualified_name(receiver)
        if called is not None and ".api." in f"{called}.":
            return True
        if not isinstance(receiver, ast.Name):
            return False
        scope = enclosing_function(node)
        return receiver.id in capability_names.get(
            scope, set()
        ) or lambda_capability_call(node, receiver)

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            called = qualified_name(node.func)
            called_name = called.rsplit(".", 1)[-1] if called else ""
            if called_name in _RAW_CONSTRUCTORS:
                violations.append(f"raw-constructor:{node.lineno}")
            scope = enclosing_function(node)
            reserved_battery_call = (
                isinstance(scope, ast.AsyncFunctionDef)
                and isinstance(node.func, ast.Attribute)
                and (
                    scope.name,
                    ast.unparse(node.func.value),
                    called_name,
                )
                in reserved_battery_io
            )
            if (
                called_name in _LOCAL_IO_METHODS
                and not is_capability_receiver(node)
                and not reserved_battery_call
            ):
                violations.append(f"direct-local-io:{node.lineno}")
            if (
                called_name == "getattr"
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value in _RAW_ESCAPE_ATTRIBUTES
            ):
                violations.append(f"dynamic-unwrap:{node.lineno}")
        if isinstance(node, ast.Attribute) and node.attr in _RAW_ESCAPE_ATTRIBUTES:
            violations.append(f"private-state:{node.lineno}")
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(
                isinstance(target, (ast.Attribute, ast.Subscript)) for target in targets
            ):
                scope = enclosing_function(node)
                if is_raw_expression(node.value, scope):
                    violations.append(f"generic-retention:{node.lineno}")
        if isinstance(node, ast.Return) and node.value is not None:
            scope = enclosing_function(node)
            if is_raw_expression(node.value, scope):
                violations.append(f"direct-return:{node.lineno}")
    return violations


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "import pylxpweb.transports as pt\npt.create_modbus_transport()",
            "raw-constructor",
        ),
        (
            "from pylxpweb.transports import create_transport as factory\nfactory()",
            "raw-constructor",
        ),
        ("async def leak(raw):\n    await raw.read_runtime()", "direct-local-io"),
        (
            "def leak(holder):\n"
            "    raw = getattr(holder, '_transport')\n"
            "    holder.cache = raw",
            "generic-retention",
        ),
        (
            "def leak(holder):\n"
            "    raw = getattr(holder, '_transport')\n"
            "    return raw",
            "direct-return",
        ),
        (
            "def leak(device):\n    raw = device.transport\n    return raw",
            "direct-return",
        ),
        (
            "from typing import cast\n"
            "async def leak(device):\n"
            "    capability: EndpointBusCapability = cast(\n"
            "        EndpointBusCapability, device.transport\n"
            "    )\n"
            "    await capability.read_runtime()",
            "direct-local-io",
        ),
        ("getattr(holder, '_transport')", "dynamic-unwrap"),
        ("holder._op_lock = lock", "private-state"),
    ],
)
def test_architecture_audit_detects_supported_escape_mutations(
    source: str, expected: str
) -> None:
    violations = _audit_supported_source(
        source,
        owner_module=False,
    )
    assert any(violation.startswith(expected) for violation in violations)


def test_architecture_rejects_raw_transport_escape_and_private_monkeypatch() -> None:
    root = Path(__file__).parents[1] / "custom_components" / "eg4_web_monitor"
    owner_path = root / "endpoint_bus.py"
    violations: list[str] = []
    # The dedicated battery protocol owns a reservation rather than an inverter
    # capability. Its lifecycle tests prove whole-poll drain before handoff.
    # Permit only these explicit lifecycle calls, never a module-wide exemption.
    battery_sites = {
        "battery_bus.py": frozenset(
            {
                ("close_battery_bus", "bus", "disconnect"),
                ("_read_batteries", "self.bus", "connect"),
            }
        ),
        "_config_flow/battery.py": frozenset(
            {
                ("async_battery_bridge_step", "bus", "connect"),
            }
        ),
    }

    for path in sorted(root.rglob("*.py")):
        relative = str(path.relative_to(root))
        findings = _audit_supported_source(
            path.read_text(),
            owner_module=path == owner_path,
            reserved_battery_io=battery_sites.get(relative, frozenset()),
        )
        violations.extend(f"{relative}:{finding}" for finding in findings)

    assert violations == []

    source = owner_path.read_text()
    assert "__getattr__" not in source
    assert "EndpointOperationLock" not in source
    hybrid_source = (root / "coordinator_local.py").read_text()
    assert "transport_factory=create" in hybrid_source

    probe = _WireProbe()
    capability = _registry({"gateway.example.invalid": probe}).create_capability(
        _config("SYNTH00001")
    )
    assert isinstance(capability, TerminalInverterTransport)
    assert capability.provenance is LocalBusProvenance.LOCAL_BUS
    assert not hasattr(capability, "raw_transport")
    assert not hasattr(capability, "host")


def test_capability_forwards_pinned_terminal_protocol_surface() -> None:
    protocol_members = get_protocol_members(TerminalInverterTransport)
    missing = {
        member
        for member in protocol_members
        if not hasattr(EndpointBusCapability, member)
    }
    assert missing == set()


def test_capability_mutable_config_properties_round_trip() -> None:
    """Feature-detected config the factory propagates must be settable.

    ``BaseInverter.from_modbus_transport`` assigns ``inverter_family`` (when the
    detected family differs from the configured one) and ``pv_string_count`` onto
    the transport after detecting the model. A getter-only property passes
    ``hasattr`` but raises ``AttributeError`` on assignment, which crashed local
    inverter setup (issue #602: ``pv_string_count`` observed; ``inverter_family``
    is the same latent class, fired on family auto-correction).
    """
    capability = _registry({"gateway.example.invalid": _WireProbe()}).create_capability(
        _config("SYNTH00001")
    )

    capability.inverter_family = "EG4_HYBRID"
    capability.split_phase = True
    capability.pv_string_count = 6

    assert capability.inverter_family == "EG4_HYBRID"
    assert capability.split_phase is True
    assert capability.pv_string_count == 6


def test_dedicated_battery_io_exception_does_not_allow_inverter_escape():
    allowed = frozenset({("close_battery_bus", "bus", "disconnect")})
    assert (
        _audit_supported_source(
            "async def close_battery_bus(bus):\n    await bus.disconnect()",
            owner_module=False,
            reserved_battery_io=allowed,
        )
        == []
    )
    for source in (
        "async def other(bus):\n    await bus.disconnect()",
        "async def close_battery_bus(raw):\n    await raw.disconnect()",
        "async def close_battery_bus(bus):\n    await bus.read_parameters(0, 1)",
    ):
        assert any(
            finding.startswith("direct-local-io")
            for finding in _audit_supported_source(
                source, owner_module=False, reserved_battery_io=allowed
            )
        )


# ---------------------------------------------------------------------------
# #728 clock observation over a real owner-issued capability
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_poll_transaction_is_poll_class_and_nested_reads_reenter() -> None:
    from custom_components.eg4_web_monitor.clock_discipline import (
        EndpointBusClockPort,
    )

    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    capability = registry.create_capability(_config("SYNTH00001"))
    await capability.connect()
    gate = capability._owner._gate
    calls: list[dict[str, Any]] = []
    real_acquire = gate.acquire

    async def spy(**kwargs: Any) -> None:
        calls.append(kwargs)
        await real_acquire(**kwargs)

    gate.acquire = spy  # type: ignore[method-assign]
    raw = await EndpointBusClockPort(lambda: capability).read_words()
    assert raw.words == (0, 0, 0)
    # One poll-class turn, then the nested read re-enters it (same task).
    assert calls[0] == {"poll": True}
    assert all(not call.get("priority") for call in calls)
    assert probe.operations[-1] == ("read_parameters", (12, 3))


@pytest.mark.asyncio
async def test_queued_clock_read_never_takes_a_waiting_writes_priority_turn() -> None:
    """Indep #3: with ``transaction()`` (priority) the clock read would be
    granted ahead of a user write queued behind the same poll."""
    from custom_components.eg4_web_monitor.clock_discipline import (
        EndpointBusClockPort,
    )

    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    poller = registry.create_capability(_config("SYNTH00001"))
    control = registry.create_capability(_config("SYNTH00002"))
    await poller.connect()
    await control.connect()
    probe.operations.clear()
    probe.release.clear()
    poll = asyncio.create_task(poller.read_runtime())
    await probe.started.wait()
    clock = asyncio.create_task(EndpointBusClockPort(lambda: poller).read_words())
    await asyncio.sleep(0)
    write = asyncio.create_task(control.write_parameters({21: 1}))
    await asyncio.sleep(0)
    probe.release.set()
    await asyncio.gather(poll, clock, write)
    names = [name for name, _ in probe.operations]
    assert names == ["read_runtime", "write_parameters", "read_parameters"]


@pytest.mark.asyncio
async def test_clock_read_refuses_disconnected_closed_and_rejected_capabilities() -> (
    None
):
    from pylxpweb.clock import ClockUnavailable

    from custom_components.eg4_web_monitor.clock_discipline import (
        EndpointBusClockPort,
    )

    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    config = _config("SYNTH00001")
    capability = registry.create_capability(config)

    # Never connected: refused without any wire operation (no reconnect).
    with pytest.raises(ClockUnavailable, match="not connected"):
        await EndpointBusClockPort(lambda: capability).read_words()
    assert probe.operations == []

    # A capability for another endpoint is rejected by validate_capability.
    other = _config("SYNTH00001", host="other.example.invalid")
    assert (
        registry.validate_capability(
            capability, serial="SYNTH00001", expected_config=other
        )
        is None
    )

    await capability.connect()
    await registry.async_shutdown_capabilities((capability,))
    # Closed: is_connected itself raises; the port contains it.
    with pytest.raises(ClockUnavailable, match="bus refused"):
        await EndpointBusClockPort(lambda: capability).read_words()
    assert (
        registry.validate_capability(
            capability, serial="SYNTH00001", expected_config=config
        )
        is None
    )


# ── #794: endpoint admission wait counters (diagnostics only) ────────────


@pytest.mark.asyncio
async def test_admission_wait_is_recorded_per_class_without_reordering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#794: the gate measures each turn's admission wait by class.

    A write, a control readback, a poll and an ordinary read all queue behind
    one held poll read. Each granted turn is counted in its class with the
    time it waited, the immediate turn with a zero wait. The grant order is
    the existing alternation, unchanged by the measurement. The module clock
    is faked so the waits are exact rather than wall-clock dependent.
    """
    clock = [100.0]
    monkeypatch.setattr(
        endpoint_bus, "time", SimpleNamespace(monotonic=lambda: clock[0])
    )
    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    poller = registry.create_capability(_config("SYNTH00001"))
    control = registry.create_capability(_config("SYNTH00002"))
    probe.release.clear()
    active = asyncio.create_task(poller.read_runtime())
    await probe.started.wait()

    async def readback() -> None:
        with endpoint_bus.control_admission():
            await control.read_named_parameters(0, 125)

    queued = [
        asyncio.create_task(poller.read_energy()),
        asyncio.create_task(control.write_named_parameters({"power": 50})),
        asyncio.create_task(readback()),
        asyncio.create_task(control.read_device_type()),
    ]
    for _ in range(3):
        await asyncio.sleep(0)
    clock[0] = 107.5
    probe.release.set()
    await asyncio.gather(active, *queued)

    assert [name for name, _ in probe.operations] == [
        "read_runtime",
        "write_named_parameters",
        "read_energy",
        "read_named_parameters",
        "read_device_type",
    ]
    timing = control.admission_timing
    # One gate per physical endpoint: both capabilities see the same counters.
    assert poller.admission_timing == timing
    # The write and the promoted readback each waited 7.5 s.
    assert timing.write.admitted == DurationStats(
        count=2, total_seconds=15.0, max_seconds=7.5, last_seconds=7.5
    )
    # The held read was admitted at once (0 s); the queued poll waited 7.5 s.
    assert timing.poll.admitted == DurationStats(
        count=2, total_seconds=7.5, max_seconds=7.5, last_seconds=7.5
    )
    assert timing.ordinary.admitted == DurationStats(
        count=1, total_seconds=7.5, max_seconds=7.5, last_seconds=7.5
    )
    for stats in (timing.write, timing.poll, timing.ordinary):
        assert stats.expired == DurationStats()


@pytest.mark.asyncio
async def test_expired_admission_is_recorded_in_its_class(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#794: a wait that hits the deadline is counted as expired, not admitted."""
    monkeypatch.setattr(endpoint_bus, "ENDPOINT_ACQUIRE_TIMEOUT_SECONDS", 0.05)
    probe = _WireProbe()
    registry = _registry({"gateway.example.invalid": probe})
    poller = registry.create_capability(_config("SYNTH00001"))
    control = registry.create_capability(_config("SYNTH00002"))
    probe.release.clear()
    active = asyncio.create_task(poller.read_runtime())
    await probe.started.wait()

    with pytest.raises(endpoint_bus.EndpointAdmissionError):
        await control.write_parameters({1: 1})

    probe.release.set()
    await active
    timing = control.admission_timing
    assert timing.write.admitted.count == 0
    assert timing.write.expired.count == 1
    assert timing.write.expired.max_seconds >= 0.04
    assert timing.poll.admitted.count == 1
    assert timing.poll.expired.count == 0


@pytest.mark.asyncio
async def test_reentrant_turns_and_deadline_free_acquisitions_are_not_counted() -> None:
    """#794: a transaction is one write turn however many nested operations it runs."""
    probe = _WireProbe()
    capability = _registry({"gateway.example.invalid": probe}).create_capability(
        _config("SYNTH00001")
    )
    async with capability.transaction():
        await capability.read_parameters(1, 1)
        await capability.write_parameters({1: 1})

    timing = capability.admission_timing
    assert timing.write.admitted.count == 1
    assert timing.poll.admitted.count == 0
    assert timing.ordinary.admitted.count == 0

    gate = endpoint_bus._TaskReentrantGate()
    await gate.acquire(deadline=False)
    gate.release()
    assert gate.admission_timing == endpoint_bus.EndpointAdmissionTiming()


class _TimedFakeRawTransport(_FakeRawTransport):
    """Raw transport exposing pylxpweb's read-only timing snapshot (#350)."""

    snapshot: Any = None

    def timing_snapshot(self) -> Any:
        return self.snapshot


@pytest.mark.asyncio
async def test_capability_exposes_raw_transport_timing_read_only() -> None:
    """#794: the capability reports its raw transport's timing counters."""
    probe = _WireProbe()
    timing = TransportTiming(frame_round_trip=DurationStats().add(0.25))

    def factory(config: TransportConfig) -> _FakeRawTransport:
        raw: _FakeRawTransport
        if config.serial == "SYNTH00001":
            raw = _TimedFakeRawTransport(config, probe)
            raw.snapshot = timing
        elif config.serial == "SYNTH00002":
            raw = _TimedFakeRawTransport(config, probe)
            raw.snapshot = object()
        else:
            raw = _FakeRawTransport(config, probe)
        return raw

    registry = EndpointBusRegistry(raw_transport_factory=factory)
    timed = registry.create_capability(_config("SYNTH00001"))
    foreign = registry.create_capability(_config("SYNTH00002"))
    plain = registry.create_capability(_config("SYNTH00003"))

    assert timed.transport_timing is timing
    assert foreign.transport_timing is None
    assert plain.transport_timing is None
    assert probe.operations == []
