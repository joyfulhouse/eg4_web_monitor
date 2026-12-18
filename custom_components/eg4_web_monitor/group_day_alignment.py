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

- A member has *reset* when any of its daily balance counters falls below 90%
  of its value on the previous poll, the same ratio as
  ``_RESET_DETECTION_THRESHOLD`` in ``base_entity``.
- The first reset opens a rollover window. Every member that had a positive
  balance counter on the previous poll is *expected* to reset.
- While the window is open, every balance counter and the dependent
  consumption are withheld (``None``, published as unknown). Lifetime counters
  are untouched.
- The window closes once every expected member has reset. A reset member
  whose counters climb back to 90% of their pre-drop values was a glitch and
  stops counting as reset.
- History and windows older than ``MAX_HOLD`` are discarded. That bounds how
  long anything is withheld, and it keeps history from before a long outage
  from opening a window.

Callers skip polls whose group is not published (a lost or error-marked
member), so those values never become history.

Known blind spots: no history exists for the first poll after a restart, so
a restart inside a stagger publishes the mixed value. A membership change
starts new history. A stagger longer than ``MAX_HOLD`` (for example a member
clock an hour off) is published as before. A member that was idle at 0 and
records new-day energy before another member resets is indistinguishable from
one still on yesterday, so that window is held until ``MAX_HOLD``. A member
whose counter drops mid-day (for example a firmware restart clearing it) is
withheld for at most ``MAX_HOLD`` and then accepted.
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

# Staggered resets observed in production were seconds apart. The window
# leaves room for slow polls without letting one hold for long.
MAX_HOLD = 30 * 60

_LOGGER = logging.getLogger(__name__)


@dataclass
class _Window:
    opened_at: float
    expected: set[str]
    pre_drop: dict[str, dict[str, float]] = field(default_factory=dict)


@dataclass
class GroupDayState:
    """Per-group member history kept by the coordinator across polls."""

    history: dict[str, dict[str, float]] = field(default_factory=dict)
    updated_at: float | None = None
    window: _Window | None = None


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _dropped(previous: Mapping[str, float], current: Mapping[str, float]) -> bool:
    return any(
        before > 0 and key in current and current[key] < _RESET_RATIO * before
        for key, before in previous.items()
    )


def _recovered(pre_drop: Mapping[str, float], current: Mapping[str, float]) -> bool:
    positive = {key: value for key, value in pre_drop.items() if value > 0}
    return bool(positive) and all(
        key in current and current[key] >= _RESET_RATIO * value
        for key, value in positive.items()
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
    fresh = (
        state.updated_at is not None
        and now - state.updated_at <= MAX_HOLD
        and state.history.keys() == current.keys()
    )
    window = state.window
    if not fresh or (window is not None and now - window.opened_at > MAX_HOLD):
        window = None
    if fresh:
        for serial, values in current.items():
            previous = state.history[serial]
            if window is not None and serial in window.pre_drop:
                continue
            if _dropped(previous, values):
                if window is None:
                    window = _Window(
                        opened_at=now,
                        expected={
                            member
                            for member, before in state.history.items()
                            if any(value > 0 for value in before.values())
                        },
                    )
                window.pre_drop[serial] = dict(previous)
        # A lone reset member back at its pre-drop level was a glitch. Once a
        # second member has reset, it is a rollover and resets stay latched.
        if window is not None and len(window.pre_drop) == 1:
            ((serial, pre_drop),) = window.pre_drop.items()
            if _recovered(pre_drop, current[serial]):
                window.pre_drop.clear()
    if window is not None and (
        not window.pre_drop or window.expected <= window.pre_drop.keys()
    ):
        window = None

    if fresh:
        for serial, values in current.items():
            state.history[serial].update(values)
    else:
        state.history = {serial: dict(values) for serial, values in current.items()}
    state.updated_at = now
    state.window = window

    if window is not None:
        _LOGGER.debug(
            "Withholding group daily energy: %d of %d expected member(s) reset",
            len(window.pre_drop.keys() & window.expected),
            len(window.expected),
        )
        for key in (*BALANCE_KEYS, "consumption"):
            if key in sensors:
                sensors[key] = None
