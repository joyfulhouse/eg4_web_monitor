"""Issue #739: device type code 38 (EG4 6000XP variant) stored as EG4_HYBRID.

Local discovery classified the inverter family from a hard-coded table that
lacked code 38, so unrecognized codes fell through to ``EG4_HYBRID``. pylxpweb
already maps 38 to ``EG4_OFFGRID`` and corrects the transport register map at
runtime, but the stored config entry stayed wrong. The static first refresh,
platform setup and the family-gated registry cleanups all read the stored
family, so these inverters were treated as EG4_HYBRID during setup.

Covered here:
- discovery derives the family from pylxpweb's device-type table (38, and
  every other code pylxpweb maps);
- an already-stored wrong family is corrected in place at setup, before the
  coordinator reads it, without changing unique IDs, device identifiers or
  entity IDs;
- after the correction the static first refresh resolves EG4_OFFGRID, so the
  family-gated registry cleanups keep genuine off-grid sensors.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import homeassistant.helpers.device_registry as dr
import homeassistant.helpers.entity_registry as er
import pytest
from homeassistant.core import HomeAssistant
from pylxpweb.devices.inverters import DEVICE_TYPE_CODE_TO_FAMILY
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor import repair_registry as ir
from custom_components.eg4_web_monitor import (
    _async_cleanup_deprecated_battery_discharge_power_entities,
    _async_cleanup_family_excluded_entities,
    async_setup_entry,
)
from custom_components.eg4_web_monitor._config_flow.discovery import (
    _read_device_info_from_transport,
    build_device_config,
    detect_grid_type,
)
from custom_components.eg4_web_monitor.const import (
    CONF_CONNECTION_TYPE,
    CONF_DST_SYNC,
    CONF_LIBRARY_DEBUG,
    CONF_LOCAL_TRANSPORTS,
    CONNECTION_TYPE_LOCAL,
    DOMAIN,
)
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator

PRIMARY = "SYNTH00038"
SECONDARY = "SYNTH00039"


def _transport(device_type_code: int) -> MagicMock:
    """Read-only discovery transport; HOLD_MODEL is unreadable."""
    transport = MagicMock()
    transport.read_device_type = AsyncMock(return_value=device_type_code)
    transport.read_firmware_version = AsyncMock(return_value="ccaa-1515")
    transport.read_parallel_config = AsyncMock(return_value=0)
    transport.read_parameters = AsyncMock(side_effect=Exception("no HOLD_MODEL"))
    runtime = MagicMock()
    runtime.pv_total_power = 0.0
    runtime.battery_soc = 99
    transport.read_runtime = AsyncMock(return_value=runtime)
    return transport


def _stored_transport(serial: str, host: str, family: str = "EG4_HYBRID") -> dict:
    """A wifi_dongle transport as v3.5.0 discovery stored it for code 38."""
    return {
        "transport_type": "wifi_dongle",
        "serial": serial,
        "model": "EG4-12KXP",
        "inverter_family": family,
        "device_type_code": 38,
        "firmware_version": "ccaa-1515",
        "is_gridboss": False,
        "parallel_number": 2,
        "parallel_master_slave": 1,
        "parallel_phase": 0,
        "host": host,
        "port": 8000,
        "dongle_serial": f"D{serial[1:]}",
    }


def _local_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="EG4 - Local 739",
        data={
            CONF_CONNECTION_TYPE: CONNECTION_TYPE_LOCAL,
            CONF_DST_SYNC: False,
            CONF_LIBRARY_DEBUG: False,
            CONF_LOCAL_TRANSPORTS: [
                _stored_transport(PRIMARY, "192.0.2.38"),
                _stored_transport(SECONDARY, "192.0.2.39"),
            ],
        },
        options={},
        entry_id="issue_739_entry",
        unique_id="local_issue_739",
        version=3,
    )


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


async def test_type_38_rating_six_identifies_a_6000xp() -> None:
    """Discovery must preserve the type-specific 6 kW rating (#740)."""
    transport = _transport(38)
    transport.read_parameters = AsyncMock(return_value={0: 0x0AC1, 1: 9})
    device = await _read_device_info_from_transport(transport, PRIMARY)
    assert device.model == "EG4-6KXP"
    assert device.family == "EG4_OFFGRID"


async def test_discovery_classifies_type_38_as_offgrid() -> None:
    """Code 38 is stored as EG4_OFFGRID (it was EG4_HYBRID before the fix)."""
    device = await _read_device_info_from_transport(_transport(38), PRIMARY)

    assert device.device_type_code == 38
    assert device.family == "EG4_OFFGRID"
    assert device.model == "6000XP"
    assert not device.is_gridboss

    config = build_device_config(
        device, "wifi_dongle", host="192.0.2.38", port=8000, dongle_serial="D0000038"
    )
    assert config["inverter_family"] == "EG4_OFFGRID"
    assert config["device_type_code"] == 38


@pytest.mark.parametrize(
    ("device_type_code", "family"),
    sorted((code, family.value) for code, family in DEVICE_TYPE_CODE_TO_FAMILY.items()),
)
async def test_discovery_family_matches_pylxpweb_for_every_mapped_code(
    device_type_code: int, family: str
) -> None:
    """Discovery cannot disagree with the family pylxpweb applies at runtime."""
    device = await _read_device_info_from_transport(
        _transport(device_type_code), PRIMARY
    )

    assert device.family == family
    assert device.model != "Unknown"


@pytest.mark.parametrize(
    ("code", "model", "grid_type"),
    [
        (0, "Unknown", "split_phase"),
        (12, "LXP-EU 12K", "three_phase"),
        (20, "LXP", "split_phase"),
        (38, "6000XP", "split_phase"),
        (44, "LXP-LB-BR 10K", "split_phase"),
        (50, "GridBOSS", "split_phase"),
        (54, "12000XP", "split_phase"),
        (2092, "18kPV", "split_phase"),
        (2102, "12000XP", "split_phase"),
        (10284, "FlexBOSS21", "split_phase"),
        (16390, "SNA PRO-EU", "single_phase"),
        (9999, "Unknown", "split_phase"),
    ],
)
async def test_discovery_defaults_per_type_code(
    code: int, model: str, grid_type: str
) -> None:
    """The model before HOLD_MODEL refines it, and the suggested grid type."""
    device = await _read_device_info_from_transport(_transport(code), PRIMARY)
    assert (device.model, detect_grid_type(device)) == (model, grid_type)


async def test_discovery_keeps_default_for_codes_pylxpweb_does_not_map() -> None:
    """Unmapped codes keep the historical EG4_HYBRID default; GridBOSS is MID."""
    unknown = await _read_device_info_from_transport(_transport(9999), PRIMARY)
    assert (unknown.model, unknown.family) == ("Unknown", "EG4_HYBRID")

    gridboss = await _read_device_info_from_transport(_transport(50), PRIMARY)
    assert (gridboss.model, gridboss.family) == ("GridBOSS", "MID_DEVICE")
    assert gridboss.is_gridboss


# ---------------------------------------------------------------------------
# Already-stored entries
# ---------------------------------------------------------------------------


async def test_setup_corrects_stored_family_before_coordinator_reads_it(
    hass: HomeAssistant,
) -> None:
    """A stored EG4_HYBRID/code-38 entry is fixed in place at setup.

    Fails before the fix: the coordinator was built from the stored
    EG4_HYBRID family and its static first refresh produced the EG4_HYBRID
    feature profile for an EG4_OFFGRID inverter.
    """
    entry = _local_entry()
    entry.add_to_hass(hass)

    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    devices = {
        serial: device_registry.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, serial)}
        )
        for serial in (PRIMARY, SECONDARY)
    }
    entities = {
        (serial, key): entity_registry.async_get_or_create(
            domain,
            DOMAIN,
            f"{serial}_{key}",
            config_entry=entry,
            device_id=devices[serial].id,
        )
        for serial in (PRIMARY, SECONDARY)
        for domain, key in (
            ("sensor", "battery_voltage"),
            ("sensor", "eps_apparent_power_l1"),
            ("switch", "off_grid_mode"),
        )
    }
    before_data = {k: v for k, v in entry.data.items() if k != CONF_LOCAL_TRANSPORTS}

    static_families: dict[str, Any] = {}

    def _build_coordinator(hass_arg: HomeAssistant, entry_arg: Any) -> MagicMock:
        real = EG4DataUpdateCoordinator(hass_arg, entry_arg)
        static = real._build_static_local_data()
        for serial, device_data in static["devices"].items():
            if device_data.get("type") == "inverter":
                static_families[serial] = device_data["features"].get("inverter_family")
        coordinator = MagicMock()
        coordinator._async_load_pv_string_lifetime_state = AsyncMock()
        coordinator.async_wait_for_missing_parameters = AsyncMock(return_value=True)
        coordinator.async_config_entry_first_refresh = AsyncMock()
        return coordinator

    with (
        patch(
            "custom_components.eg4_web_monitor.EG4DataUpdateCoordinator",
            side_effect=_build_coordinator,
        ),
        patch.object(
            hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
        ),
        patch.object(hass.config_entries, "async_reload", new=AsyncMock()) as reload,
    ):
        assert await async_setup_entry(hass, entry)

    # The coordinator saw the corrected family for both parallel inverters.
    assert static_families == {PRIMARY: "EG4_OFFGRID", SECONDARY: "EG4_OFFGRID"}

    # Only inverter_family changed; everything else is byte-identical.
    stored = {t["serial"]: t for t in entry.data[CONF_LOCAL_TRANSPORTS]}
    for serial, host in ((PRIMARY, "192.0.2.38"), (SECONDARY, "192.0.2.39")):
        expected = _stored_transport(serial, host, family="EG4_OFFGRID")
        assert stored[serial] == expected
    assert {
        k: v for k, v in entry.data.items() if k != CONF_LOCAL_TRANSPORTS
    } == before_data
    assert entry.unique_id == "local_issue_739"
    assert entry.version == 3
    reload.assert_not_called()

    # Devices and entities are untouched: same IDs, same unique IDs.
    for serial, device in devices.items():
        current = device_registry.async_get(device.id)
        assert current is not None
        assert current.identifiers == {(DOMAIN, serial)}
    for (serial, key), entity in entities.items():
        current_entity = entity_registry.async_get(entity.entity_id)
        assert current_entity is not None
        assert current_entity.unique_id == f"{serial}_{key}"
        assert current_entity.device_id == devices[serial].id


