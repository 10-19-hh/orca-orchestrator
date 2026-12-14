"""Read-only loop selection, including differences from flow.next."""

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

from orca_orchestrator.loop import __main__ as cli
from orca_orchestrator.tasks.flow import Blocker
from orca_orchestrator.tasks.progress import TaskState
from test_verify import FAIL_STDERR, OK_STDERR, FakeVerifyRunner, Workspace, plan_doc


class CheckPlanTest(unittest.TestCase):
    def check(self, ws, expected, *, default_repo=False):
        def snapshot():
            return {p: (p.read_bytes(), p.stat().st_mtime_ns) if p.is_file() else None
                    for p in ws.root.rglob("*")}

        before = snapshot()
        args = ["--home", str(ws.root / "home"), "check-plan",
                "--tasks", str(ws.plan), "--results", str(ws.results)]
        if not default_repo:
            args.extend(["--repo", str(ws.root)])
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), patch.object(cli, "make_loop") as loop, \
                patch.object(cli.gate, "evaluate") as gate:
            code = cli.main(args)
        loop.assert_not_called()
        gate.assert_not_called()
        self.assertEqual(snapshot(), before)
        self.assertEqual(code, expected, (out.getvalue(), err.getvalue()))
        if expected == 2:
            self.assertEqual(out.getvalue(), "")
            self.assertEqual(len(err.getvalue().splitlines()), 1)
            return err.getvalue()
        self.assertEqual(err.getvalue(), "")
        return out.getvalue()

    def test_ready_skips_waiting_successor_and_creates_nothing(self):
        plan = plan_doc()
        plan["tasks"][0]["title"] = "First task"
        plan["tasks"].reverse()
        out = self.check(Workspace(self, plan), 0, default_repo=True)
        self.assertIn("T-1", out)
        self.assertIn("First task", out)
        self.assertNotIn("T-2", out)

    def test_failed_prerequisite_is_selected_for_retry(self):
        ws = Workspace(self)
        ws.run(FakeVerifyRunner((1, FAIL_STDERR)))
        self.assertIn("T-1", self.check(ws, 0))

    def test_unsupported_successor(self):
        ws = Workspace(self)
        ws.run(FakeVerifyRunner((0, OK_STDERR)))
        out = self.check(ws, 1)
        self.assertIn("T-2", out)
        self.assertIn("screen-tests", out)

    def test_all_verified(self):
        plan = plan_doc()
        plan["tasks"].pop()
        plan["requirements"].pop()
        ws = Workspace(self, plan)
        ws.run(FakeVerifyRunner((0, OK_STDERR)))
        self.assertIn("모든 작업이 검증됨", self.check(ws, 0))

    def test_waiting_only_view_lists_each_reason(self):
        with patch.object(cli, "inspect") as inspect:
            view = inspect.return_value
            view.all_verified = False
            view.progress.tasks = [SimpleNamespace(state=TaskState.WAITING)] * 2
            view.blockers = [Blocker("T-2", "waiting for T-1"), Blocker("T-3", "waiting for T-2")]
            out = self.check(Workspace(self), 1)
        self.assertIn("T-2: waiting for T-1", out)
        self.assertIn("T-3: waiting for T-2", out)

    def test_missing_plan(self):
        ws = Workspace(self)
        ws.plan.unlink()
        self.assertIn(ws.plan.name, self.check(ws, 2))

    def test_invalid_plan(self):
        ws = Workspace(self)
        for text in ("{", "{}"):
            with self.subTest(text=text):
                ws.plan.write_text(text, encoding="utf-8")
                self.assertIn("형식 오류", self.check(ws, 2))
