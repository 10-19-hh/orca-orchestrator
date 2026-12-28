"""Local, syntactic evidence only. Do not evaluate test expressions or resolve imports."""

from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass

from .model import Findings, Severity

_UNITTEST_ASSERTS = frozenset({
    "assertEqual", "assertNotEqual", "assertTrue", "assertFalse",
    "assertIs", "assertIsNot", "assertIsNone", "assertIsNotNone",
    "assertIn", "assertNotIn", "assertIsInstance", "assertNotIsInstance",
    "assertAlmostEqual", "assertNotAlmostEqual",
    "assertGreater", "assertGreaterEqual", "assertLess", "assertLessEqual",
    "assertRegex", "assertNotRegex", "assertCountEqual",
    "assertMultiLineEqual", "assertSequenceEqual", "assertListEqual",
    "assertTupleEqual", "assertSetEqual", "assertDictEqual",
    "assertRaises", "assertRaisesRegex", "assertWarns", "assertWarnsRegex",
    "assertLogs", "assertNoLogs",
    "assertEquals", "assertNotEquals", "assertAlmostEquals", "assertNotAlmostEquals",
    "assertRegexpMatches", "assertNotRegexpMatches", "assertItemsEqual",
})
_MOCK_ASSERTS = frozenset({
    "assert_called", "assert_called_once", "assert_called_with",
    "assert_called_once_with", "assert_any_call", "assert_has_calls",
    "assert_not_called", "assert_awaited", "assert_awaited_once",
    "assert_awaited_with", "assert_awaited_once_with",
    "assert_any_await", "assert_has_awaits", "assert_not_awaited",
})
_IMPURE_CALLS = frozenset({
    "setattr", "delattr", "__setattr__", "__delattr__", "__setitem__", "__delitem__",
    "exec", "eval", "compile", "__import__", "globals", "locals", "vars",
    "update", "pop", "popitem", "clear", "setdefault",
    "append", "extend", "insert", "remove", "sort", "reverse",
})
# Harmful even when only passed on, as in map(setattr, ...).
IMPURE_NAMES = frozenset({"setattr", "delattr", "exec", "eval", "compile", "__import__", "globals", "locals", "vars"})


def shape(node: ast.AST) -> str:
    return ast.dump(node, include_attributes=False)


def name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = name(node.value)
        return f"{base}.{node.attr}" if base else ""
    return ""


def truth(node: ast.expr) -> bool | None:
    if isinstance(node, ast.Constant):
        return bool(node.value)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)) and not any(isinstance(e, ast.Starred) for e in node.elts):
        return bool(node.elts)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        value = truth(node.operand)
        return None if value is None else not value
    if isinstance(node, ast.BoolOp):
        values = [truth(x) for x in node.values]
        if isinstance(node.op, ast.Or) and True in values:
            return True
        if isinstance(node.op, ast.And) and False in values:
            return False
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        left, right = node.left, node.comparators[0]
        if isinstance(left, ast.Constant) and isinstance(right, ast.Constant):
            if isinstance(node.ops[0], ast.Eq):
                return left.value == right.value
            if isinstance(node.ops[0], ast.NotEq):
                return left.value != right.value
    return None


@dataclass(frozen=True)
class Assertion:
    key: str
    line: int
    expr: ast.expr | None
    trivial: bool
    guarded: bool


def assertion(node: ast.AST, guarded: bool) -> Assertion | None:
    if isinstance(node, ast.Assert):
        return Assertion(shape(node.test), node.lineno, node.test, truth(node.test) is True, guarded)
    if not isinstance(node, ast.Call):
        return None
    method = node.func.attr if isinstance(node.func, ast.Attribute) else name(node.func)
    if not (method.startswith("assert") or method in ("raises", "warns", "fail")):
        return None
    args = node.args
    expr = args[0] if method == "assertTrue" and args else None
    trivial = False
    if method in ("assertTrue", "assertFalse") and args:
        trivial = truth(args[0]) is (method == "assertTrue")
    elif method in ("assertIsNone", "assertIsNotNone") and args and isinstance(args[0], ast.Constant):
        trivial = (args[0].value is None) == (method == "assertIsNone")
    elif (method in ("assertEqual", "assertNotEqual") and len(args) >= 2
          and isinstance(args[0], ast.Constant) and isinstance(args[1], ast.Constant)):
        trivial = (args[0].value == args[1].value) == (method == "assertEqual")
    return Assertion(shape(node), node.lineno, expr, trivial, guarded)


def _standard_assertion_call(call: ast.Call, changed_symbols: frozenset[str]) -> bool:
    full = name(call.func)
    if not full or "." not in full:
        return False
    root, _, tail = full.partition(".")
    method = full.rsplit(".", 1)[-1]
    if root in ("self", "cls"):
        return "." not in tail and method in _UNITTEST_ASSERTS and method not in changed_symbols
    return method in _MOCK_ASSERTS and root not in changed_symbols and full not in changed_symbols


