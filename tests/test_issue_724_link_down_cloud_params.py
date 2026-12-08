"""Regression tests for #724: link-down cloud parameter refill decoded as raw.

HYBRID keeps the local transport attached while pylxpweb declares the link
down, and pylxpweb's link-down guard (pylxpweb#206) then refills
``inverter.parameters`` from the CLOUD: separated hour/minute fields and
kW-scaled power, as strings, under portal names. Before #724 the integration
decided raw-vs-cloud decoding from "is a transport attached" alone, so that
cloud cache was decoded as raw registers:

- AC Charge Power 7.1 kW showed 0.71 kW (÷10 applied to a kW value);
- Forced Charge/Discharge times went unavailable (raw keys absent);
- AC Charge window-1 times showed window-2 values: pylxpweb's local name for
  register 68, ``HOLD_AC_CHARGE_START_HOUR_1``, is the cloud's window-2
  start hour.

These tests drive the REAL coordinator's ``_refresh_device_parameters`` with
a pylxpweb-shaped fake inverter (real ``asyncio.Lock``), then read real
entities built on that coordinator.
"""

from __future__ import annotations

import asyncio
from datetime import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.util import dt as dt_util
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
    SCHEDULE_TIME_TYPES,
)
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.number import (
    ACChargePowerNumber,
    ForcedDischargePowerNumber,
    GridSellBackPowerNumber,
    PVChargePowerNumber,
)
from custom_components.eg4_web_monitor.const.working_modes import WORKING_MODES
from custom_components.eg4_web_monitor.switch import (
    EG4WorkingModeSwitch,
    _switch_route_signature,
)
from custom_components.eg4_web_monitor.time import (
    EG4ScheduleTimeEntity,
    decode_schedule_boundary,
)
from custom_components.eg4_web_monitor.utils import async_write_with_cloud_fallback

SERIAL = "1234A56789"
# coordinator_mixins.PARAMETER_SOURCE_* values, spelled out so this module
# still imports (and fails meaningfully) on a pre-#724 tree.
PARAMETER_SOURCE_CLOUD = "cloud"
PARAMETER_SOURCE_TRANSPORT = "transport"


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
    "FUNC_AC_CHARGE": True,
}

SPECS = {spec.key: spec for spec in SCHEDULE_TIME_TYPES}


class FakeInverter:
    """pylxpweb-shaped inverter double.

    Mirrors the parts of ``BaseInverter._fetch_parameters`` this fix relies
    on: the branch is chosen from ``transport_link_down`` after the
    parameter lock is acquired, a successful read assigns a NEW dict, a
    partial read merges fresh values over last-known ones (#282 sticky
    carry-forward), and a total failure leaves the dict untouched.
    """

    def __init__(self, parameters: dict[str, Any] | None) -> None:
        self.serial_number = SERIAL
        self.transport = object()
        self.transport_link_down = False
        self.parameters = parameters
        self.parameters_complete = True
        self._parameters_cache_lock = asyncio.Lock()
        self.local_result: dict[str, Any] | None = dict(LOCAL_PARAMS)
        self.cloud_result: dict[str, Any] | None = dict(CLOUD_PARAMS)
        self.partial = False
        self.during_fetch: Any = None
        # Properties the number entities consult on the cloud branch; None so
        # the parameter cache is what they read.
        self.ac_charge_power_limit = None
        self.pv_charge_power_limit = None
        self.forced_discharge_power = None
        self.feed_in_grid_power_kw = None

    async def _fetch_parameters(self) -> None:
        async with self._parameters_cache_lock:
            link_down = self.transport_link_down
            if self.during_fetch is not None:
                await self.during_fetch(self)
            fresh = self.cloud_result if link_down else self.local_result
            if fresh is None:
                self.parameters_complete = False
                return
            self.parameters_complete = not self.partial
            if self.partial and self.parameters:
                merged = dict(self.parameters)
                merged.update(fresh)
                fresh = merged
            self.parameters = dict(fresh)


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


