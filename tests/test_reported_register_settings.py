"""Read-only reported holding-register settings (#626 register 99, #617 reg 22).

Both sensors show a holding register as the device or portal reported it,
decoded by the representation the parameter cache actually holds (a raw local
register int or a cloud named-parameter string), and nothing else:

* unknown or ambiguous provenance, or no value, is unavailable — never a
  guessed value;
* the PV start voltage is shown even outside the PV Start Voltage number's
  90..500 V display window, flagged by ``outside_control_range``;
* neither sensor has a write path, and the PV Start Voltage number keeps its
  range and write route.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from homeassistant.components.number import NumberEntity
from homeassistant.const import EntityCategory, UnitOfElectricPotential
import pytest
from pylxpweb.constants.registers import (
    REGISTER_TO_PARAM_KEYS,
    get_register_to_param_mapping,
)
from pylxpweb.parameter_freshness import ParameterFreshness
from pylxpweb.registers.inverter_holding import BY_API_KEY as HOLDING_BY_API_KEY

from custom_components.eg4_web_monitor.const.limits import (
    PV_START_VOLTAGE_READ_MAX,
    PV_START_VOLTAGE_READ_MIN,
)
from custom_components.eg4_web_monitor.number import VOLTAGE_NUMBER_SPECS
from custom_components.eg4_web_monitor.reported_settings import (
    CHARGE_VOLTAGE_REFERENCE,
    PV_START_VOLTAGE_REPORTED,
    REPORTED_SETTING_SPECS,
    decode_reported_setting,
)
from custom_components.eg4_web_monitor.sensor import (
    EG4ReportedSettingSensor,
    _create_reported_setting_sensors,
)

SERIAL = "1234567890"
COMPONENT = Path(__file__).parent.parent / "custom_components" / "eg4_web_monitor"

REG99_LOCAL = "99"
REG99_CLOUD = "HOLD_LEAD_ACID_CHARGE_VOLTAGE_REF"
REG22 = "HOLD_START_PV_VOLT"


def _freshness(
    *reads: tuple[str, list[tuple[int, int, dict[str, Any]]]],
    installed: dict[str, Any],
) -> ParameterFreshness:
    """Chain library freshness snapshots for successive reads."""
    snapshot: ParameterFreshness | None = None
    for generation, (source, ranges) in enumerate(reads, start=1):
        snapshot = ParameterFreshness.from_read(
            snapshot,
            generation=generation,
            source=source,  # type: ignore[arg-type]
            range_results=ranges,
            failed_ranges=(),
            installed=installed,
        )
    assert snapshot is not None
    return snapshot


def _coordinator(
    params: dict[str, Any] | None,
    *,
    freshness: Any = None,
    local_raw: bool = False,
) -> MagicMock:
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.get_device_info.return_value = None
    coordinator.has_http_api.return_value = True
    coordinator.has_configured_local_transport.return_value = False
    coordinator.parameter_freshness.return_value = freshness
    coordinator.params_are_local_raw.return_value = local_raw
    coordinator.data = {
        "devices": {
            SERIAL: {
                "type": "inverter",
                "model": "18kPV",
                "features": {"inverter_family": "EG4_HYBRID"},
                "sensors": {},
                "batteries": {},
            }
        },
        "parameters": {} if params is None else {SERIAL: params},
    }
    return coordinator


def _sensor(coordinator: MagicMock, spec: Any) -> EG4ReportedSettingSensor:
    return EG4ReportedSettingSensor(coordinator, SERIAL, spec)


# ── HTTP (cloud named parameters arrive as strings) ─────────────────────────


def test_http_cloud_strings_decode_as_reported_volts() -> None:
    params = {REG99_CLOUD: "56.4", REG22: "140"}
    freshness = _freshness(
        ("cloud", [(0, 127, params)]),
        installed=params,
    )
    coordinator = _coordinator(params, freshness=freshness)

    reg99 = _sensor(coordinator, CHARGE_VOLTAGE_REFERENCE)
    pv = _sensor(coordinator, PV_START_VOLTAGE_REPORTED)

    assert reg99.available is True
    assert reg99.native_value == 56.4
    assert reg99.extra_state_attributes == {
        "source": "cloud",
        "register": 99,
        "reported_value": "56.4",
    }
    assert pv.native_value == 140.0
    assert pv.extra_state_attributes == {
        "source": "cloud",
        "register": 22,
        "reported_value": "140",
        "outside_control_range": False,
        "control_range_min": PV_START_VOLTAGE_READ_MIN,
        "control_range_max": PV_START_VOLTAGE_READ_MAX,
    }


def test_http_without_freshness_uses_cloud_strings() -> None:
    """Strings only ever come from the cloud reader, so content decides."""
    params = {REG99_CLOUD: "55", REG22: "180"}
    coordinator = _coordinator(params, freshness=None, local_raw=False)

    assert _sensor(coordinator, CHARGE_VOLTAGE_REFERENCE).native_value == 55.0
    assert _sensor(coordinator, PV_START_VOLTAGE_REPORTED).native_value == 180.0


def test_cloud_reg99_decivolt_magnitude_follows_battery_voltage_convention() -> None:
    """A cloud magnitude >= 100 is decivolts, as for the reg-100 number."""
    reading = decode_reported_setting(
        {REG99_CLOUD: "564"}, CHARGE_VOLTAGE_REFERENCE, freshness=None, local_raw=False
    )
    assert reading is not None
    assert reading.value == 56.4
    assert reading.reported == "564"


# ── LOCAL (raw register ints) ───────────────────────────────────────────────


def test_local_raw_registers_divide_by_ten() -> None:
    params = {REG99_LOCAL: 564, REG22: 1400}
    coordinator = _coordinator(params, freshness=None, local_raw=True)

    reg99 = _sensor(coordinator, CHARGE_VOLTAGE_REFERENCE)
    pv = _sensor(coordinator, PV_START_VOLTAGE_REPORTED)

    assert reg99.native_value == 56.4
    assert reg99.extra_state_attributes == {
        "source": "local",
        "register": 99,
        "reported_value": 564,
    }
    assert pv.native_value == 140.0
    assert pv.extra_state_attributes is not None
    assert pv.extra_state_attributes["source"] == "local"
    assert pv.extra_state_attributes["outside_control_range"] is False


def test_int_without_freshness_on_cloud_fed_cache_is_cloud_volts() -> None:
    """A cloud-fed cache (not local raw) cannot hold a raw register int."""
    reading = decode_reported_setting(
        {REG22: 140}, PV_START_VOLTAGE_REPORTED, freshness=None, local_raw=False
    )
    assert reading is not None
    assert (reading.source, reading.value) == ("cloud", 140.0)


def test_local_read_with_library_freshness() -> None:
    params = {REG99_LOCAL: 550, REG22: 2000}
    freshness = _freshness(("local", [(0, 125, params)]), installed=params)
    coordinator = _coordinator(params, freshness=freshness, local_raw=True)

    assert _sensor(coordinator, CHARGE_VOLTAGE_REFERENCE).native_value == 55.0
    assert _sensor(coordinator, PV_START_VOLTAGE_REPORTED).native_value == 200.0


# ── HYBRID (mixed sources in one cache) ─────────────────────────────────────


def test_hybrid_mixed_sources_decode_each_register_by_its_own_source() -> None:
    """Reg 99 last read locally, reg 22 since re-read from the cloud."""
    local = {REG99_LOCAL: 564, REG22: 1400}
    cloud = {REG22: "65"}
    installed = {REG99_LOCAL: 564, REG22: "65"}
    freshness = _freshness(
        ("local", [(0, 125, local)]),
        ("cloud", [(20, 3, cloud)]),
        installed=installed,
    )
    coordinator = _coordinator(installed, freshness=freshness, local_raw=True)

    reg99 = _sensor(coordinator, CHARGE_VOLTAGE_REFERENCE)
    pv = _sensor(coordinator, PV_START_VOLTAGE_REPORTED)

    assert reg99.native_value == 56.4
    assert reg99.extra_state_attributes is not None
    assert reg99.extra_state_attributes["source"] == "local"
    # The cloud's already-scaled "65" is NOT divided again just because a
    # local transport is attached (params_are_local_raw is True here).
    assert pv.native_value == 65.0
    assert pv.extra_state_attributes is not None
    assert pv.extra_state_attributes["source"] == "cloud"
    assert pv.extra_state_attributes["outside_control_range"] is True


def test_hybrid_value_in_the_wrong_representation_is_unavailable() -> None:
    """The library says the register's newest read was cloud, but only a raw
    local alias is present: that alias is stale, so nothing is shown."""
    installed = {REG99_LOCAL: 564}
    freshness = _freshness(
        ("local", [(0, 125, installed)]),
        ("cloud", [(0, 127, {})]),
        installed=installed,
    )
    coordinator = _coordinator(installed, freshness=freshness, local_raw=True)
    sensor = _sensor(coordinator, CHARGE_VOLTAGE_REFERENCE)

    assert sensor.native_value is None
    assert sensor.available is False


def test_both_spellings_without_freshness_are_ambiguous() -> None:
    reading = decode_reported_setting(
        {REG99_LOCAL: 564, REG99_CLOUD: "55"},
        CHARGE_VOLTAGE_REFERENCE,
        freshness=None,
        local_raw=True,
    )
    assert reading is None


@pytest.mark.parametrize("value", [True, 56.4, None, "", "abc", "nan", [564]])
def test_undecodable_values_are_not_fabricated(value: Any) -> None:
    """Bools, a float in a local-raw cache, and junk strings decode to None."""
    for spec in REPORTED_SETTING_SPECS:
        assert (
            decode_reported_setting(
                {REG99_LOCAL: value, REG22: value},
                spec,
                freshness=None,
                local_raw=True,
            )
            is None
        )


# ── Missing data ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("params", [None, {}, {"HOLD_OTHER": 1}])
def test_missing_key_is_unavailable(params: dict[str, Any] | None) -> None:
    coordinator = _coordinator(params, freshness=None, local_raw=True)
    for spec in REPORTED_SETTING_SPECS:
        sensor = _sensor(coordinator, spec)
        assert sensor.available is False
        assert sensor.native_value is None
        assert sensor.extra_state_attributes is None


def test_missing_device_is_unavailable() -> None:
    coordinator = _coordinator({REG22: "140"})
    coordinator.data["devices"] = {}
    assert _sensor(coordinator, PV_START_VOLTAGE_REPORTED).available is False


# ── #617: out-of-range PV start voltage is shown, flagged ───────────────────


@pytest.mark.parametrize(
    ("params", "local_raw", "expected", "outside"),
    [
        ({REG22: "65"}, False, 65.0, True),  # the #617 12000XP report shape
        ({REG22: 650}, True, 65.0, True),  # same value, raw local decivolts
        ({REG22: "90"}, False, 90.0, False),
        ({REG22: "500"}, False, 500.0, False),
        ({REG22: "501"}, False, 501.0, True),
        ({REG22: 33768}, True, 3376.8, True),  # bit 15 set: not masked
    ],
)
def test_pv_start_voltage_outside_control_range_is_shown_and_flagged(
    params: dict[str, Any], local_raw: bool, expected: float, outside: bool
) -> None:
    coordinator = _coordinator(params, freshness=None, local_raw=local_raw)
    sensor = _sensor(coordinator, PV_START_VOLTAGE_REPORTED)

    assert sensor.available is True
    assert sensor.native_value == expected
    assert sensor.extra_state_attributes is not None
    assert sensor.extra_state_attributes["outside_control_range"] is outside


def test_pv_start_voltage_number_still_reads_unknown_out_of_range() -> None:
    """The control keeps its 90..500 V display window and write bounds."""
    spec = next(s for s in VOLTAGE_NUMBER_SPECS if s.key == "pv_start_voltage")
    assert (spec.read_value_min, spec.read_value_max) == (90, 500)
    assert (PV_START_VOLTAGE_READ_MIN, PV_START_VOLTAGE_READ_MAX) == (90, 500)
    assert (spec.min_value, spec.max_value) == (140, 500)
    assert PV_START_VOLTAGE_REPORTED.control_range == (90, 500)


# ── Entity shape: disabled, diagnostic, read-only ───────────────────────────


def test_entities_are_disabled_diagnostic_and_read_only() -> None:
    coordinator = _coordinator({REG22: "140"})
    for spec, unique_suffix in (
        (CHARGE_VOLTAGE_REFERENCE, "register_99_charge_voltage_reference"),
        (PV_START_VOLTAGE_REPORTED, "reported_pv_start_voltage"),
    ):
        sensor = _sensor(coordinator, spec)
        assert sensor.unique_id == f"{SERIAL}_{unique_suffix}"
        assert sensor.translation_key == unique_suffix
        assert sensor.entity_registry_enabled_default is False
        assert sensor.entity_category is EntityCategory.DIAGNOSTIC
        assert sensor.native_unit_of_measurement == UnitOfElectricPotential.VOLT
        assert sensor.state_class is None
        assert sensor.has_entity_name is True
        assert not isinstance(sensor, NumberEntity)
        for write_method in (
            "async_set_native_value",
            "set_native_value",
            "async_set_value",
            "_write_parameter",
            "_write_voltage_register",
        ):
            assert not hasattr(sensor, write_method), write_method
        assert "_attr_entity_id" not in vars(sensor)


def test_names_do_not_claim_the_portal_charge_voltage_limitation() -> None:
    """#626: the H99 association with the portal control is unproven."""
    for path in (
        COMPONENT / "strings.json",
        *sorted((COMPONENT / "translations").glob("*.json")),
    ):
        sensors = json.loads(path.read_text())["entity"]["sensor"]
        for spec in REPORTED_SETTING_SPECS:
            assert spec.key in sensors, path
        name = sensors[CHARGE_VOLTAGE_REFERENCE.key]["name"]
        assert "99" in name, path
        assert "limitation" not in name.lower(), path


