"""Exclusive ownership and capabilities for physical local-bus endpoints."""

from __future__ import annotations

import asyncio
from builtins import BaseExceptionGroup
from collections.abc import AsyncIterator, Callable, Collection, Coroutine, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field, replace
from enum import StrEnum
import logging
import time
from typing import Any, Protocol, cast
from uuid import uuid4

from pylxpweb.transports import (
    DurationStats,
    RegisterObservation,
    RegisterObserver,
    RegisterObserverControl,
    RegisterSegment,
    RegisterSpace,
    TransportTiming,
    create_transport_from_config,
)
from pylxpweb.transports.capabilities import TransportCapabilities
from pylxpweb.transports.config import TransportConfig, TransportType

from .bus_eligibility import LocalBusProvenance
from .raw_snapshot import (
    CrcValidationState,
    FreshnessPolicy,
    LatestCompleteRawSnapshotStore,
    RawRegisterBlock,
    RawSnapshotFrame,
    SnapshotHealth,
    SnapshotMetrics,
    SnapshotValidationState,
)

_LOGGER = logging.getLogger(__name__)


class EndpointOwnerClosingError(RuntimeError):
    """Raised while a terminal owner tombstone blocks replacement."""


class EndpointCapabilityClosedError(RuntimeError):
    """Raised when work is submitted through a terminal capability."""


class EndpointAdmissionError(RuntimeError):
    """Raised when an endpoint already has its bounded number of waiters."""


class EndpointOwnerInUseError(RuntimeError):
    """Raised when discovery would perturb an endpoint that is already owned."""


class _OwnerState(StrEnum):
    OPEN = "open"
    CLOSING = "closing"
    CLOSED = "closed"


@dataclass(frozen=True, slots=True)
class _PhysicalEndpointKey:
    """Normalized adapter connection and bus identity; never diagnostic."""

    kind: str
    connection: str
    bus: int


@dataclass(frozen=True, slots=True)
class EndpointBusStatus:
    """Redacted owner status exposed through a capability."""

    owner_identity: int
    state: str
    capability_count: int
    in_flight: int


class _RawLocalTransport(Protocol):
    """Required raw surface consumed only inside this ownership module.

    Optional operations (``check_link`` and ``read_all_input_data``) are
    deliberately not members. ``check_link`` is probed per call via
    ``_EndpointBusOwner.supports()``; ``read_all_input_data`` support is
    decided once when the capability is issued (#790). Both are forwarded
    through ``invoke()`` only when the raw transport has them.
    """

    serial: str
    is_connected: bool
    capabilities: TransportCapabilities
    transport_type: str
    inverter_family: Any
    split_phase: bool
    pv_string_count: int
    is_midbox_device: bool
    register_observation_error_count: int

    async def connect(self) -> None: ...

    async def disconnect(self) -> None: ...

    async def read_runtime(self) -> Any: ...

    async def read_energy(self) -> Any: ...

    async def read_battery(self) -> Any: ...

    async def read_parameters(self, start: int, count: int) -> dict[int, int]: ...

    async def write_parameters(self, parameters: dict[int, int]) -> bool: ...

    async def read_named_parameters(self, start: int, count: int) -> dict[str, Any]: ...

    async def write_named_parameters(self, parameters: dict[str, Any]) -> bool: ...

    async def read_device_type(self) -> int: ...

    async def read_firmware_version(self) -> str: ...

    async def read_parallel_config(self) -> int: ...

    async def read_serial_number(self) -> str: ...

    async def read_midbox_runtime(self) -> Any: ...

    def set_register_observer(self, observer: RegisterObserver | None) -> None: ...


RawTransportFactory = Callable[[TransportConfig], _RawLocalTransport]
ENDPOINT_BUS_REGISTRY_DATA = "eg4_web_monitor_endpoint_bus_registry"
MAX_ENDPOINT_WAITERS = 64
ENDPOINT_ACQUIRE_TIMEOUT_SECONDS = 10.0
MAX_SNAPSHOT_STAGED_INVOCATIONS = 256
MAX_SNAPSHOT_STAGED_BLOCKS = 256
MAX_SNAPSHOT_STAGED_WORDS = 16_384


async def _await_settled(
    future: asyncio.Future[Any],
) -> asyncio.CancelledError | None:
    """Wait for terminal settlement without discarding caller cancellation."""
    cancellation: asyncio.CancelledError | None = None
    while not future.done():
        try:
            await asyncio.wait({future})
        except asyncio.CancelledError as error:
            if cancellation is None:
                cancellation = error
    return cancellation


def _default_raw_transport_factory(config: TransportConfig) -> _RawLocalTransport:
    """Construct a raw transport at the single repository construction site."""
    return cast(_RawLocalTransport, create_transport_from_config(config))


def _endpoint_key(config: TransportConfig) -> _PhysicalEndpointKey:
    """Normalize one public pylxpweb transport configuration."""
    return physical_endpoint_key(
        config.transport_type,
        host=config.host,
        port=config.port,
        serial_port=config.serial_port,
    )


def physical_endpoint_key(
    transport_type: str, *, host: str | None, port: int, serial_port: str | None
) -> _PhysicalEndpointKey:
    """Use the same adapter identity for poll grouping and bus ownership."""
    if transport_type == TransportType.MODBUS_SERIAL:
        connection = str(serial_port or "").strip()
        if not connection:
            raise ValueError("Serial endpoint is ambiguous")
        return _PhysicalEndpointKey("serial", connection, 0)

    connection = str(host or "").strip().casefold()
    if not connection:
        raise ValueError("Network endpoint is ambiguous")
    return _PhysicalEndpointKey("network", connection, int(port))


_POLL_OPERATIONS = frozenset(
    {
        "read_runtime",
        "read_energy",
        "read_battery",
        "read_all_input_data",
        "read_midbox_runtime",
        "read_parameters",
        "read_named_parameters",
    }
)

_WRITE_OPERATIONS = frozenset({"write_parameters", "write_named_parameters"})

_CONTROL_ADMISSION: ContextVar[bool] = ContextVar(
    "eg4_control_admission", default=False
)


@contextmanager
def control_admission() -> Iterator[None]:
    """Admit poll-class reads in this context with the write class (#738).

    A control's post-write readback is part of the user's write: the service
    call awaits it. In the poll class it queued behind every background read
    already waiting and could renew its deadline while it waited, so one
    ``number.set_value`` call could take tens of seconds on a slow bus. Reads
    issued inside this context alternate with polls the way writes already
    do. They never preempt in-flight work and they keep the fixed write
    deadline, with no renewals. Polls still get every other turn.

    The flag follows ``contextvars`` semantics, so tasks created inside the
    block inherit it. Wrap only the awaited readback itself.
    """
    token = _CONTROL_ADMISSION.set(True)
    try:
        yield
    finally:
        _CONTROL_ADMISSION.reset(token)


def control_admission_active() -> bool:
    """Return whether the current context is a control readback."""
    return _CONTROL_ADMISSION.get()


