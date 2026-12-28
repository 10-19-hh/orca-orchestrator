"""An approval is about one Worker run, whichever state folder sent it.

Two state folders can share a repository, a plan and a results file. Reproduced before the fix, on JSON
and SQLite: folder A sends T-1 and a person approves it, folder B sends T-1 again without a new commit
and nobody approves that, and a session back in A goes on to T-2. The commit, the plan and the checks A's
approval was bound to had not changed; only the Worker run had. Scripted Orca and Worker, real Git, real
``verify``.
"""

from __future__ import annotations

import json
import unittest
from unittest import mock

from orca_orchestrator.loop import carryover, state, worktree
from orca_orchestrator.loop.engine import LoopRefused
from orca_orchestrator.loop.state import Phase, StateError, parse_state, state_document
from orca_orchestrator.orca.runner import CommandLaunchError, CommandTimeout
from orca_orchestrator.store.importer import import_home
from orca_orchestrator.tasks import handoff
from orca_orchestrator.tasks.handoff import handoff_path, read_attempts, worker_sent

from test_loop import WORKING, Env, git
from test_loop_cross_review import setup_review
from test_loop_scheduler import observe
from test_loop_session_approval import Case, approve_and_go_on, commit, new_session, older, sent, verify
from test_loop_store import run_cli, use_store

SAME_HEAD = {"commit": False}  # a Worker that reports done without a new commit


def at(env, name, store):
    """Goes on in the state folder ``name``, which has the same allowed worktrees and confirmations."""

    old, env.home = env.home, env.repo.parent / name
    if not env.home.exists():
        env.home.mkdir()
        for file in ("config.json", "confirmations.json"):
            (env.home / file).write_bytes((old / file).read_bytes())
        if store:
            use_store(env)


def runs(env, task):
    """The Worker runs of ``task`` in the shared execution record."""

    return [a.attempt_id for a in read_attempts(env.results)[0] if a.task == task and worker_sent(a)]


def edit_record(env, change):
    path = handoff_path(env.results)
    doc = json.loads(path.read_text(encoding="utf-8"))
    change(doc["attempts"])
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def without_run(run):
    return lambda attempts: attempts.__setitem__(slice(None), [a for a in attempts if a["attempt"] != run])


def holder(env):
    return worktree.holder_folder(env.repo) / worktree.HOLDER_FILE


class Folders(Case):
    """Folder A ("home") and folder B on their own backends; C has the one B has not."""

    stores = (False, False)

    def a(self, env):
        at(env, "home", self.stores[0])

    def b(self, env):
        at(env, "home-b", self.stores[1])

    def c(self, env):
        at(env, "home-c", not self.stores[1])

    def approved_in_a(self, **kw):
        self.store = self.stores[0]
        env = self.env(**kw)
        self.waiting(env, env.start(session_id="ls-a"), "T-1", workers=["T-1"])
        env.loop().approve("확인")
        env.loop().stop("끝")
        return env

    def again(self, env, behaviour=SAME_HEAD, name="ls-b"):
        """T-1 is sent again from the current folder and nobody approves the result."""

        before = sent(env)
        self.waiting(env, new_session(env, name), "T-1", workers=before)
        env.loop().reset("다시 시킴")
        env.worker.behaviours.insert(0, behaviour)
        self.waiting(env, env.loop().run(max_steps=60), "T-1", workers=[*before, "T-1"])
        env.loop().stop("승인하지 않음")


