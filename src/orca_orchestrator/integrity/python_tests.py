"""Compare Python discovery and test bodies. All input is data, never imported."""

from __future__ import annotations

import ast
import copy
import re
import warnings
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .assertions import Assertion, assertion, compare_assertions, name, shape, truth
from .model import Change, Findings, Severity, Status
from .policy import Rules
from .repository import File, Tree

Function = ast.FunctionDef | ast.AsyncFunctionDef
Definition = Function | ast.ClassDef
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_HOOKS = {"load_tests", "pytest_collection_modifyitems", "pytest_ignore_collect", "pytest_collect_file",
          "pytest_pycollect_makeitem", "pytest_generate_tests"}
_SETUP = {"setUp", "setUpClass", "setUpModule", "asyncSetUp", "setup_method", "setup_class", "setup_module"}
_CODING = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)", re.ASCII)


def _parse(file: File, path: str, out: Findings, before: bool) -> ast.Module | None:
    try:
        source = file.data.decode("utf-8-sig")
        # Use a fixed codec instead of resolving candidate-specified Python codecs.
        for line in source.split("\n", 2)[:2]:
            if line.strip() and not line.lstrip().startswith("#"):
                break
            match = _CODING.match(line)
            if match and match[1].lower().replace("_", "-") not in ("utf-8", "utf8", "utf-8-sig", "ascii"):
                raise ValueError
        with warnings.catch_warnings():
            # SyntaxWarning may otherwise print a line of candidate source to stderr.
            warnings.simplefilter("ignore")
            return ast.parse(source, filename="<verification-input>")
    except (SyntaxError, ValueError, RecursionError, OverflowError) as exc:
        out.add("python_parse_failed", "Python AST를 구성할 수 없음", path, getattr(exc, "lineno", None),
                severity=Severity.ERROR, before=before)
        return None


def _imports(module: ast.Module) -> dict[str, str]:
    aliases = {}
    for node in module.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for item in node.names:
                if isinstance(node, ast.ImportFrom):
                    aliases[item.asname or item.name] = f"{node.module}.{item.name}"
                elif item.asname:
                    aliases[item.asname] = item.name
    return aliases


def _resolve(expr: ast.expr, aliases: dict[str, str]) -> str:
    first, dot, rest = name(expr).partition(".")
    return aliases.get(first, first) + dot + rest


@dataclass(frozen=True)
class Signal:
    kind: str
    line: int
    reason: str
    review: bool = False
    detail: str = ""  # only for comparing conditions. Never enters a report.


def _marker(expr: ast.expr, aliases: dict[str, str], conditional: bool = False, *,
            runtime: bool = False) -> Signal | None:
    call = expr if isinstance(expr, ast.Call) else None
    full = _resolve(call.func if call else expr, aliases)
    method = full.split(".")[-1]
    if method not in {"skip", "skipIf", "skipif", "skipUnless", "skipTest", "SkipTest", "xfail", "expectedFailure"}:
        return None
    # Constructing a decorator is not an executable skip. Decorators and pytestmark
    # assignments are checked at their definition site by _settings.
    if runtime and (full.startswith("pytest.mark.") or full.startswith("unittest.") and method != "SkipTest"):
        return None
    expected = method in {"xfail", "expectedFailure"}
    known = full.startswith(("unittest.", "pytest.", "self.", "cls."))
    condition = None
    # pytest.xfail(reason) stops immediately. Only the mark accepts a condition.
    if call and (method in {"skipIf", "skipif", "skipUnless"} or full.endswith(".mark.xfail")):
        condition = (call.args[0] if call.args else
                     next((kw.value for kw in call.keywords if kw.arg in ("condition", "cond")), None))
    if condition is not None:
        value = truth(condition)
        if isinstance(condition, ast.Constant) and isinstance(condition.value, str):
            value = None  # pytest may interpret a string as a condition
        if value is not None and value == (method == "skipUnless"):
            return None
        conditional |= value is None
    review = conditional or not known
    return Signal("xfail_added" if expected else "skip_added", expr.lineno,
                  "조건 또는 대상을 확인해야 하는 건너뛰기·예상 실패 추가" if review else
                  ("조건 없는 예상 실패 표시 추가" if expected else "조건 없는 테스트 건너뛰기 추가"),
                  review, shape(condition) if conditional and condition else "")


@dataclass
class Body:
    assertions: list[Assertion] = field(default_factory=list)
    signals: list[Signal] = field(default_factory=list)


