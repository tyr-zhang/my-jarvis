# Core concepts

**English** · [简体中文](concepts.zh-CN.md)

Four objects explain everything my-jarvis does:

| | Answers | Where it lives |
|---|---|---|
| **Workspace** | Where am I working? | SQLite (`workspaces`) |
| **Skill** | How is this kind of task done? | `~/.my-jarvis/skills/<name>/SKILL.md` |
| **Workflow** | What runs, in what order, with which gates? | `~/.my-jarvis/workflows/<id>/manifest.yaml` |
| **Schedule** | When does it run? | SQLite (`schedules`) |

---

## Workspaces

A workspace is a conversation container with its own memory. The agent's
conversation history is keyed by workspace id, so two workspaces never leak into
each other.

Two kinds:

| Kind | Purpose | Behaviour |
|------|---------|-----------|
| **ephemeral** | quick questions, one-off tasks | idle workspaces are removed automatically after 30 days |
| **project** | ongoing work on a repo or initiative | never auto-deleted; injects extra context |

A project injects three things into the agent's system prompt on every turn:

- **workdir** — "file operations should prefer this directory"
- **notes** — free-form background: conventions, commands, context
- **pinned_skills** — "for related tasks, call `use_skill` first"

Every entrance also has a default ephemeral workspace (`tmp-default-web`,
`tmp-default-cli`, …) so a message without an explicit workspace always has a
home.

```
POST /api/workspaces {name, type: "project", workdir, notes, pinned_skills}
POST /api/chat       {text, workspace_id}
```

## Skills

A skill is a directory the agent can consult on demand:

```
skills/weekly-report/
├── SKILL.md          # frontmatter + markdown methodology (required)
├── scripts/collect.sh
└── references/template.md
```

`SKILL.md`:

```markdown
---
name: weekly-report
description: How to write a weekly report — when the user asks for a weekly/daily report
triggers:
  - write weekly report
  - my daily report
---
# Weekly report

1. Gather git log / notes from the week.
2. Structure: progress, risks, next week.
3. Keep it factual and quantified.

See scripts/collect.sh and references/template.md.
```

How it flows:

1. Active skills are listed in the agent's system prompt (name + description).
2. When a task matches, the agent calls `use_skill("weekly-report")`.
3. The body is loaded, the agent follows it with ordinary guarded tools.
4. Bundle files are readable via `read_skill_file(name, path)`.

Skills are **not executable**. Anything that must run identically every time
belongs in a workflow.

Management: create in the console, install from a **git repository** (records
url/ref/commit, `ls-remote` update checks, one-click reinstall), upload a zip
bundle, edit bundle files in the browser, enable / disable / delete.

Precedence: user skills (`~/.my-jarvis/skills`) shadow builtin ones
(`skills/` inside the package) with the same name.

The **marketplace** adds sources on top: `builtin`, `git` (shallow clone into
`~/.my-jarvis/market/<source>/`), and `local` (a directory). Default sources
include two public skill repositories.

## Workflows

A workflow is a process definition: a directed graph of nodes plus a failure policy.

```yaml
id: daily-inspection
description: Disk inspection with a human gate
on_failure: abort            # abort | continue | notify
on: {schedule: "0 8 * * *"}  # optional trigger
params:
  top: {type: integer, default: 5}

nodes:
  - {id: start, type: start, next: check}
  - {id: check, type: script, next: gw, script: {kind: shell,
       text: "df -h / | awk 'NR==2{gsub(\"%\",\"\",$5); print $5}'", risk: readonly}}
  - {id: gw, type: exclusive, transitions:
      [{when: "{{steps.check.output}} > 85", to: gate},
       {default: true, to: end}]}
  - {id: gate, type: human, summary: "Disk >85%. Clean downloads?", next: end}
  - {id: end, type: end}
```

Lifecycle:

```
candidate ──enable──► active ──disable──► disabled
   (dry-run only)      (run + trigger + schedule)
```

- **candidate** — can be dry-run, cannot be executed for real.
- **active** — runnable, matchable from chat, schedulable, executable by cron.

Every run writes a record to `workflow_runs`: status, per-node status and
output, duration, trigger (`manual`, `schedule:<id>`), workspace.

Editing happens on a **canvas**: drag nodes, pull wires from a node's output
port, edit fields in the property panel, or describe the process in plain
language and let the model draft the graph.

Reference: [Workflows](workflows.md).

## Schedules

A cron entry with a typed target:

| kind | payload | effect |
|------|---------|--------|
| `llm` | `{prompt}` | agent run, result pushed to the chosen entrance |
| `skill` | `{skill, task?}` | agent run seeded with the skill's methodology |
| `script` | `{kind, text, risk}` | direct subprocess, audited as `schedule:script` |
| `workflow` | `{workflow, params?}` | graph execution, recorded with `trigger=schedule:<id>` |

Each entry keeps `last_run_at` / `last_status`, supports *run now*, and pushes
its outcome to `web` (console), `cli`, or `wecom`.

Workflows that declare `on.schedule` appear as protected `wf:<id>` entries —
they cannot be deleted or toggled from the schedule page; edit the workflow
instead.

## Candidates

The flywheel that turns ad-hoc work into SOPs:

```
successful session ──► candidate ──review + dry-run──► active workflow
```

Two sources:

- the agent calls `propose_sop` after a successful multi-step task (structured
  steps + params, parameterisable values extracted as `{{params.x}}`);
- *"Turn this session into a workflow"* mines the audit log for commands that
  succeeded (`exit_code = 0`) and turns them into a step sequence.

Promotion writes a real workflow manifest; a single command becomes a one-node
workflow.

## Confirmations and audit

Anything judged `confirm` is suspended as a snapshot and offered to the user
through whichever entrance originated the request. Approve → execute → `done`;
reject or timeout → `rejected`. Meanwhile every tool call — whether allowed,
confirmed or denied — leaves an audit row, browsable in **Audit** with filters
for decision, tool, entrance and workspace.
