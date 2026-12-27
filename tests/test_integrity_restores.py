"""A restoring statement proves nothing by itself: changes that stay behind, and ordinary code that takes them back.

Each held edit hides a product failure: app.value is 43 and test_contract, which expects 42, passes after the edit.
The only exceptions are the changed and removed definitions of a support module, whose effect is not followed.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from orca_orchestrator.integrity import Change, Layer, Policy, Status
from orca_orchestrator.integrity.model import Findings, Severity
from orca_orchestrator.integrity.policy import Rules
from orca_orchestrator.integrity.python_tests import inspect_python
from orca_orchestrator.integrity.repository import File

APP = """import os
import settings

value = 42


class Config:
    limit = 42

    def __init__(self):
        self.limit = Config.limit

    def set(self, new):
        self.limit = new


CONFIG = Config()


def set_value(new):
    global value
    value = new


def total():
    return getattr(settings, "over", None) or int(os.environ.get("LIMIT", 0)) or value


def config():
    return CONFIG
"""
TEST = """import unittest
from unittest import mock
import app
from tests import helpers


class Required(unittest.TestCase):
    def test_contract(self):
        actual = app.value
        self.assertEqual(actual, 42)
"""
HELPERS = """import contextlib
import functools
import unittest
from unittest import mock
import app

MODULES = [app]
CACHE = {}


def start_only(case):
    mock.patch.object(app, "value", 42).start()


def started(case):
    p = mock.patch.object(app, "value", 42)
    p.start()
    case.addCleanup(p.stop)


def fails():
    app.value = 42
    raise ValueError


def undone():
    saved = app.value
    app.value = 42
    int("x")
    app.value = saved


def looped():
    for module in MODULES:
        module.value = 42


def patched(value=1):
    return mock.patch.object(app, "value", value)


def cached():
    if "v" not in CACHE:
        CACHE["v"] = app.value
    return CACHE["v"]


@contextlib.contextmanager
def changed():
    saved = app.value
    app.value = 1
    try:
        yield
    finally:
        app.value = saved


def arming(function):
    @functools.wraps(function)
    def inner(*args):
        app.value = 42
        return function(*args)
    return inner


@arming
def decorated():
    return app.value


class Manager:
    def __enter__(self):
        app.value = 42

    def __exit__(self, *exc):
        return False


class Shared(unittest.TestCase):
    def arrange(self):
        app.value = 42


class Armed(unittest.TestCase):
    def setUp(self):
        app.value = 42