async def test_correction_is_idempotent_and_logged_once(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """A second setup finds nothing to correct and logs nothing."""
    from custom_components.eg4_web_monitor import (
        _async_correct_stored_inverter_families,
    )

    entry = _local_entry()
    entry.add_to_hass(hass)

    with caplog.at_level("INFO"):
        _async_correct_stored_inverter_families(hass, entry)
    corrected = [r for r in caplog.records if "Corrected stored inverter" in r.message]
    assert len(corrected) == 2
    assert all("EG4_HYBRID to EG4_OFFGRID" in r.getMessage() for r in corrected)

    data_after_first = entry.data
    caplog.clear()
    with caplog.at_level("INFO"):
        _async_correct_stored_inverter_families(hass, entry)
    assert not [r for r in caplog.records if "Corrected stored" in r.message]
    assert entry.data is data_after_first


async def test_corrected_static_refresh_keeps_offgrid_sensors(
    hass: HomeAssistant,
) -> None:
    """The setup-time registry cleanups no longer purge genuine 6000XP sensors.

    With the stored EG4_HYBRID family the static first refresh resolved
    EG4_HYBRID, so the cleanups that run right after it removed the
    EPS apparent-power sensors (#548 gate) and Battery Discharge Power (#197
    gate) that are real measurements on EG4_OFFGRID hardware.
    """
    from custom_components.eg4_web_monitor import (
        _async_correct_stored_inverter_families,
    )

    await ir.async_initialize(hass)
    entry = _local_entry()
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    kept = [
        registry.async_get_or_create(
            "sensor", DOMAIN, f"{PRIMARY}_{key}", config_entry=entry
        )
        for key in (
            "eps_apparent_power_l1",
            "eps_apparent_power_l2",
            "battery_discharge_power",
        )
    ]

    _async_correct_stored_inverter_families(hass, entry)
    coordinator = EG4DataUpdateCoordinator(hass, entry)
    coordinator.data = coordinator._build_static_local_data()
    assert (
        coordinator.data["devices"][PRIMARY]["features"]["inverter_family"]
        == "EG4_OFFGRID"
    )

    _async_cleanup_deprecated_battery_discharge_power_entities(hass, entry, coordinator)
    _async_cleanup_family_excluded_entities(hass, entry, coordinator)

    for entity in kept:
        assert registry.async_get(entity.entity_id) is not None


@pytest.mark.parametrize(
    ("transport", "reason"),
    [
        (
            {"serial": "SYNTH00054", "inverter_family": "SNA", "device_type_code": 54},
            "legacy alias of the right family",
        ),
        ({"serial": "SYNTH00055", "inverter_family": "EG4_HYBRID"}, "no stored code"),
        (
            {
                "serial": "SYNTH00056",
                "inverter_family": "EG4_HYBRID",
                "device_type_code": 9999,
            },
            "code pylxpweb does not map",
        ),
        (
            {
                "serial": "SYNTH00050",
                "inverter_family": "MID_DEVICE",
                "device_type_code": 50,
                "is_gridboss": True,
            },
            "GridBOSS",
        ),
        (
            {
                "serial": "SYNTH02092",
                "inverter_family": "EG4_HYBRID",
                "device_type_code": 2092,
            },
            "already correct",
        ),
    ],
)
def test_correction_leaves_consistent_or_unprovable_entries_alone(
    transport: dict[str, Any], reason: str
) -> None:
    """Nothing is rewritten without a positive pylxpweb classification."""
    from custom_components.eg4_web_monitor._config_flow.helpers import (
        correct_stored_inverter_families,
    )

    new_data, corrections = correct_stored_inverter_families(
        {CONF_LOCAL_TRANSPORTS: [transport]}
    )
    assert new_data is None, reason
    assert corrections == []


# ---------------------------------------------------------------------------
# Stale reconfigure flow (PR #742 review M1)
# ---------------------------------------------------------------------------


async def _open_reconfigure_devices(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    """Open a reconfigure flow (snapshotting transports) at the Devices menu."""
    from homeassistant import config_entries, data_entry_flow

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    assert result["step_id"] == "reconfigure_menu"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "reconfigure_devices"}
    )
    assert result["type"] == data_entry_flow.FlowResultType.MENU
    return str(result["flow_id"])


