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
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricPotential,
)
import pytest
from pylxpweb.constants.registers import (
    REGISTER_TO_PARAM_KEYS,
    get_register_to_param_mapping,
)
from pylxpweb.parameter_freshness import ParameterFreshness

from custom_components.eg4_web_monitor.const.limits import (
    PV_START_VOLTAGE_READ_MAX,
    PV_START_VOLTAGE_READ_MIN,
)
from custom_components.eg4_web_monitor.number import VOLTAGE_NUMBER_SPECS
from custom_components.eg4_web_monitor.reported_settings import (
    CHARGE_VOLTAGE_REFERENCE,
    PV_CHARGE_PRIORITY_STOP_SOC_REPORTED,
    PV_CHARGE_PRIORITY_STOP_VOLTAGE_REPORTED,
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
REG99_CLOUD = "HOLD_LEAD_ACID_CHARGE_VOLT_REF"
REG22 = "HOLD_START_PV_VOLT"
REG75 = "HOLD_FORCED_CHG_SOC_LIMIT"
REG201_LOCAL = "201"
REG201_CLOUD = "_12K_HOLD_CHARGE_FIRST_VOLT"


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
    params = {REG99_CLOUD: "56", REG22: "140"}
    freshness = _freshness(
        ("cloud", [(0, 127, params)]),
        installed=params,
    )
    coordinator = _coordinator(params, freshness=freshness)

    reg99 = _sensor(coordinator, CHARGE_VOLTAGE_REFERENCE)
    pv = _sensor(coordinator, PV_START_VOLTAGE_REPORTED)

    assert reg99.available is True
    assert reg99.native_value == 56.0
    assert reg99.extra_state_attributes == {
        "source": "cloud",
        "register": 99,
        "reported_value": "56",
    }
    assert pv.available is True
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


@pytest.mark.parametrize("with_freshness", [False, True])
@pytest.mark.parametrize(
    ("spec", "key", "local_key", "raw", "portal", "value"),
    [
        # Portal and local values of two 12000XPs with the same settings (#725).
        (CHARGE_VOLTAGE_REFERENCE, REG99_CLOUD, REG99_LOCAL, 574, "57.4", 57.4),
        (PV_START_VOLTAGE_REPORTED, REG22, REG22, 65, "6.5", 6.5),
        # The portal page of a 12000XP and its registers (#617).
        (PV_CHARGE_PRIORITY_STOP_SOC_REPORTED, REG75, REG75, 50, "50", 50),
        (
            PV_CHARGE_PRIORITY_STOP_VOLTAGE_REPORTED,
            REG201_CLOUD,
            REG201_LOCAL,
            540,
            "54",
            54,
        ),
    ],
)
def test_portal_and_local_read_show_the_same_value(
    spec: Any,
    key: str,
    local_key: str,
    raw: int,
    portal: str,
    value: float,
    with_freshness: bool,
) -> None:
    """The portal's value and the raw word give the same reading."""
    for source, params in (("cloud", {key: portal}), ("local", {local_key: raw})):
        freshness = (
            _freshness((source, [(0, 250, params)]), installed=params)
            if with_freshness
            else None
        )
        reading = decode_reported_setting(
            params, spec, freshness=freshness, local_raw=source == "local"
        )
        assert reading is not None
        assert (reading.value, reading.source) == (value, source)
        # Always a float: a hybrid entry switches between both sources, and "50"
        # and "50.0" would be two different states.
        assert isinstance(reading.value, float)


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


@pytest.mark.parametrize("value", [140, 1400])
def test_int_is_never_read_as_cloud_volts(value: int) -> None:
    """An int is never cloud form: acknowledged write seeds put raw local
    ints into a cloud-fed cache in place (review of #781)."""
    # No freshness and a cache that is not local-raw: neither form is usable.
    assert (
        decode_reported_setting(
            {REG22: value}, PV_START_VOLTAGE_REPORTED, freshness=None, local_raw=False
        )
        is None
    )
    # The library says the register's newest read was cloud: an int is not
    # its value, whatever its magnitude.
    cloud_read = {REG22: "140"}
    installed = dict(cloud_read)
    freshness = _freshness(("cloud", [(0, 127, cloud_read)]), installed=installed)
    installed[REG22] = value  # in-place seed, as note_parameters_written does
    assert (
        decode_reported_setting(
            installed, PV_START_VOLTAGE_REPORTED, freshness=freshness, local_raw=True
        )
        is None
    )


@pytest.mark.parametrize("cloud_value", ["140x", "", "nan", "inf", "--"])
def test_cloud_strings_that_are_no_number_are_unavailable(cloud_value: str) -> None:
    assert (
        decode_reported_setting(
            {REG22: cloud_value},
            PV_START_VOLTAGE_REPORTED,
            freshness=None,
            local_raw=False,
        )
        is None
    )


def test_superseded_key_is_never_shown() -> None:
    """A newer read refreshed register 99 without returning the "99" key:
    the carried value is superseded and is not shown (#724 contract)."""
    installed = {REG99_LOCAL: 564}
    freshness = _freshness(
        ("local", [(0, 125, installed)]),
        ("local", [(90, 14, {})]),
        installed=installed,
    )
    assert freshness.register_source(99) == "local"
    assert freshness.is_current(REG99_LOCAL) is False
    coordinator = _coordinator(installed, freshness=freshness, local_raw=True)
    sensor = _sensor(coordinator, CHARGE_VOLTAGE_REFERENCE)

    assert sensor.native_value is None
    assert sensor.available is False


def test_key_without_recorded_provenance_is_not_shown() -> None:
    """With freshness, a key the library never observed (e.g. added by a
    write seed) has no provenance and is not shown."""
    read = {REG22: 1400}
    installed = dict(read)
    freshness = _freshness(("local", [(0, 125, read)]), installed=installed)
    installed[REG99_LOCAL] = 564  # added after the read; no observation
    assert freshness.observation(REG99_LOCAL) is None
    assert (
        decode_reported_setting(
            installed, CHARGE_VOLTAGE_REFERENCE, freshness=freshness, local_raw=True
        )
        is None
    )
    reading = decode_reported_setting(
        installed, PV_START_VOLTAGE_REPORTED, freshness=freshness, local_raw=True
    )
    assert reading is not None
    assert reading.value == 140.0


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
                {REG99_LOCAL: value, REG22: value, REG75: value, REG201_LOCAL: value},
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
    volt = UnitOfElectricPotential.VOLT
    for spec, unique_suffix, unit in (
        (CHARGE_VOLTAGE_REFERENCE, "register_99_charge_voltage_reference", volt),
        (PV_START_VOLTAGE_REPORTED, "reported_pv_start_voltage", volt),
        (
            PV_CHARGE_PRIORITY_STOP_SOC_REPORTED,
            "reported_pv_charge_priority_stop_soc",
            PERCENTAGE,
        ),
        (
            PV_CHARGE_PRIORITY_STOP_VOLTAGE_REPORTED,
            "reported_pv_charge_priority_stop_voltage",
            volt,
        ),
    ):
        sensor = _sensor(coordinator, spec)
        assert sensor.unique_id == f"{SERIAL}_{unique_suffix}"
        assert sensor.translation_key == unique_suffix
        assert sensor.entity_registry_enabled_default is False
        assert sensor.entity_category is EntityCategory.DIAGNOSTIC
        assert sensor.native_unit_of_measurement == unit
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
        f"{SERIAL}_reported_pv_charge_priority_stop_soc",
        f"{SERIAL}_reported_pv_charge_priority_stop_voltage",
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


def test_cloud_names_are_what_the_portal_returns() -> None:
    """The recorded portal reads decide, not pylxpweb's canonical table.

    That table has another name for register 99, which no recorded read returns.
    """
    devices = Path(__file__).parent / "fixtures/product_baseline/devices"
    single_reads: dict[int, set[str]] = {}
    names: set[str] = set()
    for path in devices.glob("*.json"):
        for start, count, values in json.loads(path.read_text())["portal"]:
            names.update(values)
            if count == 1:
                single_reads.setdefault(start, set()).update(values)
    for spec in REPORTED_SETTING_SPECS:
        assert single_reads[spec.register] == {spec.cloud_key}
    assert "HOLD_LEAD_ACID_CHARGE_VOLTAGE_REF" not in names
    assert PV_START_VOLTAGE_REPORTED.local_key == REG22


# ── Review #781 blocker: a raw write seed on a cloud-sourced cache ──────────


@pytest.fixture
def hybrid_724_entry() -> Any:
    from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
    from pytest_homeassistant.common import MockConfigEntry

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
    )
    from tests.test_issue_724_link_down_cloud_params import SERIAL as RIG_SERIAL

    return MockConfigEntry(
        domain=DOMAIN,
        title="EG4 - #781",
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
                    "serial": RIG_SERIAL,
                    "host": "192.0.2.10",
                    "port": 502,
                    "transport_type": "modbus_tcp",
                    "inverter_family": "EG4_HYBRID",
                    "model": "FlexBOSS21",
                },
            ],
        },
        options={},
        entry_id="issue_781_test",
    )