@pytest.fixture
async def coordinator_and_inverter(hass, hybrid_entry):
    hybrid_entry.add_to_hass(hass)
    await repair_registry.async_initialize(hass)
    coordinator = EG4DataUpdateCoordinator(hass, hybrid_entry)
    inverter = FakeInverter(dict(LOCAL_PARAMS))
    coordinator._inverter_cache = {SERIAL: inverter}
    coordinator.data = {
        "devices": {
            SERIAL: {
                "type": "inverter",
                "model": "FlexBOSS21",
                "features": {"inverter_family": "EG4_HYBRID"},
            }
        },
        "device_info": {},
        "parameters": {SERIAL: dict(LOCAL_PARAMS)},
    }
    coordinator.async_update_listeners = MagicMock()
    return coordinator, inverter


async def _go_link_down_and_refresh(coordinator, inverter) -> bool:
    inverter.transport_link_down = True
    return await coordinator._refresh_device_parameters(SERIAL)


def _time_entity(coordinator, schedule: str, window: int, *, is_end: bool):
    return EG4ScheduleTimeEntity(
        coordinator, SERIAL, SPECS[schedule], window, is_end=is_end
    )


# ── Provenance tracking in the coordinator ───────────────────────────


class TestParameterCacheProvenance:
    async def test_link_down_cloud_refill_is_not_local_raw(
        self, coordinator_and_inverter
    ):
        coordinator, inverter = coordinator_and_inverter
        assert coordinator.params_are_local_raw(SERIAL) is True

        assert await _go_link_down_and_refresh(coordinator, inverter) is True

        assert coordinator.data["parameters"][SERIAL] == CLOUD_PARAMS
        assert coordinator._parameter_cache_source[SERIAL] == PARAMETER_SOURCE_CLOUD
        assert coordinator.params_are_local_raw(SERIAL) is False

    async def test_local_read_after_recovery_is_local_raw_again(
        self, coordinator_and_inverter
    ):
        coordinator, inverter = coordinator_and_inverter
        await _go_link_down_and_refresh(coordinator, inverter)

        inverter.transport_link_down = False
        assert await coordinator._refresh_device_parameters(SERIAL) is True

        assert coordinator.data["parameters"][SERIAL] == LOCAL_PARAMS
        assert coordinator._parameter_cache_source[SERIAL] == PARAMETER_SOURCE_TRANSPORT
        assert coordinator.params_are_local_raw(SERIAL) is True

    async def test_failed_read_keeps_previous_provenance(
        self, coordinator_and_inverter
    ):
        """No new dict means nothing was read: the old format still holds."""
        coordinator, inverter = coordinator_and_inverter
        await _go_link_down_and_refresh(coordinator, inverter)

        inverter.transport_link_down = False
        inverter.local_result = None  # every local range failed
        await coordinator._refresh_device_parameters(SERIAL)

        assert inverter.parameters == CLOUD_PARAMS
        assert coordinator.params_are_local_raw(SERIAL) is False

    async def test_partial_read_across_formats_is_discarded(
        self, coordinator_and_inverter
    ):
        """A partial cloud read merged over the local dict mixes formats:
        a raw ``HOLD_FORCED_CHARGE_TIME_0_START`` beside cloud strings. The
        read is dropped, the local-format cache kept, a retry re-armed."""
        coordinator, inverter = coordinator_and_inverter
        previous = inverter.parameters
        coordinator._last_parameter_refresh = dt_util.utcnow()
        inverter.partial = True
        inverter.cloud_result = {"HOLD_AC_CHARGE_POWER_CMD": "7.1"}

        assert await _go_link_down_and_refresh(coordinator, inverter) is False

        assert inverter.parameters is previous
        assert coordinator.data["parameters"][SERIAL] == LOCAL_PARAMS
        assert coordinator.params_are_local_raw(SERIAL) is True
        assert coordinator._last_parameter_refresh is None

    async def test_partial_read_into_untracked_dict_is_discarded(
        self, coordinator_and_inverter
    ):
        """pylxpweb can replace its dict outside the coordinator's refresh
        (feature detection, station-wide refresh). A partial local read that
        merges into such a dict of unknown format must not be published,
        even though the coordinator's last recorded source matches."""
        coordinator, inverter = coordinator_and_inverter
        await coordinator._refresh_device_parameters(SERIAL)  # local, tracked
        untracked = dict(CLOUD_PARAMS)
        inverter.parameters = untracked  # replaced behind the coordinator
        inverter.partial = True
        inverter.local_result = {"HOLD_AC_CHARGE_POWER_CMD": 71}

        assert await coordinator._refresh_device_parameters(SERIAL) is False

        assert inverter.parameters is untracked
        assert coordinator.data["parameters"][SERIAL] == LOCAL_PARAMS

    async def test_link_flip_during_contended_fetch_is_discarded(
        self, coordinator_and_inverter
    ):
        """With the parameter lock already held the branch cannot be pinned
        from the pre-fetch snapshot; a link-state change across the fetch
        makes the result's format unprovable, so it is not published."""
        coordinator, inverter = coordinator_and_inverter
        previous = inverter.parameters
        inverter.transport_link_down = True
        await inverter._parameters_cache_lock.acquire()

        async def _recover(inv: FakeInverter) -> None:
            inv.transport_link_down = False

        inverter.during_fetch = _recover
        task = asyncio.ensure_future(coordinator._refresh_device_parameters(SERIAL))
        await asyncio.sleep(0)
        inverter._parameters_cache_lock.release()

        assert await task is False
        assert inverter.parameters is previous
        assert coordinator.params_are_local_raw(SERIAL) is True

    async def test_format_switch_drops_write_seeds(self, coordinator_and_inverter):
        """A local-raw write seed must not be overlaid onto a cloud read:
        raw 71 under the shared HOLD_AC_CHARGE_POWER_CMD name reads as
        71 kW once the cache is cloud-format."""
        coordinator, inverter = coordinator_and_inverter
        coordinator.note_parameters_written(SERIAL, {"HOLD_AC_CHARGE_POWER_CMD": 71})
        assert SERIAL in coordinator._parameter_write_seeds

        await _go_link_down_and_refresh(coordinator, inverter)

        assert SERIAL not in coordinator._parameter_write_seeds
        assert coordinator.data["parameters"][SERIAL]["HOLD_AC_CHARGE_POWER_CMD"] == (
            "7.1"
        )

    async def test_setup_capability_gate_ignores_provenance(
        self, coordinator_and_inverter
    ):
        """include_configured asks whether the cache WILL be local-raw; a
        link outage must not churn the switch set (route signature)."""
        coordinator, inverter = coordinator_and_inverter
        await _go_link_down_and_refresh(coordinator, inverter)

        assert coordinator.params_are_local_raw(SERIAL) is False
        assert coordinator.params_are_local_raw(SERIAL, include_configured=True)

    async def test_link_recovery_rearms_parameter_refresh(
        self, coordinator_and_inverter
    ):
        coordinator, inverter = coordinator_and_inverter
        await _go_link_down_and_refresh(coordinator, inverter)
        coordinator._tracked_local_devices = MagicMock(return_value={SERIAL: inverter})

        stamp = dt_util.utcnow()
        coordinator._last_parameter_refresh = stamp
        coordinator._sync_transport_link_state(None)  # still down
        assert coordinator._last_parameter_refresh == stamp

        inverter.transport_link_down = False
        coordinator._sync_transport_link_state(None)
        assert coordinator._last_parameter_refresh is None

    async def test_healthy_link_with_local_cache_does_not_rearm(
        self, coordinator_and_inverter
    ):
        coordinator, inverter = coordinator_and_inverter
        await coordinator._refresh_device_parameters(SERIAL)
        coordinator._tracked_local_devices = MagicMock(return_value={SERIAL: inverter})
        stamp = dt_util.utcnow()
        coordinator._last_parameter_refresh = stamp

        coordinator._sync_transport_link_state(None)

        assert coordinator._last_parameter_refresh == stamp


