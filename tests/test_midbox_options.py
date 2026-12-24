"""Tests for GridBOSS smart port option registers (const/midbox.py).

Covers the register codec, the coordinator's option read path (cadence,
retry, carry-forward) and the masked read-modify-write writer.
"""

import contextlib
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, EntityCategory
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor.const import (
    CONF_BASE_URL,
    CONF_CONNECTION_TYPE,
    CONF_DST_SYNC,
    CONF_LIBRARY_DEBUG,
    CONF_LOCAL_TRANSPORTS,
    CONF_PLANT_ID,
    CONF_PLANT_NAME,
    CONF_VERIFY_SSL,
    CONNECTION_TYPE_HYBRID,
    DOMAIN,
)
from custom_components.eg4_web_monitor.const.midbox import (
    MIDBOX_OPTION_FIELDS,
    MIDBOX_OPTION_READ_BLOCKS,
    MIDBOX_GENERATOR_RAW_FIELDS,
    decode_midbox_options,
    encode_midbox_field,
)
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from custom_components.eg4_web_monitor.coordinator_http import HTTPUpdateMixin
from custom_components.eg4_web_monitor.generator_charge import (
    GeneratorChargeRawSensor,
    create_generator_charge_entities,
)

GRIDBOSS_SERIAL = "9876543210"

# Live read of GridBOSS 5044850330 (fw IAAB-1300), 2026-09-29 (dump 10):
# ports 1-3 Smart Load, enabled, grid-on, based on SOC/Volt; shedding on
# ports 1-2. Registers not listed read 0.
LIVE_REGISTERS: dict[int, int] = {
    229: 0x3077,
    230: 0x4650,
    231: 0x555A,
    232: 0x325A,
    233: 0x3C5A,
    **{reg: 0x21C if reg % 2 == 0 else 0x1E0 for reg in range(234, 242)},
    242: 0x5A32,
    243: 0x5A32,
    244: 0x5A32,
    245: 0x540A,
    **{reg: 0x1F4 if reg % 2 == 0 else 0x21C for reg in range(246, 254)},
    254: 0,
    255: 0,
    256: 3,
    257: 0,
    258: 0x2850,
    259: 0x555A,
    260: 0x3C5A,
    261: 0x3C5A,
    **{reg: 0x21C if reg % 2 == 0 else 0x1E0 for reg in range(262, 270)},
    **{reg: 0 for reg in range(270, 318)},
    312: 0,
    313: 0x0201,
    2101: 0x3E,
}


# Synthetic generator words for offline tests; no local encoding is implied.
GENERATOR_REGISTERS: dict[int, int] = {
    194: 400,
    195: 560,
    196: 10,
    197: 100,
    198: 600,
    224: 1,
    225: 0,
    226: 120,
    227: 120,
    228: 20,
}


# ── Codec ────────────────────────────────────────────────────────────


def test_every_field_is_covered_by_a_read_block():
    """The read blocks cover every field's register."""
    covered = {
        reg
        for start, count in MIDBOX_OPTION_READ_BLOCKS
        for reg in range(start, start + count)
    }
    assert {
        field.register
        for field in (MIDBOX_OPTION_FIELDS | MIDBOX_GENERATOR_RAW_FIELDS).values()
    } <= covered
    assert all(count <= 40 for _, count in MIDBOX_OPTION_READ_BLOCKS)


def test_field_count():
    """Per port: 4 enables, based-on, 3 SOC pairs, 3 volt pairs, PV, 2x6 windows."""
    per_port = 4 + 1 + 6 + 6 + 1 + 2 * 6 * 2
    assert len(MIDBOX_OPTION_FIELDS) == 4 * per_port


def test_decode_live_read_matches_portal():
    """The live read decodes to the settings the portal showed."""
    values = decode_midbox_options(LIVE_REGISTERS)
    assert len(values) == len(MIDBOX_OPTION_FIELDS)
    # Port 1 (Garage): enabled, grid-on, shedding, SOC/Volt, 80/70, PS 80/40.
    assert values["FUNC_SMART_LOAD_EN_1"] is True
    assert values["FUNC_SMART_LOAD_GRID_ON_1"] is True
    assert values["FUNC_SHEDDING_MODE_EN_1"] is True
    assert values["FUNC_AC_COUPLE_EN_1"] is False
    assert values["BIT_SMART_LOAD_BASE_ON_1"] == 1
    assert values["MIDBOX_HOLD_SL_START_SOC_1"] == 80
    assert values["MIDBOX_HOLD_SL_END_SOC_1"] == 70
    assert values["MIDBOX_HOLD_SL_PS_START_SOC_1"] == 80
    assert values["MIDBOX_HOLD_SL_PS_END_SOC_1"] == 40
    assert values["MIDBOX_HOLD_SL_START_PV_P_1"] == 0.0
    # Port 3 (Cooktop): shedding off, 90/50, PV 0.3 kW.
    assert values["FUNC_SHEDDING_MODE_EN_3"] is False
    assert values["MIDBOX_HOLD_SL_START_SOC_3"] == 90
    assert values["MIDBOX_HOLD_SL_END_SOC_3"] == 50
    assert values["MIDBOX_HOLD_SL_START_PV_P_3"] == 0.3
    # Port 4: AC start SOC 10 in the low byte, end 84 in the high byte.
    assert values["MIDBOX_HOLD_AC_START_SOC_4"] == 10
    assert values["MIDBOX_HOLD_AC_END_SOC_4"] == 84
    assert values["BIT_SMART_LOAD_BASE_ON_4"] == 1
    # Voltages ÷10.
    assert values["MIDBOX_HOLD_SL_START_VOLT_2"] == 54.0
    assert values["MIDBOX_HOLD_SL_END_VOLT_2"] == 48.0
    assert values["MIDBOX_HOLD_AC_START_VOLT_4"] == 50.0
    # Window word: low byte hour, high byte minute (313 = 01:02).
    assert values["HOLD_MIDBOX_AC_COUPLE_4_END_HOUR_1"] == 1
    assert values["HOLD_MIDBOX_AC_COUPLE_4_END_MINUTE_1"] == 2


