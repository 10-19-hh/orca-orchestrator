"""Reconciles read-only observations of worktrees, terminal processes and agent sessions."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Mapping

from .model import (
    ORCA_STATES,
    Activity,
    AgentRowObs,
    Availability,
    Connection,
    EndEvidence,
    ExitProof,
    GitWorktreeObs,
    IdentityBasis,
    Intent,
    KNOWN_PROVIDERS,
    Lifecycle,
    Observation,
    Place,
    Provider,
    ProviderBasis,
    RepoState,
    SessionState,
    SourceView,
    TabState,
    TerminalObs,
    TerminalState,
    Topology,
    WorkerLink,
    WorktreeLifecycle,
    WorktreeState,
)
from .parse import locator_hash

ENDED_RETENTION = timedelta(minutes=10)
_ATTENTION = (Activity.BLOCKED, Activity.WAITING)
LOCAL_HOSTS = frozenset({"local"})  # the host the Git cross-check runs on (Orca hostId)
_SHORT_NAME = re.compile(r"~\d")    # an 8.3 short-name segment: not comparable with its long form


def normalize_path(path: str) -> str:
    """Compares Orca and Git paths: slashes unified, trailing slash dropped, drive paths case-folded."""

    p = path.replace("\\", "/").rstrip("/")
    return p.casefold() if len(p) >= 2 and p[1] == ":" else p


def path_comparable(path: str | None) -> bool:
    """False when two spellings of one directory could differ: UNC, extended-length (``//?/``), 8.3 short names."""

    if not path:
        return False
    p = path.replace("\\", "/")
    return not p.startswith("//") and not _SHORT_NAME.search(p)


def _key(prefix: str, *parts: str | None) -> str:
    payload = json.dumps(parts, ensure_ascii=True, separators=(",", ":"))
    return prefix + ":" + hashlib.sha256(payload.encode()).hexdigest()[:32]


def provisional_id(worktree_id: str, pane_key: str, incarnation: str | None) -> str:
    return _key("prov", worktree_id, pane_key, incarnation)


def decide_intent(st: SessionState) -> Intent:
    """First matching rule wins; the order is the behaviour priority of the Studio spec."""

    if st.lifecycle is Lifecycle.ENDED:
        return Intent.EXIT
    if st.lifecycle is Lifecycle.ACTIVE and st.activity in _ATTENTION:
        return Intent.ATTENTION
    if (st.lifecycle is not Lifecycle.ACTIVE or st.connection is Connection.DISCONNECTED
            or st.activity is Activity.UNKNOWN):
        return Intent.UNOBSERVABLE
    if st.worker is not None and st.worker.phase == "finishing":
        return Intent.FINISHING
    if st.activity is Activity.WORKING:
        return Intent.WORK
    if st.previous_activity is Activity.WORKING:
        return Intent.WORK_DONE
    return Intent.AMBIENT


class TopologyTracker:
    def __init__(self, mode: str = "live", demo: dict | None = None,
                 ended_retention: timedelta = ENDED_RETENTION) -> None:
        if mode not in ("live", "recorded", "demo"):
            raise ValueError(mode)
        self.mode, self.demo = mode, demo
        self.ended_retention = ended_retention
        self.sequence = 0
        self._recording_runtime: str | None = None
        self._latest: Topology | None = None
        self._clear_entities()

    def _clear_entities(self) -> None:
        self.repos: dict[str, RepoState] = {}
        self.worktrees: dict[str, WorktreeState] = {}
        self.locators: dict[tuple[str | None, str], str] = {}
        self._current_hosts: dict[str, set[str | None]] = {}
        self._worktree_scope = SourceView(Availability.UNKNOWN)
        self._session_keys: dict[tuple[str, str, str], str] = {}
        self.terminals: dict[tuple[str, str], TerminalState] = {}
        self.tabs: dict[tuple[str, str], TabState] = {}
        self.sessions: dict[str, SessionState] = {}
        self._session_arrival: dict[str, int] = defaultdict(int)
        self._worktree_arrival = 0

    # --- public ---------------------------------------------------------------------------

    def observe(self, obs: Observation, worker_links: Mapping[str, WorkerLink] | None = None, *,
                demo_ends: frozenset[str] | set[str] | None = None) -> Topology:
        """``demo_ends``: session IDs a synthetic DEMO step declares ended. Refused outside DEMO mode."""

        if demo_ends and self.mode != "demo":
            raise ValueError("synthetic session ends are DEMO-only")
        if self._latest is not None and obs.at <= self._latest.observed_at:
            return copy.deepcopy(self._latest)
        worker_links = ({key: link for key, link in worker_links.items() if link.basis == "demo_synthetic"}
                        if self.mode == "demo" and worker_links is not None else None)
        runtime_changed = (self.mode == "recorded" and obs.runtime.connected and obs.runtime.runtime_id is not None
                           and obs.runtime.runtime_id != self._recording_runtime)
        if runtime_changed:
            # A legacy file may concatenate unrelated hosts that each call themselves "local".
            self._clear_entities()
            self._recording_runtime = obs.runtime.runtime_id
        self.sequence += 1
        at = obs.at
        diagnostics: list[dict] = []
        self._repos(obs, at)
        self._worktrees(obs, at)
        current_terms = self._terminals(obs, at)
        self._tabs(obs)
        self._sessions(obs, at, current_terms, worker_links or {}, frozenset(demo_ends or ()))
        self._expire(at)
        for name, view in self._source_views(obs).items():
            if view.availability not in (Availability.AVAILABLE, Availability.NOT_CONFIGURED):
                diagnostics.append({
                    "source": name, "availability": view.availability.value,
                    "category": view.error.category if view.error else None,
                    "code": view.error.code if view.error else None,
                    "invalid_items": view.invalid_items, "truncated": view.truncated,
                    "omitted_hosts": view.omitted_hosts,
                })
        unknown_refs = sorted({t.worktree_id for t in self.terminals.values() if t.worktree_id not in self.worktrees}
                              | {s.worktree_id for s in self.sessions.values() if s.worktree_id not in self.worktrees})
        if unknown_refs:
            diagnostics.append({"source": "relations", "availability": "partial", "category": "unknown_worktree_ref",
                                "code": None, "invalid_items": len(unknown_refs), "truncated": False,
                                "omitted_hosts": 0})
        self._latest = self._topology(obs, diagnostics, worker_links)
        return copy.deepcopy(self._latest)

    # --- sources --------------------------------------------------------------------------

    @staticmethod
    def _source_views(obs: Observation) -> dict[str, SourceView]:
        return {"repositories": obs.repos, "worktrees": obs.worktrees, "terminals": obs.terminals,
                "tabs": obs.tabs, "agent_sessions": obs.agents, "git": obs.git}

    def _repos(self, obs: Observation, at: datetime) -> None:
        view = obs.repos
        seen: set[str] = set()
        if view.usable:
            for r in view.items:
                seen.add(r.repo_id)
                st = self.repos.get(r.repo_id)
                if st is None:
                    self.repos[r.repo_id] = RepoState(r.repo_id, r.display_name, r.kind, at, at, True, r.path)
                else:
                    st.display_name, st.kind, st.path, st.last_seen_at, st.listed = r.display_name, r.kind, r.path, at, True
        for rid, st in self.repos.items():
            if rid not in seen:
                st.listed = False if view.complete else None

    def _worktrees(self, obs: Observation, at: datetime) -> None:
        view = obs.worktrees
        seen: set[str] = set()
        self._current_hosts = defaultdict(set)
        self._worktree_scope = view
        if view.usable:
            for w in sorted(view.items, key=lambda w: (w.key, w.host or "", w.locator)):
                host = w.host
                self._current_hosts[w.locator].add(host)
                key = (w.key if host in (None, "local") or w.key.startswith(f"wt2:{host}:")
                       else _key("worktree", host, w.key))
                seen.add(key)
                self.locators[host, w.locator] = key
                st = self.worktrees.get(key)
                if st is None:
                    self._worktree_arrival += 1
                    st = WorktreeState(key, w.identity_basis, w.repo_id, w.display_name, w.branch, w.is_main,
                                       w.archived, w.host, at, at, self._worktree_arrival)
                    self.worktrees[key] = st
                st.identity_basis, st.repo_id, st.display_name, st.branch = (
                    w.identity_basis, w.repo_id, w.display_name, w.branch)
                st.is_main, st.archived, st.host = w.is_main, w.archived, w.host
                st.locator, st.path, st.last_seen_at = w.locator, w.path, at
                st.lifecycle, st.missing_since = WorktreeLifecycle.ACTIVE, None
        for key, st in self.worktrees.items():
            if key in seen or st.lifecycle is WorktreeLifecycle.REMOVED:
                continue
            if view.covers(st.host):
                st.lifecycle = WorktreeLifecycle.MISSING
                st.missing_since = st.missing_since or at
            else:
                st.lifecycle = WorktreeLifecycle.UNKNOWN
        self._git(obs, at)

    def _git(self, obs: Observation, at: datetime) -> None:
        view = obs.git
        by_repo: dict[str, dict[str, GitWorktreeObs]] = defaultdict(dict)
        for g in view.items if view.usable else ():
            by_repo[g.repo_id][normalize_path(g.path)] = g

        anchored = {st.repo_id for st in self.worktrees.values()
                    if st.host in LOCAL_HOSTS and path_comparable(st.path)
                    and st.lifecycle is WorktreeLifecycle.ACTIVE
                    and normalize_path(st.path) in by_repo.get(st.repo_id, {})}
        for st in self.worktrees.values():
            st.git_listed = st.git_prunable = st.git_branch_matches = None
            if (st.host not in LOCAL_HOSTS or not path_comparable(st.path)
                    or st.repo_id not in view.answered_repo_ids or st.repo_id not in anchored):
                continue
            g = by_repo[st.repo_id].get(normalize_path(st.path))
            st.git_listed = g is not None and not g.prunable
            st.git_prunable = g.prunable if g is not None else None
            st.git_branch_matches = (g.branch == st.branch) if g is not None and g.branch and st.branch else None
            if st.lifecycle is WorktreeLifecycle.MISSING and st.git_listed is False:
                st.lifecycle = WorktreeLifecycle.REMOVED
                st.missing_since = st.missing_since or at

    def _host(self, locator: str, explicit: str | None) -> str | None:
        if explicit is not None:
            return explicit
        hosts = self._current_hosts.get(locator, set())
        host = next(iter(hosts)) if len(hosts) == 1 else None
        return host if self._worktree_scope.complete and self._worktree_scope.covers(host) else None

    def _wkey(self, locator: str, host: str | None = None) -> str:
        if host is None:
            candidates = {w for (h, loc), w in self.locators.items() if loc == locator}
            if len(candidates) == 1:
                return next(iter(candidates))
            return locator_hash(locator)
        return self.locators.get((host, locator)) or (locator_hash(locator) if host == "local" else _key("loc", host, locator))

    def _terminals(self, obs: Observation, at: datetime) -> dict[tuple[str, str], TerminalObs]:
        view = obs.terminals
        current = {}
        for t in view.items if view.usable else ():
            host = self._host(t.locator, t.host)
            wid = self._wkey(t.locator, host)
            key = (wid, t.pane_key)
            if key in current and current[key] != t:
                # A conflicting duplicate cannot lend connection or incarnation evidence.
                current[key] = None
            else:
                current[key] = t

        for key, t in current.items():
            if t is None:
                continue
            st = self.terminals.get(key)
            changed = bool(st and st.incarnation_id and t.incarnation_id and st.incarnation_id != t.incarnation_id)
            if st is None:
                st = TerminalState(t.pane_key, t.tab_id, t.leaf_id, key[0], t.connected,
                                   t.orphaned, t.incarnation_id, t.agent_identity, t.exit_cause, t.exit_proof, t.liveness, at, at)
                self.terminals[key] = st
            st.connected, st.orphaned, st.agent_identity = t.connected, t.orphaned, t.agent_identity
            st.exit_cause, st.exit_proof = t.exit_cause, t.exit_proof
            st.liveness, st.last_seen_at, st.listed = t.liveness, at, True
            st.incarnation_changed = changed
            st.incarnation_id = t.incarnation_id
        observed = {key: t for key, t in current.items() if t is not None}
        for key, st in self.terminals.items():
            if key not in observed:
                room = self.worktrees.get(key[0])
                st.listed = False if key not in current and room and view.covers(room.host) else None
                st.connected = None
                st.exit_cause = st.liveness = None
                st.incarnation_changed = False
        return observed

    def _tabs(self, obs: Observation) -> None:
        view = obs.tabs
        seen: set[tuple[str, str]] = set()
        if view.usable:
            for tab in view.items:
                wid = self._wkey(tab.locator, self._host(tab.locator, None))
                key = (wid, tab.tab_id)
                seen.add(key)
                self.tabs[key] = TabState(tab.tab_id, wid, tab.group_id, tab.active, tab.panes, True)
        for key, st in self.tabs.items():
            if key not in seen:
                room = self.worktrees.get(key[0])
                st.listed = False if room and view.covers(room.host) else None

    # --- sessions -------------------------------------------------------------------------

    def _session_key(self, row: AgentRowObs, host: str | None, wid: str, inc: str | None,
                     named_ids_at_place: set[str]) -> tuple[str, IdentityBasis] | None:
        occupants = [st for st in self.sessions.values() if st.lifecycle is not Lifecycle.ENDED
                     and st.kind == row.kind and (host is None or st.host in (None, host))
                     and any((p.worktree_id, p.pane_key) == (wid, row.pane_key) for p in st.places)]
        same_process = [st for st in occupants if inc is not None
                        and any((p.worktree_id, p.pane_key, p.incarnation_id) == (wid, row.pane_key, inc)
                                for p in st.places)]
        if row.session_id is not None and host is not None:
            canonical = (host, row.kind, row.session_id)
            key = self._session_keys.get(canonical)
            if key is not None:
                return key, IdentityBasis.ORCA_SESSION_ID
            upgrades = [st for st in same_process if st.identity_basis is not IdentityBasis.ORCA_SESSION_ID
                        and st.orca_id in (None, row.session_id) and len(named_ids_at_place) == 1]
            if len(upgrades) == 1:
                key = upgrades[0].session_id
            elif self.mode == "demo" and host == "local":
                key = row.session_id
            else:
                key = _key("session", self._recording_runtime, *canonical)
            self._session_keys[canonical] = key
            return key, IdentityBasis.ORCA_SESSION_ID

        if named_ids_at_place or (row.session_id is not None
                              and any(st.orca_id == row.session_id and st.host is not None for st in occupants)):
            return None  # Ambiguous row cannot update a confirmed resident or create a second one.
        if not inc and occupants:
            return None  # A unavailable incarnation cannot establish a different session.
        provisional = [s for s in same_process if s.orca_id == row.session_id
                       and s.identity_basis is not IdentityBasis.ORCA_SESSION_ID]
        if len(provisional) == 1:
            return provisional[0].session_id, provisional[0].identity_basis
        if any(s.identity_basis is IdentityBasis.ORCA_SESSION_ID for s in same_process):
            return None  # An ID-less row in the same observed process is not another session.
        if row.session_id is not None:
            return _key("unscoped", self._recording_runtime, row.kind, wid, row.pane_key, row.session_id, inc), IdentityBasis.HOST_UNKNOWN
        basis = IdentityBasis.PANE_INCARNATION if inc else IdentityBasis.PANE_ONLY
        scope = _key("recording", self._recording_runtime, wid) if self._recording_runtime is not None else wid
        return provisional_id(scope, row.pane_key, inc), basis

    def _provider(self, rows: list[AgentRowObs], places: list[Place]) -> tuple[Provider, ProviderBasis, str | None]:
        types = [r.agent_type for r in rows if r.agent_type and r.agent_type != "unknown"]
        if types:
            name = types[0].lower()
            provider = KNOWN_PROVIDERS.get(name, Provider.OTHER)
            safe = name if len(name) <= 32 and name.replace("-", "").replace("_", "").replace(".", "").isalnum() else None
            return provider, ProviderBasis.ORCA_AGENT_TYPE, safe
        for place in places:
            term = self.terminals.get((place.worktree_id, place.pane_key))
            hint = (term.agent_identity or "").lower() if term and term.listed else ""
            if hint in KNOWN_PROVIDERS:
                return KNOWN_PROVIDERS[hint], ProviderBasis.TERMINAL_AGENT_IDENTITY, hint
        return Provider.UNKNOWN, ProviderBasis.NONE, None

    def _sessions(self, obs: Observation, at: datetime, terms: dict[tuple[str, str], TerminalObs],
                  links: Mapping[str, WorkerLink], demo_ends: frozenset[str]) -> None:
        view = obs.agents
        groups = defaultdict(list)
        bases = {}
        rows = []
        for row in view.items if view.usable else ():
            host = self._host(row.locator, row.host)
            wid = self._wkey(row.locator, host)
            term = terms.get((wid, row.pane_key))
            if host is None and term is not None and term.host:
                host = term.host
            rows.append((row, host, wid))
        named = defaultdict(set)
        for row, host, wid in rows:
            if host is not None and row.session_id is not None:
                named[wid, row.pane_key].add(row.session_id)
        suppressed = set()
        for row, host, wid in sorted(rows, key=lambda x: (x[2], x[0].pane_key, x[0].session_id or "")):
            term = terms.get((wid, row.pane_key))
            inc = term.incarnation_id if term is not None else None
            result = self._session_key(row, host, wid, inc, named[wid, row.pane_key])
            if result is None:
                suppressed.add((wid, row.pane_key))
                continue
            key, basis = result
            groups[key].append((row, host, wid))
            bases[key] = basis
        for key, rows in groups.items():
            self._seen(key, bases[key], rows, at, terms, groups, view)
        for key, st in self.sessions.items():
            if key in groups or st.lifecycle is Lifecycle.ENDED:
                continue
            st.previous_activity, st.activity = st.activity, Activity.UNKNOWN
            if self.mode != "demo":
                st.places = [replace(p, observed_now=False) for p in st.places]
            if key in demo_ends:  # only a synthetic DEMO step states an end (observe refuses it elsewhere)
                st.lifecycle, st.end_evidence, st.ended_at = Lifecycle.ENDED, EndEvidence.DEMO_SYNTHETIC, at
            elif view.covers(st.host) and not any((p.worktree_id, p.pane_key) in suppressed for p in st.places):
                st.lifecycle = Lifecycle.MISSING
                st.missing_since = st.missing_since or at
            else:
                st.lifecycle = Lifecycle.UNKNOWN
            st.reappeared = st.incarnation_changed = False
        for st in self.sessions.values():
            st.process_exit = self._process_exit(st)
            st.connection = self._connection(st, obs)
            st.worker = links.get(st.session_id)
            st.intent = decide_intent(st)

    def _seen(self, key: str, basis: IdentityBasis, rows: list[tuple[AgentRowObs, str | None, str]], at: datetime,
              terms: dict[tuple[str, str], TerminalObs], groups: Mapping,
              view: SourceView) -> None:
        rows = sorted(rows, key=lambda x: (-(x[0].updated_at or 0), x[2], x[0].pane_key,
                                           x[0].state, x[0].agent_type or ""))
        primary, host, wid = rows[0]
        places: list[Place] = []
        placed = set()
        for r, _, room in rows:
            place_key = (room, r.pane_key)
            if r.kind != "terminal" or place_key in placed:
                continue
            placed.add(place_key)
            term = terms.get(place_key)
            tab = term.tab_id if term is not None else (r.pane_key.split(":", 1)[0] or None)
            old = self.sessions.get(key)
            previous_inc = next((p.incarnation_id for p in old.places
                                 if (p.worktree_id, p.pane_key) == place_key), None) if old else None
            places.append(Place(r.pane_key, tab, term.incarnation_id if term is not None else previous_inc, room))
        provider, provider_basis, agent_type = self._provider([r for r, _, _ in rows], places)
        activity = ORCA_STATES.get(primary.state, Activity.UNKNOWN)
        st = self.sessions.get(key)
        if st is None:
            self._session_arrival[wid] += 1
            st = SessionState(key, basis, primary.kind, wid, provider, provider_basis, agent_type, at, at,
                              self._session_arrival[wid])
            if basis is not IdentityBasis.ORCA_SESSION_ID:
                st.possible_predecessor = self._predecessor(wid, places, groups)
            self.sessions[key] = st
            st.previous_activity = Activity.UNKNOWN
        else:
            st.reappeared = st.lifecycle in (Lifecycle.MISSING, Lifecycle.UNKNOWN, Lifecycle.ENDED)
            old = {(p.worktree_id, p.pane_key): p.incarnation_id for p in st.places}
            st.incarnation_changed = any(p.incarnation_id and old.get((p.worktree_id, p.pane_key))
                                         and old[p.worktree_id, p.pane_key] != p.incarnation_id for p in places)
            st.previous_activity = st.activity
            if not view.covers(host):
                places.extend(replace(p, observed_now=False) for p in st.places
                              if (p.worktree_id, p.pane_key) not in placed)
        st.identity_basis, st.kind, st.worktree_id = basis, primary.kind, wid
        st.provider, st.provider_basis, st.agent_type = provider, provider_basis, agent_type
        st.host, st.orca_id = host, primary.session_id
        st.places = places
        if primary.updated_at is None or (st.activity_updated_at is not None
                                         and primary.updated_at < st.activity_updated_at):
            st.activity = Activity.UNKNOWN
        else:
            st.activity = st.last_activity = activity
            st.activity_updated_at = primary.updated_at
        st.lifecycle, st.missing_since, st.last_seen_at = Lifecycle.ACTIVE, None, at
        st.ended_at = st.end_evidence = None

    def _predecessor(self, wid: str, places: list[Place], groups: Mapping[str, list[AgentRowObs]]) -> str | None:
        panes = {p.pane_key for p in places}
        for other in self.sessions.values():
            if (other.worktree_id == wid and other.session_id not in groups and other.lifecycle is not Lifecycle.ENDED
                    and any(p.pane_key in panes for p in other.places)):
                return other.session_id
        return None

    def _process_exit(self, st: SessionState) -> ExitProof | None:
        """The weakest exit proof over the session's panes when every pane reports an exit for the incarnation the
        session was seen in (both IDs present and equal); ``None`` otherwise. A process fact, never a session end."""

        rank = (ExitProof.MALFORMED, ExitProof.UNVERIFIED, ExitProof.PROVEN)
        proofs = []
        for place in st.places:
            term = self.terminals.get((place.worktree_id, place.pane_key))
            if (term is None or term.listed is not True or term.exit_proof is None
                    or not place.incarnation_id or place.incarnation_id != term.incarnation_id):
                return None
            proofs.append(term.exit_proof)
        return min(proofs, key=rank.index) if proofs else None

    def _connection(self, st: SessionState, obs: Observation) -> Connection:
        if obs.runtime.health == "disconnected":
            return Connection.DISCONNECTED
        if not obs.runtime.connected or st.lifecycle is not Lifecycle.ACTIVE:
            return Connection.UNKNOWN
        if st.kind == "chat":
            return Connection.CONNECTED
        places = [p for p in st.places if p.observed_now]
        terminals = [self.terminals.get((p.worktree_id, p.pane_key)) for p in places]
        connections = [None if t is None or t.listed is not True or t.liveness == "unverifiable"
                       else False if t.liveness == "exited" else t.connected for t in terminals]
        if any(c is True for c in connections):
            return Connection.CONNECTED
        if connections and all(c is False for c in connections):
            return Connection.DISCONNECTED
        return Connection.UNKNOWN

    def _expire(self, at: datetime) -> None:
        for key in [k for k, s in self.sessions.items()
                    if s.lifecycle is Lifecycle.ENDED and s.ended_at and at - s.ended_at > self.ended_retention]:
            del self.sessions[key]
            self._session_keys = {canonical: sid for canonical, sid in self._session_keys.items() if sid != key}
        for key in [k for k, w in self.worktrees.items()
                    if w.lifecycle is WorktreeLifecycle.REMOVED and w.missing_since
                    and at - w.missing_since > self.ended_retention
                    and not any(s.worktree_id == k for s in self.sessions.values())]:
            del self.worktrees[key]

    # --- output ---------------------------------------------------------------------------

    def _topology(self, obs: Observation, diagnostics: list[dict],
                  worker_links: Mapping[str, WorkerLink] | None) -> Topology:
        order = {k: w.arrival for k, w in self.worktrees.items()}
        far = len(order) + 1
        sessions = sorted(self.sessions.values(), key=lambda s: (order.get(s.worktree_id, far), s.worktree_id, s.arrival))
        terminals = sorted(self.terminals.values(), key=lambda t: (order.get(t.worktree_id, far), t.worktree_id,
                                                                   t.first_seen_at, t.pane_key))
        tabs = sorted(self.tabs.values(), key=lambda t: (order.get(t.worktree_id, far), t.worktree_id, t.tab_id))
        for t in terminals:
            t.session_ids = tuple(s.session_id for s in sessions
                                  if s.lifecycle is not Lifecycle.ENDED and any((p.worktree_id, p.pane_key) == (t.worktree_id, t.pane_key) for p in s.places))
        snap = copy.deepcopy
        asked = [name for name, view in self._source_views(obs).items()
                 if view.availability not in (Availability.UNKNOWN, Availability.NOT_CONFIGURED)]
        return Topology(
            mode=self.mode, demo=snap(self.demo), observed_at=obs.at, sequence=self.sequence, runtime=obs.runtime,
            sources=self._source_views(obs),
            repositories=tuple(snap(r) for r in sorted(self.repos.values(), key=lambda r: (r.first_seen_at, r.repo_id))),
            worktrees=tuple(snap(w) for w in sorted(self.worktrees.values(), key=lambda w: w.arrival)),
            tabs=tuple(snap(t) for t in tabs),
            terminals=tuple(snap(t) for t in terminals),
            sessions=tuple(snap(s) for s in sessions),
            worker_links=Availability.AVAILABLE if worker_links is not None else Availability.NOT_IMPLEMENTED,
            diagnostics=tuple(diagnostics),
            provenance={"answered": asked},
        )
