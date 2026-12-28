"""The end of a session is not an approval: what a new session does with the earlier ones' work.

Reproduced before the fix, on JSON and SQLite: T-1 passes its checks (``approval_pending``), the
person stops or resets instead of approving, starts another session for the same plan, and T-2 is
sent with ``approved`` still empty. Scripted Orca and Worker, real Git, real ``verify``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from orca_orchestrator.loop.engine import LoopRefused
from orca_orchestrator.loop.state import LoopState, Phase, StateError, parse_state, state_document
from orca_orchestrator.orca.runner import CommandLaunchError
from orca_orchestrator.store.importer import import_home
from orca_orchestrator.tasks.handoff import handoff_path

from test_loop import FAIL_STDERR, WORKING, Env, git
from test_loop_checks import ChecksEnv, lint_entry
from test_loop_cross_review import enable_agents, setup_review
from test_loop_providers import confirm
from test_loop_scheduler import observe
from test_loop_store import run_cli, use_store
from test_review_r1 import rows

ROOT = Path(__file__).resolve().parents[1]
ENDS = {
    "stop": lambda env: env.loop().stop("오늘은 여기까지"),
    "reset": lambda env: env.loop().reset("승인하지 않음"),
    "reset, stop": lambda env: (env.loop().reset("승인하지 않음"), env.loop().stop("끝")),
}


def sent(env) -> list[str]:
    """The task of every instruction a Worker got, in order."""

    return [spec.splitlines()[0].split()[2].rstrip(":") for spec in env.worker.specs]


def commit(env, name="src/later.py", text="later = 1\n"):
    path = env.repo / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    git(env.repo, "add", name)
    git(env.repo, "commit", "-qm", name)


def empty_commit(env):
    git(env.repo, "commit", "--allow-empty", "-qm", "moved")


def edit_plan(env):
    doc = json.loads(env.plan.read_text(encoding="utf-8"))
    doc["requirements"][1]["acceptance"] += " (바뀜)"  # not even T-1's own part
    env.plan.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def new_session(env, name="ls-2", **kw):
    env.loop().start(env.session(session_id=name, **kw))
    return env.loop().run(max_steps=60)


def verify(env, task):
    """The person's own ``verify``, outside the loop."""

    env.checks(env.plan, env.results, task, "unit-tests", repo=env.repo)


def approve_and_go_on(env):
    env.loop().approve("확인")
    return env.loop().run(max_steps=60)


def older(env, **changes):
    """Rewrites the state the way a version without ``approvals`` left it."""

    backend = env.loop().state_backend()
    st = backend.read()
    st.approvals = None
    for name, value in changes.items():
        setattr(st, name, value)
    assert "approvals" not in state_document(st)
    backend.save(st, st.updated_at)


class Case(unittest.TestCase):
    """Runs on JSON; the ``...Sqlite`` subclasses run the same tests on store.db."""

    store = False

    def env(self, behaviours=5, cls=Env, **kw):
        """Every Worker commits a file and reports done."""

        env = cls(self, behaviours=[{} for _ in range(behaviours)], **kw)
        if self.store:
            use_store(env)
        return env

    def waiting(self, env, st, task, *, approved=(), workers):
        self.assertEqual((st.phase, st.task, st.approved), (Phase.APPROVAL_PENDING, task, list(approved)), st.message)
        self.assertEqual(sent(env), workers)

    def first(self, env, end="stop", **kw):
        self.waiting(env, env.start(session_id="ls-1", **kw), "T-1", workers=["T-1"])
        ENDS[end](env)


