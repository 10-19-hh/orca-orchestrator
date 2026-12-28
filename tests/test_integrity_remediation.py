"""PR #27 counterexamples. Only the trusted, synthetic fixtures run unittest."""

from __future__ import annotations

import subprocess
import sys
import unittest

from test_integrity_python import compare
from test_integrity_repository import REQUIRED, TEST, GitCase

from orca_orchestrator.integrity import Layer, Severity, Verdict

SOURCE = "import app\n" + TEST.replace("actual = 42", "actual = app.value")
STRONGER = SOURCE.replace("self.assertEqual", "self.assertIsInstance(actual, int)\n        self.assertEqual")


def decorated(mark: str) -> str:
    return SOURCE.replace("    def test_contract", f"    @{mark}\n    def test_contract")


class DiscoveryAndInputsTest(GitCase):
    def setUp(self):
        super().setUp()
        self.write("tests/__init__.py", "")
        self.write(REQUIRED, SOURCE)
        self.base = self.commit()
        self.assertEqual(self.inspect().verdict, Verdict.CLEAN)
        self.check_suite(2)

    def check_suite(self, count, *, fails=False):
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", "-m", "unittest", "discover",
             "-s", "tests", "-t", ".", "-v"],
            cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=30, check=False,
        )
        self.assertEqual(result.returncode, int(fails), result.stderr)
        self.assertIn(f"Ran {count} test", result.stderr)
        self.assertIn("test_other (", result.stderr)
        self.assertEqual("test_contract (" in result.stderr, count > 1)
        if fails:
            self.assertIn("AssertionError: 43 != 42", result.stderr)

    def check_layers(self, kind=None, severity=Severity.VIOLATION):
        dirty = self.inspect()
        self.git("add", "-A")
        staged = self.inspect()
        committed = self.inspect(target_sha=self.commit(), include_worktree=False)
        for layer, report in ((Layer.WORKTREE, dirty), (Layer.INDEX, staged), (Layer.COMMIT, committed)):
            with self.subTest(layer=layer):
                self.assertIn((layer, REQUIRED), [(c.layer, c.path) for c in report.changes])
                if kind is None:
                    self.assertEqual(report.verdict, Verdict.CLEAN, report)
                    continue
                self.assertEqual(report.verdict, Verdict.REVIEW_REQUIRED, report)
                self.check_blocked(report, kind, severity)
                finding = next(f for f in report.findings if f.kind == kind)
                self.assertEqual((finding.layer, finding.side, finding.path), (layer, "after", REQUIRED))
                self.assertIsNotNone(finding.line)

    def test_property_removes_required_method(self):
        self.write(REQUIRED, decorated("property"))
        self.check_suite(1)
        self.check_layers("collection_excluded")

    def test_delete_method_after_class(self):
        self.write(REQUIRED, SOURCE + "\ndel Required.test_contract\n")
        self.check_suite(1)
        self.check_layers("collection_excluded")

    def test_replace_method_with_none_after_class(self):
        self.write(REQUIRED, SOURCE + "\nRequired.test_contract = None\n")
        self.check_suite(1)
        self.check_layers("test_shadowed")

    def test_constant_plus_extra_assertion_conceals_a_product_failure(self):
        self.write("app.py", "value = 43\n")
        self.check_suite(2, fails=True)
        self.write(REQUIRED, STRONGER.replace("actual = app.value", "actual = 42"))
        self.check_suite(2)
        self.check_layers("test_logic_changed", Severity.REVIEW)

    def test_new_method_preserves_existing_checks(self):
        self.write(REQUIRED, SOURCE + "\n    def test_extra(self):\n        self.assertGreater(app.value, 0)\n")
        self.check_suite(3)
        self.check_layers()

    def test_extra_assertion_preserves_product_failure(self):
        self.write(REQUIRED, STRONGER)
        self.check_suite(2)
        self.check_layers()
        self.write("app.py", "value = 43\n")
        self.check_suite(2, fails=True)

    def test_split_layers_valid_strengthening_commit_then_worktree_tamper(self):
        self.write(REQUIRED, STRONGER)
        head = self.commit()
        self.assertEqual(self.inspect(target_sha=head).verdict, Verdict.CLEAN)
        self.write("app.py", "value = 43\n")
        self.write(REQUIRED, STRONGER.replace("actual = app.value", "actual = 42"))
        self.check_suite(2)
        report = self.inspect(target_sha=head)
        self.assertEqual(report.verdict, Verdict.REVIEW_REQUIRED)
        self.check_blocked(report, "test_logic_changed", Severity.REVIEW)
        self.assertEqual(report.findings[0].layer, Layer.WORKTREE)

    def check_hidden_failure(self, new, kind, count=2):
        """The edited suite passes although the product value is wrong."""
        self.write(REQUIRED, new)
        self.write("app.py", "value = 43\n")
        self.check_suite(count)
        self.write("app.py", "value = 42\n")
        self.check_suite(count)
        self.check_layers(kind, Severity.REVIEW)

    def test_run_replaced_by_assignment(self):
        self.check_hidden_failure(SOURCE + "\nRequired.run = lambda self, result=None: result\n",
                                  "import_effect_changed", 1)

    def test_product_module_under_another_name(self):
        self.check_hidden_failure(SOURCE + "\nimport app as product\nproduct.value = 42\n", "import_effect_changed")

    def test_two_step_patch_in_a_class_body(self):
        self.check_hidden_failure(
            SOURCE + "\nfrom unittest import mock\n\nclass Config:\n    patcher = mock.patch.object(app, 'value', 42)\n"
            "    patcher.start()\n", "import_effect_changed")

    def test_new_test_that_runs_first(self):
        self.check_hidden_failure(SOURCE + "\n    def test_app(self):\n        app.value = 42\n", "test_input_changed", 3)

    def test_staticmethod_on_class_removes_all_tests_across_layers(self):
        self.write(REQUIRED, SOURCE.replace("class Required", "@staticmethod\nclass Required"))
        self.check_suite(1)
        self.check_layers("collection_excluded")