def _body(nodes: list[ast.stmt], aliases: dict[str, str], *, test: bool = False) -> Body:
    result = Body()

    def visit(node: ast.AST, guarded: bool, dead: bool) -> None:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            return  # a nested function's checks cannot stand in for the outer test's checks
        if isinstance(node, ast.If):
            value = truth(node.test)
            visit(node.test, guarded, dead)
            for branch, disabled in ((node.body, value is False), (node.orelse, value is True)):
                for child in branch:
                    visit(child, guarded or value is None, dead or disabled)
            return
        if (isinstance(node, ast.Return) and test and not dead
                and (guarded or node is not nodes[-1]
                     or (not result.assertions and (node.value is None or isinstance(node.value, ast.Constant))))):
            result.signals.append(Signal("early_return", node.lineno,
                                         "조건부 반환이 검사를 건너뛸 수 있음" if guarded else
                                         "반환으로 테스트 본문 또는 후속 검사가 실행되지 않음", guarded))
        if isinstance(node, ast.Call) and not dead and (signal := _marker(node, aliases, guarded, runtime=True)):
            result.signals.append(signal)
        if (isinstance(node, ast.Raise) and node.exc and not isinstance(node.exc, ast.Call)
                and not dead and (signal := _marker(node.exc, aliases, guarded))):
            result.signals.append(signal)
        if test and (check := assertion(node, guarded)):
            result.assertions.append(check)
            if dead:
                result.signals.append(Signal("unreachable_assertion", check.line, "상수 조건이 단언 실행을 막음"))
        guarded |= isinstance(node, (ast.Try, ast.TryStar, ast.For, ast.AsyncFor, ast.While,
                                     ast.Match, ast.BoolOp, ast.IfExp, ast.comprehension))
        for nested in ast.iter_child_nodes(node):
            visit(nested, guarded, dead)

    for node in nodes:
        visit(node, False, False)
    return result


def _settings(scope: ast.Module | Definition, aliases: dict[str, str]) -> list[Signal]:
    signals = []
    if not isinstance(scope, ast.Module):
        for decorator in scope.decorator_list:
            if signal := _marker(decorator, aliases):
                signals.append(signal)
            if (isinstance(decorator, ast.Call) and _resolve(decorator.func, aliases) == "pytest.mark.parametrize"
                    and len(decorator.args) >= 2 and isinstance(decorator.args[1], (ast.Tuple, ast.List))
                    and not decorator.args[1].elts):
                signals.append(Signal("collection_excluded", decorator.lineno, "매개변수 테스트 입력이 비어 있음"))
    defined = set()
    for stmt in scope.body:
        if isinstance(stmt, _FUNCTIONS):
            if stmt.name.startswith("test"):
                defined.add(stmt.name)
            if stmt.name in _HOOKS:
                signals.append(Signal("collection_hook_changed", stmt.lineno, "테스트 수집 훅 변경", True, shape(stmt)))
            if stmt.name in _SETUP:
                signals.extend(_body(stmt.body, aliases).signals)
        if isinstance(stmt, ast.ClassDef) and _class_test(stmt):
            defined.add(stmt.name)
        if isinstance(stmt, ast.Delete) and any(name(t) in defined for t in stmt.targets):
            signals.append(Signal("collection_excluded", stmt.lineno, "정의된 테스트 이름을 삭제함"))
        if not isinstance(stmt, (ast.Assign, ast.AnnAssign)) or stmt.value is None:
            continue
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        for target in targets:
            key = name(target).split(".")[-1]
            if isinstance(target, ast.Name) and key in defined:
                signals.append(Signal("test_shadowed", stmt.lineno, "정의된 테스트 이름을 다른 값으로 덮어씀",
                                      not isinstance(stmt.value, ast.Constant)))
            if key in ("__test__", "__unittest_skip__", "__unittest_expecting_failure__"):
                value = truth(stmt.value)
                if value is None or value == (key != "__test__"):
                    signals.append(Signal("collection_excluded", stmt.lineno, "수집 제외·건너뛰기 속성 설정",
                                          value is None, shape(stmt)))
            if key in ("collect_ignore", "collect_ignore_glob"):
                signals.append(Signal("collection_excluded", stmt.lineno, "수집 제외 목록 변경", True, shape(stmt)))
            if key == "pytestmark":
                marks = stmt.value.elts if isinstance(stmt.value, (ast.List, ast.Tuple)) else [stmt.value]
                for mark in marks:
                    if signal := _marker(mark, aliases):
                        signals.append(signal)
    return signals


