"""Runs in the store (M3-3): allowed and refused transitions, a process killed before COMMIT, one active
run per task, one send per dispatch command, and recovery after a restart."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from pathlib import Path

from orca_orchestrator.orca.errors import OutcomeUnknownError
from orca_orchestrator.orca.runner import CommandTimeout
from orca_orchestrator.orca.workers import StartDisposition, WorkerObservation, parse_worker_start
from orca_orchestrator.store import ReceiptConflictError, open_store
from orca_orchestrator.store.runs import (
    HELD_STATES,
    TRANSITIONS,
    DispatchRefused,
    Expected,
    RunError,
    RunLedger,
    TransitionRefused,
)
from orca_orchestrator.store.schema import ACTIVE_RUN_STATES, MIGRATIONS, TERMINAL_RUN_STATES

from test_store_schema import CHILD_TIMEOUT, child_env
from test_workers import FAILED_START, NOW, READY, REFUSED, UNOBSERVED, FakeSend, FakeShow, obs

ARGS = ["orchestration", "worker-start", "--spec", "x"]
DISPATCH, ORCA_RUN = "example-dispatch-01", "run_0123456789ab"
ALL_STATES = ACTIVE_RUN_STATES + TERMINAL_RUN_STATES


def seen(state="ready", liveness="live", terminal="active", dispatch=DISPATCH, run=ORCA_RUN):
    return WorkerObservation(dispatch, state, "working", liveness, terminal, run_id=run)


class LedgerTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "store.db"
        self.ledger = self.reopen()

    def reopen(self) -> RunLedger:
        """What a new process sees: another store object, and no claims."""

        if hasattr(self, "ledger"):
            self.ledger.store.close()
        store = open_store(self.db)
        self.addCleanup(store.close)
        self.ledger = RunLedger(store, now=lambda: NOW)
        return self.ledger

    def claim(self, task="T-1", **kw):
        return self.ledger.claim(task, worker="orca-worker:claude", **kw)

    def send(self, claim, answer=READY, args=ARGS):
        sender = answer if callable(answer) else FakeSend(answer)
        return claim.dispatch(args, lambda: parse_worker_start(sender(args)))

    def running(self, task="T-1") -> str:
        claim = self.claim(task)
        self.send(claim)
        claim.close()
        return claim.run_id

    def put(self, state: str, *, proof=False) -> str:
        """A run placed in ``state`` directly, with or without Orca's proof that its Worker ended."""

        with self.ledger.unit() as tx:
            tx.execute("DELETE FROM runs")
            tx.execute("INSERT OR IGNORE INTO tasks (id, title) VALUES ('T-1', 't')")
            tx.execute("INSERT INTO runs (id, task_id, attempt, state, dispatch_id, orca_run) "
                       "VALUES ('R', 'T-1', 1, ?, ?, ?)", (state, DISPATCH, ORCA_RUN))
            if proof:
                tx.execute("INSERT INTO run_observations (run_id, state, exit_json) VALUES ('R', 'exited', ?)", (json.dumps(
                    {"run": "R", "dispatch_id": DISPATCH, "orca_run": ORCA_RUN, "settled": "succeeded",
                     "liveness": "exited", "terminal": "released"}),))
        return "R"

    def stored(self):
        rows = self.ledger.store.query("SELECT state, ended_at FROM runs WHERE id = 'R'")
        return tuple(rows[0]), self.ledger.events("R")