class UnapprovedTaskTest(Case):
    def test_new_session_asks_about_the_same_target_without_a_worker(self):
        for end in ENDS:
            env = self.env()
            with self.subTest(end=end):
                self.waiting(env, before := env.start(session_id="ls-1"), "T-1", workers=["T-1"])
                ENDS[end](env)
                st = new_session(env)
                self.waiting(env, st, "T-1", workers=["T-1"])
                self.assertEqual((st.session.session_id, st.tasks_started), ("ls-2", []))
                for name in ("dispatch_id", "orca_run", "attempt", "verified_target", "handoff_file", "base_sha"):
                    self.assertEqual(getattr(st, name), getattr(before, name), name)
                self.assertIn("ls-1", st.message)
                self.assertEqual(env.checks.calls, ["T-1"])  # nor a check: nothing changed
                self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-2"])

    def test_last_task_is_not_done(self):
        for end in ENDS:
            env = self.env()
            with self.subTest(end=end):
                env.start(session_id="ls-1")
                approve_and_go_on(env)
                ENDS[end](env)
                self.waiting(env, new_session(env), "T-2", workers=["T-1", "T-2"])  # T-1 is not asked again
                st = approve_and_go_on(env)
                self.assertEqual((st.phase, st.approved), (Phase.DONE, ["T-2"]), st.message)
                self.assertEqual(sent(env), ["T-1", "T-2"])

    def test_every_end_of_the_later_sessions_too(self):
        env = self.env()
        self.first(env)
        for n, end in enumerate(ENDS, start=2):
            self.waiting(env, new_session(env, f"ls-{n}"), "T-1", workers=["T-1"])
            ENDS[end](env)
        self.waiting(env, new_session(env, "ls-9"), "T-1", workers=["T-1"])
        self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-2"])

    def test_reset_in_the_new_session_sends_it_again(self):
        env = self.env()
        self.first(env)
        new_session(env)
        env.loop().reset("다시 시킴")
        st = env.loop().run(max_steps=60)
        self.waiting(env, st, "T-1", workers=["T-1", "T-1"])
        self.assertIsNone((st.approvals or {}).get("asking"))
        ENDS["stop"](env)  # now it is the second Worker's result that waits
        again = new_session(env, "ls-3")
        self.waiting(env, again, "T-1", workers=["T-1", "T-1"])
        self.assertEqual(again.dispatch_id, st.dispatch_id)

    def test_send_that_reached_nobody_keeps_what_waited(self):
        env = self.env()
        before = env.start(session_id="ls-1")
        ENDS["stop"](env)
        new_session(env)
        env.loop().reset("다시 시킴")
        env.worker.behaviours.insert(0, CommandLaunchError("no CLI"))
        st = env.loop().run(max_steps=60)
        self.assertEqual((st.phase, sent(env)), (Phase.BLOCKED, ["T-1", "T-1"]), st.message)
        env.loop().stop("끝")
        st = new_session(env, "ls-3")
        self.waiting(env, st, "T-1", workers=["T-1", "T-1"])
        self.assertEqual(st.verified_target, before.verified_target)

    def test_session_that_ended_while_the_worker_ran(self):
        env = self.env()
        env.worker.behaviours[0] = {"shows": [WORKING]}
        env.loop().start(env.session(session_id="ls-1"))
        env.loop().run(max_steps=2)
        self.assertEqual(env.loop().stop("중지").phase, Phase.RECONCILE)
        env.loop().reset("Orca에서 종료 확인")
        self.waiting(env, new_session(env), "T-1", workers=["T-1", "T-1"])  # never verified: an unfinished task

    def test_another_plan_in_between(self):
        env = self.env()
        self.first(env)
        plan, results = env.plan, env.results
        env.plan, env.results = plan.with_name("other.json"), results.with_name("other-results.json")
        env.plan.write_bytes(plan.read_bytes())
        self.waiting(env, new_session(env), "T-1", workers=["T-1", "T-1"])  # the same id, another results file
        approve_and_go_on(env)
        ENDS["stop"](env)
        env.plan, env.results = plan, results
        st = new_session(env, "ls-3")
        self.waiting(env, st, "T-1", workers=["T-1", "T-1", "T-2"])
        self.assertIn("ls-1", st.message)

    def test_new_session_of_another_provider_keeps_its_provider(self):
        env = self.env()
        confirm(env, "codex")
        agents, send = [], env.worker.send
        env.worker.send = lambda args: (agents.append(args[args.index("--agent") + 1]), send(args))[1]
        self.first(env)
        self.assertEqual(new_session(env, provider="codex").session.provider, "codex")
        self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-2"])
        self.assertEqual(agents, ["claude", "codex"])

    def test_status_names_the_unapproved_task(self):
        env = self.env()
        self.first(env, "reset")
        self.assertIn("승인하지 않은 작업: T-1 (세션 ls-1)", run_cli("--home", str(env.home), "status")[1])
        new_session(env)
        approve_and_go_on(env)
        env.loop().approve("확인")
        self.assertNotIn("승인하지 않은 작업", run_cli("--home", str(env.home), "status")[1])


