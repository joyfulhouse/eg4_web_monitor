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

- Only LOCAL and HYBRID entries; an HTTP-only entry builds no manager.
- Only inverters positively identified as ``EG4_HYBRID`` with a local
  register path. GridBOSS, ``EG4_OFFGRID`` and LXP wait for their own
  evidence.
- One manager per standalone inverter and one per parallel group, so a group's
  members are always evaluated in the same tick. A group step is never
  executed in this phase; when a member proposes one, the group preflight and
  the step order are recorded as a dry run.

Each tick is one tracked background task. A failure is contained here and
never fails a poll. Every read is timestamped inside the endpoint bus's
``transaction()``, so time spent queueing behind polls does not inflate the
measured round trip.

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
from datetime import UTC, datetime, timedelta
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

from .const import DOMAIN
from .const.config_keys import (
    CONNECTION_TYPE_DONGLE,
    CONNECTION_TYPE_HYBRID,
    CONNECTION_TYPE_LOCAL,
    CONNECTION_TYPE_MODBUS,
)
from .endpoint_bus import EndpointBusCapability, control_admission
from .utils import is_hybrid_family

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

#: Retry delay after a tick that could not run (no data yet, or a fault).
RETRY_DELAY = timedelta(minutes=15)
#: Shortest gap between two ticks, whatever the manager asks for.
MIN_TICK_GAP = timedelta(seconds=60)
#: A reading older than this no longer backs the offset sensor.
READING_MAX_AGE = timedelta(hours=3)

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
    replaces it is picked up without rebuilding the manager. ``transaction()``
    and ``readback_admission()`` follow DESIGN v4 §5.5: the transaction covers
    only read, guards and write, and the admission wraps only the single
    post-write readback. Phase 0 never writes, so only ``read_words`` runs.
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
        capability = self._resolve()
        if capability is None:
            return TransportKind.UNKNOWN
        try:
            kind = str(capability.transport_type)
        except Exception:  # noqa: BLE001 - a closed capability has no type
            return TransportKind.UNKNOWN
        return _TRANSPORT_KINDS.get(kind, TransportKind.UNKNOWN)

    async def read_words(self) -> RawClockRead:
        """Read H12-H14 in one request, timed inside the bus transaction.

        Raises:
            ClockUnavailable: No capability, not connected, the bus refused
                the operation, or the reply lacks a clock register.
            LuxpowerError: The transport reported a read error.
        """
        capability: EndpointBusCapability = self._capability()
        if not capability.is_connected:
            # The poll owns reconnects; a clock read never starts one.
            raise ClockUnavailable("local transport not connected")
        try:
            async with capability.transaction():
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
    """One manager's members: a standalone inverter or a parallel group."""

    key: str
    kind: str
    members: tuple[str, ...]
    primary: str | None = None


def clock_scopes(
    devices: Mapping[str, Any], eligible: Callable[[str], bool]
) -> list[ClockScope]:
    """Derive the managers' scopes from coordinator data.

    A parallel group with at least one eligible member is one scope; every
    other eligible inverter is its own scope. ``eligible`` decides the
    per-serial local register path; the family gate is applied here.
    """

    def covered(serial: str) -> bool:
        device = devices.get(serial)
        return (
            isinstance(device, Mapping)
            and device.get("type") == "inverter"
            and is_hybrid_family(dict(device))
            and eligible(serial)
        )

    scopes: list[ClockScope] = []
    grouped: set[str] = set()
    for key in sorted(devices):
        device = devices[key]
        if not isinstance(device, Mapping) or device.get("type") != "parallel_group":
            continue
        raw_members = device.get("member_serials") or []
        members = tuple(sorted(str(s) for s in raw_members if s and covered(str(s))))
        grouped.update(str(s) for s in raw_members if s)
        if not members:
            continue
        primary = str(device.get("first_device_serial") or "")
        scopes.append(
            ClockScope(
                key=key,
                kind="parallel_group",
                members=members,
                primary=primary if primary in members else members[0],
            )
        )
    for serial in sorted(devices):
        if serial in grouped or not covered(serial):
            continue
        scopes.append(ClockScope(key=serial, kind="inverter", members=(serial,)))
    return scopes


