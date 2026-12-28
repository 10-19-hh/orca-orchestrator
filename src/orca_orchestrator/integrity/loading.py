"""What a source can load: its imports, and the modules or files that it only names while it runs.

A name that is written out is compared with the files of the tree. A part that is not written out can be
anything, so such a name stands for every file that it can still fit. The sources are only parsed.
"""

from __future__ import annotations

import ast
import re
import warnings
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import product

from .assertions import name
from .discovery import imported_names, imported_paths

Target = tuple[str | None, ...]  # the parts of a module name or path. None is a part that is not written out
Place = tuple[int, int, int | None, int | None]
PACKAGE, MODULE, PATH = "\0", "\1", "\2"  # __package__, __name__, and the start of a file path
ANYTHING: Target = (None,)
ANY_FILE: Target = (PATH, None)
IMPORTS = frozenset({"importlib.import_module", "importlib.__import__", "__import__"})
_FINDS = frozenset({"importlib.util.find_spec", "importlib.find_loader", "pkgutil.find_loader", "pkgutil.get_loader"})
BY_NAME = IMPORTS | _FINDS | {"pkgutil.resolve_name", "pydoc.locate", "pydoc.safeimport", "runpy.run_module"}
BY_PATH = {"importlib.util.spec_from_file_location": 1, "importlib.machinery.SourceFileLoader": 1, "runpy.run_path": 0,
           "imp.load_source": 1}  # position of the path
# These run a module that another call has found. That call has the name.
_FINDERS = _FINDS | {"importlib.util.spec_from_file_location", "importlib.machinery.SourceFileLoader"}
_RUNS = re.compile(rb"\b(?:exec_module|load_module)\b")
# Everything in these modules can load code that is chosen at run time, except the names below.
_LOADERS = frozenset({"importlib", "pkgutil", "pydoc", "runpy", "imp", "zipimport", "pickle", "shelve"})
_LOADS_NOTHING = tuple(f"{module}.{key}." for module, keys in {
    "importlib": "reload invalidate_caches abc resources",
    "importlib.machinery": "ModuleSpec all_suffixes SOURCE_SUFFIXES BYTECODE_SUFFIXES EXTENSION_SUFFIXES",
    "importlib.metadata": "version metadata files distribution distributions requires packages_distributions PackageNotFoundError",
    "importlib.util": "module_from_spec resolve_name cache_from_source source_from_cache source_hash decode_source MAGIC_NUMBER",
    "pkgutil": "iter_modules get_data extend_path ModuleInfo",
    "pickle": "dump dumps Pickler PickleError PicklingError UnpicklingError HIGHEST_PROTOCOL DEFAULT_PROTOCOL",
}.items() for key in keys.split())
REGISTRY = "sys.modules"  # sys.modules[key] and sys.modules.get(key) give a module that something else has loaded
_CAN_LOAD = re.compile(rb"\b(?:__import__|modules|" + "|".join(sorted(_LOADERS)).encode() + rb")\b")
# Code with one of these can run a file that is not in an import folder.
_ANY_FILE = frozenset({*(p.split(".")[-1] for p in BY_PATH), "spec_from_loader", "SourcelessFileLoader", "FileFinder", "exec",
                       "eval", "addsitedir", "meta_path", "path_hooks", "zipimporter", "__path__"})
_SPELLS = re.compile(r"[^\s./\\:]+(?:[.:][^\s./\\:]+)+")  # package.module, or package.module:name
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_READS = {"get", "items", "keys", "values"}
_MAX_NAMES = 64  # different names that one call can get


@lru_cache(maxsize=1024)
def parse(data: bytes) -> ast.Module | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.parse(data.decode("utf-8-sig"), filename="<verification-input>")
    except (SyntaxError, ValueError, RecursionError, OverflowError, MemoryError):
        return None


@dataclass(frozen=True)
class Call:
    """What one call of a loader can get."""

    targets: tuple[Target, ...] = (ANYTHING,)
    constants: frozenset[str] = frozenset()  # names of the module that must keep their value for that
    runs: bool = True  # False if it only looks for the module


@dataclass(frozen=True)
class Loads:
    imports: tuple[str, ...] = ()  # by any code in the source, as written
    texts: tuple[str, ...] = ()  # texts that can name a module, or something in a module
    calls: tuple[tuple[Place, Call], ...] = ()
    any_file: bool = False  # it can run a file from any folder
    moves: bool = False  # it can change the folders that imports search
    rewrites: bool = False  # it can replace a name of a module without showing which one
    places: dict[Place, Call] = field(default_factory=dict, compare=False)


def loader(path: str) -> bool:
    """Whether this function or module can load code that is chosen at run time."""
    return path in IMPORTS or path.split(".")[0] in _LOADERS and not f"{path}.".startswith(_LOADS_NOTHING)


