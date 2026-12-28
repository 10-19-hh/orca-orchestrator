"""Immutable inputs and public, source-free evidence for verification integrity."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from enum import Enum

SCHEMA = "orca-orchestrator/verification-integrity@1"


def digest(value: object) -> str:
    data = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("ascii")).hexdigest()


@dataclass(frozen=True)
class Policy:
    """Trusted caller inputs. plan_path and checks_path are loaded from the base commit."""

    plan_path: str | None = None
    checks_path: str | None = None
    protected_paths: tuple[str, ...] = ()
    policy_paths: tuple[str, ...] = ()
    test_paths: tuple[str, ...] = ()
    # Optional binding for an external session/plan/check definition pinned by the caller.
    context_digest: str | None = None


class Verdict(str, Enum):
    CLEAN = "clean"
    REVIEW_REQUIRED = "review_required"
    UNKNOWN = "unknown"


class Severity(str, Enum):
    VIOLATION = "violation"
    REVIEW = "review"
    ERROR = "error"


class Layer(str, Enum):
    COMMIT = "commit"
    INDEX = "index"
    WORKTREE = "worktree"


class Status(str, Enum):
    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"
    RENAMED = "renamed"


@dataclass(frozen=True)
class Change:
    layer: Layer
    status: Status
    path: str
    old_path: str | None = None  # rename source
    untracked: bool = False


@dataclass(frozen=True)
class Finding:
    kind: str
    severity: Severity
    path: str | None
    line: int | None  # one-based. None denotes a whole file or repository.
    layer: Layer
    side: str  # before or after this layer
    reason: str
    base_sha: str | None
    target_sha: str | None


@dataclass(frozen=True)
class ApprovalTarget:
    """Every field must match independently authenticated, separate approval evidence."""

    base_sha: str
    target_sha: str
    input_fingerprint: str
    findings_digest: str


@dataclass(frozen=True)
class Report:
    base_sha: str | None
    target_sha: str | None
    include_worktree: bool
    input_fingerprint: str | None
    changes: tuple[Change, ...]
    findings: tuple[Finding, ...]

    @property
    def verdict(self) -> Verdict:
        if not self.input_fingerprint or any(f.severity == Severity.ERROR for f in self.findings):
            return Verdict.UNKNOWN
        return Verdict.REVIEW_REQUIRED if self.findings else Verdict.CLEAN

    @property
    def groups(self) -> tuple[tuple[Finding, ...], ...]:
        """The same findings by cause, for display. Nothing is left out, and the verdict and digest do not use it."""
        found: dict[tuple, list[Finding]] = {}
        for item in self.findings:
            found.setdefault((item.severity, item.kind, item.layer, item.side, item.reason), []).append(item)
        return tuple(tuple(items) for items in found.values())

    @property
    def blocks_completion(self) -> bool:
        return self.verdict != Verdict.CLEAN

    @property
    def approval_target(self) -> ApprovalTarget | None:
        if (self.verdict != Verdict.REVIEW_REQUIRED or not self.base_sha
                or not self.target_sha or not self.input_fingerprint):
            return None
        return ApprovalTarget(self.base_sha, self.target_sha, self.input_fingerprint,
                              digest([asdict(f) for f in self.findings]))

    def matches_approval_target(self, evidence: ApprovalTarget | None) -> bool:
        """Only compare scope. Never authenticate, issue an approval or change the verdict."""
        return isinstance(evidence, ApprovalTarget) and evidence == self.approval_target

    def to_dict(self) -> dict:
        target = self.approval_target
        return dict(schema=SCHEMA, verdict=self.verdict.value, blocks_completion=self.blocks_completion,
                    approval_target=asdict(target) if target else None, **asdict(self))

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=True, sort_keys=True, separators=(",", ":"))


@dataclass
class Findings:
    """Attach the same comparison identity to every finding, including incomplete comparisons."""

    base_sha: str | None
    target_sha: str | None
    items: list[Finding]
    layer: Layer = Layer.COMMIT

    def add(self, kind: str, reason: str, path: str | None = None, line: int | None = None,
            *, severity: Severity = Severity.VIOLATION, before: bool = False) -> None:
        self.items.append(Finding(kind, severity, path, line, self.layer, "before" if before else "after",
                                  reason, self.base_sha, self.target_sha))
