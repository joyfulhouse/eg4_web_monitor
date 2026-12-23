"""A write that is refused for the wrong kind of device goes nowhere else.

pylxpweb refuses a GridBOSS name on an inverter, and the other way round. The
name is wrong on every route, so the cloud must not be tried after that.
"""

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pylxpweb import exceptions as pylxpweb_exceptions
from pylxpweb.exceptions import LuxpowerDeviceError
from pylxpweb.transports.dongle import DongleTransport
from pylxpweb.transports.exceptions import TransportWriteError
from pylxpweb.transports.modbus import ModbusTransport
import pytest

from custom_components.eg4_web_monitor import utils
from tests.product_baseline_harness import (
    NOW,
    FakeSite,
    build_entry,
    fake_wire,
    load_device,
    start,
)


class _WrongDeviceKindError(ValueError):
    """Stands in for pylxpweb's error, which 0.10.0b25 does not have."""


WRONG_DEVICE = getattr(
    pylxpweb_exceptions, "WrongDeviceKindError", _WrongDeviceKindError
)
REFUSED = WRONG_DEVICE("This belongs to the other kind of device.")
# No GridBOSS control: in hybrid mode those with a named write use only the cloud.
CONTROLS = [
    ("18KPV", "switch", "_battery_backup", "turn_on", {}),
    ("18KPV", "number", "_ac_charge_power", "set_value", {"value": 3}),
    (
        "18KPV",
        "select",
        "_battery_charge_control",
        "select_option",
        {"option": "Voltage"},
    ),
]


@pytest.mark.parametrize("mode", ["hybrid", "hybrid-dongle"])
@pytest.mark.parametrize(
    ("device_id", "platform", "suffix", "service", "data"), CONTROLS
)
@pytest.mark.parametrize(
    ("error", "through_the_cloud"),
    [(REFUSED, False), (TransportWriteError("No answer"), True)],
    ids=["wrong device", "no answer"],
)
async def test_only_a_wrong_device_stops_the_cloud_write(
    hass,
    freezer,
    device_id,
    platform,
    suffix,
    service,
    data,
    mode,
    error,
    through_the_cloud,
) -> None:
    freezer.move_to(NOW)
    site = FakeSite([load_device(device_id)])

    async def refuse(self: Any, parameters: dict[str, Any]) -> bool:
        raise error

    with fake_wire(site):
        entry = await build_entry(site, mode)
        await start(hass, site, entry, freezer)
        found = [
            item.entity_id
            for item in er.async_entries_for_config_entry(
                er.async_get(hass), entry.entry_id
            )
            if item.domain == platform and item.unique_id.endswith(suffix)
        ]
        assert len(found) == 1, sorted(
            item.unique_id
            for item in er.async_entries_for_config_entry(
                er.async_get(hass), entry.entry_id
            )
            if item.domain == platform
        )
        site.writes.clear()
        call = hass.services.async_call(
            platform, service, {"entity_id": found[0], **data}, blocking=True
        )
        with (
            patch.object(utils, "PYLXPWEB_WRONG_DEVICE", WRONG_DEVICE, create=True),
            patch.object(ModbusTransport, "write_named_parameters", refuse),
            patch.object(DongleTransport, "write_named_parameters", refuse),
        ):
            if through_the_cloud:
                await call
            else:
                with pytest.raises(
                    HomeAssistantError, match="the other kind of device"
                ):
                    await call
        assert bool(site.writes) is through_the_cloud, site.writes
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


async def test_a_wrong_device_error_below_another_library_error(monkeypatch) -> None:
    """The inverter methods of pylxpweb wrap the error in their own."""
    monkeypatch.setattr(utils, "PYLXPWEB_WRONG_DEVICE", WRONG_DEVICE)
    coordinator = MagicMock()
    coordinator.data = {
        "devices": {
            "INV1": {"type": "inverter", "features": {"inverter_family": "EG4_HYBRID"}}
        }
    }
    coordinator.is_transport_link_down.return_value = False
    cloud_write = AsyncMock()

    async def local_write() -> None:
        try:
            try:
                raise REFUSED
            except ValueError as err:
                raise LuxpowerDeviceError("Write failed") from err
        except LuxpowerDeviceError as err:
            raise HomeAssistantError("Failed to write") from err

    with pytest.raises(HomeAssistantError, match="the other kind of device"):
        await utils.async_write_with_cloud_fallback(
            coordinator, "INV1", "SOC", local_write=local_write, cloud_write=cloud_write
        )
    cloud_write.assert_not_awaited()
