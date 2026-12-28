"""Find the definition behind an import path in the compared tree. The sources are only parsed."""

from __future__ import annotations

import ast
import posixpath
import re
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from functools import lru_cache

from .assertions import name
from .discovery import (
    executed_statements,
    imported_names,
    imported_paths,
    unpack_targets,
)
from .loading import (
    ANYTHING,
    ASKS,
    MODULE,
    PACKAGE,
    PATH,
    Call,
    Target,
    borrows,
    canonical,
    loader,
    loads,
    parse,
    place,
    shows_loader,
)
from .repository import Tree
from .restores import FUNCTIONS, pairs

_IMPORTS = re.compile(rb"^[ \t]*(?:from[ \t]+(\w+)|import[ \t]+([^\r\n#;]+))", re.MULTILINE)
_CONSTANT = (ast.Constant, ast.JoinedStr, ast.UnaryOp, ast.BinOp, ast.Compare)
_CONTAINER = (ast.Dict, ast.List, ast.Set, ast.Tuple)
_IMMUTABLE = {"datetime", "decimal", "fractions", "pathlib", "re", "uuid", "zoneinfo"}  # modules of value types
_ABSOLUTE = re.compile(r"/|[A-Za-z]:")
_RUNNERS = {"pytest", "_pytest"}  # they load the tests, which are known
_MAX_STEPS = 12  # aliases and re-exports followed for one name


@lru_cache(maxsize=4096)
def _functions(data: bytes) -> tuple[tuple[str, str], ...]:
    """Name and path inside the module of each function and method."""
    module, found = parse(data), []
    waiting: list[tuple[str, ast.stmt]] = [("", s) for s, _ in (executed_statements(module.body) if module else ())]
    while waiting:
        above, stmt = waiting.pop()
        if isinstance(stmt, FUNCTIONS):
            found.append((stmt.name, above + stmt.name))
        elif isinstance(stmt, ast.ClassDef):
            waiting += [(f"{above}{stmt.name}.", s) for s, _ in executed_statements(stmt.body)]
    return tuple(found)


def _plain(node: ast.expr) -> bool:
    """An annotation for a value that cannot be changed."""
    if isinstance(node, ast.BinOp):
        return _plain(node.left) and _plain(node.right)
    if isinstance(node, ast.Subscript) and name(node.value).lower().split(".")[-1] in {"tuple", "frozenset", "optional"}:
        return all(_plain(n) for n in (node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]))
    return isinstance(node, ast.Constant) and not isinstance(node.value, str) or name(node).split(".")[-1] in {
        "str", "int", "float", "bool", "bytes", "Path", "datetime", "Decimal"}


@dataclass(frozen=True)
class Item:
    kind: str  # module, class, function, constant or object
    file: str
    node: ast.AST | None = None
    owner: ast.ClassDef | None = None  # class of a method
    receiver: str = ""  # shared object that a method was taken from
    bound: bool = True  # False for Class.method, whose first argument is explicit