def test_decode_pinned_register_changes():
    """Register positions pinned by controlled portal/app changes."""
    # AC start SOC p4 8 -> 10 moved only the low byte of 245.
    assert decode_midbox_options({245: 0x5408})["MIDBOX_HOLD_AC_START_SOC_4"] == 8
    # AC window 2 p4 = 02:01-02:02 at 314/315.
    values = decode_midbox_options({314: 0x0102, 315: 0x0202})
    assert values["HOLD_MIDBOX_AC_COUPLE_4_START_HOUR_2"] == 2
    assert values["HOLD_MIDBOX_AC_COUPLE_4_START_MINUTE_2"] == 1
    assert values["HOLD_MIDBOX_AC_COUPLE_4_END_MINUTE_2"] == 2
    # Shedding p2 enable = bit 13 only; based-on p2 = bit 2 only.
    assert decode_midbox_options({229: 1 << 13})["FUNC_SHEDDING_MODE_EN_2"] is True
    based_on = decode_midbox_options({2101: 1 << 2})
    assert [based_on[f"BIT_SMART_LOAD_BASE_ON_{p}"] for p in (1, 2, 3, 4)] == [
        0,
        1,
        0,
        0,
    ]
    # Port 4 round trip in the portal: SOC/Volt -> Time cleared bit 4 only.
    assert decode_midbox_options({2101: 0x3E})["BIT_SMART_LOAD_BASE_ON_4"] == 1
    assert decode_midbox_options({2101: 0x2E})["BIT_SMART_LOAD_BASE_ON_4"] == 0


@pytest.mark.parametrize(
    ("name", "raw", "value", "expected"),
    [
        ("FUNC_SMART_LOAD_EN_2", 0x3075, True, 0x3077),
        ("FUNC_SHEDDING_MODE_EN_2", 0x7875, False, 0x5875),
        # Based-on changes only its own bit; bit 5 (meaning unpinned) stays.
        ("BIT_SMART_LOAD_BASE_ON_3", 0x32, 1, 0x3A),
        ("BIT_SMART_LOAD_BASE_ON_3", 0x3A, 0, 0x32),
        ("MIDBOX_HOLD_AC_START_SOC_4", 0x5408, 10, 0x540A),
        ("MIDBOX_HOLD_SL_END_SOC_3", 0x465A, 33, 0x215A),
        ("MIDBOX_HOLD_SL_START_VOLT_1", 540, 52.5, 525),
        ("MIDBOX_HOLD_SL_START_PV_P_1", 0, 0.4, 4),
        ("HOLD_MIDBOX_SL_3_START_MINUTE_1", 0x0004, 5, 0x0504),
        # Half-up: 0.05 kW is 1, not round()'s half-to-even 0.
        ("MIDBOX_HOLD_SL_START_PV_P_1", 0, 0.05, 1),
        ("MIDBOX_HOLD_SL_START_PV_P_1", 0, 0.25, 3),
    ],
)
def test_encode_masks_one_field(name: str, raw: int, value: Any, expected: int):
    """Encoding changes only the named field's bits."""
    assert encode_midbox_field(MIDBOX_OPTION_FIELDS[name], raw, value) == expected


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("MIDBOX_HOLD_SL_START_SOC_1", 256),
        ("MIDBOX_HOLD_SL_START_SOC_1", -1),
        ("MIDBOX_HOLD_SL_START_SOC_1", 50.5),
        ("BIT_SMART_LOAD_BASE_ON_1", 2),
        ("FUNC_SMART_LOAD_EN_1", "off"),
        ("FUNC_SMART_LOAD_EN_1", 1.0),
        ("MIDBOX_HOLD_SL_START_VOLT_1", -0.1),
    ],
)
def test_encode_rejects_out_of_range(name: str, value: Any):
    """Values that do not fit the field raise instead of wrapping."""
    with pytest.raises(ValueError):
        encode_midbox_field(MIDBOX_OPTION_FIELDS[name], 0, value)


