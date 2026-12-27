"""Approvals and unapproved work across sessions (``approvals`` of loop-state@1).

A recorded pass says that the checks passed. It does not say who produced the code or whether a
person approved it. Inside one session ``tasks_started`` and ``approved`` keep that apart, but
``loop start`` begins a new state, and then a Worker's unapproved task looked the same as a
result the person recorded with their own ``verify``.

:func:`fold` therefore turns the ending session into one record per task it sent or approved::

    {"task", "results", "session", "approved", "basis", "review", "pending"}

* ``basis``: HEAD, plan and allowlist definitions of the *latest* approval of that session. An
  approval of an earlier task is history of its version (docs/store.md); what the person accepted
  last is the state the next session has to find again.
* ``review``: cross review only, the reviewed candidate of that approval.
* ``pending``: what waited for the person when the session ended or was reset: enough to ask
  again about exactly the same target, without a Worker.

The records belong to a results file, because that is where "verified" is read from. A task without
a record is looked up in the execution record next to that file (:func:`unrecorded`). When no Worker
was sent for it either, the pass is one the person recorded themselves, which a single-provider
session goes on accepting. Nothing here decides anything; ``engine`` does.
"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

from ..tasks.handoff import RunEnd, read_attempts
from ..tasks.worker_runs import EXECUTOR_WORKER
from .cross_review import sha
from .state import PENDING_FIELDS, LoopState, Phase


def book(st: LoopState) -> dict[str, Any]:
    """The state's ``approvals``, created when missing (an empty one is not stored)."""

    if st.approvals is None:
        st.approvals = {}
    return st.approvals


def _get(st: LoopState, key: str, default: Any = None) -> Any:
    return (st.approvals or {}).get(key, default)


def standing(st: LoopState) -> list[str]:
    """Tasks approved in earlier sessions whose approval was found to apply in this one."""

    return _get(st, "standing", [])


def redo(st: LoopState) -> list[str]:
    """Tasks of earlier sessions the person did not approve when asked in this one (``loop reset``)."""

    return _get(st, "redo", [])


def asking(st: LoopState) -> dict[str, Any] | None:
    """Set while ``approval_pending`` is about an earlier session's work.

    ``target`` None: the same target as then, with its HANDOFF and Orca run. Otherwise the digest
    (:func:`evidence`) of the local results the person is asked about.
    """

    return _get(st, "asking")


def same_results(a: str | Path, b: str | Path) -> bool:
    return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))


def position(head: str, plan_digest: str, view) -> dict[str, Any]:
    """What an approval is bound to across sessions."""

    context = view.checks
    listed = [[tp.task.task_id, cp.check.check_id, context.check_digest(tp.task, cp.check)]
              for tp in view.progress.tasks for cp in tp.checks if context.covers(cp.check.check_id)] if context else []
    return {"head": head, "plan": plan_digest, "checks": sha(listed) if listed else None}


def evidence(view, where: dict[str, Any], tasks: list[str]) -> str:
    """The digest of what a person is asked about when no HANDOFF belongs to the current code."""

    results = [[t, [[cp.check.check_id, cp.state.value, cp.result and [
        cp.result.outcome.value, cp.result.exit_code, cp.result.evidence, cp.result.check_digest,
        cp.result.source_digest, cp.result.git_head]] for cp in view.progress.task(t).checks]] for t in tasks]
    return sha([where, view.source.digest if view.source else None, results])


# --- during a session ---------------------------------------------------------------------


def sent(st: LoopState, task: str, head: str, *, first: bool) -> None:
    """A Worker gets ``task`` now: an approval of it, or what waited for one, was about an older run.

    ``first``: its first instruction, so ``head`` is where the task started from.
    """

    own = book(st)
    st.approved = [t for t in st.approved if t != task]
    if task in standing(st):
        own["standing"] = [t for t in standing(st) if t != task]
    if "earlier" in own:
        own["earlier"] = [r for r in own["earlier"]
                          if r["task"] != task or not same_results(r["results"], st.session.results)]
    if first:
        own["start"] = {"task": task, "head": head}


