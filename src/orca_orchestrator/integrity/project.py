"""Find the definition behind an import path in the compared tree. The sources are only parsed."""

from __future__ import annotations

import ast
import warnings
from dataclasses import dataclass, replace
from functools import lru_cache

from .assertions import name, shape
from .discovery import executed_statements, imported_names, unpack_targets
from .repository import Tree
from .restores import FUNCTIONS, pairs

_ROOTS = {"src", "test", "tests", "lib"}
_CONSTANT = (ast.Constant, ast.JoinedStr, ast.UnaryOp, ast.BinOp, ast.Compare)
_CONTAINER = (ast.Dict, ast.List, ast.Set, ast.Tuple)
_IMMUTABLE = {"datetime", "decimal", "fractions", "pathlib", "re", "uuid", "zoneinfo"}  # modules of value types
_MAX_STEPS = 12  # aliases and re-exports followed for one name


@lru_cache(maxsize=1024)
def _parse(data: bytes) -> ast.Module | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.parse(data.decode("utf-8-sig"), filename="<verification-input>")
    except (SyntaxError, ValueError, RecursionError, OverflowError, MemoryError):
        return None


@dataclass(frozen=True)
class Item:
    kind: str  # module, class, function, constant or object
    file: str
    node: ast.AST | None = None
    owner: ast.ClassDef | None = None  # class of a method
    receiver: str = ""  # shared object that a method was taken from
    bound: bool = True  # False for Class.method, whose first argument is explicit


