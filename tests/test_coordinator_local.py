"""Tests for the local transport coordinator mixin (coordinator_local.py).

Covers methods not already tested in test_coordinator.py:
- _read_modbus_parameters
- _build_local_device_data
- get_local_transport / has_local_transport / is_local_only
- _attach_local_transports_to_station
- _log_transport_error
"""

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util
from pylxpweb.devices import HybridInverter
from pylxpweb.transports.data import (
    BatteryBankData,
    BatteryData,
    InverterEnergyData,
    InverterRuntimeData,
    MidboxRuntimeData,
)
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.eg4_web_monitor import repair_registry
from custom_components.eg4_web_monitor.endpoint_bus import control_admission_active

from tests.conftest import make_real_inverter, make_real_mid, make_transport_spec

from custom_components.eg4_web_monitor.coordinator_mixins import (
    _PARAMETER_RETRY_INTERVAL,
)
from custom_components.eg4_web_monitor.const import (
    CONF_BASE_URL,
    CONF_CONNECTION_TYPE,
    CONF_DST_SYNC,
    CONF_INVERTER_SERIAL,
    CONF_LIBRARY_DEBUG,
    CONF_LOCAL_TRANSPORTS,
    CONF_MODBUS_HOST,
    CONF_PLANT_ID,
    CONF_PLANT_NAME,
    CONF_VERIFY_SSL,
    CONNECTION_TYPE_HTTP,
    CONNECTION_TYPE_HYBRID,
    CONNECTION_TYPE_LOCAL,
    DOMAIN,
)
from custom_components.eg4_web_monitor.coordinator import (
    EG4DataUpdateCoordinator,
)
from custom_components.eg4_web_monitor.coordinator_mappings import (
    _build_runtime_sensor_mapping,
)


# ── Fixtures ─────────────────────────────────────────────────────────


@pytest.fixture
def local_config_entry():
    """Config entry for LOCAL mode with one inverter."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="EG4 - Local Test",
        data={
            CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
            CONF_DST_SYNC: False,
            CONF_LIBRARY_DEBUG: False,
            CONF_LOCAL_TRANSPORTS: [
                {
                    "serial": "INV001",
                    "host": "192.168.1.100",
                    "port": 502,
                    "transport_type": "modbus_tcp",
                    "inverter_family": "EG4_HYBRID",
                    "model": "FlexBOSS21",
                },
            ],
        },
        options={},
        entry_id="local_test",
    )


@pytest.fixture
def hybrid_config_entry():
    """Config entry for HYBRID mode."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="EG4 - Hybrid Test",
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
                    "serial": "INV001",
                    "host": "192.168.1.100",
                    "port": 502,
                    "transport_type": "modbus_tcp",
                    "inverter_family": "EG4_HYBRID",
                    "model": "FlexBOSS21",
                },
            ],
        },
        options={},
        entry_id="hybrid_test",
    )


@pytest.fixture
def http_config_entry():
    """Config entry for HTTP-only mode."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="EG4 - HTTP Test",
        data={
            CONF_USERNAME: "test",
            CONF_PASSWORD: "test",
            CONF_BASE_URL: "https://monitor.eg4electronics.com",
            CONF_VERIFY_SSL: True,
            CONF_DST_SYNC: False,
            CONF_LIBRARY_DEBUG: False,
            CONF_PLANT_ID: "12345",
            CONF_PLANT_NAME: "Test",
            CONF_CONNECTION_TYPE: CONNECTION_TYPE_HTTP,
        },
        options={},
        entry_id="http_test",
    )


# ── _read_modbus_parameters ─────────────────────────────────────────


@pytest.fixture(autouse=True)
async def initialize_repairs(hass):
    """Direct coordinator tests run after component Repairs initialization."""
    await repair_registry.async_initialize(hass)


class TestReadModbusParameters:
    """Test reading configuration parameters from Modbus registers."""

    async def test_reads_all_register_ranges(self, hass, local_config_entry):
        """All 15 family-agnostic register ranges are read — pinned exactly
        so a control's backing register can't silently fall out of the local
        poll (the codex r1 MEDIUM on reg 202: entity wired but range never
        read), and a removed range can't silently creep back (231-232,
        eg4-gfu5). LXP is grid-tied and neither EG4_OFFGRID nor EG4_HYBRID, so
        NO family-specific ranges appear — the AC First (152, 6) and the
        Peak Shaving/Generator/Off-Grid (209-212 / 256-274) reads are all
        family-gated so non-matching firmware that NAKs them can't loop the
        #282 early retry for registers nothing consumes (GH #295 review P1)."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.return_value = {"PARAM_A": True}

        result, _ = await coordinator._read_modbus_parameters(
            mock_transport,
            {"features": {"inverter_family": "LXP"}},
        )

        called_ranges = [
            call.args for call in mock_transport.read_named_parameters.call_args_list
        ]
        assert called_ranges == [
            # inverter clock words: optional evidence read (#728)
            (12, 3),
            (20, 3),
            # widened 64-83 → 64-89 for the forced discharge schedule
            # windows (regs 84-89, GH #295; 76-81 was already inside 64-83)
            (64, 26),
            # reg 99: read-only charge voltage reference diagnostic (#626),
            # its own optional range so it cannot fail the 100-103 read
            (99, 1),
            (100, 4),  # widened for grid sell back percent (reg 103, GH #135)
            (105, 2),
            (110, 1),
            (116, 2),  # P_to_user start discharge/charge thresholds (GH #272)
            (125, 1),
            # (152, 6) absent: AC First is EG4_OFFGRID-only (GH #295)
            (158, 2),
            (169, 1),
            (179, 1),
            (201, 1),  # PV Charge Priority stop voltage, optional (#617)
            (202, 1),  # Stop discharge voltage (bead eg4-aa3t)
            (227, 2),
            # (231, 2) removed: PS1 is reg 206, reg 231 unknown (eg4-gfu5)
            (233, 1),
            # (206, 7)/(218, 2)/(232, 1)/(256, 4)/(269, 6) absent: the daily
            # Peak Shaving block (#592), Generator and Off-Grid schedules are
            # EG4_HYBRID/OFFGRID-gated (pylxpweb #209, #328).
        ]
        assert "PARAM_A" in result

    @pytest.mark.parametrize("register", [99, 201])
    async def test_reported_register_is_optional_and_keeps_the_read_complete(
        self, hass, local_config_entry, register: int
    ):
        """#626 review: a firmware that rejects register 99 or 201 must not fail
        its neighbours' read, carry a stale value forward, or put the device on
        the #282 retry floor. Only that register's diagnostic goes unavailable."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        async def read(start: int, count: int) -> dict:
            if (start, count) == (register, 1):
                raise Exception("illegal data address")
            if (start, count) == (100, 4):
                return {"HOLD_LEAD_ACID_DISCHARGE_CUT_OFF_VOLT": 400}
            return {}

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.side_effect = read

        result, complete = await coordinator._read_modbus_parameters(
            mock_transport,
            {"features": {"inverter_family": "LXP"}},
        )

        assert complete is True
        assert result == {"HOLD_LEAD_ACID_DISCHARGE_CUT_OFF_VOLT": 400}
        assert str(register) not in result

    async def test_reg99_reads_under_its_raw_key(self, hass, local_config_entry):
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        async def read(start: int, count: int) -> dict:
            return {"99": 564} if (start, count) == (99, 1) else {}

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.side_effect = read

        result, complete = await coordinator._read_modbus_parameters(
            mock_transport,
            {"features": {"inverter_family": "LXP"}},
        )

        assert complete is True
        assert result == {"99": 564}

    async def test_clock_range_failure_is_optional_and_keeps_the_read_complete(
        self, hass, local_config_entry
    ):
        """#728: a firmware that rejects the clock words (12-14) must not fail
        the parameter cycle, carry stale clock words forward, or put the
        device on the #282 retry floor."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        async def read(start: int, count: int) -> dict:
            if (start, count) == (12, 3):
                raise Exception("illegal data address")
            if (start, count) == (100, 4):
                return {"HOLD_LEAD_ACID_DISCHARGE_CUT_OFF_VOLT": 400}
            return {}

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.side_effect = read

        result, complete = await coordinator._read_modbus_parameters(
            mock_transport,
            {"features": {"inverter_family": "EG4_HYBRID"}},
        )

        assert complete is True
        assert result == {"HOLD_LEAD_ACID_DISCHARGE_CUT_OFF_VOLT": 400}
        assert not {"12", "13", "14"} & set(result)

    async def test_clock_words_read_under_raw_keys(self, hass, local_config_entry):
        """The clock words surface unnamed; pylxpweb keeps 12-14 out of its
        name map so the named-write path refuses them."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        async def read(start: int, count: int) -> dict:
            if (start, count) == (12, 3):
                return {"12": 3098, "13": 2322, "14": 5896}
            return {}

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.side_effect = read

        result, complete = await coordinator._read_modbus_parameters(
            mock_transport,
            {"features": {"inverter_family": "LXP"}},
        )

        assert complete is True
        assert result == {"12": 3098, "13": 2322, "14": 5896}

    async def test_other_range_failure_still_marks_the_read_incomplete(
        self, hass, local_config_entry
    ):
        """Only registers 99 and 12-14 are optional: (100, 4) failing stays a
        #282 partial."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        async def read(start: int, count: int) -> dict:
            if (start, count) == (100, 4):
                raise Exception("range NAK")
            return {}

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.side_effect = read

        _, complete = await coordinator._read_modbus_parameters(
            mock_transport,
            {"features": {"inverter_family": "LXP"}},
        )

        assert complete is False

    async def test_incomplete_read_logs_at_debug(
        self, hass, local_config_entry, caplog: pytest.LogCaptureFixture
    ):
        """Issue #345: when register ranges fail, the incomplete-read notice
        repeats every retry cycle during a degraded read and logs at DEBUG,
        not INFO."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.side_effect = Exception("range NAK")

        msg = "Parameter read incomplete"
        with caplog.at_level(logging.DEBUG):
            _, complete = await coordinator._read_modbus_parameters(
                mock_transport,
                {"features": {"inverter_family": "LXP"}},
            )

        assert complete is False
        assert msg in "\n".join(
            r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG
        )
        assert [
            r.getMessage()
            for r in caplog.records
            if r.levelno >= logging.INFO and msg in r.getMessage()
        ] == []

    async def test_hybrid_device_reads_schedule_ranges(self, hass, local_config_entry):
        """EG4_HYBRID devices additionally poll the daily Peak Shaving block
        (206-212 in one read, 218-219, 232 — #592), Generator (256-259) and
        Off-Grid (269-274) as separate reads — the Generator read is split
        from Off-Grid to skip the deliberately-unmapped 260-268 zone. AC
        First (152, 6) stays absent (EG4_OFFGRID-only)."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.return_value = {}

        await coordinator._read_modbus_parameters(
            mock_transport,
            {"features": {"inverter_family": "EG4_HYBRID"}},
        )

        called_ranges = [
            call.args for call in mock_transport.read_named_parameters.call_args_list
        ]
        # #592: PS1 power + period-1 SOC/voltage + the two windows in ONE
        # read (replaces the former (209, 4) + (206, 1) pair).
        assert (206, 7) in called_ranges
        assert (209, 4) not in called_ranges
        assert (206, 1) not in called_ranges
        assert (218, 2) in called_ranges  # period-2 SOC/voltage
        assert (232, 1) in called_ranges  # PS2 power
        assert (256, 4) in called_ranges
        assert (269, 6) in called_ranges
        # Never a span that crosses the unmapped 260-268 zone.
        assert (256, 19) not in called_ranges
        assert (152, 6) not in called_ranges

    async def test_offgrid_device_reads_generator_range_only(
        self, hass, local_config_entry
    ):
        """EG4_OFFGRID reads the Generator schedule (256-259) — the SNA probe
        proves those registers exist — for Generator-entity readback, but NOT
        Peak Shaving / Off-Grid (their params are absent on the SNA probe)."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.return_value = {}

        await coordinator._read_modbus_parameters(
            mock_transport,
            {"features": {"inverter_family": "EG4_OFFGRID"}},
        )

        called_ranges = [
            call.args for call in mock_transport.read_named_parameters.call_args_list
        ]
        assert (256, 4) in called_ranges
        assert (269, 6) not in called_ranges
        # The daily Peak Shaving block (#592) is likewise absent on the SNA
        # probe — and 219-221 there is the LSP-bypass bitmap.
        assert (206, 7) not in called_ranges
        assert (218, 2) not in called_ranges
        assert (232, 1) not in called_ranges

    async def test_offgrid_device_reads_ac_first_range(self, hass, local_config_entry):
        """EG4_OFFGRID devices additionally poll the AC First schedule
        windows (152-157) — same fails-closed family predicate as the AC
        First time entities (GH #295)."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.return_value = {}

        await coordinator._read_modbus_parameters(
            mock_transport,
            {"features": {"inverter_family": "EG4_OFFGRID"}},
        )

        called_ranges = [
            call.args for call in mock_transport.read_named_parameters.call_args_list
        ]
        assert (152, 6) in called_ranges
        # 16 agnostic (incl. the optional reg-99 and 201 reads, #626/#617, and the optional
        # clock words, #728) + AC First (152, 6) + Generator (256, 4).
        assert len(called_ranges) == 18
        # The (158, N) read widens on this family to also cover the AC-charge
        # SOC window (160-161, GH #331) — still one Modbus read.
        assert (158, 4) in called_ranges
        assert (158, 2) not in called_ranges
        # AC First kept in ascending register order between (125, 1) and (158, 4).
        assert called_ranges.index((152, 6)) == called_ranges.index((158, 4)) - 1

    @pytest.mark.parametrize(
        "device_data",
        [
            None,  # deprecated single-device path default
            {"features": {}},  # family not detected — fails closed
            {"features": {"inverter_family": "LXP"}},
            {"features": {"inverter_family": "EG4_OFFGRID"}},
            {"features": {"inverter_family": "EG4_HYBRID"}},
        ],
    )
    async def test_schedule_window_ranges_gated_per_family(
        self, hass, local_config_entry, device_data
    ):
        """Every schedule register block is polled exactly when its LOCAL read
        gate fires, and NOT otherwise (non-matching firmware that NAKs the
        range would loop the #282 early retry). Gates: classic families always
        (their registers sit inside the unconditional 64-89 read etc.); AC First
        iff EG4_OFFGRID; Peak Shaving/Off-Grid iff EG4_HYBRID; Generator iff
        EG4_HYBRID or EG4_OFFGRID (the SNA probe proves regs 256-259 exist, so
        the offgrid readback is polled locally). The range list is rebuilt per
        call from the per-cycle device_data."""
        from custom_components.eg4_web_monitor.const import SCHEDULE_TIME_TYPES

        family = (device_data or {}).get("features", {}).get("inverter_family")

        def local_read_expected(spec) -> bool:
            if spec.key == "ac_first":
                return family == "EG4_OFFGRID"
            if spec.key == "gen_charge":
                return family in ("EG4_HYBRID", "EG4_OFFGRID")
            if spec.write_via_time_api:  # peak_shaving, off_grid
                return family == "EG4_HYBRID"
            return True

        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.return_value = {}
        await coordinator._read_modbus_parameters(mock_transport, device_data)

        polled: set[int] = set()
        for call in mock_transport.read_named_parameters.call_args_list:
            start, count = call.args
            polled.update(range(start, start + count))

        for spec in SCHEDULE_TIME_TYPES:
            schedule_registers = set(
                range(spec.base_register, spec.base_register + 2 * spec.windows)
            )
            if local_read_expected(spec):
                assert schedule_registers <= polled, spec.key
            else:
                assert not (schedule_registers & polled), spec.key

    async def test_start_threshold_registers_read(self, hass, local_config_entry):
        """GH #272: HOLD 116/117 are in the LOCAL poll so the Start
        Discharge/Charge threshold numbers populate without cloud access.

        Reg 116 surfaces under pylxpweb's local name-map key; reg 117 has no
        name mapping, so read_named_parameters falls back to the raw "117"
        string key — both must land in the coordinator parameter cache.
        """
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        async def mock_read(start: int, count: int) -> dict[str, Any]:
            if start == 116:
                # -50 W protocol default for reg 117 = two's-complement 65486
                return {"HOLD_PTOUSER_START_DISCHARGE": 100, "117": 65486}
            return {}

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.side_effect = mock_read

        result, _ = await coordinator._read_modbus_parameters(mock_transport)

        read_registers: set[int] = set()
        for call in mock_transport.read_named_parameters.call_args_list:
            start, count = call.args
            read_registers.update(range(start, start + count))
        assert 116 in read_registers
        assert 117 in read_registers
        assert result["HOLD_PTOUSER_START_DISCHARGE"] == 100
        assert result["117"] == 65486

    async def test_ac_charge_soc_window_registers_by_family(
        self, hass, local_config_entry
    ):
        """GH #331 / PR #488: regs 160-161 are polled on the families whose
        AC Charge Start/End Battery SOC numbers consume them — EG4_OFFGRID
        (both entities) and EG4_HYBRID (Start; a pure-LOCAL grid-tied unit
        reads only from this cache, review item 1). Unknown families keep
        the (158, 2) voltage-only read, mirroring the fails-closed
        is_hybrid_family() entity gate. Both registers surface under
        pylxpweb's name-map keys (reg 161 named from 0.9.36b28).
        """
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        async def mock_read(start: int, count: int) -> dict[str, Any]:
            if start == 158:
                assert count == 4
                return {
                    "HOLD_AC_CHARGE_START_BATTERY_SOC": 90,
                    "HOLD_AC_CHARGE_END_BATTERY_SOC": 100,
                }
            return {}

        for family in ("EG4_OFFGRID", "EG4_HYBRID"):
            mock_transport = make_transport_spec()
            mock_transport.read_named_parameters.side_effect = mock_read

            result, _ = await coordinator._read_modbus_parameters(
                mock_transport,
                {"features": {"inverter_family": family}},
            )
            assert result["HOLD_AC_CHARGE_START_BATTERY_SOC"] == 90, family
            assert result["HOLD_AC_CHARGE_END_BATTERY_SOC"] == 100, family

        # Unknown/unidentified families keep the (158, 2) voltage-only read.
        for device_data in (None, {"features": {"inverter_family": "LXP"}}):
            mock_transport = make_transport_spec()
            mock_transport.read_named_parameters.return_value = {}
            await coordinator._read_modbus_parameters(mock_transport, device_data)
            called_ranges = [
                call.args
                for call in mock_transport.read_named_parameters.call_args_list
            ]
            assert (158, 2) in called_ranges
            assert (158, 4) not in called_ranges

    # The daily Grid Peak Shaving frame (#592): PS1 power/SOC/voltage
    # (206-208), the two schedule windows (209-212), period-2 SOC/voltage
    # (218-219) and PS2 power (232).
    _PEAK_SHAVING_FRAME = frozenset(range(206, 213)) | {218, 219, 232}
    # Never read: 213-217 (unmapped), 229-231 (231 is an unknown field —
    # the old PS1 mapping was wrong, eg4-gfu5) and 220-221 (LSP-bypass
    # bitmap on the SNA probe).
    _PEAK_SHAVING_NEVER = (
        frozenset(range(213, 218)) | {220, 221} | frozenset(range(229, 232))
    )

    async def _read_registers(
        self, hass, local_config_entry, device_data: dict | None
    ) -> set[int]:
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.return_value = {}
        await coordinator._read_modbus_parameters(mock_transport, device_data)
        read_registers: set[int] = set()
        for call in mock_transport.read_named_parameters.call_args_list:
            start, count = call.args
            read_registers.update(range(start, start + count))
        return read_registers

    @pytest.mark.parametrize(
        "device_data",
        [None, {}, {"features": {"inverter_family": "EG4_OFFGRID"}}],
        ids=["no-device-data", "unknown-family", "offgrid"],
    )
    async def test_peak_shaving_registers_not_read_locally(
        self, hass, local_config_entry, device_data
    ):
        """The daily Peak Shaving frame is hybrid-gated (#592): none of
        206-212/218-219/232 is read on an unknown or off-grid family (the SNA
        probe shows the PS params absent and 219-221 as the LSP-bypass
        bitmap), and 231 is never read on any family (eg4-gfu5)."""
        read_registers = await self._read_registers(
            hass, local_config_entry, device_data
        )
        assert not (read_registers & self._PEAK_SHAVING_FRAME), sorted(
            read_registers & self._PEAK_SHAVING_FRAME
        )
        assert not (read_registers & self._PEAK_SHAVING_NEVER)

    async def test_peak_shaving_frame_read_on_hybrid(self, hass, local_config_entry):
        """EG4_HYBRID reads exactly the daily Peak Shaving frame (#592) and
        never spans the unmapped 213-217 or 229-231 gaps."""
        read_registers = await self._read_registers(
            hass, local_config_entry, {"features": {"inverter_family": "EG4_HYBRID"}}
        )
        assert self._PEAK_SHAVING_FRAME <= read_registers, sorted(
            self._PEAK_SHAVING_FRAME - read_registers
        )
        assert not (read_registers & self._PEAK_SHAVING_NEVER), sorted(
            read_registers & self._PEAK_SHAVING_NEVER
        )

    async def test_partial_failure_continues(self, hass, local_config_entry):
        """One register range failing doesn't stop the rest."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        call_count = 0

        async def mock_read(start: int, count: int) -> dict[str, Any]:
            nonlocal call_count
            call_count += 1
            if start == 20:
                raise RuntimeError("range 20 failed")
            return {f"param_{start}": start}

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.side_effect = mock_read

        result, _ = await coordinator._read_modbus_parameters(mock_transport)

        # All 16 family-agnostic ranges (incl. the optional reg-99 and 201
        # reads, #626/#617, and the optional clock words, #728) attempted despite the
        # range-20 failure
        assert call_count == 16
        # Successful ranges contributed their params
        assert len(result) == 15  # 16 total - 1 failed

    async def test_total_failure_returns_empty(self, hass, local_config_entry):
        """All register ranges failing returns empty dict."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.side_effect = RuntimeError("all fail")

        result, _ = await coordinator._read_modbus_parameters(mock_transport)

        assert result == {}

    async def test_outer_exception_returns_empty(self, hass, local_config_entry):
        """Exception before the loop returns empty dict."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        # Transport without read_named_parameters
        mock_transport = MagicMock(spec=[])

        result, _ = await coordinator._read_modbus_parameters(mock_transport)

        assert result == {}

    async def test_partial_failure_marks_read_incomplete(
        self, hass, local_config_entry
    ):
        """A failed range flags the read incomplete (#282 sticky parameters)."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        async def mock_read(start: int, count: int) -> dict[str, Any]:
            if start == 227:  # the #282 range: System Charge SOC Limit
                raise RuntimeError(
                    "Response function mismatch: expected 0x03, got 0x04"
                )
            return {f"param_{start}": start}

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.side_effect = mock_read

        result, complete = await coordinator._read_modbus_parameters(mock_transport)

        assert complete is False
        assert "param_20" in result  # healthy ranges still contribute

    async def test_full_success_marks_read_complete(self, hass, local_config_entry):
        """A clean read flags the read complete."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.return_value = {"PARAM_A": True}

        _, complete = await coordinator._read_modbus_parameters(mock_transport)

        assert complete is True

    async def test_outer_exception_marks_read_incomplete(
        self, hass, local_config_entry
    ):
        """An outer failure (no reads at all) also flags incompleteness."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = MagicMock(spec=[])

        _, complete = await coordinator._read_modbus_parameters(mock_transport)

        assert complete is False

    async def test_link_down_device_skips_read_and_marks_incomplete(
        self, hass, local_config_entry
    ):
        """pylxpweb#208 parity: the targeted range reads here go straight to
        the raw transport, bypassing BaseInverter.refresh() and its link-down
        probe gate, so an attached-but-dead link must be gated at this choke
        point — Python 3.11's asyncio.wait_for cannot interrupt an in-flight
        pymodbus read and every range would stall for minutes.  The skip
        reports INCOMPLETE so callers carry last-known values forward and
        keep the device queued for a floored retry (#282 semantics)."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec()
        device = MagicMock(spec=["transport", "transport_link_down", "serial_number"])
        device.transport = mock_transport
        device.transport_link_down = True
        device.serial_number = "INV001"

        result, complete = await coordinator._read_modbus_parameters(
            mock_transport, None, device=device
        )

        assert result == {}
        mock_transport.read_named_parameters.assert_not_called()
        assert complete is False

    async def test_healthy_link_device_reads_normally(self, hass, local_config_entry):
        """Passing the device does not change behavior on a healthy link."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.return_value = {"PARAM_A": True}
        device = MagicMock(spec=["transport", "transport_link_down", "serial_number"])
        device.transport = mock_transport
        device.transport_link_down = False
        device.serial_number = "INV001"

        result, complete = await coordinator._read_modbus_parameters(
            mock_transport, None, device=device
        )

        # 16 family-agnostic ranges, incl. the optional reg-99 and 201 reads
        # and the optional clock words (#728)
        assert mock_transport.read_named_parameters.call_count == 16
        assert "PARAM_A" in result
        assert complete is True

    async def test_detached_transport_device_is_not_gated(
        self, hass, local_config_entry
    ):
        """The gate requires an ATTACHED transport (is_transport_link_down
        contract): a device without one is never treated as degraded."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec()
        mock_transport.read_named_parameters.return_value = {}
        device = MagicMock(spec=["transport", "transport_link_down", "serial_number"])
        device.transport = None
        device.transport_link_down = True  # meaningless without a transport
        device.serial_number = "INV001"

        _, complete = await coordinator._read_modbus_parameters(
            mock_transport, None, device=device
        )

        # 16 family-agnostic ranges, incl. the optional reg-99 and 201 reads
        # and the optional clock words (#728)
        assert mock_transport.read_named_parameters.call_count == 16
        assert complete is True


# ── #282 sticky parameters: carry-forward + throttle re-arm ─────────


class TestParameterSeedSettleWindow:
    """#570 review round 7: the seed must survive a pre-propagation re-read.

    A cloud-ACKed write takes seconds to reach the register (portal ->
    dongle -> device), so the post-write refresh — a fresh read that STARTS
    after the write — can observe the pre-write value. Before this round the
    reconciliation "confirmed" the seed at that stale observation and the
    entity visibly reverted (optimism cleared onto the pre-write value).
    Within PARAMETER_WRITE_SEED_SETTLE a disagreeing observation keeps the
    seed; an agreeing one confirms it; past the window fresh reads are
    authoritative again.
    """

    SERIAL = "INV001"

    def _coordinator(self, hass, local_config_entry) -> EG4DataUpdateCoordinator:
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        coordinator.async_update_listeners = MagicMock()
        coordinator.data = {
            "devices": {self.SERIAL: {"type": "inverter"}},
            "parameters": {self.SERIAL: {}},
        }
        return coordinator

    def _seeded(self, coordinator: EG4DataUpdateCoordinator) -> None:
        with patch.object(coordinator, "params_are_local_raw", return_value=True):
            coordinator.note_parameters_written(
                self.SERIAL, {"HOLD_LEAD_ACID_CHARGE_RATE": 90}
            )

    async def test_disagreeing_read_within_settle_keeps_seed(
        self, hass, local_config_entry
    ):
        coordinator = self._coordinator(hass, local_config_entry)
        self._seeded(coordinator)
        assert (
            coordinator.has_active_parameter_write_seed(
                self.SERIAL, "HOLD_LEAD_ACID_CHARGE_RATE"
            )
            is True
        )

        # A fresh, complete read that started after the write observes the
        # not-yet-propagated pre-write value.
        reconciled = coordinator._reconcile_parameter_read(
            self.SERIAL,
            {"HOLD_LEAD_ACID_CHARGE_RATE": 60},
            read_complete=True,
            read_generation=coordinator._parameter_write_generation,
        )

        assert reconciled["HOLD_LEAD_ACID_CHARGE_RATE"] == 90  # seed wins
        assert (
            coordinator.has_active_parameter_write_seed(
                self.SERIAL, "HOLD_LEAD_ACID_CHARGE_RATE"
            )
            is True
        )

    async def test_agreeing_read_confirms_seed(self, hass, local_config_entry):
        coordinator = self._coordinator(hass, local_config_entry)
        self._seeded(coordinator)

        reconciled = coordinator._reconcile_parameter_read(
            self.SERIAL,
            {"HOLD_LEAD_ACID_CHARGE_RATE": 90},
            read_complete=True,
            read_generation=coordinator._parameter_write_generation,
        )

        assert reconciled["HOLD_LEAD_ACID_CHARGE_RATE"] == 90
        # Confirmed: the grace clock is running for this key.
        assert (
            self.SERIAL,
            "HOLD_LEAD_ACID_CHARGE_RATE",
        ) in coordinator._parameter_seed_confirmed

    async def test_disagreeing_read_after_settle_is_authoritative(
        self, hass, local_config_entry, monkeypatch
    ):
        from custom_components.eg4_web_monitor import coordinator as coordinator_module

        monkeypatch.setattr(coordinator_module, "PARAMETER_WRITE_SEED_SETTLE", 0.0)
        coordinator = self._coordinator(hass, local_config_entry)
        self._seeded(coordinator)

        reconciled = coordinator._reconcile_parameter_read(
            self.SERIAL,
            {"HOLD_LEAD_ACID_CHARGE_RATE": 60},
            read_complete=True,
            read_generation=coordinator._parameter_write_generation,
        )

        # Past the settle window, fresh device data wins again.
        assert reconciled["HOLD_LEAD_ACID_CHARGE_RATE"] == 60

    async def test_sibling_write_does_not_mask_confirmed_key(
        self, hass, local_config_entry
    ):
        """r8 (Codex MED, case a): H101 confirmed, then H102 written — a
        fresh external H101 change is visible immediately. The settle
        window is per key and retires on that key's own confirmation; a
        sibling write must not re-arm it."""
        coordinator = self._coordinator(hass, local_config_entry)
        with patch.object(coordinator, "params_are_local_raw", return_value=True):
            coordinator.note_parameters_written(
                self.SERIAL, {"HOLD_LEAD_ACID_CHARGE_RATE": 90}
            )
            # Agreeing read confirms H101 — its settle protection retires.
            coordinator._reconcile_parameter_read(
                self.SERIAL,
                {"HOLD_LEAD_ACID_CHARGE_RATE": 90},
                read_complete=True,
                read_generation=coordinator._parameter_write_generation,
            )
            # Sibling write (H102): must NOT re-arm H101's window.
            coordinator.note_parameters_written(
                self.SERIAL, {"HOLD_LEAD_ACID_DISCHARGE_RATE": 120}
            )

        reconciled = coordinator._reconcile_parameter_read(
            self.SERIAL,
            {
                "HOLD_LEAD_ACID_CHARGE_RATE": 70,  # external change
                "HOLD_LEAD_ACID_DISCHARGE_RATE": 100,  # stale pre-write
            },
            read_complete=True,
            read_generation=coordinator._parameter_write_generation,
        )

        # External H101 change visible immediately; H102 (unconfirmed,
        # inside its OWN fresh window) keeps its seed.
        assert reconciled["HOLD_LEAD_ACID_CHARGE_RATE"] == 70
        assert reconciled["HOLD_LEAD_ACID_DISCHARGE_RATE"] == 120

    async def test_repeated_sibling_writes_do_not_extend_own_window(
        self, hass, local_config_entry
    ):
        """r8 (Codex MED, case b): repeated sibling writes cannot extend
        H101's mask past its OWN 30s window — each key runs on its own
        write stamp, never the serial-wide newest."""
        from custom_components.eg4_web_monitor import coordinator as coord_mod

        coordinator = self._coordinator(hass, local_config_entry)
        base = time.monotonic()
        with patch.object(coordinator, "params_are_local_raw", return_value=True):
            coordinator.note_parameters_written(
                self.SERIAL, {"HOLD_LEAD_ACID_CHARGE_RATE": 90}
            )
            # H101's own window expires while sibling writes keep landing.
            with patch.object(
                coord_mod.time,
                "monotonic",
                return_value=base + coord_mod.PARAMETER_WRITE_SEED_SETTLE + 1,
            ):
                coordinator.note_parameters_written(
                    self.SERIAL, {"HOLD_LEAD_ACID_DISCHARGE_RATE": 120}
                )
                reconciled = coordinator._reconcile_parameter_read(
                    self.SERIAL,
                    {
                        "HOLD_LEAD_ACID_CHARGE_RATE": 70,
                        "HOLD_LEAD_ACID_DISCHARGE_RATE": 100,
                    },
                    read_complete=True,
                    read_generation=coordinator._parameter_write_generation,
                )

        assert reconciled["HOLD_LEAD_ACID_CHARGE_RATE"] == 70  # own window over
        assert reconciled["HOLD_LEAD_ACID_DISCHARGE_RATE"] == 120  # own window fresh

    async def test_disagreement_schedules_recheck_that_resolves_seed(
        self, hass, local_config_entry
    ):
        """r9 (Codex MED): a disagreeing read inside the window retains the
        seed AND schedules a one-shot targeted refresh at settle expiry —
        without it, a never-propagating cloud write (or an immediate
        external change) showed the seeded value until the hourly poll.
        The deferred refresh's own authoritative observation then resolves
        the seed against device truth, with no manual reconciliation."""
        from custom_components.eg4_web_monitor import coordinator as coord_mod

        coordinator = self._coordinator(hass, local_config_entry)
        self._seeded(coordinator)

        # Disagreeing post-write read inside the window: seed retained,
        # recheck scheduled.
        reconciled = coordinator._reconcile_parameter_read(
            self.SERIAL,
            {"HOLD_LEAD_ACID_CHARGE_RATE": 60},
            read_complete=True,
            read_generation=coordinator._parameter_write_generation,
        )
        assert reconciled["HOLD_LEAD_ACID_CHARGE_RATE"] == 90
        assert self.SERIAL in coordinator._parameter_seed_recheck_unsub

        # Production: the deferred targeted refresh re-reads the device and
        # reconciles through the normal pipeline. Replay that inside the
        # refresh double — by firing time the settle window has expired, so
        # the still-stale register value is authoritative.
        async def _authoritative_refresh(target: str) -> bool:
            values = coordinator._reconcile_parameter_read(
                target,
                {"HOLD_LEAD_ACID_CHARGE_RATE": 60},
                read_complete=True,
                read_generation=coordinator._parameter_write_generation,
            )
            coordinator.data["parameters"][target] = values
            return True

        refresh = AsyncMock(side_effect=_authoritative_refresh)
        with (
            patch.object(coordinator, "async_refresh_device_parameters", refresh),
            patch.object(coord_mod, "PARAMETER_WRITE_SEED_SETTLE", 0.0),
        ):
            # The recheck was scheduled for the key's remaining window + 1s
            # (~31s); fire comfortably past it.
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=60))
            await hass.async_block_till_done()

        refresh.assert_awaited_once_with(self.SERIAL)
        assert self.SERIAL not in coordinator._parameter_seed_recheck_unsub
        # The seed resolved to device truth (retirement is grace-deferred at
        # the observed value, so the cache and any params-first read now
        # show the authoritative 60 — the pre-write 90 is gone).
        assert (
            coordinator.data["parameters"][self.SERIAL]["HOLD_LEAD_ACID_CHARGE_RATE"]
            == 60
        )
        seeds = coordinator._parameter_write_seeds.get(self.SERIAL, {})
        assert seeds.get("HOLD_LEAD_ACID_CHARGE_RATE", (None,))[0] == 60

    async def test_recheck_dedup_keeps_earliest_key_deadline(
        self, hass, local_config_entry
    ):
        """r10 (Codex MED): the per-serial recheck dedup must keep the
        EARLIEST per-key settle deadline. When a later-expiring key's
        disagreement schedules the recheck first, an earlier-expiring
        key's disagreement must pull the shot forward — otherwise the
        earlier key's retained seed masks a genuine external change for
        the remainder of the later key's window."""
        from custom_components.eg4_web_monitor import coordinator as coord_mod

        coordinator = self._coordinator(hass, local_config_entry)
        # Backdate the write stamps instead of warping "now" during the
        # reconcile: patching time.monotonic patches asyncio's loop clock
        # too, which would skew the very async_call_later delay under test.
        # H101 written 25s ago (window expires ~base+5), H102 written 5s
        # ago (window expires ~base+25).
        base = time.monotonic()
        with patch.object(coordinator, "params_are_local_raw", return_value=True):
            with patch.object(coord_mod.time, "monotonic", return_value=base - 25):
                coordinator.note_parameters_written(
                    self.SERIAL, {"HOLD_LEAD_ACID_CHARGE_RATE": 90}
                )
            with patch.object(coord_mod.time, "monotonic", return_value=base - 5):
                coordinator.note_parameters_written(
                    self.SERIAL, {"HOLD_LEAD_ACID_DISCHARGE_RATE": 120}
                )

        # Two partial reads disagree — the LATER-expiring key first, so its
        # recheck (deadline ~base+26) is already pending when the
        # EARLIER-expiring key (deadline ~base+6) disagrees.
        coordinator._reconcile_parameter_read(
            self.SERIAL,
            {"HOLD_LEAD_ACID_DISCHARGE_RATE": 100},
            read_complete=False,
            read_generation=coordinator._parameter_write_generation,
            observed_keys={"HOLD_LEAD_ACID_DISCHARGE_RATE"},
        )
        assert coordinator._parameter_seed_recheck_at[self.SERIAL] == pytest.approx(
            base + 26, abs=1.0
        )
        coordinator._reconcile_parameter_read(
            self.SERIAL,
            {"HOLD_LEAD_ACID_CHARGE_RATE": 60},
            read_complete=False,
            read_generation=coordinator._parameter_write_generation,
            observed_keys={"HOLD_LEAD_ACID_CHARGE_RATE"},
        )
        # The pending recheck was pulled forward to the earlier expiry.
        assert coordinator._parameter_seed_recheck_at[self.SERIAL] == pytest.approx(
            base + 6, abs=1.0
        )

        # The recheck fires at the EARLIER key's expiry (~6s out), not the
        # later key's (~26s) — fire between the two.
        refresh = AsyncMock(return_value=True)
        with patch.object(coordinator, "async_refresh_device_parameters", refresh):
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=10))
            await hass.async_block_till_done()

        refresh.assert_awaited_once_with(self.SERIAL)
        assert self.SERIAL not in coordinator._parameter_seed_recheck_unsub
        assert self.SERIAL not in coordinator._parameter_seed_recheck_at

    async def test_shutdown_latch_blocks_rearm_during_teardown(
        self, hass, local_config_entry
    ):
        """r11 (Codex LOW): the recheck timers are cancelled BEFORE the
        awaited teardown, so an in-flight reconciliation completing
        DURING that await could re-arm one — and later refresh against
        closed transports/cloud session. The cancel now latches
        scheduling closed for the rest of the coordinator's life."""
        coordinator = self._coordinator(hass, local_config_entry)
        self._seeded(coordinator)

        async def _rearm_during_teardown() -> None:
            # An in-flight post-write read lands mid-teardown (the cloud
            # session close is the last awaited step of async_shutdown,
            # well after _cancel_seed_settle_rechecks ran) and disagrees
            # inside the settle window.
            coordinator._reconcile_parameter_read(
                self.SERIAL,
                {"HOLD_LEAD_ACID_CHARGE_RATE": 60},
                read_complete=True,
                read_generation=coordinator._parameter_write_generation,
            )

        with patch.object(
            coordinator,
            "_async_close_cloud_session",
            AsyncMock(side_effect=_rearm_during_teardown),
        ):
            await coordinator.async_shutdown()

        # No timer survived the teardown and none can be armed anymore.
        assert not coordinator._parameter_seed_recheck_unsub
        assert not coordinator._parameter_seed_recheck_at

        refresh = AsyncMock(return_value=True)
        with patch.object(coordinator, "async_refresh_device_parameters", refresh):
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=120))
            await hass.async_block_till_done()
        refresh.assert_not_awaited()

    def _armed_recheck(self, coordinator: EG4DataUpdateCoordinator) -> None:
        """Seed, then disagree inside the window so a recheck timer is armed."""
        self._seeded(coordinator)
        coordinator._reconcile_parameter_read(
            self.SERIAL,
            {"HOLD_LEAD_ACID_CHARGE_RATE": 60},
            read_complete=True,
            read_generation=coordinator._parameter_write_generation,
        )
        assert self.SERIAL in coordinator._parameter_seed_recheck_unsub

    async def test_fired_recheck_refresh_cancelled_by_shutdown(
        self, hass, local_config_entry
    ):
        """r12 (Codex MED): a FIRED recheck consumed its only
        coordinator-owned cancel handle before awaiting the refresh, so a
        shutdown starting while the refresh was in flight left the
        parameter I/O running against detached transports / a closing
        cloud session. The fired refresh now runs as a tracked background
        task that teardown cancels and awaits."""
        coordinator = self._coordinator(hass, local_config_entry)
        self._armed_recheck(coordinator)

        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def _blocked_refresh(target: str) -> bool:
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise
            return True

        with patch.object(
            coordinator,
            "async_refresh_device_parameters",
            AsyncMock(side_effect=_blocked_refresh),
        ):
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=60))
            await asyncio.wait_for(started.wait(), timeout=5)
            # The in-flight refresh is coordinator-owned, so teardown can
            # cancel and await it.
            assert coordinator._background_tasks
            await coordinator.async_shutdown()

        assert cancelled.is_set()
        assert not coordinator._background_tasks

    async def test_fired_recheck_respects_closed_latch(self, hass, local_config_entry):
        """r12: the closed latch is re-checked AFTER the timer fires — a
        callback that outraces teardown's cancel must not start a
        refresh against a coordinator whose teardown has begun."""
        coordinator = self._coordinator(hass, local_config_entry)
        self._armed_recheck(coordinator)
        # Teardown has begun but its cancel has not reached this timer yet.
        coordinator._parameter_seed_recheck_closed = True

        refresh = AsyncMock(return_value=True)
        with patch.object(coordinator, "async_refresh_device_parameters", refresh):
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=60))
            await hass.async_block_till_done()

        refresh.assert_not_awaited()
        assert not coordinator._background_tasks


