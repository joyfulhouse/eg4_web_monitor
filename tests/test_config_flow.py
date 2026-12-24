"""Test config flow for EG4 Web Monitor integration."""

from unittest.mock import AsyncMock, patch

import pytest

from homeassistant import config_entries, data_entry_flow
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor._config_flow.discovery import detect_grid_type
from custom_components.eg4_web_monitor._config_flow.helpers import timezone_observes_dst
from custom_components.eg4_web_monitor.endpoint_bus import EndpointOwnerInUseError
from custom_components.eg4_web_monitor.const import (
    CONF_BASE_URL,
    CONF_CONNECTION_TYPE,
    CONF_DST_SYNC,
    CONF_LIBRARY_DEBUG,
    CONF_LOCAL_TRANSPORTS,
    CONF_PLANT_ID,
    CONF_PLANT_NAME,
    CONF_VERIFY_SSL,
    CONNECTION_TYPE_HTTP,
    DEFAULT_BASE_URL,
    DOMAIN,
)
from pylxpweb.exceptions import (
    LuxpowerAPIError as EG4APIError,
    LuxpowerAuthError as EG4AuthError,
    LuxpowerConnectionError as EG4ConnectionError,
)


# ====================
# DST Detection Tests
# ====================


class TestTimezoneObservesDst:
    """Tests for the timezone_observes_dst helper function."""

    def test_dst_timezone_returns_true(self):
        """Test that timezones with DST return True."""
        assert timezone_observes_dst("America/New_York") is True
        assert timezone_observes_dst("America/Los_Angeles") is True
        assert timezone_observes_dst("America/Chicago") is True
        assert timezone_observes_dst("America/Denver") is True

    def test_european_dst_timezone_returns_true(self):
        """Test that European timezones with DST return True."""
        assert timezone_observes_dst("Europe/London") is True
        assert timezone_observes_dst("Europe/Paris") is True
        assert timezone_observes_dst("Europe/Berlin") is True

    def test_southern_hemisphere_dst_timezone_returns_true(self):
        """Test that Southern Hemisphere timezones with DST return True."""
        assert timezone_observes_dst("Australia/Sydney") is True
        assert timezone_observes_dst("Australia/Melbourne") is True
        assert timezone_observes_dst("Pacific/Auckland") is True
        assert timezone_observes_dst("America/Santiago") is True

    def test_countries_that_abolished_dst_return_false(self):
        """Test that countries that recently abolished DST return False."""
        assert timezone_observes_dst("America/Sao_Paulo") is False
        assert timezone_observes_dst("Europe/Moscow") is False
        assert timezone_observes_dst("Europe/Istanbul") is False

    def test_non_dst_timezone_returns_false(self):
        """Test that timezones without DST return False."""
        assert timezone_observes_dst("UTC") is False
        assert timezone_observes_dst("America/Phoenix") is False
        assert timezone_observes_dst("Asia/Tokyo") is False
        assert timezone_observes_dst("Asia/Shanghai") is False
        assert timezone_observes_dst("Asia/Singapore") is False

    def test_none_timezone_returns_false(self):
        """Test that None timezone returns False."""
        assert timezone_observes_dst(None) is False

    def test_empty_timezone_returns_false(self):
        """Test that empty string timezone returns False."""
        assert timezone_observes_dst("") is False

    def test_invalid_timezone_returns_false(self):
        """Test that invalid timezone names return False."""
        assert timezone_observes_dst("Invalid/Timezone") is False
        assert timezone_observes_dst("Not_A_Timezone") is False


@pytest.fixture
def hass_with_dst_timezone(hass: HomeAssistant):
    """Set up HA with a timezone that observes DST."""
    hass.config.time_zone = "America/New_York"
    return hass


@pytest.fixture
def hass_with_non_dst_timezone(hass: HomeAssistant):
    """Set up HA with a timezone that does NOT observe DST."""
    hass.config.time_zone = "UTC"
    return hass


@pytest.fixture(autouse=True)
def mock_setup_entry():
    """Mock async_setup_entry and platform setups to prevent integration setup.

    Config flow tests trigger entry creation which calls async_setup_entry and creates
    aiohttp ClientSession instances. These spawn background threads that cause cleanup
    errors during test teardown. Mocking prevents thread creation while still allowing
    tests to validate configuration logic.
    """
    with (
        patch(
            "custom_components.eg4_web_monitor.async_setup_entry",
            new=AsyncMock(return_value=True),
        ),
        patch(
            "homeassistant.config_entries.ConfigEntries.async_setup",
            new=AsyncMock(return_value=True),
        ),
        patch(
            "custom_components.eg4_web_monitor.coordinator.EG4DataUpdateCoordinator._should_refresh_parameters",
            return_value=False,
        ),
    ):
        yield


def _mock_luxpower_client(stations=None, side_effect=None):
    """Create patched LuxpowerClient and Station.load_all context manager.

    Args:
        stations: List of mock Station objects to return from load_all.
        side_effect: Exception to raise from Station.load_all.
    """
    load_all_kwargs = (
        {"side_effect": side_effect} if side_effect else {"return_value": stations}
    )
    client_patch = patch(
        "custom_components.eg4_web_monitor._config_flow.LuxpowerClient"
    )
    station_patch = patch(
        "pylxpweb.devices.Station.load_all",
        new=AsyncMock(**load_all_kwargs),
    )

    class _Combined:
        def __enter__(self_inner):
            mock_client_class = client_patch.__enter__()
            station_patch.__enter__()
            mock_instance = AsyncMock()
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=None)
            mock_client_class.return_value = mock_instance
            return mock_client_class

        def __exit__(self_inner, *args):
            station_patch.__exit__(*args)
            client_patch.__exit__(*args)

    return _Combined()


@pytest.fixture
def mock_api():
    """Create a mock for LuxpowerClient with multiple plants."""
    from tests.conftest import create_mock_station

    stations = [
        create_mock_station("123", "Test Plant 1"),
        create_mock_station("456", "Test Plant 2"),
    ]
    with _mock_luxpower_client(stations=stations):
        yield None


@pytest.fixture
def mock_api_single_plant():
    """Create a mock for LuxpowerClient with a single plant."""
    from tests.conftest import create_mock_station

    with _mock_luxpower_client(stations=[create_mock_station("123", "Test Plant")]):
        yield None


