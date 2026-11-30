"""Studio R2 Work Package C: N06, N07, N08, N10 (observation correctness)."""

import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from orca_orchestrator.topology import __main__ as cli
from orca_orchestrator.topology import parse_observation
from orca_orchestrator.topology.feed import TopologyFeed
from orca_orchestrator.topology.discovery import TopologyDiscovery
from studio_r2 import BASE, PANE, SCOPE, Watch, agent, only, orphan, raw, term, worktree
from test_topology import FakeRunner, legacy_recording

REMOTE = "ssh:example"


def scope(hosts, omitted=()):
    return {"hostIds": list(hosts), "omittedHostIds": list(omitted)}


class N06HostScopeTest(unittest.TestCase):
    def view(self, value):
        return parse_observation(raw(1, agent_scope=value)).agents

    def test_a_missing_scope_is_never_complete(self):
        view = self.view(None)
        self.assertEqual((view.complete, view.availability.value, view.scope), (False, "partial", "absent"))
        doc = Watch().see(raw(1, [agent()], [term()], agent_scope=None))
        self.assertEqual(doc["sources"]["agent_sessions"]["scope"], "absent")
        self.assertFalse(doc["sources"]["agent_sessions"]["complete"])
        self.assertIn("agent_sessions", {d["source"] for d in doc["diagnostics"]})

    def test_half_a_scope_proves_nothing(self):
        for value in ({"hostIds": ["local"]}, {"omittedHostIds": []}, {}):
            with self.subTest(scope=value):
                view = self.view(value)
                self.assertEqual((view.complete, view.covers("local"), view.scope), (False, False, "malformed"))
                watch = Watch()
                watch.see(raw(1, [agent()], [term()]))
                self.assertEqual(only(watch.see(raw(2, agent_scope=value)))["lifecycle"], "unknown")

    def test_the_census_rule_of_the_upstream_contract(self):
        for value, complete in ((scope(["local"]), True), (scope([]), False), (scope(["not a host"]), False),
                                (scope(["local", "not a host"]), True), (scope(["ssh:a"]), True),
                                (scope(["ssh:a|b"]), False), (scope(["ssh:"]), False),
                                (scope(["local"], ["runtime:paired"]), True),
                                (scope(["local"], [REMOTE]), False), (scope(["local"], ["unreadable"]), False),
                                (scope(["local"], ["runtime:"]), False), (scope(["local"], ["runtime:p", REMOTE]), False),
                                (scope(["local"], ["local"]), False)):
            with self.subTest(scope=value):
                self.assertIs(self.view(value).complete, complete)

    def test_a_paired_runtime_peer_is_not_covered_even_by_a_complete_census(self):
        view = self.view(scope(["local"], ["runtime:paired"]))
        self.assertEqual((view.covers("local"), view.covers("runtime:paired")), (True, False))

    def test_absence_is_per_host(self):
        watch = Watch()
        watch.see(raw(1, [agent("here"), agent("there", "t:l", host=REMOTE)], [term()],
                      agent_scope=scope(["local", REMOTE])))
        doc = watch.see(raw(2, agent_scope=scope(["local"], [REMOTE])))
        self.assertEqual(sorted(s["lifecycle"] for s in doc["agent_sessions"]), ["missing", "unknown"])
        self.assertEqual({s["lifecycle"]: s["observation"]["status"] for s in doc["agent_sessions"]},
                         {"missing": "absent", "unknown": "not_covered"})

    def test_a_truncated_or_unreadable_listing_covers_nothing(self):
        for change in (dict(truncated=True), dict(agents=[{"bad": 1}])):
            obs = raw(1)
            obs.replies["agents"].result.update(change)
            view = parse_observation(obs).agents
            self.assertEqual((view.complete, view.covers("local")), (False, False))

    def test_scopes_are_judged_per_source(self):
        doc = Watch().see(raw(1, [agent()], [term()], term_scope=None))
        self.assertEqual([doc["sources"][n]["complete"] for n in ("agent_sessions", "terminals", "tabs")],
                         [True, False, False])
        self.assertEqual(only(doc)["open_place"], "confirmed")
        s = only(Watch().see(raw(1, [agent()], [], term_scope=None)))
        self.assertEqual(s["open_place"], "unverified")  # no scope: a pane's absence is not shown


