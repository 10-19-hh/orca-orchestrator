"""Independent regression verification for test fixture isolation, cache safety, and Windows cleanup.

Covers the 12 fixture-isolation verification scenarios:
1. Environment comparison before and during Env creation
2. Environment comparison after cleanup completes
3. Cleanup guarantee when an exception occurs during setUp / fixture initialization
4. Cleanup guarantee when an exception occurs mid-test
5. Repeated creation of the same fixture within a single test
6. Sequential execution of heterogeneous fixtures (Env, ChecksEnv, ReviewRepo, MultiCheckRepo)
7. Order independence across forward, reversed, and rotated test permutations
8. Repeated execution in separate fresh Python processes (including process-cache cleanup)
9. Parallel execution across threads (barrier cache-miss race) and separate processes
10. Git template cache key completeness, non-pollution, and corrupted-entry self-healing
11. Temporary directory cleanup including Windows read-only Git pack/object files
12. Windows cold-vs-warm Git initialization timing comparison
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from support import (
    GIT_CACHE_ENV,
    ROOT,
    cached_git_templates,
    clear_git_cache,
    current_git_cache_dir,
    direct_git_context,
    first_commit,
    isolated_git_cache,
    managed_temp_dir,
    prefer_direct_git,
    resolve_direct_git_dir,
    rmtree_force,
    temp_dir,
)
from test_loop import Env, git
from test_loop_checks import ChecksEnv
from test_multi_check_d6 import Repo as MultiCheckRepoFactory
from test_review import Repo as ReviewRepoFactory


def _child_python_env(**extra: str) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "src"), str(ROOT / "tests")])
    env["PYTHONUTF8"] = "1"
    env.pop(GIT_CACHE_ENV, None)
    env.update(extra)
    return env


def _run_probe(code: str, **extra_env: str) -> dict:
    proc = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=_child_python_env(**extra_env),
        timeout=180,
    )
    if proc.returncode != 0:
        raise AssertionError(f"probe failed (exit={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    lines = [line for line in proc.stdout.splitlines() if line.startswith("PROBE_JSON:")]
    if not lines:
        raise AssertionError(f"missing PROBE_JSON line:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    return json.loads(lines[-1].removeprefix("PROBE_JSON:"))


class FixtureIsolationVerificationTest(unittest.TestCase):
    """Covers scenarios 1 through 12 for shared-state isolation and Git template caching."""

    def test_01_env_comparison_before_and_during_creation(self) -> None:
        """Scenario 1: Compare environment, cwd, sys.path, and sys.modules before vs during Env(self)."""
        direct = resolve_direct_git_dir()
        env_before = dict(os.environ)
        non_path_before = {k: v for k, v in env_before.items() if k.upper() != "PATH"}
        cwd_before = os.getcwd()
        sys_path_before = list(sys.path)
        modules_before = set(sys.modules)

        env = Env(self, behaviours=[{}])

        self.assertEqual(os.getcwd(), cwd_before)
        self.assertEqual(list(sys.path), sys_path_before)
        self.assertTrue(modules_before.issubset(set(sys.modules)))
        non_path_during = {k: v for k, v in os.environ.items() if k.upper() != "PATH"}
        self.assertEqual(non_path_during, non_path_before)
        self.assertTrue((env.repo / ".git" / "HEAD").is_file())

        if direct is not None:
            first_entry = os.environ.get("PATH", "").split(os.pathsep, 1)[0]
            self.assertEqual(
                os.path.normcase(os.path.normpath(first_entry)),
                os.path.normcase(os.path.normpath(str(direct))),
            )
            resolved_git = shutil.which("git")
            self.assertIsNotNone(resolved_git)
            self.assertEqual(
                os.path.normcase(os.path.normpath(str(Path(resolved_git).parent))),
                os.path.normcase(os.path.normpath(str(direct))),
            )
        else:
            self.assertEqual(os.environ.get("PATH"), env_before.get("PATH"))

    def test_02_env_comparison_after_cleanup(self) -> None:
        """Scenario 2: Full environment, PATH, cwd, sys.path, and temp-folder parity after cleanup."""
        report = _run_probe(
            """
            import json, os, sys, unittest
            from test_loop import Env
            from test_loop_checks import ChecksEnv
            from test_review import Repo as ReviewRepo
            from test_multi_check_d6 import Repo as D6Repo

            records = {}

            class InnerCase(unittest.TestCase):
                def test_all_fixtures(self):
                    e1 = Env(self, behaviours=[{}])
                    e2 = ChecksEnv(self, behaviours=[{}])
                    r1 = ReviewRepo(self)
                    r2 = D6Repo(self)
                    os.environ["ORCA_TRANSIENT_MARKER"] = "present-only-in-test"
                    records["during_has_marker"] = ("ORCA_TRANSIENT_MARKER" in os.environ)
                    records["paths"] = [str(e1.root), str(e2.root), str(r1.base_dir), str(r2.tmp)]

            before_env = dict(os.environ)
            before_cwd = os.getcwd()
            before_sys_path = list(sys.path)

            suite = unittest.defaultTestLoader.loadTestsFromTestCase(InnerCase)
            result = unittest.TestResult()
            suite.run(result)

            after_env = dict(os.environ)
            payload = {
                "was_successful": result.wasSuccessful(),
                "tests_run": result.testsRun,
                "during_has_marker": records.get("during_has_marker", False),
                "env_restored": before_env == after_env,
                "cwd_restored": before_cwd == os.getcwd(),
                "sys_path_restored": before_sys_path == list(sys.path),
                "surviving_paths": [p for p in records["paths"] if os.path.exists(p)],
            }
            print("PROBE_JSON:" + json.dumps(payload))
            """
        )
        self.assertTrue(report["was_successful"])
        self.assertEqual(report["tests_run"], 1)
        self.assertTrue(report["during_has_marker"])
        self.assertTrue(report["env_restored"])
        self.assertTrue(report["cwd_restored"])
        self.assertTrue(report["sys_path_restored"])
        self.assertEqual(report["surviving_paths"], [])

    def test_03_cleanup_guaranteed_on_setup_exception(self) -> None:
        """Scenario 3: Exception inside setUp or mid-fixture initialization still restores all state."""
        report = _run_probe(
            """
            import json, os, unittest
            from support import cached_git_templates, first_commit, isolated_git_cache, prefer_direct_git, temp_dir
            from test_loop import Env
            from test_multi_check_d6 import Repo as D6Repo

            created = []
            state = {"body_ran": False}

            with isolated_git_cache() as cache_root:
                class FailingSetUpCase(unittest.TestCase):
                    def setUp(self):
                        env = Env(self, behaviours=[{}])
                        d6 = D6Repo(self)
                        partial = temp_dir(self, prefix="orca-partial-")
                        repo = partial / "repo"
                        repo.mkdir()
                        (repo / "a.txt").write_text("hello\\n", encoding="utf-8")
                        created.extend([str(env.root), str(d6.tmp), str(partial)])
                        os.environ["ORCA_SETUP_FAILURE_VAR"] = "1"

                        def broken_build():
                            raise RuntimeError("simulated git init failure in setUp")

                        first_commit(repo, lambda *a: None, broken_build, cache_dir=cache_root)

                    def test_never_reached(self):
                        state["body_ran"] = True

                before_env = dict(os.environ)
                before_cwd = os.getcwd()
                suite = unittest.defaultTestLoader.loadTestsFromTestCase(FailingSetUpCase)
                result = unittest.TestResult()
                suite.run(result)
                stage_leftovers = [p.name for p in cache_root.iterdir() if p.name.startswith(".stage-")] if cache_root.exists() else []
                templates_count = len(cached_git_templates(cache_root))

                payload = {
                    "errors": len(result.errors),
                    "body_ran": state["body_ran"],
                    "env_restored": before_env == dict(os.environ),
                    "cwd_restored": before_cwd == os.getcwd(),
                    "surviving_dirs": [p for p in created if os.path.exists(p)],
                    "stage_leftovers": stage_leftovers,
                    "templates_count": templates_count,
                }
            print("PROBE_JSON:" + json.dumps(payload))
            """
        )
        self.assertEqual(report["errors"], 1)
        self.assertFalse(report["body_ran"])
        self.assertTrue(report["env_restored"])
        self.assertTrue(report["cwd_restored"])
        self.assertEqual(report["surviving_dirs"], [])
        self.assertEqual(report["stage_leftovers"], [])
        self.assertEqual(report["templates_count"], 2)  # Env and D6Repo cached; broken_build was not cached

    def test_04_cleanup_guaranteed_on_test_body_exception(self) -> None:
        """Scenario 4: Unhandled exception mid-test restores PATH, cwd, patches, and deletes temp dirs."""
        report = _run_probe(
            """
            import json, os, unittest
            from unittest import mock
            from orca_orchestrator.loop import __main__ as loop_cli
            from test_loop_checks import ChecksEnv

            seen = {}

            class MidTestFailureCase(unittest.TestCase):
                def test_1_explodes_after_mutating_env_and_cwd(self):
                    env = ChecksEnv(self, behaviours=[{}])
                    seen["checks_root"] = str(env.root)
                    os.environ["ORCA_MID_TEST_SECRET"] = "boom"
                    cwd = os.getcwd()
                    self.addCleanup(os.chdir, cwd)
                    os.chdir(env.repo)
                    self.enterContext(mock.patch.object(loop_cli, "make_loop", lambda *a, **k: "patched"))
                    raise RuntimeError("boom during test execution")

                def test_2_healthy_followup(self):
                    seen["followup_has_secret"] = ("ORCA_MID_TEST_SECRET" in os.environ)
                    seen["followup_make_loop_restored"] = (loop_cli.make_loop.__name__ == "make_loop")

            before_env = dict(os.environ)
            before_cwd = os.getcwd()
            orig_make_loop = loop_cli.make_loop

            suite = unittest.TestSuite([
                MidTestFailureCase("test_1_explodes_after_mutating_env_and_cwd"),
                MidTestFailureCase("test_2_healthy_followup"),
            ])
            result = unittest.TestResult()
            suite.run(result)

            payload = {
                "tests_run": result.testsRun,
                "errors": len(result.errors),
                "failures": len(result.failures),
                "env_restored": before_env == dict(os.environ),
                "cwd_restored": before_cwd == os.getcwd(),
                "make_loop_restored": loop_cli.make_loop is orig_make_loop,
                "checks_root_exists": os.path.exists(seen["checks_root"]),
                "followup_has_secret": seen["followup_has_secret"],
                "followup_make_loop_restored": seen["followup_make_loop_restored"],
            }
            print("PROBE_JSON:" + json.dumps(payload))
            """
        )
        self.assertEqual(report["tests_run"], 2)
        self.assertEqual(report["errors"], 1)
        self.assertEqual(report["failures"], 0)
        self.assertTrue(report["env_restored"])
        self.assertTrue(report["cwd_restored"])
        self.assertTrue(report["make_loop_restored"])
        self.assertFalse(report["checks_root_exists"])
        self.assertFalse(report["followup_has_secret"])
        self.assertTrue(report["followup_make_loop_restored"])

    def test_05_repeated_same_fixture_creation(self) -> None:
        """Scenario 5: Creating Env(self) repeatedly in one test does not bloat PATH or cross-link repos."""
        cache_dir = self.enterContext(isolated_git_cache())
        envs = []
        path_snapshots = []
        for idx in range(5):
            env = Env(self, behaviours=[{}])
            envs.append(env)
            path_snapshots.append(os.environ.get("PATH", ""))
            (env.repo / "src" / f"only_{idx}.py").write_text(f"VALUE = {idx}\n", encoding="utf-8")

        self.assertEqual(len({env.root for env in envs}), 5)
        # PATH must remain identical from the 1st Env(self) call through the 5th (no duplicate prefix bloat)
        self.assertEqual(len(set(path_snapshots)), 1)
        self.assertEqual(len(cached_git_templates(cache_dir)), 1)

        for idx, env in enumerate(envs):
            own_files = sorted(p.name for p in (env.repo / "src").glob("only_*.py"))
            self.assertEqual(own_files, [f"only_{idx}.py"])

    def test_06_different_fixtures_sequential_execution(self) -> None:
        """Scenario 6: Sequential creation and execution of Env, ChecksEnv, ReviewRepo, and MultiCheckRepo."""
        cache_dir = self.enterContext(isolated_git_cache())
        loop_env = Env(self, behaviours=[{}])
        st1 = loop_env.start()
        self.assertEqual(st1.task, "T-1")

        checks_env = ChecksEnv(self, behaviours=[{}])
        st2 = checks_env.start()
        self.assertEqual(st2.task, "T-1")

        rev_repo = ReviewRepoFactory(self)
        rev_repo.verify_all()
        self.assertTrue(rev_repo.review().approvable)

        d6_repo = MultiCheckRepoFactory(self)
        self.assertTrue((d6_repo.root / "gui" / "run.py").is_file())
        self.assertTrue((d6_repo.root / "sub" / "run.py").is_file())

        # LoopEnv/ChecksLoopEnv share the base Env commit; ReviewRepo and MultiCheckRepo each have their own.
        self.assertEqual(len(cached_git_templates(cache_dir)), 3)

    def test_07_order_independence_across_permutations(self) -> None:
        """Scenario 7: Running heterogeneous fixture tests in different orders yields identical outcomes."""
        probe_script = """
        import json, os, sys, unittest
        from test_loop import Env, git
        from test_loop_checks import ChecksEnv
        from test_review import Repo as ReviewRepo
        from test_multi_check_d6 import Repo as D6Repo

        order = sys.argv[1].split(",")
        outcomes = {}

        class PermutationSuite(unittest.TestCase):
            def case_a_loop(self):
                env = Env(self, behaviours=[{}])
                st = env.start()
                outcomes["a"] = (st.phase.value, sorted(p.relative_to(env.repo).as_posix() for p in env.repo.rglob("*.py")))

            def case_b_checks(self):
                env = ChecksEnv(self, behaviours=[{}])
                st = env.start()
                outcomes["b"] = (st.phase.value, env.approval.is_file())

            def case_c_review(self):
                repo = ReviewRepo(self)
                repo.verify_all()
                outcomes["c"] = (repo.review().approvable, git(repo.root, "tag", "-l"))

            def case_d_d6(self):
                repo = D6Repo(self)
                outcomes["d"] = (git(repo.root, "tag", "-l"), (repo.root / "common" / "shared.txt").read_text(encoding="utf-8").strip())

        before_env = dict(os.environ)
        suite = unittest.TestSuite([PermutationSuite(name) for name in order])
        res = unittest.TestResult()
        suite.run(res)
        print("PROBE_JSON:" + json.dumps({
            "ok": res.wasSuccessful(),
            "outcomes": outcomes,
            "env_unchanged": before_env == dict(os.environ),
        }, sort_keys=True))
        """
        names = ["case_a_loop", "case_b_checks", "case_c_review", "case_d_d6"]
        permutations = [
            names,
            list(reversed(names)),
            ["case_c_review", "case_a_loop", "case_d_d6", "case_b_checks"],
            ["case_d_d6", "case_b_checks", "case_c_review", "case_a_loop"],
        ]
        results = []
        for perm in permutations:
            proc = subprocess.run(
                [sys.executable, "-c", textwrap.dedent(probe_script), ",".join(perm)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=_child_python_env(),
                timeout=180,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            line = [ln for ln in proc.stdout.splitlines() if ln.startswith("PROBE_JSON:")][-1]
            data = json.loads(line.removeprefix("PROBE_JSON:"))
            self.assertTrue(data["ok"])
            self.assertTrue(data["env_unchanged"])
            results.append(data["outcomes"])

        for outcome in results[1:]:
            self.assertEqual(outcome, results[0])

    def test_08_repeated_separate_process_execution(self) -> None:
        """Scenario 8: Separate processes run deterministically and remove their process-scoped Git cache on exit."""
        script = """
        import json, os, unittest
        from support import cached_git_templates, current_git_cache_dir
        from test_loop import Env
        from test_review import Repo as ReviewRepo

        cache_dir = str(current_git_cache_dir())
        existed_at_import = os.path.exists(cache_dir)

        class ChildRun(unittest.TestCase):
            def test_work(self):
                e = Env(self, behaviours=[{}])
                r = ReviewRepo(self)
                self.assertTrue(e.repo.is_dir() and r.root.is_dir())

        res = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromTestCase(ChildRun).run(res)
        print("PROBE_JSON:" + json.dumps({
            "pid": os.getpid(),
            "ok": res.wasSuccessful(),
            "existed_at_import": existed_at_import,
            "cache_dir": cache_dir,
            "templates_before_exit": len(cached_git_templates()),
        }))
        """
        seen_pids = set()
        for _ in range(3):
            info = _run_probe(script)
            self.assertTrue(info["ok"])
            self.assertFalse(info["existed_at_import"])
            self.assertEqual(info["templates_before_exit"], 2)
            seen_pids.add(info["pid"])
            # Once the child process exits, its _ProcessGitCacheOwner finalizer must have deleted cache_dir
            self.assertFalse(Path(info["cache_dir"]).exists(), f"leaked process cache: {info['cache_dir']}")
        self.assertEqual(len(seen_pids), 3)

    def test_09_parallel_threads_and_processes(self) -> None:
        """Scenario 9: Concurrent threads racing on the same cache key and concurrent child processes succeed."""
        # Part A: 6 threads synchronized by a Barrier racing on a cold cache miss for the exact same template
        with isolated_git_cache() as shared_cache, managed_temp_dir(prefix="orca-thr-parent-") as parent_dir:
            barrier = threading.Barrier(6)

            def worker(slot: int) -> tuple[str, str]:
                repo = parent_dir / f"repo-{slot}"
                (repo / "src").mkdir(parents=True)
                (repo / "src" / "mod.py").write_text("ANSWER = 42\n", encoding="utf-8")

                def build() -> None:
                    git(repo, "init", "-q", "-b", "main")
                    git(repo, "add", "-A")
                    git(repo, "commit", "-qm", "parallel-init")

                barrier.wait(timeout=30)
                first_commit(repo, lambda *args: git(repo, *args), build, cache_dir=shared_cache)
                head = git(repo, "rev-parse", "HEAD")
                status = git(repo, "status", "--porcelain")
                return head, status

            with direct_git_context():
                with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                    thread_results = list(pool.map(worker, range(6)))

            for head, status in thread_results:
                self.assertEqual(len(head), 40)
                self.assertEqual(status, "")
            self.assertEqual(len(cached_git_templates(shared_cache)), 1)
            leftover_stages = [p for p in shared_cache.iterdir() if p.name.startswith(".stage-")]
            self.assertEqual(leftover_stages, [])

        # Part B: 4 separate processes running fixture initialization simultaneously
        child_code = """
        import json, os, unittest
        from support import current_git_cache_dir
        from test_loop import Env
        from test_multi_check_d6 import Repo as D6Repo

        class WorkerProcCase(unittest.TestCase):
            def test_run(self):
                e = Env(self, behaviours=[{}])
                r = D6Repo(self)
                self.assertEqual(e.start().task, "T-1")
                self.assertTrue(r.plan.is_file())

        res = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromTestCase(WorkerProcCase).run(res)
        print("PROBE_JSON:" + json.dumps({"ok": res.wasSuccessful(), "cache_dir": str(current_git_cache_dir())}))
        """
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(_run_probe, child_code) for _ in range(4)]
            proc_reports = [f.result() for f in futures]

        self.assertEqual(len({r["cache_dir"] for r in proc_reports}), 4)
        for rep in proc_reports:
            self.assertTrue(rep["ok"])
            self.assertFalse(Path(rep["cache_dir"]).exists())

    def test_10_git_cache_never_reuses_wrong_content(self) -> None:
        """Scenario 10: Verify cache key distinguishes content, untracked files, closures, env, and heals corruption."""
        with direct_git_context(), isolated_git_cache() as cache_dir:
            # (a) Different file content under identical paths & builder
            def init_repo(repo: Path, branch: str = "main", tag: str = "") -> None:
                def build() -> None:
                    git(repo, "init", "-q", "-b", branch)
                    git(repo, "add", "-A")
                    git(repo, "commit", "-qm", f"init-{branch}")
                    if tag:
                        git(repo, "tag", tag)

                first_commit(repo, lambda *a: git(repo, *a), build, cache_dir=cache_dir)

            r_add = temp_dir(self, prefix="orca-c10-") / "repo"
            (r_add / "src").mkdir(parents=True)
            (r_add / "src" / "op.py").write_text("x = 1 + 1\n", encoding="utf-8")
            init_repo(r_add, branch="main", tag="v1")

            r_mul = temp_dir(self, prefix="orca-c10-") / "repo"
            (r_mul / "src").mkdir(parents=True)
            (r_mul / "src" / "op.py").write_text("x = 2 * 3\n", encoding="utf-8")
            init_repo(r_mul, branch="main", tag="v1")

            self.assertNotEqual(git(r_add, "rev-parse", "HEAD"), git(r_mul, "rev-parse", "HEAD"))
            self.assertIn("2 * 3", git(r_mul, "show", "HEAD:src/op.py"))
            self.assertEqual(git(r_mul, "status", "--porcelain"), "")

            # (b) Identical files & identical builder qualname, but different captured closure values (branch & tag)
            r_branch = temp_dir(self, prefix="orca-c10-") / "repo"
            (r_branch / "src").mkdir(parents=True)
            (r_branch / "src" / "op.py").write_text("x = 1 + 1\n", encoding="utf-8")
            init_repo(r_branch, branch="release-branch", tag="v2")

            self.assertEqual(git(r_branch, "branch", "--show-current"), "release-branch")
            self.assertEqual(git(r_branch, "tag", "-l"), "v2")

            # (c) Different GIT_* environment variable produces distinct cache key
            r_env = temp_dir(self, prefix="orca-c10-") / "repo"
            (r_env / "src").mkdir(parents=True)
            (r_env / "src" / "op.py").write_text("x = 1 + 1\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"GIT_COMMITTER_NAME": "custom-committer"}):
                first_commit(
                    r_env,
                    lambda *a: subprocess.run(
                        ["git", "-C", str(r_env), *a],
                        check=True,
                        capture_output=True,
                        text=True,
                        env={
                            **os.environ,
                            "GIT_AUTHOR_NAME": "custom-author",
                            "GIT_AUTHOR_EMAIL": "c@example.invalid",
                            "GIT_COMMITTER_EMAIL": "c@example.invalid",
                        },
                    ).stdout.strip(),
                    lambda: (
                        subprocess.run(["git", "-C", str(r_env), "init", "-q", "-b", "main"], check=True, capture_output=True),
                        subprocess.run(["git", "-C", str(r_env), "add", "-A"], check=True, capture_output=True),
                        subprocess.run(
                            ["git", "-C", str(r_env), "commit", "-qm", "env-commit"],
                            check=True,
                            capture_output=True,
                            env={
                                **os.environ,
                                "GIT_AUTHOR_NAME": "custom-author",
                                "GIT_AUTHOR_EMAIL": "c@example.invalid",
                                "GIT_COMMITTER_EMAIL": "c@example.invalid",
                            },
                        ),
                    ),
                    cache_dir=cache_dir,
                )
            self.assertEqual(git(r_env, "log", "-1", "--format=%an"), "custom-author")

            # (d) Post-hit mutations in r_add do NOT leak back into the cached template
            orig_head = git(r_add, "rev-parse", "HEAD")
            (r_add / "src" / "op.py").write_text("x = 999\n", encoding="utf-8")
            git(r_add, "add", "-A")
            git(r_add, "commit", "-qm", "mutated-after-hit")
            git(r_add, "tag", "polluted-tag")

            r_clean_hit = temp_dir(self, prefix="orca-c10-") / "repo"
            (r_clean_hit / "src").mkdir(parents=True)
            (r_clean_hit / "src" / "op.py").write_text("x = 1 + 1\n", encoding="utf-8")
            init_repo(r_clean_hit, branch="main", tag="v1")
            self.assertEqual(git(r_clean_hit, "rev-parse", "HEAD"), orig_head)
            self.assertEqual(git(r_clean_hit, "tag", "-l"), "v1")

            # (e) Self-healing when a cached template index is corrupted on disk
            clear_git_cache(cache_dir)
            r_seed = temp_dir(self, prefix="orca-c10-") / "repo"
            (r_seed / "src").mkdir(parents=True)
            (r_seed / "src" / "op.py").write_text("x = 7\n", encoding="utf-8")
            init_repo(r_seed, branch="main", tag="v1")
            (saved_template,) = cached_git_templates(cache_dir)
            (saved_template / "index").write_bytes(b"corrupted-git-index")

            r_healed = temp_dir(self, prefix="orca-c10-") / "repo"
            (r_healed / "src").mkdir(parents=True)
            (r_healed / "src" / "op.py").write_text("x = 7\n", encoding="utf-8")
            init_repo(r_healed, branch="main", tag="v1")
            self.assertEqual(git(r_healed, "status", "--porcelain"), "")
            self.assertIn("x = 7", git(r_healed, "show", "HEAD:src/op.py"))

    def test_11_temp_files_and_readonly_git_objects_cleaned(self) -> None:
        """Scenario 11: Read-only Git pack/loose objects on Windows are completely removed on cleanup."""
        report = _run_probe(
            """
            import json, os, stat, unittest
            from support import isolated_git_cache
            from test_loop import git
            from test_multi_check_d6 import Repo as D6Repo

            info = {}
            with isolated_git_cache() as cache_dir:
                info["cache_dir"] = str(cache_dir)

                class ReadOnlyPackCase(unittest.TestCase):
                    def test_pack_cleanup(self):
                        repo = D6Repo(self)
                        git(repo.root, "gc", "--quiet")
                        ro_files = [
                            str(p) for p in (repo.root / ".git" / "objects").rglob("*")
                            if p.is_file() and not (p.stat().st_mode & stat.S_IWRITE)
                        ]
                        info["d6_tmp"] = str(repo.tmp)
                        info["readonly_count"] = len(ro_files)

                res = unittest.TestResult()
                unittest.defaultTestLoader.loadTestsFromTestCase(ReadOnlyPackCase).run(res)
                info["ok"] = res.wasSuccessful()
                info["d6_tmp_after_test"] = os.path.exists(info["d6_tmp"])

            info["cache_dir_after_context"] = os.path.exists(info["cache_dir"])
            print("PROBE_JSON:" + json.dumps(info))
            """
        )
        self.assertTrue(report["ok"])
        self.assertGreater(report["readonly_count"], 0)
        self.assertFalse(report["d6_tmp_after_test"])
        self.assertFalse(report["cache_dir_after_context"])

        # Direct verification of managed_temp_dir + rmtree_force with an explicit read-only file
        with managed_temp_dir(prefix="orca-ro-direct-") as folder:
            ro_file = folder / "nested" / "readonly.pack"
            ro_file.parent.mkdir(parents=True)
            ro_file.write_bytes(b"packdata")
            os.chmod(ro_file, stat.S_IREAD)
            held = folder
        self.assertFalse(held.exists())

    def test_12_windows_cache_and_direct_git_speedup(self) -> None:
        """Scenario 12: Warm Git template cache avoids repeated build() calls and reduces setup latency."""
        stats = {"builds": 0}

        def create_fixture(root: Path, cache_dir: Path, *, bypass_cache: bool) -> None:
            repo = root / "repo"
            (repo / "src").mkdir(parents=True)
            (repo / "src" / "app.py").write_text("def f(x):\n    return x + 1\n", encoding="utf-8")

            def build() -> None:
                stats["builds"] += 1
                git(repo, "init", "-q", "-b", "main")
                git(repo, "add", "-A")
                git(repo, "commit", "-qm", "init")

            if bypass_cache:
                build()
            else:
                first_commit(repo, lambda *a: git(repo, *a), build, cache_dir=cache_dir)

        iterations = 6
        with direct_git_context(), isolated_git_cache() as cache_dir:
            t0 = time.perf_counter()
            for i in range(iterations):
                with managed_temp_dir(prefix=f"orca-uncached-{i}-") as d:
                    create_fixture(d, cache_dir, bypass_cache=True)
            uncached_elapsed = time.perf_counter() - t0
            self.assertEqual(stats["builds"], iterations)

            stats["builds"] = 0
            # Prime cache once, then measure warm hits
            with managed_temp_dir(prefix="orca-prime-") as prime_dir:
                create_fixture(prime_dir, cache_dir, bypass_cache=False)
            self.assertEqual(stats["builds"], 1)

            t1 = time.perf_counter()
            for i in range(iterations):
                with managed_temp_dir(prefix=f"orca-cached-{i}-") as d:
                    create_fixture(d, cache_dir, bypass_cache=False)
            cached_elapsed = time.perf_counter() - t1

            self.assertEqual(stats["builds"], 1)  # 0 extra build() calls across all 6 warm iterations
            self.assertLess(cached_elapsed, uncached_elapsed)


if __name__ == "__main__":
    unittest.main()
