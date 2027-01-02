"""Update platform for EG4 Web Monitor integration."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
from typing import Any, cast

from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from pylxpweb.models import ParallelFirmwareWarning

from . import repair_registry as ir
from .catalog_service import CatalogUpdateService
from .const import DOMAIN
from .coordinator import EG4DataUpdateCoordinator, device_listener_context
from .parallel_firmware import ParallelUpdate
from .repairs import request_confirmation
from pylxpweb.catalog import FirmwareCheckResult

_LOGGER = logging.getLogger(__name__)

# Serialize firmware update install actions per platform.
PARALLEL_UPDATES = 1

# Install locks keyed by device serial, at MODULE level so they survive
# config-entry reloads: a reload creates a replacement entity (and would
# create a fresh per-instance lock) while an in-flight install coroutine
# still holds the old entity — both could then reach the update API during
# backend visibility lag (codex review of the post-beta.1 scan fixes).
_INSTALL_LOCKS: dict[str, asyncio.Lock] = {}
_PLANT_LOCKS: dict[str, asyncio.Lock] = {}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up EG4 update entities."""
    coordinator: EG4DataUpdateCoordinator = entry.runtime_data

    entities: list[UpdateEntity] = []

    if not coordinator.data or "devices" not in coordinator.data:
        return

    # Create update entities for inverters and GridBOSS devices
    for serial, device_data in coordinator.data["devices"].items():
        device_type = device_data.get("type")

        # Only create update entities for inverters and GridBOSS
        if device_type in ["inverter", "gridboss"]:
            entities.append(EG4FirmwareUpdateEntity(coordinator, serial))

    async_add_entities(entities)


