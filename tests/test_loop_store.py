"""The loop on its two state backends (M3-2-2): loop-state.json (default) and store.db.

The same scripted scenario (fake send and verify from ``test_loop``) runs once on each
backend: dispatch → handoff → verify → failed check → remediation (round 2) → approval_pending
→ approve → next task → no HANDOFF (reconcile) → reset → stop. After every step the
``state_document()`` of both backends is the same, apart from the temporary folder each
run lives in. Also: the switch after ``import-store``, ``status``, a store another process
holds as writer, a failure while saving, and going back with ``export-store``.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
from pathlib import Path
from unittest import mock

import test_loop
from orca_orchestrator.loop import __main__ as loop_cli
from orca_orchestrator.loop import state as loop_state
from orca_orchestrator.loop.state import (
    JsonStateBackend,
    Phase,
    StateError,
    StoreStateBackend,
    read_state,
    select_backend,
    state_document,
)
from orca_orchestrator.store import open_store
from orca_orchestrator.store.importer import import_home
from test_loop import EXITED, FAIL_STDERR, OK_STDERR, WORKING, Env

SRC = Path(__file__).resolve().parents[1] / "src"
FIXED_GIT_DATES = {"GIT_AUTHOR_DATE": "2026-12-14T07:00:00Z", "GIT_COMMITTER_DATE": "2026-12-14T07:00:00Z"}
ATTEMPT_TIME = re.compile(r"a-\d{8}T\d{6}Z-")

HOLD_STORE = """
import sys
sys.path.insert(0, sys.argv[2])
from orca_orchestrator.store import open_store
with open_store(sys.argv[1]):
    print("held", flush=True)
    sys.stdin.readline()
"""

# T-1: round 1 fails its check, round 2 passes. T-2: the Worker never writes a HANDOFF.
BEHAVIOURS = [{}, {}, {"handoff": None, "commit": False, "shows": [WORKING]}]
OUTCOMES = [(1, FAIL_STDERR), (0, OK_STDERR)]


def counter_uuid4():
    """uuid4 stand-ins that stay different when cut to their first 6 digits, as attempt ids are."""

    n = 0

    def make():
        nonlocal n
        n += 1
        return uuid.UUID(int=(n << 104) | n)

    return make


def deterministic(test: unittest.TestCase) -> None:
    """Same commit SHAs, round ids and attempt ids in every run of the scenario."""

    for patcher in (mock.patch.dict(test_loop.GIT_ENV, FIXED_GIT_DATES),
                    mock.patch("uuid.uuid4", side_effect=counter_uuid4())):
        patcher.start()
        test.addCleanup(patcher.stop)


def use_store(env: Env) -> Path:
    """Makes ``env``'s state folder an SQLite one (an empty, initialized store.db)."""

    db = env.home / loop_state.STORE_FILE
    open_store(db).close()
    return db


def normalized(doc: dict, env: Env) -> dict:
    text = json.dumps(doc, ensure_ascii=False, sort_keys=True)
    root = env.repo.parent
    for form in {str(root.resolve()), str(root)}:
        text = text.replace(json.dumps(form)[1:-1], "@ROOT@")
    return json.loads(ATTEMPT_TIME.sub("a-@TIME@-", text))


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = loop_cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Recording:
    """The backend ``select_backend`` picks, reporting the stored state after every save."""

    def __init__(self, home: Path, record):
        self.inner = select_backend(home)
        self.record = record
        self.kind, self.home = self.inner.kind, self.inner.home

    def read(self):
        return self.inner.read()

    def save(self, st, at):
        self.inner.save(st, at)
        self.record(f"saved {st.phase.value}")

    def writer(self):
        return self.inner.writer()

    def describe(self):
        return self.inner.describe()


