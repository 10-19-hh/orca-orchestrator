"""Command execution seam for the Orca CLI.

The real runner passes an argv list to ``subprocess.run`` with ``shell=False``
(the form verified in Step 0 Experiment 1). Tests substitute a fake runner.
"""

from __future__ import annotations

import subprocess
import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable, Mapping, Protocol, Sequence


@dataclass(frozen=True)
class CommandResult:
    argv: tuple[str, ...]
    exit_code: int
    stdout: str
    stderr: str


class CommandTimeout(Exception):
    """The process did not finish in time; its effect is unknown."""


class CommandLaunchError(Exception):
    """The executable could not be started."""


class CommandRunner(Protocol):
    def run(
        self, argv: Sequence[str], *, timeout: float, cwd: str | None = None
    ) -> CommandResult: ...


class SubprocessRunner:
    """Runs a command without a shell and inherits the caller's environment.

    The environment is inherited unchanged so that a Coordinator process keeps
    the terminal binding Orca assigned to it. Nothing is added or removed.
    Callers that need a different environment (local verification) pass ``env``.
    """

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        self._env = dict(env) if env is not None else None

    def run(
        self, argv: Sequence[str], *, timeout: float, cwd: str | None = None
    ) -> CommandResult:
        args = [str(a) for a in argv]
        try:
            completed = subprocess.run(
                args,
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                env=self._env,
            )
        except subprocess.TimeoutExpired:
            raise CommandTimeout(f"timed out after {timeout}s") from None
        except OSError as exc:
            raise CommandLaunchError(f"{type(exc).__name__}: {exc.strerror or exc}") from None
        return CommandResult(
            argv=tuple(args),
            exit_code=completed.returncode,
            stdout=completed.stdout or "",
            stderr=completed.stderr or "",
        )


class CommandOutputTooLarge(Exception):
    """A read exceeded its permitted output size."""


class BoundedCommandRunner:
    """Capture each output stream up to a fixed byte limit, killing and reaping on failure."""

    def __init__(self, max_bytes: int, env: Mapping[str, str] | None = None) -> None:
        self.max_bytes = max_bytes
        self._env = dict(env) if env is not None else None

    def run(self, argv: Sequence[str], *, timeout: float, cwd: str | None = None) -> CommandResult:
        args = tuple(argv)
        try:
            child = subprocess.Popen(args, shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, cwd=cwd, env=self._env)
        except (OSError, ValueError):
            raise CommandLaunchError("could not start read command") from None

        results = queue.Queue()
        deadline = time.monotonic() + timeout

        def drain(index, pipe):
            with pipe:
                data = bytearray()
                try:
                    while True:
                        chunk = pipe.read1(min(65536, self.max_bytes + 1 - len(data)))
                        if not chunk:
                            results.put((index, data.decode("utf-8", errors="replace")))
                            return
                        data.extend(chunk)
                        if len(data) > self.max_bytes:
                            results.put((index, CommandOutputTooLarge()))
                            return
                except OSError:
                    results.put((index, CommandLaunchError("could not read command output")))

        try:
            for index, pipe in enumerate((child.stdout, child.stderr)):
                threading.Thread(target=drain, args=(index, pipe), daemon=True).start()
            output = ["", ""]
            for _ in output:
                index, value = results.get(timeout=max(0, deadline - time.monotonic()))
                if isinstance(value, Exception):
                    raise value
                output[index] = value
            exit_code = child.wait(timeout=max(0, deadline - time.monotonic()))
            return CommandResult(args, exit_code, *output)
        except (subprocess.TimeoutExpired, queue.Empty):
            raise CommandTimeout("read command timed out") from None
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()


class TrackedSubprocessRunner(SubprocessRunner):
    """Like SubprocessRunner, but reports the child's process ID as soon as it starts.

    Used for local verification so an execution record can name the process it
    started. On timeout the child is killed; whether processes it started
    themselves also ended is not known, so the caller treats the end as unknown.
    """

    reports_start = True

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float,
        cwd: str | None = None,
        on_start: Callable[[int], None] | None = None,
    ) -> CommandResult:
        args = [str(a) for a in argv]
        try:
            proc = subprocess.Popen(
                args,
                shell=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=cwd,
                env=self._env,
            )
        except OSError as exc:
            raise CommandLaunchError(f"{type(exc).__name__}: {exc.strerror or exc}") from None
        try:
            if on_start is not None:
                on_start(proc.pid)
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            raise CommandTimeout(f"timed out after {timeout}s") from None
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        return CommandResult(tuple(args), proc.returncode, stdout or "", stderr or "")
