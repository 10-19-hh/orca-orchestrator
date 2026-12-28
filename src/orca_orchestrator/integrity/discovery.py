"""Static Python bindings that affect discovery. Never evaluate a descriptor or a call."""

from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass

from .assertions import name, shape, truth

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
DESCRIPTORS = {"property", "builtins.property", "functools.cached_property"}
CLASS_DESCRIPTORS = DESCRIPTORS | {"staticmethod", "builtins.staticmethod", "classmethod", "builtins.classmethod"}
COLLECTION_ATTRS = {"__test__", "__unittest_skip__", "__unittest_expecting_failure__"}
_KNOWN_ALIAS_ROOTS = ("unittest.", "pytest.", "functools.", "builtins.")
_KNOWN_ALIAS_NAMES = CLASS_DESCRIPTORS | {"setattr", "delattr", "builtins.setattr", "builtins.delattr"}
_LOADER_NAMES = {"unittest.TestLoader", "unittest.defaultTestLoader",
                 "unittest.loader.TestLoader", "unittest.loader.defaultTestLoader"}
_NONCALLABLE_LITERALS = (ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set)


@dataclass(frozen=True)
class Signal:
    kind: str
    line: int
    reason: str
    review: bool = False
    detail: str = ""  # For matching only. Never include candidate expressions in a report.


def imported_names(node: ast.Import | ast.ImportFrom) -> Iterator[tuple[str, str]]:
    for item in node.names:
        if isinstance(node, ast.ImportFrom):
            prefix = "." * node.level + (f"{node.module}." if node.module else "")
            yield item.asname or item.name, f"{prefix}{item.name}"
        else:
            root = item.name.split(".")[0]
            yield item.asname or root, item.name if item.asname else root


def imported_paths(node: ast.Import | ast.ImportFrom) -> Iterator[str]:
    """What the statement runs. import a.b binds a, but it runs a.b too."""
    yield from (item.name for item in node.names) if isinstance(node, ast.Import) else (p for _, p in imported_names(node))


def resolve(expr: ast.expr, aliases: dict[str, str]) -> str:
    first, dot, rest = name(expr).partition(".")
    return aliases.get(first, first) + dot + rest


def class_test(node: ast.ClassDef) -> bool:
    return (node.name.startswith("Test") or any(name(b).endswith("TestCase") for b in node.bases)
            or any(isinstance(f, _FUNCTIONS) and f.name.startswith("test") for f in node.body))


def _update_aliases(stmt: ast.stmt, aliases: dict[str, str]) -> None:
    if isinstance(stmt, (ast.Import, ast.ImportFrom)):
        aliases.update(imported_names(stmt))
    elif isinstance(stmt, (ast.ClassDef, *_FUNCTIONS)):
        aliases[stmt.name] = "<local>." + stmt.name
    elif isinstance(stmt, (ast.Assign, ast.AnnAssign)) and stmt.value is not None:
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        for root in targets:
            for target, item in unpack_targets(root, stmt.value):
                if not isinstance(target, ast.Name):
                    continue
                if isinstance(item, (ast.Name, ast.Attribute)):
                    resolved = resolve(item, aliases)
                    if (resolved and not resolved.startswith("<local>.")
                            and (resolved in _KNOWN_ALIAS_NAMES or resolved.startswith(_KNOWN_ALIAS_ROOTS))):
                        aliases[target.id] = resolved
                        continue
                aliases[target.id] = "<local>." + target.id
    elif isinstance(stmt, ast.Delete):
        for root in stmt.targets:
            for target, _ in unpack_targets(root, None):
                if isinstance(target, ast.Name):
                    aliases.pop(target.id, None)


def scope_bindings(scope: ast.Module | ast.ClassDef,
                   inherited: dict[str, str]) -> tuple[dict[int, dict[str, str]], dict[str, str]]:
    """Track import/local aliases in execution order for each top-level statement."""
    aliases = inherited.copy()
    at_stmt: dict[int, dict[str, str]] = {}
    for stmt in scope.body:
        at_stmt[id(stmt)] = aliases.copy()
        if isinstance(stmt, ast.If):
            value = truth(stmt.test)
            branch = stmt.body if value is True else (stmt.orelse if value is False else ())
            for child in branch:
                _update_aliases(child, aliases)
        else:
            _update_aliases(stmt, aliases)
    return at_stmt, aliases


