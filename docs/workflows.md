# Workflows

**English** · [简体中文](workflows.zh-CN.md)

A workflow is a directed graph of nodes executed by a small process engine. It is
the only executable orchestration primitive in my-jarvis; skills teach *how*, a
workflow decides *what runs, in what order, and where a human must approve*.
A single script with a name is a [shortcut](shortcuts.md), not a workflow.

![Workflow canvas](images/workflow-canvas.png)

## Where workflows live

```
~/.my-jarvis/workflows/<id>/manifest.yaml
```

`<id>` is a slug (`^[a-z0-9][a-z0-9_-]{2,63}$`). Legacy single-command manifests
and v2 `steps:` definitions are converted to a node graph when loaded, so old
files keep working.

## Definition

```yaml
id: daily-inspection
version: 3
description: Disk inspection with a human gate          # used for chat matching
trigger_examples: ["check disk", "inspect disk space"]
status: active                                          # candidate | active | disabled
on_failure: abort                                       # abort | continue | notify
timeout: 1800
on: {schedule: "0 8 * * *", entrance: "web"}            # optional trigger
params:                                                 # global parameters
  top: {type: integer, default: 5, description: how many rows}
start: start                                            # entry node id
nodes: [...]
```

Validation runs on every save:

- exactly one `start` node and at least one `end` node;
- every task node has a `next` (or explicitly points at `end`);
- gateway edges point at nodes that exist; ids are unique;
- `parallel` has ≥ 2 branch starts and a `join`;
- each exclusive transition has `when` or `default`;
- `on_failure ∈ {abort, continue, notify}`; `on.schedule` is a valid cron.

## Node reference

Every node needs a unique `id` (letter first; letters, digits, `_`, `-`).

### `start` / `end`

```yaml
{id: start, type: start, next: first-node}
{id: end, type: end}
```

### `script` — run a command

```yaml
{id: check, type: script, next: gw,
 script:
   kind: shell            # shell | applescript | jxa | browser | playwright | entry
   text: "df -h / | awk 'NR==2{gsub(\"%\",\"\",$5); print $5}'"
   risk: readonly         # readonly | write | destructive
   timeout: 120}
```

- **Output**: `stdout` (trimmed, last 2000 chars) → `{{steps.check.output}}`.
- **Dry-run**: executed only when `risk: readonly`; otherwise skipped and logged.
- `kind: entry` runs a legacy file from the workflow directory with parameters
  passed via `JARVIS_PARAMS`.

### `llm` — a model call

```yaml
{id: summarize, type: llm, next: end,
 prompt: "Summarize in one sentence: {{steps.check.output}}% disk used"
 output: summary}        # optional variable name
```

- The agent runs **with the normal tool context**, so it can call tools (each one
  permission-checked and audited).
- **Output**: the agent's final answer → `{{steps.summarize.output}}` (and
  `{{steps.summarize.summary}}` when `output` is set).

### `skill` — apply a skill's methodology

```yaml
{id: report, type: skill, skill: weekly-report,
 task: "Write this week's report", next: end}
```

The engine loads `SKILL.md` and hands the agent *"follow this methodology, then
do: <task>"*. Unknown or disabled skills fail the node.

### `shortcut` — run a saved shortcut

```yaml
{id: check, type: shortcut, shortcut: disk-usage,
 params: {path: "{{params.target}}"}, output: usage, next: gate}
```

Runs a [shortcut](shortcuts.md) by id. Parameter values may reference
`{{params.x}}` and `{{steps.<id>.output}}`. Unknown or disabled shortcuts fail
the node.

Unlike `script`, this node is judged by the permission engine on the
shortcut's own risk level, so it can still ask for confirmation mid-flow.

### `connector` — call a connector tool

```yaml
{id: fetch, type: connector, connector: jira, tool: search_issues,
 arguments: {jql: "assignee = currentUser()"}, output: issues, next: end}
```