class SharedRecordTest(Folders):
    """JSON in both folders; the subclasses run the same tests on the other three combinations."""

    def test_run_from_another_folder_overtakes_the_approval(self):
        for behaviour in (SAME_HEAD, {}):  # without and with a new commit
            with self.subTest(behaviour=behaviour):
                env = self.approved_in_a()
                head = git(env.repo, "rev-parse", "HEAD")
                self.b(env)
                self.again(env, behaviour)
                self.assertEqual(git(env.repo, "rev-parse", "HEAD") == head, behaviour is SAME_HEAD)
                self.a(env)
                self.assertIn("승인하지 않은 작업: T-1", run_cli("--home", str(env.home), "status")[1])
                st = new_session(env)
                self.waiting(env, st, "T-1", workers=["T-1", "T-1"])
                self.assertIn(runs(env, "T-1")[1], st.message)
                # approved now, once: neither folder's Worker is sent again and nothing is asked twice
                self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-1", "T-2"])
                env.loop().stop("끝")
                self.waiting(env, new_session(env, "ls-3"), "T-2", workers=["T-1", "T-1", "T-2"])
                self.assertEqual(approve_and_go_on(env).phase, Phase.DONE)
                self.assertEqual((new_session(env, "ls-4").phase, sent(env)), (Phase.DONE, ["T-1", "T-1", "T-2"]))

    def test_third_folder_in_between(self):
        env = self.approved_in_a()
        self.b(env)
        self.again(env)
        self.c(env)
        self.again(env, name="ls-c")
        for go in (self.b, self.a):  # neither the approval in A nor what waited in B is about the last run
            go(env)
            st = new_session(env, "ls-back")
            self.waiting(env, st, "T-1", workers=["T-1"] * 3)
            self.assertIsNone(st.verified_target)
            env.loop().stop("승인하지 않음")
        self.c(env)
        st = new_session(env, "ls-c2")  # C's own run is the last one: its target still waits as it was
        self.waiting(env, st, "T-1", workers=["T-1"] * 3)
        self.assertIsNotNone(st.verified_target)

    def test_unchanged_approval_survives_another_folder(self):
        def look(env):  # asks about T-1 there, and nobody answers
            self.waiting(env, new_session(env, "ls-b"), "T-1", workers=["T-1"])

        def approve(env):
            look(env)
            env.loop().approve("여기서도 확인")

        def not_started(env):  # the send never reached Orca
            look(env)
            env.loop().reset("다시 시킴")
            env.worker.behaviours.insert(0, CommandLaunchError("no CLI"))
            self.assertEqual(env.loop().run(max_steps=60).phase, Phase.BLOCKED)
            env.worker.specs.pop()

        for what in (look, approve, not_started):
            with self.subTest(what=what.__name__):
                env = self.approved_in_a()
                self.b(env)
                what(env)
                env.loop().stop("끝")
                self.a(env)
                self.waiting(env, new_session(env), "T-2", workers=["T-1", "T-2"])

    def test_last_task_is_not_done(self):
        env = self.approved_in_a()
        self.waiting(env, new_session(env), "T-2", workers=["T-1", "T-2"])
        self.assertEqual(approve_and_go_on(env).phase, Phase.DONE)
        self.b(env)
        self.waiting(env, new_session(env, "ls-b"), "T-1", workers=["T-1", "T-2"])
        self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-2"])
        env.loop().reset("T-2를 다시 시킴")
        env.worker.behaviours.insert(0, SAME_HEAD)
        workers = ["T-1", "T-2", "T-2"]
        self.waiting(env, env.loop().run(max_steps=60), "T-2", approved=["T-1"], workers=workers)
        env.loop().stop("승인하지 않음")
        self.a(env)
        self.waiting(env, env.loop().run(max_steps=60), "T-2", approved=["T-2"], workers=workers)  # the session that was done
        env.loop().stop("승인하지 않음")
        self.waiting(env, new_session(env, "ls-3"), "T-2", workers=workers)
        st = approve_and_go_on(env)
        self.assertEqual((st.phase, sent(env)), (Phase.DONE, workers), st.message)


class SharedRecordStoresTest(SharedRecordTest):
    stores = (True, True)


class SharedRecordJsonThenStoreTest(SharedRecordTest):
    stores = (False, True)


class SharedRecordStoreThenJsonTest(SharedRecordTest):
    stores = (True, False)


