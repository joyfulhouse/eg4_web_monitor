"""Regression tests for #724: link-down cloud parameter refill decoded as raw.

HYBRID keeps the local transport attached while pylxpweb declares the link
down, and pylxpweb's link-down guard (pylxpweb#206) then refills
``inverter.parameters`` from the CLOUD: kW-scaled power and separated
hour/minute fields as strings, under portal names. Before #724 every decoder
assumed an attached transport meant raw register values:

- AC Charge Power 7.1 kW showed 0.71 kW (÷10 applied to a kW value);
- Forced Charge/Discharge times went unavailable (raw keys absent);
- AC Charge window-1 times showed window-2 values: pylxpweb's local name for
  register 68, ``HOLD_AC_CHARGE_START_HOUR_1``, is the cloud's window-2
  start hour.

The fix decodes each VALUE by its own type (pylxpweb's local read yields ints
for these registers, the cloud yields strings), so there is no cache-wide
provenance to get wrong. The ``TestReviewSequences`` cases reproduce the
adversarial review of PR #737 against the REAL pylxpweb
``HybridInverter._fetch_parameters`` (real ``asyncio.Lock``, real link-down
counter), with only the transport and cloud I/O mocked: any provenance
inferred from link-state timing published at least one of them in the wrong
units.
"""

from __future__ import annotations

import asyncio
from datetime import time, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.util import dt as dt_util
from pylxpweb.devices import HybridInverter
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor import repair_registry
from custom_components.eg4_web_monitor.const import (
    CONF_BASE_URL,
    CONF_CONNECTION_TYPE,
    CONF_DST_SYNC,
    CONF_LIBRARY_DEBUG,
    CONF_LOCAL_TRANSPORTS,
    CONF_PLANT_ID,
    CONF_PLANT_NAME,
    CONF_VERIFY_SSL,
    CONNECTION_TYPE_HYBRID,
    DOMAIN,
    PARAMETER_KEYS_WITH_TWO_MEANINGS,
    SCHEDULE_TIME_TYPES,
)
from custom_components.eg4_web_monitor.const.working_modes import WORKING_MODES
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.number import (
    ACChargePowerNumber,
    ForcedDischargePowerNumber,
    GridSellBackPowerNumber,
    PVChargePowerNumber,
    StartDischargePowerNumber,
)
from custom_components.eg4_web_monitor.switch import (
    EG4WorkingModeSwitch,
    _switch_route_signature,
)
from custom_components.eg4_web_monitor.time import (
    EG4ScheduleTimeEntity,
    schedule_boundary_params,
    decode_schedule_boundary,
)
from custom_components.eg4_web_monitor.parameter_settings import _freshness_type
from custom_components.eg4_web_monitor.utils import async_write_with_cloud_fallback

# The pin includes per-setting parameter freshness (pylxpweb #416).
HAS_FRESHNESS = _freshness_type() is not None
needs_freshness = pytest.mark.skipif(
    not HAS_FRESHNESS, reason="pylxpweb without parameter_freshness"
)

SERIAL = "1234A56789"
LINK_DOWN_FAILURES = 3  # pylxpweb TRANSPORT_LINK_DOWN_THRESHOLD


def _pack(hour: int, minute: int) -> int:
    return (hour & 0xFF) | ((minute & 0xFF) << 8)


# What pylxpweb 0.10.0b15's local read_named_parameters() produces (names as
# in the reporter's local diagnostics; packed ints, raw 100 W units).
LOCAL_PARAMS: dict[str, Any] = {
    "HOLD_AC_CHARGE_START_HOUR_1": _pack(1, 30),  # reg 68: window-1 start
    "HOLD_AC_CHARGE_START_MINUTE_1": _pack(5, 0),  # reg 69: window-1 end
    "HOLD_AC_CHARGE_END_HOUR_1": _pack(13, 45),  # reg 70: window-2 start
    "HOLD_AC_CHARGE_END_MINUTE_1": _pack(16, 0),  # reg 71: window-2 end
    "HOLD_AC_CHARGE_ENABLE_1": 0,  # reg 72
    "HOLD_AC_CHARGE_ENABLE_2": 0,  # reg 73
    "HOLD_FORCED_CHARGE_TIME_0_START": _pack(2, 0),
    "HOLD_FORCED_CHARGE_TIME_0_END": _pack(23, 59),
    "HOLD_AC_CHARGE_POWER_CMD": 71,
    "HOLD_FORCED_CHG_POWER_CMD": 40,
    "HOLD_FORCED_DISCHG_POWER_CMD": 50,
    "HOLD_FEED_IN_GRID_POWER_PERCENT": 120,
    "HOLD_PTOUSER_START_DISCHARGE": 300,
    "FUNC_AC_CHARGE": True,
}

# The same device state as the cloud's named-parameter read returns it
# (portal names, window 1 unsuffixed, string values, kW-scaled power).
CLOUD_PARAMS: dict[str, Any] = {
    "HOLD_AC_CHARGE_START_HOUR": "01",
    "HOLD_AC_CHARGE_START_MINUTE": "30",
    "HOLD_AC_CHARGE_END_HOUR": "05",
    "HOLD_AC_CHARGE_END_MINUTE": "00",
    "HOLD_AC_CHARGE_START_HOUR_1": "13",
    "HOLD_AC_CHARGE_START_MINUTE_1": "45",
    "HOLD_AC_CHARGE_END_HOUR_1": "16",
    "HOLD_AC_CHARGE_END_MINUTE_1": "00",
    "HOLD_AC_CHARGE_START_HOUR_2": "00",
    "HOLD_AC_CHARGE_START_MINUTE_2": "00",
    "HOLD_AC_CHARGE_END_HOUR_2": "00",
    "HOLD_AC_CHARGE_END_MINUTE_2": "00",
    "HOLD_FORCED_CHARGE_START_HOUR": "02",
    "HOLD_FORCED_CHARGE_START_MINUTE": "00",
    "HOLD_FORCED_CHARGE_END_HOUR": "23",
    "HOLD_FORCED_CHARGE_END_MINUTE": "59",
    "HOLD_AC_CHARGE_POWER_CMD": "7.1",
    "HOLD_FORCED_CHG_POWER_CMD": "4",
    "HOLD_FORCED_DISCHG_POWER_CMD": "5",
    "HOLD_FEED_IN_GRID_POWER_PERCENT": "12",
    "HOLD_P_TO_USER_START_DISCHG": "300",
    "FUNC_AC_CHARGE": True,
}

SPECS = {spec.key: spec for spec in SCHEDULE_TIME_TYPES}


