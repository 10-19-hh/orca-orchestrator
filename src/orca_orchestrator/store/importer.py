"""Import a loop state folder and the session's JSON records into the store (M3-2).

What is read (nothing is ever written to these files):

* the loop state folder (``--home``): ``loop-state.json`` (loop-state@1), ``config.json``,
  ``confirmations.json``;
* the files the session names: the plan (task-plan@1), the results file
  (verification-results@1) and its companions ``<results>.handoff.json`` (handoff@1),
  ``<results>.approval.json`` (approval@1) and ``<results>.flow.json`` (flow-status@1).

Every file is read and checked before the store is touched. Everything then goes in one
``BEGIN IMMEDIATE`` transaction (``Store.write``): rows for the plan (``requirements``,
``tasks``, ``task_deps``), the attempts (``runs``, ``run_events``), the loop's approvals
(``approvals``), the results (``check_results``, ``evidence``) and, for every file, its
original text, sha256 and the parts not held as rows (``documents``). Before it commits, the
transaction rebuilds every document from the rows (``exporter.build_documents``) and rolls
back unless each equals its file's JSON value.

Importing again is idempotent through one command receipt (scope ``import-store``, key
``loop-home``) whose digest covers every file's path and sha256: the same files change
nothing; any change (or another state folder) is refused and nothing is overwritten.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from ..loop.gate import CONFIG_SCHEMA, CONFIRMATIONS_SCHEMA
from ..loop.state import (
    CONFIG_FILE,
    CONFIRMATIONS_FILE,
    STATE_FILE,
    STORE_FILE,
    StateError,
    parse_state,
    single_writer,
)
from ..tasks.contract import PlanFormatError, parse_plan, parse_results
from ..tasks.flow import FlowStatusError, parse_flow_status
from ..tasks.handoff import WORKER_RUN_PREFIX, HandoffFormatError, is_worker_run, parse_handoff
from ..tasks.paths import approval_path, flow_status_path, handoff_path
from ..tasks.review import ApprovalFormatError, parse_approval
from .errors import ReceiptConflictError, StoreError
from .exporter import build_documents, canonical
from .store import Store, Transaction, new_store, open_store

IMPORT_SCOPE = "import-store"
IMPORT_KEY = "loop-home"
MAX_FILE_BYTES = 64 * 1024 * 1024

# Loop phase -> state of the run the loop's current attempt becomes.
PHASE_RUN_STATES = {
    "dispatching": "dispatching",
    "waiting_handoff": "running",
    "verifying": "verifying",
    "approval_pending": "approval_pending",
    "reconcile": "reconcile",
    "blocked": "blocked",
}
LOOP_APPROVAL_KIND = "loop-approve"


class ImportRefused(StoreError):
    """The files cannot be imported as they are; the store was not changed."""


@dataclass(frozen=True)
class SourceFile:
    kind: str
    path: Path
    raw: str | None  # None: the file does not exist
    sha256: str | None = None
    value: Any = None

    @property
    def present(self) -> bool:
        return self.raw is not None


@dataclass(frozen=True)
class ImportResult:
    store_path: Path
    created: bool  # False: the same files were already imported; nothing changed
    files: tuple[SourceFile, ...]
    counts: dict[str, int] = field(default_factory=dict)


# --- reading the files ---------------------------------------------------------------


def _check_schema(expected: str) -> Callable[[Any], None]:
    def check(data: Any) -> None:
        if not isinstance(data, dict) or data.get("schema") != expected:
            raise ValueError(f"schema가 {expected}가 아님")

    return check


_VALIDATE: dict[str, Callable[[Any], Any]] = {
    "loop-state": parse_state,
    "config": _check_schema(CONFIG_SCHEMA),
    "confirmations": _check_schema(CONFIRMATIONS_SCHEMA),
    "plan": parse_plan,
    "results": parse_results,
    "handoff": parse_handoff,
    "approval": parse_approval,
    "flow": parse_flow_status,
}
_FORMAT_ERRORS = (StateError, PlanFormatError, HandoffFormatError, ApprovalFormatError, FlowStatusError, ValueError,
                  TypeError, KeyError)


def read_source(kind: str, path: Path, required: bool = False) -> SourceFile:
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        if required:
            raise ImportRefused(f"{kind} 파일이 없음: {path}") from None
        return SourceFile(kind, path, None)
    except OSError as exc:
        raise ImportRefused(f"{path}: 확인할 수 없음 ({type(exc).__name__})") from None
    if size > MAX_FILE_BYTES:
        raise ImportRefused(f"{path}: 파일이 너무 큼 ({size} bytes)")
    try:
        data = path.read_bytes()
        raw = data.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ImportRefused(f"{path}: 읽을 수 없음 ({type(exc).__name__})") from None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ImportRefused(f"{path}: JSON 형식 오류 ({exc.lineno}행 {exc.colno}열); 아무것도 가져오지 않음") from None
    try:
        canonical(value)  # NaN/Infinity are not JSON values
        _VALIDATE[kind](value)
    except _FORMAT_ERRORS as exc:
        raise ImportRefused(f"{path}: {kind} 형식 오류 ({exc}); 아무것도 가져오지 않음") from None
    return SourceFile(kind, path, raw, hashlib.sha256(data).hexdigest(), value)


def read_sources(home: Path) -> tuple[SourceFile, ...]:
    """Every file an import of ``home`` covers, absent ones included. Raises ImportRefused."""

    home = Path(home).resolve()
    files = [
        read_source("loop-state", home / STATE_FILE),
        read_source("config", home / CONFIG_FILE),
        read_source("confirmations", home / CONFIRMATIONS_FILE),
    ]
    state = files[0]
    session = state.value.get("session") if state.present else None
    if session:
        results = Path(session["results"])
        files += [
            read_source("plan", Path(session["plan"]), required=True),
            read_source("results", results),
            read_source("handoff", handoff_path(results)),
            read_source("approval", approval_path(results)),
            read_source("flow", flow_status_path(results)),
        ]
    if not any(f.present for f in files):
        raise ImportRefused(f"{home}: 가져올 파일이 없음 ({STATE_FILE}, {CONFIG_FILE}, {CONFIRMATIONS_FILE} 모두 없음)")
    return tuple(files)


def sources_digest(files: tuple[SourceFile, ...]) -> str:
    manifest = [[f.kind, str(f.path), f.sha256] for f in files]
    return "sha256:" + hashlib.sha256(canonical(manifest).encode("utf-8")).hexdigest()


# --- writing rows ----------------------------------------------------------------------


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _without(doc: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {k: v for k, v in doc.items() if k not in keys}


def _run_state(attempt: dict[str, Any]) -> str:
    if attempt.get("resolved"):
        return "cancelled"  # the person confirmed it stopped
    state = attempt["state"]
    if state == "running":
        return "running"
    if state == "unknown":
        return "reconcile"
    runs = attempt.get("runs") or []
    if any(r.get("outcome") == "failed" or r.get("end") == "not_started" for r in runs):
        return "failed"
    return "succeeded"


class _Writer:
    def __init__(self, tx: Transaction, files: dict[str, SourceFile]):
        self.tx = tx
        self.files = files
        self.counts: dict[str, int] = {}
        self.attempts_by_task: dict[str, list[str]] = {}
        self.result_runs: dict[str, str] = {}  # result_ref -> attempt id

    def insert(self, table: str, row: dict[str, Any], *, ignore: bool = False) -> None:
        cols = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        verb = "INSERT OR IGNORE" if ignore else "INSERT"
        cur = self.tx.execute(f"{verb} INTO {table} ({cols}) VALUES ({marks})", tuple(row.values()))
        self.counts[table] = self.counts.get(table, 0) + max(cur.rowcount, 0)

    def document(self, f: SourceFile, body: Any) -> None:
        self.insert("documents", {"kind": f.kind, "path": str(f.path), "sha256": f.sha256, "raw": f.raw,
                                  "body_json": _dumps(body)})

    def plan(self, f: SourceFile) -> None:
        doc = f.value
        self.document(f, _without(doc, "requirements", "tasks"))
        for i, r in enumerate(doc["requirements"]):
            self.insert("requirements", {"id": r["id"], "title": r["title"], "acceptance": r["acceptance"],
                                         "position": i})
        for i, t in enumerate(doc["tasks"]):
            self.insert("tasks", {"id": t["id"], "title": t["title"], "spec_json": _dumps(t), "position": i})
        for t in doc["tasks"]:
            for dep in t.get("depends_on", []):
                if dep == t["id"]:
                    raise ImportRefused(f"계획: 작업 {dep}이(가) 자기 자신에 의존함")
                if not self.tx.query("SELECT 1 FROM tasks WHERE id = ?", (dep,)):
                    raise ImportRefused(f"계획: 작업 {t['id']}의 depends_on {dep!r}이(가) 계획에 없음")
                self.insert("task_deps", {"task_id": t["id"], "depends_on": dep})

    def _ensure_task(self, task_id: str) -> None:
        # An attempt of a task the plan no longer has: a row without position, never exported as a plan task.
        if not self.tx.query("SELECT 1 FROM tasks WHERE id = ?", (task_id,)):
            self.insert("tasks", {"id": task_id, "title": task_id, "spec_json": "{}", "position": None})

    def handoff(self, f: SourceFile, loop_state: dict[str, Any] | None) -> None:
        doc = f.value
        self.document(f, _without(doc, "attempts"))
        current = None
        if loop_state and loop_state.get("attempt") and loop_state.get("phase") in PHASE_RUN_STATES:
            current = (loop_state["attempt"], loop_state.get("task"), PHASE_RUN_STATES[loop_state["phase"]])
        for i, a in enumerate(doc["attempts"]):
            task = a["task"]
            self._ensure_task(task)
            number = len(self.attempts_by_task.setdefault(task, [])) + 1
            self.attempts_by_task[task].append(a["attempt"])
            state = _run_state(a)
            if current and current[0] == a["attempt"] and current[1] == task:
                state = current[2]
            sent = next((r for r in reversed(a.get("runs") or []) if is_worker_run(r.get("run_id"))), {})
            self.insert("runs", {"id": a["attempt"], "task_id": task, "attempt": number, "state": state,
                                 "worker": a.get("executor"), "base_sha": a.get("base_sha"), "head_sha": None,
                                 "started_at": a["started_at"], "ended_at": a.get("ended_at"), "position": i,
                                 "dispatch_id": sent["run_id"][len(WORKER_RUN_PREFIX):] if sent else None,
                                 "orca_run": sent.get("orca_run")})
            self.insert("run_events", {"run_id": a["attempt"], "seq": 1, "kind": "attempt",
                                       "payload_json": _dumps(_without(a, "runs")), "created_at": a["started_at"]})
            for j, r in enumerate(a.get("runs") or []):
                self.insert("run_events", {"run_id": a["attempt"], "seq": j + 2, "kind": "check_run",
                                           "payload_json": _dumps(r), "created_at": r["started_at"]})
                if r.get("result_ref"):
                    self.result_runs[r["result_ref"]] = a["attempt"]

    def results(self, f: SourceFile) -> None:
        doc = f.value
        self.document(f, _without(doc, "results"))
        name = f.path.name
        for i, entry in enumerate(doc["results"]):
            ref = f"{name}#{entry['task']}/{entry['check']}"
            run_id = self.result_runs.get(ref)
            self.insert("check_results", {"position": i, "task_id": entry["task"], "check_id": entry["check"],
                                          "outcome": entry["outcome"], "run_id": run_id, "entry_json": _dumps(entry)})
            if run_id is not None:
                self.insert("evidence", {"id": f"{run_id}#{entry['task']}/{entry['check']}", "run_id": run_id,
                                         "kind": f"check:{entry['check']}",
                                         "location": entry.get("evidence") or ref, "sha256": None}, ignore=True)

    def approvals(self, state: dict[str, Any]) -> None:
        session = state.get("session") or {}
        events = state.get("events") or []
        for task in dict.fromkeys(state.get("approved") or []):
            runs = self.attempts_by_task.get(task)
            if not runs:
                continue  # no attempt left to attach it to; it stays in the loop-state document
            event = next((e for e in reversed(events) if e.get("kind") == "approved" and e.get("task") == task), None)
            self.insert("approvals", {
                "id": f"{session.get('session_id', '-')}:{task}", "run_id": runs[-1], "kind": LOOP_APPROVAL_KIND,
                "decision": "approved", "decided_by": "loop approve",
                "note": (event or {}).get("text") or "",
                "decided_at": (event or {}).get("at") or state.get("updated_at") or session.get("approved_at"),
            }, ignore=True)


def _write_all(tx: Transaction, files: tuple[SourceFile, ...]) -> dict[str, int]:
    present = {f.kind: f for f in files if f.present}
    w = _Writer(tx, present)
    state = present.get("loop-state")
    for kind in ("loop-state", "config", "confirmations", "approval", "flow"):
        if kind in present:
            w.document(present[kind], present[kind].value)
    if "plan" in present:
        w.plan(present["plan"])
    if "handoff" in present:
        w.handoff(present["handoff"], state.value if state else None)
    if "results" in present:
        w.results(present["results"])
    if state is not None:
        w.approvals(state.value)

    rebuilt = build_documents(tx)
    for kind, f in present.items():
        got = rebuilt.get(kind)
        if got is None or canonical(got[1]) != canonical(f.value):
            raise ImportRefused(f"{f.path}: store에서 다시 만든 {kind} 문서가 원본과 다름; 가져오지 않음 (롤백)")
    extra = set(rebuilt) - set(present)
    if extra:
        raise ImportRefused(f"store에 이번에 가져오지 않은 문서가 있음: {', '.join(sorted(extra))}; 가져오지 않음 (롤백)")
    return w.counts


def _conflict_message(store: Store, files: tuple[SourceFile, ...], exc: ReceiptConflictError) -> str:
    rows = store.query("SELECT result_json FROM command_receipts WHERE scope = ? AND command_key = ?",
                       (IMPORT_SCOPE, IMPORT_KEY))
    receipt = json.loads(rows[0]["result_json"]) if rows and rows[0]["result_json"] else {}
    origin = receipt.get("home")
    # The files as they were imported (the receipt), not the documents rows: with the SQLite
    # loop backend the loop-state row changes after the import while loop-state.json does not.
    if isinstance(receipt.get("files"), list):
        stored = {kind: (path, sha) for kind, path, sha in receipt["files"]}
    else:
        stored = {r["kind"]: (r["path"], r["sha256"]) for r in store.query("SELECT kind, path, sha256 FROM documents")}
    changed = []
    for f in files:
        before = stored.get(f.kind)
        now = (str(f.path), f.sha256) if f.present else None
        if before != now:
            changed.append(f"{f.kind} ({f.path}: {'없어짐' if not f.present else '새 파일' if before is None else '바뀜'})")
    detail = "; ".join(changed) if changed else "파일 목록이 다름"
    return (f"이 store에는 이미 다른 내용을 가져왔습니다 (가져온 곳: {origin or '알 수 없음'}). "
            f"원본이 바뀌었거나 다른 상태 폴더입니다: {detail}. 덮어쓰지 않고 아무것도 바꾸지 않았습니다. "
            "다시 가져오려면 새 store 경로를 쓰세요.")


def import_sources(store: Store, home: Path, files: tuple[SourceFile, ...]) -> ImportResult:
    digest = sources_digest(files)
    receipt_body = _dumps({"home": str(Path(home).resolve()),
                           "files": [[f.kind, str(f.path), f.sha256] for f in files if f.present]})
    counts: dict[str, int] = {}
    try:
        with store.write() as tx:
            receipt = Store._record_command(tx, IMPORT_SCOPE, IMPORT_KEY, digest, receipt_body)
            if receipt.created:
                counts = _write_all(tx, files)
    except ReceiptConflictError as exc:
        raise ImportRefused(_conflict_message(store, files, exc)) from None
    except sqlite3.IntegrityError as exc:
        raise ImportRefused(f"store의 제약을 어기는 기록이 있어 가져오지 않음 (롤백): {exc}") from None
    return ImportResult(store.path, receipt.created, files, counts)


def import_home(home: Path, store_path: Path | None = None) -> ImportResult:
    """Import ``home`` into ``store_path`` (default ``home/store.db``), holding ``loop.lock``.

    ``home/store.db`` is what makes the loop leave loop-state.json, so a new store appears there
    only after the whole import committed (``new_store``); a refused import leaves no file. A
    store that already exists is changed in one transaction.

    Raises StateError when a loop process runs (loop.lock held), ImportRefused when the files
    cannot be imported, StoreError (WriterLockedError ...) when the store cannot be opened.
    """

    home = Path(home)
    if not home.is_dir():
        raise ImportRefused(f"상태 폴더가 없음: {home}")
    store_path = Path(store_path) if store_path is not None else home / STORE_FILE
    with single_writer(home):
        files = read_sources(home)
        if store_path.exists():
            with open_store(store_path) as store:
                return import_sources(store, home, files)
        with new_store(store_path) as store:
            result = import_sources(store, home, files)
        return replace(result, store_path=store_path.resolve())