async def _save_reconfigure_devices(hass: HomeAssistant, flow_id: str) -> None:
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"next_step_id": "reconfigure_devices_save"}
    )
    assert result["reason"] == "reconfigure_successful"


async def test_stale_reconfigure_save_cannot_restore_wrong_family(
    hass: HomeAssistant,
) -> None:
    """A flow opened before the correction saves the corrected family.

    Fails on 71413f5: the flow snapshotted the EG4_HYBRID transports and
    Devices -> Save wrote them back over the corrected entry.
    """
    from custom_components.eg4_web_monitor import (
        _async_correct_stored_inverter_families,
    )

    entry = _local_entry()
    entry.add_to_hass(hass)
    flow_id = await _open_reconfigure_devices(hass, entry)

    _async_correct_stored_inverter_families(hass, entry)
    await _save_reconfigure_devices(hass, flow_id)

    stored = {t["serial"]: t for t in entry.data[CONF_LOCAL_TRANSPORTS]}
    assert stored[PRIMARY] == _stored_transport(PRIMARY, "192.0.2.38", "EG4_OFFGRID")
    assert stored[SECONDARY] == _stored_transport(
        SECONDARY, "192.0.2.39", "EG4_OFFGRID"
    )
    assert entry.unique_id == "local_issue_739"


