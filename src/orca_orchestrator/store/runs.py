"""Runs of the store: the state machine, single assignment, one-time dispatch and recovery (M3-3).

A run is one attempt at a task. ``TRANSITIONS`` is the only place that says which state may
follow which; :meth:`RunLedger.transition` refuses anything else before it writes, and every
transition is a ``run_events`` row in the same transaction.

* **timeout, lost, stop_unknown are not ends.** Such a run stays active, so its task cannot be
  assigned again, until a person confirms what happened (:meth:`RunLedger.confirm_stopped`).
* **One active run per task**: the partial UNIQUE index ``runs_one_active_per_task``.
* **A dispatch happens at most once**: :meth:`RunLedger.dispatch` commits the intent (state
  ``dispatching`` and a ``command_receipts`` row) and reads it back before it sends. The same
  command again returns the stored answer, or "unknown" while there is none; it never sends.
* **An end needs proof**: a run whose Worker started leaves ``running`` or ``reconcile`` for an
  ending only with Orca's answer that the Dispatch settled, the process exited and the terminal
  was released, for exactly this run's IDs, or with a person's confirmation.
* **After a restart** :meth:`RunLedger.recover` compares the active runs with what the loop
  remembers and with Orca; what cannot be confirmed becomes ``reconcile``.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from ..orca.errors import OrcaAdapterError
from ..orca.runner import CommandLaunchError, CommandTimeout
from ..orca.workers import (
    SETTLED_STATES,
    TERMINAL_RELEASED,
    StartDisposition,
    WorkerObservation,
    WorkerPhase,
    WorkerStartReceipt,
    is_run_id,
)
from .errors import ReceiptConflictError, StoreError
from .schema import ACTIVE_RUN_STATES, TERMINAL_RUN_STATES
from .store import Store, Transaction

# --- the state machine ---------------------------------------------------------------------

# state -> the states that may follow it. Nothing else is ever written by RunLedger.
TRANSITIONS: dict[str, frozenset[str]] = {
    "prepared": frozenset({"dispatching", "verifying", "cancelled"}),  # assigned; nothing was sent
    "dispatching": frozenset({"running", "failed", "timeout", "lost", "stop_unknown", "reconcile"}),
    "running": frozenset({"verifying", "blocked", "cancelled", "timeout", "lost", "stop_unknown", "reconcile"}),
    "verifying": frozenset({"approval_pending", "succeeded", "failed", "blocked", "cancelled", "timeout", "stop_unknown",
                            "reconcile"}),
    "approval_pending": frozenset({"succeeded", "cancelled", "reconcile"}),
    "timeout": frozenset({"cancelled", "failed"}),
    "lost": frozenset({"cancelled", "failed"}),
    "stop_unknown": frozenset({"cancelled", "failed"}),
    "reconcile": frozenset({"cancelled", "failed"}),
    "succeeded": frozenset(),
    "failed": frozenset(),
    "blocked": frozenset(),
    "cancelled": frozenset(),
}
# Left only with a person's confirmation; Orca's answer alone is not enough.
HELD_STATES = frozenset({"timeout", "lost", "stop_unknown"})
# Transitions that claim the Worker is gone: exit proof for this run, or a person's confirmation.
_NEED_EXIT = frozenset({("running", "verifying"), ("running", "blocked"), ("running", "cancelled"),
                        ("reconcile", "cancelled"), ("reconcile", "failed")})
_NEED_PERSON = frozenset({("verifying", "cancelled")})

DISPATCH_SCOPE = "dispatch"


class RunError(StoreError):
    """A run operation was refused; nothing was written by it."""


class TransitionRefused(RunError):
    def __init__(self, run_id: str, state: str, to: str, why: str):
        self.run_id, self.state, self.to = run_id, state, to
        super().__init__(f"run {run_id}: {state} → {to} 전이를 기록하지 않음 · {why}")


class DispatchRefused(RunError):
    """The task was not assigned or the Worker start was not sent.

    ``detail`` may name local files; the message does not.
    """

    BUSY = "busy"  # held by a live session
    UNRESOLVED = "unresolved"  # an earlier run is not confirmed as ended
    STORAGE = "storage"  # the intent could not be recorded

    def __init__(self, task_id: str, kind: str, message: str, detail: str | None = None):
        self.task_id, self.kind, self.detail = task_id, kind, detail
        super().__init__(message)


@dataclass(frozen=True)
class Run:
    id: str
    task_id: str
    attempt: int
    state: str
    worker: str | None
    base_sha: str | None
    head_sha: str | None
    started_at: str
    ended_at: str | None
    dispatch_id: str | None
    orca_run: str | None

    @property
    def active(self) -> bool:
        return self.state in ACTIVE_RUN_STATES


@dataclass(frozen=True)
class Seen:
    """The outcome of one status query. ``applied``: it is now the run's stored observation."""

    state: str  # running / finishing / exited / unknown
    applied: bool
    reply: WorkerObservation | None = None  # None: no usable reply
    why: str | None = None  # a reply came but is not about this run