@dataclass(frozen=True, slots=True)
class AdmissionClassTiming:
    """Endpoint admission waits for one gate class (#794); diagnostics only.

    ``admitted`` holds every turn that was granted, including turns granted
    at once (a zero wait), so its mean is the class's average admission wait.
    ``expired`` holds the waits that ended in ``EndpointAdmissionError``
    because the deadline passed. Reentrant nested acquisitions, acquisitions
    without a deadline (terminal shutdown), waiter-limit rejections and
    cancelled waits are not recorded.
    """

    admitted: DurationStats = DurationStats()
    expired: DurationStats = DurationStats()


@dataclass(frozen=True, slots=True)
class EndpointAdmissionTiming:
    """Admission waits on one physical endpoint gate, by class (#794).

    ``write`` is the priority class: writes, ``transaction()`` and control
    readbacks admitted under :func:`control_admission`. ``poll`` is a
    background read (``_POLL_OPERATIONS`` and ``poll_transaction()``).
    ``ordinary`` is everything else: identity reads, link probes, connects.
    The counters are monotonic sums since the owner was created. Nothing
    reads them back: recording them never changes the admission order,
    deadlines or renewals.
    """

    write: AdmissionClassTiming = AdmissionClassTiming()
    poll: AdmissionClassTiming = AdmissionClassTiming()
    ordinary: AdmissionClassTiming = AdmissionClassTiming()


@dataclass(slots=True, eq=False)
class _Admission:
    ready: asyncio.Future[None]
    priority: bool
    poll: bool
    timeout: asyncio.Timeout
    renewals: int = 0


class _TaskReentrantGate:
    """Serialize wire access and alternate queued writes with ordinary work."""

    def __init__(self) -> None:
        self._owner: asyncio.Task[Any] | None = None
        self._depth = 0
        self._wire_holds = 0
        self._waiters: list[_Admission] = []
        self._reserved = False
        self._last_priority = False
        self._admission_timing = EndpointAdmissionTiming()

    @property
    def admission_timing(self) -> EndpointAdmissionTiming:
        """Return the immutable admission wait counters (#794)."""
        return self._admission_timing

    def _record_admission(
        self, *, priority: bool, poll: bool, waited: float, expired: bool
    ) -> None:
        """Add one admission wait to its class; never affects scheduling."""
        name = "write" if priority else "poll" if poll else "ordinary"
        current: AdmissionClassTiming = getattr(self._admission_timing, name)
        updated = (
            replace(current, expired=current.expired.add(waited))
            if expired
            else replace(current, admitted=current.admitted.add(waited))
        )
        self._admission_timing = replace(self._admission_timing, **{name: updated})

    async def acquire(
        self, *, deadline: bool = True, priority: bool = False, poll: bool = False
    ) -> None:
        """Reserve a turn; a stalled operation never gets a longer deadline."""
        task = asyncio.current_task()
        if task is not None and task is self._owner and self._depth > 0:
            self._depth += 1
            return
        requested = time.monotonic()
        if self._owner is not None or self._reserved:
            if deadline and len(self._waiters) >= MAX_ENDPOINT_WAITERS:
                raise EndpointAdmissionError("Endpoint admission limit reached")
            timeout = asyncio.timeout(
                ENDPOINT_ACQUIRE_TIMEOUT_SECONDS if deadline else None
            )
            waiter = _Admission(
                asyncio.get_running_loop().create_future(), priority, poll, timeout
            )
            self._waiters.append(waiter)
            admitted = False
            try:
                async with timeout:
                    await waiter.ready
                admitted = True
            except TimeoutError as err:
                if deadline:
                    self._record_admission(
                        priority=priority,
                        poll=poll,
                        waited=time.monotonic() - requested,
                        expired=True,
                    )
                raise EndpointAdmissionError(
                    "Endpoint admission deadline exceeded"
                ) from err
            finally:
                if waiter in self._waiters:
                    self._waiters.remove(waiter)
                elif not admitted:
                    self._grant_next()
        self._reserved = False
        self._owner = task
        self._depth = 1
        self._last_priority = priority
        if deadline:
            self._record_admission(
                priority=priority,
                poll=poll,
                waited=time.monotonic() - requested,
                expired=False,
            )

    def _grant_next(self) -> None:
        """Reserve the handoff before waking a task so new arrivals cannot barge."""
        pending = [waiter for waiter in self._waiters if not waiter.ready.done()]
        self._reserved = bool(pending)
        if not pending:
            return
        selected = pending[0]
        for waiter in pending:
            if not (waiter.priority or waiter.poll):
                break
            if waiter.priority != self._last_priority:
                selected = waiter
                break
        self._waiters.remove(selected)
        selected.ready.set_result(None)

    def release(self) -> None:
        """Release one task nesting level."""
        self._depth -= 1
        self._release_if_idle()

    def hold_for_wire_task(self, task: asyncio.Task[Any]) -> None:
        """Keep the endpoint closed to successors until wire work terminates."""
        self._wire_holds += 1
        task.add_done_callback(self._wire_task_done)

    def hold_if_locked(self) -> bool:
        """Keep an active gate held across its token's terminal interrupt."""
        if self._owner is None:
            return False
        self._wire_holds += 1
        return True

    def release_hold(self) -> None:
        """Release a non-task hold reserved for terminal interruption."""
        self._wire_holds -= 1
        self._release_if_idle()

    def _wire_task_done(self, task: asyncio.Task[Any]) -> None:
        self._wire_holds -= 1
        if not task.cancelled():
            task.exception()
        self._release_if_idle()

    def _release_if_idle(self) -> None:
        if self._depth == 0 and self._wire_holds == 0 and self._owner is not None:
            self._owner = None
            self._grant_next()
            # Poll reads can queue behind each other: a midbox read, parameter
            # blocks gathered beside the combined input read, and runtime,
            # energy and battery when a raw transport has no combined read
            # (#790). Let two completed siblings renew a poll's budget, but
            # never renew a write or probe.
            now = asyncio.get_running_loop().time()
            for waiter in self._waiters:
                if waiter.poll and waiter.renewals < 2 and not waiter.ready.done():
                    waiter.timeout.reschedule(now + ENDPOINT_ACQUIRE_TIMEOUT_SECONDS)
                    waiter.renewals += 1


@dataclass(slots=True)
class _CapabilityRecord:
    raw: _RawLocalTransport
    closing: bool = False
    snapshot_state: _UnitSnapshotState | None = None
    snapshot_observer_capable: bool = False
    snapshot_direct_eligible: bool = False
    snapshot_enabled: bool = False
    snapshot_detach_pending: bool = False
    snapshot_poll_interval_seconds: float = 5.0
    unit: int = 0
    firmware_scope: str | None = None


@dataclass(slots=True)
class _UnitSnapshotState:
    """The one retained latest-complete store for an endpoint/unit."""

    store: LatestCompleteRawSnapshotStore
    poll_cycle: int = 0
    active_attempt: _SnapshotAttempt | None = None


_BMS_DATA_FIRST = 80
_BMS_DATA_LAST = 112


def _covers_bms_data(observations: Collection[RegisterObservation]) -> bool:
    """Whether the observed INPUT segments include every bms_data register."""
    covered: set[int] = set()
    for observation in observations:
        if observation.register_space is not RegisterSpace.INPUT:
            continue
        for segment in observation.segments:
            start = segment.start_address
            covered.update(range(start, start + len(segment.words)))
    return covered.issuperset(range(_BMS_DATA_FIRST, _BMS_DATA_LAST + 1))


