"""Regression tests for #734: failed parameter loads must not drive polling.

A cloud parameter read refused with ``apiBlocked`` left the inverter without
parameters.  The missing-parameter loader then requested a coordinator refresh
anyway, and that refresh re-scheduled the loader, so Home Assistant's 10 s
request-refresh cooldown became the cloud polling rate (~51k requests/day)
instead of the configured interval.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from pylxpweb.exceptions import LuxpowerAPIError
from pytest_homeassistant.common import MockConfigEntry

import custom_components.eg4_web_monitor.coordinator_mixins as mixins_module
from custom_components.eg4_web_monitor.const import (
    CONF_CONNECTION_TYPE,
    CONF_DST_SYNC,
    CONF_LIBRARY_DEBUG,
    CONF_PLANT_ID,
    CONNECTION_TYPE_HTTP,
    DOMAIN,
)
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from tests.conftest import make_real_inverter

SERIAL = "1234567890"
OTHER_SERIAL = "1234A56789"
BLOCKED = "API error (HTTP 200): apiBlocked"
PARAMETER_READ = "/WManage/web/maintain/remoteRead/read"


class _Clock:
    """Controllable ``time.monotonic`` starting small, as on a fresh CI host."""

    def __init__(self) -> None:
        self.now = 5.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    fake = _Clock()
    with patch.object(mixins_module.time, "monotonic", fake):
        yield fake


def _http_entry(entry_id: str) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="EG4 - Issue 734",
        data={
            CONF_USERNAME: "test",
            CONF_PASSWORD: "test",
            CONF_CONNECTION_TYPE: CONNECTION_TYPE_HTTP,
            CONF_PLANT_ID: "12345",
            CONF_DST_SYNC: False,
            CONF_LIBRARY_DEBUG: False,
        },
        entry_id=entry_id,
    )


def _coordinator(hass, entry_id: str, client: Any, *serials: str):
    entry = _http_entry(entry_id)
    entry.add_to_hass(hass)
    coordinator = EG4DataUpdateCoordinator(hass, entry)
    coordinator._inverter_cache = {
        serial: make_real_inverter(serial, client=client) for serial in serials
    }
    coordinator.data = {
        "devices": {serial: {"type": "inverter"} for serial in serials},
        "parameters": {},
    }
    coordinator.async_request_refresh = AsyncMock()
    return coordinator


def _blocked_client() -> MagicMock:
    client = MagicMock()
    client.api.control.read_parameters = AsyncMock(
        side_effect=LuxpowerAPIError(BLOCKED)
    )
    return client


async def _run_cycle(coordinator, *serials: str):
    """One poll's worth: schedule the loader for every serial still missing."""
    task = coordinator._schedule_missing_parameter_refresh(
        list(serials), {"parameters": {}}
    )
    if task is not None:
        await task
    return task


async def test_failed_load_does_not_request_a_refresh(hass, clock):
    """The self-sustaining 10 s loop: a failed load must not re-poll."""
    client = _blocked_client()
    coordinator = _coordinator(hass, "issue734_no_refresh", client, SERIAL)

    assert await _run_cycle(coordinator, SERIAL) is not None

    coordinator.async_request_refresh.assert_not_awaited()
    assert SERIAL not in coordinator.data["parameters"]


async def test_successful_load_still_requests_a_refresh(hass, clock):
    """#653: controls appear as soon as a late parameter read lands."""
    client = MagicMock()
    client.api.control.read_parameters = AsyncMock(
        return_value=SimpleNamespace(parameters={"HOLD_AC_CHARGE_SOC_LIMIT": 90})
    )
    coordinator = _coordinator(hass, "issue734_success", client, SERIAL)
    processed: dict[str, Any] = {"parameters": {}}

    task = coordinator._schedule_missing_parameter_refresh([SERIAL], processed)
    assert task is not None
    await task

    coordinator.async_request_refresh.assert_awaited_once()
    assert coordinator.data["parameters"][SERIAL]["HOLD_AC_CHARGE_SOC_LIMIT"] == 90
    assert processed["parameters"][SERIAL] is coordinator.data["parameters"][SERIAL]
    assert SERIAL not in coordinator._missing_parameter_backoff


async def test_failed_inverter_backs_off_up_to_the_parameter_interval(hass, clock):
    """Repeated polls within the delay are free; the delay doubles to a cap."""
    client = MagicMock()
    client.api.control.read_parameters = AsyncMock(
        side_effect=LuxpowerAPIError("API error (HTTP 200): DATAFRAME_TIMEOUT")
    )
    coordinator = _coordinator(hass, "issue734_backoff", client, SERIAL)
    cap = coordinator._parameter_refresh_interval.total_seconds()

    observed_delays: list[float] = []
    for _ in range(8):
        assert await _run_cycle(coordinator, SERIAL) is not None
        reads = client.api.control.read_parameters.await_count
        _, due = coordinator._missing_parameter_backoff[SERIAL]
        observed_delays.append(due - clock.now)

        # Polls at the old 10 s cadence until just before the deadline cost
        # no cloud reads at all.
        while clock.now + 10 < due:
            clock.now += 10
            assert await _run_cycle(coordinator, SERIAL) is None
        assert client.api.control.read_parameters.await_count == reads
        clock.now = due

    assert observed_delays == [120, 240, 480, 960, 1920, cap, cap, cap]
    coordinator.async_request_refresh.assert_not_awaited()


