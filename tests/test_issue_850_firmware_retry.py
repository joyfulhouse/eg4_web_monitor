"""A failed first firmware read of a local device is repeated (#850).

"Unknown" used to stay cached until the entry was reloaded, so a control that
needs the firmware version, such as Quick Charge of a 6000XP, stayed unavailable.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pylxpweb.transports.exceptions import TransportReadError

from custom_components.eg4_web_monitor import coordinator_local
from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.coordinator_local import (
    FIRMWARE_RETRY_SECONDS,
    _local_firmware_version,
)
from tests.product_baseline_harness import (
    NOW,
    FakeSite,
    build_entry,
    fake_wire,
    load_device,
)

SERIAL = "1234567890"


class _Device:
    """One device's cache, with a clock that starts at a freshly booted host."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *answers: str) -> None:
        self.cache: dict[str, str] = {}
        self.attempts: dict[str, float] = {}
        self.now = 1.0
        self.read = AsyncMock(side_effect=answers)
        clock = MagicMock()
        clock.monotonic = lambda: self.now
        monkeypatch.setattr(coordinator_local, "time", clock)

    async def poll(self, after: float = 0.0) -> str:
        self.now += after
        transport = MagicMock(read_firmware_version=self.read)
        return await _local_firmware_version(
            self.cache, self.attempts, SERIAL, transport
        )


async def test_first_read_is_not_throttled_and_an_answer_is_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = _Device(monkeypatch, "FAAB-2727")

    assert await device.poll() == "FAAB-2727"
    assert await device.poll(after=10 * FIRMWARE_RETRY_SECONDS) == "FAAB-2727"
    assert device.read.await_count == 1


@pytest.mark.parametrize("no_answer", ["", "\x00\x00\x00\x00-0000"])
async def test_a_failed_read_is_repeated_but_not_on_every_poll(
    monkeypatch: pytest.MonkeyPatch, no_answer: str
) -> None:
    device = _Device(monkeypatch, no_answer, no_answer, "CCAA-1515")

    assert await device.poll() == "Unknown"
    assert await device.poll(after=FIRMWARE_RETRY_SECONDS - 1) == "Unknown"
    assert device.read.await_count == 1
    assert await device.poll(after=1) == "Unknown"
    assert device.read.await_count == 2
    assert device.cache == {}

    assert await device.poll(after=FIRMWARE_RETRY_SECONDS) == "CCAA-1515"
    assert device.cache == {SERIAL: "CCAA-1515"}


async def test_transport_without_a_firmware_read_is_unknown() -> None:
    assert await _local_firmware_version({}, {}, SERIAL, None) == "Unknown"
    assert await _local_firmware_version({}, {}, SERIAL, object()) == "Unknown"


async def test_quick_charge_comes_back_after_a_failed_first_poll(
    hass: HomeAssistant, freezer: Any
) -> None:
    """6000XP over a dongle that doesn't answer while Home Assistant starts."""
    freezer.move_to(NOW)
    device = load_device("6000XP")
    device["holding"][9] = 0x1500
    device["holding"][10] = 0x0015  # ccaa-1515, the build with local control (#745)
    site = FakeSite([device])
    answer = site.read
    offline = True

    def read(host: str, space: str, address: int, count: int) -> Any:
        if offline:
            raise TransportReadError("No answer")
        return answer(host, space, address, count)

    with fake_wire(site):
        entry = await build_entry(site, "dongle")
        site.read = read  # type: ignore[method-assign]
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        coordinator = entry.runtime_data

        async def poll() -> None:
            freezer.tick(FIRMWARE_RETRY_SECONDS + 10)
            await coordinator.async_refresh()
            await hass.async_block_till_done(wait_background_tasks=True)

        await poll()
        offline = False
        await poll()
        await poll()

        entity_id = er.async_get(hass).async_get_entity_id(
            "switch", DOMAIN, f"{device['serial']}_quick_charge"
        )
        assert entity_id is not None
        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == "off"

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
