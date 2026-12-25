"""Orca 1.4.322 (candidate, not a verified version): what its CLI may answer and what must stay blocked.

``fixtures/orca_cli_1.4.322_scripted_runtime.json`` is not a recording of a running Orca. The CLI code is
real (built from the release sources of 1.4.264 and 1.4.322); the Runtime behind it was a scripted stand-in
with made-up values. Replies written inline here follow the release source only. No Worker or model ran.
See docs/orca-1.4.322-compatibility.md.
"""

from __future__ import annotations

import copy
import json
import unittest
from datetime import datetime, timezone

from orca_orchestrator.loop import gate
from orca_orchestrator.loop.state import Phase
from orca_orchestrator.orca.adapter import PINNED_ORCA_VERSIONS, OrcaCliAdapter
from orca_orchestrator.orca.dispatch import (
    AUTH_ENV_NAMES,
    REMOTE_TARGET_ENV_NAMES,
    DispatchGuard,
    DispatchPolicy,
    DispatchRequest,
    ExecutionApproval,
    Provider,
    ProviderBillingConfirmation,
    Reason,
)
from orca_orchestrator.orca.errors import InvalidResponseError
from orca_orchestrator.orca.runner import CommandResult
from orca_orchestrator.orca.workers import (
    StartDisposition,
    WorkerPhase,
    WorkerStartRequest,
    parse_worker_start,
    worker_start_args,
)
from support import BOUND_ENV, FAKE_CLI, ROOT, FakeRunner, fixture_result
from test_loop import Env

SCRIPTED = json.loads((ROOT / "tests" / "fixtures" / "orca_cli_1.4.322_scripted_runtime.json")
                      .read_text(encoding="utf-8"))
VERSIONS = ("1.4.264", "1.4.322")
RUN, DISPATCH = "run_0123456789ab", "ctx_fake01"
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
STATUS = ("status", "--json")
SHOW = ("orchestration", "worker-show", "--dispatch", DISPATCH, "--json")


def scripted(version, case):
    c = SCRIPTED["versions"][version][case]
    return c["exit_code"], json.dumps(c["json_response"]), ""


def start(version, case):
    return parse_worker_start(CommandResult(("orca",), *scripted(version, case)), RUN)


def refused(code, data=None):
    error = {"code": code, "message": "m", **({} if data is None else {"data": data})}
    return parse_worker_start(CommandResult(("orca",), 1, json.dumps({"ok": False, "error": error}), ""), RUN)


def show(response, run=RUN):
    return OrcaCliAdapter(FakeRunner({SHOW: response}), FAKE_CLI, environ={}).worker_show(DISPATCH, run)


def shown_with(**changes):
    """The 1.4.322 'released' reply with fields replaced; a value of ``...`` removes the field."""
    body = copy.deepcopy(SCRIPTED["versions"]["1.4.322"]["show_released"]["json_response"])
    for key, value in changes.items():
        if value is ...:
            body["result"].pop(key)
        else:
            body["result"][key] = value
    return 0, json.dumps(body), ""


def status_with(**result):
    body = json.loads(scripted("1.4.322", "status_ready")[1])
    body["result"].update(result)
    return OrcaCliAdapter(FakeRunner({STATUS: (0, json.dumps(body), "")}), FAKE_CLI, environ=BOUND_ENV).status()


class FixtureTest(unittest.TestCase):
    def test_fixture_does_not_claim_to_be_observed(self):
        self.assertEqual(SCRIPTED["evidence"], "cli_source_with_scripted_runtime")
        self.assertIn("NOT recorded from a running Orca", SCRIPTED["description"])
        self.assertEqual(set(SCRIPTED["versions"]), set(VERSIONS))


