"""handoff@1 files left in a checkout, read before the store assigns a task (M3-3, X1-A D4).

A results file's name decides where a record is written, not whether a task may run again.
So before a run is assigned, every ``*.handoff.json`` of the checkout (any spelling of that
suffix) is read. An unfinished attempt at the same task, a record a live session holds, or a
record that cannot be read refuses the task. Nothing is ever written to these files.

The session's own record is left to ``tasks.handoff.claim_task``, which the loop calls first.
Other checkouts (linked worktrees, submodules, nested clones) are not entered, and neither are
links and junctions.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from ..tasks.handoff import Attempt, ProbeState, is_worker_run, last_attempts, parse_handoff
from ..tasks.handoff import _unresolved as unresolved
from ..tasks.locks import is_held
from ..tasks.paths import handoff_path, run_lock_path
from ..tasks.worker_runs import WorkerProbe
from .runs import DispatchRefused

SUFFIX = ".handoff.json"


def _refuse(task_id: str, why: str, path: Path, kind: str = DispatchRefused.UNRESOLVED) -> DispatchRefused:
    return DispatchRefused(task_id, kind, f"{task_id}: {why}", f"{why} · {path}")


def _is_link(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _is_checkout(folder: Path) -> bool:
    """``folder`` has a ``.git`` that really leads to a repository (a directory or a worktree's file)."""

    marker = folder / ".git"
    if marker.is_dir():
        return (marker / "HEAD").is_file()
    line = marker.read_text(encoding="utf-8").strip()
    return line.startswith("gitdir: ") and (folder / line[len("gitdir: "):] / "HEAD").is_file()


def find_records(repo: Path, task_id: str) -> list[Path]:
    """Every handoff record of the checkout. A folder that cannot be listed refuses the task."""

    found: list[Path] = []

    def unreadable(error: OSError) -> None:
        raise error

    folder = repo
    try:
        for parent, dirs, files in os.walk(repo, onerror=unreadable):
            folder = Path(parent)
            if folder != repo and ".git" in dirs + files:
                if not _is_checkout(folder):
                    raise _refuse(task_id, "저장소 경계를 확인할 수 없는 .git이 있어 시작하지 않음", folder)
                dirs.clear()
                continue
            found += [folder / name for name in files + dirs if name.casefold().endswith(SUFFIX)]
            dirs[:] = [d for d in dirs if d != ".git" and not _is_link(folder / d)]
    except (OSError, UnicodeDecodeError) as exc:
        raise _refuse(task_id, "이전 실행 기록을 찾는 중 읽을 수 없는 곳이 있어 시작하지 않음", folder) from exc
    return found


def _run_locks(record: Path, task_id: str) -> tuple[Path, ...]:
    """The run locks a session using this record may hold. The suffix is cut whatever its case, so a
    renamed record still leads to its owner's lock (X1-A IND-02)."""

    stem = record.name[:-len(SUFFIX)]
    return (run_lock_path(record.with_name(stem + ".json"), task_id), run_lock_path(record.with_name(stem), task_id))


def _ended(attempt: Attempt, show) -> bool:
    """Orca says now that the recorded Worker ended. What the file says about an end is not proof."""

    run = attempt.last_run
    return (show is not None and run is not None and is_worker_run(run.run_id)
            and WorkerProbe(show).status(attempt, run) is ProbeState.EXITED)


def check_legacy_records(repo: Path, results: Path | None, task_id: str, show=None) -> None:
    """Raises DispatchRefused when a record in ``repo`` leaves open whether ``task_id`` still runs."""

    repo = repo.resolve()
    own = handoff_path(results.resolve()) if results is not None else None
    for path in find_records(repo, task_id):
        try:
            if own is not None and own.exists() and path.samefile(own):
                continue
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise _refuse(task_id, "이전 실행 기록이 단일 파일이 아니어서 시작하지 않음", path)
            if any(is_held(lock) for lock in _run_locks(path, task_id)):
                raise _refuse(task_id, "다른 세션이 실행 중이어서 시작하지 않음", path, DispatchRefused.BUSY)
            attempts = parse_handoff(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            raise _refuse(task_id, "이전 실행 기록을 읽을 수 없어 시작하지 않음", path) from exc
        last = last_attempts(attempts).get(task_id)
        if unresolved(last) and not _ended(last, show):
            raise _refuse(task_id, "다른 결과 파일의 이전 실행이 끝났는지 확인되지 않아 시작하지 않음", path)