class Rig:
    """A REAL pylxpweb HybridInverter with scriptable transport/cloud I/O.

    ``local`` / ``cloud`` hold what the next local or cloud parameter read
    returns for the base register range (other ranges return nothing). Set
    either to an exception instance to make that read fail. ``cloud_hook``
    (async) runs inside the cloud read, before it returns, to interleave
    events with an in-flight read. ``local_fail`` / ``cloud_fail`` name
    register-range starts that fail on their own, for #282 partial reads.
    """

    def __init__(self) -> None:
        self.local: Any = dict(LOCAL_PARAMS)
        self.cloud: Any = dict(CLOUD_PARAMS)
        self.cloud_hook: Any = None
        self.local_fail: set[int] = set()
        self.cloud_fail: set[int] = set()
        client = MagicMock()
        client.username = "user"  # enables pylxpweb's cloud fallback
        client.api.control.read_parameters = AsyncMock(side_effect=self._cloud_read)
        self.inverter = HybridInverter(client, SERIAL, "FlexBOSS21")
        self.transport = MagicMock()
        self.transport.read_named_parameters = AsyncMock(side_effect=self._local_read)

    async def _local_read(self, start: int, count: int) -> dict[str, Any]:
        if isinstance(self.local, BaseException):
            raise self.local
        if start in self.local_fail:
            raise TimeoutError(f"range {start} lost")
        return dict(self.local) if start == 0 else {}

    async def _cloud_read(self, serial: str, start: int, count: int) -> Any:
        if start == 0 and self.cloud_hook is not None:
            await self.cloud_hook()
        if isinstance(self.cloud, BaseException):
            raise self.cloud
        if start in self.cloud_fail:
            raise TimeoutError(f"range {start} lost")
        return SimpleNamespace(parameters=dict(self.cloud) if start == 0 else {})

    def attach(self) -> None:
        self.inverter._transport = self.transport

    def link(self, *, up: bool) -> None:
        self.inverter._transport_consecutive_failures = 0 if up else LINK_DOWN_FAILURES


@pytest.fixture
def hybrid_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="EG4 - #724",
        data={
            CONF_USERNAME: "test",
            CONF_PASSWORD: "test",
            CONF_BASE_URL: "https://monitor.eg4electronics.com",
            CONF_VERIFY_SSL: True,
            CONF_DST_SYNC: False,
            CONF_LIBRARY_DEBUG: False,
            CONF_PLANT_ID: "12345",
            CONF_PLANT_NAME: "Test",
            CONF_CONNECTION_TYPE: CONNECTION_TYPE_HYBRID,
            CONF_LOCAL_TRANSPORTS: [
                {
                    "serial": SERIAL,
                    "host": "192.0.2.10",
                    "port": 502,
                    "transport_type": "modbus_tcp",
                    "inverter_family": "EG4_HYBRID",
                    "model": "FlexBOSS21",
                },
            ],
        },
        options={},
        entry_id="issue_724_test",
    )


async def _coordinator(hass, entry, rig: Rig) -> EG4DataUpdateCoordinator:
    entry.add_to_hass(hass)
    await repair_registry.async_initialize(hass)
    coordinator = EG4DataUpdateCoordinator(hass, entry)
    coordinator._inverter_cache = {SERIAL: rig.inverter}
    coordinator.data = {
        "devices": {
            SERIAL: {
                "type": "inverter",
                "model": "FlexBOSS21",
                "features": {"inverter_family": "EG4_HYBRID"},
            }
        },
        "device_info": {},
        "parameters": {},
    }
    coordinator.async_update_listeners = MagicMock()
    return coordinator


@pytest.fixture
async def setup(hass, hybrid_entry):
    """Real coordinator + real inverter, attached, link up, local cache."""
    rig = Rig()
    rig.attach()
    coordinator = await _coordinator(hass, hybrid_entry, rig)
    assert await coordinator._refresh_device_parameters(SERIAL) is True
    assert coordinator.data["parameters"][SERIAL] == LOCAL_PARAMS
    return coordinator, rig


async def _outage_refresh(coordinator, rig: Rig) -> None:
    rig.link(up=False)
    assert await coordinator._refresh_device_parameters(SERIAL) is True
    assert coordinator.data["parameters"][SERIAL] == CLOUD_PARAMS


def _ac_power(coordinator) -> float | None:
    return ACChargePowerNumber(coordinator, SERIAL).native_value


def _time_entity(coordinator, schedule: str, window: int, *, is_end: bool):
    return EG4ScheduleTimeEntity(
        coordinator, SERIAL, SPECS[schedule], window, is_end=is_end
    )


async def _yield(times: int = 5) -> None:
    for _ in range(times):
        await asyncio.sleep(0)


async def _recover_during_cloud_read(rig: Rig) -> None:
    async def _recover() -> None:
        rig.link(up=True)

    rig.cloud_hook = _recover


# ── The adversarial review's sequences (real pylxpweb fetch) ─────────


class TestReviewSequences:
    async def test_up_down_up_across_contended_fetch(self, setup):
        """Review #1a: the refresh waits on pylxpweb's parameter lock with
        the link up, the link drops before the fetch runs (cloud branch),
        and recovers while the cloud read is in flight. Both endpoint link
        states say "up"; the published values are cloud kW."""
        coordinator, rig = setup
        lock = rig.inverter._parameters_cache_lock
        await lock.acquire()
        task = asyncio.ensure_future(coordinator._refresh_device_parameters(SERIAL))
        await _yield()
        rig.link(up=False)
        await _recover_during_cloud_read(rig)
        lock.release()
        await task

        assert coordinator.data["parameters"][SERIAL]["HOLD_AC_CHARGE_POWER_CMD"] == (
            "7.1"
        )
        assert _ac_power(coordinator) == 7.1

    async def test_pending_waiter_with_lock_not_held(self, setup):
        """Review #1b: ``locked()`` is False but a queued waiter (which marks
        the link down) runs first, so the refresh's fetch takes the cloud
        branch although the link was up when the refresh started."""
        coordinator, rig = setup
        lock = rig.inverter._parameters_cache_lock
        await lock.acquire()

        async def _waiter() -> None:
            async with lock:
                rig.link(up=False)

        waiter = asyncio.ensure_future(_waiter())
        await _yield()
        lock.release()
        assert not lock.locked()
        await coordinator._refresh_device_parameters(SERIAL)
        await waiter

        assert coordinator.data["parameters"][SERIAL]["HOLD_AC_CHARGE_POWER_CMD"] == (
            "7.1"
        )
        assert _ac_power(coordinator) == 7.1

    async def test_queued_read_cannot_roll_back_a_newer_read(self, setup):
        """Review #2: two cloud refreshes overlap during an outage and the
        link recovers inside the second. Whatever is published must decode
        in the right units — here 0.7 kW, never the raw 7 read as 7.0."""
        coordinator, rig = setup
        rig.local = {**LOCAL_PARAMS, "HOLD_AC_CHARGE_POWER_CMD": 7}
        await coordinator._refresh_device_parameters(SERIAL)
        assert _ac_power(coordinator) == 0.7

        rig.link(up=False)
        rig.cloud = {**CLOUD_PARAMS, "HOLD_AC_CHARGE_POWER_CMD": "0.7"}
        gate_a = asyncio.Event()
        calls = 0

        async def _hook() -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                await gate_a.wait()  # refresh A blocks in its cloud read
            else:
                rig.link(up=True)  # refresh B: link recovers mid-read

        rig.cloud_hook = _hook
        task_a = asyncio.ensure_future(coordinator._refresh_device_parameters(SERIAL))
        await _yield()
        task_b = asyncio.ensure_future(coordinator._refresh_device_parameters(SERIAL))
        await _yield()
        gate_a.set()
        await asyncio.gather(task_a, task_b)

        assert _ac_power(coordinator) == 0.7

    async def test_startup_warm_cloud_cache_then_failed_local_read(
        self, hass, hybrid_entry
    ):
        """Review #3: Station.load warms the parameter cache from the cloud
        before the transport is attached; the first local read then fails
        entirely and pylxpweb keeps the cloud dict. It must decode as cloud."""
        rig = Rig()
        await rig.inverter._fetch_parameters()  # warm-up, no transport yet
        assert rig.inverter.parameters == CLOUD_PARAMS
        rig.attach()
        rig.local = TimeoutError("no response")
        coordinator = await _coordinator(hass, hybrid_entry, rig)

        await coordinator._refresh_device_parameters(SERIAL)

        assert rig.inverter.parameters_complete is False
        assert _ac_power(coordinator) == 7.1
        start1 = _time_entity(coordinator, "ac_charge", 1, is_end=False)
        assert start1.native_value == time(1, 30)

    async def test_library_owned_cloud_refill_then_failed_local_read(self, setup):
        """Review #3b: pylxpweb refills from the cloud outside the
        coordinator's refresh; after recovery the local read fails and the
        unchanged cloud dict is published — still cloud units."""
        coordinator, rig = setup
        rig.link(up=False)
        await rig.inverter._fetch_parameters()
        rig.link(up=True)
        rig.local = TimeoutError("no response")

        await coordinator._refresh_device_parameters(SERIAL)

        assert _ac_power(coordinator) == 7.1

    async def test_cloud_read_across_recovery_still_rearms_local_reread(self, setup):
        """Review #4: the hourly refresh reads from the cloud (link down at
        branch selection) and the link recovers during that read. The cycle's
        link-state sync must leave a local re-read due once the retry floor
        has passed, not at the next hourly interval."""
        coordinator, rig = setup
        lock = rig.inverter._parameters_cache_lock
        await lock.acquire()
        task = asyncio.ensure_future(coordinator._hourly_parameter_refresh())
        await _yield()
        rig.link(up=False)
        await _recover_during_cloud_read(rig)
        lock.release()
        await task
        assert coordinator._last_parameter_refresh is not None  # stamped

        coordinator._sync_transport_link_state(None)
        coordinator._last_parameter_attempt = dt_util.utcnow() - timedelta(seconds=121)

        assert coordinator._should_refresh_parameters() is True
        assert _ac_power(coordinator) == 7.1


