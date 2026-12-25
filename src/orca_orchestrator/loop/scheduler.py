"""Quota checks for explicitly scheduled sessions. Never sleep holding the store writer."""
from dataclasses import dataclass
from datetime import datetime

from . import gate, usage
from .state import MAX_CHECK_TIMEOUT_MINUTES, Phase, StateError


@dataclass(frozen=True)
class Availability:
    state: str
    next_check: datetime | None = None


def availability(store, provider, account, now):
    """Replay observations, including a hold that a later pre-reset sample cannot cancel."""
    latest = None
    hold = None
    for item in usage.history(store, provider, account):
        if item.observed_at > now:
            return Availability("UNKNOWN")
        if item.used >= item.limit:
            hold = max(hold, item.reset_at) if hold else item.reset_at
        elif hold and item.observed_at >= hold:
            hold = None
        latest = item
    if hold and now < hold:
        return Availability("WAITING_FOR_RESET", hold)
    if hold or (latest and latest.reset_at <= now):
        return Availability("RECHECK_REQUIRED", now)
    if not latest:
        return Availability("UNKNOWN")
    return Availability("AVAILABLE", latest.reset_at)


def providers(session):
    return session.providers if session.providers is not None else [session.provider]


def states(store, session, now, home):
    confirmations = gate.read_confirmations(home)
    return {p: Availability("BILLING_REQUIRED") if gate.billing_problems(confirmations, p)
            else availability(store, p, session.account_alias, now) for p in providers(session)}


def choose(statuses, exclude=None):
    return next((p for p, status in statuses.items() if p != exclude and status.state == "AVAILABLE"), None)


def describe(statuses):
    return " · ".join(f"{p} {s.state} 다음 확인 {s.next_check.isoformat() if s.next_check else '사람 확인'}"
                      for p, s in statuses.items())


def waiting_phase(statuses):
    state = next((s.state for s in statuses.values() if s.state != "BILLING_REQUIRED"), "UNKNOWN")
    return {"WAITING_FOR_RESET": Phase.WAITING_FOR_RESET,
            "RECHECK_REQUIRED": Phase.RECHECK_REQUIRED}.get(state, Phase.NEED_USAGE)


def validate(session):
    minutes = session.check_timeout_minutes
    if minutes is not None and (type(minutes) is not int or not 1 <= minutes <= MAX_CHECK_TIMEOUT_MINUTES):
        raise StateError(f"검증 제한 시간은 1분 이상 {MAX_CHECK_TIMEOUT_MINUTES}분 이하여야 합니다.")
    if session.providers is not None:
        order = session.providers
        if (not isinstance(order, list) or not order or session.account_alias is None or
                any(p not in gate.PROVIDERS for p in order) or len(set(order)) != len(order)):
            raise StateError("허용 Provider 목록과 계정 별칭을 확인하세요.")
    if session.account_alias is not None:
        for p in providers(session):
            usage.scope(p, session.account_alias)
        if (type(session.max_retries) is not int or session.max_retries < 0 or
                type(session.max_wait_minutes) is not int or session.max_wait_minutes < 1):
            raise StateError("재시도는 0 이상, 대기 상한은 1분 이상이어야 합니다.")
