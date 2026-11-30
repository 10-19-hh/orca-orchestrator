"""``orca-orchestrator/topology@2``: one tracked :class:`~.model.Topology` as a JSON document.

Like ``snapshot@1`` this is a pure projection: no file, process, network or
clock access; the same topology gives the same document; JSON types only;
every field is chosen here by name.

Never exported: terminal handles (an input capability), PTY IDs, absolute
paths, Orca worktree locators (``<repoId>::<path>``; worktrees are identified
by Orca's path-free ``identity.key``, or a hash of the locator on hosts without
it), tab/pane/agent titles, terminal previews, conversation text, Git remotes,
owners and user names, and error messages or argv. ``not_included`` lists them.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any

from ..orca.adapter import PINNED_ORCA_VERSIONS
from .model import (
    TOPOLOGY_SCHEMA,
    Availability,
    IdentityBasis,
    Intent,
    Lifecycle,
    PaneNode,
    SessionState,
    Topology,
    Visibility,
    WorktreeLifecycle,
    is_unresolved,
)

# feature, source that answers it in this build (None: nothing does), evidence grade (audit), basis
CAPABILITIES: tuple[tuple[str, str | None, str, str], ...] = (
    ("repositories", "repositories", "VERIFIED", "repo list --json"),
    ("worktrees", "worktrees", "VERIFIED", "worktree list --json; identity.key leaves out the path"),
    ("worktree_git_crosscheck", "git", "VERIFIED", "git worktree list --porcelain: path and branch"),
    ("tabs_and_panes", "tabs", "VERIFIED", "terminal list --include-visual-layouts"),
    ("terminal_connection", "terminals", "VERIFIED", "terminals[].connected"),
    ("agent_sessions_terminal", "agent_sessions", "VERIFIED", "agent list: kind terminal, paneKey = tabId:leafId"),
    ("agent_sessions_chat", "agent_sessions", "DOCUMENTED_ONLY", "kind chat in the 1.4.264 contract; none observed"),
    ("provider", "agent_sessions", "PARTIALLY_VERIFIED", "agent claude and codex observed; other types documented"),
    ("work_activity", "agent_sessions", "PARTIALLY_VERIFIED",
     "working and done observed; blocked and waiting documented"),
    ("activity_detail", None, "NOT_AVAILABLE", "no thinking, coding or building field"),
    ("session_end", None, "NOT_AVAILABLE", "no real session-end evidence; PTY exit is separate"),
    ("identity_across_restart", None, "UNVERIFIED", "no restart or reconnection observed"),
    ("events", None, "NOT_AVAILABLE", "the CLI offers no event stream; this build polls once per call"),
    ("worker_session_link", None, "NOT_AVAILABLE", "no Orca field ties a Worker Dispatch to a pane"),
)

NOT_INCLUDED = (
    {"field": "titles", "why": "탭·패널·에이전트 제목은 자유 텍스트(경로·명령 포함 가능)이고 식별 근거가 아님"},
    {"field": "preview", "why": "터미널 출력 미리보기는 내보내지 않음"},
    {"field": "handle", "why": "터미널 핸들은 입력 전송에 쓰이는 값이라 내보내지 않음"},
    {"field": "pty_id", "why": "PTY ID에 경로가 들어 있음"},
    {"field": "paths", "why": "절대 경로와 경로가 들어 있는 Orca worktree locator는 연결에만 쓰고 내보내지 않음"},
    {"field": "last_assistant_message", "why": "대화 내용은 Topology의 범위가 아님"},
    {"field": "remote_identity", "why": "Git 원격 주소·소유자·사용자 이름·프로젝트 제공자 식별은 내보내지 않음"},
    {"field": "activity_detail", "why": "Thinking·Coding·Building을 구분하는 Orca 필드가 없음"},
    {"field": "station_and_pose", "why": "자리 배정·좌표·프레임·카메라는 화면 쪽 표현 상태 (Room Composer)"},
)

ROOM_STATE = {WorktreeLifecycle.ACTIVE: "open", WorktreeLifecycle.MISSING: "unobservable",
              WorktreeLifecycle.UNKNOWN: "unobservable", WorktreeLifecycle.REMOVED: "closing"}


def _iso(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _v(member) -> Any:
    return None if member is None else member.value


_ERROR_CATEGORIES = frozenset({
    "invalid_response", "timeout", "outcome_unknown", "cli_unavailable", "runtime_unavailable",
    "orca_error", "git_failed", "git_unavailable", "repos_unavailable", "unknown_worktree_ref",
    "invalid_git_path", "response_too_large", "runtime_changed", "capacity_exceeded",
})
_ERROR_CODES = frozenset({
    "runtime_unavailable", "shape:runtime", "shape:repos", "shape:worktrees", "shape:agents",
    "shape:terminals", "shape:visualLayouts", "shape:truncated", "shape:hostScope",
    "shape:hostIds", "shape:omittedHostIds",
})


def _error_values(category: str | None, code: str | None) -> dict:
    safe_code = (code if isinstance(code, str) and (code in _ERROR_CODES
                 or category == "git_failed" and re.fullmatch(r"exit:-?[0-9]{1,4}", code)) else None)
    safe_category = category if isinstance(category, str) and category in _ERROR_CATEGORIES else "orca_error"
    return {"category": safe_category if category is not None else None,
            "code": safe_code}


def _error(error) -> dict | None:
    return None if error is None else _error_values(error.category, error.code)


def _opaque(domain: str, value: str | None, demo: bool) -> str | None:
    if value is None or demo:
        return value
    digest = hashlib.sha256(f"{domain}\0{value}".encode("utf-8", errors="surrogatepass"))
    return f"{domain}:{digest.hexdigest()[:32]}"


def _part(domain: str, value: str | None, demo: bool) -> str | None:
    opaque = _opaque(domain, value, demo)
    return opaque if demo or opaque is None else opaque.replace(":", "-", 1)


def _pane_key(value: str, demo: bool) -> str:
    tab, sep, leaf = value.partition(":")
    if not sep:
        return _opaque("pane", value, demo)
    return f"{_part('tab', tab, demo)}:{_part('leaf', leaf, demo)}"


def _label(value: str | None, *, branch: bool = False) -> str | None:
    # Repo/worktree display labels and branch names are deliberately public.
    if not value or len(value) > 160 or not value.isprintable() or re.search(r"[\\:@=]", value):
        return None
    if "/" in value and (not branch or any(part in ("", ".", "..") for part in value.split("/"))):
        return None
    return value


def _choice(value: str | None, options: tuple[str, ...]) -> str | None:
    return value if value in options else None


def _pane(node: PaneNode | None, demo: bool) -> dict | None:
    if node is None:
        return None
    if node.pane_key is not None:
        return {"type": "pane", "pane_key": _pane_key(node.pane_key, demo), "active": node.active}
    return {"type": "split", "direction": _choice(node.direction, ("horizontal", "vertical")),
            "first": _pane(node.first, demo), "second": _pane(node.second, demo)}


def _placement(s: SessionState, rooms: set[str]) -> dict[str, Any]:
    if is_unresolved(s.worktree_id):
        return {"state": "unresolved", "reason": "host_unknown"}
    if s.worktree_id not in rooms:
        return {"state": "unlisted", "reason": "worktree_not_listed"}
    return {"state": "room", "reason": None}


def _session(s: SessionState, sequence: int, demo: bool, rooms: set[str]) -> dict[str, Any]:
    observed_now = s.lifecycle is Lifecycle.ACTIVE and s.last_seq == sequence
    return {
        "session_id": s.session_id,
        "identity": {"basis": s.identity_basis.value,
                     "confirmed": s.identity_basis is IdentityBasis.ORCA_SESSION_ID,
                     "canonical_ref": s.canonical_ref, "merged_from": list(s.merged_from)},
        "placement": _placement(s, rooms),
        "station_id": s.station,
        "kind": s.kind,
        "worktree_id": _worktree_id(s.worktree_id, demo),
        "provider": s.provider.value,
        "provider_basis": s.provider_basis.value,
        "agent_type": s.agent_type if demo else _choice(s.agent_type, ("codex", "claude")),
        "places": [{"pane_key": _pane_key(p.pane_key, demo), "tab_id": _part("tab", p.tab_id, demo),
                    "incarnation_id": _opaque("incarnation", p.incarnation_id, demo),
                    **({"worktree_id": _worktree_id(p.worktree_id, demo)} if p.worktree_id != s.worktree_id else {}),
                    **({"observed_now": False} if not p.observed_now else {})}
                   for p in s.places],
        "lifecycle": s.lifecycle.value,
        "missing_since": _iso(s.missing_since),
        "ended_at": _iso(s.ended_at),
        "end_evidence": _v(s.end_evidence),
        "process_exit": _v(s.process_exit),
        "activity": s.activity.value,
        "last_activity": s.last_activity.value,
        "activity_basis": "orca_agent_status",
        "activity_detail": None,
        "connection": s.connection.value,
        "open_place": s.open_place.value,
        "observation": {"status": s.status.value, "observed_now": observed_now,
                        "last_seen_at": _iso(s.last_seen_at), "scope_complete": s.scope_complete,
                        "consecutive_misses": s.misses},
        "freshness": {"first_seen_at": _iso(s.first_seen_at), "last_seen_at": _iso(s.last_seen_at),
                      "observed_now": observed_now},
        "arrival": s.arrival,
        "reappeared": s.reappeared,
        "incarnation_changed": s.incarnation_changed,
        "possible_predecessor": s.possible_predecessor,
        "worker": None if s.worker is None else {"dispatch_ref": s.worker.dispatch_ref, "phase": s.worker.phase,
                                                 "basis": s.worker.basis},
        "presentation": {"intent": s.intent.value, "new": observed_now and s.first_seq == sequence,
                         "visibility": s.visibility.value, "reason": s.visibility_reason, "stale": s.stale},
    }


def _summary(t: Topology) -> dict[str, int]:
    held = [s for s in t.sessions if s.lifecycle is not Lifecycle.ENDED]
    live = [s for s in held if s.visibility in (Visibility.VISIBLE, Visibility.AWAY)]
    count = lambda *intents: sum(1 for s in live if s.intent in intents)
    shown = lambda v: sum(1 for s in held if s.visibility is v)
    return {
        "rooms": sum(1 for w in t.worktrees if w.lifecycle is not WorktreeLifecycle.REMOVED),
        "sessions": len(live),
        "working": count(Intent.WORK, Intent.FINISHING),
        "attention": count(Intent.ATTENTION),
        "unobservable": count(Intent.UNOBSERVABLE),
        "ended": sum(1 for s in t.sessions if s.lifecycle is Lifecycle.ENDED),
        "away": shown(Visibility.AWAY),
        "dormant": shown(Visibility.DORMANT),
        "dismissed": shown(Visibility.DISMISSED),
        "unresolved": sum(1 for s in live if is_unresolved(s.worktree_id)),
    }


def _provenance(t: Topology) -> dict[str, Any]:
    base = {"generator": "orca_orchestrator.topology", "source": t.mode, "answered": list(t.provenance["answered"]),
            "contract_basis": "Orca CLI 1.4.264 replies and v1.4.264 contract sources",
            "synthetic": t.mode == "demo", "sends_commands": False}
    if t.mode == "demo":
        base["note"] = ("합성 DEMO 장면. 응답 형태는 Orca 1.4.264를 따르지만 값과 전이는 만든 것이며 "
                        "실제 세션 관측의 증거가 아님")
    return base


def _worktree_id(value: str, demo: bool) -> str | None:
    if is_unresolved(value):
        return None  # the host is not known: the row belongs to no room
    # A worktree identity key is explicitly public in v1, but only in its path-free shape.
    if demo or re.fullmatch(r"(?:wt2:local:[a-zA-Z0-9_-]+|loc:[0-9a-f]{16,32})", value):
        return value
    return _opaque("worktree", value, False)



def _host_id(value: str | None, demo: bool) -> str | None:
    return value if value == "local" else _opaque("host", value, demo)


def _source_document(view, demo: bool) -> dict:
    document = {"availability": view.availability.value, "complete": view.complete, "scope": view.scope,
                "error": _error(view.error),
                "truncated": view.truncated, "omitted_hosts": view.omitted_hosts,
                "invalid_items": view.invalid_items}
    if view.covered_host_ids or view.omitted_host_ids:
        document["host_scope"] = {
            "reported": sorted(_host_id(h, demo) for h in view.covered_host_ids),
            "complete": sorted(_host_id(h, demo) for h in view.covered_host_ids if view.covers(h)),
            "omitted": sorted(_host_id(h, demo) for h in view.omitted_host_ids),
        }
    return document


def topology_document(t: Topology) -> dict[str, Any]:
    rt = t.runtime
    demo = t.mode == "demo"
    version = rt.app_version if rt.app_version and re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", rt.app_version) else None
    room_ids = {w.worktree_id for w in t.worktrees}
    capabilities = []
    for feature, source, grade, basis in CAPABILITIES:
        if feature == "worker_session_link":
            availability = t.worker_links.value
        elif source is None:
            availability = Availability.NOT_IMPLEMENTED.value
        else:
            availability = t.sources[source].availability.value
        capabilities.append({"feature": feature, "evidence": grade, "availability": availability, "basis": basis})
    return {
        "schema": TOPOLOGY_SCHEMA,
        "mode": t.mode,
        "demo": t.demo if demo else None,
        "observed_at": _iso(t.observed_at),
        "sequence": t.sequence,
        "runtime": {"health": rt.health, "connected": rt.connected, "app_version": version,
                    "version_verified": rt.app_version in PINNED_ORCA_VERSIONS, "generation": t.generation,
                    "error": _error(rt.error)},
        "capabilities": capabilities,
        "sources": {name: _source_document(v, demo) for name, v in t.sources.items()},
        "summary": _summary(t),
        "repositories": [{"repo_id": _opaque("repo", r.repo_id, demo), "display_name": _label(r.display_name),
                          "kind": _choice(r.kind, ("git", "folder", "folder-workspace")), "listed": r.listed,
                          "first_seen_at": _iso(r.first_seen_at), "last_seen_at": _iso(r.last_seen_at)}
                         for r in t.repositories],
        "worktrees": [{"worktree_id": _worktree_id(w.worktree_id, demo), "identity_basis": w.identity_basis,
                       "repo_id": _opaque("repo", w.repo_id, demo),
                       "display_name": _label(w.display_name), "branch": _label(w.branch, branch=True), "is_main": w.is_main,
                       "archived": w.archived, "host": _host_id(w.host, demo), "lifecycle": w.lifecycle.value,
                       "missing_since": _iso(w.missing_since), "arrival": w.arrival,
                       "first_seen_at": _iso(w.first_seen_at), "last_seen_at": _iso(w.last_seen_at),
                       "git": {"listed": w.git_listed, "prunable": w.git_prunable,
                               "branch_matches": w.git_branch_matches},
                       "room": {"state": ROOM_STATE[w.lifecycle]}}
                      for w in t.worktrees],
        "tabs": [{"tab_id": _part("tab", tab.tab_id, demo), "worktree_id": _worktree_id(tab.worktree_id, demo),
                  "group_id": _opaque("group", tab.group_id, demo),
                  "active": tab.active, "listed": tab.listed, "panes": _pane(tab.panes, demo)}
                 for tab in t.tabs],
        "terminals": [{"pane_key": f"{_part('tab', term.tab_id, demo)}:{_part('leaf', term.leaf_id, demo)}",
                       "tab_id": _part("tab", term.tab_id, demo), "leaf_id": _part("leaf", term.leaf_id, demo),
                       "worktree_id": _worktree_id(term.worktree_id, demo), "listed": term.listed, "connected": term.connected,
                       "orphaned": term.orphaned, "incarnation_id": _opaque("incarnation", term.incarnation_id, demo),
                       "incarnation_changed": term.incarnation_changed, "agent_identity": term.agent_identity if demo else _choice(term.agent_identity, ("codex", "claude")),
                       "exit_reported": term.exit_cause is not None, "exit_cause": term.exit_cause,
                       "exit_proof": _v(term.exit_proof), "process_state": term.process_state,
                       "liveness": _choice(term.liveness, ("live", "exited", "unverifiable")), "role": "agent_session" if term.session_ids else "terminal_device",
                       "session_ids": list(term.session_ids), "association": term.association,
                       "first_seen_at": _iso(term.first_seen_at), "last_seen_at": _iso(term.last_seen_at)}
                      for term in t.terminals],
        "agent_sessions": [_session(s, t.sequence, demo, room_ids) for s in t.sessions],
        "capacity": t.capacity,
        "diagnostics": [{**d, **_error_values(d["category"], d["code"])} for d in t.diagnostics],
        "provenance": _provenance(t),
        "not_included": [dict(item) for item in NOT_INCLUDED],
    }
