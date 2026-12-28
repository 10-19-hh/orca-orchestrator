"""What the code of a test module changes, on import and in its tests. Only proven forms are accepted.

Nothing here evaluates candidate code. A statement without a proven harmless form is an Effect,
so a new spelling of the same mutation needs a review instead of another rule. Whether a test takes
its changes back is proven in restores.py, and code in other files is followed by calls.py.
"""

from __future__ import annotations

import ast
import builtins
import copy
import operator
import sys
import unittest
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from .assertions import IMPURE_NAMES, name, shape, truth
from .discovery import (
    COLLECTION_ATTRS,
    class_test,
    executed_statements,
    imported_names,
    imported_paths,
    pattern_names,
    unpack_targets,
)
from .loading import (
    ANYTHING,
    BY_NAME,
    BY_PATH,
    IMPORTS,
    PATH,
    REGISTRY,
    canonical,
    loader,
)
from .restores import FUNCTIONS, ITEMS, RETURNED, STOPALL, UNKNOWN_SLOT, Proof, Unproven
from .versions import defines

if TYPE_CHECKING:
    from .calls import Files, Outcome

Function = ast.FunctionDef | ast.AsyncFunctionDef
MUTATORS = frozenset({
    "update", "pop", "popitem", "clear", "setdefault", "append", "extend", "insert", "remove", "sort", "reverse",
    "add", "discard", "appendleft", "popleft", "__setitem__", "__delitem__", "__setattr__", "__delattr__",
})
PATCHES = {"unittest.mock.patch": 1, "unittest.mock.patch.object": 2, "unittest.mock.patch.dict": 1,
           "unittest.mock.patch.multiple": 1}

_HARMLESS_MEMBERS = {"maxDiff", "longMessage", "shortDescription", "id", "__doc__", "__module__", "__annotations__"}
CLASS_HOOKS = frozenset(
    {n for n in (*dir(unittest.TestCase), *dir(unittest.IsolatedAsyncioTestCase))
     if not n.startswith("assert") and n not in _HARMLESS_MEMBERS}
    | {"setup_method", "setup_class", "teardown_method", "teardown_class", "__getattr__", "__call__", "__del__",
       "__set_name__"})
MODULE_HOOKS = frozenset({"setUpModule", "tearDownModule", "setup_module", "teardown_module", "setup_function",
                          "teardown_function", "__getattr__"})
COLLECTION_HOOKS = frozenset({"load_tests", "pytest_plugins", "pytest_collection_modifyitems", "pytest_ignore_collect",
                              "pytest_collect_file", "pytest_pycollect_makeitem", "pytest_generate_tests"})
TEARDOWN = frozenset({"tearDown", "tearDownClass", "asyncTearDown", "teardown_method", "teardown_class"})
MODULE_TEARDOWN = frozenset({"tearDownModule", "teardown_module", "teardown_function"})
# assertEqual picks a type-specific check at run time. Replacing one replaces the assertion too.
_DISPATCH = {"assertEqual": {"assertMultiLineEqual", "assertListEqual", "assertTupleEqual", "assertSetEqual",
                             "assertDictEqual", "assertSequenceEqual"},
             "assertListEqual": {"assertSequenceEqual"}, "assertTupleEqual": {"assertSequenceEqual"}}

# Code that touches these can change whether or when a cleanup runs, so no cleanup proves anything then.
_PASSIVE = {"addCleanup", "addClassCleanup", "addAsyncCleanup", "enterContext", "enterClassContext", "enterAsyncContext",
            "subTest", "skipTest", "fail", "failureException", "addTypeEqualityFunc", "countTestCases", "__class__",
            "_testMethodName", "_testMethodDoc"}
_LIFECYCLE = (CLASS_HOOKS | vars(unittest.TestCase()).keys() | {"_class_cleanups"}) - _PASSIVE
_CHECKS = {n for n in dir(unittest.TestCase) if not n.startswith("_")} - _LIFECYCLE
_STEPS = {False: ("setUp", "asyncSetUp", "", "asyncTearDown", "tearDown"), True: ("setUpClass", "", "tearDownClass")}
_CLEANUP = {False: ("addCleanup", "enterContext", "doCleanups"),
            True: ("addClassCleanup", "enterClassContext", "doClassCleanups")}
# The result of these does not hold an argument.
_KEEPS_NOTHING = frozenset({"isinstance", "issubclass", "callable", "type", "super", "id", "str", "repr", "print", "hash",
                            "bool", "len", "hasattr", "dir", "ascii", "format", "vars", "getattr", "copy.deepcopy", "json.dumps"})
# These give out what they hold, or what they got. The other pure methods return text, a number or a path.
_GIVES_OUT = frozenset({"copy", "get", "items", "values", "union", "intersection", "difference", "symmetric_difference"})
_PASSES_ON = ("collections", "contextlib", "copy", "dataclasses", "functools", "inspect", "itertools", "operator", "types",
              "typing")
# Every object of the process can be reached from these.
CALLS_OUT = "<calls out>"  # the product hands a shared object to code that its caller gave to it
_PART = ".?"  # after the name of a shared object: something that was taken out of it
_LIBRARY = "<library>"  # made by code outside the compared tree
_CHANGES_ARGUMENT = frozenset({"shuffle", "heapify", "heappush", "heappop", "heappushpop", "heapreplace", "insort",
                               "insort_left", "insort_right", "pack_into", "readinto", "update_wrapper"})
MAX_NAMED = 40  # definitions with the same name
_MOCK = "<mock>"  # records what it gets, and does nothing with it unless it has a side effect
_LOG_CALLS = frozenset({"debug", "info", "warning", "error", "exception", "critical", "log", "isEnabledFor", "getEffectiveLevel"})
_REFLECTION = frozenset({"sys._getframe", "sys._current_frames", "inspect.currentframe", "inspect.getmodule", "inspect.stack",
                         "inspect.trace"})
_FRAMES = frozenset({"__globals__", "__builtins__", "f_globals", "f_locals", "f_builtins", "f_back", "tb_frame", "gi_frame",
                     "cr_frame", "__subclasses__"})
_MADE_BY = frozenset({"__new__", "__init__", "__post_init__", "__init_subclass__", "__set_name__", "__enter__", "__exit__",
                      "__aenter__", "__aexit__"})  # not run by using an object that exists
_COPIES = frozenset({"dict", "list", "set", "tuple", "frozenset", "sorted", "copy.copy"})
_SKIPS = frozenset({"SkipTest", "skipTest", "skip", "importorskip"})

_PURE_BUILTINS = frozenset({
    "abs", "all", "any", "ascii", "bin", "bool", "bytearray", "bytes", "callable", "chr", "classmethod", "complex",
    "dict", "dir", "divmod", "enumerate", "filter", "float", "format", "frozenset", "getattr", "hasattr", "hash",
    "hex", "id", "int", "isinstance", "issubclass", "iter", "len", "list", "map", "max", "memoryview", "min",
    "object", "oct", "ord", "pow", "print", "property", "range", "repr", "reversed", "round", "set", "slice",
    "sorted", "staticmethod", "str", "sum", "super", "tuple", "type", "zip",
})
_CONTAINERS = frozenset({
    "dict", "list", "set", "bytearray", "collections.defaultdict", "collections.OrderedDict", "collections.Counter",
    "collections.deque",
})
_PURE_MODULES = (
    "abc", "ast", "base64", "binascii", "collections", "contextlib", "copy", "dataclasses", "datetime", "decimal",
    "difflib", "enum", "fnmatch", "fractions", "functools", "hashlib", "html", "inspect", "itertools", "json",
    "keyword", "math", "numbers", "operator", "os.path", "pathlib", "platform", "posixpath", "ntpath", "re", "shlex",
    "statistics", "string", "struct", "sysconfig", "textwrap", "types", "typing", "unicodedata", "urllib.parse",
    "uuid", "zoneinfo", "pytest.mark",
)
_PURE_CALLS = frozenset({
    "os.cpu_count", "os.environ.copy", "os.environ.get", "os.fsdecode", "os.fsencode", "os.fspath", "os.getcwd",
    "os.getenv", "os.listdir", "os.urandom", "importlib.util.find_spec", "logging.getLogger", "random.Random",
    "shutil.which", "sys.getdefaultencoding", "sys.getfilesystemencoding", "tempfile.gettempdir", "time.monotonic",
    "time.perf_counter", "time.time", "unittest.skip", "unittest.skipIf", "unittest.skipUnless",
    "unittest.expectedFailure", "unittest.mock.Mock", "unittest.mock.MagicMock", "unittest.mock.AsyncMock",
    "unittest.mock.PropertyMock", "unittest.mock.NonCallableMock", "unittest.mock.create_autospec",
    "unittest.mock.mock_open", "unittest.mock.call", "pytest.fixture", "pytest.param", "pytest.approx",
})
_NOT_PURE = frozenset({
    *(f"operator.{n}" for n in dir(operator) if n.startswith("i") and hasattr(operator, f"__{n[1:].strip('_')}__")
      and n not in {"index", "inv", "invert", "is_", "is_not"}),  # iadd and the others change their argument
    "operator.setitem", "operator.delitem", "operator.methodcaller", "operator.call", "contextlib.redirect_stdout",
    "contextlib.redirect_stderr", "contextlib.chdir",
})
# These methods only read. They are accepted on a value whose type is unknown, except directly on an imported module.
_PURE_METHODS = frozenset({
    "absolute", "as_posix", "as_uri", "capitalize", "casefold", "center", "copy", "count", "date", "decode", "digest",
    "encode", "endswith", "exists", "expanduser", "expandtabs", "find", "findall", "finditer", "format", "format_map",
    "fullmatch", "get", "getvalue", "glob", "group", "groupdict", "groups", "hex", "hexdigest", "index", "is_absolute",
    "is_dir", "is_file", "isalnum", "isalpha", "isascii", "isdigit", "isidentifier", "islower", "isoformat", "isspace",
    "isupper", "items", "iterdir", "join", "joinpath", "keys", "ljust", "lower", "lstrip", "match", "partition",
    "read", "read_bytes", "read_text", "readline", "readlines", "relative_to", "removeprefix", "removesuffix",
    "replace", "resolve", "rfind", "rglob", "rindex", "rjust", "rpartition", "rsplit", "rstrip", "search", "split",
    "splitlines", "startswith", "stat", "strftime", "strip", "swapcase", "timestamp", "title", "total_seconds",
    "union", "intersection", "difference", "symmetric_difference", "issubset", "issuperset", "upper", "values",
    "with_name", "with_stem", "with_suffix", "zfill",
})
# A callback in one of these positions or keywords runs during the call.
_CALLBACK_AT = {"map": 0, "filter": 0, "functools.reduce": 0, "functools.partial": 0, "functools.partialmethod": 0,
                "itertools.starmap": 0, "itertools.takewhile": 0, "itertools.dropwhile": 0, "itertools.filterfalse": 0,
                "itertools.accumulate": 1, "itertools.groupby": 1, "collections.defaultdict": 0, "re.sub": 1,
                "re.subn": 1}
_CALLBACK_KEYS = frozenset({"key", "default", "default_factory", "object_hook", "object_pairs_hook", "cls", "func",
                            "function", "parse_float", "parse_int", "parse_constant", "repl", "side_effect",
                            "wraps", "new_callable"})
_DECORATORS = frozenset({
    "property", "staticmethod", "classmethod", "builtins.property", "builtins.staticmethod", "builtins.classmethod",
    "unittest.mock.patch", "unittest.mock.patch.object", "unittest.mock.patch.dict", "unittest.mock.patch.multiple",
})


# These can hide a failed test from the exit code, or run text that this module cannot read.
UNRESOLVED = "<unresolved>"
LIMIT = "<limit>"  # the analysis gave up here
ENDS = "<lifecycle>"  # may change when the cleanups of a test run
_SPECIAL = frozenset({ENDS, UNRESOLVED, LIMIT})
_MAX_DEPTH, _MAX_BODIES = 60, 2000  # beyond this the result is a review, never clean
_ALWAYS_REVIEW = frozenset({UNRESOLVED, LIMIT, "os._exit", "os.execl", "os.execv", "os.execve", "os.execvp", "atexit.register",
                            "exec", "eval"})


_MAIN_GUARD = shape(ast.parse("__name__ == '__main__'", mode="eval").body)


def _import_path(path: str) -> str:
    """One spelling for the same object: the unittest submodules and the mock backport are re-exported."""
    for prefix, public in (("unittest.loader.", "unittest."), ("unittest.case.", "unittest."), ("mock.", "unittest.mock."),
                           ("builtins.", "")):
        if path.startswith(prefix):
            return public + path[len(prefix):]
    return path


def bound_names(stmt: ast.stmt) -> Iterator[str]:
    """Names bound by one statement header, in the statement's own scope."""
    if isinstance(stmt, (ast.ClassDef, *FUNCTIONS)):
        yield stmt.name
    elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
        yield from (key for key, _ in imported_names(stmt))
    elif isinstance(stmt, ast.Match):
        for case in stmt.cases:
            yield from pattern_names(case.pattern)
    elif isinstance(stmt, (ast.Try, ast.TryStar)):
        yield from (h.name for h in stmt.handlers if h.name)
    roots: list[ast.expr] = []
    if isinstance(stmt, (ast.Assign, ast.Delete)):
        roots = stmt.targets
    elif isinstance(stmt, (ast.AugAssign, ast.For, ast.AsyncFor)) or isinstance(stmt, ast.AnnAssign) and stmt.value:
        roots = [stmt.target]
    elif isinstance(stmt, (ast.With, ast.AsyncWith)):
        roots = [item.optional_vars for item in stmt.items if item.optional_vars]
    for root in roots:
        yield from (t.id for t, _ in unpack_targets(root, None) if isinstance(t, ast.Name))
    if not isinstance(stmt, (ast.ClassDef, *FUNCTIONS)):
        for expr in _own_expressions(stmt):
            yield from (n.target.id for n in ast.walk(expr) if isinstance(n, ast.NamedExpr))


