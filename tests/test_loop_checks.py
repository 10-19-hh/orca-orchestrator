"""M2-2-1: the supervised loop runs the D6 allowlist checks of ``loop start --checks``.

Same scripted Orca and Worker as ``test_loop``; the built-in ``unit-tests`` uses
the fake test runner and the allowlist check runs for real (a ``{python}``
script in the temporary repository, through ``ProcessTreeRunner``). Approvals are
written with ``record_approval`` as the ``checks --approve`` command does after
the person types the code; the loop itself only reads them.
"""

from __future__ import annotations

import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from orca_orchestrator.loop import __main__ as loop_cli
from orca_orchestrator.loop.state import Phase, read_state
from orca_orchestrator.tasks.checks import ALLOWLIST_SCHEMA, approval_record_path, load_registry, record_approval
from orca_orchestrator.tasks.handoff import read_attempts

from unittest import mock

from support import prefer_direct_git, temp_dir
from test_loop import Env, LoopEnv, git, plan_doc

# exits 0 once the Worker has committed at least NEED change files (the scripted Worker adds one per round)
CHECK_SCRIPT = ("import pathlib, sys\n"
                "need = int((pathlib.Path(__file__).parent / 'need.txt').read_text())\n"
                "sys.exit(0 if len(list(pathlib.Path('src').glob('change*.py'))) >= need else 1)\n")


def lint_entry(**extra) -> dict:
    entry = {"id": "lint", "label": "변경 파일 확인", "role": "local", "kind": "lint", "parser": "exit_code",
             "argv": ["{python}", "tools/check.py"], "timeout": 60}
    entry.update(extra)
    return entry


class ChecksLoopEnv(LoopEnv):
    """test_loop.Env with T-1 checked by unit-tests and the allowlist check ``lint``."""

    def __init__(self, root: Path, *, task_checks=("unit-tests", "lint"), need=1, entries=None, approve=True, **kw):
        super().__init__(root, **kw)
        (self.repo / "tools").mkdir()
        (self.repo / "tools" / "check.py").write_text(CHECK_SCRIPT, encoding="utf-8")
        (self.repo / "tools" / "need.txt").write_text(str(need), encoding="utf-8")
        git(self.repo, "add", "tools")
        git(self.repo, "commit", "-qm", "check script")
        self.base = git(self.repo, "rev-parse", "HEAD")
        doc = plan_doc(self.base)
        builtin = doc["tasks"][0]["checks"][0]
        doc["tasks"][0]["checks"] = [builtin if cid == "unit-tests" else {"id": cid, "description": f"{cid} 통과"}
                                     for cid in task_checks]
        self.plan.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        self.allow = self.plan.parent / "checks.json"
        self.set_allowlist(*(entries or (lint_entry(),)))
        if approve:
            self.approve()

    def set_allowlist(self, *entries) -> None:
        self.allow.write_text(json.dumps({"schema": ALLOWLIST_SCHEMA, "checks": list(entries)}, ensure_ascii=False),
                              encoding="utf-8")

    def approve(self, *ids):
        registry = load_registry(self.allow)
        return record_approval(registry, ids or tuple(registry.checks), lambda spec, exe, code: True)

    def session(self, **kw):
        kw.setdefault("checks", str(self.allow.resolve()))
        return super().session(**kw)

    @property
    def approval(self) -> Path:
        return approval_record_path(self.allow)

    def stored(self):
        return json.loads(self.results.read_text(encoding="utf-8"))["results"] if self.results.exists() else []


def ChecksEnv(test, *, task_checks=("unit-tests", "lint"), need=1, entries=None, approve=True, **kw) -> ChecksLoopEnv:
    prefer_direct_git(test)
    root = temp_dir(test, prefix="orca-checks-")
    return ChecksLoopEnv(root, task_checks=task_checks, need=need, entries=entries, approve=approve, **kw)


