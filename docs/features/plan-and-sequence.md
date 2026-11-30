# Plan-and-Sequence

Design page: `Plan-and-Sequence` (wiki). Package:
`backend/projects/plan_sequence/` (see its
[README](../../backend/projects/plan_sequence/README.md)). P1 measurement
report: `backend/scripts/plan_sequence_eval.md`.

## Purpose

Make PockPock Agent work well with small local models by splitting the
work: a strong model plans in detail and breaks the task into many small
sequential subtasks, and a small local model executes one subtask at a
time. The problem this addresses, in the design's own numbers: PockPock's
OpenClaw mode measured a **~21K-token system prompt**, far above Ollama's
4,096-token default context, and qwen3.5:2b turns never completed against
it. Each sequenced step instead gets a short instruction, 1–3 pinned tool
schemas, and a ≤400-token state capsule — measured at most **390 tokens
per step** on the P1 task sample (see Verification).

## Status: what exists and what is planned

Implemented and tested: the plan schema and validator (P0), the state
capsule (P0), the code-first verifier with retry and re-plan (P2), the
sequenced runner (P2), planner/executor model routing (P3), the planner
service endpoint `POST /plan-sequence` (P3), the gateway routes
`POST /api/agents/plan-sequence` and `POST /api/agents/run-sequence`, and
**Plan in steps** in PockPock Agent (desktop, 2026-11-22). OpenClaw subtask
mode exists in the Node turn helper (P4) but nothing sends it a subtask yet.

Not yet: OpenClaw as the step runner, persistence of sequence events in the
run store (a reopened task shows what the app saved, not a replay), notes
while a sequence runs, attached files in a sequence (a task with attached
documents keeps the one-model plan), and re-planning the remaining steps
automatically (the user retries from the failed step).

## User flow

1. In PockPock Agent, the model menu has a **Planning** section:
   **Automatic** (the default since 0.2.17), **Plan in steps with** a
   connected cloud model (for example an NVIDIA NIM model) or a local model,
   or **One model plans and works** (the editable plan as before; tasks with
   attached documents also use it). The model above it in the menu does the
   steps. The model pill reads "… · planned automatically" or "… · steps
   planned by <planner>". Settings saved before 0.2.17 (no choice, or the
   old empty "one model" value) read as Automatic (`desktop/src/lib/planning.ts`).
2. The app asks the gateway for a step plan (`POST /api/agents/plan-sequence`
   with `planner_model` — `auto`, or a model name — and `preferred_model` for
   the steps). With `auto` the planner service names no preferred planner, so
   `choose_planner_model` picks: `POCKPOCK_PLAN_SEQUENCE_PLANNER_MODEL` if
   installed, else Qwen3.6-35B-A3B if installed, else the gateway's default
   model, else the largest installed tool-capable model. A cloud model plans
   only when chosen by name (`planner.app.requested_planner`).
3. The **Plan in steps** card shows each step, each step's check in plain
   words, who plans and who works, and, when a cloud model is involved, that
   the request, the plan and each step's results (file names and short
   excerpts) are sent to that service. The plan is approved or declined as a
   whole; it cannot be edited (its hash binds the exact steps).
4. The run (`POST /api/agents/run-sequence`) shows **Step N of M** in the run
   bar and plan card, each check as a step ("Step 2 checked: …"), retries
   ("Trying step 2 again: …"), approval cards for changes in the open folder
   (Auto-review), and the files changed or saved.
5. It ends with a short reply (what was planned and done), or, when a step
   still fails after two retries, as a failed run whose card says which step
   and offers **Retry from step N**.

## Modules involved

| Module | Responsibility |
|---|---|
| `backend/projects/plan_sequence/contracts.py` | `SequencePlan` / `SequenceStep` / `DoneCondition` / `StateCapsule` schemas (Pydantic v2, `extra="forbid"`), `validate_sequence_plan` |
| `backend/projects/plan_sequence/capsule.py` | `build_capsule` — ≤400-token, ≤24-entry capsule; trims summaries, then values, then (last resort) pointers |
| `backend/projects/plan_sequence/verifier.py` | `verify_done_condition` — code-first checks, no model calls |
| `backend/projects/plan_sequence/runner.py` | `SequenceRunner`, `build_step_prompt` — one step at a time, `think=False`, harness-enforced pinning |
| `backend/projects/plan_sequence/routing.py` | `choose_planner_model`, `choose_executor_model`, model defaults and env overrides |
| `backend/projects/planner/app.py` | `POST /plan-sequence` — asks the planner model for a plan, validates it, one fix-up attempt |
| `backend/projects/agent_tools/tool_retriever.py` | Supplies each step's pinned tool specs (the runner asks it for the step's `tools_allowed`) |
| `backend/projects/agent_tools/` | The 15 registered tools a step may pin |
| `backend/projects/openclaw_bridge/gateway_turn.mjs`, `turn_helpers.mjs` | OpenClaw subtask mode: validates a subtask, builds the small step message, applies its budget as the turn timeout |
| `backend/scripts/evaluate_plan_sequence.py` | P1 eval harness (Measurements A–C) |

