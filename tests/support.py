from __future__ import annotations

import atexit
import functools
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator, Sequence
from uuid import uuid4  # bound here, so a test that replaces uuid.uuid4 does not hand its ids to this cache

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


class _GitPath:
    """All overlapping users share one prefix, regardless of cleanup order."""

    def __init__(self):
        self.lock = threading.Lock()
        self.users = 0
        self.direct = None
        self.had_path = False

    @contextmanager
    def acquire(self) -> Iterator[None]:
        with self.lock:
            if not self.users:
                self.direct = resolve_direct_git_dir()
                self.had_path = "PATH" in os.environ
                before = os.environ.get("PATH")
                if self.direct:
                    os.environ["PATH"] = str(self.direct) + (os.pathsep + before if before else "")
            self.users += 1
        try:
            yield
        finally:
            with self.lock:
                self.users -= 1
                if not self.users and self.direct:
                    # Never restore an environment snapshot over another fixture's changes.
                    parts = os.environ.get("PATH", "").split(os.pathsep)
                    if str(self.direct) in parts:
                        parts.remove(str(self.direct))
                        if parts or self.had_path:
                            os.environ["PATH"] = os.pathsep.join(parts)
                        else:
                            os.environ.pop("PATH", None)
                    self.direct = None


_git_path = _GitPath()


def direct_git_context():
    return _git_path.acquire()


def prefer_direct_git(test: unittest.TestCase) -> None:
    test.enterContext(direct_git_context())


def git_executable() -> str:
    with _git_path.lock:
        return str(_git_path.direct / "git.exe") if _git_path.direct else "git"


def active_direct_git_lease_count() -> int:
    with _git_path.lock:
        return _git_path.users


def is_direct_git_active() -> bool:
    return active_direct_git_lease_count() > 0


_cache_lock = threading.Lock()
_scopes = threading.local()


class _ProcessCache:
    def __init__(self, pid: int, parent: str):
        self.pid = pid
        self.parent = parent
        self.root: Path | None = None

    def owned(self) -> bool:
        return (self.pid == os.getpid() and self.root is not None and self.root.is_dir()
                and os.path.samestat(self.identity, self.root.lstat()))

    def cleanup(self) -> None:
        if self.owned():
            rmtree_force(self.root)

    def get(self, create: bool) -> Path | None:
        if self.root is not None and not self.owned():
            raise RuntimeError("Git cache directory disappeared or was replaced")
        if create and self.root is None:
            root = Path(tempfile.mkdtemp(prefix=f"orca-git-cache-{self.pid}-", dir=self.parent))
            self.identity = root.lstat()
            self.root = root
            atexit.register(self.cleanup)
        return self.root


@functools.cache
def _cache_for(pid: int, parent: str) -> _ProcessCache:
    return _ProcessCache(pid, parent)


def _process_root(create: bool) -> Path | None:
    parent = os.environ.get(GIT_CACHE_ENV) or tempfile.gettempdir()
    with _cache_lock:
        return _cache_for(os.getpid(), os.path.abspath(parent)).get(create)


def current_git_cache_dir() -> Path | None:
    scopes = getattr(_scopes, "roots", ())
    return scopes[-1] if scopes else _process_root(False)


def cached_git_templates(cache_dir: Path | None = None) -> tuple[Path, ...]:
    """Return materialized template directories inside the active cache root."""
    root = cache_dir if cache_dir is not None else current_git_cache_dir()
    if root is None or not root.is_dir():
        return ()
    return tuple(sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".stage-")))


def clear_git_cache(cache_dir: Path | None = None) -> None:
    """Clear only templates in a live, owned scope. Never remove a caller's directory."""
    root = cache_dir if cache_dir is not None else current_git_cache_dir()
    if root is None:
        return
    if root != _process_root(False) and root not in getattr(_scopes, "roots", ()):
        raise ValueError("cannot clear an unowned cache")
    for entry in cached_git_templates(root):
        rmtree_force(entry)


@contextmanager
def isolated_git_cache() -> Iterator[Path]:
    """Thread-local by default. Pass cache_dir explicitly to share with worker threads."""
    with managed_temp_dir(prefix="orca-git-isolated-") as root:
        if not hasattr(_scopes, "roots"):
            _scopes.roots = []
        _scopes.roots.append(root)
        try:
            yield root
        finally:
            _scopes.roots.remove(root)


