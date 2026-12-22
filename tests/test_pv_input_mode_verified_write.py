"""Same-lease verified PV input mode write (#798).

``write_pv_input_mode_verified`` must read register 20 on the bus lease it
writes on, refuse over an unrecognized word, write only the requested mode,
and read back on that lease without letting a readback failure fail the
acknowledged write (which would trigger a second write via the cloud).
"""

import asyncio
import contextlib
import types
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from pylxpweb.transports import SingleAttemptWriteUnsupportedError
from pylxpweb.transports.config import TransportType

from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.utils import PVInputModeObservation

SERIAL = "1234567890"


class _FakeTransport:
    """Register-20 double: reads come from a queue, writes are recorded."""

    def __init__(
        self, reads, *, ack=True, readback_error=None, write_error=None, on_read=None
    ):
        self._reads = list(reads)
        self.ack = ack
        self.readback_error = readback_error
        self.write_error = write_error
        self.on_read = on_read
        self.writes: list[tuple[int, list[int]]] = []
        self.is_connected = True
        self.in_transaction = False

    @contextlib.asynccontextmanager
    async def transaction(self):
        self.in_transaction = True
        try:
            yield
        finally:
            self.in_transaction = False

    async def read_parameters(self, start, count):
        assert (start, count) == (20, 1)
        if self.on_read is not None:
            self.on_read()
        if self.writes and self.readback_error is not None:
            raise self.readback_error
        return {20: self._reads.pop(0)}

    async def write_registers_once(self, address, values):
        """The only write allowed: ``write_parameters`` may resend a frame."""
        assert self.in_transaction
        self.writes.append((address, list(values)))
        if self.write_error is not None:
            raise self.write_error
        return self.ack


def _coordinator(transport) -> MagicMock:
    """Run the real write callback inside a shell that mirrors the real one:
    the callback runs under the lease and any error is re-raised as
    HomeAssistantError."""
    coordinator = MagicMock()

    async def _shell(**kwargs):
        try:
            async with transport.transaction():
                await kwargs["write"](transport)
        except Exception as err:
            raise HomeAssistantError(kwargs["translated_error"](err)) from err
        return True

    coordinator._write_with_local_transport = AsyncMock(side_effect=_shell)
    coordinator.data = _supported_device()
    coordinator._expected_bus_config = MagicMock(
        return_value=_config(TransportType.WIFI_DONGLE)
    )
    return coordinator


def _config(transport_type) -> MagicMock:
    config = MagicMock()
    config.transport_type = transport_type
    return config


def _supported_device() -> dict:
    return {
        "devices": {
            SERIAL: {
                "type": "inverter",
                "model": "FlexBOSS21",
                "features": {"inverter_family": "EG4_HYBRID"},
            }
        }
    }


def _real_shell_coordinator(transport) -> MagicMock:
    """The coordinator's REAL ``_write_with_local_transport`` around the fake
    bus: owner validation, the lease, reconnect and the control-target check
    run as in production."""
    coordinator = MagicMock()
    coordinator.data = _supported_device()
    coordinator.get_local_transport = MagicMock(return_value=transport)
    coordinator._endpoint_bus_registry.validate_capability = MagicMock(
        return_value=transport
    )
    coordinator._expected_bus_config = MagicMock(
        return_value=_config(TransportType.WIFI_DONGLE)
    )
    coordinator._write_with_local_transport = types.MethodType(
        EG4DataUpdateCoordinator._write_with_local_transport, coordinator
    )
    return coordinator


async def _write(coordinator, value, observation):
    with patch(
        "custom_components.eg4_web_monitor.coordinator.asyncio.sleep", AsyncMock()
    ):
        return await EG4DataUpdateCoordinator.write_pv_input_mode_verified(
            coordinator, SERIAL, value, observation
        )


@pytest.mark.asyncio
async def test_recognized_word_is_written_and_read_back_on_the_lease():
    transport = _FakeTransport([4, 0])
    observation = PVInputModeObservation()

    assert await _write(_coordinator(transport), 0, observation) is True

    assert transport.writes == [(20, [0])]
    assert (observation.before, observation.written, observation.after) == (4, True, 0)
    assert observation.refused is False


@pytest.mark.asyncio
async def test_unrecognized_fresh_word_refuses_without_writing():
    """The cache may say 4; the live read says 512 (#798). No write."""
    transport = _FakeTransport([512])
    observation = PVInputModeObservation()

    with pytest.raises(HomeAssistantError, match="512"):
        await _write(_coordinator(transport), 0, observation)

    assert transport.writes == []
    assert observation.refused is True
    assert observation.before == 512
    assert observation.written is False


@pytest.mark.asyncio
async def test_mismatched_readback_is_reported_not_raised():
    """The caller judges the mismatch; the shell must not see a failure that
    would send the router to the cloud for a second write."""
    transport = _FakeTransport([4, 512])
    observation = PVInputModeObservation()

    assert await _write(_coordinator(transport), 0, observation) is True

    assert observation.after == 512


@pytest.mark.asyncio
async def test_failed_readback_leaves_the_write_acknowledged_and_unconfirmed():
    transport = _FakeTransport([4], readback_error=TimeoutError("no answer"))
    observation = PVInputModeObservation()

    assert await _write(_coordinator(transport), 0, observation) is True

    assert observation.written is True
    assert observation.after is None


