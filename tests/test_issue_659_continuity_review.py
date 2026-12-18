"""Regression tests for the #659 continuity-offset review of PR #776.

Each test names the review finding it locks. Values follow the reporter's
sanitized 12000XP diagnostics (legacy lifetime 5865.8, corrected 5259.4 kWh).
"""

from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.components.sensor import SensorExtraStoredData
from homeassistant.core import State
from homeassistant.helpers.restore_state import async_get as async_get_restore_data
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import (
    MockConfigEntry,
    MockEntityPlatform,
    mock_restore_cache_with_extra_data,
)
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
    do_adhoc_statistics,
)

from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.consumption_continuity import (
    CONTINUITY_STORE_KEY,
    async_recorded_state,
)
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.sensor import EG4InverterSensor
from tests.test_consumption_evidence import _inverter, _reported_energy
from tests.test_hybrid_energy_fallback import SERIAL, cloud, coordinator
from tests.test_parallel_group_energy_continuity import _recorded_delta


@pytest.fixture
def mock_recorder_before_hass(async_setup_recorder_instance) -> None:
    """Prepare the real recorder before ``hass`` (HA's own test pattern).

    Only tests that also request ``recorder_mock`` start a recorder.
    """


LEGACY = 5865.8
CORRECTED = 5259.4
OFFSET = LEGACY - CORRECTED
ATTRS = {
    "state_class": "total_increasing",
    "unit_of_measurement": "kWh",
    "device_class": "energy",
}


def _entity(coord, serial, device_type="inverter"):
    entity = EG4InverterSensor(coord, serial, "consumption_lifetime", device_type)
    entity._attr_entity_registry_enabled_default = True
    entity.entity_id = f"sensor.review_{serial.lower()}_consumption_lifetime"
    return entity


async def _add(hass, entity, entry, native=LEGACY):
    """Seed HA's restore cache with a pre-#659 record and add the entity."""
    if native is not ...:
        state = State(entity.entity_id, str(native), ATTRS)
        payload = SensorExtraStoredData(native, "kWh").as_dict()
        mock_restore_cache_with_extra_data(hass, [(state, payload)])
    if hass.config_entries.async_get_entry(entry.entry_id) is None:
        entry.add_to_hass(hass)
    platform = MockEntityPlatform(hass, domain="sensor", platform_name=DOMAIN)
    platform.config_entry = entry
    await platform.async_add_entities([entity])


def _record(entity):
    return entity.extra_restore_state_data.as_dict()[CONTINUITY_STORE_KEY]


def _mock_coordinator(hass, devices):
    coord = MagicMock()
    coord.hass = hass
    coord.last_update_success = True
    coord.data = {"devices": devices}
    coord.get_device_info.return_value = None
    coord.entry = MockConfigEntry(domain=DOMAIN)
    return coord


def _published(hass, entity, values):
    """Return the HA states recorded for successive coordinator values."""
    start = dt_util.utcnow().replace(second=0, microsecond=0)
    return [
        State(
            entity.entity_id,
            str(value),
            ATTRS,
            last_updated=start + timedelta(minutes=i),
        )
        for i, value in enumerate(values)
    ]


# Finding 1: LOCAL records carry the family under ``features`` only.
async def test_local_grid_tied_record_finalizes_instead_of_pending_forever(hass):
    coord, entry = coordinator(hass, configured=False)
    inv = _inverter()
    inv._transport_energy = _reported_energy()
    with patch.object(
        coord,
        "_extract_inverter_features",
        return_value={"inverter_family": "EG4_HYBRID"},
    ):
        local = coord._build_local_device_data(
            inv, SERIAL, "18kPV", "test", "wifi_dongle"
        )
    assert "inverter_family" not in local["sensors"]
    assert local["consumption_basis"] == "balance"
    entity = _entity(_mock_coordinator(hass, {SERIAL: local}), SERIAL)
    await _add(hass, entity, entry, native=4868.5)
    assert _record(entity) == {"offset": 0.0}
    await coord.async_shutdown()


async def test_local_offgrid_record_carries_its_basis(hass):
    coord, entry = coordinator(hass, configured=False)
    inv = _inverter()
    inv._transport_energy = _reported_energy()
    local = coord._build_local_device_data(
        inv, SERIAL, "12000XP", "test", "wifi_dongle"
    )
    assert local["features"]["inverter_family"] == "EG4_OFFGRID"
    assert local["consumption_basis"] == "offgrid_load"
    await coord.async_shutdown()