@dataclass(frozen=True)
class Expected:
    """What the loop remembers about the run it was working on."""

    run_id: str
    state: str
    dispatch_id: str | None = None
    orca_run: str | None = None


@dataclass
class Recovery:
    confirmed: Run | None = None  # the loop's run, matched with the store and, if running, with Orca
    reply: WorkerObservation | None = None  # Orca's answer that confirmed it
    held: list[tuple[Run, str]] = field(default_factory=list)  # (run, why) a person has to check
    released: list[Run] = field(default_factory=list)  # assigned but provably never sent


Show = Callable[[str, "str | None"], WorkerObservation]  # OrcaCliAdapter.worker_show or a fake
_RUN_COLUMNS = ("id, task_id, attempt, state, worker, base_sha, head_sha, started_at, ended_at, "
                "dispatch_id, orca_run")
_PHASES = {WorkerPhase.WORKING: "running", WorkerPhase.FINISHING: "finishing", WorkerPhase.EXITED: "exited",
           WorkerPhase.UNKNOWN: "unknown"}


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def not_about(run: Run, reply: WorkerObservation) -> str | None:
    """Why ``reply`` says nothing about ``run``: every ID stored for the run must be in the reply."""

    if reply.dispatch_id != run.dispatch_id:
        return "worker-show가 다른 실행에 대해 답함"
    if not is_run_id(run.orca_run):
        return "저장된 Orca Run ID가 없거나 형식이 잘못됨"
    if reply.run_id is None:
        return "Orca의 답에 이 실행의 Run ID가 없음"
    if reply.run_id != run.orca_run:
        return "worker-show가 다른 실행에 대해 답함"
    return None


def command_digest(args: list[str]) -> str:
    return "sha256:" + hashlib.sha256(_dumps(list(args)).encode("utf-8")).hexdigest()


