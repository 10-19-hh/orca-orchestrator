"""Studio R2 preview integration: presentation policy on screen. No pet leaves without a declared end."""

import unittest

from orca_orchestrator.console.motion import Motion
from orca_orchestrator.topology import __main__ as cli
from orca_orchestrator.topology import scenarios as sc
from orca_orchestrator.topology.feed import TopologyFeed
from orca_orchestrator.topology.policy import StoreLimits
from studio_r2 import PANE2, ROOM, Watch, agent, only, raw, term
from test_console_app import AppTestCase, wait_until
from test_topology_preview import FakeClock, textual

if textual is not None:
    from orca_orchestrator.console.office_screen import TopologyPreviewApp


class Script:
    """A live-mode source that plays fixed observations, then repeats the last."""

    mode = "live"

    def __init__(self, *steps):
        self.steps, self.polls = list(steps), 0

    def collect(self):
        step = self.steps[min(self.polls, len(self.steps) - 1)]
        self.polls += 1
        if isinstance(step, Exception):
            raise step
        return step, None


class FeedPolicyTest(unittest.TestCase):
    def test_dismissal_is_applied_at_the_next_poll_and_undone_by_an_observation(self):
        feed = TopologyFeed(Script(raw(0, [agent()], [term()]), raw(30), raw(31), raw(32, [agent()], [term()])))
        sid = only(feed.poll_now().document)["session_id"]
        feed.poll_now()
        feed.dismiss(sid)
        self.assertEqual(only(feed.poll_now().document)["presentation"]["visibility"], "DISMISSED")
        self.assertEqual(only(feed.poll_now().document)["presentation"]["visibility"], "VISIBLE")

    def test_dismissing_something_observed_changes_nothing(self):
        feed = TopologyFeed(Script(raw(0, [agent()], [term()])))
        sid = only(feed.poll_now().document)["session_id"]
        feed.dismiss(sid)
        feed.dismiss("unknown")
        self.assertEqual(only(feed.poll_now().document)["presentation"]["visibility"], "VISIBLE")

    def test_the_text_summary_lists_what_is_set_apart(self):
        watch = Watch()
        watch.see(raw(0, [agent("a"), agent("u", "u:l", host=None)], [term()], wt_scope=None))
        doc = watch.see(raw(1, [agent("b"), agent("u", "u:l", host=None)], [term()], wt_scope=None))
        text = "\n".join(cli.text_lines(doc))
        self.assertIn("휴면 1", text)
        self.assertIn("방 미확정", text)
        self.assertNotIn("퇴장", text)
        full = Watch(limits=StoreLimits(sessions=1))
        doc = full.see(raw(1, [agent("a"), agent("b", PANE2)], [term(), term(PANE2, "i2")]))
        self.assertIn("표시 한도 초과", "\n".join(cli.text_lines(doc)))


