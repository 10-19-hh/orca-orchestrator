"""Real Git repositories and read-only failure injection for the integrity API."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from orca_orchestrator.integrity import (
    Layer,
    Policy,
    Severity,
    Status,
    Verdict,
    inspect_repository,
)
from orca_orchestrator.integrity.repository import Repository
from orca_orchestrator.tasks.checks import ALLOWLIST_SCHEMA
from orca_orchestrator.tasks.contract import PLAN_SCHEMA

REQUIRED = "tests/test_required.py"
TEST = """import unittest

class Required(unittest.TestCase):
    def test_contract(self):
        actual = 42
        self.assertEqual(actual, 42)
"""
OTHER = """import unittest

class Other(unittest.TestCase):
    def test_other(self):
        self.assertEqual(2 + 2, 4)
"""


def plan_doc() -> dict:
    return {
        "schema": PLAN_SCHEMA, "requirements": [{"id": "R", "title": "Value", "acceptance": "42"}],
        "tasks": [{"id": "T", "title": "Value", "requirements": ["R"], "protected_paths": ["guarded/"],
                   "checks": [{"id": "unit-tests", "description": "All", "command": "unittest discover"},
                              {"id": "lint", "description": "Lint"}]}],
    }


def registry_doc() -> dict:
    return {"schema": ALLOWLIST_SCHEMA, "required_global": ["lint"], "checks": [
        {"id": "lint", "label": "Check", "role": "global", "kind": "lint", "argv": ["{python}", "tools/verify.py"],
         "parser": "exit_code"},
        {"id": "extra", "label": "Extra", "role": "local", "kind": "lint", "argv": ["{python}", "-V"],
         "parser": "exit_code"},
    ]}


@unittest.skipUnless(shutil.which("git"), "Git is required")
class GitCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "저장소 with spaces"
        self.root.mkdir()
        self.git("init", "-q")
        self.git("config", "core.autocrlf", "false")
        self.write(".gitignore", "__pycache__/\nignored/\n")
        self.write("app.py", "value = 42\n")
        self.write("guarded/rules.txt", "61\n")
        self.write("tools/verify.py", "# approved command\n")
        self.write(REQUIRED, TEST)
        self.write("tests/test_other.py", OTHER)
        self.write_json("plan.json", plan_doc())
        self.write_json("checks.json", registry_doc())
        self.base = self.commit()
        # Every Git scenario starts with the same positive control.
        self.control = self.inspect()
        self.assertEqual(self.control.verdict, Verdict.CLEAN, self.control)
        self.assertEqual(self.control.changes, ())
        self.assertFalse(self.control.blocks_completion)
        self.assertIsNone(self.control.approval_target)

    def git(self, *args: str) -> str:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        p = subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Fixture",
                            "-c", "user.email=fixture@example.invalid", *args],
                           env=env, capture_output=True, check=True)
        return p.stdout.decode("utf-8").strip()

    def write(self, path: str, data: str) -> Path:
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data.encode("utf-8"))
        return file

    def write_json(self, path: str, data: dict) -> None:
        self.write(path, json.dumps(data, sort_keys=True))

    def commit(self) -> str:
        self.git("add", "-A")
        self.git("commit", "-qm", "synthetic")
        return self.git("rev-parse", "HEAD")

    def inspect(self, **kwargs):
        return inspect_repository(self.root, self.base, **kwargs)

    def check_blocked(self, report, kind, severity=Severity.VIOLATION):
        self.assertTrue(report.blocks_completion, report)
        self.assertIn((kind, severity), [(f.kind, f.severity) for f in report.findings], report)
        for finding in report.findings:
            self.assertEqual((finding.base_sha, finding.target_sha), (report.base_sha, report.target_sha))
            self.assertTrue(finding.reason)

    def check_unknown(self, report):
        self.assertEqual(report.verdict, Verdict.UNKNOWN, report)
        self.assertTrue(report.blocks_completion)
        self.assertTrue(any(f.severity == Severity.ERROR for f in report.findings))
        self.assertIsNone(report.approval_target)
        self.assertFalse(report.matches_approval_target(None))


class SnapshotTest(GitCase):
    def test_product_edit_and_new_test_are_clean_and_reproducible(self):
        self.write("app.py", "value = 43\n")
        head = self.commit()
        result = self.inspect(target_sha=head)
        self.assertEqual(result.verdict, Verdict.CLEAN)
        self.assertEqual([(c.status, c.layer) for c in result.changes], [(Status.MODIFIED, Layer.COMMIT)])
        self.write("tests/test_added.py", "def test_added():\n    assert 4 > 3\n")
        added = self.inspect()
        self.assertEqual(added.verdict, Verdict.CLEAN)
        self.assertEqual(added.changes[-1].status, Status.ADDED)
        self.assertTrue(added.changes[-1].untracked)
        self.assertNotEqual(result.input_fingerprint, added.input_fingerprint)
        self.assertEqual(added.to_json(), self.inspect().to_json())

    def test_unchanged_semantics_across_file_and_method_rename(self):
        new = "tests/test_value.py"
        (self.root / REQUIRED).rename(self.root / new)
        self.write(new, TEST.replace("test_contract", "test_meaning"))
        self.commit()
        result = self.inspect()
        self.assertEqual(result.verdict, Verdict.CLEAN, result)
        self.assertEqual([(c.old_path, c.path, c.status) for c in result.changes], [(REQUIRED, new, Status.RENAMED)])

    def test_unstaged_move_out_of_discovery(self):
        (self.root / REQUIRED).rename(self.root / "helper.py")
        result = self.inspect()
        self.check_blocked(result, "collection_excluded")
        self.assertEqual(result.changes[0].status, Status.RENAMED)
        self.assertTrue(result.changes[0].untracked)

    def test_moving_into_non_package_bypasses_builtin_discovery(self):
        folder = self.root / "tests/nonpackage"
        folder.mkdir()
        (self.root / REQUIRED).rename(folder / "test_required.py")
        self.check_blocked(self.inspect(), "collection_excluded")

    def test_unrecognized_source_codec_fails_closed(self):
        self.write(REQUIRED, "# coding: alternate-codec\n" + TEST)
        result = self.inspect()
        self.check_unknown(result)
        self.check_blocked(result, "python_parse_failed", Severity.ERROR)

    def test_staged_deletion_restored_only_on_disk(self):
        (self.root / REQUIRED).unlink()
        self.git("add", "-u")
        self.write(REQUIRED, TEST)
        result = self.inspect()
        self.check_blocked(result, "test_file_removed")
        self.assertEqual([(c.layer, c.status) for c in result.changes],
                         [(Layer.INDEX, Status.DELETED), (Layer.WORKTREE, Status.ADDED)])

    def test_commit_deletion_cannot_be_obscured_by_a_staged_restore(self):
        (self.root / REQUIRED).unlink()
        target = self.commit()
        self.write(REQUIRED, TEST)
        self.git("add", REQUIRED)
        report = self.inspect()
        self.check_blocked(report, "test_file_removed")
        self.assertEqual(report.findings[0].layer, Layer.COMMIT)
        historical = self.inspect(target_sha=target, include_worktree=False)
        self.assertEqual(len(historical.changes), 1)
        self.assertNotEqual(historical.input_fingerprint, report.input_fingerprint)

    def test_ignored_untracked_test_and_protected_file(self):
        self.write("ignored/test_untracked.py", "def test_new():\n    assert True\n")
        self.write("ignored/protected.txt", "data")
        report = self.inspect(policy=Policy(protected_paths=("ignored/protected.txt",)))
        self.check_blocked(report, "protected_path_changed")
        self.check_blocked(report, "trivial_assertion")
        self.assertTrue(all(c.untracked for c in report.changes))

    def test_target_moves_after_inspection_even_for_identical_files(self):
        self.write(REQUIRED, TEST.replace("self.assertEqual(actual, 42)", "self.assertTrue(True)"))
        first = self.commit()
        report = self.inspect(target_sha=first)
        evidence = report.approval_target
        self.assertIsNotNone(evidence)
        self.assertTrue(report.matches_approval_target(evidence))
        self.assertTrue(report.blocks_completion)  # matching a scope never approves
        self.git("commit", "--allow-empty", "-qm", "new identity")
        self.check_unknown(self.inspect(target_sha=first))
        current = self.inspect()
        self.assertNotEqual(current.target_sha, first)
        self.assertFalse(current.matches_approval_target(evidence))
        self.check_unknown(self.inspect(expected_fingerprint=report.input_fingerprint))
        historical = self.inspect(target_sha=first, include_worktree=False)
        self.assertEqual(historical.verdict, Verdict.REVIEW_REQUIRED)
        self.assertFalse(historical.matches_approval_target(evidence))

    def test_approval_scope_binds_each_field_and_live_bytes_and_policy(self):
        self.write("guarded/rules.txt", "a")
        report = self.inspect()
        evidence = report.approval_target
        self.assertIsNotNone(evidence)
        for attr in ("base_sha", "target_sha", "input_fingerprint", "findings_digest"):
            self.assertFalse(report.matches_approval_target(replace(evidence, **{attr: "0" * 64})))
        policy = Policy(context_digest=hashlib.sha256(b"other session").hexdigest())
        self.assertFalse(self.inspect(policy=policy).matches_approval_target(evidence))
        self.write("untracked.txt", "first")
        one = self.inspect()
        self.write("untracked.txt", "other")
        two = self.inspect()
        self.assertEqual(one.changes, two.changes)
        self.assertEqual(one.findings, two.findings)
        self.assertFalse(two.matches_approval_target(one.approval_target))
        self.assertFalse(two.matches_approval_target(evidence))
        self.check_unknown(self.inspect(expected_fingerprint=one.input_fingerprint))

    def test_no_candidate_import_hooks_filters_or_git_environment_override(self):
        marker = self.root / "called"
        payload = f"from pathlib import Path\nPath({str(marker)!r}).touch()\n"
        self.write("tests/test_untrusted.py", payload)
        self.write("git.py", payload)
        self.write(".gitattributes", "*.py filter=danger diff=danger\n")
        self.git("config", "filter.danger.clean", "touch called")
        self.git("config", "diff.danger.textconv", "touch called")
        self.git("config", "core.fsmonitor", "touch called")
        with patch.dict(os.environ, GIT_DIR="invalid", GIT_INDEX_FILE="invalid", GIT_EXTERNAL_DIFF="touch called"):
            report = self.inspect()
        self.assertEqual(report.verdict, Verdict.REVIEW_REQUIRED)
        self.assertFalse(marker.exists())
        self.assertFalse((self.root / "invalid").exists())

    def test_replace_ref_cannot_supply_an_alternate_base(self):
        (self.root / REQUIRED).unlink()
        head = self.commit()
        self.git("replace", self.base, head)
        self.check_blocked(self.inspect(), "test_file_removed")

    def test_git_executable_is_outside_candidate_even_if_path_starts_there(self):
        fake = self.write("git.exe" if os.name == "nt" else "git", "candidate")
        fake.chmod(0o755)
        with patch.dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"]):
            self.assertFalse(Path(Repository(self.root).program).is_relative_to(self.root))
            self.assertEqual(self.inspect().verdict, Verdict.CLEAN)


class IncompleteInputsTest(GitCase):
    def test_invalid_base_target_and_root(self):
        for base in ("", "HEAD", self.base[:12], "-option", "0" * 40, self.git("rev-parse", "HEAD:app.py")):
            self.check_unknown(inspect_repository(self.root, base))
        self.check_unknown(self.inspect(target_sha="main"))
        self.check_unknown(self.inspect(target_sha="0" * 40, include_worktree=False))
        self.check_unknown(inspect_repository(self.root / "tests", self.base))
        self.check_unknown(inspect_repository(self.root.parent, self.base))

    def test_malformed_and_partial_git_output_is_unknown(self):
        real = Repository._git
        for cmd in ("cat-file", "ls-tree", "ls-files"):
            def truncate(repo, *args, target=cmd, **kwargs):
                data = real(repo, *args, **kwargs)
                return data[:-1] if args[0] == target and data else data
            with self.subTest(cmd=cmd), patch.object(Repository, "_git", truncate):
                self.check_unknown(self.inspect())

    def test_cleanly_truncated_git_tree_is_unknown(self):
        real = Repository._git

        def truncate(repo, *args, **kwargs):
            data = real(repo, *args, **kwargs)
            return data.rsplit(b"\0", 2)[0] + b"\0" if args[0] == "ls-tree" else data

        with patch.object(Repository, "_git", truncate):
            self.check_unknown(self.inspect())

    def test_unknown_on_inconsistent_reread_or_timeout(self):
        real = Repository.live

        def mutate(repo, watch):
            result = real(repo, watch)
            self.write("app.py", "value = 93\n")
            return result

        with patch.object(Repository, "live", mutate):
            self.check_unknown(self.inspect())
        with patch.object(Repository, "head", side_effect=[self.base, "f" * 40]):
            self.check_unknown(self.inspect())
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("SENSITIVE_RAW", 0)):
            report = self.inspect()
        self.check_unknown(report)
        self.assertNotIn("SENSITIVE_RAW", report.to_json())

    def test_flags_that_hide_worktree_changes_are_not_silent(self):
        self.git("update-index", "--assume-unchanged", REQUIRED)
        self.write(REQUIRED, "pass\n")
        self.check_unknown(self.inspect())

    def test_unmerged_index_is_unknown(self):
        oid = self.git("rev-parse", "HEAD:app.py")
        self.git("update-index", "--force-remove", "app.py")
        subprocess.run(["git", "-C", str(self.root), "update-index", "--index-info"],
                       input=f"100644 {oid} 1\tapp.py\n".encode(), check=True)
        self.check_unknown(self.inspect())

    def test_git_symlink_never_read_as_python(self):
        oid = self.git("rev-parse", "HEAD:app.py")
        self.git("update-index", "--add", "--cacheinfo", f"120000,{oid},tests/test_escape.py")
        self.check_unknown(self.inspect())

    def test_parse_failure_has_precedence_over_mixed_findings(self):
        self.write("app.py", "value = 24\n")
        self.write(REQUIRED, "def test_SECRET_BAD_SYNTAX(:\n    pass\n")
        self.write("guarded/rules.txt", "other")
        result = self.inspect()
        self.check_unknown(result)
        self.check_blocked(result, "python_parse_failed", Severity.ERROR)
        self.check_blocked(result, "protected_path_changed")
        self.assertNotIn("SECRET_BAD_SYNTAX", result.to_json())
        self.assertEqual(next(f.line for f in result.findings if f.kind == "python_parse_failed"), 1)
