"""Supervised dogfood mode: the only path that may send ``worker-start`` (M1-4, MVP plan §2).

Sending is allowed only when every condition holds at the moment of sending:

1. The person recorded, for this Provider, that its official CLI is logged in
   with their own subscription and that extra usage and auto-recharge are off
   (``loop confirm-billing``). Nothing here can observe billing; the record is
   the person's statement and is shown with its time.
2. The repository is a worktree on the allow-list (``loop allow``), and the
   loop runs from inside it (``--worktree current`` uses the caller's worktree).
3. The person approved this loop session (``loop start``), and its caps (tasks,
   minutes) are not used up.
4. Everything the existing :class:`DispatchGuard` checks still holds: inherited
   Orca terminal binding, Runtime connected, verified Orca version, no API-key
   variables in this process, subscription auth only, no automatic retry, no
   usage-limit hold. ``worker_dispatch_contract_unverified`` is the one guard
   reason this mode replaces, because the loop reads the start reply
   (``parse_worker_start``) and never resends a start whose outcome is unknown.

Never: API-key fallback, buying credits, merge, push or deploy. Outside this
mode (``WorkDispatcher``, preflight) the gate stays closed.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping

from ..orca.adapter import PINNED_ORCA_VERSIONS, OrcaCliAdapter, RuntimeStatus
from ..orca.dispatch import (
    DispatchGuard,
    DispatchPolicy,
    DispatchRequest,
    ExecutionApproval,
    Provider,
    ProviderBillingConfirmation,
    Reason,
)
from ..orca.errors import OrcaAdapterError
from ..tasks.locks import LockTimeout, exclusive
from ..tasks.verification import write_json
from .state import CONFIG_FILE, CONFIRMATIONS_FILE, Session, StateError, read_json_file

CONFIG_SCHEMA = "orca-orchestrator/loop-config@1"
CONFIRMATIONS_SCHEMA = "orca-orchestrator/loop-confirmations@1"
PROVIDERS = ("claude", "codex")  # Orca worker-start --agent values the loop may use
REPLACED_REASONS = frozenset({Reason.WORKER_DISPATCH_CONTRACT_UNVERIFIED})
SETTINGS_LOCK_SECONDS = 10.0


@dataclass(frozen=True)
class LoopConfig:
    allowed_worktrees: tuple[str, ...] = ()
    orca_versions: tuple[str, ...] = ()  # versions the person verified in addition to the pinned ones


@dataclass(frozen=True)
class BillingConfirmation:
    provider: str
    subscription_login: bool
    extra_usage_off: bool
    auto_recharge_off: bool
    confirmed_at: str
    note: str

    @property
    def complete(self) -> bool:
        return self.subscription_login and self.extra_usage_off and self.auto_recharge_off


def _norm(path: str | Path) -> str:
    return os.path.normcase(str(Path(path).resolve()))


def read_config(home: Path) -> LoopConfig:
    data = read_json_file(home / CONFIG_FILE, {"schema": CONFIG_SCHEMA})
    if not isinstance(data, dict) or data.get("schema") != CONFIG_SCHEMA:
        raise StateError(f"{CONFIG_FILE}: schema가 {CONFIG_SCHEMA}가 아님")
    trees, versions = data.get("allowed_worktrees", []), data.get("orca_versions", [])
    if not all(isinstance(x, str) for x in [*trees, *versions]):
        raise StateError(f"{CONFIG_FILE} 형식 오류")
    return LoopConfig(tuple(trees), tuple(versions))


def write_config(home: Path, config: LoopConfig) -> None:
    home.mkdir(parents=True, exist_ok=True)
    write_json(home / CONFIG_FILE, {"schema": CONFIG_SCHEMA, "allowed_worktrees": list(config.allowed_worktrees),
                                    "orca_versions": list(config.orca_versions)})


@contextmanager
def _changing(home: Path, name: str) -> Iterator[None]:
    """Held from reading a settings file to replacing it, so two commands cannot undo each other."""

    home.mkdir(parents=True, exist_ok=True)
    try:
        with exclusive(home / f"{name}.lock", SETTINGS_LOCK_SECONDS):
            yield
    except LockTimeout:
        raise StateError(f"다른 명령이 {name}을(를) 바꾸는 중이어서 기록하지 않음") from None


def allow_worktree(home: Path, path: Path) -> LoopConfig:
    with _changing(home, CONFIG_FILE):
        config = read_config(home)
        resolved = str(Path(path).resolve())
        if _norm(resolved) not in {_norm(p) for p in config.allowed_worktrees}:
            config = LoopConfig((*config.allowed_worktrees, resolved), config.orca_versions)
            write_config(home, config)
        return config


def allow_orca_version(home: Path, version: str) -> LoopConfig:
    with _changing(home, CONFIG_FILE):
        config = read_config(home)
        if version not in config.orca_versions:
            config = LoopConfig(config.allowed_worktrees, (*config.orca_versions, version))
            write_config(home, config)
        return config


def read_confirmations(home: Path) -> dict[str, BillingConfirmation]:
    data = read_json_file(home / CONFIRMATIONS_FILE, {"schema": CONFIRMATIONS_SCHEMA, "providers": {}})
    if not isinstance(data, dict) or data.get("schema") != CONFIRMATIONS_SCHEMA:
        raise StateError(f"{CONFIRMATIONS_FILE}: schema가 {CONFIRMATIONS_SCHEMA}가 아님")
    out = {}
    for name, item in (data.get("providers") or {}).items():
        try:
            out[name] = BillingConfirmation(name, item["subscription_login"] is True, item["extra_usage_off"] is True,
                                            item["auto_recharge_off"] is True, str(item["confirmed_at"]),
                                            str(item.get("note", "")))
        except (KeyError, TypeError):
            raise StateError(f"{CONFIRMATIONS_FILE} 형식 오류 ({name})") from None
    return out


def record_confirmation(home: Path, c: BillingConfirmation) -> None:
    with _changing(home, CONFIRMATIONS_FILE):
        current = read_confirmations(home)
        current[c.provider] = c
        write_json(home / CONFIRMATIONS_FILE, {"schema": CONFIRMATIONS_SCHEMA, "providers": {
            k: {"subscription_login": v.subscription_login, "extra_usage_off": v.extra_usage_off,
                "auto_recharge_off": v.auto_recharge_off, "confirmed_at": v.confirmed_at, "note": v.note}
            for k, v in current.items()}})


def _parse_iso(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def session_problems(session: Session | None, tasks_started: int, starting_new_task: bool,
                     now: datetime) -> list[str]:
    if session is None:
        return ["승인된 loop 세션이 없음 (loop start로 승인)"]
    if session.ended_at:
        return [f"loop 세션이 끝남 ({session.end_reason or session.ended_at}) · loop start로 새 세션 승인"]
    problems = []
    if now >= _parse_iso(session.approved_at) + timedelta(minutes=session.max_minutes):
        problems.append(f"세션 시간 상한 {session.max_minutes}분 도달")
    if starting_new_task and tasks_started >= session.max_tasks:
        problems.append(f"세션 작업 수 상한 {session.max_tasks}개 도달")
    return problems


def worktree_problems(config: LoopConfig, repo: Path, cwd: Path) -> list[str]:
    problems = []
    allowed = {_norm(p) for p in config.allowed_worktrees}
    if _norm(repo) not in allowed:
        problems.append(f"허용 목록에 없는 worktree ({Path(repo).resolve()}) · loop allow로 추가")
    try:
        Path(cwd).resolve().relative_to(Path(repo).resolve())
    except ValueError:
        problems.append("loop를 대상 worktree 안에서 실행해야 함 (worker-start --worktree current)")
    return problems


def billing_problems(confirmations: Mapping[str, BillingConfirmation], provider: str) -> list[str]:
    if provider not in PROVIDERS:
        return [f"루프는 {', '.join(PROVIDERS)}만 지원"]
    c = confirmations.get(provider)
    if c is None or not c.complete:
        return [f"{provider}: 구독 로그인·추가 사용량 꺼짐·자동 충전 꺼짐 확인 기록 없음 (loop confirm-billing)"]
    return []


@dataclass(frozen=True)
class GateResult:
    problems: tuple[str, ...]
    runtime: RuntimeStatus | None = None

    @property
    def open(self) -> bool:
        return not self.problems


def evaluate(home: Path, session: Session | None, *, repo: Path, cwd: Path, adapter: OrcaCliAdapter,
             tasks_started: int, starting_new_task: bool, now: datetime,
             environ: Mapping[str, str] | None = None, task_id: str = "-") -> GateResult:
    """Every reason sending is not allowed now; empty means the worker-start may be sent."""

    problems: list[str] = []
    try:
        config = read_config(home)
        confirmations = read_confirmations(home)
    except StateError as exc:
        return GateResult((str(exc),))
    provider = session.provider if session else "claude"
    problems += session_problems(session, tasks_started, starting_new_task, now)
    problems += worktree_problems(config, repo, cwd)
    problems += billing_problems(confirmations, provider)

    runtime, runtime_error = None, None
    try:
        runtime = adapter.status()
    except OrcaAdapterError as exc:
        runtime_error = exc
    conf = confirmations.get(provider)
    complete = conf is not None and conf.complete
    policy = DispatchPolicy(
        real_dispatch_enabled=True,
        execution_approval=ExecutionApproval("person", now, "supervised loop session") if session else None,
        experiment_4a_status="PASSED" if complete else "CONDITIONAL",
        providers={Provider(provider): ProviderBillingConfirmation(
            subscription_auth_verified=complete, billing_path_verified=complete, extra_usage_disabled=complete,
            auto_recharge_disabled=complete, api_key_environment_cleared=False,
            evidence_ref=f"loop confirm-billing {conf.confirmed_at}" if conf else None)},
    )
    decision = DispatchGuard(policy).evaluate(
        DispatchRequest(Provider(provider), task_id), runtime=runtime, runtime_error=runtime_error,
        binding_present=adapter.binding.terminal_handle_present,
        environ=environ if environ is not None else adapter.environ, now=now)
    for reason in decision.reasons:
        if reason.code in REPLACED_REASONS:
            continue
        if reason.code in (Reason.EXECUTION_APPROVAL_MISSING, Reason.EXPERIMENT_4A_NOT_PASSED,
                           Reason.SUBSCRIPTION_AUTH_UNVERIFIED, Reason.BILLING_PATH_UNVERIFIED,
                           Reason.EXTRA_USAGE_NOT_CONFIRMED_OFF, Reason.AUTO_RECHARGE_NOT_CONFIRMED_OFF):
            continue  # already reported above in the loop's own words
        if reason.code is Reason.ORCA_VERSION_UNPINNED and runtime and runtime.app_version in config.orca_versions:
            continue
        problems.append(f"{reason.code.value}: {reason.detail}")
    return GateResult(tuple(problems), runtime)


def known_versions(config: LoopConfig) -> list[str]:
    return sorted(PINNED_ORCA_VERSIONS | set(config.orca_versions))
