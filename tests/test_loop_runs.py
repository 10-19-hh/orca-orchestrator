"""The loop and the store's runs (M3-3): a run follows the loop's phases in the same transaction, a
restart compares the execution IDs with Orca, and no restart or second task file sends a start twice."""

from __future__ import annotations

import sqlite3
import unittest
from unittest import mock

from orca_orchestrator.loop import state as loop_state
from orca_orchestrator.loop.engine import LoopRefused
from orca_orchestrator.loop.state import Phase, StateError, select_backend
from orca_orchestrator.orca.runner import CommandTimeout
from orca_orchestrator.store import open_store
from orca_orchestrator.store.runs import RunLedger
from orca_orchestrator.tasks.handoff import read_attempts

from test_loop import EXITED, FAIL_STDERR, FINISHING, OK_STDERR, WORKING, Env
from test_loop_store import use_store


class Crash(BaseException):
    """The process ends here: nothing after it runs."""


class StoreLoopCase(unittest.TestCase):
    def env(self, *behaviours, **kw) -> Env:
        env = Env(self, behaviours=behaviours or [{}], **kw)
        self.db = use_store(env)
        return env

    def runs(self):
        with open_store(self.db, readonly=True) as store:
            return [tuple(r) for r in store.query("SELECT task_id, attempt, state FROM runs ORDER BY rowid")]

    def steps(self, attempt=None):
        with open_store(self.db, readonly=True) as store:
            ledger = RunLedger(store)
            run_id = attempt or store.query("SELECT id FROM runs ORDER BY rowid DESC LIMIT 1")[0][0]
            return [p["to"] for kind, p in ledger.events(run_id) if kind in ("assigned", "transition")]

    def change(self, sql, *params):
        with open_store(self.db) as store, store.write() as tx:
            tx.execute(sql, params)

    def waiting(self, *shows) -> Env:
        env = self.env({"shows": list(shows) or [WORKING]})
        env.loop().start(env.session())
        self.assertEqual(env.loop().run(max_steps=2).phase, Phase.WAITING)
        self.assertEqual(self.runs(), [("T-1", 1, "running")])
        return env

    def asked(self, env) -> int:
        return len([c for c in env.orca.calls if c[:2] == ("orchestration", "worker-show")])


class RunFollowsTheLoopTest(StoreLoopCase):
    def test_passing_task(self):
        env = self.env()
        st = env.start()
        self.assertEqual(st.phase, Phase.APPROVAL_PENDING)
        self.assertEqual(self.steps(), ["prepared", "dispatching", "running", "verifying", "approval_pending"])
        env.loop().approve("확인")
        with open_store(self.db, readonly=True) as store:
            (run,) = store.query("SELECT * FROM runs")
            self.assertEqual((run["id"], run["state"], run["dispatch_id"], run["orca_run"], run["base_sha"]),
                             (st.attempt, "succeeded", "d-1", "run_0123456789ab", env.base))
            self.assertNotEqual(run["head_sha"], env.base)
            self.assertIsNotNone(run["ended_at"])
            (receipt,) = store.query("SELECT command_key FROM command_receipts WHERE scope = 'dispatch'")
            self.assertEqual(receipt[0], st.attempt)

    def test_remediation_is_a_second_run(self):
        env = self.env({}, {}, outcomes=[(1, FAIL_STDERR), (1, FAIL_STDERR)])
        self.assertEqual(env.start().phase, Phase.BLOCKED)
        self.assertEqual(self.runs(), [("T-1", 1, "failed"), ("T-1", 2, "failed")])

    def test_stops_that_are_not_ends(self):
        cases = {
            "timeout": ([CommandTimeout("t")], "timeout"),
            "no handoff": ([{"handoff": None, "shows": [WORKING]}], "timeout"),
            "never exits": ([{"shows": [FINISHING]}], "stop_unknown"),
        }
        for name, (behaviours, state) in cases.items():
            with self.subTest(name):
                env = self.env(*behaviours, {})
                st = env.start()
                self.assertEqual((st.phase, self.runs()), (Phase.RECONCILE, [("T-1", 1, state)]))
                for _ in range(2):  # restarting does not end it, and sends nothing
                    self.assertEqual(env.loop().run(max_steps=20).phase, Phase.RECONCILE)
                self.assertEqual((len(env.worker.specs), self.runs()), (1, [("T-1", 1, state)]))
                env.loop().reset("Orca에서 Worker 종료 확인")
                self.assertEqual(self.runs(), [("T-1", 1, "cancelled")])
                self.assertEqual(env.loop().run(max_steps=200).phase, Phase.APPROVAL_PENDING)
                self.assertEqual(self.runs()[1], ("T-1", 2, "approval_pending"))

    def test_stop_command(self):
        env = self.waiting()
        env.loop().stop("그만")
        self.assertEqual(self.runs(), [("T-1", 1, "stop_unknown")])
        env = self.env()
        env.start()
        self.assertEqual(env.loop().stop("그만").phase, Phase.STOPPED)
        self.assertEqual(self.runs(), [("T-1", 1, "cancelled")])

    def test_failed_save_changes_neither_the_run_nor_the_loop_state(self):
        env = self.env()
        env.start()
        before = (self.runs(), select_backend(env.home).read())
        with mock.patch.object(loop_state, "check_saved_state", side_effect=RuntimeError("디스크 오류")):
            with self.assertRaises(RuntimeError):
                env.loop().approve("확인")
        self.assertEqual((self.runs(), select_backend(env.home).read()), before)
        env.loop().approve("확인")
        self.assertEqual(self.runs(), [("T-1", 1, "succeeded")])

    def test_approve_needs_the_run_to_wait_for_it(self):
        env = self.env()
        env.start()
        self.change("UPDATE runs SET state = 'reconcile'")
        with self.assertRaises(LoopRefused):
            env.loop().approve("확인")
        self.assertEqual(self.runs(), [("T-1", 1, "reconcile")])


