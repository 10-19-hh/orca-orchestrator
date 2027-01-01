"""Run the bundled two-task review in a temporary Git repository. Python 3.11+."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def prepare(repo: Path) -> None:
    """Copy only the files in the example, never an existing .git or local results."""
    example = ROOT / "examples" / "review_project"
    for name in (".gitignore", "plan.json", "docs/spec.md", "src/calc/__init__.py",
                 "src/calc/ops.py", "tests/test_ops.py"):
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(example / name, target)
    for args in (["init", "-q"], ["add", ".gitignore", "plan.json", "docs/spec.md"],
                 ["-c", "user.name=Demo", "-c", "user.email=demo@example.invalid",
                  "commit", "-qm", "Example baseline"], ["tag", "base"]):
        subprocess.run(["git", *args], cwd=repo, check=True)


def demonstrate(repo: Path, ko: bool) -> None:
    sys.path.insert(0, str(ROOT / "src"))
    from orca_orchestrator.tasks.flow import StopKind, run_flow
    from orca_orchestrator.tasks.progress import CheckState, StaleReason
    from orca_orchestrator.tasks.review import ApprovalState, load_review

    plan = repo / "plan.json"
    results = repo / "results.json"

    def check(step: str, *, edited: bool = False) -> None:
        if not edited:
            report = run_flow(plan, results, repo=repo)
            if report.stop.kind is not StopKind.DONE or len(report.runs) != 2:
                raise RuntimeError(f"{report.stop.kind.value} · {report.stop.message}")
        review = load_review(plan, results, repo)
        checks = [c for t in review.progress.tasks for c in t.checks]
        if (len(checks) != 2 or review.state != ApprovalState.NONE
                or review.approvable != (not edited)
                or review.current_results != ((0 if edited else 2), 2)):
            raise RuntimeError(f"Unexpected review result: {review.current_results}, {review.blockers}")
        if not edited and not all(c.state == CheckState.PASSED for c in checks):
            raise RuntimeError("Expected both checks to pass")
        if edited and not all(c.state == CheckState.STALE and c.stale_reason == StaleReason.CODE_CHANGED
                              for c in checks):
            raise RuntimeError("Expected both results to be stale after the edit")
        current, total = review.current_results
        if ko:
            status = "검토 가능" if review.approvable else "승인 차단"
            print(f"{step}    유효한 결과 {current}/{total}    {status}", flush=True)
        else:
            status = "Ready for review" if review.approvable else "Approval blocked"
            print(f"{step:<29} {current}/{total} current    {status}", flush=True)

    check("1  두 작업 검증" if ko else "1  Verify both tasks")
    with (repo / "src/calc/ops.py").open("a", encoding="utf-8") as source:
        source.write("\n# Edited after verification.\n")
    check("2  ops.py 수정 " if ko else "2  Edit ops.py", edited=True)
    check("3  다시 검증   " if ko else "3  Run checks again")
    print("승인 여부는 사람이 결정합니다." if ko else "Approval is still up to you.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ko", action="store_true", help="한국어로 진행 상황 표시")
    args = parser.parse_args()
    if not shutil.which("git"):
        parser.error("Git is required. Install Git and try again.")
    # This standalone process must never operate on an inherited repository or index.
    for key in list(os.environ):
        if key.startswith("GIT_"):
            del os.environ[key]
    os.environ.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    try:
        with tempfile.TemporaryDirectory(prefix="orca-review-") as folder:
            repo = Path(folder).resolve()
            prepare(repo)
            demonstrate(repo, args.ko)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Demo stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
