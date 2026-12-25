"""Tests for EG4 sensor entity creation and setup."""

from collections.abc import Iterable
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import (
    MockConfigEntry,
    MockEntityPlatform,
)

from custom_components.eg4_web_monitor.const import (
    DOMAIN,
    DISCHARGE_RECOVERY_SENSORS,
    HYBRID_EXCLUDED_SENSORS,
    NON_THREE_PHASE_SENSORS,
    SENSOR_TYPES,
    SPLIT_PHASE_ONLY_SENSORS,
    STATION_SENSOR_TYPES,
    THREE_PHASE_ONLY_SENSORS,
    VOLT_WATT_SENSORS,
)
from custom_components.eg4_web_monitor.sensor import (
    EG4BatteryBankSensor,
    EG4BatterySensor,
    EG4InverterSensor,
    EG4QuickChargeRemainingSensor,
    EG4ReportedSettingSensor,
    EG4SmartPortSensor,
    EG4StationSensor,
    _create_inverter_sensors,
    _create_simple_device_sensors,
    _create_station_sensors,
    _should_create_sensor,
    async_setup_entry,
)


# ── Helpers ──────────────────────────────────────────────────────────


def _mock_coordinator(
    *,
    devices: dict[str, dict[str, Any]] | None = None,
    station: dict[str, Any] | None = None,
    parameters: dict[str, Any] | None = None,
    plant_id: str = "plant_123",
) -> MagicMock:
    """Build a mock EG4DataUpdateCoordinator for sensor tests."""
    coordinator = MagicMock()
    coordinator.plant_id = plant_id
    coordinator.last_update_success = True
    coordinator.async_add_listener = MagicMock(return_value=lambda: None)
    coordinator.async_request_refresh = AsyncMock()
    coordinator.get_device_info = MagicMock(return_value=None)
    coordinator.get_battery_device_info = MagicMock(return_value=None)
    coordinator.get_battery_bank_device_info = MagicMock(return_value=None)
    # Default off so focused sensor-key tests don't pick up the Quick Charge
    # Remaining sensor; tests that want it opt in explicitly.
    coordinator.has_http_api = MagicMock(return_value=False)
    coordinator.has_configured_local_transport = MagicMock(return_value=False)

    data: dict[str, Any] = {}
    if devices is not None:
        data["devices"] = devices
    if station is not None:
        data["station"] = station
    if parameters is not None:
        data["parameters"] = parameters
    coordinator.data = data if data else None
    return coordinator


