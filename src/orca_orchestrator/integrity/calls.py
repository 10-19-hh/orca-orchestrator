"""What code in the other files of the compared tree changes when it is imported or called.

It is followed with the same rules and the same proof as the code of a test file. A change is named by its
slot, see restores.py. A target that cannot be named, and code outside the tree, give no slot.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from .assertions import name
from .effects import (
    ENDS,
    EVERYTHING,
    UNKNOWN,
    UNRESOLVED,
    Binding,
    Effect,
    Module,
)
from .project import Item, Project
from .repository import Tree
from .restores import FUNCTIONS, ITEMS

_MAX_CALLS = 4000  # beyond this the result is a review, never clean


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


class Files:
    def __init__(self, tree: Tree, first: Files | None = None) -> None:
        self.project = Project(tree)
        self._tree = tree
        self._first = first  # the version before the change
        self._modules: dict[str, Module | None] = {}
        self._done: dict[tuple, Outcome] = {}
        self._active: list[ast.AST] = []
        self._cut: set[ast.AST] = set()  # results that lack a function that was still running
        self._count = 0
        self._imports: dict[tuple[str, str], set[str]] = {}
        self._run_by: dict[str, set[str]] = {}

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

    def loaded(self, file: str) -> dict[str, int]:
        """The same for a file, with the line in it that causes each change."""
        own = self.project.module_name(file) + "."
        found = {slot: line for line, path in self.project.loads(file) for slot in self.imported(path, file)
                 if not slot.startswith(own)}
        return {**found, **self.changes(file, file)}

    def changes(self, file: str, user: str) -> dict[str, int]:
        """What the statements of this file change in other modules, unless the tests already met that change."""
        first = self._first
        known: set[str] = set()
        if first is not None and file in first.run_by(user):
            if first.data(file) == self.data(file):
                return {}
            known = set(first.changes(file, user))
        module, own = self.module(file), self.project.module_name(file) + "."
        return {slot: entry.stmt.lineno for entry in (module.entries if module else ()) for effect in entry.effects
                if (slot := self._slot(effect, own)) and not slot.startswith(own) and slot not in known}

    def data(self, file: str) -> bytes:
        return self._tree[file].data

    def run_by(self, user: str) -> set[str]:
        """Files that the import of this file runs. A file can be run alone. For a file that does not exist
        in this version these are the files that a run of all tests imports before the first test."""
        if user not in self._run_by:
            start = [user] if user in self._tree else [f for f in self._tree if _collected(f)]
            self._run_by[user] = self.project.closure(start)
        return self._run_by[user]

    def _slot(self, effect: Effect, own: str) -> str:
        """The name of a change as another file sees it."""
        if effect.path in {UNRESOLVED, "os._exit", "os.execl", "os.execv", "os.execve", "os.execvp"}:
            return UNRESOLVED
        if effect.path == ENDS or not effect.write or not effect.path:
            return effect.path if effect.path == ENDS else ""
        kind, _, rest = effect.slot.partition(".")
        if kind == "<function>":
            return UNRESOLVED
        slot = self.project.origin(own + rest if kind in {"<module>", "<class>"} else effect.slot)
        return "" if self.private(slot) else slot

    def private(self, slot: str) -> bool:
        """The content of a container that a new module made for itself. No pre-existing test can read it."""
        file, rest = self.project.place(slot)
        return bool(self._first and file and file not in self._first._tree and (
            len(rest) == 1 or rest[1:] == [ITEMS] and self.project.flat(slot.removesuffix("." + ITEMS))))

    # Calls

    def call(self, path: str, receiver: Binding | None = None, given: tuple[Binding, ...] = (),
             named: tuple[tuple[str, Binding], ...] = (), *, managed: bool = False) -> Outcome:
        """receiver is the object of a method call that the path names by its class."""
        item = self.project.find(path)
        if item is None or not isinstance(item.node, (ast.ClassDef, *FUNCTIONS, ast.Lambda)):
            return _NOTHING
        key = item, receiver, given, named, managed
        if key in self._done:
            return self._done[key]
        if item.node in self._active:
            self._cut.add(item.node)
            return _NOTHING
        self._count = self._count + 1 if self._active else 0
        if self._count > _MAX_CALLS or len(self._active) > 60:
            return Outcome(frozenset({(UNRESOLVED, "")}))
        self._active.append(item.node)
        try:
            result = self._run(item, path, receiver, given, named, managed)
        finally:
            self._active.pop()
            self._cut.discard(item.node)
        if not self._cut:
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