async def _init_and_select_cloud(hass: HomeAssistant):
    """Init flow and navigate through the user menu to cloud_credentials."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] == data_entry_flow.FlowResultType.MENU
    assert result["step_id"] == "user"

    # Select cloud path from menu
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "cloud_credentials"},
    )
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "cloud_credentials"
    return result


async def test_cloud_credentials_schema_error_uses_ha_validation(hass: HomeAssistant):
    """HA handles missing required credentials before invoking cloud login."""
    result = await _init_and_select_cloud(hass)

    with patch(
        "custom_components.eg4_web_monitor._config_flow.LuxpowerClient"
    ) as client:
        with pytest.raises(data_entry_flow.InvalidData) as error:
            await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_USERNAME: "test@example.com"}
            )

    assert error.value.path == [CONF_PASSWORD]
    client.assert_not_called()


async def test_user_flow_success_multiple_plants(hass: HomeAssistant, mock_api):
    """Test successful user flow with multiple plants."""
    result = await _init_and_select_cloud(hass)

    # Submit credentials
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_USERNAME: "test@example.com",
            CONF_PASSWORD: "testpassword",
            CONF_BASE_URL: DEFAULT_BASE_URL,
            CONF_VERIFY_SSL: True,
        },
    )

    # Should proceed to station selection
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "cloud_station"

    # Select plant
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_PLANT_ID: "123"},
    )

    # After station selection, should show cloud_add_local menu
    assert result["type"] == data_entry_flow.FlowResultType.MENU
    assert result["step_id"] == "cloud_add_local"

    # Finish without adding local devices
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "cloud_finish"},
    )

    # Should create entry
    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["title"] == "EG4 Electronics - Test Plant 1"
    assert result["data"][CONF_CONNECTION_TYPE] == CONNECTION_TYPE_HTTP
    assert result["data"][CONF_USERNAME] == "test@example.com"
    assert result["data"][CONF_PLANT_ID] == "123"
    assert result["data"][CONF_PLANT_NAME] == "Test Plant 1"
    assert result["data"][CONF_LOCAL_TRANSPORTS] == []

    await hass.async_block_till_done()


async def test_user_flow_success_single_plant(
    hass: HomeAssistant, mock_api_single_plant
):
    """Test successful user flow with single plant (auto-select)."""
    result = await _init_and_select_cloud(hass)

    # Submit credentials - should auto-select single plant
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_USERNAME: "test@example.com",
            CONF_PASSWORD: "testpassword",
            CONF_BASE_URL: DEFAULT_BASE_URL,
            CONF_VERIFY_SSL: True,
        },
    )

    # Should show cloud_add_local menu (single plant auto-selected)
    assert result["type"] == data_entry_flow.FlowResultType.MENU
    assert result["step_id"] == "cloud_add_local"

    # Finish without local devices
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "cloud_finish"},
    )

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PLANT_ID] == "123"
    assert result["data"][CONF_PLANT_NAME] == "Test Plant"
    assert result["data"][CONF_CONNECTION_TYPE] == CONNECTION_TYPE_HTTP


async def _test_cloud_error(hass, exception, expected_error):
    """Test cloud credential flow with a specific error."""
    with _mock_luxpower_client(side_effect=exception):
        result = await _init_and_select_cloud(hass)

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: "test@example.com",
                CONF_PASSWORD: "testpassword",
                CONF_BASE_URL: DEFAULT_BASE_URL,
                CONF_VERIFY_SSL: True,
            },
        )

        assert result["type"] == data_entry_flow.FlowResultType.FORM
        assert result["step_id"] == "cloud_credentials"
        assert result["errors"] == {"base": expected_error}


async def test_user_flow_invalid_auth(hass: HomeAssistant):
    """Test flow with invalid authentication."""
    await _test_cloud_error(hass, EG4AuthError("Invalid credentials"), "invalid_auth")


async def test_user_flow_cannot_connect(hass: HomeAssistant):
    """Test flow with connection error."""
    await _test_cloud_error(
        hass, EG4ConnectionError("Cannot connect"), "cannot_connect"
    )


async def test_user_flow_api_error(hass: HomeAssistant):
    """Test flow with API error."""
    await _test_cloud_error(hass, EG4APIError("API Error"), "cannot_connect")


async def test_user_flow_unknown_exception(hass: HomeAssistant):
    """Test flow with unexpected exception."""
    await _test_cloud_error(hass, Exception("Unexpected"), "unknown")


async def test_user_flow_error_recovery(hass: HomeAssistant, mock_api_single_plant):
    """Test user can recover from errors and complete flow."""
    # First attempt - invalid auth
    with _mock_luxpower_client(side_effect=EG4AuthError("Invalid credentials")):
        result = await _init_and_select_cloud(hass)

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: "test@example.com",
                CONF_PASSWORD: "wrongpassword",
                CONF_BASE_URL: DEFAULT_BASE_URL,
                CONF_VERIFY_SSL: True,
            },
        )

        assert result["type"] == data_entry_flow.FlowResultType.FORM
        assert result["errors"] == {"base": "invalid_auth"}

    # Second attempt - success (uses mock_api_single_plant fixture)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_USERNAME: "test@example.com",
            CONF_PASSWORD: "correctpassword",
            CONF_BASE_URL: DEFAULT_BASE_URL,
            CONF_VERIFY_SSL: True,
        },
    )

    # Should show cloud_add_local menu
    assert result["type"] == data_entry_flow.FlowResultType.MENU
    assert result["step_id"] == "cloud_add_local"

    # Finish
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "cloud_finish"},
    )
    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY


async def test_user_flow_already_configured(hass: HomeAssistant, mock_api):
    """Test flow aborts if already configured."""
    MockConfigEntry(
        version=1,
        domain=DOMAIN,
        title="EG4 Electronics - Test Plant 1",
        data={
            CONF_CONNECTION_TYPE: CONNECTION_TYPE_HTTP,
            CONF_USERNAME: "test@example.com",
            CONF_PASSWORD: "testpassword",
            CONF_BASE_URL: DEFAULT_BASE_URL,
            CONF_VERIFY_SSL: True,
            CONF_DST_SYNC: True,
            CONF_LIBRARY_DEBUG: False,
            CONF_PLANT_ID: "123",
            CONF_PLANT_NAME: "Test Plant 1",
            CONF_LOCAL_TRANSPORTS: [],
        },
        source=config_entries.SOURCE_USER,
        unique_id="test@example.com_123",
    ).add_to_hass(hass)

    result = await _init_and_select_cloud(hass)

    # Submit credentials
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_USERNAME: "test@example.com",
            CONF_PASSWORD: "testpassword",
            CONF_BASE_URL: DEFAULT_BASE_URL,
            CONF_VERIFY_SSL: True,
        },
    )

    # Should show station selection (multiple plants)
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "cloud_station"

    # Select the same plant that's already configured
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_PLANT_ID: "123"},
    )

    # Aborts at station selection, naming the owning entry, before the user
    # spends time adding devices that Finish Setup could never save (#725).
    assert result["type"] == data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "station_already_configured"
    assert (
        result["description_placeholders"]["entry_title"]
        == "EG4 Electronics - Test Plant 1"
    )


async def test_user_flow_rejects_legacy_hybrid_for_same_cloud_plant(
    hass: HomeAssistant, mock_api
):
    """A stale mode-prefixed ID must not bypass canonical plant ownership."""
    MockConfigEntry(
        version=2,
        domain=DOMAIN,
        title="EG4 Electronics - Test Plant 1",
        data={
            CONF_CONNECTION_TYPE: "hybrid",
            CONF_USERNAME: "test@example.com",
            CONF_PASSWORD: "testpassword",
            CONF_BASE_URL: DEFAULT_BASE_URL,
            CONF_VERIFY_SSL: True,
            CONF_DST_SYNC: True,
            CONF_PLANT_ID: "123",
            CONF_PLANT_NAME: "Test Plant 1",
            CONF_LOCAL_TRANSPORTS: [
                {
                    "transport_type": "modbus_tcp",
                    "serial": "1234567890",
                    "host": "192.168.1.100",
                    "port": 502,
                }
            ],
        },
        source=config_entries.SOURCE_USER,
        unique_id="hybrid_test@example.com_123",
    ).add_to_hass(hass)

    result = await _init_and_select_cloud(hass)
    result = await _submit_cloud_credentials(hass, result)
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "cloud_station"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PLANT_ID: "123"}
    )

    assert result["type"] == data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "station_already_configured"


async def test_plant_selection_flow(hass: HomeAssistant, mock_api):
    """Test plant selection step."""
    result = await _init_and_select_cloud(hass)

    # Submit credentials
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_USERNAME: "test@example.com",
            CONF_PASSWORD: "testpassword",
            CONF_BASE_URL: DEFAULT_BASE_URL,
            CONF_VERIFY_SSL: True,
        },
    )

    # Should show station selection
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "cloud_station"

    # Select second plant
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_PLANT_ID: "456"},
    )

    # cloud_add_local menu
    assert result["type"] == data_entry_flow.FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "cloud_finish"},
    )

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PLANT_ID] == "456"
    assert result["data"][CONF_PLANT_NAME] == "Test Plant 2"


# =====================================================================
# Issue #275 regression: the API returns station ids as INT, but the HA
# frontend submits the selected option as a STRING. These tests mirror
# production exactly (int station ids + string form submissions).
# =====================================================================


@pytest.fixture
def mock_api_int_ids():
    """Mock LuxpowerClient with multiple plants using int ids (real API shape)."""
    from tests.conftest import create_mock_station

    stations = [
        create_mock_station(12345, "Plant A"),
        create_mock_station(67890, "Plant B"),
    ]
    with _mock_luxpower_client(stations=stations):
        yield None


async def _submit_cloud_credentials(hass: HomeAssistant, result):
    """Submit valid cloud credentials on the cloud_credentials form."""
    return await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_USERNAME: "test@example.com",
            CONF_PASSWORD: "testpassword",
            CONF_BASE_URL: DEFAULT_BASE_URL,
            CONF_VERIFY_SSL: True,
        },
    )


async def test_multi_station_string_submission_with_int_station_ids(
    hass: HomeAssistant, mock_api_int_ids
):
    """Selecting a station must accept the string value the frontend submits (#275)."""
    result = await _init_and_select_cloud(hass)
    result = await _submit_cloud_credentials(hass, result)

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "cloud_station"

    # The HA frontend serializes the selected option as a string
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_PLANT_ID: "67890"},
    )

    assert result["type"] == data_entry_flow.FlowResultType.MENU
    assert result["step_id"] == "cloud_add_local"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "cloud_finish"},
    )

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PLANT_ID] == "67890"
    assert isinstance(result["data"][CONF_PLANT_ID], str)
    assert result["data"][CONF_PLANT_NAME] == "Plant B"
    # Unique ID must match the pre-fix format (f-string over the plant id)
    assert result["result"].unique_id == "test@example.com_67890"

    await hass.async_block_till_done()