class Project:
    def __init__(self, tree: Tree) -> None:
        self._tree = tree
        self._files: dict[str, str] = {}
        self._names: dict[str, str] = {}
        for path in sorted((p for p in tree if p.endswith(".py")), key=lambda p: (p.count("/"), p)):
            parts = path[:-3].split("/")
            if parts[-1] == "__init__":
                parts.pop()
            for skip in range(len(parts)):
                # A folder is left out of the import path when it is a search root or not a package.
                if skip and parts[skip - 1] not in _ROOTS and "/".join((*parts[:skip], "__init__.py")) in tree:
                    break
                self._files.setdefault(".".join(parts[skip:]), path)
                self._names[path] = ".".join(parts[skip:])
        self._tables: dict[str, dict[str, ast.stmt]] = {}
        self._loads: dict[str, list[tuple[int, str]]] = {}
        self._runs: dict[str, set[str]] = {}
        self._found: dict[str, Item | None] = {}

    # Names

    def source(self, file: str) -> ast.Module | None:
        return _parse(self._tree[file].data)

    def files(self, path: str) -> list[str]:
        """The files that an import of this path runs: the packages above it, and the module."""
        file, _ = self._split(path)
        parts = self._names[file].split(".") if file else []
        return [f for n in range(1, len(parts) + 1) if (f := self._files.get(".".join(parts[:n])))]

    def _table(self, file: str) -> dict[str, ast.stmt]:
        """The last definition of each module-level name."""
        if file not in self._tables:
            module = self.source(file)
            table: dict[str, ast.stmt] = {}
            for stmt, _ in executed_statements(module.body) if module else ():
                if isinstance(stmt, (ast.ClassDef, *FUNCTIONS)):
                    table[stmt.name] = stmt
                elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
                    table.update((key, stmt) for key, _ in imported_names(stmt))
                elif isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.For)):
                    for root in stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]:
                        table.update((t.id, stmt) for t, _ in unpack_targets(root, None) if isinstance(t, ast.Name))
            self._tables[file] = table
        return self._tables[file]

    def _split(self, path: str) -> tuple[str, list[str]]:
        """The file that defines the longest module prefix, and the rest of the path."""
        parts = path.split(".")
        for size in range(len(parts), 0, -1):
            if file := self._files.get(".".join(parts[:size])):
                return file, parts[size:]
        return "", parts

    def place(self, slot: str) -> tuple[str, list[str]]:
        return self._split(slot)

    def absolute(self, path: str, file: str) -> str:
        level = len(path) - len(path.lstrip("."))
        if not level:
            return path
        package = self.module_name(file).split(".")
        kept = package[: len(package) - level + file.endswith("/__init__.py")]
        return ".".join([*kept, path[level:]])

    def _import(self, stmt: ast.Import | ast.ImportFrom, key: str, file: str) -> str:
        return self.absolute(next(path for name_, path in imported_names(stmt) if name_ == key), file)

    def find(self, path: str, steps: int = _MAX_STEPS) -> Item | None:
        if steps != _MAX_STEPS:
            return self._find(path, steps)
        if path not in self._found:
            self._found[path] = self._find(path, steps)
        return self._found[path]

    def is_property(self, path: str) -> bool:
        found = self.find(path)
        return found is not None and any(name(d).split(".")[-1] in {"property", "cached_property"}
                                         for d in getattr(found.node, "decorator_list", ()))

    def _find(self, path: str, steps: int) -> Item | None:
        file, rest = self._split(path)
        if not file or not steps:
            return None
        if not rest:
            return Item("module", file)
        stmt = self._table(file).get(rest[0])
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            return self.find(".".join([self._import(stmt, rest[0], file), *rest[1:]]), steps - 1)
        return self._item(stmt, rest[0], rest[1:], file, f"{self._names[file]}.{rest[0]}", steps) if stmt else None

    def _item(self, stmt: ast.AST, key: str, rest: list[str], file: str, path: str, steps: int) -> Item | None:
        if isinstance(stmt, FUNCTIONS):
            return None if rest else Item("function", file, stmt)
        if isinstance(stmt, ast.ClassDef):
            found = self._member(stmt, rest, file, path, steps) if rest else Item("class", file, stmt)
            return replace(found, bound=False) if found and rest else found
        value = next((v for root in getattr(stmt, "targets", [getattr(stmt, "target", None)]) if root is not None
                      for t, v in pairs(root, getattr(stmt, "value", None)) if name(t) == key), None)
        if isinstance(value, (ast.Name, ast.Attribute)) and (alias := self.path(value, file)):
            return self.find(".".join([alias, *rest]), steps - 1)
        if isinstance(value, _CONSTANT):
            return None if rest else Item("constant", file, value)
        if isinstance(value, ast.Lambda):
            return None if rest else Item("function", file, value)
        if isinstance(value, ast.Call) and (made := self.path(value.func, file)):
            if made.split(".")[0] in _IMMUTABLE and not self._split(made)[0]:
                return None if rest else Item("constant", file, value)
            found = self.find(made, steps - 1) if rest else None
            if found and found.kind == "class" and isinstance(found.node, ast.ClassDef):
                return self._member(found.node, rest, found.file, path, steps - 1)
        return None if rest else Item("object", file, value)

    def _member(self, node: ast.ClassDef, rest: list[str], file: str, path: str, steps: int) -> Item | None:
        for stmt, _ in executed_statements(node.body):
            if isinstance(stmt, FUNCTIONS) and stmt.name == rest[0]:
                return None if rest[1:] else Item("function", file, stmt, node, path)
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                roots = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                if any(name(t) == rest[0] for root in roots for t, _ in unpack_targets(root, None)):
                    return self._item(stmt, rest[0], rest[1:], file, f"{path}.{rest[0]}", steps - 1) if steps else None
        for base in node.bases:
            above = self.path(base, file)
            parent = self.find(above, steps - 1) if steps and above else None
            if parent and isinstance(parent.node, ast.ClassDef):
                return self._member(parent.node, rest, parent.file, path, steps - 1)
        return None

    def path(self, node: ast.AST, file: str) -> str:
        """Import path of a dotted name used at module level."""
        root, dot, rest = name(node).partition(".")
        stmt = self._table(file).get(root) if root else None
        if stmt is None:
            return ""
        first = (self._import(stmt, root, file) if isinstance(stmt, (ast.Import, ast.ImportFrom))
                 else f"{self._names[file]}.{root}")
        return first + dot + rest

    def flat(self, path: str) -> bool:
        """A container literal with only constants in it, so no other object can be reached through an item."""
        found = self.find(path)
        node = found.node if found else None
        if isinstance(node, ast.Call) and name(node.func) in {"dict", "list", "set"}:
            return not node.args and not node.keywords
        return isinstance(node, _CONTAINER) and all(
            isinstance(n, _CONSTANT) for n in (node.values if isinstance(node, ast.Dict) else node.elts))

    def origin(self, path: str, steps: int = _MAX_STEPS) -> str:
        """One spelling for the same place: the shortest import path of the module that defines the object."""
        file, rest = self._split(path)
        if not file or not rest:
            return self._names[file] if file else path
        stmt = self._table(file).get(rest[0]) if len(rest) > 1 and steps else None
        above = ""  # the object that holds the changed attribute can be imported from another module
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            above = self._import(stmt, rest[0], file)
        elif isinstance(stmt, ast.Assign) and isinstance(stmt.value, (ast.Name, ast.Attribute)):
            above = self.path(stmt.value, file)
        return self.origin(".".join([above, *rest[1:]]), steps - 1) if above else ".".join([self._names[file], *rest])

    def loads(self, file: str) -> list[tuple[int, str]]:
        """What the import of a file imports, with the line."""
        if file not in self._loads:
            module = self.source(file)
            self._loads[file] = [(stmt.lineno, self.absolute(path, file))
                                 for stmt, _ in (executed_statements(module.body) if module else ())
                                 if isinstance(stmt, (ast.Import, ast.ImportFrom)) for _, path in imported_names(stmt)]
        return self._loads[file]

    def closure(self, files: list[str]) -> set[str]:
        """These files and every file of the tree that their import runs."""
        waiting, seen = list(files), set()
        while waiting:
            file = waiting.pop()
            if file not in seen:
                seen.add(file)
                if file not in self._runs:
                    self._runs[file] = {f for _, path in self.loads(file) for f in self.files(path)}
                waiting += self._runs[file] - seen
        return seen

    def member(self, node: ast.ClassDef, key: str, file: str) -> Item | None:
        return self._member(node, [key], file, f"{self._names[file]}.{node.name}", _MAX_STEPS)

    def kind(self, path: str) -> str:
        """Empty when the path does not start in this tree. Unclear parts of the tree count as an object."""
        if not self._split(path)[0]:
            return ""
        found = self.find(path)
        return found.kind if found else "object"

    def readable(self, path: str) -> bool:
        return path in self._tree and self.source(path) is not None

    def definitions(self, path: str) -> dict[str, tuple[str, int]]:
        """Module-level names with everything that defines them, and a line."""
        module = self.source(path)
        found: dict[str, tuple[str, int]] = {}
        for stmt, guard in executed_statements(module.body) if module else ():
            keys = [stmt.name] if isinstance(stmt, (ast.ClassDef, *FUNCTIONS)) else (
                [k for k, _ in imported_names(stmt)] if isinstance(stmt, (ast.Import, ast.ImportFrom)) else
                [n.id for n in ast.walk(stmt) if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load)]
                if isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Delete)) else [])
            for key in keys:
                text = shape(stmt) if not isinstance(stmt, (ast.Import, ast.ImportFrom)) else dict(imported_names(stmt))[key]
                found[key] = f"{found.get(key, ('', 0))[0]}{guard}:{text}", stmt.lineno
        return found

    def module_name(self, path: str) -> str:
        return self._names.get(path, "")