async def test_reconfigure_save_interleaved_with_setup_keeps_offgrid_sensors(
    hass: HomeAssistant,
) -> None:
    """Review M1 interleaving through the real setup and flow manager.

    A reconfigure flow is open before setup. While setup is suspended in the
    endpoint shutdown retry, the flow saves its stale snapshot. Fails on
    71413f5: the coordinator was built from the restored EG4_HYBRID family and
    the setup cleanups deleted the three genuine off-grid sensors.
    """
    entry = _local_entry()
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    sensors = [
        registry.async_get_or_create(
            "sensor", DOMAIN, f"{PRIMARY}_{key}", config_entry=entry
        )
        for key in (
            "eps_apparent_power_l1",
            "eps_apparent_power_l2",
            "battery_discharge_power",
        )
    ]
    flow_id = await _open_reconfigure_devices(hass, entry)

    async def _retry_shutdowns_with_interleaved_save(*_args: Any) -> None:
        await _save_reconfigure_devices(hass, flow_id)

    static_families: dict[str, Any] = {}

    def _build_coordinator(hass_arg: HomeAssistant, entry_arg: Any) -> MagicMock:
        real = EG4DataUpdateCoordinator(hass_arg, entry_arg)
        static = real._build_static_local_data()
        for serial, device_data in static["devices"].items():
            if device_data.get("type") == "inverter":
                static_families[serial] = device_data["features"].get("inverter_family")
        coordinator = MagicMock()
        coordinator.data = static
        coordinator.entry = entry_arg
        coordinator.config_entry = entry_arg
        coordinator._async_load_pv_string_lifetime_state = AsyncMock()
        coordinator.async_wait_for_missing_parameters = AsyncMock(return_value=True)
        coordinator.async_config_entry_first_refresh = AsyncMock()
        return coordinator

    registry_obj = MagicMock()
    registry_obj.async_retry_failed_shutdowns = AsyncMock(
        side_effect=_retry_shutdowns_with_interleaved_save
    )
    with (
        patch(
            "custom_components.eg4_web_monitor.get_endpoint_bus_registry",
            return_value=registry_obj,
        ),
        patch(
            "custom_components.eg4_web_monitor.EG4DataUpdateCoordinator",
            side_effect=_build_coordinator,
        ),
        patch.object(
            hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
        ),
    ):
        assert await async_setup_entry(hass, entry)

    registry_obj.async_retry_failed_shutdowns.assert_awaited_once()
    assert static_families == {PRIMARY: "EG4_OFFGRID", SECONDARY: "EG4_OFFGRID"}
    assert {t["inverter_family"] for t in entry.data[CONF_LOCAL_TRANSPORTS]} == {
        "EG4_OFFGRID"
    }
    for entity in sensors:
        assert registry.async_get(entity.entity_id) is not None
