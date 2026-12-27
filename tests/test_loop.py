"""Supervised automatic loop (MVP M1) with a scripted Orca, a scripted Worker and a real Git repository.

Nothing here starts a real Worker or test process: worker-start goes to a
fake ``send``, worker-show and status to a scripted runner, and local checks
to the fake test runner from ``test_verify``.
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from orca_orchestrator.loop import __main__ as loop_cli
from orca_orchestrator.loop import gate
from orca_orchestrator.loop.engine import Loop, LoopRefused, iso
from orca_orchestrator.loop.instructions import build_instruction
from orca_orchestrator.loop.state import Phase, Session, StateError, read_state, single_writer
from orca_orchestrator.loop.worker_handoff import (
    WORKER_HANDOFF_SCHEMA,
    HandoffInvalid,
    HandoffStatus,
    handoff_relpath,
    parse_worker_handoff,
)
from orca_orchestrator.orca.adapter import OrcaCliAdapter
from orca_orchestrator.orca.runner import CommandResult, CommandTimeout
from orca_orchestrator.tasks.contract import PLAN_SCHEMA, parse_plan
from orca_orchestrator.tasks.handoff import read_attempts
from orca_orchestrator.tasks.verification import verify

from support import BOUND_ENV, FAKE_CLI, first_commit, fixture_result, prefer_direct_git, temp_dir
from test_verify import FAIL_STDERR, OK_STDERR, PYTHON, FakeVerifyRunner

T0 = datetime(2026, 12, 14, 7, 0, 0, tzinfo=timezone.utc)
SHA_RE = re.compile(r"HEAD는 ([0-9a-f]{40})")
FILE_RE = re.compile(r"`(\.orca-loop/handoff/[^`]+)`")
ROUND_RE = re.compile(r'"round_id": "(r-[0-9a-f]+)"')
GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}

WORKING = {"state": "ready", "liveness": "live", "terminalState": "active"}
FINISHING = {"state": "succeeded", "stage": "settled", "liveness": "live", "terminalState": "reclaimable"}
EXITED = {"state": "succeeded", "stage": "settled", "liveness": "exited", "terminalState": "released"}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout.strip()


def plan_doc(base: str, protected=("docs/",)):
    check = [{"id": "unit-tests", "description": "단위 테스트 통과", "command": "python -m unittest discover -s tests"}]
    return {
        "schema": PLAN_SCHEMA, "base": base,
        "requirements": [{"id": "FR-01", "title": "덧셈", "acceptance": "add가 합을 돌려준다"},
                         {"id": "FR-02", "title": "곱셈", "acceptance": "mul이 곱을 돌려준다"}],
        "tasks": [
            {"id": "T-1", "title": "덧셈 구현", "requirements": ["FR-01"], "paths": ["src/"],
             "protected_paths": list(protected), "checks": check},
            {"id": "T-2", "title": "곱셈 구현", "requirements": ["FR-02"], "depends_on": ["T-1"], "paths": ["src/"],
             "checks": check},
        ],
    }


class Clock:
    def __init__(self):
        self.t = T0

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += timedelta(seconds=seconds)


class ScriptedOrca:
    """status --json and worker-show for the dispatches ``send`` created."""

    def __init__(self):
        self.shows: dict[str, list[dict]] = {}
        self.calls: list[tuple[str, ...]] = []

    def run(self, argv, *, timeout, cwd=None):
        tail = tuple(argv[1:])
        self.calls.append(tail)
        if tail == ("status", "--json"):
            code, out, err = fixture_result("status_ready")
            return CommandResult(tuple(argv), code, out, err)
        if tail[:2] == ("orchestration", "worker-show"):
            dispatch = tail[3]
            queue = self.shows[dispatch]
            body = queue.pop(0) if len(queue) > 1 else queue[0]
            result = {"dispatchId": dispatch, "taskId": "task-x", "runId": "run_0123456789ab", **body}
            return CommandResult(tuple(argv), 0, json.dumps({"ok": True, "result": result}), "")
        raise AssertionError(f"unexpected Orca command {tail}")


class Worker:
    """What the scripted Worker does for each worker-start, in order."""

    def __init__(self, env, behaviours):
        self.env = env
        self.behaviours = list(behaviours)
        self.specs: list[str] = []

    def send(self, args):
        assert args[:2] == ["orchestration", "worker-start"], args
        assert "--worktree" in args and args[args.index("--worktree") + 1] == "current"
        assert "--retry-of" not in args and "--from" not in args
        spec = args[args.index("--spec") + 1]
        self.specs.append(spec)
        b = self.behaviours.pop(0)
        if isinstance(b, Exception):
            raise b
        if b.get("reply"):
            return CommandResult(tuple(args), *b["reply"])
        dispatch = f"d-{len(self.specs)}"
        self.env.orca.shows[dispatch] = list(b.get("shows", [WORKING, FINISHING, EXITED]))
        repo = self.env.repo
        base = SHA_RE.search(spec).group(1)
        if b.get("commit", True):
            (repo / "src" / f"change{len(self.specs)}.py").write_text("x = 1\n", encoding="utf-8")
            if b.get("touch_protected"):
                (repo / "docs").mkdir(exist_ok=True)
                (repo / "docs" / "spec.md").write_text("changed\n", encoding="utf-8")
            git(repo, "add", "src", *(["docs"] if b.get("touch_protected") else []))
            git(repo, "commit", "-qm", f"worker {len(self.specs)}")
        if b.get("dirty"):
            (repo / "src" / "uncommitted.py").write_text("y = 2\n", encoding="utf-8")
        handoff = b.get("handoff", "done")
        if handoff:
            path = repo / FILE_RE.search(spec).group(1)
            path.parent.mkdir(parents=True, exist_ok=True)
            doc = {"schema": WORKER_HANDOFF_SCHEMA, "task": re.search(r"# 작업 (\S+):", spec).group(1),
                   "round_id": ROUND_RE.search(spec).group(1), "status": handoff, "base_sha": base,
                   "head_sha": b.get("head") or git(repo, "rev-parse", "HEAD"), "summary": "구현함",
                   "tests": ["python -m unittest: OK"], "next": "검증"}
            if b.get("invalid"):
                doc.pop("summary")
            path.write_text(json.dumps(doc), encoding="utf-8")
        body = {"dispatchId": dispatch, "taskId": "task-x", "runId": "run_0123456789ab", "state": "ready",
                "mode": "terminal"}
        return CommandResult(tuple(args), 0, json.dumps({"ok": True, "result": body}), "")


class Checks:
    """verify_fn: the real verify() with a fake test runner; outcomes are used in order."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []
        self.timeouts = []  # the limit each run was given, in seconds

    def __call__(self, plan, results, task_id, check_id, **kw):
        self.calls.append(task_id)
        outcome = self.outcomes.pop(0) if self.outcomes else (0, OK_STDERR)
        runner = FakeVerifyRunner(outcome)
        try:
            return verify(plan, results, task_id, check_id, runner_factory=runner.factory, python=PYTHON, **kw)
        finally:
            self.timeouts += [timeout for _, timeout, _ in runner.calls]