def executed_statements(body: list[ast.stmt], guard: str = "") -> Iterator[tuple[ast.stmt, str]]:
    """Yield every executed statement header and leaf with its control-flow guard."""
    for stmt in body:
        if isinstance(stmt, ast.If):
            yield stmt, guard
            value = truth(stmt.test)
            if value is not False:
                yield from executed_statements(stmt.body, guard if value else guard + "if:" + shape(stmt.test))
            if value is not True:
                yield from executed_statements(stmt.orelse, guard if value is False else guard + "else:" + shape(stmt.test))
        elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try, ast.TryStar)):
            yield stmt, guard
            yield from executed_statements(stmt.body, guard + type(stmt).__name__)
            if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While, ast.Try, ast.TryStar)):
                yield from executed_statements(stmt.orelse, guard + "else")
            if isinstance(stmt, (ast.Try, ast.TryStar)):
                for handler in stmt.handlers:
                    yield from executed_statements(handler.body, guard + "except")
                yield from executed_statements(stmt.finalbody, guard + "finally")
        elif isinstance(stmt, ast.Match):
            yield stmt, guard
            for case in stmt.cases:
                yield from executed_statements(case.body, guard + shape(case.pattern))
        else:
            yield stmt, guard


def _header_exprs(stmt: ast.stmt) -> Iterator[ast.expr]:
    if isinstance(stmt, (ast.If, ast.While)):
        yield stmt.test
    elif isinstance(stmt, (ast.For, ast.AsyncFor)):
        yield stmt.iter
    elif isinstance(stmt, (ast.With, ast.AsyncWith)):
        for item in stmt.items:
            yield item.context_expr
    elif isinstance(stmt, ast.Match):
        yield stmt.subject
    elif isinstance(stmt, (ast.Try, ast.TryStar)):
        for handler in stmt.handlers:
            if handler.type is not None:
                yield handler.type
    elif isinstance(stmt, (ast.Expr, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Return)):
        if stmt.value is not None:
            yield stmt.value
    elif isinstance(stmt, ast.Assert):
        yield stmt.test
        if stmt.msg is not None:
            yield stmt.msg
    elif isinstance(stmt, ast.Raise):
        if stmt.exc is not None:
            yield stmt.exc
        if stmt.cause is not None:
            yield stmt.cause
    elif isinstance(stmt, ast.Delete):
        yield from stmt.targets


def unpack_targets(target: ast.expr, value: ast.expr | None) -> Iterator[tuple[ast.expr, ast.expr | None]]:
    if isinstance(target, (ast.Tuple, ast.List)):
        paired = isinstance(value, (ast.Tuple, ast.List)) and len(target.elts) == len(value.elts) and not any(
            isinstance(n, ast.Starred) for n in (*target.elts, *value.elts))
        for index, child in enumerate(target.elts):
            item = value.elts[index] if paired and isinstance(value, (ast.Tuple, ast.List)) else value
            yield from unpack_targets(child, item)
    elif isinstance(target, ast.Starred):
        yield target.value, value
    else:
        yield target, value


def _calls(node: ast.AST) -> Iterator[ast.Call]:
    if isinstance(node, (ast.Lambda, ast.GeneratorExp)):
        return
    if isinstance(node, ast.Call):
        yield node
    for child in ast.iter_child_nodes(node):
        yield from _calls(child)


def _walruses(node: ast.AST) -> Iterator[ast.NamedExpr]:
    if isinstance(node, (ast.Lambda, ast.GeneratorExp, ast.ClassDef, *_FUNCTIONS)):
        return
    if isinstance(node, ast.NamedExpr):
        yield node
    for child in ast.iter_child_nodes(node):
        yield from _walruses(child)


def _is_module_self(expr: ast.expr, aliases: dict[str, str], in_class: bool) -> bool:
    return (not in_class and isinstance(expr, ast.Subscript)
            and resolve(expr.value, aliases) == "sys.modules"
            and isinstance(expr.slice, ast.Name) and expr.slice.id == "__name__")