class OtherFolderTest(Folders):
    """What else can happen between two folders; JSON here, SQLite in the subclass."""

    def test_session_that_goes_on_without_a_new_start(self):
        self.store = self.stores[0]
        env = self.env()
        env.start(session_id="ls-a")
        env.loop().approve("확인")  # idle, not stopped
        self.b(env)
        self.again(env)
        self.a(env)
        st = env.loop().run(max_steps=60)
        self.waiting(env, st, "T-1", approved=["T-1"], workers=["T-1", "T-1"])
        env.loop().reset("승인하지 않음")  # the old approval is gone with it
        env.worker.behaviours.insert(0, SAME_HEAD)
        self.waiting(env, env.loop().run(max_steps=60), "T-1", workers=["T-1"] * 3)
        self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1"] * 3 + ["T-2"])

    def test_earlier_approval_is_checked_all_through_the_session(self):
        env = self.approved_in_a()
        self.waiting(env, new_session(env), "T-2", workers=["T-1", "T-2"])  # T-1 stands since ls-a
        env.loop().approve("확인")
        self.b(env)
        workers = ["T-1", "T-2", "T-1"]
        self.waiting(env, new_session(env, "ls-b"), "T-1", workers=workers[:2])
        env.loop().reset("T-1을 다시 시킴")
        env.worker.behaviours.insert(0, SAME_HEAD)
        self.waiting(env, env.loop().run(max_steps=60), "T-1", workers=workers)
        env.loop().stop("승인하지 않음")
        self.a(env)
        self.waiting(env, env.loop().run(max_steps=60), "T-1", approved=["T-2"], workers=workers)
        self.assertEqual((approve_and_go_on(env).phase, sent(env)), (Phase.DONE, workers))

    def test_target_that_waited_here_is_not_the_latest_run(self):
        self.store = self.stores[0]
        env = self.env()
        env.start(session_id="ls-a")
        env.loop().stop("승인하지 않음")
        self.b(env)
        self.again(env)
        self.a(env)
        st = new_session(env)
        self.waiting(env, st, "T-1", workers=["T-1", "T-1"])
        self.assertEqual((st.verified_target, st.dispatch_id), (None, None))  # asked about today's results instead
        self.assertIn(runs(env, "T-1")[1], st.message)

    def test_run_between_the_question_and_the_approval(self):
        env = self.approved_in_a()
        self.b(env)
        self.again(env)
        self.a(env)
        self.waiting(env, new_session(env), "T-1", workers=["T-1", "T-1"])
        self.b(env)  # sent last from here, so this folder may send again while A waits for an answer
        self.again(env, name="ls-b2")
        self.a(env)
        with self.assertRaisesRegex(LoopRefused, runs(env, "T-1")[2]):
            env.loop().approve("확인")
        self.assertEqual(env.loop().state_backend().read().phase, Phase.APPROVAL_PENDING)
        env.loop().stop("다시 물음")
        self.waiting(env, new_session(env, "ls-3"), "T-1", workers=["T-1"] * 3)
        self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1"] * 3 + ["T-2"])

    def test_run_after_the_pick_stops_the_send(self):
        env = self.approved_in_a()
        env.loop().start(env.session(session_id="ls-2"))
        loop, real = env.loop(), worktree.assignment

        def assignment(repo, home):
            self.b(env)  # a whole session of the other folder, after T-2 was picked here
            with mock.patch.object(worktree, "assignment", real):
                self.again(env)
            self.a(env)
            return real(repo, home)

        with mock.patch.object(worktree, "assignment", assignment):
            st = loop.run(max_steps=60)
        self.assertEqual((st.phase, sent(env)), (Phase.BLOCKED, ["T-1", "T-1"]), st.message)
        env.loop().reset("확인함")
        self.waiting(env, env.loop().run(max_steps=60), "T-1", workers=["T-1", "T-1"])

    def test_worker_whose_end_is_not_known(self):
        for outcome in ({"shows": [WORKING]}, CommandTimeout("no answer")):  # still running; it is not known whether it started
            with self.subTest(outcome=outcome):
                env = self.approved_in_a()
                self.b(env)
                new_session(env, "ls-b")
                env.loop().reset("다시 시킴")
                env.worker.behaviours.insert(0, outcome)
                env.loop().run(max_steps=2)
                self.assertEqual(env.loop().stop("끝").phase in (Phase.RECONCILE, Phase.STOPPED), True)
                self.a(env)
                st = new_session(env)
                self.assertEqual((st.phase, st.task, sent(env)), (Phase.RECONCILE, "T-1", ["T-1", "T-1"]), st.message)
                with self.assertRaises(LoopRefused):
                    env.loop().approve("확인")
                env.loop().reset("Orca에서 종료 확인")
                self.waiting(env, env.loop().run(max_steps=60), "T-1", workers=["T-1", "T-1"])

    def test_persons_own_verify_after_an_approval(self):
        env = self.approved_in_a()
        verify(env, "T-1")
        self.waiting(env, new_session(env), "T-2", workers=["T-1", "T-2"])  # same code, no Worker since
        env = self.approved_in_a()
        self.b(env)
        self.again(env)
        verify(env, "T-1")  # says nothing about who approved the second Worker's run
        self.a(env)
        self.waiting(env, new_session(env), "T-1", workers=["T-1", "T-1"])

    def test_another_results_file_in_the_same_worktree(self):
        env = self.approved_in_a()
        results, env.results = env.results, env.results.with_name("other-results.json")
        self.b(env)
        env.worker.behaviours.insert(0, SAME_HEAD)
        self.waiting(env, new_session(env, "ls-b"), "T-1", workers=["T-1", "T-1"])
        env.loop().stop("끝")
        env.results = results
        self.a(env)  # what holder.json names now belongs to the other results
        self.waiting(env, new_session(env), "T-2", workers=["T-1", "T-1", "T-2"])