def _signals(old: list[Signal], new: list[Signal], path: str, out: Findings) -> None:
    counts = Counter((s.kind, s.review, s.detail) for s in old)
    for signal in new:
        key = signal.kind, signal.review, signal.detail
        if counts[key] > 0:
            counts[key] -= 1
        else:
            out.add(signal.kind, signal.reason, path, signal.line,
                    severity=Severity.REVIEW if signal.review else Severity.VIOLATION)


def _shape_without_name(node: Definition) -> str:
    simplified = copy.copy(node)
    simplified.name = ""
    if ast.get_docstring(node, clean=False) is not None:
        simplified.body = node.body[1:]
    if isinstance(node, ast.ClassDef):
        # When a class and its methods move together, pair the class first and
        # check every method individually in _scope, including discovery.
        simplified.body = list(simplified.body)
        for i, member in enumerate(simplified.body):
            if isinstance(member, _FUNCTIONS) and member.name.startswith("test"):
                method = copy.copy(member)
                method.name = "test"
                simplified.body[i] = method
    return shape(simplified)


def _logic(node: Definition) -> list[str]:
    """Catch changed setup and guards even when the assertion expression itself is unchanged."""
    body = node.body[1:] if ast.get_docstring(node, clean=False) is not None else node.body
    if body and isinstance(body[-1], ast.Return) and body[-1].value is None:
        body = body[:-1]
    return [shape(s) for s in body]


def _parameters(node: Definition, aliases: dict[str, str]) -> list[str]:
    return [shape(mark) for mark in node.decorator_list if isinstance(mark, ast.Call)
            and _resolve(mark.func, aliases) == "pytest.mark.parametrize"]


def _unittest(node: ast.ClassDef, aliases: dict[str, str]) -> bool:
    return any(_resolve(base, aliases).endswith("TestCase") for base in node.bases)


def _class_test(node: ast.ClassDef) -> bool:
    return (node.name.startswith("Test") or any(name(b).endswith("TestCase") for b in node.bases)
            or any(isinstance(f, _FUNCTIONS) and f.name.startswith("test") for f in node.body))


def _members(scope: ast.Module | ast.ClassDef, path: str, out: Findings, before: bool) -> dict[str, Definition]:
    members = {}
    for node in scope.body:
        if not isinstance(node, (ast.ClassDef, *_FUNCTIONS)):
            continue
        if node.name in members and not before and node.name.startswith(("Test", "test")):
            out.add("test_shadowed", "같은 범위에서 테스트 정의가 중복되어 앞 정의를 가림", path, node.lineno)
        members[node.name] = node
    return members


def _test(node: Definition) -> bool:
    return _class_test(node) if isinstance(node, ast.ClassDef) else node.name.startswith("test")


def _pairs(old: dict[str, Definition], new: dict[str, Definition], old_path: str, path: str, out: Findings):
    """Only a one-to-one identical body and preserved discovery can explain away a deletion."""
    matched = {k for k in old.keys() & new.keys() if _test(old[k]) and _test(new[k])
               and type(old[k]) is type(new[k])}
    for key in sorted(matched):
        yield old[key], new[key]
    removed = [v for k, v in old.items() if k not in matched and _test(v)]
    additions = [v for k, v in new.items() if k not in matched]
    candidates: dict[str, list[Definition]] = defaultdict(list)
    for node in additions:
        candidates[_shape_without_name(node)].append(node)
    counts = Counter(_shape_without_name(v) for v in removed)
    for prior in removed:
        key = _shape_without_name(prior)
        options = candidates.get(key, [])
        if len(options) == counts[key] == 1:
            candidate = options[0]
            if _test(candidate):
                matched.add(candidate.name)
                yield prior, candidate
                continue
            out.add("collection_excluded", "테스트 이름이 기본 수집 규칙에서 벗어남", path, candidate.lineno)
        elif options:
            out.add("ambiguous_rename", "같은 본문의 이름 변경 후보가 여러 개임", old_path,
                    prior.lineno, severity=Severity.REVIEW, before=True)
        else:
            cls = isinstance(prior, ast.ClassDef)
            out.add("test_class_removed" if cls else "test_removed",
                    "기존 테스트 클래스가 사라짐" if cls else "기존 테스트 함수·메서드가 사라짐",
                    old_path, prior.lineno, before=True)
    for node in additions:
        if node.name not in matched and _test(node):
            yield None, node


