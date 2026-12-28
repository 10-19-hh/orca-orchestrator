"""Compare Python discovery and test bodies. All input is data, never imported."""

from __future__ import annotations

import ast
import copy
import re
import warnings
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import zip_longest

from .assertions import (
    Assertion,
    assertion,
    compare_assertions,
    name,
    preserves_logic,
    shape,
    truth,
)
from .calls import Files, test_side
from .discovery import (
    CLASS_DESCRIPTORS,
    COLLECTION_ATTRS,
    DESCRIPTORS,
    Signal,
    changed_symbols,
    class_test,
    executed_statements,
    rebindings,
    resolve,
    scope_bindings,
    sources,
    unpack_targets,
)
from .effects import (
    CLASS_HOOKS,
    COLLECTION_HOOKS,
    MODULE_HOOKS,
    MODULE_TEARDOWN,
    TEARDOWN,
    Module,
    Reach,
    hook_bindings,
)
from .model import Change, Findings, Severity, Status
from .policy import Rules
from .repository import File, Tree
from .restores import ITEMS
from .versions import altered, defines, program, reordered, rows

Function = ast.FunctionDef | ast.AsyncFunctionDef
Definition = Function | ast.ClassDef
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SETUP = {"setUp", "setUpClass", "setUpModule", "asyncSetUp",
          "setup_method", "setup_class", "setup_module", "setup_function"}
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


def _marker(expr: ast.expr, aliases: dict[str, str], conditional: bool = False, *,
            runtime: bool = False) -> Signal | None:
    call = expr if isinstance(expr, ast.Call) else None
    full = resolve(call.func if call else expr, aliases)
    method = full.split(".")[-1]
    if method not in {"skip", "skipIf", "skipif", "skipUnless", "skipTest", "SkipTest", "xfail", "expectedFailure"}:
        return None
    # Constructing a decorator is not an executable skip. Decorators and pytestmark
    # assignments are checked at their definition site by _decorators and _settings.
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


def _decorators(node: Definition, aliases: dict[str, str], existing: bool) -> list[Signal]:
    signals: list[Signal] = []
    opaque: list[tuple[str, str]] = []
    outer = True
    is_class = isinstance(node, ast.ClassDef)
    for decorator in node.decorator_list:
        call = decorator if isinstance(decorator, ast.Call) else None
        full = resolve(call.func if call else decorator, aliases)
        if signal := _marker(decorator, aliases):
            signals.append(signal)
            outer = False
        elif full in {"unittest.skipIf", "unittest.skipUnless", "pytest.mark.skipif", "pytest.mark.xfail"}:
            # Inactive skip/xfail decorators return the wrapped object unchanged.
            continue
        elif call and full == "pytest.mark.parametrize":
            if len(call.args) >= 2 and isinstance(call.args[1], (ast.Tuple, ast.List)) and not call.args[1].elts:
                signals.append(Signal("collection_excluded", decorator.lineno, "매개변수 테스트 입력이 비어 있음"))
            outer = False
        elif outer and not call and full in (CLASS_DESCRIPTORS if is_class else DESCRIPTORS):
            signals.append(Signal("collection_excluded", decorator.lineno,
                                  "테스트 클래스를 수집 불가능한 디스크립터로 바꿈" if is_class else
                                  "테스트를 호출 불가능한 속성으로 바꿈"))
            outer = False
        elif not is_class and outer and not call and full in {"staticmethod", "builtins.staticmethod"}:
            # @staticmethod passes through an inner @property descriptor on class attribute lookup.
            if existing:
                opaque.append((full, shape(decorator)))
        else:
            outer = False
            if existing:
                opaque.append((full, shape(decorator)))
    if opaque and not any(s.kind == "collection_excluded" and not s.review for s in signals):
        signals.append(Signal("test_decorator_changed", node.decorator_list[0].lineno,
                              "데코레이터 변경 후 테스트의 수집·호출 여부 검토 필요", True, repr(opaque)))
    return signals