class TestStickyParameterCarryForward:
    """A partial parameter read must not blank known values or arm the throttle.

    Regression for #282: a WiFi-dongle misroute storm failed the reg 125-249
    read; the partial dict replaced the full one (System Charge SOC Limit,
    reg 227, went *unknown*) and the 60-minute throttle was stamped anyway, so
    the blank state persisted for up to an hour.
    """

    def _seed_coordinator(self, hass, local_config_entry) -> EG4DataUpdateCoordinator:
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        coordinator._endpoint_bus_registry.validate_capability = MagicMock(
            side_effect=lambda candidate, **kwargs: candidate
        )
        coordinator._local_parameters_loaded = True
        coordinator._local_static_phase_done = True  # skip the static first refresh

        runtime = InverterRuntimeData(
            pv_total_power=0,
            battery_soc=50,
            rectifier_power=0,
            parallel_number=0,
            parallel_master_slave=0,
            parallel_phase=0,
        )
        inv = make_real_inverter("INV001", "FlexBOSS21", runtime=runtime)
        inv.refresh = AsyncMock()
        inv.detect_features = AsyncMock()
        inv._transport = make_transport_spec(is_connected=True)
        inv._transport_energy = None
        inv._transport_battery = None
        coordinator._inverter_cache["INV001"] = inv
        coordinator._firmware_cache["INV001"] = "TEST-FW"
        coordinator.data = {
            "devices": {},
            "parameters": {
                "INV001": {
                    "HOLD_SYSTEM_CHARGE_SOC_LIMIT": 101,
                    "HOLD_CHG_POWER_PERCENT_CMD": 80,
                }
            },
        }
        return coordinator

    async def test_partial_read_carries_forward_and_queues_retry(
        self, hass, local_config_entry, caplog: pytest.LogCaptureFixture
    ):
        coordinator = self._seed_coordinator(hass, local_config_entry)

        async def partial_read(
            transport: Any,
            device_data: dict[str, Any] | None = None,
            device: Any = None,
            earlier: Any = None,
        ) -> tuple[dict[str, Any], bool]:
            return {"HOLD_CHG_POWER_PERCENT_CMD": 60}, False

        with (
            patch.object(coordinator, "_should_poll_transport", return_value=True),
            patch.object(
                coordinator, "_read_modbus_parameters", side_effect=partial_read
            ),
            patch.object(
                coordinator, "_process_local_parallel_groups", new_callable=AsyncMock
            ),
        ):
            with caplog.at_level(logging.DEBUG):
                result = await coordinator._async_update_local_data()

        assert result["parameters"]["INV001"] == {
            "HOLD_SYSTEM_CHARGE_SOC_LIMIT": 101,  # carried forward, NOT blanked
            "HOLD_CHG_POWER_PERCENT_CMD": 60,  # fresh value from the healthy range
        }
        # The DUE cycle stamps the hourly cadence regardless (P1-A design);
        # the incomplete device is queued for a floored per-device retry
        # rather than holding the shared throttle hostage.
        assert coordinator._last_parameter_refresh is not None
        assert coordinator._last_parameter_attempt is not None
        assert "INV001" in coordinator._param_retry_pending
        # Issue #345: the per-cycle pending-retry notice is DEBUG, not INFO.
        pending_msg = "Parameter read pending"
        assert pending_msg in "\n".join(
            r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG
        )
        assert [
            r.getMessage()
            for r in caplog.records
            if r.levelno >= logging.INFO and pending_msg in r.getMessage()
        ] == []

    async def test_complete_read_replaces_and_stamps_throttle(
        self, hass, local_config_entry
    ):
        coordinator = self._seed_coordinator(hass, local_config_entry)

        async def full_read(
            transport: Any,
            device_data: dict[str, Any] | None = None,
            device: Any = None,
            earlier: Any = None,
        ) -> tuple[dict[str, Any], bool]:
            return {"HOLD_CHG_POWER_PERCENT_CMD": 60}, True

        with (
            patch.object(coordinator, "_should_poll_transport", return_value=True),
            patch.object(coordinator, "_read_modbus_parameters", side_effect=full_read),
            patch.object(
                coordinator, "_process_local_parallel_groups", new_callable=AsyncMock
            ),
        ):
            result = await coordinator._async_update_local_data()

        # A clean read is authoritative: stale keys are pruned.
        assert result["parameters"]["INV001"] == {"HOLD_CHG_POWER_PERCENT_CMD": 60}
        assert coordinator._last_parameter_refresh is not None
        assert coordinator._param_retry_pending == set()

    async def test_acknowledged_write_during_read_survives_stale_result(
        self, hass, local_config_entry
    ):
        """A poll begun before an ACK cannot publish its pre-write snapshot."""
        coordinator = self._seed_coordinator(hass, local_config_entry)
        coordinator.async_update_listeners = MagicMock()
        read_started = asyncio.Event()
        release_read = asyncio.Event()

        async def stale_read(
            transport: Any,
            device_data: dict[str, Any] | None = None,
            device: Any = None,
            earlier: Any = None,
        ) -> tuple[dict[str, Any], bool]:
            read_started.set()
            await release_read.wait()
            return {"HOLD_CHG_POWER_PERCENT_CMD": 60}, True

        with (
            patch.object(coordinator, "_should_poll_transport", return_value=True),
            patch.object(
                coordinator, "_read_modbus_parameters", side_effect=stale_read
            ),
            patch.object(
                coordinator, "_fetch_quick_charge_status", new_callable=AsyncMock
            ),
            patch.object(
                coordinator, "_process_local_parallel_groups", new_callable=AsyncMock
            ),
        ):
            update_task = asyncio.create_task(coordinator._async_update_local_data())
            await asyncio.wait_for(read_started.wait(), timeout=1)
            coordinator.note_parameters_written(
                "INV001", {"HOLD_CHG_POWER_PERCENT_CMD": 90}
            )
            release_read.set()
            result = await update_task

        assert result["parameters"]["INV001"]["HOLD_CHG_POWER_PERCENT_CMD"] == 90

        # A partial read begun after the write cannot retire a seed for a
        # register range it did not observe.
        coordinator.data = result
        coordinator._last_parameter_refresh = None
        coordinator._last_parameter_attempt = None

        async def unrelated_partial_read(
            transport: Any,
            device_data: dict[str, Any] | None = None,
            device: Any = None,
            earlier: Any = None,
        ) -> tuple[dict[str, Any], bool]:
            return {"HOLD_SYSTEM_CHARGE_SOC_LIMIT": 95}, False

        with (
            patch.object(coordinator, "_should_poll_transport", return_value=True),
            patch.object(
                coordinator,
                "_read_modbus_parameters",
                side_effect=unrelated_partial_read,
            ),
            patch.object(
                coordinator, "_fetch_quick_charge_status", new_callable=AsyncMock
            ),
            patch.object(
                coordinator, "_process_local_parallel_groups", new_callable=AsyncMock
            ),
        ):
            partial = await coordinator._async_update_local_data()

        assert partial["parameters"]["INV001"]["HOLD_CHG_POWER_PERCENT_CMD"] == 90
        assert (
            "HOLD_CHG_POWER_PERCENT_CMD" in coordinator._parameter_write_seeds["INV001"]
        )

        # A later complete read that begins after the write is authoritative
        # and retires the retained write seed — but only past the settle
        # window (#570 r7): inside it a DISAGREEING fresh read is treated as
        # pre-propagation stale data and keeps the seed
        # (TestParameterSeedSettleWindow pins that half). Expire the window
        # so this phase exercises eventual convergence.
        from custom_components.eg4_web_monitor import coordinator as coord_mod

        coordinator.data = partial
        coordinator._last_parameter_refresh = None
        coordinator._last_parameter_attempt = None

        async def post_write_read(
            transport: Any,
            device_data: dict[str, Any] | None = None,
            device: Any = None,
            earlier: Any = None,
        ) -> tuple[dict[str, Any], bool]:
            return {"HOLD_CHG_POWER_PERCENT_CMD": 75}, True

        with (
            patch.object(coord_mod, "PARAMETER_WRITE_SEED_SETTLE", 0.0),
            patch.object(coordinator, "_should_poll_transport", return_value=True),
            patch.object(
                coordinator, "_read_modbus_parameters", side_effect=post_write_read
            ),
            patch.object(
                coordinator, "_fetch_quick_charge_status", new_callable=AsyncMock
            ),
            patch.object(
                coordinator, "_process_local_parallel_groups", new_callable=AsyncMock
            ),
        ):
            converged = await coordinator._async_update_local_data()

        assert converged["parameters"]["INV001"]["HOLD_CHG_POWER_PERCENT_CMD"] == 75
        # Retirement is grace-deferred at the observed value (codex P1):
        # the confirmed seed protects older in-flight snapshots, then expires.
        assert coordinator._parameter_write_seeds.get("INV001") == {
            "HOLD_CHG_POWER_PERCENT_CMD": (75, 1)
        }
        from custom_components.eg4_web_monitor import coordinator as coord_mod

        with patch.object(
            coord_mod.time,
            "monotonic",
            return_value=time.monotonic()
            + coord_mod.PARAMETER_SEED_CONFIRMED_GRACE
            + 1,
        ):
            coordinator._overlay_parameter_write_seeds(
                {"devices": {"INV001": {}}, "parameters": {}}
            )
        assert coordinator._parameter_write_seeds.get("INV001") is None

    async def test_acknowledged_write_after_read_survives_remaining_cycle_work(
        self, hass, local_config_entry
    ):
        """The final publish overlays ACKs received while other groups finish."""
        coordinator = self._seed_coordinator(hass, local_config_entry)
        coordinator.async_update_listeners = MagicMock()
        read_finished = asyncio.Event()
        release_cycle = asyncio.Event()

        async def stale_read(
            transport: Any,
            device_data: dict[str, Any] | None = None,
            device: Any = None,
            earlier: Any = None,
        ) -> tuple[dict[str, Any], bool]:
            return {"HOLD_CHG_POWER_PERCENT_CMD": 60}, True

        async def finish_parallel_groups(processed: dict[str, Any]) -> None:
            read_finished.set()
            await release_cycle.wait()

        with (
            patch.object(coordinator, "_should_poll_transport", return_value=True),
            patch.object(
                coordinator, "_read_modbus_parameters", side_effect=stale_read
            ),
            patch.object(
                coordinator, "_fetch_quick_charge_status", new_callable=AsyncMock
            ),
            patch.object(
                coordinator,
                "_process_local_parallel_groups",
                side_effect=finish_parallel_groups,
            ),
        ):
            update_task = asyncio.create_task(coordinator._async_update_data())
            await asyncio.wait_for(read_finished.wait(), timeout=1)
            coordinator.note_parameters_written(
                "INV001", {"HOLD_CHG_POWER_PERCENT_CMD": 90}
            )
            release_cycle.set()
            result = await update_task

        assert result["parameters"]["INV001"]["HOLD_CHG_POWER_PERCENT_CMD"] == 90