# ── Entities on the real coordinator ─────────────────────────────────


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
        self, coordinator_and_inverter, schedule, window, is_end, expected
    ):
        coordinator, inverter = coordinator_and_inverter
        entity = _time_entity(coordinator, schedule, window, is_end=is_end)
        assert entity.native_value == expected

        await _go_link_down_and_refresh(coordinator, inverter)

        assert entity.native_value == expected

    def test_raw_decode_rejects_cloud_string_under_colliding_name(self):
        """Even if a cloud value reached the local-raw decoder, the cloud's
        window-2 start hour ("13") under reg 68's local name must not be
        unpacked as AC Charge window 1 (it decoded as 13:00 before)."""
        params = {"HOLD_AC_CHARGE_START_HOUR_1": "13"}
        assert (
            decode_schedule_boundary(
                SPECS["ac_charge"], 1, is_end=False, params=params, local_raw=True
            )
            is None
        )


class TestPowerNumbersDuringOutage:
    @pytest.mark.parametrize(
        ("entity_cls", "expected"),
        [
            (ACChargePowerNumber, 7.1),
            (PVChargePowerNumber, 4),
            (ForcedDischargePowerNumber, 5.0),
            (GridSellBackPowerNumber, 12.0),
        ],
    )
    async def test_same_kw_before_and_during_outage(
        self, coordinator_and_inverter, entity_cls, expected
    ):
        coordinator, inverter = coordinator_and_inverter
        entity = entity_cls(coordinator, SERIAL)
        assert entity.native_value == expected

        await _go_link_down_and_refresh(coordinator, inverter)

        assert entity.native_value == expected


