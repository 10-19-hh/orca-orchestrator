# Orca Orchestrator

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
![Status: early development preview](https://img.shields.io/badge/status-early%20development%20preview-orange.svg)

**Evidence-driven orchestration for AI coding agents, with a human approving every final change.**

Plan tasks. Verify results. Review the evidence. Keep humans in control.

Orca Orchestrator is a local-first Python control plane for coding agents such as Claude Code and Codex. It runs alongside Orca, a desktop app that runs coding agents in Git worktrees and terminal tabs. It checks a task plan's dependencies and verifies each task with deterministic local checks. Every result is tied to the exact code it ran against. A final change counts as approved only after a person approves it.

**Orca Studio** is the project's visual side: a pixel-art workspace for watching coding sessions across repositories, worktrees and agent terminals. It is at an early preview stage.

> [!IMPORTANT]
> **Early-stage development preview.** Worker dispatch is turned off in this build. Orca Orchestrator reads Orca's state and builds the exact Worker command, but never starts a Worker or sends work to a model. See [Limitations](#limitations).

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

- **Status adapter.** Every command talks to Orca through an allow-list runner that permits only `status --json` and `orchestration run-current --json`. `handoff --observe` additionally permits the read-only `worker-show`. The adapter's run-creation call, tested in an early experiment, cannot be reached from any command. It targets the Orca 1.4.264 CLI.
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

### On the development branch

The [`phase-2.7-living-workspace`](https://github.com/10-19-hh/orca-orchestrator/tree/phase-2.7-living-workspace) branch adds workspace observability. It is **not merged into `main`**, and its independent review gate is currently **BLOCKED** (see [Development status](#development-status)).

- **Workspace topology (`topology@1`).** Read-only discovery of the repositories, worktrees, tabs, terminal panes and agent sessions that Orca and Git report. It is exported as JSON with paths, terminal handles, titles and conversation text left out.
- **Session identity and lifecycle tracking.** A tracker follows sessions across polls. A session that disappears is marked `missing` or `unknown` instead of being dropped, and is meant to count as ended only on explicit evidence. The independent review found cases where the current code breaks this rule, so this is still work in progress.
- **Live / Recorded / Demo sources.** *Live* polls the running Orca read-only and is the only source that reflects real sessions. *Recorded* replays previously saved responses. *Demo* plays 18 synthetic scenes. Recorded and Demo output is never evidence of current live state.
- **Topology Preview.** An experimental office view with one room per worktree, and one desk and one mascot per observed session.

## Orca Studio

Orca Studio aims to be a pixel-art workspace that grows with your development environment. At a glance it should show which worktrees and agent sessions exist, and which of them need you.

| Piece | Where | Status |
| --- | --- | --- |
| Pixel yard TUI with two fixed mascots | `main` | Preview |
| Topology Preview: one room per worktree, a desk and mascot per session | development branch | Preview; review gate BLOCKED |
| Code-drawn concept renders, character and state studies | `main`, [`design/orca-studio/`](design/orca-studio/) | Exploratory, not final art |
| Living Workspace layout studies and specifications | development branch | Awaiting review |
| Master concept art: Concept C, Walnut Developer Studio | development branch | Candidates, none approved |
| Interactive GUI (React, TypeScript, PixiJS) | none yet | Planned |

<p align="center">
  <img src="docs/images/topology-preview-demo.png" width="860"
       alt="Pixel-art office with four desks. Two mascots sit working at their desks, one Codex mascot shows an attention mark, and one Claude mascot idles in the shared area. A side panel lists the room and its four sessions.">
</p>
<p align="center"><sub>
  Topology Preview from the development branch (<code>3d59272</code>), synthetic DEMO scene <code>four-sessions</code>. These are not real sessions.<br>
  Two sessions report work and sit at their desks, one waits for the user (<code>!</code>), and one is idle in the shared area. Its seat stays reserved.
</sub></p>

### How the workspace maps to the studio

| Development environment | Studio representation | Status |
| --- | --- | --- |
| Repository | Studio | Recorded in `topology@1`; no studio-level view yet |
| Git worktree | Room | Development preview: one office per worktree, switched with `[` and `]` |
| Orca tab | Area inside a room | Planned: tabs are recorded in `topology@1` but not drawn |
| Observed agent session | Workstation (desk) and mascot | Development preview: a seat stays fixed for the session's lifetime |
| Codex session | Codex mascot | Development preview |
| Claude session | Claude mascot | Development preview |
| Session with an unknown provider | Grey mascot | Development preview |
| Plain terminal | Never a mascot | Development preview |

On `main`, the pixel yard always has exactly one Codex mascot and one Claude mascot. They reflect local task state, not live agent sessions.

### Principles

- **A visible mascot does not mean work is happening.** A mascot sits at its desk only while Orca reports that session as working. Typing, thinking or building are never animated, because Orca does not report them.
- **A missing observation is not a termination.** A session that drops out of a poll keeps its seat and is shown as unobservable. It leaves only when there is explicit evidence that it ended.
- **Unknown states stay unknown.** A provider that cannot be identified is shown as unknown. It is never guessed from a tab title.
- **Visualization is read-only.** The studio never types into terminals, starts or stops sessions, or dispatches work.

> [!NOTE]
> These are design rules. The independent review of the development branch found places where the current topology core does not yet follow them. Examples are treating a pseudo-terminal exit or a removed worktree as the end of a session. The fixes are tracked as Phase 2.7-R.

### Art direction

Phase 2 explored three code-drawn concepts (A, B and C) along with character, environment and state studies. They are kept as records in [`design/orca-studio/`](design/orca-studio/) and are **not final art**. An earlier commit message calls Concept A approved, but the later [Studio handoff](docs/ORCA_STUDIO_HANDOFF.md) supersedes that.

The Living Workspace direction on the development branch is a cozy isometric developer office. **Concept C, Walnut Developer Studio**, is the working default for the master concept art: warm greige walls, dark walnut desks, an oak floor and a central desk cluster. The current candidates are AI-generated images kept on the development branch ([art-track notes](https://github.com/10-19-hh/orca-orchestrator/blob/phase-2.7-living-workspace/design/orca-studio/art-track/phase-2.8-a/README.md)). None is approved, and a revised C v3 is the next step. No production assets exist yet.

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

The dispatch gate is closed by default, and this build has no code path that sends `worker-start`.

### Development branch additions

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

```bash
python -m orca_orchestrator --tasks plan.json --results results.json --repo .
```

For the file formats, see [`demo_task_plan.json`](src/orca_orchestrator/fixtures/demo_task_plan.json), [`demo_results_failed.json`](src/orca_orchestrator/fixtures/demo_results_failed.json) and the example plan above. Each command has `--help`. The commands are `verify`, `flow`, `review`, `handoff` and `preflight`.

### Live read-only status inside Orca

Run `python -m orca_orchestrator` in an Orca terminal tab. It runs only `status --json` and `orchestration run-current --json`. It finds the Orca CLI through `ORCA_CLI_COMMAND`, the Windows default install path, or the `ORCA_CLI_BIN_DIR` that Orca terminals set. It never looks on `PATH`. The coordinator binding comes from the `ORCA_TERMINAL_HANDLE` that Orca provides.

The verified CLI version is Orca 1.4.264. The project notes also report an earlier read-only `--once` check in an Orca 1.4.268 terminal on macOS, which the screen labels as an unverified version. Live mode was not re-run for this README update. All screenshots in this README come from demo mode; no live-session screenshot is published.

### Development branch preview

```bash
git switch phase-2.7-living-workspace                         # not merged; review gate BLOCKED
python -m orca_orchestrator.topology --list                   # 18 synthetic scenes
python -m orca_orchestrator.topology --demo three-worktrees --text
python -m orca_orchestrator --topology-preview --demo         # interactive office preview; n = next step
python -m orca_orchestrator --topology-preview --demo --once  # text summary of the 11-step demo timeline
```

The branch also has live modes: `topology --live` and `--topology-preview` without `--demo`. Both poll Orca read-only. They were not run for this README update. The branch is changing quickly, so check its own documents for the current options.

### Running tests

```bash
PYTHONPATH=src:tests python -m unittest discover -s tests
```

The suite uses a fake Orca runner, bundled fixtures, local subprocesses and temporary Git repositories. It never calls Orca or a model. Textual UI tests are skipped when Textual is not installed. No CI is configured yet, so tests run locally.

## Development status

Status as of 2026-11-29. *Implemented* means implemented on `main` and covered by local tests. It does not mean production-ready.

| Area | Status | Branch | Notes |
| --- | --- | --- | --- |
| Orchestration core (contract, flow, review, handoff) | Implemented | `main` | Local, sequential, one task per session |
| Task dependency validation | Implemented | `main` | Duplicate IDs, unknown references, cycles |
| Local verification | Implemented | `main` | Only the `unit-tests` check runs automatically |
| Evidence and approval flow | Implemented | `main` | Approval is always manual |
| Read-only Orca status adapter | Implemented | `main` | Targets the Orca 1.4.264 CLI |
| Snapshot contract (`snapshot@1`) | Implemented | `main` | Live Worker observation is `not_implemented` |
| Pixel yard and detail console | Preview | `main` | Interactive use inside a real Orca tab not yet confirmed |
| Claude worker integration | Blocked | `main` | Command builder and lifecycle model are tested with fakes. One separately approved experiment run was PARTIAL. No send path exists. |
| Codex worker integration | Blocked | `main` | Command builder only; the Codex experiment (4-C) is on hold |
| Usage and quota tracking | Planned | none | Always shown as unknown |
| Workspace topology (`topology@1`) | Experimental | development | Feasibility audit result: partially feasible |
| Living Workspace preview | Preview | development | Synthetic demo and read-only live polling |
| Session lifecycle reliability (Phase 2.7-R) | Blocked | development | Independent review gate BLOCKED. Fixes are in progress and a re-review is pending. |
| Production pixel-art assets | Planned | none | Concept candidates are not approved |
| React/PixiJS GUI | Planned | none | No frontend code yet |
| PRD-driven orchestration MVP | Planned | none | PRD parsing, cross-review and end-to-end execution |

Passing tests on the development branch do not lift the BLOCKED gate. Only an independent re-review can.

## Roadmap

There are two tracks. Order follows the project documents, and no dates are committed.

**Studio track**

1. **Phase 2.7-R: session identity and lifecycle reliability.** Fix the defects from the independent review: session-end detection, identity across hosts and partial poll failures, freshness, and the boundaries for raw recordings and the read-only allow-list.
2. Independent re-review of the topology core.
3. Live acceptance testing, with real sessions being added and changing state.
4. **Phase 2.8-A: Walnut Developer Studio art direction.** Produce Concept C v3 and get it approved.
5. Production asset pipeline: modular environment and furniture assets, Claude and Codex sprite sheets.
6. Interactive workspace GUI in React, TypeScript and PixiJS, with navigation and ambient behavior.
7. Desktop packaging (Tauri is a candidate).

**Orchestration track** ([PRD v0.3](docs/PRD.md))

- **Phase 2: real Worker validation.** Real Worker runs happen only after experiment 4-A passes and each run gets its own approval. That covers the remaining Claude checks and Codex 4-C, followed by the feasibility gate. This phase also adds a state store, reconciliation, idempotency and sequential execution.
- **Phase 3: PRD-driven MVP.** Requirement IDs and a task graph from a PRD, evidence per requirement, independent cross-review and final approval, all end to end.
- **Phase 4: evaluation.** Real usage observation, routing comparison, and cost, success-rate and intervention metrics.

## Project structure

```text
src/orca_orchestrator/
  tasks/        task contract, progress, verification, flow, review, handoff, file locks
  orca/         Orca CLI adapter, command runners, Worker command contract, dispatch gate
  tui/          plain read-only screen, demo replay, snapshot collection
  console/      Textual console and pixel yard (optional `tui` extra)
  fixtures/     recorded and example Orca responses, demo plans and results
  verify.py, flow.py, review.py, handoff.py, preflight.py   CLI entry points
  snapshot_document.py                                      snapshot@1 JSON
tests/          unittest suite (fake Orca runner, temporary Git repositories)
examples/       review_project, used in the walkthrough above
docs/           PRD, snapshot contract, Studio handoff, README images
design/         Orca Studio art direction, concept renders, studies
```

The development branch adds `src/orca_orchestrator/topology/`, the office preview in `console/`, and Living Workspace design material under `design/orca-studio/`.

## Documentation

Most project documents are in Korean.

| Document | Contents |
| --- | --- |
| [README.ko.md](README.ko.md) | Detailed manual: every command with sample output, decision rules, exit codes |
| [docs/PRD.md](docs/PRD.md) | Product requirements v0.3: target architecture (§02), feasibility gate (§07), roadmap (§08) |
| [docs/orca_agent_orchestrator_PRD_v0.1.md](docs/orca_agent_orchestrator_PRD_v0.1.md) | Original PRD v0.1 |
| [docs/snapshot-v1.md](docs/snapshot-v1.md) | `snapshot@1` JSON contract |
| [docs/ORCA_STUDIO_HANDOFF.md](docs/ORCA_STUDIO_HANDOFF.md) | Orca Studio Living Workspace plan and approval boundaries |
| [design/orca-studio/art-direction/SPEC.md](design/orca-studio/art-direction/SPEC.md) | Phase 2 art direction specification |
| [design/orca-studio/](design/orca-studio/) | Concept renders and studies; open `index.html` locally in a browser |

On the development branch only:

| Document | Contents |
| --- | --- |
| [workspace-topology-v1.md](https://github.com/10-19-hh/orca-orchestrator/blob/phase-2.7-living-workspace/docs/workspace-topology-v1.md) | `topology@1` contract |
| [workspace-topology-audit.md](https://github.com/10-19-hh/orca-orchestrator/blob/phase-2.7-living-workspace/docs/workspace-topology-audit.md) | What was confirmed against a real Orca install |
| [ambient-agent-behavior.md](https://github.com/10-19-hh/orca-orchestrator/blob/phase-2.7-living-workspace/docs/ambient-agent-behavior.md) | How observations become mascot behavior |
| [Living Workspace design package](https://github.com/10-19-hh/orca-orchestrator/blob/phase-2.7-living-workspace/design/orca-studio/living-workspace/README.md) | Layout, character, behavior and asset specifications |

## Limitations

- **No Worker dispatch.** The product build cannot start Workers or send work. One separately approved Claude experiment run confirmed Worker start, completion and exit. In that run, subscription authentication was **unverified** and billing was **inconclusive**. The Codex experiment has not been run.
- **Subscription authentication and billing are not guaranteed.** Real dispatch is meant to use only usage included in your subscription, after you sign in to the official CLI and turn off extra usage and auto-recharge. The tool never switches to API keys or buys credits. Whether automated task delivery through Orca complies with each plan's terms has not been confirmed from public sources.
- **Narrow verification.** Only the `unit-tests` check runs automatically. Plans are written by hand. There is no PRD parsing, no cross-model review and no merge integration yet.
- **Usage is unknown.** Quota and usage are not integrated and are always shown as unknown.
- **Version coverage.** Responses are parsed against the Orca 1.4.264 CLI. Other versions are labeled unverified.
- **Terminal UI.** The console's colors, half-block alignment and mouse input have not yet been confirmed by hand inside a real Orca tab. The UI text is Korean only.
- **Read-only topology limits (development branch).** Real session ends, identity after restart or reconnect, detailed work state, event streams and the link between Workers and sessions were not confirmed against Orca. Those fields stay `unknown` or `not_implemented`. Known defects are listed under Phase 2.7-R.
- **Studio renderer.** The current previews are terminal renderers. There is no production art and no GUI application.

## Contributing

There is no separate contributing guide yet.

- **Large changes** (new features, architecture, data contracts such as `snapshot@1` or `topology@1`): open an issue to discuss the change before sending a pull request.
- **Small changes** (bug fixes, documentation fixes and clarifications): pull requests are welcome directly.

Keep the project's safety boundaries in place. That means no code path that dispatches Workers without the existing gate and approvals, no committed credentials, and no machine-specific paths in documents or fixtures.

## License

Released under the [MIT License](LICENSE).

오늘의 체크포인트와 다음 작업 순서는 [Phase 2.7 인계 §9](docs/ORCA_STUDIO_PHASE_2_7_HANDOFF.md#9-end-of-day-checkpoint-2026-11-29)에 있습니다. 독립 검수 Gate는 BLOCKED이며 Phase 2.7-R 복구가 남았습니다.

Phase 2.7의 새 방향은 [Living Workspace 디자인 패키지](design/orca-studio/living-workspace/README.md)에 있습니다. Cozy Isometric Developer Office 아트 디렉션, 방 배치·확장 규칙, 캐릭터·행동·에셋 규격, 코드로 그린 레이아웃 시안을 담았습니다. 시안은 최종 아트가 아닙니다.

### Workspace Topology (읽기 전용)

`python -m orca_orchestrator.topology`는 Orca가 보고하는 저장소·Worktree·탭·패널·에이전트 세션을 `orca-orchestrator/topology@1` JSON으로 내보냅니다. Studio의 방·자리·펫이 이 데이터에서 생깁니다. 계약은 [workspace-topology-v1.md](docs/workspace-topology-v1.md), 실제 Orca `1.4.264`에서 확인한 범위는 [조사 보고](docs/workspace-topology-audit.md)에 있습니다.

```powershell
python -m orca_orchestrator.topology --list                      # 합성 DEMO 장면 18개
python -m orca_orchestrator.topology --demo reconnect-unconfirmed --text
python -m orca_orchestrator.topology --demo four-sessions --step 1 # topology@1 JSON
python -m orca_orchestrator.topology --live --text                 # 실제 Orca를 한 번 읽기 전용 조회
```

- 조회 명령은 `status`, `repo list`, `worktree list`, `terminal list --include-visual-layouts`, `agent list`(모두 `--json`)와 `git worktree list --porcelain`뿐입니다. 터미널 입력, 세션·Worker 시작이나 종료, 설정 변경은 하지 않습니다.
- 경로·터미널 핸들·제목·출력 미리보기·대화 내용은 문서에 넣지 않습니다.
- 목록에서 빠지거나 연결이 끊긴 세션은 `missing`·`unknown`으로 남고 자리를 유지합니다. 종료(`ended`)는 명시적 근거가 있을 때만 판정합니다.
- 상태 화면과 콘솔은 이 모듈을 쓰지 않으며 `snapshot@1`은 그대로입니다.

### Topology Preview (픽셀 사무실 미리보기)

Phase 2.7-R 변경과 검증 범위는 [재검수 기록](docs/ORCA_STUDIO_PHASE_2_7_R.md)에 있습니다. Live에서는 패널 종료나 조회 실패를 세션 종료로 처리하지 않으며, 원본 조회 응답 내보내기는 지원하지 않습니다.

기존 픽셀 마당의 그림과 움직임을 그대로 써서, Orca가 보고하는 세션을 사무실로 보여 주는 별도 화면입니다. 기존 마당(`python -m orca_orchestrator`)은 바뀌지 않습니다.

```powershell
.\.venv\Scripts\python.exe -m orca_orchestrator --topology-preview                 # 실제 Orca, 5초마다 읽기 전용 조회
.\.venv\Scripts\python.exe -m orca_orchestrator --topology-preview --interval 3    # 조회 간격 (최소 2초)
.\.venv\Scripts\python.exe -m orca_orchestrator --topology-preview --demo          # 합성 진행 장면 11단계 (n: 다음 단계)
.\.venv\Scripts\python.exe -m orca_orchestrator --topology-preview --demo --topology-scene eight-sessions
.\.venv\Scripts\python.exe -m orca_orchestrator --topology-preview --demo --once   # 대화형 화면 없이 단계별 요약 출력
```

- 확인된 에이전트 세션마다 펫 하나와 책상 하나가 생깁니다. 같은 Provider의 세션도 각각 따로입니다. 자리는 처음 관측된 순서대로 정해지고, 세션이 끝나기 전에는 바뀌지 않습니다. 일반 터미널은 펫이 되지 않습니다.
- `presentation.intent`에 따라 움직입니다.
  - `work`: 자기 책상으로 가서 앉습니다. 모니터가 켜지고 일반 작업 자세만 씁니다.
  - `attention`: 자기 책상에서 `!`를 띄웁니다.
  - `ambient`: 공용 공간에서 쉬거나 산책합니다.
  - `unobservable`: 그 자리에서 흐려지고 `?`를 띄웁니다.
  - `exit`: 출입구로 나갑니다.
  - Typing·Thinking·Building은 표현하지 않습니다.
- 조회는 화면 밖 스레드에서 한 번에 하나만 돌고, 앞 조회가 끝나지 않았으면 그 회차를 건너뜁니다. 한 tracker가 조회 사이의 상태를 기억합니다. 조회에 실패하면 마지막 관측을 그대로 두고 실패를 표시합니다. 종료하면 진행 중인 조회 결과는 버립니다.
- 키: `[` `]` 방(Worktree) 전환, ←→·클릭 펫 선택, `r` 지금 조회(DEMO에서는 `n` 다음 단계), `m` 움직임, `q` 종료

## 라이선스

Orca Orchestrator is an independent project. It is not affiliated with, endorsed by or sponsored by the makers of Orca, Anthropic (Claude, Claude Code) or OpenAI (Codex). Those product names are used only to describe what this tool works with. The Claude and Codex mascots are small pixel drawings made for this project and are not official artwork.
