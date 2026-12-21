"""Observe-only inverter clock discipline (Phase 0 of #728).

The inverter clock lives in holding registers 12-14 in station-local wall
time. pylxpweb's ``pylxpweb.clock`` package classifies a timed read of those
words against Home Assistant's time zone (in sync, stale DST, doubled,
unknown) and runs a pure DST-and-drift policy. This module wires that policy
into the integration in **observe mode only**: it reads, evaluates, records
what the policy *would* do (including a dry run of the pre-send guards) and
persists the policy state. Nothing here writes the clock. The pylxpweb
manager refuses any mode but observe, the port below refuses
``write_words``, and ``pylxpweb.clock.CLOCK_WRITE_SCOPE`` is empty.

Scope (DESIGN v4 §1, §8):

- Entries with a local register path (LOCAL and HYBRID, plus the legacy
  ``modbus`` and ``dongle`` connection types); an HTTP-only entry builds no
  manager.
- Only inverters with a local register path whose family is positively
  identified as one of ``CLOCK_FAMILIES`` are read: ``EG4_HYBRID``, ``LXP``
  and ``EG4_OFFGRID``, the inverter families whose portal parameter dumps
  document H12-H14 as the ``HOLD_TIME`` clock field. A missing or
  ``UNKNOWN`` family is never read (fail closed), and GridBOSS is not an
  inverter scope.
- One manager per standalone inverter and one per parallel group, so a group's
  covered members are always evaluated in the same tick. A group step is never
  executed in this phase; when a member proposes one, the group preflight over
  the **whole** group (an uncovered member fails it) and the step order are
  recorded as a dry run.
- No time zone, no observation: an unresolvable Home Assistant time zone
  suspends every manager instead of evaluating against UTC.

Each tick is one tracked background task. A failure is contained here and
never fails a poll. Every read is timestamped inside the endpoint bus's
``poll_transaction()``: a poll-class turn (no write priority, poll deadline
renewals) whose nested read is reentrant, so time spent queueing behind other
operations does not inflate the measured round trip.

Known transient of the later trim phase (DESIGN v4 L6; nothing in Phase 0
trims): before the very first trim on a heavily drifted parallel pair (a
3-5 min offset), a transient failure on one member could briefly leave a split
of more than 180 s (``group_day_alignment.MAX_HOLD``) until that member
retries on the next trim tick. After the initial alignment the steady-state
split between members stays below the trim threshold T.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
import logging
import time
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from pylxpweb.clock import (
    HOLD_CLOCK_COUNT,
    HOLD_CLOCK_START,
    ClockDisciplineConfig,
    ClockDisciplineManager,
    ClockReading,
    ClockUnavailable,
    ClockWriteNotPermitted,
    DeviceClockState,
    MemberPreflight,
    MemberReport,
    RawClockRead,
    TickReport,
    TransportKind,
    WriteRequest,
    fit_drift,
    plan_group_dst_step,
    preflight_group_dst_step,
    projected_writes_per_year,
    write_capability,
)
from pylxpweb.clock.model import Bucket
from pylxpweb.exceptions import LuxpowerError

from .const import (
    DOMAIN,
    INVERTER_FAMILY_EG4_HYBRID,
    INVERTER_FAMILY_EG4_OFFGRID,
    INVERTER_FAMILY_LXP,
)
from .const.config_keys import (
    CONNECTION_TYPE_DONGLE,
    CONNECTION_TYPE_HYBRID,
    CONNECTION_TYPE_LOCAL,
    CONNECTION_TYPE_MODBUS,
)
from .endpoint_bus import EndpointBusCapability, control_admission

if TYPE_CHECKING:
    from .coordinator import EG4DataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

CLOCK_STORAGE_VERSION = 1
CLOCK_STORAGE_KEY = f"{DOMAIN}_clock"

#: Connection types with a local register path. HTTP builds no manager.
CLOCK_CONNECTION_TYPES = frozenset(
    {
        CONNECTION_TYPE_LOCAL,
        CONNECTION_TYPE_HYBRID,
        CONNECTION_TYPE_MODBUS,
        CONNECTION_TYPE_DONGLE,
    }
)

#: Inverter families the observer reads (#728). Each has portal parameter
#: dumps naming holding registers 12-14 (start 12, count 3) as ``HOLD_TIME``,
#: the inverter's local date and time: pylxpweb v0.10.0b23
#: (``9a760c5:docs/inverters/``) has them for EG4_HYBRID (device type codes
#: 2092 and 10284), LXP (12 and 44) and EG4_OFFGRID (54). A family not listed
#: here, including a missing or ``UNKNOWN`` one, is never read. Reading is
#: observe-only: nothing in this module writes the clock.
CLOCK_FAMILIES = frozenset(
    {
        INVERTER_FAMILY_EG4_HYBRID,
        INVERTER_FAMILY_LXP,
        INVERTER_FAMILY_EG4_OFFGRID,
    }
)

#: Retry delay after a tick that could not run (no data yet, or a fault).
RETRY_DELAY = timedelta(minutes=15)
#: Shortest gap between two ticks, whatever the manager asks for.
MIN_TICK_GAP = timedelta(seconds=60)
#: A reading older than this no longer backs the offset sensor.
READING_MAX_AGE = timedelta(hours=3)
#: Suspension reason when Home Assistant's time zone cannot be resolved.
SUSPENDED_NO_TIME_ZONE = "time_zone_unavailable"

_TRANSPORT_KINDS = {
    "modbus_tcp": TransportKind.MODBUS_TCP,
    "modbus_serial": TransportKind.SERIAL,
    "wifi_dongle": TransportKind.DONGLE,
}


def _utc_now() -> datetime:
    return dt_util.utcnow()


class EndpointBusClockPort:
    """``pylxpweb.clock.ClockPort`` over the integration's endpoint bus.

    The capability is resolved per read, so a reconnect or a reconfigure that
    replaces it is picked up without rebuilding the manager. ``read_words``
    holds a poll-class turn only around its one timed read. ``transaction()``
    and ``readback_admission()`` follow DESIGN v4 §5.5 for the later write
    phase (read, guards and write in one transaction; the admission wraps only
    the single post-write readback); Phase 0 never writes, so neither runs.
    """

    def __init__(
        self,
        resolve: Callable[[], EndpointBusCapability | None],
        *,
        wall: Callable[[], datetime] = _utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        """Wrap a resolver that returns the validated capability or None."""
        self._resolve = resolve
        self._wall = wall
        self._monotonic = monotonic

    def _capability(self) -> EndpointBusCapability:
        capability = self._resolve()
        if capability is None:
            raise ClockUnavailable("no owner-issued local capability")
        return capability

    @property
    def transport_kind(self) -> TransportKind:
        """The local transport class (sets the trim floor)."""
        try:
            capability = self._resolve()
            if capability is None:
                return TransportKind.UNKNOWN
            kind = str(capability.transport_type)
        except Exception:  # noqa: BLE001 - a closed capability has no type
            return TransportKind.UNKNOWN
        return _TRANSPORT_KINDS.get(kind, TransportKind.UNKNOWN)

    async def read_words(self) -> RawClockRead:
        """Read H12-H14 in one request, timed inside a poll-class bus turn.

        Raises:
            ClockUnavailable: No capability, not connected, the bus refused
                or closed the operation, or the reply lacks a clock register.
            LuxpowerError: The transport reported a read error.
        """
        try:
            capability: EndpointBusCapability = self._capability()
            if not capability.is_connected:
                # The poll owns reconnects; a clock read never starts one.
                raise ClockUnavailable("local transport not connected")
            async with capability.poll_transaction():
                # Re-checked inside the turn: the link may have dropped while
                # this read queued, and a read on a dropped dongle would start
                # a reconnect (with backoff) inside the held turn.
                if not capability.is_connected:
                    raise ClockUnavailable("local transport not connected")
                sent_utc = self._wall()
                sent_mono = self._monotonic()
                values = await capability.read_parameters(
                    HOLD_CLOCK_START, HOLD_CLOCK_COUNT
                )
                received_mono = self._monotonic()
                received_utc = self._wall()
        except (LuxpowerError, OSError, TimeoutError):
            raise
        except Exception as err:  # noqa: BLE001 - bus admission/closed errors
            raise ClockUnavailable(
                f"bus refused the read ({type(err).__name__})"
            ) from err
        try:
            words = (
                int(values[HOLD_CLOCK_START]),
                int(values[HOLD_CLOCK_START + 1]),
                int(values[HOLD_CLOCK_START + 2]),
            )
        except (KeyError, TypeError, ValueError) as err:
            raise ClockUnavailable("clock registers missing from response") from err
        return RawClockRead(
            words=words,
            sent_utc=sent_utc,
            received_utc=received_utc,
            sent_mono=sent_mono,
            received_mono=received_mono,
        )

    async def write_words(self, words: tuple[int, int, int]) -> None:  # noqa: ARG002
        """Refuse: Phase 0 never writes the clock.

        Raises:
            ClockWriteNotPermitted: Always.
        """
        raise ClockWriteNotPermitted("inverter clock writes are not enabled (#728)")

    def transaction(self) -> AbstractAsyncContextManager[None]:
        """The capability's indivisible transaction (read, guards, write)."""
        context: AbstractAsyncContextManager[None] = self._capability().transaction()
        return context

    def readback_admission(self) -> AbstractAsyncContextManager[None]:
        """Admit the single post-write readback with the write class (#738)."""
        return _admitted()