@pytest.mark.asyncio
async def test_unacknowledged_write_raises():
    transport = _FakeTransport([4], ack=False)
    observation = PVInputModeObservation()

    with pytest.raises(HomeAssistantError, match="not acknowledged"):
        await _write(_coordinator(transport), 0, observation)

    assert observation.written is False
    assert observation.refused is False


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [8, 512, -1, True, "0"])
async def test_invalid_requested_value_never_reaches_the_bus(value):
    transport = _FakeTransport([4])
    coordinator = _coordinator(transport)

    with pytest.raises(HomeAssistantError, match="Invalid PV input mode"):
        await _write(coordinator, value, PVInputModeObservation())

    coordinator._write_with_local_transport.assert_not_awaited()


# ---- with the real transaction shell (#799 review round 2) ----


@pytest.mark.asyncio
async def test_real_shell_writes_and_reads_back_inside_one_lease():
    transport = _FakeTransport([4, 0])
    observation = PVInputModeObservation()

    assert await _write(_real_shell_coordinator(transport), 0, observation) is True

    assert transport.writes == [(20, [0])]
    assert (observation.dispatched, observation.written, observation.after) == (
        True,
        True,
        0,
    )


@pytest.mark.asyncio
async def test_real_shell_refusal_is_translated_but_flagged():
    transport = _FakeTransport([512])
    observation = PVInputModeObservation()

    with pytest.raises(HomeAssistantError, match="Failed to write register 20"):
        await _write(_real_shell_coordinator(transport), 0, observation)

    assert transport.writes == []
    assert observation.refused is True
    assert observation.dispatched is False


@pytest.mark.asyncio
async def test_target_change_during_pre_read_blocks_dispatch():
    """The shell checks the target before the pre-read; support removed while
    that read is awaited must still stop the FC06."""
    transport = _FakeTransport([4])
    coordinator = _real_shell_coordinator(transport)

    def _drop_support():
        coordinator.data["devices"][SERIAL]["features"] = {}

    transport.on_read = _drop_support
    observation = PVInputModeObservation()

    with pytest.raises(HomeAssistantError, match="Control target changed"):
        await _write(coordinator, 0, observation)

    assert transport.writes == []
    assert observation.dispatched is False


@pytest.mark.asyncio
async def test_unsupported_target_never_reaches_the_bus():
    transport = _FakeTransport([4])
    coordinator = _real_shell_coordinator(transport)
    coordinator.data["devices"][SERIAL]["features"] = {}

    with pytest.raises(HomeAssistantError, match="no longer supported"):
        await _write(coordinator, 0, PVInputModeObservation())

    assert transport.writes == []


@pytest.mark.asyncio
async def test_lost_ack_after_dispatch_is_marked_dispatched_not_written():
    transport = _FakeTransport([4], write_error=TimeoutError("no ACK"))
    observation = PVInputModeObservation()

    with pytest.raises(HomeAssistantError, match="no ACK"):
        await _write(_real_shell_coordinator(transport), 0, observation)

    assert transport.writes == [(20, [0])]
    assert observation.dispatched is True
    assert observation.written is False


@pytest.mark.asyncio
async def test_cancellation_at_readback_propagates_from_the_real_shell():
    transport = _FakeTransport([4], readback_error=asyncio.CancelledError())
    observation = PVInputModeObservation()

    with pytest.raises(asyncio.CancelledError):
        await _write(_real_shell_coordinator(transport), 0, observation)

    assert observation.written is True
    assert observation.after is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "transport_type",
    [
        TransportType.WIFI_DONGLE,
        TransportType.MODBUS_TCP,
        TransportType.MODBUS_SERIAL,
    ],
)
async def test_every_local_connection_writes_once_and_reads_back(transport_type):
    transport = _FakeTransport([4, 0])
    coordinator = _real_shell_coordinator(transport)
    coordinator._expected_bus_config = MagicMock(return_value=_config(transport_type))
    observation = PVInputModeObservation()

    assert await _write(coordinator, 0, observation) is True

    assert transport.writes == [(20, [0])]
    assert (observation.before, observation.after) == (4, 0)


@pytest.mark.asyncio
async def test_untracked_connection_is_refused_before_the_bus():
    transport = _FakeTransport([4, 0])
    coordinator = _real_shell_coordinator(transport)
    coordinator._expected_bus_config = MagicMock(return_value=None)
    observation = PVInputModeObservation()

    with pytest.raises(HomeAssistantError, match="EG4 portal"):
        await _write(coordinator, 0, observation)

    assert transport.writes == []
    assert observation.before is None


@pytest.mark.asyncio
async def test_connection_without_single_writes_is_refused_as_not_sent():
    """A shared Modbus connection may be unable to promise a single frame."""
    transport = _FakeTransport(
        [4], write_error=SingleAttemptWriteUnsupportedError("unsupported unit")
    )
    observation = PVInputModeObservation()

    with pytest.raises(HomeAssistantError, match="EG4 portal"):
        await _write(_real_shell_coordinator(transport), 0, observation)

    assert observation.refused is True
    assert observation.dispatched is False
    assert observation.written is False