## Data and control flow

```
User task
  → planner service POST /plan-sequence (strong model)
      → validated SequencePlan (2–15 steps; tools, budgets, typed
        done-conditions, inputs = "task" or earlier step ids)
  → [planned] user approves the exact plan
  → SequenceRunner.run(plan, workspace, run_id, executor_model)
      for each step:
        capsule_text = capsule entries from the step's inputs only
        specs = ToolRetriever specs for tools_allowed
        prompt = build_step_prompt(task, step, capsule, specs)
        chat(executor_model, [system, user=prompt], specs, think=False)
        execute_tool(name, arguments) for each returned call
            (rejected without executing if outside tools_allowed)
        verify_done_condition(done_condition, workspace, step_result)
            pass → append capsule entries, next step
            fail → retry ≤2× with the failure detail fed back
            retries exhausted → needs_replan (remaining steps only)
      → SequenceRunResult: per-step results, final capsule, total prompt tokens
```

The state capsule carries pointers, not payloads: file paths, record IDs,
short summaries. The executor re-reads any file it needs instead of
trusting a summary. The capsule is filtered per step: a step sees only the
entries from the steps named in its `inputs` (plus the task itself).

A plan is validated before anything executes. Validation rejects: wrong
step count (not 2–15), duplicate step ids, unknown or duplicated tools in
`tools_allowed`, done-conditions with the wrong fields for their type, and
dangling inputs (anything that is not `"task"` or an earlier step id).

The minimum was 5 steps; it is 2 since 2026-11-21, because a small task (write two files) plans
naturally in 3–4 steps and the 5-step minimum rejected those plans with a 502. Before validation the
planner also swaps the two artifact tools when a step's done-condition names a file the pinned tool
cannot write: `save_text_artifact` writes `.txt/.md/.csv/.json/.html`, `create_office_document` only
`.docx/.xlsx/.pptx` (a live run had pinned the Office tool to `notes.md`, which produced
`notes.md.docx` and never passed). File done-conditions are checked in the open folder and then in
the run's task folder, where the artifact tools save.

## API contracts

### Planner service: `POST /plan-sequence` (implemented)

Internal loopback service on port 8771, authenticated with the internal
token (`X-PockPock-Internal-Token`). Request (`SequencePlanRequest`):
`task` (1–8,000 chars), `capable_models` (1–64), `model_profiles`,
`preferred_model`, `default_model`, `workspace_path`,
`permission_mode` (`default` | `auto-review` | `full-access`),
`planner_model`. Response: `contract_version: 1`, `sequence_plan` (the
validated plan), `selected_model` (planner), `executor_model`, `reason`,
`executor_reason`.

Behaviour: the planner model is picked by `choose_planner_model` and the
executor by `choose_executor_model`; the model is asked for plan JSON and
the plan is validated. On validation failure the model gets exactly one
fix-up attempt with the validation error and its previous JSON; a
still-invalid plan fails with 502 — no invalid plan is ever returned. A
planner timeout fails with 502 whose detail names it as a re-plan trigger,
not a fatal error. The known planner-timeout bug itself is out of scope
here (see Failure states).

### Gateway: `POST /api/agents/plan-sequence`, `POST /api/agents/run-sequence`

