"""Public projection. This module never reads files, starts processes, or writes state."""

from __future__ import annotations

import hashlib
import heapq
import json
import re
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone

from ..tasks.contract import Task, validate
from ..tasks.handoff import EXECUTOR_LOCAL, ResumeView
from ..tasks.progress import CheckState, StaleReason, TaskProgress, TaskState
from ..tasks.review import BlockKind, Review
from ..tasks.source import BoardState, TaskBoard
from ..tasks.worker_runs import EXECUTOR_WORKER

GRAPH_SCHEMA = "orca-orchestrator/orchestrator-graph@1"
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_SENSITIVE = re.compile(r"secret|credential|password|token|^sk-|^gh[pousr]_|^github_pat_|^akia|^eyJ", re.I)
_PRIVATE_SEGMENTS = frozenset({"home", "users", "private", "id_rsa", "id_ed25519"})
_BASIS_PLAN = "task_plan"
_BASIS_PROGRESS = "core_progress"
_BASIS_REVIEW = "core_review"
_BASIS_HANDOFF = "handoff_record"


def _fingerprint(*parts) -> str:
    raw = json.dumps(parts, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _name(value: str) -> str | None:
    return value if _TOKEN.fullmatch(value) and not _SENSITIVE.search(value) else None


def _path(value: str, include: bool) -> str | None:
    if not include or len(value) > 240:
        return None
    segments = value.split("/")
    if any(_name(p) is None or p.casefold() in _PRIVATE_SEGMENTS or p.lower().endswith((".pem", ".key"))
           for p in segments):
        return None
    return value


def _digest(value: str | None, lengths: tuple[int, ...]) -> str | None:
    return value if value and len(value) in lengths and re.fullmatch(r"[0-9a-f]+", value) else None


def _topological_order(dependencies: dict[str, tuple[str, ...]]) -> list[str]:
    children = defaultdict(list)
    remaining = {task: len(parents) for task, parents in dependencies.items()}
    for task, parents in dependencies.items():
        for parent in parents:
            children[parent].append(task)
    ready = [task for task, count in remaining.items() if count == 0]
    heapq.heapify(ready)
    order = []
    while ready:
        task = heapq.heappop(ready)
        order.append(task)
        for child in children[task]:
            remaining[child] -= 1
            if remaining[child] == 0:
                heapq.heappush(ready, child)
    return order


def blocking_dependencies(document: dict, task_node_id: str) -> list[dict]:
    """Return the reachable subgraph of actual waits, without expanding all paths."""
    outgoing = defaultdict(list)
    for edge in document["edges"]:
        if edge["kind"] == "depends_on" and edge["waiting_reason"] is not None:
            outgoing[edge["from"]].append(edge)
    queue, seen, edges = deque([task_node_id]), {task_node_id}, []
    while queue:
        for edge in outgoing[queue.popleft()]:
            edges.append(edge)
            if edge["to"] not in seen:
                seen.add(edge["to"])
                queue.append(edge["to"])
    return edges


class _Projection:
    def __init__(self, scope: str, include_paths: bool) -> None:
        self.scope = scope
        self.include_paths = include_paths
        self.nodes: dict[str, dict] = {}
        self.edges: dict[tuple[str, str, str], dict] = {}
        self.findings: list[dict] = []
        self.diagnostics: set[str] = set()

    def entity(self, kind: str, *keys: str) -> str:
        return f"{kind}:{_fingerprint(self.scope, kind, *keys)[:32]}"

    def node(self, kind: str, keys: tuple[str, ...], basis: str, label: str | None = None, **fields) -> str:
        key = self.entity(kind, *keys)
        self.nodes[key] = {"id": key, "kind": kind, "label": label or key, "basis": basis, **fields}
        return key

    def edge(self, kind: str, src: str, dst: str, basis: str, **fields) -> None:
        if src not in self.nodes or dst not in self.nodes:
            self.diagnostics.add("invalid_graph_reference")
            return
        self.edges[kind, src, dst] = {"kind": kind, "from": src, "to": dst, "basis": basis, **fields}

    def finding(self, kind: str, task: str, basis: str, **fields) -> None:
        self.findings.append({"kind": kind, "task": task, "basis": basis, **fields})

    def paths(self, task: Task) -> None:
        tid = self.entity("task", task.task_id)
        for relation, values in (("declares_path", task.paths), ("declares_protected_path", task.protected_paths)):
            for value in values:
                value = value.rstrip("/")
                public = _path(value, self.include_paths)
                path = self.node("declared_path", (value,), _BASIS_PLAN, public, path=public)
                self.edge(relation, tid, path, _BASIS_PLAN)

    def checks(self, tp: TaskProgress, source_known: bool) -> None:
        task = tp.task.task_id
        tid = self.entity("task", task)
        for cp in tp.checks:
            check_id = cp.check.check_id
            reason = cp.stale_reason
            check = self.node("verification", (task, check_id), _BASIS_PROGRESS, _name(check_id),
                              check_id=_name(check_id), state=cp.state.value,
                              stale_reason=reason.value if reason else None)
            self.edge("verifies", check, tid, _BASIS_PLAN)
            if cp.result is None:
                continue
            result = cp.result
            if reason in (StaleReason.CHANGED, StaleReason.CODE_CHANGED):
                applicability = "stale"
            elif cp.state is CheckState.STALE or not source_known:
                applicability = "unknown"
            else:
                applicability = "current"
            evidence = self.node("evidence", (task, check_id), _BASIS_PROGRESS, identity="current_slot",
                                 outcome=result.outcome.value, applicability=applicability,
                                 exit_code=result.exit_code,
                                 check_digest=_digest(result.check_digest, (16,)),
                                 source_digest=_digest(result.source_digest, (16,)))
            self.edge("records_result", check, evidence, _BASIS_PROGRESS)
            if reason in (StaleReason.CHANGED, StaleReason.CODE_CHANGED):
                category = "CHECK_DIGEST_STALE" if reason is StaleReason.CHANGED else "GLOBAL_DIGEST_STALE"
                self.finding(category, tid, _BASIS_PROGRESS, evidence=evidence)

    def changes(self, review: Review) -> None:
        approval = self.node("approval", ("plan",), _BASIS_REVIEW, "Plan approval",
                             state=review.state.value, scope="plan", core_approvable=review.approvable,
                             decision=review.record.decision.value if review.record else None,
                             blocker_kinds=sorted({b.kind.value for b in review.blockers}),
                             unlinked_count=len(review.unlinked) if review.code.changes.ok else None)
        for t in review.progress.tasks:
            self.edge("requires_approval", self.entity("task", t.task.task_id), approval, _BASIS_REVIEW)
        if not review.code.changes.ok:
            self.diagnostics.add("change_comparison_unknown")
            return
        files = {}
        unlinked = {c.path for c in review.unlinked}
        for change in review.code.changes.changes:
            path = _path(change.path, self.include_paths)
            files[change.path] = self.node("file", (change.path,), _BASIS_REVIEW, path,
                                          path=path, status=change.status.value, unlinked=change.path in unlinked)
        protected_blockers = {b.subject for b in review.blockers if b.kind is BlockKind.PROTECTED}
        for tc in review.tasks:
            task = self.entity("task", tc.task_id)
            for relation, kind, entries in (
                ("touches_path", "DIRECT_PATH_CHANGE", tc.changes),
                ("protected_path_changed", "PROTECTED_PATH_CHANGE", tc.protected),
            ):
                for entry in entries:
                    file = files.get(entry.path)
                    if file is None or task not in self.nodes:
                        self.diagnostics.add("invalid_graph_reference")
                        continue
                    extra = {"core_blocker": tc.task_id in protected_blockers} if relation == "protected_path_changed" else {}
                    self.edge(relation, task, file, _BASIS_REVIEW, **extra)
                    self.finding(kind, task, _BASIS_REVIEW, file=file)

    def executions(self, resume: ResumeView | None) -> None:
        if resume is None:
            return
        if resume.error:
            self.diagnostics.add("execution_records_unreadable")
            return
        latest = {t.task_id: (t.attempt.attempt_id, t.state.value) for t in resume.tasks if t.attempt}
        keys = Counter((a.task, a.attempt_id) for a in resume.attempts)
        for a in resume.attempts:
            task = self.entity("task", a.task)
            if task not in self.nodes:
                self.diagnostics.add("execution_task_not_in_plan")
                continue
            key = (a.task, a.attempt_id)
            if keys[key] > 1:
                self.diagnostics.add("duplicate_execution_reference")
                continue
            executor = ("local_verification" if a.executor == EXECUTOR_LOCAL else "recorded_worker"
                        if a.executor.startswith(EXECUTOR_WORKER + ":") else "other")
            runs = [{"outcome": r.outcome if r.outcome in ("passed", "failed") else None,
                     "end": r.end.value if r.end else None, "exit_code": r.exit_code} for r in a.runs]
            attempt_id, recovery = latest.get(a.task, (None, None))
            execution = self.node("execution", key, _BASIS_HANDOFF, executor, executor_kind=executor,
                                  state=a.state.value, recovery_state=recovery if a.attempt_id == attempt_id else None,
                                  runs=runs)
            self.edge("attempt_of", execution, task, _BASIS_HANDOFF)

    def downstream(self, dependencies: dict[str, tuple[str, ...]]) -> None:
        # Include changes found by review and explicit digest mismatches, even if
        # no direct path is known. This is reachability, not evidence invalidation.
        by_node = {self.entity("task", raw): raw for raw in dependencies}
        seeds = {by_node[f["task"]] for f in self.findings}
        children = defaultdict(list)
        for child, parents in dependencies.items():
            for parent in parents:
                children[parent].append(child)
        seen, downstream = set(seeds), set()
        queue = deque(sorted(seeds))
        while queue:
            for child in children[queue.popleft()]:
                downstream.add(child)
                if child not in seen:
                    seen.add(child)
                    queue.append(child)
        for task in sorted(downstream):
            self.finding("DEPENDENCY_IMPACT", self.entity("task", task), _BASIS_PLAN)


def project_graph(board: TaskBoard, *, scope: str, generated_at: datetime,
                  mode: str = "recorded", include_paths: bool = False) -> dict:
    """Project one Core board; scope is an internal stable plan/repository namespace."""
    if mode not in ("recorded", "demo") or generated_at.utcoffset() is None:
        raise ValueError("a known mode and timezone-aware generation time are required")
    p = _Projection(scope, include_paths)
    review = board.review
    progress = board.progress
    p.diagnostics.update(issue.code.value for issue in board.issues)
    order = []
    verified_source = False
    if board.state is BoardState.OK and progress is not None and board.view is not None:
        # The public API also accepts a Board assembled in memory. Verify its
        # definitions using the same contract validator as the on-disk loader.
        try:
            p.diagnostics.update(issue.code.value for issue in validate(board.view.plan))
        except RecursionError:
            p.diagnostics.add("plan_depth_unsupported")
        dependencies = {tp.task.task_id: tp.task.dependencies for tp in progress.tasks}
        expected = {task.task_id: task.dependencies for task in board.view.plan.tasks}
        if (dependencies != expected or len(dependencies) != len(progress.tasks)
                or {rp.requirement.requirement_id for rp in progress.requirements}
                != {r.requirement_id for r in board.view.plan.requirements}
                or len(progress.requirements) != len(board.view.plan.requirements)
                or any(not set(r.open_task_ids) <= set(r.task_ids) <= dependencies.keys()
                       for r in progress.requirements)
                or (review is not None and review.progress != progress)):
            p.diagnostics.add("inconsistent_core_board")
        if not p.diagnostics:
            order = _topological_order(dependencies)
            if len(order) != len(dependencies):
                p.diagnostics.add("dependency_cycle")
    else:
        p.diagnostics.add(f"{board.state.value}_board" if board.state is not BoardState.OK else "inconsistent_core_board")
    usable = not p.diagnostics
    if usable:
        verified_source = review is not None and review.code.source.digest is not None
        by_task = {tp.task.task_id: tp for tp in progress.tasks}
        for tp in progress.tasks:
            tid = tp.task.task_id
            p.node("task", (tid,), _BASIS_PROGRESS, _name(tid), task_id=_name(tid), state=tp.state.value,
                   passed=tp.passed, total=tp.total)
        for rp in progress.requirements:
            rid = rp.requirement.requirement_id
            p.node("requirement", (rid,), _BASIS_PROGRESS, _name(rid), requirement_id=_name(rid),
                   coverage="satisfied" if rp.satisfied else "unsatisfied",
                   open_tasks=sorted(p.entity("task", tid) for tid in rp.open_task_ids))
        for tp in progress.tasks:
            task = tp.task
            tid = p.entity("task", task.task_id)
            for req in task.requirement_ids:
                p.edge("implements", tid, p.entity("requirement", req), _BASIS_PLAN)
            waits = {w.task_id: w.kind.value for w in tp.waiting_on}
            for dep in task.dependencies:
                parent = by_task[dep]
                satisfaction = "satisfied" if parent.state is TaskState.VERIFIED else "unsatisfied"
                p.edge("depends_on", tid, p.entity("task", dep), _BASIS_PLAN,
                       satisfaction=satisfaction, waiting_reason=waits.get(dep))
            p.paths(task)
            p.checks(tp, verified_source)
        if review is not None:
            p.changes(review)
        p.executions(board.resume)
        p.downstream(dependencies)
    else:
        review = None

    changes = review.code.changes if review else None
    comparison = {"availability": "available" if changes and changes.ok else "unknown",
                  "base_sha": _digest(changes.base_sha, (40, 64)) if changes else None}
    revisions = {"plan": _digest(review.plan_digest, (16,)) if review else None,
                 "source": _digest(review.code.source.digest, (16,)) if review else None,
                 "changes": _digest(changes.digest, (16,)) if changes and changes.ok else None}
    document = {
        "schema": GRAPH_SCHEMA,
        "provenance": {"mode": mode, "source": "core_task_board", "scope_ref": p.entity("scope"),
                       "synthetic": mode == "demo", "atomic": False},
        "source_revisions": revisions,
        "capabilities": {
            "task_dag": "available" if usable else "unavailable",
            "source_applicability": "available" if verified_source else "unknown",
            "change_comparison": comparison["availability"],
            "user_approval": "available" if review else "unknown",
            "execution_history": ("partial" if usable and board.resume and not board.resume.error else "unknown"),
            "historical_evidence": "not_implemented",
            "execution_evidence_binding": "not_implemented",
            "independent_review": "not_implemented",
            "agent_task_binding": "not_implemented",
            "worktree_task_binding": "not_implemented",
        },
        "nodes": [p.nodes[key] for key in sorted(p.nodes)],
        "edges": [p.edges[key] for key in sorted(p.edges)],
        "dag": {"topological_order": [p.entity("task", task) for task in order] if usable else []},
        "impact": {"comparison": comparison, "findings": sorted(p.findings, key=lambda f: json.dumps(f, sort_keys=True)),
                   "recheck_tasks": sorted({p.entity("task", tp.task.task_id) for tp in progress.tasks
                                            if tp.stale_checks}) if usable else []},
        "diagnostics": [{"code": code} for code in sorted(p.diagnostics)],
    }
    # Projection identity follows published facts, not presentation time or
    # plan-array ordering (the Core plan revision itself still tracks edits).
    facts = {k: v for k, v in document.items() if k != "source_revisions"}
    revisions["projection"] = _fingerprint(facts, revisions["source"], revisions["changes"])
    document["generated_at"] = generated_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return document
