"""Tests for the v4 unified local-first ControlWriteEngine & DeviceProfile guards."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError
from pylxpweb.devices.inverters._features import InverterFamily
from pylxpweb.exceptions import WrongDeviceKindError
from pylxpweb.schema import resolve_profile

from custom_components.eg4_web_monitor.const import TELEMETRY_TIER_REGISTER_EVIDENCE
from custom_components.eg4_web_monitor.telemetry import (
    EG4TelemetryPipeline,
    TelemetryConfig,
)
from custom_components.eg4_web_monitor.write_engine import ControlWriteEngine


class TestControlWriteEngine:
    @pytest.mark.asyncio
    async def test_hybrid_executes_local_first_with_verify_and_span(self) -> None:
        telemetry = EG4TelemetryPipeline(
            None,
            TelemetryConfig(tier=TELEMETRY_TIER_REGISTER_EVIDENCE),
        )
        engine = ControlWriteEngine(telemetry=telemetry)
        profile = resolve_profile(type_code=2092, firmware_version="FAAB-2727")

        reads = [80, 100]

        async def read_raw(addr: int) -> int | None:
            assert addr == 101
            return reads.pop(0)

        local_write = AsyncMock(return_value=True)
        cloud_write = AsyncMock(return_value=True)
        seeded: list[int] = []

        res = await engine.execute(
            serial="SN12345678",
            profile=profile,
            field_key="battery_charge_current",
            value=100,
            local_write=local_write,
            cloud_write=cloud_write,
            read_current_raw=read_raw,
            seed_cache=seeded.append,
        )

        assert res.status == "ok"
        assert res.route_used == "local"
        assert res.before_raw == 80
        assert res.after_raw == 100
        assert res.verified is True
        assert seeded == [100]
        local_write.assert_awaited_once_with(101, 100)
        cloud_write.assert_not_awaited()
        assert telemetry.queued_span_count == 1

    @pytest.mark.asyncio
    async def test_hybrid_falls_back_to_cloud_on_local_transport_error(self) -> None:
        engine = ControlWriteEngine()
        profile = resolve_profile(type_code=2092, firmware_version="FAAB-2727")

        local_write = AsyncMock(side_effect=TimeoutError("Modbus timeout"))
        cloud_write = AsyncMock(return_value=True)

        res = await engine.execute(
            serial="SN12345678",
            profile=profile,
            field_key="battery_charge_current",
            value=120,
            local_write=local_write,
            cloud_write=cloud_write,
        )

        assert res.status == "fallback_cloud"
        assert res.route_used == "cloud"
        assert res.fallback_error is not None
        local_write.assert_awaited_once_with(101, 120)
        cloud_write.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_wrong_device_kind_halts_without_cloud_fallback(self) -> None:
        engine = ControlWriteEngine()
        profile = resolve_profile(type_code=2092, firmware_version="FAAB-2727")

        local_write = AsyncMock(
            side_effect=WrongDeviceKindError("MID answered at inverter address")
        )
        cloud_write = AsyncMock(return_value=True)

        with pytest.raises(WrongDeviceKindError):
            await engine.execute(
                serial="SN12345678",
                profile=profile,
                field_key="battery_charge_current",
                value=100,
                local_write=local_write,
                cloud_write=cloud_write,
            )
        cloud_write.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_refused_and_disputed_fields_halt_without_cloud_bypass(self) -> None:
        engine = ControlWriteEngine()
        cloud_write = AsyncMock(return_value=True)
        local_write = AsyncMock(return_value=True)

        # MID GB-H225 (Remote Turn On/Off) -> REFUSED
        mid = resolve_profile(type_code=50, firmware_version="IAAB-1600")
        with pytest.raises(HomeAssistantError, match="Write refused"):
            await engine.execute(
                serial="GB12345678",
                profile=mid,
                field_key="mid_gen_remote_start",
                value=1,
                local_write=local_write,
                cloud_write=cloud_write,
            )
        local_write.assert_not_awaited()
        cloud_write.assert_not_awaited()

        # CEAA off-grid H66 disputed -> READ_ONLY, while H161 succeeds locally!
        ceaa = resolve_profile(
            family=InverterFamily.EG4_OFFGRID,
            type_code=54,
            firmware_version="ceaa-0709",
        )
        with pytest.raises(HomeAssistantError, match="Write refused"):
            await engine.execute(
                serial="54XXXXXX77",
                profile=ceaa,
                field_key="ac_charge_power",
                value=50,
                local_write=local_write,
                cloud_write=cloud_write,
            )

        res = await engine.execute(
            serial="54XXXXXX77",
            profile=ceaa,
            field_key="ac_charge_end_battery_soc",
            value=95,
            local_write=local_write,
            cloud_write=cloud_write,
        )
        assert res.status == "ok"
        assert res.route_used == "local"
        local_write.assert_awaited_once_with(161, 95)

    @pytest.mark.asyncio
    async def test_restarts_device_idempotency_skips_identical_write(self) -> None:
        from dataclasses import replace

        from pylxpweb.schema import WritePolicy

        engine = ControlWriteEngine()
        base_profile = resolve_profile(type_code=2092, firmware_version="FAAB-2727")
        # Simulate an opt-in restart-prone register to verify Stage 3 idempotency (#887)
        h112 = base_profile.fields["system_type"]
        opt_in_fields = dict(base_profile.fields)
        opt_in_fields["system_type"] = replace(h112, write_policy=WritePolicy.OPT_IN)
        profile = replace(base_profile, fields=opt_in_fields)

        local_write = AsyncMock(return_value=True)

        async def read_raw(addr: int) -> int | None:
            assert addr == 112
            return 1

        res = await engine.execute(
            serial="SN12345678",
            profile=profile,
            field_key="system_type",
            value=1,
            local_write=local_write,
            read_current_raw=read_raw,
            allow_opt_in=True,
        )
        assert res.status == "noop"
        assert res.route_used == "none"
        local_write.assert_not_awaited()
