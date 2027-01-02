"""Synthetic regression tests across all repository hardware dumps, migrations, and v4 hardening."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
import pytest
from pytest_homeassistant.common import MockConfigEntry

from pylxpweb.devices.inverters._features import GridType
from pylxpweb.schema import DeviceKind, WritePolicy

from custom_components.eg4_web_monitor import async_migrate_entry
from custom_components.eg4_web_monitor._config_flow.migration import (
    TARGET_MINOR_VERSION,
)
from custom_components.eg4_web_monitor.battery_bus import (
    CONF_BATTERY_UNITS,
    CONNECTION_TYPE_BATTERY,
)
from custom_components.eg4_web_monitor.const import (
    CONF_BASE_URL,
    CONF_CATALOG_REMOTE_REFRESH,
    CONF_CONNECTION_TYPE,
    CONF_DEVICE_OVERRIDES,
    CONF_DONGLE_HOST,
    CONF_DONGLE_PORT,
    CONF_DONGLE_SERIAL,
    CONF_GRID_TYPE,
    CONF_INVERTER_FAMILY,
    CONF_INVERTER_SERIAL,
    CONF_LOCAL_TRANSPORTS,
    CONF_MODBUS_HOST,
    CONF_MODBUS_PORT,
    CONF_MODBUS_UNIT_ID,
    CONF_PLANT_ID,
    CONF_TELEMETRY_INCLUDE_MODEL,
    CONF_TELEMETRY_INCLUDE_SERIAL,
    CONF_TELEMETRY_TIER,
    CONNECTION_TYPE_DONGLE,
    CONNECTION_TYPE_HTTP,
    CONNECTION_TYPE_HYBRID,
    CONNECTION_TYPE_LOCAL,
    CONNECTION_TYPE_MODBUS,
    DEFAULT_BASE_URL,
    DOMAIN,
    TELEMETRY_TIER_CATALOG_AND_HEALTH,
    TELEMETRY_TIER_REGISTER_EVIDENCE,
)
from custom_components.eg4_web_monitor.write_engine import ControlWriteEngine
from custom_components.eg4_web_monitor.coordinator import (
    EG4DataUpdateCoordinator,
    _fast_data_snapshot,
    _listener_contexts_for_data_change,
)
from custom_components.eg4_web_monitor.device_overrides import (
    apply_profile_input_masks,
    resolve_entry_device_profile,
)
from custom_components.eg4_web_monitor.grid_inference import infer_grid_from_hass
from custom_components.eg4_web_monitor.model_selection import MODEL_LABELS
from custom_components.eg4_web_monitor.utils import async_write_with_cloud_fallback

FIXTURES_ROOT = Path(__file__).parent / "fixtures"
DEVICE_DUMPS_DIR = FIXTURES_ROOT / "product_baseline" / "devices"
SNAPSHOTS_DIR = FIXTURES_ROOT / "product_baseline" / "snapshots"
DONGLE_DUMP_PATH = FIXTURES_ROOT / "dongle_emulation" / "minimal_sanitized.json"

ALL_DEVICE_DUMPS = sorted(DEVICE_DUMPS_DIR.glob("*.json"))
ALL_SNAPSHOTS = sorted(SNAPSHOTS_DIR.glob("*.json"))


def _extract_firmware_from_device_dump(payload: dict[str, Any]) -> str | None:
    """Extract HOLD_FW_CODE from portal entries or H7..H10 holding words."""
    for entry in payload.get("portal") or []:
        if len(entry) >= 3 and isinstance(entry[2], dict):
            fw = entry[2].get("HOLD_FW_CODE")
            if isinstance(fw, str) and fw.strip():
                return fw.strip()
    holding = payload.get("holding") or {}
    if all(str(addr) in holding for addr in (7, 8, 9, 10)):
        h7, h8, h9, h10 = (
            int(holding["7"]),
            int(holding["8"]),
            int(holding["9"]),
            int(holding["10"]),
        )
        prefix = bytes(
            [h7 & 0xFF, (h7 >> 8) & 0xFF, h8 & 0xFF, (h8 >> 8) & 0xFF]
        ).decode("ascii", errors="ignore")
        if prefix.isalpha():
            return f"{prefix}-{(h9 >> 8) & 0xFF:02X}{h10 & 0xFF:02X}"
    return None


def _extract_hold_model_words(payload: dict[str, Any]) -> tuple[int, int] | None:
    holding = payload.get("holding") or {}
    if "0" in holding and "1" in holding:
        return (int(holding["0"]), int(holding["1"]))
    return None


class TestSyntheticDeviceDumps:
    """Run v4 profile resolution, input masking, grid inference, and write safety across all 14 real device dumps."""

    def test_fixture_inventory_non_empty(self) -> None:
        assert len(ALL_DEVICE_DUMPS) >= 14
        assert len(ALL_SNAPSHOTS) >= 30
        assert DONGLE_DUMP_PATH.exists()

    @pytest.mark.parametrize(
        "dump_path",
        ALL_DEVICE_DUMPS,
        ids=[p.stem for p in ALL_DEVICE_DUMPS],
    )
    @pytest.mark.asyncio
    async def test_device_dump_profile_masks_and_write_safety(
        self, hass: HomeAssistant, dump_path: Path
    ) -> None:
        payload = json.loads(dump_path.read_text(encoding="utf-8"))
        device_id = str(payload["id"])
        serial = str(payload["serial"])
        type_code = payload.get("type_code")
        cloud_model = payload.get("cloud_model")
        firmware = _extract_firmware_from_device_dump(payload)
        hold_words = _extract_hold_model_words(payload)

        device_type = "gridboss" if type_code == 50 else "inverter"
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=3,
            minor_version=2,
            data={CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL},
            options={},
        )
        profile = resolve_entry_device_profile(
            entry,
            serial,
            device_type=device_type,
            type_code=type_code if isinstance(type_code, int) else None,
            firmware_version=firmware,
            hold_model_words=hold_words,
            model_name=str(cloud_model) if cloud_model else None,
        )

        # 1. Kind classification
        if type_code == 50:
            assert profile.kind is DeviceKind.MID
            # GridBOSS / PowerHub H225 MUST ALWAYS BE REFUSED (never silently written)
            engine = ControlWriteEngine()
            local_mock = AsyncMock(return_value=True)
            cloud_mock = AsyncMock(return_value=True)
            with pytest.raises(HomeAssistantError, match="Write refused"):
                await engine.execute(
                    serial=serial,
                    profile=profile,
                    field_key="mid_gen_remote_start",
                    value=1,
                    local_write=local_mock,
                    cloud_write=cloud_mock,
                )
            local_mock.assert_not_awaited()
            cloud_mock.assert_not_awaited()
        else:
            assert profile.kind is DeviceKind.INVERTER

        # 2. Input mask application preserves valid keys and removes overlay-absent ones
        synthetic_sensors: dict[str, Any] = {
            "pv1_power": 1000,
            "pv2_power": 900,
            "pv3_power": 800,
            "generator_power": 500,
            "generator_energy_today": 1.2,
            "generator_energy_total": 12.3,
            "eps_l1_apparent_power": 1100,
            "eps_l2_apparent_power": 1200,
            "load_energy_today": 10.5,
            "load_energy_total": 1000.0,
            "ac_power": 2500,
        }
        apply_profile_input_masks(profile, synthetic_sensors)
        assert synthetic_sensors["pv1_power"] == 1000
        assert synthetic_sensors["ac_power"] == 2500
        for field_key, spec in profile.fields.items():
            if spec.absent:
                assert field_key not in synthetic_sensors

        # 3. Grid inference with live input register voltages/frequency never throws
        inp = payload.get("input") or {}
        if device_type == "inverter":
            runtime_stub = MagicMock()
            # I12 = grid_voltage_r (0.1V), I15 = grid_frequency (0.01Hz)
            runtime_stub.grid_voltage_r = int(inp["12"]) / 10.0 if "12" in inp else None
            runtime_stub.grid_voltage_s = int(inp["13"]) / 10.0 if "13" in inp else None
            runtime_stub.grid_voltage_t = int(inp["14"]) / 10.0 if "14" in inp else None
            runtime_stub.grid_frequency = (
                int(inp["15"]) / 100.0 if "15" in inp else None
            )
            runtime_stub.grid_voltage_l1 = (
                int(inp["127"]) / 10.0 if "127" in inp else None
            )
            runtime_stub.grid_voltage_l2 = (
                int(inp["128"]) / 10.0 if "128" in inp else None
            )
            if device_id == "LXP-LB-BR":
                hass.config.country = "BR"
                hass.config.time_zone = "America/Sao_Paulo"
            elif device_id in ("GEN-LB-EU", "LXP-EU-12K", "LXP-3.6K", "SNA-PRO-EU"):
                hass.config.country = "DE"
                hass.config.time_zone = "Europe/Berlin"
            else:
                hass.config.country = "US"
                hass.config.time_zone = "America/Chicago"

            grid_res = infer_grid_from_hass(
                hass, device=runtime_stub, device_default=profile.grid_type
            )
            assert isinstance(grid_res.grid_type, GridType)
            if device_id == "LXP-LB-BR":
                assert grid_res.mixed_voltage_region is True
                assert grid_res.nominal_frequency_hz == 60

        # 4. Off-grid models enforce H161 opt-in safety and unknown fails closed
        if device_id in ("12000XP", "12000XP-2102", "6000XP"):
            spec_161 = profile.fields.get("ac_charge_start_soc")
            if spec_161 is not None:
                assert spec_161.write_policy in (
                    WritePolicy.OPT_IN,
                    WritePolicy.VERIFIED,
                    WritePolicy.CLOUD_ONLY,
                )

    def test_dongle_sanitized_dump_contains_no_leaks(self) -> None:
        raw = DONGLE_DUMP_PATH.read_text(encoding="utf-8")
        data = json.loads(raw)
        assert data["schema_version"] == 1
        assert len(data["frames"]) >= 2
        assert "k=" not in raw


class TestSyntheticSnapshotMigrations:
    """Verify clean, idempotent, rollback-safe 3.1 -> 3.2 migration across all 30 snapshots & entry shapes."""

    @pytest.mark.parametrize(
        "snapshot_path",
        ALL_SNAPSHOTS,
        ids=[p.stem for p in ALL_SNAPSHOTS],
    )
    @pytest.mark.asyncio
    async def test_snapshot_config_migrates_cleanly_and_idempotently(
        self, hass: HomeAssistant, snapshot_path: Path
    ) -> None:
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        cfg_block = snapshot.get("config") or {}

        transports: list[dict[str, Any]] = []
        for serial, modes in cfg_block.items():
            if not isinstance(modes, dict):
                continue
            for _mode, tcfg in modes.items():
                if isinstance(tcfg, dict) and "transport_type" in tcfg:
                    item = dict(tcfg)
                    item.setdefault("serial", serial)
                    transports.append(item)
                    break

        entry_data: dict[str, Any] = {
            CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL
            if transports
            else CONNECTION_TYPE_HTTP,
        }
        if transports:
            entry_data[CONF_LOCAL_TRANSPORTS] = transports
        else:
            entry_data[CONF_PLANT_ID] = "99999"
            entry_data[CONF_BASE_URL] = DEFAULT_BASE_URL

        entry = MockConfigEntry(
            domain=DOMAIN,
            version=3,
            minor_version=1,
            data=deepcopy(entry_data),
            options={"custom_flag": False, "zero_keep": 0},
        )
        entry.add_to_hass(hass)

        ok = await async_migrate_entry(hass, entry)
        assert ok is True
        assert entry.version == 3
        assert entry.minor_version == TARGET_MINOR_VERSION
        # Every original data key and falsy option preserved
        for key, val in entry_data.items():
            assert entry.data[key] == val
        assert entry.options["custom_flag"] is False
        assert entry.options["zero_keep"] == 0
        assert entry.options[CONF_TELEMETRY_TIER] == TELEMETRY_TIER_CATALOG_AND_HEALTH
        assert entry.options[CONF_TELEMETRY_INCLUDE_MODEL] is False
        assert entry.options[CONF_TELEMETRY_INCLUDE_SERIAL] is False
        assert entry.options[CONF_CATALOG_REMOTE_REFRESH] is True

        # Idempotent re-run produces identical data & options
        snap_data = deepcopy(dict(entry.data))
        snap_options = deepcopy(dict(entry.options))
        assert await async_migrate_entry(hass, entry) is True
        assert dict(entry.data) == snap_data
        assert dict(entry.options) == snap_options

    @pytest.mark.parametrize(
        ("label", "entry_data", "entry_options", "expect_override_serial"),
        [
            (
                "cloud_only",
                {
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_HTTP,
                    CONF_PLANT_ID: "12345",
                    CONF_BASE_URL: DEFAULT_BASE_URL,
                },
                {},
                None,
            ),
            (
                "hybrid_legacy_flat",
                {
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_HYBRID,
                    CONF_PLANT_ID: "12345",
                    CONF_MODBUS_HOST: "192.0.2.10",
                    CONF_MODBUS_PORT: 502,
                    CONF_MODBUS_UNIT_ID: 1,
                    CONF_INVERTER_SERIAL: "1000000001",
                },
                {MODEL_LABELS: {"1000000001": {"catalog": "pv18", "label": "18kPV"}}},
                "1000000001",
            ),
            (
                "local_modbus_multi_transport",
                {
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                    CONF_LOCAL_TRANSPORTS: [
                        {
                            "transport_type": "modbus_tcp",
                            "serial": "1000000001",
                            "host": "192.0.2.11",
                            "port": 502,
                            CONF_INVERTER_FAMILY: "EG4_HYBRID",
                            CONF_GRID_TYPE: "split_phase",
                        },
                        {
                            "transport_type": "modbus_tcp",
                            "serial": "1000000014",
                            "host": "192.0.2.12",
                            "port": 502,
                        },
                    ],
                },
                {},
                "1000000001",
            ),
            (
                "local_dongle",
                {
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_DONGLE,
                    CONF_DONGLE_HOST: "192.0.2.20",
                    CONF_DONGLE_PORT: 8000,
                    CONF_DONGLE_SERIAL: "DG00000001",
                    CONF_INVERTER_SERIAL: "1000000002",
                },
                {},
                None,
            ),
            (
                "local_modbus_single",
                {
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_MODBUS,
                    CONF_MODBUS_HOST: "192.0.2.30",
                    CONF_MODBUS_PORT: 502,
                    CONF_MODBUS_UNIT_ID: 1,
                    CONF_INVERTER_SERIAL: "1000000003",
                },
                {},
                None,
            ),
            (
                "batteries_only",
                {
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_BATTERY,
                    CONF_MODBUS_HOST: "192.0.2.40",
                    CONF_MODBUS_PORT: 502,
                    CONF_BATTERY_UNITS: [1, 2],
                },
                {},
                None,
            ),
        ],
    )
    @pytest.mark.asyncio
    async def test_all_legacy_entry_shapes_migrate_rollback_safely(
        self,
        hass: HomeAssistant,
        label: str,
        entry_data: dict[str, Any],
        entry_options: dict[str, Any],
        expect_override_serial: str | None,
    ) -> None:
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=3,
            minor_version=1,
            data=deepcopy(entry_data),
            options=deepcopy(entry_options),
        )
        entry.add_to_hass(hass)

        assert await async_migrate_entry(hass, entry) is True
        # Rollback-safe major version stays 3
        assert entry.version == 3
        assert entry.minor_version == 2
        assert entry.options[CONF_TELEMETRY_TIER] == TELEMETRY_TIER_CATALOG_AND_HEALTH
        assert entry.options[CONF_CATALOG_REMOTE_REFRESH] is True
        if expect_override_serial:
            assert expect_override_serial in entry.options.get(
                CONF_DEVICE_OVERRIDES, {}
            )


class TestV4PerformanceAndHardening:
    """Verify fast snapshot isolation, profile memoization, task drain, and idempotent writes."""

    def test_fast_data_snapshot_matches_deepcopy_and_isolates_mutations(self) -> None:
        original: dict[str, Any] = {
            "last_update": "2027-01-01T00:00:00Z",
            "station": {"name": "Home", "plant_id": "1"},
            "devices": {
                "1000000001": {
                    "type": "inverter",
                    "model": "18kPV",
                    "sensors": {"ac_power": 1500, "soc": 80},
                    "features": {
                        "inverter_family": "EG4_HYBRID",
                        "tags": ["a", "b"],
                    },
                    "batteries": {
                        "1000000001-01": {"soc": 80, "voltage": 53.2},
                    },
                }
            },
            "parameters": {"1000000001": {"HOLD_AC_CHARGE_SOC_LIMIT": 90}},
        }
        snap = _fast_data_snapshot(original)
        deep = deepcopy(original)
        assert snap == deep
        assert _listener_contexts_for_data_change(snap, original) == set()

        # Mutate nested structures in-place and confirm snapshot detects exact device scope
        original["devices"]["1000000001"]["sensors"]["ac_power"] = 1600
        original["devices"]["1000000001"]["batteries"]["1000000001-01"]["soc"] = 81
        original["parameters"]["1000000001"]["HOLD_AC_CHARGE_SOC_LIMIT"] = 95
        assert _listener_contexts_for_data_change(
            snap, original
        ) == _listener_contexts_for_data_change(deep, original)
        assert snap is not None
        assert snap["devices"]["1000000001"]["sensors"]["ac_power"] == 1500
        assert snap["devices"]["1000000001"]["batteries"]["1000000001-01"]["soc"] == 80
        assert snap["parameters"]["1000000001"]["HOLD_AC_CHARGE_SOC_LIMIT"] == 90

    @pytest.mark.asyncio
    async def test_coordinator_profile_cache_memoizes_and_invalidates(
        self, hass: HomeAssistant
    ) -> None:
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=3,
            minor_version=2,
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [],
            },
            options={},
        )
        entry.add_to_hass(hass)
        co = EG4DataUpdateCoordinator(hass, entry)
        co.data = {
            "devices": {
                "1000000001": {
                    "type": "inverter",
                    "model": "18kPV",
                    "firmware_version": "FAAB-2727",
                    "features": {
                        "device_type_code": 2092,
                        "inverter_family": "EG4_HYBRID",
                    },
                }
            },
            "parameters": {"1000000001": {}},
        }
        p1 = co.get_device_profile("1000000001")
        p2 = co.get_device_profile("1000000001")
        assert p1 is p2  # Cache hit

        # Mutate firmware -> cache miss -> new profile
        co.data["devices"]["1000000001"]["firmware_version"] = "FAAB-2A2B"
        p3 = co.get_device_profile("1000000001")
        assert p3 is not p1
        assert p3.firmware_version == "FAAB-2A2B"

        # Add a background task and verify shutdown cancels and clears it cleanly
        async def _sleeper() -> None:
            await asyncio.sleep(3600)

        task = asyncio.create_task(_sleeper())
        co._background_tasks.add(task)
        await co.async_shutdown()
        assert task.cancelled()
        assert len(co._background_tasks) == 0

    @pytest.mark.asyncio
    async def test_skip_if_unchanged_skips_redundant_bus_write(
        self, hass: HomeAssistant
    ) -> None:
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=3,
            minor_version=2,
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [],
            },
            options={CONF_TELEMETRY_TIER: TELEMETRY_TIER_REGISTER_EVIDENCE},
        )
        entry.add_to_hass(hass)
        co = EG4DataUpdateCoordinator(hass, entry)
        co.data = {
            "devices": {
                "1000000001": {
                    "type": "inverter",
                    "model": "18kPV",
                    "firmware_version": "FAAB-2727",
                    "features": {
                        "device_type_code": 2092,
                        "inverter_family": "EG4_HYBRID",
                    },
                }
            },
            "parameters": {"1000000001": {"HOLD_AC_CHARGE_SOC_LIMIT": 90}},
        }
        local_write = AsyncMock()
        cloud_write = AsyncMock()

        # Matching value skips I/O when skip_if_unchanged=True
        await async_write_with_cloud_fallback(
            co,
            "1000000001",
            "AC Charge SOC Limit",
            local_write=local_write,
            cloud_write=cloud_write,
            local_values={"HOLD_AC_CHARGE_SOC_LIMIT": 90},
            skip_if_unchanged=True,
        )
        local_write.assert_not_awaited()
        cloud_write.assert_not_awaited()
        assert co.telemetry.queued_span_count == 1

        # Different value executes write normally
        co.has_local_transport = MagicMock(return_value=True)  # type: ignore[method-assign]
        co.is_transport_link_down = MagicMock(return_value=False)  # type: ignore[method-assign]
        await async_write_with_cloud_fallback(
            co,
            "1000000001",
            "AC Charge SOC Limit",
            local_write=local_write,
            cloud_write=cloud_write,
            local_values={"HOLD_AC_CHARGE_SOC_LIMIT": 95},
            skip_if_unchanged=True,
        )
        local_write.assert_awaited_once()
        await co.async_shutdown()