class ChangedTargetTest(Case):
    def asked_on_the_current_code(self, change):
        for end in ("stop", "reset"):
            with self.subTest(end=end):
                env = self.env()
                self.first(env, end)
                change(env)
                st = new_session(env)
                self.waiting(env, st, "T-1", workers=["T-1"])
                self.assertEqual((st.verified_target, st.dispatch_id, st.handoff_file), (None,) * 3)
                self.assertIn(git(env.repo, "rev-parse", "HEAD")[:7], st.message)
                self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-2"])

    def test_unapproved_task_after_an_empty_commit(self):
        self.asked_on_the_current_code(empty_commit)

    def test_unapproved_task_after_new_code(self):
        self.asked_on_the_current_code(commit)

    def test_unapproved_task_after_a_plan_change(self):
        self.asked_on_the_current_code(edit_plan)

    def test_change_between_the_question_and_the_approval(self):
        for before in (None, commit):  # asked about the first target, asked about local results
            for change in (empty_commit, edit_plan):
                env = self.env()
                with self.subTest(before=before, change=change.__name__):
                    self.first(env)
                    if before:
                        before(env)
                    new_session(env)
                    change(env)
                    with self.assertRaises(LoopRefused):
                        env.loop().approve("확인")
                    st = env.loop().state_backend().read()
                    self.assertEqual((st.phase, st.approved), (Phase.APPROVAL_PENDING, []))
                    ENDS["stop"](env)
                    self.waiting(env, new_session(env, "ls-3"), "T-1", workers=["T-1"])

    def test_changed_or_missing_handoff_file(self):
        def reword(path):
            path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "summary": "다른 말"}), encoding="utf-8")

        for change in (Path.unlink, reword):
            env = self.env()
            st = env.start(session_id="ls-1")
            ENDS["stop"](env)
            change(env.repo / st.handoff_file)
            st = new_session(env)
            self.waiting(env, st, "T-1", workers=["T-1"])
            self.assertIsNone(st.verified_target)

    def test_uncommitted_change_stops_before_anything_is_sent(self):
        env = self.env()
        self.first(env)
        extra = env.repo / "src" / "draft.py"
        extra.write_text("draft = 1\n", encoding="utf-8")
        st = new_session(env)
        self.assertEqual((st.phase, sent(env)), (Phase.BLOCKED, ["T-1"]), st.message)
        extra.unlink()
        env.loop().reset("정리함")
        st = env.loop().run(max_steps=60)
        self.waiting(env, st, "T-1", workers=["T-1"])
        self.assertIsNotNone(st.verified_target)

    def test_new_code_that_fails_goes_back_to_a_worker(self):
        env = self.env()
        self.first(env)
        commit(env)
        env.checks.outcomes = [(1, FAIL_STDERR)]
        st = new_session(env)
        self.assertEqual((st.phase, st.task, sent(env)), (Phase.BLOCKED, "T-1", ["T-1"]), st.message)
        env.loop().reset("고치게 함")
        self.waiting(env, env.loop().run(max_steps=60), "T-1", workers=["T-1", "T-1"])

    def test_protected_path_never_reaches_an_approval(self):
        env = self.env()
        self.first(env)
        commit(env, "docs/spec.md")
        st = new_session(env)
        self.assertEqual((st.phase, st.task, sent(env)), (Phase.BLOCKED, "T-1", ["T-1"]), st.message)
        self.assertIn("docs/spec.md", st.message)
        with self.assertRaises(LoopRefused):
            env.loop().approve("확인")
        git(env.repo, "revert", "--no-edit", "HEAD")
        ENDS["stop"](env)
        self.waiting(env, new_session(env, "ls-3"), "T-1", workers=["T-1"])