@unittest.skipIf(textual is None, "textual is not installed")
class PreviewPolicyTest(AppTestCase):
    def app(self, *steps, **kw):
        feed = TopologyFeed(Script(*steps))
        if kw:
            feed.tracker.limits = StoreLimits(**kw)
        clock = FakeClock()
        return TopologyPreviewApp(feed, interval=3600, motion=Motion.NORMAL, clock=clock, colors="full", salt=1), clock

    async def poll(self, pilot, app):
        before = app.applied
        await pilot.press("r")
        await wait_until(pilot, lambda: app.applied > before)

    def side(self, app):
        return str(app.query_one("#pv-list").render())

    def frames(self, app, clock, seconds=3):
        seen = set()
        for _ in range(int(seconds * 8)):
            clock.t += 0.125
            app.office.redraw()
            seen |= {(sid, a.intent) for sid, a in app.office.actors.items()}
        return seen

    async def test_away_keeps_the_seat_then_dormant_leaves_without_an_exit(self):
        app, clock = self.app(raw(0, [agent(), agent("stay", PANE2)], [term(), term(PANE2, "i2")]),
                              *(raw(t, [agent("stay", PANE2)], [term(PANE2, "i2")]) for t in (30, 60, 90)),
                              raw(120, [agent(), agent("stay", PANE2)], [term(), term(PANE2, "i2")]))
        async with app.run_test(size=(160, 44)) as pilot:
            await wait_until(pilot, lambda: app.applied == 1)
            slots = dict(app.office.slots)
            gone = next(s["session_id"] for s in app.doc["agent_sessions"] if s["arrival"] == 2)
            for _ in range(2):
                await self.poll(pilot, app)
                self.assertEqual(app.office.slots, slots)
                self.assertEqual(app.office.actors[gone].intent, "unobservable")
                self.assertIn("미확인", self.side(app))
            await self.poll(pilot, app)
            intents = self.frames(app, clock)
            self.assertNotIn(gone, app.office.actors)
            self.assertNotIn(gone, app.office.slots)
            self.assertNotIn("exit", {i for _, i in intents})
            self.assertIn("휴면 1", self.side(app))
            self.assertIn("종료 아님", self.side(app))
            await self.poll(pilot, app)
            self.assertEqual(app.office.slots, slots)  # the identity and the free seat are restored
            self.assertNotIn("휴면 1", self.side(app))

    async def test_a_new_conversation_takes_the_desk(self):
        app, _ = self.app(*(raw(t, [agent(f"generation-{t}")], [term()]) for t in range(1, 9)))
        async with app.run_test(size=(160, 44)) as pilot:
            await wait_until(pilot, lambda: app.applied == 1)
            for _ in range(7):
                await self.poll(pilot, app)
            self.assertEqual((len(app.office.actors), app.office.seats.desks(ROOM)), (1, 1))
            self.assertIn("휴면 7", self.side(app))

    async def test_x_clears_an_unobserved_pet_and_never_an_observed_one(self):
        app, clock = self.app(raw(0, [agent()], [term()]), raw(1), raw(2), raw(3, [agent()], [term()]))
        async with app.run_test(size=(160, 44)) as pilot:
            await wait_until(pilot, lambda: app.applied == 1)
            sid = only(app.doc)["session_id"]
            await pilot.press("x")
            self.assertIn(sid, app.office.actors)
            await self.poll(pilot, app)
            await pilot.press("x")
            await pilot.pause()
            self.assertEqual((app.office.actors, app.office.slots), ({}, {}))
            self.assertIn("정리 1", self.side(app))
            self.assertNotIn("exit", {i for _, i in self.frames(app, clock)})
            await self.poll(pilot, app)
            self.assertEqual(only(app.doc)["presentation"]["visibility"], "DISMISSED")
            self.assertEqual(only(app.doc)["lifecycle"], "missing")
            await self.poll(pilot, app)
            self.assertIn(sid, app.office.actors)

    async def test_unresolved_sessions_are_listed_in_no_room(self):
        app, _ = self.app(raw(1, [agent("u", host=None)], [], wt_scope=None))
        async with app.run_test(size=(160, 44)) as pilot:
            await wait_until(pilot, lambda: app.applied == 1)
            self.assertEqual(app.office.actors, {})
            self.assertIn("방 미확정 1", self.side(app))

    async def test_capacity_is_said(self):
        rows = [agent(f"s-{n}", f"t-{n}:l") for n in range(4)]
        app, _ = self.app(raw(1, rows, [term(f"t-{n}:l", f"i-{n}") for n in range(4)]), sessions=2)
        async with app.run_test(size=(160, 44)) as pilot:
            await wait_until(pilot, lambda: app.applied == 1)
            self.assertEqual(len(app.office.actors), 2)
            self.assertIn("표시 한도 초과", str(app.query_one("#pv-banner").render()))

    async def test_a_failed_poll_keeps_dormant_entries_apart(self):
        app, _ = self.app(raw(0, [agent("a")], [term()]), raw(1, [agent("b")], [term()]), OSError("synthetic"))
        async with app.run_test(size=(160, 44)) as pilot:
            await wait_until(pilot, lambda: app.applied == 1)
            await self.poll(pilot, app)
            slots = dict(app.office.slots)
            await self.poll(pilot, app)
            self.assertIsNotNone(app.failed)
            self.assertEqual(app.office.slots, slots)
            self.assertEqual({s["presentation"]["visibility"] for s in app.doc["agent_sessions"]}, {"AWAY", "DORMANT"})

    async def test_rooms_that_left_the_document_are_forgotten(self):
        app, _ = self.app(sc.raw(sc.Step([sc.W1, sc.W2]), sc.START), raw(99999999))
        async with app.run_test(size=(160, 44)) as pilot:
            await wait_until(pilot, lambda: app.applied == 1)
            app.office.seats.held["gone-room"] = {"station-9": 0}
            app.office.seats.built["gone-room"] = 1
            await self.poll(pilot, app)
            self.assertNotIn("gone-room", app.office.seats.held)
            self.assertNotIn("gone-room", app.office.seats.built)


if __name__ == "__main__":
    unittest.main()