class OtherFolderSqliteTest(OtherFolderTest):
    stores = (True, True)


class DamagedRecordTest(Folders):
    """The shared record lost something, or cannot be read: nobody can tell which run is the latest."""

    def overtaken(self):
        env = self.approved_in_a()
        copy = handoff_path(env.results).read_bytes()
        self.b(env)
        self.again(env)
        self.a(env)
        return env, copy

    def asked_once(self, env, workers):
        self.waiting(env, st := new_session(env), "T-1", workers=workers)
        self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=[*workers, "T-2"])
        env.loop().stop("끝")
        self.waiting(env, new_session(env, "ls-3"), "T-2", workers=[*workers, "T-2"])
        return st

    def test_latest_run_is_missing(self):
        for what in ("restored copy", "entry", "file"):
            with self.subTest(what=what):
                env, copy = self.overtaken()
                last = runs(env, "T-1")[-1]
                if what == "restored copy":
                    handoff_path(env.results).write_bytes(copy)
                elif what == "entry":
                    edit_record(env, without_run(last))
                else:
                    handoff_path(env.results).unlink()
                self.assertIn(last, self.asked_once(env, ["T-1", "T-1"]).message)

    def test_approved_run_is_missing(self):
        env = self.approved_in_a()
        handoff_path(env.results).unlink()
        self.asked_once(env, ["T-1"])
        env = self.approved_in_a()
        handoff_path(env.results).unlink()
        holder(env).unlink()  # nor does the worktree name a send any more
        self.asked_once(env, ["T-1"])

    def test_order_and_times_in_the_file_mean_nothing(self):
        env, _ = self.overtaken()

        def shuffle(attempts):
            attempts.reverse()
            for a in attempts:
                a["started_at"] = "2026-12-14T07:00:00Z"

        edit_record(env, shuffle)
        self.waiting(env, new_session(env), "T-1", workers=["T-1", "T-1"])

    def test_unreadable_records_stop_everything(self):
        for path in (lambda env: handoff_path(env.results), holder):
            env = self.approved_in_a()
            with self.subTest(path=path(env).name):
                good = path(env).read_bytes()
                path(env).write_text("{", encoding="utf-8")
                st = new_session(env)
                self.assertEqual((st.phase, sent(env)), (Phase.BLOCKED, ["T-1"]), st.message)
                env.loop().reset("아직 복구하지 않음")
                self.assertEqual(env.loop().run(max_steps=60).phase, Phase.BLOCKED)
                env.loop().stop("끝")
                self.assertIn("확인할 수 없음", run_cli("--home", str(env.home), "status")[1])
                path(env).write_bytes(good)
                self.waiting(env, new_session(env, "ls-3"), "T-2", workers=["T-1", "T-2"])

    def test_unreadable_record_is_neither_done_nor_approved(self):
        env = self.env()
        env.start(session_id="ls-a")
        path = handoff_path(env.results)
        good = path.read_bytes()
        path.write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(LoopRefused, "승인하지 않음"):
            env.loop().approve("확인")
        path.write_bytes(good)
        approve_and_go_on(env)
        self.assertEqual(approve_and_go_on(env).phase, Phase.DONE)
        good = path.read_bytes()
        path.write_text("{", encoding="utf-8")
        self.assertEqual(env.loop().run(max_steps=60).phase, Phase.BLOCKED)
        env.loop().reset("복구함")
        path.write_bytes(good)
        self.assertEqual((env.loop().run(max_steps=60).phase, sent(env)), (Phase.DONE, ["T-1", "T-2"]))

    def test_send_between_the_two_reads_is_a_newer_run(self):
        """Never a "lost" one: a person who approves with a run missing from the record accepts that it is."""

        env = self.approved_in_a()
        st = env.loop().state_backend().read()
        pending = [True]

        def then_another_folder_sends(read):
            def reading(*args):
                found = read(*args)
                if pending and pending.pop():  # after the first of the two, in the order of a real send
                    edit_record(env, lambda attempts: attempts.append(
                        {**attempts[0], "attempt": "a-now", "state": "running", "runs": []}))
                    doc = json.loads(holder(env).read_text(encoding="utf-8"))
                    holder(env).write_text(json.dumps({**doc, "attempt": "a-now"}), encoding="utf-8")
                return found
            return reading

        with mock.patch.object(carryover, "read_attempts", then_another_folder_sends(read_attempts)), \
                mock.patch.object(worktree, "last_send", then_another_folder_sends(worktree.last_send)):
            known = carryover.sends(st)
        self.assertEqual((known.lost, known.of("T-1")["last"]), (None, "a-now"))
        self.assertIn("a-now", known.gap("T-1", {"last": runs(env, "T-1")[0], "known": runs(env, "T-1")[:1]}))

    def test_start_that_could_not_be_recorded_counts(self):
        env = self.approved_in_a()
        self.b(env)
        new_session(env, "ls-b")
        env.loop().reset("다시 시킴")
        env.worker.behaviours.insert(0, SAME_HEAD)
        with mock.patch.object(handoff.Claim, "_write"), \
                mock.patch.object(handoff.Claim, "close", lambda claim, interrupted=None: claim._held.release()):
            env.loop().run(max_steps=1)
        last = read_attempts(env.results)[0][-1]
        self.assertEqual((last.runs, last.state.value, worker_sent(last)), ((), "running", True))
        self.a(env)
        st = new_session(env)
        self.assertEqual((st.phase, sent(env)), (Phase.RECONCILE, ["T-1", "T-1"]), st.message)

    def test_full_record_keeps_the_approved_runs(self):
        with mock.patch.object(handoff, "MAX_ATTEMPTS", 4):
            env = self.approved_in_a()
            for _ in range(6):  # local rechecks after every commit
                commit(env, "src/later.py", f"later = {len(git(env.repo, 'log', '--oneline').splitlines())}\n")
                self.waiting(env, new_session(env), "T-1", workers=["T-1"])
                env.loop().approve("확인")
                env.loop().stop("끝")
            attempts, _ = read_attempts(env.results)
            self.assertEqual((len(attempts), len(runs(env, "T-1"))), (4, 1))
            self.waiting(env, new_session(env), "T-2", workers=["T-1", "T-2"])

    def test_what_a_full_record_drops(self):
        def attempt(i, task, executor="orca-worker:claude", end="exited"):
            return {"attempt": f"a-{i}", "task": task, "session": "s-1", "executor": executor, "state": "ended",
                    "started_at": "2026-12-14T07:00:00Z",
                    "runs": [{"check": "worker", "started_at": "2026-12-14T07:00:00Z", "end": end}]}

        docs = [attempt(0, "T-1"), attempt(1, "T-1"), attempt(2, "T-2"), attempt(3, "T-1", end="not_started"),
                attempt(4, "T-2", "local-unittest"), attempt(5, "T-3", end="not_started")]
        self.assertEqual(handoff._kept(docs), {1, 2, 5})  # T-1's and T-2's last runs, and the last Worker attempt