# ── Coordinator fixtures ─────────────────────────────────────────────


class FakeTransport:
    """Register-backed transport double serving block reads and writes."""

    def __init__(self, registers: dict[int, int]) -> None:
        self.registers = {19: 50} | registers  # H19: a GridBOSS
        self.is_connected = True
        self.in_transaction = False
        self.reads: list[tuple[int, int]] = []
        self.writes: list[dict[int, int]] = []
        self.fail_reads: list[Exception | None] = []
        self.revert_writes = False

    async def connect(self) -> None:
        self.is_connected = True

    async def read_parameters(self, start: int, count: int) -> dict[int, int]:
        self.reads.append((start, count))
        if self.fail_reads:
            failure = self.fail_reads.pop(0)
            if failure is not None:
                raise failure
        return {reg: self.registers.get(reg, 0) for reg in range(start, start + count)}

    @contextlib.asynccontextmanager
    async def transaction(self):
        self.in_transaction = True
        try:
            yield
        finally:
            self.in_transaction = False

    async def write_parameters(self, values: dict[int, int]) -> None:
        assert self.in_transaction
        self.writes.append(dict(values))
        if not self.revert_writes:
            self.registers.update(values)


@pytest.fixture
def hybrid_config_entry():
    """HYBRID config entry with a GridBOSS dongle transport."""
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
                    "serial": GRIDBOSS_SERIAL,
                    "host": "192.168.1.100",
                    "port": 8000,
                    "transport_type": "wifi_dongle",
                    "is_gridboss": True,
                },
            ],
        },
        options={},
        entry_id="hybrid_test",
    )


@pytest.fixture
async def coordinator(hass, hybrid_config_entry):
    """Real coordinator with one GridBOSS row and no retry delay."""
    hybrid_config_entry.add_to_hass(hass)
    coord = EG4DataUpdateCoordinator(hass, hybrid_config_entry)
    coord.async_update_listeners = MagicMock()
    coord.data = {
        "devices": {GRIDBOSS_SERIAL: {"type": "gridboss"}},
        "parameters": {GRIDBOSS_SERIAL: {}},
    }
    with (
        patch(
            "custom_components.eg4_web_monitor.coordinator_local._MIDBOX_READ_RETRY_DELAY",
            0,
        ),
        patch("custom_components.eg4_web_monitor.coordinator._MIDBOX_VERIFY_DELAY", 0),
    ):
        yield coord


def _attach(coord: EG4DataUpdateCoordinator, transport: FakeTransport | None) -> None:
    """Attach the transport the way HYBRID does: on the station's MID device.

    Not a mocked lookup — the HYBRID write path must find the MID's transport
    through the real resolution (review finding: ``get_local_transport``
    never searches ``station.all_mid_devices``).
    """
    mid = SimpleNamespace(
        serial_number=GRIDBOSS_SERIAL, transport=transport, transport_link_down=False
    )
    station = SimpleNamespace(
        all_mid_devices=[mid], standalone_mid_devices=[mid], all_inverters=[]
    )
    setattr(coord, "station", station)


# ── Read path ────────────────────────────────────────────────────────


async def test_first_read_is_full_then_functions_only(coordinator):
    """First read covers every block; within the interval only 229 is read."""
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    params = await coordinator._read_midbox_smart_port_options(
        transport, GRIDBOSS_SERIAL
    )
    assert transport.reads == list(MIDBOX_OPTION_READ_BLOCKS)
    assert params == decode_midbox_options(LIVE_REGISTERS | GENERATOR_REGISTERS)

    coordinator.data["parameters"][GRIDBOSS_SERIAL] = params
    transport.reads.clear()
    transport.registers[229] = 0x3074  # SL_EN_1 / SL_EN_2 turned off
    transport.registers[230] = 0x0000  # not re-read this cycle
    params = await coordinator._read_midbox_smart_port_options(
        transport, GRIDBOSS_SERIAL
    )
    assert transport.reads == [(229, 1)]
    assert params["FUNC_SMART_LOAD_EN_1"] is False
    assert params["MIDBOX_HOLD_SL_START_SOC_1"] == 80  # carried forward

    transport.reads.clear()
    params = await coordinator._read_midbox_smart_port_options(
        transport, GRIDBOSS_SERIAL, poll_functions=False
    )
    assert transport.reads == []


async def test_full_read_due_after_parameter_interval(coordinator):
    """The full read repeats once the parameter refresh interval passes."""
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    coordinator._parameter_refresh_interval = timedelta(minutes=60)
    with patch(
        "custom_components.eg4_web_monitor.coordinator_local.time.monotonic",
        return_value=1000.0,
    ):
        await coordinator._read_midbox_smart_port_options(transport, GRIDBOSS_SERIAL)
    assert coordinator._midbox_option_next_read[GRIDBOSS_SERIAL] == 1000.0 + 3600
    transport.reads.clear()
    with patch(
        "custom_components.eg4_web_monitor.coordinator_local.time.monotonic",
        return_value=1000.0 + 3600,
    ):
        await coordinator._read_midbox_smart_port_options(transport, GRIDBOSS_SERIAL)
    assert transport.reads == list(MIDBOX_OPTION_READ_BLOCKS)


