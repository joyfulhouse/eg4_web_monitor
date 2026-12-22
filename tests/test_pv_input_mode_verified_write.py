"""Same-lease verified PV input mode write (#798).

``write_pv_input_mode_verified`` must read register 20 on the bus lease it
writes on, refuse over an unrecognized word, write only the requested mode,
and read back on that lease without letting a readback failure fail the
acknowledged write (which would trigger a second write via the cloud).
"""

import asyncio
import contextlib
import struct
import types
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from pylxpweb.transports.config import TransportConfig, TransportType
from pylxpweb.transports.dongle import DongleTransport, compute_crc16

from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.endpoint_bus import EndpointBusRegistry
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
        self.writes: list[dict[int, int]] = []
        self.is_connected = True
        self.in_transaction = False
        self.renewed = False

    @contextlib.asynccontextmanager
    async def transaction(self):
        self.in_transaction = True
        try:
            yield
        finally:
            self.in_transaction = False

    async def async_renew_connection(self):
        assert self.in_transaction
        self.renewed = True

    async def read_parameters(self, start, count):
        assert (start, count) == (20, 1)
        assert self.renewed, "a leftover reply could be read"
        if self.on_read is not None:
            self.on_read()
        if self.writes and self.readback_error is not None:
            raise self.readback_error
        return {20: self._reads.pop(0)}

    async def write_parameters(self, values):
        assert self.in_transaction
        self.writes.append(dict(values))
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

    assert transport.writes == [{20: 0}]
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

    with pytest.raises(HomeAssistantError, match="may or may not have changed"):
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

    assert transport.writes == [{20: 0}]
    assert (observation.dispatched, observation.written, observation.after) == (
        True,
        True,
        0,
    )


@pytest.mark.asyncio
async def test_real_shell_refusal_is_translated_but_flagged():
    transport = _FakeTransport([512])
    observation = PVInputModeObservation()

    with pytest.raises(
        HomeAssistantError, match="Failed to write register 20.*512.*EG4 portal"
    ):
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

    with pytest.raises(HomeAssistantError, match="may or may not have changed.*no ACK"):
        await _write(_real_shell_coordinator(transport), 0, observation)

    assert transport.writes == [{20: 0}]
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
    [TransportType.MODBUS_TCP, TransportType.MODBUS_SERIAL, None],
)
async def test_only_single_attempt_dongle_writes_are_allowed(transport_type):
    """#799 r2: pymodbus may resend an unacknowledged FC06 inside one
    write_parameters call, after H20 changed and without a fresh pre-read.
    Modbus (and an untracked config) are refused before the bus."""
    transport = _FakeTransport([4, 0])
    coordinator = _real_shell_coordinator(transport)
    coordinator._expected_bus_config = MagicMock(
        return_value=None if transport_type is None else _config(transport_type)
    )
    observation = PVInputModeObservation()

    with pytest.raises(HomeAssistantError, match="WiFi dongle.*EG4 portal"):
        await _write(coordinator, 0, observation)

    assert transport.writes == []
    assert observation.before is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("family", "code", "firmware", "value", "refusal"),
    [
        ("EG4_HYBRID", 2092, None, 7, None),
        ("EG4_HYBRID", 10284, None, 3, None),
        ("EG4_OFFGRID", 54, None, 4, None),
        ("EG4_OFFGRID", 54, None, 3, "isn't documented"),  # "in parallel"
        ("EG4_OFFGRID", 54, None, 7, "isn't documented"),
        # Type 44: LXP-LB-BR and -US, and some 18kPVs (#798, #728).
        ("LXP", 44, "fAAB-2727", 7, None),
        ("LXP", 44, "FAAB-2701", 0, None),
        ("LXP", 44, "FAAB-2A2B", 0, "Luxpower"),
        ("LXP", 44, "fAAB-2525", 0, "Luxpower"),
        ("LXP", 44, "EAAB-2A2B", 0, "Luxpower"),
        ("LXP", 44, "EAAB-2727", 0, "Luxpower"),
        ("LXP", 44, "", 0, "Luxpower"),  # firmware could not be read
        ("LXP", 12, "FAAB-2727", 5, None),  # LXP-EU 12K
        ("LXP", 12, "FAAB-2525", 4, "Luxpower"),
        ("LXP", 20, "", 0, "Luxpower"),  # GEN-LB-EU
        ("LXP", None, "FAAB-2727", 0, "Luxpower"),
    ],
)
async def test_only_values_documented_for_the_model_are_written(
    family, code, firmware, value, refusal
):
    """``firmware`` None: it must not be read, and would not help."""
    transport = _FakeTransport([0, value])
    transport.read_firmware_version = AsyncMock(return_value=firmware)
    coordinator = _real_shell_coordinator(transport)
    features = {"inverter_family": family}
    if code is not None:
        features["device_type_code"] = code
    coordinator.data["devices"][SERIAL]["features"] = features
    observation = PVInputModeObservation()

    if refusal is None:
        assert await _write(coordinator, value, observation) is True
        assert observation.after == value
    else:
        with pytest.raises(HomeAssistantError, match=f"{refusal}.*EG4 portal"):
            await _write(coordinator, value, observation)
        assert transport.writes == []
        assert observation.refused is True
        assert observation.before is None
    assert transport.read_firmware_version.await_count == (firmware is not None)


