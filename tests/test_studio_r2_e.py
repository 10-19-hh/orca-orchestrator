"""Studio R2 Work Package E: N13 (public data policy, executable boundary) and N12 (independence of the evidence).

Every credential, path and name below is synthetic.
"""

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orca_orchestrator.orca.runner import (BoundedCommandRunner, CommandLaunchError, CommandOutputTooLarge,
                                           CommandResult, CommandTimeout)
from orca_orchestrator.topology import __main__ as cli
from orca_orchestrator.topology import discovery
from orca_orchestrator.topology.discovery import GitWorktreeReader, TopologyCommandRefused, TopologyReadOnlyRunner
from orca_orchestrator.topology.feed import TopologyFeed
from studio_r2 import Watch, agent, raw, term, worktree
from test_topology import FakeRunner, legacy_recording

ROOT = Path(__file__).resolve().parents[1]
CANARY = "sk-synthetic-canary-0123456789abcdef"
CANARIES = (CANARY, "ghp_syntheticCanary0123456789abcdefABCDEF", "AKIASYNTHETICCANARY7", "xoxb-synthetic-canary-123456",
            "glpat-syntheticCanary12345678", "password-is-synthetic-canary", "0f" * 24)
USER = "synthetic-user-name"
HOME = f"C:/Users/{USER}/secret-project"


def story(branch="plain-branch", name="plain-room", **extra):
    obs = raw(1, [agent("private-session-id")], [term()], worktrees=[worktree(**extra)])
    row = obs.replies["worktrees"].result["worktrees"][0]
    row.update(branch=f"refs/heads/{branch}", displayName=name)
    obs.replies["repos"] = type(obs.replies["agents"])({"repos": [
        {"id": "r2-repo", "displayName": name, "kind": "git", "path": HOME}]})
    return obs


def recorded(obs, **kw):
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "capture.json"
        path.write_text(json.dumps(legacy_recording(obs)), encoding="utf-8")
        return cli.recorded_documents(path, **kw)[0]


class ShareableByDefaultTest(unittest.TestCase):
    def test_names_and_branches_are_withheld_by_default(self):
        for doc in (Watch().see(story()), recorded(story())):
            text = json.dumps(doc)
            for label in ("plain-branch", "plain-room"):
                self.assertNotIn(label, text)
            self.assertEqual(doc["disclosure"], {"profile": "shareable", "labels": False})
            w, = doc["worktrees"]
            self.assertEqual((w["display_name"], w["branch"], doc["repositories"][0]["display_name"]), (None,) * 3)

    def test_local_detail_is_explicit_and_labelled(self):
        for doc in (Watch().see(story(), detail="local"), recorded(story(), detail="local")):
            w, = doc["worktrees"]
            self.assertEqual((w["display_name"], w["branch"]), ("plain-room", "plain-branch"))
            self.assertEqual(doc["disclosure"], {"profile": "local_detail", "labels": True})
        with self.assertRaises(ValueError):
            Watch().see(story(), detail="everything")

    def test_demo_is_synthetic(self):
        doc = cli.demo_documents("one-codex")[0]
        self.assertEqual((doc["disclosure"]["profile"], doc["worktrees"][0]["branch"]), ("synthetic", "main"))

    def test_a_credential_in_a_public_name_is_not_published(self):
        for canary in CANARIES:
            with self.subTest(canary=canary[:6]):
                self.assertNotIn(canary, json.dumps(Watch().see(story(branch=canary, name=canary))))
                self.assertNotIn(canary, json.dumps(Watch().see(story(branch=f"feature/{canary}", name=f"x {canary}"),
                                                                detail="local")))
                self.assertNotIn(canary, json.dumps(Watch().see(story(key=f"wt2:local:{canary}"))))

    def test_user_names_and_paths_are_not_published_in_either_profile(self):
        for label in (HOME, HOME.replace("/", "\\"), f"/home/{USER}/x", f"/Users/{USER}", f"{USER}@host.invalid",
                      f"~/{USER}", f"../{USER}", f"file://{USER}"):
            for detail in ("shareable", "local"):
                with self.subTest(label=label, detail=detail):
                    self.assertNotIn(USER, json.dumps(Watch().see(story(branch=label, name=label), detail=detail)))

    def test_the_command_line_asks_for_local_names_explicitly(self):
        def run(*argv):
            out = io.StringIO()
            with mock.patch("orca_orchestrator.topology.discovery.TopologyDiscovery.collect", return_value=story()), \
                    contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(list(argv)), 0)
            return out.getvalue()

        self.assertNotIn("plain-branch", run("--live", "--no-git"))
        self.assertNotIn("plain-room", run("--live", "--no-git", "--text"))
        self.assertIn("plain-branch", run("--live", "--no-git", "--local-details"))

    def test_the_preview_feed_is_local_detail(self):
        class Source:
            mode = "live"

            def collect(self):
                return story(), None

        self.assertEqual(TopologyFeed(Source()).poll_now().document["disclosure"]["profile"], "local_detail")