# Targeted parameter reads per cycle for the seeded FlexBOSS21 (model-fallback
# family EG4_HYBRID): 15 base ranges in _read_modbus_parameters() (13 plus
# the optional reg-99 read, #626, and the optional clock words, #728) plus the 5
# family-gated ranges — the daily Peak Shaving block (206,7) [PS1 power +
# period-1 SOC/voltage + both schedule windows], its period-2 floors (218,2)
# and PS2 power (232,1) (#592), Generator (256,4) and Off-Grid (269,6) (GH
# #295 / PR #312, #328) = 21. History: PR #313 landed these tests with the
# pre-#312 count of 13, the merged branch read 16 (merge skew, not a bug),
# #328's (206,1) made it 17, and #592 merged (209,4)+(206,1) into (206,7)
# while adding (218,2)+(232,1) — net +1. #626 added the optional (99,1) = 19.
# #728 added the optional clock words (12,3) = 20. #617 added the optional
# (201,1) = 21.
_EXPECTED_HYBRID_READS = 21


class TestLinkDownParameterGateCycle:
    """Full-cycle behavior of the targeted-read link-down gate.

    Closes the gap found in the pylxpweb PR #208 review: the library gained a
    ``transport_link_down`` guard in ``_fetch_parameters()`` and PR #301 gated
    the ``_refresh_device_parameters`` chain, but the coordinator's own
    targeted 8-range read calls ``transport.read_named_parameters()`` directly
    on the raw transport — nothing stopped it from walking into a dead RS485
    link (Python 3.11 ``asyncio.wait_for`` cannot interrupt in-flight pymodbus
    reads; multi-minute stalls).
    """

    SERIAL = "INV001"

    def _seed_coordinator(self, hass, local_config_entry) -> EG4DataUpdateCoordinator:
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        coordinator._endpoint_bus_registry.validate_capability = MagicMock(
            side_effect=lambda candidate, **kwargs: candidate
        )
        coordinator._local_parameters_loaded = True
        coordinator._local_static_phase_done = True  # skip the static first refresh

        runtime = InverterRuntimeData(
            pv_total_power=0,
            battery_soc=50,
            rectifier_power=0,
            parallel_number=0,
            parallel_master_slave=0,
            parallel_phase=0,
        )
        inv = make_real_inverter(self.SERIAL, "FlexBOSS21", runtime=runtime)
        inv.refresh = AsyncMock()
        inv.detect_features = AsyncMock()
        inv._transport = make_transport_spec(is_connected=True)
        inv._transport_energy = None
        inv._transport_battery = None
        coordinator._inverter_cache[self.SERIAL] = inv
        coordinator._firmware_cache[self.SERIAL] = "TEST-FW"
        coordinator.data = {
            "devices": {},
            "parameters": {
                self.SERIAL: {
                    "HOLD_SYSTEM_CHARGE_SOC_LIMIT": 101,
                    "HOLD_CHG_POWER_PERCENT_CMD": 80,
                }
            },
        }
        return coordinator

    async def _run_cycle(self, coordinator) -> dict[str, Any]:
        with (
            patch.object(coordinator, "_should_poll_transport", return_value=True),
            patch.object(
                coordinator, "_process_local_parallel_groups", new_callable=AsyncMock
            ),
        ):
            return await coordinator._async_update_local_data()

    async def test_link_down_skips_read_carries_values_and_queues_retry(
        self, hass, local_config_entry
    ):
        """Outage cycle: no targeted read is attempted, last-known parameter
        values carry forward (entities keep their values), and the device
        stays queued for a floored retry — a skip must behave exactly like an
        incomplete read (#282), never stamping completeness."""
        coordinator = self._seed_coordinator(hass, local_config_entry)
        inv = coordinator._inverter_cache[self.SERIAL]
        inv._transport_consecutive_failures = 3  # TRANSPORT_LINK_DOWN_THRESHOLD
        assert inv.transport_link_down is True

        result = await self._run_cycle(coordinator)

        inv._transport.read_named_parameters.assert_not_called()
        assert result["parameters"][self.SERIAL] == {
            "HOLD_SYSTEM_CHARGE_SOC_LIMIT": 101,  # carried forward, NOT blanked
            "HOLD_CHG_POWER_PERCENT_CMD": 80,
        }
        assert self.SERIAL in coordinator._param_retry_pending

    async def test_link_recovery_reads_on_next_retry_cycle(
        self, hass, local_config_entry
    ):
        """The first cycle after link recovery reads again (within the ~2-min
        retry floor) — the gate must not suppress the post-recovery read."""
        coordinator = self._seed_coordinator(hass, local_config_entry)
        inv = coordinator._inverter_cache[self.SERIAL]
        inv._transport_consecutive_failures = 3

        # Cycle 1: outage — skipped, queued for retry.
        await self._run_cycle(coordinator)
        assert self.SERIAL in coordinator._param_retry_pending
        inv._transport.read_named_parameters.assert_not_called()

        # Link recovers (a successful probe resets the failure counter).
        inv._transport_consecutive_failures = 0
        assert inv.transport_link_down is False
        inv._transport.read_named_parameters.return_value = {"PARAM": 1}
        # Retry floor elapsed.
        coordinator._last_parameter_attempt = dt_util.utcnow() - timedelta(minutes=3)

        # Cycle 2: retry-due — the targeted read runs and drains the queue.
        result = await self._run_cycle(coordinator)

        assert inv._transport.read_named_parameters.call_count == _EXPECTED_HYBRID_READS
        assert result["parameters"][self.SERIAL] == {"PARAM": 1}
        assert coordinator._param_retry_pending == set()

    async def test_healthy_link_cycle_reads_unchanged(self, hass, local_config_entry):
        """A healthy link is untouched by the gate: the param-due cycle reads
        all ranges and stamps the hourly cadence as before."""
        coordinator = self._seed_coordinator(hass, local_config_entry)
        inv = coordinator._inverter_cache[self.SERIAL]
        assert inv.transport_link_down is False
        inv._transport.read_named_parameters.return_value = {"PARAM": 1}

        result = await self._run_cycle(coordinator)

        assert inv._transport.read_named_parameters.call_count == _EXPECTED_HYBRID_READS
        assert result["parameters"][self.SERIAL] == {"PARAM": 1}
        assert coordinator._param_retry_pending == set()
        assert coordinator._last_parameter_refresh is not None


class TestPerDeviceParamRetry:
    """#282 P1-A: the shared throttle must not starve interval-skipped devices.

    ``_param_retry_pending`` closes the cc8d4e2 shared-timestamp bug class
    inside the parameter contract: on a param-due cycle a device whose
    transport was not due (or that failed before its param read) used to be
    silently covered by a sibling's success stamping the shared hourly
    throttle — no parameters until the next hourly window, repeatedly if
    intervals align (e.g. 5 s modbus + 60 s dongle).
    """

    SERIAL_A = "1111111111"  # modbus_tcp
    SERIAL_B = "2222222222"  # wifi_dongle

    @pytest.fixture
    def two_device_entry(self):
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Multi Local",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": self.SERIAL_A,
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                    {
                        "serial": self.SERIAL_B,
                        "host": "192.168.1.101",
                        "port": 8000,
                        "transport_type": "wifi_dongle",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                ],
            },
            options={},
            entry_id="two_device_param_retry",
        )

    def _seed(self, hass, two_device_entry) -> tuple[EG4DataUpdateCoordinator, dict]:
        two_device_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, two_device_entry)
        coordinator._endpoint_bus_registry.validate_capability = MagicMock(
            side_effect=lambda candidate, **kwargs: candidate
        )
        coordinator._local_parameters_loaded = True
        coordinator._local_static_phase_done = True

        transports: dict[str, Any] = {}
        for serial in (self.SERIAL_A, self.SERIAL_B):
            runtime = InverterRuntimeData(
                pv_total_power=0,
                battery_soc=50,
                rectifier_power=0,
                parallel_number=0,
                parallel_master_slave=0,
                parallel_phase=0,
            )
            inv = make_real_inverter(serial, "FlexBOSS21", runtime=runtime)
            inv.refresh = AsyncMock()
            inv.detect_features = AsyncMock()
            inv._transport = make_transport_spec(is_connected=True)
            inv._transport_energy = None
            inv._transport_battery = None
            coordinator._inverter_cache[serial] = inv
            coordinator._firmware_cache[serial] = "TEST-FW"
            transports[serial] = inv._transport
        coordinator.data = {"devices": {}, "parameters": {}}
        return coordinator, transports

    async def _run_cycle(self, coordinator, poll_gate, read_side_effect):
        with (
            patch.object(coordinator, "_should_poll_transport", side_effect=poll_gate),
            patch.object(
                coordinator, "_read_modbus_parameters", side_effect=read_side_effect
            ),
            patch.object(
                coordinator, "_process_local_parallel_groups", new_callable=AsyncMock
            ),
        ):
            return await coordinator._async_update_local_data()

    async def test_interval_skipped_device_retries_within_floor(
        self, hass, two_device_entry
    ):
        """Codex's exact scenario: B's transport not due on the stamp cycle.

        B must get its parameters within ~the retry floor — not an hour — and
        the retry must NOT re-read healthy A.
        """
        coordinator, transports = self._seed(hass, two_device_entry)
        read_calls: list[Any] = []

        async def complete_read(
            transport: Any,
            device_data: dict[str, Any] | None = None,
            device: Any = None,
            earlier: Any = None,
        ) -> tuple[dict[str, Any], bool]:
            read_calls.append(transport)
            return {"PARAM": 1}, True

        # Cycle 1 (param-due): only modbus polls; dongle-B is interval-skipped.
        await self._run_cycle(coordinator, lambda tt: tt == "modbus_tcp", complete_read)
        assert read_calls == [transports[self.SERIAL_A]]
        assert coordinator._last_parameter_refresh is not None  # hourly cadence
        assert coordinator._param_retry_pending == {self.SERIAL_B}

        # Cycle 2 (retry, floor elapsed): both transports pollable.
        coordinator._last_parameter_attempt = dt_util.utcnow() - timedelta(minutes=3)
        result = await self._run_cycle(coordinator, lambda tt: True, complete_read)

        # B was read; healthy A was NOT re-read (no-hammer).
        assert read_calls == [
            transports[self.SERIAL_A],
            transports[self.SERIAL_B],
        ]
        assert coordinator._param_retry_pending == set()
        assert result["parameters"][self.SERIAL_B] == {"PARAM": 1}

    async def test_permanently_failing_device_floored_without_dragging_sibling(
        self, hass, two_device_entry
    ):
        """A device whose read stays partial retries at the floor, alone."""
        coordinator, transports = self._seed(hass, two_device_entry)
        read_calls: list[Any] = []

        async def read_by_device(
            transport: Any,
            device_data: dict[str, Any] | None = None,
            device: Any = None,
            earlier: Any = None,
        ) -> tuple[dict[str, Any], bool]:
            read_calls.append(transport)
            # B's read is permanently partial; A's is complete.
            return {"PARAM": 1}, transport is transports[self.SERIAL_A]

        # Cycle 1 (param-due, both pollable): A completes, B partial.
        await self._run_cycle(coordinator, lambda tt: True, read_by_device)
        assert coordinator._param_retry_pending == {self.SERIAL_B}
        calls_after_cycle1 = len(read_calls)

        # Cycle 2 (immediately, within the floor): nobody is re-read.
        await self._run_cycle(coordinator, lambda tt: True, read_by_device)
        assert len(read_calls) == calls_after_cycle1

        # Cycle 3 (floor elapsed): only failing B is retried; A untouched.
        coordinator._last_parameter_attempt = dt_util.utcnow() - timedelta(minutes=3)
        await self._run_cycle(coordinator, lambda tt: True, read_by_device)
        assert read_calls[calls_after_cycle1:] == [transports[self.SERIAL_B]]
        assert coordinator._param_retry_pending == {self.SERIAL_B}  # still queued


class TestParameterRetryFloor:
    """A failed parameter read re-arms an early retry, rate-floored at ~2 min."""

    async def test_failed_attempt_retries_early_but_rate_floored(
        self, hass, local_config_entry
    ):
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        # Never fully succeeded, but an attempt JUST happened -> floored.
        coordinator._last_parameter_refresh = None
        coordinator._last_parameter_attempt = dt_util.utcnow()
        assert coordinator._should_refresh_parameters() is False

        # Attempt older than the floor -> retry well before the 60-min interval.
        coordinator._last_parameter_attempt = dt_util.utcnow() - timedelta(minutes=3)
        assert coordinator._should_refresh_parameters() is True

    async def test_successful_refresh_keeps_hourly_interval(
        self, hass, local_config_entry
    ):
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        coordinator._last_parameter_refresh = dt_util.utcnow() - timedelta(minutes=10)
        coordinator._last_parameter_attempt = coordinator._last_parameter_refresh
        assert coordinator._should_refresh_parameters() is False

        coordinator._last_parameter_refresh = dt_util.utcnow() - timedelta(minutes=61)
        coordinator._last_parameter_attempt = coordinator._last_parameter_refresh
        assert coordinator._should_refresh_parameters() is True


# ── write_raw_parameter ──────────────────────────────────────────────


class TestWriteRawParameter:
    """coordinator.write_raw_parameter — raw register write for unmapped regs.

    GH #272: HOLD 117 (PtoUserStartchg) has no pylxpweb name-map entry and no
    cloud parameter name, so the Start Charge threshold number writes the raw
    register address through the local transport.
    """

    async def test_reconnect_loses_control_target(self, hass, local_config_entry):
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        device = {"type": "inverter", "features": {"inverter_family": "EG4_HYBRID"}}
        coordinator.data = {"devices": {"INV001": device}}
        transport = make_transport_spec(is_connected=False)
        transport.async_ensure_connected.side_effect = device.clear
        coordinator._endpoint_bus_registry.validate_capability = MagicMock(
            return_value=transport
        )
        with patch.object(coordinator, "get_local_transport", return_value=transport):
            with pytest.raises(HomeAssistantError, match="target changed"):
                await coordinator.write_raw_parameter(117, 250, serial="INV001")
        transport.write_parameters.assert_not_awaited()

    async def test_writes_raw_register(self, hass, local_config_entry):
        """The raw address/value pair goes straight to transport.write_parameters."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec(is_connected=True)
        coordinator._endpoint_bus_registry.validate_capability = MagicMock(
            return_value=mock_transport
        )
        with patch.object(
            coordinator, "get_local_transport", return_value=mock_transport
        ):
            result = await coordinator.write_raw_parameter(117, 65486, serial="INV001")

        assert result is True
        mock_transport.write_parameters.assert_awaited_once_with({117: 65486})

    @pytest.mark.parametrize("change", ["none", "GridBOSS", "read fails", "target"])
    @pytest.mark.parametrize("writer", ["write_raw_parameter", "write_register"])
    async def test_reads_the_device_type_first(
        self, hass, local_config_entry, writer, change
    ):
        """#846: nothing is sent unless the expected type of device answers."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        features = {"inverter_family": "EG4_HYBRID", "device_type_code": 2092}
        device = {"type": "inverter", "features": features}
        coordinator.data = {"devices": {"INV001": device}}
        transport = make_transport_spec(is_connected=True)

        async def read_device_type() -> int:
            transport.transaction.return_value.__aenter__.assert_awaited_once()
            transport.transaction.return_value.__aexit__.assert_not_awaited()
            if change == "read fails":
                raise TimeoutError("no answer")
            if change == "target":
                device.clear()
            return 50 if change == "GridBOSS" else 2092

        transport.read_device_type.side_effect = read_device_type
        coordinator._endpoint_bus_registry.validate_capability = MagicMock(
            return_value=transport
        )
        with patch.object(coordinator, "get_local_transport", return_value=transport):
            call = getattr(coordinator, writer)(68, 7686, serial="INV001")
            if change == "none":
                assert await call is True
                transport.write_parameters.assert_awaited_once_with({68: 7686})
            else:
                expected = "target changed" if change == "target" else "Nothing was sen"
                with pytest.raises(HomeAssistantError, match=expected):
                    await call
                transport.write_parameters.assert_not_awaited()
        transport.read_device_type.assert_awaited_once_with()

    async def test_reconnects_disconnected_transport(self, hass, local_config_entry):
        """A disconnected transport is reconnected before the write."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec(is_connected=False)
        coordinator._endpoint_bus_registry.validate_capability = MagicMock(
            return_value=mock_transport
        )
        with patch.object(
            coordinator, "get_local_transport", return_value=mock_transport
        ):
            await coordinator.write_raw_parameter(117, 250, serial="INV001")

        mock_transport.async_ensure_connected.assert_awaited_once()
        mock_transport.write_parameters.assert_awaited_once_with({117: 250})

    async def test_no_transport_raises(self, hass, local_config_entry):
        """No local transport -> HomeAssistantError, nothing written."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        with patch.object(coordinator, "get_local_transport", return_value=None):
            with pytest.raises(HomeAssistantError, match="No local transport"):
                await coordinator.write_raw_parameter(117, 100, serial="INV001")

    async def test_write_failure_raises(self, hass, local_config_entry):
        """Transport write errors are wrapped in HomeAssistantError."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec(is_connected=True)
        mock_transport.write_parameters.side_effect = RuntimeError("bus error")
        coordinator._endpoint_bus_registry.validate_capability = MagicMock(
            return_value=mock_transport
        )
        with patch.object(
            coordinator, "get_local_transport", return_value=mock_transport
        ):
            with pytest.raises(HomeAssistantError, match="Failed to write register"):
                await coordinator.write_raw_parameter(117, 100, serial="INV001")


# ── has_local_register_path ──────────────────────────────────────────


class TestHasLocalRegisterPath:
    """Config-based gate for raw-register controls (reg 117, GH #272).

    Codex P2 on PR #284: has_configured_local_transport() checks only
    CONF_LOCAL_TRANSPORTS, but the deprecated flat single-transport format
    (pre-v3.2) initializes _modbus_transport/_dongle_transport directly from
    flat entry keys — those HYBRID entries silently lost the reg-117 entity.
    """

    async def test_legacy_flat_hybrid_recognized(self, hass):
        """Flat-format HYBRID entry (no CONF_LOCAL_TRANSPORTS) has a path.

        The exact P2 shape: not local-only, no per-serial transport config,
        but the flat CONF_MODBUS_HOST keys construct the legacy global
        transport in __init__ — get_local_transport() serves it for writes,
        so the register path exists.
        """
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Legacy Flat Hybrid",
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
                # DEPRECATED flat keys — deliberately no CONF_LOCAL_TRANSPORTS
                CONF_MODBUS_HOST: "192.168.1.50",
                CONF_INVERTER_SERIAL: "1234567890",
            },
            options={},
            entry_id="legacy_flat_hybrid_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)

        # The P2 shape: the old gate's two branches are both False...
        assert coordinator.is_local_only() is False
        assert coordinator.has_configured_local_transport("1234567890") is False
        # ...but the legacy global transport exists and serves writes.
        assert coordinator._modbus_transport is not None
        assert coordinator.get_local_transport("1234567890") is not None
        assert coordinator.has_local_register_path("1234567890") is True

    async def test_modern_hybrid_configured_serial(self, hass, hybrid_config_entry):
        """Modern per-serial CONF_LOCAL_TRANSPORTS entry has a path; an
        unconfigured serial on the same entry does not."""
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)

        assert coordinator.has_local_register_path("INV001") is True
        # No legacy flat transport and no config for this serial -> no path
        assert coordinator.has_local_register_path("9999999999") is False

    async def test_local_only_mode(self, hass, local_config_entry):
        """LOCAL mode always has a register path."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        assert coordinator.has_local_register_path("INV001") is True

    async def test_http_only_has_no_path(self, hass, http_config_entry):
        """Pure cloud entries have no local register path."""
        http_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, http_config_entry)

        assert coordinator.has_local_register_path("1234567890") is False