class LoopEnv:
    def __init__(self, root: Path, *, behaviours=(), outcomes=(), confirm=True, allow=True, environ=None,
                 max_tasks=2, protected=("docs/",)):
        self.root = root
        self.repo, self.home, files = root / "repo", root / "home", root / "files"
        files.mkdir()
        (self.repo / "src").mkdir(parents=True)
        (self.repo / "tests").mkdir()
        (self.repo / "src" / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        (self.repo / "tests" / "test_app.py").write_text("import unittest\n", encoding="utf-8")
        first_commit(self.repo, lambda *args: git(self.repo, *args), self._commit)
        self.base = git(self.repo, "rev-parse", "HEAD")
        self.plan, self.results = files / "plan.json", files / "results.json"
        self.plan.write_text(json.dumps(plan_doc(self.base, protected)), encoding="utf-8")
        self.clock = Clock()
        self.orca = ScriptedOrca()
        self.worker = Worker(self, behaviours)
        self.checks = Checks(outcomes)
        self.notes: list[tuple[str, str]] = []
        env = dict(BOUND_ENV) if environ is None else environ
        self.adapter = OrcaCliAdapter(self.orca, FAKE_CLI, environ=env)
        if allow:
            gate.allow_worktree(self.home, self.repo)
        if confirm:
            gate.record_confirmation(self.home, gate.BillingConfirmation("claude", True, True, True, iso(T0), "test"))
        self.max_tasks = max_tasks

    def _commit(self):
        git(self.repo, "init", "-q")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "init")

    def loop(self, **kw):
        defaults = dict(cwd=self.repo, environ=self.adapter.environ, now=self.clock.now, sleep=self.clock.sleep,
                        notify=lambda k, t: self.notes.append((k, t)), verify_fn=self.checks, log=lambda line: None)
        defaults.update(kw)
        return Loop(self.home, self.adapter, self.worker.send, **defaults)

    def session(self, **kw):
        values = dict(session_id="ls-test", approved_at=iso(self.clock.now()), note="test", provider="claude",
                      plan=str(self.plan), results=str(self.results), repo=str(self.repo),
                      max_tasks=self.max_tasks, max_minutes=600)
        values.update(kw)
        return Session(**values)

    def start(self, **kw):
        loop = self.loop()
        loop.start(self.session(**kw))
        return loop.run(max_steps=1000)


