# my-jarvis documentation

**English** · [简体中文](index.zh-CN.md)

| Document | What it covers |
|----------|----------------|
| [Getting started](getting-started.md) | Install, first run, first conversation, first workflow, troubleshooting |
| [Architecture](architecture.md) | Layers, data flow, trust boundaries, execution pipeline |
| [Concepts](concepts.md) | Workspaces, skills, shortcuts, connectors, workflows, schedules, candidates |
| [Workflows](workflows.md) | Node reference, variables, conditions, failure policies, examples |
| [Skills](skills.md) | `SKILL.md` format, bundles, git installs, marketplace, file editing |
| [Shortcuts](shortcuts.md) | Saved scripts, two-level categories, parameters, recording browser and desktop operations |
| [Connectors](connectors.md) | MCP servers, transports, credentials in the keychain, per-tool permissions |
| [Dev zones](devzones.md) | Code directories, coding-agent profiles (CodeBuddy/Claude/Codex…), managed runs with completion push |
| [Channels](channels.md) | Messaging-platform bindings (WeCom first — talk to jarvis from WeChat), credentials in the keychain, sender whitelist |
| [Configuration](configuration.md) | `jarvis.yaml`, `permissions.yaml`, environment variables, keyring |
| [Sub-agents](subagents.md) | Orchestrator + executors as tools; YAML definitions, user overrides |
| [Notebooks](notebooks.md) | NotebookLM-style sources → PPT / HTML slides / mind map generation |
| [HTTP API](api.md) | Every REST endpoint and the WebSocket protocol |
| [Security model](../SECURITY.md) | Threat model, guarantees, reporting |
| [Contributing](../CONTRIBUTING.md) | Invariants, dev setup, PR process |
| [Changelog](../CHANGELOG.md) | Release history and known limitations |

## Internal design notes

These are the original design documents (Chinese). They are kept for historical
context and may lag behind the code.

- [`design/detailed-design.md`](design/detailed-design.md) — detailed design with a
  feature-to-implementation mapping appendix
- [`architecture/gateway.md`](architecture/gateway.md) — gateway architecture and decision log
- [`product/index.html`](product/index.html) — product page (static HTML)
