"""Diagnostics distinguish captured time from retained acquisition evidence."""

from datetime import UTC, datetime, timedelta, timezone
import json
from unittest.mock import patch

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.diagnostics import (
    _jsonable,
    async_get_config_entry_diagnostics,
)
from custom_components.eg4_web_monitor.sensor import EG4InverterSensor


def test_only_aware_datetimes_become_acquisition_strings():
    """A timezone must be known before a timestamp can support local-day claims."""
    acquired = datetime(2026, 10, 25, 23, 59, 58, 123456, timezone(timedelta(hours=-7)))
    assert _jsonable(acquired) == "2026-10-25T23:59:58.123456-07:00"
    assert _jsonable(acquired.replace(tzinfo=None)) == "<datetime>"
    assert _jsonable(object()) == "<object>"


async def test_expirations_are_bounded_detached_and_aliased(hass, freezer):
    entry = MockConfigEntry(
        domain=DOMAIN, data={"connection_type": "local", "plant_id": "2026"}
    )
    entry.add_to_hass(hass)
    coordinator = EG4DataUpdateCoordinator(hass, entry)
    entry.runtime_data = coordinator
    serial = "PRIVATE0101"
    device = {"sensors": {"yield": 14.3}, "energy_sample_times": {}}
    coordinator.data = {"devices": {serial: device}}
    sensor = EG4InverterSensor(coordinator, serial, "yield")
    acquired = datetime(2026, 1, 1, 12, tzinfo=UTC)
    decided = acquired + timedelta(minutes=5)
    freezer.move_to(decided)
    assert sensor.native_value == 14.3
    device["energy_sample_times"]["yield"] = acquired
    assert sensor.native_value == 14.3
    first = await async_get_config_entry_diagnostics(hass, entry)
    (initial,) = first["coordinator"]["daily_guard_expirations"]
    assert initial["reason"] == "undated_baseline"
    assert initial["expired_at"] == decided.isoformat()
    assert initial["sample_at"] == dt_util.as_local(acquired).isoformat()
    assert initial["device"] == "SN_1"
    assert "daily_guard_expirations" not in coordinator.data
    initial["sensor_key"] = "tampered"
    freezer.tick(timedelta(minutes=1))
    second = await async_get_config_entry_diagnostics(hass, entry)
    (retained,) = second["coordinator"]["daily_guard_expirations"]
    assert retained["sensor_key"] == "yield"
    assert retained["expired_at"] == decided.isoformat()
    assert serial not in json.dumps(second)

    limit = coordinator.daily_guard_expirations.maxlen
    assert 0 < limit <= 128
    for day in range(1, limit + 2):
        stamp = acquired + timedelta(days=day)
        freezer.move_to(stamp)
        device["energy_sample_times"]["yield"] = stamp
        assert sensor.native_value == 14.3
    coordinator.data = {"devices": {}}
    final = await async_get_config_entry_diagnostics(hass, entry)
    events = final["coordinator"]["daily_guard_expirations"]
    assert len(events) == limit
    assert (
        events[0]["sample_at"]
        == dt_util.as_local(acquired + timedelta(days=2)).isoformat()
    )
    assert all(
        event["reason"] == "day_advance" and event["device"] is None for event in events
    )
    assert serial not in json.dumps(final)
    await coordinator.async_shutdown()


@pytest.mark.parametrize("plant_id", ["12345", "2026", "123456"])
async def test_repeated_downloads_do_not_refresh_cached_acquisition(hass, plant_id):
    """Downloads on opposite sides of midnight keep the original sample age."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "connection_type": "http",
            "plant_id": plant_id,
            "username": "synthetic_user",
            "password": "synthetic_password",
        },
    )
    entry.add_to_hass(hass)
    coordinator = EG4DataUpdateCoordinator(hass, entry)
    entry.runtime_data = coordinator
    acquired = datetime(2026, 10, 26, 6, 59, 0, 123456, tzinfo=UTC)
    coordinator.data = {
        "devices": {
            "SYNTH00101": {
                "sensors": {"yield": 12.3},
                "plant_reference": f"station_{plant_id}",
                "energy_sample_times": {"yield": acquired},
                "energy_evidence": {
                    "yield": {
                        "value": 12.3,
                        "lineage": {"source": "local", "acquired_at": acquired},
                    }
                },
            }
        }
    }
    before = datetime(2026, 10, 26, 6, 59, 30, tzinfo=UTC)
    after = datetime(2026, 10, 26, 7, 1, tzinfo=UTC)
    results = []
    for captured in (before, after):
        with patch("homeassistant.util.dt.utcnow", return_value=captured):
            results.append(await async_get_config_entry_diagnostics(hass, entry))

    assert results[0]["captured_at"] == before.isoformat()
    assert results[1]["captured_at"] == after.isoformat()
    assert results[0]["coordinator"]["data"] == results[1]["coordinator"]["data"]
    device = results[1]["coordinator"]["data"]["devices"]["SN_1"]
    assert device["energy_sample_times"]["yield"] == acquired.isoformat()
    assert (
        device["energy_evidence"]["yield"]["lineage"]["acquired_at"]
        == acquired.isoformat()
    )
    assert device["sensors"]["yield"] == 12.3
    assert device["plant_reference"] == "station_PLANT_1"
    assert "SYNTH00101" not in json.dumps(results)
    assert (
        coordinator.data["devices"]["SYNTH00101"]["energy_sample_times"]["yield"]
        is acquired
    )
