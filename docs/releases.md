# Releases

Highlights, not a substitute for the
[full changelog](https://github.com/tyr-zhang/my-jarvis/blob/main/CHANGELOG.md)
— which follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/). Known limitations are tracked in
the [FAQ](faq.md#limits-stated-plainly).

## 1.0.0 — 2026-11-30

First public release. The 3.x line was developed as a private product; 1.0.0
is the same codebase, renumbered for a public launch and documented from
scratch. In the box:

- **Workspaces** — multiple conversations, ephemeral or project-scoped, with
  isolated memory and project context injection.
- **Skills** — Claude Code `SKILL.md` format, non-executable methodology with
  bundle files; git installs with commit tracking, zip upload, in-browser
  editing, marketplace.
- **Workflows** — node-graph process engine with variables, conditions,
  failure policies, dry-run, and a WYSIWYG canvas with plain-language drafting.
- **Schedules** — cron jobs for skills, scripts, workflows and LLM prompts.
- **Confirmation queue and audit log** — risk-based decisions with a
  non-downgradable destructive guard; every tool call audited.
- **Security posture** — loopback-only by default, token auth on REST and
  WebSocket, keys in the OS keyring.
- **Entrances** — CLI (REPL and one-shot), local web console, WeCom callback.

## Unreleased (in development)

### A wave of security hardening

- **Compound commands are classified segment-by-segment** in the platform
  dialect — `ls && sudo rm -rf x` is `destructive`, not *readonly*; the
  permission engine now takes its platform from the host OS.
- **No execution path bypasses `guard()`** — workflow scripts, scheduled
  scripts and *AI fix* debug runs are judged and audited individually; a
  declared risk level is a lower bound only.
- **`deny` is final** — "always allow" and the night window can no longer
  turn an explicit deny into a confirmable prompt; learned allow rules are
  sub-command scoped and never learned for destructive commands.
- **Confirmations apply at most once**, while pending and unexpired.
- **Default bind is `127.0.0.1`** (was `0.0.0.0`).

### Feature waves

- **Bots and bot group chats** — custom persona assistants, two to six bots
  sharing one group conversation, avatar upload, export/import, scheduled
  group posts.
- **Sub-agent orchestration** — the orchestrator delegates execution to
  executor agents that run as tools; definitions are YAML under
  `~/.my-jarvis/subagents/` with user overrides.
- **Notebooks** — NotebookLM-style source workbench with chat, and generated
  artifacts (PPT slides, HTML, documents) that continue as chat sessions.
- **Dev zones** — drive existing coding CLIs (CodeBuddy, Claude Code, Codex,
  opencode…) as managed runs with completion push and an embedded real-PTY
  terminal.
- **Shortcuts** — two-level categories, typed parameters, recording of browser
  and desktop operations, a `prompt` script kind.
- **Channels** — WeCom AI bot over a long connection, plus a WhatsApp bridge.
- **Curated skill preinstall** — sixteen seeded skills from built-in sources
  at first startup.

<div class="grid cards" markdown>

- :material-history: **[Full changelog](https://github.com/tyr-zhang/my-jarvis/blob/main/CHANGELOG.md)**
  Every entry, including fixes.
- :material-tag: **[GitHub releases](https://github.com/tyr-zhang/my-jarvis/releases)**
  Tags and archives.
- :material-help-circle: **[FAQ](faq.md)**
  Known limitations, stated plainly.

</div>
