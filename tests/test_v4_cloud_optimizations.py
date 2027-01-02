"""Tests for v4 Cloud API optimizations in eg4_web_monitor."""

from __future__ import annotations

from datetime import timedelta
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor.cloud_requests import SharedCloudRequestBudget
from custom_components.eg4_web_monitor.const import (
    CONF_BASE_URL,
    CONF_CONNECTION_TYPE,
    CONF_HTTP_POLLING_INTERVAL,
    CONF_LOCAL_TRANSPORTS,
    CONF_PLANT_ID,
    CONNECTION_TYPE_HTTP,
    CONNECTION_TYPE_HYBRID,
    DEFAULT_BASE_URL,
    DOMAIN,
)
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator


class TestTieredCloudCacheTTLs:
    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    def test_tiered_ttls_at_30s_poll_interval(
        self, _mock_aiohttp: Any, _mock_client_cls: Any, hass: HomeAssistant
    ) -> None:
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=3,
            minor_version=2,
            data={
                CONF_USERNAME: "test_user",
                CONF_PASSWORD: "test_password",
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_HTTP,
                CONF_PLANT_ID: "12345",
                CONF_BASE_URL: DEFAULT_BASE_URL,
            },
            options={CONF_HTTP_POLLING_INTERVAL: 30},
        )
        entry.add_to_hass(hass)
        co = EG4DataUpdateCoordinator(hass, entry)
        assert co.client is not None
        co.client._cache_ttl_config = {}
        co._align_client_cache_with_http_interval()

        ttls = co.client._cache_ttl_config
        # Fast real-time tier stays at 30s
        assert ttls["inverter_runtime"] == timedelta(seconds=30)
        assert ttls["midbox_runtime"] == timedelta(seconds=30)
        # Medium tier >= 60s
        assert ttls["battery_info"] == timedelta(seconds=60)
        assert ttls["quick_charge_status"] == timedelta(seconds=60)
        # Slow energy tier >= 180s
        assert ttls["inverter_energy"] == timedelta(seconds=180)
        # Parameter tier >= 120s
        assert ttls["parameter_read"] == timedelta(seconds=120)


class TestTargetedCloudPostWriteReadback:
    @pytest.mark.asyncio
    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_cloud_post_write_reads_only_targeted_register_span(
        self, _mock_aiohttp: Any, _mock_client_cls: Any, hass: HomeAssistant
    ) -> None:
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=3,
            minor_version=2,
            data={
                CONF_USERNAME: "test_user",
                CONF_PASSWORD: "test_password",
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_HTTP,
                CONF_PLANT_ID: "12345",
                CONF_BASE_URL: DEFAULT_BASE_URL,
            },
            options={},
        )
        entry.add_to_hass(hass)
        co = EG4DataUpdateCoordinator(hass, entry)
        assert co.client is not None

        mock_resp = MagicMock()
        mock_resp.parameters = {"HOLD_AC_CHARGE_SOC_LIMIT": "85"}
        co.client.api.control.read_parameters = AsyncMock(return_value=mock_resp)
        co.async_refresh_device_parameters = AsyncMock(return_value=True)  # type: ignore[method-assign]

        inv_stub = MagicMock()
        inv_stub.parameters = {"HOLD_AC_CHARGE_SOC_LIMIT": "80"}
        co._inverter_cache = {"1000000001": inv_stub}
        co.data = {
            "devices": {"1000000001": {"type": "inverter"}},
            "parameters": {"1000000001": {"HOLD_AC_CHARGE_SOC_LIMIT": "80"}},
        }

        ok = await co.async_refresh_register_targets("1000000001", (67,))
        assert ok is True
        # 1 targeted read of register 67 (count 1) instead of 3×127 full sweep
        co.client.api.control.read_parameters.assert_awaited_once_with(
            "1000000001", 67, 1, use_cache=False
        )
        co.async_refresh_device_parameters.assert_not_awaited()
        assert co.data["parameters"]["1000000001"]["HOLD_AC_CHARGE_SOC_LIMIT"] == "85"
        assert inv_stub.parameters["HOLD_AC_CHARGE_SOC_LIMIT"] == "85"
        await co.async_shutdown()


class TestTokenBucketCloudPacer:
    @pytest.mark.asyncio
    async def test_token_bucket_allows_burst_and_paces_overflow(self) -> None:
        budget = SharedCloudRequestBudget.local(limit=4, rate_per_sec=20.0, burst=2)
        start = time.monotonic()
        # First 2 acquisitions consume burst immediately (~0s)
        for _ in range(2):
            await budget.async_acquire()
            budget.release_slot()
        burst_elapsed = time.monotonic() - start
        assert burst_elapsed < 0.05

        # Next 2 acquisitions must pace at 20 req/s (~0.05s each -> >= 0.08s)
        pace_start = time.monotonic()
        for _ in range(2):
            await budget.async_acquire()
            budget.release_slot()
        pace_elapsed = time.monotonic() - pace_start
        assert pace_elapsed >= 0.08


class TestHybridLocalFirstStartupOrdering:
    @pytest.mark.asyncio
    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_hybrid_startup_attaches_local_before_refreshing(
        self, _mock_aiohttp: Any, _mock_client_cls: Any, hass: HomeAssistant
    ) -> None:
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=3,
            minor_version=2,
            data={
                CONF_USERNAME: "test_user",
                CONF_PASSWORD: "test_password",
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_HYBRID,
                CONF_PLANT_ID: "12345",
                CONF_BASE_URL: DEFAULT_BASE_URL,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "transport_type": "modbus_tcp",
                        "serial": "1000000001",
                        "host": "192.0.2.10",
                        "port": 502,
                    }
                ],
            },
            options={},
        )
        entry.add_to_hass(hass)
        co = EG4DataUpdateCoordinator(hass, entry)
        assert co.client is not None
        co.client._cache_ttl_config = {}
        call_order: list[str] = []

        fake_station = MagicMock()
        fake_station.all_inverters = []
        fake_station.all_mid_devices = []
        fake_station.refresh_all_data = AsyncMock()

        async def _fake_load(
            client: Any, plant_id: int, *, warm_caches: bool = True
        ) -> Any:
            call_order.append(f"load(warm={warm_caches})")
            assert "inverter_runtime" in client._cache_ttl_config
            return fake_station

        async def _fake_attach() -> None:
            call_order.append("attach_local")
            co._local_transports_attached = True

        async def _fake_refresh(*, include_mid: bool = True) -> None:
            call_order.append(f"refresh_devices(mid={include_mid})")

        co._attach_local_transports_to_station = _fake_attach  # type: ignore[method-assign]
        co._refresh_station_devices = _fake_refresh  # type: ignore[method-assign]
        co._process_station_data = AsyncMock(
            return_value={"devices": {}, "parameters": {}}
        )  # type: ignore[method-assign]
        co._should_refresh_parameters = MagicMock(return_value=False)  # type: ignore[method-assign]
        co._should_sync_dst = MagicMock(return_value=False)  # type: ignore[method-assign]

        with patch(
            "custom_components.eg4_web_monitor.coordinator_http.Station.load",
            side_effect=_fake_load,
        ):
            await co._async_update_http_data()

        assert call_order == [
            "load(warm=False)",
            "attach_local",
            "refresh_devices(mid=True)",
        ]
        fake_station.refresh_all_data.assert_not_awaited()
        await co.async_shutdown()
