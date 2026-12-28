"""Fail closed at Worker admission, local verification and human approval. No live Orca calls."""
import json
import unittest
from unittest.mock import patch

from orca_orchestrator.loop.engine import LoopRefused
from orca_orchestrator.loop.state import Phase, read_state, save_state
from orca_orchestrator.orca.workers import StartDisposition, parse_worker_start
from orca_orchestrator.tasks import verification
from orca_orchestrator.tasks.handoff import AttemptState, read_attempts
from test_loop import CommandResult, CommandTimeout, Env, EXITED, FAIL_STDERR, OK_STDERR, git
from test_loop_checks import ChecksEnv
from test_loop_cross_review import setup_review
from test_loop_store import use_store
from test_orca_1_4_322_compat import DISPATCH, RUN, refused


class WorkerEvidenceTest(unittest.TestCase):
    def test_ready_requires_a_run_even_when_no_run_was_requested(self):
        for value in (None, "", " ", " run_1", "run_1\n", 7, False):
            body = {"state": "ready", "dispatchId": DISPATCH, "runId": value}
            result = CommandResult(("orca",), 0, json.dumps({"ok": True, "result": body}), "")
            for expected in (None, RUN):
                with self.subTest(value=value, expected=expected):
                    receipt = parse_worker_start(result, expected)
                    self.assertEqual(receipt.dispatch_id, DISPATCH)
                    self.assertIs(receipt.disposition, StartDisposition.UNKNOWN)

    def test_malformed_send_flags_never_prove_refusal(self):
        for key in ("requestSent", "effectsApplied"):
            other = "effectsApplied" if key == "requestSent" else "requestSent"
            for value in (None, "false", "true", 0, 1, [], {}):
                for data in ({key: value}, {key: value, other: False}):
                    with self.subTest(data=data):
                        self.assertIs(refused("runtime_unavailable", data).disposition, StartDisposition.UNKNOWN)
            self.assertIs(refused("runtime_unavailable", {key: False}).disposition, StartDisposition.NOT_STARTED)

    def test_missing_start_id_cannot_be_supplied_by_a_later_show(self):
        for store in (False, True):
            env = Env(self, behaviours=[{"shows": [{**EXITED, "runId": "run_other"}]}])
            if store:
                use_store(env)
            original = env.worker.send

            def send(args):
                result = original(args)
                doc = json.loads(result.stdout)
                del doc["result"]["runId"]
                return CommandResult(tuple(args), 0, json.dumps(doc), "")

            env.worker.send = send
            with self.subTest(store=store):
                self.assertEqual(env.start().phase, Phase.RECONCILE)
                self.assertEqual(env.loop().run(max_steps=20).phase, Phase.RECONCILE)
                self.assertEqual(env.checks.calls, [])
                self.assertEqual(len(env.worker.specs), 1)
                attempt = read_attempts(env.results)[0][-1]
                self.assertEqual(attempt.state, AttemptState.UNKNOWN)
                self.assertFalse(attempt.resolved)
                self.assertNotEqual(env.loop()._probe().status(attempt, attempt.last_run).value, "exited")

    def test_restart_cannot_verify_a_legacy_run_without_an_id(self):
        env = Env(self, behaviours=[{"shows": [EXITED]}])
        env.loop().start(env.session())
        st = env.loop().run(max_steps=2)
        self.assertEqual(st.phase, Phase.VERIFYING)
        st.orca_run = None
        save_state(env.home, st, st.updated_at)
        self.assertEqual(env.loop().run(max_steps=20).phase, Phase.RECONCILE)
        self.assertEqual(env.checks.calls, [])

    def test_malformed_runtime_reply_keeps_the_claim_unresolved(self):
        error = {"code": "runtime_unavailable", "data": {"requestSent": "true"}}
        reply = (1, json.dumps({"ok": False, "error": error}), "")
        env = Env(self, behaviours=[{"reply": reply}])
        use_store(env)
        self.assertEqual(env.start().phase, Phase.RECONCILE)
        self.assertEqual(env.loop().run().phase, Phase.RECONCILE)
        self.assertEqual(read_attempts(env.results)[0][-1].state, AttemptState.UNKNOWN)
        self.assertEqual(len(env.worker.specs), 1)


