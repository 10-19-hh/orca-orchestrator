"""Counterexamples of independent review r1, kept as regression tests. One class per finding."""

from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from orca_orchestrator.loop import engine, gate, worktree
from orca_orchestrator.loop import state as loop_state
from orca_orchestrator.loop.engine import LoopRefused, iso
from orca_orchestrator.loop.state import JsonStateBackend, Phase, StateError, StoreStateBackend, select_backend
from orca_orchestrator.orca.workers import StartDisposition
from orca_orchestrator.store import StoreError, open_store
from orca_orchestrator.store.importer import ImportRefused, import_home
from orca_orchestrator.store.runs import RunLedger
from orca_orchestrator.store.store import new_store
from orca_orchestrator.tasks.handoff import ClaimRefused, ProbeState, claim_task, read_attempts
from orca_orchestrator.tasks.locks import hold
from orca_orchestrator.tasks.verification import load_plan
from orca_orchestrator.tasks.worker_runs import WORKER_CHECK

from test_loop import EXITED, T0, WORKING, Env, git
from test_loop_cross_review import setup_review
from test_loop_scheduler import observe
from test_loop_store import run_cli, use_store
from test_store_runs import LedgerTestCase, seen
from test_workers import FakeShow

CHECKED = "두 터미널의 모델 표시 확인"


def rows(env, sql):
    with open_store(env.home / "store.db", readonly=True) as store:
        return [tuple(r) for r in store.query(sql)]


def slow(env, target, name, seconds, when=lambda: True):
    """``target.name`` takes ``seconds`` of the fake clock."""

    real = getattr(target, name)

    def wrapper(*args, **kw):
        if when():
            env.clock.sleep(seconds)
        return real(*args, **kw)

    return mock.patch.object(target, name, wrapper)


class TimeIsCheckedAgainByTheSend(unittest.TestCase):
    """Blocker 1: the cap or the reset passed between the checks and worker-start."""

    def env(self, reset, **session):
        env = Env(self, behaviours=[{"shows": [EXITED]}])
        use_store(env)
        observe(env, 1, seconds=reset)
        env.loop().start(env.session(account_alias="work", **session))
        return env

    def assert_refused_in_ledger(self, env):
        self.assertEqual(env.worker.specs, [])
        self.assertEqual(rows(env, "SELECT state, dispatch_id FROM runs"), [("failed", None)])
        ((result,),) = rows(env, "SELECT result_json FROM command_receipts WHERE scope = 'dispatch'")
        self.assertEqual(json.loads(result)["disposition"], StartDisposition.NOT_STARTED.value)
        ((payload,),) = rows(env, "SELECT payload_json FROM run_events WHERE kind = 'transition' ORDER BY seq DESC LIMIT 1")
        self.assertIn("전송 거부", json.loads(payload)["reason"])
        (attempt,) = read_attempts(env.results)[0]
        self.assertEqual((attempt.state.value, attempt.last_run.end.value), ("ended", "not_started"))

    def test_session_cap_passes_at_each_step_before_the_send(self):
        for target, name in ((RunLedger, "claim"), (engine, "record_worker_start")):
            with self.subTest(slow=name):
                env = self.env(3600, max_minutes=1)
                with slow(env, target, name, 61):
                    st = env.loop().run(max_steps=5)
                self.assertEqual(st.phase, Phase.STOPPED, st.message)
                self.assertIn("세션 시간 상한 1분", st.message)
                self.assertIsNotNone(st.session.ended_at)
                self.assertEqual(st.tasks_started, [])
                self.assert_refused_in_ledger(env)

    def test_usage_reset_passes_then_a_new_observation_sends_once(self):
        env = self.env(30)
        with slow(env, RunLedger, "claim", 31):
            st = env.loop().run(max_steps=5)
        self.assertEqual(st.phase, Phase.RECHECK_REQUIRED, st.message)
        self.assertIsNone(st.session.ended_at)
        self.assert_refused_in_ledger(env)
        observe(env, 1, seconds=3600)
        self.assertEqual(env.loop().run(max_steps=100).phase, Phase.APPROVAL_PENDING)
        self.assertEqual(len(env.worker.specs), 1)

    def test_json_backend_checks_the_cap_too(self):
        env = Env(self, behaviours=[{}])
        env.loop().start(env.session(max_minutes=1))
        with slow(env, engine, "claim_task", 61):
            st = env.loop().run(max_steps=5)
        self.assertEqual((st.phase, env.worker.specs), (Phase.STOPPED, []))

    def test_review_refused_before_the_send_is_not_spent(self):
        env = Env(self)
        setup_review(env)
        with slow(env, RunLedger, "claim", 3001, when=lambda: env.agents == ["claude"]):
            st = env.loop().run(max_steps=50)
        self.assertEqual((st.phase, env.agents), (Phase.RECHECK_REQUIRED, ["claude"]), st.message)
        self.assertEqual(st.review_rounds, {"T-1": 0})
        for p in ("claude", "codex"):
            observe(env, 0, provider=p, seconds=3000)
        st = env.loop().run(max_steps=50)
        self.assertEqual((st.phase, env.agents), (Phase.APPROVAL_PENDING, ["claude", "codex"]), st.message)
        self.assertEqual(st.review_rounds, {"T-1": 1})


