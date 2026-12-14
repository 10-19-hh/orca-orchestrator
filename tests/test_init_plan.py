from __future__ import annotations

import errno
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import orca_orchestrator
from orca_orchestrator import flow, init_plan, review
from orca_orchestrator.tasks import PLAN_SCHEMA, BoardState, FileTaskSource, parse_plan, validate
from orca_orchestrator.tasks.flow import inspect
from orca_orchestrator.tasks.progress import TaskState
from orca_orchestrator.tasks.paths import run_lock_path, tool_files


MINIMAL = ["--goal", "계획 검증", "--acceptance", "순환 거부", "--task", "T1", "순환 검사"]
CHAIN = [*MINIMAL, "--task", "T2", "회귀 시험", "--depends-on", "T2", "T1"]


def invoke(main, argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = main(argv)
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class InitPlanTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.plan = self.root / "plan.json"
        self.results = self.root / "results.json"

    def generate(self, argv, name=None):
        output = [] if name is None else ["--output", name]
        return invoke(init_plan.main, ["--repo", str(self.root), *argv, *output])

    def files(self):
        return {p.name: p.read_bytes() for p in self.root.iterdir()}

    def test_minimal_stdout(self):
        code, out, err = self.generate(MINIMAL)
        self.assertEqual((code, err, self.files()), (0, "", {}))
        data = json.loads(out)
        self.assertEqual(data["schema"], PLAN_SCHEMA)
        self.assertEqual(set(data), {"schema", "requirements", "tasks"})
        plan = parse_plan(data)
        self.assertEqual(validate(plan), ())
        self.assertEqual(plan.requirements[0].title, "계획 검증")
        self.assertEqual(plan.requirements[0].acceptance, "순환 거부")
        task, = plan.tasks
        self.assertEqual(task.requirement_ids, ("R-1",))
        self.assertEqual(task.checks[0].check_id, "unit-tests")
        self.assertIsNone(task.checks[0].command)

    def test_task_order_dependencies_and_scope(self):
        args = [*CHAIN, "--base", "HEAD", "--requirement-id", "FR-01",
                "--path", "T1", "src/", "--protected-path", "T2", "docs/PRD.md",
                "--check", "T2", "unit-tests", "순환 회귀 통과"]
        code, out, err = self.generate(args)
        self.assertEqual((code, err), (0, ""))
        plan = parse_plan(json.loads(out))
        self.assertEqual(validate(plan), ())
        self.assertEqual(plan.base, "HEAD")
        first, second = plan.tasks
        self.assertEqual((first.task_id, second.task_id), ("T1", "T2"))
        self.assertEqual(first.paths, ("src/",))
        self.assertEqual(second.protected_paths, ("docs/PRD.md",))
        self.assertEqual(second.dependencies, ("T1",))
        self.assertEqual(second.requirement_ids, ("FR-01",))
        self.assertEqual(second.checks[0].description, "순환 회귀 통과")

    def test_invalid_input_never_publishes(self):
        for args, message in [
            (MINIMAL[:-3], "--task"),
            (MINIMAL[2:], "--goal"),
            ([*MINIMAL[:2], *MINIMAL[4:]], "--acceptance"),
            ([*MINIMAL[:-1], " "], "tasks[0].title"),
            ([*MINIMAL, "--task", "T1", "duplicate"], "중복 작업 ID"),
            ([*MINIMAL, "--depends-on", "T1", "missing"], "선행 작업 missing"),
            ([*MINIMAL, "--depends-on", "missing", "T1"], "missing"),
            ([*CHAIN, "--depends-on", "T1", "T2"], "순환 의존성"),
            ([*MINIMAL, "--check", "missing", "unit-tests", "d"], "missing"),
            ([*MINIMAL, "--check", "T1", "unregistered", "d"], "unregistered"),
            ([*MINIMAL, "--check", "T1", "unit-tests", ""], "checks[0].description"),
            ([*MINIMAL, *(["--check", "T1", "unit-tests", "d"] * 2)], "중복 검증 조건"),
            ([*MINIMAL, "--base", "--invalid"], "--base"),
            ([*MINIMAL, "--base", "bad ref"], "base"),
            ([*MINIMAL, "--path", "T1", "../src"], "paths[0]"),
            ([*MINIMAL, "--command", "untrusted"], "--command"),
            ([*MINIMAL, "--repo", str(self.root / "absent")], "--repo"),
        ]:
            with self.subTest(args=args):
                code, out, err = self.generate(args, "plan.json")
                self.assertEqual((code, out, self.files()), (2, "", {}))
                self.assertIn(message, err)

    def test_preserve_plan_aliases_and_execution_records(self):
        for path in (*tool_files(self.plan, self.results), run_lock_path(self.results, "T1")):
            path.write_bytes(b"old " + path.name.encode())
        (self.root / "alias.json").hardlink_to(self.results)
        before = self.files()
        for name in [*before, "./plan.json", "../plan.json", str(self.plan), "results.json:stream.json"]:
            with self.subTest(name=name):
                self.assertEqual(self.generate(MINIMAL, name)[:2], (2, ""))
                self.assertEqual(self.files(), before)
        self.assertEqual(self.generate([*MINIMAL, "--depends-on", "T1", "T1"], "plan.json")[0], 2)
        self.assertEqual(self.files(), before)
        self.assertEqual(self.generate(MINIMAL, "draft.json"), (0, "", ""))
        after = self.files()
        self.assertEqual(validate(parse_plan(json.loads(after.pop("draft.json")))), ())
        self.assertEqual(after, before)

    def test_reserved_record_names_even_when_absent(self):
        for name in ("results.json", "r.HANDOFF.json", "r.flow.json", "r.approval.json", "r.json.lock"):
            with self.subTest(name=name):
                self.assertEqual(self.generate(MINIMAL, name)[:2], (2, ""))
        self.assertEqual(self.files(), {})

    def test_linked_project_directory(self):
        real = self.root / "real"
        child = real / "child"
        child.mkdir(parents=True)
        alias = self.root / "alias"
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(real), str(alias))
        else:
            alias.symlink_to(real, target_is_directory=True)
        for repo in (alias, alias / "child"):
            with self.subTest(repo=repo):
                code, out, err = invoke(init_plan.main, ["--repo", str(repo), *MINIMAL, "--output", "plan.json"])
                self.assertEqual((code, out), (2, ""))
                self.assertIn("--repo", err)
                self.assertFalse((repo / "plan.json").exists())

    def test_symlink_including_dangling_destination(self):
        try:
            self.plan.symlink_to(self.results)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows symlink creation privilege unavailable")
            raise
        self.assertEqual(self.generate(MINIMAL, "plan.json")[0], 2)
        self.assertFalse(self.results.exists())
        self.results.write_bytes(b"old")
        self.assertEqual(self.generate(MINIMAL, "plan.json")[0], 2)
        self.assertTrue(self.plan.is_symlink())
        self.assertEqual(self.results.read_bytes(), b"old")

    def test_write_or_publish_failure_leaves_no_partial_file(self):
        self.results.write_bytes(b"old")
        for operation in ("fsync", "link"):
            with self.subTest(operation=operation), patch.object(os, operation, side_effect=OSError("failed")):
                self.assertEqual(self.generate(MINIMAL, "plan.json")[:2], (2, ""))
                self.assertEqual(self.files(), {"results.json": b"old"})

    def test_racing_creator_wins(self):
        link = os.link

        def race(src, dst, **options):
            self.assertEqual(validate(parse_plan(json.loads((self.root / src).read_bytes()))), ())
            self.plan.write_bytes(b"winner")
            link(src, dst, **options)

        with patch.object(os, "link", side_effect=race):
            self.assertEqual(self.generate(MINIMAL, "plan.json")[:2], (2, ""))
        self.assertEqual(self.files(), {"plan.json": b"winner"})

    def test_bad_names_and_cleanup_diagnostics(self):
        for name in ("plan\n.json", "plan\t.json", " plan.json", "plan .json", "a..json"):
            code, _, err = self.generate(MINIMAL, name)
            self.assertEqual(code, 2)
            self.assertNotIn(str(self.root), err)
        self.assertEqual(self.files(), {})

    def cleanup_error(self, expected):
        with patch.object(os, "unlink", side_effect=OSError("private-path")):
            code, out, err = self.generate(MINIMAL, "plan.json")
        self.assertEqual((code, out), (2, ""))
        self.assertTrue(err.rstrip().endswith(f"--output: {expected}. 임시 파일 정리에 실패했습니다."), err)
        for forbidden in ("??", "\ufffd", "private-path", ".plan-", str(self.root)):
            self.assertNotIn(forbidden, err)

    def test_cleanup_after_publication(self):
        self.cleanup_error("새 계획 파일을 게시했습니다. 다시 게시할 필요가 없습니다")
        self.assertEqual(validate(parse_plan(json.loads(self.plan.read_bytes()))), ())

    def test_cleanup_after_collision(self):
        self.plan.write_bytes(b"existing")
        self.cleanup_error("기존 파일을 보존하고 새 계획 게시를 거부했습니다")
        self.assertEqual(self.plan.read_bytes(), b"existing")

    def test_cleanup_after_unsupported_operation(self):
        with patch.object(os, "link", side_effect=OSError(errno.ENOTSUP, "private-path")):
            self.cleanup_error("지원되지 않는 파일 작업으로 새 계획 파일을 게시하지 못했습니다")
        self.assertFalse(self.plan.exists())

    @unittest.skipUnless(os.name == "nt", "Windows directory sharing")
    def test_directory_handles_protect_root_and_parent(self):
        parent = self.root / "parent"
        root = parent / "child"
        root.mkdir(parents=True)
        with init_plan.ExitStack() as stack:
            init_plan._open_root(root, stack)
            for folder in (root, parent):
                with self.assertRaises(PermissionError):
                    folder.rename(folder.with_name("moved"))
        root.rename(parent / "released")

    @unittest.skipUnless(os.name == "nt", "Windows visible junction ancestry")
    def test_relative_repository_checks_cwd_ancestors(self):
        import _winapi
        child = self.root / "real" / "child"
        (child / "grand").mkdir(parents=True)
        alias = self.root / "alias"
        _winapi.CreateJunction(str(child.parent), str(alias))
        old = Path.cwd()
        try:
            os.chdir(alias / "child")
            for args in ([], ["--repo", "."], ["--repo", "grand"], ["--repo", ".."]):
                code, out, _ = invoke(init_plan.main, [*args, *MINIMAL, "--output", "plan.json"])
                self.assertEqual((code, out), (2, ""))
            self.assertFalse(list((self.root / "real").rglob("*.json")))
        finally:
            os.chdir(old)

    def test_read_only_consumers(self):
        self.assertEqual(self.generate(CHAIN, "plan.json"), (0, "", ""))
        before = self.files()
        board = FileTaskSource(self.plan).load()
        self.assertEqual(board.state, BoardState.OK)
        self.assertEqual(board.view.next.task_id, "T1")
        args = ["--repo", str(self.root), "--tasks", str(self.plan), "--results", str(self.results)]
        code, out, err = invoke(flow.main, [*args, "--dry-run"])
        self.assertEqual((code, err), (0, ""))
        self.assertIn("다음 작업: T1", out)
        self.assertIn("T2", out)
        code, out, err = invoke(review.main, args)
        self.assertEqual((code, err), (review.EXIT_BLOCKED, ""))
        self.assertIn("T1", out)
        self.assertIn("최종 승인", out)
        self.assertEqual(self.files(), before)

    def test_no_process_or_command_execution(self):
        with patch("subprocess.Popen") as popen, patch("os.system") as system:
            code, out, err = self.generate([*MINIMAL, "--check", "T1", "unit-tests", "echo untrusted"])
            self.assertEqual((code, err), (0, ""))
            self.assertNotIn("command", json.loads(out)["tasks"][0]["checks"][0])
            self.assertEqual(self.generate(MINIMAL, "plan.json"), (0, "", ""))
            self.assertEqual(self.generate([*MINIMAL, "--command", "echo untrusted"])[0], 2)
            popen.assert_not_called()
            system.assert_not_called()

    def test_edited_command_stays_inert_during_dry_run(self):
        data = json.loads(self.generate(MINIMAL)[1])
        data["tasks"][0]["checks"][0]["command"] = "echo untrusted"
        self.plan.write_text(json.dumps(data), encoding="utf-8")
        before = self.files()
        args = ["--repo", str(self.root), "--tasks", str(self.plan), "--results", str(self.results)]
        with patch("subprocess.Popen") as popen, patch("os.system") as system:
            self.assertEqual(invoke(flow.main, [*args, "--dry-run"])[0], 0)
            popen.assert_not_called()
            system.assert_not_called()
        self.assertEqual(self.files(), before)

    def test_help_example_runs(self):
        code, out, err = invoke(init_plan.main, ["--help"])
        self.assertEqual((code, err), (0, ""))
        example = next(line.strip() for line in out.splitlines() if line.strip().startswith("python -m "))
        code, draft, err = self.generate(shlex.split(example)[3:])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(validate(parse_plan(json.loads(draft))), ())


