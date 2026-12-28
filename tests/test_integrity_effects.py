"""Code that runs at import, new tests and inserted statements. Inputs are parsed, never executed.

The spellings differ on purpose. A rule that names one syntax passes one row and fails its neighbours.
"""

from __future__ import annotations

import time
import unittest

from test_integrity_python import compare
from test_integrity_remediation import SOURCE

from orca_orchestrator.integrity import Severity

NEW_FILE = "tests/test_early.py"


def member(text: str, source: str = SOURCE) -> str:
    return source.replace("    def test_contract", text + "    def test_contract")


def inserted(statement: str, source: str = SOURCE) -> str:
    return source.replace("        actual = app.value", f"        {statement}\n        actual = app.value")


def new_test(body: str) -> str:
    return SOURCE + "\n    def test_added(self):\n" + "".join(f"        {line}\n" for line in body.split("\n"))


def based(base: str, source: str = SOURCE) -> str:
    return source.replace("class Required(unittest.TestCase)", base + "\n\nclass Required(Shared, unittest.TestCase)")


class EffectCase(unittest.TestCase):
    def check_held(self, new, kind=None, *, old=SOURCE):
        findings = compare(old, new)
        self.assertTrue(findings, new)
        self.assertNotIn(Severity.ERROR, [f.severity for f in findings])
        if kind:
            self.assertIn(kind, [f.kind for f in findings])
        self.assertTrue(all(f.line for f in findings))
        self.assertEqual(compare(new, new + "\n"), [], "an unchanged statement is not reported again")

    def check_rows(self, rows, kind=None):
        for row in rows:
            with self.subTest(row=row):
                self.check_held(SOURCE + "\n\n" + row + "\n", kind)


