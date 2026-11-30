"""Long-run load for the topology tracker: the same synthetic input before and after R2.

Usage: ``PYTHONPATH=<checkout>/src python -B bench_r2.py [--quick]``. Prints one JSON object per line. Runs on
47f2dbc (before) and on the R2 branch (after). Every value is synthetic; nothing here starts Orca, Git or a session.
Times cover one poll as the preview does it: parse, observe, public projection, seat assignment, room summary.
Written for R2 (2026-11-30); the independent reviewer's own script is ``independent-review/review_probes.py``.
"""

import platform
import sys
from datetime import datetime, timedelta, timezone
from json import dumps
from statistics import median
from time import perf_counter

from orca_orchestrator.console.office import SeatBook, rooms
from orca_orchestrator.topology import TopologyTracker, parse_observation, topology_document
from orca_orchestrator.topology.parse import RawObservation, Reply

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)
SCOPE = {"hostIds": ["local"], "omittedHostIds": []}


def room(n):
    loc = f"bench-repo::C:/synthetic/room-{n}"
    return loc, {"id": loc, "identity": {"key": f"wt2:local:bench-room-{n}"}, "repoId": "bench-repo",
                 "hostId": "local", "path": f"C:/synthetic/room-{n}", "displayName": f"room-{n}",
                 "branch": "refs/heads/main"}


def raw(t, rows=(), worktrees=(), agents_ok=True):
    """``rows``: (locator, tab, leaf, incarnation, session id)."""

    layouts = [{"worktreeId": loc, "root": {"type": "group", "groupId": "g", "activeTabId": tab, "tabs": [
        {"tabId": tab, "panes": {"type": "terminal", "tabId": tab, "leafId": leaf}}]}} for loc, tab, leaf, _, _ in rows]
    replies = {
        "status": Reply({"runtime": {"state": "ready", "reachable": True, "connectionState": "connected",
                                     "appVersion": "1.4.280", "runtimeId": "bench-runtime"}}),
        "worktrees": Reply({"worktrees": list(worktrees), "hostScope": SCOPE}),
        "terminals": Reply({"terminals": [
            {"tabId": tab, "leafId": leaf, "connected": True, "worktreeId": loc, "incarnationId": inc,
             "executionHostId": "local"} for loc, tab, leaf, inc, _ in rows],
            "visualLayouts": layouts, "hostScope": SCOPE}),
    }
    if agents_ok:
        replies["agents"] = Reply({"agents": [
            {"orcaSessionId": sid, "kind": "terminal", "agent": "codex", "state": "done", "worktreeId": loc,
             "paneKey": f"{tab}:{leaf}", "updatedAt": 1000, "hostId": "local"}
            for loc, tab, leaf, _, sid in rows], "hostScope": SCOPE})
    return RawObservation(BASE + timedelta(seconds=t), replies)


class Run:
    def __init__(self):
        self.tracker, self.book, self.costs, self.t = TopologyTracker(), SeatBook(), [], 0

    def poll(self, *args, step=30, **kw):
        self.t += step
        ob = raw(self.t, *args, **kw)
        start = perf_counter()
        doc = topology_document(self.tracker.observe(parse_observation(ob)))
        if hasattr(self.book, "keep"):  # R2: rooms the document no longer has
            self.book.keep(w["worktree_id"] for w in doc["worktrees"])
        for summary in rooms(doc):
            self.book.sync(summary.worktree_id, doc["agent_sessions"])
        self.costs.append((perf_counter() - start) * 1000)
        return doc

    def report(self, name, doc, window=20, **extra):
        tail = sorted(self.costs[-window:])
        tr = self.tracker
        visible = sum((s["presentation"].get("visibility", "VISIBLE") in ("VISIBLE", "AWAY"))
                      for s in doc["agent_sessions"])
        print(dumps({
            "scenario": name, **extra, "sessions": len(tr.sessions), "on_floor": visible,
            "canonical_index": len(tr._session_keys), "aliases": len(getattr(tr, "aliases", ())),
            "terminals": len(tr.terminals), "tabs": len(tr.tabs), "worktrees": len(tr.worktrees),
            "locators": len(tr.locators), "place_index": len(getattr(tr, "_by_place", ())),
            "arrival_index": len(tr._session_arrival), "seat_rooms": len(self.book.held),
            "seats": sum(map(len, self.book.held.values())), "desks": sum(self.book.built.values()),
            "ended": doc["summary"]["ended"], "p50_ms": round(median(tail), 3),
            "p95_ms": round(tail[max(0, int(len(tail) * .95) - 1)], 3)}), flush=True)


def growth(limit):
    run, (loc, wt), started = Run(), room(1), perf_counter()
    for i in range(1, limit + 1):
        sid = None if i % 2 else f"bench-session-{i}"
        doc = run.poll([(loc, f"tab-{i}", "leaf", f"inc-{i}", sid)], [wt])
        if i in (50, 100, 200, 400, 1000, 1001):
            run.report("growth", doc, polls=i, total_s=round(perf_counter() - started, 2))
    for _ in range(20):
        doc = run.poll([(loc, "tab-2", "leaf", "inc-2", "bench-session-2")], [wt])
    run.report("growth-then-idle", doc, polls=limit + 20)


def generations(limit):
    run, (loc, wt) = Run(), room(1)
    for i in range(1, limit + 1):
        doc = run.poll([(loc, "tab", "leaf", "inc", f"generation-{i}")], [wt])
        if i in (8, 50, 200):
            run.report("same-pane-generations", doc, polls=i)


def hundred_rooms():
    run = Run()
    all_rooms = [room(n) for n in range(1, 101)]
    rows = [(loc, f"tab-{n}", "leaf", f"inc-{n}", f"room-session-{n}") for n, (loc, _) in enumerate(all_rooms, 1)]
    for _ in range(30):
        doc = run.poll(rows, [wt for _, wt in all_rooms])
    run.report("100-rooms-all-present", doc, polls=30)
    run = Run()
    for n, (loc, wt) in enumerate(all_rooms, 1):
        doc = run.poll([(loc, f"tab-{n}", "leaf", f"inc-{n}", f"room-session-{n}")], [wt], step=1800)
    run.report("100-rooms-one-at-a-time", doc, polls=100)


def outage():
    run, (loc, wt) = Run(), room(1)
    rows = [(loc, f"tab-{n}", "leaf", f"inc-{n}", f"steady-{n}") for n in range(1, 21)]
    before = run.poll(rows, [wt])
    ids = sorted(s["session_id"] for s in before["agent_sessions"])
    for _ in range(300):
        down = run.poll(rows, [wt], agents_ok=False, step=60)
    run.report("long-outage", down, polls=301)
    back = run.poll(rows, [wt])
    run.report("recovery", back, polls=302, same_ids=sorted(s["session_id"] for s in back["agent_sessions"]) == ids)


print(dumps({"python": platform.python_version(), "system": platform.system()}), flush=True)
quick = "--quick" in sys.argv
growth(200 if quick else 1001)
generations(50 if quick else 200)
hundred_rooms()
outage()
