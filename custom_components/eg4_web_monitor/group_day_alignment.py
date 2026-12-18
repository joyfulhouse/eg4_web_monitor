"""Withhold parallel-group daily sums while members straddle a counter reset.

A group's daily counters are sums of its members' daily counters. Members
reset on their own clocks, so for a poll or more around midnight one member
can already read the new day's 0 while another still holds yesterday's total.
That mixed sum is a drop of more than 10%, which Home Assistant's recorder
counts as a meter reset, and the later drop to the real new-day value counts
as a second one. The intermediate value is added to the statistics sum.

The group value is withheld (``None``, published as unknown) while at least
one member has reset and another has not. Members are compared with the
values behind the group's last published sum, using the recorder's 10%
reset threshold. A member whose counter was 0 has nothing to reset.

Known blind spots: nothing is known before the first published sum (startup
near midnight), and a membership change starts a new reference. A member
whose counter drops mid-day (for example a firmware restart clearing it)
keeps the group withheld until the members agree again, which can be the next
rollover: unknown is preferred to a recorder reset that double-counts, the
same trade-off as the missing-member gap (#619). Lifetime counters never
reset at midnight and are not checked.
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping
import logging
from typing import Any

from .energy_provenance import BALANCE_KEYS

# HA's recorder treats a drop of more than 10% as a meter reset. This matches
# ``_RESET_DETECTION_THRESHOLD`` in ``base_entity``.
_RESET_RATIO = 0.9

_LOGGER = logging.getLogger(__name__)

GroupDayReferences = MutableMapping[str, dict[str, float]]


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def withhold_staggered_daily_resets(
    references: GroupDayReferences,
    sensors: dict[str, Any],
    members: Mapping[str, Mapping[str, Any]],
) -> None:
    """Blank group daily sums whose members are on different counter days.

    Args:
        references: Per-group state kept by the coordinator across polls,
            mapping each daily key to the member values behind its last
            published sum. Updated in place.
        sensors: The group's sensor values, modified in place.
        members: Member serial to that member's sensor values.
    """
    for key in BALANCE_KEYS:
        values = {
            serial: _number(member.get(key)) for serial, member in members.items()
        }
        current: dict[str, float] = {
            serial: value for serial, value in values.items() if value is not None
        }
        if sensors.get(key) is None or len(current) != len(values) or not current:
            # Already withheld for a missing member: keep the last reference.
            continue
        reference = references.get(key)
        if reference is not None and reference.keys() == current.keys():
            reset = {
                serial
                for serial, value in current.items()
                if value < _RESET_RATIO * reference[serial]
            }
            pending = {
                serial
                for serial, previous in reference.items()
                if previous > 0 and serial not in reset
            }
            if reset and pending:
                _LOGGER.debug(
                    "Withholding group %s: %d member(s) reset, %d not yet",
                    key,
                    len(reset),
                    len(pending),
                )
                sensors[key] = None
                sensors["consumption"] = None
                continue
        references[key] = current