class StartReplyTest(unittest.TestCase):
    def test_ready_starts_in_both_versions(self):
        for version in VERSIONS:
            got = start(version, "start_ready")
            self.assertEqual((got.disposition, got.dispatch_id, got.run_id, got.mode),
                             (StartDisposition.STARTED, DISPATCH, RUN, "terminal"), version)

    def test_live_but_unconfirmed_starts_are_unknown_and_keep_the_dispatch(self):
        """1.4.322 answers both with ok=true and exit 0, which must not count as started."""
        for case in ("start_starting", "start_unobserved"):
            self.assertEqual(SCRIPTED["versions"]["1.4.322"][case]["exit_code"], 0)
            for version in VERSIONS:
                got = start(version, case)
                self.assertEqual((got.disposition, got.dispatch_id), (StartDisposition.UNKNOWN, DISPATCH), case)
                self.assertIn("다시 보내지 않음", got.text())
        self.assertIn("에이전트 준비 전", start("1.4.322", "start_starting").text())

    def test_failed_start_is_unknown(self):
        for version in VERSIONS:
            got = start(version, "start_failed")
            self.assertEqual((got.disposition, got.dispatch_id), (StartDisposition.UNKNOWN, DISPATCH))

    def test_connection_lost_after_sending_is_not_a_refusal(self):
        for version in VERSIONS:
            case = SCRIPTED["versions"][version]["start_connection_lost"]["json_response"]
            self.assertEqual(case["error"]["code"], "runtime_unavailable")  # same code as "Orca is not running"
            got = start(version, "start_connection_lost")
            self.assertEqual((got.disposition, got.dispatch_id), (StartDisposition.UNKNOWN, None), version)
            self.assertIn("다시 보내지 않음", got.text())

    def test_accepted_start_that_timed_out_keeps_its_dispatch_id(self):
        got = start("1.4.322", "start_accepted_then_timeout")
        self.assertEqual((got.disposition, got.dispatch_id), (StartDisposition.UNKNOWN, DISPATCH))
        got = start("1.4.264", "start_accepted_then_timeout")  # this version does not look the Dispatch up
        self.assertEqual((got.disposition, got.dispatch_id), (StartDisposition.UNKNOWN, None))

    def test_definite_refusals_stay_not_started(self):
        for version in VERSIONS:  # the Runtime refused: a request ID alone, without recovery advice
            data = SCRIPTED["versions"][version]["start_stale_handle_refused"]["json_response"]["error"]["data"]
            self.assertIn("orchestrationRequestId", data)
            self.assertIs(start(version, "start_stale_handle_refused").disposition, StartDisposition.NOT_STARTED)
        for data in (None, {}, {"requestSent": False}, {"effectsApplied": False},
                     {"requestSent": False, "orchestrationRequestId": "r"}):
            self.assertIs(refused("runtime_unavailable", data).disposition, StartDisposition.NOT_STARTED, data)

    def test_doubtful_error_data_is_unknown(self):
        for data in ({"orchestrationRequestId": "r"}, {"recovery": {}}, {"requestSent": True}, {"effectsApplied": True},
                     {"requestSent": None, "orchestrationRequestId": 7}, {"dispatchId": DISPATCH, "requestSent": False},
                     {"dispatchId": 7}, "sent", ["x"], 1):
            self.assertIs(refused("runtime_unavailable", data).disposition, StartDisposition.UNKNOWN, data)
        self.assertIs(refused("invalid_argument", {"recovery": {}}).disposition, StartDisposition.UNKNOWN)
        for bad in (7, "", "-x", " d", {"id": "d"}):
            self.assertIsNone(refused("runtime_timeout", {"dispatchId": bad}).dispatch_id, bad)

    def test_unlisted_refusals_stay_unknown(self):
        for version in VERSIONS:
            self.assertIs(start(version, "start_depth_refused").disposition, StartDisposition.UNKNOWN)

    def test_missing_mistyped_and_mismatched_ready_replies_are_unknown(self):
        base = SCRIPTED["versions"]["1.4.322"]["start_ready"]["json_response"]["result"]
        for change in ({"dispatchId": None}, {"dispatchId": 7}, {"state": None}, {"state": ["ready"]},
                       {"state": "ready_soon"}, {"mode": {"mode": "terminal"}}, {"runId": "run_ffffffffffff"}):
            out = json.dumps({"ok": True, "result": {**base, **change}})
            got = parse_worker_start(CommandResult(("orca",), 0, out, ""), RUN)
            self.assertIs(got.disposition, StartDisposition.UNKNOWN, change)


class StartArgumentsTest(unittest.TestCase):
    def test_nothing_new_is_requested(self):
        args = worker_start_args(WorkerStartRequest("do it", "claude", "t", RUN, timeout_ms=5000))
        self.assertEqual([a for a in args if a.startswith("--")],
                         ["--spec", "--task-title", "--worktree", "--agent", "--run", "--timeout-ms", "--json"])
        self.assertEqual(args[args.index("--worktree") + 1], "current")