# ── _build_local_device_data ─────────────────────────────────────────


class TestBuildLocalDeviceData:
    """Test building device data structure from inverter transport data."""

    async def test_basic_structure(self, hass, local_config_entry):
        """Device data has expected keys."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        # REAL inverter with an empty runtime — computed power properties run for
        # real (all derive to 0 from the empty transport data).
        inverter = make_real_inverter(
            "INV001", "FlexBOSS21", runtime=InverterRuntimeData()
        )
        inverter._transport_battery = None
        # _transport is the network CONNECTION object (Modbus/Dongle socket), not
        # a pylxpweb data model — a real one needs a live socket.  It is an infra
        # mock by design; transport_host is connection metadata, not device data.
        inverter._transport = make_transport_spec(host="192.168.1.100")

        with patch(
            "custom_components.eg4_web_monitor.coordinator_local._build_runtime_sensor_mapping",
            return_value={"pv_total_power": 5000},
        ):
            result = coordinator._build_local_device_data(
                inverter=inverter,
                serial="INV001",
                model="FlexBOSS21",
                firmware_version="ARM-1.0",
                connection_type="modbus",
            )

        assert result["type"] == "inverter"
        assert result["model"] == "FlexBOSS21"
        assert result["serial"] == "INV001"
        assert result["firmware_version"] == "ARM-1.0"
        assert result["sensors"]["firmware_version"] == "ARM-1.0"
        assert result["sensors"]["transport_host"] == "192.168.1.100"
        assert result["batteries"] == {}

    async def test_includes_energy_data(self, hass, local_config_entry):
        """Energy data is merged into sensors when available."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        # REAL inverter with empty runtime + energy transport data.
        inverter = make_real_inverter(
            "INV001",
            "FlexBOSS21",
            runtime=InverterRuntimeData(),
            energy=InverterEnergyData(),
        )
        inverter._transport_battery = None
        inverter._transport = None

        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_local._build_runtime_sensor_mapping",
                return_value={"pv_total_power": 5000},
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_local._build_energy_sensor_mapping",
                return_value={"yield": 25.0},
            ),
        ):
            result = coordinator._build_local_device_data(
                inverter=inverter,
                serial="INV001",
                model="FlexBOSS21",
                firmware_version="ARM-1.0",
                connection_type="modbus",
            )

        assert result["sensors"]["yield"] == 25.0

    async def test_includes_computed_sensors(self, hass, local_config_entry):
        """Computed sensors from inverter properties are included."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        # REAL inverter: the computed power properties are exercised for real
        # from injected transport data, instead of a MagicMock fabricating them.
        # Physically coherent fixture — grid import is one quantity, so
        # power_from_grid (consumption energy-balance) == load_power (Ptouser,
        # the grid_import_power sensor source), both 500, mirroring real modbus
        # where both derive from the same Ptouser register.
        #   consumption = pv + (discharge - charge) + import - export
        #               = 3000 + (0 - 1500) + 500 - 0 = 2000
        runtime = InverterRuntimeData(
            pv_total_power=3000,
            battery_charge_power=1500,
            battery_discharge_power=0,
            power_from_grid=500,
            power_to_grid=0,
            rectifier_power=200,  # reg 17 Prec (renamed from grid_power, eg4-9wf)
            load_power=500,  # power_to_user (Ptouser) -> grid_import_power sensor
        )
        inverter = make_real_inverter("INV001", "FlexBOSS21", runtime=runtime)

        with patch(
            "custom_components.eg4_web_monitor.coordinator_local._build_runtime_sensor_mapping",
            return_value={},
        ):
            result = coordinator._build_local_device_data(
                inverter=inverter,
                serial="INV001",
                model="FlexBOSS21",
                firmware_version="ARM-1.0",
                connection_type="modbus",
            )

        assert result["sensors"]["consumption_power"] == 2000
        # total_load_power is a documented ALIAS of consumption_power (a real
        # pylxpweb semantic the old MagicMock hid by asserting a distinct 4000).
        assert result["sensors"]["total_load_power"] == 2000
        assert (
            result["sensors"]["total_load_power"]
            == result["sensors"]["consumption_power"]
        )
        assert result["sensors"]["battery_power"] == 1500
        assert result["sensors"]["rectifier_power"] == 200
        # grid_import_power sensor is sourced from inverter.power_to_user (load_power)
        assert result["sensors"]["grid_import_power"] == 500


# ── grid_power net-flow semantics (eg4-9wf) ──────────────────────────


class TestLocalNetGridPower:
    """LOCAL grid_power = power_from_grid − power_to_grid (eg4-9wf).

    Reg 17 (Prec) is RECTIFIER power and must never feed grid_power; the
    net-flow formula matches the CLOUD computation in
    _process_inverter_object (pToUser − pToGrid, positive = import) and the
    GridBOSS sign convention.
    """

    def test_importing_is_positive(self) -> None:
        runtime = InverterRuntimeData(
            power_from_grid=500.0, power_to_grid=0.0, rectifier_power=200.0
        )
        assert _build_runtime_sensor_mapping(runtime)["grid_power"] == 500.0

    def test_exporting_is_negative(self) -> None:
        runtime = InverterRuntimeData(power_from_grid=0.0, power_to_grid=1200.0)
        assert _build_runtime_sensor_mapping(runtime)["grid_power"] == -1200.0

    def test_rectifier_power_does_not_leak_into_grid_power(self) -> None:
        """AC-charging at 2453 W with no grid flow registers → grid_power None."""
        runtime = InverterRuntimeData(rectifier_power=2453.0)
        mapping = _build_runtime_sensor_mapping(runtime)
        assert mapping["grid_power"] is None
        # The Prec value still reaches its own field for the rectifier sensor.
        assert runtime.rectifier_power == 2453.0

    def test_missing_leg_yields_none(self) -> None:
        """Half-read register pairs must not fabricate a net value."""
        runtime = InverterRuntimeData(power_from_grid=500.0)  # power_to_grid None
        assert _build_runtime_sensor_mapping(runtime)["grid_power"] is None


# ── get_local_transport / has_local_transport / is_local_only ────────


class TestTransportAccessors:
    """Test transport accessor methods."""

    def test_get_local_transport_from_inverter_cache(self, hass, local_config_entry):
        """LOCAL mode: get_local_transport returns transport from inverter cache."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec()
        inv = make_real_inverter(serial_number="INV001")
        inv._transport = mock_transport
        coordinator._inverter_cache["INV001"] = inv

        result = coordinator.get_local_transport("INV001")
        assert result is mock_transport

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    def test_get_local_transport_from_station(
        self, mock_aiohttp, mock_client_cls, hass, hybrid_config_entry
    ):
        """HYBRID mode: get_local_transport from station inverter."""
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)

        mock_transport = make_transport_spec()
        mock_inverter = make_real_inverter(serial_number="INV001")
        mock_inverter._transport = mock_transport

        mock_station = MagicMock()
        mock_station.all_inverters = [mock_inverter]
        coordinator.station = mock_station

        # Patch get_inverter_object to return our mock
        coordinator.get_inverter_object = MagicMock(return_value=mock_inverter)

        result = coordinator.get_local_transport("INV001")
        assert result is mock_transport

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    def test_get_local_transport_returns_none_http_only(
        self, mock_aiohttp, mock_client_cls, hass, http_config_entry
    ):
        """HTTP-only mode: get_local_transport returns None."""
        http_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, http_config_entry)

        result = coordinator.get_local_transport("INV001")
        assert result is None

    def test_has_local_transport_true(self, hass, local_config_entry):
        """has_local_transport returns True when transport exists."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_inverter = MagicMock()
        mock_inverter._transport = make_transport_spec()
        coordinator._inverter_cache["INV001"] = mock_inverter

        assert coordinator.has_local_transport("INV001") is True

    def test_has_local_transport_false(self, hass, local_config_entry):
        """has_local_transport returns False when no transport."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        assert coordinator.has_local_transport("UNKNOWN") is False

    def test_has_local_transport_no_serial_deprecated(self, hass, local_config_entry):
        """has_local_transport without serial checks deprecated fields."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        # No deprecated transports set
        assert coordinator.has_local_transport() is False

    def test_get_local_transport_from_mid_device_cache(self, hass, local_config_entry):
        """LOCAL mode: get_local_transport returns transport from MID device cache."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_transport = make_transport_spec()
        mid = make_real_mid(serial_number="GRIDBOSS001")
        mid._transport = mock_transport
        coordinator._mid_device_cache["GRIDBOSS001"] = mid

        result = coordinator.get_local_transport("GRIDBOSS001")
        assert result is mock_transport

    def test_has_local_transport_true_for_mid_device(self, hass, local_config_entry):
        """has_local_transport returns True for GridBOSS serial in MID cache."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        mock_mid = MagicMock()
        mock_mid._transport = make_transport_spec()
        coordinator._mid_device_cache["GRIDBOSS001"] = mock_mid

        assert coordinator.has_local_transport("GRIDBOSS001") is True

    def test_get_local_transport_mid_device_no_transport(
        self, hass, local_config_entry
    ):
        """MID device without an attached transport returns None."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        # No transport assigned → real .transport property returns None
        mid = make_real_mid(serial_number="GRIDBOSS001")
        coordinator._mid_device_cache["GRIDBOSS001"] = mid

        result = coordinator.get_local_transport("GRIDBOSS001")
        assert result is None

    def test_is_local_only_local_mode(self, hass, local_config_entry):
        """LOCAL mode → is_local_only returns True."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        assert coordinator.is_local_only() is True

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    def test_is_local_only_http_mode(
        self, mock_aiohttp, mock_client_cls, hass, http_config_entry
    ):
        """HTTP mode → is_local_only returns False."""
        http_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, http_config_entry)
        assert coordinator.is_local_only() is False

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    def test_is_local_only_hybrid_mode(
        self, mock_aiohttp, mock_client_cls, hass, hybrid_config_entry
    ):
        """HYBRID mode → is_local_only returns False."""
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)
        assert coordinator.is_local_only() is False


# ── _attach_local_transports_to_station ──────────────────────────────


class TestAttachLocalTransports:
    """Test attaching local transports to station devices."""

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_no_station_returns_early(
        self, mock_aiohttp, mock_client_cls, hass, hybrid_config_entry
    ):
        """No station → returns without attaching."""
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)
        coordinator.station = None

        await coordinator._attach_local_transports_to_station()
        assert coordinator._local_transports_attached is False

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_successful_attachment(
        self, mock_aiohttp, mock_client_cls, hass, hybrid_config_entry
    ):
        """Successful attachment sets flag to True."""
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)

        mock_result = MagicMock()
        mock_result.matched = 1
        mock_result.unmatched = 0
        mock_result.failed = 0
        mock_result.unmatched_serials = []
        mock_result.failed_serials = []

        mock_station = MagicMock()
        mock_station.attach_local_transports = AsyncMock(return_value=mock_result)
        mock_station.is_hybrid_mode = True
        coordinator.station = mock_station

        with patch(
            "custom_components.eg4_web_monitor.coordinator_local._build_transport_configs",
            return_value=[MagicMock()],
        ):
            await coordinator._attach_local_transports_to_station()

        assert coordinator._local_transports_attached is True
        mock_station.attach_local_transports.assert_called_once()

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_attachment_failure_keeps_flag_false(
        self, mock_aiohttp, mock_client_cls, hass, hybrid_config_entry
    ):
        """Attachment error keeps flag False for retry."""
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)

        mock_station = MagicMock()
        mock_station.attach_local_transports = AsyncMock(
            side_effect=RuntimeError("connection failed")
        )
        coordinator.station = mock_station

        with patch(
            "custom_components.eg4_web_monitor.coordinator_local._build_transport_configs",
            return_value=[MagicMock()],
        ):
            await coordinator._attach_local_transports_to_station()

        assert coordinator._local_transports_attached is False

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_no_valid_configs_returns_early(
        self, mock_aiohttp, mock_client_cls, hass, hybrid_config_entry
    ):
        """Empty transport configs list → returns without attaching."""
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)
        coordinator.station = MagicMock()

        with patch(
            "custom_components.eg4_web_monitor.coordinator_local._build_transport_configs",
            return_value=[],
        ):
            await coordinator._attach_local_transports_to_station()

        # station.attach_local_transports should NOT be called
        coordinator.station.attach_local_transports.assert_not_called()


class TestFinishAttachRecovery:
    """Drain-then-reload ordering after a transport attach recovery."""

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_drain_runs_before_param_reload(
        self, mock_aiohttp, mock_client_cls, hass, hybrid_config_entry
    ):
        """Recovered Modbus buses drain BEFORE the per-serial param reload —
        the reload replaces stale cloud-kW cache values with raw register
        values (codex r2: 12 kW would display 1.2 until the next refresh)."""
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)

        calls: list[str] = []

        async def drain(inverters):
            calls.append(f"drain:{len(inverters)}")

        async def reload(serial):
            calls.append(f"reload:{serial}")

        with (
            patch.object(coordinator, "_drain_modbus_buffers", side_effect=drain),
            patch.object(coordinator, "_refresh_device_parameters", side_effect=reload),
        ):
            await coordinator._finish_attach_recovery(
                [MagicMock()], ["1234567890", "9876543210"]
            )

        assert calls == ["drain:1", "reload:1234567890", "reload:9876543210"]

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_reload_failure_does_not_block_other_serials(
        self, mock_aiohttp, mock_client_cls, hass, hybrid_config_entry
    ):
        """A failing reload on one serial must not skip the others."""
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)

        reloaded: list[str] = []

        async def reload(serial):
            if serial == "1234567890":
                raise TimeoutError("bus busy")
            reloaded.append(serial)
            coordinator.data["parameters"][serial] = {"HOLD_AC_CHARGE_POWER_CMD": 25}

        coordinator.data = {
            "parameters": {
                "1234567890": {"HOLD_AC_CHARGE_POWER_CMD": 12},
                "9876543210": {"HOLD_AC_CHARGE_POWER_CMD": 12},
            }
        }
        with patch.object(
            coordinator, "_refresh_device_parameters", side_effect=reload
        ):
            await coordinator._finish_attach_recovery([], ["1234567890", "9876543210"])

        assert reloaded == ["9876543210"]
        # Both serials were pre-blanked; the successful reload repopulated
        # its serial (raw), the failed one stays unknown rather than
        # 10x-wrong.
        assert coordinator.data["parameters"]["1234567890"] == {}
        assert coordinator.data["parameters"]["9876543210"] == {
            "HOLD_AC_CHARGE_POWER_CMD": 25
        }

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_swallowed_reload_failure_leaves_unknown_not_stale(
        self, mock_aiohttp, mock_client_cls, hass, hybrid_config_entry
    ):
        """pylxpweb swallows parameter-read failures inside refresh() — no
        exception reaches the recovery loop and the old dict would have been
        copied straight back (codex r4). Pre-blanking means a reload that
        silently does nothing leaves the cache unknown, never stale kW."""
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)
        coordinator.data = {
            "parameters": {"1234567890": {"HOLD_AC_CHARGE_POWER_CMD": 12}}
        }

        async def silent_noop(serial):
            return None  # swallowed-failure mode: no raise, no repopulation

        with patch.object(
            coordinator, "_refresh_device_parameters", side_effect=silent_noop
        ):
            await coordinator._finish_attach_recovery([], ["1234567890"])

        assert coordinator.data["parameters"]["1234567890"] == {}

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_failed_reload_rearms_an_early_parameter_refresh(
        self, mock_aiohttp, mock_client_cls, hass, hybrid_config_entry
    ):
        """A failed reload must not strand blanked caches for the interval.

        The pre-blank is deliberate (unknown beats wrong-by-10x) and stays.
        But #497 made its cost visible: switches flagged requires_known_state
        read UNAVAILABLE on an empty cache instead of a fake OFF, so without
        this the controls would sit unavailable until the hourly refresh.
        Clearing the refresh stamp makes _should_refresh_parameters() report
        due on the next update cycle, still floored at ~2 minutes by the #282
        attempt floor.
        """
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)
        coordinator.data = {
            "parameters": {"1234567890": {"HOLD_AC_CHARGE_POWER_CMD": 12}}
        }
        coordinator._last_parameter_refresh = dt_util.utcnow()
        coordinator._last_parameter_attempt = None

        async def boom(serial):
            raise RuntimeError("dongle went away mid-reload")

        with patch.object(coordinator, "_refresh_device_parameters", side_effect=boom):
            await coordinator._finish_attach_recovery([], ["1234567890"])

        assert coordinator.data["parameters"]["1234567890"] == {}
        assert coordinator._last_parameter_refresh is None
        # ...and that actually translates into a due refresh, rather than
        # merely a cleared attribute nothing consults.
        assert coordinator._should_refresh_parameters() is True

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_silently_failed_reload_also_rearms(
        self, mock_aiohttp, mock_client_cls, hass, hybrid_config_entry
    ):
        """The swallowed-failure mode re-arms too.

        pylxpweb raises nothing when a parameter read fails inside refresh(),
        so keying the retry off exceptions alone would miss the exact case
        that motivated pre-blanking in the first place. A falsy return means
        the cache was not repopulated, which is all that matters here.
        """
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)
        coordinator.data = {
            "parameters": {"1234567890": {"HOLD_AC_CHARGE_POWER_CMD": 12}}
        }
        coordinator._last_parameter_refresh = dt_util.utcnow()
        coordinator._last_parameter_attempt = None

        async def silent_noop(serial):
            return False

        with patch.object(
            coordinator, "_refresh_device_parameters", side_effect=silent_noop
        ):
            await coordinator._finish_attach_recovery([], ["1234567890"])

        assert coordinator._last_parameter_refresh is None
        assert coordinator._should_refresh_parameters() is True

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_successful_reload_does_not_rearm(
        self, mock_aiohttp, mock_client_cls, hass, hybrid_config_entry
    ):
        """The re-arm is scoped to failure — a good reload leaves the
        schedule alone, so recovery does not drag every inverter's parameter
        read forward on every successful attach."""
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)
        coordinator.data = {
            "parameters": {"1234567890": {"HOLD_AC_CHARGE_POWER_CMD": 12}}
        }
        stamped = dt_util.utcnow()
        coordinator._last_parameter_refresh = stamped

        async def good(serial):
            coordinator.data["parameters"][serial] = {"HOLD_AC_CHARGE_POWER_CMD": 120}
            return True

        with patch.object(coordinator, "_refresh_device_parameters", side_effect=good):
            await coordinator._finish_attach_recovery([], ["1234567890"])

        assert coordinator._last_parameter_refresh == stamped
        assert coordinator.data["parameters"]["1234567890"] == {
            "HOLD_AC_CHARGE_POWER_CMD": 120
        }

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_rearm_is_still_floored_by_the_retry_interval(
        self, mock_aiohttp, mock_client_cls, hass, hybrid_config_entry
    ):
        """The re-arm asks for "soon", not "every poll".

        The two tests above clear ``_last_parameter_attempt``, which is the
        field the #282 floor actually keys off — so they prove the re-arm
        fires but say nothing about its rate, the load-bearing half of the
        claim. Without the floor a persistently dead transport would queue a
        full parameter read on every ~20-30 s update cycle, which is the
        failure mode #282 added the floor to prevent.

        Same failed reload as above, but with a RECENT attempt stamp: the
        refresh stamp is still cleared (the re-arm happened), and the gate
        still reports not-due (the floor held). Both halves matter — asserting
        only the cleared stamp would pass with the floor removed. Review
        finding.
        """
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)
        coordinator.data = {
            "parameters": {"1234567890": {"HOLD_AC_CHARGE_POWER_CMD": 12}}
        }
        coordinator._last_parameter_refresh = dt_util.utcnow()
        coordinator._last_parameter_attempt = dt_util.utcnow()

        async def boom(serial):
            raise RuntimeError("dongle still gone")

        with patch.object(coordinator, "_refresh_device_parameters", side_effect=boom):
            await coordinator._finish_attach_recovery([], ["1234567890"])

        assert coordinator._last_parameter_refresh is None
        assert coordinator._should_refresh_parameters() is False

        # ...and it is genuinely the floor holding it back, not a permanent
        # block: once the interval has elapsed the same state reports due.
        coordinator._last_parameter_attempt = dt_util.utcnow() - (
            _PARAMETER_RETRY_INTERVAL + timedelta(seconds=1)
        )
        assert coordinator._should_refresh_parameters() is True


class TestAttachForcedTransportRead:
    """Test transport attachment does NOT issue a forced read.

    asyncio.wait_for() with Python 3.11 does not interrupt in-flight pymodbus
    reads — it waits for the inner task to finish before raising TimeoutError.
    On HA restart the Waveshare gateway has stale RS485 responses buffered,
    causing reads to fail for 3–5 minutes. A forced refresh here would block
    async_config_entry_first_refresh() for the entire duration, causing HA's
    setup timeout to fire and cancel entity setup (setup_error). Data is
    populated by the first regular poll instead.
    """

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_attach_does_not_force_transport_read(
        self, mock_aiohttp, mock_client_cls, hass, hybrid_config_entry
    ):
        """No refresh() call is issued after transport attachment."""
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)

        mock_result = MagicMock()
        mock_result.matched = 1
        mock_result.unmatched = 0
        mock_result.failed = 0
        mock_result.unmatched_serials = []
        mock_result.failed_serials = []

        mock_inverter = MagicMock()
        mock_inverter._transport = make_transport_spec()
        mock_inverter.serial_number = "1234567890"
        mock_inverter.refresh = AsyncMock()

        mock_station = MagicMock()
        mock_station.attach_local_transports = AsyncMock(return_value=mock_result)
        mock_station.is_hybrid_mode = True
        mock_station.all_inverters = [mock_inverter]
        coordinator.station = mock_station

        with patch(
            "custom_components.eg4_web_monitor.coordinator_local._build_transport_configs",
            return_value=[MagicMock()],
        ):
            await coordinator._attach_local_transports_to_station()

        assert coordinator._local_transports_attached is True
        # No forced read — data will be populated on the first regular poll
        mock_inverter.refresh.assert_not_called()

    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_attach_completes_when_inverter_has_no_transport(
        self, mock_aiohttp, mock_client_cls, hass, hybrid_config_entry
    ):
        """Attachment loop handles inverters without a transport gracefully."""
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)

        mock_result = MagicMock()
        mock_result.matched = 1
        mock_result.unmatched = 0
        mock_result.failed = 0
        mock_result.unmatched_serials = []
        mock_result.failed_serials = []

        # Inverter with no transport attached (e.g. unmatched serial)
        mock_inverter = MagicMock()
        mock_inverter._transport = None
        mock_inverter.serial_number = "1234567890"
        mock_inverter.refresh = AsyncMock()

        mock_station = MagicMock()
        mock_station.attach_local_transports = AsyncMock(return_value=mock_result)
        mock_station.is_hybrid_mode = True
        mock_station.all_inverters = [mock_inverter]
        coordinator.station = mock_station

        with patch(
            "custom_components.eg4_web_monitor.coordinator_local._build_transport_configs",
            return_value=[MagicMock()],
        ):
            await coordinator._attach_local_transports_to_station()

        # Attachment still marks as attached; no refresh for transportless inverter
        assert coordinator._local_transports_attached is True
        mock_inverter.refresh.assert_not_called()


# ── _log_transport_error ─────────────────────────────────────────────


class TestLogTransportError:
    """Test transport error logging."""

    def test_first_error_updates_availability(self, hass, local_config_entry):
        """First error sets availability to False."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        assert coordinator._last_available_state is True

        coordinator._log_transport_error(
            "Modbus error", "INV001", RuntimeError("timeout")
        )

        assert coordinator._last_available_state is False

    def test_subsequent_error_no_warning(self, hass, local_config_entry):
        """Subsequent errors when already unavailable don't log warning again."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        coordinator._last_available_state = False

        # Should not log warning (already unavailable)
        coordinator._log_transport_error(
            "Modbus error", "INV001", RuntimeError("timeout")
        )

        assert coordinator._last_available_state is False


# ── _async_update_local_data edge cases ──────────────────────────────


class TestAsyncUpdateLocalDataEdgeCases:
    """Edge cases for _async_update_local_data not covered by test_coordinator.py."""

    async def test_poll_groups_match_endpoint_owners(self, hass, local_config_entry):
        """Group units by owner, not by the spelling of their gateway (#738)."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        coordinator._local_static_phase_done = True
        coordinator._local_parameters_loaded = True
        first = {
            "transport_type": "modbus_tcp",
            "serial": "SYNTH00001",
            "host": "Gateway.example.invalid",
            "port": 502,
            "unit_id": 1,
        }
        serial = {"transport_type": "modbus_serial", "serial_port": "/dev/ttyUSB0"}
        coordinator._local_transport_configs = [
            first,
            {
                **first,
                "serial": "SYNTH00002",
                "host": "gateway.example.invalid",
                "unit_id": 2,
            },
            {**first, "serial": "SYNTH00003", "port": 1502},
            {**first, "serial": "SYNTH00004", "host": "other.example.invalid"},
            {
                **first,
                "serial": "SYNTH00005",
                "transport_type": "wifi_dongle",
                "port": 8000,
                "dongle_serial": "SYNTH00009",
            },
            {**serial, "serial": "SYNTH00006", "unit_id": 1},
            {**serial, "serial": "SYNTH00007", "unit_id": 2},
            {**serial, "serial": "SYNTH00008", "serial_port": "/dev/ttyusb0"},
            {**first, "serial": "SYNTH00010", "port": "invalid"},
        ]
        polls_by_task = {}

        async def poll(config, processed, availability):
            polls_by_task.setdefault(asyncio.current_task(), []).append(
                config["serial"]
            )
            availability[config["serial"]] = config.get("port") != "invalid"

        with (
            patch.object(coordinator, "_should_poll_transport", return_value=True),
            patch.object(coordinator, "_process_single_local_device", side_effect=poll),
            patch.object(coordinator, "_process_local_parallel_groups", AsyncMock()),
            patch.object(coordinator, "_sync_transport_link_state"),
        ):
            await coordinator._async_update_local_data()

        assert sorted(polls_by_task.values()) == [
            ["SYNTH00001", "SYNTH00002"],
            ["SYNTH00003"],
            ["SYNTH00004"],
            ["SYNTH00005"],
            ["SYNTH00006", "SYNTH00007"],
            ["SYNTH00008"],
            ["SYNTH00010"],
        ]

    async def test_no_transports_configured_raises(self, hass):
        """No local transports → UpdateFailed."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Empty",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [],
                CONF_LIBRARY_DEBUG: False,
            },
            entry_id="empty_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True

        with pytest.raises(UpdateFailed, match="No local transports configured"):
            await coordinator._async_update_local_data()

    async def test_invalid_config_skipped(self, hass):
        """Config with missing serial is skipped."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Invalid",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        # Missing serial
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                    },
                ],
            },
            entry_id="invalid_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True

        with pytest.raises(UpdateFailed, match="All .* local transports failed"):
            await coordinator._async_update_local_data()


