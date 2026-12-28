"""The loop's step machine (M1-3, M1-5 … M1-8).

::

    idle ──pick task──▶ dispatching ──worker-start ready──▶ waiting_handoff
      ▲                    │ refused: blocked · unknown: reconcile   │ HANDOFF valid + Worker exited
      │                                                              ▼
    approve ◀── approval_pending ◀──checks pass── verifying ──fail──▶ one remediation (round 2)
                                                                     └─ second failure: blocked

Rules kept from the plan (MVP_PLAN §2, M1):

* The intent to send is stored before ``worker-start`` runs. A process that
  restarts in ``dispatching`` cannot know whether Orca got the start, so it
  goes to ``reconcile`` and never sends again by itself.
* A HANDOFF file is a report, not evidence. The task counts as passed only when
  the local checks pass on the commit the HANDOFF names, that commit is the
  current HEAD, the tree has no uncommitted changes and no protected path
  changed.
* A timeout, a Worker that ends without a HANDOFF or a HANDOFF that cannot be
  read is not completion: ``reconcile`` or ``blocked`` for the person.
* The person approves each task (``loop approve``). Nothing is merged or pushed.
* With ``loop start --checks`` the session's allowlist (check-allowlist@1) is
  read again by every step that judges or runs checks (pick, verify, recheck,
  approve), and the same registry goes to inspect, the claim and verify. A task
  with a check that is neither built in nor listed, or with a listed check
  whose person approval (check-approval@1) is missing or no longer matches the
  definition or executable, stops in ``blocked`` before anything is sent. The
  loop only reads the approval record.
* On the SQLite backend (``store.db``, M3-3) each worker-start is also a run in
  the store (``store.runs``), changed in the same transaction as the loop state.
  ``run`` first compares the store's active runs with Orca (:meth:`Loop._recover`).
  ``self._runs`` is None on loop-state.json, where none of this applies.
* The session's time cap and the usage observation are checked again by the send
  itself (:meth:`Loop._refuse_now`), after every commit that comes before it. A
  refusal there is stored as a start that never reached Orca.
* A worktree has one state folder with unfinished work (``loop.worktree``).
* A passing cross review is not an approval and does not prove that two models
  ran: ``approve`` also needs what the person checked about the models.
* Neither is the end of a session. What a session sent and what the person approved
  goes on into the next one (``loop.carryover``), which asks before it sends anything
  that follows (:meth:`Loop._earlier`).
* An approval is about one Worker run. Another state folder may have sent the task again since,
  also without a new commit: every pick, send and approval compares the runs an approval knew
  with the shared execution record. When that cannot be read, nothing goes on.
"""

from __future__ import annotations

import copy
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

from ..orca.adapter import OrcaCliAdapter
from ..orca.errors import OrcaAdapterError
from ..orca.workers import (
    StartDisposition,
    WorkerObservation,
    WorkerPhase,
    WorkerStartReceipt,
    WorkerStartRequest,
    is_run_id,
    worker_start_args,
)
from ..tasks.checks import APPROVAL_TEXT, CheckConfigError, CheckRegistry, load_registry
from ..tasks.codebase import code_basis
from ..tasks.contract import Outcome, Task
from ..tasks.flow import check_context, inspect, plan_fingerprint
from ..tasks.handoff import ClaimRefused, ProbeState, claim_task, confirm_stopped, read_attempts, last_attempts, _unresolved
from ..tasks.paths import tool_files
from ..tasks.progress import CheckState, TaskState
from ..tasks.review import load_review
from ..tasks.verification import (
    SUPPORTED_CHECKS,
    VerificationNotCompleted,
    VerificationNotRecorded,
    VerificationSetupError,
    VerificationTimedOut,
    load_plan,
    verify,
)
from ..tasks.worker_runs import WORKER_CHECK, Send, SendRefused, WorkerProbe, record_worker_start
from .providers import ADAPTERS
from . import carryover, cross_review, gate, scheduler, verification_retry, worktree
from .instructions import build_instruction
from .state import (
    HUMAN_PHASES,
    WAIT_PHASES,
    NOTIFICATIONS_FILE,
    LoopState,
    Phase,
    Session,
    StateBackend,
    StateError,
    locked_backend,
    select_backend,
)
from .worker_handoff import HANDOFF_DIR, HandoffInvalid, HandoffStatus, read_worker_handoff

DEFAULT_POLL_SECONDS = 15.0
DEFAULT_WORKER_TIMEOUT_MINUTES = 90
DEFAULT_EXIT_GRACE_MINUTES = 15
OUTPUT_TAIL_LINES = 30
CHANGED_TARGET = "검증한 HEAD, 작업 트리, HANDOFF, 계획 또는 검증 입력이 일치하지 않아 승인하지 않음"
TIMEOUT_HINT = "제한 시간은 loop start --check-timeout-minutes로 정함"

# SQLite backend: the run state a stop for the person means, unless the caller names another.
RUN_AT_STOP = {Phase.BLOCKED: "blocked", Phase.RECONCILE: "reconcile", Phase.APPROVAL_PENDING: "approval_pending"}
# The run state each phase between two commands goes with.
RUN_IN_PHASE = {Phase.DISPATCHING: "dispatching", Phase.WAITING: "running", Phase.VERIFYING: "verifying"}


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


class LoopRefused(Exception):
    """A loop command was refused before it changed anything."""


def print_notify(kind: str, text: str) -> None:
    print(f"\a[{kind}] {text}", flush=True)