# Finding 2: a LOCAL group with a late-resolving member.
async def test_local_group_waits_for_every_member_and_never_mixes(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={"connection_type": "local"})
    entry.add_to_hass(hass)
    coord = EG4DataUpdateCoordinator(hass, entry)
    coord.update_interval = None
    coord.get_device_info = MagicMock(return_value=None)
    coord._register_pg_device = MagicMock()
    group = "parallel_group_a"
    half_legacy, half_corrected = LEGACY / 2, CORRECTED / 2

    async def publish(first, second, growth=0.0):
        devices = {
            serial: {
                "type": "inverter",
                "parallel_number": 1,
                "consumption_basis": basis,
                "sensors": {"consumption_lifetime": value + growth / 2},
            }
            for serial, (basis, value) in (
                ("SYNTH00001", first),
                ("SYNTH00002", second),
            )
        }
        data = {"devices": devices}
        await coord._process_local_parallel_groups(data)
        coord.async_set_updated_data(data)
        return devices[group]

    await publish(("unresolved", half_legacy), ("unresolved", half_legacy))
    entity = _entity(coord, group, "parallel_group")
    await _add(hass, entity, entry)
    assert entity.native_value == pytest.approx(LEGACY)

    mixed = await publish(("offgrid_load", half_corrected), ("unresolved", half_legacy))
    assert mixed["consumption_basis"] == "unresolved"
    assert mixed["sensors"]["consumption_lifetime"] is None
    assert _record(entity) == {"pending_baseline": pytest.approx(LEGACY)}

    resolved = await publish(
        ("offgrid_load", half_corrected), ("offgrid_load", half_corrected)
    )
    assert resolved["consumption_basis"] == "offgrid_load"
    assert entity.native_value == pytest.approx(LEGACY)
    assert _record(entity) == {"offset": pytest.approx(OFFSET)}
    await publish(
        ("offgrid_load", half_corrected), ("offgrid_load", half_corrected), 0.7
    )
    published = entity.native_value
    assert published == pytest.approx(LEGACY + 0.7)
    states = _published(hass, entity, [LEGACY, published])
    assert await _recorded_delta(hass, states, LEGACY) == pytest.approx(0.7)


# Finding 3: the baseline must follow values published while unresolved.
async def test_pending_baseline_advances_with_published_legacy_values(hass):
    device = {
        "type": "inverter",
        "consumption_basis": "unresolved",
        "sensors": {"consumption_lifetime": LEGACY},
    }
    entity = _entity(_mock_coordinator(hass, {SERIAL: device}), SERIAL)
    await _add(hass, entity, MockConfigEntry(domain=DOMAIN))
    device["sensors"]["consumption_lifetime"] = 5870.0  # legacy formula grows
    entity.async_write_ha_state()
    assert entity.native_value == 5870.0
    device["consumption_basis"] = "offgrid_load"
    device["sensors"]["consumption_lifetime"] = CORRECTED + 4.2
    assert entity.native_value == pytest.approx(5870.0)
    device["sensors"]["consumption_lifetime"] = CORRECTED + 4.9
    published = entity.native_value
    assert published == pytest.approx(5870.7)
    states = _published(hass, entity, [LEGACY, 5870.0, 5870.0, published])
    assert await _recorded_delta(hass, states, LEGACY) == pytest.approx(4.9)


# Finding 4: HA's restore dump must not decide (it runs while unavailable).
async def test_restore_snapshot_never_decides_or_advances(hass):
    device = {
        "type": "inverter",
        "consumption_basis": "unresolved",
        "sensors": {"consumption_lifetime": LEGACY},
    }
    entity = _entity(_mock_coordinator(hass, {SERIAL: device}), SERIAL)
    await _add(hass, entity, MockConfigEntry(domain=DOMAIN))
    device.update(
        consumption_basis="offgrid_load",
        error="Stale local data",
        sensors={"consumption_lifetime": CORRECTED},
    )
    entity.async_write_ha_state()
    assert hass.states.get(entity.entity_id).state == "unavailable"
    stored = next(
        item
        for item in async_get_restore_data(hass).async_get_stored_states()
        if item.state.entity_id == entity.entity_id
    )
    assert stored.extra_data.as_dict()[CONTINUITY_STORE_KEY] == {
        "pending_baseline": LEGACY
    }
    assert entity._continuity_pending == LEGACY
    # The same preview reports what would be published, without deciding.
    assert stored.extra_data.as_dict()["native_value"] == pytest.approx(LEGACY)
    # A newer, higher legacy reading is not adopted by a preview either.
    device.update(
        consumption_basis="unresolved", sensors={"consumption_lifetime": 5900.0}
    )
    assert _record(entity) == {"pending_baseline": LEGACY}