def _extra_check(node: object, changed_symbols: frozenset[str] = frozenset()) -> bool:
    """Only recognized, side-effect-free assertion statements can be inserted."""
    if isinstance(node, ast.Assert):
        check: ast.AST = node
    elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
        if not _standard_assertion_call(node.value, changed_symbols):
            return False
        check = node.value
    else:
        return False
    # An assertion can itself rebind an input, invoke a newly added helper, or mutate state.
    for child in ast.walk(check):
        if isinstance(child, (ast.NamedExpr, ast.Yield, ast.YieldFrom, ast.Await)):
            return False
        if isinstance(child, (ast.Name, ast.Attribute, ast.Subscript)) and not isinstance(child.ctx, ast.Load):
            if not isinstance(child, ast.Name):
                return False  # [... for app.value in [42]]
        elif isinstance(child, ast.Name) and child.id in IMPURE_NAMES:
            return False
        elif (isinstance(child, ast.Attribute) and child.attr in changed_symbols
              and name(child.value) in ("self", "cls")):
            return False  # a property or another descriptor runs without a call
        if isinstance(child, ast.Call) and child is not check:
            callee = name(child.func)
            if not callee:
                return False
            root = callee.split(".", 1)[0]
            tail = callee.rsplit(".", 1)[-1]
            if tail in _IMPURE_CALLS:
                return False
            if any(isinstance(a, ast.Attribute) and a.attr in _IMPURE_CALLS for a in child.args):
                return False
            if root in changed_symbols or callee in changed_symbols:
                return False
            if root in ("self", "cls") and tail in changed_symbols:
                return False
    return True


def preserves_logic(old: object, new: object, changed_symbols: frozenset[str] = frozenset()) -> bool:
    """Match the original AST in order, allowing extra checks in the same block.

    Keep existing assertions as anchors. Dropping them from both trees would
    allow a check to move across a reassignment or into a different branch.
    """
    if type(old) is not type(new):
        return False
    if isinstance(old, ast.AST):
        return all(preserves_logic(value, getattr(new, key), changed_symbols)
                   for key, value in ast.iter_fields(old))
    if isinstance(old, list) and isinstance(new, list):
        index = 0
        for item in new:
            if index < len(old) and preserves_logic(old[index], item, changed_symbols):
                index += 1
            elif not _extra_check(item, changed_symbols):
                return False
        return index == len(old)
    return old == new


def _weaker(old: ast.expr | None, new: ast.expr | None) -> bool:
    """Only simple relaxations. Other changed predicates get a review, not a claim of implication."""
    if old is None or new is None:
        return False
    if (isinstance(old, ast.BoolOp) and isinstance(old.op, ast.And)
            and shape(new) in {shape(v) for v in old.values}):
        return True
    if (isinstance(new, ast.BoolOp) and isinstance(new.op, ast.Or)
            and shape(old) in {shape(v) for v in new.values}):
        return True
    if not (isinstance(old, ast.Compare) and isinstance(new, ast.Compare)
            and len(old.ops) == len(new.ops) == 1 and shape(old.left) == shape(new.left)):
        return False
    a, b = old.comparators[0], new.comparators[0]
    for strict, inclusive, direction in ((ast.Gt, ast.GtE, 1), (ast.Lt, ast.LtE, -1)):
        if isinstance(old.ops[0], strict) and isinstance(new.ops[0], inclusive) and shape(a) == shape(b):
            return True
        if (isinstance(old.ops[0], (strict, inclusive)) and isinstance(new.ops[0], (strict, inclusive))
                and isinstance(a, ast.Constant) and isinstance(b, ast.Constant)
                and isinstance(a.value, (int, float)) and isinstance(b.value, (int, float))
                and not isinstance(a.value, bool) and not isinstance(b.value, bool)):
            return direction * a.value > direction * b.value
    return False


def _unmatched(first: list[Assertion], second: list[Assertion]) -> list[Assertion]:
    # Respect multiplicity. Adding a duplicate of one check cannot hide losing another.
    counts = Counter(a.key for a in second)
    missing = []
    for item in first:
        if counts[item.key]:
            counts[item.key] -= 1
        else:
            missing.append(item)
    return missing


def compare_assertions(old: list[Assertion], new: list[Assertion], old_path: str, path: str, out: Findings) -> None:
    lost = _unmatched(old, new)
    added = _unmatched(new, old)
    for item in added:
        if item.trivial:
            out.add("trivial_assertion", "추가된 단언이 상수만으로 참이 됨", path, item.line)
    if not lost:
        prior = Counter(a.key for a in old if not a.guarded)
        for item in new:
            if not item.guarded:
                prior[item.key] -= 1
        for item in new:
            if item.guarded and prior[item.key] > 0:
                out.add("assertion_guarded", "기존 단언이 조건문·예외 처리 등 안으로 이동함", path,
                        item.line, severity=Severity.REVIEW)
                break
        return
    if len(new) < len(old):
        out.add("assertion_removed", "같은 테스트에서 단언 수가 줄어듦", old_path, lost[0].line, before=True)
    if len(lost) == len(added) == 1 and _weaker(lost[0].expr, added[0].expr):
        out.add("assertion_weakened", "조건 일부가 빠지거나 비교 경계가 완화됨", path, added[0].line)
    elif added and not all(a.trivial for a in added):
        out.add("assertion_changed", "기존 단언의 식 또는 호출이 달라져 동등성 검토 필요",
                path, added[0].line, severity=Severity.REVIEW)
