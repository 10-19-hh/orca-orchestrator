"""``python -m orca_orchestrator.checks`` — show allowlist checks and record a person's approval.

Without ``--approve`` it only reads: each check's exact argv, folder, role,
kind, scope and inputs, and whether the approval, the execution environment
and the inputs can be confirmed now.

``--approve ID ...`` asks, in an interactive terminal only, for the person to
type each check's confirmation code (its ID and 8 hex of the definition and
executable digests). Only typed matches are recorded. Approval lets the check
run until its entry or executable changes; it is not final change approval
and does not change the Worker dispatch gate.

Exit codes: 0 read or approved, 2 refused (unusable file, not a terminal,
unknown ID, nothing confirmed).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .tasks.checks import (
    APPROVAL_TEXT,
    CheckConfigError,
    check_current,
    describe,
    load_registry,
    record_approval,
)

EXIT_OK, EXIT_REFUSED = 0, 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m orca_orchestrator.checks",
        description="추가 검증 명령 목록(check-allowlist@1)을 보여 주고, 사용자가 직접 확인한 항목만 승인 기록에 남깁니다.",
    )
    parser.add_argument("--checks", required=True, metavar="ALLOWLIST_JSON", help="검증 명령 목록 파일")
    parser.add_argument("--repo", default=".", metavar="DIR", help="입력과 실행 환경을 확인할 저장소 루트 (기본: 현재 폴더)")
    parser.add_argument("--approve", nargs="+", metavar="CHECK_ID", help="대화형 터미널에서 확인 코드를 입력한 항목만 승인")
    parser.add_argument("--note", metavar="TEXT", help="승인 기록에 남길 메모")
    return parser


def _say(line: str = "") -> None:
    print(line, flush=True)


def _show(registry, repo: Path) -> None:
    _say(f"검증 명령 목록 {registry.path.name} · 승인 기록 {registry.approval_path.name}")
    if registry.required_global:
        _say(f"필수 Global 검증: {', '.join(registry.required_global)}")
    for cid, spec in registry.checks.items():
        cur = check_current(registry, spec, repo, (), os.environ)
        _say(f"{cid} · {spec.label} · {APPROVAL_TEXT[cur.approval]}")
        _say(f"  {describe(spec)}")
        _say(f"  정의 {spec.definition_digest[:12]} · 실행 파일 {(cur.executable_digest or '확인 불가')[:12]}")
        if spec.environment_inputs:
            _say(f"  실행 환경 입력: {', '.join(spec.environment_inputs)}")
        identity = cur.identity.digest or f"확인 불가 · {cur.identity.error}"
        source = cur.source.digest or f"확인 불가 · {cur.source.error}"
        _say(f"  실행 환경 지문 {identity} · 입력 지문 {source} ({cur.source.files}개 파일)")


def main(argv: list[str] | None = None, *, stdin=None, stdout_tty: bool | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.note and not args.approve:
        parser.error("--note는 --approve와 함께 씁니다.")
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    try:
        registry = load_registry(args.checks)
    except CheckConfigError as exc:
        _say(f"읽지 않음 · {exc.message}")
        return EXIT_REFUSED
    repo = Path(args.repo).resolve()
    _show(registry, repo)
    if not args.approve:
        return EXIT_OK

    stdin = stdin or sys.stdin
    interactive = stdin.isatty() and (sys.stdout.isatty() if stdout_tty is None else stdout_tty)
    if not interactive:
        _say("승인하지 않음 · 승인은 사용자가 대화형 터미널에서 확인 코드를 직접 입력할 때만 기록합니다.")
        return EXIT_REFUSED

    def confirm(spec, executable: str, code: str) -> bool:
        _say("")
        _say(f"[{spec.check_id}] {spec.label}")
        _say(f"  실행 파일 {executable}")
        _say(f"  {describe(spec)}")
        _say("  이 명령은 저장소 코드를 실행합니다. 셸 없이 실행하지만 샌드박스는 아닙니다.")
        _say(f"  승인하려면 다음을 그대로 입력: {code}")
        print("  > ", end="", flush=True)
        line = stdin.readline()
        ok = line.strip() == code
        _say("  승인함" if ok else "  건너뜀 (입력이 다름)")
        return ok

    try:
        approved = record_approval(registry, args.approve, confirm, note=args.note)
    except CheckConfigError as exc:
        _say(f"승인하지 않음 · {exc.message}")
        return EXIT_REFUSED
    if not approved:
        _say("승인한 항목 없음 · 파일을 바꾸지 않았습니다.")
        return EXIT_REFUSED
    _say(f"승인 기록: {registry.approval_path.name} · {', '.join(approved)}")
    _say("정의나 실행 파일이 바뀌면 다시 승인해야 실행합니다. 최종 변경 승인과 Worker 전송 차단은 바뀌지 않습니다.")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
