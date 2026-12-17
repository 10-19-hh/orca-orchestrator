import unittest
from dataclasses import replace
from datetime import timedelta

from orca_orchestrator.loop import scheduler
from orca_orchestrator.loop.state import Phase
from orca_orchestrator.loop.usage import record
from orca_orchestrator.store import open_store
from test_loop import Env, T0, EXITED
from test_loop_store import run_cli, use_store
from test_loop_usage import ITEM


def observe(env, used, *, provider="claude", seconds=30):
    now = env.clock.now()
    with open_store(env.home / "store.db") as store:
        record(store, replace(ITEM, provider=provider, used=used, observed_at=now,
                              reset_at=now + timedelta(seconds=seconds)), now)


class SchedulingTest(unittest.TestCase):
    def env(self, **kw):
        env = Env(self, behaviours=[{"shows": [EXITED]}])
        use_store(env)
        env.loop().start(env.session(account_alias="work", **kw))
        return env

    def test_wait_recheck_then_resume(self):
        env = self.env()
        observe(env, 20)
        self.assertEqual(env.loop().run().phase, Phase.WAITING_FOR_RESET)
        env.clock.sleep(5)
        observe(env, 0, seconds=100)
        self.assertEqual(env.loop().run().phase, Phase.WAITING_FOR_RESET)
        env.clock.sleep(25)
        self.assertEqual(env.loop().run().phase, Phase.RECHECK_REQUIRED)
        self.assertFalse(env.worker.specs)
        observe(env, 1)
        self.assertEqual(env.loop().run(max_steps=1).phase, Phase.WAITING)
        self.assertEqual(len(env.worker.specs), 1)

    def test_missing_usage_requires_person_and_retry_cap(self):
        env = self.env(max_retries=1)
        self.assertEqual(env.loop().run().phase, Phase.NEED_USAGE)
        code, out, _ = run_cli("--home", str(env.home), "status")
        self.assertEqual(code, 0)
        self.assertIn("claude UNKNOWN 다음 확인", out)
        self.assertEqual(env.loop().run().retries, 1)
        observe(env, 1)
        self.assertEqual(env.loop().run().phase, Phase.STOPPED)
        self.assertFalse(env.worker.specs)

    def test_wait_cap(self):
        env = self.env(max_wait_minutes=1)
        observe(env, 20)
        self.assertEqual(env.loop().run().phase, Phase.WAITING_FOR_RESET)
        env.clock.sleep(60)
        observe(env, 1)
        self.assertEqual(env.loop().run().phase, Phase.STOPPED)
        self.assertFalse(env.worker.specs)

    def test_expired_even_below_limit(self):
        env = self.env()
        observe(env, 1)
        with open_store(env.home / "store.db", readonly=True) as store:
            self.assertEqual(scheduler.availability(store, "claude", "work", T0).state, "AVAILABLE")
            self.assertEqual(scheduler.availability(store, "claude", "work", T0 + timedelta(seconds=30)).state,
                             "RECHECK_REQUIRED")

    def test_expiry_during_gate(self):
        env = self.env()
        observe(env, 1)
        run = env.orca.run

        def slow_probe(*args, **kwargs):
            env.clock.sleep(30)
            return run(*args, **kwargs)

        env.orca.run = slow_probe
        self.assertEqual(env.loop().run().phase, Phase.RECHECK_REQUIRED)
        self.assertFalse(env.worker.specs)