class DamagedRecordSqliteTest(DamagedRecordTest):
    store = True
    stores = (True, True)


class SaveAndRestartTest(Folders):
    def test_approval_that_could_not_be_stored(self):
        env, backend = self.approved_in_a(), type(self.env().loop().state_backend())
        self.b(env)
        self.again(env)
        self.a(env)
        self.waiting(env, new_session(env), "T-1", workers=["T-1", "T-1"])
        with mock.patch.object(backend, "save", side_effect=OSError("disk full")), self.assertRaises(OSError):
            env.loop().approve("확인")
        self.waiting(env, env.loop().run(max_steps=60), "T-1", workers=["T-1", "T-1"])  # a new process: still a question
        env.loop().stop("끝")
        self.waiting(env, new_session(env, "ls-3"), "T-1", workers=["T-1", "T-1"])
        self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-1", "T-2"])

    def test_question_that_could_not_be_stored(self):
        env = self.approved_in_a()
        self.b(env)
        self.again(env)
        self.a(env)
        env.loop().start(env.session(session_id="ls-2"))
        backend = type(env.loop().state_backend())
        with mock.patch.object(backend, "save", side_effect=OSError("disk full")), self.assertRaises(OSError):
            env.loop().run(max_steps=60)
        self.waiting(env, env.loop().run(max_steps=60), "T-1", workers=["T-1", "T-1"])

    def test_send_that_could_not_be_stored(self):
        env = self.approved_in_a()
        self.b(env)
        new_session(env, "ls-b")
        env.loop().reset("다시 시킴")
        backend = type(env.loop().state_backend())
        with mock.patch.object(backend, "save", side_effect=OSError("disk full")), self.assertRaises(OSError):
            env.loop().run(max_steps=60)
        self.assertEqual((sent(env), len(runs(env, "T-1"))), (["T-1"], 1))  # the intent comes first: nothing went out
        self.a(env)
        self.waiting(env, new_session(env), "T-2", workers=["T-1", "T-2"])

    def test_intent_that_could_not_be_stored_keeps_what_waited(self):
        backend = type(self.env().loop().state_backend())
        places = {"before the write": (backend, "save")}
        if self.store:
            places["inside the transaction"] = (state, "check_saved_state")
        for where, (owner, name) in places.items():
            with self.subTest(where=where):
                env = self.env()
                before = env.start(session_id="ls-a")
                env.loop().stop("끝")
                self.waiting(env, new_session(env), "T-1", workers=["T-1"])
                env.loop().reset("다시 시킴")
                real, failing = getattr(owner, name), [OSError("disk full")]

                def once(*args, real=real, failing=failing):
                    if failing:
                        raise failing.pop()
                    return real(*args)

                with mock.patch.object(owner, name, once):
                    if owner is state:
                        self.assertEqual(env.loop().run(max_steps=60).phase, Phase.BLOCKED)
                    else:  # nothing at all is stored, so the command ends with the error
                        with self.assertRaises(StateError if self.store else OSError):
                            env.loop().run(max_steps=60)
                self.assertEqual((failing, sent(env)), ([], ["T-1"]))
                env.loop().stop("끝")
                st = new_session(env, "ls-3")
                self.waiting(env, st, "T-1", workers=["T-1"])
                self.assertEqual(st.verified_target, before.verified_target)

    def test_backend_changed_by_an_import(self):
        env = Env(self, behaviours=[{}, {}, {}])
        env.start(session_id="ls-a")
        env.loop().approve("확인")
        import_home(env.home)  # in the middle of the session
        at(env, "home-b", False)
        self.again(env)
        at(env, "home", True)
        self.assertEqual(env.loop().state_backend().kind, "store")
        self.waiting(env, env.loop().run(max_steps=60), "T-1", approved=["T-1"], workers=["T-1", "T-1"])


