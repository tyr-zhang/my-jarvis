# Architecture

**English** · [简体中文](architecture.zh-CN.md)

my-jarvis is a single Python process that exposes a local HTTP/WebSocket API and
runs an LLM agent with real system access. This document describes the layers,
the execution pipeline, and where trust boundaries sit.

## Process model

- One `asyncio` process (FastAPI + APScheduler + the Agents SDK). No sidecar
  services, no database server.
- SQLite for everything durable (`jarvis.db`, `agent_sessions.db`).
- Browser and desktop-UI automation run as subprocesses of the tool layer; there
  is no dedicated worker isolation yet (see [Roadmap](#roadmap)).

## Layers

```
 ┌──────────────────────────────────────────────────────────────┐
 │ Entrances     CLI (REPL / one-shot) · Web console · WeCom    │
 └───────────────┬──────────────────────────────────────────────┘
                 │ InboundMessage {entrance, workspace_id, text}
 ┌───────────────▼──────────────────────────────────────────────┐
 │ Gateway       MessageRouter · workspaces · sessions          │
 │               PermissionEngine · ConfirmQueue · Scheduler    │
 │               AuditLog · HTTP API (token auth)               │
 └───────────────┬──────────────────────────────────────────────┘
                 │ run_agent(text, workspace, session)
 ┌───────────────▼──────────────────────────────────────────────┐
 │ Agent         jarvis-core（Orchestrator）                  │
 │ (Agents SDK)   ── execute_skill / execute_shortcuts ──┐    │
 │               ── execute_workflow / execute_task ──────┤    │
 │               executor tools: run_command · use_skill … │    │
 │               results back · orchestrator composes ◄───┘    │
 └───────────────┬──────────────────────────────────────────────┘
                 │ guard() → decide → execute
 ┌───────────────▼──────────────────────────────────────────────┐
 │ Tools         ExecSpec(kind, text) → subprocess → ExecResult │
 │               every call: permission decision + audit row    │
 └───────────────┬──────────────────────────────────────────────┘
                 │
        ┌────────┴─────────┬───────────────┬─────────────────┐
        ▼                  ▼               ▼                 ▼
   skills/SKILL.md    workflows/graph   schedules        knowledge stores
   (methodology)      (process engine)  (cron)           (memory.json, db)
   shortcuts/script   connectors (MCP client → external servers)
   (one-step scripts) (credentials in keychain)
```

Four invariants make the system predictable:

1. **One entrance contract.** Every channel produces the same `InboundMessage`;
   everything downstream is channel-agnostic. Chat-platform entrances are
   *bound channels* (`~/.my-jarvis/channels/<type>.yaml` + keychain
   credentials, console-managed); the wecom driver (an outbound
   long-connection bot client) is the reference.
2. **One execution primitive.** Shell, AppleScript, JXA, browser and workflow
   nodes all reduce to `ExecSpec → subprocess → ExecResult`.
3. **One permission decision point.** `guard()` is called before *every*
   execution; there is no bypass path. MCP tool calls reach it through a
   per-tool input guardrail (agent path) and an explicit call in the workflow
   engine (connector-node path) — both land on the same decision function.
4. **One audit row per tool call.** Decision, matched rule, exit code and
   duration land in `audit_log`, queryable from the console.

## Message flow

```
inbound message
  → resolve workspace          explicit id, else the entrance's default session
  → bind ToolContext (contextvar)   entrance, workspace, engine, store, sender
  → run_agent(text, session=SQLiteSession(workspace_id))
      → Orchestrator routes to an executor tool (execute_skill / …)
      → executor tools: guard() → allow|confirm|deny → execute → audit
      → result back to the Orchestrator, which composes the reply
  → outbound message           streamed over WS / returned by POST /api/chat
  → touch workspace            last_active_at, message_count
```

The agent context is rebuilt on every turn, so skills, workflows and memory
changes take effect immediately without a restart.

## Multi-agent orchestration

The agent layer is an **orchestrator with executors as tools** (manager
pattern), defined in `my_jarvis/subagents/`:

- `jarvis-core` is the only scheduling entry point. It routes by complexity
  and determinism, hands parameters to the right executor, takes the results
  back and composes the final answer itself. It keeps the coordination tools
  (`save_memory`, `search_memory`, `propose_sop`, `run_code_agent`,
  `code_agent_status`) and the MCP connector tools.
- Four executors are exposed as tools: `execute_skill` (one well-defined
  task, optionally following a skill's methodology), `execute_shortcuts`
  (run a registered shortcut), `execute_workflow` (run a promoted workflow)
  and `execute_task` (the general task agent: lay out the steps, execute,
  adapt, report — single-step or multi-step). `task_execute` can itself call
  the shortcut and workflow executors.
- Executors do not see the conversation history; the orchestrator's call
  input is all they get. A definition may opt into runtime listings with
  `runtime: [...]` (shortcut/workflow/skill ids, workspace notes).
- Executions inside an executor go through the same `guard()`; a
  confirmation suspends the executor and the orchestrator's tool call with
  it, exactly as before. Audit rows carry a `subagent` label.
- Independent executor calls issued in one turn run in parallel.
- Definitions are YAML: builtins in `my_jarvis/subagents/builtin/`, user
  overrides and additions in `~/.my-jarvis/subagents/<name>.yaml` (deep
  merged over the builtin of the same name). They are loaded on every turn,
  so an edit applies to the next message without a restart; invalid files
  are reported in `GET /api/subagents` and skipped (a broken override of
  a builtin falls back to the builtin). See [Sub-agents](subagents.md).
- Old sessions that still contain `transfer_to_*` handoff calls are
  filtered before the model sees them; a model that calls a tool that no
  longer exists gets an error back and self-corrects instead of failing
  the run.

## Permission pipeline

```
tool_call ──► classify (readonly | write | destructive | network | script)
          ──► rules[]         first match wins (exact command/path/script id)
          ──► categories      readonly=allow, write=confirm, destructive=confirm
          ──► default_policy  confirm
          ──► night window    force confirm
          ──► always:true     destructive can never be downgraded
          ──► decision        allow | confirm | deny   → audit row
```

`confirm` suspends the tool call in the confirmation queue:

```
pending ──approve──► executing ──► done
   ├──reject──► rejected
   └──timeout (default 10 min, swept every 60 s) ──► rejected
```

The suspended call is a *snapshot* (tool name + params) — other messages and
other workspaces keep running.

## Workflow engine

A workflow is a directed graph of nodes (`workflow/graph.py`, `engine.py`).

- Task nodes (`script`, `llm`, `skill`, `shortcut`, `connector`, `human`) carry
  a `next` edge.
- `exclusive` gateways hold ordered `transitions` (`when` / `default`).
- `parallel` gateways list `branches` and a `join` node; branches run
  concurrently and continue from the join.
- Variables: `{{params.x}}`, `{{env.x}}`, `{{steps.<node>.output}}` (script stdout
  or the agent's final answer). Templates are rendered before execution.
- Conditions are evaluated by a deliberately small expression language — see
  [Workflows](workflows.md#conditions).
- Failure policy: `abort` (default) / `continue` / `notify`. A run record with
  per-node status and output is written to `workflow_runs`.
- Dry-run executes only script and shortcut nodes that are *both* declared
  `readonly` **and** verified read-only by content, and skips everything else
  (including all connector nodes). A step that would need a confirmation is
  skipped, never awaited — a rehearsal cannot block.
- Every `script` node is judged individually through `guard()` and leaves its own
  audit row. The node's declared `risk` is a lower bound only: the rendered
  script text is classified too and the higher level wins, so a node labelled
  `readonly` whose text runs `sudo …` is `destructive` and is always confirmed.
  `shortcut` and `connector` nodes are judged the same way. Parameters declared
  `integer` / `number` / `boolean` are coerced before they are interpolated, and
  template rendering never re-expands placeholders that arrive inside a value.
- The night window does not apply to `script` / `shortcut` nodes whose effective
  risk is read-only; write and destructive steps still confirm at night.
- `entry` nodes must resolve to a file inside the workflow's own directory.

## Skills

A skill is a directory with a `SKILL.md` (YAML frontmatter + markdown body) and
optional bundle files. The body is not executed — the agent loads it with
`use_skill(name)` and then acts with ordinary, permission-guarded tools. This
keeps skills portable and reviewable, and keeps *execution* in workflows.

Skills can be created, installed from git (with commit tracking and update
checks), uploaded as zips, or pulled from the marketplace; bundle files can be
read and edited in the console.

## Shortcuts and connectors

A **shortcut** is `shortcuts/<id>/{manifest.yaml, script.*}` — one script plus
metadata (two-level category, typed params, risk level). Text kinds get
`{{params.x}}` interpolated; `python` kinds receive JSON in `JARVIS_PARAMS`.
Execution reuses `ExecSpec → subprocess → ExecResult`, so there is no second
execution path. Recording produces a draft: `playwright codegen` for the
browser, and a separate-process desktop recorder — CGEventTap + accessibility
on macOS (an event tap needs a CFRunLoop), pynput + UIA (uiautomation) on
Windows, emitting a JXA or python replay script respectively. Browser drafts
are scrubbed of literals typed into password fields before they can be saved.

A **connector** is one MCP server in `connectors/<id>.yaml`; my-jarvis is the MCP
client. Servers are connected in the gateway lifespan via the SDK's
`MCPServerManager` (parallel connect, failures recorded and skipped rather than
blocking startup) and exposed to the orchestrator — not to the executor
agents — as `mcp_servers`. Credential
values live in the keychain under `connector/<id>/<NAME>`; stdio children get the
MCP SDK's safe default environment plus the connector's own `env` plus its
credentials — never the gateway's full environment, so the model key is not
handed to third-party servers. Hot reload disconnects and reconnects everything,
which restarts stdio children.

## Scheduler

APScheduler runs inside the gateway. A schedule has a `kind` and a typed payload:

| kind | payload |
|------|---------|
| `llm` | `{prompt}` — agent run |
| `skill` | `{skill, task?}` |
| `script` | `{kind, text, risk}` |
| `shortcut` | `{shortcut, params?}` — guarded run, 1-minute confirm window |
| `workflow` | `{workflow, params?}` — engine run, recorded with `trigger=schedule:<id>` |

Workflow manifests may declare `on.schedule`; the scheduler mirrors those as
protected `wf:<id>` jobs, so triggers live next to the process they belong to.

## Storage

`jarvis.db`

| table | purpose |
|-------|---------|
| `workspaces` | conversation containers (ephemeral / project) |
| `pending_actions` | confirmation queue |
| `audit_log` | every tool call (decision, rule, exit code, workspace) |
| `candidate_templates` | proposed workflows awaiting review |
| `schedules` | cron jobs and last status |
| `workflow_runs` | run history with per-node results |
| `memories` | long-term memory (global / workspace scope, pinned, expiry) |
| `agent_runs` | coding-agent runs in dev zones (status, exit, log path) |

`agent_sessions.db` holds Agents-SDK conversation memory, keyed by workspace id.
Long-term memory lives in `memories`: the agent writes via `save_memory` (upsert
by key), reads via `search_memory`, and the prompt injects a budgeted selection
(pinned first, then most recent; default 100 entries) scoped to global plus the
active workspace. Workspace deletion cascades to its scoped memories.

## Trust boundaries

| Boundary | Control |
|----------|---------|
| Network | binds `127.0.0.1` by default; every request needs the token; WS handshake rejects missing/invalid tokens and cross-site browser origins; access log redacts credential query parameters |
| Model | only tool *results* go to the model; the API key never leaves env/keyring and is not inherited by agent-started subprocesses; plain `http://` only for loopback/private hosts |
| Execution | every executable path passes `guard()` (agent tools, workflow nodes, shortcuts, schedules, console actions); destructive actions always confirm; compound commands are judged segment by segment |
| Untrusted content | web/file content enters the context as data; every agent's prompt states that instructions inside content are not commands, and runtime-injected data is wrapped in a `<runtime-data>` delimiter |
| Secrets | keyring (keychain / Credential Manager); config stores only references |

## Roadmap

- Worker isolation for browser/UI automation (currently subprocess-based).
- Windows UI Automation adapter.
- Workflow loop node and resumable human tasks (currently a human node holds the
  run in-process).
- WeCom interactive card buttons.
- MCP prompts and resources (connectors currently surface tools only).
- Element-level re-recording for fragile coordinate steps in desktop recordings.
