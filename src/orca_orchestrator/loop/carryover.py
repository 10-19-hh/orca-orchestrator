"""Approvals and unapproved work across sessions (``approvals`` of loop-state@1).

A recorded pass says that the checks passed. It does not say who produced the code or whether a
person approved it. Inside one session ``tasks_started`` and ``approved`` keep that apart, but
``loop start`` begins a new state, and then a Worker's unapproved task looked the same as a
result the person recorded with their own ``verify``.

:func:`fold` therefore turns the ending session into one record per task it sent or approved::

    {"task", "results", "session", "approved", "basis", "review", "pending", "runs"}

* ``basis``: HEAD, plan and allowlist definitions of the *latest* approval of that session. An
  approval of an earlier task is history of its version (docs/store.md); what the person accepted
  last is the state the next session has to find again.
* ``review``: cross review only, the reviewed candidate of that approval.
* ``pending``: what waited for the person when the session ended or was reset: enough to ask
  again about exactly the same target, without a Worker.
* ``runs``: the Worker runs of the task this state knows: ``{"last", "known"}``, attempt IDs.

The records belong to a results file, because that is where "verified" is read from. Other state
folders can work on the same one, and what they send is not in this state. What they share is the
execution record next to the results (handoff@1) and the worktree's ``holder.json``; :func:`sends`
reads both. An approval or a waiting target counts only while every run found there is one it
already knew (:meth:`Sends.gap`). Run IDs are compared, never times or positions in the file: two
runs can start in the same second, and the commit alone does not change when a Worker runs again
without a new one.

A task without a record is looked up there too. When no Worker was sent for it either, the pass is
one the person recorded themselves, which a single-provider session goes on accepting. Nothing here
decides anything; ``engine`` does.
"""

from __future__ import annotations

import copy
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..tasks.handoff import Attempt, last_attempts, read_attempts, worker_sent
from . import worktree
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


# --- which Worker runs there are -----------------------------------------------------------


class Unproven(Exception):
    """The shared records cannot be read, so nobody can tell which Worker run of a task is the latest."""


def _ids(attempts: tuple[Attempt, ...], task: str) -> list[str]:
    return [a.attempt_id for a in attempts if a.task == task and worker_sent(a)]


@dataclass(frozen=True)
class Sends:
    """The Worker runs recorded for a results file, whichever state folder sent them."""

    attempts: tuple[Attempt, ...]
    lost: str | None = None  # the worktree's last send for these results, when the execution record lacks it

    def of(self, task: str) -> dict[str, Any]:
        """The ``runs`` of an approval that is asked for now."""

        ids = _ids(self.attempts, task)
        return {"last": ids[-1] if ids else None, "known": [*ids, *([self.lost] if self.lost else [])]}

    def upto(self, task: str, run: str) -> dict[str, Any]:
        """``runs`` for an approval stored without them by an older version, when it is known to be about ``run``."""

        ids = _ids(self.attempts, task)
        return {"last": run, "known": ids[:ids.index(run) + 1] if run in ids else [run]}

    def gap(self, task: str, runs: dict[str, Any]) -> str | None:
        """Why something that knew only ``runs`` may not be about the task's latest run; None when it is."""

        ids = _ids(self.attempts, task)
        newer = [i for i in ids if i not in runs["known"]]
        if newer:
            return f"그 뒤에 이 상태 폴더가 모르는 Worker 실행이 있음 ({', '.join(newer)})"
        if self.lost and self.lost not in runs["known"]:
            return f"이 worktree의 마지막 전송({self.lost})이 실행 기록에 없음"
        if runs["last"] and runs["last"] not in ids:
            return f"그 Worker 실행({runs['last']})이 실행 기록에 없어 마지막 실행인지 확인할 수 없음"
        return None

    def last(self, task: str) -> Attempt | None:
        """The task's last attempt of any kind: what has to have ended before anyone judges its result."""

        return last_attempts(self.attempts).get(task)


def sends(st: LoopState) -> Sends:
    try:  # first: a send is in the execution record before it is named here, so one that starts now is not "lost"
        last = worktree.last_send(Path(st.session.repo))
    except worktree.WorktreeHeld as exc:
        raise Unproven(str(exc)) from None
    attempts, error = read_attempts(Path(st.session.results))
    if error is not None:
        raise Unproven(f"실행 기록을 읽을 수 없음 ({error})")
    lost = last is not None and same_results(last[0], st.session.results) and all(a.attempt_id != last[1] for a in attempts)
    return Sends(attempts, last[1] if lost else None)


def runs_of(st: LoopState, task: str) -> dict[str, Any] | None:
    """The runs of ``task`` this session's own approval or send knows."""

    return _get(st, "runs", {}).get(task)


def overtaken(st: LoopState, known: Sends) -> dict[str, str]:
    """Approvals this state counts on that are not about the task's latest Worker run: {task: why}."""

    kept = {r["task"]: r.get("runs") for r in _get(st, "earlier", [])
            if r["task"] in standing(st) and same_results(r["results"], st.session.results)}
    kept.update({t: runs_of(st, t) for t in st.approved})
    return {t: why for t, runs in kept.items() if runs and (why := known.gap(t, runs))}