class ApprovedTaskTest(Case):
    def test_unchanged_approval_is_neither_asked_nor_sent_again(self):
        for end in ("stop", "cap"):
            env = self.env(max_tasks=1 if end == "cap" else 2)
            with self.subTest(end=end):
                env.start(session_id="ls-1")
                env.loop().approve("확인")
                st = env.loop().run(max_steps=60) if end == "cap" else env.loop().stop("끝")
                self.assertEqual(st.phase, Phase.STOPPED)
                self.waiting(env, new_session(env), "T-2", workers=["T-1", "T-2"])
                self.assertEqual(approve_and_go_on(env).phase, Phase.DONE)
                st = new_session(env, "ls-3")  # and nothing is left to ask when all of it is approved
                self.assertEqual((st.phase, sent(env)), (Phase.DONE, ["T-1", "T-2"]), st.message)

    def test_changed_approval_is_asked_once_for_all(self):
        for change in (empty_commit, commit, edit_plan):
            env = self.env()
            with self.subTest(change=change.__name__):
                env.start(session_id="ls-1")
                approve_and_go_on(env)
                self.assertEqual(approve_and_go_on(env).phase, Phase.DONE)
                change(env)
                st = new_session(env)
                self.waiting(env, st, "T-1", workers=["T-1", "T-2"])
                self.assertIn("T-1, T-2 재승인 필요", st.message)
                st = approve_and_go_on(env)
                self.assertEqual((st.phase, st.approved), (Phase.DONE, ["T-1", "T-2"]), st.message)
                self.assertEqual(new_session(env, "ls-3").phase, Phase.DONE)
                self.assertEqual(sent(env), ["T-1", "T-2"])

    def test_changed_approval_holds_back_the_next_task(self):
        env = self.env()
        env.start(session_id="ls-1")
        env.loop().approve("확인")
        ENDS["stop"](env)
        commit(env)
        self.waiting(env, new_session(env), "T-1", workers=["T-1"])
        env.loop().reset("아직 승인하지 않음")  # a reset does not turn into the approval either, nor into a Worker
        self.waiting(env, env.loop().run(max_steps=60), "T-1", workers=["T-1"])
        self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-2"])

    def test_earlier_approval_does_not_cover_a_task_that_is_sent_again(self):
        env = self.env()
        env.start(session_id="ls-1")
        env.loop().approve("확인")
        env.loop().stop("끝")
        self.waiting(env, new_session(env), "T-2", workers=["T-1", "T-2"])  # T-1's approval still applies
        env.checks.outcomes = [(1, FAIL_STDERR)]
        self.assertEqual(approve_and_go_on(env).phase, Phase.BLOCKED)
        env.loop().reset("T-1을 고치게 함")
        self.waiting(env, env.loop().run(max_steps=60), "T-1", approved=["T-2"], workers=["T-1", "T-2", "T-1"])
        env.loop().reset("아직 승인하지 않음")
        self.waiting(env, env.loop().run(max_steps=60), "T-1", approved=["T-2"], workers=["T-1", "T-2", "T-1", "T-1"])

    def test_approved_task_that_is_sent_again_needs_a_new_approval(self):
        env = self.env()
        env.start(session_id="ls-1")
        approve_and_go_on(env)
        env.checks.outcomes = [(1, FAIL_STDERR)]
        st = approve_and_go_on(env)  # T-2's commit broke T-1
        self.assertEqual((st.phase, st.task), (Phase.BLOCKED, "T-1"), st.message)
        env.loop().reset("T-1을 고치게 함")
        self.waiting(env, env.loop().run(max_steps=60), "T-1", approved=["T-2"], workers=["T-1", "T-2", "T-1"])
        env.loop().reset("아직 승인하지 않음")
        env.loop().stop("끝")
        self.assertIn("T-1", run_cli("--home", str(env.home), "status")[1].split("승인하지 않은 작업:")[1].splitlines()[0])
        self.waiting(env, new_session(env), "T-1", workers=["T-1", "T-2", "T-1"])  # T-2's approval still applies
        st = approve_and_go_on(env)
        self.assertEqual((st.phase, sent(env)), (Phase.DONE, ["T-1", "T-2", "T-1"]), st.message)

    def test_changed_check_definition(self):
        env = self.env(cls=ChecksEnv)
        env.start(session_id="ls-1")
        env.loop().approve("확인")
        env.loop().stop("끝")
        self.waiting(env, new_session(env), "T-2", workers=["T-1", "T-2"])
        env.loop().approve("확인")
        env.loop().stop("끝")
        env.set_allowlist(lint_entry(timeout=61))
        env.approve()
        self.waiting(env, new_session(env, "ls-3"), "T-1", workers=["T-1", "T-2"])

    def test_changed_check_of_an_approved_task_below_a_waiting_one(self):
        env = self.env(cls=ChecksEnv)
        env.start(session_id="ls-1")
        approve_and_go_on(env)
        env.loop().stop("끝")
        env.set_allowlist(lint_entry(timeout=61))  # only T-1 uses it; what T-2 waits with is unchanged
        env.approve()
        st = new_session(env)
        self.waiting(env, st, "T-1", workers=["T-1", "T-2"])
        self.assertIn("재승인 필요", st.message)
        self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-2"])

    def test_a_checks_list_that_no_task_uses_is_no_change(self):
        env = self.env()
        env.start(session_id="ls-1")
        env.loop().approve("확인")
        env.loop().stop("끝")
        listed = ChecksEnv(self)  # only for its allowlist file
        self.waiting(env, new_session(env, checks=str(listed.allow)), "T-2", workers=["T-1", "T-2"])


