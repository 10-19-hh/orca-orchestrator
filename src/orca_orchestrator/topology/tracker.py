"""Reconciles read-only observations of worktrees, terminal processes and agent sessions."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections import Counter, defaultdict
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
    process_evidence,
)
from .parse import locator_hash
from .policy import PresentationPolicy, StoreLimits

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
                 ended_retention: timedelta = ENDED_RETENTION, *, policy: PresentationPolicy | None = None,
                 limits: StoreLimits | None = None) -> None:
        if mode not in ("live", "recorded", "demo"):
            raise ValueError(mode)
        self.mode, self.demo = mode, demo
        self.ended_retention = ended_retention
        self.policy, self.limits = policy or PresentationPolicy(), limits or StoreLimits()
        self.sequence = 0
        self._last_obs: Observation | None = None
        self._elapsed = timedelta(0)  # logical time: backward clock steps add nothing
        self.evicted: Counter[str] = Counter()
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
        self._repo_arrival = 0
        self._not_admitted: Counter[str] = Counter()
        self._session_arrival: dict[str, int] = defaultdict(int)
        self._worktree_arrival = 0

    # --- public ---------------------------------------------------------------------------

    def observe(self, obs: Observation, worker_links: Mapping[str, WorkerLink] | None = None, *,
                demo_ends: frozenset[str] | set[str] | None = None) -> Topology:
        """``demo_ends``: session IDs a synthetic DEMO step declares ended. Refused outside DEMO mode."""

        if demo_ends and self.mode != "demo":
            raise ValueError("synthetic session ends are DEMO-only")
        if self._is_late(obs):
            return self._copy(self._latest)
        self._last_obs = obs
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
        if self._latest is not None:
            self._elapsed += max(at - self._latest.observed_at, timedelta(0))
        self._not_admitted = Counter()
        if obs.runtime.connected and obs.runtime.runtime_id is not None:
            self.generation += self._runtime_id not in (None, obs.runtime.runtime_id)
            self._runtime_id = obs.runtime.runtime_id
        diagnostics: list[dict] = []
        self._repos(obs, at)
        self._worktrees(obs, at)
        current_terms = self._terminals(obs, at)
        self._tabs(obs)
        self._sessions(obs, at, current_terms, worker_links or {}, frozenset(demo_ends or ()))
        self._expire()
        if sum(self._not_admitted.values()):
            diagnostics.append({"source": "capacity", "availability": Availability.PARTIAL.value,
                                "category": "capacity_exceeded", "code": None,
                                "invalid_items": sum(self._not_admitted.values()), "truncated": True,
                                "omitted_hosts": 0})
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
        return self._copy(self._latest)

    def _is_late(self, obs: Observation) -> bool:
        """Whether an observation is a repeat of, or older than, what is already known.

        Request order decides when both have one, so two polls in one second are both taken and a clock step never
        hides one. Without it only ``at`` is left: an older time may be a late reply or a clock step, which cannot
        be told apart, and is not taken."""

        last = self._last_obs
        if last is None:
            return False
        if obs.order is not None and last.order is not None:
            return obs.order <= last.order
        return obs.at < last.at or obs.at == last.at and replace(obs, order=None) == replace(last, order=None)

    def dismiss(self, session_id: str) -> bool:
        """Clears a session that is not observed now from the display until it is observed again.

        Display only: its record, lifecycle and end evidence are unchanged."""

        st = self.sessions.get(session_id)
        if st is None or st.lifecycle in (Lifecycle.ACTIVE, Lifecycle.ENDED):
            return False
        st.dismissed = True
        self._present(st)
        return True

    @staticmethod
    def _copy(t: Topology) -> Topology:
        """Independent records for the caller. Their nested values (places, panes, evidence) are immutable or are
        replaced, never changed in place, so a shallow copy per record is enough."""

        each = lambda records: tuple(copy.copy(r) for r in records)  # noqa: E731
        return replace(t, demo=copy.deepcopy(t.demo), repositories=each(t.repositories), worktrees=each(t.worktrees),
                       tabs=each(t.tabs), terminals=each(t.terminals), sessions=each(t.sessions),
                       diagnostics=tuple(dict(d) for d in t.diagnostics), capacity=copy.deepcopy(t.capacity))

    # --- bounds ---------------------------------------------------------------------------

    def _room_for(self, kind: str, store: dict, wanted: list, limit: int, evictable: list) -> set:
        """The new keys of ``wanted`` that may enter ``store``; evicts from ``evictable`` (in order) to fit them."""

        new = [k for k in wanted if k not in store]
        for key in evictable:
            if len(store) + len(new) <= limit:
                break
            del store[key]
            self.evicted[kind] += 1
        fit = max(0, limit - len(store))
        self._not_admitted[kind] += len(new) - min(len(new), fit)
        return set(new[:fit])

    def _in_use(self, room: str, pane_key: str) -> bool:
        return any(self.sessions[k].visibility in (Visibility.VISIBLE, Visibility.AWAY)
                   for k in self._by_place.get(("room", room, pane_key), ()))

    def _drop_missing(self, kind: str, store: dict, in_use) -> None:
        """Forgets records that enough complete listings in a row did not have."""

        for key in [k for k, st in store.items() if st.misses >= self.limits.misses and not in_use(k)]:
            del store[key]
            self.evicted[kind] += 1

    def _capacity(self) -> dict:
        def part(name: str, store: Mapping, limit: int) -> dict:
            return {"limit": limit, "retained": len(store), "not_admitted": self._not_admitted[name],
                    "evicted": self.evicted[name]}

        lim = self.limits
        return {"state": "exceeded" if sum(self._not_admitted.values()) else "ok", "dormant_limit": lim.dormant,
                "sessions": part("sessions", self.sessions, lim.sessions),
                "terminals": part("terminals", self.terminals, lim.terminals),
                "tabs": part("tabs", self.tabs, lim.tabs),
                "worktrees": part("worktrees", self.worktrees, lim.worktrees),
                "repositories": part("repositories", self.repos, lim.repositories),
                "aliases": part("aliases", self.aliases, lim.aliases)}

    # --- sources --------------------------------------------------------------------------

    @staticmethod
    def _source_views(obs: Observation) -> dict[str, SourceView]:
        return {"repositories": obs.repos, "worktrees": obs.worktrees, "terminals": obs.terminals,
                "tabs": obs.tabs, "agent_sessions": obs.agents, "git": obs.git}

    def _repos(self, obs: Observation, at: datetime) -> None:
        view = obs.repos
        seen: set[str] = set()
        if view.usable:
            listed = {r.repo_id for r in view.items}
            used = {w.repo_id for w in self.worktrees.values()}
            fit = self._room_for("repositories", self.repos, list(dict.fromkeys(r.repo_id for r in view.items)),
                                 self.limits.repositories,
                                 sorted((k for k in self.repos if k not in listed), key=lambda k: (k in used,
                                                                                                 self.repos[k].last_seq)))
            for r in view.items:
                st = self.repos.get(r.repo_id)
                if st is None:
                    if r.repo_id not in fit:
                        continue
                    self._repo_arrival += 1
                    st = self.repos[r.repo_id] = RepoState(r.repo_id, r.display_name, r.kind, at, at,
                                                           arrival=self._repo_arrival)
                seen.add(r.repo_id)
                st.display_name, st.kind, st.path, st.last_seen_at, st.listed = r.display_name, r.kind, r.path, at, True
                st.misses, st.last_seq = 0, self.sequence
        for rid, st in self.repos.items():
            if rid not in seen:
                st.listed = False if view.complete else None
                st.misses += view.complete

    def _worktrees(self, obs: Observation, at: datetime) -> None:
        view = obs.worktrees
        seen: set[str] = set()
        self._current_hosts = defaultdict(set)
        self._worktree_scope = view
        if view.usable:
            rows = [(w.key if w.host in (None, "local") or w.key.startswith(f"wt2:{w.host}:")
                     else _key("worktree", w.host, w.key), w)
                    for w in sorted(view.items, key=lambda w: (w.key, w.host or "", w.locator))]
            listed = {key for key, _ in rows}
            busy = {s.worktree_id for s in self.sessions.values()
                    if s.visibility in (Visibility.VISIBLE, Visibility.AWAY)}
            fit = self._room_for("worktrees", self.worktrees, list(dict.fromkeys(key for key, _ in rows)),
                                 self.limits.worktrees,
                                 sorted((k for k in self.worktrees if k not in listed and k not in busy),
                                        key=lambda k: self.worktrees[k].last_seq))
            for key, w in rows:
                host = w.host
                self._current_hosts[w.locator].add(host)
                seen.add(key)
                st = self.worktrees.get(key)
                if st is None:
                    if key not in fit:
                        continue
                    self._worktree_arrival += 1
                    st = WorktreeState(key, w.identity_basis, w.repo_id, w.display_name, w.branch, w.is_main,
                                       w.archived, w.host, at, at, self._worktree_arrival)
                    self.worktrees[key] = st
                st.identity_basis, st.repo_id, st.display_name, st.branch = (
                    w.identity_basis, w.repo_id, w.display_name, w.branch)
                st.is_main, st.archived, st.host = w.is_main, w.archived, w.host
                st.locator, st.path, st.last_seen_at = w.locator, w.path, at
                st.lifecycle, st.missing_since = WorktreeLifecycle.ACTIVE, None
                st.misses, st.last_seq, st.seen_after = 0, self.sequence, self._elapsed
        self.locators = {(st.host, st.locator): key
                         for key, st in sorted(self.worktrees.items(), key=lambda x: x[1].last_seq)}
        for key, st in self.worktrees.items():
            if key in seen:
                continue
            st.misses += view.covers(st.host)
            if st.lifecycle is WorktreeLifecycle.REMOVED:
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

        admitted = self._room_for(
            "terminals", self.terminals, [k for k, t in current.items() if t is not None], self.limits.terminals,
            sorted((k for k in self.terminals if k not in current),
                   key=lambda k: (self._in_use(*k), self.terminals[k].last_seq)))
        for key, t in current.items():
            if t is None:
                continue
            st = self.terminals.get(key)
            if st is None and key not in admitted:
                continue
            changed = bool(st and st.incarnation_id and t.incarnation_id and st.incarnation_id != t.incarnation_id)
            if st is None:
                self._terminal_arrival += 1
                st = TerminalState(t.pane_key, t.tab_id, t.leaf_id, key[0], None,
                                   t.orphaned, t.incarnation_id, t.agent_identity, t.exit_cause, t.exit_proof,
                                   t.liveness, at, at, arrival=self._terminal_arrival)
                self.terminals[key] = st
            st.process_state, st.connected = process_evidence(t)
            st.orphaned, st.agent_identity = t.orphaned, t.agent_identity
            st.exit_cause, st.exit_proof = t.exit_cause, t.exit_proof
            st.liveness, st.last_seen_at, st.listed = t.liveness, at, True
            st.incarnation_changed = changed
            st.incarnation_id = t.incarnation_id
            st.recorded_pane = t.recorded_pane
            st.misses, st.last_seq = 0, self.sequence
        observed = {key: t for key, t in current.items() if t is not None}
        for key, st in self.terminals.items():
            if key not in observed:
                room = self.worktrees.get(key[0])
                st.listed = False if key not in current and room and view.covers(room.host) else None
                st.misses += st.listed is False
                st.connected = None
                st.exit_cause = st.exit_proof = st.liveness = None
                st.process_state = "unknown"
                st.incarnation_changed = False
        self._drop_missing("terminals", self.terminals, lambda k: self._in_use(*k))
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

    def _pane_obs(self, terms: Mapping[tuple[str, str], TerminalObs], room: str, pane_key: str) -> TerminalObs | None:
        """The observed row joined to a pane, whether or not its record fitted in the store."""

        key = (room, pane_key)
        return terms.get(key) or terms.get(self._recorded.get(key))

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
            rows = {}
            for tab in view.items:
                hosts = named.get((tab.locator, tab.tab_id), ())
                wid = self._wkey(tab.locator, self._host(tab.locator, next(iter(hosts)) if len(hosts) == 1 else None))
                rows[wid, tab.tab_id] = tab
            fit = self._room_for("tabs", self.tabs, list(rows), self.limits.tabs,
                                 sorted((k for k in self.tabs if k not in rows), key=lambda k: self.tabs[k].last_seq))
            for key, tab in rows.items():
                if key in self.tabs or key in fit:
                    seen.add(key)
                    self.tabs[key] = TabState(tab.tab_id, key[0], tab.group_id, tab.active, tab.panes, True,
                                              last_seq=self.sequence)
        for key, st in self.tabs.items():
            if key not in seen:
                room = self.worktrees.get(key[0])
                st.listed = False if room and view.covers(room.host) else None
                st.misses += st.listed is False
        self._drop_missing("tabs", self.tabs, lambda k: False)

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
                    key = _key("session", self.mode, self._recording_runtime, *canonical)
                self._session_keys[canonical] = key
            return key, IdentityBasis.ORCA_SESSION_ID

        occupants = self._occupants(row, host, wid)
        if named_ids_at_place or (row.session_id is not None
                              and any(st.orca_id == row.session_id and st.host is not None for st in occupants)):
            return None  # Ambiguous row cannot update a confirmed resident or create a second one.
        now = [st for st in occupants if any(p.pane_key == row.pane_key and p.generation == self.generation
                                             for p in st.places)]
        if not inc and now:
            # The row cannot name its process. It is the same record only when that record never had one either,
            # is as unnamed as the row, and is the last thing seen at this pane.
            latest = max(st.last_seq for st in now)
            same = [st for st in now if st.identity_basis is not IdentityBasis.ORCA_SESSION_ID
                    and st.orca_id == row.session_id and st.last_seq == latest
                    and any(p.pane_key == row.pane_key and p.incarnation_id is None
                            and p.generation == self.generation for p in st.places)]
            if len(same) == 1 and sum(st.last_seq == latest for st in now) == 1:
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
            return (_key("unscoped", self.mode, self._recording_runtime, row.kind, wid, row.pane_key, row.session_id, inc),
                    IdentityBasis.HOST_UNKNOWN)
        basis = IdentityBasis.PANE_INCARNATION if inc else IdentityBasis.PANE_ONLY
        scope = _key(self.mode, self._recording_runtime, wid)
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
            term = self._pane_obs(terms, wid, pane_key)
            return term.incarnation_id if term is not None else None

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
        self._admit(groups)
        for key, found in groups.items():
            self._seen(key, bases[key], found, at, terms, groups, view)
        self._merge(absorbed)
        for key, st in self.sessions.items():
            if key in groups or st.lifecycle is Lifecycle.ENDED:
                continue
            self._unseen(st, at, view, suppressed, key in demo_ends)
        self._supersede(groups, view)
        for st in self.sessions.values():
            st.worker = links.get(st.session_id)
            if st.lifecycle is not Lifecycle.ACTIVE and st.visibility in (Visibility.DORMANT, Visibility.DISMISSED):
                self._present(st)  # off the floor already: nothing about its panes is shown
                st.process_exit, st.intent = None, decide_intent(st)
                continue
            st.process_exit = self._process_exit(st)
            st.open_place = self._open_place(st, obs)
            st.connection = self._connection(st, obs)
            st.intent = decide_intent(st)
            self._present(st)
        asleep = [k for k, s in self.sessions.items() if s.visibility in (Visibility.DORMANT, Visibility.DISMISSED)]
        for key in self._eviction_order(asleep)[:max(0, len(asleep) - self.limits.dormant)]:
            self._evict(key)

    def _eviction_order(self, keys) -> list[str]:
        """Dismissed, then dormant, then declared ends, then away; the longest unobserved first."""

        rank = {Visibility.DISMISSED: 0, Visibility.DORMANT: 1, Visibility.VISIBLE: 2, Visibility.AWAY: 3}
        return sorted(keys, key=lambda k: (rank[self.sessions[k].visibility], self.sessions[k].last_seq,
                                           self.sessions[k].first_seq, k))

    def _evict(self, key: str) -> None:
        self._forget(key)
        self.evicted["sessions"] += 1

    def _admit(self, groups: dict[str, list]) -> None:
        """Keeps the store within its limit. Whatever is observed now stays; what does not fit is counted."""

        new = [k for k in groups if k not in self.sessions]
        if len(self.sessions) + len(new) <= self.limits.sessions:
            return
        for key in self._eviction_order(k for k in self.sessions if k not in groups):
            if len(self.sessions) + len(new) <= self.limits.sessions:
                break
            self._evict(key)
        fit = max(0, self.limits.sessions - len(self.sessions))
        self._not_admitted["sessions"] += len(new) - min(len(new), fit)
        refused = set(new[fit:])
        for key in refused:
            del groups[key]
        if refused:
            self._session_keys = {c: k for c, k in self._session_keys.items() if k not in refused}

    def _promote(self, rows, named, incarnation) -> dict[str, str]:
        """Chooses which provisional record a newly named session continues; the others it proves equal are merged.

        The evidence is the same for one record or several: the pane, its process incarnation and a single name
        there. Records without it stay separate."""

        candidates: dict[tuple[str, str, str], dict[str, SessionState]] = defaultdict(dict)
        for row, host, wid in rows:
            for st in self._upgrades(row, host, wid, incarnation(wid, row.pane_key), named[wid, row.pane_key]):
                candidates[host, row.kind, row.session_id][st.session_id] = st
        claims = Counter(key for found in candidates.values() for key in found)
        absorbed = {}
        for canonical, found in candidates.items():
            found = {key: st for key, st in found.items() if claims[key] == 1}
            if not found:
                continue  # Two sessions (on two hosts, say) could each be this record: it continues neither.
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
        for old in list(self.aliases)[:max(0, len(self.aliases) - self.limits.aliases)]:
            del self.aliases[old]
            self.evicted["aliases"] += 1

    def _unseen(self, st: SessionState, at: datetime, view: SourceView, suppressed: set, demo_end: bool) -> None:
        st.previous_activity, st.activity = st.activity, Activity.UNKNOWN
        if self.mode != "demo" and any(p.observed_now for p in st.places):
            st.places = [replace(p, observed_now=False) for p in st.places]
        st.reappeared = st.incarnation_changed = False
        st.scope_complete = view.covers(st.host)
        if demo_end:  # only a synthetic DEMO step states an end (observe refuses it elsewhere)
            st.lifecycle, st.end_evidence, st.ended_at = Lifecycle.ENDED, EndEvidence.DEMO_SYNTHETIC, at
            st.ended_after = self._elapsed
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
            st.unproven += view.usable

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
            term = self._pane_obs(terms, room, r.pane_key)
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
        st.canonical_ref = (_key("canonical", self.mode, self._recording_runtime, host, primary.kind, primary.session_id)
                            if basis is IdentityBasis.ORCA_SESSION_ID else None)
        self._index(st, places[:self.limits.places])
        if primary.updated_at is None or (st.activity_updated_at is not None
                                         and primary.updated_at < st.activity_updated_at):
            st.activity = Activity.UNKNOWN
        else:
            st.activity = st.last_activity = activity
            st.activity_updated_at = primary.updated_at
        st.lifecycle, st.missing_since, st.last_seen_at = Lifecycle.ACTIVE, None, at
        st.status, st.scope_complete, st.misses = ObservationStatus.OBSERVED, view.covers(host), 0
        st.superseded, st.dismissed, st.last_seq = False, False, self.sequence
        st.seen_after, st.unproven, st.ended_after = self._elapsed, 0, None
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
        """Display policy (``policy.PresentationPolicy``). Nothing here is evidence that a session ended."""

        away, policy = self._elapsed - st.seen_after, self.policy
        unseen = st.lifecycle not in (Lifecycle.ACTIVE, Lifecycle.ENDED)
        st.stale = unseen and away >= policy.stale_after
        if not unseen:
            st.visibility, st.visibility_reason = Visibility.VISIBLE, None
        elif st.dismissed:
            st.visibility, st.visibility_reason = Visibility.DISMISSED, "user"
        elif st.superseded:
            st.visibility, st.visibility_reason = Visibility.DORMANT, "superseded_at_place"
        elif st.misses >= policy.dormant_misses and away >= policy.dormant_after:
            st.visibility, st.visibility_reason = Visibility.DORMANT, "missing_in_complete_listings"
        elif st.stale and st.unproven >= policy.stale_listings:
            st.visibility, st.visibility_reason = Visibility.DORMANT, "stale_unproven"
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
                    or term.process_state == "conflicting"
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
        if (found and not self._not_admitted["terminals"] and obs.terminals.covers(st.host)
                and all(t is None or t.listed is False for t in found)):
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
        connections = [None if t is None or t.listed is not True or t.orphaned else t.connected for t in terminals]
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

    def _expire(self) -> None:
        for key in [k for k, s in self.sessions.items() if s.lifecycle is Lifecycle.ENDED
                    and s.ended_after is not None and self._elapsed - s.ended_after > self.ended_retention]:
            self._forget(key)
        used = {s.worktree_id for s in self.sessions.values()}
        for key in [k for k, w in self.worktrees.items()
                    if w.lifecycle in (WorktreeLifecycle.MISSING, WorktreeLifecycle.REMOVED) and k not in used
                    and w.misses >= self.limits.misses and self._elapsed - w.seen_after > self.ended_retention]:
            del self.worktrees[key]
            self.evicted["worktrees"] += 1
        repos = {w.repo_id for w in self.worktrees.values()}
        self._drop_missing("repositories", self.repos, lambda k: k in repos)
        for wid in [w for w in self._session_arrival if w not in self.worktrees and w not in used]:
            del self._session_arrival[wid]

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
        snap = copy.copy
        asked = [name for name, view in self._source_views(obs).items()
                 if view.availability not in (Availability.UNKNOWN, Availability.NOT_CONFIGURED)]
        return Topology(
            mode=self.mode, demo=copy.deepcopy(self.demo), observed_at=obs.at, sequence=self.sequence, runtime=obs.runtime,
            sources=self._source_views(obs),
            repositories=tuple(snap(r) for r in sorted(self.repos.values(), key=lambda r: (r.arrival, r.repo_id))),
            worktrees=tuple(snap(w) for w in sorted(self.worktrees.values(), key=lambda w: w.arrival)),
            tabs=tuple(snap(t) for t in tabs),
            terminals=tuple(snap(t) for t in terminals),
            sessions=tuple(snap(s) for s in sessions),
            worker_links=Availability.AVAILABLE if worker_links is not None else Availability.NOT_IMPLEMENTED,
            diagnostics=tuple(diagnostics),
            provenance={"answered": asked},
            capacity=self._capacity(),
            generation=self.generation,
            namespace=(_key("runtime", self.mode, self._recording_runtime)
                       if self._recording_runtime is not None else None),
        )