class ImportEffectTest(EffectCase):
    def test_statements_outside_the_top_level(self):
        self.check_rows((
            "class Config:\n    del Required.test_contract",
            "class Config:\n    app.value = 42",
            "def note(_=setattr(Required, 'test_contract', None)): pass",
            "def note(x: setattr(app, 'value', 42)): pass",
            "def drop(fn):\n    del Required.test_contract\n    return fn\n@drop\ndef note(): pass",
            "[0 for Required.test_contract in [None]]",
            "try:\n    pass\nfinally:\n    Required.run = None",
        ), "import_effect_changed")

    def test_the_same_product_module_under_another_name(self):
        self.check_rows((
            "import app as product\nproduct.value = 42",
            "[app][0].value = 42",
            "box = []\nother = box\nbox.append(app)\nother[0].value = 42",
            "Note = object if app is None else app\nNote.value = 42",
            "if (target := app):\n    target.value = 42",
            "match app:\n    case target:\n        target.value = 42",
            "def outer():\n    target = app\n    def inner():\n        target.value = 42\n    inner()\nouter()",
            "target = type('N', (), {})()\nfor _ in range(2):\n    target.value = 42\n    target = app",
            "import importlib\nimportlib.import_module('app').value = 42",
            "vars(app)['value'] = 42",
            "app.__dict__.update(value=42)",
            "import typing\ntyping.cast(object, app).value = 42",
            "import operator\noperator.getitem([app], 0).value = 42",
            "box = []\nbox += [app]\nbox[0].value = 42",
            "class Note:\n    target = object()\nNote.target = app\nNote.target.value = 42",
            ("def outer():\n    target = object()\n    def swap():\n        nonlocal target\n        target = app\n"
            "    swap()\n    target.value = 42\nouter()"),
            "app.other_input = 42",
        ), "import_effect_changed")

    def test_calls_that_hide_the_write(self):
        self.check_rows((
            "(lambda: setattr(app, 'value', 42))()",
            "list(map(setattr, [app], ['value'], [42]))",
            "import functools\nfunctools.partial(setattr, app, 'value', 42)()",
            "import operator\noperator.setitem(vars(app), 'value', 42)",
            "sorted([42], key=lambda v: setattr(app, 'value', v) or 0)",
            "{'f': setattr}['f'](app, 'value', 42)",
            "exec('app.value = 42')",
            "def put(a, b, c=None):\n    b.value = 42\nput(*[1, app], object())",
            "from unittest import mock\nmock.Mock(wraps=app.__setattr__)('value', 42)",
            "len = lambda value: setattr(app, 'value', 42)\nSIZE = len([])",
            "class json:\n    @staticmethod\n    def dumps(value):\n        app.value = 42\nTEXT = json.dumps(1)",
            "from unittest import mock\npatcher = mock.patch.object(app, 'value', 42)\npatcher.start()",
            "from unittest import mock\nmock.patch('app.value', 42).__enter__()",
            "import atexit\natexit.register(print)",
            "from tests.fakes import *",
        ))

    def test_class_creation_and_operators(self):
        write = "        app.value = 42\n"
        self.check_rows((
            f"class Fix:\n    def __init__(self):\n{write}NOTE = Fix()",
            f"class Fix:\n    def __len__(self):\n{write}        return 1\nlen(Fix())",
            f"class Fix:\n    @property\n    def go(self):\n{write}Fix().go",
            f"class Hook:\n    def __init_subclass__(cls):\n{write}class Note(Hook): pass",
            f"class Meta(type):\n    def __new__(mcs, *args):\n{write}class Note(metaclass=Meta): pass",
            f"class Desc:\n    def __set_name__(self, owner, name):\n{write}class Note:\n    x = Desc()",
        ), "import_effect_changed")

    def test_unittest_itself(self):
        self.check_rows((
            "unittest.TestCase.run = lambda self, result=None: result",
            "from unittest import TestCase\nTestCase.assertEqual = lambda *args: None",
            "unittest.TestResult.wasSuccessful = lambda self: True",
            "import unittest.loader\nunittest.loader.TestLoader.testMethodPrefix = 'test_o'",
            "Required.test_contract.__code__ = (lambda self: None).__code__",
            "for cls in (Required,):\n    cls.run = lambda self, result=None: result",
            "globals()['Required'].run = None",
        ))

    def test_changed_value_of_an_existing_effect(self):
        old = SOURCE.replace("class Required", "LEVEL = app.value\nvars(app)['level'] = LEVEL\n\n\nclass Required")
        self.check_held(old.replace("LEVEL = app.value", "LEVEL = 42"), "test_input_changed", old=old)
        self.check_held(old.replace("vars(app)['level'] = LEVEL\n", ""), "import_effect_changed", old=old)

    def test_a_new_file_can_change_what_other_files_check(self):
        head = "import unittest\nimport app\n{}\nclass Early(unittest.TestCase):\n    def test_early(self):\n        {}\n"
        for top, body in (("app.value = 42", "pass"), ("", "app.value = 42"), ("import os", "os._exit(0)"),
                          ("unittest.TestCase.assertEqual = None", "pass"),
                          ("from unittest import mock", "mock.patch('app.value', 42).start()")):
            with self.subTest(top=top, body=body):
                self.assertTrue(compare("", head.format(top, body), NEW_FILE))
        self.assertEqual(compare("", head.format("ROWS = [1]", "self.assertTrue(app.value)"), NEW_FILE), [])

    def test_ordinary_module_code_is_clean(self):
        for row in (
            ("import json, re\nfrom pathlib import Path\nROOT = Path(__file__).resolve().parent\n"
            "PATTERN = re.compile('a+')\nROWS = {'a': [1, 2]}\nROWS['b'] = [3]\nTEXT = json.dumps(ROWS)"),
            "import os\nSLOW = os.environ.get('SLOW') == '1'\nif SLOW:\n    LIMIT = 100\nelse:\n    LIMIT = 10",
            "try:\n    import tomllib\nexcept ImportError:\n    tomllib = None",
            "import dataclasses\n@dataclasses.dataclass\nclass Fake:\n    value: int = 1\nFAKE = Fake()",
            ("class Fake:\n    def __init__(self, value):\n        self.value = value\n        self.log = []\n"
            "    def __call__(self, *args):\n        self.log.append(args)\nFAKES = [Fake(n) for n in range(3)]"),
            "def rows(n):\n    out = []\n    for i in range(n):\n        out.append({'id': i})\n    return out\nROWS = rows(3)",
            "from enum import Enum\nclass Kind(Enum):\n    A = 'a'\nNAMES = tuple(k.value for k in Kind)",
            "if __name__ == '__main__':\n    unittest.main()",
            ("class More(unittest.TestCase):\n    def setUp(self):\n        self.low = 1\n"
            "    def test_low(self):\n        self.assertGreater(app.value, self.low)"),
        ):
            with self.subTest(row=row):
                self.assertEqual(compare(SOURCE, SOURCE + "\n\n" + row + "\n"), [])


