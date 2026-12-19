"""Tests for __init__.py (setup and teardown) in EG4 Web Monitor integration."""

import asyncio
import logging
from types import SimpleNamespace

import probatio
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

import homeassistant.helpers.device_registry as dr
import homeassistant.helpers.entity_registry as er
import homeassistant.helpers.issue_registry as ir
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.exceptions import ServiceValidationError
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry, flush_store
from tests.ha_registry import get_registry_device, registry_parent_link

from custom_components.eg4_web_monitor import (
    OTHER_PLATFORMS,
    PLATFORMS,
    SENSOR_PLATFORM,
    async_migrate_entry,
    async_remove_entry,
    async_setup,
    async_setup_entry,
    async_unload_entry,
)
from custom_components.eg4_web_monitor.coordinator_mappings import (
    GRIDBOSS_STATIC_ENTITY_KEYS,
    SMART_PORT_VALIDATED_KEY,
)
from custom_components.eg4_web_monitor import repair_registry
from custom_components.eg4_web_monitor.const import (
    CONF_BASE_URL,
    CONF_CONNECTION_TYPE,
    CONF_DST_SYNC,
    CONF_LIBRARY_DEBUG,
    CONF_PLANT_ID,
    CONF_PLANT_NAME,
    CONF_VERIFY_SSL,
    CONNECTION_TYPE_HTTP,
    DOMAIN,
)


@pytest.fixture
def mock_coordinator():
    """Create a mock coordinator."""
    coordinator = MagicMock()
    coordinator.entry = MagicMock()
    coordinator.entry.entry_id = "test_entry_id"
    coordinator._async_load_pv_string_lifetime_state = AsyncMock()
    coordinator.async_wait_for_missing_parameters = AsyncMock(return_value=True)
    coordinator.async_request_refresh = AsyncMock()
    coordinator.async_shutdown = AsyncMock()
    coordinator.client = MagicMock()
    coordinator.client.close = AsyncMock()
    # Transports are None for HTTP-only connections
    coordinator._modbus_transport = None
    coordinator._dongle_transport = None
    # Add minimal data structure for platforms to work with
    coordinator.data = {
        "devices": {},
        "device_info": {},
        "parameters": {},
    }
    return coordinator


@pytest.fixture
def mock_config_entry(mock_coordinator):
    """Create a mock config entry."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="EG4 Electronics Web Monitor - Test Plant",
        data={
            CONF_CONNECTION_TYPE: CONNECTION_TYPE_HTTP,
            CONF_USERNAME: "test_user",
            CONF_PASSWORD: "test_pass",
            CONF_BASE_URL: "https://monitor.eg4electronics.com",
            CONF_VERIFY_SSL: True,
            CONF_DST_SYNC: True,
            CONF_PLANT_ID: "12345",
            CONF_PLANT_NAME: "Test Plant",
        },
        entry_id="test_entry_id",
    )
    entry.runtime_data = mock_coordinator
    return entry


class TestAsyncSetup:
    """Test async_setup function."""

    @pytest.mark.parametrize(
        ("service", "data", "return_response"),
        [
            ("refresh_data", {"entry_id": []}, False),
            ("reconcile_history", {"lookback_hours": 0}, False),
            ("import_historical_data", {}, False),
            ("fetch_events", {"config_entry": "test", "count": 101}, True),
        ],
    )
    async def test_service_schema_rejects_invalid_input(
        self, hass: HomeAssistant, service, data, return_response
    ):
        """Registered services reject invalid input using HA's validation API."""
        await async_setup(hass, {})

        with pytest.raises(probatio.Invalid):
            await hass.services.async_call(
                DOMAIN,
                service,
                data,
                blocking=True,
                return_response=return_response,
            )

    async def test_setup_registers_service(self, hass: HomeAssistant):
        """Test that setup registers the refresh_data service."""
        result = await async_setup(hass, {})

        assert result is True
        assert hass.services.has_service(DOMAIN, "refresh_data")

    async def test_refresh_service_with_valid_entry_id(
        self, hass: HomeAssistant, mock_config_entry, mock_coordinator
    ):
        """Test refresh service with valid entry_id."""
        # Ensure async methods are AsyncMock
        mock_coordinator.async_config_entry_first_refresh = AsyncMock()

        # Setup integration
        await async_setup(hass, {})

        # Add config entry and set it up properly
        mock_config_entry.add_to_hass(hass)

        # Mock coordinator creation and prevent platform setup
        with (
            patch(
                "custom_components.eg4_web_monitor.EG4DataUpdateCoordinator",
                return_value=mock_coordinator,
            ),
            patch.object(
                hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
            ),
        ):
            # Use HA's setup mechanism to properly manage entry state
            assert await hass.config_entries.async_setup(mock_config_entry.entry_id)

        # Call service
        await hass.services.async_call(
            DOMAIN,
            "refresh_data",
            {"entry_id": "test_entry_id"},
            blocking=True,
        )

        # Verify coordinator was refreshed
        mock_coordinator.async_request_refresh.assert_called_once()

    async def test_refresh_service_with_invalid_entry_id(self, hass: HomeAssistant):
        """Test refresh service raises error for invalid entry_id."""
        await async_setup(hass, {})

        with pytest.raises(ServiceValidationError, match="not found"):
            await hass.services.async_call(
                DOMAIN,
                "refresh_data",
                {"entry_id": "non_existent_id"},
                blocking=True,
            )

    async def test_refresh_service_with_unloaded_entry(
        self, hass: HomeAssistant, mock_config_entry
    ):
        """Test refresh service raises error for unloaded entry."""
        await async_setup(hass, {})

        # Add config entry but don't load it
        mock_config_entry.add_to_hass(hass)
        # State defaults to NOT_LOADED, no need to set it

        with pytest.raises(ServiceValidationError, match="not loaded"):
            await hass.services.async_call(
                DOMAIN,
                "refresh_data",
                {"entry_id": "test_entry_id"},
                blocking=True,
            )

    async def test_refresh_service_without_entry_id_refreshes_all(
        self, hass: HomeAssistant
    ):
        """Test refresh service without entry_id refreshes all coordinators."""
        await async_setup(hass, {})

        # Create multiple mock coordinators
        mock_coord1 = MagicMock()
        mock_coord1.entry = MagicMock()
        mock_coord1.entry.entry_id = "entry_1"
        mock_coord1._async_load_pv_string_lifetime_state = AsyncMock()
        mock_coord1.async_wait_for_missing_parameters = AsyncMock(return_value=True)
        mock_coord1.async_request_refresh = AsyncMock()
        mock_coord1.async_config_entry_first_refresh = AsyncMock()
        mock_coord1.data = {"devices": {}, "device_info": {}, "parameters": {}}
        mock_coord1.api = MagicMock()
        mock_coord1.api.close = AsyncMock()

        mock_coord2 = MagicMock()
        mock_coord2.entry = MagicMock()
        mock_coord2.entry.entry_id = "entry_2"
        mock_coord2._async_load_pv_string_lifetime_state = AsyncMock()
        mock_coord2.async_wait_for_missing_parameters = AsyncMock(return_value=True)
        mock_coord2.async_request_refresh = AsyncMock()
        mock_coord2.async_config_entry_first_refresh = AsyncMock()
        mock_coord2.data = {"devices": {}, "device_info": {}, "parameters": {}}
        mock_coord2.api = MagicMock()
        mock_coord2.api.close = AsyncMock()

        # Create config entries
        entry1 = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_HTTP,
                CONF_USERNAME: "user1",
                CONF_PASSWORD: "pass1",
                CONF_PLANT_ID: "1",
            },
            entry_id="entry_1",
        )
        entry1.add_to_hass(hass)

        entry2 = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_HTTP,
                CONF_USERNAME: "user2",
                CONF_PASSWORD: "pass2",
                CONF_PLANT_ID: "2",
            },
            entry_id="entry_2",
        )
        entry2.add_to_hass(hass)

        # Set up both entries using direct function calls to avoid state conflicts
        with (
            patch(
                "custom_components.eg4_web_monitor.EG4DataUpdateCoordinator",
                side_effect=[mock_coord1, mock_coord2],
            ),
            patch.object(
                hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
            ),
        ):
            # Directly call async_setup_entry for each entry
            assert await async_setup_entry(hass, entry1)
            object.__setattr__(entry1, "state", ConfigEntryState.LOADED)

            assert await async_setup_entry(hass, entry2)
            object.__setattr__(entry2, "state", ConfigEntryState.LOADED)

        # Call service without entry_id
        await hass.services.async_call(
            DOMAIN,
            "refresh_data",
            {},
            blocking=True,
        )

        # Verify both coordinators were refreshed
        mock_coord1.async_request_refresh.assert_called_once()
        mock_coord2.async_request_refresh.assert_called_once()

    async def test_refresh_service_with_no_coordinators(self, hass: HomeAssistant):
        """Test refresh service raises error when no coordinators exist."""
        await async_setup(hass, {})

        with pytest.raises(ServiceValidationError, match="No EG4 coordinators"):
            await hass.services.async_call(
                DOMAIN,
                "refresh_data",
                {},
                blocking=True,
            )