@asynccontextmanager
async def _admitted() -> AsyncIterator[None]:
    with control_admission():
        yield


@dataclass(frozen=True, slots=True)
class ClockScope:
    """One manager's scope: a standalone inverter or a parallel group.

    ``members`` are the covered serials the manager reads. For a group,
    ``group_members`` is the whole group as discovery reports it and
    ``primary`` its first device, so the group dry run is never computed over
    a partial group.
    """

    key: str
    kind: str
    members: tuple[str, ...]
    primary: str | None = None
    group_members: tuple[str, ...] = ()


def _clock_family(device: Mapping[str, Any]) -> bool:
    """True when the device's family is positively one of CLOCK_FAMILIES."""
    features = device.get("features")
    if not isinstance(features, Mapping):
        return False
    family = features.get("inverter_family")
    return isinstance(family, str) and family in CLOCK_FAMILIES


def clock_scopes(
    devices: Mapping[str, Any], eligible: Callable[[str], bool]
) -> list[ClockScope]:
    """Derive the managers' scopes from coordinator data.

    A parallel group with at least one covered member is one scope that keeps
    the whole member list and the reported primary; every other covered
    inverter is its own scope. ``eligible`` decides the per-serial local
    register path; the family gate is applied here.
    """

    def covered(serial: str) -> bool:
        device = devices.get(serial)
        return (
            isinstance(device, Mapping)
            and device.get("type") == "inverter"
            and _clock_family(device)
            and eligible(serial)
        )

    scopes: list[ClockScope] = []
    grouped: set[str] = set()
    for key in sorted(devices):
        device = devices[key]
        if not isinstance(device, Mapping) or device.get("type") != "parallel_group":
            continue
        raw_members = tuple(
            sorted({str(s) for s in device.get("member_serials") or [] if s})
        )
        grouped.update(raw_members)
        members = tuple(s for s in raw_members if covered(s))
        if not members:
            continue
        primary = str(device.get("first_device_serial") or "")
        scopes.append(
            ClockScope(
                key=key,
                kind="parallel_group",
                members=members,
                primary=primary if primary in raw_members else raw_members[0],
                group_members=raw_members,
            )
        )
    for serial in sorted(devices):
        if serial in grouped or not covered(serial):
            continue
        scopes.append(ClockScope(key=serial, kind="inverter", members=(serial,)))
    return scopes


