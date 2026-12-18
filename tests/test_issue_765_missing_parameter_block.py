"""Regression tests for #765: a missing parameter block must not read as OFF.

After a Home Assistant restart into 3.5.2-beta.4, one 18kPV of a HYBRID pair
came up without its parameter block. The EPS switch showed OFF because its
fallback was ``bool(params.get("FUNC_EPS_EN", False))``. Other parameter-backed
controls were unknown until a manual device refresh, which returned both EPS
flags as explicitly True. No command was needed to correct the display.

Two halves:

* Entities: absent evidence reads as unknown, a real False is preserved, and
  sibling controls with the same default-to-a-state fallback (unflagged
  working-mode switches, the Operating Mode select) behave the same way.
* Coordinator: a block that is missing or was only partially read on one
  inverter gets a bounded, read-only, targeted retry before the periodic
  parameter refresh. Healthy peers are not re-read.
"""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

import custom_components.eg4_web_monitor.coordinator_mixins as mixins_module
import custom_components.eg4_web_monitor.parallel_firmware as parallel_firmware
from custom_components.eg4_web_monitor.const import (
    CONF_CONNECTION_TYPE,
    CONF_DST_SYNC,
    CONF_LIBRARY_DEBUG,
    CONF_PLANT_ID,
    CONNECTION_TYPE_HTTP,
    DOMAIN,
    PARAM_FUNC_EPS_EN,
    WORKING_MODES,
)
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.select import EG4OperatingModeSelect
from custom_components.eg4_web_monitor.switch import (
    EG4BatteryBackupSwitch,
    EG4WorkingModeSwitch,
)
from tests.conftest import make_real_inverter, wire_coordinator_write_helpers

SERIAL = "1234567890"  # healthy peer
PEER = "1234A56789"  # the inverter whose block went missing
FLOOR = 120.0  # _PARAMETER_RETRY_INTERVAL, local leg

# Synthetic register-range replies (names only; values are not hardware data).
RANGE_0_124 = {
    PARAM_FUNC_EPS_EN: True,
    "FUNC_AC_CHARGE": False,
    "FUNC_SET_TO_STANDBY": True,
    "HOLD_AC_CHARGE_SOC_LIMIT": 90,
}
RANGE_125_249 = {"HOLD_SYSTEM_CHARGE_SOC_LIMIT": 100}


# ── Entity helpers ───────────────────────────────────────────────────


def _entity_coordinator(
    *,
    parameters: dict[str, Any] | None,
    device_extra: dict[str, Any] | None = None,
    refresh_ok: bool = True,
) -> MagicMock:
    """A mock coordinator; ``parameters=None`` means no block for the serial."""
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.has_http_api = MagicMock(return_value=True)
    coordinator.has_local_transport = MagicMock(return_value=True)
    coordinator.is_local_only = MagicMock(return_value=False)
    coordinator.is_transport_link_down = MagicMock(return_value=False)
    coordinator.params_are_local_raw = MagicMock(return_value=False)
    coordinator.async_add_listener = MagicMock(return_value=lambda: None)
    coordinator.async_request_refresh = AsyncMock()
    coordinator.async_refresh_device_parameters = AsyncMock(return_value=refresh_ok)
    coordinator.refresh_all_device_parameters = AsyncMock(return_value=refresh_ok)
    coordinator.write_named_parameter = AsyncMock()
    coordinator.get_device_info = MagicMock(return_value=None)
    coordinator.data = {
        "devices": {
            SERIAL: {
                "type": "inverter",
                "model": "18kPV",
                "features": {"inverter_family": "EG4_HYBRID"},
                **(device_extra or {}),
            }
        },
        "parameters": {} if parameters is None else {SERIAL: parameters},
    }
    inverter = MagicMock()
    inverter.refresh = AsyncMock()
    inverter.transport = MagicMock()
    coordinator.get_inverter_object = MagicMock(return_value=inverter)
    wire_coordinator_write_helpers(coordinator)
    return coordinator


def _prep(entity: Any, domain: str) -> Any:
    entity.hass = MagicMock()
    entity.entity_id = f"{domain}.issue_765"
    entity.platform = None
    entity.async_write_ha_state = MagicMock()
    return entity


def _eps(coordinator: MagicMock) -> EG4BatteryBackupSwitch:
    return _prep(EG4BatteryBackupSwitch(coordinator, SERIAL), "switch")


def _unflagged_mode_keys() -> list[str]:
    keys = [
        key
        for key, mode in WORKING_MODES.items()
        if not mode.get("requires_known_state")
    ]
    # An empty list would make the loops below assert nothing.
    assert "ac_charge_mode" in keys
    return keys


# ── EPS switch ───────────────────────────────────────────────────────


