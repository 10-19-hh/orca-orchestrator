"""``python -m orca_orchestrator.loop`` — the supervised automatic loop (MVP M1).

Run it inside the Orca terminal of the allow-listed worktree. Typical first use::

    python -m orca_orchestrator.loop allow .
    python -m orca_orchestrator.loop confirm-billing --provider claude \\
        --subscription-login --extra-usage-off --auto-recharge-off
    python -m orca_orchestrator.loop start --tasks plan.json --results results.json --max-tasks 1
    # ... loop stops at a human point ...
    python -m orca_orchestrator.loop approve --note "확인함"   # approves and continues

With ``start --checks ALLOWLIST`` (check-allowlist@1) the session also runs the
allowlist checks a person approved with ``python -m orca_orchestrator.checks
--approve``; a task whose checks are not all runnable and approved stops in
``blocked`` before anything is sent. Without it nothing differs.

``import-store [--store PATH]`` copies the state folder and the session's JSON records into
the SQLite store (default ``<home>/store.db``; refused while a loop process holds loop.lock);
``export-store --out DIR`` writes them back out. From the first command after the import the
loop keeps its state in ``<home>/store.db`` (one transaction per change) instead of
``loop-state.json``, which stays as the import source and is no longer read; ``status`` says
so. Without ``store.db`` nothing differs. See docs/loop-m3.md.

Exit codes: 0 stopped at approval or all done, 1 stopped for the person
(blocked, reconcile, session end), 2 refused before changing anything.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ..orca.adapter import OrcaCliAdapter, resolve_cli
from ..orca.errors import OrcaAdapterError
from ..orca.runner import SubprocessRunner
from ..tasks.checks import CheckConfigError, load_registry
from ..tasks.flow import inspect
from ..tasks.progress import TaskState
from ..tasks.verification import SUPPORTED_CHECKS, VerificationSetupError
from ..store import StoreError
from . import carryover, cross_review, gate, scheduler, usage
from .engine import Loop, LoopRefused, iso
from .state import DEFAULT_CHECK_TIMEOUT_MINUTES, Phase, Session, StateError, default_home, select_backend, state_document

EXIT_OK, EXIT_HUMAN, EXIT_REFUSED = 0, 1, 2
WORKER_START_TIMEOUT_SECONDS = 120.0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m orca_orchestrator.loop",
                                description="감독 모드 자동 루프: 작업 지시 → HANDOFF 감지 → 로컬 검증 → 승인 또는 보완 1회")
    p.add_argument("--home", metavar="DIR", help="루프 상태 폴더 (기본: ORCA_LOOP_HOME 또는 ~/.orca-orchestrator/loop)")
    sub = p.add_subparsers(dest="command", required=True)
    usage.configure(sub)

    a = sub.add_parser("allow", help="worktree를 전송 허용 목록에 추가")
    a.add_argument("path", nargs="?", default=".")
    a.add_argument("--orca-version", help="직접 확인한 Orca 버전을 추가로 허용 (예: 1.4.268)")

    c = sub.add_parser("confirm-billing", help="Provider 구독 로그인·추가 사용량·자동 충전 확인을 기록 (사람이 직접 확인)")
    c.add_argument("--provider", default="claude", choices=gate.PROVIDERS)
    c.add_argument("--subscription-login", action="store_true", help="공식 CLI에 내 구독 계정으로 로그인했음")
    c.add_argument("--extra-usage-off", action="store_true", help="추가 사용량(크레딧 사용)이 꺼져 있음")
    c.add_argument("--auto-recharge-off", action="store_true", help="자동 충전이 꺼져 있음")
    c.add_argument("--note", default="", help="어디서 확인했는지")

    check = sub.add_parser("check-plan", help="세션 없이 다음 작업과 검증 조건 확인")
    check.add_argument("--tasks", required=True, metavar="PLAN_JSON")
    check.add_argument("--results", required=True, metavar="RESULTS_JSON")
    check.add_argument("--repo", default=".", metavar="DIR")

    s = sub.add_parser("start", help="세션을 승인하고 루프 시작")
    s.add_argument("--account", help="Provider별 로컬 계정 별칭 (SQLite 기본 default)")
    s.add_argument("--max-retries", type=int, default=3)
    s.add_argument("--max-wait-minutes", type=int, default=60)
    s.add_argument("--tasks", required=True, metavar="PLAN_JSON")
    s.add_argument("--results", required=True, metavar="RESULTS_JSON")
    s.add_argument("--repo", default=".", metavar="DIR", help="대상 worktree 루트 (기본: 현재 폴더)")
    choice = s.add_mutually_exclusive_group()
    choice.add_argument("--providers", nargs="+", choices=gate.PROVIDERS, help="배정 순서 (SQLite 전용)")
    choice.add_argument("--provider", default="claude", choices=gate.PROVIDERS,
                   help="작업을 받을 Worker (기본 claude). 병렬로 돌릴 때는 worktree마다 --home을 따로 둔다")
    s.add_argument("--max-tasks", type=int, default=1, help="이 세션에서 보낼 작업 수 상한 (기본 1)")
    s.add_argument("--max-minutes", type=int, default=120, help="이 세션의 시간 상한 (기본 120분)")
    s.add_argument("--check-timeout-minutes", type=int, metavar="N",
                   help=f"로컬 검증 하나의 제한 시간 (기본 {DEFAULT_CHECK_TIMEOUT_MINUTES}분). --checks 목록의 검증은 "
                        "목록에 적힌 timeout과 비교해 짧은 쪽을 씀")
    s.add_argument("--checks", metavar="ALLOWLIST_JSON",
                   help="사람이 승인한 추가 검증 명령 목록(check-allowlist@1). 세션에 절대 경로로 기록하고 작업 선택·검증·재확인에 "
                        "씀. 승인 기록이 없거나 맞지 않는 검증이 있는 작업은 보내기 전에 blocked. 없으면 내장 unit-tests만 씀")
    s.add_argument("--note", default="", help="승인 메모")
    s.add_argument("--yes", action="store_true", help="확인 질문 없이 승인 (직접 실행할 때만)")

    sub.add_parser("run", help="중단된 루프를 이어서 실행")
    sts = sub.add_parser("status", help="현재 단계와 최근 기록")
    sts.add_argument("--portable", action="store_true", help="저장소 종류 안내 줄 생략")
    sts.add_argument("--json", action="store_true",
                     help="loop 상태(orca-orchestrator/loop-state@1; loop-state.json 또는 store.db)를 JSON 하나로 출력")
    ap = sub.add_parser("approve", help="승인 대기 작업을 승인하고 다음 작업으로")
    ap.add_argument("--note", default="")
    ap.add_argument("--models-checked", default="", metavar="TEXT",
                    help="교차 리뷰 세션에서 필수: 구현·리뷰 Worker의 실제 모델이 다름을 어떻게 확인했는지 "
                         "(HANDOFF의 모델 ID는 자기 보고)")
    ap.add_argument("--no-run", action="store_true", help="승인만 기록하고 루프는 이어서 돌리지 않음")
    retry = sub.add_parser("retry-checks", help="구현 완료 후 시간 초과된 로컬 검증만 다시 실행")
    retry.add_argument("--note", required=True, help="검증 프로세스와 자식 프로세스가 종료된 것을 확인한 근거")
    r = sub.add_parser("reset", help="blocked·reconcile 상태를 확인했다고 기록하고 대기 상태로")
    r.add_argument("--note", required=True, help="무엇을 확인했는지 (예: Orca에서 Worker 종료 확인)")
    st = sub.add_parser("stop", help="세션 종료")
    st.add_argument("--reason", default="")
    imp = sub.add_parser("import-store", help="상태 폴더와 세션의 JSON 기록을 SQLite store로 가져오기 (원본은 그대로 둠)")
    imp.add_argument("--store", metavar="PATH", help="store 파일 (기본: 상태 폴더/store.db)")
    exp = sub.add_parser("export-store", help="store에서 가져온 JSON 문서들을 다시 만들어 폴더에 쓰기")
    exp.add_argument("--out", required=True, metavar="DIR", help="쓸 폴더 (이미 있는 파일은 덮어쓰지 않음)")
    exp.add_argument("--store", metavar="PATH", help="store 파일 (기본: 상태 폴더/store.db)")
    for name in ("start", "run", "approve"):
        sub.choices[name].add_argument("--poll", type=float, default=15.0, help="HANDOFF 확인 간격 초 (기본 15)")
    return p


def make_loop(home: Path, poll: float = 15.0) -> Loop:
    runner = SubprocessRunner()
    adapter = OrcaCliAdapter(runner)

    def send(args):
        return runner.run((resolve_cli(None, adapter.environ), *args), timeout=WORKER_START_TIMEOUT_SECONDS)

    return Loop(home, adapter, send, poll_seconds=poll)


def finish(st) -> int:
    print(f"단계: {st.phase.value}" + (f" · {st.task}" if st.task else ""))
    if st.message:
        print(st.message)
    if st.phase is Phase.APPROVAL_PENDING:
        models = " --models-checked \"...\"" if st.session and st.session.providers else ""
        print(f"다음: 변경을 확인한 뒤 python -m orca_orchestrator.loop approve --note \"...\"{models}")
    elif st.phase is Phase.REVIEW_READY:
        print("다음: python -m orca_orchestrator.loop run 으로 독립 리뷰 진행")
        return EXIT_OK
    elif st.phase is Phase.RECONCILE and st.verification_retry:
        print('다음: 검증 프로세스 종료 확인 후 python -m orca_orchestrator.loop retry-checks --note "..."')
    elif st.phase in (Phase.BLOCKED, Phase.RECONCILE):
        print("다음: 원인을 확인한 뒤 python -m orca_orchestrator.loop reset --note \"...\" 후 run")
    return EXIT_OK if st.phase in (Phase.APPROVAL_PENDING, Phase.DONE) else EXIT_HUMAN


def visible_state(backend):
    st = backend.read()
    if cross_review.stale(st):
        if not st.candidate and st.last_approval:
            carryover.withdraw(st)
        st.phase, st.message = Phase.STALE, "검증·승인 대상이 변경됨 · 재검증과 재승인 필요"
    return st


def print_status_json(home: Path) -> int:
    """Prints the loop state as one loop-state@1 JSON document; the default state when no file exists yet."""

    print(json.dumps(state_document(visible_state(select_backend(home))), indent=2))
    return EXIT_OK


def print_status(home: Path, *, portable: bool = False) -> int:
    backend = select_backend(home)
    st = visible_state(backend)
    print(f"상태 폴더: {home}")
    where = backend.describe()  # None for loop-state.json: the output is as before M3-2
    if where and not portable:
        print(where)
    s = st.session
    if s:
        end = f" · 종료 {s.ended_at} ({s.end_reason})" if s.ended_at else ""
        print(f"세션 {s.session_id}: 승인 {s.approved_at} · 작업 {len(st.tasks_started)}/{s.max_tasks} · "
              f"{s.max_minutes}분{end}")
        print(f"  계획 {s.plan} · 결과 {s.results} · 저장소 {s.repo}")
        if s.checks:
            print(f"  검증 명령 목록 {s.checks}")
        if s.account_alias is not None:
            from ..store import open_store
            with open_store(home / "store.db", readonly=True) as store:
                print("  " + scheduler.describe(scheduler.states(store, s, datetime.now(timezone.utc), home)))
            if st.waiting_since:
                print(f"  대기 시작 {st.waiting_since} · 재시도 {st.retries}/{s.max_retries} · 최대 {s.max_wait_minutes}분")
    else:
        print("세션 없음")
    print(f"단계: {st.phase.value}" + (f" · {st.task} (시도 {st.round})" if st.task else ""))
    if st.dispatch_id:
        print(f"  Dispatch {st.dispatch_id} · 보낸 시각 {st.dispatched_at} · HANDOFF {st.handoff_file}")
    if st.message:
        print(f"  {st.message}")
    waiting = carryover.unapproved(st) if st.phase in (Phase.IDLE, Phase.STOPPED, Phase.DONE) else []
    if waiting:
        print("  승인하지 않은 작업: " + ", ".join(f"{r['task']} (세션 {r['session']})" for r in waiting))
    for e in st.events[-10:]:
        print(f"  {e['at']} [{e['kind']}] {e.get('task') or '-'}: {e['text'].splitlines()[0] if e['text'] else ''}")
    return EXIT_OK


def check_plan(plan: Path, results: Path, repo: Path) -> int:
    try:
        view = inspect(plan.resolve(), results.resolve(), repo.resolve())
    except VerificationSetupError as exc:
        message = exc.message
        if exc.issues:
            issue = exc.issues[0]
            message += f" ({issue.code.value}: {', '.join(issue.subject)})"
        print(" ".join(message.splitlines()), file=sys.stderr)
        return EXIT_REFUSED

    if view.all_verified:
        print("계획의 모든 작업이 검증됨")
        return EXIT_OK

    # Match Loop._pick, including failed tasks that flow.next skips.
    chosen = next((tp.task for tp in view.progress.tasks
                   if tp.state in (TaskState.READY, TaskState.RECHECK, TaskState.FAILED)), None)
    if chosen is None:
        print("보낼 수 있는 작업이 없음")
        for blocker in view.blockers:
            print(f"{blocker.task_id}: {blocker.reason}")
        return EXIT_HUMAN

    print(f"다음 작업: {chosen.task_id} · {chosen.title}")
    unsupported = [c.check_id for c in chosen.checks if c.check_id not in SUPPORTED_CHECKS]
    if unsupported:
        print(f"자동 실행할 수 없는 검증 조건: {', '.join(unsupported)}")
        return EXIT_HUMAN
    return EXIT_OK


def import_store(home: Path, store: Path | None) -> int:
    from ..store.errors import StoreError
    from ..store.importer import import_home

    try:
        result = import_home(home, store)
    except StoreError as exc:
        print(f"가져오지 않음: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    present = [f for f in result.files if f.present]
    if not result.created:
        print(f"이미 같은 내용을 가져왔음 · 바꾼 것 없음 ({result.store_path})")
        return EXIT_OK
    print(f"가져옴: {result.store_path}")
    for f in present:
        print(f"  {f.kind}: {f.path} (sha256 {f.sha256[:12]})")
    rows = ", ".join(f"{table} {n}" for table, n in result.counts.items() if table != "documents")
    if rows:
        print(f"  행: {rows}")
    print("원본 JSON 파일은 바꾸지 않았습니다.")
    return EXIT_OK


def export_store(home: Path, store: Path | None, out: Path) -> int:
    from ..store.errors import StoreError
    from ..store.exporter import export_store as export
    from ..store.importer import STORE_FILE

    try:
        written = export(store if store is not None else home / STORE_FILE, out)
    except StoreError as exc:
        print(f"내보내지 않음: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    print(f"내보냄: {out}")
    for f in written:
        print(f"  {f.kind}: {f.written} (원래 {f.source})")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "check-plan":
        return check_plan(Path(args.tasks), Path(args.results), Path(args.repo))
    home = Path(args.home) if args.home else default_home()
    try:
        if args.command == "usage":
            return usage.command(home, args, datetime.now(timezone.utc))
        if args.command == "allow":
            config = gate.allow_worktree(home, Path(args.path))
            if args.orca_version:
                config = gate.allow_orca_version(home, args.orca_version)
            print("허용 worktree: " + ", ".join(config.allowed_worktrees))
            print("허용 Orca 버전: " + ", ".join(gate.known_versions(config)))
            return EXIT_OK
        if args.command == "confirm-billing":
            if not (args.subscription_login and args.extra_usage_off and args.auto_recharge_off):
                print("세 항목(--subscription-login --extra-usage-off --auto-recharge-off)을 모두 직접 확인했을 때만 "
                      "기록합니다.", file=sys.stderr)
                return EXIT_REFUSED
            at = iso(datetime.now(timezone.utc))
            gate.record_confirmation(home, gate.BillingConfirmation(args.provider, True, True, True, at, args.note))
            print(f"{args.provider}: 구독 로그인·추가 사용량 꺼짐·자동 충전 꺼짐 확인 기록 ({at})")
            return EXIT_OK
        if args.command == "status":
            return print_status_json(home) if args.json else print_status(home, portable=args.portable)
        if args.command == "import-store":
            return import_store(home, Path(args.store) if args.store else None)
        if args.command == "export-store":
            return export_store(home, Path(args.store) if args.store else None, Path(args.out))
        loop = make_loop(home, getattr(args, "poll", 15.0))
        if args.command == "start":
            if args.max_tasks < 1 or args.max_minutes < 1:
                print("--max-tasks와 --max-minutes는 1 이상이어야 합니다.", file=sys.stderr)
                return EXIT_REFUSED
            repo = Path(args.repo).resolve()
            registry = None
            if args.checks:
                try:
                    registry = load_registry(Path(args.checks).resolve())
                except CheckConfigError as exc:
                    print(f"검증 명령 목록을 쓸 수 없어 시작하지 않습니다: {exc.message}", file=sys.stderr)
                    return EXIT_REFUSED
            account = args.account
            kind = select_backend(home).kind
            if kind == "store":
                if account is None:
                    account = "default"
            elif account is not None or args.providers:
                raise StateError("사용량 스케줄링에는 store.db가 필요합니다.")
            now = datetime.now(timezone.utc)
            session = Session(f"ls-{uuid.uuid4().hex[:8]}", iso(now), args.note, args.provider,
                              str(Path(args.tasks).resolve()), str(Path(args.results).resolve()), str(repo),
                              args.max_tasks, args.max_minutes,
                              account_alias=account, max_retries=args.max_retries, max_wait_minutes=args.max_wait_minutes,
                              providers=args.providers, check_timeout_minutes=args.check_timeout_minutes,
                              checks=str(registry.path) if registry is not None else None)
            scheduler.validate(session)
            preview = None
            if args.providers:
                from ..store import open_store
                with open_store(home / "store.db", readonly=True) as store:
                    statuses = scheduler.states(store, session, now, home)
                session.provider = scheduler.choose(statuses) or args.providers[0]
                print(scheduler.describe(statuses))
                problems = gate.worktree_problems(gate.read_config(home), repo, Path.cwd())
                if problems:
                    raise StateError(' · '.join(problems))
            if not args.providers or scheduler.choose(statuses):
                preview = gate.evaluate(home, session, repo=repo, cwd=Path.cwd(), adapter=loop.adapter, tasks_started=0,
                                        starting_new_task=True, now=now)
            if preview is not None and not preview.open:
                print("전송 조건이 충족되지 않아 시작하지 않습니다:", file=sys.stderr)
                for problem in preview.problems:
                    print(f"  - {problem}", file=sys.stderr)
                return EXIT_REFUSED
            print(f"감독 모드 세션: {repo}")
            print(f"  Provider {', '.join(scheduler.providers(session))} · 작업 최대 {args.max_tasks}개 · 최대 {args.max_minutes}분")
            print(f"  검증 하나의 제한 시간 {session.check_timeout_seconds() / 60:g}분")
            if session.providers:
                print("  검증 통과 후 다른 Provider에 리뷰를 전송합니다. 리뷰는 최대 2회입니다.")
            if registry is not None:
                print(f"  추가 검증 명령: {registry.path} · {', '.join(registry.checks)} "
                      "(사람이 승인한 항목만 실행 · 승인 없는 검증이 있는 작업은 보내기 전에 멈춤)")
            print("  금지: API 키 전환, 추가 크레딧, 병합·push·배포 (루프는 승인 지점에서 멈춤)")
            if not args.yes:
                answer = input("이 세션으로 실제 Worker에 작업을 보냅니다. 승인하려면 yes 입력: ")
                if answer.strip().lower() != "yes":
                    print("승인하지 않아 시작하지 않습니다.")
                    return EXIT_REFUSED
            loop.start(session, approved_on=kind)
            return finish(loop.run())
        if args.command == "run":
            return finish(loop.run())
        if args.command == "approve":
            st = loop.approve(args.note, args.models_checked)
            print("승인 기록함.")
            return finish(st) if args.no_run else finish(loop.run())
        if args.command == "retry-checks":
            return finish(loop.retry_checks(args.note))
        if args.command == "reset":
            return finish(loop.reset(args.note))
        if args.command == "stop":
            return finish(loop.stop(args.reason))
    except LoopRefused as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_REFUSED
    except (StateError, StoreError) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_REFUSED
    except KeyboardInterrupt:
        print("\n중단함. 상태는 저장돼 있으니 loop status로 확인하고 loop run으로 이어갑니다.")
        return EXIT_HUMAN
    return EXIT_REFUSED


if __name__ == "__main__":
    sys.exit(main())