async def test_hybrid_cloud_fallback_write_seed_is_never_shown_as_cloud_volts(
    hass, hybrid_724_entry
) -> None:
    """Real coordinator + real pylxpweb HybridInverter (the #724 rig).

    A link-down refresh fills the cache from the cloud ("140", register 22
    source = cloud). A cloud-fallback write of 140 V then seeds the raw local
    form (1400) in place. The library still records register 22 as cloud, so
    the raw int must never be read as cloud volts (1400 V); the sensor shows
    140.0 or is unavailable.
    """
    from unittest.mock import AsyncMock, patch

    from custom_components.eg4_web_monitor.number import EG4VoltageNumber
    from custom_components.eg4_web_monitor.utils import (
        async_write_with_cloud_fallback,
    )
    from tests.test_issue_724_link_down_cloud_params import (
        CLOUD_PARAMS,
        LOCAL_PARAMS,
        Rig,
        _coordinator as rig_coordinator,
    )
    from tests.test_issue_724_link_down_cloud_params import SERIAL as RIG_SERIAL

    rig = Rig()
    rig.local = {**LOCAL_PARAMS, REG22: 1400, REG99_LOCAL: 550}
    rig.cloud = {**CLOUD_PARAMS, REG22: "140", REG99_CLOUD: "55"}
    rig.attach()
    coordinator = await rig_coordinator(hass, hybrid_724_entry, rig)
    pv = EG4ReportedSettingSensor(coordinator, RIG_SERIAL, PV_START_VOLTAGE_REPORTED)
    reg99 = EG4ReportedSettingSensor(coordinator, RIG_SERIAL, CHARGE_VOLTAGE_REFERENCE)
    number_spec = next(s for s in VOLTAGE_NUMBER_SPECS if s.key == "pv_start_voltage")
    number = EG4VoltageNumber(coordinator, RIG_SERIAL, number_spec)

    # Link up: a local read.
    assert await coordinator._refresh_device_parameters(RIG_SERIAL) is True
    assert (pv.native_value, reg99.native_value) == (140.0, 55.0)
    assert pv.extra_state_attributes is not None
    assert pv.extra_state_attributes["source"] == "local"

    # Link down: pylxpweb falls back to the cloud named-parameter read.
    rig.link(up=False)
    assert await coordinator._refresh_device_parameters(RIG_SERIAL) is True
    assert coordinator.data["parameters"][RIG_SERIAL][REG22] == "140"
    assert pv.native_value == 140.0
    assert pv.extra_state_attributes is not None
    assert pv.extra_state_attributes["source"] == "cloud"
    assert reg99.native_value == 55.0
    assert reg99.extra_state_attributes is not None
    assert reg99.extra_state_attributes["source"] == "cloud"

    # Cloud-fallback write of 140 V seeds the raw local form in place.
    coordinator.client = MagicMock()
    with patch.object(coordinator, "has_local_transport", return_value=True):
        await async_write_with_cloud_fallback(
            coordinator,
            RIG_SERIAL,
            "PV start voltage",
            local_write=AsyncMock(),
            cloud_write=AsyncMock(),
            local_values={REG22: 1400},
        )
    assert coordinator.data["parameters"][RIG_SERIAL][REG22] == 1400
    assert number.native_value == 140

    assert pv.native_value in (140.0, None)
    assert pv.native_value != 1400.0
    if pv.native_value is None:
        assert pv.available is False

    # The seed is re-applied over the next cloud read during the outage.
    assert await coordinator._refresh_device_parameters(RIG_SERIAL) is True
    assert pv.native_value in (140.0, None)