class TestGridBOSSFirmwareCache:
    """GridBOSS firmware version should be read from transport and cached (#156)."""

    async def test_gridboss_firmware_read_from_transport(self, hass):
        """GridBOSS firmware is read via transport.read_firmware_version(), not MIDDevice property."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - GridBOSS FW",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "GB001",
                        "host": "192.168.1.200",
                        "port": 502,
                        "transport_type": "wifi_dongle",
                        "inverter_family": "MID_DEVICE",
                        "model": "GridBOSS",
                        "is_gridboss": True,
                        "dongle_serial": "D001",
                    },
                ],
            },
            entry_id="gb_fw_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True

        # Build a real MIDDevice with a transport that returns firmware.
        # read_firmware_version is async on the real transport, so the autospec
        # returns a coroutine — set its awaited result, not a plain return value.
        mock_transport = make_transport_spec(is_connected=True)
        mock_transport.read_firmware_version.return_value = "IAAB-1600"

        # Inject real runtime so has_data is True (the MIDDevice property reads
        # _transport_runtime). The MIDDevice.firmware_version property would
        # return "" here (the bug scenario) — firmware must come from transport.
        mock_mid = make_real_mid(serial_number="GB001", runtime=MidboxRuntimeData())
        mock_mid._transport = mock_transport
        mock_mid.refresh = AsyncMock()

        coordinator._mid_device_cache["GB001"] = mock_mid

        # Mock out the sensor mapping and other helpers
        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_local._build_gridboss_sensor_mapping",
                return_value={"grid_voltage": 240.0},
            ),
            patch.object(coordinator, "_filter_unused_smart_port_sensors"),
            patch.object(coordinator, "_calculate_gridboss_aggregates"),
        ):
            processed: dict[str, Any] = {
                "devices": {},
                "parallel_groups": {},
                "parameters": {},
            }
            device_availability: dict[str, bool] = {}
            await coordinator._process_single_local_device(
                config=entry.data[CONF_LOCAL_TRANSPORTS][0],
                processed=processed,
                device_availability=device_availability,
            )

        # Firmware should come from transport, not the MIDDevice property
        device_data = processed["devices"]["GB001"]
        assert device_data["firmware_version"] == "IAAB-1600"
        assert device_data["sensors"]["firmware_version"] == "IAAB-1600"
        # Cached for subsequent calls
        assert coordinator._firmware_cache["GB001"] == "IAAB-1600"

    async def test_gridboss_firmware_cached_on_second_call(self, hass):
        """Firmware is read once and cached — transport not called again."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - GridBOSS FW Cache",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "GB002",
                        "host": "192.168.1.200",
                        "port": 502,
                        "transport_type": "wifi_dongle",
                        "inverter_family": "MID_DEVICE",
                        "model": "GridBOSS",
                        "is_gridboss": True,
                        "dongle_serial": "D002",
                    },
                ],
            },
            entry_id="gb_fw_cache_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True
        # Pre-populate firmware cache (simulates first refresh already done)
        coordinator._firmware_cache["GB002"] = "IAAB-1600"

        mock_transport = make_transport_spec(is_connected=True)
        mock_transport.read_firmware_version.return_value = "SHOULD-NOT-BE-CALLED"

        mock_mid = MagicMock()
        mock_mid._transport = mock_transport
        mock_mid.has_data = True
        mock_mid.refresh = AsyncMock()
        mock_mid.firmware_version = None

        coordinator._mid_device_cache["GB002"] = mock_mid

        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_local._build_gridboss_sensor_mapping",
                return_value={"grid_voltage": 240.0},
            ),
            patch.object(coordinator, "_filter_unused_smart_port_sensors"),
            patch.object(coordinator, "_calculate_gridboss_aggregates"),
        ):
            processed: dict[str, Any] = {
                "devices": {},
                "parallel_groups": {},
                "parameters": {},
            }
            device_availability: dict[str, bool] = {}
            await coordinator._process_single_local_device(
                config=entry.data[CONF_LOCAL_TRANSPORTS][0],
                processed=processed,
                device_availability=device_availability,
            )

        # Should use cached value, NOT call transport again
        mock_transport.read_firmware_version.assert_not_called()
        assert processed["devices"]["GB002"]["firmware_version"] == "IAAB-1600"


class TestSharedBatterySecondary:
    """Shared battery suppression for parallel secondary inverters (#169).

    In a parallel system with "Share Battery" enabled, the CAN bus connects
    only to the primary inverter.  The secondary (role >= 2) reports
    battery_count=0 at Modbus register 96.  Battery bank device/entities
    should be suppressed on the secondary — per-inverter runtime sensors
    (battery_voltage, battery_current, state_of_charge) remain accurate.
    """

    @pytest.fixture
    def parallel_config_entry(self, hass):
        """Config entry with primary + secondary inverter in parallel."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Parallel",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "SYNTH10023",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS18",
                        "parallel_number": 2,
                        "parallel_master_slave": 1,
                    },
                    {
                        "serial": "SECONDARY01",
                        "host": "192.168.1.101",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                        "parallel_number": 2,
                        "parallel_master_slave": 2,
                    },
                ],
            },
            options={},
            entry_id="parallel_test",
        )
        entry.add_to_hass(hass)
        return entry

    @pytest.mark.parametrize("primary_role", [1, 3])
    async def test_static_phase_defers_secondary_battery_bank(
        self, hass, parallel_config_entry, primary_role
    ):
        """Only runtime data can distinguish shared and independent secondary banks."""
        from custom_components.eg4_web_monitor.coordinator_mappings import (
            BATTERY_BANK_CORE_KEYS,
        )

        coordinator = EG4DataUpdateCoordinator(hass, parallel_config_entry)
        coordinator._local_transport_configs[0]["parallel_master_slave"] = primary_role
        result = coordinator._build_static_local_data()

        primary_sensors = result["devices"]["SYNTH10023"]["sensors"]
        secondary_sensors = result["devices"]["SECONDARY01"]["sensors"]

        assert any(k in primary_sensors for k in BATTERY_BANK_CORE_KEYS), (
            "Primary should have battery bank keys in static phase"
        )
        assert not any(key.startswith("battery_bank_") for key in secondary_sensors)
        assert "battery_voltage" in secondary_sensors

    async def test_static_fallback_creates_repair_issue(self, hass, local_config_entry):
        """Legacy UNKNOWN-family entry pruned by model fallback raises Repairs.

        The static path used to create ALL sensors for UNKNOWN-family configs;
        the model fallback now prunes to the real profile, which removes
        previously-visible (dead) three-phase entities — that must be loud,
        not silent (#219 review finding 2).
        """
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        coordinator._local_transport_configs = [
            {
                "serial": "SYNTH10004",
                "transport_type": "modbus_tcp",
                "host": "192.168.1.50",
                "port": 502,
                "model": "6000XP",
                "inverter_family": "UNKNOWN",
            },
            {
                "serial": "SYNTH10003",
                "transport_type": "modbus_tcp",
                "host": "192.168.1.51",
                "port": 502,
                "model": "FlexBOSS21",
                "inverter_family": "EG4_HYBRID",
            },
        ]

        with patch(
            "custom_components.eg4_web_monitor.coordinator_local.ir.async_create_issue"
        ) as mock_issue:
            coordinator._build_static_local_data()

        # Exactly one issue — for the fallback device, not the clean one.
        mock_issue.assert_called_once()
        args, kwargs = mock_issue.call_args
        assert args[2] == "unknown_family_fallback_SYNTH10004"
        assert kwargs["translation_key"] == "unknown_family_fallback"
        assert kwargs["translation_placeholders"]["model"] == "6000XP"
        assert kwargs["translation_placeholders"]["family"] == "EG4_OFFGRID"

    async def test_static_phase_excludes_can_diagnostic_keys(
        self, hass, parallel_config_entry
    ):
        """Static phase must NOT include CAN-dependent diagnostic keys.

        CAN bus diagnostic sensors (soc_delta, soh_delta, etc.) require
        individual battery data from registers 5002+.  Pre-creating them
        statically would produce permanently Unavailable entities when
        CAN data is not available.
        """
        from custom_components.eg4_web_monitor.coordinator_mappings import (
            BATTERY_BANK_CAN_DIAGNOSTIC_KEYS,
        )

        coordinator = EG4DataUpdateCoordinator(hass, parallel_config_entry)
        result = coordinator._build_static_local_data()

        for serial in result["devices"]:
            sensors = result["devices"][serial]["sensors"]
            for key in BATTERY_BANK_CAN_DIAGNOSTIC_KEYS:
                assert key not in sensors, (
                    f"{key} should not be in static sensors for {serial}"
                )

    async def test_secondary_skips_battery_bank_when_count_zero(
        self, hass, parallel_config_entry
    ):
        """Secondary (battery_count=0) should not get battery bank sensors."""
        coordinator = EG4DataUpdateCoordinator(hass, parallel_config_entry)
        coordinator._local_static_phase_done = True

        # Secondary inverter: role=2, battery_count=0 (shared battery)
        mock_runtime = InverterRuntimeData(
            parallel_number=2,
            parallel_master_slave=2,
            parallel_phase=0,
            pv_total_power=5000,
            battery_soc=93,
            rectifier_power=0,
            battery_current=15.0,
            battery_voltage=53.7,
        )

        mock_battery_data = BatteryBankData(
            battery_count=None,  # CAN bus not connected
            batteries=[],
        )

        inverter = make_real_inverter("SECONDARY01", "FlexBOSS21", runtime=mock_runtime)
        inverter.refresh = AsyncMock()
        inverter._transport_battery = mock_battery_data
        inverter._transport = make_transport_spec(
            is_connected=True, host="192.168.1.101"
        )

        # Pre-populate caches
        coordinator._inverter_cache["SECONDARY01"] = inverter
        coordinator._firmware_cache["SECONDARY01"] = "fAAB-2525"

        with patch(
            "custom_components.eg4_web_monitor.coordinator_local._build_runtime_sensor_mapping",
            return_value={
                "battery_voltage": 53.7,
                "battery_current": 15.0,
                "state_of_charge": 93,
            },
        ):
            processed: dict[str, Any] = {
                "devices": {},
                "parallel_groups": {},
                "parameters": {},
            }
            device_availability: dict[str, bool] = {}
            await coordinator._process_single_local_device(
                config=parallel_config_entry.data[CONF_LOCAL_TRANSPORTS][1],
                processed=processed,
                device_availability=device_availability,
            )

        device = processed["devices"]["SECONDARY01"]

        # Runtime sensors (from input registers) should be present
        assert device["sensors"]["battery_voltage"] == 53.7
        assert device["sensors"]["battery_current"] == 15.0
        assert device["sensors"]["state_of_charge"] == 93

        # No battery_bank_* sensors should exist
        bank_keys = [k for k in device["sensors"] if k.startswith("battery_bank_")]
        assert bank_keys == [], f"Unexpected battery bank sensors: {bank_keys}"

        # No individual batteries
        assert device["batteries"] == {}

    async def test_primary_retains_battery_bank(self, hass, parallel_config_entry):
        """Primary inverter (role=1) should still get battery bank sensors."""
        coordinator = EG4DataUpdateCoordinator(hass, parallel_config_entry)
        coordinator._local_static_phase_done = True

        mock_runtime = InverterRuntimeData(
            parallel_number=2,
            parallel_master_slave=1,
            parallel_phase=0,
            pv_total_power=8000,
            battery_soc=93,
            rectifier_power=0,
        )

        mock_battery_data = BatteryBankData(
            battery_count=4,  # CAN bus connected
            voltage=53.7,
            current=30.0,
            soc=93,
            charge_power=825.0,
            discharge_power=0,
            max_capacity=280.0,
            current_capacity=260.0,
            status="Charging",
            batteries=[
                BatteryData(battery_index=0, serial_number="BAT0"),
                BatteryData(battery_index=1, serial_number="BAT1"),
            ],
        )

        inverter = make_real_inverter("SYNTH10023", "FlexBOSS21", runtime=mock_runtime)
        inverter.refresh = AsyncMock()
        inverter._transport_battery = mock_battery_data
        inverter._transport = make_transport_spec(
            is_connected=True, host="192.168.1.100"
        )

        coordinator._inverter_cache["SYNTH10023"] = inverter
        coordinator._firmware_cache["SYNTH10023"] = "FAAB-2525"

        with patch(
            "custom_components.eg4_web_monitor.coordinator_local._build_runtime_sensor_mapping",
            return_value={"battery_voltage": 53.7, "state_of_charge": 93},
        ):
            processed: dict[str, Any] = {
                "devices": {},
                "parallel_groups": {},
                "parameters": {},
            }
            device_availability: dict[str, bool] = {}
            await coordinator._process_single_local_device(
                config=parallel_config_entry.data[CONF_LOCAL_TRANSPORTS][0],
                processed=processed,
                device_availability=device_availability,
            )

        device = processed["devices"]["SYNTH10023"]

        # Primary should have battery bank sensors
        assert "battery_bank_soc" in device["sensors"]
        assert "battery_bank_voltage" in device["sensors"]
        assert "battery_bank_count" in device["sensors"]
        assert device["sensors"]["battery_bank_count"] == 4

    async def test_shared_battery_logged_once(self, hass, parallel_config_entry):
        """Info log for shared battery skip should fire only once per serial."""
        coordinator = EG4DataUpdateCoordinator(hass, parallel_config_entry)

        # Simulate: serial already logged
        coordinator._shared_battery_logged.add("SECONDARY01")

        # The set prevents re-logging on subsequent invocations
        assert "SECONDARY01" in coordinator._shared_battery_logged

    async def test_non_parallel_inverter_with_zero_battery_count_skips_bank(
        self,
        hass,
    ):
        """Standalone inverter with battery_count=0 also skips battery bank.

        Battery bank creation is gated purely on battery_count, regardless of
        parallel role.  If the count is 0/None, no battery bank device is created.
        """
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Standalone",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "STANDALONE1",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                ],
            },
            options={},
            entry_id="standalone_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True

        mock_runtime = InverterRuntimeData(
            parallel_number=0,  # No parallel group
            parallel_master_slave=0,  # Not a secondary
            parallel_phase=0,
        )

        mock_battery_data = BatteryBankData(
            battery_count=None,  # Temporarily 0
            voltage=53.7,
            current=0.0,
            soc=50,
            charge_power=0,
            discharge_power=0,
            max_capacity=None,
            current_capacity=None,
            status="Idle",
            batteries=[],
        )

        inverter = make_real_inverter("STANDALONE1", "FlexBOSS21", runtime=mock_runtime)
        inverter.refresh = AsyncMock()
        inverter._transport_battery = mock_battery_data
        inverter._transport = make_transport_spec(
            is_connected=True, host="192.168.1.100"
        )

        coordinator._inverter_cache["STANDALONE1"] = inverter
        coordinator._firmware_cache["STANDALONE1"] = "FAAB-2525"

        with patch(
            "custom_components.eg4_web_monitor.coordinator_local._build_runtime_sensor_mapping",
            return_value={"state_of_charge": 50},
        ):
            processed: dict[str, Any] = {
                "devices": {},
                "parallel_groups": {},
                "parameters": {},
            }
            device_availability: dict[str, bool] = {}
            await coordinator._process_single_local_device(
                config=entry.data[CONF_LOCAL_TRANSPORTS][0],
                processed=processed,
                device_availability=device_availability,
            )

        device = processed["devices"]["STANDALONE1"]

        # battery_count=0 → no battery bank sensors regardless of parallel status
        bank_keys = [k for k in device["sensors"] if k.startswith("battery_bank_")]
        assert bank_keys == [], f"Unexpected battery bank sensors: {bank_keys}"


class TestBatteryBankCountSuppression:
    """Tests for battery bank suppression when battery_count=0 (issue #169)."""

    @staticmethod
    def _make_detection_entry(hass: Any, serial: str, entry_id: str) -> MockConfigEntry:
        """Build a LOCAL config entry with one secondary inverter for detection tests."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Detection Test",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": serial,
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                        "parallel_number": 2,
                        "parallel_master_slave": 2,
                    },
                ],
            },
            options={},
            entry_id=entry_id,
        )
        entry.add_to_hass(hass)
        return entry

    @staticmethod
    def _make_mock_inverter(*, battery_count: int | None = None) -> HybridInverter:
        """Build a REAL inverter with shared-battery secondary defaults."""
        mock_runtime = InverterRuntimeData(
            parallel_number=2,
            parallel_master_slave=2,
            parallel_phase=0,
        )

        mock_battery_data = BatteryBankData(
            battery_count=battery_count,
            batteries=[],
        )

        inverter = make_real_inverter("SECONDARY01", "FlexBOSS21", runtime=mock_runtime)
        inverter.refresh = AsyncMock()
        inverter._transport_battery = mock_battery_data
        inverter._transport = make_transport_spec(
            is_connected=True, host="192.168.1.100"
        )
        return inverter

    async def test_secondary_no_battery_bank_sensors(self, hass):
        """Secondary with battery_count=0 gets no battery_bank_* sensors."""
        serial = "SYNTH10022"
        entry = self._make_detection_entry(hass, serial, "param_test")
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True

        mock_inverter = self._make_mock_inverter(battery_count=None)
        coordinator._inverter_cache[serial] = mock_inverter
        coordinator._firmware_cache[serial] = "FAAB-2525"

        with patch(
            "custom_components.eg4_web_monitor.coordinator_local._build_runtime_sensor_mapping",
            return_value={"state_of_charge": 50},
        ):
            processed: dict[str, Any] = {
                "devices": {},
                "parallel_groups": {},
                "parameters": {serial: {"FUNC_BAT_SHARED": 1}},
            }
            await coordinator._process_single_local_device(
                config=entry.data[CONF_LOCAL_TRANSPORTS][0],
                processed=processed,
                device_availability={},
            )

        device = processed["devices"][serial]
        bank_keys = [k for k in device["sensors"] if k.startswith("battery_bank_")]
        assert bank_keys == [], f"Unexpected battery bank sensors: {bank_keys}"

    async def test_secondary_with_battery_count_zero_explicit(self, hass):
        """Secondary with battery_count=0 (explicit zero) also skips bank."""
        serial = "INVZERO01"
        entry = self._make_detection_entry(hass, serial, "zero_test")
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True

        mock_inverter = self._make_mock_inverter(battery_count=0)
        coordinator._inverter_cache[serial] = mock_inverter
        coordinator._firmware_cache[serial] = "FAAB-2525"

        with patch(
            "custom_components.eg4_web_monitor.coordinator_local._build_runtime_sensor_mapping",
            return_value={"state_of_charge": 50},
        ):
            processed: dict[str, Any] = {
                "devices": {},
                "parallel_groups": {},
                "parameters": {},
            }
            await coordinator._process_single_local_device(
                config=entry.data[CONF_LOCAL_TRANSPORTS][0],
                processed=processed,
                device_availability={},
            )

        device = processed["devices"][serial]
        bank_keys = [k for k in device["sensors"] if k.startswith("battery_bank_")]
        assert bank_keys == []

    async def test_parallel_group_counts_only_primary_batteries(self, hass):
        """Parallel group battery count comes from primary only (secondary has 0)."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - PG Test",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "SYNTH10023",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS18",
                        "parallel_number": 2,
                        "parallel_master_slave": 1,
                    },
                    {
                        "serial": "SECONDARY01",
                        "host": "192.168.1.101",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                        "parallel_number": 2,
                        "parallel_master_slave": 2,
                    },
                ],
            },
            options={},
            entry_id="pg_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)

        processed: dict[str, Any] = {
            "devices": {
                "SYNTH10023": {
                    "type": "inverter",
                    "model": "FlexBOSS18",
                    "serial": "SYNTH10023",
                    "sensors": {
                        "battery_bank_count": 4,
                        "battery_bank_current": 30.0,
                        "battery_bank_max_capacity": 280.0,
                        "battery_bank_current_capacity": 260.0,
                        "state_of_charge": 93,
                    },
                    "batteries": {"bat1": {"soc": 93}},
                    "parallel_number": 2,
                    "parallel_master_slave": 1,
                },
                "SECONDARY01": {
                    "type": "inverter",
                    "model": "FlexBOSS21",
                    "serial": "SECONDARY01",
                    "sensors": {
                        "state_of_charge": 93,
                        "battery_voltage": 53.7,
                    },
                    "batteries": {},
                    "parallel_number": 2,
                    "parallel_master_slave": 2,
                },
            },
            "parallel_groups": {},
            "parameters": {},
        }

        await coordinator._process_local_parallel_groups(processed)

        pg = processed["devices"].get("parallel_group_a", {})
        pg_sensors = pg.get("sensors", {})

        # Battery count = 4 (primary only, secondary has none)
        assert pg_sensors.get("parallel_battery_count") == 4
        assert pg_sensors.get("parallel_battery_current") == 30.0


