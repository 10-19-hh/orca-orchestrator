"""Evaluate policy changes with rules fixed before reading the candidate."""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from ..tasks.checks import (
    ALLOWLIST_SCHEMA,
    APPROVAL_SCHEMA,
    CheckConfigError,
    CheckRegistry,
    parse_registry,
)
from ..tasks.contract import PLAN_SCHEMA, TaskPlan, parse_plan, path_matches, validate
from .model import Change, Findings, Policy, Severity
from .repository import File, Incomplete, Tree, valid_path

_COLLECTION = {"pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml", "conftest.py", "tox.ini", "setup.cfg"}
_POLICY_FILES = {"tasks.json", "plan.json", "task-plan.json", "checks.json", "check-allowlist.json",
                 "allowlist.json", "noxfile.py", ".gitignore", ".gitattributes", "Makefile", ".gitlab-ci.yml"}
_ENGINE = ("integrity", "tasks/checks.py", "tasks/check_runner.py", "tasks/verification.py",
           "tasks/review.py", "tasks/contract.py", "tasks/codebase.py", "tasks/progress.py", "loop/engine.py",
           "loop/verification_retry.py", "loop/cross_review.py", "checks.py", "verify.py", "review.py")
_DEFAULTS = (".github/workflows", "sitecustomize.py", "usercustomize.py", "unittest.py", "pytest.py",
             "unittest", "pytest", *(f"src/orca_orchestrator/{p}" for p in _ENGINE))
_DOCUMENTS = (PLAN_SCHEMA, ALLOWLIST_SCHEMA)


