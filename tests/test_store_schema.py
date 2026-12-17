from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from orca_orchestrator.store import (
    SCHEMA_VERSION,
    TABLES,
    ReadOnlyStoreError,
    ReceiptConflictError,
    SchemaVersionError,
    StoreError,
    WriteOutsideTransactionError,
    WriterLockedError,
    lock_path_for,
    open_store,
)
from orca_orchestrator.store.schema import MIGRATIONS

ROOT = Path(__file__).resolve().parents[1]
CHILD_TIMEOUT = 60


def child_env() -> dict[str, str]:
    """Run children on this checkout's code, not whatever orca_orchestrator is installed."""
    env = dict(os.environ)
    src = str(ROOT / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


TRY_OPEN = textwrap.dedent(
    """
    import sys
    from orca_orchestrator.store import WriterLockedError, open_store
    try:
        open_store(sys.argv[1]).close()
    except WriterLockedError:
        print("locked")
    else:
        print("opened")
    """
)

HOLD_OPEN = textwrap.dedent(
    """
    import sys
    from orca_orchestrator.store import open_store
    store = open_store(sys.argv[1])
    print("holding", flush=True)
    sys.stdin.readline()
    store.close()
    print("closed", flush=True)
    """
)


def try_open_in_child(path: Path) -> str:
    done = subprocess.run(
        [sys.executable, "-c", TRY_OPEN, str(path)],
        capture_output=True,
        text=True,
        env=child_env(),
        timeout=CHILD_TIMEOUT,
    )
    if done.returncode != 0:
        raise AssertionError(f"child failed ({done.returncode}): {done.stderr}")
    return done.stdout.strip()


def add_task(tx, task_id: str) -> None:
    tx.execute("INSERT INTO tasks (id, title) VALUES (?, ?)", (task_id, f"task {task_id}"))


def add_run(tx, run_id: str, task_id: str, attempt: int, state: str) -> None:
    tx.execute(
        "INSERT INTO runs (id, task_id, attempt, state) VALUES (?, ?, ?, ?)",
        (run_id, task_id, attempt, state),
    )


class StoreTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "state" / "store.db"

    def open(self, **kwargs):
        store = open_store(self.path, **kwargs)
        self.addCleanup(store.close)
        return store


ALL_VERSIONS = tuple(range(1, SCHEMA_VERSION + 1))
V1_TABLES = TABLES[:10]


class CreateAndMigrateTest(StoreTestCase):
    def test_new_store_is_created_at_the_current_version(self):
        store = self.open()
        self.assertTrue(self.path.is_file())
        self.assertEqual(SCHEMA_VERSION, len(MIGRATIONS))
        self.assertEqual(store.schema_version, SCHEMA_VERSION)
        self.assertEqual(store.migrations_applied, ALL_VERSIONS)
        names = {row["name"] for row in store.query("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertTrue(set(TABLES) <= names, set(TABLES) - names)
        self.assertEqual(len(TABLES), len(set(TABLES)))
        self.assertEqual(V1_TABLES, ("requirements", "tasks", "task_deps", "runs", "run_events",
                                     "usage_observations", "reviews", "approvals", "evidence", "command_receipts"))

    def test_version_1_store_is_upgraded_to_version_2(self):
        self.path.parent.mkdir(parents=True)
        raw = sqlite3.connect(self.path, isolation_level=None)
        raw.execute("BEGIN")
        for statement in MIGRATIONS[0]:
            raw.execute(statement)
        raw.execute("PRAGMA user_version = 1")
        add_task(raw, "T-1")
        raw.execute("COMMIT")
        raw.close()

        store = self.open()
        self.assertEqual(store.migrations_applied, tuple(range(2, SCHEMA_VERSION + 1)))
        self.assertEqual(store.schema_version, SCHEMA_VERSION)
        names = {row["name"] for row in store.query("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertTrue({"documents", "check_results"} <= names)
        self.assertEqual([tuple(r) for r in store.query("SELECT id, title, position FROM tasks")],
                         [("T-1", "task T-1", None)])
        with store.write() as tx:  # the v1 constraints still hold after the upgrade
            with self.assertRaises(sqlite3.IntegrityError):
                add_run(tx, "R-1", "T-missing", 1, "running")
        store.close()
        self.assertEqual(self.open().migrations_applied, ())

    def test_every_table_has_a_primary_key(self):
        store = self.open()
        for table in TABLES:
            columns = store.query(f"PRAGMA table_info({table})")
            self.assertTrue(any(c["pk"] for c in columns), table)

    def test_reopen_does_not_run_migrations_again(self):
        store = self.open()
        with store.write() as tx:
            add_task(tx, "T-1")
        schema = store.query("SELECT type, name, sql FROM sqlite_master ORDER BY name")
        store.close()

        again = self.open()
        self.assertEqual(again.migrations_applied, ())
        self.assertEqual(again.schema_version, SCHEMA_VERSION)
        self.assertEqual(
            [tuple(r) for r in again.query("SELECT type, name, sql FROM sqlite_master ORDER BY name")],
            [tuple(r) for r in schema],
        )
        self.assertEqual([r["id"] for r in again.query("SELECT id FROM tasks")], ["T-1"])

    def test_newer_version_is_refused_and_left_untouched(self):
        self.path.parent.mkdir(parents=True)
        newer = SCHEMA_VERSION + 1
        raw = sqlite3.connect(self.path)
        raw.execute(f"PRAGMA user_version = {newer}")
        raw.close()

        with self.assertRaises(SchemaVersionError) as caught:
            open_store(self.path)
        self.assertEqual((caught.exception.found, caught.exception.supported), (newer, SCHEMA_VERSION))
        with self.assertRaises(SchemaVersionError):
            open_store(self.path, readonly=True)

        raw = sqlite3.connect(self.path)
        try:
            self.assertEqual(raw.execute("PRAGMA user_version").fetchone()[0], newer)
            self.assertEqual(raw.execute("PRAGMA journal_mode").fetchone()[0], "delete")  # not switched to WAL
            self.assertEqual(raw.execute("SELECT count(*) FROM sqlite_master").fetchone()[0], 0)
            raw.execute("PRAGMA user_version = 0")
        finally:
            raw.close()
        # the refused writer gave the lock back; at version 0 the store migrates normally
        self.assertEqual(self.open().migrations_applied, ALL_VERSIONS)

    def test_newer_version_of_an_existing_store_is_refused(self):
        self.open().close()
        raw = sqlite3.connect(self.path)
        raw.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
        raw.close()
        with self.assertRaises(SchemaVersionError):
            open_store(self.path)


class ConnectionSettingsTest(StoreTestCase):
    def test_writer_settings_are_read_back(self):
        store = self.open(busy_timeout_ms=1234)
        self.assertEqual(store.settings, {"busy_timeout": 1234, "foreign_keys": 1, "journal_mode": "wal"})
        self.assertEqual(store.query("PRAGMA foreign_keys")[0][0], 1)
        self.assertEqual(store.query("PRAGMA journal_mode")[0][0], "wal")
        self.assertEqual(store.query("PRAGMA busy_timeout")[0][0], 1234)

    def test_reader_settings_are_read_back(self):
        self.open()
        reader = self.open(readonly=True)
        self.assertEqual(reader.settings["foreign_keys"], 1)
        self.assertEqual(reader.settings["journal_mode"], "wal")
        self.assertEqual(reader.settings["busy_timeout"], 5000)

    def test_writes_outside_the_helper_are_refused(self):
        store = self.open()
        for sql in (
            "INSERT INTO tasks (id, title) VALUES ('T-1', 't')",
            "CREATE TABLE extra (x)",
            "BEGIN",
            "PRAGMA foreign_keys = OFF",
        ):
            with self.subTest(sql=sql), self.assertRaises(WriteOutsideTransactionError):
                store.query(sql)
        self.assertEqual(store.query("SELECT count(*) FROM tasks")[0][0], 0)
        self.assertEqual(store.query("PRAGMA foreign_keys")[0][0], 1)
        with store.write() as tx:
            with self.assertRaises(sqlite3.DatabaseError):
                tx.execute("COMMIT")  # the helper alone ends its transaction

    def test_write_does_not_nest(self):
        store = self.open()
        with store.write():
            with self.assertRaises(StoreError):
                with store.write():
                    pass


class ConstraintTest(StoreTestCase):
    def test_foreign_key_violations_are_refused(self):
        store = self.open()
        with store.write() as tx:
            add_task(tx, "T-1")
        cases = {
            "task_deps to a missing task": ("INSERT INTO task_deps (task_id, depends_on) VALUES ('T-1', 'T-9')", ()),
            "task_deps from a missing task": ("INSERT INTO task_deps (task_id, depends_on) VALUES ('T-9', 'T-1')", ()),
            "run of a missing task": ("INSERT INTO runs (id, task_id, attempt, state) VALUES ('R-1', 'T-9', 1, 'running')", ()),
            "event of a missing run": ("INSERT INTO run_events (run_id, seq, kind) VALUES ('R-9', 1, 'started')", ()),
            "review of a missing run": (
                "INSERT INTO reviews (id, run_id, reviewer, verdict) VALUES ('V-1', 'R-9', 'r', 'pass')",
                (),
            ),
        }
        for name, (sql, params) in cases.items():
            with self.subTest(name), self.assertRaises(sqlite3.IntegrityError):
                with store.write() as tx:
                    tx.execute(sql, params)
        with store.write() as tx:
            add_task(tx, "T-2")
            tx.execute("INSERT INTO task_deps (task_id, depends_on) VALUES ('T-2', 'T-1')")
        with self.assertRaises(sqlite3.IntegrityError):  # a task others depend on stays
            with store.write() as tx:
                tx.execute("DELETE FROM tasks WHERE id = 'T-1'")
        with self.assertRaises(sqlite3.IntegrityError):  # no self-dependency
            with store.write() as tx:
                tx.execute("INSERT INTO task_deps (task_id, depends_on) VALUES ('T-1', 'T-1')")

    def test_only_one_active_run_per_task(self):
        store = self.open()
        with store.write() as tx:
            add_task(tx, "T-1")
            add_task(tx, "T-2")
            add_run(tx, "R-1", "T-1", 1, "running")
            add_run(tx, "R-3", "T-2", 1, "running")  # another task may run alongside
        with self.assertRaises(sqlite3.IntegrityError):
            with store.write() as tx:
                add_run(tx, "R-2", "T-1", 2, "dispatching")
        with store.write() as tx:
            tx.execute("UPDATE runs SET state = 'failed' WHERE id = 'R-1'")
            add_run(tx, "R-2", "T-1", 2, "running")
        with self.assertRaises(sqlite3.IntegrityError):  # cannot reactivate the old run
            with store.write() as tx:
                tx.execute("UPDATE runs SET state = 'running' WHERE id = 'R-1'")
        with self.assertRaises(sqlite3.IntegrityError):  # attempts are unique per task
            with store.write() as tx:
                add_run(tx, "R-4", "T-1", 2, "failed")
        with self.assertRaises(sqlite3.IntegrityError):  # unknown state
            with store.write() as tx:
                add_run(tx, "R-5", "T-2", 2, "paused")
        active = store.query("SELECT id FROM runs WHERE task_id = 'T-1' AND state = 'running'")
        self.assertEqual([r["id"] for r in active], ["R-2"])


class CommandReceiptTest(StoreTestCase):
    def test_same_key_same_payload_is_idempotent(self):
        store = self.open()
        first = store.record_command("loop", "dispatch:T-1:1", "sha256:aaa", '{"ok": true}')
        again = store.record_command("loop", "dispatch:T-1:1", "sha256:aaa")
        self.assertTrue(first.created)
        self.assertFalse(again.created)
        self.assertEqual(again.result_json, '{"ok": true}')
        self.assertEqual(again.created_at, first.created_at)
        self.assertEqual(store.query("SELECT count(*) FROM command_receipts")[0][0], 1)

    def test_same_key_different_payload_is_refused(self):
        store = self.open()
        store.record_command("loop", "dispatch:T-1:1", "sha256:aaa")
        with self.assertRaises(ReceiptConflictError) as caught:
            store.record_command("loop", "dispatch:T-1:1", "sha256:bbb")
        self.assertEqual(caught.exception.stored_digest, "sha256:aaa")
        rows = store.query("SELECT payload_digest FROM command_receipts")
        self.assertEqual([r[0] for r in rows], ["sha256:aaa"])
        # the key is per scope
        self.assertTrue(store.record_command("other", "dispatch:T-1:1", "sha256:bbb").created)

    def test_database_enforces_receipt_rules(self):
        store = self.open()
        store.record_command("loop", "k", "sha256:aaa")
        with self.assertRaises(sqlite3.IntegrityError):
            with store.write() as tx:
                tx.execute(
                    "INSERT INTO command_receipts (scope, command_key, payload_digest) VALUES ('loop', 'k', 'sha256:bbb')"
                )
        with self.assertRaises(sqlite3.IntegrityError):
            with store.write() as tx:
                tx.execute("UPDATE command_receipts SET payload_digest = 'sha256:bbb' WHERE command_key = 'k'")
        with store.write() as tx:  # the result may be filled in later
            tx.execute("UPDATE command_receipts SET result_json = '{}' WHERE command_key = 'k'")
        self.assertEqual(store.query("SELECT payload_digest FROM command_receipts")[0][0], "sha256:aaa")


class TransactionTest(StoreTestCase):
    def test_exception_rolls_back_the_whole_transaction(self):
        store = self.open()
        with self.assertRaises(RuntimeError):
            with store.write() as tx:
                add_task(tx, "T-1")
                tx.execute("INSERT INTO requirements (id, title) VALUES ('M3-1', 'store')")
                raise RuntimeError("boom")
        self.assertEqual(store.query("SELECT count(*) FROM tasks")[0][0], 0)
        self.assertEqual(store.query("SELECT count(*) FROM requirements")[0][0], 0)

    def test_constraint_failure_rolls_back_earlier_statements(self):
        store = self.open()
        with self.assertRaises(sqlite3.IntegrityError):
            with store.write() as tx:
                add_task(tx, "T-1")
                add_task(tx, "T-1")
        self.assertEqual(store.query("SELECT count(*) FROM tasks")[0][0], 0)
        with store.write() as tx:  # the store is usable afterwards
            add_task(tx, "T-1")
        self.assertEqual(store.query("SELECT count(*) FROM tasks")[0][0], 1)

    def test_transaction_handle_is_dead_after_the_block(self):
        store = self.open()
        with store.write() as tx:
            add_task(tx, "T-1")
        with self.assertRaises(StoreError):
            add_task(tx, "T-2")

    def test_commit_is_visible_to_a_reader(self):
        store = self.open()
        reader = self.open(readonly=True)
        with store.write() as tx:
            add_task(tx, "T-1")
        self.assertEqual(reader.query("SELECT id FROM tasks")[0]["id"], "T-1")


class SingleWriterTest(StoreTestCase):
    def test_second_writer_in_this_process_is_refused(self):
        first = self.open()
        with self.assertRaises(WriterLockedError) as caught:
            open_store(self.path)
        self.assertEqual(caught.exception.lock_path, lock_path_for(self.path))
        self.assertFalse(first.closed)
        with first.write() as tx:  # the first writer is unaffected
            add_task(tx, "T-1")

    def test_second_writer_in_another_process_is_refused(self):
        first = self.open()
        self.assertEqual(try_open_in_child(self.path), "locked")
        first.close()
        self.assertEqual(try_open_in_child(self.path), "opened")

    def test_writer_in_another_process_blocks_this_one_until_it_closes(self):
        self.open().close()  # create the store first
        child = subprocess.Popen(
            [sys.executable, "-c", HOLD_OPEN, str(self.path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=child_env(),
        )
        self.addCleanup(lambda: child.poll() is None and child.kill())
        try:
            self.assertEqual(child.stdout.readline().strip(), "holding", child.stderr.read() if child.poll() else "")
            with self.assertRaises(WriterLockedError):
                open_store(self.path)
            reader = self.open(readonly=True)  # reading is allowed meanwhile
            self.assertEqual(reader.schema_version, SCHEMA_VERSION)
            out, err = child.communicate("\n", timeout=CHILD_TIMEOUT)
            self.assertEqual(out.strip(), "closed", err)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
        self.open().close()

    def test_lock_is_released_when_the_writer_process_dies(self):
        self.open().close()
        child = subprocess.Popen(
            [sys.executable, "-c", HOLD_OPEN, str(self.path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=child_env(),
        )
        try:
            self.assertEqual(child.stdout.readline().strip(), "holding")
            with self.assertRaises(WriterLockedError):
                open_store(self.path)
        finally:
            child.kill()
            child.communicate(timeout=CHILD_TIMEOUT)
        self.open().close()

    def test_writer_can_be_reacquired_after_close(self):
        first = open_store(self.path)
        first.close()
        first.close()  # closing twice is harmless
        second = self.open()
        with second.write() as tx:
            add_task(tx, "T-1")
        second.close()
        with open_store(self.path) as third:
            self.assertEqual(third.query("SELECT count(*) FROM tasks")[0][0], 1)
        self.open().close()

    def test_readonly_store_takes_no_lock_and_refuses_writes(self):
        writer = self.open()
        reader = self.open(readonly=True)
        other_reader = self.open(readonly=True)
        with self.assertRaises(ReadOnlyStoreError):
            with reader.write():
                pass
        with self.assertRaises(ReadOnlyStoreError):
            reader.query("INSERT INTO tasks (id, title) VALUES ('T-1', 't')")
        with self.assertRaises(ReadOnlyStoreError):
            reader.record_command("loop", "k", "sha256:aaa")
        self.assertEqual(other_reader.schema_version, SCHEMA_VERSION)
        writer.close()
        self.assertEqual(try_open_in_child(self.path), "opened")  # readers do not hold the writer lock

    def test_readonly_needs_an_existing_store(self):
        with self.assertRaises(StoreError):
            open_store(self.path, readonly=True)
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