def _naive_iso(value: datetime | None) -> str | None:
    """A naive inverter wall time as text (it never carries an identifier)."""
    return None if value is None else value.isoformat()


def _seconds(value: timedelta | None) -> float | None:
    return None if value is None else round(value.total_seconds(), 3)


class ClockObserver:
    """Owns the observe-mode managers, their Store and their tick task."""

    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: EG4DataUpdateCoordinator,
        entry_id: str,
        *,
        wall: Callable[[], datetime] = _utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create the observer; nothing runs until ``maybe_schedule``."""
        self._hass = hass
        self._coordinator = coordinator
        self._wall = wall
        self._monotonic = monotonic
        self._config = ClockDisciplineConfig()
        self._max_gap = max(self._config.tick_idle, self._config.tick_active)
        self._store = Store[dict[str, Any]](
            hass, CLOCK_STORAGE_VERSION, f"{CLOCK_STORAGE_KEY}_{entry_id}"
        )
        self._loaded = False
        # None: first install (no Store yet). A dict: persisted member states,
        # including members whose manager is gone (kept until they return).
        self._persisted: dict[str, Any] | None = None
        # The Store was unreadable: for this observer's lifetime, a member with
        # no live or persisted state restores as state loss, not a fresh start.
        self._store_lost = False
        self._tz: tzinfo | None = None
        self._tz_key: str | None = None
        self._suspended: str | None = None
        self._scopes: tuple[ClockScope, ...] = ()
        self._managers: dict[str, ClockDisciplineManager] = {}
        self._reports: dict[str, TickReport] = {}
        # Last member report with a reading, so one failed read does not
        # withdraw a reading that is still fresh.
        self._last_good: dict[str, MemberReport] = {}
        self._group_dry_runs: dict[str, dict[str, Any]] = {}
        self._errors: dict[str, str] = {}
        # A cloud DST flip seen while no manager existed yet (first refresh).
        self._pending_flip: datetime | None = None
        self._dirty = False
        # None sentinel: never ticked, so the first eligible poll ticks.
        self._next_due_mono: float | None = None
        self._task: asyncio.Task[None] | None = None
        self._ticks = 0
        self._listeners: list[Callable[[], None]] = []

    # ------------------------------------------------------------------
    # Scheduling
    # ------------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        """Whether this entry has a local register path at all."""
        return self._coordinator.connection_type in CLOCK_CONNECTION_TYPES

    def maybe_schedule(self) -> None:
        """Start one tracked tick task when one is due. Never raises."""
        try:
            self._maybe_schedule()
        except Exception:  # noqa: BLE001 - must never fail a poll
            _LOGGER.debug("Clock observer scheduling failed", exc_info=True)

    def _maybe_schedule(self) -> None:
        coordinator = self._coordinator
        if not self.enabled or coordinator._background_scheduling_stopped:
            return
        if self._task is not None and not self._task.done():
            return
        now = self._monotonic()
        if self._next_due_mono is not None and now < self._next_due_mono:
            return
        task = self._hass.async_create_task(
            self._async_tick(), name=f"{DOMAIN} inverter clock observe"
        )
        self._task = task
        coordinator._background_tasks.add(task)
        task.add_done_callback(coordinator._remove_task_from_set)
        task.add_done_callback(coordinator._log_task_exception)

    def _defer(self, delay: timedelta) -> None:
        self._next_due_mono = self._monotonic() + delay.total_seconds()

    async def _async_tick(self) -> None:
        try:
            await self._tick_once()
        except Exception:  # noqa: BLE001 - contained: never breaks a poll
            _LOGGER.warning("Inverter clock observation failed", exc_info=True)
            self._defer(RETRY_DELAY)
        self._notify()

    async def _tick_once(self) -> None:
        if not self._loaded:
            await self._async_load()
        tz = self._time_zone()
        self._suspended = None if tz is not None else SUSPENDED_NO_TIME_ZONE
        data = self._coordinator.data or {}
        devices = data.get("devices") or {}
        scopes = clock_scopes(devices, self._eligible) if tz is not None else []
        self._sync_managers(scopes, tz)
        if not self._managers:
            self._defer(RETRY_DELAY)
            if self._dirty:
                await self._async_save()
            return
        due: list[datetime] = []
        for key, manager in list(self._managers.items()):
            try:
                report = await manager.tick()
            except Exception as err:  # noqa: BLE001 - one scope never blocks the rest
                self._errors[key] = type(err).__name__
                _LOGGER.debug("Clock tick failed for %s", key, exc_info=True)
                continue
            self._errors.pop(key, None)
            self._reports[key] = report
            if report.state_changed:
                # Marked at once, so a tick cancelled before its save still
                # leaves the shutdown save something to persist.
                self._dirty = True
            for member in report.members:
                # Only a reading the policy accepted (classified, with an
                # offset): an RTT- or host-rejected read keeps the last good one.
                if member.reading is not None and member.offset is not None:
                    self._last_good[member.serial] = member
            due.append(report.next_tick_due)
            self._record_group_dry_run(key, manager, report)
        self._ticks += 1
        wall = self._wall()
        gap = min((d - wall for d in due), default=RETRY_DELAY)
        # Clamped both ways: a host wall step between the manager's read and
        # this subtraction must not stall observation for the size of the step.
        self._defer(min(max(gap, MIN_TICK_GAP), self._max_gap))
        if self._dirty:
            await self._async_save()

    def _time_zone(self) -> tzinfo | None:
        name = self._hass.config.time_zone
        if not isinstance(name, str) or not name:
            return None
        return dt_util.get_time_zone(name)

    def _eligible(self, serial: str) -> bool:
        # Config-based and stable from setup; the capability itself is
        # resolved (and validated) per read.
        return self._coordinator.has_local_register_path(serial) is True

    # ------------------------------------------------------------------
    # Listeners (the offset sensor)
    # ------------------------------------------------------------------

    def async_add_listener(self, update: Callable[[], None]) -> Callable[[], None]:
        """Call ``update`` after every tick; returns the remover."""
        self._listeners.append(update)

        def remove() -> None:
            if update in self._listeners:
                self._listeners.remove(update)

        return remove

    def _notify(self) -> None:
        for update in list(self._listeners):
            try:
                update()
            except Exception:  # noqa: BLE001 - a listener never breaks a tick
                _LOGGER.debug("Clock observer listener failed", exc_info=True)

    # ------------------------------------------------------------------
    # Managers and persistence
    # ------------------------------------------------------------------

    def _resolver(self, serial: str) -> Callable[[], EndpointBusCapability | None]:
        coordinator = self._coordinator

        def resolve() -> EndpointBusCapability | None:
            candidate = coordinator.get_local_transport(serial)
            if candidate is None:
                return None
            return coordinator._endpoint_bus_registry.validate_capability(
                candidate,
                serial=serial,
                expected_config=coordinator._expected_bus_config(serial),
            )

        return resolve

    def _member_states(self) -> dict[str, DeviceClockState]:
        states: dict[str, DeviceClockState] = {}
        for manager in self._managers.values():
            states.update(manager.states)
        return states

    def _sync_managers(self, scopes: list[ClockScope], tz: tzinfo | None) -> None:
        tz_key = str(tz) if tz is not None else None
        if tuple(scopes) == self._scopes and tz_key == self._tz_key:
            return
        # Every live state is kept (in memory, and persisted by the next save)
        # before any manager is dropped, so a member that leaves and returns,
        # or a time zone change, resumes from its state rather than losing it.
        live = self._member_states()
        if live:
            members = dict((self._persisted or {}).get("members") or {})
            members.update({serial: st.to_dict() for serial, st in live.items()})
            self._persisted = {"members": members}
            self._dirty = True
        persisted = (self._persisted or {}).get("members") or {}
        previous = {scope.key: scope for scope in self._scopes}
        now = self._wall()
        hybrid = self._coordinator.connection_type == CONNECTION_TYPE_HYBRID
        managers: dict[str, ClockDisciplineManager] = {}
        built: list[ClockDisciplineManager] = []
        # Scopes (and their members) whose manager is new: their cached
        # reports, readings and dry runs came from another zone or membership.
        rebuilt: set[str] = set()
        rebuilt_members: set[str] = set()
        for scope in scopes:
            kept = self._managers.get(scope.key)
            if (
                kept is not None
                and previous.get(scope.key) == scope
                and tz_key == self._tz_key
            ):
                # Unchanged scope and zone: keep the manager (host trust too).
                managers[scope.key] = kept
                continue
            assert tz is not None  # scopes is empty without a time zone
            ports = {
                serial: EndpointBusClockPort(
                    self._resolver(serial), wall=self._wall, monotonic=self._monotonic
                )
                for serial in scope.members
            }
            manager = ClockDisciplineManager(
                tz,
                ports,
                config=self._config,
                hybrid=hybrid,
                wall=self._wall,
                monotonic=self._monotonic,
            )
            blob: dict[str, Any] = {}
            for serial in scope.members:
                if serial in persisted:
                    blob[serial] = persisted[serial]
                elif self._store_lost:
                    blob[serial] = None  # restores as state loss
                else:
                    # Seen for the first time: a fresh start, not a loss.
                    blob[serial] = DeviceClockState.initial(now).to_dict()
            manager.restore_state(blob)
            managers[scope.key] = manager
            built.append(manager)
            rebuilt.add(scope.key)
            rebuilt_members.update(scope.members)
        if self._pending_flip is not None and built:
            for manager in built:
                manager.note_cloud_dst_flip(self._pending_flip)
            self._pending_flip = None
        self._managers = managers
        self._scopes = tuple(scopes)
        self._tz = tz
        self._tz_key = tz_key
        kept_keys = set(managers) - rebuilt
        current = {serial for scope in scopes for serial in scope.members}
        self._reports = {k: v for k, v in self._reports.items() if k in kept_keys}
        self._last_good = {
            k: v
            for k, v in self._last_good.items()
            if k in current and k not in rebuilt_members
        }
        self._group_dry_runs = {
            k: v for k, v in self._group_dry_runs.items() if k in kept_keys
        }
        self._errors = {k: v for k, v in self._errors.items() if k in kept_keys}
        if built:
            self._dirty = True

    async def _async_load(self) -> None:
        try:
            stored = await self._store.async_load()
        except Exception:  # noqa: BLE001 - an unreadable Store is state loss
            _LOGGER.warning(
                "Inverter clock state could not be read; restarting as state loss",
                exc_info=True,
            )
            self._store_lost = True
            stored = None
        if stored is not None and (
            not isinstance(stored, dict) or not isinstance(stored.get("members"), dict)
        ):
            self._store_lost = True
            stored = None
        self._persisted = stored
        self._loaded = True

    async def _async_save(self) -> None:
        members = {
            serial: state.to_dict() for serial, state in self._member_states().items()
        }
        persisted = dict((self._persisted or {}).get("members") or {})
        persisted.update(members)
        self._persisted = {"members": persisted}
        await self._store.async_save(self._persisted)
        # Cleared only after a successful write: a failed save is retried on
        # the next tick and at shutdown.
        self._dirty = False

    # ------------------------------------------------------------------
    # Hints and views
    # ------------------------------------------------------------------

    def note_cloud_dst_flip(self, at_utc: datetime | None = None) -> None:
        """Record a real change of the cloud DST flag (HYBRID hint, §6).

        A flip seen before any manager exists (HYBRID's first refresh runs the
        DST sync before the first tick) is held for the managers built next.
        """
        at = at_utc or self._wall()
        if not self._managers:
            self._pending_flip = at
            return
        for manager in self._managers.values():
            manager.note_cloud_dst_flip(at)
        self._dirty = True

    def _record_group_dry_run(
        self, key: str, manager: ClockDisciplineManager, report: TickReport
    ) -> None:
        scope = next((s for s in self._scopes if s.key == key), None)
        if scope is None or scope.kind != "parallel_group" or self._tz is None:
            return
        proposals = [
            m
            for m in report.members
            if isinstance(m.decision, WriteRequest) and m.decision.kind.is_dst
        ]
        if not proposals:
            self._group_dry_runs.pop(key, None)
            return
        states = manager.states
        devices = (self._coordinator.data or {}).get("devices") or {}
        by_serial = {m.serial: m for m in report.members}
        preflight_members: dict[str, MemberPreflight] = {}
        # The whole group: a member this observer does not read is unhealthy
        # and out of scope, so the preflight can never pass on a partial group.
        for serial in scope.group_members or scope.members:
            member = by_serial.get(serial)
            state = states.get(serial)
            device = devices.get(serial) or {}
            features = device.get("features") or {}
            firmware = device.get("firmware_version") or (
                device.get("sensors") or {}
            ).get("firmware_version")
            capability = (
                write_capability(
                    features.get("inverter_family"),
                    str(firmware) if firmware else None,
                )
                if serial in scope.members
                else None
            )
            epoch = state.epoch if state is not None else None
            preflight_members[serial] = MemberPreflight(
                bucket=member.bucket if member is not None else None,
                step=epoch.step if epoch is not None else None,
                healthy=member is not None and member.reading is not None,
                in_scope=capability is not None and capability.dst_step,
            )
        preflight = preflight_group_dst_step(preflight_members)
        transition = next(
            (s.epoch.transition_utc for s in states.values() if s.epoch is not None),
            None,
        )
        group = scope.group_members or scope.members
        plan = (
            plan_group_dst_step(
                group,
                scope.primary or group[0],
                transition,
                now_utc=report.at,
                tz=self._tz,
            )
            if transition is not None
            else None
        )
        self._group_dry_runs[key] = {
            "at": report.at,
            "proposed_by": sorted(m.serial for m in proposals),
            "preflight": {
                "ok": preflight.ok,
                "reason": preflight.reason,
                "members": list(preflight.members),
            },
            "would_order": list(plan.order) if plan is not None else None,
            "started_on": plan.started_on.isoformat() if plan is not None else None,
        }

    def _manager_for(self, serial: str) -> ClockDisciplineManager | None:
        for scope in self._scopes:
            if serial in scope.members:
                return self._managers.get(scope.key)
        return None

    def _fresh_member(self, serial: str) -> MemberReport | None:
        member = self._last_good.get(serial)
        if member is None or member.reading is None or member.offset is None:
            return None
        if self._manager_for(serial) is None:
            return None
        # Monotonic age: a host wall step can neither freeze nor revive it.
        age = self._monotonic() - member.reading.mono_mid
        if age < 0 or age > READING_MAX_AGE.total_seconds():
            return None
        return member

    def member_view(self, serial: str) -> dict[str, Any] | None:
        """The latest fresh reading for one inverter, for the offset sensor."""
        member = self._fresh_member(serial)
        if member is None or member.reading is None:
            return None
        manager = self._manager_for(serial)
        state = manager.states.get(serial) if manager is not None else None
        return self._view(member.bucket, member.offset, member.reading, state)

    def seconds_until_stale(self, serial: str) -> float | None:
        """Seconds until the sensor's reading expires, or None if none."""
        member = self._fresh_member(serial)
        if member is None or member.reading is None:
            return None
        age = self._monotonic() - member.reading.mono_mid
        return max(READING_MAX_AGE.total_seconds() - age, 0.0)

    def _view(
        self,
        bucket: Bucket | None,
        offset: timedelta | None,
        reading: ClockReading,
        state: DeviceClockState | None,
    ) -> dict[str, Any]:
        fit = fit_drift(state.drift_samples) if state is not None else None
        threshold = self._config.trim_threshold
        projected = (
            round(projected_writes_per_year(fit.seconds_per_day, threshold), 1)
            if fit is not None
            else None
        )
        return {
            "offset_s": _seconds(offset),
            "bucket": bucket.value if bucket is not None else None,
            "rtt_s": round(reading.rtt_s, 3),
            "read_at": reading.utc_mid,
            "phase": state.phase.value if state is not None else None,
            "drift_s_per_day": round(fit.seconds_per_day, 3)
            if fit is not None
            else None,
            "projected_trims_per_year": projected,
            "projection_threshold_s": threshold.total_seconds(),
        }

    def diagnostics(
        self,
        alias: Callable[[str], str | None],
        clean_text: Callable[[str], str],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Return the section and the raw readings, both already redacted.

        Every serial is replaced here: member, scope and dry-run serials by
        ``alias`` (an unaliased serial gets a unique ``unaliased_<n>`` name, so
        two can never collide), and free text by ``clean_text``. Everything
        else is identifier-free by construction (states, enums, numbers and
        timestamps), so the section is NOT passed through the shared substring
        aliasing: a numeric plant id such as ``2027`` would otherwise rewrite
        the year inside timestamps. Aware datetimes stay datetimes for the
        caller's JSON pass. The raw words and the naive inverter wall time are
        returned separately (DESIGN v4 §8).
        """
        fallback: dict[str, str] = {}

        def name(serial: str) -> str:
            aliased = alias(serial)
            if aliased:
                return aliased
            return fallback.setdefault(serial, f"unaliased_{len(fallback) + 1}")

        def text(value: str | None) -> str | None:
            return None if value is None else clean_text(value)

        section: dict[str, Any] = {
            "mode": "observe",
            "enabled": self.enabled,
            "suspended": self._suspended,
            "writes": "never (Phase 0)",
            "ticks": self._ticks,
            "store_loaded": self._loaded,
            "store_lost": self._store_lost,
            "time_zone": self._tz_key,
            "next_tick_in_s": (
                round(self._next_due_mono - self._monotonic(), 1)
                if self._next_due_mono is not None
                else None
            ),
            "scopes": [],
        }
        raw: dict[str, Any] = {}
        for scope in self._scopes:
            manager = self._managers.get(scope.key)
            report = self._reports.get(scope.key)
            states = manager.states if manager is not None else {}
            by_serial = {m.serial: m for m in (report.members if report else ())}
            members: dict[str, Any] = {}
            for serial in scope.members:
                state = states.get(serial)
                member = by_serial.get(serial)
                entry: dict[str, Any] = {
                    "state": state.to_dict() if state is not None else None,
                }
                if member is not None:
                    entry["decision"] = text(repr(member.decision))
                    entry["events"] = [
                        {"kind": e.kind, "at": e.at, "detail": text(e.detail)}
                        for e in member.events
                    ]
                    entry["issue_signals"] = [s.value for s in member.issue_signals]
                    entry["read_error"] = text(member.read_error)
                    entry["dry_run"] = (
                        None
                        if member.dry_run is None
                        else {
                            "ok": member.dry_run.ok,
                            "reason": text(member.dry_run.reason),
                            "target_wall": _naive_iso(member.dry_run.target_wall),
                        }
                    )
                good = self._last_good.get(serial)
                if good is not None and good.reading is not None:
                    entry["reading"] = self._view(
                        good.bucket, good.offset, good.reading, state
                    )
                    raw[name(serial)] = {
                        "words": list(good.reading.words),
                        "inverter_wall": _naive_iso(good.reading.inverter_wall),
                    }
                members[name(serial)] = entry
            dry_run = self._group_dry_runs.get(scope.key)
            section["scopes"].append(
                {
                    "kind": scope.kind,
                    "scope": name(scope.key),
                    "members": members,
                    "group_members": [name(s) for s in scope.group_members],
                    "primary": name(scope.primary) if scope.primary else None,
                    "host_trusted": report.host_trusted if report else None,
                    "tick_at": report.at if report else None,
                    "next_tick_due": report.next_tick_due if report else None,
                    "error": self._errors.get(scope.key),
                    "group_dry_run": (
                        None
                        if dry_run is None
                        else {
                            **dry_run,
                            "proposed_by": [name(s) for s in dry_run["proposed_by"]],
                            "preflight": {
                                **dry_run["preflight"],
                                "members": [
                                    name(s) for s in dry_run["preflight"]["members"]
                                ],
                            },
                            "would_order": (
                                None
                                if dry_run["would_order"] is None
                                else [name(s) for s in dry_run["would_order"]]
                            ),
                        }
                    ),
                }
            )
        return section, raw

    async def async_shutdown(self) -> None:
        """Persist pending state; the coordinator cancels the tick task."""
        if self._loaded and self._dirty and (self._managers or self._persisted):
            try:
                await self._async_save()
            except Exception:  # noqa: BLE001 - teardown must not fail on storage
                _LOGGER.debug(
                    "Inverter clock state not saved at shutdown", exc_info=True
                )


async def async_remove_clock_store(hass: HomeAssistant, entry_id: str) -> None:
    """Delete the entry's clock Store (entry removal)."""
    await Store[dict[str, Any]](
        hass, CLOCK_STORAGE_VERSION, f"{CLOCK_STORAGE_KEY}_{entry_id}"
    ).async_remove()
