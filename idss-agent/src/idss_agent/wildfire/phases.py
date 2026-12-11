"""Recovery phases, fixed before analysis (spec v0.3, accepted 2026-12-10)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Phase:
    id: str
    label: str
    start: date
    end: date


PHASES: tuple[Phase, ...] = (
    Phase("P1", "response", date(2021, 12, 30), date(2022, 1, 15)),
    Phase("P2", "early recovery", date(2022, 1, 16), date(2022, 2, 28)),
    Phase("P3", "rebuilding policy", date(2022, 3, 1), date(2022, 10, 31)),
    Phase("P4", "long-term", date(2023, 1, 1), date(2023, 12, 31)),
)
_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


def meeting_date(meeting: str) -> date:
    match = _DATE.match(meeting)
    if not match:
        raise ValueError(f"Meeting id has no leading date: {meeting!r}")
    return date(*(int(g) for g in match.groups()))


def phase_of(meeting: str) -> Phase:
    day = meeting_date(meeting)
    for phase in PHASES:
        if phase.start <= day <= phase.end:
            return phase
    raise ValueError(f"Meeting {meeting!r} falls in no phase")


def meetings_up_to(meetings: list[str], phase_id: str) -> list[str]:
    """Everything dated on or before the end of the phase: the replay's no-future-leakage rule."""
    end = next(p.end for p in PHASES if p.id == phase_id)
    return sorted(m for m in meetings if meeting_date(m) <= end)