class VerificationTargetTest(unittest.TestCase):
    def test_new_code_after_retry_admission_must_not_pass(self):
        for store in (False, True):
            env = Env(self, behaviours=[{}], outcomes=[CommandTimeout()])
            if store:
                use_store(env)
            self.assertEqual(env.start().phase, Phase.RECONCILE)

            def race(*args, **kwargs):
                (env.repo / "src" / "other.py").write_text("x = 42\n", encoding="utf-8")
                git(env.repo, "add", "src")
                git(env.repo, "commit", "-qm", "concurrent edit")
                return env.checks(*args, **kwargs)

            with self.subTest(store=store):
                st = env.loop(verify_fn=race).retry_checks("tree stopped")
                self.assertEqual(st.phase, Phase.BLOCKED)
                self.assertFalse(env.results.exists())
                with self.assertRaises(LoopRefused):
                    env.loop().approve("no")
                self.assertEqual(len(env.worker.specs), 1)

    def test_head_moves_at_result_save(self):
        for allowlisted in (False, True):
            env = (ChecksEnv(self, behaviours=[{}], task_checks=("lint",)) if allowlisted
                   else Env(self, behaviours=[{}]))
            original = verification.save_result

            def race(*args, **kwargs):
                git(env.repo, "commit", "--allow-empty", "-qm", "moved before save")
                return original(*args, **kwargs)

            with self.subTest(allowlisted=allowlisted), patch.object(verification, "save_result", side_effect=race):
                self.assertEqual(env.start().phase, Phase.BLOCKED)
                self.assertFalse(env.results.exists())
                self.assertEqual(len(env.worker.specs), 1)

    def test_plan_edit_at_check_completion_cannot_pass(self):
        env = Env(self, behaviours=[{}], outcomes=[CommandTimeout()])
        env.start()

        def race(*args, **kwargs):
            run = env.checks(*args, **kwargs)
            self.edit_plan(env)
            return run

        self.assertEqual(env.loop(verify_fn=race).retry_checks("tree stopped").phase, Phase.BLOCKED)
        self.assertEqual(len(env.worker.specs), 1)

    def test_same_files_at_different_head_block_approval_after_restart(self):
        env = Env(self, behaviours=[{}], outcomes=[CommandTimeout()])
        use_store(env)
        env.start()
        self.assertEqual(env.loop().retry_checks("tree stopped").phase, Phase.APPROVAL_PENDING)
        git(env.repo, "commit", "--allow-empty", "-qm", "moved")
        with self.assertRaises(LoopRefused):
            env.loop().approve("no")
        self.assertEqual(env.loop().run(max_steps=1).approved, [])
        self.assertEqual(len(env.worker.specs), 1)

    @staticmethod
    def edit_plan(env):
        plan = json.loads(env.plan.read_text(encoding="utf-8"))
        plan["tasks"][1]["title"] = "Changed later task"
        env.plan.write_text(json.dumps(plan), encoding="utf-8")

    def test_edit_elsewhere_in_plan_blocks_single_provider_approval(self):
        env = Env(self, behaviours=[{}])
        self.assertEqual(env.start().phase, Phase.APPROVAL_PENDING)
        self.edit_plan(env)
        with self.assertRaises(LoopRefused):
            env.loop().approve("no")
        self.assertEqual(read_state(env.home).approved, [])

    def test_missing_approval_binding_cannot_be_reconstructed_from_current_head(self):
        env = Env(self, behaviours=[{}])
        st = env.start()
        self.assertEqual(st.phase, Phase.APPROVAL_PENDING)
        st.verified_target = None
        save_state(env.home, st, st.updated_at)
        with self.assertRaises(LoopRefused):
            env.loop().approve("no")
        self.assertEqual(read_state(env.home).approved, [])

    def test_handoff_change_blocks_approval_even_when_head_is_identical(self):
        env = Env(self, behaviours=[{}])
        st = env.start()
        path = env.repo / st.handoff_file
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["summary"] = "different report"
        path.write_text(json.dumps(doc), encoding="utf-8")
        with self.assertRaises(LoopRefused):
            env.loop().approve("no")
        self.assertEqual(read_state(env.home).approved, [])

    def test_retry_cannot_send_review_on_another_head(self):
        env = Env(self, outcomes=[CommandTimeout()])
        setup_review(env)
        self.assertEqual(env.loop().run(max_steps=50).phase, Phase.RECONCILE)

        def race(*args, **kwargs):
            result = env.checks(*args, **kwargs)
            git(env.repo, "commit", "--allow-empty", "-qm", "moved")
            return result

        self.assertEqual(env.loop(verify_fn=race).retry_checks("tree stopped").phase, Phase.BLOCKED)
        self.assertEqual(env.agents, ["claude"])


