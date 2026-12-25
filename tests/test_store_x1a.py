"""X1-A acceptance tests on the SQLite store (M3-3).

Every test keeps the class and test name it had in ``fix/dispatch-safety-x1a-r4`` (ab78ace),
so docs/m3-acceptance/x1a-tests.md maps one to one. What was a claim in ``results.handoff.json``
there is a run in ``store.db`` here: states and history are read back from SQLite, old JSON
records are compared byte for byte, and "starts" counts calls of the fake sender.
:class:`IndependentCounterexampleTest` adds IND-01 and IND-02.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unicodedata
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest import mock

from orca_orchestrator.orca.dispatch import DispatchGuard
from orca_orchestrator.orca.errors import OutcomeUnknownError
from orca_orchestrator.orca.runner import CommandLaunchError, CommandTimeout
from orca_orchestrator.orca.workers import StartDisposition, parse_worker_start, worker_start_args
from orca_orchestrator.snapshot_document import snapshot_document
from orca_orchestrator.store import StoreError, WriterLockedError, lock_path_for, open_store
from orca_orchestrator.store import store as store_module
from orca_orchestrator.store.importer import import_home
from orca_orchestrator.store.runs import DispatchRefused, RunError, RunLedger
from orca_orchestrator.tasks.contract import RESULTS_SCHEMA
from orca_orchestrator.tasks.flow import FLOW_SCHEMA, run_flow
from orca_orchestrator.tasks.locks import hold
from orca_orchestrator.tasks.paths import flow_status_path, handoff_path, run_lock_path
from orca_orchestrator.tasks.source import FileTaskSource
from orca_orchestrator.tasks.worker_runs import WorkerProbe, observe_runs, record_worker_start
from orca_orchestrator.tui.demo import demo_adapter
from orca_orchestrator.tui.snapshot import collect_snapshot

from test_workers import NOW, READY, REQUEST, FakeSend, FakeShow, Workspace, chain_plan, reply, send_worker, take
from test_workers import obs as unnamed_obs

LEGACY = Path(__file__).resolve().parent / "fixtures" / "x1a_r3_legacy"
CANARY = "SYNTH_CANARY_7Q"
EMPTY = {"schema": RESULTS_SCHEMA, "results": []}
ARGS = worker_start_args(REQUEST)


def obs(*args, **kw):
    """Like Orca's concise reply, the answer names the Orca Run; one that does not is refused (Review r1)."""

    return replace(unnamed_obs(*args, **kw), run_id=REQUEST.run_id)


EXITED = obs("succeeded", "exited")
LIVE = obs("working", "live")
BARRIER_SECONDS = 60


def start_with(send):
    return lambda: parse_worker_start(send(ARGS), expected_run=REQUEST.run_id)


@contextmanager
def opened(db: Path, **kw):
    with open_store(db, **kw) as store:
        yield RunLedger(store, now=lambda: NOW)


def send_run(db: Path, send, task_id="T-1", *, cut=False, repo=None, results=None, show=None):
    """One session on the store: take the task, send one Worker start, end (or die, if ``cut``)."""

    with opened(db) as ledger:
        claim = ledger.claim(task_id, worker="orca-worker:claude", repo=repo, results=results, show=show)
        receipt = claim.dispatch(ARGS, start_with(send))
        if not cut:
            claim.close()
        return receipt


def last_run(db: Path, task_id="T-1"):
    """The task's newest run, read back through a read-only connection."""

    with open_store(db, readonly=True) as store:
        rows = store.query("SELECT r.*, o.state AS seen, o.failed, o.last_state, o.observed_at, o.text AS seen_text "
                           "FROM runs r LEFT JOIN run_observations o ON o.run_id = r.id "
                           "WHERE r.task_id = ? ORDER BY r.attempt", (task_id,))
    return rows[-1] if rows else None


def count(db: Path, table: str) -> int:
    with open_store(db, readonly=True) as store:
        return store.query(f"SELECT count(*) FROM {table}")[0][0]


def broken_commit(store, *, after=False, error=None):
    """COMMIT fails: before it takes effect, or (``after``) once the data is stored but unacknowledged."""

    real = store._end

    def end(conn, statement):
        if statement != "COMMIT":
            return real(conn, statement)
        if after:
            real(conn, statement)
        raise error or sqlite3.OperationalError("synthetic disk I/O error")

    return mock.patch.object(store, "_end", side_effect=end)


def public_text(ws) -> tuple[dict, str]:
    adapter, _ = demo_adapter()
    doc = snapshot_document(collect_snapshot(adapter, DispatchGuard(), tasks=FileTaskSource(ws.plan, ws.results, ws.root)))
    return doc, json.dumps(doc, ensure_ascii=False)


def junction(link: Path, target: Path) -> None:
    import _winapi

    _winapi.CreateJunction(str(target), str(link))


def owner(db, entered, release, starts):
    """Another process: sends once and stays in the send until it is released."""

    def send(args):
        with starts.get_lock():
            starts.value += 1
        entered.set()
        if not release.wait(BARRIER_SECONDS):
            raise TimeoutError("fake sender barrier")
        return READY

    send_run(Path(db), send)


class StoreTestCase(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace(self, plan=chain_plan(), results=EMPTY)
        self.home = self.folder()
        self.db = self.home / "store.db"
        self.sender = FakeSend(READY)

    def folder(self) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name).resolve()

    def ledger(self, **kw) -> RunLedger:
        store = open_store(self.db, **kw)
        self.addCleanup(store.close)
        return RunLedger(store, now=lambda: NOW)

    def claim(self, ledger, task_id="T-1", **kw):
        return ledger.claim(task_id, worker="orca-worker:claude", **kw)

    @contextmanager
    def competing_owner(self):
        """``owner`` in a spawned process, inside its send; yields the shared start counter."""

        ctx = multiprocessing.get_context("spawn")
        entered, release, starts = ctx.Event(), ctx.Event(), ctx.Value("i", 0)
        proc = ctx.Process(target=owner, args=(str(self.db), entered, release, starts))
        proc.start()
        try:
            self.assertTrue(entered.wait(BARRIER_SECONDS))
            yield starts
        finally:
            release.set()
            proc.join(BARRIER_SECONDS)
        self.assertEqual(proc.exitcode, 0)


