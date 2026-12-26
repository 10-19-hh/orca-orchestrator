"""Runs one program-defined local check for one task and records the outcome (FR-06).

Only checks listed in :data:`SUPPORTED_CHECKS` can run. A plan links a task to a
check by its ID; the ``command`` text in the plan JSON is never executed. The
command runs once, without a shell, and its exit code decides ``passed`` (0) or
``failed`` (anything else). Nothing is recorded when the command times out,
cannot start, or runs no tests.

Each result also records which code it verified: the digest of the files under
``src/`` and ``tests/`` taken before the run (``source_digest``), plus Git HEAD
and whether there were uncommitted changes, for display. If those files change
while the tests run, nothing is recorded.

Results are stored in the ``verification-results@1`` format that the status
screen reads with ``--results``. The file is not locked while tests run. Just
before saving, one process at a time re-reads the latest plan and results,
validates them, merges the new entry (replacing only the same task and check)
and replaces the file in one step. If the latest file cannot be used or the
save fails, the existing file is left as it was.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, Mapping

from ..orca.dispatch import AUTH_ENV_NAMES
from ..orca.runner import CommandLaunchError, CommandResult, CommandRunner, CommandTimeout, TrackedSubprocessRunner
from .codebase import GitReader, code_basis, scope_text, source_state
from .contract import (
    RESULTS_SCHEMA,
    Outcome,
    PlanFormatError,
    PlanIssue,
    TaskPlan,
    VerificationResult,
    check_digest,
    parse_plan,
    parse_results,
    validate,
)
from .locks import LockTimeout, exclusive
from .paths import lock_path, tool_files

DEFAULT_TIMEOUT_SECONDS = 600.0
DEFAULT_LOCK_TIMEOUT_SECONDS = 30.0
REPLACE_ATTEMPTS = 5  # a reader holding the file open can briefly block os.replace on Windows
# Removed from the child environment: model credentials and the Orca terminal binding.
STRIPPED_ENV_NAMES = frozenset(
    {name for names in AUTH_ENV_NAMES.values() for name in names} | {"ORCA_TERMINAL_HANDLE"}
)


@dataclass(frozen=True)
class CheckCommand:
    check_id: str
    label: str
    python_args: tuple[str, ...]  # appended to the current Python interpreter

    def argv(self, python: str) -> list[str]:
        return [python, *self.python_args]

    @property
    def display(self) -> str:
        return " ".join(("python", *self.python_args))


SUPPORTED_CHECKS: dict[str, CheckCommand] = {
    "unit-tests": CheckCommand(
        "unit-tests",
        "저장소 단위 테스트",
        ("-m", "unittest", "discover", "-s", "tests"),
    ),
}


class VerificationSetupError(Exception):
    """Refused before anything ran; no file was changed."""

    def __init__(self, message: str, issues: tuple[PlanIssue, ...] = ()) -> None:
        super().__init__(message)
        self.message = message
        self.issues = issues


class VerificationNotCompleted(Exception):
    """No outcome to record (timeout, launch failure, no tests ran); no file was changed."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class VerificationTimedOut(VerificationNotCompleted):
    """The command was stopped at the time limit; whether everything it started ended is not confirmed."""


class VerificationNotStarted(VerificationNotCompleted):
    """The command could not be started."""


class VerificationNotRecorded(VerificationNotCompleted):
    """The command finished but its outcome could not be saved; the file was left as it was."""

    def __init__(self, message: str, result: VerificationResult, issues: tuple[PlanIssue, ...] = ()) -> None:
        super().__init__(message)
        self.result = result
        self.issues = issues


@dataclass(frozen=True)
class VerificationRun:
    result: VerificationResult
    command: CheckCommand
    output: CommandResult
    summary: str
    kept: int  # entries for other task/check pairs that were preserved
    replaced: bool  # an earlier entry for the same pair was replaced


# --- files -------------------------------------------------------------------


def _read_json(path: Path, what: str) -> object:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise VerificationSetupError(f"{what} 파일을 읽을 수 없음 ({path.name})") from None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise VerificationSetupError(f"{what} 파일의 JSON 형식 오류 ({path.name} {exc.lineno}행)") from None


