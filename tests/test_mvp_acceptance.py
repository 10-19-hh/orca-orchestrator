"""M6 rehearsal. A child owns both writer locks when the test forcibly terminates it."""
import json
import multiprocessing
import unittest
from pathlib import Path

from orca_orchestrator.loop.engine import LoopRefused
from orca_orchestrator.loop.state import Phase, select_backend
from orca_orchestrator.store import open_store
from test_loop import EXITED, Env, git
from test_loop_cross_review import enable_agents
from test_loop_providers import confirm
from test_loop_scheduler import observe
from test_loop_store import run_cli, use_store

PLAN = Path(__file__).resolve().parents[1] / "examples/loop/m6-plan.json"


def fake_change(env, spec):
    task_id = spec.splitlines()[0].split()[2].rstrip(":")
    plan = json.loads(env.plan.read_text(encoding="utf-8"))
    task = next(t for t in plan["tasks"] if t["id"] == task_id)
    for name in task["paths"]:
        assert name in spec and name.startswith(("src/", "tests/")) and ".." not in Path(name).parts
        path = env.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# synthetic change for {task_id}\n", encoding="utf-8")
    git(env.repo, "add", *task["paths"])
    git(env.repo, "commit", "-qm", task_id)


def interruptible_loop(env, ready, hold, log):
    enable_agents(env, [], log=log, implement=fake_change)
    original = env.orca.run

    def pause_at_show(argv, **kwargs):
        if argv[2] == "worker-show":
            ready.set()
            hold.wait(90)
            raise AssertionError("parent failed to kill the loop")
        return original(argv, **kwargs)

    env.orca.run = pause_at_show
    env.loop().run()


class AcceptanceRehearsal(unittest.TestCase):
    def test_plan_recovers_dispatch_then_two_cross_reviews_and_approvals(self):
        env = Env(self)
        plan = json.loads(PLAN.read_text(encoding="utf-8"))
        plan["base"] = env.base  # same pinning step as the live runbook, here in an isolated repo
        env.plan.write_text(json.dumps(plan), encoding="utf-8")
        tasks = [t["id"] for t in plan["tasks"]]
        self.assertEqual(tasks, ["M6-1", "M6-2"])
        self.assertEqual(plan["tasks"][1]["depends_on"], [tasks[0]])
        self.assertEqual(run_cli("check-plan", "--tasks", str(env.plan), "--results", str(env.results),
                                 "--repo", str(env.repo))[0], 0)
        db = use_store(env)
        confirm(env, "codex")
        for agent in ("claude", "codex"):
            observe(env, 0, provider=agent, seconds=3600)
        env.loop().start(env.session(account_alias="work", providers=["claude", "codex"]))
        log = env.home / "fake-sends.log"
        context = multiprocessing.get_context("spawn")
        ready, hold = context.Event(), context.Event()
        proc = context.Process(target=interruptible_loop, args=(env, ready, hold, log))
        proc.start()
        try:
            self.assertTrue(ready.wait(45), f"child failed before worker-show (exit={proc.exitcode})")
            before = select_backend(env.home).read()
            self.assertEqual((before.phase, before.task), (Phase.WAITING, tasks[0]))
        finally:
            if proc.is_alive():
                proc.kill()
            proc.join(15)
        self.assertFalse(proc.is_alive())
        self.assertNotEqual(proc.exitcode, 0)
        proc.close()

        # The fake service retains its dispatch even though the loop process died.
        env.orca.shows[before.dispatch_id] = [EXITED]
        env.worker.specs.append("dispatch already sent in child")
        enable_agents(env, ["pass", "pass"], log=log, implement=fake_change)
        for task in tasks:
            st = env.loop().run(max_steps=40)
            self.assertEqual((st.phase, st.task), (Phase.APPROVAL_PENDING, task), st.message)
            self.assertEqual(st.candidate["provider"], "claude")
            self.assertEqual(st.session.provider, "codex")
            if task == tasks[0]:
                self.assertEqual(st.candidate["execution"], before.attempt)
            with self.assertRaisesRegex(LoopRefused, "models-checked"):  # a passing review is not enough
                env.loop().approve("synthetic decision")
            env.loop().approve("synthetic decision", "synthetic model check")
        final = env.loop().run(max_steps=40)
        self.assertEqual(final.phase, Phase.DONE, final.message)
        self.assertEqual(final.approved, tasks)
        self.assertEqual(env.checks.calls, [*tasks, tasks[0]])
        self.assertEqual(log.read_text(encoding="utf-8").splitlines(), ["claude implement", "codex review"] * 2)
        with open_store(db, readonly=True) as store:
            self.assertEqual([tuple(row) for row in store.query("SELECT task_id,state FROM runs ORDER BY rowid")],
                             [(task, "succeeded") for task in tasks for _ in range(2)])
            self.assertEqual(store.query("SELECT count(*) FROM reviews r JOIN approvals a ON a.run_id=r.run_id "
                                         "WHERE r.verdict='pass' AND a.decision='approved'")[0][0], 2)
            self.assertEqual({row[0] for row in store.query("SELECT kind FROM evidence")},
                             {"requirement:" + r["id"] for r in plan["requirements"]})
