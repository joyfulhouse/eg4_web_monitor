"""The firmware version on the device page survives a start without a read."""

import json

from homeassistant.helpers import device_registry as dr
from pylxpweb.exceptions import LuxpowerAPIError
from pylxpweb.transports.exceptions import TransportReadError
import pytest

from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.utils import known_firmware_version
from tests.product_baseline_harness import (
    BETWEEN_REFRESHES,
    MODES,
    NOW,
    FakeSite,
    build_entry,
    fake_wire,
    load_device,
    start,
)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("device_id", ["18KPV", "GridBOSS"])
async def test_start_without_a_read_keeps_the_version(
    hass, freezer, device_id: str, mode: str
) -> None:
    """First a normal start, then one before the version can be read."""
    freezer.move_to(NOW)
    site = FakeSite([load_device(device_id)])
    serial = site.devices[0]["serial"]
    answer = site.request

    def no_runtime(endpoint: str, data: dict) -> dict:
        if endpoint.endswith(("getInverterRuntime", "getMidboxRuntime")):
            raise LuxpowerAPIError("No answer")
        return answer(endpoint, data)

    def version() -> str | None:
        return next(
            device.sw_version
            for device in dr.async_entries_for_config_entry(
                dr.async_get(hass), entry.entry_id
            )
            if (DOMAIN, serial) in device.identifiers
        )

    with fake_wire(site):
        entry = await build_entry(site, mode)
        await start(hass, site, entry, freezer)
        before = version()
        assert before and before != "1.0.0"
        assert await hass.config_entries.async_unload(entry.entry_id)

        site.request = no_runtime  # type: ignore[method-assign]
        # Entries from older releases do not store the version.
        stored = [
            {key: item[key] for key in item if key != "firmware_version"}
            for item in entry.data.get("local_transports", [])
        ]
        if stored:
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, "local_transports": stored}
            )
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert version() == before
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    ("device_id", "old", "new"),
    [("18KPV", "FAAB-2727", "FAAB-2728"), ("GridBOSS", "IAAB-1600", "IAAB-1601")],
)
async def test_the_page_shows_a_firmware_update(
    hass, freezer, device_id: str, old: str, new: str, mode: str
) -> None:
    """The version stored in the entry is older than the inverter's (#835)."""
    freezer.move_to(NOW)
    site = FakeSite([load_device(device_id)])
    device = site.devices[0]
    answer = site.read

    def no_answer(host: str, space: str, address: int, count: int) -> list[int]:
        raise TransportReadError("No answer")

    def version() -> str | None:
        page = dr.async_get(hass).async_get_device_by_identifier(
            (DOMAIN, device["serial"]), entry.entry_id
        )
        assert page is not None
        return page.sw_version

    with fake_wire(site):
        entry = await build_entry(site, mode)
        await start(hass, site, entry, freezer)
        assert version() == old
        assert await hass.config_entries.async_unload(entry.entry_id)

        device["holding"][10] += 1
        site.devices[0] = json.loads(
            json.dumps(device).replace(old, new),
            object_hook=lambda item: {
                int(key) if key.isdigit() else key: value for key, value in item.items()
            },
        )
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        for _ in range(2):
            freezer.tick(BETWEEN_REFRESHES)
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done(wait_background_tasks=True)
        assert version() == new
        assert await hass.config_entries.async_unload(entry.entry_id)

        # The entry still stores the old version. It must not come back.
        if entry.data.get("local_transports"):
            assert entry.data["local_transports"][0]["firmware_version"] == old
        site.read = no_answer  # type: ignore[method-assign]
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert version() == new
        site.read = answer  # type: ignore[method-assign]
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"firmware_version": "FAAB-2525"}, "FAAB-2525"),
        ({"firmware_version": "Unknown"}, None),
        ({"firmware_version": ""}, None),
        ({"firmware_version": None}, None),
        ({"firmware_version": "\0\0\0\0-0000"}, None),  # empty registers
        ({"type": "unknown", "error": "No answer"}, None),
    ],
)
def test_known_firmware_version(data: dict, expected: str | None) -> None:
    """Placeholders are not versions."""
    assert known_firmware_version(data) == expected
