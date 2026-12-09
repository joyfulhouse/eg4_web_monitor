"""Regression tests for #734: failed parameter reads must not drive polling.

A cloud parameter read refused with ``apiBlocked`` left the inverter without
parameters.  The missing-parameter loader then requested a coordinator refresh
anyway, and that refresh re-scheduled the loader, so Home Assistant's 10 s
request-refresh cooldown became the cloud polling rate (~51k requests/day)
instead of the configured interval.

The review round added: both automatic parameter paths share one per-inverter
backoff, a refusal is tracked per inverter and cleared only by that inverter's
own successful cloud read, and a cloud backoff never holds back a read that
will now go to a recovered local transport.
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
FLOOR = 120.0
CAP = 3600.0  # default parameter refresh interval
# Expected cloud backoff after the n-th consecutive failure.
SCHEDULE = [120.0, 240.0, 480.0, 960.0, 1920.0, CAP, CAP, CAP]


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


def _coordinator(hass, entry_id: str, clients: dict[str, Any]):
    """HTTP coordinator with one real pylxpweb inverter per ``clients`` entry."""
    entry = _http_entry(entry_id)
    entry.add_to_hass(hass)
    coordinator = EG4DataUpdateCoordinator(hass, entry)
    coordinator._inverter_cache = {
        serial: make_real_inverter(serial, client=client)
        for serial, client in clients.items()
    }
    coordinator.data = {
        "devices": {serial: {"type": "inverter"} for serial in clients},
        "parameters": {},
    }
    coordinator.async_request_refresh = AsyncMock()
    return coordinator


def _client(read_parameters: Any) -> MagicMock:
    client = MagicMock()
    client.api.control.read_parameters = AsyncMock(side_effect=read_parameters)
    return client


def _ok_read(*_args: Any) -> Any:
    return SimpleNamespace(parameters={"HOLD_AC_CHARGE_SOC_LIMIT": 90})


def _limited_client(limiter: Any, reply: Any) -> MagicMock:
    """A client whose parameter reads pass through a real request limiter."""

    async def _read(*_args: Any) -> Any:
        await limiter.request("POST", PARAMETER_READ)
        return reply

    return _client(_read)


def _blocking_limiter() -> Any:
    from custom_components.eg4_web_monitor.cloud_requests import CloudRequestLimiter

    return CloudRequestLimiter(
        AsyncMock(side_effect=LuxpowerAPIError(BLOCKED)), limit=3
    )


def _ok_limiter() -> Any:
    from custom_components.eg4_web_monitor.cloud_requests import CloudRequestLimiter

    return CloudRequestLimiter(AsyncMock(return_value={"success": True}), limit=3)


def _attach_local_transport(inverter: Any, *, link_down: bool) -> AsyncMock:
    """Give a real inverter a HYBRID-style local transport."""
    transport = MagicMock()
    transport.read_named_parameters = AsyncMock(
        return_value={"HOLD_AC_CHARGE_SOC_LIMIT": 95}
    )
    inverter._local_transport = transport
    inverter._transport_consecutive_failures = 99 if link_down else 0
    return transport.read_named_parameters


async def _run_cycle(coordinator, *serials: str):
    """One poll's worth: schedule the loader for every serial still missing."""
    task = coordinator._schedule_missing_parameter_refresh(
        list(serials), {"parameters": {}}
    )
    if task is not None:
        await task
    return task


def _warnings(caplog) -> list[logging.LogRecord]:
    return [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING and record.name == mixins_module.__name__
    ]


# --- the original loop ------------------------------------------------------


async def test_failed_load_does_not_request_a_refresh(hass, clock):
    """The self-sustaining 10 s loop: a failed load must not re-poll."""
    client = _client(LuxpowerAPIError(BLOCKED))
    coordinator = _coordinator(hass, "issue734_no_refresh", {SERIAL: client})

    assert await _run_cycle(coordinator, SERIAL) is not None

    coordinator.async_request_refresh.assert_not_awaited()
    assert SERIAL not in coordinator.data["parameters"]