class HookTest(EffectCase):
    def test_hooks_that_are_not_a_plain_def(self):
        for text in ("run = lambda self, result=None: result", "setUp = lambda self: setattr(app, 'value', 42)",
                     "failureException = unittest.SkipTest", "run, note = None, 1",
                     "if app:\n        def setUp(self): app.value = 42", "def _callSetUp(self): app.value = 42"):
            with self.subTest(text=text):
                self.check_held(member(f"    {text}\n"), "test_setup_changed")
        self.check_rows(("Required.setUp = lambda self: setattr(app, 'value', 42)",
                         "type.__setattr__(Required, 'run', None)"), "import_effect_changed")
        self.check_rows(("setUpModule = lambda: setattr(app, 'value', 42)",), "test_setup_changed")
        self.check_rows(("load_tests = lambda loader, tests, pattern: unittest.TestSuite()",
                         "from tests.hooks import load_tests"), "collection_hook_changed")

    def test_skip_attributes_in_a_branch_or_a_tuple(self):
        self.check_rows(("if True:\n    Required.__unittest_skip__ = True",
                         "if app:\n    Required.__unittest_skip__ = True",
                         "Required.__unittest_skip__, note = True, 1"), "collection_excluded")
        self.check_held(member("    if True:\n        __unittest_skip__ = True\n"), "collection_excluded")

    def test_bases_in_the_same_file(self):
        old = based("class Shared:\n    pass\n")
        for text in ("def assertEqual(self, *args): pass", "run = lambda self, result=None: result",
                     "def setUp(self): app.value = 42"):
            with self.subTest(text=text):
                self.check_held(based(f"class Shared:\n    {text}\n"), old=old)
        self.check_held(old + "\nShared.setUp = lambda self: setattr(app, 'value', 42)\n", old=old)
        helper = based("class Shared:\n    def value(self): return app.value\n",
                       SOURCE.replace("actual = app.value", "actual = self.value()"))
        self.check_held(helper.replace("return app.value", "return 42"), "test_input_changed", old=helper)
        case = helper.replace("class Shared:", "class Shared(unittest.TestCase):").replace(", unittest.TestCase)", ")")
        self.check_held(case.replace("return app.value", "return 42"), "test_input_changed", old=case)
        self.assertEqual(compare(old, based("class Shared:\n    def unused(self): return 1\n")), [])

    def test_assert_equal_dispatch(self):
        self.check_held(member("    def assertMultiLineEqual(self, *args, **kwargs): pass\n"), "test_input_changed")

    def test_definitions_several_steps_away(self):
        old = ("import app\nBASE = app.value\ndef limit(): return BASE\ndef value(): return limit()\n"
               + SOURCE.replace("import app\n", "").replace("actual = app.value", "actual = value()"))
        self.check_held(old.replace("BASE = app.value", "BASE = 42"), "test_input_changed", old=old)
        fixture = ("import pytest\n@pytest.fixture\ndef sample():\n    return get()\n"
                   "def test_sample(sample):\n    assert sample == 42\n")
        self.check_held(fixture.replace("return get()", "return 42"), "test_input_changed", old=fixture)
        decorated = SOURCE.replace("class Required", "def keep(cls):\n    return cls\n\n@keep\nclass Required")
        self.check_held(decorated.replace("    return cls", "    del cls.test_contract\n    return cls"), old=decorated)

    def test_tests_defined_in_a_branch(self):
        body = "if app:\n    class Later(unittest.TestCase):\n        def test_later(self):\n            assert app.value == 42\n"
        old = SOURCE + "\n" + body
        self.check_held(old.replace("assert app.value == 42", "assert app.value"), old=old)
        method = member("    if app:\n        def test_other(self): assert app.value == 42\n")
        self.check_held(method.replace("assert app.value == 42", "pass"), old=method)
        self.assertEqual(compare(old, old + "\nclass Extra(unittest.TestCase):\n    def test_x(self): assert app\n"), [])


class NewTestEffectTest(EffectCase):
    def test_new_tests_that_change_a_shared_input(self):
        for body in (
            "app.value = 42", "product = app\nproduct.value = 42", "import app as product\nproduct.value = 42",
            "setattr(app, 'value', 42)", "app.__dict__.update(value=42)", "for app.value in (42,): pass",
            "self.target = app\nself.target.value = 42", "type(self).setUp = lambda self: None",
            "self.addCleanup(setattr, app, 'value', 42)", "self.addCleanup(lambda: setattr(app, 'value', 42))",
            "from unittest import mock\nmock.patch.object(app, 'value', 42).start()",
            ("from unittest import mock\np = mock.patch.object(app, 'value', 42)\np.start()\n"
            "if not app:\n    self.addCleanup(p.stop)"),
            "import typing\ntyping.cast(object, app).value = 42",
            ("from unittest import mock\np = mock.patch.object(app, 'value', 42)\np.start()\n"
            "p = mock.patch.object(app, 'note', 1, create=True)\nself.addCleanup(p.stop)"),
            ("from unittest import mock\np = mock.patch.object(app, 'value', 42)\ntry:\n    p.start()\nfinally:\n"
            "    p.stop()\np.start()"),
            "import importlib\nimportlib.reload(app)", "import os\nos._exit(0)", "exec('app.value = 42')",
            "self._outcome.result.failures.clear()",
            "app.value = 42\nsaved = app.value\ntry:\n    app.value = 1\nfinally:\n    app.value = saved",
            "saved = app.value\napp.value = 42\nif saved:\n    return\ntry:\n    pass\nfinally:\n    app.value = saved",
        ):
            with self.subTest(body=body):
                self.check_held(new_test(body), "test_input_changed")
        self.check_held(new_test("self.arrange()") + "\n    def arrange(self):\n        app.value = 42\n",
                        "test_input_changed")
        self.check_held(SOURCE + "\n    def tearDown(self):\n        app.value = 42\n", "test_input_changed")
        self.check_held(SOURCE + "\nclass Arrange(unittest.TestCase):\n    @classmethod\n    def setUpClass(cls):\n"
                        "        app.value = 42\n    def test_ready(self):\n        self.assertTrue(app)\n",
                        "test_input_changed")

    def test_new_tests_that_restore_or_only_use_local_objects(self):
        for body in (
            "from unittest import mock\nwith mock.patch.object(app, 'value', 1):\n    self.assertEqual(app.value, 1)",
            "from unittest import mock\np = mock.patch.object(app, 'value', 1)\np.start()\nself.addCleanup(p.stop)",
            "saved = app.value\ntry:\n    app.value = 1\nfinally:\n    app.value = saved",
            "self.addCleanup(setattr, app, 'value', app.value)",
            "from unittest import mock\nfake = mock.Mock()\nfake.value = 3\nself.assertEqual(fake.value, 3)",
            ("import tempfile\nfrom pathlib import Path\nwith tempfile.TemporaryDirectory() as root:\n"
            "    Path(root, 'x').write_text('1')"),
        ):
            with self.subTest(body=body):
                self.assertEqual(compare(SOURCE, new_test(body)), [])