class RefusedSaveTest(unittest.TestCase):
    """A check whose outcome could not be stored did not fail: no Worker is sent for it."""

    @staticmethod
    def file_that_comes_and_goes(env, times=99):
        original, extra, saves = verification.save_result, env.repo / "notes.txt", []

        def save(*args, **kwargs):
            saves.append(1)
            if len(saves) <= times:
                extra.write_text("x", encoding="utf-8")
            try:
                return original(*args, **kwargs)
            finally:
                extra.unlink(missing_ok=True)

        return patch.object(verification, "save_result", side_effect=save)

    @staticmethod
    def disk_error(env):
        return patch.object(verification, "write_results", side_effect=PermissionError("held open"))

    def assert_stopped(self, env, st, sent=1):
        self.assertEqual(st.phase, Phase.BLOCKED, st.message)
        self.assertIn("보완 지시를 보내지 않음", st.message)
        self.assertEqual(len(env.worker.specs), sent)
        self.assertEqual(env.loop().run(max_steps=20).phase, Phase.BLOCKED)  # nor after a restart
        self.assertEqual(len(env.worker.specs), sent)
        with self.assertRaises(LoopRefused):
            env.loop().approve("no")

    def refused_twice(self, refuse):
        for store in (False, True):
            env = Env(self, behaviours=[{}, {}])
            if store:
                use_store(env)
            with self.subTest(store=store):
                with refuse(env):
                    st = env.start()
                self.assert_stopped(env, st)
                self.assertFalse(env.results.exists())
                self.assertEqual(env.checks.calls, ["T-1"] * 2)  # one more local run, then the person

    def test_target_not_clean_at_save(self):
        self.refused_twice(self.file_that_comes_and_goes)

    def test_result_file_cannot_be_written(self):
        self.refused_twice(self.disk_error)

    def test_one_refusal_of_a_pass_is_checked_again_without_a_worker(self):
        env = Env(self, behaviours=[{}, {}])
        use_store(env)
        with self.file_that_comes_and_goes(env, times=1):
            st = env.start()
        self.assertEqual((st.phase, st.task, st.round), (Phase.APPROVAL_PENDING, "T-1", 1), st.message)
        self.assertEqual((len(env.worker.specs), env.checks.calls), (1, ["T-1"] * 2))
        self.assertEqual(env.loop().approve("ok").approved, ["T-1"])

    def test_allowlisted_check(self):
        env = ChecksEnv(self, behaviours=[{}, {}], task_checks=("lint",))
        with self.disk_error(env):
            st = env.start()
        self.assert_stopped(env, st)

    def test_failing_outcome_that_was_not_stored(self):
        env = Env(self, behaviours=[{}, {}], outcomes=[(1, FAIL_STDERR), (0, OK_STDERR)])
        with self.disk_error(env):
            st = env.start()
        self.assert_stopped(env, st)
        self.assertEqual(env.checks.calls, ["T-1"])  # a later pass must not hide the failure

    def test_retry_checks(self):
        env = Env(self, behaviours=[{}, {}], outcomes=[CommandTimeout()])
        use_store(env)
        self.assertEqual(env.start().phase, Phase.RECONCILE)
        with self.file_that_comes_and_goes(env):
            st = env.loop().retry_checks("tree stopped")
        self.assert_stopped(env, st)

    def test_cross_review(self):
        env = Env(self)
        setup_review(env)
        with self.file_that_comes_and_goes(env):
            st = env.loop().run(max_steps=50)
        self.assert_stopped(env, st)
        self.assertEqual(env.agents, ["claude"])  # neither a second implementation nor a review

    def test_cross_review_goes_on_after_one_refusal(self):
        env = Env(self)
        setup_review(env)
        with self.file_that_comes_and_goes(env, times=1):
            st = env.loop().run(max_steps=50)
        self.assertEqual((st.phase, env.agents), (Phase.APPROVAL_PENDING, ["claude", "codex"]), st.message)


