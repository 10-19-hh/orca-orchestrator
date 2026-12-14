"""Build a task-plan@1 draft from explicit inputs. No execution or approval."""

from __future__ import annotations

import argparse
import errno
import json
import os
import stat
import sys
import secrets
import unicodedata
from contextlib import ExitStack
from pathlib import Path

from .tasks import PLAN_SCHEMA, parse_plan, validate
from .tasks.paths import is_tool_file_name
from .tasks.verification import SUPPORTED_CHECKS
from .tui.render import issue_text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m orca_orchestrator.init_plan",
        description="한 가지 목표와 직접 지정한 작업으로 task-plan@1 초안을 검증하고 출력합니다. "
                    "검증 명령을 실행하거나 승인하지 않습니다.",
        allow_abbrev=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=r"""예시:
  python -m orca_orchestrator.init_plan --goal "계획 검증" --acceptance "순환 거부" --task T1 "순환 검사"
  두 번째 작업 추가: --task T2 "회귀 시험" --depends-on T2 T1
  저장: --repo . --output plan.json
  초안 검토·수정 후: python -m orca_orchestrator.flow --dry-run --repo . --tasks plan.json --results results.json

루프용 초안 (계획은 worktree 밖 폴더에 저장):
  저장: --repo C:\Users\lee\orca-loop --output plan.json --base main
  루프 시작: python -m orca_orchestrator.loop start --tasks C:\Users\lee\orca-loop\plan.json --results C:\Users\lee\orca-loop\results.json""",
    )
    parser.add_argument("--repo", default=".", metavar="DIR", help="대상 프로젝트 루트 (기본 현재 폴더)")
    parser.add_argument("--goal", required=True, help="프로젝트 목표 (요구사항 제목)")
    parser.add_argument("--acceptance", required=True, help="요구사항 수락 기준")
    parser.add_argument("--requirement-id", default="R-1", help="모든 작업에 연결할 요구사항 ID (기본 R-1)")
    parser.add_argument("--base", help="변경 검토 기준 Git 리비전 (선택, 존재 여부는 review에서 확인)")
    parser.add_argument("--task", nargs=2, action="append", required=True, metavar=("ID", "TITLE"),
                        help="작업 ID와 설명 (반복 가능)")
    parser.add_argument("--depends-on", nargs=2, action="append", default=[], metavar=("TASK", "PREREQUISITE"),
                        help="작업 ID와 선행 작업 ID (반복 가능)")
    parser.add_argument("--check", nargs=3, action="append", default=[], metavar=("TASK", "ID", "DESCRIPTION"),
                        help=f"작업별 검증 조건 (기본 unit-tests, 지원 ID: {', '.join(SUPPORTED_CHECKS)})")
    parser.add_argument("--path", nargs=2, action="append", default=[], metavar=("TASK", "PATH"),
                        help="작업별 변경 경로 (루트 기준 / 구분, 반복 가능)")
    parser.add_argument("--protected-path", nargs=2, action="append", default=[], metavar=("TASK", "PATH"),
                        help="작업별 보호 경로 (루트 기준 / 구분, 반복 가능)")
    parser.add_argument("--output", metavar="NAME.json",
                        help="프로젝트 루트에 새 계획 파일 생성 (파일명만, 덮어쓰기 불가). 생략하면 stdout")
    return parser


def draft(args: argparse.Namespace) -> dict:
    requirement = {"id": args.requirement_id, "title": args.goal, "acceptance": args.acceptance}
    tasks = [{"id": tid, "title": title, "requirements": [args.requirement_id], "checks": []}
             for tid, title in args.task]
    # Keep the original list (including duplicates) for the contract validator.
    by_id = {task["id"]: task for task in tasks}

    def target(tid: str) -> dict:
        if tid not in by_id:
            raise ValueError(f"정의되지 않은 작업 ID: {tid!r}")
        return by_id[tid]

    for field, pairs in (("depends_on", args.depends_on), ("paths", args.path),
                         ("protected_paths", args.protected_path)):
        for tid, value in pairs:
            target(tid).setdefault(field, []).append(value)
    for tid, check_id, description in args.check:
        target(tid)["checks"].append({"id": check_id, "description": description})
    for task in tasks:
        if not task["checks"]:
            check = SUPPORTED_CHECKS["unit-tests"]
            task["checks"].append({"id": check.check_id, "description": check.label})

    data = {"schema": PLAN_SCHEMA, "requirements": [requirement], "tasks": tasks}
    if args.base is not None:
        data["base"] = args.base
    plan = parse_plan(data)
    issues = validate(plan)
    if issues:
        raise ValueError("\n".join(issue_text(issue) for issue in issues))
    # The public format also allows descriptive checks. Only offer registered IDs here.
    for task in plan.tasks:
        for condition in task.checks:
            if condition.check_id not in SUPPORTED_CHECKS:
                raise ValueError(f"{task.task_id}: 지원하지 않는 검증 ID {condition.check_id!r}")
    return data