@dataclass
class Loop:
    home: Path
    adapter: OrcaCliAdapter
    send: Send  # worker-start argv tail -> CommandResult
    cwd: Path = field(default_factory=Path.cwd)
    environ: Mapping[str, str] | None = None
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    sleep: Callable[[float], None] = time.sleep
    notify: Callable[[str, str], None] = print_notify
    verify_fn: Callable = verify
    poll_seconds: float = DEFAULT_POLL_SECONDS
    worker_timeout: timedelta = timedelta(minutes=DEFAULT_WORKER_TIMEOUT_MINUTES)
    exit_grace: timedelta = timedelta(minutes=DEFAULT_EXIT_GRACE_MINUTES)
    log: Callable[[str], None] = lambda line: print(line, flush=True)
    backend: StateBackend | None = None  # None: chosen per command from the state folder (select_backend)
    _active: StateBackend | None = field(default=None, init=False, repr=False)
    _runs: Any = field(default=None, init=False, repr=False)  # store.runs.RunLedger while a store is open
    _fresh: WorkerObservation | None = field(default=None, init=False, repr=False)  # recovery's answer, used once

    # --- the state backend ---------------------------------------------------------------

    def state_backend(self) -> StateBackend:
        """Where this command keeps the state: ``store.db`` in the state folder, else loop-state.json."""

        return self.backend if self.backend is not None else select_backend(self.home)

    @contextmanager
    def _writing(self) -> Iterator[StateBackend]:
        """Holds the backend's writer lock (loop.lock, and the store's for SQLite) for one command.

        The backend is chosen after loop.lock is taken: until then import-store may still finish.
        """

        with self._locked() as (backend, runs):
            self._active, self._runs, self._fresh = backend, runs, None
            if runs is not None:
                runs.now = self.now
            try:
                yield backend
            finally:
                self._active = self._runs = self._fresh = None

    @contextmanager
    def _locked(self) -> Iterator[tuple[StateBackend, Any]]:
        if self.backend is None:
            with locked_backend(self.home) as opened:
                yield opened
        else:
            with self.backend.writer() as runs:
                yield self.backend, runs

    # --- paths from the session ---------------------------------------------------------

    def _paths(self, st: LoopState) -> tuple[Path, Path, Path]:
        s = st.session
        return Path(s.plan), Path(s.results), Path(s.repo)

    def _exclude(self, st: LoopState) -> tuple[Path, ...]:
        plan, results, repo = self._paths(st)
        handoffs = tuple((repo / HANDOFF_DIR).glob("*.json")) if (repo / HANDOFF_DIR).is_dir() else ()
        allowlist = CheckRegistry(Path(st.session.checks), {}).own_files() if st.session.checks else ()
        return (*tool_files(plan, results), *handoffs, *allowlist)

    def _registry(self, st: LoopState) -> CheckRegistry | None:
        """The session's allowlist read now (raises CheckConfigError); None for a session without --checks."""

        return load_registry(st.session.checks) if st.session and st.session.checks else None

    @staticmethod
    def _check_problems(task: Task, registry: CheckRegistry | None, context) -> list[str]:
        """Why the task's checks cannot all run automatically; empty when every one can."""

        listed = (lambda cid: registry is not None and registry.get(cid) is not None)  # noqa: E731
        problems = []
        unsupported = [c.check_id for c in task.checks if not listed(c.check_id) and c.check_id not in SUPPORTED_CHECKS]
        if unsupported:
            problems.append(f"자동 실행할 수 없는 검증 조건 {', '.join(unsupported)}")
        for c in task.checks:
            if not listed(c.check_id):
                continue
            current = context.current.get(c.check_id) if context is not None else None
            if current is None or not current.approved:
                why = APPROVAL_TEXT[current.approval] if current is not None else "승인 상태를 확인할 수 없음"
                problems.append(f"검증 명령 {c.check_id}: {why}")
        return problems

    def _blocked_by_checks(self, st: LoopState, task: Task, registry: CheckRegistry | None, context) -> bool:
        problems = self._check_problems(task, registry, context)
        if not problems:
            return False
        if registry is None:  # the message a session without --checks always gave
            self._human(st, Phase.BLOCKED, f"{task.task_id}: {problems[0]}")
            return True
        self._human(st, Phase.BLOCKED,
                    f"{task.task_id}: Worker에 보내기 전에 멈춤 · " + "; ".join(problems) +
                    f" · 사람이 python -m orca_orchestrator.checks --checks {registry.path} --approve ID로 "
                    "확인·승인한 뒤 loop reset --note")
        return True

    def _probe(self) -> WorkerProbe:
        return WorkerProbe(self.adapter.worker_show)

    # --- recording ------------------------------------------------------------------------

    def _save(self, st: LoopState, step: Callable[[], None] | None = None) -> None:
        """SQLite: ``step`` (changes to runs) is made in the transaction that stores the loop state."""

        if self._runs is not None and step is not None:
            self._runs.with_next_save(step)
        (self._active or self.state_backend()).save(st, iso(self.now()))
        if self._runs is not None and self._runs.steps_waiting:
            raise StateError("run 변경이 loop 상태와 함께 저장되지 않음")

    def _run_to(self, st: LoopState, to: str | None, reason: str, **columns) -> None:
        """Moves the current worker-start's run; nothing to do without a store or once the run ended."""

        if self._runs is None or to is None or st.attempt is None:
            return
        run = self._runs.find(st.attempt)
        if run is None or not run.active or run.state == to:
            return
        if to == "reconcile" and run.state in ("timeout", "lost", "stop_unknown"):
            return  # already waiting for a person, with a more exact reason
        self._runs.transition(run.id, to, reason, **columns)

    def _stop_at(self, st: LoopState, phase: Phase, text: str, run: str | None = None, **columns) -> None:
        st.phase, st.message = phase, text
        st.event(iso(self.now()), phase.value, text)
        self._save(st, lambda: self._run_to(st, run or RUN_AT_STOP.get(phase), text, **columns))

    def _human(self, st: LoopState, phase: Phase, text: str, run: str | None = None, **columns) -> None:
        self._stop_at(st, phase, text, run, **columns)
        self._announce(st)

    def _announce(self, st: LoopState) -> None:
        phase, text = st.phase, st.message
        label = f"{phase.value} · {st.task}" if st.task else phase.value
        self.notify(label, text)
        try:
            with (self.home / NOTIFICATIONS_FILE).open("a", encoding="utf-8") as f:
                f.write(f"{iso(self.now())}\t{label}\t{text}\n")
        except OSError:
            pass

    def _note(self, st: LoopState, kind: str, text: str) -> None:
        st.event(iso(self.now()), kind, text)
        self.log(f"[{kind}] {st.task or '-'} r{st.round}: {text}")

    # --- running -------------------------------------------------------------------------

    def run(self, max_steps: int | None = None) -> LoopState:
        """Advance until a human point (or ``max_steps`` steps, for tests). Holds the writer lock."""

        with self._writing() as backend:
            st = backend.read()
            if st.session:
                scheduler.validate(st.session)
            if cross_review.stale(st):
                self._stale(st)
                return st
            if st.phase is Phase.DONE and st.session and self._overtaken(st):
                st.phase = Phase.IDLE  # picks again, and stops there with the reason
            if st.phase in WAIT_PHASES:
                if st.candidate:
                    st.phase = Phase.REVIEW_READY
                elif st.round == 2:
                    st.phase = Phase.REMEDIATION
                else:
                    st.phase = Phase.IDLE
            if st.phase in (Phase.WAITING, Phase.VERIFYING) and not is_run_id(st.orca_run):
                self._human(st, Phase.RECONCILE, "저장된 Orca Run ID를 확인할 수 없어 재개하지 않음")
                return st
            if self._runs is not None and st.phase not in HUMAN_PHASES:
                self._recover(st)
            if st.phase is Phase.DISPATCHING:
                self._human(st, Phase.RECONCILE,
                            "worker-start를 보내는 중에 이전 프로세스가 끝나 전송 여부를 알 수 없음 · 다시 보내지 않음. "
                            "Orca에서 Worker를 확인한 뒤 loop reset --note로 기록")
            steps = 0
            while st.phase not in HUMAN_PHASES:
                if max_steps is not None and steps >= max_steps:
                    break
                steps += 1
                if not self.step(st):
                    self.sleep(self.poll_seconds)
            return st

    def _recover(self, st: LoopState) -> None:
        """SQLite: the store's active runs against this loop state and Orca, before anything else is done.

        A running Worker goes on only when Orca answers for the same Dispatch and Orca Run; that
        answer is the first one ``_wait`` uses. Anything else stops in ``reconcile``.
        """

        from ..store.runs import Expected

        expected = None
        if st.attempt is not None and st.phase in RUN_IN_PHASE:
            expected = Expected(st.attempt, RUN_IN_PHASE[st.phase], st.dispatch_id, st.orca_run)
        found = self._runs.recover(expected, self.adapter.worker_show)
        self._fresh = found.reply
        if st.phase is Phase.DISPATCHING:
            return  # run() stops it, with the same words as on loop-state.json
        if found.held:
            what = "; ".join(f"{run.task_id} {run.id} ({run.state}): {why}" for run, why in found.held)
            self._human(st, Phase.RECONCILE, f"재시작 후 확인되지 않은 실행이 있어 멈춤 · {what} · 다시 보내지 않음. "
                        "Orca에서 Worker를 확인한 뒤 loop reset --note로 기록")
        elif st.phase in RUN_IN_PHASE and found.confirmed is None:
            self._human(st, Phase.RECONCILE, f"재시작 후 {st.task}의 실행 {st.attempt}을(를) store에서 확인할 수 없음 · "
                        "다시 보내지 않음. Orca에서 Worker를 확인한 뒤 loop reset --note로 기록")

    def step(self, st: LoopState) -> bool:
        """One transition. Returns False when it is waiting (the caller sleeps before the next step)."""

        if st.session is None:
            self._human(st, Phase.STOPPED, "승인된 loop 세션이 없음 · loop start로 시작")
            return True
        if st.phase is Phase.REVIEW_READY:
            self._dispatch(st, st.round)
            return True
        if st.phase is Phase.REMEDIATION:
            self._dispatch(st, 2, failure=st.failures[-1])
            return True
        if st.phase is Phase.IDLE:
            self._pick(st)
            return True
        if st.phase is Phase.WAITING:
            return self._wait(st)
        if st.phase is Phase.VERIFYING:
            self._verify(st)
            return True
        raise StateError(f"step에서 처리하지 않는 단계: {st.phase.value}")

    # --- idle: pick the next task ---------------------------------------------------------------

    def _pick(self, st: LoopState) -> None:
        plan_path, results_path, repo = self._paths(st)
        try:
            registry = self._registry(st)
        except CheckConfigError as exc:
            self._human(st, Phase.BLOCKED, f"검증 명령 목록을 쓸 수 없음 · {exc.message}")
            return
        try:
            view = inspect(plan_path, results_path, repo, registry)
        except VerificationSetupError as exc:
            self._human(st, Phase.BLOCKED, f"작업 정의·결과 파일을 쓸 수 없음 · {exc.message}")
            return
        if st.session.providers:
            if st.session.contract_digest != plan_fingerprint(plan_path):
                self._human(st, Phase.BLOCKED, "승인한 계획이 바뀌어 중단")
                return
        if self._earlier(st, view, registry):
            return
        # A passing result is never an approval. A task this session sent (cross review: any task, so also an
        # imported result) goes out again after a refused approval and reset; nothing that follows it is sent first.
        settled = {*st.approved, *carryover.standing(st)}
        missing = next((tp for tp in view.progress.tasks
                        if tp.state is TaskState.VERIFIED and tp.task.task_id not in settled
                        and (st.session.providers or tp.task.task_id in {*st.tasks_started, *carryover.redo(st)})), None)
        if missing:
            if self._blocked_by_checks(st, missing.task, registry, view.checks):
                return
            st.clear_task()
            st.task = missing.task.task_id
            self._dispatch(st, 1, registry=registry, context=view.checks)
            return
        if view.all_verified:
            self._human(st, Phase.DONE, "계획의 모든 작업이 검증됨 · review로 최종 확인 후 승인")
            return
        chosen = next((tp for tp in view.progress.tasks
                       if tp.state in (TaskState.READY, TaskState.RECHECK, TaskState.FAILED)), None)
        if chosen is None:
            waiting = "; ".join(f"{b.task_id}: {b.reason}" for b in view.blockers) or "선택할 작업 없음"
            self._human(st, Phase.BLOCKED, f"보낼 수 있는 작업이 없음 · {waiting}")
            return
        if self._blocked_by_checks(st, chosen.task, registry, view.checks):
            return
        if self._passed_before(chosen):
            self._recheck(st, chosen.task.task_id, registry)  # passed before, code changed since: no Worker needed
            return
        st.clear_task()
        st.task = chosen.task.task_id
        self._dispatch(st, 1, registry=registry, context=view.checks)

    @staticmethod
    def _passed_before(tp) -> bool:
        return tp.state is TaskState.RECHECK and all(
            cp.result is not None and cp.result.outcome is Outcome.PASSED
            for cp in tp.checks if cp.state is not CheckState.PASSED)

    # --- idle: what earlier sessions left ---------------------------------------------------------

    def _earlier(self, st: LoopState, view, registry: CheckRegistry | None) -> bool:
        """Settles what earlier sessions sent or approved, before anything new is picked. True: the step is over.

        An approval counts again only for the commit, plan and checks it was given for. No Worker is sent
        to find out: the person is asked about the same target, or about local results on the current code.
        A cross review has to follow the current code, so there everything else goes the usual way.
        """

        tasks = {tp.task.task_id: tp for tp in view.progress.tasks if any(cp.result for cp in tp.checks)}
        if not tasks:
            return False
        try:
            known = carryover.sends(st)
        except carryover.Unproven as exc:
            self._human(st, Phase.BLOCKED, f"{exc} · 어느 Worker 실행이 마지막이고 무엇이 승인됐는지 확인할 수 없어 아무것도 보내지 않음 "
                        "(파일을 복구한 뒤 loop reset --note 후 loop run)")
            return True
        records = carryover.unsettled(st, list(tasks), known, self._approved_run)
        if not records:
            return False
        if not st.tasks_started and not st.approved:  # until this session itself changes what the code is
            where = self._position(st, view)
            if where is None:
                return self._not_clean(st)
            carryover.book(st)["standing"] = self._standing(st, records, where)
        elif carryover.standing(st):
            stand = {r["task"] for r in records if r["approved"] and r["runs"]}
            carryover.book(st)["standing"] = [t for t in carryover.standing(st) if t in stand]
        left = [r for r in records if r["task"] not in (*carryover.standing(st), *carryover.redo(st))]
        first = next((i for i, t in enumerate(tasks) if t in carryover.redo(st)), len(tasks))
        left = [r for r in left if r["task"] in list(tasks)[:first]]  # what follows is asked about after that Worker
        if not st.session.providers:
            stale = next((tasks[r["task"]] for r in left if self._passed_before(tasks[r["task"]])), None)
            if stale is not None:
                if not self._blocked_by_checks(st, stale.task, registry, view.checks):
                    self._recheck(st, stale.task.task_id, registry)
                return True
        left = [r for r in left if tasks[r["task"]].state is TaskState.VERIFIED]
        again = [r for r in left if r["approved"]]
        if again and not st.session.providers:
            return self._ask(st, view, again, registry, known)
        for r in left:
            same = None if r["approved"] else self._same_target(st, r)
            if same is not None:
                return self._reopen(st, r, same)
            if r["why"] and st.session.providers:
                return self._other_review(st, r, known)
            if not st.session.providers:
                return self._ask(st, view, [r], registry, known)
        st.approved = [t for t in st.approved if all(r["task"] != t for r in left)]  # nothing says what it was for
        return False

    def _approved_run(self, task: str) -> str | None:
        """SQLite: the run of ``task`` the store has a cross-review approval for (``cross_review.approved``)."""

        if self._runs is None:
            return None
        rows = self._runs.store.query(
            "SELECT runs.id FROM approvals JOIN runs ON runs.id = approvals.run_id WHERE runs.task_id = ? "
            "AND approvals.kind = 'cross-review' AND approvals.decision = 'approved' ORDER BY runs.attempt DESC LIMIT 1", (task,))
        return rows[0][0] if rows else None

    @staticmethod
    def _overtaken(st: LoopState) -> bool:
        """Whether a finished session's approvals are no longer known to be about the latest Worker runs."""

        try:
            return bool(carryover.overtaken(st, carryover.sends(st)))
        except carryover.Unproven:
            return True

    def _ended(self, st: LoopState, task: str, known: carryover.Sends) -> bool:
        """Whether the task's last run has ended, as ``claim_task`` asks before it lets another one start."""

        last = known.last(task)
        if not _unresolved(last) or self._probe().status(last, last.last_run) is ProbeState.EXITED:
            return True
        st.clear_task()
        st.task = task
        self._human(st, Phase.RECONCILE, f"{task}의 마지막 실행({last.attempt_id})이 끝났는지 확인되지 않아 승인을 묻지 않음 · 아무것도 보내지 "
                    "않음. Orca에서 Worker를 확인한 뒤 loop reset --note로 기록")
        return False

    def _other_review(self, st: LoopState, record: dict[str, Any], known: carryover.Sends) -> bool:
        """Cross review: a run this folder does not know. Its review is not in this store, so it cannot be asked about."""

        task = record["task"]
        if self._ended(st, task, known):
            st.clear_task()
            st.task = task
            carryover.book(st)["asking"] = {"tasks": [task], "target": None, "again": False, "runs": {}}
            self._human(st, Phase.BLOCKED, f"{task}: 이 상태 폴더의 승인이나 리뷰를 쓸 수 없음 · {record['why']} · 그 실행의 독립 리뷰가 이 "
                        "상태 폴더에 없어 승인을 물을 수 없음 · 아무것도 보내지 않음 · 그 실행을 보낸 상태 폴더에서 이어가거나, 여기서 구현과 "
                        "리뷰를 다시 시키려면 loop reset --note 후 loop run")
        return True

    def _position(self, st: LoopState, view) -> dict[str, Any] | None:
        """What an approval given now is bound to; None when HEAD is unknown or something is uncommitted."""

        plan_path, _, repo = self._paths(st)
        basis, plan = code_basis(repo, self._exclude(st)), plan_fingerprint(plan_path)
        if basis.head is None or basis.dirty is not False or not plan:
            return None
        return carryover.position(basis.head, plan, view)

    def _not_clean(self, st: LoopState) -> bool:
        self._human(st, Phase.BLOCKED, "HEAD를 확인할 수 없거나 커밋하지 않은 변경이 있어 이전 세션의 승인 대상을 대조할 수 없음 · "
                    "아무것도 보내지 않음 (커밋하거나 정리한 뒤 loop reset --note 후 loop run)")
        return True

    def _standing(self, st: LoopState, records: list[dict[str, Any]], where: dict[str, Any]) -> list[str]:
        """The tasks whose earlier approval applies to the current code and plan.

        The code may also be ahead by the one task that was sent next and still waits for approval, unchanged.
        """

        ahead = {r["pending"]["start"] for r in records if not r["approved"] and self._same_target(st, r) is not None}
        found = []
        for r in records:
            basis, here = r["basis"], r["basis"] == where
            if not r["approved"]:
                continue
            if st.session.providers:  # an approval without an independent review does not count here
                here = cross_review.current(st, r["review"])
                if here:
                    st.last_approval = r["review"]
            if here or (basis and basis["head"] in ahead and {**basis, "head": where["head"]} == where):
                found.append(r["task"])
        return found

    def _same_target(self, st: LoopState, record: dict[str, Any]) -> LoopState | None:
        """The state that waited for approval then, when nothing it was about has changed."""

        kept = record["pending"]
        if not kept:
            return None
        then = LoopState(session=replace(st.session, provider=kept["provider"]), phase=Phase.APPROVAL_PENDING,
                         **{name: copy.deepcopy(kept[name]) for name in carryover.PENDING_FIELDS})
        if st.session.providers:
            same = (self._runs is not None and then.candidate and cross_review.current(then, then.candidate)
                    and cross_review.recorded_pass(self._runs, then))
        else:
            same = self._target_matches(then, then.verified_target)
        return then if same else None

    def _reopen(self, st: LoopState, record: dict[str, Any], then: LoopState) -> bool:
        """Asks again about the target that waited when the earlier session ended."""

        st.clear_task()
        for name in carryover.PENDING_FIELDS:
            setattr(st, name, getattr(then, name))
        if st.session.providers:
            st.session.provider = then.session.provider  # the reviewer; a single provider is what this session approved
        carryover.book(st)["asking"] = {"tasks": [st.task], "target": None, "again": False, "runs": {st.task: record["runs"]}}
        review = ""
        if st.candidate:
            review = (f" · 리뷰 통과 기록 있음, 모델은 Worker 자기 보고(구현 {', '.join(st.candidate['models'])}) · 실제 모델을 확인한 뒤 "
                      "loop approve --models-checked \"확인 내용\"")
        self._human(st, Phase.APPROVAL_PENDING,
                    f"{st.task} 승인 필요 · 이전 세션({record['session']})에서 검증을 통과했지만 승인하지 않음 · 검증 대상이 그대로여서 "
                    f"Worker를 다시 보내지 않음{review} · 확인 후 loop approve, 다시 시키려면 loop reset --note 후 loop run")
        return True

    def _ask(self, st: LoopState, view, records: list[dict[str, Any]], registry: CheckRegistry | None,
             known: carryover.Sends) -> bool:
        """Asks about local results on the current code."""

        plan_path, results_path, repo = self._paths(st)
        names, again = [r["task"] for r in records], records[0]["approved"]
        if not all(self._ended(st, t, known) for t in names):  # an approval too: its latest run may be another folder's
            return True
        where = self._position(st, view)
        if where is None:
            return self._not_clean(st)
        try:
            review = load_review(plan_path, results_path, repo, **({"checks": registry} if registry is not None else {}))
            unknown = not review.code.changes.ok and any(review.progress.task(t).task.protected_paths for t in names)
        except VerificationSetupError as exc:
            self._human(st, Phase.BLOCKED, f"변경 검토를 할 수 없음 ({exc})")
            return True
        if unknown:
            self._human(st, Phase.BLOCKED, f"보호 경로를 확인할 수 없음 ({review.code.changes.error})")
            return True
        protected = ", ".join(sorted({c.text() for t in names for c in review.task(t).protected}))
        st.clear_task()
        st.task = names[0]
        carryover.book(st)["asking"] = {"tasks": names, "target": carryover.evidence(view, where, names), "again": again,
                                        "runs": {t: known.of(t) for t in names}}
        if protected and not again:  # what a Worker made never gets to an approval with these; later tasks may have them
            self._human(st, Phase.BLOCKED, f"{st.task}은(는) 승인되지 않은 작업이고 보호 경로가 바뀌어 승인할 수 없음: {protected} · Worker를 "
                        "보내지 않음 · 되돌려 커밋했으면 loop stop 뒤 새 세션에서 다시 물음, 다시 시키려면 loop reset --note 후 loop run")
            return True
        head = where["head"][:7]
        unseen = f" · {known.lost}이(가) 끝났는지는 Orca에서 확인" if known.lost else ""
        if again:
            basis = next((r["basis"] for r in records if r["basis"]), None)
            why = (f"재승인 필요 · 이전 승인 뒤 커밋·계획·검증 정의가 바뀜 (승인한 HEAD {basis['head'][:7]}, 지금 {head})" if basis else
                   f"재승인 필요 · 이전 기록에 승인은 있지만 무엇을 승인했는지 남아 있지 않음 (지금 HEAD {head})")
        elif records[0]["why"]:
            why = (f"승인 필요 · 이전 승인이나 검증 대상을 쓰지 않음: {records[0]['why']} · 그 실행의 승인 기록이 없어 지금 코드(HEAD {head})의 "
                   "로컬 검증 결과로 물음")
        elif known.lost and not known.of(names[0])["last"]:
            why = (f"승인 필요 · 이 worktree의 마지막 전송({known.lost})이 실행 기록에 없어 Worker가 만든 결과인지 확인할 수 없음 · "
                   f"지금 코드(HEAD {head})의 로컬 검증 결과로 물음")
        else:
            source = f"이전 세션({records[0]['session']})이" if records[0]["session"] else "이 상태 폴더의 기록 밖에서"
            why = (f"승인 필요 · {source} Worker에 보냈고 승인 기록이 없는 작업 · 그때의 검증 대상을 그대로 확인할 수 없어 "
                   f"지금 코드(HEAD {head})의 로컬 검증 결과로 물음")
        self._human(st, Phase.APPROVAL_PENDING,
                    f"{', '.join(names)} {why} · Worker를 다시 보내지 않음"
                    + (f" · 보호 경로 변경: {protected}" if protected else "") + unseen
                    + " · 변경을 확인한 뒤 loop approve" + (", 승인하지 않으려면 loop stop" if again else ", 다시 시키려면 loop reset --note 후 loop run"))
        return True

    def _recheck(self, st: LoopState, task_id: str, registry: CheckRegistry | None = None) -> None:
        """Re-runs the checks of a task that passed before later commits changed the code."""

        plan_path, results_path, repo = self._paths(st)
        plan = load_plan(plan_path)
        task = next(t for t in plan.tasks if t.task_id == task_id)
        st.clear_task()
        st.task = task_id
        extra = {"checks": registry} if registry is not None else {}  # without --checks every call is as before
        try:
            with claim_task(plan_path, results_path, plan, task_id, tuple(c.check_id for c in task.checks),
                            repo=repo, probe=self._probe(),
                            **({"registry": registry} if registry is not None else {})) as claim:
                for check in task.checks:
                    run = self.verify_fn(plan_path, results_path, task_id, check.check_id, repo=repo, claim=claim,
                                         timeout=st.session.check_timeout_seconds(), **extra)
                    if run.result.outcome is not Outcome.PASSED:
                        self._human(st, Phase.BLOCKED, f"이전에 통과한 {task_id}이(가) 지금 코드에서 실패 "
                                    f"({check.check_id}: {run.summary}) · 이후 커밋을 확인")
                        return
        except ClaimRefused as exc:
            self._human(st, Phase.RECONCILE if exc.kind == ClaimRefused.UNRESOLVED else Phase.BLOCKED, exc.message)
            return
        except VerificationTimedOut as exc:
            self._human(st, Phase.RECONCILE, f"{task_id} 재확인 시간 초과 · {exc.message} · {TIMEOUT_HINT}")
            return
        except (VerificationNotCompleted, VerificationSetupError) as exc:
            self._human(st, Phase.BLOCKED, f"{task_id} 재확인을 끝내지 못함 · {exc.message}")
            return
        self._note(st, "recheck", "코드가 바뀐 뒤 다시 확인해 통과")
        st.clear_task()
        self._save(st)

    # --- dispatching ----------------------------------------------------------------------------

    def _schedule(self, st, round_no, now):
        session = st.session
        if self._runs is None:
            raise StateError("사용량 스케줄링에는 store.db가 필요합니다.")
        if st.waiting_since:
            elapsed = (now - parse_iso(st.waiting_since)).total_seconds()
            if elapsed < 0 or elapsed >= session.max_wait_minutes * 60 or st.retries >= session.max_retries:
                self._end_session(st, "Provider 대기 또는 재시도 상한 도달")
                return False
            st.retries += 1
        statuses = scheduler.states(self._runs.store, session, now, self.home)
        if st.implementation and not st.candidate:
            author = st.implementation["provider"]
            statuses = {author: statuses[author]}
        exclude = st.candidate["provider"] if st.candidate else None
        selected = scheduler.choose(statuses, exclude)
        if selected is None:
            if exclude:
                statuses.pop(exclude, None)
                if not statuses:
                    statuses[exclude] = scheduler.Availability("INDEPENDENT_REVIEW_REQUIRED")
            st.waiting_since = st.waiting_since or iso(now)
            st.round = round_no
            self._human(st, scheduler.waiting_phase(statuses),
                        scheduler.describe(statuses) + " · 관측 확인 후 loop run")
            return False
        session.provider = selected
        st.waiting_since, st.retries = None, 0
        st.message = None
        return True

    def _dispatch(self, st: LoopState, round_no: int, failure: str | None = None,
                  registry: CheckRegistry | None = None, context=None) -> None:
        """``registry`` and ``context`` come from the pick (round 1); a remediation reads the allowlist again."""

        plan_path, results_path, repo = self._paths(st)
        task_id = st.task
        now = self.now()
        if st.session.providers and st.session.contract_digest != plan_fingerprint(plan_path):
            self._human(st, Phase.BLOCKED, "승인한 계획이 바뀌어 전송 중단")
            return
        if (st.candidate and not cross_review.current(st, st.candidate)) or cross_review.stale(st):
            self._stale(st)
            return
        if st.session.providers and not st.candidate and st.reviews_used() >= cross_review.MAX_REVIEWS:
            self._human(st, Phase.BLOCKED, self._no_reviews_left(task_id))
            return
        if st.session.account_alias is not None:
            caps = gate.session_problems(st.session, len(st.tasks_started), task_id not in st.tasks_started, now)
            if caps:
                self._end_session(st, "; ".join(caps))
                return
            if not self._schedule(st, round_no, now):
                return
        result = gate.evaluate(self.home, st.session, repo=repo, cwd=self.cwd, adapter=self.adapter,
                               tasks_started=len(st.tasks_started),
                               starting_new_task=task_id not in st.tasks_started, now=now,
                               environ=self.environ, task_id=task_id)
        if not result.open:
            caps = [p for p in result.problems if "상한" in p]
            if caps and len(caps) == len(result.problems):
                self._end_session(st, "; ".join(caps))
                return
            self._human(st, Phase.BLOCKED, "전송 조건 미충족 · " + "; ".join(result.problems))
            return
        basis = code_basis(repo, self._exclude(st))
        if basis.head is None:
            self._human(st, Phase.BLOCKED, "git HEAD를 확인할 수 없어 보내지 않음")
            return
        # a remediation may start from the Worker's own uncommitted leftovers; a new task may not
        if basis.dirty is None or (basis.dirty and (round_no == 1 or st.candidate)):
            self._human(st, Phase.BLOCKED, "커밋하지 않은 변경이 있어 보내지 않음 (커밋하거나 정리한 뒤 loop reset)")
            return
        plan = load_plan(plan_path)
        task = next(t for t in plan.tasks if t.task_id == task_id)
        if registry is None and st.session.checks:
            try:
                registry = self._registry(st)
            except CheckConfigError as exc:
                self._human(st, Phase.BLOCKED, f"검증 명령 목록을 쓸 수 없어 보내지 않음 · {exc.message}")
                return
        if registry is not None:
            if context is None:
                context = check_context(registry, plan, plan_path, results_path, repo)
            if self._blocked_by_checks(st, task, registry, context):
                return
        # The runtime probe and repository checks can cross the reset boundary.
        if st.session.account_alias is not None:
            checked_at = self.now()
            quota = scheduler.availability(self._runs.store, st.session.provider, st.session.account_alias, checked_at)
            if quota.state != "AVAILABLE":
                st.waiting_since, st.round = iso(checked_at), round_no
                self._human(st, Phase.RECHECK_REQUIRED, "전송 준비 중 관측 만료 · 다시 확인 후 loop run")
                return
        try:
            with worktree.assignment(repo, self.home) as assignment:
                self._assign_and_send(st, round_no, failure, registry, plan, task, basis, assignment)
        except worktree.WorktreeHeld as exc:
            self._human(st, Phase.BLOCKED if exc.busy else Phase.RECONCILE, f"{task_id}: {exc}")

    @staticmethod
    def _no_reviews_left(task_id: str) -> str:
        return (f"{task_id}: 이 세션의 독립 리뷰 상한 {cross_review.MAX_REVIEWS}회에 도달해 보내지 않음 · reset으로 "
                "늘어나지 않음 · 더 리뷰하려면 loop start로 새 세션 승인")

    def _assign_and_send(self, st: LoopState, round_no: int, failure: str | None, registry: CheckRegistry | None,
                         plan, task: Task, basis, assignment: worktree.Assignment) -> None:
        """The part of a dispatch that records and sends; the worktree is held for all of it."""

        plan_path, results_path, repo = self._paths(st)
        task_id = task.task_id
        if st.approved or carryover.standing(st):  # the pick may be long ago; no other folder can send from here on
            try:
                gone = {t: why for t, why in carryover.overtaken(st, carryover.sends(st)).items() if t != task_id}
            except carryover.Unproven as exc:
                gone = {task_id: str(exc)}
            if gone:
                self._human(st, Phase.BLOCKED, "앞선 승인이 마지막 Worker 실행에 대한 것인지 확인되지 않아 보내지 않음 · " + "; ".join(
                    f"{t}: {why}" for t, why in gone.items()) + " · loop reset --note 후 loop run")
                return
        round_id = f"r-{uuid.uuid4().hex[:8]}"
        worker = ADAPTERS[st.session.provider]
        handoff_file = worker.path(task_id, round_id, ordered=bool(st.session.providers))
        if st.candidate:
            spec = cross_review.instruction(plan, task, st.candidate, round_id, handoff_file, st.failures)
        else:
            if st.session.providers and not st.implementation:
                st.implementation = dict(base=basis.head, provider=st.session.provider, models=[])
            spec = build_instruction(plan, task, round_no=round_no, round_id=round_id, handoff_file=handoff_file,
                                     base_sha=basis.head, failure=failure, registry=registry,
                                     cross=bool(st.session.providers))
        try:
            claim = claim_task(plan_path, results_path, plan, task_id, (WORKER_CHECK,), repo=repo,
                               executor=worker.executor, probe=self._probe())
        except ClaimRefused as exc:
            phase = Phase.RECONCILE if exc.kind == ClaimRefused.UNRESOLVED else Phase.BLOCKED
            self._human(st, phase, exc.message)
            return
        except VerificationSetupError as exc:
            self._human(st, Phase.BLOCKED, exc.message)
            return
        run_claim = None
        if self._runs is not None:
            from ..store.runs import DispatchRefused

            try:
                run_claim = self._runs.claim(task_id, run_id=claim.attempt_id, worker=worker.executor,
                                             base_sha=basis.head, repo=repo, results=results_path,
                                             show=self.adapter.worker_show)
            except DispatchRefused as exc:
                claim.close()
                self._human(st, Phase.RECONCILE if exc.kind == DispatchRefused.UNRESOLVED else Phase.BLOCKED,
                            exc.detail or str(exc))
                return
            except BaseException:
                claim.close()
                raise
        try:
            assignment.record(task_id, claim.attempt_id, results_path)
        except worktree.WorktreeHeld:
            claim.close()
            if run_claim is not None:
                run_claim.close()
            raise
        # intent first: a restart in this phase never sends again
        st.phase, st.round, st.round_id, st.attempt = Phase.DISPATCHING, round_no, round_id, claim.attempt_id
        st.base_sha, st.handoff_file, st.handoff_seen_at = basis.head, handoff_file, None
        st.dispatch_id = st.orca_run = st.dispatched_at = None
        st.message = None
        new_task = task_id not in st.tasks_started
        before = copy.deepcopy((st.approvals, st.approved))
        carryover.sent(st, task_id, basis.head, claim.attempt_id, first=round_no == 1 and not st.candidate)
        if new_task:
            st.tasks_started.append(task_id)
        reviews = st.review_rounds.get(task_id, 0)
        if st.candidate:
            st.review_rounds[task_id] = st.candidate["round"]
        role = "독립 리뷰" if st.candidate else "보완 지시" if round_no > 1 else "작업 지시"
        self._note(st, "dispatch", f"worker-start 전송 ({role})")
        request = worker.request(spec, ("리뷰 " if st.candidate else "") + f"{task_id} {task.title}")

        refused: list[tuple[Phase, str]] = []

        def send(args: list[str]):
            why = self._refuse_now(st)  # the last thing before Orca: every claim and commit is behind us
            if why is not None:
                refused.append(why)
                raise SendRefused(why[1])
            return self.send(args)

        def start() -> WorkerStartReceipt:
            try:
                return record_worker_start(
                    claim, request, send)
            finally:
                claim.close()

        def unsent() -> None:  # no Worker got it: what was approved or waited still is
            st.approvals, st.approved = before

        def answered(receipt: WorkerStartReceipt) -> None:
            if receipt.disposition is StartDisposition.NOT_STARTED:
                unsent()
            if st.candidate and receipt.disposition is StartDisposition.NOT_STARTED:
                st.review_rounds[task_id] = reviews  # Orca has no Dispatch: no review took place
            if refused:
                if new_task:
                    st.tasks_started.remove(task_id)
                self._not_sent(st, *refused[0])
            else:
                self._answered(st, receipt)

        if run_claim is not None:
            try:
                self._dispatch_run(st, run_claim, request, start, answered, unsent)
            finally:
                claim.close()  # when nothing was sent, start() did not close it
            return
        try:
            self._save(st)
        except BaseException:
            claim.close()  # without the intent nothing is sent, and the execution record says so
            raise
        answered(start())
        if st.phase in HUMAN_PHASES:
            self._announce(st)

    def _refuse_now(self, st: LoopState) -> tuple[Phase, str] | None:
        """Time that passed since the checks of ``_dispatch``: (phase to stop in, why) when it forbids the send."""

        now = self.now()
        caps = gate.session_problems(st.session, len(st.tasks_started), False, now)
        if caps:
            return Phase.STOPPED, "; ".join(caps)
        if st.session.account_alias is not None:
            quota = scheduler.availability(self._runs.store, st.session.provider, st.session.account_alias, now)
            if quota.state != "AVAILABLE":
                return Phase.RECHECK_REQUIRED, f"전송 직전 사용량 관측이 유효하지 않음 ({quota.state}) · 다시 확인 후 loop run"
        return None

    def _not_sent(self, st: LoopState, phase: Phase, why: str) -> None:
        """Stores a send that :meth:`_refuse_now` stopped; the run ends as ``failed`` with the same transaction."""

        if phase is Phase.STOPPED:
            self._mark_ended(st, why)
            self._stop_at(st, phase, f"loop 세션 종료 · 전송 직전 거부 · {why}")
        else:
            st.waiting_since = iso(self.now())
            self._stop_at(st, phase, why)

    def _answered(self, st: LoopState, receipt: WorkerStartReceipt) -> None:
        """Stores what worker-start answered."""

        if receipt.disposition is StartDisposition.STARTED:
            st.phase, st.dispatch_id, st.orca_run = Phase.WAITING, receipt.dispatch_id, receipt.run_id
            st.dispatched_at = iso(self.now())
            self._note(st, "started", receipt.text())
            self._save(st)
        elif receipt.disposition is StartDisposition.NOT_STARTED:
            self._stop_at(st, Phase.BLOCKED, f"Worker를 시작하지 못함 · {receipt.text()}")
        else:
            self._stop_at(st, Phase.RECONCILE, f"Worker 시작 결과를 알 수 없음 · {receipt.text()}")

    def _dispatch_run(self, st: LoopState, run_claim, request: WorkerStartRequest, start, store_answer, unsent) -> None:
        """SQLite: sends through the ledger. The intent and the answer are each stored in one transaction with
        the loop state; the send itself runs between them."""

        from ..store.runs import DispatchRefused

        stored: list[WorkerStartReceipt] = []

        def answered(receipt: WorkerStartReceipt, record: Callable[[], None]) -> None:
            self._runs.with_next_save(record)
            store_answer(receipt)
            stored.append(receipt)

        try:
            receipt = run_claim.dispatch(worker_start_args(request), start,
                                         intent=lambda record: self._save(st, record), answer=answered)
        except DispatchRefused as exc:  # nothing was sent
            unsent()
            run_claim.close()
            run = self._runs.find(run_claim.run_id)
            self._human(st, Phase.RECONCILE if run is not None and run.active else Phase.BLOCKED, str(exc))
            return
        finally:
            run_claim.release()
        if not any(receipt is r for r in stored):  # sent, but the answer could not be stored
            st.dispatch_id = st.orca_run = st.dispatched_at = None
            self._human(st, Phase.RECONCILE, f"Worker 시작 결과를 알 수 없음 · {receipt.text()}")
        elif st.phase in HUMAN_PHASES:
            self._announce(st)

    # --- waiting for the HANDOFF -------------------------------------------------------------------

    def _observe(self, st: LoopState):
        if self._runs is not None and self._runs.find(st.attempt) is not None:
            fresh, self._fresh = self._fresh, None
            return fresh or self._runs.observe(st.attempt, self.adapter.worker_show).reply
        try:
            reply = self.adapter.worker_show(st.dispatch_id, st.orca_run)
        except (OrcaAdapterError, ValueError):
            return None
        return None if st.orca_run and reply.run_id != st.orca_run else reply  # as in RunLedger.observe

    def _wait(self, st: LoopState) -> bool:
        _, _, repo = self._paths(st)
        now = self.now()
        seen = self._observe(st)
        phase = seen.phase() if seen else WorkerPhase.UNKNOWN
        invalid: HandoffInvalid | None = None
        try:
            path = repo / st.handoff_file
            handoff = (cross_review.read(path, st) if st.candidate else
                       read_worker_handoff(path, st.task, st.round_id, cross=bool(st.session.providers)))
        except HandoffInvalid as exc:
            handoff, invalid = None, exc
        settled = seen is not None and seen.settled
        if handoff is not None or invalid is not None or settled:
            if phase is WorkerPhase.EXITED:
                if st.candidate:
                    if handoff is None or seen.state != "succeeded":
                        self._human(st, Phase.RECONCILE, f"독립 리뷰 확인 불가 · {invalid or seen.text()}")
                        return True
                    st.review_hash = cross_review.sha(handoff)
                    st.phase = Phase.VERIFYING
                    self._save(st, lambda: self._run_to(st, "verifying", "리뷰 수신 · Worker 종료 확인"))
                    return True
                if st.session.providers and seen.state != "succeeded":
                    self._human(st, Phase.RECONCILE, "구현 Worker의 성공 종료를 확인할 수 없음")
                    return True
                if handoff is not None:
                    st.phase = Phase.VERIFYING
                    self._note(st, "handoff", f"HANDOFF {handoff.status.value} · Worker 종료 확인")
                    self._save(st, lambda: self._run_to(st, "verifying", "HANDOFF 수신 · Worker 종료 확인"))
                    return True
                if invalid is not None:
                    self._human(st, Phase.BLOCKED, f"HANDOFF 파일을 쓸 수 없음 ({st.handoff_file}): {invalid}")
                else:
                    self._human(st, Phase.BLOCKED, f"Worker가 HANDOFF 없이 끝남 ({st.handoff_file} 없음)")
                return True
            if st.handoff_seen_at is None:
                st.handoff_seen_at = iso(now)
                self._save(st)
            elif now - parse_iso(st.handoff_seen_at) > self.exit_grace:
                what = "HANDOFF는 있지만" if handoff is not None else "작업은 끝났지만"
                self._human(st, Phase.RECONCILE,
                            f"{what} Worker 종료가 {int(self.exit_grace.total_seconds() // 60)}분 안에 확인되지 않음 "
                            f"({seen.text() if seen else 'worker-show 응답 없음'}) · Orca에서 확인 후 loop reset --note",
                            run="stop_unknown")
                return True
            return False
        if now - parse_iso(st.dispatched_at) > self.worker_timeout:
            self._human(st, Phase.RECONCILE,
                        f"{int(self.worker_timeout.total_seconds() // 60)}분 동안 HANDOFF가 없음 "
                        f"({seen.text() if seen else 'worker-show 응답 없음'}) · Worker는 계속 돌고 있을 수 있음",
                        run="timeout")
            return True
        return False

    # --- verifying --------------------------------------------------------------------------------

    def retry_checks(self, note: str) -> LoopState:
        """One explicit local attempt. Never enter run(), dispatch or automatic remediation."""
        if not note.strip():
            raise LoopRefused("검증 프로세스와 자식 프로세스의 종료 확인 근거를 --note로 남겨야 합니다")
        with self._writing() as backend:
            st = backend.read()
            if (st.phase is not Phase.RECONCILE or not isinstance(st.verification_retry, dict)
                    or not st.session or not st.task or not st.handoff_file or st.candidate or not is_run_id(st.orca_run)):
                raise LoopRefused("구현 완료 후 시간 초과된 로컬 검증 기록이 없습니다")
            scheduler.validate(st.session)
            problems = gate.session_problems(st.session, len(st.tasks_started), False, self.now())
            problems += gate.worktree_problems(gate.read_config(self.home), Path(st.session.repo), self.cwd)
            if problems:
                raise LoopRefused(" · ".join(problems))
            try:
                self._verify(st, retry_note=note.strip())
            except (VerificationSetupError, CheckConfigError, HandoffInvalid) as exc:
                raise LoopRefused(f"검증 재개 조건을 확인할 수 없음 · {exc}") from None
            return st

    def _target_matches(self, st: LoopState, expected: str | None) -> bool:
        """Re-read external inputs near the decision. The loop lock does not own the worktree."""
        if not expected or not st.handoff_file or not is_run_id(st.orca_run):
            return False
        plan_path, _, repo = self._paths(st)
        try:
            handoff = read_worker_handoff(repo / st.handoff_file, st.task, st.round_id,
                                          cross=bool(st.session.providers))
            if not handoff or handoff.status is not HandoffStatus.DONE:
                return False
            plan = load_plan(plan_path)
            task = next(t for t in plan.tasks if t.task_id == st.task)
            _, current = verification_retry.fingerprints(st, handoff, plan, task, self._registry(st))
            basis = code_basis(repo, self._exclude(st))
            return current == expected and basis.head == handoff.head_sha and basis.dirty is False
        except (HandoffInvalid, StopIteration, VerificationSetupError, CheckConfigError, OSError, ValueError):
            return False

    def _verify(self, st: LoopState, *, retry_note: str | None = None) -> None:
        plan_path, results_path, repo = self._paths(st)
        if st.session.providers and st.session.contract_digest != plan_fingerprint(plan_path):
            if retry_note:
                raise LoopRefused("승인한 계획이 바뀜")
            self._human(st, Phase.RECONCILE, "Worker 실행 중 승인한 계획이 바뀜")
            return
        if st.candidate:
            self._review_result(st, repo / st.handoff_file)
            return
        try:
            handoff = read_worker_handoff(repo / st.handoff_file, st.task, st.round_id,
                                          cross=bool(st.session.providers))
        except HandoffInvalid as exc:
            if retry_note:
                raise
            self._human(st, Phase.BLOCKED, f"HANDOFF 파일을 다시 읽을 수 없음: {exc}")
            return
        if retry_note and (not handoff or handoff.status is not HandoffStatus.DONE):
            raise LoopRefused("완료된 구현 HANDOFF를 확인할 수 없음")
        if handoff is None:
            self._human(st, Phase.BLOCKED, f"HANDOFF 파일이 사라짐 ({st.handoff_file})")
            return
        if handoff.status is HandoffStatus.NEED_INPUT:
            self._human(st, Phase.BLOCKED, f"Worker가 입력을 요청함 · {handoff.summary} · 다음: {handoff.next}")
            return
        if handoff.status is HandoffStatus.BLOCKED:
            self._failed(st, f"Worker가 blocked로 멈춤: {handoff.summary} · 다음: {handoff.next}")
            return
        if st.implementation and handoff.model not in st.implementation["models"]:
            st.implementation["models"].append(handoff.model)
        basis = code_basis(repo, self._exclude(st))
        problems = []
        if handoff.base_sha != st.base_sha:
            problems.append(f"HANDOFF base_sha {handoff.base_sha[:7]}가 지시할 때의 HEAD {st.base_sha[:7]}와 다름")
        if basis.head != handoff.head_sha:
            problems.append(f"현재 HEAD {basis.head[:7] if basis.head else '없음'}가 HANDOFF head_sha "
                            f"{handoff.head_sha[:7]}와 다름")
        if basis.dirty is not False:
            problems.append("커밋하지 않은 변경이 남아 있음")
        if problems:
            if retry_note:
                raise LoopRefused(" · ".join(problems))
            self._failed(st, "HANDOFF와 저장소 상태가 맞지 않음: " + "; ".join(problems))
            return
        try:
            registry = self._registry(st)
        except CheckConfigError as exc:
            if retry_note:
                raise
            self._human(st, Phase.BLOCKED, f"검증 명령 목록을 쓸 수 없음 · {exc.message}")
            return
        extra = {"checks": registry} if registry is not None else {}  # without --checks every call is as before
        plan = load_plan(plan_path)
        task = next((t for t in plan.tasks if t.task_id == st.task), None)
        if task is None:
            raise LoopRefused("검증 대상 작업이 계획에 없음")
        inputs, target = verification_retry.fingerprints(st, handoff, plan, task, registry)
        retry_after = None
        if retry_note:
            previous = verification_retry.previous(st, self._runs, inputs)
            if not previous:
                raise LoopRefused("구현 종료 기록, HANDOFF, 계획 또는 검증 입력이 일치하지 않음")
            retry_after = (previous, retry_note)
        failures: list[str] = []
        try:
            claim = claim_task(plan_path, results_path, plan, st.task, tuple(c.check_id for c in task.checks),
                               repo=repo, probe=self._probe(), retry_after=retry_after,
                               **({"registry": registry} if registry is not None else {}))
        except ClaimRefused as exc:
            if retry_note:
                raise LoopRefused(exc.message) from None
            phase = Phase.RECONCILE if exc.kind == ClaimRefused.UNRESOLVED else Phase.BLOCKED
            self._human(st, phase, exc.message)
            return
        except VerificationSetupError as exc:
            if retry_note:
                raise
            self._human(st, Phase.BLOCKED, exc.message)
            return

        def target_matches(head: str | None) -> bool:
            return head == basis.head and self._target_matches(st, target)

        def run_check(check_id: str):
            def once():
                return self.verify_fn(plan_path, results_path, st.task, check_id, repo=repo, claim=claim,
                                      timeout=st.session.check_timeout_seconds(), target_matches=target_matches,
                                      **extra)
            try:
                return once()
            except VerificationNotRecorded as exc:
                # A pass that was not stored, on a target that is as it was: one more local run, never a Worker.
                # A failing outcome is not run again: a second run must not hide it.
                if exc.result.outcome is not Outcome.PASSED or not self._target_matches(st, target):
                    raise
                self._note(st, "check", f"{check_id} 통과 결과를 기록하지 못함 · {exc.message} · 로컬 검증만 한 번 더 실행")
            return once()

        with claim:
            if retry_note:
                st.verification_retry, st.message = None, None
                self._note(st, "retry-checks", retry_note)
            for check in task.checks:
                try:
                    run = run_check(check.check_id)
                except VerificationTimedOut as exc:
                    # The Worker already exited. Keep its verifying reservation while the
                    # loop waits for a person. Worker timeouts remain non-resumable.
                    hint = ""
                    if inputs:
                        st.verification_retry = dict(attempt=claim.attempt_id, check=check.check_id, inputs=inputs)
                        hint = "검증 프로세스 종료 확인 후 loop retry-checks --note로 검증만 재개 · "
                    self._human(st, Phase.RECONCILE, f"{check.check_id} 시간 초과 · {exc.message} · {TIMEOUT_HINT} · "
                                f"{hint}reset 뒤에는 검증만 다시 하지 않고 구현 지시부터 다시 보냄",
                                run="verifying" if inputs else "timeout")
                    return
                except VerificationNotRecorded as exc:
                    # The check ran, but its outcome was refused (target moved, lock, disk). That says nothing
                    # about the Worker's code, so it is never a reason to send a remediation.
                    self._human(st, Phase.BLOCKED, "\n".join([
                        f"{check.check_id} 결과를 기록하지 못함 · {exc.message} · 검증 실패로 보지 않아 보완 지시를 보내지 않음 · "
                        "원인 확인 후 loop reset --note (이후 run은 구현 지시를 다시 보냄)", *failures]))
                    return
                except VerificationNotCompleted as exc:
                    failures.append(f"{check.check_id}: 결과를 기록하지 못함 ({exc.message})")
                    continue
                except VerificationSetupError as exc:
                    self._human(st, Phase.BLOCKED, f"{check.check_id} 검증 준비 실패 · {exc.message}")
                    return
                if run.result.git_head != basis.head:
                    self._human(st, Phase.BLOCKED, "검증 결과의 HEAD가 구현 커밋과 다름")
                    return
                if run.result.outcome is Outcome.PASSED:
                    self._note(st, "check", f"{check.check_id} 통과 · {run.summary}")
                else:
                    tail = "\n".join((run.output.stderr or run.output.stdout).splitlines()[-OUTPUT_TAIL_LINES:])
                    failures.append(f"{check.check_id} 실패 ({run.summary})\n{tail}")
        try:
            review = load_review(plan_path, results_path, repo, **extra)
            if not self._target_matches(st, target):
                if registry is not None:
                    try:
                        current = self._registry(st)
                        context = check_context(current, plan, plan_path, results_path, repo)
                    except CheckConfigError as exc:
                        self._human(st, Phase.BLOCKED, exc.message)
                        return
                    if self._blocked_by_checks(st, task, current, context):
                        return
                self._human(st, Phase.BLOCKED, "검증 중 HEAD, 작업 트리, HANDOFF, 계획 또는 검증 입력이 바뀜")
                return
            protected = review.task(st.task).protected
            if protected:
                failures.append("보호 경로 변경: " + ", ".join(c.text() for c in protected))
            elif task.protected_paths and not review.code.changes.ok:
                failures.append(f"보호 경로를 확인할 수 없음 ({review.code.changes.error})")
        except (VerificationSetupError, StopIteration) as exc:
            self._human(st, Phase.BLOCKED, f"변경 검토를 할 수 없음 ({exc})")
            return
        if failures:
            if retry_note:
                self._human(st, Phase.BLOCKED, "\n".join(failures), run="failed")
                return
            self._failed(st, "\n".join(failures))
            return
        if st.session.providers:
            signature = cross_review.fingerprint(st.session, st.task, basis.head)
            if not signature:
                self._human(st, Phase.BLOCKED, "검증 대상을 고정할 수 없음")
                return
            if st.reviews_used() >= cross_review.MAX_REVIEWS:
                self._human(st, Phase.BLOCKED, self._no_reviews_left(st.task))
                return
            st.review_round = st.reviews_used() + 1
            st.candidate = dict(task=st.task, head=basis.head, fingerprint=signature, model=handoff.model,
                                **st.implementation, execution=st.attempt,
                                requirements=list(task.requirement_ids), round=st.review_round)
            st.phase = Phase.REVIEW_READY
            self._save(st, lambda: self._run_to(st, "succeeded", "검증 통과 · 독립 리뷰 필요", head_sha=basis.head))
            return
        if review.progress.task(st.task).state is not TaskState.VERIFIED:
            self._human(st, Phase.BLOCKED, "현재 코드에서 유효한 검증 결과를 확인할 수 없음")
            return
        st.verified_target = target
        self._human(st, Phase.APPROVAL_PENDING,
                    f"{st.task} 검증 통과 (HEAD {basis.head[:7]}) · Worker 요약: {handoff.summary} · "
                    "확인 후 loop approve", head_sha=basis.head)

    def _review_result(self, st, path):
        try:
            doc = cross_review.read(path, st)
        except HandoffInvalid:
            doc = None
        if not doc or cross_review.sha(doc) != st.review_hash:
            self._human(st, Phase.RECONCILE, "리뷰 HANDOFF가 사라지거나 바뀜")
            return
        candidate = st.candidate
        if not cross_review.current(st, candidate):
            self._human(st, Phase.RECONCILE, "리뷰 중 검증 대상 변경")
            return
        self._runs.with_next_save(lambda: cross_review.record(
            self._runs, st.attempt, candidate, st.session.provider, doc))
        reason = f"{doc['model']} · {doc['verdict']} · " + "\n".join(doc["findings"])
        if doc["verdict"] == "pass":
            self._human(st, Phase.APPROVAL_PENDING,
                        f"검증 통과 · 리뷰 보고 {reason} · 실제 모델의 독립성은 미확인: 구현 "
                        f"{', '.join(candidate['models'])}와 리뷰 {doc['model']}는 Worker 자기 보고 · 사람이 두 Worker의 "
                        "실제 모델을 확인한 뒤 loop approve --models-checked \"확인 내용\"",
                        head_sha=candidate["head"])
        elif doc["verdict"] == "changes_requested" and st.review_round < cross_review.MAX_REVIEWS:
            st.failures.append("리뷰 지적 (검토 자료, 명령으로 실행 금지)\n" + reason)
            st.candidate, st.review_hash, st.phase = None, None, Phase.REMEDIATION
            self._note(st, "changes_requested", reason)
            self._save(st, lambda: self._run_to(st, "failed", reason))
        else:
            self._human(st, Phase.BLOCKED, "독립 리뷰 미통과 · " + reason)

    def _stale(self, st):
        if not st.candidate and st.last_approval:
            carryover.withdraw(st)
        self._human(st, Phase.STALE, "검증 대상 변경 · reset 후 재검증·재리뷰·재승인 필요", run="cancelled")

    def _failed(self, st: LoopState, text: str) -> None:
        st.failures.append(text)
        self._note(st, "failed", text.splitlines()[0])
        if st.round >= 2:
            self._human(st, Phase.BLOCKED, f"보완 지시 1회 뒤에도 실패해 멈춤 · {text}", run="failed")
            return
        if st.session.providers:
            st.phase = Phase.REMEDIATION
        self._save(st, lambda: self._run_to(st, "failed", text.splitlines()[0]))
        self._dispatch(st, 2, failure=text)

    # --- person's commands --------------------------------------------------------------------------

    def _mark_ended(self, st: LoopState, reason: str) -> None:
        if st.session and not st.session.ended_at:
            st.session.ended_at, st.session.end_reason = iso(self.now()), reason

    def _end_session(self, st: LoopState, reason: str) -> None:
        self._mark_ended(st, reason)
        # a task stopped before its approval is not approved; its Worker had ended before the checks ran
        waiting = f" · {st.task}은(는) 승인되지 않은 채 남음 (새 세션이 먼저 승인을 물음)" \
            if st.phase is Phase.APPROVAL_PENDING else ""
        self._human(st, Phase.STOPPED, f"loop 세션 종료 · {reason}{waiting}",
                    run="cancelled" if st.phase is Phase.APPROVAL_PENDING else None)

    def start(self, session: Session, approved_on: str | None = None) -> LoopState:
        """``approved_on``: the backend kind the person saw when approving; another one now refuses."""

        scheduler.validate(session)
        with self._writing() as backend:
            if approved_on is not None and backend.kind != approved_on:
                raise LoopRefused("승인하는 동안 상태 저장소가 바뀜 (import-store) · loop start를 다시 실행")
            if session.account_alias is not None and self._runs is None:
                raise LoopRefused("사용량 스케줄링에는 store.db가 필요합니다.")
            if session.providers:
                session.contract_digest = plan_fingerprint(Path(session.plan))
                if not session.contract_digest:
                    raise LoopRefused("계획 지문을 확인할 수 없습니다.")
            st = backend.read()
            if st.phase not in (Phase.IDLE, Phase.STOPPED, Phase.DONE):
                raise LoopRefused(f"이전 loop가 {st.phase.value} 단계에 있음 ({st.task or '-'}) · "
                                  "loop status로 확인하고 loop approve 또는 loop reset으로 정리")
            earlier = carryover.fold(st)  # the end of a session approves nothing, and forgets nothing
            st = LoopState(session=session, phase=Phase.IDLE, events=st.events,
                           approvals={"earlier": earlier} if earlier else None)
            st.event(session.approved_at, "session", f"세션 승인 · 작업 {session.max_tasks}개 · {session.max_minutes}분 · "
                     f"{session.note}" + (f" · 검증 명령 목록 {session.checks}" if session.checks else ""))
            self._save(st)
            return st

    def approve(self, note: str, models_checked: str = "") -> LoopState:
        """``models_checked``: for a cross review, how the person told the two Workers' real models apart."""

        with self._writing() as backend:
            st = backend.read()
            if st.phase is not Phase.APPROVAL_PENDING:
                raise LoopRefused(f"승인 대기 중인 작업이 없음 (현재 {st.phase.value})")
            ask = carryover.asking(st)
            local = ask is not None and ask["target"] is not None  # local results on the current code, no Worker run
            tasks = ask["tasks"] if ask is not None else [st.task]
            if not local and not is_run_id(st.orca_run):
                raise LoopRefused("Orca Run ID를 확인할 수 없어 승인하지 않음")
            if cross_review.stale(st):
                self._stale(st)
                raise LoopRefused("STALE · 재검증과 재승인 필요")
            plan_path, results_path, repo = self._paths(st)
            try:
                registry = self._registry(st)
            except CheckConfigError as exc:
                raise LoopRefused(f"검증 명령 목록을 읽을 수 없어 승인하지 않음 · {exc.message}") from None
            try:
                view = inspect(plan_path, results_path, repo, registry)
                states = [(t, view.progress.task(t).state) for t in tasks]
            except (VerificationSetupError, StopIteration):
                raise LoopRefused("작업 정의·결과를 다시 확인할 수 없어 승인하지 않음") from None
            for task, state in states:
                if state is not TaskState.VERIFIED:
                    raise LoopRefused(f"{task}이(가) 지금 코드 기준으로 검증 상태가 아님 ({state.value}) · "
                                      "검증 뒤 코드가 바뀌었는지 확인")
            try:
                known = carryover.sends(st)
            except carryover.Unproven as exc:
                raise LoopRefused(f"{exc} · 마지막 Worker 실행을 확인할 수 없어 승인하지 않음") from None
            runs = {}
            for task in tasks:  # what the question was about; a state of an older version only has the attempt itself
                runs[task] = (ask.get("runs", {}).get(task) if ask is not None else carryover.runs_of(st, task)) or (
                    None if local or not st.attempt else known.upto(task, st.attempt))
                why = known.gap(task, runs[task]) if runs[task] else "어느 Worker 실행에 대해 물었는지 기록이 없음"
                if why:
                    raise LoopRefused(f"{task}: 승인을 물은 대상이 마지막 Worker 실행의 결과인지 확인되지 않아 승인하지 않음 · {why} · "
                                      "loop stop 뒤 새 세션에서 다시 물음")
            where = self._position(st, view)
            if where is None:
                raise LoopRefused(CHANGED_TARGET)
            run = self._runs.find(st.attempt) if self._runs is not None and st.attempt else None
            if run is not None and run.active and run.state != "approval_pending":
                raise LoopRefused(f"store의 {run.id}이(가) {run.state} 상태여서 승인하지 않음 · loop reset --note로 정리")
            if st.session.providers:
                # the run of an earlier session was closed with it; its review record is what counts
                waited = "approval_pending" if ask is None else "cancelled"
                if not run or run.state != waited or not cross_review.recorded_pass(self._runs, st):
                    raise LoopRefused("독립 리뷰 통과 기록 없음")
                if not models_checked.strip():
                    raise LoopRefused("리뷰 모델의 독립성이 확인되지 않음 · 모델 ID는 Worker 자기 보고뿐임 · 두 Worker의 실제 "
                                      "모델을 확인한 뒤 loop approve --models-checked \"확인 내용\" (확인할 수 없으면 승인 보류)")
                candidate = st.last_approval = st.candidate
                self._runs.with_next_save(lambda: cross_review.approved(
                    self._runs, run.id, note, iso(self.now()), candidate, models_checked.strip()))
            elif not (carryover.evidence(view, where, tasks) == ask["target"] if local
                      else self._target_matches(st, st.verified_target)):
                raise LoopRefused(CHANGED_TARGET)
            for task in tasks:
                st.task = task  # the event names it
                st.approved = [*(t for t in st.approved if t != task), task]
                st.event(iso(self.now()), "approved", note or "승인")
            carryover.book(st).update(basis=where, runs={**(st.approvals.get("runs") or {}), **runs})
            st.clear_task()
            st.phase, st.message = Phase.IDLE, None

            def settle() -> None:
                if run is None:
                    return
                if run.active:
                    self._runs.transition(run.id, "succeeded", note or "승인")
                else:  # closed with its session; the run keeps that end, and shows who approved it after all
                    with self._runs.unit() as tx:
                        self._runs._event(tx, run.id, "approved", {"note": note or "승인", "session": st.session.session_id})

            self._save(st, settle)
            return st

    def reset(self, note: str) -> LoopState:
        if not note.strip():
            raise LoopRefused("무엇을 확인했는지 --note로 남겨야 합니다")
        with self._writing() as backend:
            st = backend.read()
            if cross_review.stale(st):
                self._stale(st)
            if st.phase not in (Phase.BLOCKED, Phase.RECONCILE, Phase.APPROVAL_PENDING, Phase.STALE):
                raise LoopRefused(f"reset은 blocked·reconcile·approval_pending에서만 씁니다 (현재 {st.phase.value})")
            # SQLite: the runs this confirmation is about. In reconcile the message named every active one.
            runs = [r for r in self._runs.active() if st.phase is Phase.RECONCILE or r.id == st.attempt] \
                if self._runs is not None else []
            tasks = dict.fromkeys([st.task, *(r.task_id for r in runs)] if st.task else [r.task_id for r in runs])
            if tasks and st.session:
                _, results_path, _ = self._paths(st)
                attempts, _ = read_attempts(results_path)
                for task in tasks:
                    if _unresolved(last_attempts(attempts).get(task)):
                        try:
                            confirm_stopped(results_path, task, note)
                        except (ClaimRefused, VerificationSetupError) as exc:
                            raise LoopRefused(exc.message) from None
            carryover.set_aside(st)
            st.event(iso(self.now()), "reset", note)
            if st.phase is Phase.STALE:
                st.last_approval = None
            st.clear_task()
            st.phase, st.message = Phase.IDLE, None
            self._save(st, lambda: [self._runs.confirm_stopped(run.id, note) for run in runs])
            return st

    def stop(self, reason: str) -> LoopState:
        with self._writing() as backend:
            st = backend.read()
            reason = reason or "사람이 중지"
            if st.phase in (Phase.WAITING, Phase.DISPATCHING, Phase.VERIFYING):
                self._mark_ended(st, reason)
                self._human(st, Phase.RECONCILE, f"loop 세션 종료 · {reason} · {st.task}의 Worker가 아직 돌고 있을 수 "
                            "있음 · Orca에서 확인한 뒤 loop reset --note", run="stop_unknown")
                return st
            self._end_session(st, reason)
            return st
