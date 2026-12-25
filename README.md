# Orca Orchestrator

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
![Status: early development preview](https://img.shields.io/badge/status-early%20development%20preview-orange.svg)

**Did the tests pass on the code you’re about to approve?**

A coding agent finishes a task in one Git worktree. The checks pass. Then another edit lands. Orca Orchestrator ties each result to the code it checked, flags work that needs to be verified again, and leaves final approval to a person.

This local Python tool checks task dependencies and runs verification commands. It works alongside Orca, a desktop app for running Claude Code and Codex in separate terminal tabs and worktrees. **Orca Studio** is an early preview of a pixel-art view of those sessions.

[Install](#getting-started) · [Try the offline demo](#demo-mode) · [Walk through a review](#workflow) · [Review logic](src/orca_orchestrator/tasks/review.py)

> [!IMPORTANT]
> **Development preview.** Only the [supervised loop](docs/mvp-acceptance.md) can dispatch Claude or Codex Workers. It requires an allowed worktree, billing confirmations and human session approval. Live M6 acceptance stopped during verification. See [progress and open checks](docs/mvp-acceptance-report.md).

**English** · [한국어](README.ko.md)

<p align="center">
  <img src="docs/images/pixel-yard-demo.png" width="860"
       alt="Pixel-art terminal UI: a blue Codex mascot and an orange Claude mascot in a dark room with a desk. A speech bubble and an inbox list ask the user to confirm that task T-2's last run has stopped.">
</p>
<p align="center"><sub>
  The interactive console on <code>main</code>, started with <code>--demo</code>. It replays bundled fixtures and never calls Orca or a model.<br>
  Here a demo task's last run could not be confirmed as stopped, so the console asks for a check and will not run the task again.<br>
  The mascots show task state; they are not agents. The UI text is currently Korean.
</sub></p>

## Why Orca Orchestrator?

Running several coding agents at once shifts the hard part from writing code to keeping track of it:

- Work is spread across worktrees and terminal tabs, and it is hard to tell which session is doing what.
- An agent saying "done" is not the same as a verified result.
- Test runs, diffs and review notes end up scattered across sessions.
- After an interruption, it is unclear what finished, what is still running and what is safe to restart.
- The moment a human should approve is easy to miss, or to skip.

Orca Orchestrator does not try to automate everything. It makes each step traceable and checkable:

- **Evidence over self-reports.** A task is complete only when its checks pass against the current code. An agent's own claims never count as evidence.
- **Humans approve.** Verification can pass on its own, but only a person can record the final decision. If the code or the plan changes afterwards, the approval no longer counts and has to be given again.
- **Unknown stays unknown.** When the tool cannot confirm that a run has stopped, it says so and refuses to run that task again rather than guessing.
- **Local-first, read-only toward Orca.** Plans, results and approvals are plain JSON files next to your repository. Orca is only queried, never changed.

## Features

### Available on `main`

**Orchestration core** (Python standard library only)

- **Task contract.** One JSON plan holds the requirements, tasks, dependencies and checks. Before anything runs, the plan is rejected if it has duplicate IDs, undefined references, dependency cycles or tasks without checks.
- **Local verification.** `verify` runs one built-in check (`unit-tests`: `python -m unittest discover -s tests`, without a shell) and records pass or fail from the exit code. Each result stores fingerprints of the check and of the source code it ran against. If either one changes, the result is marked *re-check needed*.
- **Deterministic flow.** `flow` picks the next ready task in plan order and verifies it. It stops at the first failure, timeout or recording problem. It never retries a failed check by itself, and it resumes from saved results.
- **Change review and requirement trace.** `review` maps every file changed since the plan's `base` revision to the task that owns it. It flags changes that belong to no task and edits to protected paths. It traces each requirement through its tasks and checks to the results and the code they verified.
- **Human approval.** Approval is recorded only through `review --approve` or the console's approve dialog, and only when nothing is blocking it. If code, plan or changed files change later, the approval turns into *re-approval needed*. There is no auto-approval.
- **Handoff and recovery.** Each run leaves an execution record with its scope, base revision, code fingerprint, run ID, completed and remaining checks, and next action. OS file locks allow one session per task. If a run's end cannot be confirmed, the task cannot run again until a person records `handoff --confirm-stopped`.

**Orca integration** (read-only)

- **Status adapter.** Read-only status commands talk to Orca through an allow-list runner that permits only `status --json` and `orchestration run-current --json`. `handoff --observe` additionally permits the read-only `worker-show`. The adapter's run-creation call, tested in an early experiment, cannot be reached from any command. It targets the Orca 1.4.264 CLI.
- **Worker preflight.** `preflight` shows the provider, terminal binding, run, task and the exact `worker-start` command it *would* send. It also lists every blocking reason (approval, authentication, billing, policy, contract). It never sends anything.
- **Worker lifecycle model.** Reads `worker-show` states and treats task settlement, process liveness and terminal release as separate facts. It is tested with a fake runner and fixtures modeled on one observed Claude run.
- **`snapshot@1`.** `--once --json` prints the whole read-only state as one stable JSON document, for future GUIs ([contract](docs/snapshot-v1.md)).

**Terminal UI** (optional [Textual](https://textual.textualize.io/) extra)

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

Phase 2.7 is merged into `main`, but its independent review gate remains **BLOCKED**. The last [independent review](https://github.com/10-19-hh/orca-orchestrator/blob/ebbeb6edf78c96f9b797e0a6505705e9e0174788/docs/studio-r2/evidence/independent-review/REPORT_ORIGINAL.md) returned *REMEDIATION REQUIRED* for this code. Candidate fixes are on [`fix/studio-r2`](https://github.com/10-19-hh/orca-orchestrator/tree/fix/studio-r2); they are not merged and await independent re-review. Live acceptance has not been run (see [Development status](#development-status)).

- **Workspace topology (`topology@1`).** Read-only discovery of the repositories, worktrees, tabs, terminal panes and agent sessions that Orca and Git report. It is exported as JSON with paths, terminal handles, titles and conversation text left out.
- **Session identity and lifecycle tracking.** A tracker follows sessions across polls. A session that disappears is marked `missing` or `unknown` instead of being dropped, and only the synthetic demo ever marks one as ended: Orca does not report session ends. The independent review found identity, retention and host-scope defects in this tracker, so do not rely on it yet.
- **Live / Recorded / Demo sources.** *Live* polls the running Orca read-only and is the only source that reflects real sessions. *Recorded* replays previously saved responses. *Demo* plays 20 synthetic scenes. Recorded and Demo output is never evidence of current live state.
- **Topology Preview.** An experimental office view with one room per worktree, and one desk and one mascot per observed session.

## Orca Studio

Orca Studio aims to be a pixel-art workspace that grows with your development environment. At a glance it should show which worktrees and agent sessions exist, and which of them need you.

| Piece | Where | Status |
| --- | --- | --- |
| Pixel yard TUI with two fixed mascots | `main` | Preview |
| Topology Preview: one room per worktree, a desk and mascot per session | `main` | Preview; review gate BLOCKED |
| Code-drawn concept renders, character and state studies | `main`, [`design/orca-studio/`](design/orca-studio/) | Exploratory, not final art |
| Living Workspace layout studies and specifications | `main` | Awaiting review |
| Master concept art: Concept C, Walnut Developer Studio | `main` | Candidates, none approved |
| Interactive GUI (React, TypeScript, PixiJS) | none yet | Planned |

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

The Living Workspace direction is a cozy isometric developer office. **Concept C, Walnut Developer Studio**, is the working default for the master concept art: warm greige walls, dark walnut desks, an oak floor and a central desk cluster. The current candidates are AI-generated images ([art-track notes](design/orca-studio/art-track/phase-2.8-a/README.md)). None is approved, and a revised C v3 is the next step. No production assets exist yet.

## Architecture

### Current (`main`)

```mermaid
flowchart LR
    human(["Human operator"]) --> cli["CLI and Textual console<br/>verify · flow · review · handoff · preflight"]

    subgraph core["Orchestration core (stdlib only)"]
        contract["Task contract<br/>and dependency checks"] --> verification["Local verification<br/>unit-tests check"]
        verification --> reviewgate["Review gate<br/>changes · protected paths · trace"]
        reviewgate --> approval["Human approval record"]
        records["Execution records<br/>handoff · file locks"]
    end

    subgraph orcaint["Orca integration"]
        adapter["Read-only adapter<br/>status · run-current"]
        workers["Worker command builder<br/>and lifecycle model"] --> gate{"Dispatch gate<br/>closed"}
    end

    cli --> core
    cli --> adapter
    cli --> workers
    core <--> store[("Plan, results and records<br/>JSON next to the repository")]
    core --> snapshot["snapshot@1 JSON"]
    adapter -->|"read-only CLI calls"| orca[["Orca CLI and Runtime"]]
```

The diagram covers the read-only path. `preflight` and `WorkDispatcher` cannot send `worker-start`. The [supervised loop](docs/loop-m1.md) uses a separate session gate.

### Workspace topology (`main`, experimental)

```mermaid
flowchart LR
    orcacli[["Orca CLI<br/>5 read-only commands"]] --> discovery["Discovery<br/>allow-listed commands"]
    gitwt[["git worktree list"]] --> discovery
    discovery --> parse["Parse"] --> tracker["Topology tracker<br/>identity · lifecycle · intent"]
    tracker --> topodoc["topology@1 JSON<br/>no paths, handles or titles"]
    topodoc --> preview["Topology Preview<br/>rooms · desks · mascots"]
```

### Target

This is the direction in the [PRD](docs/PRD.md) and the [Studio handoff](docs/ORCA_STUDIO_HANDOFF.md). Most of it is **not implemented**.

```mermaid
flowchart LR
    input["PRD, repository<br/>and policy"] --> planner["PRD parser<br/>task graph"]

    subgraph control["Control plane (this project)"]
        planner --> scheduler["Scheduler"]
        policy["Quota and policy"] --> scheduler
        state[("State store")] <--> scheduler
        scheduler --> orcaadapter["Orca adapter"]
        verifygate["Verification gate"] -->|"fail or rework"| scheduler
        crossreview["Independent cross-review"]
    end

    subgraph execution["Execution plane (Orca)"]
        claude["Claude Code worker"]
        codex["Codex worker"]
    end

    orcaadapter --> claude & codex
    claude & codex --> evidence["Diffs, tests<br/>and run evidence"] --> verifygate
    verifygate --> crossreview --> approve(["Human approval"])
    control -.->|"snapshot@1 · topology@1"| studio["Orca Studio GUI<br/>React · TypeScript · PixiJS"]
```

## Workflow

| Step | What `main` does today |
| --- | --- |
| 1. Task plan | You write it by hand as JSON: `requirements`, `tasks`, `depends_on`, `checks`, plus optional `base`, `paths` and `protected_paths`. Generating plans from a PRD is planned. |
| 2. Dependency validation | Automatic. An invalid plan is rejected before anything runs. |
| 3. Execution | Done by you, or by an agent you run yourself. Dispatching Workers through Orca is blocked. |
| 4. Verification | `flow` and `verify` run the `unit-tests` check locally. Other check types are listed in the plan but are not run automatically. |
| 5. Evidence | Results with check and code fingerprints, flow status and execution records, all stored as JSON next to the results file. |
| 6. Review | `review` shows changed files, protected paths and the requirement trace. Independent cross-model review is planned. |
| 7. Human approval | `review --approve` works only when nothing is blocking. Later changes cancel the approval. |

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
python -m orca_orchestrator "${args[@]}" --once            # 5. T-1 needs a re-check; approval needs renewal
```

The output is in Korean. [README.ko.md](README.ko.md) has annotated transcripts of every step, the decision rules and the exit codes. It also covers the interruption and handoff walkthrough.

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

These steps were checked on macOS with Python 3.11. For Windows PowerShell, see the commands in [README.ko.md](README.ko.md).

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

On this branch, `init_plan` builds a validated `task-plan@1` draft from one goal and the tasks you specify. From your project root, preview a minimal plan on stdout or create a new file.

```bash
python -m orca_orchestrator.init_plan --goal "Validate plans" --acceptance "Reject cycles" --task T1 "Detect cycles"
python -m orca_orchestrator.init_plan --repo . --goal "Validate plans" --acceptance "Reject cycles" --task T1 "Detect cycles" --task T2 "Add regression tests" --depends-on T2 T1 --base HEAD --output plan.json
```

The goal becomes the requirement title (default ID `R-1`). All tasks link to it. T2 depends on T1. Each task defaults to the built-in `unit-tests`. Use `--check T2 unit-tests "Reject a two-task cycle"` to describe a condition. Descriptions never run as commands. See `--help` for task paths and protected paths.

`--output` accepts only a new JSON filename under `--repo` and requires hard-link support. Use a physical directory without links. Shell redirection can truncate existing files. Review and edit the draft, choose a fixed Git revision for a stable comparison, then use a fresh results filename. These commands run no checks and record no decision. With no results, `review` exits 1 because approval is blocked. To feed a draft to the supervised loop, save it outside the worktree and pass it to `loop start --tasks`; see [docs/loop-m1.md](docs/loop-m1.md#작업-계획-파일-planjson).

```bash
python -m orca_orchestrator.flow --dry-run --tasks plan.json --results results.json --repo .
python -m orca_orchestrator.review --tasks plan.json --results results.json --repo .
```

You can also open the console with the same plan.

```bash
python -m orca_orchestrator --tasks plan.json --results results.json --repo .
```

For the file formats, see [`demo_task_plan.json`](src/orca_orchestrator/fixtures/demo_task_plan.json), [`demo_results_failed.json`](src/orca_orchestrator/fixtures/demo_results_failed.json) and the example plan above. Each command has `--help`. The commands are `init_plan`, `verify`, `flow`, `review`, `handoff` and `preflight`.

### Live read-only status inside Orca

Run `python -m orca_orchestrator` in an Orca terminal tab. It runs only `status --json` and `orchestration run-current --json`. It finds the Orca CLI through `ORCA_CLI_COMMAND`, the Windows default install path, or the `ORCA_CLI_BIN_DIR` that Orca terminals set. It never looks on `PATH`. The coordinator binding comes from the `ORCA_TERMINAL_HANDLE` that Orca provides.

The verified CLI version is Orca 1.4.264. The project notes also report an earlier read-only `--once` check in an Orca 1.4.268 terminal on macOS, which the screen labels as an unverified version. Live mode was not re-run for this README update. All screenshots in this README come from demo mode; no live-session screenshot is published.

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

The suite uses a fake Orca runner, bundled fixtures, local subprocesses and temporary Git repositories. It never calls Orca or a model. Textual UI tests are skipped when Textual is not installed. No CI is configured yet, so tests run locally.

## Development status

Status as of 2026-12-01. *Implemented* means implemented on `main` and covered by local tests. It does not mean production-ready.

| Area | Status | Branch | Notes |
| --- | --- | --- | --- |
| Orchestration core (contract, flow, review, handoff) | Implemented | `main` | Local, sequential, one task per session |
| Task dependency validation | Implemented | `main` | Duplicate IDs, unknown references, cycles |
| Local verification | Implemented | `main` | Built-in `unit-tests` and project checks from an approved allowlist |
| Evidence and approval flow | Implemented | `main` | Approval is always manual |
| Read-only Orca status adapter | Implemented | `main` | Targets the Orca 1.4.264 CLI |
| Snapshot contract (`snapshot@1`) | Implemented | `main` | Live Worker observation is `not_implemented` |
| Orchestration graph (`orchestrator-graph@1`, G1) | Experimental | `main` | Read-only projection of core verdicts; independent review pending |
| Pixel yard and detail console | Preview | `main` | Interactive use inside a real Orca tab not yet confirmed |
| Claude Worker | Supervised | `main` | M6-1 implementation and recovery observed. Verification timed out. Step 0 experiment 4-B remains PARTIAL. |
| Codex Worker | Supervised | `main` | Used in M2. Live M6 review is pending and experiment 4-C is on hold. |
| Usage and quota tracking | Partial | `main` | SQLite loop sessions use recorded observations. Missing or expired readings are unknown. |
| Workspace topology (`topology@1`) | Experimental | `main` | Feasibility audit result: partially feasible |
| Living Workspace preview | Preview | `main` | Synthetic demo and read-only live polling; live acceptance not run |
| Session lifecycle reliability (Phase 2.7-R / R2) | Blocked | `main`; fixes on `fix/studio-r2` | Last independent review: REMEDIATION REQUIRED. Fixes are unmerged and await independent re-review. |
| Production pixel-art assets | Planned | none | Concept candidates are not approved |
| React/PixiJS GUI | Planned | none | No frontend code yet |
| PRD-driven orchestration MVP | In progress | `main` | Supervised loop through M6-1, including cross-review. Live end-to-end acceptance is incomplete. |

Neither the merge nor passing tests lift the BLOCKED gate. Only an independent re-review can.

## Roadmap

The [current priority](docs/ROADMAP.md#31-현재-우선순위-2026-12-25) is safe recovery and supervised acceptance. The tracks below describe longer-term dependencies. New pixel yard features are deferred. Studio remains a separate decision.

**Studio track**

1. **Phase 2.7-R2: session identity and lifecycle reliability.** Fix the defects from the independent review (N01–N13): session identity, bounded records and seats, host scope, observation order and a separate contract version. Candidate fixes are on [`fix/studio-r2`](https://github.com/10-19-hh/orca-orchestrator/tree/fix/studio-r2).
2. Independent re-review of those fixes, then merge into `main`.
3. Live acceptance testing, with real sessions being added and changing state.
4. **Phase 2.8-A: Walnut Developer Studio art direction.** Produce Concept C v3 and get it approved.
5. Production asset pipeline: modular environment and furniture assets, Claude and Codex sprite sheets.
6. Interactive workspace GUI in React, TypeScript and PixiJS, with navigation and ambient behavior.
7. Desktop packaging (Tauri is a candidate).

**Orchestration track** ([PRD v0.4.1](docs/PRD.md))

- **Graph G1: independent review** of the read-only orchestration graph, before later graph work builds on it.
- **Phase 2: real Worker validation.** Outside the supervised loop, further Step 0 Worker trials require experiment 4-A to pass and separate approval for each run. That covers the remaining Claude checks and Codex 4-C, followed by the feasibility gate. This phase also adds a state store, reconciliation, idempotency and sequential execution.
- **Phase 3: PRD-driven MVP.** Requirement IDs and a task graph from a PRD, evidence per requirement, independent cross-review and final approval, all end to end.
- **Phase 4: evaluation.** Real usage observation, routing comparison, and cost, success-rate and intervention metrics.

## Project structure

```text
src/orca_orchestrator/
  tasks/        task contract, progress, verification, flow, review, handoff, file locks
  orca/         Orca CLI adapter, command runners, Worker command contract, dispatch gate
  tui/          plain read-only screen, demo replay, snapshot collection
  console/      Textual console, pixel yard and office preview (optional `tui` extra)
  fixtures/     recorded and example Orca responses, demo plans and results
  verify.py, flow.py, review.py, handoff.py, preflight.py   CLI entry points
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
| [README.ko.md](README.ko.md) | Detailed manual: every command with sample output, decision rules, exit codes |
| [docs/PRD.md](docs/PRD.md) | Product requirements v0.4.1: target architecture (§02), feasibility gate (§07), roadmap (§08) |
| [docs/orca_agent_orchestrator_PRD_v0.1.md](docs/orca_agent_orchestrator_PRD_v0.1.md) | Original PRD v0.1 |
| [docs/loop-m1.md](docs/loop-m1.md) | Supervised automatic loop (MVP M1): setup, human points, dispatch gate |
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
- **Studio renderer.** The current previews are terminal renderers. There is no production art and no GUI application.

## Contributing

There is no separate contributing guide yet.

- **Large changes** (new features, architecture, data contracts such as `snapshot@1`, `orchestrator-graph@1` or `topology@1`): open an issue to discuss the change before sending a pull request.
- **Small changes** (bug fixes, documentation fixes and clarifications): pull requests are welcome directly.

Keep the project's safety boundaries in place. That means no code path that dispatches Workers without the existing gate and approvals, no committed credentials, and no machine-specific paths in documents or fixtures.

## License

Released under the [MIT License](LICENSE).

## Disclaimer

Orca Orchestrator is an independent project. It is not affiliated with, endorsed by or sponsored by the makers of Orca, Anthropic (Claude, Claude Code) or OpenAI (Codex). Those product names are used only to describe what this tool works with. The Claude and Codex mascots are small pixel drawings made for this project and are not official artwork.