class PersonsOwnResultTest(Case):
    def test_never_sent_task_needs_no_approval_in_any_session(self):
        for end in ENDS:
            env = self.env()
            with self.subTest(end=end):
                verify(env, "T-1")
                self.waiting(env, env.start(session_id="ls-1"), "T-2", workers=["T-2"])
                ENDS[end](env)
                self.waiting(env, new_session(env), "T-2", workers=["T-2"])
                st = approve_and_go_on(env)
                self.assertEqual((st.phase, st.approved, sent(env)), (Phase.DONE, ["T-2"], ["T-2"]), st.message)

    def test_everything_verified_by_the_person_is_done(self):
        env = self.env()
        verify(env, "T-1")
        verify(env, "T-2")
        self.assertEqual(env.start().phase, Phase.DONE)
        env.loop().stop("끝")
        self.assertEqual((new_session(env).phase, sent(env)), (Phase.DONE, []))

    def test_persons_verify_of_a_workers_result_is_not_an_approval(self):
        env = self.env()
        self.first(env)
        commit(env)
        verify(env, "T-1")
        self.waiting(env, new_session(env), "T-1", workers=["T-1"])


class OlderRecordTest(Case):
    """States written before ``approvals`` existed; a missing fact is asked, never assumed."""

    def test_stopped_while_waiting(self):
        env = self.env()
        before = env.start(session_id="ls-1")
        ENDS["stop"](env)
        older(env)
        st = new_session(env)
        self.waiting(env, st, "T-1", workers=["T-1"])
        self.assertEqual(st.verified_target, before.verified_target)
        self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-2"])

    def test_without_a_target(self):
        env = self.env()
        env.start(session_id="ls-1")
        ENDS["stop"](env)
        older(env, verified_target=None)
        self.waiting(env, new_session(env), "T-1", workers=["T-1"])
        self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-2"])

    def test_reset_or_replaced_by_a_later_session(self):
        for replaced in (False, True):
            env = self.env()
            with self.subTest(replaced=replaced):
                self.first(env, "reset")
                older(env, **({"tasks_started": []} if replaced else {}))  # then only the events and handoff@1 know
                self.waiting(env, new_session(env), "T-1", workers=["T-1"])

    def test_events_that_are_gone(self):
        env = self.env()
        self.first(env, "reset")
        older(env, tasks_started=[], events=[])
        self.waiting(env, new_session(env), "T-1", workers=["T-1"])

    def test_approvals_are_confirmed_once_together(self):
        for replaced in (False, True):
            env = self.env()
            with self.subTest(replaced=replaced):
                env.start(session_id="ls-1")
                approve_and_go_on(env)
                approve_and_go_on(env)
                older(env, **({"tasks_started": [], "approved": []} if replaced else {}))
                st = new_session(env)
                self.waiting(env, st, "T-1", workers=["T-1", "T-2"])
                self.assertIn("T-1, T-2 재승인 필요", st.message)
                self.assertEqual(approve_and_go_on(env).phase, Phase.DONE)
                self.assertEqual(new_session(env, "ls-3").phase, Phase.DONE)

    def test_send_that_never_started_is_not_a_workers_result(self):
        env = self.env()
        env.worker.behaviours[0] = CommandLaunchError("no CLI")
        self.assertEqual(env.start(session_id="ls-1").phase, Phase.BLOCKED)
        env.loop().stop("끝")
        verify(env, "T-1")
        older(env, tasks_started=[])
        self.waiting(env, new_session(env), "T-2", workers=["T-1", "T-2"])

    def test_state_folder_that_never_saw_the_worker(self):
        env = self.env()
        self.first(env)
        old, env.home = env.home, env.home.with_name("home-2")
        env.home.mkdir()
        (env.home / "config.json").write_bytes((old / "config.json").read_bytes())
        (env.home / "confirmations.json").write_bytes((old / "confirmations.json").read_bytes())
        self.waiting(env, new_session(env), "T-1", workers=["T-1"])
        self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-2"])

    def test_unreadable_execution_record_accepts_nothing(self):
        env = self.env()
        verify(env, "T-1")
        verify(env, "T-2")
        handoff_path(env.results).write_text("{", encoding="utf-8")
        st = env.start()
        self.assertNotEqual(st.phase, Phase.DONE, st.message)
        self.assertEqual(sent(env), [])