Calls one tool of an online [connector](connectors.md) (an MCP server). The
tool's text output becomes the node output. Argument values may reference
`{{params.x}}` and `{{steps.<id>.output}}`.

Each call is judged individually (classified `network`, `confirm` by default) and
audited as `mcp:<connector>/<tool>` — a blanket approval of the flow does not
cover an outbound side effect. If the connector is offline the node fails with
the reason.

### `human` — approval gate

```yaml
{id: gate, type: human, summary: "Disk is 92%. Clean downloads?", timeout_min: 10, next: clean}
```

Uses the standard confirmation queue. No approver (scheduled/headless run) means
timeout → node fails → `on_failure` applies. Approve → continue; the approval is
audited.

### `exclusive` — branch

```yaml
{id: gw, type: exclusive, transitions:
  [{when: "{{steps.check.output}} > 85", to: gate},
   {when: "{{params.mode}} == \"force\"", to: gate},
   {default: true, to: end}]}
```

Transitions are evaluated **in order**; the first truthy `when` wins; `default`
is the fallback. If nothing matches and there is no default, the run ends at the
gateway (no error).

### `parallel` — fork and join

```yaml
{id: fork, type: parallel, branches: [a, b], join: merge}
{id: a, type: script, script: {...}, next: merge}
{id: b, type: script, script: {...}, next: merge}
{id: merge, type: end}
```

Branches start concurrently and each walks its chain until it reaches the `join`
node; the run continues after all of them finish.

## Variables

| Variable | Value |
|----------|-------|
| `{{params.x}}` | global parameter (after defaults) |
| `{{env.x}}` | alias of `params.x` |
| `{{steps.<id>.output}}` | script → **stdout**; `llm` / `skill` → final answer; `human` → none |
| `{{steps.<id>.<name>}}` | named output of an `llm` / `skill` node (`output: name`) |

Templates are rendered into the script text or prompt **before** execution.
Values are capped at 2000 characters.

## Conditions

Conditions are deliberately small — you do not need a full expression language
for personal automation.

1. The expression is **rendered first**: `{{params.n}} > 10` → `50 > 10`.
2. The first operator found decides how to split. Operators are matched in the
   order `<=`, `>=`, `==`, `!=`, `<`, `>` (longest first, so `<=` is not read as `<`).
3. Quotes around either side are stripped (`"force"` → `force`).
4. If **both sides parse as numbers** → numeric comparison for all six
   operators.
5. Otherwise only `==` / `!=` (string equality) is supported; `<` `>` `<=` `>=`
   return false.
6. With **no operator**, a truthiness test applies: false for `""`, `false`, `0`,
   `no`, `null`, `none` (case-insensitive); everything else is true. Useful for
   "did this node produce output?".

Pitfalls:

- `95%`, `1,024`, `95 %` are **not** numbers — numeric comparisons fall through
  to `default`. Print bare numbers from scripts.
- A gateway with no matching branch and no `default` ends the run silently.
  Always keep a default branch.

## Failure policy and dry-run

| `on_failure` | Effect |
|---|---|
| `abort` | stop the run at the failed node (default) |
| `continue` | keep going; run ends as `completed_with_errors` |
| `notify` | abort **and** push a failure summary to the entrance |

**Dry-run** (演练) executes only `readonly` script and shortcut nodes; `llm`,
`skill`, `connector`, `human` and write/destructive scripts are skipped and
reported as skipped. Use it to validate wiring and read-only steps before
enabling.

Only `active` workflows can be executed for real.

When a run hits a gate that needs your approval — a `human` node, or a
`shortcut` / `connector` node judged `confirm` — the run dialog polls the
confirmation queue and renders **approve / reject buttons inline** while the
request waits. Approving continues the run; ignoring it lets the confirmation
time out and the node fails.

## Running and history

- From chat: active workflows are listed in the system prompt; when one fits,
  the orchestrator passes `workflow_id` and `params_json` to the workflow
  executor, which calls `run_script`.
