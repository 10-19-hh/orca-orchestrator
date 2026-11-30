"""Studio R2 Work Package A: N01, N02, N04, N09 (identity and association)."""

import json
import unittest

from orca_orchestrator.console.office import SeatBook, rooms
from studio_r2 import (LOC2, PANE2, ROOM, ROOM2, SCOPE, Watch, agent, by_confirmed, only, orphan, raw, term,
                       worktree)


class N01RepeatedRowTest(unittest.TestCase):
    def test_a_row_without_id_or_incarnation_stays_observed(self):
        watch = Watch()
        docs = [only(watch.see(raw(i, [agent(None)], [term(inc=None)]))) for i in range(1, 6)]
        for s in docs:
            self.assertEqual((s["identity"]["basis"], s["lifecycle"], s["freshness"]["observed_now"]),
                             ("pane_only", "active", True))
            self.assertEqual(s["presentation"]["intent"], "ambient")
        self.assertEqual(len({s["session_id"] for s in docs}), 1)
        self.assertEqual({s["identity"]["confirmed"] for s in docs}, {False})

    def test_without_any_terminal_row_the_same_agent_row_stays_observed(self):
        watch = Watch()
        docs = [only(watch.see(raw(i, [agent(None, state="working")], []))) for i in range(1, 4)]
        self.assertEqual([s["freshness"]["observed_now"] for s in docs], [True] * 3)
        self.assertEqual([s["activity"] for s in docs], ["working"] * 3)

    def test_a_host_unknown_row_without_incarnation_stays_observed(self):
        watch = Watch()
        docs = [only(watch.see(raw(i, [agent(host=None)], [], wt_scope=None))) for i in range(1, 4)]
        self.assertEqual({s["identity"]["basis"] for s in docs}, {"host_unknown"})
        self.assertEqual([s["freshness"]["observed_now"] for s in docs], [True] * 3)

    def test_a_lost_incarnation_is_uncertain_identity_not_absence(self):
        watch = Watch()
        first = only(watch.see(raw(1, [agent(None)], [term()])))
        blind = only(watch.see(raw(2, [agent(None)], [], drop=["terminals"])))
        self.assertEqual(blind["session_id"], first["session_id"])
        self.assertEqual(blind["observation"]["status"], "unattributed_row")
        self.assertEqual(blind["observation"]["consecutive_misses"], 0)

    def test_an_id_less_row_does_not_revive_a_record_another_session_replaced(self):
        watch = Watch()
        watch.see(raw(1, [agent(None)], [term(inc=None)]))
        watch.see(raw(2, [agent("named")], [term(inc=None)]))
        doc = watch.see(raw(3, [agent(None)], [term(inc=None)]))
        self.assertEqual(len(doc["agent_sessions"]), 2)
        self.assertFalse(any(s["freshness"]["observed_now"] for s in doc["agent_sessions"]))

    def test_two_kinds_at_one_pane_are_not_one_row(self):
        doc = Watch().see(raw(1, [agent(None), agent(None, kind="chat")], [term(inc=None)]))
        self.assertEqual(len(doc["agent_sessions"]), 2)