class TestSwitchesDuringOutage:
    async def test_function_switch_state_survives_outage(
        self, coordinator_and_inverter
    ):
        """FUNC_* bits are bools in both formats, so switch state reads the
        same from the cloud refill."""
        coordinator, inverter = coordinator_and_inverter
        switch = EG4WorkingModeSwitch(
            coordinator, SERIAL, WORKING_MODES["ac_charge_mode"]
        )
        assert switch.is_on is True

        await _go_link_down_and_refresh(coordinator, inverter)

        assert switch.is_on is True

    async def test_switch_candidate_set_is_stable_across_outage(
        self, coordinator_and_inverter
    ):
        """The switch platform re-evaluates its candidates when this
        signature changes; a link outage must not add or remove switches."""
        coordinator, inverter = coordinator_and_inverter
        before = _switch_route_signature(coordinator)

        await _go_link_down_and_refresh(coordinator, inverter)

        assert _switch_route_signature(coordinator) == before


class TestCloudFallbackSeedDuringOutage:
    async def test_raw_seed_skipped_when_cache_is_cloud_format(
        self, coordinator_and_inverter
    ):
        """A cloud-fallback write must not merge raw 100 W units into a
        cloud-format cache (raw 80 beside kW strings reads as 80 kW)."""
        coordinator, inverter = coordinator_and_inverter
        await _go_link_down_and_refresh(coordinator, inverter)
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

        assert coordinator.data["parameters"][SERIAL]["HOLD_AC_CHARGE_POWER_CMD"] == (
            "7.1"
        )
        assert SERIAL not in coordinator._parameter_write_seeds

    async def test_raw_seed_kept_while_cache_is_still_local(
        self, coordinator_and_inverter
    ):
        """Link just went down, no cloud refill yet: the cache is still
        local-raw, so the existing convergence seed applies unchanged."""
        coordinator, inverter = coordinator_and_inverter
        inverter.transport_link_down = True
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

        assert coordinator.data["parameters"][SERIAL]["HOLD_AC_CHARGE_POWER_CMD"] == 80