def _is_namespace_dict(expr: ast.expr, aliases: dict[str, str], in_class: bool) -> bool:
    if isinstance(expr, ast.Attribute) and expr.attr == "__dict__":
        return _is_module_self(expr.value, aliases, in_class)
    if not isinstance(expr, ast.Call) or expr.keywords:
        return False
    func = resolve(expr.func, aliases)
    if not expr.args:
        allowed = {"locals", "builtins.locals", "vars", "builtins.vars"}
        if not in_class:
            allowed |= {"globals", "builtins.globals"}
        return func in allowed
    return len(expr.args) == 1 and func in {"vars", "builtins.vars"} and _is_module_self(expr.args[0], aliases, in_class)


def pattern_names(pattern: ast.pattern) -> Iterator[str]:
    if isinstance(pattern, (ast.MatchAs, ast.MatchStar)) and pattern.name:
        yield pattern.name
    for child in ast.iter_child_nodes(pattern):
        if isinstance(child, ast.pattern):
            yield from pattern_names(child)


def _nonempty_noncallable_iter(expr: ast.expr) -> bool:
    return (isinstance(expr, (ast.List, ast.Tuple, ast.Set)) and bool(expr.elts)
            and all(isinstance(e, _NONCALLABLE_LITERALS) for e in expr.elts))


def _is_patch_start(call: ast.Call, aliases: dict[str, str]) -> bool:
    if not (isinstance(call.func, ast.Attribute) and call.func.attr == "start"
            and isinstance(call.func.value, ast.Call)):
        return False
    inner = resolve(call.func.value.func, aliases)
    return inner in {
        "unittest.mock.patch", "unittest.mock.patch.object",
        "unittest.mock.patch.dict", "unittest.mock.patch.multiple",
        "mock.patch", "mock.patch.object", "mock.patch.dict", "mock.patch.multiple",
    }


def _symbol_shapes(scope: ast.Module | ast.ClassDef) -> dict[str, list[str]]:
    shapes: dict[str, list[str]] = defaultdict(list)
    for stmt, guard in executed_statements(scope.body):
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            for key, source in imported_names(stmt):
                shapes[key].append(f"{guard}:import {source}")
        elif isinstance(stmt, (ast.ClassDef, *_FUNCTIONS)):
            shapes[stmt.name].append(f"{guard}:{shape(stmt)}")
        elif isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Delete)):
            targets = stmt.targets if isinstance(stmt, (ast.Assign, ast.Delete)) else [stmt.target]
            value = None if isinstance(stmt, ast.Delete) else stmt.value
            for root in targets:
                for target, _ in unpack_targets(root, value):
                    if isinstance(target, ast.Name):
                        shapes[target.id].append(f"{guard}:{shape(stmt)}")
    return shapes


def changed_symbols(old: ast.Module | ast.ClassDef, new: ast.Module | ast.ClassDef) -> frozenset[str]:
    """Return symbols added or changed in `new` compared with `old`, except plain literals."""
    before = _symbol_shapes(old)
    after = _symbol_shapes(new)
    literals = {t.id for s in new.body if isinstance(s, ast.Assign) and _literal(s.value)
                for t in s.targets if isinstance(t, ast.Name) and len(after[t.id]) == 1}
    return frozenset(key for key, values in after.items() if before.get(key) != values and key not in literals)


def _literal(value: ast.expr) -> bool:
    return all(isinstance(n, (ast.Constant, ast.Tuple, ast.List, ast.Set, ast.Dict, ast.UnaryOp, ast.unaryop,
                              ast.expr_context)) for n in ast.walk(value))


def _resolve_read(key: str, ref_aliases: dict[str, str]) -> str:
    first, dot, rest = key.partition(".")
    return ref_aliases.get(first, first) + dot + rest


def _is_sys_modules(expr: ast.expr, aliases: dict[str, str]) -> bool:
    return resolve(expr, aliases) == "sys.modules"


def _is_sys_path(expr: ast.expr, aliases: dict[str, str]) -> bool:
    return resolve(expr, aliases) in {"sys.path", "sys.meta_path"}


def _module_read_match(key: ast.expr, reads: set[str]) -> bool:
    if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
        return bool(reads)
    mod = key.value
    root = mod.split(".", 1)[0]
    return mod in reads or root in reads or any(r.startswith((f"{mod}.", f"{root}.")) for r in reads)


