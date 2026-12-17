"""``worker-handoff@1``: the file a Worker leaves when it stops working on a task (M1-5).

This is not the orchestrator's own execution record (``<results>.handoff.json``,
schema ``handoff@1``). It is the Worker's report, written to the exact path the
instruction names, inside the worktree under ``.orca-loop/handoff/``::

    {
      "schema": "orca-orchestrator/worker-handoff@1",
      "task": "T-1",
      "round_id": "r-1a2b3c4d",
      "status": "done" | "blocked" | "need-input",
      "base_sha": "<HEAD before the work>",
      "head_sha": "<HEAD after the Worker's commit>",
      "summary": "what changed",
      "tests": ["python -m unittest discover -s tests: OK"],
      "next": "what should happen next"
    }

The file only says that the Worker *stopped*. Whether the task is complete is
decided by the local checks on ``head_sha``; the Worker's own claims (tests it
says it ran) are kept for the person, never used as evidence.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

WORKER_HANDOFF_SCHEMA = "orca-orchestrator/worker-handoff@1"
HANDOFF_DIR = ".orca-loop/handoff"
MAX_HANDOFF_BYTES = 64 * 1024
SHA = re.compile(r"^[0-9a-f]{40}$")
FIELDS = ("schema", "task", "round_id", "status", "base_sha", "head_sha", "summary", "tests", "next")


class HandoffStatus(str, Enum):
    DONE = "done"
    BLOCKED = "blocked"
    NEED_INPUT = "need-input"


@dataclass(frozen=True)
class WorkerHandoff:
    task: str
    round_id: str
    status: HandoffStatus
    base_sha: str
    head_sha: str
    summary: str
    tests: tuple[str, ...]
    next: str
    model: str | None = None


class HandoffInvalid(ValueError):
    pass


def handoff_relpath(task_id: str, round_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", task_id)
    return f"{HANDOFF_DIR}/{safe}-{round_id}.json"


def parse_worker_handoff(data: Any, task_id: str, round_id: str) -> WorkerHandoff:
    if not isinstance(data, dict):
        raise HandoffInvalid("JSON 객체가 아님")
    unknown = sorted(set(data) - set(FIELDS))
    missing = [k for k in FIELDS if k not in data]
    if missing:
        raise HandoffInvalid(f"필드 없음: {', '.join(missing)}")
    if unknown:
        raise HandoffInvalid(f"알 수 없는 필드: {', '.join(unknown)}")
    if data["schema"] != WORKER_HANDOFF_SCHEMA:
        raise HandoffInvalid(f"schema가 {WORKER_HANDOFF_SCHEMA}가 아님")
    for key in ("task", "round_id", "status", "base_sha", "head_sha", "summary", "next"):
        if not isinstance(data[key], str):
            raise HandoffInvalid(f"{key}가 문자열이 아님")
    if data["task"] != task_id:
        raise HandoffInvalid(f"task {data['task']!r}가 보낸 작업 {task_id}와 다름")
    if data["round_id"] != round_id:
        raise HandoffInvalid("round_id가 이번 지시와 다름 (이전 지시의 파일일 수 있음)")
    try:
        status = HandoffStatus(data["status"])
    except ValueError:
        raise HandoffInvalid("status는 done, blocked, need-input 중 하나여야 함") from None
    for key in ("base_sha", "head_sha"):
        if not SHA.match(data[key]):
            raise HandoffInvalid(f"{key}는 40자리 소문자 커밋 SHA여야 함")
    if not data["summary"].strip():
        raise HandoffInvalid("summary가 비어 있음")
    tests = data["tests"]
    if not isinstance(tests, list) or not all(isinstance(t, str) for t in tests):
        raise HandoffInvalid("tests는 문자열 목록이어야 함")
    return WorkerHandoff(task_id, round_id, status, data["base_sha"], data["head_sha"], data["summary"].strip(),
                         tuple(tests), data["next"].strip())


def read_worker_handoff(path: Path, task_id: str, round_id: str, *, cross=False) -> WorkerHandoff | None:
    """None while the file does not exist; HandoffInvalid when it exists but cannot be used."""

    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise HandoffInvalid(f"파일을 확인할 수 없음 ({type(exc).__name__})") from None
    if size > MAX_HANDOFF_BYTES:
        raise HandoffInvalid(f"파일이 너무 큼 ({size} bytes)")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise HandoffInvalid(f"JSON으로 읽을 수 없음 ({type(exc).__name__})") from None
    if cross:
        from dataclasses import replace
        from .cross_review import model_id
        if not isinstance(data, dict) or data.get("schema") != "orca-orchestrator/worker-handoff@2":
            raise HandoffInvalid("교차 리뷰에는 모델을 기록한 worker-handoff@2 필요")
        data["schema"] = WORKER_HANDOFF_SCHEMA
        model = data.pop("model", None)
        worker = parse_worker_handoff(data, task_id, round_id)
        return replace(worker, model=model_id(model) if worker.status is HandoffStatus.DONE else None)
    return parse_worker_handoff(data, task_id, round_id)
