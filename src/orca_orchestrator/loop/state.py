"""``loop-state@1``: where the automatic loop stands, kept in one JSON file (M1-1).

The file lives in the loop's state folder, outside the worktree the Worker
edits (default ``~/.orca-orchestrator/loop``, or ``ORCA_LOOP_HOME``). It is
replaced in one step (temporary file + rename, ``write_json``) and only one
process may change it: every command that writes holds ``loop.lock`` for its
whole run (:func:`single_writer`). Because each phase is stored before the
work it describes starts, a restarted process resumes from the stored phase;
a phase whose outcome cannot be known after a restart (a send that may or may
not have reached Orca) becomes ``reconcile`` instead of being repeated.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Iterator

from ..tasks.locks import hold
from ..tasks.verification import write_json

STATE_SCHEMA = "orca-orchestrator/loop-state@1"
STATE_FILE = "loop-state.json"
LOCK_FILE = "loop.lock"
CONFIG_FILE = "config.json"
CONFIRMATIONS_FILE = "confirmations.json"
NOTIFICATIONS_FILE = "notifications.log"
HOME_ENV = "ORCA_LOOP_HOME"
MAX_EVENTS = 200


class Phase(str, Enum):
    IDLE = "idle"  # pick the next task
    DISPATCHING = "dispatching"  # intent recorded; worker-start may be in flight
    WAITING = "waiting_handoff"  # Worker started; waiting for its HANDOFF file and for it to exit
    VERIFYING = "verifying"  # running local checks on the Worker's commit
    APPROVAL_PENDING = "approval_pending"  # checks passed; the person decides
    BLOCKED = "blocked"  # needs the person (second failure, refusal, need-input ...)
    RECONCILE = "reconcile"  # outcome unknown (timeout, lost reply); the person confirms what happened
    STOPPED = "stopped"  # session ended (cap reached or loop stop)
    DONE = "done"  # every task in the plan is verified


HUMAN_PHASES = frozenset({Phase.APPROVAL_PENDING, Phase.BLOCKED, Phase.RECONCILE, Phase.STOPPED, Phase.DONE})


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

    def event(self, at: str, kind: str, text: str) -> None:
        self.events.append({"at": at, "kind": kind, "task": self.task, "round": self.round, "text": text})
        del self.events[:-MAX_EVENTS]

    def clear_task(self) -> None:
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
    if doc["session"] is not None and doc["session"].get("checks") is None:
        del doc["session"]["checks"]  # a session without --checks is stored exactly as before
    return {"schema": STATE_SCHEMA, **doc}


def parse_state(data: Any) -> LoopState:
    if not isinstance(data, dict) or data.get("schema") != STATE_SCHEMA:
        raise StateError(f"{STATE_FILE}: schema가 {STATE_SCHEMA}가 아님")
    body = {k: v for k, v in data.items() if k != "schema"}
    try:
        session = body.pop("session", None)
        phase = Phase(body.pop("phase"))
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