async def test_single_station_auto_select_with_int_station_id(hass: HomeAssistant):
    """Single-station auto-select must store the plant id as a string (#275)."""
    from tests.conftest import create_mock_station

    with _mock_luxpower_client(stations=[create_mock_station(12345, "Solo Plant")]):
        result = await _init_and_select_cloud(hass)
        result = await _submit_cloud_credentials(hass, result)

        # Single plant is auto-selected; no station form shown
        assert result["type"] == data_entry_flow.FlowResultType.MENU
        assert result["step_id"] == "cloud_add_local"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"next_step_id": "cloud_finish"},
        )

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PLANT_ID] == "12345"
    assert isinstance(result["data"][CONF_PLANT_ID], str)
    assert result["data"][CONF_PLANT_NAME] == "Solo Plant"
    assert result["result"].unique_id == "test@example.com_12345"

    await hass.async_block_till_done()


async def test_duplicate_station_aborts_for_entry_created_before_fix(
    hass: HomeAssistant, mock_api_int_ids
):
    """Unique IDs must be stable: entries created pre-fix still deduplicate (#275).

    Pre-fix entries could store CONF_PLANT_ID as an int (auto-select path) with a
    unique_id built via f-string. Selecting the same station post-fix must still
    abort as already configured, proving the unique_id derivation is unchanged.
    """
    MockConfigEntry(
        version=1,
        domain=DOMAIN,
        title="EG4 Electronics - Plant A",
        data={
            CONF_CONNECTION_TYPE: CONNECTION_TYPE_HTTP,
            CONF_USERNAME: "test@example.com",
            CONF_PASSWORD: "testpassword",
            CONF_BASE_URL: DEFAULT_BASE_URL,
            CONF_VERIFY_SSL: True,
            CONF_DST_SYNC: True,
            # Stored as int by pre-fix versions (single-station auto-select)
            CONF_PLANT_ID: 12345,
            CONF_PLANT_NAME: "Plant A",
            CONF_LOCAL_TRANSPORTS: [],
        },
        source=config_entries.SOURCE_USER,
        unique_id="test@example.com_12345",
    ).add_to_hass(hass)

    result = await _init_and_select_cloud(hass)
    result = await _submit_cloud_credentials(hass, result)

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "cloud_station"

    # Select the already-configured station (frontend submits a string)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_PLANT_ID: "12345"},
    )

    assert result["type"] == data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "station_already_configured"


async def test_flow_with_custom_base_url(hass: HomeAssistant, mock_api_single_plant):
    """Test flow with custom base URL."""
    result = await _init_and_select_cloud(hass)

    # Submit credentials with custom URL
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_USERNAME: "test@example.com",
            CONF_PASSWORD: "testpassword",
            CONF_BASE_URL: "https://custom.eg4.com",
            CONF_VERIFY_SSL: False,
        },
    )

    # cloud_add_local menu
    assert result["type"] == data_entry_flow.FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "cloud_finish"},
    )

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_BASE_URL] == "https://custom.eg4.com"
    assert result["data"][CONF_VERIFY_SSL] is False


async def test_no_login_before_server_is_chosen(hass: HomeAssistant):
    """A Luxpower login must not reach EG4's server because of a default (#856)."""
    with _mock_luxpower_client() as client:
        result = await _init_and_select_cloud(hass)
        with pytest.raises(data_entry_flow.InvalidData) as error:
            await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_USERNAME: "test@example.com", CONF_PASSWORD: "testpassword"},
            )

    assert error.value.path == [CONF_BASE_URL]
    client.assert_not_called()


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("https://monitor.eg4electronics.com", "https://monitor.eg4electronics.com"),
        ("https://us.luxpowertek.com", "https://us.luxpowertek.com"),
        ("https://eu.luxpowertek.com", "https://eu.luxpowertek.com"),
        (" https://portal.example.com:8443/ ", "https://portal.example.com:8443"),
        ("portal.example.com", "https://portal.example.com"),
    ],
)
async def test_chosen_server_is_used_and_stored(
    hass: HomeAssistant, typed: str, stored: str
):
    """The login goes to the chosen server, and the entry keeps it."""
    from tests.conftest import create_mock_station

    with _mock_luxpower_client(
        stations=[create_mock_station("123", "Test Plant")]
    ) as client:
        result = await _init_and_select_cloud(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: "test@example.com",
                CONF_PASSWORD: "testpassword",
                CONF_BASE_URL: typed,
            },
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "cloud_finish"}
        )

    client.assert_called_once()
    assert client.call_args.kwargs["base_url"] == stored
    assert client.call_args.kwargs["verify_ssl"] is True
    assert result["data"][CONF_BASE_URL] == stored
    assert result["title"] == "EG4 Electronics - Test Plant"


@pytest.mark.parametrize(
    "server",
    [
        "http://us.luxpowertek.com",
        " HTTP://us.luxpowertek.com",
        "http:/us.luxpowertek.com",
        "ftp://us.luxpowertek.com",
        "https://",
        "https://us.luxpowertek.com:port",
        "",
    ],
)
async def test_server_without_https_is_refused(hass: HomeAssistant, server: str):
    """An address that would send the login unencrypted never gets a client."""
    with _mock_luxpower_client() as client:
        result = await _init_and_select_cloud(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: "test@example.com",
                CONF_PASSWORD: "testpassword",
                CONF_BASE_URL: server,
            },
        )

    assert result["step_id"] == "cloud_credentials"
    assert result["errors"] == {CONF_BASE_URL: "server_not_https"}
    client.assert_not_called()


# ================================
# DST Sync Default Behavior Tests
# ================================


async def test_dst_sync_default_true_for_dst_timezone(
    hass_with_dst_timezone: HomeAssistant, mock_api_single_plant
):
    """Test DST sync defaults to True when HA timezone observes DST."""
    hass = hass_with_dst_timezone

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] == data_entry_flow.FlowResultType.MENU

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "cloud_credentials"},
    )

    # Submit credentials without explicitly setting DST sync
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_USERNAME: "test@example.com",
            CONF_PASSWORD: "testpassword",
            CONF_BASE_URL: DEFAULT_BASE_URL,
            CONF_VERIFY_SSL: True,
        },
    )

    # cloud_add_local menu
    assert result["type"] == data_entry_flow.FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "cloud_finish"},
    )

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_DST_SYNC] is True


async def test_dst_sync_default_false_for_non_dst_timezone(
    hass_with_non_dst_timezone: HomeAssistant, mock_api_single_plant
):
    """Test DST sync defaults to False when HA timezone does NOT observe DST."""
    hass = hass_with_non_dst_timezone

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] == data_entry_flow.FlowResultType.MENU

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "cloud_credentials"},
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_USERNAME: "test@example.com",
            CONF_PASSWORD: "testpassword",
            CONF_BASE_URL: DEFAULT_BASE_URL,
            CONF_VERIFY_SSL: True,
        },
    )

    # cloud_add_local menu
    assert result["type"] == data_entry_flow.FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "cloud_finish"},
    )

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_DST_SYNC] is False


async def test_user_can_override_dst_sync_default(
    hass_with_non_dst_timezone: HomeAssistant, mock_api_single_plant
):
    """Test user can explicitly set DST sync to True even in non-DST timezone."""
    hass = hass_with_non_dst_timezone

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "cloud_credentials"},
    )

    # User explicitly enables DST sync
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_USERNAME: "test@example.com",
            CONF_PASSWORD: "testpassword",
            CONF_BASE_URL: DEFAULT_BASE_URL,
            CONF_VERIFY_SSL: True,
            CONF_DST_SYNC: True,
        },
    )

    # cloud_add_local menu
    assert result["type"] == data_entry_flow.FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "cloud_finish"},
    )

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_DST_SYNC] is True


# =====================================================
# LOCAL DEVICE FLOW TESTS
# =====================================================


def _make_discovered_device(
    serial="1234567890",
    model="FlexBOSS21",
    family="EG4_HYBRID",
    device_type_code=10284,
    firmware_version="1.0.0",
    is_gridboss=False,
    pv_power=1500.0,
    battery_soc=65,
    parallel_master_slave=0,
):
    """Create a DiscoveredDevice for use in tests."""
    from custom_components.eg4_web_monitor._config_flow.discovery import (
        DiscoveredDevice,
    )

    return DiscoveredDevice(
        serial=serial,
        model=model,
        family=family,
        device_type_code=device_type_code,
        firmware_version=firmware_version,
        is_gridboss=is_gridboss,
        pv_power=pv_power,
        battery_soc=battery_soc,
        parallel_master_slave=parallel_master_slave,
    )


