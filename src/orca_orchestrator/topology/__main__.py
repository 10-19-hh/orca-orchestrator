"""``python -m orca_orchestrator.topology`` — the workspace topology as ``topology@2`` JSON (read-only).

* ``--demo SCENE``: a bundled synthetic scene; runs nothing. Prints every step's
  document as a JSON array (``--step N`` for one step).
* ``--recorded FILE``: replays an existing local capture through the public projection.
* ``--live``: asks the Orca CLI and Git once (the read commands listed in
  ``topology.discovery``) and prints one document. ``--no-git`` skips Git.
* ``--schema``: the JSON Schema of the documents.
* ``--local-details``: also names repositories, worktrees and branches (withheld by default).
* ``--text``: a short room-by-room summary instead of JSON.

Nothing here sends input to a terminal, starts or stops a session or Worker, or
changes Orca or Git. The Snapshot screen and console do not use this module.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from .contract import UnsupportedTopologyVersion, is_projection, load_schema
from .document import topology_document
from .model import SourceError, WorkerLink
from .parse import SOURCES, RawObservation, Reply, parse_observation
from .scenarios import SCENES
from .tracker import TopologyTracker

PROCESS_EXIT_TEXT = {"proven": "PTY 프로세스 종료 확인 (세션 종료 아님)", "unverified": "PTY 종료 미확인 (보고만 있음)",
                     "malformed": "PTY 종료 보고 형식 불명"}
INTENT_TEXT = {"exit": "퇴장 (합성 종료)", "attention": "사용자 확인 필요", "unobservable": "관측 불가 (자리 유지)",
               "finishing": "Worker 작업 완료·정리 중", "work": "작업 중 (책상)", "work_done": "작업 끝남 (일어섬)",
               "ambient": "대기 (공용 공간)"}
PROVIDER_TEXT = {"claude": "Claude", "codex": "Codex", "other": "기타", "unknown": "미상"}


def demo_documents(name: str) -> list[dict[str, Any]]:
    """Every step of one scene through one tracker (later steps remember earlier ones)."""

    scene = SCENES[name]
    tracker = TopologyTracker("demo")
    out = []
    for i, (raw, links, ends) in enumerate(scene.observations(), 1):
        tracker.demo = {"scenario": name, "label": scene.title, "step": i, "steps": len(scene.steps),
                        "evidence": scene.evidence, "note": "합성 DEMO · 실제 세션 관측 아님"}
        out.append(topology_document(tracker.observe(parse_observation(raw), links, demo_ends=ends)))
    return out


def _reply_from_json(value: Any) -> Reply:
    if value is None:
        return Reply(asked=False)
    error = value.get("error")
    return Reply(value.get("result"), SourceError(error["category"], error.get("code")) if error else None)


def raw_from_json(item: Any, order: int) -> RawObservation:
    at = datetime.fromisoformat(item["at"].replace("Z", "+00:00"))
    if at.tzinfo is None:
        raise ValueError
    return RawObservation(at, {k: _reply_from_json(v) for k, v in item["replies"].items() if k in SOURCES}, order)


def recorded_documents(path: Path, *, detail: str = "shareable") -> list[dict[str, Any]]:
    try:
        with path.open("rb") as file:
            data = file.read(8 * 1024 * 1024 + 1)
        if len(data) > 8 * 1024 * 1024:
            raise ValueError
        content = json.loads(data)
        if is_projection(content):
            raise UnsupportedTopologyVersion("a projected topology@ document is not a recording and is not replayed")
        observations = content["observations"]
        if not isinstance(observations, list) or not observations or len(observations) > 1000:
            raise ValueError
        tracker = TopologyTracker("recorded")
        out = []
        for order, item in enumerate(observations, 1):  # a recording's order is its file order
            raw = raw_from_json(item, order)
            out.append(topology_document(tracker.observe(parse_observation(raw)), detail=detail))
        return out
    except UnsupportedTopologyVersion:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ValueError("invalid topology recording") from None


def live_document(git: bool = True, save_raw: Path | None = None, *, detail: str = "shareable") -> dict[str, Any]:
    from .discovery import TopologyDiscovery

    if save_raw is not None:
        raise ValueError("raw topology export is disabled")
    raw = TopologyDiscovery(git=git).collect()
    return topology_document(TopologyTracker("live").observe(parse_observation(raw)), detail=detail)


def text_lines(doc: dict[str, Any]) -> list[str]:
    head = "DEMO · " if doc["mode"] == "demo" else ("기록 재생 · " if doc["mode"] == "recorded" else "")
    rt = doc["runtime"]
    s = doc["summary"]
    lines = [f"{head}관측 {doc['observed_at']} · Runtime {rt['health']}"
             + (f" ({rt['app_version']})" if rt["app_version"] else ""),
             f"방 {s['rooms']} · 세션 {s['sessions']} · 작업 중 {s['working']} · 확인 필요 {s['attention']}"
             f" · 관측 불가 {s['unobservable']}" + (f" · 종료 {s['ended']}" if s["ended"] else "")]
    if doc["demo"]:
        lines.insert(1, f"장면 {doc['demo']['scenario']} ({doc['demo']['step']}/{doc['demo']['steps']}) · "
                        f"{doc['demo']['label']}")
    if s["dormant"] or s["dismissed"] or s["unresolved"]:
        lines.append(f"표시 제외: 휴면 {s['dormant']} · 정리 {s['dismissed']} · 방 미확정 {s['unresolved']} (종료 아님)")
    if doc["capacity"]["state"] == "exceeded":
        lines.append("표시 한도 초과: " + ", ".join(f"{name} {part['not_admitted']}건 제외" for name, part in
                                              doc["capacity"].items()
                                              if isinstance(part, dict) and part["not_admitted"]))
    bad = [f"{d['source']} {d['availability']}" + (f" ({d['category']})" if d["category"] else "")
           for d in doc["diagnostics"]]
    if bad:
        lines.append("조회 제한: " + ", ".join(bad))
    for w in doc["worktrees"]:
        sessions = [x for x in doc["agent_sessions"] if x["worktree_id"] == w["worktree_id"]
                    and x["presentation"]["visibility"] in ("VISIBLE", "AWAY")]
        devices = [t for t in doc["terminals"] if t["worktree_id"] == w["worktree_id"] and t["role"] == "terminal_device"
                   and t["listed"] and not t["exit_reported"]]
        lines.append(f"[{w['display_name'] or w['worktree_id']}] 방 {w['room']['state']} · 세션 {len(sessions)}"
                     + (f" · 터미널 장치 {len(devices)}" if devices else ""))
        for x in sessions:
            ident = "" if x["identity"]["confirmed"] else " · 임시 ID"
            extra = []
            if x["presentation"]["new"]:
                extra.append("새로 관측")
            if x["reappeared"]:
                extra.append("다시 관측")
            if x["incarnation_changed"]:
                extra.append("프로세스 교체")
            if x["possible_predecessor"]:
                extra.append("이전 세션과 동일성 미확인")
            if x["end_evidence"]:
                extra.append(f"근거 {x['end_evidence']}")
            if x["process_exit"]:
                extra.append(PROCESS_EXIT_TEXT[x["process_exit"]])
            if len(x["places"]) > 1:
                extra.append(f"패널 {len(x['places'])}곳")
            lines.append(f"  #{x['arrival']} {PROVIDER_TEXT[x['provider']]} {x['session_id']}{ident} · "
                         f"{INTENT_TEXT[x['presentation']['intent']]} · 상태 {x['activity']}"
                         + (f" (마지막 {x['last_activity']})" if x["activity"] == "unknown"
                            and x["last_activity"] != "unknown" else "")
                         + f" · {x['lifecycle']}" + (" · " + ", ".join(extra) if extra else ""))
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m orca_orchestrator.topology",
                                     description="Workspace topology (topology@2), read-only")
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--demo", choices=sorted(SCENES), metavar="SCENE",
                     help="합성 DEMO 장면: " + ", ".join(SCENES))
    src.add_argument("--recorded", type=Path, metavar="FILE", help="기존 로컬 기록을 공개 필드로 재생")
    src.add_argument("--live", action="store_true", help="Orca CLI와 Git을 한 번 읽기 전용으로 조회")
    src.add_argument("--schema", action="store_true", help="topology@2 JSON Schema 출력")
    src.add_argument("--list", action="store_true", help="DEMO 장면 목록")
    parser.add_argument("--step", type=int, metavar="N", help="--demo/--recorded: N번째 문서만 (1부터)")
    parser.add_argument("--text", action="store_true", help="JSON 대신 짧은 요약")
    parser.add_argument("--local-details", action="store_true",
                        help="저장소·Worktree·브랜치 이름도 표시 (공유하지 않을 로컬 화면용, 기본은 숨김)")
    parser.add_argument("--no-git", action="store_true", help="--live: Git 교차 확인 생략")
    parser.add_argument("--save-raw", type=Path, metavar="FILE",
                        help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    if args.schema:
        print(json.dumps(load_schema(), ensure_ascii=False, indent=1))
        return 0
    detail = "local" if args.local_details else "shareable"
    if args.list:
        for name, scene in SCENES.items():
            print(f"{name:24} {len(scene.steps)}단계 · {scene.title}")
        return 0
    if args.save_raw is not None:
        parser.error("원본 Topology 응답 저장은 지원하지 않습니다.")
    if args.live:
        docs = [live_document(git=not args.no_git, save_raw=args.save_raw, detail=detail)]
    elif args.demo:
        docs = demo_documents(args.demo)
    else:
        try:
            docs = recorded_documents(args.recorded, detail=detail)
        except UnsupportedTopologyVersion:
            parser.error("내보낸 topology@ 문서는 재생 입력이 아닙니다 (topology@1은 변환하지 않음). 원본 기록을 넘기거나 다시 조회하세요.")
        except ValueError:
            parser.error("Topology 기록을 읽을 수 없습니다.")
    if args.step is not None:
        if not 1 <= args.step <= len(docs):
            parser.error(f"--step은 1부터 {len(docs)}까지입니다.")
        docs = [docs[args.step - 1]]
    if args.text:
        print("\n\n".join("\n".join(text_lines(d)) for d in docs))
    elif len(docs) == 1:
        print(json.dumps(docs[0], ensure_ascii=False, indent=2))
    else:
        print(json.dumps(docs, ensure_ascii=False, indent=2))
    return 0


__all__ = ["demo_documents", "live_document", "main", "recorded_documents", "text_lines", "WorkerLink"]

if __name__ == "__main__":
    sys.exit(main())
