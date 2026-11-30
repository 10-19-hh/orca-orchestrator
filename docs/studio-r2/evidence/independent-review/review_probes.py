"""Independent synthetic evidence for 47f2dbc. Does not load the product test fixtures."""
import copy
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from statistics import mean
from time import perf_counter

from orca_orchestrator.console.office import SeatBook, rooms
from orca_orchestrator.orca.adapter import resolve_cli
from orca_orchestrator.orca.runner import BoundedCommandRunner, CommandOutputTooLarge, CommandTimeout
from orca_orchestrator.topology import TopologyTracker, parse_observation, topology_document
from orca_orchestrator.topology.discovery import TopologyCommandRefused, TopologyReadOnlyRunner
from orca_orchestrator.topology.parse import RawObservation, Reply

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)
LOC = "review-repo::C:/synthetic/repository"
ROOM = "wt2:local:review-room"
PANE = "review-tab:review-leaf"
SCOPE = {"hostIds": ["local"], "omittedHostIds": []}
SECRET = "sk-synthetic-review-canary-54321"
PATH = "C:/synthetic-private-review/path"
CONTENT = "SYNTHETIC-PRIVATE-TERMINAL-CONTENT"
SID = "synthetic-private-review-session-581"


def agent(sid=SID, *, pane=PANE, state="done", kind="terminal", loc=LOC, **fields):
    return dict(orcaSessionId=sid, kind=kind, agent="codex", state=state, worktreeId=loc,
                paneKey=pane, updatedAt=1000, hostId="local", title=CONTENT,
                lastAssistantMessage=SECRET, **fields)


def terminal(pane=PANE, incarnation="review-process", loc=LOC, **fields):
    tab, leaf = pane.split(":", 1)
    return dict(tabId=tab, leafId=leaf, connected=True, worktreeId=loc, incarnationId=incarnation,
                executionHostId="local", preview=CONTENT, ptyId=PATH, handle=SECRET, **fields)


def raw(t, agents=(), terminals=(), *, complete=True, runtime="review-runtime", branch="review-branch"):
    terms = list(terminals)
    wt = {"id": LOC, "identity": {"key": ROOM}, "repoId": "review-repo", "hostId": "local",
          "path": PATH, "displayName": "Fixture", "branch": "refs/heads/" + branch}
    layouts = [{"worktreeId": LOC, "root": {"type": "group", "groupId": "review-group", "activeTabId": tr["tabId"],
                 "tabs": [{"tabId": tr["tabId"], "panes": {"type": "terminal", "tabId": tr["tabId"],
                            "leafId": tr["leafId"]}}]}} for tr in terms if tr.get("tabId") and tr.get("leafId")]
    return RawObservation(BASE + timedelta(seconds=t), {
        "status": Reply({"runtime": {"state": "ready", "reachable": True, "connectionState": "connected",
                                     "appVersion": "1.4.280", "runtimeId": runtime}}),
        "worktrees": Reply({"worktrees": [wt], **({"hostScope": copy.deepcopy(SCOPE)} if complete else {})}),
        "terminals": Reply({"terminals": terms, "visualLayouts": layouts, "hostScope": copy.deepcopy(SCOPE)}),
        "agents": Reply({"agents": list(agents), "hostScope": copy.deepcopy(SCOPE)}),
    })


def observe(tracker, ob):
    return topology_document(tracker.observe(parse_observation(ob)))


def session(doc):
    result, = doc["agent_sessions"]
    return result


def report(key, **values):
    print(key, json.dumps(values, ensure_ascii=False), flush=True)


def ce01():
    tracker = TopologyTracker()
    docs = [session(observe(tracker, raw(i, [agent(None)], [terminal(incarnation=None)]))) for i in (1, 2, 3)]
    facts = [(s["identity"]["basis"], s["lifecycle"], s["presentation"]["intent"], s["freshness"]["observed_now"]) for s in docs]
    assert facts[0][1:] == ("active", "ambient", True) and facts[1][1:] == ("unknown", "unobservable", False)
    report("CE-01", observed=facts)


def ce02():
    tracker = TopologyTracker()
    orphan = terminal(orphaned=True, recordedPaneKey=PANE)
    orphan["tabId"] = orphan["leafId"] = None
    doc = observe(tracker, raw(1, [agent()], [orphan]))
    swapped = terminal("orphan-tab:orphan-leaf", orphaned=True, recordedPaneKey=PANE)
    doc2 = observe(tracker, raw(2, [agent()], [swapped]))
    assert not doc["terminals"] and session(doc)["connection"] == "unknown"
    assert not doc2["terminals"][0]["session_ids"] and session(doc2)["connection"] == "unknown"
    report("CE-02", null_keys_invalid=doc["sources"]["terminals"]["invalid_items"],
           alternate_key_linked=bool(doc2["terminals"][0]["session_ids"]))


