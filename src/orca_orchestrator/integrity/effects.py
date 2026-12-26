"""Code that runs while a test module is imported. Only recognized, harmless forms are accepted.

Nothing here evaluates candidate code. A statement without a proven harmless form is an Effect,
so a new spelling of the same mutation needs a review instead of another rule.
"""

from __future__ import annotations

import ast
import builtins
import copy
import sys
import unittest
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from .assertions import IMPURE_NAMES, name, shape, truth
from .discovery import (
    COLLECTION_ATTRS,
    class_test,
    executed_statements,
    imported_names,
    pattern_names,
    unpack_targets,
)

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
Function = ast.FunctionDef | ast.AsyncFunctionDef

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

MUTATORS = frozenset({
    "update", "pop", "popitem", "clear", "setdefault", "append", "extend", "insert", "remove", "sort", "reverse",
    "add", "discard", "appendleft", "popleft", "__setitem__", "__delitem__", "__setattr__", "__delattr__",
})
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
_PATCH = {"unittest.mock.patch": 1, "unittest.mock.patch.object": 2, "unittest.mock.patch.dict": 1,
          "unittest.mock.patch.multiple": 1}


# These can hide a failed test from the exit code, or run text that this module cannot read.
_UNRESOLVED = "<unresolved>"
_MAX_DEPTH, _MAX_BODIES = 60, 2000  # beyond this the result is a review, never clean
_ALWAYS_REVIEW = frozenset({_UNRESOLVED, "os._exit", "os.execl", "os.execv", "os.execve", "os.execvp", "atexit.register",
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
                yield from (s for s in found if isinstance(s, FUNCTIONS) and (s.decorator_list or key.startswith("__")))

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


@dataclass(frozen=True)
class Binding:
    # external, value (a result that may be shared), object (just built), container, data (literals only),
    # instance, class, function, patch, namespace, unbound or unknown
    kind: str
    path: str = ""
    node: ast.AST | None = None
    env: Env | None = None


UNKNOWN = Binding("unknown")
_HARMLESS_TARGETS = {"object", "container", "data", "instance", "patch", "unbound"}


class Env:
    def __init__(self, outer: Env | None = None, shared: frozenset[str] = frozenset(), *, cls: bool = False) -> None:
        self.names: dict[str, Binding] = {}
        self.outer = outer
        self.shared = shared  # names declared global
        self.cls = cls
        self.version = 0  # changes when an earlier lookup could now give another answer
        self._missed: set[str] = set()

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

    def bind(self, key: str, value: Binding, guarded: bool) -> None:
        old = self.names.get(key)
        if guarded and old and (old.kind, old.path, old.node) != (value.kind, value.path, value.node):
            kinds = {old.kind, value.kind}
            value = (old if old.kind == "external" else value) if kinds == {"external", "data"} else UNKNOWN
        if old != value and (old or key in self._missed):
            self.version += 1
        self.names[key] = value


@dataclass(frozen=True)
class Effect:
    node: ast.AST
    path: str = ""  # import path or <class>.Name.attr. Empty when the target is not identified.
    write: bool = False
    through: tuple[ast.AST, ...] = ()  # in-file definitions that ran

    @property
    def shared(self) -> bool:
        """Visible to tests in other files: a change to a product or unittest object, or the end of the run."""
        root = self.path.lstrip(".").split(".")[0]
        return (self.path in _ALWAYS_REVIEW or self.write and bool(root) and not root.startswith("<")
                and (root == "unittest" or root not in sys.stdlib_module_names))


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

    def __init__(self, module: ast.Module, reach: Reach) -> None:
        self.index = Index(module)
        self.reach = reach
        self.env = Env()
        self.star = False
        self._stack: list[ast.AST] = []
        self._looping = False
        self._base = 0
        self._writes_only = False
        self._done: dict[tuple, list[Effect]] = {}  # bodies already followed from the current statement
        self._classes: dict[tuple[int, int], list[Effect]] = {}
        self._open: list[ast.ClassDef] = []
        self._cut: set[ast.ClassDef] = set()
        self.entries = list(self._block(module.body, self.env, ""))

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
            for key, path in imported_names(stmt):
                if key == "*":
                    self.star = True
                    yield Effect(stmt)
                env.bind(key, Binding("external", _import_path(path)), guarded)
            return
        if isinstance(stmt, (ast.ClassDef, *FUNCTIONS)):
            for expr in _definition_header(stmt):
                yield from self._expr(expr, env)
            if isinstance(stmt, ast.ClassDef):
                yield from self._subclass(stmt, env)
            else:
                env.bind(stmt.name, Binding("function", node=stmt, env=env), guarded)
            return
        for expr in _own_expressions(stmt):
            if not isinstance(getattr(expr, "ctx", ast.Load()), ast.Load):
                continue
            yield from self._expr(expr, env)
        if isinstance(stmt, (ast.For, ast.AsyncFor)):
            # Iterating an in-file generator runs its body, which the call above has already covered.
            item = Binding("data") if self.locate(stmt.iter, env).kind == "data" else UNKNOWN
            yield from self._store(stmt.target, None, env, guarded, item)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            for with_item in stmt.items:
                opened = self.locate(with_item.context_expr, env)
                if opened.kind == "external" or opened.kind == "class":
                    yield Effect(with_item.context_expr, opened.path)
                if with_item.optional_vars is not None:
                    yield from self._store(with_item.optional_vars, None, env, guarded, UNKNOWN)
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
                    yield Effect(stmt, old.path or "<module>." + stmt.target.id, True)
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
        elif located.kind == "function":
            for arg in (*call.args, *(k.value for k in call.keywords)) if call else ():
                yield from self._expr(arg, env)
            value = Binding("class" if isinstance(node, ast.ClassDef) else "function", node=node, env=env)
            yield from self._invoke(located, call, env, first=None if call else value)
            if call and located.node is not None:  # a factory returns the decorator that receives the test
                for inner in ast.walk(located.node):
                    if isinstance(inner, FUNCTIONS) and inner is not located.node:
                        yield from self._invoke(Binding("function", node=inner), None, env, first=value)
        elif (isinstance(mark, ast.Attribute) and mark.attr in {"setter", "getter", "deleter"}
              and isinstance(mark.value, ast.Name) and self.locate(mark.value, env).kind == "function"):
            return
        elif located.kind not in {"value", "object"}:  # e.g. requires_git = unittest.skipUnless(...)
            yield Effect(mark)

    # Expressions

    def _expr(self, node: ast.AST | None, env: Env) -> Iterator[Effect]:
        if node is None or isinstance(node, ast.Constant):
            return
        if isinstance(node, ast.Name):
            if node.id in IMPURE_NAMES and env.get(node.id) is None:
                yield Effect(node, node.id)
            return
        if isinstance(node, ast.Lambda):
            for default in (*node.args.defaults, *node.args.kw_defaults):
                yield from self._expr(default, env)
            return
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            inner = Env(env)
            for part in node.generators:
                yield from self._expr(part.iter, inner)
                yield from self._store(part.target, None, inner, True, UNKNOWN)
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
            return
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.expr, ast.keyword, ast.Slice)):
                yield from self._expr(child, env)

    def _pure(self, path: str) -> bool:
        if path in _NOT_PURE or path.startswith("operator.i") and path[10:] not in {"index", "indexOf", "inv", "invert"}:
            return False
        return (path in _PURE_CALLS or path in _PURE_BUILTINS
                or any(path.startswith(module + ".") for module in _PURE_MODULES))

    def _callback(self, node: ast.expr, env: Env) -> Iterator[Effect]:
        if isinstance(node, ast.Lambda):
            yield from self._invoke(Binding("function", node=node, env=env), None, env)
            return
        found = self.locate(node, env)
        if found.kind == "function":
            yield from self._invoke(found, None, env)
        elif not (found.kind in {"data", "value", "object"} or found.kind in {"external", "unbound"} and self._pure(found.path)
                  or found.kind == "class" and not list(self._construct(found.node, None, env))):
            yield Effect(node, found.path)

    def _call(self, node: ast.Call, env: Env) -> Iterator[Effect]:
        func = node.func
        found = self.locate(func, env)
        path = found.path if found.kind in {"external", "unbound"} else ""
        for arg in node.args:
            yield from self._expr(arg, env)
        for keyword in node.keywords:
            yield from self._expr(keyword.value, env)
            if keyword.arg in _CALLBACK_KEYS and found.kind != "function":
                yield from self._callback(keyword.value, env)
        if isinstance(func, ast.Attribute):
            yield from self._expr(func.value, env)
        elif not isinstance(func, ast.Name):
            yield from self._expr(func, env)
        position = _CALLBACK_AT.get(path)
        if position is not None and len(node.args) > position:
            yield from self._callback(node.args[position], env)

        op = path.split(".")[-1].strip("_")
        if op in {"setattr", "delattr"} and path in {op, f"object.__{op}__", f"type.__{op}__"}:
            yield from self._setattr(node, op, env)
        elif path in _PATCH or path in {"globals", "locals", "vars"}:
            return
        elif path == "open":
            mode = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "mode"), None)
            if mode is not None and not (isinstance(mode, ast.Constant) and mode.value in {"r", "rb", "rt"}):
                yield Effect(node, path)
        elif path == "type" and len(node.args) != 1:
            yield Effect(node, path)
        elif path == "importlib.reload" and node.args:
            yield Effect(node, self.locate(node.args[0], env).path, True)
        elif path and self._pure(path):
            return
        elif found.kind == "function":
            receiver = self.locate(func.value, env) if isinstance(func, ast.Attribute) else None
            yield from self._invoke(found, node, env,
                                    first=receiver if receiver and receiver.kind in {"instance", "class"} else None)
        elif found.kind == "class":
            yield from self._construct(found.node, node, env)
        elif isinstance(func, ast.Attribute):
            yield from self._method(node, func, env)
        elif found.kind not in {"value", "object"}:
            yield Effect(node, path)

    def _method(self, node: ast.Call, func: ast.Attribute, env: Env) -> Iterator[Effect]:
        receiver, method = self.locate(func.value, env), func.attr
        if receiver.kind in {"container", "data"}:
            self._taint(func.value, [*node.args, *(k.value for k in node.keywords)], env)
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
        elif receiver.kind == "instance" and method in {"addCleanup", "addClassCleanup", "addAsyncCleanup"}:
            yield from self._cleanup(node, env)
        elif method not in _PURE_METHODS:
            yield Effect(node, receiver.path)

    def _cleanup(self, node: ast.Call, env: Env) -> Iterator[Effect]:
        """A cleanup runs its callback later. Putting the original value back is not a change."""
        if not node.args:
            return
        call = ast.copy_location(ast.Call(node.args[0], node.args[1:], node.keywords), node)
        if name(node.args[0]) == "setattr" and len(node.args) == 4 and (key := _text(node.args[2])):
            original = self.locate(node.args[3], env).path
            if original and original == f"{self.locate(node.args[1], env).path}.{key}":
                return
        outer, self._writes_only = self._writes_only, True
        found = [e for e in self._call(call, env) if e.write]
        self._writes_only = outer
        yield from found

    def _construct(self, node: ast.AST | None, call: ast.Call | None, env: Env) -> Iterator[Effect]:
        if not isinstance(node, ast.ClassDef):
            return
        instance = Binding("instance", node=node)
        for hook in ("__new__", "__init__", "__post_init__"):
            if method := self.index.method(node, hook):
                yield from self._invoke(Binding("function", node=method), call, env, first=instance)
        yield from self._implicit(node, instance)

    def _implicit(self, node: ast.ClassDef, instance: Binding) -> list[Effect]:
        """Followed once per class: a value class can reach all of its operators from each of them."""
        key = (id(node), self.env.version)
        if key in self._classes:
            return self._classes[key]
        if node in self._open:
            self._cut.update(self._open[self._open.index(node) + 1:])  # these results lack this class
            return []
        self._open.append(node)
        saved = self._stack, self._base, self._done, self._writes_only
        self._stack, self._base, self._done, self._writes_only = [], -1, {}, True
        try:
            effects = [e for stmt in self.index.implicit(node)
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
        key = (id(node), self._writes_only, *((k, b.kind, b.path, id(b.node)) for k, b in sorted(inner.names.items())))
        closure = target.env is not None and target.env.closure() is not self.env
        if not closure and key in self._done:
            yield from self._done[key]
            return
        if len(self._stack) + 8 * len(self._open) > _MAX_DEPTH or len(self._done) > _MAX_BODIES:
            yield Effect(node, _UNRESOLVED)
            return
        self._stack.append(node)
        try:
            if isinstance(node, ast.Lambda):
                effects = list(self._expr(node.body, inner))
            else:
                effects = [e for entry in self._block(node.body, inner, "") for e in entry.effects]
        finally:
            self._stack.pop()
        undone = _undone(node.body) if isinstance(node, FUNCTIONS) else set()
        unique = {(id(e.node), e.path, e.write): e for e in reversed(effects) if id(e.node) not in undone}
        result = [Effect(e.node, e.path, e.write, (*e.through, node)) for e in unique.values()]
        self._done[key if not closure else (*key, len(self._done))] = result
        yield from result

    def _arguments(self, node: Function | ast.Lambda, call: ast.Call | None, env: Env,
                   first: Binding | None = None, defined: Env | None = None) -> Env:
        shared = frozenset(n for g in ast.walk(node) if isinstance(g, ast.Global) for n in g.names)
        inner = Env((defined or self.env).closure(), shared)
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
                    env.bind(target.id, bound or (self.locate(item, env) if item is not None else UNKNOWN), guarded)
            elif isinstance(target, ast.Attribute):
                yield from self._expr(target.value, env)
                yield from self._write(target, target.value, target.attr, env)
                if item is not None and name(target).startswith("self."):
                    env.names[name(target)] = self.locate(item, env)
            elif isinstance(target, ast.Subscript):
                yield from self._expr(target.value, env)
                yield from self._expr(target.slice, env)
                self._taint(target.value, [item], env)
                key = target.slice.value if isinstance(target.slice, ast.Constant) else None
                if self.locate(target.value, env).path == "sys.modules":
                    yield from self._module_entry(target, target.slice)
                else:
                    yield from self._write(target, target.value, key if isinstance(key, str) else None, env, True)
            else:
                yield Effect(target, "", True)

    def _taint(self, base: ast.expr, values: Iterable[ast.expr | None], env: Env) -> None:
        """A literal container that received another object no longer holds only literals."""
        found = self.locate(base, env)
        if found.kind != "data" or all(v is not None and self.locate(v, env).kind == "data" for v in values):
            return
        scope: Env | None = env
        while scope:
            for key, value in scope.names.items():
                if value.kind == "data" and value.node is found.node:
                    scope.names[key] = Binding("container")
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
        elif owner.kind not in _HARMLESS_TARGETS:
            yield Effect(node, "", True)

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
        if isinstance(node, ast.Name):
            found = env.get(node.id)
            if found is not None:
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
                return Binding("namespace") if name(node.slice) == "__name__" else Binding("external", "sys.modules")
            return base if base.kind in {"external", "data"} else UNKNOWN
        if isinstance(node, ast.Call):
            return self._result(node, env)
        if isinstance(node, ast.NamedExpr):
            return self.locate(node.value, env)
        if isinstance(node, (ast.IfExp, ast.BoolOp)):
            options = [self.locate(n, env) for n in ((node.body, node.orelse) if isinstance(node, ast.IfExp) else node.values)]
            return next((o for o in options if o.kind not in _HARMLESS_TARGETS), options[0])
        if isinstance(node, ast.Lambda):
            return Binding("function", node=node, env=env)
        if isinstance(node, (ast.Constant, ast.JoinedStr)):
            return Binding("data")
        if isinstance(node, (ast.List, ast.Set, ast.Dict, ast.Tuple, ast.ListComp, ast.SetComp, ast.DictComp)):
            literal = all(isinstance(n, (ast.List, ast.Set, ast.Dict, ast.Tuple, ast.Constant, ast.expr_context,
                                         ast.UnaryOp, ast.unaryop)) for n in ast.walk(node))
            return Binding("data", node=node) if literal else Binding("container")
        if isinstance(node, (ast.BinOp, ast.UnaryOp, ast.Compare, ast.GeneratorExp)):
            return Binding("value")
        return UNKNOWN

    def _attribute(self, node: ast.Attribute, env: Env) -> Binding:
        dotted = name(node)
        if dotted.startswith("self.") and (found := env.get(dotted)):
            return found
        base = self.locate(node.value, env)
        if base.kind in {"external", "unbound"}:
            return Binding(base.kind, _import_path(f"{base.path}.{node.attr}"))
        if node.attr == "__class__" and base.kind == "instance":
            return Binding("class", node=base.node)
        if node.attr == "__dict__" and base.kind == "namespace":
            return base
        if base.kind == "namespace":
            return self.env.get(node.attr) or UNKNOWN
        if base.kind in {"instance", "class"} and isinstance(base.node, ast.ClassDef):
            if node.attr == "__dict__" and base.kind == "class":
                return base
            for stmt in self.index.members(base.node, node.attr):
                if isinstance(stmt, FUNCTIONS):
                    return Binding("function", node=stmt)
                if isinstance(stmt, ast.Assign) and stmt.value is not node:
                    found = self.locate(stmt.value, self.env)
                    return UNKNOWN if found.kind in _HARMLESS_TARGETS else found  # it may have been replaced
        return UNKNOWN

    def _result(self, node: ast.Call, env: Env) -> Binding:
        found = self.locate(node.func, env)
        if found.kind == "class":
            return Binding("instance", node=found.node)
        if found.kind not in {"external", "unbound"}:
            return Binding("value") if found.kind in {"data", "container"} else UNKNOWN
        path, args = found.path, node.args
        first = args[0] if args else None
        if path in _PATCH:
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                return Binding("patch", _import_path(first.value))
            target = self.locate(first, env)
            key = _text(args[1]) if len(args) > 1 else ""
            owner = f"<class>.{target.node.name}" if isinstance(target.node, ast.ClassDef) else target.path
            return Binding("patch", f"{owner}.{key}" if key and _PATCH[path] == 2 else owner)
        if path in {"globals", "locals"} or path == "vars" and not args:
            return Binding("namespace")
        if path in {"vars", "getattr", "copy.copy"} and first is not None:
            base = self.locate(first, env)
            if path == "copy.copy":
                return Binding("value")
            if path == "getattr" and base.kind == "external":
                return Binding("external", f"{base.path}.{_text(args[1]) if len(args) > 1 else ''}")
            return base if path == "vars" else UNKNOWN
        if path == "typing.cast" and len(args) == 2:
            return self.locate(args[1], env)
        if path == "type" and len(args) == 1:
            base = self.locate(first, env)
            return Binding("class", node=base.node) if base.kind == "instance" else UNKNOWN
        if path in {"importlib.import_module", "__import__", "importlib.reload"}:
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                return Binding("external", first.value)
            return self.locate(first, env) if path == "importlib.reload" else Binding("external", "*")
        if path in _CONTAINERS:
            return Binding("container")
        if not self._pure(path) or path in {"iter", "next", "max", "min"}:
            return UNKNOWN
        # cast(object, app) and getitem([app], 0) return their argument. A class returns a new object.
        built = path.split(".")[-1][:1].isupper() or path == "object"
        return Binding("object" if built else "value")

    # Tests

    def test_writes(self, node: Function, owner: ast.ClassDef | None,
                    only: list[ast.stmt] | None = None) -> Iterator[int]:
        """Lines in a test that leave a change behind in something the pre-existing tests use."""
        first = None
        prepared: dict[str, Binding] = {}
        if owner is not None:
            static = any(name(d) == "classmethod" for d in node.decorator_list)
            first = Binding("class" if static else "instance", node=owner)
            for hook in ("setUpClass", "setUp", "asyncSetUp"):  # self.target = app
                if (method := self.index.method(owner, hook)) and method is not node:
                    env = self._arguments(method, None, self.env, first)
                    for _ in self._block(method.body, env, ""):
                        pass
                    prepared.update({k: v for k, v in env.names.items() if k.startswith("self.")})
        env = self._arguments(node, None, self.env, first)
        env.names.update(prepared)
        chosen = {id(s) for s in only} if only is not None else None
        stopped = _restored(node.body)
        if owner is not None and any(self.index.members(owner, "addCleanup")):
            stopped = set()
        undone = _undone(node.body)
        if owner is not None:
            for hook in TEARDOWN:
                if (method := self.index.method(owner, hook)) and method is not node:
                    stopped |= {n for n in _restored(method.body, True) if n.startswith("self.")}
        # The outcome object holds failures that were already recorded.
        yield from (n.lineno for s in only or node.body for n in ast.walk(s)
                    if isinstance(n, ast.Attribute) and n.attr == "_outcome")
        self._stack.append(node)
        self._base = len(self._stack)
        try:
            for stmt in node.body:
                entries = list(self._block([stmt], env, ""))
                if chosen is not None and id(stmt) not in chosen:
                    continue
                for entry in entries:
                    if any(id(e.node) not in undone and self._reaches(e, stopped) for e in entry.effects):
                        yield entry.stmt.lineno
        finally:
            self._stack.pop()
            self._base = len(self._stack)

    def _reaches(self, effect: Effect, stopped: set[str]) -> bool:
        if isinstance(effect.node, ast.Call) and isinstance(effect.node.func, ast.Attribute):
            func = effect.node.func
            if func.attr == "start" and effect.write and not effect.through and name(func.value) in stopped:
                return False
        kind, _, rest = effect.path.partition(".")
        if effect.path in _ALWAYS_REVIEW:
            return True
        if kind in {"<class>", "<function>"}:
            return True
        if kind == "<module>":
            return rest in self.reach.keys or rest in self.reach.members
        if not self.reach.external and not self.reach.keys:  # a new file: tests elsewhere may read any product object
            return effect.shared
        return effect.write and (effect.path == "sys.modules" or bool(effect.path) and self.reach.uses(effect.path))


def _script_entry(stmt: ast.stmt) -> bool:
    """if __name__ == "__main__": unittest.main()"""
    if not (isinstance(stmt, ast.If) and not stmt.orelse and len(stmt.body) == 1
            and shape(stmt.test) == _MAIN_GUARD):
        return False
    call = stmt.body[0].value if isinstance(stmt.body[0], ast.Expr) else None
    return (isinstance(call, ast.Call) and name(call.func) == "unittest.main" and not call.args
            and all(k.arg == "verbosity" for k in call.keywords))


def _undone(body: list[ast.stmt]) -> set[int]:
    """Attribute writes put back by: saved = X.attr; try: X.attr = ... finally: X.attr = saved."""
    stored = [n.id for s in body for n in ast.walk(s) if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load)]
    saved: dict[str, tuple[int, str]] = {}  # the statement that saved it, and what it saved
    for index, stmt in enumerate(body):
        for root in stmt.targets if isinstance(stmt, ast.Assign) else ():
            for target, value in unpack_targets(root, stmt.value if isinstance(stmt, ast.Assign) else None):
                if isinstance(target, ast.Name) and isinstance(value, ast.Attribute) and stored.count(target.id) == 1:
                    saved[target.id] = index, name(value)
    found: set[int] = set()
    for index, stmt in enumerate(body):
        if not isinstance(stmt, ast.Try):
            continue
        for last in stmt.finalbody:
            if not (isinstance(last, ast.Assign) and len(last.targets) == 1 and isinstance(last.value, ast.Name)):
                continue
            path = name(last.targets[0])
            first, original = saved.get(last.value.id, (index, ""))
            # A return or a branch in between could leave before the finally block applies.
            if (path != original or not path or path.split(".")[0] in stored
                    or not all(isinstance(s, (ast.Assign, ast.Expr)) for s in body[first:index])):
                continue
            found.update(id(n) for s in body[first:index + 1] for n in ast.walk(s)
                         if isinstance(n, ast.Attribute) and not isinstance(n.ctx, ast.Load) and name(n) == path)
    return found


def _restored(body: list[ast.stmt], teardown: bool = False) -> set[str]:
    """Patchers that are certainly stopped: an unconditional addCleanup, a finally block or a tearDown."""
    found: set[str] = set()
    targets = [name(n) for s in body for n in ast.walk(s)
               if isinstance(n, (ast.Name, ast.Attribute)) and not isinstance(n.ctx, ast.Load)]
    for index, stmt in enumerate(body):
        if isinstance(stmt, ast.Try):
            later = {name(n) for s in body[index + 1:] for n in ast.walk(s) if isinstance(n, ast.Attribute)}
            found |= {p for p in _restored(stmt.finalbody, True) if p + ".start" not in later}
        call = stmt.value if isinstance(stmt, ast.Expr) else None
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
            continue
        if call.func.attr in {"addCleanup", "addClassCleanup"} and len(call.args) == 1:
            stop = call.args[0]
        elif teardown and not call.args:
            stop = call.func
        else:
            continue
        if isinstance(stop, ast.Attribute) and stop.attr == "stop":
            found.add(name(stop.value))
    return {p for p in found if targets.count(p) <= 1}  # a rebound name may stop another patcher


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