async def test_first_read_on_fresh_host_is_not_throttled(coordinator):
    """monotonic() near 0 (freshly booted host) still reads everything."""
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    with patch(
        "custom_components.eg4_web_monitor.coordinator_local.time.monotonic",
        return_value=0.5,
    ):
        await coordinator._read_midbox_smart_port_options(transport, GRIDBOSS_SERIAL)
    assert transport.reads == list(MIDBOX_OPTION_READ_BLOCKS)


async def test_misrouted_block_is_retried(coordinator):
    """One failed block read is retried immediately and succeeds."""
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    transport.fail_reads = [None, None, RuntimeError("misrouted cloud response")]
    params = await coordinator._read_midbox_smart_port_options(
        transport, GRIDBOSS_SERIAL
    )
    assert transport.reads.count((309, 9)) == 2
    assert params == decode_midbox_options(LIVE_REGISTERS | GENERATOR_REGISTERS)


async def test_failed_block_carries_forward_and_retries_soon(coordinator):
    """A block failing twice keeps its previous values; full read due soon."""
    previous = decode_midbox_options(LIVE_REGISTERS | GENERATOR_REGISTERS)
    coordinator.data["parameters"][GRIDBOSS_SERIAL] = previous
    changed = LIVE_REGISTERS | GENERATOR_REGISTERS
    changed[229] = 0
    changed[270] = 0x0506
    transport = FakeTransport(changed)
    boom = TimeoutError("dead socket")
    transport.fail_reads = [None, boom, boom]  # block 269+40 fails twice
    with patch(
        "custom_components.eg4_web_monitor.coordinator_local.time.monotonic",
        return_value=1000.0,
    ):
        params = await coordinator._read_midbox_smart_port_options(
            transport, GRIDBOSS_SERIAL
        )
    assert params["FUNC_SMART_LOAD_EN_1"] is False  # block 1 fresh
    assert params["HOLD_MIDBOX_SL_1_START_HOUR_1"] == 0  # block 2 carried
    assert params is not previous
    assert coordinator._midbox_option_next_read[GRIDBOSS_SERIAL] == 1120.0


async def test_total_failure_with_no_history_is_empty(coordinator):
    """No previous values and a dead link: empty store, never an exception."""
    coordinator.data = {}
    transport = FakeTransport({})
    transport.is_connected = False
    transport.connect = AsyncMock(side_effect=OSError("unreachable"))
    params = await coordinator._read_midbox_smart_port_options(
        transport, GRIDBOSS_SERIAL
    )
    assert params == {}


async def test_http_pass_reads_only_live_transport_mids():
    """The HYBRID pass reads attached-and-up MIDs and skips the rest."""
    live_mid = MagicMock()
    live_mid.serial_number = GRIDBOSS_SERIAL
    live_mid.transport = MagicMock()
    live_mid.transport_link_down = False

    cloud_mid = MagicMock()
    cloud_mid.serial_number = "1111111111"
    cloud_mid.transport = None

    down_mid = MagicMock()
    down_mid.serial_number = "2222222222"
    down_mid.transport = MagicMock()
    down_mid.transport_link_down = True

    mock_self = MagicMock()
    mock_self.station.all_mid_devices = [live_mid, cloud_mid, down_mid]
    decoded = decode_midbox_options(LIVE_REGISTERS | GENERATOR_REGISTERS)
    mock_self._read_midbox_smart_port_options = AsyncMock(return_value=decoded)

    processed: dict = {
        "devices": {
            GRIDBOSS_SERIAL: {"type": "gridboss"},
            "1111111111": {"type": "gridboss"},
            "2222222222": {"type": "gridboss"},
        },
        "parameters": {},
    }
    await HTTPUpdateMixin._update_midbox_smart_port_options(mock_self, processed)
    mock_self._read_midbox_smart_port_options.assert_awaited_once_with(
        live_mid.transport, GRIDBOSS_SERIAL, poll_functions=True
    )
    assert processed["parameters"] == {GRIDBOSS_SERIAL: decoded}


# ── Writer ───────────────────────────────────────────────────────────


async def test_write_masks_field_and_seeds_cache(coordinator):
    """A byte write changes only its byte and seeds the verify decode."""
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    _attach(coordinator, transport)
    await coordinator.write_midbox_options(
        GRIDBOSS_SERIAL, {"MIDBOX_HOLD_SL_END_SOC_3": 60}
    )
    assert transport.writes == [{232: 0x3C5A}]
    params = coordinator.data["parameters"][GRIDBOSS_SERIAL]
    assert params["MIDBOX_HOLD_SL_END_SOC_3"] == 60
    assert params["MIDBOX_HOLD_SL_START_SOC_3"] == 90
    assert coordinator.has_active_parameter_write_seed(
        GRIDBOSS_SERIAL, "MIDBOX_HOLD_SL_END_SOC_3"
    )