class N02OrphanTest(unittest.TestCase):
    def linked(self, doc):
        return [t for t in doc["terminals"] if t["session_ids"]]

    def test_an_orphan_is_associated_through_its_recorded_pane(self):
        doc = Watch().see(raw(1, [agent(state="working")], [orphan()]))
        s = only(doc)
        terminal, = self.linked(doc)
        self.assertEqual(terminal["session_ids"], [s["session_id"]])
        self.assertEqual(terminal["association"], "recorded_pane")
        self.assertEqual(s["open_place"], "orphan_pty")

    def test_the_association_proves_neither_an_open_pane_nor_a_run_nor_an_end(self):
        s = only(Watch().see(raw(1, [agent(state="done")], [orphan()])))
        self.assertEqual((s["connection"], s["presentation"]["intent"]), ("unknown", "unobservable"))
        gone = Watch()
        gone.see(raw(1, [agent()], [orphan()]))
        s = only(gone.see(raw(2, [], [orphan(exitCause={"kind": "exited", "exitCode": 0}, connected=False)])))
        self.assertEqual((s["lifecycle"], s["end_evidence"]), ("missing", None))

    def test_an_orphan_alone_creates_no_session(self):
        doc = Watch().see(raw(1, [], [orphan()]))
        self.assertEqual(doc["agent_sessions"], [])
        self.assertEqual(len(doc["terminals"]), 1)

    def test_the_host_and_worktree_must_match(self):
        for row in (orphan(host="ssh:example"), orphan(host=None), orphan(loc=LOC2)):
            with self.subTest(host=row.get("executionHostId"), loc=row["worktreeId"]):
                scope = None if "executionHostId" not in row else SCOPE
                doc = Watch().see(raw(1, [agent()], [row], worktrees=[worktree(), worktree(LOC2, ROOM2)],
                                      wt_scope=scope))
                self.assertEqual(self.linked(doc), [])
                self.assertNotEqual(only(doc)["open_place"], "orphan_pty")

    def test_an_open_pane_wins_over_a_recorded_one(self):
        doc = Watch().see(raw(1, [agent()], [term(inc="now"), orphan(inc="old")]))
        self.assertEqual([t["association"] for t in self.linked(doc)], ["pane"])
        self.assertEqual(only(doc)["places"][0]["incarnation_id"],
                         next(t["incarnation_id"] for t in doc["terminals"] if t["association"] == "pane"))

    def test_two_orphans_of_one_pane_are_ambiguous(self):
        doc = Watch().see(raw(1, [agent()], [orphan(inc="a", pty="a"), orphan(inc="b", pty="b")]))
        self.assertEqual(self.linked(doc), [])
        self.assertEqual(only(doc)["connection"], "unknown")

    def test_a_malformed_or_foreign_recorded_key_is_ignored(self):
        for pane in ("no-separator", ":leaf", "tab:", "a:b:c", "other-tab:other-leaf"):
            with self.subTest(pane=pane):
                self.assertEqual(self.linked(Watch().see(raw(1, [agent()], [orphan(pane)]))), [])
        bad = orphan()
        bad["recordedPaneKey"] = 7
        self.assertEqual(Watch().see(raw(1, [agent()], [bad]))["sources"]["terminals"]["invalid_items"], 1)

    def test_a_recorded_pane_on_a_row_that_is_not_orphaned_is_ignored(self):
        row = orphan()
        row["orphaned"] = False
        self.assertEqual(self.linked(Watch().see(raw(1, [agent()], [row]))), [])

    def test_the_pty_id_is_not_published(self):
        doc = Watch().see(raw(1, [agent()], [orphan(pty="r2-repo::/synthetic/room@@private-pty")]))
        self.assertNotIn("private-pty", json.dumps(doc))


class N04PromotionTest(unittest.TestCase):
    def test_provisional_records_of_one_confirmed_session_converge(self):
        watch, book = Watch(), SeatBook()
        panes = [term(), term(PANE2, "inc-2")]
        before = watch.see(raw(1, [agent(None), agent(None, PANE2)], panes))
        seats = book.sync(ROOM, before["agent_sessions"])
        after = watch.see(raw(2, [agent(), agent(pane=PANE2)], panes))
        s = only(after)
        self.assertTrue(s["identity"]["confirmed"])
        self.assertEqual(len(s["places"]), 2)
        first = min(before["agent_sessions"], key=lambda x: x["arrival"])
        self.assertEqual(s["session_id"], first["session_id"])
        self.assertEqual(len(s["identity"]["merged_from"]), 1)
        self.assertEqual(book.sync(ROOM, after["agent_sessions"]), {s["session_id"]: seats[first["session_id"]]})

    def test_a_later_provisional_converges_into_the_known_session(self):
        watch = Watch()
        watch.see(raw(1, [agent()], [term()]))
        panes = [term(), term(PANE2, "inc-2")]
        watch.see(raw(2, [agent(), agent(None, PANE2)], panes))
        s = only(watch.see(raw(3, [agent(), agent(pane=PANE2)], panes)))
        self.assertEqual(len(s["places"]), 2)

    def test_another_process_is_not_merged(self):
        watch = Watch()
        watch.see(raw(1, [agent(None), agent(None, PANE2)], [term(), term(PANE2, "inc-2")]))
        doc = watch.see(raw(2, [agent(), agent(pane=PANE2)], [term(), term(PANE2, "inc-other")]))
        self.assertEqual(len(doc["agent_sessions"]), 2)
        self.assertEqual(by_confirmed(doc)[0]["identity"]["merged_from"], [])
        self.assertIsNone(by_confirmed(doc, False)[0]["end_evidence"])

    def test_two_names_at_one_pane_merge_nothing(self):
        watch = Watch()
        watch.see(raw(1, [agent(None)], [term()]))
        doc = watch.see(raw(2, [agent("one"), agent("two")], [term()]))
        self.assertEqual(len(doc["agent_sessions"]), 3)
        self.assertTrue(all(not s["identity"]["merged_from"] for s in doc["agent_sessions"]))

    def test_one_record_is_never_claimed_by_two_hosts(self):
        watch = Watch()
        watch.see(raw(1, [agent(host=None)], [term(host=None)], wt_scope=None))
        doc = watch.see(raw(2, [agent(), agent(host="ssh:example")], [term(), term(host="ssh:example")]))
        confirmed = by_confirmed(doc)
        self.assertEqual(len(confirmed), 2)
        self.assertEqual(len({s["session_id"] for s in confirmed}), 2)
        self.assertEqual(len(watch.tracker._session_keys), 2)
        self.assertEqual(len(by_confirmed(doc, False)), 1)  # nothing says whose the unresolved record was

    def test_weak_promotion_hands_the_station_over_without_claiming_identity(self):
        for inc_before, inc_after in ((None, None), (None, "inc-now"), ("inc-old", "inc-now")):
            with self.subTest(before=inc_before, after=inc_after):
                watch, book = Watch(), SeatBook()
                one = watch.see(raw(1, [agent(None)], [term(inc=inc_before)]))
                seat = book.sync(ROOM, one["agent_sessions"])[only(one)["session_id"]]
                two = watch.see(raw(2, [agent()], [term(inc=inc_after)]))
                new, = by_confirmed(two)
                old, = by_confirmed(two, False)
                self.assertNotEqual(new["session_id"], old["session_id"])
                self.assertEqual(new["station_id"], only(one)["station_id"])
                self.assertIsNone(old["station_id"])
                self.assertEqual(book.sync(ROOM, two["agent_sessions"]), {new["session_id"]: seat})
                self.assertEqual((old["lifecycle"], old["end_evidence"], old["presentation"]["visibility"]),
                                 ("missing", None, "DORMANT"))


