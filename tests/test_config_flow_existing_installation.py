"""Adding a device to an existing installation (#725, #726).

The reporter had a hybrid entry for one station: inverter A cloud-only,
inverter B on a WiFi dongle. They opened Reconfigure -> Manage Local Devices ->
Add Device -> Scan Network. The scan found nothing, so they entered the dongle
manually from the "No Devices Found" menu. That menu offered the *onboarding*
steps, so after Confirm Device the flow showed the new-setup "Device #2 added"
menu. Finish Setup then tried to create a second entry for the same station and
aborted with the duplicate-station message, discarding the dongle.

These tests pin:
- reconfigure stays on its own add steps and return path, so Save & Close
  updates the existing entry;
- new setup for an already-configured station stops at station selection and
  names the owning entry, and the identity backstop in ``_create_entry`` still
  refuses a second entry;
- the #726/#730 ownership checks still apply on the corrected path.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant import config_entries, data_entry_flow
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor.const import (
    CONF_BASE_URL,
    CONF_CLOUD_DEVICE_SERIALS,
    CONF_CONNECTION_TYPE,
    CONF_DST_SYNC,
    CONF_LOCAL_TRANSPORTS,
    CONF_PLANT_ID,
    CONF_PLANT_NAME,
    CONF_VERIFY_SSL,
    DEFAULT_BASE_URL,
    DOMAIN,
)
from tests.test_config_flow import (
    _init_and_select_cloud,
    _mock_luxpower_client,
    _submit_cloud_credentials,
)
from tests.test_reconfigure_flow import _init_reconfigure, _make_discovered_device

_PATCH_NETWORK = "homeassistant.components.network.async_get_adapters"
_PATCH_SCANNER = "pylxpweb.scanner.NetworkScanner"
_PATCH_DISCOVER_DONGLE = (
    "custom_components.eg4_web_monitor._config_flow.discover_dongle_device"
)
_MOCK_ADAPTERS = [
    {"enabled": True, "ipv4": [{"address": "192.168.1.10", "network_prefix": 24}]}
]

# Synthetic serials. A has only cloud data in the entry; B has a dongle.
SERIAL_A = "2222222222"
SERIAL_B = "1111111111"
ENTRY_TITLE = "EG4 Electronics - Test Plant"


@pytest.fixture(autouse=True)
def mock_setup_entry():
    """Keep entry creation/update from setting up the integration."""
    with (
        patch(
            "custom_components.eg4_web_monitor.async_setup_entry",
            new=AsyncMock(return_value=True),
        ),
        patch(
            "homeassistant.config_entries.ConfigEntries.async_setup",
            new=AsyncMock(return_value=True),
        ),
    ):
        yield


def _hybrid_entry(hass: HomeAssistant, plant_id: str = "123") -> MockConfigEntry:
    """Hybrid entry shaped like the reporter's: B on a dongle, A cloud-only."""
    entry = MockConfigEntry(
        version=2,
        domain=DOMAIN,
        title=ENTRY_TITLE,
        data={
            CONF_CONNECTION_TYPE: "hybrid",
            CONF_USERNAME: "test@example.com",
            CONF_PASSWORD: "testpassword",
            CONF_BASE_URL: DEFAULT_BASE_URL,
            CONF_VERIFY_SSL: True,
            CONF_DST_SYNC: True,
            CONF_PLANT_ID: plant_id,
            CONF_PLANT_NAME: "Test Plant",
            CONF_CLOUD_DEVICE_SERIALS: [SERIAL_B, SERIAL_A],
            CONF_LOCAL_TRANSPORTS: [
                {
                    "transport_type": "wifi_dongle",
                    "serial": SERIAL_B,
                    "dongle_serial": "SYNTH10001",
                    "model": "EG4-15KXP",
                    "inverter_family": "EG4_OFFGRID",
                    "host": "192.168.1.66",
                    "port": 8000,
                }
            ],
        },
        source=config_entries.SOURCE_USER,
        unique_id=f"test@example.com_{plant_id}",
    )
    entry.add_to_hass(hass)
    return entry


def _empty_scanner() -> MagicMock:
    scanner = MagicMock()

    async def _scan():
        return
        yield  # pragma: no cover - makes this an async generator

    scanner.scan = _scan
    return scanner