def ce04():
    tracker = TopologyTracker()
    other = "review-two:review-leaf"
    panes = [terminal(), terminal(other, incarnation="second-process")]
    before = observe(tracker, raw(1, [agent(None), agent(None, pane=other)], panes))
    after = observe(tracker, raw(2, [agent(), agent(pane=other)], panes))
    states = [(s["identity"]["confirmed"], s["lifecycle"], len(s["places"])) for s in after["agent_sessions"]]
    assert len(before["agent_sessions"]) == len(after["agent_sessions"]) == 2
    assert (True, "active", 2) in states and (False, "missing", 1) in states
    report("CE-04", provisional_before=2, after=states, canonical_keys=len(tracker._session_keys))


def ce05():
    tracker, book = TopologyTracker(), SeatBook()
    docs = [observe(tracker, raw(i, [agent(f"generation-{i}")], [terminal()])) for i in range(1, 9)]
    for doc in docs:
        book.sync(ROOM, doc["agent_sessions"])
    last = docs[-1]
    assert len(book.held[ROOM]) == len(last["agent_sessions"]) == 8 and last["summary"]["ended"] == 0
    report("CE-05", current=1, old=7, seat_reservations=len(book.held[ROOM]), desks=book.desks(ROOM))


def ce06():
    tracker = TopologyTracker()
    observe(tracker, raw(1, [agent()], [terminal()]))
    ob = raw(2)
    del ob.replies["agents"].result["hostScope"]
    source = parse_observation(ob).agents
    no_scope = session(observe(tracker, ob))["lifecycle"]
    ob = raw(3)
    ob.replies["agents"].result["hostScope"] = {"hostIds": ["local"]}
    only_covered = session(observe(tracker, ob))["lifecycle"]
    ob = raw(4)
    ob.replies["agents"].result["hostScope"]["omittedHostIds"] = ["local"]
    overlap = session(observe(tracker, ob))["lifecycle"]
    assert no_scope == overlap == "unknown" and source.complete and not source.covers("local")
    assert only_covered == "missing"
    report("CE-06", no_scope=no_scope, global_complete_without_scope=source.complete,
           missing_required_scope_member=only_covered, covered_and_omitted=overlap)


def ce07():
    tracker = TopologyTracker()
    docs = [session(observe(tracker, raw(i, [agent()], [terminal(exitCause=cause)]))) for i, cause in enumerate(
        [{"kind": "unknown", "reason": "stop_unverified"}, {"kind": "operator_close"},
         {"kind": "exited", "exitCode": 0}, {"kind": "exited", "exitCode": True}], 1)]
    results = [(s["lifecycle"], s["process_exit"], s["connection"], s["presentation"]["intent"]) for s in docs]
    assert all(s["ended_at"] is None for s in docs) and results[2] == ("active", "proven", "connected", "ambient")
    closed = session(observe(tracker, raw(5)))
    expired = session(observe(tracker, raw(50000)))
    assert (closed["lifecycle"], expired["lifecycle"], expired["end_evidence"]) == ("missing", "missing", None)
    report("CE-07", unknown_close_proven_invalid=results, hours_absent=expired["lifecycle"])


def ce08():
    tracker = TopologyTracker()
    docs = [observe(tracker, raw(t, [agent(state=state)], [terminal()])) for t, state in (
        (100, "working"), (100, "done"), (20, "done"), (99, "done"), (101, "done"))]
    results = [(d["sequence"], session(d)["activity"]) for d in docs]
    assert results == [(1, "working")] * 4 + [(2, "done")]
    report("CE-08", equal_and_rollback=results)


def ce09():
    tracker = TopologyTracker()
    row = agent()
    row.pop("hostId")
    doc = observe(tracker, raw(1, [row], [], complete=False))
    s = session(doc)
    assert s["identity"]["basis"] == "host_unknown" and s["worktree_id"] == ROOM
    assert rooms(doc)[0].sessions == 1
    report("CE-09", identity=s["identity"]["basis"], assigned_local_room=True, room_population=rooms(doc)[0].sessions)


def ce10():
    s = session(observe(TopologyTracker(), raw(1, [agent()], [])))
    assert s["connection"] == "unknown" and s["presentation"]["intent"] == "ambient"
    report("CE-10", lifecycle=s["lifecycle"], connection=s["connection"], intent=s["presentation"]["intent"],
           terminal_count=0, advertised_places=len(s["places"]))


def ce11():
    def golden(commit, name):
        raw = subprocess.check_output(["git", "show", f"{commit}:tests/fixtures/topology_v1/{name}.json"])
        return json.loads(raw.decode("utf-8"))
    old = golden("3d59272", "session-ended")[-1]
    new = golden("HEAD", "session-ended")[-1]
    old_e = session(old)["end_evidence"]
    new_e = session(new)["end_evidence"]
    assert old["schema"] == new["schema"] == "orca-orchestrator/topology@1" and old_e != new_e
    report("CE-11", schema=new["schema"], old_end_evidence=old_e, new_end_evidence=new_e,
           new_session_fields=sorted(set(session(new)) - set(session(old))))