def _iso(value: datetime | None) -> str | None:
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
        self._store = Store[dict[str, Any]](
            hass, CLOCK_STORAGE_VERSION, f"{CLOCK_STORAGE_KEY}_{entry_id}"
        )
        self._loaded = False
        # None: first install (no Store yet). A dict: persisted member states.
        # _store_lost: the Store was unreadable, so the next manager build
        # restores every member as state loss.
        self._persisted: dict[str, Any] | None = None
        self._store_lost = False
        self._scopes: tuple[ClockScope, ...] = ()
        self._managers: dict[str, ClockDisciplineManager] = {}
        self._reports: dict[str, TickReport] = {}
        self._group_dry_runs: dict[str, dict[str, Any]] = {}
        self._errors: dict[str, str] = {}
        self._dirty = False
        # None sentinel: never ticked, so the first eligible poll ticks.
        self._next_due_mono: float | None = None
        self._task: asyncio.Task[None] | None = None
        self._ticks = 0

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

    async def _tick_once(self) -> None:
        if not self._loaded:
            await self._async_load()
        data = self._coordinator.data or {}
        devices = data.get("devices") or {}
        self._sync_managers(clock_scopes(devices, self._eligible))
        if not self._managers:
            self._defer(RETRY_DELAY)
            return
        changed = self._dirty
        due: list[datetime] = []
        for key, manager in self._managers.items():
            try:
                report = await manager.tick()
            except Exception as err:  # noqa: BLE001 - one scope never blocks the rest
                self._errors[key] = type(err).__name__
                _LOGGER.debug("Clock tick failed for %s", key, exc_info=True)
                continue
            self._errors.pop(key, None)
            self._reports[key] = report
            changed = changed or report.state_changed
            due.append(report.next_tick_due)
            self._record_group_dry_run(key, manager, report)
        self._ticks += 1
        wall = self._wall()
        gap = min((d - wall for d in due), default=RETRY_DELAY)
        self._defer(max(gap, MIN_TICK_GAP))
        if changed:
            await self._async_save()

    def _eligible(self, serial: str) -> bool:
        # Config-based and stable from setup; the capability itself is
        # resolved (and validated) per read.
        return self._coordinator.has_local_register_path(serial) is True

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

    def _sync_managers(self, scopes: list[ClockScope]) -> None:
        if tuple(scopes) == self._scopes:
            return
        live = self._member_states()
        now = self._wall()
        tz = dt_util.get_time_zone(self._hass.config.time_zone) or UTC
        hybrid = self._coordinator.connection_type == CONNECTION_TYPE_HYBRID
        managers: dict[str, ClockDisciplineManager] = {}
        persisted = (self._persisted or {}).get("members") or {}
        for scope in scopes:
            ports = {
                serial: EndpointBusClockPort(self._resolver(serial), wall=self._wall)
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
                if serial in live:
                    blob[serial] = live[serial].to_dict()
                elif self._store_lost:
                    blob[serial] = None  # restores as state loss
                elif serial in persisted:
                    blob[serial] = persisted[serial]
                else:
                    # Seen for the first time: a fresh start, not a loss.
                    blob[serial] = DeviceClockState.initial(now).to_dict()
            manager.restore_state(blob)
            managers[scope.key] = manager
        self._managers = managers
        self._scopes = tuple(scopes)
        self._reports = {k: v for k, v in self._reports.items() if k in managers}
        self._group_dry_runs = {
            k: v for k, v in self._group_dry_runs.items() if k in managers
        }
        self._store_lost = False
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
        self._dirty = False

    # ------------------------------------------------------------------
    # Hints and views
    # ------------------------------------------------------------------

    def note_cloud_dst_flip(self, at_utc: datetime | None = None) -> None:
        """Record a real change of the cloud DST flag (HYBRID hint, §6)."""
        at = at_utc or self._wall()
        for manager in self._managers.values():
            manager.note_cloud_dst_flip(at)
        self._dirty = True

    def _record_group_dry_run(
        self, key: str, manager: ClockDisciplineManager, report: TickReport
    ) -> None:
        scope = next((s for s in self._scopes if s.key == key), None)
        if scope is None or scope.kind != "parallel_group":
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
        for serial in scope.members:
            member = by_serial.get(serial)
            state = states.get(serial)
            device = devices.get(serial) or {}
            features = device.get("features") or {}
            firmware = (device.get("sensors") or {}).get("firmware_version")
            capability = write_capability(
                features.get("inverter_family"),
                str(firmware) if firmware else None,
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
        plan = (
            plan_group_dst_step(
                scope.members,
                scope.primary or scope.members[0],
                transition,
                now_utc=report.at,
                tz=dt_util.get_time_zone(self._hass.config.time_zone) or UTC,
            )
            if transition is not None
            else None
        )
        self._group_dry_runs[key] = {
            "at": _iso(report.at),
            "proposed_by": sorted(m.serial for m in proposals),
            "preflight": {
                "ok": preflight.ok,
                "reason": preflight.reason,
                "members": list(preflight.members),
            },
            "would_order": list(plan.order) if plan is not None else None,
            "started_on": plan.started_on.isoformat() if plan is not None else None,
        }

    def member_view(self, serial: str) -> dict[str, Any] | None:
        """The latest fresh reading for one inverter, for the offset sensor."""
        for key, report in self._reports.items():
            for member in report.members:
                if member.serial != serial or member.reading is None:
                    continue
                reading: ClockReading = member.reading
                if self._wall() - reading.utc_mid > READING_MAX_AGE:
                    return None
                state = self._managers[key].states.get(serial)
                return self._view(member.bucket, member.offset, reading, state)
        return None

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
        self, alias: Callable[[str], str | None]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Return the redactable section and the raw words, separately.

        Member and scope keys are aliased here. The raw words are returned
        outside the section because the shared redaction pass aliases integers
        equal to a numeric plant id; they carry no identifier (DESIGN v4 §8).
        """

        def name(serial: str) -> str:
            return alias(serial) or "unknown"

        section: dict[str, Any] = {
            "mode": "observe",
            "enabled": self.enabled,
            "writes": "never (Phase 0)",
            "ticks": self._ticks,
            "store_loaded": self._loaded,
            "next_tick_in_s": (
                round(self._next_due_mono - self._monotonic(), 1)
                if self._next_due_mono is not None
                else None
            ),
            "scopes": [],
        }
        words: dict[str, Any] = {}
        for scope in self._scopes:
            manager = self._managers.get(scope.key)
            report = self._reports.get(scope.key)
            states = manager.states if manager is not None else {}
            members: dict[str, Any] = {}
            for serial in scope.members:
                state = states.get(serial)
                member = next(
                    (
                        m
                        for m in (report.members if report else ())
                        if m.serial == serial
                    ),
                    None,
                )
                entry: dict[str, Any] = {
                    "state": state.to_dict() if state is not None else None,
                }
                if member is not None:
                    entry["decision"] = repr(member.decision)
                    entry["events"] = [
                        {"kind": e.kind, "at": _iso(e.at), "detail": e.detail}
                        for e in member.events
                    ]
                    entry["issue_signals"] = [s.value for s in member.issue_signals]
                    entry["read_error"] = member.read_error
                    entry["dry_run"] = (
                        None
                        if member.dry_run is None
                        else {
                            "ok": member.dry_run.ok,
                            "reason": member.dry_run.reason,
                            "target_wall": _iso(member.dry_run.target_wall),
                        }
                    )
                    if member.reading is not None:
                        entry["reading"] = self._view(
                            member.bucket, member.offset, member.reading, state
                        )
                        entry["reading"]["read_at"] = _iso(member.reading.utc_mid)
                        entry["reading"]["inverter_wall"] = _iso(
                            member.reading.inverter_wall
                        )
                        words[name(serial)] = list(member.reading.words)
                members[name(serial)] = entry
            section["scopes"].append(
                {
                    "kind": scope.kind,
                    "scope": name(scope.key) if scope.kind == "inverter" else scope.key,
                    "members": members,
                    "host_trusted": report.host_trusted if report else None,
                    "tick_at": _iso(report.at) if report else None,
                    "next_tick_due": _iso(report.next_tick_due) if report else None,
                    "error": self._errors.get(scope.key),
                    "group_dry_run": self._group_dry_runs.get(scope.key),
                }
            )
        return section, words

    async def async_shutdown(self) -> None:
        """Persist pending state; the coordinator cancels the tick task."""
        if self._loaded and self._dirty and self._managers:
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