class TestAsyncSetupEntry:
    """Test async_setup_entry function."""

    @patch("custom_components.eg4_web_monitor.EG4DataUpdateCoordinator")
    async def test_setup_entry_success(
        self, mock_coordinator_class, hass: HomeAssistant, mock_config_entry
    ):
        """Test successful setup of config entry."""
        mock_config_entry.add_to_hass(hass)

        # Mock coordinator
        mock_coordinator = MagicMock()
        mock_coordinator._async_load_pv_string_lifetime_state = AsyncMock()
        mock_coordinator.async_wait_for_missing_parameters = AsyncMock(
            return_value=True
        )
        mock_coordinator.async_config_entry_first_refresh = AsyncMock()
        mock_coordinator_class.return_value = mock_coordinator

        # Mock platform setup
        with patch.object(
            hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
        ) as mock_forward:
            result = await async_setup_entry(hass, mock_config_entry)

            assert result is True
            mock_coordinator.async_config_entry_first_refresh.assert_called_once()
            assert mock_config_entry.runtime_data == mock_coordinator
            # Called twice: sensor platform first, then remaining platforms
            assert mock_forward.call_count == 2

    @patch("custom_components.eg4_web_monitor.EG4DataUpdateCoordinator")
    async def test_setup_entry_creates_coordinator_with_correct_params(
        self, mock_coordinator_class, hass: HomeAssistant, mock_config_entry
    ):
        """Test that coordinator is created with correct parameters."""
        mock_config_entry.add_to_hass(hass)

        mock_coordinator = MagicMock()
        mock_coordinator._async_load_pv_string_lifetime_state = AsyncMock()
        mock_coordinator.async_wait_for_missing_parameters = AsyncMock(
            return_value=True
        )
        mock_coordinator.async_config_entry_first_refresh = AsyncMock()
        mock_coordinator_class.return_value = mock_coordinator

        with patch.object(
            hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
        ):
            await async_setup_entry(hass, mock_config_entry)

            # Verify coordinator was created with correct params
            mock_coordinator_class.assert_called_once_with(hass, mock_config_entry)

    @patch("custom_components.eg4_web_monitor.EG4DataUpdateCoordinator")
    async def test_setup_entry_forwards_to_all_platforms(
        self, mock_coordinator_class, hass: HomeAssistant, mock_config_entry
    ):
        """Test that entry setup is forwarded to all platforms."""
        mock_config_entry.add_to_hass(hass)

        mock_coordinator = MagicMock()
        mock_coordinator._async_load_pv_string_lifetime_state = AsyncMock()
        mock_coordinator.async_wait_for_missing_parameters = AsyncMock(
            return_value=True
        )
        mock_coordinator.async_config_entry_first_refresh = AsyncMock()
        mock_coordinator_class.return_value = mock_coordinator

        with patch.object(
            hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
        ) as mock_forward:
            await async_setup_entry(hass, mock_config_entry)

            # Verify all platforms were forwarded across both calls
            all_platforms = []
            for call in mock_forward.call_args_list:
                all_platforms.extend(p.value for p in call[0][1])
            assert "sensor" in all_platforms
            assert "number" in all_platforms
            assert "switch" in all_platforms
            assert "button" in all_platforms
            assert "select" in all_platforms

    @patch("custom_components.eg4_web_monitor.EG4DataUpdateCoordinator")
    async def test_first_refresh_failure_unwinds_coordinator_and_client(
        self, mock_coordinator_class, hass: HomeAssistant, mock_config_entry
    ):
        """A failed initial refresh must not strand setup-owned resources."""
        mock_config_entry.add_to_hass(hass)
        mock_config_entry.runtime_data = None
        coordinator = MagicMock()
        coordinator._async_load_pv_string_lifetime_state = AsyncMock()
        coordinator.async_wait_for_missing_parameters = AsyncMock(return_value=True)
        coordinator.async_config_entry_first_refresh = AsyncMock(
            side_effect=RuntimeError("initial refresh failed")
        )
        coordinator.async_shutdown = AsyncMock()
        coordinator.client = MagicMock()
        coordinator.client.close = AsyncMock()
        mock_coordinator_class.return_value = coordinator

        with (
            patch.object(
                hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
            ) as forward,
            patch.object(
                hass.config_entries, "async_unload_platforms", new=AsyncMock()
            ) as unload,
            pytest.raises(RuntimeError, match="initial refresh failed"),
        ):
            await async_setup_entry(hass, mock_config_entry)

        coordinator.async_shutdown.assert_awaited_once_with()
        coordinator.client.close.assert_awaited_once_with()
        forward.assert_not_awaited()
        unload.assert_not_awaited()
        assert mock_config_entry.runtime_data is None

    @patch("custom_components.eg4_web_monitor.EG4DataUpdateCoordinator")
    async def test_partial_platform_failure_rolls_back_before_shutdown(
        self, mock_coordinator_class, hass: HomeAssistant, mock_config_entry
    ):
        """Partially forwarded platforms are unloaded before resource shutdown."""
        mock_config_entry.add_to_hass(hass)
        mock_config_entry.runtime_data = None
        coordinator = MagicMock()
        coordinator._async_load_pv_string_lifetime_state = AsyncMock()
        coordinator.async_wait_for_missing_parameters = AsyncMock(return_value=True)
        coordinator.async_config_entry_first_refresh = AsyncMock()
        coordinator.async_shutdown = AsyncMock()
        coordinator.client = MagicMock()
        coordinator.client.close = AsyncMock()
        mock_coordinator_class.return_value = coordinator
        calls: list[str] = []

        async def forward_platforms(*_args):
            calls.append("forward")
            if len(calls) == 2:
                raise RuntimeError("platform setup failed")

        async def unload_platforms(*_args):
            calls.append("unload")
            return True

        coordinator.async_shutdown.side_effect = lambda: calls.append("shutdown")
        coordinator.client.close.side_effect = lambda: calls.append("close")

        with (
            patch.object(
                hass.config_entries,
                "async_forward_entry_setups",
                side_effect=forward_platforms,
            ),
            patch.object(
                hass.config_entries,
                "async_forward_entry_unload",
                side_effect=unload_platforms,
            ) as unload,
            pytest.raises(RuntimeError, match="platform setup failed"),
        ):
            await async_setup_entry(hass, mock_config_entry)

        # Both groups were attempted, so every platform is unloaded
        # individually (never-forwarded members tolerate ValueError).
        assert unload.await_count == len(PLATFORMS)
        assert calls == (
            ["forward", "forward"] + ["unload"] * len(PLATFORMS) + ["shutdown", "close"]
        )
        assert mock_config_entry.runtime_data is None

    @pytest.mark.parametrize("loaded", (True, False))
    @patch("custom_components.eg4_web_monitor.EG4DataUpdateCoordinator")
    async def test_controls_are_forwarded_after_the_parameter_wait(
        self, mock_coordinator_class, hass: HomeAssistant, mock_config_entry, loaded
    ):
        """Controls wait (bounded) for the first parameter read (#653).

        Sensors are forwarded first and are not held up; the control
        platforms follow the wait whether or not the read finished in time.
        """
        mock_config_entry.add_to_hass(hass)
        coordinator = MagicMock()
        coordinator._async_load_pv_string_lifetime_state = AsyncMock()
        coordinator.async_config_entry_first_refresh = AsyncMock()
        coordinator.data = {"devices": {}, "device_info": {}, "parameters": {}}
        mock_coordinator_class.return_value = coordinator
        calls: list[object] = []

        async def wait(timeout: float) -> bool:
            calls.append(("wait", timeout))
            return loaded

        async def forward(_entry, platforms):
            calls.append(list(platforms))

        coordinator.async_wait_for_missing_parameters = AsyncMock(side_effect=wait)
        with patch.object(
            hass.config_entries, "async_forward_entry_setups", side_effect=forward
        ):
            assert await async_setup_entry(hass, mock_config_entry)

        assert calls == [
            list(SENSOR_PLATFORM),
            ("wait", 15),
            list(OTHER_PLATFORMS),
        ]

    @patch("custom_components.eg4_web_monitor.EG4DataUpdateCoordinator")
    async def test_parameter_wait_timeout_logs_actual_elapsed_time(
        self, mock_coordinator_class, hass: HomeAssistant, mock_config_entry, caplog
    ):
        """A timeout is visible at INFO with the measured wait duration."""
        mock_config_entry.add_to_hass(hass)
        coordinator = MagicMock()
        coordinator._async_load_pv_string_lifetime_state = AsyncMock()
        coordinator.async_config_entry_first_refresh = AsyncMock()
        coordinator.async_wait_for_missing_parameters = AsyncMock(return_value=False)
        coordinator.data = {"devices": {}, "device_info": {}, "parameters": {}}
        mock_coordinator_class.return_value = coordinator
        with (
            patch(
                "custom_components.eg4_web_monitor.monotonic",
                side_effect=(1.0, 3.5),
                create=True,
            ),
            patch.object(
                hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
            ) as forward,
        ):
            assert await async_setup_entry(hass, mock_config_entry)

        timeouts = [
            record
            for record in caplog.records
            if "adding controls anyway" in record.message
        ]
        assert len(timeouts) == 1
        assert timeouts[0].levelno == logging.INFO
        assert mock_config_entry.title in timeouts[0].message
        assert "2.5s" in timeouts[0].message
        assert [call.args[1] for call in forward.await_args_list] == [
            SENSOR_PLATFORM,
            OTHER_PLATFORMS,
        ]

    @patch("custom_components.eg4_web_monitor.EG4DataUpdateCoordinator")
    async def test_cancelled_platform_setup_also_unwinds(
        self, mock_coordinator_class, hass: HomeAssistant, mock_config_entry
    ):
        """Cancellation follows the same rollback contract as other failures."""
        mock_config_entry.add_to_hass(hass)
        mock_config_entry.runtime_data = None
        coordinator = MagicMock()
        coordinator._async_load_pv_string_lifetime_state = AsyncMock()
        coordinator.async_wait_for_missing_parameters = AsyncMock(return_value=True)
        coordinator.async_config_entry_first_refresh = AsyncMock()
        coordinator.async_shutdown = AsyncMock()
        coordinator.client = MagicMock()
        coordinator.client.close = AsyncMock()
        mock_coordinator_class.return_value = coordinator

        with (
            patch.object(
                hass.config_entries,
                "async_forward_entry_setups",
                new=AsyncMock(side_effect=asyncio.CancelledError),
            ),
            patch.object(
                hass.config_entries,
                "async_forward_entry_unload",
                new=AsyncMock(return_value=True),
            ) as unload,
            pytest.raises(asyncio.CancelledError),
        ):
            await async_setup_entry(hass, mock_config_entry)

        # Only the sensor group was attempted before cancellation.
        unload.assert_awaited_once()
        coordinator.async_shutdown.assert_awaited_once_with()
        coordinator.client.close.assert_awaited_once_with()
        assert mock_config_entry.runtime_data is None

    @patch("custom_components.eg4_web_monitor.EG4DataUpdateCoordinator")
    async def test_cleanup_cancellation_still_closes_client_and_clears_runtime(
        self, mock_coordinator_class, hass: HomeAssistant, mock_config_entry
    ):
        """A second cancellation cannot strand later rollback steps."""
        mock_config_entry.add_to_hass(hass)
        mock_config_entry.runtime_data = None
        coordinator = MagicMock()
        coordinator._platform_setup_started = False
        coordinator._async_load_pv_string_lifetime_state = AsyncMock()
        coordinator.async_wait_for_missing_parameters = AsyncMock(return_value=True)
        coordinator.async_config_entry_first_refresh = AsyncMock(
            side_effect=RuntimeError("initial refresh failed")
        )
        coordinator.async_shutdown = AsyncMock(side_effect=asyncio.CancelledError)
        coordinator.client = MagicMock()
        coordinator.client.close = AsyncMock()
        mock_coordinator_class.return_value = coordinator

        # The cleanup's own cancellation is contained: the ORIGINAL setup
        # failure must reach Home Assistant so ConfigEntryNotReady semantics
        # (SETUP_RETRY) survive a cancelled rollback step.
        with pytest.raises(RuntimeError, match="initial refresh failed"):
            await async_setup_entry(hass, mock_config_entry)

        coordinator.client.close.assert_awaited_once_with()
        assert mock_config_entry.runtime_data is None