def ce12():
    # A later matching process can preserve presentation identity after one unavailable observation.
    tracker = TopologyTracker()
    first = session(observe(tracker, raw(1, [agent(None)], [terminal()])))
    partial = raw(2, [agent(None)], [])
    partial.replies.pop("terminals")
    second = session(observe(tracker, partial))
    assert first["session_id"] == second["session_id"] and second["lifecycle"] == "unknown"
    third = session(observe(tracker, raw(3, [agent()], [terminal()])))
    assert first["session_id"] == third["session_id"] and third["identity"]["confirmed"]
    live, recorded = TopologyTracker(), TopologyTracker("recorded")
    pairs = []
    for t, runtime in ((1, "runtime-a"), (2, "runtime-b")):
        ob = raw(t, [agent()], [terminal(incarnation=runtime)], runtime=runtime)
        pairs.append((session(observe(live, ob))["session_id"], session(observe(recorded, ob))["session_id"]))
    assert pairs[0][0] == pairs[1][0] and pairs[0][1] != pairs[1][1]
    separated = TopologyTracker()
    old = session(observe(separated, raw(1, [agent(None)], [terminal()])))
    replacement = observe(separated, raw(2, [agent()], [terminal(incarnation="different-process")]))
    assert len(replacement["agent_sessions"]) == 2
    assert old["session_id"] != next(s["session_id"] for s in replacement["agent_sessions"] if s["identity"]["confirmed"])
    moved = raw(4, [agent(loc="review-repo::C:/synthetic/different-worktree")],
                [terminal(loc="review-repo::C:/synthetic/different-worktree")])
    moved_wt = moved.replies["worktrees"].result["worktrees"][0]
    moved_wt.update(id="review-repo::C:/synthetic/different-worktree", identity={"key": "wt2:local:moved-review-room"})
    after_move = session(observe(tracker, moved))
    assert after_move["session_id"] == third["session_id"] and after_move["worktree_id"] != third["worktree_id"]
    remote = agent()
    remote["hostId"] = "ssh:review-example"
    scope = raw(5, [agent(), remote], [terminal()])
    host_docs = observe(TopologyTracker(), scope)["agent_sessions"]
    assert len(host_docs) == len({s["session_id"] for s in host_docs}) == 2
    report("CE-12", corroborated_promotion=True, lost_terminal_sample_stable=True, different_process_not_merged=True,
           live_reused_id_same_key=True, recorded_new_runtime_different_key=True,
           explicit_worktree_move_same_key=True, explicit_different_hosts_separate=True)


def supplemental_lifecycle():
    tracker = TopologyTracker()
    worktree = raw(1, [agent()], [terminal()])
    anchor = {"id": "review-repo::C:/synthetic/anchor", "identity": {"key": "wt2:local:anchor"},
              "repoId": "review-repo", "hostId": "local", "path": "C:/synthetic/anchor",
              "displayName": "Anchor"}
    worktree.replies["worktrees"].result["worktrees"].append(anchor)
    observe(tracker, worktree)
    ob = raw(2)
    ob.replies["worktrees"].result["worktrees"] = [anchor]
    ob.replies["git"] = Reply({"review-repo": {"porcelain": "worktree C:/synthetic/anchor\nbranch refs/heads/main\n"}})
    doc = observe(tracker, ob)
    removed = next(w for w in doc["worktrees"] if w["worktree_id"] == ROOM)
    assert removed["lifecycle"] == "removed" and removed["room"]["state"] == "closing"
    assert session(doc)["lifecycle"] == "missing" and session(doc)["end_evidence"] is None
    report("lifecycle-extra", removed_room="closing", session="missing", end_evidence=None)


def supplemental_indexes():
    tracker, book = TopologyTracker(), SeatBook()
    for index in range(1, 101):
        loc = f"review-repo::C:/synthetic/room-{index}"
        room = f"wt2:local:review-room-{index}"
        ob = raw(1800 * index, [agent(f"distinct-room-session-{index}", loc=loc)], [terminal(loc=loc)])
        ob.replies["worktrees"].result["worktrees"][0].update(id=loc, identity={"key": room}, path=loc.split("::")[1])
        ob.replies["terminals"].result["visualLayouts"][0]["worktreeId"] = loc
        doc = observe(tracker, ob)
        book.sync(room, doc["agent_sessions"])
    results = [len(tracker.worktrees), len(tracker.locators), len(tracker._session_arrival), len(book.held), len(book.built)]
    assert results == [100, 100, 100, 100, 100], results
    report("bounded-extra", polls=100, canonical_sessions=len(tracker.sessions), worktrees=results[0],
           locator_index=results[1], arrival_index=results[2], seat_room_index=results[3], desks_room_index=results[4])