class N09PlacementTest(unittest.TestCase):
    def test_a_host_unknown_session_is_placed_in_no_room(self):
        doc = Watch().see(raw(1, [agent(host=None)], [], wt_scope=None))
        s = only(doc)
        self.assertEqual((s["identity"]["basis"], s["worktree_id"]), ("host_unknown", None))
        self.assertEqual(s["placement"], {"state": "unresolved", "reason": "host_unknown"})
        self.assertIsNone(s["station_id"])
        self.assertEqual([r.sessions for r in rooms(doc)], [0])
        self.assertEqual(doc["summary"]["unresolved"], 1)
        self.assertEqual(SeatBook().sync(ROOM, doc["agent_sessions"]), {})

    def test_an_id_less_row_of_an_unknown_host_is_unresolved_too(self):
        s = only(Watch().see(raw(1, [agent(None, host=None)], [term(host=None)], wt_scope=None)))
        self.assertEqual((s["worktree_id"], s["placement"]["state"]), (None, "unresolved"))

    def test_a_complete_worktree_scope_resolves_the_host(self):
        s = only(Watch().see(raw(1, [agent(host=None)], [term(host=None)])))
        self.assertEqual((s["worktree_id"], s["placement"]), (ROOM, {"state": "room", "reason": None}))

    def test_the_panes_own_host_resolves_the_row(self):
        s = only(Watch().see(raw(1, [agent(host=None)], [term()], wt_scope=None)))
        self.assertEqual((s["worktree_id"], s["identity"]["confirmed"]), (ROOM, True))

    def test_two_possible_hosts_resolve_nothing(self):
        both = [worktree(), worktree(key="wt2:ssh:other", host="ssh:example")]
        s = only(Watch().see(raw(1, [agent(host=None)], [], worktrees=both)))
        self.assertIsNone(s["worktree_id"])

    def test_recovered_host_keeps_the_record_only_with_the_same_process(self):
        watch = Watch()
        first = only(watch.see(raw(1, [agent(host=None)], [term(host=None)], wt_scope=None)))
        s = only(watch.see(raw(2, [agent()], [term()])))
        self.assertEqual((s["session_id"], s["worktree_id"], s["identity"]["confirmed"]),
                         (first["session_id"], ROOM, True))
        watch = Watch()
        watch.see(raw(1, [agent(host=None)], [], wt_scope=None))
        self.assertEqual(len(watch.see(raw(2, [agent()], [term()]))["agent_sessions"]), 2)

    def test_a_terminal_of_an_unknown_host_is_in_no_room(self):
        doc = Watch().see(raw(1, [], [term(host=None)], wt_scope=None))
        self.assertEqual([t["worktree_id"] for t in doc["terminals"]], [None])
        self.assertEqual([r.devices for r in rooms(doc)], [0])


if __name__ == "__main__":
    unittest.main()