class ApprovedAllowlistTest(unittest.TestCase):
    def test_approved_check_passes_to_approval_pending(self):
        env = ChecksEnv(self, behaviours=[{}])
        approval_before = env.approval.read_bytes()
        st = env.start()
        self.assertEqual((st.phase, st.task, st.round), (Phase.APPROVAL_PENDING, "T-1", 1), st.message)
        self.assertEqual(len(env.worker.specs), 1)
        self.assertIn("lint: lint 통과 (오케스트레이터가 실행: python tools/check.py)", env.worker.specs[0])
        self.assertEqual({(r["check"], r["outcome"]) for r in env.stored()},
                         {("unit-tests", "passed"), ("lint", "passed")})
        self.assertEqual(env.approval.read_bytes(), approval_before)  # the loop never writes approvals
        # the person's approve reads the same allowlist: the task is verified against the current code
        loop = env.loop()
        self.assertEqual(loop.approve("ok").approved, ["T-1"])

    def test_session_records_the_allowlist_path(self):
        env = ChecksEnv(self, behaviours=[{}])
        env.start()
        raw = json.loads((env.home / "loop-state.json").read_text(encoding="utf-8"))
        self.assertEqual(raw["schema"], "orca-orchestrator/loop-state@1")
        self.assertEqual(raw["session"]["checks"], str(env.allow.resolve()))
        self.assertTrue(Path(raw["session"]["checks"]).is_absolute())
        self.assertEqual(read_state(env.home).session.checks, str(env.allow.resolve()))

    def test_remediation_runs_the_allowlist_check_again(self):
        env = ChecksEnv(self, behaviours=[{}, {}], need=2)  # round 1 fails lint, round 2 passes
        st = env.start()
        self.assertEqual((st.phase, st.round), (Phase.APPROVAL_PENDING, 2), st.message)
        self.assertIn("lint 실패", env.worker.specs[1])

    def test_allowlist_changed_before_remediation_blocks_the_second_send(self):
        env = ChecksEnv(self, behaviours=[{}, {}], need=2)
        real = env.checks

        def verify_then_edit(*args, **kw):
            run = real(*args, **kw)
            if args[3] == "lint":
                env.set_allowlist(lint_entry(label="바뀐 정의"))
            return run

        st = env.loop(verify_fn=verify_then_edit)
        st.start(env.session())
        state = st.run(max_steps=1000)
        self.assertEqual(state.phase, Phase.BLOCKED)
        self.assertIn("Worker에 보내기 전에 멈춤", state.message)
        self.assertIn("정의가 바뀜", state.message)
        self.assertEqual(len(env.worker.specs), 1)


class RefusedBeforeSendingTest(unittest.TestCase):
    def assert_blocked_without_sending(self, env, *texts):
        approval_before = env.approval.read_bytes() if env.approval.exists() else None
        st = env.start()
        self.assertEqual(st.phase, Phase.BLOCKED)
        for text in texts:
            self.assertIn(text, st.message)
        self.assertEqual(env.worker.specs, [])  # nothing sent
        self.assertEqual(env.checks.calls, [])
        attempts, _ = read_attempts(env.results)
        self.assertEqual(attempts, ())  # no worker-start, not even its intent
        self.assertEqual(env.approval.read_bytes() if env.approval.exists() else None, approval_before)
        self.assertEqual(env.notes[-1][0], "blocked")  # stopped while picking: no task taken yet
        return st

    def test_unapproved_allowlist_check(self):
        env = ChecksEnv(self, approve=False, behaviours=[{}])
        st = self.assert_blocked_without_sending(env, "T-1: Worker에 보내기 전에 멈춤", "lint", "사용자 승인 없음",
                                                 "--approve")
        self.assertFalse(env.approval.exists())
        self.assertEqual(st.tasks_started, [])

    def test_definition_changed_after_approval(self):
        env = ChecksEnv(self, behaviours=[{}])
        env.set_allowlist(lint_entry(timeout=30))
        self.assert_blocked_without_sending(env, "T-1: Worker에 보내기 전에 멈춤", "lint", "정의가 바뀜")

    def test_executable_changed_after_approval(self):
        env = ChecksEnv(self, behaviours=[{}])
        doc = json.loads(env.approval.read_text(encoding="utf-8"))
        doc["approvals"][0]["executable"] = "0" * 64  # as if the interpreter file changed since
        env.approval.write_text(json.dumps(doc), encoding="utf-8")
        self.assert_blocked_without_sending(env, "T-1: Worker에 보내기 전에 멈춤", "lint", "실행 파일 내용이 바뀜")

    def test_check_neither_builtin_nor_listed(self):
        env = ChecksEnv(self, task_checks=("unit-tests", "lint", "typecheck"), behaviours=[{}])
        self.assert_blocked_without_sending(env, "T-1: Worker에 보내기 전에 멈춤", "자동 실행할 수 없는 검증 조건 typecheck")

    def test_unusable_allowlist_blocks(self):
        env = ChecksEnv(self, behaviours=[{}])
        env.allow.write_text("{", encoding="utf-8")
        self.assert_blocked_without_sending(env, "검증 명령 목록을 쓸 수 없음")

    def test_reset_after_approval_lets_the_task_go(self):
        env = ChecksEnv(self, approve=False, behaviours=[{}])
        self.assertEqual(env.start().phase, Phase.BLOCKED)
        env.approve()  # the person, outside the loop
        loop = env.loop()
        loop.reset("checks --approve lint 확인")
        st = loop.run(max_steps=1000)
        self.assertEqual(st.phase, Phase.APPROVAL_PENDING, st.message)
        self.assertEqual(len(env.worker.specs), 1)


