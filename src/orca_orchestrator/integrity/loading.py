"""What a source can load: its imports, and the modules or files that it only names while it runs.

A name that is written out is compared with the files of the tree. A part that is not written out can be
anything, so such a name stands for every file that it can still fit. A loader that is used in a way that this
module cannot follow can get any name. The sources are only parsed.
"""

from __future__ import annotations

import ast
import re
import warnings
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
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
# These import the package of their first argument, but do not return it.
_IN_PACKAGE = frozenset({"pkgutil.get_data", *(f"importlib.resources.{key}" for key in (
    "files", "open_text", "open_binary", "read_text", "read_binary", "path", "contents", "is_resource"))})
BY_NAME = IMPORTS | _FINDS | _IN_PACKAGE | {"pkgutil.resolve_name", "pydoc.locate", "pydoc.safeimport", "runpy.run_module"}
BY_PATH = {"importlib.util.spec_from_file_location": 1, "importlib.machinery.SourceFileLoader": 1, "runpy.run_path": 0,
           "imp.load_source": 1}  # position of the path
# These run a module that another call has found. That call has the name.
_FINDERS = _FINDS | {"importlib.util.spec_from_file_location", "importlib.machinery.SourceFileLoader"}
_RUNS = re.compile(rb"\b(?:exec_module|load_module)\b")
# Everything in these modules can load code that is chosen at run time, except the names below.
_LOADERS = frozenset({"importlib", "pkgutil", "pydoc", "runpy", "imp", "zipimport", "pickle", "_pickle", "shelve"})
_LOADS_NOTHING = tuple(f"{module}.{key}." for module, keys in {
    "importlib": "reload invalidate_caches abc resources",
    "importlib.machinery": "ModuleSpec all_suffixes SOURCE_SUFFIXES BYTECODE_SUFFIXES EXTENSION_SUFFIXES",
    "importlib.metadata": "version metadata files distribution distributions requires packages_distributions PackageNotFoundError",
    "importlib.util": "module_from_spec resolve_name cache_from_source source_from_cache source_hash decode_source MAGIC_NUMBER",
    "pkgutil": "iter_modules get_data extend_path ModuleInfo",
    "pickle": "dump dumps Pickler PickleError PicklingError UnpicklingError HIGHEST_PROTOCOL DEFAULT_PROTOCOL",
}.items() for key in keys.split())
# What an object of unclear type must have to count as one of these modules: x.metadata.get(...) is something else.
_FUNCTIONS = BY_NAME | {*BY_PATH, "pickle.load", "pickle.loads", "pickle.Unpickler", "shelve.open", "importlib.metadata.entry_points"}
# These import what a text names. A name that is written out counts anywhere, so only a text that is not shown matters here.
_IMPORTS_TEXT = {"unittest.mock.patch", "mock.patch", "mocker.patch", "unittest.mock.patch.dict", "mock.patch.dict", "mocker.patch.dict",
                 "unittest.mock.patch.multiple", "mock.patch.multiple", "mocker.patch.multiple", "xml.sax.make_parser",
                 "logging.config.dictConfig", "logging.config.fileConfig"}
_FINDS_TESTS = {"loadTestsFromName", "loadTestsFromNames"}  # methods of any test loader
_MAIN = {"unittest.main", "unittest.TestProgram"}
# These run code that is a text, or code in the documentation of a module.
_RUNS_TEXT = {"logging.config.DictConfigurator", "logging.config.BaseConfigurator", "code.InteractiveInterpreter", "code.InteractiveConsole",
              "types.FunctionType", "trace.Trace", "bdb.Bdb", "pdb.Pdb", "pdb.run", "pdb.runeval", "pdb.runcall",
              *(f"timeit.{key}" for key in ("timeit", "repeat", "Timer")), *(f"{m}.{key}" for m in ("cProfile", "profile") for key in ("run", "runctx")),
              *(f"doctest.{key}" for key in ("testmod", "testfile", "testsource", "DocTestSuite", "DocFileSuite", "DocTestFinder", "DocTestParser",
                                         "run_docstring_examples"))}
