"""The hourly local parameter read reuses what ``refresh()`` has just read.

The real coordinator, endpoint gate and pylxpweb run against a fake wire, on
Modbus and on a dongle. Writes here bypass the coordinator's own memory of
written values, so only the registers can show the new value.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import pytest
from pylxpweb.exceptions import LuxpowerDeviceError
from pylxpweb.transports.exceptions import TransportWriteError

from tests.product_baseline_harness import (
    NOW,
    FakeSite,
    Running,
    build_entry,
    fake_wire,
    load_device,
    start,
)
from tests.test_product_baseline import DEVICES

MODES = ("modbus", "dongle")
INVERTERS = [name for name in DEVICES if name != "GridBOSS"]
KEY = "HOLD_AC_CHARGE_POWER_CMD"  # H66, read by both passes


@dataclass
class WatchedSite(FakeSite):
    """A site that can run something just before a holding register read."""

    before_read: Callable[[int, int], None] | None = field(default=None)

    def read(self, host: str, space: str, address: int, count: int) -> list[int]:
        words = super().read(host, space, address, count)
        if space == "holding" and self.before_read is not None:
            self.before_read(address, count)
        return words

    def times_read(self, register: int) -> int:
        return sum(
            space == "holding" and address <= register < address + count
            for _, space, address, count in self.reads
        )


@asynccontextmanager
async def _running(hass, freezer, device_id: str, mode: str) -> AsyncIterator[Running]:
    freezer.move_to(NOW)
    site = WatchedSite([load_device(device_id)])
    with fake_wire(site):
        running = await start(hass, site, await build_entry(site, mode), freezer)
        site.reads.clear()
        yield running
        site.before_read = None
        await hass.config_entries.async_unload(running.entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


async def _hourly_poll(running: Running, freezer) -> dict[str, Any]:
    freezer.tick(timedelta(minutes=70))
    await running.coordinator.async_refresh()
    await running.hass.async_block_till_done(wait_background_tasks=True)
    return running.coordinator.data["parameters"][running.site.devices[0]["serial"]]


def _inverter(running: Running) -> Any:
    return running.coordinator.get_inverter_object(running.site.devices[0]["serial"])


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("device_id", INVERTERS)
async def test_one_read_gives_the_same_parameters_as_two(
    hass, freezer, device_id: str, mode: str
) -> None:
    async with _running(hass, freezer, device_id, mode) as running:
        published = dict(await _hourly_poll(running, freezer))
        twice = Counter(
            register
            for _, space, address, count in running.site.reads
            if space == "holding"
            for register in range(address, address + count)
        )
        assert running.site.times_read(66) == 1
        # The quick charge status is another read, for another purpose.
        assert {r for r, times in twice.items() if times > 1} <= {233, 234}

        inverter = _inverter(running)
        device = running.coordinator.data["devices"][inverter.serial_number]
        reread, complete = await running.coordinator._read_modbus_parameters(
            inverter.transport, device, device=inverter
        )
        assert complete
        assert published == reread


@pytest.mark.parametrize("mode", MODES)
async def test_a_failed_first_read_is_read_again(hass, freezer, mode: str) -> None:
    async with _running(hass, freezer, "18KPV", mode) as running:
        site = running.site
        site.devices[0]["holding"][66] = 31
        site.devices[0]["holding"][227] = 88
        failing = True

        def fail(address: int, count: int) -> None:
            nonlocal failing
            if failing and address <= 66 < address + count:
                raise LuxpowerDeviceError("no answer")
            if address >= 125:
                failing = False  # refresh() has moved on to its second block

        site.before_read = fail
        parameters = await _hourly_poll(running, freezer)
        assert not failing
        assert parameters[KEY] == 31
        assert parameters["HOLD_SYSTEM_CHARGE_SOC_LIMIT"] == 88
        assert site.times_read(227) == 1  # its block was fine


@pytest.mark.parametrize("mode", MODES)
async def test_cached_parameters_are_not_taken_for_a_new_read(
    hass, freezer, mode: str, monkeypatch
) -> None:
    async with _running(hass, freezer, "18KPV", mode) as running:
        inverter = _inverter(running)

        async def served_from_cache() -> None:
            """What ``refresh()`` does while its parameter cache is valid."""

        monkeypatch.setattr(inverter, "_fetch_parameters", served_from_cache)
        running.site.devices[0]["holding"][66] = 31
        parameters = await _hourly_poll(running, freezer)
        assert parameters[KEY] == 31
        assert running.site.times_read(66) == 1


@pytest.mark.parametrize("when", ["between the reads", "during the second read"])
@pytest.mark.parametrize("mode", MODES)
async def test_a_write_between_the_reads_is_not_undone(
    hass, freezer, mode: str, when: str
) -> None:
    async with _running(hass, freezer, "18KPV", mode) as running:
        site, transport = running.site, _inverter(running).transport
        writes: list[asyncio.Task[bool]] = []

        def write_next(address: int, count: int) -> None:
            last = 249 if when == "between the reads" else 256
            if not writes and address <= last < address + count:
                # The endpoint lets a waiting write go before the next read.
                writes.append(
                    asyncio.ensure_future(transport.write_parameters({66: 31}))
                )

        site.before_read = write_next
        parameters = await _hourly_poll(running, freezer)
        assert [await write for write in writes] == [True]
        assert site.writes == [f"{site.devices[0]['serial']} H66=31"]
        assert parameters[KEY] == 31
        assert site.times_read(66) == 2


@pytest.mark.parametrize("mode", MODES)
async def test_an_older_read_that_ends_during_the_poll_is_not_used(
    hass, freezer, mode: str
) -> None:
    """A control's own read holds the old H66, then H66 is written, then we poll."""
    async with _running(hass, freezer, "18KPV", mode) as running:
        coordinator, site = running.coordinator, running.site
        serial, inverter = site.devices[0]["serial"], _inverter(running)
        freezer.tick(timedelta(minutes=40))
        # So that the refresh of the coming poll answers from its cache.
        assert await coordinator.async_refresh_device_parameters(serial)
        freezer.tick(timedelta(minutes=30))
        tasks: dict[str, asyncio.Task[Any]] = {}
        polling = asyncio.Event()
        read, refresh = inverter.transport.read_named_parameters, inverter.refresh

        async def read_named(address: int, count: int) -> dict[str, Any]:
            values = await read(address, count)
            if not tasks and address == 0:
                tasks["write"] = asyncio.ensure_future(
                    inverter.transport.write_parameters({66: 31})
                )
                assert await tasks["write"]
                tasks["poll"] = asyncio.ensure_future(coordinator.async_refresh())
                await polling.wait()
            return values

        async def start_refresh(*args: Any, **kwargs: Any) -> None:
            polling.set()
            await refresh(*args, **kwargs)

        with (
            patch.object(
                type(inverter.transport),
                "read_named_parameters",
                lambda self, address, count: read_named(address, count),
            ),
            patch.object(inverter, "refresh", start_refresh),
        ):
            await coordinator.async_refresh_device_parameters(serial)
            await tasks["poll"]
            await hass.async_block_till_done(wait_background_tasks=True)
        assert coordinator.data["parameters"][serial][KEY] == 31


