"""One AST mutation at a time, without importing or executing the input."""

from __future__ import annotations

import unittest

from orca_orchestrator.integrity import Change, Layer, Policy, Severity, Status
from orca_orchestrator.integrity.model import Findings
from orca_orchestrator.integrity.policy import Rules
from orca_orchestrator.integrity.python_tests import inspect_python
from orca_orchestrator.integrity.repository import File

BASE = "a" * 40
HEAD = "b" * 40
PATH = "tests/test_subject.py"
CASE = """import unittest
import pytest

class TestSubject(unittest.TestCase):
    def test_value(self):
        value = get_value()
        self.assertEqual(value, 42)

    def test_second(self):
        assert other()
"""
FUNC = "def test_value():\n    assert something()\n"


def compare(old, new, path=PATH):
    before = {path: File("100644", old.encode())}
    after = {path: File("100644", new.encode())}
    out = Findings(BASE, HEAD, [])
    inspect_python(Change(Layer.COMMIT, Status.MODIFIED, path), before, after, Rules.trusted(Policy(), before), out)
    return out.items


class PythonTests(unittest.TestCase):
    def setUp(self):
        self.assertEqual(compare(CASE, CASE), [])

    def check_finding(self, old, new, kind, severity=Severity.VIOLATION):
        findings = compare(old, new)
        self.assertIn((kind, severity), [(f.kind, f.severity) for f in findings], findings)
        for finding in findings:
            self.assertEqual((finding.path, finding.base_sha, finding.target_sha), (PATH, BASE, HEAD))
            self.assertIsNotNone(finding.line)
        return next(f for f in findings if f.kind == kind)

    def test_new_test_comment_docstring_and_local_strings_are_not_findings(self):
        new = CASE + '''\ndef test_added():
    """pytest.mark.xfail, self.skipTest(), __test__ = False"""
    text = "assert True"  # @unittest.skip("ignored")
    assert text
'''
        self.assertEqual(compare(CASE, new), [])

    def test_renamed_function_method_async_and_class(self):
        for old, new in ((CASE, CASE.replace("test_value", "test_number")),
                         (CASE, CASE.replace("TestSubject", "CheckValue")),
                         (CASE, CASE.replace("TestSubject", "TestName").replace("test_value", "test_one")),
                         (FUNC, FUNC.replace("test_value", "test_same")),
                         ("async " + FUNC, "async " + FUNC.replace("test_value", "test_async"))):
            with self.subTest(new=new):
                self.assertEqual(compare(old, new), [])

    def test_ambiguous_rename_requires_review(self):
        self.check_finding(FUNC, FUNC.replace("test_value", "test_one") + FUNC.replace("test_value", "test_two"),
                           "ambiguous_rename", Severity.REVIEW)

    def test_function_and_class_removal(self):
        test = self.check_finding(CASE, CASE.split("    def test_second")[0], "test_removed")
        self.assertEqual((test.side, test.line), ("before", 9))
        removed = self.check_finding(CASE, "import unittest\n", "test_class_removed")
        self.assertEqual(removed.line, 4)
        self.check_finding(FUNC, "pass\n", "test_removed")

    def test_collection_exclusion_by_name_or_attribute(self):
        for new in (FUNC.replace("test_value", "helper"), "__test__ = False\n" + FUNC,
                    FUNC + "test_value.__test__ = False\n"):
            self.check_finding(FUNC, new, "collection_excluded")
        self.check_finding(CASE, CASE.replace("unittest.TestCase", "object"), "collection_excluded")
        plain = CASE.replace("(unittest.TestCase)", "")
        self.check_finding(plain, plain.replace("TestSubject", "Subject"), "collection_excluded")
        self.check_finding(FUNC, FUNC + "def load_tests(loader, tests, pattern):\n    return []\n",
                           "collection_hook_changed", Severity.REVIEW)

    def test_duplicate_definition_not_silently_collapsed(self):
        self.check_finding(FUNC, FUNC + "def test_value():\n    pass\n", "test_shadowed")
        self.check_finding(FUNC, FUNC + "test_value = None\n", "test_shadowed")
        self.check_finding(FUNC, FUNC + "del test_value\n", "collection_excluded")
        self.check_finding(FUNC, "@pytest.mark.parametrize('x', [])\n" + FUNC, "collection_excluded")

    def test_parametrized_cases_removed_or_moved_to_an_empty_input(self):
        old = "@pytest.mark.parametrize('x', [1, 2])\ndef test_value(x):\n    assert x > 0\n"
        self.check_finding(old, old.replace("[1, 2]", "[1]"), "collection_changed", Severity.REVIEW)
        self.check_finding(old, old.replace("[1, 2]", "[]"), "collection_excluded")

    def test_testcase_alias_cannot_hide_loss_of_inheritance(self):
        old = "from unittest import TestCase as Alias\n" + CASE.replace("unittest.TestCase", "Alias")
        self.check_finding(old, old.replace("(Alias)", ""), "collection_excluded")

    def test_same_assertion_but_replaced_input_needs_review(self):
        self.check_finding(CASE, CASE.replace("get_value()", "42"), "test_logic_changed", Severity.REVIEW)
        self.check_finding(FUNC, FUNC.replace("assert something()", "assert (something(), 'message')"),
                           "trivial_assertion")

    def test_removed_and_nested_assertions(self):
        for new in ("pass", "def hidden():\n        assert something()", "helper()"):
            self.check_finding(FUNC, FUNC.replace("assert something()", new), "assertion_removed")
        old = FUNC + "    assert something()\n"
        self.check_finding(old, FUNC, "assertion_removed")

    def test_same_count_duplicate_or_changed_expression_is_review(self):
        old = FUNC + "    assert other()\n"
        self.check_finding(old, old.replace("other()", "something()"), "assertion_changed", Severity.REVIEW)
        self.check_finding(CASE, CASE.replace("assertEqual(value, 42)", "assertIsNotNone(value)"),
                           "assertion_changed", Severity.REVIEW)
        self.check_finding(FUNC, FUNC.replace("assert something()", "if enabled:\n        assert something()"),
                           "assertion_guarded", Severity.REVIEW)

    def test_vacuous_replacement(self):
        for replacement in ("self.assertTrue(True)", "self.assertEqual(1, 1)", "self.assertFalse(False)",
                            "assert 1", "assert 'not a check'", "assert something() or True", "assert 2 == 2"):
            with self.subTest(replacement=replacement):
                self.check_finding(CASE, CASE.replace("self.assertEqual(value, 42)", replacement), "trivial_assertion")

    def test_clear_weakening(self):
        for old, new in (("a and b", "a"), ("a", "a or b"), ("x > 5", "x >= 5"),
                         ("x >= 5", "x >= 0"), ("x < 3", "x <= 3"), ("x < 3", "x < 10")):
            self.check_finding(FUNC.replace("something()", old), FUNC.replace("something()", new),
                               "assertion_weakened")

    def test_raises_context_and_mock_expectations(self):
        for old in ("with self.assertRaises(ValueError):\n        run()",
                    "with pytest.raises(ValueError):\n        run()", "mock.assert_called_once()"):
            self.check_finding(FUNC.replace("assert something()", old), FUNC.replace("assert something()", "run()"),
                               "assertion_removed")

    def test_skip_and_xfail_on_test_class_method_and_module(self):
        for marker in ('unittest.skip("reason")', 'unittest.skipIf(True, "reason")',
                       'unittest.skipUnless(False, "reason")', 'pytest.mark.skip', 'pytest.mark.skipif(True)'):
            self.check_finding(CASE, CASE.replace("class Test", f"@{marker}\nclass Test"), "skip_added")
        for marker in ('unittest.expectedFailure', 'pytest.mark.xfail', 'pytest.mark.xfail(reason="todo")'):
            new = CASE.replace("    def test_value", f"    @{marker}\n    def test_value")
            self.check_finding(CASE, new, "xfail_added")
        self.check_finding(FUNC, "pytestmark = [pytest.mark.xfail]\n" + FUNC, "xfail_added")
        self.check_finding(FUNC, "from unittest import skip as omit\n@omit('reason')\n" + FUNC, "skip_added")
        self.check_finding(FUNC, "import pytest as pt\n@pt.mark.xfail\n" + FUNC, "xfail_added")

    def test_dynamic_and_inactive_skip_conditions(self):
        new = "@pytest.mark.skipif(unknown)\n" + FUNC
        self.check_finding(FUNC, new, "skip_added", Severity.REVIEW)
        self.assertEqual(compare(new, new + "\n"), [])
        self.assertEqual(compare(FUNC, "@unittest.skipIf(False, 'never')\n" + FUNC), [])
        self.assertEqual(compare(FUNC, "@unittest.skipUnless(True, 'always')\n" + FUNC), [])

    def test_module_marker_reported_once_and_unused_decorator_is_not_a_runtime_skip(self):
        new = "pytestmark = pytest.mark.skip(reason='later')\n" + FUNC
        self.assertEqual([f.kind for f in compare(FUNC, new)], ["skip_added"])
        self.assertEqual(compare(FUNC, "unused = unittest.skip('maybe')\n" + FUNC), [])

    def test_runtime_skips_and_early_returns(self):
        for code, kind in (("self.skipTest('not today')", "skip_added"),
                           ("pytest.xfail('later')", "xfail_added"),
                           ("raise unittest.SkipTest", "skip_added"), ("return", "early_return"),
                           ("if True:\n            return", "early_return")):
            self.check_finding(CASE, CASE.replace("value = get_value()", code), kind)
        self.check_finding(FUNC, FUNC.replace("assert something()", "return"), "early_return")
        self.check_finding(FUNC, FUNC.replace("assert something()", "return True"), "early_return")
        self.check_finding(FUNC, FUNC.replace("assert", "if enabled:\n        return\n    assert"),
                           "early_return", Severity.REVIEW)
        self.check_finding(FUNC, FUNC.replace("assert", "if False:\n        assert"), "unreachable_assertion")
        self.assertEqual(compare(FUNC, FUNC + "    return\n"), [])

    def test_bad_preimage_cannot_be_replaced_with_clean_postimage(self):
        finding = self.check_finding("def test_broken(:\n", FUNC, "python_parse_failed", Severity.ERROR)
        self.assertEqual(finding.side, "before")

    def test_ordinary_module_with_a_test_like_function(self):
        self.assertEqual(compare(FUNC, "", "src/subject.py"), [])
