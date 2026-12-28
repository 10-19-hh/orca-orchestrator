"""``loop-state@1``: where the automatic loop stands (M1-1), kept by a state backend (M3-2).

The state lives in the loop's state folder, outside the worktree the Worker
edits (default ``~/.orca-orchestrator/loop``, or ``ORCA_LOOP_HOME``). Two
backends hold it (:func:`select_backend`):

* :class:`JsonStateBackend` (default): ``loop-state.json``, replaced in one step
  (temporary file + rename, ``write_json``).
* :class:`StoreStateBackend`, used when the folder has ``store.db`` (after
  ``loop import-store``): the ``loop-state`` row of the store's ``documents``
  table, changed in one ``BEGIN IMMEDIATE`` transaction (``Store.write``).

Only one process may change the state: every command that writes holds
``loop.lock`` for its whole run (:func:`single_writer`), and the SQLite backend
also holds the store's writer lock. Because each phase is stored before the
work it describes starts, a restarted process resumes from the stored phase;
a phase whose outcome cannot be known after a restart (a send that may or may
not have reached Orca) becomes ``reconcile`` instead of being repeated.
"""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Iterator, Protocol

from ..tasks.locks import hold
from ..tasks.verification import write_json

DEFAULT_CHECK_TIMEOUT_MINUTES = 30  # the full Windows suite takes about 10 minutes
MAX_CHECK_TIMEOUT_MINUTES = 1440
STATE_SCHEMA = "orca-orchestrator/loop-state@1"
STATE_FILE = "loop-state.json"
STORE_FILE = "store.db"
STATE_DOCUMENT_KIND = "loop-state"
LOCK_FILE = "loop.lock"
CONFIG_FILE = "config.json"
CONFIRMATIONS_FILE = "confirmations.json"
NOTIFICATIONS_FILE = "notifications.log"
HOME_ENV = "ORCA_LOOP_HOME"
MAX_EVENTS = 200
# The fields of LoopState that say what waits for approval; ``approvals`` keeps them with "provider" and "start".
PENDING_FIELDS = ("task", "round", "round_id", "attempt", "dispatch_id", "orca_run", "dispatched_at", "base_sha",
                  "handoff_file", "handoff_seen_at", "verified_target", "candidate", "review_hash", "review_round",
                  "implementation")


class Phase(str, Enum):
    REVIEW_READY = "review_ready"
    REMEDIATION = "remediation"
    STALE = "STALE"
    WAITING_FOR_RESET = "WAITING_FOR_RESET"
    RECHECK_REQUIRED = "RECHECK_REQUIRED"
    NEED_USAGE = "UNKNOWN"
    IDLE = "idle"  # pick the next task
    DISPATCHING = "dispatching"  # intent recorded; worker-start may be in flight
    WAITING = "waiting_handoff"  # Worker started; waiting for its HANDOFF file and for it to exit
    VERIFYING = "verifying"  # running local checks on the Worker's commit
    APPROVAL_PENDING = "approval_pending"  # checks passed; the person decides
    BLOCKED = "blocked"  # needs the person (second failure, refusal, need-input ...)
    RECONCILE = "reconcile"  # outcome unknown (timeout, lost reply); the person confirms what happened
    STOPPED = "stopped"  # session ended (cap reached or loop stop)
    DONE = "done"  # every task in the plan is verified


WAIT_PHASES = frozenset({Phase.WAITING_FOR_RESET, Phase.RECHECK_REQUIRED, Phase.NEED_USAGE})
HUMAN_PHASES = WAIT_PHASES | {Phase.STALE, Phase.APPROVAL_PENDING, Phase.BLOCKED, Phase.RECONCILE, Phase.STOPPED, Phase.DONE}


class StateError(Exception):
    pass


