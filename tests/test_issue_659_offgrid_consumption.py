"""A 12000XP's consumption comes from its load-side counters (#659).

The counters are from sanitized diagnostics of three 12000XP units in #659 and
#730, each compared with the portal's ``todayUsage`` / ``totalUsage``.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, Mock

import pytest
from homeassistant.components.sensor import SensorExtraStoredData
from homeassistant.core import State
from homeassistant.helpers.restore_state import async_get as async_get_restore_data
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pylxpweb.devices import ParallelGroup
from pylxpweb.provenance import EnergyProvenance
from pylxpweb.transports.data import InverterEnergyData, InverterRuntimeData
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
    Continuity,
    async_recorded_state,
    next_continuity,
    restored_continuity,
)
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.coordinator_mappings import (
    _build_energy_sensor_mapping,
    _energy_balance,
    load_side_energy,
)
from custom_components.eg4_web_monitor.energy_evidence import (
    consumption_evidence,
    local_daily_evidence,
)
from custom_components.eg4_web_monitor.energy_provenance import (
    LOAD_SIDE_KEYS,
    local_consumption_basis,
    local_daily_sample_times,
)
from custom_components.eg4_web_monitor.sensor import EG4InverterSensor
from custom_components.eg4_web_monitor.utils import apply_firmware_rules
from tests.conftest import make_real_inverter, make_transport_spec
from tests.test_consumption_evidence import _inverter, _reported_energy, know_model
from tests.test_hybrid_energy_fallback import SERIAL, cloud, coordinator
from tests.test_parallel_group_energy_continuity import _recorded_delta

AT = datetime(2026, 12, 15, 23, 20, 41, tzinfo=UTC)
BALANCE = 5865.8  # what v3.5.2 published for the first unit
LOAD_SIDE = 5259.4  # what its counters and the portal say
OFFSET = BALANCE - LOAD_SIDE
ATTRS = {
    "state_class": "total_increasing",
    "unit_of_measurement": "kWh",
    "device_class": "energy",
}


@pytest.fixture
def mock_recorder_before_hass(async_setup_recorder_instance) -> None:
    """Prepare the real recorder before ``hass`` (HA's own test pattern).

    Only tests that also request ``recorder_mock`` start a recorder.
    """


# --- Formula ---------------------------------------------------------------


@pytest.mark.parametrize(
    "counters,balance,portal",
    [
        # inverter, EPS, import, export, AC charge | PV, discharge, import,
        # charge, export | portal
        pytest.param(
            (2.6, 3125.5, 2254.3, 0.0, 123.0),
            (3755.5, 2173.8, 2254.3, 2317.8, 0.0),
            5259.4,
            id="659-lifetime",
        ),
        pytest.param(
            (0.0, 0.4, 2.0, 0.0, 0.4), (4.9, 0.1, 2.0, 4.0, 0.0), 2.0, id="659-today"
        ),
        pytest.param(
            (0.4, 7285.7, 7023.0, 0.0, 2547.2),
            (5880.7, 4752.0, 7023.0, 5064.7, 0.0),
            11761.8,
            id="730-first-lifetime",
        ),
        pytest.param(
            (0.0, 73.4, 61.0, 0.0, 26.5),
            (66.3, 57.5, 61.0, 60.4, 0.0),
            107.9,
            id="730-second-lifetime",
        ),
        pytest.param(
            (0.0, 3.2, 3.6, 0.0, 2.5),
            (2.1, 2.2, 3.6, 2.4, 0.0),
            4.3,
            id="730-second-today",
        ),
    ],
)
def test_load_side_counters_match_the_portal(counters, balance, portal):
    # The local and the cloud reading are a few minutes apart.
    assert load_side_energy(*counters) == pytest.approx(portal, abs=0.11)
    assert _energy_balance(*balance) > 1.05 * portal


@pytest.mark.parametrize("missing", range(5))
def test_missing_counter_is_unknown_not_a_drop(missing):
    counters = [2.6, 3125.5, 2254.3, 0.0, 123.0]
    counters[missing] = None
    assert load_side_energy(*counters) is None


@pytest.mark.parametrize(
    "code,firmware,basis",
    [
        (54, "ceaa-0709", "load_side"),
        (2102, "ceaa-0709", "load_side"),
        # 6000XP and SNA PRO-EU: not compared with the portal yet.
        (38, "ccaa-1515", "balance"),
        (54, "ccaa-1515", "balance"),
        (2092, "FAAB-2727", "balance"),
        # An LXP 3.6K never reports a type code (#767), and a family that was
        # guessed from the model name does not make one known.
        (0, "AAAA-221D", "balance"),
        (None, "ceaa-0709", "balance"),
        (54, "Unknown", "balance"),
    ],
)
def test_basis(code, firmware, basis):
    features = {"device_type_code": code}
    answer = apply_firmware_rules({}, SERIAL, features, firmware)["two_pv_inputs"]
    assert local_consumption_basis(answer) == basis


@pytest.mark.parametrize(
    "firmware,basis,today,lifetime",
    [
        ("ceaa-0709", "load_side", 2.4, 4367.2),
        ("ccaa-1515", "balance", 3.3, 4868.0),
        ("Unknown", "balance", 3.3, 4868.0),
    ],
)
@pytest.mark.parametrize("mode", ["local", "hybrid"])
async def test_only_a_12000xp_uses_the_load_side_counters(
    hass, mode, firmware, basis, today, lifetime
):
    coord, _ = coordinator(hass, configured=mode == "hybrid")
    inv = _inverter()
    inv._transport_energy = _reported_energy()
    know_model(coord, firmware)
    if mode == "hybrid":
        inv._transport = make_transport_spec()
        data = await coord._process_inverter_object(inv)
    else:
        data = coord._build_local_device_data(
            inv, SERIAL, "12000XP", firmware, "wifi_dongle"
        )
    assert data["features"]["inverter_family"] == "EG4_OFFGRID"
    assert data["consumption_basis"] == basis
    sensors = data["sensors"]
    assert sensors["consumption"] == pytest.approx(today)
    assert sensors["consumption_lifetime"] == pytest.approx(lifetime)
    assert sensors["eps_energy_lifetime"] == 2679.8
    await coord.async_shutdown()


def test_daily_lineage_follows_the_load_side_counters():
    record = EnergyProvenance(source="local", source_id="synthetic", acquired_at=AT)
    data = _reported_energy()
    data.provenance = dict.fromkeys(
        (
            "inverter_energy_today",
            "eps_energy_today",
            "grid_import_today",
            "grid_export_today",
            "ac_charge_energy_today",
        ),
        record,
    )
    sensors = _build_energy_sensor_mapping(data, "load_side")
    times = local_daily_sample_times(sensors, data, consumption_keys=LOAD_SIDE_KEYS)
    assert times["consumption"] == AT
    evidence = local_daily_evidence(sensors, data, consumption_keys=LOAD_SIDE_KEYS)
    assert evidence["consumption"]["accepted_for_daily_guard"] is True
    assert len(evidence["consumption"]["lineage"]["components"]) == 5
    # The counters of the balance carry no receipts here, so its lineage rejects.
    assert "consumption" not in local_daily_sample_times(sensors, data)
    counters = consumption_evidence(data)["transport"]
    assert counters["inverter_energy_total"]["kwh"] == 2.1


# --- Lifetime offset -------------------------------------------------------


def _device(lifetime, basis="load_side", **counters):
    device = {
        "type": "inverter",
        "sensors": {"consumption_lifetime": lifetime, **counters},
    }
    if basis != "cloud":
        device["consumption_basis"] = basis
    return device


def _coordinator(hass, devices):
    coord = MagicMock()
    coord.hass = hass
    coord.last_update_success = True
    coord.data = {"devices": devices}
    coord.get_device_info.return_value = None
    coord.entry = MockConfigEntry(domain=DOMAIN)
    return coord


def _sensor(coord, serial=SERIAL, key="consumption_lifetime", device_type="inverter"):
    sensor = EG4InverterSensor(coord, serial, key, device_type)
    sensor._attr_entity_registry_enabled_default = True
    sensor.entity_id = f"sensor.synthetic_{key}"
    return sensor


def _stored(native, record=None):
    payload = SensorExtraStoredData(native, "kWh").as_dict()
    return payload if record is None else {**payload, CONTINUITY_STORE_KEY: record}


async def _add(hass, sensor, payload=None):
    """Add the entity like HA does at a start, with its restore data."""
    if payload is not None:
        state = State(sensor.entity_id, str(payload["native_value"]), ATTRS)
        mock_restore_cache_with_extra_data(hass, [(state, payload)])
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    platform = MockEntityPlatform(hass, domain="sensor", platform_name=DOMAIN)
    platform.config_entry = entry
    await platform.async_add_entities([sensor])


def _record(sensor):
    return sensor.extra_restore_state_data.as_dict()[CONTINUITY_STORE_KEY]


def _entry(offset, last, basis="load_side"):
    """Return the record that the integration stores."""
    return {
        "offset": pytest.approx(offset),
        "basis": basis,
        "last": last if last is None else pytest.approx(last),
    }


async def _restart(hass, sensor, device):
    """Restart HA with other device data and return the new entity."""
    payload = sensor.extra_restore_state_data.as_dict()
    await sensor.async_remove()
    new = _sensor(
        _coordinator(hass, {sensor._serial: device}),
        sensor._serial,
        device_type=sensor._device_type,
    )
    await _add(hass, new, payload)
    return new


async def _statistics(hass, sensor, values):
    """Return the kWh that HA's compiler adds after ``values[0]``."""
    start = dt_util.utcnow().replace(second=0, microsecond=0)
    states = [
        State(
            sensor.entity_id,
            "unknown" if value is None else str(value),
            ATTRS,
            last_updated=start + timedelta(seconds=30 * i),
        )
        for i, value in enumerate(values)
    ]
    return await _recorded_delta(hass, states, values[0])


async def test_upgrade_adds_only_real_consumption(hass):
    device = _device(LOAD_SIDE)
    sensor = _sensor(_coordinator(hass, {SERIAL: device}))
    await _add(hass, sensor, _stored(BALANCE))
    values = [BALANCE, sensor.native_value]
    assert values[1] == pytest.approx(BALANCE)
    assert _record(sensor) == _entry(OFFSET, BALANCE)

    device["sensors"]["consumption_lifetime"] = LOAD_SIDE + 0.7
    values.append(sensor.native_value)
    assert await _statistics(hass, sensor, values) == pytest.approx(0.7)
    # Without the offset, HA would add the whole counter.
    without = [BALANCE, LOAD_SIDE, LOAD_SIDE + 0.7]
    assert await _statistics(hass, sensor, without) == pytest.approx(5260.1)


@pytest.mark.parametrize(
    "basis,raw,balance,expected",
    [
        ("load_side", LOAD_SIDE, 5866.0, OFFSET),
        ("load_side", LOAD_SIDE, None, OFFSET),
        # Little load, so most of the balance was losses.
        ("load_side", 2000.0, 5866.0, 3865.8),
        # The counters were reset: v3.5.2 would have started over as well.
        ("load_side", 12.0, 13.0, 0.0),
        ("load_side", 5900.0, 6500.0, 0.0),
        # The formula did not change.
        ("balance", LOAD_SIDE, 5866.0, 0.0),
        ("cloud", LOAD_SIDE, 5866.0, 0.0),
    ],
)
def test_offset_decision(basis, raw, balance, expected):
    counters = {}
    if balance is not None:
        counters = {
            "yield_lifetime": balance,
            "discharging_lifetime": 0.0,
            "grid_import_lifetime": 0.0,
            "charging_lifetime": 0.0,
            "grid_export_lifetime": 0.0,
        }
    device = _device(raw, basis, **counters)
    stored = "portal" if basis == "cloud" else basis
    assert next_continuity(Continuity(), device, raw, BALANCE) == Continuity(
        pytest.approx(expected), stored
    )


@pytest.mark.parametrize(
    "record,expected",
    [
        (None, (Continuity(), None)),
        ({}, (Continuity(), None)),
        (
            {"offset": -9.5, "basis": "balance", "last": BALANCE},
            (Continuity(-9.5, "balance"), BALANCE),
        ),
        # Malformed: decided again, from the last published value.
        (
            {"offset": "nan", "basis": "load_side", "last": BALANCE},
            (Continuity(), BALANCE),
        ),
        ({"offset": 1.0, "basis": [], "last": BALANCE}, (Continuity(), BALANCE)),
    ],
)
def test_restore_record_shapes(record, expected):
    assert restored_continuity(_stored(BALANCE, record)) == expected


async def test_offset_stays_after_a_restart_and_without_the_local_connection(hass):
    sensor = _sensor(_coordinator(hass, {SERIAL: _device(5262.0, "cloud")}))
    record = {"offset": 606.4, "basis": "load_side", "last": 5868.0}
    await _add(hass, sensor, _stored(5868.0, record))
    assert sensor.native_value == pytest.approx(5868.4)
    assert _record(sensor) == _entry(606.4, 5868.4)


@pytest.mark.parametrize("upgraded", [True, False])
async def test_one_wrong_start_adds_no_energy(hass, upgraded):
    """A wrong type code or firmware version selects the balance for a while."""
    sensor = _sensor(_coordinator(hass, {SERIAL: _device(LOAD_SIDE)}))
    await _add(hass, sensor, _stored(BALANCE) if upgraded else None)
    first = BALANCE if upgraded else LOAD_SIDE
    values = [sensor.native_value]
    assert values == [pytest.approx(first)]

    for basis, start in (("balance", BALANCE + 1), ("load_side", LOAD_SIDE + 1)):
        device = _device(start, basis)
        sensor = await _restart(hass, sensor, device)
        # Only what was used while the formula changed is missing.
        values.append(sensor.native_value)
        assert values[-1] == pytest.approx(values[-2])
        device["sensors"]["consumption_lifetime"] += 0.5
        values.append(sensor.native_value)
    assert _record(sensor) == _entry(first + 1 - LOAD_SIDE - 1.5, first + 1)
    assert await _statistics(hass, sensor, values) == pytest.approx(1.0)


async def test_second_upgrade_continues_from_the_rolled_back_version(hass):
    """v3.5.2 stores no record, and its balance has moved on."""
    sensor = _sensor(_coordinator(hass, {SERIAL: _device(5300.0)}))
    await _add(hass, sensor, _stored(5911.2))
    assert sensor.native_value == pytest.approx(5911.2)
    assert _record(sensor) == _entry(611.2, 5911.2)


@pytest.mark.parametrize("basis", ["load_side", "cloud"])
async def test_new_sensor_shows_the_portal_value(hass, basis):
    sensor = _sensor(_coordinator(hass, {SERIAL: _device(LOAD_SIDE, basis)}))
    await _add(hass, sensor)
    assert sensor.native_value == LOAD_SIDE
    stored = "portal" if basis == "cloud" else basis
    assert _record(sensor) == _entry(0.0, LOAD_SIDE, stored)


async def test_offset_ends_when_the_counters_are_reset(hass):
    """HA adds the whole value after a reset, so an offset would be false energy."""
    device = _device(LOAD_SIDE)
    sensor = _sensor(_coordinator(hass, {SERIAL: device}))
    await _add(hass, sensor, _stored(BALANCE))
    values = [sensor.native_value]
    device["sensors"]["consumption_lifetime"] = 0.3
    # The restore snapshot shows it, but leaves the decision to the next state.
    assert sensor.extra_restore_state_data.native_value == 0.3
    assert _record(sensor) == _entry(OFFSET, BALANCE)
    values.append(sensor.native_value)
    assert values[-1] == 0.3
    assert _record(sensor) == _entry(0.0, 0.3)
    assert await _statistics(hass, sensor, values) == pytest.approx(0.3)


async def test_restore_snapshot_does_not_decide(hass):
    """HA takes it every 15 minutes, also from an unavailable entity."""
    device = _device(None)
    sensor = _sensor(_coordinator(hass, {SERIAL: device}))
    await _add(hass, sensor, _stored(BALANCE))
    assert sensor.native_value is None
    device.update(_device(LOAD_SIDE), error="Stale local data")
    sensor.async_write_ha_state()
    assert hass.states.get(sensor.entity_id).state == "unavailable"
    stored = next(
        item
        for item in async_get_restore_data(hass).async_get_stored_states()
        if item.state.entity_id == sensor.entity_id
    )
    assert stored.extra_data.as_dict()[CONTINUITY_STORE_KEY] == _entry(
        0.0, BALANCE, None
    )
    del device["error"]
    assert sensor.native_value == pytest.approx(BALANCE)


async def test_daily_consumption_has_no_offset(hass):
    device = {"type": "inverter", "consumption_basis": "load_side"}
    device["sensors"] = {"consumption": 2.0}
    sensor = _sensor(_coordinator(hass, {SERIAL: device}), key="consumption")
    await _add(hass, sensor, _stored(3.0))
    assert sensor.native_value == 2.0
    assert CONTINUITY_STORE_KEY not in sensor.extra_restore_state_data.as_dict()


async def test_cloud_only_rounding_dip_is_not_an_offset(hass):
    coord, _ = coordinator(hass, configured=False)
    inv = _inverter()
    inv._energy = cloud(4.2)
    data = await coord._process_inverter_object(inv)
    await coord.async_shutdown()
    assert "consumption_basis" not in data
    lifetime = data["sensors"]["consumption_lifetime"]
    sensor = _sensor(_coordinator(hass, {SERIAL: data}))
    await _add(hass, sensor, _stored(lifetime + 0.1))
    assert _record(sensor) == _entry(0.0, lifetime + 0.1, "portal")
    data["sensors"]["consumption_lifetime"] = lifetime + 0.4
    assert sensor.native_value == pytest.approx(lifetime + 0.4)


def _snapshot(pv, discharge, grid_import, charge, inverter, eps, ac_charge):
    """Return a snapshot with these lifetime counters, and the same today."""
    counters = {
        "pv_energy": pv,
        "discharge_energy": discharge,
        "grid_import": grid_import,
        "charge_energy": charge,
        "grid_export": 0.0,
        "inverter_energy": inverter,
        "eps_energy": eps,
        "ac_charge_energy": ac_charge,
    }
    return InverterEnergyData(
        **{f"{k}_{day}": v for k, v in counters.items() for day in ("today", "total")}
    )


async def _group(hass, mode, used=0.0):
    """Build the group of the two #730 inverters like LOCAL or HYBRID does."""
    data = {"connection_type": mode, "username": "test", "password": "test"}
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    entry.add_to_hass(hass)
    coord = EG4DataUpdateCoordinator(hass, entry)
    coord.update_interval = None
    coord.get_device_info = Mock(return_value=None)
    coord._register_pg_device = Mock()
    members, devices = [], {}
    for serial, energy in (
        (
            "SYNTH00001",
            _snapshot(5880.7, 4752.0, 7023.0 + used, 5064.7, 0.4, 7285.7, 2547.2),
        ),
        ("SYNTH00002", _snapshot(66.3, 57.5, 61.0, 60.4, 0.0, 73.4, 26.5)),
    ):
        inv = make_real_inverter(serial, runtime=InverterRuntimeData(pv_total_power=1))
        inv._transport_energy = energy
        members.append(inv)
        devices[serial] = {
            "type": "inverter",
            "parallel_number": 1,
            "consumption_basis": "load_side",
            "sensors": _build_energy_sensor_mapping(energy, "load_side"),
        }
    if mode == "local":
        await coord._process_local_parallel_groups({"devices": devices})
        group = devices["parallel_group_a"]
    else:
        real = ParallelGroup(Mock(), Mock(), "A", "SYNTH00001")
        real.inverters = members
        real._energy = real._compute_energy_from_inverters()
        group = await coord._process_parallel_group_object(real)
    await coord.async_shutdown()
    return group


@pytest.mark.parametrize("modes", [("local", "hybrid"), ("hybrid", "local")])
async def test_group_is_the_same_in_local_and_hybrid(hass, modes):
    """Both modes use one entity, so they must also use one formula."""
    published = 12591.0 + 124.4  # by v3.5.2, in both modes
    group = await _group(hass, modes[0])
    assert group["sensors"]["consumption"] == pytest.approx(published)
    sensor = _sensor(
        _coordinator(hass, {"parallel_group_a": group}),
        "parallel_group_a",
        device_type="parallel_group",
    )
    await _add(hass, sensor, _stored(published))
    values = [published, sensor.native_value]
    assert CONTINUITY_STORE_KEY not in sensor.extra_restore_state_data.as_dict()

    sensor = await _restart(hass, sensor, await _group(hass, modes[1], used=1.0))
    values.append(sensor.native_value)
    assert values == pytest.approx([published, published, published + 1.0])
    assert await _statistics(hass, sensor, values) == pytest.approx(1.0)


# --- Baseline from the recorder --------------------------------------------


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


async def test_recorded_state_is_read_and_converted(recorder_mock, hass, freezer):
    for entity_id, state, unit in (
        ("sensor.kwh_meter", str(BALANCE), "kWh"),
        ("sensor.mwh_meter", "5.8658", "MWh"),
    ):
        await _record_statistic(hass, freezer, entity_id, state, unit)
        recorded = await async_recorded_state(hass, entity_id, "kWh")
        assert recorded == pytest.approx(BALANCE)
    assert await async_recorded_state(hass, "sensor.absent", "kWh") is None


async def test_unknown_at_shutdown_uses_the_recorded_statistic(
    recorder_mock, hass, freezer
):
    sensor = _sensor(_coordinator(hass, {SERIAL: _device(LOAD_SIDE)}))
    await _record_statistic(hass, freezer, sensor.entity_id, str(BALANCE))
    await _add(hass, sensor, _stored(None))
    assert sensor.native_value == pytest.approx(BALANCE)
    assert _record(sensor) == _entry(OFFSET, BALANCE)
