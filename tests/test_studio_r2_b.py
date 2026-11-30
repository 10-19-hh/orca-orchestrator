"""Studio R2 Work Package B: N03, N05 (bounded session store, conversation generations, presentation policy)."""

import time
import unittest
from datetime import timedelta

from orca_orchestrator.console.office import SeatBook, rooms
from orca_orchestrator.topology import parse_observation
from orca_orchestrator.topology.policy import PresentationPolicy, StoreLimits
from studio_r2 import ROOM, Watch, agent, only, orphan, raw, term, worktree

LIMITS = StoreLimits()


def sizes(watch):
    tr = watch.tracker
    return {"sessions": len(tr.sessions), "keys": len(tr._session_keys), "aliases": len(tr.aliases),
            "terminals": len(tr.terminals), "tabs": len(tr.tabs), "worktrees": len(tr.worktrees),
            "locators": len(tr.locators), "places": len(tr._by_place), "arrivals": len(tr._session_arrival),
            "recorded": len(tr._recorded), "repos": len(tr.repos)}


def visibility(doc):
    return {s["session_id"]: s["presentation"]["visibility"] for s in doc["agent_sessions"]}


class N03GrowthTest(unittest.TestCase):
    def test_1001_polls_stay_bounded_in_every_structure(self):
        watch, book, costs, seen = Watch(), SeatBook(), [], {}
        for i in range(1, 1002):
            pane = f"tab-{i}:leaf"
            obs = raw(i * 30, [agent(None if i % 2 else f"s-{i}", pane)], [term(pane, f"inc-{i}")])
            start = time.perf_counter()
            doc = watch.see(obs)
            book.sync(ROOM, doc["agent_sessions"])
            costs.append(time.perf_counter() - start)
            if i in (50, 100, 200, 400, 1000, 1001):
                seen[i] = sizes(watch)
                with self.subTest(polls=i):
                    self.assertEqual(doc["summary"]["ended"], 0)
                    self.assertLessEqual(len(watch.tracker.sessions), LIMITS.dormant + LIMITS.sessions)
                    self.assertLessEqual(len(watch.tracker.sessions), LIMITS.dormant + 8)
                    self.assertLessEqual(len(book.held[ROOM]), 8)
                    self.assertLessEqual(book.desks(ROOM), 8)
                    self.assertLessEqual(rooms(doc)[0].sessions, 8)
                    self.assertLessEqual(doc["summary"]["sessions"], 8)
        self.assertEqual(seen[400], seen[1000])  # flat, not merely capped
        # Cost is flat too: a loose ratio, so that a busy machine cannot fail it, but S*T growth would.
        self.assertLess(sorted(costs[-50:])[25], 4 * sorted(costs[150:200])[25])
        self.assertTrue(all(s["end_evidence"] is None for s in doc["agent_sessions"]))
        self.assertGreater(doc["capacity"]["sessions"]["evicted"], 0)

    def test_a_hundred_rooms_one_at_a_time(self):
        watch, book = Watch(), SeatBook()
        for n in range(1, 301):
            loc, key = f"r2-repo::/synthetic/room-{n}", f"wt2:local:r2-room-{n}"
            doc = watch.see(raw(n * 1800, [agent(f"s-{n}", f"t-{n}:l", loc=loc)], [term(f"t-{n}:l", f"i-{n}", loc=loc)],
                                worktrees=[worktree(loc, key)]))
            book.keep(w["worktree_id"] for w in doc["worktrees"])
            for r in rooms(doc):
                book.sync(r.worktree_id, doc["agent_sessions"])
        bound = LIMITS.dormant + 8
        for name, size in sizes(watch).items():
            self.assertLessEqual(size, 2 * bound, name)
        self.assertLessEqual(len(book.held), bound)
        self.assertLessEqual(len(book.built), bound)

    def test_a_hundred_rooms_present_together_all_stay(self):
        watch = Watch()
        locs = [f"r2-repo::/synthetic/room-{n}" for n in range(100)]
        wts = [worktree(loc, f"wt2:local:r2-room-{n}") for n, loc in enumerate(locs)]
        rows = [agent(f"s-{n}", f"t-{n}:l", loc=loc) for n, loc in enumerate(locs)]
        terms = [term(f"t-{n}:l", f"i-{n}", loc=loc) for n, loc in enumerate(locs)]
        for i in range(1, 12):
            doc = watch.see(raw(i * 30, rows, terms, worktrees=wts))
        self.assertEqual((doc["summary"]["rooms"], doc["summary"]["sessions"]), (100, 100))
        self.assertEqual(doc["capacity"]["state"], "ok")

    def test_orphans_tabs_and_aliases_are_bounded(self):
        watch = Watch(limits=StoreLimits(aliases=5))
        for i in range(0, 120, 2):
            a, b = f"a-{i}:l", f"b-{i}:l"
            terms = [term(a, f"ia-{i}"), term(b, f"ib-{i}"), orphan(f"old-{i}:l", f"io-{i}", pty=f"p-{i}")]
            watch.see(raw(i * 60, [agent(None, a), agent(None, b)], terms))
            watch.see(raw(i * 60 + 30, [agent(f"n-{i}", a), agent(f"n-{i}", b)], terms))
        s = sizes(watch)
        self.assertLessEqual(s["aliases"], 5)
        for name in ("terminals", "tabs", "recorded"):
            self.assertLessEqual(s[name], 40, name)

    def test_places_of_one_session_are_bounded_without_scope(self):
        watch = Watch()
        for i in range(60):
            pane = f"t-{i}:l"
            doc = watch.see(raw(i * 30, [agent("same", pane)], [term(pane, f"i-{i}")], agent_scope=None))
        self.assertLessEqual(len(only(doc)["places"]), LIMITS.places)
        self.assertTrue(any(p.get("observed_now", True) for p in only(doc)["places"]))

    def test_a_host_that_never_proves_absence_is_bounded_by_the_stale_policy(self):
        watch = Watch(limits=StoreLimits(sessions=40, dormant=10))
        for i in range(400):
            doc = watch.see(raw(i * 60, [agent(f"s-{i}", f"t-{i}:l")], [term(f"t-{i}:l", f"i-{i}")], agent_scope=None))
            self.assertLessEqual(len(watch.tracker.sessions), 50)
        self.assertTrue(all(s["observation"]["consecutive_misses"] == 0 for s in doc["agent_sessions"]))
        self.assertEqual({s["presentation"]["reason"] for s in doc["agent_sessions"]
                          if s["presentation"]["visibility"] == "DORMANT"}, {"stale_unproven"})


