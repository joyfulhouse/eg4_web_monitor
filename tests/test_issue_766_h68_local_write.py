"""Local H68 (AC Charge Start Time 1) on the one display-verified unit (#766).

The evidence is one EG4_OFFGRID 12000XP 15 kW unit (type 54, EG4-15KXP,
ceaa-0709). A display edit moved raw H68 and was restored. A guarded local
FC06 write appeared on the unit's own display. Published model and firmware
are cached, so the write re-reads serial, H19, H0-H1 and H7-H10 on the bus
before the single FC06. Everything else keeps the #558 fail-closed routing.
"""

from datetime import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.exceptions import HomeAssistantError

from pylxpweb.transports._register_readers import decode_firmware_from_registers
from pylxpweb.transports.config import TransportConfig, TransportType
from custom_components.eg4_web_monitor.const import (
    CONNECTION_TYPE_LOCAL,
    DOMAIN,
    INVERTER_FAMILY_EG4_OFFGRID,
    SCHEDULE_TIME_TYPES,
)
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.time import EG4ScheduleTimeEntity
from custom_components.eg4_web_monitor.utils import (
    ac_charge_start_1_local_allowed,
    allows_local_ac_charge_start_1_write,
)
from tests.test_offgrid_write_routing import SERIAL, _prep

# HOLD_MODEL low byte bits 5-7 carry the power rating; 7 decodes to 15 kW.
H0_15KW = 7 << 5
# The reporter's raw H7-H10 words.
FW_WORDS = {7: 0x6563, 8: 0x6161, 9: 0x0700, 10: 0x0109}
BLOCKED = r"register {}\b.*not hardware-verified.*cloud API only.*558"


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        data={"username": "user", "password": "pass", "plant_id": "12345"},
    )


def _device(**overrides: Any) -> dict[str, Any]:
    device: dict[str, Any] = {
        "type": "inverter",
        "model": "EG4-15KXP",
        "serial": SERIAL,
        "firmware_version": "ceaa-0709",
        "features": {
            "inverter_family": INVERTER_FAMILY_EG4_OFFGRID,
            "device_type_code": 54,
        },
    }
    for key, value in overrides.items():
        if key in ("inverter_family", "device_type_code", "family_source"):
            device["features"][key] = value
        else:
            device[key] = value
    return device


def _spec(key: str) -> Any:
    return next(spec for spec in SCHEDULE_TIME_TYPES if spec.key == key)


def test_reporter_raw_words_decode_to_gated_firmware() -> None:
    """The reporter's FC03 H7-H10 words give the gated string.

    The decode keeps H9's high byte and H10's low byte only, so this pins the
    string match, not the full build identity.
    """
    assert decode_firmware_from_registers([0x6563, 0x6161, 0x0700, 0x0109]) == (
        "ceaa-0709"
    )


class TestPredicate:
    @pytest.mark.parametrize("firmware", ["ceaa-0709", "CEAA-0709"])
    def test_tested_identity_matches(self, firmware: str) -> None:
        assert allows_local_ac_charge_start_1_write(_device(firmware_version=firmware))

    @pytest.mark.parametrize(
        "overrides",
        [
            pytest.param({"firmware_version": "ceaa-0710"}, id="other-ceaa-build"),
            pytest.param({"firmware_version": "ccaa-1515"}, id="ccaa"),
            pytest.param({"firmware_version": "Unknown"}, id="unknown-firmware"),
            pytest.param({"firmware_version": None}, id="no-firmware"),
            pytest.param({"model": "EG4-12KXP"}, id="12k-rating"),
            pytest.param({"model": "EG4-6KXP"}, id="6000xp"),
            pytest.param({"model": "12000XP"}, id="cloud-model-name"),
            pytest.param({"model": None}, id="no-model"),
            pytest.param({"device_type_code": 38}, id="type-38"),
            pytest.param({"device_type_code": 2102}, id="type-2102"),
            pytest.param(
                {"inverter_family": "EG4_HYBRID", "device_type_code": 2092},
                id="hybrid-family",
            ),
            pytest.param({"family_source": "model_fallback"}, id="model-fallback"),
            pytest.param({"family_source": "configured"}, id="configured-family"),
            pytest.param({"identity_unavailable": True}, id="identity-unavailable"),
            pytest.param({"error": "read failed"}, id="error"),
            pytest.param({"type": "gridboss"}, id="not-inverter"),
        ],
    )
    def test_mismatch_rejects(self, overrides: dict[str, Any]) -> None:
        assert allows_local_ac_charge_start_1_write(_device(**overrides)) is False

    def test_absent_features_reject(self) -> None:
        device = _device()
        del device["features"]
        assert allows_local_ac_charge_start_1_write(device) is False