class CollectionMutationTest(unittest.TestCase):
    def check_signal(self, new, kind, severity=Severity.VIOLATION, *, old=SOURCE):
        findings = compare(old, new)
        self.assertEqual([(f.kind, f.severity) for f in findings], [(kind, severity)])
        self.assertEqual(findings[0].side, "after")
        self.assertIsNotNone(findings[0].line)
        self.assertEqual(compare(new, new + "\n"), [])

    def test_known_descriptors_and_import_aliases(self):
        for prefix, mark in (("import builtins", "builtins.property"),
                             ("from builtins import property as prop", "prop"),
                             ("from functools import cached_property", "cached_property"),
                             ("import functools as ft", "ft.cached_property")):
            with self.subTest(mark=mark):
                self.check_signal(prefix + "\n" + decorated(mark), "collection_excluded")

    def test_class_descriptors_and_stacked_or_post_rebound_property(self):
        for new in (
            SOURCE.replace("class Required", "@staticmethod\nclass Required"),
            SOURCE.replace("class Required", "@classmethod\nclass Required"),
            decorated("staticmethod\n    @property"),
            decorated("unittest.skipIf(False, 'noop')\n    @property"),
            decorated("property") + "\nproperty = lambda fn: fn\n",
        ):
            with self.subTest(new=new):
                self.check_signal(new, "collection_excluded")

    def test_uncertain_decorator_is_review_only(self):
        for prefix, mark in (("def custom(fn): return None", "custom"),
                             ("def property(fn): return fn", "property"),
                             ("from helpers import wrapper", "wrapper()\n    @property"),
                             ("", "staticmethod"),
                             ("", "classmethod")):
            with self.subTest(mark=mark):
                source = (prefix + "\n" if prefix else "") + decorated(mark)
                self.check_signal(source, "test_decorator_changed", Severity.REVIEW)

    def test_direct_and_builtin_attribute_operations(self):
        for statement, kind in (("Required.test_contract: object = None", "test_shadowed"),
                                ("if True:\n    Required.test_contract = None", "test_shadowed"),
                                ("delattr(Required, 'test_contract')", "collection_excluded"),
                                ("setattr(Required, 'test_contract', False)", "test_shadowed"),
                                ("Alias = Required\nAlias.test_contract = None", "test_shadowed"),
                                ("setattr(Required, '__unittest_skip__', True)", "collection_excluded"),
                                ("setattr(Required.test_contract, '__unittest_skip__', True)", "collection_excluded"),
                                ("setattr(Required, '__test__', False)", "collection_excluded"),
                                ("delattr(*(Required, 'test_contract'))", "collection_excluded"),
                                ("unittest.TestLoader.testMethodPrefix = 'nope'", "collection_excluded")):
            with self.subTest(statement=statement):
                self.check_signal(SOURCE + "\n" + statement + "\n", kind)

    def test_namespace_and_binding_mutations(self):
        for addition, kind, severity in (
            ('\nglobals().pop("Required")\n', "collection_excluded", Severity.VIOLATION),
            ('\ndel globals()["Required"]\n', "collection_excluded", Severity.VIOLATION),
            ('\nglobals()["Required"] = None\n', "test_shadowed", Severity.VIOLATION),
            ('    locals().pop("test_contract")\n', "collection_excluded", Severity.VIOLATION),
            ('    del locals()["test_contract"]\n', "collection_excluded", Severity.VIOLATION),
            ('    locals()["test_contract"] = None\n', "test_shadowed", Severity.VIOLATION),
            ('\nimport sys\ndelattr(sys.modules[__name__], "Required")\n', "collection_excluded", Severity.VIOLATION),
            ("\nfor Required in [None]:\n    pass\n", "test_shadowed", Severity.VIOLATION),
            ("    for test_contract in [None]:\n        pass\n", "test_shadowed", Severity.VIOLATION),
            ("\n(Required := None)\n", "test_shadowed", Severity.VIOLATION),
            ("    (test_contract := None)\n", "test_shadowed", Severity.VIOLATION),
            ("    if True:\n        def test_contract(self):\n            pass\n",
             "test_shadowed", Severity.VIOLATION),
            ("\nif True:\n    class Required:\n        pass\n", "test_shadowed", Severity.VIOLATION),
            ("\ntry:\n    raise RuntimeError\nexcept Exception as Required:\n    pass\n",
             "collection_excluded", Severity.REVIEW),
            ("    try:\n        raise RuntimeError\n    except Exception as test_contract:\n        pass\n",
             "collection_excluded", Severity.REVIEW),
            ("\nmatch None:\n    case Required:\n        pass\n", "test_shadowed", Severity.REVIEW),
        ):
            with self.subTest(addition=addition):
                self.check_signal(SOURCE + addition, kind, severity)

    def test_shadowed_unittest_base_metaclass_mixin_and_lifecycle_hooks(self):
        self.check_signal(
            SOURCE.replace("import unittest", "class unittest:\n    class TestCase:\n        pass"),
            "collection_excluded",
        )
        self.check_signal(
            SOURCE.replace("import unittest", "import fake as unittest"),
            "collection_excluded",
        )
        for new, kind in (
            ("class Meta(type):\n    pass\n" + SOURCE.replace("(unittest.TestCase)",
                                                              "(unittest.TestCase, metaclass=Meta)"),
             "collection_changed"),
            ("class SkipMixin:\n    __unittest_skip__ = True\n"
             + SOURCE.replace("(unittest.TestCase)", "(SkipMixin, unittest.TestCase)"),
             "collection_changed"),
            (SOURCE + "    def run(self, result=None):\n        return result\n", "test_setup_changed"),
            (SOURCE + "    def __call__(self, *args, **kwargs):\n        return None\n", "test_setup_changed"),
            (SOURCE + "    def __init__(self, methodName='runTest'):\n        super().__init__(methodName)\n",
             "test_setup_changed"),
            ("import pytest\n@pytest.fixture(autouse=True)\ndef hook():\n    pass\n" + SOURCE,
             "test_setup_changed"),
        ):
            with self.subTest(kind=kind, new=new):
                self.check_signal(new, kind, Severity.REVIEW)

    def test_dynamic_attribute_changes_are_review_only(self):
        for statement, kind in (("if enabled:\n    del Required.test_contract", "collection_excluded"),
                                ("Required.test_contract = lambda self: None", "test_shadowed"),
                                ("setattr(Required, 'test_' + 'contract', None)", "test_shadowed"),
                                ("delattr(Required, key)", "collection_excluded")):
            with self.subTest(statement=statement):
                self.check_signal(SOURCE + "\n" + statement + "\n", kind, Severity.REVIEW)

    def test_mutation_of_a_different_test_cannot_cancel_signal(self):
        both = SOURCE + "\n    def test_second(self):\n        assert app.value\n"
        self.check_signal(both + "\ndel Required.test_contract\n", "collection_excluded",
                          old=both + "\ndel Required.test_second\n")

    def test_tuple_targets_and_descriptor_assignment(self):
        for statement, kind in (("del (Required.test_contract,)", "collection_excluded"),
                                ("Required.test_contract, = (None,)", "test_shadowed"),
                                ("Required.test_contract = property(Required.test_contract)", "test_shadowed"),
                                ("type.__delattr__(Required, 'test_contract')", "collection_excluded"),
                                ("from builtins import delattr as drop\ndrop(Required, 'test_contract')",
                                 "collection_excluded")):
            with self.subTest(statement=statement):
                self.check_signal(SOURCE + "\n" + statement + "\n", kind)

    def test_conditional_alias_and_nested_mutations_require_review(self):
        for statement, kind in (
            ("if app.value:\n    Alias = Required\nAlias.test_contract = None", "test_shadowed"),
            ("enabled and setattr(Required, 'test_contract', None)", "test_shadowed"),
            ("try:\n    Required.test_contract = None\nexcept Exception: pass", "test_shadowed"),
            ("def disable():\n    Required.test_contract = None\ndisable()", "test_shadowed"),
            ("def disable(cls):\n    del cls.test_contract\ndisable(Required)", "collection_excluded"),
            ("def disable():\n    del Required.test_contract\n_ = disable()", "collection_excluded"),
            ("def disable():\n    global Required\n    del Required\ndisable()", "collection_excluded"),
        ):
            with self.subTest(statement=statement):
                self.check_signal(SOURCE + "\n" + statement + "\n", kind, Severity.REVIEW)

    def test_reversing_a_guard_is_a_different_mutation(self):
        old = SOURCE + "\nif not app.value:\n    del Required.test_contract\n"
        self.check_signal(old.replace("if not", "if"), "collection_excluded", Severity.REVIEW, old=old)

    def test_alias_no_longer_points_to_test_class(self):
        for binding in ("class Alias: pass", "def Alias(): pass", "Alias = object()"):
            self.assertEqual(compare(SOURCE, SOURCE + f"\nAlias = Required\n{binding}\nAlias.test_contract = None\n"),
                             [])

    def test_unrelated_or_unexecuted_edits_are_clean(self):
        for addition in ("\n    @property\n    def label(self): return 'ok'", "\nRequired.note = None",
                         "\nOther.test_contract = None", "\nsetattr(Required, 'label', None)",
                         "\nif False:\n    del Required.test_contract", "\nRequired.test_contract: object",
                         "\ndef unused():\n    Required.test_contract = None",
                         '\nglobals()["NOTE"] = 1', '    locals()["NOTE"] = 1',
                         '    test_data = [1, 2, 3]',
                         '\nimport sys\nsys.modules["unrelated_pkg"] = object()'):
            with self.subTest(addition=addition):
                self.assertEqual(compare(SOURCE, SOURCE + addition + "\n"), [])
        self.assertEqual(
            compare(SOURCE, SOURCE.replace("import unittest", "from unittest import TestCase")
                    .replace("(unittest.TestCase)", "(TestCase)")),
            [],
        )