async def test_successful_load_still_requests_a_refresh(hass, clock):
    """#653: controls appear as soon as a late parameter read lands."""
    coordinator = _coordinator(hass, "issue734_success", {SERIAL: _client(_ok_read)})
    processed: dict[str, Any] = {"parameters": {}}

    task = coordinator._schedule_missing_parameter_refresh([SERIAL], processed)
    assert task is not None
    await task

    coordinator.async_request_refresh.assert_awaited_once()
    assert coordinator.data["parameters"][SERIAL]["HOLD_AC_CHARGE_SOC_LIMIT"] == 90
    assert processed["parameters"][SERIAL] is coordinator.data["parameters"][SERIAL]
    assert SERIAL not in coordinator._parameter_backoff


async def test_failed_inverter_backs_off_up_to_the_parameter_interval(hass, clock):
    """Repeated polls within the delay are free; the delay doubles to a cap."""
    client = _client(LuxpowerAPIError("API error (HTTP 200): DATAFRAME_TIMEOUT"))
    coordinator = _coordinator(hass, "issue734_backoff", {SERIAL: client})
    cap = coordinator._parameter_refresh_interval.total_seconds()
    reads = client.api.control.read_parameters

    observed_delays: list[float] = []
    for _ in range(8):
        assert await _run_cycle(coordinator, SERIAL) is not None
        count = reads.await_count
        due = coordinator._parameter_backoff[SERIAL].cloud.next_due
        observed_delays.append(due - clock.now)

        # Polls at the old 10 s cadence until just before the deadline cost
        # no cloud reads at all.
        while clock.now + 10 < due:
            clock.now += 10
            assert await _run_cycle(coordinator, SERIAL) is None
        assert reads.await_count == count
        clock.now = due

    assert observed_delays == [120, 240, 480, 960, 1920, cap, cap, cap]
    coordinator.async_request_refresh.assert_not_awaited()


async def test_backoff_is_per_inverter(hass, clock):
    """A failing inverter does not delay a sibling's first parameter load."""
    coordinator = _coordinator(
        hass, "issue734_per_inverter", {SERIAL: MagicMock(), OTHER_SERIAL: MagicMock()}
    )
    coordinator._note_background_parameter_result(SERIAL, ok=False, cloud=True)
    loader = AsyncMock()
    coordinator._refresh_missing_parameters = loader

    await _run_cycle(coordinator, SERIAL, OTHER_SERIAL)

    loader.assert_awaited_once()
    assert loader.await_args.args[0] == [OTHER_SERIAL]


# --- review finding: the periodic refresh shares the backoff ---------------


