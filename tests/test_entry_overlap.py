"""Advisory Repairs for existing installations with competing entries (#730)."""

from dataclasses import replace
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import (
    SOURCE_IGNORE,
    ConfigEntryDisabler,
    ConfigEntryState,
)
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor import async_setup, repair_registry
from custom_components.eg4_web_monitor.const import DOMAIN

FIRST = "1234A56789"
SECOND = "9876543210"


def _entry(hass, title, mode, **data):
    if mode in ("http", "hybrid"):
        data.setdefault("plant_id", "123")
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        title=title,
        data={"connection_type": mode, **data},
    )
    entry.add_to_hass(hass)
    return entry


def _coordinator(entry, inverters, mid_devices=()):
    return SimpleNamespace(
        client=None,
        async_shutdown=AsyncMock(),
        station=SimpleNamespace(
            id=int(entry.data.get("plant_id", 0)),
            all_inverters=[SimpleNamespace(serial_number=sn) for sn in inverters],
            all_mid_devices=[SimpleNamespace(serial_number=sn) for sn in mid_devices],
        ),
    )


def _load_cloud(hass, entry, inverters, mid_devices=()):
    entry.runtime_data = _coordinator(entry, inverters, mid_devices)
    entry.mock_state(hass, ConfigEntryState.LOADED)


def _issues(hass):
    return [
        issue
        for issue in ir.async_get(hass).issues.values()
        if issue.domain == DOMAIN and issue.active
    ]


async def test_legacy_cloud_and_two_local_entries(hass):
    """A station without saved serials discovers both competing dongles."""
    cloud = _entry(hass, "Roof", "http")
    left = _entry(hass, "West", "local", local_transports=[{"serial": FIRST}])
    right = _entry(hass, "East", "dongle", inverter_serial=SECOND)
    await async_setup(hass, {})
    assert not _issues(hass)

    _load_cloud(hass, cloud, [SECOND, FIRST])
    (issue,) = _issues(hass)
    assert issue.translation_key == "overlapping_entries"
    assert issue.severity == ir.IssueSeverity.WARNING
    assert not issue.is_fixable and not issue.is_persistent
    details = issue.translation_placeholders["conflicts"]
    assert details.count(FIRST) == details.count(SECOND) == 1
    assert all(title in details for title in ("West", "East", "Roof"))
    assert FIRST not in json.dumps(issue.to_json())
    assert "Roof" not in json.dumps(issue.to_json())
    assert not dr.async_get(hass).devices

    hass.config_entries.async_update_entry(right, title="New East")
    (updated,) = _issues(hass)
    assert updated.issue_id == issue.issue_id
    assert "New East" in updated.translation_placeholders["conflicts"]
    hass.config_entries.async_update_entry(left, data={"connection_type": "local"})
    (remaining,) = _issues(hass)
    assert FIRST not in remaining.translation_placeholders["conflicts"]
    assert SECOND in remaining.translation_placeholders["conflicts"]
    await hass.config_entries.async_remove(right.entry_id)
    assert not _issues(hass)


async def test_distinct_entries_not_sources_or_titles(hass):
    """A hybrid's local and cloud claims count once, even with a shared MID."""
    hybrid = _entry(
        hass,
        "Home",
        "hybrid",
        local_transports=[{"serial": FIRST}],
        cloud_device_serials=[FIRST],
    )
    _load_cloud(hass, hybrid, [FIRST], [SECOND])
    await async_setup(hass, {})
    assert not _issues(hass)
    other = _entry(hass, "Home", "local", local_transports=[{"serial": SECOND}])
    other.mock_state(hass, ConfigEntryState.SETUP_RETRY)
    (issue,) = _issues(hass)
    details = issue.translation_placeholders["conflicts"]
    assert details.count("Home") == 2
    assert SECOND in details and FIRST not in details
    await hass.config_entries.async_set_disabled_by(
        other.entry_id, ConfigEntryDisabler.USER
    )
    assert not _issues(hass)