def _boundary(coordinator, schedule: str, window: int, *, is_end: bool):
    """A fresh entity's value: the published cache, no optimistic state."""
    return _time_entity(coordinator, schedule, window, is_end=is_end).native_value


def _writer(coordinator, schedule: str, window: int, *, is_end: bool):
    entity = _time_entity(coordinator, schedule, window, is_end=is_end)
    entity.hass = MagicMock()
    entity.entity_id = f"time.{schedule}_{window}_{int(is_end)}"
    entity.async_write_ha_state = MagicMock()
    return entity


class TestReviewRound2Sequences:
    """Codex round-2 review of PR #737 (both HIGH findings), real b15 fetch."""

    async def test_cloud_refill_during_window_one_write_keeps_window_two(self, setup):
        """Finding 1, sequence 1: the cache is local when the AC Charge
        window-1 start write begins; a complete cloud refill lands while the
        cloud write is awaiting its ACK. The seed must not put the packed
        value on reg 68's local name, now the cloud's window-2 start hour."""
        coordinator, rig = setup
        rig.link(up=False)
        coordinator.client = MagicMock()
        start1 = _writer(coordinator, "ac_charge", 1, is_end=False)

        async def _ack_after_refill(_value: time) -> None:
            assert await coordinator._refresh_device_parameters(SERIAL) is True

        with (
            patch.object(coordinator, "has_local_transport", return_value=True),
            patch.object(start1, "_async_write_cloud", side_effect=_ack_after_refill),
        ):
            await start1.async_set_value(time(2, 15))

        params = coordinator.data["parameters"][SERIAL]
        assert params["HOLD_AC_CHARGE_START_HOUR_1"] == "13"
        assert _boundary(coordinator, "ac_charge", 2, is_end=False) == time(13, 45)
        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(2, 15)

    async def test_cloud_refill_after_window_one_write_keeps_window_two(self, setup):
        """Finding 1, sequence 2: the write completes while the cache is
        still local (its seeds include reg 68's local name); a complete cloud
        refill follows inside the settle window. Reconciliation and the
        publish overlay must not carry the packed seed onto window 2."""
        coordinator, rig = setup
        rig.link(up=False)
        coordinator.client = MagicMock()
        start1 = _writer(coordinator, "ac_charge", 1, is_end=False)
        with (
            patch.object(coordinator, "has_local_transport", return_value=True),
            patch.object(start1, "_async_write_cloud", AsyncMock()),
        ):
            await start1.async_set_value(time(2, 15))
        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(2, 15)

        assert await coordinator._refresh_device_parameters(SERIAL) is True
        coordinator._overlay_parameter_write_seeds(coordinator.data)

        params = coordinator.data["parameters"][SERIAL]
        assert params["HOLD_AC_CHARGE_START_HOUR_1"] == "13"
        assert _boundary(coordinator, "ac_charge", 2, is_end=False) == time(13, 45)
        # The cloud has not caught up ("01"/"30"); the acknowledged write is
        # still shown, in agreement across both representations.
        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(2, 15)

        # Link recovery: a local read in the seed's own format reconciles it.
        rig.link(up=True)
        rig.local = {**LOCAL_PARAMS, "HOLD_AC_CHARGE_START_HOUR_1": _pack(2, 15)}
        assert await coordinator._refresh_device_parameters(SERIAL) is True
        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(2, 15)
        assert _boundary(coordinator, "ac_charge", 2, is_end=False) == time(13, 45)

    @pytest.mark.parametrize("cloud_first", [False, True])
    async def test_window_two_end_seed_follows_the_cache_format(
        self, setup, cloud_first
    ):
        """Reg 71's local name is ALSO window 2's cloud end minute — one key,
        the same boundary in both formats. The seed must land as the packed
        int in a local cache and as the minute string in a cloud cache."""
        coordinator, rig = setup
        if cloud_first:
            await _outage_refresh(coordinator, rig)
        rig.link(up=False)
        coordinator.client = MagicMock()
        end2 = _writer(coordinator, "ac_charge", 2, is_end=True)
        with (
            patch.object(coordinator, "has_local_transport", return_value=True),
            patch.object(end2, "_async_write_cloud", AsyncMock()),
        ):
            await end2.async_set_value(time(17, 30))

        params = coordinator.data["parameters"][SERIAL]
        assert params["HOLD_AC_CHARGE_END_MINUTE_1"] == (
            "30" if cloud_first else _pack(17, 30)
        )
        assert _boundary(coordinator, "ac_charge", 2, is_end=True) == time(17, 30)
        assert _boundary(coordinator, "ac_charge", 2, is_end=False) == time(13, 45)
        assert _boundary(coordinator, "ac_charge", 1, is_end=True) == time(5, 0)

        if not cloud_first:
            assert await coordinator._refresh_device_parameters(SERIAL) is True
            assert params is not coordinator.data["parameters"][SERIAL]
            assert (
                coordinator.data["parameters"][SERIAL]["HOLD_AC_CHARGE_END_MINUTE_1"]
                == "30"
            )
            assert _boundary(coordinator, "ac_charge", 2, is_end=True) == time(17, 30)
            assert _boundary(coordinator, "ac_charge", 2, is_end=False) == time(13, 45)

    async def test_partial_cloud_read_never_publishes_the_carried_alias(self, setup):
        """Finding 2: only the cloud's base range succeeds; #282 carries the
        old local dict forward and merges the fresh cloud fields over it, so
        both spellings of one setting coexist. The stale numeric alias must
        not win — with no way to tell which is fresh the value is unknown."""
        coordinator, rig = setup
        rig.link(up=False)
        rig.cloud = {
            **CLOUD_PARAMS,
            "HOLD_FORCED_CHARGE_START_HOUR": "06",
            "HOLD_FORCED_CHARGE_START_MINUTE": "45",
            "HOLD_P_TO_USER_START_DISCHG": "800",
        }
        rig.cloud_fail = {127}

        assert await coordinator._refresh_device_parameters(SERIAL) is True

        params = coordinator.data["parameters"][SERIAL]
        assert rig.inverter.parameters_complete is False
        assert params["HOLD_FORCED_CHARGE_START_HOUR"] == "06"  # fresh
        if HAS_FRESHNESS:
            # The library marks the carried local aliases superseded: they
            # are not published and the fresh cloud values win at once.
            assert "HOLD_FORCED_CHARGE_TIME_0_START" not in params
            assert _boundary(coordinator, "forced_charge", 1, is_end=False) == time(
                6, 45
            )
            assert StartDischargePowerNumber(coordinator, SERIAL).native_value == 800
            assert await coordinator._refresh_device_parameters(SERIAL) is True
            assert _boundary(coordinator, "forced_charge", 1, is_end=False) == time(
                6, 45
            )
        else:
            assert params["HOLD_FORCED_CHARGE_TIME_0_START"] == _pack(2, 0)  # carried
            assert _boundary(coordinator, "forced_charge", 1, is_end=False) is None
            assert StartDischargePowerNumber(coordinator, SERIAL).native_value is None
            # The retry keeps failing that range: still unknown, never stale.
            assert await coordinator._refresh_device_parameters(SERIAL) is True
            assert _boundary(coordinator, "forced_charge", 1, is_end=False) is None
        # Untouched settings whose two spellings agree stay available.
        assert _boundary(coordinator, "forced_charge", 1, is_end=True) == time(23, 59)

        # A complete read settles it on the fresh value.
        rig.cloud_fail = set()
        assert await coordinator._refresh_device_parameters(SERIAL) is True
        assert _boundary(coordinator, "forced_charge", 1, is_end=False) == time(6, 45)
        assert StartDischargePowerNumber(coordinator, SERIAL).native_value == 800

    async def test_partial_cloud_read_agreeing_spellings_stay_available(self, setup):
        coordinator, rig = setup
        rig.link(up=False)
        rig.cloud = {
            "HOLD_FORCED_CHARGE_START_HOUR": "02",
            "HOLD_FORCED_CHARGE_START_MINUTE": "00",
            "HOLD_P_TO_USER_START_DISCHG": "300",
        }
        rig.cloud_fail = {127}
        assert await coordinator._refresh_device_parameters(SERIAL) is True
        assert _boundary(coordinator, "forced_charge", 1, is_end=False) == time(2, 0)
        assert StartDischargePowerNumber(coordinator, SERIAL).native_value == 300

    async def test_partial_local_read_after_recovery_never_publishes_carried_cloud(
        self, setup
    ):
        """The reverse transition: a cloud cache, then link recovery with a
        partial local read. Neither representation may win by type."""
        coordinator, rig = setup
        await _outage_refresh(coordinator, rig)
        rig.link(up=True)
        rig.local = {
            **LOCAL_PARAMS,
            "HOLD_FORCED_CHARGE_TIME_0_START": _pack(6, 45),
            "HOLD_PTOUSER_START_DISCHARGE": 800,
        }
        rig.local_fail = {125}

        assert await coordinator._refresh_device_parameters(SERIAL) is True

        if HAS_FRESHNESS:  # the re-read local values supersede the cloud ones
            assert _boundary(coordinator, "forced_charge", 1, is_end=False) == time(
                6, 45
            )
            assert StartDischargePowerNumber(coordinator, SERIAL).native_value == 800
            assert _boundary(coordinator, "ac_charge", 2, is_end=False) == time(13, 45)
        else:
            assert _boundary(coordinator, "forced_charge", 1, is_end=False) is None
            assert StartDischargePowerNumber(coordinator, SERIAL).native_value is None

    async def test_start_discharge_seed_converges_a_cloud_cache(self, setup):
        """The Start Discharge write seeds both spellings, so a link-down
        cloud cache shows the acknowledged value instead of a disagreement."""
        coordinator, rig = setup
        await _outage_refresh(coordinator, rig)
        coordinator.client = MagicMock()
        entity = StartDischargePowerNumber(coordinator, SERIAL)
        entity.hass = MagicMock()
        entity.entity_id = "number.start_discharge"
        entity.async_write_ha_state = MagicMock()
        with (
            patch.object(coordinator, "has_local_transport", return_value=True),
            patch(
                "custom_components.eg4_web_monitor.number._write_cloud_named_parameter",
                AsyncMock(),
            ),
            patch.object(
                entity, "_refresh_related_entities", AsyncMock(return_value=False)
            ),
        ):
            await entity.async_set_native_value(500)

        params = coordinator.data["parameters"][SERIAL]
        assert params["HOLD_P_TO_USER_START_DISCHG"] == "500"
        if HAS_FRESHNESS:  # only the cache's current (cloud) spelling
            assert "HOLD_PTOUSER_START_DISCHARGE" not in params
        else:
            assert params["HOLD_PTOUSER_START_DISCHARGE"] == 500
        assert StartDischargePowerNumber(coordinator, SERIAL).native_value == 500

    def test_two_meaning_keys_are_derived_from_the_schedule_tables(self):
        """Every name that is both a local packed-register alias and a cloud
        hour/minute field is guarded — derived, not enumerated."""
        local_names = {
            key
            for spec in SCHEDULE_TIME_TYPES
            for chain in spec.local_param_keys.values()
            for key in chain
        }
        cloud_names = {
            name
            for spec in SCHEDULE_TIME_TYPES
            for window in range(1, len(spec.local_param_keys) // 2 + 1)
            for is_end in (False, True)
            for name in schedule_boundary_params(spec, window, is_end=is_end)[1:]
        }
        assert local_names & cloud_names == PARAMETER_KEYS_WITH_TWO_MEANINGS


def _age_seeds(coordinator, seconds: float) -> None:
    """Move every pending write seed's settle stamp ``seconds`` into the past."""
    stamps = coordinator._parameter_write_seed_key_stamps
    for key in stamps:
        stamps[key] -= seconds
    serial_stamps = coordinator._parameter_write_seed_stamps
    for key in serial_stamps:
        serial_stamps[key] -= seconds


async def _write_time(coordinator, schedule, window, *, is_end, value) -> None:
    entity = _writer(coordinator, schedule, window, is_end=is_end)
    with (
        patch.object(coordinator, "has_local_transport", return_value=True),
        patch.object(entity, "_async_write_cloud", AsyncMock()),
    ):
        await entity.async_set_value(value)


async def _write_start_discharge(coordinator, watts: int) -> None:
    entity = StartDischargePowerNumber(coordinator, SERIAL)
    entity.hass = MagicMock()
    entity.entity_id = "number.start_discharge"
    entity.async_write_ha_state = MagicMock()
    with (
        patch.object(coordinator, "has_local_transport", return_value=True),
        patch(
            "custom_components.eg4_web_monitor.number._write_cloud_named_parameter",
            AsyncMock(),
        ),
        patch.object(
            entity, "_refresh_related_entities", AsyncMock(return_value=False)
        ),
    ):
        await entity.async_set_native_value(watts)


@needs_freshness
class TestReviewRound3Sequences:
    """Codex round-3 review of PR #737 (F1, F2), real pylxpweb fetch with
    per-setting freshness. The fresh or acknowledged value must win — never
    unavailable after a complete read."""

    async def test_f1_two_boundaries_sharing_a_name_keep_separate_seeds(self, setup):
        """F1: local cache, link down. ACK window-1 start 02:15, then window-2
        start 14:00 — their seeds both use HOLD_AC_CHARGE_START_HOUR_1 (reg
        68's local name, window 2's cloud hour). The link recovers and a
        complete local read lands inside the settle window with the
        pre-propagation registers: both acknowledged values are kept."""
        coordinator, rig = setup
        rig.link(up=False)
        coordinator.client = MagicMock()
        await _write_time(coordinator, "ac_charge", 1, is_end=False, value=time(2, 15))
        await _write_time(coordinator, "ac_charge", 2, is_end=False, value=time(14, 0))

        rig.link(up=True)
        assert await coordinator._refresh_device_parameters(SERIAL) is True
        coordinator._overlay_parameter_write_seeds(coordinator.data)

        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(2, 15)
        assert _boundary(coordinator, "ac_charge", 2, is_end=False) == time(14, 0)
        assert _boundary(coordinator, "ac_charge", 1, is_end=True) == time(5, 0)

        # The registers catch up: the seeds confirm and later retire.
        rig.local = {
            **LOCAL_PARAMS,
            "HOLD_AC_CHARGE_START_HOUR_1": _pack(2, 15),
            "HOLD_AC_CHARGE_END_HOUR_1": _pack(14, 0),
        }
        assert await coordinator._refresh_device_parameters(SERIAL) is True
        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(2, 15)
        assert _boundary(coordinator, "ac_charge", 2, is_end=False) == time(14, 0)

    async def test_f1_reverse_order_in_a_cloud_cache(self, setup):
        """F1 reverse: cloud cache, ACK window 2 then window 1, complete cloud
        read inside the settle window with pre-propagation values."""
        coordinator, rig = setup
        await _outage_refresh(coordinator, rig)
        coordinator.client = MagicMock()
        await _write_time(coordinator, "ac_charge", 2, is_end=False, value=time(14, 0))
        await _write_time(coordinator, "ac_charge", 1, is_end=False, value=time(2, 15))

        assert await coordinator._refresh_device_parameters(SERIAL) is True
        coordinator._overlay_parameter_write_seeds(coordinator.data)

        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(2, 15)
        assert _boundary(coordinator, "ac_charge", 2, is_end=False) == time(14, 0)

    async def test_f2_complete_read_after_settle_shows_the_fresh_schedule(self, setup):
        """F2: cloud cache, link down, ACK window-1 start 02:15. Past the
        settle window a complete cloud read reports 06:45 (changed
        elsewhere): 06:45 is shown — no ghost alias makes it unavailable —
        and stays after the confirmation grace."""
        coordinator, rig = setup
        await _outage_refresh(coordinator, rig)
        coordinator.client = MagicMock()
        await _write_time(coordinator, "ac_charge", 1, is_end=False, value=time(2, 15))
        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(2, 15)

        _age_seeds(coordinator, 31)
        rig.cloud = {
            **CLOUD_PARAMS,
            "HOLD_AC_CHARGE_START_HOUR": "06",
            "HOLD_AC_CHARGE_START_MINUTE": "45",
        }
        assert await coordinator._refresh_device_parameters(SERIAL) is True
        coordinator._overlay_parameter_write_seeds(coordinator.data)

        assert rig.inverter.parameters_complete is True
        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(6, 45)
        assert _boundary(coordinator, "ac_charge", 2, is_end=False) == time(13, 45)

        with patch(
            "custom_components.eg4_web_monitor.coordinator.time.monotonic",
            return_value=10**9,
        ):
            coordinator._overlay_parameter_write_seeds(coordinator.data)
            assert await coordinator._refresh_device_parameters(SERIAL) is True
        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(6, 45)
        assert not coordinator._parameter_write_seeds.get(SERIAL)

    async def test_f2_start_discharge_after_settle_shows_the_fresh_value(self, setup):
        """F2, Start Discharge: ACK 800 W in a cloud cache; past the settle
        window a complete cloud read reports "900" — 900 is shown."""
        coordinator, rig = setup
        await _outage_refresh(coordinator, rig)
        coordinator.client = MagicMock()
        await _write_start_discharge(coordinator, 800)
        assert StartDischargePowerNumber(coordinator, SERIAL).native_value == 800

        _age_seeds(coordinator, 31)
        rig.cloud = {**CLOUD_PARAMS, "HOLD_P_TO_USER_START_DISCHG": "900"}
        assert await coordinator._refresh_device_parameters(SERIAL) is True
        coordinator._overlay_parameter_write_seeds(coordinator.data)

        assert StartDischargePowerNumber(coordinator, SERIAL).native_value == 900
        assert (
            "HOLD_PTOUSER_START_DISCHARGE" not in coordinator.data["parameters"][SERIAL]
        )

    async def test_seed_inside_settle_survives_a_disagreeing_complete_read(self, setup):
        """The #570 settle contract still holds per register: a complete read
        with pre-propagation values inside the window keeps the ACK."""
        coordinator, rig = setup
        await _outage_refresh(coordinator, rig)
        coordinator.client = MagicMock()
        await _write_start_discharge(coordinator, 800)
        assert await coordinator._refresh_device_parameters(SERIAL) is True
        assert StartDischargePowerNumber(coordinator, SERIAL).native_value == 800

    async def test_seed_crosses_a_format_switch_in_the_right_representation(
        self, setup
    ):
        """ACK in a local cache, then a complete cloud refill inside the
        settle window: the seed is rewritten in the cloud representation
        only, and window 2 keeps its own value."""
        coordinator, rig = setup
        rig.link(up=False)
        coordinator.client = MagicMock()
        await _write_time(coordinator, "ac_charge", 1, is_end=False, value=time(2, 15))
        await _write_start_discharge(coordinator, 800)

        assert await coordinator._refresh_device_parameters(SERIAL) is True
        coordinator._overlay_parameter_write_seeds(coordinator.data)

        params = coordinator.data["parameters"][SERIAL]
        assert (
            params["HOLD_AC_CHARGE_START_HOUR"],
            params["HOLD_AC_CHARGE_START_MINUTE"],
        ) == ("02", "15")
        assert params["HOLD_AC_CHARGE_START_HOUR_1"] == "13"
        assert "HOLD_AC_CHARGE_TIME_0_START" not in params
        assert params["HOLD_P_TO_USER_START_DISCHG"] == "800"
        assert "HOLD_PTOUSER_START_DISCHARGE" not in params
        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(2, 15)
        assert _boundary(coordinator, "ac_charge", 2, is_end=False) == time(13, 45)
        assert StartDischargePowerNumber(coordinator, SERIAL).native_value == 800

    async def test_a_replaced_dict_drops_the_metadata_path(self, setup):
        coordinator, _rig = setup
        assert coordinator.parameter_freshness(SERIAL) is not None
        coordinator.data["parameters"][SERIAL] = dict(
            coordinator.data["parameters"][SERIAL]
        )
        assert coordinator.parameter_freshness(SERIAL) is None


@needs_freshness
class TestReviewRound4Sequences:
    """Codex round-4 review of PR #737 (E1, E2), real fetch with freshness."""

    @pytest.mark.parametrize("recovered", [False, True])
    async def test_e1_failed_fetch_is_not_a_new_observation(self, setup, recovered):
        """E1: cloud cache, link down, ACK window-1 start 02:15 (and an AC
        charge power plain-key seed). Past the settle window a refresh in
        which EVERY range fails (cloud, or local after recovery) installs
        nothing; the previous snapshot must not be taken as this fetch's
        read and confirm the old values."""
        coordinator, rig = setup
        await _outage_refresh(coordinator, rig)
        coordinator.client = MagicMock()
        await _write_time(coordinator, "ac_charge", 1, is_end=False, value=time(2, 15))
        with patch.object(coordinator, "has_local_transport", return_value=True):
            await async_write_with_cloud_fallback(
                coordinator,
                SERIAL,
                "AC charge power",
                local_write=AsyncMock(),
                cloud_write=AsyncMock(),
                local_values={"HOLD_AC_CHARGE_POWER_CMD": 80},
            )
        _age_seeds(coordinator, 31)
        generation = rig.inverter.parameter_freshness.generation
        if recovered:
            rig.link(up=True)
            rig.local = TimeoutError("no response")
        else:
            rig.cloud = TimeoutError("no response")

        await coordinator._refresh_device_parameters(SERIAL)
        coordinator._overlay_parameter_write_seeds(coordinator.data)

        assert rig.inverter.parameter_freshness.generation == generation
        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(2, 15)
        assert _ac_power(coordinator) == 8.0  # plain-key seed not "observed"
        assert coordinator.has_active_parameter_write_seed(
            SERIAL, "HOLD_AC_CHARGE_START_HOUR"
        )

        # A genuinely new read after the settle window is authoritative.
        rig.link(up=False)
        rig.cloud = dict(CLOUD_PARAMS)
        assert await coordinator._refresh_device_parameters(SERIAL) is True
        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(1, 30)
        assert _ac_power(coordinator) == 7.1

    async def test_e2_invalidated_metadata_keeps_the_seed_representation(self, setup):
        """E2: cloud cache, ACK window-1 start 02:15 (register seed). The
        library dict is replaced by an equal copy (metadata invalid) and the
        next cloud fetch fails. The seed must stay in the cache's cloud form,
        never a raw alias beside the cloud fields because a transport is
        attached."""
        coordinator, rig = setup
        await _outage_refresh(coordinator, rig)
        coordinator.client = MagicMock()
        await _write_time(coordinator, "ac_charge", 1, is_end=False, value=time(2, 15))
        rig.inverter.parameters = dict(rig.inverter.parameters)
        assert rig.inverter.parameter_freshness is None
        rig.cloud = TimeoutError("no response")

        await coordinator._refresh_device_parameters(SERIAL)
        coordinator._overlay_parameter_write_seeds(coordinator.data)

        params = coordinator.data["parameters"][SERIAL]
        assert coordinator.parameter_freshness(SERIAL) is None
        assert (
            params["HOLD_AC_CHARGE_START_HOUR"],
            params["HOLD_AC_CHARGE_START_MINUTE"],
        ) == ("02", "15")
        assert "HOLD_AC_CHARGE_TIME_0_START" not in params
        assert "68" not in params
        assert params["HOLD_AC_CHARGE_START_HOUR_1"] == "13"
        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(2, 15)
        assert _boundary(coordinator, "ac_charge", 2, is_end=False) == time(13, 45)

    async def test_e1_failed_queued_refresh_does_not_confirm_older_read(self, setup):
        coordinator, rig = setup
        await _outage_refresh(coordinator, rig)
        coordinator.client = MagicMock()
        started = asyncio.Event()
        resume = asyncio.Event()

        async def hold_first_read():
            started.set()
            await resume.wait()

        async def fail_next_read():
            rig.cloud = TimeoutError("no response")

        rig.cloud_hook = hold_first_read
        first = asyncio.create_task(coordinator._refresh_device_parameters(SERIAL))
        await asyncio.wait_for(started.wait(), timeout=5)
        try:
            await _write_time(
                coordinator, "ac_charge", 1, is_end=False, value=time(2, 15)
            )
            _age_seeds(coordinator, 31)
            rig.cloud_hook = fail_next_read
            second = asyncio.create_task(coordinator._refresh_device_parameters(SERIAL))
            await _yield()
        finally:
            resume.set()
            await first
        await second
        assert rig.inverter.parameters_complete is False
        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(2, 15)

    async def test_e2_invalidated_mixed_cache_retains_acknowledged_value(self, setup):
        coordinator, rig = setup
        coordinator.client = MagicMock()
        rig.link(up=False)
        rig.cloud_fail = {127}
        await coordinator._refresh_device_parameters(SERIAL)
        await _write_start_discharge(coordinator, 800)
        entity = StartDischargePowerNumber(coordinator, SERIAL)
        assert entity.native_value == 800
        rig.inverter.parameters = dict(rig.inverter.parameters)
        assert rig.inverter.parameter_freshness is None
        rig.cloud = TimeoutError("no response")
        await coordinator._refresh_device_parameters(SERIAL)
        coordinator._overlay_parameter_write_seeds(coordinator.data)
        assert entity.native_value == 800
        assert rig.inverter.parameters["HOLD_PTOUSER_START_DISCHARGE"] == 300
        assert rig.inverter.parameters["HOLD_P_TO_USER_START_DISCHG"] == "300"

    async def test_e2_unknown_form_defers_the_seed(self, setup):
        """With no metadata and neither form readable, the seed is kept
        pending and nothing is written."""
        coordinator, _rig = setup
        params = coordinator.data["parameters"][SERIAL]
        params.pop("HOLD_AC_CHARGE_START_HOUR_1")
        assert coordinator._write_setting_seed(params, 68, _pack(2, 15), None) is False
        assert "HOLD_AC_CHARGE_TIME_0_START" not in params
        assert "68" not in params


# ── Entities on the real coordinator, plain outage ───────────────────


class TestTimeEntitiesDuringOutage:
    @pytest.mark.parametrize(
        ("schedule", "window", "is_end", "expected"),
        [
            ("ac_charge", 1, False, time(1, 30)),
            ("ac_charge", 1, True, time(5, 0)),
            ("ac_charge", 2, False, time(13, 45)),
            ("ac_charge", 2, True, time(16, 0)),
            ("forced_charge", 1, False, time(2, 0)),
            ("forced_charge", 1, True, time(23, 59)),
        ],
    )
    async def test_same_value_before_and_during_outage(
        self, setup, schedule, window, is_end, expected
    ):
        coordinator, rig = setup
        entity = _time_entity(coordinator, schedule, window, is_end=is_end)
        assert entity.native_value == expected

        await _outage_refresh(coordinator, rig)

        assert entity.native_value == expected

    def test_raw_decode_never_unpacks_a_cloud_string(self):
        """The cloud's window-2 start hour ("13") under reg 68's local name
        must not be unpacked as AC Charge window 1 (it decoded as 13:00)."""
        params = {"HOLD_AC_CHARGE_START_HOUR_1": "13"}
        assert (
            decode_schedule_boundary(
                SPECS["ac_charge"], 1, is_end=False, params=params, local_raw=True
            )
            is None
        )

    def test_packed_int_under_a_cloud_name_is_not_an_hour(self):
        """With a transport attached, window 2's cloud hour/minute names hold
        packed local registers; they must not be read as an hour/minute."""
        params = {
            "HOLD_AC_CHARGE_START_HOUR_1": _pack(1, 30),
            "HOLD_AC_CHARGE_START_MINUTE_1": _pack(5, 0),
        }
        assert (
            decode_schedule_boundary(
                SPECS["ac_charge"], 2, is_end=False, params=params, local_raw=True
            )
            is None
        )


class TestNumbersDuringOutage:
    @pytest.mark.parametrize(
        ("entity_cls", "expected"),
        [
            (ACChargePowerNumber, 7.1),
            (PVChargePowerNumber, 4),
            (ForcedDischargePowerNumber, 5.0),
            (GridSellBackPowerNumber, 12.0),
            (StartDischargePowerNumber, 300),
        ],
    )
    async def test_same_value_before_and_during_outage(
        self, setup, entity_cls, expected
    ):
        coordinator, rig = setup
        entity = entity_cls(coordinator, SERIAL)
        assert entity.native_value == expected

        await _outage_refresh(coordinator, rig)

        assert entity.native_value == expected

    async def test_mixed_cache_decodes_each_value_by_its_type(self, setup):
        """A raw write seed beside cloud strings (or a #282 partial-read
        merge across formats) still decodes in the right units per value."""
        coordinator, rig = setup
        await _outage_refresh(coordinator, rig)
        coordinator.data["parameters"][SERIAL]["HOLD_AC_CHARGE_POWER_CMD"] = 80

        assert _ac_power(coordinator) == 8.0
        assert ForcedDischargePowerNumber(coordinator, SERIAL).native_value == 5.0


class TestSwitchesDuringOutage:
    async def test_function_switch_state_survives_outage(self, setup):
        """FUNC_* bits are bools in both formats."""
        coordinator, rig = setup
        switch = EG4WorkingModeSwitch(
            coordinator, SERIAL, WORKING_MODES["ac_charge_mode"]
        )
        assert switch.is_on is True

        await _outage_refresh(coordinator, rig)

        assert switch.is_on is True

    async def test_switch_candidate_set_is_stable_across_outage(self, setup):
        coordinator, rig = setup
        before = _switch_route_signature(coordinator)

        await _outage_refresh(coordinator, rig)

        assert _switch_route_signature(coordinator) == before


# ── Writes and recovery ─────────────────────────────────────────────


class TestWritesDuringOutage:
    async def test_time_seed_does_not_clobber_cloud_window_two(self, setup):
        """A cloud-fallback write of AC Charge window-1 start must not seed
        its packed value under reg 68's local name while that key holds the
        cloud's window-2 start hour."""
        coordinator, rig = setup
        await _outage_refresh(coordinator, rig)
        coordinator.client = MagicMock()
        start1 = _time_entity(coordinator, "ac_charge", 1, is_end=False)
        start1.hass = MagicMock()
        start1.entity_id = "time.ac_charge_start_1"
        start1.async_write_ha_state = MagicMock()

        with (
            patch.object(coordinator, "has_local_transport", return_value=True),
            patch.object(start1, "_async_write_cloud", AsyncMock()),
        ):
            await start1.async_set_value(time(2, 15))

        params = coordinator.data["parameters"][SERIAL]
        assert params["HOLD_AC_CHARGE_START_HOUR_1"] == "13"
        if HAS_FRESHNESS:  # written in the cache's (cloud) representation only
            assert (
                params["HOLD_AC_CHARGE_START_HOUR"],
                params["HOLD_AC_CHARGE_START_MINUTE"],
            ) == ("02", "15")
            assert "HOLD_AC_CHARGE_TIME_0_START" not in params
        else:
            assert params["HOLD_AC_CHARGE_TIME_0_START"] == _pack(2, 15)
        assert start1.native_value == time(2, 15)
        window2 = _time_entity(coordinator, "ac_charge", 2, is_end=False)
        assert window2.native_value == time(13, 45)

    async def test_power_seed_into_cloud_cache_reads_in_kw(self, setup):
        """The raw cloud-fallback seed is self-describing (an int)."""
        coordinator, rig = setup
        await _outage_refresh(coordinator, rig)
        coordinator.client = MagicMock()

        with patch.object(coordinator, "has_local_transport", return_value=True):
            await async_write_with_cloud_fallback(
                coordinator,
                SERIAL,
                "AC charge power",
                local_write=AsyncMock(),
                cloud_write=AsyncMock(),
                local_values={"HOLD_AC_CHARGE_POWER_CMD": 80},
            )

        assert _ac_power(coordinator) == 8.0


class TestRecoveryRearm:
    @pytest.mark.parametrize(
        ("first_read_fails", "verification_fails"),
        [(True, False), (True, True), (False, False)],
    )
    async def test_recovery_verifies_edits_after_queued_failure(
        self, setup, first_read_fails, verification_fails
    ):
        """A failed verification can leave a raw, entirely local-looking cache."""
        coordinator, rig = setup
        coordinator.station = SimpleNamespace(
            all_inverters=[rig.inverter], all_mid_devices=[]
        )
        coordinator.client = rig.inverter._client
        control = coordinator.client.api.control
        control.write_parameter = AsyncMock(return_value=SimpleNamespace(success=True))
        coordinator._last_parameter_refresh = dt_util.utcnow()
        rig.link(up=False)
        coordinator._sync_transport_link_state(None)
        started = asyncio.Event()
        resume = asyncio.Event()

        async def hold_first_read():
            started.set()
            await resume.wait()

        async def fail_queued_read():
            rig.cloud = TimeoutError("verification unavailable")

        rig.cloud_hook = hold_first_read
        rig.cloud_fail = {127}
        if first_read_fails:
            rig.cloud = TimeoutError("initial read unavailable")
        first = asyncio.create_task(coordinator.async_refresh_device_parameters(SERIAL))
        await asyncio.wait_for(started.wait(), timeout=5)
        try:
            for window, value in ((1, time(2, 15)), (2, time(14, 35))):
                entity = _writer(coordinator, "ac_charge", window, is_end=False)
                await entity.async_set_value(value)
            power = ACChargePowerNumber(coordinator, SERIAL)
            power.hass = MagicMock()
            power.entity_id = "number.ac_charge_power"
            power.async_write_ha_state = MagicMock()
            rig.cloud_hook = fail_queued_read
            write = asyncio.create_task(power.async_set_native_value(4.2))
            await _yield()
            assert not write.done()
            assert control.write_parameter.await_count == 5
            _age_seeds(coordinator, 330)
        finally:
            resume.set()
        assert await first is False
        await write
        assert control.read_parameters.await_count == 6
        assert not coordinator._parameter_seed_confirmed
        assert not coordinator._parameter_seed_recheck_at
        assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(2, 15)
        assert _boundary(coordinator, "ac_charge", 2, is_end=False) == time(14, 35)
        assert _ac_power(coordinator) == 4.2
        assert not coordinator._should_refresh_parameters()

        rig.link(up=True)
        coordinator._last_parameter_attempt = dt_util.utcnow()
        coordinator._sync_transport_link_state(None)
        assert not coordinator._should_refresh_parameters()
        coordinator._last_parameter_attempt -= timedelta(minutes=3)
        assert coordinator._should_refresh_parameters()
        rig.local = {
            **LOCAL_PARAMS,
            "HOLD_AC_CHARGE_START_HOUR_1": _pack(3, 20),
            "HOLD_AC_CHARGE_END_HOUR_1": _pack(15, 30),
            "HOLD_AC_CHARGE_POWER_CMD": 7,
        }
        if verification_fails:
            rig.local = TimeoutError("recovered transport still cannot read parameters")
        rig.transport.read_named_parameters.reset_mock()
        await coordinator._hourly_parameter_refresh()
        assert rig.transport.read_named_parameters.await_count == 2
        assert control.read_parameters.await_count == 6
        if verification_fails:
            assert not coordinator._parameter_seed_confirmed
            assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(2, 15)
            assert _boundary(coordinator, "ac_charge", 2, is_end=False) == time(14, 35)
            assert _ac_power(coordinator) == 4.2
        else:
            assert _boundary(coordinator, "ac_charge", 1, is_end=False) == time(3, 20)
            assert _boundary(coordinator, "ac_charge", 2, is_end=False) == time(15, 30)
            assert _ac_power(coordinator) == 0.7
        assert _boundary(coordinator, "ac_charge", 1, is_end=True) == time(5, 0)
        assert _boundary(coordinator, "ac_charge", 2, is_end=True) == time(16, 0)
        coordinator._last_parameter_attempt -= timedelta(minutes=3)
        coordinator._parameter_backoff.clear()
        coordinator._sync_transport_link_state(None)
        assert not coordinator._should_refresh_parameters()

    @pytest.mark.parametrize("verification_fails", [True, False])
    async def test_link_recovers_before_ack(self, setup, verification_fails):
        """Recovery during a write must not lose the one verification attempt."""
        coordinator, rig = setup
        coordinator.station = SimpleNamespace(
            all_inverters=[rig.inverter], all_mid_devices=[]
        )
        coordinator.client = rig.inverter._client
        stamp = coordinator._last_parameter_refresh = dt_util.utcnow()
        sibling = "9876543210"
        coordinator.data["devices"][sibling] = {"type": "inverter"}
        coordinator._inverter_cache[sibling] = HybridInverter(
            coordinator.client, sibling, "FlexBOSS21"
        )
        rig.link(up=False)
        coordinator._sync_transport_link_state(None)

        async def acknowledge(*args):
            rig.link(up=True)
            coordinator._sync_transport_link_state(None)
            return SimpleNamespace(success=True)

        control = coordinator.client.api.control
        control.write_parameter = AsyncMock(side_effect=acknowledge)
        rig.local = TimeoutError("read failed after recovery")
        entity = _writer(coordinator, "ac_charge", 2, is_end=True)
        await entity.async_set_value(time(19, 55))
        assert control.write_parameter.await_count == 2
        assert not coordinator._parameter_seed_confirmed
        _age_seeds(coordinator, 330)
        coordinator._sync_transport_link_state(None)
        assert coordinator._should_refresh_parameters()
        if not verification_fails:
            rig.local = {**LOCAL_PARAMS, "HOLD_AC_CHARGE_END_MINUTE_1": _pack(18, 5)}
        rig.transport.read_named_parameters.reset_mock()
        await coordinator._hourly_parameter_refresh()
        assert rig.transport.read_named_parameters.await_count == 2
        control.read_parameters.assert_not_awaited()
        assert coordinator._last_parameter_refresh == stamp
        assert _boundary(coordinator, "ac_charge", 2, is_end=True) == (
            time(19, 55) if verification_fails else time(18, 5)
        )
        if verification_fails:
            assert not coordinator._parameter_seed_confirmed
        coordinator._last_parameter_attempt -= timedelta(minutes=3)
        coordinator._parameter_backoff.clear()
        coordinator._sync_transport_link_state(None)
        assert not coordinator._should_refresh_parameters()

    async def test_skipped_read_survives_seed_expiry_until_recovery(self, setup):
        """No number write, cloud refill or active seed is required for recovery."""
        coordinator, rig = setup
        coordinator.client = MagicMock()
        coordinator._last_parameter_refresh = dt_util.utcnow()
        rig.link(up=False)
        await _write_time(coordinator, "ac_charge", 2, is_end=True, value=time(18, 5))
        _age_seeds(coordinator, 1801)
        coordinator._overlay_parameter_write_seeds(coordinator.data)
        assert not coordinator._parameter_write_seeds
        coordinator._sync_transport_link_state(None)
        assert not coordinator._should_refresh_parameters()
        rig.link(up=True)
        coordinator._sync_transport_link_state(None)
        assert coordinator._should_refresh_parameters()
        await coordinator._hourly_parameter_refresh()
        assert _boundary(coordinator, "ac_charge", 2, is_end=True) == time(16, 0)

    async def test_link_recovery_with_cloud_cache_rearms_refresh(self, setup):
        coordinator, rig = setup
        await _outage_refresh(coordinator, rig)
        stamp = dt_util.utcnow()
        coordinator._last_parameter_refresh = stamp

        coordinator._sync_transport_link_state(None)  # still down
        assert coordinator._last_parameter_refresh == stamp

        rig.link(up=True)
        coordinator._sync_transport_link_state(None)
        assert coordinator._last_parameter_refresh is None

    async def test_healthy_link_with_local_cache_does_not_rearm(self, setup):
        coordinator, rig = setup
        stamp = dt_util.utcnow()
        coordinator._last_parameter_refresh = stamp
        coordinator.station = SimpleNamespace(
            all_inverters=[rig.inverter], all_mid_devices=[]
        )
        coordinator.client = rig.inverter._client
        await async_write_with_cloud_fallback(
            coordinator,
            SERIAL,
            "AC charge power",
            local_write=AsyncMock(),
            cloud_write=AsyncMock(),
            local_values={"HOLD_AC_CHARGE_POWER_CMD": 42},
            local_write_blocked_reason="cloud-only setting",
        )

        coordinator._sync_transport_link_state(None)

        assert coordinator._last_parameter_refresh == stamp
        assert not coordinator._should_refresh_parameters()