def load_plan(path: Path) -> TaskPlan:
    try:
        return parse_plan(_read_json(path, "작업 정의"))
    except PlanFormatError as exc:
        raise VerificationSetupError(f"작업 정의 형식 오류 ({path.name}): {exc}") from None


def load_results(path: Path) -> tuple[VerificationResult, ...]:
    """A missing file means no results yet; any other problem refuses to overwrite it."""

    if not path.exists():
        return ()
    try:
        return parse_results(_read_json(path, "검증 결과"))
    except PlanFormatError as exc:
        raise VerificationSetupError(f"검증 결과 형식 오류 ({path.name}): {exc}") from None


def results_document(results: tuple[VerificationResult, ...]) -> dict:
    entries = []
    for r in results:
        entry: dict[str, object] = {"task": r.task_id, "check": r.check_id, "outcome": r.outcome.value}
        if r.exit_code is not None:
            entry["exit_code"] = r.exit_code
        if r.evidence is not None:
            entry["evidence"] = r.evidence
        if r.check_digest is not None:
            entry["check_digest"] = r.check_digest
        if r.source_digest is not None:
            entry["source_digest"] = r.source_digest
        if r.git_head is not None:
            entry["git_head"] = r.git_head
        if r.git_dirty is not None:
            entry["git_dirty"] = r.git_dirty
        entries.append(entry)
    return {"schema": RESULTS_SCHEMA, "results": entries}


def write_results(path: Path, results: tuple[VerificationResult, ...]) -> None:
    write_json(path, results_document(results))


def write_json(path: Path, document: object) -> None:
    """Replaces the file in one step so a reader never sees a half-written file.

    On any failure the temporary file is removed and the original stays as it was.
    """

    text = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(REPLACE_ATTEMPTS):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(0.1)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


@contextmanager
def results_lock(results_path: Path, timeout: float = DEFAULT_LOCK_TIMEOUT_SECONDS) -> Iterator[None]:
    """Exclusive lock shared by every process saving to ``results_path``.

    Uses an OS lock on a companion ``<name>.lock`` file, so a crashed holder
    releases it automatically. The companion file is left in place.
    """

    with exclusive(lock_path(results_path), timeout):
        yield


def current_digest(plan: TaskPlan, result: VerificationResult) -> str | None:
    task = next((t for t in plan.tasks if t.task_id == result.task_id), None)
    check = next((c for c in task.checks if c.check_id == result.check_id), None) if task else None
    return check_digest(task, check) if check else None


def merge_results(
    existing: tuple[VerificationResult, ...], new: VerificationResult
) -> tuple[tuple[VerificationResult, ...], bool]:
    key = (new.task_id, new.check_id)
    merged, replaced = [], False
    for r in existing:
        if (r.task_id, r.check_id) == key:
            if not replaced:
                merged.append(new)
                replaced = True
            continue
        merged.append(r)
    if not replaced:
        merged.append(new)
    return tuple(merged), replaced


def save_result(
    plan_path: Path,
    results_path: Path,
    result: VerificationResult,
    *,
    lock_timeout: float = DEFAULT_LOCK_TIMEOUT_SECONDS,
    recheck: Callable[[TaskPlan], str | None] | None = None,
    target_matches: Callable[[str | None], bool] | None = None,
) -> tuple[int, bool]:
    """Read latest, validate, merge and replace, one process at a time.

    Returns (entries kept for other pairs, whether the same pair was replaced).
    Raises :class:`VerificationNotRecorded` and leaves the file unchanged otherwise.
    ``recheck(latest_plan)`` (allowlist checks) runs under the lock instead of the
    built-in digest comparison and returns why the result no longer applies, if it does not.
    """

    name = results_path.name
    try:
        with results_lock(results_path, lock_timeout):
            try:
                plan = load_plan(plan_path)
                latest = load_results(results_path)
            except VerificationSetupError as exc:
                raise VerificationNotRecorded(f"저장 직전 확인 실패: {exc.message}", result) from None
            issues = validate(plan, latest)
            if issues:
                raise VerificationNotRecorded(f"최신 검증 결과에 오류가 있어 덮어쓰지 않음 ({name})", result, issues)
            merged, replaced = merge_results(latest, result)
            issues = validate(plan, merged)
            if issues:
                raise VerificationNotRecorded(f"최신 작업 정의와 결과가 맞지 않음 ({plan_path.name})", result, issues)
            if recheck is not None:
                problem = recheck(plan)
                if problem:
                    raise VerificationNotRecorded(problem, result)
            elif result.check_digest is not None and result.check_digest != current_digest(plan, result):
                raise VerificationNotRecorded(
                    f"검증하는 동안 작업 정의의 검증 조건이 바뀜 ({plan_path.name})", result
                )
            if target_matches is not None and not target_matches(result.git_head):
                raise VerificationNotRecorded("저장 직전 검증 대상이 바뀌어 결과를 기록하지 않음", result)
            try:
                write_results(results_path, merged)
            except OSError as exc:
                raise VerificationNotRecorded(
                    f"결과 파일을 저장하지 못함 ({name}: {type(exc).__name__})", result
                ) from None
            return len(merged) - 1, replaced
    except LockTimeout:
        raise VerificationNotRecorded(
            f"다른 저장이 {lock_timeout:g}초 안에 끝나지 않아 저장하지 못함 ({lock_path(results_path).name})", result
        ) from None
    except OSError as exc:  # the lock file itself could not be opened
        raise VerificationNotRecorded(f"잠금 파일을 열 수 없음 ({type(exc).__name__})", result) from None


