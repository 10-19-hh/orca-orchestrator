"""``loop-summary@1``: the part of the loop state that can be shared (M6-R1, M6-R2).

Only the phase and two counts. Paths, accounts, models, task and run IDs, events, notes and
review findings stay out because the document is built from these four keys, not by removing
fields from loop-state@1: a field added to the state later is not shared by default.
"""

from __future__ import annotations

from typing import Any

from .state import LoopState, Phase

SUMMARY_SCHEMA = "orca-orchestrator/loop-summary@1"


def summary_document(st: LoopState) -> dict[str, Any]:
    """The shareable summary of ``st``, which is only read. Without a session: idle, 0 and 0."""

    phase, started, approved = Phase.IDLE, 0, 0
    if st.session is not None:
        # tasks, not entries: a task approved again after its code changed is listed twice in ``approved``
        phase, started, approved = st.phase, len(set(st.tasks_started)), len(set(st.approved))
    return {"schema": SUMMARY_SCHEMA, "phase": phase.value, "started_count": started, "approved_count": approved}