class N07ExitAndConnectionTest(unittest.TestCase):
    EXITED = {"kind": "exited", "exitCode": 0}

    def see(self, **kw):
        doc = Watch().see(raw(1, [agent(state=kw.pop("state", "working"))], [term(**kw)]))
        return only(doc), doc["terminals"][0]

    def test_a_proven_exit_is_not_connected(self):
        for cause in (self.EXITED, {"kind": "signaled", "signal": 9}):
            for verdict in ({}, {"verdict": "exited"}, {"verdict": "unverifiable"}):
                with self.subTest(cause=cause, verdict=verdict):
                    s, t = self.see(exitCause=cause, **verdict)
                    self.assertEqual((t["exit_proof"], t["process_state"]), ("proven", "exited"))
                    self.assertIs(t["connected"], False)
                    self.assertEqual((s["connection"], s["lifecycle"], s["end_evidence"], s["process_exit"]),
                                     ("disconnected", "active", None, "proven"))
                    self.assertEqual(s["presentation"]["intent"], "unobservable")

    def test_an_unverified_or_malformed_report_leaves_the_connection_open(self):
        for cause in ({"kind": "unknown", "reason": "stop_unverified"}, {"kind": "unknown", "reason": "host_lost"},
                      {"kind": "operator_close"}, {"kind": "exited", "exitCode": True}, {"kind": "exited", "exitCode": -1},
                      "exited", {}):
            with self.subTest(cause=cause):
                s, t = self.see(exitCause=cause)
                self.assertEqual((t["exit_reported"], t["process_state"]), (True, "unknown"))
                self.assertIsNone(t["connected"])
                self.assertEqual((s["connection"], s["lifecycle"], s["end_evidence"]), ("unknown", "active", None))

    def test_a_live_verdict_answers_an_unverified_report(self):
        s, t = self.see(exitCause={"kind": "unknown", "reason": "stop_unverified"}, verdict="live")
        self.assertEqual((t["process_state"], t["connected"], s["connection"]), ("live", True, "connected"))

    def test_contradicting_evidence_is_named_not_resolved(self):
        s, t = self.see(exitCause=self.EXITED, verdict="live")
        self.assertEqual((t["process_state"], t["connected"], s["connection"]), ("conflicting", None, "unknown"))
        self.assertIsNone(s["process_exit"])

    def test_verdicts_without_a_report(self):
        for verdict, state, connected in (("live", "live", True), ("exited", "exited", False),
                                          ("unverifiable", "unknown", None), ("surprise", "unknown", None)):
            with self.subTest(verdict=verdict):
                _, t = self.see(verdict=verdict)
                self.assertEqual((t["process_state"], t["connected"]), (state, connected))
        _, t = self.see()
        self.assertEqual((t["process_state"], t["connected"]), ("unknown", True))

    def test_no_combination_shows_a_proven_exit_as_connected_or_ends_a_session(self):
        causes = (None, self.EXITED, {"kind": "signaled", "signal": 1}, {"kind": "operator_close"}, {"kind": "x"})
        for cause in causes:
            for verdict in (None, "live", "exited", "unverifiable"):
                for connected in (True, False):
                    for state in ("working", "done", "blocked", "waiting"):
                        extra = {k: v for k, v in (("exitCause", cause), ("verdict", verdict)) if v is not None}
                        s, t = self.see(connected=connected, state=state, **extra)
                        if t["exit_proof"] == "proven":
                            self.assertIsNot(t["connected"], True)
                        self.assertNotEqual(s["lifecycle"], "ended")
                        self.assertNotEqual(s["presentation"]["intent"], "exit")

    def test_an_exit_of_an_unlisted_terminal_is_not_kept_as_current(self):
        watch = Watch()
        watch.see(raw(1, [agent()], [term(exitCause=self.EXITED)]))
        doc = watch.see(raw(2, [agent()], [], drop=["terminals"]))
        t, = doc["terminals"]
        self.assertEqual((t["exit_reported"], t["exit_proof"], t["process_state"], t["connected"]),
                         (False, None, "unknown", None))