class EG4FirmwareUpdateEntity(
    CoordinatorEntity[EG4DataUpdateCoordinator], UpdateEntity
):
    """Firmware update entity for EG4 devices."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_supported_features = (
        UpdateEntityFeature.INSTALL | UpdateEntityFeature.PROGRESS
    )
    _attr_icon = "mdi:update"

    def __init__(self, coordinator: EG4DataUpdateCoordinator, serial: str) -> None:
        """Initialize the update entity."""
        super().__init__(coordinator, context=device_listener_context(serial))
        self._serial = serial
        self._attr_unique_id = f"{serial}_firmware_update"
        self._attr_name = "Firmware"

        # Serializes installs: HA deliberately skips its internal busy flag
        # for native-progress entities, and this entity's in_progress is
        # coordinator-derived (lags a poll cycle) — so two same-window
        # update.install calls would both pass HA's guard and could both
        # reach standardUpdate/run before either registers server-side
        # (post-beta.1 scan P2). Shared per-serial via the module registry
        # so a config-entry reload cannot mint a second, independent lock.
        self._install_lock = _INSTALL_LOCKS.setdefault(serial, asyncio.Lock())
        self._plant_lock = _PLANT_LOCKS.setdefault(
            str(coordinator.plant_id or serial), asyncio.Lock()
        )
        self._cancel_confirmation: Callable[[], None] | None = None
        self._parallel: ParallelUpdate | None = None
        self._confirmed_task: asyncio.Task[None] | None = None

    async def async_added_to_hass(self) -> None:
        """Recreate recovery warnings after restart, never the approval."""
        await super().async_added_to_hass()
        self._parallel = ParallelUpdate(self.hass, self.entity_id, self._serial)
        self.async_on_remove(self._cleanup_firmware)
        await self._parallel.check_interruption()

    @callback
    def _cleanup_firmware(self) -> None:
        if self._cancel_confirmation:
            self._cancel_confirmation()
        if self._confirmed_task:
            self._confirmed_task.cancel()
        self._parallel = None

    @callback
    def _confirm(self, warning: ParallelFirmwareWarning, on_grid: bool) -> None:
        """Hand the slow operation back to the update entity after the form."""
        parallel = self._parallel
        if parallel is None:
            return

        async def run() -> None:
            try:
                if self.in_progress or not self.available:
                    raise HomeAssistantError("Inverter busy or unavailable")
                await self._install(warning, on_grid)
            except asyncio.CancelledError:
                parallel.report("parallel_firmware_failed")
                raise
            except Exception:
                _LOGGER.exception(
                    "Confirmed firmware update failed for %s", self.entity_id
                )
                parallel.report("parallel_firmware_failed")
            finally:
                self._confirmed_task = None

        self._confirmed_task = self.hass.async_create_background_task(
            run(), f"EG4 firmware {self.entity_id}", eager_start=False
        )

    @property
    def device_info(self) -> DeviceInfo | None:
        """Return device information for entity grouping."""
        return cast(DeviceInfo | None, self.coordinator.get_device_info(self._serial))

    def _device_data(self) -> dict[str, Any] | None:
        """Return device data dict for this serial, or None."""
        if not self.coordinator.data or "devices" not in self.coordinator.data:
            return None
        result: dict[str, Any] | None = self.coordinator.data["devices"].get(
            self._serial
        )
        return result

    def _update_info_field(self, key: str) -> str | None:
        """Return a string field from firmware_update_info, or None."""
        device_data = self._device_data()
        if not device_data:
            return None
        update_info = device_data.get("firmware_update_info")
        if update_info:
            val = update_info.get(key)
            return str(val) if val is not None else None
        return None

    @property
    def installed_version(self) -> str | None:
        """Return the currently installed firmware version."""
        device_data = self._device_data()
        if not device_data:
            return None
        version = device_data.get("firmware_version")
        return str(version) if version is not None else None

    def _catalog_check(self) -> FirmwareCheckResult | None:
        """Query the offline-first Versions & Device Catalog when cloud info is absent."""
        service = getattr(self.coordinator, "catalog_service", None)
        if not isinstance(service, CatalogUpdateService):
            return None
        device_data = self._device_data()
        if not device_data:
            return None
        features = device_data.get("features") or {}
        type_code = features.get("device_type_code")
        if not isinstance(type_code, int) or isinstance(type_code, bool):
            type_code = 50 if device_data.get("type") == "gridboss" else None
        return service.check_firmware(
            firmware_version=self.installed_version,
            type_code=type_code,
        )

    def _has_cloud_api(self) -> bool:
        """Return whether the coordinator has an active cloud HTTP API."""
        has_http_api = getattr(self.coordinator, "has_http_api", True)
        return bool(has_http_api()) if callable(has_http_api) else bool(has_http_api)

    @property
    def supported_features(self) -> UpdateEntityFeature:
        """Return supported update features (omit INSTALL on pure-local catalog-only units)."""
        if (
            isinstance(
                getattr(self.coordinator, "catalog_service", None), CatalogUpdateService
            )
            and not self._has_cloud_api()
        ):
            return UpdateEntityFeature.RELEASE_NOTES
        return self._attr_supported_features

    @property
    def latest_version(self) -> str | None:
        """Return the latest available firmware version."""
        latest = self._update_info_field("latest_version")
        if latest is not None:
            return latest
        # Cloud-connected entries already get authoritative firmware status from
        # the portal (absent latest_version == up to date). Only pure-local
        # entries without cloud fall back to the offline GitHub Versions Catalog.
        if not self._has_cloud_api():
            catalog_res = self._catalog_check()
            if catalog_res is not None:
                if catalog_res.state == "update":
                    return catalog_res.latest_version
                if catalog_res.state == "current":
                    return self.installed_version
                # Unknown channel/device on local-only: report None honestly
                return None
        return self.installed_version

    @property
    def release_summary(self) -> str | None:
        """Return release summary."""
        summary = self._update_info_field("release_summary")
        if summary is not None:
            return summary
        catalog_res = self._catalog_check()
        if (
            catalog_res is not None
            and catalog_res.release
            and catalog_res.release.summary
        ):
            return catalog_res.release.summary
        return None

    @property
    def release_url(self) -> str | None:
        """Return release URL."""
        url = self._update_info_field("release_url")
        if url is not None:
            return url
        catalog_res = self._catalog_check()
        if (
            catalog_res is not None
            and catalog_res.release
            and catalog_res.release.source_url
        ):
            return catalog_res.release.source_url
        return None

    @property
    def title(self) -> str | None:
        """Return update title."""
        title = self._update_info_field("title")
        if title is not None:
            return title
        device_data = self._device_data()
        if not device_data:
            return None
        model = device_data.get("model", "Device")
        return f"{model} Firmware"

    @property
    def in_progress(self) -> bool:
        """Return if firmware update is in progress.

        While THIS entity is driving an install (its per-serial lock is held),
        report in-progress for the entire multi-component chain. The
        coordinator's cached firmware status can briefly read idle between
        components — e.g. during an inter-component eligibility-busy gap, when
        pylxpweb's not-in-progress progress cache is still warm and an unforced
        coordinator poll replays it — which would otherwise flicker the entity
        to idle mid-update (issue #353). The install lock is held for the whole
        ``run_firmware_update_to_completion`` chain, so it is the authoritative
        signal for an HA-initiated update.
        """
        if self._install_lock.locked():
            return True
        device_data = self._device_data()
        if not device_data:
            return False
        update_info = device_data.get("firmware_update_info")
        if update_info:
            return bool(update_info.get("in_progress", False))
        return False

    @property
    def update_percentage(self) -> int | None:
        """Return firmware update progress percentage (0-100), or None.

        pylxpweb selects one matching ``remoteUpdate/info`` row and parses its
        ``updateRate`` without chain aggregation (verified-against-code:
        pylxpweb ab87902, ``FirmwareUpdateMixin.get_firmware_update_progress``).
        Whether that portal row represents one firmware component rather than
        overall chain progress is asserted-unverified (issues #353/#512).

        An HA-initiated multi-step install holds ``_install_lock`` for the
        whole chain, so publishing that row percentage would misrepresent
        progress when a multi-component update is underway (#512). Return
        None while the lock is held so Home Assistant shows an indeterminate
        spinner.

        For externally initiated updates (lock not held), intermediate values
        still surface, but 0 and 100 map to None while the device row still
        claims an active installation — pylxpweb seeds 0 after a successful
        start (verified-against-code: pylxpweb v0.9.39b11 / ab87902,
        ``FirmwareUpdateMixin.start_firmware_update``), and an active 100%
        was observed on a 6000XP (asserted-unverified: issues #353/#512).

        A cached ``in_progress=True`` row cannot survive persistent refresh
        failures indefinitely: the coordinator bounds that carry-forward
        (#573, ``_expire_stale_firmware_activity``) and republishes the row
        as not-installing with an unknown percentage once the staleness
        window is spent, so this entity releases ``in_progress`` and Home
        Assistant accepts new installs again.
        """
        # HA-initiated chain: never publish current-row percentages as chain progress.
        if self._install_lock.locked():
            return None

        device_data = self._device_data()
        if not device_data:
            return None
        update_info = device_data.get("firmware_update_info")
        if not update_info:
            return None

        percentage = update_info.get("update_percentage")
        if percentage is None:
            return None

        pct = int(percentage)
        # External install still active: suppress endpoint values 0 / 100.
        if bool(update_info.get("in_progress", False)) and pct in (0, 100):
            return None
        return pct

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return (
            self.coordinator.last_update_success
            and self.coordinator.data is not None
            and "devices" in self.coordinator.data
            and self._serial in self.coordinator.data["devices"]
        )

    async def async_install(
        self, version: str | None, backup: bool, **kwargs: Any
    ) -> None:
        """Install firmware update, running multi-step chains to completion.

        Some devices (e.g. 6000XP) require the cloud update call once per
        firmware component — a single call leaves them on a partial version
        (issue #353). ``run_firmware_update_to_completion`` re-checks and
        re-runs until the device converges, and its result is checked so a
        refused start or partial chain surfaces as an error instead of
        logging "initiated" and silently stopping short.

        Long-running by design: a step takes 20-40 minutes and chains can
        double that. HA keeps the service task alive past the 10s service
        limit and this entity reports progress via in_progress/percentage.
        If HA restarts mid-chain, the device finishes its current step on
        its own and pressing Install again resumes from the remaining
        components (the orchestrator re-checks before every run).
        """
        if self._confirmed_task is not None:
            raise HomeAssistantError("A confirmed firmware update is already pending")
        await self._install(None, False)

    async def _install(
        self, warning: ParallelFirmwareWarning | None, on_grid: bool
    ) -> None:
        if self._install_lock.locked() or self._plant_lock.locked():
            raise HomeAssistantError(
                "A firmware update is already running at this station"
            )

        if self._cancel_confirmation:
            self._cancel_confirmation()
            self._cancel_confirmation = None
        _LOGGER.info("Installing firmware update for %s", self._serial)

        # Get device object from coordinator
        device = self.coordinator._get_device_object(self._serial)
        if not device:
            raise HomeAssistantError(
                f"Device {self._serial} not found for firmware update"
            )

        try:
            async with self._install_lock, self._plant_lock:
                # in_progress derives from the lock, not coordinator data —
                # publish the transition explicitly, because device-scoped
                # listener routing (#532) will not re-notify this entity on a
                # byte-identical device record while the chain runs.
                if self.hass is not None:
                    self.async_write_ha_state()
                parallel = self._parallel
                if parallel is not None:
                    await parallel.check_recovery(self.coordinator.require_client())
                if warning is None:
                    result = await device.run_firmware_update_to_completion()
                else:
                    if parallel is None:
                        raise HomeAssistantError("Firmware confirmation expired")
                    result = await parallel.run(
                        self.coordinator.require_client(), device, warning, on_grid
                    )
                pending = getattr(result, "parallel_warning", None)
                if isinstance(pending, ParallelFirmwareWarning) and self._parallel:
                    if pending.serial_number != self._serial:
                        raise HomeAssistantError("Unexpected firmware warning target")

                    @callback
                    def start(grid: bool) -> None:
                        self._confirm(pending, grid)

                    self._cancel_confirmation = request_confirmation(
                        self.hass, self.entity_id, pending, start
                    )
        except Exception as err:
            _LOGGER.error("Failed to run firmware update for %s: %s", self._serial, err)
            raise
        finally:
            if self.hass is not None:
                self.async_write_ha_state()
            # Best-effort refresh so entity state reflects reality on every
            # outcome. Must not raise: an exception here would replace the
            # orchestrator's exception (or discard its failure result).
            try:
                await self.coordinator.async_request_refresh()
            except Exception:
                _LOGGER.debug(
                    "Post-install coordinator refresh failed for %s",
                    self._serial,
                    exc_info=True,
                )

        if not result.success:
            if self._cancel_confirmation:
                raise HomeAssistantError(
                    "Parallel inverter update paused. Open Settings > Repairs "
                    "within 10 minutes to review backup power and confirm."
                )
            raise HomeAssistantError(
                f"Firmware update for {self._serial} did not complete: "
                f"{result.message} (steps run: {result.steps_run}, "
                f"current version: {result.final_version or 'unknown'})"
            )

        if self._parallel:
            ir.async_delete_issue(
                self.hass, DOMAIN, f"parallel_firmware_failed_{self._serial}"
            )
        _LOGGER.info(
            "Firmware update for %s complete after %d step(s); version %s",
            self._serial,
            result.steps_run,
            result.final_version,
        )