class LoopInputTest(unittest.TestCase):
    """A draft written by the real CLI outside the worktree is what the loop reads (M2-1)."""

    SRC = Path(orca_orchestrator.__file__).resolve().parents[1]
    REPO = SRC.parent

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.assertFalse(self.folder.is_relative_to(self.REPO))
        self.plan = self.folder / "plan.json"
        self.results = self.folder / "results.json"

    def cli(self, argv):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        env.update(PYTHONPATH=str(self.SRC), PYTHONIOENCODING="utf-8")
        run = subprocess.run(
            [sys.executable, "-m", "orca_orchestrator.init_plan", "--repo", str(self.folder),
             "--output", "plan.json", *argv],
            cwd=self.folder, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual((run.returncode, run.stdout, run.stderr), (0, "", ""))
        self.assertEqual(json.loads(self.plan.read_bytes())["schema"], PLAN_SCHEMA)

    def loop_view(self):
        view = inspect(self.plan, self.results, self.REPO)
        self.assertFalse(self.results.exists())
        self.assertEqual([p.name for p in self.folder.iterdir()], ["plan.json"])
        return view

    def test_single_task_draft_is_ready(self):
        self.cli([*MINIMAL, "--base", "main"])
        view = self.loop_view()
        first, = view.progress.tasks
        self.assertEqual((first.task.task_id, first.state), ("T1", TaskState.READY))
        self.assertEqual(view.next.task_id, "T1")
        self.assertEqual(view.next.check_ids, ("unit-tests",))
        self.assertFalse(view.all_verified)

    def test_dependent_task_is_not_ready(self):
        self.cli(CHAIN)
        view = self.loop_view()
        first, second = view.progress.tasks
        self.assertEqual((first.task.task_id, first.state), ("T1", TaskState.READY))
        self.assertEqual(second.task.task_id, "T2")
        self.assertNotEqual(second.state, TaskState.READY)
        self.assertEqual(second.state, TaskState.WAITING)
        self.assertEqual(view.next.task_id, "T1")