def _gate_coordinator(**kw: Any) -> MagicMock:
    coordinator = MagicMock()
    coordinator.is_local_only = MagicMock(return_value=kw.get("local_only", True))
    coordinator.has_http_api = MagicMock(return_value=kw.get("http", False))
    coordinator.last_update_success = kw.get("success", True)
    coordinator.data = {"devices": {SERIAL: _device(serial=kw.get("serial", SERIAL))}}
    return coordinator


class TestModeGate:
    def test_pure_local_allows(self) -> None:
        assert ac_charge_start_1_local_allowed(_gate_coordinator(), SERIAL)

    @pytest.mark.parametrize(
        "kw",
        [
            pytest.param({"local_only": False}, id="not-local-only"),
            pytest.param({"http": True}, id="cloud-client"),
            pytest.param({"success": False}, id="last-update-failed"),
            pytest.param({"serial": "SYNTH00002"}, id="serial-mismatch"),
        ],
    )
    def test_rejects(self, kw: dict[str, Any]) -> None:
        assert ac_charge_start_1_local_allowed(_gate_coordinator(**kw), SERIAL) is False


@pytest.fixture
async def local(hass, mock_config_entry, monkeypatch):
    """Real coordinator, endpoint gate and capability on a fake wire."""
    monkeypatch.setattr(
        "custom_components.eg4_web_monitor.coordinator._CONTROL_TRANSACTION_LOCKS", {}
    )
    mock_config_entry.add_to_hass(hass)
    coordinator = EG4DataUpdateCoordinator(hass, mock_config_entry)
    coordinator.connection_type = CONNECTION_TYPE_LOCAL
    coordinator.client = None
    coordinator.last_update_success = True
    coordinator.data = {"devices": {SERIAL: _device()}, "parameters": {SERIAL: {}}}
    wire = MagicMock(serial=SERIAL)
    wire.read_serial_number = AsyncMock(return_value=SERIAL)
    wire.read_device_type = AsyncMock(return_value=54)
    wire.model_words = {0: H0_15KW, 1: 0}
    wire.firmware_words = dict(FW_WORDS)

    async def read_parameters(start: int, count: int) -> dict[int, int]:
        return {0: wire.model_words, 7: wire.firmware_words}[start]

    wire.read_parameters = AsyncMock(side_effect=read_parameters)
    wire.read_firmware_version = AsyncMock(return_value="ceaa-0709")
    wire.write_parameters = AsyncMock(return_value=True)
    coordinator._raw_transport_factory = lambda config: wire
    capability = coordinator._create_bus_capability(
        TransportConfig(
            host="test.invalid",
            port=502,
            serial=SERIAL,
            transport_type=TransportType.MODBUS_TCP,
        )
    )
    inverter = MagicMock(
        serial_number=SERIAL, transport=capability, transport_link_down=False
    )
    coordinator._inverter_cache[SERIAL] = inverter
    entity = EG4ScheduleTimeEntity(
        coordinator, SERIAL, _spec("ac_charge"), 1, is_end=False
    )
    _prep(entity)
    entity._async_refresh_parameters = AsyncMock(return_value=True)
    return coordinator, wire, inverter, entity


