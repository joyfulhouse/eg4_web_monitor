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
from custom_components.eg4_web_monitor.utils import PORTAL, PVInputModeObservation

SERIAL = "1234567890"


class _FakeTransport:
    """Register-20 double: reads come from a queue, writes are recorded."""

    def __init__(
        self,
        reads,
        *,
        ack=True,
        readback_error=None,
        write_error=None,
        on_read=None,
        type_code=2092,
    ):
        self._reads = list(reads)
        self.ack = ack
        self.readback_error = readback_error
        self.write_error = write_error
        self.on_read = on_read
        self.type_code = type_code
        self.writes: list[dict[int, int]] = []
        self.is_connected = True
        self.in_transaction = False

    @contextlib.asynccontextmanager
    async def transaction(self):
        self.in_transaction = True
        try:
            yield
        finally:
            self.in_transaction = False

    async def read_device_type(self):
        assert self.in_transaction
        if isinstance(self.type_code, Exception):
            raise self.type_code
        return self.type_code

    async def read_parameters(self, start, count):
        assert (start, count) == (20, 1)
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
        HomeAssistantError, match=f"Failed to write register 20.*512.*{PORTAL}"
    ) as raised:
        await _write(_real_shell_coordinator(transport), 0, observation)
    assert str(raised.value).count(PORTAL) == 1

    assert transport.writes == []
    assert observation.refused is True
    assert observation.dispatched is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("known", "answered", "written"),
    [
        (2092, 2092, True),
        (2092, 50, False),  # GridBOSS: its H20 of 5 looks like a mode
        (2092, 54, False),  # another inverter model
        (2092, 0, False),
        (None, 50, False),
        (None, 2092, True),
        (None, 0, True),  # says nothing, and nothing is known to compare with
    ],
)
async def test_only_the_expected_type_of_device_is_written(known, answered, written):
    """#846: the address may lead to another device than before."""
    transport = _FakeTransport([5, 1], type_code=answered)
    coordinator = _real_shell_coordinator(transport)
    if known is not None:
        features = coordinator.data["devices"][SERIAL]["features"]
        features["device_type_code"] = known
    observation = PVInputModeObservation()

    if written:
        assert await _write(coordinator, 1, observation) is True
        assert transport.writes == [{20: 1}]
    else:
        with pytest.raises(
            HomeAssistantError, match=f"type code {answered}.*{PORTAL}"
        ) as err:
            await _write(coordinator, 1, observation)
        assert str(err.value).count(PORTAL) == 1
        assert transport.writes == []
    # The other device's register 20 is not taken for this inverter's mode.
    assert observation.before == (5 if written else None)
    assert observation.refused is not written
    assert observation.dispatched is written


