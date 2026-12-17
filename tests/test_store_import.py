"""M3-2-1: JSON state folder -> SQLite store import, export and the round-trip rule."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from orca_orchestrator.loop.__main__ import main as loop_main
from orca_orchestrator.loop.state import StateError
from orca_orchestrator.store import TABLES, open_store
from orca_orchestrator.store.exporter import ExportRefused, build_documents, canonical, export_store
from orca_orchestrator.store.importer import IMPORT_KEY, IMPORT_SCOPE, ImportRefused, import_home
from orca_orchestrator.store.schema import MIGRATIONS, SCHEMA_VERSION

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "store_import"
SCENARIOS = ("approval_pending", "blocked", "reconcile")
CHILD_TIMEOUT = 60

HOLD_LOOP_LOCK = textwrap.dedent(
    """
    import sys
    from pathlib import Path
    from orca_orchestrator.loop.state import single_writer
    with single_writer(Path(sys.argv[1])):
        print("holding", flush=True)
        sys.stdin.readline()
    """
)


def child_env() -> dict[str, str]:
    env = dict(os.environ)
    src = str(ROOT / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def snapshot(path: Path) -> dict[str, list[str]]:
    """Every row of every table (as text, sorted), the schema version and the schema itself."""

    with open_store(path, readonly=True) as store:
        out = {table: sorted(repr(tuple(r)) for r in store.query(f"SELECT * FROM {table}")) for table in TABLES}
        out["user_version"] = [str(store.schema_version)]
        out["schema"] = sorted(repr(tuple(r)) for r in store.query("SELECT type, name, sql FROM sqlite_master"))
    return out


class ImportTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def materialize(self, scenario: str) -> tuple[Path, Path]:
        """Copy a fixture state folder and its work files to the temp folder; returns (home, work)."""

        base = self.tmp / scenario
        shutil.copytree(FIXTURES / scenario, base)
        work = base / "work"
        shutil.copy(FIXTURES / "plan.json", work / "plan.json")
        escaped = json.dumps(str(work))[1:-1]
        for path in (base / "home").glob("*.json"):
            path.write_text(path.read_text(encoding="utf-8").replace("@WORK@", escaped), encoding="utf-8", newline="\n")
        return base / "home", work

    def source_files(self, home: Path, work: Path) -> dict[str, Path]:
        names = {"loop-state": home / "loop-state.json", "config": home / "config.json",
                 "confirmations": home / "confirmations.json", "plan": work / "plan.json",
                 "results": work / "results.json", "handoff": work / "results.handoff.json",
                 "approval": work / "results.approval.json", "flow": work / "results.flow.json"}
        return {k: p for k, p in names.items() if p.exists()}

    def fingerprints(self, files: dict[str, Path]) -> dict[str, tuple[bytes, int]]:
        return {k: (p.read_bytes(), p.stat().st_mtime_ns) for k, p in files.items()}

    def query(self, store_path: Path, sql: str, params=()) -> list[sqlite3.Row]:
        with open_store(store_path, readonly=True) as store:
            return store.query(sql, params)

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = loop_main(list(argv))
        return code, out.getvalue(), err.getvalue()


# What each scenario's folders must hold before anything is compared: a fixture that is missing
# (``*.approval.json`` and others are ignored by Git) must fail here, not shrink the test.
REQUIRED = {
    "approval_pending": {"loop-state", "config", "confirmations", "plan", "results", "handoff", "approval", "flow"},
    "blocked": {"loop-state", "config", "confirmations", "plan", "results", "handoff"},
    "reconcile": {"loop-state", "config", "confirmations", "plan", "handoff"},
}


class RoundTripTest(ImportTestCase):
    def test_approval_document_is_imported_and_exported_whole(self):
        home, work = self.materialize("approval_pending")
        original = json.loads((work / "results.approval.json").read_text(encoding="utf-8"))
        import_home(home)
        (row,) = self.query(home / "store.db", "SELECT body_json FROM documents WHERE kind = 'approval'")
        self.assertEqual(json.loads(row["body_json"]), original)
        export_store(home / "store.db", self.tmp / "out")
        self.assertEqual(json.loads((self.tmp / "out" / "results.approval.json").read_text(encoding="utf-8")), original)

    def test_import_then_export_gives_back_every_file(self):
        for scenario in SCENARIOS:
            with self.subTest(scenario=scenario):
                home, work = self.materialize(scenario)
                files = self.source_files(home, work)
                self.assertEqual(set(files), REQUIRED[scenario])
                before = self.fingerprints(files)

                result = import_home(home)
                self.assertTrue(result.created)
                self.assertEqual(result.store_path, (home / "store.db").resolve())
                self.assertEqual({f.kind for f in result.files if f.present}, set(files))

                out = self.tmp / f"{scenario}-out"
                written = export_store(home / "store.db", out)
                self.assertEqual({f.kind for f in written}, set(files))
                for f in written:
                    original = json.loads(files[f.kind].read_text(encoding="utf-8"))
                    exported = json.loads(f.written.read_text(encoding="utf-8"))
                    self.assertEqual(canonical(exported), canonical(original), f.kind)
                    self.assertEqual(f.written.name, files[f.kind].name)
                self.assertEqual(self.fingerprints(files), before, "the source files were changed")

    def test_documents_keep_the_original_text_and_sha256(self):
        home, work = self.materialize("approval_pending")
        import_home(home)
        rows = self.query(home / "store.db", "SELECT kind, path, raw, sha256 FROM documents")
        files = self.source_files(home, work)
        self.assertEqual({r["kind"] for r in rows}, set(files))
        for r in rows:
            data = files[r["kind"]].read_bytes()
            self.assertEqual(r["raw"], data.decode("utf-8"))
            self.assertEqual(r["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(Path(r["path"]).resolve(), files[r["kind"]].resolve())

    def test_rows_hold_the_plan_attempts_approvals_and_evidence(self):
        home, _ = self.materialize("approval_pending")
        import_home(home)
        db = home / "store.db"
        self.assertEqual([r["id"] for r in self.query(db, "SELECT id FROM requirements ORDER BY position")],
                         ["R-1", "R-2"])
        self.assertEqual([r["id"] for r in self.query(db, "SELECT id FROM tasks ORDER BY position")],
                         ["T-1", "T-2", "T-3"])
        self.assertEqual(sorted(tuple(r) for r in self.query(db, "SELECT task_id, depends_on FROM task_deps")),
                         [("T-2", "T-1"), ("T-3", "T-1"), ("T-3", "T-2")])
        runs = [tuple(r) for r in self.query(db, "SELECT task_id, attempt, state, worker FROM runs ORDER BY position")]
        self.assertEqual(runs, [
            ("T-1", 1, "succeeded", "orca-worker:claude"),
            ("T-1", 2, "succeeded", "local-unittest"),
            ("T-2", 1, "succeeded", "orca-worker:claude"),
            ("T-2", 2, "failed", "local-unittest"),
            ("T-2", 3, "approval_pending", "orca-worker:claude"),  # the loop's current attempt
            ("T-2", 4, "succeeded", "local-unittest"),
        ])
        kinds = [r["kind"] for r in self.query(
            db, "SELECT kind FROM run_events WHERE run_id = 'a-20261215T094505Z-0a0004' ORDER BY seq")]
        self.assertEqual(kinds, ["attempt", "check_run"])
        approvals = [tuple(r) for r in self.query(db, "SELECT run_id, kind, decision, note, decided_at FROM approvals")]
        self.assertEqual(approvals, [("a-20261215T092005Z-0a0002", "loop-approve", "approved", "변경 확인함",
                                      "2026-12-15T09:25:00Z")])
        evidence = sorted(tuple(r) for r in self.query(db, "SELECT run_id, kind, location FROM evidence"))
        self.assertEqual(evidence, [("a-20261215T092005Z-0a0002", "check:unit-tests", "Ran 12 tests · OK"),
                                    ("a-20261215T100505Z-0a0006", "check:unit-tests", "Ran 14 tests · OK")])
        linked = [tuple(r) for r in self.query(db, "SELECT task_id, outcome, run_id FROM check_results ORDER BY position")]
        self.assertEqual(linked, [("T-1", "passed", "a-20261215T092005Z-0a0002"),
                                  ("T-2", "passed", "a-20261215T100505Z-0a0006")])

    def test_blocked_and_reconcile_runs(self):
        home, _ = self.materialize("blocked")
        import_home(home)
        states = [r["state"] for r in self.query(home / "store.db", "SELECT state FROM runs ORDER BY position")]
        self.assertEqual(states, ["succeeded", "failed", "blocked", "failed"])

        home, work = self.materialize("reconcile")
        self.assertFalse((work / "results.json").exists())
        import_home(home)
        db = home / "store.db"
        states = [r["state"] for r in self.query(db, "SELECT state FROM runs ORDER BY position")]
        self.assertEqual(states, ["cancelled", "reconcile"])  # resolved by the person / the loop's open attempt
        self.assertEqual(self.query(db, "SELECT count(*) FROM check_results")[0][0], 0)
        self.assertNotIn("results", {r["kind"] for r in self.query(db, "SELECT kind FROM documents")})

    def test_store_rebuilds_from_rows_not_from_the_raw_text(self):
        home, _ = self.materialize("approval_pending")
        import_home(home)
        with open_store(home / "store.db") as store:
            with store.write() as tx:
                tx.execute("UPDATE documents SET raw = '' WHERE kind = 'plan'")
                tx.execute("UPDATE requirements SET title = 'changed' WHERE id = 'R-1'")
            plan = build_documents(store)["plan"][1]
        self.assertEqual(plan["requirements"][0]["title"], "changed")


class IdempotenceTest(ImportTestCase):
    def test_second_import_of_the_same_files_changes_nothing(self):
        home, _ = self.materialize("approval_pending")
        self.assertTrue(import_home(home).created)
        before = snapshot(home / "store.db")
        again = import_home(home)
        self.assertFalse(again.created)
        self.assertEqual(again.counts, {})
        self.assertEqual(snapshot(home / "store.db"), before)
        receipts = self.query(home / "store.db", "SELECT scope, command_key FROM command_receipts")
        self.assertEqual([tuple(r) for r in receipts], [(IMPORT_SCOPE, IMPORT_KEY)])

    def test_changed_source_is_refused_without_overwriting(self):
        for name in ("loop-state", "results"):
            with self.subTest(changed=name):
                home, work = self.materialize("blocked")
                import_home(home)
                before = snapshot(home / "store.db")
                path = home / "loop-state.json" if name == "loop-state" else work / "results.json"
                doc = json.loads(path.read_text(encoding="utf-8"))
                if name == "loop-state":
                    doc["message"] = "다른 메시지"
                else:
                    doc["results"][0]["outcome"] = "passed"
                path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                with self.assertRaises(ImportRefused) as caught:
                    import_home(home)
                self.assertIn("덮어쓰지 않", str(caught.exception))
                self.assertIn(f"{name} (", str(caught.exception))
                self.assertIn("바뀜", str(caught.exception))
                self.assertEqual(snapshot(home / "store.db"), before)
                shutil.rmtree(home.parent)

    def test_a_new_file_next_to_the_results_is_a_change(self):
        home, work = self.materialize("blocked")
        import_home(home)
        before = snapshot(home / "store.db")
        (work / "results.flow.json").write_text(json.dumps(
            {"schema": "orca-orchestrator/flow-status@1", "state": "stopped", "updated_at": "2026-12-15T12:00:00Z"}),
            encoding="utf-8")
        with self.assertRaises(ImportRefused) as caught:
            import_home(home)
        self.assertIn("새 파일", str(caught.exception))
        self.assertEqual(snapshot(home / "store.db"), before)

    def test_another_state_folder_into_the_same_store_is_refused(self):
        home_a, _ = self.materialize("approval_pending")
        home_b, _ = self.materialize("blocked")
        store = self.tmp / "shared.db"
        import_home(home_a, store)
        before = snapshot(store)
        with self.assertRaises(ImportRefused) as caught:
            import_home(home_b, store)
        self.assertIn(str(home_a.resolve()), str(caught.exception))
        self.assertEqual(snapshot(store), before)


class RefusalTest(ImportTestCase):
    def test_running_loop_holding_loop_lock_is_refused(self):
        home, _ = self.materialize("approval_pending")
        child = subprocess.Popen([sys.executable, "-c", HOLD_LOOP_LOCK, str(home)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=child_env())
        try:
            self.assertEqual(child.stdout.readline().strip(), "holding", child.stderr.read() if child.poll() else "")
            with self.assertRaises(StateError) as caught:
                import_home(home)
            self.assertIn("loop.lock", str(caught.exception))
            code, _, err = self.run_cli("--home", str(home), "import-store")
            self.assertEqual(code, 2)
            self.assertIn("loop.lock", err)
            self.assertFalse((home / "store.db").exists())
        finally:
            child.stdin.write("\n")
            child.stdin.flush()
            child.communicate(timeout=CHILD_TIMEOUT)
        self.assertTrue(import_home(home).created)  # the lock was released: importing works again

    def test_damaged_json_leaves_nothing_in_the_store(self):
        cases = {
            "handoff": lambda home, work: work / "results.handoff.json",
            "loop-state": lambda home, work: home / "loop-state.json",
            "plan": lambda home, work: work / "plan.json",
        }
        for name, where in cases.items():
            with self.subTest(damaged=name):
                home, work = self.materialize("approval_pending")
                path = where(home, work)
                path.write_text(path.read_text(encoding="utf-8")[:-40], encoding="utf-8")
                with self.assertRaises(ImportRefused) as caught:
                    import_home(home)
                self.assertIn("JSON 형식 오류", str(caught.exception))
                self.assertFalse((home / "store.db").exists())

                open_store(home / "store.db").close()  # an existing, empty store stays empty
                before = snapshot(home / "store.db")
                with self.assertRaises(ImportRefused):
                    import_home(home)
                self.assertEqual(snapshot(home / "store.db"), before)
                shutil.rmtree(home.parent)

    def test_wrong_schema_is_refused(self):
        home, work = self.materialize("blocked")
        doc = json.loads((work / "results.json").read_text(encoding="utf-8"))
        doc["schema"] = "orca-orchestrator/verification-results@2"
        (work / "results.json").write_text(json.dumps(doc), encoding="utf-8")
        with self.assertRaises(ImportRefused) as caught:
            import_home(home)
        self.assertIn("results 형식 오류", str(caught.exception))
        self.assertFalse((home / "store.db").exists())

    def test_failure_inside_the_transaction_rolls_everything_back(self):
        home, work = self.materialize("approval_pending")
        plan = json.loads((work / "plan.json").read_text(encoding="utf-8"))
        plan["tasks"][2]["depends_on"] = ["T-1", "T-9"]  # well-formed JSON, but T-9 is not in the plan
        (work / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(ImportRefused) as caught:
            import_home(home)
        self.assertIn("T-9", str(caught.exception))
        self.assertFalse((home / "store.db").exists())  # a new store is never published half made
        self.assertEqual([p.name for p in home.glob("store*") if p.name != "store.db.writer.lock"], [])

        open_store(home / "store.db").close()  # a store that was already there: rolled back, still empty
        with self.assertRaises(ImportRefused):
            import_home(home)
        counts = {table: self.query(home / "store.db", f"SELECT count(*) FROM {table}")[0][0] for table in TABLES}
        self.assertEqual(counts, {table: 0 for table in TABLES})

    def test_missing_plan_is_refused(self):
        home, work = self.materialize("blocked")
        (work / "plan.json").unlink()
        with self.assertRaises(ImportRefused) as caught:
            import_home(home)
        self.assertIn("plan 파일이 없음", str(caught.exception))

    def test_missing_state_folder_is_refused(self):
        with self.assertRaises(ImportRefused):
            import_home(self.tmp / "nowhere")
        self.assertFalse((self.tmp / "nowhere").exists())


class SchemaUpgradeTest(ImportTestCase):
    def make_v1_store(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = sqlite3.connect(path, isolation_level=None)
        try:
            raw.execute("BEGIN")
            for statement in MIGRATIONS[0]:
                raw.execute(statement)
            raw.execute("PRAGMA user_version = 1")
            raw.execute("INSERT INTO command_receipts (scope, command_key, payload_digest) VALUES ('m3-1', 'k', 'd')")
            raw.execute("COMMIT")
        finally:
            raw.close()

    def test_version_1_store_is_upgraded_to_version_2_and_imported(self):
        home, work = self.materialize("approval_pending")
        db = home / "store.db"
        self.make_v1_store(db)
        with open_store(db) as store:
            self.assertEqual(store.migrations_applied, tuple(range(2, SCHEMA_VERSION + 1)))
            self.assertEqual(store.schema_version, SCHEMA_VERSION)
            columns = {c["name"] for c in store.query("PRAGMA table_info(tasks)")}
            self.assertIn("position", columns)
            self.assertEqual(store.query("SELECT command_key FROM command_receipts")[0][0], "k")  # kept
        self.assertTrue(import_home(home).created)
        exported = export_store(db, self.tmp / "out")
        self.assertEqual(len(exported), len(self.source_files(home, work)))


class CliTest(ImportTestCase):
    def test_import_store_and_export_store_commands(self):
        home, work = self.materialize("approval_pending")
        code, out, err = self.run_cli("--home", str(home), "import-store")
        self.assertEqual(code, 0, err)
        self.assertIn("가져옴", out)
        self.assertIn("원본 JSON 파일은 바꾸지 않았습니다", out)
        code, out, _ = self.run_cli("--home", str(home), "import-store")
        self.assertEqual(code, 0)
        self.assertIn("바꾼 것 없음", out)

        out_dir = self.tmp / "exported"
        code, out, err = self.run_cli("--home", str(home), "export-store", "--out", str(out_dir))
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(p.name for p in out_dir.iterdir()),
                         sorted(p.name for p in self.source_files(home, work).values()))
        code, _, err = self.run_cli("--home", str(home), "export-store", "--out", str(out_dir))
        self.assertEqual(code, 2)
        self.assertIn("덮어쓰지 않음", err)

    def test_store_option_and_refusal_exit_code(self):
        home, _ = self.materialize("reconcile")
        store = self.tmp / "elsewhere" / "s.db"
        code, _, err = self.run_cli("--home", str(home), "import-store", "--store", str(store))
        self.assertEqual(code, 0, err)
        self.assertTrue(store.is_file())
        self.assertFalse((home / "store.db").exists())
        code, _, err = self.run_cli("--home", str(home), "export-store", "--out", str(self.tmp / "o"))
        self.assertEqual(code, 2)  # the default store does not exist
        self.assertIn("store가 없음", err)
        code, _, err = self.run_cli("--home", str(home), "export-store", "--store", str(store),
                                    "--out", str(self.tmp / "o"))
        self.assertEqual(code, 0, err)

    def test_export_of_an_empty_store_is_refused(self):
        db = self.tmp / "empty.db"
        open_store(db).close()
        with self.assertRaises(ExportRefused):
            export_store(db, self.tmp / "out")
        self.assertFalse((self.tmp / "out").exists())


if __name__ == "__main__":
    unittest.main()
