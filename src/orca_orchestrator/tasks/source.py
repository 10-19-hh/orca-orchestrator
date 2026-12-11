"""Reads a task plan, verification results, flow status and review into a displayable board.

Sources only read files (and, with a repository, run read-only Git commands).
A board is rebuilt on every refresh, so edits to the files (including what a
running flow writes) and to the code show up after pressing ``r``. Loading a
board never records a decision.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from importlib import resources
from pathlib import Path
from typing import Callable, Protocol

from .codebase import ChangeSet, ChangeStatus, CodeBasis, FileChange, SourceState
from .contract import PlanFormatError, PlanIssue, TaskPlan, parse_plan, parse_results, plan_digest, validate
from .flow import FlowStatus, FlowStatusError, FlowView, parse_flow_status, select
from .paths import approval_path, flow_status_path, tool_files
from .progress import PlanProgress, evaluate
from .handoff import ResumeView, blocked_map, parse_handoff_text, reconcile
from .locks import is_held
from .paths import handoff_path, run_lock_path
from .review import CodeState, Review, build_review, parse_approval_text, read_code, run_blockers


class BoardState(str, Enum):
    OK = "ok"
    INVALID = "invalid"  # contract issues: nothing is judged
    UNREADABLE = "unreadable"  # file, JSON or shape problem
    NOT_CONFIGURED = "not_configured"


@dataclass(frozen=True)
class TaskBoard:
    state: BoardState
    label: str = ""
    progress: PlanProgress | None = None
    issues: tuple[PlanIssue, ...] = ()
    error: str | None = None
    view: FlowView | None = None  # next task and blockers, when OK
    flow: FlowStatus | None = None  # what the last flow run recorded, if any
    flow_error: str | None = None  # the flow status file exists but cannot be read
    review: Review | None = None  # code basis, changes and approval, when a repository is known
    resume: ResumeView | None = None  # handoff record compared with the plan, code and results


NOT_CONFIGURED = TaskBoard(BoardState.NOT_CONFIGURED)


class TaskSource(Protocol):
    def load(self) -> TaskBoard: ...


def _json(text: str, name: str) -> object:
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise PlanFormatError(name, f"JSON 형식 오류 ({exc.lineno}행)") from None


def _flow(flow_text: str | None, flow_name: str) -> tuple[FlowStatus | None, str | None]:
    if flow_text is None:
        return None, None
    try:
        return parse_flow_status(json.loads(flow_text)), None
    except (json.JSONDecodeError, FlowStatusError) as exc:
        return None, f"{flow_name}: {exc}" if isinstance(exc, FlowStatusError) else f"{flow_name}: JSON 형식 오류"


def build_board(plan_text: str, results_text: str | None, label: str, *,
                plan_name: str = "작업 정의", results_name: str = "검증 결과",
                flow_text: str | None = None, flow_name: str = "흐름 상태",
                code: Callable[[TaskPlan], CodeState] | None = None,
                approval_text: str | None = None, approval_name: str = "승인 기록",
                handoff_text: str | None = None, handoff_name: str = "실행 기록",
                live: Callable[[str], bool] = lambda task_id: False) -> TaskBoard:
    """``code`` reads the current code for a plan; without it there is no review.

    ``live(task_id)`` says whether a session holds the task right now.
    """

    try:
        plan_data = _json(plan_text, plan_name)
        plan = parse_plan(plan_data)
        results = parse_results(_json(results_text, results_name)) if results_text is not None else ()
    except PlanFormatError as exc:
        return TaskBoard(BoardState.UNREADABLE, label, error=str(exc))
    issues = validate(plan, results)
    if issues:
        return TaskBoard(BoardState.INVALID, label, issues=issues)
    digest = plan_digest(plan_data)
    state = code(plan) if code is not None else None
    context = state.checks if state else None
    progress = evaluate(plan, results, state.source if state else None, context)
    view = select(plan, progress, context)
    attempts, handoff_error = parse_handoff_text(handoff_text, handoff_name)
    resume = reconcile(plan, progress, attempts, next_task=view.next.task_id if view.next else None, live=live,
                       digest=digest, source=state.source if state else None, error=handoff_error,
                       blocked=blocked_map(view.blockers))
    review = None
    if state is not None:
        record, record_error = parse_approval_text(approval_text, approval_name)
        review = build_review(plan, digest, results, state, record, record_error, run_blockers(resume))
    flow, flow_error = _flow(flow_text, flow_name)
    return TaskBoard(BoardState.OK, label, progress=progress, view=view,
                     flow=flow, flow_error=flow_error, review=review, resume=resume)


def _read_optional(path: Path) -> str | None:
    if not path.exists():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return "\0"  # reported as unreadable by the parser


class FileTaskSource:
    """Plan and results files; with ``repo``, also the code review of that repository.

    ``checks_path`` (a ``check-allowlist@1`` file, needs ``repo``) is read on every
    load; an unusable file makes the board unreadable rather than judging without it.
    """

    def __init__(self, plan_path: str | Path, results_path: str | Path | None = None,
                 repo: str | Path | None = None, checks_path: str | Path | None = None) -> None:
        self.plan_path = Path(plan_path)
        self.results_path = Path(results_path) if results_path is not None else None
        self.repo = Path(repo) if repo is not None else None
        self.checks_path = Path(checks_path) if checks_path is not None else None

    @property
    def label(self) -> str:
        # File names only: the screen never shows a local directory.
        if self.results_path is None:
            return f"{self.plan_path.name} · 검증 결과 없음"
        return f"{self.plan_path.name} · {self.results_path.name}"

    def _read(self, path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            raise PlanFormatError(path.name, "파일을 읽을 수 없음") from None

    def load(self) -> TaskBoard:
        try:
            plan_text = self._read(self.plan_path)
            # a results file that does not exist yet means no results (as verify and flow read it)
            results_text = self._read(self.results_path) if self.results_path and self.results_path.exists() else None
        except PlanFormatError as exc:
            return TaskBoard(BoardState.UNREADABLE, self.label, error=str(exc))
        flow_text, flow_name = None, "흐름 상태"
        approval_text, approval_name = None, "승인 기록"
        handoff_text, handoff_name = None, "실행 기록"
        live = lambda task_id: False  # noqa: E731
        if self.results_path is not None:
            results = self.results_path
            handoff = handoff_path(results)
            handoff_name = handoff.name
            handoff_text = _read_optional(handoff)
            live = lambda task_id: is_held(run_lock_path(results, task_id))  # noqa: E731
            flow_path = flow_status_path(self.results_path)
            flow_name = flow_path.name
            flow_text = _read_optional(flow_path)
            record = approval_path(self.results_path)
            approval_name = record.name
            approval_text = _read_optional(record)
        registry = None
        if self.checks_path is not None:
            from .checks import CheckConfigError, load_registry

            if self.repo is None:
                return TaskBoard(BoardState.UNREADABLE, self.label, error="검증 명령 목록(--checks)은 저장소(--repo)가 있어야 판단함")
            try:
                registry = load_registry(self.checks_path)
            except CheckConfigError as exc:
                return TaskBoard(BoardState.UNREADABLE, self.label, error=exc.message)
        code = None
        if self.repo is not None:
            repo, own = self.repo, tool_files(self.plan_path, self.results_path)
            code = lambda plan: read_code(repo, plan, own, checks=registry)  # noqa: E731
        return build_board(
            plan_text,
            results_text,
            self.label,
            plan_name=self.plan_path.name,
            results_name=self.results_path.name if self.results_path else "검증 결과",
            flow_text=flow_text,
            flow_name=flow_name,
            code=code,
            approval_text=approval_text,
            approval_name=approval_name,
            handoff_text=handoff_text,
            handoff_name=handoff_name,
            live=live,
        )


DEMO_PLAN = "demo_task_plan.json"
DEMO_CODE = "demo_code.json"


@dataclass(frozen=True)
class DemoVariant:
    results: str | None  # results fixture
    flow: str | None  # flow status fixture
    approval: str | None  # decision fixture
    code: str  # key in demo_code.json: the repository state this scene shows
    label: str
    handoff: str | None = None  # execution record fixture (no session is ever live in the demo)


DEMO_RESULTS: dict[str, DemoVariant] = {
    "passed": DemoVariant("demo_results_passed.json", None, None, "current", "데모 계획 · 선행 작업 검증 통과",
                          "demo_handoff_passed.json"),
    "failed": DemoVariant("demo_results_failed.json", "demo_flow_failed.json", None, "current",
                          "데모 계획 · 선행 작업 검증 실패"),
    "none": DemoVariant(None, None, None, "current", "데모 계획 · 검증 결과 없음"),
    "approved": DemoVariant("demo_results_all.json", None, "demo_approval.json", "current", "데모 계획 · 사용자 승인됨"),
    "changed": DemoVariant("demo_results_all.json", None, "demo_approval.json", "changed",
                           "데모 계획 · 승인 후 코드 변경"),
    "protected": DemoVariant("demo_results_all.json", None, None, "protected", "데모 계획 · 보호 경로 변경"),
    "interrupted": DemoVariant(None, "demo_flow_running.json", None, "current", "데모 계획 · 실행 중 중단",
                               "demo_handoff_interrupted.json"),
    "worker": DemoVariant("demo_results_passed.json", None, None, "current", "데모 계획 · Worker 조회 실패",
                          "demo_handoff_worker.json"),
    "worker-finishing": DemoVariant("demo_results_passed.json", None, None, "current",
                                    "데모 계획 · Worker 작업 완료·터미널 정리 중", "demo_handoff_worker_finishing.json"),
    "worker-exited": DemoVariant("demo_results_passed.json", None, None, "current", "데모 계획 · Worker 종료 확인",
                                 "demo_handoff_worker_exited.json"),
}


def _fixture_text(name: str) -> str:
    return resources.files("orca_orchestrator").joinpath("fixtures", name).read_text(encoding="utf-8")


def demo_code_state(key: str) -> CodeState:
    """A fixed repository state from package data; no file or Git access."""

    data = json.loads(_fixture_text(DEMO_CODE))[key]
    changes = data["changes"]
    return CodeState(
        SourceState(data["source_digest"], data["source_files"]),
        CodeBasis(data["head"], data["dirty"]),
        ChangeSet(changes["base"], changes["base_sha"],
                  tuple(FileChange(c["path"], ChangeStatus(c["status"])) for c in changes["files"]),
                  changes["digest"]),
    )


class DemoTaskSource:
    """Bundled demo plan with two dependent tasks; reads package data only."""

    def __init__(self, variant: str = "passed") -> None:
        if variant not in DEMO_RESULTS:
            raise ValueError(f"unknown demo results variant: {variant}")
        self.variant = variant

    def load(self) -> TaskBoard:
        v = DEMO_RESULTS[self.variant]
        state = demo_code_state(v.code)
        return build_board(_fixture_text(DEMO_PLAN), _fixture_text(v.results) if v.results else None, v.label,
                           plan_name=DEMO_PLAN, results_name=v.results or "검증 결과",
                           flow_text=_fixture_text(v.flow) if v.flow else None, flow_name=v.flow or "흐름 상태",
                           code=lambda plan: state,
                           approval_text=_fixture_text(v.approval) if v.approval else None,
                           approval_name=v.approval or "승인 기록",
                           handoff_text=_fixture_text(v.handoff) if v.handoff else None,
                           handoff_name=v.handoff or "실행 기록")