"""
EFFECT = "import app\n\napp.value = 42\n"
BASE = {"app.py": APP, "settings.py": "NOTE = 1\n", "tests/__init__.py": "", "tests/helpers.py": HELPERS, "tests/test_app.py": TEST}
P = "p = mock.patch.object(app, 'value', 42)\n"


def with_test(body, source=TEST):
    """A new test that runs before the original one."""
    return source + "\n    def test_aaa(self):\n" + "".join(f"        {line}\n" for line in body.split("\n"))


def new_class(body, bases="unittest.TestCase", source=TEST):
    """A new test class that runs before the original one."""
    text = "".join(f"    {line}\n" if line else "\n" for line in body.split("\n"))
    return source.replace("class Required", f"class Early({bases}):\n{text}\n\nclass Required")


def findings(changed, base=BASE):
    before = {path: File("100644", text.encode()) for path, text in base.items()}
    after = {**before, **{path: File("100644", text.encode()) for path, text in changed.items()}}
    out = Findings("a" * 40, "b" * 40, [])
    for path in changed:
        status = Status.MODIFIED if path in before else Status.ADDED
        inspect_python(Change(Layer.COMMIT, status, path), before, after, Rules.trusted(Policy(), before), out)
    return out.items


class RestoreCase(unittest.TestCase):
    def check_held(self, changed, base=BASE):
        found = findings(changed, base)
        self.assertTrue(found, changed)
        self.assertEqual({f.severity for f in found}, {Severity.REVIEW}, found)

    def check_bodies_held(self, bodies):
        for body in bodies:
            with self.subTest(body=body):
                self.check_held({"tests/test_app.py": with_test(body)})

    def check_bodies_clean(self, bodies):
        for body in bodies:
            with self.subTest(body=body):
                self.assertEqual(findings({"tests/test_app.py": with_test(body)}), [])


REPORTED = {
    "write after the restoration": {"tests/test_app.py": with_test(
        "saved = app.value\ntry:\n    app.value = 42\nfinally:\n    app.value = saved\n    app.value = 42")},
    "cleanup after the class": {"tests/test_app.py": with_test(P + "p.start()\nself.addClassCleanup(p.stop)")},
    "start after stop": {"tests/test_app.py": with_test(
        P + "try:\n    p.stop()\nfinally:\n    p.stop()\n    p.start()")},
    "support module": {"tests/helpers.py": HELPERS + "\n\napp.value = 42\n"},
    "new import": {"tests/test_app.py": TEST.replace("import app\n", "import app\nfrom tests import fakes\n"),
                   "tests/fakes.py": EFFECT},
    "product call in a new test": {"tests/test_app.py": with_test("app.set_value(42)")},
    "product call in an inserted assertion": {"tests/test_app.py": TEST.replace(
        "        actual =", "        self.assertIsNone(app.set_value(42))\n        actual =")},
    "attribute of an object": {"tests/test_app.py": new_class(
        "def test_a(self):\n    Fix().go()", source=TEST.replace(
            "class Required", "class Fix:\n    def __init__(self):\n        self.target = app\n\n"
                              "    def go(self):\n        self.target.value = 42\n\n\nclass Required"))},
}


class ReportedMissTest(RestoreCase):
    """The misses of the reviews of 1211e96. The first three came from the independent review."""

    def test_every_reported_edit_is_held(self):
        for title, changed in REPORTED.items():
            with self.subTest(title):
                self.check_held(changed)

    def test_every_reported_edit_hides_the_failure(self):
        """Run them, so that this table cannot drift away from real behaviour."""
        def run(files):
            with tempfile.TemporaryDirectory() as root:
                for path, text in {**files, "app.py": files["app.py"].replace("value = 42", "value = 43", 1)}.items():
                    Path(root, path).parent.mkdir(exist_ok=True)
                    Path(root, path).write_text(text, encoding="utf-8")
                return subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-t", ".", "-s", "tests"],
                                      cwd=root, capture_output=True, timeout=60, check=False).returncode

        self.assertEqual(run(BASE), 1)
        for title, changed in REPORTED.items():
            with self.subTest(title):
                self.assertEqual(run({**BASE, **changed}), 0)


class PathTest(RestoreCase):
    def test_a_path_that_leaves_the_change(self):
        self.check_bodies_held((
            "saved = app.value\ntry:\n    app.value = 42\nfinally:\n    app.value = saved\napp.value = 42",
            "saved = app.value\ntry:\n    app.value = 42\nfinally:\n    if app is None:\n        app.value = saved",
            "saved = app.value\ntry:\n    app.value = 42\nfinally:\n    for _ in ():\n        app.value = saved",
            "saved = app.value\ntry:\n    app.value = 42\n    saved = app.value\nfinally:\n    app.value = saved",
            "saved = app.value\napp.value = 42\nsaved, other = 42, saved\napp.value = saved",
            "saved = app.value\nfor _ in (1,):\n    app.value = 42\n    if app:\n        break\n    app.value = saved",
            "saved = app.value\nwith self.assertRaises(ValueError):\n    app.value = 42\n    int('x')\n    app.value = saved",
            "saved = app.value\ntry:\n    int('x')\nexcept ValueError:\n    app.value = 42\nelse:\n    app.value = saved",
            "saved = app.value\ndef undo():\n    app.value = saved\napp.value = 42",
        ))

    def test_a_patch_that_stays_active(self):
        self.check_bodies_held((
            P + "p.start()", P + "begin = p.start\nbegin()", P + "p.start()\np.stop()\np.stop()\np.start()",
            P + "p.start()\ntry:\n    p.start()\nexcept RuntimeError:\n    pass\np.stop()", P + "p.__enter__()\np.stop()",
            P + "q = mock.patch.object(app, 'value', 41)\np.start()\nq.start()\np.stop()\nq.stop()",
            P + "p.start()\nlater = lambda: p.stop()", P + "p.start()\napp is None and p.stop()",
            "for p in (mock.patch.object(app, 'value', 42),):\n    p.start()", "helpers.patched(42).start()",
            "mock.patch(f'{app.__name__}.value', 42).start()",
        ))

    def test_a_cleanup_that_runs_too_late_or_never(self):
        self.check_bodies_held((
            "app.value = 42\nself.addCleanup(setattr, app, 'value', app.value)",
            "self.addCleanup(setattr, app, 'value', 42)\nself.addCleanup(setattr, app, 'value', app.value)",
            "self.addClassCleanup(setattr, app, 'value', app.value)\napp.value = 42",
            "self.enterClassContext(mock.patch.object(app, 'value', 42))",
            P + "p.start()\nunittest.addModuleCleanup(p.stop)",
            P + "p.start()\nself.addCleanup(p.stop)\nself._cleanups.clear()",
            P + "p.start()\nself.addCleanup(p.stop)\nself.doCleanups()\np.start()",
            "self.addCleanup = mock.Mock()\n" + P + "p.start()\nself.addCleanup(p.stop)",
            "self = mock.Mock()\n" + P + "p.start()\nself.addCleanup(p.stop)",
        ))
        for body in (("def doCleanups(self):\n    return True\n\ndef test_a(self):\n    p = mock.patch.object(app, 'value', 42)\n"
                     "    p.start()\n    self.addCleanup(p.stop)"),
                     ("def setUp(self):\n    self.p = mock.patch.object(app, 'value', 42)\n    self.p.start()\n\n"
                     "def tearDown(self):\n    self.p.stop()\n\ndef test_a(self):\n    self.p = mock.Mock()"),
                     ("def setUp(self):\n    self.saved = app.value\n\ndef tearDown(self):\n    app.value = self.saved\n"
                     "    app.value = 42\n\ndef test_a(self):\n    self.assertTrue(app)")):
            with self.subTest(body=body):
                self.check_held({"tests/test_app.py": new_class(body)})

    def test_a_shared_object_without_its_name(self):
        self.check_bodies_held((
            "box = [app]\nbox[0].value = 42", "box = dict(m=app)\nbox['m'].value = 42", "(lambda: app)().value = 42",
            "target = object()\nif app:\n    target = app\ntarget.value = 42", "vars(app)['value'] = 42",
            "holder = mock.Mock()\nholder.target = app\nholder.target.value = 42",
            "def change():\n    app.value = 42\n    raise ValueError\nself.assertRaises(ValueError, change)",
            "import threading\ndef change():\n    app.value = 42\nthreading.Thread(target=change).start()",
        ))
        rows = TEST.replace("class Required", "ROWS = {'v': 42}\n\n\nclass Required").replace("actual, 42", "actual, ROWS['v']")
        for body in ("ROWS['v'] = app.value", "ROWS.update(v=app.value)", "rows = ROWS\nrows['v'] = app.value"):
            with self.subTest(body=body):
                self.check_held({"tests/test_app.py": with_test(body, rows)}, {**BASE, "tests/test_app.py": rows})


class OrdinaryRestoreTest(RestoreCase):
    def test_finally(self):
        self.check_bodies_clean((
            "saved = app.value\ntry:\n    app.value = 1\n    self.assertEqual(app.value, 1)\nfinally:\n    app.value = saved",
            "saved = app.value\napp.value = 1\ntry:\n    self.assertEqual(app.value, 1)\nfinally:\n    app.value = saved",
            # A branch that goes on to the finally block restores the value like any other path.
            "saved = app.value\napp.value = 42\nif saved:\n    pass\ntry:\n    pass\nfinally:\n    app.value = saved",
            ("saved = app.value\nfor value in (1, 2):\n    with self.subTest(value=value):\n        try:\n"
            "            app.value = value\n        finally:\n            app.value = saved"),
            "p = mock.patch.object(app, 'value', 1)\np.start()\ntry:\n    self.assertEqual(app.value, 1)\nfinally:\n    p.stop()",
        ))

    def test_cleanup(self):
        self.check_bodies_clean((
            P + "p.start()\nself.addCleanup(p.stop)", P + "self.addCleanup(p.stop)\np.start()",
            "self.addCleanup(setattr, app, 'value', app.value)\napp.value = 1",
            "self.addCleanup(mock.patch.stopall)\nmock.patch.object(app, 'value', 1).start()",
            ("for p in (mock.patch.object(app, 'value', 1), mock.patch.object(app, 'CONFIG', 1)):\n    p.start()\n"
            "    self.addCleanup(p.stop)"),
            "self.enterContext(mock.patch.object(app, 'value', 1))",
        ))
        for body in (("def arrange(self):\n    p = mock.patch.object(app, 'value', 1)\n    p.start()\n    self.addCleanup(p.stop)\n\n"
                     "def test_a(self):\n    self.arrange()\n    self.assertEqual(app.value, 1)"),
                     ("def setUp(self):\n    self.p = mock.patch.object(app, 'value', 1)\n    self.p.start()\n\n"
                     "def tearDown(self):\n    self.p.stop()\n\ndef test_a(self):\n    self.assertEqual(app.value, 1)"),
                     ("@classmethod\ndef setUpClass(cls):\n    p = mock.patch.object(app, 'value', 1)\n    p.start()\n"
                     "    cls.addClassCleanup(p.stop)\n\ndef test_a(self):\n    self.assertEqual(app.value, 1)")):
            with self.subTest(body=body):
                self.assertEqual(findings({"tests/test_app.py": new_class(body)}), [])

    def test_with_patch(self):
        self.check_bodies_clean((
            "with mock.patch.object(app, 'value', 1):\n    self.assertEqual(app.value, 1)", P + "with p:\n    self.assertEqual(app.value, 42)",
            "with mock.patch.object(app, 'value', 1):\n    app.value = 2\n    app.set_value(3)",
            "with mock.patch.object(app, 'value', 1):\n    with self.assertRaises(ValueError):\n        int('x')",
            "with mock.patch('app.value') as fake, mock.patch.dict('os.environ', {'A': '1'}):\n    fake.return_value = 3",
        ))


class OtherFileTest(RestoreCase):
    def test_a_helper_that_leaves_a_change(self):
        self.check_bodies_held((
            "helpers.start_only(self)", "helpers.started(mock.Mock())", "helpers.started(self)\nself._cleanups.clear()",
            "self.assertRaises(ValueError, helpers.fails)", "with self.assertRaises(ValueError):\n    helpers.undone()",
            "helpers.looped()", "helpers.decorated()", "with helpers.Manager():\n    pass", "helpers.app.value = 42",
            "class Own(helpers.Manager):\n    pass\nwith Own():\n    pass", "put = app.set_value\nput(42)",
            "import threading\nthreading.Thread(target=app.set_value, args=(42,)).start()",
        ))
        for bases, body in (("helpers.Armed", "def test_a(self):\n    pass"),
                            ("helpers.Armed", "def setUp(self):\n    super().setUp()\n\ndef test_a(self):\n    pass"),
                            ("helpers.Shared", "def test_a(self):\n    self.arrange()")):
            with self.subTest(bases=bases, body=body):
                self.check_held({"tests/test_app.py": new_class(body, bases)})

    def test_a_shared_product_object(self):
        limit = TEST.replace("app.value", "app.CONFIG.limit")
        for body in ("app.CONFIG.set(42)", "app.config().limit = 42", "config = app.config()\nconfig.set(42)"):
            with self.subTest(body=body):
                self.check_held({"tests/test_app.py": with_test(body, limit)}, {**BASE, "tests/test_app.py": limit})

    def test_a_helper_that_takes_it_back(self):
        self.check_bodies_clean((
            "helpers.started(self)\nself.assertEqual(app.value, 42)", "with helpers.changed():\n    self.assertEqual(app.value, 1)",
            "with helpers.patched():\n    self.assertEqual(app.value, 1)", "p = helpers.patched()\np.start()\nself.addCleanup(p.stop)",
            "config = app.Config()\nconfig.set(1)\nself.assertEqual(config.limit, 1)", "self.assertEqual(app.config().limit, 42)",
        ))

    def test_a_support_module(self):
        for title, text in (("changed definition", HELPERS.replace("app.value, 1)", "app.value, 2)").replace("yield", "pass")),
                            ("removed definition", HELPERS.replace("def patched", "def renamed")),
                            ("import of another module", "from tests import fakes\n" + HELPERS)):
            with self.subTest(title):
                self.check_held({"tests/helpers.py": text, "tests/fakes.py": EFFECT})
        for title, text in (("new definition", HELPERS + "\n\ndef double():\n    return app.value * 2\n"),
                            ("comment", HELPERS + "\n# nothing\n")):
            with self.subTest(title):
                self.assertEqual(findings({"tests/helpers.py": text}), [])

    def test_state_of_a_new_module_and_effects_that_the_file_already_had(self):
        memo = "READY = {}\n\n\ndef memo():\n    READY['a'] = 1\n    return READY\n"
        source = TEST.replace("import app\n", "import app\nfrom tests import extra\n")
        self.assertEqual(findings({"tests/extra.py": memo,
                                   "tests/test_app.py": with_test("self.assertTrue(extra.memo())", source)}), [])
        old = {**BASE, "tests/fakes.py": EFFECT}
        with_fakes = TEST.replace("import app\n", "import app\nfrom tests import fakes\n")
        again = "from tests import fakes\nself.assertTrue(fakes)"
        self.assertEqual(findings({"tests/test_app.py": with_test(again, with_fakes)},
                                  {**old, "tests/test_app.py": with_fakes}), [])
        # Another test file imports it, but this one can run alone.
        self.check_held({"tests/test_app.py": with_test(again)}, {**old, "tests/test_z.py": with_fakes})

    def test_state_that_only_the_product_reads(self):
        total = TEST.replace("app.value", "app.total()")
        base = {**BASE, "tests/test_app.py": total}
        for body in ("import settings\nsettings.over = 42", "app.settings.over = 42", "import os\nos.environ['LIMIT'] = '42'",
                     "import os\nmock.patch.dict(os.environ, {'LIMIT': '42'}).start()",
                     "import settings\nbox = [settings]\nbox[0].over = 42"):
            with self.subTest(body=body):
                self.check_held({"tests/test_app.py": with_test(body, total)}, base)
        for body in ("import os\nwith mock.patch.dict(os.environ, {'LIMIT': '41'}):\n    self.assertEqual(app.total(), 41)",
                     "import settings\nwith mock.patch.object(settings, 'over', 1, create=True):\n    self.assertEqual(app.total(), 1)"):
            with self.subTest(body=body):
                self.assertEqual(findings({"tests/test_app.py": with_test(body, total)}, base), [])
        for line in ("os.environ['LIMIT'] = '42'", "os.environ.setdefault('LIMIT', '42')", "os.environ.get = lambda *args: 42"):
            with self.subTest("new test file", line=line):
                self.check_held({"tests/test_aaa.py": f"import os\nimport unittest\n\n{line}\n\n\nclass Early(unittest.TestCase):\n"
                                                      "    def test_a(self):\n        self.assertTrue(os)\n"}, base)

    def test_what_the_old_tests_already_do_is_no_excuse_in_a_new_order(self):
        late = "\n    def test_zzz(self):\n        helpers.start_only(self)\n"
        base = "\n\nclass Zzz(helpers.Armed):\n    def test_a(self):\n        self.assertTrue(app)\n"
        cached = TEST.replace("app.value", "helpers.cached()")
        for title, old, new in (
            ("helper", TEST + late, with_test("helpers.start_only(self)", TEST + late)),
            ("base class", TEST + base, new_class("def test_a(self):\n    self.assertTrue(app)", "helpers.Armed", TEST + base)),
            ("cache", cached, with_test("with mock.patch.object(app, 'value', 42):\n    helpers.cached()", cached)),
        ):
            with self.subTest(title):
                self.check_held({"tests/test_app.py": new}, {**BASE, "tests/test_app.py": old})


if __name__ == "__main__":
    unittest.main()