- From the console: **Run** → dry-run or full.
- From cron: `on.schedule`, or a schedule entry with `kind: workflow`.

Each run is stored in `workflow_runs`:

```json
{"run_id": "98ffa092a434", "workflow_id": "daily-inspection", "status": "succeeded",
 "mode": "full", "trigger": "manual", "steps": [
   {"id": "check", "type": "script", "status": "ok", "output": "exit=0 (13ms)…"},
   {"id": "gw", "type": "exclusive", "status": "ok", "output": "→ gate"}]}
```

Browsable via **Workflows → History**, or `GET /api/workflows/{id}/runs`.

## Export & import

The **Export / Import** buttons on the page header handle backups and
machine-to-machine migration — same interaction as shortcuts:

- **Export**: tick workflows in the drawer (all checked = full export) to get
  `my-jarvis-workflows-<date>.json`. Each entry is the normalized manifest in
  full — the node graph, inline node scripts, `on.schedule` triggers, status;
  legacy `steps[]` definitions are converted to equivalent node graphs on
  export.
- **Import**: pick a file (the `format: jarvis-workflows` marker is
  validated), preview each entry as **new** or **already exists**, then choose
  the conflict policy (skip / overwrite). Entries are validated one by one —
  an invalid one (an id that clashes with a skill, a bad cron) is listed with
  its reason and never blocks the rest.

Imports always land in the user directory. An active workflow with
`on.schedule` **arms its schedule immediately** via trigger sync — mind the
target machine's execution entrances when migrating scheduled flows. At the
API level these are `POST /api/workflows/export` and
`POST /api/workflows/import` (see [api.md](api.md)).

## Editing on the canvas

| Action | How |
|--------|-----|
| Add node | toolbar buttons (script / LLM / skill / shortcut / connector / human / exclusive / parallel / end) |
| Move | drag the node |
| Connect | drag from a node's right-side dot onto the target node |
| Edit fields | select the node → property panel on the right |
| Delete | select node or wire, press `Delete` (or the panel button) |
| Navigate | drag empty canvas to pan, wheel to zoom (cursor-centred) |

New nodes are auto-wired (from the selected node, and to `end`); on save an
unconnected `start` links to the first orphan node. Node positions are saved in
the manifest (`pos`) so the layout is stable; graphs without positions are
auto-laid-out by BFS.

Prefer describing it? **New workflow → plain language** asks the model for a
node-graph JSON (with your real skill names injected), validates it server-side,
and opens the canvas with the draft. Nothing runs until you enable it.

## Examples

### Daily report

```yaml
nodes:
  - {id: start, type: start, next: collect}
  - {id: collect, type: llm, prompt: "Collect yesterday's git commits in this repo", output: commits, next: write}
  - {id: write, type: skill, skill: weekly-report, task: "Write the daily report from: {{steps.collect.commits}}", next: gate}
  - {id: gate, type: human, summary: "Send the report?", next: send}
  - {id: send, type: script, script: {kind: shell, text: "echo '{{steps.write.output}}' > ~/report.md", risk: write}, next: end}
  - {id: end, type: end}
on_failure: notify
```

### Guarded cleanup

```yaml
nodes:
  - {id: start, type: start, next: check}
  - {id: check, type: script, script: {kind: shell, risk: readonly,
      text: "df / | awk 'NR==2{gsub(\"%\",\"\",$5); print $5}'"}, next: gw}
  - {id: gw, type: exclusive, transitions: [{when: "{{steps.check.output}} > 85", to: clean}, {default: true, to: end}]}
  - {id: clean, type: script, script: {kind: shell, risk: write,
      text: "find ~/Downloads -type f -mtime +30 -delete"}, next: end}
  - {id: end, type: end}
```

## CLI

```bash
jarvis workflows list
jarvis runs <workflow-id>
jarvis scripts promote <id>     # enable/resume (legacy command name)
jarvis scripts disable <id>
```