class SaveAndRestartSqliteTest(SaveAndRestartTest):
    store = True
    stores = (True, True)


class OlderStateTest(Folders):
    """States written before an approval named its run: what it was for is asked once, never assumed."""

    def without_runs(self, env):
        """What the first version of ``approvals`` stored."""

        backend = env.loop().state_backend()
        doc = state_document(backend.read())
        doc["approvals"].pop("runs", None)
        doc["approvals"].get("asking", {}).pop("runs", None)
        for record in doc["approvals"].get("earlier", []):
            del record["runs"]
        st = parse_state(doc)
        backend.save(st, st.updated_at)

    def test_approval_in_the_session_that_goes_on(self):
        for old in (older, self.without_runs):
            with self.subTest(old=old.__name__):
                env = self.env()
                env.start(session_id="ls-a")
                env.loop().approve("확인")
                old(env)
                st = env.loop().run(max_steps=60)
                self.waiting(env, st, "T-1", approved=["T-1"], workers=["T-1"])
                self.assertIn("재승인 필요", st.message)
                self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-2"])
                self.assertEqual((approve_and_go_on(env).phase, sent(env)), (Phase.DONE, ["T-1", "T-2"]))

    def test_approval_of_an_earlier_session(self):
        for start_first in (False, True):
            with self.subTest(start_first=start_first):
                env = self.approved_in_a()
                if start_first:
                    env.loop().start(env.session(session_id="ls-2"))
                self.without_runs(env)
                st = env.loop().run(max_steps=60) if start_first else new_session(env)
                self.waiting(env, st, "T-1", workers=["T-1"])
                self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-2"])

    def test_question_waits_for_the_other_folders_worker(self):
        running = {"shows": [WORKING], "commit": False}
        for old, outcome in ((older, running), (self.without_runs, running), (older, CommandTimeout("no answer"))):
            for started in (False, True):  # asked by a new session, and by the session that goes on
                with self.subTest(old=old.__name__, outcome=outcome, started=started):
                    env = self.env()
                    env.start(session_id="ls-a")
                    env.loop().approve("확인")
                    if not started:
                        env.loop().stop("끝")
                    old(env)
                    self.b(env)
                    new_session(env, "ls-b")
                    env.loop().reset("다시 시킴")
                    env.worker.behaviours.insert(0, outcome)
                    env.loop().run(max_steps=2)
                    env.loop().stop("끝")
                    self.a(env)
                    st = env.loop().run(max_steps=60) if started else new_session(env)
                    self.assertEqual((st.phase, st.task, sent(env)), (Phase.RECONCILE, "T-1", ["T-1", "T-1"]), st.message)
                    with self.assertRaises(LoopRefused):
                        env.loop().approve("확인")
                    env.loop().reset("Orca에서 종료 확인")
                    st = env.loop().run(max_steps=60)
                    self.waiting(env, st, "T-1", approved=["T-1"] if started else [], workers=["T-1", "T-1"])

    def test_waiting_task(self):
        for old in (older, self.without_runs):
            for overtaken in (False, True):
                with self.subTest(old=old.__name__, overtaken=overtaken):
                    env = self.env()
                    before = env.start(session_id="ls-a")
                    env.loop().stop("승인하지 않음")
                    old(env)
                    workers = ["T-1"]
                    if overtaken:
                        self.b(env)
                        self.again(env)
                        self.a(env)
                        workers = ["T-1", "T-1"]
                    st = new_session(env)
                    self.waiting(env, st, "T-1", workers=workers)
                    self.assertEqual(st.verified_target, None if overtaken else before.verified_target)

    def test_question_about_local_results_is_asked_again(self):
        env = self.approved_in_a()
        commit(env)
        self.waiting(env, new_session(env), "T-1", workers=["T-1"])
        self.without_runs(env)
        with self.assertRaisesRegex(LoopRefused, "기록이 없음"):
            env.loop().approve("확인")
        env.loop().stop("다시 물음")
        self.waiting(env, new_session(env, "ls-3"), "T-1", workers=["T-1"])
        self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-2"])

    def test_approve_right_after_the_upgrade(self):
        for overtaken in (False, True):
            with self.subTest(overtaken=overtaken):
                env = self.env()
                env.start(session_id="ls-a")
                older(env)
                if overtaken:  # as another folder's entry: the older version left no trace in holder.json
                    edit_record(env, lambda attempts: attempts.append({**attempts[0], "attempt": "a-other"}))
                    with self.assertRaisesRegex(LoopRefused, "a-other"):
                        env.loop().approve("확인")
                else:
                    self.waiting(env, approve_and_go_on(env), "T-2", approved=["T-1"], workers=["T-1", "T-2"])

    def test_holder_record_without_a_results_file(self):
        env = self.approved_in_a()
        doc = json.loads(holder(env).read_text(encoding="utf-8"))
        self.assertTrue(carryover.same_results(doc.pop("results"), env.results))
        holder(env).write_text(json.dumps({**doc, "attempt": "a-of-another-plan"}), encoding="utf-8")
        self.waiting(env, new_session(env), "T-2", workers=["T-1", "T-2"])

    def test_damaged_runs_are_refused(self):
        env = Env(self, behaviours=[{}])
        env.start(session_id="ls-a")
        env.loop().stop("끝")
        env.loop().start(env.session(session_id="ls-2"))
        doc = json.loads((env.home / "loop-state.json").read_text(encoding="utf-8"))
        record = doc["approvals"]["earlier"][0]
        self.assertEqual(record["runs"], {"last": runs(env, "T-1")[0], "known": runs(env, "T-1")})
        asking = {"tasks": ["T-1"], "target": None, "again": False}
        for bad in ({"runs": []}, {"runs": {"T-1": ["a-1"]}}, {"runs": {"T-1": {"last": 1, "known": []}}},
                    {"earlier": [{**record, "runs": {"last": None}}]}, {"earlier": [{**record, "runs": "a-1"}]},
                    {"asking": {**asking, "runs": None}}, {"asking": {**asking, "runs": {"T-1": {"known": ["a"]}}}}):
            with self.subTest(bad=bad), self.assertRaises(StateError):
                parse_state({**doc, "approvals": bad})