def ce13():
    baseline = observe(TopologyTracker(), raw(1, [agent()], [terminal()]))
    result = json.dumps(baseline)
    assert all(marker not in result for marker in (PATH, CONTENT, SECRET, SID))
    no_meta = raw(1, [agent()], [terminal()])
    del no_meta.replies["status"].result["runtime"]["runtimeId"]
    recorded = observe(TopologyTracker("recorded"), no_meta)
    alternate = observe(TopologyTracker(), raw(1, [agent()], [terminal()], branch=SECRET))
    # Branch names are explicitly public. Canary in an intentionally public field tests the boundary.
    assert SECRET in json.dumps(alternate)
    assert session(recorded)["session_id"] == session(baseline)["session_id"]
    class Recorder:
        calls = 0
        def run(self, argv, **kwargs):
            self.calls += 1
            return type("Reply", (), {"stdout": "", "stderr": ""})()
    inner = Recorder()
    guard = TopologyReadOnlyRunner(inner, lambda: "review-orca-static.exe")
    try:
        guard.run(("other-static.exe", "status", "--json"), timeout=1)
    except TopologyCommandRefused:
        pass
    else:
        raise AssertionError("mismatched executable crossed guard")
    assert inner.calls == 0 and resolve_cli(environ={"ORCA_CLI_COMMAND": "review-configured.exe"}) == "review-configured.exe"
    evidence = []
    for code, exception, timeout in (
        ("import time; time.sleep(2)", CommandTimeout, .25),
        ("import sys; sys.stdout.write('X' * 4200000)", CommandOutputTooLarge, 5),
        ("import sys; sys.stderr.write('X' * 4200000)", CommandOutputTooLarge, 5),
    ):
        try:
            BoundedCommandRunner(4 * 1024 * 1024).run((sys.executable, "-c", code), timeout=timeout)
        except exception:
            evidence.append(exception.__name__)
        else:
            raise AssertionError(exception.__name__)
    report("CE-13", private_fields_suppressed=True, public_branch_echoes_canary=True,
           legacy_cross_mode_id_equal=True, wrong_executable_calls=inner.calls, bounded_process=evidence)


def ce03():
    tracker, seat_book = TopologyTracker(), SeatBook()
    checkpoints = {50, 100, 200, 400, 1000, 1001}
    total_start = perf_counter()
    costs = []
    for index in range(1, 1002):
        key = f"probe-tab-{index}:leaf"
        sid = None if index % 2 else f"probe-session-{index}"
        ob = raw(index * 1800, [agent(sid, pane=key)], [terminal(key, incarnation=f"process-{index}")])
        now = perf_counter()
        doc = observe(tracker, ob)
        seat_book.sync(ROOM, doc["agent_sessions"])
        costs.append((perf_counter() - now) * 1000)
        if index not in checkpoints:
            continue
        assert doc["summary"]["ended"] == 0 and len(tracker.sessions) == len(seat_book.held[ROOM]) == index
        report("CE-03", polls=index, sessions=len(tracker.sessions),
               provisional=sum(not s["identity"]["confirmed"] for s in doc["agent_sessions"]),
               canonical_index=len(tracker._session_keys), terminals=len(tracker.terminals), tabs=len(tracker.tabs),
               seats=len(seat_book.held[ROOM]), room_total=rooms(doc)[0].sessions, ended=0,
               window_mean_ms=round(mean(costs[-20:]), 3), total_seconds=round(perf_counter() - total_start, 3))
    # Reappearance and temporary query failure preserve identity but do not reclaim space.
    ob = raw(1002 * 1800)
    ob.replies.pop("agents")
    unavailable = observe(tracker, ob)
    restored = observe(tracker, raw(1003 * 1800, [agent("probe-session-2", pane="probe-tab-2:leaf")],
                                    [terminal("probe-tab-2:leaf", incarnation="process-2")]))
    assert unavailable["summary"]["unobservable"] == 1001 and len(restored["agent_sessions"]) == 1001
    assert sum(s["reappeared"] for s in restored["agent_sessions"]) == 1
    report("CE-03-recovery", partial_unobservable=1001, restored=1, retained=1001)


if sys.argv[1:] == ["--stress"]:
    ce03()
else:
    failures = 0
    for probe in (ce01, ce02, ce04, ce05, ce06, ce07, ce08, ce09, ce10, ce11, ce12, ce13,
                  supplemental_lifecycle, supplemental_indexes):
        try:
            probe()
        except Exception:
            import traceback
            traceback.print_exc()
            failures += 1
    sys.exit(bool(failures))