class DispatchRecordingTest(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.runs = self.ledger()
        self.store = self.runs.store

    def assert_refused_start(self, claim, error=DispatchRefused):
        with self.assertRaises(error):
            claim.dispatch(ARGS, start_with(self.sender))
        self.assertEqual(self.sender.sent, [])

    def assert_not_sent(self, claim, state="prepared"):
        self.assertEqual(last_run(self.db)["state"], state)
        self.assertEqual(count(self.db, "command_receipts"), 0)
        self.assertNotIn("transition", [kind for kind, _ in self.runs.events(claim.run_id)])

    def test_claim_creation_write_error_blocks_send(self):
        with broken_commit(self.store), self.assertRaises(DispatchRefused) as raised:
            self.claim(self.runs)
        self.assertEqual(raised.exception.kind, DispatchRefused.STORAGE)
        self.assertIsNone(last_run(self.db))
        self.assertEqual(self.sender.sent, [])
        self.claim(self.runs).close()  # the failed claim does not hold the task

    def test_required_update_error_blocks_send(self):
        with self.store.write() as tx:
            tx.execute("CREATE TRIGGER broken BEFORE UPDATE OF state ON runs "
                       "BEGIN SELECT RAISE(ABORT, 'synthetic update error'); END")
        claim = self.claim(self.runs)
        self.assert_refused_start(claim)
        self.assert_not_sent(claim)
        with self.store.write() as tx:
            tx.execute("DROP TRIGGER broken")
        claim.close()
        self.assertEqual(last_run(self.db)["state"], "cancelled")

    def test_atomic_file_replace_error_blocks_send(self):
        claim = self.claim(self.runs)

        def intent_on_a_full_disk(record):  # a real SQLITE_FULL in the middle of the transaction
            with self.store.write() as tx:
                record()
                pages = tx.query("PRAGMA page_count")[0][0]
                tx.execute(f"PRAGMA max_page_count = {pages}")
                tx.execute("INSERT INTO run_events (run_id, seq, kind, payload_json) VALUES (?, 99, 'x', ?)",
                           (claim.run_id, json.dumps("x" * 1_000_000)))

        with self.assertRaises(DispatchRefused) as raised:
            claim.dispatch(ARGS, start_with(self.sender), intent=intent_on_a_full_disk)
        self.assertIn("full", raised.exception.detail)
        self.assertEqual(self.sender.sent, [])
        self.assert_not_sent(claim)

    def test_fsync_error_blocks_send(self):
        claim = self.claim(self.runs)
        with broken_commit(self.store):
            self.assert_refused_start(claim)
        self.assert_not_sent(claim)

    def test_handoff_lock_contention_blocks_send(self):
        self.store.close()
        runs = self.ledger(busy_timeout_ms=0)
        claim = self.claim(runs)
        other = sqlite3.connect(self.db, isolation_level=None)  # a writer that ignores store.db.writer.lock
        try:
            other.execute("BEGIN IMMEDIATE")
            self.assert_refused_start(claim)
        finally:
            other.rollback()
            other.close()
        self.runs = runs
        self.assert_not_sent(claim)

    def test_corrupt_record_is_not_replaced(self):
        self.claim(self.runs).close()
        self.store.close()
        for corrupt in (b"{", b"", b"\x00", b"SQLite format 3\x00" + bytes(83), b"\xff" * 5000):
            with self.subTest(size=len(corrupt), prefix=corrupt[:1]):
                sender = FakeSend(READY)
                self.db.write_bytes(corrupt)
                with self.assertRaises(StoreError):
                    send_run(self.db, sender)
                self.assertEqual(self.db.read_bytes(), corrupt)
                self.assertEqual(sender.sent, [])

    def test_truncated_store_is_refused_before_sqlite_and_can_be_restored(self):
        self.claim(self.runs).close()
        self.store.close()
        original = self.db.read_bytes()
        for size in (0, 1, 2, 99):
            self.db.write_bytes(original[:size])
            for readonly in (False, True):
                with self.subTest(size=size, readonly=readonly), mock.patch.object(
                    sqlite3, "connect", side_effect=AssertionError("truncated store reached SQLite")
                ):
                    with self.assertRaises(StoreError):
                        open_store(self.db, readonly=readonly)
                    self.assertEqual(self.db.read_bytes(), original[:size])

        # A rejected writer must give back its lock. Restoring the original keeps the claim.
        self.db.write_bytes(original)
        with open_store(self.db) as store:
            self.assertEqual(store.migrations_applied, ())
            self.assertEqual(store.query("SELECT count(*) FROM runs")[0][0], 1)

    def test_truncation_during_writer_lock_acquisition_blocks_dispatch(self):
        self.store.close()
        acquire = store_module.WriterLock.acquire

        def truncate_then_lock(lock):
            self.db.write_bytes(b"")
            acquire(lock)

        with mock.patch.object(store_module.WriterLock, "acquire", truncate_then_lock):
            with self.assertRaises(StoreError):
                send_run(self.db, self.sender)
        self.assertEqual(self.db.read_bytes(), b"")
        self.assertEqual(self.sender.sent, [])

    def test_missing_attempt_is_not_recreated_by_start(self):
        claim = self.claim(self.runs)
        with self.store.write() as tx:
            tx.execute("DELETE FROM runs")
        self.assert_refused_start(claim, RunError)
        self.assertEqual((count(self.db, "runs"), count(self.db, "command_receipts")), (0, 0))

    def test_inaccessible_record_blocks_send(self):
        self.store.close()
        for leftover in self.home.iterdir():
            leftover.unlink()
        self.db.mkdir()  # nothing can open this as a database
        with self.assertRaises(StoreError):
            send_run(self.db, self.sender)
        self.assertEqual(self.sender.sent, [])
        self.assertEqual(list(self.db.iterdir()), [])

    def test_unconfirmed_write_blocks_send_even_when_file_was_replaced(self):
        claim = self.claim(self.runs)
        with broken_commit(self.store, after=True, error=OSError("synthetic lost storage acknowledgment")):
            self.assert_refused_start(claim)
        claim.close()
        run = last_run(self.db)
        self.assertEqual((run["state"], run["dispatch_id"], run["ended_at"]), ("dispatching", None, None))
        self.store.close()
        with opened(self.db) as runs:
            ((held, _),) = runs.recover(None, FakeShow(EXITED)).held
            self.assertEqual(held.state, "reconcile")
            with self.assertRaises(DispatchRefused) as raised:
                self.claim(runs)
        self.assertEqual(raised.exception.kind, DispatchRefused.UNRESOLVED)

    def test_write_that_cannot_be_read_back_blocks_send(self):
        claim = self.claim(self.runs)
        with self.assertRaises(DispatchRefused):  # the write reports success, the run says otherwise
            claim.dispatch(ARGS, start_with(self.sender), intent=lambda record: None)
        self.assertEqual(self.sender.sent, [])
        self.assert_not_sent(claim)

    def test_released_claim_cannot_send(self):
        claim = self.claim(self.runs)
        claim.release()
        self.assert_refused_start(claim)
        self.assert_not_sent(claim)

    def test_same_task_has_one_active_sender(self):
        other = FakeSend(READY)
        claim = self.claim(self.runs)

        def send(argv):
            saved = last_run(self.db)  # already committed while the send runs
            self.assertEqual((saved["id"], saved["state"], saved["dispatch_id"], saved["ended_at"]),
                             (claim.run_id, "dispatching", None, None))
            with self.assertRaises(DispatchRefused) as raised:
                self.claim(self.runs)
            self.assertEqual(raised.exception.kind, DispatchRefused.BUSY)
            return self.sender(argv)

        first = claim.dispatch(ARGS, start_with(send))
        again = claim.dispatch(ARGS, start_with(other))  # the same command: its stored answer
        self.assertEqual(again, first)
        self.assertEqual((len(self.sender.sent), other.sent), (1, []))

    def test_post_send_write_failure_leaves_unknown_without_replay(self):
        claim = self.claim(self.runs)
        broken = broken_commit(self.store)

        def send(argv):
            broken.start()
            return self.sender(argv)

        try:
            receipt = claim.dispatch(ARGS, start_with(send))
        finally:
            broken.stop()
        self.assertIs(receipt.disposition, StartDisposition.UNKNOWN)
        self.assertIn("저장하지 못함", receipt.text())
        self.assertIs(claim.dispatch(ARGS, start_with(self.sender)).disposition, StartDisposition.UNKNOWN)
        claim.close()
        run = last_run(self.db)
        self.assertEqual((run["state"], run["dispatch_id"]), ("dispatching", None))
        with self.assertRaises(DispatchRefused):
            self.claim(self.runs)
        self.assertEqual(len(self.sender.sent), 1)

    def test_timeout_keeps_reassignment_blocked_without_a_synthetic_id(self):
        send = FakeSend(CommandTimeout("synthetic missing response"))
        self.store.close()
        self.assertIs(send_run(self.db, send).disposition, StartDisposition.UNKNOWN)
        run = last_run(self.db)
        self.assertEqual((run["state"], run["dispatch_id"], run["ended_at"]), ("timeout", None, None))
        show = FakeShow(EXITED)
        with opened(self.db) as runs:
            self.assertFalse(runs.observe(run["id"], show).applied)
            self.assertEqual(show.asked, [])
            with self.assertRaises(DispatchRefused) as raised:
                self.claim(runs)
        self.assertEqual(raised.exception.kind, DispatchRefused.UNRESOLVED)
        self.assertEqual(len(send.sent), 1)


class ObservationOrderingTest(StoreTestCase):
    def setUp(self):
        super().setUp()
        send_run(self.db, self.sender)
        self.runs = self.ledger()
        self.run_id = last_run(self.db)["id"]

    def nested(self, newer, answer):
        """An older question whose answer arrives after a newer question was asked and answered."""

        def show(dispatch, orca_run):
            self.assertTrue(self.runs.observe(self.run_id, newer).applied)
            if isinstance(answer, BaseException):
                raise answer
            return answer

        return self.runs.observe(self.run_id, show)

    def test_late_running_failed_and_duplicate_exit_do_not_replace_exit(self):
        for number, late in enumerate((LIVE, OutcomeUnknownError("synthetic timeout", mutation=False), EXITED)):
            with self.subTest(late=number):
                if number:
                    with self.runs.store.write() as tx:
                        tx.execute("DELETE FROM run_observations")
                self.assertFalse(self.nested(FakeShow(EXITED), late).applied)
                run = last_run(self.db)
                self.assertEqual((run["seen"], run["seen_text"], run["failed"]), ("exited", EXITED.text(), 0))
                self.assertEqual((run["state"], run["ended_at"]), ("running", None))  # no outcome is guessed

    def test_same_second_newer_response_wins_without_comparing_text_or_clock(self):
        self.assertFalse(self.nested(FakeShow(obs("succeeded", "live")), LIVE).applied)
        run = last_run(self.db)
        self.assertEqual((run["seen"], run["observed_at"]), ("finishing", NOW.strftime("%Y-%m-%dT%H:%M:%SZ")))

    def test_newer_request_still_wins_when_older_response_commits_first(self):
        # asked: older, newer; answered: older, newer
        def newer(dispatch, orca_run):
            run = self.runs.get(self.run_id)
            self.assertTrue(self.runs._apply(run, 1, "running", LIVE, "first response"))
            self.assertEqual(last_run(self.db)["seen"], "running")
            return obs("succeeded", "live")

        with self.runs.unit() as tx:  # the older question is numbered 1 and still unanswered
            tx.execute("UPDATE run_observations SET requested_seq = 1")
        self.assertTrue(self.runs.observe(self.run_id, newer).applied)
        self.assertEqual(last_run(self.db)["seen"], "finishing")

    def test_clock_rollback_does_not_change_request_order(self):
        past = NOW - timedelta(hours=2)

        def show(dispatch, orca_run):
            self.runs.now = lambda: past
            self.assertTrue(self.runs.observe(self.run_id, FakeShow(obs("succeeded", "live"))).applied)
            self.runs.now = lambda: NOW
            return LIVE

        self.assertFalse(self.runs.observe(self.run_id, show).applied)
        run = last_run(self.db)
        self.assertEqual((run["seen"], run["observed_at"]), ("finishing", past.strftime("%Y-%m-%dT%H:%M:%SZ")))

    def test_old_attempt_is_ignored_and_new_attempt_can_be_running(self):
        def superseded(dispatch, orca_run):
            self.runs.confirm_stopped(self.run_id, "synthetic stop confirmation")
            claim = self.claim(self.runs)
            claim.dispatch(ARGS, start_with(FakeSend(READY)))  # reuses the fake Dispatch ID on purpose
            claim.close()
            return EXITED

        self.assertFalse(self.runs.observe(self.run_id, superseded).applied)
        new = last_run(self.db)
        self.assertNotEqual(new["id"], self.run_id)
        self.assertEqual((new["state"], new["seen"]), ("running", "running"))
        self.assertEqual(self.runs.observation(self.run_id)["state"], "running")
        self.assertEqual(self.runs.get(self.run_id).state, "cancelled")

    def test_claim_close_preserves_exit_that_was_observed_before_close(self):
        claim = self.claim(self.runs, "T-2")
        claim.dispatch(ARGS, start_with(FakeSend(READY)))
        self.assertTrue(self.runs.observe(claim.run_id, FakeShow(EXITED)).applied)
        claim.close()
        run = last_run(self.db, "T-2")
        self.assertEqual((run["seen"], run["state"], run["ended_at"]), ("exited", "running", None))

    def test_newer_query_failure_keeps_last_observation_and_blocks_reclaim(self):
        failed = FakeShow(OutcomeUnknownError("synthetic query timeout", mutation=False))
        self.assertFalse(self.nested(failed, LIVE).applied)
        run = last_run(self.db)
        self.assertEqual((run["seen"], run["failed"], run["last_state"]), ("unknown", 1, "running"))
        with self.assertRaises(DispatchRefused):
            self.claim(self.runs)


class StoreIdentityTest(StoreTestCase):
    def compete(self, aliases):
        """Starts through every spelling of the store, while another process sends and after it ended."""

        retry = FakeSend(READY)
        with self.competing_owner() as starts:
            for alias in aliases:
                with self.subTest(alias=alias), self.assertRaises(StoreError):
                    send_run(alias, retry)
        for alias in aliases:
            with self.subTest(alias=alias, owner="ended"), self.assertRaises(StoreError):
                send_run(alias, retry)
        self.assertEqual(starts.value + len(retry.sent), 1)

    def test_relative_absolute_case_separators_and_missing_legacy_name(self):
        (self.home / "sub").mkdir()
        aliases = [self.db, Path(os.path.relpath(self.db)), self.home / "sub" / ".." / self.db.name,
                   self.db.with_suffix("")]
        if os.name == "nt":
            aliases += [Path(str(self.db).upper()), Path(self.db.as_posix())]
        self.compete(aliases)

    def test_first_results_write_keeps_existing_execution_history(self):
        self.ws.results.unlink()
        send_run(self.db, self.sender, repo=self.ws.root, results=self.ws.results)
        upper = self.ws.results.with_suffix(".JSON")
        upper.write_text(json.dumps(EMPTY), "utf8")
        with self.assertRaises(DispatchRefused):
            send_run(self.db, self.sender, repo=self.ws.root, results=upper)
        self.assertEqual(len(self.sender.sent), 1)

    def test_file_symlink(self):
        alias = self.folder() / "store.db"
        open_store(self.db).close()
        try:
            alias.symlink_to(self.db)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows symlink creation privilege unavailable")
            raise
        self.compete([alias])

    @unittest.skipUnless(os.name == "nt", "Windows profile directory alias")
    def test_existing_directory_symlink_without_creation_privilege(self):
        # A standard Windows directory symlink an ordinary user can traverse; only our own
        # temporary folder is written to.
        target = Path(os.environ["ProgramData"])
        alias = Path(os.environ["PUBLIC"]).parent / "All Users"
        if not alias.is_symlink() or not alias.samefile(target):
            self.skipTest("standard directory symlink is unavailable")
        try:
            tmp = tempfile.TemporaryDirectory(prefix="orca-x1a-store-", dir=target)
        except PermissionError:
            self.skipTest("cannot create an isolated store beneath the directory symlink")
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "store.db"
        self.compete([alias / Path(tmp.name).name / "store.db"])

    @unittest.skipUnless(os.name == "nt", "Windows junction")
    def test_directory_junction(self):
        link = self.folder() / "linked"
        junction(link, self.home)
        self.addCleanup(link.rmdir)
        self.compete([link / self.db.name])

    def test_hardlinks_refused_before_start(self):
        open_store(self.db).close()
        alias = self.home / "alias.db"
        os.link(self.db, alias)
        for path in (self.db, alias):
            with self.subTest(path=path.name), self.assertRaises(StoreError):
                send_run(path, self.sender)
        self.assertEqual(self.sender.sent, [])

    def test_linked_git_worktrees_with_distinct_execution_stores(self):
        def git(*args):
            subprocess.run(["git", "-C", str(self.ws.root), "-c", "user.name=Fixture", "-c",
                            "user.email=fixture@example.invalid", *args], check=True, capture_output=True)

        git("init")
        git("add", "plan.json", "results.json")
        git("commit", "-m", "fixture")
        linked = self.folder() / "linked"
        git("worktree", "add", "--detach", str(linked))
        other_db = self.folder() / "store.db"
        for db, repo in ((self.db, self.ws.root), (other_db, linked)):
            send_run(db, self.sender, repo=repo, results=repo / "results.json")
            with self.assertRaises(DispatchRefused):
                send_run(db, self.sender, repo=repo, results=repo / "results.json")
        self.assertEqual(len(self.sender.sent), 2)
        self.assertNotEqual(last_run(self.db)["id"], last_run(other_db)["id"])


class LifecycleAndDisclosureTest(StoreTestCase):
    def test_legacy_record_is_readable_and_needs_fresh_exit_evidence(self):
        # the JSON record says "exited" the way builds before X1-A wrote it: without bound evidence
        send_worker(self.ws, self.sender)
        observe_runs(self.ws.results, WorkerProbe(FakeShow(EXITED)))
        record = handoff_path(self.ws.results)
        before = record.read_bytes()
        self.assertIn(b'"exited"', before)
        session = {"session_id": "ls-x1a", "approved_at": "2026-12-01T00:00:00Z", "note": "", "provider": "claude",
                   "plan": str(self.ws.plan), "results": str(self.ws.results), "repo": str(self.ws.root),
                   "max_tasks": 1, "max_minutes": 1}
        (self.home / "loop-state.json").write_text(json.dumps(
            {"schema": "orca-orchestrator/loop-state@1", "phase": "idle", "session": session}), "utf8")
        import_home(self.home)
        run = last_run(self.db)
        self.assertEqual((run["state"], run["dispatch_id"], run["orca_run"]),
                         ("reconcile", "example-dispatch-01", "run_0123456789ab"))
        with self.assertRaises(DispatchRefused):
            send_run(self.db, self.sender)
        self.assertEqual((record.read_bytes(), len(self.sender.sent)), (before, 1))
        with opened(self.db) as runs:
            self.assertTrue(runs.observe(run["id"], FakeShow(EXITED)).applied)
        send_run(self.db, self.sender)
        self.assertEqual((record.read_bytes(), len(self.sender.sent)), (before, 2))

    def test_proof_is_bound_to_attempt_dispatch_and_orca_run(self):
        send_run(self.db, self.sender)
        runs = self.ledger()
        run_id = last_run(self.db)["id"]
        self.assertTrue(runs.observe(run_id, FakeShow(obs("stopped", "exited"))).applied)
        proof = json.loads(runs.observation(run_id)["exit_json"])
        self.assertEqual(set(proof), {"run", "dispatch_id", "orca_run", "settled", "terminal", "liveness"})
        for name in proof:
            with self.subTest(field=name):
                with runs.store.write() as tx:
                    tx.execute("UPDATE run_observations SET exit_json = ?", (json.dumps({**proof, name: "different"}),))
                with self.assertRaises(DispatchRefused):
                    self.claim(runs)
        self.assertEqual(len(self.sender.sent), 1)
        with runs.store.write() as tx:
            tx.execute("UPDATE run_observations SET exit_json = ?", (json.dumps(proof),))
        self.claim(runs).close()  # the untouched proof does release the task

    def test_incomplete_exit_is_unknown_and_retains_claim(self):
        send_run(self.db, self.sender)
        runs = self.ledger()
        run_id = last_run(self.db)["id"]
        elsewhere = obs("succeeded", "exited", dispatch="another-dispatch")
        for reply_, state in ((elsewhere, "unknown"), (obs("succeeded", None, "released"), "unknown"),
                              (obs("succeeded", "exited", "reclaimable"), "finishing"), (obs(None, "exited"), "unknown")):
            with self.subTest(reply=reply_):
                self.assertEqual(runs.observe(run_id, FakeShow(reply_)).state, state)
                self.assertIsNone(runs.observation(run_id)["exit_json"])
                with self.assertRaises(DispatchRefused):
                    self.claim(runs)
        self.assertEqual(len(self.sender.sent), 1)

    def test_terminal_proof_precedes_newer_nonterminal_for_same_generation(self):
        send_run(self.db, self.sender)
        runs = self.ledger()
        run_id = last_run(self.db)["id"]

        def delayed(dispatch, orca_run):
            self.assertIsNotNone(runs.observe(run_id, FakeShow(LIVE)).reply)
            return EXITED

        first = runs.observe(run_id, delayed)
        self.assertEqual((first.state, first.applied), ("exited", True))
        self.assertFalse(runs.observe(run_id, delayed).applied)
        self.assertEqual(last_run(self.db)["seen"], "exited")

    def test_multitask_query_reserves_at_each_read(self):
        send_run(self.db, self.sender)
        body = json.loads(READY.stdout)
        body["result"]["dispatchId"] = "fixture-second"
        send_run(self.db, FakeSend(reply(body)), "T-2")
        runs = self.ledger()
        first, second = (last_run(self.db, t)["id"] for t in ("T-1", "T-2"))

        def running(dispatch, orca_run):
            return obs("working", "live", dispatch=dispatch)

        def interleaved(dispatch, orca_run):
            if dispatch == "fixture-second":
                return obs("succeeded", "exited", dispatch=dispatch)
            for run_id in (first, second):  # a whole newer round while the first question is open
                runs.observe(run_id, running)
            return obs("working", "live", dispatch=dispatch)

        seen = {run.task_id: runs.observe(run.id, interleaved) for run in runs.active()}
        self.assertEqual({t: (s.state, s.applied) for t, s in seen.items()},
                         {"T-1": ("running", False), "T-2": ("exited", True)})
        self.assertEqual(last_run(self.db, "T-2")["seen"], "exited")

    def send_like_the_loop(self, ws, db, send):
        """The JSON record and the run, the way ``Loop._dispatch`` writes both."""

        with opened(db) as runs:
            claim = take(ws)
            run = self.claim(runs, run_id=claim.attempt_id, repo=ws.root, results=ws.results)

            def start():
                try:
                    return record_worker_start(claim, REQUEST, send)
                finally:
                    claim.close()

            run.dispatch(ARGS, start)
            run.close()

    def test_worker_errors_stay_out_of_entire_public_snapshot(self):
        marker = "SYNTHETIC_자격_42"
        detail = f"API_KEY={marker}\nBearer {marker} https://demo:{marker}@example.invalid"
        answers = (reply({"ok": False, "error": {"code": marker, "message": json.dumps([detail])}}, 1),
                   CommandLaunchError(detail))
        for answer, state in zip(answers, ("lost", "failed")):
            with self.subTest(state=state):
                ws, db = Workspace(self, plan=chain_plan()), self.folder() / "store.db"
                self.send_like_the_loop(ws, db, FakeSend(answer))
                self.assertEqual(last_run(db)["state"], state)
                self.assert_public(ws, marker)

        self.send_like_the_loop(self.ws, self.db, self.sender)

        def failed(dispatch, run):
            raise ValueError(detail) from RuntimeError(marker)

        observe_runs(self.ws.results, WorkerProbe(failed))
        with opened(self.db) as runs:
            runs.observe(last_run(self.db)["id"], failed)
        self.assertNotIn(marker, last_run(self.db)["seen_text"])
        self.assert_public(self.ws, marker)

    def assert_public(self, ws, marker):
        public, text = public_text(ws)
        self.assertEqual(public["schema"], "orca-orchestrator/snapshot@1")
        self.assertTrue(public["recovery"]["tasks"])
        self.assertNotIn(marker, text)


class StoredFlowMessageTest(StoreTestCase):
    """The public flow section never forwards a stored execution-record stop message."""

    def stored_stop(self, kind: str, message: str) -> None:
        flow_status_path(self.ws.results).write_text(json.dumps({
            "schema": FLOW_SCHEMA, "state": "stopped", "updated_at": "2026-12-01T00:00:00Z", "current": None,
            "last": {"kind": kind, "message": message, "at": "2026-12-01T00:00:00Z", "task": "T-1", "check": None},
            "verified": []}, ensure_ascii=False), "utf8")

    def test_flow_status_written_by_2d21f27_stays_local(self):
        for name in ("results.flow.json", "results.handoff.json"):  # both written by the 2d21f27 code
            shutil.copyfile(LEGACY / name.replace(".json", ".fixture.json"), self.ws.root / name)
        files = [flow_status_path(self.ws.results), handoff_path(self.ws.results)]
        stored = [f.read_bytes() for f in files]
        self.assertIn(CANARY.encode(), stored[0])
        doc, text = public_text(self.ws)
        self.assertNotIn(CANARY, text)
        self.assertNotIn("example.invalid", text)
        last = doc["flow"]["status"]["last"]
        self.assertEqual((last["kind"], last["task_id"]), ("unresolved", "T-1"))
        self.assertEqual(doc["recovery"]["tasks"][0]["state"], "check_run")
        # the same record keeps the store from starting the task under another results name
        with self.assertRaises(DispatchRefused) as raised:
            send_run(self.db, self.sender, repo=self.ws.root, results=self.ws.root / "other.json")
        self.assertNotIn(CANARY, str(raised.exception) + raised.exception.detail)
        self.assertEqual(self.sender.sent, [])
        self.assertEqual([f.read_bytes() for f in files], stored)

    def test_every_record_stop_kind_is_fixed_text(self):
        for kind in ("unresolved", "busy"):
            with self.subTest(kind=kind):
                self.stored_stop(kind, f"Bearer {CANARY} · {self.ws.root}")
                doc, text = public_text(self.ws)
                self.assertNotIn(CANARY, text)
                self.assertNotIn(str(self.ws.root), text)
                self.assertEqual(doc["flow"]["status"]["last"]["kind"], kind)

    def test_local_verification_stops_keep_their_message(self):
        message = "검증 실패 (종료 코드 1) · Ran 2 tests · FAILED (failures=1)"
        self.stored_stop("failed", message)
        self.assertEqual(public_text(self.ws)[0]["flow"]["status"]["last"]["message"], message)

    def test_stops_written_by_this_build(self):
        unknown = json.loads((LEGACY / "reply.json").read_text("utf8"))
        send_worker(self.ws, FakeSend(reply(unknown)))
        run_flow(self.ws.plan, self.ws.results, repo=self.ws.root)
        self.assertIn(CANARY, flow_status_path(self.ws.results).read_text("utf8")
                      + handoff_path(self.ws.results).read_text("utf8"))
        doc, text = public_text(self.ws)
        self.assertEqual(doc["flow"]["status"]["last"]["kind"], "unresolved")
        self.assertNotIn(CANARY, text)


class ExtensionCaseSemanticsTest(StoreTestCase):
    def test_alias_resolves_to_the_stored_spelling(self):
        open_store(self.db).close()
        alias = self.home / "STORE.DB"
        if not alias.exists():
            self.skipTest("this volume distinguishes case; see NativeIdentityTest")
        send_run(alias, self.sender)
        self.assertEqual(sorted(p.name.lower() for p in self.home.iterdir()), ["store.db", "store.db.writer.lock"])
        self.assertEqual(last_run(self.db)["dispatch_id"], "example-dispatch-01")  # one history
        self.assertTrue(lock_path_for(alias).samefile(lock_path_for(self.db)))

    def test_missing_results_file_takes_only_the_plain_spelling(self):
        with self.assertRaises(StoreError):
            send_run(self.home / "store.DB", self.sender)
        self.assertEqual((list(self.home.iterdir()), self.sender.sent), ([], []))
        send_run(self.db, self.sender)
        self.assertEqual(len(self.sender.sent), 1)


class NativeIdentityTest(StoreTestCase):
    """This machine's real file system, without simulation: run on both kinds of volume."""

    def same_file(self, alias: Path) -> bool:
        return alias.exists() and alias.samefile(self.db)

    def test_extension_case_alias(self):
        send_run(self.db, self.sender)
        alias = self.home / "store.DB"
        if self.same_file(alias):
            with open_store(self.db), self.assertRaises(WriterLockedError):
                open_store(alias)
            with self.assertRaises(DispatchRefused):
                send_run(alias, self.sender)
            self.assertEqual(len(self.sender.sent), 1)
            return
        shutil.copyfile(self.db, alias)
        if os.name == "nt":  # a case-sensitive Windows folder: both are refused, never merged
            for path in (self.db, alias):
                with self.assertRaises(StoreError):
                    open_store(path)
        else:
            with open_store(self.db), open_store(alias):
                self.assertFalse(lock_path_for(alias).samefile(lock_path_for(self.db)))

    def test_unicode_normalization_alias(self):
        self.db = self.home / unicodedata.normalize("NFC", "상태-é.db")
        alias = self.home / unicodedata.normalize("NFD", "상태-é.db")
        send_run(self.db, self.sender)
        if self.same_file(alias):
            with self.assertRaises(DispatchRefused):
                send_run(alias, self.sender)
            self.assertTrue(lock_path_for(alias).samefile(lock_path_for(self.db)))
        else:
            with open_store(self.db), open_store(alias) as other:  # two files: two stores, two locks
                self.assertEqual(other.query("SELECT count(*) FROM runs")[0][0], 0)
            self.assertFalse(lock_path_for(alias).samefile(lock_path_for(self.db)))

    def test_extension_case_race_starts_at_most_once_for_the_task(self):
        open_store(self.db).close()
        alias = self.home / "store.DB"
        contender = FakeSend(READY)
        with self.competing_owner() as starts:
            with self.assertRaises(StoreError):
                send_run(alias, contender)
        self.assertEqual((starts.value, contender.sent), (1, []))


class RenameSafetyTest(StoreTestCase):
    """The name of the results file gives no right to start a task again."""

    def send(self, task_id="T-1", **kw):
        return send_run(self.db, self.sender, task_id, repo=self.ws.root, results=self.ws.results, **kw)

    def legacy(self, **kw):
        """A start recorded only in results.handoff.json, by a loop that kept its records in JSON."""

        send_worker(self.ws, self.sender, **kw)
        return handoff_path(self.ws.results)

    def refused(self, starts=1):
        with self.assertRaises(DispatchRefused) as raised:
            self.send()
        self.assertEqual(len(self.sender.sent), starts)
        return raised.exception

    def observe(self, reply_):
        with opened(self.db) as runs:
            return runs.observe(last_run(self.db)["id"], FakeShow(reply_))

    def move(self, name):
        target = self.ws.root / name
        self.ws.results.rename(target)
        self.ws.results = target

    def sibling(self):
        sibling = self.ws.results.with_name("sibling.json")
        sibling.write_bytes(self.ws.results.read_bytes())
        return sibling

    def test_distinct_sibling_unknown_preserves_unresolved_history(self):
        sibling = self.sibling()
        record = self.legacy()
        original = record.read_bytes()
        self.ws.results = sibling
        self.refused()
        self.assertEqual(record.read_bytes(), original)
        self.assertIsNone(last_run(self.db))

    def test_distinct_sibling_running_then_confirmed_exit(self):
        sibling = self.sibling()
        self.send(cut=True)
        self.ws.results = sibling
        self.refused()
        self.observe(EXITED)
        self.send()
        self.assertEqual(len(self.sender.sent), 2)

    def test_case_alias_of_legacy_record_is_discovered(self):
        sibling = self.sibling()
        record = self.legacy()
        original = record.read_bytes()
        alias = record.with_name(record.name.upper())
        record.rename(alias)  # found on either kind of volume: the suffix is matched in any case
        self.ws.results = sibling
        self.refused()
        self.assertEqual(alias.read_bytes(), original)

    def test_arbitrary_rename_unknown(self):
        self.send()
        self.observe(obs("working", "unverifiable"))
        self.move("new.json")
        self.refused()

    def test_case_only_rename_running(self):
        self.send(cut=True)
        self.move("results.JSON")
        self.refused()

    def test_recreation_after_removal(self):
        self.send()
        self.ws.results.unlink()
        self.ws.results = self.ws.root / "again.json"
        self.ws.results.write_text(json.dumps(EMPTY), "utf8")
        self.refused()

    def test_atomic_replacement(self):
        self.send()
        replacement = self.ws.root / "tmp.json"
        replacement.write_text(json.dumps(EMPTY), "utf8")
        os.replace(replacement, self.ws.results)
        self.refused()

    def test_rename_into_another_directory(self):
        self.send()
        self.move("tests/moved.json")
        self.refused()

    def test_multiple_legacy_histories(self):
        record = self.legacy()
        renamed = self.ws.root / "results.JSON.handoff.json"
        record.rename(renamed)
        original = renamed.read_bytes()
        (self.ws.root / "other.handoff.json").write_text(
            json.dumps({"schema": "orca-orchestrator/handoff@1", "attempts": []}), "utf8")
        self.refused()
        self.assertEqual(renamed.read_bytes(), original)

    def test_unreadable_legacy_is_preserved(self):
        path = self.ws.root / "old.handoff.json"
        path.write_bytes(b"{")
        self.refused(starts=0)
        self.assertEqual(path.read_bytes(), b"{")

    def test_unreadable_foreign_name_stays_local(self):
        marker = "SYNTH_R4_NAME"
        (self.ws.root / f"{marker}.handoff.json").write_bytes(b"{")
        refusal = self.refused(starts=0)
        self.assertEqual(refusal.kind, "unresolved")
        self.assertNotIn(marker, str(refusal))
        self.assertIn(marker, refusal.detail)  # the person at this machine can find the file
        StoredFlowMessageTest.stored_stop(self, refusal.kind, refusal.detail)
        doc, public = public_text(self.ws)
        self.assertEqual(doc["flow"]["status"]["last"]["kind"], "unresolved")
        self.assertNotIn(marker, public)

    def test_rename_cannot_hide_history_behind_invalid_git_marker(self):
        self.move("tests/original.json")
        self.legacy()  # tests/original.handoff.json
        self.move("tests/.git")  # would make tests/ look like another checkout
        self.ws.results = self.ws.root / "new.json"
        self.refused()

    def test_external_local_claim_remains_visible_to_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            external = Path(tmp) / "results.json"
            with opened(self.db) as runs:  # a local check run; its process ends before the run does
                claim = runs.claim("T-1", worker="local-unittest", repo=self.ws.root, results=external)
                runs.transition(claim.run_id, "verifying", "로컬 검증 시작")
            self.refused(starts=0)
            with opened(self.db) as runs:
                runs.confirm_stopped(claim.run_id, "synthetic executor stopped")
            self.send()
            self.assertEqual(len(self.sender.sent), 1)

    def test_confirmed_exit_allows_new_name(self):
        self.send()
        self.observe(EXITED)
        self.move("renamed.json")
        self.send()
        self.assertEqual(len(self.sender.sent), 2)

    def test_other_task_and_repository_can_start(self):
        self.send()
        self.move("new.json")
        self.send("T-2")
        other = Workspace(self, plan=chain_plan(), results=EMPTY)
        send_run(self.folder() / "store.db", self.sender, repo=other.root, results=other.results)
        self.assertEqual(len(self.sender.sent), 3)

    def test_rename_while_owner_sending(self):
        with self.competing_owner() as starts:
            self.move("concurrent.json")
            with self.assertRaises(WriterLockedError):
                self.send()
            self.assertEqual(starts.value + len(self.sender.sent), 1)
        self.refused(starts=0)  # the owner ended normally; its Worker did not


class IndependentCounterexampleTest(StoreTestCase):
    """IND-01 and IND-02, the counterexamples of the independent review of ab78ace.

    IND-01: the folder behind a path was exchanged while a claim was being made, so the record was
    written somewhere else and the task started twice. IND-02: a record whose suffix had another
    case led to another lock name, so a live owner was not noticed.
    """

    @unittest.skipUnless(os.name == "nt", "Windows junction")
    def test_ind_01_retargeted_junction_does_not_move_an_open_claim(self):
        decoy, link = self.folder(), self.folder() / "state"
        junction(link, self.home)
        self.addCleanup(link.rmdir)
        with opened(link / "store.db") as runs:
            claim = self.claim(runs)
            link.rmdir()
            junction(link, decoy)
            claim.dispatch(ARGS, start_with(self.sender))
            claim.close()
        self.assertEqual(list(decoy.iterdir()), [])
        self.assertEqual(last_run(self.db)["state"], "running")
        with self.assertRaises(DispatchRefused):
            send_run(self.db, self.sender)
        self.assertEqual(len(self.sender.sent), 1)

    def test_ind_01_folder_replaced_during_a_claim_cannot_take_the_start(self):
        moved = self.home.with_name(self.home.name + "-moved")
        runs = self.ledger()
        claim = self.claim(runs)
        if os.name == "nt":  # the open store and lock file pin the folder
            with self.assertRaises(PermissionError):
                self.home.rename(moved)
            claim.dispatch(ARGS, start_with(self.sender))
            self.assertEqual(len(self.sender.sent), 1)
            return
        self.home.rename(moved)
        self.addCleanup(shutil.rmtree, moved, True)
        self.home.mkdir()
        send_run(self.db, self.sender)  # the path now leads to another store
        with self.assertRaises(StoreError):
            claim.dispatch(ARGS, start_with(self.sender))
        self.assertEqual(len(self.sender.sent), 1)

    def test_ind_01_folder_replaced_between_check_and_lock_is_refused(self):
        send_run(self.db, self.sender)
        moved = self.home.with_name(self.home.name + "-moved")
        self.addCleanup(shutil.rmtree, moved, True)
        real = store_module.WriterLock.acquire

        def swap_then_lock(lock):
            self.home.rename(moved)
            self.home.mkdir()
            real(lock)

        with mock.patch.object(store_module.WriterLock, "acquire", swap_then_lock):
            with self.assertRaises(StoreError):
                send_run(self.db, self.sender)
        self.assertEqual(len(self.sender.sent), 1)
        self.assertEqual(last_run(moved / "store.db")["state"], "running")

    def test_ind_02_live_owner_is_found_through_any_spelling_of_its_record(self):
        record = handoff_path(self.ws.results)
        record.write_text(json.dumps({"schema": "orca-orchestrator/handoff@1", "attempts": []}), "utf8")
        owner_lock = hold(run_lock_path(self.ws.results, "T-1"))
        self.assertIsNotNone(owner_lock)
        try:
            for name in ("results.handoff.json", "results.HANDOFF.JSON", "results.Handoff.Json"):
                with self.subTest(name=name):
                    record = record.rename(self.ws.root / name)
                    with self.assertRaises(DispatchRefused) as raised:
                        send_run(self.db, self.sender, repo=self.ws.root, results=self.ws.root / "other.json")
                    self.assertEqual(raised.exception.kind, DispatchRefused.BUSY)
        finally:
            owner_lock.release()
        self.assertEqual(self.sender.sent, [])
        send_run(self.db, self.sender, repo=self.ws.root, results=self.ws.root / "other.json")
        self.assertEqual(len(self.sender.sent), 1)

    def test_ind_02_store_lock_is_shared_by_case_variants(self):
        with open_store(self.db):
            alias = self.home / "STORE.Db"
            if not alias.exists():
                self.skipTest("this volume distinguishes case")
            with self.assertRaises(WriterLockedError):
                send_run(alias, self.sender)
        self.assertEqual(self.sender.sent, [])


if __name__ == "__main__":
    unittest.main()
