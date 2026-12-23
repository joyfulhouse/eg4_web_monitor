"""Cloud checks and EPS recovery for a confirmed parallel inverter update."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from pylxpweb import LuxpowerClient
from pylxpweb.devices import BaseInverter
from pylxpweb.models import (
    FirmwareUpdateInfo,
    FirmwareUpdateRunResult,
    InverterRuntime,
    ParallelFirmwareWarning,
    UpdateEligibilityMessage,
)

from . import repair_registry as ir
from .const import DOMAIN


class ParallelUpdate:
    """Run only the selected inverter. Never retain permission across restarts."""

    def __init__(self, hass: HomeAssistant, entity_id: str, serial: str) -> None:
        self.hass = hass
        self.entity_id = entity_id
        self.serial = serial
        key = ir.repair_issue_id(hass, f"parallel_firmware_recovery_{serial}")
        self.marker = Store[dict[str, bool]](hass, 1, f"{DOMAIN}.{key}")

    def report(self, key: str) -> None:
        """Keep identifying details in memory only."""
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            f"{key}_{self.serial}",
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=key,
            translation_placeholders={"entity": self.entity_id},
        )

    async def check_interruption(self) -> None:
        """Recreate a warning without writing to a rebooting inverter."""
        if await self.marker.async_load():
            self.report("parallel_firmware_recovery")

    async def _idle(self, client: LuxpowerClient) -> bool:
        status = await client.api.firmware.get_firmware_update_status()
        # A missing start flag or an end flag alone cannot establish idle.
        return (
            not status.progressing
            and not status.receiving
            and all(
                row.is_complete
                or (
                    row.is_failed and row.isSendEndUpdate and bool(row.stopTime.strip())
                )
                for row in status.deviceInfos
            )
        )

    async def _ready(
        self, client: LuxpowerClient, *, require_warning: bool = False
    ) -> bool:
        # The status feed can lag a busy response from the parallel group.
        eligibility = await client.api.firmware.check_update_eligibility(self.serial)
        return (
            eligibility.success
            and (
                eligibility.msg == UpdateEligibilityMessage.WARN_PARALLEL
                or (not require_warning and eligibility.is_allowed)
            )
            and await self._idle(client)
        )

    async def _runtime(self, client: LuxpowerClient) -> InverterRuntime:
        client.invalidate_cache_for_device(self.serial)
        runtime = await client.api.devices.get_inverter_runtime(self.serial)
        # EG4 reports serverTime in UTC. A new request can still return an
        # old sample. Reject absent or stale telemetry before dropping EPS.
        sampled = datetime.fromisoformat(runtime.serverTime)
        if sampled.tzinfo is None:
            sampled = sampled.replace(tzinfo=UTC)
        age = (datetime.now(UTC) - sampled).total_seconds()
        if (
            not runtime.success
            or runtime.serialNum != self.serial
            or not -60 <= age <= 300
            or runtime.lost
            or runtime.statusText.strip().casefold() == "offline"
            or not runtime.hasRuntimeData
        ):
            raise HomeAssistantError("Cannot verify live inverter status")
        return runtime

    async def _eps(self, client: LuxpowerClient) -> bool:
        # The convenience getter raises on missing data, but reads through the
        # cache and does not check which device answered. Here only explicit
        # readback can establish the prior state or a safe restore.
        client.invalidate_cache_for_device(self.serial)
        response = await client.api.control.read_parameters(self.serial, 21, 1)
        enabled = response.parameters.get("FUNC_EPS_EN")
        if (
            not response.success
            or response.inverterSn != self.serial
            or response.deviceType != 6
            or response.startRegister != 21
            or response.pointNumber != 1
            or not isinstance(enabled, bool)
        ):
            raise HomeAssistantError("Cannot verify EPS backup setting")
        return enabled

    async def _set_eps(self, client: LuxpowerClient, enabled: bool) -> None:
        write = (
            client.api.control.enable_battery_backup
            if enabled
            else client.api.control.disable_battery_backup
        )
        response = await write(self.serial)
        if not response.success or await self._eps(client) != enabled:
            raise HomeAssistantError("EPS backup change could not be verified")

    async def check_recovery(self, client: LuxpowerClient) -> None:
        """Refuse a subsequent install while a previous EPS change is unresolved."""
        if await self.marker.async_load():
            if not await self._ready(client) or not await self._eps(client):
                self.report("parallel_firmware_recovery")
                raise HomeAssistantError(
                    "Check the previous transfer and restore EPS backup first"
                )
            await self._clear_marker()

    async def _clear_marker(self) -> None:
        await self.marker.async_remove()
        ir.async_delete_issue(
            self.hass, DOMAIN, f"parallel_firmware_recovery_{self.serial}"
        )

    async def _restore_eps(
        self, client: LuxpowerClient, disable_verified: bool
    ) -> None:
        """Keep the reminder until an EPS change has been accounted for."""
        if not await self._ready(client):
            raise HomeAssistantError("Could not verify idle status to restore EPS")
        if await self._eps(client):
            if not disable_verified:
                # A timed-out disable may apply after this read.
                self.report("parallel_firmware_recovery")
                return
        else:
            if not await self._ready(client):
                raise HomeAssistantError("Transfer activity before EPS restore")
            await self._set_eps(client, True)
        await self._clear_marker()

    async def _verify_mode(
        self, client: LuxpowerClient, warning: ParallelFirmwareWarning, on_grid: bool
    ) -> None:
        runtime = await self._runtime(client)
        # Raw runtime units are decivolts and hundredths of a hertz.
        if runtime.fwCode.casefold() != warning.installed_version.casefold():
            raise HomeAssistantError("Firmware changed since confirmation")
        if on_grid:
            if not (900 <= runtime.vacr <= 2800 and 4500 <= runtime.fac <= 6500):
                raise HomeAssistantError("Grid power could not be confirmed")
        elif any((runtime.vacr, runtime.vacs, runtime.vact, runtime.fac)):
            raise HomeAssistantError("Grid measurements contradict off-grid selection")

    async def _verify_completion(self, client: LuxpowerClient, target: str) -> None:
        """Allow time for a restarting device to return to the portal."""
        for attempt in range(13):
            try:
                if await self._idle(client):
                    runtime = await self._runtime(client)
                    if runtime.fwCode.casefold() == target.casefold():
                        return
            except Exception:
                if attempt == 12:
                    raise
            if attempt < 12:
                await asyncio.sleep(10)
        raise HomeAssistantError(
            "Could not verify the updated firmware and idle status"
        )

    async def run(
        self,
        client: LuxpowerClient,
        device: BaseInverter,
        warning: ParallelFirmwareWarning,
        on_grid: bool,
    ) -> FirmwareUpdateRunResult:
        """Revalidate before any settings write, then use the regular runner."""
        if warning.serial_number != self.serial or device.serial_number != self.serial:
            raise HomeAssistantError("Firmware update target changed")
        check = await client.api.firmware.check_firmware_updates(self.serial)
        offer = FirmwareUpdateInfo.from_api_response(check, title="Firmware")
        if (
            not check.success
            or check.details.deviceType != 6
            or not check.details.type6
            or check.details.midbox
            or check.details.serialNum != self.serial
            or not offer.update_available
            or offer.installed_version != warning.installed_version
            or offer.latest_version != warning.target_version
        ):
            raise HomeAssistantError("Firmware offer changed. Review the update again")
        if not await self._ready(client, require_warning=True):
            raise HomeAssistantError("Parallel update eligibility changed")
        restore = on_grid and await self._eps(client)
        # Parameter reads can be slow. Take the grid sample after the read
        # and check the status again before changing EPS or starting a flash.
        await self._verify_mode(client, warning, on_grid)
        if on_grid and not await self._ready(client, require_warning=True):
            raise HomeAssistantError("Transfer activity during firmware preparation")
        # An ambiguous start or timeout may leave a transfer running. Do
        # not send a configuration write until completion is confirmed.
        safe_to_restore = True
        disable_verified = False
        if restore:
            await self.marker.async_save({"restore_eps": True})
            if not await self.marker.async_load():
                raise HomeAssistantError("Could not save EPS recovery reminder")
        try:
            if restore:
                await self._set_eps(client, False)
                disable_verified = True
                await self._verify_mode(client, warning, on_grid)
                if not await self._idle(client):
                    raise HomeAssistantError("Transfer activity after EPS change")
            safe_to_restore = False
            result: FirmwareUpdateRunResult = (
                await device.run_firmware_update_to_completion(
                    parallel_acknowledgement=warning
                )
            )
            if result.success:
                await self._verify_completion(client, warning.target_version)
                safe_to_restore = True
            elif result.steps_run == 0:
                safe_to_restore = True
            return result
        finally:
            if restore:
                try:
                    if safe_to_restore:
                        await self._restore_eps(client, disable_verified)
                    else:
                        self.report("parallel_firmware_recovery")
                except BaseException:
                    self.report("parallel_firmware_recovery")
                    raise
