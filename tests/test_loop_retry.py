"""A manual local retry must never send implementation or skip independent review."""
import json
from datetime import timedelta
import sqlite3
import unittest
from unittest.mock import patch

from orca_orchestrator.loop import __main__ as cli
from orca_orchestrator.loop.engine import LoopRefused
from orca_orchestrator.loop.state import Phase, read_state
from orca_orchestrator.tasks.handoff import claim_task, confirm_stopped, read_attempts
from test_loop import CommandTimeout, Env, FAIL_STDERR, git
from test_loop_checks import ChecksEnv, lint_entry
from test_loop_cross_review import setup_review
from test_loop_store import use_store


class RetryChecksTest(unittest.TestCase):
    def test_cli_after_restart_only_verifies_and_requires_a_note(self):
        env = Env(self, behaviours=[{}], outcomes=[CommandTimeout()])
        before = env.start(check_timeout_minutes=45)
        self.assertEqual(before.phase, Phase.RECONCILE)
        self.assertIn("retry-checks", before.message)
        self.assertEqual(env.loop().run().phase, Phase.RECONCILE)
        with self.assertRaises(LoopRefused):
            env.loop().retry_checks(" ")
        self.assertEqual(env.checks.calls, ["T-1"])
        with patch.object(cli, "make_loop", return_value=env.loop()):
            self.assertEqual(cli.main(["--home", str(env.home), "retry-checks", "--note", "tree stopped"]), 0)
        after = read_state(env.home)
        self.assertEqual(after.phase, Phase.APPROVAL_PENDING, after.message)
        self.assertEqual((after.attempt, after.round_id), (before.attempt, before.round_id))
        self.assertIsNone(after.verification_retry)
        self.assertEqual(env.checks.timeouts, [2700, 2700])
        self.assertEqual(read_attempts(env.results)[0][-2].resolved_note, "tree stopped")
        with self.assertRaises(LoopRefused):
            env.loop().retry_checks("again")
        self.assertEqual(len(env.worker.specs), 1)

    def test_cross_review_needs_separate_run_then_person(self):
        env = Env(self, outcomes=[CommandTimeout()])
        setup_review(env)
        before = env.loop().run(max_steps=50)
        self.assertEqual(before.phase, Phase.RECONCILE, before.message)
        ready = env.loop().retry_checks("tree stopped")
        self.assertEqual(ready.phase, Phase.REVIEW_READY, ready.message)
        self.assertEqual(ready.candidate["execution"], before.attempt)
        self.assertEqual(env.agents, ["claude"])
        self.assertEqual(env.loop().run(max_steps=50).phase, Phase.APPROVAL_PENDING)
        self.assertEqual(env.agents, ["claude", "codex"])
        with self.assertRaises(LoopRefused):
            env.loop().approve("missing model evidence")
        self.assertIn("T-1", env.loop().approve("ok", "models checked").approved)

    def test_repeat_timeout_then_failure_never_dispatches_remediation(self):
        env = Env(self, behaviours=[{}], outcomes=[CommandTimeout(), CommandTimeout(), (1, FAIL_STDERR)])
        use_store(env)
        first = env.start()
        second = env.loop().retry_checks("first stopped")
        self.assertEqual(second.phase, Phase.RECONCILE)
        self.assertNotEqual(first.verification_retry["attempt"], second.verification_retry["attempt"])
        self.assertEqual(env.loop().retry_checks("second stopped").phase, Phase.BLOCKED)
        self.assertEqual(env.loop().run().phase, Phase.BLOCKED)
        self.assertEqual(len(env.worker.specs), 1)
        self.assertEqual(env.checks.calls, ["T-1"] * 3)

    def test_changed_plan_handoff_code_or_commit_keeps_attempt_unresolved(self):
        env = Env(self, behaviours=[{}], outcomes=[CommandTimeout()])
        st = env.start()
        for path, new in [(env.plan, "합계 구현"),
                               (env.repo / st.handoff_file, "blocked")]:
            original = path.read_bytes()
            data = json.loads(original)
            if path == env.plan:
                data["tasks"][0]["title"] = new
            else:
                data["status"] = new
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(LoopRefused):
                env.loop().retry_checks("stopped")
            path.write_bytes(original)
        source = env.repo / "src" / "app.py"
        original = source.read_bytes()
        source.write_bytes(original + b"# dirty")
        with self.assertRaises(LoopRefused):
            env.loop().retry_checks("stopped")
        source.write_bytes(original)
        git(env.repo, "commit", "--allow-empty", "-qm", "other head")
        with self.assertRaises(LoopRefused):
            env.loop().retry_checks("stopped")
        self.assertFalse(read_attempts(env.results)[0][-1].resolved)
        self.assertEqual((len(env.worker.specs), len(env.checks.calls)), (1, 1))

    def test_reapproved_changed_check_is_a_different_input(self):
        env = ChecksEnv(self, behaviours=[{}], outcomes=[CommandTimeout()])
        self.assertEqual(env.start().phase, Phase.RECONCILE)
        env.set_allowlist(lint_entry(timeout=59))
        env.approve()
        with self.assertRaises(LoopRefused):
            env.loop().retry_checks("stopped")
        self.assertFalse(read_attempts(env.results)[0][-1].resolved)
        self.assertEqual((len(env.worker.specs), len(env.checks.calls)), (1, 1))

    def test_lost_exit_proof_refuses_without_resolving_check(self):
        env = Env(self, behaviours=[{}], outcomes=[CommandTimeout()])
        use_store(env)
        st = env.start()
        db = sqlite3.connect(env.home / "store.db")
        self.addCleanup(db.close)
        with db:
            db.execute("UPDATE run_observations SET exit_json=NULL WHERE run_id=?", (st.attempt,))
        with self.assertRaises(LoopRefused):
            env.loop().retry_checks("stopped")
        self.assertFalse(read_attempts(env.results)[0][-1].resolved)
        self.assertEqual((len(env.worker.specs), len(env.checks.calls)), (1, 1))

    def test_resolved_attempt_cannot_be_replayed(self):
        env = Env(self, behaviours=[{}], outcomes=[CommandTimeout()])
        env.start()
        confirm_stopped(env.results, "T-1", "external resolution")
        with self.assertRaises(LoopRefused):
            env.loop().retry_checks("stopped")
        self.assertEqual((len(env.worker.specs), len(env.checks.calls)), (1, 1))

    def test_concurrent_confirmation_cannot_be_overwritten(self):
        env = Env(self, behaviours=[{}], outcomes=[CommandTimeout()])
        env.start()

        def race(*args, **kwargs):
            confirm_stopped(env.results, "T-1", "other session")
            return claim_task(*args, **kwargs)

        with patch("orca_orchestrator.loop.engine.claim_task", side_effect=race):
            with self.assertRaises(LoopRefused):
                env.loop().retry_checks("stopped")
        self.assertEqual(read_attempts(env.results)[0][-1].resolved_note, "other session")
        self.assertEqual((len(env.worker.specs), len(env.checks.calls)), (1, 1))

    def test_expired_session_cannot_resume(self):
        env = Env(self, behaviours=[{}], outcomes=[CommandTimeout()])
        env.start()
        env.clock.t += timedelta(days=1)
        with self.assertRaises(LoopRefused):
            env.loop().retry_checks("stopped")
        self.assertFalse(read_attempts(env.results)[0][-1].resolved)
        self.assertEqual((len(env.worker.specs), len(env.checks.calls)), (1, 1))

    def test_retry_runs_all_checks_including_the_allowlist(self):
        env = ChecksEnv(self, behaviours=[{}], outcomes=[CommandTimeout()])
        self.assertEqual(env.start().phase, Phase.RECONCILE)
        after = env.loop().retry_checks("stopped")
        self.assertEqual(after.phase, Phase.APPROVAL_PENDING, after.message)
        self.assertEqual({(r["check"], r["outcome"]) for r in env.stored()},
                         {("unit-tests", "passed"), ("lint", "passed")})
        self.assertEqual(len(env.worker.specs), 1)

    def test_worker_timeout_is_never_eligible(self):
        env = Env(self, behaviours=[CommandTimeout("t")])
        self.assertEqual(env.start().phase, Phase.RECONCILE)
        with self.assertRaises(LoopRefused):
            env.loop().retry_checks("stopped")
        self.assertEqual((len(env.worker.specs), len(env.checks.calls)), (1, 0))
