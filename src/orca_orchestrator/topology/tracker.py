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
    ObservationStatus,
    OpenPlace,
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
    Visibility,
    WorkerLink,
    WorktreeLifecycle,
    WorktreeState,
    UNRESOLVED,
    is_unresolved,
)
from .parse import locator_hash

ENDED_RETENTION = timedelta(minutes=10)
MAX_MERGED = 8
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
    if st.connection is not Connection.CONNECTED:
        return Intent.UNOBSERVABLE  # done, but no open connected pane was seen: not someone free to walk around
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
        self._runtime_id: str | None = None
        self.generation = 0  # counts observed runtime-ID changes; not a claim about restarts in between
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
        self._by_place: dict[tuple[str, str, str], set[str]] = {}
        self._recorded: dict[tuple[str, str], tuple[str, str]] = {}  # (room, recorded pane) -> orphan row
        self.aliases: dict[str, str] = {}  # merged provisional record -> the session that kept the station
        self._stations = 0
        self._terminal_arrival = 0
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
        if obs.runtime.connected and obs.runtime.runtime_id is not None:
            self.generation += self._runtime_id not in (None, obs.runtime.runtime_id)
            self._runtime_id = obs.runtime.runtime_id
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
        unknown_refs = sorted({t.worktree_id for t in self.terminals.values()
                               if t.worktree_id not in self.worktrees and not is_unresolved(t.worktree_id)}
                              | {s.worktree_id for s in self.sessions.values()
                                 if s.worktree_id not in self.worktrees and not is_unresolved(s.worktree_id)})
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
        if host is None:  # A locator alone never chooses a room: two hosts may use the same one.
            return _key(UNRESOLVED.rstrip(":"), locator)
        return self.locators.get((host, locator)) or (locator_hash(locator) if host == "local" else _key("loc", host, locator))

    def _terminals(self, obs: Observation, at: datetime) -> dict[tuple[str, str], TerminalObs]:
        view = obs.terminals
        current: dict[tuple[str, str], TerminalObs | None] = {}
        for t in view.items if view.usable else ():
            key = (self._wkey(t.locator, self._host(t.locator, t.host)), t.pane_key)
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
                self._terminal_arrival += 1
                st = TerminalState(t.pane_key, t.tab_id, t.leaf_id, key[0], t.connected,
                                   t.orphaned, t.incarnation_id, t.agent_identity, t.exit_cause, t.exit_proof,
                                   t.liveness, at, at, arrival=self._terminal_arrival)
                self.terminals[key] = st
            st.connected, st.orphaned, st.agent_identity = t.connected, t.orphaned, t.agent_identity
            st.exit_cause, st.exit_proof = t.exit_cause, t.exit_proof
            st.liveness, st.last_seen_at, st.listed = t.liveness, at, True
            st.incarnation_changed = changed
            st.incarnation_id = t.incarnation_id
            st.recorded_pane = t.recorded_pane
        observed = {key: t for key, t in current.items() if t is not None}
        for key, st in self.terminals.items():
            if key not in observed:
                room = self.worktrees.get(key[0])
                st.listed = False if key not in current and room and view.covers(room.host) else None
                st.connected = None
                st.exit_cause = st.liveness = None
                st.incarnation_changed = False
        self._recorded = self._recorded_panes(current)
        return observed

    @staticmethod
    def _recorded_panes(current: Mapping[tuple[str, str], TerminalObs | None]) -> dict[tuple[str, str], tuple[str, str]]:
        """Orphaned PTYs by the pane they last recorded: same host and worktree (both are in the room key), one
        orphan per pane, and no row for the pane itself. Two claims, or an unknown host, associate nothing."""

        claims: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
        for key, t in current.items():
            if t is not None and t.recorded_pane is not None and not is_unresolved(key[0]):
                claims[key[0], t.recorded_pane].append(key)
        return {pane: keys[0] for pane, keys in claims.items() if len(keys) == 1 and pane not in current}

    def _terminal_key(self, room: str, pane_key: str) -> tuple[str, str] | None:
        """The terminal record joined to an agent's pane: the pane itself, else its one recorded orphan."""

        key = (room, pane_key)
        return key if key in self.terminals and key not in self._recorded else self._recorded.get(key)

    def _tabs(self, obs: Observation) -> None:
        view = obs.tabs
        seen: set[tuple[str, str]] = set()
        if view.usable:
            named = defaultdict(set)
            for t in obs.terminals.items:
                if t.host is not None:
                    named[t.locator, t.tab_id].add(t.host)
            for tab in view.items:
                hosts = named.get((tab.locator, tab.tab_id), ())
                wid = self._wkey(tab.locator, self._host(tab.locator, next(iter(hosts)) if len(hosts) == 1 else None))
                key = (wid, tab.tab_id)
                seen.add(key)
                self.tabs[key] = TabState(tab.tab_id, wid, tab.group_id, tab.active, tab.panes, True)
        for key, st in self.tabs.items():
            if key not in seen:
                room = self.worktrees.get(key[0])
                st.listed = False if room and view.covers(room.host) else None

    # --- sessions -------------------------------------------------------------------------

    def _at(self, room: str, locator: str, pane_key: str) -> list[SessionState]:
        """Records with a place at this pane, by room or (across a host or folder change) by locator."""

        keys = self._by_place.get(("room", room, pane_key), set()) | self._by_place.get(("loc", locator, pane_key), set())
        return [self.sessions[k] for k in sorted(keys)]

    def _index(self, st: SessionState, places: list[Place]) -> None:
        for p in st.places:
            for tag, where in (("room", p.worktree_id), ("loc", p.locator)):
                held = self._by_place.get((tag, where, p.pane_key))
                if held is not None:
                    held.discard(st.session_id)
                    if not held:
                        del self._by_place[tag, where, p.pane_key]
        st.places = places
        for p in places:
            for tag, where in (("room", p.worktree_id), ("loc", p.locator)):
                self._by_place.setdefault((tag, where, p.pane_key), set()).add(st.session_id)

    def _forget(self, key: str) -> None:
        st = self.sessions.pop(key)
        self._index(st, [])
        canonical = (st.host, st.kind, st.orca_id)
        if self._session_keys.get(canonical) == key:
            del self._session_keys[canonical]

    def _same_process(self, st: SessionState, room: str, locator: str, pane_key: str, inc: str | None) -> bool:
        return inc is not None and any(
            p.pane_key == pane_key and p.incarnation_id == inc and p.generation == self.generation
            and (p.worktree_id == room or p.locator == locator) for p in st.places)

    def _occupants(self, row: AgentRowObs, host: str | None, wid: str) -> list[SessionState]:
        return [st for st in self._at(wid, row.locator, row.pane_key) if st.lifecycle is not Lifecycle.ENDED
                and st.kind == row.kind and (host is None or st.host in (None, host))]

    def _upgrades(self, row: AgentRowObs, host: str | None, wid: str, inc: str | None,
                  named_ids_at_place: set[str]) -> list[SessionState]:
        """Provisional records the same observed process shows to be this now-named session."""

        if row.session_id is None or host is None or len(named_ids_at_place) != 1:
            return []
        return [st for st in self._occupants(row, host, wid)
                if st.identity_basis is not IdentityBasis.ORCA_SESSION_ID and st.orca_id in (None, row.session_id)
                and self._same_process(st, wid, row.locator, row.pane_key, inc)]

    def _session_key(self, row: AgentRowObs, host: str | None, wid: str, inc: str | None,
                     named_ids_at_place: set[str]) -> tuple[str, IdentityBasis] | None:
        if row.session_id is not None and host is not None:
            canonical = (host, row.kind, row.session_id)
            key = self._session_keys.get(canonical)
            if key is None:
                if self.mode == "demo" and host == "local":
                    key = row.session_id
                else:
                    key = _key("session", self._recording_runtime, *canonical)
                self._session_keys[canonical] = key
            return key, IdentityBasis.ORCA_SESSION_ID

        occupants = self._occupants(row, host, wid)
        if named_ids_at_place or (row.session_id is not None
                              and any(st.orca_id == row.session_id and st.host is not None for st in occupants)):
            return None  # Ambiguous row cannot update a confirmed resident or create a second one.
        if not inc and occupants:
            # The row cannot name its process. It is the same record only when that record never had one either,
            # is as unnamed as the row, and is the last thing seen at this pane.
            latest = max(st.last_seq for st in occupants)
            same = [st for st in occupants if st.identity_basis is not IdentityBasis.ORCA_SESSION_ID
                    and st.orca_id == row.session_id and st.last_seq == latest
                    and any(p.pane_key == row.pane_key and p.incarnation_id is None
                            and p.generation == self.generation for p in st.places)]
            if len(same) == 1 and sum(st.last_seq == latest for st in occupants) == 1:
                return same[0].session_id, same[0].identity_basis
            return None  # An unavailable incarnation cannot establish a different session.
        same_process = [st for st in occupants if self._same_process(st, wid, row.locator, row.pane_key, inc)]
        provisional = [s for s in same_process if s.orca_id == row.session_id
                       and s.identity_basis is not IdentityBasis.ORCA_SESSION_ID]
        if len(provisional) == 1:
            return provisional[0].session_id, provisional[0].identity_basis
        if any(s.identity_basis is IdentityBasis.ORCA_SESSION_ID for s in same_process):
            return None  # An ID-less row in the same observed process is not another session.
        if row.session_id is not None:
            return (_key("unscoped", self._recording_runtime, row.kind, wid, row.pane_key, row.session_id, inc),
                    IdentityBasis.HOST_UNKNOWN)
        basis = IdentityBasis.PANE_INCARNATION if inc else IdentityBasis.PANE_ONLY
        scope = _key("recording", self._recording_runtime, wid) if self._recording_runtime is not None else wid
        if self.generation:
            scope = _key("generation", str(self.generation), scope)
        return provisional_id(scope if row.kind == "terminal" else _key(row.kind, scope), row.pane_key, inc), basis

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
        pane_hosts = defaultdict(set)
        for t in terms.values():
            if t.host is not None and not t.orphaned:
                pane_hosts[t.locator, t.pane_key].add(t.host)
        rows = []
        for row in view.items if view.usable else ():
            host = self._host(row.locator, row.host)
            if host is None and len(pane_hosts.get((row.locator, row.pane_key), ())) == 1:
                host = next(iter(pane_hosts[row.locator, row.pane_key]))
            rows.append((row, host, self._wkey(row.locator, host)))
        rows.sort(key=lambda x: (x[2], x[0].pane_key, x[0].session_id or ""))
        named = defaultdict(set)
        for row, host, wid in rows:
            if host is not None and row.session_id is not None:
                named[wid, row.pane_key].add(row.session_id)

        def incarnation(wid: str, pane_key: str) -> str | None:
            key = self._terminal_key(wid, pane_key)
            return terms[key].incarnation_id if key in terms else None

        absorbed = self._promote(rows, named, incarnation)
        groups = defaultdict(list)
        bases = {}
        suppressed = set()
        for row, host, wid in rows:
            result = self._session_key(row, host, wid, incarnation(wid, row.pane_key), named[wid, row.pane_key])
            if result is None:
                suppressed |= {("room", wid, row.pane_key, row.kind), ("loc", row.locator, row.pane_key, row.kind)}
                continue
            key, basis = result
            groups[key].append((row, host, wid))
            bases[key] = basis
        for key, found in groups.items():
            self._seen(key, bases[key], found, at, terms, groups, view)
        self._merge(absorbed)
        for key, st in self.sessions.items():
            if key in groups or st.lifecycle is Lifecycle.ENDED:
                continue
            self._unseen(st, at, view, suppressed, key in demo_ends)
        self._supersede(groups, view)
        for st in self.sessions.values():
            st.process_exit = self._process_exit(st)
            st.open_place = self._open_place(st, obs)
            st.connection = self._connection(st, obs)
            st.worker = links.get(st.session_id)
            st.intent = decide_intent(st)
            self._present(st)

    def _promote(self, rows, named, incarnation) -> dict[str, str]:
        """Chooses which provisional record a newly named session continues; the others it proves equal are merged.

        The evidence is the same for one record or several: the pane, its process incarnation and a single name
        there. Records without it stay separate."""

        candidates: dict[tuple[str, str, str], dict[str, SessionState]] = defaultdict(dict)
        for row, host, wid in rows:
            for st in self._upgrades(row, host, wid, incarnation(wid, row.pane_key), named[wid, row.pane_key]):
                candidates[host, row.kind, row.session_id][st.session_id] = st
        absorbed = {}
        for canonical, found in candidates.items():
            keep = self._session_keys.get(canonical)
            if keep is None:
                keep = min(found.values(), key=lambda s: (s.first_seq, s.arrival, s.session_id)).session_id
                self._session_keys[canonical] = keep
            absorbed.update({key: keep for key in found if key != keep})
        return absorbed

    def _merge(self, absorbed: Mapping[str, str]) -> None:
        for old, keep in absorbed.items():
            if old not in self.sessions or keep not in self.sessions:
                continue
            gone, st = self.sessions[old], self.sessions[keep]
            st.merged_from = (*st.merged_from, *gone.merged_from, old)[-MAX_MERGED:]
            st.first_seen_at = min(st.first_seen_at, gone.first_seen_at)
            if st.station is None and gone.worktree_id == st.worktree_id:
                st.station = gone.station
            self._forget(old)
            self.aliases = {k: keep if v == old else v for k, v in self.aliases.items()}
            self.aliases[old] = keep

    def _unseen(self, st: SessionState, at: datetime, view: SourceView, suppressed: set, demo_end: bool) -> None:
        st.previous_activity, st.activity = st.activity, Activity.UNKNOWN
        if self.mode != "demo":
            self._index(st, [replace(p, observed_now=False) for p in st.places])
        st.reappeared = st.incarnation_changed = False
        st.scope_complete = view.covers(st.host)
        if demo_end:  # only a synthetic DEMO step states an end (observe refuses it elsewhere)
            st.lifecycle, st.end_evidence, st.ended_at = Lifecycle.ENDED, EndEvidence.DEMO_SYNTHETIC, at
            return
        if any({("room", p.worktree_id, p.pane_key, st.kind), ("loc", p.locator, p.pane_key, st.kind)} & suppressed
               for p in st.places):
            st.lifecycle, st.status = Lifecycle.UNKNOWN, ObservationStatus.UNATTRIBUTED_ROW
        elif st.scope_complete:
            st.lifecycle, st.status = Lifecycle.MISSING, ObservationStatus.ABSENT
            st.missing_since = st.missing_since or at
            st.misses += 1
        else:
            st.lifecycle = Lifecycle.UNKNOWN
            st.status = ObservationStatus.NOT_COVERED if view.usable else ObservationStatus.SOURCE_UNAVAILABLE

    def _seen(self, key: str, basis: IdentityBasis, rows: list[tuple[AgentRowObs, str | None, str]], at: datetime,
              terms: dict[tuple[str, str], TerminalObs], groups: Mapping,
              view: SourceView) -> None:
        rows = sorted(rows, key=lambda x: (-(x[0].updated_at or 0), x[2], x[0].pane_key,
                                           x[0].state, x[0].agent_type or ""))
        primary, host, wid = rows[0]
        st = self.sessions.get(key)
        places: list[Place] = []
        placed = set()
        for r, _, room in rows:
            place_key = (room, r.pane_key)
            if r.kind != "terminal" or place_key in placed:
                continue
            placed.add(place_key)
            term = terms.get(self._terminal_key(room, r.pane_key))
            tab = r.pane_key.split(":", 1)[0] or None
            previous_inc = next((p.incarnation_id for p in st.places
                                 if (p.worktree_id, p.pane_key) == place_key), None) if st else None
            places.append(Place(r.pane_key, tab, term.incarnation_id if term is not None else previous_inc, room,
                                locator=r.locator, generation=self.generation))
        provider, provider_basis, agent_type = self._provider([r for r, _, _ in rows], places)
        activity = ORCA_STATES.get(primary.state, Activity.UNKNOWN)
        if st is None:
            self._session_arrival[wid] += 1
            st = SessionState(key, basis, primary.kind, wid, provider, provider_basis, agent_type, at, at,
                              self._session_arrival[wid], first_seq=self.sequence)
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
            if st.worktree_id != wid:
                st.station = None  # A station belongs to one room.
        st.identity_basis, st.kind, st.worktree_id = basis, primary.kind, wid
        st.provider, st.provider_basis, st.agent_type = provider, provider_basis, agent_type
        st.host, st.orca_id = host, primary.session_id
        self._index(st, places)
        if primary.updated_at is None or (st.activity_updated_at is not None
                                         and primary.updated_at < st.activity_updated_at):
            st.activity = Activity.UNKNOWN
        else:
            st.activity = st.last_activity = activity
            st.activity_updated_at = primary.updated_at
        st.lifecycle, st.missing_since, st.last_seen_at = Lifecycle.ACTIVE, None, at
        st.status, st.scope_complete, st.misses = ObservationStatus.OBSERVED, view.covers(host), 0
        st.superseded, st.last_seq = False, self.sequence
        st.ended_at = st.end_evidence = None

    def _predecessor(self, wid: str, places: list[Place], groups: Mapping[str, list]) -> str | None:
        for place in places:
            others = [st for st in self._at(wid, place.locator, place.pane_key) if st.worktree_id == wid
                      and st.session_id not in groups and st.lifecycle is not Lifecycle.ENDED]
            if others:
                return max(others, key=lambda s: (s.last_seq, -s.arrival)).session_id
        return None

    def _supersede(self, groups: Mapping[str, list], view: SourceView) -> None:
        """Hands a pane's station to the conversation now observed there. Says nothing about the earlier one's end.

        The earlier record must not be open elsewhere: a named session needs a listing that covers its host; a
        provisional one has no identity outside this pane, so an untruncated listing is enough. Two sessions
        observed at the pane, or a row that could be the earlier record's, hand nothing over."""

        readable = view.usable and not view.truncated and not view.invalid_items
        for key in sorted(groups, key=lambda k: (self.sessions[k].worktree_id, self.sessions[k].arrival)):
            st = self.sessions[key]
            for place in st.places:
                if not place.observed_now:
                    continue
                here = self._at(place.worktree_id, place.locator, place.pane_key)
                if sum(o.session_id in groups and o.kind == st.kind for o in here) != 1:
                    continue
                for other in sorted(here, key=lambda o: -o.last_seq):
                    confirmed = other.identity_basis is IdentityBasis.ORCA_SESSION_ID
                    if (other.session_id in groups or other.kind != st.kind or other.lifecycle is Lifecycle.ENDED
                            or other.status is ObservationStatus.UNATTRIBUTED_ROW
                            or not (other.scope_complete if confirmed else readable)):
                        continue
                    if st.station is None and other.worktree_id == st.worktree_id:
                        st.station = other.station
                    other.station, other.superseded = None, True
            if st.station is None and not is_unresolved(st.worktree_id):
                self._stations += 1
                st.station = f"station-{self._stations}"

    def _present(self, st: SessionState) -> None:
        if st.lifecycle in (Lifecycle.ACTIVE, Lifecycle.ENDED):
            st.visibility, st.visibility_reason = Visibility.VISIBLE, None
        elif st.superseded:
            st.visibility, st.visibility_reason = Visibility.DORMANT, "superseded_at_place"
        else:
            st.visibility, st.visibility_reason = Visibility.AWAY, None

    def _process_exit(self, st: SessionState) -> ExitProof | None:
        """The weakest exit proof over the session's panes when every pane reports an exit for the incarnation the
        session was seen in (both IDs present and equal); ``None`` otherwise. A process fact, never a session end."""

        rank = (ExitProof.MALFORMED, ExitProof.UNVERIFIED, ExitProof.PROVEN)
        proofs = []
        for place in st.places:
            term = self.terminals.get(self._terminal_key(place.worktree_id, place.pane_key))
            if (term is None or term.listed is not True or term.exit_proof is None
                    or not place.incarnation_id or place.incarnation_id != term.incarnation_id):
                return None
            proofs.append(term.exit_proof)
        return min(proofs, key=rank.index) if proofs else None

    def _open_place(self, st: SessionState, obs: Observation) -> OpenPlace:
        if st.lifecycle is not Lifecycle.ACTIVE:
            return OpenPlace.UNVERIFIED
        if st.kind == "chat":
            return OpenPlace.CHAT_LISTED
        found = [self.terminals.get(self._terminal_key(p.worktree_id, p.pane_key)) for p in st.places if p.observed_now]
        if any(t is not None and t.listed is True and not t.orphaned for t in found):
            return OpenPlace.CONFIRMED
        if any(t is not None and t.listed is True for t in found):
            return OpenPlace.ORPHAN_PTY
        if found and obs.terminals.covers(st.host) and all(t is None or t.listed is False for t in found):
            return OpenPlace.NOT_LISTED
        return OpenPlace.UNVERIFIED

    def _connection(self, st: SessionState, obs: Observation) -> Connection:
        if obs.runtime.health == "disconnected":
            return Connection.DISCONNECTED
        if not obs.runtime.connected or st.lifecycle is not Lifecycle.ACTIVE:
            return Connection.UNKNOWN
        if st.kind == "chat":
            return Connection.CONNECTED
        places = [p for p in st.places if p.observed_now]
        terminals = [self.terminals.get(self._terminal_key(p.worktree_id, p.pane_key)) for p in places]
        # An orphaned PTY is not a pane the conversation is open in: it lends no connection either way.
        connections = [None if t is None or t.listed is not True or t.orphaned or t.liveness == "unverifiable"
                       else False if t.liveness == "exited" else t.connected for t in terminals]
        if any(c is True for c in connections):
            return Connection.CONNECTED
        if connections and all(c is False for c in connections):
            return Connection.DISCONNECTED
        return Connection.UNKNOWN

    def _associate(self, sessions: list[SessionState]) -> None:
        linked: dict[tuple[str, str], list[str]] = defaultdict(list)
        for s in sessions:
            if s.lifecycle is Lifecycle.ENDED:
                continue
            for p in s.places:
                key = self._terminal_key(p.worktree_id, p.pane_key)
                if key is not None and s.session_id not in linked[key]:
                    linked[key].append(s.session_id)
        orphans = set(self._recorded.values())
        for key, t in self.terminals.items():
            t.session_ids = tuple(linked.get(key, ()))
            t.association = None if not t.session_ids else "recorded_pane" if key in orphans else "pane"

    def _expire(self, at: datetime) -> None:
        for key in [k for k, s in self.sessions.items()
                    if s.lifecycle is Lifecycle.ENDED and s.ended_at and at - s.ended_at > self.ended_retention]:
            self._forget(key)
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
                                                                   t.arrival))
        tabs = sorted(self.tabs.values(), key=lambda t: (order.get(t.worktree_id, far), t.worktree_id, t.tab_id))
        self._associate(sessions)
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
