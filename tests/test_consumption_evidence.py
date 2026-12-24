"""Keep two distinct inverter meters inspectable without another poll (#659)."""

from datetime import timedelta
import json
from unittest.mock import AsyncMock

import pytest
from pylxpweb.provenance import EnergyProvenance, derived_provenance
from pylxpweb.transports.data import InverterEnergyData, InverterRuntimeData

from custom_components.eg4_web_monitor.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.eg4_web_monitor.energy_evidence import consumption_evidence
from custom_components.eg4_web_monitor.utils import stored_firmware_answers
from tests.conftest import make_real_inverter, make_transport_spec
from tests.test_hybrid_energy_fallback import AT, SERIAL, cloud, coordinator


def _reported_energy():
    """Only the local values come from the #659 diagnostic."""
    return InverterEnergyData(
        pv_energy_today=4.2,
        discharge_energy_today=0.1,
        grid_import_today=2,
        charge_energy_today=3,
        grid_export_today=0,
        load_energy_today=0,
        eps_energy_today=0.8,
        ac_charge_energy_today=0.4,
        inverter_energy_today=0,
        pv_energy_total=3209.8,
        discharge_energy_total=1854,
        grid_import_total=1777.3,
        charge_energy_total=1973.1,
        grid_export_total=0,
        load_energy_total=0,
        eps_energy_total=2679.8,
        ac_charge_energy_total=92,
        inverter_energy_total=2.1,
        provenance={
            "load_energy_total": EnergyProvenance(
                source="local",
                source_id="PRIVATE_ENDPOINT",
                acquired_at=AT,
            )
        },
    )


def _inverter():
    inv = make_real_inverter(
        SERIAL, "12000XP", runtime=InverterRuntimeData(pv_total_power=500)
    )
    inv.parameters = {"HOLD_DEVICE_TYPE_CODE": "2102"}
    inv.refresh = AsyncMock()
    return inv


def know_model(coord, firmware="ceaa-0709"):
    """Give the coordinator the type code and firmware like a stored entry."""
    coord._firmware_answers = stored_firmware_answers(
        [{"serial": SERIAL, "device_type_code": 2102, "firmware_version": firmware}]
    )


def test_evidence_is_bounded_and_does_not_borrow_time_or_identity():
    transport = _reported_energy()
    record = transport.provenance["load_energy_total"]
    transport.provenance["pv_energy_today"] = derived_provenance(
        "PRIVATE_SOURCE", [record, None, record]
    )
    transport.provenance["pv_energy_total"] = derived_provenance(
        "PRIVATE_SOURCE", [record] * 7
    )
    transport.eps_energy_today = float("nan")
    transport.grid_import_total = None
    transport.provenance["PRIVATE_FIELD"] = record
    evidence = consumption_evidence(transport, http_cache=cloud(5), serial="SYNTH00002")
    assert evidence["http_cache"] is None
    counters = evidence["transport"]
    assert len(counters) == 18
    assert "PRIVATE" not in str(evidence)
    assert counters["eps_energy_today"] is None
    assert counters["grid_import_total"] is None
    assert counters["pv_energy_total"]["source"] == "unknown"
    daily = counters["pv_energy_today"]
    assert daily["source"] == "derived"
    assert daily["acquired_at"] is None
    assert [item["acquired_at"] for item in daily["components"]] == [AT, None, AT]
    failed = cloud(5)
    failed.success = False
    assert (
        consumption_evidence(None, http_cache=failed, serial=SERIAL)["http_cache"]
        is None
    )


@pytest.mark.parametrize("age_minutes", [0, 240])
async def test_hybrid_preserves_distinct_cached_usage_and_transport_receipts(
    hass, age_minutes
):
    """Equal and older HTTP receipts must survive mapping, never become a meter."""
    coord, entry = coordinator(hass)
    entry.runtime_data = coord
    know_model(coord)
    inv = _inverter()
    received = AT - timedelta(minutes=age_minutes)
    usage = cloud(4.2)
    usage.todayUsage = 21
    usage.totalUsage = 43210
    usage.provenance = {
        key: EnergyProvenance(
            source="http",
            source_id="PRIVATE_PORTAL",
            field_name="PRIVATE_FIELD",
            acquired_at=received,
        )
        for key in ("todayUsage", "totalUsage")
    }
    fetch = AsyncMock(return_value=usage)
    inv._client.api.devices.get_inverter_energy = fetch
    await inv._fetch_energy_http()
    inv._transport = make_transport_spec()
    inv._transport_energy = _reported_energy()

    async def replace_snapshots(*args):
        inv._energy = cloud(2.6)
        inv._transport_energy = None

    coord._fetch_pv_string_energy = replace_snapshots
    data = await coord._process_inverter_object(inv)
    assert data["features"]["inverter_family"] == "EG4_OFFGRID"
    sensors = data["sensors"]
    # Load-side counters (#659): 0 + 0.8 + 2 - 0 - 0.4 and
    # 2.1 + 2679.8 + 1777.3 - 0 - 92, not the 3.3 / 4868 energy balance.
    assert sensors["consumption"] == pytest.approx(2.4)
    assert sensors["consumption_lifetime"] == pytest.approx(4367.2)
    assert data["consumption_basis"] == "load_side"
    assert sensors["load_energy_lifetime"] is None  # ceaa-0709 has none (#818)
    assert sensors["eps_energy_lifetime"] == 2679.8
    coord.async_set_updated_data({"devices": {SERIAL: data}})
    result = await async_get_config_entry_diagnostics(hass, entry)
    fetch.assert_awaited_once_with(SERIAL)
    assert "PRIVATE_" not in json.dumps(result, allow_nan=False)
    assert SERIAL not in json.dumps(result)
    device = next(iter(result["coordinator"]["data"]["devices"].values()))
    evidence = device["consumption_evidence"]
    assert evidence["http_cache"] == {
        "todayUsage": {"raw_tenths_kwh": 21, "acquired_at": received.isoformat()},
        "totalUsage": {"raw_tenths_kwh": 43210, "acquired_at": received.isoformat()},
    }
    transport = evidence["transport"]
    assert transport["load_energy_total"] == {
        "kwh": 0,
        "source": "local",
        "acquired_at": AT.isoformat(),
    }
    assert transport["pv_energy_total"] == {
        "kwh": 3209.8,
        "source": "unknown",
        "acquired_at": None,
    }
    assert transport["eps_energy_total"]["kwh"] == 2679.8
    assert transport["ac_charge_energy_total"]["kwh"] == 92
    await coord.async_shutdown()


async def test_cloud_and_local_only_have_distinct_sources(hass):
    coord, _ = coordinator(hass, configured=False)
    know_model(coord)
    inv = _inverter()
    inv._energy = cloud(4.2)
    data = await coord._process_inverter_object(inv)
    assert data["sensors"]["consumption"] == 5.6
    assert data["sensors"]["consumption_lifetime"] == 1000
    assert data["consumption_evidence"]["transport"] is None
    assert (
        data["consumption_evidence"]["http_cache"]["todayUsage"]["acquired_at"] is None
    )
    inv._transport_energy = _reported_energy()
    local = coord._build_local_device_data(
        inv, SERIAL, "12000XP", "ceaa-0709", "wifi_dongle"
    )
    assert local["sensors"]["consumption_lifetime"] == pytest.approx(4367.2)
    assert local["consumption_basis"] == "load_side"
    assert local["consumption_evidence"]["http_cache"] is None
    assert local["consumption_evidence"]["transport"]["load_energy_total"]["kwh"] == 0
    await coord.async_shutdown()