@dataclass(slots=True)
class _SnapshotAttempt:
    """Bounded mutable state visible only during one owner refresh."""

    identity: int
    started: float
    observer_errors_before: int
    invocations: dict[int, bool | None]
    observed: dict[int, list[RegisterObservation]]
    # Invocations that must observe the whole bms_data group (#790).
    requires_bms_coverage: set[int] = field(default_factory=set)
    ended: float | None = None
    aborted: bool = False
    overflow: bool = False
    invalid: bool = False
    staged_blocks: int = 0
    staged_words: int = 0


_SNAPSHOT_REFRESH_CONTEXT: ContextVar[tuple[int, int, int] | None] = ContextVar(
    "eg4_snapshot_refresh", default=None
)
_SNAPSHOT_READ_CONTEXT: ContextVar[int | None] = ContextVar(
    "eg4_snapshot_read", default=None
)


class _EndpointBusOwner:
    """Own every raw transport and operation for one physical endpoint."""

    def __init__(
        self,
        *,
        identity: int,
        terminal_callback: Callable[[], None],
    ) -> None:
        self._identity = identity
        self._terminal_callback = terminal_callback
        self._state = _OwnerState.OPEN
        self._gate = _TaskReentrantGate()
        self._records: dict[int, _CapabilityRecord] = {}
        self._next_token = 0
        self._wire_tasks: dict[asyncio.Task[Any], int] = {}
        self._epoch = uuid4()
        self._snapshot_states: dict[int, _UnitSnapshotState] = {}
        # Generation is allocated owner-globally once per successful
        # publication so (owner_epoch, generation) never repeats within this
        # epoch; per-unit poll cycles continue past the retired high-water
        # mark so replacement unit states never reuse a retired identity.
        self._snapshot_generation = 0
        self._snapshot_poll_cycle_floor = 0

    def _snapshot_state_for(
        self, unit: int, poll_interval_seconds: float
    ) -> _UnitSnapshotState:
        """Return the one retained latest-complete store for an endpoint/unit."""
        state = self._snapshot_states.get(unit)
        if state is None:
            state = _UnitSnapshotState(
                LatestCompleteRawSnapshotStore(
                    freshness_policy=FreshnessPolicy.from_poll_interval(
                        poll_interval_seconds
                    )
                ),
                poll_cycle=self._snapshot_poll_cycle_floor,
            )
            self._snapshot_states[unit] = state
        return state

    def add(
        self,
        raw: _RawLocalTransport,
        *,
        snapshot_enabled: bool,
        snapshot_direct_eligible: bool,
        poll_interval_seconds: float,
        unit: int,
    ) -> EndpointBusCapability:
        """Retain a raw transport and issue its only public capability."""
        if self._state is not _OwnerState.OPEN:
            raise EndpointOwnerClosingError("Endpoint owner is closing")
        self._next_token += 1
        token = self._next_token
        observer_capable = isinstance(raw, RegisterObserverControl)
        enabled = snapshot_enabled and snapshot_direct_eligible and observer_capable
        snapshot_state = (
            self._snapshot_state_for(unit, poll_interval_seconds) if enabled else None
        )
        record = _CapabilityRecord(
            raw,
            snapshot_state=snapshot_state,
            snapshot_observer_capable=observer_capable,
            snapshot_direct_eligible=snapshot_direct_eligible,
            snapshot_enabled=enabled,
            snapshot_poll_interval_seconds=poll_interval_seconds,
            unit=unit,
        )
        if enabled:
            self._attach_snapshot_observer(token, record)
        self._records[token] = record
        return EndpointBusCapability(
            self,
            token,
            raw.serial,
            combined_input_read=callable(getattr(raw, "read_all_input_data", None)),
        )

    def _attach_snapshot_observer(self, token: int, record: _CapabilityRecord) -> None:
        """Attach the owner observation callback through the public control seam.

        The attach is transactional: a rejected attach releases the record's
        uncommitted snapshot state before the failure propagates.
        """
        try:
            record.raw.set_register_observer(
                lambda observations: self.observe(token, observations)
            )
        except Exception:
            self._release_uncommitted_snapshot_state(record)
            raise
        record.snapshot_detach_pending = True

    def _release_uncommitted_snapshot_state(self, record: _CapabilityRecord) -> None:
        """Drop the unit state retained for a record that was never committed."""
        state = record.snapshot_state
        record.snapshot_state = None
        if state is None:
            return
        if not any(
            candidate.snapshot_state is state for candidate in self._records.values()
        ):
            self._snapshot_states.pop(record.unit, None)

    @staticmethod
    def _detach_snapshot_observer(record: _CapabilityRecord) -> None:
        """Restore the truly unobserved polling path through the public seam.

        A rejected detach leaves the pending marker set so closing-state
        retries attempt the detach again instead of dropping it.
        """
        if record.snapshot_detach_pending:
            record.raw.set_register_observer(None)
            record.snapshot_detach_pending = False

    @staticmethod
    def _valid_observations(observations: object) -> bool:
        if type(observations) is not tuple or not observations:
            return False
        for observation in observations:
            if (
                type(observation) is not RegisterObservation
                or type(observation.register_space) is not RegisterSpace
                or type(observation.segments) is not tuple
                or not observation.segments
            ):
                return False
            previous_end = -1
            for segment in observation.segments:
                if (
                    type(segment) is not RegisterSegment
                    or type(segment.start_address) is not int
                    or segment.start_address < 0
                    or type(segment.words) is not tuple
                    or not segment.words
                    or segment.start_address < previous_end
                    or segment.start_address + len(segment.words) > 0x10000
                    or any(
                        type(word) is not int or not 0 <= word <= 0xFFFF
                        for word in segment.words
                    )
                ):
                    return False
                previous_end = segment.start_address + len(segment.words)
        return True

    def observe(
        self, token: int, observations: tuple[RegisterObservation, ...]
    ) -> None:
        """Stage one released observer callback for its exact public read."""
        record = self._records.get(token)
        context = _SNAPSHOT_REFRESH_CONTEXT.get()
        invocation = _SNAPSHOT_READ_CONTEXT.get()
        state = record.snapshot_state if record is not None else None
        attempt = state.active_attempt if state is not None else None
        if (
            record is None
            or attempt is None
            or context != (id(self), token, attempt.identity)
            or invocation is None
            or invocation not in attempt.invocations
        ):
            return
        if not self._valid_observations(observations):
            attempt.invalid = True
            attempt.observed.clear()
            attempt.staged_blocks = 0
            attempt.staged_words = 0
            return
        block_count = sum(len(observation.segments) for observation in observations)
        word_count = sum(
            len(segment.words)
            for observation in observations
            for segment in observation.segments
        )
        if (
            attempt.staged_blocks + block_count > MAX_SNAPSHOT_STAGED_BLOCKS
            or attempt.staged_words + word_count > MAX_SNAPSHOT_STAGED_WORDS
        ):
            attempt.overflow = True
            attempt.observed.clear()
            attempt.staged_blocks = 0
            attempt.staged_words = 0
            return
        attempt.staged_blocks += block_count
        attempt.staged_words += word_count
        attempt.observed.setdefault(invocation, []).extend(observations)
        attempt.ended = time.monotonic()

    @asynccontextmanager
    async def snapshot_refresh(self, token: int) -> AsyncIterator[None]:
        """Bracket one coordinator refresh and publish only its complete reads."""
        record = self._open_record(token)
        if not record.snapshot_enabled or record.snapshot_state is None:
            yield
            return
        state = record.snapshot_state
        if state.active_attempt is not None:
            raise RuntimeError("A snapshot refresh is already active")
        state.poll_cycle += 1
        attempt = _SnapshotAttempt(
            identity=state.poll_cycle,
            started=time.monotonic(),
            observer_errors_before=int(
                getattr(record.raw, "register_observation_error_count", 0)
            ),
            invocations={},
            observed={},
        )
        state.active_attempt = attempt
        context_token = _SNAPSHOT_REFRESH_CONTEXT.set(
            (id(self), token, attempt.identity)
        )
        succeeded = False
        try:
            yield
            succeeded = True
        finally:
            _SNAPSHOT_REFRESH_CONTEXT.reset(context_token)
            try:
                self._finish_snapshot_refresh(record, attempt, succeeded=succeeded)
            except Exception:
                if record.snapshot_state is state and record.snapshot_enabled:
                    state.store.suppress_incomplete(observer_error=True)

    def _finish_snapshot_refresh(
        self,
        record: _CapabilityRecord,
        attempt: _SnapshotAttempt,
        *,
        succeeded: bool,
    ) -> None:
        state = record.snapshot_state
        if state is None or state.active_attempt is not attempt:
            return
        state.active_attempt = None
        if not record.snapshot_enabled:
            return
        store = state.store
        observer_errors_after = int(
            getattr(record.raw, "register_observation_error_count", 0)
        )
        observer_error = observer_errors_after != attempt.observer_errors_before
        # EVERY completed invocation must have contributed observations
        # ("every invoked read contributed", issue #583).  Emission is what
        # distinguishes the pinned wheel's two read_battery None paths
        # (pylxpweb 0.10.0b4 ``_register_data.read_battery``): the
        # battery-less SUCCESS path reads real registers, notifies the
        # observer, then returns None — it contributed and publishes; the
        # swallowed-failure (BMS timeout/short) path returns None BEFORE the
        # notify — zero observations, a degraded cycle, suppress.  Result
        # values cannot make that distinction (kimi round-1 HIGH fixed the
        # false suppression of the first path; codex round-2 HIGH fixed the
        # false publication of the second).  Every capability read method
        # notifies on success in the wheel, so no other read can complete
        # unobserved.
        #
        # The combined read (#790) breaks that "emission means contributed"
        # rule.  pylxpweb ``read_all_input_data`` treats a failed or short
        # bms_data group (input 80-112) as non-fatal: it still notifies the
        # observer with the other groups and returns a None battery, so it
        # emits on its degraded path too.  Its frame is therefore complete
        # only if the observed INPUT segments cover the whole bms_data group;
        # every bms-ok path, battery-less units included, reads that span.
        complete = (
            succeeded
            and bool(attempt.invocations)
            and None not in attempt.invocations.values()
            and set(attempt.observed) == set(attempt.invocations)
            and all(attempt.observed.values())
            and all(
                _covers_bms_data(attempt.observed.get(invocation, ()))
                for invocation in attempt.requires_bms_coverage
            )
            and not observer_error
            and not attempt.aborted
            and not attempt.overflow
            and not attempt.invalid
            and attempt.ended is not None
        )
        if not complete:
            store.suppress_incomplete(observer_error=observer_error or attempt.invalid)
            return

        ended = attempt.ended
        assert ended is not None
        # Allocate the owner-global generation exactly once per successful
        # publication; sibling units share the sequence, so per-unit
        # generations may gap and never repeat within this owner epoch.
        self._snapshot_generation += 1
        generation = self._snapshot_generation
        family = getattr(record.raw, "inverter_family", None)
        family_scope = getattr(family, "value", family)
        crc_state = (
            CrcValidationState.VALID
            if record.raw.transport_type == TransportType.MODBUS_SERIAL.value
            else CrcValidationState.NOT_APPLICABLE
        )
        blocks = tuple(
            RawRegisterBlock(
                endpoint_key=f"owner-{self._identity}",
                unit=record.unit,
                family_scope=str(family_scope) if family_scope is not None else None,
                firmware_scope=record.firmware_scope,
                register_space=observation.register_space,
                start_address=segment.start_address,
                count=len(segment.words),
                words=segment.words,
                owner_epoch=self._epoch,
                generation=generation,
                poll_cycle=state.poll_cycle,
                acquired_monotonic_start=attempt.started,
                acquired_monotonic_end=ended,
                validation_state=SnapshotValidationState.VALID,
                crc_state=crc_state,
            )
            for invocation in sorted(attempt.observed)
            for observation in attempt.observed[invocation]
            for segment in observation.segments
        )
        if not blocks:
            store.suppress_incomplete()
            return
        store.publish(
            RawSnapshotFrame(
                owner_epoch=self._epoch,
                generation=generation,
                poll_cycle=state.poll_cycle,
                acquired_monotonic_start=attempt.started,
                acquired_monotonic_end=ended,
                blocks=blocks,
            )
        )

    def latest_complete(self, token: int) -> RawSnapshotFrame | None:
        record = self._open_record(token)
        if not record.snapshot_enabled or record.snapshot_state is None:
            return None
        return record.snapshot_state.store.latest_complete

    def snapshot_health(self, token: int) -> SnapshotHealth:
        record = self._open_record(token)
        if record.snapshot_state is None:
            return SnapshotHealth(0, 0)
        return record.snapshot_state.store.health

    def snapshot_freshness_policy(self, token: int) -> FreshnessPolicy:
        record = self._open_record(token)
        if record.snapshot_state is None:
            return FreshnessPolicy.from_poll_interval(5.0)
        return record.snapshot_state.store.freshness_policy

    def latest_fresh(
        self, token: int, *, monotonic_now: float | None = None
    ) -> RawSnapshotFrame | None:
        record = self._open_record(token)
        if not record.snapshot_enabled or record.snapshot_state is None:
            return None
        return record.snapshot_state.store.latest_fresh(monotonic_now=monotonic_now)

    def snapshot_metrics(
        self, token: int, *, monotonic_now: float | None = None
    ) -> SnapshotMetrics:
        record = self._open_record(token)
        if record.snapshot_state is None:
            return SnapshotMetrics(None, False, 0, 0)
        return record.snapshot_state.store.metrics(monotonic_now=monotonic_now)

    def abort_snapshot_refresh(self, token: int) -> None:
        record = self._records.get(token)
        state = record.snapshot_state if record is not None else None
        if state is not None and state.active_attempt is not None:
            state.active_attempt.aborted = True

    def _remove_snapshot_state(self, record: _CapabilityRecord) -> None:
        """Quarantine local state before the best-effort observer detach."""
        state = record.snapshot_state
        record.snapshot_state = None
        if state is not None:
            if state.active_attempt is not None:
                state.store.suppress_incomplete()
                state.active_attempt = None
            if not any(
                candidate.snapshot_state is state
                for candidate in self._records.values()
            ):
                state.store.clear()
                self._snapshot_states.pop(record.unit, None)
                # Frame identity must never repeat within this owner epoch, so
                # replacement states continue past this high-water mark.
                self._snapshot_poll_cycle_floor = max(
                    self._snapshot_poll_cycle_floor,
                    state.poll_cycle,
                )
        self._detach_snapshot_observer(record)

    def set_snapshot_coverage(self, token: int, *, enabled: bool) -> None:
        record = self._records.get(token)
        if record is None or record.closing:
            return
        should_enable = (
            enabled
            and record.snapshot_observer_capable
            and record.snapshot_direct_eligible
        )
        if not should_enable:
            record.snapshot_enabled = False
            self._remove_snapshot_state(record)
            return
        if record.snapshot_enabled and record.snapshot_state is not None:
            return
        record.snapshot_state = self._snapshot_state_for(
            record.unit, record.snapshot_poll_interval_seconds
        )
        self._attach_snapshot_observer(token, record)
        record.snapshot_enabled = True

    def admission_timing(self) -> EndpointAdmissionTiming:
        """Return this endpoint's admission wait counters (#794)."""
        return self._gate.admission_timing

    def transport_timing(self, token: int) -> TransportTiming | None:
        """Return one raw transport's pylxpweb timing counters, if it has them.

        Read-only: ``timing_snapshot()`` returns an immutable snapshot
        (pylxpweb #350) and performs no I/O. A raw transport without it, or
        one whose snapshot is not a ``TransportTiming``, yields ``None``.
        """
        record = self._records.get(token)
        if record is None:
            return None
        snapshot = getattr(record.raw, "timing_snapshot", None)
        if not callable(snapshot):
            return None
        timing = snapshot()
        return timing if isinstance(timing, TransportTiming) else None

    def status(self) -> EndpointBusStatus:
        """Return bounded status without endpoint or identity material."""
        return EndpointBusStatus(
            owner_identity=self._identity,
            state=self._state.value,
            capability_count=len(self._records),
            in_flight=len(self._wire_tasks),
        )

    def get_property(self, token: int, name: str) -> Any:
        """Read an explicitly admitted raw property within the owner."""
        return getattr(self._open_record(token).raw, name)

    def set_property(self, token: int, name: str, value: Any) -> None:
        """Set an explicitly admitted raw configuration property."""
        setattr(self._open_record(token).raw, name, value)

    def supports(self, token: int, method: str) -> bool:
        """Return whether the raw transport offers an optional operation."""
        return callable(getattr(self._open_record(token).raw, method, None))

    def _open_record(self, token: int) -> _CapabilityRecord:
        record = self._records.get(token)
        if record is None or record.closing:
            raise EndpointCapabilityClosedError("Endpoint capability is closed")
        if self._state is not _OwnerState.OPEN:
            raise EndpointOwnerClosingError("Endpoint owner is closing")
        return record

    async def invoke(
        self,
        token: int,
        method: str,
        *args: Any,
    ) -> Any:
        """Serialize one operation and detach post-wire cancellation."""
        self._open_record(token)
        poll = method in _POLL_OPERATIONS
        priority = method in _WRITE_OPERATIONS or (poll and _CONTROL_ADMISSION.get())
        await self._gate.acquire(priority=priority, poll=poll and not priority)
        try:
            record = self._open_record(token)
            operation = cast(
                Callable[..., Coroutine[Any, Any, Any]], getattr(record.raw, method)
            )
            read_context_token: Token[int | None] | None = None
            refresh_context = _SNAPSHOT_REFRESH_CONTEXT.get()
            state = record.snapshot_state
            attempt = state.active_attempt if state is not None else None
            if (
                method.startswith("read_")
                and attempt is not None
                and refresh_context == (id(self), token, attempt.identity)
            ):
                if len(attempt.invocations) >= MAX_SNAPSHOT_STAGED_INVOCATIONS:
                    attempt.overflow = True
                else:
                    invocation = len(attempt.invocations) + 1
                    attempt.invocations[invocation] = None
                    if method == "read_all_input_data":
                        attempt.requires_bms_coverage.add(invocation)
                    read_context_token = _SNAPSHOT_READ_CONTEXT.set(invocation)
            try:
                wire_task = asyncio.create_task(operation(*args))
            finally:
                if read_context_token is not None:
                    _SNAPSHOT_READ_CONTEXT.reset(read_context_token)
            self._wire_tasks[wire_task] = token
            wire_task.add_done_callback(self._wire_tasks.pop)
            self._gate.hold_for_wire_task(wire_task)
            result = await asyncio.shield(wire_task)
            if read_context_token is not None and attempt is not None:
                # Mark the invocation completed; whether it CONTRIBUTED is
                # judged by its observations at publish time (codex round-2
                # HIGH).  The result value cannot distinguish the wheel's two
                # read_battery None paths — emission can.
                attempt.invocations[invocation] = True
            if method == "read_firmware_version":
                record.firmware_scope = str(result) if result else None
            return result
        finally:
            self._gate.release()

    @asynccontextmanager
    async def transaction(self, token: int) -> AsyncIterator[None]:
        """Keep nested capability operations in one indivisible transaction."""
        self._open_record(token)
        await self._gate.acquire(priority=True)
        try:
            self._open_record(token)
            yield
        finally:
            self._gate.release()

    @asynccontextmanager
    async def poll_transaction(self, token: int) -> AsyncIterator[None]:
        """Hold one poll-class turn across nested reads.

        Admitted like a poll read (ordinary class, poll deadline renewals),
        never with the write/control priority ``transaction()`` takes. Nested
        operations by the holding task are reentrant, so code inside can time a
        read without counting its queueing (#728 clock observation).
        """
        self._open_record(token)
        await self._gate.acquire(poll=True)
        try:
            self._open_record(token)
            yield
        finally:
            self._gate.release()

    def begin_shutdown(self, token: int) -> None:
        """Synchronously close admission for one capability.

        Retries a pending observer detach while the record is closing so a
        rejected detach never strands a stale callback behind a terminal
        tombstone; the detach failure still propagates to the caller.
        """
        record = self._records.get(token)
        if record is None:
            return
        record.closing = True
        if all(candidate.closing for candidate in self._records.values()):
            self._state = _OwnerState.CLOSING
        self._remove_snapshot_state(record)

    async def shutdown(self, token: int) -> None:
        """Interrupt and terminally close one capability.

        A rejected observer detach is captured, not fatal (codex round-2
        MED): terminal shutdown must still release the raw transport
        (socket) and every retained record — otherwise a persistently
        rejecting detach would leave callback and socket alive until the
        endpoint happens to be re-attached.  Once the terminal close has
        released the resources the detach failure is logged and swallowed:
        the raw object is disconnected and dropped, and a stale callback
        firing into a removed record is inert (``observe()`` returns on a
        missing record).  A FAILED terminal close still propagates and keeps
        the capability retained for the registry retry.
        """
        detach_failure: Exception | None = None
        try:
            self.begin_shutdown(token)
        except Exception as error:
            detach_failure = error
        record = self._records.get(token)
        if record is None:
            return
        wire_tasks = tuple(
            task for task, task_token in self._wire_tasks.items() if task_token == token
        )
        interrupting = bool(wire_tasks) and self._gate.hold_if_locked()
        acquired = False
        terminal_succeeded = False
        try:
            if not interrupting:
                await self._gate.acquire(deadline=False)
                acquired = True
            terminal_shutdown = getattr(type(record.raw), "async_shutdown", None)
            if callable(terminal_shutdown):
                await terminal_shutdown(record.raw)
            else:
                await record.raw.disconnect()
            terminal_succeeded = True
        finally:
            for task in wire_tasks:
                task.cancel()
            if wire_tasks:
                await asyncio.gather(*wire_tasks, return_exceptions=True)
            if acquired:
                self._gate.release()
            if interrupting:
                self._gate.release_hold()
            if terminal_succeeded:
                self._records.pop(token, None)
                if not self._records:
                    self._state = _OwnerState.CLOSED
                    self._terminal_callback()
                else:
                    self._state = (
                        _OwnerState.CLOSING
                        if any(
                            candidate.closing for candidate in self._records.values()
                        )
                        else _OwnerState.OPEN
                    )
            else:
                self._state = _OwnerState.CLOSING
        if detach_failure is not None:
            _LOGGER.warning(
                "Observer detach stayed rejected through terminal shutdown; "
                "raw transport released with the stale callback left inert: %s",
                detach_failure,
            )

    async def wait_idle(self) -> None:
        """Wait for detached wire tasks without cancelling them."""
        while self._wire_tasks:
            tasks = tuple(self._wire_tasks)
            await asyncio.gather(
                *(asyncio.shield(task) for task in tasks),
                return_exceptions=True,
            )
            await asyncio.sleep(0)

    @property
    def active_task_count(self) -> int:
        return len(self._wire_tasks)


