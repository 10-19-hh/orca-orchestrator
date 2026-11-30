"""Studio R2 Work Package D: N11 (the topology@2 contract)."""

import contextlib
import copy
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from json_schema_mini import errors
from orca_orchestrator.topology import TOPOLOGY_SCHEMA
from orca_orchestrator.topology import __main__ as cli
from orca_orchestrator.topology import scenarios as sc
from orca_orchestrator.topology.contract import UnsupportedTopologyVersion, cache_key, load_schema, require_v2
from studio_r2 import Watch, agent, only, orphan, raw, term, worktree
from test_topology import legacy_recording

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SCHEMA = load_schema()


def replay(observations):
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "capture.json"
        path.write_text(json.dumps({"observations": observations}), encoding="utf-8")
        return cli.recorded_documents(path)


def recorded(*raws):
    return replay([item for r in raws for item in legacy_recording(r)["observations"]])


def at(doc, path):
    """``agent_sessions[0].identity.basis``"""

    value = doc
    for part in path.replace("[", ".[").split("."):
        value = value[int(part[1:-1])] if part.startswith("[") else value[part]
    return value


class VersionTest(unittest.TestCase):
    def test_the_name_is_version_two(self):
        self.assertEqual(TOPOLOGY_SCHEMA, "orca-orchestrator/topology@2")
        self.assertEqual(SCHEMA["properties"]["schema"]["const"], TOPOLOGY_SCHEMA)

    def test_version_one_fixtures_are_kept_unchanged(self):
        frozen = json.loads((FIXTURES / "topology_v1.sha256.json").read_text(encoding="utf-8"))
        found = {p.name: hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                 for p in (FIXTURES / "topology_v1").glob("*.json")}
        self.assertEqual(found, frozen)
        for p in (FIXTURES / "topology_v1").glob("*.json"):
            for doc in json.loads(p.read_text(encoding="utf-8")):
                self.assertEqual(doc["schema"], "orca-orchestrator/topology@1")
                self.assertTrue(errors(doc, SCHEMA), p.name)  # v1 is not silently valid as v2

    def test_a_consumer_refuses_version_one_and_anything_else(self):
        v1 = json.loads((FIXTURES / "topology_v1" / "one-codex.json").read_text(encoding="utf-8"))[0]
        for bad in (v1, {}, {"schema": "orca-orchestrator/topology@3"}, {"schema": None}, [], None):
            with self.subTest(bad=str(bad)[:40]), self.assertRaises(UnsupportedTopologyVersion):
                require_v2(bad)
        doc = Watch().see(raw(1))
        self.assertIs(require_v2(doc), doc)

    def test_cache_keys_never_mix_versions_modes_or_recordings(self):
        live = Watch().see(raw(1))
        rec = recorded(raw(1))[0]
        other = recorded(raw(1, runtime="another"))[0]
        demo = cli.demo_documents("one-codex")[0]
        keys = [cache_key(d) for d in (live, rec, other, demo)]
        self.assertEqual(len(set(keys)), 4)
        self.assertTrue(all(k.startswith("orca-orchestrator/topology@2|") for k in keys))
        self.assertEqual(cache_key(live), cache_key(Watch().see(raw(99))))

    def test_a_projected_document_is_not_a_recording(self):
        v1 = json.loads((FIXTURES / "topology_v1" / "one-codex.json").read_text(encoding="utf-8"))
        for content in (v1, v1[0], Watch().see(raw(1))):
            with tempfile.TemporaryDirectory() as d:
                path = Path(d) / "doc.json"
                path.write_text(json.dumps(content), encoding="utf-8")
                with self.assertRaises(UnsupportedTopologyVersion):
                    cli.recorded_documents(path)
                err = io.StringIO()
                with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
                    cli.main(["--recorded", str(path)])
                self.assertIn("topology@", err.getvalue())

    def test_the_schema_can_be_printed(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--schema"]), 0)
        self.assertEqual(json.loads(out.getvalue()), SCHEMA)


class SchemaTest(unittest.TestCase):
    def check(self, doc, name=""):
        self.assertEqual(errors(doc, SCHEMA), [], name)

    def test_every_scene(self):
        for name in sc.SCENES:
            for doc in cli.demo_documents(name):
                self.check(doc, name)

    def test_live_and_recorded_shapes(self):
        shapes = [
            raw(1), raw(1, [agent()], [term()]), raw(1, [agent(None)], []), raw(1, [agent(host=None)], [], wt_scope=None),
            raw(1, [agent()], [orphan()]), raw(1, [agent(kind="chat")], []), raw(1, [agent()], [term()], agent_scope={}),
            raw(1, [agent()], [term(exitCause={"kind": "exited", "exitCode": 0}, verdict="live")]),
            raw(1, [agent(state="surprise")], [term(host="ssh:example")]), raw(1, drop=["agents", "terminals"]),
            raw(1, [agent()], [term()], worktrees=[]),
            raw(1, [agent(pane="ssh-tab:l", host="ssh:example")], [term()], worktrees=[worktree(host=None)]),
        ]
        for i, shape in enumerate(shapes):
            with self.subTest(shape=i):
                watch = Watch()
                self.check(watch.see(shape))
                self.check(watch.see(raw(90)))
                for doc in recorded(shape, raw(90), raw(180), raw(270)):
                    self.check(doc)

    def test_dormant_dismissed_and_capacity_shapes(self):
        from orca_orchestrator.topology.policy import StoreLimits

        watch = Watch(limits=StoreLimits(sessions=2))
        sid = only(watch.see(raw(0, [agent()], [term()])))["session_id"]
        for t in (30, 60, 90):
            self.check(watch.see(raw(t)))
        watch.tracker.dismiss(sid)
        self.check(watch.see(raw(120)))
        self.check(watch.see(raw(150, [agent(f"s-{n}", f"t-{n}:l") for n in range(4)], [])))

    def test_disconnected_and_failed_runtimes(self):
        for status in (sc.status(False), {"runtime": 7}, {}):
            obs = raw(1)
            obs.replies["status"] = type(obs.replies["status"])(status)
            self.check(Watch().see(obs))

    def test_the_schema_is_closed(self):
        doc = Watch().see(raw(1, [agent()], [term()]))
        for change in (lambda d: d.update(extra=1), lambda d: d["agent_sessions"][0].update(title="x"),
                       lambda d: d["terminals"][0].update(handle="x"), lambda d: d["worktrees"][0].update(path="x"),
                       lambda d: d["agent_sessions"][0].update(lifecycle="ended"),
                       lambda d: d["agent_sessions"][0]["presentation"].update(intent="exit"),
                       lambda d: d["agent_sessions"][0].update(end_evidence="terminal_exit"),
                       lambda d: d["terminals"][0].update(process_state="exited"),
                       lambda d: d.update(schema="orca-orchestrator/topology@1"), lambda d: d.pop("capacity"),
                       lambda d: d["agent_sessions"][0]["presentation"].update(visibility="DORMANT")):
            bad = copy.deepcopy(doc)
            change(bad)
            self.assertTrue(errors(bad, SCHEMA))

    def test_capabilities_state_the_upstream_limits(self):
        caps = {c["feature"]: c for c in Watch().see(raw(1))["capabilities"]}
        for feature in ("session_end", "conversation_generation", "identity_across_restart", "events"):
            self.assertTrue(caps[feature]["degraded"], feature)
        self.assertFalse(caps["worktrees"]["degraded"])
        for feature in ("host_scope", "orphan_association", "process_exit"):
            self.assertEqual(caps[feature]["evidence"], "DOCUMENTED_ONLY")


class NamespaceTest(unittest.TestCase):
    def ids(self, doc):
        s = only(doc)
        t = doc["terminals"][0]
        return {"session": s["session_id"], "canonical": s["identity"]["canonical_ref"], "pane": t["pane_key"],
                "tab": t["tab_id"], "leaf": t["leaf_id"], "incarnation": t["incarnation_id"],
                "repo": doc["worktrees"][0]["repo_id"], "group": doc["tabs"][0]["group_id"]}

    def no_runtime(self, t, *rows):
        obs = raw(t, *rows)
        del obs.replies["status"].result["runtime"]["runtimeId"]
        return obs

    def test_live_and_recorded_ids_never_meet(self):
        for rows in (([agent()], [term()]), ([agent(None)], [term()]), ([agent(None)], [term(inc=None)])):
            for make in (raw, self.no_runtime):
                live = self.ids(Watch().see(make(1, *rows)))
                rec = self.ids(recorded(make(1, *rows))[0])
                for name in live:
                    if live[name] is not None:
                        self.assertNotEqual(live[name], rec[name], name)

    def test_the_namespace_says_what_may_be_joined(self):
        live = Watch().see(raw(1))["identity_namespace"]
        rec = recorded(raw(1))[0]["identity_namespace"]
        self.assertEqual((live["mode"], live["joinable_across_modes"], live["pseudonymous"]),
                         ("live", ["worktree_id"], True))
        self.assertEqual((rec["mode"], rec["scope"] is not None), ("recorded", True))
        self.assertIsNone(recorded(self.no_runtime(1))[0]["identity_namespace"]["scope"])
        self.assertNotIn("r2-runtime", json.dumps(rec))

    def test_recorded_provenance_names_its_limits(self):
        self.assertEqual(recorded(raw(1))[0]["provenance"]["recording"],
                         {"format": "legacy_raw", "order": "file", "runtime_scoped": True})
        self.assertFalse(recorded(self.no_runtime(1))[0]["provenance"]["recording"]["runtime_scoped"])
        self.assertNotIn("recording", Watch().see(raw(1))["provenance"])

    def test_three_identities_are_separate(self):
        watch = Watch()
        one = only(watch.see(raw(1, [agent(None)], [term()])))
        two = only(watch.see(raw(2, [agent()], [term()])))
        self.assertIsNone(one["identity"]["canonical_ref"])
        self.assertEqual(one["session_id"], two["session_id"])              # presentation continues
        self.assertIsNotNone(two["identity"]["canonical_ref"])              # canonical is now known
        self.assertNotEqual(two["identity"]["canonical_ref"], two["session_id"])
        doc = watch.see(raw(3, [agent("another")], [term()]))
        new = next(s for s in doc["agent_sessions"] if s["freshness"]["observed_now"])
        self.assertEqual(new["station_id"], two["station_id"])              # the station outlives both
        self.assertNotEqual(new["identity"]["canonical_ref"], two["identity"]["canonical_ref"])

    def test_the_raw_session_id_is_not_published(self):
        for doc in (Watch().see(raw(1, [agent("private-r2-id")], [term()])),
                    recorded(raw(1, [agent("private-r2-id")], [term()]))[0]):
            self.assertNotIn("private-r2-id", json.dumps(doc))


class ModeGoldenTest(unittest.TestCase):
    """Hand-written expectations for one story per mode (``topology_v2_modes``): derived from the policy documents,
    not generated from the code."""

    def documents(self, story):
        if story["mode"] == "demo":
            return cli.demo_documents(story["scene"])
        if story["mode"] == "recorded":
            return replay(story["observations"])
        watch = Watch()
        out = []
        for i, item in enumerate(story["observations"], 1):
            obs = cli.raw_from_json(item, i)
            out.append(watch.see(obs))
        return out

    def test_stories(self):
        stories = sorted((FIXTURES / "topology_v2_modes").glob("*.json"))
        self.assertEqual([p.stem for p in stories], ["demo", "live", "recorded"])
        for path in stories:
            story = json.loads(path.read_text(encoding="utf-8"))
            docs = self.documents(story)
            self.assertEqual(len(docs), len(story["expect"]), path.stem)
            for i, (doc, expected) in enumerate(zip(docs, story["expect"]), 1):
                self.assertEqual(errors(doc, SCHEMA), [])
                for key, value in expected.items():
                    with self.subTest(story=path.stem, step=i, path=key):
                        self.assertEqual(at(doc, key), value)


class DocumentationTest(unittest.TestCase):
    DOCS = Path(__file__).resolve().parents[1] / "docs"

    def test_the_version_one_text_is_repaired(self):
        text = (self.DOCS / "workspace-topology-v1.md").read_text(encoding="utf-8")
        self.assertNotIn("???", text)
        self.assertIn("PTY 종료는 세션의 `process_exit`으로 표시하고, Worktree 제거는 방의 `closing` 상태로 표시한다.", text)

    def test_the_contract_document_names_every_field(self):
        text = (self.DOCS / "workspace-topology-v2.md").read_text(encoding="utf-8")
        for name in (*SCHEMA["properties"], *SCHEMA["$defs"]["session"]["properties"],
                     *SCHEMA["$defs"]["terminal"]["properties"]):
            self.assertIn(f"`{name}", text, name)
        for word in ("VISIBLE", "AWAY", "DORMANT", "DISMISSED", "snapshot@1", "cache_key", "가명"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main()