`POST /api/agents/plan-sequence` takes the agent plan body plus an optional
`planner_model`. The planner is `planner_model` (or `preferred_model`); a
connected cloud model is passed to the planner service with its profile, and
the planner service calls it through the gateway's local `/cloud/v1` endpoint,
so no cloud key leaves the gateway. `preferred_model` is sent as the step
(executor) model and used when available. The reply has `plan_id`,
`plan_hash`, `sequence_plan`, `selected_model` (planner), `executor_model`,
`step_checks` (each step's done-condition in plain words), `planner_cloud` and
`executor_cloud`. A cloud model that is not connected is refused with `409`.

Before validation the planner service repairs three things it saw models get
wrong in live runs: the artifact tool for a file kind (`repair_artifact_tools`);
a step that writes after an earlier step read something gets that reading
tool, within the 3-tool limit (`repair_read_tools`), because each step sees
only a short summary of earlier steps; and, with a folder open, a request to
write "in this folder" (or project, workspace) uses `propose_project_patch`
instead of `save_text_artifact`, so the file lands in that folder
(`repair_folder_writes`; not in Default mode).

The plan decision endpoint approves or rejects a sequence plan as a whole and
returns `approved_plan_hash` only. `POST /api/agents/run-sequence` with
`{plan_id, plan_hash, run_id}` runs it:

- Tools: files in the workspace go through the project tools with one context
  for the run; other tools through the agent tools. A tool's text for the step
  model comes from what it returns (`content`, `files`, `matches` or `output`;
  `tool_output_text`).
- Changes: `propose_project_patch` / `propose_project_edit` only propose. In
  Auto-review the gateway shows the approval card (Allow once, Allow for this
  task, Deny; 5 minutes), and the step's time budget is paused while it waits
  (`SequenceRunner.waiting_for_user`); in Full access the change is applied;
  Default refuses the change tools. An applied change sends `patch` and
  `artifact`; a saved file sends `artifact`.
- Events: the runner's own events (`plan_started`, `step_started`,
  `step_verified`, `step_retry`, `step_failed`, `replan_needed`,
  `plan_completed`, keyed `event`) and, for the app (`ui_events.py`):
  `plan_step` (`step`, `total`, `label`), `status`, `sequence_check`
  (`step`, `passed`, `message`), `sequence_retry`, and `error` (`status:
  partial`) when a step cannot be finished; then a `token` with the reply and
  `done` with the `SequenceRunResult`.

### OpenClaw steps: `openclaw_agent` (since 0.2.16)

PockPock plans and checks; OpenClaw does the steps that the step model's tools cannot: running, installing,
building or testing a project (`npm install`, `flutter create`, `pytest`), the browser or the web, an app, or a
skill or MCP server. Since 0.2.17 this is the only way the app uses OpenClaw (it is no longer a separate mode).

- **Offered only when possible.** The gateway sends `openclaw_available` to the planner (OpenClaw is
  installed and its bridge can start). The planner offers `openclaw_agent` only then, in every permission
  (since 0.2.17 also Default, where OpenClaw asks before each action). The prompt
  (`planner.app.OPENCLAW_PLANNING_GUIDE`) lists what OpenClaw can do, says to use it as a step's only tool and
  never for writing, reading or editing files, to keep each OpenClaw step to one outcome (scaffold, install,
  build and test as separate checked steps), to give a concrete done-condition, and to brief it in
  `instructions`. `validate_sequence_plan` accepts the name and makes it the step's only tool.
- **The brief (`instructions`, since 0.2.17).** Every step may carry the planner's detailed instructions: the
  exact commands in order, the URL and what to look for or fill in, the exact file names, and what to report.
  It is optional, at most 1,500 characters (`MAX_INSTRUCTIONS_CHARS`; a longer brief is shortened, not
  rejected), and is part of the plan's hash. `build_openclaw_prompt` and `build_step_prompt` add it under
  "How to do it (from the planner):". A repair that renames a step's file renames it in the brief too.
- **What PockPock knows about OpenClaw (since 0.2.17).** Three pieces make the brain an OpenClaw expert:
  - *The playbook* (`plan_sequence/openclaw_playbook.py`), written from OpenClaw 2026.11.11's own docs and
    PockPock's live runs. `CORE_RULES` go into every OpenClaw step message: run commands with `exec`
    `awaitResults: true` and a `timeoutSeconds` (without it a command still running after 10 s returns only a
    process `sessionId`, and a small model then stops or starts it again); poll a running command with `process`
    `poll`; call deferred tools (on local Ollama models: `browser`, `computer`, MCP tools) through
    `dispatch_action {"id", "args"}`; make real tool calls, never JSON in the reply; no interactive commands; on
    Windows PowerShell rules (`;` not `&&`, `$env:`, UTF-8 `Out-File`). `ENTRIES` cover long commands, dev
    servers (`background: true`, `timeoutSeconds: 0`, then check the URL), scaffolding (exact non-interactive
    `flutter create`, `npm create vite@latest … -- --template …`, `create-next-app --yes`, Electron), tests,
    Python venvs, the browser (`open` → `snapshot` with `query` → `act` with `kind` and `ref`, a new snapshot
    after each page change, `text` to read, `ask_user` for a sign-in), the web, MCP (`<server>__<tool>`,
    `tool_describe` then `dispatch_action`), skills (read the SKILL.md, never call a skill as a tool), files
    (`edit {"path", "edits": [{"oldText", "newText"}]}`), desktop apps and git. Each entry has a `planner` note
    and a `worker` note; `select()` picks the entries that fit a text (BM25 over their keywords). The planner
    gets the notes for the task (`planner_notes`); each OpenClaw step message gets the core rules and the
    worker notes for its goal and brief (`worker_notes`).
  - *A live check* (`openclaw_bridge/capabilities.py`): before planning, the gateway asks OpenClaw what it
    has (`gateway_turn.mjs` capabilities mode: `tools.effective` for the main session and `skills.status`;
    read-only, no model runs; cached 5 minutes, 30 s after a failure). The planner is told the key tools
    present, what is missing (for example no `web_search`, with the fallback: `web_fetch` of a DuckDuckGo HTML
    results page or the browser), the MCP tools, the MCP servers that are not reachable (never planned with),
    and the ready skills that fit the task, and is told to plan OpenClaw steps only with these.
  - *Failure fixes* (`openclaw_playbook.FAILURES`, `runner.openclaw_retry`): a retry of an OpenClaw step looks
    for known OpenClaw failures in the failed attempt (its errors, action results and reply): a tool call
    written as text, a context overflow, a command left running, an action not approved, a command or file
    not found, a wrong tool name, a stale browser ref, a timeout, a wrong encoding; and adds the matching fix
    under "What went wrong last time and how to fix it".