@dataclass
class Session:
    session_id: str
    approved_at: str
    note: str
    provider: str
    plan: str
    results: str
    repo: str
    max_tasks: int
    max_minutes: int
    ended_at: str | None = None
    end_reason: str | None = None
    checks: str | None = None  # absolute path of the check-allowlist@1 file (loop start --checks); None: built-in only
    account_alias: str | None = None
    max_retries: int = 3
    max_wait_minutes: int = 60
    providers: list[str] | None = None
    contract_digest: str | None = None
    check_timeout_minutes: int | None = None  # one local check (loop start --check-timeout-minutes); None: the default

    def check_timeout_seconds(self) -> float:
        return 60.0 * (DEFAULT_CHECK_TIMEOUT_MINUTES if self.check_timeout_minutes is None else self.check_timeout_minutes)


@dataclass
class LoopState:
    session: Session | None = None
    phase: Phase = Phase.IDLE
    task: str | None = None
    round: int = 0  # 1: first instruction, 2: the one remediation
    round_id: str | None = None  # nonce the Worker must echo in its HANDOFF file
    attempt: str | None = None  # execution record attempt that holds the worker-start
    dispatch_id: str | None = None
    orca_run: str | None = None
    dispatched_at: str | None = None
    base_sha: str | None = None  # HEAD when the instruction was sent
    handoff_file: str | None = None
    handoff_seen_at: str | None = None
    failures: list[str] = field(default_factory=list)  # failure summaries of the current task
    tasks_started: list[str] = field(default_factory=list)  # in this session
    approved: list[str] = field(default_factory=list)  # tasks the person approved in this session
    message: str | None = None  # why the loop stopped at a human point
    updated_at: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    waiting_since: str | None = None
    retries: int = 0
    candidate: dict[str, Any] | None = None
    last_approval: dict[str, Any] | None = None
    review_hash: str | None = None
    review_round: int = 0
    implementation: dict[str, Any] | None = None
    review_rounds: dict[str, int] = field(default_factory=dict)  # task -> reviews sent in this session; reset keeps it

    verified_target: str | None = None  # single-provider approval must match the verified inputs
    verification_retry: dict[str, str] | None = None  # only a local check timeout after a completed HANDOFF
    approvals: dict[str, Any] | None = None  # what earlier sessions sent and the person approved (loop.carryover)

    def event(self, at: str, kind: str, text: str) -> None:
        self.events.append({"at": at, "kind": kind, "task": self.task, "round": self.round, "text": text})
        del self.events[:-MAX_EVENTS]

    def reviews_used(self) -> int:
        """Reviews of the current task this session spent (a state saved before review_rounds has only review_round)."""

        return max(self.review_rounds.get(self.task, 0), self.review_round)

    def clear_task(self) -> None:
        self.verified_target = None
        self.verification_retry = None
        if self.approvals:
            self.approvals.pop("asking", None)
        self.implementation = None
        self.candidate, self.review_hash, self.review_round = None, None, 0
        self.task, self.round, self.round_id, self.attempt = None, 0, None, None
        self.dispatch_id = self.orca_run = self.dispatched_at = self.base_sha = None
        self.handoff_file = self.handoff_seen_at = None
        self.failures = []


