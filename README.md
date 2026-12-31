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
  <img alt="Tests" src="https://img.shields.io/badge/tests-393%20tests-brightgreen">
</p>

---

## Why another assistant?

Chat assistants can tell you how to clean up a folder. my-jarvis **does it** — and
then shows you exactly what it ran, why it was allowed, and how to turn the whole
procedure into a one-click SOP.

It is:

- **Local-first** — everything runs on `127.0.0.1`; no cloud backend, your files never leave the machine.
- **Actually agentic** — an orchestrator delegates to executor agents as tools (results come back and are composed), built on the [OpenAI Agents SDK](https://github.com/openai/openai-agents-python). Orchestrator and executors are defined in YAML under `subagents/` — add or override one without touching code.
- **Guarded** — a three-layer permission engine decides `allow / confirm / deny` for *every* tool call; destructive actions can never be downgraded.
- **Auditable** — every tool call (params, decision, matched rule, exit code, duration) is recorded in SQLite and browsable in the console.
- **Composable** — skills teach *how* to do things (methodology docs); shortcuts are single saved scripts; connectors reach external systems over MCP; workflows define *what* to run, in what order, with human gates — drawn on a canvas.
- **Trainable** — a dedicated, tool-less `knowledge_distill` agent turns successful sessions into reviewable skill, shortcut or workflow candidates; nothing is enabled until you publish it.

## Features

| Area | What you get |
|------|--------------|
| **Workspaces** | Multiple conversations, split into *ephemeral sessions* and *projects*. Projects inject a working directory, project notes, and pinned skills into the agent context. Memory — both the conversation log and workspace-scoped long-term memories — is isolated per workspace. **Config → Chat Distillation** generates candidates; the workspace **Distill** button opens a separate review sidebar with validation, dry-run, provenance and explicit publication, without consuming chat space. |
| **Skills** | Claude-Code-style `SKILL.md` methodology bundles (instructions + scripts + references). Create, install from a **Git repo** (with upstream update tracking), upload a zip, edit files in-browser, enable/disable, delete. A **marketplace** with git / local sources ships by default, plus 9 built-in curated sources whose 14 curated skills (pptx / pdf / xlsx / docx / frontend-design / agent-browser / diagram-design / html-pptx-writer / pptx-writer / drawio-skill / fireworks-tech-graph / mermaid-skill / plantuml-skill / excalidraw) are auto-installed at first startup and update with one click. |
| **Shortcuts** | One saved **script** you name and invoke — filed under a fixed top-level category plus a free second level. Typed parameters, its own risk level. **Record a manual operation** instead of writing it: a browser session via `playwright codegen`, or your desktop clicks and keystrokes on macOS and Windows (coordinates are recorded window-relative so moving the window no longer breaks the script; backspace corrections don't produce delete-then-retype noise). An **LLM post-processing** step after recording generates the step-by-step description, cleans the script, extracts parameters and suggests an id; the editor has a built-in **AI fix** that re-runs the script and rewrites it from the captured failure. Passwords typed while recording are replaced with parameter placeholders before anything hits disk. |
| **Connectors** | One **MCP server** per connector — the access point to an external system, with credentials in the system keychain (never in config). Discovered tools are offered to the agent, but **every call passes the permission engine** and is audited; stdio children never inherit the gateway's environment. |
| **Dev zones** | Named code directories where my-jarvis drives the coding CLIs you already have (CodeBuddy, Claude Code, Codex, opencode, Cursor Agent) as **managed runs**: launches pass the permission engine, output logs to file, completion summaries push back into the conversation. Agent profiles are editable command templates; runs survive gateway restarts. The zone page embeds a **web terminal** — real PTY sessions (xterm.js over WebSocket) to run agents interactively, TUI and all, or a plain shell — with a fullscreen mode (⤢ button, ESC to exit) that syncs the PTY's rows/cols to the viewport (Windows uses ConPTY via pywinpty; pipes are only a fallback).
- **Channels** | Bind messaging platforms — first the WeCom AI bot over a **long connection** (just Bot ID + Secret, no public URL, works fully local; talk to jarvis by chatting the bot in WeCom) and WhatsApp via a **Baileys bridge** (QR-code pairing, no public URL; replies thread under your message; includes the live WA Web version fetch that prevents 405 disconnects). Both channels pass the sender whitelist, and in-chat "确认" approves pending confirmations — including shortcuts that need permission — right from the conversation. |
| **Workflows** | JBPM-style process definitions edited as a **WYSIWYG flow canvas**: drag nodes, pull wires, fill a property panel. Node types: script, LLM, skill, shortcut, connector, human approval, exclusive gateway, parallel gateway. Every run is recorded with per-node output. Draft a workflow from **plain language**. |
| **Schedules** | Cron jobs that run a **skill, a script, a shortcut, a workflow, or an LLM prompt**, push results to any entrance, and report last status. |
| **Knowledge Base** | Register public https / git protocol Git repositories: shallow-cloned locally and synced by a 6-hour cron; the built-in `knowledge-repo-reading` skill and ten readonly `codegraph_*` tools query the file tree, symbols, call chains and impact. Each sync updates the codegraph index (init -y / sync -q); no semantic/vector/LLM-wiki index in this release. |
| **Bots & personas** | 290 built-in persona templates: 284 MIT-licensed [agency-agents](https://github.com/msitarzewski/agency-agents) personas across 18 divisions plus 6 Chinese preset roles; pick by division chips, search name/description/division and create an editable bot in one click. |
| **Console** | Eleven pages (workspaces, dev zones, skills, shortcuts, connectors, channels, workflows, schedules, memory, audit, config) with four themes; light and dark. Full-viewport app-shell layout (fixed top bar and page header, content scrolls internally). Full-screen login screen with a token hint; a logout button in the top bar. |
| **Safety** | Token-authenticated API, permission engine with per-rule overrides, confirmation queue (CLI / web / WeCom), dry-run mode for workflows, full audit log. |
| **Ops** | One-command launchd service (`jarvis install`), rotating logs, hot reload of config / permissions / workflows. |

<table>
<tr>
<td><img src="docs/images/workflow-canvas.png" alt="Workflow canvas"></td>
<td><img src="docs/images/skills.png" alt="Skills"></td>
</tr>
<tr>
<td><img src="docs/images/devzones.png" alt="Dev zones with embedded terminal"></td>
<td><img src="docs/images/channels.png" alt="Channels (WeCom / WhatsApp)"></td>
</tr>
<tr>
<td align="center"><sub>Workflow canvas editor</sub></td>
<td align="center"><sub>Skills and marketplace</sub></td>
</tr>
</table>

## Quick start

**One-line install** (macOS / Linux):

```bash
curl -fsSL https://raw.githubusercontent.com/tyr-zhang/my-jarvis/main/scripts/install.sh | bash
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/tyr-zhang/my-jarvis/main/scripts/install.ps1 | iex
```

Both scripts clone to `~/.my-jarvis-src`, create the environment, generate a
token, and print your console URL and token. They also install `agent-pwd` and
initialize the `jarvis` credential vault using that token as its master password
(an existing initialized vault is left unchanged). Requirements: **Python 3.12+**,
git.

From source:

```bash
git clone https://github.com/tyr-zhang/my-jarvis && cd my-jarvis
uv venv --python 3.12 .venv
uv pip install -p .venv/bin/python -e ".[dev]"
.venv/bin/python -m my_jarvis.gateway.app    # first start creates ~/.my-jarvis/
.venv/bin/jarvis                              # interactive REPL
.venv/bin/jarvis "what is eating my disk space?"
```

Model credentials go into the system keyring via **Config → Model → API Key**
(never written to config or the database). The console is at
`http://127.0.0.1:8080/jarvis` (all endpoints live under the `/jarvis` prefix).
The gateway binds to `127.0.0.1` by default. LAN access is an explicit opt-in —
the API is plain HTTP guarded by a single token, so only set `server.host` to
`0.0.0.0` behind a TLS + authentication proxy. Paste the token printed by
`jarvis token` to log in.

To keep it running in the background:

```bash
jarvis install     # launchd LaunchAgent (macOS): start at login, restart on crash
jarvis status
```

## Architecture

```
CLI / Web console / WeCom / WhatsApp
                  │
                  ▼
         Gateway (FastAPI · token auth)
         workspaces · sessions · permissions
         confirmations · scheduler · audit
                  │
                  ▼
         jarvis-core (OpenAI Agents SDK)
                  │ Agents-as-Tools
                  ├─ execute_skill      methodology / atomic task
                  ├─ execute_shortcuts  replay a shortcut
                  ├─ execute_workflow   execute a graph
                  ├─ execute_task       general task execution
                  └─ execute_deck       presentation pipeline
                  │
        guarded actions and audit per real operation
                  │
                  ▼
   SQLite histories · file registries · system keychain
```

Executable actions share permission and audit conventions, but a multi-node
workflow produces a decision and audit trail **per real action**, not one global
approval or one row for the whole run. The orchestrator keeps control: executors
run as tools and return their results.

## Core concepts

| Concept | Answers | Stored as |
|---------|---------|-----------|
| **Workspace** | Where am I working? (session vs. project) | `~/.my-jarvis/jarvis.db` |
| **Skill** | How is this kind of task done? (methodology) | `~/.my-jarvis/skills/<name>/SKILL.md` |
| **Workflow** | What runs, in what order, with which gates? (process) | `~/.my-jarvis/workflows/<id>/manifest.yaml` |
| **Schedule** | When does it run? | `~/.my-jarvis/jarvis.db` |

Read [Concepts](https://tyr-zhang.github.io/my-jarvis/en/docs/concepts.html) for the full model.

## Documentation

- [Getting started](https://tyr-zhang.github.io/my-jarvis/en/docs/getting-started.html) — install, first run, first workflow
- [Install](https://tyr-zhang.github.io/my-jarvis/en/docs/install.html) — one-line install, from source, service, uninstall
- [Architecture](https://tyr-zhang.github.io/my-jarvis/en/docs/architecture.html) — layers, data flow, trust boundaries
- [Design chapters](https://tyr-zhang.github.io/my-jarvis/en/design/index.html) — runtime contracts, state, failure recovery, and design rationale
- [Concepts](https://tyr-zhang.github.io/my-jarvis/en/docs/concepts.html) — workspaces, skills, workflows, schedules
- [Workflows](https://tyr-zhang.github.io/my-jarvis/en/docs/workflows.html) — node reference, variables, conditions, examples
- [Skills](https://tyr-zhang.github.io/my-jarvis/en/docs/skills.html) — SKILL.md format, bundles, git installs, marketplace
- [Configuration](https://tyr-zhang.github.io/my-jarvis/en/docs/configuration.html) — all config keys, permissions, env vars
- [HTTP API](https://tyr-zhang.github.io/my-jarvis/en/docs/api.html) — every endpoint
- [Sub-agents](https://tyr-zhang.github.io/my-jarvis/en/docs/subagents.html) — orchestrator, executors, YAML definitions
- [FAQ](https://tyr-zhang.github.io/my-jarvis/en/docs/faq.html) — common symptoms, known limits
- [Releases](https://tyr-zhang.github.io/my-jarvis/en/docs/releases.html) — release highlights
- [中文文档](https://tyr-zhang.github.io/my-jarvis/docs/)

## Security

my-jarvis runs commands on your machine — treat it accordingly.

- The gateway binds to `127.0.0.1` by default and requires a token for every request (the token file is `0600`, the data directory `0700`); browser WebSocket handshakes must be same-origin.
- The permission engine defaults to `confirm`; `destructive` categories are **always** confirmed and cannot be overridden by a rule, a time window or a self-reported risk level. Compound commands (`ls; …`, pipes, `bash -c "…"`) are split and judged segment by segment, so a harmless-looking first command cannot smuggle a dangerous one through as *readonly*.
- Every executable path — agent tools, workflow nodes, shortcuts, schedules and console actions — goes through the same permission decision and leaves an audit row.
- Model API keys live in environment variables or the system keychain — never in `jarvis.yaml` or the database. Subprocess environment and output handling follow each runtime's contract; coding CLIs and terminals may use the user's own credentials, so their output and logs still require care. Plain `http://` endpoints are only allowed for loopback / private hosts.
- Workflow dry-run executes only nodes that are *both* declared and verified `readonly`, so you can rehearse safely.

See [SECURITY.md](SECURITY.md) for the threat model and how to report vulnerabilities.

## Contributing

Issues and pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md).

```bash
.venv/bin/python -m pytest tests/ -q                     # unit tests, no API key needed
JARVIS_E2E=1 .venv/bin/python -m pytest tests/e2e/ -v    # real-LLM regression
```

## License

[MIT](LICENSE).