# --- running -----------------------------------------------------------------


def child_environment(repo: Path, environ: Mapping[str, str]) -> dict[str, str]:
    env = {k: v for k, v in environ.items() if k not in STRIPPED_ENV_NAMES}
    env["PYTHONPATH"] = os.pathsep.join([str(repo / "src"), str(repo / "tests")])
    return env


_RAN = re.compile(r"^Ran (\d+) tests? in ")


@dataclass(frozen=True)
class TestSummary:
    tests_run: int | None  # None when the output has no "Ran N tests" line
    no_tests: bool  # unittest said NO TESTS RAN
    text: str


def summarize(output: CommandResult) -> TestSummary:
    lines = [line.strip() for line in (output.stderr + "\n" + output.stdout).splitlines() if line.strip()]
    ran_line = next((line for line in lines if _RAN.match(line)), None)
    tests_run = int(_RAN.match(ran_line).group(1)) if ran_line else None
    final = next(
        (line for line in reversed(lines) if line.startswith(("OK", "FAILED", "NO TESTS RAN"))), None
    )
    parts = [p for p in (ran_line.split(" in ")[0] if ran_line else None, final) if p]
    return TestSummary(
        tests_run,
        bool(final and final.startswith("NO TESTS RAN")),
        " · ".join(parts) if parts else "테스트 요약 없음",
    )


def prepare(plan_path: Path, results_path: Path, task_id: str, check_id: str, repo: Path):
    plan = load_plan(plan_path)
    issues = validate(plan)
    if issues:
        raise VerificationSetupError("작업 정의에 오류가 있어 검증하지 않음", issues)
    task = next((t for t in plan.tasks if t.task_id == task_id), None)
    if task is None:
        raise VerificationSetupError(f"작업 {task_id}이(가) 작업 정의에 없음")
    check = next((c for c in task.checks if c.check_id == check_id), None)
    if check is None:
        raise VerificationSetupError(f"작업 {task_id}에 검증 조건 {check_id}이(가) 없음")
    command = SUPPORTED_CHECKS.get(check_id)
    if command is None:
        supported = ", ".join(SUPPORTED_CHECKS)
        raise VerificationSetupError(f"검증 조건 {check_id}은(는) 실행을 지원하지 않음 (지원: {supported})")
    if not results_path.parent.is_dir():
        raise VerificationSetupError(f"검증 결과를 저장할 폴더가 없음 ({results_path.name})")
    existing = load_results(results_path)  # early check only; the save re-reads the latest file
    issues = validate(plan, existing)
    if issues:
        raise VerificationSetupError(f"기존 검증 결과에 오류가 있어 덮어쓰지 않음 ({results_path.name})", issues)
    if not (repo / "tests").is_dir():
        raise VerificationSetupError("저장소 루트에 tests 폴더가 없음 (--repo 확인)")
    return plan, command, check_digest(task, check)