class StoredFormTest(Case):
    def test_both_backends_keep_the_same_records(self):
        docs = []
        for self.store in (False, True):
            env = self.env()
            env.start(session_id="ls-1")
            approve_and_go_on(env)
            ENDS["reset"](env)
            env.loop().start(env.session(session_id="ls-2"))
            records = state_document(env.loop().state_backend().read())["approvals"]["earlier"]
            docs.append([(r["task"], r["session"], r["approved"], bool(r["basis"]), sorted(r["pending"] or ()))
                         for r in records])
        self.assertEqual(docs[0], docs[1])
        self.assertEqual([d[:4] for d in docs[0]], [("T-2", "ls-1", False, False), ("T-1", "ls-1", True, True)])

    def test_import_and_export_keep_what_is_unapproved(self):
        for end in ("stop", "reset"):
            with self.subTest(end=end):
                env = Env(self, behaviours=[{}, {}])
                self.first(env, end)
                import_home(env.home)
                self.waiting(env, new_session(env), "T-1", workers=["T-1"])
                env.loop().stop("끝")
                out = env.home.with_name("exported")
                code, _, err = run_cli("--home", str(env.home), "export-store", "--out", str(out))
                self.assertEqual(code, 0, err)
                exported = next(out.rglob("loop-state.json"))
                self.assertEqual(json.loads(exported.read_text(encoding="utf-8")),
                                 state_document(env.loop().state_backend().read()))
                env.home = exported.parent  # back on JSON
                for name in ("config.json", "confirmations.json"):
                    if not (env.home / name).exists():
                        (env.home / name).write_bytes((out.with_name("home") / name).read_bytes())
                self.waiting(env, new_session(env, "ls-3"), "T-1", workers=["T-1"])

    def test_import_after_an_approval_of_local_results(self):
        env = self.env()
        self.first(env)
        commit(env)
        new_session(env)
        env.loop().approve("확인")
        import_home(env.home)
        self.assertEqual(len(rows(env, "SELECT * FROM approvals")), 1)
        self.waiting(env, env.loop().run(max_steps=60), "T-2", approved=["T-1"], workers=["T-1", "T-2"])
        ENDS["stop"](env)
        self.waiting(env, new_session(env, "ls-3"), "T-2", workers=["T-1", "T-2"])

    def test_store_shows_who_approved_a_closed_run(self):
        self.store = True
        env = self.env()
        self.first(env)
        st = new_session(env)
        env.loop().approve("확인함")
        self.assertEqual(rows(env, f"SELECT state FROM runs WHERE id = '{st.attempt}'"), [("cancelled",)])
        event, = rows(env, f"SELECT payload_json FROM run_events WHERE run_id = '{st.attempt}' AND kind = 'approved'")
        self.assertEqual(json.loads(event[0]), {"note": "확인함", "session": "ls-2"})

    def test_field_is_absent_until_a_worker_was_sent(self):
        env = Env(self)
        env.loop().start(env.session())
        self.assertNotIn("approvals", json.loads((env.home / "loop-state.json").read_text(encoding="utf-8")))

    def test_damaged_records_are_refused(self):
        env = Env(self, behaviours=[{}])
        self.first(env, "reset")
        doc = json.loads((env.home / "loop-state.json").read_text(encoding="utf-8"))
        good = doc["approvals"]
        self.assertEqual(state_document(parse_state(json.loads(json.dumps(doc))))["approvals"], good)
        record = good["earlier"][0]
        for bad in ([], {"earlier": {}}, {"later": []}, {"earlier": [{**record, "approved": "no"}]},
                    {"earlier": [{k: v for k, v in record.items() if k != "approved"}]},
                    {"earlier": [{**record, "pending": {"task": "T-1"}}]}, {"standing": "T-1"},
                    {"asking": {"tasks": [], "target": None, "again": False}}, {"basis": {"head": "x"}}):
            with self.subTest(bad=bad), self.assertRaises(StateError):
                parse_state({**doc, "approvals": bad})
        self.assertIsNone(LoopState().approvals)