def _source_writes(stmt: ast.stmt, guard: str, reads: set[str], aliases: dict[str, str],
                   ref_aliases: dict[str, str], in_class: bool, test_classes: set[str]) -> Iterator[tuple[str, int]]:
    for expr in _header_exprs(stmt):
        for walrus in _walruses(expr):
            if isinstance(walrus.target, ast.Name) and walrus.target.id in reads:
                yield f"{guard}:walrus:{shape(walrus)}", stmt.lineno
        for call in _calls(expr):
            if _is_patch_start(call, aliases):
                yield f"{guard}:patch:{shape(call)}", stmt.lineno
                continue
            func = resolve(call.func, aliases)
            op = func.split(".")[-1].strip("_")
            if op in ("setattr", "delattr") and len(call.args) == (3 if op == "setattr" else 2):
                obj = _resolve_read(name(call.args[0]), ref_aliases)
                key = call.args[1]
                if obj and isinstance(key, ast.Constant) and isinstance(key.value, str):
                    if f"{obj}.{key.value}" in reads:
                        yield f"{guard}:attr:{obj}.{key.value}:{shape(call)}", stmt.lineno
                elif obj and obj not in test_classes and any(r == obj or r.startswith(f"{obj}.") for r in reads):
                    yield f"{guard}:attr:{obj}:{shape(call)}", stmt.lineno
            elif isinstance(call.func, ast.Attribute) and _is_sys_modules(call.func.value, aliases):
                method = call.func.attr
                if method in ("pop", "__delitem__", "__setitem__", "setdefault") and call.args:
                    if _module_read_match(call.args[0], reads):
                        yield f"{guard}:sysmod:{shape(call)}", stmt.lineno
                elif method in ("clear", "popitem", "update") and reads:
                    yield f"{guard}:sysmod:{shape(call)}", stmt.lineno
            elif isinstance(call.func, ast.Attribute) and _is_sys_path(call.func.value, aliases):
                if call.func.attr in ("insert", "append", "extend", "pop", "remove", "clear", "__setitem__"):
                    yield f"{guard}:syspath:{shape(call)}", stmt.lineno
            elif isinstance(call.func, ast.Attribute) and _is_namespace_dict(call.func.value, aliases, in_class):
                method = call.func.attr
                if method in ("pop", "__delitem__", "__setitem__") and call.args:
                    arg = call.args[0]
                    if not isinstance(arg, ast.Constant) or arg.value in reads:
                        yield f"{guard}:ns:{shape(call)}", stmt.lineno
                elif method in ("clear", "popitem", "update"):
                    yield f"{guard}:ns:{shape(call)}", stmt.lineno

    if isinstance(stmt, (ast.For, ast.AsyncFor)):
        for target, _ in unpack_targets(stmt.target, None):
            resolved = _resolve_read(name(target), ref_aliases)
            if name(target) in reads or resolved in reads:
                yield f"{guard}:for:{resolved}:{shape(stmt.target)}", stmt.lineno
    elif isinstance(stmt, (ast.With, ast.AsyncWith)):
        for with_item in stmt.items:
            if with_item.optional_vars is not None:
                for target, _ in unpack_targets(with_item.optional_vars, None):
                    resolved = _resolve_read(name(target), ref_aliases)
                    if name(target) in reads or resolved in reads:
                        yield f"{guard}:with:{resolved}:{shape(with_item.optional_vars)}", stmt.lineno
    elif isinstance(stmt, (ast.Try, ast.TryStar)):
        for handler in stmt.handlers:
            if handler.name and handler.name in reads:
                yield f"{guard}:except:{handler.name}", handler.lineno
    elif isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Delete)):
        targets = stmt.targets if isinstance(stmt, (ast.Assign, ast.Delete)) else [stmt.target]
        value = None if isinstance(stmt, ast.Delete) else stmt.value
        matched = False
        for root in targets:
            for target, item in unpack_targets(root, value):
                if isinstance(target, ast.Subscript) and _is_sys_modules(target.value, aliases):
                    if _module_read_match(target.slice, reads):
                        matched = True
                elif isinstance(target, ast.Subscript) and _is_sys_path(target.value, aliases):
                    matched = True
                elif isinstance(target, ast.Subscript) and _is_namespace_dict(target.value, aliases, in_class):
                    sl = target.slice
                    if not isinstance(sl, ast.Constant) or sl.value in reads:
                        matched = True
                elif _is_sys_path(target, aliases):
                    matched = True
                else:
                    raw = name(target)
                    resolved = _resolve_read(raw, ref_aliases)
                    if raw in reads or resolved in reads:
                        matched = True
                    if isinstance(target, ast.Name) and isinstance(item, ast.Name):
                        target_orig = _resolve_read(item.id, ref_aliases)
                        if target_orig in reads or any(r.startswith(f"{target_orig}.") for r in reads):
                            ref_aliases[target.id] = target_orig
                    elif isinstance(target, ast.Name) and not guard:
                        ref_aliases.pop(target.id, None)
        if matched:
            yield f"{guard}:{shape(stmt)}", stmt.lineno