async def test_write_preserves_unexposed_based_on_bits(coordinator):
    """Based-on writes change only their bit; bit 4 (port 4) and bit 5 stay set."""
    transport = FakeTransport({2101: 0x30})
    _attach(coordinator, transport)
    await coordinator.write_midbox_options(
        GRIDBOSS_SERIAL, {"BIT_SMART_LOAD_BASE_ON_1": 1}
    )
    assert transport.writes == [{2101: 0x32}]


async def test_write_time_window_hour_and_minute_together(coordinator):
    """Hour and minute of one window edge go out in a single write."""
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    _attach(coordinator, transport)
    await coordinator.write_midbox_options(
        GRIDBOSS_SERIAL,
        {"HOLD_MIDBOX_SL_3_START_HOUR_1": 4, "HOLD_MIDBOX_SL_3_START_MINUTE_1": 5},
    )
    assert transport.writes == [{282: 0x0504}]


async def test_write_uses_fresh_register_not_cache(coordinator):
    """A sibling bit changed in the portal since the last poll survives."""
    coordinator.data["parameters"][GRIDBOSS_SERIAL] = decode_midbox_options(
        {229: 0x3074}
    )
    transport = FakeTransport({229: 0x3076})  # SL_EN_2 turned on in the portal
    _attach(coordinator, transport)
    await coordinator.write_midbox_options(
        GRIDBOSS_SERIAL, {"FUNC_SMART_LOAD_EN_1": True}
    )
    assert transport.writes == [{229: 0x3077}]


async def test_noop_write_skips_register_write(coordinator):
    """Writing the current value only verifies."""
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    _attach(coordinator, transport)
    await coordinator.write_midbox_options(
        GRIDBOSS_SERIAL, {"FUNC_SMART_LOAD_EN_1": True}
    )
    assert transport.writes == []


async def test_silent_revert_raises_after_seeding_truth(coordinator):
    """A write the firmware does not keep raises; the cache shows the truth."""
    transport = FakeTransport({229: 0x3074})
    transport.revert_writes = True
    _attach(coordinator, transport)
    with pytest.raises(HomeAssistantError, match="rejected"):
        await coordinator.write_midbox_options(
            GRIDBOSS_SERIAL, {"FUNC_SMART_LOAD_EN_4": True}
        )
    params = coordinator.data["parameters"][GRIDBOSS_SERIAL]
    assert params["FUNC_SMART_LOAD_EN_4"] is False


async def test_write_errors(coordinator):
    """No transport, bad value, read failure and cross-register calls fail."""
    _attach(coordinator, None)
    with pytest.raises(HomeAssistantError, match="No local transport"):
        await coordinator.write_midbox_options(
            GRIDBOSS_SERIAL, {"FUNC_SMART_LOAD_EN_1": True}
        )

    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    _attach(coordinator, transport)
    with pytest.raises(HomeAssistantError, match="Invalid value"):
        await coordinator.write_midbox_options(
            GRIDBOSS_SERIAL, {"MIDBOX_HOLD_SL_START_SOC_1": 300}
        )
    assert transport.writes == []

    boom = TimeoutError("dead socket")
    transport.fail_reads = [boom, boom]
    with pytest.raises(HomeAssistantError, match="Failed to write"):
        await coordinator.write_midbox_options(
            GRIDBOSS_SERIAL, {"FUNC_SMART_LOAD_EN_1": False}
        )

    with pytest.raises(ValueError):
        await coordinator.write_midbox_options(
            GRIDBOSS_SERIAL,
            {"FUNC_SMART_LOAD_EN_1": True, "MIDBOX_HOLD_SL_START_SOC_1": 90},
        )


async def test_later_read_confirms_write_seed(coordinator):
    """A full read agreeing with the write keeps the written value."""
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    _attach(coordinator, transport)
    await coordinator.write_midbox_options(
        GRIDBOSS_SERIAL, {"MIDBOX_HOLD_SL_START_SOC_2": 95}
    )
    params = await coordinator._read_midbox_smart_port_options(
        transport, GRIDBOSS_SERIAL
    )
    assert params["MIDBOX_HOLD_SL_START_SOC_2"] == 95


@pytest.mark.parametrize("type_code", [2092, 0, 9999])
async def test_write_refuses_a_device_that_is_not_a_gridboss(coordinator, type_code):
    """The address leads to an inverter now (#846): no write, no cached values."""
    transport = FakeTransport({19: type_code, 229: 0x3074})
    _attach(coordinator, transport)
    with pytest.raises(
        HomeAssistantError, match=f"type code {type_code}. This setting is for a Grid"
    ):
        await coordinator.write_midbox_options(
            GRIDBOSS_SERIAL, {"FUNC_SMART_LOAD_EN_1": True}
        )
    assert transport.writes == []
    assert transport.reads == [(19, 1)]
    assert not coordinator.data["parameters"].get(GRIDBOSS_SERIAL)