class WithoutChecksTest(unittest.TestCase):
    def test_session_without_checks_is_stored_and_runs_as_before(self):
        env = Env(self, behaviours=[{}])
        st = env.start()
        self.assertEqual(st.phase, Phase.APPROVAL_PENDING)
        raw = json.loads((env.home / "loop-state.json").read_text(encoding="utf-8"))
        self.assertNotIn("checks", raw["session"])
        self.assertIsNone(read_state(env.home).session.checks)

    def test_allowlist_check_without_checks_is_unsupported_as_before(self):
        env = ChecksEnv(self, behaviours=[{}])
        st = env.start(checks=None)
        self.assertEqual(st.phase, Phase.BLOCKED)
        self.assertEqual(st.message, "T-1: 자동 실행할 수 없는 검증 조건 lint")
        self.assertEqual(env.worker.specs, [])

    def test_older_state_file_without_the_field_reads_the_same(self):
        env = Env(self, behaviours=[{}])
        env.start()
        path = env.home / "loop-state.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps(raw), encoding="utf-8")
        self.assertIsNone(read_state(env.home).session.checks)


class StartCliTest(unittest.TestCase):
    def run_start(self, env, checks_arg, *more):
        out, err = io.StringIO(), io.StringIO()
        cwd = os.getcwd()
        with mock.patch.object(loop_cli, "make_loop", lambda home, poll=15.0: env.loop()):
            try:
                os.chdir(env.repo)
                with redirect_stdout(out), redirect_stderr(err):
                    code = loop_cli.main(["--home", str(env.home), "start", "--tasks", str(env.plan),
                                          "--results", str(env.results), "--repo", ".", "--yes", "--max-tasks", "1",
                                          *(["--checks", checks_arg] if checks_arg else []), *more])
            finally:
                os.chdir(cwd)
        return code, out.getvalue(), err.getvalue()

    def test_start_records_relative_checks_as_absolute(self):
        env = ChecksEnv(self, behaviours=[{}])
        code, out, err = self.run_start(env, os.path.relpath(env.allow, env.repo))
        self.assertEqual(code, loop_cli.EXIT_OK, out + err)
        self.assertIn("추가 검증 명령", out)
        self.assertEqual(read_state(env.home).session.checks, str(env.allow.resolve()))
        status = io.StringIO()
        with redirect_stdout(status):
            loop_cli.main(["--home", str(env.home), "status"])
        self.assertIn(f"검증 명령 목록 {env.allow.resolve()}", status.getvalue())

    def test_start_refuses_an_unusable_allowlist(self):
        env = ChecksEnv(self, behaviours=[{}])
        env.allow.write_text(json.dumps({"schema": ALLOWLIST_SCHEMA, "checks": []}), encoding="utf-8")
        code, _, err = self.run_start(env, str(env.allow))
        self.assertEqual(code, loop_cli.EXIT_REFUSED)
        self.assertIn("검증 명령 목록", err)
        self.assertFalse((env.home / "loop-state.json").exists())
        self.assertEqual(env.worker.specs, [])

    def test_start_records_and_shows_the_check_timeout(self):
        env = Env(self, behaviours=[{}])
        code, out, err = self.run_start(env, None, "--check-timeout-minutes", "45")
        self.assertEqual(code, loop_cli.EXIT_OK, out + err)
        self.assertIn("검증 하나의 제한 시간 45분", out)
        self.assertEqual(read_state(env.home).session.check_timeout_minutes, 45)
        self.assertEqual(env.checks.timeouts, [2700.0])

    def test_start_refuses_an_unusable_check_timeout(self):
        env = Env(self, behaviours=[{}])
        code, _, err = self.run_start(env, None, "--check-timeout-minutes", "0")
        self.assertEqual(code, loop_cli.EXIT_REFUSED)
        self.assertIn("검증 제한 시간", err)
        self.assertFalse((env.home / "loop-state.json").exists())
        self.assertEqual(env.worker.specs, [])

    def test_start_without_checks_is_unchanged(self):
        env = Env(self, behaviours=[{}])
        code, out, err = self.run_start(env, None)
        self.assertEqual(code, loop_cli.EXIT_OK, out + err)
        self.assertNotIn("추가 검증 명령", out)
        self.assertNotIn("checks", json.loads((env.home / "loop-state.json").read_text(encoding="utf-8"))["session"])


if __name__ == "__main__":
    unittest.main()
