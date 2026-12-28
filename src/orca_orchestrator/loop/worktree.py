"""One state folder at a time may have unfinished work in a worktree (Review r1, blocker 2).

The store's "one active run per task" holds inside one database. Two state folders (``--home``)
on the same worktree have two databases, so what they share is kept with the worktree itself:
``orca-loop/holder.json`` in its private Git folder (``git rev-parse --absolute-git-dir``; a linked
worktree has its own). Git resolves every spelling, junction or subfolder of a worktree to that
one folder, and nothing there is ever committed.

``holder.json`` only names the state folder that sent last. Whether it still has unfinished work
is read from that folder's own state, so nothing has to be cleaned up when a task ends:

* its loop is between tasks (idle, stopped, done) and its store has no active run: the worktree is free;
* anything else, including a state that cannot be read: refused, whatever the task.

It also names the attempt of that send and its results file. The execution record next to the results
(handoff@1) has the same attempt; when it does not, it has lost its latest entry (:func:`last_send`).

``holder.lock`` is held from that check until the answer to worker-start is stored, so a second
process finds either the lock or a stored phase that says a task is under way.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from ..tasks.codebase import GitError, GitReader
from ..tasks.locks import hold
from ..tasks.verification import write_json
from .state import Phase, StateError, select_backend

HOLDER_SCHEMA = "orca-orchestrator/worktree-holder@1"
FOLDER = "orca-loop"
HOLDER_FILE = "holder.json"
LOCK_FILE = "holder.lock"
FREE_PHASES = frozenset({Phase.IDLE, Phase.STOPPED, Phase.DONE})


class WorktreeHeld(Exception):
    """Another state folder may have unfinished work here; nothing was sent."""

    def __init__(self, message: str, *, busy: bool = False):
        super().__init__(message)
        self.busy = busy


def holder_folder(repo: Path) -> Path:
    try:
        return Path(GitReader(repo).run("rev-parse", "--absolute-git-dir").strip()) / FOLDER
    except GitError as exc:
        raise WorktreeHeld(f"worktree의 Git 폴더를 확인할 수 없어 보내지 않음 · {exc.message}") from None


def _same_folder(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _unfinished(home: Path) -> str | None:
    """Why ``home`` may still have work under way; None when its own state says that it has none."""

    from ..store.errors import StoreError
    from ..store.runs import RunLedger
    from ..store.store import open_store

    try:
        backend = select_backend(home)
        st = backend.read()
        if st.session is None:
            return "보낸 기록이 있는데 세션 상태가 없음"
        if st.phase not in FREE_PHASES:
            return f"{st.task or '-'} {st.phase.value}"
        if backend.kind == "store":
            with open_store(backend.path, readonly=True) as store:
                active = RunLedger(store).active()
            if active:
                return ", ".join(f"{run.task_id} {run.state}" for run in active)
    except (StateError, StoreError, sqlite3.Error, OSError) as exc:
        return f"상태를 읽을 수 없음 ({type(exc).__name__})"
    return None


class Assignment:
    """This process's hold on the worktree while it assigns and sends one task."""

    def __init__(self, folder: Path, home: Path):
        self.folder, self.home = folder, home

    def record(self, task_id: str, attempt_id: str, results: Path) -> None:
        """Names this state folder as the one that sends now. Must be stored before anything is sent."""

        try:
            write_json(self.folder / HOLDER_FILE, {"schema": HOLDER_SCHEMA, "home": str(self.home.resolve()),
                                                   "task": task_id, "attempt": attempt_id,
                                                   "results": str(results.resolve())})
        except OSError as exc:
            raise WorktreeHeld(f"worktree 배정 기록을 저장하지 못해 보내지 않음 ({type(exc).__name__})") from None


def _read(path: Path) -> dict | None:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc["schema"] != HOLDER_SCHEMA or not isinstance(doc["home"], str):
            raise ValueError
        return doc
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, KeyError):
        raise WorktreeHeld(f"worktree 배정 기록을 읽을 수 없어 보내지 않음 · {path}") from None


def last_send(repo: Path) -> tuple[str, str] | None:
    """(results file, attempt) of the last send recorded in this worktree; None without one, or without a results
    file (written by an older version). Raises WorktreeHeld when the record cannot be read."""

    path = holder_folder(repo) / HOLDER_FILE
    doc = _read(path)
    if doc is None or "results" not in doc:
        return None
    if not isinstance(doc["results"], str) or not isinstance(doc.get("attempt"), str):
        raise WorktreeHeld(f"worktree 배정 기록을 읽을 수 없어 보내지 않음 · {path}")
    return doc["results"], doc["attempt"]


def _check(path: Path, home: Path) -> None:
    doc = _read(path)
    if doc is None:
        return
    other = Path(doc["home"])
    if _same_folder(other, home):
        return
    why = _unfinished(other)
    if why is not None:
        raise WorktreeHeld(
            f"다른 상태 폴더가 이 worktree에서 끝내지 않은 작업이 있어 보내지 않음 · {other}: {why} · 그 폴더에서 "
            f"loop approve·reset·stop으로 정리. 그 폴더가 없어졌으면 Orca에서 Worker 종료를 확인한 뒤 {path} 삭제")


@contextmanager
def assignment(repo: Path, home: Path) -> Iterator[Assignment]:
    """Holds the worktree for one assignment, or raises WorktreeHeld."""

    folder = holder_folder(repo)
    try:
        folder.mkdir(exist_ok=True)
        held = hold(folder / LOCK_FILE)
    except OSError as exc:
        raise WorktreeHeld(f"worktree 배정 잠금을 만들 수 없어 보내지 않음 ({type(exc).__name__})") from None
    if held is None:
        raise WorktreeHeld("다른 상태 폴더의 loop가 이 worktree에 작업을 보내는 중이어서 보내지 않음", busy=True)
    try:
        _check(folder / HOLDER_FILE, Path(home))
        yield Assignment(folder, Path(home))
    finally:
        held.release()
