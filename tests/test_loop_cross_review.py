"""Two fake agents, real worker-start/ledger/claim paths and local Git."""
import json
import unittest

from orca_orchestrator.loop import cross_review
from orca_orchestrator.loop.engine import LoopRefused
from orca_orchestrator.loop.state import Phase
from orca_orchestrator.store import open_store
from test_loop import EXITED, FILE_RE, Env
from test_loop_providers import confirm
from test_loop_scheduler import observe
from test_loop_store import run_cli, use_store


def enable_agents(env, verdicts, *, same=False, corrupt=False, log=None, implement=None):
    """Run the existing scripted implementation Worker. The reviewer only writes its report."""
    original = env.worker.send
    env.agents = []
    replies = iter(verdicts)

    def send(args):
        agent = args[args.index("--agent") + 1]
        spec = args[args.index("--spec") + 1]
        path = env.repo / FILE_RE.search(spec).group(1)
        env.agents.append(agent)
        review = spec.startswith("# 독립 리뷰")
        if log is not None:
            with log.open("a", encoding="utf-8") as file:
                print(agent, "review" if review else "implement", file=file)
        if not review and implement:
            implement(env, spec)
        env.worker.behaviours.append({"shows": [EXITED], "commit": not review and not implement,
                                      "handoff": None if review else "done"})
        receipt = original(args)
        if review:
            doc = json.loads(spec.splitlines()[-1])
            assert doc["schema"] == cross_review.SCHEMA
            verdict = next(replies)
            doc.update(model="CLAUDE-X" if same else agent + "-x", verdict=verdict,
                       findings=[] if verdict == "pass" else ["missing boundary test"])
            if corrupt:
                doc["round_id"] = "replayed"
        else:
            assert "worker-handoff@2" in spec
            doc = json.loads(path.read_text(encoding="utf-8"))
            doc.update(schema="orca-orchestrator/worker-handoff@2", model=agent + "-x")
        path.write_text(json.dumps(doc), encoding="utf-8")
        return receipt

    env.worker.send = send


def setup_review(env, verdicts=("pass",), order=None, **kwargs):
    use_store(env)
    confirm(env, "codex")
    for p in ("claude", "codex"):
        observe(env, 0, provider=p, seconds=3000)
    enable_agents(env, verdicts, **kwargs)
    env.loop().start(env.session(account_alias="work", providers=order or ["claude", "codex"]))


class CrossReviewTest(unittest.TestCase):
    def run_session(self, *args, **kwargs):
        env = Env(self)
        setup_review(env, *args, **kwargs)
        return env, env.loop().run(max_steps=50)

    def test_two_requests_block_and_link_both_reports(self):
        env, st = self.run_session(["changes_requested", "changes_requested"])
        self.assertEqual(st.phase, Phase.BLOCKED, st.message)
        self.assertEqual(env.agents, ["claude", "codex"] * 2)
        self.assertIn("missing boundary test", env.worker.specs[2])
        self.assertIn("missing boundary test", env.worker.specs[3])
        self.assertIn(f"git diff {env.base}", env.worker.specs[3])
        self.assertEqual(env.checks.calls, ["T-1", "T-1"])
        with open_store(env.home / "store.db", readonly=True) as store:
            rows = store.query("SELECT round,verdict,kind,body FROM reviews JOIN evidence "
                               "ON evidence.location=reviews.id ORDER BY round")
            self.assertEqual([tuple(row[:3]) for row in rows],
                             [(i, "changes_requested", "requirement:FR-01") for i in (1, 2)])
            self.assertIn("missing boundary test", rows[1]["body"])
            self.assertFalse(store.query("SELECT * FROM approvals"))

    def test_same_model_even_on_another_agent(self):
        env, st = self.run_session(same=True)
        self.assertEqual(st.phase, Phase.RECONCILE)
        self.assertIn("모델", st.message)
        with self.assertRaises(LoopRefused):
            env.loop().approve("no")

    def test_only_execution_agent_waits(self):
        env, st = self.run_session(order=["claude"])
        self.assertEqual(env.agents, ["claude"])
        self.assertEqual(st.phase, Phase.NEED_USAGE)
        self.assertIn("INDEPENDENT_REVIEW_REQUIRED", st.message)

    def test_remediation_waits_for_original_author(self):
        env = Env(self)
        setup_review(env, ["changes_requested", "pass"])
        self.assertEqual(env.loop().run(max_steps=6).phase, Phase.REMEDIATION)
        env.clock.sleep(1)
        observe(env, 20)
        self.assertEqual(env.loop().run().phase, Phase.WAITING_FOR_RESET)
        self.assertEqual(env.agents, ["claude", "codex"])
        env.clock.sleep(30)
        observe(env, 1)
        self.assertEqual(env.loop().run().phase, Phase.APPROVAL_PENDING)
        self.assertEqual(env.agents, ["claude", "codex"] * 2)

    def test_bad_review_reconciles_without_resend(self):
        env, st = self.run_session(corrupt=True)
        self.assertEqual(st.phase, Phase.RECONCILE)
        self.assertEqual(env.loop().run().phase, Phase.RECONCILE)
        self.assertEqual(env.agents, ["claude", "codex"])

    def test_fail_blocks_immediately(self):
        env, st = self.run_session(["fail"])
        self.assertEqual(st.phase, Phase.BLOCKED)
        self.assertEqual(len(env.agents), 2)

    def test_approval_stale_after_edit(self):
        env, st = self.run_session()
        self.assertEqual(st.phase, Phase.APPROVAL_PENDING, st.message)
        env.loop().approve("ok", "두 터미널의 모델 표시 확인")
        with open_store(env.home / "store.db", readonly=True) as store:
            self.assertEqual(store.query("SELECT decision FROM approvals")[0][0], "approved")
        (env.repo / "src/app.py").write_text("changed = True", encoding="utf-8")
        out = run_cli("--home", str(env.home), "status", "--json")[1]
        self.assertEqual(json.loads(out)["phase"], "STALE")
        after = env.loop().run()
        self.assertEqual(after.phase, Phase.STALE)
        self.assertNotIn("T-1", after.approved)
        self.assertEqual(len(env.agents), 2)

    def test_changed_pending_revision_refused(self):
        env, st = self.run_session()
        self.assertEqual(st.phase, Phase.APPROVAL_PENDING, st.message)
        (env.repo / "src/app.py").write_text("x = 2", encoding="utf-8")
        with self.assertRaisesRegex(LoopRefused, "STALE"):
            env.loop().approve("no")
        self.assertEqual(env.loop().run().phase, Phase.STALE)

    def test_modified_review_evidence_cannot_be_approved(self):
        env, st = self.run_session()
        self.assertEqual(st.phase, Phase.APPROVAL_PENDING)
        with open_store(env.home / "store.db") as store, store.write() as tx:
            tx.execute("UPDATE reviews SET body='{}'")
        with self.assertRaisesRegex(LoopRefused, "통과 기록 없음"):
            env.loop().approve("no", "두 터미널의 모델 표시 확인")