async def test_write_retries_the_type_code_once_and_then_refuses(coordinator):
    boom = TimeoutError("misrouted cloud response")
    transport = FakeTransport({229: 0x3074})
    _attach(coordinator, transport)
    transport.fail_reads = [boom]
    await coordinator.write_midbox_options(
        GRIDBOSS_SERIAL, {"FUNC_SMART_LOAD_EN_1": True}
    )
    assert transport.writes == [{229: 0x3075}]

    transport.fail_reads = [boom, boom]
    with pytest.raises(HomeAssistantError, match="Nothing was sent"):
        await coordinator.write_midbox_options(
            GRIDBOSS_SERIAL, {"FUNC_SMART_LOAD_EN_1": False}
        )
    assert len(transport.writes) == 1


# ── Review regressions ───────────────────────────────────────────────


async def test_hybrid_write_ignores_legacy_inverter_transport(coordinator):
    """A legacy single-device transport belongs to an inverter, never a GridBOSS."""
    coordinator._dongle_transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    coordinator.station = SimpleNamespace(all_mid_devices=[])  # type: ignore[assignment]
    assert coordinator._midbox_transport(GRIDBOSS_SERIAL) is None


async def test_local_write_uses_mid_device_cache(coordinator):
    """LOCAL: the transport comes from the MID device cache."""
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    coordinator._mid_device_cache[GRIDBOSS_SERIAL] = SimpleNamespace(
        transport=transport
    )
    await coordinator.write_midbox_options(
        GRIDBOSS_SERIAL, {"FUNC_SMART_LOAD_EN_1": False}
    )
    assert transport.writes == [{229: 0x3076}]


async def test_verify_waits_before_reading_back(coordinator):
    """The verify read comes after the settle delay, so a revert is caught."""
    transport = FakeTransport({229: 0x3074})
    _attach(coordinator, transport)
    order: list[str] = []
    original_read = transport.read_parameters

    async def read(start: int, count: int) -> dict[int, int]:
        order.append("read")
        return await original_read(start, count)

    async def sleep(_delay: float) -> None:
        order.append("sleep")
        transport.registers[229] = 0x3074  # the firmware reverts the bit

    transport.read_parameters = read  # type: ignore[method-assign]
    with (
        patch(
            "custom_components.eg4_web_monitor.coordinator._MIDBOX_VERIFY_DELAY", 1.5
        ),
        patch("custom_components.eg4_web_monitor.coordinator.asyncio.sleep", sleep),
        pytest.raises(HomeAssistantError, match="rejected"),
    ):
        await coordinator.write_midbox_options(
            GRIDBOSS_SERIAL, {"FUNC_SMART_LOAD_EN_4": True}
        )
    # The device type, the current value, and the verify read.
    assert order == ["read", "read", "sleep", "read"]


async def test_fresh_read_after_write_is_not_held_by_settle_window(coordinator):
    """A portal change right after a local write shows on the next read."""
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    _attach(coordinator, transport)
    await coordinator.write_midbox_options(
        GRIDBOSS_SERIAL, {"FUNC_SMART_LOAD_EN_1": False}
    )
    transport.registers[229] = 0x3077  # changed back in the portal
    params = await coordinator._read_midbox_smart_port_options(
        transport, GRIDBOSS_SERIAL
    )
    assert params["FUNC_SMART_LOAD_EN_1"] is True


async def test_in_flight_read_does_not_publish_pre_write_value(coordinator):
    """A read that began before the write keeps the written value."""
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    _attach(coordinator, transport)
    stale = decode_midbox_options({229: 0x3077})
    generation = coordinator._parameter_write_generation
    await coordinator.write_midbox_options(
        GRIDBOSS_SERIAL, {"FUNC_SMART_LOAD_EN_1": False}
    )
    reconciled = coordinator._reconcile_parameter_read(
        GRIDBOSS_SERIAL,
        stale,
        read_complete=False,
        read_generation=generation,
        observed_keys=stale,
    )
    assert reconciled["FUNC_SMART_LOAD_EN_1"] is False


