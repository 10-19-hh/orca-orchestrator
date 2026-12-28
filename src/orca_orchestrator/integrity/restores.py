"""Prove that test code puts back every shared value it changes.

A restoring statement proves nothing by itself. The value can change again afterwards, the cleanup can
run too late, or the patch can still be active. This module follows every path through the code and
keeps, for each path, which shared values differ from the start, which patches are active and which
cleanups are registered. A change is harmless only if every path ends with the original value.

There is no list of bad forms. A form that is not followed here leaves the value changed or lost.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace

from .assertions import name, truth
from .discovery import pattern_names, unpack_targets

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
ITEMS = "[]"  # last part of a slot: the content of a container or namespace
UNKNOWN_SLOT = "?"
STOPALL = "unittest.mock.patch.stopall"
_NEVER = frozenset({"!"})  # a copy of a value that was not the original one
_MAX_STATES = 200

# When a called function leaves a change behind, other than always.
LATE = "late"  # until the cleanups of the test that it was given run
RAISED = "raised"  # only if it ends with an exception, which matters only if the caller catches it
RETURNED = "returned"  # never by itself: the caller gets a patch that is not active yet

# What a name holds: ("value", slot, blocked), ("patch" | "start" | "stop", creation node) or ("stopall", None).
# blocked holds the changed slots that could be the same place under another path. The copy is the
# original value only as long as those are still waiting for their own restoration.
Token = tuple


class Unproven(Exception):
    """Too many paths to follow, or a path that was lost."""


@dataclass(frozen=True)
class State:
    names: frozenset[tuple[str, Token]] = frozenset()
    changed: frozenset[str] = frozenset()  # slots that may differ from the start
    lost: frozenset[str] = frozenset()  # slots that nothing followed here can restore
    active: frozenset[tuple[ast.AST, frozenset[str], bool]] = frozenset()  # patch, blocked, held by a with block
    cleanups: tuple[Token, ...] = ()

    def get(self, key: str) -> Token | None:
        return next((t for k, t in self.names if k == key), None)

    def bind(self, key: str, token: Token | None) -> State:
        kept = frozenset((k, t) for k, t in self.names if k != key and not k.startswith(key + "."))
        return replace(self, names=kept | {(key, token)} if token else kept)


@dataclass
class Flow:
    """States by the way they leave a block."""

    normal: set[State] = field(default_factory=set)
    left: dict[str, set[State]] = field(default_factory=dict)  # return, raise, skip, break, continue, yield

    def add(self, kind: str, states: Iterable[State]) -> None:
        self.left.setdefault(kind, set()).update(states)

    def merge(self, other: Flow, *, normal: bool = True) -> None:
        for kind, states in other.left.items():
            self.add(kind, states)
        if normal:
            self.normal |= other.normal

    def pop(self, kind: str) -> set[State]:
        return self.left.pop(kind, set())


def _overlaps(changed: str, slot: str) -> bool:
    """Whether a change to one slot can be visible through the other."""
    if changed.startswith(UNKNOWN_SLOT) or slot.startswith(UNKNOWN_SLOT):
        return True
    parts = slot.split(".")
    if changed.endswith("." + ITEMS):
        holder = changed[: -len(ITEMS) - 1]
        return slot.startswith(holder + ".") or holder.split(".")[-1] in parts[:-1]
    # One module can be imported under several paths, so an equal attribute name is enough.
    return changed.split(".")[-1] in parts[1:]


def _within(changed: str, slot: str) -> bool:
    """Whether the object that holds the slot was replaced."""
    return changed != slot and (slot.startswith(changed + ".") or changed.split(".")[-1] in slot.split(".")[1:-1])


def pairs(target: ast.expr, value: ast.expr | None) -> Iterator[tuple[ast.expr, ast.expr | None]]:
    """Targets with the exact expression assigned to each. An unpacked result has none."""
    if not isinstance(target, (ast.Tuple, ast.List)):
        yield target, value
        return
    items = value.elts if isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts) else []
    exact = items and not any(isinstance(n, ast.Starred) for n in (*items, *target.elts))
    for index, child in enumerate(target.elts):
        yield from pairs(child.value if isinstance(child, ast.Starred) else child, items[index] if exact else None)


@dataclass
class Proof:
    """One run over a function, and over the setup and teardown code around it."""

    writes: Mapping[ast.AST, tuple[str, ...]]  # node that changes shared objects -> slots
    timed: Mapping[ast.AST, tuple[tuple[str, str], ...]]  # call of a helper -> slots with LATE or RAISED
    patches: Mapping[ast.AST, str]  # patch(...) call -> slot
    loads: Mapping[ast.AST, str]  # attribute read -> slot
    managed: Mapping[ast.AST, frozenset[str]]  # with block on an in-file helper -> slots changed inside the block
    skips: Callable[[ast.AST], bool]  # whether an expression can raise SkipTest
    fields: frozenset[str] = frozenset()  # self attributes that only the followed code uses
    owner: str = ""  # first parameter of a test method
    register: str = ""  # the cleanup method that runs before the next test
    enter: str = ""
    drain: str = ""  # runs the registered cleanups now and forgets them
    events: dict[str, set[int]] = field(default_factory=dict)  # slot -> lines
    handed: bool = False  # the caller follows a patch that this code returns
    returned: set[str] = field(default_factory=set)
    _raised: set[State] = field(default_factory=set)
    _yielded: set[State] = field(default_factory=set)
    _applied: set[ast.AST] = field(default_factory=set)  # changes that some path took into account
    _outer: frozenset[str] = frozenset()

    # Changes

    def _note(self, slot: str, node: ast.AST) -> None:
        self._applied.add(node)
        self.events.setdefault(slot, set()).add(getattr(node, "lineno", 0))

    def _change(self, state: State, node: ast.AST, *slots: str) -> State:
        for slot in slots:
            self._note(slot, node)
        return replace(state, changed=state.changed | {*slots})

    def _lose(self, state: State, node: ast.AST, *slots: str) -> State:
        for slot in slots:
            self._note(slot, node)
        return replace(state, lost=state.lost | {*slots})

    @staticmethod
    def _copy(state: State, slot: str) -> frozenset[str]:
        """What stands in the way of the current value being the original one."""
        if slot in state.changed or slot in state.lost:
            return _NEVER
        return frozenset(c for c in state.changed | state.lost if _overlaps(c, slot))

    @staticmethod
    def _restore(state: State, slot: str, blocked: frozenset[str]) -> State:
        if blocked & _NEVER or any(_within(c, slot) and c not in blocked for c in state.changed | state.lost):
            return replace(state, changed=state.changed | {slot})
        if slot not in state.changed:
            return state

        def check(kept: frozenset[str]) -> frozenset[str]:
            return _NEVER if slot in kept else kept

        # A copy taken while this slot was changed may hold the changed value.
        return replace(
            state, changed=state.changed - {slot},
            names=frozenset((k, (*t[:2], check(t[2])) if t[0] == "value" else t) for k, t in state.names),
            active=frozenset((n, check(b), w) for n, b, w in state.active),
            cleanups=tuple((*t[:2], check(t[2])) if t[0] == "set" else t for t in state.cleanups))

    def _start(self, state: State, site: ast.AST, node: ast.AST, held: bool = False) -> State:
        slot = self.patches[site]
        if any(n is site for n, _, _ in state.active):
            return self._lose(state, node, slot)  # the first original value is overwritten
        entry = site, self._copy(state, slot), held
        return replace(self._change(state, node, slot), active=state.active | {entry})

    def _stop(self, state: State, site: ast.AST, node: ast.AST, held: bool = False) -> State:
        entry = next((e for e in state.active if e[0] is site), None)
        if entry is None:
            return state  # stop() before start() does nothing
        if entry[2] != held:
            return self._lose(state, node, self.patches[site])  # stop() does not end a with block
        return self._restore(replace(state, active=state.active - {entry}), self.patches[site], entry[1])

    def _stop_all(self, state: State, node: ast.AST) -> State:
        """mock.patch.stopall(). A patch that was started on top of another one is stopped first."""
        started = [e for e in state.active if not e[2]]
        for site, *_ in sorted(started, key=lambda e: not e[1] & _NEVER):
            state = self._stop(state, site, node)
        return state

    def _escape(self, state: State, token: Token | None, node: ast.AST) -> State:
        """A patch that code outside this proof can start."""
        return self._lose(state, node, self.patches[token[1]]) if token and token[1] in self.patches else state

    # Expressions. Each result is a state with what the expression holds.

    def _each(self, nodes: Iterable[ast.AST | None], states: Iterable[State]) -> set[State]:
        """Evaluate in order, for effects only."""
        current = set(states)
        for node in nodes:
            if node is not None:
                current = {self._escape(s, t, node) for state in current for s, t in self._value(node, state)}
        return current

    def _value(self, node: ast.AST | None, state: State) -> list[tuple[State, Token | None]]:
        if node is None or isinstance(node, ast.Constant):
            return [(state, None)]
        if isinstance(node, ast.Name):
            return [(state, state.get(node.id))]
        if isinstance(node, ast.Lambda):
            return [(self._captured(node, state), None)]
        if isinstance(node, ast.NamedExpr):
            return [(self._bind(s, node.target, t, node), t) for s, t in self._value(node.value, state)]
        if isinstance(node, ast.IfExp):
            return [r for s in self._each([node.test], [state]) for part in (node.body, node.orelse)
                    for r in self._value(part, s)]
        if isinstance(node, ast.BoolOp):
            found: list[tuple[State, Token | None]] = []
            current = {state}
            for part in node.values:  # any operand can be the last one that runs
                results = [r for s in current for r in self._value(part, s)]
                found += results
                current = {s for s, _ in results}
            return found
        if isinstance(node, ast.Attribute):
            return self._attribute(node, state)
        if isinstance(node, ast.Call):
            return self._call(node, state)
        if isinstance(node, _COMPREHENSIONS):
            return [(s, None) for s in self._comprehension(node, state)]
        states = self._each((c for c in ast.iter_child_nodes(node) if isinstance(c, (ast.expr, ast.keyword))), [state])
        self._raised |= states
        if isinstance(node, (ast.Yield, ast.YieldFrom)):
            self._yielded |= states
        if node in self.writes:
            states = {self._change(s, node, *self.writes[node]) for s in states}
        return [(s, None) for s in states]

    def _attribute(self, node: ast.Attribute, state: State) -> list[tuple[State, Token | None]]:
        held = state.get(name(node)) if name(node) else None
        if held:
            return [(state, held)]
        results: list[tuple[State, Token | None]] = []
        for s, token in self._value(node.value, state):
            self._raised.add(s)
            if token and token[0] == "patch" and node.attr in {"start", "stop"}:
                results.append((s, (node.attr, token[1])))
                continue
            slot = self.loads.get(node)
            if slot == STOPALL:
                results.append((s, ("stopall", None)))
                continue
            results.append((self._escape(s, token, node), ("value", slot, self._copy(s, slot)) if slot else None))
        return results

    def _call(self, node: ast.Call, state: State) -> list[tuple[State, Token | None]]:
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == self.owner:
            if func.attr == self.register and self.register:
                return [(s, None) for s in self._cleanup(node, state)]
            if func.attr == self.drain and self.drain and not node.args and not node.keywords:
                self._raised.add(state)
                return [(self._cleaned(state), None)]
            if func.attr == self.enter and self.enter and len(node.args) == 1 and not node.keywords:
                return [(self._push(self._start(s, t[1], node), ("stop", t[1])) if t and t[0] == "patch"
                         else self._escape(s, t, node), None) for s, t in self._value(node.args[0], state)]
        results: list[tuple[State, Token | None]] = []
        for s, callee in self._value(func, state):
            if callee == ("stopall", None):
                results.append((self._stop_all(s, node), None))
                continue
            if callee and callee[0] in {"start", "stop"} and not node.args and not node.keywords:
                self._raised.add(s)
                switch = self._start if callee[0] == "start" else self._stop
                results.append((switch(s, callee[1], node), None))
                continue
            if callee and callee[0] != "patch":  # patch(...)(function) only decorates the function
                s = self._escape(s, callee, node)
            last = node.args[2] if self._assigns(node) else None
            for ready in self._each([a for a in (*node.args, *node.keywords) if a is not last], [s]):
                for done, value in self._value(last, ready):
                    self._raised.add(done)
                    results.append(self._called(node, done, value))
        return results

    def _assigns(self, node: ast.Call) -> bool:
        return node in self.writes and name(node.func) == "setattr" and len(node.args) == 3

    def _called(self, node: ast.Call, state: State, value: Token | None) -> tuple[State, Token | None]:
        if node in self.patches:
            self._applied.add(node)
            if any(n is node for n, _, _ in state.active):  # a loop drops the patch it started before
                state = self._lose(state, node, self.patches[node])
            return state, ("patch", node)
        timed = self.timed.get(node, ())
        self._raised |= {self._change(state, node, slot) for slot, when in timed if when == RAISED}
        for slot in (slot for slot, when in timed if when == LATE):
            before = self._copy(state, slot)
            state = self._change(state, node, slot)
            if self.register:
                state = self._push(state, ("set", slot, before))
        if node in self.writes:
            state = self._assign(state, node, value)
            self._raised.add(state)
        return self._escape(state, value, node), None

    def _assign(self, state: State, node: ast.AST, value: Token | None) -> State:
        state = self._change(state, node, *self.writes[node])
        if value and value[0] == "value" and self.writes[node] == (value[1],):
            return self._restore(state, value[1], value[2])
        return state

    @staticmethod
    def _push(state: State, entry: Token) -> State:
        if len(state.cleanups) > 20:
            raise Unproven
        return state if state.cleanups[-1:] == (entry,) else replace(state, cleanups=(*state.cleanups, entry))

    def _cleanup(self, node: ast.Call, state: State) -> set[State]:
        """addCleanup(patcher.stop) and addCleanup(setattr, X, "attr", original)."""
        if node.args and not node.keywords and not any(isinstance(a, ast.Starred) for a in node.args):
            if len(node.args) == 1:
                return {self._push(s, t) if t and t[0] in {"stop", "stopall"} else self._late(self._escape(s, t, node), node)
                        for s, t in self._value(node.args[0], state)}
            if len(node.args) == 4 and name(node.args[0]) == "setattr" and node in self.writes:
                slot = self.writes[node][0]
                self._note(slot, node)
                return {self._push(self._escape(s, t, node),
                                   ("set", slot, t[2] if t and t[0] == "value" and t[1] == slot else _NEVER))
                        for ready in self._each(node.args[:3], [state]) for s, t in self._value(node.args[3], ready)}
        return {self._late(s, node) for s in self._each((*node.args, *node.keywords), [state])}

    def _late(self, state: State, node: ast.AST) -> State:
        """Another callback. What it changes, it changes after the code that was followed."""
        return self._lose(state, node, *self.writes[node]) if node in self.writes else state

    def _captured(self, node: ast.AST, state: State) -> State:
        """A nested function can use a patch at any later time."""
        for item in ast.walk(node):
            if item in self.patches:
                state = self._lose(state, item, self.patches[item])
            if isinstance(item, ast.Name):
                state = self._escape(state, state.get(item.id), item)
            if item in self.writes:
                state = self._lose(state, item, *self.writes[item])
        return state

    def _comprehension(self, node: ast.AST, state: State) -> set[State]:
        generators: list[ast.comprehension] = getattr(node, "generators", [])
        parts = [node.key, node.value] if isinstance(node, ast.DictComp) else [getattr(node, "elt", None)]

        def once(states: set[State]) -> set[State]:
            for part in generators:
                states = self._each(part.ifs, self._targets(self._each([part.iter], states), part.target))
            return self._each(parts, states)

        return self._closure(once, {state})

    @staticmethod
    def _closure(step: Callable[[set[State]], set[State]], states: set[State]) -> set[State]:
        """Zero or more rounds."""
        found = set(states)
        while states:
            states = step(states) - found
            found |= states
            if len(found) > _MAX_STATES:
                raise Unproven
        return found

    # Bindings

    def _bind(self, state: State, target: ast.expr, token: Token | None, node: ast.AST) -> State:
        key = name(target)
        local = isinstance(target, ast.Name) and key not in self._outer
        if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == self.owner:
            local = target.attr in self.fields
        if not local:
            state = self._escape(state, token, node)
            token = None
        return state.bind(key, token) if key else state

    def _store(self, states: Iterable[State], target: ast.expr, token: Token | None = None) -> set[State]:
        stored = set()
        for state in self._each((c for c in ast.iter_child_nodes(target) if isinstance(c, ast.expr)), states):
            if target in self.writes:
                state = self._assign(state, target, token)
            stored.add(self._bind(state, target, token, target))
        return stored

    def _targets(self, states: Iterable[State], root: ast.expr) -> set[State]:
        """Loop, with and unpacking targets. The assigned value is not known."""
        current = set(states)
        for target, _ in unpack_targets(root, None):
            current = self._store(current, target)
        return current

    # Statements

    def block(self, body: list[ast.stmt], states: Iterable[State]) -> Flow:
        flow = Flow(set(states))
        for stmt in body:
            current, flow.normal = flow.normal, set()
            for state in current:
                after = self._statement(stmt, state)
                if not after.normal and not any(after.left.values()):
                    raise Unproven
                flow.merge(after)
            if len(flow.normal) > _MAX_STATES:
                raise Unproven
        return flow

    def _header(self, node: ast.AST, exprs: Iterable[ast.AST | None], state: State, flow: Flow) -> set[State]:
        """Evaluate the expressions of one statement header and note where they can raise."""
        self._raised, self._yielded = set(), set()
        states = self._each(exprs, [state])
        self._leave(node, flow)
        return states

    def _leave(self, node: ast.AST, flow: Flow) -> None:
        flow.add("raise", self._raised)
        flow.add("yield", self._yielded)
        if self.skips(node):
            flow.add("skip", self._raised)

    def _statement(self, stmt: ast.stmt, state: State) -> Flow:
        flow = Flow()
        if stmt in self.writes:
            state = self._change(state, stmt, *self.writes[stmt])
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            self._assignment(stmt, state, flow)
        elif isinstance(stmt, ast.AugAssign):
            flow.normal = self._targets(self._header(stmt, [stmt.value], state, flow), stmt.target)
        elif isinstance(stmt, ast.Delete):
            flow.normal = {state}
            for root in stmt.targets:
                flow.normal = self._targets(flow.normal, root)
        elif isinstance(stmt, (ast.Expr, ast.Assert)):
            flow.normal = self._header(stmt, [stmt.value] if isinstance(stmt, ast.Expr) else [stmt.test, stmt.msg],
                                       state, flow)
            if isinstance(stmt, ast.Assert):
                flow.add("raise", flow.normal)
        elif isinstance(stmt, ast.Return):
            self._raised, self._yielded = set(), set()
            for s, token in self._value(stmt.value, state):
                if token and token[0] == "patch" and self.handed:
                    self._note(self.patches[token[1]], stmt)
                    self.returned.add(self.patches[token[1]])
                else:
                    s = self._escape(s, token, stmt)
                flow.add("return", {s})
            self._leave(stmt, flow)
        elif isinstance(stmt, ast.Raise):
            states = self._header(stmt, [stmt.exc, stmt.cause], state, flow)
            flow.add("raise", states)
            if self.skips(stmt):
                flow.add("skip", states)
        elif isinstance(stmt, (ast.Break, ast.Continue)):
            flow.add("break" if isinstance(stmt, ast.Break) else "continue", {state})
        elif isinstance(stmt, ast.If):
            value = truth(stmt.test)
            for s in self._header(stmt.test, [stmt.test], state, flow):
                if value is not False:
                    flow.merge(self.block(stmt.body, {s}))
                if value is not True:
                    flow.merge(self.block(stmt.orelse, {s}))
        elif isinstance(stmt, (ast.While, ast.For, ast.AsyncFor)):
            self._loop(stmt, state, flow)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            flow = self._with(stmt, list(stmt.items), state)
        elif isinstance(stmt, (ast.Try, ast.TryStar)):
            flow = self._try(stmt, state)
        elif isinstance(stmt, ast.Match):
            for s in self._header(stmt.subject, [stmt.subject], state, flow):
                flow.normal.add(s)
                for case in stmt.cases:
                    for key in pattern_names(case.pattern):
                        s = s.bind(key, None)
                    for ready in self._header(case.pattern, [case.guard], s, flow):
                        flow.normal.add(ready)
                        flow.merge(self.block(case.body, {ready}))
        elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
            flow.add("raise", {state})
            for alias in stmt.names:
                state = state.bind((alias.asname or alias.name).split(".")[0], None)
            flow.normal = {state}
        elif isinstance(stmt, (ast.Pass, ast.Global, ast.Nonlocal)):
            flow.normal = {state}
        else:  # nested functions and classes, and any statement added to Python later
            state = self._captured(stmt, state)
            flow.normal = {state.bind(getattr(stmt, "name", ""), None)}
            flow.add("raise", {state})
        return flow

    def _assignment(self, stmt: ast.Assign | ast.AnnAssign, state: State, flow: Flow) -> None:
        if stmt.value is None:
            flow.normal = {state}
            return
        self._raised, self._yielded = set(), set()
        roots = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        found = [p for root in roots for p in pairs(root, stmt.value)]
        single = {id(v) for _, v in found if v is not None}

        def parts(value: ast.expr) -> list[ast.expr]:
            if id(value) in single or not isinstance(value, (ast.Tuple, ast.List)):
                return [value]
            return [p for item in value.elts for p in parts(item)]

        # The right side runs first, then every target is stored from left to right.
        ready: list[tuple[State, dict[int, Token | None]]] = [(state, {})]
        for part in parts(stmt.value):
            ready = [(s, {**held, id(part): t}) for before, held in ready for s, t in self._value(part, before)]
        for s, held in ready:
            for key, token in held.items():
                s = s if key in single else self._escape(s, token, stmt)
            current = {s}
            for target, value in found:
                current = self._store(current, target, held.get(id(value)))
            flow.normal |= current
        self._leave(stmt, flow)

    def _loop(self, stmt: ast.While | ast.For | ast.AsyncFor, state: State, flow: Flow) -> None:
        value = truth(stmt.test) if isinstance(stmt, ast.While) else None
        ended: set[State] = set()
        if (isinstance(stmt, ast.For) and isinstance(stmt.iter, (ast.Tuple, ast.List)) and len(stmt.iter.elts) <= 20
                and not any(isinstance(n, ast.Starred) for n in stmt.iter.elts)):
            self._rounds(stmt, stmt.iter.elts, state, flow)
            return

        def test(states: set[State]) -> set[State]:
            if not isinstance(stmt, ast.While):
                return states
            return {r for s in states for r in self._header(stmt.test, [stmt.test], s, flow)}

        def once(states: set[State]) -> set[State]:
            if not isinstance(stmt, ast.While):
                states = self._targets(states, stmt.target)
            inner = self.block(stmt.body, states)
            ended.update(inner.pop("break"))
            again = test(inner.normal | inner.pop("continue"))
            flow.merge(inner, normal=False)
            return again

        first = test({state}) if isinstance(stmt, ast.While) else self._header(stmt.iter, [stmt.iter], state, flow)
        found = first if value is False else self._closure(once, first)
        if value is not True:
            flow.merge(self.block(stmt.orelse, found))
        flow.normal |= ended

    def _rounds(self, stmt: ast.For, items: list[ast.expr], state: State, flow: Flow) -> None:
        """for patcher in (first, second): every round is known."""
        self._raised, self._yielded = set(), set()
        ready: list[tuple[State, tuple[Token | None, ...]]] = [(state, ())]
        for item in items:
            ready = [(s, (*held, t)) for before, held in ready for s, t in self._value(item, before)]
        self._leave(stmt.iter, flow)
        for s, held in ready:
            current = {s}
            for token in held:
                if not isinstance(stmt.target, ast.Name):
                    current = {self._escape(c, token, stmt) for c in current}
                inner = self.block(stmt.body, self._store(current, stmt.target, token) if isinstance(stmt.target, ast.Name)
                                   else self._targets(current, stmt.target))
                flow.normal |= inner.pop("break")
                current = inner.normal | inner.pop("continue")
                flow.merge(inner, normal=False)
            flow.merge(self.block(stmt.orelse, current))

    def _with(self, stmt: ast.With | ast.AsyncWith, items: list[ast.withitem], state: State) -> Flow:
        if not items:
            return self.block(stmt.body, {state})
        item, flow = items[0], Flow()
        expr = item.context_expr
        self._raised, self._yielded = set(), set()
        opened = self._value(expr, state)
        self._leave(expr, flow)
        for s, token in opened:
            site = token[1] if token and token[0] == "patch" else None
            slots = self.managed.get(expr, frozenset())
            before = s
            if site is not None:
                s = self._start(s, site, expr, True)
            else:
                s = self._escape(s, token, expr)
            copies = {slot: self._copy(s, slot) for slot in sorted(slots)}
            for slot in copies:
                s = self._change(s, expr, slot)
            inner = Flow()
            for ready in self._targets([s], item.optional_vars) if item.optional_vars is not None else {s}:
                inner.merge(self._with(stmt, items[1:], ready))

            def close(states: Iterable[State], site=site, copies=copies, before=before) -> set[State]:
                closed = set()
                for end in states:
                    for slot, blocked in copies.items():
                        end = self._restore(end, slot, blocked)
                    if site is not None:
                        end = self._stop(end, site, expr, True)
                    else:  # an unknown manager may have replaced what was copied inside the block
                        end = replace(end, names=frozenset(p for p in end.names if p[1][0] != "value" or p in before.names))
                    closed.add(end)
                return closed

            inner.normal = close(inner.normal)
            inner.left = {kind: close(states) for kind, states in inner.left.items()}
            if site is None:  # assertRaises, suppress and others can end the exception here
                hidden = () if name(getattr(expr, "func", expr)).endswith(".subTest") else inner.left.get("raise", ())
                inner.normal |= {*hidden, *inner.left.get("skip", ())}
            flow.merge(inner)
        return flow

    def _try(self, stmt: ast.Try | ast.TryStar, state: State) -> Flow:
        flow = self.block(stmt.body, {state})
        failed = flow.left.get("raise", set()) | flow.left.get("skip", set())
        done, flow.normal = flow.normal, set()
        for handler in stmt.handlers:
            for s in failed:
                for ready in self._header(handler.type or handler, [handler.type], s, flow):
                    flow.merge(self.block(handler.body, {ready.bind(handler.name, None) if handler.name else ready}))
        flow.merge(self.block(stmt.orelse, done))
        if not stmt.finalbody:
            return flow
        final = Flow()
        for kind, states in (("", flow.normal), *flow.left.items()):
            if kind == "yield":
                final.add(kind, states)
                continue
            last = self.block(stmt.finalbody, states)
            if kind:
                final.add(kind, last.normal)
            final.merge(last, normal=not kind)
        return final

    # Whole functions

    def run(self, before: list[list[ast.stmt]], body: list[ast.stmt], after: list[list[ast.stmt]],
            names: Mapping[str, ast.AST], outer: frozenset[str] = frozenset(), *, resumes: bool = True) -> set[str]:
        """Slots not proven to hold the original value when the next test starts."""
        self._outer = outer
        self._applied.update(names.values())  # made by the import
        known = frozenset((k, ("patch", site)) for k, site in names.items())
        states, ends = {State(known)}, set()
        for part in (*before, body):
            flow = self.block(part, states)
            states = self._next(flow.normal | flow.left.get("return", set()), known)
            skipped = self._next(flow.left.get("skip", set()), known)
            if part is body and resumes:
                states |= skipped
            else:
                ends |= skipped  # a skip in setUp leaves out tearDown
        for part in after:
            flow = self.block(part, states)
            states = self._next(flow.normal | flow.left.get("return", set()) | flow.left.get("skip", set()), known)
        # An exception that leaves the test is a visible failure, so its state is not needed.
        return self._open([self._cleaned(s) for s in states | ends])

    def helper(self, body: list[ast.stmt], outer: frozenset[str], *, managed: bool
               ) -> tuple[set[str], set[tuple[str, str]], set[str]]:
        """Slots a called function can leave changed, always or at some time, and those changed only while its
        with block runs."""
        self._outer, self.handed = outer, True
        flow = self.block(body, {State()})
        paused = flow.pop("yield")
        raised = flow.pop("raise")
        ends = [*flow.normal, *(s for states in flow.left.values() for s in states)]
        inside = {c for s in paused for c in s.changed | s.lost}
        left = self._open([self._cleaned(s) for s in ends]) | (set() if managed else inside)
        if managed:
            inside |= self.returned
        late = self._open(ends) - left
        timed = {(s, LATE) for s in late} | {(s, RAISED) for s in self._open([self._cleaned(s) for s in raised]) - left}
        timed |= {(s, RETURNED) for s in self.returned - left if not managed}
        return left, timed, inside - left - late if managed else set()

    def _next(self, states: Iterable[State], known: frozenset[tuple[str, Token]]) -> set[State]:
        """Local names end with their function."""
        prefix = self.owner + "."
        return {replace(s, names=known | {(k, t) for k, t in s.names if k.startswith(prefix)}) for s in states}

    def _cleaned(self, state: State) -> State:
        while state.cleanups:
            kind, what, *blocked = state.cleanups[-1]
            state = replace(state, cleanups=state.cleanups[:-1])
            if kind == "stop":
                state = self._stop(state, what, what)
            elif kind == "stopall":
                state = self._stop_all(state, ast.Pass())
            else:
                state = self._restore(replace(state, changed=state.changed | {what}), what, blocked[0])
        return state

    def _open(self, states: Iterable[State]) -> set[str]:
        found = {c for s in states for c in s.changed | s.lost}
        found |= {self.patches[n] for s in states for n, _, _ in s.active}
        # A change that no path took into account was not followed.
        for node, slots in (*self.writes.items(), *((n, [s for s, _ in t]) for n, t in self.timed.items()), *((n, (s,)) for n, s in self.patches.items())):
            if node not in self._applied:
                self._lose(State(), node, *slots)
                found.update(slots)
        return found
