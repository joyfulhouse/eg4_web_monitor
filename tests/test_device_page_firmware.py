"""The firmware version on the device page survives a start without a read."""

from homeassistant.helpers import device_registry as dr
from pylxpweb.exceptions import LuxpowerAPIError
import pytest

from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.utils import known_firmware_version
from tests.product_baseline_harness import (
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
