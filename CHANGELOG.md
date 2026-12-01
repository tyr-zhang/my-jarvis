# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- **Shortcuts** — a saved, named script as a first-class object
  (`~/.my-jarvis/shortcuts/<id>/{manifest.yaml, script.*}`): fixed top-level
  category plus free second level, typed parameters (`{{params.x}}` for text
  kinds, `JARVIS_PARAMS` JSON for `python`), its own risk level, dry run.
  Invokable from chat (`run_shortcut`), the console, a workflow `shortcut` node,
  a `kind: shortcut` schedule, or `jarvis shortcuts run`.
- **Recording manual operations into a shortcut** — browser recording via
  `playwright codegen`, and macOS desktop recording via a CGEventTap +
  accessibility recorder that emits a JXA replay script. Clicks resolve to
  accessibility elements where possible; coordinate fallbacks are marked
  fragile. Both produce a draft you review before it is saved. Requires the new
  `record` optional dependency group.
- **Credential scrubbing for browser recordings** — values typed into
  password-like fields are replaced with `{{params.secretN}}` placeholders
  before a draft can be saved, so recording a login does not write a plaintext
  password to disk.
- **Connectors** — one MCP server per connector (`stdio` / `sse` / `http`),
  my-jarvis acting as the MCP client. Credential values live in the system
  keychain under `connector/<id>/<NAME>` and are write-only through the API;
  stdio children receive the MCP SDK's safe default environment plus the
  connector's own `env` and credentials, never the gateway's full environment.
  Connected tools are offered to the main agent; a test-connection action lists
  discovered tools without touching the live instance.
- **Permission coverage for MCP tool calls** — classified as `network`
  (`confirm` by default, i.e. uniform confirmation), audited as
  `mcp:<connector>/<tool>`. Two new `permissions.yaml` rule types: `shortcut`
  (id, globbable) and `mcp` (`server` + `tool`, both globbable).
- **Workflow nodes** `shortcut` and `connector`, including canvas toolbar and
  property-panel support. Unlike plain `script` nodes, both are judged by the
  permission engine individually.
- **Console pages** for shortcuts (category tree, editor, dry run/run,
  recording) and connectors (transports, credentials, test connection, tool
  list).
- **CLI** — `jarvis shortcuts list|run|record` and `jarvis connectors
  list|test`.
- Docs: [Shortcuts](docs/shortcuts.md) and [Connectors](docs/connectors.md),
  with Chinese mirrors.

### Changed

- `openai-agents` floor raised to `>=0.24` (uses `MCPServerManager` and
  `tool_input_guardrails`).
- `propose_sop` and `run_shortcut` are now registered under the names the system
  prompt tells the model to call; previously `propose_sop` was exposed to the
  model as `_propose_sop_impl`.
- Connector connect errors are unwrapped from anyio `TaskGroup` exception groups
  into a readable cause, and the connect timeout follows each connector's
  `timeout` (a first `npx -y …` launch exceeds the old fixed 10s).

### Fixed

- **Recording sessions survive a gateway restart.** The session table was
  in-memory only: after a restart "stop recording" 404'd, the recorder process
  (browser window and all) was orphaned, and the draft became unreachable.
  Sessions now persist a descriptor under `recordings/<rid>/session.json` and
  are re-attached on startup — a still-running recorder is picked up again, an
  exited one has its draft collected (scrubbed as usual). Directories left by
  sessions started before this change are recovered by scanning the process
  table.
- "Stop recording" now closes the browser window too: recorders run in their
  own process group and the whole group is terminated.
- The record drawer lists existing sessions, so a page refresh no longer
  orphans an in-progress recording.
- Desktop recording replay: coordinate-fallback clicks were generated as
  `SE.click({at: …})`, which System Events rejects with
  *can't convert the type (-1700)* — the `at` parameter is only valid when
  the click is sent to a process object. The generator now emits
  `proc().click({at: …})`; scripts saved before the fix need the same one-line
  edit.
- Desktop replay no longer hangs on big accessibility trees. Searching for a
  labeled click walked the **entire** frontmost-process tree with no budget —
  on Chrome (which exposes the whole page DOM as AX elements, one AppleEvent
  round-trip per node) that is minutes of silent "running…" with nothing
  happening. The search is now time- and node-budgeted (6 s / 4000 nodes,
  2 s for the Dock), and labeled clicks fall back to their **recorded
  coordinates** when the element is not found in budget — the exact spot the
  user clicked — instead of failing.
- Connector `stdio.command` now accepts a **full command line** (`npx -y
  server-filesystem ~/Documents`) instead of requiring the executable and its
  arguments in separate fields — pasting one line into the command field
  produced *executable not found*, because spawn treats the whole string as one
  filename. Lines are split on save and at build time (existing saved connectors
  self-heal), and `~` in args/cwd is expanded since spawn runs no shell. The
  not-found error now also says exactly that when the failing name contains
  spaces.
- Desktop recordings stopped from the web drawer always ended with the click on
  the **stop-recording button itself** — a button that does not exist at replay
  time, so every such recording failed with *element not found*. The generator
  now strips that closing click (plus an adjacent unlabeled coordinate click,
  usually a first missed attempt at the same button). Special keys (delete,
  escape, arrows) were also captured as raw control characters inside typed
  text — they are now recorded as key steps, and non-printable characters are
  filtered from the text buffer.
- Desktop recording replay could not click **Dock items** (or menu-bar items):
  the generated `clickTarget` only searched the frontmost process's *windows*,
  and dock items live in the Dock process while menu items live in the menu
  bar. The search now starts at the frontmost process root (whose UI elements
  include both windows and the menu bar) and falls back to the Dock process.

### Known limitations

- Hot reload disconnects and reconnects **all** connectors; stdio children
  restart and in-flight calls fail.
- Desktop recording needs macOS **Accessibility** and **Input Monitoring**
  permissions; steps that fall back to screen coordinates break when the
  resolution or window position changes.
- MCP prompts and resources are not surfaced — tools only.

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
