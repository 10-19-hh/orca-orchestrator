"""One read-only comparison. Policy is selected by the trusted caller, never by the candidate."""

from __future__ import annotations

from dataclasses import asdict
from functools import partial
from pathlib import Path

from .calls import Files
from .model import SCHEMA, Change, Findings, Layer, Policy, Report, Severity, digest
from .policy import Rules, inspect_policy
from .python_tests import inspect_python
from .repository import SHA, Incomplete, Repository, Tree, changes, manifest

_DEFAULT_POLICY = Policy()


def _inspect_layer(before: Tree, after: Tree, rules: Rules, out: Findings, layer: Layer,
                   hints: dict[str, str] | None = None) -> list[Change]:
    out.layer = layer
    delta = changes(before, after, layer, hints)
    files = Files.pair(before, after)
    for change in delta:
        for analyze in (inspect_policy, partial(inspect_python, files=files)):
            try:
                analyze(change, before, after, rules, out)
            except Incomplete as exc:
                out.add("policy_unreadable", exc.reason, exc.path, severity=Severity.ERROR)
            except (ValueError, RecursionError, OverflowError, SyntaxError):
                out.add("analysis_failed", "변경 내용을 완전히 분석할 수 없음", change.path,
                        severity=Severity.ERROR)
    return delta


def _sha(value: str | None) -> str | None:
    return value if isinstance(value, str) and SHA.fullmatch(value) else None


def inspect_repository(repo: str | Path, base_sha: str, target_sha: str = "HEAD", *,
                       policy: Policy = _DEFAULT_POLICY, include_worktree: bool = True,
                       expected_fingerprint: str | None = None) -> Report:
    """Compare base -> commit -> index -> disk. An error never produces an approvable target.

    A live comparison requires target == HEAD. For two historical commits use
    include_worktree=False. Re-run live with the original SHA and fingerprint before use.
    """
    out = Findings(_sha(base_sha), _sha(target_sha), [])
    delta: list[Change] = []
    fingerprint = None
    try:
        if not out.base_sha or (not out.target_sha and target_sha != "HEAD"):
            raise Incomplete("기준은 전체 커밋 SHA, 대상은 전체 커밋 SHA 또는 HEAD여야 함")
        if not isinstance(include_worktree, bool) or not isinstance(policy, Policy):
            raise Incomplete("비교 범위 또는 정책 입력이 유효하지 않음")
        git = Repository(Path(repo))
        head = git.head()
        target = out.target_sha = out.target_sha or head
        if include_worktree and target != head:
            raise Incomplete("검사 대상 SHA와 현재 HEAD가 다름")
        base = git.commit(base_sha)
        rules = Rules.trusted(policy, base)
        candidate = base if base_sha == target else git.commit(target)
        hints = (git.renames(base_sha, target) if base.keys() - candidate.keys() and candidate.keys() - base.keys()
                 else None)
        delta.extend(_inspect_layer(base, candidate, rules, out, Layer.COMMIT, hints))
        live = None
        if include_worktree:
            out.layer = Layer.INDEX
            index, disk, live = git.live(rules.watch_ignored)
            delta.extend(_inspect_layer(candidate, index, rules, out, Layer.INDEX))
            delta.extend(_inspect_layer(index, disk, rules, out, Layer.WORKTREE))
            if git.live(rules.watch_ignored)[2] != live or git.head() != target:
                raise Incomplete("검사 도중 HEAD·인덱스·작업 파일이 바뀜")
        fingerprint = digest([SCHEMA, base_sha, target, manifest(base), manifest(candidate),
                              live, asdict(policy), asdict(rules)])
        if expected_fingerprint is not None and fingerprint != expected_fingerprint:
            out.add("stale_input", "앞서 검사한 대상과 현재 입력 지문이 다름", severity=Severity.ERROR)
    except Incomplete as exc:
        out.add("comparison_failed", exc.reason, exc.path, severity=Severity.ERROR)
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        out.add("comparison_failed", "비교 입력을 온전히 읽을 수 없음", severity=Severity.ERROR)
    return Report(out.base_sha, out.target_sha, include_worktree, fingerprint, tuple(delta), tuple(out.items))
