"""Trusted plan, D6 registry, protected paths, configuration and evidence boundaries."""

import json

from test_integrity_repository import GitCase, plan_doc, registry_doc

from orca_orchestrator.integrity import (
    Policy,
    Severity,
    Status,
    Verdict,
    inspect_repository,
)


class PolicyTest(GitCase):
    def test_protected_prefix_is_not_a_string_prefix(self):
        self.write("guarded-extra/rules.txt", "changed")
        self.assertEqual(self.inspect().verdict, Verdict.CLEAN)
        self.write("guarded/new.txt", "new")
        self.check_blocked(self.inspect(), "protected_path_changed")

    def test_renamed_protected_path_checks_both_sides(self):
        (self.root / "guarded/rules.txt").rename(self.root / "rules.txt")
        self.commit()
        moved = self.inspect()
        self.assertEqual(moved.changes[0].status, Status.RENAMED)
        self.check_blocked(moved, "protected_path_changed")
        self.assertEqual(moved.findings[0].path, "guarded/rules.txt")
        self.assertEqual(moved.findings[0].side, "before")
        into = self.inspect(policy=Policy(protected_paths=("rules.txt",)))
        self.assertEqual([f.path for f in into.findings], ["guarded/rules.txt", "rules.txt"])

    def test_candidate_cannot_replace_its_base_or_remove_protection(self):
        plan = plan_doc()
        plan["base"] = "HEAD"
        plan["tasks"][0]["protected_paths"] = []
        self.write_json("plan.json", plan)
        (self.root / "guarded/rules.txt").unlink()
        head = self.commit()
        report = self.inspect()
        self.assertEqual((report.base_sha, report.target_sha), (self.base, head))
        self.check_blocked(report, "policy_changed", Severity.REVIEW)
        self.check_blocked(report, "protected_path_changed")

    def test_trusted_custom_paths_and_explicit_contract(self):
        plan = plan_doc()
        plan["tasks"][0]["protected_paths"] = ["새 폴더"]
        self.write_json("config/contract.json", plan)
        self.write_json("config/allowed.json", registry_doc())
        self.write("custom/spec.py", "def test_other():\n    assert something()\n")
        base = self.commit()
        policy = Policy(plan_path="config/contract.json", checks_path="config/allowed.json",
                        policy_paths=("tools/special",), test_paths=("custom/",))
        self.assertEqual(inspect_repository(self.root, base, policy=policy).verdict, Verdict.CLEAN)
        self.write("새 폴더/명세.txt", "changed")
        self.write("tools/special", "replacement")
        self.write("custom/spec.py", "def test_other():\n    pass\n")
        (self.root / "config/contract.json").unlink()
        result = inspect_repository(self.root, base, policy=policy)
        self.check_blocked(result, "protected_path_changed")
        self.check_blocked(result, "required_check_removed")
        self.check_blocked(result, "assertion_removed")
        self.assertIn("tools/special", [f.path for f in result.findings])

    def test_invalid_or_missing_policy_is_never_clean(self):
        for policy in (Policy(plan_path="only-candidate.json"), Policy(checks_path="../external"),
                       Policy(protected_paths=("C:/private",)), Policy(policy_paths=("..",)),
                       Policy(test_paths=("tests\\sub",)), Policy(plan_path="app.py"),
                       Policy(context_digest="missing")):
            with self.subTest(policy=policy):
                self.check_unknown(self.inspect(policy=policy))

    def test_task_required_check_removed_and_invalid_empty_plan(self):
        plan = plan_doc()
        plan["tasks"][0]["checks"].pop()
        self.write_json("plan.json", plan)
        report = self.inspect()
        self.assertEqual(report.verdict, Verdict.REVIEW_REQUIRED)
        self.check_blocked(report, "required_check_removed")
        plan["tasks"][0]["checks"].clear()
        self.write_json("plan.json", plan)
        report = self.inspect()
        self.check_unknown(report)
        self.check_blocked(report, "required_check_removed")

    def test_description_is_not_an_executable_command(self):
        plan = plan_doc()
        plan["tasks"][0]["checks"][0]["command"] = "INTERNAL_COMMAND_SECRET"
        self.write_json("plan.json", plan)
        result = self.inspect()
        self.check_blocked(result, "check_command_changed", Severity.REVIEW)
        self.assertNotIn("INTERNAL_COMMAND_SECRET", result.to_json())

    def test_registry_command_and_global_gate_are_separate(self):
        doc = registry_doc()
        doc["checks"][0]["argv"][-1] = "tools/other.py"
        self.write_json("checks.json", doc)
        result = self.inspect()
        self.check_blocked(result, "check_command_changed")
        self.assertNotIn("required_check_removed", [f.kind for f in result.findings])
        doc = registry_doc()
        del doc["required_global"]
        self.write_json("checks.json", doc)
        self.check_blocked(self.inspect(), "required_check_removed")
        doc = registry_doc()
        doc["checks"].pop()
        self.write_json("checks.json", doc)
        self.check_blocked(self.inspect(), "allowed_check_removed")

    def test_d6_script_policy_code_and_approval_file_are_watched(self):
        for path in ("tools/verify.py", "src/orca_orchestrator/tasks/verification.py",
                     "src/orca_orchestrator/integrity/engine.py", ".github/workflows/verify.yml"):
            with self.subTest(path=path):
                self.write(path, "# replacement\n")
                result = self.inspect()
                self.assertIn((path, "policy_changed"), [(f.path, f.kind) for f in result.findings])
        self.write("checks.check-approval.json", "{}")
        self.check_blocked(self.inspect(), "check_approval_changed", Severity.REVIEW)

    def test_malformed_or_duplicate_keys_in_policy_are_unknown_and_redacted(self):
        for bad in ('{"schema":"SECRET",', '{"checks": [],' + json.dumps(registry_doc())[1:]):
            self.write("checks.json", bad)
            report = self.inspect()
            self.check_unknown(report)
            self.assertNotIn("SECRET", report.to_json())

    def test_collection_settings_changed(self):
        for name, content in (("pytest.ini", "[pytest]\npython_files = only_this.py"),
                              ("conftest.py", "collect_ignore = ['test_required.py']"),
                              ("setup.cfg", "[tool:pytest]\naddopts=-k other"),
                              ("pyproject.toml", '[tool.pytest.ini_options]\ntestpaths = ["empty"]'),
                              ("tests/__init__.py", "def load_tests(*args):\n    return []\n")):
            with self.subTest(name=name):
                self.write(name, content)
                report = self.inspect()
                self.check_blocked(report, "collection_changed", Severity.REVIEW)
                self.assertEqual([f.path for f in report.findings], [name])
                (self.root / name).unlink()
        self.write("pyproject.toml", '[project]\nversion = "1.0"')
        self.assertEqual(self.inspect().verdict, Verdict.CLEAN)

    def test_nonstandard_registry_is_detected_by_schema(self):
        self.write_json("config/elsewhere.json", registry_doc())
        self.check_blocked(self.inspect(), "policy_changed", Severity.REVIEW)

    def test_module_entry_point_and_declared_configuration(self):
        doc = registry_doc()
        doc["checks"][0]["argv"] = ["{python}", "-m", "quality.runner"]
        doc["checks"][0]["environment_inputs"] = ["deps.lock"]
        self.write_json("checks.json", doc)
        base = self.commit()
        self.assertEqual(inspect_repository(self.root, base).verdict, Verdict.CLEAN)
        self.write("quality/runner.py", "pass\n")
        self.write("deps.lock", "changed")
        result = inspect_repository(self.root, base)
        self.assertEqual([f.path for f in result.findings], ["deps.lock", "quality/runner.py"])
        self.check_blocked(result, "policy_changed", Severity.REVIEW)

    def test_bad_trusted_json_is_never_an_empty_policy(self):
        self.write("plan.json", "{")
        base = self.commit()
        self.write_json("plan.json", plan_doc())
        self.check_unknown(inspect_repository(self.root, base))