class N08OrderTest(unittest.TestCase):
    def test_polls_in_the_same_second_are_both_taken(self):
        watch = Watch()
        states = [only(watch.see(raw(100, [agent(state=s)], [term()], order=n)))["activity"]
                  for n, s in enumerate(("working", "done", "blocked"), 1)]
        self.assertEqual(states, ["working", "done", "blocked"])
        self.assertEqual(watch.tracker.sequence, 3)

    def test_only_the_newest_is_new_and_observed(self):
        watch = Watch()
        watch.see(raw(100, [agent()], [term()], order=1))
        doc = watch.see(raw(100, [], [term()], order=2))
        self.assertFalse(only(doc)["freshness"]["observed_now"])
        again = only(watch.see(raw(100, [agent()], [term()], order=3)))
        self.assertEqual((again["presentation"]["new"], again["freshness"]["observed_now"]), (False, True))

    def test_a_clock_step_backwards_does_not_stop_observation(self):
        watch = Watch()
        watch.see(raw(1000, [agent(state="working")], [term()], order=1))
        doc = watch.see(raw(20, [agent(state="done")], [term()], order=2))
        self.assertEqual((doc["sequence"], only(doc)["activity"]), (2, "done"))
        for n in range(3, 8):  # misses are counted, but a frozen logical clock never reaches 60 s
            doc = watch.see(raw(20, [], [term()], order=n))
        self.assertEqual((only(doc)["observation"]["consecutive_misses"], only(doc)["presentation"]["visibility"]),
                         (5, "AWAY"))
        doc = watch.see(raw(81, [], [term()], order=8))
        self.assertEqual(only(doc)["presentation"]["visibility"], "DORMANT")

    def test_late_and_duplicate_replies_are_dropped_whatever_their_clock(self):
        watch = Watch()
        watch.see(raw(1, [agent(state="working")], [term()], order=5))
        newest = watch.see(raw(2, [agent(state="done")], [term()], order=7))
        for t, order in ((3, 6), (3, 7), (99999, 1), (2, 7)):
            with self.subTest(t=t, order=order):
                self.assertEqual(watch.see(raw(t, [agent(state="blocked")], [term()], order=order)), newest)
        self.assertEqual(watch.tracker.sequence, 2)

    def test_a_late_reply_of_an_older_runtime_is_dropped(self):
        watch = Watch()
        watch.see(raw(1, [agent()], [term()], order=1, runtime="a"))
        now = watch.see(raw(2, [agent()], [term(inc="i2")], order=3, runtime="b"))
        self.assertEqual(now["runtime"]["generation"], 1)
        self.assertEqual(watch.see(raw(9, [agent("ghost")], [term()], order=2, runtime="a")), now)

    def test_a_runtime_change_does_not_continue_an_unnamed_record(self):
        watch = Watch()
        one = only(watch.see(raw(1, [agent(None)], [term(inc=None)], order=1, runtime="a")))
        two = watch.see(raw(2, [agent(None)], [term(inc=None)], order=2, runtime="b"))
        self.assertNotIn(one["session_id"], [s["session_id"] for s in two["agent_sessions"]
                                             if s["freshness"]["observed_now"]])

    def test_unordered_input_keeps_the_conservative_rule(self):
        watch = Watch()
        watch.see(raw(100, [agent(state="working")], [term()]))
        newest = watch.see(raw(100, [agent(state="done")], [term()]))  # same second, other content: taken
        self.assertEqual((newest["sequence"], only(newest)["activity"]), (2, "done"))
        self.assertEqual(watch.see(raw(100, [agent(state="done")], [term()])), newest)  # the same reply again
        self.assertEqual(watch.see(raw(20, [agent(state="blocked")], [term()])), newest)  # older, no order: ambiguous

    def test_the_feed_orders_by_request(self):
        class Source:
            mode = "live"
            polls = 0

            def collect(self):
                self.polls += 1
                return raw(50 - self.polls, [agent(state=("working", "done", "blocked")[self.polls - 1])], [term()]), None

        feed = TopologyFeed(Source())
        self.assertEqual([only(feed.poll_now().document)["activity"] for _ in range(3)], ["working", "done", "blocked"])

    def test_discovery_numbers_its_requests(self):
        disc = TopologyDiscovery(FakeRunner(raw(1)), cli_path="orca-test", git=False, environ={}, clock=lambda: BASE)
        self.assertEqual([disc.collect().order for _ in range(3)], [1, 2, 3])

    def test_a_recording_is_replayed_in_file_order(self):
        items = []
        for t, state in ((100, "working"), (100, "done"), (20, "blocked")):
            items += legacy_recording(raw(t, [agent(state=state)], [term()]))["observations"]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "capture.json"
            path.write_text(json.dumps({"observations": items}), encoding="utf-8")
            docs = cli.recorded_documents(path)
        self.assertEqual([(d["sequence"], only(d)["activity"]) for d in docs],
                         [(1, "working"), (2, "done"), (3, "blocked")])