# Finding 5: cloud-only records never carry a basis or an offset.
async def test_cloud_only_offgrid_rounding_dip_is_not_an_offset(hass):
    coord, entry = coordinator(hass, configured=False)
    inv = _inverter()
    inv._energy = cloud(4.2)
    data = await coord._process_inverter_object(inv)
    assert data["features"]["inverter_family"] == "EG4_OFFGRID"
    assert "consumption_basis" not in data
    lifetime = data["sensors"]["consumption_lifetime"]
    entity = _entity(_mock_coordinator(hass, {SERIAL: data}), SERIAL)
    await _add(hass, entity, entry, native=lifetime + 0.1)
    assert _record(entity) == {"offset": 0.0}
    data["sensors"]["consumption_lifetime"] = lifetime + 0.4
    assert entity.native_value == pytest.approx(lifetime + 0.4)
    await coord.async_shutdown()


# Finding 6: a pre-upgrade unknown restore state falls back to the recorder.
async def _record_statistic(hass, freezer, entity_id, state, unit="kWh"):
    """Compile one real short-term statistic from a recorded state."""
    assert await async_setup_component(hass, "sensor", {})
    now = dt_util.utcnow()
    start = now.replace(
        minute=now.minute - now.minute % 5, second=0, microsecond=0
    ) - timedelta(minutes=10)
    freezer.move_to(start + timedelta(minutes=1))
    hass.states.async_set(entity_id, state, {**ATTRS, "unit_of_measurement": unit})
    await async_wait_recording_done(hass)
    freezer.move_to(start + timedelta(minutes=6))
    do_adhoc_statistics(hass, start=start)
    await async_wait_recording_done(hass)
    # Free the entity ID, as after an HA restart, so the entity keeps it.
    hass.states.async_remove(entity_id)


async def test_recorded_state_reads_and_converts_the_compiler_baseline(
    recorder_mock, hass, freezer
):
    await _record_statistic(hass, freezer, "sensor.kwh_meter", str(LEGACY))
    assert await async_recorded_state(hass, "sensor.kwh_meter", "kWh") == pytest.approx(
        LEGACY
    )
    await _record_statistic(hass, freezer, "sensor.mwh_meter", "5.8658", unit="MWh")
    assert await async_recorded_state(hass, "sensor.mwh_meter", "kWh") == pytest.approx(
        LEGACY
    )
    assert await async_recorded_state(hass, "sensor.absent", "kWh") is None


async def test_unknown_restore_state_uses_recorded_statistic(
    recorder_mock, hass, freezer
):
    device = {
        "type": "inverter",
        "consumption_basis": "offgrid_load",
        "sensors": {"consumption_lifetime": CORRECTED},
    }
    entity = _entity(_mock_coordinator(hass, {SERIAL: device}), SERIAL)
    await _record_statistic(hass, freezer, entity.entity_id, str(LEGACY))
    await _add(hass, entity, MockConfigEntry(domain=DOMAIN), native=None)
    assert entity.native_value == pytest.approx(LEGACY)
    assert _record(entity) == {"offset": pytest.approx(OFFSET)}
    states = _published(hass, entity, [LEGACY, "unknown", entity.native_value])
    assert await _recorded_delta(hass, states, LEGACY) == pytest.approx(0)


async def test_new_entity_without_restore_or_statistics_has_no_offset(
    recorder_mock, hass
):
    device = {
        "type": "inverter",
        "consumption_basis": "offgrid_load",
        "sensors": {"consumption_lifetime": CORRECTED},
    }
    entity = _entity(_mock_coordinator(hass, {SERIAL: device}), SERIAL)
    await _add(hass, entity, MockConfigEntry(domain=DOMAIN), native=...)
    assert entity.native_value == pytest.approx(CORRECTED)
    assert _record(entity) == {"offset": 0.0}