async def _init_and_select_local(hass: HomeAssistant):
    """Init flow and navigate through the user menu to local_device_type."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] == data_entry_flow.FlowResultType.MENU
    assert result["step_id"] == "user"

    # Select local path from menu
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"next_step_id": "local_device_type"},
    )
    assert result["type"] == data_entry_flow.FlowResultType.MENU
    assert result["step_id"] == "local_device_type"
    return result


# =====================================================
# async_step_local_device_type
# =====================================================


class TestLocalDeviceTypeMenu:
    """Tests for the local device type selection menu."""

    async def test_local_device_type_shows_menu(self, hass: HomeAssistant):
        """Test local_device_type shows menu with correct options."""
        result = await _init_and_select_local(hass)
        assert result["type"] == data_entry_flow.FlowResultType.MENU
        assert result["step_id"] == "local_device_type"
        assert "local_modbus" in result["menu_options"]
        assert "local_dongle" in result["menu_options"]
        assert "local_serial" in result["menu_options"]
        assert "network_scan_config" in result["menu_options"]


@pytest.mark.parametrize(
    ("step_name", "discovery_name", "user_input"),
    [
        (
            "local_modbus",
            "discover_modbus_device",
            {"modbus_host": "gateway.example.invalid", "modbus_port": 1502},
        ),
        (
            "local_dongle",
            "discover_dongle_device",
            {
                "dongle_host": "gateway.example.invalid",
                "dongle_port": 18000,
                "dongle_serial": "SYNTH10001",
                "inverter_serial": "SYNTH00001",
            },
        ),
        (
            "local_serial",
            "discover_serial_device",
            {"serial_port": "loop://synthetic"},
        ),
        (
            "reconfigure_add_modbus",
            "discover_modbus_device",
            {"modbus_host": "gateway.example.invalid", "modbus_port": 1502},
        ),
        (
            "reconfigure_add_dongle",
            "discover_dongle_device",
            {
                "dongle_host": "gateway.example.invalid",
                "dongle_port": 18000,
                "dongle_serial": "SYNTH10001",
                "inverter_serial": "SYNTH00001",
            },
        ),
        (
            "reconfigure_add_serial",
            "discover_serial_device",
            {"serial_port": "loop://synthetic"},
        ),
    ],
)
async def test_owned_endpoint_discovery_maps_to_redacted_form_error(
    hass: HomeAssistant,
    step_name: str,
    discovery_name: str,
    user_input: dict[str, object],
) -> None:
    from custom_components.eg4_web_monitor._config_flow import EG4ConfigFlow

    flow = EG4ConfigFlow()
    flow.hass = hass
    with (
        patch(
            f"custom_components.eg4_web_monitor._config_flow.{discovery_name}",
            new=AsyncMock(side_effect=EndpointOwnerInUseError("redacted")),
        ),
        patch(
            "custom_components.eg4_web_monitor._config_flow.serial_ports.async_scan_serial_ports",
            new=AsyncMock(return_value=[]),
        ),
    ):
        result = await getattr(flow, f"async_step_{step_name}")(user_input)

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["errors"] == {"base": "endpoint_in_use"}


@pytest.mark.parametrize("step_name", ["local_modbus", "reconfigure_add_modbus"])
async def test_standalone_battery_discovery_shows_supported_path(
    hass: HomeAssistant,
    step_name: str,
) -> None:
    """A battery response points users to #176 instead of reporting a timeout."""
    from custom_components.eg4_web_monitor._config_flow import EG4ConfigFlow
    from custom_components.eg4_web_monitor._config_flow.discovery import (
        StandaloneBatteryDetectedError,
    )

    flow = EG4ConfigFlow()
    flow.hass = hass
    with patch(
        "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
        new=AsyncMock(side_effect=StandaloneBatteryDetectedError("eg4_slave")),
    ):
        result = await getattr(flow, f"async_step_{step_name}")(
            {"modbus_host": "192.0.2.10", "modbus_port": 502, "modbus_unit_id": 3}
        )

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["errors"] == {"base": "standalone_battery_not_supported"}


# =====================================================
# async_step_local_modbus
# =====================================================


class TestLocalModbusFlow:
    """Tests for the Modbus TCP local device configuration flow."""

    async def test_modbus_success(self, hass: HomeAssistant):
        """Test successful Modbus device discovery and entry creation."""
        device = _make_discovered_device()

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(return_value=device),
        ):
            result = await _init_and_select_local(hass)

            # Select Modbus from local device type menu
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_modbus"

            # Submit Modbus config
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )

            # Should show grid type form
            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_device_confirmed"

            # Submit grid type
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"grid_type": "split_phase"},
            )
            assert result["step_id"] == "local_device_added"

            # Finish without cloud
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_finish"},
            )
            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_finish"

            # Provide station name
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"station_name": "My Solar Setup"},
            )

            assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
            assert result["title"] == "EG4 Electronics - My Solar Setup"
            assert result["data"][CONF_CONNECTION_TYPE] == "local"
            assert len(result["data"][CONF_LOCAL_TRANSPORTS]) == 1

            transport = result["data"][CONF_LOCAL_TRANSPORTS][0]
            assert transport["transport_type"] == "modbus_tcp"
            assert transport["serial"] == "1234567890"
            assert transport["host"] == "192.168.1.100"
            assert transport["port"] == 502

    async def test_modbus_timeout_error(self, hass: HomeAssistant):
        """Test Modbus connection timeout shows appropriate error."""
        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(side_effect=TimeoutError("Connection timed out")),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_modbus"
            assert result["errors"] == {"base": "modbus_timeout"}

    async def test_modbus_connection_refused(self, hass: HomeAssistant):
        """Test Modbus connection refused shows appropriate error."""
        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(side_effect=OSError("Connection refused")),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_modbus"
            assert result["errors"] == {"base": "modbus_connection_failed"}

    async def test_modbus_unknown_error(self, hass: HomeAssistant):
        """Test Modbus unexpected error shows unknown error."""
        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(side_effect=RuntimeError("Unexpected")),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_modbus"
            assert result["errors"] == {"base": "unknown"}

    async def test_modbus_duplicate_transport(self, hass: HomeAssistant):
        """Test duplicate host:port is rejected."""
        device1 = _make_discovered_device(serial="1111111111")
        device2 = _make_discovered_device(serial="2222222222")

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(side_effect=[device1, device2]),
        ):
            result = await _init_and_select_local(hass)

            # Select Modbus, add first device
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )
            assert result["step_id"] == "local_device_confirmed"

            # Submit grid type to proceed
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"grid_type": "split_phase"},
            )
            assert result["step_id"] == "local_device_added"

            # Add another device with same host:port
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_device_type"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_modbus"
            assert result["errors"] == {"base": "duplicate_transport"}

    async def test_modbus_duplicate_serial(self, hass: HomeAssistant):
        """Test duplicate serial number in same flow is rejected."""
        device = _make_discovered_device(serial="1234567890")

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(return_value=device),
        ):
            result = await _init_and_select_local(hass)

            # Add first device
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )
            assert result["step_id"] == "local_device_confirmed"

            # Submit grid type to proceed
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"grid_type": "split_phase"},
            )
            assert result["step_id"] == "local_device_added"

            # Try add same serial on different host
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_device_type"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.200",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_modbus"
            assert result["errors"] == {"base": "duplicate_serial"}

    async def test_modbus_shows_form_without_input(self, hass: HomeAssistant):
        """Test Modbus step shows form on initial load (no user_input)."""
        result = await _init_and_select_local(hass)

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"next_step_id": "local_modbus"},
        )

        assert result["type"] == data_entry_flow.FlowResultType.FORM
        assert result["step_id"] == "local_modbus"
        assert result["errors"] == {}


# =====================================================
# async_step_local_dongle
# =====================================================