class EndpointBusCapability:
    """Explicit local-only capability implementing pylxpweb's terminal protocol."""

    provenance = LocalBusProvenance.LOCAL_BUS

    def __init__(
        self,
        owner: _EndpointBusOwner,
        token: int,
        serial: str,
        *,
        combined_input_read: bool = False,
    ) -> None:
        self._owner = owner
        self._token = token
        self._serial = serial
        # Fixed at issue from the immutable raw transport, never re-probed:
        # pylxpweb looks the method up twice per refresh, and a closing
        # capability must fail through invoke() rather than flip to the
        # three-read fan-out (#790).
        self._combined_input_read = combined_input_read
        self._shutdown_task: asyncio.Task[None] | None = None

    @property
    def serial(self) -> str:
        return self._serial

    @property
    def status(self) -> EndpointBusStatus:
        return self._owner.status()

    @property
    def admission_timing(self) -> EndpointAdmissionTiming:
        """Admission waits on this capability's endpoint gate (#794).

        The gate is shared by every capability on the same physical endpoint,
        so sibling capabilities report the same counters.
        """
        return self._owner.admission_timing()

    @property
    def transport_timing(self) -> TransportTiming | None:
        """This capability's raw transport timing counters (pylxpweb #350)."""
        return self._owner.transport_timing(self._token)

    @property
    def latest_complete_snapshot(self) -> RawSnapshotFrame | None:
        """Return only the externally readable latest-complete frame."""
        return self._owner.latest_complete(self._token)

    @property
    def snapshot_health(self) -> SnapshotHealth:
        """Return bounded redacted snapshot health."""
        return self._owner.snapshot_health(self._token)

    @property
    def snapshot_freshness_policy(self) -> FreshnessPolicy:
        """Return the named freshness policy without endpoint identity."""
        return self._owner.snapshot_freshness_policy(self._token)

    def latest_fresh_snapshot(
        self, *, monotonic_now: float | None = None
    ) -> RawSnapshotFrame | None:
        """Return the complete frame only while the named policy is fresh."""
        return self._owner.latest_fresh(self._token, monotonic_now=monotonic_now)

    def snapshot_metrics(
        self, *, monotonic_now: float | None = None
    ) -> SnapshotMetrics:
        """Return identity-free freshness and bounded health metrics."""
        return self._owner.snapshot_metrics(self._token, monotonic_now=monotonic_now)

    def complete_snapshot_refresh(self) -> AbstractAsyncContextManager[None]:
        """Return the owner lifecycle context for one complete refresh."""
        return self._owner.snapshot_refresh(self._token)

    def abort_snapshot_refresh(self) -> None:
        """Mark the active coordinator lifecycle unsuccessful."""
        self._owner.abort_snapshot_refresh(self._token)

    @property
    def is_connected(self) -> bool:
        return bool(self._owner.get_property(self._token, "is_connected"))

    @property
    def capabilities(self) -> TransportCapabilities:
        return cast(
            TransportCapabilities,
            self._owner.get_property(self._token, "capabilities"),
        )

    @property
    def transport_type(self) -> str:
        return str(self._owner.get_property(self._token, "transport_type"))

    @property
    def inverter_family(self) -> Any:
        return self._owner.get_property(self._token, "inverter_family")

    @inverter_family.setter
    def inverter_family(self, value: Any) -> None:
        self._owner.set_property(self._token, "inverter_family", value)

    @property
    def split_phase(self) -> bool:
        return bool(self._owner.get_property(self._token, "split_phase"))

    @split_phase.setter
    def split_phase(self, value: bool) -> None:
        self._owner.set_property(self._token, "split_phase", value)

    @property
    def pv_string_count(self) -> int:
        return int(self._owner.get_property(self._token, "pv_string_count"))

    @pv_string_count.setter
    def pv_string_count(self, value: int) -> None:
        self._owner.set_property(self._token, "pv_string_count", value)

    @property
    def is_midbox_device(self) -> bool:
        return bool(self._owner.get_property(self._token, "is_midbox_device"))

    def transaction(self) -> Any:
        """Return an async context for an indivisible nested operation."""
        return self._owner.transaction(self._token)

    def poll_transaction(self) -> Any:
        """Return an async context holding one poll-class turn (reads only)."""
        return self._owner.poll_transaction(self._token)

    async def connect(self) -> None:
        await self._owner.invoke(self._token, "connect")

    async def async_ensure_connected(self) -> None:
        """Schedule a reconnect only when the owned transport needs it."""
        if not self.is_connected:
            await self.connect()

    async def disconnect(self) -> None:
        await self._owner.invoke(self._token, "disconnect")

    async def async_shutdown(self) -> None:
        if self._shutdown_task is None:
            try:
                self._owner.begin_shutdown(self._token)
            except Exception:
                # Admission is already closed for this record (begin_shutdown
                # marks closing before the detach attempt); owner.shutdown
                # re-runs the detach and releases the resources even when it
                # keeps failing (codex round-2 MED).
                _LOGGER.debug(
                    "Observer detach rejected at admission close; "
                    "terminal shutdown proceeds",
                    exc_info=True,
                )
            self._shutdown_task = asyncio.create_task(self._owner.shutdown(self._token))
        cancellation = await _await_settled(self._shutdown_task)
        failure: BaseException | None = None
        try:
            self._shutdown_task.result()
        except BaseException as error:
            failure = error
            self._shutdown_task = None
        if cancellation is not None and failure is not None:
            raise BaseExceptionGroup(
                "Endpoint shutdown failed after caller cancellation",
                [cancellation, failure],
            )
        if failure is not None:
            raise failure
        if cancellation is not None:
            raise cancellation

    async def read_runtime(self) -> Any:
        return await self._owner.invoke(self._token, "read_runtime")

    async def read_energy(self) -> Any:
        return await self._owner.invoke(self._token, "read_energy")

    async def read_battery(self) -> Any:
        return await self._owner.invoke(self._token, "read_battery")

    async def read_parameters(self, start: int, count: int) -> dict[int, int]:
        return cast(
            dict[int, int],
            await self._owner.invoke(self._token, "read_parameters", start, count),
        )

    async def write_parameters(self, parameters: dict[int, int]) -> bool:
        return bool(
            await self._owner.invoke(self._token, "write_parameters", parameters)
        )

    async def read_named_parameters(self, start: int, count: int) -> dict[str, Any]:
        return cast(
            dict[str, Any],
            await self._owner.invoke(
                self._token, "read_named_parameters", start, count
            ),
        )

    async def write_named_parameters(self, parameters: dict[str, Any]) -> bool:
        return bool(
            await self._owner.invoke(self._token, "write_named_parameters", parameters)
        )

    async def read_device_type(self) -> int:
        return int(await self._owner.invoke(self._token, "read_device_type"))

    async def read_firmware_version(self) -> str:
        return str(await self._owner.invoke(self._token, "read_firmware_version"))

    async def read_parallel_config(self) -> int:
        return int(await self._owner.invoke(self._token, "read_parallel_config"))

    async def read_serial_number(self) -> str:
        return str(await self._owner.invoke(self._token, "read_serial_number"))

    async def read_midbox_runtime(self) -> Any:
        return await self._owner.invoke(self._token, "read_midbox_runtime")

    @property
    def read_all_input_data(self) -> Callable[[], Coroutine[Any, Any, Any]] | None:
        """Forward the raw transport's combined input read, when it has one (#790).

        ``BaseInverter.refresh()`` probes ``getattr(transport,
        "read_all_input_data", None)``. Without the combined read it fans out
        runtime, energy and battery as three tracked reads that queue on this
        endpoint's admission gate. When the first read stalls on a dongle
        reconnect, the queued siblings exceed their admission deadline, so one
        peer reset counts as three link-health failures and trips link-down in
        a single cycle. The combined read is one gate turn and one tracked read
        per cycle, which is how the raw transports behaved before the endpoint
        bus (#582).

        Support is decided once, when the capability is issued. ``None`` means
        the raw transport has no combined read, so ``refresh()`` keeps its
        individual path. A supported capability always returns the forwarder,
        including after it closes: the call then fails through ``invoke()`` as
        one failed read, instead of the fan-out counting three.
        """
        return self._read_all_input_data if self._combined_input_read else None

    async def _read_all_input_data(self) -> Any:
        return await self._owner.invoke(self._token, "read_all_input_data")

    async def check_link(self) -> bool:
        """Forward pylxpweb's cheap link-down probe (#587) through the gate.

        Devices call ``check_link`` without a try and treat ``False`` as a
        failed read, so this keeps the raw transports' contract: link
        unavailability is ``False``, never an exception.  An endpoint the gate
        cannot admit or has closed is unavailable in the same sense as the
        dongle's own "queued behind a sibling for the whole budget" result.
        A raw transport without ``check_link`` answers ``True`` so the device
        proceeds to the full runtime read, exactly as when the probe is absent.
        """
        try:
            if not self._owner.supports(self._token, "check_link"):
                return True
            return bool(await self._owner.invoke(self._token, "check_link"))
        except (
            EndpointAdmissionError,
            EndpointCapabilityClosedError,
            EndpointOwnerClosingError,
        ) as err:
            _LOGGER.debug("[%s] Link probe not admitted: %s", self._serial, err)
            return False