async def test_no_registry_or_stale_inventory_false_positives(hass):
    """Old associations, derived devices and disabled entries are not owners."""
    cloud = _entry(hass, "Plant", "http", cloud_device_serials=[FIRST])
    _load_cloud(hass, cloud, [SECOND])
    local = _entry(
        hass,
        "Local",
        "local",
        local_transports=[{"serial": FIRST, "dongle_serial": SECOND}],
        cloud_device_serials=[SECOND],
    )
    _entry(hass, "Direct battery", "battery_bus", inverter_serial=FIRST)
    for options in (
        {"source": SOURCE_IGNORE},
        {"disabled_by": ConfigEntryDisabler.USER},
    ):
        MockConfigEntry(
            domain=DOMAIN,
            data={"connection_type": "modbus", "inverter_serial": FIRST},
            **options,
        ).add_to_hass(hass)
    registry = dr.async_get(hass)
    for identifier in (
        FIRST,
        "parallel_group_a",
        "station_123",
        f"{FIRST}_battery_bank",
    ):
        for entry in (cloud, local):
            registry.async_get_or_create(
                config_entry_id=entry.entry_id, identifiers={(DOMAIN, identifier)}
            )
    devices = list(registry.devices)
    await async_setup(hass, {})
    assert not _issues(hass)
    assert list(registry.devices) == devices


async def test_cloud_reload_preserves_dismissal_until_resolved(hass):
    """A reload does not forget a dismissal or let stale station data win."""
    cloud = _entry(hass, "Cloud", "http", cloud_device_serials=[FIRST])
    _entry(hass, "Local", "modbus", inverter_serial=FIRST)
    await async_setup(hass, {})
    assert not _issues(hass)
    _load_cloud(hass, cloud, [FIRST])
    (issue,) = _issues(hass)
    dismissed = ir.async_get(hass).async_ignore(DOMAIN, issue.issue_id, True)
    cloud.mock_state(hass, ConfigEntryState.NOT_LOADED)
    _load_cloud(hass, cloud, [FIRST])
    assert _issues(hass) == [dismissed]
    hass.config_entries.async_update_entry(
        cloud, data={**cloud.data, "plant_id": "456"}
    )
    assert not _issues(hass)
    _load_cloud(hass, cloud, [SECOND])
    assert not _issues(hass)


async def test_existing_local_claims_at_startup(hass):
    """Group all claimants once even with duplicate rows and malformed data."""
    _entry(hass, "First", "modbus", inverter_serial=FIRST)
    _entry(hass, "Second", "dongle", inverter_serial=FIRST)
    local = _entry(
        hass,
        "Third",
        "local",
        local_transports=[{"serial": FIRST.lower()}, {"serial": FIRST}, None],
    )
    for title in ("Other", "Another"):
        _entry(
            hass,
            title,
            "local",
            local_transports=[
                {"serial": value}
                for value in (None, 1234567890, "", "parallel_group_a", "station_12")
            ],
        )
    await async_setup(hass, {})
    (issue,) = _issues(hass)
    details = issue.translation_placeholders["conflicts"]
    assert details.count(FIRST) == details.count("Third") == 1
    assert "First" in details and "Second" in details
    assert "Other" not in details and "Another" not in details
    assert local.entry_id[-6:] in details


async def test_restart_dismissal_clears_on_removal_before_discovery(hass):
    """An unconfirmed cloud entry cannot keep a resolved warning dismissed forever."""
    await repair_registry.async_initialize(hass)
    registry = ir.async_get(hass)
    issue_id = repair_registry.repair_issue_id(hass, "overlapping_entries")
    stored = registry.async_get_or_create(
        DOMAIN,
        issue_id,
        is_fixable=False,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="overlapping_entries",
    )
    registry.issues[DOMAIN, issue_id] = replace(
        stored, active=False, dismissed_version="2026.11.1", translation_key=None
    )
    _entry(hass, "Cloud", "http")
    local = _entry(hass, "Local", "modbus", inverter_serial=FIRST)
    await async_setup(hass, {})
    assert registry.async_get_issue(DOMAIN, issue_id).dismissed_version
    await hass.config_entries.async_remove(local.entry_id)
    assert registry.async_get_issue(DOMAIN, issue_id) is None


async def test_real_entry_setup_and_station_reload(hass):
    """Drive HA's actual state signals with no transports or platform forwarding."""
    cloud = _entry(hass, "Cloud", "http")
    local = _entry(hass, "Dongle", "local", local_transports=[{"serial": FIRST}])
    inventory = [FIRST]

    async def setup_without_hardware(hass, entry):
        entry.runtime_data = _coordinator(entry, inventory if entry is cloud else [])
        return True

    with patch(
        "custom_components.eg4_web_monitor._async_setup_entry", setup_without_hardware
    ):
        assert await hass.config_entries.async_setup(cloud.entry_id)
        await hass.async_block_till_done()
        assert local.state is ConfigEntryState.LOADED
        (issue,) = _issues(hass)
        assert FIRST in issue.translation_placeholders["conflicts"]
        inventory[:] = [SECOND]
        assert await hass.config_entries.async_reload(cloud.entry_id)
        assert not _issues(hass)