@pytest.mark.parametrize("mode", MODES)
async def test_a_failed_write_may_still_arrive_between_the_reads(
    hass, freezer, mode: str
) -> None:
    async with _running(hass, freezer, "18KPV", mode) as running:
        site = running.site
        freezer.tick(timedelta(minutes=70))
        site.local_writes_fail = True
        with pytest.raises(TransportWriteError):
            await _inverter(running).transport.write_parameters({66: 31})

        def arrive(address: int, count: int) -> None:
            if address <= 249 < address + count:
                site.devices[0]["holding"][66] = 31

        site.before_read = arrive
        await running.coordinator.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
        serial = site.devices[0]["serial"]
        assert running.coordinator.data["parameters"][serial][KEY] == 31

        site.before_read = None
        site.reads.clear()
        await _hourly_poll(running, freezer)
        assert site.times_read(66) == 1


@pytest.mark.parametrize("mode", MODES)
async def test_another_connection_does_not_vouch_for_the_first_read(
    hass, freezer, mode: str
) -> None:
    async with _running(hass, freezer, "18KPV", mode) as running:
        site, owner = running.site, _inverter(running).transport._owner

        def replace(address: int, count: int) -> None:
            if address <= 249 < address + count:
                owner._epoch = uuid4()

        site.before_read = replace
        await _hourly_poll(running, freezer)
        assert site.times_read(66) == 2


@pytest.mark.parametrize("mode", MODES)
async def test_no_old_value_when_the_read_after_a_write_fails(
    hass, freezer, mode: str
) -> None:
    async with _running(hass, freezer, "18KPV", mode) as running:
        site, inverter = running.site, _inverter(running)
        writes: list[asyncio.Task[bool]] = []
        results: list[tuple[dict[str, Any], bool]] = []
        coordinator = running.coordinator
        read = coordinator._read_modbus_parameters

        def write_then_fail(address: int, count: int) -> None:
            if writes and address <= 66 < address + count:
                raise LuxpowerDeviceError("no answer")
            if not writes and address <= 256 < address + count:
                writes.append(
                    asyncio.ensure_future(inverter.transport.write_parameters({66: 31}))
                )

        async def observed(*args: Any, **kwargs: Any) -> tuple[dict[str, Any], bool]:
            results.append(await read(*args, **kwargs))
            return results[-1]

        coordinator._read_modbus_parameters = observed
        site.before_read = write_then_fail
        await _hourly_poll(running, freezer)
        assert [await write for write in writes] == [True]
        ((parameters, complete),) = results
        assert KEY not in parameters
        assert not complete


@pytest.mark.parametrize("mode", MODES)
async def test_a_poll_between_the_hourly_ones_reads_no_parameters(
    hass, freezer, mode: str
) -> None:
    async with _running(hass, freezer, "18KPV", mode) as running:
        freezer.tick(timedelta(minutes=3))
        await running.coordinator.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert running.site.times_read(66) == 0
