"""Read-only task graph CLI. It does not import or collect live topology."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from ..tasks.source import DEMO_RESULTS, BoardState, DemoTaskSource, FileTaskSource, TaskBoard
from .document import blocking_dependencies, project_graph


def _summary(doc: dict, task_filter: str | None) -> str:
    nodes = {n["id"]: n for n in doc["nodes"]}
    lines = [f"{doc['schema']} ({doc['provenance']['mode']})"]
    order = doc["dag"]["topological_order"]
    lines.append("Task order: " + (" → ".join(nodes[i]["label"] for i in order) or "(none)"))
    for tid in order:
        if task_filter is None or tid == task_filter:
            node = nodes[tid]
            lines.append(f"{node['label']}: {node['state']} ({node['passed']}/{node['total']})")
    blocking = (blocking_dependencies(doc, task_filter) if task_filter else
                [e for e in doc["edges"] if e["kind"] == "depends_on" and e["waiting_reason"]])
    for e in blocking:
        lines.append(f"  {nodes[e['from']]['label']} waits on {nodes[e['to']]['label']}: {e['waiting_reason']}")
    comparison = doc["impact"]["comparison"]
    lines.append(f"Change comparison: {comparison['availability']}"
                 + (f" (base {comparison['base_sha']})" if comparison["base_sha"] else ""))
    for f in doc["impact"]["findings"]:
        if task_filter is None or f["task"] == task_filter:
            subject = nodes[f["task"]]["label"]
            suffix = f" ({nodes[f['file']]['label']})" if "file" in f else ""
            lines.append(f"  {subject}: {f['kind']}{suffix}")
    for node in doc["nodes"]:
        if node["kind"] == "approval":
            lines.append(f"Plan approval: {node['state']}")
    for d in doc["diagnostics"]:
        lines.append(f"Diagnostic: {d['code']}")
    lines.append("Capabilities: " + ", ".join(f"{k}={v}" for k, v in doc["capabilities"].items()))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only dependency, evidence and approval graph")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--demo", nargs="?", const="passed", choices=sorted(DEMO_RESULTS),
                       help="read bundled synthetic records")
    group.add_argument("--tasks", type=Path, metavar="PLAN", help="read a local task plan")
    parser.add_argument("--results", type=Path, help="read a local verification results file and its sidecars")
    parser.add_argument("--repo", type=Path, help="repository root for code and base comparison (default current directory)")
    parser.add_argument("--json", action="store_true", help="print one graph document")
    parser.add_argument("--task", metavar="ID", help="show the chosen task and reachable blocking edges in text")
    parser.add_argument("--include-paths", action="store_true",
                        help="include eligible repository-relative path labels for local review")
    args = parser.parse_args(argv)
    if args.demo and (args.results is not None or args.repo is not None):
        parser.error("--results and --repo require --tasks")
    if args.json and args.task is not None:
        parser.error("--task is for text output")

    mode = "demo" if args.demo else "recorded"
    scope = "bundled-demo"
    try:
        if args.demo:
            board = DemoTaskSource(args.demo).load()
        else:
            repo = args.repo or Path.cwd()
            scope = json.dumps([str(repo.resolve()), str(args.tasks.resolve())])
            board = FileTaskSource(args.tasks, args.results, repo).load()
    except (OSError, ValueError, RuntimeError):
        # Never forward malformed input, local paths or child-process output.
        board = TaskBoard(BoardState.UNREADABLE)
    doc = project_graph(board, scope=scope, mode=mode, generated_at=datetime.now(timezone.utc),
                        include_paths=args.include_paths)
    task_filter = None
    if args.task is not None:
        task_filter = next((n["id"] for n in doc["nodes"] if n["kind"] == "task"
                            and args.task in (n["id"], n["task_id"])), None)
        if task_filter is None:
            parser.error("task could not be selected")
    if args.json:
        print(json.dumps(doc, ensure_ascii=True, indent=2))
    else:
        print(_summary(doc, task_filter))
    return 0 if doc["capabilities"]["task_dag"] == "available" else 2


if __name__ == "__main__":
    raise SystemExit(main())
