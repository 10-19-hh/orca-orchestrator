"""Studio R2: invariants over seeded random observation sequences (all findings together). Fixed seeds, no clock."""

import random
import unittest

from json_schema_mini import errors
from orca_orchestrator.console.office import SeatBook, rooms
from orca_orchestrator.topology.contract import load_schema
from orca_orchestrator.topology.policy import StoreLimits
from studio_r2 import LOC, LOC2, ROOM2, SCOPE, Watch, agent, orphan, raw, term, worktree

SCHEMA = load_schema()
LIMITS = StoreLimits(sessions=12, dormant=6, terminals=10, tabs=10, worktrees=3, aliases=4, places=3)
SCOPES = (SCOPE, SCOPE, SCOPE, None, {}, {"hostIds": ["local"]}, {"hostIds": ["local"], "omittedHostIds": ["local"]},
          {"hostIds": ["local", "ssh:x"], "omittedHostIds": []}, {"hostIds": ["local"], "omittedHostIds": ["runtime:p"]})
EXITS = ({}, {}, {}, {"exitCause": {"kind": "exited", "exitCode": 0}}, {"exitCause": {"kind": "operator_close"}},
         {"exitCause": 3}, {"verdict": "live"}, {"verdict": "exited"}, {"verdict": "unverifiable"})


def observation(rng, t, order):
    panes = [f"t{n}:l" for n in range(6)]
    locs, hosts = (LOC, LOC, LOC2), ("local", "local", "local", "ssh:x", None)
    rows = [agent(rng.choice([None, "a", "b", "c", "d", f"s{rng.randrange(40)}"]), rng.choice(panes),
                  state=rng.choice(["working", "done", "blocked", "waiting", "odd"]), loc=rng.choice(locs),
                  host=rng.choice(hosts), kind=rng.choice(["terminal"] * 5 + ["chat"]), updated=rng.randrange(900, 1100))
            for _ in range(rng.randrange(0, 9))]
    terms = [(orphan if rng.random() < .2 else term)(rng.choice(panes), rng.choice([None, "i1", "i2", "i3"]),
                                                     loc=rng.choice(locs), host=rng.choice(hosts),
                                                     connected=rng.random() < .8, **rng.choice(EXITS))
             for _ in range(rng.randrange(0, 12))]
    wts = [worktree(), worktree(LOC2, ROOM2), worktree(LOC, "wt2:ssh:x", "ssh:x"), worktree(LOC2, "wt2:local:z", None)]
    obs = raw(t, rows, terms, worktrees=rng.sample(wts, rng.randrange(0, 5)), wt_scope=rng.choice(SCOPES),
              term_scope=rng.choice(SCOPES), agent_scope=rng.choice(SCOPES), runtime=rng.choice(["r", "r", "r", "r2"]),
              drop=[n for n in ("worktrees", "terminals", "agents") if rng.random() < .1], order=order)
    if rng.random() < .05:
        obs.replies["status"].result["runtime"]["reachable"] = False
    return obs


class InvariantTest(unittest.TestCase):
    def run_one(self, seed, mode):
        rng, watch, t = random.Random(seed), Watch(mode, limits=LIMITS), 0
        books, last = SeatBook(), 0
        for order in range(1, 81):
            t = max(0, t + rng.choice([0, 1, 5, 30, 60, 600, -40]))
            doc = watch.see(observation(rng, t, order))
            sessions = doc["agent_sessions"]
            self.assertEqual(errors(doc, SCHEMA), [])
            self.assertGreaterEqual(doc["sequence"], last)
            last = doc["sequence"]
            tr = watch.tracker
            self.assertLessEqual(len(tr.sessions), LIMITS.sessions)
            self.assertLessEqual(len(tr.terminals), LIMITS.terminals)
            self.assertLessEqual(len(tr.tabs), LIMITS.tabs)
            self.assertLessEqual(len(tr.worktrees), LIMITS.worktrees)
            self.assertLessEqual(len(tr.aliases), LIMITS.aliases)
            self.assertLessEqual(len(tr._session_keys), len(tr.sessions))
            self.assertTrue(set(tr._session_keys.values()) <= set(tr.sessions))
            self.assertEqual({k for ids in tr._by_place.values() for k in ids} - set(tr.sessions), set())
            for s in tr.sessions.values():
                self.assertLessEqual(len(s.places), LIMITS.places)
                for p in s.places:
                    self.assertIn(s.session_id, tr._by_place["room", p.worktree_id, p.pane_key])
            stations = [s["station_id"] for s in sessions if s["station_id"]]
            self.assertEqual(len(stations), len(set(stations)), "one station, one session")
            refs = [s["identity"]["canonical_ref"] for s in sessions if s["identity"]["canonical_ref"]]
            self.assertEqual(len(refs), len(set(refs)), "one record per canonical session")
            self.assertEqual(doc["summary"]["ended"], 0)
            for s in sessions:
                observed = s["observation"]["observed_now"]
                self.assertEqual(observed, s["observation"]["status"] == "observed")
                self.assertEqual(observed, s["presentation"]["visibility"] == "VISIBLE")
                if s["presentation"]["intent"] in ("ambient", "work_done"):
                    self.assertEqual(s["connection"], "connected")
            for room in rooms(doc):
                seats = books.sync(room.worktree_id, sessions)
                self.assertEqual(len(set(seats.values())), len(seats))
                self.assertEqual(len(seats), room.sessions)
                self.assertLessEqual(books.desks(room.worktree_id), LIMITS.sessions)
            books.keep(w["worktree_id"] for w in doc["worktrees"])
            if rng.random() < .2 and sessions:
                tr.dismiss(rng.choice(sessions)["session_id"])

    def test_live(self):
        for seed in range(40):
            with self.subTest(seed=seed):
                self.run_one(seed, "live")

    def test_recorded(self):
        for seed in range(100, 120):
            with self.subTest(seed=seed):
                self.run_one(seed, "recorded")

    def test_the_same_seed_gives_the_same_documents(self):
        def play():
            rng, watch = random.Random(7), Watch(limits=LIMITS)
            return [watch.see(observation(rng, n * 20, n)) for n in range(1, 30)]

        self.assertEqual(play(), play())


if __name__ == "__main__":
    unittest.main()