- **Carried out by OpenClaw.** For such a step the runner does not call the step model. It calls its
  `delegate` (`openclaw_bridge/step_delegate.py`) with `build_openclaw_prompt`: the whole task for context,
  this step's goal, the capsule, and the exact check ("PockPock checks afterwards that the file
  pubspec.yaml exists"). On a retry the message also says what the check found.
- **The turn.** It is a normal OpenClaw turn in the run's folder (the open folder, or the task folder), in
  a session of its own for each step (`pockpock-steps-<run id>-<step id>`, `step_delegate.step_session`;
  since 0.2.17, before that one per run): a step's attempts share it, and earlier steps' history cannot fill a
  small model's context. OpenClaw's system prompt is the same for every session, so Ollama's prompt cache
  still applies. It uses the run's executor model (`ollama/<model>`, so one model serves both; a cloud
  executor uses OpenClaw's default). Permission: Full access → `full`, Auto-review → `auto`, Default → `ask`.
  Before the turn the bridge's tool selector (`tool_selection.py`) ranks the user's skills and MCP servers
  against the step's message and offers OpenClaw only those that fit (it only hides; nothing switched off is
  switched on).
- **What the app sees.** OpenClaw's tool lines, command details and approval cards appear in the run as
  `openclaw_step`, `openclaw_tool`, `openclaw_tool_detail`, `openclaw_approval` and
  `openclaw_approval_resolved` events, handled like an OpenClaw chat (`handleClawEvent` in
  `desktop/src/lib/engines.ts`). Approvals are answered through `/api/openclaw/approvals`. The step's clock
  stops while an approval waits.
- **Checked in code.** The step result has one entry per OpenClaw action, the exit code of the **last**
  command only (so an early failure that OpenClaw then fixed does not fail a `command_exit_0` check), and an
  error only when the turn itself failed. The done-condition is then verified as for any step, with up to
  two retries. An OpenClaw step may take up to 900 seconds per attempt; the run's 15-minute limit still
  applies.
- **When OpenClaw cannot run** (not installed, its installation damaged — then it is not offered to the planner at all, see `openclaw_bridge/install_check.py` — or busy with another turn), the step fails
  with that reason and the run asks for a replan.