class TestLibraryLoggingLifecycle:
    """Regression coverage for process-global pylxpweb logger ownership."""

    @staticmethod
    def _coordinator() -> MagicMock:
        """Build a coordinator double that can be set up and unloaded."""
        coordinator = MagicMock()
        coordinator._async_load_pv_string_lifetime_state = AsyncMock()
        coordinator.async_wait_for_missing_parameters = AsyncMock(return_value=True)
        coordinator.async_config_entry_first_refresh = AsyncMock()
        coordinator.async_shutdown = AsyncMock()
        coordinator.client = None
        coordinator.data = {"devices": {}, "device_info": {}, "parameters": {}}
        return coordinator

    @staticmethod
    def _entry(entry_id: str, *, library_debug: bool) -> MockConfigEntry:
        """Build one independently configurable HTTP entry."""
        return MockConfigEntry(
            domain=DOMAIN,
            title=entry_id,
            entry_id=entry_id,
            data={
                CONF_CONNECTION_TYPE: CONNECTION_TYPE_HTTP,
                CONF_USERNAME: entry_id,
                CONF_PASSWORD: "secret",
                CONF_PLANT_ID: entry_id,
            },
            options={CONF_LIBRARY_DEBUG: library_debug},
        )

    async def test_preferences_compose_and_successful_unload_reconciles(
        self, hass: HomeAssistant
    ) -> None:
        """Any debug owner wins; unloading restores the remaining preference."""
        logger = logging.getLogger("pylxpweb")
        original_level = logger.level
        logger.setLevel(logging.ERROR)
        debug_entry = self._entry("debug_entry", library_debug=True)
        quiet_entry = self._entry("quiet_entry", library_debug=False)
        debug_entry.add_to_hass(hass)
        quiet_entry.add_to_hass(hass)
        debug_coordinator = self._coordinator()
        quiet_coordinator = self._coordinator()

        try:
            with (
                patch(
                    "custom_components.eg4_web_monitor.EG4DataUpdateCoordinator",
                    side_effect=[debug_coordinator, quiet_coordinator],
                ),
                patch.object(
                    hass.config_entries,
                    "async_forward_entry_setups",
                    new=AsyncMock(),
                ),
                patch.object(
                    hass.config_entries,
                    "async_unload_platforms",
                    new=AsyncMock(return_value=True),
                ),
            ):
                assert await async_setup_entry(hass, debug_entry)
                assert logger.level == logging.DEBUG

                # The later quiet entry must not disable the existing owner.
                assert await async_setup_entry(hass, quiet_entry)
                assert logger.level == logging.DEBUG

                assert await async_unload_entry(hass, debug_entry)
                assert logger.level == logging.WARNING

                assert await async_unload_entry(hass, quiet_entry)
                assert logger.level == logging.ERROR
        finally:
            logger.setLevel(original_level)

    async def test_failed_setup_rolls_back_debug_ownership(
        self, hass: HomeAssistant
    ) -> None:
        """An entry that never loads cannot leave process-global DEBUG behind."""
        logger = logging.getLogger("pylxpweb")
        original_level = logger.level
        logger.setLevel(logging.ERROR)
        entry = self._entry("failed_entry", library_debug=True)
        entry.add_to_hass(hass)
        coordinator = self._coordinator()
        coordinator.async_config_entry_first_refresh.side_effect = RuntimeError("boom")

        try:
            with patch(
                "custom_components.eg4_web_monitor.EG4DataUpdateCoordinator",
                return_value=coordinator,
            ):
                with pytest.raises(RuntimeError, match="boom"):
                    await async_setup_entry(hass, entry)
            assert logger.level == logging.ERROR
        finally:
            logger.setLevel(original_level)

    async def test_failed_unload_keeps_loaded_entry_preference(
        self, hass: HomeAssistant
    ) -> None:
        """A platform unload failure leaves the still-loaded owner's level intact."""
        logger = logging.getLogger("pylxpweb")
        original_level = logger.level
        logger.setLevel(logging.ERROR)
        entry = self._entry("loaded_entry", library_debug=True)
        entry.add_to_hass(hass)
        coordinator = self._coordinator()

        try:
            with (
                patch(
                    "custom_components.eg4_web_monitor.EG4DataUpdateCoordinator",
                    return_value=coordinator,
                ),
                patch.object(
                    hass.config_entries,
                    "async_forward_entry_setups",
                    new=AsyncMock(),
                ),
                patch.object(
                    hass.config_entries,
                    "async_unload_platforms",
                    new=AsyncMock(return_value=False),
                ),
            ):
                assert await async_setup_entry(hass, entry)
                assert not await async_unload_entry(hass, entry)
                assert logger.level == logging.DEBUG
        finally:
            logger.setLevel(original_level)


