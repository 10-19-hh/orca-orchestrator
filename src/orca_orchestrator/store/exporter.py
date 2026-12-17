"""Rebuild the imported JSON files from the store (M3-2), and write them to a folder.

``build_documents`` rebuilds each document from its rows: the plan from ``requirements``
and ``tasks`` (``spec_json``), the results file from ``check_results``, the execution
record from ``runs`` and ``run_events``; the remaining parts of each file, and the files
that have no rows (loop-state, config, confirmations, approval, flow), come from
``documents.body_json``. The round-trip rule: for every imported file, the rebuilt value is
the file's JSON value (key order and whitespace aside). The importer checks this before it
commits. See docs/store.md.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, Sequence

from ..loop.state import CONFIG_FILE, CONFIRMATIONS_FILE, STATE_FILE
from ..tasks.verification import write_json
from .errors import StoreError
from .store import open_store

# Files of the loop state folder are written under these names; the session's files keep
# the name they had.
HOME_FILE_NAMES = {"loop-state": STATE_FILE, "config": CONFIG_FILE, "confirmations": CONFIRMATIONS_FILE}
# The order files are listed and written in.
KIND_ORDER = ("loop-state", "config", "confirmations", "plan", "results", "handoff", "approval", "flow")


class ExportRefused(StoreError):
    """The store holds nothing to export, or the files cannot be written as asked."""


class Reader(Protocol):
    def query(self, sql: str, params: Sequence[Any] = ()) -> list: ...


@dataclass(frozen=True)
class ExportedFile:
    kind: str
    source: str  # the path the file was imported from
    written: Path


def canonical(value: Any) -> str:
    """One text per JSON value: equal texts mean equal JSON values (true is not 1)."""

    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _has_documents(reader: Reader) -> bool:
    rows = reader.query("SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = 'documents'")
    return bool(rows[0][0])


def _plan(reader: Reader, body: dict[str, Any]) -> dict[str, Any]:
    doc = dict(body)
    doc["requirements"] = [
        {"id": r["id"], "title": r["title"], "acceptance": r["acceptance"]}
        for r in reader.query(
            "SELECT id, title, acceptance FROM requirements WHERE position IS NOT NULL ORDER BY position"
        )
    ]
    doc["tasks"] = [
        json.loads(r["spec_json"])
        for r in reader.query("SELECT spec_json FROM tasks WHERE position IS NOT NULL ORDER BY position")
    ]
    return doc


def _results(reader: Reader, body: dict[str, Any]) -> dict[str, Any]:
    doc = dict(body)
    doc["results"] = [json.loads(r["entry_json"])
                      for r in reader.query("SELECT entry_json FROM check_results ORDER BY position")]
    return doc


def _handoff(reader: Reader, body: dict[str, Any]) -> dict[str, Any]:
    attempts = []
    for run in reader.query("SELECT id FROM runs WHERE position IS NOT NULL ORDER BY position"):
        events = reader.query("SELECT kind, payload_json FROM run_events WHERE run_id = ? ORDER BY seq", (run["id"],))
        head = [e for e in events if e["kind"] == "attempt"]
        if len(head) != 1:
            raise ExportRefused(f"run {run['id']}: 'attempt' 기록이 {len(head)}개 (1개여야 함)")
        attempt = json.loads(head[0]["payload_json"])
        attempt["runs"] = [json.loads(e["payload_json"]) for e in events if e["kind"] == "check_run"]
        attempts.append(attempt)
    doc = dict(body)
    doc["attempts"] = attempts
    return doc


_FROM_ROWS = {"plan": _plan, "results": _results, "handoff": _handoff}


def build_documents(reader: Reader) -> dict[str, tuple[str, Any]]:
    """kind -> (path it was imported from, rebuilt JSON value). Empty when nothing was imported."""

    if not _has_documents(reader):
        return {}
    out: dict[str, tuple[str, Any]] = {}
    for row in reader.query("SELECT kind, path, body_json FROM documents"):
        body = json.loads(row["body_json"])
        build = _FROM_ROWS.get(row["kind"])
        out[row["kind"]] = (row["path"], build(reader, body) if build else body)
    return {kind: out[kind] for kind in KIND_ORDER if kind in out}


def _target_name(kind: str, source: str) -> str:
    if kind in HOME_FILE_NAMES:
        return HOME_FILE_NAMES[kind]
    return Path(source.replace("\\", "/")).name


def export_store(store_path: Path, out_dir: Path) -> list[ExportedFile]:
    """Write every imported document to ``out_dir`` (created if missing). Overwrites nothing:
    when any target file exists, or two documents would get one name, nothing is written."""

    store_path = Path(store_path)
    if not store_path.is_file():
        raise ExportRefused(f"store가 없음: {store_path}")
    with open_store(store_path, readonly=True) as store:
        documents = build_documents(store)
    if not documents:
        raise ExportRefused(f"{store_path}: 가져온 문서가 없음 (먼저 import-store)")
    out_dir = Path(out_dir)
    planned: dict[str, tuple[str, str]] = {}
    for kind, (source, _) in documents.items():
        name = _target_name(kind, source)
        if name.lower() in {n.lower() for n in planned}:
            other = next(k for n, (k, _) in planned.items() if n.lower() == name.lower())
            raise ExportRefused(f"{kind}와 {other} 문서가 같은 이름 {name}으로 나감; 아무것도 쓰지 않음")
        planned[name] = (kind, source)
    existing = [name for name in planned if (out_dir / name).exists()]
    if existing:
        raise ExportRefused(f"{out_dir}에 이미 있는 파일: {', '.join(existing)}; 덮어쓰지 않음")
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, (kind, source) in planned.items():
        target = out_dir / name
        write_json(target, documents[kind][1])
        written.append(ExportedFile(kind, source, target))
    return written
