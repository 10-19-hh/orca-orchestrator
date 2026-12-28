"""What code in the other files of the compared tree changes when it is imported or called.

It is followed with the same rules and the same proof as the code of a test file. A change is named by its
slot, see restores.py. A target that cannot be named, and code outside the tree, give no slot.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from dataclasses import dataclass

from .assertions import name
from .effects import (
    CALLS_OUT,
    ENDS,
    EVERYTHING,
    LIMIT,
    MAX_NAMED,
    MUTATORS,
    UNKNOWN,
    UNRESOLVED,
    Binding,
    Effect,
    Module,
)
from .loading import Target
from .project import Item, Project
from .repository import Tree
from .restores import FUNCTIONS, ITEMS
from .versions import Row, program, rows

_MAX_CALLS = 4000  # beyond this the result is a review, never clean
# Code with one of these can load a module whose name it does not spell.
_ANY_IMPORT = re.compile(rb"import_module|__import__|sys\.modules|spec_from|\b(?:exec|eval|runpy|pkgutil|gc)\b")


@dataclass(frozen=True)
class Outcome:
    changes: frozenset[tuple[str, str]] = frozenset()  # changed slots, with "" for always, LATE or RAISED
    inside: frozenset[str] = frozenset()  # changed only while the with block of the call runs
    value: Binding = UNKNOWN


_NOTHING = Outcome()


def test_side(path: str) -> bool:
    return bool({"test", "tests"} & set(path.split("/")[:-1]))


def _collected(path: str) -> bool:
    """A file that a test run imports by itself, by the default names of unittest and pytest."""
    file = path.split("/")[-1]
    return file.endswith(".py") and (file.startswith("test") or file.endswith("_test.py") or file == "conftest.py")


def _roots(node: ast.AST | None) -> set[str]:
    """Names that a value was taken out of: rows for rows[0].items()."""
    if isinstance(node, (ast.Tuple, ast.List, ast.IfExp, ast.BoolOp, ast.Starred, ast.Await)):
        return {n for child in ast.iter_child_nodes(node) for n in _roots(child)}
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
        if not isinstance(node, ast.Call):
            node = node.value
        elif isinstance(node.func, ast.Attribute) and node.func.attr in {"get", "items", "values", "pop", "setdefault"}:
            node = node.func.value
        elif name(node.func) in {"iter", "next", "reversed", "enumerate", "zip"} and node.args:
            node = node.args[0]
        else:
            return set()  # something new, or a value that is not followed
    return {node.id} if isinstance(node, ast.Name) else set()


class Files:
    def __init__(self, tree: Tree, first: Files | None = None) -> None:
        self._collected = [f for f in tree if _collected(f)]
        self.project = Project(tree, self._collected)
        self._tree = tree
        self._first = first  # the version before the change
        self._modules: dict[str, Module | None] = {}
        self._done: dict[tuple, Outcome] = {}
        self._active: list[ast.AST] = []
        self._cut: set[ast.AST] = set()  # functions that were still running and that the current result lacks
        self._partial: dict[tuple, tuple[Outcome, set[ast.AST]]] = {}
        self._count = 0
        self._imports: dict[tuple[str | Target, str], set[str]] = {}
        self._run_by: dict[str, set[str]] = {}
        self._programs: dict[str, list[str]] = {}
        self._outside: dict[str, bool] = {}
        self._used: dict[tuple[str, frozenset[str]], set[str]] = {}
        self._settled: dict[str, bool] = {}
        self._loadable: dict[str, set[str]] = {}
        self._late: dict[str, set[str]] = {}
        self._run_loads: set[str] | None = None
        self._met: dict[str, set[str]] = {}
        self._alters: dict[str, set[str]] = {}
        self._writers: dict[ast.AST, bool] = {}

    @classmethod
    def pair(cls, before: Tree, after: Tree) -> tuple[Files, Files]:
        first = cls(before)
        return first, cls(after, first)

    def module(self, file: str) -> Module | None:
        if file not in self._modules:
            self._modules[file] = None  # an import cycle
            source = self.project.source(file)
            self._modules[file] = Module(source, EVERYTHING, self, file) if source else None
        return self._modules[file]

    # Imports

    def imported(self, path: str, user: str) -> set[str]:
        """Slots of other modules that change when a file imports this one, and that did not change before."""
        if self._first is None:
            return set()
        if (path, user) not in self._imports:
            files = self.project.closure(self.project.files(path))
            self._imports[path, user] = {slot for file in files for slot in self.changes(file, user)}
        return self._imports[path, user]

    def arriving(self, parts: Target, user: str) -> set[str]:
        """The same for an import at run time that can load one of several files. A test run has the collected files already."""
        first = self._first
        if first is None:
            return set()
        if (parts, user) not in self._imports:
            met = first.run_by("")
            files = self.project.closure(sorted(self.project.targets(parts)))
            self._imports[parts, user] = {slot for file in files if not (file in met and self.same(file, file))
                                          for slot in self.changes(file, user)}
        return self._imports[parts, user]

    def loaded(self, file: str, old: str) -> dict[int, set[str]]:
        """The same for a file: what each line of it changes. old is its path before a rename."""
        own = self.project.module_name(file) + "."
        found: dict[int, set[str]] = {}
        rows = [(line, slot) for line, path in self.project.imports(file) for slot in self.imported(path, file)
                if not slot.startswith(own)]
        for line, slot in rows + ([] if self.same(file, old) else self._outward(file)):
            found.setdefault(line, set()).add(slot)
        return found

    def used_from(self, file: str) -> set[str]:
        """Names that other test files take from this one. "*" stands for all of them."""
        found = set()
        for other in self._tree:
            if other != file and other.endswith(".py") and (test_side(other) or _collected(other)):
                found |= self.project.taken(other).get(file, set())
        return found

    def changes(self, file: str, user: str) -> set[str]:
        """What the statements of this file change in other modules, unless the tests already met that change."""
        first = self._first
        found = self.outward(file)
        return set() if found and first is not None and file in first.run_by(user) and self.same(file, file) else found

    def same(self, file: str, old: str) -> bool:
        """Whether both versions of a file do the same to other modules when they are imported."""
        first = self._first
        return first is not None and first.project.readable(old) and (
            first._tree[old].data == self._tree[file].data or first.program(old) == self.program(file))

    def outward(self, file: str) -> set[str]:
        return {slot for _, slot in self._outward(file)}

    def _outward(self, file: str) -> list[tuple[int, str]]:
        """What the import of this file changes in other modules, with the line."""
        module, own = self.module(file), self.project.module_name(file) + "."
        return [(entry.stmt.lineno, slot) for entry in (module.entries if module else ()) for effect in entry.effects
                if (slot := self._slot(effect, own)) and not slot.startswith((own, CALLS_OUT))]

    def program(self, file: str) -> list[str]:
        """The code that decides what an import of this file does to other modules."""
        if file not in self._programs:
            module = self.module(file)
            self._programs[file] = program(self.rows(file), [e.stmt for e in module.entries]) if module else []
        return self._programs[file]

    def rows(self, file: str) -> list[Row]:
        return rows(self.project.source(file)) if self.project.readable(file) else []

    def run_by(self, user: str) -> set[str]:
        """Files that the import of this file runs. A file can be run alone. For a file that does not exist
        in this version these are the files that a run of all tests imports before the first test."""
        if user not in self._run_by:
            start = [user] if user in self._tree else self._collected
            self._run_by[user] = self.project.closure(start)
        return self._run_by[user]

    def _slot(self, effect: Effect, own: str) -> str:
        """The name of a change as another file sees it."""
        if effect.path in {UNRESOLVED, "os._exit", "os.execl", "os.execv", "os.execve", "os.execvp"}:
            return UNRESOLVED
        if effect.path == LIMIT or effect.path.startswith(CALLS_OUT):
            return effect.path
        if effect.path == ENDS or not effect.write or not effect.path:
            return effect.path if effect.path == ENDS else ""
        kind, _, rest = effect.slot.partition(".")
        if kind == "<function>":
            return UNRESOLVED
        slot = self.project.origin(own + rest if kind in {"<module>", "<class>"} else effect.slot)
        return "" if self.private(slot) else slot

    def private(self, slot: str) -> bool:
        """The content of a container that a new test helper made for itself and that the product cannot read."""
        file, rest = self.project.place(slot)
        return bool(self._first and file and file not in self._first._tree and test_side(file) and (
            len(rest) == 1 or rest[1:] == [ITEMS] and self.project.flat(slot.removesuffix("." + ITEMS)))
            and not self._named(file))

    def _named(self, file: str) -> bool:
        """Whether code outside the tests can import this file."""
        if file not in self._outside:
            word = re.compile(rb"\b" + re.escape(self.project.module_name(file).split(".")[-1].encode()) + rb"\b")
            self._outside[file] = any(word.search(f.data) or _ANY_IMPORT.search(f.data) for path, f in self._tree.items()
                                      if path.endswith(".py") and not test_side(path) and not _collected(path))
        return self._outside[file]

    # Objects

    def tests(self, file: str) -> bool:
        return test_side(file) or _collected(file)

    def named(self, key: str, file: str) -> list[str]:
        """Definitions with this name that code in a file of the tests can meet: those in every file that it can load, and
        those of the product that any other test loads, because the objects of the product can keep them."""
        near = self._reached(file)
        return [path for path, source in self.project.named(key) if source in near]

    def late(self, key: str, file: str) -> list[str]:
        """Definitions with this name that only a run-time import brings to code in a file of the product."""
        return [path for path, source in self.project.named(key) if source in self._arrivals(file)]

    def met(self, files: set[str], file: str) -> set[str]:
        """Those of the files that a test run with this file can have loaded."""
        return files & self._reached(file) if files else files

    def _reached(self, file: str) -> set[str]:
        if file not in self._loadable:
            if self._run_loads is None:
                found = self.project.reach(self._collected, lambda f: 2 if self.tests(f) else 4)
                if any(self.tests(f) and self.project.opens(f) for f in found):
                    found |= self.project.importable()
                self._run_loads = {f for f in found if not self.tests(f)}
            self._loadable[file] = self.project.reach(self._meets(file), lambda f: 5) | self._run_loads
        return self._loadable[file]

    def _arrivals(self, file: str) -> set[str]:
        """The files that only a run-time import loads for the code that meets this file."""
        if file not in self._late:
            met = self._meets(file)
            self._late[file] = self.project.reach(met, lambda f: 2 if self.tests(f) else 3) - self.project.reach(met, lambda f: 1)
        return self._late[file]

    def _meets(self, file: str) -> set[str]:
        if file not in self._met:
            users = [f for f in self._tree if f.endswith(".py") and self.tests(f) and file in self.project.closure([f])]
            self._met[file] = self.project.closure([file, *users])
        return self._met[file]

    def alters(self, file: str, called: str) -> bool:
        """Whether something of the tests that code in this file can hand over changes what it is called with.
        called is the name of the method, or empty for a call of the thing itself."""
        if file not in self._alters:
            self._alters[file] = set()  # a cycle
            given = {f for f in self._meets(file) if self.tests(f)} | self._arrivals(file)
            self._alters[file] = {n for f in given for n in self._altering(f)}
        return bool(self._alters[file] if not called else self._alters[file] & {called, ""})

    def _altering(self, file: str) -> set[str]:
        """The methods in a file that change an argument. Empty for another function, which can have any name later."""
        nodes = list(ast.walk(self.project.source(file) or ast.Module([], [])))
        methods = {s for c in nodes if isinstance(c, ast.ClassDef) for s in c.body if isinstance(s, FUNCTIONS)}
        return {node.name if node in methods and node.name != "__call__" else "" for node in nodes  # type: ignore[union-attr]
                if isinstance(node, (*FUNCTIONS, ast.Lambda)) and self._changes_argument(node, file, node in methods)}

    def _changes_argument(self, node: ast.AST, file: str, method: bool) -> bool:
        """Whether a body writes to an argument, or gives it to a function of the tree that does."""
        if node not in self._writers:
            self._writers[node] = False  # a cycle
            args = node.args  # type: ignore[attr-defined]
            names = {a.arg for a in [*args.posonlyargs, *args.args][method:]} | {a.arg for a in args.kwonlyargs}
            self._writers[node] = bool(names) and self._writes(node, names, file)
        return self._writers[node]

    def _writes(self, node: ast.AST, names: set[str], file: str) -> bool:
        inner = list(ast.walk(node))
        for _ in range(2):  # row = rows[0], also when a loop does it further down
            for n in inner:
                value = n.iter if isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)) else getattr(n, "value", None)
                if isinstance(n, (ast.Assign, ast.AnnAssign, ast.NamedExpr, ast.For, ast.AsyncFor, ast.comprehension)) and (
                        _roots(value) & names):
                    names |= {t.id for r in (n.targets if isinstance(n, ast.Assign) else [n.target])
                              for t in ast.walk(r) if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store)}
        for n in inner:
            if isinstance(n, (ast.Attribute, ast.Subscript)) and not isinstance(n.ctx, ast.Load) and _roots(n) & names or (
                    isinstance(n, ast.AugAssign) and _roots(n.target) & names):
                return True
            if isinstance(n, ast.Call):
                given = any(_roots(v) & names for v in (*n.args, *(k.value for k in n.keywords)))
                called = name(n.func).split(".")[-1]
                if isinstance(n.func, ast.Attribute) and called in MUTATORS and _roots(n.func.value) & names or (
                        given and called in {"setattr", "delattr", "setitem", "delitem"}):
                    return True
                item = self.project.find(path) if given and (path := self.project.path(n.func, file)) else None
                if item and isinstance(item.node, FUNCTIONS) and self._changes_argument(item.node, item.file, item.owner is not None):
                    return True
        return False

    def _lineage(self, item: Item | None) -> Iterator[tuple[Module, ast.ClassDef, str]]:
        """A class and its bases, also when they come from other files."""
        waiting, seen = [item], set()
        while waiting:
            found = waiting.pop()
            if found and isinstance(found.node, ast.ClassDef) and found.node not in seen and (module := self.module(found.file)):
                seen.add(found.node)
                yield module, found.node, found.file
                waiting += [self.project.find(p) for b in found.node.bases if (p := self.project.path(b, found.file))]

    def _hooks(self, item: Item | None, skip: frozenset[str]) -> set[str]:
        return {slot for module, node, file in self._lineage(item) for e in module.implicit(node, skip)
                if (slot := self._slot(e, self.project.module_name(file) + "."))}

    def used(self, path: str, skip: frozenset[str]) -> set[str]:
        """What the operators and properties of a shared object change."""
        if (path, skip) not in self._used:
            self._used[path, skip] = set()  # a cycle
            item = self.project.find(path)
            made = item.node if item and item.kind == "object" else None
            if item and isinstance(made, ast.Call) and (cls := self.project.path(made.func, item.file)):
                self._used[path, skip] = self._hooks(self.project.find(cls), skip)
        return self._used[path, skip]

    def settled(self, path: str) -> bool:
        """Whether code that gets this shared object cannot change anything through it."""
        if path not in self._settled:
            self._settled[path] = False  # a cycle
            above = path.rpartition(".")[0]
            if above and self.project.find(path) is None and self.project.find(above):
                self._settled[path] = self.settled(above)  # State.DONE.value
                return self._settled[path]
            item = self.project.find(path) if self.project.frozen(path) else None
            made = item.node if item and item.kind == "object" else None
            cls = self.project.find(self.project.path(made.func, item.file)) if item and isinstance(made, ast.Call) else None
            methods = [f"{self.project.module_name(cls.file)}.{cls.node.name}.{s.name}" for s in cls.node.body
                       if isinstance(s, FUNCTIONS)] if cls and isinstance(cls.node, ast.ClassDef) else []
            self._settled[path] = item is not None and not any(self.call(m).changes for m in methods)
        return self._settled[path]

    def subclassed(self, path: str) -> set[str]:
        """What a new subclass of this class runs: __init_subclass__ and the metaclass."""
        found: set[str] = set()
        for _, node, file in self._lineage(self.project.find(path)):
            if hook := self.project.member(node, "__init_subclass__", file):
                found |= {s for s, _ in self.call(f"{self.project.module_name(hook.file)}.{node.name}.__init_subclass__").changes}
            for keyword in node.keywords:
                if keyword.arg == "metaclass" and (meta := self.project.find(self.project.path(keyword.value, file))):
                    found |= self._hooks(meta, frozenset())
        return found

    # Calls

    def call(self, path: str, receiver: Binding | None = None, given: tuple[Binding, ...] = (),
             named: tuple[tuple[str, Binding], ...] = (), *, managed: bool = False) -> Outcome:
        """receiver is the object of a method call that the path names by its class."""
        options = self.project.options(path)
        if not options:
            return _NOTHING
        if len(options) > 1:
            if len(options) > MAX_NAMED:
                return Outcome(frozenset({(LIMIT, "")}))
            found = [self._call(p, receiver, given, named, managed) for p in options]
            same = {o.value for o in found}
            return Outcome(frozenset().union(*(o.changes for o in found)), frozenset().union(*(o.inside for o in found)),
                           same.pop() if len(same) == 1 else Binding("unknown", made=path))
        return self._call(options[0], receiver, given, named, managed)

    def _call(self, path: str, receiver: Binding | None, given: tuple[Binding, ...],
              named: tuple[tuple[str, Binding], ...], managed: bool) -> Outcome:
        item = self.project.exact(path)
        if item is None or not isinstance(item.node, (ast.ClassDef, *FUNCTIONS, ast.Lambda)):
            return _NOTHING
        key = item, receiver, given, named, managed
        if key in self._done:
            return self._done[key]
        if key in self._partial and self._partial[key][1].issubset(self._active):  # a new run would stop at the same places
            self._cut |= self._partial[key][1]
            return self._partial[key][0]
        if item.node in self._active:
            self._cut.add(item.node)
            return _NOTHING
        self._count = self._count + 1 if self._active else 0
        if self._count > _MAX_CALLS or len(self._active) > 60:
            return Outcome(frozenset({(LIMIT, "")}))
        self._active.append(item.node)
        above, self._cut = self._cut, set()
        try:
            result = self._run(item, path, receiver, given, named, managed)
        finally:
            self._active.pop()
            lacks = self._cut - {item.node}
            self._cut = above | lacks
        if lacks:
            self._partial[key] = result, lacks
        else:
            self._done[key] = result
        return result

    def _run(self, item: Item, path: str, receiver: Binding | None, given: tuple[Binding, ...],
             named: tuple[tuple[str, Binding], ...], managed: bool) -> Outcome:
        module, node = self.module(item.file), item.node
        if module is None:
            return _NOTHING
        own = self.project.module_name(item.file)
        if isinstance(node, ast.ClassDef):
            made_changes: set[tuple[str, str]] = set()
            for hook in ("__new__", "__init__", "__post_init__"):
                if method := self.project.member(node, hook, item.file):
                    owner = node if method.file == item.file else method.owner
                    made_changes |= self._run(method, path, Binding("instance", node=owner), given, named, False).changes
            made_changes |= {(slot, "") for e in module.implicit(node) if (slot := self._slot(e, own + "."))}
            return Outcome(frozenset(made_changes), value=Binding("unknown", made=f"{own}.{node.name}"))
        assert isinstance(node, (*FUNCTIONS, ast.Lambda))
        marks = {name(d) for d in getattr(node, "decorator_list", ())}
        first: Binding | None = None
        if item.owner is not None and "staticmethod" not in marks:
            if "classmethod" in marks:
                first = Binding("class", node=item.owner)
            elif receiver is not None and receiver.path:
                first = Binding("external", receiver.path)
            elif receiver is not None:
                made = self.project.find(receiver.made) if receiver.made else None
                first = (receiver if receiver.kind == "instance" else
                         Binding("instance", node=made.node if made and made.file == item.file else item.owner))
            elif item.bound:
                first = Binding("external", item.receiver)
        effects, inside, value, hidden = module.run(node, first, given, dict(named), managed)
        found = {(slot, e.when) for e in effects if (slot := self._slot(e, own + "."))}
        # An unknown object is mostly a new instance, but for module in MODULES: module.value = 1 is not.
        modules = {held for held in hidden if self.project.kind(held) == "module"}
        for key in {e.node.attr for e in effects if e.write and not e.path and isinstance(e.node, ast.Attribute)}:
            found |= {(self.project.origin(path), "") for held in modules if self.project.find(path := f"{held}.{key}")}
        for mark in getattr(node, "decorator_list", ()):
            found |= self._wrapped(self.project.path(mark.func if isinstance(mark, ast.Call) else mark, item.file))
        within = frozenset(self.project.origin(own + "." + s.partition(".")[2] if s.startswith("<") else s) for s in inside)
        return Outcome(frozenset(found), within, value)

    def _wrapped(self, path: str) -> set[tuple[str, str]]:
        """What the functions inside a decorator change around each call."""
        item = self.project.find(path) if path else None
        module = self.module(item.file) if item else None
        if item is None or module is None or not isinstance(item.node, FUNCTIONS):
            return set()
        own = self.project.module_name(item.file) + "."
        return {(slot, "") for inner in ast.walk(item.node) if isinstance(inner, FUNCTIONS) and inner is not item.node
                for effect in module.run(inner, None, (), {}, False)[0] if (slot := self._slot(effect, own))}