class TestRegistryLifecycleCleanup:
    """Regression coverage for removed serial/plant registry ownership."""

    @staticmethod
    def _seed_device(
        hass: HomeAssistant,
        entry: MockConfigEntry,
        identifier: str,
        *,
        serial_number: str | None = None,
        via_device: tuple[str, str] | None = None,
    ):
        """Create one domain device linked to a config entry."""
        parent_link = (
            registry_parent_link(dr.async_get(hass), via_device, entry.entry_id)
            if via_device is not None
            else {}
        )
        return dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, identifier)},
            name=identifier,
            manufacturer="EG4 Electronics",
            model="Test Device",
            serial_number=serial_number,
            **parent_link,
        )

    @staticmethod
    def _seed_entity(
        hass: HomeAssistant,
        entry: MockConfigEntry,
        device_id: str,
        unique_id: str,
    ):
        """Create one registry entity owned by an entry and device."""
        return er.async_get(hass).async_get_or_create(
            "sensor",
            DOMAIN,
            unique_id,
            config_entry=entry,
            device_id=device_id,
        )

    @staticmethod
    def _coordinator(data: dict, *, plant_id: str | None = None) -> MagicMock:
        """Build a setup-capable coordinator with authoritative first data."""
        coordinator = MagicMock()
        coordinator._async_load_pv_string_lifetime_state = AsyncMock()
        coordinator.async_wait_for_missing_parameters = AsyncMock(return_value=True)
        coordinator.async_config_entry_first_refresh = AsyncMock()
        coordinator.async_shutdown = AsyncMock()
        coordinator.client = None
        coordinator.data = data
        coordinator.plant_id = plant_id
        coordinator.station = None
        return coordinator

    async def test_setup_preserves_device_in_authoritative_station_membership(
        self, hass: HomeAssistant, mock_config_entry
    ) -> None:
        """A transient processing omission cannot delete a cloud station member."""
        mock_config_entry.add_to_hass(hass)
        live = self._seed_device(
            hass, mock_config_entry, "CLOUDLIVE", serial_number="CLOUDLIVE"
        )
        live_entity = self._seed_entity(
            hass, mock_config_entry, live.id, "CLOUDLIVE_output_power"
        )
        coordinator = self._coordinator(
            {
                "station": {"name": "Current"},
                "devices": {},
                "device_info": {},
                "parameters": {},
            },
            plant_id="current",
        )
        coordinator.station = SimpleNamespace(
            all_inverters=[SimpleNamespace(serial_number="CLOUDLIVE")],
            all_mid_devices=[],
        )

        with (
            patch(
                "custom_components.eg4_web_monitor.EG4DataUpdateCoordinator",
                return_value=coordinator,
            ),
            patch.object(
                hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
            ),
        ):
            assert await async_setup_entry(hass, mock_config_entry)

        assert (
            get_registry_device(
                dr.async_get(hass), (DOMAIN, "CLOUDLIVE"), mock_config_entry.entry_id
            )
            is not None
        )
        assert er.async_get(hass).async_get(live_entity.entity_id) is not None

    async def test_empty_refresh_never_prunes_registry(
        self, hass: HomeAssistant, mock_config_entry
    ) -> None:
        """A successful-but-empty device payload is not authoritative (#531 review).

        Zero physical live roots must skip the prune entirely: an empty cloud
        device list on a degraded-but-successful refresh would otherwise
        delete the user's whole device tree and every entity customization.
        """
        mock_config_entry.add_to_hass(hass)
        inverter = self._seed_device(
            hass, mock_config_entry, "1234567890", serial_number="1234567890"
        )
        battery = self._seed_device(
            hass,
            mock_config_entry,
            "1234567890_battery_01",
            via_device=(DOMAIN, "1234567890"),
        )
        entity = self._seed_entity(
            hass, mock_config_entry, inverter.id, "1234567890_output_power"
        )
        coordinator = self._coordinator(
            {
                "station": {"name": "Current"},
                "devices": {},
                "device_info": {},
                "parameters": {},
            },
            plant_id="current",
        )
        coordinator.station = SimpleNamespace(all_inverters=[], all_mid_devices=[])

        with (
            patch(
                "custom_components.eg4_web_monitor.EG4DataUpdateCoordinator",
                return_value=coordinator,
            ),
            patch.object(
                hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
            ),
        ):
            assert await async_setup_entry(hass, mock_config_entry)

        registry = dr.async_get(hass)
        assert (
            get_registry_device(
                registry, (DOMAIN, "1234567890"), mock_config_entry.entry_id
            )
            is not None
        )
        assert registry.async_get(battery.id) is not None
        assert er.async_get(hass).async_get(entity.entity_id) is not None

    async def test_setup_prunes_removed_serial_tree_and_old_station(
        self, hass: HomeAssistant, mock_config_entry
    ) -> None:
        """A successful reconfigure reload removes absent roots and descendants."""
        mock_config_entry.add_to_hass(hass)
        device_registry = dr.async_get(hass)
        entity_registry = er.async_get(hass)

        live = self._seed_device(
            hass, mock_config_entry, "LIVE123", serial_number="LIVE123"
        )
        live_entity = self._seed_entity(
            hass, mock_config_entry, live.id, "LIVE123_output_power"
        )
        stale = self._seed_device(
            hass, mock_config_entry, "STALE123", serial_number="STALE123"
        )
        stale_bank = self._seed_device(
            hass,
            mock_config_entry,
            "STALE123_battery_bank",
            via_device=(DOMAIN, "STALE123"),
        )
        stale_battery = self._seed_device(
            hass,
            mock_config_entry,
            "BAT-STALE",
            via_device=(DOMAIN, "STALE123_battery_bank"),
        )
        stale_entities = [
            self._seed_entity(
                hass, mock_config_entry, stale.id, "STALE123_output_power"
            ),
            self._seed_entity(
                hass,
                mock_config_entry,
                stale_bank.id,
                "STALE123_battery_bank_soc",
            ),
            self._seed_entity(
                hass,
                mock_config_entry,
                stale_battery.id,
                "STALE123_BAT-STALE_soc",
            ),
        ]
        old_station = self._seed_device(hass, mock_config_entry, "station_old")
        old_station_entity = self._seed_entity(
            hass, mock_config_entry, old_station.id, "station_old_name"
        )
        current_station = self._seed_device(hass, mock_config_entry, "station_current")
        current_station_entity = self._seed_entity(
            hass, mock_config_entry, current_station.id, "station_current_name"
        )

        coordinator = self._coordinator(
            {
                "station": {"name": "Current"},
                "devices": {
                    "LIVE123": {
                        "type": "inverter",
                        "model": "Test",
                        "sensors": {},
                        "batteries": {},
                    }
                },
                "device_info": {},
                "parameters": {},
            },
            plant_id="current",
        )
        with (
            patch(
                "custom_components.eg4_web_monitor.EG4DataUpdateCoordinator",
                return_value=coordinator,
            ),
            patch.object(
                hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
            ),
        ):
            assert await async_setup_entry(hass, mock_config_entry)

        assert (
            get_registry_device(
                device_registry, (DOMAIN, "LIVE123"), mock_config_entry.entry_id
            )
            is not None
        )
        assert entity_registry.async_get(live_entity.entity_id) is not None
        assert (
            get_registry_device(
                device_registry, (DOMAIN, "station_current"), mock_config_entry.entry_id
            )
            is not None
        )
        assert entity_registry.async_get(current_station_entity.entity_id) is not None
        for identifier in ("STALE123", "STALE123_battery_bank", "BAT-STALE"):
            assert (
                get_registry_device(
                    device_registry, (DOMAIN, identifier), mock_config_entry.entry_id
                )
                is None
            )
        assert (
            get_registry_device(
                device_registry, (DOMAIN, "station_old"), mock_config_entry.entry_id
            )
            is None
        )
        for entity in (*stale_entities, old_station_entity):
            assert entity_registry.async_get(entity.entity_id) is None

    async def test_setup_detaches_but_preserves_shared_stale_device(
        self, hass: HomeAssistant, mock_config_entry
    ) -> None:
        """Cleanup removes only this entry's ownership from a shared identity."""
        mock_config_entry.add_to_hass(hass)
        other_entry = MockConfigEntry(
            domain=DOMAIN, entry_id="other_entry", data={CONF_PLANT_ID: "other"}
        )
        other_entry.add_to_hass(hass)
        shared = self._seed_device(
            hass, mock_config_entry, "SHARED123", serial_number="SHARED123"
        )
        # Older HA shares one registry row; modern HA scopes it per entry.
        same_shared = self._seed_device(
            hass, other_entry, "SHARED123", serial_number="SHARED123"
        )
        if hasattr(dr, "async_get_device_id_by_identifier"):
            assert same_shared.id != shared.id
        else:
            assert same_shared.id == shared.id
        current_entity = self._seed_entity(
            hass, mock_config_entry, shared.id, "current_shared_power"
        )
        other_entity = self._seed_entity(
            hass, other_entry, same_shared.id, "other_shared_power"
        )
        # At least one live physical root must be present: an empty payload
        # is non-authoritative and skips pruning entirely (liveness floor).
        coordinator = self._coordinator(
            {
                "devices": {"LIVE999": {"type": "inverter"}},
                "device_info": {},
                "parameters": {},
            }
        )

        with (
            patch(
                "custom_components.eg4_web_monitor.EG4DataUpdateCoordinator",
                return_value=coordinator,
            ),
            patch.object(
                hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
            ),
        ):
            assert await async_setup_entry(hass, mock_config_entry)

        surviving = get_registry_device(
            dr.async_get(hass), (DOMAIN, "SHARED123"), other_entry.entry_id
        )
        assert surviving is not None
        assert surviving.config_entry_id == other_entry.entry_id
        assert (
            get_registry_device(
                dr.async_get(hass), (DOMAIN, "SHARED123"), mock_config_entry.entry_id
            )
            is None
        )
        assert er.async_get(hass).async_get(current_entity.entity_id) is None
        assert er.async_get(hass).async_get(other_entity.entity_id) is not None

    async def test_entry_removal_deletes_owned_records_but_not_shared_records(
        self, hass: HomeAssistant, mock_config_entry
    ) -> None:
        """Deleting an entry purges its registry ownership without collateral loss."""
        mock_config_entry.add_to_hass(hass)
        other_entry = MockConfigEntry(
            domain=DOMAIN, entry_id="other_entry", data={CONF_PLANT_ID: "other"}
        )
        other_entry.add_to_hass(hass)
        exclusive = self._seed_device(
            hass, mock_config_entry, "EXCLUSIVE123", serial_number="EXCLUSIVE123"
        )
        exclusive_entity = self._seed_entity(
            hass, mock_config_entry, exclusive.id, "exclusive_power"
        )
        shared = self._seed_device(
            hass, mock_config_entry, "SHARED123", serial_number="SHARED123"
        )
        other_shared = self._seed_device(
            hass, other_entry, "SHARED123", serial_number="SHARED123"
        )
        current_shared_entity = self._seed_entity(
            hass, mock_config_entry, shared.id, "current_shared_power"
        )
        other_shared_entity = self._seed_entity(
            hass, other_entry, other_shared.id, "other_shared_power"
        )
        store = MagicMock()
        store.async_remove = AsyncMock()

        with patch("custom_components.eg4_web_monitor.Store", return_value=store):
            await async_remove_entry(hass, mock_config_entry)

        device_registry = dr.async_get(hass)
        entity_registry = er.async_get(hass)
        assert (
            get_registry_device(
                device_registry, (DOMAIN, "EXCLUSIVE123"), mock_config_entry.entry_id
            )
            is None
        )
        assert entity_registry.async_get(exclusive_entity.entity_id) is None
        surviving = get_registry_device(
            device_registry, (DOMAIN, "SHARED123"), other_entry.entry_id
        )
        assert surviving is not None
        assert surviving.config_entry_id == other_entry.entry_id
        assert (
            get_registry_device(
                device_registry, (DOMAIN, "SHARED123"), mock_config_entry.entry_id
            )
            is None
        )
        assert entity_registry.async_get(current_shared_entity.entity_id) is None
        assert entity_registry.async_get(other_shared_entity.entity_id) is not None


