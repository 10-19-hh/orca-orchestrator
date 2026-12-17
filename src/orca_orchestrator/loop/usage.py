"""Append-only observations. No account lookup or Provider invocation."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone

from .gate import PROVIDERS
from .state import StateError

SOURCES = ("manual", "cli-observed")


def timestamp(value: str) -> datetime:
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is not None:
            return moment.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        pass
    raise StateError("시간대가 있는 ISO-8601 시각이 필요합니다.")


def scope(provider, account):
    if provider not in PROVIDERS or not isinstance(account, str) or not account.strip() or not account.isprintable():
        raise StateError("Provider와 계정 별칭을 확인하세요.")
    return json.dumps([provider, account], separators=(",", ":"))


@dataclass(frozen=True)
class Observation:
    provider: str
    account: str
    used: float
    limit: float
    unit: str
    observed_at: datetime
    reset_at: datetime
    source: str = "manual"

    def validate(self, now):
        scope(self.provider, self.account)
        if self.source not in SOURCES or not isinstance(self.unit, str) or not self.unit.strip() or not self.unit.isprintable():
            raise StateError("잘못된 출처 또는 단위")
        for value in (self.used, self.limit):
            if type(value) not in (int, float) or not 0 <= value <= 2**53 or not math.isfinite(value):
                raise StateError("사용량과 한도는 0부터 2^53까지의 유한한 수여야 합니다.")
        if self.limit <= 0:
            raise StateError("한도는 양수여야 합니다.")
        if (not self.observed_at.tzinfo or not self.reset_at.tzinfo or
                self.observed_at > now or self.reset_at <= self.observed_at):
            raise StateError("측정 시각은 현재 이하, 리셋 시각은 측정 이후여야 합니다.")


def record(store, item: Observation, now: datetime) -> bool:
    item.validate(now)
    key = scope(item.provider, item.account)
    at = item.observed_at.astimezone(timezone.utc).isoformat(timespec="microseconds")
    metrics = {"used": (item.used, item.unit), "limit": (item.limit, item.unit),
               "reset_at": (item.reset_at.timestamp(), "unix-seconds")}
    with store.write() as tx:
        prior = tx.query("SELECT source, metric, value, unit FROM usage_observations WHERE scope=? AND observed_at=?",
                         (key, at))
        if prior:
            if {(r[0], r[1]): (r[2], r[3]) for r in prior} != {(item.source, k): v for k, v in metrics.items()}:
                raise StateError("같은 시각에 다른 관측이 이미 있습니다.")
            return False
        tx.executemany("INSERT INTO usage_observations(scope,source,metric,value,unit,observed_at) VALUES(?,?,?,?,?,?)",
                       [(key, item.source, metric, value, unit, at) for metric, (value, unit) in metrics.items()])
    return True


def history(store, provider, account):
    rows = store.query("SELECT observed_at,source,metric,value,unit FROM usage_observations "
                       "WHERE scope=? ORDER BY observed_at", (scope(provider, account),))
    samples = {}
    for at, source, metric, value, unit in rows:
        samples.setdefault((at, source), {})[metric] = (value, unit)
    for (at, source), data in samples.items():
        try:
            used, unit = data["used"]
            limit, limit_unit = data["limit"]
            reset, seconds = data["reset_at"]
            if unit != limit_unit or seconds != "unix-seconds":
                raise ValueError
            item = Observation(provider, account, used, limit, unit, timestamp(at),
                               datetime.fromtimestamp(reset, timezone.utc), source)
            item.validate(item.observed_at)
            yield item
        except (KeyError, ValueError, OverflowError, OSError, TypeError):
            raise StateError("저장된 관측이 불완전합니다.") from None


def current(store, provider, account, now):
    items = list(history(store, provider, account))
    if items and items[-1].observed_at <= now < items[-1].reset_at:
        return items[-1]
    return None


def configure(sub):
    commands = sub.add_parser("usage", help="계정별 사용량 기록·조회").add_subparsers(dest="action", required=True)
    add = commands.add_parser("add")
    for command in (add, commands.add_parser("show")):
        command.add_argument("--provider", choices=PROVIDERS, required=True)
        command.add_argument("--account", required=True, help="로컬 계정 별칭")
    add.add_argument("--used", type=float, required=True)
    add.add_argument("--limit", type=float, required=True)
    add.add_argument("--unit", required=True)
    add.add_argument("--observed-at")
    add.add_argument("--reset-at", required=True)
    add.add_argument("--source", choices=SOURCES, default="manual")


def command(home, args, now):
    from ..store import open_store
    from .state import STATE_FILE, STORE_FILE, single_writer

    db = home / STORE_FILE
    key = args.provider, args.account
    scope(*key)
    if args.action == "show":
        item = None
        if db.is_file():
            with open_store(db, readonly=True) as store:
                item = current(store, *key, now)
        if item is None:
            print(f"{args.provider} {args.account} UNKNOWN")
        else:
            print(f"{item.provider} {item.account} {item.used:g}/{item.limit:g} {item.unit} "
                  f"{item.observed_at.isoformat()} reset={item.reset_at.isoformat()} {item.source}")
        return 0
    item = Observation(*key, args.used, args.limit, args.unit,
                       timestamp(args.observed_at) if args.observed_at is not None else now,
                       timestamp(args.reset_at), args.source)
    item.validate(now)
    with single_writer(home):
        if not db.exists() and (home / STATE_FILE).exists():
            raise StateError("JSON 세션이 있습니다. 먼저 loop import-store로 이관하세요.")
        with open_store(db) as store:
            print("기록함" if record(store, item, now) else "이미 기록됨")
    return 0
