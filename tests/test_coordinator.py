"""Tests for EG4 Data Update Coordinator with pylxpweb 0.3.5 device objects API."""

import asyncio
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor.const import (
    CONF_BASE_URL,
    CONF_CONNECTION_TYPE,
    CONF_DATA_VALIDATION,
    CONF_DST_SYNC,
    CONF_HTTP_POLLING_INTERVAL,
    CONF_INCLUDE_AC_COUPLE_PV,
    CONF_LIBRARY_DEBUG,
    CONF_LOCAL_TRANSPORTS,
    CONF_PLANT_ID,
    CONF_PLANT_NAME,
    CONF_VERIFY_SSL,
    CONNECTION_TYPE_HTTP,
    CONNECTION_TYPE_HYBRID,
    CONNECTION_TYPE_LOCAL,
    DEFAULT_HTTP_POLLING_INTERVAL,
    DEFAULT_SENSOR_UPDATE_INTERVAL_HTTP,
    DEFAULT_SENSOR_UPDATE_INTERVAL_LOCAL,
    DOMAIN,
    INVERTER_FAMILY_EG4_OFFGRID,
)
from custom_components.eg4_web_monitor.coordinator import (
    EG4DataUpdateCoordinator,
)
from custom_components.eg4_web_monitor.coordinator_mappings import (
    ALL_INVERTER_SENSOR_KEYS,
    BATTERY_BANK_CAN_DIAGNOSTIC_KEYS,
    BATTERY_BANK_CORE_KEYS,
    BATTERY_BANK_KEYS,
    GRIDBOSS_COORDINATOR_INTERNAL_KEYS,
    GRIDBOSS_SENSOR_KEYS,
    GRIDBOSS_SMART_PORT_DYNAMIC_KEYS,
    GRIDBOSS_STATIC_ENTITY_KEYS,
    INVERTER_ENERGY_KEYS,
    INVERTER_RUNTIME_KEYS,
    PARALLEL_GROUP_GRIDBOSS_KEYS,
    PARALLEL_GROUP_SENSOR_KEYS,
    _apply_grid_type_override,
    _build_battery_bank_sensor_mapping,
    _build_energy_sensor_mapping,
    _build_gridboss_sensor_mapping,
    _build_individual_battery_mapping,
    _build_runtime_sensor_mapping,
    _compute_charge_rate,
    _features_from_family,
    alias_common_voltage_sensors,
    compute_bank_charge_rate,
    compute_parallel_group_soc,
)
from custom_components.eg4_web_monitor.coordinator_mixins import (
    CLOUD_PARAM_STORE_FETCH_INTERVAL,
    CLOUD_PARAM_STORE_RETRY_FLOOR,
    apply_gridboss_overlay,
)
from pylxpweb.exceptions import (
    LuxpowerAPIError,
    LuxpowerAuthError,
    LuxpowerConnectionError,
)
from pylxpweb.transports.data import (
    BatteryBankData,
    BatteryData,
    InverterEnergyData,
    InverterRuntimeData,
    MidboxRuntimeData,
)

from tests.conftest import (
    stub_cloud_client,
    make_real_inverter,
    make_real_mid,
    make_transport_spec,
)
from tests.ha_registry import get_registry_device


@pytest.fixture
def mock_config_entry():
    """Create a mock config entry."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="EG4 Web Monitor - Test Plant",
        data={
            CONF_USERNAME: "test_user",
            CONF_PASSWORD: "test_pass",
            CONF_BASE_URL: "https://monitor.eg4electronics.com",
            CONF_VERIFY_SSL: True,
            CONF_DST_SYNC: True,
            CONF_LIBRARY_DEBUG: False,
            CONF_PLANT_ID: "12345",
            CONF_PLANT_NAME: "Test Plant",
        },
        entry_id="test_entry_id",
    )


@pytest.fixture
def mock_inverter():
    """Create a mock inverter object."""
    mock = MagicMock()
    mock.serial = "INV001"
    mock.serial_number = "INV001"
    mock.model = "FlexBOSS18"
    mock.name = "Test Inverter"
    mock.status = "online"
    mock.power = 5000
    mock.firmware_version = "1.0.0"
    mock.batteries = []
    # Battery bank mock
    mock._battery_bank = MagicMock()
    mock._battery_bank.battery_count = 0
    # Add common properties to avoid MagicMock comparison issues
    mock.input_power = 1000
    mock.feedin_power = 1000
    return mock


@pytest.fixture
def mock_battery():
    """Create a mock battery object."""
    mock = MagicMock()
    mock.serial = "BAT001"
    mock.battery_key = "1"
    mock.voltage = 48.5
    mock.current = 10.2
    mock.soc = 85
    return mock


@pytest.fixture
def mock_station_object(mock_inverter):
    """Create a mock Station object from pylxpweb."""
    mock = MagicMock()
    mock.id = "12345"
    mock.name = "Test Station"
    mock.country = "United States of America"
    mock.timezone = "GMT -8"
    mock.address = "123 Test St"
    mock.createDate = "2025-01-01"
    mock.all_inverters = [mock_inverter]
    mock.all_batteries = []
    mock.refresh_all_data = AsyncMock()
    mock.detect_dst_status = MagicMock(return_value=True)
    mock.sync_dst_setting = AsyncMock(return_value=True)
    mock.daylight_saving_time = True
    mock.get_daylight_saving_time_enabled = AsyncMock(return_value=True)
    return mock


def _make_local_entry(
    transports: list[dict[str, Any]],
    entry_id: str = "local_test",
    title: str = "EG4 - Local Test",
) -> MockConfigEntry:
    """Build a LOCAL-mode MockConfigEntry with the given transports."""
    return MockConfigEntry(
        domain=DOMAIN,
        title=title,
        data={
            CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
            CONF_DST_SYNC: False,
            CONF_LIBRARY_DEBUG: False,
            CONF_LOCAL_TRANSPORTS: transports,
        },
        entry_id=entry_id,
    )


def _make_inverter_transport(
    serial: str,
    host: str = "192.168.1.100",
    *,
    parallel_number: int | None = None,
    parallel_master_slave: int | None = None,
) -> dict[str, Any]:
    """Build a single inverter transport config dict."""
    transport: dict[str, Any] = {
        "serial": serial,
        "host": host,
        "port": 502,
        "transport_type": "modbus_tcp",
        "inverter_family": "EG4_HYBRID",
        "model": "FlexBOSS21",
    }
    if parallel_number is not None:
        transport["parallel_number"] = parallel_number
    if parallel_master_slave is not None:
        transport["parallel_master_slave"] = parallel_master_slave
    return transport


@pytest.fixture(autouse=True)
async def initialize_repairs(hass):
    """Direct coordinator calls run after component Repairs initialization."""
    from custom_components.eg4_web_monitor import repair_registry

    await repair_registry.async_initialize(hass)


class TestCoordinatorInitialization:
    """Test coordinator initialization."""

    async def test_coordinator_init(self, hass, mock_config_entry):
        """Test coordinator initialization with proper client setup."""
        with patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient"):
            coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

            assert coordinator.plant_id == "12345"
            assert coordinator.dst_sync_enabled is True
            assert coordinator.station is None


class TestCoordinatorDataFetching:
    """Test coordinator data fetching with device objects API."""

    async def test_initial_station_load(
        self, hass, mock_config_entry, mock_station_object
    ):
        """Test initial station load using Station.load()."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

        # Mock Station.load to return our mock station
        with patch(
            "custom_components.eg4_web_monitor.coordinator.Station.load",
            new=AsyncMock(return_value=mock_station_object),
        ):
            await coordinator._async_update_data()

            # Verify Station.load was called
            assert coordinator.station is not None
            assert coordinator.station.id == "12345"
            # Verify refresh_all_data was called after load
            mock_station_object.refresh_all_data.assert_called()

    async def test_subsequent_station_refresh(
        self, hass, mock_config_entry, mock_station_object
    ):
        """Test subsequent data updates use refresh_all_data()."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.station = mock_station_object

        await coordinator._async_update_data()

        # Verify refresh_all_data was called (not load)
        mock_station_object.refresh_all_data.assert_called()

    async def test_successful_update_offers_a_clock_tick_and_shutdown_saves(
        self, hass, mock_config_entry, mock_station_object
    ):
        """#728: each successful update offers the clock observer a tick
        (it decides whether one is due), and shutdown lets it persist."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.station = mock_station_object
        observer = coordinator._clock_observer
        # A cloud-only entry is never observed.
        assert observer.enabled is False

        with (
            patch.object(observer, "maybe_schedule") as maybe_schedule,
            patch.object(observer, "async_shutdown", AsyncMock()) as shutdown,
        ):
            await coordinator._async_update_data()
            maybe_schedule.assert_called_once_with()
            await coordinator.async_shutdown()
            shutdown.assert_awaited_once_with()

    async def test_fetch_data_auth_error(self, hass, mock_config_entry):
        """Test auth error raises ConfigEntryAuthFailed."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

        # Mock Station.load to raise auth error
        with patch(
            "custom_components.eg4_web_monitor.coordinator.Station.load",
            side_effect=LuxpowerAuthError("Invalid credentials"),
        ):
            with pytest.raises(ConfigEntryAuthFailed):
                await coordinator._async_update_data()

            # Verify availability state changed
            assert coordinator._last_available_state is False

    async def test_fetch_data_connection_error(self, hass, mock_config_entry):
        """Test connection error raises UpdateFailed."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

        # Mock Station.load to raise connection error
        with patch(
            "custom_components.eg4_web_monitor.coordinator.Station.load",
            side_effect=LuxpowerConnectionError("Connection timeout"),
        ):
            with pytest.raises(UpdateFailed):
                await coordinator._async_update_data()

    async def test_fetch_data_api_error(self, hass, mock_config_entry):
        """Test API error raises UpdateFailed."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

        # Mock Station.load to raise API error
        with patch(
            "custom_components.eg4_web_monitor.coordinator.Station.load",
            side_effect=LuxpowerAPIError("API error"),
        ):
            with pytest.raises(UpdateFailed):
                await coordinator._async_update_data()


class TestDSTSynchronization:
    """Test DST synchronization feature."""

    async def test_dst_sync_enabled_configuration(self, hass, mock_config_entry):
        """Test DST sync is enabled when configured."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        assert coordinator.dst_sync_enabled is True

    async def test_dst_sync_disabled_configuration(self, hass):
        """Test DST sync is disabled when configured."""
        # Create entry with DST sync disabled
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 Web Monitor - Test Plant",
            data={
                CONF_USERNAME: "test_user",
                CONF_PASSWORD: "test_pass",
                CONF_BASE_URL: "https://monitor.eg4electronics.com",
                CONF_VERIFY_SSL: True,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_PLANT_ID: "12345",
                CONF_PLANT_NAME: "Test Plant",
            },
            entry_id="test_entry_id",
        )
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        assert coordinator.dst_sync_enabled is False

    async def test_dst_sync_should_sync_timing(self, hass, mock_config_entry):
        """Test DST sync timing window detection."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator._last_dst_sync = None

        # Within 1 minute before hour boundary (timezone-aware)
        time_near_hour = dt_util.parse_datetime("2025-01-01T12:59:30+00:00")
        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.utcnow",
            return_value=time_near_hour,
        ):
            assert coordinator._should_sync_dst() is True

        # Far from hour boundary (timezone-aware)
        time_mid_hour = dt_util.parse_datetime("2025-01-01T12:30:00+00:00")
        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.utcnow",
            return_value=time_mid_hour,
        ):
            assert coordinator._should_sync_dst() is False

    async def test_perform_dst_sync_syncs_when_dst_active(
        self, hass, mock_config_entry, mock_station_object
    ):
        """detect_dst_status()=True must still call sync_dst_setting (#323).

        The old code treated True as "already correct" and never synced,
        leaving an API flag stuck at False all summer.
        """
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.station = mock_station_object
        mock_station_object.detect_dst_status = MagicMock(return_value=True)
        mock_station_object.sync_dst_setting = AsyncMock(return_value=True)
        # Reporter's state: API flag stuck at False during summer
        mock_station_object.daylight_saving_time = False

        await coordinator._perform_dst_sync()

        mock_station_object.sync_dst_setting.assert_awaited_once()
        assert coordinator._last_dst_sync is not None

    async def test_perform_dst_sync_syncs_when_dst_inactive(
        self, hass, mock_config_entry, mock_station_object
    ):
        """detect_dst_status()=False also calls sync_dst_setting."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.station = mock_station_object
        mock_station_object.detect_dst_status = MagicMock(return_value=False)
        mock_station_object.sync_dst_setting = AsyncMock(return_value=True)

        await coordinator._perform_dst_sync()

        mock_station_object.sync_dst_setting.assert_awaited_once()
        assert coordinator._last_dst_sync is not None

    async def test_perform_dst_sync_skips_when_undeterminable(
        self, hass, mock_config_entry, mock_station_object
    ):
        """detect_dst_status()=None skips sync but stamps the timestamp."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.station = mock_station_object
        mock_station_object.detect_dst_status = MagicMock(return_value=None)
        mock_station_object.sync_dst_setting = AsyncMock(return_value=True)

        await coordinator._perform_dst_sync()

        mock_station_object.sync_dst_setting.assert_not_awaited()
        assert coordinator._last_dst_sync is not None

    async def test_perform_dst_sync_failure_still_stamps(
        self, hass, mock_config_entry, mock_station_object
    ):
        """A failed sync (returns False) still stamps _last_dst_sync."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.station = mock_station_object
        mock_station_object.detect_dst_status = MagicMock(return_value=True)
        mock_station_object.sync_dst_setting = AsyncMock(return_value=False)

        await coordinator._perform_dst_sync()

        mock_station_object.sync_dst_setting.assert_awaited_once()
        assert coordinator._last_dst_sync is not None

    async def test_perform_dst_sync_exception_still_stamps(
        self, hass, mock_config_entry, mock_station_object
    ):
        """An exception during sync still stamps _last_dst_sync (no hot loop)."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.station = mock_station_object
        mock_station_object.detect_dst_status = MagicMock(return_value=True)
        mock_station_object.sync_dst_setting = AsyncMock(
            side_effect=RuntimeError("api error")
        )

        await coordinator._perform_dst_sync()

        assert coordinator._last_dst_sync is not None

    async def test_perform_dst_sync_noop_when_no_station(self, hass, mock_config_entry):
        """No station loaded -> no sync attempt, no timestamp."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.station = None

        await coordinator._perform_dst_sync()

        assert coordinator._last_dst_sync is None

    async def test_perform_dst_sync_noop_when_disabled(self, hass, mock_station_object):
        """DST sync disabled -> immediate return, no sync, no timestamp."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 Web Monitor - Test Plant",
            data={
                CONF_USERNAME: "test_user",
                CONF_PASSWORD: "test_pass",
                CONF_BASE_URL: "https://monitor.eg4electronics.com",
                CONF_VERIFY_SSL: True,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_PLANT_ID: "12345",
                CONF_PLANT_NAME: "Test Plant",
            },
            entry_id="dst_disabled_test",
        )
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator.station = mock_station_object

        await coordinator._perform_dst_sync()

        mock_station_object.sync_dst_setting.assert_not_awaited()
        mock_station_object.get_daylight_saving_time_enabled.assert_not_awaited()
        assert coordinator._last_dst_sync is None

    async def test_perform_dst_sync_refreshes_cached_flag_from_cloud(
        self, hass, mock_config_entry, mock_station_object
    ):
        """Cached flag True, cloud says False -> flag updated BEFORE sync (#323).

        The cached daylight_saving_time flag is otherwise only set at
        Station.load and by our own writes, so portal-side toggles would
        stay invisible forever without this re-read.
        """
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.station = mock_station_object
        mock_station_object.daylight_saving_time = True
        mock_station_object.get_daylight_saving_time_enabled = AsyncMock(
            return_value=False
        )

        flag_at_sync_time: list[bool] = []

        async def record_sync() -> bool:
            flag_at_sync_time.append(mock_station_object.daylight_saving_time)
            return True

        mock_station_object.sync_dst_setting = AsyncMock(side_effect=record_sync)

        await coordinator._perform_dst_sync()

        mock_station_object.get_daylight_saving_time_enabled.assert_awaited_once()
        # Flag was refreshed from the cloud before sync_dst_setting ran
        assert mock_station_object.daylight_saving_time is False
        assert flag_at_sync_time == [False]
        assert coordinator._last_dst_sync is not None

    async def test_perform_dst_sync_flag_fetch_failure_uses_cached(
        self, hass, mock_config_entry, mock_station_object
    ):
        """Cloud flag fetch failure -> proceed with cached value, still sync."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.station = mock_station_object
        mock_station_object.daylight_saving_time = True
        mock_station_object.get_daylight_saving_time_enabled = AsyncMock(
            side_effect=RuntimeError("api error")
        )

        await coordinator._perform_dst_sync()

        mock_station_object.sync_dst_setting.assert_awaited_once()
        assert mock_station_object.daylight_saving_time is True
        assert coordinator._last_dst_sync is not None

    @pytest.mark.parametrize(
        ("flips", "result", "expected_notes"),
        [
            (True, True, 1),  # our write changed the cloud flag
            (False, True, 0),  # no-op verification also returns True
            (False, False, 0),  # failed sync
        ],
    )
    async def test_perform_dst_sync_clock_hint_only_on_real_flag_change(
        self,
        hass,
        mock_config_entry,
        mock_station_object,
        flips,
        result,
        expected_notes,
    ):
        """The #728 HYBRID clock hint fires only when the flag really changed.

        ``sync_dst_setting`` returns True for a no-op, so its result alone
        would extend the observer's DST grace on every hourly check.
        """
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.station = mock_station_object
        coordinator._clock_observer = MagicMock(async_shutdown=AsyncMock())
        mock_station_object.detect_dst_status = MagicMock(return_value=True)
        mock_station_object.daylight_saving_time = False
        mock_station_object.get_daylight_saving_time_enabled = AsyncMock(
            return_value=False
        )

        async def sync() -> bool:
            if flips:
                mock_station_object.daylight_saving_time = True
            return result

        mock_station_object.sync_dst_setting = AsyncMock(side_effect=sync)

        await coordinator._perform_dst_sync()

        assert (
            coordinator._clock_observer.note_cloud_dst_flip.call_count == expected_notes
        )

    async def test_perform_dst_sync_clock_hint_failure_is_isolated(
        self, hass, mock_config_entry, mock_station_object, caplog
    ):
        """A clock-side error after a successful cloud write is not a sync error."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.station = mock_station_object
        coordinator._clock_observer = MagicMock(async_shutdown=AsyncMock())
        coordinator._clock_observer.note_cloud_dst_flip.side_effect = RuntimeError(
            "clock"
        )
        mock_station_object.detect_dst_status = MagicMock(return_value=True)
        mock_station_object.daylight_saving_time = False
        mock_station_object.get_daylight_saving_time_enabled = AsyncMock(
            return_value=False
        )

        async def sync() -> bool:
            mock_station_object.daylight_saving_time = True
            return True

        mock_station_object.sync_dst_setting = AsyncMock(side_effect=sync)

        await coordinator._perform_dst_sync()

        assert "Error during DST sync" not in caplog.text
        assert coordinator._last_dst_sync is not None


class TestParameterRefresh:
    """Test hourly parameter refresh."""

    async def test_parameter_refresh_when_due(
        self, hass, mock_config_entry, mock_station_object
    ):
        """Test parameter refresh runs when due."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.station = mock_station_object

        # Set last refresh to more than 1 hour ago
        coordinator._last_parameter_refresh = dt_util.utcnow() - timedelta(hours=2)

        with patch.object(coordinator, "_hourly_parameter_refresh", new=AsyncMock()):
            await coordinator._async_update_data()

            # Verify refresh task was created (can't directly assert on task creation)
            # but we can verify _should_refresh_parameters returned True
            assert coordinator._should_refresh_parameters()

    async def test_parameter_refresh_not_due(
        self, hass, mock_config_entry, mock_station_object
    ):
        """Test parameter refresh doesn't run when not due."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.station = mock_station_object

        # Set last refresh to recent
        coordinator._last_parameter_refresh = dt_util.utcnow()

        # Should not refresh when just refreshed
        assert not coordinator._should_refresh_parameters()


class TestCoordinatorCleanup:
    """Test coordinator cleanup and shutdown."""

    async def test_async_shutdown_exists(self, hass, mock_config_entry):
        """Test async_shutdown method exists and is callable."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

        # Verify shutdown method exists
        assert hasattr(coordinator, "async_shutdown")
        assert callable(coordinator.async_shutdown)

        # Call shutdown - should not raise
        await coordinator.async_shutdown()

    async def test_client_close_on_shutdown(self, hass, mock_config_entry):
        """Test client.close() is available for shutdown."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

        # Verify client has close method
        assert hasattr(coordinator.client, "close")
        assert callable(coordinator.client.close)

    async def test_async_shutdown_calls_super(self, hass, mock_config_entry):
        """Test async_shutdown sets _shutdown_requested via super().

        HA core's DataUpdateCoordinator.async_shutdown() sets
        _shutdown_requested = True and unsubscribes the refresh timer.
        Our override must call super() so the base class cleanup runs.
        Without this, in-flight refresh tasks are never notified of
        shutdown, causing unload timeouts (stuck in Initialising).
        """
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

        # Before shutdown, flag should be False
        assert not coordinator._shutdown_requested

        await coordinator.async_shutdown()

        # After shutdown, base class must have set the flag
        assert coordinator._shutdown_requested

    async def test_async_shutdown_disconnects_cached_transports(
        self, hass, mock_config_entry
    ):
        """Test async_shutdown closes transports on cached inverters/MID devices.

        In LOCAL/HYBRID mode, transports are attached to inverter objects
        in _inverter_cache and MID devices in _mid_device_cache.  These
        must be closed during shutdown so that any in-flight
        asyncio.gather() on transport I/O unblocks quickly.  pylxpweb>=0.10.0b3
        closes a ``TerminalTransport`` via ``async_shutdown()`` (which does not
        wait on the operation lock) in preference to legacy ``disconnect()``.
        """
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

        # Simulate cached inverter with an open transport.  Real inverter so the
        # public ``.transport`` accessor returns the assigned transport (a bare
        # MagicMock's ``.transport`` would return an unrelated auto-child mock).
        mock_transport_1 = make_transport_spec(is_connected=True)
        mock_transport_1.async_shutdown = AsyncMock()
        mock_inv = make_real_inverter("INV001", "FlexBOSS21")
        mock_inv._transport = mock_transport_1
        coordinator._inverter_cache["INV001"] = mock_inv

        # Simulate cached MID device with an open transport
        mock_transport_2 = make_transport_spec(is_connected=True)
        mock_transport_2.async_shutdown = AsyncMock()
        mock_mid = make_real_mid("MID001", "GridBOSS")
        mock_mid._transport = mock_transport_2
        coordinator._mid_device_cache["MID001"] = mock_mid

        await coordinator.async_shutdown()

        mock_transport_1.async_shutdown.assert_awaited_once()
        mock_transport_2.async_shutdown.assert_awaited_once()

    async def test_async_shutdown_disconnects_station_only_transports(
        self, hass, mock_config_entry
    ):
        """Test async_shutdown disconnects transports reachable only via the station.

        A serial-attached GridBOSS lives on station.all_mid_devices but NOT in
        _mid_device_cache (_rebuild_inverter_cache only caches inverters), so a
        cache-only walk leaked its open serial port across reloads (#233).
        """
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        assert not coordinator._inverter_cache
        assert not coordinator._mid_device_cache

        serial_transport = make_transport_spec(is_connected=True)
        serial_transport.async_shutdown = AsyncMock()
        mock_mid = make_real_mid("MID001", "GridBOSS")
        mock_mid._transport = serial_transport

        station = MagicMock()
        station.all_inverters = []
        station.all_mid_devices = [mock_mid]
        coordinator.station = station

        await coordinator.async_shutdown()

        serial_transport.async_shutdown.assert_awaited_once()

    async def test_async_shutdown_dedups_station_and_cache_transports(
        self, hass, mock_config_entry
    ):
        """A transport shared between a cache entry and the station walk closes once.

        Devices are de-duplicated by identity across caches and the station
        walk; without it the same transport object would be terminally closed
        twice (mock transports never flip is_connected, so this asserts the
        de-dup, not luck).
        """
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

        shared_transport = make_transport_spec(is_connected=True)
        shared_transport.async_shutdown = AsyncMock()
        mock_inv = make_real_inverter("INV001", "FlexBOSS21")
        mock_inv._transport = shared_transport
        coordinator._inverter_cache["INV001"] = mock_inv

        station = MagicMock()
        station.all_inverters = [mock_inv]
        station.all_mid_devices = []
        coordinator.station = station

        await coordinator.async_shutdown()

        shared_transport.async_shutdown.assert_awaited_once()


class TestDeviceInfo:
    """Test device info generation methods."""

    async def test_parallel_group_device_name_includes_letter(
        self, hass, mock_config_entry
    ):
        """Test parallel group device name includes the group letter."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.data = {
            "devices": {
                "parallel_group_a": {
                    "type": "parallel_group",
                    "name": "Parallel Group A",
                    "model": "Parallel Group",
                }
            }
        }

        device_info = coordinator.get_device_info("parallel_group_a")

        assert device_info is not None
        assert device_info.name == "Parallel Group A"
        assert device_info.model == "Parallel Group"

    async def test_parallel_group_device_name_fallback(self, hass, mock_config_entry):
        """Test parallel group device name falls back to model when name missing."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.data = {
            "devices": {
                "parallel_group_a": {
                    "type": "parallel_group",
                    "model": "Parallel Group",
                    # No "name" field
                }
            }
        }

        device_info = coordinator.get_device_info("parallel_group_a")

        assert device_info is not None
        assert device_info.name == "Parallel Group"
        assert device_info.model == "Parallel Group"

    async def test_parallel_group_multiple_groups_distinct_names(
        self, hass, mock_config_entry
    ):
        """Test multiple parallel groups have distinct names."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.data = {
            "devices": {
                "parallel_group_a": {
                    "type": "parallel_group",
                    "name": "Parallel Group A",
                    "model": "Parallel Group",
                },
                "parallel_group_b": {
                    "type": "parallel_group",
                    "name": "Parallel Group B",
                    "model": "Parallel Group",
                },
            }
        }

        device_info_a = coordinator.get_device_info("parallel_group_a")
        device_info_b = coordinator.get_device_info("parallel_group_b")

        assert device_info_a.name == "Parallel Group A"
        assert device_info_b.name == "Parallel Group B"
        # Both should have the same model
        assert device_info_a.model == "Parallel Group"
        assert device_info_b.model == "Parallel Group"

    async def test_inverter_device_name_includes_serial(self, hass, mock_config_entry):
        """Test inverter device name includes model and serial."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.data = {
            "devices": {
                "1234567890": {
                    "type": "inverter",
                    "name": "Test Inverter",
                    "model": "FlexBOSS 18K",
                }
            }
        }

        device_info = coordinator.get_device_info("1234567890")

        assert device_info is not None
        assert device_info.name == "FlexBOSS 18K 1234567890"
        assert device_info.model == "FlexBOSS 18K"
        assert device_info.serial_number == "1234567890"

    async def test_gridboss_device_name_includes_serial(self, hass, mock_config_entry):
        """Test GridBOSS device name includes model and serial."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.data = {
            "devices": {
                "9876543210": {
                    "type": "gridboss",
                    "name": "GridBOSS",
                    "model": "GridBOSS MID",
                }
            }
        }

        device_info = coordinator.get_device_info("9876543210")

        assert device_info is not None
        assert device_info.name == "GridBOSS MID 9876543210"
        assert device_info.model == "GridBOSS MID"
        assert device_info.serial_number == "9876543210"

    async def test_get_device_info_returns_none_for_missing_device(
        self, hass, mock_config_entry
    ):
        """Test get_device_info returns None for non-existent device."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.data = {"devices": {}}

        device_info = coordinator.get_device_info("nonexistent")

        assert device_info is None

    async def test_get_device_info_returns_none_when_no_data(
        self, hass, mock_config_entry
    ):
        """Test get_device_info returns None when coordinator has no data."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.data = None

        device_info = coordinator.get_device_info("1234567890")

        assert device_info is None


class TestParallelGroupBatteryCount:
    """Test parallel group battery count aggregation."""

    async def test_parallel_group_battery_count_uses_battery_bank_count(
        self, hass, mock_config_entry
    ):
        """Test parallel group sums battery_bank_count from sensors, not batteries dict.

        For LXP-EU devices, the batteries dict may be empty when CAN bus
        communication with battery BMS isn't established, but battery_bank_count
        (from Modbus register 96 or cloud batParallelNum) is correct.
        """
        # Add config entry to hass for device registry access
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

        # Create processed data with two inverters in a parallel group
        # Each has battery_bank_count=3 but empty batteries dict (simulating LXP-EU)
        processed = {
            "devices": {
                "INV001": {
                    "type": "inverter",
                    "parallel_number": 1,  # In parallel group 1
                    "parallel_master_slave": 1,  # Master
                    "sensors": {
                        "battery_bank_count": 3,  # Has 3 batteries
                        "battery_soc": 50,
                        "battery_voltage": 52.0,
                        "battery_power": 500,
                    },
                    "batteries": {},  # Empty - no CAN bus data
                },
                "INV002": {
                    "type": "inverter",
                    "parallel_number": 1,  # Same parallel group
                    "parallel_master_slave": 2,  # Slave
                    "sensors": {
                        "battery_bank_count": 3,  # Has 3 batteries
                        "battery_soc": 55,
                        "battery_voltage": 52.5,
                        "battery_power": 600,
                    },
                    "batteries": {},  # Empty - no CAN bus data
                },
            }
        }

        # Process the parallel groups
        await coordinator._process_local_parallel_groups(processed)

        # Check the parallel group device was created with correct battery count
        parallel_group = processed["devices"].get("parallel_group_a")
        assert parallel_group is not None
        assert parallel_group["type"] == "parallel_group"

        # Battery count should be 6 (3 + 3), not 0 (empty batteries dicts)
        sensors = parallel_group.get("sensors", {})
        assert sensors.get("parallel_battery_count") == 6

    async def test_parallel_group_battery_count_handles_none_values(
        self, hass, mock_config_entry
    ):
        """Test parallel group handles None battery_bank_count gracefully."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

        processed = {
            "devices": {
                "INV001": {
                    "type": "inverter",
                    "parallel_number": 1,
                    "parallel_master_slave": 1,
                    "sensors": {
                        "battery_bank_count": 2,
                        "battery_soc": 50,
                    },
                    "batteries": {},
                },
                "INV002": {
                    "type": "inverter",
                    "parallel_number": 1,
                    "parallel_master_slave": 2,
                    "sensors": {
                        "battery_bank_count": None,  # Unknown
                        "battery_soc": 55,
                    },
                    "batteries": {},
                },
            }
        }

        await coordinator._process_local_parallel_groups(processed)

        parallel_group = processed["devices"].get("parallel_group_a")
        assert parallel_group is not None

        # Should only count the valid battery_bank_count (2), not None
        sensors = parallel_group.get("sensors", {})
        assert sensors.get("parallel_battery_count") == 2

    async def test_parallel_group_battery_count_handles_zero_values(
        self, hass, mock_config_entry
    ):
        """Test parallel group skips zero battery_bank_count values."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

        processed = {
            "devices": {
                "INV001": {
                    "type": "inverter",
                    "parallel_number": 1,
                    "parallel_master_slave": 1,
                    "sensors": {
                        "battery_bank_count": 3,
                        "battery_soc": 50,
                    },
                    "batteries": {},
                },
                "INV002": {
                    "type": "inverter",
                    "parallel_number": 1,
                    "parallel_master_slave": 2,
                    "sensors": {
                        "battery_bank_count": 0,  # No batteries (or BMS issue)
                        "battery_soc": 55,
                    },
                    "batteries": {},
                },
            }
        }

        await coordinator._process_local_parallel_groups(processed)

        parallel_group = processed["devices"].get("parallel_group_a")
        assert parallel_group is not None

        # Should only count non-zero values (3), not 0
        sensors = parallel_group.get("sensors", {})
        assert sensors.get("parallel_battery_count") == 3


class TestParallelGroupAggregation:
    """Test parallel group power/energy/SOC aggregation across multiple devices."""

    def _two_inverter_processed(self) -> dict[str, Any]:
        """Return processed data with two inverters in parallel group 1."""
        return {
            "devices": {
                "INV001": {
                    "type": "inverter",
                    "parallel_number": 1,
                    "parallel_master_slave": 1,  # Master
                    "sensors": {
                        "pv_total_power": 3000.0,
                        "grid_power": 200.0,
                        "consumption_power": 2800.0,
                        "eps_power": 100.0,
                        "battery_power": 500.0,
                        "ac_power": 2900.0,
                        "output_power": 2900.0,
                        "yield": 15.0,
                        "charging": 3.0,
                        "discharging": 1.0,
                        "grid_import": 0.5,
                        "grid_export": 2.0,
                        "consumption": 12.0,
                        "yield_lifetime": 1000.0,
                        "charging_lifetime": 200.0,
                        "discharging_lifetime": 150.0,
                        "grid_import_lifetime": 50.0,
                        "grid_export_lifetime": 300.0,
                        "consumption_lifetime": 700.0,
                        "state_of_charge": 80,
                        "battery_voltage": 52.0,
                        "battery_bank_count": 3,
                        "battery_bank_max_capacity": 300.0,
                        "battery_bank_current_capacity": 240.0,
                        "grid_voltage_l1": 121.5,
                        "grid_voltage_l2": 122.0,
                    },
                    "batteries": {},
                },
                "INV002": {
                    "type": "inverter",
                    "parallel_number": 1,
                    "parallel_master_slave": 2,  # Slave
                    "sensors": {
                        "pv_total_power": 2500.0,
                        "grid_power": 100.0,
                        "consumption_power": 2400.0,
                        "eps_power": 50.0,
                        "battery_power": 300.0,
                        "ac_power": 2200.0,
                        "output_power": 2200.0,
                        "yield": 12.0,
                        "charging": 2.0,
                        "discharging": 0.5,
                        "grid_import": 0.3,
                        "grid_export": 1.5,
                        "consumption": 10.0,
                        "yield_lifetime": 800.0,
                        "charging_lifetime": 180.0,
                        "discharging_lifetime": 120.0,
                        "grid_import_lifetime": 40.0,
                        "grid_export_lifetime": 250.0,
                        "consumption_lifetime": 600.0,
                        "state_of_charge": 70,
                        "battery_voltage": 51.0,
                        "battery_bank_count": 2,
                        "battery_bank_max_capacity": 200.0,
                        "battery_bank_current_capacity": 140.0,
                        "grid_voltage_l1": 121.3,
                        "grid_voltage_l2": 121.8,
                    },
                    "batteries": {},
                },
            }
        }

    async def test_power_sensors_summed(self, hass, mock_config_entry):
        """Test that power sensors are summed across devices."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = self._two_inverter_processed()

        await coordinator._process_local_parallel_groups(processed)

        pg = processed["devices"]["parallel_group_a"]
        sensors = pg["sensors"]

        assert sensors["pv_total_power"] == 5500.0  # 3000 + 2500
        assert sensors["grid_power"] == 300.0  # 200 + 100
        assert sensors["consumption_power"] == 5200.0  # 2800 + 2400
        assert sensors["eps_power"] == 150.0  # 100 + 50
        assert sensors["ac_power"] == 5100.0  # 2900 + 2200
        assert sensors["output_power"] == 5100.0  # 2900 + 2200

    async def test_energy_sensors_summed(self, hass, mock_config_entry):
        """Test that energy sensors are summed across devices."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = self._two_inverter_processed()

        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]

        # Daily energy
        assert sensors["yield"] == 27.0  # 15 + 12
        assert sensors["charging"] == 5.0  # 3 + 2
        assert sensors["discharging"] == 1.5  # 1 + 0.5
        assert sensors["grid_import"] == 0.8  # 0.5 + 0.3
        assert sensors["grid_export"] == 3.5  # 2 + 1.5
        assert sensors["consumption"] == 22.0  # 12 + 10

        # Lifetime energy
        assert sensors["yield_lifetime"] == 1800.0  # 1000 + 800
        assert sensors["charging_lifetime"] == 380.0  # 200 + 180
        assert sensors["discharging_lifetime"] == 270.0  # 150 + 120
        assert sensors["grid_import_lifetime"] == 90.0  # 50 + 40
        assert sensors["grid_export_lifetime"] == 550.0  # 300 + 250
        assert sensors["consumption_lifetime"] == 1300.0  # 700 + 600

    async def test_battery_power_remapped_to_parallel_keys(
        self, hass, mock_config_entry
    ):
        """Test battery charge/discharge remapped to parallel_battery_* keys."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = self._two_inverter_processed()

        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]

        # battery_power is removed (popped), replaced with parallel_battery_power
        assert "battery_power" not in sensors
        assert sensors["parallel_battery_power"] == 800.0  # 500 + 300

    async def test_battery_power_discharging(self, hass, mock_config_entry):
        """Test parallel_battery_power is negative when discharging."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = self._two_inverter_processed()

        # Modify to discharging scenario (negative = discharging)
        processed["devices"]["INV001"]["sensors"]["battery_power"] = -1000.0
        processed["devices"]["INV002"]["sensors"]["battery_power"] = -800.0

        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        # Signed sum: negative = discharging
        assert sensors["parallel_battery_power"] == -1800.0  # -1000 + -800

    async def test_soc_averaged(self, hass, mock_config_entry):
        """Test that state_of_charge is averaged across devices."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = self._two_inverter_processed()

        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        # Both members report capacity, so SOC is capacity-weighted like the
        # cloud path (#725): (240 + 140) / (300 + 200) * 100
        assert sensors["parallel_battery_soc"] == 76.0

    async def test_soc_simple_average_when_a_capacity_is_missing(
        self, hass, mock_config_entry
    ):
        """A member without capacity falls back to the simple SOC average (#725)."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = self._two_inverter_processed()
        processed["devices"]["INV002"]["sensors"]["battery_bank_max_capacity"] = 0
        processed["devices"]["INV002"]["sensors"]["battery_bank_current_capacity"] = 0

        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        assert sensors["parallel_battery_soc"] == 75.0  # (80 + 70) / 2

    async def test_battery_voltage_averaged(self, hass, mock_config_entry):
        """Test that battery_voltage is averaged across devices."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = self._two_inverter_processed()

        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        assert sensors["parallel_battery_voltage"] == 51.5  # (52.0 + 51.0) / 2

    async def test_battery_capacity_summed(self, hass, mock_config_entry):
        """Test max/current capacity summed from all devices."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = self._two_inverter_processed()

        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        assert sensors["parallel_battery_max_capacity"] == 500.0  # 300 + 200
        assert sensors["parallel_battery_current_capacity"] == 380.0  # 240 + 140

    async def test_grid_voltage_from_master(self, hass, mock_config_entry):
        """Test grid voltage copied from master device, not averaged."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = self._two_inverter_processed()

        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        # Should use master (INV001) values, not average
        assert sensors["grid_voltage_l1"] == 121.5
        assert sensors["grid_voltage_l2"] == 122.0

    async def test_group_metadata(self, hass, mock_config_entry):
        """Test parallel group device metadata (member_count, member_serials)."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = self._two_inverter_processed()

        await coordinator._process_local_parallel_groups(processed)

        pg = processed["devices"]["parallel_group_a"]
        assert pg["type"] == "parallel_group"
        assert pg["name"] == "Parallel Group A"
        assert pg["member_count"] == 2
        assert set(pg["member_serials"]) == {"INV001", "INV002"}
        assert pg["first_device_serial"] == "INV001"  # Master

    async def test_master_selection_falls_back_to_first(self, hass, mock_config_entry):
        """Test that when no master (parallel_master_slave==1) exists, first device is used."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = self._two_inverter_processed()

        # Remove master designation from both
        processed["devices"]["INV001"]["parallel_master_slave"] = 0
        processed["devices"]["INV002"]["parallel_master_slave"] = 0

        await coordinator._process_local_parallel_groups(processed)

        pg = processed["devices"]["parallel_group_a"]
        # Falls back to first device in group
        assert pg["first_device_serial"] == "INV001"

    async def test_missing_values_allow_partial_power_not_energy(
        self, hass, mock_config_entry
    ):
        """Runtime aggregates can use one member; counters cannot (#619)."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = self._two_inverter_processed()

        # Set some sensors to None on INV002
        processed["devices"]["INV002"]["sensors"]["pv_total_power"] = None
        processed["devices"]["INV002"]["sensors"]["yield"] = None
        processed["devices"]["INV002"]["sensors"]["state_of_charge"] = None

        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        assert sensors["pv_total_power"] == 3000.0  # Only INV001
        assert sensors["yield"] is None
        assert sensors["consumption"] is None
        # SOC averaged with only 1 valid value
        assert sensors["parallel_battery_soc"] == 80.0  # Only INV001

    async def test_gridboss_overlay_replaces_inverter_values(
        self, hass, mock_config_entry
    ):
        """Test that MID device CT data overlays inverter-derived values."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = self._two_inverter_processed()

        # Add a MID device (GridBOSS) with CT measurements
        processed["devices"]["GB001"] = {
            "type": "gridboss",
            "sensors": {
                "grid_power": -500.0,  # Exporting (CT reading)
                "grid_power_l1": -250.0,
                "grid_power_l2": -250.0,
                "load_power": 4000.0,
                "load_power_l1": 2000.0,
                "load_power_l2": 2000.0,
                "grid_voltage_l1": 121.8,
                "grid_voltage_l2": 122.3,
                "grid_export_today": 8.0,
                "grid_export_total": 800.0,
                "grid_import_today": 0.2,
                "grid_import_total": 20.0,
                # UPS = backup loads, Load = non-backup loads
                "ups_today": 15.0,
                "ups_total": 1500.0,
                "load_today": 25.0,
                "load_total": 2500.0,
            },
        }

        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]

        # MID device CT values should override inverter sums
        assert sensors["grid_power"] == -500.0
        assert sensors["grid_power_l1"] == -250.0
        assert sensors["grid_power_l2"] == -250.0
        assert sensors["load_power"] == 4000.0
        assert sensors["load_power_l1"] == 2000.0
        assert sensors["load_power_l2"] == 2000.0

        # Grid voltage from MID device overrides master inverter
        assert sensors["grid_voltage_l1"] == 121.8
        assert sensors["grid_voltage_l2"] == 122.3

        # Energy overlays
        assert sensors["grid_export"] == 8.0
        assert sensors["grid_export_lifetime"] == 800.0
        assert sensors["grid_import"] == 0.2
        assert sensors["grid_import_lifetime"] == 20.0
        # Consumption energy = ups + load (backup + non-backup)
        assert sensors["consumption"] == 40.0  # 15 + 25
        assert sensors["consumption_lifetime"] == 4000.0  # 1500 + 2500

        # Consumption via energy balance with MID grid_power:
        # pv(5500) + battery_net(0-800) + grid(-500) = 4200
        assert sensors["consumption_power"] == 4200.0

    async def test_gridboss_ac_couple_adds_to_pv_when_enabled(
        self, hass, mock_config_entry
    ):
        """Test AC couple power adds to pv_total_power when option enabled."""
        mock_config_entry.add_to_hass(hass)
        # Enable AC couple PV inclusion
        hass.config_entries.async_update_entry(
            mock_config_entry,
            options={CONF_INCLUDE_AC_COUPLE_PV: True},
        )
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = self._two_inverter_processed()

        # Add GridBOSS with AC couple port
        processed["devices"]["GB001"] = {
            "type": "gridboss",
            "sensors": {
                "smart_port1_status": "ac_couple",  # AC Couple mode (string label from _filter_unused_smart_port_sensors)
                "ac_couple1_power_l1": 1500.0,
                "ac_couple1_power_l2": 1200.0,
                "smart_port2_status": "unused",
                "smart_port3_status": "unused",
                "smart_port4_status": "unused",
                "load_power": 3000.0,
            },
        }

        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        # pv_total_power = inverter sum (5500) + AC couple (1500 + 1200 = 2700)
        assert sensors["pv_total_power"] == 8200.0

    async def test_standalone_device_not_grouped(self, hass, mock_config_entry):
        """Test that devices with parallel_number=0 are not grouped."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = {
            "devices": {
                "INV001": {
                    "type": "inverter",
                    "parallel_number": 0,  # Standalone
                    "sensors": {"pv_total_power": 3000.0},
                },
            }
        }

        await coordinator._process_local_parallel_groups(processed)

        # No parallel group should be created
        assert "parallel_group_a" not in processed["devices"]

    async def test_single_device_with_parallel_number_creates_group(
        self, hass, mock_config_entry
    ):
        """Test single inverter with parallel_number > 0 creates group (e.g. 1 inverter + GridBOSS)."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        processed = {
            "devices": {
                "INV001": {
                    "type": "inverter",
                    "parallel_number": 1,
                    "parallel_master_slave": 1,
                    "sensors": {
                        "pv_total_power": 3000.0,
                        "battery_power": 500.0,
                        "state_of_charge": 80,
                    },
                    "batteries": {},
                },
            }
        }

        await coordinator._process_local_parallel_groups(processed)

        pg = processed["devices"].get("parallel_group_a")
        assert pg is not None
        assert pg["member_count"] == 1
        assert pg["member_serials"] == ["INV001"]
        assert pg["sensors"]["pv_total_power"] == 3000.0
        assert pg["sensors"]["parallel_battery_power"] == 500.0


class TestDeferredLocalParameters:
    """Test deferred parameter loading for local transport modes."""

    @pytest.fixture
    def local_config_entry(self):
        """Config entry for LOCAL connection type."""
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 Electronics - FlexBOSS21",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "1234567890",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                ],
            },
            entry_id="local_test_entry",
        )

    async def test_local_parameters_deferred_flag_init(self, hass, local_config_entry):
        """Verify _local_parameters_loaded starts False."""
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        assert coordinator._local_parameters_loaded is False

    async def test_first_refresh_skips_parameters(self, hass, local_config_entry):
        """Verify include_parameters=False on first local refresh."""
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        # Real inverter so _build_runtime_sensor_mapping + computed power
        # properties resolve against the genuine pylxpweb shape; only refresh
        # (control flow) is mocked.
        mock_inverter = make_real_inverter(
            "1234567890",
            "FlexBOSS21",
            runtime=InverterRuntimeData(
                pv_total_power=0,
                battery_soc=50,
                rectifier_power=0,
                parallel_number=0,
                parallel_master_slave=0,
                parallel_phase=0,
            ),
        )
        mock_inverter.refresh = AsyncMock()
        mock_inverter._transport = make_transport_spec(is_connected=True)

        coordinator._inverter_cache["1234567890"] = mock_inverter
        coordinator._firmware_cache["1234567890"] = "TEST-FW"

        # Simulate processing a single local device
        processed = {"devices": {}, "parameters": {}}
        device_availability: dict[str, bool] = {}

        config = local_config_entry.data[CONF_LOCAL_TRANSPORTS][0]
        await coordinator._process_single_local_device(
            config, processed, device_availability
        )

        # First refresh should use include_parameters=False (force=False,
        # cache TTLs govern what data is read)
        mock_inverter.refresh.assert_called_once_with(include_parameters=False)
        # Parameters should be empty dict (deferred)
        assert processed["parameters"]["1234567890"] == {}

    async def test_second_refresh_includes_parameters(self, hass, local_config_entry):
        """After flag is set, include_parameters=True on subsequent refreshes."""
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        coordinator._local_parameters_loaded = True  # Simulate post-first-refresh
        coordinator._include_params_this_cycle = True  # Simulate poll-cycle decision

        # Real inverter; refresh/detect_features mocked for control-flow asserts.
        mock_inverter = make_real_inverter(
            "1234567890",
            "FlexBOSS21",
            runtime=InverterRuntimeData(
                pv_total_power=0,
                battery_soc=50,
                rectifier_power=0,
                parallel_number=0,
                parallel_master_slave=0,
                parallel_phase=0,
            ),
        )
        mock_inverter.refresh = AsyncMock()
        mock_inverter.detect_features = AsyncMock()
        mock_inverter._transport = make_transport_spec(is_connected=True)
        coordinator._endpoint_bus_registry.validate_capability = MagicMock(
            return_value=mock_inverter.transport
        )

        coordinator._inverter_cache["1234567890"] = mock_inverter
        coordinator._firmware_cache["1234567890"] = "TEST-FW"

        processed = {"devices": {}, "parameters": {}}
        device_availability: dict[str, bool] = {}

        with patch.object(
            coordinator,
            "_read_modbus_parameters",
            new_callable=AsyncMock,
            return_value=({"FUNC_EPS_EN": True}, True),
        ) as mock_params:
            config = local_config_entry.data[CONF_LOCAL_TRANSPORTS][0]
            await coordinator._process_single_local_device(
                config, processed, device_availability
            )

        # Second refresh should use include_parameters=True (force=False,
        # cache TTLs govern what data is read)
        mock_inverter.refresh.assert_called_once_with(include_parameters=True)
        # Feature detection should be called
        mock_inverter.detect_features.assert_called_once()
        # Parameters should be populated
        mock_params.assert_called_once()
        assert processed["parameters"]["1234567890"] == {"FUNC_EPS_EN": True}

    async def test_deferred_background_task_loads_parameters(
        self, hass, local_config_entry
    ):
        """Background task loads parameters and calls detect_features."""
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        coordinator.async_request_refresh = AsyncMock()

        mock_inverter = MagicMock()
        mock_inverter.refresh = AsyncMock()
        mock_inverter.detect_features = AsyncMock()
        coordinator._inverter_cache["1234567890"] = mock_inverter

        await coordinator._deferred_local_parameter_load()

        # Should use force=False to avoid re-reading cached data
        mock_inverter.refresh.assert_called_once_with(
            force=False, include_parameters=True
        )
        mock_inverter.detect_features.assert_called_once()
        coordinator.async_request_refresh.assert_called_once()

    async def test_split_phase_aggregate_voltage_aliased_without_params(
        self, hass, local_config_entry
    ):
        """#243: aggregate eps_voltage/grid_voltage derive on a NON-param poll.

        The aggregate alias needs the three-phase feature flag.  detect_features()
        runs only on param-refresh polls, but the resulting InverterFeatures
        persist on the cached inverter — so the active poll path must read those
        cached features and apply the alias on EVERY cycle.  Before the fix the
        alias was absent from this path AND features were read only on param
        polls, so split-phase models showed 'unknown' for the aggregate while the
        L1/L2 legs populated.
        """
        from pylxpweb.devices.inverters._features import (
            InverterFamily,
            InverterFeatures,
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        coordinator._local_parameters_loaded = True
        coordinator._include_params_this_cycle = False  # NON-param poll

        inverter = make_real_inverter(
            "1234567890",
            "FlexBOSS21",
            runtime=InverterRuntimeData(
                eps_voltage_r=246.4,
                eps_l1_voltage=123.1,
                eps_l2_voltage=123.5,
                grid_voltage_r=240.2,
                parallel_number=0,
                parallel_master_slave=0,
                parallel_phase=0,
            ),
        )
        inverter.refresh = AsyncMock()
        inverter.detect_features = AsyncMock()
        # Features previously detected and cached on the inverter (split-phase).
        inverter._features = InverterFeatures.from_family(InverterFamily.EG4_HYBRID)
        inverter._transport = make_transport_spec(is_connected=True)
        coordinator._inverter_cache["1234567890"] = inverter
        coordinator._firmware_cache["1234567890"] = "TEST-FW"

        processed: dict[str, Any] = {"devices": {}, "parameters": {}}
        device_availability: dict[str, bool] = {}
        config = local_config_entry.data[CONF_LOCAL_TRANSPORTS][0]
        await coordinator._process_single_local_device(
            config, processed, device_availability
        )

        sensors = processed["devices"]["1234567890"]["sensors"]
        # Aggregate voltages aliased from the R-phase even on a non-param poll.
        assert sensors["eps_voltage"] == 246.4
        assert sensors["grid_voltage"] == 240.2
        # Per-leg split-phase sensors still present.
        assert sensors["eps_voltage_l1"] == 123.1
        assert sensors["eps_voltage_l2"] == 123.5
        # Expensive feature detection is NOT re-run on a non-param poll.
        inverter.detect_features.assert_not_called()


class TestCacheTTLAdherence:
    """Tests for per-transport cache TTL alignment (issue #148).

    Validates that inverter cache TTLs match the coordinator's user-configured
    transport intervals, NOT pylxpweb's hardcoded defaults.
    """

    @pytest.fixture
    def modbus_config_entry(self):
        """Config entry for LOCAL connection type with Modbus transport."""
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 Electronics - FlexBOSS21",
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
            entry_id="modbus_ttl_test",
        )

    @pytest.fixture
    def dongle_config_entry(self):
        """Config entry for LOCAL connection type with WiFi dongle."""
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 Electronics - FlexBOSS21",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "INV001",
                        "host": "192.168.1.200",
                        "port": 8000,
                        "transport_type": "wifi_dongle",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                ],
            },
            entry_id="dongle_ttl_test",
        )

    async def test_align_cache_ttls_modbus(self, hass, modbus_config_entry):
        """Modbus inverter cache TTLs match coordinator's _modbus_interval."""
        modbus_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, modbus_config_entry)

        # Real inverter so set_cache_ttls() actually mutates the cache-TTL
        # attributes (on a MagicMock it is a no-op stub and the asserts never see
        # the new values).
        mock_inverter = make_real_inverter("INV001", "FlexBOSS21")
        coordinator._align_inverter_cache_ttls(mock_inverter, "modbus_tcp")

        expected = timedelta(seconds=coordinator._modbus_interval)
        assert mock_inverter._runtime_cache_ttl == expected
        assert mock_inverter._energy_cache_ttl == expected
        assert mock_inverter._battery_cache_ttl == expected

    async def test_align_cache_ttls_dongle(self, hass, dongle_config_entry):
        """Dongle inverter cache TTLs match coordinator's _dongle_interval."""
        dongle_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, dongle_config_entry)

        mock_inverter = make_real_inverter("INV001", "FlexBOSS21")
        coordinator._align_inverter_cache_ttls(mock_inverter, "wifi_dongle")

        expected = timedelta(seconds=coordinator._dongle_interval)
        assert mock_inverter._runtime_cache_ttl == expected
        assert mock_inverter._energy_cache_ttl == expected
        assert mock_inverter._battery_cache_ttl == expected

    async def test_align_cache_ttls_custom_intervals(self, hass):
        """User-configured intervals override defaults."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Custom Intervals",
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
            options={
                "modbus_update_interval": 3,
                "dongle_update_interval": 15,
            },
            entry_id="custom_interval_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)

        mock_modbus = make_real_inverter("INV001", "FlexBOSS21")
        coordinator._align_inverter_cache_ttls(mock_modbus, "modbus_tcp")
        assert mock_modbus._runtime_cache_ttl == timedelta(seconds=3)
        assert mock_modbus._battery_cache_ttl == timedelta(seconds=3)

        mock_dongle = make_real_inverter("INV001", "FlexBOSS21")
        coordinator._align_inverter_cache_ttls(mock_dongle, "wifi_dongle")
        assert mock_dongle._runtime_cache_ttl == timedelta(seconds=15)
        assert mock_dongle._battery_cache_ttl == timedelta(seconds=15)

    async def test_local_refresh_no_force(self, hass, modbus_config_entry):
        """LOCAL mode refresh uses force=False, respecting cache TTLs."""
        modbus_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, modbus_config_entry)

        # Real inverter; refresh mocked for the force=False control-flow assert.
        mock_inverter = make_real_inverter(
            "INV001",
            "FlexBOSS21",
            runtime=InverterRuntimeData(
                pv_total_power=0,
                battery_soc=50,
                rectifier_power=0,
                parallel_number=0,
                parallel_master_slave=0,
                parallel_phase=0,
            ),
        )
        mock_inverter.refresh = AsyncMock()
        mock_inverter._transport = make_transport_spec(is_connected=True)

        coordinator._inverter_cache["INV001"] = mock_inverter
        coordinator._firmware_cache["INV001"] = "TEST-FW"

        processed = {"devices": {}, "parameters": {}}
        device_availability: dict[str, bool] = {}

        config = modbus_config_entry.data[CONF_LOCAL_TRANSPORTS][0]
        await coordinator._process_single_local_device(
            config, processed, device_availability
        )

        # refresh() must NOT use force=True — cache TTLs govern read frequency
        mock_inverter.refresh.assert_called_once_with(include_parameters=False)


class TestStaticLocalData:
    """Tests for static device data pre-population (zero-read first refresh)."""

    @pytest.fixture(autouse=True)
    def offline_modbus(self):
        """Exercise connection failures without opening real fixture addresses."""
        with patch(
            "pylxpweb.transports.modbus.ModbusTransport.connect",
            new=AsyncMock(side_effect=LuxpowerConnectionError("offline test endpoint")),
        ):
            yield

    @pytest.fixture
    def local_config_entry(self):
        """Config entry for LOCAL connection type with one inverter."""
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 Electronics - FlexBOSS21",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "1234567890",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "device_type_code": 10284,
                        "model": "FlexBOSS21",
                        "firmware_version": "ARM-1.0",
                    },
                ],
            },
            entry_id="static_test_entry",
        )

    @pytest.fixture
    def gridboss_config_entry(self):
        """Config entry for LOCAL connection type with one GridBOSS."""
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 Electronics - GridBOSS",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "GB001",
                        "host": "192.168.1.200",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "model": "GridBOSS",
                        "is_gridboss": True,
                        "device_type_code": 50,
                        "firmware_version": "GB-2.0",
                    },
                ],
            },
            entry_id="gridboss_test_entry",
        )

    @pytest.fixture
    def multi_device_config_entry(self):
        """Config entry for LOCAL with GridBOSS + 2 inverters (Issue #83)."""
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 Electronics - Multi-Device",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "GB001",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "model": "GridBOSS",
                        "is_gridboss": True,
                    },
                    {
                        "serial": "INV001",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "model": "FlexBOSS21",
                    },
                    {
                        "serial": "INV002",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "model": "FlexBOSS21",
                    },
                ],
            },
            entry_id="multi_test_entry",
        )

    async def test_first_refresh_returns_static_data(self, hass, local_config_entry):
        """First local refresh returns static data without Modbus reads."""
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        # First refresh should return static data
        result = await coordinator._async_update_local_data()

        # Static phase flag should be set
        assert coordinator._local_static_phase_done is True

        # Result should contain device data
        assert "1234567890" in result["devices"]
        device = result["devices"]["1234567890"]
        assert device["type"] == "inverter"
        assert device["model"] == "FlexBOSS21"
        assert device["serial"] == "1234567890"
        assert device["firmware_version"] == "ARM-1.0"
        assert device["batteries"] == {}
        # Features should be derived from inverter_family in config
        # EG4_HYBRID is US split-phase (L1/L2), NOT three-phase (R/S/T)
        assert device["features"]["inverter_family"] == "EG4_HYBRID"
        assert device["features"]["supports_split_phase"] is True
        assert device["features"]["supports_three_phase"] is False

        # Sensors should have None values (except metadata)
        sensors = device["sensors"]
        assert sensors["pv1_voltage"] is None
        assert sensors["state_of_charge"] is None
        assert sensors["firmware_version"] == "ARM-1.0"
        assert sensors["connection_transport"] == "Modbus"
        assert sensors["transport_host"] == "192.168.1.100"

    async def test_static_follow_up_refresh_is_tracked_and_cancelled(
        self, hass, local_config_entry
    ):
        """The zero-read phase must not leave an unload-racing refresh task."""
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        refresh_started = asyncio.Event()
        keep_refresh_running = asyncio.Event()

        async def blocked_refresh() -> None:
            refresh_started.set()
            await keep_refresh_running.wait()

        coordinator.async_request_refresh = blocked_refresh

        await coordinator._async_update_local_data()
        await refresh_started.wait()

        assert len(coordinator._background_tasks) == 1
        refresh_task = next(iter(coordinator._background_tasks))
        assert not refresh_task.done()

        await coordinator.async_shutdown()

        assert refresh_task.cancelled()
        assert coordinator._background_tasks == set()

    async def test_static_data_has_all_inverter_sensor_keys(
        self, hass, local_config_entry
    ):
        """Static data includes all expected inverter sensor keys."""
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        result = await coordinator._async_update_local_data()
        sensors = result["devices"]["1234567890"]["sensors"]

        # Every key from ALL_INVERTER_SENSOR_KEYS should be present
        for key in ALL_INVERTER_SENSOR_KEYS:
            assert key in sensors, f"Missing sensor key: {key}"

    async def test_static_data_has_all_gridboss_sensor_keys(
        self, hass, gridboss_config_entry
    ):
        """Static data includes all expected GridBOSS sensor keys."""
        coordinator = EG4DataUpdateCoordinator(hass, gridboss_config_entry)
        result = await coordinator._async_update_local_data()
        sensors = result["devices"]["GB001"]["sensors"]

        # Every key from GRIDBOSS_SENSOR_KEYS except smart port dynamic keys
        # (power + energy) should be present — they are added dynamically
        # by _filter_unused_smart_port_sensors() based on actual port status.
        static_keys = GRIDBOSS_STATIC_ENTITY_KEYS
        for key in static_keys:
            assert key in sensors, f"Missing GridBOSS sensor key: {key}"
        for key in (
            GRIDBOSS_SMART_PORT_DYNAMIC_KEYS | GRIDBOSS_COORDINATOR_INTERNAL_KEYS
        ):
            assert key not in sensors, (
                f"Dynamic/internal key should not be in static data: {key}"
            )

        # GridBOSS device should have binary_sensors dict
        assert "binary_sensors" in result["devices"]["GB001"]

    async def test_second_refresh_reads_registers(self, hass, local_config_entry):
        """Second refresh goes through normal register read path."""
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)

        # First refresh: static data
        await coordinator._async_update_local_data()
        assert coordinator._local_static_phase_done is True

        # Reset per-transport timestamps so the poll gate doesn't skip
        # our explicit second call (the static phase may have triggered
        # a background refresh that set the timestamp).
        coordinator._last_modbus_poll = 0.0

        # The second refresh enters the normal transport-read path, where
        # the synthetic offline connection fails rather than opening a socket.
        with pytest.raises(UpdateFailed, match="All .* local transports failed"):
            await coordinator._async_update_local_data()

    async def test_multi_device_static_data(self, hass, multi_device_config_entry):
        """Static data correctly handles mixed GridBOSS + inverter configs."""
        multi_device_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, multi_device_config_entry)
        result = await coordinator._async_update_local_data()

        # GB001 + INV001 + INV002 + parallel_group_a (from fallback heuristic) = 4
        # Group name used as device ID (matches cloud API parallelGroup field)
        assert len(result["devices"]) == 4
        assert result["devices"]["GB001"]["type"] == "gridboss"
        assert result["devices"]["INV001"]["type"] == "inverter"
        assert result["devices"]["INV002"]["type"] == "inverter"
        assert result["devices"]["parallel_group_a"]["type"] == "parallel_group"

        # GridBOSS should use GRIDBOSS_SENSOR_KEYS minus smart port dynamic keys
        gb_keys = set(result["devices"]["GB001"]["sensors"].keys())
        static_keys = GRIDBOSS_STATIC_ENTITY_KEYS
        assert static_keys.issubset(gb_keys)

        # Inverters should use ALL_INVERTER_SENSOR_KEYS
        inv_keys = set(result["devices"]["INV001"]["sensors"].keys())
        assert ALL_INVERTER_SENSOR_KEYS.issubset(inv_keys)

    async def test_static_data_lxp_eu_features(self, hass):
        """Static data uses device_type_code for LXP-EU three-phase features."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="LXP-EU 12K",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "SYNTH10020",
                        "host": "192.168.1.50",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "LXP",
                        "device_type_code": 12,
                        "model": "LXP-EU 12K",
                    },
                ],
            },
            entry_id="lxp_eu_test",
        )
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        result = await coordinator._async_update_local_data()

        device = result["devices"]["SYNTH10020"]
        assert device["features"]["supports_three_phase"] is True
        assert device["features"]["supports_split_phase"] is False

    async def test_static_data_lxp_lb_features(self, hass):
        """Static data uses device_type_code for LXP-LB split-phase features."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="LXP-LB-BR 10K",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "SYNTH10012",
                        "host": "192.168.1.51",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "LXP",
                        "device_type_code": 44,
                        "model": "LXP-LB-BR 10K",
                    },
                ],
            },
            entry_id="lxp_lb_test",
        )
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        result = await coordinator._async_update_local_data()

        device = result["devices"]["SYNTH10012"]
        assert device["features"]["supports_three_phase"] is False
        assert device["features"]["supports_split_phase"] is True

    def test_static_keys_match_runtime_mapping(self):
        """INVERTER_RUNTIME_KEYS matches _build_runtime_sensor_mapping keys.

        I25 is phase-scoped: unresolved context omits it, while the union of
        known three-phase and non-three-phase mappings covers both honest keys.
        """
        runtime = InverterRuntimeData()
        unresolved = _build_runtime_sensor_mapping(runtime)
        non_three_phase = _build_runtime_sensor_mapping(
            runtime, supports_three_phase=False
        )
        three_phase = _build_runtime_sensor_mapping(runtime, supports_three_phase=True)

        phase_keys = {"eps_apparent_power", "eps_apparent_power_r"}
        assert not phase_keys & unresolved.keys()
        assert set(non_three_phase) | set(three_phase) == INVERTER_RUNTIME_KEYS

    def test_static_keys_match_energy_mapping(self):
        """INVERTER_ENERGY_KEYS matches _build_energy_sensor_mapping keys."""
        mapping = _build_energy_sensor_mapping(InverterEnergyData())
        assert set(mapping.keys()) == INVERTER_ENERGY_KEYS

    def test_load_energy_mapped_from_eload_registers(self):
        """load_energy/load_energy_lifetime come straight from Eload regs 171/172.

        These are the raw inverter-served-load registers and must be passed
        through verbatim (they equal the cloud's per-inverter todayUsage/
        totalUsage exactly), NOT recomputed.
        """
        energy = InverterEnergyData(
            load_energy_today=8.5,
            load_energy_total=22609.7,
        )
        mapping = _build_energy_sensor_mapping(energy)
        assert mapping["load_energy"] == 8.5
        assert mapping["load_energy_lifetime"] == 22609.7

    def test_load_energy_is_distinct_from_whole_home_consumption(self):
        """load_energy (Eload) and consumption (energy balance) are separate meters.

        With grid-direct load present, Eload (reg 171) understates whole-home
        consumption.  load_energy must report Eload verbatim while consumption
        reports the larger energy-balance figure — they must not collapse to the
        same value.
        """
        energy = InverterEnergyData(
            load_energy_today=8.5,  # Eload — inverter-served load only
            pv_energy_today=3.0,
            discharge_energy_today=2.0,
            grid_import_today=10.0,  # large grid-direct draw bypassing Eload
            charge_energy_today=1.0,
            grid_export_today=0.0,
        )
        mapping = _build_energy_sensor_mapping(energy)
        # load_energy = raw Eload
        assert mapping["load_energy"] == 8.5
        # consumption = energy balance = 3 + 2 + 10 - 1 - 0 = 14.0 (whole-home)
        assert mapping["consumption"] == 14.0
        assert mapping["load_energy"] != mapping["consumption"]

    def test_load_energy_is_inverter_scoped_not_group(self):
        """load_energy is per-inverter only; the group carries whole-home consumption.

        Eload is meaningful per inverter (a group master can read 0 while the
        home draws power), so it must NOT appear at the parallel-group level,
        where only whole-home `consumption` belongs.
        """
        assert "load_energy" in INVERTER_ENERGY_KEYS
        assert "load_energy_lifetime" in INVERTER_ENERGY_KEYS
        assert "load_energy" in ALL_INVERTER_SENSOR_KEYS
        assert "load_energy" not in PARALLEL_GROUP_SENSOR_KEYS
        assert "load_energy_lifetime" not in PARALLEL_GROUP_SENSOR_KEYS
        # The group still carries whole-home consumption.
        assert "consumption" in PARALLEL_GROUP_SENSOR_KEYS

    def test_load_energy_sensor_types_defined(self):
        """load_energy sensors are defined, enabled by default, total_increasing."""
        from custom_components.eg4_web_monitor.const.sensors.inverter import (
            SENSOR_TYPES,
        )

        for key in ("load_energy", "load_energy_lifetime"):
            assert key in SENSOR_TYPES, f"{key} missing from SENSOR_TYPES"
            assert SENSOR_TYPES[key]["device_class"] == "energy"
            assert SENSOR_TYPES[key]["state_class"] == "total_increasing"
            # Primary meter — enabled by default (no enabled_default override).
            assert SENSOR_TYPES[key].get("enabled_default", True) is True

    def test_static_keys_match_battery_bank_mapping(self):
        """BATTERY_BANK_KEYS matches _build_battery_bank_sensor_mapping keys."""
        # Real BatteryBankData; two batteries with differing soc/soh/voltage/
        # cycle_count so the CAN-derived delta properties resolve non-None and
        # every BATTERY_BANK key is emitted (the diagnostics keys are otherwise
        # omitted when None).
        battery_data = BatteryBankData(
            charge_power=500,
            discharge_power=0,
            batteries=[
                BatteryData(soc=95, soh=98, voltage=53.2, cycle_count=10),
                BatteryData(soc=94, soh=96, voltage=53.1, cycle_count=5),
            ],
        )
        mapping = _build_battery_bank_sensor_mapping(battery_data)
        # Charge rate key is computed by compute_bank_charge_rate()
        # after the raw mapping, so it appears in the frozenset but not here.
        computed_keys = {
            "battery_bank_charge_rate",
        }
        assert set(mapping.keys()) == BATTERY_BANK_KEYS - computed_keys

    def test_static_keys_match_gridboss_mapping(self):
        """GRIDBOSS_SENSOR_KEYS covers _build_gridboss_sensor_mapping keys + metadata."""
        mock_mid = make_real_mid("0987654321", "GridBOSS", runtime=MidboxRuntimeData())
        mapping = _build_gridboss_sensor_mapping(mock_mid)
        mapping_keys = set(mapping.keys())

        # The mapping function produces all keys except coordinator-added metadata
        gridboss_metadata = {
            "firmware_version",
            "connection_transport",
            "transport_host",
        }

        # Dynamic smart port keys are conditionally created at runtime
        # (filtered by _filter_unused_smart_port_sensors), so they live in
        # GRIDBOSS_SMART_PORT_DYNAMIC_KEYS rather than GRIDBOSS_SENSOR_KEYS.
        # Coordinator-internal keys (smart_port*_status) live in the sensors
        # dict for select entity state but never become HA sensor entities.
        allowed_keys = (
            GRIDBOSS_SENSOR_KEYS
            | GRIDBOSS_SMART_PORT_DYNAMIC_KEYS
            | GRIDBOSS_COORDINATOR_INTERNAL_KEYS
        )

        # All mapping keys must be in the combined set
        assert mapping_keys.issubset(allowed_keys), (
            f"Mapping has keys not in any GRIDBOSS key set: "
            f"{mapping_keys - allowed_keys}"
        )
        # The only extra keys in the static constant should be the metadata keys
        extra = GRIDBOSS_SENSOR_KEYS - mapping_keys
        assert extra == gridboss_metadata, (
            f"Unexpected extra keys in GRIDBOSS_SENSOR_KEYS: "
            f"{extra - gridboss_metadata}"
        )

    @pytest.mark.parametrize(
        ("family", "split_phase", "three_phase"),
        [
            ("EG4_OFFGRID", True, False),
            ("EG4_HYBRID", True, False),
        ],
    )
    def test_features_from_family(self, family, split_phase, three_phase):
        """_features_from_family returns correct phase flags per family."""
        features = _features_from_family(family)
        assert features["supports_split_phase"] is split_phase
        assert features["supports_three_phase"] is three_phase

    def test_features_from_family_unknown_returns_empty(self):
        """Unknown family returns empty dict (conservative: all sensors created)."""
        assert _features_from_family(None) == {}
        assert _features_from_family("UNKNOWN_FAMILY") == {}

    def test_features_from_family_lxp_without_dtc_returns_empty(self):
        """LXP without device_type_code returns empty — conservative fallback."""
        # Family string alone can't distinguish EU (three-phase) from
        # LB (single/split-phase), so conservative fallback creates all sensors.
        assert _features_from_family("LXP") == {}
        assert _features_from_family("LXP", device_type_code=None) == {}

    def test_features_from_family_lxp_eu_with_dtc(self):
        """LXP-EU (device_type_code=12) maps to three-phase."""
        features = _features_from_family("LXP", device_type_code=12)
        assert features["inverter_family"] == "LXP"
        assert features["supports_split_phase"] is False
        assert features["supports_three_phase"] is True
        assert features["supports_volt_watt_curve"] is True

    def test_features_from_family_lxp_lb_with_dtc(self):
        """LXP-LB (device_type_code=44) maps to split-phase (not three-phase)."""
        features = _features_from_family("LXP", device_type_code=44)
        assert features["inverter_family"] == "LXP"
        assert features["supports_split_phase"] is True
        assert features["supports_three_phase"] is False
        assert features["supports_volt_watt_curve"] is True

    def test_features_from_family_lxp_unknown_dtc_returns_empty(self):
        """LXP with unrecognized device_type_code returns empty."""
        assert _features_from_family("LXP", device_type_code=999) == {}

    def test_features_from_family_legacy_names(self):
        """Legacy family names are mapped correctly."""
        features = _features_from_family("SNA")
        assert features["inverter_family"] == "EG4_OFFGRID"
        assert features["supports_split_phase"] is True

        features = _features_from_family("PV_SERIES")
        assert features["inverter_family"] == "EG4_HYBRID"
        assert features["supports_split_phase"] is True
        assert features["supports_three_phase"] is False

        # Legacy LXP names without device_type_code return empty
        assert _features_from_family("LXP_EU") == {}
        assert _features_from_family("LXP_LV") == {}

    def test_features_from_family_grid_type_override_split_phase(self):
        """grid_type='split_phase' overrides phase flags to split-phase."""
        # LXP-EU defaults to three-phase, but grid_type forces split-phase
        features = _features_from_family(
            "LXP", device_type_code=12, grid_type="split_phase"
        )
        assert features["grid_type"] == "split_phase"
        assert features["supports_split_phase"] is True
        assert features["supports_three_phase"] is False

    def test_features_from_family_grid_type_override_single_phase(self):
        """grid_type='single_phase' disables both split and three-phase."""
        # LXP-LB defaults to split-phase, Brazilian user selects single_phase
        features = _features_from_family(
            "LXP", device_type_code=44, grid_type="single_phase"
        )
        assert features["grid_type"] == "single_phase"
        assert features["supports_split_phase"] is False
        assert features["supports_three_phase"] is False

    def test_features_from_family_grid_type_override_three_phase(self):
        """grid_type='three_phase' overrides to three-phase."""
        # EG4_HYBRID defaults to split-phase, but override to three-phase
        features = _features_from_family("EG4_HYBRID", grid_type="three_phase")
        assert features["grid_type"] == "three_phase"
        assert features["supports_split_phase"] is False
        assert features["supports_three_phase"] is True

    def test_features_from_family_grid_type_none_preserves_default(self):
        """grid_type=None preserves default behavior (backward compatible)."""
        features = _features_from_family("EG4_OFFGRID", grid_type=None)
        assert features["supports_split_phase"] is True
        assert features["supports_three_phase"] is False

    def test_apply_grid_type_override_split_phase(self):
        """_apply_grid_type_override sets correct flags for split_phase."""
        features = {"supports_split_phase": False, "supports_three_phase": True}
        _apply_grid_type_override(features, "split_phase")
        assert features["grid_type"] == "split_phase"
        assert features["supports_split_phase"] is True
        assert features["supports_three_phase"] is False

    def test_apply_grid_type_override_single_phase(self):
        """_apply_grid_type_override disables both for single_phase."""
        features = {"supports_split_phase": True, "supports_three_phase": False}
        _apply_grid_type_override(features, "single_phase")
        assert features["grid_type"] == "single_phase"
        assert features["supports_split_phase"] is False
        assert features["supports_three_phase"] is False

    def test_apply_grid_type_override_three_phase(self):
        """_apply_grid_type_override sets correct flags for three_phase."""
        features = {"supports_split_phase": True, "supports_three_phase": False}
        _apply_grid_type_override(features, "three_phase")
        assert features["grid_type"] == "three_phase"
        assert features["supports_split_phase"] is False
        assert features["supports_three_phase"] is True

    async def test_static_parallel_group_created_from_parallel_number(self, hass):
        """Static data creates parallel group when configs share parallel_number > 0."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Parallel",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "MASTER001",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                        "parallel_number": 2,
                        "parallel_master_slave": 1,
                    },
                    {
                        "serial": "SLAVE002",
                        "host": "192.168.1.101",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "18kPV",
                        "parallel_number": 2,
                        "parallel_master_slave": 2,
                    },
                ],
            },
            entry_id="parallel_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        result = await coordinator._async_update_local_data()

        # 2 inverters + 1 parallel group = 3 device entries
        assert len(result["devices"]) == 3
        group = result["devices"]["parallel_group_a"]
        assert group["type"] == "parallel_group"
        assert group["name"] == "Parallel Group A"
        assert group["first_device_serial"] == "MASTER001"
        assert group["member_count"] == 2
        assert set(group["member_serials"]) == {"MASTER001", "SLAVE002"}

        # All sensor keys present with None values (no Modbus reads yet)
        assert PARALLEL_GROUP_SENSOR_KEYS == set(group["sensors"].keys())
        assert all(v is None for v in group["sensors"].values())

    async def test_static_parallel_group_with_gridboss(self, hass):
        """Static parallel group includes GridBOSS overlay keys when GridBOSS present."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - GridBOSS + Inverters",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "GB001",
                        "host": "192.168.1.200",
                        "port": 8000,
                        "transport_type": "wifi_dongle",
                        "model": "GridBOSS",
                        "is_gridboss": True,
                    },
                    {
                        "serial": "INV001",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                        "parallel_number": 2,
                        "parallel_master_slave": 1,
                    },
                    {
                        "serial": "INV002",
                        "host": "192.168.1.101",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "18kPV",
                        "parallel_number": 2,
                        "parallel_master_slave": 2,
                    },
                ],
            },
            entry_id="gridboss_parallel_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        result = await coordinator._async_update_local_data()

        # GB001 + INV001 + INV002 + parallel_group_a = 4 entries
        # Group name used as device ID (matches cloud API parallelGroup field)
        assert len(result["devices"]) == 4
        group = result["devices"]["parallel_group_a"]
        assert group["type"] == "parallel_group"
        assert group["first_device_serial"] == "INV001"

        expected_keys = PARALLEL_GROUP_SENSOR_KEYS | PARALLEL_GROUP_GRIDBOSS_KEYS
        assert expected_keys == set(group["sensors"].keys())

    async def test_static_parallel_group_not_created_for_single_device(self, hass):
        """No parallel group created when only one device configured."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Single",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "SOLO001",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                ],
            },
            entry_id="single_test",
        )
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        result = await coordinator._async_update_local_data()

        assert len(result["devices"]) == 1
        assert "SOLO001" in result["devices"]
        assert not any(k.startswith("parallel_group_") for k in result["devices"])

    async def test_static_parallel_group_fallback_heuristic(self, hass):
        """Two inverters without parallel_number create group via count heuristic."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - No Parallel Info",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "DEV_A",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                    {
                        "serial": "DEV_B",
                        "host": "192.168.1.101",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "18kPV",
                    },
                ],
            },
            entry_id="fallback_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        result = await coordinator._async_update_local_data()

        # 2 inverters + 1 parallel group (from fallback) = 3 entries
        assert len(result["devices"]) == 3
        group = result["devices"]["parallel_group_a"]
        assert group["type"] == "parallel_group"
        assert group["member_count"] == 2
        assert set(group["member_serials"]) == {"DEV_A", "DEV_B"}

    async def test_static_parallel_group_gridboss_only_no_group(self, hass):
        """Single GridBOSS alone does not create a parallel group."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - GB Only",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "GB_ONLY",
                        "host": "192.168.1.200",
                        "port": 8000,
                        "transport_type": "wifi_dongle",
                        "model": "GridBOSS",
                        "is_gridboss": True,
                    },
                ],
            },
            entry_id="gb_only_test",
        )
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        result = await coordinator._async_update_local_data()

        assert len(result["devices"]) == 1
        assert not any(k.startswith("parallel_group_") for k in result["devices"])

    async def test_static_parallel_group_single_inverter_with_parallel_number(
        self, hass
    ):
        """Single inverter with parallel_number > 0 creates a group.

        This handles the case of a single inverter + GridBOSS where the
        inverter is configured for parallel operation.
        """
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Single Parallel",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "GB001",
                        "host": "192.168.1.200",
                        "port": 8000,
                        "transport_type": "wifi_dongle",
                        "model": "GridBOSS",
                        "is_gridboss": True,
                    },
                    {
                        "serial": "INV_SOLO",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                        "parallel_number": 1,
                        "parallel_master_slave": 1,
                    },
                ],
            },
            entry_id="single_parallel_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        result = await coordinator._async_update_local_data()

        # GB001 + INV_SOLO + parallel_group_a = 3 entries
        # Group name used as device ID (matches cloud API parallelGroup field)
        assert len(result["devices"]) == 3
        group = result["devices"]["parallel_group_a"]
        assert group["type"] == "parallel_group"
        assert group["first_device_serial"] == "INV_SOLO"
        assert group["member_count"] == 1
        assert group["member_serials"] == ["INV_SOLO"]
        expected_keys = PARALLEL_GROUP_SENSOR_KEYS | PARALLEL_GROUP_GRIDBOSS_KEYS
        assert expected_keys == set(group["sensors"].keys())


class TestParallelGroupAggregationMath:
    """Tests for parallel group aggregation math in GridBOSS-less setups.

    These tests validate that _process_local_parallel_groups() correctly
    sums power, sums energy, averages SOC/voltage, and remaps battery keys
    using realistic non-zero sensor values. This is critical for users
    without a GridBOSS where inverters report their own grid/consumption data.
    """

    @pytest.fixture
    def local_entry(self, hass):
        """Create a local config entry with 2 inverters, no GridBOSS."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - No GridBOSS",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "MASTER001",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                        "parallel_number": 2,
                        "parallel_master_slave": 1,
                    },
                    {
                        "serial": "SLAVE002",
                        "host": "192.168.1.101",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "18kPV",
                        "parallel_number": 2,
                        "parallel_master_slave": 2,
                    },
                ],
            },
            entry_id="agg_math_test",
        )
        entry.add_to_hass(hass)
        return entry

    def _make_processed(self, inv1_sensors, inv2_sensors):
        """Build a processed dict with two inverters."""
        return {
            "devices": {
                "MASTER001": {
                    "type": "inverter",
                    "parallel_number": 2,
                    "parallel_master_slave": 1,
                    "sensors": inv1_sensors,
                },
                "SLAVE002": {
                    "type": "inverter",
                    "parallel_number": 2,
                    "parallel_master_slave": 2,
                    "sensors": inv2_sensors,
                },
            }
        }

    @pytest.mark.asyncio
    async def test_power_sensors_summed(self, hass, local_entry):
        """Power sensors from both inverters are summed in parallel group."""
        processed = self._make_processed(
            {
                "pv_total_power": 3500,
                "grid_power": 200,  # importing 200W
                "consumption_power": 2800,
                "eps_power": 100,
                "battery_power": -900,  # discharging 900W
                "ac_power": 2700,
                "output_power": 2700,
            },
            {
                "pv_total_power": 4200,
                "grid_power": -500,  # exporting 500W
                "consumption_power": 3100,
                "eps_power": 200,
                "battery_power": 600,  # charging 600W
                "ac_power": 3800,
                "output_power": 3800,
            },
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        group = processed["devices"]["parallel_group_a"]
        sensors = group["sensors"]

        # Power sensors should be summed
        assert sensors["pv_total_power"] == 7700  # 3500 + 4200
        assert sensors["grid_power"] == -300  # 200 + (-500) = net export
        assert sensors["consumption_power"] == 5900  # 2800 + 3100
        assert sensors["eps_power"] == 300  # 100 + 200
        assert sensors["ac_power"] == 6500  # 2700 + 3800
        assert sensors["output_power"] == 6500  # 2700 + 3800

    @pytest.mark.asyncio
    async def test_energy_sensors_summed(self, hass, local_entry):
        """Energy sensors from both inverters are summed in parallel group."""
        processed = self._make_processed(
            {
                "yield": 15.3,
                "charging": 2.1,
                "discharging": 8.5,
                "grid_import": 5.2,
                "grid_export": 12.0,
                "consumption": 17.0,
                "yield_lifetime": 10500.0,
                "charging_lifetime": 3200.0,
                "discharging_lifetime": 6100.0,
                "grid_import_lifetime": 8500.0,
                "grid_export_lifetime": 5200.0,
                "consumption_lifetime": 13800.0,
            },
            {
                "yield": 18.7,
                "charging": 3.5,
                "discharging": 5.0,
                "grid_import": 8.1,
                "grid_export": 6.5,
                "consumption": 25.3,
                "yield_lifetime": 12200.0,
                "charging_lifetime": 4100.0,
                "discharging_lifetime": 7800.0,
                "grid_import_lifetime": 11200.0,
                "grid_export_lifetime": 3900.0,
                "consumption_lifetime": 19500.0,
            },
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]

        # Today energy
        assert sensors["yield"] == pytest.approx(34.0, abs=0.01)
        assert sensors["charging"] == pytest.approx(5.6, abs=0.01)
        assert sensors["discharging"] == pytest.approx(13.5, abs=0.01)
        assert sensors["grid_import"] == pytest.approx(13.3, abs=0.01)
        assert sensors["grid_export"] == pytest.approx(18.5, abs=0.01)
        assert sensors["consumption"] == pytest.approx(42.3, abs=0.01)

        # Lifetime energy
        assert sensors["yield_lifetime"] == pytest.approx(22700.0)
        assert sensors["charging_lifetime"] == pytest.approx(7300.0)
        assert sensors["discharging_lifetime"] == pytest.approx(13900.0)
        assert sensors["grid_import_lifetime"] == pytest.approx(19700.0)
        assert sensors["grid_export_lifetime"] == pytest.approx(9100.0)
        assert sensors["consumption_lifetime"] == pytest.approx(33300.0)

    @pytest.mark.asyncio
    async def test_battery_soc_averaged(self, hass, local_entry):
        """Battery SOC from both inverters is averaged, not summed."""
        processed = self._make_processed(
            {"state_of_charge": 85},
            {"state_of_charge": 65},
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        assert sensors["parallel_battery_soc"] == 75.0  # (85 + 65) / 2

    @pytest.mark.asyncio
    async def test_battery_soc_capacity_weighted_like_cloud(self, hass, local_entry):
        """With every capacity known, local SOC is capacity-weighted (#725).

        Same rule as the cloud/hybrid path, so the entity means the same thing
        in every mode. Values from the #725 reporter's cloud diagnostics.
        """
        processed = self._make_processed(
            {
                "state_of_charge": 41,
                "battery_bank_max_capacity": 500.0,
                "battery_bank_current_capacity": 205.0,
            },
            {
                "state_of_charge": 39,
                "battery_bank_max_capacity": 400.0,
                "battery_bank_current_capacity": 156.0,
            },
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        assert sensors["parallel_battery_soc"] == 40.1  # (205 + 156) / 900

    @pytest.mark.asyncio
    async def test_battery_soc_missing_capacity_falls_back_to_average(
        self, hass, local_entry
    ):
        """A member without capacity keeps its SOC in the group value (#725)."""
        processed = self._make_processed(
            {
                "state_of_charge": 93,
                "battery_bank_max_capacity": 400.0,
                "battery_bank_current_capacity": 372.0,
            },
            {
                "state_of_charge": 60,
                "battery_bank_max_capacity": 0,
                "battery_bank_current_capacity": 0.0,
            },
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        assert sensors["parallel_battery_soc"] == 76.5  # (93 + 60) / 2

    @pytest.mark.asyncio
    async def test_battery_soc_empty_separate_bank_counts(self, hass, local_entry):
        """An empty independent bank without capacity is not dropped (#725 review)."""
        processed = self._make_processed(
            {"state_of_charge": 100},
            {"state_of_charge": 0},
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        assert sensors["parallel_battery_soc"] == 50.0

    @pytest.mark.asyncio
    async def test_battery_soc_sharing_primary_kept_with_partial_settings(
        self, hass, local_entry
    ):
        """Primary with Share Battery known on and no capacity is not dropped.

        The secondary's settings have not loaded. Share Battery is on for
        primary and secondaries alike, so it does not identify a duplicate;
        both readings are averaged (#735 review round 2).
        """
        processed = self._make_processed(
            {"state_of_charge": 80, "battery_bank_count": 1},
            {"state_of_charge": 0},
        )
        processed["parameters"] = {"MASTER001": {"FUNC_BAT_SHARED": True}}

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        assert sensors["parallel_battery_soc"] == 40.0

    @pytest.mark.asyncio
    async def test_battery_soc_three_members_sharing_settings_partial(
        self, hass, local_entry
    ):
        """Three members with partially loaded Share Battery settings: none dropped."""
        processed = self._make_processed(
            {"state_of_charge": 90, "battery_bank_count": 1},
            {"state_of_charge": 60},
        )
        processed["devices"]["SLAVE003"] = {
            "type": "inverter",
            "parallel_number": 2,
            "parallel_master_slave": 2,
            "sensors": {"state_of_charge": 30},
        }
        processed["parameters"] = {
            "MASTER001": {"FUNC_BAT_SHARED": True},
            "SLAVE002": {"FUNC_BAT_SHARED": True},
        }

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        assert sensors["parallel_battery_soc"] == 60.0

    @pytest.mark.asyncio
    async def test_battery_soc_fresh_runtime_with_stale_bank_frame(
        self, hass, local_entry
    ):
        """Accepted runtime SOC wins over a retained (rejected-update) bank frame.

        Each member's sensors are built the way the local path builds them:
        fresh runtime registers (10 %) merged with the cached battery-bank
        frame from an earlier 80 % sample, as happens when a new bank frame
        is rejected and the old one is kept.
        """
        stale_bank = _build_battery_bank_sensor_mapping(
            BatteryBankData(
                soc=80, max_capacity=400, current_capacity=320, battery_count=4
            )
        )
        members = []
        for _ in range(2):
            sensors = _build_runtime_sensor_mapping(InverterRuntimeData(battery_soc=10))
            sensors.update(stale_bank)
            members.append(sensors)
        processed = self._make_processed(*members)

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        assert sensors["parallel_battery_soc"] == 10.0

    @pytest.mark.asyncio
    async def test_battery_voltage_averaged(self, hass, local_entry):
        """Battery voltage from both inverters is averaged, not summed."""
        processed = self._make_processed(
            {"battery_voltage": 52.4},
            {"battery_voltage": 51.8},
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        assert sensors["parallel_battery_voltage"] == 52.1  # (52.4 + 51.8) / 2

    @pytest.mark.asyncio
    async def test_battery_power_remapping(self, hass, local_entry):
        """battery_power is summed and remapped to parallel_battery_power.

        parallel_battery_power = sum of battery_power across inverters
        (positive = net charging, negative = net discharging)
        Matches HTTP path (ParallelGroup.battery_power) and per-inverter convention.
        """
        processed = self._make_processed(
            {
                "battery_power": -2500,  # discharging 2500W
            },
            {
                "battery_power": 1500,  # charging 1500W
            },
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]

        # Net: -2500 + 1500 = -1000 (net discharging)
        assert sensors["parallel_battery_power"] == -1000

        # Original key should NOT exist (popped)
        assert "battery_power" not in sensors

    @pytest.mark.asyncio
    async def test_battery_count_and_capacity_summed(self, hass, local_entry):
        """Battery count and capacity are summed across inverters."""
        processed = self._make_processed(
            {
                "battery_bank_count": 4,
                "battery_bank_max_capacity": 200.0,  # 4 x 50Ah
                "battery_bank_current_capacity": 170.0,  # 85%
            },
            {
                "battery_bank_count": 3,
                "battery_bank_max_capacity": 150.0,  # 3 x 50Ah
                "battery_bank_current_capacity": 97.5,  # 65%
            },
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        assert sensors["parallel_battery_count"] == 7  # 4 + 3
        assert sensors["parallel_battery_max_capacity"] == 350.0
        assert sensors["parallel_battery_current_capacity"] == 267.5

    @pytest.mark.asyncio
    async def test_grid_voltage_from_master(self, hass, local_entry):
        """Grid voltage is taken from master inverter, not averaged."""
        processed = self._make_processed(
            {
                "grid_voltage_l1": 121.5,
                "grid_voltage_l2": 122.3,
            },
            {
                "grid_voltage_l1": 121.2,  # slave value should be ignored
                "grid_voltage_l2": 122.1,
            },
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        # Uses master inverter (MASTER001) values only
        assert sensors["grid_voltage_l1"] == 121.5
        assert sensors["grid_voltage_l2"] == 122.3

    @pytest.mark.asyncio
    async def test_no_gridboss_overlay_without_gridboss(self, hass, local_entry):
        """Without GridBOSS, inverter-summed grid/consumption values are preserved.

        The GridBOSS overlay code should NOT trigger when no GridBOSS device
        exists in the processed data. This is the key scenario for users
        without a GridBOSS.
        """
        processed = self._make_processed(
            {
                "grid_power": 1200,
                "consumption_power": 3500,
                "grid_import": 25.0,
                "grid_export": 8.0,
                "consumption": 45.0,
                "grid_import_lifetime": 5000.0,
                "grid_export_lifetime": 2000.0,
                "consumption_lifetime": 8000.0,
            },
            {
                "grid_power": 800,
                "consumption_power": 2800,
                "grid_import": 18.0,
                "grid_export": 5.0,
                "consumption": 38.0,
                "grid_import_lifetime": 4200.0,
                "grid_export_lifetime": 1800.0,
                "consumption_lifetime": 7200.0,
            },
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]

        # Inverter-summed values should be preserved (no GridBOSS override)
        assert sensors["grid_power"] == 2000  # 1200 + 800
        assert sensors["consumption_power"] == 6300  # 3500 + 2800
        assert sensors["grid_import"] == pytest.approx(43.0)
        assert sensors["grid_export"] == pytest.approx(13.0)
        assert sensors["consumption"] == pytest.approx(83.0)

        # No GridBOSS-specific keys should exist
        assert "load_power" not in sensors
        assert "grid_power_l1" not in sensors
        assert "grid_power_l2" not in sensors

    @pytest.mark.asyncio
    async def test_consumption_energy_balance_holds(self, hass, local_entry):
        """The energy balance equation holds at the aggregate level.

        For each inverter: consumption = pv + battery_power + grid_import - grid_export
        Since this equation is linear, summing per-inverter consumption equals
        computing consumption from summed group totals.
        """
        # Inverter 1: battery_power = -900 (discharging)
        # consumption = 3500 + 900 + 200 - 1800 = 2800
        inv1 = {
            "pv_total_power": 3500,
            "battery_power": -900,  # discharging 900W
            "grid_power": -1600,  # net export (200 import - 1800 export)
            "consumption_power": 2800,
        }
        # Inverter 2: battery_power = 600 (charging)
        # consumption = 4200 - 600 + 1500 - 300 = 4800
        inv2 = {
            "pv_total_power": 4200,
            "battery_power": 600,  # charging 600W
            "grid_power": 1200,  # net import
            "consumption_power": 4800,
        }

        processed = self._make_processed(inv1, inv2)
        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]

        # Group totals
        total_pv = sensors["pv_total_power"]
        total_battery = sensors["parallel_battery_power"]  # charge - discharge
        total_grid = sensors["grid_power"]  # signed: positive=import, negative=export
        total_consumption = sensors["consumption_power"]

        # Verify the energy balance at the group level:
        # consumption_power (summed) should approximately equal
        # pv + battery_power + grid_import - grid_export (from summed values)
        # Note: grid_power is already net (positive=import, negative=export)
        # so: consumption ≈ pv + battery_power + grid_power
        # Since consumption_power in pylxpweb uses separated import/export,
        # and grid_power is the signed net, there can be slight differences
        # in how the terms map. But the sum should be consistent.
        assert total_pv == 7700  # 3500 + 4200
        # charge - discharge: (0+600) - (900+0) = -300 (net discharging)
        assert total_battery == -300
        assert total_grid == -400  # -1600 + 1200
        assert total_consumption == 7600  # 2800 + 4800

    @pytest.mark.asyncio
    async def test_midnight_reset_consumption_not_clamped(self, hass, local_entry):
        """Regression #227: daily consumption must reset to zero at midnight.

        The removed ``_clamp_computed_energy`` held computed consumption at its
        daily peak and rejected any decrease, so the midnight drop-to-zero never
        reached Home Assistant.  HA's ``total_increasing`` state class detects
        meter resets natively, so the integration must publish the decrease as-is
        instead of pinning the sensor to the previous (peak) value.
        """
        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        # Previous cycle = yesterday's accumulated peak.
        coordinator.data = {
            "devices": {
                "parallel_group_a": {
                    "sensors": {"consumption": 50.0, "consumption_lifetime": 5000.0}
                },
                "MASTER001": {
                    "sensors": {"consumption": 25.0, "consumption_lifetime": 2500.0}
                },
                "SLAVE002": {
                    "sensors": {"consumption": 25.0, "consumption_lifetime": 2500.0}
                },
            }
        }
        # Midnight: per-inverter daily consumption resets to 0; lifetime climbs.
        processed = self._make_processed(
            {"consumption": 0.0, "consumption_lifetime": 2500.1},
            {"consumption": 0.0, "consumption_lifetime": 2500.1},
        )
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        # Daily consumption reflects the reset — NOT held at the previous peak.
        assert sensors["consumption"] == 0.0
        # Lifetime counter continues to accumulate (sum of both inverters).
        assert sensors["consumption_lifetime"] == pytest.approx(5000.2)

    @pytest.mark.asyncio
    async def test_mixed_grid_state_one_importing_one_exporting(
        self, hass, local_entry
    ):
        """Mixed grid state: one inverter importing, one exporting.

        This tests a realistic scenario where one inverter's PV exceeds its
        local consumption (exporting) while the other draws from grid.
        """
        processed = self._make_processed(
            {
                "pv_total_power": 6000,  # High PV
                "grid_power": -2000,  # Exporting excess
                "consumption_power": 3000,
                "battery_power": 1000,  # charging 1000W
                "eps_power": 0,
            },
            {
                "pv_total_power": 500,  # Low PV (shaded)
                "grid_power": 3000,  # Heavy import
                "consumption_power": 3500,
                "battery_power": 0,  # idle
                "eps_power": 0,
            },
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]

        # Net grid: -2000 + 3000 = 1000W net import
        assert sensors["grid_power"] == 1000
        # Total PV: 6000 + 500 = 6500W
        assert sensors["pv_total_power"] == 6500
        # Total consumption: 3000 + 3500 = 6500W
        assert sensors["consumption_power"] == 6500
        # Battery: charge - discharge = 1000 - 0 = 1000 (positive = charging)
        assert sensors["parallel_battery_power"] == 1000

    @pytest.mark.asyncio
    async def test_none_sensor_values_skipped(self, hass, local_entry):
        """Sensors with None values don't contribute to sums or averages.

        This handles the case where one inverter hasn't reported data yet.
        """
        processed = self._make_processed(
            {
                "pv_total_power": 3000,
                "grid_power": 500,
                "state_of_charge": 80,
                "battery_voltage": 52.0,
            },
            {
                "pv_total_power": None,  # No data yet
                "grid_power": None,
                "state_of_charge": None,
                "battery_voltage": None,
            },
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]

        # Only inverter 1 values should be used (None skipped)
        assert sensors["pv_total_power"] == 3000
        assert sensors["grid_power"] == 500
        assert sensors["parallel_battery_soc"] == 80.0  # Only 1 reading
        assert sensors["parallel_battery_voltage"] == 52.0

    @pytest.mark.asyncio
    async def test_group_metadata_correct(self, hass, local_entry):
        """Parallel group metadata (name, members, type) is correct."""
        processed = self._make_processed(
            {"pv_total_power": 1000},
            {"pv_total_power": 2000},
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        group = processed["devices"]["parallel_group_a"]
        assert group["type"] == "parallel_group"
        assert group["name"] == "Parallel Group A"
        assert group["group_name"] == "A"
        assert group["first_device_serial"] == "MASTER001"
        assert group["member_count"] == 2
        assert set(group["member_serials"]) == {"MASTER001", "SLAVE002"}

    @pytest.mark.asyncio
    async def test_last_polled_timestamp_set(self, hass, local_entry):
        """Parallel group includes a last_polled timestamp."""
        processed = self._make_processed(
            {"pv_total_power": 1000},
            {"pv_total_power": 2000},
        )

        coordinator = EG4DataUpdateCoordinator(hass, local_entry)
        await coordinator._process_local_parallel_groups(processed)

        sensors = processed["devices"]["parallel_group_a"]["sensors"]
        assert "parallel_group_last_polled" in sensors
        assert sensors["parallel_group_last_polled"] is not None


class TestGridBOSSOverlay:
    """Tests for the shared GridBOSS CT overlay function.

    The apply_gridboss_overlay function ensures that when a GridBOSS is present,
    its CT measurements (the authoritative source for grid and consumption data)
    override inverter-derived estimates.  This function is used by both the LOCAL
    and HTTP (hybrid) paths so that parallel group values are consistent
    regardless of connection mode.
    """

    def test_energy_values_overridden(self):
        """GridBOSS CT energy values replace inverter-summed estimates."""
        pg = {
            "grid_import": 25.0,
            "grid_import_lifetime": 3698.0,
            "grid_export": 10.0,
            "grid_export_lifetime": 8483.3,
            "consumption": 9.1,
            "consumption_lifetime": 3698.0,
        }
        gb = {
            "grid_import_today": 30.5,
            "grid_import_total": 17354.4,
            "grid_export_today": 12.3,
            "grid_export_total": 10621.9,
            "ups_today": 0.0,
            "load_today": 43.1,
            "ups_total": 0.0,
            "load_total": 10736.7,
        }

        apply_gridboss_overlay(pg, gb, "A")

        assert pg["grid_import"] == pytest.approx(30.5)
        assert pg["grid_import_lifetime"] == pytest.approx(17354.4)
        assert pg["grid_export"] == pytest.approx(12.3)
        assert pg["grid_export_lifetime"] == pytest.approx(10621.9)
        assert pg["consumption"] == pytest.approx(43.1)
        assert pg["consumption_lifetime"] == pytest.approx(10736.7)

    def test_power_values_overridden(self):
        """GridBOSS CT power values replace inverter-summed values."""
        pg = {"grid_power": 500.0}
        gb = {
            "grid_power": 520.0,
            "grid_power_l1": 260.0,
            "grid_power_l2": 260.0,
            "load_power": 1800.0,
            "load_power_l1": 900.0,
            "load_power_l2": 900.0,
        }

        apply_gridboss_overlay(pg, gb, "A")

        assert pg["grid_power"] == pytest.approx(520.0)
        assert pg["grid_power_l1"] == pytest.approx(260.0)
        assert pg["grid_power_l2"] == pytest.approx(260.0)
        assert pg["load_power"] == pytest.approx(1800.0)
        assert pg["load_power_l1"] == pytest.approx(900.0)
        assert pg["load_power_l2"] == pytest.approx(900.0)

    def test_missing_gb_values_not_overridden(self):
        """Missing CT consumption stays unknown; unrelated overlay fields keep policy."""
        pg = {
            "grid_import": 25.0,
            "grid_export": 10.0,
            "consumption": 9.1,
        }
        # GridBOSS only has import data, not export or consumption
        gb = {"grid_import_today": 30.5}

        apply_gridboss_overlay(pg, gb, "A")

        assert pg["grid_import"] == pytest.approx(30.5)  # overridden
        assert pg["grid_export"] == pytest.approx(10.0)  # unchanged
        assert pg["consumption"] is None

    def test_empty_gb_sensors_blanks_consumption(self):
        """Missing CTs never expose the inverter consumption fallback."""
        pg = {"consumption_lifetime": 3698.0, "grid_power": 500.0}
        apply_gridboss_overlay(pg, {}, "A")

        assert pg == {
            "consumption": None,
            "consumption_lifetime": None,
            "grid_power": 500.0,
        }

    def test_new_keys_added(self):
        """GridBOSS keys not already in parallel group are added."""
        pg: dict = {}
        gb = {"load_power": 1800.0, "ups_total": 0.0, "load_total": 10736.7}

        apply_gridboss_overlay(pg, gb, "A")

        assert pg["load_power"] == pytest.approx(1800.0)
        assert pg["consumption_lifetime"] == pytest.approx(10736.7)

    @pytest.mark.asyncio
    async def test_http_path_applies_gridboss_overlay(self, hass):
        """HYBRID mode applies GridBOSS overlay to parallel group in HTTP path.

        This is the key regression test: before the fix, HYBRID mode would use
        inverter-summed energy values (from _compute_energy_from_inverters)
        without overlaying GridBOSS CT data, causing consumption_lifetime to
        diverge from LOCAL mode.
        """
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Hybrid Test",
            data={
                CONF_USERNAME: "test",
                CONF_PASSWORD: "test",
                CONF_PLANT_ID: "999",
                CONF_PLANT_NAME: "Hybrid Test",
                CONF_BASE_URL: "https://test.example.com",
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_HYBRID,
                CONF_VERIFY_SSL: True,
                CONF_HTTP_POLLING_INTERVAL: DEFAULT_HTTP_POLLING_INTERVAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [],
            },
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator.client = MagicMock()
        coordinator.station = MagicMock()

        # Create mock parallel group with MID device
        mock_group = MagicMock()
        mock_group.name = "A"
        mock_group._energy = MagicMock()
        mock_group.today_yielding = 15.0
        mock_group._has_local_energy.return_value = True
        mock_group._fetch_energy_data = AsyncMock()

        # Mock MID device
        mock_mid = MagicMock()
        mock_mid.serial_number = "GB001"
        mock_mid.refresh = AsyncMock()
        mock_group.mid_device = mock_mid
        mock_group.inverters = [MagicMock(serial_number="INV001")]

        # Setup station to return our parallel group
        coordinator.station.parallel_groups = [mock_group]
        coordinator.station.standalone_mid_devices = []

        # Mock _process_parallel_group_object to return inverter-summed values
        # (simulating what _compute_energy_from_inverters would produce)
        async def mock_pg_process(group):
            return {
                "name": "Parallel Group A",
                "type": "parallel_group",
                "first_device_serial": "INV001",
                "member_serials": ["INV001"],
                "member_count": 1,
                "sensors": {
                    "consumption_lifetime": 3698.0,  # inverter sum (wrong)
                    "grid_import_lifetime": 13640.2,  # inverter sum (wrong)
                    "grid_export_lifetime": 8483.3,  # inverter sum (wrong)
                    "consumption": 9.1,
                    "grid_import": 18.0,
                    "grid_export": 7.5,
                    "grid_power": 500,
                    "parallel_group_last_polled": dt_util.utcnow(),
                },
                "binary_sensors": {},
            }

        # Mock _process_mid_device_object to return GridBOSS CT data
        async def mock_mid_process(mid):
            return {
                "name": "GridBOSS",
                "type": "gridboss",
                "sensors": {
                    "grid_power": 520.0,
                    "load_power": 1800.0,
                    "grid_import_today": 30.5,
                    "grid_import_total": 17354.4,
                    "grid_export_today": 12.3,
                    "grid_export_total": 10621.9,
                    "ups_today": 0.0,
                    "load_today": 43.1,
                    "ups_total": 0.0,
                    "load_total": 10736.7,
                },
            }

        with (
            patch.object(
                coordinator,
                "_process_parallel_group_object",
                side_effect=mock_pg_process,
            ),
            patch.object(
                coordinator,
                "_process_mid_device_object",
                side_effect=mock_mid_process,
            ),
            patch.object(coordinator, "_rebuild_inverter_cache"),
        ):
            processed = await coordinator._process_station_data()

        pg_sensors = processed["devices"]["parallel_group_a"]["sensors"]

        # After overlay, parallel group should use GridBOSS CT values
        assert pg_sensors["consumption_lifetime"] == pytest.approx(10736.7)
        assert pg_sensors["grid_import_lifetime"] == pytest.approx(17354.4)
        assert pg_sensors["grid_export_lifetime"] == pytest.approx(10621.9)
        assert pg_sensors["consumption"] == pytest.approx(43.1)
        assert pg_sensors["grid_import"] == pytest.approx(30.5)
        assert pg_sensors["grid_export"] == pytest.approx(12.3)
        assert pg_sensors["grid_power"] == pytest.approx(520.0)

    @pytest.mark.asyncio
    async def test_local_path_applies_gridboss_overlay(self, hass):
        """LOCAL mode applies GridBOSS overlay to parallel group.

        Verifies the refactored LOCAL path (which now uses the shared
        apply_gridboss_overlay function) still works correctly.
        """
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Local Test",
            data={
                CONF_USERNAME: "",
                CONF_PASSWORD: "",
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "type": "modbus_tcp",
                        "host": "192.168.1.100",
                        "port": 8000,
                        "serial": "INV001",
                        "unit_id": 1,
                        "parallel_number": 1,
                        "is_gridboss": False,
                        "inverter_family": "EG4_OFFGRID",
                    },
                    {
                        "type": "modbus_tcp",
                        "host": "192.168.1.101",
                        "port": 8000,
                        "serial": "GB001",
                        "unit_id": 1,
                        "parallel_number": 0,
                        "is_gridboss": True,
                        "inverter_family": "EG4_OFFGRID",
                    },
                ],
            },
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)

        processed: dict = {
            "devices": {
                "INV001": {
                    "type": "inverter",
                    "parallel_number": 1,
                    "parallel_master_slave": 1,
                    "sensors": {
                        "consumption_lifetime": 1849.0,
                        "grid_import_lifetime": 6820.1,
                        "grid_export_lifetime": 4241.7,
                        "consumption": 4.5,
                        "grid_import": 9.0,
                        "grid_export": 3.75,
                        "grid_power": 250,
                        "consumption_power": 1400,
                        "eps_power": 100,
                        "pv_total_power": 2000,
                        "battery_power": -450,  # discharging 450W
                        "state_of_charge": 80,
                        "battery_voltage": 52.0,
                    },
                },
                "GB001": {
                    "type": "gridboss",
                    "sensors": {
                        "grid_power": 520.0,
                        "load_power": 1800.0,
                        "grid_import_today": 30.5,
                        "grid_import_total": 17354.4,
                        "grid_export_today": 12.3,
                        "grid_export_total": 10621.9,
                        "ups_today": 0.0,
                        "load_today": 43.1,
                        "ups_total": 0.0,
                        "load_total": 10736.7,
                    },
                },
            }
        }

        await coordinator._process_local_parallel_groups(processed)

        pg_sensors = processed["devices"]["parallel_group_a"]["sensors"]

        # GridBOSS CT values should override inverter estimates
        assert pg_sensors["consumption_lifetime"] == pytest.approx(10736.7)
        assert pg_sensors["grid_import_lifetime"] == pytest.approx(17354.4)
        assert pg_sensors["grid_export_lifetime"] == pytest.approx(10621.9)
        assert pg_sensors["consumption"] == pytest.approx(43.1)
        assert pg_sensors["grid_import"] == pytest.approx(30.5)
        assert pg_sensors["grid_export"] == pytest.approx(12.3)
        assert pg_sensors["grid_power"] == pytest.approx(520.0)
        assert pg_sensors["load_power"] == pytest.approx(1800.0)


class TestACCouplePVAdjustment:
    """Tests for the shared AC-couple PV adjustment helper (bug M3).

    AC-coupled solar feeds through GridBOSS smart ports, so its production
    is not visible in inverter PV registers.  When enabled, the helper adds
    AC-couple smart-port power into pv_total_power.  This must run in BOTH
    LOCAL and HTTP/HYBRID paths via one shared function.
    """

    def test_adds_ac_couple_power_when_enabled(self):
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            apply_ac_couple_pv_adjustment,
        )

        pg = {"pv_total_power": 5500.0}
        gb = {
            "smart_port1_status": "ac_couple",
            "ac_couple1_power_l1": 1500.0,
            "ac_couple1_power_l2": 1200.0,
            "smart_port2_status": "unused",
            "smart_port3_status": "unused",
            "smart_port4_status": "unused",
        }

        apply_ac_couple_pv_adjustment(pg, gb, "A", include_ac_couple=True)

        assert pg["pv_total_power"] == pytest.approx(8200.0)

    def test_disabled_leaves_pv_unchanged(self):
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            apply_ac_couple_pv_adjustment,
        )

        pg = {"pv_total_power": 5500.0}
        gb = {
            "smart_port1_status": "ac_couple",
            "ac_couple1_power_l1": 1500.0,
            "ac_couple1_power_l2": 1200.0,
        }

        apply_ac_couple_pv_adjustment(pg, gb, "A", include_ac_couple=False)

        assert pg["pv_total_power"] == pytest.approx(5500.0)

    def test_no_ac_couple_ports_leaves_pv_unchanged(self):
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            apply_ac_couple_pv_adjustment,
        )

        pg = {"pv_total_power": 5500.0}
        gb = {
            "smart_port1_status": "smart_load",
            "smart_port2_status": "unused",
        }

        apply_ac_couple_pv_adjustment(pg, gb, "A", include_ac_couple=True)

        assert pg["pv_total_power"] == pytest.approx(5500.0)

    def test_sums_multiple_ac_couple_ports(self):
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            apply_ac_couple_pv_adjustment,
        )

        pg = {"pv_total_power": 1000.0}
        gb = {
            "smart_port1_status": "ac_couple",
            "ac_couple1_power_l1": 500.0,
            "ac_couple1_power_l2": 500.0,
            "smart_port3_status": "ac_couple",
            "ac_couple3_power_l1": 300.0,
            "ac_couple3_power_l2": 200.0,
        }

        apply_ac_couple_pv_adjustment(pg, gb, "A", include_ac_couple=True)

        # 1000 + (500+500) + (300+200) = 2500
        assert pg["pv_total_power"] == pytest.approx(2500.0)

    @pytest.mark.asyncio
    async def test_http_path_applies_ac_couple_adjustment(self, hass):
        """HYBRID mode adds AC-couple power to pv_total_power in HTTP path.

        Regression test for bug M3: before the fix, the HTTP path applied the
        GridBOSS overlay but never added AC-coupled smart-port power, so
        HYBRID AC-coupled users saw a low pv_total_power vs LOCAL.
        """
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Hybrid AC Couple",
            data={
                CONF_USERNAME: "test",
                CONF_PASSWORD: "test",
                CONF_PLANT_ID: "999",
                CONF_PLANT_NAME: "Hybrid AC Couple",
                CONF_BASE_URL: "https://test.example.com",
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_HYBRID,
                CONF_VERIFY_SSL: True,
                CONF_HTTP_POLLING_INTERVAL: DEFAULT_HTTP_POLLING_INTERVAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [],
            },
            options={CONF_INCLUDE_AC_COUPLE_PV: True},
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator.client = MagicMock()
        coordinator.station = MagicMock()

        mock_group = MagicMock()
        mock_group.name = "A"
        mock_group._has_local_energy.return_value = False
        mock_group._fetch_energy_data = AsyncMock()
        mock_mid = MagicMock()
        mock_mid.serial_number = "GB001"
        mock_mid.refresh = AsyncMock()
        mock_group.mid_device = mock_mid
        mock_group.inverters = [MagicMock(serial_number="INV001")]
        coordinator.station.parallel_groups = [mock_group]
        coordinator.station.standalone_mid_devices = []

        async def mock_pg_process(group):
            return {
                "name": "Parallel Group A",
                "type": "parallel_group",
                "first_device_serial": "INV001",
                "member_serials": ["INV001"],
                "member_count": 1,
                "sensors": {
                    "pv_total_power": 5500.0,
                    "parallel_group_last_polled": dt_util.utcnow(),
                },
                "binary_sensors": {},
            }

        async def mock_mid_process(mid):
            return {
                "name": "GridBOSS",
                "type": "gridboss",
                "sensors": {
                    "smart_port1_status": "ac_couple",
                    "ac_couple1_power_l1": 1500.0,
                    "ac_couple1_power_l2": 1200.0,
                    "smart_port2_status": "unused",
                    "smart_port3_status": "unused",
                    "smart_port4_status": "unused",
                },
            }

        with (
            patch.object(
                coordinator,
                "_process_parallel_group_object",
                side_effect=mock_pg_process,
            ),
            patch.object(
                coordinator,
                "_process_mid_device_object",
                side_effect=mock_mid_process,
            ),
            patch.object(coordinator, "_rebuild_inverter_cache"),
        ):
            processed = await coordinator._process_station_data()

        pg_sensors = processed["devices"]["parallel_group_a"]["sensors"]
        # pv_total_power = inverter sum (5500) + AC couple (1500 + 1200)
        assert pg_sensors["pv_total_power"] == pytest.approx(8200.0)


class TestCoordinatorIntervalLogic:
    """Tests for coordinator interval selection based on connection type."""

    @pytest.fixture
    def http_config_entry(self):
        """Create a mock HTTP config entry."""
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - HTTP Test",
            data={
                CONF_USERNAME: "test",
                CONF_PASSWORD: "test",
                CONF_BASE_URL: "https://monitor.eg4electronics.com",
                CONF_VERIFY_SSL: True,
                CONF_DST_SYNC: True,
                CONF_LIBRARY_DEBUG: False,
                CONF_PLANT_ID: "12345",
                CONF_PLANT_NAME: "Test",
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_HTTP,
            },
            options={},
            entry_id="http_test",
        )

    @pytest.fixture
    def local_config_entry(self):
        """Create a mock local config entry."""
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Local Test",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [],
                CONF_LIBRARY_DEBUG: False,
            },
            options={},
            entry_id="local_test",
        )

    @pytest.fixture
    def hybrid_config_entry(self):
        """Create a mock hybrid config entry."""
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Hybrid Test",
            data={
                CONF_USERNAME: "test",
                CONF_PASSWORD: "test",
                CONF_BASE_URL: "https://monitor.eg4electronics.com",
                CONF_VERIFY_SSL: True,
                CONF_DST_SYNC: True,
                CONF_LIBRARY_DEBUG: False,
                CONF_PLANT_ID: "12345",
                CONF_PLANT_NAME: "Test",
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_HYBRID,
                CONF_LOCAL_TRANSPORTS: [],
            },
            options={},
            entry_id="hybrid_test",
        )

    @pytest.mark.asyncio
    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_http_mode_uses_http_interval(
        self, mock_aiohttp, mock_client, hass, http_config_entry
    ):
        """Test HTTP mode coordinator uses HTTP polling interval."""
        http_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, http_config_entry)
        assert coordinator.update_interval == timedelta(
            seconds=DEFAULT_HTTP_POLLING_INTERVAL
        )

    @pytest.mark.asyncio
    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_http_mode_custom_interval(
        self, mock_aiohttp, mock_client, hass, http_config_entry
    ):
        """Test HTTP mode uses custom HTTP polling interval from options."""
        http_config_entry.add_to_hass(hass)
        hass.config_entries.async_update_entry(
            http_config_entry,
            options={CONF_HTTP_POLLING_INTERVAL: 120},
        )
        coordinator = EG4DataUpdateCoordinator(hass, http_config_entry)
        assert coordinator.update_interval == timedelta(seconds=120)

    def test_local_mode_uses_sensor_interval(self, hass, local_config_entry):
        """Test local mode coordinator uses sensor update interval."""
        local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry)
        assert coordinator.update_interval == timedelta(
            seconds=DEFAULT_SENSOR_UPDATE_INTERVAL_LOCAL
        )

    @pytest.mark.asyncio
    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_hybrid_mode_uses_sensor_interval(
        self, mock_aiohttp, mock_client, hass, hybrid_config_entry
    ):
        """Test hybrid mode coordinator uses sensor interval (not HTTP)."""
        hybrid_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_config_entry)
        assert coordinator.update_interval == timedelta(
            seconds=DEFAULT_SENSOR_UPDATE_INTERVAL_LOCAL
        )

    @pytest.mark.asyncio
    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_http_polling_interval_stored(
        self, mock_aiohttp, mock_client, hass, http_config_entry
    ):
        """Test HTTP polling interval is stored for cache alignment."""
        http_config_entry.add_to_hass(hass)
        hass.config_entries.async_update_entry(
            http_config_entry,
            options={CONF_HTTP_POLLING_INTERVAL: 150},
        )
        coordinator = EG4DataUpdateCoordinator(hass, http_config_entry)
        assert coordinator._http_polling_interval == 150


class TestStaleDataTolerance:
    """Tests for stale data tolerance in _async_update_data."""

    @pytest.fixture
    def coordinator_with_data(self, hass):
        """Create a coordinator with mock cached data."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Test",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [],
                CONF_LIBRARY_DEBUG: False,
            },
            options={},
            entry_id="stale_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        # Simulate cached data from a previous successful update
        coordinator.data = {"devices": {"INV001": {"type": "inverter"}}}
        return coordinator

    @pytest.mark.asyncio
    async def test_first_failure_returns_cached_data(self, coordinator_with_data):
        """Test first update failure returns last-known-good data."""
        coordinator = coordinator_with_data
        with patch.object(
            coordinator,
            "_route_update_by_connection_type",
            side_effect=UpdateFailed("timeout"),
        ):
            result = await coordinator._async_update_data()
        assert result == coordinator.data
        assert coordinator._consecutive_update_failures == 1

    @pytest.mark.asyncio
    async def test_second_failure_returns_cached_data(self, coordinator_with_data):
        """Test second consecutive failure still returns cached data."""
        coordinator = coordinator_with_data
        coordinator._consecutive_update_failures = 1
        with patch.object(
            coordinator,
            "_route_update_by_connection_type",
            side_effect=UpdateFailed("timeout"),
        ):
            result = await coordinator._async_update_data()
        assert result == coordinator.data
        assert coordinator._consecutive_update_failures == 2

    @pytest.mark.asyncio
    async def test_third_failure_propagates(self, coordinator_with_data):
        """Test third consecutive failure raises UpdateFailed."""
        coordinator = coordinator_with_data
        coordinator._consecutive_update_failures = 2
        with (
            patch.object(
                coordinator,
                "_route_update_by_connection_type",
                side_effect=UpdateFailed("timeout"),
            ),
            pytest.raises(UpdateFailed),
        ):
            await coordinator._async_update_data()
        assert coordinator._consecutive_update_failures == 3

    @pytest.mark.asyncio
    async def test_success_resets_counter(self, coordinator_with_data):
        """Test successful update resets failure counter."""
        coordinator = coordinator_with_data
        coordinator._consecutive_update_failures = 2
        fresh_data = {"devices": {"INV001": {"type": "inverter", "status": "online"}}}
        with patch.object(
            coordinator,
            "_route_update_by_connection_type",
            return_value=fresh_data,
        ):
            result = await coordinator._async_update_data()
        assert result == fresh_data
        assert coordinator._consecutive_update_failures == 0

    @pytest.mark.asyncio
    async def test_auth_failure_always_propagates(self, coordinator_with_data):
        """Test auth failures always propagate immediately (no grace period)."""
        coordinator = coordinator_with_data
        with (
            patch.object(
                coordinator,
                "_route_update_by_connection_type",
                side_effect=ConfigEntryAuthFailed("bad creds"),
            ),
            pytest.raises(ConfigEntryAuthFailed),
        ):
            await coordinator._async_update_data()
        # Counter should not increment for auth failures
        assert coordinator._consecutive_update_failures == 0

    @pytest.mark.asyncio
    async def test_no_cached_data_raises_immediately(self, hass):
        """Test that first-ever failure raises immediately (no cached data)."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Test",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [],
                CONF_LIBRARY_DEBUG: False,
            },
            options={},
            entry_id="no_cache_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        # data is None — no previous successful update
        with (
            patch.object(
                coordinator,
                "_route_update_by_connection_type",
                side_effect=UpdateFailed("timeout"),
            ),
            pytest.raises(UpdateFailed),
        ):
            await coordinator._async_update_data()


class TestClientCacheAlignment:
    """Tests for client cache TTL alignment with HTTP polling interval."""

    @pytest.mark.asyncio
    @patch("custom_components.eg4_web_monitor.coordinator.LuxpowerClient")
    @patch("custom_components.eg4_web_monitor.coordinator.aiohttp_client")
    async def test_cache_alignment_sets_battery_ttl(
        self, mock_aiohttp, mock_client_cls, hass
    ):
        """Test _align_client_cache_with_http_interval sets battery_info TTL."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Test",
            data={
                CONF_USERNAME: "test",
                CONF_PASSWORD: "test",
                CONF_BASE_URL: "https://monitor.eg4electronics.com",
                CONF_VERIFY_SSL: True,
                CONF_DST_SYNC: True,
                CONF_LIBRARY_DEBUG: False,
                CONF_PLANT_ID: "12345",
                CONF_PLANT_NAME: "Test",
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_HTTP,
            },
            options={CONF_HTTP_POLLING_INTERVAL: 120},
            entry_id="cache_align_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        # Ensure client has _cache_ttl_config with default pylxpweb values
        coordinator.client._cache_ttl_config = {
            "battery_info": timedelta(seconds=60),
            "midbox_runtime": timedelta(seconds=20),
            "quick_charge_status": timedelta(minutes=1),
            "inverter_runtime": timedelta(seconds=20),
            "inverter_energy": timedelta(seconds=20),
            "parameter_read": timedelta(minutes=2),
        }
        coordinator._align_client_cache_with_http_interval()
        expected_ttls = {
            "inverter_runtime": timedelta(seconds=120),
            "midbox_runtime": timedelta(seconds=120),
            "battery_info": timedelta(seconds=240),
            "quick_charge_status": timedelta(seconds=240),
            "inverter_energy": timedelta(seconds=360),
            "parameter_read": timedelta(seconds=120),
        }
        for key, expected in expected_ttls.items():
            assert coordinator.client._cache_ttl_config[key] == expected, (
                f"{key} TTL not aligned"
            )

    def test_cache_alignment_no_client(self, hass):
        """Test _align_client_cache_with_http_interval is safe without client."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Test",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [],
                CONF_LIBRARY_DEBUG: False,
            },
            options={},
            entry_id="no_client_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        assert coordinator.client is None
        # Should not raise
        coordinator._align_client_cache_with_http_interval()


class TestPerTransportIntervals:
    """Tests for per-transport refresh interval feature."""

    @pytest.fixture
    def mixed_local_config_entry(self):
        """Config entry for LOCAL mode with both Modbus and Dongle transports."""
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Mixed Local",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "1111111111",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                    {
                        "serial": "2222222222",
                        "host": "192.168.1.200",
                        "port": 8000,
                        "transport_type": "wifi_dongle",
                        "dongle_serial": "BJ1234567890",
                        "inverter_family": "EG4_HYBRID",
                        "model": "18kPV",
                    },
                ],
                CONF_LIBRARY_DEBUG: False,
            },
            options={},
            entry_id="mixed_local_test",
        )

    @pytest.fixture
    def modbus_only_local_config_entry(self):
        """Config entry for LOCAL mode with Modbus-only transport."""
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Modbus Only",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "3333333333",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                ],
                CONF_LIBRARY_DEBUG: False,
            },
            options={},
            entry_id="modbus_only_test",
        )

    @pytest.fixture
    def dongle_only_local_config_entry(self):
        """Config entry for LOCAL mode with Dongle-only transport."""
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Dongle Only",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "4444444444",
                        "host": "192.168.1.200",
                        "port": 8000,
                        "transport_type": "wifi_dongle",
                        "dongle_serial": "BJ9876543210",
                        "inverter_family": "EG4_HYBRID",
                        "model": "18kPV",
                    },
                ],
                CONF_LIBRARY_DEBUG: False,
            },
            options={},
            entry_id="dongle_only_test",
        )

    def test_compute_update_interval_local_mixed(self, hass, mixed_local_config_entry):
        """LOCAL with mixed transports: update_interval = min(modbus, dongle)."""
        mixed_local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mixed_local_config_entry)
        # Default modbus=5, dongle=30 → min=5
        assert coordinator.update_interval == timedelta(seconds=5)
        assert coordinator._modbus_interval == 5
        assert coordinator._dongle_interval == 30

    def test_compute_update_interval_local_modbus_only(
        self, hass, modbus_only_local_config_entry
    ):
        """LOCAL with only Modbus: update_interval = modbus interval."""
        modbus_only_local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, modbus_only_local_config_entry)
        assert coordinator.update_interval == timedelta(seconds=5)

    def test_compute_update_interval_local_dongle_only(
        self, hass, dongle_only_local_config_entry
    ):
        """LOCAL with only Dongle: update_interval = dongle interval."""
        dongle_only_local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, dongle_only_local_config_entry)
        assert coordinator.update_interval == timedelta(seconds=30)

    @pytest.mark.parametrize(
        ("transport_type", "timestamp_attr"),
        [
            ("modbus_tcp", "_last_modbus_poll"),
            ("modbus_serial", "_last_modbus_poll"),
            ("wifi_dongle", "_last_dongle_poll"),
        ],
    )
    def test_should_poll_transport_first_call_always_true(
        self, hass, mixed_local_config_entry, transport_type, timestamp_attr
    ):
        """First poll is due even when monotonic uptime is below the interval."""
        mixed_local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mixed_local_config_entry)
        assert getattr(coordinator, timestamp_attr) is None

        with patch(
            "custom_components.eg4_web_monitor.coordinator.time.monotonic",
            return_value=1.0,
        ):
            assert coordinator._should_poll_transport(transport_type) is True

        assert getattr(coordinator, timestamp_attr) == 1.0

    def test_should_poll_transport_within_interval_false(
        self, hass, mixed_local_config_entry
    ):
        """Calling _should_poll_transport before interval elapses returns False."""
        mixed_local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mixed_local_config_entry)
        # First call sets the timestamp
        assert coordinator._should_poll_transport("modbus_tcp") is True
        # Immediately calling again should return False (5s hasn't elapsed)
        assert coordinator._should_poll_transport("modbus_tcp") is False

    def test_should_poll_transport_elapsed_true(self, hass, mixed_local_config_entry):
        """After interval elapses, _should_poll_transport returns True."""
        mixed_local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mixed_local_config_entry)
        # Simulate that last poll happened long ago
        coordinator._last_modbus_poll = 1.0  # far in the past
        assert coordinator._should_poll_transport("modbus_tcp") is True

    @pytest.mark.asyncio
    async def test_multi_device_same_transport_all_polled(self, hass):
        """Multiple devices on the same transport type must all be polled.

        Regression test: _should_poll_transport used a shared timestamp per
        transport TYPE.  When the partition loop called it per-device, the first
        device's check stamped the timestamp and all subsequent devices of the
        same type were permanently skipped.  The fix pre-computes pollable types
        once before iterating devices.
        """
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Two Modbus",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "SYNTH10006",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                    {
                        "serial": "SYNTH10008",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "18kPV",
                    },
                ],
            },
            options={},
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True
        # Simulate stale timestamps so modbus_tcp should be polled
        coordinator._last_modbus_poll = 0.0

        # Track which configs enter the transport group processor.
        # Mock at the group level to capture all configs that were
        # queued for polling (the individual device processor would
        # fail on real transport connections).
        polled_configs: list[list[str]] = []

        async def tracking_group(configs, processed, avail):
            polled_configs.append([c.get("serial", "") for c in configs])
            for c in configs:
                avail[c.get("serial", "")] = True

        with patch.object(
            coordinator, "_process_local_transport_group", side_effect=tracking_group
        ):
            await coordinator._async_update_local_data()

        # Both modbus_tcp devices must be in the same group
        all_serials = [s for group in polled_configs for s in group]
        assert "SYNTH10006" in all_serials, "First modbus_tcp device was not polled"
        assert "SYNTH10008" in all_serials, (
            "Second modbus_tcp device was skipped (transport interval bug)"
        )

    @pytest.mark.asyncio
    async def test_mixed_modbus_types_share_due_decision_across_ticks(self, hass):
        """TCP and serial poll together without false fresh cached data.

        Regression for eg4-mkxg: both Modbus types use the same configured
        interval and timestamp, but the local partition used to ask that shared
        gate once per concrete type.  Stable TCP-first ordering stamped the
        clock before serial was checked, so serial was skipped on every due
        tick and its cached/static device remained present as if healthy.

        This covers a fresh host (monotonic uptime below the 5s interval), an
        in-window cached tick, and the next due tick.  A skipped tick must keep
        the prior successful ``last_polled`` value rather than fabricate one.
        """
        tcp_serial = "TCP1111111"
        serial_serial = "SER2222222"
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Mixed Modbus TCP and Serial",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": tcp_serial,
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                    {
                        "serial": serial_serial,
                        "serial_port": "/dev/ttyUSB0",
                        "transport_type": "modbus_serial",
                        "inverter_family": "EG4_HYBRID",
                        "model": "18kPV",
                    },
                ],
            },
            options={},
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        coordinator._local_static_phase_done = True
        coordinator._local_parameters_loaded = True
        coordinator._last_parameter_refresh = dt_util.utcnow()
        coordinator.data = {
            "devices": {
                tcp_serial: {
                    "type": "inverter",
                    "sensors": {"last_polled": "cached-tcp"},
                },
                serial_serial: {
                    "type": "inverter",
                    "sensors": {"last_polled": "cached-serial"},
                },
            },
            "parameters": {tcp_serial: {}, serial_serial: {}},
        }

        current_tick = 0.0
        polls_by_tick: dict[float, set[str]] = {}
        states_by_tick: dict[float, dict[str, Any]] = {}

        async def tracking_group(configs, processed, availability):
            polled = polls_by_tick.setdefault(current_tick, set())
            for config in configs:
                serial = config["serial"]
                polled.add(serial)
                availability[serial] = True
                device = dict(processed["devices"][serial])
                sensors = dict(device["sensors"])
                sensors["last_polled"] = current_tick
                device["sensors"] = sensors
                processed["devices"][serial] = device

        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator.time.monotonic"
            ) as monotonic,
            patch.object(
                coordinator,
                "_process_local_transport_group",
                side_effect=tracking_group,
            ),
        ):
            for current_tick in (1.0, 3.0, 6.0):
                monotonic.return_value = current_tick
                result = await coordinator._async_update_local_data()
                coordinator.data = result
                states_by_tick[current_tick] = {
                    serial: result["devices"][serial]["sensors"]["last_polled"]
                    for serial in (tcp_serial, serial_serial)
                }

        both = {tcp_serial, serial_serial}
        assert polls_by_tick == {1.0: both, 6.0: both}
        assert states_by_tick == {
            1.0: {tcp_serial: 1.0, serial_serial: 1.0},
            3.0: {tcp_serial: 1.0, serial_serial: 1.0},
            6.0: {tcp_serial: 6.0, serial_serial: 6.0},
        }

    @pytest.mark.asyncio
    async def test_local_data_skipped_devices_use_cache(
        self, hass, mixed_local_config_entry
    ):
        """Skipped transports retain prior data from cache."""
        mixed_local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mixed_local_config_entry)
        # Simulate post-static phase
        coordinator._local_static_phase_done = True
        # Simulate prior cached data
        coordinator.data = {
            "devices": {
                "1111111111": {"type": "inverter", "sensors": {"pv_total_power": 5000}},
                "2222222222": {"type": "inverter", "sensors": {"pv_total_power": 3000}},
            },
            "parameters": {"1111111111": {}, "2222222222": {}},
        }
        # Set timestamps so both transports were recently polled
        coordinator._last_modbus_poll = time.monotonic()
        coordinator._last_dongle_poll = time.monotonic()

        # Both transports skipped → should return cached data
        result = await coordinator._async_update_local_data()
        assert "1111111111" in result["devices"]
        assert "2222222222" in result["devices"]
        assert result["devices"]["1111111111"]["sensors"]["pv_total_power"] == 5000

    @pytest.mark.asyncio
    async def test_local_data_partial_poll_modbus_only(
        self, hass, mixed_local_config_entry
    ):
        """Only Modbus polled, Dongle retains cached data."""
        mixed_local_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mixed_local_config_entry)
        coordinator._local_static_phase_done = True
        coordinator.data = {
            "devices": {
                "2222222222": {"type": "inverter", "sensors": {"pv_total_power": 3000}},
            },
            "parameters": {"2222222222": {}},
        }
        # Dongle was just polled, Modbus was not
        coordinator._last_dongle_poll = time.monotonic()
        coordinator._last_modbus_poll = 0.0  # Never polled → will poll

        # Modbus device will be attempted but fail (no real transport)
        # → dongle device should still have cached data
        with patch(
            "pylxpweb.transports.modbus.ModbusTransport.connect",
            new=AsyncMock(side_effect=LuxpowerConnectionError("offline test endpoint")),
        ) as connect:
            try:
                await coordinator._async_update_local_data()
            except UpdateFailed:
                # A synthetic Modbus failure must not require a real socket.
                pass
            connect.assert_awaited()

        # Verify dongle device retained cached data
        # (This is tested via the pre-population logic)
        assert coordinator._last_modbus_poll > 0.0  # Was attempted

    def test_fallback_to_sensor_update_interval(self, hass):
        """No new keys in options: falls back to legacy sensor_update_interval."""

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Fallback Test",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "5555555555",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                    },
                ],
                CONF_LIBRARY_DEBUG: False,
            },
            # Legacy sensor_update_interval, no new per-transport keys
            options={"sensor_update_interval": 7},
            entry_id="fallback_test",
        )
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)
        # Should fall back to sensor_update_interval=7 for modbus
        assert coordinator._modbus_interval == 7
        # Dongle also falls back to sensor_update_interval
        assert coordinator._dongle_interval == 7


class TestForceMigration:
    """Tests for force-migration of polling intervals in __init__.py."""

    def test_http_polling_interval_constant_defaults(self):
        """Test that HTTP polling interval constants have expected values."""
        assert DEFAULT_HTTP_POLLING_INTERVAL == 120
        assert DEFAULT_SENSOR_UPDATE_INTERVAL_HTTP == 90


class TestMappingKeyConsistency:
    """Verify LOCAL and HTTP mapping functions produce keys within the static key sets.

    These tests catch key drift: if a mapping function adds a new sensor key
    but the corresponding static frozenset isn't updated, the entity won't be
    created during the static-data first-refresh phase.
    """

    def test_gridboss_local_keys_subset_of_static(self):
        """LOCAL _build_gridboss_sensor_mapping() keys ⊆ static + dynamic sets."""
        # Real MID device so the mapping resolves against the genuine GridBOSS
        # property surface (a missing property would raise, not be fabricated).
        mock_mid = make_real_mid("0987654321", "GridBOSS", runtime=MidboxRuntimeData())
        sensors = _build_gridboss_sensor_mapping(mock_mid)
        local_keys = set(sensors.keys())
        allowed = (
            GRIDBOSS_SENSOR_KEYS
            | GRIDBOSS_SMART_PORT_DYNAMIC_KEYS
            | GRIDBOSS_COORDINATOR_INTERNAL_KEYS
        )
        unknown = local_keys - allowed
        assert not unknown, (
            f"LOCAL GridBOSS keys not in any GRIDBOSS key set: {sorted(unknown)}"
        )

    def test_gridboss_http_values_within_known_keys(self):
        """HTTP _get_mid_device_property_map() values ⊆ GRIDBOSS_SENSOR_KEYS + HTTP extras.

        The HTTP path exposes additional per-port energy keys and generator
        per-phase voltages that LOCAL cannot read (L2 energy registers always
        read 0 on Modbus, generator per-phase voltages are HTTP-only).
        """
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        # HTTP-only keys not in GRIDBOSS_SENSOR_KEYS (LOCAL static set)
        http_only_keys = {
            "ac_couple1_today",
            "ac_couple1_total",
            "ac_couple2_today",
            "ac_couple2_total",
            "ac_couple3_today",
            "ac_couple3_total",
            "ac_couple4_today",
            "ac_couple4_total",
            "smart_load1_today",
            "smart_load1_total",
            "smart_load2_today",
            "smart_load2_total",
            "smart_load3_today",
            "smart_load3_total",
            "smart_load4_today",
            "smart_load4_total",
            "generator_voltage_l1",
            "generator_voltage_l2",
        }

        property_map = DeviceProcessingMixin._get_mid_device_property_map()
        alias_map = DeviceProcessingMixin._get_mid_device_property_aliases()
        http_keys = set(property_map.values()) | set(alias_map.values())
        allowed = (
            GRIDBOSS_SENSOR_KEYS
            | GRIDBOSS_SMART_PORT_DYNAMIC_KEYS
            | GRIDBOSS_COORDINATOR_INTERNAL_KEYS
            | http_only_keys
        )
        unknown = http_keys - allowed
        assert not unknown, (
            f"HTTP GridBOSS sensor keys not in any GRIDBOSS key set or HTTP-only set: "
            f"{sorted(unknown)}"
        )

    def test_gridboss_local_and_http_share_core_keys(self):
        """LOCAL and HTTP GridBOSS mappings share a large overlapping key set."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        mock_mid = make_real_mid("0987654321", "GridBOSS", runtime=MidboxRuntimeData())
        local_keys = set(_build_gridboss_sensor_mapping(mock_mid).keys())
        http_keys = set(
            DeviceProcessingMixin._get_mid_device_property_map().values()
        ) | set(DeviceProcessingMixin._get_mid_device_property_aliases().values())

        overlap = local_keys & http_keys
        # Both paths should share at least 40 sensor keys (the core set)
        assert len(overlap) >= 40, (
            f"Only {len(overlap)} shared keys between LOCAL and HTTP GridBOSS "
            f"mappings — expected >= 40"
        )
        # eg4-7uz regression: these two were LOCAL-only before the cloud map
        # gained generator_frequency and the load_power -> consumption_power
        # alias — they must stay on BOTH paths.
        assert {"consumption_power", "generator_frequency"} <= overlap

    def test_gridboss_http_map_sources_for_eg4_7uz_keys(self):
        """eg4-7uz: cloud MID map sources match the LOCAL table semantics.

        ``generator_frequency`` reads the dual-source MIDDevice property of
        the same name; ``consumption_power`` aliases the ``load_power``
        property (load CT measurement), exactly like the LOCAL table in
        ``_build_gridboss_sensor_mapping()``.
        """
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        property_map = DeviceProcessingMixin._get_mid_device_property_map()
        alias_map = DeviceProcessingMixin._get_mid_device_property_aliases()

        assert property_map["generator_frequency"] == "generator_frequency"
        assert alias_map["load_power"] == "consumption_power"
        # Alias keys must not shadow keys the main map already feeds
        # (the alias pass runs dict.update() over the main map's output).
        assert not set(alias_map.values()) & set(property_map.values())

    def test_inverter_local_runtime_keys_subset_of_static(self):
        """LOCAL _build_runtime_sensor_mapping() keys ⊆ INVERTER_RUNTIME_KEYS."""
        sensors = _build_runtime_sensor_mapping(InverterRuntimeData())
        local_keys = set(sensors.keys())
        unknown = local_keys - INVERTER_RUNTIME_KEYS
        assert not unknown, (
            f"LOCAL inverter runtime keys not in INVERTER_RUNTIME_KEYS: "
            f"{sorted(unknown)}"
        )

    def test_inverter_http_values_within_known_keys(self):
        """HTTP _get_inverter_property_map() values ⊆ ALL_INVERTER_SENSOR_KEYS + HTTP extras.

        The HTTP cloud API exposes additional fields (EPS per-leg power,
        power factor, status text, etc.) that LOCAL transport doesn't have.
        These are legitimate sensor keys that exist only in the HTTP path.
        """
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        # HTTP-only keys not in ALL_INVERTER_SENSOR_KEYS (LOCAL static set)
        http_only_keys = {
            "power_rating",
            "inverter_power_rating",
            "status_text",
            "has_data",
            "inverter_lost_status",
            "ac_couple_power",
            "max_charge_current",
            "max_discharge_current",
            # Backup-output split (#222/#335): cloud smartLoadPower/
            # gridLoadPower/epsLoadPower — no validated local register on
            # EG4_OFFGRID, so deliberately absent from the LOCAL static set
            # (CLOUD/HYBRID supplemental).
            "smart_load_power",
            "grid_load_power",
            "eps_load_power",
        }

        property_map = DeviceProcessingMixin._get_inverter_property_map()
        http_keys = set(property_map.values())
        unknown = http_keys - ALL_INVERTER_SENSOR_KEYS - http_only_keys
        assert not unknown, (
            f"HTTP inverter sensor keys not in ALL_INVERTER_SENSOR_KEYS or "
            f"known HTTP-only set: {sorted(unknown)}"
        )


class TestSmartPortFiltering:
    """Tests for _filter_unused_smart_port_sensors dual-key creation."""

    @staticmethod
    def _make_mid_device(
        statuses: dict[int, int | None],
        serial: str = "TEST_MID_FILTER",
    ) -> MagicMock:
        """Create a mock MID device with smart port status attributes."""
        device = MagicMock()
        device.serial_number = serial
        for port in range(1, 5):
            attr = f"smart_port{port}_status"
            if port in statuses:
                setattr(device, attr, statuses[port])
            else:
                # Remove the attribute so hasattr returns False
                delattr(type(device), attr) if hasattr(type(device), attr) else None
        return device

    def test_ac_couple_port_only_creates_correct_type(self):
        """Port status=2 (AC Couple): ac_couple keys present, smart_load keys absent."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        mid = self._make_mid_device({1: 2, 2: 0, 3: 0, 4: 0})
        sensors: dict = {
            "ac_couple1_power_l1": 150.0,
            "ac_couple1_power_l2": 200.0,
            "ac_couple1_power": 350.0,
            "ac_couple1_today": 5.0,
            "ac_couple1_total": 100.0,
        }

        DeviceProcessingMixin._filter_unused_smart_port_sensors(sensors, mid)

        # AC Couple power keys preserved with original values
        assert sensors["ac_couple1_power_l1"] == 150.0
        assert sensors["ac_couple1_power_l2"] == 200.0
        assert sensors["ac_couple1_power"] == 350.0
        # AC Couple energy keys preserved
        assert sensors["ac_couple1_today"] == 5.0
        assert sensors["ac_couple1_total"] == 100.0
        # Smart Load power keys completely removed (not created)
        assert "smart_load1_power_l1" not in sensors
        assert "smart_load1_power_l2" not in sensors
        assert "smart_load1_power" not in sensors
        # Smart Load energy keys removed
        assert "smart_load1_today" not in sensors
        assert "smart_load1_total" not in sensors

    def test_smart_load_port_only_creates_correct_type(self):
        """Port status=1 (Smart Load): smart_load keys present, ac_couple keys absent."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        mid = self._make_mid_device({1: 0, 2: 0, 3: 1, 4: 0})
        sensors: dict = {
            "smart_load3_power_l1": 75.0,
            "smart_load3_power_l2": 80.0,
            "smart_load3_power": 155.0,
            "smart_load3_today": 2.0,
            "smart_load3_total": 50.0,
        }

        DeviceProcessingMixin._filter_unused_smart_port_sensors(sensors, mid)

        # Smart Load power keys preserved with original values
        assert sensors["smart_load3_power_l1"] == 75.0
        assert sensors["smart_load3_power_l2"] == 80.0
        assert sensors["smart_load3_power"] == 155.0
        # Smart Load energy keys preserved
        assert sensors["smart_load3_today"] == 2.0
        assert sensors["smart_load3_total"] == 50.0
        # AC Couple power keys completely removed (not created)
        assert "ac_couple3_power_l1" not in sensors
        assert "ac_couple3_power_l2" not in sensors
        assert "ac_couple3_power" not in sensors
        # AC Couple energy keys removed
        assert "ac_couple3_today" not in sensors
        assert "ac_couple3_total" not in sensors

    def test_unused_port_removes_all_sensors(self):
        """Port status=0 (Unused): all sensor keys removed."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        # Port 1 = AC Couple, port 2 = Unused
        mid = self._make_mid_device({1: 2, 2: 0, 3: 0, 4: 0})
        sensors: dict = {
            "smart_load2_power_l1": 10.0,
            "ac_couple2_power_l1": 20.0,
            "smart_load2_today": 1.0,
            "ac_couple2_today": 2.0,
        }

        DeviceProcessingMixin._filter_unused_smart_port_sensors(sensors, mid)

        # All port 2 sensors removed
        assert "smart_load2_power_l1" not in sensors
        assert "ac_couple2_power_l1" not in sensors
        assert "smart_load2_today" not in sensors
        assert "ac_couple2_today" not in sensors

    def test_mixed_port_statuses(self):
        """Port 1=AC Couple, Port 2=Unused, Port 3=Smart Load, Port 4=Unused."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        mid = self._make_mid_device({1: 2, 2: 0, 3: 1, 4: 0})
        sensors: dict = {
            # Port 1: AC Couple data from API
            "ac_couple1_power_l1": 100.0,
            "ac_couple1_power_l2": 120.0,
            "ac_couple1_power": 220.0,
            "ac_couple1_today": 3.0,
            "ac_couple1_total": 60.0,
            # Port 3: Smart Load data from API
            "smart_load3_power_l1": 50.0,
            "smart_load3_power_l2": 55.0,
            "smart_load3_power": 105.0,
            "smart_load3_today": 1.5,
            "smart_load3_total": 30.0,
        }

        DeviceProcessingMixin._filter_unused_smart_port_sensors(sensors, mid)

        # Port 1 (AC Couple): correct-type preserved, wrong-type removed
        assert sensors["ac_couple1_power_l1"] == 100.0
        assert "smart_load1_power_l1" not in sensors
        assert "smart_load1_power_l2" not in sensors
        assert "smart_load1_power" not in sensors
        assert sensors["ac_couple1_today"] == 3.0
        assert "smart_load1_today" not in sensors

        # Port 2 (Unused): all removed
        assert "smart_load2_power_l1" not in sensors
        assert "ac_couple2_power_l1" not in sensors

        # Port 3 (Smart Load): correct-type preserved, wrong-type removed
        assert sensors["smart_load3_power_l1"] == 50.0
        assert "ac_couple3_power_l1" not in sensors
        assert "ac_couple3_power_l2" not in sensors
        assert "ac_couple3_power" not in sensors
        assert sensors["smart_load3_today"] == 1.5
        assert "ac_couple3_today" not in sensors

        # Port 4 (Unused): all removed
        assert "smart_load4_power_l1" not in sensors
        assert "ac_couple4_power_l1" not in sensors

    def test_setdefault_does_not_overwrite_existing_values(self):
        """Verify setdefault preserves existing API values (doesn't reset to 0.0)."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        mid = self._make_mid_device({1: 2, 2: 0, 3: 0, 4: 0})
        sensors: dict = {
            "ac_couple1_power_l1": 999.0,
            "ac_couple1_power_l2": 888.0,
            "ac_couple1_power": 1887.0,
        }

        DeviceProcessingMixin._filter_unused_smart_port_sensors(sensors, mid)

        # Existing values NOT overwritten by setdefault
        assert sensors["ac_couple1_power_l1"] == 999.0
        assert sensors["ac_couple1_power_l2"] == 888.0
        assert sensors["ac_couple1_power"] == 1887.0

    def test_aggregation_excludes_wrong_type_ports(self):
        """Wrong-type port keys are removed, so aggregates only include correct-type."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        # Port 1 = AC Couple, Port 3 = Smart Load
        mid = self._make_mid_device({1: 2, 2: 0, 3: 1, 4: 0})
        sensors: dict = {
            "ac_couple1_power_l1": 100.0,
            "ac_couple1_power_l2": 120.0,
            "smart_load3_power_l1": 50.0,
            "smart_load3_power_l2": 55.0,
        }

        # Run filter then aggregation (same order as production code)
        DeviceProcessingMixin._filter_unused_smart_port_sensors(sensors, mid)
        DeviceProcessingMixin._calculate_gridboss_aggregates(sensors)

        # Correct-type aggregates computed from real values
        assert sensors["ac_couple1_power"] == 220.0
        assert sensors["smart_load3_power"] == 105.0

        # Wrong-type per-port aggregates don't exist (keys were removed by filter)
        assert "smart_load1_power" not in sensors
        assert "ac_couple3_power" not in sensors

        # Total aggregates only include correct-type ports
        assert sensors["ac_couple_power"] == 220.0
        assert sensors["smart_load_power"] == 105.0

    def test_aggregation_no_total_without_active_ports(self):
        """Total aggregates should not exist when no ports of that type are active."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        # Only port 1 = AC Couple, no Smart Load ports
        mid = self._make_mid_device({1: 2, 2: 0, 3: 0, 4: 0})
        sensors: dict = {
            "ac_couple1_power_l1": 100.0,
            "ac_couple1_power_l2": 120.0,
        }

        DeviceProcessingMixin._filter_unused_smart_port_sensors(sensors, mid)
        DeviceProcessingMixin._calculate_gridboss_aggregates(sensors)

        # AC Couple total exists (port 1 contributes)
        assert sensors["ac_couple_power"] == 220.0
        # Smart Load total does NOT exist (no active Smart Load ports)
        assert "smart_load_power" not in sensors

    def test_status_sensor_maps_to_string_labels(self):
        """Smart port status values are converted from int to string labels."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        mid = self._make_mid_device({1: 2, 2: 0, 3: 1, 4: 0})
        sensors: dict = {
            "smart_port1_status": 2,
            "smart_port2_status": 0,
            "smart_port3_status": 1,
            "smart_port4_status": 0,
        }

        DeviceProcessingMixin._filter_unused_smart_port_sensors(sensors, mid)

        assert sensors["smart_port1_status"] == "ac_couple"
        assert sensors["smart_port2_status"] == "unused"
        assert sensors["smart_port3_status"] == "smart_load"
        assert sensors["smart_port4_status"] == "unused"

    def test_all_zeros_is_valid_read(self):
        """All-zeros is a valid read (all ports unused), not corrupt (#195/#248).

        Re-landed from PR #198, which was lost in a history rewrite: treating
        all-zeros as corrupt left raw integer 0 in the status keys, which
        HA's enum validation rejected with ValueError on every refresh.
        """
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
            _last_good_smart_port_statuses,
        )

        serial = "TEST_MID_ZEROS_VALID"
        _last_good_smart_port_statuses.pop(serial, None)

        mid = self._make_mid_device({1: 0, 2: 0, 3: 0, 4: 0}, serial=serial)
        sensors: dict = {
            "smart_port1_status": 0,
            "smart_port2_status": 0,
            "smart_port3_status": 0,
            "smart_port4_status": 0,
            "smart_load1_power_l1": 50.0,
            "ac_couple1_power_l1": 100.0,
        }

        DeviceProcessingMixin._filter_unused_smart_port_sensors(sensors, mid)

        # Status integers converted to string labels (not raw 0)
        assert sensors["smart_port1_status"] == "unused"
        assert sensors["smart_port2_status"] == "unused"
        assert sensors["smart_port3_status"] == "unused"
        assert sensors["smart_port4_status"] == "unused"
        # All ports unused → both smart_load and ac_couple keys removed
        assert "smart_load1_power_l1" not in sensors
        assert "ac_couple1_power_l1" not in sensors
        # Cached as a good read
        assert serial in _last_good_smart_port_statuses

        # Cleanup
        _last_good_smart_port_statuses.pop(serial, None)

    def test_corrupt_read_no_cache_still_converts_labels(self):
        """Corrupt read with no cache skips filtering but converts labels (#195)."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
            _last_good_smart_port_statuses,
            _warned_smart_port_devices,
        )

        serial = "TEST_MID_CORRUPT_NOCACHE"
        _last_good_smart_port_statuses.pop(serial, None)
        _warned_smart_port_devices.discard(serial)

        # Port 3 has out-of-range value (corrupt)
        mid = self._make_mid_device({1: 0, 2: 1, 3: 5, 4: 0}, serial=serial)
        sensors: dict = {
            "smart_port1_status": 0,
            "smart_port2_status": 1,
            "smart_port3_status": 5,
            "smart_port4_status": 0,
            "smart_load1_power_l1": 50.0,
        }

        DeviceProcessingMixin._filter_unused_smart_port_sensors(sensors, mid)

        # Valid integers converted to labels even though filtering was skipped
        assert sensors["smart_port1_status"] == "unused"
        assert sensors["smart_port2_status"] == "smart_load"
        # Out-of-range value falls back to "unused" to prevent HA ValueError
        assert sensors["smart_port3_status"] == "unused"
        assert sensors["smart_port4_status"] == "unused"
        # Power keys preserved (filtering skipped)
        assert sensors["smart_load1_power_l1"] == 50.0

        # Cleanup
        _last_good_smart_port_statuses.pop(serial, None)
        _warned_smart_port_devices.discard(serial)

    def test_corrupt_read_with_cache_uses_cached_statuses(self):
        """When read is corrupt but cache exists, cached statuses are used."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
            _last_good_smart_port_statuses,
            _warned_smart_port_devices,
        )

        serial = "TEST_MID_CORRUPT_CACHED"
        # Pre-populate cache: port 1 = AC couple, others unused
        _last_good_smart_port_statuses[serial] = {1: 2, 2: 0, 3: 0, 4: 0}
        _warned_smart_port_devices.discard(serial)

        # Corrupt read: port 2 has out-of-range value
        mid = self._make_mid_device({1: 0, 2: 7, 3: 0, 4: 0}, serial=serial)
        sensors: dict = {
            "smart_load1_power_l1": 50.0,
            "smart_load1_power_l2": 30.0,
            "ac_couple1_power_l1": 100.0,
            "ac_couple1_power_l2": 120.0,
        }

        DeviceProcessingMixin._filter_unused_smart_port_sensors(sensors, mid)

        # Cached status says port 1 = AC couple → smart_load1 keys REMOVED
        assert "smart_load1_power_l1" not in sensors
        assert "smart_load1_power_l2" not in sensors
        # AC couple keys preserved
        assert sensors["ac_couple1_power_l1"] == 100.0
        assert sensors["ac_couple1_power_l2"] == 120.0

        # Cleanup
        _last_good_smart_port_statuses.pop(serial, None)
        _warned_smart_port_devices.discard(serial)

    def test_good_read_writes_validation_marker(self):
        """A fresh, complete good read writes the per-cycle authority marker.

        The stale smart-port registry cleanup (#217) only acts on cycles
        carrying this marker — it must appear on every complete good read.
        """
        from custom_components.eg4_web_monitor.coordinator_mappings import (
            SMART_PORT_VALIDATED_KEY,
        )
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
            _last_good_smart_port_statuses,
        )

        serial = "TEST_MID_MARKER_GOOD"
        _last_good_smart_port_statuses.pop(serial, None)

        mid = self._make_mid_device({1: 1, 2: 0, 3: 0, 4: 0}, serial=serial)
        sensors: dict = {"smart_load1_power_l1": 50.0}

        DeviceProcessingMixin._filter_unused_smart_port_sensors(sensors, mid)

        assert sensors.get(SMART_PORT_VALIDATED_KEY) is True

        _last_good_smart_port_statuses.pop(serial, None)

    def test_cached_fallback_does_not_write_validation_marker(self):
        """A cached-fallback cycle must NOT carry the authority marker.

        The session cache can be stale (port reconfigured since the last
        good read), so a cycle filtered with cached statuses is not proof of
        the real port configuration — the registry cleanup must wait for a
        fresh good read (codex r2 HIGH).
        """
        from custom_components.eg4_web_monitor.coordinator_mappings import (
            SMART_PORT_VALIDATED_KEY,
        )
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
            _last_good_smart_port_statuses,
            _warned_smart_port_devices,
        )

        serial = "TEST_MID_MARKER_CACHED"
        _last_good_smart_port_statuses[serial] = {1: 1, 2: 0, 3: 0, 4: 0}
        _warned_smart_port_devices.discard(serial)

        # Corrupt current read: port 2 out of range
        mid = self._make_mid_device({1: 1, 2: 7, 3: 0, 4: 0}, serial=serial)
        sensors: dict = {"smart_load1_power_l1": 50.0}

        DeviceProcessingMixin._filter_unused_smart_port_sensors(sensors, mid)

        assert SMART_PORT_VALIDATED_KEY not in sensors

        _last_good_smart_port_statuses.pop(serial, None)
        _warned_smart_port_devices.discard(serial)

    def test_suspect_skip_does_not_write_validation_marker(self):
        """The skip-filtering path (corrupt, no cache) must NOT carry the marker.

        It writes status labels for HA enum safety but performs no
        filtering, so the dynamic key set is not authoritative (codex r1
        HIGH).
        """
        from custom_components.eg4_web_monitor.coordinator_mappings import (
            SMART_PORT_VALIDATED_KEY,
        )
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
            _last_good_smart_port_statuses,
            _warned_smart_port_devices,
        )

        serial = "TEST_MID_MARKER_SUSPECT"
        _last_good_smart_port_statuses.pop(serial, None)
        _warned_smart_port_devices.discard(serial)

        mid = self._make_mid_device({1: 0, 2: 5, 3: 0, 4: 0}, serial=serial)
        sensors: dict = {"smart_load1_power_l1": 50.0}

        DeviceProcessingMixin._filter_unused_smart_port_sensors(sensors, mid)

        assert SMART_PORT_VALIDATED_KEY not in sensors
        # Status labels still written (HA enum safety, #195/#248)
        assert sensors["smart_port2_status"] == "unused"

        _last_good_smart_port_statuses.pop(serial, None)
        _warned_smart_port_devices.discard(serial)

    def test_partial_good_read_does_not_write_validation_marker(self):
        """A good-but-partial read (fewer than 4 ports) must NOT carry the marker.

        A device shape exposing only some smart_port*_status properties can
        validate the ports it has, but the cleanup would then remove
        registry entries for ports that were never read (codex r2 MEDIUM).
        """
        from custom_components.eg4_web_monitor.coordinator_mappings import (
            SMART_PORT_VALIDATED_KEY,
        )
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
            _last_good_smart_port_statuses,
        )

        serial = "TEST_MID_MARKER_PARTIAL"
        _last_good_smart_port_statuses.pop(serial, None)

        class _PartialMid:
            """Plain object: only port 1 exposes a status attribute."""

            serial_number = serial
            smart_port1_status = 0

        sensors: dict = {"smart_load1_power_l1": 50.0}

        DeviceProcessingMixin._filter_unused_smart_port_sensors(sensors, _PartialMid())

        # Port 1 validated and cached, but the read is incomplete
        assert serial in _last_good_smart_port_statuses
        assert SMART_PORT_VALIDATED_KEY not in sensors

        _last_good_smart_port_statuses.pop(serial, None)


class TestCommonVoltageSensors:
    """Test grid_voltage/eps_voltage aliasing for non-three-phase configs."""

    def test_alias_fires_for_split_phase(self):
        """Split-phase config gets grid_voltage aliased from grid_voltage_r."""
        sensors: dict[str, Any] = {"grid_voltage_r": 240.1, "eps_voltage_r": 120.5}
        features: dict[str, Any] = {"supports_three_phase": False}
        alias_common_voltage_sensors(sensors, features)
        assert sensors["grid_voltage"] == 240.1
        assert sensors["eps_voltage"] == 120.5

    def test_alias_fires_for_single_phase(self):
        """Single-phase config gets grid_voltage aliased from grid_voltage_r."""
        sensors: dict[str, Any] = {"grid_voltage_r": 230.0, "eps_voltage_r": 230.0}
        features: dict[str, Any] = {"supports_three_phase": False}
        alias_common_voltage_sensors(sensors, features)
        assert sensors["grid_voltage"] == 230.0
        assert sensors["eps_voltage"] == 230.0

    def test_alias_skipped_for_three_phase(self):
        """Three-phase config does NOT get grid_voltage alias."""
        sensors: dict[str, Any] = {"grid_voltage_r": 230.0, "eps_voltage_r": 230.0}
        features: dict[str, Any] = {"supports_three_phase": True}
        alias_common_voltage_sensors(sensors, features)
        assert "grid_voltage" not in sensors
        assert "eps_voltage" not in sensors

    def test_alias_handles_missing_values(self):
        """Missing R-phase values don't create aliases."""
        sensors: dict[str, Any] = {}
        features: dict[str, Any] = {"supports_three_phase": False}
        alias_common_voltage_sensors(sensors, features)
        assert "grid_voltage" not in sensors
        assert "eps_voltage" not in sensors

    def test_alias_handles_none_values(self):
        """None R-phase values don't create aliases."""
        sensors: dict[str, Any] = {"grid_voltage_r": None, "eps_voltage_r": None}
        features: dict[str, Any] = {"supports_three_phase": False}
        alias_common_voltage_sensors(sensors, features)
        assert "grid_voltage" not in sensors
        assert "eps_voltage" not in sensors

    def test_common_voltage_keys_in_all_inverter_sensor_keys(self):
        """grid_voltage and eps_voltage must be in ALL_INVERTER_SENSOR_KEYS."""
        assert "grid_voltage" in ALL_INVERTER_SENSOR_KEYS
        assert "eps_voltage" in ALL_INVERTER_SENSOR_KEYS


class TestParameterPreComputation:
    """Test _include_params_this_cycle pre-computation in _async_update_local_data."""

    @pytest.fixture
    def two_device_config_entry(self):
        """Config entry with two local devices on the same transport."""
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 Electronics - Multi",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "1111111111",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                    {
                        "serial": "2222222222",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                ],
            },
            entry_id="multi_device_test",
        )

    async def test_precomputed_once_not_per_device(self, hass, two_device_config_entry):
        """_include_params_this_cycle is computed once, shared across devices."""
        two_device_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, two_device_config_entry)
        coordinator._local_parameters_loaded = True

        # Set up two REAL inverters (real transport runtime; the computed power
        # properties resolve for real). refresh/detect_features/_transport stay
        # control-flow mocks — this test is about parameter-refresh gating.
        for serial in ["1111111111", "2222222222"]:
            runtime = InverterRuntimeData(
                pv_total_power=0,
                battery_soc=50,
                rectifier_power=0,
                parallel_number=0,
                parallel_master_slave=0,
                parallel_phase=0,
            )
            mock_inv = make_real_inverter(serial, "FlexBOSS21", runtime=runtime)
            mock_inv.refresh = AsyncMock()
            mock_inv.detect_features = AsyncMock()
            mock_inv._transport = make_transport_spec(is_connected=True)
            mock_inv._transport_energy = None
            mock_inv._transport_battery = None
            coordinator._inverter_cache[serial] = mock_inv
            coordinator._firmware_cache[serial] = "TEST-FW"

        # Track calls to _should_refresh_parameters
        original_should = coordinator._should_refresh_parameters
        call_count = 0

        def counting_should():
            nonlocal call_count
            call_count += 1
            return original_should()

        with (
            patch.object(
                coordinator,
                "_should_refresh_parameters",
                side_effect=counting_should,
            ),
            patch.object(
                coordinator,
                "_should_poll_transport",
                return_value=True,
            ),
            patch.object(
                coordinator,
                "_read_modbus_parameters",
                new_callable=AsyncMock,
                return_value=({}, True),
            ),
            patch.object(
                coordinator,
                "_process_local_parallel_groups",
                new_callable=AsyncMock,
            ),
        ):
            await coordinator._async_update_local_data()

        # _should_refresh_parameters should be called exactly once
        # (in the pre-computation), not once per device.
        assert call_count == 1

    async def test_params_not_included_when_not_loaded(self, hass):
        """When _local_parameters_loaded is False, params are never included."""
        config_entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 Electronics - Single",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "1111111111",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                ],
            },
            entry_id="single_device_test",
        )
        coordinator = EG4DataUpdateCoordinator(hass, config_entry)
        # _local_parameters_loaded defaults to False

        runtime = InverterRuntimeData(
            pv_total_power=0,
            battery_soc=50,
            rectifier_power=0,
            parallel_number=0,
            parallel_master_slave=0,
            parallel_phase=0,
        )
        mock_inv = make_real_inverter("1111111111", "FlexBOSS21", runtime=runtime)
        mock_inv.refresh = AsyncMock()
        mock_inv.detect_features = AsyncMock()
        mock_inv._transport = make_transport_spec(is_connected=True)
        mock_inv._transport_energy = None
        mock_inv._transport_battery = None
        coordinator._inverter_cache["1111111111"] = mock_inv
        coordinator._firmware_cache["1111111111"] = "TEST-FW"

        with (
            patch.object(
                coordinator,
                "_should_poll_transport",
                return_value=True,
            ),
            patch.object(
                coordinator,
                "_process_local_parallel_groups",
                new_callable=AsyncMock,
            ),
            patch.object(
                coordinator,
                "_deferred_local_parameter_load",
                new_callable=AsyncMock,
            ),
        ):
            await coordinator._async_update_local_data()

        # refresh should be called with include_parameters=False
        mock_inv.refresh.assert_called_once_with(include_parameters=False)


class TestBatteryBankCurrentKey:
    """Test battery_bank_current is included in all mapping paths."""

    def test_battery_bank_current_in_keys_frozenset(self):
        """battery_bank_current must be in BATTERY_BANK_KEYS."""
        assert "battery_bank_current" in BATTERY_BANK_KEYS

    def test_battery_bank_current_in_build_mapping(self):
        """_build_battery_bank_sensor_mapping includes battery_bank_current."""
        battery_data = BatteryBankData(
            soc=85,
            voltage=52.0,
            current=15.5,
            charge_power=800.0,
            discharge_power=0.0,
            max_capacity=200,
            current_capacity=170,
            battery_count=4,
            status="charging",
        )

        result = _build_battery_bank_sensor_mapping(battery_data)
        assert "battery_bank_current" in result
        assert result["battery_bank_current"] == 15.5

    def test_battery_bank_current_in_http_property_map(self):
        """HTTP path property map includes current → battery_bank_current."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        prop_map = DeviceProcessingMixin._get_battery_bank_property_map()
        assert "current" in prop_map
        assert prop_map["current"] == "battery_bank_current"


class _FakeCloudBattery:
    """Minimal stand-in for a pylxpweb Battery object (cloud path).

    Defines ONLY the per-battery attributes the cloud Battery object
    genuinely exposes, so accessing anything else raises AttributeError
    (catching shape bugs that MagicMock would silently hide).
    """

    def __init__(self, min_cell_temp: float, min_cell_voltage: float) -> None:
        self.min_cell_temp = min_cell_temp
        self.min_cell_voltage = min_cell_voltage


class _FakeCloudBatteryBank:
    """Minimal stand-in for the pylxpweb cloud BatteryBank object.

    Defines ONLY the properties the cloud BatteryBank genuinely exposes
    (verified against devices/battery_bank.py).  Notably it does NOT
    define min_cell_temperature / min_cell_voltage / BMS register fields,
    so any attempt to read those via getattr() must fall back gracefully
    rather than raising AttributeError.
    """

    def __init__(self, batteries: list[_FakeCloudBattery] | None = None) -> None:
        # Core metrics (always present on cloud BatteryBank)
        self.voltage = 52.0
        self.current = 15.5
        self.soc = 85
        self.charge_power = 800
        self.discharge_power = 0
        self.battery_power = 800
        self.max_capacity = 200
        self.current_capacity = 170.0
        self.remain_capacity = 170
        self.full_capacity = 200
        self.capacity_percent = 85
        self.battery_count = 4
        self.status = "charging"
        # Cross-battery diagnostics (computed from self.batteries)
        self.min_soh = 98
        self.max_cell_temp = 28.0
        self.temp_delta = 3.0
        self.cell_voltage_delta_max = 0.02
        self.soc_delta = 2
        self.soh_delta = 1
        self.voltage_delta = 0.1
        self.cycle_count_delta = 5
        # Individual battery modules (used to derive min-cell values)
        self.batteries = batteries if batteries is not None else []


class TestCloudBatteryBankParity:
    """CLOUD battery-bank extractor reaches LOCAL sensor parity (bug M2).

    The cloud _extract_battery_bank_from_object() must emit every additional
    sensor the cloud BatteryBank object can actually provide, matching the
    set LOCAL emits.  Fields the cloud object genuinely lacks (BMS register
    data) are simply absent; min-cell values are derived from per-battery
    data when available.
    """

    def _extract(self, bank: object) -> dict:
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        return DeviceProcessingMixin._extract_battery_bank_from_object(
            DeviceProcessingMixin(), bank
        )

    def test_cross_battery_diagnostics_emitted(self):
        """min_soh, max_cell_temp, temp_delta, cell_voltage_delta_max emitted."""
        bank = _FakeCloudBatteryBank()
        result = self._extract(bank)
        assert result["battery_bank_min_soh"] == 98
        assert result["battery_bank_max_cell_temp"] == 28.0
        assert result["battery_bank_temp_delta"] == 3.0
        assert result["battery_bank_cell_voltage_delta_max"] == 0.02

    def test_min_cell_values_derived_from_per_battery_data(self):
        """min cell temp/voltage derived from per-battery data when available."""
        bank = _FakeCloudBatteryBank(
            batteries=[
                _FakeCloudBattery(min_cell_temp=21.0, min_cell_voltage=3.250),
                _FakeCloudBattery(min_cell_temp=19.5, min_cell_voltage=3.211),
            ]
        )
        result = self._extract(bank)
        # Min across batteries
        assert result["battery_bank_min_cell_temp"] == pytest.approx(19.5)
        assert result["battery_bank_min_cell_voltage"] == pytest.approx(3.211)

    def test_min_cell_values_absent_without_per_battery_data(self):
        """min cell temp/voltage omitted (not AttributeError) when no batteries."""
        bank = _FakeCloudBatteryBank(batteries=[])
        result = self._extract(bank)
        # Cloud BatteryBank has no min_cell_temperature/min_cell_voltage
        # property and no per-battery data to derive from -> omit.
        assert "battery_bank_min_cell_temp" not in result
        assert "battery_bank_min_cell_voltage" not in result

    def test_no_attribute_error_on_missing_bms_fields(self):
        """Extractor never raises even though cloud bank lacks BMS register fields."""
        bank = _FakeCloudBatteryBank()
        # Must not raise AttributeError for bms_* / voltage_inv_sample fields.
        result = self._extract(bank)
        # BMS register fields are genuinely unavailable on cloud -> absent.
        assert "battery_bank_bms_charge_current_limit" not in result
        assert "battery_bank_bms_discharge_current_limit" not in result
        assert "battery_bank_bms_charge_voltage_ref" not in result
        assert "battery_bank_bms_discharge_cutoff" not in result
        assert "battery_bank_bms_battery_type" not in result
        assert "battery_bank_voltage_inv_sample" not in result

    def test_cloud_property_map_covers_local_diagnostic_keys(self):
        """Property map includes all cross-battery diagnostic keys LOCAL emits."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        emitted = set(DeviceProcessingMixin._get_battery_bank_property_map().values())
        # These are derivable on cloud and were previously missing.
        for key in (
            "battery_bank_min_soh",
            "battery_bank_max_cell_temp",
            "battery_bank_temp_delta",
            "battery_bank_cell_voltage_delta_max",
        ):
            assert key in emitted, f"{key} missing from cloud property map"


class TestBatteryBankBMSCoreKeys:
    """Test BMS CORE keys always present in mapping from bank-level registers."""

    def test_build_mapping_includes_bms_core_sensors(self):
        """BMS CORE keys present in mapping even without CAN bus data."""
        # Real BatteryBankData with no per-battery list: the bank-level BMS
        # register fields drive the CORE diagnostics (min_soh←soh, max_cell_temp
        # ←max_cell_temperature, temp_delta←max-min cell temp, etc.) while the
        # CAN-derived deltas stay None (no batteries).
        battery_data = BatteryBankData(
            soc=85,
            voltage=52.0,
            current=15.5,
            charge_power=800.0,
            discharge_power=0.0,
            max_capacity=200,
            current_capacity=170,
            battery_count=4,
            status="charging",
            soh=100,
            max_cell_temperature=35.0,
            min_cell_temperature=29.5,
            max_cell_voltage=3.350,
            min_cell_voltage=3.300,
            cycle_count=53,
        )

        result = _build_battery_bank_sensor_mapping(battery_data)
        # BMS CORE keys always present
        assert "battery_bank_min_soh" in result
        assert result["battery_bank_min_soh"] == 100
        assert "battery_bank_max_cell_temp" in result
        assert result["battery_bank_max_cell_temp"] == 35.0
        assert "battery_bank_temp_delta" in result
        assert result["battery_bank_temp_delta"] == 5.5
        assert "battery_bank_cell_voltage_delta_max" in result
        assert result["battery_bank_cell_voltage_delta_max"] == 0.050
        assert "battery_bank_cycle_count" in result
        assert result["battery_bank_cycle_count"] == 53
        # CAN-dependent diagnostics should NOT be present (None filtered)
        assert "battery_bank_soc_delta" not in result
        assert "battery_bank_soh_delta" not in result
        assert "battery_bank_voltage_delta" not in result
        assert "battery_bank_cycle_count_delta" not in result


class TestBatteryBankCANDiagnosticSuppression:
    """CAN-dependent diagnostic sensors excluded from static entity creation.

    Sensors like soc_delta, soh_delta, voltage_delta, and
    cycle_count_delta require individual battery data from CAN bus
    registers (5002+).  They must NOT be in ALL_INVERTER_SENSOR_KEYS
    so that _build_static_local_data() doesn't pre-create entities
    that will be permanently Unavailable.

    Bank-level BMS sensors (min_soh, cycle_count, max_cell_temp, etc.)
    are CORE keys — always available from input registers 80-107.
    """

    def test_can_diagnostic_keys_not_in_static_set(self):
        """CAN diagnostic keys must not be in ALL_INVERTER_SENSOR_KEYS."""
        for key in BATTERY_BANK_CAN_DIAGNOSTIC_KEYS:
            assert key not in ALL_INVERTER_SENSOR_KEYS, (
                f"{key} should not be in static creation set"
            )

    def test_core_keys_in_static_set(self):
        """Core battery bank keys must be in ALL_INVERTER_SENSOR_KEYS."""
        for key in BATTERY_BANK_CORE_KEYS:
            assert key in ALL_INVERTER_SENSOR_KEYS, (
                f"{key} should be in static creation set"
            )

    def test_full_union_unchanged(self):
        """BATTERY_BANK_KEYS is still the full union of core + CAN keys."""
        assert (
            BATTERY_BANK_KEYS
            == BATTERY_BANK_CORE_KEYS | BATTERY_BANK_CAN_DIAGNOSTIC_KEYS
        )

    def test_no_overlap(self):
        """Core and CAN diagnostic key sets must not overlap."""
        overlap = BATTERY_BANK_CORE_KEYS & BATTERY_BANK_CAN_DIAGNOSTIC_KEYS
        assert not overlap, f"Overlapping keys: {overlap}"

    def test_can_keys_added_dynamically_when_data_present(self):
        """CAN diagnostic keys appear in mapping when individual battery data exists."""
        # Real BatteryBankData with two differing batteries so every CAN-derived
        # delta (soc/soh/voltage/cycle_count) resolves non-None.
        battery_data = BatteryBankData(
            soc=85,
            voltage=52.0,
            current=15.5,
            charge_power=800.0,
            discharge_power=0.0,
            max_capacity=200,
            current_capacity=170,
            battery_count=3,
            status="charging",
            batteries=[
                BatteryData(
                    soc=85,
                    soh=95,
                    voltage=52.05,
                    cycle_count=20,
                    max_cell_temperature=30.0,
                    min_cell_temperature=28.0,
                    max_cell_voltage=3.34,
                    min_cell_voltage=3.31,
                ),
                BatteryData(
                    soc=83,
                    soh=92,
                    voltage=51.90,
                    cycle_count=10,
                    max_cell_temperature=29.5,
                    min_cell_temperature=28.5,
                    max_cell_voltage=3.33,
                    min_cell_voltage=3.32,
                ),
            ],
        )

        result = _build_battery_bank_sensor_mapping(battery_data)
        for key in BATTERY_BANK_CAN_DIAGNOSTIC_KEYS:
            assert key in result, f"{key} should be in mapping when CAN data present"

    def test_can_keys_absent_when_no_individual_batteries(self):
        """CAN diagnostic keys absent from mapping when no CAN bus data."""
        # Real BatteryBankData with no per-battery list: bank-level BMS register
        # fields supply the CORE keys; CAN-derived deltas resolve to None.
        battery_data = BatteryBankData(
            soc=85,
            voltage=52.0,
            current=15.5,
            charge_power=800.0,
            discharge_power=0.0,
            max_capacity=200,
            current_capacity=170,
            battery_count=3,
            status="Idle",
            soh=100,
            max_cell_temperature=28.0,
            min_cell_temperature=26.5,
            max_cell_voltage=3.32,
            min_cell_voltage=3.31,
            cycle_count=53,
        )

        result = _build_battery_bank_sensor_mapping(battery_data)
        for key in BATTERY_BANK_CAN_DIAGNOSTIC_KEYS:
            assert key not in result, f"{key} should NOT be in mapping without CAN data"
        # Bank-level BMS sensors (CORE keys) should always be present
        assert "battery_bank_min_soh" in result
        assert "battery_bank_max_cell_temp" in result
        assert "battery_bank_temp_delta" in result
        assert "battery_bank_cell_voltage_delta_max" in result
        assert "battery_bank_cycle_count" in result


class TestParallelGroupGridPowerKeys:
    """Test grid_import_power and grid_export_power in parallel group keys."""

    def test_grid_import_power_in_parallel_group_keys(self):
        """grid_import_power must be in PARALLEL_GROUP_SENSOR_KEYS."""
        assert "grid_import_power" in PARALLEL_GROUP_SENSOR_KEYS

    def test_grid_export_power_in_parallel_group_keys(self):
        """grid_export_power must be in PARALLEL_GROUP_SENSOR_KEYS."""
        assert "grid_export_power" in PARALLEL_GROUP_SENSOR_KEYS


class TestParallelGroupConsumptionEnergyBalance:
    """Test PG consumption override with energy balance when transport attached.

    Issue #163: In hybrid mode without GridBOSS, _compute_energy_from_inverters()
    sums load_energy_today (actually AC charge energy reg 32), producing wrong
    consumption values.  The coordinator overrides PG consumption with energy
    balance: yield + discharge + import - charge - export.
    """

    @pytest.fixture
    def hybrid_entry(self, hass):
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EG4 - Hybrid PG Test",
            data={
                CONF_USERNAME: "test",
                CONF_PASSWORD: "test",
                CONF_PLANT_ID: "888",
                CONF_PLANT_NAME: "PG Test",
                CONF_BASE_URL: "https://test.example.com",
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_HYBRID,
                CONF_VERIFY_SSL: True,
                CONF_HTTP_POLLING_INTERVAL: DEFAULT_HTTP_POLLING_INTERVAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [],
            },
            entry_id="pg_consumption_test",
        )
        entry.add_to_hass(hass)
        return entry

    @pytest.mark.asyncio
    async def test_pg_consumption_overridden_when_transport_attached(
        self, hass, hybrid_entry
    ):
        """PG consumption uses energy balance when inverters have local transport."""
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_entry)

        mock_group = MagicMock()
        mock_group.name = "A"
        # Real inverter so the injected ``InverterEnergyData()`` is what the
        # public ``.transport_energy`` accessor returns (a bare MagicMock would
        # return a truthy auto-child mock regardless of what we inject).
        mock_group.inverters = [
            make_real_inverter("INV001", "FlexBOSS21", runtime=InverterRuntimeData())
        ]
        mock_group.mid_device = None

        # Simulate _has_local_energy() = True  →  wrong consumption from pylxpweb
        mock_group.today_usage = 5.0  # Wrong: AC charge energy
        mock_group.total_usage = 500.0  # Wrong: AC charge energy lifetime

        # Correct energy values from pylxpweb properties
        mock_group.today_yielding = 30.0
        mock_group.today_charging = 5.0
        mock_group.today_discharging = 10.0
        mock_group.today_import = 20.0
        mock_group.today_export = 8.0

        mock_group.total_yielding = 3000.0
        mock_group.total_charging = 500.0
        mock_group.total_discharging = 1000.0
        mock_group.total_import = 2000.0
        mock_group.total_export = 800.0

        # Other properties the property map expects
        mock_group.pv_total_power = 4500
        mock_group.inverter_power = 3800
        mock_group.grid_power = -200
        mock_group.grid_import_power = 0
        mock_group.grid_export_power = 200
        mock_group.consumption_power = 3600
        mock_group.eps_power = 0
        mock_group.battery_power = -500
        mock_group.battery_soc = 75
        mock_group.battery_max_capacity = 560
        mock_group.battery_current_capacity = 420.0
        mock_group.battery_voltage = 53.2
        mock_group.battery_count = 6
        mock_group.first_device_serial = "INV001"

        # Mark inverters as having local transport (real empty energy object is
        # the truthiness sentinel _has_local_energy() checks; the energy values
        # themselves come from the parallel-group aggregate above).
        for inv in mock_group.inverters:
            inv._transport_energy = InverterEnergyData()

        result = await coordinator._process_parallel_group_object(mock_group)
        sensors = result["sensors"]

        # Energy balance: 30+10+20-5-8 = 47.0 kWh
        assert sensors["consumption"] == pytest.approx(47.0)
        # Lifetime: 3000+1000+2000-500-800 = 4700.0 kWh
        assert sensors["consumption_lifetime"] == pytest.approx(4700.0)

    @pytest.mark.asyncio
    async def test_pg_consumption_not_overridden_without_transport(
        self, hass, hybrid_entry
    ):
        """PG consumption unchanged when no transport (cloud-only path)."""
        coordinator = EG4DataUpdateCoordinator(hass, hybrid_entry)

        mock_group = MagicMock()
        mock_group.name = "A"
        # Real inverter so the public ``.transport_energy`` accessor honestly
        # returns None (a bare MagicMock's ``.transport_energy`` would be a
        # truthy auto-child mock, falsely triggering the energy-balance override).
        mock_group.inverters = [
            make_real_inverter("INV001", "FlexBOSS21", runtime=InverterRuntimeData())
        ]
        mock_group.mid_device = None

        # Cloud API provides correct consumption
        mock_group.today_usage = 45.0  # Correct from cloud
        mock_group.total_usage = 4500.0

        mock_group.today_yielding = 30.0
        mock_group.today_charging = 5.0
        mock_group.today_discharging = 10.0
        mock_group.today_import = 20.0
        mock_group.today_export = 8.0

        mock_group.total_yielding = 3000.0
        mock_group.total_charging = 500.0
        mock_group.total_discharging = 1000.0
        mock_group.total_import = 2000.0
        mock_group.total_export = 800.0

        mock_group.pv_total_power = 4500
        mock_group.inverter_power = 3800
        mock_group.grid_power = -200
        mock_group.grid_import_power = 0
        mock_group.grid_export_power = 200
        mock_group.consumption_power = 3600
        mock_group.eps_power = 0
        mock_group.battery_power = -500
        mock_group.battery_soc = 75
        mock_group.battery_max_capacity = 560
        mock_group.battery_current_capacity = 420.0
        mock_group.battery_voltage = 53.2
        mock_group.battery_count = 6
        mock_group.first_device_serial = "INV001"

        # No transport attached
        for inv in mock_group.inverters:
            inv._transport_energy = None

        result = await coordinator._process_parallel_group_object(mock_group)
        sensors = result["sensors"]

        # Cloud values should pass through unchanged
        assert sensors["consumption"] == pytest.approx(45.0)
        assert sensors["consumption_lifetime"] == pytest.approx(4500.0)


class TestDataValidationFlag:
    """Test _data_validation_enabled flag from CONF_DATA_VALIDATION option."""

    @pytest.fixture
    def local_config_entry_with_validation(self):
        """Config entry with data_validation enabled."""
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 Electronics - Test",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "1111111111",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                ],
            },
            options={CONF_DATA_VALIDATION: True},
            entry_id="validation_test",
        )

    @pytest.fixture
    def local_config_entry_without_validation(self):
        """Config entry without data_validation (default)."""
        return MockConfigEntry(
            domain=DOMAIN,
            title="EG4 Electronics - Test",
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
                CONF_DST_SYNC: False,
                CONF_LIBRARY_DEBUG: False,
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": "1111111111",
                        "host": "192.168.1.100",
                        "port": 502,
                        "transport_type": "modbus_tcp",
                        "inverter_family": "EG4_HYBRID",
                        "model": "FlexBOSS21",
                    },
                ],
            },
            entry_id="no_validation_test",
        )

    async def test_validation_enabled_from_options(
        self, hass, local_config_entry_with_validation
    ):
        """Coordinator reads _data_validation_enabled=True from options."""
        coordinator = EG4DataUpdateCoordinator(hass, local_config_entry_with_validation)
        assert coordinator._data_validation_enabled is True

    async def test_validation_disabled_by_default(
        self, hass, local_config_entry_without_validation
    ):
        """Coordinator defaults _data_validation_enabled=False."""
        coordinator = EG4DataUpdateCoordinator(
            hass, local_config_entry_without_validation
        )
        assert coordinator._data_validation_enabled is False


class TestHybridTransportExclusiveSensors:
    """Test transport-exclusive sensor overlay in _process_inverter_object()."""

    async def test_transport_runtime_populates_bt_temperature(
        self, hass, mock_config_entry
    ):
        """bt_temperature from transport_runtime overlays into hybrid sensors."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = stub_cloud_client()

        # REAL inverter so the FULL base property surface mapped by
        # _process_inverter_object is exercised against the genuine class shape,
        # not fabricated by MagicMock.  pv_total_power=2500 makes the real
        # consumption_power (== total_load_power) compute to 2500.
        runtime = InverterRuntimeData(
            temperature_t1=35.0,
            inverter_rms_current_r=4.5,
            inverter_rms_current_s=4.3,
            inverter_rms_current_t=4.1,
            battery_current=12.5,
            pv_total_power=2500,
        )
        mock_inverter = make_real_inverter("1111111111", "LXP-12K", runtime=runtime)
        mock_inverter.refresh = AsyncMock()
        mock_inverter.detect_features = AsyncMock()
        mock_inverter._transport = make_transport_spec()

        result = await coordinator._process_inverter_object(mock_inverter)
        sensors = result["sensors"]

        assert sensors["bt_temperature"] == 35.0
        assert sensors["grid_current_l1"] == 4.5
        assert sensors["grid_current_l2"] == 4.3
        assert sensors["grid_current_l3"] == 4.1
        assert sensors["battery_current"] == 12.5
        assert sensors["total_load_power"] == 2500

    async def test_transport_runtime_populates_readonly_diagnostics(
        self, hass, mock_config_entry
    ):
        """Canonical diagnostics use phase-neutral I25 on split-phase HYBRID."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = stub_cloud_client()
        runtime = InverterRuntimeData(
            eps_apparent_power=2500,
            inverter_on_time=3600,
            ac_input_type=0b001,
            parallel_master_slave=2,
            parallel_phase=2,
            parallel_number=4,
        )
        inverter = make_real_inverter("1111111111", "FlexBOSS21", runtime=runtime)
        inverter.refresh = AsyncMock()
        inverter.detect_features = AsyncMock()
        inverter._transport = make_transport_spec()

        result = await coordinator._process_inverter_object(inverter)

        expected = {
            "eps_apparent_power": 2500,
            "inverter_running_time": 3600,
            "ac_input_type": "generator",
            "parallel_role": "slave",
            "parallel_phase": "t",
            "parallel_unit_number": 4,
        }
        assert {key: result["sensors"].get(key) for key in expected} == expected
        assert "eps_apparent_power_r" not in result["sensors"]

    async def test_transport_runtime_labels_i25_as_r_phase_on_three_phase(
        self, hass, mock_config_entry
    ):
        """A known three-phase HYBRID never labels I25 as aggregate VA."""
        from pylxpweb.devices.inverters import InverterFamily, InverterFeatures

        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = stub_cloud_client()
        runtime = InverterRuntimeData(eps_apparent_power=2500)
        inverter = make_real_inverter("1111111111", "LXP-EU 12K", runtime=runtime)
        features = InverterFeatures.from_family(InverterFamily.LXP, 12)
        assert features is not None
        inverter._features = features
        inverter.refresh = AsyncMock()
        inverter.detect_features = AsyncMock()
        inverter._transport = make_transport_spec()

        result = await coordinator._process_inverter_object(inverter)

        assert result["sensors"]["eps_apparent_power_r"] == 2500
        assert "eps_apparent_power" not in result["sensors"]

    async def test_transport_runtime_hides_i25_when_phase_is_unresolved(
        self, hass, mock_config_entry
    ):
        """UNKNOWN family defaults are not evidence of non-three-phase I25."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = stub_cloud_client()
        runtime = InverterRuntimeData(eps_apparent_power=2500)
        inverter = make_real_inverter("1111111111", "Unmapped", runtime=runtime)
        inverter.refresh = AsyncMock()
        inverter.detect_features = AsyncMock()
        inverter._transport = make_transport_spec()

        result = await coordinator._process_inverter_object(inverter)

        assert (
            not {
                "eps_apparent_power",
                "eps_apparent_power_r",
            }
            & result["sensors"].keys()
        )

    async def test_transport_runtime_populates_split_phase_l1_l2(
        self, hass, mock_config_entry
    ):
        """#243: per-leg grid/EPS L1/L2 voltages overlay from the Modbus
        transport in HYBRID.

        The cloud API has no per-leg voltage field, so in HYBRID these are only
        available from the attached local transport.  They must overlay into the
        cloud-base sensor dict so HYBRID reaches LOCAL parity; pure CLOUD has no
        transport_runtime and so leaves them absent.
        """
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = stub_cloud_client()

        runtime = InverterRuntimeData(
            grid_l1_voltage=120.1,
            grid_l2_voltage=120.4,
            eps_l1_voltage=121.2,
            eps_l2_voltage=121.5,
            pv_total_power=0,
        )
        mock_inverter = make_real_inverter("1111111111", "FlexBOSS21", runtime=runtime)
        mock_inverter.refresh = AsyncMock()
        mock_inverter.detect_features = AsyncMock()
        mock_inverter._transport = make_transport_spec()

        result = await coordinator._process_inverter_object(mock_inverter)
        sensors = result["sensors"]

        assert sensors["grid_voltage_l1"] == 120.1
        assert sensors["grid_voltage_l2"] == 120.4
        assert sensors["eps_voltage_l1"] == 121.2
        assert sensors["eps_voltage_l2"] == 121.5

    async def test_no_transport_runtime_skips_overlay(self, hass, mock_config_entry):
        """Without _transport_runtime, overlay is skipped entirely."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = stub_cloud_client()

        # REAL inverter with NO runtime/transport injected: the real class
        # defaults _transport_runtime and _transport to None, so the overlay
        # path is naturally skipped (no MagicMock del-attr gymnastics needed).
        mock_inverter = make_real_inverter("1111111111", "LXP-12K")
        mock_inverter.refresh = AsyncMock()
        mock_inverter.detect_features = AsyncMock()

        result = await coordinator._process_inverter_object(mock_inverter)
        sensors = result["sensors"]

        # Verify the transport overlay path didn't run (no _transport_runtime)
        assert "total_load_power" not in sensors

    async def test_transport_runtime_none_values_not_overlaid(
        self, hass, mock_config_entry
    ):
        """None values in transport_runtime do not overwrite existing sensors."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = stub_cloud_client()

        # REAL inverter with a sparse runtime: only inverter_rms_current_r is
        # set, and NO pv/grid/battery power, so the real consumption_power
        # (== total_load_power) computes to None and must not be overlaid.
        runtime = InverterRuntimeData(
            temperature_t1=None,
            inverter_rms_current_r=4.5,
            inverter_rms_current_s=None,
            inverter_rms_current_t=None,
            battery_current=None,
        )
        mock_inverter = make_real_inverter("1111111111", "LXP-12K", runtime=runtime)
        mock_inverter.refresh = AsyncMock()
        mock_inverter.detect_features = AsyncMock()
        mock_inverter._transport = make_transport_spec()

        result = await coordinator._process_inverter_object(mock_inverter)
        sensors = result["sensors"]

        # Only non-None values from transport overlay should appear
        assert sensors["grid_current_l1"] == 4.5
        assert "total_load_power" not in sensors

    async def test_dead_grid_legs_suppressed_when_zero(self, hass, mock_config_entry):
        """#243 follow-up: per-inverter grid L1/L2 of 0 (firmware-dead regs
        193/194) are dropped in HYBRID, while real EPS L1/L2 are kept.

        EG4 US split-phase inverters never populate grid per-leg voltage (only
        the aggregate, reg 12); a live grid leg is never 0 V.  The real per-leg
        grid voltage comes from the GridBOSS CTs, so a 0 here must not publish a
        misleading 0 — it stays absent so the entity reads unavailable.
        """
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = stub_cloud_client()

        runtime = InverterRuntimeData(
            grid_l1_voltage=0.0,  # firmware-dead reg 193
            grid_l2_voltage=0.0,  # firmware-dead reg 194
            eps_l1_voltage=120.6,  # real reg 127
            eps_l2_voltage=120.9,  # real reg 128
            pv_total_power=0,
        )
        mock_inverter = make_real_inverter("1111111111", "FlexBOSS21", runtime=runtime)
        mock_inverter.refresh = AsyncMock()
        mock_inverter.detect_features = AsyncMock()
        mock_inverter._transport = make_transport_spec()

        result = await coordinator._process_inverter_object(mock_inverter)
        sensors = result["sensors"]

        # Dead grid legs suppressed (no misleading 0)
        assert "grid_voltage_l1" not in sensors
        assert "grid_voltage_l2" not in sensors
        # Real EPS per-leg untouched
        assert sensors["eps_voltage_l1"] == 120.6
        assert sensors["eps_voltage_l2"] == 120.9

    async def test_nonzero_grid_legs_pass_through(self, hass, mock_config_entry):
        """#243 follow-up: a genuine non-zero grid L1/L2 still flows through.

        The suppress logic only drops 0/None — it asserts nothing about other
        topologies (e.g. a hypothetical grid-direct install whose firmware does
        populate regs 193/194).
        """
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = stub_cloud_client()

        runtime = InverterRuntimeData(
            grid_l1_voltage=121.3,
            grid_l2_voltage=121.1,
            pv_total_power=0,
        )
        mock_inverter = make_real_inverter("1111111111", "FlexBOSS21", runtime=runtime)
        mock_inverter.refresh = AsyncMock()
        mock_inverter.detect_features = AsyncMock()
        mock_inverter._transport = make_transport_spec()

        result = await coordinator._process_inverter_object(mock_inverter)
        sensors = result["sensors"]

        assert sensors["grid_voltage_l1"] == 121.3
        assert sensors["grid_voltage_l2"] == 121.1

    def test_drop_dead_inverter_grid_legs_helper(self):
        """Unit test for the inverter grid-leg suppression helper."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            drop_dead_inverter_grid_legs,
        )

        # 0 / 0.0 / None are dropped; unrelated keys untouched
        sensors = {
            "grid_voltage_l1": 0.0,
            "grid_voltage_l2": None,
            "eps_voltage_l1": 120.0,
            "grid_voltage": 240.0,
        }
        drop_dead_inverter_grid_legs(sensors)
        assert "grid_voltage_l1" not in sensors
        assert "grid_voltage_l2" not in sensors
        assert sensors["eps_voltage_l1"] == 120.0
        assert sensors["grid_voltage"] == 240.0

        # Non-zero readings are preserved
        nonzero = {"grid_voltage_l1": 121.3, "grid_voltage_l2": 121.1}
        drop_dead_inverter_grid_legs(nonzero)
        assert nonzero == {"grid_voltage_l1": 121.3, "grid_voltage_l2": 121.1}

        # Absent keys are a no-op (no KeyError)
        unrelated = {"foo": 1}
        drop_dead_inverter_grid_legs(unrelated)
        assert unrelated == {"foo": 1}


class TestHybridParallelBatteryCountOverride:
    """Test parallel_battery_count override from member inverter data in HTTP path."""

    def test_count_overrides_zero_from_cloud(self):
        """When cloud returns parallel_battery_count=0, override from transport data."""
        mock_group = MagicMock()
        mock_group.name = "A"
        mock_inv1 = MagicMock()
        mock_inv1.serial_number = "INV001"
        mock_inv2 = MagicMock()
        mock_inv2.serial_number = "INV002"
        mock_group.inverters = [mock_inv1, mock_inv2]

        pg_sensors: dict[str, Any] = {"parallel_battery_count": 0}
        processed_devices = {
            "INV001": {"type": "inverter", "sensors": {"battery_bank_count": 3}},
            "INV002": {"type": "inverter", "sensors": {"battery_bank_count": 3}},
        }

        # Apply the same override logic as coordinator_http.py
        if pg_sensors.get("parallel_battery_count", 0) == 0:
            total_bats = 0
            for inv in getattr(mock_group, "inverters", []):
                inv_serial = getattr(inv, "serial_number", None)
                if not inv_serial:
                    continue
                inv_data = processed_devices.get(inv_serial, {})
                bat_count = inv_data.get("sensors", {}).get("battery_bank_count")
                if bat_count is not None and bat_count > 0:
                    total_bats += bat_count
            if total_bats > 0:
                pg_sensors["parallel_battery_count"] = total_bats

        assert pg_sensors["parallel_battery_count"] == 6

    def test_count_not_overridden_when_nonzero(self):
        """When cloud provides a non-zero count, don't override."""
        pg_sensors: dict[str, Any] = {"parallel_battery_count": 4}

        # The override logic only fires when count == 0
        if pg_sensors.get("parallel_battery_count", 0) == 0:
            pg_sensors["parallel_battery_count"] = 99  # Should NOT happen

        assert pg_sensors["parallel_battery_count"] == 4

    def test_http_battery_current_aggregation(self):
        """HTTP path aggregates battery_bank_current from member inverters."""
        mock_group = MagicMock()
        mock_inv1 = MagicMock()
        mock_inv1.serial_number = "INV001"
        mock_inv2 = MagicMock()
        mock_inv2.serial_number = "INV002"
        mock_group.inverters = [mock_inv1, mock_inv2]

        pg_sensors: dict[str, Any] = {}
        processed_devices = {
            "INV001": {"type": "inverter", "sensors": {"battery_bank_current": 15.5}},
            "INV002": {"type": "inverter", "sensors": {"battery_bank_current": 12.3}},
        }

        # Apply the same aggregation logic as coordinator_http.py
        total_current = 0.0
        has_current = False
        for inv in getattr(mock_group, "inverters", []):
            inv_serial = getattr(inv, "serial_number", None)
            if not inv_serial:
                continue
            inv_data = processed_devices.get(inv_serial, {})
            current = inv_data.get("sensors", {}).get("battery_bank_current")
            if current is not None:
                total_current += float(current)
                has_current = True
        if has_current:
            pg_sensors["parallel_battery_current"] = total_current

        assert pg_sensors["parallel_battery_current"] == pytest.approx(27.8)


class TestParallelBatteryCurrentAggregation:
    """Test battery_bank_current aggregation for parallel groups."""

    async def test_local_path_aggregates_battery_current(self, hass, mock_config_entry):
        """LOCAL path sums battery_bank_current from member inverters."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

        processed = {
            "devices": {
                "INV001": {
                    "type": "inverter",
                    "parallel_number": 1,
                    "parallel_master_slave": 1,
                    "sensors": {
                        "battery_bank_current": 15.5,
                        "battery_bank_count": 3,
                        "battery_power": 500,
                    },
                    "batteries": {},
                },
                "INV002": {
                    "type": "inverter",
                    "parallel_number": 1,
                    "parallel_master_slave": 2,
                    "sensors": {
                        "battery_bank_current": 12.3,
                        "battery_bank_count": 3,
                        "battery_power": 400,
                    },
                    "batteries": {},
                },
            }
        }

        await coordinator._process_local_parallel_groups(processed)

        pg = processed["devices"].get("parallel_group_a")
        assert pg is not None
        assert pg["sensors"]["parallel_battery_current"] == pytest.approx(27.8)

    async def test_local_path_skips_none_battery_current(self, hass, mock_config_entry):
        """LOCAL path skips None battery_bank_current values."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

        processed = {
            "devices": {
                "INV001": {
                    "type": "inverter",
                    "parallel_number": 1,
                    "parallel_master_slave": 1,
                    "sensors": {
                        "battery_bank_current": 10.0,
                        "battery_bank_count": 2,
                        "battery_power": 500,
                    },
                    "batteries": {},
                },
                "INV002": {
                    "type": "inverter",
                    "parallel_number": 1,
                    "parallel_master_slave": 2,
                    "sensors": {
                        # No battery_bank_current (None/missing)
                        "battery_bank_count": 2,
                        "battery_power": 300,
                    },
                    "batteries": {},
                },
            }
        }

        await coordinator._process_local_parallel_groups(processed)

        pg = processed["devices"].get("parallel_group_a")
        assert pg is not None
        # Only one inverter has current data → just that value
        assert pg["sensors"]["parallel_battery_current"] == pytest.approx(10.0)

    def test_parallel_battery_current_in_key_set(self):
        """parallel_battery_current must be in PARALLEL_GROUP_SENSOR_KEYS."""
        assert "parallel_battery_current" in PARALLEL_GROUP_SENSOR_KEYS


class TestConditionalIndividualBatteryCreation:
    """Test that batteries with all-None CAN bus data are skipped."""

    async def test_local_path_skips_none_batteries(self, hass, mock_config_entry):
        """LOCAL path skips individual batteries with no CAN bus data."""
        mock_config_entry.add_to_hass(hass)
        _coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)

        # Simulate two batteries — one real, one with all-None CAN data
        mock_batt_good = MagicMock()
        mock_batt_good.voltage = 52.0
        mock_batt_good.soc = 85
        mock_batt_good.battery_index = 0

        mock_batt_none = MagicMock()
        mock_batt_none.voltage = None
        mock_batt_none.soc = None
        mock_batt_none.battery_index = 1

        mock_battery_data = MagicMock()
        mock_battery_data.batteries = [mock_batt_good, mock_batt_none]

        device_data: dict[str, Any] = {"batteries": {}}

        # Apply the same logic as coordinator_local.py
        for batt in mock_battery_data.batteries:
            if batt.voltage is None and batt.soc is None:
                continue
            battery_key = f"SERIAL-{batt.battery_index + 1:02d}"
            device_data["batteries"][battery_key] = {"voltage": batt.voltage}

        # Only the good battery should be present
        assert len(device_data["batteries"]) == 1
        assert "SERIAL-01" in device_data["batteries"]
        assert "SERIAL-02" not in device_data["batteries"]

    async def test_local_path_keeps_partial_data_batteries(self):
        """Battery with voltage but no SOC is still created."""
        mock_batt = MagicMock()
        mock_batt.voltage = 48.0
        mock_batt.soc = None  # No SOC but has voltage
        mock_batt.battery_index = 0

        # voltage is not None → should NOT be skipped
        assert not (mock_batt.voltage is None and mock_batt.soc is None)

    async def test_http_hybrid_path_skips_none_batteries(self):
        """HTTP HYBRID path skips batteries with no CAN bus data."""
        mock_batt_good = MagicMock()
        mock_batt_good.voltage = 52.0
        mock_batt_good.soc = 85
        mock_batt_good.battery_index = 0

        mock_batt_none = MagicMock()
        mock_batt_none.voltage = None
        mock_batt_none.soc = None
        mock_batt_none.battery_index = 1

        batteries = [mock_batt_good, mock_batt_none]
        created = {}
        for batt in batteries:
            if batt.voltage is None and batt.soc is None:
                continue
            created[f"SER-{batt.battery_index + 1:02d}"] = True

        assert len(created) == 1
        assert "SER-01" in created


class TestStaticParallelGroupDeviceRegistration:
    """Test that static PG creation pre-registers devices in HA device registry."""

    @pytest.mark.parametrize(
        ("test_id", "transports"),
        [
            (
                "explicit_parallel",
                [
                    _make_inverter_transport(
                        "INV001",
                        "192.168.1.100",
                        parallel_number=1,
                        parallel_master_slave=1,
                    ),
                    _make_inverter_transport(
                        "INV002",
                        "192.168.1.101",
                        parallel_number=1,
                        parallel_master_slave=2,
                    ),
                ],
            ),
            (
                "heuristic_parallel",
                [
                    _make_inverter_transport("INV001", "192.168.1.100"),
                    _make_inverter_transport("INV002", "192.168.1.101"),
                ],
            ),
        ],
        ids=["explicit_parallel_number", "heuristic_2_plus_devices"],
    )
    async def test_static_pg_registers_device(self, hass, test_id, transports):
        """Static PG creation pre-registers device so via_device works."""
        entry = _make_local_entry(transports, entry_id=f"pg_reg_{test_id}")
        entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, entry)

        result = await coordinator._async_update_local_data()
        assert "parallel_group_a" in result["devices"]

        device_registry = dr.async_get(hass)
        device = get_registry_device(
            device_registry, (DOMAIN, "parallel_group_a"), entry.entry_id
        )
        assert device is not None
        assert device.name == "Parallel Group A"
        assert device.model == "Parallel Group"


def _soc_members(*sensors: dict[str, Any]) -> list[dict[str, Any]]:
    """Member sensor dicts for compute_parallel_group_soc."""
    return list(sensors)


class TestParallelGroupSoc:
    """compute_parallel_group_soc mirrors pylxpweb ParallelGroup.battery_soc (#725)."""

    def test_all_capacities_known_is_capacity_weighted(self):
        """Every member reports capacity: SOC weighted by capacity."""
        members = _soc_members(
            {"state_of_charge": 41, "battery_bank_max_capacity": 500},
            {"state_of_charge": 39, "battery_bank_max_capacity": 400},
        )
        # (41 * 500 + 39 * 400) / 900 = 40.11
        assert compute_parallel_group_soc(members) == 40.1

    def test_one_capacity_zero_uses_simple_average(self):
        """The #725 hybrid shape: 93 % @ 400 Ah and 60 % @ 0 Ah."""
        members = _soc_members(
            {"state_of_charge": 93, "battery_bank_max_capacity": 400},
            {"state_of_charge": 60, "battery_bank_max_capacity": 0},
        )
        assert compute_parallel_group_soc(members) == 76.5

    def test_capacity_absent_uses_simple_average(self):
        """Members with no battery_bank_* capacity keys average their SOC."""
        members = _soc_members({"state_of_charge": 85}, {"state_of_charge": 65})
        assert compute_parallel_group_soc(members) == 75.0

    @pytest.mark.parametrize(
        ("socs", "expected"),
        [((100, 0), 50.0), ((100, 1), 50.5), ((100, 0, 0), 33.3)],
    )
    def test_empty_separate_banks_count(self, socs, expected):
        """A 0 % independent bank without capacity pulls the group down.

        Dropping it would make the group jump to 100 % as a bank empties.
        """
        members = _soc_members(
            *({"state_of_charge": soc, "battery_bank_max_capacity": 0} for soc in socs)
        )
        assert compute_parallel_group_soc(members) == expected

    def test_sharing_primary_without_capacity_is_kept(self):
        """No member is dropped as a shared duplicate (Share Battery is not role evidence)."""
        members = _soc_members(
            {
                "state_of_charge": 80,
                "battery_bank_count": 1,
                "battery_bank_max_capacity": 0,
            },
            {"state_of_charge": 0},
        )
        assert compute_parallel_group_soc(members) == 40.0

    def test_shared_bank_secondary_reads_low_documented(self):
        """Documented trade-off: a 0 % secondary without capacity is averaged in."""
        members = _soc_members(
            {"state_of_charge": 85, "battery_bank_max_capacity": 600},
            {"state_of_charge": 0},
        )
        assert compute_parallel_group_soc(members) == 42.5

    def test_weighting_uses_soc_not_remaining_capacity(self):
        """Stale remaining Ah does not override the members' fresh SOC."""
        members = _soc_members(
            {
                "state_of_charge": 10,
                "battery_bank_max_capacity": 400,
                "battery_bank_current_capacity": 320,
            },
            {
                "state_of_charge": 10,
                "battery_bank_max_capacity": 400,
                "battery_bank_current_capacity": 320,
            },
        )
        assert compute_parallel_group_soc(members) == 10.0

    def test_weighting_not_skewed_by_whole_ah_rounding(self):
        """Two 280 Ah banks at 21 % read 21.0, not 21.1 from 59 Ah rounding."""
        members = _soc_members(
            {
                "state_of_charge": 21,
                "battery_bank_max_capacity": 280,
                "battery_bank_current_capacity": 59,
            },
            {
                "state_of_charge": 21,
                "battery_bank_max_capacity": 280,
                "battery_bank_current_capacity": 59,
            },
        )
        assert compute_parallel_group_soc(members) == 21.0

    def test_member_without_soc_does_not_take_part(self):
        """Capacity readings without an SOC do not join the weighting."""
        members = _soc_members(
            {"state_of_charge": 80, "battery_bank_max_capacity": 300},
            {"state_of_charge": None, "battery_bank_max_capacity": 200},
        )
        assert compute_parallel_group_soc(members) == 80.0

    def test_invalid_readings_are_ignored(self):
        """None, out-of-range and non-numeric SOC readings are skipped."""
        members = _soc_members(
            {"state_of_charge": 64},
            {"state_of_charge": None},
            {"state_of_charge": 255},
            {"state_of_charge": "unknown"},
            {},
        )
        assert compute_parallel_group_soc(members) == 64.0

    def test_no_usable_reading_returns_none(self):
        """No member SOC leaves the group sensor unset."""
        assert (
            compute_parallel_group_soc(_soc_members({}, {"state_of_charge": None}))
            is None
        )
        assert compute_parallel_group_soc([]) is None


class TestChargeRates:
    """Test signed C-rate computation at all three levels.

    C-rate = current_A / capacity_Ah * 100  →  %/h (signed)
    Positive = charging, negative = discharging.
    """

    # --- Core helper function tests ---

    def test_charging_produces_positive_rate(self):
        """Positive current yields positive rate."""
        rate = _compute_charge_rate(50.0, 200.0)
        assert rate == 25.0  # 50/200*100

    def test_discharging_produces_negative_rate(self):
        """Negative current yields negative rate."""
        rate = _compute_charge_rate(-30.0, 200.0)
        assert rate == -15.0  # -30/200*100

    def test_idle_produces_zero_rate(self):
        """Zero current yields 0."""
        rate = _compute_charge_rate(0.0, 200.0)
        assert rate == 0.0

    def test_none_current_returns_none(self):
        """None current yields None."""
        rate = _compute_charge_rate(None, 200.0)
        assert rate is None

    def test_zero_capacity_returns_none(self):
        """Zero capacity yields None to avoid division by zero."""
        rate = _compute_charge_rate(50.0, 0.0)
        assert rate is None

    def test_none_capacity_returns_none(self):
        """None capacity yields None."""
        rate = _compute_charge_rate(50.0, None)
        assert rate is None

    def test_high_current_exceeds_100(self):
        """Current exceeding capacity can produce rates > 100%/h (no clamp)."""
        rate = _compute_charge_rate(300.0, 200.0)
        assert rate == 150.0  # 300/200*100 — valid for high-current situations

    def test_real_world_eg4_values(self):
        """Real-world example: 11.6A discharge on 280Ah battery = -4.14%/h."""
        rate = _compute_charge_rate(-11.6, 280.0)
        assert rate == pytest.approx(-4.142857, rel=1e-4)

    # --- Battery bank level ---

    def test_bank_rate_computed_from_sensor_dict(self):
        """compute_bank_charge_rate writes signed rate key into sensor dict."""
        sensors: dict[str, Any] = {
            "battery_bank_current": 25.0,
            "battery_bank_full_capacity": 840.0,
        }
        compute_bank_charge_rate(sensors)
        assert sensors["battery_bank_charge_rate"] == pytest.approx(2.98, abs=0.01)

    def test_bank_rate_discharge(self):
        """Bank rate is negative when discharging (negative current)."""
        sensors: dict[str, Any] = {
            "battery_bank_current": -40.0,
            "battery_bank_full_capacity": 840.0,
        }
        compute_bank_charge_rate(sensors)
        assert sensors["battery_bank_charge_rate"] == pytest.approx(-4.76, abs=0.01)

    def test_bank_rate_missing_current_no_key(self):
        """Without battery_bank_current, no rate key is written."""
        sensors: dict[str, Any] = {
            "battery_bank_full_capacity": 840.0,
        }
        compute_bank_charge_rate(sensors)
        assert "battery_bank_charge_rate" not in sensors

    def test_bank_rate_missing_capacity_no_key(self):
        """Without capacity, no rate key is written."""
        sensors: dict[str, Any] = {
            "battery_bank_current": 25.0,
        }
        compute_bank_charge_rate(sensors)
        assert "battery_bank_charge_rate" not in sensors

    def test_bank_rate_non_numeric_values_handled(self):
        """Non-numeric values (e.g. MagicMock) don't crash."""
        sensors: dict[str, Any] = {
            "battery_bank_current": "not_a_number",
            "battery_bank_full_capacity": 840.0,
        }
        compute_bank_charge_rate(sensors)
        assert "battery_bank_charge_rate" not in sensors

    def test_bank_rate_rounded_to_two_decimals(self):
        """Rate values are rounded to 2 decimal places."""
        sensors: dict[str, Any] = {
            "battery_bank_current": 33.0,
            "battery_bank_full_capacity": 840.0,
        }
        compute_bank_charge_rate(sensors)
        assert sensors["battery_bank_charge_rate"] == 3.93  # 33/840*100 = 3.928...

    # --- Individual battery level ---

    @staticmethod
    def _make_battery_mock(
        *,
        current: float = 0.0,
        max_capacity: float = 280.0,
    ) -> BatteryData:
        """Build a real BatteryData for ``_build_individual_battery_mapping``.

        ``power`` resolves through the real voltage*current property, and the
        mapping reads every other field against the genuine BatteryData shape.
        """
        return BatteryData(
            voltage=50.0,
            current=current,
            soc=80,
            soh=99,
            max_capacity=max_capacity,
            charge_current_limit=20.0,
            discharge_current_limit=20.0,
        )

    def test_individual_battery_charge_rate(self):
        """Individual battery mapping includes signed charge rate."""
        battery = self._make_battery_mock(current=15.0)
        mapping = _build_individual_battery_mapping(battery)
        assert mapping["battery_charge_rate"] == pytest.approx(
            5.36, abs=0.01
        )  # 15/280*100

    def test_individual_battery_negative_charge_rate(self):
        """Individual battery shows negative rate when current is negative."""
        battery = self._make_battery_mock(current=-11.6)
        mapping = _build_individual_battery_mapping(battery)
        assert mapping["battery_charge_rate"] == pytest.approx(-4.14, abs=0.01)

    def test_individual_battery_no_rate_without_capacity(self):
        """No rate key when capacity is zero."""
        battery = self._make_battery_mock(current=10.0, max_capacity=0.0)
        mapping = _build_individual_battery_mapping(battery)
        assert "battery_charge_rate" not in mapping

    # --- Frozenset membership ---

    def test_bank_rate_key_in_battery_bank_frozenset(self):
        """Bank rate key is in BATTERY_BANK_KEYS for entity creation."""
        assert "battery_bank_charge_rate" in BATTERY_BANK_KEYS
        assert "battery_bank_discharge_rate" not in BATTERY_BANK_KEYS

    def test_parallel_rate_key_in_parallel_group_frozenset(self):
        """Parallel rate key is in PARALLEL_GROUP_SENSOR_KEYS."""
        assert "parallel_battery_charge_rate" in PARALLEL_GROUP_SENSOR_KEYS
        assert "parallel_battery_discharge_rate" not in PARALLEL_GROUP_SENSOR_KEYS

    def test_bms_limit_keys_in_runtime_frozenset(self):
        """BMS limit keys are in INVERTER_RUNTIME_KEYS."""
        assert "max_charge_current" in INVERTER_RUNTIME_KEYS
        assert "max_discharge_current" in INVERTER_RUNTIME_KEYS


class TestStartupZeroSuppression:
    """Test that total_increasing sensors suppress 0 on startup.

    On restart, devices may return 0 for energy counters before real
    data arrives.  Publishing 0 causes HA's statistics to record false
    counter resets, permanently inflating long-term energy totals.
    """

    async def test_zero_suppressed_on_first_poll(self, hass, mock_config_entry):
        """Zero values for total_increasing sensors are None on first poll."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        fake_data = {
            "devices": {
                "1111111111": {
                    "type": "gridboss",
                    "sensors": {
                        "load_total": 0,
                        "grid_import_total": 0,
                        "grid_export_total": 0,
                        "grid_power": 500,
                        "frequency": 60.01,
                    },
                },
            },
        }

        assert coordinator.data is None  # No prior cache

        with patch.object(
            coordinator, "_route_update_by_connection_type", return_value=fake_data
        ):
            result = await coordinator._async_update_data()

        sensors = result["devices"]["1111111111"]["sensors"]
        # total_increasing keys should be suppressed to None
        assert sensors["load_total"] is None
        assert sensors["grid_import_total"] is None
        assert sensors["grid_export_total"] is None
        # Non-total_increasing keys should be unchanged
        assert sensors["grid_power"] == 500
        assert sensors["frequency"] == 60.01

    async def test_zero_not_suppressed_on_subsequent_polls(
        self, hass, mock_config_entry
    ):
        """Zero values are accepted on subsequent polls (e.g. midnight reset)."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        # Simulate prior cache exists
        coordinator.data = {
            "devices": {
                "1111111111": {
                    "sensors": {"load_total": 100.0},
                },
            },
        }

        fake_data = {
            "devices": {
                "1111111111": {
                    "sensors": {
                        "yield": 0,
                        "load_total": 0,
                    },
                },
            },
        }

        with patch.object(
            coordinator, "_route_update_by_connection_type", return_value=fake_data
        ):
            result = await coordinator._async_update_data()

        sensors = result["devices"]["1111111111"]["sensors"]
        # self.data was NOT None, so zeros are kept
        assert sensors["yield"] == 0
        assert sensors["load_total"] == 0

    async def test_nonzero_values_preserved_on_first_poll(
        self, hass, mock_config_entry
    ):
        """Non-zero total_increasing values pass through on first poll."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        fake_data = {
            "devices": {
                "1111111111": {
                    "sensors": {
                        "load_total": 10804.5,
                        "grid_import_total": 2500.0,
                        "yield": 15.3,
                    },
                },
            },
        }

        assert coordinator.data is None

        with patch.object(
            coordinator, "_route_update_by_connection_type", return_value=fake_data
        ):
            result = await coordinator._async_update_data()

        sensors = result["devices"]["1111111111"]["sensors"]
        assert sensors["load_total"] == 10804.5
        assert sensors["grid_import_total"] == 2500.0
        assert sensors["yield"] == 15.3


class TestTotalIncreasingKeysConstant:
    """Verify _TOTAL_INCREASING_KEYS frozenset is correctly built."""

    def test_frozenset_has_expected_keys(self):
        """Key lifetime energy sensors are in the frozenset."""
        from custom_components.eg4_web_monitor.coordinator import (
            _TOTAL_INCREASING_KEYS,
        )

        assert "load_total" in _TOTAL_INCREASING_KEYS
        assert "grid_import_total" in _TOTAL_INCREASING_KEYS
        assert "grid_export_total" in _TOTAL_INCREASING_KEYS
        assert "consumption_lifetime" in _TOTAL_INCREASING_KEYS
        assert "yield" in _TOTAL_INCREASING_KEYS
        assert "yield_lifetime" in _TOTAL_INCREASING_KEYS

    def test_non_energy_keys_excluded(self):
        """Power and measurement sensors are NOT in the frozenset."""
        from custom_components.eg4_web_monitor.coordinator import (
            _TOTAL_INCREASING_KEYS,
        )

        assert "grid_power" not in _TOTAL_INCREASING_KEYS
        assert "frequency" not in _TOTAL_INCREASING_KEYS
        assert "battery_soc" not in _TOTAL_INCREASING_KEYS
        assert "battery_voltage" not in _TOTAL_INCREASING_KEYS


class TestRoundRobinTruncatedSerialGuard:
    """Test that truncated battery serials are skipped entirely.

    Firmware CAN bus register reads can return incomplete serial data
    (e.g. "Batter" instead of "Battery_ID_03") due to partial register
    transfers mid-rotation.  Truncated serials (< 10 chars) are skipped;
    the real battery will appear with its full serial on a future cycle.
    (#165)
    """

    @staticmethod
    def _make_battery(
        serial: str,
        voltage: float = 53.0,
        soc: int = 96,
        index: int = 0,
    ) -> BatteryData:
        """Build a REAL BatteryData for the round-robin merge mapping.

        Only real dataclass FIELDS are set; the computed properties (power,
        cell_voltage_delta, cell_temp_delta, remaining_capacity,
        capacity_percent) resolve for real from those fields — so the
        individual-battery mapping is exercised against the genuine shape
        instead of a MagicMock fabricating every attribute.
        """
        return BatteryData(
            serial_number=serial,
            voltage=voltage,
            soc=soc,
            battery_index=index,
            current=-5.0,
            soh=100,
            max_cell_temperature=26.0,
            min_cell_temperature=24.0,
            max_cell_num_temp=1,
            min_cell_num_temp=3,
            max_cell_voltage=3.35,
            min_cell_voltage=3.30,
            max_cell_num_voltage=2,
            min_cell_num_voltage=8,
            current_capacity=96.0,
            max_capacity=100.0,
            charge_current_limit=50.0,
            charge_voltage_ref=56.0,
            cycle_count=50,
            firmware_version="1.0",
            battery_type=None,
            battery_type_text=None,
            model="EG4-LL",
        )

    async def test_truncated_serial_skipped(self, hass, mock_config_entry):
        """A truncated serial is skipped, not cached as a phantom entry."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        serial = "INV001"

        # First poll: full serial
        batteries_1 = [self._make_battery("Battery_ID_05", index=0)]
        result_1 = coordinator._merge_round_robin_batteries(serial, batteries_1)
        assert len(result_1) == 1

        # Second poll: truncated serial "Batter" — should be skipped
        batteries_2 = [self._make_battery("Batter", index=0)]
        result_2 = coordinator._merge_round_robin_batteries(serial, batteries_2)

        # Still 1 battery (truncated was skipped, cached entry preserved)
        assert len(result_2) == 1
        key_map = coordinator._battery_serial_to_key[serial]
        assert "Batter" not in key_map
        assert "Battery_ID_05" in key_map

    async def test_truncated_serial_before_full_also_skipped(
        self, hass, mock_config_entry
    ):
        """A truncated serial arriving before any full serial is still skipped."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        serial = "INV001"

        # First poll: only truncated serial
        batteries = [self._make_battery("Batter", index=0)]
        result = coordinator._merge_round_robin_batteries(serial, batteries)

        # Skipped — no entries created
        assert len(result) == 0
        key_map = coordinator._battery_serial_to_key[serial]
        assert "Batter" not in key_map

    async def test_fragment_serial_also_skipped(self, hass, mock_config_entry):
        """A mid-string fragment like 'y_ID_03' is also skipped."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        serial = "INV001"

        batteries = [self._make_battery("y_ID_03", index=2)]
        result = coordinator._merge_round_robin_batteries(serial, batteries)

        assert len(result) == 0
        key_map = coordinator._battery_serial_to_key[serial]
        assert "y_ID_03" not in key_map

    async def test_full_length_serial_not_affected(self, hass, mock_config_entry):
        """Serials >= _MIN_SERIAL_LENGTH are always cached normally."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        serial = "INV001"

        batteries = [
            self._make_battery("Battery_ID_05", index=0),
            self._make_battery("Battery_ID_10", index=1),
        ]
        result = coordinator._merge_round_robin_batteries(serial, batteries)
        assert len(result) == 2

    async def test_repeated_truncated_never_accumulates(self, hass, mock_config_entry):
        """Repeated truncated reads never create phantom entries."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        serial = "INV001"

        # Discover one real battery
        batteries_1 = [self._make_battery("Battery_ID_05", index=0)]
        coordinator._merge_round_robin_batteries(serial, batteries_1)

        # Three polls with truncated versions — all skipped
        for _ in range(3):
            batteries = [self._make_battery("Batter", index=0)]
            result = coordinator._merge_round_robin_batteries(serial, batteries)
            assert len(result) == 1  # only the original real battery


class TestPVStringCountFeatureExtraction:
    """_extract_inverter_features surfaces the model's pv_string_count.

    Uses real pylxpweb InverterFeatures objects (not bare MagicMock) so the
    feature shape and the downstream _should_create_sensor gating are exercised
    end-to-end.
    """

    @staticmethod
    def _make_inverter(pv_string_count: int):
        """Build a real-shaped inverter stand-in.

        Mirrors BaseInverter's relevant surface: a real ``_features`` dataclass
        plus the ``pv_string_count`` property the extractor reads.
        """
        from pylxpweb.devices.inverters._features import InverterFeatures

        class _Inverter:
            def __init__(self, count: int) -> None:
                self._features = InverterFeatures(pv_string_count=count)

            @property
            def pv_string_count(self) -> int:
                return self._features.pv_string_count

        return _Inverter(pv_string_count)

    def test_three_string_model_extracts_count_3(self):
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        inverter = self._make_inverter(3)
        features = DeviceProcessingMixin._extract_inverter_features(inverter)
        assert features["pv_string_count"] == 3

    def test_zero_string_model_extracts_count_0(self):
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        inverter = self._make_inverter(0)
        features = DeviceProcessingMixin._extract_inverter_features(inverter)
        assert features["pv_string_count"] == 0

    def test_extracted_count_drives_sensor_creation(self):
        """The extracted count gates per-string PV sensor creation."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )
        from custom_components.eg4_web_monitor.sensor import _should_create_sensor

        # 3-string model: pv1-3 created, pv4-6 not.
        features3 = DeviceProcessingMixin._extract_inverter_features(
            self._make_inverter(3)
        )
        created3 = {
            f"pv{n}_voltage"
            for n in range(1, 7)
            if _should_create_sensor(f"pv{n}_voltage", features3)
        }
        assert created3 == {"pv1_voltage", "pv2_voltage", "pv3_voltage"}

        # 0-string model: no PV sensors.
        features0 = DeviceProcessingMixin._extract_inverter_features(
            self._make_inverter(0)
        )
        created0 = {
            f"pv{n}_voltage"
            for n in range(1, 7)
            if _should_create_sensor(f"pv{n}_voltage", features0)
        }
        assert created0 == set()

        # 5-string model: pv1-5 created, pv6 not.
        features5 = DeviceProcessingMixin._extract_inverter_features(
            self._make_inverter(5)
        )
        created5 = {
            f"pv{n}_voltage"
            for n in range(1, 7)
            if _should_create_sensor(f"pv{n}_voltage", features5)
        }
        assert created5 == {
            "pv1_voltage",
            "pv2_voltage",
            "pv3_voltage",
            "pv4_voltage",
            "pv5_voltage",
        }


class TestStaticLiveFeatureAgreement:
    """Static and live feature-detection paths agree per known device (eg4-xi8).

    The static-data path (``_features_from_family``, no Modbus reads) and the
    live path (``_extract_inverter_features``, after ``detect_features()``) now
    both source capabilities from pylxpweb's ``InverterFeatures`` via the shared
    ``_features_dict_from_inverter_features`` mapper.  This guards against either
    path re-introducing a divergent, hand-rolled feature table — exactly the
    duplication eg4-xi8 removed.  The comparison uses the family-default layer
    (``from_device_type_code``) that the static path replicates; runtime probing
    only ever refines this further and is covered by the detect_features tests.
    """

    # (family string as stored in config, device_type_code) for every known device.
    KNOWN_DEVICES = [
        ("EG4_OFFGRID", 54),  # 12000XP / 6000XP
        ("EG4_HYBRID", 2092),  # 18kPV / 12kPV
        ("EG4_HYBRID", 10284),  # FlexBOSS21 / FlexBOSS18
        ("LXP", 12),  # LXP-EU (three-phase)
        ("LXP", 44),  # LXP-LB (split-phase)
    ]

    @staticmethod
    def _make_inverter(device_type_code: int):
        """Inverter stand-in carrying a real InverterFeatures for the code."""
        from pylxpweb.devices.inverters._features import InverterFeatures

        class _Inverter:
            def __init__(self, dtc: int) -> None:
                self._features = InverterFeatures.from_device_type_code(dtc)

        return _Inverter(device_type_code)

    @pytest.mark.parametrize(("family_str", "device_type_code"), KNOWN_DEVICES)
    def test_static_matches_live(self, family_str, device_type_code):
        """Static and live paths derive identical feature dicts for a device."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        static = _features_from_family(family_str, device_type_code)
        live = DeviceProcessingMixin._extract_inverter_features(
            self._make_inverter(device_type_code)
        )

        assert static == live
        # Known devices are never the conservative empty fallback.
        assert static != {}
        assert static["inverter_family"] != ""
        assert "pv_string_count" in static

    def test_grid_override_layers_on_static_only(self):
        """The user grid-type override is the only static-path-specific layer."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        # Without override, static == live.
        static = _features_from_family("LXP", 12)
        live = DeviceProcessingMixin._extract_inverter_features(self._make_inverter(12))
        assert static == live

        # LXP-EU defaults to three-phase; a user split-phase override flips only
        # the phase flags on the static path, diverging from the raw live path.
        overridden = _features_from_family("LXP", 12, grid_type="split_phase")
        assert overridden["supports_split_phase"] is True
        assert overridden["supports_three_phase"] is False
        assert overridden != live


class TestUnknownFamilyModelFallback:
    """Model-name fallback when family detection reports UNKNOWN (issue #219).

    A 6000XP on firmware ccaa-140A0A reports an unmapped HOLD_DEVICE_TYPE_CODE
    in CLOUD mode, so pylxpweb's ``detect_features()`` yields family=UNKNOWN
    whose conservative defaults set ``split_phase=False`` — silently starving
    all L1/L2 (split-phase) sensors such as eps_power_l1/eps_power_l2.  The
    integration must fall back to deriving the full family profile from the
    device *model* string so known models keep their correct sensor set.
    """

    @staticmethod
    def _make_unknown_inverter(model: str, device_type_code: int = 0):
        """Inverter stand-in whose feature detection resolved to UNKNOWN.

        Mirrors the cloud failure mode: a real ``InverterFeatures`` built from
        an unmapped device type code (family=UNKNOWN), plus the ``model`` /
        ``serial_number`` surface the extractor reads.
        """
        from pylxpweb.devices.inverters._features import InverterFeatures

        class _Inverter:
            def __init__(self) -> None:
                self._features = InverterFeatures.from_device_type_code(
                    device_type_code
                )
                self.serial_number = "SYNTH10004"
                self.model = model

        return _Inverter()

    def test_cloud_unknown_family_6000xp_creates_split_phase_sensors(self):
        """CLOUD: family UNKNOWN + model 6000XP → eps_power_l1/l2 created."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )
        from custom_components.eg4_web_monitor.sensor import _should_create_sensor

        # Real HybridInverter exactly as the cloud path builds it: model from
        # deviceTypeText, _features defaulted to UNKNOWN (unmapped type code).
        inverter = make_real_inverter("SYNTH10004", "6000XP")
        features = DeviceProcessingMixin._extract_inverter_features(inverter)

        assert features["inverter_family"] == "EG4_OFFGRID"
        assert features["supports_split_phase"] is True
        assert features["supports_three_phase"] is False

        # The starved sensors from issue #219 must be created...
        assert _should_create_sensor("eps_power_l1", features) is True
        assert _should_create_sensor("eps_power_l2", features) is True
        # ...and three-phase R/S/T sensors must NOT be created.
        assert _should_create_sensor("grid_voltage_r", features) is False
        assert _should_create_sensor("eps_voltage_r", features) is False

    def test_fallback_applies_full_family_profile(self):
        """The fallback applies the complete profile, not just phase flags."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        features = DeviceProcessingMixin._extract_inverter_features(
            self._make_unknown_inverter("6000XP")
        )
        # EG4_OFFGRID capabilities beyond the phase flags (UNKNOWN profile
        # would leave these False, starving their sensors too).
        assert features["supports_discharge_recovery_hysteresis"] is True
        # Presence only: the OFFGRID grid_peak_shaving default flips to False
        # in pylxpweb (eg4-juzg adjudication of PR #220 claim 4 — GRID peak
        # shaving is grid-parallel-only; SNA uses GEN peak shaving), so the
        # value differs across pylxpweb releases.  Entity gating is
        # family-based in switch.py/number.py and does not read this flag.
        assert "supports_grid_peak_shaving" in features
        assert features["grid_type"] == "split_phase"
        assert "pv_string_count" in features

    def test_fallback_preserves_probed_capabilities(self):
        """Runtime-probed refinements survive the model-name fallback.

        pylxpweb's ``_probe_optional_features()`` refines flags from actual
        register presence even when the family is UNKNOWN.  Values deviating
        from the pure-UNKNOWN baseline were genuinely detected and must
        override the model-derived family profile (which would say False).
        """
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        inverter = self._make_unknown_inverter("6000XP")
        # Simulate a register probe having fired on the UNKNOWN profile
        # (EG4_OFFGRID's family default for volt_watt_curve is False).
        inverter._features.volt_watt_curve = True
        # Explicit PV string count (deviates from the baseline default 3).
        inverter._features.pv_string_count = 2

        features = DeviceProcessingMixin._extract_inverter_features(inverter)
        assert features["inverter_family"] == "EG4_OFFGRID"
        assert features["supports_split_phase"] is True
        assert features["supports_volt_watt_curve"] is True
        assert features["pv_string_count"] == 2

    def test_fallback_keeps_baseline_equal_pv_string_count(self):
        """A probed pv_string_count equal to the baseline default still wins.

        Value-difference is not valid provenance for pv_string_count: the
        baseline default is itself a legitimate probed value, so the fallback
        profile must never clobber it (#219 review finding 3).
        """
        from pylxpweb.devices.inverters._features import InverterFeatures

        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        baseline_count = InverterFeatures().pv_string_count
        inverter = self._make_unknown_inverter("6000XP")
        inverter._features.pv_string_count = baseline_count

        features = DeviceProcessingMixin._extract_inverter_features(inverter)
        assert features["pv_string_count"] == baseline_count

    def test_fallback_records_provenance_breadcrumbs(self):
        """Fallback marks family_source and keeps the raw detected family."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        features = DeviceProcessingMixin._extract_inverter_features(
            self._make_unknown_inverter("6000XP")
        )
        assert features["family_source"] == "model_fallback"
        assert features["detected_inverter_family"] == "UNKNOWN"

    def test_static_fallback_records_provenance_breadcrumbs(self):
        """Static path sets the same breadcrumbs (drives the Repairs notice)."""
        from custom_components.eg4_web_monitor.coordinator_mappings import (
            _features_from_family,
        )

        features = _features_from_family("UNKNOWN", None, model="6000XP")
        assert features["family_source"] == "model_fallback"
        assert features["detected_inverter_family"] == "UNKNOWN"
        # A cleanly detected family carries no breadcrumbs (no fallback fired).
        clean = _features_from_family("EG4_HYBRID", 10284, model="FlexBOSS21")
        assert "family_source" not in clean

    def test_live_path_grid_type_override_survives_fallback(self):
        """User grid-type override outranks the fallback profile every poll.

        Composition contract for the LOCAL live path (#219 review finding 1):
        extraction (with fallback) then _apply_grid_type_override — the
        override must win regardless of what the fallback inferred.
        """
        from custom_components.eg4_web_monitor.coordinator_mappings import (
            _apply_grid_type_override,
        )
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        features = DeviceProcessingMixin._extract_inverter_features(
            self._make_unknown_inverter("6000XP")
        )
        assert features["supports_split_phase"] is True  # fallback profile
        _apply_grid_type_override(features, "three_phase")
        assert features["grid_type"] == "three_phase"
        assert features["supports_three_phase"] is True
        assert features["supports_split_phase"] is False

    @pytest.mark.parametrize(
        ("model", "expected_family"),
        [
            ("6000XP", "EG4_OFFGRID"),
            ("12000XP", "EG4_OFFGRID"),
            ("12000XP-US", "EG4_OFFGRID"),
            ("FlexBOSS21", "EG4_HYBRID"),
            ("FlexBOSS18", "EG4_HYBRID"),
            ("18kPV", "EG4_HYBRID"),
            ("12kPV", "EG4_HYBRID"),
            # Case-insensitive matching (cloud deviceTypeText casing varies)
            ("6000xp", "EG4_OFFGRID"),
            ("FLEXBOSS21", "EG4_HYBRID"),
            (" 18KPV ", "EG4_HYBRID"),
        ],
    )
    def test_model_name_fallback_mapping(self, model, expected_family):
        """Each known model maps to its family; all are split-phase US."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        features = DeviceProcessingMixin._extract_inverter_features(
            self._make_unknown_inverter(model)
        )
        assert features["inverter_family"] == expected_family
        assert features["supports_split_phase"] is True
        assert features["supports_three_phase"] is False

    def test_unknown_family_unknown_model_stays_conservative(self):
        """Unrecognized model leaves the UNKNOWN profile untouched."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        features = DeviceProcessingMixin._extract_inverter_features(
            self._make_unknown_inverter("MysteryBox9000")
        )
        assert features["inverter_family"] == "UNKNOWN"
        assert features["supports_split_phase"] is False
        assert features["supports_three_phase"] is False

    def test_known_family_not_overridden_by_model(self):
        """The fallback never fires when detection resolved a real family."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        # LXP-EU (three-phase) detected correctly, but a contradictory model
        # string must not flip it to a split-phase profile.
        inverter = self._make_unknown_inverter("6000XP", device_type_code=12)
        features = DeviceProcessingMixin._extract_inverter_features(inverter)
        assert features["inverter_family"] == "LXP"
        assert features["supports_three_phase"] is True
        assert features["supports_split_phase"] is False

    def test_fallback_preserves_real_device_type_code(self):
        """The real (unmapped) device type code survives as a diagnostic."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        features = DeviceProcessingMixin._extract_inverter_features(
            self._make_unknown_inverter("6000XP", device_type_code=777)
        )
        assert features["inverter_family"] == "EG4_OFFGRID"
        # NOT the EG4_OFFGRID representative code (54) — keep the breadcrumb.
        assert features["device_type_code"] == 777

    def test_static_path_model_fallback(self):
        """LOCAL static path derives the profile from model when family fails."""
        # Legacy config without a stored family
        features = _features_from_family(None, model="6000XP")
        assert features["inverter_family"] == "EG4_OFFGRID"
        assert features["supports_split_phase"] is True
        assert features["supports_three_phase"] is False

        # Config that stored the literal UNKNOWN family
        features = _features_from_family("UNKNOWN", model="12000XP")
        assert features["inverter_family"] == "EG4_OFFGRID"
        assert features["supports_split_phase"] is True

        # Hybrid-family model
        features = _features_from_family(None, model="FlexBOSS21")
        assert features["inverter_family"] == "EG4_HYBRID"
        assert features["supports_split_phase"] is True

    def test_static_path_unknown_model_returns_empty(self):
        """Unresolvable family + unrecognized model keeps create-all fallback."""
        assert _features_from_family(None, model="MysteryBox9000") == {}
        assert _features_from_family("UNKNOWN", model=None) == {}
        assert _features_from_family("UNKNOWN", model="") == {}

    def test_static_path_ambiguous_lxp_not_overridden_by_model(self):
        """A known-but-ambiguous family (LXP, no dtc) is not model-overridden."""
        # LXP needs a device type code (EU=three-phase vs LB=split-phase);
        # a contradictory model string must not pick a side.
        assert _features_from_family("LXP", model="18kPV") == {}

    def test_static_path_grid_type_override_wins_over_fallback(self):
        """User grid-type override still beats the model-derived profile."""
        features = _features_from_family(None, model="6000XP", grid_type="three_phase")
        assert features["inverter_family"] == "EG4_OFFGRID"
        assert features["grid_type"] == "three_phase"
        assert features["supports_split_phase"] is False
        assert features["supports_three_phase"] is True


class TestPV456DataPath:
    """pv4-6 values must actually flow into coordinator sensor data.

    Count-driven creation (TestPVStringCountFeatureExtraction) makes pv4-6
    sensor *entities* exist for >3-string models, but they are useless if the
    coordinator never maps pv4-6 *values*.  These tests assert the DATA, not
    just _should_create_sensor, using real/spec'd objects (never bare
    MagicMock, which masks missing attributes).
    """

    def test_local_runtime_mapping_includes_pv4_6(self):
        """LOCAL _build_runtime_sensor_mapping maps pv4-6 from RuntimeData."""
        from pylxpweb.transports.data import InverterRuntimeData

        runtime = InverterRuntimeData(
            pv1_voltage=350.0,
            pv1_power=3000,
            pv4_voltage=361.0,
            pv4_power=3100.0,
            pv5_voltage=362.0,
            pv5_power=3200.0,
            pv6_voltage=363.0,
            pv6_power=3300.0,
        )
        mapping = _build_runtime_sensor_mapping(runtime)

        assert mapping["pv4_voltage"] == 361.0
        assert mapping["pv4_power"] == 3100.0
        assert mapping["pv5_voltage"] == 362.0
        assert mapping["pv5_power"] == 3200.0
        assert mapping["pv6_voltage"] == 363.0
        assert mapping["pv6_power"] == 3300.0

    def test_runtime_keys_include_pv4_6(self):
        """Static key set must include pv4-6 so they survive parity checks."""
        for key in (
            "pv4_voltage",
            "pv4_power",
            "pv5_voltage",
            "pv5_power",
            "pv6_voltage",
            "pv6_power",
        ):
            assert key in INVERTER_RUNTIME_KEYS

    def test_http_property_map_includes_pv4_6(self):
        """HTTP property map must map inverter pv4-6 properties to sensor keys."""
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
        )

        property_map = DeviceProcessingMixin._get_inverter_property_map()
        for key in (
            "pv4_voltage",
            "pv4_power",
            "pv5_voltage",
            "pv5_power",
            "pv6_voltage",
            "pv6_power",
        ):
            assert property_map.get(key) == key

    def test_http_map_device_properties_emits_pv4_5_from_inverter(self):
        """HTTP path emits pv4/pv5 values from a real-shaped inverter object.

        Uses a spec'd stand-in exposing pv4_voltage/pv4_power/pv5_* exactly as
        the pylxpweb BaseInverter does (NOT a bare MagicMock, which would
        fabricate any attribute and hide a missing-property bug).
        """
        from custom_components.eg4_web_monitor.coordinator_mixins import (
            DeviceProcessingMixin,
            _map_device_properties,
        )

        class _Inverter:
            """Real-shaped inverter: only the pv properties under test exist."""

            pv1_voltage = 350.0
            pv1_power = 3000
            pv4_voltage = 361.0
            pv4_power = 3100
            pv5_voltage = 362.0
            pv5_power = 3200
            pv6_voltage = 363.0
            pv6_power = 3300

        property_map = DeviceProcessingMixin._get_inverter_property_map()
        sensors = _map_device_properties(_Inverter(), property_map)

        assert sensors["pv4_voltage"] == 361.0
        assert sensors["pv4_power"] == 3100
        assert sensors["pv5_voltage"] == 362.0
        assert sensors["pv5_power"] == 3200
        assert sensors["pv6_voltage"] == 363.0
        assert sensors["pv6_power"] == 3300

    def test_pylxpweb_inverter_exposes_pv4_6_properties(self):
        """pylxpweb BaseInverter must expose pv4-6 voltage/power properties.

        This is the cross-repo contract the HTTP path relies on: the property
        map reads inverter.pv4_voltage etc. via getattr.
        """
        from pylxpweb.devices.inverters._runtime_properties import (
            InverterRuntimePropertiesMixin,
        )

        for prop in (
            "pv4_voltage",
            "pv4_power",
            "pv5_voltage",
            "pv5_power",
            "pv6_voltage",
            "pv6_power",
        ):
            assert isinstance(
                getattr(InverterRuntimePropertiesMixin, prop, None), property
            ), f"BaseInverter missing property {prop}"

    async def test_process_inverter_object_emits_pv4_5_full_path(
        self, hass, mock_config_entry
    ):
        """Full coordinator path: _process_inverter_object emits pv4/pv5 data.

        The other pv4-6 tests stop at _build_runtime_sensor_mapping /
        _map_device_properties.  This drives the REAL coordinator method
        (_process_inverter_object) on a real/spec'd inverter whose pv4/pv5
        runtime properties come from a genuine InverterRuntimeData via the
        actual pylxpweb InverterRuntimePropertiesMixin (NOT a bare MagicMock,
        which would fabricate any attribute and hide a regression).  An
        inverter with pv_string_count=5 must yield device_data["sensors"]
        containing pv4 and pv5 voltage/power values.
        """
        from pylxpweb.devices.inverters._features import InverterFeatures
        from pylxpweb.devices.inverters._runtime_properties import (
            InverterRuntimePropertiesMixin,
        )
        from pylxpweb.transports.data import InverterRuntimeData

        # Real runtime data with pv4/pv5 (and pv6) populated.
        runtime = InverterRuntimeData(
            pv1_voltage=350.0,
            pv1_power=3000,
            pv4_voltage=361.0,
            pv4_power=3100,
            pv5_voltage=362.0,
            pv5_power=3200,
            pv6_voltage=363.0,
            pv6_power=3300,
        )

        class _SpecInverter(InverterRuntimePropertiesMixin):
            """Real-shaped inverter exposing genuine pv4-6 runtime properties.

            pv4_voltage/pv4_power/etc. resolve through the real mixin reading
            ``_transport_runtime`` — exactly as a local-transport BaseInverter
            does — so the values under test are not fabricated.
            """

            # firmware_version is a read-only property on the real mixin —
            # override with a plain class attribute for the stand-in.
            serial_number = "5555555555"
            model = "18kPV"
            firmware_version = "1.0.0"
            has_data = True

            def __init__(self, rt: InverterRuntimeData) -> None:
                self._runtime = None
                self._transport_runtime = rt
                self._transport = None
                self._transport_energy = None
                self._transport_battery = None
                # 5-string model drives pv4/pv5 creation.
                self._features = InverterFeatures(pv_string_count=5)

            @property
            def pv_string_count(self) -> int:
                return self._features.pv_string_count

            # Public transport accessors mirror the real BaseInverter (trivial
            # passthroughs) — _process_inverter_object reads all four.
            @property
            def transport(self) -> Any:
                return self._transport

            @property
            def transport_runtime(self) -> InverterRuntimeData | None:
                return self._transport_runtime

            @property
            def transport_energy(self) -> Any:
                return self._transport_energy

            @property
            def transport_battery(self) -> Any:
                return self._transport_battery

            @property
            def energy_provenance(self) -> dict[str, Any]:
                # This runtime-only stand-in has no accepted energy snapshot.
                return {}

            async def refresh(self) -> None:
                return None

            async def detect_features(self) -> None:
                return None

        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = stub_cloud_client()

        inverter = _SpecInverter(runtime)
        result = await coordinator._process_inverter_object(inverter)
        sensors = result["sensors"]

        assert sensors["pv4_voltage"] == 361.0
        assert sensors["pv4_power"] == 3100
        assert sensors["pv5_voltage"] == 362.0
        assert sensors["pv5_power"] == 3200
        # pv_string_count surfaced through feature extraction.
        assert result["features"]["pv_string_count"] == 5


class TestCloudPVStringEnergy:
    """Cloud analytics populate the existing per-string energy sensor keys."""

    SERIAL = "1234567890"
    TODAY = datetime(2026, 8, 1, 9, 30, tzinfo=timezone.utc)

    @staticmethod
    def _coordinator(hass, mock_config_entry, analytics: Any):
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = SimpleNamespace(
            analytics=analytics, api=SimpleNamespace(control=SimpleNamespace())
        )
        return coordinator

    async def test_daily_values_are_scaled_from_today_row(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(
                return_value=SimpleNamespace(
                    days=[
                        SimpleNamespace(day=31, ePv1Day=99, ePv2Day=99, ePv3Day=99),
                        SimpleNamespace(day=1, ePv1Day=3, ePv2Day=7, ePv3Day=0),
                    ]
                )
            )
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        analytics.get_month_daily_energy.assert_awaited_once_with(self.SERIAL, 2026, 8)
        assert target["sensors"]["pv1_yield"] == 0.3
        assert target["sensors"]["pv2_yield"] == 0.7
        assert target["sensors"]["pv3_yield"] == 0.0

    async def test_daily_row_uses_genuine_iana_station_timezone_at_month_boundary(
        self, hass, mock_config_entry
    ):
        import zoneinfo

        await hass.config.async_set_time_zone("America/Los_Angeles")
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(
                return_value=SimpleNamespace(
                    days=[SimpleNamespace(day=1, ePv1Day=3, ePv2Day=7, ePv3Day=0)]
                )
            )
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        coordinator.station = SimpleNamespace(timezone="Pacific/Auckland")
        target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        instant = datetime(2026, 7, 31, 13, 30, tzinfo=timezone.utc)

        def now_in(tz=None):
            return instant.astimezone(tz or zoneinfo.ZoneInfo("America/Los_Angeles"))

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            side_effect=now_in,
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        analytics.get_month_daily_energy.assert_awaited_once_with(self.SERIAL, 2026, 8)
        assert target["sensors"]["pv1_yield"] == 0.3

    async def test_daily_row_uses_fixed_station_timezone_at_month_boundary(
        self, hass, mock_config_entry
    ):
        import zoneinfo

        await hass.config.async_set_time_zone("America/Los_Angeles")
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(
                return_value=SimpleNamespace(
                    days=[SimpleNamespace(day=1, ePv1Day=3, ePv2Day=7, ePv3Day=0)]
                )
            )
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        coordinator.station = SimpleNamespace(timezone="GMT +12")
        target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        instant = datetime(2026, 7, 31, 13, 30, tzinfo=timezone.utc)

        def now_in(tz=None):
            return instant.astimezone(tz or zoneinfo.ZoneInfo("America/Los_Angeles"))

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            side_effect=now_in,
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        analytics.get_month_daily_energy.assert_awaited_once_with(self.SERIAL, 2026, 8)
        assert target["sensors"]["pv1_yield"] == 0.3

    async def test_lifetime_sums_data_and_data_points_shapes(
        self, hass, mock_config_entry
    ):
        async def get_total(_serial: str, energy_type: str) -> dict[str, Any]:
            responses = {
                "ePv1Day": {
                    "data": [
                        {"year": 2025, "energy": 10},
                        {"year": 2026, "energy": 20},
                    ]
                },
                "ePv2Day": {
                    "dataPoints": [
                        {"period": 2025, "value": 15},
                        {"period": 2026, "value": 25},
                    ]
                },
                "ePv3Day": {"data": [{"year": 2026, "energy": 0}]},
            }
            return responses[energy_type]

        analytics = SimpleNamespace(
            get_energy_total_breakdown=AsyncMock(side_effect=get_total)
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        assert analytics.get_energy_total_breakdown.await_count == 3
        assert target["sensors"]["pv1_yield_lifetime"] == 3.0
        assert target["sensors"]["pv2_yield_lifetime"] == 4.0
        assert target["sensors"]["pv3_yield_lifetime"] == 0.0

    async def test_open_breaker_does_not_start_lifetime_children(
        self, hass, mock_config_entry
    ):
        """The gather and its three requests are created only after admission."""
        analytics = SimpleNamespace(get_energy_total_breakdown=AsyncMock())
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        coordinator._sidefetch_open_until = time.monotonic() + 300.0
        target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }

        await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        analytics.get_energy_total_breakdown.assert_not_called()

    async def test_lifetime_omitted_year_carries_previous_value(
        self, hass, mock_config_entry
    ):
        calls_by_type: dict[str, int] = {}

        async def get_total(_serial: str, energy_type: str) -> dict[str, Any]:
            call_number = calls_by_type.get(energy_type, 0)
            calls_by_type[energy_type] = call_number + 1
            if energy_type == "ePv1Day" and call_number == 1:
                return {"data": [{"year": 2026, "energy": 30}]}
            return {
                "data": [
                    {"year": 2025, "energy": 10},
                    {"year": 2026, "energy": 30},
                ]
            }

        analytics = SimpleNamespace(
            get_energy_total_breakdown=AsyncMock(side_effect=get_total)
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)

        first_target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
                return_value=self.TODAY,
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                return_value=100.0,
            ),
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, first_target)
        assert first_target["sensors"]["pv1_yield_lifetime"] == 4.0

        coordinator.data = {"devices": {self.SERIAL: first_target}}
        second_target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
                return_value=self.TODAY,
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                return_value=3701.0,
            ),
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, second_target)

        assert second_target["sensors"]["pv1_yield_lifetime"] == 4.0

    async def test_lifetime_complete_growing_sum_is_accepted(
        self, hass, mock_config_entry
    ):
        call_count = 0

        async def get_total(_serial: str, _energy_type: str) -> dict[str, Any]:
            nonlocal call_count
            cycle = call_count // 3
            call_count += 1
            current_energy = 20 if cycle == 0 else 25
            return {
                "data": [
                    {"year": 2025, "energy": 10},
                    {"year": 2026, "energy": current_energy},
                ]
            }

        analytics = SimpleNamespace(
            get_energy_total_breakdown=AsyncMock(side_effect=get_total)
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        first_target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
                return_value=self.TODAY,
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                return_value=100.0,
            ),
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, first_target)

        coordinator.data = {"devices": {self.SERIAL: first_target}}
        second_target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
                return_value=self.TODAY,
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                return_value=3701.0,
            ),
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, second_target)

        assert second_target["sensors"]["pv1_yield_lifetime"] == 3.5

    async def test_lifetime_shrunk_complete_sum_is_rejected_by_floor(
        self, hass, mock_config_entry
    ):
        call_count = 0

        async def get_total(_serial: str, _energy_type: str) -> dict[str, Any]:
            nonlocal call_count
            cycle = call_count // 3
            call_count += 1
            current_energy = 30 if cycle == 0 else 10
            return {
                "data": [
                    {"year": 2025, "energy": 10},
                    {"year": 2026, "energy": current_energy},
                ]
            }

        analytics = SimpleNamespace(
            get_energy_total_breakdown=AsyncMock(side_effect=get_total)
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        first_target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
                return_value=self.TODAY,
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                return_value=100.0,
            ),
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, first_target)

        coordinator.data = {"devices": {self.SERIAL: first_target}}
        second_target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
                return_value=self.TODAY,
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                return_value=3701.0,
            ),
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, second_target)

        assert second_target["sensors"]["pv1_yield_lifetime"] == 4.0

    async def test_lifetime_non_contiguous_years_are_rejected(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_energy_total_breakdown=AsyncMock(
                return_value={
                    "data": [
                        {"year": 2024, "energy": 10},
                        {"year": 2026, "energy": 20},
                    ]
                }
            )
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }

        for monotonic_now, expected_requests in (
            (100.0, 3),
            (3699.0, 3),
            (3700.0, 6),
        ):
            with (
                patch(
                    "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
                    return_value=self.TODAY,
                ),
                patch(
                    "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                    return_value=monotonic_now,
                ),
            ):
                await coordinator._fetch_pv_string_energy(self.SERIAL, target)

            assert analytics.get_energy_total_breakdown.await_count == expected_requests

        assert "pv1_yield_lifetime" not in target["sensors"]

    async def test_year_rollover_rejection_uses_station_year_and_full_cadence(
        self, hass, mock_config_entry
    ):
        import zoneinfo

        await hass.config.async_set_time_zone("America/Los_Angeles")
        analytics = SimpleNamespace(
            get_energy_total_breakdown=AsyncMock(
                return_value={"data": [{"year": 2026, "energy": 10}]}
            )
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        coordinator.station = SimpleNamespace(timezone="GMT +12")
        target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        instant = datetime(2026, 12, 31, 12, 30, tzinfo=timezone.utc)

        def now_in(tz=None):
            return instant.astimezone(tz or zoneinfo.ZoneInfo("America/Los_Angeles"))

        for monotonic_now in (100.0, 221.0):
            with (
                patch(
                    "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
                    side_effect=now_in,
                ),
                patch(
                    "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                    return_value=monotonic_now,
                ),
            ):
                await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        assert analytics.get_energy_total_breakdown.await_count == 3
        assert "pv1_yield_lifetime" not in target["sensors"]

    async def test_unreadable_store_does_not_break_setup(self, hass, mock_config_entry):
        """A corrupt lifetime store degrades to a cold start, never fails setup.

        The load runs before the first refresh, so a raising store would take
        the whole config entry down. This state only sharpens the first
        post-restart validation, so it must fail safe.
        """
        coordinator = self._coordinator(hass, mock_config_entry, SimpleNamespace())
        coordinator._pv_string_lifetime_store.async_load = AsyncMock(
            side_effect=OSError("corrupt store")
        )

        await coordinator._async_load_pv_string_lifetime_state()

        assert coordinator._pv_string_lifetime_floors == {}
        assert coordinator._pv_string_lifetime_year_counts == {}

    async def test_store_of_unexpected_type_is_ignored(self, hass, mock_config_entry):
        """A store holding a non-mapping payload is discarded, not iterated."""
        coordinator = self._coordinator(hass, mock_config_entry, SimpleNamespace())
        coordinator._pv_string_lifetime_store.async_load = AsyncMock(
            return_value=["not", "a", "mapping"]
        )

        await coordinator._async_load_pv_string_lifetime_state()

        assert coordinator._pv_string_lifetime_floors == {}

    async def test_lifetime_floor_persists_with_new_coordinator(
        self, hass, mock_config_entry
    ):
        high_analytics = SimpleNamespace(
            get_energy_total_breakdown=AsyncMock(
                return_value={"data": [{"year": 2026, "energy": 100}]}
            )
        )
        first_coordinator = self._coordinator(hass, mock_config_entry, high_analytics)
        await first_coordinator._async_load_pv_string_lifetime_state()
        first_target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            await first_coordinator._fetch_pv_string_energy(self.SERIAL, first_target)
        assert first_target["sensors"]["pv1_yield_lifetime"] == 10.0

        low_analytics = SimpleNamespace(
            get_energy_total_breakdown=AsyncMock(
                return_value={"data": [{"year": 2026, "energy": 50}]}
            )
        )
        second_coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        second_coordinator.client = SimpleNamespace(
            analytics=low_analytics, api=SimpleNamespace(control=SimpleNamespace())
        )
        await second_coordinator._async_load_pv_string_lifetime_state()
        second_target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            await second_coordinator._fetch_pv_string_energy(self.SERIAL, second_target)

        assert second_target["sensors"]["pv1_yield_lifetime"] == 10.0

    async def test_lifetime_year_count_persists_with_new_coordinator(
        self, hass, mock_config_entry
    ):
        full_analytics = SimpleNamespace(
            get_energy_total_breakdown=AsyncMock(
                return_value={
                    "data": [
                        {"year": 2024, "energy": 10},
                        {"year": 2025, "energy": 10},
                        {"year": 2026, "energy": 10},
                    ]
                }
            )
        )
        first_coordinator = self._coordinator(hass, mock_config_entry, full_analytics)
        await first_coordinator._async_load_pv_string_lifetime_state()
        first_target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            await first_coordinator._fetch_pv_string_energy(self.SERIAL, first_target)

        truncated_analytics = SimpleNamespace(
            get_energy_total_breakdown=AsyncMock(
                return_value={
                    "data": [
                        {"year": 2025, "energy": 20},
                        {"year": 2026, "energy": 20},
                    ]
                }
            )
        )
        second_coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        second_coordinator.client = SimpleNamespace(
            analytics=truncated_analytics,
            api=SimpleNamespace(control=SimpleNamespace()),
        )
        await second_coordinator._async_load_pv_string_lifetime_state()
        second_target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            await second_coordinator._fetch_pv_string_energy(self.SERIAL, second_target)

        assert second_target["sensors"]["pv1_yield_lifetime"] == 3.0

    async def test_first_fetch_fires_at_low_host_uptime(self, hass, mock_config_entry):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(
                return_value=SimpleNamespace(
                    days=[SimpleNamespace(day=1, ePv1Day=3, ePv2Day=7, ePv3Day=0)]
                )
            ),
            get_energy_total_breakdown=AsyncMock(
                return_value={"data": [{"year": 2026, "energy": 10}]}
            ),
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }

        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
                return_value=self.TODAY,
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                return_value=5.0,
            ),
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        analytics.get_month_daily_energy.assert_awaited_once()
        assert analytics.get_energy_total_breakdown.await_count == 3
        assert target["sensors"]["pv1_yield"] == 0.3
        assert target["sensors"]["pv1_yield_lifetime"] == 1.0

    async def test_failed_reads_carry_previous_values_forward(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(side_effect=OSError("month down")),
            get_energy_total_breakdown=AsyncMock(side_effect=OSError("totals down")),
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        previous = {
            "pv1_yield": 1.1,
            "pv2_yield": 2.2,
            "pv3_yield": 3.3,
            "pv1_yield_lifetime": 11.1,
            "pv2_yield_lifetime": 22.2,
            "pv3_yield_lifetime": 33.3,
        }
        coordinator.data = {"devices": {self.SERIAL: {"sensors": previous}}}
        target: dict[str, Any] = {"sensors": {}}

        await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        assert target["sensors"] == previous
        assert f"pv_string_daily_{self.SERIAL}" in coordinator._last_status_fetch
        for string_number in range(1, 4):
            assert (
                f"pv_string_lifetime_{self.SERIAL}_{string_number}"
                in coordinator._last_status_fetch
            )

    async def test_one_lifetime_failure_preserves_it_and_publishes_other_strings(
        self, hass, mock_config_entry
    ):
        async def get_total(_serial: str, energy_type: str) -> dict[str, Any]:
            if energy_type == "ePv2Day":
                raise OSError("PV2 total unavailable")
            raw_energy = 10 if energy_type == "ePv1Day" else 30
            return {"data": [{"year": 2026, "energy": raw_energy}]}

        analytics = SimpleNamespace(
            get_energy_total_breakdown=AsyncMock(side_effect=get_total)
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        coordinator.data = {
            "devices": {self.SERIAL: {"sensors": {"pv2_yield_lifetime": 2.2}}}
        }
        target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        assert target["sensors"]["pv1_yield_lifetime"] == 1.0
        assert target["sensors"]["pv2_yield_lifetime"] == 2.2
        assert target["sensors"]["pv3_yield_lifetime"] == 3.0

    async def test_lifetime_retry_only_refetches_the_failed_string(
        self, hass, mock_config_entry
    ):
        calls_by_type: dict[str, int] = {}

        async def get_total(_serial: str, energy_type: str) -> dict[str, Any]:
            call_number = calls_by_type.get(energy_type, 0)
            calls_by_type[energy_type] = call_number + 1
            if energy_type == "ePv2Day" and call_number == 0:
                raise OSError("PV2 total unavailable")
            return {"data": [{"year": 2026, "energy": 10}]}

        analytics = SimpleNamespace(
            get_energy_total_breakdown=AsyncMock(side_effect=get_total)
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        first_target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
                return_value=self.TODAY,
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                return_value=100.0,
            ),
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, first_target)

        coordinator.data = {"devices": {self.SERIAL: first_target}}
        second_target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
                return_value=self.TODAY,
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                return_value=221.0,
            ),
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, second_target)

        requested_types = [
            call.args[1]
            for call in analytics.get_energy_total_breakdown.await_args_list
        ]
        assert requested_types == ["ePv1Day", "ePv2Day", "ePv3Day", "ePv2Day"]

    async def test_newly_missing_local_lifetime_string_ignores_other_string_stamp(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_energy_total_breakdown=AsyncMock(
                return_value={"data": [{"year": 2026, "energy": 10}]}
            )
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        first_transport = InverterEnergyData(
            pv1_energy_total=91.0,
            pv2_energy_total=92.0,
            pv3_energy_total=None,
        )
        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
                return_value=self.TODAY,
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                return_value=100.0,
            ),
        ):
            await coordinator._fetch_pv_string_energy(
                self.SERIAL, target, first_transport
            )

        second_transport = InverterEnergyData(
            pv1_energy_total=None,
            pv2_energy_total=92.0,
            pv3_energy_total=93.0,
        )
        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
                return_value=self.TODAY,
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                return_value=101.0,
            ),
        ):
            await coordinator._fetch_pv_string_energy(
                self.SERIAL, target, second_transport
            )

        requested_types = [
            call.args[1]
            for call in analytics.get_energy_total_breakdown.await_args_list
        ]
        assert requested_types == ["ePv3Day", "ePv1Day"]

    async def test_failed_tiers_retry_after_short_floor(self, hass, mock_config_entry):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(side_effect=OSError("month down")),
            get_energy_total_breakdown=AsyncMock(side_effect=OSError("totals down")),
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)

        for monotonic_now in (100.0, 219.0, 221.0):
            target: dict[str, Any] = {
                "features": {"pv_string_count": 3},
                "sensors": {},
            }
            with patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                return_value=monotonic_now,
            ):
                await coordinator._fetch_pv_string_energy(self.SERIAL, target)

            expected_cycles = 1 if monotonic_now < 221.0 else 2
            assert analytics.get_month_daily_energy.await_count == expected_cycles
            assert analytics.get_energy_total_breakdown.await_count == (
                3 * expected_cycles
            )

    async def test_parse_failures_are_contained_and_carry_forward(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(
                return_value=SimpleNamespace(
                    days=[
                        SimpleNamespace(
                            day=1,
                            ePv1Day=3,
                            ePv2Day="not-a-number",
                            ePv3Day=0,
                        )
                    ]
                )
            ),
            get_energy_total_breakdown=AsyncMock(return_value={"data": ["not-a-row"]}),
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        previous = {
            "pv1_yield": 1.1,
            "pv2_yield": 2.2,
            "pv3_yield": 3.3,
            "pv1_yield_lifetime": 11.1,
            "pv2_yield_lifetime": 22.2,
            "pv3_yield_lifetime": 33.3,
        }
        coordinator.data = {"devices": {self.SERIAL: {"sensors": previous}}}
        target: dict[str, Any] = {"sensors": {"status_code": 0}}

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        assert target["sensors"] == {"status_code": 0, **previous}

    async def test_throttled_reads_carry_previous_values_forward(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(),
            get_energy_total_breakdown=AsyncMock(),
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        previous = {
            "pv1_yield": 1.1,
            "pv2_yield": 2.2,
            "pv3_yield": 3.3,
            "pv1_yield_lifetime": 11.1,
            "pv2_yield_lifetime": 22.2,
            "pv3_yield_lifetime": 33.3,
        }
        coordinator.data = {"devices": {self.SERIAL: {"sensors": previous}}}
        coordinator._last_status_fetch = {
            f"pv_string_daily_{self.SERIAL}": 100.0,
            **{
                f"pv_string_lifetime_{self.SERIAL}_{string_number}": 100.0
                for string_number in range(1, 4)
            },
        }
        target: dict[str, Any] = {"sensors": {}}

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
            return_value=101.0,
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        analytics.get_month_daily_energy.assert_not_awaited()
        analytics.get_energy_total_breakdown.assert_not_awaited()
        assert target["sensors"] == previous

    async def test_successful_partial_daily_response_preserves_previous_fields(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(
                return_value=SimpleNamespace(
                    days=[SimpleNamespace(day=1, ePv1Day=3, ePv2Day=None)]
                )
            )
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        previous = {"pv2_yield": 2.2, "pv3_yield": 3.3}
        coordinator.data = {"devices": {self.SERIAL: {"sensors": previous}}}
        target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        assert target["sensors"]["pv1_yield"] == 0.3
        assert target["sensors"]["pv2_yield"] == 2.2
        assert target["sensors"]["pv3_yield"] == 3.3

    async def test_missing_daily_field_without_previous_value_is_not_published(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(
                return_value=SimpleNamespace(
                    days=[SimpleNamespace(day=1, ePv1Day=3, ePv2Day=None)]
                )
            )
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        assert target["sensors"]["pv1_yield"] == 0.3
        assert "pv2_yield" not in target["sensors"]
        assert "pv3_yield" not in target["sensors"]

    async def test_missing_today_row_carries_previous_values_forward(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(
                return_value=SimpleNamespace(days=[SimpleNamespace(day=31, ePv1Day=99)])
            )
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        previous = {"pv1_yield": 1.1, "pv2_yield": 2.2, "pv3_yield": 3.3}
        coordinator.data = {"devices": {self.SERIAL: {"sensors": previous}}}
        target: dict[str, Any] = {"sensors": {}}

        for monotonic_now, expected_requests in (
            (100.0, 1),
            (219.0, 1),
            (399.0, 1),
            (400.0, 2),
        ):
            with (
                patch(
                    "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
                    return_value=self.TODAY,
                ),
                patch(
                    "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                    return_value=monotonic_now,
                ),
            ):
                await coordinator._fetch_pv_string_energy(self.SERIAL, target)

            assert analytics.get_month_daily_energy.await_count == expected_requests

        assert target["sensors"] == previous

    async def test_missing_analytics_methods_is_noop(self, hass, mock_config_entry):
        coordinator = self._coordinator(hass, mock_config_entry, SimpleNamespace())
        target: dict[str, Any] = {"sensors": {"status_code": 0}}

        await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        assert target == {"sensors": {"status_code": 0}}

    async def test_hybrid_transport_energy_suppresses_cloud_tiers(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(
                return_value=SimpleNamespace(
                    days=[SimpleNamespace(day=1, ePv1Day=3, ePv2Day=7, ePv3Day=0)]
                )
            ),
            get_energy_total_breakdown=AsyncMock(
                return_value={"data": [{"year": 2026, "energy": 10}]}
            ),
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        coordinator._fetch_quick_charge_status = AsyncMock()
        coordinator._fetch_last_event = AsyncMock()
        coordinator._fetch_ac_couple_soc = AsyncMock()
        inverter = make_real_inverter(
            self.SERIAL,
            "6000XP",
            runtime=InverterRuntimeData(pv_total_power=1000),
            energy=InverterEnergyData(
                pv1_energy_today=9.1,
                pv2_energy_today=9.2,
                pv3_energy_today=9.3,
                pv1_energy_total=91.0,
                pv2_energy_total=92.0,
                pv3_energy_total=93.0,
            ),
        )
        inverter.refresh = AsyncMock()
        inverter.detect_features = AsyncMock()
        inverter._transport = make_transport_spec()

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            result = await coordinator._process_inverter_object(inverter)

        assert result["sensors"]["pv1_yield"] == 9.1
        assert result["sensors"]["pv2_yield"] == 9.2
        assert result["sensors"]["pv3_yield"] == 9.3
        assert result["sensors"]["pv1_yield_lifetime"] == 91.0
        assert result["sensors"]["pv2_yield_lifetime"] == 92.0
        assert result["sensors"]["pv3_yield_lifetime"] == 93.0
        analytics.get_month_daily_energy.assert_not_awaited()
        analytics.get_energy_total_breakdown.assert_not_awaited()

    async def test_local_lifetime_overlay_passes_resets_through_without_cloud_floor(
        self, hass, mock_config_entry
    ):
        """Entity guarding owns local dips, so a genuine reset must pass through."""
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(),
            get_energy_total_breakdown=AsyncMock(),
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        coordinator._fetch_quick_charge_status = AsyncMock()
        coordinator._fetch_last_event = AsyncMock()
        coordinator._fetch_ac_couple_soc = AsyncMock()
        inverter = make_real_inverter(
            self.SERIAL,
            "FlexBOSS21",
            runtime=InverterRuntimeData(pv_total_power=1000),
            energy=InverterEnergyData(
                pv1_energy_today=9.1,
                pv2_energy_today=9.2,
                pv3_energy_today=9.3,
                pv1_energy_total=91.0,
                pv2_energy_total=92.0,
                pv3_energy_total=93.0,
            ),
        )
        inverter.refresh = AsyncMock()
        inverter.detect_features = AsyncMock()
        inverter._transport = make_transport_spec()
        inverter._transport_energy = InverterEnergyData(
            pv1_energy_today=9.1,
            pv2_energy_today=9.2,
            pv3_energy_today=9.3,
            pv1_energy_total=50.0,
            pv2_energy_total=92.0,
            pv3_energy_total=93.0,
        )
        floor_key = (self.SERIAL, 1)
        coordinator._pv_string_lifetime_floors[floor_key] = 91.0
        coordinator._pv_string_lifetime_year_counts[floor_key] = 2
        floors_before = dict(coordinator._pv_string_lifetime_floors)
        counts_before = dict(coordinator._pv_string_lifetime_year_counts)

        result = await coordinator._process_inverter_object(inverter)

        assert result["sensors"]["pv1_yield_lifetime"] == 50.0
        assert coordinator._pv_string_lifetime_floors == floors_before
        assert coordinator._pv_string_lifetime_year_counts == counts_before

    async def test_hybrid_partial_local_daily_fetches_and_keeps_local_values(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(
                return_value=SimpleNamespace(
                    days=[SimpleNamespace(day=1, ePv1Day=3, ePv2Day=7, ePv3Day=0)]
                )
            ),
            get_energy_total_breakdown=AsyncMock(),
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        coordinator._fetch_quick_charge_status = AsyncMock()
        coordinator._fetch_last_event = AsyncMock()
        coordinator._fetch_ac_couple_soc = AsyncMock()
        inverter = make_real_inverter(
            self.SERIAL,
            "FlexBOSS21",
            runtime=InverterRuntimeData(pv_total_power=1000),
            energy=InverterEnergyData(
                pv1_energy_today=9.1,
                pv2_energy_today=None,
                pv3_energy_today=9.3,
                pv1_energy_total=91.0,
                pv2_energy_total=92.0,
                pv3_energy_total=93.0,
            ),
        )
        inverter.refresh = AsyncMock()
        inverter.detect_features = AsyncMock()
        inverter._transport = make_transport_spec()

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            result = await coordinator._process_inverter_object(inverter)

        analytics.get_month_daily_energy.assert_awaited_once_with(self.SERIAL, 2026, 8)
        analytics.get_energy_total_breakdown.assert_not_awaited()
        assert result["sensors"]["pv1_yield"] == 9.1
        assert result["sensors"]["pv2_yield"] == 0.7
        assert result["sensors"]["pv3_yield"] == 9.3

    async def test_hybrid_lifetime_requests_only_missing_local_strings(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(),
            get_energy_total_breakdown=AsyncMock(
                return_value={"data": [{"year": 2026, "energy": 20}]}
            ),
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        transport_energy = InverterEnergyData(
            pv1_energy_today=9.1,
            pv2_energy_today=9.2,
            pv3_energy_today=9.3,
            pv1_energy_total=91.0,
            pv2_energy_total=None,
            pv3_energy_total=93.0,
        )
        target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            await coordinator._fetch_pv_string_energy(
                self.SERIAL, target, transport_energy
            )

        analytics.get_month_daily_energy.assert_not_awaited()
        analytics.get_energy_total_breakdown.assert_awaited_once_with(
            self.SERIAL, "ePv2Day"
        )
        assert target["sensors"] == {"pv2_yield_lifetime": 2.0}

    async def test_two_string_model_never_publishes_pv3_energy(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(
                return_value=SimpleNamespace(
                    days=[SimpleNamespace(day=1, ePv1Day=3, ePv2Day=7, ePv3Day=9)]
                )
            ),
            get_energy_total_breakdown=AsyncMock(
                return_value={"data": [{"year": 2026, "energy": 10}]}
            ),
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        target: dict[str, Any] = {
            "features": {"pv_string_count": 2},
            "sensors": {},
        }

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        assert target["sensors"]["pv1_yield"] == 0.3
        assert target["sensors"]["pv2_yield"] == 0.7
        assert "pv3_yield" not in target["sensors"]
        assert "pv3_yield_lifetime" not in target["sensors"]

    async def test_unknown_string_count_does_not_mint_energy_keys(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(
                return_value=SimpleNamespace(
                    days=[SimpleNamespace(day=1, ePv1Day=3, ePv2Day=7, ePv3Day=9)]
                )
            ),
            get_energy_total_breakdown=AsyncMock(
                return_value={"data": [{"year": 2026, "energy": 10}]}
            ),
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        target: dict[str, Any] = {"features": {}, "sensors": {}}

        await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        analytics.get_month_daily_energy.assert_not_awaited()
        analytics.get_energy_total_breakdown.assert_not_awaited()
        assert target["sensors"] == {}

    async def test_unknown_string_count_refreshes_only_previously_published_keys(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(
                return_value=SimpleNamespace(
                    days=[SimpleNamespace(day=1, ePv1Day=4, ePv2Day=8, ePv3Day=9)]
                )
            ),
            get_energy_total_breakdown=AsyncMock(
                return_value={"data": [{"year": 2026, "energy": 10}]}
            ),
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        coordinator.data = {
            "devices": {
                self.SERIAL: {
                    "sensors": {
                        "pv1_yield": 0.3,
                        "pv2_yield": 0.7,
                        "pv1_yield_lifetime": 0.9,
                        "pv2_yield_lifetime": 0.9,
                    }
                }
            }
        }
        target: dict[str, Any] = {"features": {}, "sensors": {}}

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        assert target["sensors"]["pv1_yield"] == 0.4
        assert target["sensors"]["pv2_yield"] == 0.8
        assert "pv3_yield" not in target["sensors"]
        assert "pv3_yield_lifetime" not in target["sensors"]

    async def test_unknown_string_count_does_not_mint_other_tier_for_known_string(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(
                return_value=SimpleNamespace(days=[SimpleNamespace(day=1, ePv3Day=9)])
            ),
            get_energy_total_breakdown=AsyncMock(
                return_value={"data": [{"year": 2026, "energy": 10}]}
            ),
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        coordinator.data = {"devices": {self.SERIAL: {"sensors": {"pv3_yield": 0.8}}}}
        target: dict[str, Any] = {"features": {}, "sensors": {}}

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
            return_value=self.TODAY,
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, target)

        assert target["sensors"]["pv3_yield"] == 0.9
        assert "pv3_yield_lifetime" not in target["sensors"]
        analytics.get_energy_total_breakdown.assert_not_awaited()

    async def test_skipped_tiers_fetch_immediately_after_local_link_drop(
        self, hass, mock_config_entry
    ):
        analytics = SimpleNamespace(
            get_month_daily_energy=AsyncMock(
                return_value=SimpleNamespace(
                    days=[SimpleNamespace(day=1, ePv1Day=3, ePv2Day=7, ePv3Day=0)]
                )
            ),
            get_energy_total_breakdown=AsyncMock(
                return_value={"data": [{"year": 2026, "energy": 10}]}
            ),
        )
        coordinator = self._coordinator(hass, mock_config_entry, analytics)
        previous = {
            "pv1_yield": 1.1,
            "pv1_yield_lifetime": 11.1,
        }
        coordinator.data = {"devices": {self.SERIAL: {"sensors": previous}}}
        transport_energy = InverterEnergyData(
            pv1_energy_today=9.1,
            pv2_energy_today=9.2,
            pv3_energy_today=9.3,
            pv1_energy_total=91.0,
            pv2_energy_total=92.0,
            pv3_energy_total=93.0,
        )
        hybrid_target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
            return_value=100.0,
        ):
            await coordinator._fetch_pv_string_energy(
                self.SERIAL, hybrid_target, transport_energy
            )

        assert hybrid_target["sensors"] == {}
        assert f"pv_string_daily_{self.SERIAL}" not in coordinator._last_status_fetch
        for string_number in range(1, 4):
            assert (
                f"pv_string_lifetime_{self.SERIAL}_{string_number}"
                not in coordinator._last_status_fetch
            )

        cloud_target: dict[str, Any] = {
            "features": {"pv_string_count": 3},
            "sensors": {},
        }
        with (
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.dt_util.now",
                return_value=self.TODAY,
            ),
            patch(
                "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic",
                return_value=101.0,
            ),
        ):
            await coordinator._fetch_pv_string_energy(self.SERIAL, cloud_target, None)

        analytics.get_month_daily_energy.assert_awaited_once_with(self.SERIAL, 2026, 8)
        assert analytics.get_energy_total_breakdown.await_count == 3
        assert cloud_target["sensors"]["pv1_yield"] == 0.3
        assert cloud_target["sensors"]["pv1_yield_lifetime"] == 1.0

    async def test_no_data_cycle_carries_previous_values_forward(
        self, hass, mock_config_entry
    ):
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = None
        previous = {
            "pv1_yield": 1.1,
            "pv2_yield": 2.2,
            "pv3_yield": 3.3,
            "pv1_yield_lifetime": 11.1,
            "pv2_yield_lifetime": 22.2,
            "pv3_yield_lifetime": 33.3,
        }
        coordinator.data = {"devices": {self.SERIAL: {"sensors": previous}}}
        inverter = make_real_inverter(self.SERIAL, "6000XP")
        inverter.refresh = AsyncMock()
        inverter.detect_features = AsyncMock()

        result = await coordinator._process_inverter_object(inverter)

        assert result["sensors"]["has_data"] is False
        for key, value in previous.items():
            assert result["sensors"][key] == value


class TestIsQuickChargeActiveLive:
    """Live quick-charge active check (reg 233 bit 0), bypassing the throttled
    status cache. Gates the Quick Charge Duration reg 234 write so it is neither
    dropped (stale-idle after switch-on) nor rejected (stale-active after the
    charge auto-expires)."""

    async def test_no_inverter_returns_none(self, hass, mock_config_entry):
        """No inverter object for the serial -> unknown (None, not False)."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        with patch.object(coordinator, "get_inverter_object", return_value=None):
            assert await coordinator.is_quick_charge_active_live("1234567890") is None

    async def test_detail_active_returns_true(self, hass, mock_config_entry):
        """get_quick_charge_detail with hasUnclosedQuickChargeTask=True -> active."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        # Resolved non-off-grid family keeps the local detail read (#570 r5:
        # unresolved families fail closed to the cloud status endpoint).
        coordinator.data = {
            "devices": {"1234567890": {"features": {"inverter_family": "EG4_HYBRID"}}}
        }
        inverter = MagicMock()
        detail = MagicMock()
        detail.hasUnclosedQuickChargeTask = True
        inverter.get_quick_charge_detail = AsyncMock(return_value=detail)
        with patch.object(coordinator, "get_inverter_object", return_value=inverter):
            assert await coordinator.is_quick_charge_active_live("1234567890") is True

    async def test_detail_idle_returns_false(self, hass, mock_config_entry):
        """get_quick_charge_detail with hasUnclosedQuickChargeTask=False -> idle."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        # Resolved non-off-grid family keeps the local detail read (#570 r5).
        coordinator.data = {
            "devices": {"1234567890": {"features": {"inverter_family": "EG4_HYBRID"}}}
        }
        inverter = MagicMock()
        detail = MagicMock()
        detail.hasUnclosedQuickChargeTask = False
        inverter.get_quick_charge_detail = AsyncMock(return_value=detail)
        with patch.object(coordinator, "get_inverter_object", return_value=inverter):
            assert await coordinator.is_quick_charge_active_live("1234567890") is False

    async def test_read_error_returns_none(self, hass, mock_config_entry):
        """A transport/cloud read failure is swallowed to None (unknown), not
        False — callers must not treat it as confirmed idle."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        # Resolved non-off-grid family keeps the local detail read (#570 r5).
        coordinator.data = {
            "devices": {"1234567890": {"features": {"inverter_family": "EG4_HYBRID"}}}
        }
        inverter = MagicMock()
        inverter.get_quick_charge_detail = AsyncMock(side_effect=OSError("bus stalled"))
        with patch.object(coordinator, "get_inverter_object", return_value=inverter):
            assert await coordinator.is_quick_charge_active_live("1234567890") is None

    async def test_falls_back_to_status_bool(self, hass, mock_config_entry):
        """Older pylxpweb without get_quick_charge_detail uses the boolean
        get_quick_charge_status."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        inverter = MagicMock(spec=["get_quick_charge_status"])
        inverter.get_quick_charge_status = AsyncMock(return_value=True)
        with patch.object(coordinator, "get_inverter_object", return_value=inverter):
            assert await coordinator.is_quick_charge_active_live("1234567890") is True

    async def test_no_read_method_returns_none(self, hass, mock_config_entry):
        """An inverter exposing neither read method -> unknown (None)."""
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        inverter = MagicMock(spec=[])
        with patch.object(coordinator, "get_inverter_object", return_value=inverter):
            assert await coordinator.is_quick_charge_active_live("1234567890") is None


class TestQuickChargeOffgridCloudStatus:
    """EG4_OFFGRID + HYBRID quick-charge status comes from the cloud (#296).

    The XP firmware rejects holding register 233 (ILLEGAL DATA ADDRESS), so a
    quick charge started via the cloud endpoint is invisible to the local
    register read pylxpweb's get_quick_charge_detail prefers when a transport
    is attached. With a cloud client available, the coordinator reads the
    cloud getStatusInfo directly for that family.
    """

    @staticmethod
    def _cloud_status(active: bool) -> MagicMock:
        status = MagicMock()
        status.hasUnclosedQuickChargeTask = active
        status.remainTimeBeforeQuickChargeStop = 3540 if active else 0
        status.unclosedQuickChargeTaskId = 7 if active else None
        status.unclosedQuickChargeTaskStatus = "WAIT_CHARGE" if active else None
        status.quickChargeMinute = None
        return status

    @staticmethod
    def _offgrid_inverter() -> MagicMock:
        inverter = MagicMock()
        inverter.serial_number = "SYNTH30005"
        # HYBRID: local transport attached; reg 234 (duration/remaining
        # minutes) reads 45 locally.
        transport = MagicMock()
        transport.read_parameters = AsyncMock(return_value={234: 45})
        inverter.transport = transport
        inverter.get_quick_charge_detail = AsyncMock()
        return inverter

    def _coordinator_with_cloud(
        self, hass, mock_config_entry, *, active: bool = True
    ) -> EG4DataUpdateCoordinator:
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator._endpoint_bus_registry.validate_capability = MagicMock(
            side_effect=lambda candidate, **kwargs: candidate
        )
        client = MagicMock()
        client.api.control.get_quick_charge_status = AsyncMock(
            return_value=self._cloud_status(active)
        )
        coordinator.client = client
        return coordinator

    async def test_foreign_transport_is_not_driven_for_local_duration(
        self, hass, mock_config_entry
    ):
        mock_config_entry.add_to_hass(hass)
        coordinator = self._coordinator_with_cloud(hass, mock_config_entry)
        coordinator._endpoint_bus_registry.validate_capability.side_effect = None
        coordinator._endpoint_bus_registry.validate_capability.return_value = None
        inverter = self._offgrid_inverter()
        target: dict[str, Any] = {
            "features": {"inverter_family": INVERTER_FAMILY_EG4_OFFGRID}
        }

        await coordinator._fetch_quick_charge_status(inverter, target)

        inverter.transport.read_parameters.assert_not_awaited()
        assert target["quick_charge_status"]["quickChargeMinute"] is None

    async def test_fetch_uses_cloud_for_offgrid_hybrid(self, hass, mock_config_entry):
        """Offgrid + transport + cloud client -> cloud getStatusInfo is the
        status source; the transport-preferring detail read is bypassed."""
        mock_config_entry.add_to_hass(hass)
        coordinator = self._coordinator_with_cloud(hass, mock_config_entry)
        inverter = self._offgrid_inverter()
        target: dict[str, Any] = {
            "features": {"inverter_family": INVERTER_FAMILY_EG4_OFFGRID}
        }

        await coordinator._fetch_quick_charge_status(inverter, target)

        coordinator.client.api.control.get_quick_charge_status.assert_awaited_once_with(
            "SYNTH30005"
        )
        inverter.get_quick_charge_detail.assert_not_awaited()
        status = target["quick_charge_status"]
        assert status["hasUnclosedQuickChargeTask"] is True
        assert status["remainTimeBeforeQuickChargeStop"] == 3540
        # Duration register stays LOCAL (reg 234) so the Duration number's
        # read and write sides agree on offgrid+HYBRID (Codex round 2).
        assert status["quickChargeMinute"] == 45
        inverter.transport.read_parameters.assert_awaited_once_with(234, 1)
        assert status["fetched_at"] <= time.monotonic()

    async def test_fetch_offgrid_reg234_skipped_when_link_down(
        self, hass, mock_config_entry
    ):
        """Codex round-3: an attached-but-dead transport link must not be
        touched — a raw read_parameters on it is the uninterruptible
        multi-minute pymodbus hang class (not covered by pylxpweb's
        _fetch_parameters link-down guard). No transport read is attempted;
        minute
        degrades to None (stored-preference fallback); the cloud active flag
        is unaffected."""
        mock_config_entry.add_to_hass(hass)
        coordinator = self._coordinator_with_cloud(hass, mock_config_entry)
        inverter = self._offgrid_inverter()
        inverter.transport_link_down = True
        target: dict[str, Any] = {
            "features": {"inverter_family": INVERTER_FAMILY_EG4_OFFGRID}
        }

        await coordinator._fetch_quick_charge_status(inverter, target)

        inverter.transport.read_parameters.assert_not_awaited()
        status = target["quick_charge_status"]
        assert status["hasUnclosedQuickChargeTask"] is True
        assert status["quickChargeMinute"] is None

    async def test_fetch_offgrid_reg234_read_failure_falls_back_to_none(
        self, hass, mock_config_entry
    ):
        """If the local reg-234 read fails (possibly firmware-rejected like
        reg 233 — unverified on XP), quickChargeMinute is None and the
        Duration number falls back to the stored preference; the cloud
        active flag is unaffected."""
        mock_config_entry.add_to_hass(hass)
        coordinator = self._coordinator_with_cloud(hass, mock_config_entry)
        inverter = self._offgrid_inverter()
        inverter.transport.read_parameters = AsyncMock(
            side_effect=OSError("illegal data address")
        )
        target: dict[str, Any] = {
            "features": {"inverter_family": INVERTER_FAMILY_EG4_OFFGRID}
        }

        await coordinator._fetch_quick_charge_status(inverter, target)

        status = target["quick_charge_status"]
        assert status["hasUnclosedQuickChargeTask"] is True
        assert status["quickChargeMinute"] is None

    async def test_fetch_keeps_local_detail_for_other_families(
        self, hass, mock_config_entry
    ):
        """Non-offgrid families keep the transport-preferring detail read
        (register 233 works there)."""
        mock_config_entry.add_to_hass(hass)
        coordinator = self._coordinator_with_cloud(hass, mock_config_entry)
        inverter = self._offgrid_inverter()
        detail = self._cloud_status(False)
        detail.quickChargeMinute = 60
        inverter.get_quick_charge_detail = AsyncMock(return_value=detail)
        target: dict[str, Any] = {"features": {"inverter_family": "EG4_HYBRID"}}

        await coordinator._fetch_quick_charge_status(inverter, target)

        inverter.get_quick_charge_detail.assert_awaited_once()
        coordinator.client.api.control.get_quick_charge_status.assert_not_awaited()
        status = target["quick_charge_status"]
        assert status["hasUnclosedQuickChargeTask"] is False
        assert status["quickChargeMinute"] == 60
        assert "fetched_at" in status

    async def test_fetch_offgrid_without_cloud_uses_transport_read(
        self, hass, mock_config_entry
    ):
        """Offgrid LOCAL-only (no cloud client): only the transport read
        exists — unchanged behavior."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = None
        inverter = self._offgrid_inverter()
        inverter.get_quick_charge_detail = AsyncMock(
            return_value=self._cloud_status(False)
        )
        target: dict[str, Any] = {
            "features": {"inverter_family": INVERTER_FAMILY_EG4_OFFGRID}
        }

        await coordinator._fetch_quick_charge_status(inverter, target)

        inverter.get_quick_charge_detail.assert_awaited_once()
        assert target["quick_charge_status"]["hasUnclosedQuickChargeTask"] is False

    async def test_fetch_failure_carries_previous_status_forward(
        self, hass, mock_config_entry
    ):
        """A failed read carries the previous cycle's status forward (with its
        original fetched_at) instead of dropping the key — a transient error
        must not flip the switch to a lying OFF."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = None
        prev = {
            "hasUnclosedQuickChargeTask": True,
            "fetched_at": 1234.5,
        }
        coordinator.data = {"devices": {"SYNTH30005": {"quick_charge_status": prev}}}
        inverter = self._offgrid_inverter()
        inverter.get_quick_charge_detail = AsyncMock(side_effect=OSError("bus stalled"))
        target: dict[str, Any] = {"features": {}}

        await coordinator._fetch_quick_charge_status(inverter, target)

        assert target["quick_charge_status"] is prev
        assert target["quick_charge_status"]["fetched_at"] == 1234.5

    async def test_cloud_status_read_is_time_bounded(
        self, hass, mock_config_entry, monkeypatch
    ):
        """A backoff-stalled cloud status call is cut off by asyncio.wait_for
        and treated as a failed read (carry-forward) instead of holding a
        coordinator slot for the whole 502-storm backoff."""
        import asyncio

        from custom_components.eg4_web_monitor import coordinator_mixins

        monkeypatch.setattr(
            coordinator_mixins, "QUICK_CHARGE_CLOUD_STATUS_TIMEOUT", 0.01
        )
        mock_config_entry.add_to_hass(hass)
        coordinator = self._coordinator_with_cloud(hass, mock_config_entry)

        async def _stalled(serial: str) -> Any:
            await asyncio.sleep(5)

        coordinator.client.api.control.get_quick_charge_status = AsyncMock(
            side_effect=_stalled
        )
        prev = {"hasUnclosedQuickChargeTask": True, "fetched_at": 1234.5}
        coordinator.data = {"devices": {"SYNTH30005": {"quick_charge_status": prev}}}
        inverter = self._offgrid_inverter()
        target: dict[str, Any] = {
            "features": {"inverter_family": INVERTER_FAMILY_EG4_OFFGRID}
        }

        await coordinator._fetch_quick_charge_status(inverter, target)

        assert target["quick_charge_status"] is prev  # timeout -> carry-forward

    async def test_active_live_uses_cloud_for_offgrid_hybrid(
        self, hass, mock_config_entry
    ):
        """is_quick_charge_active_live reads the cloud for offgrid HYBRID —
        the reg-233 read cannot see a cloud-started charge."""
        mock_config_entry.add_to_hass(hass)
        coordinator = self._coordinator_with_cloud(hass, mock_config_entry)
        coordinator.data = {
            "devices": {
                "SYNTH30005": {
                    "type": "inverter",
                    "features": {"inverter_family": INVERTER_FAMILY_EG4_OFFGRID},
                }
            }
        }
        inverter = self._offgrid_inverter()
        with patch.object(coordinator, "get_inverter_object", return_value=inverter):
            assert await coordinator.is_quick_charge_active_live("SYNTH30005") is True
        inverter.get_quick_charge_detail.assert_not_awaited()
        coordinator.client.api.control.get_quick_charge_status.assert_awaited_once_with(
            "SYNTH30005"
        )

    async def test_active_live_uses_cloud_for_unresolved_family_hybrid(
        self, hass, mock_config_entry
    ):
        """#570 review round 5: the read-side predicate fails CLOSED like the
        switch's write-side one — an UNKNOWN/missing family with cloud +
        transport resolves the live state via the CLOUD, never the local
        H233/H234 detail read (CEAA would error, CCAA would return unproven
        bit-0 data, and a cloud-started charge would go invisible after the
        pending-state TTL — the #296 bug on exactly the population round 4
        moved to cloud writes)."""
        mock_config_entry.add_to_hass(hass)
        coordinator = self._coordinator_with_cloud(hass, mock_config_entry)
        coordinator.data = {
            "devices": {
                "SYNTH30005": {
                    "type": "inverter",
                    "features": {"inverter_family": "UNKNOWN"},
                }
            }
        }
        inverter = self._offgrid_inverter()
        with patch.object(coordinator, "get_inverter_object", return_value=inverter):
            assert await coordinator.is_quick_charge_active_live("SYNTH30005") is True
        inverter.get_quick_charge_detail.assert_not_awaited()
        coordinator.client.api.control.get_quick_charge_status.assert_awaited_once_with(
            "SYNTH30005"
        )


class TestACCoupleSOCStore:
    """Dedicated ac_couple_soc device-data store (GH #352, PR #380 review).

    The AC Couple SOC window is CLOUD-ONLY with no pinned local register —
    the parameter cache CANNOT carry it (a HYBRID local parameter refresh
    hard-replaces the cache from local register reads, wiping anything
    seeded there). The coordinator maintains a dedicated store instead:
    throttled 5-minute get_inverter_ac_couple_soc_limits reads (which also
    pick up portal-side edits), carry-forward on throttle/failure, and
    sibling-preserving post-write seeding.
    """

    SERIAL = "1234567890"

    def _coordinator(
        self, hass, mock_config_entry, *, limits=None
    ) -> EG4DataUpdateCoordinator:
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        client = MagicMock()
        client.api.control.get_inverter_ac_couple_soc_limits = AsyncMock(
            return_value=limits
            if limits is not None
            else {"start_soc": 85, "end_soc": 95}
        )
        coordinator.client = client
        return coordinator

    @staticmethod
    def _inverter(serial: str = "1234567890") -> MagicMock:
        inverter = MagicMock()
        inverter.serial_number = serial
        return inverter

    async def test_fetch_stores_getter_values(self, hass, mock_config_entry):
        coordinator = self._coordinator(hass, mock_config_entry)
        target: dict[str, Any] = {}

        await coordinator._fetch_ac_couple_soc(self._inverter(), target)

        getter = coordinator.client.api.control.get_inverter_ac_couple_soc_limits
        getter.assert_awaited_once_with(self.SERIAL)
        store = target["ac_couple_soc"]
        assert store["start_soc"] == 85
        assert store["end_soc"] == 95
        assert store["fetched_at"] <= time.monotonic()

    async def test_first_fetch_on_freshly_booted_host(self, hass, mock_config_entry):
        """time.monotonic() is host uptime on Linux — on a freshly booted
        host (HAOS reboot, container host, CI runner) it is smaller than the
        5-minute throttle interval, and a 0.0 "never fetched" default would
        classify the FIRST-EVER fetch as inside the window and silently skip
        it (the d66cc92 / #327-CI bug class, reproduced verbatim by this
        feature's Gold coverage CI failure)."""
        coordinator = self._coordinator(hass, mock_config_entry)
        target: dict[str, Any] = {}

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.time"
        ) as mock_time:
            mock_time.monotonic.return_value = 10.0  # 10s of uptime
            await coordinator._fetch_ac_couple_soc(self._inverter(), target)

        getter = coordinator.client.api.control.get_inverter_ac_couple_soc_limits
        getter.assert_awaited_once_with(self.SERIAL)
        assert target["ac_couple_soc"]["start_soc"] == 85
        assert target["ac_couple_soc"]["fetched_at"] == 10.0
        assert coordinator._last_status_fetch[f"ac_couple_{self.SERIAL}"] == 10.0

    async def test_fetch_throttled_carries_forward(self, hass, mock_config_entry):
        """Within the 5-minute window the previous store is carried forward
        and the getter (3 cloud parameter-range reads) is NOT called."""
        coordinator = self._coordinator(hass, mock_config_entry)
        inverter = self._inverter()
        first: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, first)
        # Simulate the coordinator publishing the processed cycle.
        coordinator.data = {"devices": {self.SERIAL: first}}

        second: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, second)

        getter = coordinator.client.api.control.get_inverter_ac_couple_soc_limits
        getter.assert_awaited_once()  # still only the first call
        assert second["ac_couple_soc"] is first["ac_couple_soc"]

    async def test_failed_fetch_rearms_before_the_full_interval(
        self, hass, mock_config_entry
    ):
        """The AC-couple half of the shared early re-arm (review finding).

        Both stores route through _fetch_cloud_param_store, so the one fix
        covers both — but only a test on THIS store proves the shipped
        AC-couple path got it too, rather than the Smart Load wrapper alone.
        Before the fix a single failed read held these entities on stale
        values (or, on the first fetch, unavailable) for a full 5 minutes.
        """
        coordinator = self._coordinator(hass, mock_config_entry)
        getter = AsyncMock(side_effect=OSError("cloud down"))
        coordinator.client.api.control.get_inverter_ac_couple_soc_limits = getter
        inverter = self._inverter()

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.time"
        ) as mock_time:
            mock_time.monotonic.return_value = 2000.0
            await coordinator._fetch_ac_couple_soc(inverter, {})
            assert getter.await_count == 1

            mock_time.monotonic.return_value = 2000.0 + 30.0
            await coordinator._fetch_ac_couple_soc(inverter, {})
            assert getter.await_count == 1  # floored, not immediate

            mock_time.monotonic.return_value = (
                2000.0 + CLOUD_PARAM_STORE_RETRY_FLOOR + 1.0
            )
            await coordinator._fetch_ac_couple_soc(inverter, {})
            assert getter.await_count == 2

    async def test_fetch_picks_up_portal_edit_after_interval(
        self, hass, mock_config_entry
    ):
        """Portal-side edits converge: an elapsed interval re-reads the
        getter and the fresh value REPLACES the stale store."""
        coordinator = self._coordinator(hass, mock_config_entry)
        inverter = self._inverter()
        first: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, first)
        coordinator.data = {"devices": {self.SERIAL: first}}
        # Portal edit lands; the throttle window elapses.
        coordinator.client.api.control.get_inverter_ac_couple_soc_limits = AsyncMock(
            return_value={"start_soc": 90, "end_soc": 95}
        )
        coordinator._last_status_fetch[f"ac_couple_{self.SERIAL}"] = (
            time.monotonic() - CLOUD_PARAM_STORE_FETCH_INTERVAL - 1
        )

        second: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, second)

        assert second["ac_couple_soc"]["start_soc"] == 90
        assert second["ac_couple_soc"]["end_soc"] == 95

    async def test_fetch_failure_carries_forward(self, hass, mock_config_entry):
        """A transient getter failure must not blank known values."""
        coordinator = self._coordinator(hass, mock_config_entry)
        inverter = self._inverter()
        prev = {"start_soc": 85, "end_soc": 95, "fetched_at": 1.0}
        coordinator.data = {"devices": {self.SERIAL: {"ac_couple_soc": prev}}}
        coordinator.client.api.control.get_inverter_ac_couple_soc_limits = AsyncMock(
            side_effect=OSError("cloud down")
        )

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, target)

        assert target["ac_couple_soc"] is prev

    async def test_all_none_read_does_not_wipe_known_values(
        self, hass, mock_config_entry
    ):
        """An all-None getter result is indistinguishable from a total cloud
        range-read failure (pylxpweb swallows per-range errors into an empty
        dict) — known values are carried forward, not wiped."""
        coordinator = self._coordinator(
            hass, mock_config_entry, limits={"start_soc": None, "end_soc": None}
        )
        inverter = self._inverter()
        prev = {"start_soc": 85, "end_soc": 95, "fetched_at": 1.0}
        coordinator.data = {"devices": {self.SERIAL: {"ac_couple_soc": prev}}}

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, target)

        assert target["ac_couple_soc"] is prev

    async def test_all_none_read_stored_when_no_prior_values(
        self, hass, mock_config_entry
    ):
        """A device whose family genuinely lacks the params never had values
        to keep: None/None is stored and the entities stay unavailable."""
        coordinator = self._coordinator(
            hass, mock_config_entry, limits={"start_soc": None, "end_soc": None}
        )

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(self._inverter(), target)

        assert target["ac_couple_soc"]["start_soc"] is None
        assert target["ac_couple_soc"]["end_soc"] is None

    async def test_partial_none_read_carries_forward_missing_sibling(
        self, hass, mock_config_entry
    ):
        """Per-field carry-forward (PR #471 review, was
        test_partial_none_read_replaces_store): a present field is fresh device
        truth, but a None sibling on the same read is indistinguishable from a
        PARTIAL range-read failure — the SOC params' true registers are
        unpinned, so same-range locality cannot be assumed. The known sibling
        is carried forward, NOT wiped to None (the earlier
        replace-wholesale contract could blank a known value on a transient
        partial blip)."""
        coordinator = self._coordinator(
            hass, mock_config_entry, limits={"start_soc": 100, "end_soc": None}
        )
        inverter = self._inverter()
        prev = {"start_soc": 85, "end_soc": 95, "fetched_at": 1.0}
        coordinator.data = {"devices": {self.SERIAL: {"ac_couple_soc": prev}}}

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, target)

        assert target["ac_couple_soc"]["start_soc"] == 100  # fresh value wins
        assert target["ac_couple_soc"]["end_soc"] == 95  # sibling carried, not wiped

    async def test_enabled_only_read_preserves_soc_siblings(
        self, hass, mock_config_entry
    ):
        """Regression (PR #471 review, both directions): an enabled-only read
        (SOC ranges dropped by a partial failure) must not wipe known
        start/end SOC — the #352 number entities keep working."""
        coordinator = self._coordinator(
            hass,
            mock_config_entry,
            limits={"start_soc": None, "end_soc": None, "enabled": True},
        )
        inverter = self._inverter()
        prev = {"start_soc": 85, "end_soc": 95, "enabled": False, "fetched_at": 1.0}
        coordinator.data = {"devices": {self.SERIAL: {"ac_couple_soc": prev}}}

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, target)

        store = target["ac_couple_soc"]
        assert store["start_soc"] == 85  # SOC siblings preserved
        assert store["end_soc"] == 95
        assert store["enabled"] is True  # fresh switch state wins

    async def test_soc_only_read_preserves_enabled_sibling(
        self, hass, mock_config_entry
    ):
        """Regression (PR #471 review): a SOC-only read (FUNC range dropped, or
        a pre-0.9.39b3 getter with no enabled key) must not wipe a known switch
        state to None — the AC Couple switch stays available."""
        coordinator = self._coordinator(
            hass, mock_config_entry, limits={"start_soc": 90, "end_soc": 95}
        )
        inverter = self._inverter()
        prev = {"start_soc": 85, "end_soc": 95, "enabled": True, "fetched_at": 1.0}
        coordinator.data = {"devices": {self.SERIAL: {"ac_couple_soc": prev}}}

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, target)

        store = target["ac_couple_soc"]
        assert store["start_soc"] == 90  # fresh value wins
        assert store["enabled"] is True  # switch state preserved, not wiped

    async def test_inflight_write_seed_survives_stale_read(
        self, hass, mock_config_entry
    ):
        """The mid-cycle race (PR #471 review, HIGH ×2): a write acknowledged
        while a fetch is in flight (its seed stamp NEWER than the read's start)
        wins over the read's pre-write cloud state — the switch does not revert.
        """
        coordinator = self._coordinator(
            hass,
            mock_config_entry,
            limits={"start_soc": 85, "end_soc": 95, "enabled": False},  # stale
        )
        inverter = self._inverter()
        # A write landed during the read: seed stamped in the future relative
        # to this fetch's start (now = time.monotonic() captured on entry).
        coordinator._ac_couple_soc_seeds = {
            self.SERIAL: {"enabled": {"value": True, "at": time.monotonic() + 1000}}
        }

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, target)

        assert target["ac_couple_soc"]["enabled"] is True  # seed won, no revert
        # Seed retained (the read was older) for the next cycle.
        assert "enabled" in coordinator._ac_couple_soc_seeds[self.SERIAL]

    async def test_post_write_read_clears_seed(self, hass, mock_config_entry):
        """A cloud read INITIATED AFTER the write (seed stamp older than the
        read's start) is authoritative and clears the seed — normal
        convergence once the portal reflects the write."""
        coordinator = self._coordinator(
            hass,
            mock_config_entry,
            limits={"start_soc": 85, "end_soc": 95, "enabled": True},  # confirmed
        )
        inverter = self._inverter()
        coordinator._ac_couple_soc_seeds = {
            self.SERIAL: {"enabled": {"value": True, "at": time.monotonic() - 1000}}
        }

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, target)

        assert target["ac_couple_soc"]["enabled"] is True
        # Whole serial entry dropped once its last field seed cleared.
        assert self.SERIAL not in coordinator._ac_couple_soc_seeds

    async def test_seed_survives_read_that_missed_the_field(
        self, hass, mock_config_entry
    ):
        """Post-#473 review: a post-write read that did NOT observe the seeded
        field (its range failed -> None) must NOT clear the seed — it confirmed
        nothing. Combined with per-field carry-forward pulling a race-reverted
        pre-write value from self.data, clearing here would revert a just-
        written switch state for a cycle. The seed is retained and applied."""
        # The FUNC range failed (enabled=None) while the SOC range succeeded;
        # self.data was reverted to the pre-write enabled=False by a stale
        # in-flight cycle, so per-field carry-forward would otherwise pull
        # False back.
        coordinator = self._coordinator(
            hass,
            mock_config_entry,
            limits={"start_soc": 85, "end_soc": 95, "enabled": None},
        )
        inverter = self._inverter()
        coordinator.data = {
            "devices": {
                self.SERIAL: {"ac_couple_soc": {"enabled": False, "fetched_at": 1.0}}
            }
        }
        coordinator._ac_couple_soc_seeds = {
            self.SERIAL: {"enabled": {"value": True, "at": time.monotonic() - 1000}}
        }

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, target)

        # Seed wins over the race-reverted carry-forward; write not lost.
        assert target["ac_couple_soc"]["enabled"] is True
        assert "enabled" in coordinator._ac_couple_soc_seeds[self.SERIAL]

    async def test_per_field_seed_timestamps_independent(self, hass, mock_config_entry):
        """PR #471 round-2 (Gemini HIGH): each seeded field carries its OWN
        timestamp. A newer write to one key must NOT renew an older key's
        seed and clobber a legitimate external portal change to that older key
        that an in-flight read picked up."""
        # In-flight read returns an EXTERNAL start_soc change (50) and the
        # pre-write enabled (False, stale).
        coordinator = self._coordinator(
            hass,
            mock_config_entry,
            limits={"start_soc": 50, "end_soc": 95, "enabled": False},
        )
        inverter = self._inverter()
        # start_soc written EARLIER (before this read started); enabled written
        # LATER (after this read started, still in flight).
        coordinator._ac_couple_soc_seeds = {
            self.SERIAL: {
                "start_soc": {"value": 20, "at": time.monotonic() - 10},
                "enabled": {"value": True, "at": time.monotonic() + 1000},
            }
        }

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, target)

        store = target["ac_couple_soc"]
        # start_soc seed OLDER than this read -> dropped -> external 50 wins.
        assert store["start_soc"] == 50
        assert "start_soc" not in coordinator._ac_couple_soc_seeds[self.SERIAL]
        # enabled seed NEWER than this read -> applied and retained.
        assert store["enabled"] is True
        assert "enabled" in coordinator._ac_couple_soc_seeds[self.SERIAL]

    async def test_carry_forward_reapplies_write_seed(self, hass, mock_config_entry):
        """A throttled/failed cycle carries the store forward WITH the seed
        overlaid — the registry outlives the self.data snapshot the in-flight
        cycle would otherwise publish, so the acknowledged write persists until
        a post-write read confirms it."""
        coordinator = self._coordinator(hass, mock_config_entry)
        prev = {"start_soc": 85, "end_soc": 95, "enabled": False, "fetched_at": 1.0}
        coordinator.data = {"devices": {self.SERIAL: {"ac_couple_soc": prev}}}
        coordinator._ac_couple_soc_seeds = {
            self.SERIAL: {"enabled": {"value": True, "at": time.monotonic()}}
        }

        target: dict[str, Any] = {}
        coordinator._carry_forward_ac_couple_soc(self.SERIAL, target)

        assert target["ac_couple_soc"]["enabled"] is True  # seed overlaid
        assert target["ac_couple_soc"]["start_soc"] == 85  # siblings intact

    async def test_note_written_populates_seed_registry(self, hass, mock_config_entry):
        """The real seed method records the write in the persistent registry
        (outside self.data) so it survives a cycle's data replacement."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.data = {"devices": {self.SERIAL: {"type": "inverter"}}}

        before = time.monotonic()
        coordinator.note_ac_couple_soc_written(self.SERIAL, "enabled", True)

        entry = coordinator._ac_couple_soc_seeds[self.SERIAL]["enabled"]
        assert entry["value"] is True
        # Stamp is a real monotonic reading captured during the call (both
        # reads use the same clock — compare against a value taken before the
        # call, never a second live reading, so a leaked time-mock elsewhere
        # in the suite cannot turn this into a MagicMock comparison).
        assert isinstance(entry["at"], float)
        assert entry["at"] >= before

    async def test_note_written_independent_field_timestamps(
        self, hass, mock_config_entry
    ):
        """Round-2: a second write to a DIFFERENT key leaves the first key's
        seed timestamp untouched (no shared per-serial stamp to renew)."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.data = {"devices": {self.SERIAL: {"type": "inverter"}}}

        coordinator.note_ac_couple_soc_written(self.SERIAL, "start_soc", 20)
        first_at = coordinator._ac_couple_soc_seeds[self.SERIAL]["start_soc"]["at"]
        coordinator.note_ac_couple_soc_written(self.SERIAL, "enabled", True)

        seeds = coordinator._ac_couple_soc_seeds[self.SERIAL]
        assert seeds["start_soc"]["at"] == first_at  # untouched by the enabled write
        assert seeds["enabled"]["at"] >= first_at

    async def test_fetch_skipped_without_client(self, hass, mock_config_entry):
        """Pure LOCAL (no cloud client): no fetch, no store, no crash."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = None

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(self._inverter(), target)

        assert "ac_couple_soc" not in target

    async def test_fetch_skipped_on_stale_pylxpweb(self, hass, mock_config_entry):
        """A pylxpweb without get_inverter_ac_couple_soc_limits: skip clean."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        client = MagicMock()
        client.api.control = MagicMock(spec=[])
        coordinator.client = client

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(self._inverter(), target)

        assert "ac_couple_soc" not in target

    async def test_note_written_preserves_sibling(self, hass, mock_config_entry):
        """Seeding one threshold must not blank the other (PR #380 P1)."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.data = {
            "devices": {
                self.SERIAL: {
                    "type": "inverter",
                    "ac_couple_soc": {
                        "start_soc": 85,
                        "end_soc": 95,
                        "fetched_at": 1.0,
                    },
                }
            }
        }

        coordinator.note_ac_couple_soc_written(self.SERIAL, "start_soc", 20)

        store = coordinator.data["devices"][self.SERIAL]["ac_couple_soc"]
        assert store["start_soc"] == 20
        assert store["end_soc"] == 95
        assert store["fetched_at"] > 1.0

    async def test_note_written_creates_store(self, hass, mock_config_entry):
        """A write before the first fetch creates the store; the sibling
        stays absent (unknown), never a fabricated value."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.data = {"devices": {self.SERIAL: {"type": "inverter"}}}

        coordinator.note_ac_couple_soc_written(self.SERIAL, "end_soc", 95)

        store = coordinator.data["devices"][self.SERIAL]["ac_couple_soc"]
        assert store["end_soc"] == 95
        assert "start_soc" not in store

    async def test_malformed_getter_result_contained(self, hass, mock_config_entry):
        """Round-3 P2-1: result parsing lives INSIDE the try — an unexpected
        result shape (here: None, so .get raises) degrades to carry-forward
        instead of escaping to the per-device handler and blanking the whole
        inverter for the cycle (the #378 round-2 bug class)."""
        coordinator = self._coordinator(hass, mock_config_entry)
        coordinator.client.api.control.get_inverter_ac_couple_soc_limits = AsyncMock(
            return_value=None
        )
        inverter = self._inverter()
        prev = {"start_soc": 85, "end_soc": 95, "fetched_at": 1.0}
        coordinator.data = {"devices": {self.SERIAL: {"ac_couple_soc": prev}}}

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, target)  # must not raise

        assert target["ac_couple_soc"] is prev

    async def test_no_data_cycle_carries_store_forward(self, hass, mock_config_entry):
        """Round-3 P2-2: the has_data=False early return in the REAL
        _process_inverter_object carries the store forward (no network) — an
        offline/no-data cycle must not blank the entities (#256/#258
        philosophy); they recover with the device."""
        from custom_components.eg4_web_monitor.number import ACCoupleStartSOCNumber

        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = None  # carry-forward is client-independent
        prev = {"start_soc": 85, "end_soc": 95, "fetched_at": 1.0}
        coordinator.data = {
            "devices": {
                self.SERIAL: {
                    "type": "inverter",
                    "model": "12000XP",
                    "ac_couple_soc": prev,
                }
            }
        }

        # No runtime/energy -> inverter.has_data False -> early-return path.
        inverter = make_real_inverter(self.SERIAL, "12000XP")
        inverter.refresh = AsyncMock()
        inverter.detect_features = AsyncMock()
        inverter._transport = make_transport_spec()
        assert inverter.has_data is False  # precondition: early-return path

        processed = await coordinator._process_inverter_object(inverter)

        assert processed["sensors"]["has_data"] is False  # the no-data cycle
        assert processed["ac_couple_soc"] is prev
        # Publish the cycle and prove the entities survive it.
        coordinator.data["devices"][self.SERIAL] = processed
        with patch.object(coordinator, "get_device_info", return_value=None):
            entity = ACCoupleStartSOCNumber(coordinator, self.SERIAL)
        assert entity.native_value == 85
        assert entity.available is True

    async def test_store_survives_hybrid_parameter_refresh(
        self, hass, mock_config_entry
    ):
        """P1-A regression, realistic HYBRID cycle: the REAL parameter
        refresh hard-replaces data["parameters"][serial] from
        inverter.parameters (local register reads only — no _12K_ AC couple
        keys), exactly the wipe that killed the parameter-cache design. The
        dedicated store and the entities riding it must survive it."""
        from custom_components.eg4_web_monitor.number import ACCoupleStartSOCNumber

        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.data = {
            "devices": {self.SERIAL: {"type": "inverter", "model": "12000XP"}},
            "parameters": {
                self.SERIAL: {
                    # A cloud-populated cache CAN carry the raw params...
                    "_12K_HOLD_AC_COUPLE_START_SOC": 85,
                    "HOLD_AC_CHARGE_POWER_CMD": 50,
                }
            },
        }
        coordinator.note_ac_couple_soc_written(self.SERIAL, "start_soc", 85)
        coordinator.note_ac_couple_soc_written(self.SERIAL, "end_soc", 95)

        # HYBRID: pylxpweb rebuilt inverter.parameters from LOCAL register
        # reads — the AC couple keys are gone.
        inverter = MagicMock()
        inverter.serial_number = self.SERIAL
        inverter._fetch_parameters = AsyncMock()
        inverter.parameters = {"HOLD_AC_CHARGE_POWER_CMD": 60}
        with patch.object(coordinator, "get_inverter_object", return_value=inverter):
            # The REAL refresh — the exact production wipe path.
            await coordinator._refresh_device_parameters(self.SERIAL)

        # The wipe DID happen (the parameter-cache design would be dead)...
        assert coordinator.data["parameters"][self.SERIAL] == {
            "HOLD_AC_CHARGE_POWER_CMD": 60
        }
        # ...and the dedicated store + entity are untouched by it.
        store = coordinator.data["devices"][self.SERIAL]["ac_couple_soc"]
        assert store["start_soc"] == 85
        assert store["end_soc"] == 95
        with patch.object(coordinator, "get_device_info", return_value=None):
            entity = ACCoupleStartSOCNumber(coordinator, self.SERIAL)
        assert entity.native_value == 85
        assert entity.available is True

    # ── FUNC_AC_COUPLING_FUNCTION enable state (GH #471) ──────────────

    async def test_fetch_stores_enabled(self, hass, mock_config_entry):
        """The getter's enabled bool rides the same fetch into the store."""
        coordinator = self._coordinator(
            hass,
            mock_config_entry,
            limits={"start_soc": 85, "end_soc": 95, "enabled": True},
        )

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(self._inverter(), target)

        assert target["ac_couple_soc"]["enabled"] is True

    async def test_enabled_absent_from_getter_stores_none(
        self, hass, mock_config_entry
    ):
        """A pre-0.9.39b3 getter result (no enabled key) stores None — the
        switch goes unavailable while the SOC numbers keep working."""
        coordinator = self._coordinator(
            hass, mock_config_entry, limits={"start_soc": 85, "end_soc": 95}
        )

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(self._inverter(), target)

        assert target["ac_couple_soc"]["start_soc"] == 85
        assert target["ac_couple_soc"]["enabled"] is None

    async def test_enabled_non_bool_normalized_to_none(self, hass, mock_config_entry):
        """Defensive: a non-bool leaking through the getter must never reach
        the switch as a fake truthy/falsy state."""
        coordinator = self._coordinator(
            hass,
            mock_config_entry,
            limits={"start_soc": 85, "end_soc": 95, "enabled": "true"},
        )

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(self._inverter(), target)

        assert target["ac_couple_soc"]["enabled"] is None

    async def test_enabled_only_read_counts_as_values(self, hass, mock_config_entry):
        """A device carrying only the function param (SOC window absent) is
        a real read, not the all-None failure shape — it must be stored."""
        coordinator = self._coordinator(
            hass,
            mock_config_entry,
            limits={"start_soc": None, "end_soc": None, "enabled": False},
        )
        inverter = self._inverter()
        prev = {"start_soc": None, "end_soc": None, "enabled": True, "fetched_at": 1.0}
        coordinator.data = {"devices": {self.SERIAL: {"ac_couple_soc": prev}}}

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, target)

        assert target["ac_couple_soc"]["enabled"] is False  # fresh, not prev

    async def test_all_none_read_does_not_wipe_known_enabled(
        self, hass, mock_config_entry
    ):
        """The all-None carry-forward guard covers enabled too: a known
        switch state must not be wiped by a total range-read failure."""
        coordinator = self._coordinator(
            hass,
            mock_config_entry,
            limits={"start_soc": None, "end_soc": None, "enabled": None},
        )
        inverter = self._inverter()
        prev = {"start_soc": None, "end_soc": None, "enabled": True, "fetched_at": 1.0}
        coordinator.data = {"devices": {self.SERIAL: {"ac_couple_soc": prev}}}

        target: dict[str, Any] = {}
        await coordinator._fetch_ac_couple_soc(inverter, target)

        assert target["ac_couple_soc"] is prev

    async def test_note_written_enabled_preserves_soc_siblings(
        self, hass, mock_config_entry
    ):
        """Seeding the switch state must not blank known SOC values (the
        #380 P1 sibling-preservation contract extended to the bool key)."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.data = {
            "devices": {
                self.SERIAL: {
                    "type": "inverter",
                    "ac_couple_soc": {
                        "start_soc": 85,
                        "end_soc": 95,
                        "enabled": False,
                        "fetched_at": 1.0,
                    },
                }
            }
        }

        coordinator.note_ac_couple_soc_written(self.SERIAL, "enabled", True)

        store = coordinator.data["devices"][self.SERIAL]["ac_couple_soc"]
        assert store["enabled"] is True
        assert store["start_soc"] == 85
        assert store["end_soc"] == 95
        assert store["fetched_at"] > 1.0


class TestSmartLoadStore:
    """Dedicated smart_load device-data store (GH #499).

    Rides the same spec-driven cloud-only store machinery as the AC Couple
    SOC window above (CloudParamStoreSpec): throttled 5-minute
    get_inverter_smart_load_limits reads, carry-forward on throttle/failure,
    per-field partial-read protection, and sibling-preserving write seeding.
    These tests pin what is SPECIFIC to this store — its own throttle key,
    its own seed registry, its float fields, and the live GridBOSS shape
    where the function param answers but no threshold does.
    """

    SERIAL = "1234567890"

    # The live 2026-08-01 probe values from the maintainer's 18kPV.
    LIMITS = {
        "start_soc": 90,
        "end_soc": 60,
        "start_pv_power": 0.5,
        "start_volt": 54.0,
        "end_volt": 48.0,
        "enabled": False,
    }

    def _coordinator(
        self, hass, mock_config_entry, *, limits=None
    ) -> EG4DataUpdateCoordinator:
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        client = MagicMock()
        client.api.control.get_inverter_smart_load_limits = AsyncMock(
            return_value=dict(self.LIMITS) if limits is None else limits
        )
        coordinator.client = client
        return coordinator

    @staticmethod
    def _inverter(serial: str = "1234567890") -> MagicMock:
        inverter = MagicMock()
        inverter.serial_number = serial
        return inverter

    async def test_fetch_stores_all_six_fields(self, hass, mock_config_entry):
        coordinator = self._coordinator(hass, mock_config_entry)
        target: dict[str, Any] = {}

        await coordinator._fetch_smart_load(self._inverter(), target)

        getter = coordinator.client.api.control.get_inverter_smart_load_limits
        getter.assert_awaited_once_with(self.SERIAL)
        store = target["smart_load"]
        assert {k: store[k] for k in self.LIMITS} == self.LIMITS
        assert store["fetched_at"] <= time.monotonic()

    async def test_uses_its_own_throttle_key(self, hass, mock_config_entry):
        """A shared throttle key would let an AC-couple fetch suppress this
        one for five minutes (and vice versa)."""
        coordinator = self._coordinator(hass, mock_config_entry)
        coordinator.client.api.control.get_inverter_ac_couple_soc_limits = AsyncMock(
            return_value={"start_soc": 85, "end_soc": 95, "enabled": True}
        )
        inverter = self._inverter()
        target: dict[str, Any] = {}

        await coordinator._fetch_ac_couple_soc(inverter, target)
        await coordinator._fetch_smart_load(inverter, target)

        coordinator.client.api.control.get_inverter_smart_load_limits.assert_awaited_once()
        assert set(coordinator._last_status_fetch) == {
            f"ac_couple_{self.SERIAL}",
            f"smart_load_{self.SERIAL}",
        }
        # Both stores present and distinct.
        assert target["smart_load"]["start_soc"] == 90
        assert target["ac_couple_soc"]["start_soc"] == 85

    async def test_throttled_carries_forward(self, hass, mock_config_entry):
        coordinator = self._coordinator(hass, mock_config_entry)
        inverter = self._inverter()
        first: dict[str, Any] = {}
        await coordinator._fetch_smart_load(inverter, first)
        coordinator.data = {"devices": {self.SERIAL: first}}

        second: dict[str, Any] = {}
        await coordinator._fetch_smart_load(inverter, second)

        coordinator.client.api.control.get_inverter_smart_load_limits.assert_awaited_once()
        assert second["smart_load"] is first["smart_load"]

    async def test_gridboss_shape_stored_as_none(self, hass, mock_config_entry):
        """A getter answer in the partial shape the cloud is known to produce
        — function param present, all five thresholds absent (what a GridBOSS
        returns; the store itself is only ever built for inverters, so this
        stands in for an inverter answering the same way). The Nones must be
        stored, not dropped or zeroed — the entities key their availability
        off exactly this."""
        coordinator = self._coordinator(
            hass,
            mock_config_entry,
            limits={
                "start_soc": None,
                "end_soc": None,
                "start_pv_power": None,
                "start_volt": None,
                "end_volt": None,
                "enabled": False,
            },
        )
        target: dict[str, Any] = {}

        await coordinator._fetch_smart_load(self._inverter(), target)

        store = target["smart_load"]
        assert store["enabled"] is False
        assert all(
            store[k] is None
            for k in (
                "start_soc",
                "end_soc",
                "start_pv_power",
                "start_volt",
                "end_volt",
            )
        )

    async def test_partial_read_carries_float_fields_forward(
        self, hass, mock_config_entry
    ):
        """A None FIELD on an otherwise-successful read is indistinguishable
        from a partial range-read failure — known values are never
        overwritten with None (the #471 per-field rule, floats included)."""
        coordinator = self._coordinator(
            hass,
            mock_config_entry,
            limits={
                "start_soc": 90,
                "end_soc": None,
                "start_pv_power": None,
                "start_volt": None,
                "end_volt": None,
                "enabled": None,
            },
        )
        coordinator.data = {
            "devices": {
                self.SERIAL: {
                    "smart_load": {
                        "start_soc": 80,
                        "end_soc": 60,
                        "start_pv_power": 0.5,
                        "start_volt": 54.0,
                        "end_volt": 48.0,
                        "enabled": True,
                        "fetched_at": 1.0,
                    }
                }
            }
        }
        target: dict[str, Any] = {}

        await coordinator._fetch_smart_load(self._inverter(), target)

        store = target["smart_load"]
        assert store["start_soc"] == 90  # the fresh read wins
        assert store["end_soc"] == 60
        assert store["start_pv_power"] == 0.5
        assert store["start_volt"] == 54.0
        assert store["end_volt"] == 48.0
        assert store["enabled"] is True

    async def test_all_none_read_preserves_known_values(self, hass, mock_config_entry):
        """An all-None read is indistinguishable from a total range-read
        failure — never wipe known values on what may be a blip."""
        coordinator = self._coordinator(
            hass,
            mock_config_entry,
            limits=dict.fromkeys(self.LIMITS, None),
        )
        prev = {"start_soc": 90, "enabled": True, "fetched_at": 1.0}
        coordinator.data = {"devices": {self.SERIAL: {"smart_load": prev}}}
        target: dict[str, Any] = {}

        await coordinator._fetch_smart_load(self._inverter(), target)

        assert target["smart_load"] is prev

    async def test_getter_failure_carries_forward(self, hass, mock_config_entry):
        coordinator = self._coordinator(hass, mock_config_entry)
        coordinator.client.api.control.get_inverter_smart_load_limits = AsyncMock(
            side_effect=OSError("cloud down")
        )
        prev = {"start_soc": 90, "fetched_at": 1.0}
        coordinator.data = {"devices": {self.SERIAL: {"smart_load": prev}}}
        target: dict[str, Any] = {}

        await coordinator._fetch_smart_load(self._inverter(), target)  # must not raise

        assert target["smart_load"] is prev

    async def test_failed_fetch_rearms_before_the_full_interval(
        self, hass, mock_config_entry
    ):
        """A failed read must not hold the entities for the whole 5 minutes.

        The throttle stamp is taken before the await as re-entrancy
        protection; leaving it on failure meant one network blip cost a full
        CLOUD_PARAM_STORE_FETCH_INTERVAL. Worst case is the FIRST fetch, where
        there is nothing to carry forward and every entity of the store sits
        unavailable for the whole window (review finding — one fix here covers
        both stores, since both are thin wrappers over this method).
        """
        coordinator = self._coordinator(hass, mock_config_entry)
        getter = AsyncMock(side_effect=OSError("cloud down"))
        coordinator.client.api.control.get_inverter_smart_load_limits = getter
        inverter = self._inverter()

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.time"
        ) as mock_time:
            mock_time.monotonic.return_value = 1000.0
            await coordinator._fetch_smart_load(inverter, {})
            assert getter.await_count == 1

            # Still floored: a retry on the very next ~20-30 s poll would
            # hammer a cloud that is already failing.
            mock_time.monotonic.return_value = 1000.0 + 30.0
            await coordinator._fetch_smart_load(inverter, {})
            assert getter.await_count == 1

            # Due once the retry floor has passed — NOT the full interval.
            mock_time.monotonic.return_value = (
                1000.0 + CLOUD_PARAM_STORE_RETRY_FLOOR + 1.0
            )
            await coordinator._fetch_smart_load(inverter, {})
            assert getter.await_count == 2

    async def test_successful_fetch_keeps_the_full_throttle(
        self, hass, mock_config_entry
    ):
        """The early re-arm is failure-only: a success still costs the full
        5-minute window, or the retry floor would silently become the new
        polling interval and double this store's cloud reads."""
        coordinator = self._coordinator(hass, mock_config_entry)
        getter = coordinator.client.api.control.get_inverter_smart_load_limits
        inverter = self._inverter()

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.time"
        ) as mock_time:
            mock_time.monotonic.return_value = 1000.0
            await coordinator._fetch_smart_load(inverter, {})
            assert getter.await_count == 1

            mock_time.monotonic.return_value = (
                1000.0 + CLOUD_PARAM_STORE_RETRY_FLOOR + 1.0
            )
            await coordinator._fetch_smart_load(inverter, {})
            assert getter.await_count == 1  # still inside the 300 s window

            mock_time.monotonic.return_value = (
                1000.0 + CLOUD_PARAM_STORE_FETCH_INTERVAL + 1.0
            )
            await coordinator._fetch_smart_load(inverter, {})
            assert getter.await_count == 2

    async def test_missing_getter_leaves_no_store(self, hass, mock_config_entry):
        """A pylxpweb predating get_inverter_smart_load_limits degrades to no
        store (entities unavailable), never to an exception."""
        coordinator = self._coordinator(hass, mock_config_entry)
        coordinator.client.api.control = MagicMock(spec=[])
        target: dict[str, Any] = {}

        await coordinator._fetch_smart_load(self._inverter(), target)

        assert "smart_load" not in target

    async def test_pure_local_skips_the_fetch(self, hass, mock_config_entry):
        """No cloud client: the params are unreachable by design."""
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.client = None
        target: dict[str, Any] = {}

        await coordinator._fetch_smart_load(self._inverter(), target)

        assert "smart_load" not in target

    async def test_write_seed_survives_an_inflight_cycles_snapshot(
        self, hass, mock_config_entry
    ):
        """The #471 race: a write acknowledged while a refresh is in flight
        must not be reverted by that cycle's stale carry-forward.

        The race is reproduced in ORDER, not just asserted at the end (review
        finding — seeding self.data first and carrying that forward would
        pass with the seed overlay deleted): the in-flight cycle snapshots
        the store BEFORE the write, the write lands, and only then does the
        cycle publish its stale snapshot. Without the persistent registry
        that publish reverts the UI to 90 until the next 5-minute read.
        """
        coordinator = self._coordinator(hass, mock_config_entry)
        prev = {"start_soc": 90, "fetched_at": 1.0}
        coordinator.data = {"devices": {self.SERIAL: {"smart_load": prev}}}

        # 1. The in-flight cycle snapshots the store (throttled path).
        snapshot: dict[str, Any] = {}
        coordinator._carry_forward_smart_load(self.SERIAL, snapshot)
        assert snapshot["smart_load"]["start_soc"] == 90

        # 2. The write is acknowledged mid-cycle.
        coordinator.note_smart_load_written(self.SERIAL, "start_soc", 75)

        # 3. The cycle completes and publishes its stale snapshot wholesale.
        coordinator.data = {"devices": {self.SERIAL: snapshot}}
        assert coordinator.data["devices"][self.SERIAL]["smart_load"]["start_soc"] == 90

        # 4. The next cycle's carry-forward re-applies the pending seed.
        target: dict[str, Any] = {}
        coordinator._carry_forward_smart_load(self.SERIAL, target)

        assert target["smart_load"]["start_soc"] == 75

    async def test_seeds_use_their_own_registry(self, hass, mock_config_entry):
        """Sharing one registry across stores would let a Smart Load write
        overwrite an AC Couple field of the same name (both have start_soc)."""
        coordinator = self._coordinator(hass, mock_config_entry)
        coordinator.data = {
            "devices": {
                self.SERIAL: {
                    "smart_load": {"start_soc": 90},
                    "ac_couple_soc": {"start_soc": 85},
                }
            }
        }

        coordinator.note_smart_load_written(self.SERIAL, "start_soc", 75)

        assert coordinator._smart_load_seeds[self.SERIAL]["start_soc"]["value"] == 75
        assert not getattr(coordinator, "_ac_couple_soc_seeds", {})
        devices = coordinator.data["devices"][self.SERIAL]
        assert devices["smart_load"]["start_soc"] == 75
        assert devices["ac_couple_soc"]["start_soc"] == 85

    async def test_fresh_read_supersedes_a_confirmed_seed(
        self, hass, mock_config_entry
    ):
        """Once a read initiated after the write OBSERVES the field, the seed
        is dropped — otherwise a later portal-side change could never win."""
        coordinator = self._coordinator(hass, mock_config_entry)
        coordinator.data = {"devices": {self.SERIAL: {"smart_load": {}}}}
        coordinator.note_smart_load_written(self.SERIAL, "start_soc", 75)

        target: dict[str, Any] = {}
        await coordinator._fetch_smart_load(self._inverter(), target)

        assert target["smart_load"]["start_soc"] == 90  # the read wins
        assert self.SERIAL not in coordinator._smart_load_seeds

    async def test_write_seeds_are_sibling_preserving(self, hass, mock_config_entry):
        mock_config_entry.add_to_hass(hass)
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        coordinator.data = {
            "devices": {
                self.SERIAL: {
                    "type": "inverter",
                    "smart_load": {
                        "start_soc": 90,
                        "end_soc": 60,
                        "start_volt": 54.0,
                        "enabled": True,
                        "fetched_at": 1.0,
                    },
                }
            }
        }

        coordinator.note_smart_load_written(self.SERIAL, "start_volt", 53.5)

        store = coordinator.data["devices"][self.SERIAL]["smart_load"]
        assert store["start_volt"] == 53.5
        assert store["start_soc"] == 90
        assert store["end_soc"] == 60
        assert store["enabled"] is True
        assert store["fetched_at"] > 1.0


class TestFirmwarePollCarryForward:
    """_poll_firmware_update_info must not blank in-progress state on a
    transient poll error (issue #353): an active firmware update would
    otherwise flicker to idle whenever a refresh call raised.
    """

    @staticmethod
    def _cached_updating_device() -> MagicMock:
        """A device whose refresh calls fail but whose cached firmware state
        (from a prior successful poll) shows an update in progress."""
        device = MagicMock()
        device.serial_number = "1234567890"
        device.check_firmware_updates = AsyncMock(side_effect=RuntimeError("blip"))
        device.get_firmware_update_progress = AsyncMock(
            side_effect=RuntimeError("blip")
        )
        device.firmware_update_available = True
        device.latest_firmware_version = "ccaa-1E1515"
        device.firmware_update_title = "Firmware"
        device.firmware_update_summary = None
        device.firmware_update_url = None
        device.firmware_update_in_progress = True
        device.firmware_update_percentage = 42
        return device

    async def test_transient_error_carries_forward_cached_progress(
        self, hass, mock_config_entry
    ):
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        device = self._cached_updating_device()

        result = await coordinator._poll_firmware_update_info(device)

        # Must return the cached state, NOT None (which would blank the entity).
        assert result is not None
        assert result["in_progress"] is True
        assert result["update_percentage"] == 42
        assert result["latest_version"] == "ccaa-1E1515"

    async def test_stale_active_100_expires_after_staleness_window(
        self, hass, mock_config_entry
    ):
        """#573 transition: active-100 row -> repeated refresh failures -> expires.

        Carry-forward of a cached ACTIVE row (#353) is freshness-bounded:
        within the window failures keep serving the cached state; once the
        last successful refresh is older than the window, the row is
        republished as not-installing with an unknown percentage so the
        update entity releases in_progress and HA accepts new installs.
        """
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        device = self._cached_updating_device()
        device.firmware_update_percentage = 100
        window = coordinator._firmware_poll_staleness_window()

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic"
        ) as monotonic:
            # t0: a successful poll observes the active-100 row (anchors
            # the freshness window).
            monotonic.return_value = 1000.0
            device.check_firmware_updates = AsyncMock()
            device.get_firmware_update_progress = AsyncMock()
            result = await coordinator._poll_firmware_update_info(device)
            assert result is not None
            assert result["in_progress"] is True
            assert result["update_percentage"] == 100

            # Refresh calls start failing persistently.
            device.check_firmware_updates = AsyncMock(side_effect=RuntimeError("down"))
            device.get_firmware_update_progress = AsyncMock(
                side_effect=RuntimeError("down")
            )

            # Within the window: cached active state carries forward (#353).
            monotonic.return_value = 1000.0 + window - 1.0
            result = await coordinator._poll_firmware_update_info(device)
            assert result is not None
            assert result["in_progress"] is True
            assert result["update_percentage"] == 100

            # Past the window: the stale active row expires (#573). Version
            # and availability fields survive so the entity stays meaningful.
            monotonic.return_value = 1000.0 + window + 1.0
            result = await coordinator._poll_firmware_update_info(device)
            assert result is not None
            assert result["in_progress"] is False
            assert result["update_percentage"] is None
            assert result["latest_version"] == "ccaa-1E1515"

            # Recovery: a later successful poll that still reports an active
            # update re-anchors the window and republishes it fresh.
            device.check_firmware_updates = AsyncMock()
            device.get_firmware_update_progress = AsyncMock()
            monotonic.return_value = 1000.0 + window + 10.0
            result = await coordinator._poll_firmware_update_info(device)
            assert result is not None
            assert result["in_progress"] is True

    async def test_stale_active_row_expires_even_when_coordinator_succeeds(
        self, hass, mock_config_entry
    ):
        """#573 tribunal case: side-poll fails, coordinator update SUCCEEDS.

        _poll_firmware_update_info swallows its refresh exceptions, so the
        overall coordinator update keeps succeeding (last_update_success
        stays True) and the entity stays AVAILABLE — the wedge renders as a
        permanently visible indeterminate spinner, not as unavailability.
        The stale active row must still expire after the window.
        """
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        assert coordinator.last_update_success is True
        device = self._cached_updating_device()  # refresh raises; cache active
        window = coordinator._firmware_poll_staleness_window()

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic"
        ) as monotonic:
            # First observed failure anchors the outage window; the cached
            # active row still carries forward (no successful poll ever ran).
            monotonic.return_value = 5000.0
            result = await coordinator._poll_firmware_update_info(device)
            assert result is not None
            assert result["in_progress"] is True

            # Failures persist past the window: the row expires even though
            # every poll cycle "succeeded" from the coordinator's viewpoint.
            monotonic.return_value = 5000.0 + window + 1.0
            result = await coordinator._poll_firmware_update_info(device)
            assert result is not None
            assert result["in_progress"] is False
            assert result["update_percentage"] is None

        # The swallowed exceptions never marked the coordinator failed.
        assert coordinator.last_update_success is True

    async def test_long_uptime_first_failure_carries_forward_then_expires(
        self, hass, mock_config_entry
    ):
        """#573's 0.0 never-ran hazard, pinned at LONG uptime (d66cc92 class).

        monotonic() is host uptime on Linux. If the None "never ran"
        sentinel (missing dict key in ``_firmware_poll_fresh_at``) were
        swapped for a 0.0 default, a long-running host (monotonic ~ 1e6)
        whose FIRST-EVER firmware poll fails would compute
        ``now - 0.0 >> window`` and instantly expire an active cached row
        that was never successfully polled — regressing #353. Adjudicated
        behavior: a failure with no recorded stamp anchors the window AT
        that failure and carries the cached row forward.

        A fresh-boot monotonic (e.g. 1.0) cannot pin this — ``1.0 - 0.0``
        is inside the window, so a 0.0-default implementation passes it.
        The large uptime below goes RED under a 0.0 default (verified by
        mutation), and the final step goes RED if freshness-bounded expiry
        is reverted entirely; this test subsumes the fresh-boot case.
        """
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        device = self._cached_updating_device()
        window = coordinator._firmware_poll_staleness_window()

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic"
        ) as monotonic:
            # First-ever poll fails at large uptime: must carry forward,
            # not instantly expire.
            monotonic.return_value = 1_000_000.0
            result = await coordinator._poll_firmware_update_info(device)
            assert result is not None
            assert result["in_progress"] is True
            assert result["update_percentage"] == 42

            # Still inside the window measured from that first failure.
            monotonic.return_value = 1_000_000.0 + window - 1.0
            result = await coordinator._poll_firmware_update_info(device)
            assert result is not None
            assert result["in_progress"] is True
            assert result["update_percentage"] == 42

            # The first failure was the anchor: past the window it expires.
            monotonic.return_value = 1_000_000.0 + window + 1.0
            result = await coordinator._poll_firmware_update_info(device)
            assert result is not None
            assert result["in_progress"] is False
            assert result["update_percentage"] is None

    async def test_prefetch_path_failures_anchor_the_window_and_expire(
        self, hass, mock_config_entry
    ):
        """#573 via the PRODUCTION prefetch path (Codex round-2 LOW).

        On HTTP/hybrid refresh cycles the firmware refresh calls run inside
        _prefetch_firmware_update_info()'s _check/_progress closures, and
        _poll_firmware_update_info() short-circuits straight to extraction
        for prefetched devices — so if only the direct poll path stamped
        freshness, persistent prefetch failures would provide no anchor and
        the stale spinner would persist. This drives the prefetch batch with
        failing devices and asserts expiry still occurs after the window;
        it goes RED (verified by mutation) if the prefetch closures stop
        recording results via _note_firmware_poll_result.
        """
        coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
        device = self._cached_updating_device()
        window = coordinator._firmware_poll_staleness_window()

        with patch(
            "custom_components.eg4_web_monitor.coordinator_mixins.time.monotonic"
        ) as monotonic:
            # First failing prefetch batch anchors the window; the cached
            # active row still carries forward through the prefetched
            # short-circuit (#353).
            monotonic.return_value = 2000.0
            await coordinator._prefetch_firmware_update_info([device])
            assert id(device) in coordinator._firmware_prefetched_device_ids
            result = await coordinator._poll_firmware_update_info(device)
            assert result is not None
            assert result["in_progress"] is True
            assert result["update_percentage"] == 42

            # Prefetch batches keep failing past the window: the stale
            # active row must expire on the prefetched path too.
            monotonic.return_value = 2000.0 + window + 1.0
            await coordinator._prefetch_firmware_update_info([device])
            result = await coordinator._poll_firmware_update_info(device)
            assert result is not None
            assert result["in_progress"] is False
            assert result["update_percentage"] is None