class TestVerifiedWrite:
    async def test_writes_h68_after_live_reads(self, local) -> None:
        _, wire, _, entity = local
        await entity.async_set_value(time(14, 30))
        # The reporter's own capture: 14:30 packs to 0x1E0E.
        wire.write_parameters.assert_awaited_once_with({68: 0x1E0E})
        wire.read_serial_number.assert_awaited_once()
        wire.read_device_type.assert_awaited_once()
        assert [c.args for c in wire.read_parameters.await_args_list] == [
            (0, 2),
            (7, 4),
        ]
        # The lossy string decode is not the identity check.
        wire.read_firmware_version.assert_not_awaited()

    async def test_firmware_prefix_case_is_ignored(self, local) -> None:
        _, wire, _, entity = local
        wire.firmware_words.update({7: 0x4543, 8: 0x4141})  # "CEAA"
        await entity.async_set_value(time(14, 30))
        wire.write_parameters.assert_awaited_once_with({68: 0x1E0E})

    @pytest.mark.parametrize(
        ("method", "result"),
        [
            pytest.param("read_serial_number", "SYNTH00002", id="serial"),
            pytest.param("read_device_type", 38, id="type-38"),
            pytest.param("read_device_type", 2102, id="type-2102"),
        ],
    )
    async def test_live_identity_mismatch_never_writes(
        self, local, method, result
    ) -> None:
        _, wire, _, entity = local
        getattr(wire, method).return_value = result
        with pytest.raises(HomeAssistantError, match="identity changed"):
            await entity.async_set_value(time(14, 30))
        wire.write_parameters.assert_not_awaited()

    @pytest.mark.parametrize(
        ("model_words", "firmware_words"),
        [
            pytest.param({0: 6 << 5, 1: 0}, FW_WORDS, id="12kw-model"),
            pytest.param({}, FW_WORDS, id="model-unreadable"),
            pytest.param({0: H0_15KW}, FW_WORDS, id="model-partial"),
            # Decodes to "ceaa-0709" but is not the reporter's words.
            pytest.param(
                {0: H0_15KW, 1: 0},
                {**FW_WORDS, 9: 0x07FF, 10: 0x9909},
                id="lossy-decode-match",
            ),
            # One byte of H9/H10 at a time, so neither word check can hide
            # behind the other. The decoder ignores the first two.
            pytest.param({0: H0_15KW, 1: 0}, {**FW_WORDS, 9: 0x07FF}, id="h9-low-byte"),
            pytest.param(
                {0: H0_15KW, 1: 0}, {**FW_WORDS, 10: 0x9909}, id="h10-high-byte"
            ),
            pytest.param(
                {0: H0_15KW, 1: 0}, {**FW_WORDS, 9: 0x0800}, id="h9-high-byte"
            ),
            pytest.param(
                {0: H0_15KW, 1: 0}, {**FW_WORDS, 10: 0x010A}, id="h10-low-byte"
            ),
            pytest.param(
                {0: H0_15KW, 1: 0}, {**FW_WORDS, 7: 0x6363}, id="other-prefix"
            ),
            pytest.param({0: H0_15KW, 1: 0}, {7: 0x6563, 8: 0x6161}, id="fw-partial"),
        ],
    )
    async def test_live_register_mismatch_never_writes(
        self, local, model_words, firmware_words
    ) -> None:
        _, wire, _, entity = local
        wire.model_words = model_words
        wire.firmware_words = firmware_words
        with pytest.raises(HomeAssistantError, match="identity changed"):
            await entity.async_set_value(time(14, 30))
        wire.write_parameters.assert_not_awaited()

    @pytest.mark.parametrize(
        "failing",
        ["read_serial_number", "read_device_type", "model_words", "firmware_words"],
    )
    async def test_live_read_failure_never_writes(self, local, failing) -> None:
        _, wire, _, entity = local
        if failing in ("read_serial_number", "read_device_type"):
            getattr(wire, failing).side_effect = OSError("bus timeout")
        else:

            async def fail_one(start: int, count: int) -> dict[int, int]:
                if (start == 0) == (failing == "model_words"):
                    raise OSError("bus timeout")
                return {0: wire.model_words, 7: wire.firmware_words}[start]

            wire.read_parameters.side_effect = fail_one
        with pytest.raises(HomeAssistantError, match="bus timeout"):
            await entity.async_set_value(time(14, 30))
        wire.write_parameters.assert_not_awaited()

    async def test_unacknowledged_write_raises(self, local) -> None:
        _, wire, _, entity = local
        wire.write_parameters.return_value = False
        with pytest.raises(HomeAssistantError, match="not acknowledged"):
            await entity.async_set_value(time(14, 30))
        wire.write_parameters.assert_awaited_once()

    @pytest.mark.parametrize(
        "change", ["no-inverter", "inverter-serial", "transport", "link-down"]
    )
    async def test_attachment_checked_before_reads(self, local, change) -> None:
        coordinator, wire, inverter, entity = local
        if change == "no-inverter":
            coordinator._inverter_cache.pop(SERIAL)
        elif change == "inverter-serial":
            inverter.serial_number = "SYNTH00002"
        elif change == "transport":
            inverter.transport = object()
        else:
            inverter.transport_link_down = True
        with pytest.raises(HomeAssistantError):
            await coordinator.write_ac_charge_start_1_verified(SERIAL, 0x1E0E)
        wire.read_serial_number.assert_not_awaited()
        wire.write_parameters.assert_not_awaited()

    @pytest.mark.parametrize(
        "change",
        [
            "family",
            "inverter",
            "inverter-same-transport",
            "cloud",
            "serial",
            "inverter-serial",
            "transport",
            "link-down",
        ],
    )
    async def test_recheck_after_live_reads(self, local, change) -> None:
        coordinator, wire, inverter, entity = local

        async def change_target(start: int, count: int) -> dict[int, int]:
            if start == 0:
                return wire.model_words
            device = coordinator.data["devices"][SERIAL]
            if change == "family":
                device["features"]["family_source"] = "model_fallback"
            elif change == "inverter":
                coordinator._inverter_cache[SERIAL] = MagicMock(serial_number=SERIAL)
            elif change == "inverter-same-transport":
                # A distinct object that passes every attachment check, so only
                # the inverter identity check can refuse it.
                coordinator._inverter_cache[SERIAL] = MagicMock(
                    serial_number=SERIAL,
                    transport=inverter.transport,
                    transport_link_down=False,
                )
            elif change == "cloud":
                coordinator.has_http_api = MagicMock(return_value=True)
            elif change == "serial":
                device["serial"] = "SYNTH00002"
            elif change == "inverter-serial":
                inverter.serial_number = "SYNTH00002"
            elif change == "transport":
                inverter.transport = object()
            else:
                inverter.transport_link_down = True
            return wire.firmware_words

        wire.read_parameters.side_effect = change_target
        with pytest.raises(HomeAssistantError):
            await entity.async_set_value(time(14, 30))
        wire.write_parameters.assert_not_awaited()

    @pytest.mark.parametrize(
        ("schedule", "window", "is_end", "register"),
        [
            ("ac_charge", 1, True, 69),
            ("ac_charge", 2, False, 70),
            ("ac_charge", 3, True, 73),
            ("ac_first", 1, False, 152),
        ],
    )
    async def test_other_schedule_registers_write_locally_in_v4(
        self, local, schedule, window, is_end, register
    ) -> None:
        """v4 lifts the blanket off-grid schedule ban: standard baseline packed
        registers write directly via coordinator.write_register without needing
        the legacy single-unit #766 identity probe."""
        coordinator, wire, _, _ = local
        entity = EG4ScheduleTimeEntity(
            coordinator, SERIAL, _spec(schedule), window, is_end=is_end
        )
        _prep(entity)
        entity._async_refresh_parameters = AsyncMock(return_value=True)
        await entity.async_set_value(time(14, 30))
        wire.write_parameters.assert_awaited_once_with({register: 0x1E0E})
        wire.read_serial_number.assert_not_awaited()

    @pytest.mark.parametrize(
        "overrides",
        [
            pytest.param({"identity_unavailable": True}, id="static-config-data"),
            pytest.param({"firmware_version": "ceaa-0710"}, id="cached-firmware"),
            pytest.param({"model": "EG4-12KXP"}, id="cached-model"),
        ],
    )
    async def test_non_766_offgrid_unit_writes_h68_via_standard_local_path(
        self, local, overrides
    ) -> None:
        """In v4, positively identified EG4_OFFGRID units write H68 locally via
        the standard local-first path without triggering #766 bus identity probes."""
        coordinator, wire, _, entity = local
        coordinator.data["devices"][SERIAL] = _device(**overrides)
        await entity.async_set_value(time(14, 30))
        wire.read_serial_number.assert_not_awaited()
        wire.write_parameters.assert_awaited_once_with({68: 0x1E0E})

    async def test_direct_call_rechecks_gate(self, local) -> None:
        """The coordinator method refuses on its own when the gate is closed."""
        coordinator, wire, _, _ = local
        coordinator.data["devices"][SERIAL]["model"] = "EG4-12KXP"
        with pytest.raises(HomeAssistantError, match="not verified"):
            await coordinator.write_ac_charge_start_1_verified(SERIAL, 0x1E0E)
        wire.write_parameters.assert_not_awaited()

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param(-1, id="negative"),
            pytest.param(0x10000, id="over-16-bit"),
            pytest.param(True, id="bool"),
            pytest.param(0x0018, id="hour-24"),
            pytest.param(0x3C00, id="minute-60"),
            pytest.param(0xFFFF, id="all-ones"),
            # Low byte 0 and ``>> 8`` of -1 pass both byte checks.
            pytest.param(-256, id="negative-passing-byte-checks"),
        ],
    )
    async def test_rejects_out_of_range_value(self, local, value) -> None:
        coordinator, wire, _, _ = local
        with pytest.raises(HomeAssistantError, match="Invalid"):
            await coordinator.write_ac_charge_start_1_verified(SERIAL, value)
        wire.write_parameters.assert_not_awaited()

    async def test_accepts_last_minute_of_day(self, local) -> None:
        coordinator, wire, _, _ = local
        assert await coordinator.write_ac_charge_start_1_verified(SERIAL, 0x3B17)
        wire.write_parameters.assert_awaited_once_with({68: 0x3B17})

    async def test_detached_before_admission_reads_nothing(self, local) -> None:
        """A target detached while waiting for the bus gets no reads at all."""
        coordinator, wire, _, _ = local
        resolve = coordinator.ac_charge_start_1_capability
        calls = 0

        def detach_after_first(serial: str) -> Any:
            nonlocal calls
            calls += 1
            return resolve(serial) if calls == 1 else None

        coordinator.ac_charge_start_1_capability = detach_after_first
        with pytest.raises(HomeAssistantError, match="identity changed"):
            await coordinator.write_ac_charge_start_1_verified(SERIAL, 0x1E0E)
        wire.read_serial_number.assert_not_awaited()
        wire.write_parameters.assert_not_awaited()

    async def test_other_local_transport_refuses_at_precheck(self, local) -> None:
        coordinator, wire, _, _ = local
        coordinator.get_local_transport = MagicMock(return_value=object())
        with pytest.raises(HomeAssistantError, match="not verified"):
            await coordinator.write_ac_charge_start_1_verified(SERIAL, 0x1E0E)
        wire.write_parameters.assert_not_awaited()