def Env(test, *, behaviours=(), outcomes=(), confirm=True, allow=True, environ=None,
        max_tasks=2, protected=("docs/",)) -> LoopEnv:
    prefer_direct_git(test)
    root = temp_dir(test, prefix="orca-loop-")
    return LoopEnv(root, behaviours=behaviours, outcomes=outcomes, confirm=confirm, allow=allow,
                   environ=environ, max_tasks=max_tasks, protected=protected)


class HappyPathTest(unittest.TestCase):
    def test_task_reaches_approval_without_relay(self):
        env = Env(self, behaviours=[{}])
        st = env.start()
        self.assertEqual((st.phase, st.task, st.round), (Phase.APPROVAL_PENDING, "T-1", 1))
        self.assertEqual(len(env.worker.specs), 1)
        self.assertEqual(env.checks.calls, ["T-1"])
        self.assertIn("approval_pending", env.notes[-1][0])
        # the worker-start and the check are both in the execution record
        attempts, _ = read_attempts(env.results)
        self.assertEqual([a.executor for a in attempts], ["orca-worker:claude", "local-unittest"])
        self.assertTrue(attempts[0].resolved)  # worker-show confirmed the Worker exited
        stored = read_state(env.home)
        self.assertEqual(stored.phase, Phase.APPROVAL_PENDING)

    def test_approve_moves_to_next_task_until_the_cap(self):
        env = Env(self, behaviours=[{}, {}], max_tasks=1)
        env.start()
        loop = env.loop()
        loop.approve("확인")
        st = loop.run(max_steps=200)
        self.assertEqual(st.phase, Phase.STOPPED)
        self.assertIn("작업 수 상한", st.message)
        self.assertEqual(len(env.worker.specs), 1)  # T-2 was not sent
        self.assertEqual(st.approved, ["T-1"])

    def test_two_tasks_then_done(self):
        env = Env(self, behaviours=[{}, {}], max_tasks=2)
        env.start()
        loop = env.loop()
        loop.approve("ok")
        st = loop.run(max_steps=200)
        self.assertEqual((st.phase, st.task), (Phase.APPROVAL_PENDING, "T-2"))
        loop.approve("ok")
        st = loop.run(max_steps=200)
        self.assertEqual(st.phase, Phase.DONE)
        self.assertEqual(len(env.worker.specs), 2)  # T-1 was re-checked locally, not sent again
        self.assertEqual(env.checks.calls, ["T-1", "T-2", "T-1"])

    def test_waits_while_worker_is_working(self):
        env = Env(self, behaviours=[{"shows": [WORKING, WORKING, WORKING, FINISHING, EXITED]}])
        st = env.start()
        self.assertEqual(st.phase, Phase.APPROVAL_PENDING)
        self.assertGreaterEqual(env.clock.t - T0, timedelta(seconds=45))

    def test_restart_while_waiting_resumes(self):
        env = Env(self, behaviours=[{"shows": [WORKING, WORKING, EXITED]}])
        loop = env.loop()
        loop.start(env.session())
        st = loop.run(max_steps=2)  # dispatch, then one wait
        self.assertEqual(st.phase, Phase.WAITING)
        st = env.loop().run(max_steps=200)  # a new process
        self.assertEqual(st.phase, Phase.APPROVAL_PENDING)
        self.assertEqual(len(env.worker.specs), 1)


