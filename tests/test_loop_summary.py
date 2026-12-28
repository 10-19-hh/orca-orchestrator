"""loop-summary@1: four keys, and nothing private from the state (M6-R1, M6-R2)."""

import copy
import json
import unittest
from dataclasses import fields

from orca_orchestrator.loop.state import LoopState, Phase, Session, parse_state, state_document
from orca_orchestrator.loop.summary import summary_document

SCHEMA = "orca-orchestrator/loop-summary@1"
KEYS = {"schema", "phase", "started_count", "approved_count"}
SECRET = "SECRET-비밀"
NUMBER = 987654321  # marks the numeric fields


def secret_session() -> Session:
    return Session(
        session_id=f"{SECRET}-session", approved_at=f"{SECRET}-approved-at", note=f"{SECRET}-note",
        provider=f"{SECRET}-provider", plan=f"C:/{SECRET}/plan.json", results=f"C:/{SECRET}/results",
        repo=f"C:/{SECRET}/repo", max_tasks=NUMBER, max_minutes=NUMBER, ended_at=f"{SECRET}-ended-at",
        end_reason=f"{SECRET}-end-reason", checks=f"C:/{SECRET}/checks.json", account_alias=f"{SECRET}-account",
        max_retries=NUMBER, max_wait_minutes=NUMBER, providers=[f"{SECRET}-claude", f"{SECRET}-codex"],
        contract_digest=f"{SECRET}-digest", check_timeout_minutes=NUMBER)


def secret_state(phase: Phase = Phase.APPROVAL_PENDING) -> LoopState:
    """A state with a marker in every field except the phase."""

    return LoopState(
        session=secret_session(), phase=phase, task=f"{SECRET}-T2", round=NUMBER, round_id=f"{SECRET}-round",
        attempt=f"{SECRET}-attempt", dispatch_id=f"{SECRET}-dispatch", orca_run=f"{SECRET}-run",
        dispatched_at=f"{SECRET}-dispatched-at", base_sha=f"{SECRET}-base", handoff_file=f"C:/{SECRET}/handoff.json",
        handoff_seen_at=f"{SECRET}-seen-at", failures=[f"{SECRET}-finding"],
        tasks_started=[f"{SECRET}-T1", f"{SECRET}-T2"], approved=[f"{SECRET}-T1"], message=f"{SECRET}-message",
        updated_at=f"{SECRET}-updated-at",
        events=[{"at": f"{SECRET}-at", "kind": f"{SECRET}-kind", "task": f"{SECRET}-T1", "round": NUMBER,
                 "text": f"{SECRET}-text"}],
        waiting_since=f"{SECRET}-waiting", retries=NUMBER,
        candidate={"head": f"{SECRET}-head", "models": [f"{SECRET}-model"], "round": NUMBER},
        last_approval={"task": f"{SECRET}-T1", "models": [f"{SECRET}-model"]}, review_hash=f"{SECRET}-hash",
        review_round=NUMBER, implementation={"model": f"{SECRET}-model", "account": f"{SECRET}-account"},
        review_rounds={f"{SECRET}-T1": NUMBER},
        verified_target=f"{SECRET}-target",
        approvals={"earlier": [{"task": f"{SECRET}-T1", "results": f"{SECRET}-results", "session": f"{SECRET}-session",
                                "approved": True, "basis": None, "review": None, "pending": None}]},
        verification_retry={"attempt": f"{SECRET}-local", "check": f"{SECRET}-check", "inputs": f"{SECRET}-digest"})


class SummaryDocumentTest(unittest.TestCase):
    def test_no_session_is_idle_and_two_integer_zeros(self):
        summary = summary_document(LoopState())
        self.assertEqual(summary, {"schema": SCHEMA, "phase": "idle", "started_count": 0, "approved_count": 0})
        for key in ("started_count", "approved_count"):
            self.assertIs(type(summary[key]), int)

    def test_no_session_ignores_what_else_the_state_holds(self):
        st = secret_state(Phase.BLOCKED)
        st.session = None
        self.assertEqual(summary_document(st), summary_document(LoopState()))

    def test_every_phase_is_reported_with_the_counts(self):
        for phase in Phase:
            with self.subTest(phase=phase):
                summary = summary_document(secret_state(phase))
                self.assertEqual(summary, {"schema": SCHEMA, "phase": phase.value,
                                           "started_count": 2, "approved_count": 1})
                self.assertIs(type(summary["phase"]), str)

    def test_session_that_started_nothing_yet(self):
        self.assertEqual(summary_document(LoopState(session=secret_session())),
                         {"schema": SCHEMA, "phase": "idle", "started_count": 0, "approved_count": 0})

    def test_a_task_approved_again_counts_once(self):
        st = LoopState(session=secret_session(), tasks_started=["T1"], approved=["T1", "T1"])
        self.assertEqual(summary_document(st)["approved_count"], 1)

    def test_same_summary_after_the_state_is_stored_and_read(self):
        st = secret_state()
        stored = json.loads(json.dumps(state_document(st)))
        self.assertEqual(summary_document(parse_state(stored)), summary_document(st))


class PrivacyTest(unittest.TestCase):
    def test_the_fixture_marks_every_field(self):
        # a field added to the state later must be marked here too, or the next test would not cover it
        st = secret_state()
        for owner in (st, st.session):
            for f in fields(owner):
                if f.name in ("phase", "session"):
                    continue
                with self.subTest(field=f"{type(owner).__name__}.{f.name}"):
                    text = json.dumps(getattr(owner, f.name), ensure_ascii=False)
                    self.assertTrue(SECRET in text or str(NUMBER) in text, text)

    def test_only_the_four_keys_and_no_marker(self):
        for phase in Phase:
            with self.subTest(phase=phase):
                summary = summary_document(secret_state(phase))
                self.assertEqual(set(summary), KEYS)
                for ascii_only in (True, False):
                    text = json.dumps(summary, ensure_ascii=ascii_only)
                    self.assertNotIn("SECRET", text)
                    self.assertNotIn("비밀", text)
                    self.assertNotIn(str(NUMBER), text)

    def test_the_state_is_not_changed(self):
        st = secret_state()
        before = copy.deepcopy(st)
        summary = summary_document(st)
        summary["phase"] = "changed"
        self.assertEqual(st, before)
        self.assertEqual(summary_document(st)["phase"], "approval_pending")


if __name__ == "__main__":
    unittest.main()