def _settings(scope: ast.Module | Definition, inherited: dict[str, str],
              resolved: dict[str, str]) -> list[Signal]:
    signals = list(rebindings(scope, inherited)) if isinstance(scope, (ast.Module, ast.ClassDef)) else []
    for stmt, guard in executed_statements(scope.body):
        if isinstance(stmt, _FUNCTIONS):
            if stmt.name in COLLECTION_HOOKS:
                signals.append(Signal("collection_hook_changed", stmt.lineno, "테스트 수집 훅 변경", True, shape(stmt)))
            if stmt.name in _SETUP:
                signals.extend(_body(stmt.body, resolved).signals)
        if not isinstance(stmt, (ast.Assign, ast.AnnAssign)) or stmt.value is None:
            continue
        roots = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        for target, item in (pair for root in roots for pair in unpack_targets(root, stmt.value)):
            key = target.attr if isinstance(target, ast.Attribute) else name(target).split(".")[-1]
            detail = guard + shape(stmt)
            if key in COLLECTION_ATTRS and item is not None:
                value = truth(item)
                if value is None or value == (key != "__test__"):
                    signals.append(Signal("collection_excluded", stmt.lineno, "수집 제외·건너뛰기 속성 설정",
                                          value is None or bool(guard), detail))
            if key in ("collect_ignore", "collect_ignore_glob"):
                signals.append(Signal("collection_excluded", stmt.lineno, "수집 제외 목록 변경", True, detail))
            if key == "pytestmark" and item is not None:
                marks = item.elts if isinstance(item, (ast.List, ast.Tuple)) else [item]
                for mark in marks:
                    if signal := _marker(mark, resolved):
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


def _logic(node: Function) -> list[ast.stmt]:
    body = node.body[1:] if ast.get_docstring(node, clean=False) is not None else node.body
    if body and isinstance(body[-1], ast.Return) and body[-1].value is None:
        body = body[:-1]
    return body


def _unchanged_inputs(old: Function, new: Function, changed: frozenset[str], context: Context,
                      owner: ast.ClassDef | None, before: ast.ClassDef | None) -> bool:
    if shape(old.args) != shape(new.args) or not preserves_logic(_logic(old), _logic(new), changed):
        return False
    # An added assertion can call a function that changes what the original ones read.
    return shape(old) == shape(new) or not (
        context.after.uses(new, owner).keys() - context.before.uses(old, before).keys())


def _bound(nodes: list[ast.stmt]) -> set[str]:
    """Every name that these statements make local to the function."""
    names = {n.id for s in nodes for n in ast.walk(s) if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load)}
    for node in (n for s in nodes for n in ast.walk(s)):
        if isinstance(node, (ast.ClassDef, *_FUNCTIONS)):
            names.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update((a.asname or a.name).split(".")[0] for a in node.names)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            names.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            names.add(node.rest)
    return names


def _only_extended(old: Function, new: Function, changed: frozenset[str], context: Context,
                   owner: ast.ClassDef | None) -> bool:
    """New statements after all of the original ones cannot change the outcome of the original checks."""
    before, after = _logic(old), _logic(new)
    if shape(old.args) != shape(new.args):
        return False
    size = next((n for n in range(len(before), len(after)) if preserves_logic(before, after[:n], changed)), None)
    if size is None:
        return False
    tail = after[size:]
    if any(isinstance(n, (ast.Yield, ast.YieldFrom, ast.Global, ast.Nonlocal)) for s in tail for n in ast.walk(s)):
        return False  # yield turns the test into a generator that never runs
    local = _bound(before) | {n.arg for n in ast.walk(old.args) if isinstance(n, ast.arg)}
    loaded = {n.id for s in before for n in ast.walk(s) if isinstance(n, ast.Name)}
    if _bound(tail) & (loaded - local):
        return False  # a global that the original checks read would become an unbound local
    return not any(context.after.test_writes(new, owner, tail))


def _autouse_fixture(node: Definition, aliases: dict[str, str]) -> bool:
    if not isinstance(node, _FUNCTIONS):
        return False
    for decorator in node.decorator_list:
        if not isinstance(decorator, ast.Call):
            continue
        if resolve(decorator.func, aliases) != "pytest.fixture":
            continue
        for kw in decorator.keywords:
            if kw.arg == "autouse" and truth(kw.value) is not False:
                return True
    return False


@dataclass
class Context:
    """Both versions of one file, and what its pre-existing tests depend on."""

    reach: Reach
    before: Module
    after: Module
    existing: bool
    added: list[tuple[ast.ClassDef | None, Function]] = field(default_factory=list)  # new tests and teardown code

    @classmethod
    def of(cls, old: ast.Module, new: ast.Module, first: Files, last: Files, old_path: str, path: str) -> Context:
        reach = Reach.of(old)
        names = first.project
        reach.external |= {names.origin(names.absolute(p, old_path)) for p in reach.external}
        before = Module(old, reach, first, old_path)
        for entry in before.entries:
            reach.add([e.node for e in entry.effects] if hasattr(entry.stmt, "body") else [entry.stmt])
        return cls(reach, before, Module(new, reach, last, path),
                   any(_test(s) for s, _ in executed_statements(old.body) if isinstance(s, (ast.ClassDef, *_FUNCTIONS))))


