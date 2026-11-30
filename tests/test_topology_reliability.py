"""Phase 2.7-R regressions using synthetic observations and command replies only."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orca_orchestrator.orca.adapter import OrcaCliAdapter
from orca_orchestrator.topology import TopologyTracker, parse_observation, topology_document
from orca_orchestrator.topology import __main__ as cli, scenarios as sc
from orca_orchestrator.topology.discovery import TopologyCommandRefused, TopologyDiscovery, TopologyReadOnlyRunner
from orca_orchestrator.orca.runner import CommandResult, CommandTimeout
from orca_orchestrator.topology.feed import TopologyFeed
from orca_orchestrator.topology.model import SourceError, WorkerLink
from orca_orchestrator.topology.parse import Reply
from test_topology import FakeRunner, legacy_recording


class ReliabilityTest(unittest.TestCase):
    def setUp(self):
        self.pane = sc.pane(sc.W1, 1, "codex")
        self.agent = sc.Agent("test-session", "codex", "working", self.pane)
        self.tracker = TopologyTracker("live")

    def raw(self, n=0, *, agents=None, panes=None, worktrees=None):
        return sc.raw(sc.Step([sc.W1] if worktrees is None else worktrees,
                              [self.pane] if panes is None else panes,
                              [self.agent] if agents is None else agents),
                      sc.START + sc.STEP * n)

    def observe(self, raw, links=None):
        return topology_document(self.tracker.observe(parse_observation(raw), links))

    def test_same_host_session_survives_move_and_title_change(self):
        first = self.observe(self.raw())["agent_sessions"][0]
        moved = sc.pane(sc.W2, 2, "codex")
        obs = self.raw(1, agents=[sc.Agent("test-session", "codex", "done", moved)],
                       panes=[moved], worktrees=[sc.W1, sc.W2])
        obs.replies["agents"].result["agents"][0]["title"] = "renamed"
        after, = self.observe(obs)["agent_sessions"]
        self.assertEqual(first["session_id"], after["session_id"])
        self.assertEqual(after["worktree_id"], sc.W2.key)

    def test_same_raw_session_and_pane_on_different_hosts(self):
        obs = self.raw()
        for source, field, host_key in (("agents", "agents", "hostId"),
                                        ("terminals", "terminals", "executionHostId"),
                                        ("worktrees", "worktrees", "hostId")):
            rows = obs.replies[source].result[field]
            other = dict(rows[0], **{host_key: "remote-host"})
            if source == "worktrees":
                other["identity"] = {"key": "wt2:remote-host:other"}
            elif source == "terminals":
                other["connected"] = False
            rows.append(other)
        doc = self.observe(obs)
        self.assertEqual(len(doc["agent_sessions"]), 2)
        self.assertEqual(len(doc["terminals"]), 2)
        self.assertEqual({s["connection"] for s in doc["agent_sessions"]}, {"connected", "disconnected"})
        self.assertEqual(len({s["session_id"] for s in doc["agent_sessions"]}), 2)

    def test_only_explicitly_covered_hosts_can_be_missing(self):
        initial = self.raw(worktrees=[sc.W1, sc.W2])
        other = sc.pane(sc.W2, 2, "claude")
        row = sc.agent_row(sc.Agent("other-session", "claude", "working", other))
        initial.replies["agents"].result["agents"].append(dict(row, hostId="remote-host"))
        first = self.observe(initial)
        obs = self.raw(1, agents=[])
        obs.replies["agents"].result["hostScope"]["omittedHostIds"] = ["remote-host"]
        result = self.observe(obs)
        states = {s["session_id"]: s["lifecycle"] for s in result["agent_sessions"]}
        self.assertEqual(states[first["agent_sessions"][0]["session_id"]], "missing")
        self.assertIn("unknown", states.values())

    def test_live_pty_exit_is_not_session_end(self):
        before, = self.observe(self.raw())["agent_sessions"]
        p = sc.pane(sc.W1, 1, "codex", exit_cause=sc.EXITED)
        gone, = self.observe(self.raw(1, agents=[], panes=[p]))["agent_sessions"]
        self.assertEqual(before["session_id"], gone["session_id"])
        self.assertEqual(gone["lifecycle"], "missing")
        self.assertIsNone(gone["end_evidence"])
        terminal, = self.observe(self.raw(2, agents=[], panes=[p]))["terminals"]
        self.assertTrue(terminal["exit_reported"])
        self.assertEqual(terminal["exit_proof"], "proven")

    def test_terminal_and_worktree_absence_preserve_session(self):
        self.observe(self.raw())
        unanchored = sc.raw(sc.Step([sc.W2], [], [], git_worktrees=[]), sc.START + sc.STEP)
        unanchored.replies["git"].result["example-repo-1"] = {"porcelain": ""}
        doc = self.observe(unanchored)
        self.assertEqual(next(w for w in doc["worktrees"] if w["worktree_id"] == sc.W1.key)["lifecycle"], "missing")
        anchored = sc.raw(sc.Step([sc.W2], [], [], git_worktrees=[sc.W2]), sc.START + 2 * sc.STEP)
        doc = self.observe(anchored)
        self.assertEqual(next(w for w in doc["worktrees"] if w["worktree_id"] == sc.W1.key)["lifecycle"], "removed")
        self.assertEqual(doc["agent_sessions"][0]["presentation"]["intent"], "unobservable")

    def test_partial_terminal_failure_does_not_create_second_provisional(self):
        obs = self.raw()
        obs.replies["agents"].result["agents"][0]["orcaSessionId"] = None
        first, = self.observe(obs)["agent_sessions"]
        obs = self.raw(1)
        obs.replies["agents"].result["agents"][0]["orcaSessionId"] = None
        obs.replies["terminals"] = Reply(error=SourceError("timeout"))
        stale, = self.observe(obs)["agent_sessions"]
        self.assertEqual(first["session_id"], stale["session_id"])
        self.assertEqual(stale["presentation"]["intent"], "unobservable")
        recovered = self.raw(2)
        recovered.replies["agents"].result["agents"][0]["orcaSessionId"] = None
        after, = self.observe(recovered)["agent_sessions"]
        self.assertEqual(after["session_id"], first["session_id"])

    def test_lost_host_metadata_on_known_pane_does_not_duplicate_session(self):
        first, = self.observe(self.raw())["agent_sessions"]
        obs = self.raw(1)
        obs.replies["agents"].result["agents"][0].pop("hostId")
        obs.replies["worktrees"] = Reply(error=SourceError("timeout"))
        after, = self.observe(obs)["agent_sessions"]
        self.assertEqual(after["session_id"], first["session_id"])

    def test_unknown_host_rows_do_not_merge_across_places(self):
        obs = self.raw()
        obs.replies["worktrees"] = Reply(error=SourceError("timeout"))
        rows = obs.replies["agents"].result["agents"]
        rows[0].pop("hostId")
        obs.replies["terminals"].result["terminals"][0].pop("executionHostId")
        rows.append(dict(rows[0], paneKey="another-tab:another-pane"))
        sessions = self.observe(obs)["agent_sessions"]
        self.assertEqual(len(sessions), 2)
        self.assertTrue(all(not s["identity"]["confirmed"] for s in sessions))

    def test_retry_and_out_of_order_poll_do_not_replace_latest_state(self):
        original = self.raw()
        self.observe(original)
        newest = self.raw(2, agents=[sc.Agent("test-session", "codex", "done", self.pane)])
        expected = self.observe(newest)
        self.assertEqual(self.observe(newest), expected)
        self.assertEqual(self.observe(self.raw(1)), expected)

    def test_worker_links_are_refused_in_live_and_recorded(self):
        for mode in ("live", "recorded"):
            self.tracker = TopologyTracker(mode)
            sess, = self.observe(self.raw())["agent_sessions"]
            doc = self.observe(self.raw(1), {sess["session_id"]: WorkerLink("fake", "finishing", "demo_synthetic")})
            self.assertIsNone(doc["agent_sessions"][0]["worker"])

    def test_recorded_errors_cannot_echo_arbitrary_codes(self):
        obs = self.raw()
        obs.replies["agents"] = Reply(error=SourceError("SYNTHETIC_SECRET_A", "SYNTHETIC_SECRET_B"))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "legacy.json"
            path.write_text(json.dumps(legacy_recording(obs)))
            output = json.dumps(cli.recorded_documents(path))
        self.assertNotIn("SYNTHETIC_SECRET", output)

    def test_legacy_raw_export_option_never_writes_a_file(self):
        obs = self.raw()
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "raw.json"
            with patch("orca_orchestrator.topology.discovery.TopologyDiscovery.collect", return_value=obs):
                with self.assertRaises(ValueError):
                    cli.live_document(git=False, save_raw=target)
            self.assertFalse(target.exists())

    def test_adapter_read_itself_rejects_mutations(self):
        runner = FakeRunner(self.raw())
        adapter = OrcaCliAdapter(runner, "orca-test", environ={})
        with self.assertRaises(PermissionError):
            adapter.read(("terminal", "close", "--json"))
        self.assertEqual(runner.calls, [])

    def test_allowlisted_tail_is_not_enough_to_use_another_executable(self):
        runner = FakeRunner(self.raw())
        guard = TopologyReadOnlyRunner(runner)
        with self.assertRaises(TopologyCommandRefused):
            guard.run(("other-program", "status", "--json"), timeout=1)
        self.assertEqual(runner.calls, [])

    def test_feed_failure_does_not_expose_exception_contents(self):
        class Broken:
            mode = "live"

            def collect(self):
                raise RuntimeError("SYNTHETIC_SECRET")

        self.assertNotIn("SYNTHETIC_SECRET", TopologyFeed(Broken()).poll_now().error)

    def test_untrusted_success_values_are_projected_by_field(self):
        obs = self.raw()
        for source, field, updates in (
            ("status", "runtime", {"appVersion": "SYNTHETIC_SECRET_VERSION"}),
            ("worktrees", "worktrees", {"displayName": "/tmp/SYNTHETIC_SECRET_PATH"}),
            ("repos", "repos", {"id": "SYNTHETIC_SECRET_ID", "kind": "SYNTHETIC_SECRET_KIND"}),
            ("terminals", "terminals", {"incarnationId": "SYNTHETIC_SECRET_INC",
                                        "verdict": "SYNTHETIC_SECRET_VERDICT",
                                        "agentIdentity": "SYNTHETIC_SECRET_PROVIDER",
                                        "exitCause": {"kind": "SYNTHETIC_SECRET_EXIT"}}),
            ("agents", "agents", {"orcaSessionId": "SYNTHETIC_SECRET_SESSION",
                                  "agent": "SYNTHETIC_SECRET_PROVIDER"}),
        ):
            value = obs.replies[source].result[field]
            (value[0] if isinstance(value, list) else value).update(updates)
        self.assertNotIn("SYNTHETIC_SECRET", json.dumps(self.observe(obs)))

    def test_oversized_command_reply_is_unavailable_without_parsing(self):
        class HugeReply(FakeRunner):
            def run(self, argv, **kwargs):
                if tuple(argv[1:]) == ("agent", "list", "--json"):
                    return CommandResult(tuple(argv), 0, " " * (4 * 1024 * 1024 + 1), "")
                return super().run(argv, **kwargs)

        discovery = TopologyDiscovery(HugeReply(self.raw()), cli_path="orca-test", git=False)
        doc = self.observe(discovery.collect())
        self.assertEqual(doc["sources"]["agent_sessions"]["error"]["category"], "response_too_large")

    def test_status_timeout_keeps_known_session_but_clears_current_connection(self):
        self.observe(self.raw())
        obs = self.raw(1)
        discovery = TopologyDiscovery(FakeRunner(obs, {"status": CommandTimeout("SYNTHETIC_SECRET")}),
                                      cli_path="orca-test", git=False, clock=lambda: obs.at)
        doc = self.observe(discovery.collect())
        row, = doc["agent_sessions"]
        self.assertEqual((row["lifecycle"], row["connection"], row["activity"]), ("unknown", "unknown", "unknown"))
        self.assertIsNone(doc["terminals"][0]["connected"])
        self.assertNotIn("SYNTHETIC_SECRET", json.dumps(doc))

    def test_older_agent_status_in_a_new_poll_preserves_latest_activity(self):
        first = self.raw()
        first.replies["agents"].result["agents"][0]["updatedAt"] += 1
        self.observe(first)
        old = self.raw(1, agents=[sc.Agent(self.agent.session, "codex", "done", self.pane)])
        row, = self.observe(old)["agent_sessions"]
        self.assertEqual((row["activity"], row["last_activity"]), ("unknown", "working"))

    def test_conflicting_terminal_rows_do_not_lend_connection(self):
        obs = self.raw()
        rows = obs.replies["terminals"].result["terminals"]
        rows.extend([dict(rows[0], connected=False), rows[0]])
        doc = self.observe(obs)
        self.assertEqual(doc["agent_sessions"][0]["connection"], "unknown")

    def test_same_process_provisional_becomes_confirmed_without_new_station(self):
        obs = self.raw()
        obs.replies["agents"].result["agents"][0]["orcaSessionId"] = None
        first, = self.observe(obs)["agent_sessions"]
        after, = self.observe(self.raw(1))["agent_sessions"]
        self.assertFalse(first["identity"]["confirmed"])
        self.assertTrue(after["identity"]["confirmed"])
        self.assertEqual(first["session_id"], after["session_id"])

    def test_same_host_rows_in_reverse_order_keep_document_order(self):
        other = sc.pane(sc.W2, 2, "claude")
        b = self.raw(agents=[self.agent, sc.Agent("another-session", "claude", "done", other)],
                     panes=[self.pane, other], worktrees=[sc.W1, sc.W2])
        expected = self.observe(b)
        self.tracker = TopologyTracker("live")
        for reply in b.replies.values():
            for value in reply.result.values():
                if isinstance(value, list):
                    value.reverse()
        self.assertEqual(self.observe(b), expected)

    def test_mixed_runtime_replies_cannot_enter_same_poll(self):
        obs = self.raw(1)
        obs.replies["status"].result["runtime"]["runtimeId"] = "runtime-a"

        class RuntimeChanged(FakeRunner):
            def run(self, argv, **kwargs):
                command = super().run(argv, **kwargs)
                if tuple(argv[1:]) == ("agent", "list", "--json"):
                    body = dict(json.loads(command.stdout), _meta={"runtimeId": "runtime-b"})
                    return CommandResult(command.argv, 0, json.dumps(body), "")
                return command

        discovery = TopologyDiscovery(RuntimeChanged(obs), cli_path="orca-test", git=False)
        doc = self.observe(discovery.collect())
        self.assertEqual(doc["sources"]["agent_sessions"]["error"]["category"], "runtime_changed")
        self.assertEqual(doc["agent_sessions"], [])

    def test_feed_cannot_accept_a_demo_source_in_live_mode(self):
        from orca_orchestrator.topology.feed import LiveSource, TimelineSource

        class Discovery:
            def collect(inner):
                return self.raw()

        feed = TopologyFeed(LiveSource(Discovery()))
        before = feed.poll_now().document
        feed.source = TimelineSource(sc.SCENES["worker-finishing"])
        rejected = feed.poll_now()
        self.assertIsNone(rejected.document)
        self.assertIs(feed.last_document, before)

    def test_recording_with_changed_runtime_cannot_merge_local_ids(self):
        self.tracker = TopologyTracker("recorded")
        first = self.raw()
        first.replies["status"].result["runtime"]["runtimeId"] = "runtime-a"
        a, = self.observe(first)["agent_sessions"]
        second = self.raw(1)
        second.replies["status"].result["runtime"]["runtimeId"] = "runtime-b"
        b, = self.observe(second)["agent_sessions"]
        self.assertNotEqual(a["session_id"], b["session_id"])

    def test_relative_git_paths_never_reach_the_runner(self):
        from orca_orchestrator.topology.discovery import GitWorktreeReader

        runner = FakeRunner(self.raw())
        reply = GitWorktreeReader(runner).read("--not-a-repository")
        self.assertEqual(reply.error, SourceError("invalid_git_path"))
        self.assertEqual(runner.calls, [])

    def test_ambient_allocator_handles_more_sessions_than_spots(self):
        import importlib.util
        import sys

        path = Path(__file__).resolve().parents[1] / "design/orca-studio/living-workspace/tools/layout.py"
        spec = importlib.util.spec_from_file_location("orca_reliability_layout", path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {spec.name: module}):
            spec.loader.exec_module(module)
        room = module.compose("test", 4)
        sessions = [{"session_id": f"test-{i}", "provider": "codex", "arrival": i,
                     "lifecycle": "active", "presentation": {"intent": "ambient"}} for i in range(30)]
        placements = module.allocate(room, sessions)
        self.assertEqual(len(placements), 30)
        shared = [p["at"] for p in placements.values() if p["at"] != "station"]
        self.assertEqual(len(shared), len(set(shared)))
        self.assertTrue(any(p["at"] == "station" for p in placements.values()))

    def test_conflicting_named_rows_do_not_share_provisional_identity(self):
        provisional = self.raw()
        provisional.replies["agents"].result["agents"][0]["orcaSessionId"] = None
        self.observe(provisional)
        second = sc.Agent("another-session", "claude", "done", self.pane)
        doc = self.observe(self.raw(1, agents=[self.agent, second]))
        self.assertEqual(sum(s["identity"]["confirmed"] for s in doc["agent_sessions"]), 2)

    def test_partial_agent_listing_keeps_unobserved_place_without_connection_evidence(self):
        alternate = sc.pane(sc.W1, 2, "codex")
        other_row = sc.Agent(self.agent.session, "codex", "working", alternate)
        self.observe(self.raw(agents=[self.agent, other_row], panes=[self.pane, alternate]))
        partial = self.raw(1, panes=[sc.pane(sc.W1, 1, "codex", connected=False), alternate])
        partial.replies["agents"].result["truncated"] = True
        s, = self.observe(partial)["agent_sessions"]
        self.assertEqual(len(s["places"]), 2)
        self.assertEqual(sum(p.get("observed_now", True) for p in s["places"]), 1)
        self.assertEqual(s["connection"], "disconnected")

    def test_unverifiable_pty_does_not_claim_connection(self):
        raw = self.raw()
        raw.replies["terminals"].result["terminals"][0]["verdict"] = "unverifiable"
        self.assertEqual(self.observe(raw)["agent_sessions"][0]["connection"], "unknown")

    def test_different_named_session_in_reused_pane_gets_new_identity(self):
        first, = self.observe(self.raw())["agent_sessions"]
        replacement = sc.Agent("replacement-session", "codex", "working", self.pane)
        states = {s["session_id"]: s for s in self.observe(self.raw(1, agents=[replacement]))["agent_sessions"]}
        self.assertEqual(states[first["session_id"]]["lifecycle"], "missing")
        self.assertEqual([s["activity"] for s in states.values() if s["lifecycle"] == "active"], ["working"])

    def test_deep_malformed_layout_does_not_discard_agent_observation(self):
        obs = self.raw()
        layouts = obs.replies["terminals"].result["visualLayouts"]
        root = layouts[0]["root"]
        for _ in range(1100):
            root = {"type": "split", "first": root, "second": {}}
        layouts[0]["root"] = root
        doc = self.observe(obs)
        self.assertEqual(doc["sources"]["tabs"]["availability"], "partial")
        self.assertEqual(doc["sources"]["tabs"]["invalid_items"], 1)
        self.assertEqual(doc["agent_sessions"][0]["lifecycle"], "active")

    def test_present_but_unscoped_list_does_not_prove_absence(self):
        self.observe(self.raw())
        obs = self.raw(1, agents=[])
        obs.replies["agents"].result.pop("hostScope")
        self.assertEqual(self.observe(obs)["agent_sessions"][0]["lifecycle"], "unknown")
