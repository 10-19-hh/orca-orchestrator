import unittest
from unittest.mock import patch

from orca_orchestrator.loop import gate
from orca_orchestrator.loop.engine import iso
from orca_orchestrator.loop.state import Phase, StateError
from orca_orchestrator.store import open_store
from test_loop import Env, T0, WORKING
from test_loop_scheduler import observe
from test_loop_store import run_cli, use_store


def confirm(env, provider):
    gate.record_confirmation(env.home, gate.BillingConfirmation(provider, True, True, True, iso(T0), "fixture"))


class OrderedDispatch(unittest.TestCase):
    def env(self, order, **kw):
        env = Env(self, behaviours=[{"shows": [WORKING]}], **kw)
        use_store(env)
        env.loop().start(env.session(account_alias="work", providers=order))
        return env

    def test_fallback_and_no_second_claim_on_resume(self):
        env = self.env(["claude", "codex"])
        confirm(env, "codex")
        observe(env, 20)
        observe(env, 0, provider="codex")
        sent = []
        original = env.worker.send

        def send(args):
            sent.append(args[args.index("--agent") + 1])
            with self.assertRaises(StateError):
                env.loop().run(max_steps=1)
            return original(args)

        env.worker.send = send
        st = env.loop().run(max_steps=1)
        self.assertEqual(st.phase, Phase.WAITING)
        self.assertIn("-codex-", st.handoff_file)
        self.assertEqual(env.loop().run(max_steps=1).phase, Phase.WAITING)
        self.assertEqual(sent, ["codex"])
        with open_store(env.home / "store.db", readonly=True) as store:
            self.assertEqual([tuple(row) for row in store.query("SELECT task_id,worker,state FROM runs")],
                             [("T-1", "orca-worker:codex", "running")])

    def test_first_without_confirmation_excluded_then_both_unavailable(self):
        env = self.env(["codex", "claude"])
        observe(env, 1, provider="codex")
        self.assertEqual(env.loop().run().phase, Phase.NEED_USAGE)
        self.assertFalse(env.worker.specs)
        observe(env, 1)
        self.assertEqual(env.loop().run(max_steps=1).session.provider, "claude")

    def test_order_beats_default(self):
        env = self.env(["codex", "claude"])
        confirm(env, "codex")
        observe(env, 1)
        observe(env, 1, provider="codex")
        self.assertEqual(env.loop().run(max_steps=1).session.provider, "codex")

    def test_duplicate_rejected(self):
        with self.assertRaises(StateError):
            self.env(["codex", "codex"])

    def test_cli_neither_confirmed(self):
        env = Env(self, confirm=False)
        use_store(env)
        with patch("orca_orchestrator.loop.__main__.make_loop", return_value=env.loop()), \
                patch("orca_orchestrator.loop.__main__.datetime") as clock, \
                patch("pathlib.Path.cwd", return_value=env.repo):
            clock.now.return_value = T0
            code, out, err = run_cli("--home", str(env.home), "start", "--repo", str(env.repo),
                                     "--providers", "claude", "codex", "--tasks", str(env.plan),
                                     "--results", str(env.results), "--yes")
        self.assertEqual(code, 1, err)
        for p in ("claude", "codex"):
            self.assertIn(f"{p} BILLING_REQUIRED", out)
        self.assertFalse(env.worker.specs)