def place(node: ast.expr) -> Place:
    return node.lineno, node.col_offset, node.end_lineno, node.end_col_offset


class _Texts:
    """The texts that an expression can be, as far as the source shows it."""

    def __init__(self, module: ast.Module) -> None:
        self.module = module
        self.above: dict[ast.AST, ast.AST] = {c: n for n in ast.walk(module) for c in ast.iter_child_nodes(n)}
        self.bound: dict[str, list[ast.AST]] = {}
        for node in ast.walk(module):
            keys = [node.id] if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load) else (
                [node.arg] if isinstance(node, ast.arg) else [*node.names] if isinstance(node, (ast.Global, ast.Nonlocal)) else
                [k for k, _ in imported_names(node)] if isinstance(node, (ast.Import, ast.ImportFrom)) else
                [k for k in (getattr(node, "name", None), getattr(node, "rest", None)) if isinstance(k, str)])
            for key in keys:
                self.bound.setdefault(key, []).append(node)
        self.constants: set[str] = set()

    def _scope(self, node: ast.AST) -> ast.AST:
        while (node := self.above.get(node, self.module)) is not self.module and not isinstance(node, _SCOPES):
            pass
        return node

    def _inside(self, node: ast.AST, scope: ast.AST) -> bool:
        while node is not scope and node in self.above:
            node = self.above[node]
        return node is scope

    def _lookup(self, node: ast.Name, steps: int) -> list[ast.expr] | None:
        """The values of a name that is bound once. Code elsewhere can only change what the module or a container holds."""
        scope: ast.AST = node
        while scope is not self.module:
            scope = self._scope(scope)
            bound = [b for b in self.bound.get(node.id, ()) if (
                self._inside(b, scope) if scope is not self.module else self._scope(b) is scope or isinstance(b, ast.Global))]
            if bound:
                break
        if len(bound) != 1 or not isinstance(bound[0], ast.Name) or self._scope(bound[0]) is not scope:
            return None
        values = self._bound_to(bound[0], steps)
        if values and any(not isinstance(v, (ast.Constant, ast.JoinedStr, ast.BinOp)) for v in values):
            uses = [n for n in ast.walk(scope) if isinstance(n, ast.Name) and n.id == node.id and n is not bound[0]]
            inner = [n for v in values for c in ast.iter_child_nodes(v) for n in ast.walk(c)]
            if any(isinstance(n, (ast.List, ast.Dict, ast.Set, ast.Call)) for n in inner) or not all(self._only_read(n) for n in uses):
                return None
        if values and scope is self.module:
            self.constants.add(node.id)
        return values

    def _only_read(self, node: ast.Name) -> bool:
        above = self.above[node]
        if isinstance(above, ast.Attribute):
            return above.attr in _READS and isinstance(self.above[above], ast.Call)
        return isinstance(above, ast.Compare) or isinstance(above, ast.Subscript) and isinstance(above.ctx, ast.Load) or (
            isinstance(above, (ast.For, ast.comprehension)) and above.iter is node) or (
            isinstance(above, ast.Call) and name(above.func) in {"len", "sorted", "list", "tuple", "set"})

    def _bound_to(self, node: ast.Name, steps: int) -> list[ast.expr] | None:
        above, chain = self.above[node], [node]
        while isinstance(above, (ast.Tuple, ast.List)):  # module, key = TABLE[name]
            chain.append(above)  # type: ignore[arg-type]
            above = self.above[above]
        if isinstance(above, ast.Assign) and chain[-1] in above.targets or isinstance(above, (ast.AnnAssign, ast.NamedExpr)):
            values = self.values(above.value, steps - 1) if above.value else None
        elif isinstance(above, (ast.For, ast.comprehension)) and above.target is chain[-1]:
            values = self._items(above.iter, steps - 1)
        else:
            return None
        for outer, inner in zip(chain[:0:-1], chain[-2::-1]):
            at = outer.elts.index(inner)  # type: ignore[attr-defined]
            if values is None or any(not isinstance(v, (ast.Tuple, ast.List)) or len(v.elts) != len(outer.elts)  # type: ignore[attr-defined]
                                     or any(isinstance(e, ast.Starred) for e in v.elts) for v in values):
                return None
            values = [w for v in values for w in self.values(v.elts[at], steps - 1) or [v.elts[at]]]  # type: ignore[attr-defined]
        return values

    def _items(self, node: ast.expr, steps: int) -> list[ast.expr] | None:
        """What a loop over this gives."""
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in {"sorted", "list", "tuple", "set", "reversed"} and len(node.args) == 1:
                return self._items(node.args[0], steps)
            if not isinstance(node.func, ast.Attribute) or node.args or node.func.attr not in _READS - {"get"}:
                return None
            found: list[ast.expr] = []
            for table in self.values(node.func.value, steps) or [ast.Constant(None)]:
                if not isinstance(table, ast.Dict) or None in table.keys:
                    return None
                pairs = list(zip(table.keys, table.values))
                found += [ast.Tuple([k, v], ast.Load()) if node.func.attr == "items" else k if node.func.attr == "keys" else v
                          for k, v in pairs if k is not None]
            return found
        return self._parts_of(self.values(node, steps), keys=True)

    @staticmethod
    def _parts_of(values: list[ast.expr] | None, keys: bool = False) -> list[ast.expr] | None:
        found: list[ast.expr] = []
        for value in values or [ast.Constant(None)]:
            if isinstance(value, ast.Dict) and None not in value.keys:
                found += [k for k in value.keys if k is not None] if keys else value.values
            elif isinstance(value, (ast.Tuple, ast.List, ast.Set)) and not any(isinstance(e, ast.Starred) for e in value.elts):
                found += value.elts
            else:
                return None
        return found

    def values(self, node: ast.expr, steps: int = 8) -> list[ast.expr] | None:
        """The expressions that this one stands for. None if the source does not show all of them."""
        if steps <= 0:
            return None
        if isinstance(node, ast.Name) and node.id not in {"__name__", "__package__"}:
            return self._lookup(node, steps)
        if isinstance(node, ast.Subscript):
            return self._each(self._parts_of(self.values(node.value, steps - 1)), steps)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" and len(node.args) in {1, 2}:
            found = self._parts_of(self.values(node.func.value, steps - 1))
            return self._each([*found, *node.args[1:]] if found is not None else None, steps)
        if isinstance(node, (ast.IfExp, ast.BoolOp)):
            return self._each([node.body, node.orelse] if isinstance(node, ast.IfExp) else node.values, steps)
        return [node]

    def _each(self, nodes: list[ast.expr] | None, steps: int) -> list[ast.expr] | None:
        found = [self.values(n, steps - 1) for n in nodes or ()]
        return None if nodes is None or None in found else [v for vs in found for v in vs or ()]

    def parts(self, node: ast.expr | None, path: bool = False) -> set[Target]:
        """The texts that this can be, in parts."""
        if node is None:
            return {ANYTHING}
        found: set[Target] = set()
        for value in self.values(node) or [ast.Constant(None)]:
            pieces: list[set[Target]] = [{ANYTHING}]
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                pieces = [{(value.value.replace("\\", "/") if path else value.value,)}]
            elif isinstance(value, ast.JoinedStr):
                pieces = [self.parts(v.value) if isinstance(v, ast.FormattedValue) and v.conversion == -1 and not v.format_spec
                          else self.parts(v) for v in value.values] or [{("",)}]
            elif isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):
                pieces = [self.parts(value.left, path), self.parts(value.right, path)]
            elif isinstance(value, ast.Name):  # see values
                pieces = [{(PACKAGE if value.id == "__package__" else MODULE,)}]
            elif path and isinstance(value, ast.BinOp) and isinstance(value.op, ast.Div):
                pieces = [self.parts(value.left, path), {("/",)}, self.parts(value.right, path)]
            elif path and isinstance(value, ast.Call) and name(value.func).split(".")[-1] in {"str", "fspath", "Path", "join"} and value.args:
                joined = [p for a in value.args for p in ({("/",)}, self.parts(a, path))]
                pieces = joined[1:] if not any(isinstance(a, ast.Starred) for a in value.args) else pieces
            size = 1
            for piece in pieces:
                size *= len(piece)
            if size > _MAX_NAMES:
                return {ANYTHING}
            found |= {_joined(p for t in chosen for p in t) for chosen in product(*pieces)}
        return found if len(found) <= _MAX_NAMES else {ANYTHING}