async def _reconfigure_to_empty_scan(hass: HomeAssistant, entry: MockConfigEntry):
    """Reconfigure -> Manage Local Devices -> Add Device -> Scan, finding nothing."""
    with (
        patch(_PATCH_NETWORK, new=AsyncMock(return_value=_MOCK_ADAPTERS)),
        patch(_PATCH_SCANNER, return_value=_empty_scanner()),
    ):
        result = await _init_reconfigure(hass, entry)
        for step in (
            "reconfigure_devices",
            "reconfigure_device_add",
            "network_scan_config",
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"next_step_id": step}
            )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "ip_range": "192.168.1.0/24",
                "scan_modbus": True,
                "scan_dongle": True,
                "timeout": 0.5,
            },
        )
        assert result["type"] == data_entry_flow.FlowResultType.SHOW_PROGRESS
        await hass.async_block_till_done()
        return await hass.config_entries.flow.async_configure(result["flow_id"])


def _dongle_input(inverter_serial: str = SERIAL_A) -> dict[str, object]:
    return {
        "dongle_host": "192.168.1.67",
        "dongle_port": 8000,
        "dongle_serial": "SYNTH10002",
        "inverter_serial": inverter_serial,
    }


class TestReconfigureEmptyScanStaysInReconfigure:
    """The path in the reporter's video, end to end."""

    async def test_empty_scan_offers_reconfigure_add_steps(self, hass: HomeAssistant):
        entry = _hybrid_entry(hass)
        result = await _reconfigure_to_empty_scan(hass, entry)

        assert result["type"] == data_entry_flow.FlowResultType.MENU
        assert result["step_id"] == "network_scan_empty"
        assert result["menu_options"] == [
            "reconfigure_add_modbus",
            "reconfigure_add_dongle",
        ]

    async def test_manual_dongle_after_empty_scan_saves_into_existing_entry(
        self, hass: HomeAssistant
    ):
        entry = _hybrid_entry(hass)
        result = await _reconfigure_to_empty_scan(hass, entry)

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "reconfigure_add_dongle"}
        )
        assert result["step_id"] == "reconfigure_add_dongle"

        device = _make_discovered_device(
            serial=SERIAL_A, model="EG4-15KXP", family="EG4_OFFGRID"
        )
        with patch(_PATCH_DISCOVER_DONGLE, new=AsyncMock(return_value=device)):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], _dongle_input()
            )
        assert result["step_id"] == "local_device_confirmed"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"grid_type": "split_phase"}
        )
        # Back in Manage Local Devices, not the new-setup "Device added" menu
        # whose Finish Setup produced the duplicate-station abort.
        assert result["type"] == data_entry_flow.FlowResultType.MENU
        assert result["step_id"] == "reconfigure_devices"
        assert result["description_placeholders"]["device_count"] == "2"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "reconfigure_devices_save"}
        )
        assert result["type"] == data_entry_flow.FlowResultType.ABORT
        assert result["reason"] == "reconfigure_successful"

        assert len(hass.config_entries.async_entries(DOMAIN)) == 1
        serials = {t["serial"] for t in entry.data[CONF_LOCAL_TRANSPORTS]}
        assert serials == {SERIAL_A, SERIAL_B}

    async def test_ownership_check_still_names_other_entry(self, hass: HomeAssistant):
        """#726 protection applies on the corrected empty-scan path."""
        entry = _hybrid_entry(hass)
        other = MockConfigEntry(
            version=2,
            domain=DOMAIN,
            title="EG4 Electronics - EG4-15KXP 2222222222",
            data={
                CONF_CONNECTION_TYPE: "local",
                CONF_LOCAL_TRANSPORTS: [
                    {
                        "transport_type": "wifi_dongle",
                        "serial": SERIAL_A,
                        "dongle_serial": "SYNTH10002",
                        "model": "EG4-15KXP",
                        "host": "192.168.1.67",
                        "port": 8000,
                    }
                ],
                CONF_VERIFY_SSL: True,
                CONF_DST_SYNC: True,
            },
            source=config_entries.SOURCE_USER,
            unique_id="local_eg4_15kxp_2222222222",
        )
        other.add_to_hass(hass)

        result = await _reconfigure_to_empty_scan(hass, entry)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "reconfigure_add_dongle"}
        )
        discover = AsyncMock()
        with patch(_PATCH_DISCOVER_DONGLE, new=discover):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], _dongle_input()
            )

        assert result["step_id"] == "reconfigure_add_dongle"
        assert result["errors"] == {"base": "serial_in_other_entry"}
        assert result["description_placeholders"]["entry_title"] == other.title
        discover.assert_not_awaited()
        assert len(entry.data[CONF_LOCAL_TRANSPORTS]) == 1