def scenario(test: unittest.TestCase, *, store: bool) -> tuple[Env, list[tuple[str, dict]]]:
    """Runs the scenario one step at a time; returns the state document after each step."""

    deterministic(test)
    env = Env(test, behaviours=BEHAVIOURS, outcomes=OUTCOMES, max_tasks=2)
    if store:
        use_store(env)
    docs: list[tuple[str, dict]] = []

    def loop():
        return env.loop(worker_timeout=timedelta(minutes=1), backend=Recording(env.home, record))

    def record(label):
        backend = select_backend(env.home)
        test.assertEqual(backend.kind, "store" if store else "json")
        docs.append((label, normalized(state_document(backend.read()), env)))

    def run_to_human_point(label):
        for i in range(100):
            st = loop().run(max_steps=1)  # a new process each step
            record(f"{label} step {i}: {st.phase.value}")
            if st.phase in loop_state.HUMAN_PHASES:
                return st
        test.fail(f"{label}: no human point")

    loop().start(env.session())
    record("start")
    st = run_to_human_point("T-1")
    test.assertEqual((st.phase, st.task, st.round), (Phase.APPROVAL_PENDING, "T-1", 2))
    loop().approve("확인")
    record("approve T-1")
    st = run_to_human_point("T-2")
    test.assertEqual((st.phase, st.task), (Phase.RECONCILE, "T-2"))
    loop().reset("Orca에서 Worker 종료 확인")
    record("reset")
    loop().stop("시험 끝")
    record("stop")
    return env, docs


class SameScenarioTest(unittest.TestCase):
    def test_counted_ids_differ_in_the_part_an_attempt_id_keeps(self):
        """Attempt ids are a second plus ``hex[:6]``: two claims in one second need different digits there."""

        make = counter_uuid4()
        self.assertEqual(len({make().hex[:6] for _ in range(300)}), 300)

    def test_both_backends_store_the_same_state_after_every_step(self):
        json_env, json_docs = scenario(self, store=False)
        store_env, store_docs = scenario(self, store=True)
        self.assertEqual([label for label, _ in json_docs], [label for label, _ in store_docs])
        phases = [doc["phase"] for _, doc in json_docs]
        for phase in ("dispatching", "waiting_handoff", "verifying", "approval_pending", "idle", "reconcile",
                      "stopped"):
            self.assertIn(phase, phases)
        self.assertGreaterEqual(len(json_docs), 10)
        for (label, a), (_, b) in zip(json_docs, store_docs):
            with self.subTest(step=label):
                self.assertEqual(a, b)
        # where each backend put it
        self.assertTrue((json_env.home / "loop-state.json").is_file())
        self.assertFalse((json_env.home / "store.db").exists())
        self.assertFalse((store_env.home / "loop-state.json").exists())
        self.assertEqual(json_docs[-1][1]["phase"], "stopped")
        self.assertEqual(json_docs[-1][1]["approved"], ["T-1"])
        self.assertEqual(len(json_env.worker.specs), 3)
        self.assertEqual(len(store_env.worker.specs), 3)