class TestSmartPortCleanupOnReboot:
    """Regression tests for #217: smart-port registry cleanup across restarts.

    The LOCAL-mode first refresh returns static placeholder data without
    smart-port keys.  The setup-time cleanup must NOT treat that as
    authoritative — doing so deleted every smart-port registry entry on each
    reboot and re-created them moments later under NEW registry entry IDs,
    permanently breaking automations pinned to the old entry ID.
    """

    GRIDBOSS_SERIAL = "SYNTH10001"
    # Keys an automation may be pinned to (port 1 = active smart load)
    ACTIVE_KEYS = ("smart_load1_power_l1", "smart_load1_power", "smart_load_power")
    # Per-mode key for a genuinely inactive port: adopted as that port's
    # sensor (the port sensor sync disables it), never deleted
    STALE_KEY = "ac_couple2_power_l1"
    # Cross-port total for a mode no port is in: the cleanup removes it
    STALE_TOTAL_KEY = "ac_couple_power"
    # Non-smart-port GridBOSS sensor (must never be touched)
    PLAIN_KEY = "grid_power"

    def _assert_stale_port_adopted_and_total_removed(self, registry, seeded):
        """Setup adopted the inactive port's per-mode entry as that port's
        sensor (same registry entry; never deleted); the cleanup removed the
        total for a mode no port is in."""
        adopted = registry.async_get(seeded[self.STALE_KEY].entity_id)
        assert adopted is not None
        assert adopted.id == seeded[self.STALE_KEY].id
        assert adopted.unique_id == f"{self.GRIDBOSS_SERIAL}_smart_port2_power_l1"
        assert registry.async_get(seeded[self.STALE_TOTAL_KEY].entity_id) is None

    def _seed_registry(self, hass, entry):
        """Pre-create registry entries as they exist after a previous session."""
        registry = er.async_get(hass)
        entries = {}
        for key in (
            *self.ACTIVE_KEYS,
            self.STALE_KEY,
            self.STALE_TOTAL_KEY,
            self.PLAIN_KEY,
        ):
            entries[key] = registry.async_get_or_create(
                "sensor",
                DOMAIN,
                f"{self.GRIDBOSS_SERIAL}_{key}",
                config_entry=entry,
            )
        return entries

    def _static_data(self):
        """Coordinator data as returned by the LOCAL static first refresh."""
        return {
            "devices": {
                self.GRIDBOSS_SERIAL: {
                    "type": "gridboss",
                    "serial": self.GRIDBOSS_SERIAL,
                    "model": "GridBOSS",
                    "sensors": {k: None for k in GRIDBOSS_STATIC_ENTITY_KEYS},
                    "binary_sensors": {},
                }
            },
            "device_info": {},
            "parameters": {},
        }

    def _authoritative_data(self):
        """Coordinator data after a real poll (port 1 active, others unused).

        Carries the per-cycle validation marker the filter writes on a
        fresh, complete good status read.
        """
        sensors: dict = {k: None for k in GRIDBOSS_STATIC_ENTITY_KEYS}
        sensors.update(
            {
                "smart_port1_status": "smart_load",
                "smart_port2_status": "unused",
                "smart_port3_status": "unused",
                "smart_port4_status": "unused",
                SMART_PORT_VALIDATED_KEY: True,
                "smart_load1_power_l1": 120.0,
                "smart_load1_power_l2": 80.0,
                "smart_load1_power": 200.0,
                "smart_load_power": 200.0,
                "grid_power": 1500.0,
            }
        )
        return {
            "devices": {
                self.GRIDBOSS_SERIAL: {
                    "type": "gridboss",
                    "serial": self.GRIDBOSS_SERIAL,
                    "model": "GridBOSS",
                    "sensors": sensors,
                    "binary_sensors": {},
                }
            },
            "device_info": {},
            "parameters": {},
        }

    async def _setup_with_data(self, hass, entry, data):
        """Run async_setup_entry with a mock coordinator holding given data."""
        mock_coordinator = MagicMock()
        mock_coordinator._async_load_pv_string_lifetime_state = AsyncMock()
        mock_coordinator.async_wait_for_missing_parameters = AsyncMock(
            return_value=True
        )
        mock_coordinator.async_config_entry_first_refresh = AsyncMock()
        mock_coordinator.data = data
        with (
            patch(
                "custom_components.eg4_web_monitor.EG4DataUpdateCoordinator",
                return_value=mock_coordinator,
            ),
            patch.object(
                hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
            ),
        ):
            assert await async_setup_entry(hass, entry)
        return mock_coordinator

    @staticmethod
    def _smart_port_deferred(coordinator):
        """Return the deferred smart-port cleanup listener, if registered.

        async_setup_entry also registers the family-resolution recleanup
        listener (#563), so these tests must select the smart-port callback
        by identity rather than by call count.
        """
        matches = [
            call.args[0]
            for call in coordinator.async_add_listener.call_args_list
            if getattr(call.args[0], "__name__", "")
            == "_async_deferred_smart_port_cleanup"
        ]
        assert len(matches) <= 1
        return matches[0] if matches else None

    async def test_static_first_refresh_preserves_registry_entries(
        self, hass: HomeAssistant, mock_config_entry
    ):
        """Static (non-authoritative) data must not remove any registry entry."""
        mock_config_entry.add_to_hass(hass)
        seeded = self._seed_registry(hass, mock_config_entry)

        coordinator = await self._setup_with_data(
            hass, mock_config_entry, self._static_data()
        )

        registry = er.async_get(hass)
        for key, entry in seeded.items():
            current = registry.async_get(entry.entity_id)
            assert current is not None, f"{key} was removed during static setup"
            # Same registry entry ID => automations pinned to it stay valid
            assert current.id == entry.id

        # Cleanup deferred: the smart-port listener was registered (alongside
        # the family-resolution recleanup listener, #563)
        assert self._smart_port_deferred(coordinator) is not None

    async def test_deferred_cleanup_preserves_active_and_removes_stale_total(
        self, hass: HomeAssistant, mock_config_entry
    ):
        """When real data arrives, a stale total goes; everything else keeps its ID."""
        mock_config_entry.add_to_hass(hass)
        seeded = self._seed_registry(hass, mock_config_entry)

        coordinator = await self._setup_with_data(
            hass, mock_config_entry, self._static_data()
        )
        deferred_cleanup = self._smart_port_deferred(coordinator)
        unsub = coordinator.async_add_listener.return_value

        # First real poll lands: port 1 active, port 2 unused (the filter
        # wrote the validation marker during that poll)
        coordinator.data = self._authoritative_data()
        deferred_cleanup()

        registry = er.async_get(hass)
        for key in self.ACTIVE_KEYS:
            current = registry.async_get(seeded[key].entity_id)
            assert current is not None, f"active key {key} was removed"
            assert current.id == seeded[key].id, f"registry ID churned for {key}"
        assert registry.async_get(seeded[self.PLAIN_KEY].entity_id) is not None
        self._assert_stale_port_adopted_and_total_removed(registry, seeded)

        # Listener unsubscribed after authoritative cleanup; re-firing is a no-op
        unsub.assert_called_once()
        deferred_cleanup()
        unsub.assert_called_once()

    async def test_deferred_cleanup_waits_while_data_stays_static(
        self, hass: HomeAssistant, mock_config_entry
    ):
        """An offline GridBOSS (no real poll yet) must defer cleanup forever."""
        mock_config_entry.add_to_hass(hass)
        seeded = self._seed_registry(hass, mock_config_entry)

        coordinator = await self._setup_with_data(
            hass, mock_config_entry, self._static_data()
        )
        deferred_cleanup = self._smart_port_deferred(coordinator)
        unsub = coordinator.async_add_listener.return_value

        # Coordinator updates but the GridBOSS data is still the static shape
        deferred_cleanup()
        deferred_cleanup()

        registry = er.async_get(hass)
        for key, entry in seeded.items():
            assert registry.async_get(entry.entity_id) is not None, f"{key} removed"
        unsub.assert_not_called()

    async def test_authoritative_first_refresh_cleans_immediately(
        self, hass: HomeAssistant, mock_config_entry
    ):
        """Cloud-style real first refresh cleans stale keys without a listener."""
        mock_config_entry.add_to_hass(hass)
        seeded = self._seed_registry(hass, mock_config_entry)

        coordinator = await self._setup_with_data(
            hass, mock_config_entry, self._authoritative_data()
        )

        registry = er.async_get(hass)
        for key in self.ACTIVE_KEYS:
            current = registry.async_get(seeded[key].entity_id)
            assert current is not None, f"active key {key} was removed"
            assert current.id == seeded[key].id
        assert registry.async_get(seeded[self.PLAIN_KEY].entity_id) is not None
        self._assert_stale_port_adopted_and_total_removed(registry, seeded)

        # No pending GridBOSS serials => no deferred smart-port listener (the
        # family-resolution recleanup listener, #563, is always registered)
        assert self._smart_port_deferred(coordinator) is None

    async def test_suspect_status_skip_defers_cleanup(
        self, hass: HomeAssistant, mock_config_entry
    ):
        """Status labels WITHOUT the validation marker must defer cleanup.

        _filter_unused_smart_port_sensors() writes smart_port*_status labels
        even on its skip-filtering path for suspect reads — but then the
        dynamic power keys may be missing for genuinely active ports (LOCAL
        strips None values before the filter).  Treating those labels as
        authoritative would still nuke automation-pinned registry entries
        (codex r1 HIGH).
        """
        mock_config_entry.add_to_hass(hass)
        seeded = self._seed_registry(hass, mock_config_entry)

        # Status keys present (skip path wrote labels), no dynamic keys at
        # all, and — critically — NO validation marker for this cycle.
        data = self._static_data()
        data["devices"][self.GRIDBOSS_SERIAL]["sensors"].update(
            {f"smart_port{p}_status": "unused" for p in range(1, 5)}
        )
        coordinator = await self._setup_with_data(hass, mock_config_entry, data)

        registry = er.async_get(hass)
        for key, entry in seeded.items():
            current = registry.async_get(entry.entity_id)
            assert current is not None, f"{key} removed on suspect-status data"
            assert current.id == entry.id
        assert self._smart_port_deferred(coordinator) is not None

    async def test_cached_fallback_cycle_defers_cleanup(
        self, hass: HomeAssistant, mock_config_entry
    ):
        """A cached-fallback cycle (no FRESH good read) must defer cleanup.

        When the current status read is corrupt, the filter substitutes the
        session-cached statuses and filters with them — but the cache can be
        stale (port reconfigured since the last good read), so the resulting
        dynamic key set is not proof of the real port configuration.  Only a
        cycle with a fresh, complete good read carries the validation marker
        (codex r2 HIGH).
        """
        mock_config_entry.add_to_hass(hass)
        seeded = self._seed_registry(hass, mock_config_entry)

        # Authoritative-SHAPED data (status labels + dynamic keys) but
        # without the per-cycle validation marker, exactly what a
        # cached-fallback cycle produces.
        data = self._authoritative_data()
        del data["devices"][self.GRIDBOSS_SERIAL]["sensors"][SMART_PORT_VALIDATED_KEY]
        coordinator = await self._setup_with_data(hass, mock_config_entry, data)

        registry = er.async_get(hass)
        for key, entry in seeded.items():
            current = registry.async_get(entry.entity_id)
            assert current is not None, f"{key} removed on cached-fallback data"
            assert current.id == entry.id
        assert self._smart_port_deferred(coordinator) is not None


