"""Time platform for EG4 Web Monitor integration.

Exposes the inverter's packed-time schedules as native Home Assistant ``time``
entities: per schedule type, 2 or 3 daily windows × (start, end). Each schedule
occupies ``2 × windows`` consecutive holding registers and each 16-bit register
packs hour (low byte) and minute (high byte) — verified by the live cloud
register probes in pylxpweb ``docs/inverters/``. Seven families are exposed:

- Classic (AC Charge/First, Forced Charge/Discharge; issues #277 + #295): 3
  windows, cloud params ``{prefix}_{START|END}_{HOUR|MINUTE}{suffix}`` with
  window 1 unsuffixed and windows 2/3 suffixed ``_1``/``_2``.
- writeTime (Generator/Off-Grid/Peak Shaving; pylxpweb PR #209): all windows
  suffixed ``_1..._N`` (no bare window); cloud writes use pylxpweb's atomic
  ``write_time_parameter`` (portal ``writeTime`` endpoint). Peak Shaving reads
  back under the interleaved ``LSP_HOLD_DIS_CHG_POWER_TIME_{n}`` params.

The schedule types, their registers, cloud parameter prefixes, window counts,
suffix schemes and family gates all come from the declarative
``SCHEDULE_TIME_TYPES`` table in const/modbus.py (mirroring pylxpweb's
``SCHEDULE_CONFIGS``). All schedule time entities are registry-disabled by
default (opt-in advanced feature).

Write paths:
- LOCAL / HYBRID with an attached transport, on a POSITIVELY RESOLVED
  non-off-grid family: one packed register write (FC06) via
  :meth:`EG4DataUpdateCoordinator.write_register`.
- Off-grid/unresolved families (#570 r5): the local packed write is blocked
  fail-closed — the write routes through the cloud paths below (with the
  local-raw cache seeded), and a pure-LOCAL install raises.
- CLOUD: writeTime families use the atomic ``write_time_parameter``; classic
  families use the portal's separate ``*_HOUR`` + ``*_MINUTE`` writes.

Read path: the coordinator's parameter poll. Locally the packed raw values
surface under pylxpweb's parameter-cache keys (see each spec's
``local_param_keys`` alias chains); the cloud returns the separated
hour/minute values (or Peak Shaving's LSP params).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterable, Iterator
from contextlib import AsyncExitStack, asynccontextmanager
import logging
from datetime import time
from typing import TYPE_CHECKING, Any

from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

if TYPE_CHECKING:
    from homeassistant.components.time import TimeEntity
else:
    from homeassistant.components.time import TimeEntity

from pylxpweb.constants import pack_time, unpack_time
from pylxpweb.endpoints.control import ControlEndpoints

from . import EG4ConfigEntry
from .base_entity import EG4BaseTime
from .const import SCHEDULE_TIME_TYPES, ScheduleTimeSpec
from .control_discovery import setup_control_entity_discovery
from .coordinator import DualFormSeed, EG4DataUpdateCoordinator
from .smart_port_options import create_port_option_entities
from .utils import (
    async_write_with_cloud_fallback,
    flag_offgrid_control_suppression,
    is_hybrid_family,
    is_offgrid_family,
    is_positively_non_offgrid_family,
    is_supported_control_model,
)

_LOGGER = logging.getLogger(__name__)

# Silver tier requirement: Specify parallel update count
MAX_PARALLEL_UPDATES = 3

# The Generator/Off-Grid/Peak Shaving families write via pylxpweb's atomic
# ``write_time_parameter`` (portal writeTime endpoint). Older pylxpweb releases
# lack it, so those entities are not created there — the manifest floor bump
# lands at release time, not in this change. AC Charge/First/Forced families
# are unaffected.
_SUPPORTS_WRITE_TIME = hasattr(ControlEndpoints, "write_time_parameter")
_logged_missing_write_time = False


def _schedule_window_suffix(spec: ScheduleTimeSpec, window: int) -> str:
    """Return the cloud parameter suffix for a schedule window.

    Classic families leave window 1 unsuffixed and suffix windows 2/3
    ``_1``/``_2``; the writeTime families number ALL windows ``_1..._N``
    (portal holdParam convention, live register probes). Single source for
    the scheme, shared by ``schedule_boundary_params`` and the writeTime
    composite param in ``EG4ScheduleTimeEntity``.
    """
    if spec.bare_first_window:
        return "" if window == 1 else f"_{window - 1}"
    return f"_{window}"


def schedule_boundary_params(
    spec: ScheduleTimeSpec, window: int, *, is_end: bool
) -> tuple[int, str, str]:
    """Return ``(register, cloud hour param, cloud minute param)`` for a boundary.

    Single source for the packed-register arithmetic and cloud param naming
    (window suffix scheme, Peak Shaving's interleaved LSP reads) shared by the
    schedule time entities, the schedule-state binary sensors and the
    clear-schedule buttons (#563).

    Args:
        spec: The schedule type's declarative table entry.
        window: User-facing window number (1-N).
        is_end: False for the window start boundary, True for the end.

    Returns:
        The holding register address, the cloud hour parameter name and the
        cloud minute parameter name for the boundary.
    """
    register = spec.base_register + (window - 1) * 2 + (1 if is_end else 0)

    # Peak Shaving reports its schedule under the interleaved
    # LSP_HOLD_DIS_CHG_POWER_TIME_{n} params rather than the
    # {prefix}_{START|END}_{HOUR|MINUTE} convention.
    if spec.read_lsp_base is not None:
        lsp_base = spec.read_lsp_base + (window - 1) * 4 + (2 if is_end else 0)
        return (
            register,
            f"LSP_HOLD_DIS_CHG_POWER_TIME_{lsp_base}",
            f"LSP_HOLD_DIS_CHG_POWER_TIME_{lsp_base + 1}",
        )

    boundary = "END" if is_end else "START"
    suffix = _schedule_window_suffix(spec, window)
    return (
        register,
        f"{spec.cloud_prefix}_{boundary}_HOUR{suffix}",
        f"{spec.cloud_prefix}_{boundary}_MINUTE{suffix}",
    )


def decode_schedule_boundary(
    spec: ScheduleTimeSpec,
    window: int,
    *,
    is_end: bool,
    params: dict[str, Any],
    local_raw: bool,
) -> time | None:
    """Decode one schedule boundary from a parameter cache.

    A local-raw cache surfaces the raw packed register under the spec's
    ``local_param_keys`` alias chains; a cloud cache holds the separated
    hour/minute params. Returns None when no alias carries a value or the
    value is not a plausible time — callers must treat None as "unknown",
    never as "no schedule".

    With a local transport attached (``local_raw``) the cache is USUALLY the
    raw local read, but while pylxpweb declares the link down it refills the
    same cache from the cloud (#724). Each value's type says which format it
    is in — pylxpweb's local read yields ints for these registers, the cloud
    yields strings — so the decode follows the value, never a cache-wide
    assumption: packed ints are unpacked, cloud strings are read as separate
    hour/minute fields, and anything else is unknown. This also resolves the
    reg-68..71 name collision: pylxpweb's local name for reg 68,
    ``HOLD_AC_CHARGE_START_HOUR_1``, is the cloud's WINDOW-2 start hour, and
    only its type tells the two apart.

    Type identifies the representation, not its freshness: pylxpweb's #282
    partial-read carry-forward can leave a stale packed alias beside fresh
    cloud fields for the same boundary (or the reverse after link
    recovery), and nothing in the cache says which one was just read. When
    both representations are present they must AGREE; a disagreement is
    unknown (None), never a guess between a stale and a fresh value.

    Args:
        spec: The schedule type's declarative table entry.
        window: User-facing window number (1-N).
        is_end: False for the window start boundary, True for the end.
        params: The device's parameter cache.
        local_raw: True when a local transport is attached (the cache may
            hold raw register values).
    """
    register, hour_param, minute_param = schedule_boundary_params(
        spec, window, is_end=is_end
    )
    try:
        if not local_raw:
            return _decode_hour_minute(params.get(hour_param), params.get(minute_param))
        raw_time: time | None = None
        for key in spec.local_param_keys[register]:
            raw = params.get(key)
            if raw is None or isinstance(raw, (bool, str)):
                # A bool is a bit-field style decode and a str a cloud
                # field — never a packed register value; keep trying the
                # fallback keys.
                continue
            hour, minute = unpack_time(int(raw))
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                # Present but not a plausible packed time (corrupt read).
                return None
            raw_time = time(hour=hour, minute=minute)
            break
        hour_raw = params.get(hour_param)
        minute_raw = params.get(minute_param)
        # Only a pair of strings is a cloud observation: an int under the
        # cloud's hour/minute name is a packed register (local meaning).
        if not (isinstance(hour_raw, str) and isinstance(minute_raw, str)):
            return raw_time
        cloud_time = _decode_hour_minute(hour_raw, minute_raw)
        if raw_time is not None and raw_time != cloud_time:
            # Two representations of one boundary disagree and the cache
            # cannot say which is fresh (#724 review round 2).
            return None
        return cloud_time
    except (TypeError, ValueError):
        return None


def _decode_hour_minute(hour_raw: Any, minute_raw: Any) -> time | None:
    """Decode separated hour/minute fields; None when absent or implausible."""
    if hour_raw is None or minute_raw is None:
        return None
    hour = int(hour_raw)
    minute = int(minute_raw)
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return time(hour=hour, minute=minute)
    return None


def decode_schedule_window(
    spec: ScheduleTimeSpec,
    window: int,
    params: dict[str, Any],
    *,
    local_raw: bool,
) -> tuple[time, time] | None:
    """Decode one window's ``(start, end)`` from a parameter cache.

    Returns None when EITHER boundary is undecodable — a half-known window
    is unknown, not "clear".

    Args:
        spec: The schedule type's declarative table entry.
        window: User-facing window number (1-N).
        params: The device's parameter cache.
        local_raw: True when the cache holds raw register values.
    """
    start = decode_schedule_boundary(
        spec, window, is_end=False, params=params, local_raw=local_raw
    )
    if start is None:
        return None
    end = decode_schedule_boundary(
        spec, window, is_end=True, params=params, local_raw=local_raw
    )
    if end is None:
        return None
    return start, end


# The two schedule-defined working modes of the SNA (EG4_OFFGRID)
# working-mode portal page (#563) — AC Charge and AC First. Keys into
# SCHEDULE_TIME_TYPES; single source for the schedule-state binary sensors
# and the clear-schedule buttons.
_OFFGRID_SCHEDULE_DEFINED_KEYS: tuple[str, ...] = ("ac_charge", "ac_first")


def offgrid_schedule_devices(
    coordinator: EG4DataUpdateCoordinator,
) -> Iterator[tuple[str, ScheduleTimeSpec]]:
    """Yield ``(serial, spec)`` for each schedule-defined off-grid working mode.

    Gated on a POSITIVELY resolved EG4_OFFGRID family (fails closed on
    UNKNOWN/missing, like the time platform's ``offgrid`` gate): the
    schedule-state entities exist because the family has no AC Charge enable
    toggle, so creating them on grid-tied hardware — where the real switch
    exists — would be noise. Shared by the binary_sensor and button
    platforms so the family gate and the schedule-key set have one home;
    write-capable entities additionally gate on a cloud client at their own
    platform (the read-only sensors must not).
    """
    specs = {spec.key: spec for spec in SCHEDULE_TIME_TYPES}
    for serial, device_data in (coordinator.data or {}).get("devices", {}).items():
        if device_data.get("type") != "inverter":
            continue
        if not is_offgrid_family(device_data):
            continue
        for key in _OFFGRID_SCHEDULE_DEFINED_KEYS:
            yield serial, specs[key]


@asynccontextmanager
async def schedule_register_locks(
    coordinator: EG4DataUpdateCoordinator,
    serial: str,
    registers: Iterable[int],
) -> AsyncIterator[None]:
    """Hold the ``schedule:{register}`` transaction lock of every given register.

    Locks are acquired in REGISTER ORDER and released together. A
    single-boundary time write holds exactly one of them, so the
    schedule-wide clear (which passes every window register of the schedule)
    cannot deadlock against a concurrent time write. Single source for the
    lock-key convention shared by the schedule time entities and the
    clear-schedule buttons (#563).
    """
    async with AsyncExitStack() as stack:
        for register in sorted(set(registers)):
            await stack.enter_async_context(
                coordinator.control_transaction_lock(serial, f"schedule:{register}")
            )
        yield


def _schedule_supported(spec: ScheduleTimeSpec, device_data: dict[str, Any]) -> bool:
    """Whether a device should get a schedule type's entities.

    Gates (see the ``ScheduleTimeSpec.gate`` docs in const/modbus.py):
    - ``offgrid``: only positively-identified EG4_OFFGRID (SNA) hardware —
      the portal shows the AC First section only on the SNA working-mode
      page (#295). Fails closed when the family is unknown.
    - ``hybrid`` / ``hybrid_or_offgrid``: only positively-identified
      EG4_HYBRID (plus EG4_OFFGRID for Generator charge) hardware — the
      families verified on the FlexBOSS21. Fails closed.
    - ``control`` / ``control_grid_tied``: the family-aware control gate
      (#259/#281); ``control_grid_tied`` additionally suppresses the
      entities on positively-identified EG4_OFFGRID hardware — the forced
      discharge schedule matches the forced discharge number controls
      (PR #220 / issue #197) and the forced charge schedule is
      cloud-rejected on the family (REMOTE_SET_ERROR on a 12000XP v2 plus
      portal absence, issue #295 live report).

    The writeTime families are additionally skipped when the installed
    pylxpweb is too old to provide ``write_time_parameter``.
    """
    if spec.write_via_time_api and not _SUPPORTS_WRITE_TIME:
        return False
    if spec.gate == "offgrid":
        return is_offgrid_family(device_data)
    if spec.gate == "hybrid":
        return is_hybrid_family(device_data)
    if spec.gate == "hybrid_or_offgrid":
        return is_hybrid_family(device_data) or is_offgrid_family(device_data)
    if not is_supported_control_model(device_data):
        return False
    return not (spec.gate == "control_grid_tied" and is_offgrid_family(device_data))


def _create_time_entities(
    hass: HomeAssistant,
    coordinator: EG4DataUpdateCoordinator,
) -> list[EG4ScheduleTimeEntity]:
    """Build schedules applicable to the coordinator's current capabilities."""
    entities: list[EG4ScheduleTimeEntity] = []
    for serial, device_data in (coordinator.data or {}).get("devices", {}).items():
        if device_data.get("type") != "inverter":
            continue

        entities.extend(
            EG4ScheduleTimeEntity(coordinator, serial, spec, window, is_end=is_end)
            for spec in SCHEDULE_TIME_TYPES
            if _schedule_supported(spec, device_data)
            for window in range(1, spec.windows + 1)
            for is_end in (False, True)
        )

        # Forced Charge schedule times were created on EG4_OFFGRID hardware in
        # beta.20/21 before the family gate landed (#295 live report: cloud
        # REMOTE_SET_ERROR + portal absence). One-shot Repairs notice for
        # anyone who had one registered — same machinery as the #307 Battery
        # Backup gate. The suffix probe matches current stable IDs and legacy
        # model-prefixed IDs; every variant ends with {serial}_{key}.
        if is_offgrid_family(device_data):
            flag_offgrid_control_suppression(
                hass,
                serial,
                device_data.get("model", "Unknown"),
                "time",
                tuple(
                    f"{serial.lower()}_forced_charge_{boundary}_time_{window}"
                    for boundary in ("start", "end")
                    for window in (1, 2, 3)
                ),
                issue_key="offgrid_forced_charge_times_removed",
            )

    # Per-port smart port windows (GridBOSS with a local transport only).
    entities.extend(create_port_option_entities(coordinator, "time"))
    return entities


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: EG4ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up and continuously converge EG4 schedule time entities."""
    coordinator = config_entry.runtime_data

    global _logged_missing_write_time
    if not _SUPPORTS_WRITE_TIME and not _logged_missing_write_time:
        _logged_missing_write_time = True
        _LOGGER.info(
            "Installed pylxpweb lacks write_time_parameter; Generator/Off-Grid/"
            "Peak Shaving schedule time entities are not created (upgrade pylxpweb "
            "to enable them)"
        )

    setup_control_entity_discovery(
        hass,
        config_entry,
        coordinator,
        async_add_entities,
        lambda: _create_time_entities(hass, coordinator),
        platform="time",
        migrate_model_prefix=True,
    )


class EG4ScheduleTimeEntity(EG4BaseTime, TimeEntity):
    """One boundary (start or end) of one schedule window.

    Every schedule time entity is created registry-disabled by default
    (explicit product decision) — schedules are an advanced feature users opt
    into. Users who previously enabled a window keep it (the registry persists;
    the default only affects new registrations). The window numbering is
    user-facing (1-N); the firmware/cloud period index is ``window - 1``.
    """

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: EG4DataUpdateCoordinator,
        serial: str,
        spec: ScheduleTimeSpec,
        window: int,
        *,
        is_end: bool,
    ) -> None:
        """Initialize the schedule time entity.

        Args:
            coordinator: The data update coordinator.
            serial: Inverter serial number.
            spec: The schedule type's declarative table entry.
            window: User-facing window number (1-3).
            is_end: False for the window start boundary, True for the end.
        """
        super().__init__(coordinator, serial)
        self._spec = spec
        self._window = window
        self._is_end = is_end

        boundary = "end" if is_end else "start"
        key = f"{spec.key}_{boundary}_time_{window}"
        self._attr_translation_key = key
        self._attr_unique_id = self._stable_control_unique_id(key)
        self._attr_icon = "mdi:clock-end" if is_end else "mdi:clock-start"
        # All schedule time entities are opt-in (registry-disabled by default).
        self._attr_entity_registry_enabled_default = False

        # Packed schedule register plus the cloud hour/minute read params —
        # register arithmetic and naming live in the module-level helper
        # shared with the schedule-state sensors and clear buttons (#563).
        self._register, self._cloud_hour_param, self._cloud_minute_param = (
            schedule_boundary_params(spec, window, is_end=is_end)
        )

        # Composite writeTime param (writeTime families only): the portal's
        # atomic hour+minute boundary write target. The window suffix scheme
        # is shared with schedule_boundary_params via _schedule_window_suffix.
        suffix = _schedule_window_suffix(spec, window)
        self._cloud_time_param = f"{spec.cloud_prefix}_{boundary.upper()}_TIME{suffix}"

    # ── Value read ──────────────────────────────────────────────────

    def _params_are_local_raw(self) -> bool:
        """Whether this serial's parameter cache holds raw register values.

        Thin wrapper over :meth:`EG4DataUpdateCoordinator.params_are_local_raw`
        (the single implementation): a local-raw cache surfaces the raw packed
        schedule registers, while cloud-populated caches hold the separated
        hour/minute values instead.
        """
        return self.coordinator.params_are_local_raw(self.serial)

    def _decode_from_cache(self) -> time | None:
        """Decode the boundary from the parameter cache (ignoring optimistic)."""
        params = self._parameter_data
        if not params:
            return None
        return decode_schedule_boundary(
            self._spec,
            self._window,
            is_end=self._is_end,
            params=params,
            local_raw=self._params_are_local_raw(),
        )

    @property
    def native_value(self) -> time | None:
        """Return the schedule boundary from the parameter cache."""
        if self._optimistic_value is not None:
            return self._optimistic_value
        return self._decode_from_cache()

    @property
    def available(self) -> bool:
        """Unavailable until the schedule parameter has been polled."""
        return super().available and self.native_value is not None

    def _cache_state(self) -> time | None:
        """Return the boundary decoded from the parameter cache.

        The retention hook of :class:`EG4OptimisticEntity`;
        :meth:`_decode_from_cache` already ignores the optimistic value, so
        no masking is needed.
        """
        return self._decode_from_cache()

    # ── Value write ─────────────────────────────────────────────────

    async def async_set_value(self, value: time) -> None:
        """Write the schedule boundary (local packed / cloud named).

        Overnight windows (end earlier than start, e.g. 20:00 → 08:00) are
        firmware-legal, so no cross-validation against the paired boundary
        is performed. Seconds are dropped — the register stores hour/minute.

        Optimistic handling (PR #283 review P1/P2): the optimistic value is
        cleared on write failure (after the cloud path's partial-failure
        convergence re-read the device) and after a successful follow-up
        refresh; when the write succeeded but the refresh failed, it is
        retained — the hardware holds the new time, and falling back to the
        stale cache would look like a silent revert — until fresh parameter
        data arrives or the retention TTL expires (#379,
        :class:`EG4OptimisticEntity`).
        """
        async with schedule_register_locks(
            self.coordinator, self.serial, (self._register,)
        ):
            await self._async_set_value_locked(value)

    async def _async_set_value_locked(self, value: time) -> None:
        """Execute a schedule write with its logical control lock held."""
        boundary_value = time(hour=value.hour, minute=value.minute)
        packed = pack_time(boundary_value.hour, boundary_value.minute)
        _LOGGER.info(
            "Setting %s %s time %d for %s to %s",
            self._spec.key,
            "end" if self._is_end else "start",
            self._window,
            self.serial,
            boundary_value.isoformat(timespec="minutes"),
        )

        pre_write_value = self._begin_retention_window()
        self._optimistic_value = boundary_value
        self.async_write_ha_state()

        write_ok = False
        refresh_ok = False
        try:

            async def _local_write() -> None:
                await self.coordinator.write_register(
                    self._register, packed, serial=self.serial
                )

            # #570 r5 derivation pass: local packed FC06 schedule writes
            # have no off-grid write evidence (the schedule rows are all
            # `portal-correlated` from CLOUD probes), and the clear-schedule
            # button already declares local off-grid schedule writes
            # unsanctioned (#563) — so the entity write shares the
            # fail-closed family routing: off-grid/unresolved go through
            # this schedule's own cloud write path in _async_write_cloud
            # (r10: writeTime families — Generator/Off-Grid/Peak Shaving,
            # which is what an off-grid inverter's Generator Charge
            # schedule uses — take the atomic write_time_parameter call;
            # only the classic families take the per-field hour/minute
            # writes); resolved non-off-grid families keep local-first.
            device_data: dict[str, Any] = (
                (self.coordinator.data or {}).get("devices", {}).get(self.serial, {})
            )
            blocked_reason: str | None = None
            if not is_positively_non_offgrid_family(device_data):
                blocked_reason = (
                    f"Cannot set {self._spec.key} schedule time: local Modbus "
                    f"writes to register {self._register} are not "
                    "hardware-verified on this inverter family (or the family "
                    "could not be positively identified), so this control "
                    "writes through the EG4 cloud API only (issue #558) — add "
                    "cloud credentials to this integration entry to use it"
                )
            await async_write_with_cloud_fallback(
                self.coordinator,
                self.serial,
                f"{self._spec.key} schedule time",
                local_write=_local_write,
                cloud_write=lambda: self._async_write_cloud(boundary_value),
                # #570 r6: when the write lands via the cloud (the blocked
                # off-grid/unresolved route, or a HYBRID fallback), seed the
                # local-raw parameter cache under every alias the decoder
                # reads — otherwise the post-write refresh can re-read the
                # not-yet-propagated packed register, report success, clear
                # the optimistic value, and visibly revert the entity until
                # a later poll.
                # #724: seed BOTH representations of the boundary — the packed
                # int under every alias and the cloud hour/minute strings. The
                # coordinator merges each one only where it cannot carry the
                # wrong meaning (``resolve_parameter_seed``): a cloud string
                # only over a cloud string, and a packed int under a
                # reg-68..71 name (the cloud's window-2 hour/minute) only over
                # a packed int. The rule runs at every merge, so a cloud
                # refill during or after this write cannot turn the seed into
                # window 2's hour, and both representations of this boundary
                # agree for the decoder.
                local_values=self._write_seed_values(boundary_value, packed),
                local_write_blocked_reason=blocked_reason,
            )
            write_ok = True
            if self.coordinator.is_transport_link_down(self.serial):
                # The packed register cannot be re-read on a dead link. Skip
                # the per-device parameter refresh and leave refresh_ok False
                # so the optimistic value is RETAINED — the acknowledged
                # cloud write IS device truth — until fresh parameter data
                # arrives on link recovery. A DELIBERATE skip, so retention
                # is armed at DEBUG rather than reported as a refresh
                # failure; the TTL still bounds it, because a skip cannot
                # tell an unreadable write apart from a NAKed one (#379).
                refresh_ok = False
            else:
                refresh_ok = await self._async_refresh_parameters()
        finally:
            if not write_ok or refresh_ok:
                # Write failed (entity falls back to the parameter cache —
                # re-read device truth on the cloud partial-failure path) or
                # the cache was refreshed with the written value.
                self._end_retention()
            else:
                # Write landed but the refresh failed: retain the optimistic
                # value until fresh parameter data arrives or the TTL expires.
                self._arm_retention(f"{self._spec.key} schedule time", pre_write_value)
            self.async_write_ha_state()

    def _write_seed_values(self, value: time, packed: int) -> dict[str, Any]:
        """Both representations of an acknowledged boundary write (#724)."""
        _register, hour_param, minute_param = schedule_boundary_params(
            self._spec, self._window, is_end=self._is_end
        )
        seeds: dict[str, Any] = dict.fromkeys(
            self._spec.local_param_keys[self._register], packed
        )
        for key, field in ((hour_param, value.hour), (minute_param, value.minute)):
            cloud = f"{field:02d}"
            # Reg 71's local name is also this boundary's cloud minute: one
            # key, the same setting in two formats.
            seeds[key] = DualFormSeed(packed, cloud) if key in seeds else cloud
        return seeds

    async def _async_write_cloud(self, value: time) -> None:
        """Write the schedule boundary via the cloud API.

        Two conventions:

        - writeTime families (Generator/Off-Grid/Peak Shaving): a single
          atomic ``write_time_parameter`` call sets the boundary's hour and
          minute together, so there is no partial-write / mixed-time window
          and no re-read convergence needed.
        - Classic families (AC Charge/First, Forced Charge/Discharge): the
          portal edits a schedule time as one write per field — hour then
          minute (pylxpweb's own cloud schedule helper uses the same
          parameters). The two writes are not atomic: if the minute write
          fails after the hour write succeeded, the device holds a MIXED
          time. In that case the parameters are re-read (best effort) BEFORE
          the error propagates, so the entity converges to what the device
          actually holds instead of hiding the partial write behind the stale
          cached value (PR #283 review P1).
        """
        client = self.coordinator.require_client()
        if self._spec.write_via_time_api:
            # write_time_parameter exists on the pylxpweb release this family is
            # gated on (_SUPPORTS_WRITE_TIME), but not on the older floor the
            # manifest still pins pre-release; typing the endpoint as Any keeps
            # a direct call from failing strict mypy against the installed stub.
            #
            # One atomic call sets both hour and minute (no partial-write /
            # mixed-time window), so no re-read convergence is needed — but
            # pylxpweb raises LuxpowerAPIError / LuxpowerConnectionError on
            # failures that survive its own retries (e.g. a persistent
            # DATAFRAME_TIMEOUT), so surface those as HomeAssistantError the
            # same way the classic branch below does.
            control: Any = client.api.control
            try:
                result = await control.write_time_parameter(
                    self.serial, self._cloud_time_param, value.hour, value.minute
                )
            except Exception as err:
                raise HomeAssistantError(
                    f"Failed to set {self._cloud_time_param} to "
                    f"{value.isoformat(timespec='minutes')} for {self.serial}: {err}"
                ) from err
            if not result.success:
                raise HomeAssistantError(
                    f"Failed to set {self._cloud_time_param} to "
                    f"{value.isoformat(timespec='minutes')} for {self.serial}"
                )
            return
        wrote_any = False
        for param, field in (
            (self._cloud_hour_param, value.hour),
            (self._cloud_minute_param, value.minute),
        ):
            try:
                result = await client.api.control.write_parameter(
                    self.serial, param, str(field)
                )
            except asyncio.CancelledError as err:
                if wrote_any:
                    await self._async_converge_partial_write(param, err)
                raise
            except Exception as err:
                if wrote_any:
                    await self._async_raise_partial_write(param, err)
                raise HomeAssistantError(
                    f"Failed to set {param} to {field} for {self.serial}: {err}"
                ) from err
            if not result.success:
                if wrote_any:
                    await self._async_raise_partial_write(param, None)
                raise HomeAssistantError(
                    f"Failed to set {param} to {field} for {self.serial}"
                )
            wrote_any = True

    async def _async_raise_partial_write(
        self, failed_param: str, err: Exception | None
    ) -> None:
        """Re-read parameters after a partial cloud write, then raise.

        The hour parameter was written but ``failed_param`` was not — the
        device holds a mixed schedule time. A best-effort parameter refresh
        (its own errors suppressed) re-reads the device so the entity shows
        the actual (mixed) state once the optimistic value is dropped by
        the caller's failure path. Skipped while the local transport link
        is down — pylxpweb's _fetch_parameters guard (pylxpweb#206) already
        skips the local read safely on a down link; callers gate to avoid
        a pointless refresh whose cloud-fallback (HYBRID) or clean skip
        (LOCAL) cannot read the just-written register anyway; cloud param
        poll or link recovery converges the entity later.
        """
        await self._async_converge_partial_write(failed_param, err)
        raise HomeAssistantError(
            f"Failed to set {failed_param} for {self.serial}: the schedule "
            "time may be partially applied (hour and minute are written "
            "separately) — device state was re-read"
        ) from err

    async def _async_converge_partial_write(
        self, failed_param: str, err: BaseException | None
    ) -> None:
        """Best-effort re-read after an acknowledged first field write.

        Returning instead of translating the error lets cancellation callers
        preserve ``CancelledError`` after convergence. The logical-control
        lock remains held during cleanup so a later writer cannot race the
        re-read.
        """
        _LOGGER.warning(
            "Cloud schedule write for %s partially applied (%s failed%s); "
            "re-reading device parameters to reflect the actual state",
            self.serial,
            failed_param,
            f": {err}" if err else "",
        )
        if not self.coordinator.is_transport_link_down(self.serial):
            await self._async_refresh_parameters()

    async def _async_refresh_parameters(self) -> bool:
        """Re-read parameters so all schedule entities converge on the write.

        Returns:
            True when the refresh completed; False when it failed. The
            coordinator helper reports failure by returning False (#362 —
            it logs and swallows its own errors, so before #362 a failed
            refresh was indistinguishable from success here and the
            retain-optimistic branch never fired); the try/except is a
            defensive belt against a raise that cannot occur in production.
        """
        try:
            return await self.coordinator.async_refresh_device_parameters(self.serial)
        except Exception as err:
            _LOGGER.error("Failed to refresh parameters after schedule write: %s", err)
            return False