@pytest.mark.asyncio
async def test_unread_device_type_is_a_failure_not_a_refusal():
    transport = _FakeTransport([4], type_code=TimeoutError("no answer"))
    observation = PVInputModeObservation()

    with pytest.raises(HomeAssistantError, match="Nothing was sent.*no answer"):
        await _write(_real_shell_coordinator(transport), 0, observation)

    assert transport.writes == []
    assert (observation.refused, observation.dispatched) == (False, False)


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

    with pytest.raises(HomeAssistantError, match=f"WiFi dongle.*{PORTAL}"):
        await _write(coordinator, 0, observation)

    assert transport.writes == []
    assert observation.before is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("family", "code", "firmware", "value", "refusal"),
    [
        ("EG4_HYBRID", 2092, None, 7, None),
        ("EG4_HYBRID", 10284, None, 3, None),
        # Off-grid values mean other things (pylxpweb #454): never written.
        ("EG4_OFFGRID", 54, None, 4, "off-grid"),
        ("EG4_OFFGRID", 54, None, 0, "off-grid"),
        ("EG4_OFFGRID", 2102, None, 3, "off-grid"),
        ("EG4_OFFGRID", 38, None, 1, "off-grid"),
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
async def test_only_models_with_a_known_layout_are_written(
    family, code, firmware, value, refusal
):
    """``firmware`` None: it must not be read, and would not help."""
    transport = _FakeTransport([0, value], type_code=code or 0)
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
        with pytest.raises(HomeAssistantError, match=f"{refusal}.*{PORTAL}") as err:
            await _write(coordinator, value, observation)
        # The refusal names the portal itself, so the hint is not added again.
        assert str(err.value).count(PORTAL) == 1
        assert transport.writes == []
        assert observation.refused is True
        assert observation.before is None
    assert transport.read_firmware_version.await_count == (firmware is not None)


@pytest.mark.asyncio
@pytest.mark.parametrize("firmware", ["EAAB-2A2B", "fAAB-2727"])
@pytest.mark.parametrize("raw", range(0x0200, 0x0208))
async def test_a_word_shown_as_a_mode_is_never_written_over(raw, firmware):
    """The select shows 0x0200-0x0207 as a mode on EAAB-2A2B (#798).

    Two checks stop the write on their own: the firmware, and the live word.
    """
    transport = _FakeTransport([raw], type_code=44)
    transport.read_firmware_version = AsyncMock(return_value=firmware)
    coordinator = _real_shell_coordinator(transport)
    coordinator.data["devices"][SERIAL].update(
        features={"inverter_family": "LXP", "device_type_code": 44},
        firmware_version="EAAB-2A2B",
    )

    with pytest.raises(HomeAssistantError, match=PORTAL):
        await _write(coordinator, raw & 0xFF, PVInputModeObservation())

    assert transport.writes == []


@pytest.mark.asyncio
async def test_known_firmware_does_not_excuse_an_unknown_word():
    transport = _FakeTransport([512], type_code=44)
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


class _StrayDongle:
    """An 18kPV that answers every request after the ``strays`` queued for it.

    ``strays`` maps a request's index, counted over all connections, to frames
    sent first. ``mute`` holds the indexes that get no answer, ``late`` those
    whose answer only follows the next request on that connection.
    """

    def __init__(self, value: int, *, strays=None, mute=(), late=()) -> None:
        self.value = value
        self.strays = strays or {}
        self.mute = set(mute)
        self.late = set(late)
        self.connections = 0
        self.requests: list[int] = []
        self.on_write = None

    async def open(self, *_args, **_kwargs):
        self.connections += 1
        reader = asyncio.StreamReader()
        owed: list[bytes] = []

        def _request(packet: bytes) -> None:
            index, function = len(self.requests), packet[21]
            self.requests.append(function)
            for frame in owed:
                reader.feed_data(frame)
            owed.clear()
            for frame in self.strays.get(index, ()):
                reader.feed_data(frame)
            if function == 6:
                self.value = struct.unpack("<H", packet[34:36])[0]
            register = struct.unpack("<H", packet[32:34])[0]
            word = 2092 if register == 19 else self.value
            answer = _dongle_frame(function, word, register)
            if function == 6 and self.on_write is not None:
                self.on_write()
            if index in self.late:
                owed.append(answer)
            elif index not in self.mute:
                reader.feed_data(answer)

        writer = MagicMock()
        writer.write = _request
        writer.drain = AsyncMock()
        writer.wait_closed = AsyncMock()
        writer.is_closing = MagicMock(return_value=False)
        return reader, writer


STRAY = _dongle_frame(3, 9, register=30)


def _dongle_coordinator(dongle: _StrayDongle, monkeypatch) -> MagicMock:
    """The real write shell, bus owner and dongle transport around ``dongle``."""
    monkeypatch.setattr(DongleTransport, "_open_connection", dongle.open)
    monkeypatch.setattr(DongleTransport, "_discard_initial_data", AsyncMock())
    monkeypatch.setattr(
        "pylxpweb.transports.dongle._STRAY_REPLY_GRACE", 0.1, raising=False
    )
    registry = EndpointBusRegistry(
        raw_transport_factory=lambda config: DongleTransport(
            config.host, config.dongle_serial, config.serial, use_ssl=False, timeout=0.3
        )
    )
    capability = registry.create_capability(
        TransportConfig(
            host="dongle.invalid",
            port=8000,
            serial=SERIAL,
            transport_type=TransportType.WIFI_DONGLE,
            dongle_serial="0123456789",
        )
    )
    return _real_shell_coordinator(capability)


@pytest.mark.asyncio
async def test_strays_do_not_fail_or_repeat_a_write(monkeypatch):
    dongle = _StrayDongle(0, strays={n: [STRAY] for n in range(4)})
    observation = PVInputModeObservation()

    assert await _write(_dongle_coordinator(dongle, monkeypatch), 4, observation)

    assert (observation.before, observation.after) == (0, 4)
    assert dongle.requests == [3, 3, 6, 3]  # H19, H20, write, H20
    assert dongle.connections == 1


@pytest.mark.asyncio
async def test_late_reply_does_not_authorize_a_write(monkeypatch):
    """The first H20 read's 0 arrives only after the register has changed to 512."""
    dongle = _StrayDongle(0, strays={1: [STRAY]}, late=[1])
    coordinator = _dongle_coordinator(dongle, monkeypatch)
    renewed = dongle.open

    async def _change_then_open(*args, **kwargs):
        if dongle.connections:
            dongle.value = 512
        return await renewed(*args, **kwargs)

    monkeypatch.setattr(DongleTransport, "_open_connection", _change_then_open)
    with pytest.raises(HomeAssistantError, match="512"):
        await _write(coordinator, 4, PVInputModeObservation())

    assert 6 not in dongle.requests


@pytest.mark.asyncio
async def test_late_reply_does_not_confirm_the_next_write(monkeypatch):
    """The first call's readback (4) stays due; the second write is undone."""
    dongle = _StrayDongle(0, strays={3: [STRAY], 4: [STRAY]}, late=[3, 4])
    coordinator = _dongle_coordinator(dongle, monkeypatch)
    first, second = PVInputModeObservation(), PVInputModeObservation()
    await _write(coordinator, 4, first)
    assert first.after is None

    dongle.on_write = lambda: setattr(dongle, "value", 0)
    await _write(coordinator, 4, second)

    assert second.after == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "strays",
    [
        pytest.param([], id="silence"),
        pytest.param([STRAY], id="stray"),
        pytest.param([_dongle_frame(6, 4, register=21)], id="ack-for-another-register"),
        pytest.param([_dongle_frame(6, 3)], id="ack-for-another-value"),
    ],
)
async def test_unconfirmed_write_sends_one_write_frame(monkeypatch, strays):
    """Counted on the wire, through the real bus owner and dongle transport."""
    dongle = _StrayDongle(0, strays={2: strays}, mute=[2])
    observation = PVInputModeObservation()

    with pytest.raises(HomeAssistantError, match="may or may not have changed"):
        await _write(_dongle_coordinator(dongle, monkeypatch), 4, observation)

    assert dongle.requests.count(6) == 1
    assert observation.dispatched and not observation.written
