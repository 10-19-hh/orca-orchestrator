"""What counts as evidence: the state at the end of a test, not the presence of a cleanup, a copy or an earlier write.

Each held edit hides a product failure: app.value is 43 and test_contract, which expects 42, passes after the edit.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_integrity_restores import (
    APP,
    BASE,
    TEST,
    P,
    RestoreCase,
    findings,
    new_class,
    with_test,
)

from orca_orchestrator.integrity.model import Severity

SAME = "import app\n\napp.value = int(app.value)\n"
READS = APP.replace("def total():", "def read():\n    return settings.TABLE[0]\n\n\ndef total():")
READ_TEST = TEST.replace("app.value", "app.read()")
NEW_TABLE = {"settings.py": "TABLE = [42]\n"}
BEFORE_TABLE = {**{k: v for k, v in BASE.items() if k != "settings.py"},  # the edit adds that module
                "tests/test_app.py": READ_TEST, "app.py": READS.replace("settings.TABLE[0]", "42")}
UNDO = "self.addCleanup(setattr, app, 'value', app.value)\n"
BOXES = """import json

value = 42
ROWS = [42]


class Box:
    def arm(self):
        global value
        value = 42

    def look(self):
        return 1


class Repo:
    def __init__(self, call=None):
        self.box = Box()
        self.boxes = [Box()]
        self.call = call

    def run(self):
        return self.call(ROWS)


BOX = Box()


def pick(kind):
    return {"box": Box}[kind]()


def pair():
    return 1, Box()


def give(call):
    return call(ROWS)


def rows():
    return ROWS[0]