def test_reported_setting_sensors_are_created_per_inverter() -> None:
    coordinator = _coordinator({})
    entities = _create_reported_setting_sensors(coordinator, SERIAL)

    assert all(isinstance(entity, EG4ReportedSettingSensor) for entity in entities)
    assert {entity.unique_id for entity in entities} == {
        f"{SERIAL}_register_99_charge_voltage_reference",
        f"{SERIAL}_reported_pv_start_voltage",
    }


# ── Register naming guards ──────────────────────────────────────────────────


@pytest.mark.parametrize("family", [None, "EG4_HYBRID", "EG4_OFFGRID", "LXP", "LXP_LB"])
def test_reg99_local_read_key_is_the_raw_address(family: str | None) -> None:
    """read_named_parameters emits "99" only while reg 99 has no local name.

    If pylxpweb names it, the local read key changes and this sensor would
    silently go unavailable on LOCAL/HYBRID — migrate ``local_key`` then.
    """
    assert 99 not in REGISTER_TO_PARAM_KEYS
    mapping = (
        get_register_to_param_mapping(family)
        if family
        else get_register_to_param_mapping()
    )
    assert 99 not in mapping
    assert mapping[22] == [REG22]
    assert CHARGE_VOLTAGE_REFERENCE.local_key == str(99)


def test_cloud_names_match_the_canonical_holding_table() -> None:
    assert HOLDING_BY_API_KEY[REG99_CLOUD].address == 99
    assert HOLDING_BY_API_KEY[REG22].address == 22
    assert CHARGE_VOLTAGE_REFERENCE.cloud_key == REG99_CLOUD
    assert PV_START_VOLTAGE_REPORTED.cloud_key == REG22
    assert PV_START_VOLTAGE_REPORTED.local_key == REG22