class N03CapacityTest(unittest.TestCase):
    def test_more_observed_sessions_than_the_limit_is_stated(self):
        watch = Watch(limits=StoreLimits(sessions=5))
        rows = [agent(f"s-{n}", f"t-{n}:l") for n in range(8)]
        terms = [term(f"t-{n}:l", f"i-{n}") for n in range(8)]
        docs = [watch.see(raw(i, rows, terms)) for i in range(1, 4)]
        for doc in docs:
            self.assertEqual(len(doc["agent_sessions"]), 5)
            self.assertEqual(doc["capacity"]["state"], "exceeded")
            self.assertEqual(doc["capacity"]["sessions"]["not_admitted"], 3)
            self.assertIn("capacity_exceeded", {d["category"] for d in doc["diagnostics"]})
        self.assertEqual({s["session_id"] for s in docs[0]["agent_sessions"]},
                         {s["session_id"] for s in docs[2]["agent_sessions"]})
        self.assertEqual(len(watch.tracker._session_keys), 5)

    def test_an_observed_session_is_never_evicted_and_dormant_go_first(self):
        watch = Watch(limits=StoreLimits(sessions=4, dormant=4))
        watch.see(raw(0, [agent("keep", "k:l"), agent("old", "o:l")], [term("k:l", "ik"), term("o:l", "io")]))
        for i in range(1, 5):
            doc = watch.see(raw(i * 30, [agent("keep", "k:l")], [term("k:l", "ik")]))
        self.assertIn("DORMANT", visibility(doc).values())
        doc = watch.see(raw(200, [agent("keep", "k:l"), agent("away", "a:l")], [term("k:l", "ik"), term("a:l", "ia")]))
        doc = watch.see(raw(201, [agent("keep", "k:l")], [term("k:l", "ik")]))
        doc = watch.see(raw(202, [agent("keep", "k:l"), agent("n1", "n1:l"), agent("n2", "n2:l")],
                            [term("k:l", "ik"), term("n1:l", "i1"), term("n2:l", "i2")]))
        self.assertEqual(sorted(visibility(doc).values()), ["AWAY", "VISIBLE", "VISIBLE", "VISIBLE"])
        self.assertEqual(doc["capacity"]["sessions"]["evicted"], 1)
        self.assertEqual(doc["summary"]["ended"], 0)

    def test_too_many_terminals_never_look_like_closed_panes(self):
        watch = Watch(limits=StoreLimits(terminals=3, tabs=3))
        rows = [agent(f"s-{n}", f"t-{n}:l", state="working") for n in range(6)]
        terms = [term(f"t-{n}:l", f"i-{n}") for n in range(6)]
        docs = [watch.see(raw(i, rows, terms)) for i in (1, 2)]
        self.assertEqual(docs[1]["capacity"]["terminals"]["not_admitted"], 3)
        self.assertNotIn("not_listed", {s["open_place"] for s in docs[1]["agent_sessions"]})
        self.assertEqual([s["session_id"] for s in docs[0]["agent_sessions"]],
                         [s["session_id"] for s in docs[1]["agent_sessions"]])
        self.assertTrue(all(s["freshness"]["observed_now"] for s in docs[1]["agent_sessions"]))

    def test_too_many_rooms_and_repositories_are_stated(self):
        watch = Watch(limits=StoreLimits(worktrees=2))
        wts = [worktree(f"r::/synthetic/{n}", f"wt2:local:w-{n}") for n in range(4)]
        doc = watch.see(raw(1, worktrees=wts))
        self.assertEqual((len(doc["worktrees"]), doc["capacity"]["worktrees"]["not_admitted"]), (2, 2))

    def test_limits_are_validated(self):
        for bad in (dict(sessions=0), dict(dormant=-1), dict(terminals=True)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                StoreLimits(**bad)
        with self.assertRaises(ValueError):
            PresentationPolicy(dormant_misses=0)


class N05GenerationTest(unittest.TestCase):
    def test_a_new_conversation_in_the_pane_reuses_the_station(self):
        watch, book = Watch(), SeatBook()
        stations = set()
        for i in range(1, 9):
            doc = watch.see(raw(i, [agent(f"generation-{i}")], [term()]))
            seats = book.sync(ROOM, doc["agent_sessions"])
            self.assertEqual((len(seats), book.desks(ROOM)), (1, 1))
            now = [s for s in doc["agent_sessions"] if s["freshness"]["observed_now"]]
            stations.add(now[0]["station_id"])
            self.assertEqual(len(now), 1)
        self.assertEqual(len(stations), 1)
        self.assertEqual((doc["summary"]["sessions"], doc["summary"]["dormant"], doc["summary"]["ended"]), (1, 7, 0))
        self.assertTrue(all(s["end_evidence"] is None and s["lifecycle"] != "ended" for s in doc["agent_sessions"]))

    def test_generations_are_bounded(self):
        watch = Watch()
        for i in range(1, 301):
            doc = watch.see(raw(i, [agent(f"generation-{i}")], [term()]))
        self.assertLessEqual(len(doc["agent_sessions"]), LIMITS.dormant + 1)
        self.assertLessEqual(len(watch.tracker._session_keys), LIMITS.dormant + 1)

    def test_the_station_is_kept_while_another_place_is_not_ruled_out(self):
        for scope in (None, {"hostIds": ["local"], "omittedHostIds": ["local"]}, {"hostIds": ["local"]}):
            with self.subTest(scope=scope):
                watch = Watch()
                first = only(watch.see(raw(1, [agent("old")], [term()])))
                doc = watch.see(raw(2, [agent("new")], [term()], agent_scope=scope))
                old = next(s for s in doc["agent_sessions"] if s["session_id"] == first["session_id"])
                self.assertEqual((old["presentation"]["visibility"], old["station_id"]), ("AWAY", first["station_id"]))

    def test_a_conversation_open_in_another_pane_keeps_its_station(self):
        watch = Watch()
        other = "second:leaf"
        one = only(watch.see(raw(1, [agent("a"), agent("a", other)], [term(), term(other, "i2")])))
        doc = watch.see(raw(2, [agent("b"), agent("a", other)], [term(), term(other, "i2")]))
        a = next(s for s in doc["agent_sessions"] if s["session_id"] == one["session_id"])
        self.assertEqual((a["presentation"]["visibility"], a["station_id"]), ("VISIBLE", one["station_id"]))
        self.assertEqual(len({s["station_id"] for s in doc["agent_sessions"]}), 2)

    def test_a_resumed_conversation_is_restored_at_its_place(self):
        watch, book = Watch(), SeatBook()
        first = only(watch.see(raw(1, [agent("a")], [term()])))
        watch.see(raw(2, [agent("b")], [term()]))
        doc = watch.see(raw(3, [agent("a")], [term()]))
        a = next(s for s in doc["agent_sessions"] if s["session_id"] == first["session_id"])
        self.assertEqual((a["presentation"]["visibility"], a["reappeared"], a["station_id"]),
                         ("VISIBLE", True, first["station_id"]))
        self.assertEqual(len(book.sync(ROOM, doc["agent_sessions"])), 1)


class PresentationPolicyTest(unittest.TestCase):
    def steady(self, watch, start, count, step=30, **kw):
        for i in range(count):
            doc = watch.see(raw(start + i * step, **kw))
        return doc

    def test_dormant_needs_both_misses_and_time(self):
        watch = Watch()
        watch.see(raw(0, [agent()], [term()]))
        quick = [only(watch.see(raw(t)))["presentation"]["visibility"] for t in (1, 2, 3, 4, 5)]
        self.assertEqual(quick, ["AWAY"] * 5)  # many misses, under 60 s
        self.assertEqual(only(watch.see(raw(60)))["presentation"],
                         {"intent": "unobservable", "new": False, "visibility": "DORMANT",
                          "reason": "missing_in_complete_listings", "stale": False})
        watch = Watch()
        watch.see(raw(0, [agent()], [term()]))
        self.assertEqual([only(watch.see(raw(t)))["presentation"]["visibility"] for t in (600, 1200, 1800)],
                         ["AWAY", "AWAY", "DORMANT"])  # long, but only then the third miss

    def test_failed_and_partial_queries_are_not_misses(self):
        watch = Watch()
        watch.see(raw(0, [agent()], [term()]))
        watch.see(raw(100))
        watch.see(raw(200))
        for i, kw in enumerate((dict(drop=["agents"]), dict(agent_scope=None), dict(agent_scope={"hostIds": []}),
                                dict(agent_scope={"hostIds": ["local"], "omittedHostIds": ["local"]}))):
            s = only(watch.see(raw(300 + i, **kw)))
            self.assertEqual((s["observation"]["consecutive_misses"], s["presentation"]["visibility"]), (2, "AWAY"))
        s = only(watch.see(raw(400)))
        self.assertEqual((s["observation"]["consecutive_misses"], s["presentation"]["visibility"]), (3, "DORMANT"))

    def test_an_observation_resets_the_count(self):
        watch = Watch()
        for t in (0, 100, 200):
            watch.see(raw(t, [agent()] if t == 0 else (), [term()]))
        watch.see(raw(300, [agent()], [term()]))
        self.assertEqual(only(watch.see(raw(400)))["observation"]["consecutive_misses"], 1)

    def test_a_long_outage_keeps_the_seat_and_says_stale(self):
        watch, book = Watch(), SeatBook()
        first = watch.see(raw(0, [agent()], [term()]))
        seat = book.sync(ROOM, first["agent_sessions"])
        for i in range(1, 400):
            doc = watch.see(raw(i * 60, drop=["agents"]))
        s = only(doc)
        self.assertEqual((s["presentation"]["visibility"], s["presentation"]["stale"], s["lifecycle"]),
                         ("AWAY", True, "unknown"))
        self.assertEqual(book.sync(ROOM, doc["agent_sessions"]), seat)
        back = only(watch.see(raw(400 * 60, [agent()], [term()])))
        self.assertEqual((back["session_id"], back["station_id"], back["presentation"]["visibility"],
                          back["presentation"]["stale"]),
                         (s["session_id"], s["station_id"], "VISIBLE", False))

    def test_a_rediscovered_dormant_session_gets_its_free_seat_back(self):
        watch, book = Watch(), SeatBook()
        panes = [term(), term("b:l", "ib"), term("c:l", "ic")]
        doc = watch.see(raw(0, [agent("a"), agent("b", "b:l"), agent("c", "c:l")], panes))
        seats = book.sync(ROOM, doc["agent_sessions"])
        a = next(s for s in doc["agent_sessions"] if seats[s["session_id"]] == 1)
        rest = [agent("a"), agent("b", "b:l"), agent("c", "c:l")]
        gone = next(r for r in rest if r["orcaSessionId"] == {1: "b", 2: "c", 3: "a"}[a["arrival"]])  # arrival follows the pane key
        rest.remove(gone)
        for t in (30, 60, 90):
            doc = watch.see(raw(t, rest, panes))
            now = book.sync(ROOM, doc["agent_sessions"])
        self.assertNotIn(a["session_id"], now)
        self.assertEqual(doc["summary"]["sessions"], 2)
        self.assertEqual(rooms(doc)[0].sessions, 2)
        doc = watch.see(raw(120, rest + [gone], panes))
        self.assertEqual(book.sync(ROOM, doc["agent_sessions"])[a["session_id"]], 1)

    def test_dismissal_is_display_only_and_undone_by_an_observation(self):
        watch, book = Watch(), SeatBook()
        s = only(watch.see(raw(0, [agent()], [term()])))
        self.assertFalse(watch.tracker.dismiss(s["session_id"]))  # observed now: nothing to clear
        watch.see(raw(1))
        self.assertTrue(watch.tracker.dismiss(s["session_id"]))
        doc = watch.see(raw(2))
        d = only(doc)
        self.assertEqual((d["presentation"]["visibility"], d["lifecycle"], d["end_evidence"], d["ended_at"]),
                         ("DISMISSED", "missing", None, None))
        self.assertEqual((book.sync(ROOM, doc["agent_sessions"]), doc["summary"]["dismissed"]), ({}, 1))
        self.assertNotEqual(d["presentation"]["intent"], "exit")
        back = only(watch.see(raw(3, [agent()], [term()])))
        self.assertEqual(back["presentation"]["visibility"], "VISIBLE")
        self.assertFalse(watch.tracker.dismiss("not-a-session"))

    def test_the_policy_is_configurable(self):
        watch = Watch(policy=PresentationPolicy(dormant_misses=1, dormant_after=timedelta(0)))
        watch.see(raw(0, [agent()], [term()]))
        self.assertEqual(only(watch.see(raw(1)))["presentation"]["visibility"], "DORMANT")

    def test_eviction_loses_only_what_the_policy_says(self):
        watch = Watch(limits=StoreLimits(dormant=1))
        first = only(watch.see(raw(0, [agent("a")], [term()])))
        for i in range(1, 4):
            watch.see(raw(i, [agent(f"later-{i}")], [term()]))
        doc = watch.see(raw(9, [agent("a")], [term()]))
        a = next(s for s in doc["agent_sessions"] if s["freshness"]["observed_now"])
        self.assertEqual(a["identity"]["canonical_ref"], first["identity"]["canonical_ref"])
        self.assertTrue(a["presentation"]["new"])  # its earlier record, and when it was first seen, are gone
        self.assertFalse(a["reappeared"])

    def test_returned_documents_are_not_changed_by_later_polls(self):
        watch = Watch()
        a = watch.tracker.observe(parse_observation(raw(1, [agent(state="working")], [term()])))
        watch.see(raw(2))
        self.assertEqual((a.sessions[0].lifecycle.value, a.sessions[0].activity.value), ("active", "working"))
        self.assertTrue(a.sessions[0].places[0].observed_now)
        self.assertTrue(a.terminals[0].listed)


if __name__ == "__main__":
    unittest.main()