def _joined(parts: Iterator[str | None]) -> Target:
    found: list[str | None] = []
    for part in parts:
        if found and (part is None) == (found[-1] is None):
            found[-1] = None if part is None else f"{found[-1]}{part}"
        else:
            found.append(part)
    return tuple(found)


def _names(node: ast.Call, path: str, texts: _Texts) -> Iterator[Target]:
    """What this call of a loader gets. A leading dot stands for the package of the file."""
    given = {k.arg: k.value for k in node.keywords}
    spread = None in given or any(isinstance(a, ast.Starred) for a in node.args)
    if path in BY_PATH:
        at = BY_PATH[path]
        arg = node.args[at] if len(node.args) > at else next((v for k, v in given.items() if k and "path" in k or k == "location"), None)
        yield from ((ANY_FILE if spread or t == ANYTHING else (PATH, *t)) for t in texts.parts(arg, path=True))
        return
    if path not in BY_NAME or spread or "level" in given or len(node.args) > 4:
        yield ANYTHING
        return
    own = texts.parts(node.args[1] if len(node.args) > 1 else given.get("package"))
    for found in texts.parts(node.args[0] if node.args else next((v for k, v in given.items() if k != "package"), None)):
        first = found[0] or ""
        rest = first.lstrip(".")
        for package in own if rest != first else ():
            if package in {(PACKAGE,), (MODULE,)}:
                yield found
            elif len(package) != 1 or package[0] is None:
                yield None, f".{rest}", *found[1:]
            else:
                above = package[0].split(".")
                yield ".".join([*above[:len(above) - (len(first) - len(rest)) + 1], rest]), *found[1:]
        if rest == first:
            yield found