class TestAsyncUnloadEntry:
    """Test async_unload_entry function."""

    async def test_unload_entry_success(
        self, hass: HomeAssistant, mock_config_entry, mock_coordinator
    ):
        """Test successful unload of config entry."""
        mock_config_entry.add_to_hass(hass)

        with patch.object(
            hass.config_entries,
            "async_unload_platforms",
            new=AsyncMock(return_value=True),
        ) as mock_unload:
            result = await async_unload_entry(hass, mock_config_entry)

            assert result is True
            mock_unload.assert_called_once()
            mock_coordinator.async_shutdown.assert_called_once()
            mock_coordinator.client.close.assert_called_once()

    async def test_unload_entry_failure(
        self, hass: HomeAssistant, mock_config_entry, mock_coordinator
    ):
        """Test failed unload of config entry."""
        mock_config_entry.add_to_hass(hass)

        with patch.object(
            hass.config_entries,
            "async_unload_platforms",
            new=AsyncMock(return_value=False),
        ) as mock_unload:
            result = await async_unload_entry(hass, mock_config_entry)

            assert result is False
            mock_unload.assert_called_once()
            # Client should not be closed if unload failed
            mock_coordinator.client.close.assert_not_called()

    async def test_unload_entry_cleans_up_api(
        self, hass: HomeAssistant, mock_config_entry, mock_coordinator
    ):
        """Test that client connection is closed on unload."""
        mock_config_entry.add_to_hass(hass)

        with patch.object(
            hass.config_entries,
            "async_unload_platforms",
            new=AsyncMock(return_value=True),
        ):
            await async_unload_entry(hass, mock_config_entry)

            # Verify client close was called
            mock_coordinator.client.close.assert_called_once()

    async def test_unload_entry_unloads_all_platforms(
        self, hass: HomeAssistant, mock_config_entry
    ):
        """Test that all platforms are unloaded."""
        mock_config_entry.add_to_hass(hass)

        with patch.object(
            hass.config_entries,
            "async_unload_platforms",
            new=AsyncMock(return_value=True),
        ) as mock_unload:
            await async_unload_entry(hass, mock_config_entry)

            # Verify all platforms were unloaded
            call_args = mock_unload.call_args
            platforms = call_args[0][1]
            assert "sensor" in [p.value for p in platforms]
            assert "number" in [p.value for p in platforms]
            assert "switch" in [p.value for p in platforms]
            assert "button" in [p.value for p in platforms]
            assert "select" in [p.value for p in platforms]