def _own_expressions(stmt: ast.stmt) -> Iterator[ast.expr]:
    """Expressions in the header of a statement, never those of a nested block."""
    for _, value in ast.iter_fields(stmt):
        for item in value if isinstance(value, list) else (value,):
            if isinstance(item, ast.expr):
                yield item
            elif isinstance(item, ast.withitem):
                yield item.context_expr
            elif isinstance(item, ast.ExceptHandler) and item.type:
                yield item.type


def hook_bindings(scope: ast.Module | ast.ClassDef) -> list[tuple[str, str, int]]:
    """Hooks that are not a plain top-level def: an assignment, an import, a guarded def and so on."""
    hooks = CLASS_HOOKS if isinstance(scope, ast.ClassDef) else MODULE_HOOKS | COLLECTION_HOOKS
    plain = {id(s) for s in scope.body if isinstance(s, FUNCTIONS)}
    return [(key, f"{guard}:{shape(stmt)}", stmt.lineno) for stmt, guard in executed_statements(scope.body)
            if id(stmt) not in plain for key in bound_names(stmt) if key in hooks]


class Index:
    """Definitions of one module, with the simple in-file inheritance used by its tests."""

    def __init__(self, module: ast.Module) -> None:
        self.module = module
        self.names: dict[str, list[ast.stmt]] = {}
        self.classes: dict[str, ast.ClassDef] = {}
        for stmt, _ in executed_statements(module.body):
            for key in bound_names(stmt):
                self.names.setdefault(key, []).append(stmt)
            if isinstance(stmt, ast.ClassDef):
                self.classes[stmt.name] = stmt
        self._tables: dict[int, dict[str, list[ast.stmt]]] = {}

    def _table(self, node: ast.ClassDef) -> dict[str, list[ast.stmt]]:
        if id(node) not in self._tables:
            table: dict[str, list[ast.stmt]] = {}
            for stmt, _ in executed_statements(node.body):
                for key in bound_names(stmt):
                    table.setdefault(key, []).append(stmt)
            self._tables[id(node)] = table
        return self._tables[id(node)]

    def mro(self, node: ast.ClassDef) -> list[ast.ClassDef]:
        found = [node]
        for item in found:
            for base in item.bases:
                parent = self.classes.get(name(base))
                if parent is not None and parent not in found:
                    found.append(parent)
        return found

    def members(self, node: ast.ClassDef, key: str) -> Iterator[ast.stmt]:
        for owner in self.mro(node):
            yield from self._table(owner).get(key, ())

    def implicit(self, node: ast.ClassDef) -> Iterator[Function]:
        """Operators, truth tests, with blocks and properties run these without a visible call."""
        for owner in self.mro(node):
            for key, found in self._table(owner).items():
                yield from (s for s in found if isinstance(s, FUNCTIONS) and (key.startswith("__") or any(
                    name(d) not in {"classmethod", "staticmethod"} for d in s.decorator_list)))

    def method(self, node: ast.ClassDef, key: str) -> Function | None:
        return next((s for s in self.members(node, key) if isinstance(s, FUNCTIONS)), None)


@dataclass
class Reach:
    """What the pre-existing tests depend on, followed through definitions in the same file."""

    index: Index
    keys: set[str] = field(default_factory=set)  # module names and dotted loads, as written
    external: set[str] = field(default_factory=set)  # the same loads as import paths
    members: dict[str, set[str]] = field(default_factory=dict)  # class name -> attributes used by its tests
    _seen: set[tuple] = field(default_factory=set)
    _paths: dict[str, str] = field(default_factory=dict)

    @classmethod
    def of(cls, module: ast.Module) -> Reach:
        self = cls(Index(module))
        for stmt, _ in executed_statements(module.body):
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                self._paths.update(imported_names(stmt))
        for stmt, _ in executed_statements(module.body):
            if isinstance(stmt, ast.ClassDef) and class_test(stmt):
                self._test_class(stmt)
            elif isinstance(stmt, FUNCTIONS) and (stmt.name.startswith("test") or stmt.name in MODULE_HOOKS):
                self._function(stmt, None)
        return self

    def _test_class(self, node: ast.ClassDef) -> None:
        for expr in (*node.decorator_list, *(k.value for k in node.keywords)):
            self._loads(expr, None)
        for owner in self.index.mro(node):
            self.members.setdefault(owner.name, set())
            for stmt, _ in executed_statements(owner.body):
                if isinstance(stmt, FUNCTIONS) and (stmt.name.startswith("test") or stmt.name in CLASS_HOOKS):
                    self._function(stmt, node)

    def add(self, nodes: Iterable[ast.AST]) -> None:
        """Statements with an effect are inputs too: their values must not change unnoticed."""
        for node in nodes:
            self._loads(node, None)

    def _function(self, node: Function, owner: ast.ClassDef | None) -> None:
        for arg in ast.walk(node.args):
            if isinstance(arg, ast.arg) and any(isinstance(s, FUNCTIONS) and s.decorator_list
                                                for s in self.index.names.get(arg.arg, ())):
                self._name(arg.arg)  # a pytest fixture is requested by name
        self._loads(node, owner)

    def _loads(self, node: ast.AST, owner: ast.ClassDef | None) -> None:
        mark = (id(node), owner.name if owner else "")
        if mark in self._seen:
            return
        self._seen.add(mark)
        local: set[str] = set()
        paths = self._paths
        if isinstance(node, (*FUNCTIONS, ast.Lambda)):
            local = {n.arg for n in ast.walk(node.args) if isinstance(n, ast.arg)}
            shared = {n for g in ast.walk(node) if isinstance(g, ast.Global) for n in g.names}
            local |= {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} - shared
            paths = {**paths, **{k: v for n in ast.walk(node) if isinstance(n, (ast.Import, ast.ImportFrom))
                                 for k, v in imported_names(n)}}
        for item in ast.walk(node):
            if not isinstance(item, (ast.Name, ast.Attribute)) or not isinstance(item.ctx, ast.Load):
                continue
            key = name(item)
            root, dot, rest = key.partition(".")
            if owner is not None and dot and root in {"self", "cls"}:
                self._member(owner, rest.split(".")[0])
            elif (owner is not None and isinstance(item, ast.Attribute) and isinstance(item.value, ast.Call)
                  and name(item.value.func) in {"super", "type"}):
                self._member(owner, item.attr)
            elif root and root not in local:
                self.keys.add(key)
                if root in paths:
                    self.external.add(_import_path(paths[root] + dot + rest))
                self._name(root)

    def _member(self, owner: ast.ClassDef, key: str) -> None:
        for node in self.index.mro(owner):
            self.members.setdefault(node.name, set()).update({key}, _DISPATCH.get(key, ()))
        if (owner.name, key) in self._seen:
            return
        self._seen.add((owner.name, key))
        for stmt in self.index.members(owner, key):
            self._function(stmt, owner) if isinstance(stmt, FUNCTIONS) else self._loads(stmt, None)

    def _name(self, key: str) -> None:
        if key in self._seen:
            return
        self._seen.add(key)  # type: ignore[arg-type]
        for stmt in self.index.names.get(key, ()):
            if isinstance(stmt, ast.ClassDef) and class_test(stmt):
                continue  # compared test by test
            self.keys.add(key)
            self._function(stmt, None) if isinstance(stmt, FUNCTIONS) else self._loads(stmt, None)

    def uses(self, path: str) -> bool:
        """Whether a write to this import path can reach what the tests load."""
        path = _import_path(path)
        root = path.lstrip(".").split(".")[0]
        if root == "unittest":
            return True
        if any(r == path or r.startswith(path + ".") or path.startswith(r + ".") for r in self.external):
            return True
        # Another attribute of the same product package can feed the value that is checked.
        return root not in sys.stdlib_module_names and any(r.lstrip(".").split(".")[0] == root for r in self.external)


class _Every(set):  # type: ignore[type-arg]
    """Holds every name."""

    def __contains__(self, key: object) -> bool:
        return True

    def __or__(self, other: object) -> _Every:  # type: ignore[override]
        return self


class _EveryClass(dict):  # type: ignore[type-arg]
    def __contains__(self, key: object) -> bool:
        return True

    def get(self, key: object, default: object = None) -> _Every:
        return _Every()


class _Everything(Reach):
    """For code outside the test file. The caller decides which of its changes matter."""

    def uses(self, path: str) -> bool:
        return True


EVERYTHING = _Everything(Index(ast.Module([], [])), _Every(), {"*"}, _EveryClass())


@dataclass(frozen=True)
class Binding:
    # external, value (a result that may be shared), object (just built), container, data (literals only),
    # instance, class, function, patch, namespace, unbound or unknown
    kind: str
    path: str = ""
    node: ast.AST | None = None
    env: Env | None = None
    made: str = ""  # product class of a new instance
    held: str = ""  # an object of another module that can be reached through this value


UNKNOWN = Binding("unknown")
# The running test, for code in another file.
_TEST = Binding("instance", node=ast.parse("class Test(unittest.TestCase): pass").body[0])
_MADE = {"object", "container", "data", "instance", "value", "unknown"}  # with a path, it existed before the test started
_HARMLESS_TARGETS = {"object", "container", "data", "instance", "patch", "unbound"}


class _Names(dict):  # type: ignore[type-arg]
    """Bindings of one scope, with a count of the changes to them."""

    edits = 0

    def __setitem__(self, key: str, value: Binding) -> None:
        self.edits += self.get(key) != value
        super().__setitem__(key, value)

    def update(self, *args: Any, **kwargs: Any) -> None:
        for key, value in dict(*args, **kwargs).items():
            self[key] = value

    def pop(self, *args: Any) -> Any:
        self.edits += 1
        return super().pop(*args)


class Env:
    def __init__(self, outer: Env | None = None, shared: frozenset[str] = frozenset(), *, cls: bool = False) -> None:
        self.names: dict[str, Binding] = _Names()
        self.found: dict[ast.AST, tuple[int, bool, Binding]] = {}  # what an expression referred to, at some count
        self.outer = outer
        self.shared = shared  # names declared global
        self.cls = cls
        self.version = 0  # changes when an earlier lookup could now give another answer
        self._missed: set[str] = set()

    def edits(self) -> int:
        return self.names.edits + (self.outer.edits() if self.outer else 0)  # type: ignore[attr-defined]

    def closure(self) -> Env:
        """The scope seen by a function defined here. Class bodies are skipped."""
        return self.outer.closure() if self.cls and self.outer else self

    def get(self, key: str) -> Binding | None:
        if key in self.names and key not in self.shared:
            return self.names[key]
        if self.outer:
            return self.outer.get(key)
        self._missed.add(key)
        return None

    def scope(self, key: str) -> Env | None:
        if key in self.names and key not in self.shared:
            return self
        return self.outer.scope(key) if self.outer else None

    def bind(self, key: str, value: Binding, guarded: bool) -> tuple[Binding, ...]:
        """Return the shared objects that this name may hold without showing it."""
        old = self.names.get(key)
        hidden: tuple[Binding, ...] = ()
        if guarded and old and (old.kind, old.path, old.node) != (value.kind, value.path, value.node):
            kinds = {old.kind, value.kind}
            hidden = old, value
            value = (old if old.kind == "external" else value) if kinds == {"external", "data"} else UNKNOWN
        if old != value and (old or key in self._missed):
            self.version += 1
        self.names[key] = value
        return hidden


@dataclass(frozen=True)
class Effect:
    node: ast.AST
    path: str = ""  # import path or <class>.Name.attr. Empty when the target is not identified.
    write: bool = False
    through: tuple[ast.AST, ...] = ()  # in-file definitions that ran
    place: str = ""  # the slot, when a called function changes it
    when: str = ""  # LATE or RAISED, if the called function does not always leave the change behind

    @property
    def slot(self) -> str:
        """The changed place. An assignment can restore an attribute, but not the content of an object."""
        if self.place or self.path in {UNRESOLVED, LIMIT} or self.path.startswith(CALLS_OUT):
            return self.place or self.path
        node, func = self.node, name(getattr(self.node, "func", self.node)).split(".")[-1].strip("_")
        if isinstance(node, (ast.Name, ast.Attribute, ast.AugAssign)) or func in {"setattr", "delattr", "start"}:
            return self.path
        if func.startswith("add") and isinstance(node, ast.Call) and name(node.args[0]) == "setattr":
            return self.path
        base = node.value if isinstance(node, ast.Subscript) else getattr(getattr(node, "func", None), "value", None)
        deep = base is not None and not name(base)
        return f"{self.path}.{ITEMS}" + (f".{ITEMS}" if deep else "")

    @property
    def shared(self) -> bool:
        """Visible to tests in other files: a change to an object of another module, or the end of the run."""
        return self.path in _ALWAYS_REVIEW or self.write and bool(self.path) and not self.path.startswith("<")