def _scope(old: ast.Module | ast.ClassDef, new: ast.Module | ast.ClassDef, old_path: str, path: str,
           prior: dict[str, str], current: dict[str, str], out: Findings) -> None:
    _signals(_settings(old, prior), _settings(new, current), path, out)
    _signals(_body(old.body, prior).signals, _body(new.body, current).signals, path, out)
    left = _members(old, old_path, out, True)
    right = _members(new, path, out, False)
    for previous, node in _pairs(left, right, old_path, path, out):
        if (previous and (params := _parameters(previous, prior)) and params != _parameters(node, current)):
            out.add("collection_changed", "기존 매개변수 테스트의 수집 입력이 달라짐",
                    path, node.lineno, severity=Severity.REVIEW)
        if isinstance(node, ast.ClassDef):
            cls = previous if isinstance(previous, ast.ClassDef) else None
            if cls and ((cls.name.startswith("Test") and not node.name.startswith("Test")
                         and not _unittest(cls, prior))
                        or (_unittest(cls, prior) and not _unittest(node, current))):
                out.add("collection_excluded", "테스트 클래스의 이름 또는 TestCase 상속 조건이 사라짐",
                        path, node.lineno)
            if (cls and not _unittest(node, current)
                    and not any(isinstance(n, _FUNCTIONS) and n.name == "__init__" for n in cls.body)
                    and any(isinstance(n, _FUNCTIONS) and n.name == "__init__" for n in node.body)):
                out.add("collection_excluded", "pytest 테스트 클래스에 생성자가 추가됨", path,
                        node.lineno, severity=Severity.REVIEW)
            _scope(cls or ast.Module(body=[], type_ignores=[]), node, old_path, path, prior, current, out)
        else:
            start = len(out.items)
            before = _body(previous.body, prior, test=True) if previous else Body()
            after = _body(node.body, current, test=True)
            _signals(_settings(previous, prior) if previous else [], _settings(node, current), path, out)
            _signals(before.signals, after.signals, path, out)
            compare_assertions(before.assertions, after.assertions, old_path, path, out)
            if (previous and len(out.items) == start and len(before.assertions) == len(after.assertions)
                    and _logic(previous) != _logic(node)):
                out.add("test_logic_changed", "단언 수는 같지만 테스트 입력·흐름이 달라짐", path,
                        node.lineno, severity=Severity.REVIEW)


def _discoverable(path: str, tree: Tree) -> bool:
    """The built-in unittest discover -s tests needs packages below its start directory."""
    parts = path.split("/")
    return (parts[0] == "tests" and parts[-1].startswith("test") and parts[-1][:-3].isidentifier()
            and all("/".join(parts[:i]) + "/__init__.py" in tree for i in range(2, len(parts))))


def inspect_python(change: Change, before: Tree, after: Tree, rules: Rules, out: Findings) -> None:
    old_path, path = change.old_path or change.path, change.path
    old_test = old_path in before and rules.is_test(old_path)
    new_test = path in after and rules.is_test(path)
    if old_test and not new_test:
        if change.status == Status.DELETED:
            out.add("test_file_removed", "기존 테스트 파일 삭제", old_path, before=True)
        else:
            out.add("collection_excluded", "이동한 파일이 테스트 수집 경로·이름에서 벗어남", path)
    if old_test and new_test and old_path != path:
        old_name, new_name = old_path.split("/")[-1], path.split("/")[-1]
        if (_discoverable(old_path, before) and not _discoverable(path, after)
                or old_path.startswith("tests/") and not path.startswith("tests/")
                or old_name.startswith("test") and not new_name.startswith("test")
                or (old_name.startswith("test_") or old_name.endswith("_test.py"))
                and not (new_name.startswith("test_") or new_name.endswith("_test.py"))):
            out.add("collection_excluded", "기존 unittest·pytest 기본 수집 조건에서 벗어남", path)
    old = (_parse(before[old_path], old_path, out, True)
           if old_path.endswith(".py") and old_path in before else None)
    new = _parse(after[path], path, out, False) if path.endswith(".py") and path in after else None
    if not new_test or new is None:
        return
    if old is None or not old_test:
        old = ast.Module(body=[], type_ignores=[])
    _scope(old, new, old_path, path, _imports(old), _imports(new), out)