class Project:
    def __init__(self, tree: Tree, tests: Iterable[str] = ()) -> None:
        """tests are the files that a test run imports by itself."""
        self._tree = tree
        self._tests = list(tests)
        self._files: dict[str, str] = {}
        self._names: dict[str, str] = {}
        self._same: dict[str, dict[str, str]] = {}  # for each import path: search folder -> file
        # A test run can put the folder of a test, or any folder above it, on the search path.
        self._starts = {"", *("/".join(p.split("/")[:n]) for p in self._tests for n in range(1, p.count("/") + 1))}
        self._folders: set[str] | None = None
        self._on_path: set[str] | None = None
        self._lends: dict[str, dict[str, set[str]]] | None = None
        self._lent: dict[str, set[str]] = {}
        self._leaks: bool | None = None
        roots, below = self._bare(), []
        for path in sorted((p for p in tree if p.endswith(".py")), key=lambda p: (
                p.removesuffix("/__init__.py").count("/"), not p.endswith("/__init__.py"), p)):
            parts = path[:-3].split("/")
            if parts[-1] == "__init__":
                parts.pop()
            package = False
            for skip in range(len(parts)):
                # A folder is left out of the import path when it is a search folder or not a package.
                above = "/".join(parts[:skip])
                package = above not in roots and (package or bool(skip) and f"{above}/__init__.py" in tree)
                key = ".".join(parts[skip:])
                if not package and self._files.setdefault(key, path) == path:
                    self._names[path] = key
                if not package or above in self._starts:
                    below += [(key, path)] if package else []
                    if not any("." in p for p in parts[skip:]):
                        self._same.setdefault(key, {}).setdefault(above, path)
            if path not in self._names:  # a package with the same name hides it
                self._names[path] = path.replace("/", ".")
                self._files.setdefault(self._names[path], path)
        for key, path in below:
            self._files.setdefault(key, path)
        for places in self._same.values():  # a name that several search folders have does not tell which file it is
            for path in places.values() if len(places) > 1 else ():
                self._names[path] = path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
        self._tables: dict[str, dict[str, ast.stmt]] = {}
        self._loads: dict[str, list[tuple[int, str]]] = {}
        self._runs: dict[str, set[str]] = {}
        self._found: dict[str, Item | None] = {}
        self._taken: dict[str, dict[str, set[str]]] = {}
        self._named: dict[str, list[tuple[str, str]]] | None = None
        self._options: dict[str, list[str]] = {}
        self._sets: dict[str, tuple[str, ...]] = {}
        self._marks: dict[tuple[str, ...], str] = {}
        self._fits: dict[str, set[str]] = {}
        self._edges: dict[str, tuple[set[str], ...]] = {}
        self._kept: dict[tuple[str, str], bool] = {}

    def _bare(self) -> set[str]:
        """The packages that are search folders too: a test imports a module in it by its bare name, which no other place has."""
        used = {n.split(b".")[0].split()[0].decode() for path in self._tests for first, more in _IMPORTS.findall(self._tree[path].data)
                for n in ([first] if first else more.split(b",")) if n.split(b".")[0].split()} - sys.stdlib_module_names
        places: dict[str, set[str]] = {key: set() for key in used}
        for path in self._tree:
            parts = path.removesuffix(".py").split("/") if path.endswith(".py") else []
            for at, part in enumerate(parts):
                if part in used:
                    places[part].add("/".join(parts[:at]))
        packages = {above for found in places.values() for above in found if f"{above}/__init__.py" in self._tree}
        return {above for found in places.values() if found <= packages for above in found}

    # Names

    def source(self, file: str) -> ast.Module | None:
        return parse(self._tree[file].data)

    def files(self, path: str) -> list[str]:
        """The files that an import of this path can run: the packages above it, and the module."""
        parts = path.split(".")
        found = next((f for n in range(len(parts), 0, -1) if (f := self._where(".".join(parts[:n])))), [])
        return list(dict.fromkeys(f for file in found for f in self._run(file)))

    def _run(self, file: str) -> list[str]:
        parts = self.module_name(file).split(".")
        return [*(f for n in range(1, len(parts)) if (f := self._files.get(".".join(parts[:n])))), file]

    def _where(self, key: str) -> list[str]:
        """The files that an import of this module can find. More than one when several search folders have it."""
        found = self._same.get(key, {})
        if len(found) < 2:
            return [*found.values()] or [f for f in [self._files.get(key)] if f]
        return [f for above, f in found.items() if above in self._search()] or [*found.values()]

    def _search(self) -> set[str]:
        """The folders that the imports of a test run start from."""
        if self._folders is None:
            self._folders = self._starts  # for the imports that are followed here
            run = self.closure(self._tests)
            self._runs.clear()
            moves = any(loads(self._tree[f].data).moves for f in run)
            self._folders = self._starts | {above for found in self._same.values() for above, f in found.items() if moves or f in run}
        return self._folders

    def options(self, path: str) -> list[str]:
        """The places that a written path can mean, each with a name that only one file has."""
        if path not in self._options:
            self._options[path] = self._places(path)
        return self._options[path]

    def _places(self, path: str) -> list[str]:
        mark, _, rest = path.partition(".")
        if mark.startswith("*"):  # see several
            first = rest.split(".")[0]
            files = self._sets.get(mark, ())
            if first == "*":  # something in it, by a name that is not known
                return [f"{self._names[f]}.{key}" for f in files for key, stmt in self._table(f).items()
                        if isinstance(stmt, (ast.ClassDef, *FUNCTIONS))]
            return [f"{self._names[f]}.{rest}".rstrip(".") for f in files
                    if not first or first in self._table(f) or f"{self._names[f]}.{first}" in self._files]
        parts = path.split(".")
        for size in range(len(parts), 0, -1):
            if found := self._where(key := ".".join(parts[:size])):
                return [path if self._files.get(key) == f else ".".join([self._names.get(f, key), *parts[size:]]) for f in found]
        return [path]

    def several(self, files: Iterable[str]) -> str:
        """One path for a module that is one of these files. Empty for none of them."""
        chosen = tuple(sorted(files))
        if not chosen:
            return ""
        if chosen not in self._marks:
            self._marks[chosen] = f"*{len(self._marks) + 1}"
            self._sets[self._marks[chosen]] = chosen
        return self._marks[chosen]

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
        return next((f for p in self.options(path) if (f := self.exact(p))), None)

    def exact(self, path: str) -> Item | None:
        """The same for one of the options."""
        if path not in self._found:
            self._found[path] = self._find(path, _MAX_STEPS)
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
        source = value  # Path(__file__).resolve().parents[1]
        while isinstance(source, (ast.Attribute, ast.Subscript)) or isinstance(source, ast.Call) and not name(source.func):
            source = source.func if isinstance(source, ast.Call) else source.value
        if isinstance(source, ast.Call) and (made := self.path(source.func, file)) and (
                made.split(".")[0] in _IMMUTABLE and not self._split(made)[0]):
            return None if rest else Item("constant", file, value)
        if value is None and isinstance(stmt, ast.AnnAssign) and _plain(stmt.annotation):  # a field of a dataclass
            return None if rest else Item("constant", file, stmt.annotation)
        if isinstance(value, ast.Call) and (made := self.path(value.func, file)):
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

    def made(self, path: str) -> str:
        """Import path of the class of a shared object, when it is made by a plain call."""
        item = self.find(path)
        found = self.path(item.node.func, item.file) if item and item.kind == "object" and isinstance(item.node, ast.Call) else ""
        return found if found and (cls := self.find(found)) and cls.kind == "class" else ""

    def frozen(self, path: str, steps: int = _MAX_STEPS) -> bool:
        """A shared object without anything in it that can be changed: a tuple, or an instance of a frozen dataclass."""
        found = self.find(path)
        return found is not None and (found.kind == "constant" or found.kind == "object" and self._fixed(found.node, found.file, steps))

    def _fixed(self, node: ast.AST | None, file: str, steps: int) -> bool:
        if isinstance(node, _CONSTANT):
            return True
        if isinstance(node, (ast.Name, ast.Attribute)):
            return steps > 0 and bool(path := self.path(node, file)) and self.frozen(path, steps - 1)
        if isinstance(node, ast.Tuple):
            return all(self._fixed(n, file, steps) for n in node.elts)
        if isinstance(node, ast.BinOp):
            return self._fixed(node.left, file, steps) and self._fixed(node.right, file, steps)
        if not isinstance(node, ast.Call):
            return False
        values = [*node.args, *(k.value for k in node.keywords)]
        if name(node.func) in {"frozenset", "tuple"}:
            return all(self._fixed(e, file, steps) for v in values for e in getattr(v, "elts", [v]))
        path = self.path(node.func, file)
        made = self.find(path) if path else None
        return (made is not None and isinstance(made.node, ast.ClassDef) and self.frozen_class(made.node)
                and all(self._fixed(v, file, steps) for v in values))

    @staticmethod
    def frozen_class(node: ast.ClassDef) -> bool:
        return not node.bases and any(isinstance(d, ast.Call) and name(d.func).split(".")[-1] == "dataclass" and any(
            k.arg == "frozen" and isinstance(k.value, ast.Constant) and k.value.value is True for k in d.keywords)
            for d in node.decorator_list)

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

    def imports(self, file: str) -> list[tuple[int, str]]:
        """What the import of a file imports, with the line."""
        if file not in self._loads:
            module = self.source(file)
            self._loads[file] = [(stmt.lineno, self.absolute(path, file))
                                 for stmt, _ in (executed_statements(module.body) if module else ())
                                 if isinstance(stmt, (ast.Import, ast.ImportFrom)) for path in imported_paths(stmt)]
        return self._loads[file]

    def taken(self, file: str) -> dict[str, set[str]]:
        """The names that any code in this file imports from each other file. "*" is the module itself."""
        if file not in self._taken:
            found: dict[str, set[str]] = {}
            for path in loads(self._tree[file].data).imports:
                source, rest = self._split(self.absolute(path, file))
                if source:
                    found.setdefault(source, set()).add(rest[0] if rest else "*")
            self._taken[file] = found
        return self._taken[file]

    def named(self, key: str) -> list[tuple[str, str]]:
        """Import path and file of every function and method with this name. Empty for a name that only libraries define."""
        if self._named is None:
            self._named = {}
            for file, module in self._names.items():
                for short, path in _functions(self._tree[file].data):
                    self._named.setdefault(short, []).append((f"{module}.{path}", file))
        return self._named.get(key, [])

    def closure(self, files: list[str]) -> set[str]:
        """These files and every file of the tree that their import runs."""
        waiting, seen = list(files), set()
        while waiting:
            file = waiting.pop()
            if file not in seen:
                seen.add(file)
                if file not in self._runs:
                    self._runs[file] = {f for _, path in self.imports(file) for f in self.files(path)}
                waiting += self._runs[file] - seen
        return seen

    def member(self, node: ast.ClassDef, key: str, file: str) -> Item | None:
        return self._member(node, [key], file, f"{self._names[file]}.{node.name}", _MAX_STEPS)

    def kind(self, path: str) -> str:
        """Empty when the path does not start in this tree. Unclear parts of the tree count as an object."""
        if not self._split(path)[0] and not (path.startswith("*") and self.options(path)):
            return ""
        found = self.find(path)
        return found.kind if found else "object"

    def readable(self, path: str) -> bool:
        return path in self._tree and self.source(path) is not None

    def module_name(self, path: str) -> str:
        return self._names.get(path, "")

    # Run-time imports

    def loaded(self, node: ast.expr, file: str) -> Call:
        """What this call of a loader or sys.modules[...] gets, with the names of the file and its package filled in."""
        return self._filled(loads(self._tree[file].data).places.get(place(node), Call()), file)

    def _filled(self, call: Call, file: str) -> Call:
        if not all(self._keeps(file, key) for key in call.constants):
            return replace(call, targets=(ANYTHING,), also=())
        module = self.module_name(file)
        package = module if file.endswith("/__init__.py") else module.rpartition(".")[0]

        def filled(target: Target) -> Target:
            first, *rest = [p if p is None else p.replace(PACKAGE, package).replace(MODULE, module) for p in target]
            return first if first is None else self.absolute(first, file), *rest

        return replace(call, targets=tuple(map(filled, call.targets)), also=tuple(map(filled, call.also)))

    def _keeps(self, file: str, key: str) -> bool:
        """Whether a name of this module keeps the value in the source: no other file mentions it, and no code that can
        get at the module writes to a name that it does not show."""
        if (file, key) not in self._kept:
            word = re.compile(rb"\b" + re.escape(key.encode()) + rb"\b")
            self._kept[file, key] = not loads(self._tree[file].data).rewrites and not any(
                word.search(f.data) or loads(f.data).rewrites and file in self.taken(path)
                for path, f in self._tree.items() if path != file and path.endswith(".py"))
        return self._kept[file, key]

    def targets(self, parts: Target) -> set[str]:
        """The files that a run-time import can run. Only a name that is written out names one module."""
        if None not in parts and parts[0] != PATH:
            return set(self.files("".join(p or "" for p in parts).replace(":", ".")))
        pattern = "".join(".*" if p is None else re.escape(p) for p in parts)
        if pattern not in self._fits:
            if parts[0] == PATH:
                self._fits[pattern] = self._placed(parts[1:])
            else:
                test = re.compile(pattern, re.DOTALL).fullmatch
                found = [(above, f) for key, places in self._same.items() if test(key) for above, f in places.items()]
                on_path = [f for above, f in found if above in self._search()]
                self._fits[pattern] = {r for f in on_path or [f for _, f in found] for r in self._run(f)}
        return self._fits[pattern]

    def _placed(self, parts: Target) -> set[str]:
        """The files that a path can mean. The folder that it starts from is not known, and case can make no difference.
        A part that is not written out can have .. in it, so only what follows the last one counts."""
        text = "".join("\0" if p is None else p for p in parts).replace("\\", "/").lower()
        sources = {f: f"/{f}".lower() for f in self._tree if f.endswith(".py")}
        if "\0" in text:
            end = text.rpartition("\0")[2]
            return {f for f, place in sources.items() if place.endswith(posixpath.normpath(end) if end else "")}
        path = posixpath.normpath(text)
        if _ABSOLUTE.match(path):
            return {f for f, place in sources.items() if f"/{path}".endswith(place)}
        while path.startswith("../"):
            path = path[3:]
        return {f for f, place in sources.items() if place.endswith(f"/{path}")}

    def _spelled(self, text: str) -> list[str]:
        """The files behind a text that is the import path of a module, or of something that a module defines."""
        path = text.replace(":", ".")
        parts = path.split(".")
        for size in range(len(parts), 0, -1):
            if found := self._where(".".join(parts[:size])):
                return self.files(path) if size == len(parts) or any(parts[size] in self._table(f) for f in found) else []
        return []

    def _next(self, file: str) -> tuple[set[str], ...]:
        """What code in this file loads: by an import, by a name of which a part is written out, by any other name or
        path, by a changed search path, and by code outside the tree, which can import any module of a search folder."""
        if file not in self._edges:
            found = loads(self._tree[file].data)
            every = {f for f in self._tree if f.endswith(".py")}
            named = {f for text in found.texts for f in self._spelled(text)}
            wide = set(every) if found.any_file or self._borrows(file) else set()
            outside = any(self._outside(p) for p in found.imports)
            for call in (self._filled(c, file) for _, c in found.calls if c.runs):
                for parts in (*call.targets, *call.also):
                    files = self.targets(parts)
                    if None in parts and parts[0] and parts[0] != PATH:  # the package is there for sure
                        files = {*files, *self.files(parts[0].rpartition(".")[0])}
                    (wide if parts == ANYTHING or parts[0] == PATH and None in parts else named).update(files)
                    if not files and parts in call.targets and not any(map(self.targets, call.also)):  # runpy.run_path("folder")
                        outside |= self._outside(parts[0] or "")
            self._edges[file] = (self._imported(file), named, wide, every if found.moves else set(),
                                 self.importable() if outside else set())
        return self._edges[file]

    def _imported(self, file: str) -> set[str]:
        return {f for p in loads(self._tree[file].data).imports for f in self.files(self.absolute(p, file))}

    def _borrows(self, file: str) -> bool:
        """Whether code in this file can use a loader that another file has imported. It has no name of a loader then."""
        if self._lends is None:
            self._lends = {}
            for source in self._tree:
                for key, path in loads(self._tree[source].data).exports if source.endswith(".py") else ():
                    self._lends.setdefault(source, {}).setdefault(key, set()).add(path)
                    self._lent.setdefault(key, set()).add(path)
        data = self._tree[file].data
        if not any(key.encode() in data for key in self._lent) and not (self._lent and ASKS.search(data)):
            return False
        uses, asks, itself = borrows(data)
        return itself and file in self._lends or any(self._is_lent(self.absolute(p, file)) for p in (
            *loads(data).imports, *uses)) or asks and self._leaked()

    def _is_lent(self, path: str) -> bool:
        lends = self._lends or {}
        for _ in range(_MAX_STEPS):
            source, rest = ("", path.split(".")[1:]) if path.startswith("?") else self._split(path)
            if not source or not rest:
                break
            if rest[0] in (names := lends.get(source, {})):
                return any(loader(canonical(".".join([p, *rest[1:]]))) for p in names[rest[0]])
            stmt = self._table(source).get(rest[0])
            if not isinstance(stmt, (ast.Import, ast.ImportFrom)):
                if stmt is not None:
                    return False
                break
            path = ".".join([self._import(stmt, rest[0], source), *rest[1:]])
        return bool(source or path.startswith("?")) and any(
            shows_loader(".".join([p, *rest[at + 1:]])) for at, key in enumerate(rest) for p in self._lent.get(key, ())) and (
                bool(source) or self._leaked())

    def _leaked(self) -> bool:
        """Whether any code hands on a module with a loader as an object. Then its attributes can be used without its name."""
        if self._leaks is None:
            handed: set[str] = set()
            files: set[str] = set()
            words = {self.module_name(f).split(".")[-1].encode() for f in self._lends or ()}
            for file in (f for f, source in self._tree.items() if f.endswith(".py") and any(w in source.data for w in words)):
                found = loads(self._tree[file].data)
                handed |= {self.absolute(p, file) for p in borrows(self._tree[file].data)[0]}
                handed |= {self.absolute(p[:-1], file).rstrip(".") for p in found.imports if p.endswith("*")}
                files |= {f for _, c in found.calls for parts in self._filled(c, file).targets if parts != ANYTHING for f in self.targets(parts)}
            self._leaks = any(f in (self._lends or {}) for f in files | {self._files.get(path, "") for path in handed})
        return self._leaks

    def opens(self, file: str) -> bool:
        """Whether code in this file can import any module by its name."""
        return self._borrows(file) or any(ANYTHING in self._filled(c, file).targets for _, c in loads(self._tree[file].data).calls if c.runs)

    def alias(self, path: str) -> str:
        """The path behind the names that files of the tree import it by: util.load is importlib.import_module."""
        for _ in range(_MAX_STEPS):
            file, rest = self._split(path)
            stmt = self._table(file).get(rest[0]) if file and rest else None
            if not isinstance(stmt, (ast.Import, ast.ImportFrom)):
                break
            path = ".".join([self._import(stmt, rest[0], file), *rest[1:]])
        return path

    def _outside(self, path: str) -> bool:
        first = path.split(".")[0]
        return path == PATH or bool(first) and first not in sys.stdlib_module_names and first not in _RUNNERS and not self.files(path)

    def importable(self) -> set[str]:
        if self._on_path is None:
            self._on_path = {f for places in self._same.values() for above, f in places.items() if above in self._search()}
        return self._on_path

    def reach(self, start: Iterable[str], kinds: Callable[[str], int]) -> set[str]:
        """Every file that code in these files can load, now or later. kinds tells how many of these ways count for a file."""
        waiting, seen = list(start), set()
        while waiting:
            file = waiting.pop()
            if file not in seen:
                seen.add(file)
                for found in self._next(file)[:kinds(file)]:
                    waiting += found - seen
        return seen