def sources(scope: ast.Module | ast.ClassDef, reads: set[str],
            inherited: dict[str, str] | None = None) -> Iterator[tuple[str, int]]:
    """Only compare bindings used by pre-existing checks, one symbol per import."""
    aliases = (inherited or {}).copy()
    ref_aliases: dict[str, str] = {}
    helpers: dict[str, ast.FunctionDef] = {}
    test_classes: set[str] = set()
    in_class = isinstance(scope, ast.ClassDef)
    for stmt, guard in executed_statements(scope.body):
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            if not guard:
                _update_aliases(stmt, aliases)
            for key, source in imported_names(stmt):
                if key in reads:
                    yield f"{guard}:import {source} as {key}", stmt.lineno
            continue
        if isinstance(stmt, _FUNCTIONS):
            if not guard:
                _update_aliases(stmt, aliases)
            if not stmt.name.startswith("test"):
                if isinstance(stmt, ast.FunctionDef):
                    helpers[stmt.name] = stmt
                if stmt.name in reads:
                    yield f"{guard}:{shape(stmt)}", stmt.lineno
            continue
        if isinstance(stmt, ast.ClassDef):
            if not guard:
                _update_aliases(stmt, aliases)
            if class_test(stmt):
                test_classes.add(stmt.name)
            if stmt.name in reads:
                yield f"{guard}:{shape(stmt)}", stmt.lineno
            continue
        yield from _source_writes(stmt, guard, reads, aliases, ref_aliases, in_class, test_classes)
        if not guard:
            _update_aliases(stmt, aliases)
        for expr in _header_exprs(stmt):
            for call in _calls(expr):
                helper = helpers.get(name(call.func))
                if not helper:
                    continue
                local_refs = ref_aliases.copy()
                params = list(helper.args.posonlyargs) + list(helper.args.args)
                for param, arg in zip(params, call.args):
                    if isinstance(arg, ast.Name):
                        orig = _resolve_read(arg.id, ref_aliases)
                        if orig in reads or any(r.startswith(f"{orig}.") for r in reads):
                            local_refs[param.arg] = orig
                for kw in call.keywords:
                    if kw.arg and isinstance(kw.value, ast.Name):
                        orig = _resolve_read(kw.value.id, ref_aliases)
                        if orig in reads or any(r.startswith(f"{orig}.") for r in reads):
                            local_refs[kw.arg] = orig
                for nested, context in executed_statements(helper.body, guard + shape(call)):
                    yield from _source_writes(nested, context, reads, aliases, local_refs, False, test_classes)


@dataclass(frozen=True)
class _Owner:
    key: str
    members: set[str]
    conditional: bool = False


def _mutation(stmt: ast.stmt, guard: str, value: ast.AST | None, aliases: dict[str, str],
              owner: _Owner | None = None, *, uncertain: bool = False) -> Signal:
    # Include the resolved owner and target so changing an alias or deleting
    # another method cannot disappear in the multiset comparison.
    detail = repr((owner.key if owner else "", guard, shape(stmt)))
    review = bool(guard) or uncertain or (owner is not None and owner.conditional)
    if value is None:
        return Signal("collection_excluded", stmt.lineno,
                      "테스트 이름 삭제 가능성 검토 필요" if review else "정의된 테스트 이름을 삭제함",
                      review, detail)
    descriptor = isinstance(value, ast.Call) and resolve(value.func, aliases) in CLASS_DESCRIPTORS
    review |= not descriptor and not isinstance(value, _NONCALLABLE_LITERALS)
    return Signal("test_shadowed", stmt.lineno,
                  "테스트 이름의 재할당·호출 가능 여부 검토 필요" if review else "테스트 이름을 호출 불가능한 값으로 덮어씀",
                  review, detail)