class TestLocalDongleFlow:
    """Tests for the WiFi Dongle local device configuration flow."""

    async def test_dongle_success(self, hass: HomeAssistant):
        """Test successful dongle device discovery and entry creation."""
        device = _make_discovered_device(serial="9876543210")

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_dongle_device",
            new=AsyncMock(return_value=device),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_dongle"},
            )
            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_dongle"

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "dongle_host": "192.168.1.150",
                    "dongle_port": 8000,
                    "dongle_serial": "SYNTH10009",
                    "inverter_serial": "9876543210",
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_device_confirmed"

            # Submit grid type
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"grid_type": "split_phase"},
            )
            assert result["step_id"] == "local_device_added"

            # Finish
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_finish"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"station_name": "Dongle Setup"},
            )

            assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
            assert result["data"][CONF_CONNECTION_TYPE] == "local"
            transport = result["data"][CONF_LOCAL_TRANSPORTS][0]
            assert transport["transport_type"] == "wifi_dongle"
            assert transport["serial"] == "9876543210"
            assert transport["host"] == "192.168.1.150"
            assert transport["port"] == 8000

    async def test_dongle_timeout_error(self, hass: HomeAssistant):
        """Test dongle connection timeout shows appropriate error."""
        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_dongle_device",
            new=AsyncMock(side_effect=TimeoutError("Timeout")),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_dongle"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "dongle_host": "192.168.1.150",
                    "dongle_port": 8000,
                    "dongle_serial": "SYNTH10009",
                    "inverter_serial": "9876543210",
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_dongle"
            assert result["errors"] == {"base": "dongle_timeout"}

    async def test_dongle_connection_failed(self, hass: HomeAssistant):
        """Test dongle connection failure shows appropriate error."""
        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_dongle_device",
            new=AsyncMock(side_effect=OSError("Connection failed")),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_dongle"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "dongle_host": "192.168.1.150",
                    "dongle_port": 8000,
                    "dongle_serial": "SYNTH10009",
                    "inverter_serial": "9876543210",
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_dongle"
            assert result["errors"] == {"base": "dongle_connection_failed"}

    async def test_dongle_transport_error_maps_to_connection_failed(
        self, hass: HomeAssistant
    ):
        """pylxpweb TransportError maps to dongle_connection_failed, not unknown.

        Regression for #250: a dongle RST during discovery surfaces from
        pylxpweb as TransportConnectionError/TransportReadError (LuxpowerError
        subclasses, NOT OSError), which previously fell through to the generic
        Exception handler and showed "unknown" plus a full traceback.
        """
        from pylxpweb.transports import TransportReadError

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_dongle_device",
            new=AsyncMock(
                side_effect=TransportReadError("Empty response from dongle.")
            ),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_dongle"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "dongle_host": "192.168.1.150",
                    "dongle_port": 8000,
                    "dongle_serial": "SYNTH10009",
                    "inverter_serial": "9876543210",
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_dongle"
            assert result["errors"] == {"base": "dongle_connection_failed"}

    async def test_dongle_transport_timeout_maps_to_dongle_timeout(
        self, hass: HomeAssistant
    ):
        """pylxpweb TransportTimeoutError maps to dongle_timeout (#250)."""
        from pylxpweb.transports import TransportTimeoutError

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_dongle_device",
            new=AsyncMock(side_effect=TransportTimeoutError("read timed out")),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_dongle"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "dongle_host": "192.168.1.150",
                    "dongle_port": 8000,
                    "dongle_serial": "SYNTH10009",
                    "inverter_serial": "9876543210",
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_dongle"
            assert result["errors"] == {"base": "dongle_timeout"}

    async def test_modbus_transport_error_maps_to_connection_failed(
        self, hass: HomeAssistant
    ):
        """pylxpweb TransportError maps to modbus_connection_failed (#250)."""
        from pylxpweb.transports import TransportConnectionError

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(
                side_effect=TransportConnectionError("Connection reset by peer")
            ),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_modbus"
            assert result["errors"] == {"base": "modbus_connection_failed"}

    async def test_modbus_read_error_maps_to_no_response(self, hass: HomeAssistant):
        """A gateway that connects but never answers is not a connection failure (#719)."""
        from pylxpweb.transports import TransportReadError

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(
                side_effect=TransportReadError(
                    "Failed to read input registers at 115: Modbus Error: "
                    "[Input/Output] No response received after 3 retries"
                )
            ),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_modbus"
            assert result["errors"] == {"base": "modbus_no_response"}

    async def test_dongle_unknown_error(self, hass: HomeAssistant):
        """Test dongle unexpected error shows unknown error."""
        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_dongle_device",
            new=AsyncMock(side_effect=RuntimeError("Unexpected")),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_dongle"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "dongle_host": "192.168.1.150",
                    "dongle_port": 8000,
                    "dongle_serial": "SYNTH10009",
                    "inverter_serial": "9876543210",
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_dongle"
            assert result["errors"] == {"base": "unknown"}

    async def test_dongle_duplicate_transport(self, hass: HomeAssistant):
        """Test duplicate dongle host:port is rejected."""
        device1 = _make_discovered_device(serial="1111111111")
        device2 = _make_discovered_device(serial="2222222222")

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_dongle_device",
            new=AsyncMock(side_effect=[device1, device2]),
        ):
            result = await _init_and_select_local(hass)

            # Add first dongle
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_dongle"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "dongle_host": "192.168.1.150",
                    "dongle_port": 8000,
                    "dongle_serial": "D111",
                    "inverter_serial": "1111111111",
                },
            )
            assert result["step_id"] == "local_device_confirmed"

            # Submit grid type to proceed
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"grid_type": "split_phase"},
            )
            assert result["step_id"] == "local_device_added"

            # Try same host:port with different dongle serial
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_device_type"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_dongle"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "dongle_host": "192.168.1.150",
                    "dongle_port": 8000,
                    "dongle_serial": "D222",
                    "inverter_serial": "2222222222",
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_dongle"
            assert result["errors"] == {"base": "duplicate_transport"}

    async def test_dongle_shows_form_without_input(self, hass: HomeAssistant):
        """Test dongle step shows form on initial load (no user_input)."""
        result = await _init_and_select_local(hass)

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"next_step_id": "local_dongle"},
        )

        assert result["type"] == data_entry_flow.FlowResultType.FORM
        assert result["step_id"] == "local_dongle"
        assert result["errors"] == {}

    async def test_dongle_prefill_from_network_scan(self, hass: HomeAssistant):
        """Test dongle form is pre-filled when navigated from network scan.

        Regression test: network scan provides only host/port (no serials),
        which previously caused a KeyError on CONF_DONGLE_SERIAL.
        The network scan passes partial user_input (host+port only) to
        async_step_local_dongle, which must show the form instead of crashing.
        """
        from pylxpweb.scanner.types import DeviceType, ScanResult

        device = _make_discovered_device(serial="9876543210")

        result = await _init_and_select_local(hass)

        # Get the flow object and inject scan results with a dongle candidate
        flow = hass.config_entries.flow._progress[result["flow_id"]]
        flow._scan_results = [
            ScanResult(
                ip="192.168.9.145",
                port=8000,
                device_type=DeviceType.DONGLE_CANDIDATE,
            ),
        ]

        # Simulate what network_scan_results does: select device → call
        # async_step_local_dongle with partial input (host+port, no serials).
        # Before the fix, this raised KeyError: 'dongle_serial'.
        result = await flow.async_step_network_scan_results({"device": "192.168.9.145"})

        # Should show dongle form pre-filled with host/port (no crash)
        assert result["type"] == data_entry_flow.FlowResultType.FORM
        assert result["step_id"] == "local_dongle"
        assert result["errors"] == {}

        # Now submit the full form with serials
        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_dongle_device",
            new=AsyncMock(return_value=device),
        ):
            result = await flow.async_step_local_dongle(
                {
                    "dongle_host": "192.168.9.145",
                    "dongle_port": 8000,
                    "dongle_serial": "SYNTH10009",
                    "inverter_serial": "9876543210",
                },
            )

        assert result["type"] == data_entry_flow.FlowResultType.FORM
        assert result["step_id"] == "local_device_confirmed"


# =====================================================
# async_step_local_device_confirmed & local_finish
# =====================================================


class TestLocalDeviceConfirmedAndFinish:
    """Tests for device confirmed menu and local finish."""

    async def test_device_confirmed_shows_grid_type_form(self, hass: HomeAssistant):
        """Test that local_device_confirmed shows grid type form for inverters."""
        device = _make_discovered_device()

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(return_value=device),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )

            # Inverters show grid type form
            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_device_confirmed"
            assert result["description_placeholders"]["device_model"] == "FlexBOSS21"

    async def test_device_added_menu_shows_cloud_option_when_no_cloud(
        self, hass: HomeAssistant
    ):
        """Test that local_device_added includes cloud option when no cloud configured."""
        device = _make_discovered_device()

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(return_value=device),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )

            # Submit grid type form
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"grid_type": "split_phase"},
            )

            assert result["step_id"] == "local_device_added"
            # Without cloud, should have option to add cloud
            assert "local_add_cloud" in result["menu_options"]
            assert "local_device_type" in result["menu_options"]
            assert "local_finish" in result["menu_options"]

    async def test_grid_type_stored_in_config(self, hass: HomeAssistant):
        """Test that user-selected grid type is stored in transport config."""
        device = _make_discovered_device(family="LXP", device_type_code=44)

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(return_value=device),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )

            # Select single_phase (Brazilian user)
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"grid_type": "single_phase"},
            )

            # Finish the flow
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_finish"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"station_name": "Brazil Install"},
            )

            assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
            transport = result["data"][CONF_LOCAL_TRANSPORTS][0]
            assert transport["grid_type"] == "single_phase"

    async def test_local_finish_default_station_name(self, hass: HomeAssistant):
        """Test local finish uses device info when station name is empty."""
        device = _make_discovered_device()

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(return_value=device),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )

            # Submit grid type form
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"grid_type": "split_phase"},
            )

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_finish"},
            )

            # Submit empty station name -> auto-generates from device info
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"station_name": ""},
            )

            assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
            # Default name from first transport model + serial
            assert "FlexBOSS21" in result["title"]
            assert "1234567890" in result["title"]

    async def test_local_finish_shows_form_without_input(self, hass: HomeAssistant):
        """Test local finish shows name form when no user_input."""
        device = _make_discovered_device()

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(return_value=device),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )

            # Submit grid type form
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"grid_type": "split_phase"},
            )
            assert result["step_id"] == "local_device_added"

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_finish"},
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_finish"

    async def test_gridboss_device_confirmed_label(self, hass: HomeAssistant):
        """Test GridBOSS skips grid type form and goes to device_added menu."""
        device = _make_discovered_device(
            serial="5555555555",
            model="GridBOSS",
            family="MID_DEVICE",
            device_type_code=50,
            is_gridboss=True,
        )

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(return_value=device),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )

            # GridBOSS skips grid type form, goes straight to device_added menu
            assert result["type"] == data_entry_flow.FlowResultType.MENU
            assert result["step_id"] == "local_device_added"
            assert result["description_placeholders"]["device_count"] == "1"