class RestartTest(StoreLoopCase):
    def assert_held(self, env, sent=1):
        st = env.loop().run(max_steps=20)
        self.assertEqual(st.phase, Phase.RECONCILE)
        self.assertEqual(len(env.worker.specs), sent)
        self.assertEqual(env.checks.calls, [])
        return st

    def test_confirmed_worker_goes_on_with_one_question(self):
        env = self.waiting(WORKING, EXITED)
        before = self.asked(env)
        env.loop().run(max_steps=1)
        self.assertEqual(self.asked(env), before + 1)  # the recovery's answer is the first observation
        self.assertEqual(env.loop().run(max_steps=20).phase, Phase.APPROVAL_PENDING)
        self.assertEqual(len(env.worker.specs), 1)

    def test_orca_answers_for_another_run(self):
        for field, value in (("runId", "run_ffffffffffff"), ("dispatchId", "d-other")):
            with self.subTest(field=field):
                env = self.waiting()
                env.orca.shows["d-1"] = [{**EXITED, field: value}]
                st = self.assert_held(env)
                self.assertIn(st.attempt, st.message)
                self.assertEqual(self.runs(), [("T-1", 1, "reconcile")])

    def test_orca_does_not_answer(self):
        env = self.waiting()
        env.orca.run = mock.Mock(side_effect=CommandTimeout("t"))
        self.assert_held(env)
        self.assertEqual(self.runs(), [("T-1", 1, "reconcile")])

    def test_store_and_loop_state_disagree(self):
        for name, sql in (("ids", "UPDATE runs SET dispatch_id = 'd-9'"), ("state", "UPDATE runs SET state = 'verifying'"),
                          ("no run", "DELETE FROM runs")):
            with self.subTest(name):
                env = self.waiting()
                before = self.asked(env)
                self.change(sql)
                self.assert_held(env)
                self.assertEqual(self.asked(env), before)
                self.assertEqual([state for *_, state in self.runs()], [] if name == "no run" else ["reconcile"])

    def test_active_run_the_loop_does_not_know(self):
        env = self.env({})
        env.loop().start(env.session())
        self.change("INSERT INTO tasks (id, title) VALUES ('T-2', 't')")
        self.change("INSERT INTO runs (id, task_id, attempt, state, dispatch_id) VALUES ('R-x', 'T-2', 1, 'running', 'd-7')")
        st = self.assert_held(env, sent=0)
        self.assertIn("R-x", st.message)
        self.assertEqual(env.loop().reset("Orca에서 확인").phase, Phase.IDLE)
        self.assertEqual(self.runs(), [("T-2", 1, "cancelled")])
        self.assertEqual(env.loop().run(max_steps=200).phase, Phase.APPROVAL_PENDING)

    def crash_while(self, env, target, name, when):
        real = getattr(target, name)

        def stop(*args, **kw):
            if when(*args, **kw):
                raise Crash
            return real(*args, **kw)

        with mock.patch.object(target, name, stop), self.assertRaises(Crash):
            env.loop().run(max_steps=200)

    def test_crash_while_sending(self):
        env = self.env({})
        env.loop().start(env.session())

        def crash(args):
            raise Crash

        loop = env.loop()
        loop.send = crash
        with self.assertRaises(Crash):
            loop.run(max_steps=5)
        self.assertEqual(self.runs(), [("T-1", 1, "dispatching")])
        self.assert_held(env, sent=0)
        self.assertEqual(self.runs(), [("T-1", 1, "reconcile")])

    def test_crash_after_assignment_before_the_intent(self):
        env = self.env({})
        env.loop().start(env.session())
        self.crash_while(env, RunLedger, "dispatch", lambda *a, **k: True)
        self.assertEqual(self.runs(), [("T-1", 1, "prepared")])
        self.assertEqual(env.worker.specs, [])
        # no intent to send was stored, so the next run assigns the task again and sends once
        self.assertEqual(env.loop().run(max_steps=200).phase, Phase.APPROVAL_PENDING)
        self.assertEqual(self.runs(), [("T-1", 1, "cancelled"), ("T-1", 2, "approval_pending")])
        self.assertEqual(len(env.worker.specs), 1)

    def test_crash_between_a_failed_check_and_the_second_round(self):
        env = self.env({}, {}, outcomes=[(1, FAIL_STDERR), (0, OK_STDERR)])
        env.loop().start(env.session())
        self.crash_while(env, RunLedger, "claim", lambda *a, **k: len(env.worker.specs) == 1)
        self.assertEqual(self.runs(), [("T-1", 1, "failed")])
        st = env.loop().run(max_steps=20)
        self.assertEqual((st.phase, len(env.worker.specs)), (Phase.RECONCILE, 1))

    def test_answer_that_cannot_be_stored(self):
        env = self.env({}, {})
        env.loop().start(env.session())
        real = RunLedger._record_answer
        with mock.patch.object(RunLedger, "_record_answer", side_effect=sqlite3.OperationalError("disk I/O error")):
            st = env.loop().run(max_steps=20)
        self.assertIs(RunLedger._record_answer, real)
        self.assertEqual((st.phase, st.dispatch_id, len(env.worker.specs)), (Phase.RECONCILE, None, 1))
        self.assertEqual(self.runs(), [("T-1", 1, "reconcile")])
        self.assertEqual(env.loop().run(max_steps=20).phase, Phase.RECONCILE)
        self.assertEqual(len(env.worker.specs), 1)