class ShowReplyTest(unittest.TestCase):
    def test_phases(self):
        for case, phase in (("show_working", WorkerPhase.WORKING), ("show_released", WorkerPhase.EXITED),
                            ("show_handed_on", WorkerPhase.UNKNOWN), ("show_stop_unknown", WorkerPhase.UNKNOWN),
                            ("show_stopped_not_released", WorkerPhase.FINISHING)):
            for version in VERSIONS:
                self.assertIs(show(scripted(version, case)).phase(), phase, (version, case))

    def test_only_a_released_terminal_ends_a_settled_worker(self):
        for terminal in ("active", "reclaimable", "retained", "release_pending", "release_unknown", None, ...):
            self.assertIsNot(show(shown_with(terminalState=terminal)).phase(), WorkerPhase.EXITED, terminal)

    def test_unproven_states_never_end_a_worker(self):
        for state in ("starting", "ready", "start_unknown", "stopping", "stop_unknown", "lost", None, ...):
            self.assertIs(show(shown_with(state=state)).phase(), WorkerPhase.UNKNOWN, state)
        for liveness in ("unverifiable", "unverifiable (handed_on)", "gone", None, ...):
            self.assertIs(show(shown_with(liveness=liveness)).phase(), WorkerPhase.UNKNOWN, liveness)

    def test_settings_are_not_proof_of_the_model(self):
        body = SCRIPTED["versions"]["1.4.322"]["show_working"]["json_response"]["result"]
        self.assertIn("settings", body)
        seen = show(scripted("1.4.322", "show_working"))
        self.assertNotIn(body["settings"]["configured"]["model"], seen.text())

    def test_worker_on_another_server_is_refused(self):
        for version in VERSIONS:
            with self.assertRaises(InvalidResponseError):
                show(scripted(version, "show_other_server"))

    def test_mismatched_mistyped_and_missing_ids_are_refused(self):
        for change in ({"dispatchId": "ctx_fake02"}, {"dispatchId": 7}, {"dispatchId": ...}, {"runId": "run_ffffffffffff"},
                       {"runId": 7}, {"state": 7}, {"terminalState": {"state": "released"}},
                       {"liveness": {"verdict": "exited"}}, {"server": {"name": "x"}}):
            with self.assertRaises(InvalidResponseError, msg=change):
                show(shown_with(**change))


def guard_decision(status, environ=None, provider=Provider.CLAUDE):
    conf = ProviderBillingConfirmation(True, True, True, True)
    policy = DispatchPolicy(True, ExecutionApproval("user", NOW, "t"), "PASSED", {provider: conf})
    return DispatchGuard(policy).evaluate(DispatchRequest(provider, "T-1"), runtime=status, binding_present=True,
                                          environ=environ or {}, now=NOW)


class TargetTest(unittest.TestCase):
    def test_both_target_spellings_are_read(self):
        self.assertTrue(status_with().local)
        self.assertTrue(status_with(target=None, targetKind="local").local)
        self.assertTrue(status_with(targetKind="local").local)

    def test_disagreeing_and_mistyped_targets_are_refused(self):
        for change in ({"targetKind": "environment"}, {"target": "local"}, {"target": {"kind": 1}}, {"targetKind": 1}):
            with self.assertRaises(InvalidResponseError, msg=change):
                status_with(**change)

    def test_a_remote_or_unnamed_target_blocks(self):
        for target in ({"kind": "environment", "environment": "example"}, {"kind": "LOCAL"}, {}, None):
            status = status_with(target=target)
            self.assertTrue(status.connected)
            self.assertIn(Reason.RUNTIME_STATUS_INVALID, guard_decision(status).reason_codes, target)

    def test_remote_routing_variables_block_by_name_only(self):
        for name in REMOTE_TARGET_ENV_NAMES:
            decision = guard_decision(status_with(), {name: "secret-pairing-value"})
            self.assertIn(Reason.RUNTIME_STATUS_INVALID, decision.reason_codes)
            self.assertIn(name, repr(decision))
            self.assertNotIn("secret-pairing-value", repr(decision))


class CandidateVersionTest(unittest.TestCase):
    def test_1_4_322_is_not_pinned(self):
        self.assertEqual(PINNED_ORCA_VERSIONS, frozenset({"1.4.264"}))
        self.assertIn(Reason.ORCA_VERSION_UNPINNED, guard_decision(status_with()).reason_codes)

    def test_verified_version_with_a_local_target_adds_no_new_reason(self):
        for response in (scripted("1.4.264", "status_ready"), fixture_result("status_ready")):
            status = OrcaCliAdapter(FakeRunner({STATUS: response}), FAKE_CLI, environ=BOUND_ENV).status()
            self.assertEqual(guard_decision(status).reason_codes, (Reason.WORKER_DISPATCH_CONTRACT_UNVERIFIED,))