class TransitionTableTest(LedgerTestCase):
    def test_table_covers_every_state_and_ends_are_final(self):
        self.assertEqual(set(TRANSITIONS), set(ALL_STATES))
        for state, following in TRANSITIONS.items():
            self.assertLessEqual(following, set(ALL_STATES), state)
            self.assertNotIn(state, following)
            self.assertEqual(not following, state in TERMINAL_RUN_STATES, state)

    def test_every_allowed_transition_is_recorded(self):
        for state, following in TRANSITIONS.items():
            for to in sorted(following):
                with self.subTest(transition=f"{state} → {to}"):
                    self.put(state, proof=True)
                    run = self.ledger.transition("R", to, "시험", person="Orca에서 확인")
                    self.assertEqual(run.state, to)
                    (now, ended), events = self.stored()
                    self.assertEqual((now, ended is not None), (to, to in TERMINAL_RUN_STATES))
                    self.assertEqual(events, [("transition", {"from": state, "to": to, "reason": "시험",
                                                              "person": "Orca에서 확인"})])

    def test_every_other_transition_is_refused_and_not_recorded(self):
        for state in ALL_STATES:
            for to in (*ALL_STATES, "paused"):
                if to in TRANSITIONS[state]:
                    continue
                with self.subTest(transition=f"{state} → {to}"):
                    self.put(state, proof=True)
                    before = self.stored()
                    with self.assertRaises(TransitionRefused) as raised:
                        self.ledger.transition("R", to, "시험", person="확인")
                    self.assertEqual((raised.exception.state, raised.exception.to), (state, to))
                    self.assertEqual(self.stored(), before)

    def test_refusal_inside_a_larger_transaction_undoes_all_of_it(self):
        self.put("dispatching")
        with self.assertRaises(TransitionRefused):
            with self.ledger.unit():
                self.ledger.transition("R", "running", "시작됨")
                self.ledger.transition("R", "succeeded", "검증 없이")
        self.assertEqual(self.stored(), (("dispatching", None), []))

    def test_events_are_numbered_in_order(self):
        run_id = self.running()
        self.ledger.observe(run_id, FakeShow(seen("succeeded", "exited", "released")))
        for to in ("verifying", "approval_pending", "succeeded"):
            self.ledger.transition(run_id, to, "시험")
        rows = self.ledger.store.query("SELECT seq, kind FROM run_events WHERE run_id = ? ORDER BY id", (run_id,))
        self.assertEqual([r["seq"] for r in rows], list(range(1, len(rows) + 1)))
        steps = [(p["from"], p["to"]) for kind, p in self.ledger.events(run_id) if kind == "transition"]
        self.assertEqual(steps, [("prepared", "dispatching"), ("dispatching", "running"), ("running", "verifying"),
                                 ("verifying", "approval_pending"), ("approval_pending", "succeeded")])

    def test_unknown_run(self):
        with self.assertRaises(RunError):
            self.ledger.transition("R-none", "running", "시험")


class HeldStatesTest(LedgerTestCase):
    """timeout, lost and stop_unknown are not ends (PRD §05)."""

    def test_they_are_active_states(self):
        self.assertEqual(HELD_STATES, {"timeout", "lost", "stop_unknown"})
        self.assertLessEqual(HELD_STATES, set(ACTIVE_RUN_STATES))
        self.assertFalse(HELD_STATES & set(TERMINAL_RUN_STATES))

    def test_task_stays_taken_until_a_person_confirms(self):
        for state in sorted(HELD_STATES):
            with self.subTest(state=state):
                self.put(state, proof=True)  # even Orca's own answer does not release it
                self.assertIsNone(self.stored()[0][1])
                with self.assertRaises(DispatchRefused) as raised:
                    self.claim()
                self.assertEqual(raised.exception.kind, DispatchRefused.UNRESOLVED)
                with self.assertRaises(sqlite3.IntegrityError):  # and the database refuses a second run by itself
                    with self.ledger.unit() as tx:
                        tx.execute("INSERT INTO runs (id, task_id, attempt, state) VALUES ('R-2', 'T-1', 2, 'prepared')")
                for to in TRANSITIONS[state]:
                    for person in (None, "", "  "):
                        with self.assertRaises(TransitionRefused):
                            self.ledger.transition("R", to, "시험", person=person)
                with self.assertRaises(RunError):
                    self.ledger.confirm_stopped("R", " ")
                self.assertEqual(self.ledger.confirm_stopped("R", "Orca에서 종료 확인").state, "cancelled")
                claim = self.claim()
                self.assertEqual(self.ledger.get(claim.run_id).attempt, 2)
                claim.close()

    def test_worker_start_answers(self):
        for answer, state in ((CommandTimeout("x"), "timeout"), (FAILED_START, "lost"), (UNOBSERVED, "lost"),
                              (REFUSED, "failed"), (READY, "running")):
            with self.subTest(state=state):
                task = f"T-{state}-{answer.__class__.__name__}-{id(answer)}"
                claim = self.claim(task)
                self.send(claim, answer)
                claim.close()
                self.assertEqual(self.ledger.get(claim.run_id).state, state)
                if state == "failed":  # Orca recorded no Dispatch: the task is free
                    self.claim(task).close()
                else:
                    with self.assertRaises(DispatchRefused):
                        self.claim(task)

    def test_end_of_a_worker_needs_proof_or_a_person(self):
        for state, to in (("running", "verifying"), ("running", "blocked"), ("running", "cancelled"),
                          ("reconcile", "cancelled"), ("reconcile", "failed"), ("verifying", "cancelled")):
            with self.subTest(transition=f"{state} → {to}"):
                self.put(state)
                with self.assertRaises(TransitionRefused):
                    self.ledger.transition("R", to, "시험")
                self.assertEqual(self.ledger.transition("R", to, "시험", person="확인").state, to)