def _reads(scope: ast.Module | ast.ClassDef) -> set[str]:
    """One hop from the original tests and setup to a global, base, or class binding."""
    reads: set[str] = set()
    groups = [scope, *(c for c in scope.body if isinstance(c, ast.ClassDef) and class_test(c))]
    for group in groups:
        bases = [name(b) for b in group.bases if name(b)] if isinstance(group, ast.ClassDef) else []
        for fn in group.body:
            if not isinstance(fn, _FUNCTIONS) or not (fn.name.startswith("test") or fn.name in _SETUP):
                continue
            local = {n.arg for n in ast.walk(fn.args) if isinstance(n, ast.arg)}
            local.update(n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
            for node in ast.walk(fn):
                if not isinstance(node, (ast.Name, ast.Attribute)) or not isinstance(node.ctx, ast.Load):
                    continue
                key = name(node)
                root, dot, rest = key.partition(".")
                if root in {"self", "cls"} and dot and isinstance(group, ast.ClassDef):
                    if group is scope:
                        reads.add(rest)
                    else:
                        reads.add(f"{group.name}.{rest}")
                        for base in bases:
                            reads.add(f"{base}.{rest}")
                elif root and root not in local:
                    reads.add(key)
    return reads


def _shared_inputs(old: ast.Module | ast.ClassDef, new: ast.Module | ast.ClassDef,
                   left: dict[str, Definition], right: dict[str, Definition],
                   prior: dict[str, str], current: dict[str, str],
                   prior_at: dict[int, dict[str, str]], current_at: dict[int, dict[str, str]],
                   prior_final: dict[str, str], current_final: dict[str, str],
                   old_path: str, path: str, out: Findings, context: Context, symbols: frozenset[str]) -> None:
    owner = new if isinstance(new, ast.ClassDef) else None
    used = context.reach.members.get(old.name) if isinstance(old, ast.ClassDef) else context.reach.keys
    if not any(_test(item) for item in left.values()) and not (isinstance(old, ast.ClassDef) and used is not None):
        return
    teardown = TEARDOWN if owner else MODULE_TEARDOWN
    hooks = set((CLASS_HOOKS if owner else MODULE_HOOKS) - teardown)
    hooks |= {k for k, v in left.items() if _autouse_fixture(v, prior_at.get(id(v), prior_final))}
    hooks |= {k for k, v in right.items() if _autouse_fixture(v, current_at.get(id(v), current_final))}
    for key in sorted((hooks | teardown) & (left.keys() | right.keys())):
        first, last = left.get(key), right.get(key)
        if (isinstance(first, _FUNCTIONS) and isinstance(last, _FUNCTIONS) and type(first) is type(last)
                and preserves_logic(first.decorator_list, last.decorator_list)
                and _unchanged_inputs(first, last, symbols, context, owner, old if isinstance(old, ast.ClassDef) else None)):
            continue
        if key in teardown:  # runs after a check. It matters when it changes what a later test reads
            if isinstance(last, _FUNCTIONS):
                context.added.append((owner, last))
            continue
        changed = last or left[key]
        out.add("test_setup_changed", "기존 테스트의 공통 준비·실행 단계가 달라짐", path if last else old_path,
                changed.lineno, severity=Severity.REVIEW, before=last is None)
    first_hooks, last_hooks = hook_bindings(old), hook_bindings(new)
    for source, other, before in ((last_hooks, first_hooks, False), (first_hooks, last_hooks, True)):
        counts = Counter((k, s) for k, s, _ in other)
        for key, text, line in source:
            if counts[key, text] > 0:
                counts[key, text] -= 1
                continue
            hook = key in COLLECTION_HOOKS
            out.add("collection_hook_changed" if hook else "test_setup_changed",
                    "테스트 수집 훅을 대입·가져오기로 바꿈" if hook else "공통 준비·실행 단계를 대입·조건부 정의로 바꿈",
                    old_path if before else path, line, severity=Severity.REVIEW, before=before)
    reads = _reads(old) | (used or set())
    for prev, node in zip_longest(sources(old, reads, prior), sources(new, reads, current)):
        if prev and node and prev[0] == node[0]:
            continue
        source_at = node or prev
        if source_at:
            out.add("test_input_changed", "기존 테스트가 참조하는 가져오기·값·도우미 정의가 달라짐",
                    path if node else old_path, source_at[1], severity=Severity.REVIEW, before=node is None)
        break


def _bases(old: ast.Module, new: ast.Module, prior: dict[str, str], current: dict[str, str],
           old_path: str, path: str, out: Findings, context: Context) -> None:
    """Mixins and other in-file base classes that are not collected as test classes themselves."""
    for key in sorted(context.reach.members):
        first = context.before.index.classes.get(key)
        if first is None or class_test(first):
            continue
        last = context.after.index.classes.get(key)
        if last is None:
            last = copy.copy(first)
            last.body = []
        first_at, first_final = scope_bindings(first, prior)
        last_at, last_final = scope_bindings(last, current)
        _shared_inputs(first, last, _members(first), _members(last), prior, current, first_at, last_at,
                       first_final, last_final, old_path, path, out, context, changed_symbols(old, new))


def _executed(context: Context, old_path: str, path: str, out: Findings, start: int) -> None:
    """Report executed code that has no known harmless form and that no specific rule has explained."""
    def lines(before: bool) -> set[int]:
        side = "before" if before else "after"
        return {f.line for f in out.items[start:] if f.side == side and f.line}

    def report(line: int, before: bool = False) -> None:
        out.add("import_effect_changed", "가져올 때 실행되는 코드의 영향을 확정할 수 없음",
                old_path if before else path, line, severity=Severity.REVIEW, before=before)

    # _members only pairs unconditional definitions. A test inside if or try is compared as a whole.
    def conditional(scope: ast.Module | ast.ClassDef) -> list[tuple[str, int]]:
        plain = {id(s) for s in scope.body}
        found = []
        for stmt, _ in executed_statements(scope.body):
            if id(stmt) in plain and isinstance(stmt, ast.ClassDef):
                found.extend(conditional(stmt))
            elif id(stmt) not in plain and isinstance(stmt, (ast.ClassDef, *_FUNCTIONS)) and _test(stmt):
                found.append((shape(stmt), stmt.lineno))
        return found

    kept = Counter(key for key, _ in conditional(context.after.index.module))
    for key, line in conditional(context.before.index.module):
        kept[key] -= 1
        if kept[key] < 0 and line not in lines(True):
            out.add("test_logic_changed", "조건 안에 정의된 기존 테스트가 달라지거나 사라짐", old_path, line,
                    severity=Severity.REVIEW, before=True)
    known = {e.key for e in context.before.entries if e.decorator}
    first = [e for e in context.before.entries if not e.decorator]
    last = [e for e in context.after.entries if not e.decorator]
    counts = Counter(e.key for e in first)
    added = [e for e in context.after.entries if e.decorator and e.key not in known]
    for entry in last:
        counts[entry.key] -= 1
        if counts[entry.key] < 0:
            added.append(entry)
    for entry in added:
        # A file without earlier tests can only affect the tests of other files.
        if (context.existing or any(e.shared for e in entry.effects)) and not entry.lines() & lines(False):
            report(entry.stmt.lineno)
    if context.existing and not added:
        moved = next((b for a, b in zip_longest(first, last) if a and b and a.key != b.key), None)
        removed = next((e for e in first if counts[e.key] > 0), None)
        if removed and not removed.lines() & lines(True):
            report(removed.stmt.lineno, True)
        elif moved and not removed and not moved.lines() & lines(False):
            report(moved.stmt.lineno)
    if context.existing and first and len(out.items) == start:
        # The same statements can do something else when a value that they use is made in another way.
        old, new = rows(context.before.index.module), rows(context.after.index.module)
        if program(old, [e.stmt for e in context.before.entries]) != program(new, [e.stmt for e in context.after.entries]):
            report(first[0].stmt.lineno, True)
    for owner, node in context.added:
        for line, slots in context.after.test_writes(node, owner).items():
            if line in context.after.limited:
                out.add("analysis_limited", "분석 한계에 도달해 새 테스트·정리 코드의 영향을 확정하지 못함", path, line,
                        severity=Severity.REVIEW)
            elif line not in lines(False):
                out.add("test_input_changed", f"새 테스트·정리 코드가 다른 테스트와 공유하는 객체를 바꿈{_cause(slots)}",
                        path, line, severity=Severity.REVIEW)


def _cause(slots: set[str]) -> str:
    """What is changed, by name. Findings with the same cause belong together. Any other text of the source stays out."""
    names = {slot.split(f".{ITEMS}")[0] for slot in slots}
    shown = sorted(n for n in names if len(n) < 120 and all(p.isidentifier() for p in n.split(".")))
    more = len(names) - len(shown[:3])
    unnamed = "이름을 확정할 수 없는 대상"
    return f": {', '.join(shown[:3])}{f' 외 {more}개' if more else ''}" if shown else f": {unnamed}"


def _parameters(node: Definition, aliases: dict[str, str]) -> list[str]:
    return [shape(mark) for mark in node.decorator_list if isinstance(mark, ast.Call)
            and resolve(mark.func, aliases) == "pytest.mark.parametrize"]


def _unittest(node: ast.ClassDef, aliases: dict[str, str]) -> bool:
    for base in node.bases:
        resolved = resolve(base, aliases)
        if resolved.endswith("TestCase") and not resolved.startswith("<local>.unittest."):
            return True
    return False


def _has_stdlib_testcase(node: ast.ClassDef, aliases: dict[str, str]) -> bool:
    return any(resolve(b, aliases).startswith("unittest.") and resolve(b, aliases).endswith("TestCase")
               for b in node.bases)


def _members(scope: ast.Module | ast.ClassDef) -> dict[str, Definition]:
    members: dict[str, Definition] = {}
    for node in scope.body:
        if isinstance(node, (ast.ClassDef, *_FUNCTIONS)):
            members[node.name] = node
    return members


def _test(node: Definition) -> bool:
    return class_test(node) if isinstance(node, ast.ClassDef) else node.name.startswith("test")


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
           prior: dict[str, str], current: dict[str, str], out: Findings, context: Context,
           changed: frozenset[str] = frozenset()) -> None:
    prior_at, prior_final = scope_bindings(old, prior)
    current_at, current_final = scope_bindings(new, current)
    scoped_changed = changed | changed_symbols(old, new)
    owner = new if isinstance(new, ast.ClassDef) else None
    if owner is not None:
        for base in context.after.index.mro(owner)[1:]:
            earlier = context.before.index.classes.get(base.name) or ast.Module(body=[], type_ignores=[])
            scoped_changed |= changed_symbols(earlier, base)
    _signals(_settings(old, prior, prior_final), _settings(new, current, current_final), path, out)
    _signals(_body(old.body, prior_final).signals, _body(new.body, current_final).signals, path, out)
    left = _members(old)
    right = _members(new)
    _shared_inputs(old, new, left, right, prior, current, prior_at, current_at,
                   prior_final, current_final, old_path, path, out, context, scoped_changed)
    for previous, node in _pairs(left, right, old_path, path, out):
        prev_aliases = prior_at.get(id(previous), prior_final) if previous else prior_final
        curr_aliases = current_at.get(id(node), current_final)
        _signals(_decorators(previous, prev_aliases, True) if previous else [],
                 _decorators(node, curr_aliases, previous is not None), path, out)
        if (previous and (params := _parameters(previous, prev_aliases))
                and params != _parameters(node, curr_aliases)):
            out.add("collection_changed", "기존 매개변수 테스트의 수집 입력이 달라짐",
                    path, node.lineno, severity=Severity.REVIEW)
        if isinstance(node, ast.ClassDef):
            cls = previous if isinstance(previous, ast.ClassDef) else None
            excluded = False
            if cls and ((cls.name.startswith("Test") and not node.name.startswith("Test")
                         and not _unittest(cls, prev_aliases))
                        or (_unittest(cls, prev_aliases) and not _unittest(node, curr_aliases))
                        or (_has_stdlib_testcase(cls, prev_aliases)
                            and not _has_stdlib_testcase(node, curr_aliases))):
                out.add("collection_excluded", "테스트 클래스의 이름 또는 TestCase 상속 조건이 사라짐",
                        path, node.lineno)
                excluded = True
            if cls and not excluded and (
                [resolve(b, prev_aliases) or shape(b) for b in cls.bases]
                != [resolve(b, curr_aliases) or shape(b) for b in node.bases]
                or [shape(k) for k in cls.keywords] != [shape(k) for k in node.keywords]
            ):
                out.add("collection_changed", "기존 테스트 클래스의 상속 또는 메타클래스 정의가 달라짐",
                        path, node.lineno, severity=Severity.REVIEW)
            if (cls and not _unittest(node, curr_aliases)
                    and not any(isinstance(n, _FUNCTIONS) and n.name == "__init__" for n in cls.body)
                    and any(isinstance(n, _FUNCTIONS) and n.name == "__init__" for n in node.body)):
                out.add("collection_excluded", "pytest 테스트 클래스에 생성자가 추가됨", path,
                        node.lineno, severity=Severity.REVIEW)
            if cls is None:
                context.added.extend((node, f) for f in node.body if isinstance(f, _FUNCTIONS) and f.name in CLASS_HOOKS)
            _scope(cls or ast.Module(body=[], type_ignores=[]), node, old_path, path,
                   prev_aliases, curr_aliases, out, context, scoped_changed)
        else:
            start = len(out.items)
            before = _body(previous.body, prior_final, test=True) if previous else Body()
            after = _body(node.body, current_final, test=True)
            _signals(_settings(previous, prior_final, prior_final) if previous else [],
                     _settings(node, current_final, current_final), path, out)
            _signals(before.signals, after.signals, path, out)
            compare_assertions(before.assertions, after.assertions, old_path, path, out)
            if previous is None:
                context.added.append((owner, node))
            elif (len(out.items) == start
                    and not _unchanged_inputs(previous, node, scoped_changed, context, owner,
                                              old if isinstance(old, ast.ClassDef) else None)
                    and not _only_extended(previous, node, scoped_changed, context, owner)):
                out.add("test_logic_changed", "기존 단언의 입력·실행 순서 또는 제어 흐름 검토 필요", path,
                        node.lineno, severity=Severity.REVIEW)