async def test_failed_full_reads_back_off_and_warn(coordinator, caplog):
    """Persistent block failures back off to the refresh interval, warn once."""
    coordinator._parameter_refresh_interval = timedelta(minutes=60)
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    boom = TimeoutError("rejected")
    deadlines = []
    now = 1000.0
    for _ in range(7):
        transport.fail_reads = [None, None, None, boom, boom]  # 2101 fails
        with patch(
            "custom_components.eg4_web_monitor.coordinator_local.time.monotonic",
            return_value=now,
        ):
            await coordinator._read_midbox_smart_port_options(
                transport, GRIDBOSS_SERIAL
            )
        deadlines.append(coordinator._midbox_option_next_read[GRIDBOSS_SERIAL] - now)
        now = coordinator._midbox_option_next_read[GRIDBOSS_SERIAL]
    assert deadlines == [120, 240, 480, 960, 1920, 3600, 3600]
    assert caplog.text.count("could not be fully read") == 1

    transport.fail_reads = []
    with patch(
        "custom_components.eg4_web_monitor.coordinator_local.time.monotonic",
        return_value=now,
    ):
        await coordinator._read_midbox_smart_port_options(transport, GRIDBOSS_SERIAL)
    assert GRIDBOSS_SERIAL not in coordinator._midbox_option_failures
    assert coordinator._midbox_option_next_read[GRIDBOSS_SERIAL] == now + 3600


async def test_hybrid_function_poll_follows_dongle_gate():
    """HYBRID passes the MID-refresh decision through as poll_functions."""
    mid = MagicMock()
    mid.serial_number = GRIDBOSS_SERIAL
    mid.transport = MagicMock()
    mid.transport_link_down = False
    mock_self = MagicMock()
    mock_self.station.all_mid_devices = [mid]
    mock_self._read_midbox_smart_port_options = AsyncMock(return_value={})
    processed: dict = {"devices": {GRIDBOSS_SERIAL: {}}, "parameters": {}}
    await HTTPUpdateMixin._update_midbox_smart_port_options(
        mock_self, processed, poll_functions=False
    )
    mock_self._read_midbox_smart_port_options.assert_awaited_once_with(
        mid.transport, GRIDBOSS_SERIAL, poll_functions=False
    )


async def test_persistent_failure_backoff_cannot_overflow(coordinator):
    """A long-lived unsupported block must not break the entire refresh."""
    coordinator._parameter_refresh_interval = timedelta(minutes=60)
    coordinator._midbox_option_failures[GRIDBOSS_SERIAL] = 1024
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    boom = TimeoutError("unsupported block")
    transport.fail_reads = [None, None, None, boom, boom]
    with patch(
        "custom_components.eg4_web_monitor.coordinator_local.time.monotonic",
        return_value=1000.0,
    ):
        params = await coordinator._read_midbox_smart_port_options(
            transport, GRIDBOSS_SERIAL
        )
    assert params["FUNC_SMART_LOAD_EN_1"] is True
    assert coordinator._midbox_option_next_read[GRIDBOSS_SERIAL] == 4600.0


@pytest.mark.parametrize("param", list(MIDBOX_GENERATOR_RAW_FIELDS))
async def test_generator_charge_raw_diagnostic_journey(coordinator, param):
    """Enable a raw diagnostic; it displays a word and has no write path."""
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    _attach(coordinator, transport)
    coordinator.last_update_success = True
    coordinator.data["parameters"][
        GRIDBOSS_SERIAL
    ] = await coordinator._read_midbox_smart_port_options(transport, GRIDBOSS_SERIAL)
    sensors = create_generator_charge_entities(coordinator)
    sensor = next(
        entity for entity in sensors if entity.unique_id.endswith(param.lower())
    )
    assert isinstance(sensor, GeneratorChargeRawSensor)
    assert sensor.available
    assert (
        sensor.native_value
        == GENERATOR_REGISTERS[MIDBOX_GENERATOR_RAW_FIELDS[param].register]
    )
    assert sensor.native_unit_of_measurement is None
    assert "raw, unverified" in sensor.name
    assert sensor.entity_category == EntityCategory.DIAGNOSTIC
    assert sensor.entity_registry_enabled_default is False
    assert not hasattr(sensor, "async_set_native_value")
    assert not any(
        194 <= field.register <= 228 for field in MIDBOX_OPTION_FIELDS.values()
    )
    # Even direct use of the shared writer cannot turn a raw diagnostic into a control.
    with pytest.raises(KeyError):
        await coordinator.write_midbox_options(GRIDBOSS_SERIAL, {param: 1})
    with pytest.raises(KeyError):
        await coordinator.write_midbox_options(
            GRIDBOSS_SERIAL, {param.removesuffix("_RAW"): 1}
        )
    assert transport.writes == []


async def test_generator_charge_cloud_only_journey(hass, coordinator):
    """A cloud-only GridBOSS gets no generator settings, even with cached values."""
    coordinator.station = SimpleNamespace(
        all_mid_devices=[SimpleNamespace(serial_number=GRIDBOSS_SERIAL, transport=None)]
    )
    hass.config_entries.async_update_entry(
        coordinator.entry, data={CONF_CONNECTION_TYPE: "http"}
    )
    coordinator._local_transport_configs = []
    coordinator.data["parameters"][GRIDBOSS_SERIAL] = decode_midbox_options(
        LIVE_REGISTERS | GENERATOR_REGISTERS
    )
    assert not coordinator.has_configured_local_transport(GRIDBOSS_SERIAL)
    assert create_generator_charge_entities(coordinator) == []