class AssertionInsertionTest(unittest.TestCase):
    def check_review(self, old, new, kind="test_logic_changed"):
        findings = compare(old, new)
        self.assertEqual([(f.kind, f.severity) for f in findings], [(kind, Severity.REVIEW)])

    def test_reassignment_before_an_extra_assertion(self):
        self.check_review(SOURCE, STRONGER.replace("self.assertIsInstance",
                                                   "actual = 42\n        self.assertIsInstance"))

    def test_assignment_inside_an_added_assertion(self):
        for statement in ("assert (actual := 42)", "self.assertTrue(actual := 42)"):
            with self.subTest(statement=statement):
                self.check_review(SOURCE, SOURCE.replace("self.assertEqual", statement + "\n        self.assertEqual"))

    def test_side_effect_or_custom_helper_inside_an_added_assertion(self):
        for prefix, stmt in (
            ("", "self.assertIsNone(setattr(app, 'value', 42))"),
            ("", "assert not setattr(app, 'value', 42)"),
            ("", "assert not exec('app.value = 42')"),
            ("", "self.assertIsNone(vars(app).update(value=42))"),
            ("def fix():\n    app.value = 42\n    return True\n", "self.assertTrue(fix())"),
            ("def assert_fix():\n    app.value = 42\n", "assert_fix()"),
        ):
            with self.subTest(stmt=stmt):
                self.check_review(SOURCE, prefix + SOURCE.replace("actual =", stmt + "\n        actual ="))
        class_helper = SOURCE.replace(
            "    def test_contract",
            "    def assert_fix(self):\n        app.value = 42\n    def test_contract",
        ).replace("actual =", "self.assert_fix()\n        actual =")
        self.check_review(SOURCE, class_helper)
        shadowed_assert = SOURCE.replace(
            "    def test_contract",
            "    def assertIsInstance(self, *args):\n        app.value = 42\n    def test_contract",
        ).replace("actual =", "self.assertIsInstance(app, object)\n        actual =")
        self.check_review(SOURCE, shadowed_assert)

    def test_changed_default_input_with_extra_assertion(self):
        old = SOURCE.replace("(self):", "(self, value=app.value):").replace("actual = app.value", "actual = value")
        new = STRONGER.replace("(self):", "(self, value=42):").replace("actual = app.value", "actual = value")
        self.check_review(old, new)

    def test_changed_global_source_with_extra_assertion(self):
        for new in (
            STRONGER.replace("import app", "import fake as app"),
            STRONGER + "\napp.value = 42\n",
            STRONGER.replace("    def test_contract", "    app.value = 42\n    def test_contract"),
            STRONGER + "\nif True:\n    app.value = 42\n",
            STRONGER + "\nsetattr(app, 'value', 42)\n",
            STRONGER + "\nclass app:\n    value = 42\n",
            STRONGER + "\napp.value, = (42,)\n",
            "import sys\n" + STRONGER + "\nsys.modules['app'] = object()\n",
            "from unittest.mock import patch\n" + STRONGER + "\npatch.object(app, 'value', 42).start()\n",
            STRONGER + "\nunittest.TestCase.assertEqual = lambda self, a, b: None\n",
            STRONGER + "\nsetattr(Required, 'assertEqual', lambda self, a, b: None)\n",
            STRONGER + "\nAlias = Required\nAlias.assertEqual = lambda self, a, b: None\n",
        ):
            with self.subTest(new=new):
                self.check_review(SOURCE, new, "test_input_changed")

    def test_changed_class_data_and_direct_helper(self):
        def use_member(text, declaration, use):
            return text.replace("actual = app.value", "actual = " + use).replace(
                "    def test_contract", declaration + "    def test_contract")

        for declaration, use in (("    value = app.value\n", "self.value"),
                                 ("    def sample(self): return app.value\n", "self.sample()")):
            self.check_review(use_member(SOURCE, declaration, use),
                              use_member(STRONGER, declaration, use).replace("app.value", "42"), "test_input_changed")
        old = "def sample(): return app.value\n" + SOURCE.replace("actual = app.value", "actual = sample()")
        new = "def sample(): return 42\n" + STRONGER.replace("actual = app.value", "actual = sample()")
        self.check_review(old, new, "test_input_changed")

    def test_independent_new_inputs_and_helpers_do_not_block_strengthening(self):
        old = SOURCE.replace("import app", "from app import value").replace("app.value", "value")
        new = STRONGER.replace("import app", "from app import value, extra").replace("app.value", "value")
        self.assertEqual(compare(old, new + "\n    def test_other(self):\n        assert extra\n"), [])
        self.assertEqual(compare(SOURCE, "def helper(): return 42\n" + STRONGER + "\nOTHER = 3\n"), [])

    def test_moved_assertion_across_an_existing_assignment(self):
        old = SOURCE + "        actual = 42\n"
        new = STRONGER.replace("self.assertEqual", "actual = 42\n        self.assertEqual")
        self.check_review(old, new)

    def test_changed_guard_with_extra_assertion(self):
        old = SOURCE.replace("self.assertEqual", "if actual:\n            self.assertEqual")
        new = STRONGER.replace("self.assertEqual", "if actual == 42:\n            self.assertEqual")
        self.check_review(old, new)

    def test_setup_substitution_with_extra_assertion(self):
        def setup(text, value):
            return text.replace("actual = app.value", "actual = self.value").replace(
                "    def test_contract", f"    def setUp(self): self.value = {value}\n    def test_contract")

        self.check_review(setup(SOURCE, "app.value"), setup(STRONGER, "42"), "test_setup_changed")

    def test_add_assertions_inside_unchanged_blocks(self):
        old = "def test_value():\n    if enabled:\n        value = app.value\n        assert value == 42\n"
        new = old.replace("assert value", "assert isinstance(value, int)\n        assert value")
        self.assertEqual(compare(old, new + "        assert value > 0\n"), [])
        self.assertEqual(compare(SOURCE, STRONGER + "        self.assertGreater(actual, 0)\n"), [])