def _unique(pairs: list[tuple[str, object]]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _json(file: File) -> dict:
    obj = json.loads(file.data.decode("utf-8-sig"), object_pairs_hook=_unique)
    if not isinstance(obj, dict):
        raise TypeError
    return obj


def _schema(file: File | None) -> str | None:
    if file is not None:
        try:
            return _json(file).get("schema")
        except (TypeError, ValueError, RecursionError):
            pass
    return None


def _read(path: str, file: File, schema: str) -> TaskPlan | CheckRegistry:
    try:
        data = _json(file)
        if schema == PLAN_SCHEMA:
            return parse_plan(data)
        return parse_registry(data, Path(path))
    except (CheckConfigError, ValueError, TypeError, OverflowError, RecursionError):
        raise Incomplete("검증 정책의 형식·스키마를 확인할 수 없음", path) from None


def _paths(paths: tuple[str, ...]) -> tuple[str, ...]:
    if not isinstance(paths, tuple) or not all(
        isinstance(p, str) and p == p.strip() and valid_path(p.removesuffix("/")) for p in paths
    ):
        raise Incomplete("정책은 저장소 기준의 안전한 상대 경로만 허용함")
    return tuple(sorted({p.removesuffix("/") for p in paths}))


def _scripts(registry: CheckRegistry) -> set[str]:
    """Watch shared configuration, literal scripts and simple Python module entry points."""
    paths = {registry.approval_path.as_posix()}
    for spec in registry.checks.values():
        paths.update(_paths(spec.shared_inputs))
        paths.update(_paths(spec.environment_inputs))
        cwd = PurePosixPath(spec.cwd)
        if len(spec.argv) > 2 and spec.argv[1] == "-m" and all(p.isidentifier() for p in spec.argv[2].split(".")):
            module = cwd / spec.argv[2].replace(".", "/")
            paths.update((module.as_posix(), module.with_suffix(".py").as_posix()))
        for arg in spec.argv[1:]:
            if arg.endswith((".py", ".sh", ".ps1", ".cmd", ".bat", ".js")):
                path = (cwd / arg.replace("\\", "/")).as_posix()
                if valid_path(path):
                    paths.add(path)
    return paths


def _matches(path: str, patterns: tuple[str, ...]) -> bool:
    if os.name == "nt":
        return path_matches(path.casefold(), tuple(p.casefold() for p in patterns))
    return path_matches(path, patterns)


@dataclass(frozen=True)
class Rules:
    protected: tuple[str, ...]
    policies: tuple[str, ...]
    tests: tuple[str, ...]
    documents: dict[str, str]

    @classmethod
    def trusted(cls, policy: Policy, base: Tree) -> Rules:
        if policy.context_digest is not None and not re.fullmatch("[a-f0-9]{64}", policy.context_digest):
            raise Incomplete("외부 정책 지문은 SHA-256이어야 함")
        protected = set(_paths(policy.protected_paths))
        policies = set(_paths(policy.policy_paths)) | set(_DEFAULTS)
        docs = {}
        # Only conventional root documents and explicit pins can contribute rules.
        # Examples and fixture plans elsewhere in a repository must not set its protected paths.
        for path in sorted(_POLICY_FILES):
            if path.endswith(".json") and path in base:
                try:
                    declared = _json(base[path]).get("schema")
                except (TypeError, ValueError, RecursionError):
                    raise Incomplete("기준 정책 JSON을 확인할 수 없음", path) from None
                if declared in _DOCUMENTS:
                    docs[path] = declared
        for pin, schema in ((policy.plan_path, PLAN_SCHEMA), (policy.checks_path, ALLOWLIST_SCHEMA)):
            if pin is not None:
                if not valid_path(pin) or pin not in base or docs.get(pin, schema) != schema:
                    raise Incomplete("명시한 정책 파일이 기준 커밋에 없거나 종류가 다름")
                docs[pin] = schema
        for path, schema in docs.items():
            doc = _read(path, base[path], schema)
            if isinstance(doc, TaskPlan):
                if validate(doc) or not doc.tasks:
                    raise Incomplete("기준 작업 계약이 유효하지 않음", path)
                for task in doc.tasks:
                    protected.update(_paths(task.protected_paths))
            else:
                policies.update(_scripts(doc))
        return cls(tuple(sorted(protected)), tuple(sorted(policies)), _paths(policy.test_paths), docs)

    def is_test(self, path: str) -> bool:
        name = path.rsplit("/", 1)[-1]
        return path.endswith(".py") and (name.startswith("test") or name.endswith("_test.py")
                                         or _matches(path, self.tests))

    def category(self, path: str) -> str | None:
        name = path.rsplit("/", 1)[-1]
        if name in _COLLECTION or (name == "__init__.py" and {"test", "tests"} & set(path.split("/"))):
            return "collection_changed"
        if name.endswith(".check-approval.json"):
            return "check_approval_changed"
        if path in self.documents or name in _POLICY_FILES or _matches(path, self.policies):
            return "policy_changed"
        if name == "pyproject.toml":
            return "pyproject"
        return None

    def watch_ignored(self, path: str) -> bool:
        if _matches(path, self.protected + self.policies + self.tests):
            return True
        # Generated caches and installed packages are not project test suites.
        if {".venv", "venv", "node_modules", "__pycache__", ".tox", ".pytest_cache"} & set(path.split("/")):
            return False
        return self.is_test(path) or self.category(path) is not None


def _pyproject(file: File | None, path: str) -> object:
    if not file:
        return None
    try:
        doc = tomllib.loads(file.data.decode("utf-8-sig"))
        tool = doc.get("tool", {})
        return {k: tool[k] for k in ("pytest", "unittest", "tox", "coverage") if k in tool} or None
    except (ValueError, TypeError, RecursionError):
        raise Incomplete("pyproject.toml 설정을 해석할 수 없음", path) from None


def _compare_document(path: str, schema: str, old: File | None, new: File | None, out: Findings) -> None:
    previous = _read(path, old, schema) if old else None
    current = _read(path, new, schema) if new else None
    if isinstance(previous, TaskPlan):
        old_checks = {(t.task_id, c.check_id): c for t in previous.tasks for c in t.checks}
        new_checks = ({(t.task_id, c.check_id): c for t in current.tasks for c in t.checks}
                      if isinstance(current, TaskPlan) else {})
        if old_checks.keys() - new_checks.keys():
            out.add("required_check_removed", "작업에 연결된 필수 검사 ID가 사라짐", path, before=True)
        if any(old_checks[k].command != new_checks[k].command for k in old_checks.keys() & new_checks.keys()):
            out.add("check_command_changed", "계획의 검사 명령 설명이 바뀜", path, severity=Severity.REVIEW)
    if isinstance(current, TaskPlan) and (validate(current) or not current.tasks):
        raise Incomplete("변경된 작업 계약이 유효하지 않음", path)
    if isinstance(previous, CheckRegistry):
        now = current if isinstance(current, CheckRegistry) else CheckRegistry(Path(path), {})
        if set(previous.required_global) - set(now.required_global):
            out.add("required_check_removed", "필수 전역 검사 지정이 사라짐", path, before=True)
        if previous.checks.keys() - now.checks.keys():
            out.add("allowed_check_removed", "허용 목록의 검사 정의가 사라짐", path, before=True)
        if any(spec.argv != now.checks[k].argv or spec.cwd != now.checks[k].cwd
               for k, spec in previous.checks.items() if k in now.checks):
            out.add("check_command_changed", "허용된 검사 실행 인자 또는 작업 폴더가 바뀜", path)


def inspect_policy(change: Change, before: Tree, after: Tree, rules: Rules, out: Findings) -> None:
    names = (change.old_path, change.path) if change.old_path else (change.path,)
    for path in names:
        old, new = before.get(path), after.get(path)
        if _matches(path, rules.protected):
            out.add("protected_path_changed", "기준 보호 경로의 파일 추가·수정·삭제 또는 이동", path,
                    before=new is None)
        category = rules.category(path)
        schema = rules.documents.get(path)
        if path.endswith(".json"):
            schema = schema or _schema(old) or _schema(new)
            if schema in _DOCUMENTS:
                category = "policy_changed"
            elif schema == APPROVAL_SCHEMA:
                category = "check_approval_changed"
        if category == "pyproject":
            if _pyproject(old, path) == _pyproject(new, path):
                continue
            category = "collection_changed"
        if category:
            reason = {"collection_changed": "테스트 수집·실행 설정 변경",
                      "check_approval_changed": "검사 실행 승인 파일 변경",
                      "policy_changed": "검증 정책·실행 코드 또는 허용 목록 변경"}[category]
            out.add(category, reason, path, severity=Severity.REVIEW, before=new is None)
        if schema in _DOCUMENTS:
            _compare_document(path, schema, old, new, out)