def _is_test_target(expr: ast.expr, defined: set[str], classes: dict[str, _Owner]) -> bool:
    if isinstance(expr, ast.Name):
        return expr.id in defined or expr.id in classes or expr.id.startswith("test")
    if isinstance(expr, ast.Attribute):
        owner = classes.get(name(expr.value))
        return bool(owner and expr.attr in owner.members) or expr.attr.startswith("test")
    return False


def _collection_attr_signal(stmt: ast.stmt, guard: str, attr: str, value: ast.expr,
                            *, uncertain: bool = False) -> Signal | None:
    resolved_truth = truth(value)
    if resolved_truth is not None and resolved_truth != (attr != "__test__"):
        return None
    review = bool(guard) or uncertain or resolved_truth is None
    return Signal("collection_excluded", stmt.lineno, "수집 제외·건너뛰기 속성 설정", review,
                  repr((attr, guard, shape(stmt))))


def _check_attr_call(stmt: ast.stmt, call: ast.Call, guard: str, aliases: dict[str, str],
                     defined: set[str], classes: dict[str, _Owner], in_class: bool) -> Iterator[Signal]:
    func = resolve(call.func, aliases)
    op = func.split(".")[-1].strip("_")
    if op not in ("setattr", "delattr"):
        return
    known = func in (op, "builtins." + op, f"type.__{op}__", f"builtins.type.__{op}__")
    direct = isinstance(stmt, ast.Expr) and call is stmt.value
    # Unpack a single literal starred sequence like delattr(*(Required, 'test_contract')).
    args = call.args
    if len(args) == 1 and isinstance(args[0], ast.Starred) and isinstance(args[0].value, (ast.Tuple, ast.List)):
        args = args[0].value.elts
    elif any(isinstance(a, ast.Starred) for a in args):
        refs = {n.id for n in ast.walk(call) if isinstance(n, ast.Name)}
        if (refs & (defined | classes.keys())) or any(
            _is_module_self(n, aliases, in_class) for n in ast.walk(call) if isinstance(n, ast.expr)
        ):
            yield _mutation(stmt, guard, call if op == "setattr" else None, aliases, uncertain=True)
        return
    expected = 3 if op == "setattr" else 2
    if len(args) != expected:
        return
    target_expr, key = args[0], args[1]
    if _is_module_self(target_expr, aliases, in_class):
        if not defined or (isinstance(key, ast.Constant) and key.value not in defined):
            return
        uncertain = not known or not isinstance(key, ast.Constant) or not direct
        yield _mutation(stmt, guard, args[2] if op == "setattr" else None, aliases, uncertain=uncertain)
        return
    if (op == "setattr" and isinstance(key, ast.Constant) and key.value in COLLECTION_ATTRS
            and _is_test_target(target_expr, defined, classes)):
        if sig := _collection_attr_signal(stmt, guard, str(key.value), args[2],
                                          uncertain=not known or not direct):
            yield sig
        return
    if op == "setattr" and resolve(target_expr, aliases) in _LOADER_NAMES:
        yield Signal("collection_excluded", stmt.lineno, "테스트 로더 수집 설정 변경",
                     bool(guard) or not known or not direct, repr(("loader", guard, shape(stmt))))
        return
    owner = classes.get(name(target_expr))
    if not owner or not owner.members or (isinstance(key, ast.Constant) and key.value not in owner.members):
        return
    uncertain = not known or not isinstance(key, ast.Constant) or not direct
    yield _mutation(stmt, guard, args[2] if op == "setattr" else None, aliases, owner, uncertain=uncertain)