def _inverter_device(
    *,
    model: str = "FlexBOSS21",
    sensors: dict[str, Any] | None = None,
    batteries: dict[str, dict[str, Any]] | None = None,
    features: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a minimal inverter device data dict."""
    result: dict[str, Any] = {
        "type": "inverter",
        "model": model,
        "sensors": sensors or {},
        "batteries": batteries or {},
    }
    if features is not None:
        result["features"] = features
    return result


# ── _should_create_sensor ────────────────────────────────────────────


class TestShouldCreateSensor:
    """Test feature-based sensor filtering."""

    def test_no_features_creates_all(self):
        """No features dict → all sensors created (conservative fallback)."""
        assert _should_create_sensor("pv1_voltage", None) is True
        assert _should_create_sensor("grid_l2_voltage", None) is True
        assert _should_create_sensor("r_phase_voltage", None) is True

    def test_no_features_empty_dict(self):
        """Empty features dict → all sensors created."""
        assert _should_create_sensor("pv1_voltage", {}) is True

    def test_split_phase_sensor_with_support(self):
        """Topology-only sensors pass; family-sensitive sensors defer."""
        features = {"supports_split_phase": True}
        for key in SPLIT_PHASE_ONLY_SENSORS:
            expected = key not in HYBRID_EXCLUDED_SENSORS
            assert _should_create_sensor(key, features) is expected

    def test_split_phase_sensor_without_support(self):
        """Split-phase sensor skipped when device doesn't support it."""
        features = {"supports_split_phase": False}
        for key in SPLIT_PHASE_ONLY_SENSORS:
            assert _should_create_sensor(key, features) is False

    def test_three_phase_sensor_with_support(self):
        """Three-phase sensor created when device supports it."""
        features = {"supports_three_phase": True}
        for key in THREE_PHASE_ONLY_SENSORS:
            assert _should_create_sensor(key, features) is True

    def test_three_phase_sensor_without_support(self):
        """Three-phase sensor skipped when device doesn't support it."""
        features = {"supports_three_phase": False}
        for key in THREE_PHASE_ONLY_SENSORS:
            assert _should_create_sensor(key, features) is False

    def test_pv_three_string_model_creates_pv1_3_only(self):
        """A 3-string model (18kPV, FlexBOSS21) -> pv1-3, no pv4-6."""
        features = {"pv_string_count": 3}
        for key in ("pv1_voltage", "pv2_power", "pv3_current"):
            assert _should_create_sensor(key, features) is True
        for key in ("pv4_voltage", "pv5_power", "pv6_voltage"):
            assert _should_create_sensor(key, features) is False

    def test_pv_two_string_model_skips_pv3_energy_sensors(self):
        """A 2-string model creates PV1/2 energy sensors, never PV3."""
        features = {"pv_string_count": 2}
        for key in (
            "pv1_yield",
            "pv1_yield_lifetime",
            "pv2_yield",
            "pv2_yield_lifetime",
        ):
            assert _should_create_sensor(key, features) is True
        assert _should_create_sensor("pv3_yield", features) is False
        assert _should_create_sensor("pv3_yield_lifetime", features) is False

    def test_pv_zero_string_model_creates_none(self):
        """A 0-string model (battery-only / AC-coupled-only) -> no PV sensors."""
        features = {"pv_string_count": 0}
        for key in ("pv1_voltage", "pv2_power", "pv3_current", "pv4_voltage"):
            assert _should_create_sensor(key, features) is False

    def test_pv_five_string_model_creates_pv1_5(self):
        """A hypothetical 5-string model -> pv1-5, not pv6."""
        features = {"pv_string_count": 5}
        for key in ("pv1_voltage", "pv4_power", "pv5_voltage"):
            assert _should_create_sensor(key, features) is True
        assert _should_create_sensor("pv6_voltage", features) is False

    def test_pv_count_missing_defaults_to_three(self):
        """Absent pv_string_count falls back to the residential pv1-3 set."""
        features = {"supports_split_phase": True}
        for key in ("pv1_voltage", "pv3_power"):
            assert _should_create_sensor(key, features) is True
        assert _should_create_sensor("pv4_voltage", features) is False

    def test_discharge_recovery_with_support(self):
        """Discharge recovery sensor created when device supports it."""
        features = {"supports_discharge_recovery_hysteresis": True}
        for key in DISCHARGE_RECOVERY_SENSORS:
            assert _should_create_sensor(key, features) is True

    def test_discharge_recovery_without_support(self):
        """Discharge recovery sensor skipped when device doesn't support it."""
        features = {"supports_discharge_recovery_hysteresis": False}
        for key in DISCHARGE_RECOVERY_SENSORS:
            assert _should_create_sensor(key, features) is False

    def test_volt_watt_with_support(self):
        """Volt-Watt sensor created when device supports it."""
        features = {"supports_volt_watt_curve": True}
        for key in VOLT_WATT_SENSORS:
            assert _should_create_sensor(key, features) is True

    def test_volt_watt_without_support(self):
        """Volt-Watt sensor skipped when device doesn't support it."""
        features = {"supports_volt_watt_curve": False}
        for key in VOLT_WATT_SENSORS:
            assert _should_create_sensor(key, features) is False

    def test_regular_sensor_always_created(self):
        """Normal sensor created regardless of features."""
        features = {
            "supports_split_phase": False,
            "supports_three_phase": False,
            "supports_discharge_recovery_hysteresis": False,
            "supports_volt_watt_curve": False,
        }
        assert _should_create_sensor("pv1_voltage", features) is True
        assert _should_create_sensor("state_of_charge", features) is True
        assert _should_create_sensor("battery_power", features) is True

    def test_default_true_when_feature_flag_missing(self):
        """Legacy phase sensors fail open except family-sensitive EPS keys."""
        # Features dict exists but doesn't have the specific key
        features = {"some_other_feature": True}
        for key in SPLIT_PHASE_ONLY_SENSORS:
            expected = key not in HYBRID_EXCLUDED_SENSORS
            assert _should_create_sensor(key, features) is expected
        for key in THREE_PHASE_ONLY_SENSORS - {"eps_apparent_power_r"}:
            assert _should_create_sensor(key, features) is True
        assert _should_create_sensor("eps_apparent_power", features) is False
        assert _should_create_sensor("eps_apparent_power_r", features) is False

    def test_single_phase_grid_type_suppresses_all_phase_sensors(self):
        """Single-phase grid type suppresses both L1/L2 and R/S/T sensors.

        This simulates the Brazilian LXP-LB scenario (issue #121) where the
        grid_type override sets both supports_split_phase=False and
        supports_three_phase=False.
        """
        features = {
            "supports_split_phase": False,
            "supports_three_phase": False,
        }
        for key in SPLIT_PHASE_ONLY_SENSORS:
            assert _should_create_sensor(key, features) is False, (
                f"Split-phase sensor {key} should be suppressed for single-phase"
            )
        for key in THREE_PHASE_ONLY_SENSORS:
            assert _should_create_sensor(key, features) is False, (
                f"Three-phase sensor {key} should be suppressed for single-phase"
            )
        # Regular sensors still created
        assert _should_create_sensor("pv1_voltage", features) is True
        assert _should_create_sensor("battery_power", features) is True

    def test_non_three_phase_sensors_created_for_single_phase(self):
        """grid_voltage and eps_voltage should be created for single-phase."""
        features = {"supports_three_phase": False, "supports_split_phase": False}
        for key in NON_THREE_PHASE_SENSORS:
            assert _should_create_sensor(key, features) is True

    def test_non_three_phase_sensors_created_for_split_phase(self):
        """grid_voltage and eps_voltage should be created for split-phase."""
        features = {"supports_three_phase": False, "supports_split_phase": True}
        for key in NON_THREE_PHASE_SENSORS:
            assert _should_create_sensor(key, features) is True

    def test_non_three_phase_sensors_not_created_for_three_phase(self):
        """grid_voltage and eps_voltage should NOT be created for three-phase."""
        features = {"supports_three_phase": True, "supports_split_phase": False}
        for key in NON_THREE_PHASE_SENSORS:
            assert _should_create_sensor(key, features) is False


# ── _create_inverter_sensors ─────────────────────────────────────────


class TestCreateInverterSensors:
    """Test inverter sensor entity creation."""

    def test_basic_sensor_creation(self):
        """Creates EG4InverterSensor for known sensor keys."""
        coordinator = _mock_coordinator(devices={})
        device_data = _inverter_device(
            sensors={"pv1_voltage": 350.0, "state_of_charge": 85}
        )
        inverter_entities, battery_entities = _create_inverter_sensors(
            coordinator, "INV001", device_data
        )
        assert len(inverter_entities) == 2
        assert len(battery_entities) == 0
        assert all(isinstance(e, EG4InverterSensor) for e in inverter_entities)

    def test_unknown_sensor_keys_skipped(self):
        """Sensor keys not in SENSOR_TYPES are skipped."""
        coordinator = _mock_coordinator(devices={})
        device_data = _inverter_device(
            sensors={"pv1_voltage": 350.0, "totally_fake_sensor": 42}
        )
        inverter_entities, _ = _create_inverter_sensors(
            coordinator, "INV001", device_data
        )
        assert len(inverter_entities) == 1

    def test_battery_bank_sensors_separated(self):
        """Sensors starting with battery_bank_ go to phase 1 as BatteryBankSensor."""
        coordinator = _mock_coordinator(devices={})
        # Find a real battery_bank key from SENSOR_TYPES
        bank_keys = [k for k in SENSOR_TYPES if k.startswith("battery_bank_")]
        if not bank_keys:
            pytest.skip("No battery_bank_ keys in SENSOR_TYPES")

        sensors = {"pv1_voltage": 350.0}
        for key in bank_keys[:2]:
            sensors[key] = 42.0

        device_data = _inverter_device(sensors=sensors)
        inverter_entities, battery_entities = _create_inverter_sensors(
            coordinator, "INV001", device_data
        )
        bank_entities = [
            e for e in inverter_entities if isinstance(e, EG4BatteryBankSensor)
        ]
        inverter_only = [
            e for e in inverter_entities if isinstance(e, EG4InverterSensor)
        ]

        assert len(bank_entities) == min(2, len(bank_keys))
        assert len(inverter_only) == 1  # pv1_voltage
        assert len(battery_entities) == 0

    def test_individual_battery_sensors_phase2(self):
        """Individual battery sensors go to phase 2."""
        coordinator = _mock_coordinator(devices={})
        # Find a real battery sensor key
        batt_keys = [
            k for k in SENSOR_TYPES if "battery_voltage" in k or k == "battery_soc"
        ]
        if not batt_keys:
            batt_keys = ["battery_voltage"]

        device_data = _inverter_device(
            sensors={"pv1_voltage": 350.0},
            batteries={"INV001-01": {batt_keys[0]: 52.5}},
        )
        inverter_entities, battery_entities = _create_inverter_sensors(
            coordinator, "INV001", device_data
        )
        assert len(battery_entities) == 1
        assert isinstance(battery_entities[0], EG4BatterySensor)

    def test_feature_filtering_skips_sensors(self):
        """Sensors filtered out by feature flags don't create entities."""
        coordinator = _mock_coordinator(devices={})
        # Pick one split-phase sensor that's in SENSOR_TYPES
        split_keys = [k for k in SPLIT_PHASE_ONLY_SENSORS if k in SENSOR_TYPES]
        if not split_keys:
            pytest.skip("No split-phase keys in SENSOR_TYPES")

        sensors = {"pv1_voltage": 350.0}
        for k in split_keys[:1]:
            sensors[k] = 120.0

        device_data = _inverter_device(
            sensors=sensors,
            features={"supports_split_phase": False},
        )
        inverter_entities, _ = _create_inverter_sensors(
            coordinator, "INV001", device_data
        )
        # Only pv1_voltage should be created, split-phase filtered out
        assert len(inverter_entities) == 1

    def test_no_features_defers_family_sensitive_sensors(self):
        """No features keeps generic sensors but defers family-sensitive ones."""
        coordinator = _mock_coordinator(devices={})
        sensors = {
            "pv1_voltage": 350.0,
            "eps_power_l1": 120.0,
            "eps_apparent_power_l1": 125.0,
        }

        device_data = _inverter_device(sensors=sensors)  # No features key
        inverter_entities, _ = _create_inverter_sensors(
            coordinator, "INV001", device_data
        )
        assert {entity._sensor_key for entity in inverter_entities} == {
            "pv1_voltage",
            "eps_power_l1",
        }

    def test_empty_sensors_dict(self):
        """Empty sensors dict creates no entities."""
        coordinator = _mock_coordinator(devices={})
        device_data = _inverter_device(sensors={})
        inverter_entities, battery_entities = _create_inverter_sensors(
            coordinator, "INV001", device_data
        )
        assert len(inverter_entities) == 0
        assert len(battery_entities) == 0

    def test_quick_charge_remaining_sensor_created_with_http(self):
        """Supported model + cloud API gets the Quick Charge Remaining sensor."""
        coordinator = _mock_coordinator(devices={})
        coordinator.has_http_api = MagicMock(return_value=True)
        device_data = _inverter_device(
            sensors={}, features={"inverter_family": "EG4_HYBRID"}
        )

        inverter_entities, _ = _create_inverter_sensors(
            coordinator, "INV001", device_data
        )

        qc = [
            e for e in inverter_entities if isinstance(e, EG4QuickChargeRemainingSensor)
        ]
        assert len(qc) == 1

    def test_quick_charge_remaining_sensor_created_with_local(self):
        """Supported model + local transport gets the sensor (no cloud)."""
        coordinator = _mock_coordinator(devices={})
        coordinator.has_http_api = MagicMock(return_value=False)
        coordinator.has_configured_local_transport = MagicMock(return_value=True)
        device_data = _inverter_device(
            sensors={}, features={"inverter_family": "EG4_HYBRID"}
        )

        inverter_entities, _ = _create_inverter_sensors(
            coordinator, "INV001", device_data
        )

        assert any(
            isinstance(e, EG4QuickChargeRemainingSensor) for e in inverter_entities
        )

    def test_quick_charge_remaining_sensor_skipped_without_transport(self):
        """No cloud and no local transport -> no Quick Charge Remaining sensor."""
        coordinator = _mock_coordinator(devices={})
        device_data = _inverter_device(sensors={})

        inverter_entities, _ = _create_inverter_sensors(
            coordinator, "INV001", device_data
        )

        assert not any(
            isinstance(e, EG4QuickChargeRemainingSensor) for e in inverter_entities
        )

    def test_quick_charge_remaining_value_from_status(self):
        """The sensor reads remaining seconds from quick_charge_status (the raw
        countdown value, surfacing input-reg-210 resolution)."""
        device = _inverter_device(sensors={})
        device["quick_charge_status"] = {
            "hasUnclosedQuickChargeTask": True,
            "remainTimeBeforeQuickChargeStop": 598,  # seconds (reported as-is)
        }
        coordinator = _mock_coordinator(devices={"INV001": device})
        sensor = EG4QuickChargeRemainingSensor(
            coordinator=coordinator,
            serial="INV001",
            sensor_key="quick_charge_remaining",
            device_type="inverter",
        )

        assert sensor._get_raw_value() == 598

    def test_quick_charge_remaining_value_idle(self):
        """Idle (no status / no remaining) reads 0."""
        device = _inverter_device(sensors={})
        coordinator = _mock_coordinator(devices={"INV001": device})
        sensor = EG4QuickChargeRemainingSensor(
            coordinator=coordinator,
            serial="INV001",
            sensor_key="quick_charge_remaining",
            device_type="inverter",
        )

        assert sensor._get_raw_value() == 0


# ── _create_simple_device_sensors ────────────────────────────────────


def _collect(
    entities: Iterable[Any],
    added: list[Any],
    reported: list[EG4ReportedSettingSensor],
) -> None:
    """Split the read-only reported-setting sensors from the rest."""
    for entity in entities:
        (reported if isinstance(entity, EG4ReportedSettingSensor) else added).append(
            entity
        )


class TestQuickChargeDiscovery:
    """One countdown producer retains its identity across coordinator updates."""

    @pytest.mark.parametrize("key_present", [False, True])
    async def test_existing_registry_identity_and_no_duplicate_warnings(
        self, hass, caplog, key_present
    ):
        device = _inverter_device(
            features={"inverter_family": "EG4_HYBRID"},
            sensors={"quick_charge_remaining": 999} if key_present else {},
        )
        coordinator = _mock_coordinator(devices={"INV001": device})
        coordinator.hass = hass
        coordinator.has_http_api.return_value = True
        entry = MockConfigEntry(domain=DOMAIN)
        entry.runtime_data = coordinator
        entry.add_to_hass(hass)
        registry = er.async_get(hass)
        original = registry.async_get_or_create(
            "sensor",
            DOMAIN,
            "INV001_quick_charge_remaining",
            config_entry=entry,
            suggested_object_id="my_countdown",
        )
        platform = MockEntityPlatform(hass, domain="sensor", platform_name=DOMAIN)
        platform.config_entry = entry

        def add_entities(entities):
            hass.async_create_task(platform.async_add_entities(entities))

        await async_setup_entry(hass, entry, add_entities)
        await hass.async_block_till_done()
        assert hass.states.get(original.entity_id).state == "0"
        device["sensors"]["quick_charge_remaining"] = 999
        device["quick_charge_status"] = {"remainTimeBeforeQuickChargeStop": 598}
        for call in coordinator.async_add_listener.call_args_list:
            if call.args[0].__name__ == "_async_discover_device_sensors":
                call.args[0]()
        await hass.async_block_till_done()
        entities = list(platform.entities.values())
        assert len(entities) == 1
        entities[0].async_write_ha_state()
        assert hass.states.get(original.entity_id).state == "598"
        assert registry.async_get(original.entity_id).id == original.id
        registry_entries = er.async_entries_for_config_entry(registry, entry.entry_id)
        assert [
            e.unique_id
            for e in registry_entries
            if e.unique_id.endswith("_quick_charge_remaining")
        ] == ["INV001_quick_charge_remaining"]
        # The only other entries are the disabled-by-default read-only
        # reported-setting diagnostics (#626/#617).
        assert {
            e.unique_id
            for e in registry_entries
            if not e.unique_id.endswith("_quick_charge_remaining")
        } == {
            "INV001_register_99_charge_voltage_reference",
            "INV001_reported_pv_charge_priority_stop_soc",
            "INV001_reported_pv_charge_priority_stop_voltage",
            "INV001_reported_pv_start_voltage",
        }
        assert all(
            e.disabled_by is er.RegistryEntryDisabler.INTEGRATION
            for e in registry_entries
            if not e.unique_id.endswith("_quick_charge_remaining")
        )
        assert "does not generate unique IDs" not in caplog.text
        await platform.async_reset()

    @pytest.mark.parametrize("model", ["18kPV", "FlexBOSS21"])
    @pytest.mark.parametrize("key_present", [False, True])
    @pytest.mark.parametrize("transport", ["http", "local"])
    async def test_initial_and_late_key_keep_specialized_sensor(
        self, hass, model, key_present, transport
    ):
        device = _inverter_device(
            features={"inverter_family": "EG4_HYBRID"},
            model=model,
            sensors={"quick_charge_remaining": 999} if key_present else {},
        )
        coordinator = _mock_coordinator(devices={"INV001": device})
        coordinator.has_http_api.return_value = transport == "http"
        coordinator.has_configured_local_transport.return_value = transport == "local"
        entry = MagicMock(data={}, entry_id="test_entry", runtime_data=coordinator)
        added = []
        reported: list[EG4ReportedSettingSensor] = []
        await async_setup_entry(
            hass, entry, lambda entities: _collect(entities, added, reported)
        )

        assert len(added) == 1
        sensor = added[0]
        assert isinstance(sensor, EG4QuickChargeRemainingSensor)
        assert sensor.unique_id == "INV001_quick_charge_remaining"
        assert sensor.native_value == 0

        # The generic value must never replace the countdown status source.
        for remaining in (598, 597, 0):
            device["sensors"]["quick_charge_remaining"] = 999
            device["quick_charge_status"] = {
                "hasUnclosedQuickChargeTask": remaining > 0,
                "remainTimeBeforeQuickChargeStop": remaining,
            }
            for call in coordinator.async_add_listener.call_args_list:
                if call.args[0].__name__ == "_async_discover_device_sensors":
                    call.args[0]()
            assert added == [sensor]
            assert sensor.native_value == remaining
        assert len(reported) == 4

    @pytest.mark.parametrize("late_change", ["device", "model", "transport"])
    @pytest.mark.parametrize("key_present", [False, True])
    async def test_late_eligibility_creates_one_countdown(
        self, hass, late_change, key_present
    ):
        device = _inverter_device(
            model="Unknown" if late_change == "model" else "FlexBOSS21",
            sensors={"quick_charge_remaining": 999} if key_present else {},
        )
        coordinator = _mock_coordinator(
            devices={} if late_change == "device" else {"INV001": device}
        )
        coordinator.has_http_api.return_value = late_change != "transport"
        entry = MagicMock(data={}, entry_id="test_entry", runtime_data=coordinator)
        added = []
        reported: list[EG4ReportedSettingSensor] = []
        await async_setup_entry(
            hass, entry, lambda entities: _collect(entities, added, reported)
        )
        assert added == []

        coordinator.data["devices"]["INV001"] = device
        device["model"] = "FlexBOSS21"
        device["features"] = {"inverter_family": "EG4_HYBRID"}
        coordinator.has_http_api.return_value = True
        device["quick_charge_status"] = {"remainTimeBeforeQuickChargeStop": 598}
        callback = next(
            call.args[0]
            for call in coordinator.async_add_listener.call_args_list
            if call.args[0].__name__ == "_async_discover_device_sensors"
        )
        for _ in range(3):
            callback()
        assert len(added) == 1
        assert isinstance(added[0], EG4QuickChargeRemainingSensor)
        assert added[0].unique_id == "INV001_quick_charge_remaining"
        assert added[0].native_value == 598
        # Read-only reported settings (#626/#617) follow the inverter once,
        # whether it was present at setup or discovered late.
        assert sorted(entity.unique_id for entity in reported) == [
            "INV001_register_99_charge_voltage_reference",
            "INV001_reported_pv_charge_priority_stop_soc",
            "INV001_reported_pv_charge_priority_stop_voltage",
            "INV001_reported_pv_start_voltage",
        ]


class TestCreateSimpleDeviceSensors:
    """Test GridBOSS and parallel group sensor creation."""

    def test_gridboss_sensors(self):
        """Creates EG4InverterSensor for GridBOSS device."""
        coordinator = _mock_coordinator(devices={})
        device_data = {
            "type": "gridboss",
            "model": "GridBOSS",
            "sensors": {"grid_power": 5000, "load_power": 3000},
        }
        entities = _create_simple_device_sensors(
            coordinator, "GB001", device_data, "gridboss"
        )
        valid_count = sum(1 for k in device_data["sensors"] if k in SENSOR_TYPES)
        assert len(entities) == valid_count
        assert all(isinstance(e, EG4InverterSensor) for e in entities)

    def test_parallel_group_sensors(self):
        """Creates EG4InverterSensor for parallel group device."""
        coordinator = _mock_coordinator(devices={})
        device_data = {
            "type": "parallel_group",
            "model": "Parallel Group",
            "sensors": {"pv_total_power": 10000, "grid_power": 500},
        }
        entities = _create_simple_device_sensors(
            coordinator, "parallel_group_a", device_data, "parallel_group"
        )
        valid_count = sum(1 for k in device_data["sensors"] if k in SENSOR_TYPES)
        assert len(entities) == valid_count

    def test_unknown_keys_skipped(self):
        """Unknown sensor keys in device data are skipped."""
        coordinator = _mock_coordinator(devices={})
        device_data = {
            "type": "gridboss",
            "model": "GridBOSS",
            "sensors": {"fake_sensor": 42},
        }
        entities = _create_simple_device_sensors(
            coordinator, "GB001", device_data, "gridboss"
        )
        assert len(entities) == 0


# ── _create_station_sensors ──────────────────────────────────────────


class TestCreateStationSensors:
    """Test station sensor creation."""

    def test_creates_all_station_sensors(self):
        """Creates one entity per STATION_SENSOR_TYPES key."""
        coordinator = _mock_coordinator(station={"name": "Test"})
        entities = _create_station_sensors(coordinator)
        assert len(entities) == len(STATION_SENSOR_TYPES)
        assert all(isinstance(e, EG4StationSensor) for e in entities)

    def test_station_sensor_unique_ids(self):
        """Each station sensor has a unique ID."""
        coordinator = _mock_coordinator(station={"name": "Test"})
        entities = _create_station_sensors(coordinator)
        unique_ids = {e._attr_unique_id for e in entities}
        assert len(unique_ids) == len(entities)


# ── async_setup_entry ────────────────────────────────────────────────


class TestAsyncSetupEntry:
    """Test the full sensor platform setup."""

    @pytest.fixture
    def mock_entry(self):
        """Create a mock config entry with runtime_data."""
        entry = MagicMock()
        entry.async_on_unload = MagicMock()
        return entry

    async def test_no_data_returns_early(self, hass, mock_entry):
        """No coordinator data → returns without creating entities."""
        coordinator = _mock_coordinator()
        coordinator.data = None
        mock_entry.runtime_data = coordinator

        added: list = []
        await async_setup_entry(
            hass, mock_entry, lambda entities, _=False: added.extend(entities)
        )
        assert len(added) == 0

    async def test_station_only_data(self, hass, mock_entry):
        """Station data without devices → creates station sensors only."""
        coordinator = _mock_coordinator(station={"name": "Test"})
        mock_entry.runtime_data = coordinator

        added: list = []
        await async_setup_entry(
            hass, mock_entry, lambda entities, _=False: added.extend(entities)
        )
        station_count = sum(1 for e in added if isinstance(e, EG4StationSensor))
        assert station_count == len(STATION_SENSOR_TYPES)

    async def test_inverter_with_batteries_phases(self, hass, mock_entry):
        """Inverter with batteries → device and battery phases created."""
        # Find valid sensor keys
        valid_key = next(k for k in SENSOR_TYPES if not k.startswith("battery_bank_"))
        batt_key = next(
            k for k in SENSOR_TYPES if "battery_voltage" in k or k == "battery_soc"
        )

        coordinator = _mock_coordinator(
            devices={
                "INV001": _inverter_device(
                    sensors={valid_key: 42},
                    batteries={"INV001-01": {batt_key: 52.5}},
                ),
            },
        )
        mock_entry.runtime_data = coordinator

        phases: list[list] = []
        call_count = 0

        def mock_add(entities, update_before_add=False):
            nonlocal call_count
            phases.append(list(entities))
            call_count += 1

        await async_setup_entry(hass, mock_entry, mock_add)

        # Phase 2 (inverter sensors) and phase 3 (battery sensors)
        # Phase 1 (parallel groups) is empty here so not called
        assert call_count == 2
        assert len(phases[0]) >= 1  # Phase 2: inverter sensors
        assert len(phases[1]) >= 1  # Phase 3: battery sensors

    async def test_parallel_group_registered_before_inverter(self, hass, mock_entry):
        """Parallel group entities are registered before inverter entities.

        Inverters reference parallel groups via via_device. If inverter entities
        are registered first, HA warns about non-existing via_device references.
        Regression test for https://github.com/joyfulhouse/eg4_web_monitor/issues/154
        """
        valid_key = next(k for k in SENSOR_TYPES if not k.startswith("battery_bank_"))
        pg_key = "pv_total_power"

        # Dict insertion order: inverter FIRST, parallel group SECOND.
        # This mirrors the HTTP coordinator path where inverters are processed
        # before parallel groups.
        coordinator = _mock_coordinator(
            devices={
                "INV001": _inverter_device(sensors={valid_key: 42}),
                "parallel_group_a": {
                    "type": "parallel_group",
                    "model": "Parallel Group",
                    "sensors": {pg_key: 5000},
                },
            },
        )
        mock_entry.runtime_data = coordinator

        phases: list[list] = []

        def mock_add(entities, update_before_add=False):
            phases.append(list(entities))

        await async_setup_entry(hass, mock_entry, mock_add)

        # Phase 1: parallel group, Phase 2: inverter
        assert len(phases) == 2
        phase1_serials = {e._serial for e in phases[0]}
        phase2_serials = {e._serial for e in phases[1]}
        assert "parallel_group_a" in phase1_serials
        assert "INV001" in phase2_serials
        assert "INV001" not in phase1_serials

    async def test_gridboss_registered_after_parallel_group(self, hass, mock_entry):
        """GridBOSS entities are registered after parallel group entities.

        GridBOSS also references parallel groups via via_device, so it must
        be in a later phase than parallel groups.
        Regression test for https://github.com/joyfulhouse/eg4_web_monitor/issues/154
        """
        pg_key = "pv_total_power"
        gb_keys = [k for k in ["grid_power", "load_power"] if k in SENSOR_TYPES]
        if not gb_keys:
            pytest.skip("No gridboss sensor keys in SENSOR_TYPES")

        # GridBOSS FIRST, parallel group SECOND in dict order
        coordinator = _mock_coordinator(
            devices={
                "GB001": {
                    "type": "gridboss",
                    "model": "GridBOSS",
                    "sensors": {k: 100 for k in gb_keys},
                },
                "parallel_group_a": {
                    "type": "parallel_group",
                    "model": "Parallel Group",
                    "sensors": {pg_key: 5000},
                },
            },
        )
        mock_entry.runtime_data = coordinator

        phases: list[list] = []

        def mock_add(entities, update_before_add=False):
            phases.append(list(entities))

        await async_setup_entry(hass, mock_entry, mock_add)

        # Phase 3 holds the GridBOSS smart port sensors, whose port devices
        # hang off the GridBOSS registered in phase 2.
        assert len(phases) == 3
        phase1_serials = {e._serial for e in phases[0]}
        phase2_serials = {e._serial for e in phases[1]}
        assert "parallel_group_a" in phase1_serials
        assert "GB001" in phase2_serials
        assert "GB001" not in phase1_serials
        assert phases[2]
        assert all(isinstance(e, EG4SmartPortSensor) for e in phases[2])

    async def test_gridboss_device_creates_sensors(self, hass, mock_entry):
        """GridBOSS device creates sensors via _create_simple_device_sensors."""
        # Use a sensor key that exists in SENSOR_TYPES
        valid_keys = [k for k in ["grid_power", "load_power"] if k in SENSOR_TYPES]
        if not valid_keys:
            pytest.skip("No gridboss sensor keys in SENSOR_TYPES")

        coordinator = _mock_coordinator(
            devices={
                "GB001": {
                    "type": "gridboss",
                    "model": "GridBOSS",
                    "sensors": {k: 5000 for k in valid_keys},
                },
            },
        )
        mock_entry.runtime_data = coordinator

        added: list = []
        await async_setup_entry(
            hass, mock_entry, lambda entities, _=False: added.extend(entities)
        )
        gridboss = [e for e in added if not isinstance(e, EG4SmartPortSensor)]
        ports = [e for e in added if isinstance(e, EG4SmartPortSensor)]
        assert len(gridboss) == len(valid_keys)
        # Every GridBOSS gets its four port devices' sensors.
        assert {e._port for e in ports} == {1, 2, 3, 4}

    async def test_late_battery_registration_callback(self, hass, mock_entry):
        """Late battery registration discovers batteries added after setup."""
        batt_key = next(
            k for k in SENSOR_TYPES if "battery_voltage" in k or k == "battery_soc"
        )

        # Start with no batteries
        coordinator = _mock_coordinator(
            devices={
                "INV001": _inverter_device(
                    sensors={"pv1_voltage": 350},
                    batteries={},
                ),
            },
        )
        mock_entry.runtime_data = coordinator

        added: list = []
        await async_setup_entry(
            hass, mock_entry, lambda entities, _=False: added.extend(entities)
        )

        # Capture the battery listener callback independently of registration order.
        assert mock_entry.async_on_unload.called
        # The coordinator.async_add_listener was called with the callback
        callback = next(
            call.args[0]
            for call in coordinator.async_add_listener.call_args_list
            if call.args[0].__name__ == "_async_discover_new_batteries"
        )

        # Now simulate new batteries appearing in coordinator data
        coordinator.data["devices"]["INV001"]["batteries"]["INV001-01"] = {
            batt_key: 52.5,
        }

        # Clear added list and call the callback
        added.clear()
        callback()

        # New battery entities should have been added
        assert len(added) >= 1
        assert any(isinstance(e, EG4BatterySensor) for e in added)

    async def test_late_battery_ignores_known(self, hass, mock_entry):
        """Late battery registration doesn't re-add known batteries."""
        batt_key = next(
            k for k in SENSOR_TYPES if "battery_voltage" in k or k == "battery_soc"
        )

        coordinator = _mock_coordinator(
            devices={
                "INV001": _inverter_device(
                    sensors={"pv1_voltage": 350},
                    batteries={"INV001-01": {batt_key: 52.5}},
                ),
            },
        )
        mock_entry.runtime_data = coordinator

        added: list = []
        await async_setup_entry(
            hass, mock_entry, lambda entities, _=False: added.extend(entities)
        )

        callback = next(
            call.args[0]
            for call in coordinator.async_add_listener.call_args_list
            if call.args[0].__name__ == "_async_discover_new_batteries"
        )

        # Call callback - no new batteries
        added.clear()
        callback()
        assert len(added) == 0

    @staticmethod
    def _get_bank_callback(coordinator):
        """Find the battery bank late-registration listener callback."""
        for call in coordinator.async_add_listener.call_args_list:
            cb = call[0][0]
            if cb.__name__ == "_async_discover_battery_bank_sensors":
                return cb
        raise AssertionError("battery bank listener not registered")

    async def test_late_bank_registration_discovers_new_keys(self, hass, mock_entry):
        """Bank register keys appearing after setup get entities (eg4-68y).

        In HYBRID mode the first refresh is cloud-only, so LOCAL-register
        bank keys (BMS limits, cycle count) only appear on a later cycle.
        The bank listener must register them when they show up.
        """
        coordinator = _mock_coordinator(
            devices={
                "INV001": _inverter_device(
                    sensors={"battery_bank_soc": 78, "pv1_voltage": 350},
                ),
            },
        )
        mock_entry.runtime_data = coordinator

        added: list = []
        await async_setup_entry(
            hass, mock_entry, lambda entities, _=False: added.extend(entities)
        )
        # Setup created the cloud-visible bank sensor only
        setup_bank_keys = {
            e._sensor_key for e in added if isinstance(e, EG4BatteryBankSensor)
        }
        assert setup_bank_keys == {"battery_bank_soc"}

        bank_callback = self._get_bank_callback(coordinator)

        # Simulate cycle 2: LOCAL transport battery read adds register keys
        coordinator.data["devices"]["INV001"]["sensors"].update(
            {
                "battery_bank_bms_charge_current_limit": 600.0,
                "battery_bank_cycle_count": 173,
            }
        )

        added.clear()
        bank_callback()

        late_keys = {
            e._sensor_key for e in added if isinstance(e, EG4BatteryBankSensor)
        }
        assert late_keys == {
            "battery_bank_bms_charge_current_limit",
            "battery_bank_cycle_count",
        }
        assert all(isinstance(e, EG4BatteryBankSensor) for e in added)

        # Calling again must not duplicate
        added.clear()
        bank_callback()
        assert added == []

    async def test_late_parallel_group_keys_registered(self, hass, mock_entry):
        """Parallel-group keys appearing after setup get entities.

        Aggregates derived from member bank data (parallel_battery_*) are
        absent until the first cycle that has bank data — e.g. the LOCAL
        static first refresh, or a HYBRID boot where the cloud battery
        fetch failed. The device-sensor listener must cover parallel
        groups (eg4-68y review finding).
        """
        coordinator = _mock_coordinator(
            devices={
                "parallel_group_a": {
                    "type": "parallel_group",
                    "model": "Parallel Group",
                    "sensors": {"pv_total_power": 5000},
                },
            },
        )
        mock_entry.runtime_data = coordinator

        added: list = []
        await async_setup_entry(
            hass, mock_entry, lambda entities, _=False: added.extend(entities)
        )

        device_callback = next(
            call[0][0]
            for call in coordinator.async_add_listener.call_args_list
            if call[0][0].__name__ == "_async_discover_device_sensors"
        )

        coordinator.data["devices"]["parallel_group_a"]["sensors"].update(
            {
                "parallel_battery_current": -0.7,
                "parallel_battery_charge_rate": -0.04,
            }
        )

        added.clear()
        device_callback()

        late_keys = {e._sensor_key for e in added}
        assert late_keys == {
            "parallel_battery_current",
            "parallel_battery_charge_rate",
        }
        assert all(isinstance(e, EG4InverterSensor) for e in added)

        # No duplicates on a second fire
        added.clear()
        device_callback()
        assert added == []

    async def test_late_bank_registration_ignores_known_and_invalid(
        self, hass, mock_entry
    ):
        """Bank listener skips known keys, unknown keys, non-inverters."""
        coordinator = _mock_coordinator(
            devices={
                "INV001": _inverter_device(
                    sensors={"battery_bank_bms_charge_current_limit": 600.0},
                ),
                "GB001": {
                    "type": "gridboss",
                    "model": "GridBOSS",
                    "sensors": {},
                },
            },
        )
        mock_entry.runtime_data = coordinator

        added: list = []
        await async_setup_entry(
            hass, mock_entry, lambda entities, _=False: added.extend(entities)
        )

        bank_callback = self._get_bank_callback(coordinator)

        # Known key unchanged, bogus bank key, and a bank-like key on gridboss
        coordinator.data["devices"]["INV001"]["sensors"][
            "battery_bank_not_a_real_sensor"
        ] = 1
        coordinator.data["devices"]["GB001"]["sensors"]["battery_bank_cycle_count"] = 99

        added.clear()
        bank_callback()
        assert added == []

    async def test_unknown_device_type_warning(self, hass, mock_entry):
        """Unknown device type logs warning but doesn't crash."""
        coordinator = _mock_coordinator(
            devices={
                "UNK001": {
                    "type": "unknown_type",
                    "model": "Mystery",
                    "sensors": {"pv1_voltage": 42},
                },
            },
        )
        mock_entry.runtime_data = coordinator

        added: list = []
        await async_setup_entry(
            hass, mock_entry, lambda entities, _=False: added.extend(entities)
        )
        # No entities created for unknown type
        assert len(added) == 0


# ── EG4StationSensor ─────────────────────────────────────────────────


class TestEG4StationSensor:
    """Test station sensor native_value mapping."""

    def _make_sensor(
        self, sensor_key: str, station_data: dict[str, Any]
    ) -> EG4StationSensor:
        coordinator = _mock_coordinator(station=station_data)
        return EG4StationSensor(coordinator=coordinator, sensor_key=sensor_key)

    def test_station_name(self):
        sensor = self._make_sensor("station_name", {"name": "My Station"})
        assert sensor.native_value == "My Station"

    def test_station_country(self):
        sensor = self._make_sensor("station_country", {"country": "US"})
        assert sensor.native_value == "US"

    def test_station_timezone(self):
        sensor = self._make_sensor("station_timezone", {"timezone": "GMT -8"})
        assert sensor.native_value == "GMT -8"

    def test_station_create_date(self):
        sensor = self._make_sensor("station_create_date", {"createDate": "2025-01-01"})
        assert sensor.native_value == "2025-01-01"

    def test_station_address(self):
        sensor = self._make_sensor("station_address", {"address": "123 Main St"})
        assert sensor.native_value == "123 Main St"

    def test_station_last_polled(self):
        sensor = self._make_sensor(
            "station_last_polled", {"station_last_polled": "2025-01-01T12:00:00"}
        )
        assert sensor.native_value == "2025-01-01T12:00:00"

    def test_api_request_rate(self):
        sensor = self._make_sensor("api_request_rate", {"api_request_rate": 15.0})
        assert sensor.native_value == 15.0

    def test_api_peak_request_rate(self):
        sensor = self._make_sensor(
            "api_peak_request_rate", {"api_peak_request_rate": 42.0}
        )
        assert sensor.native_value == 42.0

    def test_api_requests_today(self):
        sensor = self._make_sensor("api_requests_today", {"api_requests_today": 500})
        assert sensor.native_value == 500

    def test_missing_station_data(self):
        """Returns None when station data is missing."""
        coordinator = _mock_coordinator()
        coordinator.data = None
        sensor = EG4StationSensor(coordinator=coordinator, sensor_key="station_name")
        assert sensor.native_value is None

    def test_unknown_sensor_key_raises(self):
        """Unknown sensor key raises KeyError during init."""
        with pytest.raises(KeyError):
            self._make_sensor("nonexistent_key", {"name": "Test"})


class TestCellVoltageDeltaPrecision:
    """Display precision for cell voltage delta sensors (issue #166).

    Cell voltage deltas are millivolt-level values (e.g. 0.005V).
    Without suggested_display_precision=3, HA's default voltage
    precision (1 decimal) rounds them to 0.0V.
    """

    def test_battery_bank_cell_voltage_delta_max_has_precision_3(self):
        """battery_bank_cell_voltage_delta_max must have suggested_display_precision=3."""
        config = SENSOR_TYPES["battery_bank_cell_voltage_delta_max"]
        assert config["suggested_display_precision"] == 3

    def test_battery_cell_voltage_delta_has_precision_3(self):
        """battery_cell_voltage_delta (individual battery) has suggested_display_precision=3."""
        config = SENSOR_TYPES["battery_cell_voltage_delta"]
        assert config["suggested_display_precision"] == 3