class TestOnboardingStepsCannotLeakIntoReconfigure:
    """Defence in depth: a reconfigure flow never reaches new-setup Finish."""

    @staticmethod
    async def _reconfigure_flow(hass: HomeAssistant, entry: MockConfigEntry):
        from custom_components.eg4_web_monitor._config_flow import EG4ConfigFlow

        flow = EG4ConfigFlow()
        flow.hass = hass
        flow.handler = DOMAIN
        flow.flow_id = "test_flow"
        flow.context = {
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        }
        result = await flow.async_step_reconfigure()
        assert result["step_id"] == "reconfigure_menu"
        return flow

    async def test_onboarding_dongle_step_delegates_and_returns_to_devices(
        self, hass: HomeAssistant
    ):
        entry = _hybrid_entry(hass)
        flow = await self._reconfigure_flow(hass, entry)

        device = _make_discovered_device(
            serial=SERIAL_A, model="EG4-15KXP", family="EG4_OFFGRID"
        )
        with patch(_PATCH_DISCOVER_DONGLE, new=AsyncMock(return_value=device)):
            result = await flow.async_step_local_dongle(_dongle_input())
        assert result["step_id"] == "local_device_confirmed"
        # The reconfigure step set its own flag; clear it to prove the
        # source-derived routing alone keeps the flow in reconfigure.
        flow._reconfigure_after_device = False

        result = await flow.async_step_local_device_confirmed(
            {"grid_type": "split_phase"}
        )
        assert result["step_id"] == "reconfigure_devices"

    async def test_onboarding_dongle_step_applies_reconfigure_ownership_check(
        self, hass: HomeAssistant
    ):
        entry = _hybrid_entry(hass)
        flow = await self._reconfigure_flow(hass, entry)

        discover = AsyncMock()
        with patch(_PATCH_DISCOVER_DONGLE, new=discover):
            result = await flow.async_step_local_dongle(_dongle_input(SERIAL_B))

        assert result["step_id"] == "reconfigure_add_dongle"
        assert result["errors"] == {"base": "duplicate_serial"}
        discover.assert_not_awaited()

    @pytest.mark.parametrize(
        ("step", "expected_step_id"),
        [
            ("local_modbus", "reconfigure_add_modbus"),
            ("local_dongle", "reconfigure_add_dongle"),
            ("local_serial", "reconfigure_add_serial"),
            ("local_serial_manual", "reconfigure_add_serial_manual"),
        ],
    )
    async def test_onboarding_forms_render_as_reconfigure_steps(
        self, hass: HomeAssistant, step: str, expected_step_id: str
    ):
        entry = _hybrid_entry(hass)
        flow = await self._reconfigure_flow(hass, entry)
        with patch(
            "custom_components.eg4_web_monitor._config_flow.list_serial_ports",
            new=AsyncMock(return_value=[]),
        ):
            result = await getattr(flow, f"async_step_{step}")()
        assert result["step_id"] == expected_step_id


