from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
import threading
import types
import unittest
import uuid
import weakref
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator, Sequence
from unittest import mock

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
GIT_CACHE_ENV = "ORCA_TEST_GIT_CACHE_DIR"


def _remove_readonly(func: Callable[..., object], target: str, _exc_info: object) -> None:
    os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
    func(target)


def rmtree_force(path: Path) -> None:
    """Delete a directory tree including read-only Git object files on Windows."""
    if path.exists():
        shutil.rmtree(path, onerror=_remove_readonly)


@contextmanager
def managed_temp_dir(*, prefix: str = "orca-test-") -> Iterator[Path]:
    """Context manager creating a temporary directory that cleans up Git read-only files."""
    with tempfile.TemporaryDirectory(prefix=prefix) as name:
        yield Path(name)


def temp_dir(test: unittest.TestCase, *, prefix: str = "orca-test-") -> Path:
    """Create a per-test temporary directory registered immediately on the test cleanup stack."""
    tmp = tempfile.TemporaryDirectory(prefix=prefix)
    test.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def resolve_direct_git_dir() -> Path | None:
    """Locate Git for Windows' real mingw64/bin directory when git resolves to cmd/git.exe."""
    if os.name != "nt":
        return None
    git = shutil.which("git")
    if not git or Path(git).parent.name.lower() != "cmd":
        return None
    # Only use the real binary from the same Git for Windows installation.
    direct = Path(git).parent.parent / "mingw64" / "bin"
    if (direct / "git.exe").is_file() and (direct.parent / "libexec" / "git-core").is_dir():
        return direct
    return None


def _direct_git_env_updates() -> dict[str, str]:
    direct = resolve_direct_git_dir()
    if direct is None:
        return {}
    current = os.environ.get("PATH", "")
    first = current.split(os.pathsep, 1)[0] if current else ""
    if first and os.path.normcase(os.path.normpath(first)) == os.path.normcase(os.path.normpath(str(direct))):
        return {}
    updated = f"{direct}{os.pathsep}{current}" if current else str(direct)
    return {"PATH": updated}


@contextmanager
def direct_git_context() -> Iterator[None]:
    """Context manager that prepends direct Git on Windows and guarantees os.environ restoration."""
    with mock.patch.dict(os.environ, _direct_git_env_updates()):
        yield


def prefer_direct_git(test: unittest.TestCase) -> None:
    """Avoid Git for Windows' extra launcher process in Git-heavy fixtures."""
    # Windows resolves bare executable names using the parent's PATH.
    test.enterContext(mock.patch.dict(os.environ, _direct_git_env_updates()))