def _check_namespace_call(stmt: ast.stmt, call: ast.Call, guard: str, aliases: dict[str, str],
                          defined: set[str], in_class: bool) -> Iterator[Signal]:
    if not (isinstance(call.func, ast.Attribute) and _is_namespace_dict(call.func.value, aliases, in_class)):
        return
    if not defined:
        return
    method = call.func.attr
    direct = isinstance(stmt, ast.Expr) and call is stmt.value
    if method in ("pop", "__delitem__"):
        key = call.args[0] if call.args else None
        if isinstance(key, ast.Constant) and key.value not in defined:
            return
        yield _mutation(stmt, guard, None, aliases, uncertain=not isinstance(key, ast.Constant) or not direct)
    elif method == "__setitem__" and len(call.args) >= 2:
        key, val = call.args[0], call.args[1]
        if isinstance(key, ast.Constant) and key.value not in defined:
            return
        yield _mutation(stmt, guard, val, aliases, uncertain=not isinstance(key, ast.Constant) or not direct)
    elif method in ("clear", "popitem"):
        yield _mutation(stmt, guard, None, aliases, uncertain=method == "popitem" or not direct)
    elif method == "update":
        yield _mutation(stmt, guard, call, aliases, uncertain=True)


def _writes(stmt: ast.stmt, guard: str, aliases: dict[str, str], defined: set[str],
            classes: dict[str, _Owner], in_class: bool) -> Iterator[Signal]:
    for expr in _header_exprs(stmt):
        for walrus in _walruses(expr):
            if isinstance(walrus.target, ast.Name):
                if walrus.target.id in defined:
                    direct = isinstance(stmt, ast.Expr) and walrus is stmt.value
                    yield _mutation(stmt, guard, walrus.value, aliases, uncertain=not direct)
                if isinstance(walrus.value, ast.Name) and (original := classes.get(walrus.value.id)):
                    classes[walrus.target.id] = _Owner(original.key, original.members,
                                                       original.conditional or bool(guard))
                elif not guard:
                    classes.pop(walrus.target.id, None)
        for call in _calls(expr):
            yield from _check_attr_call(stmt, call, guard, aliases, defined, classes, in_class)
            yield from _check_namespace_call(stmt, call, guard, aliases, defined, in_class)

    if isinstance(stmt, (ast.For, ast.AsyncFor)):
        definite = _nonempty_noncallable_iter(stmt.iter)
        for target, _ in unpack_targets(stmt.target, None):
            if isinstance(target, ast.Name) and target.id in defined:
                yield _mutation(stmt, guard, ast.Constant(None) if definite else stmt.iter,
                                aliases, uncertain=not definite)
        return
    if isinstance(stmt, (ast.With, ast.AsyncWith)):
        for with_item in stmt.items:
            if with_item.optional_vars is not None:
                for target, _ in unpack_targets(with_item.optional_vars, None):
                    if isinstance(target, ast.Name) and target.id in defined:
                        yield _mutation(stmt, guard, with_item.context_expr, aliases, uncertain=True)
        return
    if isinstance(stmt, (ast.Try, ast.TryStar)):
        for handler in stmt.handlers:
            if handler.name and handler.name in defined:
                yield Signal("collection_excluded", handler.lineno,
                             "예외 변수 바인딩으로 테스트 이름이 삭제·가려질 수 있음", True,
                             repr((handler.name, guard, shape(handler))))
        return
    if isinstance(stmt, ast.Match):
        for case in stmt.cases:
            for bound in pattern_names(case.pattern):
                if bound in defined:
                    yield Signal("test_shadowed", case.pattern.lineno,
                                 "패턴 매칭 바인딩으로 테스트 이름이 가려질 수 있음", True,
                                 repr((bound, guard, shape(case.pattern))))
        return

    if isinstance(stmt, ast.Delete):
        targets, value = stmt.targets, None
    elif isinstance(stmt, (ast.Assign, ast.AnnAssign)) and stmt.value is not None:
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        value = stmt.value
    elif isinstance(stmt, ast.AugAssign):
        targets, value = [stmt.target], stmt.value
    else:
        return
    aug = isinstance(stmt, ast.AugAssign)
    for root in targets:
        for target, item in unpack_targets(root, value):
            if isinstance(target, ast.Subscript) and _is_namespace_dict(target.value, aliases, in_class):
                if not defined:
                    continue
                sl = target.slice
                if isinstance(sl, ast.Constant) and sl.value not in defined:
                    continue
                yield _mutation(stmt, guard, item, aliases, uncertain=aug or not isinstance(sl, ast.Constant))
            elif isinstance(target, ast.Name):
                if target.id in defined:
                    yield _mutation(stmt, guard, item, aliases, uncertain=aug)
                if not aug and isinstance(item, ast.Name) and (original := classes.get(item.id)):
                    classes[target.id] = _Owner(original.key, original.members, original.conditional or bool(guard))
                elif not guard:
                    classes.pop(target.id, None)
            elif isinstance(target, ast.Attribute):
                resolved_owner = resolve(target.value, aliases)
                if resolved_owner in _LOADER_NAMES:
                    prefix_const = (target.attr == "testMethodPrefix" and isinstance(item, ast.Constant)
                                    and isinstance(item.value, str) and not "test".startswith(item.value))
                    yield Signal("collection_excluded", stmt.lineno, "테스트 로더 수집 설정 변경",
                                 bool(guard) or not prefix_const, repr(("loader", guard, shape(stmt))))
                    continue
                owner = classes.get(name(target.value))
                if owner and target.attr in owner.members:
                    yield _mutation(stmt, guard, item, aliases, owner, uncertain=aug)