@pytest.mark.parametrize("state", ["unread", "down", "detached", "removed", "failed"])
@pytest.mark.parametrize("topology", ["local", "standalone", "parallel_group"])
async def test_generator_charge_unavailable_journey(coordinator, state, topology):
    """An enabled setting becomes unavailable if its local source disappears."""
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    _attach(coordinator, transport)
    mid = coordinator.station.all_mid_devices[0]
    if topology == "local":
        coordinator._mid_device_cache[GRIDBOSS_SERIAL] = mid
        coordinator.station = None
    elif topology == "parallel_group":
        coordinator.station.standalone_mid_devices = []
        coordinator.station.parallel_groups = [SimpleNamespace(mid_device=mid)]
    coordinator.last_update_success = True
    coordinator.data["parameters"][GRIDBOSS_SERIAL] = decode_midbox_options(
        LIVE_REGISTERS | GENERATOR_REGISTERS
    )
    entities = create_generator_charge_entities(coordinator)
    assert entities and all(entity.available for entity in entities)
    if state == "unread":
        coordinator.data["parameters"][GRIDBOSS_SERIAL] = {}
    elif state == "down":
        mid.transport_link_down = True
    elif state == "detached":
        with patch.object(
            coordinator, "has_configured_local_transport", return_value=False
        ):
            assert all(not entity.available for entity in entities)
        return
    elif state == "removed":
        coordinator.data["devices"].clear()
    else:
        coordinator.last_update_success = False
    assert all(not entity.available for entity in entities)
    assert transport.writes == []


async def test_generator_charge_sensor_platform_journey(
    hass, coordinator, hybrid_config_entry
):
    """Loading the sensor platform registers raw diagnostics on the GridBOSS device."""
    from custom_components.eg4_web_monitor.sensor import async_setup_entry

    _attach(coordinator, FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS))
    hybrid_config_entry.runtime_data = coordinator
    added = []
    await async_setup_entry(hass, hybrid_config_entry, added.extend)
    diagnostics = [
        entity for entity in added if isinstance(entity, GeneratorChargeRawSensor)
    ]
    assert len(diagnostics) == 10
    assert {entity._serial for entity in diagnostics} == {GRIDBOSS_SERIAL}


@pytest.mark.parametrize("mode", ["local", "hybrid"])
async def test_generator_rejected_block_journey(coordinator, mode):
    """Unsupported generator reads leave smart ports usable and retry diagnostics."""
    transport = FakeTransport(LIVE_REGISTERS | GENERATOR_REGISTERS)
    _attach(coordinator, transport)
    coordinator.last_update_success = True
    if mode == "local":
        coordinator._mid_device_cache[GRIDBOSS_SERIAL] = (
            coordinator.station.all_mid_devices[0]
        )
    sensors = create_generator_charge_entities(coordinator)
    original_read = transport.read_parameters
    reject_generator = True

    async def read(start, count):
        if (start, count) == (194, 35) and reject_generator:
            transport.reads.append((start, count))
            raise ValueError("firmware rejects generator range")
        return await original_read(start, count)

    async def poll(now):
        with patch(
            "custom_components.eg4_web_monitor.coordinator_local.time.monotonic",
            return_value=now,
        ):
            if mode == "hybrid":
                await coordinator._update_midbox_smart_port_options(coordinator.data)
            else:
                coordinator.data["parameters"][
                    GRIDBOSS_SERIAL
                ] = await coordinator._read_midbox_smart_port_options(
                    transport, GRIDBOSS_SERIAL
                )
        return coordinator.data["parameters"][GRIDBOSS_SERIAL]

    with patch.object(transport, "read_parameters", side_effect=read):
        params = await poll(1000.0)
        assert transport.reads.count((194, 35)) == 2
        assert params["FUNC_SMART_LOAD_EN_1"] is True
        assert params["MIDBOX_HOLD_SL_START_SOC_1"] == 80
        assert all(
            sensor.native_value is None and not sensor.available for sensor in sensors
        )
        retry = coordinator._midbox_option_next_read[GRIDBOSS_SERIAL]
        assert retry == 1120.0

        reject_generator = False
        await poll(retry)
        assert all(sensor.available for sensor in sensors)
        before = [sensor.native_value for sensor in sensors]
        assert before == [
            GENERATOR_REGISTERS[field.register]
            for field in MIDBOX_GENERATOR_RAW_FIELDS.values()
        ]
        assert GRIDBOSS_SERIAL not in coordinator._midbox_option_failures

        reject_generator = True
        transport.registers[229] = 0
        due = coordinator._midbox_option_next_read[GRIDBOSS_SERIAL]
        params = await poll(due)
        assert params["FUNC_SMART_LOAD_EN_1"] is False
        assert params["MIDBOX_HOLD_SL_START_SOC_1"] == 80
        assert all(sensor.available for sensor in sensors)
        assert [sensor.native_value for sensor in sensors] == before
        assert coordinator._midbox_option_next_read[GRIDBOSS_SERIAL] == due + 120
    assert transport.writes == []