class _ProcessGitCacheOwner:
    """Owns the lazy per-process Git template cache directory and cleans it on interpreter exit."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._finalizer = weakref.finalize(self, rmtree_force, root)


_PROCESS_CACHE_ROOT = Path(tempfile.gettempdir()) / f"orca-git-cache-{os.getpid()}"
_PROCESS_CACHE_OWNER = _ProcessGitCacheOwner(_PROCESS_CACHE_ROOT)


def current_git_cache_dir() -> Path:
    """Return the active Git template cache root (created lazily on first commit)."""
    configured = os.environ.get(GIT_CACHE_ENV)
    return Path(configured) if configured else _PROCESS_CACHE_ROOT


def cached_git_templates(cache_dir: Path | None = None) -> tuple[Path, ...]:
    """Return materialized template directories inside the active cache root."""
    root = cache_dir if cache_dir is not None else current_git_cache_dir()
    if not root.is_dir():
        return ()
    return tuple(sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".stage-")))


def clear_git_cache(cache_dir: Path | None = None) -> None:
    """Explicitly remove all cached Git template directories for the target cache scope."""
    rmtree_force(cache_dir if cache_dir is not None else current_git_cache_dir())


@contextmanager
def isolated_git_cache() -> Iterator[Path]:
    """Run inside a dedicated, isolated Git template cache directory deleted upon exit."""
    with tempfile.TemporaryDirectory(prefix="orca-git-isolated-") as tmp:
        root = Path(tmp)
        with mock.patch.dict(os.environ, {GIT_CACHE_ENV: str(root)}):
            yield root


def _hash_code(code: types.CodeType) -> bytes:
    digest = hashlib.sha256(code.co_code)
    digest.update(repr(code.co_names).encode("utf-8"))
    for item in code.co_consts:
        if isinstance(item, types.CodeType):
            digest.update(b"C:" + _hash_code(item))
        else:
            digest.update(f"V:{type(item).__name__}:{item!r}".encode("utf-8"))
    return digest.digest()


def _normalize_closure_value(value: object, repo: Path) -> str | None:
    if value is None or isinstance(value, (bool, int, float, bytes)):
        return f"{type(value).__name__}:{value!r}"
    if isinstance(value, (str, Path)):
        try:
            as_path = Path(value)
            if as_path == repo:
                return "<REPO>"
            if as_path.is_absolute():
                try:
                    return f"<REL:{as_path.relative_to(repo).as_posix()}>"
                except ValueError:
                    try:
                        return f"<ANC:{repo.relative_to(as_path).as_posix()}>"
                    except ValueError:
                        return f"Path:{as_path.as_posix()}" if isinstance(value, Path) else f"str:{value!r}"
        except OSError:
            pass
        return f"{type(value).__name__}:{value!r}"
    if isinstance(value, (tuple, frozenset)):
        parts = [_normalize_closure_value(v, repo) for v in value]
        if any(p is None for p in parts):
            return None
        ordered = sorted(parts) if isinstance(value, frozenset) else parts
        return f"{type(value).__name__}:({','.join(p for p in ordered if p is not None)})"
    return None


def _template_cache_key(repo: Path, build: Callable[[], None], extra_key: str) -> str:
    func = getattr(build, "__func__", build)
    key = hashlib.sha256()
    identity = f"{getattr(func, '__module__', '')}:{getattr(func, '__qualname__', repr(build))}"
    key.update(identity.encode("utf-8"))
    code = getattr(func, "__code__", None)
    if code is not None:
        key.update(b"|code:" + _hash_code(code))
    closure = getattr(func, "__closure__", None)
    freevars = getattr(code, "co_freevars", ()) if code is not None else ()
    if closure:
        for idx, cell in enumerate(closure):
            var_name = freevars[idx] if idx < len(freevars) else f"#{idx}"
            try:
                cell_val = cell.cell_contents
            except ValueError:
                cell_val = "<EMPTY>"
            norm = _normalize_closure_value(cell_val, repo)
            if norm is not None:
                key.update(f"|cell:{var_name}={norm}".encode("utf-8"))
    for env_key in sorted(k for k in os.environ if k.startswith("GIT_")):
        key.update(f"|env:{env_key}={os.environ[env_key]}".encode("utf-8"))
    if extra_key:
        key.update(f"|extra:{extra_key}".encode("utf-8"))
    if repo.exists():
        for path in sorted(p for p in repo.rglob("*") if ".git" not in p.relative_to(repo).parts):
            rel = path.relative_to(repo).as_posix().encode("utf-8")
            if path.is_symlink():
                payload = os.readlink(path).encode("utf-8")
                kind = b"L"
            elif path.is_file():
                payload = path.read_bytes()
                kind = b"F"
            elif path.is_dir() and not any(path.iterdir()):
                payload = b""
                kind = b"D"
            else:
                continue
            for part in (kind, rel, payload):
                key.update(len(part).to_bytes(8, "big") + part)
    return key.hexdigest()


def first_commit(
    repo: Path,
    git: Callable[..., object],
    build: Callable[[], None],
    *,
    cache_dir: Path | None = None,
    extra_key: str = "",
) -> None:
    """``build()`` makes the first commit of ``repo``; later fixtures with the same inputs copy its .git.

    Saves the Git processes of one set-up per test. The key covers the builder module/qualname/bytecode,
    captured closure parameters, GIT_* environment variables, and every pre-commit entry in ``repo``.
    """
    cache_root = cache_dir if cache_dir is not None else current_git_cache_dir()
    digest = _template_cache_key(repo, build, extra_key)
    saved = cache_root / digest
    if (saved / "HEAD").is_file():
        shutil.copytree(saved, repo / ".git")
        try:
            git("update-index", "--refresh")
            return
        except Exception:
            rmtree_force(repo / ".git")
            rmtree_force(saved)
    build()
    cache_root.mkdir(parents=True, exist_ok=True)
    stage = cache_root / f".stage-{os.getpid()}-{threading.get_ident()}-{uuid.uuid4().hex}"
    shutil.copytree(repo / ".git", stage, ignore=shutil.ignore_patterns("hooks", "*.lock"))
    try:
        os.replace(stage, saved)
    except OSError:
        rmtree_force(stage)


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