class RemediationTest(unittest.TestCase):
    def test_failed_check_gets_one_remediation(self):
        env = Env(self, behaviours=[{}, {}], outcomes=[(1, FAIL_STDERR), (0, OK_STDERR)])
        st = env.start()
        self.assertEqual((st.phase, st.round), (Phase.APPROVAL_PENDING, 2))
        self.assertEqual(len(env.worker.specs), 2)
        self.assertIn("보완 지시", env.worker.specs[1])
        self.assertIn("FAIL: test_x", env.worker.specs[1])
        self.assertEqual(st.tasks_started, ["T-1"])  # a remediation is not a new task

    def test_second_failure_blocks(self):
        env = Env(self, behaviours=[{}, {}, {}], outcomes=[(1, FAIL_STDERR), (1, FAIL_STDERR)])
        st = env.start()
        self.assertEqual(st.phase, Phase.BLOCKED)
        self.assertIn("보완 지시 1회 뒤에도 실패", st.message)
        self.assertEqual(len(env.worker.specs), 2)

    def test_blocked_handoff_counts_as_failure(self):
        env = Env(self, behaviours=[{"handoff": "blocked", "commit": False}, {}])
        st = env.start()
        self.assertEqual((st.phase, st.round), (Phase.APPROVAL_PENDING, 2))
        self.assertIn("blocked로 멈춤", env.worker.specs[1])
        self.assertEqual(env.checks.calls, ["T-1"])  # checks ran only for the done round

    def test_need_input_stops_for_the_person(self):
        env = Env(self, behaviours=[{"handoff": "need-input", "commit": False}])
        st = env.start()
        self.assertEqual(st.phase, Phase.BLOCKED)
        self.assertIn("입력을 요청", st.message)
        self.assertEqual(env.checks.calls, [])

    def test_head_mismatch_and_uncommitted_changes_fail_without_running_checks(self):
        for behaviour, text in (({"head": "0" * 40}, "head_sha"), ({"dirty": True}, "커밋하지 않은 변경")):
            with self.subTest(text=text):
                env = Env(self, behaviours=[behaviour, {}])
                env.worker.behaviours[1] = {"commit": True}
                st = env.loop()
                st.start(env.session())
                state = st.run(max_steps=6)
                self.assertEqual(state.round, 2)
                self.assertIn(text, env.worker.specs[1])
                self.assertEqual(env.checks.calls, [])

    def test_protected_path_change_fails(self):
        env = Env(self, behaviours=[{"touch_protected": True}, {"commit": False, "handoff": "need-input"}])
        env.start()
        self.assertIn("보호 경로 변경: docs/spec.md", env.worker.specs[1])