class UnapprovedTaskTest(unittest.TestCase):
    """Single provider: reset is not an approval, so the next task never overtakes the refused one."""

    T1, T2 = "# 작업 T-1: 덧셈 구현", "# 작업 T-2: 곱셈 구현"

    def sent(self, env):
        return [spec.splitlines()[0] for spec in env.worker.specs]

    @staticmethod
    def empty_commit(env):
        git(env.repo, "commit", "--allow-empty", "-qm", "moved")

    @staticmethod
    def code_commit(env):
        (env.repo / "src" / "q.py").write_text("q = 1\n", encoding="utf-8")
        git(env.repo, "add", "src")
        git(env.repo, "commit", "-qm", "q")

    @staticmethod
    def no_target(env):
        backend = env.loop().state_backend()
        st = backend.read()
        st.verified_target = None
        backend.save(st, st.updated_at)

    def refused_then_reset(self, change):
        for store in (False, True):
            env = Env(self, behaviours=[{}, {"commit": False}, {}])  # round two finds the work already done
            if store:
                use_store(env)
            with self.subTest(store=store):
                self.assertEqual(env.start().phase, Phase.APPROVAL_PENDING)
                change(env)
                with self.assertRaises(LoopRefused):
                    env.loop().approve("no")
                env.loop().reset("원인 확인")
                st = env.loop().run(max_steps=60)
                self.assertEqual((st.phase, st.task, st.approved), (Phase.APPROVAL_PENDING, "T-1", []), st.message)
                self.assertEqual(self.sent(env), [self.T1, self.T1])
                self.assertEqual(st.tasks_started, ["T-1"])  # not a second task for the session's cap
                env.loop().approve("확인")  # the way out: only now does T-2 go
                st = env.loop().run(max_steps=60)
                self.assertEqual((st.phase, st.task, st.approved), (Phase.APPROVAL_PENDING, "T-2", ["T-1"]))
                self.assertEqual(self.sent(env), [self.T1, self.T1, self.T2])

    def test_reset_after_an_empty_commit(self):
        self.refused_then_reset(self.empty_commit)

    def test_reset_after_a_code_change(self):
        self.refused_then_reset(self.code_commit)

    def test_reset_of_a_record_without_a_target(self):
        self.refused_then_reset(self.no_target)

    def test_target_moved_after_the_result_was_stored(self):
        env = Env(self, behaviours=[{}, {}, {}])

        def race(*args, **kwargs):
            run = env.checks(*args, **kwargs)
            if len(env.checks.calls) == 1:
                self.empty_commit(env)
            return run

        env.loop().start(env.session())
        self.assertEqual(env.loop(verify_fn=race).run(max_steps=20).phase, Phase.BLOCKED)
        self.assertTrue(env.results.exists())
        env.loop().reset("원인 확인")
        st = env.loop().run(max_steps=60)
        self.assertEqual((st.phase, st.task, st.approved), (Phase.APPROVAL_PENDING, "T-1", []), st.message)
        self.assertEqual(self.sent(env), [self.T1, self.T1])

    def test_unapproved_last_task_is_not_done(self):
        env = Env(self, behaviours=[{}, {}, {}])
        env.start()
        env.loop().approve("ok")
        self.assertEqual(env.loop().run(max_steps=60).task, "T-2")
        env.loop().reset("다시 확인")
        st = env.loop().run(max_steps=60)
        self.assertEqual((st.phase, st.task, st.approved), (Phase.APPROVAL_PENDING, "T-2", ["T-1"]), st.message)
        self.assertEqual(self.sent(env), [self.T1, self.T2, self.T2])

    def test_result_from_before_the_session_is_not_sent_again(self):
        env = Env(self, behaviours=[{}])
        env.checks(env.plan, env.results, "T-1", "unit-tests", repo=env.repo)  # the person's own verify
        st = env.start()
        self.assertEqual((st.phase, st.task), (Phase.APPROVAL_PENDING, "T-2"), st.message)
        self.assertEqual(self.sent(env), [self.T2])
