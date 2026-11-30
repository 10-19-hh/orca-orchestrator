"""Read-only discovery: asks Orca and Git for the workspace structure once.

Only the commands below are issued. Each was checked against the installed
Orca 1.4.264 CLI command specs (``out/cli/specs``) and answered read-only on a
Windows host; flags are the documented ones. Nothing creates, sends, starts,
stops, focuses or renames anything, and no Worker command is involved.

=============  ==================================================  ====================
source         argv after the CLI path                              answers
=============  ==================================================  ====================
status         ``status --json``                                    runtime reachability
repos          ``repo list --json``                                 repositories
worktrees      ``worktree list --json``                             worktrees + identity
terminals      ``terminal list --include-visual-layouts --json``    panes, tabs, layout
agents         ``agent list --json``                                agent sessions
git            ``git --no-optional-locks -C <repo> worktree list --porcelain``  Git cross-check
=============  ==================================================  ====================

When the runtime is not connected, the four listing commands are not asked
(their sources are ``unknown``). A failure in one source never stops the others.
Errors keep only their category and code; messages and argv are dropped.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Mapping, Sequence

from ..orca.adapter import OrcaCliAdapter, TOPOLOGY_READ_TAILS, resolve_cli
from ..orca.errors import OrcaAdapterError
from ..orca.runner import (
    BoundedCommandRunner,
    CommandLaunchError,
    CommandOutputTooLarge,
    CommandResult,
    CommandRunner,
    CommandTimeout,
)
from ..tasks.codebase import git_environment
from .model import SourceError
from .parse import RawObservation, Reply, parse_repos

TOPOLOGY_TAILS = TOPOLOGY_READ_TAILS
GIT_TAIL = ("worktree", "list", "--porcelain")
DEFAULT_TIMEOUT_SECONDS = 10.0
GIT_TIMEOUT_SECONDS = 10.0
MAX_REPLY_BYTES = 4 * 1024 * 1024


def _bounded(result: CommandResult) -> CommandResult:
    if any(len(pipe) > MAX_REPLY_BYTES or len(pipe.encode("utf-8")) > MAX_REPLY_BYTES
           for pipe in (result.stdout, result.stderr)):
        raise CommandOutputTooLarge()
    return result


class AbsoluteExecutableRunner:
    """Starts only executables named by an absolute path: a bare or relative name would be searched for in the
    current directory on some systems. The file itself is trusted, not verified."""

    def __init__(self, inner: CommandRunner) -> None:
        self._inner = inner

    def run(self, argv: Sequence[str], *, timeout: float, cwd: str | None = None) -> CommandResult:
        if not argv or not os.path.isabs(argv[0]):
            raise CommandLaunchError("executable path is not absolute")
        return self._inner.run(argv, timeout=timeout, cwd=cwd)


def resolve_git(environ: Mapping[str, str]) -> str | None:
    """``git`` from the absolute entries of PATH, in order. Never the current directory or a relative entry."""

    name = "git.exe" if os.name == "nt" else "git"
    path = next((v for k, v in environ.items() if k.upper() == "PATH"), "")
    for entry in path.split(os.pathsep):
        entry = entry.strip('"')
        candidate = os.path.join(entry, name)
        if os.path.isabs(entry) and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


class ResolvedGitRunner:
    """Runs ``git`` as the one path ``resolve_git`` finds."""

    def __init__(self, inner: CommandRunner, environ: Mapping[str, str]) -> None:
        self._inner, self._environ = inner, dict(environ)

    def run(self, argv: Sequence[str], *, timeout: float, cwd: str | None = None) -> CommandResult:
        git = resolve_git(self._environ)
        if git is None or not argv or argv[0] != "git":
            raise CommandLaunchError("git was not found")
        return self._inner.run((git, *argv[1:]), timeout=timeout, cwd=cwd)


class TopologyCommandRefused(PermissionError):
    """A command outside the topology allowlist was about to run. A programming error, never a state."""


class TopologyReadOnlyRunner:
    """Lets exactly the topology read commands through; anything else raises before running."""

    def __init__(self, inner: CommandRunner, executable: Callable[[], str] | None = None) -> None:
        self._inner = inner
        self._executable = executable or (lambda: "orca")

    def run(self, argv: Sequence[str], *, timeout: float, cwd: str | None = None) -> CommandResult:
        tail = tuple(argv[1:])
        if not argv or argv[0] != self._executable() or tail not in TOPOLOGY_TAILS.values():
            raise TopologyCommandRefused("topology discovery refused a command")
        return _bounded(self._inner.run(argv, timeout=timeout, cwd=cwd))


def is_git_worktree_list(argv: Sequence[str]) -> bool:
    return (len(argv) == 7 and tuple(argv[:4]) == ("git", "--no-optional-locks", "-C", argv[3])
            and os.path.isabs(argv[3]) and not argv[3].startswith(("//", "\\\\"))
            and "\x00" not in argv[3] and tuple(argv[4:]) == GIT_TAIL)


class GitWorktreeReader:
    """``git worktree list --porcelain`` in one repository; nothing else."""

    def __init__(self, runner: CommandRunner | None = None, timeout: float = GIT_TIMEOUT_SECONDS) -> None:
        if runner is None:
            env = git_environment()
            runner = ResolvedGitRunner(BoundedCommandRunner(MAX_REPLY_BYTES, env), env)
        self._runner = runner
        self._timeout = timeout

    def read(self, repo_path: str) -> Reply:
        argv = ("git", "--no-optional-locks", "-C", repo_path, *GIT_TAIL)
        if not is_git_worktree_list(argv):
            return Reply(error=SourceError("invalid_git_path"))
        try:
            result = _bounded(self._runner.run(argv, timeout=self._timeout))
        except CommandOutputTooLarge:
            return Reply(error=SourceError("response_too_large"))
        except CommandTimeout:
            return Reply(error=SourceError("timeout"))
        except CommandLaunchError:
            return Reply(error=SourceError("git_unavailable"))
        if result.exit_code != 0:
            return Reply(error=SourceError("git_failed", f"exit:{result.exit_code}"))
        return Reply({"porcelain": result.stdout})


def _error(exc: OrcaAdapterError) -> SourceError:
    return SourceError(exc.category, exc.code)


class TopologyDiscovery:
    """Collects one :class:`RawObservation` from the live Orca CLI and Git.

    ``git=False`` skips the Git cross-check (``git`` source ``not_configured``).
    """

    def __init__(self, runner: CommandRunner | None = None, *, cli_path: str | None = None,
                 timeout: float = DEFAULT_TIMEOUT_SECONDS, environ: Mapping[str, str] | None = None,
                 git: GitWorktreeReader | None | bool = True,
                 clock: Callable[[], datetime] | None = None) -> None:
        env = dict(os.environ if environ is None else environ)
        if cli_path is None and not any(env.get(k) for k in ("ORCA_CLI_COMMAND", "ORCA_CLI_BIN_DIR")):
            bundled = Path("/Applications/Orca.app/Contents/Resources/bin/orca")
            if bundled.is_file() and environ is None:
                cli_path = str(bundled)
        inner = (runner if runner is not None
                 else AbsoluteExecutableRunner(BoundedCommandRunner(MAX_REPLY_BYTES, env)))

        def executable() -> str:
            return resolve_cli(cli_path, env)

        self._adapter = OrcaCliAdapter(TopologyReadOnlyRunner(inner, executable), cli_path,
                                       timeout=timeout, environ=env)
        endpoint = env.get("ORCA_ENVIRONMENT")
        if env.get("ORCA_PAIRING_CODE") or endpoint not in (None, "", "local"):
            git = False  # A paired server's repo paths do not address this local filesystem.
        if git is True:
            git = GitWorktreeReader()
        self._git = git or None
        self._requests = 0
        self._clock = clock or (lambda: datetime.now(timezone.utc).replace(microsecond=0))

    def _ask(self, name: str, runtime_id: str | None = None) -> Reply:
        try:
            return Reply(self._adapter.read(TOPOLOGY_TAILS[name], expected_runtime_id=runtime_id))
        except CommandOutputTooLarge:
            return Reply(error=SourceError("response_too_large"))
        except (ValueError, RecursionError):
            return Reply(error=SourceError("invalid_response"))
        except OrcaAdapterError as exc:
            return Reply(error=_error(exc))

    def collect(self) -> RawObservation:
        self._requests += 1
        order = self._requests
        at = self._clock()
        replies: dict[str, Reply] = {"status": self._ask("status")}
        status = replies["status"].result
        runtime = status.get("runtime") if isinstance(status, Mapping) else None
        connected = (isinstance(runtime, Mapping) and runtime.get("reachable") is True
                     and runtime.get("state") == "ready" and runtime.get("connectionState") == "connected")
        if connected:
            runtime_id = runtime.get("runtimeId")
            for name in ("repos", "worktrees", "terminals", "agents"):
                replies[name] = self._ask(name, runtime_id if isinstance(runtime_id, str) else None)
            if self._git is not None:
                replies["git"] = self._git_replies(replies["repos"])
        return RawObservation(at, replies, order)

    def _git_replies(self, repos: Reply) -> Reply:
        view = parse_repos(repos)
        if not view.usable:
            return Reply(error=SourceError("repos_unavailable"))
        answers: dict[str, object] = {}
        for repo in view.items:
            if repo.kind != "git" or not repo.path:
                continue
            reply = self._git.read(repo.path)  # type: ignore[union-attr]
            answers[repo.repo_id] = (dict(reply.result) if reply.result is not None
                                     else {"error": {"category": reply.error.category if reply.error else "git_failed"}})
        return Reply(answers)
