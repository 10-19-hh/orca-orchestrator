# Orca Orchestrator

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
![Status: early development preview](https://img.shields.io/badge/status-early%20development%20preview-orange.svg)

**English** · [한국어](README.ko.md)

**Orca Orchestrator tracks which code your tests covered and what still needs human approval.** Give it a task plan and a Git worktree. It checks dependencies, runs local tests, and flags stale results when the code changes. You can also supervise Claude Code and Codex Workers through the Orca desktop app.

[Architecture](#architecture) · [Offline demo](#try-it-offline) · [Install](#install) · [Local walkthrough](#workflow) · [Supervised loop](#supervised-loop) · [Verification integrity](#verification-integrity) · [Development status](#development-status)

> [!IMPORTANT]
> Only the supervised loop can send real work to a Provider. Live acceptance (M6) stopped during verification after a Claude handoff. Subscription billing remains unverified. See the [run report](docs/mvp-acceptance-report.md) before enabling dispatch.

![Local demo showing two current results, both becoming stale after an edit, and both becoming current after a rerun.](docs/images/review-demo.gif)

## Try it offline

**See what happens when code changes after tests pass.** With Git and Python 3.11+, clone the repository and run the example. No package installation, Orca account or API key is needed.

```sh
git clone https://github.com/10-19-hh/orca-orchestrator.git
cd orca-orchestrator
python -B examples/try_review.py
```

Use `python3` if needed. The [example](examples/try_review.py) runs real tests in a temporary copy of a two-task project. A one-line edit makes both results stale (**2/2 → 0/2**). Running the checks again restores **2/2**. No approval is recorded. The temporary copy is removed on exit.

[Share first-run feedback](https://github.com/10-19-hh/orca-orchestrator/issues/new?template=feedback.yml) · [Report a bug](https://github.com/10-19-hh/orca-orchestrator/issues/new?template=bug_report.yml) · [Contribute](CONTRIBUTING.md)

### Replay a failed check

To see a dependency blocked by a failed test, run this Bash command from the checkout.

```bash
PYTHONPATH=src python3 -m orca_orchestrator --demo --demo-results failed --once
```

In [PowerShell](README.ko.md#한눈에-보기), set `$env:PYTHONPATH = "src"` and use `python -m orca_orchestrator --demo --demo-results failed --once`. Look for `T-1` and `검증 실패` (check failed). T-2 depends on T-1, so it waits. The demo replays saved results. To run real local tests and see an approval expire, follow the [two-task walkthrough](#workflow).

## Architecture

The Python orchestrator reads a task plan and a Git worktree. Both paths use the same [verification code](src/orca_orchestrator/tasks/verification.py). Only the supervised loop can dispatch a Worker through Orca.

[![Orca Orchestrator architecture. Local commands and the supervised loop share verification. Only the loop connects to Workers. Task records use JSON and loop state uses JSON or SQLite.](docs/images/architecture.svg)](docs/images/architecture.svg)

### Local and supervised workflows

- **Local** — Run `verify` or `flow` from the CLI or terminal UI. [Change review](src/orca_orchestrator/tasks/review.py) checks the results against the current code. A person approves the change with `review --approve` or puts it on hold.
- **Supervised** — The [loop](src/orca_orchestrator/loop/engine.py) checks permissions, selects a provider and dispatches a Worker. It waits for both a valid handoff file and a confirmed exit before verification. Multi-provider sessions then require [cross-review](src/orca_orchestrator/loop/cross_review.py). A person approves the task with `loop approve`. Merging is a separate decision.

[Task attempts](src/orca_orchestrator/tasks/handoff.py) and results stay in JSON files even when [loop state](docs/loop-m3.md) uses SQLite. If a Worker's exit is uncertain, follow the [recovery guide](docs/loop-m1.md#사람이-개입하는-지점) before retrying. The [integrity checker](#verification-integrity) runs separately.

## Features

| Goal | Entry point | What it does |
| --- | --- | --- |
| Prepare a plan | `init_plan`, `loop check-plan` | Draft a `task-plan@1` file and inspect dependencies without starting a Worker. |
| Verify a worktree | `verify`, `flow`, `handoff` | Run a check or work through ready tasks. Inspect the last attempt and what is safe to resume. |
| Review a change | `review` | Match changed files to tasks, flag protected paths and stale results, and record a human decision with `--approve` or `--hold REASON`. |
| Check for weaker tests | `integrity` | Compare code and verification rules against a trusted Git baseline. |
| Inspect Orca | `--once --json`, `preflight` | Export a [read-only snapshot](docs/snapshot-v1.md) or inspect a proposed Worker command and its blockers without sending it. |
| Supervise a run | `loop` | Dispatch one task at a time within an approved session, verify the work, and pause for decisions. |

### Supervised loop

Start with the [setup guide](docs/loop-m1.md) and [Orca 1.4.322 settings](docs/orca-1.4.322-compatibility.md). Dispatch requires an allowed worktree, an Orca terminal binding, billing confirmations and an approved session with time and task limits. The standalone `preflight` command and `WorkDispatcher` never send work.

- **Checks and review.** The loop runs built-in unit tests and can use individually approved project checks via `start --checks`. Multi-provider sessions (`--providers`) require cross-review and human confirmation of the models (`--models-checked`). Task approval can advance the loop. A person still decides whether to merge.
- **Restart.** Stopping, resetting or starting a new session leaves unapproved work pending. With the same verified target and intact records, the loop can ask for approval again without repeating the work. Use `loop status` to inspect the session. `loop check-plan` only inspects the plan and results, so it can show a different next task. Keep the same results file across sessions because separate results files can hide other runs. [Session rules](docs/loop-m1.md#세션이-바뀔-때)
- **Timeout.** If `reconcile` offers `retry-checks`, confirm the verification process and its children have stopped before retrying. With unchanged inputs, this retries local checks without resending the implementation. [Recovery steps](docs/loop-m1.md#구현을-다시-보내지-않고-검증-재개하기)
- **Storage.** Back up session state before upgrading. Older versions can reject newer approval records. See [JSON and SQLite storage](docs/store.md).

### Verification integrity

A passing suite can hide a removed test. The [standalone integrity checker](docs/verification-integrity.md) inspects Git changes and Python syntax for weakened assertions, collection changes and edits to protected paths. It does not execute the candidate's tests or automatically enforce a loop decision.

From a trusted checkout, compare the index and working tree to its current commit. For a separate candidate, use the [trusted-checker setup](docs/verification-integrity.md#바로-실행하기) and a previously recorded baseline SHA.

```bash
PYTHONPATH=src python3 -P -B -m orca_orchestrator.integrity --repo . --base "$(git rev-parse HEAD)"
```

| Verdict | Exit | Next step |
| --- | ---: | --- |
| `clean` | 0 | No blocking finding in this comparison. Run the required tests and review the change. |
| `review_required` | 1 | Inspect the findings before proceeding. |
| `unknown` | 2 | Restore missing or unreadable inputs and repeat the comparison. |

For example, deleting `tests/test_ops.py` from a committed copy of the [example project](examples/review_project) changes the verdict from `clean` to `review_required` with a `test_file_removed` finding.

### Terminal UI

<p align="center">
  <img src="docs/images/pixel-yard-demo.png" width="860"
       alt="Pixel-art terminal UI: a blue Codex mascot and an orange Claude mascot in a dark room with a desk. A speech bubble and an inbox list ask the user to confirm that task T-2's last run has stopped.">
</p>
<p align="center"><sub>
  The interactive console on <code>main</code>, started with <code>--demo</code>. It replays bundled fixtures and never calls Orca or a model.<br>
  Here a demo task's last run could not be confirmed as stopped, so the console asks for a check and will not run the task again.<br>
  The mascots illustrate task state. The interface is currently in Korean.
</sub></p>

Install the optional [Textual](https://textual.textualize.io/) extra for the interactive console.

- **Pixel yard.** The default screen. Codex and Claude mascots react to the tool's own verdicts: verifying, failed, needs attention, passed. Selecting something opens its details. The yard only displays state. Checks, approvals and holds happen in the detail console.
- **Detail console.** Tabs for tasks, change review, recovery and preflight. Verifying, running the flow, approving and holding all go through confirmation dialogs.
- **Plain screens.** A read-only text screen and `--once` output that need no third-party packages.

<p align="center">
  <img src="docs/images/console-demo.png" width="860"
       alt="Detail console with a task list on the left and task details on the right. Task T-1 failed verification, so T-2 waits on it.">
</p>
<p align="center"><sub>
  Detail console, demo scene <code>--demo-results failed</code>: T-1 failed its <code>unit-tests</code> check, so T-2 waits and approval is blocked.
</sub></p>

### Orchestration graph (G1, experimental)

`python -m orca_orchestrator.graph` turns a task plan and its recorded results into one read-only graph document, `orchestrator-graph@1` ([contract](docs/graph-foundation/g1-contract.md)). It is merged into `main`, but its **independent review has not been recorded yet**.

- **What it shows.** Requirements, tasks, checks, current evidence, approval state, declared and changed paths, and recorded execution attempts. It includes task order, what each waiting task waits on, and which tasks a change may affect.
- **What it does not do.** It projects verdicts the core has already made. It never runs checks, records approvals, starts Workers or queries Orca, and it writes only to standard output.
- **What it leaves out.** It does not link tasks to agent sessions, keep past evidence versions, or represent independent reviews. These are marked unavailable rather than guessed. File names are hidden unless you pass `--include-paths`; check that output before sharing it.

### Workspace observability (Phase 2.7, experimental)

The last [independent review](https://github.com/10-19-hh/orca-orchestrator/blob/ebbeb6edf78c96f9b797e0a6505705e9e0174788/docs/studio-r2/evidence/independent-review/REPORT_ORIGINAL.md) reported identity, retention and worktree assignment issues. The review gate remains **BLOCKED**. Treat the preview as experimental.

- **Workspace topology (`topology@1`).** Read-only discovery of the repositories, worktrees, tabs, terminal panes and agent sessions that Orca and Git report. It is exported as JSON with paths, terminal handles, titles and conversation text left out.
- **Session identity and lifecycle tracking.** A tracker follows sessions across polls. A session that disappears is marked `missing` or `unknown` instead of being dropped, and only the synthetic demo ever marks one as ended: Orca does not report session ends. The independent review found identity, retention and host-scope defects in this tracker, so do not rely on it yet.
- **Live / Recorded / Demo sources.** *Live* polls the running Orca read-only and is the only source that reflects real sessions. *Recorded* replays previously saved responses. *Demo* plays 20 synthetic scenes. Recorded and Demo output is never evidence of current live state.
- **Topology Preview.** An experimental office view with one room per worktree, and one desk and one mascot per observed session.

### Workspace topology (`main`, experimental)

```mermaid
flowchart LR
    orcacli[["Orca CLI<br/>5 read-only commands"]] --> discovery["Discovery<br/>allow-listed commands"]
    gitwt[["git worktree list"]] --> discovery
    discovery --> parse["Parse"] --> tracker["Topology tracker<br/>identity · lifecycle · intent"]
    tracker --> topodoc["topology@1 JSON<br/>no paths, handles or titles"]
    topodoc --> preview["Topology Preview<br/>rooms · desks · mascots"]
```

## Orca Studio

Orca Studio aims to be a pixel-art workspace that grows with your development environment. At a glance it should show which worktrees and agent sessions exist, and which of them need you.

| Piece | Where | Status |
| --- | --- | --- |
| Pixel yard TUI with two fixed mascots | `main` | Preview |
| Topology Preview: one room per worktree, a desk and mascot per session | `main` | Preview; review gate BLOCKED |
| Code-drawn concept renders, character and state studies | `main`, [`design/orca-studio/`](design/orca-studio/) | Exploratory, not final art |
| Living Workspace layout studies and specifications | `main` | Awaiting review |
| Master concept art: Concept C, Walnut Developer Studio | `main` | Candidates, none approved |
| Workflow and Review & Audit GUI | Outside public `main` | Prototype under review |

<p align="center">
  <img src="docs/images/topology-preview-demo.png" width="860"
       alt="Pixel-art office with four desks. Two mascots sit working at their desks, one Codex mascot shows an attention mark, and one Claude mascot idles in the shared area. A side panel lists the room and its four sessions.">
</p>
<p align="center"><sub>
  Topology Preview, captured before the merge at commit <code>3d59272</code>, synthetic DEMO scene <code>four-sessions</code>. These are not real sessions.<br>
  Two sessions report work and sit at their desks, one waits for the user (<code>!</code>), and one is idle in the shared area. Its seat stays reserved.
</sub></p>

### How the workspace maps to the studio

| Development environment | Studio representation | Status |
| --- | --- | --- |
| Repository | Studio | Recorded in `topology@1`; no studio-level view yet |
| Git worktree | Room | Preview: one office per worktree, switched with `[` and `]` |
| Orca tab | Area inside a room | Planned: tabs are recorded in `topology@1` but not drawn |
| Observed agent session | Workstation (desk) and mascot | Preview: a seat stays fixed for the session's lifetime |
| Codex session | Codex mascot | Preview |
| Claude session | Claude mascot | Preview |
| Session with an unknown provider | Grey mascot | Preview |
| Plain terminal | Never a mascot | Preview |

On `main`, the pixel yard always has exactly one Codex mascot and one Claude mascot. They reflect local task state, not live agent sessions.

### Principles

- **A visible mascot does not mean work is happening.** A mascot sits at its desk only while Orca reports that session as working. Typing, thinking or building are never animated, because Orca does not report them.
- **A missing observation is not a termination.** A session that drops out of a poll keeps its seat and is shown as unobservable. It leaves only when there is explicit evidence that it ended.
- **Unknown states stay unknown.** A provider that cannot be identified is shown as unknown. It is never guessed from a tab title.
- **Visualization is read-only.** The studio never types into terminals, starts or stops sessions, or dispatches work.

> [!NOTE]
> These are design rules. The independent review found places where the topology core on `main` does not yet follow them. Examples are a replaced conversation leaving extra desks behind, records growing without a limit, a session being placed in a local room without host evidence, and the meaning of `topology@1` changing under the same version. The [finding matrix](https://github.com/10-19-hh/orca-orchestrator/blob/ebbeb6edf78c96f9b797e0a6505705e9e0174788/docs/studio-r2/FINDING_MATRIX.md) on the fix branch tracks them as N01–N13.

### Art direction

Phase 2 explored three code-drawn concepts (A, B and C) along with character, environment and state studies. They are kept as records in [`design/orca-studio/`](design/orca-studio/) and are **not final art**. An earlier commit message calls Concept A approved, but the later [Studio handoff](docs/ORCA_STUDIO_HANDOFF.md) supersedes that.

The Living Workspace design explores a cozy isometric office. **Concept C, Walnut Developer Studio**, uses warm greige walls, walnut desks, an oak floor and a central desk cluster. The [concept art](design/orca-studio/art-track/phase-2.8-a/README.md) is under review.

## Workflow

For local work, `flow` stops when a check fails or a result cannot be recorded. Use `handoff` to inspect interrupted attempts. Once all required checks are current, inspect the changes with `review` and make the approval decision yourself.

### Try it with the bundled example

[`examples/review_project`](examples/review_project) is a tiny repository with two tasks. `T-1` implements two functions, `T-2` adds their tests and depends on `T-1`, and both tasks protect `docs/spec.md`. The steps below copy it to a temporary folder and walk through **plan → verify → review → approve → change → re-check**. They need Git and an installed package (see [Getting started](#getting-started)). They never call Orca or a model.

```bash
demo="$(mktemp -d)/review-demo"
cp -R examples/review_project "$demo"
git -C "$demo" init -q -b main
git -C "$demo" add .gitignore plan.json docs
git -C "$demo" -c user.name=example -c user.email=example@example.invalid commit -q -m base
git -C "$demo" tag base
args=(--tasks "$demo/plan.json" --results "$demo/results.json" --repo "$demo")

python -m orca_orchestrator.flow "${args[@]}" --dry-run    # 1. show the next task; runs nothing
python -m orca_orchestrator.flow "${args[@]}"              # 2. verify T-1, then T-2
python -m orca_orchestrator.review "${args[@]}"            # 3. changes, protected paths, requirement trace
python -m orca_orchestrator.review "${args[@]}" --approve  # 4. record your approval
echo "# changed after approval" >> "$demo/src/calc/ops.py"
python -m orca_orchestrator.review "${args[@]}"            # 5. expect exit 1 after changing the code
```

The last command deliberately exits **1**. Look for `재승인 필요` (approval expired). Both tasks now need fresh results because the worktree changed after verification. The [Korean walkthrough](README.ko.md#로컬-검증부터-승인까지) includes sample output and [recovery examples](README.ko.md#중단과-이어받기).

## Getting started

### Requirements

- Python 3.11 or newer
- Git, for `flow`, `review` and change mapping
- Optional: Textual `>=8.2.8,<9` for the interactive console, installed by the `tui` extra
- Orca is **not** needed for demo mode

### Install

```bash
git clone https://github.com/10-19-hh/orca-orchestrator.git
cd orca-orchestrator
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[tui]"   # leave out [tui] for the stdlib-only core and text screens
```

In Windows PowerShell, clone the repository and enter its directory as above. Then run the following commands. Use the same Python executable for later commands, or activate the virtual environment.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[tui]"
.\.venv\Scripts\python.exe -m orca_orchestrator --demo --once
```

### Demo mode

Demo mode replays bundled fixtures. It starts no processes for Orca, calls no model and needs no network.

```bash
python -m orca_orchestrator --demo                                     # interactive console (pixel yard)
python -m orca_orchestrator --demo --once                              # print the read-only status once
python -m orca_orchestrator --demo --demo-results failed --console     # detail console, failed-check scene
python -m orca_orchestrator --demo --demo-results worker --once --json # snapshot@1 JSON
python -m orca_orchestrator.preflight --demo                           # preflight; exits 1 because dispatch is blocked
```

- `--demo [connected|disconnected|unbound|invalid]` picks the Orca connection scene.
- `--demo-results` picks the task scene: `passed`, `failed`, `none`, `approved`, `changed`, `protected`, `interrupted`, `worker`, `worker-finishing` or `worker-exited`.
- In the pixel yard, `n` steps through mock scenes and `q` quits. Without Textual, the plain read-only screen opens instead.

### Your own plan

`init_plan` builds a validated `task-plan@1` draft from a goal and a task list. From your project root, preview a minimal plan or create a new file.

```bash
python -m orca_orchestrator.init_plan --goal "Validate plans" --acceptance "Reject cycles" --task T1 "Detect cycles"
python -m orca_orchestrator.init_plan --repo . --goal "Validate plans" --acceptance "Reject cycles" --task T1 "Detect cycles" --task T2 "Add regression tests" --depends-on T2 T1 --base HEAD --output plan.json
```

The goal becomes the requirement title (default ID `R-1`). All tasks link to it. T2 depends on T1. Each task defaults to the built-in `unit-tests`. Use `--check T2 unit-tests "Reject a two-task cycle"` to describe a condition. Descriptions never run as commands. See `--help` for task paths and protected paths.

`--output` accepts only a new JSON filename under `--repo` and requires hard-link support. Use a physical directory without links. Shell redirection can truncate existing files. Review and edit the draft, choose a fixed Git revision for a stable comparison, then use a fresh results filename. These commands run no checks and record no decision. With no results, `review` exits 1 because approval is blocked. To feed a draft to the supervised loop, save it outside the worktree and pass it to `loop start --tasks`; see [docs/loop-m1.md](docs/loop-m1.md#작업-계획-파일-planjson).

```bash
python -m orca_orchestrator.loop check-plan --tasks plan.json --results results.json --repo .
python -m orca_orchestrator.flow --dry-run --tasks plan.json --results results.json --repo .
python -m orca_orchestrator.review --tasks plan.json --results results.json --repo .
```

You can also open the console with the same plan.

```bash
python -m orca_orchestrator --tasks plan.json --results results.json --repo .
```

See the [sample plan](src/orca_orchestrator/fixtures/demo_task_plan.json) and [recorded results](src/orca_orchestrator/fixtures/demo_results_failed.json) for the file formats. Use `python -m orca_orchestrator.loop --help` to list session commands.

### Live read-only status inside Orca

Run `python -m orca_orchestrator` in an Orca terminal tab. It runs only `status --json` and `orchestration run-current --json`. It finds the Orca CLI through `ORCA_CLI_COMMAND`, the Windows default install path, or the `ORCA_CLI_BIN_DIR` that Orca terminals set. It never looks on `PATH`. The coordinator binding comes from the `ORCA_TERMINAL_HANDLE` that Orca provides.

The status adapter uses Orca 1.4.264 as its reference. Check the [1.4.322 compatibility notes](docs/orca-1.4.322-compatibility.md) before a live session. On 1.4.322, turn off **Switch accounts automatically** first so you can disable automatic resumption. Screenshots here use demo data.

### Orchestration graph

```bash
python -m orca_orchestrator.graph --demo approved                  # text summary of bundled synthetic records
python -m orca_orchestrator.graph --demo failed --task T-2         # what T-2 waits on
python -m orca_orchestrator.graph --demo changed --json            # orchestrator-graph@1 JSON
python -m orca_orchestrator.graph --tasks plan.json --results results.json --repo . --json
```

Experimental; independent review pending. With `--tasks`, it reads the local plan, results and Git state. A plan that cannot be read exits with code 2.

### Topology and office preview

```bash
python -m orca_orchestrator.topology --list                   # 20 synthetic scenes
python -m orca_orchestrator.topology --demo three-worktrees --text
python -m orca_orchestrator --topology-preview --demo         # interactive office preview; n = next step
python -m orca_orchestrator --topology-preview --demo --once  # text summary of the 11-step demo timeline
```

These are experimental; the review gate is BLOCKED. There are also live modes: `topology --live` and `--topology-preview` without `--demo`. Both poll Orca read-only. They were not run for this README update. Saving raw Orca responses is not supported.

### Running tests

```bash
PYTHONPATH=src:tests python -m unittest discover -s tests
```

The suite uses a fake Orca runner, bundled fixtures, local subprocesses and temporary Git repositories. It never calls Orca or a model. Textual UI tests are skipped when Textual is not installed. The [offline preview workflow](.github/workflows/preview.yml) runs the quick demo and a focused subset of tests. Run the full suite separately.

## Development status

| Area | Available on public `main` | Still open |
| --- | --- | --- |
| Local verification | Task plans, dependency checks, change review, approval records and recovery | Check that the plan and tests cover the intended requirements. |
| Supervised execution | Session limits, approved checks, usage tracking, cross-review and approval checks across sessions | Live M6 acceptance stopped at M6-1. The Codex review and remaining steps are pending. |
| Verification integrity (FR-06) | Standalone Git and Python analysis | Enforcement in the loop and approval paths remains separate work. |
| Requirement evidence (FR-07) | Task links, check results and change mapping | Per-criterion evidence and `task-plan@2` are outside this checkout. |
| Studio | Terminal console, experimental graph and topology preview | GUI integration and user acceptance are pending. |

## Roadmap

See the [product requirements](docs/PRD.md), [roadmap](docs/ROADMAP.md) and [integration board](docs/INTEGRATION_BOARD.md) for milestones and dependencies. The [M6 report](docs/mvp-acceptance-report.md) records the last live attempt. Later fixes to verification and session recovery still need live acceptance.

## Project structure

```text
src/orca_orchestrator/
  tasks/        task contract, progress, verification, flow, review, handoff, file locks
  orca/         Orca CLI adapter, command runners, Worker command contract, dispatch gate
  tui/          plain read-only screen, demo replay, snapshot collection
  console/      Textual console, pixel yard and office preview (optional `tui` extra)
  fixtures/     recorded and example Orca responses, demo plans and results
  loop/         supervised sessions, cross-review, approvals and recovery
  store/        SQLite storage for loop state and history
  integrity/    standalone Git and Python verification integrity checks
  init_plan.py, verify.py, flow.py, review.py, handoff.py, checks.py, preflight.py
  graph/        experimental read-only orchestration graph, orchestrator-graph@1 JSON
  topology/     experimental read-only workspace discovery, tracker, topology@1 JSON
  snapshot_document.py                                      snapshot@1 JSON
tests/          unittest suite (fake Orca runner, temporary Git repositories)
examples/       review_project, used in the walkthrough above
docs/           PRD, snapshot and topology contracts, Studio handoff, README images
design/         Orca Studio art direction, concept renders, studies, Living Workspace material
```

## Documentation

Most project documents are in Korean.

| Document | Contents |
| --- | --- |
| [README.ko.md](README.ko.md) | Korean manual with local examples, decision rules and exit codes |
| [docs/PRD.md](docs/PRD.md) | Product requirements v0.4.1: target architecture (§02), feasibility gate (§07), roadmap (§08) |
| [docs/orca_agent_orchestrator_PRD_v0.1.md](docs/orca_agent_orchestrator_PRD_v0.1.md) | Original PRD v0.1 |
| [Supervised loop](docs/loop-m1.md) | Setup, checks, dispatch conditions and recovery |
| [Parallel sessions](docs/loop-m2.md) · [SQLite setup](docs/loop-m3.md) | Separate worktrees and session storage |
| [Storage](docs/store.md) | Session persistence, import and export |
| [Verification integrity](docs/verification-integrity.md) | Baselines, verdicts, JSON output and detection limits |
| [Orca compatibility](docs/orca-1.4.322-compatibility.md) | Version checks, account settings and environment guards |
| [docs/snapshot-v1.md](docs/snapshot-v1.md) | `snapshot@1` JSON contract |
| [docs/graph-foundation/g1-contract.md](docs/graph-foundation/g1-contract.md) | `orchestrator-graph@1` contract (experimental) |
| [docs/graph-foundation/g1-implementation-report.md](docs/graph-foundation/g1-implementation-report.md) | Implementer record for G1 (not an independent verdict) |
| [docs/ORCA_STUDIO_HANDOFF.md](docs/ORCA_STUDIO_HANDOFF.md) | Orca Studio Living Workspace plan and approval boundaries |
| [design/orca-studio/art-direction/SPEC.md](design/orca-studio/art-direction/SPEC.md) | Phase 2 art direction specification |
| [design/orca-studio/](design/orca-studio/) | Concept renders and studies; open `index.html` locally in a browser |

Phase 2.7 (experimental; review gate BLOCKED):

| Document | Contents |
| --- | --- |
| [docs/workspace-topology-v1.md](docs/workspace-topology-v1.md) | `topology@1` contract |
| [docs/workspace-topology-audit.md](docs/workspace-topology-audit.md) | What was confirmed against a real Orca install |
| [docs/ambient-agent-behavior.md](docs/ambient-agent-behavior.md) | How observations become mascot behavior |
| [Living Workspace design package](design/orca-studio/living-workspace/README.md) | Layout, character, behavior and asset specifications |
| [docs/ORCA_STUDIO_PHASE_2_7_R.md](docs/ORCA_STUDIO_PHASE_2_7_R.md) | Implementer record for Phase 2.7-R (not an independent verdict) |
| [Independent review report](https://github.com/10-19-hh/orca-orchestrator/blob/ebbeb6edf78c96f9b797e0a6505705e9e0174788/docs/studio-r2/evidence/independent-review/REPORT_ORIGINAL.md) | Last review verdict; kept on the fix branch |

## Limitations

- **Dispatch and billing.** The supervised loop has run real Workers. Its human billing confirmations do not establish the actual billing path. In the separate Claude 4-B experiment, subscription authentication remained unverified and billing was inconclusive. Codex 4-C is pending.
- **Subscription authentication and billing are not guaranteed.** Real dispatch is meant to use only usage included in your subscription, after you sign in to the official CLI and turn off extra usage and auto-recharge. The tool never switches to API keys or buys credits. Whether automated task delivery through Orca complies with each plan's terms has not been confirmed from public sources.
- **Verification scope.** Review the plan and its checks before use. Multi-provider sessions require a cross-review and human model confirmation. Final merge approval is separate.
- **Recovery risk.** A [macOS test](docs/mvp-acceptance/macos-verification/VERIFICATION.md#6-finding) showed that a one-byte store could be reinitialized and a fake Worker started. Preserve suspect state and pause dispatch. [PR #20](https://github.com/10-19-hh/orca-orchestrator/pull/20) reports failures in the same store tests on Linux.
- **Version coverage.** The adapter pins Orca 1.4.264 by default. CLI flags alone do not establish compatibility with 1.4.322.
- **Terminal UI.** The console's colors, half-block alignment and mouse input have not yet been confirmed by hand inside a real Orca tab. The UI text is Korean only.
- **Orchestration graph limits.** Not independently reviewed. It was checked on synthetic inputs; real user plans, Windows paths and large plans have not been tested. It does not read its input files atomically.
- **Read-only topology limits.** Real session ends, identity after restart or reconnect, detailed work state, event streams and the link between Workers and sessions were not confirmed against Orca. Those fields stay `unknown` or `not_implemented`. Known defects: long runs accumulate session and seat records without a limit, replaced conversations can leave duplicate desks, and some sessions are shown in the wrong state or room. See the [finding matrix](https://github.com/10-19-hh/orca-orchestrator/blob/ebbeb6edf78c96f9b797e0a6505705e9e0174788/docs/studio-r2/FINDING_MATRIX.md).
- **Studio renderer.** This checkout includes terminal previews and design studies. The desktop GUI prototype is developed separately.

## Contributing

See the [contribution guide](CONTRIBUTING.md) for setup, focused tests and the pull request checklist. English and Korean are welcome.

- **Large changes** (new features, architecture, data contracts such as `snapshot@1`, `orchestrator-graph@1` or `topology@1`): open an issue to discuss the change before sending a pull request.
- **Small changes** (bug fixes, documentation fixes and clarifications): pull requests are welcome directly.

Keep the project's safety boundaries in place. That means no code path that dispatches Workers without the existing gate and approvals, no committed credentials, and no machine-specific paths in documents or fixtures.

## License

Released under the [MIT License](LICENSE).

## Disclaimer

Orca Orchestrator is an independent project. It is not affiliated with, endorsed by or sponsored by the makers of Orca, Anthropic (Claude, Claude Code) or OpenAI (Codex). Those product names are used only to describe what this tool works with. The Claude and Codex mascots are small pixel drawings made for this project and are not official artwork.