class EndpointBusRegistry:
    """HA-scoped registry enforcing one owner per normalized endpoint."""

    def __init__(
        self,
        *,
        raw_transport_factory: RawTransportFactory = _default_raw_transport_factory,
    ) -> None:
        self._raw_transport_factory = raw_transport_factory
        self._owners: dict[_PhysicalEndpointKey, _EndpointBusOwner] = {}
        self._failed_shutdown_capabilities: set[EndpointBusCapability] = set()
        self._next_identity = 0
        self._external_endpoints: set[_PhysicalEndpointKey] = set()

    def reserve_external_endpoint(self, config: TransportConfig) -> Callable[[], None]:
        """Reserve a dedicated protocol client against inverter/discovery owners."""
        key = _endpoint_key(config)
        if key in self._owners or key in self._external_endpoints:
            raise EndpointOwnerInUseError("Endpoint is already owned")
        self._external_endpoints.add(key)
        released = False

        def release() -> None:
            nonlocal released
            if not released:
                released = True
                self._external_endpoints.discard(key)

        return release

    @property
    def raw_transport_factory(self) -> RawTransportFactory:
        """Return the registry's default raw-transport factory."""
        return self._raw_transport_factory

    def create_capability(
        self,
        config: TransportConfig,
        *,
        snapshot_enabled: bool = False,
        poll_interval_seconds: float = 5.0,
        raw_transport_factory: RawTransportFactory | None = None,
    ) -> EndpointBusCapability:
        """Create and retain raw transport behind the endpoint capability.

        ``raw_transport_factory`` overrides the registry's factory for this
        one capability. The registry is shared across config entries, while
        a factory handing out Home Assistant's shared Modbus units holds them
        for one entry, so the coordinator passes its own per call.
        """
        key = _endpoint_key(config)
        if key in self._external_endpoints:
            raise EndpointOwnerInUseError("Endpoint is reserved for a dedicated client")
        owner = self._owners.get(key)
        created_owner = owner is None
        if owner is not None and owner.status().state != _OwnerState.OPEN.value:
            raise EndpointOwnerClosingError("Endpoint owner is closing")
        if owner is None:
            self._next_identity += 1

            def terminal_callback() -> None:
                current = self._owners.get(key)
                if current is owner:
                    self._owners.pop(key, None)

            owner = _EndpointBusOwner(
                identity=self._next_identity,
                terminal_callback=terminal_callback,
            )
            self._owners[key] = owner
        snapshot_direct_eligible = config.transport_type in {
            TransportType.MODBUS_TCP,
            TransportType.MODBUS_SERIAL,
        }

        try:
            raw = (raw_transport_factory or self._raw_transport_factory)(config)
            return owner.add(
                raw,
                snapshot_enabled=snapshot_enabled,
                snapshot_direct_eligible=snapshot_direct_eligible,
                poll_interval_seconds=poll_interval_seconds,
                unit=config.unit_id,
            )
        except Exception:
            # A failed factory OR a rejected add (observer attach) must not
            # strand a newly created empty owner: no capability can ever
            # shut it down, so its stale endpoint key would block config-flow
            # discovery (EndpointOwnerInUseError) until Home Assistant
            # restarts.  An owner that pre-existed with live records is
            # untouched.
            if created_owner and self._owners.get(key) is owner and not owner._records:
                self._owners.pop(key, None)
            raise

    def create_discovery_capability(
        self, config: TransportConfig
    ) -> EndpointBusCapability:
        """Create an exclusive short-lived capability for config-flow discovery."""
        if _endpoint_key(config) in self._owners:
            raise EndpointOwnerInUseError("Endpoint is already owned")
        return self.create_capability(config)

    def validate_capability(
        self,
        candidate: object,
        *,
        serial: str | None = None,
        expected_config: TransportConfig | None = None,
    ) -> EndpointBusCapability | None:
        """Return a live local-bus capability owned by this registry."""
        if (
            not isinstance(candidate, EndpointBusCapability)
            or candidate.provenance is not LocalBusProvenance.LOCAL_BUS
            or (serial is not None and candidate.serial != serial)
            or expected_config is None
        ):
            return None
        if self._owners.get(_endpoint_key(expected_config)) is not candidate._owner:
            return None
        try:
            candidate._owner._open_record(candidate._token)
        except (EndpointCapabilityClosedError, EndpointOwnerClosingError):
            return None
        return candidate

    def is_retained_capability(self, candidate: object) -> bool:
        """Return whether this registry still retains the capability record."""
        return (
            isinstance(candidate, EndpointBusCapability)
            and candidate._owner in self._owners.values()
            and candidate._token in candidate._owner._records
        )

    async def async_shutdown_capabilities(
        self, capabilities: Collection[EndpointBusCapability]
    ) -> None:
        """Mark a capability set closing before awaiting terminal shutdown."""
        closing = tuple(capabilities)
        try:
            self.begin_shutdown_capabilities(closing)
        except BaseExceptionGroup:
            # Each capability's terminal shutdown below retries its pending
            # observer detach; the per-capability outcomes are authoritative.
            pass
        batch = asyncio.gather(
            *(capability.async_shutdown() for capability in closing),
            return_exceptions=True,
        )
        cancellation = await _await_settled(batch)
        failures: list[BaseException] = []
        for capability, result in zip(closing, batch.result(), strict=True):
            if isinstance(result, BaseException):
                self._failed_shutdown_capabilities.add(capability)
                failures.append(result)
            else:
                self._failed_shutdown_capabilities.discard(capability)
        if cancellation is not None:
            failures.insert(0, cancellation)
        if failures:
            raise BaseExceptionGroup("Endpoint shutdown failures", failures)

    def force_release_capabilities(
        self, capabilities: Collection[EndpointBusCapability]
    ) -> None:
        """Unconditionally drop records retained by a failed terminal close.

        UNLOAD-scoped last resort (codex round-3 MED): retention-for-retry
        is only coherent while something will later re-drive the retry —
        ``async_retry_failed_shutdowns`` runs only when the same endpoint is
        set up again.  After unload nothing does, so a failed terminal close
        would tombstone the owner in this HA-scoped registry with its raw
        transport (and a possibly open socket) retained indefinitely.  The
        terminal close was already attempted best-effort before this is
        called; dropping the record and owner releases every reference — a
        stale observer callback on the dropped raw is inert (``observe()``
        returns on a missing record) and the abandoned transport's socket is
        closed when the object is garbage collected.  Capabilities whose
        shutdown succeeded are no-ops here.
        """
        for capability in capabilities:
            self._failed_shutdown_capabilities.discard(capability)
            owner = capability._owner
            record = owner._records.pop(capability._token, None)
            if record is None:
                continue
            _LOGGER.warning(
                "Force-releasing endpoint capability after failed terminal close"
            )
            try:
                owner._remove_snapshot_state(record)
            except Exception:
                _LOGGER.debug(
                    "Observer detach rejected during force release; "
                    "dropped raw left with inert callback",
                    exc_info=True,
                )
            if not owner._records:
                owner._state = _OwnerState.CLOSED
                owner._terminal_callback()
            else:
                # The endpoint is shared: the failed terminal close flipped
                # the owner to CLOSING, which would strand every surviving
                # sharer behind EndpointOwnerClosingError with no retry path
                # (codex round-4 MED).  Only the released record's raw was
                # being closed — the survivors' raw transports were never
                # touched — so recompute the state exactly like a successful
                # per-record shutdown does.
                owner._state = (
                    _OwnerState.CLOSING
                    if any(candidate.closing for candidate in owner._records.values())
                    else _OwnerState.OPEN
                )

    async def async_retry_failed_shutdowns(
        self, configs: Collection[TransportConfig]
    ) -> None:
        """Retry retained terminal closures for the requested endpoints."""
        owners = {
            owner
            for config in configs
            if (owner := self._owners.get(_endpoint_key(config))) is not None
        }
        await self.async_shutdown_capabilities(
            tuple(
                capability
                for capability in self._failed_shutdown_capabilities
                if capability._owner in owners
            )
        )

    def begin_shutdown_capabilities(
        self, capabilities: Collection[EndpointBusCapability]
    ) -> None:
        """Close admission for a capability set without yielding.

        Every capability is processed best-effort; per-capability failures
        are aggregated instead of skipping the rest of the set.
        """
        failures: list[Exception] = []
        for capability in capabilities:
            try:
                capability._owner.begin_shutdown(capability._token)
            except Exception as error:
                failures.append(error)
        if failures:
            raise BaseExceptionGroup("Endpoint shutdown failures", failures)

    def set_snapshot_coverage(
        self,
        capabilities: Collection[EndpointBusCapability],
        *,
        enabled: bool,
    ) -> None:
        """Atomically remove lookup/data before direct coverage is lost."""
        failures: list[Exception] = []
        for capability in capabilities:
            try:
                capability._owner.set_snapshot_coverage(
                    capability._token, enabled=enabled
                )
            except Exception as error:
                failures.append(error)
        if failures:
            raise BaseExceptionGroup("Endpoint snapshot coverage failures", failures)

    async def async_wait_idle(self) -> None:
        await asyncio.gather(*(owner.wait_idle() for owner in self._owners.values()))

    @property
    def owner_count(self) -> int:
        return len(self._owners)

    @property
    def tombstone_count(self) -> int:
        return sum(
            owner.status().state == _OwnerState.CLOSING.value
            for owner in self._owners.values()
        )

    @property
    def active_task_count(self) -> int:
        return sum(owner.active_task_count for owner in self._owners.values())

    @property
    def snapshot_store_count(self) -> int:
        """Return a redacted retained-resource count for teardown health."""
        return sum(len(owner._snapshot_states) for owner in self._owners.values())


def get_endpoint_bus_registry(hass: Any) -> EndpointBusRegistry:
    """Return the single Home Assistant-scoped endpoint owner registry."""
    registry = hass.data.get(ENDPOINT_BUS_REGISTRY_DATA)
    if registry is None:
        registry = EndpointBusRegistry()
        hass.data[ENDPOINT_BUS_REGISTRY_DATA] = registry
    if not isinstance(registry, EndpointBusRegistry):
        raise RuntimeError("Endpoint bus registry has an unexpected type")
    return registry