class TestAsyncRemoveEntry:
    """Test config-entry removal cleanup."""

    async def test_remove_entry_deletes_pv_lifetime_store(
        self, hass: HomeAssistant, mock_config_entry
    ):
        """Deleting an entry removes its persisted cloud lifetime floors."""
        mock_config_entry.add_to_hass(hass)
        store = MagicMock()
        store.async_remove = AsyncMock()

        with patch(
            "custom_components.eg4_web_monitor.Store", return_value=store
        ) as store_class:
            await async_remove_entry(hass, mock_config_entry)

        store_class.assert_called_once_with(
            hass,
            1,
            "eg4_web_monitor_pv_string_lifetime_test_entry_id",
        )
        store.async_remove.assert_awaited_once_with()

    async def test_remove_entry_deletes_the_clock_store(
        self, hass: HomeAssistant, mock_config_entry, hass_storage
    ):
        """#728: the observe-only clock Store goes with its entry."""
        mock_config_entry.add_to_hass(hass)
        key = f"eg4_web_monitor_clock_{mock_config_entry.entry_id}"
        hass_storage[key] = {
            "version": 1,
            "minor_version": 1,
            "key": key,
            "data": {"members": {}},
        }
        pv_store = MagicMock()
        pv_store.async_remove = AsyncMock()
        with patch("custom_components.eg4_web_monitor.Store", return_value=pv_store):
            await async_remove_entry(hass, mock_config_entry)
        await hass.async_block_till_done()
        assert key not in hass_storage