_PLAIN = {"level", "filename", "format", "datefmt", "fmt", "style", "propagate", "mode", "encoding", "when", "interval", "maxBytes",
          "backupCount", "delay"}  # parts of a logging configuration that never name a class
REGISTRY = "sys.modules"  # sys.modules[key] and sys.modules.get(key) give a module that something else has loaded
_CAN_LOAD = re.compile(rb"\b(?:__import__|modules|patch|make_parser|discover|TestProgram|main\((?!\s*\))|" + "|".join(sorted(
    {*_LOADERS, *_FINDS_TESTS, *(p.split(".")[0] for p in _RUNS_TEXT)})).encode() + rb")\b")
# Code with one of these can run a file that is not in an import folder.
_ANY_FILE = frozenset({*(p.split(".")[-1] for p in BY_PATH), "spec_from_loader", "SourcelessFileLoader", "FileFinder", "exec",
                       "eval", "addsitedir", "meta_path", "path_hooks", "zipimporter", "__path__"})
_SPELLS = re.compile(r"[^\s./\\:]+(?:[.:][^\s./\\:]+)+")  # package.module, or package.module:name
_HOLES = re.compile(r"%s|%\(\w+\)s|\{\w*\}")  # "package.%s" % name, "package.{}".format(name)
_LONGEST = 200  # characters of a text that can be the name of a module
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_OBJECTS = (ast.Attribute, ast.Dict, ast.DictComp)
_READS = {"get", "items", "keys", "values"}
_ASKS = {"getattr", "vars", "getmembers", "getattr_static"}
ASKS = re.compile(rb"\b(?:getattr|vars|getmembers|getattr_static|attrgetter|methodcaller|globals|locals|__dict__)\b")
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
    also: tuple[Target, ...] = ()  # what it loads next to that, such as the submodules in the fromlist of __import__


@dataclass(frozen=True)
class Loads:
    imports: tuple[str, ...] = ()  # by any code in the source, as written
    texts: tuple[str, ...] = ()  # texts that can name a module, or something in a module
    calls: tuple[tuple[Place, Call], ...] = ()
    any_file: bool = False  # it can run a file from any folder
    moves: bool = False  # it can change the folders that imports search
    rewrites: bool = False  # it can replace a name of a module without showing which one
    exports: frozenset[tuple[str, str]] = frozenset()  # names in this file for a loader, which other files can use, and its path
    places: dict[Place, Call] = field(default_factory=dict, compare=False)


def loader(path: str) -> bool:
    """Whether this function or module can load and return code that is chosen at run time."""
    return path in IMPORTS or path.split(".")[0] in _LOADERS and not f"{path}.".startswith(_LOADS_NOTHING)


def canonical(path: str) -> str:
    """The usual path of a loader or sys.modules that is reached through another module: util.importlib.import_module."""
    parts = path.removeprefix("builtins.").split(".")
    for at, part in enumerate(parts):
        rest = ".".join(parts[at:])
        if part in _LOADERS or part == "__import__" or rest.startswith(REGISTRY):
            return rest
    return "importlib.import_module" if parts[-1] == "import_module" else ".".join(parts)


def place(node: ast.expr) -> Place:
    return node.lineno, node.col_offset, node.end_lineno, node.end_col_offset


