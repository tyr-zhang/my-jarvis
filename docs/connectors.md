# Connectors

**English** · [简体中文](connectors.zh-CN.md)

A connector is **one MCP server registered with my-jarvis** — the plumbing to an
external system. It is where credentials, login state and transport live. The
tools it exposes are decided by that server, not by my-jarvis: my-jarvis is the
MCP *client*.

Once connected, the server's tools appear to the agent like any other tool —
except every call goes through the permission engine first and lands in the audit
log. By default that means **every connector call asks for confirmation**.

Pair them with [shortcuts](shortcuts.md): a connector answers "which external
system", a shortcut answers "what do I want done".

![Connectors page](images/connectors.png)

## Anatomy

```
~/.my-jarvis/connectors/local-docs.yaml
```

```yaml
id: local-docs
kind: connector
name: Local documents
description: Read files under ~/Documents
transport: stdio              # stdio | sse | http
stdio:
  command: npx
  args: ["-y", "@modelcontextprotocol/server-filesystem", "/Users/me/Documents"]
  cwd: ""
  env: {}                     # non-sensitive only
credentials: [API_TOKEN]       # names only — values live in the keychain
credential_target: env         # env | header
tool_filter:
  allow: []                    # empty = all tools the server exposes
  block: []
timeout: 10
status: active                 # active | disabled
```

### Transports

- **stdio** — my-jarvis launches the server as a child process. Most MCP servers
  ship this way (`npx`, `uvx`, a local binary).
- **sse** / **http** — a remote endpoint. Set `url`, plus `headers` for
  non-sensitive values.

### Credentials

The YAML holds only credential *names*. Values go to the system keychain
(service `my-jarvis`, key `connector/<id>/<NAME>`) — never to a config file,
never to the database, and never returned by the API. The console's credential
dialog is write-only: you can overwrite or clear a value, not read it back.
Listings report `has_value` and nothing else.

At connect time the values are resolved and injected either into the child
process environment (`credential_target: env`) or into request headers
(`credential_target: header`).

**The child process does not inherit the gateway's environment.** It gets the
MCP SDK's safe default set (`PATH`, `HOME`, …) plus the connector's own `env`
plus its credentials — so your model API key is not handed to a third-party
server.

## Permissions

MCP tool calls are judged as the `network` category, which the shipped
`permissions.yaml` sets to `confirm`. That is the default: **uniform
confirmation** for anything reaching outside the machine.

This is policy, not hard-coding, so you can loosen it per tool once you trust
one. Rules match on server and tool, both globbable, either side omitted
meaning "all":

```yaml
rules:
  # let a read-only, high-frequency query through
  - match: { type: mcp, server: "jira", tool: "search_*" }
    policy: allow
  # never let the agent delete, even with approval
  - match: { type: mcp, server: "jira", tool: "delete_*" }
    policy: deny
```

Mechanically, my-jarvis attaches a tool-input guardrail to every tool a
connector exposes (the Agents SDK applies `tool_input_guardrails` per MCP tool),
and that guardrail is the single chokepoint through which calls reach the
permission engine, the confirmation queue, and the audit log. A denied call
returns an explicit failure message to the model rather than crashing the turn.

Audit rows use tool name `mcp:<connector>/<tool>`; arguments are truncated
before storage.

## Managing connectors

Console → **Connectors**: create, edit, **test connection** (connects once and
lists the discovered tools without touching the live instance), manage
credentials, enable/disable, delete, and "reconnect all".

```bash
jarvis connectors list          # includes online state and discovered tools
jarvis connectors test local-docs
```

A quick one to try, no credentials needed:

```yaml
transport: stdio
stdio:
  command: npx
  args: ["-y", "@modelcontextprotocol/server-filesystem", "/tmp/demo"]
```

First launch of an `npx` server downloads the package, which can take longer
than the default 10s — raise the connector's `timeout` if the first connect
fails but `test` later succeeds.

### Hot reload means reconnect

Saving a connector, changing a credential, or `POST /api/reload` disconnects and
reconnects **all** connectors. For stdio connectors that restarts the child
processes, and any call in flight fails. Reload when you're between tasks.

Connectors that fail to connect do not block startup: they are listed offline
with the reason, and the rest keep working.

## Using connectors elsewhere

**In conversation.** Tools of online connectors are offered to the orchestrator
automatically (the executor agents do not see them). The agent is instructed to
say what it is about to fetch or change
before calling, since these are side effects outside your machine.

**As a workflow node.** Add a `connector` node, pick connector and tool, and
give the call arguments as JSON (values may reference `{{params.x}}` or
`{{steps.<nodeId>.output}}`). The tool's text output becomes the node output.

Note one deliberate asymmetry: plain `script` nodes inside a workflow are not
judged individually — the workflow was confirmed once at its entry. Connector
nodes **are** judged individually, because a network side effect should not be
covered by a blanket approval given to the flow.

Dry runs skip connector nodes entirely.

## Limits

- Connectors are MCP servers only. An HTTP API without an MCP server in front of
  it is better reached from a [shortcut](shortcuts.md) script.
- Reload restarts stdio children (see above).
- Prompts and resources from MCP servers are not surfaced yet — tools only.
