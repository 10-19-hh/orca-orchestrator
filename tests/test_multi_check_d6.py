"""D6 Multi-Check and Scoped Digest: AT-01..AT-10 and the added counterexamples.

Every allowlist check here runs for real (``{python}`` scripts in a temporary
Git repository) through ``ProcessTreeRunner``; nothing is faked except where a
test needs to change files at an exact moment (a wrapper around the real runner
or the real ``save_result``). Each test names the behaviour it accepts as a pass.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from orca_orchestrator import checks as checks_cli
from orca_orchestrator import verify as verify_cli
from orca_orchestrator.orca.dispatch import DispatchGuard
from orca_orchestrator.orca.runner import TrackedSubprocessRunner
from orca_orchestrator.snapshot_document import snapshot_document
from orca_orchestrator.tasks import PLAN_SCHEMA, FileTaskSource, PlanFormatError, parse_plan
from orca_orchestrator.tasks import verification as verification_module
from orca_orchestrator.tasks.check_runner import ProcessTreeRunner
from orca_orchestrator.tasks.checks import (
    ALLOWLIST_SCHEMA,
    ApprovalStatus,
    CheckConfigError,
    approval_status,
    executable_digest,
    load_registry,
    parse_registry,
    read_context,
    record_approval,
)
from orca_orchestrator.tasks.flow import StopKind, inspect, run_flow
from orca_orchestrator.tasks.handoff import ClaimRefused, ResumeState, RunEnd, read_attempts
from orca_orchestrator.tasks.paths import approval_path, handoff_path, tool_files
from orca_orchestrator.tasks.progress import CheckState, StaleReason
from orca_orchestrator.tasks.review import (
    ApprovalState,
    BlockKind,
    Decision,
    DecisionRefused,
    load_review,
    record_decision,
    review_basis,
)
from orca_orchestrator.tasks.verification import (
    VerificationNotCompleted,
    VerificationNotRecorded,
    VerificationSetupError,
    VerificationTimedOut,
    verify,
)

from support import first_commit, prefer_direct_git, temp_dir

GIT = shutil.which("git")
CANARY_NAME = "ORCA_D6_CANARY_TOKEN"
CANARY = "canary-d6-7f3a9c1e5b"
COUNT = r"Tests (\d+) passed"

SUITE = r'''import pathlib, sys
here = pathlib.Path(__file__).resolve().parent
cases = sorted((here / "src").glob("*.case"))
shared = here.parent / "common" / "shared.txt"
if shared.exists() and "break" in shared.read_text():
    print("Tests 0 passed, 1 failed"); sys.exit(1)
if any("FAIL" in c.read_text() for c in cases):
    print(f"Tests {len(cases) - 1} passed, 1 failed"); sys.exit(1)
print(f"Tests {len(cases)} passed")
'''


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def scoped(cid: str, folder: str, **extra) -> dict:
    entry = {"id": cid, "label": f"{folder} suite", "role": "local", "kind": "test", "parser": "count",
             "count_pattern": COUNT, "argv": ["{python}", "run.py"], "cwd": folder, "scope": "scoped",
             "inputs": [f"{folder}/src"], "shared_inputs": [f"{folder}/package.json", f"{folder}/run.py"]}
    entry.update(extra)
    return entry


def integration(**extra) -> dict:
    entry = {"id": "integration", "label": "global unit tests", "role": "global", "kind": "test",
             "parser": "unittest", "argv": ["{python}", "-m", "unittest", "discover", "-s", "tests"],
             "env_paths": {"PYTHONPATH": ["src", "tests"]}}
    entry.update(extra)
    return entry


def allowlist(*entries, required=("integration",)) -> dict:
    return {"schema": ALLOWLIST_SCHEMA, "checks": list(entries), "required_global": list(required)}


def plan_doc(**task_checks) -> dict:
    tasks = [
        {"id": "T-GUI", "title": "GUI", "requirements": ["R-1"], "paths": ["gui/"],
         "checks": [{"id": c, "description": f"{c} 통과"} for c in task_checks.get("gui", ["gui-tests"])]},
        {"id": "T-SUB", "title": "Sub", "requirements": ["R-2"], "paths": ["sub/"],
         "checks": [{"id": c, "description": f"{c} 통과"} for c in task_checks.get("sub", ["sub-tests"])]},
        {"id": "T-INT", "title": "Integration", "requirements": ["R-3"], "depends_on": ["T-GUI", "T-SUB"],
         "paths": ["src/", "tests/", "common/", "tools/", "deps/", ".gitignore"],
         "checks": [{"id": c, "description": f"{c} 통과"} for c in task_checks.get("int", ["integration"])]},
    ]
    return {"schema": PLAN_SCHEMA, "base": "base",
            "requirements": [{"id": f"R-{i}", "title": f"R{i}", "acceptance": "a"} for i in (1, 2, 3)],
            "tasks": tasks}


class MultiCheckRepo:
    """A Git repository with two independent subtrees, a shared folder and a Python test suite."""

    def __init__(self, test: unittest.TestCase, tmp: Path, entries=None, plan=None, required=("integration",)):
        self.test = test
        self.tmp = tmp
        self.root = self.tmp / "repo"
        r = self.root
        for folder in ("gui", "sub"):
            write(r / folder / "run.py", SUITE)
            write(r / folder / "package.json", '{"name": "%s"}\n' % folder)
            write(r / folder / "src" / "a.case", "ok\n")
            write(r / folder / "src" / "b.case", "ok\n")
        write(r / "common" / "shared.txt", "fine\n")
        write(r / "src" / "core.py", "def add(a, b):\n    return a + b\n")
        write(r / "tests" / "test_core.py",
              "import unittest\nfrom core import add\n\nclass T(unittest.TestCase):\n"
              "    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n")
        write(r / ".gitignore", "deps/\n__pycache__/\n")
        write(r / "deps" / ".package-lock.json", '{"lockfileVersion": 3}\n')
        first_commit(self.root, self.git, self._commit_base)
        self.plan = self.tmp / "plan.json"
        self.results = self.tmp / "results.json"
        self.allow = self.tmp / "checks.json"
        write(self.plan, json.dumps(plan or plan_doc(), ensure_ascii=False))
        self.set_allowlist(*(entries or (scoped("gui-tests", "gui"), scoped("sub-tests", "sub"), integration())),
                           required=required)

    def _commit_base(self):
        self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "base")
        self.git("tag", "base")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def set_allowlist(self, *entries, required=("integration",)):
        write(self.allow, json.dumps(allowlist(*entries, required=required), ensure_ascii=False))

    @property
    def registry(self):
        return load_registry(self.allow)

    def approve(self, *ids):
        registry = self.registry
        return record_approval(registry, ids or tuple(registry.checks), lambda spec, exe, code: True)

    def verify(self, task, check, **kw):
        kw.setdefault("timeout", 60)
        return verify(self.plan, self.results, task, check, repo=self.root, checks=self.registry, **kw)

    def flow(self, **kw):
        return run_flow(self.plan, self.results, repo=self.root, checks=self.registry, timeout=60, **kw)

    def review(self, registry="default"):
        return load_review(self.plan, self.results, self.root, checks=self.registry if registry == "default" else registry)

    def states(self, registry="default"):
        review = self.review(registry)
        return {cp.check.check_id: (cp.state, cp.stale_reason)
                for tp in review.progress.tasks for cp in tp.checks}

    def stored(self):
        return self.results.read_bytes() if self.results.exists() else None

    def pass_all(self):
        self.approve()
        for task, check in (("T-GUI", "gui-tests"), ("T-SUB", "sub-tests"), ("T-INT", "integration")):
            run = self.verify(task, check)
            self.test.assertEqual(run.result.outcome.value, "passed", run.summary)


def Repo(test: unittest.TestCase, entries=None, plan=None, required=("integration",)) -> MultiCheckRepo:
    prefer_direct_git(test)
    return MultiCheckRepo(test, temp_dir(test, prefix="orca-d6-"), entries=entries, plan=plan, required=required)


class SpyFactory:
    """Counts processes the allowlist path would start (the real runner otherwise)."""

    def __init__(self, before=None, after=None):
        self.started = 0
        self.before, self.after = before, after

    def __call__(self, env, max_bytes):
        spy = self
        real = ProcessTreeRunner(env, max_bytes=max_bytes)

        class Runner:
            reports_start = True

            def run(self, argv, **kw):
                spy.started += 1
                if spy.before:
                    spy.before()
                result = real.run(argv, **kw)
                if spy.after:
                    spy.after()
                return result
        return Runner()


def alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


# --- AT-01 and C1 · allowlist parsing, refusal and authorization ---------------------------


class AllowlistRefusalTest(unittest.TestCase):
    """AT-01: every bad definition is refused at load time; a refused run starts 0 processes and changes no file."""

    def bad(self, entry=None, doc=None):
        doc = doc or allowlist(entry or {}, required=())
        with self.assertRaises(CheckConfigError) as caught:
            parse_registry(doc, Path("checks.json"))
        return caught.exception.message

    def test_definitions_refused(self):
        base = integration()
        cmd = r"C:\Windows\System32\cmd.exe" if os.name == "nt" else "/bin/sh"
        cases = {
            "unit-tests override": dict(base, id="unit-tests"),
            "shell sh -c": dict(base, argv=["/bin/sh", "-c", "true"]),
            "cmd /c": dict(base, argv=[cmd, "/c", "echo"]),
            "powershell": dict(base, argv=[r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "-Command", "x"]),
            "batch file": dict(base, argv=[r"C:\tools\run.bat"] if os.name == "nt" else ["/tools/run.sh"]),
            "relative argv0": dict(base, argv=["python", "-m", "unittest"]),
            "env token": dict(base, argv=["$NODE_BIN", "x.mjs"]),
            "percent token": dict(base, argv=["%NODE%", "x.mjs"]),
            "unknown token": dict(base, argv=["{node}", "x.mjs"]),
            "cwd ..": dict(base, cwd="../outside"),
            "cwd absolute": dict(base, cwd="/etc"),
            "NUL in arg": dict(base, argv=["{python}", "a\x00b"]),
            "global+scoped": dict(scoped("x", "gui"), role="global"),
            "test via exit code": dict(base, parser="exit_code"),
            "count without pattern": dict(base, parser="count"),
            "scoped without shared": dict(scoped("x", "gui"), shared_inputs=[]),
            "scoped arg escapes": dict(scoped("x", "gui"), argv=["{python}", "../common/run.py"]),
            "global with inputs": dict(base, inputs=["src"]),
            "unknown field": dict(base, shell=True),
        }
        for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "ORCA_TERMINAL_HANDLE",
                     "NODE_OPTIONS", "LD_PRELOAD", "DYLD_INSERT_LIBRARIES", "PYTHONPATH", "MY_SECRET"):
            cases[f"env_allow {name}"] = dict(base, env_allow=[name])
            cases[f"env_set {name}"] = dict(base, env_set={name: "x"})
        for label, entry in cases.items():
            with self.subTest(label):
                self.bad(entry)
        self.bad(doc={"schema": "orca-orchestrator/check-allowlist@2", "checks": [base]})
        self.bad(doc=allowlist(scoped("x", "gui"), required=("x",)))  # required_global must be role global
        self.bad(doc=allowlist(base, base, required=()))  # duplicate id

    def test_refused_runs_start_nothing_and_change_nothing(self):
        repo = Repo(self)
        spy = SpyFactory()
        before = repo.stored()
        # not approved yet
        with self.assertRaises(VerificationSetupError) as caught:
            repo.verify("T-GUI", "gui-tests", check_runner_factory=spy)
        self.assertIn("승인 없음", caught.exception.message)
        # a plan check the allowlist does not list is refused as before
        write(repo.plan, json.dumps(plan_doc(gui=["lint"])))
        with self.assertRaises(VerificationSetupError):
            repo.verify("T-GUI", "lint", check_runner_factory=spy)
        self.assertEqual(spy.started, 0)
        self.assertEqual(repo.stored(), before)
        self.assertFalse(handoff_path(repo.results).exists())

    def test_cli_refuses_unusable_allowlist_with_exit_2(self):
        repo = Repo(self)
        write(repo.allow, "{not json")
        out = io.StringIO()
        with redirect_stdout(out):
            code = verify_cli.main(["--tasks", str(repo.plan), "--results", str(repo.results), "--task", "T-GUI",
                                    "--check", "gui-tests", "--repo", str(repo.root), "--checks", str(repo.allow)])
        self.assertEqual(code, verify_cli.EXIT_REFUSED)
        self.assertIn("JSON 형식 오류", out.getvalue())
        self.assertFalse(repo.results.exists())


class AuthorizationTest(unittest.TestCase):
    """C1: detection (digests) and permission (approval record) are separate; neither the plan nor a pipe approves."""

    def test_plan_json_cannot_carry_approval(self):
        doc = plan_doc()
        doc["tasks"][0]["checks"][0]["approved"] = True
        with self.assertRaises(PlanFormatError):
            parse_plan(doc)
        doc = plan_doc()
        doc["checks_approval"] = {"gui-tests": "x"}
        with self.assertRaises(PlanFormatError):
            parse_plan(doc)

    def test_changed_definition_runs_zero_times_until_reapproved(self):
        """Pass condition: after the approved entry changes, 0 processes start and the old pass is stale(changed)."""

        repo = Repo(self)
        repo.approve()
        self.assertEqual(repo.verify("T-GUI", "gui-tests").result.outcome.value, "passed")
        repo.set_allowlist(scoped("gui-tests", "gui", argv=["{python}", "run.py", "--fast"]),
                           scoped("sub-tests", "sub"), integration())
        spy = SpyFactory()
        before = repo.stored()
        with self.assertRaises(VerificationSetupError) as caught:
            repo.verify("T-GUI", "gui-tests", check_runner_factory=spy)
        self.assertIn("재승인", caught.exception.message)
        self.assertEqual(spy.started, 0)
        self.assertEqual(repo.stored(), before)
        self.assertEqual(repo.states()["gui-tests"], (CheckState.STALE, StaleReason.CHANGED))
        # the flow does not pick it either: it is a blocker asking for approval
        view = inspect(repo.plan, repo.results, repo.root, repo.registry)
        self.assertTrue(any("승인되지 않은" in b.reason for b in view.blockers))
        self.assertNotIn("gui-tests", view.next.check_ids if view.next else ())
        repo.approve("gui-tests")
        self.assertEqual(repo.verify("T-GUI", "gui-tests").result.outcome.value, "passed")

    def test_executable_replaced_at_same_path_needs_reapproval(self):
        """Pass condition: same absolute path, different bytes → executable_changed, prepare refuses."""

        repo = Repo(self)
        tool = repo.tmp / "bin" / ("tool.exe" if os.name == "nt" else "tool")
        write(tool, "version 1")
        repo.set_allowlist(dict(integration(id="tool", kind="build", parser="exit_code", argv=[str(tool)])),
                           integration())
        repo.approve("tool")
        spec = repo.registry.get("tool")
        self.assertIs(approval_status(repo.registry, spec, executable_digest(spec)[0]), ApprovalStatus.APPROVED)
        write(tool, "version 2")
        self.assertIs(approval_status(repo.registry, spec, executable_digest(spec)[0]),
                      ApprovalStatus.EXECUTABLE_CHANGED)
        write(repo.plan, json.dumps(plan_doc(int=["tool", "integration"])))
        with self.assertRaises(VerificationSetupError) as caught:
            repo.verify("T-INT", "tool")
        self.assertIn("실행 파일 내용이 바뀜", caught.exception.message)

    def test_cli_approval_needs_a_terminal_and_the_typed_code(self):
        repo = Repo(self)
        args = ["--checks", str(repo.allow), "--repo", str(repo.root), "--approve", "gui-tests"]

        class Pipe(io.StringIO):
            def isatty(self):
                return False

        class Tty(io.StringIO):
            def isatty(self):
                return True

        with redirect_stdout(io.StringIO()):
            self.assertEqual(checks_cli.main(args, stdin=Pipe("anything\n")), checks_cli.EXIT_REFUSED)
            self.assertEqual(checks_cli.main(args, stdin=Tty("yes\n"), stdout_tty=True), checks_cli.EXIT_REFUSED)
        self.assertFalse(repo.registry.approval_path.exists())
        out = io.StringIO()
        with redirect_stdout(out):
            checks_cli.main(["--checks", str(repo.allow), "--repo", str(repo.root)])
        spec = repo.registry.get("gui-tests")
        from orca_orchestrator.tasks.checks import confirmation_code
        code = confirmation_code(spec, executable_digest(spec)[0])
        with redirect_stdout(io.StringIO()):
            self.assertEqual(checks_cli.main(args, stdin=Tty(code + "\n"), stdout_tty=True), checks_cli.EXIT_OK)
        self.assertIs(approval_status(repo.registry, spec, executable_digest(spec)[0]), ApprovalStatus.APPROVED)


# --- AT-02 · several checks run and recorded -----------------------------------------------


class MultiCheckRunTest(unittest.TestCase):
    def test_verify_and_flow_record_builtin_and_allowlist_checks(self):
        """Pass condition: built-in unit-tests + 3 allowlist checks recorded side by side; exit 0 passed, 1 failed."""

        repo = Repo(self, plan=plan_doc(int=["integration", "unit-tests"]))
        repo.approve()
        report = repo.flow()
        self.assertIs(report.stop.kind, StopKind.DONE, report.stop.message)
        stored = json.loads(repo.results.read_text(encoding="utf-8"))["results"]
        self.assertEqual({(r["task"], r["check"], r["outcome"]) for r in stored}, {
            ("T-GUI", "gui-tests", "passed"), ("T-SUB", "sub-tests", "passed"),
            ("T-INT", "integration", "passed"), ("T-INT", "unit-tests", "passed")})
        builtin = next(r for r in stored if r["check"] == "unit-tests")
        self.assertIn("python -m unittest discover -s tests", builtin["evidence"])
        gui = next(r for r in stored if r["check"] == "gui-tests")
        self.assertIn("Tests 2 passed", gui["evidence"])
        self.assertNotIn(str(repo.tmp), json.dumps(stored))  # no local folder in evidence
        # a failure is recorded as failed and the other results stay
        write(repo.root / "sub" / "src" / "b.case", "FAIL\n")
        run = repo.verify("T-SUB", "sub-tests")
        self.assertEqual((run.result.outcome.value, run.result.exit_code), ("failed", 1))
        self.assertEqual(len(json.loads(repo.results.read_text(encoding="utf-8"))["results"]), 4)

    def test_exit_code_kind_needs_no_tests_folder(self):
        repo = Repo(self)
        shutil.rmtree(repo.root / "tests")
        repo.set_allowlist(dict(integration(id="compile", kind="build", parser="exit_code",
                                            argv=["{python}", "-m", "compileall", "-q", "src"])), integration())
        write(repo.plan, json.dumps(plan_doc(int=["compile"])))
        repo.approve("compile")
        self.assertEqual(repo.verify("T-INT", "compile").result.outcome.value, "passed")


# --- AT-03, AT-04 and C3 · scoped and global isolation, fail-closed inputs -------------------


class ScopeIsolationTest(unittest.TestCase):
    def test_scoped_and_global_staleness(self):
        """Pass condition (AT-03): A input → A and G code_changed, B passed; shared input likewise; undeclared
        shared file → A still passes (declaration not proven) but G is stale and approval is blocked."""

        repo = Repo(self)
        repo.pass_all()
        self.assertEqual({s for s, _ in repo.states().values()}, {CheckState.PASSED})
        write(repo.root / "gui" / "src" / "a.case", "ok, edited\n")
        s = repo.states()
        self.assertEqual(s["gui-tests"], (CheckState.STALE, StaleReason.CODE_CHANGED))
        self.assertEqual(s["integration"], (CheckState.STALE, StaleReason.CODE_CHANGED))
        self.assertEqual(s["sub-tests"], (CheckState.PASSED, None))
        repo.pass_all()
        write(repo.root / "gui" / "package.json", '{"name": "gui", "version": "2"}\n')
        s = repo.states()
        self.assertEqual(s["gui-tests"], (CheckState.STALE, StaleReason.CODE_CHANGED))
        self.assertEqual(s["integration"], (CheckState.STALE, StaleReason.CODE_CHANGED))
        self.assertEqual(s["sub-tests"], (CheckState.PASSED, None))
        repo.pass_all()
        write(repo.root / "common" / "shared.txt", "break\n")  # read by gui/run.py, never declared
        s = repo.states()
        self.assertEqual(s["gui-tests"], (CheckState.PASSED, None))  # the known limit of a declaration
        self.assertEqual(s["integration"], (CheckState.STALE, StaleReason.CODE_CHANGED))
        review = repo.review()
        self.assertFalse(review.approvable)
        self.assertTrue(any(b.kind is BlockKind.TASK and "integration" in b.text for b in review.blockers))
        self.assertEqual(repo.verify("T-GUI", "gui-tests").result.outcome.value, "failed")  # re-run shows it

    def test_ignored_dependency_change_is_seen_only_when_declared(self):
        """C2/C3: deps/ is git-ignored. Undeclared → no digest moves; declared environment_inputs → stale."""

        repo = Repo(self)
        repo.pass_all()
        write(repo.root / "deps" / ".package-lock.json", '{"lockfileVersion": 3, "changed": 1}\n')
        self.assertEqual({s for s, _ in repo.states().values()}, {CheckState.PASSED})
        repo.set_allowlist(scoped("gui-tests", "gui", environment_inputs=["deps/.package-lock.json"]),
                           scoped("sub-tests", "sub"), integration())
        repo.pass_all()
        write(repo.root / "deps" / ".package-lock.json", '{"lockfileVersion": 3, "changed": 2}\n')
        self.assertEqual(repo.states()["gui-tests"], (CheckState.STALE, StaleReason.CHANGED))
        (repo.root / "deps" / ".package-lock.json").unlink()
        self.assertEqual(repo.states()["gui-tests"], (CheckState.STALE, StaleReason.SOURCE_UNKNOWN))
        with self.assertRaises(VerificationSetupError) as caught:
            repo.verify("T-GUI", "gui-tests")
        self.assertIn("실행 환경 입력이 없음", caught.exception.message)

    def test_unprovable_inputs_are_source_unknown(self):
        """Pass condition (AT-04): missing, ignored-only, aliased or linked inputs → source_unknown, run refused."""

        repo = Repo(self)
        repo.pass_all()
        cases = []
        cases.append(("missing", scoped("gui-tests", "gui", inputs=["gui/nope"])))
        cases.append(("ignored only", scoped("gui-tests", "gui", inputs=["deps"])))
        if os.name == "nt":
            cases.append(("case alias", scoped("gui-tests", "gui", inputs=["gui/SRC"])))
        for label, entry in cases:
            with self.subTest(label):
                repo.set_allowlist(entry, scoped("sub-tests", "sub"), integration())
                state = repo.states()["gui-tests"]
                self.assertEqual(state[0], CheckState.STALE)
                self.assertIn(state[1], (StaleReason.SOURCE_UNKNOWN, StaleReason.CHANGED))
                context = read_context(repo.registry, repo.root, tool_files(repo.plan, repo.results))
                self.assertIsNone(context.source("gui-tests").digest, label)
        outside = repo.tmp / "outside"
        write(outside / "x.case", "ok\n")
        link = repo.root / "gui" / "src" / "linked"
        try:
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(outside), str(link))
            else:
                os.symlink(outside, link)
        except OSError as exc:  # pragma: no cover - platform without link permission
            self.skipTest(f"cannot create a link here: {exc}")
        repo.set_allowlist(scoped("gui-tests", "gui"), scoped("sub-tests", "sub"), integration())
        context = read_context(repo.registry, repo.root, tool_files(repo.plan, repo.results))
        self.assertIsNone(context.source("gui-tests").digest)
        self.assertIn("링크", context.source("gui-tests").error)
        with self.assertRaises(VerificationSetupError):
            repo.verify("T-GUI", "gui-tests")


# --- C4 · final approval needs a current Global pass ------------------------------------


class GlobalGateTest(unittest.TestCase):
    def test_scoped_without_required_global_blocks_approval(self):
        repo = Repo(self, required=())
        repo.pass_all()
        review = repo.review()
        self.assertFalse(review.approvable)
        self.assertTrue(any("required_global" in b.text for b in review.blockers))
        with self.assertRaises(DecisionRefused):
            record_decision(repo.plan, repo.results, Decision.APPROVED, repo=repo.root, checks=repo.registry,
                            confirm_unlinked=True)

    def test_required_global_missing_from_plan_blocks_approval(self):
        repo = Repo(self, plan=plan_doc(int=["unit-tests"]))
        repo.approve()
        repo.verify("T-GUI", "gui-tests")
        repo.verify("T-SUB", "sub-tests")
        repo.verify("T-INT", "unit-tests")
        review = repo.review()
        self.assertTrue(review.progress.all_verified)  # every plan check passed, including the built-in one
        self.assertFalse(review.approvable)  # unit-tests is not a Global check over everything
        self.assertTrue(any("필수 Global 검증 integration이(가) 작업 정의에 없음" in b.text for b in review.blockers))

    def test_current_global_pass_allows_approval_and_later_changes_reapprove(self):
        """Pass condition (AT-05): approval with a current Global pass; an allowlist edit → changed, REAPPROVE,
        and approving with the earlier ReviewBasis is refused."""

        repo = Repo(self)
        repo.pass_all()
        review = repo.review()
        self.assertTrue(review.approvable, [b.text for b in review.blockers])
        basis = review_basis(review)
        record_decision(repo.plan, repo.results, Decision.APPROVED, repo=repo.root, checks=repo.registry,
                        confirm_unlinked=True, expected=basis)
        self.assertIs(repo.review().state, ApprovalState.APPROVED)
        repo.set_allowlist(scoped("gui-tests", "gui", env_set={"NO_COLOR": "1"}), scoped("sub-tests", "sub"),
                           integration())
        review = repo.review()
        self.assertEqual(repo.states()["gui-tests"], (CheckState.STALE, StaleReason.CHANGED))
        self.assertIs(review.state, ApprovalState.REAPPROVE)
        with self.assertRaises(DecisionRefused) as caught:
            record_decision(repo.plan, repo.results, Decision.APPROVED, repo=repo.root, checks=repo.registry,
                            confirm_unlinked=True, expected=basis)
        self.assertIn("검증 결과", caught.exception.message)

    def test_without_checks_the_builtin_contract_is_unchanged(self):
        """Without --checks an allowlist result never counts: it is judged by the built-in digest (changed)."""

        repo = Repo(self)
        repo.pass_all()
        states = repo.states(registry=None)
        self.assertEqual(states["gui-tests"], (CheckState.STALE, StaleReason.CHANGED))


# --- C2 · environment identity ---------------------------------------------------------


class EnvironmentIdentityTest(unittest.TestCase):
    def test_allowed_variable_and_script_content_are_part_of_the_check(self):
        repo = Repo(self)
        repo.set_allowlist(scoped("gui-tests", "gui", env_allow=["ORCA_D6_MODE"]), scoped("sub-tests", "sub"),
                           integration())
        with mock.patch.dict(os.environ, {"ORCA_D6_MODE": "one"}):
            repo.pass_all()
            self.assertEqual(repo.states()["gui-tests"], (CheckState.PASSED, None))
        with mock.patch.dict(os.environ, {"ORCA_D6_MODE": "two"}):
            self.assertEqual(repo.states()["gui-tests"], (CheckState.STALE, StaleReason.CHANGED))
        # an argv file replaced at the same path (outside any scoped input): global check over a tool script
        tool = repo.root / "tools" / "check.py"
        write(tool, "print('Ran 1 test in 0.0s')\nprint('OK')\n")
        repo.set_allowlist(scoped("gui-tests", "gui"), scoped("sub-tests", "sub"),
                           integration(argv=["{python}", "tools/check.py"]))
        repo.git("add", "-A")
        repo.pass_all()
        before = repo.review().code.checks.current["integration"].identity.digest
        write(tool, "print('Ran 1 test in 0.0s')\nprint('OK')  # replaced\n")
        after = repo.review().code.checks.current["integration"].identity.digest
        self.assertNotEqual(before, after)
        self.assertEqual(repo.states()["integration"][0], CheckState.STALE)

    def test_no_environment_value_is_stored(self):
        repo = Repo(self)
        with mock.patch.dict(os.environ, {CANARY_NAME: CANARY, "ORCA_D6_MODE": "secret-mode-value"}):
            repo.set_allowlist(scoped("gui-tests", "gui", env_allow=["ORCA_D6_MODE"]), scoped("sub-tests", "sub"),
                               integration())
            repo.pass_all()
            files = [repo.results, handoff_path(repo.results), repo.registry.approval_path]
            for f in files:
                text = f.read_text(encoding="utf-8")
                self.assertNotIn(CANARY, text, f.name)
                self.assertNotIn("secret-mode-value", text, f.name)


# --- AT-06, C5 · changes during and right after the run -----------------------------------


class ToctouTest(unittest.TestCase):
    def assert_not_recorded(self, repo, exc_type, **kw):
        before = repo.stored()
        with self.assertRaises(exc_type) as caught:
            repo.verify("T-GUI", "gui-tests", **kw)
        self.assertEqual(repo.stored(), before)
        return caught.exception.message

    def test_input_allowlist_approval_and_plan_changes_during_run(self):
        """Pass condition: each change made while the check runs → nothing recorded, results file byte-identical."""

        repo = Repo(self)
        repo.approve()
        edits = {
            "input": lambda: write(repo.root / "gui" / "src" / "a.case", "ok2\n"),
            "allowlist": lambda: repo.set_allowlist(scoped("gui-tests", "gui", timeout=30), scoped("sub-tests", "sub"),
                                                    integration()),
            "approval revoked": lambda: repo.registry.approval_path.unlink(),
        }
        for label, edit in edits.items():
            with self.subTest(label):
                message = self.assert_not_recorded(repo, VerificationNotCompleted, check_runner_factory=SpyFactory(after=edit))
                self.assertIn("검증하는 동안", message)
                repo.set_allowlist(scoped("gui-tests", "gui"), scoped("sub-tests", "sub"), integration())
                repo.approve()

        def plan_edit():
            doc = plan_doc()
            doc["tasks"][0]["checks"][0]["description"] = "바뀐 설명"
            write(repo.plan, json.dumps(doc, ensure_ascii=False))
        message = self.assert_not_recorded(repo, VerificationNotRecorded, check_runner_factory=SpyFactory(after=plan_edit))
        self.assertIn("작업 정의", message)

    def test_input_changed_right_before_save(self):
        """Pass condition: an edit after the post-run check but before the locked save → not recorded."""

        repo = Repo(self)
        repo.approve()
        real = verification_module.save_result

        def save(*args, **kw):
            write(repo.root / "gui" / "src" / "b.case", "late edit\n")
            return real(*args, **kw)

        with mock.patch.object(verification_module, "save_result", save):
            message = self.assert_not_recorded(repo, VerificationNotRecorded)
        self.assertIn("저장 직전 확인", message)

    def test_reverted_edit_during_run_is_outside_the_guarantee(self):
        """Guarantee boundary (documented, not a defence): an edit reverted before the post-run check (ABA) is
        not detected; the run is recorded because before, after and save-time digests are equal."""

        repo = Repo(self)
        repo.approve()
        path = repo.root / "gui" / "src" / "a.case"
        original = path.read_text(encoding="utf-8")

        def aba():
            write(path, "changed\n")
            write(path, original)
        run = repo.verify("T-GUI", "gui-tests", check_runner_factory=SpyFactory(before=aba))
        self.assertEqual(run.result.outcome.value, "passed")


# --- AT-07 · timeout, process tree, CHECK_RUN ------------------------------------------------


HANG = r'''import subprocess, sys, time, pathlib
g = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
pathlib.Path(sys.argv[1]).write_text(str(g.pid))
time.sleep(120)
'''

LEAVE = r'''import subprocess, sys, pathlib
g = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
pathlib.Path(sys.argv[1]).write_text(str(g.pid))
print("Ran 1 test in 0.0s", file=sys.stderr); print("OK", file=sys.stderr)
'''


class ProcessTreeTest(unittest.TestCase):
    def setup_script(self, body):
        repo = Repo(self)
        pidfile = repo.tmp / "grandchild.pid"
        write(repo.root / "tools" / "tree.py", body)
        repo.git("add", "-A")
        repo.set_allowlist(scoped("gui-tests", "gui"), scoped("sub-tests", "sub"),
                           integration(argv=["{python}", "tools/tree.py", str(pidfile)]))
        repo.approve()
        return repo, pidfile

    def assert_check_run(self, repo):
        attempts, error = read_attempts(repo.results)
        self.assertIsNone(error)
        self.assertIs(attempts[-1].runs[-1].end, RunEnd.UNKNOWN)
        view = inspect(repo.plan, repo.results, repo.root, repo.registry)
        from orca_orchestrator.tasks.flow import resume_view
        self.assertIs(resume_view(repo.plan, repo.results, view).blocking.state, ResumeState.CHECK_RUN)
        with self.assertRaises(ClaimRefused):
            repo.verify("T-INT", "integration")
        review = repo.review()
        self.assertTrue(any(b.kind is BlockKind.RUN for b in review.blockers))

    def test_timeout_kills_child_and_grandchild_and_records_unknown(self):
        """Pass condition: child and grandchild gone, nothing recorded, handoff end unknown → CHECK_RUN."""

        repo, pidfile = self.setup_script(HANG)
        before = repo.stored()
        started = time.monotonic()
        with self.assertRaises(VerificationTimedOut) as caught:
            repo.verify("T-INT", "integration", timeout=3)
        self.assertLess(time.monotonic() - started, 30)
        self.assertIn("종료 미확인", caught.exception.message)
        self.assertFalse(alive(int(pidfile.read_text())))
        self.assertEqual(repo.stored(), before)
        self.assert_check_run(repo)

    def test_descendant_left_after_main_exit_is_killed_and_not_recorded(self):
        repo, pidfile = self.setup_script(LEAVE)
        with self.assertRaises(VerificationTimedOut) as caught:
            repo.verify("T-INT", "integration")
        self.assertIn("하위 프로세스가 남아", caught.exception.message)
        self.assertFalse(alive(int(pidfile.read_text())))
        self.assertFalse(repo.results.exists())
        self.assert_check_run(repo)


@unittest.skipUnless(os.name == "nt", "Windows descendant tracking")
class DescendantTrackingTest(unittest.TestCase):
    """Counterexample from the real Core run: csrss.exe (started at boot, not openable) named as parent a
    pid that one of the suite's 1425 short-lived processes later reused; tracking became "incomplete" and a
    clean run was refused as leftover. Pass condition: an older process naming a member's id is ignored
    without being opened; a newer one that cannot be held still makes tracking incomplete."""

    def test_older_process_naming_a_member_id_is_not_a_child(self):
        from orca_orchestrator.tasks.check_runner import _Descendants

        member = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
        self.addCleanup(member.wait)
        self.addCleanup(member.kill)
        tracker = _Descendants(member.pid)
        self.addCleanup(tracker.close)
        created = tracker.members[member.pid][1]
        csrss = next(pid for pid, _, _ in tracker.processes() if pid not in (0, 4) and pid != member.pid
                     and subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FI", "IMAGENAME eq csrss.exe",
                                         "/NH"], capture_output=True, text=True).stdout.count("csrss"))
        with mock.patch.object(tracker, "processes", return_value=[(csrss, member.pid, created - 10_000_000)]):
            tracker.scan()
        self.assertTrue(tracker.complete)
        self.assertNotIn(csrss, tracker.members)
        with mock.patch.object(tracker, "processes", return_value=[(csrss, member.pid, created + 1)]):
            tracker.scan()  # claims to be newer than the member: a real child it cannot hold
        self.assertFalse(tracker.complete)

    def test_exited_member_ids_are_released_at_once(self):
        """Counterexample from the real Core run: test_console asserts os.kill(pid, 0) fails once a stopped
        process is gone; a handle kept by the tracker kept the id alive inside the check. Pass condition:
        right after a member is killed and reaped by its parent, its id no longer opens; a process created
        later that names the reused id is not taken as a child."""

        from orca_orchestrator.tasks.check_runner import _Descendants

        member = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        tracker = _Descendants(member.pid)
        self.addCleanup(tracker.close)
        created = tracker.members[member.pid][1]
        member.kill()
        member.wait()
        member._handle.Close()
        deadline = time.monotonic() + 2
        while member.pid in tracker.members and time.monotonic() < deadline:
            time.sleep(0.001)
        with self.assertRaises(OSError):
            os.kill(member.pid, 0)
        (start, end), = tracker.exited[member.pid]
        self.assertEqual(start, created)
        self.assertIsNone(tracker._is_child(end + 1, member.pid))  # a later owner's child
        self.assertEqual(tracker._is_child(end - 1, member.pid), created)


# --- AT-08 and C6 · output limit, zero tests, canary ------------------------------------------


class ResultSemanticsTest(unittest.TestCase):
    def run_script(self, body, entry_extra=None, **kw):
        repo = Repo(self)
        write(repo.root / "tools" / "out.py", body)
        repo.git("add", "-A")
        repo.set_allowlist(scoped("gui-tests", "gui"), scoped("sub-tests", "sub"),
                           integration(argv=["{python}", "tools/out.py"], **(entry_extra or {})))
        repo.approve()
        return repo

    def test_zero_tests_and_missing_counts_never_pass(self):
        bodies = {
            "unittest zero": ("import sys\nprint('Ran 0 tests in 0.0s', file=sys.stderr)\nprint('NO TESTS RAN', file=sys.stderr)\n", {}),
            "unittest no summary": ("print('all good')\n", {}),
            "count zero": ("print('Tests 0 passed')\n", {"parser": "count", "count_pattern": COUNT}),
            "count missing": ("print('done')\n", {"parser": "count", "count_pattern": COUNT}),
        }
        for label, (body, extra) in bodies.items():
            with self.subTest(label):
                repo = self.run_script(body, extra)
                with self.assertRaises(VerificationNotCompleted):
                    repo.verify("T-INT", "integration")
                self.assertFalse(repo.results.exists())

    def test_large_output_is_cut_and_never_promoted_to_pass(self):
        """Pass condition (AT-08): 5 MiB output → at most max_output_bytes kept; exit 0 not recorded, exit 1 failed."""

        body = "import sys\nsys.stdout.write('x' * (5 * 1024 * 1024))\nprint()\nprint('Ran 3 tests in 0.1s', file=sys.stderr)\nprint('OK', file=sys.stderr)\n"
        repo = self.run_script(body, {"max_output_bytes": 64 * 1024})
        with self.assertRaises(VerificationNotCompleted) as caught:
            repo.verify("T-INT", "integration")
        self.assertIn("출력이 상한을 넘어", caught.exception.message)
        self.assertFalse(repo.results.exists())
        repo = self.run_script(body + "sys.exit(1)\n", {"max_output_bytes": 64 * 1024})
        run = repo.verify("T-INT", "integration")
        self.assertEqual(run.result.outcome.value, "failed")
        self.assertLessEqual(len(run.output.stdout.encode()), 64 * 1024)
        self.assertIn("출력 일부 생략", run.result.evidence)

    def test_canary_never_reaches_results_snapshot_or_cli(self):
        body = f"import sys\nprint('Ran 1 test in 0.0s {CANARY}', file=sys.stderr)\nprint('FAILED {CANARY}', file=sys.stderr)\nsys.exit(1)\n"
        with mock.patch.dict(os.environ, {CANARY_NAME: CANARY}):
            repo = self.run_script(body + "")
            env_dump = repo.tmp / "env.json"
            write(repo.root / "tools" / "env.py", f"import json, os\nopen({str(env_dump)!r}, 'w').write(json.dumps(sorted(os.environ)))\nprint('Tests 1 passed')\n")
            out = io.StringIO()
            with redirect_stdout(out):
                code = verify_cli.main(["--tasks", str(repo.plan), "--results", str(repo.results), "--task", "T-INT",
                                        "--check", "integration", "--repo", str(repo.root), "--checks", str(repo.allow)])
            self.assertEqual(code, verify_cli.EXIT_FAILED)
            board = FileTaskSource(repo.plan, repo.results, repo.root, repo.allow).load()
            from orca_orchestrator.tui.demo import demo_adapter
            from orca_orchestrator.tui.snapshot import collect_snapshot
            snap = collect_snapshot(demo_adapter("connected")[0], DispatchGuard(),
                                    tasks=FileTaskSource(repo.plan, repo.results, repo.root, repo.allow))
            document = json.dumps(snapshot_document(snap), ensure_ascii=False)
            for name, text in (("cli", out.getvalue()), ("results", repo.results.read_text(encoding="utf-8")),
                               ("handoff", handoff_path(repo.results).read_text(encoding="utf-8")),
                               ("snapshot", document)):
                self.assertNotIn(CANARY, text, name)
            self.assertIn("***", repo.results.read_text(encoding="utf-8"))
            self.assertIsNotNone(board.review)
            # the child never receives the variable at all
            repo.set_allowlist(scoped("gui-tests", "gui"), scoped("sub-tests", "sub"),
                               integration(argv=["{python}", "tools/env.py"], parser="count", count_pattern=COUNT))
            repo.git("add", "-A")
            repo.approve("integration")
            repo.verify("T-INT", "integration")
            self.assertNotIn(CANARY_NAME, json.loads(env_dump.read_text()))


# --- AT-09, AT-10 · compatibility, TUI and Worker boundary ---------------------------------


class CompatibilityTest(unittest.TestCase):
    def test_builtin_unit_tests_keep_their_runner_and_digests(self):
        """Pass condition: without --checks, verify uses TrackedSubprocessRunner and the built-in digests."""

        self.assertIs(verify.__kwdefaults__["runner_factory"], TrackedSubprocessRunner)
        repo = Repo(self, plan=plan_doc(int=["unit-tests"]))
        legacy = verify(repo.plan, repo.results, "T-INT", "unit-tests", repo=repo.root, timeout=60)
        with_checks = verify(repo.plan, repo.results, "T-INT", "unit-tests", repo=repo.root, timeout=60,
                             checks=repo.registry)
        self.assertEqual((legacy.result.check_digest, legacy.result.source_digest),
                         (with_checks.result.check_digest, with_checks.result.source_digest))
        self.assertEqual(legacy.command.display, "python -m unittest discover -s tests")

    def test_tui_plan_shows_exact_command_and_runs_nothing_before_confirmation(self):
        try:
            from orca_orchestrator.console.bridge import Console, Target
        except ImportError as exc:  # pragma: no cover - textual-less environment
            self.skipTest(f"console unavailable: {exc}")
        from orca_orchestrator.tui.demo import demo_adapter
        from orca_orchestrator.tui.snapshot import collect_snapshot

        repo = Repo(self)
        repo.approve()
        source = FileTaskSource(repo.plan, repo.results, repo.root, repo.allow)
        snap = collect_snapshot(demo_adapter("connected")[0], DispatchGuard(), tasks=source)
        spy = SpyFactory()
        console = Console(Target(plan=repo.plan, results=repo.results, repo=repo.root, checks=repo.allow),
                          lambda: snap)
        self.assertTrue(console.verify_availability(snap, "T-GUI").enabled)
        plan = console.verify_plan(snap, "T-GUI")
        text = "\n".join((plan.command, *plan.detail))
        from orca_orchestrator.tasks.checks import executable_path
        exe = str(executable_path(repo.registry.get("gui-tests")))  # the interpreter file that is hashed and run
        quoted = subprocess.list2cmdline([exe]) if os.name == "nt" else exe
        self.assertIn(f"argv        {quoted} run.py", text)
        self.assertIn("run.py", text)
        self.assertIn("실행 폴더    gui", text)
        self.assertIn("local · test", text)
        self.assertIn("scoped", text)
        self.assertIn("gui/src, gui/package.json, gui/run.py", text)
        self.assertEqual(spy.started, 0)
        self.assertFalse(repo.results.exists())
        # the Worker dispatch gate is the same with and without the allowlist
        plain = collect_snapshot(demo_adapter("connected")[0], DispatchGuard(),
                                 tasks=FileTaskSource(repo.plan, repo.results, repo.root))
        self.assertEqual(snap.decisions, plain.decisions)
        from orca_orchestrator.orca.dispatch import Outcome
        self.assertTrue(snap.decisions)
        self.assertTrue(all(d.outcome is not Outcome.ALLOWED for d in snap.decisions.values()))


if __name__ == "__main__":
    unittest.main()