class OneStateFolderPerWorktree(unittest.TestCase):
    """Blocker 2: a second state folder on the same worktree."""

    def second(self, env, *, store=True):
        other = copy.copy(env)
        other.home = env.home.with_name("home-2")
        other.results = env.results.with_name("results-2.json")
        gate.allow_worktree(other.home, env.repo)
        gate.record_confirmation(other.home, gate.BillingConfirmation("claude", True, True, True, iso(T0), "test"))
        if store:
            use_store(other)
        return other

    def first(self, *, store=True, **behaviour):
        env = Env(self, behaviours=[{"shows": [WORKING], "handoff": None, "commit": False, **behaviour}, {}, {}])
        if store:
            use_store(env)
        env.loop().start(env.session())
        self.assertEqual(env.loop().run(max_steps=2).phase, Phase.WAITING)
        return env

    def assert_refused(self, other, text, sent=1, phase=Phase.RECONCILE):
        st = other.loop().run(max_steps=5)
        self.assertEqual((st.phase, len(other.worker.specs)), (phase, sent), st.message)
        self.assertIn(text, st.message)

    def test_running_task_is_not_sent_again_from_another_folder(self):
        for a, b in ((True, True), (False, False)):
            with self.subTest(first_on_store=a, second_on_store=b):
                env = self.first(store=a)
                other = self.second(env, store=b)
                other.loop().start(other.session())
                self.assert_refused(other, "T-1 waiting_handoff")
                if b:
                    self.assertEqual(rows(other, "SELECT * FROM runs WHERE state NOT IN ('cancelled', 'failed')"), [])
                other.loop().reset("확인")  # the second folder's own note does not free the first one's task
                self.assert_refused(other, "T-1 waiting_handoff")
                env.loop().stop("그만")
                other.loop().reset("확인")
                self.assert_refused(other, "T-1 reconcile")
                env.loop().reset("Orca에서 Worker 종료 확인")
                other.loop().reset("첫 폴더 정리 확인")
                self.assertEqual(other.loop().run(max_steps=100).phase, Phase.APPROVAL_PENDING)
                self.assertEqual(len(env.worker.specs), 2)
                env.loop().start(env.session())  # its session ended with the stop
                self.assert_refused(env, "T-1 approval_pending", sent=2)  # and the other way round

    def test_task_between_runs_still_holds_the_worktree(self):
        """No active run in the first store, but its task is not over (a review has to follow)."""

        env = Env(self)
        setup_review(env)
        st = env.loop().run(max_steps=3)
        self.assertEqual(st.phase, Phase.REVIEW_READY)
        self.assertEqual(rows(env, "SELECT state FROM runs"), [("succeeded",)])
        other = self.second(env)
        other.loop().start(other.session())
        self.assert_refused(other, "T-1 review_ready")

    def test_process_that_died_while_sending(self):
        env = Env(self, behaviours=[{}, {}])
        use_store(env)
        env.loop().start(env.session())
        loop = env.loop()
        loop.send = mock.Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            loop.run(max_steps=5)
        other = self.second(env)
        other.loop().start(other.session())
        self.assert_refused(other, "T-1 dispatching", sent=0)

    def test_folder_that_is_gone_or_lost_its_state(self):
        env = self.first()
        other = self.second(env)
        other.loop().start(other.session())
        (env.home / "store.db").rename(env.home / "moved.db")
        self.assert_refused(other, "세션 상태가 없음")
        shutil.rmtree(env.home)
        other.loop().reset("확인")
        self.assert_refused(other, worktree.HOLDER_FILE)
        (worktree.holder_folder(env.repo) / worktree.HOLDER_FILE).unlink()  # what the message asks the person to do
        other.loop().reset("Orca에서 종료 확인")
        self.assertEqual(other.loop().run(max_steps=100).phase, Phase.APPROVAL_PENDING)

    def test_unreadable_record_and_busy_lock(self):
        env = Env(self, behaviours=[{}])
        use_store(env)
        env.loop().start(env.session())
        folder = worktree.holder_folder(env.repo)
        folder.mkdir()
        held = hold(folder / worktree.LOCK_FILE)
        try:
            self.assert_refused(env, "보내는 중", sent=0, phase=Phase.BLOCKED)
        finally:
            held.release()
        env.loop().reset("확인")
        (folder / worktree.HOLDER_FILE).write_text("{", encoding="utf-8")
        self.assert_refused(env, "읽을 수 없어", sent=0)

    def test_the_worktree_is_one_however_it_is_spelled(self):
        env = Env(self)
        here = worktree.holder_folder(env.repo)
        self.assertEqual(git(env.repo, "status", "--porcelain"), "")
        linked = env.repo.with_name("linked")
        git(env.repo, "worktree", "add", "-q", "--detach", str(linked))
        self.assertNotEqual(worktree.holder_folder(linked), here)
        self.assertTrue(os.path.samefile(worktree.holder_folder(env.repo / "src").parent, here.parent))
        if os.name == "nt":
            import _winapi

            alias = env.repo.with_name("alias")
            _winapi.CreateJunction(str(env.repo), str(alias))
            self.addCleanup(os.rmdir, alias)
            self.assertTrue(os.path.samefile(worktree.holder_folder(alias).parent, here.parent))


