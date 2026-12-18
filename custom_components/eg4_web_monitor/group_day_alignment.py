"""Withhold parallel-group daily sums while members straddle a counter reset.

A locally summed group's daily counters are sums of its members' daily
counters. Members reset on their own clocks, so for a poll or more around
midnight one member can already read the new day's 0 while another still holds
yesterday's total. That mixed sum is a drop of more than 10%, which Home
Assistant's recorder counts as a meter reset, and the later drop to the real
new-day value counts as a second one. The intermediate value is added to the
statistics sum (#779).

Rollovers are tracked per member, not per counter, because a member's daily
counters all reset together while different members can carry different
flows (PV on one inverter, battery on another):

- A member has *reset* when each of its daily balance counters that was at
  least ``MIN_RESET_KWH`` on the previous poll fell below 90% of that value
  (the ratio of ``_RESET_DETECTION_THRESHOLD`` in ``base_entity``). A member
  with no counter that large has reset when each positive counter fell that
  far. One counter stepping down while the member's others hold is not a reset,
  and a near-zero counter that ticks up in the first new-day poll does not hide
  one.
- The first reset opens a rollover window. Every member with a positive
  balance counter on the previous poll is *expected* to reset. A counter the
  previous poll did not report counts at its current value.
- While the window is open, every balance counter and the dependent
  consumption are withheld (``None``, published as unknown). Lifetime counters
  are untouched. A member that has reset stays reset while it counts up again.
- The window closes once every expected member still in the group has reset,
  or ``MAX_HOLD`` after it opened.
- A reading is compared only while it is at most ``HISTORY_TTL`` old, so a
  counter that went unreported, or history from before an outage, cannot
  register a drop.

Callers skip polls whose group is not published (a lost or error-marked
member), so those values never become history.

Known blind spots: no history exists for the first poll after a restart, so
a restart inside a stagger publishes the mixed value. A stagger longer than
``MAX_HOLD`` (for example a member clock an hour off) publishes the mixed value
once the window ends. With a poll interval longer than ``MAX_HOLD``, the
window has expired by the poll where the last member's reset shows, so that
reset opens a second window and the group stays unknown one more poll. An expected member that resets without a drop this rule
sees (all of its counters below ``MIN_RESET_KWH`` with one ticking up in its
first new-day poll) holds the window to ``MAX_HOLD``, and if such a member
resets first no window opens. A member whose counters drop mid-day (for
example a firmware restart clearing them) withholds the group for at most
``MAX_HOLD``, after which the lower value is published.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import logging
import math
from time import monotonic
from typing import Any

from .energy_provenance import BALANCE_KEYS

_RESET_RATIO = 0.9

# Five times a daily counter's 0.1 kWh step. Counters below this are ignored
# when a member has a larger one, so a trickle cannot mask a reset.
MIN_RESET_KWH = 0.5

# Staggered resets observed in production were about ten seconds apart. A
# short window bounds what a misread drop can withhold.
MAX_HOLD = 3 * 60

# Longer than the slowest configurable poll (300 s) plus a missed poll.
HISTORY_TTL = 15 * 60

_LOGGER = logging.getLogger(__name__)


@dataclass
class _Window:
    opened_at: float
    expected: set[str]
    reset: set[str] = field(default_factory=set)


@dataclass
class GroupDayState:
    """Per-group member history kept by the coordinator across polls.

    ``history`` maps member serial to counter key to ``(value, seen_at)``.
    """

    history: dict[str, dict[str, tuple[float, float]]] = field(default_factory=dict)
    window: _Window | None = None


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _has_reset(previous: Mapping[str, float], current: Mapping[str, float]) -> bool:
    positive = {
        key: before for key, before in previous.items() if before > 0 and key in current
    }
    large = {key: before for key, before in positive.items() if before >= MIN_RESET_KWH}
    compared = large or positive
    return bool(compared) and all(
        current[key] < _RESET_RATIO * before for key, before in compared.items()
    )


def withhold_staggered_daily_resets(
    state: GroupDayState,
    sensors: dict[str, Any],
    members: Mapping[str, Mapping[str, Any]],
) -> None:
    """Blank group daily sums while members are on different counter days.

    Args:
        state: This group's history, updated in place.
        sensors: The group's sensor values, modified in place.
        members: Member serial to that member's sensor values, for a poll
            whose group will be published.
    """
    now = monotonic()
    current = {
        serial: {
            key: number
            for key in BALANCE_KEYS
            if (number := _number(member.get(key))) is not None
        }
        for serial, member in members.items()
    }
    previous = {
        serial: {
            key: value
            for key, (value, seen_at) in state.history.get(serial, {}).items()
            if now - seen_at <= HISTORY_TTL
        }
        for serial in current
    }

    window = state.window
    if window is not None and now - window.opened_at > MAX_HOLD:
        window = None
    for serial, values in current.items():
        if window is not None and serial in window.reset:
            continue
        if _has_reset(previous[serial], values):
            if window is None:
                window = _Window(
                    opened_at=now,
                    expected={
                        member
                        for member, before in previous.items()
                        if any(
                            value > 0 for value in (current[member] | before).values()
                        )
                    },
                )
            window.reset.add(serial)
    if window is not None:
        window.expected &= current.keys()
        if window.expected <= window.reset:
            window = None

    state.history = {
        serial: {
            **{
                key: reading
                for key, reading in state.history.get(serial, {}).items()
                if key in previous[serial]
            },
            **{key: (value, now) for key, value in values.items()},
        }
        for serial, values in current.items()
    }
    state.window = window

    if window is not None:
        _LOGGER.debug(
            "Withholding group daily energy: %d of %d expected member(s) reset",
            len(window.reset & window.expected),
            len(window.expected),
        )
        for key in (*BALANCE_KEYS, "consumption"):
            if key in sensors:
                sensors[key] = None