async def test_periodic_refresh_honors_the_per_inverter_backoff(hass, clock):
    """The hourly path must not re-read an inverter inside its backoff."""
    client = _client(LuxpowerAPIError("API error (HTTP 200): DATAFRAME_TIMEOUT"))
    coordinator = _coordinator(hass, "issue734_hourly", {SERIAL: client})
    reads = client.api.control.read_parameters

    # Reach the cap through the missing-parameter loader.
    for delay in SCHEDULE[:7]:
        assert await _run_cycle(coordinator, SERIAL) is not None
        clock.now += delay
    clock.now -= CAP  # back to just after the seventh attempt
    count = reads.await_count
    assert count == 21

    # The incomplete flag keeps the periodic refresh due on its 2-minute
    # floor; every one of these passes inside the cap must read nothing.
    for _ in range(int(CAP // FLOOR) - 1):
        clock.now += FLOOR
        coordinator._last_parameter_attempt = None
        assert coordinator._should_refresh_parameters() is True
        await coordinator._hourly_parameter_refresh()
    assert reads.await_count == count

    # Once its own delay elapses the periodic path retries it, and that
    # failure feeds the same backoff.
    clock.now += FLOOR
    coordinator._last_parameter_attempt = None
    await coordinator._hourly_parameter_refresh()
    assert reads.await_count == count + 3
    assert coordinator._parameter_backoff[SERIAL].cloud.failures == 8
    assert coordinator._parameter_backoff[SERIAL].cloud.next_due - clock.now == CAP


async def test_periodic_refresh_still_reads_healthy_siblings(hass, clock):
    """Backoff of one inverter leaves a healthy sibling on the normal path."""
    failing = _client(LuxpowerAPIError("API error (HTTP 200): DATAFRAME_TIMEOUT"))
    healthy = _client(_ok_read)
    coordinator = _coordinator(
        hass, "issue734_hourly_sibling", {SERIAL: failing, OTHER_SERIAL: healthy}
    )
    coordinator._note_background_parameter_result(SERIAL, ok=False, cloud=True)

    await coordinator._hourly_parameter_refresh()

    failing.api.control.read_parameters.assert_not_awaited()
    assert healthy.api.control.read_parameters.await_count == 3
    assert coordinator.data["parameters"][OTHER_SERIAL]
    assert OTHER_SERIAL not in coordinator._parameter_backoff


async def test_explicit_refresh_ignores_the_backoff(hass, clock):
    """Manual and post-write reads stay allowed inside a backoff."""
    client = _client(_ok_read)
    coordinator = _coordinator(hass, "issue734_explicit", {SERIAL: client})
    coordinator._note_background_parameter_result(SERIAL, ok=False, cloud=True)

    assert await coordinator.async_refresh_device_parameters(SERIAL) is True
    assert client.api.control.read_parameters.await_count == 3


# --- apiBlocked: detection and warn-once -----------------------------------


async def test_api_blocked_through_request_boundary_warns_once(hass, clock, caplog):
    """apiBlocked is seen at the request boundary although pylxpweb swallows it."""
    limiter = _blocking_limiter()
    coordinator = _coordinator(
        hass,
        "issue734_blocked",
        {
            SERIAL: _limited_client(limiter, None),
            OTHER_SERIAL: _limited_client(limiter, None),
        },
    )

    with caplog.at_level(logging.DEBUG, logger=mixins_module.__name__):
        for _ in range(4):
            await _run_cycle(coordinator, SERIAL, OTHER_SERIAL)
            assert coordinator._parameter_reads_blocked == {SERIAL, OTHER_SERIAL}
            # Inside the backoff neither inverter is retried.
            assert await _run_cycle(coordinator, SERIAL, OTHER_SERIAL) is None
            clock.now = coordinator._parameter_backoff[SERIAL].cloud.next_due

    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert "apiBlocked" in warnings[0].getMessage()
    assert coordinator._parameter_backoff[SERIAL].cloud.failures == 4
    assert coordinator._parameter_backoff[OTHER_SERIAL].cloud.failures == 4
    coordinator.async_request_refresh.assert_not_awaited()


async def test_own_cloud_success_clears_the_refusal(hass, clock, caplog):
    """Recovery: the inverter's own complete cloud read ends its refusal."""
    coordinator = _coordinator(
        hass, "issue734_recover", {SERIAL: _limited_client(_ok_limiter(), _ok_read())}
    )
    coordinator._parameter_reads_blocked.add(SERIAL)
    coordinator._note_background_parameter_result(SERIAL, ok=False, cloud=True)
    clock.now = coordinator._parameter_backoff[SERIAL].cloud.next_due

    with caplog.at_level(logging.INFO, logger=mixins_module.__name__):
        assert await _run_cycle(coordinator, SERIAL) is not None

    assert coordinator._parameter_reads_blocked == set()
    assert SERIAL not in coordinator._parameter_backoff
    assert any("resumed" in r.getMessage() for r in caplog.records)
    coordinator.async_request_refresh.assert_awaited_once()


# --- review finding: a sibling's success must not erase a refusal ----------


async def test_sibling_cloud_success_keeps_the_refusal_and_backoff(hass, clock, caplog):
    """A refused-and-succeeded batch: the sibling must not reset the refusal."""
    blocked = _limited_client(_blocking_limiter(), None)
    coordinator = _coordinator(
        hass,
        "issue734_sibling",
        {
            SERIAL: blocked,
            OTHER_SERIAL: _limited_client(_ok_limiter(), _ok_read()),
        },
    )

    with caplog.at_level(logging.DEBUG, logger=mixins_module.__name__):
        for delay in SCHEDULE[:4]:
            coordinator._last_parameter_attempt = None
            await coordinator._hourly_parameter_refresh()
            clock.now += delay
        # Between those attempts the refused inverter is never re-read.
        coordinator._last_parameter_attempt = None
        clock.now -= 1
        await coordinator._hourly_parameter_refresh()

    assert blocked.api.control.read_parameters.await_count == 12
    assert len(_warnings(caplog)) == 1
    assert coordinator._parameter_reads_blocked == {SERIAL}
    assert coordinator._parameter_backoff[SERIAL].cloud.failures == 4
    assert OTHER_SERIAL not in coordinator._parameter_backoff


async def test_local_success_does_not_clear_a_cloud_refusal(hass, clock):
    """A purely local read is no evidence that cloud access recovered."""
    client = _limited_client(_blocking_limiter(), None)
    coordinator = _coordinator(hass, "issue734_local_ok", {SERIAL: client})
    coordinator._parameter_reads_blocked.add(SERIAL)
    local_reads = _attach_local_transport(
        coordinator.get_inverter_object(SERIAL), link_down=False
    )

    assert await coordinator._refresh_device_parameters(SERIAL) is True

    assert local_reads.await_count == 2
    client.api.control.read_parameters.assert_not_awaited()
    assert coordinator._parameter_reads_blocked == {SERIAL}


# --- review finding: cloud backoff must not hold a recovered local read ----


async def test_recovered_local_link_is_not_held_by_the_cloud_backoff(hass, clock):
    """HYBRID: cloud refusals while the link was down; the link then recovers."""
    client = _limited_client(_blocking_limiter(), None)
    coordinator = _coordinator(hass, "issue734_hybrid", {SERIAL: client})
    inverter = coordinator.get_inverter_object(SERIAL)
    local_reads = _attach_local_transport(inverter, link_down=True)

    for delay in SCHEDULE[:5]:
        coordinator._last_parameter_attempt = None
        await coordinator._hourly_parameter_refresh()
        clock.now += delay
    cloud_reads = client.api.control.read_parameters.await_count
    assert cloud_reads == 15
    local_reads.assert_not_awaited()
    clock.now -= SCHEDULE[4]  # just after the fifth refused attempt

    # The link recovers; the next read is local and costs no cloud request.
    inverter._transport_consecutive_failures = 0
    clock.now += FLOOR
    coordinator._last_parameter_attempt = None
    assert coordinator._should_refresh_parameters() is True
    await coordinator._hourly_parameter_refresh()

    assert local_reads.await_count == 2
    assert client.api.control.read_parameters.await_count == cloud_reads
    assert coordinator.data["parameters"][SERIAL]["HOLD_AC_CHARGE_SOC_LIMIT"] == 95
    # The local success clears only the local leg; cloud history is kept.
    record = coordinator._parameter_backoff[SERIAL]
    assert record.local is None
    assert record.cloud is not None and record.cloud.failures == 5


async def test_local_failures_keep_the_flat_retry_floor(hass, clock):
    """#282: a failing local read retries on the 2-minute floor, no doubling."""
    coordinator = _coordinator(hass, "issue734_local_floor", {SERIAL: MagicMock()})
    _attach_local_transport(coordinator.get_inverter_object(SERIAL), link_down=False)

    for _ in range(4):
        coordinator._note_background_parameter_result(SERIAL, ok=False, cloud=False)
        entry = coordinator._parameter_backoff[SERIAL].local
        assert entry.next_due - clock.now == FLOOR
        assert coordinator._background_parameter_read_due(SERIAL) is False
        clock.now += FLOOR
        assert coordinator._background_parameter_read_due(SERIAL) is True


# --- review round 2: per-leg history and parameter-only evidence ----------


async def test_flapping_local_link_keeps_the_cloud_backoff(hass, clock):
    """Failed local reads between link flaps must not reset a cloud backoff."""
    client = _limited_client(_blocking_limiter(), None)
    coordinator = _coordinator(hass, "issue734_flap", {SERIAL: client})
    inverter = coordinator.get_inverter_object(SERIAL)
    local_reads = _attach_local_transport(inverter, link_down=True)
    local_reads.side_effect = OSError("dongle timeout")

    # Establish the capped cloud backoff while the link is down.
    for delay in SCHEDULE[:7]:
        coordinator._last_parameter_attempt = None
        await coordinator._hourly_parameter_refresh()
        clock.now += delay
    clock.now -= CAP  # just after the seventh refused cloud attempt
    cloud_reads = client.api.control.read_parameters.await_count
    assert cloud_reads == 21

    # 32 minutes of flapping: the link comes up (local parameter reads fail),
    # then drops again, every two minutes.
    for step in range(16):
        clock.now += FLOOR
        inverter._transport_consecutive_failures = 0 if step % 2 == 0 else 99
        coordinator._last_parameter_attempt = None
        await coordinator._hourly_parameter_refresh()

    assert client.api.control.read_parameters.await_count == cloud_reads
    assert local_reads.await_count > 0
    record = coordinator._parameter_backoff[SERIAL]
    assert record.cloud is not None and record.cloud.failures == 7
    assert record.local is not None


async def test_cloud_runtime_success_does_not_clear_a_parameter_refusal(
    hass, clock, caplog
):
    """Refresh Data: a cloud runtime success is no parameter recovery."""
    limiter = _ok_limiter()
    coordinator = _coordinator(hass, "issue734_runtime_ok", {SERIAL: MagicMock()})
    inverter = coordinator.get_inverter_object(SERIAL)
    coordinator._parameter_reads_blocked.add(SERIAL)

    async def _refresh(**_kwargs: Any) -> None:
        # Supplemental cloud runtime succeeds; parameters come from local.
        await limiter.request("POST", "/WManage/api/inverter/getInverterRuntime")
        inverter.parameters = {"HOLD_AC_CHARGE_SOC_LIMIT": 95}
        inverter.parameters_complete = True

    inverter.refresh = AsyncMock(side_effect=_refresh)

    with caplog.at_level(logging.INFO, logger=mixins_module.__name__):
        assert (
            await coordinator._refresh_device_parameters(
                SERIAL, include_runtime_data=True
            )
            is True
        )

    assert coordinator._parameter_reads_blocked == {SERIAL}
    assert not any("resumed" in r.getMessage() for r in caplog.records)


async def test_refused_runtime_request_is_not_a_parameter_refusal(hass, clock, caplog):
    """Refresh Data: an apiBlocked runtime request does not mark parameters."""
    limiter = _blocking_limiter()
    coordinator = _coordinator(hass, "issue734_runtime_blocked", {SERIAL: MagicMock()})
    inverter = coordinator.get_inverter_object(SERIAL)

    async def _refresh(**_kwargs: Any) -> None:
        with pytest.raises(LuxpowerAPIError):
            await limiter.request("POST", "/WManage/api/inverter/getInverterRuntime")
        inverter.parameters = {"HOLD_AC_CHARGE_SOC_LIMIT": 95}
        inverter.parameters_complete = True

    inverter.refresh = AsyncMock(side_effect=_refresh)

    with caplog.at_level(logging.DEBUG, logger=mixins_module.__name__):
        await coordinator._refresh_device_parameters(SERIAL, include_runtime_data=True)

    assert _warnings(caplog) == []
    assert coordinator._parameter_reads_blocked == set()


# --- detector unit behaviour -----------------------------------------------


async def test_blocked_detection_outside_a_scope_is_inert():
    """Requests outside an observation scope behave exactly as before."""
    from custom_components.eg4_web_monitor.cloud_requests import observe_api_blocked

    limiter = _blocking_limiter()
    with pytest.raises(LuxpowerAPIError):
        await limiter.request("POST", PARAMETER_READ)

    with observe_api_blocked() as observation:
        with pytest.raises(LuxpowerAPIError):
            await limiter.request("POST", PARAMETER_READ)
    assert observation.blocked is True
    assert observation.parameter_successes == 0

    with observe_api_blocked() as observation:
        await _ok_limiter().request("POST", PARAMETER_READ)
    assert observation.blocked is False
    assert observation.parameter_successes == 1

    from custom_components.eg4_web_monitor.cloud_requests import CloudRequestLimiter

    busy = CloudRequestLimiter(
        AsyncMock(side_effect=LuxpowerAPIError("API error (HTTP 200): BUSY")),
        limit=1,
    )
    with observe_api_blocked() as observation:
        with pytest.raises(LuxpowerAPIError):
            await busy.request("POST", PARAMETER_READ)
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