class TestNewSetupForExistingStation:
    """Add Integration for a station that already has an entry."""

    async def test_multi_station_selection_aborts_naming_entry(
        self, hass: HomeAssistant
    ):
        from tests.conftest import create_mock_station

        entry = _hybrid_entry(hass)
        before = dict(entry.data)
        stations = [
            create_mock_station(123, "Test Plant"),
            create_mock_station(456, "Other Plant"),
        ]
        with _mock_luxpower_client(stations=stations):
            result = await _init_and_select_cloud(hass)
            result = await _submit_cloud_credentials(hass, result)
            assert result["step_id"] == "cloud_station"
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_PLANT_ID: "123"}
            )

        assert result["type"] == data_entry_flow.FlowResultType.ABORT
        assert result["reason"] == "station_already_configured"
        assert result["description_placeholders"] == {"entry_title": ENTRY_TITLE}
        assert len(hass.config_entries.async_entries(DOMAIN)) == 1
        assert dict(entry.data) == before

    async def test_single_station_auto_select_aborts_naming_entry(
        self, hass: HomeAssistant
    ):
        from tests.conftest import create_mock_station

        entry = _hybrid_entry(hass)
        with _mock_luxpower_client(stations=[create_mock_station(123, "Test Plant")]):
            result = await _init_and_select_cloud(hass)
            result = await _submit_cloud_credentials(hass, result)

        assert result["type"] == data_entry_flow.FlowResultType.ABORT
        assert result["reason"] == "station_already_configured"
        assert result["description_placeholders"]["entry_title"] == entry.title
        assert len(hass.config_entries.async_entries(DOMAIN)) == 1

    async def test_other_station_on_same_account_still_proceeds(
        self, hass: HomeAssistant
    ):
        from tests.conftest import create_mock_station

        _hybrid_entry(hass)
        stations = [
            create_mock_station(123, "Test Plant"),
            create_mock_station(456, "Other Plant"),
        ]
        with _mock_luxpower_client(stations=stations):
            result = await _init_and_select_cloud(hass)
            result = await _submit_cloud_credentials(hass, result)
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_PLANT_ID: "456"}
            )

        assert result["type"] == data_entry_flow.FlowResultType.MENU
        assert result["step_id"] == "cloud_add_local"

    async def test_ignored_entry_does_not_block_new_setup(self, hass: HomeAssistant):
        """An ignored entry is not an installation the user can reconfigure.

        Home Assistant lets a user-started setup configure over a
        ``SOURCE_IGNORE`` entry and replaces it, so neither the early abort nor
        the ``_create_entry`` identity check may point the user at it.
        """
        from tests.conftest import create_mock_station

        MockConfigEntry(
            domain=DOMAIN,
            title="Ignored station",
            data={},
            source=config_entries.SOURCE_IGNORE,
            unique_id="test@example.com_123",
        ).add_to_hass(hass)

        stations = [
            create_mock_station(123, "Test Plant"),
            create_mock_station(456, "Other Plant"),
        ]
        with _mock_luxpower_client(stations=stations):
            result = await _init_and_select_cloud(hass)
            result = await _submit_cloud_credentials(hass, result)
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_PLANT_ID: "123"}
            )
            assert result["type"] == data_entry_flow.FlowResultType.MENU
            assert result["step_id"] == "cloud_add_local"
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"next_step_id": "cloud_finish"}
            )

        assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
        active = hass.config_entries.async_entries(DOMAIN, include_ignore=False)
        assert [e.unique_id for e in active] == ["test@example.com_123"]

    async def test_finish_backstop_refuses_entry_created_meanwhile(
        self, hass: HomeAssistant
    ):
        """The identity check in _create_entry is unchanged and still blocks.

        An entry for the station appears after station selection (for example
        from a second browser tab). Finish Setup must still refuse to create a
        second entry, and now names the owner.
        """
        from tests.conftest import create_mock_station

        stations = [
            create_mock_station(123, "Test Plant"),
            create_mock_station(456, "Other Plant"),
        ]
        with _mock_luxpower_client(stations=stations):
            result = await _init_and_select_cloud(hass)
            result = await _submit_cloud_credentials(hass, result)
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_PLANT_ID: "123"}
            )
            assert result["step_id"] == "cloud_add_local"

            entry = _hybrid_entry(hass)
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"next_step_id": "cloud_finish"}
            )

        assert result["type"] == data_entry_flow.FlowResultType.ABORT
        assert result["reason"] == "station_already_configured"
        assert result["description_placeholders"]["entry_title"] == entry.title
        assert len(hass.config_entries.async_entries(DOMAIN)) == 1


def test_duplicate_station_text_points_to_reconfigure():
    """The abort no longer claims each station needs a separate instance."""
    import json
    from pathlib import Path

    strings = json.loads(
        (
            Path(__file__).parent.parent
            / "custom_components"
            / "eg4_web_monitor"
            / "strings.json"
        ).read_text()
    )
    abort = strings["config"]["abort"]
    assert "separate integration instance" not in abort["already_configured"]
    for reason in ("already_configured", "station_already_configured"):
        assert "Reconfigure" in abort[reason]
        assert "Manage Local Devices" in abort[reason]
    assert "{entry_title}" in abort["station_already_configured"]