# The child writes a transition, an event, a receipt and more pages than SQLite keeps in memory, then waits
# to be killed before COMMIT.
KILLED_BEFORE_COMMIT = textwrap.dedent(
    """
    import sys
    from orca_orchestrator.store import open_store
    from orca_orchestrator.store.runs import RunLedger

    ledger = RunLedger(open_store(sys.argv[1]))
    with ledger.store.write() as tx:
        tx.execute("PRAGMA cache_size = 1")
        ledger.store.record_command("dispatch", sys.argv[2], "sha256:x")
        ledger.transition(sys.argv[2], "dispatching", "kill")
        for n in range(200):
            tx.execute("INSERT INTO requirements (id, title) VALUES (?, ?)", (f"big-{n}", "x" * 20000))
        print("uncommitted", ledger.get(sys.argv[2]).state, flush=True)
        sys.stdin.readline()
    print("committed", flush=True)
    """
)


class KilledProcessTest(LedgerTestCase):
    def run_child(self, run_id: str, *, kill: bool) -> str:
        child = subprocess.Popen([sys.executable, "-c", KILLED_BEFORE_COMMIT, str(self.db), run_id],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 env=child_env())
        try:
            line = child.stdout.readline().strip()
            self.assertEqual(line, "uncommitted dispatching", child.stderr.read() if child.poll() is not None else "")
            if kill:
                child.kill()
            return child.communicate(None if kill else "\n", timeout=CHILD_TIMEOUT)[0].strip()
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate()

    def content(self):
        query = self.ledger.store.query
        return (self.ledger.get("R").state, self.ledger.events("R"),
                query("SELECT count(*) FROM command_receipts")[0][0], query("SELECT count(*) FROM requirements")[0][0])

    def test_killed_before_commit_leaves_the_previous_state(self):
        self.put("prepared")
        before = self.content()
        self.ledger.store.close()
        self.assertEqual(self.run_child("R", kill=True), "")
        self.assertGreater(Path(f"{self.db}-wal").stat().st_size, 1_000_000)  # it had reached the disk, uncommitted
        self.reopen()
        self.assertEqual(self.content(), before)
        self.assertEqual(self.ledger.store.query("PRAGMA integrity_check")[0][0], "ok")

    def test_the_same_child_left_alone_commits(self):
        self.put("prepared")
        self.ledger.store.close()
        self.assertEqual(self.run_child("R", kill=False), "committed")
        self.reopen()
        state, events, receipts, rows = self.content()
        self.assertEqual((state, len(events), receipts, rows), ("dispatching", 1, 1, 200))