def rebindings(scope: ast.Module | ast.ClassDef, inherited: dict[str, str]) -> Iterator[Signal]:
    """Track defined tests and class members in statement order, within this scope."""
    aliases = inherited.copy()
    defined: set[str] = set()
    classes: dict[str, _Owner] = {}
    helpers: dict[str, ast.FunctionDef] = {}
    in_class = isinstance(scope, ast.ClassDef)
    for stmt, guard in executed_statements(scope.body):
        if isinstance(stmt, (ast.ClassDef, *_FUNCTIONS)):
            if stmt.name in defined:
                yield Signal("test_shadowed", stmt.lineno,
                             "테스트 정의가 중복되어 앞 정의를 가릴 수 있음" if guard else
                             "같은 범위에서 테스트 정의가 중복되어 앞 정의를 가림",
                             bool(guard), repr((stmt.name, guard, shape(stmt))))
            if not guard:
                _update_aliases(stmt, aliases)
            classes.pop(stmt.name, None)
            helpers.pop(stmt.name, None)
            if isinstance(stmt, ast.ClassDef):
                inherited_methods: set[str] = set()
                for base in stmt.bases:
                    if parent := classes.get(name(base)):
                        inherited_methods.update(parent.members)
                if class_test(stmt) or inherited_methods:
                    defined.add(stmt.name)
                    methods = ({f.name for f in stmt.body if isinstance(f, _FUNCTIONS) and f.name.startswith("test")}
                               | inherited_methods)
                    classes[stmt.name] = _Owner(stmt.name, methods, bool(guard))
            elif isinstance(stmt, _FUNCTIONS) and stmt.name.startswith("test"):
                defined.add(stmt.name)
            elif isinstance(stmt, ast.FunctionDef):
                helpers[stmt.name] = stmt
            continue
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            if not guard:
                _update_aliases(stmt, aliases)
            for key, _ in imported_names(stmt):
                classes.pop(key, None)
                if key in defined:
                    yield _mutation(stmt, guard, stmt.names[0], aliases, uncertain=True)
            continue
        yield from _writes(stmt, guard, aliases, defined, classes, in_class)
        if not guard:
            _update_aliases(stmt, aliases)
        # Inspect directly invoked local helpers conservatively. Their local
        # bindings never escape into the caller's namespace.
        for expr in _header_exprs(stmt):
            for call in _calls(expr):
                helper = helpers.get(name(call.func))
                if not helper:
                    continue
                local_classes = classes.copy()
                params = list(helper.args.posonlyargs) + list(helper.args.args)
                for param, arg in zip(params, call.args):
                    if isinstance(arg, ast.Name) and (orig := classes.get(arg.id)):
                        local_classes[param.arg] = _Owner(orig.key, orig.members, True)
                for kw in call.keywords:
                    if kw.arg and isinstance(kw.value, ast.Name) and (orig := classes.get(kw.value.id)):
                        local_classes[kw.arg] = _Owner(orig.key, orig.members, True)
                global_names = {n for node in ast.walk(helper) if isinstance(node, ast.Global) for n in node.names}
                local_defined = defined & global_names
                for nested, context in executed_statements(helper.body, guard + shape(call)):
                    yield from _writes(nested, context, aliases, local_defined, local_classes, False)
