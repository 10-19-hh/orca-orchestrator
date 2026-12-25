"""A sign-in or endpoint variable of either Provider stops every supervised send, before the first one.

Fake Workers only; the variables hold made-up values that must never be shown or stored.
"""

from __future__ import annotations

import argparse
import unittest
from datetime import datetime, timezone

from orca_orchestrator import preflight
from orca_orchestrator.console import view
from orca_orchestrator.loop.state import Phase
from orca_orchestrator.orca.adapter import OrcaCliAdapter
from orca_orchestrator.orca.dispatch import (
    AUTH_ENV_NAMES,
    DispatchGuard,
    DispatchPolicy,
    DispatchRequest,
    ExecutionApproval,
    Provider,
    ProviderBillingConfirmation,
    Reason,
    observe_auth_environment,
)
from orca_orchestrator.tui import render
from orca_orchestrator.tui.snapshot import collect_snapshot
from support import BOUND_ENV, FAKE_CLI, FakeRunner, fixture_result
from test_loop import Env
from test_loop_cross_review import setup_review
from test_loop_providers import confirm

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
SECRET = "made-up-secret-value"
ALL_NAMES = tuple(dict.fromkeys(name for names in AUTH_ENV_NAMES.values() for name in names))
ORDERS = (["claude", "codex"], ["codex", "claude"])


def decide(provider, environ):
    policy = DispatchPolicy(True, ExecutionApproval("user", NOW, "t"), "PASSED",
                            {provider: ProviderBillingConfirmation(True, True, True, True)})
    return DispatchGuard(policy).evaluate(DispatchRequest(provider, "T-1"), runtime=None, binding_present=True,
                                          environ=environ, now=NOW)


class GuardTest(unittest.TestCase):
    def test_every_variable_blocks_both_providers_by_name_only(self):
        for provider in Provider:
            for name in ALL_NAMES:
                with self.subTest(provider=provider.value, name=name):
                    decision = decide(provider, {name: SECRET})
                    self.assertIn(Reason.API_KEY_ENVIRONMENT_PRESENT, decision.reason_codes)
                    self.assertIn(name, repr(decision))
                    self.assertNotIn(SECRET, repr(decision))

    def test_variables_of_both_providers_are_all_named(self):
        for provider in Provider:
            text = repr(decide(provider, {"ANTHROPIC_PROFILE": SECRET, "OPENAI_BASE_URL": SECRET}))
            self.assertIn("ANTHROPIC_PROFILE", text)
            self.assertIn("OPENAI_BASE_URL", text)

    def test_account_folders_and_empty_values_do_not_block(self):
        environ = {"CLAUDE_CONFIG_DIR": "a", "CODEX_HOME": "b", "OPENAI_API_KEY": "", "ANTHROPIC_API_KEY": ""}
        for provider in Provider:
            self.assertNotIn(Reason.API_KEY_ENVIRONMENT_PRESENT, decide(provider, environ).reason_codes)

    def test_observation_stays_per_provider(self):
        environ = {name: SECRET for name in ALL_NAMES}
        for provider in Provider:
            self.assertEqual(observe_auth_environment(provider, environ),
                             {name: "SET" for name in AUTH_ENV_NAMES[provider]})


class PreflightTest(unittest.TestCase):
    def test_the_other_providers_variable_is_named(self):
        args = argparse.Namespace(task=None, tasks=None, results=None, demo=None)
        for provider, name in ((Provider.CLAUDE, "OPENAI_BASE_URL"), (Provider.CODEX, "ANTHROPIC_PROFILE")):
            adapter = OrcaCliAdapter(FakeRunner({}), FAKE_CLI, environ={**BOUND_ENV, name: SECRET})
            pf = preflight.run_preflight(adapter, provider, preflight.choose_task(args), offline=True, now=NOW)
            text = "\n".join(preflight.lines(pf))
            self.assertIn(f"[인증] 대체 인증 환경변수 설정됨: {name} (값은 읽지 않음)", text)
            self.assertNotIn(SECRET, text)


