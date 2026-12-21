"""Same-lease verified PV input mode write (#798).

``write_pv_input_mode_verified`` must read register 20 on the bus lease it
writes on, refuse over an unrecognized word, write only the requested mode,
and read back on that lease without letting a readback failure fail the
acknowledged write (which would trigger a second write via the cloud).
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.utils import PVInputModeObservation

SERIAL = "1234567890"


class _FakeTransport:
    """Register-20 double: reads come from a queue, writes are recorded."""

    def __init__(self, reads, *, ack=True, readback_error=None):
        self._reads = list(reads)
        self.ack = ack
        self.readback_error = readback_error
        self.writes: list[dict[int, int]] = []

    async def read_parameters(self, start, count):
        assert (start, count) == (20, 1)
        if self.writes and self.readback_error is not None:
            raise self.readback_error
        return {20: self._reads.pop(0)}

    async def write_parameters(self, values):
        self.writes.append(dict(values))
        return self.ack


def _coordinator(transport) -> MagicMock:
    """Run the real write callback inside a shell that mirrors the real one:
    the callback runs under the lease and any error is re-raised as
    HomeAssistantError."""
    coordinator = MagicMock()

    async def _shell(**kwargs):
        try:
            await kwargs["write"](transport)
        except Exception as err:
            raise HomeAssistantError(kwargs["translated_error"](err)) from err
        return True

    coordinator._write_with_local_transport = AsyncMock(side_effect=_shell)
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