def verify(
    plan_path: str | Path,
    results_path: str | Path,
    task_id: str,
    check_id: str,
    *,
    repo: str | Path = ".",
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    lock_timeout: float = DEFAULT_LOCK_TIMEOUT_SECONDS,
    environ: Mapping[str, str] | None = None,
    runner_factory: Callable[[dict[str, str]], CommandRunner] = TrackedSubprocessRunner,
    python: str | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    git: GitReader | None = None,
    claim=None,
    checks=None,
    check_runner_factory: Callable[..., object] | None = None,
    target_matches: Callable[[str | None], bool] | None = None,
) -> VerificationRun:
    """Runs one check once and records it.

    ``checks`` (``tasks.checks.CheckRegistry`` from ``--checks``) adds the approved
    allowlist checks; a check ID it lists runs through :func:`_verify_allowlisted`
    (``check_runner_factory``, default ``ProcessTreeRunner``). Without it, or for
    ``unit-tests``, nothing differs from before.

    A supervised loop may pin its target with ``target_matches(HEAD)``. Check it
    before launch and again under the results lock before publishing the outcome.

    ``claim`` is the caller's hold on the task (the flow keeps one per task);
    without it this call takes the task itself, so a task another session is
    running, or whose last run's end is unconfirmed, is refused before anything
    runs (``handoff.ClaimRefused``). Each run's start, executor run ID and end
    are written to the handoff record.
    """

    from .handoff import RunEnd, claim_task  # handoff imports this module

    if checks is not None and checks.get(check_id) is not None:
        return _verify_allowlisted(plan_path, results_path, task_id, check_id, checks, repo=repo, timeout=timeout,
                                   lock_timeout=lock_timeout, environ=environ, runner_factory=check_runner_factory,
                                   now=now, git=git, claim=claim, target_matches=target_matches)
    plan_path, results_path, repo = Path(plan_path), Path(results_path), Path(repo).resolve()
    plan, command, digest = prepare(plan_path, results_path, task_id, check_id, repo)
    own_files = tool_files(plan_path, results_path)
    before = source_state(repo, own_files)
    if before.digest is None:
        raise VerificationSetupError(before.error or "검증 대상 파일을 확인할 수 없음")
    basis = code_basis(repo, own_files, git)
    if target_matches is not None and not target_matches(basis.head):
        raise VerificationSetupError("실행 직전 검증 대상이 바뀜")
    python = python if python is not None else sys.executable
    if not python:
        raise VerificationSetupError("Python 실행 파일 경로를 알 수 없어 실행하지 않음")

    def execute(held) -> VerificationRun:
        held.run_started(check_id)
        try:
            run = _execute(plan_path, results_path, task_id, check_id, repo, command, digest, before, basis,
                           own_files, python, timeout, lock_timeout, environ, runner_factory, now,
                           lambda pid: held.executor_started(check_id, f"pid:{pid}"), target_matches)
        except VerificationTimedOut as exc:
            held.run_ended(check_id, RunEnd.UNKNOWN, message=exc.message)
            raise
        except VerificationNotStarted as exc:
            held.run_ended(check_id, RunEnd.NOT_STARTED, message=exc.message)
            raise
        except VerificationNotRecorded as exc:
            held.run_ended(check_id, RunEnd.EXITED, exit_code=exc.result.exit_code, message=exc.message)
            raise
        except VerificationNotCompleted as exc:
            held.run_ended(check_id, RunEnd.EXITED, message=exc.message)
            raise
        except BaseException as exc:
            held.run_ended(check_id, RunEnd.UNKNOWN, message=f"중단됨 ({type(exc).__name__}) · 테스트 프로세스 종료 미확인")
            raise
        held.run_ended(check_id, RunEnd.EXITED, outcome=run.result.outcome.value, exit_code=run.result.exit_code,
                       message=run.summary, result_ref=f"{results_path.name}#{task_id}/{check_id}")
        return run

    if claim is not None:
        return execute(claim)
    with claim_task(plan_path, results_path, plan, task_id, (check_id,), repo=repo, source=before, basis=basis,
                    lock_timeout=lock_timeout, now=now) as held:
        return execute(held)