class TestEpsSwitchState:
    """The reported fallback: absence is unknown, False stays False."""

    @pytest.mark.parametrize(
        "parameters",
        [None, {}, {"HOLD_SYSTEM_CHARGE_SOC_LIMIT": 100}, {PARAM_FUNC_EPS_EN: None}],
        ids=["no-block", "empty-block", "partial-block", "explicit-none"],
    )
    def test_missing_flag_and_status_is_unknown(self, parameters):
        switch = _eps(_entity_coordinator(parameters=parameters))

        assert switch.is_on is None
        assert switch.available is True
        # No fabricated evidence in the attributes either.
        assert (switch.extra_state_attributes or {}).get("func_eps_en") is None

    def test_backup_status_without_value_is_still_unknown(self):
        switch = _eps(
            _entity_coordinator(
                parameters=None,
                device_extra={"battery_backup_status": {"enabled": None}},
            )
        )
        assert switch.is_on is None

    @pytest.mark.parametrize("value", [False, 0])
    def test_explicit_false_is_preserved(self, value):
        switch = _eps(_entity_coordinator(parameters={PARAM_FUNC_EPS_EN: value}))
        assert switch.is_on is False

    @pytest.mark.parametrize("value", [True, 1])
    def test_explicit_true(self, value):
        switch = _eps(_entity_coordinator(parameters={PARAM_FUNC_EPS_EN: value}))
        assert switch.is_on is True

    def test_backup_status_false_wins_over_missing_parameters(self):
        switch = _eps(
            _entity_coordinator(
                parameters=None,
                device_extra={"battery_backup_status": {"enabled": False}},
            )
        )
        assert switch.is_on is False

    def test_restart_before_any_data_is_unknown(self):
        """A fresh coordinator (no data at all) never reports a state."""
        coordinator = _entity_coordinator(parameters=None)
        coordinator.data = None
        switch = _eps(coordinator)

        assert switch.is_on is None
        assert switch.available is False

    def test_recovery_publishes_the_read_flag(self):
        """The reporter's sequence: missing at startup, True after a read."""
        coordinator = _entity_coordinator(parameters=None)
        switch = _eps(coordinator)
        assert switch.is_on is None

        coordinator.data["parameters"][SERIAL] = dict(RANGE_0_124)
        switch._handle_coordinator_update()

        assert switch.is_on is True
        assert switch.extra_state_attributes == {"func_eps_en": True}


class TestEpsStaleOptimisticState:
    """A retained write never decays into a fabricated OFF."""

    @pytest.mark.asyncio
    async def test_unconfirmed_write_expires_to_unknown_not_off(self, caplog):
        coordinator = _entity_coordinator(parameters=None, refresh_ok=False)
        switch = _eps(coordinator)

        await switch.async_turn_on()
        # The pre-write snapshot is the honest "unknown", not False.
        assert switch._pre_write_state is None
        assert switch._optimistic_retained is True
        assert switch.is_on is True

        # Still no block: the retained value holds until the TTL ...
        switch._handle_coordinator_update()
        assert switch.is_on is True

        # ... and then reverts to unknown, never to OFF.
        switch._retention_expires = 0.0
        with caplog.at_level("WARNING"):
            switch._handle_coordinator_update()
        assert switch._optimistic_retained is False
        assert switch.is_on is None
        assert "expired without device confirmation" in caplog.text

    @pytest.mark.asyncio
    async def test_late_block_with_explicit_false_ends_retention(self):
        """Fresh device truth (False) is not mistaken for the stale snapshot."""
        coordinator = _entity_coordinator(parameters=None, refresh_ok=False)
        switch = _eps(coordinator)
        await switch.async_turn_on()

        coordinator.data["parameters"][SERIAL] = {PARAM_FUNC_EPS_EN: False}
        switch._handle_coordinator_update()

        assert switch._optimistic_retained is False
        assert switch.is_on is False

    @pytest.mark.asyncio
    async def test_late_block_confirming_the_write_ends_retention(self):
        coordinator = _entity_coordinator(parameters=None, refresh_ok=False)
        switch = _eps(coordinator)
        await switch.async_turn_on()

        coordinator.data["parameters"][SERIAL] = {PARAM_FUNC_EPS_EN: True}
        switch._handle_coordinator_update()

        assert switch._optimistic_retained is False
        assert switch.is_on is True


# ── Sibling audit ────────────────────────────────────────────────────


class TestSiblingControls:
    """Siblings that defaulted absence to a state now report unknown."""

    @pytest.mark.parametrize("mode_key", _unflagged_mode_keys())
    def test_unflagged_working_mode_absent_key_is_unknown(self, mode_key):
        switch = EG4WorkingModeSwitch(
            coordinator=_entity_coordinator(parameters=None),
            serial=SERIAL,
            mode_config=WORKING_MODES[mode_key],
        )
        # Availability is unchanged for unflagged modes; only the state is.
        assert switch.available is True
        assert switch.is_on is None

    def test_working_mode_explicit_values_are_preserved(self):
        for value, expected in ((False, False), (True, True), (0, False), (1, True)):
            switch = EG4WorkingModeSwitch(
                coordinator=_entity_coordinator(parameters={"FUNC_AC_CHARGE": value}),
                serial=SERIAL,
                mode_config=WORKING_MODES["ac_charge_mode"],
            )
            assert switch.is_on is expected, value

    def test_working_mode_present_but_none_is_unknown(self):
        switch = EG4WorkingModeSwitch(
            coordinator=_entity_coordinator(parameters={"FUNC_AC_CHARGE": None}),
            serial=SERIAL,
            mode_config=WORKING_MODES["ac_charge_mode"],
        )
        assert switch.is_on is None

    def test_operating_mode_absent_flag_is_unknown_not_normal(self):
        coordinator = _entity_coordinator(parameters=None)
        select = EG4OperatingModeSelect(
            coordinator, SERIAL, coordinator.data["devices"][SERIAL]
        )
        assert select.current_option is None

    @pytest.mark.parametrize("value,expected", [(True, "Normal"), (False, "Standby")])
    def test_operating_mode_explicit_values(self, value, expected):
        coordinator = _entity_coordinator(parameters={"FUNC_SET_TO_STANDBY": value})
        select = EG4OperatingModeSelect(
            coordinator, SERIAL, coordinator.data["devices"][SERIAL]
        )
        assert select.current_option == expected


def test_firmware_eps_safety_never_reads_the_switch_or_parameter_cache():
    """The parallel firmware guard establishes EPS by explicit readback only.

    Its behavior on an absent flag is covered by ``unknown_eps`` in
    tests/test_parallel_firmware.py; this pins that it stays independent of
    any display state this issue changes.
    """
    source = inspect.getsource(parallel_firmware)
    for forbidden in (
        "battery_backup_status",
        "EG4BatteryBackupSwitch",
        ".is_on",
        '["parameters"]',
        "get_parameter",
    ):
        assert forbidden not in source, forbidden
    assert "read_parameters(self.serial, 21, 1)" in source