class ProcessRestartTest(Case):
    SCRIPT = """
import json, sys
from pathlib import Path
from test_loop import Checks, Clock, LoopEnv, OrcaCliAdapter, BOUND_ENV, FAKE_CLI, ScriptedOrca, Worker
root, step = Path(sys.argv[1]), sys.argv[2]
env = LoopEnv.__new__(LoopEnv)
env.repo, env.home, env.plan, env.results = root/"repo", root/"home", root/"files"/"plan.json", root/"files"/"results.json"
env.clock, env.orca, env.checks, env.notes, env.max_tasks = Clock(), ScriptedOrca(), Checks([]), [], 2
env.worker = Worker(env, [{"shows": []}])
env.adapter = OrcaCliAdapter(env.orca, FAKE_CLI, environ=dict(BOUND_ENV))
loop = env.loop()
if step == "start":
    loop.start(env.session(session_id="ls-2"))
if step == "approve":
    st = loop.approve("ok")
else:
    st = loop.run(max_steps=60)
print(json.dumps([st.phase.value, st.task, st.approved, len(env.worker.specs)]))
"""

    def test_each_step_in_its_own_process(self):
        env = self.env(behaviours=1)
        self.first(env)

        def step(name, env=env):
            done = subprocess.run([sys.executable, "-c", self.SCRIPT, str(env.repo.parent), name],
                                  capture_output=True, text=True, encoding="utf-8", timeout=120,
                                  env={**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / 'src'), str(ROOT / 'tests')])})
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout.splitlines()[-1])

        self.assertEqual(step("start"), ["approval_pending", "T-1", [], 0])
        self.assertEqual(step("run"), ["approval_pending", "T-1", [], 0])  # running again is not an answer
        self.assertEqual(step("approve"), ["idle", None, ["T-1"], 0])


class UnapprovedTaskSqliteTest(UnapprovedTaskTest):
    store = True


class ChangedTargetSqliteTest(ChangedTargetTest):
    store = True


class ApprovedTaskSqliteTest(ApprovedTaskTest):
    store = True


class PersonsOwnResultSqliteTest(PersonsOwnResultTest):
    store = True


class OlderRecordSqliteTest(OlderRecordTest):
    store = True


class ProcessRestartSqliteTest(ProcessRestartTest):
    store = True


