# Contributing to Orca Orchestrator

English and Korean are welcome. 한국어로 이슈와 PR을 작성하셔도 됩니다. [한국어 사용 설명서](README.ko.md)

## Try it first

From the repository root with Python 3.11+ and Git on your PATH, run the example in a disposable repository.

```sh
python -B examples/try_review.py
```

Use `--ko` for Korean. The two tasks should have **2/2** current results, then **0/2** after an edit, then **2/2** after verification runs again. The example stops before approval. It needs no Orca installation, API keys or network access.

- [Report a bug](https://github.com/10-19-hh/orca-orchestrator/issues/new?template=bug_report.yml) with a minimal example, expected and observed results, platform, Python version and commit.
- [Share feedback](https://github.com/10-19-hh/orca-orchestrator/issues/new?template=feedback.yml) if a step was confusing or a feature would help your workflow.
- For a small fix, open a pull request directly. For a feature, architecture change or data contract change, discuss the use case in an issue first.

## Make a change

Create a branch in your fork and keep the diff focused. For a bug, include a regression test that fails on the old behavior and passes with the fix. Explain any change to expected results or skips. Leave unrelated edits out of the pull request.

### Run checks locally

The core uses the standard library. Follow the [installation guide](README.md#install) for the optional Textual interface. For a fast check, set the import path at the repository root.

**Bash**

```bash
export PYTHONPATH=src:tests
```

**PowerShell**

```powershell
$env:PYTHONPATH = "src;tests"
```

Run the relevant commands in the same shell. Replace `python` with `python3` if needed.

```sh
python -B examples/try_review.py
python -B examples/try_review.py --ko
python -B -m unittest test_tasks test_init_plan test_snapshot_document test_integrity_acceptance test_integrity_repository
```

For a full regression run, use the following command. Include the Python version, platform, failures and skips in your PR. Without Textual, some UI tests are skipped.

```sh
python -m unittest discover -s tests
```

The [offline preview workflow](.github/workflows/preview.yml) exercises both demo languages on Linux and Windows and runs the focused tests on Linux. It covers only a subset of the suite. Keep author checks, independent review and human approval separate.

## Protect other people's work

- Use synthetic plans, temporary worktrees and fake runners. Reproduce problems without dispatching live Workers or consuming a subscription.
- Preserve the existing dispatch gates, protected paths, session limits and human approval steps. A successful test run cannot authorize a merge or a live session.
- Remove credentials, user names, machine-specific paths and private source code from examples and screenshots. Do not upload session databases, complete logs or Worker conversations to issues.
- If you change a user-facing command, update the [English](README.md) and [Korean](README.ko.md) guides. For status or storage changes, explain how existing records behave after an upgrade.