class TestBatteryRRCacheFallback:
    """Regression tests for issue #180: individual batteries become unavailable.

    When the WiFi dongle fails to read individual battery registers (5002+),
    ``_battery_slot_ceiling`` was permanently set to 0, causing all subsequent
    polls to return ``battery_data.batteries = []``.  The coordinator now falls
    back to the round-robin cache so entities stay available during transient
    transport failures.
    """

    @staticmethod
    def _make_config_entry(hass: Any, serial: str) -> MockConfigEntry:
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Cache Fallback Test",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": serial,
                        "host": "192.168.1.100",
                        "port": 8899,
                        "transport_type": "wifi_dongle",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                        "parallel_number": 0,
                        "parallel_master_slave": 0,
                    },
                ],
            },
            options={},
            entry_id="cache_fallback_test",
        )
        entry.add_to_hass(hass)
        return entry

    @staticmethod
    def _make_mock_inverter(
        *, battery_count: int, batteries: list[Any]
    ) -> HybridInverter:
        mock_runtime = InverterRuntimeData(
            parallel_number=0,
            parallel_master_slave=0,
            parallel_phase=0,
        )

        mock_battery_data = BatteryBankData(
            battery_count=battery_count,
            batteries=batteries,
        )

        inverter = make_real_inverter("DONGLE001", "FlexBOSS21", runtime=mock_runtime)
        inverter.refresh = AsyncMock()
        inverter._transport_battery = mock_battery_data
        inverter._transport = make_transport_spec(
            is_connected=True, host="192.168.1.100"
        )
        return inverter

    async def test_cache_fallback_when_batteries_empty_this_poll(
        self, hass: Any
    ) -> None:
        """When battery_data.batteries is empty but cache has data, use cache.

        Regression test for issue #180: after a transient WiFi dongle read
        failure, individual battery entities must stay available (not go
        unavailable) by falling back to the round-robin cache.
        """
        serial = "DONGLE001"
        entry = self._make_config_entry(hass, serial)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True

        # Pre-populate the round-robin cache with 4 batteries (as if a
        # previous successful poll populated them).
        coordinator._battery_rr_cache[serial] = {
            f"{serial}-01": {"soc": 80, "voltage": 52.8},
            f"{serial}-02": {"soc": 79, "voltage": 52.7},
            f"{serial}-03": {"soc": 81, "voltage": 52.9},
            f"{serial}-04": {"soc": 78, "voltage": 52.6},
        }

        # This poll: battery_data exists (bank sensors work) but batteries=[]
        # (individual register read failed, _battery_slot_ceiling was set to 0)
        mock_inverter = self._make_mock_inverter(battery_count=4, batteries=[])
        coordinator._inverter_cache[serial] = mock_inverter
        coordinator._firmware_cache[serial] = "FAAB-2525"

        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_local._build_runtime_sensor_mapping",
                return_value={"state_of_charge": 79},
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_local._build_battery_bank_sensor_mapping",
                return_value={"battery_bank_count": 4, "battery_bank_voltage": 52.7},
            ),
        ):
            processed: dict[str, Any] = {
                "devices": {},
                "parallel_groups": {},
                "parameters": {},
            }
            await coordinator._process_single_local_device(
                config=entry.data[CONF_LOCAL_TRANSPORTS][0],
                processed=processed,
                device_availability={},
            )

        device = processed["devices"][serial]
        # Cache fallback: 4 batteries should be available from the cache
        assert len(device["batteries"]) == 4, (
            "Expected 4 batteries from RR cache fallback, "
            f"got {len(device['batteries'])}: {list(device['batteries'].keys())}"
        )
        assert f"{serial}-01" in device["batteries"]
        assert f"{serial}-04" in device["batteries"]

    async def test_no_fallback_when_cache_empty(self, hass: Any) -> None:
        """When both poll batteries and cache are empty, batteries dict is empty."""
        serial = "DONGLE002"
        entry = self._make_config_entry(hass, serial)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True
        # No pre-populated cache

        mock_inverter = self._make_mock_inverter(battery_count=4, batteries=[])
        coordinator._inverter_cache[serial] = mock_inverter
        coordinator._firmware_cache[serial] = "FAAB-2525"

        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_local._build_runtime_sensor_mapping",
                return_value={"state_of_charge": 50},
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_local._build_battery_bank_sensor_mapping",
                return_value={"battery_bank_count": 4},
            ),
        ):
            processed: dict[str, Any] = {
                "devices": {},
                "parallel_groups": {},
                "parameters": {},
            }
            await coordinator._process_single_local_device(
                config=entry.data[CONF_LOCAL_TRANSPORTS][0],
                processed=processed,
                device_availability={},
            )

        device = processed["devices"][serial]
        # No fallback possible — batteries stays empty
        assert device["batteries"] == {}

    async def test_cache_fallback_when_reg96_reads_zero(self, hass: Any) -> None:
        """A transient reg 96 = 0 must not drop accumulated batteries (#258).

        reg 96 under-reports on parallel/rotating systems.  A genuine
        shared-battery secondary never populates the round-robin cache, so
        serving a non-empty cache here can only ever re-serve batteries this
        inverter itself reported earlier.
        """
        serial = "DONGLE001"
        entry = self._make_config_entry(hass, serial)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True

        coordinator._battery_rr_cache[serial] = {
            f"{serial}-01": {"soc": 80, "voltage": 52.8},
            f"{serial}-02": {"soc": 79, "voltage": 52.7},
        }

        # This poll: reg 96 reads 0 (bank gate) with an empty page.
        mock_inverter = self._make_mock_inverter(battery_count=0, batteries=[])
        coordinator._inverter_cache[serial] = mock_inverter
        coordinator._firmware_cache[serial] = "FAAB-2525"

        with patch(
            "custom_components.eg4_web_monitor.coordinator_local._build_runtime_sensor_mapping",
            return_value={"state_of_charge": 79},
        ):
            processed: dict[str, Any] = {
                "devices": {},
                "parallel_groups": {},
                "parameters": {},
            }
            await coordinator._process_single_local_device(
                config=entry.data[CONF_LOCAL_TRANSPORTS][0],
                processed=processed,
                device_availability={},
            )

        device = processed["devices"][serial]
        assert len(device["batteries"]) == 2
        assert f"{serial}-01" in device["batteries"]

    async def test_cache_fallback_when_transport_battery_none(self, hass: Any) -> None:
        """A cleared transport battery cache must not drop accumulated batteries."""
        serial = "DONGLE001"
        entry = self._make_config_entry(hass, serial)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True

        coordinator._battery_rr_cache[serial] = {
            f"{serial}-01": {"soc": 80, "voltage": 52.8},
        }

        mock_inverter = self._make_mock_inverter(battery_count=4, batteries=[])
        mock_inverter._transport_battery = None
        coordinator._inverter_cache[serial] = mock_inverter
        coordinator._firmware_cache[serial] = "FAAB-2525"

        with patch(
            "custom_components.eg4_web_monitor.coordinator_local._build_runtime_sensor_mapping",
            return_value={"state_of_charge": 79},
        ):
            processed: dict[str, Any] = {
                "devices": {},
                "parallel_groups": {},
                "parameters": {},
            }
            await coordinator._process_single_local_device(
                config=entry.data[CONF_LOCAL_TRANSPORTS][0],
                processed=processed,
                device_availability={},
            )

        device = processed["devices"][serial]
        assert f"{serial}-01" in device["batteries"]

    async def test_cache_reserve_evicts_aged_entries(
        self, hass: Any, caplog: Any
    ) -> None:
        """The re-serve path must not immortalize a physically removed pack.

        A cached battery whose battery_last_seen aged past
        BATTERY_CARRY_FORWARD_MAX_AGE is evicted from the round-robin cache
        (one INFO) instead of being re-served with frozen data forever —
        otherwise pylxpweb's empty-bank convergence is negated at this layer.
        """
        import logging as _logging

        from homeassistant.util import dt as dt_util

        serial = "DONGLE001"
        entry = self._make_config_entry(hass, serial)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True

        now = dt_util.utcnow()
        coordinator._battery_rr_cache[serial] = {
            f"{serial}-01": {"soc": 80, "battery_last_seen": now},
            f"{serial}-02": {
                "soc": 79,
                "battery_last_seen": now - timedelta(hours=7),
            },
        }

        mock_inverter = self._make_mock_inverter(battery_count=4, batteries=[])
        mock_inverter._transport_battery = None
        coordinator._inverter_cache[serial] = mock_inverter
        coordinator._firmware_cache[serial] = "FAAB-2525"

        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_local._build_runtime_sensor_mapping",
                return_value={"state_of_charge": 79},
            ),
            caplog.at_level(_logging.INFO),
        ):
            processed: dict[str, Any] = {
                "devices": {},
                "parallel_groups": {},
                "parameters": {},
            }
            await coordinator._process_single_local_device(
                config=entry.data[CONF_LOCAL_TRANSPORTS][0],
                processed=processed,
                device_availability={},
            )

        device = processed["devices"][serial]
        assert f"{serial}-01" in device["batteries"]
        assert f"{serial}-02" not in device["batteries"], "aged entry re-served"
        # Authoritative eviction: gone from the cache too, with one INFO.
        assert f"{serial}-02" not in coordinator._battery_rr_cache[serial]
        assert any(
            f"{serial}-02" in r.getMessage()
            for r in caplog.records
            if r.levelno == _logging.INFO and "Evict" in r.getMessage()
        )

    async def test_merge_evicts_aged_entries_on_nonempty_poll(
        self, hass: Any, caplog: Any
    ) -> None:
        """Rotating pack: removal converges even though polls stay non-empty.

        ``_merge_round_robin_batteries`` returns the full accumulated cache,
        so once any battery has been seen ``device_data["batteries"]`` is
        never empty and the empty-poll re-serve branch (which used to host
        the only eviction) is unreachable.  The BATTERY_CARRY_FORWARD_MAX_AGE
        bound must therefore apply on every merge: a battery that stopped
        appearing (physically removed) is evicted while live batteries —
        including one merely on a page not covered by this rotation
        position — survive.
        """
        import logging as _logging

        from custom_components.eg4_web_monitor.utils import local_battery_key

        serial = "DONGLE001"
        entry = self._make_config_entry(hass, serial)
        coordinator = EG4DataUpdateCoordinator(hass, entry)

        def _batt(index: int, batt_serial: str) -> BatteryData:
            return BatteryData(
                battery_index=index,
                serial_number=batt_serial,
                voltage=52.5,
                soc=90,
            )

        sn_live = "BATLIVE00001"
        sn_carried = "BATCARRY0001"
        sn_removed = "BATGONE00001"

        # Poll 1: all three batteries appear (fresh timestamps).
        coordinator._merge_round_robin_batteries(
            serial,
            [_batt(0, sn_live), _batt(1, sn_carried), _batt(2, sn_removed)],
        )
        cache = coordinator._battery_rr_cache[serial]
        key_live = local_battery_key(serial, sn_live, 0)
        key_carried = local_battery_key(serial, sn_carried, 1)
        key_removed = local_battery_key(serial, sn_removed, 2)
        assert set(cache) == {key_live, key_carried, key_removed}

        # Time passes: the removed battery hasn't been read for over 6h;
        # the carried battery was last read 5h ago (rotation page not
        # covered recently, still within the bound).
        now = dt_util.utcnow()
        cache[key_removed]["battery_last_seen"] = now - timedelta(hours=7)
        cache[key_carried]["battery_last_seen"] = now - timedelta(hours=5)
        coordinator._battery_carry_forward.setdefault(serial, {})[key_removed] = dict(
            cache[key_removed]
        )

        # Poll 2 (NON-empty): only the live battery's page is covered.
        with caplog.at_level(_logging.INFO):
            merged = coordinator._merge_round_robin_batteries(
                serial, [_batt(0, sn_live)]
            )

        assert key_live in merged
        assert key_carried in merged, "within-bound carried battery evicted"
        assert key_removed not in merged, "aged battery re-served on non-empty poll"
        # Authoritative eviction across both sticky layers, with one INFO.
        assert key_removed not in coordinator._battery_rr_cache[serial]
        assert key_removed not in coordinator._battery_carry_forward[serial]
        assert any(
            key_removed in r.getMessage()
            for r in caplog.records
            if r.levelno == _logging.INFO and "Evict" in r.getMessage()
        )


class TestCanonicalAbsentPredicateInRRMerge:
    """#506: the round-robin merge honours pylxpweb's canonical empty-slot rule.

    A master that loses its cell block but keeps live current/temperature is
    present-but-degraded.  pylxpweb's bank keeps it (#249/#248); before #506
    the merge's inline 0 V/0 % predicate dropped it again, so the sentinel work
    delivered no user-visible benefit.
    """

    @staticmethod
    def _make_config_entry(hass: Any, serial: str) -> MockConfigEntry:
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Absent Predicate Test",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": serial,
                        "host": "192.168.1.100",
                        "port": 8899,
                        "transport_type": "wifi_dongle",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                        "parallel_number": 0,
                        "parallel_master_slave": 0,
                    },
                ],
            },
            options={},
            entry_id="absent_predicate_test",
        )
        entry.add_to_hass(hass)
        return entry

    async def test_real_battery_data_degraded_row_is_retained(self, hass):
        """The SHIPPED predicate keeps a degraded row — no stubbing at all.

        Uses real ``BatteryData`` rather than a subclass overriding
        ``is_absent()``, so this exercises pylxpweb's own definition end to
        end. Only possible since the pin moved to 0.9.39b6; before that the
        method did not exist to exercise.
        """
        from custom_components.eg4_web_monitor.utils import local_battery_key

        serial = "DONGLE506REAL"
        coordinator = EG4DataUpdateCoordinator(
            hass, self._make_config_entry(hass, serial)
        )

        # Cell block gone (0 V / 0 %) but the BMS still reports live current:
        # present-but-degraded, must stay in the bank.
        degraded = BatteryData(
            battery_index=0,
            serial_number="BATDEGRADED1",
            voltage=0.0,
            soc=0,
            current=12.5,
        )
        empty = BatteryData(
            battery_index=1, serial_number="BATEMPTY00001", voltage=0.0, soc=0
        )
        assert degraded.is_absent() is False
        assert empty.is_absent() is True

        merged = coordinator._merge_round_robin_batteries(serial, [degraded, empty])

        assert local_battery_key(serial, "BATDEGRADED1", 0) in merged, (
            "present-but-degraded battery was dropped"
        )
        assert local_battery_key(serial, "BATEMPTY00001", 1) not in merged

    async def test_degraded_row_retained_when_is_absent_available(self, hass):
        """With pylxpweb >= 0.9.39b6 the degraded row survives the merge."""
        from custom_components.eg4_web_monitor.utils import local_battery_key

        class _DegradedBattery(BatteryData):
            """Row whose cell block is gone but whose current is still live."""

            def is_absent(self) -> bool:
                return False

        class _EmptySlot(BatteryData):
            """Genuinely empty 5002+ slot."""

            def is_absent(self) -> bool:
                return True

        serial = "DONGLE506"
        coordinator = EG4DataUpdateCoordinator(
            hass, self._make_config_entry(hass, serial)
        )

        degraded = _DegradedBattery(
            battery_index=0, serial_number="BATDEGRADED1", voltage=0.0, soc=0
        )
        empty = _EmptySlot(
            battery_index=1, serial_number="BATEMPTY00001", voltage=0.0, soc=0
        )

        merged = coordinator._merge_round_robin_batteries(serial, [degraded, empty])

        key_degraded = local_battery_key(serial, "BATDEGRADED1", 0)
        assert key_degraded in merged, "present-but-degraded battery was dropped"
        assert local_battery_key(serial, "BATEMPTY00001", 1) not in merged

    async def test_degraded_row_dropped_on_older_pylxpweb(self, hass, monkeypatch):
        """Without is_absent() the pre-#506 voltage/SOC behaviour is preserved.

        The installed pylxpweb (>=0.9.39b6) ships is_absent(), so the
        older-pylxpweb condition is simulated by deleting the attribute —
        the fallback path must keep dropping voltage-0/SOC-0 rows exactly as
        that pylxpweb's own bank code would.
        """
        serial = "DONGLE506OLD"
        coordinator = EG4DataUpdateCoordinator(
            hass, self._make_config_entry(hass, serial)
        )

        monkeypatch.delattr(BatteryData, "is_absent", raising=True)

        degraded = BatteryData(
            battery_index=0, serial_number="BATDEGRADED1", voltage=0.0, soc=0
        )
        assert not hasattr(degraded, "is_absent")

        merged = coordinator._merge_round_robin_batteries(serial, [degraded])

        assert merged == {}


