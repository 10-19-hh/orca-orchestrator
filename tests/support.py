from __future__ import annotations

import atexit
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Callable, Sequence

from orca_orchestrator.orca.runner import CommandResult

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = json.loads(
    (ROOT / "src" / "orca_orchestrator" / "fixtures" / "orca_cli_1.4.264.json").read_text(encoding="utf-8")
)
CASES = FIXTURES["cases"]
EXAMPLE_RUN_ID = "run_0123456789ab"  # example value used in the fixture

FAKE_CLI = r"C:\fake\orca.exe"
BOUND_ENV = {"ORCA_TERMINAL_HANDLE": "term_fake_handle"}
UNBOUND_ENV: dict[str, str] = {}


def prefer_direct_git(test: unittest.TestCase) -> None:
    """Avoid Git for Windows' extra launcher process in Git-heavy fixtures."""
    if os.name != "nt":
        return
    git = shutil.which("git")
    if not git or Path(git).parent.name.lower() != "cmd":
        return
    # Only use the real binary from the same Git for Windows installation.
    direct = Path(git).parent.parent / "mingw64" / "bin"
    if (direct / "git.exe").is_file() and (direct.parent / "libexec" / "git-core").is_dir():
        # Windows resolves bare executable names using the parent's PATH.
        path = os.environ["PATH"]
        test.addCleanup(os.environ.__setitem__, "PATH", path)
        os.environ["PATH"] = str(direct) + os.pathsep + path


_GIT_FOLDERS: dict[str, Path] = {}


def first_commit(repo: Path, git: Callable[..., object], build: Callable[[], None]) -> None:
    """``build()`` makes the first commit of ``repo``; later fixtures with the same files get a copy of its .git.

    Saves the Git processes of one set-up per test. The key is the builder and every file, so another content is
    built anew, and the refresh fails when the copied index does not match the files.
    """
    key = hashlib.sha256(build.__qualname__.encode())
    for path in sorted(p for p in repo.rglob("*") if p.is_file()):
        for part in (path.relative_to(repo).as_posix().encode(), path.read_bytes()):
            key.update(len(part).to_bytes(8, "big") + part)
    saved = _GIT_FOLDERS.get(key.hexdigest())
    if saved is not None:
        shutil.copytree(saved, repo / ".git")
        git("update-index", "--refresh")
        return
    build()
    if not _GIT_FOLDERS:
        folder = tempfile.TemporaryDirectory(prefix="orca-git-")
        atexit.register(folder.cleanup)  # unlike shutil.rmtree, it deletes Git's read-only files on Windows
        _GIT_FOLDERS[""] = Path(folder.name)
    saved = _GIT_FOLDERS[""] / key.hexdigest()
    shutil.copytree(repo / ".git", saved, ignore=shutil.ignore_patterns("hooks"))  # only samples
    _GIT_FOLDERS[key.hexdigest()] = saved


def fixture_result(name: str) -> tuple[int, str, str]:
    case = CASES[name]
    stdout = json.dumps(case["json_response"]) if case["json_response"] is not None else ""
    return case["exit_code"], stdout, case["stderr"]


class FakeRunner:
    """Records argv and replays canned output keyed by the command after the CLI path."""

    def __init__(self, responses: dict[tuple[str, ...], tuple[int, str, str] | Callable[[], None]] | None = None):
        self.responses = responses or {}
        self.calls: list[tuple[str, ...]] = []

    def run(self, argv: Sequence[str], *, timeout: float, cwd: str | None = None) -> CommandResult:
        argv = tuple(argv)
        self.calls.append(argv)
        key = self._key(argv[1:])
        response = self.responses.get(key)
        if response is None:
            raise AssertionError(f"unexpected command: {argv[1:]}")
        if callable(response):
            response()  # raises
            raise AssertionError("callable response must raise")
        exit_code, stdout, stderr = response
        return CommandResult(argv, exit_code, stdout, stderr)

    @staticmethod
    def _key(tail: Sequence[str]) -> tuple[str, ...]:
        # Commands are keyed without free-text values such as --objective.
        out, skip = [], False
        for arg in tail:
            if skip:
                skip = False
                continue
            out.append(arg)
            if arg in ("--objective", "--retry-request"):
                skip = True
        return tuple(out)


STATUS = ("status", "--json")
RUN_CURRENT = ("orchestration", "run-current", "--json")
NO_RUN_KEY_MISSING = (0, '{"ok": true, "result": {}}', "")  # synthetic: runId key absent
RUN_CREATE = ("orchestration", "run-create", "--objective", "--json")