class RunLedger:
    """Runs in one open writer ``Store``. Every public write is one transaction, or joins the open one."""

    def __init__(self, store: Store, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.store = store
        self.now = now
        self._open: dict[str, str] = {}  # task -> run claimed by this process and not released
        self._with_save: list[Callable[[], None]] = []

    def _at(self) -> str:
        return self.now().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    @contextmanager
    def unit(self) -> Iterator[Transaction]:
        """One transaction for several steps: all or nothing."""

        with self.store.joined() as tx:
            yield tx

    def with_next_save(self, step: Callable[[], None]) -> None:
        """Runs ``step`` inside the transaction of the next loop-state save (``StoreStateBackend.save``),
        so a run and the loop state change together or not at all."""

        self._with_save.append(step)

    def run_saved_steps(self) -> None:
        """Called by the save, inside its transaction."""

        steps, self._with_save = self._with_save, []
        for step in steps:
            step()

    @property
    def steps_waiting(self) -> bool:
        return bool(self._with_save)

    # -- reading ---------------------------------------------------------------------------

    def find(self, run_id: str) -> Run | None:
        rows = self.store.query(f"SELECT {_RUN_COLUMNS} FROM runs WHERE id = ?", (run_id,))
        return Run(*rows[0]) if rows else None

    def get(self, run_id: str) -> Run:
        run = self.find(run_id)
        if run is None:
            raise RunError(f"run {run_id}: store에 기록이 없음")
        return run

    def active(self) -> list[Run]:
        """Every run that still holds its task, oldest first."""

        marks = ", ".join("?" for _ in ACTIVE_RUN_STATES)
        return [Run(*r) for r in self.store.query(
            f"SELECT {_RUN_COLUMNS} FROM runs WHERE state IN ({marks}) ORDER BY started_at, rowid", ACTIVE_RUN_STATES)]

    def active_run(self, task_id: str) -> Run | None:
        return next((r for r in self.active() if r.task_id == task_id), None)

    def events(self, run_id: str) -> list[tuple[str, dict[str, Any]]]:
        return [(r["kind"], json.loads(r["payload_json"])) for r in self.store.query(
            "SELECT kind, payload_json FROM run_events WHERE run_id = ? ORDER BY seq", (run_id,))]

    def observation(self, run_id: str) -> sqlite3.Row | None:
        rows = self.store.query("SELECT * FROM run_observations WHERE run_id = ?", (run_id,))
        return rows[0] if rows else None

    def exit_proven(self, run: Run) -> bool:
        """Orca's stored answer proves that exactly this run's Worker ended."""

        row = self.observation(run.id)
        if row is None or row["exit_json"] is None or run.dispatch_id is None or not is_run_id(run.orca_run):
            return False
        proof = json.loads(row["exit_json"])
        settled = proof.pop("settled", None) if isinstance(proof, dict) else None
        return settled in SETTLED_STATES and proof == {
            "run": run.id, "dispatch_id": run.dispatch_id, "orca_run": run.orca_run,
            "liveness": "exited", "terminal": TERMINAL_RELEASED}

    # -- writing states --------------------------------------------------------------------

    def _event(self, tx: Transaction, run_id: str, kind: str, payload: dict[str, Any]) -> None:
        tx.execute(
            "INSERT INTO run_events (run_id, seq, kind, payload_json, created_at) "
            "SELECT ?, coalesce(max(seq), 0) + 1, ?, ?, ? FROM run_events WHERE run_id = ?",
            (run_id, kind, _dumps(payload), self._at(), run_id))

    def transition(self, run_id: str, to: str, reason: str, *, person: str | None = None,
                   head_sha: str | None = None, dispatch_id: str | None = None, orca_run: str | None = None) -> Run:
        """Moves a run to ``to`` and records the event, or raises TransitionRefused and writes nothing.

        ``person`` is what a person said they checked; without it the states that need a
        person, or proof of the Worker's end, are not left.
        """

        with self.unit() as tx:
            run = self.get(run_id)
            if to not in TRANSITIONS[run.state]:
                raise TransitionRefused(run_id, run.state, to, "허용되지 않은 전이")
            person = person.strip() if person else None
            step = (run.state, to)
            if not person and (run.state in HELD_STATES or step in _NEED_PERSON):
                raise TransitionRefused(run_id, run.state, to, "사람이 확인한 내용이 필요함")
            if not person and step in _NEED_EXIT and not self.exit_proven(run):
                raise TransitionRefused(run_id, run.state, to, "Worker 종료 증거나 사람 확인이 없음")
            at = self._at()
            tx.execute(
                "UPDATE runs SET state = ?, head_sha = coalesce(?, head_sha), dispatch_id = coalesce(?, dispatch_id), "
                "orca_run = coalesce(?, orca_run), ended_at = CASE WHEN ? THEN ? ELSE ended_at END WHERE id = ?",
                (to, head_sha, dispatch_id, orca_run, to in TERMINAL_RUN_STATES, at, run_id))
            payload = {"from": run.state, "to": to, "reason": reason}
            for key, value in (("person", person), ("head_sha", head_sha), ("dispatch_id", dispatch_id),
                               ("orca_run", orca_run)):
                if value is not None:
                    payload[key] = value
            self._event(tx, run_id, "transition", payload)
            return self.get(run_id)

    def confirm_stopped(self, run_id: str, note: str) -> Run:
        """A person confirms that nothing of this run is still running; its task may be assigned again."""

        if not note or not note.strip():
            raise RunError("무엇을 확인했는지 남겨야 합니다")
        with self.unit():
            run = self.get(run_id)
            if self._open.get(run.task_id) == run_id:
                raise DispatchRefused(run.task_id, DispatchRefused.BUSY,
                                      f"{run.task_id}을(를) 실행 중인 세션이 있어 기록하지 않음")
            if run.state == "dispatching":
                self.transition(run_id, "reconcile", "전송 결과를 모르는 채 사람이 확인")
            return self.transition(run_id, "cancelled", "사람이 종료를 확인", person=note)

    # -- assigning a task --------------------------------------------------------------------

    def claim(self, task_id: str, *, worker: str, run_id: str | None = None, base_sha: str | None = None,
              repo: Path | None = None, results: Path | None = None, show: Show | None = None) -> "RunClaim":
        """Assigns ``task_id`` to a new run in ``prepared``, or raises DispatchRefused.

        With ``repo``, the handoff@1 files of that checkout other than the session's own
        (``results``) are read too: an unfinished or unreadable one refuses the task.
        """

        self._require_free(task_id)
        if repo is not None:
            from .legacy import check_legacy_records

            check_legacy_records(Path(repo), Path(results) if results is not None else None, task_id, show)
        run_id = run_id or f"run-{uuid.uuid4().hex[:12]}"
        try:
            with self.unit() as tx:
                if not tx.query("SELECT 1 FROM tasks WHERE id = ?", (task_id,)):
                    # not imported as a plan task: no position, never exported
                    tx.execute("INSERT INTO tasks (id, title) VALUES (?, ?)", (task_id, task_id))
                number = tx.query("SELECT coalesce(max(attempt), 0) + 1 FROM runs WHERE task_id = ?", (task_id,))[0][0]
                tx.execute("INSERT INTO runs (id, task_id, attempt, state, worker, base_sha, started_at) "
                           "VALUES (?, ?, ?, 'prepared', ?, ?, ?)", (run_id, task_id, number, worker, base_sha, self._at()))
                self._event(tx, run_id, "assigned", {"to": "prepared", "worker": worker,
                                                     "results": str(results) if results is not None else None})
        except sqlite3.IntegrityError as exc:
            raise DispatchRefused(task_id, DispatchRefused.UNRESOLVED,
                                  f"{task_id}에 이미 활성 run이 있어 배정하지 않음", str(exc)) from None
        except (sqlite3.Error, OSError) as exc:
            raise self._storage(task_id, exc) from exc
        self._open[task_id] = run_id
        return RunClaim(self, run_id, task_id)

    def _require_free(self, task_id: str) -> None:
        if task_id in self._open:
            raise DispatchRefused(task_id, DispatchRefused.BUSY, f"다른 세션이 {task_id}을(를) 실행 중이어서 시작하지 않음")
        run = self.active_run(task_id)
        if run is None:
            return
        if run.state == "prepared":  # its process is gone (one writer) and it never recorded an intent to send
            self.transition(run.id, "cancelled", "보내기 전에 프로세스가 끝남")
        elif run.state in ("running", "reconcile") and self.exit_proven(run):
            self.transition(run.id, "cancelled", "Orca 조회로 Worker 종료 확인")
        else:
            raise DispatchRefused(task_id, DispatchRefused.UNRESOLVED,
                                  f"{task_id}의 이전 실행({run.id} · {run.state})이 끝났는지 확인되지 않아 시작하지 않음")

    @staticmethod
    def _storage(task_id: str, exc: BaseException) -> DispatchRefused:
        return DispatchRefused(task_id, DispatchRefused.STORAGE,
                               f"{task_id}: 실행 기록을 저장하지 못해 보내지 않음 ({type(exc).__name__})", str(exc))

    # -- sending one Worker start ------------------------------------------------------------

    def dispatch(self, run_id: str, args: list[str], start: Callable[[], WorkerStartReceipt], *,
                 intent: Callable[[Callable[[], None]], None] | None = None,
                 answer: Callable[[WorkerStartReceipt, Callable[[], None]], None] | None = None) -> WorkerStartReceipt:
        """Sends one Worker start for a claimed run, at most once for the life of the store.

        ``args`` identify the command (its digest is the receipt's); the same command again
        returns the stored answer, another one for this run raises ReceiptConflictError.
        ``intent(record)`` and ``answer(receipt, record)`` let the caller commit ``record``
        together with something of its own; by default it is a transaction alone. ``start``
        runs outside any transaction, after the intent was committed and read back. An
        exception from it other than a missing answer or an unstartable CLI passes through
        and leaves the run ``dispatching``.
        """

        if self.store.writing:
            raise RunError("열린 트랜잭션 안에서는 보내지 않음")
        digest = command_digest(args)
        task_id = self.get(run_id).task_id
        before = self._command(run_id)
        if before is not None:
            if before["payload_digest"] != digest:
                raise ReceiptConflictError(DISPATCH_SCOPE, run_id, before["payload_digest"], digest)
            return _stored_receipt(before["result_json"])
        if self._open.get(task_id) != run_id:
            raise DispatchRefused(task_id, DispatchRefused.BUSY, f"{task_id}: 배정을 놓은 run으로는 보내지 않음")

        def record_intent() -> None:
            self.store.record_command(DISPATCH_SCOPE, run_id, digest)
            self.transition(run_id, "dispatching", "worker-start 전송 의도 기록")

        try:
            (intent or self._commit)(record_intent)
            stored = self._command(run_id)
            if stored is None or stored["payload_digest"] != digest or self.get(run_id).state != "dispatching":
                raise DispatchRefused(task_id, DispatchRefused.STORAGE,
                                      f"{task_id}: 저장한 전송 의도를 다시 읽을 수 없어 보내지 않음")
        except (sqlite3.Error, OSError) as exc:
            raise self._storage(task_id, exc) from exc

        try:
            receipt = start()
        except CommandTimeout:
            receipt = WorkerStartReceipt(StartDisposition.UNKNOWN, None, None, error="timeout")
        except CommandLaunchError as exc:
            receipt = WorkerStartReceipt(StartDisposition.NOT_STARTED, None, None, error=str(exc))

        def record_answer() -> None:
            self._record_answer(run_id, receipt)

        try:
            if answer is not None:
                answer(receipt, record_answer)
            else:
                self._commit(record_answer)
        except Exception as exc:  # sent, but the answer is not stored: the run stays `dispatching`
            self._with_save.clear()
            return WorkerStartReceipt(StartDisposition.UNKNOWN, None, None,
                                      error=f"전송 결과를 저장하지 못함 ({type(exc).__name__})")
        return receipt

    def _commit(self, record: Callable[[], None]) -> None:
        with self.store.write():
            record()

    def _command(self, run_id: str) -> sqlite3.Row | None:
        rows = self.store.query("SELECT payload_digest, result_json FROM command_receipts "
                                "WHERE scope = ? AND command_key = ?", (DISPATCH_SCOPE, run_id))
        return rows[0] if rows else None

    def _record_answer(self, run_id: str, receipt: WorkerStartReceipt) -> None:
        with self.unit() as tx:
            if receipt.disposition is StartDisposition.STARTED:
                to = "running"
            elif receipt.disposition is StartDisposition.NOT_STARTED:
                to = "failed"
            else:
                to = "timeout" if receipt.error == "timeout" else "lost"
            self.transition(run_id, to, receipt.text(), dispatch_id=receipt.dispatch_id, orca_run=receipt.run_id)
            tx.execute("UPDATE command_receipts SET result_json = ? WHERE scope = ? AND command_key = ?",
                       (_dumps({**asdict(receipt), "disposition": receipt.disposition.value}), DISPATCH_SCOPE, run_id))
            if to == "running":
                tx.execute("INSERT INTO run_observations (run_id, state, text, observed_at) VALUES (?, 'running', ?, ?)",
                           (run_id, receipt.text(), self._at()))

    # -- asking Orca -------------------------------------------------------------------------

    def observe(self, run_id: str, show: Show) -> Seen:
        """Asks Orca about a run and stores the answer, unless a newer question was answered already.

        Questions are numbered as they are asked, so neither the clock nor the order in which
        answers arrive matters. Proof of the end wins over any other answer and is never
        replaced. Nothing is asked about a run without a Dispatch ID. A reply that does not name
        the run's stored Dispatch and Orca Run (:func:`not_about`) is no reply: it is never proof.
        """

        run = self.get(run_id)
        if run.dispatch_id is None:
            return Seen("unknown", False)
        with self.unit() as tx:
            tx.execute("INSERT INTO run_observations (run_id, requested_seq) VALUES (?, 1) "
                       "ON CONFLICT (run_id) DO UPDATE SET requested_seq = requested_seq + 1", (run_id,))
            number = tx.query("SELECT requested_seq FROM run_observations WHERE run_id = ?", (run_id,))[0][0]
        try:
            reply, text = show(run.dispatch_id, run.orca_run), None
        except OrcaAdapterError as exc:
            reply, text = None, f"worker-show 조회 실패 ({exc.category})"
        except ValueError:
            reply, text = None, "worker-show 조회 불가"
        why = None
        if reply is not None:
            text, why = reply.text(), not_about(run, reply)
            if why is not None:
                reply, text = None, why
        state = _PHASES[reply.phase()] if reply is not None else "unknown"
        return Seen(state, self._apply(run, number, state, reply, text), reply, why)

    def _apply(self, asked: Run, number: int, state: str, reply: WorkerObservation | None, text: str | None) -> bool:
        with self.unit() as tx:
            run = self.find(asked.id)
            if run is None or not run.active or (run.dispatch_id, run.orca_run) != (asked.dispatch_id, asked.orca_run):
                return False
            old = self.observation(run.id)
            if self.exit_proven(run) or (state != "exited" and number <= old["applied_seq"]):
                return False
            last = (old["last_state"], old["last_text"], old["last_at"])
            if reply is not None:
                last = (None, None, None)
            elif not old["failed"] and old["observed_at"] is not None:
                last = (old["state"], old["text"], old["observed_at"])
            proof = None
            if state == "exited":
                proof = _dumps({"run": run.id, "dispatch_id": reply.dispatch_id,
                                "orca_run": reply.run_id,
                                "settled": reply.state, "liveness": reply.verdict, "terminal": reply.terminal_state})
            tx.execute(
                "UPDATE run_observations SET applied_seq = max(applied_seq, ?), state = ?, failed = ?, text = ?, "
                "observed_at = ?, last_state = ?, last_text = ?, last_at = ?, exit_json = ? WHERE run_id = ?",
                (number, state, reply is None, text, self._at(), *last, proof, run.id))
            if old["state"] != state:
                self._event(tx, run.id, "observed", {"state": state, "text": text})
            return True

    # -- after a restart -----------------------------------------------------------------------

    def recover(self, expected: Expected | None, show: Show) -> Recovery:
        """Compares every active run with the loop's memory and with Orca (one query per running run).

        * never sent (``prepared``): cancelled, the task is free again;
        * ``dispatching``: whether Orca got the start is unknown, so ``reconcile``;
        * a run the loop does not remember, or remembers with other IDs: ``reconcile``;
        * ``running``: Orca must answer for the same Dispatch and Orca Run, else ``reconcile``;
        * already waiting for a person: reported, not changed.
        """

        out = Recovery()
        for run in self.active():
            if run.task_id in self._open:
                continue  # claimed by this very process
            if run.state == "prepared":
                out.released.append(self.transition(run.id, "cancelled", "보내기 전에 프로세스가 끝남"))
                continue
            if run.state in HELD_STATES or run.state == "reconcile":
                out.held.append((run, "사람 확인을 기다리는 중"))
                continue
            why, reply = self._mismatch(run, expected), None
            if run.state == "dispatching":
                why = "worker-start 전송 결과가 기록되지 않음"
            elif why is None and run.state == "running":
                seen = self.observe(run.id, show)
                reply = seen.reply
                if reply is None:
                    why = seen.why or "Orca에서 이 Dispatch를 확인할 수 없음"
            if why is None:
                out.confirmed, out.reply = run, reply
            else:
                out.held.append((self.transition(run.id, "reconcile", f"재시작 후 대조: {why}"), why))
        return out

    @staticmethod
    def _mismatch(run: Run, expected: Expected | None) -> str | None:
        if expected is None or expected.run_id != run.id:
            return "loop 상태에 없는 활성 run"
        if run.state != expected.state:
            return f"loop 상태로는 {expected.state}인데 store에는 {run.state}"
        if (expected.dispatch_id, expected.orca_run) != (run.dispatch_id, run.orca_run):
            return "loop 상태의 실행 ID와 store의 실행 ID가 다름"
        return None


class RunClaim:
    """This process's hold on one run, from ``RunLedger.claim`` until it is closed."""

    def __init__(self, ledger: RunLedger, run_id: str, task_id: str):
        self.ledger, self.run_id, self.task_id = ledger, run_id, task_id

    def dispatch(self, args: list[str], start: Callable[[], WorkerStartReceipt], **hooks) -> WorkerStartReceipt:
        return self.ledger.dispatch(self.run_id, args, start, **hooks)

    def release(self) -> None:
        """Gives up the hold without writing (what happens when the process dies)."""

        if self.ledger._open.get(self.task_id) == self.run_id:
            del self.ledger._open[self.task_id]

    def close(self) -> None:
        """Releases the hold. A run that was never sent is cancelled; any other keeps its state."""

        self.release()
        run = self.ledger.find(self.run_id)
        if run is not None and run.state == "prepared":
            self.ledger.transition(self.run_id, "cancelled", "보내지 않고 배정을 끝냄")

    def __enter__(self) -> "RunClaim":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _stored_receipt(result_json: str | None) -> WorkerStartReceipt:
    if result_json is None:
        return WorkerStartReceipt(StartDisposition.UNKNOWN, None, None,
                                  error="이미 보낸 명령이며 결과가 기록되지 않음")
    data = json.loads(result_json)
    return WorkerStartReceipt(**{**data, "disposition": StartDisposition(data["disposition"])})


__all__ = [
    "DISPATCH_SCOPE",
    "HELD_STATES",
    "TRANSITIONS",
    "DispatchRefused",
    "Expected",
    "Recovery",
    "Run",
    "RunClaim",
    "RunError",
    "RunLedger",
    "Seen",
    "TransitionRefused",
    "command_digest",
]