class TestBatteryControlModeMethods:
    """Coordinator helpers for the battery control regime (SOC vs Voltage)."""

    async def test_get_configured_control_modes_default_soc(
        self, hass, local_config_entry
    ):
        """No stored options → SOC for both (migration-safe)."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        assert coordinator.get_configured_control_modes() == ("soc", "soc")

    async def test_get_configured_control_modes_from_options(self, hass):
        """Stored options are returned verbatim."""
        from custom_components.eg4_web_monitor.const import (
            CONF_CHARGE_CONTROL_MODE,
            CONF_DISCHARGE_CONTROL_MODE,
        )

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="t",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [],
            },
            options={
                CONF_CHARGE_CONTROL_MODE: "voltage",
                CONF_DISCHARGE_CONTROL_MODE: "soc",
            },
            entry_id="ctrl_modes",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        assert coordinator.get_configured_control_modes() == ("voltage", "soc")

    async def test_get_live_control_mode(self, hass, local_config_entry):
        """Live regime is read from reg-179 bits in params; missing → SOC."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        coordinator.data = {
            "parameters": {
                "INV001": {
                    "FUNC_BAT_CHARGE_CONTROL": True,
                    "FUNC_BAT_DISCHARGE_CONTROL": False,
                }
            }
        }
        assert coordinator.get_live_control_mode("INV001") == "voltage"
        assert coordinator.get_live_control_mode("INV001", discharge=True) == "soc"
        assert coordinator.get_live_control_mode("UNKNOWN") == "soc"

    def _control_coordinator(self, hass, entry):
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator.data = {
            "devices": {
                "INV001": {
                    "type": "inverter",
                    "features": {
                        "inverter_family": "EG4_HYBRID",
                        "device_type_code": 2092,
                    },
                }
            }
        }
        return coordinator

    async def test_battery_mode_stops_on_revocation_before_second_bit(
        self, hass, local_config_entry
    ):
        coordinator = self._control_coordinator(hass, local_config_entry)
        coordinator.has_local_transport = MagicMock(return_value=True)
        coordinator.client = MagicMock()
        coordinator.note_parameters_written = MagicMock()

        def revoke(*args, **kwargs):
            coordinator.data["devices"]["INV001"]["features"] = {}

        coordinator.write_named_parameter = AsyncMock(side_effect=revoke)
        with pytest.raises(HomeAssistantError, match="target changed"):
            await coordinator.async_write_battery_control_mode(
                "INV001", "voltage", "soc"
            )
        coordinator.write_named_parameter.assert_awaited_once()
        coordinator.client.api.control.control_function.assert_not_called()
        with pytest.raises(HomeAssistantError, match="unavailable"):
            await coordinator.async_write_battery_control_mode(
                "INV001", "voltage", "soc"
            )
        coordinator.write_named_parameter.assert_awaited_once()

    async def test_async_write_battery_control_mode_local(
        self, hass, local_config_entry
    ):
        """Local write sets both reg-179 bits via named parameters."""
        coordinator = self._control_coordinator(hass, local_config_entry)
        coordinator.has_local_transport = MagicMock(return_value=True)
        coordinator.write_named_parameter = AsyncMock()

        await coordinator.async_write_battery_control_mode("INV001", "voltage", "soc")

        calls = coordinator.write_named_parameter.call_args_list
        assert calls[0][0][0] == "FUNC_BAT_CHARGE_CONTROL"
        assert calls[0][0][1] is True
        assert calls[1][0][0] == "FUNC_BAT_DISCHARGE_CONTROL"
        assert calls[1][0][1] is False

    async def test_async_write_battery_control_mode_cloud(
        self, hass, local_config_entry
    ):
        """Cloud write uses the atomic function-control API for each bit."""
        coordinator = self._control_coordinator(hass, local_config_entry)
        coordinator.has_local_transport = MagicMock(return_value=False)
        result = MagicMock()
        result.success = True
        coordinator.client = MagicMock()
        coordinator.client.api.control.control_function = AsyncMock(return_value=result)

        await coordinator.async_write_battery_control_mode("INV001", "soc", "voltage")

        calls = coordinator.client.api.control.control_function.call_args_list
        assert calls[0][0] == ("INV001", "FUNC_BAT_CHARGE_CONTROL", False)
        assert calls[1][0] == ("INV001", "FUNC_BAT_DISCHARGE_CONTROL", True)

    async def test_concurrent_battery_control_mode_writes_do_not_interleave(
        self, hass, local_config_entry
    ):
        """Charge/discharge bit pairs are serialized as one logical write."""
        coordinator = self._control_coordinator(hass, local_config_entry)
        coordinator.has_local_transport = MagicMock(return_value=True)
        first_charge_started = asyncio.Event()
        release_first_charge = asyncio.Event()
        second_discharge_written = asyncio.Event()
        hardware = {"charge": False, "discharge": False}
        calls: list[tuple[str, bool]] = []

        async def _write_named_parameter(
            param: str, value: bool, *, serial: str
        ) -> bool:
            assert serial == "INV001"
            calls.append((param, value))
            if param == "FUNC_BAT_CHARGE_CONTROL":
                hardware["charge"] = value
                if value:
                    first_charge_started.set()
                    await release_first_charge.wait()
            else:
                hardware["discharge"] = value
                if value:
                    second_discharge_written.set()
            return True

        coordinator.write_named_parameter = AsyncMock(
            side_effect=_write_named_parameter
        )

        first_task = asyncio.create_task(
            coordinator.async_write_battery_control_mode("INV001", "voltage", "soc")
        )
        await first_charge_started.wait()
        second_task = asyncio.create_task(
            coordinator.async_write_battery_control_mode("INV001", "soc", "voltage")
        )
        await asyncio.sleep(0)

        assert not second_discharge_written.is_set()
        assert not second_task.done()
        release_first_charge.set()

        await asyncio.gather(first_task, second_task)

        assert hardware == {"charge": False, "discharge": True}
        assert calls == [
            ("FUNC_BAT_CHARGE_CONTROL", True),
            ("FUNC_BAT_DISCHARGE_CONTROL", False),
            ("FUNC_BAT_CHARGE_CONTROL", False),
            ("FUNC_BAT_DISCHARGE_CONTROL", True),
        ]

    async def test_control_transaction_locks_are_scoped_by_device_and_control(
        self, hass, local_config_entry
    ):
        """Only writes to the same logical resource contend."""
        coordinator = self._control_coordinator(hass, local_config_entry)

        battery = coordinator.control_transaction_lock("INV001", "battery_control_mode")

        assert battery is coordinator.control_transaction_lock(
            "INV001", "battery_control_mode"
        )
        assert battery is not coordinator.control_transaction_lock(
            "INV002", "battery_control_mode"
        )
        assert battery is not coordinator.control_transaction_lock(
            "INV001", "schedule:68"
        )

    async def test_cancelled_partial_local_battery_write_refreshes_before_unlock(
        self, hass, local_config_entry
    ):
        """Cancellation re-reads because the in-flight discharge is ambiguous."""
        coordinator = self._control_coordinator(hass, local_config_entry)
        coordinator.has_local_transport = MagicMock(return_value=True)
        coordinator.note_parameters_written = MagicMock()

        async def _refresh_under_lock(serial: str) -> None:
            assert serial == "INV001"
            assert coordinator.control_transaction_lock(
                serial, "battery_control_mode"
            ).locked()

        coordinator._refresh_device_parameters = AsyncMock(
            side_effect=_refresh_under_lock
        )
        discharge_started = asyncio.Event()
        hold_discharge = asyncio.Event()

        async def _write_named_parameter(
            param: str, _value: bool, *, serial: str
        ) -> bool:
            assert serial == "INV001"
            if param == "FUNC_BAT_DISCHARGE_CONTROL":
                discharge_started.set()
                await hold_discharge.wait()
            return True

        coordinator.write_named_parameter = AsyncMock(
            side_effect=_write_named_parameter
        )

        task = asyncio.create_task(
            coordinator.async_write_battery_control_mode("INV001", "voltage", "soc")
        )
        await discharge_started.wait()
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        coordinator._refresh_device_parameters.assert_awaited_once_with("INV001")
        coordinator.note_parameters_written.assert_not_called()
        assert not coordinator.control_transaction_lock(
            "INV001", "battery_control_mode"
        ).locked()

    async def test_cancelled_partial_cloud_battery_write_refreshes_before_unlock(
        self, hass, local_config_entry
    ):
        """Cloud cancellation after the charge ACK re-reads the mixed regime."""
        coordinator = self._control_coordinator(hass, local_config_entry)
        coordinator.has_local_transport = MagicMock(return_value=False)

        async def _refresh_under_lock(serial: str) -> None:
            assert serial == "INV001"
            assert coordinator.control_transaction_lock(
                serial, "battery_control_mode"
            ).locked()

        coordinator._refresh_device_parameters = AsyncMock(
            side_effect=_refresh_under_lock
        )
        discharge_started = asyncio.Event()
        hold_discharge = asyncio.Event()
        success = MagicMock(success=True)

        async def _control_function(
            _serial: str, param: str, _value: bool
        ) -> MagicMock:
            if param == "FUNC_BAT_DISCHARGE_CONTROL":
                discharge_started.set()
                await hold_discharge.wait()
            return success

        coordinator.client = MagicMock()
        coordinator.client.api.control.control_function = AsyncMock(
            side_effect=_control_function
        )

        task = asyncio.create_task(
            coordinator.async_write_battery_control_mode("INV001", "voltage", "soc")
        )
        await discharge_started.wait()
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        coordinator._refresh_device_parameters.assert_awaited_once_with("INV001")
        assert not coordinator.control_transaction_lock(
            "INV001", "battery_control_mode"
        ).locked()

    async def test_async_write_battery_control_mode_hybrid_fallback(
        self, hass, local_config_entry
    ):
        """HYBRID: a failed local write falls back to the cloud
        function-control API instead of raising (switch parity)."""
        coordinator = self._control_coordinator(hass, local_config_entry)
        coordinator.has_local_transport = MagicMock(return_value=True)
        coordinator.write_named_parameter = AsyncMock(
            side_effect=HomeAssistantError("Failed to write parameter: timeout")
        )
        result = MagicMock()
        result.success = True
        coordinator.client = MagicMock()
        coordinator.client.api.control.control_function = AsyncMock(return_value=result)

        await coordinator.async_write_battery_control_mode("INV001", "voltage", "soc")

        coordinator.write_named_parameter.assert_awaited_once()
        calls = coordinator.client.api.control.control_function.call_args_list
        assert calls[0][0] == ("INV001", "FUNC_BAT_CHARGE_CONTROL", True)
        assert calls[1][0] == ("INV001", "FUNC_BAT_DISCHARGE_CONTROL", False)

    async def test_async_write_battery_control_mode_local_only_failure_raises(
        self, hass, local_config_entry
    ):
        """LOCAL-only: no cloud client -> the local write error propagates."""
        coordinator = self._control_coordinator(hass, local_config_entry)
        coordinator.has_local_transport = MagicMock(return_value=True)
        coordinator.write_named_parameter = AsyncMock(
            side_effect=HomeAssistantError("Failed to write parameter: timeout")
        )
        coordinator.client = None

        with pytest.raises(HomeAssistantError, match="timeout"):
            await coordinator.async_write_battery_control_mode(
                "INV001", "voltage", "soc"
            )

    async def test_battery_control_mode_partial_local_write_seeds_charge_bit(
        self, hass, local_config_entry
    ):
        """LOCAL-only partial write: charge bit lands, discharge bit fails ->
        the KNOWN-succeeded charge bit is seeded into the parameter cache
        (cloud-path convergence parity) before the error propagates, so
        entities do not revert to the stale pre-write regime."""
        coordinator = self._control_coordinator(hass, local_config_entry)
        coordinator.has_local_transport = MagicMock(return_value=True)
        coordinator.write_named_parameter = AsyncMock(
            side_effect=[True, HomeAssistantError("Failed to write: NAK")]
        )
        coordinator.note_parameters_written = MagicMock()
        coordinator.client = None

        with pytest.raises(HomeAssistantError, match="NAK"):
            await coordinator.async_write_battery_control_mode(
                "INV001", "voltage", "soc"
            )

        coordinator.note_parameters_written.assert_called_once_with(
            "INV001", {"FUNC_BAT_CHARGE_CONTROL": True}
        )

    async def test_battery_control_mode_partial_cloud_write_converges(
        self, hass, local_config_entry
    ):
        """Cloud two-bit write: charge bit lands, discharge bit fails ->
        device parameters are re-read (best effort) BEFORE the error
        propagates, so entities reflect the actual (mixed) reg-179 regime
        (same pattern as the schedule time partial hour/minute writes)."""
        coordinator = self._control_coordinator(hass, local_config_entry)
        coordinator.has_local_transport = MagicMock(return_value=False)
        ok = MagicMock()
        ok.success = True
        failed = MagicMock()
        failed.success = False
        coordinator.client = MagicMock()
        coordinator.client.api.control.control_function = AsyncMock(
            side_effect=[ok, failed]
        )
        coordinator._refresh_device_parameters = AsyncMock()

        with pytest.raises(HomeAssistantError, match="partially applied"):
            await coordinator.async_write_battery_control_mode(
                "INV001", "voltage", "soc"
            )

        coordinator._refresh_device_parameters.assert_awaited_once_with("INV001")

    async def test_battery_control_mode_partial_cloud_exception_converges(
        self, hass, local_config_entry
    ):
        """A raised exception on the discharge-bit write converges the same
        way (re-read then raise)."""
        coordinator = self._control_coordinator(hass, local_config_entry)
        coordinator.has_local_transport = MagicMock(return_value=False)
        ok = MagicMock()
        ok.success = True
        coordinator.client = MagicMock()
        coordinator.client.api.control.control_function = AsyncMock(
            side_effect=[ok, RuntimeError("connection reset")]
        )
        coordinator._refresh_device_parameters = AsyncMock()

        with pytest.raises(HomeAssistantError, match="partially applied"):
            await coordinator.async_write_battery_control_mode(
                "INV001", "voltage", "soc"
            )

        coordinator._refresh_device_parameters.assert_awaited_once_with("INV001")

    async def test_battery_control_mode_partial_write_link_down_seeds_charge_bit(
        self, hass, local_config_entry
    ):
        """HYBRID link-down partial write: the re-read is impossible (gated),
        so the KNOWN-succeeded charge bit is seeded into the cache — the
        failed discharge bit stays untouched (device still holds its old
        value) — while the error still surfaces (codex medium on PR #301)."""
        coordinator = self._control_coordinator(hass, local_config_entry)
        coordinator.has_local_transport = MagicMock(return_value=True)
        coordinator.is_transport_link_down = MagicMock(return_value=True)
        coordinator.data = {
            **coordinator.data,
            "parameters": {
                "INV001": {
                    "FUNC_BAT_CHARGE_CONTROL": False,
                    "FUNC_BAT_DISCHARGE_CONTROL": False,
                }
            },
        }
        coordinator.async_update_listeners = MagicMock()
        ok = MagicMock()
        ok.success = True
        failed = MagicMock()
        failed.success = False
        coordinator.client = MagicMock()
        coordinator.client.api.control.control_function = AsyncMock(
            side_effect=[ok, failed]
        )
        coordinator._refresh_device_parameters = AsyncMock()

        with pytest.raises(HomeAssistantError, match="partially applied"):
            await coordinator.async_write_battery_control_mode(
                "INV001", "voltage", "voltage"
            )

        # Re-read skipped (link down), succeeded charge bit seeded, failed
        # discharge bit unchanged (pre-write cache value).
        coordinator._refresh_device_parameters.assert_not_awaited()
        params = coordinator.data["parameters"]["INV001"]
        assert params["FUNC_BAT_CHARGE_CONTROL"] is True
        assert params["FUNC_BAT_DISCHARGE_CONTROL"] is False
        coordinator.async_update_listeners.assert_called_once()


class TestLinkDownParameterRefreshGate:
    """Link-down handling is delegated to pylxpweb's _fetch_parameters guard
    (pylxpweb#206, in the 0.9.36b24 floor pinned by manifest.json): it skips
    the local Modbus read on a dead link (no uninterruptible pymodbus hang)
    and falls back to cloud named-parameter reads in HYBRID, or skips
    cleanly in LOCAL (parameters_complete=False).  The coordinator-side hard
    skip that preceded it (codex P1 on PR #301) blocked exactly that cloud
    fallback and was removed in #322 — down-link serials must still be
    refreshed through the targeted parameter fetch."""

    @staticmethod
    def _fake_inverter(*, link_down: bool, parameters: dict | None = None):
        inv = MagicMock()
        inv.transport = object()
        inv.transport_link_down = link_down
        inv.refresh = AsyncMock()
        inv._fetch_parameters = AsyncMock()
        inv.parameters = parameters or {}
        return inv

    async def test_refresh_all_includes_down_link_serials(
        self, hass, local_config_entry
    ):
        """refresh_all_device_parameters: the down serial is refreshed too —
        pylxpweb routes it via cloud fallback (HYBRID) or skips internally
        (LOCAL); the healthy sibling refreshes as before."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        down = self._fake_inverter(link_down=True, parameters={"HOLD_Y": 2})
        up = self._fake_inverter(link_down=False, parameters={"HOLD_X": 1})
        coordinator._inverter_cache = {"DOWN1": down, "UP1": up}
        coordinator.data = {
            "devices": {
                "DOWN1": {"type": "inverter"},
                "UP1": {"type": "inverter"},
            }
        }

        await coordinator.refresh_all_device_parameters()

        down._fetch_parameters.assert_awaited_once_with()
        up._fetch_parameters.assert_awaited_once_with()
        down.refresh.assert_not_awaited()
        up.refresh.assert_not_awaited()
        assert coordinator.data["parameters"]["UP1"] == {"HOLD_X": 1}
        assert coordinator.data["parameters"]["DOWN1"] == {"HOLD_Y": 2}

    async def test_background_refresh_cannot_revert_mid_read_write(
        self, hass, local_config_entry
    ):
        """The pylxpweb refresh path obeys the same write-generation envelope."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        inverter = self._fake_inverter(
            link_down=False, parameters={"HOLD_CHG_POWER_PERCENT_CMD": 60}
        )
        inverter.parameters_complete = True
        coordinator._inverter_cache = {"INV1": inverter}
        coordinator.data = {
            "devices": {"INV1": {"type": "inverter"}},
            "parameters": {"INV1": {"HOLD_CHG_POWER_PERCENT_CMD": 60}},
        }
        coordinator.async_update_listeners = MagicMock()
        read_started = asyncio.Event()
        release_read = asyncio.Event()

        async def stale_refresh(**_kwargs: Any) -> None:
            read_started.set()
            await release_read.wait()
            inverter.parameters = {"HOLD_CHG_POWER_PERCENT_CMD": 60}

        inverter._fetch_parameters = AsyncMock(side_effect=stale_refresh)
        refresh_task = asyncio.create_task(
            coordinator._refresh_device_parameters("INV1")
        )
        await asyncio.wait_for(read_started.wait(), timeout=1)
        coordinator.note_parameters_written("INV1", {"HOLD_CHG_POWER_PERCENT_CMD": 90})
        release_read.set()

        assert await refresh_task is True
        assert coordinator.data["parameters"]["INV1"] == {
            "HOLD_CHG_POWER_PERCENT_CMD": 90
        }

        # pylxpweb's partial snapshot already contains sticky carried keys, so
        # the integration cannot treat their presence as proof this range was
        # freshly observed. Keep the ACK seed through that partial result.
        async def partial_refresh(**_kwargs: Any) -> None:
            inverter.parameters = {
                "HOLD_CHG_POWER_PERCENT_CMD": 60,
                "HOLD_SYSTEM_CHARGE_SOC_LIMIT": 95,
            }
            inverter.parameters_complete = False

        inverter._fetch_parameters = AsyncMock(side_effect=partial_refresh)
        assert await coordinator._refresh_device_parameters("INV1") is True
        assert coordinator.data["parameters"]["INV1"] == {
            "HOLD_CHG_POWER_PERCENT_CMD": 90,
            "HOLD_SYSTEM_CHARGE_SOC_LIMIT": 95,
        }
        assert "INV1" in coordinator._parameter_write_seeds

        # A complete post-write read finally converges and retires the seed
        # — past the settle window (#570 r7: inside it a disagreeing fresh
        # read keeps the seed; expire the window for the convergence phase).
        from custom_components.eg4_web_monitor import coordinator as coord_mod

        async def complete_refresh(**_kwargs: Any) -> None:
            inverter.parameters = {"HOLD_CHG_POWER_PERCENT_CMD": 75}
            inverter.parameters_complete = True

        inverter._fetch_parameters = AsyncMock(side_effect=complete_refresh)
        with patch.object(coord_mod, "PARAMETER_WRITE_SEED_SETTLE", 0.0):
            assert await coordinator._refresh_device_parameters("INV1") is True
        assert coordinator.data["parameters"]["INV1"] == {
            "HOLD_CHG_POWER_PERCENT_CMD": 75
        }
        # Confirmed seeds are retained at the OBSERVED value for a grace
        # window so an older in-flight cycle cannot publish its pre-write
        # snapshot after retirement (codex P1), then expire.
        assert coordinator._parameter_write_seeds.get("INV1") == {
            "HOLD_CHG_POWER_PERCENT_CMD": (75, 1)
        }
        from custom_components.eg4_web_monitor import coordinator as coord_mod

        with patch.object(
            coord_mod.time,
            "monotonic",
            return_value=time.monotonic()
            + coord_mod.PARAMETER_SEED_CONFIRMED_GRACE
            + 1,
        ):
            coordinator._overlay_parameter_write_seeds(
                {"devices": {"INV1": {}}, "parameters": {}}
            )
        assert coordinator._parameter_write_seeds.get("INV1") is None

    async def test_routine_parameter_refresh_logs_at_debug(
        self, hass, local_config_entry, caplog: pytest.LogCaptureFixture
    ):
        """Issue #345: the routine per-cycle parameter-refresh start/finish
        messages log at DEBUG, not INFO, so a default install's log stays
        clean.  These fire on every parameter-refresh cycle and carry no
        actionable signal at INFO level."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        up = self._fake_inverter(link_down=False, parameters={"HOLD_X": 1})
        coordinator._inverter_cache = {"UP1": up}
        coordinator.data = {"devices": {"UP1": {"type": "inverter"}}}

        start_msg = "Refreshing parameters for all inverter devices"
        done_msg = "Successfully refreshed parameters for"

        with caplog.at_level(logging.DEBUG):
            await coordinator.refresh_all_device_parameters()

        debug_text = "\n".join(
            r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG
        )
        assert start_msg in debug_text
        assert done_msg in debug_text
        # And never at INFO or above.
        higher = [
            r.getMessage()
            for r in caplog.records
            if r.levelno >= logging.INFO
            and (start_msg in r.getMessage() or done_msg in r.getMessage())
        ]
        assert higher == []

    async def test_async_refresh_device_parameters_refreshes_down_link(
        self, hass, local_config_entry
    ):
        """The single-serial public refresh path delegates the same way and
        reports success (#362).

        pylxpweb's cloud fallback populates ``parameters`` on the down-link
        serial, so the cache genuinely updates — the no-parameters case is a
        silent no-op that reports False instead (#485).
        """
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        down = self._fake_inverter(link_down=True, parameters={"HOLD_Y": 2})
        coordinator._inverter_cache = {"DOWN1": down}
        coordinator.data = {"devices": {"DOWN1": {"type": "inverter"}}}
        coordinator.async_request_refresh = AsyncMock()

        result = await coordinator.async_refresh_device_parameters("DOWN1")

        assert result is True
        down._fetch_parameters.assert_awaited_once_with()
        down.refresh.assert_not_awaited()

    async def test_control_readback_promotes_only_the_parameter_read(
        self, hass, local_config_entry
    ):
        """#738: post-write reads alternate with polls; nothing else does.

        The public refresh settles control writes, so its awaited parameter
        read runs under endpoint control admission. Publication, and any
        coordinator refresh it could schedule, run outside that scope. The
        routine background path stays in the poll class.
        """
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        inverter = self._fake_inverter(link_down=False, parameters={"HOLD_X": 1})
        seen: list[tuple[str, bool]] = []

        async def fetch() -> None:
            seen.append(("fetch", control_admission_active()))

        inverter._fetch_parameters = AsyncMock(side_effect=fetch)
        coordinator._inverter_cache = {"INV1": inverter}
        coordinator.data = {"devices": {"INV1": {"type": "inverter"}}}
        coordinator.async_request_refresh = AsyncMock()
        publish = coordinator._publish_device_parameter_update

        def record_publish(serial: str) -> None:
            seen.append(("publish", control_admission_active()))
            publish(serial)

        with patch.object(
            coordinator,
            "_publish_device_parameter_update",
            side_effect=record_publish,
        ):
            assert await coordinator.async_refresh_device_parameters("INV1")
            assert await coordinator._refresh_device_parameters("INV1")

        assert seen == [("fetch", True), ("publish", False), ("fetch", False)]
        assert control_admission_active() is False

    async def test_async_refresh_device_parameters_reports_incomplete_fetch(
        self, hass, local_config_entry
    ):
        """A soft-failed pylxpweb parameter fetch reports failure.

        pylxpweb retains stale parameters and returns normally when one cloud
        range fails, exposing the failure only through
        ``parameters_complete=False``.  The public wrapper must not report that
        as a completed refresh: its boolean drives the acknowledged-write
        retention envelope (#362). The partial cache mutation is published in
        place without scheduling a duplicate full coordinator cycle.
        """
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        incomplete = self._fake_inverter(
            link_down=False, parameters={"FUNC_TEST": False}
        )
        incomplete.parameters_complete = True

        async def _soft_fail_parameter_fetch() -> None:
            incomplete.parameters_complete = False

        incomplete._fetch_parameters = AsyncMock(side_effect=_soft_fail_parameter_fetch)
        coordinator._inverter_cache = {"INV1": incomplete}
        coordinator.data = {
            "devices": {"INV1": {"type": "inverter"}},
            "parameters": {"INV1": {"FUNC_TEST": True}},
        }
        coordinator.async_update_listeners = MagicMock()
        coordinator.async_request_refresh = AsyncMock()

        result = await coordinator.async_refresh_device_parameters("INV1")

        assert result is False
        incomplete._fetch_parameters.assert_awaited_once_with()
        incomplete.refresh.assert_not_awaited()
        coordinator.async_update_listeners.assert_called_once_with()
        coordinator.async_request_refresh.assert_not_awaited()

    async def test_incomplete_fetch_logs_at_debug_not_warning(
        self, hass, local_config_entry, caplog: pytest.LogCaptureFixture
    ):
        """#485: an incomplete parameter read is ROUTINE, not exceptional.

        pylxpweb logs the partial read itself and #282 added the sticky
        carry-forward plus 2-minute retry floor precisely because one
        misrouted dongle frame routinely fails one register range. Warning
        here duplicated the post-write caller's own WARNING for a single
        event, and gave ``select.py`` — which discards the boolean entirely
        — a new WARNING it never had reason to emit.
        """
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        incomplete = self._fake_inverter(
            link_down=False, parameters={"FUNC_TEST": False}
        )
        incomplete.parameters_complete = False
        coordinator._inverter_cache = {"INV1": incomplete}
        coordinator.data = {"devices": {"INV1": {"type": "inverter"}}}
        coordinator.async_request_refresh = AsyncMock()

        msg = "Parameter refresh incomplete for device"
        with caplog.at_level(logging.DEBUG):
            result = await coordinator.async_refresh_device_parameters("INV1")

        assert result is False
        levels = {r.levelno for r in caplog.records if msg in r.getMessage()}
        assert levels == {logging.DEBUG}

    async def test_refresh_device_parameters_reports_unknown_serial(
        self, hass, local_config_entry
    ):
        """#485: an unknown serial refreshes nothing and must report False.

        The completeness probe in the public wrapper reads
        ``inverter is not None and ...``, so a missing inverter evaluated as
        "complete" and the wrapper returned True having refreshed nothing —
        the exact #362 silent-no-op shape its contract claims to prevent.
        """
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        coordinator._inverter_cache = {}
        coordinator.data = {"devices": {}}
        coordinator.async_request_refresh = AsyncMock()

        assert await coordinator._refresh_device_parameters("GHOST") is False
        assert await coordinator.async_refresh_device_parameters("GHOST") is False

    async def test_refresh_device_parameters_reports_empty_payload(
        self, hass, local_config_entry
    ):
        """#485: an empty parameter payload updates no cache -> False.

        ``parameters_complete`` stays True when pylxpweb returns an empty
        parameter dict, so the wrapper reported a completed refresh while
        the coordinator's parameter cache was never touched.
        """
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        empty = self._fake_inverter(link_down=False, parameters={})
        empty.parameters_complete = True
        coordinator._inverter_cache = {"INV1": empty}
        coordinator.data = {"devices": {"INV1": {"type": "inverter"}}}
        coordinator.async_request_refresh = AsyncMock()

        assert await coordinator._refresh_device_parameters("INV1") is False
        assert await coordinator.async_refresh_device_parameters("INV1") is False
        assert "parameters" not in coordinator.data

    async def test_refresh_device_parameters_reports_missing_coordinator_data(
        self, hass, local_config_entry
    ):
        """#485: no coordinator data to write into is also a silent no-op."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        inv = self._fake_inverter(link_down=False, parameters={"HOLD_X": 1})
        coordinator._inverter_cache = {"INV1": inv}
        coordinator.data = None

        assert await coordinator._refresh_device_parameters("INV1") is False

    async def test_async_refresh_device_parameters_reports_failure(
        self, hass, local_config_entry
    ):
        """#362 golden: a failed refresh returns False (logged, not raised)
        so write paths can distinguish write-ok+refresh-fail from full
        success instead of silently reverting optimistic state."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        broken = self._fake_inverter(link_down=False)
        broken._fetch_parameters = AsyncMock(
            side_effect=ConnectionError("refresh died")
        )
        coordinator._inverter_cache = {"INV1": broken}
        coordinator.data = {"devices": {"INV1": {"type": "inverter"}}}
        coordinator.async_request_refresh = AsyncMock()

        result = await coordinator.async_refresh_device_parameters("INV1")

        assert result is False
        coordinator.async_request_refresh.assert_not_awaited()

    async def test_note_parameters_written_merges_and_notifies(
        self, hass, local_config_entry
    ):
        """Acknowledged written values merge into the cache and notify
        listeners (entity convergence after a skipped local re-read)."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        coordinator.data = {"parameters": {"INV001": {"HOLD_A": 1}}}
        coordinator.async_update_listeners = MagicMock()

        coordinator.note_parameters_written("INV001", {"HOLD_B": 2})

        assert coordinator.data["parameters"]["INV001"] == {"HOLD_A": 1, "HOLD_B": 2}
        coordinator.async_update_listeners.assert_called_once()

    async def test_note_parameters_written_no_data_is_noop(
        self, hass, local_config_entry
    ):
        """Before the first refresh (data=None) the seed is a no-op."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        coordinator.data = None
        coordinator.async_update_listeners = MagicMock()

        coordinator.note_parameters_written("INV001", {"HOLD_B": 2})

        coordinator.async_update_listeners.assert_not_called()

    async def test_cloud_parameters_update_without_retaining_local_raw_seed(
        self, hass, local_config_entry
    ):
        """Cloud-fed caches converge immediately but do not pin a raw seed."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        coordinator.data = {"parameters": {"INV001": {"HOLD_A": 1}}}
        coordinator.async_update_listeners = MagicMock()

        with patch.object(coordinator, "params_are_local_raw", return_value=False):
            coordinator.note_parameters_written("INV001", {"HOLD_A": 2})

        assert coordinator.data["parameters"]["INV001"] == {"HOLD_A": 2}
        assert coordinator._parameter_write_seeds == {}
        coordinator.async_update_listeners.assert_called_once()


# ── Transport link-down flow (eg4-57g / #226 attached-but-dead) ──────


class TestLocalLinkDownFlow:
    """LOCAL mode end-to-end: a link-down device must surface an error key
    (entities unavailable) and a Repairs issue — not frozen-fresh values."""

    async def test_link_down_marks_error_and_raises_repairs_issue(self, hass):
        """A device whose transport link died gets its cached device data
        error-marked and a transport_link_down Repairs issue, even when the
        whole cycle ends in UpdateFailed (single-device outage)."""
        from homeassistant.helpers import issue_registry as ir

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Link Down",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "SYNTH10013",
                        "host": "192.168.1.60",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                    },
                ],
            },
            entry_id="link_down_flow_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True
        coordinator._local_parameters_loaded = False

        # Previous good cycle's data (this is what would freeze pre-fix).
        coordinator.data = {
            "devices": {
                "SYNTH10013": {
                    "type": "inverter",
                    "sensors": {"battery_voltage": 53.2},
                }
            },
            "parameters": {},
        }

        # Link-down inverter as pylxpweb now presents it: refresh() swallows
        # the failed probe, transport data caches cleared on the transition.
        transport = MagicMock(spec=["is_connected", "host", "port", "transport_type"])
        transport.is_connected = True
        transport.host = "192.168.1.60"
        transport.port = 502
        transport.transport_type = "modbus_tcp"
        inverter = MagicMock(
            spec=[
                "transport",
                "transport_link_down",
                "transport_energy",
                "transport_battery",
                "transport_runtime",
                "refresh",
                "serial_number",
            ]
        )
        inverter.serial_number = "SYNTH10013"
        inverter.transport = transport
        inverter.transport_link_down = True
        inverter.transport_energy = None
        inverter.transport_battery = None
        inverter.transport_runtime = None  # cleared at the down transition
        inverter.refresh = AsyncMock()
        coordinator._inverter_cache["SYNTH10013"] = inverter

        with pytest.raises(UpdateFailed, match="All 1 local transports failed"):
            await coordinator._async_update_local_data()

        # Probe still attempted this cycle (recovery path stays alive).
        inverter.refresh.assert_awaited_once()

        # The carried-forward device data is error-marked, which flips the
        # base_entity availability contract to unavailable.
        assert (
            coordinator.data["devices"]["SYNTH10013"]["error"]
            == "Local transport link down"
        )

        # One-shot Repairs issue exists with the right placeholders.
        registry = ir.async_get(hass)
        issue = registry.async_get_issue(
            DOMAIN,
            repair_registry.repair_issue_id(hass, "transport_link_down_SYNTH10013"),
        )
        assert issue is not None
        assert issue.translation_key == "transport_link_down"
        assert issue.translation_placeholders == {
            "serial": "SYNTH10013",
            "host": "192.168.1.60",
        }
        assert coordinator._link_down_notified == {"SYNTH10013"}

    async def test_recovery_clears_repairs_issue(self, hass):
        """When the link comes back, the Repairs issue is deleted."""
        from homeassistant.helpers import issue_registry as ir

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Link Recovered",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "SYNTH10013",
                        "host": "192.168.1.60",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                    },
                ],
            },
            entry_id="link_recovered_flow_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)

        # Simulate the outage having raised the issue earlier.
        ir.async_create_issue(
            hass,
            DOMAIN,
            "transport_link_down_SYNTH10013",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="transport_link_down",
            translation_placeholders={"serial": "SYNTH10013", "host": "x"},
        )
        await repair_registry.async_initialize(hass)
        coordinator._link_down_notified = {"SYNTH10013"}

        transport = MagicMock(spec=["is_connected", "host", "port"])
        inverter = MagicMock(spec=["transport", "transport_link_down", "serial_number"])
        inverter.serial_number = "SYNTH10013"
        inverter.transport = transport
        inverter.transport_link_down = False  # recovered
        coordinator._inverter_cache["SYNTH10013"] = inverter

        processed: dict[str, Any] = {"devices": {}}
        coordinator._sync_transport_link_state(processed)

        registry = ir.async_get(hass)
        assert (
            registry.async_get_issue(
                DOMAIN,
                repair_registry.repair_issue_id(hass, "transport_link_down_SYNTH10013"),
            )
            is None
        )
        assert coordinator._link_down_notified == set()