@dataclass(frozen=True)
class Entry:
    """One executed statement with at least one effect."""

    stmt: ast.stmt
    key: str
    effects: tuple[Effect, ...]
    decorator: bool = False

    def lines(self) -> set[int]:
        body = getattr(self.stmt, "body", None)
        first = min([self.stmt.lineno, *(d.lineno for d in getattr(self.stmt, "decorator_list", ()))])
        last = max(self.stmt.lineno, body[0].lineno - 1) if body else self.stmt.end_lineno or self.stmt.lineno
        found = set(range(first, last + 1))
        for effect in self.effects:
            for node in effect.through:
                found.update(range(getattr(node, "lineno", 0), (getattr(node, "end_lineno", 0) or 0) + 1))
        return found


class Module:
    """Walk statements in execution order. Bindings are syntactic; an unclear one stays unknown."""

    def __init__(self, module: ast.Module, reach: Reach, files: Files, file: str) -> None:
        self.files, self.file = files, file
        self._strict = reach is not EVERYTHING or files.tests(file)  # an unclear use of a shared object counts
        self.name = files.project.module_name(file)
        self._nodes: dict[ast.AST, list[ast.AST]] = {}
        self._globals: dict[ast.AST, frozenset[str]] = {}
        self._own_fields: dict[tuple[ast.ClassDef, bool], frozenset[str]] = {}
        self.index = Index(module)
        self.reach = reach
        self.env = Env()
        self.star = False
        self._stack: list[ast.AST] = []
        self._looping = False
        self._base = 0
        self._writes_only = False
        self._done: dict[tuple, list[Effect]] = {}  # bodies already followed from the current statement
        self._classes: dict[tuple[int, int, frozenset[str]], list[Effect]] = {}
        self._open: list[ast.ClassDef] = []
        self._cut: set[ast.ClassDef] = set()
        self._runtime = False  # a test is running, so everything made by the import is shared
        self._managed: ast.AST | None = None  # the call that a with block or a decorator closes
        self._patches: dict[ast.AST, str] = {}
        self._loads: dict[ast.AST, str] = {}
        self._inside: dict[ast.AST, frozenset[str]] = {}
        self._hidden: set[str] = set()  # shared objects held where a later write does not show them
        self.limited: set[int] = set()  # lines that a limit of this analysis left open
        self.entries = list(self._block(module.body, self.env, ""))
        self._import_hidden = frozenset(self._hidden)

    # Statements

    def _block(self, body: list[ast.stmt], env: Env, guard: str) -> Iterator[Entry]:
        for stmt in body:
            if len(self._stack) == self._base:
                self._done.clear()
            if isinstance(stmt, (ast.ClassDef, *FUNCTIONS)):
                for mark in stmt.decorator_list:
                    if found := tuple(self._decorator(mark, stmt, env)):
                        yield Entry(stmt, f"{guard}@{shape(mark)}", found, True)
            header = tuple(self._header(stmt, env, bool(guard)))
            if header:
                yield Entry(stmt, f"{guard}:{self._key(stmt)}", header)
            for nested, context, inner in self._nested(stmt, env):
                if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)) and not self._looping:
                    # A later iteration sees the bindings made by an earlier one.
                    self._looping = True
                    for _ in self._block(nested, inner, guard + context):
                        pass
                    self._looping = False
                yield from self._block(nested, inner, guard + context)
            if isinstance(stmt, ast.ClassDef):
                env.bind(stmt.name, Binding("class", node=stmt), bool(guard))

    @staticmethod
    def _key(stmt: ast.stmt) -> str:
        """The header only. A nested statement has its own entry."""
        if isinstance(stmt, (ast.ClassDef, *FUNCTIONS)):
            return type(stmt).__name__ + "".join(shape(n) for n in _definition_header(stmt))
        header = copy.copy(stmt)
        for block in ("body", "orelse", "finalbody"):
            if hasattr(header, block):
                setattr(header, block, [])
        if isinstance(header, ast.Match):
            header.cases = [ast.match_case(c.pattern, c.guard, []) for c in header.cases]
        elif isinstance(header, (ast.Try, ast.TryStar)):
            header.handlers = [ast.ExceptHandler(h.type, h.name, []) for h in header.handlers]
        return shape(header)

    @staticmethod
    def _nested(stmt: ast.stmt, env: Env) -> Iterator[tuple[list[ast.stmt], str, Env]]:
        if isinstance(stmt, ast.ClassDef):
            yield stmt.body, "", Env(env, cls=True)
        elif _script_entry(stmt):
            return
        elif isinstance(stmt, (ast.If, ast.While)):
            value = truth(stmt.test)
            loop = isinstance(stmt, ast.While)
            if value is not False:
                yield stmt.body, "" if value and not loop else "if:" + shape(stmt.test), env
            if value is not True:
                yield stmt.orelse, "" if value is False else "else:" + shape(stmt.test), env
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            yield stmt.body, "with", env
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            yield stmt.body, "for", env
            yield stmt.orelse, "else", env
        elif isinstance(stmt, (ast.Try, ast.TryStar)):
            yield stmt.body, "try", env
            for handler in stmt.handlers:
                yield handler.body, "except", env
            yield stmt.orelse, "else", env
            yield stmt.finalbody, "finally", env
        elif isinstance(stmt, ast.Match):
            for case in stmt.cases:
                yield case.body, "case:" + shape(case.pattern), env

    def _header(self, stmt: ast.stmt, env: Env, guarded: bool) -> Iterator[Effect]:
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            if self._runtime or self.reach is not EVERYTHING:  # Files follows the imports of the other files
                for path in imported_paths(stmt):
                    yield from self._elsewhere(stmt, ((s, "") for s in self.files.imported(self._absolute(path), self.file)))
            for key, path in imported_names(stmt):
                if key == "*":
                    self.star = True
                    yield Effect(stmt)
                self._bind(env, key, Binding("external", _import_path(self._absolute(path))), guarded)
            return
        if isinstance(stmt, (ast.ClassDef, *FUNCTIONS)):
            for expr in _definition_header(stmt):
                yield from self._expr(expr, env)
            if isinstance(stmt, ast.ClassDef):
                yield from self._subclass(stmt, env)
            else:
                self._bind(env, stmt.name, Binding("function", node=stmt, env=env), guarded)
            return
        for expr in _own_expressions(stmt):
            if not isinstance(getattr(expr, "ctx", ast.Load()), ast.Load):
                continue
            if isinstance(stmt, (ast.With, ast.AsyncWith)):
                self._managed = expr
            yield from self._expr(expr, env)
            self._managed = None
        if isinstance(stmt, (ast.Return, ast.Match)):
            yield from self._loses(stmt.value if isinstance(stmt, ast.Return) else stmt.subject, env)
        if isinstance(stmt, (ast.For, ast.AsyncFor)):
            # Iterating an in-file generator runs its body, which the call above has already covered.
            yield from self._rounds(stmt.target, stmt.iter, env, guarded)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            for with_item in stmt.items:
                opened = self.locate(with_item.context_expr, env)
                if opened.kind == "external" or opened.kind == "class":
                    yield Effect(with_item.context_expr, opened.path)
                    yield from self._touched(with_item.context_expr, opened, frozenset())
                if with_item.optional_vars is not None:
                    yield from self._store(with_item.optional_vars, None, env, guarded,
                                           Binding("unknown", node=opened.node if opened.made == _LIBRARY else None,
                                                   made=opened.made if opened.made == _LIBRARY else "", held=self._shares(opened)))
        elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            if stmt.value is not None:
                for root in stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]:
                    yield from self._store(root, stmt.value, env, guarded)
        elif isinstance(stmt, ast.AugAssign):
            if isinstance(stmt.target, ast.Name):
                old = self.locate(stmt.target, env)
                self._taint(stmt.target, [stmt.value], env)
                # Text and numbers are replaced. Only a shared mutable object changes in place.
                harmless = old.kind in _HARMLESS_TARGETS | {"value"} or (
                    old.kind == "unknown" and isinstance(stmt.value, (ast.Constant, ast.JoinedStr)))
                if stmt.target.id in env.shared or not harmless:
                    local = self._runtime and stmt.target.id not in env.shared and env.scope(stmt.target.id) is not self.env
                    yield Effect(stmt, old.path or ("" if local else "<module>." + stmt.target.id), True)
            else:
                yield from self._store(stmt.target, None, env, guarded, UNKNOWN)
        elif isinstance(stmt, ast.Delete):
            for root in stmt.targets:
                for target, _ in unpack_targets(root, None):
                    if isinstance(target, ast.Name):
                        if target.id in env.shared:
                            yield Effect(target, "<module>." + target.id, True)
                        elif guarded:
                            env.bind(target.id, UNKNOWN, True)
                        else:
                            env.names.pop(target.id, None)
                            env.version += 1
                    else:
                        yield from self._store(target, None, env, guarded, UNKNOWN)
        elif isinstance(stmt, ast.Match):
            for case in stmt.cases:
                for key in pattern_names(case.pattern):
                    env.bind(key, UNKNOWN, guarded)
                if case.guard is not None:
                    yield from self._expr(case.guard, env)
        elif isinstance(stmt, (ast.Try, ast.TryStar)):
            for handler in stmt.handlers:
                if handler.name:
                    env.bind(handler.name, UNKNOWN, True)
        elif isinstance(stmt, ast.Nonlocal):
            for key in stmt.names:
                scope = env.outer
                while scope and key not in scope.names:
                    scope = scope.outer
                if scope:
                    scope.names[key] = UNKNOWN
        elif type(stmt).__name__ == "TypeAlias":  # Python 3.12, evaluated on demand
            for key in (n.id for n in ast.walk(stmt) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)):
                env.bind(key, UNKNOWN, guarded)
        elif not isinstance(stmt, (ast.Expr, ast.If, ast.While, ast.Assert, ast.Raise, ast.Return, ast.Pass,
                                   ast.Break, ast.Continue, ast.Global)):
            yield Effect(stmt)

    def _subclass(self, node: ast.ClassDef, env: Env) -> Iterator[Effect]:
        """Creating a class can run code of a metaclass or an in-file base."""
        for owner in self.index.mro(node):
            for keyword in owner.keywords:
                if keyword.arg == "metaclass" and self.locate(keyword.value, env).path not in {
                        "abc.ABCMeta", "enum.EnumMeta", "type"}:
                    yield Effect(keyword.value)
            if owner is not node and (hook := self.index.method(owner, "__init_subclass__")):
                yield from self._invoke(Binding("function", node=hook), None, env)
            for base in owner.bases:
                if (found := self.locate(base, env)).kind == "external":
                    yield from self._elsewhere(base, ((s, "") for s in self.files.subclassed(self._absolute(found.path))))
        for base in node.bases:
            if isinstance(base, ast.Call) and self.locate(base, env).kind != "value":
                yield Effect(base)

    def _decorator(self, mark: ast.expr, node: ast.AST, env: Env) -> Iterator[Effect]:
        call = mark if isinstance(mark, ast.Call) else None
        located = self.locate(call.func if call else mark, env)
        if located.kind in {"external", "unbound"}:
            method = located.path.split(".")[-1]
            if (located.path in _DECORATORS or self._pure(located.path)
                    or located.path in {"typing.overload", "typing.final"}):
                for arg in (*call.args, *(k.value for k in call.keywords)) if call else ():
                    yield from self._expr(arg, env)
                return
            if located.kind == "unbound" and method in {"setter", "getter", "deleter"}:
                return
            yield Effect(mark, located.path)
            if located.kind == "external":
                given, named = self._passed(call, env) if call else ((UNKNOWN,), ())
                yield from self._elsewhere(mark, self.files.call(self._absolute(located.path), None, given, named).changes)
        elif located.kind == "function":
            for arg in (*call.args, *(k.value for k in call.keywords)) if call else ():
                yield from self._expr(arg, env)
            self._managed = call
            value = Binding("class" if isinstance(node, ast.ClassDef) else "function", node=node, env=env)
            yield from self._invoke(located, call, env, first=None if call else value)
            if call and located.node is not None:  # a factory returns the decorator that receives the test
                for inner in ast.walk(located.node):
                    if isinstance(inner, FUNCTIONS) and inner is not located.node:
                        yield from self._invoke(Binding("function", node=inner), None, env, first=value)
        elif (isinstance(mark, ast.Attribute) and mark.attr in {"setter", "getter", "deleter"}
              and isinstance(mark.value, ast.Name) and self.locate(mark.value, env).kind == "function"):
            return
        elif located.kind not in {"value", "object", "patch"}:  # e.g. requires_git = unittest.skipUnless(...)
            yield Effect(mark)

    # Expressions

    def _expr(self, node: ast.AST | None, env: Env) -> Iterator[Effect]:
        if node is None or isinstance(node, ast.Constant):
            return
        if isinstance(node, ast.Name):
            if node.id in IMPURE_NAMES and env.get(node.id) is None:
                yield Effect(node, node.id)
            yield from self._touched(node, self.locate(node, env))
            return
        if isinstance(node, ast.Lambda):
            for default in (*node.args.defaults, *node.args.kw_defaults):
                yield from self._expr(default, env)
            return
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            inner = Env(env)
            for part in node.generators:
                yield from self._expr(part.iter, inner)
                yield from self._rounds(part.target, part.iter, inner, True)
                for test in part.ifs:
                    yield from self._expr(test, inner)
            for value in ((node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,)):
                yield from self._expr(value, inner)
            return
        if isinstance(node, ast.NamedExpr):
            yield from self._expr(node.value, env)
            env.bind(node.target.id, self.locate(node.value, env), True)
            return
        if isinstance(node, ast.Call):
            yield from self._call(node, env)
            yield from self._touched(node, self.locate(node, env))
            return
        if isinstance(node, ast.Attribute):
            yield from self._touched(node, self.locate(node, env))
            slot = STOPALL if self.locate(node, env).path == STOPALL else self._place(node, env)
            self._loads[node] = slot if self._loads.get(node, slot) == slot else ""
            owner = self.locate(node.value, env)
            if self._runtime and self._test_object(owner) and node.attr in _LIFECYCLE:
                yield Effect(node, ENDS, True)
            if owner.kind in {"unknown", "value"} and not self._library(owner) and owner.made != _MOCK:
                yield from self._by_name(node, node.attr, env)
            held = owner.path if owner.kind == "external" else ""
            if held and self.files.project.is_property(path := self._absolute(f"{held}.{node.attr}")):
                yield from self._elsewhere(node, ((slot, "") for slot, _ in self.files.call(path).changes))
            elif held and self._runtime and self.files.project.find(path) is None:
                yield from self._elsewhere(node, ((slot, "") for slot, _ in self.files.call(
                    self._absolute(f"{held}.__getattr__")).changes))
        elif isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.Dict, ast.IfExp, ast.BoolOp, ast.Yield)):
            unpacked = [v for k, v in zip(node.keys, node.values) if k is None] if isinstance(node, ast.Dict) else []
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.expr) and not (isinstance(node, ast.IfExp) and child is node.test):
                    yield from self._loses(child, env, copied=child in unpacked)
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.expr, ast.keyword, ast.Slice)):
                yield from self._expr(child, env)

    def _bind(self, env: Env, key: str, value: Binding, guarded: bool) -> None:
        hidden = env.bind(key, value, guarded)
        for lost in hidden:
            self._hide(lost)
        if env.names[key] == UNKNOWN and (held := next((s for b in hidden if (s := self._shares(b))), "")):
            env.names[key] = Binding("unknown", held=held)

    def _calls_out(self, node: ast.AST, callee: Binding, values: Iterable[ast.expr], env: Env, method: str = "") -> Iterator[Effect]:
        """Product code calls something that it got, with one of its own shared objects."""
        if not self._strict and self._runtime and callee.kind == "unknown" and not callee.made and any(
                self._shares(self.locate(v, env), True) for v in values):
            yield Effect(node, CALLS_OUT + method, True)

    def _shares(self, found: Binding, product: bool = False) -> str:
        """An object that outlives the test and that code which gets this value can change."""
        if found.held or not self._strict and not product:
            return found.held
        if found.kind == "namespace":
            return REGISTRY
        if found.kind == "external":
            path = self._absolute(found.path)
            return path if path == REGISTRY or (
                self.files.project.kind(path) in {"module", "class", "object"} and not self.files.settled(path)) else ""
        shared = self._runtime and found.kind in _MADE and found.path and not (
            found.path.startswith("<module>.") and self.files.settled(self.name + found.path[len("<module>"):]))
        return found.path if shared and self._reaches(Effect(self.index.module, _bare(found.path), True)) else ""

    def _unfollowed(self, node: ast.AST, callee: Binding, values: Iterable[ast.expr], env: Env, *,
                    library: bool = False) -> Iterator[Effect]:
        """A call of code that is not known. It can do anything to the shared objects that it gets.

        Code of a library does not know this project. It gets at a module only when a call hands it over,
        and it changes a container only in the few functions that are made for that.
        """
        if not self._strict or not self._runtime and self.reach is not EVERYTHING or callee.made == _MOCK:
            return
        values = list(values)
        found = [s for v in values if (s := self._shares(self.locate(v, env)))]
        if library:
            changes = name(getattr(node, "func", node)).split(".")[-1] in _CHANGES_ARGUMENT
            found = [s for s in found if changes or s == REGISTRY or self.files.project.kind(s) == "module"
                     or self._setters(values, env)]
        elif (held := self._shares(callee)) and self.files.project.kind(held) != "class":
            found.append(held)  # _loses has followed the call of a class that came out of a container
        if found:
            yield Effect(node, UNRESOLVED, True)

    def _library(self, found: Binding) -> bool:
        return found.made == _LIBRARY or found.kind == "external" and found.path not in _NOT_PURE and (
            not loader(found.path) and not f"{found.path}.".startswith(f"{REGISTRY}.")
            and not self.files.project.kind(self._absolute(found.path)))

    def _by_name(self, node: ast.expr, method: str, env: Env) -> Iterator[Effect]:
        """The class of the object is not known, so any definition with this name can run, now or when it is passed on.

        In the product that would hold almost every call, so only definitions that a run-time import brings count there.
        """
        if not self._runtime:
            return
        paths = self.files.named(method, self.file) if self._strict else self.files.late(method, self.file)
        if len(paths) > MAX_NAMED:
            yield Effect(node, LIMIT, True)
            return
        # Only a shared object can make a difference here, and equal calls are followed once.
        given, named = self._passed(node, env) if isinstance(node, ast.Call) else ((), ())
        given = tuple(b if self._shares(b) else UNKNOWN for b in given)
        named = tuple((k, b) for k, b in named if self._shares(b))
        for path in paths:
            made = path.rpartition(".")[0]
            changes = self.files.call(path, Binding("unknown", made=made), given, named).changes
            yield from self._elsewhere(node, changes)

    def _setters(self, values: Iterable[ast.expr], env: Env) -> bool:
        return any(isinstance(n, ast.Name) and self.locate(n, env).path in IMPURE_NAMES for v in values for n in ast.walk(v))

    @staticmethod
    def _part(held: str) -> str:
        return held + _PART if held and not held.endswith(_PART) else held

    def _logs(self, receiver: Binding, method: str) -> bool:
        found = self.files.project.find(self._absolute(receiver.path)) if method in _LOG_CALLS else None
        return found is not None and isinstance(found.node, ast.Call) and (
            self.files.project.path(found.node.func, found.file) == "logging.getLogger")

    def _touched(self, node: ast.AST, found: Binding, skip: frozenset[str] = _MADE_BY) -> Iterator[Effect]:
        """Using a shared object can run its operators and properties without a visible call."""
        if self._runtime and self._strict:
            if found.kind == "external":
                yield from self._elsewhere(node, ((s, "") for s in self.files.used(self._absolute(found.path), skip)))
            elif found.kind == "instance" and found.path and isinstance(found.node, ast.ClassDef):
                yield from (replace(e, node=node) for e in self._implicit(found.node, found, skip))

    def _hide(self, found: Binding) -> None:
        """Remember an object that a later write can reach without its name. A constant cannot be changed."""
        if found.kind == "external":
            kind = self.files.project.kind(self._absolute(found.path))
            last = found.path.split(".")[-1]
            if kind not in {"constant", "function"} and (
                    kind or "." not in found.path or last[:1].isupper() and not last.isupper()):
                self._hidden.add(found.path)
                if kind:  # the object itself, not the name it was imported by
                    project = self.files.project
                    self._hidden.add(project.origin(f"{self._absolute(found.path)}.{ITEMS}").removesuffix("." + ITEMS))

    def _absolute(self, path: str) -> str:
        return self.files.project.absolute(path, self.file)

    def _loader(self, path: str) -> str:
        """The usual path of a loader that has another name here, or the same path."""
        found = path if loader(path) or path in BY_NAME else canonical(self.files.project.alias(self._absolute(path)))
        return found if loader(found) or found in BY_NAME else path

    def _elsewhere(self, node: ast.AST, changes: Iterable[tuple[str, str]]) -> Iterator[Effect]:
        """Changes made by code in another file."""
        for slot, when in self._handed(node, sorted(changes)):
            place = f"<module>.{slot[len(self.name) + 1:]}" if slot.startswith(self.name + ".") else slot
            if place.startswith(CALLS_OUT):
                if not self._strict:
                    yield Effect(node, place, True)
                elif self.files.alters(self.file, place.removeprefix(CALLS_OUT)):
                    yield Effect(node, UNRESOLVED, True)
                continue
            yield Effect(node, place, True) if place in _SPECIAL else Effect(
                node, _bare(place), True, place=place, when=when)

    def _handed(self, node: ast.AST, changes: list[tuple[str, str]]) -> list[tuple[str, str]]:
        """A call that returns a patch counts as patch(...) itself."""
        slots = [slot for slot, when in changes if when == RETURNED]
        if len(slots) == 1 and isinstance(node, ast.Call) and self._patches.get(node, slots[0]) == slots[0]:
            self._patches[node] = slots[0]
            return [c for c in changes if c[1] != RETURNED]
        return [(slot, "" if when == RETURNED else when) for slot, when in changes]

    def _export(self, found: Binding) -> Binding:
        """The same object as code in another file sees it."""
        if found.kind == "external":
            return Binding("external", self._absolute(found.path))
        if found.kind == "instance" and self._test_object(found):
            return _TEST
        if found.path.startswith("<"):
            return Binding("external", f"{self.name}.{found.path.partition('.')[2]}")
        if isinstance(found.node, ast.ClassDef) and self.index.classes.get(found.node.name) is found.node:
            own = f"{self.name}.{found.node.name}"
            return Binding("external", own) if found.kind == "class" else Binding("unknown", made=own)
        return Binding("unknown", made=found.made, held=self._shares(found))

    def _outcome(self, node: ast.Call, found: Binding, env: Env) -> Outcome | None:
        """What a call to a function in another file does."""
        receiver = None
        path = self._absolute(found.path) if found.kind == "external" else ""
        if not path and isinstance(node.func, ast.Attribute):
            value, key = node.func.value, node.func.attr
            owner = self.locate(value, env)
            parent = isinstance(value, ast.Call) and name(value.func) == "super"
            if parent:
                owner = env.get("self") or env.get("cls") or UNKNOWN
            made = owner.made or self.above(owner.node, key, parent)
            path = f"{made}.{key}" if made else ""
            receiver = replace(self._export(owner), made=made) if owner.made else Binding("unknown", made=made)
        elif found.kind == "class":
            path = self.above(found.node, "__init__") or self.above(found.node)
        if not path or self.files.project.find(path) is None:
            return None
        return self.files.call(path, receiver, *self._passed(node, env), managed=node is self._managed)

    def _passed(self, node: ast.Call, env: Env) -> tuple[tuple[Binding, ...], tuple[tuple[str, Binding], ...]]:
        given = []
        for arg in node.args:
            if isinstance(arg, ast.Starred):
                break  # the position of everything after it is unknown
            given.append(self._export(self.locate(arg, env)))
        return tuple(given), tuple((k.arg, self._export(self.locate(k.value, env))) for k in node.keywords if k.arg)

    def above(self, node: ast.AST | None, key: str = "", parent: bool = False) -> str:
        """The class of another file that an in-file class gets this attribute from, or its first such base.

        parent leaves out the definition in the class itself, as super() does.
        """
        if isinstance(node, ast.ClassDef) and not (key and any(
                any(self.index.members(c, key)) for c in self.index.mro(node)[parent:])):
            for base in (b for c in self.index.mro(node) for b in c.bases):
                found = self.locate(base, self.env)
                path = self._absolute(found.path) if found.kind == "external" else ""
                if path and self.files.project.find(f"{path}.{key}" if key else path) is not None:
                    return path
        return ""

    def _inherited(self, owner: ast.ClassDef) -> Iterator[str]:
        """Changes made by the setup and teardown code that a new test class gets from another file."""
        if owner.name in self.reach.members:  # its pre-existing tests run the same code
            return
        for hook in sorted({*_STEPS[False], *_STEPS[True]} - {""}):
            path = self.above(owner, hook)
            if path:
                changes = self.files.call(f"{path}.{hook}", Binding("unknown", made=path)).changes
                yield from (slot for slot, when in changes if not when or slot in _SPECIAL)

    def _product(self, node: ast.Call, found: Binding, env: Env, followed: Outcome | None) -> Iterator[Effect]:
        """What a function in another file of the compared tree changes."""
        if self._loader(found.path) in {*BY_NAME, *BY_PATH}:
            call = self.files.project.loaded(node, self.file)
            for parts in (*call.targets, *call.also) if call.runs else ():
                changes = self.files.arriving(parts, self.file) if None in parts or parts[0] == PATH else self.files.imported(
                    "".join(p or "" for p in parts).replace(":", "."), self.file)
                yield from self._elsewhere(node, ((s, "") for s in changes))
        elif followed:
            if node is self._managed:
                self._inside[node] = followed.inside
            yield from self._elsewhere(node, followed.changes)

    @staticmethod
    def _test_object(found: Binding) -> bool:
        return found.kind in {"instance", "class"} and isinstance(found.node, ast.ClassDef) and class_test(found.node)

    def _test_call(self, func: ast.Attribute, env: Env) -> bool:
        """A call of a method that decides when the cleanups of a test run. super().setUp() only runs the setup."""
        if isinstance(func.value, ast.Call) and name(func.value.func) == "super":
            return func.attr not in {*_STEPS[False], *_STEPS[True]} and any(
                self._test_object(b) for k in ("self", "cls") if (b := env.get(k)))
        return self._test_object(self.locate(func.value, env))

    def _place(self, node: ast.Attribute, env: Env) -> str:
        """The slot that an attribute read comes from. It has the spelling of a write to the same place."""
        owner = self.locate(node.value, env)
        if owner.kind == "class" and isinstance(owner.node, ast.ClassDef):
            return f"<class>.{owner.node.name}.{node.attr}"
        return f"{owner.path}.{node.attr}" if owner.path and owner.kind != "patch" else ""

    def _loses(self, node: ast.AST | None, env: Env, call: ast.Call | None = None, *,
               copied: bool = False) -> Iterator[Effect]:
        """A value goes where it is not followed: a container, an attribute, a result or an unknown call.

        call is an assertion, which calls the value at once or not at all. Of a copied container only the
        items go there.
        """
        if isinstance(node, ast.Starred):
            node, copied = node.value, True
        if not isinstance(node, (ast.Name, ast.Attribute, ast.Lambda)):
            return
        found = self.locate(node, env)
        if found.kind == "external":
            if call is None and not (copied and self.files.project.flat(self._absolute(found.path))):
                self._hide(found)
            if self._runtime:  # it can be called from there
                yield from self._elsewhere(call or node, (
                    (slot, "") for slot, _ in self.files.call(self._absolute(found.path)).changes))
        elif found.kind == "function" and self._runtime:  # it can be called from there
            yield from self._invoke(found, None, env)

    def _pure(self, path: str) -> bool:
        if path in _NOT_PURE:
            return False
        return (path in _PURE_CALLS or path in _PURE_BUILTINS
                or any(path.startswith(module + ".") for module in _PURE_MODULES))

    def _callback(self, node: ast.expr, env: Env) -> Iterator[Effect]:
        if isinstance(node, ast.Lambda):
            yield from self._invoke(Binding("function", node=node, env=env), None, env)
            return
        found = self.locate(node, env)
        path = self._absolute(found.path) if found.kind == "external" else ""
        if found.kind == "function":
            yield from self._invoke(found, None, env)
        elif path and self.files.project.find(path) is not None:
            yield from self._elsewhere(node, ((slot, "") for slot, _ in self.files.call(path).changes))
        elif not (found.kind in {"data", "value", "object"} or found.kind in {"external", "unbound"} and self._pure(found.path)
                  or found.kind == "class" and not list(self._construct(found.node, None, env))):
            yield Effect(node, found.path)

    def _call(self, node: ast.Call, env: Env) -> Iterator[Effect]:
        func = node.func
        found = self.locate(func, env)
        path = found.path if found.kind in {"external", "unbound"} else ""
        for arg in node.args:
            yield from self._expr(arg, env)
        values = (*node.args, *(k.value for k in node.keywords))
        callbacks: list[Effect] = []
        for keyword in node.keywords:
            yield from self._expr(keyword.value, env)
            if keyword.arg in _CALLBACK_KEYS and found.kind != "function":
                callbacks += self._callback(keyword.value, env)
        if isinstance(func, ast.Attribute):
            yield from self._expr(func.value, env)
            if self._runtime and func.attr in _LIFECYCLE and self._test_call(func, env):
                yield Effect(node, ENDS, True)
        elif not isinstance(func, ast.Name):
            yield from self._expr(func, env)
        position = _CALLBACK_AT.get(path)
        if position is not None and len(node.args) > position:
            callbacks += self._callback(node.args[position], env)
        yield from callbacks
        if path not in PATCHES and any(not e.write and e.node in values for e in callbacks):  # it gets the other arguments
            yield from self._unfollowed(node, UNKNOWN, values, env)
        yield from self._touched(func, found)
        followed = self._outcome(node, found, env)
        yield from self._product(node, found, env, followed)
        checked = isinstance(func, ast.Attribute) and func.attr in _CHECKS and self._test_object(self.locate(func.value, env))
        if checked and name(func).split(".")[-1].startswith(("assertRaises", "assertWarns")):  # they call an argument
            for value in node.args[1:]:
                called = self.locate(value, env)
                if called.kind in {"unknown", "value", "object"}:
                    yield from self._unfollowed(node, called, node.args[1:], env)
        if found.kind not in {"function", "class"} and path not in PATCHES and not (
                isinstance(func, ast.Attribute) and func.attr in {"addCleanup", "addClassCleanup"}):
            product = path and path.lstrip(".").split(".")[0] not in sys.stdlib_module_names and found.kind == "external"
            for value in values:
                if path in _KEEPS_NOTHING - {"vars", "getattr"}:
                    break
                if self._runtime and not product and self._test_object(self.locate(value, env)):
                    yield Effect(node, ENDS, True)
                if path in _KEEPS_NOTHING:
                    break
                yield from self._loses(value, env, node if name(func).startswith(("self.assert", "self.fail")) else None,
                                       copied=value in node.args and path in _COPIES)

        op = path.split(".")[-1].strip("_")
        if op in {"setattr", "delattr"} and path in {op, f"object.__{op}__", f"type.__{op}__"}:
            yield from self._setattr(node, op, env)
        elif path in PATCHES:
            if target := self._result(node, env).path:
                whole = path in {"unittest.mock.patch.dict", "unittest.mock.patch.multiple"} or target.endswith(".")
                self._patches[node] = f"{target.rstrip('.')}.{ITEMS}" if whole else target
        elif path in {"globals", "locals", "vars"}:
            return
        elif path == "open":
            mode = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "mode"), None)
            if mode is not None and not (isinstance(mode, ast.Constant) and mode.value in {"r", "rb", "rt"}):
                yield Effect(node, path)
        elif path == "type" and len(node.args) != 1:
            yield Effect(node, path)
            yield from self._unfollowed(node, UNKNOWN, values, env)
        elif path == "importlib.reload" and node.args:
            yield Effect(node, self.locate(node.args[0], env).path, True)
        elif path and self._pure(path):
            return
        elif found.kind == "function":
            receiver = self.locate(func.value, env) if isinstance(func, ast.Attribute) else None
            # A function that was stored on the object does not get the object: self.call = lambda rows: ...
            bound = isinstance(func, ast.Attribute) and receiver is not None and isinstance(receiver.node, ast.ClassDef) and (
                receiver.kind in {"instance", "class"}) and any(s is found.node for s in self.index.members(receiver.node, func.attr))
            yield from self._invoke(found, node, env, first=receiver if bound else None)
        elif found.kind == "class":
            yield from self._construct(found.node, node, env)
        elif isinstance(func, ast.Attribute):
            yield from self._method(node, func, env, followed is not None or checked)
        elif followed is None:
            if found.kind not in {"value", "object"}:
                yield Effect(node, path)
            yield from self._calls_out(node, found, values, env)
            if found.kind != "object" or found.held:
                yield from self._unfollowed(node, found, values, env, library=self._library(found))
        elif found.kind not in {"value", "object"}:
            yield Effect(node, path)

    def _method(self, node: ast.Call, func: ast.Attribute, env: Env, followed: bool) -> Iterator[Effect]:
        receiver, method = self.locate(func.value, env), func.attr
        values = [*node.args, *(k.value for k in node.keywords)]
        if receiver.kind in {"container", "data"}:
            self._taint(func.value, [*node.args, *(k.value for k in node.keywords)], env)
            if receiver.path and method in MUTATORS:
                yield Effect(node, receiver.path, True)
            return
        if isinstance(func.value, ast.Call) and name(func.value.func) == "super":
            instance = env.get("self") or env.get("cls") or UNKNOWN
            later = self.index.mro(instance.node)[1:] if isinstance(instance.node, ast.ClassDef) else []
            for owner in later:
                if parent := self.index.method(owner, method):
                    yield from self._invoke(Binding("function", node=parent), node, env, first=instance)
                    break
            return
        if receiver.kind == "patch":
            if method not in {"stop", "__exit__"}:
                yield Effect(node, receiver.path, True)
        elif receiver.kind == "namespace":
            key = node.args[0] if node.args else None
            if method in {"pop", "__setitem__", "__delitem__", "setdefault"} and isinstance(key, ast.Constant):
                yield from self._namespace(node, key.value)
            elif method not in _PURE_METHODS:
                yield Effect(node, "", True)
        elif receiver.kind == "external":
            constant = receiver.path.split(".")[-1].isupper()
            if receiver.path == "sys.modules" and node.args and method in MUTATORS:
                yield from self._module_entry(node, node.args[0])
            elif method in MUTATORS:
                yield Effect(node, receiver.path, True)
            elif not (method in _PURE_METHODS and (constant or isinstance(func.value, ast.Attribute))):
                yield Effect(node, f"{receiver.path}.{method}")
                if not followed and self.files.project.kind(self._absolute(receiver.path)):
                    if not self._logs(receiver, method):
                        yield from self._unfollowed(node, receiver, values, env)
                elif not followed:
                    yield from self._unfollowed(node, receiver, values, env, library=f"{receiver.path}.{method}" not in _NOT_PURE)
        elif receiver.kind == "instance" and method in {"addCleanup", "addClassCleanup", "addAsyncCleanup"}:
            yield from self._cleanup(node, env)
        elif method not in _PURE_METHODS and receiver.made != _MOCK:
            changes = self._runtime and method in MUTATORS
            yield Effect(node, UNRESOLVED if changes and receiver.held and receiver.kind not in _HARMLESS_TARGETS
                         else receiver.path, changes)
            if not followed:
                if method not in MUTATORS:
                    own = receiver.kind == "instance"  # self.call(ROWS), where call was given to the constructor
                    yield from self._calls_out(node, UNKNOWN if own else receiver, values, env, "" if own else method)
                known = self._library(receiver) or receiver.kind == "object"
                kept = self._test_object(receiver)  # a callable that the test object got before: self.call(app.ROWS)
                yield from self._unfollowed(node, UNKNOWN, values, env, library=not kept)  # _by_name follows the others
                if not known or receiver.held:
                    yield from self._by_name(node, method, env)
                elif held := next((s for v in values if (s := self._shares(self.locate(v, env)))), ""):
                    self._armed(receiver, held, env)  # a queue gives it out again
        elif receiver.made != _MOCK and receiver.kind != "object" and not self._library(receiver):
            yield from self._by_name(node, method, env)  # a class of the tree can use a common name for something else

    def _cleanup(self, node: ast.Call, env: Env) -> Iterator[Effect]:
        """A cleanup runs its callback later. Only the proof can tell whether it restores something."""
        if not node.args:
            return
        call = ast.copy_location(ast.Call(node.args[0], node.args[1:], node.keywords), node)
        outer, self._writes_only = self._writes_only, True
        found = [e for e in self._call(call, env) if e.write]
        self._writes_only = outer
        yield from (replace(e, node=node) if e.node is call else e for e in found)

    def _construct(self, node: ast.AST | None, call: ast.Call | None, env: Env) -> Iterator[Effect]:
        if not isinstance(node, ast.ClassDef):
            return
        instance = Binding("instance", node=node)
        for hook in ("__new__", "__init__", "__post_init__"):
            if method := self.index.method(node, hook):
                yield from self._invoke(Binding("function", node=method), call, env, first=instance)
        yield from self._implicit(node, instance)

    def _implicit(self, node: ast.ClassDef, instance: Binding, skip: frozenset[str] = frozenset()) -> list[Effect]:
        """Followed once per class: a value class can reach all of its operators from each of them."""
        key = (id(node), self.env.version, skip)
        if key in self._classes:
            return self._classes[key]
        if node in self._open:
            self._cut.update(self._open[self._open.index(node) + 1:])  # these results lack this class
            return []
        self._open.append(node)
        saved = self._stack, self._base, self._done, self._writes_only
        self._stack, self._base, self._done, self._writes_only = [], -1, {}, True
        try:
            effects = [e for stmt in self.index.implicit(node) if stmt.name not in skip
                       for e in self._invoke(Binding("function", node=stmt), None, self.env, first=instance) if e.write]
        finally:
            self._stack, self._base, self._done, self._writes_only = saved
            self._open.pop()
        found = list({(id(e.node), e.path): e for e in effects}.values())
        if node not in self._cut:
            self._classes[key] = found
        self._cut.discard(node)
        return found

    def _invoke(self, target: Binding, call: ast.Call | None, env: Env, first: Binding | None = None) -> Iterator[Effect]:
        """Effects of the body of an in-file function, with the arguments that are plain names."""
        node = target.node
        if not isinstance(node, (*FUNCTIONS, ast.Lambda)) or node in self._stack:
            return
        inner = self._arguments(node, call, env, first, target.env)
        # Without this, helpers that call each other are followed once per call path. Inside one
        # statement a body is on the stack or already counted, so the union of effects is the same.
        managed, self._managed = call is not None and call is self._managed, None
        key = (id(node), self._writes_only, managed,
               *((k, b.kind, b.path, id(b.node), b.held) for k, b in sorted(inner.names.items())))
        closure = target.env is not None and target.env.closure() is not self.env
        if not closure and key in self._done:
            yield from self._called(self._done[key], call)
            return
        if len(self._stack) + 8 * len(self._open) > _MAX_DEPTH or len(self._done) > _MAX_BODIES:
            yield Effect(node, LIMIT)
            return
        effects, inside = self._body(node, inner, managed)
        if managed and call is not None:
            self._inside[call] = inside
        unique = {(id(e.node), e.path, e.write, e.place, e.when): e for e in reversed(effects)}
        result = [replace(e, through=() if e.when else (*e.through, node)) for e in unique.values()]
        self._done[key if not closure else (*key, len(self._done))] = result
        yield from self._called(result, call)

    def _called(self, effects: list[Effect], call: ast.Call | None) -> Iterator[Effect]:
        """A change that is not always left behind counts as a change by the call itself."""
        timed = [(e.slot, e.when) for e in effects if e.when]
        for slot, when in self._handed(call, timed) if call else ((slot, "") for slot, _ in timed):
            yield Effect(call or self.index.module, _bare(slot), True, () if call else (self.index.module,), slot, when)
        yield from (e for e in effects if not e.when)

    def _body(self, node: Function | ast.Lambda, inner: Env, managed: bool) -> tuple[list[Effect], frozenset[str]]:
        self._stack.append(node)
        try:
            if isinstance(node, ast.Lambda):
                return [*self._expr(node.body, inner), *self._loses(node.body, inner)], frozenset()
            effects = [e for entry in self._block(node.body, inner, "") for e in entry.effects]
        finally:
            self._stack.pop()
        return self._settled(node, effects, inner, managed)

    def run(self, node: Function | ast.Lambda, first: Binding | None, given: tuple[Binding, ...],
            named: dict[str, Binding], managed: bool) -> tuple[list[Effect], frozenset[str], Binding, set[str]]:
        """A call from another file: its changes, those inside its with block, the result, and the shared
        objects that a write to an unknown object can reach."""
        with self._running():
            inner = self._arguments(node, None, self.env, first)
            params = [a.arg for a in (*node.args.posonlyargs, *node.args.args)][first is not None:]
            inner.names.update(zip(params, given))
            inner.names.update((k, v) for k, v in named.items() if k in inner.names)
            effects, inside = self._body(node, inner, managed)
            results = [node.body] if isinstance(node, ast.Lambda) else [
                n.value for n in _own_nodes(node) if isinstance(n, ast.Return) and n.value is not None]
            values = [v for r in results if (v := self._export(self.locate(r, inner))) != UNKNOWN and v is not _TEST]
            value = next((v for v in values if v.kind == "external"), values[0] if values else UNKNOWN)
            return effects, inside, value, self._hidden | self._import_hidden

    def harmless(self, stmt: ast.stmt, names: set[str]) -> bool:
        """Whether an added module-level statement changes nothing of this module except the given names."""
        with self._running():
            effects = [e for entry in self._block([stmt], Env(self.env), "") for e in entry.effects]

        def own(e: Effect) -> bool:
            return e.write and e.path.startswith(("<module>.", "<class>.")) and e.path.split(".")[1] in names

        if not names.issuperset(bound_names(stmt)):
            return False
        if defines(stmt):  # what it does to other modules is compared as a whole
            return all(own(e) or not e.path.startswith("<") and (e.path or not e.write) for e in effects)
        return all(own(e) for e in effects)

    def implicit(self, node: ast.ClassDef, skip: frozenset[str] = frozenset()) -> list[Effect]:
        """What an object that another file made can change without a visible call."""
        with self._running():
            return self._implicit(node, Binding("instance", node=node), skip)

    @contextmanager
    def _running(self) -> Iterator[None]:
        """Follow a call from another file. This file can be in the middle of its own calls."""
        saved = (self._stack, self._base, self._done, self._writes_only, self._managed, self._runtime, self._hidden,
                 self._open, self._looping)
        self._stack, self._base, self._done, self._writes_only, self._managed = [], -1, {}, True, None
        self._runtime, self._hidden, self._open, self._looping = True, set(), [], False
        try:
            yield
        finally:
            (self._stack, self._base, self._done, self._writes_only, self._managed, self._runtime, self._hidden,
             self._open, self._looping) = saved

    def _proof(self, functions: list[Function], effects: Iterable[Effect], skips: ast.ClassDef | None,
               known: Iterable[ast.AST | None] = (), **options: Any) -> Proof:
        own = [*known]
        for function in functions:
            if function not in self._nodes:
                self._nodes[function] = list(_own_nodes(function))
            own += self._nodes[function]
        writes: dict[ast.AST, tuple[str, ...]] = {}
        timed: dict[ast.AST, tuple[tuple[str, str], ...]] = {}
        for e in effects:
            if e.when:
                timed[e.node] = tuple(dict.fromkeys((*timed.get(e.node, ()), (e.slot, e.when))))
            else:
                writes[e.node] = tuple(dict.fromkeys((*writes.get(e.node, ()), e.slot)))
        return Proof(writes, timed, {n: self._patches[n] for n in own if n in self._patches
                                                         and self._used(self._patches[n])},
                     self._loads, self._inside, lambda node: self._can_skip(node, skips, set()), **options)

    def _settled(self, node: Function, effects: list[Effect], inner: Env, managed: bool
                 ) -> tuple[list[Effect], frozenset[str]]:
        """Drop the changes that a helper takes back before it returns, and add the patches it leaves behind."""
        writes = [e for e in effects if e.write and e.path and not e.through and e.path not in _SPECIAL
                  and not e.path.startswith(CALLS_OUT)]
        # The test that the helper was given runs the cleanups.
        params = {a.arg for a in ast.walk(node.args) if isinstance(a, ast.arg)}
        owner = next((k for k, b in inner.names.items() if k in params and b.kind == "instance" and self._test_object(b)
                      and k not in _rebound(node)), "")
        register, enter = _CLEANUP[False][:2] if owner else ("", "")
        proof = self._proof([node], writes, None, owner=owner, register=register, enter=enter)
        if not proof.writes and not proof.timed and not proof.patches:
            return effects, frozenset()
        try:
            left, timed, inside = proof.helper(node.body, _outer_names(node), managed=managed)
        except Unproven:
            left, timed, inside = {*(e.slot for e in writes), *proof.patches.values()}, set(), set()
        direct = {id(e) for e in writes}
        kept = [replace(e, when="") if id(e) in direct else e for e in effects if id(e) not in direct or e.slot in left]
        known = {e.node for e in kept}
        kept += [Effect(n, _bare(slot), True) for n, slot in proof.patches.items() if slot in left and n not in known]
        kept += [Effect(node, _bare(s), True, place=s, when=when) for s, when in sorted(timed)]
        return kept, frozenset(inside)

    def _can_skip(self, node: ast.AST, owner: ast.ClassDef | None, seen: set) -> bool:
        """Whether this code can end a test as skipped. Any other exception is a visible failure."""
        for item in (n for n in ast.walk(node) if isinstance(n, ast.expr)):
            text = name(item)
            if not text or text in seen:
                continue
            seen.add(text)
            if text.split(".")[-1] in _SKIPS:
                return True
            if isinstance(item, ast.Name):
                found = self.env.get(item.id)
                if found and found.path.split(".")[-1] in _SKIPS:
                    return True
                used: Iterable[ast.stmt] = self.index.names.get(item.id, ())
            else:
                used = self.index.members(owner, text.split(".")[1]) if owner and text.startswith(("self.", "cls.")) else ()
            found = self.locate(item, self.env)
            if found.kind == "external" and (item_ := self.files.project.find(self._absolute(found.path))) and (
                    isinstance(item_.node, FUNCTIONS) and any(name(n).split(".")[-1] in _SKIPS for n in ast.walk(item_.node))):
                return True
            if any(isinstance(s, FUNCTIONS) and self._can_skip(s, owner, seen) for s in used):
                return True
        return False

    def _arguments(self, node: Function | ast.Lambda, call: ast.Call | None, env: Env,
                   first: Binding | None = None, defined: Env | None = None) -> Env:
        if node not in self._globals:
            self._globals[node] = frozenset(n for g in ast.walk(node) if isinstance(g, ast.Global) for n in g.names)
        inner = Env((defined or self.env).closure(), self._globals[node])
        params = [*node.args.posonlyargs, *node.args.args]
        for arg in ast.walk(node.args):
            if isinstance(arg, ast.arg):
                inner.names[arg.arg] = UNKNOWN
        if first is not None and params:
            inner.names[params.pop(0).arg] = first
        if node.args.defaults:
            for param, value in zip([*node.args.posonlyargs, *node.args.args][-len(node.args.defaults):], node.args.defaults):
                if (default := self.locate(value, inner.outer or env)).kind == "external":
                    inner.names[param.arg] = default
        if call:
            for param, value in zip(params, call.args):
                if isinstance(value, ast.Starred):
                    break  # the position of everything after it is unknown
                inner.names[param.arg] = self.locate(value, env)
            for keyword in call.keywords:
                if keyword.arg in inner.names:
                    inner.names[keyword.arg] = self.locate(keyword.value, env)
        return inner

    # Targets

    def _store(self, root: ast.expr, value: ast.expr | None, env: Env, guarded: bool,
               bound: Binding | None = None) -> Iterator[Effect]:
        for target, item in unpack_targets(root, value):
            if isinstance(target, ast.Name):
                if target.id in env.shared:
                    yield Effect(target, "<module>." + target.id, True)
                else:
                    whole = self._shares(self.locate(value, env)) if item is None and value is not None else ""  # first, *rest = rows
                    self._bind(env, target.id, bound or (self.locate(item, env) if item is not None else
                                                         Binding("unknown", held=whole)), guarded)
            elif isinstance(target, ast.Attribute):
                yield from self._expr(target.value, env)
                yield from self._write(target, target.value, target.attr, env)
                if item is not None:
                    yield from self._loses(item, env)
                    if (fake := self.locate(target.value, env)).made == _MOCK and self.locate(item, env).kind not in {
                            "data", "container"}:
                        self._armed(fake, self._shares(self.locate(item, env)), env)
                    if name(target).startswith(("self.", "cls.")):
                        env.names["self." + target.attr] = self.locate(item, env)
            elif isinstance(target, ast.Subscript):
                yield from self._expr(target.value, env)
                yield from self._expr(target.slice, env)
                yield from self._loses(item, env)
                self._taint(target.value, [item], env)
                key = target.slice.value if isinstance(target.slice, ast.Constant) else None
                if self.locate(target.value, env).path == "sys.modules":
                    yield from self._module_entry(target, target.slice)
                else:
                    yield from self._write(target, target.value, key if isinstance(key, str) else None, env, True)
            else:
                yield Effect(target, "", True)

    def _armed(self, fake: Binding, held: str, env: Env) -> None:
        """A mock or a library object got something that can come out of it again, or that acts."""
        scope: Env | None = env if fake.node is not None else None
        while scope:
            for key in [k for k, v in scope.names.items() if v.made == fake.made and v.node is fake.node]:
                scope.names[key] = replace(scope.names[key], made="" if fake.made == _MOCK else fake.made, held=held)
                scope.version += 1
            scope = scope.outer

    def _taint(self, base: ast.expr, values: Iterable[ast.expr | None], env: Env) -> None:
        """A literal container that received another object no longer holds only literals."""
        found, items = self.locate(base, env), [self.locate(v, env) for v in values]
        held = found.held or next((s for item in items if (s := self._shares(item))), "")
        if found.kind not in {"data", "container"} or found.held == held and (
                found.kind == "container" or all(item.kind == "data" for item in items)):
            return
        scope: Env | None = env
        while scope:
            for key, value in list(scope.names.items()):
                if value.kind == found.kind and value.node is found.node is not None:
                    scope.names[key] = Binding("container", value.path, value.node, held=held)
                    scope.version += 1
            scope = scope.outer

    def _setattr(self, node: ast.Call, op: str, env: Env) -> Iterator[Effect]:
        args = node.args
        if len(args) == 1 and isinstance(args[0], ast.Starred) and isinstance(args[0].value, (ast.Tuple, ast.List)):
            args = args[0].value.elts
        if len(args) != (3 if op == "setattr" else 2) or any(isinstance(a, ast.Starred) for a in args):
            yield Effect(node, "", True)
            return
        key = args[1].value if isinstance(args[1], ast.Constant) else None
        yield from self._write(node, args[0], key if isinstance(key, str) else None, env)

    def _rounds(self, target: ast.expr, source: ast.expr, env: Env, guarded: bool) -> Iterator[Effect]:
        """The target of a loop. for call, size in ((f, 1), (g, 2)) keeps the columns apart."""
        lines = source.elts if isinstance(source, (ast.Tuple, ast.List)) else []
        width = len(target.elts) if isinstance(target, (ast.Tuple, ast.List)) else 0
        if width and lines and all(isinstance(n, (ast.Tuple, ast.List)) and len(n.elts) == width for n in lines) and not any(
                isinstance(n, ast.Starred) for row in (target, *lines) for n in row.elts):  # type: ignore[attr-defined]
            for child, *column in zip(target.elts, *(row.elts for row in lines)):  # type: ignore[attr-defined]
                yield from self._rounds(child, ast.copy_location(ast.List(column, ast.Load()), source), env, guarded)
            return
        rounds = self.locate(source, env)
        calls = [self.locate(n, env) for n in lines] if isinstance(target, ast.Name) else []
        if calls and all(c.kind in {"external", "unbound"} and self._pure(c.path) for c in calls):  # for call in (len, sum)
            yield from self._store(target, None, env, guarded, calls[0])
            return
        yield from self._store(target, None, env, guarded,
                               Binding("data" if rounds.kind == "data" else "unknown", held=self._shares(rounds)))

    def _write(self, node: ast.AST, base: ast.expr, key: str | None, env: Env, item: bool = False) -> Iterator[Effect]:
        owner = self.locate(base, env)
        if owner.kind == "external":
            yield Effect(node, owner.path if item or key is None else f"{owner.path}.{key}", True)
        elif owner.kind == "namespace":
            yield from self._namespace(node, key)
        elif owner.kind == "class" and isinstance(owner.node, ast.ClassDef):
            used = self.reach.members.get(owner.node.name)
            if used is not None and (key is None or key in used or key in CLASS_HOOKS or key in COLLECTION_ATTRS
                                     or key.startswith("test") and any(self.index.members(owner.node, key))):
                yield Effect(node, f"<class>.{owner.node.name}.{key or ''}", True)
        elif owner.kind == "function":
            if key is None or key.startswith("__"):
                yield Effect(node, f"<function>.{key or ''}", True)
        elif self._runtime and self._test_object(owner) and (key is None or key in _LIFECYCLE | _PASSIVE):
            yield Effect(node, ENDS, True)
        elif owner.path and owner.kind in _MADE:  # made by the import and shared by the tests
            yield Effect(node, owner.path if item or key is None else f"{owner.path}.{key}", True)
            if owner.held and owner.kind not in _HARMLESS_TARGETS:
                yield Effect(node, UNRESOLVED, True)
        elif owner.kind not in _HARMLESS_TARGETS:
            yield Effect(node, UNRESOLVED if owner.held else "", True)

    def _namespace(self, node: ast.AST, key: object) -> Iterator[Effect]:
        used = self.reach.keys | self.reach.members.keys() | MODULE_HOOKS | COLLECTION_HOOKS | COLLECTION_ATTRS
        if not isinstance(key, str) or key in used or key in CLASS_HOOKS or key.startswith("test"):
            yield Effect(node, f"<module>.{key}" if isinstance(key, str) else "", True)

    def _module_entry(self, node: ast.AST, key: ast.expr) -> Iterator[Effect]:
        """sys.modules[key]. Replacing a module that no test loads does not change a check."""
        if not isinstance(key, ast.Constant) or not isinstance(key.value, str) or self.reach.uses(key.value):
            yield Effect(node, "sys.modules", True)

    def locate(self, node: ast.expr | None, env: Env) -> Binding:
        """What an expression refers to, as far as the syntax shows it."""
        if node is None or isinstance(node, ast.Name):
            return self._locate(node, env)
        known, count = env.found.get(node), env.edits()
        if known is None or known[:2] != (count, self._runtime):
            known = env.found[node] = count, self._runtime, self._locate(node, env)
        return known[2]

    def _holding(self, kind: str, node: ast.AST | None, parts: Iterable[ast.expr | None], env: Env) -> Binding:
        """A new value that keeps some of these parts."""
        held = next((s for p in parts if (s := self._shares(self.locate(p, env)) or self._entry(p, env))
                     and not (isinstance(p, ast.Starred) and self._flat(p.value, env))), "") if self._strict else ""
        return Binding(kind, node=node, held=held)

    def _entry(self, node: ast.expr | None, env: Env) -> str:
        """The same for a name of this module while the module is imported: ROWS = (ROW, OTHER)."""
        if self._runtime or not isinstance(node, ast.Name) or env.scope(node.id) is not self.env:
            return ""
        path, found = "<module>." + node.id, self.locate(node, env)
        return path if found.kind in _MADE and not self.files.settled(f"{self.name}.{node.id}") and self._reaches(
            Effect(self.index.module, path, True)) else ""

    def _flat(self, node: ast.expr, env: Env) -> bool:
        """A container with only constants in it. A copy of it shares nothing with the original."""
        found = self.locate(node, env)
        if found.kind == "external":
            return self.files.project.flat(self._absolute(found.path))
        items = found.node.values if isinstance(found.node, ast.Dict) else getattr(found.node, "elts", [found.node])
        return found.kind == "data" and all(isinstance(n, (ast.Constant, ast.UnaryOp)) for n in items)

    def _locate(self, node: ast.expr | None, env: Env) -> Binding:
        if isinstance(node, ast.Name):
            found = env.get(node.id)
            if found is not None:
                if self._runtime and found.kind in _MADE and not found.path and env.scope(node.id) is self.env:
                    return replace(found, path="<module>." + node.id)
                return found
            if self.star and not hasattr(builtins, node.id):
                return UNKNOWN
            return Binding("unbound", node.id)
        if isinstance(node, ast.Attribute):
            return self._attribute(node, env)
        if isinstance(node, ast.Subscript):
            base = self.locate(node.value, env)
            if base.path == "sys.modules" and base.kind == "external":
                if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
                    return Binding("external", node.slice.value)
                return Binding("namespace") if name(node.slice) == "__name__" else Binding("external", self._registered(node))
            if (base.kind == "external" and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str)
                    and self.files.project.kind(self._absolute(base.path)) == "module"):  # vars(app)["value"]
                return Binding("external", f"{base.path}.{node.slice.value}")
            if base.kind == "external" and self.files.project.flat(self._absolute(base.path)):
                return Binding("data")
            if base.kind in {"external", "data"}:
                return base
            if base.kind == "namespace" and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
                return self.env.get(node.slice.value) or UNKNOWN  # globals()["app"]
            held = self._shares(base)
            return Binding("value", base.path, held=held) if base.path and base.kind in _MADE else Binding("unknown", held=held)
        if isinstance(node, ast.Call):
            return self._result(node, env)
        if isinstance(node, ast.NamedExpr):
            return self.locate(node.value, env)
        if isinstance(node, (ast.IfExp, ast.BoolOp)):
            options = [self.locate(n, env) for n in ((node.body, node.orelse) if isinstance(node, ast.IfExp) else node.values)]
            unclear = [o for o in dict.fromkeys(options) if o.kind not in _HARMLESS_TARGETS]
            if unclear and len(unclear) != 1:
                return self._holding("unknown", None, (node.body, node.orelse) if isinstance(node, ast.IfExp) else node.values, env)
            return options[0] if not unclear else unclear[0]
        if isinstance(node, ast.Lambda):
            return Binding("function", node=node, env=env)
        if isinstance(node, (ast.Constant, ast.JoinedStr)):
            return Binding("data")
        if isinstance(node, (ast.List, ast.Set, ast.Dict, ast.Tuple, ast.ListComp, ast.SetComp, ast.DictComp)):
            literal = all(isinstance(n, (ast.List, ast.Set, ast.Dict, ast.Tuple, ast.Constant, ast.expr_context,
                                         ast.UnaryOp, ast.unaryop)) for n in ast.walk(node))
            if literal:
                return Binding("data", node=node)
            if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp)):
                return self._holding("container", node, _sources(node), env)
            items = [v for k, v in zip(node.keys, node.values) if k is not None or not self._flat(v, env)] if isinstance(
                node, ast.Dict) else node.elts
            return self._holding("container", node, items, env)
        if isinstance(node, (ast.Starred, ast.Await)):
            return self.locate(node.value, env) if isinstance(node, ast.Starred) else UNKNOWN
        if isinstance(node, ast.GeneratorExp):
            return self._holding("value", None, _sources(node), env)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mult, ast.BitOr)):  # [app] + rows
            return self._holding("value", None, [n for n in (node.left, node.right)
                                                 if self.locate(n, env).kind in {"container", "value", "unknown"}], env)
        if isinstance(node, (ast.BinOp, ast.UnaryOp, ast.Compare)):
            return Binding("value")
        return UNKNOWN

    def _attribute(self, node: ast.Attribute, env: Env) -> Binding:
        dotted = name(node)
        if dotted.startswith(("self.", "cls.")) and (found := env.get("self." + dotted.partition(".")[2])):
            return found
        base = self.locate(node.value, env)
        if base.kind in {"external", "unbound"}:
            return Binding(base.kind, _import_path(f"{base.path}.{node.attr}"))
        if node.attr in _FRAMES:
            return Binding("unknown", held=REGISTRY)
        if node.attr == "__class__" and base.kind == "instance":
            return Binding("class", node=base.node)
        if node.attr == "__dict__" and base.kind == "namespace":
            return base
        if base.kind == "namespace":
            return self.env.get(node.attr) or Binding("unknown", held=REGISTRY)
        if base.kind in {"instance", "class"} and isinstance(base.node, ast.ClassDef):
            if node.attr == "__dict__" and base.kind == "class":
                return base
            for stmt in self.index.members(base.node, node.attr):
                if isinstance(stmt, FUNCTIONS):
                    return Binding("function", node=stmt)
                if isinstance(stmt, ast.Assign) and stmt.value is not node:
                    found = self.locate(stmt.value, self.env)
                    if self._runtime and found.kind in _MADE:
                        return replace(found, path=f"<class>.{self._owner(base.node, node.attr)}.{node.attr}")
                    # It may have been replaced.
                    return UNKNOWN if found.kind in _HARMLESS_TARGETS - {"patch"} else found
        if base.path and base.kind in _MADE:
            return Binding("value", f"{base.path}.{node.attr}", held=base.held)
        if base.made in {_MOCK, _LIBRARY}:
            return base
        return Binding("unknown", held=self._part(base.held))

    def _owner(self, node: ast.ClassDef, key: str) -> str:
        return next((c.name for c in self.index.mro(node) if any(Index.members(self.index, c, key))), node.name)

    def _result(self, node: ast.Call, env: Env) -> Binding:
        found = self.locate(node.func, env)
        if found.kind == "class":
            return Binding("instance", node=found.node)
        if found.made == _MOCK:
            return found
        if found.kind not in {"external", "unbound"}:
            if found.kind == "unknown" and (outcome := self._outcome(node, found, env)):
                return self._own(outcome.value)
            if isinstance(node.func, ast.Attribute) and node.func.attr in _PURE_METHODS - _GIVES_OUT:
                return Binding("value") if found.kind in {"data", "container"} else UNKNOWN
            return self._holding("value" if found.kind in {"data", "container"} else "unknown", None,
                                 [node.func.value if isinstance(node.func, ast.Attribute) else node.func,
                                  *node.args, *(k.value for k in node.keywords)], env)
        path, args = self._loader(found.path), node.args
        first = args[0] if args else None
        if path in PATCHES:
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                return Binding("patch", _import_path(first.value), node)
            target = self.locate(first, env)
            key = _text(args[1]) if len(args) > 1 else ""
            if path == "unittest.mock.patch":
                return Binding("patch", f"{UNKNOWN_SLOT}{node.lineno}", node)  # the target text is not a constant
            owner = f"<class>.{target.node.name}" if isinstance(target.node, ast.ClassDef) else target.path
            return Binding("patch", f"{owner}.{key}" if owner and PATCHES[path] == 2 else owner, node)
        if path in {"globals", "locals"} or path == "vars" and not args:
            return Binding("namespace")
        if path in {"vars", "getattr", "copy.copy"} and first is not None:
            base = self.locate(first, env)
            if path == "copy.copy":
                return Binding("object", held=self._shares(base))
            if path == "getattr" and base.kind == "external":
                key = _text(args[1]) if len(args) > 1 else ""
                return Binding("external", f"{base.path}.{key or '*' * base.path.startswith('*')}")
            return base if path == "vars" else Binding("unknown", held=self._part(self._shares(base)))
        if path == "typing.cast" and len(args) == 2:
            return self.locate(args[1], env)
        if path == "type" and len(args) == 1:
            base = self.locate(first, env)
            made = base.made if base.kind != "external" else self.files.project.made(self._absolute(base.path))
            return Binding("class", node=base.node) if base.kind == "instance" else Binding(
                "external", made) if self.files.project.find(made) else Binding("unknown", held=self._part(self._shares(base)))
        if path == "importlib.reload":
            return self.locate(first, env)
        if loader(path):
            return Binding("external", made) if (made := self._module(node, path)) else UNKNOWN
        if path == f"{REGISTRY}.get" and args:
            return Binding("external", self._registered(node))
        if path in _REFLECTION or path.startswith("gc."):
            return Binding("unknown", held=REGISTRY)
        parts = [*args, *(k.value for k in node.keywords)]
        if path in _CONTAINERS:
            return self._holding("container", node, [*(a for a in args if not self._flat(a, env)), *(k.value for k in node.keywords)], env)
        if not self._pure(path) or path in {"iter", "next", "max", "min"}:
            if outcome := self._outcome(node, found, env):
                return self._own(outcome.value)
            receiver = node.func.value if isinstance(node.func, ast.Attribute) else None
            if receiver is not None and node.func.attr in _PURE_METHODS - _GIVES_OUT:  # type: ignore[attr-defined]
                return UNKNOWN
            made = _LIBRARY if self._library(found) and not any(self._came_back(p, env) for p in parts) else ""
            return replace(self._holding("unknown", node, [receiver, *parts], env), made=made)
        # cast(object, app) and getitem([app], 0) return their argument. A class returns a new object.
        built = path.split(".")[-1][:1].isupper() or path == "object"
        if path.startswith("unittest.mock."):  # spec only names the attributes
            acts = [k for k in node.keywords if k.arg in {"wraps", "side_effect", "return_value", None}]
            found = self._holding("object", node, [k.value for k in acts], env)
            return replace(found, made="" if acts and not all(self.locate(k.value, env).kind in {"data", "container"}
                                                              and not found.held for k in acts) else _MOCK)
        elif path in _KEEPS_NOTHING or "." in path and not path.startswith(_PASSES_ON):
            parts = []
        elif path in _COPIES:
            parts = [p for p in parts if not self._flat(p, env)]
        found = self._holding("object" if built else "value", None, parts, env)
        takes_out = path in {"inspect.getmembers", "inspect.getattr_static"} or path.startswith("operator.")
        return replace(found, held=self._part(found.held)) if takes_out else found

    def _registered(self, node: ast.expr) -> str:
        """The import path of the module that sys.modules[...] gives, or sys.modules if no part of the name is written out."""
        project = self.files.project
        targets = project.loaded(node, self.file).targets
        found = {f for t in targets for f in project.targets(t)} if ANYTHING not in targets else set()
        return project.several(self.files.met(found, self.file)) or REGISTRY

    def _module(self, node: ast.Call, path: str) -> str:
        """The import path of the module, or of the names of a module, that this call returns."""
        project = self.files.project
        if path not in IMPORTS | {"runpy.run_module", "runpy.run_path", "imp.load_source", "pkgutil.resolve_name", "pydoc.locate"}:
            return ""
        call = project.loaded(node, self.file)
        targets = (*call.targets, *call.also) if path.startswith("runpy.") else call.targets
        parts = targets[0]
        if len(targets) > 1 or None in parts or parts[0] == PATH:
            if path in {"pkgutil.resolve_name", "pydoc.locate"}:
                return ""
            return project.several({f for t in targets for f in project.targets(t)}) or "*"
        found = "".join(p or "" for p in parts).replace(":", ".")
        inner = node.args[3] if len(node.args) > 3 else next((k.value for k in node.keywords if k.arg == "fromlist"), None)
        whole = path != "__import__" or inner is not None and (getattr(inner, "elts", None) or not isinstance(inner, (
            ast.List, ast.Tuple, ast.Constant)))
        return found if whole else found.split(".")[0]  # __import__("a.b") returns a

    def _came_back(self, node: ast.expr, env: Env) -> bool:
        """An object of an unclear class, or code that can make one. asyncio.run(load()) returns it."""
        if isinstance(node, ast.Call) and self.locate(node.func, env).kind == "function":
            return True
        found = self.locate(node, env)
        return found.kind == "function" or found.kind == "unknown" and bool(found.made) and not self._library(found)

    def _own(self, found: Binding) -> Binding:
        """An object of this file that came back from another one."""
        if found.kind == "external" and found.path.startswith(self.name + "."):
            return Binding("value", "<module>." + found.path[len(self.name) + 1:])
        return found

    # Tests

    def test_writes(self, node: Function, owner: ast.ClassDef | None,
                    only: list[ast.stmt] | None = None) -> dict[int, set[str]]:
        """Lines in a test that can leave a change behind in something that it did not make, and what they change."""
        self._runtime = True
        self._hidden = set()
        found: dict[int, set[str]] = {}
        try:
            for line, slot in self._left(node, owner, only):
                found.setdefault(line, set()).add(slot)
        finally:
            self._runtime = False
        return dict(sorted(found.items()))

    def _left(self, node: Function, owner: ast.ClassDef | None, only: list[ast.stmt] | None) -> Iterator[tuple[int, str]]:
        """Line and slot of the changes that are not proven to be taken back."""
        chosen = {id(s) for s in (only or node.body)}
        # The outcome object holds failures that were already recorded.
        yield from ((n.lineno, "") for s in only or node.body for n in ast.walk(s)
                    if isinstance(n, ast.Attribute) and n.attr == "_outcome")
        shared = any(name(d) == "classmethod" for d in node.decorator_list)
        steps = _STEPS[shared] if owner is not None else ("",)
        here = steps.index(node.name) if node.name in steps else steps.index("")
        code = {here: node}
        first = Binding("class" if shared else "instance", node=owner) if owner is not None else None
        prepared: dict[str, Binding] = {}
        if owner is not None and only is None:
            yield from ((node.body[0].lineno, e.slot) for e in self._elsewhere(node, ((s, "") for s in self._inherited(owner)))
                        if self._reaches(e))
        if owner is not None:
            code.update((i, m) for i, hook in enumerate(steps) if hook and i != here and (m := self.index.method(owner, hook)))
            if not shared and (method := self.index.method(owner, "setUpClass")):
                self._walk(method, Binding("class", node=owner), prepared)
        direct: list[Effect] = []
        trusted = owner is None or not any(
            any(self.index.members(owner, k)) or self.above(owner, k) for k in (
                _LIFECYCLE | {*_CLEANUP[False], *_CLEANUP[True]}) - {*_STEPS[False], *_STEPS[True], "__init__", "__doc__"})
        strays: list[int] = []
        for index in sorted(code):
            for stmt, entries in self._walk(code[index], first, prepared):
                for effect, line in ((e, entry.stmt.lineno) for entry in entries for e in entry.effects):
                    if effect.path == ENDS:
                        if effect.through or not _drains(effect.node, code[index], _CLEANUP[shared][2]):
                            trusted = False
                    elif effect.write and effect.path and not effect.through and self._reaches(effect) and (
                            effect.path not in _ALWAYS_REVIEW and not effect.path.startswith("<function>")):
                        direct.append(effect)
                    elif index == here and id(stmt) in chosen:
                        if self._reaches(effect):
                            self.limited |= {line} if effect.path == LIMIT else set()
                            yield line, self.shown(effect.slot)
                        elif not effect.path and effect.write:
                            strays.append(line)
        kind = self.files.project.kind
        if strays and any(self.reach.uses(p) or kind(self._absolute(p)) == "module" for p in self._hidden | self._import_hidden):
            yield from ((line, "") for line in strays)
        functions = [code[i] for i in sorted(code)]
        params = {f.args.args[0].arg for f in functions if f.args.args} if owner is not None else set()
        trusted = trusted and not any(params & _rebound(f) for f in functions)
        register, enter, drain = _CLEANUP[shared] if trusted and len(params) == 1 else ("", "", "")
        names = {k: b.node for k, b in self.env.names.items() if b.kind == "patch" and b.node in self._patches
                 and len(self.index.names.get(k, ())) == 1 and self._used(self._patches[b.node])}
        options = {"fields": self._fields(owner, shared), "owner": min(params, default=""), "register": register,
                   "enter": enter, "drain": drain}
        proof = self._proof(functions, direct, owner, names.values(), **options)
        if not direct and len(proof.patches) == len(names):
            return
        before = [code[i].body for i in sorted(code) if i < here]
        after = [code[i].body for i in sorted(code) if i > here] if trusted else []
        outer = _outer_names(node)
        lines = {n for s in (only or node.body) for n in range(s.lineno, (s.end_lineno or s.lineno) + 1)}
        try:
            unproven = proof.run(before, node.body, after, names, outer, resumes=here == steps.index("") or here > len(steps) // 2)
            found = {slot: proof.events.get(slot, set()) & lines for slot in unproven}
            if any(not at for at in found.values()):
                # Not changed here. It counts only if it was restored without this code.
                kept = [s for s in node.body if id(s) not in chosen]
                known = self._proof(functions, direct, owner, names.values(), **options).run(before, kept, after, names, outer, resumes=True)
                found = {slot: at or {node.body[0].lineno} for slot, at in found.items() if at or slot not in known}
        except Unproven:  # the paths that were left out can hold any of the changes
            found = {LIMIT: {getattr(n, "lineno", 0) for n in (*proof.writes, *proof.timed, *proof.patches)} & lines}
            self.limited |= found[LIMIT]
        yield from ((line, self.shown(slot)) for slot, at in found.items() for line in at)

    def shown(self, slot: str) -> str:
        """The name of a slot in other files."""
        kind, _, rest = slot.partition(".")
        return f"{self.name}.{rest}" if kind in {"<module>", "<class>"} else slot

    def _walk(self, node: Function, first: Binding | None, prepared: dict[str, Binding]
              ) -> list[tuple[ast.stmt, list[Entry]]]:
        """Entries of a function that the test runner calls. Attributes of self stay for the next one."""
        env = self._arguments(node, None, self.env, first)
        env.names.update(prepared)
        self._stack.append(node)
        self._base = len(self._stack)
        try:
            found = [(stmt, list(self._block([stmt], env, ""))) for stmt in node.body]
        finally:
            self._stack.pop()
            self._base = len(self._stack)
        prepared.update({k: v for k, v in env.names.items() if k.startswith("self.")})
        return found

    def _fields(self, owner: ast.ClassDef | None, shared: bool) -> frozenset[str]:
        """Attributes of self that only tests, setup and teardown use, so the proof sees every use.

        A value in them proves nothing when other code gets the test object and can change them.
        """
        if owner is None:
            return frozenset()
        if (owner, shared) in self._own_fields:
            return self._own_fields[owner, shared]
        methods = [s for c in self.index.mro(owner) for s in c.body if isinstance(s, FUNCTIONS)]
        inside: set[ast.AST] = set()  # self.name in the followed code
        for method in methods:
            if method.name in _STEPS[shared] or not shared and method.name.startswith("test"):
                first = method.args.args[0].arg if method.args.args else ""
                inside |= {n for n in _own_nodes(method) if isinstance(n, ast.Attribute) and name(n.value) == first}
        related = {id(n) for c in self.index.mro(owner) for n in ast.walk(c)}
        given = [self._given(m, 0, self.file, set()) for m in methods]
        found = frozenset() if None in given or self.above(owner) else frozenset({
            n.attr for n in inside if isinstance(n, ast.Attribute)} - {a for used in given for a in used or ()} - {
            n.attr for n in ast.walk(self.index.module) if isinstance(n, ast.Attribute)
            and n not in inside and (id(n) in related or name(n.value) not in {"self", "cls"})})
        self._own_fields[owner, shared] = found
        return found

    def _given(self, function: Function, position: int, file: str, seen: set) -> set[str] | None:
        """Attributes of an argument that other functions use when they get it, or None if it can go anywhere."""
        args = [*function.args.posonlyargs, *function.args.args]
        if position >= len(args) or (function, position) in seen:
            return None if position >= len(args) else set()
        seen.add((function, position))
        key, project, found = args[position].arg, self.files.project, set()
        plain = {id(n.value) for n in ast.walk(function) if isinstance(n, ast.Attribute) and not n.attr.startswith("__")}
        for call in (n for n in ast.walk(function) if isinstance(n, ast.Call)):
            target = project.find(path) if (path := project.path(call.func, file)) else None
            for index, value in enumerate(call.args):
                if isinstance(value, ast.Name) and value.id == key and target and isinstance(target.node, FUNCTIONS):
                    used = self._given(target.node, index, target.file, seen)
                    if used is None:
                        return None
                    param = [*target.node.args.posonlyargs, *target.node.args.args][index].arg
                    found |= used | {n.attr for n in ast.walk(target.node) if isinstance(n, ast.Attribute) and name(n.value) == param}
                    plain.add(id(value))
        return None if any(isinstance(n, ast.Name) and n.id == key and id(n) not in plain for n in ast.walk(function)) else found

    def _used(self, slot: str) -> bool:
        return slot.startswith(UNKNOWN_SLOT) or self._reaches(Effect(self.index.module, _bare(slot), True))

    def uses(self, node: Function, owner: ast.ClassDef | None) -> dict[str, int]:
        """Every change that running this code makes to a shared object, restored or not, with its line."""
        self._runtime, self._hidden = True, set()
        try:
            first = Binding("instance", node=owner) if owner is not None else None
            return {f"{shape(e.node)}:{e.slot}": entry.stmt.lineno for _, entries in self._walk(node, first, {})
                    for entry in entries for e in entry.effects if self._reaches(e)}
        finally:
            self._runtime = False

    def _reaches(self, effect: Effect) -> bool:
        kind, _, rest = effect.path.partition(".")
        if effect.path in _ALWAYS_REVIEW:
            return True
        if not effect.write or effect.path == ENDS:
            return False
        if kind == "<function>":
            return True
        if kind == "<class>":
            owner, _, key = rest.partition(".")
            used = self.reach.members.get(owner)
            return used is not None and (not key or key.split(".")[0] in used | CLASS_HOOKS | COLLECTION_ATTRS
                                         or key.startswith("test"))
        if kind == "<module>":
            root = rest.split(".")[0]
            return root in self.reach.keys or root in self.reach.members
        # The tests may not name an object of another module, but the code that they check can read it.
        return bool(effect.path) and not self.files.private(self.files.project.origin(self._absolute(effect.slot)))


def _sources(node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp) -> list[ast.expr]:
    return [*(p.iter for p in node.generators), *((node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,))]


def _bare(slot: str) -> str:
    return slot.replace("." + ITEMS, "")


def _own_nodes(function: Function) -> Iterator[ast.AST]:
    """The nodes that run when the function runs. A nested function has its own run."""
    waiting: list[ast.AST] = list(function.body)
    while waiting:
        node = waiting.pop()
        yield node
        if isinstance(node, (*FUNCTIONS, ast.Lambda)):
            args = node.args
            waiting += [*args.defaults, *(d for d in args.kw_defaults if d), *getattr(node, "decorator_list", ())]
        else:
            waiting += ast.iter_child_nodes(node)


def _drains(node: ast.AST, method: Function, drain: str) -> bool:
    """self.doCleanups() in the method itself. The proof runs the cleanups at that point."""
    return (isinstance(node, ast.Call) and bool(method.args.args) and not node.args and not node.keywords
            and name(node.func) == f"{method.args.args[0].arg}.{drain}")


def _rebound(function: Function) -> set[str]:
    """Every name that any code in the function binds, other than its parameters."""
    found: set[str] = set()
    for node in ast.walk(function):
        if isinstance(node, ast.stmt) and node is not function:
            found.update(bound_names(node))
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            found.add(node.id)
    return found


def _outer_names(function: Function) -> frozenset[str]:
    """Names that other code can rebind while the function runs."""
    return frozenset(k for n in ast.walk(function) if isinstance(n, (ast.Global, ast.Nonlocal)) for k in n.names)


def _script_entry(stmt: ast.stmt) -> bool:
    """if __name__ == "__main__": unittest.main()"""
    if not (isinstance(stmt, ast.If) and not stmt.orelse and len(stmt.body) == 1
            and shape(stmt.test) == _MAIN_GUARD):
        return False
    call = stmt.body[0].value if isinstance(stmt.body[0], ast.Expr) else None
    return (isinstance(call, ast.Call) and name(call.func) == "unittest.main" and not call.args
            and all(k.arg == "verbosity" for k in call.keywords))


def _text(node: ast.expr) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def _definition_header(stmt: ast.ClassDef | Function) -> Iterator[ast.expr]:
    if isinstance(stmt, ast.ClassDef):
        yield from stmt.bases
        yield from (k.value for k in stmt.keywords)
        return
    args = stmt.args
    yield from args.defaults
    yield from (d for d in args.kw_defaults if d is not None)
    yield from (a.annotation for a in ast.walk(args) if isinstance(a, ast.arg) and a.annotation is not None)
    if stmt.returns is not None:
        yield stmt.returns
