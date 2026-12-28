"""Standalone, read-only integrity inspection."""

from __future__ import annotations

import argparse
import json
import sys
from typing import NoReturn

from . import Policy, Report, Verdict, inspect_repository


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse's default diagnostic can echo untrusted arguments.
        self.exit(2, "인자를 확인하세요. python -m orca_orchestrator.integrity --help\n")


def summary(report: Report) -> str:
    lines = [
        f"{report.verdict.value} · 변경 {len(report.changes)}건 · 발견 {len(report.findings)}건 · 원인 {len(report.groups)}묶음",
        f"기준 {report.base_sha or '-'}",
        f"대상 {report.target_sha or '-'} · {'인덱스·작업 폴더 포함' if report.include_worktree else '커밋만'}",
        f"입력 지문 {report.input_fingerprint or '-'}",
    ]
    for group in report.groups:
        item = group[0]
        places: dict[str, list[str]] = {}
        for found in group:
            path = json.dumps(found.path, ensure_ascii=False) if found.path else "-"
            places.setdefault(path, []).extend([str(found.line)] if found.line else [])
        shown = [f"{path}:{', '.join(at)}" if at else path for path, at in places.items()]
        lines.append(f"[{item.severity.value}] {item.kind} · {item.layer.value}/{item.side} · "
                     f"{shown[0] if len(group) == 1 else f'{len(group)}곳'} · {item.reason}")
        lines += [f"    {place}" for place in shown] if len(group) > 1 else []
    if report.verdict == Verdict.REVIEW_REQUIRED:
        lines.append("별도 검토·승인 증거 필요 · 자동 승인 없음")
    elif report.verdict == Verdict.UNKNOWN:
        lines.append("판정 불가 · 입력을 확인하고 다시 검사해야 함")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(prog="python -m orca_orchestrator.integrity", allow_abbrev=False,
                     description="기준 커밋과 검증 대상을 읽기 전용으로 대조합니다. 검사 명령을 실행하지 않습니다.")
    parser.add_argument("--repo", default=".", help="Git 작업 트리 최상위 폴더")
    parser.add_argument("--base", required=True, help="신뢰하는 전체 기준 커밋 SHA")
    parser.add_argument("--target", default="HEAD", help="전체 대상 커밋 SHA (기본 HEAD)")
    parser.add_argument("--commits-only", action="store_true", help="인덱스와 작업 폴더를 제외한 커밋 간 비교")
    parser.add_argument("--tasks", help="기준 커밋의 task-plan@1 파일 경로")
    parser.add_argument("--checks", help="기준 커밋의 check-allowlist@1 파일 경로")
    parser.add_argument("--protected-path", action="append", default=[], help="보호할 상대 경로 (반복 가능)")
    parser.add_argument("--policy-path", action="append", default=[], help="추가 정책 상대 경로 (반복 가능)")
    parser.add_argument("--test-path", action="append", default=[], help="추가 Python 테스트 상대 경로 (반복 가능)")
    parser.add_argument("--expect-fingerprint", help="재검사할 이전 입력 지문 (다르면 판정 불가)")
    parser.add_argument("--json", action="store_true", help="결정론적 JSON 한 건 출력")
    args = parser.parse_args(argv)
    policy = Policy(args.tasks, args.checks, tuple(args.protected_path), tuple(args.policy_path), tuple(args.test_path))
    report = inspect_repository(args.repo, args.base, args.target, policy=policy, include_worktree=not args.commits_only,
                                expected_fingerprint=args.expect_fingerprint)
    print(report.to_json() if args.json else summary(report))
    return {Verdict.CLEAN: 0, Verdict.REVIEW_REQUIRED: 1, Verdict.UNKNOWN: 2}[report.verdict]


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    raise SystemExit(main())