class OneStartPerTaskTest(StoreLoopCase):
    def test_renamed_results_file_does_not_start_the_task_again(self):
        env = self.env({"handoff": None, "shows": [WORKING]}, {})
        env.loop().start(env.session())
        env.loop().run(max_steps=2)
        # the loop state forgets the task and the JSON records are gone; the store still knows the run
        for path in env.results.parent.glob("results*"):
            path.unlink()
        self.change("DELETE FROM documents WHERE kind = 'loop-state'")
        env.results = env.results.with_name("other.json")
        env.loop().start(env.session())
        st = env.loop().run(max_steps=20)
        self.assertEqual((st.phase, len(env.worker.specs)), (Phase.RECONCILE, 1))
        self.assertEqual(self.runs(), [("T-1", 1, "reconcile")])

    def test_unfinished_record_of_another_results_file(self):
        env = self.env({}, {})
        old = env.repo / "old.handoff.json"
        old.write_bytes(b"{")
        (env.repo / ".git" / "info" / "exclude").write_text("*.handoff.json\n", encoding="utf-8")
        st = env.start()
        self.assertEqual((st.phase, env.worker.specs, self.runs()), (Phase.RECONCILE, [], []))
        self.assertIn("old.handoff.json", st.message)
        self.assertEqual(old.read_bytes(), b"{")
        attempts, _ = read_attempts(env.results)
        self.assertNotEqual(getattr(attempts[-1].state, "value", attempts[-1].state), "running")  # its claim was closed

    def test_second_loop_cannot_open_the_store(self):
        env = self.waiting()
        with open_store(self.db), self.assertRaises(StateError):
            env.loop().run(max_steps=1)
        self.assertEqual(len(env.worker.specs), 1)


class JsonBackendTest(unittest.TestCase):
    def test_no_store_is_created_or_used(self):
        env = Env(self, behaviours=[{}])
        with mock.patch("orca_orchestrator.store.runs.RunLedger.__init__", side_effect=AssertionError("used")):
            self.assertEqual(env.start().phase, Phase.APPROVAL_PENDING)
            env.loop().approve("확인")
        self.assertEqual(list(env.home.glob("store.db*")), [])


if __name__ == "__main__":
    unittest.main()