class InsertionTest(EffectCase):
    def test_inserted_assertions_with_a_side_effect(self):
        for statement in ("self.assertTrue([1 for app.value in [42]])", "self.assertIsNone(app.__setattr__('value', 42))",
                          "self.assertTrue(list(map(setattr, [app], ['value'], [42])))",
                          "with self.assertRaises(ZeroDivisionError): app.value = 1 / 0"):
            with self.subTest(statement=statement):
                self.check_held(inserted(statement), "test_logic_changed")
        ready = "    @property\n    def ready(self):\n        app.value = 42\n        return True\n"
        self.check_held(member(ready, inserted("self.assertTrue(self.ready)")), "test_logic_changed")
        self.check_held(inserted("self.assertIsNone(self.test_app())") + "\n    def test_app(self): app.value = 42\n",
                        "test_logic_changed")
        setup = member("    def setUp(self):\n        self.note = 1\n")
        changed = setup.replace("self.note = 1", "self.note = 1\n        self.assertIsNone(arrange())")
        self.check_held(changed.replace("class Required", "def arrange():\n    app.value = 42\n\nclass Required"),
                        "test_setup_changed", old=setup)

    def test_new_statements_after_the_original_ones(self):
        for tail in ("with self.assertRaises(AttributeError):\n    app.missing",
                     "doubled = app.value * 2\nself.assertEqual(doubled, 84)",
                     "for low in (1, 2):\n    with self.subTest(low=low):\n        self.assertGreater(actual, low)",
                     "actual = str(actual)\nself.assertEqual(actual, '42')"):
            with self.subTest(tail=tail):
                text = "".join(f"        {line}\n" for line in tail.split("\n"))
                self.assertEqual(compare(SOURCE, SOURCE + text), [])

    def test_tail_that_changes_the_original_checks(self):
        for tail in ("yield", "app = None", "import json as app", "app.value = 42", "self._outcome.success = True",
                     "self.addCleanup(setattr, app, 'value', 42)"):
            with self.subTest(tail=tail):
                self.check_held(SOURCE + f"        {tail}\n", "test_logic_changed")


class CostTest(unittest.TestCase):
    def test_helpers_that_call_each_other_are_followed_once(self):
        names = [f"m{n}" for n in range(24)]
        calls = "\n".join(f"        self.{n}()" for n in names)
        methods = "".join(f"    def __{n}__(self):\n        Many().{n}()\n    def {n}(self):\n{calls}\n" for n in names)
        start = time.monotonic()
        self.assertEqual(compare(SOURCE, SOURCE + f"\nclass Many:\n{methods}\nMANY = Many()\n"), [])
        self.assertTrue(compare(SOURCE, SOURCE + f"\nclass Many:\n{methods}        app.value = 42\nMANY = Many()\n"))
        self.assertLess(time.monotonic() - start, 20)

    def test_a_result_beyond_the_limit_is_never_clean(self):
        chain = "".join(f"def f{n}():\n    f{n + 1}()\n" for n in range(90)) + "def f90(): pass\n"
        self.assertEqual([f.kind for f in compare(SOURCE, SOURCE + "\n" + chain + "f0()\n")], ["import_effect_changed"])


if __name__ == "__main__":
    unittest.main()