class ValuePolicyTest(unittest.TestCase):
    def test_private_and_unknown_fields_never_leave(self):
        obs = story()
        for name, reply in obs.replies.items():
            for value in reply.result.values():
                for row in value if isinstance(value, list) else [value]:
                    if isinstance(row, dict):
                        row.update({"note": CANARY, "env": {"TOKEN": CANARY}, "title": CANARY, "preview": CANARY,
                                    "remoteUrl": f"https://{USER}:{CANARY}@host.invalid"})
            reply.result["surprise"] = {"deep": [CANARY]}
        for detail in ("shareable", "local"):
            text = json.dumps(Watch().see(obs, detail=detail))
            for secret in (CANARY, USER, "private-session-id", "synthetic text", "synthetic preview", HOME,
                           "synthetic-handle", "synthetic-pty"):
                self.assertNotIn(secret, text)

    def test_every_string_slot_is_closed_to_a_canary(self):
        """Writes the canary into each string of each reply in turn; none may reach a shareable document."""

        def slots(value, path=()):
            if isinstance(value, dict):
                for k, v in value.items():
                    yield from slots(v, (*path, k))
            elif isinstance(value, list):
                for i, v in enumerate(value):
                    yield from slots(v, (*path, i))
            elif isinstance(value, str):
                yield path

        count = 0
        for name in ("status", "repos", "worktrees", "terminals", "agents"):
            for path in list(slots(story().replies[name].result)):
                obs = story()
                target = obs.replies[name].result
                for part in path[:-1]:
                    target = target[part]
                target[path[-1]] = CANARY
                for detail in ("shareable", "local"):
                    count += 1
                    self.assertNotIn(CANARY, json.dumps(Watch().see(obs, detail=detail)), (name, path))
        self.assertGreater(count, 60)

    def test_raw_saving_is_refused_before_any_query(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("orca_orchestrator.topology.discovery.TopologyDiscovery.collect") as collect:
            target = Path(d) / "raw.json"
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                cli.main(["--live", "--save-raw", str(target)])
            self.assertFalse(collect.called or target.exists())


class ExecutableBoundaryTest(unittest.TestCase):
    def test_another_executable_or_command_is_refused(self):
        runner = FakeRunner(raw(1))
        guard = TopologyReadOnlyRunner(runner, lambda: "/synthetic/orca")
        for argv in (("/synthetic/other", "status", "--json"), ("/synthetic/orca", "terminal", "close"),
                     ("orca", "status", "--json"), (), ("/synthetic/orca",)):
            with self.subTest(argv=argv), self.assertRaises(TopologyCommandRefused):
                guard.run(argv, timeout=1)
        self.assertEqual(runner.calls, [])

    def test_a_relative_executable_is_never_started(self):
        with mock.patch("orca_orchestrator.orca.runner.subprocess.Popen") as popen:
            for name in ("orca", "orca.exe", "./orca", "bin/orca"):
                doc = Watch().see(discovery.TopologyDiscovery(cli_path=name, git=False, environ={}).collect())
                self.assertEqual(doc["runtime"]["health"], "cli_missing")
            self.assertFalse(popen.called)

    def test_git_is_resolved_from_absolute_path_entries_only(self):
        name = "git.exe" if os.name == "nt" else "git"
        with tempfile.TemporaryDirectory() as d:
            trusted, here = Path(d) / "trusted", Path(d) / "here"
            for folder in (trusted, here):
                folder.mkdir()
                (folder / name).write_text("", encoding="utf-8")
                (folder / name).chmod(0o755)
            before = os.getcwd()
            os.chdir(here)
            try:
                path = os.pathsep.join(["", ".", "relative", str(trusted)])
                self.assertEqual(discovery.resolve_git({"PATH": path}), str(trusted / name))
                self.assertIsNone(discovery.resolve_git({"PATH": os.pathsep.join(["", ".", ".."])}))
                self.assertIsNone(discovery.resolve_git({}))
            finally:
                os.chdir(before)

    def test_the_default_git_reader_starts_the_resolved_path(self):
        seen = []

        class Inner:
            def run(self, argv, *, timeout, cwd=None):
                seen.append(tuple(argv))
                return CommandResult(tuple(argv), 0, "", "")

        runner = discovery.ResolvedGitRunner(Inner(), {"PATH": ""})
        with self.assertRaises(CommandLaunchError):
            runner.run(("git", "--version"), timeout=1)
        with mock.patch.object(discovery, "resolve_git", return_value="/synthetic/git"):
            runner.run(("git", "worktree"), timeout=1)
        self.assertEqual(seen, [("/synthetic/git", "worktree")])
        self.assertIsInstance(GitWorktreeReader()._runner, discovery.ResolvedGitRunner)

    def test_timeout_and_output_limits_with_real_processes(self):
        runner = BoundedCommandRunner(4 * 1024 * 1024)
        for code, error, timeout in (("import time; time.sleep(5)", CommandTimeout, .3),
                                     ("import sys; sys.stdout.write('x' * (4 * 1024 * 1024 + 1))", CommandOutputTooLarge, 20),
                                     ("import sys; sys.stderr.write('x' * (4 * 1024 * 1024 + 1))", CommandOutputTooLarge, 20)):
            with self.subTest(code=code), self.assertRaises(error):
                runner.run((sys.executable, "-c", code), timeout=timeout)
        result = runner.run((sys.executable, "-c", "print('ok')"), timeout=20)
        self.assertEqual(result.stdout.strip(), "ok")


class EvidenceTest(unittest.TestCase):
    """N12: the record of this remediation stays complete and separate from the reviewers'."""

    DOCS = ROOT / "docs" / "studio-r2"

    def test_every_finding_has_a_row_with_tests_files_and_limits(self):
        text = (self.DOCS / "FINDING_MATRIX.md").read_text(encoding="utf-8")
        for n in range(1, 14):
            row = re.search(rf"^\| N{n:02} \|(.*)\|$", text, re.M)
            self.assertIsNotNone(row, n)
            cells = [c.strip() for c in row.group(1).split("|")]
            self.assertTrue(all(cells), (n, cells))
            self.assertIn(cells[1], ("FIXED", "PARTIAL", "OPEN"))

    def test_the_named_test_classes_exist(self):
        text = (self.DOCS / "FINDING_MATRIX.md").read_text(encoding="utf-8")
        sources = {p.stem: p.read_text(encoding="utf-8") for p in (ROOT / "tests").glob("test_studio_r2_*.py")}
        named = set(re.findall(r"`(test_studio_r2_\w)\.(\w+)`", text))
        self.assertGreaterEqual(len(named), 8)
        for module, name in named:
            self.assertIn(f"class {name}(", sources[module])

    def test_the_review_is_kept_as_a_separate_source(self):
        review = self.DOCS / "evidence" / "independent-review"
        for name in ("REPORT_ORIGINAL.md", "review_probes.py", "independent-probes.log", "long-running.log",
                     "r01-r22-map.txt", "full-textual.log", "full-clean-venv.log", "targeted.log"):
            self.assertTrue((review / name).is_file(), name)
        probes = (review / "review_probes.py").read_text(encoding="utf-8")
        for n in range(1, 14):
            self.assertIn(f"CE-{n:02}", probes)

    def test_published_evidence_holds_no_host_paths(self):
        for path in self.DOCS.rglob("*"):
            if path.is_file():
                text = path.read_text(encoding="utf-8")
                self.assertIsNone(re.search(r"(?i)[a-z]:[\\/]+users[\\/]+\w|/home/\w+/|/Users/\w+/", text), path.name)

    def test_the_r01_r22_tests_still_exist(self):
        mapping = (self.DOCS / "evidence" / "independent-review" / "r01-r22-map.txt").read_text(encoding="utf-8")
        sources = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "tests").glob("test_*.py"))
        names = {actual for _, actual in re.findall(r"\('(\w+)', '(\w+)', 'pass'\)", mapping)}
        self.assertGreater(len(names), 30)
        for name in names:
            self.assertIn(f"def {name}(", sources)

    def test_pseudonyms_are_not_called_anonymous(self):
        text = (ROOT / "docs" / "workspace-topology-v2.md").read_text(encoding="utf-8")
        self.assertIn("익명 ID가 아니다", text)


if __name__ == "__main__":
    unittest.main()