# =====================================================
# Add multiple local devices
# =====================================================


class TestAddMultipleLocalDevices:
    """Tests for adding multiple local devices in a single flow."""

    async def test_add_two_modbus_devices(self, hass: HomeAssistant):
        """Test adding two Modbus devices and creating entry with both."""
        device1 = _make_discovered_device(serial="1111111111", model="FlexBOSS21")
        device2 = _make_discovered_device(serial="2222222222", model="18kPV")

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(side_effect=[device1, device2]),
        ):
            result = await _init_and_select_local(hass)

            # First device
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )
            assert result["step_id"] == "local_device_confirmed"

            # Submit grid type for first device
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"grid_type": "split_phase"},
            )
            assert result["step_id"] == "local_device_added"
            assert result["description_placeholders"]["device_count"] == "1"

            # Add another device
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_device_type"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.101",
                    "modbus_port": 502,
                    "modbus_unit_id": 2,
                },
            )
            assert result["step_id"] == "local_device_confirmed"

            # Submit grid type for second device
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"grid_type": "split_phase"},
            )
            assert result["step_id"] == "local_device_added"
            assert result["description_placeholders"]["device_count"] == "2"

            # Finish
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_finish"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"station_name": "Dual Inverter"},
            )

            assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
            assert len(result["data"][CONF_LOCAL_TRANSPORTS]) == 2
            assert result["data"][CONF_LOCAL_TRANSPORTS][0]["serial"] == "1111111111"
            assert result["data"][CONF_LOCAL_TRANSPORTS][1]["serial"] == "2222222222"


# =====================================================
# Local-first then add cloud (hybrid)
# =====================================================


class TestLocalThenCloudHybrid:
    """Tests for local-first flow that adds cloud credentials (hybrid mode)."""

    async def test_local_then_add_cloud_creates_hybrid(
        self, hass: HomeAssistant, mock_api_single_plant
    ):
        """Test adding cloud from local_device_added creates hybrid entry."""
        device = _make_discovered_device()

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(return_value=device),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )
            assert result["step_id"] == "local_device_confirmed"

            # Submit grid type
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"grid_type": "split_phase"},
            )
            assert result["step_id"] == "local_device_added"

            # Choose to add cloud
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_add_cloud"},
            )
            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "cloud_credentials"

            # Submit cloud credentials
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    CONF_USERNAME: "test@example.com",
                    CONF_PASSWORD: "testpassword",
                    CONF_BASE_URL: DEFAULT_BASE_URL,
                    CONF_VERIFY_SSL: True,
                },
            )

            # Single plant auto-selected -> cloud_add_local menu
            assert result["type"] == data_entry_flow.FlowResultType.MENU
            assert result["step_id"] == "cloud_add_local"

            # Finish
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "cloud_finish"},
            )

            assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
            assert result["data"][CONF_CONNECTION_TYPE] == "hybrid"
            assert result["data"][CONF_USERNAME] == "test@example.com"
            assert len(result["data"][CONF_LOCAL_TRANSPORTS]) == 1
            assert result["result"].unique_id == "test@example.com_123"


# =====================================================
# _discover_serial_device_with_errors
# =====================================================