class ScreenTest(unittest.TestCase):
    def test_both_screens_name_the_variable_under_its_owner(self):
        for name, owner in (("OPENAI_BASE_URL", "Codex"), ("ANTHROPIC_PROFILE", "Claude")):
            runner = FakeRunner({("status", "--json"): fixture_result("status_ready"),
                                 ("orchestration", "run-current", "--json"): fixture_result("run_current_coordinator")})
            adapter = OrcaCliAdapter(runner, FAKE_CLI, environ={**BOUND_ENV, name: SECRET})
            snap = collect_snapshot(adapter, DispatchGuard(), now=NOW)
            for decision in snap.decisions.values():
                self.assertIn(Reason.API_KEY_ENVIRONMENT_PRESENT, decision.reason_codes)
            for text in ("\n".join(render.dispatch_lines(snap)), repr(view.dispatch_checklist(snap))):
                self.assertIn(f"{owner}: 대체 인증 환경변수 설정됨: {name}", text)
                self.assertNotIn(SECRET, text)


class SupervisedSendTest(unittest.TestCase):
    def assert_not_stored(self, env):
        for path in env.home.rglob("*"):
            if path.is_file():
                self.assertNotIn(SECRET.encode(), path.read_bytes(), path.name)

    def test_the_other_providers_variables_send_nothing(self):
        for provider in Provider:
            for name in ALL_NAMES:
                if name in AUTH_ENV_NAMES[provider]:
                    continue
                with self.subTest(provider=provider.value, name=name):
                    env = Env(self, behaviours=[{}], environ={**BOUND_ENV, name: SECRET})
                    confirm(env, "codex")
                    state = env.start(provider=provider.value)
                    self.assertEqual(env.worker.specs, [])
                    self.assertEqual(state.phase, Phase.BLOCKED)
                    self.assertIn(name, state.message)
                    self.assertNotIn(SECRET, state.message)
                    self.assert_not_stored(env)

    def test_account_folders_still_send(self):
        for provider in Provider:
            env = Env(self, behaviours=[{}], environ={**BOUND_ENV, "CLAUDE_CONFIG_DIR": "a", "CODEX_HOME": "b"})
            confirm(env, "codex")
            env.start(provider=provider.value)
            self.assertEqual(len(env.worker.specs), 1)


class CrossReviewSendTest(unittest.TestCase):
    def test_no_worker_starts_when_either_provider_has_a_variable(self):
        for order in ORDERS:
            for name in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_PROFILE"):
                with self.subTest(order=order, name=name):
                    env = Env(self, environ={**BOUND_ENV, name: SECRET})
                    setup_review(env, order=order)
                    state = env.loop().run(max_steps=50)
                    self.assertEqual(env.agents, [])
                    self.assertEqual(state.phase, Phase.BLOCKED)
                    self.assertIn(name, state.message)
                    self.assertNotIn(SECRET, state.message)

    def test_a_variable_that_appears_later_stops_the_next_send(self):
        for steps, sent, phase in ((3, ["claude"], Phase.REVIEW_READY), (6, ["claude", "codex"], Phase.REMEDIATION)):
            for name in ("OPENAI_BASE_URL", "ANTHROPIC_PROFILE"):
                with self.subTest(before=phase.value, name=name):
                    env = Env(self)
                    setup_review(env, ["changes_requested", "pass"])
                    self.assertEqual(env.loop().run(max_steps=steps).phase, phase)
                    self.assertEqual(env.agents, sent)
                    state = env.loop(environ={**BOUND_ENV, name: SECRET}).run(max_steps=50)
                    self.assertEqual(env.agents, sent)
                    self.assertIn(name, state.message)

    def test_a_clean_environment_still_finishes(self):
        for order in ORDERS:
            env = Env(self, environ={**BOUND_ENV, "CLAUDE_CONFIG_DIR": "a", "CODEX_HOME": "b"})
            setup_review(env, order=order)
            self.assertEqual(env.loop().run(max_steps=50).phase, Phase.APPROVAL_PENDING)
            self.assertEqual(env.agents, order)


if __name__ == "__main__":
    unittest.main()