class CrossReviewTest(Case):
    """Only on SQLite: a cross review needs the store."""

    CROSS = {"account_alias": "work", "providers": ["claude", "codex"]}

    def reviewed(self, verdicts=("pass", "pass", "pass")):
        env = Env(self)
        setup_review(env, verdicts)
        st = env.loop().run(max_steps=60)
        self.assertEqual((st.phase, env.agents), (Phase.APPROVAL_PENDING, ["claude", "codex"]), st.message)
        return env, st

    def test_passed_review_is_asked_again_without_a_worker(self):
        for end in ENDS:
            with self.subTest(end=end):
                env, before = self.reviewed()
                ENDS[end](env)
                st = new_session(env, **self.CROSS)
                self.assertEqual((st.phase, st.task, st.approved, env.agents),
                                 (Phase.APPROVAL_PENDING, "T-1", [], ["claude", "codex"]), st.message)
                self.assertEqual((st.candidate, st.review_hash), (before.candidate, before.review_hash))
                self.assertEqual(rows(env, "SELECT * FROM approvals"), [])
                with self.assertRaisesRegex(LoopRefused, "models-checked"):
                    env.loop().approve("확인")
                env.loop().approve("확인", "두 화면에서 모델을 봄")
                self.assertEqual(len(rows(env, "SELECT * FROM approvals")), 1)
                st = env.loop().run(max_steps=60)
                self.assertEqual((st.phase, st.task, st.approved, len(env.agents)),
                                 (Phase.APPROVAL_PENDING, "T-2", ["T-1"], 4), st.message)

    def test_older_approval_with_its_review_still_applies(self):
        env, _ = self.reviewed()
        env.loop().approve("확인", "두 화면에서 모델을 봄")
        env.loop().stop("끝")
        older(env)
        st = new_session(env, **self.CROSS)
        self.assertEqual((st.phase, st.task, len(env.agents)), (Phase.APPROVAL_PENDING, "T-2", 4), st.message)

    def test_approved_task_is_not_sent_again(self):
        env, before = self.reviewed()
        env.loop().approve("확인", "두 화면에서 모델을 봄")
        env.loop().stop("끝")
        st = new_session(env, **self.CROSS)
        self.assertEqual((st.phase, st.task, len(env.agents)), (Phase.APPROVAL_PENDING, "T-2", 4), st.message)
        self.assertEqual(st.last_approval, before.candidate)  # and goes on being watched for changes
        env.loop().stop("끝")
        st = new_session(env, "ls-3", **self.CROSS)  # T-1 approved, T-2 waiting on top of it
        self.assertEqual((st.phase, st.task, len(env.agents)), (Phase.APPROVAL_PENDING, "T-2", 4), st.message)
        env.loop().approve("확인", "두 화면에서 모델을 봄")
        self.assertEqual(env.loop().run(max_steps=60).phase, Phase.DONE)
        self.assertEqual((new_session(env, "ls-4", **self.CROSS).phase, len(env.agents)), (Phase.DONE, 4))

    def test_changed_code_or_plan_needs_a_new_review(self):
        for approve in (False, True):
            for change in (commit, edit_plan):
                with self.subTest(approve=approve, change=change.__name__):
                    env, _ = self.reviewed()
                    if approve:
                        env.loop().approve("확인", "두 화면에서 모델을 봄")
                    env.loop().stop("끝")
                    change(env)
                    st = new_session(env, **self.CROSS)
                    self.assertEqual((st.phase, st.task, st.approved, env.agents),
                                     (Phase.APPROVAL_PENDING, "T-1", [], ["claude", "codex"] * 2), st.message)

    def test_review_that_was_not_done_is_not_a_pass(self):
        env = Env(self)
        setup_review(env, ("pass", "pass"))
        env.loop().run(max_steps=60)
        backend = env.loop().state_backend()
        st = backend.read()
        st.review_hash = "0" * 64
        backend.save(st, st.updated_at)
        env.loop().stop("끝")
        st = new_session(env, **self.CROSS)
        self.assertEqual((st.phase, st.task, len(env.agents)), (Phase.APPROVAL_PENDING, "T-1", 4), st.message)

    def test_reset_in_the_new_session_sends_it_again(self):
        env, _ = self.reviewed()
        env.loop().stop("끝")
        new_session(env, **self.CROSS)
        env.loop().reset("다시 시킴")
        st = env.loop().run(max_steps=60)
        self.assertEqual((st.phase, st.task, env.agents), (Phase.APPROVAL_PENDING, "T-1", ["claude", "codex"] * 2), st.message)

    def test_single_provider_approval_does_not_stand_for_a_review(self):
        env = Env(self, behaviours=[{}])
        use_store(env)
        env.start(session_id="ls-1")
        env.loop().approve("확인")
        env.loop().stop("끝")
        confirm(env, "codex")
        for provider in ("claude", "codex"):
            observe(env, 0, provider=provider, seconds=3000)
        enable_agents(env, ("pass",))
        st = new_session(env, **self.CROSS)
        self.assertEqual((st.phase, st.task, env.agents), (Phase.APPROVAL_PENDING, "T-1", ["claude", "codex"]), st.message)


if __name__ == "__main__":
    unittest.main()
