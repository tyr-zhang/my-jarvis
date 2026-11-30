# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [1.0.0] — 2026-11-30

First public release. The 3.x line was developed as a private product; 1.0.0 is
the same codebase, renumbered for a public launch and documented from scratch.

### Included

- **Workspaces** — multiple conversations, ephemeral or project-scoped, with
  isolated memory and project context injection (workdir, notes, pinned skills).
- **Skills** — Claude Code `SKILL.md` format, non-executable methodology with
  bundle files; create, edit files in the browser, install from git with commit
  tracking and update checks, upload zip bundles, enable/disable/delete.
- **Skill marketplace** — `builtin`, `git` and `local` sources; browse, install
  and update; two public sources configured by default.
- **Workflows** — node-graph process engine (`start`, `end`, `script`, `llm`,
  `skill`, `human`, `exclusive`, `parallel`), variables, a small condition
  language, failure policies (`abort` / `continue` / `notify`), dry-run and run
  history.
- **WYSIWYG canvas** — drag, connect, edit nodes and wires; plain-language
  drafting of a node graph; server-side validation.
- **Schedules** — cron jobs for `skill`, `script`, `workflow` and `llm`, with
  last-run status, run-now and workflow-declared triggers (`on.schedule`).
- **Confirmation queue** — risk-based decisions, timeouts, broadcast, and a
  non-downgradable destructive guard.
- **Audit log** — every tool call with decision, rule, exit code, duration and
  workspace; filterable in the console.
- **Entrances** — CLI (REPL and one-shot), local web console, WeCom callback.
- **Console** — workspaces, skills, workflows, schedules, audit, multi-tab
  config; four themes (night, paper, amber, forest).
- **Security posture** — loopback-only by default, token auth on REST and
  WebSocket, keys in the OS keyring, path-traversal-safe zip extraction.
- **Operations** — launchd service install/uninstall, rotating logs, SQLite
  storage, no external services required beyond the model endpoint.

### Known limitations

- Browser and desktop-UI automation run in-process subprocesses (no worker
  sandbox).
- A `human` workflow node holds the run in-process while it waits.
- UI automation is macOS-focused; the Windows adapter is a stub.

## Pre-release history (private 3.x)

- **3.2** — replaced the workflow form editor with the WYSIWYG flow canvas;
  port dragging, auto-wiring, inline validation.
- **3.1** — theme choice moved to config; skill bundle file management with
  in-browser editing and manual git updates; natural-language workflow drafting;
  navigation and config-route fixes.
- **3.0** — refactor: workspaces, management-only skills, JBPM-style workflow
  graph, typed schedules, tabbed config, multiple themes.
- **2.2** — skill marketplace (builtin/git/local), zip skill packages, full
  bundle attachments.
- **2.1** — skills as `SKILL.md` documents; workflows separated from skills.
- **2.0** — replaced fixed SOPs with skills + workflows.
- **1.x** — gateway, permission engine, confirmation queue, audit, SOP training,
  admin pages.

[Unreleased]: https://github.com/tyr-zhang/my-jarvis/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/tyr-zhang/my-jarvis/releases/tag/v1.0.0
