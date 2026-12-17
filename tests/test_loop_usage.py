import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from orca_orchestrator.loop.state import StateError
from orca_orchestrator.loop.usage import Observation, current, record
from orca_orchestrator.store import open_store
from test_loop import T0
from test_loop_store import run_cli

RESET = T0 + timedelta(hours=1)
ITEM = Observation("claude", "work", 0, 20, "requests", T0, RESET)


class UsageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.db = self.home / "store.db"

    def test_idempotent_and_expired(self):
        with open_store(self.db) as store:
            self.assertIsNone(current(store, "claude", "work", T0))
            self.assertTrue(record(store, ITEM, T0))
            self.assertFalse(record(store, ITEM, T0))
            with self.assertRaises(StateError):
                record(store, replace(ITEM, used=1), T0)
            self.assertEqual(current(store, "claude", "work", T0), ITEM)
            self.assertIsNone(current(store, "claude", "other", T0))
            self.assertIsNone(current(store, "claude", "work", RESET))
            self.assertEqual(store.query("SELECT count(*) FROM usage_observations")[0][0], 3)

    def test_refuse_invalid(self):
        with open_store(self.db) as store:
            for name, value in (("used", -1), ("used", float("nan")), ("limit", float("inf")),
                                ("used", True), ("limit", 0), ("unit", ""), ("account", " "),
                                ("reset_at", T0), ("observed_at", RESET), ("source", "web"),
                                ("provider", "unknown")):
                with self.subTest(name=name), self.assertRaises(StateError):
                    record(store, replace(ITEM, **{name: value}), T0)
            self.assertFalse(store.query("SELECT * FROM usage_observations"))

    @patch("orca_orchestrator.loop.__main__.datetime")
    def test_cli_observed(self, clock):
        clock.now.return_value = T0
        prefix = ["--home", str(self.home), "usage"]
        key = ["--provider", "claude", "--account", "work"]
        show = [*prefix, "show", *key]
        add = [*prefix, "add", *key, "--source", "cli-observed", "--unit", "requests",
               "--used", "4", "--limit", "5", "--reset-at"]
        self.assertIn("UNKNOWN", run_cli(*show)[1])
        self.assertEqual(run_cli(*add, "2026-12-01")[0], 2)
        self.assertFalse(self.db.exists())
        self.assertEqual(run_cli(*add, RESET.isoformat())[0], 0)
        text = run_cli(*show)[1]
        self.assertIn("4/5 requests", text)
        self.assertIn("cli-observed", text)
        clock.now.return_value = RESET
        self.assertIn("UNKNOWN", run_cli(*show)[1])

    @patch("orca_orchestrator.loop.__main__.datetime")
    def test_no_implicit_json_migration(self, clock):
        clock.now.return_value = T0
        (self.home / "loop-state.json").write_text("{}", encoding="utf-8")
        code, _, err = run_cli("--home", str(self.home), "usage", "add", "--provider", "codex",
                               "--account", "work", "--used", "0", "--limit", "1", "--unit", "calls",
                               "--observed-at", T0.isoformat(), "--reset-at", RESET.isoformat())
        self.assertEqual(code, 2)
        self.assertIn("import-store", err)
        self.assertFalse(self.db.exists())