class TestDiscoverSerialDeviceWithErrors:
    """Tests for the serial device discovery error handling helper."""

    async def test_config_flow_scans_usb_ports(self, hass: HomeAssistant):
        """The serial form awaits HA USB discovery through the user journey."""
        from homeassistant.components.usb.models import USBDevice

        scanner = AsyncMock(
            return_value=[
                USBDevice(
                    device="/dev/ttyS0",
                    vid="0000",
                    pid="0000",
                    serial_number=None,
                    manufacturer="Acme",
                    description="Built-in UART",
                ),
                USBDevice(
                    device="/dev/ttyACM0",
                    vid="1a86",
                    pid="7523",
                    serial_number="abc",
                    manufacturer="QinHeng",
                    description="CH340 RS485 Adapter",
                ),
            ]
        )
        with patch(
            "custom_components.eg4_web_monitor._config_flow.serial_ports.async_scan_serial_ports",
            new=scanner,
        ):
            result = await _init_and_select_local(hass)
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"next_step_id": "local_serial"}
            )

        assert result["step_id"] == "local_serial"
        scanner.assert_awaited_once_with(hass)
        serial_port_key = next(
            key
            for key in result["data_schema"].schema
            if getattr(key, "schema", None) == "serial_port"
        )
        port_selector = result["data_schema"].schema[serial_port_key]
        assert hasattr(port_selector, "container")
        port_options = port_selector.container
        assert list(port_options)[:2] == ["/dev/ttyACM0", "/dev/ttyS0"]
        assert port_options["/dev/ttyACM0"] == (
            "/dev/ttyACM0 (QinHeng - CH340 RS485 Adapter)"
        )

    async def test_serial_device_only_label_in_initial_setup(self, hass: HomeAssistant):
        """Use the device path when USB metadata has no label fields."""
        from homeassistant.components.usb.models import USBDevice

        scanner = AsyncMock(
            return_value=[
                USBDevice(
                    device="/dev/ttyUSB7",
                    vid="0000",
                    pid="0000",
                    serial_number=None,
                    manufacturer=None,
                    description=None,
                )
            ]
        )
        with patch(
            "custom_components.eg4_web_monitor._config_flow.serial_ports.async_scan_serial_ports",
            new=scanner,
        ):
            result = await _init_and_select_local(hass)
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"next_step_id": "local_serial"}
            )

        options = result["data_schema"].schema["serial_port"].container
        assert options["/dev/ttyUSB7"] == "/dev/ttyUSB7 (/dev/ttyUSB7)"

    @pytest.mark.parametrize("journey", ["initial", "reconfigure"])
    async def test_serial_scan_failure_keeps_manual_entry(
        self, hass: HomeAssistant, journey: str
    ):
        """Keep serial port text entry available when USB scanning fails."""
        if journey == "initial":
            result = await _init_and_select_local(hass)
            step_id = "local_serial"
        else:
            entry = MockConfigEntry(
                domain=DOMAIN,
                title="Local Installation",
                data={
                    CONF_CONNECTION_TYPE: "local",
                    CONF_LOCAL_TRANSPORTS: [],
                },
            )
            entry.add_to_hass(hass)
            result = await hass.config_entries.flow.async_init(
                DOMAIN,
                context={
                    "source": config_entries.SOURCE_RECONFIGURE,
                    "entry_id": entry.entry_id,
                },
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"next_step_id": "reconfigure_devices"}
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"next_step_id": "reconfigure_device_add"}
            )
            step_id = "reconfigure_add_serial"

        with patch(
            "custom_components.eg4_web_monitor._config_flow.serial_ports.async_scan_serial_ports",
            new=AsyncMock(side_effect=RuntimeError("USB scan unavailable")),
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"next_step_id": step_id}
            )

        assert result["step_id"] == step_id
        assert result["data_schema"].schema["serial_port"] is str

    async def test_serial_timeout_error(self, hass: HomeAssistant):
        """Test serial discovery timeout returns correct error."""
        with (
            patch(
                "custom_components.eg4_web_monitor._config_flow.discover_serial_device",
                new=AsyncMock(side_effect=TimeoutError("Timeout")),
            ),
            patch(
                "custom_components.eg4_web_monitor._config_flow.serial_ports.async_scan_serial_ports",
                new=AsyncMock(return_value=[]),
            ),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_serial"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "serial_port": "/dev/ttyUSB0",
                    "serial_baudrate": 19200,
                    "serial_parity": "N",
                    "serial_stopbits": 1,
                    "modbus_unit_id": 1,
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_serial"
            assert result["errors"] == {"base": "serial_timeout"}

    async def test_serial_permission_denied(self, hass: HomeAssistant):
        """Test serial port permission denied returns correct error."""
        with (
            patch(
                "custom_components.eg4_web_monitor._config_flow.discover_serial_device",
                new=AsyncMock(side_effect=PermissionError("Access denied")),
            ),
            patch(
                "custom_components.eg4_web_monitor._config_flow.serial_ports.async_scan_serial_ports",
                new=AsyncMock(return_value=[]),
            ),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_serial"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "serial_port": "/dev/ttyUSB0",
                    "serial_baudrate": 19200,
                    "serial_parity": "N",
                    "serial_stopbits": 1,
                    "modbus_unit_id": 1,
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_serial"
            assert result["errors"] == {"base": "serial_permission_denied"}

    async def test_serial_port_in_use(self, hass: HomeAssistant):
        """Test serial port already in use returns correct error."""
        with (
            patch(
                "custom_components.eg4_web_monitor._config_flow.discover_serial_device",
                new=AsyncMock(
                    side_effect=OSError("Port /dev/ttyUSB0 is already in use")
                ),
            ),
            patch(
                "custom_components.eg4_web_monitor._config_flow.serial_ports.async_scan_serial_ports",
                new=AsyncMock(return_value=[]),
            ),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_serial"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "serial_port": "/dev/ttyUSB0",
                    "serial_baudrate": 19200,
                    "serial_parity": "N",
                    "serial_stopbits": 1,
                    "modbus_unit_id": 1,
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_serial"
            assert result["errors"] == {"base": "serial_port_in_use"}

    async def test_serial_generic_os_error(self, hass: HomeAssistant):
        """Test generic serial OSError returns port_error."""
        with (
            patch(
                "custom_components.eg4_web_monitor._config_flow.discover_serial_device",
                new=AsyncMock(side_effect=OSError("No such device")),
            ),
            patch(
                "custom_components.eg4_web_monitor._config_flow.serial_ports.async_scan_serial_ports",
                new=AsyncMock(return_value=[]),
            ),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_serial"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "serial_port": "/dev/ttyUSB0",
                    "serial_baudrate": 19200,
                    "serial_parity": "N",
                    "serial_stopbits": 1,
                    "modbus_unit_id": 1,
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_serial"
            assert result["errors"] == {"base": "serial_port_error"}

    async def test_serial_success(self, hass: HomeAssistant):
        """Test successful serial device discovery."""
        device = _make_discovered_device(serial="5555555555")

        with (
            patch(
                "custom_components.eg4_web_monitor._config_flow.discover_serial_device",
                new=AsyncMock(return_value=device),
            ),
            patch(
                "custom_components.eg4_web_monitor._config_flow.serial_ports.async_scan_serial_ports",
                new=AsyncMock(return_value=[]),
            ),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_serial"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "serial_port": "/dev/ttyUSB0",
                    "serial_baudrate": 19200,
                    "serial_parity": "N",
                    "serial_stopbits": 1,
                    "modbus_unit_id": 1,
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_device_confirmed"

    async def test_serial_manual_entry_redirect(self, hass: HomeAssistant):
        """Test selecting manual_entry redirects to serial_manual step."""
        with patch(
            "custom_components.eg4_web_monitor._config_flow.serial_ports.async_scan_serial_ports",
            new=AsyncMock(return_value=[]),
        ):
            result = await _init_and_select_local(hass)

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_serial"},
            )
            assert result["step_id"] == "local_serial"

            # Select manual_entry as the serial port
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "serial_port": "manual_entry",
                    "serial_baudrate": 19200,
                    "serial_parity": "N",
                    "serial_stopbits": 1,
                    "modbus_unit_id": 1,
                },
            )

            assert result["type"] == data_entry_flow.FlowResultType.FORM
            assert result["step_id"] == "local_serial_manual"


# =====================================================
# _has_duplicate_transport
# =====================================================


class TestHasDuplicateTransport:
    """Tests for the _has_duplicate_transport helper."""

    def test_no_duplicates_empty(self):
        """Test no duplicates when transport list is empty."""
        from custom_components.eg4_web_monitor._config_flow import EG4ConfigFlow

        flow = EG4ConfigFlow()
        assert flow._has_duplicate_transport("192.168.1.1", 502) is False

    def test_detects_duplicate(self):
        """Test detects duplicate host:port."""
        from custom_components.eg4_web_monitor._config_flow import EG4ConfigFlow

        flow = EG4ConfigFlow()
        flow._local_transports = [
            {"host": "192.168.1.1", "port": 502, "serial": "1234"},
        ]
        assert flow._has_duplicate_transport("192.168.1.1", 502) is True

    def test_different_port_not_duplicate(self):
        """Test same host but different port is not duplicate."""
        from custom_components.eg4_web_monitor._config_flow import EG4ConfigFlow

        flow = EG4ConfigFlow()
        flow._local_transports = [
            {"host": "192.168.1.1", "port": 502, "serial": "1234"},
        ]
        assert flow._has_duplicate_transport("192.168.1.1", 8000) is False

    def test_different_host_not_duplicate(self):
        """Test different host same port is not duplicate."""
        from custom_components.eg4_web_monitor._config_flow import EG4ConfigFlow

        flow = EG4ConfigFlow()
        flow._local_transports = [
            {"host": "192.168.1.1", "port": 502, "serial": "1234"},
        ]
        assert flow._has_duplicate_transport("192.168.1.2", 502) is False


# =====================================================
# _derive_connection_type
# =====================================================


class TestDeriveConnectionType:
    """Tests for _derive_connection_type helper function."""

    def test_cloud_only(self):
        """Test cloud only returns http."""
        from custom_components.eg4_web_monitor._config_flow import (
            _derive_connection_type,
        )

        assert _derive_connection_type(has_cloud=True, has_local=False) == "http"

    def test_local_only(self):
        """Test local only returns local."""
        from custom_components.eg4_web_monitor._config_flow import (
            _derive_connection_type,
        )

        assert _derive_connection_type(has_cloud=False, has_local=True) == "local"

    def test_both_returns_hybrid(self):
        """Test both cloud and local returns hybrid."""
        from custom_components.eg4_web_monitor._config_flow import (
            _derive_connection_type,
        )

        assert _derive_connection_type(has_cloud=True, has_local=True) == "hybrid"

    def test_neither_returns_local(self):
        """Test neither returns local (edge case)."""
        from custom_components.eg4_web_monitor._config_flow import (
            _derive_connection_type,
        )

        assert _derive_connection_type(has_cloud=False, has_local=False) == "local"


# =====================================================
# Cloud-first then add local device (hybrid)
# =====================================================


class TestCloudThenAddLocal:
    """Tests for cloud-first flow that adds a local device (hybrid mode)."""

    async def test_cloud_then_add_modbus_creates_hybrid(
        self, hass: HomeAssistant, mock_api_single_plant
    ):
        """Test cloud flow adding local Modbus device creates hybrid entry."""
        device = _make_discovered_device()

        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(return_value=device),
        ):
            result = await _init_and_select_cloud(hass)

            # Submit credentials
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    CONF_USERNAME: "test@example.com",
                    CONF_PASSWORD: "testpassword",
                    CONF_BASE_URL: DEFAULT_BASE_URL,
                    CONF_VERIFY_SSL: True,
                },
            )

            # Single plant auto-selected -> cloud_add_local menu
            assert result["type"] == data_entry_flow.FlowResultType.MENU
            assert result["step_id"] == "cloud_add_local"

            # Choose to add local device
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_device_type"},
            )
            assert result["step_id"] == "local_device_type"

            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_modbus"},
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {
                    "modbus_host": "192.168.1.100",
                    "modbus_port": 502,
                    "modbus_unit_id": 1,
                },
            )
            assert result["step_id"] == "local_device_confirmed"

            # Submit grid type
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"grid_type": "split_phase"},
            )
            assert result["step_id"] == "local_device_added"

            # Cloud is already configured, so no local_add_cloud option
            assert "local_add_cloud" not in result["menu_options"]

            # Finish
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {"next_step_id": "local_finish"},
            )

            assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
            assert result["data"][CONF_CONNECTION_TYPE] == "hybrid"
            assert result["data"][CONF_USERNAME] == "test@example.com"
            assert result["data"][CONF_PLANT_ID] == "123"
            assert len(result["data"][CONF_LOCAL_TRANSPORTS]) == 1
            assert result["result"].unique_id == "test@example.com_123"