@pytest.mark.asyncio
async def test_known_firmware_does_not_excuse_an_unknown_word():
    transport = _FakeTransport([512])
    transport.read_firmware_version = AsyncMock(return_value="fAAB-2727")
    coordinator = _real_shell_coordinator(transport)
    coordinator.data["devices"][SERIAL]["features"] = {
        "inverter_family": "LXP",
        "device_type_code": 44,
    }

    with pytest.raises(HomeAssistantError, match="512"):
        await _write(coordinator, 0, PVInputModeObservation())

    assert transport.writes == []


# ---- with the real bus owner and dongle transport (#812 review round 1) ----


def _dongle_frame(function: int, word: int, register: int = 20) -> bytes:
    body = bytes([1, function]) + SERIAL.encode() + struct.pack("<H", register)
    body += (b"\x02" if function == 3 else b"") + struct.pack("<H", word)
    data = body + struct.pack("<H", compute_crc16(body))
    return (
        b"\xa1\x1a\x01\x00"
        + struct.pack("<H", 14 + len(data))
        + b"\x01\xc2"
        + b"0123456789"
        + struct.pack("<H", len(data))
        + data
    )


class _LaggingDongle:
    """Answers in order. Each request releases the oldest reply not yet sent,
    so ``stray`` frames on a new connection make its replies lag."""

    def __init__(self, value: int, *, stray: int, after_writes=()) -> None:
        self.value = value
        self.stray = stray
        self.after_writes = list(after_writes)
        self.connections = 0
        self.requests: list[int] = []

    async def open(self, *_args, **_kwargs):
        self.connections += 1
        reader = asyncio.StreamReader()
        pending = [_dongle_frame(3, 9, register=30)] * self.stray

        def _request(packet: bytes) -> None:
            function = packet[21]
            self.requests.append(function)
            if function == 6:
                pending.append(packet_echo(packet))
                self.value = self.after_writes.pop(0)
            else:
                pending.append(_dongle_frame(3, self.value))
            reader.feed_data(pending.pop(0))

        def packet_echo(packet: bytes) -> bytes:
            return _dongle_frame(6, struct.unpack("<H", packet[34:36])[0])

        writer = MagicMock()
        writer.write = _request
        writer.drain = AsyncMock()
        writer.wait_closed = AsyncMock()
        writer.is_closing = MagicMock(return_value=False)
        return reader, writer


def _dongle_coordinator(dongle: _LaggingDongle, monkeypatch, *, siblings: int = 0):
    monkeypatch.setattr(DongleTransport, "_open_connection", dongle.open)
    monkeypatch.setattr(DongleTransport, "_discard_initial_data", AsyncMock())

    def _raw(config):
        return DongleTransport(
            config.host, config.dongle_serial, config.serial, use_ssl=False
        )

    registry = EndpointBusRegistry(raw_transport_factory=_raw)
    capabilities = [
        registry.create_capability(
            TransportConfig(
                host="dongle.invalid",
                port=8000,
                serial=serial,
                transport_type=TransportType.WIFI_DONGLE,
                dongle_serial="0123456789",
            )
        )
        for serial in [SERIAL, *(f"000000000{n}" for n in range(siblings))]
    ]
    coordinator = _real_shell_coordinator(capabilities[0])
    return coordinator, capabilities


@pytest.mark.asyncio
@pytest.mark.parametrize("siblings", [0, 1])
async def test_lagging_replies_of_one_call_do_not_confirm_the_next(
    monkeypatch, siblings
):
    """The second write is undone at once, yet the first call's leftover
    replies (0, echo of 4, 4) would make it look successful."""
    dongle = _LaggingDongle(0, stray=2, after_writes=[4, 0])
    coordinator, capabilities = _dongle_coordinator(
        dongle, monkeypatch, siblings=siblings
    )
    for sibling in capabilities[1:]:
        await sibling.connect()
    first, second = PVInputModeObservation(), PVInputModeObservation()

    with pytest.raises(HomeAssistantError, match="may or may not have changed"):
        await _write(coordinator, 4, first)
    dongle.stray = 0
    opened = dongle.connections
    assert await _write(coordinator, 4, second) is True

    assert second.after == 0
    assert dongle.connections == opened + 1


@pytest.mark.asyncio
async def test_lagging_replies_do_not_authorize_a_write(monkeypatch):
    """The first call leaves a known mode unread; the register now holds 512."""
    dongle = _LaggingDongle(0, stray=3)
    coordinator, _ = _dongle_coordinator(dongle, monkeypatch)
    with pytest.raises(HomeAssistantError, match="EG4 portal"):
        await _write(coordinator, 4, PVInputModeObservation())
    dongle.value, dongle.stray = 512, 0

    with pytest.raises(HomeAssistantError, match="512"):
        await _write(coordinator, 4, PVInputModeObservation())

    assert 6 not in dongle.requests