def _hash_code(code: types.CodeType) -> bytes:
    digest = hashlib.sha256(code.co_code)
    digest.update(repr(code.co_names).encode("utf-8"))
    for item in code.co_consts:
        if isinstance(item, types.CodeType):
            digest.update(b"C:" + _hash_code(item))
        else:
            digest.update(f"V:{type(item).__name__}:{item!r}".encode("utf-8"))
    return digest.digest()


# These fixture methods use only the initial repository tree and fixed Git commands.
# Other bound methods must supply their own state key or run uncached.
_REPO_BUILDERS = {
    ("test_loop", "LoopEnv", "_commit"),
    ("test_loop_checks", "ChecksLoopEnv", "_commit"),
    ("test_review", "ReviewRepo", "_commit_base"),
    ("test_multi_check_d6", "MultiCheckRepo", "_commit_base"),
}


def _input(value: object, repo: Path) -> str:
    if value is None or type(value) in (bool, int, float, bytes, str):
        return repr(value)
    if type(value) is type(repo) and str(value) == str(repo):
        return "<repo>"
    if type(value) is tuple:
        return repr(tuple(_input(item, repo) for item in value))
    raise ValueError("opaque builder input")


def _builder_key(repo: Path, build: Callable[[], None], extra_key: str) -> bytes | None:
    fn = build.__func__ if isinstance(build, types.MethodType) else build
    if not isinstance(fn, types.FunctionType):
        return repr(("explicit", extra_key)).encode() if extra_key else None
    inputs = []
    if fn is not build:
        cls = type(build.__self__)
        signature = (cls.__module__, cls.__name__, fn.__name__)
        if not extra_key and (signature not in _REPO_BUILDERS
                              or getattr(sys.modules.get(cls.__module__), cls.__name__, None) is not cls
                              or getattr(cls, fn.__name__, None) is not fn):
            return None
        inputs.append(signature)
    try:
        inputs.append(_input(fn.__defaults__, repo))
        for name, value in sorted((fn.__kwdefaults__ or {}).items()):
            inputs.append((name, _input(value, repo)))
        for cell in fn.__closure__ or ():
            inputs.append(_input(cell.cell_contents, repo))
    except ValueError:
        if not extra_key:
            return None
        inputs.append("<explicit>")
    return repr((fn.__module__, fn.__qualname__, _hash_code(fn.__code__), inputs, extra_key)).encode()


def _template_cache_key(repo: Path, build: Callable[[], None], extra_key: str) -> str | None:
    builder = _builder_key(repo, build, extra_key)
    if builder is None:
        return None
    key = hashlib.sha256(builder)
    key.update(repr(sorted((k, v) for k, v in os.environ.items() if k.startswith("GIT_"))).encode())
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
    defaults, closure parameters, GIT_* environment and pre-commit tree. Opaque inputs bypass
    caching unless extra_key identifies them. Builders must key any other external dependencies.
    """
    digest = _template_cache_key(repo, build, extra_key)
    if digest is None:
        build()
        return
    cache_root = cache_dir if cache_dir is not None else current_git_cache_dir() or _process_root(True)
    assert cache_root is not None
    saved = cache_root / digest
    if (saved / "HEAD").is_file():
        shutil.copytree(saved, repo / ".git")
        try:
            git("update-index", "--refresh")
            return
        except Exception:
            rmtree_force(repo / ".git")
            if cache_root != _process_root(False) and cache_root not in getattr(_scopes, "roots", ()):
                # Caller-supplied storage may predate this process.
                build()
                return
            rmtree_force(saved)
    build()
    cache_root.mkdir(parents=True, exist_ok=True)
    stage = cache_root / f".stage-{os.getpid()}-{threading.get_ident()}-{uuid4().hex}"
    try:
        shutil.copytree(repo / ".git", stage, ignore=shutil.ignore_patterns("hooks", "*.lock"))
        try:
            os.replace(stage, saved)
        except OSError:
            if not (saved / "HEAD").is_file():
                raise
    finally:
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