class StoreBackendTest(unittest.TestCase):
    def env(self, **kw):
        kw.setdefault("behaviours", [{}])
        return Env(self, **kw)

    def stored_row(self, db: Path):
        with open_store(db, readonly=True) as store:
            return store.query("SELECT path, raw, sha256, body_json FROM documents WHERE kind = 'loop-state'")

    def test_selection_follows_store_db(self):
        env = self.env()
        self.assertIsInstance(select_backend(env.home), JsonStateBackend)
        use_store(env)
        backend = select_backend(env.home)
        self.assertIsInstance(backend, StoreStateBackend)
        self.assertEqual(backend.read(), loop_state.LoopState())  # an empty store: the default state

    def test_row_is_one_consistent_document(self):
        env = self.env()
        db = use_store(env)
        st = env.start()
        self.assertEqual(st.phase, Phase.APPROVAL_PENDING)
        rows = self.stored_row(db)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        doc = state_document(StoreStateBackend(env.home).read())
        self.assertEqual(json.loads(row["body_json"]), doc)
        self.assertEqual(json.loads(row["raw"]), doc)
        self.assertEqual(row["raw"], loop_state.state_text(doc))
        self.assertEqual(row["sha256"], hashlib.sha256(row["raw"].encode("utf-8")).hexdigest())
        self.assertEqual(row["path"], str((env.home / "loop-state.json").resolve()))
        self.assertFalse((env.home / "loop-state.json").exists())

    def test_import_store_switches_the_next_run_to_sqlite(self):
        deterministic(self)
        env = Env(self, behaviours=[{"shows": [WORKING, WORKING, EXITED]}])
        loop = env.loop()
        loop.start(env.session())
        st = loop.run(max_steps=2)
        self.assertEqual(st.phase, Phase.WAITING)
        original = (env.home / "loop-state.json").read_bytes()
        code, out, err = run_cli("--home", str(env.home), "import-store")
        self.assertEqual(code, 0, err)
        self.assertIsInstance(select_backend(env.home), StoreStateBackend)
        self.assertEqual(StoreStateBackend(env.home).read(), read_state(env.home))  # the imported state
        st = env.loop().run(max_steps=200)
        self.assertEqual(st.phase, Phase.APPROVAL_PENDING)
        self.assertEqual(StoreStateBackend(env.home).read().phase, Phase.APPROVAL_PENDING)
        self.assertEqual((env.home / "loop-state.json").read_bytes(), original)  # import source, not read
        self.assertEqual(read_state(env.home).phase, Phase.WAITING)
        self.assertEqual(len(env.worker.specs), 1)  # nothing was sent again
        # importing again after the loop ran on the store is refused and changes nothing
        code, out, err = run_cli("--home", str(env.home), "import-store")
        self.assertEqual(code, loop_cli.EXIT_REFUSED)
        self.assertIn("덮어쓰지 않고", err)
        self.assertIn("results", err)
        self.assertNotIn("loop-state (", err)  # loop-state.json itself did not change
        self.assertEqual(StoreStateBackend(env.home).read().phase, Phase.APPROVAL_PENDING)

    def test_import_twice_before_running_changes_nothing(self):
        env = self.env()
        env.start()
        self.assertEqual(run_cli("--home", str(env.home), "import-store")[0], 0)
        code, out, err = run_cli("--home", str(env.home), "import-store")
        self.assertEqual(code, 0, err)
        self.assertIn("바꾼 것 없음", out)

    def test_status_names_the_store(self):
        env = self.env()
        db = use_store(env)
        env.start()
        code, out, _ = run_cli("--home", str(env.home), "status")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0], f"상태 폴더: {env.home}")
        self.assertEqual(lines[1], f"상태 저장: store.db 사용 중 ({db})")
        self.assertIn("단계: approval_pending · T-1 (시도 1)", out)
        (env.home / "loop-state.json").write_text('{"schema": "x"}', encoding="utf-8")  # never read
        code, out, err = run_cli("--home", str(env.home), "status")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines()[1],
                         f"상태 저장: store.db 사용 중, loop-state.json은 가져오기 원본(읽지 않음) ({db})")
        code, out, err = run_cli("--home", str(env.home), "status", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), state_document(StoreStateBackend(env.home).read()))

    def test_status_on_json_is_unchanged(self):
        env = self.env()
        env.start()
        _, out, _ = run_cli("--home", str(env.home), "status")
        self.assertNotIn("상태 저장", out)
        self.assertEqual(out.splitlines()[1].split(":")[0], "세션 ls-test")

    def test_store_held_by_another_process_is_refused(self):
        env = self.env()
        db = use_store(env)
        env.start()
        before = state_document(StoreStateBackend(env.home).read())
        holder = subprocess.Popen([sys.executable, "-c", HOLD_STORE, str(db), str(SRC)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), "held")
            loop = env.loop()
            for name, call in (("run", lambda: loop.run(max_steps=1)), ("approve", lambda: loop.approve("x")),
                               ("reset", lambda: loop.reset("x")), ("stop", lambda: loop.stop("x")),
                               ("start", lambda: loop.start(env.session()))):
                with self.subTest(command=name):
                    with self.assertRaises(StateError) as ctx:
                        call()
                    self.assertIn("다른 프로세스가 store.db을(를) writer로 열고 있어", str(ctx.exception))
            code, out, err = run_cli("--home", str(env.home), "stop")
            self.assertEqual(code, loop_cli.EXIT_REFUSED)
            self.assertIn("writer로 열고 있어 loop 명령을 실행하지 않습니다", err)
            code, out, err = run_cli("--home", str(env.home), "status")  # reading needs no writer
            self.assertEqual(code, 0, err)
            self.assertIn("approval_pending", out)
        finally:
            holder.stdin.close()
            holder.wait(timeout=30)
            holder.stdout.close()
        self.assertEqual(state_document(StoreStateBackend(env.home).read()), before)
        self.assertEqual(env.loop().stop("이제 됨").phase, Phase.STOPPED)  # the lock went with the process

    def test_loop_lock_still_guards_the_store_backend(self):
        env = self.env()
        use_store(env)
        with loop_state.single_writer(env.home):
            with self.assertRaises(StateError) as ctx:
                env.loop().stop("x")
            self.assertIn("loop.lock", str(ctx.exception))

    def test_failure_while_saving_keeps_the_previous_state(self):
        for store in (False, True):
            with self.subTest(backend="store" if store else "json"):
                env = self.env()
                if store:
                    use_store(env)
                env.start()
                backend = select_backend(env.home)
                before = state_document(backend.read())
                self.assertEqual(before["phase"], "approval_pending")
                if store:
                    target = "orca_orchestrator.loop.state.check_saved_state"
                else:
                    target = "orca_orchestrator.tasks.verification.os.replace"
                with mock.patch(target, side_effect=RuntimeError("디스크 오류")):
                    with self.assertRaises(RuntimeError):
                        env.loop().stop("중지")
                self.assertEqual(state_document(select_backend(env.home).read()), before)
                self.assertEqual(env.loop().stop("중지").phase, Phase.STOPPED)  # and it works afterwards
                self.assertEqual(select_backend(env.home).read().phase, Phase.STOPPED)

    def test_rejected_read_back_rolls_back(self):
        env = self.env()
        db = use_store(env)
        env.start()
        before = self.stored_row(db)[0]
        real = loop_state._stored_state
        with mock.patch.object(loop_state, "_stored_state",
                               side_effect=lambda r: {**real(r), "phase": "idle"}):
            with self.assertRaises(StateError):
                env.loop().stop("중지")
        after = self.stored_row(db)[0]
        self.assertEqual(tuple(after), tuple(before))

    def test_export_store_gives_back_a_json_state_folder(self):
        env = self.env()
        db = use_store(env)
        env.start()
        out = env.home.parent / "exported"
        code, _, err = run_cli("--home", str(env.home), "export-store", "--out", str(out))
        self.assertEqual(code, 0, err)
        # going back: loop-state.json from the export, store.db moved away
        shutil.copyfile(out / "loop-state.json", env.home / "loop-state.json")
        moved = env.home.parent / "store-moved"
        moved.mkdir()
        for name in ("store.db", "store.db-wal", "store.db-shm"):
            if (env.home / name).exists():
                shutil.move(str(env.home / name), str(moved / name))
        self.assertIsInstance(select_backend(env.home), JsonStateBackend)
        self.assertEqual(state_document(read_state(env.home)),
                         state_document(StoreStateBackend(env.home, moved / "store.db").read()))
        self.assertEqual(env.loop().stop("되돌림 확인").phase, Phase.STOPPED)
        self.assertEqual(read_state(env.home).phase, Phase.STOPPED)
        self.assertEqual(db.name, "store.db")


if __name__ == "__main__":
    unittest.main()