def _execute(plan_path, results_path, task_id, check_id, repo, command, digest, before, basis, own_files, python,
             timeout, lock_timeout, environ, runner_factory, now, on_start, target_matches) -> VerificationRun:
    runner = runner_factory(child_environment(repo, os.environ if environ is None else environ))
    started = now()
    extra = {"on_start": on_start} if getattr(runner, "reports_start", False) else {}
    try:  # no lock is held while the tests run
        output = runner.run(command.argv(python), timeout=timeout, cwd=str(repo), **extra)
    except CommandTimeout:
        raise VerificationTimedOut(
            f"제한 시간 {timeout:g}초 초과 · 하위 프로세스 종료 미확인"
        ) from None
    except CommandLaunchError as exc:
        raise VerificationNotStarted(f"실행하지 못함 ({exc})") from None

    after = source_state(repo, own_files)
    if after.digest != before.digest:
        raise VerificationNotCompleted(
            f"테스트하는 동안 검증 대상 파일({scope_text()})이 바뀌어 어느 코드의 결과인지 알 수 없음"
        )

    summary = summarize(output)
    if summary.no_tests or summary.tests_run == 0:
        raise VerificationNotCompleted(f"실행된 테스트가 없음 (tests 폴더 확인, 종료 코드 {output.exit_code})")
    if summary.tests_run is None and output.exit_code == 0:
        raise VerificationNotCompleted("실행된 테스트 수를 확인할 수 없어 통과로 기록하지 않음")

    outcome = Outcome.PASSED if output.exit_code == 0 else Outcome.FAILED
    stamp = started.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    result = VerificationResult(
        task_id, check_id, outcome, output.exit_code, f"{command.display} · {stamp} · {summary.text}", digest,
        before.digest, basis.head, basis.dirty,
    )
    kept, replaced = save_result(plan_path, results_path, result, lock_timeout=lock_timeout,
                                 target_matches=target_matches)
    return VerificationRun(result, command, output, summary.text, kept, replaced)


# --- allowlist checks (tasks.checks, D6) --------------------------------------------------


@dataclass(frozen=True)
class AllowlistedCommand:
    """Stands in for :class:`CheckCommand` in the run of an allowlist check."""

    check_id: str
    label: str
    display: str  # the program's file name and arguments; never a local folder
    spec: object


def _plan_check(plan_path: Path, results_path: Path, task_id: str, check_id: str):
    plan = load_plan(plan_path)
    issues = validate(plan)
    if issues:
        raise VerificationSetupError("작업 정의에 오류가 있어 검증하지 않음", issues)
    task = next((t for t in plan.tasks if t.task_id == task_id), None)
    if task is None:
        raise VerificationSetupError(f"작업 {task_id}이(가) 작업 정의에 없음")
    check = next((c for c in task.checks if c.check_id == check_id), None)
    if check is None:
        raise VerificationSetupError(f"작업 {task_id}에 검증 조건 {check_id}이(가) 없음")
    if not results_path.parent.is_dir():
        raise VerificationSetupError(f"검증 결과를 저장할 폴더가 없음 ({results_path.name})")
    issues = validate(plan, load_results(results_path))
    if issues:
        raise VerificationSetupError(f"기존 검증 결과에 오류가 있어 덮어쓰지 않음 ({results_path.name})", issues)
    return plan, task, check


def _reloaded_spec(registry, check_id: str):
    """The entry as the file says now: an edit after loading refuses the run or the save."""

    from .checks import CheckConfigError, load_registry

    try:
        latest = load_registry(registry.path)
    except CheckConfigError as exc:
        return None, exc.message
    spec = latest.get(check_id)
    if spec is None:
        return None, f"검증 명령 목록에서 {check_id}이(가) 빠짐"
    if spec.canonical != registry.get(check_id).canonical:
        return None, f"검증 명령 목록의 {check_id} 정의가 바뀜 · 다시 승인한 뒤 실행"
    return spec, None


