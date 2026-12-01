# my-jarvis

**English** · [简体中文](README.zh-CN.md)

> A local-first personal AI assistant that actually operates your computer —
> with a permission engine, an audit trail, and repeatable SOP workflows.
>
> Also known in Chinese as **我的贾维斯**.

![my-jarvis workspace](docs/images/workspaces.png)

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue.svg"></a>
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB">
  <img alt="Platform" src="https://img.shields.io/badge/platform-macOS%20%7C%20Windows-lightgrey">
  <img alt="Tests" src="https://img.shields.io/badge/tests-165%20passing-brightgreen">
</p>

---

## Why another assistant?

Chat assistants can tell you how to clean up a folder. my-jarvis **does it** — and
then shows you exactly what it ran, why it was allowed, and how to turn the whole
procedure into a one-click SOP.

It is:

- **Local-first** — everything runs on `127.0.0.1`; no cloud backend, your files never leave the machine.
- **Actually agentic** — a main agent hands off to shell / browser / desktop-UI sub-agents built on the [OpenAI Agents SDK](https://github.com/openai/openai-agents-python).
- **Guarded** — a three-layer permission engine decides `allow / confirm / deny` for *every* tool call; destructive actions can never be downgraded.
- **Auditable** — every tool call (params, decision, matched rule, exit code, duration) is recorded in SQLite and browsable in the console.
- **Composable** — skills teach *how* to do things (methodology docs); shortcuts are single saved scripts; connectors reach external systems over MCP; workflows define *what* to run, in what order, with human gates — drawn on a canvas.
- **Trainable** — successful sessions can be distilled into candidate workflows, reviewed, then promoted to run without confirmation.

## Features

| Area | What you get |
|------|--------------|
| **Workspaces** | Multiple conversations, split into *ephemeral sessions* and *projects*. Projects inject a working directory, project notes, and pinned skills into the agent context. Memory — both the conversation log and workspace-scoped long-term memories — is isolated per workspace. |
| **Skills** | Claude-Code-style `SKILL.md` methodology bundles (instructions + scripts + references). Create, install from a **Git repo** (with upstream update tracking), upload a zip, edit files in-browser, enable/disable, delete. A **marketplace** with builtin / git / local sources ships by default. |
| **Shortcuts** | One saved **script** you name and invoke — filed under a fixed top-level category plus a free second level. Typed parameters, its own risk level, dry run. **Record a manual operation** instead of writing it: a browser session via `playwright codegen`, or your macOS clicks and keystrokes. Passwords typed while recording are replaced with parameter placeholders before anything hits disk. |
| **Connectors** | One **MCP server** per connector — the access point to an external system, with credentials in the system keychain (never in config). Discovered tools are offered to the agent, but **every call passes the permission engine** and is audited; stdio children never inherit the gateway's environment. |
| **Dev zones** | Named code directories where my-jarvis drives the coding CLIs you already have (CodeBuddy, Claude Code, Codex, opencode, Cursor Agent) as **managed runs**: launches pass the permission engine, output logs to file, completion summaries push back into the conversation. Agent profiles are editable command templates; runs survive gateway restarts. The zone page also embeds a **web terminal** — real PTY sessions (xterm.js over WebSocket) to run agents interactively, TUI and all, or a plain shell.
- **Channels** | Bind messaging platforms — first the WeCom AI bot over a **long connection**: just Bot ID + Secret, no public URL, works fully local. Talk to jarvis by chatting the bot in WeCom. Credentials in the system keychain, sender-whitelist gating, a guided binding flow with a real connect-and-subscribe test. |
| **Workflows** | JBPM-style process definitions edited as a **WYSIWYG flow canvas**: drag nodes, pull wires, fill a property panel. Node types: script, LLM, skill, shortcut, connector, human approval, exclusive gateway, parallel gateway. Every run is recorded with per-node output. Draft a workflow from **plain language**. |
| **Schedules** | Cron jobs that run a **skill, a script, a shortcut, a workflow, or an LLM prompt**, push results to any entrance, and report last status. |
| **Console** | Eleven pages (workspaces, dev zones, skills, shortcuts, connectors, channels, workflows, schedules, memory, audit, config) with four themes; light and dark. |
| **Safety** | Token-authenticated API, permission engine with per-rule overrides, confirmation queue (CLI / web / WeCom), dry-run mode for workflows, full audit log. |
| **Ops** | One-command launchd service (`jarvis install`), rotating logs, hot reload of config / permissions / workflows. |

<table>
<tr>
<td><img src="docs/images/workflow-canvas.png" alt="Workflow canvas"></td>
<td><img src="docs/images/skills.png" alt="Skills"></td>
</tr>
<tr>
<td align="center"><sub>Workflow canvas editor</sub></td>
<td align="center"><sub>Skills and marketplace</sub></td>
</tr>
</table>

## Quick start

Requirements: **Python 3.12+**, macOS or Windows, and an OpenAI-compatible model endpoint.

```bash
git clone <this-repo> my-jarvis && cd my-jarvis

# 1. environment
uv venv --python 3.12 .venv
uv pip install -p .venv/bin/python -e ".[dev]"

# 2. model credentials — env var or system keyring, never written to config
export OPENAI_API_KEY=sk-...          # official endpoint
# or point at any OpenAI-compatible relay:
export OPENAI_BASE_URL=https://your-relay.example.com/v1

# 3. run the gateway (creates ~/.my-jarvis/ on first start)
.venv/bin/python -m my_jarvis.gateway.app

# 4. talk to it (another terminal)
.venv/bin/jarvis                      # interactive REPL
.venv/bin/jarvis "what is eating my disk space?"
```

Then open the console at <http://127.0.0.1:8787/web> and paste the token printed by
`jarvis token`.

To keep it running in the background:

```bash
jarvis install     # launchd LaunchAgent (macOS): start at login, restart on crash
jarvis status
```

## Architecture

```
CLI / Web console / WeCom  ──►  Gateway  (FastAPI · 127.0.0.1:8787 · token auth)
                                 │  workspaces · message router · sessions
                                 │  permission engine · confirm queue
                                 │  scheduler · audit log
                                 ▼
                            jarvis-core (OpenAI Agents SDK)
                              ├─ shell-agent     commands & files
                              ├─ browser-agent   web automation
                              └─ ui-agent        desktop UI (AppleScript / a11y)
                                 │
              ┌──────────────────┼──────────────────┐
              ▼                  ▼                  ▼
         skills (SKILL.md)   workflows (graph)   schedules (cron)
              │                  │                  │
              └──────────► unified execution base ◄┘
                        (ExecSpec → subprocess → audit)
```

Everything executable funnels through **one** execution primitive with **one**
permission decision point and **one** audit record — that is what makes the
system predictable and reviewable.

## Core concepts

| Concept | Answers | Stored as |
|---------|---------|-----------|
| **Workspace** | Where am I working? (session vs. project) | `~/.my-jarvis/jarvis.db` |
| **Skill** | How is this kind of task done? (methodology) | `~/.my-jarvis/skills/<name>/SKILL.md` |
| **Workflow** | What runs, in what order, with which gates? (process) | `~/.my-jarvis/workflows/<id>/manifest.yaml` |
| **Schedule** | When does it run? | `~/.my-jarvis/jarvis.db` |

Read [docs/concepts.md](docs/concepts.md) for the full model.

## Documentation

- [Getting started](docs/getting-started.md) — install, first run, first workflow
- [Architecture](docs/architecture.md) — layers, data flow, trust boundaries
- [Concepts](docs/concepts.md) — workspaces, skills, workflows, schedules
- [Workflows](docs/workflows.md) — node reference, variables, conditions, examples
- [Skills](docs/skills.md) — SKILL.md format, bundles, git installs, marketplace
- [Configuration](docs/configuration.md) — all config keys, permissions, env vars
- [HTTP API](docs/api.md) — every endpoint
- [中文文档](docs/index.zh-CN.md)

## Security

my-jarvis runs commands on your machine — treat it accordingly.

- The gateway binds to `127.0.0.1` only and requires a token for every request; the token file is created with `0600` permissions.
- The permission engine defaults to `confirm`; `destructive` categories are **always** confirmed and cannot be overridden by a rule.
- Model API keys live in environment variables or the system keychain — never in `jarvis.yaml`, the database, or logs.
- Workflow dry-run executes only `readonly` nodes, so you can rehearse safely.

See [SECURITY.md](SECURITY.md) for the threat model and how to report vulnerabilities.

## Contributing

Issues and pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md).

```bash
.venv/bin/python -m pytest tests/ -q                     # 96 unit tests, no API key needed
JARVIS_E2E=1 .venv/bin/python -m pytest tests/e2e/ -v    # real-LLM regression
```

## License

[MIT](LICENSE).