class TestAsyncMigrateEntry:
    """Test async_migrate_entry function."""

    async def test_migrate_v1_modbus_to_v3(self, hass: HomeAssistant):
        """Version 1 local entries pass through both migrations atomically."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=1,
            data={
                "connection_type": "modbus",
                "inverter_serial": "1234567890",
                "inverter_family": "EG4_HYBRID",
                "modbus_host": "192.168.1.100",
                "modbus_port": 502,
                "modbus_unit_id": 1,
            },
            entry_id="test_modbus_entry",
        )
        entry.add_to_hass(hass)

        result = await async_migrate_entry(hass, entry)

        assert result is True
        assert entry.version == 3
        assert entry.data["connection_type"] == "local"
        assert "local_transports" in entry.data
        assert len(entry.data["local_transports"]) == 1

        transport = entry.data["local_transports"][0]
        assert transport["transport_type"] == "modbus_tcp"
        assert transport["serial"] == "1234567890"
        assert transport["host"] == "192.168.1.100"

    async def test_migrate_v1_dongle_to_v3(self, hass: HomeAssistant):
        """Version 1 dongle entries pass through both migrations atomically."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=1,
            data={
                "connection_type": "dongle",
                "inverter_serial": "9876543210",
                "inverter_family": "LXP",
                "dongle_host": "192.168.1.200",
                "dongle_port": 8000,
                "dongle_serial": "DONGLE123",
            },
            entry_id="test_dongle_entry",
        )
        entry.add_to_hass(hass)

        result = await async_migrate_entry(hass, entry)

        assert result is True
        assert entry.version == 3
        assert entry.data["connection_type"] == "local"
        assert "local_transports" in entry.data

        transport = entry.data["local_transports"][0]
        assert transport["transport_type"] == "wifi_dongle"
        assert transport["serial"] == "9876543210"
        assert transport["host"] == "192.168.1.200"
        assert transport["dongle_serial"] == "DONGLE123"

    async def test_migrate_v1_http_to_canonical_identity(self, hass: HomeAssistant):
        """Version 1 cloud data receives the canonical account+plant identity."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=1,
            data={
                "connection_type": "http",
                CONF_USERNAME: "user@example.com",
                CONF_PASSWORD: "secret",
                CONF_PLANT_ID: "12345",
            },
            entry_id="test_http_entry",
            unique_id="legacy_http_entry",
        )
        entry.add_to_hass(hass)

        result = await async_migrate_entry(hass, entry)

        assert result is True
        assert entry.version == 3
        assert entry.data["connection_type"] == "http"
        assert entry.data[CONF_USERNAME] == "user@example.com"
        assert entry.data[CONF_PLANT_ID] == "12345"
        assert entry.unique_id == "user@example.com_12345"

    async def test_migrate_v2_local_preserves_identity(self, hass: HomeAssistant):
        """Local-only entries advance without speculative identity changes."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=2,
            data={
                "connection_type": "local",
                "local_transports": [
                    {
                        "transport_type": "modbus_tcp",
                        "serial": "1234567890",
                        "host": "192.168.1.100",
                    }
                ],
            },
            entry_id="test_v2_entry",
            unique_id="local_existing_installation",
        )
        entry.add_to_hass(hass)

        result = await async_migrate_entry(hass, entry)

        assert result is True
        assert entry.version == 3
        assert entry.unique_id == "local_existing_installation"

    async def test_migrate_v2_hybrid_to_canonical_identity(self, hass: HomeAssistant):
        """A lone legacy hybrid entry drops the mode-specific ID prefix."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=2,
            data={
                "connection_type": "hybrid",
                CONF_USERNAME: "user@example.com",
                CONF_PASSWORD: "secret",
                CONF_PLANT_ID: 12345,
                "local_transports": [{"serial": "1234567890"}],
            },
            entry_id="test_hybrid_entry",
            unique_id="hybrid_user@example.com_12345",
        )
        entry.add_to_hass(hass)

        result = await async_migrate_entry(hass, entry)

        assert result is True
        assert entry.version == 3
        assert entry.data[CONF_PLANT_ID] == "12345"
        assert entry.unique_id == "user@example.com_12345"

    async def test_migration_keeps_existing_canonical_owner_and_rejects_duplicate(
        self, hass: HomeAssistant
    ):
        """Migration order cannot let a legacy hybrid displace its HTTP owner."""
        owner = MockConfigEntry(
            domain=DOMAIN,
            version=2,
            data={
                "connection_type": "http",
                CONF_USERNAME: "user@example.com",
                CONF_PASSWORD: "owner-secret",
                CONF_PLANT_ID: "12345",
                "local_transports": [],
            },
            entry_id="canonical_owner",
            unique_id="user@example.com_12345",
        )
        duplicate = MockConfigEntry(
            domain=DOMAIN,
            version=2,
            data={
                "connection_type": "hybrid",
                CONF_USERNAME: "user@example.com",
                CONF_PASSWORD: "duplicate-secret",
                CONF_PLANT_ID: "12345",
                "local_transports": [{"serial": "1234567890"}],
            },
            entry_id="legacy_duplicate",
            unique_id="hybrid_user@example.com_12345",
        )
        owner.add_to_hass(hass)
        duplicate.add_to_hass(hass)
        duplicate_data = dict(duplicate.data)

        # Exercise the hazardous order: the non-canonical entry migrates first.
        assert await async_migrate_entry(hass, duplicate) is False
        assert duplicate.version == 2
        assert duplicate.unique_id == "hybrid_user@example.com_12345"
        assert dict(duplicate.data) == duplicate_data

        assert await async_migrate_entry(hass, owner) is True
        assert owner.version == 3
        assert owner.unique_id == "user@example.com_12345"

    async def test_migration_elects_oldest_owner_when_no_canonical_id_exists(
        self, hass: HomeAssistant
    ):
        """Equivalent legacy IDs converge on one deterministic, non-destructive owner."""
        oldest = MockConfigEntry(
            domain=DOMAIN,
            version=2,
            data={
                "connection_type": "hybrid",
                CONF_USERNAME: "user@example.com",
                CONF_PASSWORD: "oldest-secret",
                CONF_PLANT_ID: "12345",
                "local_transports": [{"serial": "1111111111"}],
            },
            entry_id="000_oldest",
            unique_id="legacy_a_user@example.com_12345",
        )
        newest = MockConfigEntry(
            domain=DOMAIN,
            version=2,
            data={
                "connection_type": "hybrid",
                CONF_USERNAME: "user@example.com",
                CONF_PASSWORD: "newest-secret",
                CONF_PLANT_ID: "12345",
                "local_transports": [{"serial": "2222222222"}],
            },
            entry_id="111_newest",
            unique_id="legacy_b_user@example.com_12345",
        )
        oldest.add_to_hass(hass)
        newest.add_to_hass(hass)
        newest_data = dict(newest.data)

        # Exercise reverse setup order; ownership is based on creation time.
        assert await async_migrate_entry(hass, newest) is False
        assert newest.version == 2
        assert dict(newest.data) == newest_data

        assert await async_migrate_entry(hass, oldest) is True
        assert oldest.version == 3
        assert oldest.unique_id == "user@example.com_12345"

    async def test_migrate_future_version_fails(self, hass: HomeAssistant):
        """Test that migration from future version fails."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=99,
            data={"connection_type": "http"},
            entry_id="test_future_entry",
        )
        entry.add_to_hass(hass)

        result = await async_migrate_entry(hass, entry)

        assert result is False

    def _cloud_conflict_pair(
        self, hass: HomeAssistant
    ) -> tuple[MockConfigEntry, MockConfigEntry]:
        """Build an established canonical owner and a losing duplicate (both v2)."""
        owner = MockConfigEntry(
            domain=DOMAIN,
            version=2,
            title="Owner Cloud Plant",
            data={
                "connection_type": "http",
                CONF_USERNAME: "user@example.com",
                CONF_PASSWORD: "owner-secret",
                CONF_PLANT_ID: "12345",
                "local_transports": [],
            },
            entry_id="canonical_owner",
            unique_id="user@example.com_12345",
        )
        duplicate = MockConfigEntry(
            domain=DOMAIN,
            version=2,
            title="Duplicate Cloud Plant",
            data={
                "connection_type": "hybrid",
                CONF_USERNAME: "user@example.com",
                CONF_PASSWORD: "duplicate-secret",
                CONF_PLANT_ID: "12345",
                "local_transports": [{"serial": "1234567890"}],
            },
            entry_id="legacy_duplicate",
            unique_id="hybrid_user@example.com_12345",
        )
        owner.add_to_hass(hass)
        duplicate.add_to_hass(hass)
        return owner, duplicate

    async def test_duplicate_conflict_creates_repair_issue(self, hass: HomeAssistant):
        """A blocked duplicate migration raises a stable, non-fixable ERROR Repair."""
        owner, duplicate = self._cloud_conflict_pair(hass)

        assert await async_migrate_entry(hass, duplicate) is False

        issue = ir.async_get(hass).async_get_issue(
            DOMAIN,
            repair_registry.repair_issue_id(
                hass, f"duplicate_cloud_entry_{duplicate.entry_id}"
            ),
        )
        assert issue is not None
        assert issue.is_fixable is False
        assert issue.severity == ir.IssueSeverity.ERROR
        assert issue.translation_key == "duplicate_cloud_entry"
        # The guidance names both entries and the canonical cloud identity.
        assert issue.translation_placeholders == {
            "entry_title": "Duplicate Cloud Plant",
            "owner_title": "Owner Cloud Plant",
            "unique_id": "user@example.com_12345",
        }

    async def test_duplicate_repair_leaves_losing_entry_unchanged(
        self, hass: HomeAssistant
    ):
        """Raising the Repair must not mutate the losing entry (non-destructive)."""
        _owner, duplicate = self._cloud_conflict_pair(hass)
        before = dict(duplicate.data)

        assert await async_migrate_entry(hass, duplicate) is False

        assert duplicate.version == 2
        assert duplicate.unique_id == "hybrid_user@example.com_12345"
        assert dict(duplicate.data) == before
        assert duplicate.options == {}
        # The user-visible Repair still exists despite the entry being untouched.
        assert (
            ir.async_get(hass).async_get_issue(
                DOMAIN,
                repair_registry.repair_issue_id(
                    hass, f"duplicate_cloud_entry_{duplicate.entry_id}"
                ),
            )
            is not None
        )

    async def test_duplicate_repair_dedupes_on_repeat(self, hass: HomeAssistant):
        """Repeated failed migrations keep exactly one private Repair."""
        _owner, duplicate = self._cloud_conflict_pair(hass)
        assert await async_migrate_entry(hass, duplicate) is False
        issue_id = repair_registry.repair_issue_id(
            hass, f"duplicate_cloud_entry_{duplicate.entry_id}"
        )
        assert await async_migrate_entry(hass, duplicate) is False

        registry = ir.async_get(hass)
        eg4_issues = [key for key in registry.issues if key[0] == DOMAIN]
        assert eg4_issues == [(DOMAIN, issue_id)]

    async def test_successful_migration_after_conflict_removal_dismisses_repair(
        self, hass: HomeAssistant
    ):
        """Removing the conflict lets the entry migrate and clears its Repair."""
        owner, duplicate = self._cloud_conflict_pair(hass)
        assert await async_migrate_entry(hass, duplicate) is False
        issue_id = repair_registry.repair_issue_id(
            hass, f"duplicate_cloud_entry_{duplicate.entry_id}"
        )
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

        # User resolves the conflict by removing the owning duplicate.
        await hass.config_entries.async_remove(owner.entry_id)

        assert await async_migrate_entry(hass, duplicate) is True
        assert duplicate.version == 3
        assert duplicate.unique_id == "user@example.com_12345"
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None

    async def test_removing_losing_entry_dismisses_repair(self, hass: HomeAssistant):
        """Removing the losing entry — the Repair's advised recovery — clears it."""
        _owner, duplicate = self._cloud_conflict_pair(hass)
        assert await async_migrate_entry(hass, duplicate) is False
        issue_id = repair_registry.repair_issue_id(
            hass, f"duplicate_cloud_entry_{duplicate.entry_id}"
        )
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

        # Delete the losing entry through the real Home Assistant removal path.
        await hass.config_entries.async_remove(duplicate.entry_id)

        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None

    async def test_duplicate_repair_reconstructed_after_registry_reload(
        self, hass: HomeAssistant, hass_storage
    ):
        """The conflict reconstructs private UI details after a registry reload."""
        _owner, duplicate = self._cloud_conflict_pair(hass)
        assert await async_migrate_entry(hass, duplicate) is False
        issue_id = repair_registry.repair_issue_id(
            hass, f"duplicate_cloud_entry_{duplicate.entry_id}"
        )

        registry = ir.async_get(hass)
        await flush_store(registry._store)

        # Simulate a restart: a fresh registry restores issues from storage.
        reloaded = ir.IssueRegistry(hass)
        await reloaded.async_load()

        issue = reloaded.async_get_issue(DOMAIN, issue_id)
        assert issue is None or issue.active is False
        hass.data[ir.DATA_REGISTRY] = reloaded
        ir.async_get.cache_clear()
        assert await async_migrate_entry(hass, duplicate) is False
        issue = reloaded.async_get_issue(DOMAIN, issue_id)
        assert issue is not None
        assert issue.active is True
        assert issue.severity == ir.IssueSeverity.ERROR
        assert issue.translation_key == "duplicate_cloud_entry"
