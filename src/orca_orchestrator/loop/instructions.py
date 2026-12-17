"""Worker instructions built from the task contract (M1-2).

The text is built only from the plan (requirement IDs and acceptance, task
paths, protected paths, checks) and from what the loop itself observed (the
failure summary for the one remediation). Nothing the Worker wrote earlier is
copied in except the summary of a failed check, which is labelled as such.
"""

from __future__ import annotations

from ..tasks.contract import Task, TaskPlan
from ..tasks.verification import SUPPORTED_CHECKS
from .worker_handoff import WORKER_HANDOFF_SCHEMA

MAX_FAILURE_CHARS = 4000


def _bullets(items, empty: str = "- (없음)") -> list[str]:
    lines = [f"- {item}" for item in items]
    return lines or [empty]


def build_instruction(plan: TaskPlan, task: Task, *, round_no: int, round_id: str, handoff_file: str,
                      base_sha: str, failure: str | None = None, registry=None, cross=False) -> str:
    """The ``--spec`` text for one worker-start. ``handoff_file`` is repository-relative.

    ``registry`` (the session's ``tasks.checks.CheckRegistry``) names how an allowlist check runs.
    """

    requirements = {r.requirement_id: r for r in plan.requirements}
    checks = []
    for c in task.checks:
        listed = registry.get(c.check_id) if registry is not None else None
        command = SUPPORTED_CHECKS.get(c.check_id)
        run = listed.display if listed else command.display if command else (c.command or "명령 없음")
        checks.append(f"{c.check_id}: {c.description} (오케스트레이터가 실행: {run})")
    lines = [
        f"# 작업 {task.task_id}: {task.title}" + (" (보완 지시)" if round_no > 1 else ""),
        "",
        "Orca Orchestrator가 보낸 작업입니다. 이 worktree에서 아래 작업 하나만 구현하세요.",
        "",
        "## 요구사항과 수락 기준",
    ]
    for rid in task.requirement_ids:
        r = requirements.get(rid)
        lines.append(f"- {rid} {r.title}: {r.acceptance}" if r else f"- {rid}")
    lines += ["", "## 바꿔도 되는 경로", *_bullets(task.paths, "- (지정 없음: 작업에 필요한 최소 범위)")]
    lines += ["", "## 바꾸면 안 되는 경로", *_bullets(task.protected_paths)]
    lines += ["", "## 완료 판정 (오케스트레이터가 직접 실행)", *_bullets(checks)]
    if failure:
        text = failure if len(failure) <= MAX_FAILURE_CHARS else failure[:MAX_FAILURE_CHARS] + " …(생략)"
        lines += ["", "## 이전 시도에서 실패한 내용 (오케스트레이터 관측)", text,
                  "", "위 실패를 고치는 데 필요한 변경만 하세요. 이번이 마지막 자동 보완입니다."]
    lines += [
        "",
        "## 규칙",
        "- 시작할 때 HEAD는 " + base_sha + " 입니다. 브랜치를 바꾸지 마세요.",
        "- 작업이 끝나면 변경을 이 브랜치에 커밋하세요. 작업 트리에 커밋하지 않은 변경을 남기지 마세요.",
        "- 금지: git push, merge, rebase, reset --hard, 다른 브랜치 checkout, 배포, 다른 저장소 수정.",
        "- 금지: API 키 설정이나 결제·추가 사용량 관련 설정 변경.",
        "- 판단이 필요하거나 막히면 추측하지 말고 HANDOFF의 status를 need-input 또는 blocked로 남기고 멈추세요.",
        "",
        "## 마지막 단계: HANDOFF 파일 (필수)",
        f"작업을 멈추기 직전에 `{handoff_file}` 파일을 UTF-8 JSON으로 만드세요. 이 파일은 커밋하지 마세요.",
        ("실제 모델 ID를 포함해 아래 10개 필드를 작성하세요. 모델 확인 불가 시 need-input으로 보고하세요."
         if cross else "필드는 아래 9개만 쓰고, 값은 실제 상태로 채우세요."),
        "```json",
        "{",
        f'  "schema": "{"orca-orchestrator/worker-handoff@2" if cross else WORKER_HANDOFF_SCHEMA}",',
        *(['  "model": "실제 모델 ID",'] if cross else []),
        f'  "task": "{task.task_id}",',
        f'  "round_id": "{round_id}",',
        '  "status": "done | blocked | need-input 중 하나",',
        f'  "base_sha": "{base_sha}",',
        '  "head_sha": "커밋 후 git rev-parse HEAD 결과 (40자리)",',
        '  "summary": "무엇을 바꿨는지",',
        '  "tests": ["직접 실행한 테스트 명령과 결과"],',
        '  "next": "다음에 할 일 또는 사람에게 필요한 것"',
        "}",
        "```",
        "HANDOFF를 쓴 뒤에는 더 이상 파일을 바꾸지 말고 종료하세요.",
    ]
    return "\n".join(lines)