class _Texts:
    """The texts that an expression can be, as far as the source shows it."""

    def __init__(self, module: ast.Module, nodes: list[ast.AST]) -> None:
        self.module, self._nodes = module, nodes
        self.constants: set[str] = set()

    @cached_property
    def above(self) -> dict[ast.AST, ast.AST]:
        return {c: n for n in self._nodes for c in ast.iter_child_nodes(n)}

    @cached_property
    def bound(self) -> dict[str, list[ast.AST]]:
        found: dict[str, list[ast.AST]] = {}
        for node in self._nodes:
            keys = [node.id] if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load) else (
                [node.arg] if isinstance(node, ast.arg) else [*node.names] if isinstance(node, (ast.Global, ast.Nonlocal)) else
                [k for k, _ in imported_names(node)] if isinstance(node, (ast.Import, ast.ImportFrom)) else
                [k for k in (getattr(node, "name", None), getattr(node, "rest", None)) if isinstance(k, str) and not isinstance(node, ast.alias)])
            for key in keys:
                found.setdefault(key, []).append(node)
        return found

    def _scope(self, node: ast.AST) -> ast.AST:
        """The function around a node, or the module. Defaults and decorators run outside of their function."""
        inner, outside = node, False
        while (above := self.above.get(inner)) is not None:
            if isinstance(above, ast.arguments):
                outside = not isinstance(node, ast.arg)
            elif isinstance(above, _SCOPES):
                if not outside and (isinstance(above, ast.Lambda) or inner not in above.decorator_list and inner is not above.returns):
                    return above
                outside = False
            inner = above
        return self.module

    def hides(self, node: ast.AST) -> bool:
        """Whether a binding hides the same name of the scopes around it. In a class body or a comprehension it does not."""
        above = self.above.get(node)
        while isinstance(above, (ast.Tuple, ast.List, ast.Starred)):
            above = self.above.get(above)
        if isinstance(above, ast.comprehension):
            return False
        while above is not None and not isinstance(above, (*_SCOPES, ast.ClassDef)):
            above = self.above.get(above)
        return not isinstance(above, ast.ClassDef)

    def imported(self, node: ast.Name) -> set[str]:
        """The import paths that a name can stand for here. In one scope, every binding counts."""
        found: set[str] = set()
        bound = self.bound.get(node.id, [])
        moved = any(isinstance(b, (ast.Global, ast.Nonlocal)) for b in bound)
        scope: ast.AST = node
        while True:
            scope = self._scope(scope)
            here = [b for b in bound if moved or self._scope(b) is scope]
            found |= {p for b in here if isinstance(b, (ast.Import, ast.ImportFrom)) for k, p in imported_names(b) if k == node.id}
            if scope is self.module or moved or any(map(self.hides, here)):
                return found

    def is_object(self, node: ast.expr) -> bool:
        """Whether this is an object and not a text, as far as the source shows it: os.environ, a class, a table."""
        if isinstance(node, ast.Name):
            bound = self.bound.get(node.id, [])
            return bool(bound) and all(isinstance(b, (ast.Import, ast.ImportFrom, ast.ClassDef, *_SCOPES[:2])) or isinstance(
                above := self.above.get(b), ast.Assign) and isinstance(above.value, _OBJECTS) for b in bound)
        return isinstance(node, _OBJECTS)

    def shows(self, node: ast.expr | None) -> bool:
        """Whether the source shows every name of a class or function in this table or list."""
        if isinstance(node, ast.Name):
            bound = self.bound.get(node.id, [])
            uses = [n for n in self.above if isinstance(n, ast.Name) and n.id == node.id and isinstance(n.ctx, ast.Load)]
            return len(bound) == 1 and isinstance(above := self.above.get(bound[0]), ast.Assign) and bound[0] in above.targets and (
                not isinstance(above.value, ast.Name)) and self.shows(above.value) and all(
                    self._only_read(n) or isinstance(self.above[n], ast.Call) for n in uses)
        if isinstance(node, ast.Dict):
            return all(isinstance(k, ast.Constant) and (k.value in _PLAIN or self.shows(v)) for k, v in zip(node.keys, node.values))
        if isinstance(node, (ast.List, ast.Tuple)):
            return all(map(self.shows, node.elts))
        return isinstance(node, ast.Constant) or node is not None and _written(node) is not None

    def _inside(self, node: ast.AST, scope: ast.AST) -> bool:
        while node is not scope and node in self.above:
            node = self.above[node]
        return node is scope

    def _lookup(self, node: ast.Name, steps: int) -> list[ast.expr] | None:
        """The values of a name, if every binding shows them. Code elsewhere can only change what the module or a container holds."""
        scope: ast.AST = node
        while scope is not self.module:
            scope = self._scope(scope)
            bound = [b for b in self.bound.get(node.id, ()) if (
                self._inside(b, scope) if scope is not self.module else self._scope(b) is scope or isinstance(b, ast.Global))]
            if bound:
                break
        values: list[ast.expr] = []
        for each in bound:
            found = self._bound_to(each, steps) if isinstance(each, ast.Name) and self._scope(each) is scope else None
            if found is None:
                return None
            values += found
        if not bound:
            return None
        if values and any(not isinstance(v, (ast.Constant, ast.JoinedStr, ast.BinOp)) for v in values):
            uses = [n for n in ast.walk(scope) if isinstance(n, ast.Name) and n.id == node.id and n not in bound]
            inner = [n for v in values for c in ast.iter_child_nodes(v) for n in ast.walk(c)]
            if any(isinstance(n, (ast.List, ast.Dict, ast.Set, ast.Call)) for n in inner) or (
                    not all(isinstance(v, ast.Tuple) for v in values) and not all(self._only_read(n) for n in uses)):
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
                          else self.parts(v) for v in value.values]
            elif isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):
                pieces = [self.parts(value.left, path), self.parts(value.right, path)]
            elif isinstance(value, ast.Name):  # see values
                pieces = [{(PACKAGE if value.id == "__package__" else MODULE,)}]
            elif path and isinstance(value, ast.BinOp) and isinstance(value.op, ast.Div):
                pieces = [self.parts(value.left, path), {("/",)}, self.parts(value.right, path)]
            elif path and isinstance(value, ast.Call) and name(value.func).split(".")[-1] in {"str", "fspath", "Path", "join"} and value.args:
                if not any(isinstance(a, ast.Starred) for a in value.args):
                    pieces = []
                    for arg in value.args:
                        pieces += [{("/",)}, self.parts(arg, path)] if pieces else [self.parts(arg, path)]
            elif isinstance(value, ast.BinOp) and isinstance(value.op, ast.Mod):
                pieces = _filled(value.left)
            elif isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "format":
                pieces = _filled(value.func.value)
            pieces = pieces or [{("",)}]  # f""
            size = 1
            for piece in pieces:
                size *= len(piece)
            if size > _MAX_NAMES:
                return {ANYTHING}
            found |= {_joined(p for t in chosen for p in t) for chosen in product(*pieces)}
        return found if len(found) <= _MAX_NAMES else {ANYTHING}


