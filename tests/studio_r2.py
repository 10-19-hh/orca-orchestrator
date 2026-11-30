"""Synthetic observations for the Studio R2 regressions (N01-N13). No Orca, no Git, no recorded data."""

from __future__ import annotations

import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from orca_orchestrator.topology import TopologyTracker, parse_observation, topology_document
from orca_orchestrator.topology.parse import RawObservation, Reply

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)
SCOPE = {"hostIds": ["local"], "omittedHostIds": []}
LOC = "r2-repo::/synthetic/room"
ROOM = "wt2:local:r2-room"
LOC2 = "r2-repo::/synthetic/second"
ROOM2 = "wt2:local:r2-second"
PANE = "r2-tab:r2-leaf"
PANE2 = "r2-tab-2:r2-leaf-2"


def agent(sid="r2-session", pane=PANE, *, state="done", loc=LOC, host="local", kind="terminal", updated=1000):
    row = dict(orcaSessionId=sid, kind=kind, agent="codex", state=state, worktreeId=loc, paneKey=pane,
               updatedAt=updated, hostId=host, title="synthetic title", lastAssistantMessage="synthetic text")
    if host is None:
        del row["hostId"]
    return row


def term(pane=PANE, inc="r2-inc", *, loc=LOC, host="local", connected=True, **extra):
    tab, _, leaf = pane.partition(":")
    row = dict(tabId=tab, leafId=leaf, connected=connected, worktreeId=loc, incarnationId=inc, executionHostId=host,
               ptyId="synthetic-pty", handle="synthetic-handle", preview="synthetic preview", **extra)
    if host is None:
        del row["executionHostId"]
    if inc is None:
        del row["incarnationId"]
    return row


def orphan(pane=PANE, inc="r2-inc", *, pty="r2-pty", **extra):
    """A 1.4.280 orphaned PTY row: tab and leaf are ``pty:<ptyId>``; the pane survives as ``recordedPaneKey``."""

    row = term(PANE, inc, **extra)
    row.update(tabId=f"pty:{pty}", leafId=f"pty:{pty}", orphaned=True)
    if pane is not None:
        row["recordedPaneKey"] = pane
    return row


def worktree(loc=LOC, key=ROOM, host="local", **extra):
    row = dict(id=loc, identity={"key": key}, repoId="r2-repo", hostId=host, path=loc.split("::")[1],
               displayName="room", branch="refs/heads/main", **extra)
    if host is None:
        del row["hostId"]
    return row


def raw(t, agents=(), terms=(), *, worktrees=None, wt_scope=SCOPE, term_scope=SCOPE, agent_scope=SCOPE,
        runtime="r2-runtime", drop=(), order=None):
    def listing(body, scope):
        return Reply(dict(body, hostScope=copy.deepcopy(scope)) if scope is not None else body)

    layouts = [{"worktreeId": r["worktreeId"], "root": {"type": "group", "groupId": "g", "activeTabId": r["tabId"],
                "tabs": [{"tabId": r["tabId"], "panes": {"type": "terminal", "tabId": r["tabId"],
                                                         "leafId": r["leafId"]}}]}}
               for r in terms if not r.get("orphaned")]
    replies = {
        "status": Reply({"runtime": {"state": "ready", "reachable": True, "connectionState": "connected",
                                     "appVersion": "1.4.280", "runtimeId": runtime}}),
        "worktrees": listing({"worktrees": [worktree()] if worktrees is None else list(worktrees)}, wt_scope),
        "terminals": listing({"terminals": list(terms), "visualLayouts": layouts}, term_scope),
        "agents": listing({"agents": list(agents)}, agent_scope),
    }
    for name in drop:
        replies.pop(name)
    obs = RawObservation(BASE + timedelta(seconds=t), replies)
    return obs if order is None else replace(obs, order=order)


class Watch:
    """One tracker fed raw observations, returning public documents."""

    def __init__(self, mode="live", **kw):
        self.tracker = TopologyTracker(mode, **kw)

    def see(self, obs, **kw):
        return topology_document(self.tracker.observe(parse_observation(obs)), **kw)


def only(doc):
    result, = doc["agent_sessions"]
    return result


def by_confirmed(doc, confirmed=True):
    return [s for s in doc["agent_sessions"] if s["identity"]["confirmed"] is confirmed]