class OlderStateSqliteTest(OlderStateTest):
    store = True
    stores = (True, True)


class CrossReviewTest(Folders):
    """Cross review: the review of another folder's run is not in this folder's store."""

    CROSS = {"account_alias": "work", "providers": ["claude", "codex"]}
    PAIR = ["claude", "codex"]

    def approved(self, env):
        env.loop().approve("확인", "두 화면에서 모델을 봄")

    def reviewed(self, approve=True):
        """T-1 implemented and reviewed in A; nobody commits after the first Worker."""

        env = Env(self)
        setup_review(env, ("pass",) * 4, implement=lambda env, spec: commit(env) if len(env.agents) == 1 else None)
        st = env.loop().run(max_steps=60)
        self.assertEqual((st.phase, env.agents), (Phase.APPROVAL_PENDING, self.PAIR), st.message)
        if approve:
            self.approved(env)
        env.loop().stop("끝")
        return env

    def cross_in_b(self, env):
        at(env, "home-b", True)
        for provider in self.PAIR:
            observe(env, 0, provider=provider, seconds=3000)
        st = new_session(env, "ls-b", **self.CROSS)
        self.assertEqual((st.phase, st.task, env.agents), (Phase.APPROVAL_PENDING, "T-1", self.PAIR * 2), st.message)
        env.loop().stop("승인하지 않음")
        at(env, "home", True)

    def test_run_from_another_folder(self):
        for approve in (True, False):
            with self.subTest(approve=approve):
                env = self.reviewed(approve)
                head = git(env.repo, "rev-parse", "HEAD")
                self.cross_in_b(env)
                self.assertEqual(git(env.repo, "rev-parse", "HEAD"), head)
                st = new_session(env, **self.CROSS)
                self.assertEqual((st.phase, st.task, st.approved, env.agents),
                                 (Phase.BLOCKED, "T-1", [], self.PAIR * 2), st.message)
                with self.assertRaises(LoopRefused):
                    self.approved(env)
                env.loop().stop("끝")
                self.assertEqual(new_session(env, "ls-3", **self.CROSS).phase, Phase.BLOCKED)  # still no answer
                env.loop().reset("여기서 다시 시킴")
                st = env.loop().run(max_steps=60)
                self.assertEqual((st.phase, st.task, env.agents), (Phase.APPROVAL_PENDING, "T-1", self.PAIR * 3), st.message)
                self.approved(env)
                st = env.loop().run(max_steps=2)
                self.assertEqual((st.task, st.approved), ("T-2", ["T-1"]), st.message)

    def test_single_provider_run_after_the_review(self):
        env = self.reviewed()
        at(env, "home-b", False)
        env.worker.send = type(env.worker).send.__get__(env.worker)  # a single provider writes worker-handoff@1
        env.worker.behaviours[:] = [SAME_HEAD]
        self.waiting_in_b(env)
        at(env, "home", True)
        st = new_session(env, **self.CROSS)
        self.assertEqual((st.phase, st.task, len(env.worker.specs)), (Phase.BLOCKED, "T-1", 3), st.message)
        env.loop().stop("끝")
        st = new_session(env, "ls-3")  # a single provider can be asked about the results as they are
        self.assertEqual((st.phase, st.task, len(env.worker.specs)), (Phase.APPROVAL_PENDING, "T-1", 3), st.message)

    def waiting_in_b(self, env):
        st = new_session(env, "ls-b")
        self.assertEqual((st.phase, st.task), (Phase.APPROVAL_PENDING, "T-1"), st.message)
        env.loop().reset("다시 시킴")
        st = env.loop().run(max_steps=60)
        self.assertEqual((st.phase, st.task, len(env.worker.specs)), (Phase.APPROVAL_PENDING, "T-1", 3), st.message)
        env.loop().stop("승인하지 않음")

    def test_older_approval_is_known_by_its_stored_review(self):
        for overtaken in (False, True):
            with self.subTest(overtaken=overtaken):
                env = self.reviewed()
                older(env)
                if overtaken:
                    self.cross_in_b(env)
                st = new_session(env, **self.CROSS)
                self.assertEqual((st.phase, st.task, env.agents),
                                 (Phase.BLOCKED, "T-1", self.PAIR * 2) if overtaken else
                                 (Phase.APPROVAL_PENDING, "T-2", self.PAIR * 2), st.message)

    def test_older_approval_in_the_session_that_goes_on(self):
        env = Env(self)
        setup_review(env, ("pass",) * 3)
        env.loop().run(max_steps=60)
        self.approved(env)
        older(env)
        st = env.loop().run(max_steps=60)
        self.assertEqual((st.phase, st.task, env.agents), (Phase.APPROVAL_PENDING, "T-2", self.PAIR * 2), st.message)


if __name__ == "__main__":
    unittest.main()