def _filled(text: ast.expr) -> list[set[Target]]:
    """The parts of a text with holes. Every hole can get anything."""
    shown = _HOLES.split(text.value) if isinstance(text, ast.Constant) and isinstance(text.value, str) else ["%"]
    if any(c in s for s in shown for c in "%{}"):
        return [{ANYTHING}]
    found: list[set[Target]] = [{(shown[0],)}]
    for piece in shown[1:]:
        found += [{ANYTHING}, {(piece,)}]
    return found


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
    if path in _IN_PACKAGE:
        given = {None if k in {"package", "anchor"} else k: v for k, v in given.items()}
        arg = node.args[0] if node.args else given.get(None)
        if arg is None or isinstance(arg, ast.Name) and texts.imported(arg):  # the caller, or a module that is loaded already
            return
    level = node.args[4] if len(node.args) > 4 else given.get("level", ast.Constant(0))
    if path not in BY_NAME or spread or not isinstance(level, ast.Constant) or level.value != 0:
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


def _next_to(node: ast.Call, path: str, texts: _Texts, targets: tuple[Target, ...]) -> Iterator[Target]:
    """What a call loads next to the module that it is asked for."""
    if path == "runpy.run_module":
        yield from (_joined(iter((*t, ".__main__"))) for t in targets)
    if path == "runpy.run_path":
        yield from ((PATH, *_joined(iter((*t[1:], "/__main__.py")))) for t in targets if t != ANY_FILE)
    if path.endswith("__import__"):
        given = node.args[3] if len(node.args) > 3 else next((k.value for k in node.keywords if k.arg == "fromlist"), None)
        items: set[Target] = set()
        for value in (texts.values(given) or [ast.Name("?", ast.Load())]) if given else ():
            if isinstance(value, (ast.Tuple, ast.List, ast.Set)) and not any(isinstance(e, ast.Starred) for e in value.elts):
                items |= {t for e in value.elts for t in texts.parts(e)}
            elif not isinstance(value, ast.Constant):
                items.add(ANYTHING)
        yield from (_joined(iter((*t, ".", *(ANYTHING if item == ("*",) else item)))) for t in targets for item in items)