async def test_backoff_is_per_inverter(hass, clock):
    """A failing inverter does not delay a sibling's first parameter load."""
    client = MagicMock()
    coordinator = _coordinator(hass, "issue734_per_inverter", client, SERIAL)
    coordinator._missing_parameter_backoff[SERIAL] = (1, clock.now + 120)
    loader = AsyncMock()
    coordinator._refresh_missing_parameters = loader

    await _run_cycle(coordinator, SERIAL, OTHER_SERIAL)

    loader.assert_awaited_once()
    assert loader.await_args.args[0] == [OTHER_SERIAL]


async def test_api_blocked_through_request_boundary_warns_once(hass, clock, caplog):
    """apiBlocked is seen at the request boundary even though pylxpweb swallows it."""
    from custom_components.eg4_web_monitor.cloud_requests import CloudRequestLimiter

    raw_request = AsyncMock(side_effect=LuxpowerAPIError(BLOCKED))
    limiter = CloudRequestLimiter(raw_request, limit=3)

    async def _read_parameters(*_args: Any) -> Any:
        return await limiter.request("POST", PARAMETER_READ)

    client = MagicMock()
    client.api.control.read_parameters = AsyncMock(side_effect=_read_parameters)
    coordinator = _coordinator(hass, "issue734_blocked", client, SERIAL, OTHER_SERIAL)

    with caplog.at_level(logging.DEBUG, logger=mixins_module.__name__):
        for _ in range(4):
            await _run_cycle(coordinator, SERIAL, OTHER_SERIAL)
            assert coordinator._parameter_reads_blocked is not None
            # While blocked neither parameter path may touch the cloud.
            assert coordinator._should_refresh_parameters() is False
            assert await _run_cycle(coordinator, SERIAL, OTHER_SERIAL) is None
            clock.now = coordinator._parameter_reads_blocked[1]

    warnings = [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING and record.name == mixins_module.__name__
    ]
    assert len(warnings) == 1
    assert "apiBlocked" in warnings[0].getMessage()
    # Two inverters refused in the same attempt count as one blocked attempt.
    assert coordinator._parameter_reads_blocked[0] == 4
    coordinator.async_request_refresh.assert_not_awaited()


async def test_successful_read_clears_the_blocked_state(hass, clock):
    """Recovery: a complete read ends the blocked state and refreshes once."""
    client = MagicMock()
    client.api.control.read_parameters = AsyncMock(
        return_value=SimpleNamespace(parameters={"HOLD_AC_CHARGE_SOC_LIMIT": 90})
    )
    coordinator = _coordinator(hass, "issue734_recover", client, SERIAL)
    coordinator._parameter_reads_blocked = (3, clock.now - 1)
    coordinator._missing_parameter_backoff[SERIAL] = (3, clock.now - 1)

    assert await _run_cycle(coordinator, SERIAL) is not None

    assert coordinator._parameter_reads_blocked is None
    assert SERIAL not in coordinator._missing_parameter_backoff
    coordinator.async_request_refresh.assert_awaited_once()


async def test_blocked_detection_outside_a_scope_is_inert():
    """Requests outside an observation scope behave exactly as before."""
    from custom_components.eg4_web_monitor.cloud_requests import (
        CloudRequestLimiter,
        observe_api_blocked,
    )

    limiter = CloudRequestLimiter(
        AsyncMock(side_effect=LuxpowerAPIError(BLOCKED)), limit=1
    )
    with pytest.raises(LuxpowerAPIError):
        await limiter.request("POST", PARAMETER_READ)

    with observe_api_blocked() as observation:
        with pytest.raises(LuxpowerAPIError):
            await limiter.request("POST", PARAMETER_READ)
    assert observation.blocked is True

    other = CloudRequestLimiter(
        AsyncMock(side_effect=LuxpowerAPIError("API error (HTTP 200): BUSY")),
        limit=1,
    )
    with observe_api_blocked() as observation:
        with pytest.raises(LuxpowerAPIError):
            await other.request("POST", PARAMETER_READ)
    assert observation.blocked is False


def test_blocked_detection_prefers_a_dedicated_exception_type(monkeypatch):
    """A future pylxpweb ``LuxpowerAPIBlockedError`` is recognized by type."""
    import pylxpweb.exceptions as pylxpweb_exceptions

    from custom_components.eg4_web_monitor.cloud_requests import is_api_blocked_error

    class _Blocked(LuxpowerAPIError):
        pass

    monkeypatch.setattr(
        pylxpweb_exceptions, "LuxpowerAPIBlockedError", _Blocked, raising=False
    )
    assert is_api_blocked_error(_Blocked("refused"))
    assert is_api_blocked_error(LuxpowerAPIError(BLOCKED))
    assert not is_api_blocked_error(LuxpowerAPIError("API error: BUSY"))
    assert not is_api_blocked_error(RuntimeError(BLOCKED))