@lru_cache(maxsize=4096)
def loads(data: bytes) -> Loads:
    module = parse(data)
    if module is None:
        return Loads()
    nodes = list(ast.walk(module))
    statements = [n for n in nodes if isinstance(n, (ast.Import, ast.ImportFrom))]
    spelled = {n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)
               and len(n.value) < 200 and _SPELLS.fullmatch(n.value)}
    calls: list[tuple[Place, Call]] = []
    seen: set[int] = set()
    if _CAN_LOAD.search(data):
        known = {key: path for stmt in statements for key, path in imported_names(stmt)}
        used = {id(n.func): n for n in nodes if isinstance(n, ast.Call)}
        inner = {id(n.value) for n in nodes if isinstance(n, ast.Attribute)}
        taken = {id(n.value): n for n in nodes if isinstance(n, ast.Subscript)}
        calls += [((0, 0, 0, 0), Call()) for s in statements for a in s.names
                  if isinstance(s, ast.ImportFrom) and loader(s.module or "") and a.name == "*"]
        runs, texts = bool(_RUNS.search(data)), None
        for node in nodes:
            if isinstance(node, (ast.Name, ast.Attribute)) and id(node) not in inner and (dotted := name(node)):
                first, dot, rest = dotted.partition(".")
                path = (known.get(first, first if first == "__import__" else "") + dot + rest).removeprefix("builtins.")
                call, entry = used.get(id(node)), taken.get(id(node))
                if path == REGISTRY and entry or path == f"{REGISTRY}.get" and call and call.args:
                    found, key = (entry, entry.slice) if entry else (call, call.args[0])  # type: ignore[union-attr]
                    texts = texts or _Texts(module)
                    texts.constants = set()
                    fits = tuple(sorted(texts.parts(key), key=str))
                    calls.append((place(found), Call(fits, frozenset(texts.constants), runs=False)))  # type: ignore[arg-type]
                    if any(len(t) == 1 and t[0] and loader(t[0]) for t in fits):  # sys.modules["importlib"]
                        calls.append(((0, 0, 0, 0), Call()))
                if not loader(path):
                    continue
                seen.add(id(node))
                texts = texts or _Texts(module)
                texts.constants = set()
                targets = tuple(sorted(set(_names(call, path, texts)), key=str)) if call else (  # it can get any name later
                    ANY_FILE if path in BY_PATH else ANYTHING,)
                calls.append((place(call or node), Call(targets, frozenset(texts.constants), runs or not call or path not in _FINDERS)))
        if runs and not any(p in _FINDERS for p in known.values()) and not any(f.split(".")[-1].encode() in data for f in _FINDERS):
            calls.append(((0, 0, 0, 0), Call()))
    return Loads(tuple(dict.fromkeys(p for s in statements for p in imported_paths(s))), tuple(sorted(spelled)), tuple(calls),
                 any(_any_file(n) for n in nodes if id(n) not in seen), any(_moves(n) for n in nodes),
                 any(_rewrites(n) for n in nodes), dict(calls))


def _any_file(node: ast.AST) -> bool:
    if isinstance(node, ast.ImportFrom):
        return any(a.name in _ANY_FILE and f"{node.module}.{a.name}" not in BY_PATH for a in node.names)
    return isinstance(node, ast.Attribute) and node.attr in _ANY_FILE or isinstance(node, ast.Name) and node.id in _ANY_FILE


def _moves(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute) and name(node) == "sys.path" or isinstance(node, ast.ImportFrom) and (
        node.module == "sys" and any(a.name in {"path", "*"} for a in node.names))


def _rewrites(node: ast.AST) -> bool:
    if isinstance(node, ast.Call):
        called = name(node.func).split(".")[-1]
        at = {"setattr": 1, "delattr": 1, "object": 1, "__setattr__": 0, "__delattr__": 0, "patch": 0}.get(called)
        return at is not None and len(node.args) > at and not isinstance(node.args[at], ast.Constant)
    return isinstance(node, ast.Name) and node.id in {"globals", "vars"} or isinstance(node, ast.Attribute) and node.attr == "__dict__"