class HumanPointTest(unittest.TestCase):
    def test_worker_ends_without_handoff(self):
        env = Env(self, behaviours=[{"handoff": None}])
        st = env.start()
        self.assertEqual(st.phase, Phase.BLOCKED)
        self.assertIn("HANDOFF 없이", st.message)

    def test_invalid_handoff_blocks(self):
        env = Env(self, behaviours=[{"invalid": True}])
        st = env.start()
        self.assertEqual(st.phase, Phase.BLOCKED)
        self.assertIn("summary", st.message)

    def test_no_handoff_within_timeout_is_reconcile(self):
        env = Env(self, behaviours=[{"handoff": None, "shows": [WORKING]}])
        st = env.start()
        self.assertEqual(st.phase, Phase.RECONCILE)
        self.assertIn("HANDOFF가 없음", st.message)

    def test_worker_that_never_exits_is_reconcile(self):
        env = Env(self, behaviours=[{"shows": [FINISHING]}])
        st = env.start()
        self.assertEqual(st.phase, Phase.RECONCILE)
        self.assertIn("종료가", st.message)
        self.assertEqual(env.checks.calls, [])

    def test_start_timeout_is_reconcile_and_never_resent(self):
        env = Env(self, behaviours=[CommandTimeout("t")])
        st = env.start()
        self.assertEqual(st.phase, Phase.RECONCILE)
        self.assertEqual(len(env.worker.specs), 1)
        st = env.loop().run(max_steps=20)
        self.assertEqual(len(env.worker.specs), 1)

    def test_refused_start_blocks(self):
        reply = (1, json.dumps({"ok": False, "error": {"code": "runtime_unavailable", "message": "x"}}), "")
        env = Env(self, behaviours=[{"reply": reply}])
        st = env.start()
        self.assertEqual(st.phase, Phase.BLOCKED)
        self.assertIn("시작하지 못함", st.message)

    def test_restart_after_intent_does_not_resend(self):
        env = Env(self, behaviours=[{}])
        loop = env.loop()
        loop.start(env.session())

        class Crash(BaseException):
            pass

        def crash(args):
            raise Crash

        with self.assertRaises(Crash):
            Loop(env.home, env.adapter, crash, **{k: getattr(loop, k) for k in
                 ("cwd", "environ", "now", "sleep", "notify", "verify_fn", "log")}).run(max_steps=5)
        self.assertEqual(read_state(env.home).phase, Phase.DISPATCHING)
        st = env.loop().run(max_steps=5)
        self.assertEqual(st.phase, Phase.RECONCILE)
        self.assertEqual(env.worker.specs, [])

    def test_reset_confirms_stopped_and_returns_to_idle(self):
        env = Env(self, behaviours=[{"handoff": None, "shows": [WORKING]}, {}])
        env.start()
        loop = env.loop()
        st = loop.reset("Orca에서 Worker 종료 확인")
        self.assertEqual(st.phase, Phase.IDLE)
        attempts, _ = read_attempts(env.results)
        self.assertTrue(attempts[-1].resolved)
        st = loop.run(max_steps=200)
        self.assertEqual(st.phase, Phase.APPROVAL_PENDING)

    def test_approve_refused_when_code_changed_after_checks(self):
        env = Env(self, behaviours=[{}])
        env.start()
        (env.repo / "src" / "app.py").write_text("def add(a, b):\n    return 0\n", encoding="utf-8")
        with self.assertRaises(LoopRefused):
            env.loop().approve("ok")

    def test_stop_while_waiting_needs_reconcile(self):
        env = Env(self, behaviours=[{"shows": [WORKING]}])
        loop = env.loop()
        loop.start(env.session())
        loop.run(max_steps=2)
        st = loop.stop("그만")
        self.assertEqual(st.phase, Phase.RECONCILE)
        with self.assertRaises(LoopRefused):
            loop.start(env.session())


