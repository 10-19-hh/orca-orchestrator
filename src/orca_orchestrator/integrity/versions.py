"""Compare what two versions of one module define and run on import.

An earlier write to the same place says nothing about the value that is written now, so two versions
count as equal only if the statements that decide a result are the same and run in the same order.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterable

from .assertions import name, shape
from .discovery import executed_statements, imported_names, unpack_targets
from .restores import FUNCTIONS

Row = tuple[ast.stmt, str]  # a statement that an import runs, with the conditions around it


def rows(module: ast.Module | None) -> list[Row]:
    return list(executed_statements(module.body)) if module else []


def defines(stmt: ast.stmt) -> list[str]:
    """The names of a statement that only defines something. Empty if it can do more than that."""
    if isinstance(stmt, (ast.ClassDef, *FUNCTIONS)):
        return [stmt.name]
    if isinstance(stmt, (ast.Import, ast.ImportFrom)):
        found = [key for key, _ in imported_names(stmt)]
        return [] if "*" in found else found
    if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
        roots = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        targets = [t for root in roots for t, _ in unpack_targets(root, None)]
        if all(isinstance(t, ast.Name) for t in targets):
            return [name(t) for t in targets]
    return []


def _inert(stmt: ast.stmt) -> bool:
    """Runs nothing of its own. The statements inside if and try have their own row."""
    return isinstance(stmt, (ast.Pass, ast.If, ast.Try, ast.TryStar)) or (
        isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant))


def _loads(stmt: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(stmt) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}


def _text(stmt: ast.stmt, guard: str, key: str = "") -> str:
    if isinstance(stmt, (ast.Import, ast.ImportFrom)):  # other names of the same statement do not matter
        return f"{guard}:{dict(imported_names(stmt)).get(key, shape(stmt))}"
    return f"{guard}:{shape(stmt)}"


def _acts_on(stmt: ast.stmt) -> tuple[set[str], bool]:
    """Names that a statement can do something to while the import runs it, and whether it is only a definition."""
    if isinstance(stmt, (ast.Import, ast.ImportFrom)) or _inert(stmt):
        return set(), True
    parts: list[ast.AST] = [stmt]
    if isinstance(stmt, (ast.ClassDef, *FUNCTIONS)):
        parts = [*stmt.decorator_list]
        if isinstance(stmt, ast.ClassDef):
            parts += [s for s in stmt.body if not isinstance(s, FUNCTIONS)]
        else:
            parts += [*stmt.args.defaults, *(d for d in stmt.args.kw_defaults if d)]
    only_defines = bool(defines(stmt))
    if only_defines and not any(isinstance(n, ast.Call) for part in parts for n in ast.walk(part)):
        return set(), True
    return {n.id for part in parts for n in ast.walk(part) if isinstance(n, ast.Name)}, only_defines


def _bare_class(stmt: ast.stmt) -> ast.stmt:
    """A class without its methods. They do not run when the class is made."""
    if not isinstance(stmt, ast.ClassDef):
        return stmt
    body = [s for s in stmt.body if not isinstance(s, FUNCTIONS)]
    return ast.ClassDef(stmt.name, stmt.bases, stmt.keywords, body, stmt.decorator_list)


def program(body: list[Row], acting: Iterable[ast.stmt]) -> list[str]:
    """The acting statements and everything that decides what they do, in the order in which it runs."""
    inside = {id(s) for s in acting}
    if not inside:
        return []
    chosen = {i for i, (s, _) in enumerate(body) if id(s) in inside or (
        isinstance(s, ast.ClassDef) and any(id(n) in inside for n in ast.walk(s)))}
    named: dict[str, set[int]] = {}  # rows that define a name, or do something to it
    objects = {key for s, _ in body if isinstance(s, (ast.Assign, ast.AnnAssign)) for key in defines(s)}
    for i, (stmt, _) in enumerate(body):
        touched, only_defines = _acts_on(stmt)
        for key in (*defines(stmt), *(touched & objects if only_defines else touched)):
            named.setdefault(key, set()).add(i)
    made = {i for i in chosen if isinstance(body[i][0], ast.ClassDef)}  # chosen for a statement inside, not for its name
    waiting = list(chosen)
    seen: set[str] = set()
    while waiting:
        index = waiting.pop()
        for key in _loads(_bare_class(body[index][0]) if index in made else body[index][0]) - seen:
            seen.add(key)
            again = {i for i in named.get(key, ()) if i not in chosen or i in made}
            made -= again
            waiting += again
            chosen |= again
    return [_text(_bare_class(body[i][0]) if i in made else body[i][0], body[i][1]) for i in sorted(chosen)]


def _definitions(body: list[Row]) -> dict[str, list[tuple[str, int]]]:
    found: dict[str, list[tuple[str, int]]] = {}
    for stmt, guard in body:
        for key in defines(stmt):
            found.setdefault(key, []).append((_text(stmt, guard, key), stmt.lineno))
    return found


def altered(old: list[Row], new: list[Row], only: set[str] | None = None) -> dict[str, int]:
    """Names from the old version that now mean something else, with the new line, or 0 if they are gone.

    only starts from the names that other files import, and adds what these depend on.
    """
    first, last = _definitions(old), _definitions(new)
    names = set(first) if only is None else set(only)
    waiting = [s for s, _ in old if only is None or names & set(defines(s))]
    seen = {id(s) for s in waiting}
    while waiting:  # a name that was a builtin before can be defined now
        for key in _loads(waiting.pop()) - names:
            names.add(key)
            more = [s for s, _ in old if key in defines(s) and id(s) not in seen]
            seen.update(map(id, more))
            waiting += more
    return {key: last[key][-1][1] if key in last else 0 for key in sorted(names)
            if [t for t, _ in first.get(key, ())] != [t for t, _ in last.get(key, ())]}


def reordered(old: list[Row], new: list[Row], harmless: Callable[[ast.stmt, set[str]], bool]) -> int:
    """The line of the first statement outside single definitions that is new, gone or moved. 0 if there is none.

    harmless tells whether an added statement leaves everything except the given new names alone.
    """
    known, first, last = {k for s, _ in old for k in (*defines(s), *_loads(s))}, _definitions(old), _definitions(new)
    fresh = {n.id for s, _ in new for n in ast.walk(s) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} | set(last)
    fresh -= known
    star = any(isinstance(s, ast.ImportFrom) and s.names[0].name == "*" for s, _ in new)  # it can bind any name

    def ordered(body: list[Row]) -> list[Row]:
        """Rows whose position matters: anything but the only definition of a function, class or import."""
        return [(s, g) for s, g in body if not _inert(s) and (star or not (
            (keys := defines(s)) and isinstance(s, (ast.ClassDef, ast.Import, ast.ImportFrom, *FUNCTIONS))
            and all(len(first.get(k, ())) <= 1 and len(last.get(k, ())) <= 1 for k in keys)))]

    for stmt, _ in new:
        if (keys := set(defines(stmt))) and keys <= fresh and not harmless(stmt, fresh):
            return stmt.lineno
    kept = [(s, g) for s, g in ordered(new) if not (
        set(defines(s)) <= fresh and harmless(s, fresh) if defines(s) else harmless(s, fresh) and _text(s, g) not in {
            _text(*r) for r in old})]
    before, after = [_text(*r) for r in ordered(old)], [_text(*r) for r in kept]
    if before == after:
        return 0
    return next((s.lineno for (s, g), b in zip(kept, [*before, *[""] * len(kept)]) if _text(s, g) != b), new[-1][0].lineno if new else 1)
