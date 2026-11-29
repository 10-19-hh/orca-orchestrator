"""G1 projection checks use real Core judgments and independent expected relations."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from orca_orchestrator.tasks.codebase import ChangeSet, ChangeStatus, CodeBasis, FileChange, SourceState
from orca_orchestrator.tasks.contract import Check, Task, check_digest, plan_digest
from orca_orchestrator.tasks.review import CodeState
from orca_orchestrator.tasks.source import DemoTaskSource, build_board

ROOT = Path(__file__).resolve().parents[1]
AT = datetime(2026, 11, 29, tzinfo=timezone.utc)
BASE = "a" * 40
DIGEST = "b" * 16
MARKER = "SYNTHETIC_SECRET"


def plan(deps=None):
    if deps is None:
        deps = {"root": [], "left": ["root"], "right": ["root"], "join": ["left", "right"]}
    return {"schema": "orca-orchestrator/task-plan@1", "base": "baseline",
            "requirements": [{"id": "R1", "title": MARKER, "acceptance": MARKER}],
            "tasks": [{"id": tid, "title": MARKER, "requirements": ["R1"], "depends_on": parents,
                       "checks": [{"id": "unit-tests", "description": "tests"}],
                       "paths": [f"src/{tid}/"], "protected_paths": ["docs/policy.md"] if tid == "root" else []}
                      for tid, parents in deps.items()]}


def results(*ids, failed=()):
    rows = []
    for tid in ids:
        c = Check("unit-tests", "tests")
        t = Task(tid, "", (), (), (c,))
        rows.append({"task": tid, "check": c.check_id, "outcome": "failed" if tid in failed else "passed",
                     "exit_code": 1 if tid in failed else 0, "evidence": MARKER,
                     "source_digest": DIGEST, "check_digest": check_digest(t, c)})
    return {"schema": "orca-orchestrator/verification-results@1", "results": rows}


def board(data=None, recorded=None, *, source=DIGEST, changed=(), comparable=True, approval=None):
    def code(_):
        changes = ChangeSet("baseline", BASE if comparable else None,
                            tuple(FileChange(p, ChangeStatus.MODIFIED) for p in changed),
                            "c" * 16 if comparable else None, None if comparable else MARKER)
        return CodeState(SourceState(source), CodeBasis(), changes)
    return build_board(json.dumps(data if data is not None else plan()),
                       json.dumps(recorded) if recorded is not None else None,
                       MARKER, code=code, approval_text=json.dumps(approval) if approval else None)


def project(b, *, paths=True):
    from orca_orchestrator.graph import project_graph
    return project_graph(b, scope="test-scope", generated_at=AT, include_paths=paths)


def entities(doc, kind):
    return [n for n in doc["nodes"] if n["kind"] == kind]


def named(doc, kind):
    return {n["label"]: n for n in entities(doc, kind)}


def impact(doc):
    names = {n["id"]: n["label"] for n in entities(doc, "task")}
    return {(names[f["task"]], f["kind"]) for f in doc["impact"]["findings"]}


class ProjectionTest(unittest.TestCase):
    def test_diamond_has_declared_requirement_and_all_dependencies(self):
        doc = project(board())
        tasks = named(doc, "task")
        req = named(doc, "requirement")["R1"]
        self.assertEqual({e["from"] for e in doc["edges"] if e["kind"] == "implements" and e["to"] == req["id"]},
                         {n["id"] for n in tasks.values()})
        join = [e for e in doc["edges"] if e["kind"] == "depends_on" and e["from"] == tasks["join"]["id"]]
        self.assertEqual({e["to"] for e in join}, {tasks["left"]["id"], tasks["right"]["id"]})
        self.assertEqual({e["waiting_reason"] for e in join}, {"prerequisite_unverified"})

    def test_topological_order_and_identity_are_independent_of_input_order(self):
        a = plan()
        b = plan({"join": ["right", "left"], "right": ["root"], "left": ["root"], "root": []})
        docs = [project(board(d)) for d in (a, b)]
        for doc in docs:
            labels = {n["id"]: n["label"] for n in entities(doc, "task")}
            self.assertEqual([labels[i] for i in doc["dag"]["topological_order"]], ["root", "left", "right", "join"])
        for key in ("nodes", "edges", "dag", "impact"):
            self.assertEqual(docs[0][key], docs[1][key], key)
        self.assertEqual(docs[0], project(board(a)))

    def test_linear_blocking_path_follows_only_core_waits(self):
        from orca_orchestrator.graph import blocking_dependencies
        doc = project(board(plan({"A": [], "B": ["A"], "C": ["B"]}), results("A", failed=("A",))))
        tasks = named(doc, "task")
        self.assertEqual({(e["from"], e["to"], e["waiting_reason"])
                          for e in blocking_dependencies(doc, tasks["C"]["id"])},
                         {(tasks["C"]["id"], tasks["B"]["id"], "prerequisite_unverified"),
                          (tasks["B"]["id"], tasks["A"]["id"], "prerequisite_failed")})

    def test_verified_child_is_structurally_affected_without_being_blocked(self):
        b = plan({"A": [], "B": ["A"]})
        b["tasks"][0]["checks"][0]["description"] = "edited"
        doc = project(board(b, results("A", "B")))
        self.assertEqual(impact(doc), {("A", "CHECK_DIGEST_STALE"), ("B", "DEPENDENCY_IMPACT")})
        self.assertEqual(named(doc, "task")["B"]["state"], "verified")
        edge = next(e for e in doc["edges"] if e["kind"] == "depends_on")
        self.assertEqual((edge["satisfaction"], edge["waiting_reason"]), ("unsatisfied", None))

    def test_global_expiry_does_not_attach_unrelated_path(self):
        p = plan({"A": [], "B": ["A"]})
        p["tasks"][0]["protected_paths"] = ["docs/policy.md"]
        doc = project(board(p, results("A", "B"), source="d" * 16,
                            changed=("src/A/calc.py", "src/AB/similar.py")))
        self.assertEqual(impact(doc), {("A", "DIRECT_PATH_CHANGE"), ("A", "GLOBAL_DIGEST_STALE"),
                                       ("B", "GLOBAL_DIGEST_STALE"), ("B", "DEPENDENCY_IMPACT")})
        self.assertEqual(doc["impact"]["comparison"]["base_sha"], BASE)
        self.assertEqual({n["path"] for n in entities(doc, "declared_path")}, {"src/A", "src/B", "docs/policy.md"})
        self.assertEqual({n["path"] for n in entities(doc, "file")}, {"src/A/calc.py", "src/AB/similar.py"})

    def test_protected_change_is_separate_from_verification_and_declaration(self):
        p = plan({"root": []})
        p["tasks"][0]["paths"].append("docs/")
        doc = project(board(p, results("root"), changed=("docs/policy.md",)))
        self.assertEqual(impact(doc), {("root", "DIRECT_PATH_CHANGE"), ("root", "PROTECTED_PATH_CHANGE")})
        self.assertEqual(entities(doc, "verification")[0]["state"], "passed")
        self.assertIn("protected", entities(doc, "approval")[0]["blocker_kinds"])

    def test_unknown_comparison_does_not_fabricate_file_nodes(self):
        doc = project(board(plan({"A": []}), results("A"), source="d" * 16,
                            changed=("src/A/partial.py",), comparable=False))
        self.assertEqual(doc["impact"]["comparison"]["availability"], "unknown")
        self.assertEqual(entities(doc, "file"), [])
        self.assertEqual(impact(doc), {("A", "GLOBAL_DIGEST_STALE")})

    def test_absent_source_keeps_core_state_but_evidence_applicability_unknown(self):
        b = build_board(json.dumps(plan({"A": []})), json.dumps(results("A")), "board")
        doc = project(b)
        self.assertEqual(entities(doc, "verification")[0]["state"], "passed")
        self.assertEqual(entities(doc, "evidence")[0]["applicability"], "unknown")
        self.assertEqual(doc["capabilities"]["source_applicability"], "unknown")

    def test_approval_projects_core_state_and_has_no_independent_review_edge(self):
        for variant, state in (("approved", "approved"), ("changed", "reapprove"), ("protected", "none")):
            with self.subTest(variant=variant):
                doc = project(DemoTaskSource(variant).load())
                self.assertEqual(entities(doc, "approval")[0]["state"], state)
                self.assertEqual(doc["capabilities"]["independent_review"], "not_implemented")
                self.assertFalse(any(e["kind"] == "approves" for e in doc["edges"]))

    def test_attempts_survive_as_separate_nodes_without_historical_evidence(self):
        demo = DemoTaskSource("passed").load()
        observed = demo.resume.attempts[0]
        older_run = replace(observed.runs[0], outcome="failed", exit_code=1, message=MARKER)
        older = replace(observed, attempt_id="older", runs=(older_run,))
        b = replace(demo, resume=replace(demo.resume, attempts=(older, observed)))
        doc = project(b)
        runs = entities(doc, "execution")
        self.assertEqual(len(runs), 2)
        self.assertEqual({a["runs"][0]["outcome"] for a in runs}, {"failed", "passed"})
        self.assertEqual(len(entities(doc, "evidence")), 1)
        self.assertEqual(doc["capabilities"]["historical_evidence"], "not_implemented")
        self.assertNotIn(MARKER, json.dumps(doc))
        self.assertFalse({"produced", "retry_of", "ran_on", "assigned_to"} & {e["kind"] for e in doc["edges"]})

    def test_unknown_worker_end_is_preserved_and_not_an_agent_assignment(self):
        doc = project(DemoTaskSource("worker").load())
        self.assertEqual(doc["capabilities"]["agent_task_binding"], "not_implemented")
        self.assertFalse(entities(doc, "agent_session"))
        worker = next(a for a in entities(doc, "execution") if a["executor_kind"] == "recorded_worker")
        self.assertEqual(worker["recovery_state"], "check_run")
        self.assertNotEqual(worker["state"], "ended")

    def test_invalid_references_duplicates_and_cycle_get_diagnostics(self):
        inputs = [
            (plan({"A": ["missing"]}), "unknown_dependency"),
            (plan({"A": ["B"], "B": ["A"]}), "dependency_cycle"),
        ]
        dupe = plan({"A": []})
        dupe["tasks"].append(dupe["tasks"][0])
        inputs.append((dupe, "duplicate_task_id"))
        for data, code in inputs:
            with self.subTest(code=code):
                doc = project(board(data))
                self.assertIn(code, {d["code"] for d in doc["diagnostics"]})
                self.assertEqual(doc["nodes"], [])
                self.assertEqual(doc["dag"]["topological_order"], [])

    def test_security_excludes_free_text_invalid_identifiers_and_unapproved_paths(self):
        p = plan({"A": []})
        unsafe = "dev@example.invalid"
        p["tasks"][0]["id"] = unsafe
        p["tasks"][0]["paths"] = ["src/private_project.py", "src/.env", "src/ghp_abcdefghijklmnopqrstuvwxyz"]
        p["tasks"][0]["checks"][0]["command"] = "cat /Users/example/private"
        doc = project(board(p, results(unsafe), changed=("src/private_project.py", "src/.env")), paths=False)
        serialized = json.dumps(doc)
        for secret in (unsafe, MARKER, "private_project", "ghp_", "/Users", ".env"):
            self.assertNotIn(secret, serialized)
        self.assertTrue(all(n["path"] is None for n in entities(doc, "declared_path")))
        visible = json.dumps(project(board(p, changed=("src/.env",))))
        self.assertNotIn(".env", visible)
        self.assertNotIn("ghp_", visible)


class CliTest(unittest.TestCase):
    def run_cli(self, *args, cwd=ROOT):
        return subprocess.run([sys.executable, "-m", "orca_orchestrator.graph", *args],
                              cwd=cwd, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                              capture_output=True, text=True, timeout=10)

    def test_demo_json_and_task_summary_have_no_live_orca_dependency(self):
        response = self.run_cli("--demo", "changed", "--json")
        self.assertEqual(response.returncode, 0, response.stderr)
        doc = json.loads(response.stdout)
        self.assertEqual(doc["provenance"]["mode"], "demo")
        output = self.run_cli("--demo", "failed", "--task", "T-2")
        self.assertEqual(output.returncode, 0, output.stderr)
        self.assertIn("prerequisite_failed", output.stdout)
        self.assertIn("agent_task_binding", output.stdout)

    def test_file_mode_does_not_run_verification_or_modify_repo(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rows = plan({"A": []})
            rows["tasks"][0]["checks"][0]["command"] = f"touch {root / 'DO-NOT-RUN'}"
            (root / "plan.json").write_text(json.dumps(rows))
            (root / "results.json").write_text(json.dumps(results("A")))
            before = {f.name: f.read_bytes() for f in root.iterdir()}
            response = self.run_cli("--tasks", "plan.json", "--results", "results.json", "--json", cwd=root)
            self.assertEqual(response.returncode, 0, response.stderr)
            self.assertEqual(json.loads(response.stdout)["provenance"]["mode"], "recorded")
            self.assertEqual(before, {f.name: f.read_bytes() for f in root.iterdir()})

    def test_git_comparison_is_read_only_even_with_untracked_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)

            def git(*args):
                return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

            git("init", "-q")
            (repo / "src").mkdir()
            (repo / "src/main.py").write_text("original = True\n")
            git("add", "src/main.py")
            git("-c", "user.name=Test", "-c", "user.email=fixture@example.invalid",
                "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
            base = git("rev-parse", "HEAD")
            data = plan({"A": []})
            data["base"] = base
            data["tasks"][0]["paths"] = ["src/"]
            (repo / "plan.json").write_text(json.dumps(data))
            (repo / "results.json").write_text(json.dumps(results("A")))
            (repo / "src/main.py").write_text("original = False\n")
            (repo / "src/added.py").write_text("new = True\n")
            before = {f.relative_to(repo): f.read_bytes() for f in repo.rglob("*") if f.is_file()}
            result = self.run_cli("--tasks", "plan.json", "--results", "results.json", "--repo", ".",
                                  "--include-paths", "--json", cwd=repo)
            self.assertEqual(result.returncode, 0, result.stderr)
            doc = json.loads(result.stdout)
            self.assertEqual(doc["impact"]["comparison"], {"availability": "available", "base_sha": base})
            self.assertEqual({n["path"]: n["status"] for n in entities(doc, "file")},
                             {"src/main.py": "modified", "src/added.py": "added"})
            self.assertEqual(before, {f.relative_to(repo): f.read_bytes() for f in repo.rglob("*") if f.is_file()})

    def test_bad_plan_does_not_include_raw_error_or_input_path(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / f"{MARKER}.json"
            p.write_text("not json")
            result = self.run_cli("--tasks", str(p), "--json")
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(MARKER, result.stdout + result.stderr)
            self.assertIn("unreadable_board", result.stdout)


class InputBoundaryTest(unittest.TestCase):
    def test_inconsistent_in_memory_progress_cannot_publish_dangling_links(self):
        b = board(plan({"A": []}))
        requirement = b.progress.requirements[0]
        foreign = replace(requirement, open_task_ids=("unknown-task",))
        doc = project(replace(b, progress=replace(b.progress, requirements=(foreign,))))
        self.assertEqual(doc["nodes"], [])
        self.assertIn("inconsistent_core_board", {d["code"] for d in doc["diagnostics"]})

    def test_conflicting_attempt_ids_do_not_publish_an_arbitrary_record(self):
        b = DemoTaskSource("passed").load()
        old = b.resume.attempts[0]
        other = replace(old, runs=(replace(old.runs[0], outcome="failed"),))
        docs = [project(replace(b, resume=replace(b.resume, attempts=order)))
                for order in ((old, other), (other, old))]
        for doc in docs:
            self.assertFalse(entities(doc, "execution"))
            self.assertIn("duplicate_execution_reference", {d["code"] for d in doc["diagnostics"]})
        self.assertEqual(*docs)

    def test_no_evidence_node_for_missing_or_unknown_evidence(self):
        doc = project(board(plan({"A": [], "B": ["A"]})))
        self.assertEqual(entities(doc, "evidence"), [])
        self.assertEqual({n["state"] for n in entities(doc, "verification")}, {"missing"})
        self.assertEqual(doc["capabilities"]["historical_evidence"], "not_implemented")


class AuditFixtureTest(unittest.TestCase):
    def test_three_audit_diamonds_match_real_graph_judgments(self):
        cases = {
            "approved-diamond": (False, DIGEST),
            "check-digest-changed": (True, DIGEST),
            "source-digest-changed": (False, "d" * 16),
        }
        approved_plan = plan()
        approval = {"schema": "orca-orchestrator/approval@1", "decision": "approved",
                    "at": "2026-11-29T00:00:00Z", "plan_digest": plan_digest(approved_plan),
                    "source_digest": DIGEST, "base_sha": BASE, "changes_digest": "c" * 16}
        recorded = results("root", "left", "right", "join")
        for name, (edited, source) in cases.items():
            with self.subTest(name=name):
                original = ROOT / "docs/graph-foundation/examples" / f"{name}.json"
                audit = json.loads(original.read_text())
                current = plan()
                if edited:
                    current["tasks"][0]["checks"][0]["description"] = "edited"
                doc = project(board(current, recorded, source=source, approval=approval))
                actual_tasks = named(doc, "task")
                for node in entities(audit, "task"):
                    self.assertEqual(actual_tasks[node["id"].split(":")[1]]["state"], node["state"])
                self.assertEqual(entities(doc, "requirement")[0]["coverage"], entities(audit, "requirement")[0]["coverage"])
                self.assertEqual(entities(doc, "approval")[0]["state"], entities(audit, "approval")[0]["state"])
                id_to_task = {n["id"]: n["task_id"] for n in actual_tasks.values()}
                self.assertEqual({id_to_task[i] for i in doc["impact"]["recheck_tasks"]},
                                 {i.split(":")[1] for i in audit["impact"]["recheck_tasks"]})
                self.assertFalse(entities(doc, "agent_session"))

    def test_audit_counterexamples_at_g1_capability_boundary(self):
        data = json.loads((ROOT / "docs/graph-foundation/examples/architecture-counterexamples.json").read_text())
        cases = {c["id"]: c for c in data["cases"]}
        self.assertEqual(len(cases), 16)
        a = plan({"A": [], "B": ["A"]})
        a["tasks"][0]["paths"] = ["src/a"]
        a["tasks"][1]["paths"] = ["src/b"]
        p = plan({"A": []})
        p["tasks"][0]["paths"] = ["docs/"]
        p["tasks"][0]["protected_paths"] = ["docs/policy.md"]
        q = plan({"A": [], "B": ["A"]})
        q["tasks"][0]["checks"][0]["description"] = "edited"
        docs = {
            "DI-01": project(board(a, results("A", "B"), source="d" * 16, changed=tuple(cases["DI-01"]["input"]["changed"]))),
            "DI-02": project(board(p, results("A"), changed=tuple(cases["DI-02"]["input"]["changed"]))),
            "DI-03": project(board(p, results("A"), source="d" * 16, comparable=False)),
            "DI-04": project(board(q, results("A", "B"))),
        }
        for k, doc in docs.items():
            with self.subTest(k=k):
                expected = cases[k]["expect"]
                for task in ("A", "B"):
                    if task in expected:
                        self.assertEqual({f for tid, f in impact(doc) if tid == task}, set(expected[task]))
        self.assertFalse(entities(docs["DI-03"], "file"))
        self.assertEqual(named(docs["DI-04"], "task")["B"]["state"], "verified")
        worker = project(DemoTaskSource("worker").load())
        self.assertIn(cases["EX-02"]["expect"]["recovery"],
                      {a["recovery_state"] for a in entities(worker, "execution")})
        # EX-01's exact two attempts are exercised in ProjectionTest; check its
        # unavailable evidence history at the public capability boundary too.
        self.assertEqual(cases["EX-01"]["expect"]["old_immutable_evidence"], "unavailable")
        self.assertEqual(worker["capabilities"]["historical_evidence"], "not_implemented")
        for k in ("EX-03", "JOIN-01", "JOIN-02", "JOIN-03", "JOIN-04", "JOIN-05", "JOIN-06", "JOIN-07", "C-01", "C-02"):
            with self.subTest(k=k):
                self.assertIn(k, cases)
                self.assertEqual(worker["capabilities"]["agent_task_binding"], "not_implemented")
                self.assertEqual(worker["capabilities"]["execution_evidence_binding"], "not_implemented")
                self.assertFalse({"ran_on", "assigned_to", "reviews", "approves", "retry_of", "to_execution"}
                                 & {e["kind"] for e in worker["edges"]})
                self.assertNotIn("topology", worker["source_revisions"])
                self.assertFalse(worker["provenance"]["atomic"])


class PublicContractTest(unittest.TestCase):
    @staticmethod
    def goldens():
        for variant in ("approved", "changed", "worker"):
            path = ROOT / "tests/fixtures/graph_v1" / f"{variant}.json"
            yield variant, json.loads(path.read_text())

    def test_goldens_and_relational_integrity(self):
        from orca_orchestrator.graph import project_graph
        expected_types = {"implements": ("task", "requirement"), "depends_on": ("task", "task"),
                          "verifies": ("verification", "task"), "records_result": ("verification", "evidence"),
                          "requires_approval": ("task", "approval"), "attempt_of": ("execution", "task"),
                          "declares_path": ("task", "declared_path"), "declares_protected_path": ("task", "declared_path"),
                          "touches_path": ("task", "file"), "protected_path_changed": ("task", "file")}
        for variant, expected in self.goldens():
            with self.subTest(variant=variant):
                actual = project_graph(DemoTaskSource(variant).load(), scope="bundled-demo", generated_at=AT,
                                       mode="demo", include_paths=True)
                self.assertEqual(actual, expected)
                kinds = {n["id"]: n["kind"] for n in actual["nodes"]}
                self.assertEqual(len(kinds), len(actual["nodes"]))
                order = {tid: i for i, tid in enumerate(actual["dag"]["topological_order"])}
                self.assertEqual(set(order), {nid for nid, kind in kinds.items() if kind == "task"})
                for edge in actual["edges"]:
                    self.assertEqual((kinds[edge["from"]], kinds[edge["to"]]), expected_types[edge["kind"]])
                    if edge["kind"] == "depends_on":
                        self.assertLess(order[edge["to"]], order[edge["from"]])

    def test_draft_2020_12_schema_validation_and_closed_contract(self):
        try:
            from jsonschema import Draft202012Validator, FormatChecker
        except ImportError:
            self.skipTest("jsonschema is optional for developer-only schema checks")
        schema = json.loads((ROOT / "docs/graph-foundation/orchestrator-graph-v1.schema.json").read_text())
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema, format_checker=FormatChecker())
        for _, golden in self.goldens():
            validator.validate(golden)
        doc = project(board(plan({"A": ["A"]})))
        validator.validate(doc)
        _, doc = next(self.goldens())
        doc["nodes"][0]["raw"] = MARKER
        self.assertFalse(validator.is_valid(doc))
        del doc["nodes"][0]["raw"]
        doc["edges"][0]["kind"] = "ran_on"
        self.assertFalse(validator.is_valid(doc))