class CheckTimeoutTest(unittest.TestCase):
    def test_default_leaves_room_for_a_ten_minute_suite(self):
        env = Env(self, behaviours=[{}])
        self.assertEqual(env.start().phase, Phase.APPROVAL_PENDING)
        self.assertEqual(env.checks.timeouts, [1800.0])
        raw = json.loads((env.home / "loop-state.json").read_text(encoding="utf-8"))
        self.assertNotIn("check_timeout_minutes", raw["session"])  # stored as before the option existed

    def test_session_value_is_used_for_checks_and_rechecks_after_a_restart(self):
        env = Env(self, behaviours=[{}, {}])
        env.start(check_timeout_minutes=45)
        self.assertEqual(read_state(env.home).session.check_timeout_minutes, 45)
        for _ in range(2):  # a new Loop reads the session again; the last run re-checks T-1
            env.loop().approve("ok")
            st = env.loop().run(max_steps=200)
        self.assertEqual(st.phase, Phase.DONE)
        self.assertEqual(env.checks.calls, ["T-1", "T-2", "T-1"])
        self.assertEqual(env.checks.timeouts, [2700.0] * 3)

    def test_timed_out_check_stops_for_the_person_and_sends_nothing(self):
        env = Env(self, behaviours=[{}, {}], outcomes=[CommandTimeout()])
        st = env.start()
        self.assertEqual(st.phase, Phase.RECONCILE)
        self.assertIn("제한 시간 1800초 초과", st.message)
        self.assertIn("--check-timeout-minutes", st.message)
        self.assertIn("구현 지시부터 다시 보냄", st.message)
        self.assertEqual(len(env.worker.specs), 1)
        self.assertEqual(json.loads(env.results.read_text(encoding="utf-8"))["results"]
                         if env.results.exists() else [], [])
        env.loop().reset("프로세스 종료 확인")  # what the message says about continuing
        st = env.loop().run(max_steps=200)
        self.assertEqual((st.phase, st.round, len(env.worker.specs)), (Phase.APPROVAL_PENDING, 1, 2))

    def test_unusable_value_is_refused(self):
        for value in (0, -1, 1441, 1.5, True, "30"):
            with self.subTest(value=value):
                env = Env(self, behaviours=[{}])
                with self.assertRaises(StateError):
                    env.start(check_timeout_minutes=value)
                self.assertEqual(env.worker.specs, [])


class GateTest(unittest.TestCase):
    """M1-4: with any condition missing, nothing is sent."""

    def assert_nothing_sent(self, env, text, **session):
        st = env.start(**session)
        self.assertIn(st.phase, (Phase.BLOCKED, Phase.STOPPED))
        self.assertIn(text, st.message)
        self.assertEqual(env.worker.specs, [])
        self.assertFalse(any(c[:2] == ("orchestration", "worker-start") for c in env.orca.calls))

    def test_missing_billing_confirmation(self):
        self.assert_nothing_sent(Env(self, behaviours=[{}], confirm=False), "confirm-billing")

    def test_worktree_not_allowed(self):
        self.assert_nothing_sent(Env(self, behaviours=[{}], allow=False), "허용 목록")

    def test_api_key_in_environment(self):
        env = Env(self, behaviours=[{}], environ={**BOUND_ENV, "ANTHROPIC_API_KEY": "x"})
        self.assert_nothing_sent(env, "api_key_environment_present")

    def test_not_in_orca_terminal(self):
        self.assert_nothing_sent(Env(self, behaviours=[{}], environ={}), "coordinator_binding_missing")

    def test_session_time_cap(self):
        env = Env(self, behaviours=[{}])
        self.assert_nothing_sent(env, "시간 상한", approved_at=iso(T0 - timedelta(minutes=601)))

    def test_cwd_outside_worktree(self):
        env = Env(self, behaviours=[{}])
        loop = env.loop(cwd=env.home)
        loop.start(env.session())
        st = loop.run(max_steps=5)
        self.assertEqual(st.phase, Phase.BLOCKED)
        self.assertEqual(env.worker.specs, [])

    def test_unpinned_version_needs_explicit_allow(self):
        env = Env(self, behaviours=[{}])
        orig = env.orca.run

        def run(argv, **kw):
            res = orig(argv, **kw)
            return CommandResult(res.argv, res.exit_code, res.stdout.replace("1.4.264", "1.4.268"), res.stderr)

        env.orca.run = run
        self.assert_nothing_sent(env, "orca_version_unpinned")
        gate.allow_orca_version(env.home, "1.4.268")
        env.loop().reset("버전 확인")
        self.assertEqual(env.loop().run(max_steps=200).phase, Phase.APPROVAL_PENDING)

    def test_dirty_tree_is_not_dispatched(self):
        env = Env(self, behaviours=[{}])
        (env.repo / "src" / "wip.py").write_text("z = 3\n", encoding="utf-8")
        self.assert_nothing_sent(env, "커밋하지 않은 변경")