# ── Coordinator recovery ─────────────────────────────────────────────


class _Clock:
    """``time.monotonic`` starting small, as on a freshly booted CI host."""

    def __init__(self) -> None:
        self.now = 5.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    fake = _Clock()
    with patch.object(mixins_module.time, "monotonic", fake):
        yield fake


def _local_reader(*, fail_first_range_times: int) -> AsyncMock:
    """A local parameter transport whose 0-124 range fails N times first."""
    failures = {"left": fail_first_range_times}

    async def _read(start: int, _count: int) -> dict[str, Any]:
        if start == 0:
            if failures["left"] > 0:
                failures["left"] -= 1
                raise OSError("dongle timeout")
            return dict(RANGE_0_124)
        return dict(RANGE_125_249)

    return AsyncMock(side_effect=_read)


def _pair(hass, entry_id: str, *, peer_failures: int):
    """A pair with real pylxpweb inverters on HYBRID-style local transports."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="EG4 - Issue 765",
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
    entry.add_to_hass(hass)
    coordinator = EG4DataUpdateCoordinator(hass, entry)
    cloud = MagicMock()
    cloud.api.control.read_parameters = AsyncMock(
        side_effect=AssertionError("no cloud read expected")
    )
    readers: dict[str, AsyncMock] = {}
    coordinator._inverter_cache = {}
    for serial, failures in ((SERIAL, 0), (PEER, peer_failures)):
        inverter = make_real_inverter(serial, "18kPV", client=cloud)
        transport = MagicMock()
        transport.read_named_parameters = _local_reader(fail_first_range_times=failures)
        inverter._local_transport = transport
        inverter._transport_consecutive_failures = 0
        coordinator._inverter_cache[serial] = inverter
        readers[serial] = transport.read_named_parameters
    coordinator.data = {
        "devices": {
            SERIAL: {"type": "inverter"},
            PEER: {"type": "inverter"},
        },
        "parameters": {},
    }
    coordinator.async_request_refresh = AsyncMock()
    return coordinator, readers


async def _poll(coordinator) -> list[str]:
    """What one HTTP/HYBRID poll schedules for the missing-parameter loader."""
    processed = {
        "devices": coordinator.data["devices"],
        "parameters": coordinator.data["parameters"],
    }
    missing, incomplete = coordinator._inverters_needing_parameter_load(processed)
    task = coordinator._schedule_missing_parameter_refresh(
        missing + incomplete, processed
    )
    if task is not None:
        await task
    return sorted(missing + incomplete)


async def test_partial_first_block_on_one_member_recovers_before_the_ttl(hass, clock):
    """The #765 shape: register 0-124 missed on one inverter at startup.

    Before #765 the partial block counted as loaded, and with the periodic
    refresh already stamped it stayed partial until the next periodic
    refresh (default 60 min).
    """
    coordinator, readers = _pair(hass, "issue765_partial", peer_failures=1)
    coordinator._last_parameter_refresh = dt_util.utcnow()  # startup stamp

    assert await _poll(coordinator) == sorted([SERIAL, PEER])
    peer_block = coordinator.data["parameters"][PEER]
    assert PARAM_FUNC_EPS_EN not in peer_block
    assert peer_block["HOLD_SYSTEM_CHARGE_SOC_LIMIT"] == 100
    assert coordinator.data["parameters"][SERIAL][PARAM_FUNC_EPS_EN] is True
    assert coordinator._parameter_backoff[PEER].local.failures == 1
    assert SERIAL not in coordinator._parameter_backoff
    healthy_reads = readers[SERIAL].await_count

    # Inside the backoff window nothing is read at all.
    assert await _poll(coordinator) == [PEER]
    assert readers[PEER].await_count == 2

    # After the floor only the incomplete member is re-read.
    clock.now += FLOOR
    assert await _poll(coordinator) == [PEER]
    assert coordinator.data["parameters"][PEER][PARAM_FUNC_EPS_EN] is True
    assert readers[SERIAL].await_count == healthy_reads
    assert PEER not in coordinator._parameter_backoff

    # Recovered: nothing left to retry, and the periodic stamp was untouched.
    assert await _poll(coordinator) == []
    assert readers[SERIAL].await_count == healthy_reads


async def test_missing_block_on_one_member_reads_only_that_member(hass, clock):
    coordinator, readers = _pair(hass, "issue765_missing", peer_failures=0)
    coordinator._last_parameter_refresh = dt_util.utcnow()
    coordinator.data["parameters"][SERIAL] = dict(RANGE_0_124) | RANGE_125_249

    assert await _poll(coordinator) == [PEER]

    readers[SERIAL].assert_not_awaited()
    assert coordinator.data["parameters"][PEER][PARAM_FUNC_EPS_EN] is True
    coordinator.async_request_refresh.assert_awaited_once()


async def test_incomplete_retry_is_bounded(hass, clock):
    """A block that never completes stops the targeted retry after a limit."""
    limit = mixins_module._INCOMPLETE_PARAMETER_RETRY_LIMIT
    coordinator, readers = _pair(hass, "issue765_bounded", peer_failures=10_000)
    coordinator._last_parameter_refresh = dt_util.utcnow()

    await _poll(coordinator)
    for _ in range(limit * 3):
        clock.now += FLOOR
        await _poll(coordinator)

    # Two range reads per attempt; the first attempt plus (limit - 1) retries.
    assert readers[PEER].await_count == 2 * limit
    assert coordinator._parameter_backoff[PEER].local.failures == limit
    assert readers[SERIAL].await_count == 2
    missing, incomplete = coordinator._inverters_needing_parameter_load(
        {
            "devices": coordinator.data["devices"],
            "parameters": coordinator.data["parameters"],
        }
    )
    assert (missing, incomplete) == ([], [])


@pytest.mark.parametrize("stamp", ["none", "expired"])
async def test_incomplete_block_left_to_the_periodic_refresh_when_it_is_due(
    hass, clock, stamp
):
    """No duplicate reads: an unstamped or expired periodic refresh retries
    incomplete inverters itself (#282), so the targeted retry stands down."""
    coordinator, _readers = _pair(hass, f"issue765_due_{stamp}", peer_failures=1)
    coordinator._last_parameter_refresh = dt_util.utcnow()
    await _poll(coordinator)
    clock.now += FLOOR

    coordinator._last_parameter_refresh = (
        None
        if stamp == "none"
        else dt_util.utcnow() - coordinator._parameter_refresh_interval
    )
    missing, incomplete = coordinator._inverters_needing_parameter_load(
        {
            "devices": coordinator.data["devices"],
            "parameters": coordinator.data["parameters"],
        }
    )
    assert (missing, incomplete) == ([], [])


async def test_first_retry_fires_on_a_freshly_booted_host(hass, clock):
    """AGENTS.md monotonic gotcha: with uptime ~5 s the first read must run."""
    assert clock.now < FLOOR
    coordinator, readers = _pair(hass, "issue765_fresh_boot", peer_failures=0)
    coordinator._last_parameter_refresh = dt_util.utcnow()

    assert coordinator._background_parameter_read_due(PEER) is True
    await _poll(coordinator)
    assert readers[PEER].await_count == 2


async def test_failed_incomplete_retry_does_not_request_a_refresh(hass, clock):
    """#734: a retry that gains nothing must not drive the poll rate."""
    coordinator, _readers = _pair(hass, "issue765_no_loop", peer_failures=2)
    coordinator._last_parameter_refresh = dt_util.utcnow()
    await _poll(coordinator)  # first load: both new, refresh requested
    coordinator.async_request_refresh.reset_mock()

    clock.now += FLOOR
    assert await _poll(coordinator) == [PEER]  # still partial

    coordinator.async_request_refresh.assert_not_awaited()


async def test_http_poll_schedules_only_the_inverters_that_need_a_read(hass):
    """The HTTP/HYBRID poll hands the loader missing + incomplete serials only."""
    coordinator, _readers = _pair(hass, "issue765_poll", peer_failures=0)
    coordinator._last_parameter_refresh = dt_util.utcnow()
    coordinator.data["parameters"][SERIAL] = {PARAM_FUNC_EPS_EN: True}
    coordinator.data["parameters"][PEER] = {"HOLD_SYSTEM_CHARGE_SOC_LIMIT": 100}
    coordinator._inverter_cache[PEER].parameters_complete = False
    coordinator.station = SimpleNamespace(
        name="Station",
        id=12345,
        all_inverters=list(coordinator._inverter_cache.values()),
        all_mid_devices=[],
        parallel_groups=[],
    )
    coordinator.client = None

    scheduled: list[list[str]] = []
    with (
        patch.object(
            coordinator,
            "_schedule_missing_parameter_refresh",
            side_effect=lambda serials, _p: scheduled.append(sorted(serials)),
        ),
        patch.object(coordinator, "_prefetch_firmware_update_info", AsyncMock()),
        patch.object(
            coordinator,
            "_process_inverter_object",
            AsyncMock(
                side_effect=lambda _inv: {
                    "type": "inverter",
                    "sensors": {},
                    "batteries": {},
                }
            ),
        ),
    ):
        processed = await coordinator._process_station_data()

    assert scheduled == [[PEER]]
    assert processed["parameters"] is coordinator.data["parameters"]


# ── Review round 1 (PR #777) ─────────────────────────────────────────


class TestWorkingModeKnownStateConsistency:
    """Availability and state agree on what "absent" means."""

    def test_known_state_mode_with_stored_none_is_unavailable(self):
        switch = EG4WorkingModeSwitch(
            coordinator=_entity_coordinator(parameters={"FUNC_CHARGE_LAST": None}),
            serial=SERIAL,
            mode_config=WORKING_MODES["charge_last_mode"],
        )
        assert switch.available is False
        assert switch.is_on is None
        assert switch.extra_state_attributes is None

    def test_known_state_mode_with_explicit_false_stays_available(self):
        switch = EG4WorkingModeSwitch(
            coordinator=_entity_coordinator(parameters={"FUNC_CHARGE_LAST": False}),
            serial=SERIAL,
            mode_config=WORKING_MODES["charge_last_mode"],
        )
        assert switch.available is True
        assert switch.is_on is False

    def test_decode_failure_is_unknown_not_off(self):
        class _Undecodable:
            def __eq__(self, other: object) -> bool:
                raise ValueError("cannot compare")

            __hash__ = None  # type: ignore[assignment]

        switch = EG4WorkingModeSwitch(
            coordinator=_entity_coordinator(
                parameters={"FUNC_AC_CHARGE": _Undecodable()}
            ),
            serial=SERIAL,
            mode_config=WORKING_MODES["ac_charge_mode"],
        )
        assert switch.is_on is None


def _scripted_reader(script: list[set[int]]) -> AsyncMock:
    """A local parameter transport failing the listed range starts per attempt.

    ``script[n]`` holds the range starts that fail on attempt ``n``; attempts
    past the end of the script succeed.
    """
    state = {"attempt": -1}

    async def _read(start: int, _count: int) -> dict[str, Any]:
        if start == 0:
            state["attempt"] += 1
        attempt = state["attempt"]
        if attempt < len(script) and start in script[attempt]:
            raise OSError("dongle timeout")
        return dict(RANGE_0_124) if start == 0 else dict(RANGE_125_249)

    return AsyncMock(side_effect=_read)


def _peer_reader(coordinator, script: list[set[int]]) -> AsyncMock:
    reader = _scripted_reader(script)
    inverter = coordinator.get_inverter_object(PEER)
    inverter._local_transport.read_named_parameters = reader
    return reader


async def _retry_peer(coordinator) -> None:
    processed = {
        "devices": coordinator.data["devices"],
        "parameters": coordinator.data["parameters"],
    }
    await coordinator._refresh_missing_parameters([PEER], processed)


async def test_a_read_that_raised_after_a_complete_read_is_not_a_success(hass, clock):
    """A stale block in the cache must not turn a failed read into success.

    pylxpweb reports the read complete and the integration then raises
    before installing it, so only this read's own result tells the truth.
    """
    coordinator, _readers = _pair(hass, "issue765_nothing_raises", peer_failures=0)
    coordinator.data["parameters"][PEER] = {"HOLD_SYSTEM_CHARGE_SOC_LIMIT": 100}
    coordinator._note_background_parameter_result(PEER, ok=False, cloud=False)
    publish = MagicMock()

    with (
        patch.object(
            coordinator,
            "_reconcile_parameter_read",
            side_effect=RuntimeError("reconcile failed"),
        ),
        patch.object(coordinator, "_publish_parameter_updates", publish),
    ):
        await _retry_peer(coordinator)

    assert coordinator._inverter_cache[PEER].parameters_complete is True
    assert coordinator._parameter_backoff[PEER].local.failures == 2
    coordinator.async_request_refresh.assert_not_awaited()
    publish.assert_called_once_with([])


async def test_a_read_with_no_inverter_object_is_not_a_success(hass, clock):
    """No inverter object: nothing was read, so the cached block proves nothing."""
    coordinator, _readers = _pair(hass, "issue765_nothing_missing", peer_failures=0)
    coordinator.data["parameters"][PEER] = {"HOLD_SYSTEM_CHARGE_SOC_LIMIT": 100}
    coordinator._note_background_parameter_result(PEER, ok=False, cloud=True)
    del coordinator._inverter_cache[PEER]
    publish = MagicMock()

    with patch.object(coordinator, "_publish_parameter_updates", publish):
        await _retry_peer(coordinator)

    # #734 attribution for an inverter without an object: the cloud leg.
    assert coordinator._parameter_backoff[PEER].cloud.failures == 2
    coordinator.async_request_refresh.assert_not_awaited()
    publish.assert_called_once_with([])


async def test_explicit_complete_read_clears_only_its_leg(hass, clock):
    """A Refresh-button read that completes resets that leg's failure history."""
    limit = mixins_module._INCOMPLETE_PARAMETER_RETRY_LIMIT
    coordinator, _readers = _pair(hass, "issue765_explicit_clear", peer_failures=0)
    coordinator._last_parameter_refresh = dt_util.utcnow()
    coordinator.data["parameters"][PEER] = {"HOLD_SYSTEM_CHARGE_SOC_LIMIT": 100}
    for _ in range(limit):
        coordinator._note_background_parameter_result(PEER, ok=False, cloud=False)
    coordinator._note_background_parameter_result(PEER, ok=False, cloud=True)

    assert await coordinator.async_refresh_device_parameters(PEER) is True

    record = coordinator._parameter_backoff[PEER]
    assert record.local is None
    # A local read proves nothing about the cloud leg (#734).
    assert record.cloud is not None and record.cloud.failures == 1


async def test_retry_budget_is_restored_after_an_explicit_complete_read(hass, clock):
    """Startup exhausts the limit; a later partial read is retried again."""
    limit = mixins_module._INCOMPLETE_PARAMETER_RETRY_LIMIT
    coordinator, _readers = _pair(hass, "issue765_budget", peer_failures=0)
    coordinator._last_parameter_refresh = dt_util.utcnow()
    _peer_reader(coordinator, [{0}] * limit)
    await _poll(coordinator)
    for _ in range(limit):
        clock.now += FLOOR
        await _poll(coordinator)
    assert coordinator._parameter_backoff[PEER].local.failures == limit

    # Manual Refresh succeeds (the script is exhausted) ...
    assert await coordinator.async_refresh_device_parameters(PEER) is True
    # ... and a later post-write read comes back partial.
    _peer_reader(coordinator, [{125}])
    assert await coordinator.async_refresh_device_parameters(PEER) is False

    missing, incomplete = coordinator._inverters_needing_parameter_load(
        {
            "devices": coordinator.data["devices"],
            "parameters": coordinator.data["parameters"],
        }
    )
    assert (missing, incomplete) == ([], [PEER])


async def test_partially_recovered_keys_are_published_at_once(hass, clock):
    """Attempt 2 recovers FUNC_EPS_EN while another range still fails."""
    coordinator, readers = _pair(hass, "issue765_publish", peer_failures=0)
    coordinator._last_parameter_refresh = dt_util.utcnow()
    _peer_reader(coordinator, [{0}, {125}])
    await _poll(coordinator)  # first load: EPS missing
    assert PARAM_FUNC_EPS_EN not in coordinator.data["parameters"][PEER]
    coordinator.async_request_refresh.reset_mock()
    healthy_reads = readers[SERIAL].await_count

    clock.now += FLOOR
    with patch.object(coordinator, "async_update_listeners") as update:
        assert await _poll(coordinator) == [PEER]

    assert coordinator.data["parameters"][PEER][PARAM_FUNC_EPS_EN] is True
    update.assert_called_once()
    # Still partial: no coordinator refresh (#734), no peer read, still retried.
    coordinator.async_request_refresh.assert_not_awaited()
    assert readers[SERIAL].await_count == healthy_reads
    assert coordinator._parameter_backoff[PEER].local.failures == 2


async def test_unchanged_partial_retry_publishes_nothing(hass, clock):
    coordinator, _readers = _pair(hass, "issue765_no_publish", peer_failures=0)
    coordinator._last_parameter_refresh = dt_util.utcnow()
    _peer_reader(coordinator, [{0}, {0}])
    await _poll(coordinator)

    clock.now += FLOOR
    with patch.object(coordinator, "async_update_listeners") as update:
        await _poll(coordinator)

    update.assert_not_called()


# ── Review round 2 (PR #777): the leg comes from post-read evidence ──

PARAMETER_READ = "/WManage/web/maintain/remoteRead/read"


def _ok_limiter() -> Any:
    from custom_components.eg4_web_monitor.cloud_requests import CloudRequestLimiter

    return CloudRequestLimiter(AsyncMock(return_value={"success": True}), limit=3)


def _limited_cloud_client(limiter: Any) -> MagicMock:
    """A client whose cloud parameter reads pass through a real limiter."""

    async def _read(*_args: Any) -> Any:
        await limiter.request("POST", PARAMETER_READ)
        return SimpleNamespace(parameters={PARAM_FUNC_EPS_EN: True})

    client = MagicMock()
    client.api.control.read_parameters = AsyncMock(side_effect=_read)
    return client


def _both_legs_failed(coordinator, serial: str) -> None:
    coordinator._note_background_parameter_result(serial, ok=False, cloud=True)
    coordinator._note_background_parameter_result(serial, ok=False, cloud=True)
    coordinator._note_background_parameter_result(serial, ok=False, cloud=False)


async def test_complete_cloud_read_clears_only_the_cloud_leg(hass, clock):
    """(a) A complete cloud parameter read through the limiter clears cloud."""
    coordinator, _readers = _pair(hass, "issue765_cloud_clear", peer_failures=0)
    client = _limited_cloud_client(_ok_limiter())
    inverter = coordinator._inverter_cache[PEER]
    inverter._client = client
    inverter._local_transport = None
    _both_legs_failed(coordinator, PEER)

    assert await coordinator.async_refresh_device_parameters(PEER) is True

    assert client.api.control.read_parameters.await_count == 3
    record = coordinator._parameter_backoff[PEER]
    assert record.cloud is None
    assert record.local is not None and record.local.failures == 1


async def test_cloud_runtime_success_is_no_evidence_for_the_cloud_leg(hass, clock):
    """(b) Refresh Data: a cloud runtime success clears no parameter backoff."""
    limiter = _ok_limiter()
    coordinator, _readers = _pair(hass, "issue765_runtime_only", peer_failures=0)
    inverter = coordinator._inverter_cache[PEER]
    inverter._local_transport = None
    _both_legs_failed(coordinator, PEER)

    async def _refresh(**_kwargs: Any) -> None:
        await limiter.request("POST", "/WManage/api/inverter/getInverterRuntime")
        inverter.parameters = {PARAM_FUNC_EPS_EN: True}
        inverter.parameters_complete = True

    with patch.object(inverter, "refresh", AsyncMock(side_effect=_refresh)):
        assert (
            await coordinator._refresh_device_parameters(
                PEER, include_runtime_data=True
            )
            is True
        )

    record = coordinator._parameter_backoff[PEER]
    assert record.cloud is not None and record.cloud.failures == 2
    assert record.local is not None and record.local.failures == 1


async def test_link_down_mid_read_clears_cloud_not_local(hass, clock):
    """(c) The link drops after any pre-read guess; pylxpweb reads the cloud."""
    coordinator, readers = _pair(hass, "issue765_mid_read", peer_failures=0)
    client = _limited_cloud_client(_ok_limiter())
    inverter = coordinator._inverter_cache[PEER]
    inverter._client = client
    _both_legs_failed(coordinator, PEER)
    assert coordinator._parameter_read_uses_cloud(PEER) is False
    original = inverter._fetch_parameters

    async def _link_drops_then_read() -> None:
        # A concurrent runtime probe marks the link down first.
        inverter._transport_consecutive_failures = 99
        await original()

    with patch.object(inverter, "_fetch_parameters", _link_drops_then_read):
        assert await coordinator.async_refresh_device_parameters(PEER) is True

    readers[PEER].assert_not_awaited()
    assert client.api.control.read_parameters.await_count == 3
    record = coordinator._parameter_backoff[PEER]
    assert record.cloud is None
    assert record.local is not None and record.local.failures == 1


async def test_link_recovering_while_queued_keeps_the_cloud_history(hass, clock):
    """Scenario 2: the loader waits on the lock while the link comes back.

    The read then runs locally. Only the local leg may change; the cloud
    history the waiting loader would have guessed at stays intact.
    """
    coordinator, readers = _pair(hass, "issue765_queued", peer_failures=0)
    inverter = coordinator._inverter_cache[PEER]
    inverter._transport_consecutive_failures = 99  # down when queued
    _both_legs_failed(coordinator, PEER)
    lock = coordinator._parameter_refresh_locks.setdefault(PEER, asyncio.Lock())

    await lock.acquire()
    task = hass.async_create_task(_retry_peer(coordinator))
    for _ in range(5):
        await asyncio.sleep(0)
    assert not task.done()
    inverter._transport_consecutive_failures = 0  # link recovers
    lock.release()
    await task

    assert readers[PEER].await_count == 2
    record = coordinator._parameter_backoff[PEER]
    assert record.local is None
    assert record.cloud is not None and record.cloud.failures == 2


async def test_batch_failure_does_not_overwrite_a_newer_explicit_success(hass, clock):
    """Scenario 3: the periodic batch outlives a newer read of one member."""
    coordinator, readers = _pair(hass, "issue765_batch", peer_failures=0)
    gate = asyncio.Event()
    peer_reader = readers[PEER]
    peer_reader.side_effect = OSError("dongle timeout")
    original_healthy = readers[SERIAL].side_effect

    async def _slow_healthy(start: int, count: int) -> dict[str, Any]:
        await gate.wait()
        return await original_healthy(start, count)

    readers[SERIAL].side_effect = _slow_healthy

    batch = hass.async_create_task(coordinator._hourly_parameter_refresh())
    for _ in range(20):
        await asyncio.sleep(0)
        if peer_reader.await_count == 2:
            break
    assert peer_reader.await_count == 2 and not batch.done()
    # The member's own failed read is recorded as it finishes.
    assert coordinator._parameter_backoff[PEER].local.failures == 1

    # A newer explicit read of that member completes ...
    peer_reader.side_effect = _local_reader(fail_first_range_times=0).side_effect
    assert await coordinator.async_refresh_device_parameters(PEER) is True
    assert PEER not in coordinator._parameter_backoff

    # ... and the batch finishing later must not re-apply the old failure.
    gate.set()
    await batch
    assert PEER not in coordinator._parameter_backoff
    assert SERIAL not in coordinator._parameter_backoff


# ── Review round 3 (PR #777): traceless failures, cancellation, masking ──


def _auth_failing_client() -> MagicMock:
    """A client whose REAL read_parameters fails in _ensure_authenticated."""
    from pylxpweb.endpoints.control import ControlEndpoints
    from pylxpweb.exceptions import LuxpowerAuthError

    client = MagicMock()
    client.username = "user"
    client._ensure_authenticated = AsyncMock(
        side_effect=LuxpowerAuthError("portal unavailable")
    )
    client._request = AsyncMock(side_effect=AssertionError("never reached"))
    client.api.control = ControlEndpoints(client)
    return client


def _timeout_limited_client() -> MagicMock:
    """Cloud parameter reads reach the limiter and fail without apiBlocked."""
    from pylxpweb.exceptions import LuxpowerAPIError

    from custom_components.eg4_web_monitor.cloud_requests import CloudRequestLimiter

    limiter = CloudRequestLimiter(
        AsyncMock(
            side_effect=LuxpowerAPIError("API error (HTTP 200): DATAFRAME_TIMEOUT")
        ),
        limit=3,
    )

    async def _read(*_args: Any) -> Any:
        await limiter.request("POST", PARAMETER_READ)

    client = MagicMock()
    client.username = "user"
    client.api.control.read_parameters = AsyncMock(side_effect=_read)
    return client


async def test_cloud_failure_before_the_request_is_a_cloud_failure(hass, clock):
    """Finding 1: auth fails before any parameter request reaches the limiter.

    The link is down throughout, so pylxpweb routes the read to the cloud.
    It must back off on the cloud leg, not add phantom local failures.
    """
    coordinator, readers = _pair(hass, "issue765_auth_fail", peer_failures=0)
    inverter = coordinator._inverter_cache[PEER]
    client = _auth_failing_client()
    inverter._client = client
    inverter._transport_consecutive_failures = 99
    auth = client._ensure_authenticated

    assert await _poll(coordinator) == sorted([SERIAL, PEER])
    record = coordinator._parameter_backoff[PEER]
    assert record.cloud is not None and record.cloud.failures == 1
    assert record.local is None
    readers[PEER].assert_not_awaited()
    calls = auth.await_count
    assert calls > 0

    # Inside the cloud backoff, later polls issue no further auth attempts.
    for _ in range(5):
        clock.now += 1
        await _poll(coordinator)
    assert auth.await_count == calls


@pytest.mark.parametrize("link", ["down_throughout", "drops_mid_read"])
async def test_cloud_timeout_at_the_limiter_is_a_cloud_failure(hass, clock, link):
    """Finding 4: a non-apiBlocked cloud failure seen at the limiter.

    ``drops_mid_read`` leaves only the limiter's attempt count as evidence:
    the link was up when the read started.
    """
    coordinator, readers = _pair(hass, f"issue765_timeout_{link}", peer_failures=0)
    inverter = coordinator._inverter_cache[PEER]
    inverter._client = _timeout_limited_client()
    original = inverter._fetch_parameters

    async def _link_drops_then_read() -> None:
        inverter._transport_consecutive_failures = 99
        await original()

    if link == "down_throughout":
        inverter._transport_consecutive_failures = 99
        assert (
            await coordinator._refresh_device_parameters(PEER, background=True) is False
        )
    else:
        with patch.object(inverter, "_fetch_parameters", _link_drops_then_read):
            assert (
                await coordinator._refresh_device_parameters(PEER, background=True)
                is False
            )

    readers[PEER].assert_not_awaited()
    assert inverter._client.api.control.read_parameters.await_count == 3
    record = coordinator._parameter_backoff[PEER]
    assert record.cloud is not None and record.cloud.failures == 1
    assert record.local is None


async def test_cancelled_while_queued_records_nothing(hass, clock):
    """Finding 2: cancellation on the lock is no observed outcome."""
    coordinator, readers = _pair(hass, "issue765_cancel_queued", peer_failures=0)
    lock = coordinator._parameter_refresh_locks.setdefault(PEER, asyncio.Lock())
    await lock.acquire()
    task = hass.async_create_task(
        coordinator._refresh_device_parameters(PEER, background=True)
    )
    for _ in range(5):
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    lock.release()

    readers[PEER].assert_not_awaited()
    assert PEER not in coordinator._parameter_backoff


async def test_cancelled_mid_read_records_nothing(hass, clock):
    """Finding 2: cancellation during the read is no observed outcome."""
    coordinator, readers = _pair(hass, "issue765_cancel_mid", peer_failures=0)
    started = asyncio.Event()

    async def _hang(_start: int, _count: int) -> dict[str, Any]:
        started.set()
        await asyncio.Event().wait()
        return {}

    readers[PEER].side_effect = _hang
    task = hass.async_create_task(
        coordinator._refresh_device_parameters(PEER, background=True)
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert PEER not in coordinator._parameter_backoff


async def test_bookkeeping_never_masks_the_original_exception(hass, clock):
    """Finding 3: a failing lookup is re-raised as itself, and still recorded."""
    coordinator, _readers = _pair(hass, "issue765_mask_lookup", peer_failures=0)
    lookups = iter([RuntimeError("first lookup"), KeyError("second lookup")])

    def _lookup(_serial: str) -> Any:
        raise next(lookups)

    with (
        patch.object(coordinator, "get_inverter_object", side_effect=_lookup),
        pytest.raises(RuntimeError, match="first lookup"),
    ):
        await coordinator._refresh_device_parameters(PEER, background=True)

    # No inverter object: the #734 attribution is the cloud leg.
    assert coordinator._parameter_backoff[PEER].cloud.failures == 1


async def test_failed_bookkeeping_keeps_the_read_result(hass, clock):
    """Finding 3: a raising record neither fails a good read nor masks a bad one."""
    coordinator, readers = _pair(hass, "issue765_mask_record", peer_failures=0)
    boom = MagicMock(side_effect=ValueError("bookkeeping"))

    with patch.object(coordinator, "_note_background_parameter_result", boom):
        assert await coordinator.async_refresh_device_parameters(PEER) is True
        readers[PEER].side_effect = OSError("dongle timeout")
        with pytest.raises(OSError, match="dongle timeout"):
            with patch.object(
                coordinator._inverter_cache[PEER],
                "_fetch_parameters",
                AsyncMock(side_effect=OSError("dongle timeout")),
            ):
                await coordinator._refresh_device_parameters(PEER, background=True)

    assert boom.call_count == 2


# ── Review round 4 (PR #777): the link-state guard and the leg gate agree ──


async def test_local_read_whose_link_drops_mid_read_stays_local(hass, clock):
    """(a) Up when the read starts, down by the end: the read ran locally.

    It leaves no trace, and a cloud fallback exists, so only the
    before-the-read link state keeps it off the cloud leg.
    """
    coordinator, readers = _pair(hass, "issue765_r4_drop", peer_failures=0)
    inverter = coordinator._inverter_cache[PEER]

    async def _fails_and_marks_link_down(_start: int, _count: int) -> Any:
        inverter._transport_consecutive_failures = 99
        raise OSError("dongle timeout")

    readers[PEER].side_effect = _fails_and_marks_link_down
    assert inverter._cloud_fallback_available is True

    assert await coordinator._refresh_device_parameters(PEER, background=True) is False

    assert readers[PEER].await_count == 2
    assert inverter.transport_link_down is True
    record = coordinator._parameter_backoff[PEER]
    assert record.local is not None and record.local.failures == 1
    assert record.cloud is None


async def test_local_read_after_the_link_recovers_mid_read_stays_local(hass, clock):
    """(b) Down when the read is queued, up again when pylxpweb routes it.

    The read runs locally and fails without a trace; only the after-the-read
    link state keeps it off the cloud leg.
    """
    coordinator, readers = _pair(hass, "issue765_r4_recover", peer_failures=0)
    inverter = coordinator._inverter_cache[PEER]
    inverter._transport_consecutive_failures = 99
    readers[PEER].side_effect = OSError("dongle timeout")
    original = inverter._fetch_parameters

    async def _link_recovers_then_read() -> None:
        inverter._transport_consecutive_failures = 0
        await original()

    with patch.object(inverter, "_fetch_parameters", _link_recovers_then_read):
        assert (
            await coordinator._refresh_device_parameters(PEER, background=True) is False
        )

    assert readers[PEER].await_count == 2
    record = coordinator._parameter_backoff[PEER]
    assert record.local is not None and record.local.failures == 1
    assert record.cloud is None


def _link_down_without_fallback(coordinator) -> Any:
    """PEER's link is down and pylxpweb has no cloud fallback for it.

    The entry itself still has a cloud client, so the coordinator-side
    fallback guess would say otherwise; the library's own predicate wins.
    """
    inverter = coordinator._inverter_cache[PEER]
    inverter._client.username = ""
    inverter._transport_consecutive_failures = 99
    coordinator.client = MagicMock()
    assert inverter._cloud_fallback_available is False
    return inverter


async def test_link_down_throughout_without_fallback_stays_local(hass, clock):
    """(c) pylxpweb skips the read: no cloud request, no local read."""
    coordinator, readers = _pair(hass, "issue765_r4_nofallback", peer_failures=0)
    inverter = _link_down_without_fallback(coordinator)

    assert await coordinator._refresh_device_parameters(PEER, background=True) is False

    readers[PEER].assert_not_awaited()
    inverter._client.api.control.read_parameters.assert_not_awaited()
    record = coordinator._parameter_backoff[PEER]
    assert record.local is not None and record.local.failures == 1
    assert record.cloud is None


async def test_gate_reads_the_leg_a_skipped_read_is_recorded_on(hass, clock):
    """Finding 1: the pre-read gate and the post-read record name one leg."""
    coordinator, _readers = _pair(hass, "issue765_r4_gate", peer_failures=0)
    _link_down_without_fallback(coordinator)
    assert coordinator._parameter_read_uses_cloud(PEER) is False

    await coordinator._refresh_device_parameters(PEER, background=True)

    assert coordinator._parameter_read_failures(PEER) == 1
    assert coordinator._background_parameter_read_due(PEER) is False
    clock.now += FLOOR
    assert coordinator._background_parameter_read_due(PEER) is True


async def test_link_down_without_fallback_keeps_pending_link_verification(hass, clock):
    """A skipped read verifies nothing, so the serial stays in the verify set."""
    coordinator, readers = _pair(hass, "issue765_r4_verify", peer_failures=0)
    _link_down_without_fallback(coordinator)
    coordinator._verify_on_link_recovery = {PEER}
    coordinator._last_parameter_refresh = dt_util.utcnow()

    assert coordinator._parameter_read_goes_local(PEER) is False
    assert coordinator._should_refresh_parameters() is False
    await coordinator._hourly_parameter_refresh()

    readers[PEER].assert_not_awaited()
    readers[SERIAL].assert_not_awaited()
    assert coordinator._verify_on_link_recovery == {PEER}
    assert PEER not in coordinator._parameter_backoff