def _discoverable(path: str, tree: Tree) -> bool:
    """The built-in unittest discover -s tests needs packages below its start directory."""
    parts = path.split("/")
    return (parts[0] == "tests" and parts[-1].startswith("test") and parts[-1][:-3].isidentifier()
            and all("/".join(parts[:i]) + "/__init__.py" in tree for i in range(2, len(parts))))


def _support(old_path: str, path: str, first: Files, last: Files, out: Findings) -> None:
    """A module next to the tests that is not collected. Tests can depend on it without any change of their own."""
    if last.module(path) is None:
        out.add("import_effect_changed", "테스트 보조 모듈을 해석할 수 없음", path, severity=Severity.REVIEW)
        return
    for line, slots in sorted(last.loaded(path, old_path).items()):
        out.add("import_effect_changed", f"테스트 보조 모듈이 가져올 때 다른 모듈의 상태를 바꿈{_cause(slots)}", path, line,
                severity=Severity.REVIEW)
    if first.project.readable(old_path):
        _definitions(old_path, path, first, last, out)


def _definitions(old_path: str, path: str, first: Files, last: Files, out: Findings, only: set[str] | None = None) -> None:
    """Other tests can depend on what this module already defined. only holds the names that they import."""
    old, new, module = first.rows(old_path), last.rows(path), last.module(path)
    changed = altered(old, new, only)
    if changed:
        lines = [line for line in changed.values() if line]
        out.add("test_input_changed", f"다른 테스트가 쓸 수 있는 기존 정의 {len(changed)}개가 달라지거나 사라짐: {', '.join([*changed][:5])}",
                path if lines else old_path, min(lines) if lines else next(
                    (s.lineno for s, _ in old if set(defines(s)) & changed.keys()), None), severity=Severity.REVIEW, before=not lines)
    elif only is None and module and (line := reordered(old, new, module.harmless)):
        out.add("test_input_changed", "테스트 보조 모듈의 기존 정의가 가져올 때 달라질 수 있음", path, line, severity=Severity.REVIEW)


def inspect_python(change: Change, before: Tree, after: Tree, rules: Rules, out: Findings,
                   files: tuple[Files, Files] | None = None) -> None:
    """files holds what was already read from the two trees."""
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
    if not new_test and path.endswith(".py") and path in after and test_side(path):
        _support(old_path, path, *(files or Files.pair(before, after)), out)
    if not new_test or new is None:
        return
    if old is None or not old_test:
        old = ast.Module(body=[], type_ignores=[])
    start = len(out.items)
    context = Context.of(old, new, *(files or Files.pair(before, after)), old_path, path)
    _scope(old, new, old_path, path, {}, {}, out, context)
    _bases(old, new, scope_bindings(old, {})[1], scope_bindings(new, {})[1], old_path, path, out, context)
    _executed(context, old_path, path, out, start)
    if old_test and old_path in before and len(out.items) == start:
        first, last = files or Files.pair(before, after)
        if names := last.used_from(path):
            _definitions(old_path, path, first, last, out, None if "*" in names else names)
