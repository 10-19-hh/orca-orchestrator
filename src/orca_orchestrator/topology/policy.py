"""Configurable limits of the tracked workspace: what is kept, how long it is shown, how much is stored.

None of these values is evidence about a session. Reaching one changes what is displayed or remembered; it never
ends a session. ``docs/studio-r2/LIFECYCLE_POLICY.md`` gives the reasons.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import timedelta


@dataclass(frozen=True)
class PresentationPolicy:
    dormant_misses: int = 3                             # complete listings in a row without the session, and
    dormant_after: timedelta = timedelta(seconds=60)    # this long since it was last observed
    stale_after: timedelta = timedelta(minutes=30)      # unobserved this long: shown as stale
    stale_listings: int = 10  # ... and this many answers that could not prove an absence: set apart (display only)

    def __post_init__(self) -> None:
        if min(self.dormant_misses, self.stale_listings) < 1 or min(self.dormant_after, self.stale_after) < timedelta(0):
            raise ValueError("presentation policy")


@dataclass(frozen=True)
class StoreLimits:
    """Upper bounds of the records one tracker keeps. What is observed now is never evicted; what does not fit is
    not admitted, and the document's ``capacity`` says how many."""

    sessions: int = 256
    dormant: int = 64       # of those: dormant or dismissed
    terminals: int = 512
    tabs: int = 512
    worktrees: int = 256
    repositories: int = 128
    aliases: int = 256      # merged provisional records
    places: int = 16        # panes remembered per session
    misses: int = 3         # complete listings without a terminal, tab, room or repository before it is dropped

    def __post_init__(self) -> None:
        for f in fields(self):
            value = getattr(self, f.name)
            if not isinstance(value, int) or isinstance(value, bool) or value < (0 if f.name == "dormant" else 1):
                raise ValueError(f.name)
