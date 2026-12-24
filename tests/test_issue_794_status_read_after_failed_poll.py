"""Issue #794: no quick-charge status read right after a failed poll read.

A mute dongle makes the combined input read wait out the response timeout. The
quick-charge status read of H233/H234 that follows in the same cycle then waited
out a second one. A real pylxpweb inverter and the real endpoint gate run here;
only the raw transport is simulated.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant
from pylxpweb.devices import HybridInverter
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eg4_web_monitor.const import DOMAIN
from custom_components.eg4_web_monitor.coordinator import EG4DataUpdateCoordinator
from tests.test_issue_790_dongle_reset_recovery import (
    SERIAL,
    _capability,
    _CombinedRaw,
    _expire_all,
    _inverter,
)

HYBRID_TARGET = {"features": {"inverter_family": "EG4_HYBRID"}}
OFFGRID_TARGET = {"features": {"inverter_family": "EG4_OFFGRID"}}


class _StatusRaw(_CombinedRaw):
    """Answers H233/H234 with a running 45 minute charge, unless muted."""

    async def read_parameters(self, start: int, count: int) -> dict[int, int]:
        await self._answer(f"read_parameters({start}, {count})")
        return {
            register: value
            for register, value in {233: 1, 234: 45}.items()
            if start <= register < start + count
        }


def _setup(hass: HomeAssistant) -> tuple[EG4DataUpdateCoordinator, HybridInverter, Any]:
    entry = MockConfigEntry(domain=DOMAIN, data={"connection_type": "local"})
    entry.add_to_hass(hass)
    coordinator = EG4DataUpdateCoordinator(hass, entry)
    coordinator._endpoint_bus_registry.validate_capability = MagicMock(
        side_effect=lambda candidate, **kwargs: candidate
    )
    coordinator.client = None
    capability, raw = _capability(_StatusRaw)
    return coordinator, _inverter(capability), raw


async def _cycle(
    coordinator: EG4DataUpdateCoordinator,
    inverter: HybridInverter,
    features: dict[str, Any],
) -> dict[str, Any] | None:
    """One poll: read the inverter, then its status, and publish the result."""
    _expire_all(inverter)
    await inverter.refresh()
    target = dict(features)
    await coordinator._fetch_quick_charge_status(inverter, target)
    coordinator.data = {"devices": {SERIAL: target}}
    return target.get("quick_charge_status")


def _status_reads(raw: Any) -> int:
    return sum(call.startswith("read_parameters") for call in raw.wire_calls)


@pytest.mark.parametrize("failed_cycles", [1, 3])
async def test_failed_poll_skips_the_local_status_read(
    hass: HomeAssistant, failed_cycles: int
) -> None:
    """The old status stays, and the first good poll reads it at once."""
    coordinator, inverter, raw = _setup(hass)
    good = await _cycle(coordinator, inverter, HYBRID_TARGET)
    assert good is not None and good["quickChargeMinute"] == 45
    reads = _status_reads(raw)

    raw.muted = True
    for _ in range(failed_cycles):
        coordinator._last_status_fetch.clear()  # due again
        assert await _cycle(coordinator, inverter, HYBRID_TARGET) is good
    assert inverter.transport_link_down is (failed_cycles == 3)
    assert _status_reads(raw) == reads

    raw.muted = False
    inverter._last_link_probe_monotonic = None  # probe now
    fresh = await _cycle(coordinator, inverter, HYBRID_TARGET)
    assert _status_reads(raw) > reads
    assert fresh is not None and fresh["fetched_at"] > good["fetched_at"]


async def test_failed_poll_keeps_the_cloud_status_read(hass: HomeAssistant) -> None:
    """An off-grid hybrid entry reads the status from the portal regardless.

    Only its local H234 mirror is skipped after a failed poll.
    """
    coordinator, inverter, raw = _setup(hass)
    client = coordinator.client = MagicMock()
    client.api.control.get_quick_charge_status = AsyncMock(
        return_value=MagicMock(hasUnclosedQuickChargeTask=True)
    )

    raw.muted = True
    status = await _cycle(coordinator, inverter, OFFGRID_TARGET)

    client.api.control.get_quick_charge_status.assert_awaited_once_with(SERIAL)
    assert status is not None and status["hasUnclosedQuickChargeTask"] is True
    assert status["quickChargeMinute"] is None
    assert _status_reads(raw) == 0

    raw.muted = False
    coordinator._last_status_fetch.clear()
    status = await _cycle(coordinator, inverter, OFFGRID_TARGET)
    assert status is not None and status["quickChargeMinute"] == 45