# =====================================================
# detect_grid_type auto-detection
# =====================================================


class TestDetectGridType:
    """Tests for the detect_grid_type auto-detection function."""

    def test_eg4_offgrid_returns_split_phase(self):
        """EG4_OFFGRID family always returns split_phase."""
        device = _make_discovered_device(family="EG4_OFFGRID")
        assert detect_grid_type(device) == "split_phase"

    def test_eg4_hybrid_returns_split_phase(self):
        """EG4_HYBRID family always returns split_phase."""
        device = _make_discovered_device(family="EG4_HYBRID")
        assert detect_grid_type(device) == "split_phase"

    def test_three_phase_parallel_config(self):
        """parallel_master_slave=3 returns three_phase regardless of family."""
        device = _make_discovered_device(
            family="LXP", device_type_code=44, parallel_master_slave=3
        )
        assert detect_grid_type(device) == "three_phase"

    def test_lxp_eu_returns_three_phase(self):
        """LXP with device_type_code=12 (EU) returns three_phase."""
        device = _make_discovered_device(family="LXP", device_type_code=12)
        assert detect_grid_type(device) == "three_phase"

    def test_lxp_lb_returns_split_phase(self):
        """LXP with device_type_code=44 (LB/Americas) returns split_phase."""
        device = _make_discovered_device(family="LXP", device_type_code=44)
        assert detect_grid_type(device) == "split_phase"

    def test_unknown_family_returns_split_phase(self):
        """Unknown family defaults to split_phase."""
        device = _make_discovered_device(family="UNKNOWN")
        assert detect_grid_type(device) == "split_phase"


class TestPhysicalDeviceHybridConversion:
    """#615: complementary setup retains the existing config-entry identity."""

    @staticmethod
    def _local_entry(hass, serial="INV1", suffix="roof"):
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id=f"local_{suffix}",
            title=suffix,
            data={
                CONF_CONNECTION_TYPE: "local",
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "serial": serial,
                        "host": "192.0.2.1",
                        "port": 8000,
                        "transport_type": "wifi_dongle",
                    }
                ],
                "preserved_setting": True,
            },
            options={"sensor_update_interval": 17},
        )
        entry.add_to_hass(hass)
        return entry

    @staticmethod
    async def _cloud_finish(hass, serials=("INV1",)):
        from types import SimpleNamespace
        from tests.conftest import create_mock_station

        station = create_mock_station("123", "Plant")
        station.all_inverters = [SimpleNamespace(serial_number=s) for s in serials]
        station.all_mid_devices = []
        with _mock_luxpower_client(stations=[station]):
            result = await _init_and_select_cloud(hass)
            result = await _submit_cloud_credentials(hass, result)
        return await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "cloud_finish"}
        )

    @pytest.mark.parametrize("confirm", [True, False])
    async def test_cloud_setup_offers_existing_local_conversion(self, hass, confirm):
        entry = self._local_entry(hass)
        original = dict(entry.data)
        result = await self._cloud_finish(hass)
        assert result["step_id"] == "convert_hybrid"
        assert dict(entry.data) == original
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"confirm": confirm}
        )
        assert result["type"] == data_entry_flow.FlowResultType.ABORT
        assert len(hass.config_entries.async_entries(DOMAIN)) == 1
        if confirm:
            assert result["reason"] == "hybrid_conversion_successful"
            assert entry.data[CONF_CONNECTION_TYPE] == "hybrid"
            assert entry.unique_id == "test@example.com_123"
            assert entry.data["cloud_device_serials"] == ["INV1"]
            assert entry.data[CONF_LOCAL_TRANSPORTS] == original[CONF_LOCAL_TRANSPORTS]
            assert entry.data["preserved_setting"] is True
            assert entry.options["sensor_update_interval"] == 17
            assert entry.options["data_validation"] is True
        else:
            assert result["reason"] == "hybrid_conversion_cancelled"
            assert dict(entry.data) == original
            assert entry.unique_id == "local_roof"

    @pytest.mark.parametrize("extra_device", [False, True])
    async def test_local_setup_finds_older_cloud_registry_owner(
        self, hass, extra_device
    ):
        from homeassistant.helpers import device_registry as dr

        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id="test@example.com_123",
            title="Plant",
            data={
                CONF_CONNECTION_TYPE: "http",
                CONF_USERNAME: "test@example.com",
                CONF_PASSWORD: "secret",
                CONF_PLANT_ID: "123",
                CONF_PLANT_NAME: "Plant",
                CONF_LOCAL_TRANSPORTS: [],
            },
        )
        entry.add_to_hass(hass)
        dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, "INV1")}
        )
        with patch(
            "custom_components.eg4_web_monitor._config_flow.discover_modbus_device",
            new=AsyncMock(
                side_effect=[
                    _make_discovered_device(serial="INV1"),
                    _make_discovered_device(serial="UNRELATED"),
                ]
            ),
        ):
            result = await _init_and_select_local(hass)
            inputs = [
                {"next_step_id": "local_modbus"},
                {"modbus_host": "192.0.2.1", "modbus_port": 502, "modbus_unit_id": 1},
                {"grid_type": "split_phase"},
            ]
            if extra_device:
                inputs.extend(
                    [
                        {"next_step_id": "local_device_type"},
                        {"next_step_id": "local_modbus"},
                        {
                            "modbus_host": "192.0.2.2",
                            "modbus_port": 502,
                            "modbus_unit_id": 1,
                        },
                        {"grid_type": "split_phase"},
                    ]
                )
            inputs.extend(
                [
                    {"next_step_id": "local_finish"},
                    {"station_name": "Another display name"},
                ]
            )
            for user_input in inputs:
                result = await hass.config_entries.flow.async_configure(
                    result["flow_id"], user_input
                )
        if extra_device:
            assert result["reason"] == "hybrid_merge_conflict"
            assert entry.data[CONF_CONNECTION_TYPE] == "http"
            assert len(hass.config_entries.async_entries(DOMAIN)) == 1
            return
        assert result["step_id"] == "convert_hybrid"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"confirm": True}
        )
        assert result["reason"] == "hybrid_conversion_successful"
        assert len(hass.config_entries.async_entries(DOMAIN)) == 1
        assert entry.data[CONF_CONNECTION_TYPE] == "hybrid"
        assert entry.data[CONF_PASSWORD] == "secret"
        assert entry.data[CONF_LOCAL_TRANSPORTS][0]["serial"] == "INV1"
        assert entry.unique_id == "test@example.com_123"

    async def test_ambiguous_plant_does_not_merge_installations(self, hass):
        first = self._local_entry(hass)
        second = self._local_entry(hass, "INV2", "garage")
        result = await self._cloud_finish(hass, ("INV1", "INV2"))
        assert result["reason"] == "hybrid_merge_conflict"
        assert first.data[CONF_CONNECTION_TYPE] == "local"
        assert second.data[CONF_CONNECTION_TYPE] == "local"

    async def test_changed_target_is_not_overwritten_after_confirmation(self, hass):
        entry = self._local_entry(hass)
        result = await self._cloud_finish(hass)
        changed = {**entry.data, "preserved_setting": False}
        hass.config_entries.async_update_entry(entry, data=changed)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"confirm": True}
        )
        assert result["reason"] == "hybrid_merge_conflict"
        assert dict(entry.data) == changed

    async def test_unrelated_local_members_prevent_silent_plant_absorption(self, hass):
        entry = self._local_entry(hass)
        hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                CONF_LOCAL_TRANSPORTS: [
                    *entry.data[CONF_LOCAL_TRANSPORTS],
                    {"serial": "UNRELATED"},
                ],
            },
        )
        result = await self._cloud_finish(hass)
        assert result["reason"] == "hybrid_merge_conflict"
        assert entry.data[CONF_CONNECTION_TYPE] == "local"

    async def test_reconfigure_does_not_absorb_another_local_entry(self, hass):
        from types import SimpleNamespace
        from tests.conftest import create_mock_station

        entry = self._local_entry(hass)
        other = self._local_entry(hass, "INV2", "garage")
        station = create_mock_station("123", "Plant")
        station.all_inverters = [
            SimpleNamespace(serial_number=s) for s in ("INV1", "INV2")
        ]
        station.all_mid_devices = []
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_RECONFIGURE,
                "entry_id": entry.entry_id,
            },
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "reconfigure_cloud_add"}
        )
        with _mock_luxpower_client(stations=[station]):
            result = await _submit_cloud_credentials(hass, result)
        assert result["reason"] == "hybrid_merge_conflict"
        assert entry.data[CONF_CONNECTION_TYPE] == "local"
        assert other.data[CONF_CONNECTION_TYPE] == "local"