class N10OpenPanelTest(unittest.TestCase):
    def test_done_without_an_open_panel_is_not_ambient(self):
        cases = {
            "no terminal row, complete listing": (dict(terms=[]), "not_listed"),
            "terminal listing failed": (dict(terms=[], drop=["terminals"]), "unverified"),
            "terminal listing without scope": (dict(terms=[], term_scope=None), "unverified"),
            "another pane only": (dict(terms=[term("other:leaf")]), "not_listed"),
            "orphaned PTY only": (dict(terms=[orphan()]), "orphan_pty"),
            "orphan without a recorded pane": (dict(terms=[orphan(None)]), "not_listed"),
        }
        for name, (kw, open_place) in cases.items():
            with self.subTest(case=name):
                s = only(Watch().see(raw(1, [agent(state="done")], **kw)))
                self.assertEqual((s["open_place"], s["presentation"]["intent"]), (open_place, "unobservable"))
                self.assertEqual((s["lifecycle"], s["end_evidence"], s["freshness"]["observed_now"]),
                                 ("active", None, True))

    def test_done_in_an_open_connected_panel_is_ambient(self):
        s = only(Watch().see(raw(1, [agent(state="done")], [term()])))
        self.assertEqual((s["open_place"], s["connection"], s["presentation"]["intent"]),
                         ("confirmed", "connected", "ambient"))

    def test_done_in_a_panel_that_is_listed_but_disconnected_is_not_ambient(self):
        s = only(Watch().see(raw(1, [agent(state="done")], [term(connected=False)])))
        self.assertEqual((s["open_place"], s["presentation"]["intent"]), ("confirmed", "unobservable"))

    def test_working_then_done_without_a_panel_shows_no_celebration(self):
        watch = Watch()
        watch.see(raw(1, [agent(state="working")], [term()]))
        self.assertEqual(only(watch.see(raw(2, [agent(state="done", updated=1001)], [])))["presentation"]["intent"],
                         "unobservable")

    def test_one_open_place_of_two_is_enough(self):
        s = only(Watch().see(raw(1, [agent(), agent(pane="closed:leaf")], [term()])))
        self.assertEqual((s["open_place"], s["presentation"]["intent"]), ("confirmed", "ambient"))

    def test_the_three_states_stay_distinct(self):
        unplaced = only(Watch().see(raw(1, [agent(state="done")], [])))
        watch = Watch()
        watch.see(raw(1, [agent(state="done")], [term()]))
        unseen = only(watch.see(raw(2, drop=["agents"])))
        self.assertEqual([(s["observation"]["status"], s["open_place"], s["lifecycle"]) for s in (unplaced, unseen)],
                         [("observed", "not_listed", "active"), ("source_unavailable", "unverified", "unknown")])


if __name__ == "__main__":
    unittest.main()