def prepare_allowlisted(plan_path, results_path, task_id: str, check_id: str, repo, registry, *,
                        environ: Mapping[str, str] | None = None, git: GitReader | None = None):
    """Every refusal an allowlist check gets before it runs. Runs and writes nothing.

    Returns (plan, task, check, spec, current state, effective check digest, cwd).
    """

    from .checks import APPROVAL_TEXT, check_current, effective_digest

    plan_path, results_path, repo = Path(plan_path), Path(results_path), Path(repo).resolve()
    plan, task, check = _plan_check(plan_path, results_path, task_id, check_id)
    spec, problem = _reloaded_spec(registry, check_id)
    if spec is None:
        raise VerificationSetupError(f"검증 조건 {check_id}을(를) 실행하지 않음 · {problem}")
    current = check_current(registry, spec, repo, tool_files(plan_path, results_path),
                            os.environ if environ is None else environ, git)
    if not current.approved:
        raise VerificationSetupError(
            f"검증 조건 {check_id}을(를) 실행하지 않음 · {APPROVAL_TEXT[current.approval]} "
            f"(사용자가 python -m orca_orchestrator.checks --approve {check_id}로 확인)")
    if current.identity.digest is None:
        raise VerificationSetupError(f"검증 조건 {check_id}의 실행 환경을 확인할 수 없어 실행하지 않음 · {current.identity.error}")
    if current.source.digest is None:
        raise VerificationSetupError(f"검증 조건 {check_id}의 입력을 확인할 수 없어 실행하지 않음 · {current.source.error}")
    cwd = repo if spec.cwd == "." else repo / spec.cwd
    try:
        inside = cwd.is_dir() and cwd.resolve().relative_to(repo) is not None
    except ValueError:
        inside = False
    if not inside:
        raise VerificationSetupError(f"검증 조건 {check_id}의 실행 폴더가 없거나 저장소 밖임 ({spec.cwd})")
    return plan, task, check, spec, current, effective_digest(task, check, spec, current.identity.digest), cwd


def _still_same(registry, spec, before, repo: Path, own_files, environ, git):
    """(why the definition, approval, environment or inputs differ from ``before`` now or None, the state now)."""

    from .checks import APPROVAL_TEXT, check_current

    latest, problem = _reloaded_spec(registry, spec.check_id)
    if latest is None:
        return f"검증하는 동안 {problem}", None
    now = check_current(registry, latest, repo, own_files, environ, git)
    if not now.approved:
        return f"검증하는 동안 승인 상태가 바뀜 ({APPROVAL_TEXT[now.approval]})", now
    if now.identity.digest != before.identity.digest:
        return "검증하는 동안 실행 환경(실행 파일·환경변수·인자 파일·설치 의존성)이 바뀌어 어느 환경의 결과인지 알 수 없음", now
    if now.source.digest != before.source.digest:
        scope = "선언한 입력" if spec.scope == "scoped" else "저장소 파일"
        return f"검증하는 동안 {scope}이(가) 바뀌어 어느 코드의 결과인지 알 수 없음", now
    return None, now


def _verify_allowlisted(plan_path, results_path, task_id: str, check_id: str, registry, *, repo, timeout: float,
                        lock_timeout: float, environ, runner_factory, now, git, claim, target_matches) -> VerificationRun:
    from .checks import executable_path
    from .handoff import RunEnd, claim_task  # handoff imports this module

    plan_path, results_path, repo = Path(plan_path), Path(results_path), Path(repo).resolve()
    env_now = os.environ if environ is None else environ
    plan, task, check, spec, before, digest, cwd = prepare_allowlisted(
        plan_path, results_path, task_id, check_id, repo, registry, environ=env_now, git=git)
    own_files = tool_files(plan_path, results_path)
    legacy = source_state(repo, own_files)  # kept in the handoff attempt as before; never judges this check
    basis = code_basis(repo, (*own_files, *registry.own_files()), git)
    if target_matches is not None and not target_matches(basis.head):
        raise VerificationSetupError("실행 직전 검증 대상이 바뀜")
    command = AllowlistedCommand(check_id, spec.label, spec.display, spec)
    argv = [str(executable_path(spec)), *spec.argv[1:]]
    limit = min(timeout, spec.timeout)

    def body(on_start) -> VerificationRun:
        return _execute_allowlisted(plan_path, results_path, task_id, check_id, registry, spec, before, digest,
                                    basis, own_files, repo, cwd, argv, limit, command, lock_timeout, env_now,
                                    runner_factory, now, git, on_start, target_matches)

    def execute(held) -> VerificationRun:
        held.run_started(check_id)
        try:
            run = body(lambda pid: held.executor_started(check_id, f"pid:{pid}"))
        except VerificationTimedOut as exc:
            held.run_ended(check_id, RunEnd.UNKNOWN, message=exc.message)
            raise
        except VerificationNotStarted as exc:
            held.run_ended(check_id, RunEnd.NOT_STARTED, message=exc.message)
            raise
        except VerificationNotRecorded as exc:
            held.run_ended(check_id, RunEnd.EXITED, exit_code=exc.result.exit_code, message=exc.message)
            raise
        except VerificationNotCompleted as exc:
            held.run_ended(check_id, RunEnd.EXITED, message=exc.message)
            raise
        except BaseException as exc:
            held.run_ended(check_id, RunEnd.UNKNOWN,
                           message=f"중단됨 ({type(exc).__name__}) · 검증 프로세스 트리 종료 미확인")
            raise
        held.run_ended(check_id, RunEnd.EXITED, outcome=run.result.outcome.value, exit_code=run.result.exit_code,
                       message=run.summary, result_ref=f"{results_path.name}#{task_id}/{check_id}")
        return run

    if claim is not None:
        return execute(claim)
    with claim_task(plan_path, results_path, plan, task_id, (check_id,), repo=repo, source=legacy, basis=basis,
                    lock_timeout=lock_timeout, now=now, registry=registry) as held:
        return execute(held)