class AuthEnvironmentTest(unittest.TestCase):
    def test_every_listed_variable_blocks_by_name_only(self):
        for provider, names in AUTH_ENV_NAMES.items():
            for name in names:
                decision = guard_decision(status_with(), {name: "secret-value"}, provider)
                self.assertIn(Reason.API_KEY_ENVIRONMENT_PRESENT, decision.reason_codes, name)
                self.assertNotIn("secret-value", repr(decision))

    def test_sign_in_and_endpoint_overrides_are_listed(self):
        for provider, names in (
                (Provider.CLAUDE, ("ANTHROPIC_PROFILE", "ANTHROPIC_CONFIG_DIR", "ANTHROPIC_FEDERATION_RULE_ID",
                                   "CLAUDE_CODE_OAUTH_REFRESH_TOKEN", "CLAUDE_CODE_CUSTOM_OAUTH_URL",
                                   "CLAUDE_CODE_SESSION_ACCESS_TOKEN", "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR",
                                   "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR",
                                   "CLAUDE_CODE_WEBSOCKET_AUTH_FILE_DESCRIPTOR",
                                   "CLAUDE_CODE_PROVIDER_MANAGED_BY_HOST")),
                (Provider.CODEX, ("OPENAI_BASE_URL", "OPENAI_ORGANIZATION", "OPENAI_PROJECT",
                                  "OPENAI_WORKLOAD_IDENTITY_CONTEXT", "CODEX_REFRESH_TOKEN_URL_OVERRIDE",
                                  "CODEX_AUTHAPI_BASE_URL", "CODEX_AGENT_IDENTITY_AUTHAPI_BASE_URL",
                                  "CODEX_AGENT_IDENTITY_JWKS_BASE_URL", "CODEX_APP_SERVER_LOGIN_ISSUER"))):
            self.assertLessEqual(set(names), set(AUTH_ENV_NAMES[provider]))

    def test_account_folders_orca_sets_do_not_block(self):
        for provider, name in ((Provider.CLAUDE, "CLAUDE_CONFIG_DIR"), (Provider.CODEX, "CODEX_HOME")):
            decision = guard_decision(status_with(), {name: "folder"}, provider)
            self.assertNotIn(Reason.API_KEY_ENVIRONMENT_PRESENT, decision.reason_codes)


class SupervisedLoopTest(unittest.TestCase):
    """The loop itself is unchanged; these run it against the new replies."""

    def test_uncertain_starts_are_sent_once(self):
        for case in ("start_connection_lost", "start_accepted_then_timeout", "start_starting", "start_unobserved"):
            with self.subTest(case):
                env = Env(self, behaviours=[{"reply": scripted("1.4.322", case)}, {}])
                self.assertEqual(env.start().phase, Phase.RECONCILE)
                self.assertEqual(env.loop().run(max_steps=50).phase, Phase.RECONCILE)  # a restart does not resend
                self.assertEqual(len(env.worker.specs), 1)

    def test_remote_target_sends_nothing(self):
        for environ in ({**BOUND_ENV, "ORCA_ENVIRONMENT": "example"}, {**BOUND_ENV, "ORCA_PAIRING_CODE": "x"}):
            env = Env(self, behaviours=[{}], environ=environ)
            env.start()
            self.assertEqual(env.worker.specs, [])

    def test_sign_in_and_endpoint_variables_send_nothing(self):
        for name in AUTH_ENV_NAMES[Provider.CLAUDE]:
            with self.subTest(name):
                env = Env(self, behaviours=[{}], environ={**BOUND_ENV, name: "x"})
                env.start()
                self.assertEqual(env.worker.specs, [])
        for name in AUTH_ENV_NAMES[Provider.CODEX]:
            with self.subTest(name):
                env = Env(self, behaviours=[{}], environ={**BOUND_ENV, name: "x"})
                gate.record_confirmation(env.home,
                                         gate.BillingConfirmation("codex", True, True, True, NOW.isoformat(), "test"))
                state = env.start(provider="codex")
                self.assertIn(name, state.message)
                self.assertEqual(env.worker.specs, [])

    def test_candidate_version_sends_nothing_without_the_persons_approval(self):
        env = Env(self, behaviours=[{}])
        original = env.orca.run

        def run(argv, *, timeout, cwd=None):
            if tuple(argv[1:]) == STATUS:
                return CommandResult(tuple(argv), *scripted("1.4.322", "status_ready"))
            return original(argv, timeout=timeout, cwd=cwd)

        env.orca.run = run
        env.start()
        self.assertEqual(env.worker.specs, [])
        self.assertEqual(gate.read_config(env.home).orca_versions, ())


if __name__ == "__main__":
    unittest.main()