def _written(node: ast.AST) -> str | None:
    """A text that can be the name of a module."""
    waiting, text = [node], ""
    while waiting:
        part = waiting.pop()
        if isinstance(part, ast.BinOp) and isinstance(part.op, ast.Add):
            waiting += [part.right, part.left]
        elif isinstance(part, ast.JoinedStr):
            waiting += part.values[::-1]
        elif isinstance(part, ast.Constant) and isinstance(part.value, str) and len(text) + len(part.value) <= _LONGEST:
            text += part.value
        else:
            return None
    return text if _SPELLS.fullmatch(text) else None


def _by_text(node: ast.Call, path: str, texts: _Texts, finds_tests: bool) -> Iterator[Target]:
    """What a call imports that gets the name of a module, function or class as a text."""
    called = path.split(".")[-1]
    arg = node.args[0] if node.args else next((k.value for k in node.keywords if path not in _MAIN or k.arg == "module"), None)
    if path in _RUNS_TEXT or called == "fileConfig":
        yield ANYTHING
    elif called == "discover" and finds_tests:  # a folder, or the name of a package
        for folder in texts.parts(arg, path=True):
            yield from (_joined(iter((PATH, *folder, "/", None))), _joined(iter((*folder, ".", None))))
    elif arg is not None and (path in _IMPORTS_TEXT | _MAIN or called in _FINDS_TESTS):
        if called in {"dictConfig", "loadTestsFromNames", "make_parser"}:
            yield from () if texts.shows(arg) else (ANYTHING,)
        elif called in {"patch", "loadTestsFromName"} or path in _MAIN or not texts.is_object(arg):
            yield from texts.parts(arg)


@lru_cache(maxsize=4096)
def loads(data: bytes) -> Loads:
    module = parse(data)
    if module is None:
        return Loads()
    nodes = list(ast.walk(module))
    statements = [n for n in nodes if isinstance(n, (ast.Import, ast.ImportFrom))]
    inner = {id(p) for n in nodes if isinstance(n, (ast.BinOp, ast.JoinedStr)) for p in ast.iter_child_nodes(n)}
    written = {t for n in nodes if isinstance(n, (ast.Constant, ast.BinOp, ast.JoinedStr)) and (
        isinstance(n, ast.Constant) or id(n) not in inner) and (t := _written(n))}
    calls, seen, exports = _calls(module, nodes, statements, data) if _CAN_LOAD.search(data) else ([], set(), frozenset())
    system = {key for s in statements for key, path in imported_names(s) if f".{path}".endswith(".sys")}
    return Loads(tuple(dict.fromkeys(p for s in statements for p in imported_paths(s))), tuple(sorted(written)), tuple(calls),
                 any(_any_file(n) for n in nodes if id(n) not in seen), any(_moves(n, system) for n in nodes),
                 any(_rewrites(n) for n in nodes), exports, dict(calls))