def default_home(environ: dict[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    value = env.get(HOME_ENV)
    return Path(value) if value else Path.home() / ".orca-orchestrator" / "loop"


def state_document(st: LoopState) -> dict[str, Any]:
    doc = asdict(st)
    doc["phase"] = st.phase.value
    if st.verified_target is None:
        del doc["verified_target"]
    if st.verification_retry is None:
        del doc["verification_retry"]
    if not st.approvals:
        del doc["approvals"]
    if not (st.session and st.session.providers):
        for key in ("candidate", "last_approval", "review_hash", "review_round", "implementation", "review_rounds"):
            del doc[key]
    if st.session and st.session.providers is None:
        del doc["session"]["providers"], doc["session"]["contract_digest"]
    if st.waiting_since is None:
        del doc["waiting_since"], doc["retries"]
    if st.session and st.session.account_alias is None:
        for key in ("account_alias", "max_retries", "max_wait_minutes"):
            del doc["session"][key]
    if doc["session"] is not None and doc["session"].get("check_timeout_minutes") is None:
        del doc["session"]["check_timeout_minutes"]  # a session with the default is stored exactly as before
    if doc["session"] is not None and doc["session"].get("checks") is None:
        del doc["session"]["checks"]  # a session without --checks is stored exactly as before
    return {"schema": STATE_SCHEMA, **doc}


def _check_approvals(value: Any) -> None:
    """An ``approvals`` that cannot be read must not look like one that says nothing (ValueError)."""

    def texts(items: Any) -> bool:
        return isinstance(items, list) and all(isinstance(x, str) for x in items)

    def basis(x: Any) -> bool:
        return x is None or (isinstance(x, dict) and set(x) == {"head", "plan", "checks"})

    def runs(x: Any) -> bool:
        return x is None or (isinstance(x, dict) and set(x) == {"last", "known"} and texts(x["known"])
                             and (x["last"] is None or isinstance(x["last"], str)))

    def record(r: Any) -> bool:  # "runs" is missing in a record written before it existed
        return (isinstance(r, dict) and {*r, "runs"} == {"task", "results", "session", "approved", "basis", "review",
                                                         "pending", "runs"} and runs(r.get("runs"))
                and texts([r["task"], r["results"], r["session"]]) and isinstance(r["approved"], bool)
                and basis(r["basis"]) and (r["review"] is None or isinstance(r["review"], dict))
                and (r["pending"] is None or (isinstance(r["pending"], dict)
                                              and set(r["pending"]) == {*PENDING_FIELDS, "provider", "start"})))

    shapes = {
        "earlier": lambda v: isinstance(v, list) and all(map(record, v)),
        "standing": texts, "redo": texts, "basis": basis,
        "start": lambda v: isinstance(v, dict) and set(v) == {"task", "head"},
        "runs": lambda v: isinstance(v, dict) and all(map(runs, v.values())),
        "asking": lambda v: (isinstance(v, dict) and {*v, "runs"} == {"tasks", "target", "again", "runs"}
                             and texts(v["tasks"]) and bool(v["tasks"])
                             and isinstance(v.get("runs", {}), dict) and all(map(runs, v.get("runs", {}).values()))),
    }
    if value is not None and not (isinstance(value, dict) and all(k in shapes and shapes[k](v) for k, v in value.items())):
        raise ValueError("approvals")


def parse_state(data: Any) -> LoopState:
    if not isinstance(data, dict) or data.get("schema") != STATE_SCHEMA:
        raise StateError(f"{STATE_FILE}: schema가 {STATE_SCHEMA}가 아님")
    body = {k: v for k, v in data.items() if k != "schema"}
    try:
        session = body.pop("session", None)
        phase = Phase(body.pop("phase"))
        _check_approvals(body.get("approvals"))
        st = LoopState(session=Session(**session) if session else None, phase=phase, **body)
    except (TypeError, ValueError, KeyError) as exc:
        raise StateError(f"{STATE_FILE} 형식 오류 ({exc})") from None
    return st


def read_state(home: Path) -> LoopState:
    path = home / STATE_FILE
    if not path.exists():
        return LoopState()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StateError(f"{STATE_FILE}을(를) 읽을 수 없음 ({type(exc).__name__})") from None
    return parse_state(data)


def save_state(home: Path, st: LoopState, at: str) -> None:
    st.updated_at = at
    home.mkdir(parents=True, exist_ok=True)
    write_json(home / STATE_FILE, state_document(st))


@contextmanager
def single_writer(home: Path) -> Iterator[None]:
    """Holds the loop's writer lock for the block, or raises StateError when another process has it."""

    home.mkdir(parents=True, exist_ok=True)
    held = hold(home / LOCK_FILE)
    if held is None:
        raise StateError("다른 loop 프로세스가 실행 중입니다 (loop.lock). 그 프로세스를 끝낸 뒤 다시 실행하세요.")
    try:
        yield
    finally:
        held.release()


def read_json_file(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StateError(f"{path.name}을(를) 읽을 수 없음 ({type(exc).__name__})") from None


# --- state backends (M3-2) ---------------------------------------------------------------


class StateBackend(Protocol):
    """Where the loop keeps loop-state@1. ``writer()`` is held around every command that writes.

    It yields the store's run ledger (``store.runs.RunLedger``), or None for loop-state.json.
    """

    kind: str  # "json" or "store"
    home: Path

    def read(self) -> LoopState: ...

    def save(self, st: LoopState, at: str) -> None: ...

    def writer(self) -> Any: ...  # a context manager: loop.lock, then opened()

    def opened(self) -> Any: ...  # the same without loop.lock, for a caller that holds it

    def describe(self) -> str | None: ...  # the line ``loop status`` prints; None: print nothing


class JsonStateBackend:
    """``loop-state.json`` in the state folder (the default; every command behaves as before M3-2)."""

    kind = "json"

    def __init__(self, home: Path):
        self.home = Path(home)

    def read(self) -> LoopState:
        return read_state(self.home)

    def save(self, st: LoopState, at: str) -> None:
        save_state(self.home, st, at)

    @contextmanager
    def writer(self) -> Iterator[None]:
        with single_writer(self.home):
            yield

    @contextmanager
    def opened(self) -> Iterator[None]:
        yield

    def describe(self) -> str | None:
        return None


def state_text(doc: dict[str, Any]) -> str:
    """The text ``loop-state.json`` would hold for ``doc`` (``write_json``'s format)."""

    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


class StoreStateBackend:
    """The ``loop-state`` row of ``documents`` in the SQLite store (``<home>/store.db``).

    Each save is one ``Store.write()`` transaction (BEGIN IMMEDIATE) that replaces the row's
    ``body_json`` (the document), ``raw`` (the text loop-state.json would hold) and ``sha256``,
    reads the row back and rolls back unless it equals the document. ``path`` keeps the file
    the state was imported from. ``writer()`` holds loop.lock and then the store's writer lock
    for the whole command; a store another process has open as writer is refused (StateError).
    It yields the run ledger (M3-3); run changes given to ``RunLedger.with_next_save`` are made
    in the transaction of the next save.
    Reads outside ``writer()`` open the store read-only (no lock).
    """

    kind = "store"

    def __init__(self, home: Path, store_path: Path | None = None):
        self.home = Path(home)
        self.path = Path(store_path) if store_path is not None else self.home / STORE_FILE
        self._store = None  # the writer Store while writer() is held
        self._runs = None  # and its RunLedger

    # -- the lock ------------------------------------------------------------------------

    @contextmanager
    def writer(self) -> Iterator[Any]:
        if self._store is not None:
            raise StateError("이 프로세스가 이미 loop 상태를 쓰는 중입니다 (store writer)")
        with single_writer(self.home), self.opened() as runs:
            yield runs

    @contextmanager
    def opened(self) -> Iterator[Any]:
        from ..store.errors import StoreError, WriterLockedError
        from ..store.runs import RunLedger
        from ..store.store import open_store

        if self._store is not None:
            raise StateError("이 프로세스가 이미 loop 상태를 쓰는 중입니다 (store writer)")
        try:
            store = open_store(self.path)
        except WriterLockedError:
            raise StateError(
                f"다른 프로세스가 {self.path.name}을(를) writer로 열고 있어 loop 명령을 실행하지 않습니다 "
                f"({self.path}). 그 프로세스를 끝낸 뒤 다시 실행하세요.") from None
        except StoreError as exc:
            raise StateError(f"{self.path.name}을(를) 열 수 없음 ({exc})") from None
        self._store, self._runs = store, RunLedger(store)
        try:
            yield self._runs
        except StoreError as exc:  # a run operation the engine did not expect: nothing more is done
            raise StateError(f"{self.path.name}: {exc}") from exc
        finally:
            self._store = self._runs = None
            store.close()

    # -- reading -------------------------------------------------------------------------

    def read(self) -> LoopState:
        from ..store.errors import StoreError
        from ..store.store import open_store

        if self._store is not None:
            return self._parse(_stored_state(self._store))
        if not self.path.is_file():
            return LoopState()
        try:
            with open_store(self.path, readonly=True) as store:
                body = _stored_state(store)
        except StoreError as exc:
            raise StateError(f"{self.path.name}을(를) 읽을 수 없음 ({exc})") from None
        return self._parse(body)

    def _parse(self, body: Any) -> LoopState:
        if body is not None:
            return parse_state(body)
        if (self.home / STATE_FILE).exists():  # e.g. left by an import that failed before Review r1
            raise StateError(f"{self.path.name}에 loop 상태가 없는데 이관하지 않은 {STATE_FILE}이 있음 · "
                             "loop import-store로 이관한 뒤 다시 실행하세요.")
        return LoopState()

    # -- writing -------------------------------------------------------------------------

    def save(self, st: LoopState, at: str) -> None:
        if self._store is None:
            with self.writer():
                self.save(st, at)
            return
        st.updated_at = at
        doc = state_document(st)
        text = state_text(doc)
        body = json.dumps(doc, ensure_ascii=False, allow_nan=False)
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        with self._store.write() as tx:
            self._runs.run_saved_steps()
            cur = tx.execute("UPDATE documents SET raw = ?, sha256 = ?, body_json = ? WHERE kind = ?",
                             (text, sha, body, STATE_DOCUMENT_KIND))
            if cur.rowcount == 0:
                tx.execute("INSERT INTO documents (kind, path, sha256, raw, body_json) VALUES (?, ?, ?, ?, ?)",
                           (STATE_DOCUMENT_KIND, str((self.home / STATE_FILE).resolve()), sha, text, body))
            check_saved_state(tx, doc)

    def describe(self) -> str | None:
        line = "상태 저장: store.db 사용 중"
        if (self.home / STATE_FILE).exists():
            line += ", loop-state.json은 가져오기 원본(읽지 않음)"
        return f"{line} ({self.path})"


def _stored_state(reader: Any) -> Any:
    """The stored loop-state document (parsed body_json), or None when the store has none."""

    has_table = reader.query("SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = 'documents'")
    if not has_table[0][0]:
        return None
    rows = reader.query("SELECT body_json FROM documents WHERE kind = ?", (STATE_DOCUMENT_KIND,))
    if not rows:
        return None
    try:
        return json.loads(rows[0]["body_json"])
    except ValueError:
        raise StateError(f"{STORE_FILE}: loop-state 행을 읽을 수 없음") from None


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def check_saved_state(tx: Any, doc: dict[str, Any]) -> None:
    """Inside the save transaction: the row reads back as ``doc``, or StateError (and the save rolls back)."""

    got = _stored_state(tx)
    if got is None or _canonical(got) != _canonical(doc):
        raise StateError(f"{STORE_FILE}: 저장한 loop-state를 다시 읽은 값이 다름 (롤백)")


def select_backend(home: Path) -> JsonStateBackend | StoreStateBackend:
    """``store.db`` in the state folder: the SQLite backend; otherwise ``loop-state.json`` (as before M3-2).

    ``import-store`` can change the answer until loop.lock is held: a command that writes uses
    :func:`locked_backend`.
    """

    home = Path(home)
    if (home / STORE_FILE).is_file():
        return StoreStateBackend(home)
    return JsonStateBackend(home)


@contextmanager
def locked_backend(home: Path) -> Iterator[tuple[StateBackend, Any]]:
    """Takes loop.lock, then chooses the backend and opens it: (backend, its run ledger or None)."""

    home = Path(home)
    with single_writer(home):
        backend = select_backend(home)
        with backend.opened() as runs:
            yield backend, runs