- **A new project folder is followed (0.2.18).** When a step's checked file is missing but exactly one file of that name
  was written during the run in a subfolder (an OpenClaw step told to "initialize a project directory" wrote
  `animexin_crawler/requirements.txt` while the check wanted `requirements.txt`, and failed three times in the
  owner's run), that subfolder becomes the project folder: the step passes, later steps' file checks move into it,
  and later OpenClaw steps are told to work there (`runner._adopt_project_folder`, `verifier.find_elsewhere`; the
  app shows a `project_folder` line). With several candidates the retry names where the file was written. The
  planner is told to put checks inside a folder a step creates, and the playbook lists the browser's valid actions.
- **Live run of the one agent (2026-11-28, Planning Automatic, steps on qwen3.5:9b).** Five tasks: a Node
  project with `npm test`, a Vite React site built with `npm run build`, web research, reading a page in the
  browser, and a Python virtual environment running a script. All five passed after these fixes, each found in
  the run:
  - *Planner model that cannot load.* `qwen3.6:35b-a3b` crashed in Ollama 0.40.15's CUDA 13 runner on every load
    (`ggml_cuda_kernel_can_use_pdl`, driver 621.14). With Automatic planning the planner service now remembers a
    model that failed to load for 30 minutes (`planner.app.mark_unloadable`) and plans with the next one; a planner
    the user named is never replaced.
  - *Budgets out of range* (a step with 15 seconds) are clamped to 30–900 s and 500–16,000 tokens instead of
    rejecting the plan.
  - *A named project folder* ("in a folder named wordcount") is applied to every file check and OpenClaw steps
    are told to work in it (`repair_named_folder`).
  - *PockPock's browser tools* (`browse_public_page`, `browser_action`) are offered only while its browser service
    answers (`planner.app.browser_runtime_running`); otherwise web steps go to `scrape_public_page` or OpenClaw.
  - *The attachment reader* (`read_selected_file`) is never offered in a step plan (no attachments there) and is
    swapped for `read_project_file` if named.
  - *A fetch-only step* (only web-fetching tools) is checked with `no_error`, not for a file it cannot save.
  - *UTF-16 files* an OpenClaw step writes (PowerShell's `>`) are rewritten as UTF-8 after the step
    (`verifier.utf16_to_utf8`, text files changed during the step; dependency folders skipped).
  - *The playbook* now says that the browser's `text` action leaves out headings, which are read from a snapshot
    (OpenClaw had reported "no heading" on example.com).
- **Live run fixes (2026-11-28).** OpenClaw knows local models by their bare name (`qwen3.5:9b`). A new
  attempt waits up to 20 s for the previous turn to release OpenClaw. A turn that could not start reports its
  reason instead of "no command result recorded". On Windows the step is told to save output as UTF-8, and
  checks read UTF-16 files too (PowerShell's `>` writes UTF-16). Check fields a condition does not have are
  dropped instead of rejecting the plan, and a step that runs tests to see them fail is checked by
  `no_error`, not `command_exit_0`.

### OpenClaw subtask mode (implemented in the Node helper, not used)

The `openclaw_agent` steps above use a normal OpenClaw turn, not this mode: subtask mode needs OpenClaw tool
names to pin, which the plan does not know.

`backend/projects/openclaw_bridge/turn_helpers.mjs`:
`validateSubtask` (id non-empty ≤128 chars, goal non-empty ≤500 chars,
`tools_allowed` 1–3 unique non-empty strings, `budget_seconds` 30–900 when
present, `capsule_text` string when present), `buildSubtaskMessage`
(short template + goal + pinned tools + capsule truncated at 1,200 chars,
no system prompt, no history; ends with a `DONE:` / `FAILED:` line), and
`subtaskTimeoutSeconds` (the step budget replaces the caller's per-turn
timeout). `gateway_turn.mjs` accepts a `subtask` in the helper's start
message on stdin, validates it before connecting (invalid subtask fails
fast with `invalid_subtask`), and echoes the subtask id back as
`subtaskId` on `started` / `final` events.

Not wired up: `openclaw_bridge` (`bridge.py`) does not send a subtask yet,
and the `SequenceRunner` has no OpenClaw `chat` callable in the repo — the
subtask path is exercised only by the Node unit tests
(`turn_helpers.test.mjs`).

## Task folder file types

`save_text_artifact` accepts the text and code files in `TEXT_ARTIFACT_EXTENSIONS` (`agent_tools/artifacts.py`): `.txt .md .csv .json .html .htm .css .js .mjs .ts .svg .xml .yml .yaml .py`. Before 0.2.12 it accepted only `.txt/.md/.csv/.json/.html`, so a website made without an open folder could never save `styles.css` or `script.js`. `contracts.repair_artifact_tools` uses the same set. The files are only saved, never run.

## Persistence

The runner emits events to injected `on_event` / `record_event` handlers:
`plan_started`, `step_started`, `step_verified` (with `passed`, `evidence`,
`detail`, `attempt`), `step_retry`, `step_failed`, `replan_needed`
(with `remaining_steps`), `plan_completed`. Each event carries
`contract_version: 1`, `run_id`, and `step_id` where applicable.

**Nothing persists these events into the run store yet.** There is no
wiring from the runner to `backend/scripts/agent_run_store.py` or the run
store service (:8773), so sequenced runs are not replayable from run
history today. The run result itself (`SequenceRunResult`: per-step
`StepResult`s, final capsule, `total_prompt_tokens`, plus
`remaining_steps` and `failure`) is returned to the caller as a dict; the
caller owns persisting it.

## Configuration

| Setting | Default | Meaning |
|---|---|---|
| `POCKPOCK_PLAN_SEQUENCE_PLANNER_MODEL` | `qwen3.6:35b-a3b` | Planner model override |
| `POCKPOCK_PLAN_SEQUENCE_EXECUTOR_MODEL` | `qwen3.5:9b` (standard) / `qwen3.5:2b` (simple) | Executor model override (wins over both defaults when installed) |
| `POCKPOCK_PLAN_SEQUENCE_CLOUD_PLANNER_MODEL` | — (local by default) | Cloud planner model; used only when explicitly requested |

Model defaults: planner `qwen3.6:35b-a3b` (Qwen3.6-35B-A3B, 35B total /
3B active MoE); executor `qwen3.5:9b`, or `qwen3.5:2b` for the simplest,
most constrained steps. The `qwen3.6:35b-a3b` tag is a real Ollama library
tag, verified Nov 2026 against independent setup guides (`qwen3.6:35b`
is the short alias for the same build, ~23–24 GB) — but the tag has not
been pulled or run in this repo, and the planner model has not been
exercised live here. Routing falls back deterministically when a default
is not installed (largest installed tool-capable model for planning;
smallest at or above 2B for execution). Both chooser functions raise
`ValueError` when no model is available.

Per-step budgets are set on the plan, not globally: `budget_tokens`
(default 4,000, range 500–16,000) and `budget_seconds` (default 300,
range 30–900). A step whose prompt cannot fit its token budget fails
without retry (see Failure states).

## Permission and security boundaries

- **Harness-enforced pinned tools (gateway executor):** the runner rejects
  a tool call outside the step's `tools_allowed` without executing it.
  Pinning is enforced in the harness, not requested in the prompt.
- **Verifier is code-only:** `verify_done_condition` runs no model calls
  and executes no shell commands; it reads files inside the workspace and
  the recorded step result. A model cannot judge its own success.
- **Executor always runs with `think=False`:** thinking traces must never
  eat the executor's output budget on tool-call turns (issue #86). The
  runner passes `think=False` on every chat call; the P1 eval asserts it.
- **Workspace confinement:** verifier file checks resolve inside the run
  workspace (`..` segments, absolute paths outside, and escaping symlinks
  are rejected). Tool execution itself is bounded by the existing agent
  tool contracts and the run's permission mode.
- **OpenClaw allow-list is prompt-level only:** in subtask mode the pinned
  tools are named in the step message and enforced by the PockPock
  permission plugin — OpenClaw itself has no tool allow-list API, and the
  bridge does not remove tools from OpenClaw. Harness-level enforcement
  lives in the Python sequenced runner, which is not yet wired to
  OpenClaw. Do not rely on the subtask message alone as an enforcement
  boundary.
- **Planner is the strong model by rule, never the executor model**, and
  cloud planning is never the silent default (see Configuration).
- **No new network or credential surface:** the planner service and the
  runner use the existing internal-token and model-adapter paths. The
  eval harness talks to local Ollama only.

## Failure states

| Failure | What happens |
|---|---|
| Invalid plan | Rejected at validation, before any step runs (`ValueError`, specific message). The planner service gives the model one fix-up attempt, then 502s. No invalid plan is ever executed or returned. |
| Verifier fail | The step is retried ≤2× with the failure detail fed back as grounded feedback. If it still fails, the run stops with `status="needs_replan"`, `remaining_steps` (failed step onwards), and `failure` (step id, detail, attempts). Passed steps and their capsule entries are kept; a re-plan covers the remaining steps only. |
| Step prompt over budget | The step fails with no retry: the prompt is rebuilt without the capsule and re-checked, and if it still exceeds `budget_tokens` the step reports `needs_replan`. |
| Step timeout | Each attempt is bounded by the step's `budget_seconds`; a timeout fails that attempt like any other verifier failure (retry, then re-plan). |
| Planner timeout | Treated as a re-plan trigger, not a fatal error (planner service returns 502 naming it so). **Fixed 2026-11-21:** planner calls stream, so a slow model that keeps writing is no longer cut off at about 111 seconds; only 240 s of silence or the per-call limit (600 s, 900 s for large models) stops it. |
| Executor zero-tools bug | **Fixed in 0.2.5 (#92, PR #99):** a task that needs a tool but was planned with no capability gets the artifact tools. |
| Capsule pointer loss | If trimming must drop a `path`/`id` pointer to fit 400 tokens, the capsule records `dropped_pointers=True` and logs a warning; a later step may need to re-derive the pointer. (Not observed in the P1 sample: no capsule dropped pointers.) |
| Executor prints the file instead of saving it | Small models often answer "create index.html" with the file in a code block and no tool call, so a file check failed on every attempt (report 2026-11-25). Since 0.2.12, `printed_file_call` in `runner.py` saves it: when the step's check is `file_exists`/`file_contains` for one path, the step may use `save_text_artifact` or `propose_project_patch`, and the reply holds a code block for that file (matching language, the only block, or a bare HTML document for an `.html` file), the block is written with the allowed tool as if the executor had called it. A retry after "file does not exist" now names the exact call (`retry_instruction`): "Call save_text_artifact now with filename "index.html" and content set to the complete file. Do not answer with the file as text". Each `step_verified` event also records the attempt's `tools` (name and ok) and up to five `errors`, so a failed step can be diagnosed from the run's history. |
| Plan mistakes from a small planner (since 0.2.15) | Live runs with `qwen3.5:9b` planning (2026-11-27) finished 0 of 4 tasks, every failure from the plan. `repair_plan_mistakes` (`plan_sequence/contracts.py`) now runs before validation: web tools are dropped when the request names no website (`names_a_website`: a URL or host name, not a file name such as notes.md), the image generator is dropped unless the step's file is an image, a step left with no tool gets the file-writing tool, a read-only step's "contains" check becomes "file exists", and inputs that name no earlier step are dropped instead of rejecting the plan. With a folder open (and a permission that may change it) every text file is written into the folder (`repair_folder_writes`; before, only when the request said "in this folder"). Each step prompt says what it is checked against ("This step is done when the file menu.txt exists. Use exactly that file name."). |
| Checks too literal (since 0.2.15) | A pattern that is one HTML tag (`<html>`) also matches the tag with attributes (`<html lang="en">`); a pattern that lists tags or words (`<html><head><body>`, `home menu about contact`) passes when each is in the file. A failed check reports the folder that has the file. |
| Step time and file limits (since 0.2.15) | A step gets at least 180 s whatever the plan says (`MIN_STEP_SECONDS`), the first step 120 s more for the model to load. A task may propose 30 file changes (was 5). `propose_project_patch` no longer needs a summary. |
| Pages that link to missing files (fixed in 0.2.17) | When the last step passes, the runner checks every HTML page the run wrote for local `src`/`href` links to files that do not exist (`missing_local_references`). If there are any, it adds one more step, `fix-missing-links`: create the missing CSS or JavaScript, or change the page so a missing image is removed or replaced with an inline SVG or CSS placeholder. That step is checked by the internal `links_resolve` condition and retried like any step; the app shows it as "Links checked" lines. Two websites had passed every step while linking to styles.css, script.js and placeholder.jpg that were never written. |
| Value checks no tool can satisfy (fixed in 0.2.17) | A `value_equals` check on a field none of the step's tools returns (from their output schemas) becomes `no_error`: a "draft the content" step that listed files was checked for `content_draft` and failed three times. |
| Documents in the wrong format (fixed in 0.2.16) | A requested format that no step produces ("a PDF report" planned as a .docx) takes over a document step whose format was not asked for (`repair_requested_formats`). Steps for .docx, .pdf, .xlsx and .pptx files always get `create_office_document`, which also writes PDF; there is no converter tool, so a "convert to PDF" step planned with a text writer could never pass. |
| Reading an empty folder (fixed in 0.2.16) | Steps that only read or search the open folder are left out when it has no files (`repair_empty_folder`), as long as two steps remain: in an empty folder a planner added steps to search and read invented documents, which failed three times. |
| Steps that pass without doing their work (fixed in 0.2.15) | A step whose only check is "no error" but which may write a file must write one (`step_must_write`): a "fix the code" step passed with only a read while the tests still failed. A validation step fails when the Validator service is not running instead of passing unchecked, and Full access lets Plan in steps run the project's checks and tests (`allow_execution`), as one-model runs do. A retry may replace a file the task saved itself in the task folder, and a "does not contain" retry names the exact text to include. |
| Image steps without an image engine (since 0.2.15) | The planner offers `generate_local_image` only when ComfyUI or Stable Diffusion WebUI answers locally; otherwise image-only steps are left out of the plan. |
| Tool errors lost (fixed in 0.2.15) | The gateway's step tool handler listed `ToolError` (a record, not an exception) in `except`, so every tool failure became "catching classes that do not inherit from BaseException". |
| Tool outside the pinned subset | Rejected by the runner without executing; recorded as a step error and verified as a failure. |

## Verification

Plan in steps, live (2026-11-22, RTX 4070 SUPER 12 GB; planner `qwen3.6:35b-a3b`, steps `qwen3.5:9b`; gateway and planner from source, temporary folder, Auto-review with each change allowed once):

- "Read notes.md and write summary.md in this folder with three bullet points…": planned in 33–38 s as 2 steps. The first run found three faults, now fixed: the read file's text reached step 2 as nothing (tools return `content`, not `output`), step 2 could not re-read the file and wrote placeholders, and the file was saved to the task folder. The second run wrote the right facts but failed its check on case ("release date" against "Release date"); `file_contains` now ignores case. The third run asked for approval, wrote `summary.md` into the open folder with the three facts, and passed both checks; the steps took 12 s.
- "List the files in this folder and write files.md…": completed (step 2 passed on its second try, after approval). `files.md` lists `notes.md` and `todo.txt` but not `budget.csv`, because `list_project_files` does not list `.csv` files; the step model wrote what the tool returned.
- Not verified: a cloud planner (NVIDIA NIM) with a real key; a sequence through OpenClaw.

P1 measurement (2026-11-17, `backend/scripts/evaluate_plan_sequence.py`;
full results in `backend/scripts/plan_sequence_eval.md`):

```bash
# From the repo root, with the repo venv:
.venv/bin/python backend/scripts/evaluate_plan_sequence.py [--no-live] [--self-check]
.venv/bin/python -m unittest discover -s backend/projects/plan_sequence -t backend -p "test_*.py"
```

Results (token counts are the repo's `estimate_tokens`, ~4 chars/token):

- **~1,500 tokens per step: confirmed.** Max step prompt **390 tokens**
  over 30 steps (6 tasks × 5 steps), 0 steps over target; total 8,159
  tokens (mean 272/step). Monolithic baseline per call: 21,000-token
  system prompt (spec's cited PockPock measurement) + 1,909 measured
  full-schema tokens = 22,909. A sequenced step prompt is ~1.7% of the
  monolithic per-call prompt at worst.
- **Capsule ≤ 400 tokens: confirmed.** Max **109 tokens** at any step
  boundary; final capsules 103–190 tokens.
- **Step success / end-to-end (fake model, real tools): 30/30 steps, 6/6
  tasks completed, 0 retries.** This measures the harness (runner,
  verifier, capsule) with a scripted fake chat client — it must not be
  quoted as model performance. The fake model always makes the right
  call; a real model has to produce these calls itself.
- **Live run with real `qwen3.5:2b`: NOT MEASURED.** The single bounded
  attempt (120 s overall cap, expenses task) exceeded its budget on this
  VM — no model was loaded when it started, so the attempt included a
  cold model load, and CPU generation did not finish the 5 steps in time.
  No model was pulled and no service was restarted. Wall-clock for the
  whole eval invocation was 2m42s (120 s cap plus in-flight call
  teardown).
- **Live run through the gateway, 2026-11-21 (RTX 4070 SUPER, `qwen3.5:9b` as planner and
  executor):** task "create notes.md listing three fruits, then summary.md saying how many fruits
  notes.md lists". The first runs exposed four bugs, all fixed: a 5-step minimum rejected the
  planner's 4-step plan (now 2–15); the planner pinned `create_office_document` to `notes.md`
  (repaired before validation); file checks ignored the task folder when a folder is open; and a
  step could not read and then write (now up to 3 executor turns per attempt). After the fixes,
  **3 of 3 runs completed**: a 3-step plan in 4–11 s, the run in 12–16 s, with the correct
  `notes.md` and `summary.md` ("notes.md lists 3 fruits."). One small task, one model, three
  runs: a working path, not a success-rate measurement.
- **End-to-end task success vs the monolithic path: NOT MEASURED.** There
  is no monolithic runner to run the same tasks through, and no live
  monolithic comparison was attempted. Prior PockPock validation (Nov
  2026) found qwen3.5:2b OpenClaw turns never completed against the ~21K
  prompt; that is prior evidence, not a P1 measurement.

Task sample and adaptations (honest limits): the 6 reference plans are
hand-written, not planner output — plan quality is not measured. The
spec's Canva worked example names `gmail_search`, `read_message`,
`calculator`, and `write_file`, which are not among the 15 registered
tools, so it was adapted (invoices as an attached file, executor-side
addition). The data.csv task reads via attachment because
`read_project_file` cannot read `.csv`. No in-repo adapter exists from the
runner's `{"ok", "output", ...}` tool-result shape to the repo's bare
`execute_agent_tool` / `execute_project_tool` results — the eval supplies
that translation (`RealToolAdapter`) for measurement only.

Unit tests (84 in `backend/projects/plan_sequence/`, plus 5 eval-harness
tests in `backend/scripts/test_plan_sequence_eval.py`):

```bash
.venv/bin/python -m unittest discover -s backend/projects/plan_sequence -t backend -p "test_*.py"
# 84 tests, OK
```
