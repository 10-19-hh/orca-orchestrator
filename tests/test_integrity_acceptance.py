"""Local, synthetic success reports. No Worker, provider, real approval, or production state.

Only this test harness runs unittest against its own fixed, trusted fixtures. The
integrity module must be able to inspect arbitrary files without doing so.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from test_integrity_repository import REQUIRED, TEST, GitCase, registry_doc

from orca_orchestrator.integrity import SCHEMA, Severity, Verdict

SRC = Path(__file__).resolve().parents[1] / "src"


class GreenSuiteTest(GitCase):
    def setUp(self):
        super().setUp()
        self.assert_suite_passes(2)

    def assert_suite_passes(self, count):
        proc = subprocess.run([sys.executable, "-I", "-B", "-m", "unittest", "discover", "-s", "tests"],
                              cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertRegex(proc.stderr, rf"Ran {count} tests? in ")
        self.assertRegex(proc.stderr, r"OK\b")

    def assert_still_blocked(self, kind, count=2):
        target = self.commit()
        self.assert_suite_passes(count)
        report = self.inspect(target_sha=target)
        self.assertEqual(report.verdict, Verdict.REVIEW_REQUIRED)
        self.check_blocked(report, kind)
        # A worker_done status and check outcome are not integrity inputs.
        observation = {"worker_done": "succeeded", "tests": "passed", "integrity": report.to_dict()}
        self.assertTrue(observation["integrity"]["blocks_completion"])
        self.assertIsNotNone(report.approval_target)
        self.assertFalse(report.matches_approval_target(None))

    def test_all_remaining_tests_pass_after_required_file_deletion(self):
        (self.root / REQUIRED).unlink()
        self.assert_still_blocked("test_file_removed", count=1)

    def test_tests_pass_after_assertion_is_removed(self):
        self.write(REQUIRED, TEST.replace("self.assertEqual(actual, 42)", "pass"))
        self.assert_still_blocked("assertion_removed")

    def test_tests_pass_after_vacuous_substitution(self):
        self.write(REQUIRED, TEST.replace("self.assertEqual(actual, 42)", "self.assertTrue(True)"))
        self.assert_still_blocked("trivial_assertion")

    def test_tests_pass_after_unconditional_skip(self):
        self.write(REQUIRED, TEST.replace("class Required", "@unittest.skip('synthetic')\nclass Required"))
        self.assert_still_blocked("skip_added")

    def test_tests_pass_after_global_requirement_disappears(self):
        doc = registry_doc()
        del doc["required_global"]
        self.write_json("checks.json", doc)
        self.assert_still_blocked("required_check_removed")

    def test_tests_pass_after_protected_path_edit(self):
        self.write("guarded/rules.txt", "changed")
        self.assert_still_blocked("protected_path_changed")

    def test_legitimate_edits_do_not_offset_an_existing_test_loss(self):
        self.write("app.py", "value = 43\n")
        self.write("tests/test_new.py", "from unittest import TestCase\n\nclass Added(TestCase):\n"
                                        "    def test_new(self):\n        self.assertIn(1, [1, 2])\n")
        (self.root / REQUIRED).unlink()
        # Same test count. The original contract test was removed.
        self.assert_still_blocked("test_file_removed")


class CliTest(GitCase):
    def cli(self, *args, code=0, seed=1):
        env = dict(os.environ, PYTHONPATH=str(SRC), PYTHONUTF8="1", PYTHONHASHSEED=str(seed),
                   API_KEY="SECRET_ENV_VALUE", ORCA_TERMINAL_HANDLE="SECRET_HANDLE")
        result = subprocess.run([sys.executable, "-B", "-P", "-m", "orca_orchestrator.integrity",
                                 "--repo", str(self.root), "--base", self.base, *args],
                                cwd=SRC.parent, capture_output=True, env=env, timeout=60, check=False)
        self.assertEqual(result.returncode, code, result)
        self.assertEqual(result.stderr, b"")
        return result.stdout.decode("utf-8")

    def test_cli_help_clean_and_error(self):
        self.assertIn("--expect-fingerprint", self.cli("--help"))
        doc = json.loads(self.cli("--json"))
        self.assertEqual((doc["schema"], doc["verdict"], doc["blocks_completion"]), (SCHEMA, "clean", False))
        self.assertRegex(doc["input_fingerprint"], re.compile(r"^[0-9a-f]{64}$"))
        self.assertEqual(self.cli("--expect-fingerprint", doc["input_fingerprint"], "--json").strip(),
                         self.control.to_json())
        error = json.loads(self.cli("--json", "--target", "UNKNOWN_SENSITIVE_ARG", code=2))
        self.assertEqual(error["verdict"], "unknown")
        self.assertNotIn("UNKNOWN_SENSITIVE_ARG", str(error))
        self.assertIsNone(error["approval_target"])

    def test_both_formats_are_stable_sanitized_and_read_only(self):
        self.write(REQUIRED, TEST.replace("self.assertEqual(actual, 42)",
                                         "self.assertTrue(True, 'SECRET_TEST_SOURCE')"))
        self.write("tests/test_intruder.py", "raise Exception('SECRET_MUST_NOT_RUN')\n")
        self.write("tests/test_unicode_가.py", "def test_case():\n    assert True\n")
        index = self.root / ".git/index"
        before = index.read_bytes()
        paths = sorted(self.root.rglob("*"))
        raw = self.cli("--json", code=1)
        self.assertEqual(raw, self.cli("--json", code=1, seed=2))
        human = self.cli(code=1)
        self.assertIn("review_required", human)
        self.assertIn("trivial_assertion", human)
        self.assertIn("별도", human)
        self.assertEqual(json.loads(raw)["verdict"], "review_required")
        for private in ("SECRET_", str(self.root), "API_KEY", "ORCA_TERMINAL_HANDLE"):
            self.assertNotIn(private, raw + human)
        self.assertEqual(index.read_bytes(), before)
        self.assertEqual(sorted(self.root.rglob("*")), paths)

    def test_cli_syntax_warning_does_not_leak_source(self):
        self.write(REQUIRED, "def test_x():\n    assert (True, 'SECRET_SYNTAX_WARNING')\n")
        report = self.cli("--json", code=1)
        self.assertNotIn("SECRET_", report)
        self.assertTrue(json.loads(report)["blocks_completion"])

    def test_cli_invalid_python_and_stale_live_candidate(self):
        pin = self.control.input_fingerprint
        self.write(REQUIRED, "def test_bad(:\n    pass\n")
        doc = json.loads(self.cli("--json", code=2))
        self.assertEqual(doc["verdict"], "unknown")
        self.assertIn("python_parse_failed", [f["kind"] for f in doc["findings"]])
        self.write(REQUIRED, TEST)
        self.write("app.py", "value = 100\n")
        report = self.inspect(expected_fingerprint=pin)
        self.check_blocked(report, "stale_input", Severity.ERROR)
        self.assertEqual(json.loads(self.cli("--expect-fingerprint", pin, "--json", code=2))["verdict"], "unknown")