class ImportSwitchesTheStoreAtOnce(unittest.TestCase):
    """Major 3: the backend is chosen under loop.lock and a refused import publishes nothing."""

    def json_session(self):
        env = Env(self, behaviours=[{}])
        env.loop().start(env.session())
        return env

    def test_import_that_finishes_just_before_the_lock(self):
        env = self.json_session()
        before = (env.home / "loop-state.json").read_bytes()
        real, imported = loop_state.single_writer, []

        def late(home):
            if not imported:
                imported.append(import_home(home))
            return real(home)

        with mock.patch.object(loop_state, "single_writer", late):
            self.assertEqual(env.loop().stop("중지").phase, Phase.STOPPED)
        self.assertEqual(len(imported), 1)
        self.assertEqual(StoreStateBackend(env.home).read().phase, Phase.STOPPED)
        self.assertEqual((env.home / "loop-state.json").read_bytes(), before)

    def test_session_approved_for_the_other_backend(self):
        env = Env(self)
        use_store(env)
        with self.assertRaisesRegex(LoopRefused, "바뀜"):
            env.loop().start(env.session(), approved_on="json")
        self.assertIsNone(select_backend(env.home).read().session)

    def test_refused_import_keeps_the_json_session(self):
        env = self.json_session()
        plan = json.loads(env.plan.read_text(encoding="utf-8"))
        plan["tasks"][1]["depends_on"] = ["T-9"]
        env.plan.write_text(json.dumps(plan), encoding="utf-8")
        with self.assertRaises(ImportRefused):
            import_home(env.home)
        self.assertIsInstance(select_backend(env.home), JsonStateBackend)
        code, out, err = run_cli("--home", str(env.home), "status", "--json")
        self.assertEqual((code, json.loads(out)["session"]["session_id"]), (0, "ls-test"), err)

    def test_empty_store_next_to_a_json_session_is_not_an_empty_session(self):
        env = self.json_session()
        use_store(env)  # what a failed import used to leave
        with self.assertRaisesRegex(StateError, "import-store"):
            select_backend(env.home).read()
        self.assertEqual(run_cli("--home", str(env.home), "status")[0], 2)
        with self.assertRaises(StateError):
            env.loop().run(max_steps=1)
        self.assertEqual(run_cli("--home", str(env.home), "import-store")[0], 0)
        self.assertEqual(select_backend(env.home).read().session.session_id, "ls-test")

    def test_new_store_is_all_or_nothing(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Path(tmp.name) / "store.db"

        def names():
            return sorted(p.name for p in db.parent.iterdir())

        with self.assertRaises(ZeroDivisionError):
            with new_store(db) as store:
                with store.write() as tx:
                    tx.execute("INSERT INTO tasks (id, title) VALUES ('T', 't')")
                self.assertFalse(db.exists())
                raise ZeroDivisionError
        self.assertEqual(names(), ["store.db.writer.lock"])
        wal = Path(f"{db}-wal")
        wal.write_bytes(b"left by a store that was moved away")
        with self.assertRaisesRegex(StoreError, "store.db-wal"):
            with new_store(db):
                self.fail("built over another store's WAL")
        wal.unlink()
        with new_store(db) as store:
            with self.assertRaises(StoreError):  # two imports to one path: the second has to wait
                with new_store(db):
                    pass
            with store.write() as tx:
                tx.execute("INSERT INTO tasks (id, title) VALUES ('T', 't')")
        self.assertEqual(names(), ["store.db", "store.db.writer.lock"])
        with self.assertRaisesRegex(StoreError, "이미 있는"):
            with new_store(db):
                self.fail("replaced a store")
        with open_store(db, readonly=True) as store:
            self.assertEqual(store.query("SELECT id FROM tasks")[0][0], "T")


class ReplyWithoutRunIdIsNoProof(LedgerTestCase):
    """Major 4: Orca's reply has to name the stored Run before it can prove an end."""

    def test_observe_stores_no_exit(self):
        run_id = self.running()
        found = self.ledger.observe(run_id, FakeShow(seen("succeeded", "exited", "released", run=None)))
        self.assertEqual((found.state, found.reply), ("unknown", None))
        self.assertIn("Run ID가 없음", found.why)
        self.assertIsNone(self.ledger.observation(run_id)["exit_json"])
        self.assertFalse(self.ledger.exit_proven(self.ledger.get(run_id)))
        self.assertEqual(self.ledger.observe(run_id, FakeShow(seen("succeeded", "exited", "released"))).state, "exited")
        self.assertEqual(json.loads(self.ledger.observation(run_id)["exit_json"])["orca_run"], "run_0123456789ab")

    def test_polling_and_restart_judge_it_alike(self):
        for store in (True, False):
            with self.subTest(store=store):
                env = Env(self, behaviours=[{"shows": [{**EXITED, "runId": None}, {**EXITED, "runId": None}, EXITED]}])
                if store:
                    use_store(env)
                env.loop().start(env.session())
                st = env.loop().run(max_steps=3)  # dispatch, then two polls in the same process
                self.assertEqual((st.phase, env.checks.calls), (Phase.WAITING, []))
                if store:
                    self.assertEqual(rows(env, "SELECT exit_json FROM run_observations"), [(None,)])
                self.assertEqual(env.loop().run(max_steps=50).phase, Phase.APPROVAL_PENDING)
        env = Env(self, behaviours=[{"shows": [WORKING]}])
        use_store(env)
        env.loop().start(env.session())
        env.loop().run(max_steps=2)
        env.orca.shows["d-1"] = [{**EXITED, "runId": None}]
        st = env.loop().run(max_steps=5)
        self.assertEqual(st.phase, Phase.RECONCILE)
        self.assertIn("Run ID가 없음", st.message)
        self.assertEqual(rows(env, "SELECT exit_json FROM run_observations"), [(None,)])

    def test_next_claim_does_not_take_it_for_an_end(self):
        env = Env(self, behaviours=[{"shows": [WORKING]}])
        env.loop().start(env.session())
        env.loop().run(max_steps=2)
        (attempt,) = read_attempts(env.results)[0]
        env.orca.shows["d-1"] = [{**EXITED, "runId": None}]
        probe = env.loop()._probe()
        self.assertIs(probe.status(attempt, attempt.last_run), ProbeState.UNKNOWN)
        plan = load_plan(env.plan)
        with self.assertRaises(ClaimRefused) as caught:
            claim_task(env.plan, env.results, plan, "T-1", (WORKER_CHECK,), repo=env.repo, probe=probe)
        self.assertEqual(caught.exception.kind, ClaimRefused.UNRESOLVED)
        self.assertFalse(read_attempts(env.results)[0][0].resolved)
        env.orca.shows["d-1"] = [EXITED]
        claim_task(env.plan, env.results, plan, "T-1", (WORKER_CHECK,), repo=env.repo, probe=probe).close()


class ReviewBudgetSurvivesReset(unittest.TestCase):
    """Major 5: two reviews per task and session, whatever is reset."""

    def test_reset_gives_no_review_back_and_a_new_session_does(self):
        env = Env(self)
        setup_review(env, ["fail", "changes_requested", "pass"])
        self.assertEqual(env.loop().run(max_steps=50).phase, Phase.BLOCKED)
        self.assertEqual(env.loop().reset("확인").review_rounds, {"T-1": 1})
        st = env.loop().run(max_steps=50)  # the one review that is left
        self.assertEqual((st.phase, st.review_rounds), (Phase.BLOCKED, {"T-1": 2}), st.message)
        self.assertEqual(env.loop().reset("확인").review_rounds, {"T-1": 2})
        st = env.loop().run(max_steps=50)
        self.assertEqual(st.phase, Phase.BLOCKED)
        self.assertIn("리뷰 상한 2회", st.message)
        self.assertEqual(env.agents, ["claude", "codex"] * 2)  # not even an implementation that could not be reviewed
        self.assertEqual(rows(env, "SELECT round, verdict FROM reviews ORDER BY rowid"),
                         [(1, "fail"), (2, "changes_requested")])

        env.loop().reset("새 세션으로 진행")
        env.loop().start(env.session(session_id="ls-2", account_alias="work", providers=["claude", "codex"]))
        st = env.loop().run(max_steps=50)
        self.assertEqual((st.phase, st.review_rounds), (Phase.APPROVAL_PENDING, {"T-1": 1}), st.message)
        self.assertEqual(len([e for e in st.events if e["kind"] == "session"]), 2)  # the decision is on record


class ModelIndependenceNeedsAPerson(unittest.TestCase):
    """Major 6: two different self-reported model IDs are not proof of two models."""

    def test_pass_waits_for_what_the_person_checked(self):
        env = Env(self)
        setup_review(env)
        st = env.loop().run(max_steps=50)
        self.assertEqual(st.phase, Phase.APPROVAL_PENDING)
        for text in ("독립성은 미확인", "claude-x", "codex-x", "자기 보고"):
            self.assertIn(text, st.message)
        self.assertIn('"model_identity":"self-reported"', rows(env, "SELECT body FROM reviews")[0][0])
        for statement in ("", "  "):
            with self.assertRaisesRegex(LoopRefused, "models-checked"):
                env.loop().approve("ok", statement)
        self.assertEqual(rows(env, "SELECT * FROM approvals"), [])
        self.assertEqual(select_backend(env.home).read().phase, Phase.APPROVAL_PENDING)

        with mock.patch("orca_orchestrator.loop.__main__.make_loop", return_value=env.loop()):
            code, _, err = run_cli("--home", str(env.home), "approve", "--note", "ok", "--no-run")
            self.assertEqual(code, 2)
            self.assertIn("models-checked", err)
            run_cli("--home", str(env.home), "approve", "--note", "ok", "--no-run", "--models-checked", CHECKED)
        self.assertEqual(rows(env, "SELECT note FROM approvals"), [("ok",)])
        ((payload,),) = rows(env, "SELECT payload_json FROM run_events WHERE kind = 'models_checked'")
        self.assertEqual(json.loads(payload), {"person": CHECKED, "identity": "self-reported",
                                               "implementation": ["claude-x"], "review": "codex-x"})


class SettingsChangeOneAtATime(unittest.TestCase):
    """Minor 7: two confirmations, or two allowed worktrees, recorded side by side."""

    def both(self, home, reader, *changes):
        barrier, real, errors = threading.Barrier(2), getattr(gate, reader), []

        def together(folder):  # without a lock both threads read the same old file here
            value = real(folder)
            try:
                barrier.wait(0.5)
            except threading.BrokenBarrierError:
                pass
            return value

        def call(change):
            try:
                change()
            except Exception as exc:  # noqa: BLE001 - reported below
                errors.append(exc)

        with mock.patch.object(gate, reader, together):
            threads = [threading.Thread(target=call, args=(c,)) for c in changes]
            for t in threads:
                t.start()
            for t in threads:
                t.join(30)
        self.assertEqual(errors, [])

    def test_neither_is_lost(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / "home"
        self.both(home, "read_confirmations", *(
            lambda p=p: gate.record_confirmation(home, gate.BillingConfirmation(p, True, True, True, iso(T0), "t"))
            for p in gate.PROVIDERS))
        self.assertEqual(set(gate.read_confirmations(home)), set(gate.PROVIDERS))
        self.both(home, "read_config", lambda: gate.allow_worktree(home, home),
                  lambda: gate.allow_orca_version(home, "9.9.9"))
        config = gate.read_config(home)
        self.assertEqual((len(config.allowed_worktrees), config.orca_versions), (1, ("9.9.9",)))

    def test_held_lock_is_refused_not_overwritten(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        held = hold(home / "config.json.lock")
        self.addCleanup(held.release)
        with mock.patch.object(gate, "SETTINGS_LOCK_SECONDS", 0.1), self.assertRaises(StateError):
            gate.allow_worktree(home, home)
        self.assertFalse((home / "config.json").exists())


del LedgerTestCase  # its subclass above is what runs here


if __name__ == "__main__":
    unittest.main()