def _open_root(repo: Path, stack: ExitStack) -> tuple[Path, int | None]:
    # Inspect the OS-visible cwd chain before interpreting any "..".
    path = repo if repo.is_absolute() else Path.cwd() / repo
    if not path.is_absolute() or (os.name == "nt" and
            (len(path.drive) != 2 or (repo.anchor and not repo.is_absolute()))):
        raise ValueError("--repo: 로컬 프로젝트 폴더를 지정하세요.")
    root = Path(path.anchor)
    fd = None
    if os.name == "nt":
        import _winapi
    else:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(root, flags)
        stack.callback(os.close, fd)

    for component in path.parts[1:]:
        if component == "..":
            root = root.parent
        else:
            root /= component
        before = root.lstat()
        if not stat.S_ISDIR(before.st_mode) or getattr(before, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("--repo: 링크 대신 실제 프로젝트 폴더를 지정하세요.")
        if os.name == "nt":
            # FILE_LIST_DIRECTORY, share read/write but deny delete. Open the entry
            # itself and keep all ancestors pinned through cleanup.
            handle = _winapi.CreateFile(str(root), 1, 3, 0, _winapi.OPEN_EXISTING, 0x02200000, 0)
            stack.callback(_winapi.CloseHandle, handle)
            after = root.lstat()
            if after.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("--repo: 링크를 사용할 수 없습니다.")
        else:
            fd = os.open(component, flags, dir_fd=fd)
            stack.callback(os.close, fd)
            after = os.fstat(fd)
        if not before.st_ino or not os.path.samestat(before, after):
            raise ValueError("--repo: 프로젝트 폴더가 변경되었습니다.")
    if root == Path(path.anchor):
        raise ValueError("--repo: 파일시스템 루트에는 저장할 수 없습니다.")
    return root, fd


def _is_reserved(name: str) -> bool:
    """Windows reserved file name check without PurePath.is_reserved (deprecated in 3.13)."""

    isreserved = getattr(os.path, "isreserved", None)  # Windows, Python 3.13+
    if isreserved is not None:
        return isreserved(name)
    if sys.version_info >= (3, 13):
        return False  # not Windows: PurePosixPath.is_reserved() was always False
    return Path(name).is_reserved()


def write_new(repo: Path, name: str, text: str) -> None:
    lower = name.casefold()
    if (Path(name).name != name or any(c in name for c in '/\\:<>"|?*') or _is_reserved(name)
            or any(unicodedata.category(c).startswith("C") or (c.isspace() and c != " ") for c in name)
            or any(not part or part.strip() != part for part in name.split("."))
            or Path(lower).suffix != ".json" or is_tool_file_name(lower)
            or lower == "results.json" or lower.endswith(".results.json")):
        raise ValueError("--output: 실행 기록과 구분되는 새 .json 파일명을 지정하세요.")
    with ExitStack() as stack:
        root, directory = _open_root(repo, stack)
        base = root if directory is None else Path(".")
        tmp = base / (".plan-" + secrets.token_hex(16) + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                     0o600, dir_fd=directory)
        published = False
        failure = None
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            if directory is None:
                os.link(tmp, base / name)
            else:
                if not os.path.samestat(os.fstat(directory), root.lstat()):
                    raise OSError("directory moved")
                os.link(tmp, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            published = True
        except (OSError, UnicodeError) as exc:
            failure = exc
            raise
        finally:
            try:
                os.unlink(tmp, dir_fd=directory)
            except OSError:
                if published:
                    state = "새 계획 파일을 게시했습니다. 다시 게시할 필요가 없습니다"
                elif isinstance(failure, FileExistsError):
                    state = "기존 파일을 보존하고 새 계획 게시를 거부했습니다"
                else:
                    state = "저장 오류로 새 계획 파일을 게시하지 못했습니다"
                    if isinstance(failure, OSError) and failure.errno == errno.ENOTSUP:
                        state = "지원되지 않는 파일 작업으로 새 계획 파일을 게시하지 못했습니다"
                raise ValueError(f"--output: {state}. 임시 파일 정리에 실패했습니다.") from None


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if not args.repo or not Path(args.repo).is_dir():
            raise ValueError("--repo: 기존 프로젝트 폴더를 지정하세요.")
        text = json.dumps(draft(args), indent=2, ensure_ascii=False) + "\n"
        if args.output is None:
            sys.stdout.write(text)
        else:
            write_new(Path(args.repo), args.output, text)
    except RecursionError:
        parser.error("의존성 깊이가 검증기의 처리 한도를 넘었습니다.")
    except FileExistsError:
        parser.error(f"--output: 이미 존재하는 파일입니다: {args.output}")
    except (OSError, UnicodeError):
        parser.error("프로젝트 접근 또는 계획 파일 저장에 실패했습니다. stdout 출력을 사용할 수 있습니다.")
    except ValueError as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