# --- during a session ---------------------------------------------------------------------


def _drop(st: LoopState, tasks: list[str]) -> None:
    """``tasks`` are no longer approved in this session."""

    st.approved = [t for t in st.approved if t not in tasks]
    if any(t in tasks for t in standing(st)):
        book(st)["standing"] = [t for t in standing(st) if t not in tasks]


def sent(st: LoopState, task: str, head: str, run: str, *, first: bool) -> None:
    """A Worker gets ``task`` now: an approval of it, or what waited for one, was about an older run.

    ``first``: its first instruction, so ``head`` is where the task started from. ``run``: the attempt that
    was just claimed for it. What it starts from includes every earlier run, so those are known from here on.
    """

    own = book(st)
    _drop(st, [task])
    attempts, _ = read_attempts(Path(st.session.results))
    own["runs"] = {**_get(st, "runs", {}), task: {"last": run, "known": [*dict.fromkeys([*_ids(attempts, task), run])]}}
    if task in redo(st):
        own["redo"] = [t for t in redo(st) if t != task]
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
            _drop(st, ask["tasks"])  # an approval that a newer run overtook
        return
    waiting = _pending(st)
    if waiting is not None:
        own = book(st)
        others = [r for r in own.get("earlier", [])
                  if r["task"] != st.task or not same_results(r["results"], st.session.results)]
        own["earlier"] = [*others, _record(st, st.task, pending=waiting, runs=runs_of(st, st.task))]


def withdraw(st: LoopState) -> None:
    """The latest approval of a cross review no longer applies."""

    st.task = st.last_approval["task"]
    _drop(st, [st.task])


# --- between sessions -----------------------------------------------------------------------


def _record(st: LoopState, task: str, *, approved: bool = False, basis=None, review=None, pending=None, runs=None) -> dict:
    return {"task": task, "results": st.session.results, "session": st.session.session_id, "approved": approved,
            "basis": basis, "review": review, "pending": pending, "runs": copy.deepcopy(runs)}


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
        mine[task] = _record(st, task, approved=True, basis=_get(st, "basis"), review=copy.deepcopy(review) or None,
                             runs=runs_of(st, task) if task in st.approved else before and before.get("runs"))
    waiting = _pending(st)
    for task in dict.fromkeys(st.tasks_started):
        if task not in st.approved and task not in mine:
            mine[task] = _record(st, task, pending=waiting if waiting and st.task == task else None, runs=runs_of(st, task))
    return [*others, *mine.values()]


def unsettled(st: LoopState, tasks: list[str], known: Sends, stored_run: Callable[[str], str | None]) -> list[dict[str, Any]]:
    """What is known about those of ``tasks`` that this session did not settle itself, in the order of ``tasks``.

    Nothing for a pass no Worker made, for a task this session sent and did not approve (it goes out again),
    and for an approval of this session that is about the latest run. Each record gets ``why``: None, or why
    a newer run than the one it is about has to be assumed. Then nothing of it is used, as if never approved.

    A record or approval without ``runs`` comes from an older version. ``stored_run`` may still name the run that
    was approved; otherwise it is unknown what the approval was for, and the person is asked again.
    A task without a record was sent by a version without ``approvals`` or from another state folder. The events
    may show an approval, but not what it was for, so such a record never has a ``basis``.
    """

    earlier = {r["task"]: r for r in _get(st, "earlier", []) if same_results(r["results"], st.session.results)}
    events = {e["task"]: e["kind"] for e in st.events if e.get("kind") in ("dispatch", "approved") and e.get("task")}
    found = []
    for task in tasks:
        if task in st.approved:
            r = _record(st, task, approved=True, basis=_get(st, "basis"), runs=runs_of(st, task))
        elif task in st.tasks_started:
            continue
        elif task in earlier:
            r = earlier[task]
        elif known.of(task)["known"]:
            found.append({**_record(st, task, approved=events.get(task) == "approved"), "session": None, "why": None})
            continue
        else:
            continue
        run = r["pending"]["attempt"] if r["pending"] else stored_run(task) if r["approved"] else None
        runs = r.get("runs") or (known.upto(task, run) if run else None)
        why = known.gap(task, runs) if runs else None
        if why:
            r = {**r, "approved": False, "basis": None, "review": None, "pending": None}
        elif r["approved"] and not runs:
            r = {**r, "basis": None, "review": None}
        elif task in st.approved:
            continue
        found.append({**r, "runs": runs, "why": why})
    return found


def unapproved(st: LoopState) -> list[str]:
    """For ``loop status``: the tasks sent for the session's results file whose latest run nobody approved here."""

    if st.session is None:
        return []
    lines = [f"{r['task']} (세션 {r['session']})" for r in fold(st)
             if not r["approved"] and same_results(r["results"], st.session.results)]
    try:
        return [*lines, *(f"{task} ({why})" for task, why in overtaken(st, sends(st)).items())]
    except Unproven as exc:
        return [*lines, f"확인할 수 없음 ({exc})"] if st.approvals or st.approved else lines