def set_aside(st: LoopState) -> None:
    """``loop reset``: what waited for approval can be asked again by a later session, not by this one."""

    ask = asking(st)
    if ask is not None:
        if not ask["again"]:
            own = book(st)
            own["redo"] = [*redo(st), *(t for t in ask["tasks"] if t not in redo(st))]
        return
    waiting = _pending(st)
    if waiting is not None:
        own = book(st)
        others = [r for r in own.get("earlier", [])
                  if r["task"] != st.task or not same_results(r["results"], st.session.results)]
        own["earlier"] = [*others, _record(st, st.task, pending=waiting)]


def withdraw(st: LoopState) -> None:
    """The latest approval of a cross review no longer applies."""

    st.task = st.last_approval["task"]
    st.approved = [t for t in st.approved if t != st.task]
    if st.task in standing(st):
        book(st)["standing"] = [t for t in standing(st) if t != st.task]


# --- between sessions -----------------------------------------------------------------------


def _record(st: LoopState, task: str, *, approved: bool = False, basis=None, review=None, pending=None) -> dict:
    return {"task": task, "results": st.session.results, "session": st.session.session_id, "approved": approved,
            "basis": basis, "review": review, "pending": pending}


def _pending(st: LoopState) -> dict[str, Any] | None:
    """What ``approval_pending`` was about; ``loop stop`` leaves it in the state."""

    if asking(st) is not None or st.phase not in (Phase.APPROVAL_PENDING, Phase.STOPPED) or st.task is None:
        return None
    if not (st.verified_target or (st.candidate and st.review_hash)):
        return None
    start = _get(st, "start")
    return {**{name: copy.deepcopy(getattr(st, name)) for name in PENDING_FIELDS},
            "provider": st.session.provider, "start": start["head"] if start and start["task"] == st.task else None}


def fold(st: LoopState) -> list[dict[str, Any]]:
    """The records the next session starts with."""

    records = copy.deepcopy(_get(st, "earlier", []))
    if st.session is None:
        return records
    mine = {r["task"]: r for r in records if same_results(r["results"], st.session.results)}
    others = [r for r in records if mine.get(r["task"]) is not r]
    for task in dict.fromkeys([*standing(st), *st.approved]):
        before = mine.get(task)
        if before is not None and before["approved"] and not st.approved:
            continue  # nothing was approved after it: what it was bound to still counts
        review = st.last_approval if st.session.providers else before and before["review"]
        mine[task] = _record(st, task, approved=True, basis=_get(st, "basis"), review=copy.deepcopy(review) or None)
    waiting = _pending(st)
    for task in dict.fromkeys(st.tasks_started):
        if task not in st.approved and task not in mine:
            mine[task] = _record(st, task, pending=waiting if waiting and st.task == task else None)
    return [*others, *mine.values()]


def unrecorded(st: LoopState, tasks: list[str]) -> list[dict[str, Any]]:
    """Records for those of ``tasks`` that a Worker was sent for, when the state does not know them.

    Written by a version without ``approvals``, or sent from another state folder: the execution
    record next to the results file (handoff@1) still has the Worker's attempt. The events may show
    an approval, but not what it was for, so such a record never has a ``basis``: the person is asked.
    """

    attempts, error = read_attempts(Path(st.session.results))
    workers = {a.task for a in attempts if a.executor.split(":")[0] == EXECUTOR_WORKER
               and any(run.end is not RunEnd.NOT_STARTED for run in a.runs)}
    last = {e["task"]: e["kind"] for e in st.events if e.get("kind") in ("dispatch", "approved") and e.get("task")}
    return [{**_record(st, task, approved=last.get(task) == "approved"), "session": None}
            for task in tasks if task in workers or error is not None]


def unapproved(st: LoopState) -> list[dict[str, Any]]:
    """Records of tasks sent for the session's results file that nobody approved, for ``loop status``."""

    if st.session is None:
        return []
    return [r for r in fold(st) if not r["approved"] and same_results(r["results"], st.session.results)
            and r["task"] not in st.approved]