def _execute_allowlisted(plan_path, results_path, task_id, check_id, registry, spec, before, digest, basis,
                         own_files, repo, cwd, argv, limit, command, lock_timeout, environ, runner_factory, now, git,
                         on_start, target_matches) -> VerificationRun:
    from .check_runner import ProcessTreeRunner, TreeEndUnknown
    from .checks import child_environment, effective_digest, judge, redact

    factory = runner_factory or ProcessTreeRunner
    runner = factory(child_environment(spec, repo, environ), max_bytes=spec.max_output_bytes)
    started = now()
    try:  # no lock is held while the check runs
        output = runner.run(argv, timeout=limit, cwd=str(cwd), on_start=on_start)
    except TreeEndUnknown as exc:
        raise VerificationTimedOut(f"{exc.message} · 종료 미확인으로 기록") from None
    except CommandTimeout:
        raise VerificationTimedOut(f"제한 시간 {limit:g}초 초과 · 하위 프로세스 종료 미확인") from None
    except CommandLaunchError as exc:
        raise VerificationNotStarted(f"실행하지 못함 ({exc})") from None

    problem, _ = _still_same(registry, spec, before, repo, own_files, environ, git)
    if problem:
        raise VerificationNotCompleted(problem)
    truncated = bool(getattr(output, "truncated", False))
    verdict = judge(spec, output.exit_code, output.stdout, output.stderr, truncated, environ)
    if verdict.outcome is None:
        raise VerificationNotCompleted(f"{verdict.refusal} (종료 코드 {output.exit_code})")
    stamp = started.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    result = VerificationResult(
        task_id, check_id, verdict.outcome, output.exit_code,
        redact(f"{spec.display} · {stamp} · {verdict.summary}", environ), digest,
        before.source.digest, basis.head, basis.dirty,
    )

    def recheck(latest_plan: TaskPlan) -> str | None:
        task = next((t for t in latest_plan.tasks if t.task_id == task_id), None)
        check = next((c for c in task.checks if c.check_id == check_id), None) if task else None
        if check is None:
            return f"검증하는 동안 작업 정의에서 {task_id}/{check_id}이(가) 빠짐 ({plan_path.name})"
        changed, now_state = _still_same(registry, spec, before, repo, own_files, environ, git)
        if changed:
            return f"저장 직전 확인: {changed}"
        if effective_digest(task, check, spec, now_state.identity.digest) != digest:
            return f"검증하는 동안 작업 정의의 검증 조건이 바뀜 ({plan_path.name})"
        return None

    kept, replaced = save_result(plan_path, results_path, result, lock_timeout=lock_timeout, recheck=recheck,
                                 target_matches=target_matches)
    shown = CommandResult(tuple(argv), output.exit_code, redact(output.stdout, environ), redact(output.stderr, environ))
    return VerificationRun(result, command, shown, verdict.summary, kept, replaced)