def _calls(module: ast.Module, nodes: list[ast.AST], statements: list[ast.Import | ast.ImportFrom],
           data: bytes) -> tuple[list[tuple[Place, Call]], set[int], frozenset[tuple[str, str]]]:
    """The calls of loaders, the nodes that they use, and the names that the file has for a loader."""
    calls: list[tuple[Place, Call]] = []
    seen: set[int] = set()
    texts, runs, unclear = _Texts(module, nodes), bool(_RUNS.search(data)), ((0, 0, 0, 0), Call())
    finds_tests = b"TestLoader" in data
    names: dict[str, set[str]] = {}
    for stmt in statements:
        for key, path in imported_names(stmt):
            names.setdefault(key, set()).add(path)
    exports = frozenset((k, canonical(p)) for k, paths in names.items() for p in paths if loader(canonical(p)))
    lent = {k for k, _ in exports}
    star = any(a.name == "*" for s in statements for a in s.names)
    if star and any(isinstance(s, ast.ImportFrom) and loader(s.module or "") and a.name == "*" for s in statements for a in s.names):
        calls.append(unclear)
    # Box.load(...) reaches what a class body imports. Nothing here follows that.
    if any(k in lent and not texts.hides(s) for s in statements for k, _ in imported_names(s)):
        calls.append(unclear)
    used = {id(n.func): n for n in nodes if isinstance(n, ast.Call)}
    inner = {id(n.value) for n in nodes if isinstance(n, ast.Attribute)}
    taken = {id(n.value): n for n in nodes if isinstance(n, ast.Subscript)}
    for node in nodes:
        if not isinstance(node, (ast.Name, ast.Attribute)) or id(node) in inner:
            continue
        if id(node) in used:
            head, _, rest = (name(node) or f"?.{getattr(node, 'attr', '')}").partition(".")
            texts.constants = set()
            fits = {t for p in names.get(head) or {head} for t in _by_text(used[id(node)], f"{p}.{rest}".rstrip("."), texts, finds_tests)}
            calls += [(place(used[id(node)]), Call(tuple(sorted(fits, key=str)), frozenset(texts.constants)))] if fits else []
        first: ast.expr = node
        while isinstance(first, ast.Attribute):
            first = first.value
        if not isinstance(first, ast.Name):  # __import__("importlib").import_module(...)
            if isinstance(node, ast.Attribute) and canonical(node.attr) in IMPORTS:
                calls.append((place(used.get(id(node), node)), Call()))
            continue
        rest = name(node)[len(first.id):]
        paths = {canonical(p + rest) for p in names.get(first.id, ())}
        if any(loader(p) or p in _IN_PACKAGE or p.startswith(REGISTRY) for p in paths) and len(texts.bound[first.id]) > 1:
            paths = {canonical(p + rest) for p in texts.imported(first)}
        if not paths and (first.id == "__import__" or star and first.id not in texts.bound or canonical(name(node)) in IMPORTS
                          and node is not first):
            paths = {canonical(name(node))}
        for path in sorted(paths):
            call, entry = used.get(id(node)), taken.get(id(node))
            taker = entry if path == REGISTRY else call if path == f"{REGISTRY}.get" and call and call.args else None
            if taker is not None:
                texts.constants = set()
                modules = texts.parts(taker.slice if isinstance(taker, ast.Subscript) else taker.args[0])
                calls.append((place(taker), Call(tuple(sorted(modules, key=str)), frozenset(texts.constants), runs=False)))
                if any(len(t) == 1 and t[0] and loader(t[0]) for t in modules):  # sys.modules["importlib"]
                    calls.append(unclear)
            if not loader(path) and path not in _IN_PACKAGE:
                continue
            seen.add(id(node))
            texts.constants = set()
            targets = tuple(sorted(set(_names(call, path, texts)), key=str)) if call else (  # it can get any name later
                ANY_FILE if path in BY_PATH else ANYTHING,)
            also = tuple(sorted(set(_next_to(call, path, texts, targets)), key=str)) if call else ()
            calls.append((place(call or node), Call(targets, frozenset(texts.constants), runs or not call or path not in _FINDERS, also)))
    if runs and not any(p in _FINDERS for ps in names.values() for p in ps) and not any(f.split(".")[-1].encode() in data for f in _FINDERS):
        calls.append(unclear)
    return calls, seen, exports


def shows_loader(path: str) -> bool:
    """Whether an object of unclear type that has these attributes can be a module of which the path is known."""
    return canonical(path) in _FUNCTIONS


