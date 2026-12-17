"""A concurrent reader must see the last committed session on every public surface."""
import json
import unittest

from orca_orchestrator.loop.state import STATE_FILE
from orca_orchestrator.orca.dispatch import DispatchGuard
from orca_orchestrator.snapshot_document import snapshot_document
from orca_orchestrator.store import open_store
from orca_orchestrator.store.importer import import_home
from orca_orchestrator.tasks.source import BoardState
from orca_orchestrator.tui.demo import demo_adapter
from orca_orchestrator.tui.render import render
from orca_orchestrator.tui.snapshot import collect_snapshot
from test_loop import Env
from test_loop_store import run_cli


class ReaderParity(unittest.TestCase):
    def test_committed_session_while_writer_has_uncommitted_update(self):
        env = Env(self)
        env.loop().start(env.session())

        def read():
            cli = []
            for option in ("--portable", "--json"):
                code, out, err = run_cli("--home", str(env.home), "status", option)
                self.assertEqual((code, err), (0, ""))
                self.assertIn("ls-test", out)
                cli.append(out)
            adapter, _ = demo_adapter()
            snap = collect_snapshot(adapter, DispatchGuard(), home=env.home, now=env.clock.now())
            self.assertEqual(snap.tasks.state, BoardState.OK)
            return cli, "\n".join(render(snap)), json.dumps(snapshot_document(snap), ensure_ascii=False)

        expected = read()
        db = import_home(env.home).store_path
        (env.home / STATE_FILE).write_text("broken", encoding="utf-8")
        with open_store(db) as writer:
            with writer.write() as tx:
                tx.execute("UPDATE documents SET body_json='{}' WHERE kind='loop-state'")
                self.assertEqual(read(), expected)
        # The next refresh sees the committed damage, never the import source.
        self.assertEqual(run_cli("--home", str(env.home), "status")[0], 2)