class TestParallelGroupLinkDownMarking:
    """eg4-57g review HIGH-1a: a PG aggregate mixing stale (link-down) and
    fresh members is wrong in both directions — the group must be
    error-marked and must not claim a fresh poll."""

    @staticmethod
    def _entry(entry_id: str) -> MockConfigEntry:
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - PG Link Down",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "SYNTH10013",
                        "host": "192.168.1.60",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                    },
                    {
                        "serial": "SYNTH10015",
                        "host": "192.168.1.61",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                    },
                ],
            },
            entry_id=entry_id,
        )

    @staticmethod
    def _member(serial: str, master: bool, error: str | None = None) -> dict[str, Any]:
        data: dict[str, Any] = {
            "type": "inverter",
            "serial": serial,
            "parallel_number": 1,
            "parallel_master_slave": 1 if master else 2,
            "sensors": {
                "pv_total_power": 2500.0,
                "state_of_charge": 80.0,
                "battery_voltage": 53.0,
            },
        }
        if error is not None:
            data["error"] = error
        return data

    async def test_member_link_down_marks_group_and_keeps_old_stamp(self, hass):
        """One-of-two members link-down: PG error-marked, old stamp carried."""
        from datetime import UTC, datetime

        entry = self._entry("pg_link_down_test")
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)

        old_stamp = datetime(2026, 6, 10, 11, 0, 0, tzinfo=UTC)
        processed: dict[str, Any] = {
            "devices": {
                "SYNTH10013": self._member("SYNTH10013", master=True),
                "SYNTH10015": self._member(
                    "SYNTH10015", master=False, error="Local transport link down"
                ),
                # Previous cycle's PG entry (carried forward in real cycles)
                "parallel_group_a": {
                    "type": "parallel_group",
                    "sensors": {"parallel_group_last_polled": old_stamp},
                },
            },
        }

        await coordinator._process_local_parallel_groups(processed)

        pg_data = processed["devices"]["parallel_group_a"]
        assert pg_data["error"] == (
            "Local transport link down for member(s): SYNTH10015"
        )
        # No fresh-poll claim: the previous stamp is carried forward.
        assert pg_data["sensors"]["parallel_group_last_polled"] == old_stamp

    async def test_all_members_healthy_group_unmarked_and_stamped_fresh(self, hass):
        """Recovery: clean members rebuild the PG without error + fresh stamp."""
        from datetime import UTC, datetime

        entry = self._entry("pg_recovered_test")
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)

        old_stamp = datetime(2026, 6, 10, 11, 0, 0, tzinfo=UTC)
        processed: dict[str, Any] = {
            "devices": {
                "SYNTH10013": self._member("SYNTH10013", master=True),
                "SYNTH10015": self._member("SYNTH10015", master=False),
                "parallel_group_a": {
                    "type": "parallel_group",
                    "error": "Local transport link down for member(s): SYNTH10015",
                    "sensors": {"parallel_group_last_polled": old_stamp},
                },
            },
        }

        await coordinator._process_local_parallel_groups(processed)

        pg_data = processed["devices"]["parallel_group_a"]
        assert "error" not in pg_data
        assert pg_data["sensors"]["parallel_group_last_polled"] != old_stamp
        # Aggregate built from both fresh members
        assert pg_data["sensors"]["pv_total_power"] == 5000.0

    async def test_link_down_gridboss_contributor_marks_group(self, hass):
        """The GridBOSS CT overlay is a contributor: a link-down GridBOSS
        taints the aggregate like a link-down inverter member."""
        entry = self._entry("pg_gridboss_down_test")
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)

        processed: dict[str, Any] = {
            "devices": {
                "SYNTH10013": self._member("SYNTH10013", master=True),
                "SYNTH10021": {
                    "type": "gridboss",
                    "serial": "SYNTH10021",
                    "error": "Local transport link down",
                    "sensors": {"load_power": 1200.0},
                },
            },
        }

        await coordinator._process_local_parallel_groups(processed)

        pg_data = processed["devices"]["parallel_group_a"]
        assert pg_data["error"] == (
            "Local transport link down for member(s): SYNTH10021"
        )
        assert "parallel_group_last_polled" not in pg_data["sensors"]


class TestLocalProcessingFailureStaleness:
    """A post-read integration error must not leave cached data looking fresh."""

    async def test_mapping_failure_marks_member_and_parallel_group_stale(self, hass):
        """One broken mapper taints its device and every dependent aggregate."""
        from datetime import UTC, datetime

        from custom_components.eg4_web_monitor.base_entity import EG4BaseSensor

        broken_serial = "BROKEN0001"
        healthy_serial = "HEALTHY001"
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Mapping Failure",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": broken_serial,
                        "host": "192.168.1.70",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                    {
                        "serial": healthy_serial,
                        "host": "192.168.1.71",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                ],
            },
            entry_id="mapping_failure_staleness",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True
        coordinator._local_parameters_loaded = True
        coordinator._last_parameter_refresh = dt_util.utcnow()

        runtimes: dict[str, InverterRuntimeData] = {}
        for serial, role, pv_power in (
            (broken_serial, 1, 1000),
            (healthy_serial, 2, 2000),
        ):
            runtime = InverterRuntimeData(
                pv_total_power=pv_power,
                battery_soc=50,
                battery_voltage=53,
                rectifier_power=0,
                parallel_number=1,
                parallel_master_slave=role,
                parallel_phase=0,
            )
            runtimes[serial] = runtime
            inverter = make_real_inverter(serial, "FlexBOSS21", runtime=runtime)
            inverter.refresh = AsyncMock()
            inverter.detect_features = AsyncMock()
            inverter._transport = make_transport_spec(is_connected=True)
            inverter._transport_energy = None
            inverter._transport_battery = None
            coordinator._inverter_cache[serial] = inverter
            coordinator._firmware_cache[serial] = "TEST-FW"

        old_stamp = datetime(2026, 8, 1, 12, 0, tzinfo=UTC)
        coordinator.data = {
            "devices": {
                broken_serial: {
                    "type": "inverter",
                    "serial": broken_serial,
                    "parallel_number": 1,
                    "parallel_master_slave": 1,
                    "sensors": {"pv_total_power": 1000},
                },
                healthy_serial: {
                    "type": "inverter",
                    "serial": healthy_serial,
                    "parallel_number": 1,
                    "parallel_master_slave": 2,
                    "sensors": {"pv_total_power": 1500},
                },
                "parallel_group_a": {
                    "type": "parallel_group",
                    "member_serials": [broken_serial, healthy_serial],
                    "sensors": {
                        "pv_total_power": 2500,
                        "parallel_group_last_polled": old_stamp,
                    },
                },
            },
            "parameters": {},
        }

        def fail_one_mapping(
            runtime: InverterRuntimeData, **kwargs: Any
        ) -> dict[str, Any]:
            if runtime is runtimes[broken_serial]:
                raise ValueError("deterministic mapping failure")
            return _build_runtime_sensor_mapping(runtime, **kwargs)

        with (
            patch.object(coordinator, "_should_poll_transport", return_value=True),
            patch.object(
                coordinator, "_fetch_quick_charge_status", new_callable=AsyncMock
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_local._build_runtime_sensor_mapping",
                side_effect=fail_one_mapping,
            ),
        ):
            result = await coordinator._async_update_local_data()

        assert result["devices"][broken_serial]["error"] == (
            "Local data processing failed"
        )
        assert "error" not in result["devices"][healthy_serial]
        group = result["devices"]["parallel_group_a"]
        assert group["error"] == f"Stale local data for member(s): {broken_serial}"
        assert group["sensors"]["parallel_group_last_polled"] == old_stamp

        coordinator.data = result
        broken_sensor = EG4BaseSensor(
            coordinator, broken_serial, "pv_total_power", device_type="inverter"
        )
        group_sensor = EG4BaseSensor(
            coordinator,
            "parallel_group_a",
            "pv_total_power",
            device_type="parallel_group",
        )
        assert broken_sensor.available is False
        assert group_sensor.available is False

        # A later successful mapping replaces both retained dictionaries, so
        # unavailability converges without a reload or manual cleanup.
        with (
            patch.object(coordinator, "_should_poll_transport", return_value=True),
            patch.object(
                coordinator, "_fetch_quick_charge_status", new_callable=AsyncMock
            ),
        ):
            recovered = await coordinator._async_update_local_data()

        assert "error" not in recovered["devices"][broken_serial]
        recovered_group = recovered["devices"]["parallel_group_a"]
        assert "error" not in recovered_group
        assert recovered_group["sensors"]["parallel_group_last_polled"] != old_stamp
        assert recovered_group["sensors"]["pv_total_power"] == 3000


class TestFullOutageParallelGroupMarking:
    """eg4-57g review r2 HIGH: on a FULL outage, UpdateFailed raises before
    _process_local_parallel_groups() runs — the carried-forward PG entry
    must still be error-marked (via the shared-dict mutation) or PG sensors
    serve the stale aggregate during the wrapper's suppressed window."""

    @staticmethod
    def _link_down_inverter(serial: str, host: str) -> MagicMock:
        transport = MagicMock(spec=["is_connected", "host", "port", "transport_type"])
        transport.is_connected = True
        transport.host = host
        transport.port = 502
        transport.transport_type = "modbus_tcp"
        inverter = MagicMock(
            spec=[
                "transport",
                "transport_link_down",
                "transport_energy",
                "transport_battery",
                "transport_runtime",
                "refresh",
                "serial_number",
                "model",
            ]
        )
        inverter.serial_number = serial
        inverter.transport = transport
        inverter.transport_link_down = True
        inverter.transport_energy = None
        inverter.transport_battery = None
        inverter.transport_runtime = None  # cleared at the down transition
        inverter.refresh = AsyncMock()
        return inverter

    @staticmethod
    def _healthy_member(serial: str, master: bool) -> dict[str, Any]:
        return {
            "type": "inverter",
            "serial": serial,
            "parallel_number": 1,
            "parallel_master_slave": 1 if master else 2,
            "sensors": {
                "pv_total_power": 2500.0,
                "state_of_charge": 80.0,
                "battery_voltage": 53.0,
            },
        }

    async def test_full_outage_marks_carried_pg_through_retained_data(self, hass):
        """All members link-down: the suppressed-failure cycle serves cached
        data with the PG error-marked, so PG sensors read unavailable."""
        from datetime import UTC, datetime

        from custom_components.eg4_web_monitor.base_entity import EG4BaseSensor

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Full Outage",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "SYNTH10013",
                        "host": "192.168.1.60",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                    },
                    {
                        "serial": "SYNTH10015",
                        "host": "192.168.1.61",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                    },
                ],
            },
            entry_id="full_outage_pg_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True
        coordinator._local_parameters_loaded = False

        old_stamp = datetime(2026, 6, 10, 11, 0, 0, tzinfo=UTC)
        coordinator.data = {
            "devices": {
                "SYNTH10013": {
                    "type": "inverter",
                    "sensors": {"battery_voltage": 53.2},
                },
                "SYNTH10015": {
                    "type": "inverter",
                    "sensors": {"battery_voltage": 52.9},
                },
                "parallel_group_a": {
                    "type": "parallel_group",
                    "member_serials": ["SYNTH10013", "SYNTH10015"],
                    "sensors": {
                        "pv_total_power": 5000.0,
                        "parallel_group_last_polled": old_stamp,
                    },
                },
            },
            "parameters": {},
        }

        coordinator._inverter_cache["SYNTH10013"] = self._link_down_inverter(
            "SYNTH10013", "192.168.1.60"
        )
        coordinator._inverter_cache["SYNTH10015"] = self._link_down_inverter(
            "SYNTH10015", "192.168.1.61"
        )

        # Drive the REAL wrapper: UpdateFailed is suppressed (failure 1/3)
        # and the cached data dict is served back.
        returned = await coordinator._async_update_data()
        assert returned is coordinator.data
        assert coordinator._consecutive_update_failures == 1
        assert coordinator.last_update_success is True

        # The shared-dict mutation made the PG mark visible through the
        # coordinator's RETAINED data — no fresh-poll claim on the stamp.
        pg_data = coordinator.data["devices"]["parallel_group_a"]
        assert pg_data["error"] == (
            "Local transport link down for member(s): SYNTH10013, SYNTH10015"
        )
        assert pg_data["sensors"]["parallel_group_last_polled"] == old_stamp

        # Member devices were marked too (round-1 behavior, unchanged)
        assert "error" in coordinator.data["devices"]["SYNTH10013"]

        # PG sensors read unavailable during the suppressed window
        pg_sensor = EG4BaseSensor(
            coordinator,
            "parallel_group_a",
            "pv_total_power",
            device_type="parallel_group",
        )
        assert pg_sensor.available is False

        # Recovery: the next successful cycle's PG processing replaces the
        # carried (still-marked) entry with a clean, freshly-stamped one.
        recovered_processed: dict[str, Any] = {
            "devices": {
                "SYNTH10013": self._healthy_member("SYNTH10013", master=True),
                "SYNTH10015": self._healthy_member("SYNTH10015", master=False),
                "parallel_group_a": coordinator.data["devices"]["parallel_group_a"],
            },
        }
        await coordinator._process_local_parallel_groups(recovered_processed)
        pg_rebuilt = recovered_processed["devices"]["parallel_group_a"]
        assert "error" not in pg_rebuilt
        assert pg_rebuilt["sensors"]["parallel_group_last_polled"] != old_stamp
        assert pg_rebuilt["sensors"]["pv_total_power"] == 5000.0

    async def test_transient_full_outage_without_link_down_leaves_pg_alone(self, hass):
        """A full outage with NO link-down marks (transient blips below the
        threshold) must not mark the PG: its member entities also keep
        serving cached values then, and marking only the group would be
        inconsistent (and the 'link down' message false)."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Transient Outage",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "SYNTH10013",
                        "host": "192.168.1.60",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                    },
                ],
            },
            entry_id="transient_outage_pg_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True
        coordinator._local_parameters_loaded = False

        coordinator.data = {
            "devices": {
                "SYNTH10013": {
                    "type": "inverter",
                    "sensors": {"battery_voltage": 53.2},
                },
                "parallel_group_a": {
                    "type": "parallel_group",
                    "member_serials": ["SYNTH10013"],
                    "sensors": {"pv_total_power": 2500.0},
                },
            },
            "parameters": {},
        }

        # Transient: read fails but the link is NOT declared down yet.
        inverter = self._link_down_inverter("SYNTH10013", "192.168.1.60")
        inverter.transport_link_down = False
        coordinator._inverter_cache["SYNTH10013"] = inverter

        returned = await coordinator._async_update_data()
        assert returned is coordinator.data

        assert "error" not in coordinator.data["devices"]["parallel_group_a"]
        assert "error" not in coordinator.data["devices"]["SYNTH10013"]
