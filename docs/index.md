# my-jarvis documentation

A local-first personal AI assistant that doesn't just answer — it acts, inside
the boundaries you set. One gateway on your machine, four ways in (CLI, web
console, WeCom, WhatsApp), every action gated by a permission engine and
written to an audit log. No hosted service in the middle.

![my-jarvis workspaces console](images/workspaces.png)

## Start here

<div class="grid cards" markdown>

- :material-rocket-launch: **[Getting started](getting-started.md)**
  From clean checkout to first skill and first workflow in about five minutes.
- :material-download: **[Install](install.md)**
  One-line install (macOS / Windows / Linux), from source, model key, service.
- :material-cog: **[Configuration](configuration.md)**
  Every key in `jarvis.yaml`, `permissions.yaml` and the environment.
- :material-help-circle: **[FAQ](faq.md)**
  Common symptoms, and the limits, stated plainly.

</div>

## Concepts

<div class="grid cards" markdown>

- :material-lightbulb: **[Concepts](concepts.md)**
  The model behind it all: workspaces, skills, shortcuts, connectors, channels,
  workflows, schedules, candidates.
- :material-architecture: **[Architecture](architecture.md)**
  Layers, data flow, trust boundaries, the execution pipeline.

</div>

## Capabilities

<div class="grid cards" markdown>

- :material-brain: **[Skills](skills.md)**
  `SKILL.md` methodology bundles, git installs, marketplace, in-browser editing.
- :material-socket: **[Connectors](connectors.md)**
  One MCP server per connector, keychain credentials, per-tool permissions.
- :material-keyboard: **[Shortcuts](shortcuts.md)**
  Saved scripts with categories and typed params; record browser and desktop ops.
- :material-sitemap: **[Workflows](workflows.md)**
  Node reference, variables, conditions, failure policies, examples.
- :material-account-tree: **[Sub-agents](subagents.md)**
  Orchestrator + executors as tools; YAML definitions, user overrides.
- :material-monitor: **[Dev zones](devzones.md)**
  Drive existing coding CLIs as managed runs with completion push and a real PTY.
- :material-chat: **[Channels](channels.md)**
  WeCom and WhatsApp bindings — talk to jarvis from your messenger.
- :material-notebook: **[Notebooks](notebooks.md)**
  NotebookLM-style sources → PPT / HTML slides / mind maps.

</div>

## Reference

<div class="grid cards" markdown>

- :material-api: **[HTTP API](api.md)**
  Every REST endpoint and the WebSocket protocol.
- :material-reload: **[Releases](releases.md)**
  Release highlights and the hardening wave in progress.

</div>

## Project

- [Security model](https://github.com/tyr-zhang/my-jarvis/blob/main/SECURITY.md) —
  threat model, guarantees, reporting
- [Contributing](https://github.com/tyr-zhang/my-jarvis/blob/main/CONTRIBUTING.md) —
  invariants, dev setup, PR process
- [Changelog](https://github.com/tyr-zhang/my-jarvis/blob/main/CHANGELOG.md) —
  full release history
