"""EG4_OFFGRID consumption uses load-side counters, with statistics continuity (#659).

Values are the reporter's sanitized 12000XP diagnostics (identifiers removed):

* 2026-12-15 (3.5.2-beta.2, HYBRID): cached cloud ``todayUsage`` 20 and
  ``totalUsage`` 52594 (tenths of a kWh); portal 5.26 MWh.
* October attachment (3.5.1-beta.17, HYBRID): portal screenshot 4.37 MWh.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from homeassistant.components.sensor import SensorExtraStoredData
from homeassistant.core import State
from homeassistant.util import dt as dt_util
from pylxpweb.provenance import EnergyProvenance
from pylxpweb.transports.data import InverterEnergyData
from pytest_homeassistant.common import (
    MockConfigEntry,
    MockEntityPlatform,
    mock_restore_cache_with_extra_data,
)

from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.consumption_continuity import (
    CONTINUITY_STORE_KEY,
    decide_offset,
    restored_continuity,
)
from custom_components.eg4_web_monitor.coordinator_mappings import (
    _build_energy_sensor_mapping,
    _energy_balance,
    offgrid_load_energy,
)
from custom_components.eg4_web_monitor.energy_evidence import (
    consumption_evidence,
    local_daily_evidence,
)
from custom_components.eg4_web_monitor.energy_provenance import (
    OFFGRID_LOAD_KEYS,
    local_daily_sample_times,
)
from custom_components.eg4_web_monitor.sensor import EG4InverterSensor
from tests.test_parallel_group_energy_continuity import _recorded_delta

AT = datetime(2026, 12, 15, 23, 20, 41, tzinfo=UTC)
CLOUD_TOTAL_USAGE_TENTHS = 52594
CLOUD_TODAY_USAGE_TENTHS = 20
LEGACY_LIFETIME = 5865.8  # what LOCAL/HYBRID published before this fix


def _december(**overrides):
    """Local counters from the 2026-12-15 diagnostic."""
    values = {
        "pv_energy_today": 4.9,
        "discharge_energy_today": 0.1,
        "grid_import_today": 2.0,
        "charge_energy_today": 4.0,
        "grid_export_today": 0.0,
        "load_energy_today": 0.0,
        "eps_energy_today": 0.4,
        "ac_charge_energy_today": 0.4,
        "inverter_energy_today": 0.0,
        "pv_energy_total": 3755.5,
        "discharge_energy_total": 2173.8,
        "grid_import_total": 2254.3,
        "charge_energy_total": 2317.8,
        "grid_export_total": 0.0,
        "load_energy_total": 0.0,
        "eps_energy_total": 3125.5,
        "ac_charge_energy_total": 123.0,
        "inverter_energy_total": 2.6,
    }
    values.update(overrides)
    return InverterEnergyData(**values)


@pytest.mark.parametrize(
    "operands,balance,expected",
    [
        # 2026-12-15: lifetime and daily equal the paired cloud counters.
        (
            (2.6, 3125.5, 2254.3, 0.0, 123.0),
            (3755.5, 2173.8, 2254.3, 2317.8, 0.0),
            CLOUD_TOTAL_USAGE_TENTHS / 10,
        ),
        (
            (0.0, 0.4, 2.0, 0.0, 0.4),
            (4.9, 0.1, 2.0, 4.0, 0.0),
            CLOUD_TODAY_USAGE_TENTHS / 10,
        ),
        # October: 4367.2 kWh is the portal's 4.37 MWh; the balance was 4868.
        (
            (2.1, 2679.8, 1777.3, 0.0, 92.0),
            (3209.8, 1854.0, 1777.3, 1973.1, 0.0),
            4367.2,
        ),
    ],
)
def test_load_side_formula_matches_reporter_cloud_counters(operands, balance, expected):
    assert offgrid_load_energy(*operands) == pytest.approx(expected)
    # The DC-side balance includes conversion/standby losses (the #659 defect).
    assert _energy_balance(*balance) > expected


def test_missing_operand_is_unknown_not_a_drop():
    assert offgrid_load_energy(2.6, None, 2254.3, 0.0, 123.0) is None
    sensors = _build_energy_sensor_mapping(
        _december(eps_energy_total=None), "EG4_OFFGRID"
    )
    assert sensors["consumption_lifetime"] is None
    assert sensors["consumption"] == pytest.approx(2.0)


@pytest.mark.parametrize(
    "family,today,lifetime",
    [
        ("EG4_OFFGRID", 2.0, 5259.4),
        # Other families keep the existing balance unchanged.
        ("EG4_HYBRID", 3.0, LEGACY_LIFETIME),
        (None, 3.0, LEGACY_LIFETIME),
    ],
)
def test_local_mapping_selects_formula_by_family(family, today, lifetime):
    sensors = _build_energy_sensor_mapping(_december(), family)
    assert sensors["consumption"] == pytest.approx(today)
    assert sensors["consumption_lifetime"] == pytest.approx(lifetime)
    # The separate meters are unchanged.
    assert sensors["load_energy_lifetime"] == 0.0
    assert sensors["eps_energy_lifetime"] == 3125.5


def test_daily_lineage_follows_offgrid_operands():
    record = EnergyProvenance(source="local", source_id="synthetic", acquired_at=AT)
    fields = (
        "inverter_energy_today",
        "eps_energy_today",
        "grid_import_today",
        "grid_export_today",
        "ac_charge_energy_today",
    )
    data = _december(provenance=dict.fromkeys(fields, record))
    sensors = _build_energy_sensor_mapping(data, "EG4_OFFGRID")
    times = local_daily_sample_times(sensors, data, consumption_keys=OFFGRID_LOAD_KEYS)
    assert times["consumption"] == AT
    evidence = local_daily_evidence(sensors, data, consumption_keys=OFFGRID_LOAD_KEYS)
    assert evidence["consumption"]["accepted_for_daily_guard"] is True
    assert len(evidence["consumption"]["lineage"]["components"]) == 5
    # The balance operands carry no receipts here, so the old lineage rejects.
    assert "consumption" not in local_daily_sample_times(sensors, data)


def test_diagnostics_evidence_carries_every_formula_operand():
    counters = consumption_evidence(_december())["transport"]
    assert counters["inverter_energy_total"]["kwh"] == 2.6
    assert counters["inverter_energy_today"]["kwh"] == 0.0


@pytest.mark.parametrize(
    "device,raw,expected",
    [
        ({"consumption_basis": "offgrid_load"}, 5259.4, 606.4),
        ({"sensors": {"inverter_family": "EG4_OFFGRID"}}, 5259.4, 606.4),
        # No drop, or a drop larger than any formula change: no offset.
        ({"consumption_basis": "offgrid_load"}, 5900.0, 0.0),
        ({"consumption_basis": "offgrid_load"}, 1000.0, 0.0),
        # Other families never receive an offset.
        ({"sensors": {"inverter_family": "EG4_HYBRID"}}, 5259.4, 0.0),
        # An unresolved family must not finalize the decision.
        ({"sensors": {"inverter_family": "UNKNOWN"}}, 5259.4, None),
        ({"sensors": {}}, 5259.4, None),
    ],
)
def test_offset_decision(device, raw, expected):
    offset = decide_offset(
        device, "inverter", raw, LEGACY_LIFETIME, statistics_enabled=True
    )
    if expected is None:
        assert offset is None
    else:
        assert offset == pytest.approx(expected)


def test_offset_requires_statistics_and_groups_decide_immediately():
    basis = {"consumption_basis": "offgrid_load"}
    assert (
        decide_offset(basis, "inverter", 5259.4, 5865.8, statistics_enabled=False)
        == 0.0
    )
    assert (
        decide_offset({}, "parallel_group", 5259.4, 5865.8, statistics_enabled=True)
        == 0.0
    )
    assert decide_offset(
        basis, "parallel_group", 5259.4, 5865.8, statistics_enabled=True
    ) == pytest.approx(606.4)


def test_restored_continuity_record_shapes():
    legacy = SensorExtraStoredData(LEGACY_LIFETIME, "kWh").as_dict()
    assert restored_continuity(legacy, "kWh") == (0.0, LEGACY_LIFETIME)
    assert restored_continuity(legacy, "Wh") == (0.0, None)
    assert restored_continuity(None, "kWh") == (0.0, None)
    decided = {**legacy, CONTINUITY_STORE_KEY: {"offset": 606.4}}
    assert restored_continuity(decided, "kWh") == (606.4, None)
    pending = {**legacy, CONTINUITY_STORE_KEY: {"pending_baseline": 5000.0}}
    assert restored_continuity(pending, "kWh") == (0.0, 5000.0)
    for bad in ({"offset": "nan"}, {"offset": -1}, {"offset": True}):
        assert restored_continuity({**legacy, CONTINUITY_STORE_KEY: bad}, "kWh") == (
            0.0,
            None,
        )


def _sensor(hass, device, key="consumption_lifetime", device_type="inverter"):
    coord = MagicMock()
    coord.hass = hass
    coord.last_update_success = True
    coord.data = {"devices": {"SYNTH00001": device}}
    coord.get_device_info.return_value = None
    coord.entry = MockConfigEntry(domain=DOMAIN)
    sensor = EG4InverterSensor(coord, "SYNTH00001", key, device_type)
    sensor._attr_entity_registry_enabled_default = True
    sensor.entity_id = f"sensor.synthetic_{key}"
    return sensor


async def _add(hass, sensor, payload):
    if payload is not None:
        state = State(sensor.entity_id, "1", {}, last_updated=dt_util.utcnow())
        mock_restore_cache_with_extra_data(hass, [(state, payload)])
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    platform = MockEntityPlatform(hass, domain="sensor", platform_name=DOMAIN)
    platform.config_entry = entry
    await platform.async_add_entities([sensor])


def _offgrid_device(lifetime):
    return {
        "type": "inverter",
        "consumption_basis": "offgrid_load",
        "sensors": {"consumption_lifetime": lifetime, "inverter_family": "EG4_OFFGRID"},
    }


async def test_upgrade_keeps_statistics_continuous(hass):
    """The corrected counter must not register a 5.26 MWh recorder reset."""
    device = _offgrid_device(5259.4)
    sensor = _sensor(hass, device)
    legacy = SensorExtraStoredData(LEGACY_LIFETIME, "kWh").as_dict()
    await _add(hass, sensor, legacy)

    assert float(hass.states.get(sensor.entity_id).state) == pytest.approx(
        LEGACY_LIFETIME
    )
    stored = sensor.extra_restore_state_data.as_dict()
    assert stored[CONTINUITY_STORE_KEY]["offset"] == pytest.approx(606.4)

    device["sensors"]["consumption_lifetime"] = 5260.1  # +0.7 kWh consumed
    sensor.async_write_ha_state()
    assert sensor.native_value == pytest.approx(LEGACY_LIFETIME + 0.7)

    start = dt_util.utcnow().replace(second=0, microsecond=0)
    states = [
        State(sensor.entity_id, str(LEGACY_LIFETIME), _attrs(), last_updated=start),
        State(
            sensor.entity_id,
            str(sensor.native_value),
            _attrs(),
            last_updated=start + timedelta(minutes=1),
        ),
    ]
    assert await _recorded_delta(hass, states, LEGACY_LIFETIME) == pytest.approx(0.7)

    # Without continuity the same correction is recorded as a full reset.
    raw = [
        states[0],
        State(
            sensor.entity_id, "5260.1", _attrs(), last_updated=states[1].last_updated
        ),
    ]
    assert await _recorded_delta(hass, raw, LEGACY_LIFETIME) == pytest.approx(5260.1)


def _attrs():
    return {
        "state_class": "total_increasing",
        "unit_of_measurement": "kWh",
        "device_class": "energy",
    }


async def test_decided_offset_survives_restart_without_basis(hass):
    """A later CLOUD-only restart keeps the same series (cloud == formula)."""
    device = {
        "type": "inverter",
        "sensors": {"consumption_lifetime": 5262.0, "inverter_family": "EG4_OFFGRID"},
    }
    sensor = _sensor(hass, device)
    payload = {
        **SensorExtraStoredData(5868.0, "kWh").as_dict(),
        CONTINUITY_STORE_KEY: {"offset": 606.4},
    }
    await _add(hass, sensor, payload)
    assert sensor.native_value == pytest.approx(5868.4)


async def test_new_install_publishes_corrected_counter(hass):
    sensor = _sensor(hass, _offgrid_device(5259.4))
    await _add(hass, sensor, None)
    assert sensor.native_value == pytest.approx(5259.4)
    assert sensor.extra_restore_state_data.as_dict()[CONTINUITY_STORE_KEY] == {
        "offset": 0.0
    }


async def test_pending_baseline_survives_until_family_resolves(hass):
    device = {"type": "inverter", "sensors": {"consumption_lifetime": None}}
    sensor = _sensor(hass, device)
    await _add(hass, sensor, SensorExtraStoredData(LEGACY_LIFETIME, "kWh").as_dict())
    assert sensor.native_value is None
    assert sensor.extra_restore_state_data.as_dict()[CONTINUITY_STORE_KEY] == {
        "pending_baseline": LEGACY_LIFETIME
    }
    device.update(_offgrid_device(5259.4))
    assert sensor.native_value == pytest.approx(LEGACY_LIFETIME)


async def test_daily_counter_carries_no_offset(hass):
    """The daily counter resets at midnight anyway; it is never offset."""
    daily = _sensor(hass, _offgrid_device(5259.4), key="consumption")
    daily.coordinator.data["devices"]["SYNTH00001"]["sensors"]["consumption"] = 2.0
    await _add(hass, daily, SensorExtraStoredData(3.0, "kWh").as_dict())
    assert daily.native_value == 2.0
    assert CONTINUITY_STORE_KEY not in daily.extra_restore_state_data.as_dict()


async def test_grid_tied_family_receives_no_offset(hass):
    hybrid = {
        "type": "inverter",
        "sensors": {"consumption_lifetime": 5259.4, "inverter_family": "EG4_HYBRID"},
    }
    sensor = _sensor(hass, hybrid)
    await _add(hass, sensor, SensorExtraStoredData(LEGACY_LIFETIME, "kWh").as_dict())
    assert sensor.native_value == pytest.approx(5259.4)