def _closing(coordinator: Any, capability: Any) -> None:
    coordinator._endpoint_bus_registry.begin_shutdown_capabilities([capability])


def _tracked_by_other_capability(coordinator: Any, capability: Any) -> None:
    """Leave this serial's only tracked config on a second capability.

    The inverter's capability still validates against that config (same
    endpoint owner, same serial, open record). Only the tracked-config
    identity check can tell it is not the capability the config belongs to.
    """
    config = coordinator._bus_capability_configs[capability]
    coordinator._create_bus_capability(
        TransportConfig(
            host=config.host,
            port=config.port,
            serial=config.serial,
            transport_type=config.transport_type,
        )
    )
    del coordinator._bus_capability_configs[capability]


def _untracked(coordinator: Any, capability: Any) -> None:
    del coordinator._bus_capability_configs[capability]


BUS_CHANGES = [
    pytest.param(_closing, id="capability-closing"),
    pytest.param(_tracked_by_other_capability, id="config-on-other-capability"),
    pytest.param(_untracked, id="config-removed"),
]


class TestBusCapability:
    """The capability must be live, owner-issued and tracked for this serial."""

    def test_other_capability_still_validates(self, local) -> None:
        """Guard for the case below: the registry alone accepts it."""
        coordinator, _, inverter, _ = local
        _tracked_by_other_capability(coordinator, inverter.transport)
        config = coordinator._expected_bus_config(SERIAL)
        assert config is not None
        assert (
            coordinator._endpoint_bus_registry.validate_capability(
                inverter.transport, serial=SERIAL, expected_config=config
            )
            is inverter.transport
        )

    @pytest.mark.parametrize("change", BUS_CHANGES)
    async def test_refused_before_reads(self, local, change) -> None:
        coordinator, wire, inverter, _ = local
        change(coordinator, inverter.transport)
        assert coordinator.ac_charge_start_1_capability(SERIAL) is None
        with pytest.raises(HomeAssistantError, match="not verified"):
            await coordinator.write_ac_charge_start_1_verified(SERIAL, 0x1E0E)
        wire.read_serial_number.assert_not_awaited()
        wire.write_parameters.assert_not_awaited()

    @pytest.mark.parametrize("change", BUS_CHANGES)
    async def test_refused_after_reads(self, local, change) -> None:
        coordinator, wire, inverter, _ = local

        async def change_during(start: int, count: int) -> dict[int, int]:
            if start == 7:
                change(coordinator, inverter.transport)
                return wire.firmware_words
            return wire.model_words

        wire.read_parameters.side_effect = change_during
        with pytest.raises(HomeAssistantError, match="identity changed"):
            await coordinator.write_ac_charge_start_1_verified(SERIAL, 0x1E0E)
        wire.write_parameters.assert_not_awaited()

    async def test_capability_swapped_before_lease(self, local) -> None:
        """A replacement capability that passes every other check is refused.

        Between the pre-check and the bus lease the inverter's capability is
        replaced by a fresh one that is tracked for this serial. Only the
        "same capability as the pre-check" condition can refuse it.
        """
        coordinator, wire, inverter, _ = local
        original = coordinator.get_local_transport
        calls = 0

        def swap_on_second_lookup(serial: str | None = None) -> Any:
            # Call 1 is the pre-check; call 2 is the lookup before the lease.
            nonlocal calls
            calls += 1
            if calls == 2:
                old = inverter.transport
                config = coordinator._bus_capability_configs[old]
                inverter.transport = coordinator._create_bus_capability(
                    TransportConfig(
                        host=config.host,
                        port=config.port,
                        serial=config.serial,
                        transport_type=config.transport_type,
                    )
                )
                del coordinator._bus_capability_configs[old]
            return original(serial)

        coordinator.get_local_transport = swap_on_second_lookup
        with pytest.raises(HomeAssistantError, match="identity changed"):
            await coordinator.write_ac_charge_start_1_verified(SERIAL, 0x1E0E)
        assert calls >= 2
        wire.write_parameters.assert_not_awaited()


class TestMalformedReads:
    """A read that returns a non-mapping is an identity mismatch, not a crash."""

    @pytest.mark.parametrize("which", ["model_words", "firmware_words"])
    @pytest.mark.parametrize("bad", [None, [0x6563, 0x6161, 0x0700, 0x0109]])
    async def test_non_mapping_read(self, local, which, bad) -> None:
        coordinator, wire, _, _ = local
        setattr(wire, which, bad)
        with pytest.raises(HomeAssistantError, match="identity changed"):
            await coordinator.write_ac_charge_start_1_verified(SERIAL, 0x1E0E)
        wire.write_parameters.assert_not_awaited()