class CodexProviderTest(unittest.TestCase):
    def test_codex_session_sends_to_codex(self):
        env = Env(self, behaviours=[{}])
        gate.record_confirmation(env.home, gate.BillingConfirmation("codex", True, True, True, iso(T0), "test"))
        sent = []
        orig = env.worker.send

        def send(args):
            sent.append(args[args.index("--agent") + 1])
            return orig(args)

        env.worker.send = send
        st = env.start(provider="codex")
        self.assertEqual(st.phase, Phase.APPROVAL_PENDING)
        self.assertEqual(sent, ["codex"])
        attempts, _ = read_attempts(env.results)
        self.assertEqual(attempts[0].executor, "orca-worker:codex")

    def test_codex_needs_its_own_billing_confirmation(self):
        env = Env(self, behaviours=[{}])  # only claude is confirmed
        st = env.start(provider="codex")
        self.assertEqual(st.phase, Phase.BLOCKED)
        self.assertIn("codex: 구독 로그인", st.message)
        self.assertEqual(env.worker.specs, [])

    def test_openai_key_blocks_codex(self):
        env = Env(self, behaviours=[{}], environ={**BOUND_ENV, "OPENAI_API_KEY": "x"})
        gate.record_confirmation(env.home, gate.BillingConfirmation("codex", True, True, True, iso(T0), "test"))
        st = env.start(provider="codex")
        self.assertEqual(st.phase, Phase.BLOCKED)
        self.assertIn("OPENAI_API_KEY", st.message)
        self.assertEqual(env.worker.specs, [])