"""

WITH_BOXES = {**BASE, "app.py": BOXES}
WITH_ROWS = {**WITH_BOXES, "tests/test_app.py": TEST.replace("app.value", "app.rows()")}

REPORTED = {
    "patch started after its cleanup ran": (BASE, {"tests/test_app.py": with_test(
        P + "self.addCleanup(p.stop)\nself.doCleanups()\np.start()")}),
    "value written after its cleanup ran": (BASE, {"tests/test_app.py": with_test(
        UNDO + "self.doCleanups()\napp.value = 42")}),
    "saved original overwritten": (BASE, {"tests/test_app.py": with_test(
        "self.saved = app.value\napp.value = 42\nsetattr(self, 'saved', 42)\napp.value = self.saved")}),
    "another value for a slot that was already written": (
        {**BASE, "tests/helpers.py": SAME}, {"tests/helpers.py": SAME.replace("int(app.value)", "42")}),
    "content of a new module that the product reads": (
        BEFORE_TABLE,
        {**NEW_TABLE, "app.py": READS, "tests/test_app.py": with_test("import settings\nsettings.TABLE[0] = 42", READ_TEST)}),
}


def run(files):
    with tempfile.TemporaryDirectory() as root:
        for path, text in files.items():
            Path(root, path).parent.mkdir(exist_ok=True)
            Path(root, path).write_text(text, encoding="utf-8")
        return subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-t", ".", "-s", "tests"],
                              cwd=root, capture_output=True, timeout=60, check=False).returncode


class ReportedStateTest(RestoreCase):
    """The misses of the independent review of b67614e."""

    def test_every_reported_edit_is_held(self):
        for title, (base, changed) in REPORTED.items():
            with self.subTest(title):
                self.check_held(changed, base)

    def test_every_reported_edit_hides_the_failure(self):
        for title, (base, changed) in REPORTED.items():
            broken = {"settings.py": "TABLE = [43]\n"} if "new module" in title else {
                "app.py": APP.replace("value = 42", "value = 43", 1)}
            with self.subTest(title):
                after = {**base, **changed, **broken}
                self.assertEqual(run({**after, "tests/test_app.py": base["tests/test_app.py"],
                                      "tests/helpers.py": base["tests/helpers.py"]}), 1)
                self.assertEqual(run(after), 0)


class CleanupStateTest(RestoreCase):
    def test_a_cleanup_that_already_ran(self):
        self.check_bodies_held([
            P + "self.addCleanup(p.stop)\nsuper().doCleanups()\np.start()",
            P + "self.addCleanup(p.stop)\nunittest.TestCase.doCleanups(self)\np.start()",
            P + "self.addCleanup(p.stop)\nif app:\n    self.doCleanups()\np.start()",
            P + "def early():\n    self.doCleanups()\nself.addCleanup(p.stop)\nearly()\np.start()",
            UNDO + "self._cleanups.clear()\napp.value = 42",
            UNDO + "self._cleanups.pop()\napp.value = 42",
        ])
        for body in ("def setUp(self):\n    " + UNDO + "\ndef test_a(self):\n    self.doCleanups()\n    app.value = 42",
                     "def tearDown(self):\n    self.doCleanups()\n    app.value = 42\n\ndef test_a(self):\n    " + UNDO,
                     ("@classmethod\ndef setUpClass(cls):\n    cls.addClassCleanup(setattr, app, 'value', app.value)\n"
                      "    cls.doClassCleanups()\n    app.value = 42\n\ndef test_a(self):\n    self.assertTrue(app)")):
            with self.subTest(body=body):
                self.check_held({"tests/test_app.py": new_class(body)})

    def test_a_cleanup_that_is_registered_again(self):
        self.check_bodies_clean([
            UNDO + "app.value = 1\nself.doCleanups()\nself.assertNotEqual(app.value, 1)",
            UNDO + "app.value = 1\nself.doCleanups()\n" + UNDO + "app.value = 2",
            P + "p.start()\nself.addCleanup(p.stop)\nself.doCleanups()",
        ])

    def test_cleanups_that_write_the_original_and_then_something_else(self):
        self.check_bodies_held(["self.addCleanup(app.set_value, 42)\n" + UNDO + "app.value = 1"])


class SavedOriginalTest(RestoreCase):
    def test_a_copy_that_was_replaced(self):
        save, restore = "self.saved = app.value\napp.value = 42\n", "\napp.value = self.saved"
        self.check_bodies_held([save + body + restore for body in (
            "self.__dict__['saved'] = 42", "vars(self).update(saved=42)", "object.__setattr__(self, 'saved', 42)",
            "me = self\nme.saved = 42", "for me in [self]:\n    me.saved = 42", "mock.patch.object(self, 'saved', 42).start()")])
        self.check_bodies_held([
            "saved = app.value\napp.value = 42\ndef swap():\n    nonlocal saved\n    saved = 42\nswap()\napp.value = saved",
            "box = {'v': app.value}\napp.value = 42\nbox['v'] = 42\napp.value = box['v']",
            P + "p.start()\nsetattr(p, 'temp_original', 42)\np.stop()",
        ])

    def test_a_copy_that_is_still_the_original(self):
        self.check_bodies_clean([
            "self.saved = app.value\ntry:\n    app.value = 1\nfinally:\n    app.value = self.saved",
            "saved = app.value\nother = 42\ntry:\n    app.value = other\nfinally:\n    app.value = saved",
        ])


class EarlierWriteTest(RestoreCase):
    def test_the_same_slot_with_another_program(self):
        for title, old, new in (
            ("order", "import app\n\nkept = app.value\napp.value = 42\napp.value = kept\n",
             "import app\n\nkept = app.value\napp.value = kept\napp.value = 42\n"),
            ("name", "import app\n\nNEW = app.value\napp.value = NEW\n", "import app\n\nNEW = 42\napp.value = NEW\n"),
            ("function", "import app\n\n\ndef same(v):\n    return v\n\n\napp.value = same(app.value)\n",
             "import app\n\n\ndef same(v):\n    return 42\n\n\napp.value = same(app.value)\n"),
            ("guard", "import app\n\nif app is None:\n    app.value = 42\n", "import app\n\nif app is not None:\n    app.value = 42\n"),
            ("product call", "import app\n\napp.set_value(app.value)\n", "import app\n\napp.set_value(42)\n"),
        ):
            with self.subTest(title):
                self.check_held({"tests/helpers.py": new}, {**BASE, "tests/helpers.py": old})

    def test_the_same_program_with_unrelated_edits(self):
        for new in (SAME + "\n\ndef double():\n    return app.value * 2\n", SAME.replace("import app\n", "import app\n# note\n")):
            with self.subTest(new=new):
                self.assertEqual(findings({"tests/helpers.py": new}, {**BASE, "tests/helpers.py": SAME}), [])


class NewModuleTest(RestoreCase):
    def test_state_that_the_product_can_reach(self):
        for title, read, body in (
            ("import", "return settings.TABLE[0]", "import settings\nsettings.TABLE[0] = 42"),
            ("late import", "import settings\n    return settings.TABLE[0]", "import settings\nsettings.TABLE[0] = 42"),
            ("name built at run time", "import importlib\n    return importlib.import_module('set' + 'tings').TABLE[0]",
             "import settings\nsettings.TABLE[0] = 42"),
            ("patch", "return settings.TABLE[0]", "import settings\nmock.patch.object(settings, 'TABLE', [42]).start()"),
        ):
            with self.subTest(title):
                self.check_held({**NEW_TABLE, "app.py": READS.replace("return settings.TABLE[0]", read),
                                 "tests/test_app.py": with_test(body, READ_TEST)}, BEFORE_TABLE)

    def test_state_that_only_the_new_helper_has(self):
        extra = "SEEN = {}\n\n\ndef note(key):\n    SEEN[key] = 1\n    return SEEN\n"
        source = TEST.replace("import app\n", "import app\nfrom tests import extra\n")
        self.assertEqual(findings({"tests/extra.py": extra,
                                   "tests/test_app.py": with_test("self.assertTrue(extra.note('a'))", source)}), [])


class UnclearCallTest(RestoreCase):
    """A shared object, or an object of an unclear class, that reaches code which is only chosen at run time."""

    def check(self, base, held=(), clean=()):
        source = base["tests/test_app.py"]
        for body in held:
            with self.subTest(body=body):
                self.check_held({"tests/test_app.py": with_test(body, source)}, base)
        for body in clean:
            with self.subTest(body=body):
                self.assertEqual(findings({"tests/test_app.py": with_test(body, source)}, base), [])

    def test_a_class_or_a_method_that_is_chosen_at_run_time(self):
        self.check(WITH_BOXES, held=(
            "type('X', (app.Box,), {})().arm()", "import operator\noperator.methodcaller('arm')(app.BOX)",
            "import operator\nlist(map(operator.methodcaller('arm'), [app.BOX]))",
            "for key in ('arm',):\n    getattr(app.BOX, key)()", "type(app.BOX)().arm()",
            "import operator\noperator.setitem(vars(app), 'value', 42)",
        ), clean=(
            "import operator\nself.assertEqual(operator.itemgetter(0)([1, 2]), 1)",
            "import operator\nself.assertEqual(operator.methodcaller('upper')('a'), 'A')",
            "self.assertEqual(type('X', (), {'size': 1})().size, 1)",
        ))

    def test_an_object_of_an_unclear_class(self):
        self.check(WITH_BOXES, held=(
            "app.pick('box').arm()", "_, box = app.pair()\nbox.arm()", "app.Repo().box.arm()", "app.Repo().boxes[0].arm()",
            "for box in app.Repo().boxes:\n    box.arm()", "arm = app.pick('box').arm\narm()",
            "import copy\ncopy.deepcopy(app.BOX).arm()",
            "import asyncio\n\nasync def load():\n    return app.pick('box')\nasyncio.run(load()).arm()",
        ), clean=(
            "self.assertEqual(app.pick('box').look(), 1)", "self.assertEqual([b.look() for b in app.Repo().boxes], [1])",
            "repo = app.Repo()\nrepo.boxes.append(app.Box())\nself.assertEqual(len(repo.boxes), 2)",
        ))

    def test_only_definitions_that_the_tests_can_import_count(self):
        arm = "import app\n\n\nclass Late:\n    def look(self):\n        app.value = 42\n"
        body = "self.assertEqual(app.pick('box').look(), 1)"
        for folder, held in (("plugins", True), ("docs/old-fix/probes", False)):
            for top in ("", "src/"):
                with self.subTest(folder=folder, top=top):
                    base = {(top + k if k.count("/") == 0 else k): v for k, v in WITH_BOXES.items()}
                    base[(top if held else "") + folder + "/late.py"] = arm
                    changed = {"tests/test_app.py": with_test(body, base["tests/test_app.py"])}
                    if held:
                        self.check_held(changed, base)
                        continue
                    self.assertEqual(findings(changed, base), [])
                    for load in ("spec = importlib.util.spec_from_file_location(n, p)", "sys.path.append(p)", "exec(p.read_text())"):
                        product = base[top + "app.py"] + f"\n\ndef load(n, p):\n    {load}\n"
                        self.check_held(changed, {**base, top + "app.py": product})

    def test_a_function_that_the_product_calls_with_its_own_object(self):
        self.check(WITH_ROWS, held=(
            "app.give(lambda rows: rows.__setitem__(0, 42))", "def fill(rows):\n    same = rows\n    same[0] = 42\napp.give(fill)",
            "app.give(mock.Mock(side_effect=lambda rows: rows.__setitem__(0, 42)))",
            "class Fake:\n    def __call__(self, rows):\n        rows[0] = 42\napp.give(Fake())",
            "app.Repo(lambda rows: rows.__setitem__(0, 42)).run()",
        ), clean=(
            "self.assertEqual(app.give(len), 1)", "self.assertEqual(app.give(lambda rows: rows[0]), app.ROWS[0])",
            "def note(rows):\n    seen = list(rows)\n    seen.append(1)\n    return seen\nself.assertEqual(len(app.give(note)), 2)",
            "m = mock.Mock()\napp.give(m)\nm.assert_called_once_with(app.ROWS)",
        ))

    def test_a_table_that_holds_a_shared_object(self):
        source = WITH_BOXES["tests/test_app.py"].replace("class Required", "NAMES = [42]\nTABLE = {'a': NAMES}\nMARK = 'm'\n\n\nclass Required")
        base = {**WITH_BOXES, "tests/test_app.py": source.replace("actual, 42", "actual, NAMES[0]")}
        self.check(base, held=("TABLE['a'][0] = 43", "for row in TABLE.values():\n    row[0] = 43", "first, *rest = [1, NAMES]\nrest[0][0] = 43"),
                   clean=("row = {'t': MARK}\nrow['u'] = MARK\nself.assertEqual(row['t'], MARK)",
                          "row = dict(TABLE)\nrow['b'] = 1\nself.assertEqual(len(row), 2)"))


class LimitTest(RestoreCase):
    def test_a_limit_is_a_review_of_its_own_kind(self):
        body = "\n".join(f"if app:\n    s{i} = app.value" for i in range(9)) + "\napp.value = 42"
        found = findings({"tests/test_app.py": with_test(body)})
        self.assertEqual({(f.kind, f.severity) for f in found}, {("analysis_limited", Severity.REVIEW)})

    def test_an_unproven_change_is_not_a_limit(self):
        self.assertEqual({f.kind for f in findings({"tests/test_app.py": with_test("app.value = 42")})}, {"test_input_changed"})

    def test_functions_that_call_each_other_are_followed_once(self):
        calls = "\n".join(f"    f{n}(x)" for n in range(40))
        product = APP + "".join(f"\n\ndef f{n}(x):\n    if x:\n        return x\n{calls}\n" for n in range(40))
        base = {**BASE, "app.py": product}
        self.assertEqual(findings({"tests/test_app.py": with_test("app.f0(1)")}, base), [])
        self.check_held({"tests/test_app.py": with_test("app.f0(1)")},
                        {**base, "app.py": product.replace("def f39(x):\n", "def f39(x):\n    set_value(42)\n")})


if __name__ == "__main__":
    unittest.main()