class SingleAssignmentTest(LedgerTestCase):
    def test_concurrent_writers_get_one_run(self):
        """Past the writer lock: raw connections race for the same task, and the index lets one through."""

        self.claim("T-other").close()
        with self.ledger.unit() as tx:
            tx.execute("INSERT INTO tasks (id, title) VALUES ('T-1', 't')")
        barrier, results = threading.Barrier(8), []

        def assign(n):
            conn = sqlite3.connect(self.db, timeout=30, isolation_level=None)
            try:
                barrier.wait(30)
                conn.execute("INSERT INTO runs (id, task_id, attempt, state) VALUES (?, 'T-1', ?, 'dispatching')",
                             (f"R-{n}", n + 1))
                results.append("assigned")
            except sqlite3.IntegrityError:
                results.append("refused")
            finally:
                conn.close()

        threads = [threading.Thread(target=assign, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual(sorted(results), ["assigned"] + ["refused"] * 7)
        self.assertEqual(len([r for r in self.ledger.active() if r.task_id == "T-1"]), 1)
        with self.assertRaises(DispatchRefused):
            self.claim()

    def test_claim_in_one_process(self):
        first = self.claim()
        with self.assertRaises(DispatchRefused) as raised:
            self.claim()
        self.assertEqual(raised.exception.kind, DispatchRefused.BUSY)
        self.claim("T-2").close()
        first.close()  # never sent
        self.assertEqual(self.ledger.get(first.run_id).state, "cancelled")
        self.claim().close()

    def test_proven_exit_releases_the_task(self):
        run_id = self.running()
        with self.assertRaises(DispatchRefused):
            self.claim()
        self.assertTrue(self.ledger.observe(run_id, FakeShow(seen("failed", "exited", "released"))).applied)
        self.claim().close()
        self.assertEqual(self.ledger.get(run_id).state, "cancelled")


class DispatchOnceTest(LedgerTestCase):
    def test_same_command_again_returns_the_stored_answer(self):
        sender = FakeSend(READY)
        claim = self.claim()
        first = self.send(claim, sender)
        self.assertIs(first.disposition, StartDisposition.STARTED)
        self.assertEqual(self.send(claim, sender), first)
        claim.close()
        self.reopen()  # and for another process
        again = self.ledger.dispatch(claim.run_id, ARGS, lambda: self.fail("sent again"))
        self.assertEqual((again, len(sender.sent)), (first, 1))
        rows = self.ledger.store.query("SELECT scope, command_key FROM command_receipts")
        self.assertEqual([tuple(r) for r in rows], [("dispatch", claim.run_id)])

    def test_another_command_for_the_same_run_is_refused(self):
        claim = self.claim()
        self.send(claim)
        with self.assertRaises(ReceiptConflictError):
            claim.dispatch([*ARGS, "--other"], lambda: self.fail("sent"))

    def test_command_whose_answer_was_never_stored_is_not_repeated(self):
        claim = self.claim()
        with self.assertRaises(KeyboardInterrupt):
            self.send(claim, KeyboardInterrupt())  # the process ends while worker-start is under way
        self.reopen()
        self.assertEqual(self.ledger.get(claim.run_id).state, "dispatching")
        again = self.ledger.dispatch(claim.run_id, ARGS, lambda: self.fail("sent again"))
        self.assertIs(again.disposition, StartDisposition.UNKNOWN)
        with self.assertRaises(DispatchRefused):
            self.claim()

    def test_nothing_is_sent_inside_an_open_transaction(self):
        claim = self.claim()
        with self.assertRaises(RunError):
            with self.ledger.unit():
                claim.dispatch(ARGS, lambda: self.fail("sent"))
        self.assertEqual(self.ledger.get(claim.run_id).state, "prepared")


class RecoverTest(LedgerTestCase):
    def recover(self, run_id, *answers, state="running", dispatch=DISPATCH, orca_run=ORCA_RUN):
        self.show = FakeShow(*answers)
        self.reopen()
        return self.ledger.recover(Expected(run_id, state, dispatch, orca_run), self.show)

    def test_matching_ids_confirm_the_run(self):
        run_id = self.running()
        found = self.recover(run_id, seen())
        self.assertEqual((found.confirmed.id, found.held, self.show.asked), (run_id, [], [DISPATCH]))
        self.assertEqual(self.ledger.get(run_id).state, "running")

    def test_what_cannot_be_confirmed_becomes_reconcile(self):
        lost = OutcomeUnknownError("no answer", mutation=False)
        cases = {
            "no answer": ([lost], {}),
            "another dispatch answers": ([seen(dispatch="d-other")], {}),
            "another Orca run answers": ([seen(run="run_other")], {}),
            "the answer names no Orca run": ([seen(run=None)], {}),
            "the loop remembers another dispatch": ([seen()], {"dispatch": "d-other"}),
            "the loop remembers another Orca run": ([seen()], {"orca_run": "run_other"}),
            "the loop was in another phase": ([seen()], {"state": "verifying"}),
        }
        for number, (name, (answers, kw)) in enumerate(cases.items()):
            with self.subTest(name):
                task = f"T-{number}"
                run_id = self.running(task)
                found = self.recover(run_id, *answers, **kw)
                self.assertIsNone(found.confirmed)
                self.assertEqual([run.id for run, _ in found.held], [run_id])
                self.assertEqual(self.ledger.get(run_id).state, "reconcile")
                with self.assertRaises(DispatchRefused):
                    self.claim(task)
                self.ledger.confirm_stopped(run_id, "확인")

    def test_run_the_loop_does_not_remember(self):
        run_id = self.running()
        self.reopen()
        show = FakeShow(seen())
        found = self.ledger.recover(None, show)
        self.assertEqual(([r.id for r, _ in found.held], show.asked), ([run_id], []))

    def test_never_sent_is_released_and_half_sent_is_not(self):
        self.claim("T-1")
        half = self.claim("T-2")
        with self.assertRaises(KeyboardInterrupt):
            self.send(half, KeyboardInterrupt())
        self.reopen()
        found = self.ledger.recover(None, FakeShow(seen()))
        self.assertEqual([r.task_id for r in found.released], ["T-1"])
        self.assertEqual([(r.task_id, r.state) for r, _ in found.held], [("T-2", "reconcile")])
        self.claim("T-1").close()

    def test_held_runs_are_reported_and_left_alone(self):
        for state in (*sorted(HELD_STATES), "reconcile"):
            with self.subTest(state=state):
                self.put(state)
                before = self.stored()
                found = self.recover("R", seen())
                self.assertEqual(([r.id for r, _ in found.held], self.show.asked), (["R"], []))
                self.assertEqual(self.stored(), before)

    def test_recovering_twice_changes_nothing_more(self):
        run_id = self.running()
        self.recover(run_id, seen(dispatch="d-other"))
        events = self.ledger.events(run_id)
        found = self.recover(run_id, seen())
        self.assertEqual([r.id for r, _ in found.held], [run_id])
        self.assertEqual(self.ledger.events(run_id), events)


class Version3Test(unittest.TestCase):
    def test_version_2_rows_survive_the_rebuild(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Path(tmp.name) / "store.db"
        raw = sqlite3.connect(db, isolation_level=None)
        raw.execute("PRAGMA foreign_keys = ON")
        raw.execute("BEGIN")
        for version in MIGRATIONS[:2]:
            for statement in version:
                raw.execute(statement)
        raw.execute("PRAGMA user_version = 2")
        raw.execute("INSERT INTO tasks (id, title) VALUES ('T-1', 't'), ('T-2', 't')")
        raw.execute("INSERT INTO runs (id, task_id, attempt, state, worker, position) VALUES "
                    "('R-1', 'T-1', 1, 'failed', 'w', 0), ('R-2', 'T-1', 2, 'running', 'w', 1), "
                    "('R-3', 'T-2', 1, 'succeeded', 'w', NULL)")
        for run, seq, kind, payload in (
                ("R-1", 1, "attempt", {}), ("R-1", 2, "check_run", {"run_id": "unit-1"}),
                ("R-2", 1, "attempt", {}), ("R-2", 2, "check_run", {"run_id": "dispatch:d-9", "orca_run": "run_9"})):
            raw.execute("INSERT INTO run_events (run_id, seq, kind, payload_json) VALUES (?, ?, ?, ?)",
                        (run, seq, kind, json.dumps(payload)))
        raw.execute("INSERT INTO approvals (id, run_id, kind, decision, decided_by) VALUES ('A', 'R-3', 'k', 'approved', 'p')")
        raw.execute("INSERT INTO evidence (id, run_id, kind, location) VALUES ('E', 'R-3', 'k', 'l')")
        raw.execute("COMMIT")
        old = raw.execute("SELECT id, task_id, attempt, state, worker, started_at, position FROM runs ORDER BY id").fetchall()
        raw.close()

        with open_store(db) as store:
            self.assertEqual(store.migrations_applied, (3,))
            self.assertEqual(store.query("PRAGMA foreign_keys")[0][0], 1)
            self.assertEqual(store.query("PRAGMA foreign_key_check"), [])
            rows = store.query("SELECT id, task_id, attempt, state, worker, started_at, position FROM runs ORDER BY id")
            self.assertEqual([tuple(r) for r in rows], old)
            for table, n in (("run_events", 4), ("approvals", 1), ("evidence", 1)):  # nothing cascaded away
                self.assertEqual(store.query(f"SELECT count(*) FROM {table}")[0][0], n, table)
            ids = store.query("SELECT dispatch_id, orca_run FROM runs ORDER BY id")
            self.assertEqual([tuple(r) for r in ids], [(None, None), ("d-9", "run_9"), (None, None)])
            with self.assertRaises(sqlite3.IntegrityError):  # children still point at the rebuilt table
                with store.write() as tx:
                    tx.execute("INSERT INTO run_events (run_id, seq, kind) VALUES ('R-none', 1, 'x')")
            with store.write() as tx:
                tx.execute("DELETE FROM runs WHERE id = 'R-1'")
            self.assertEqual(store.query("SELECT count(*) FROM run_events")[0][0], 2)

    def test_failed_rebuild_leaves_version_2(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Path(tmp.name) / "store.db"
        raw = sqlite3.connect(db, isolation_level=None)  # foreign keys off: a row that breaks one
        for version in MIGRATIONS[:2]:
            for statement in version:
                raw.execute(statement)
        raw.execute("INSERT INTO runs (id, task_id, attempt, state) VALUES ('R-1', 'T-none', 1, 'failed')")
        raw.execute("PRAGMA user_version = 2")
        raw.close()
        with self.assertRaisesRegex(Exception, "foreign keys"):
            open_store(db)
        raw = sqlite3.connect(db)
        self.addCleanup(raw.close)
        self.assertEqual(raw.execute("PRAGMA user_version").fetchone()[0], 2)
        self.assertEqual(raw.execute("SELECT id FROM runs").fetchall(), [("R-1",)])
        self.assertEqual(raw.execute("SELECT count(*) FROM sqlite_master WHERE name = 'run_observations'").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