class StateTest(unittest.TestCase):
    def test_single_writer(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            with single_writer(home):
                with self.assertRaises(StateError):
                    with single_writer(home):
                        pass

    def test_state_round_trip_and_bad_schema(self):
        env = Env(self, behaviours=[{}])
        env.start()
        raw = json.loads((env.home / "loop-state.json").read_text(encoding="utf-8"))
        self.assertEqual(raw["schema"], "orca-orchestrator/loop-state@1")
        self.assertEqual(raw["phase"], "approval_pending")
        (env.home / "loop-state.json").write_text('{"schema": "x"}', encoding="utf-8")
        with self.assertRaises(StateError):
            read_state(env.home)


class HandoffFormatTest(unittest.TestCase):
    def doc(self, **kw):
        d = {"schema": WORKER_HANDOFF_SCHEMA, "task": "T-1", "round_id": "r-1", "status": "done",
             "base_sha": "a" * 40, "head_sha": "b" * 40, "summary": "s", "tests": [], "next": "n"}
        d.update(kw)
        return d

    def test_valid(self):
        h = parse_worker_handoff(self.doc(), "T-1", "r-1")
        self.assertIs(h.status, HandoffStatus.DONE)

    def test_invalid(self):
        for change, text in ((dict(round_id="r-0"), "round_id"), (dict(task="T-2"), "task"),
                             (dict(status="ok"), "status"), (dict(head_sha="abc"), "head_sha"),
                             (dict(summary=" "), "summary"), (dict(tests="x"), "tests"),
                             (dict(extra=1), "알 수 없는")):
            with self.subTest(text=text):
                with self.assertRaises(HandoffInvalid) as ctx:
                    parse_worker_handoff(self.doc(**change), "T-1", "r-1")
                self.assertIn(text, str(ctx.exception))

    def test_relpath(self):
        self.assertEqual(handoff_relpath("T/1", "r-1"), ".orca-loop/handoff/T_1-r-1.json")


class InstructionTest(unittest.TestCase):
    def test_instruction_snapshot(self):
        plan = parse_plan(plan_doc("base"))
        text = build_instruction(plan, plan.tasks[0], round_no=1, round_id="r-00000000",
                                 handoff_file=".orca-loop/handoff/T-1-r-00000000.json", base_sha="c" * 40)
        expected = (Path(__file__).parent / "fixtures" / "loop_instruction_T-1.txt").read_text(encoding="utf-8")
        self.assertEqual(text, expected.rstrip("\n"))

    def test_remediation_includes_failure_and_limits_length(self):
        plan = parse_plan(plan_doc("base"))
        text = build_instruction(plan, plan.tasks[0], round_no=2, round_id="r-1", handoff_file="h.json",
                                 base_sha="c" * 40, failure="x" * 5000)
        self.assertIn("(보완 지시)", text)
        self.assertIn("…(생략)", text)
        self.assertIn("마지막 자동 보완", text)


class CliTest(unittest.TestCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = loop_cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_confirm_billing_requires_all_three(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = self.run_cli("--home", tmp, "confirm-billing", "--subscription-login")
            self.assertEqual(code, loop_cli.EXIT_REFUSED)
            code, out, _ = self.run_cli("--home", tmp, "confirm-billing", "--subscription-login", "--extra-usage-off",
                                        "--auto-recharge-off")
            self.assertEqual(code, 0)
            self.assertTrue(gate.read_confirmations(Path(tmp))["claude"].complete)

    def test_allow_and_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, _ = self.run_cli("--home", tmp, "allow", tmp, "--orca-version", "1.4.268")
            self.assertEqual(code, 0)
            self.assertIn("1.4.268", out)
            code, out, _ = self.run_cli("--home", tmp, "status")
            self.assertIn("세션 없음", out)

    def test_status_json_without_state_prints_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = self.run_cli("--home", tmp, "status", "--json")
            self.assertEqual(code, 0, err)
            doc = json.loads(out)
            self.assertEqual(doc["schema"], "orca-orchestrator/loop-state@1")
            self.assertEqual(doc["phase"], "idle")
            self.assertIsNone(doc["session"])
            self.assertFalse((Path(tmp) / "loop-state.json").exists())

    def test_status_json_matches_state_file(self):
        env = Env(self, behaviours=[{}])
        env.start()
        code, out, err = self.run_cli("--home", str(env.home), "status", "--json")
        self.assertEqual(code, 0, err)
        raw = json.loads((env.home / "loop-state.json").read_text(encoding="utf-8"))
        self.assertEqual(json.loads(out), raw)
        self.assertEqual(raw["phase"], "approval_pending")
        self.assertEqual(raw["session"]["session_id"], "ls-test")

    def test_status_without_json_is_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, _ = self.run_cli("--home", tmp, "status")
            self.assertEqual(code, 0)
            self.assertEqual(out, f"상태 폴더: {tmp}\n세션 없음\n단계: idle\n")

    def test_approve_without_pending_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = self.run_cli("--home", tmp, "approve", "--no-run")
            self.assertEqual(code, loop_cli.EXIT_REFUSED)


if __name__ == "__main__":
    unittest.main()