@lru_cache(maxsize=4096)
def borrows(data: bytes) -> tuple[frozenset[str], bool, bool]:
    """How a source can use a loader that another file has imported: the import paths that it uses, with "?" for an object
    of unclear type; whether it asks for an attribute that it does not show; the same for its own names."""
    module = parse(data)
    nodes = list(ast.walk(module)) if module else []
    own: dict[str, set[str]] = {}
    for node in nodes:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for bound, path in imported_names(node):
                own.setdefault(bound, set()).add(path)
    other = {n.id for n in nodes if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load)} | {n.arg for n in nodes if isinstance(n, ast.arg)}
    found: set[str] = set()
    passed: set[int] = set()  # nodes that belong to a longer path, or to a call that does not use the object
    asks = itself = False
    for node in nodes:  # from the outside to the inside
        if isinstance(node, ast.Call):
            called = name(node.func).split(".")[-1]
            shown = len(node.args) > 1 and isinstance(node.args[1], ast.Constant)
            if called in {"object", "multiple", "reload", "hasattr", "setattr", "delattr"} and node.args:
                passed.add(id(node.args[0]))
            if called in {"attrgetter", "methodcaller"} and node.args:
                key = node.args[0].value if isinstance(node.args[0], ast.Constant) else None
                found |= {f"?.{key}"} if isinstance(key, str) else set()
                asks |= key is None
            if called in _ASKS:
                passed.add(id(node.func))
                if node.args and not shown and name(node.args[0]) not in {"self", "cls"}:
                    asks = True
                    itself |= isinstance(node.args[0], ast.Subscript) and name(node.args[0].value).endswith("modules")  # its own entry
        asks |= isinstance(node, ast.Name) and node.id in _ASKS and id(node) not in passed  # functools.partial(getattr, module, key)
        if isinstance(node, ast.Attribute) and node.attr == "__dict__":
            asks |= name(node.value) not in {"self", "cls"}
        if isinstance(node, (ast.Subscript, ast.Attribute)) and isinstance(node.ctx, ast.Load) and isinstance(node.value, ast.Call):
            itself |= name(node.value.func) in {"globals", "locals", "vars"} and not node.value.args
        if id(node) in passed or not isinstance(node, (ast.Name, ast.Attribute, ast.Call)):
            continue
        attrs: list[str] = []
        first: ast.AST = node
        while True:
            if isinstance(first, ast.Attribute):
                attrs.append(first.attr)
                first = first.value
            elif isinstance(first, ast.Call) and name(first.func) == "getattr" and len(first.args) > 1 and (
                    isinstance(first.args[1], ast.Constant)):
                attrs.append(str(first.args[1].value))
                first = first.args[0]
            else:
                break
            passed.add(id(first))
        attrs.reverse()
        attrs = attrs[:attrs.index("__dict__")] if "__dict__" in attrs else attrs
        if isinstance(first, ast.Name) and first.id in {"self", "cls"}:  # what an object has got came from a place that counts
            attrs = attrs[1:]
        elif isinstance(first, ast.Name):
            found |= {".".join([path, *attrs]) for path in own.get(first.id, ())}
            if first.id in own and first.id not in other:
                continue
            attrs = [first.id, *attrs] if "*" in own else attrs
        found |= {".".join(["?", *attrs])} if attrs else set()
    return frozenset(found), asks, itself


def _any_file(node: ast.AST) -> bool:
    if isinstance(node, ast.ImportFrom):
        return any(a.name in _ANY_FILE and f"{node.module}.{a.name}" not in BY_PATH for a in node.names)
    return isinstance(node, ast.Attribute) and node.attr in _ANY_FILE or isinstance(node, ast.Name) and node.id in _ANY_FILE


def _moves(node: ast.AST, system: set[str]) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "path" and (
        name(node.value) in system or f".{name(node.value)}".endswith(".sys")) or isinstance(node, ast.ImportFrom) and (
        node.module == "sys" and any(a.name in {"path", "*"} for a in node.names))


def _rewrites(node: ast.AST) -> bool:
    if isinstance(node, ast.Call):
        called = name(node.func).split(".")[-1]
        at = {"setattr": 1, "delattr": 1, "object": 1, "__setattr__": 0, "__delattr__": 0, "patch": 0}.get(called)
        return at is not None and len(node.args) > at and not isinstance(node.args[at], ast.Constant)
    return isinstance(node, ast.Name) and node.id in {"globals", "vars"} or isinstance(node, ast.Attribute) and node.attr == "__dict__"
