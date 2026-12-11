# HTTP API

**English** · [简体中文](api.zh-CN.md)

The gateway exposes a small REST API plus one WebSocket. Everything the console
does is available here, which makes scripting and CI integration
straightforward.

```
Base URL   http://127.0.0.1:8080
Auth       X-Jarvis-Token: <token>       (or ?token= on the WebSocket)
Token file ~/.my-jarvis/token            (mode 0600; printed by `jarvis token`)
```

Requests without a valid token get `401 {"detail": "invalid token"}`. The
server binds loopback only by default; do not expose it without TLS and a proxy
that enforces auth.

## Conventions

- JSON in, JSON out. Errors are FastAPI-style: `{"detail": "message"}` with
  `400` (bad input), `404` (missing), `409` (duplicate), `500` (unexpected).
- Lists are returned directly (`[...]`); paginated results carry `{total, items}`.
- Timestamps are ISO-8601 UTC strings.
- The API is synchronous where the work is: `POST /api/chat` waits for the agent
  (including confirmation waits) and returns the reply.

## Chat and streaming

### `POST /api/chat`

```bash
curl -s -H "X-Jarvis-Token: $TOKEN" localhost:8080/api/chat \
  -H 'content-type: application/json' \
  -d '{"text": "list my Downloads by size", "workspace_id": "ws_ab12"}'
```

```json
{"ok": true, "reply": "...", "workspace_id": "ws_ab12", "session_id": "ws_ab12"}
```

`workspace_id` is optional; omit it and the message lands in the entrance's
default ephemeral workspace. `entrance` defaults to `web`.

### `WS /api/ws?token=<token>`

Open with a valid token or the handshake is closed with code `4401`. Send an
inbound message:

```json
{"entrance": "web", "workspace_id": "ws_ab12", "text": "read the build log"}
```

Receive outbound messages:

| `type` | Meaning | Extra fields |
|--------|---------|--------------|
| `reply` | agent answer | `text`, `session_id` |
| `confirm_request` | approval needed | `confirm: {action_id, summary, risk_level, expires_at}` |
| `task_progress` | long task progress | `text` |
| `push` | scheduled task output | `text`, `entrance` |

A `confirm_request` is answered with the REST endpoint below, not over the
socket. Any number of clients may connect; pushes go to all of them.

## Workspaces

| Method | Path | Body / query | Result |
|--------|------|--------------|--------|
| GET | `/api/workspaces?type=` | `ephemeral` \| `project` | list |
| POST | `/api/workspaces` | `{name, type, description, workdir, notes, pinned_skills}` | `{workspace}` |
| GET | `/api/workspaces/{id}` | — | workspace |
| PUT | `/api/workspaces/{id}` | same as POST, empty fields ignored | `{workspace}` |
| DELETE | `/api/workspaces/{id}` | — | `{ok}` |
| GET | `/api/workspaces/{id}/history?limit=` | persisted chat messages (ascending) | `[{role, text, created_at}]` |
| POST | `/api/workspaces/{id}/context/clear` | — | `{ok}` — wipes the agent's session memory (agent_sessions.db); the visible chat log is kept |
| POST | `/api/workspaces/{id}/context/compact` | — | `{ok, before, after, summary, memory_saved[{scope, key}]}` — the LLM SPLITS the history by rules: stable facts go into long-term memory via `upsert_memory` (workspace scope rides with the workspace, global for user prefs; ≤ 8 entries, invalid ones dropped, upsert idempotent), and the continuation state replaces the whole history as ONE summary item that names the saved memory keys. `{ok: false, error}` on LLM/parse failure with the session untouched |

Every workspace payload also carries `context: {items, chars, tokens, window,
percent}` — the size of the agent session history backing that workspace
(heuristic token estimate: CJK ≈ 1 token/char, rest ≈ 4 chars/token; excludes
system prompt and tool schemas), with `percent` = tokens / `window` — the
reference context window (`agent.context_window_tokens`, default 200k), shown
in the chat-area head and turning warn-colored past 80% — and
`auto_compact` (bool). With `auto_compact` on, the message router compacts the session
automatically before dispatch when the estimate exceeds `agent.auto_compact_tokens`
(default 50000); compaction failure degrades to running uncompacted.

## Bots

Custom persona assistants (design: `docs/design/bots.md`). A bot gets a
dedicated `type='bot'` workspace (id == bot id, hidden from the default
workspace list) and bot-scoped long-term memory (`memories.scope='bot'`).
Chats flow through the same router as workspace chats; `POST /api/bots/{id}/chat`
is the HTTP fallback for the WebSocket. Capability tiers gate tools:
`chat` = bot memory only, `skilled` adds `use_skill`/`read_skill_file`,
Tools are fixed to bot-scoped memory (save_memory/search_memory); group runs additionally get `send_to_bot`. Tool calls pass
the permission engine and are audited with `subagent=bot:<name>`.

| Method | Path | Body / query | Result |
|--------|------|--------------|--------|
| GET | `/api/bots` | — | list |
| POST | `/api/bots` | `{name, title, description, greeting, avatar_emoji, avatar_color, model_id?, status, is_primary}` | `{bot}` — description required; name unique; `model_id` must exist in Config → Models (blank = default model) |
| GET | `/api/bots/{id}` | — | bot |
| PUT | `/api/bots/{id}` | same as POST | `{bot}` — takes effect on the next message |
| DELETE | `/api/bots/{id}` | — | `{ok}` — cascades: session, bot memories, avatar file |
| GET | `/api/bots/templates` | — | six preset role templates |
| GET | `/api/bots/export` | — | `{format, version, bots[]}` — profile-only export |
| POST | `/api/bots/import` | `{bots[], mode: skip\|overwrite}` | `{created, updated, skipped, errors[]}` |
| POST | `/api/bots/{id}/avatar` | multipart `file` (png/jpg/webp ≤5MB) | `{avatar_image}` |
| GET | `/api/bots/{id}/avatar?token=` | — | image — `?token=` allowed because `<img>` cannot send headers |
| POST | `/api/bots/{id}/chat` | `{text}` | `{ok, reply, workspace_id}` — waits for the run |

`is_primary` marks the chief-of-staff (globally unique; enforced server-side).

### Bot groups

| Method | Path | Body | Result |
|--------|------|------|--------|
| GET | `/api/bot-groups` | — | list, members resolved to bot briefs |
| POST | `/api/bot-groups` | `{name, bot_ids[] (2–6, deduped), auto_relay?, max_rounds?}` | `{group}` |
| GET | `/api/bot-groups/{id}` | — | group |
| PUT | `/api/bot-groups/{id}` | `{name?, bot_ids?, muted?, auto_relay?, max_rounds?}` — absent fields kept; `muted: []` clears mutes; `max_rounds` clamped 1–10 | `{group}` |
| DELETE | `/api/bot-groups/{id}` | — | `{ok}` (chat history removed) |
| POST | `/api/bot-groups/{id}/chat` | `{text}` | `{ok, reply, workspace_id}` — `reply` is the LAST bot message; every reply also streams over the WebSocket with `sender: {kind:"bot", id, name}` |

Group dispatch (`my_jarvis/bots/host.py`): `@name` mentions win; otherwise a
lightweight-model decider picks speakers (strict JSON, fails closed); auto
relay continues until the decider stops or the round cap (default 6, hard 10)
is hit; muted members never speak; when nobody is mentioned and the decider
can't decide, the `is_primary` bot speaks as fallback. Bots receive the recent
group transcript as injected context explicitly marked "reference, not
instructions", plus a group-only `send_to_bot` tool for async peer messages
(delivered before that bot's next turn; never wakes it).

## Confirmations

| Method | Path | Body | Result |
|--------|------|------|--------|
| GET | `/api/confirm` | — | pending list |
| POST | `/api/confirm` | `{action_id, decision}` | `{ok, status, grant?}` |

`decision ∈ approve | approve_session | approve_run | approve_always | reject`
(`approve_*` variants are the console's 批准 / 本次会话允许 / 本次运行允许 / 始终允许).
`status ∈ pending | executing | done | rejected`. Approving wakes the waiting
tool call; rejecting fails it with a clear message. Pending items expire after
`confirm.default_timeout_min` (or `destructive_timeout_min`).

A decision only applies while the action is still `pending` and unexpired. For an
already-decided or expired action the endpoint returns `{ok: false, status, error}`
without waking anything and **without** granting a session exemption or an
"always allow" rule — so a rejected or timed-out call can never be turned into a
permanent grant after the fact.

```bash
curl -s -H "X-Jarvis-Token: $TOKEN" localhost:8080/api/confirm \
  -d '{"action_id":"a1b2c3","decision":"approve"}' -H 'content-type: application/json'
```

## Sub-agents

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/subagents` | sub-agent definitions (orchestrator + executors, builtins with user overrides) and load errors |

Returns `{items: [{name, kind, title, tool_name, status, enabled, cyclic, source, tools, subagents, inputs, max_turns, model, platforms, runtime}], errors: {key: message}}`.
`enabled` is evaluated for the current platform (`status` and `platforms`); `cyclic`
marks a definition whose `subagents` form a cycle; `source` is `builtin` or
`user` (an overridden builtin reports `user`). `errors` keys identify the file
(`builtin:<file>`, `user:<file>`) or the definition (`user:<name>`,
`definition:<name>`). The list is reloaded from
`~/.my-jarvis/subagents/` on every call and on every chat turn, so an edit to a
`<name>.yaml` applies to the next message. Definitions and the override format are
described in [Sub-agents](subagents.md).

```bash
curl -s -H "X-Jarvis-Token: $TOKEN" localhost:8080/api/subagents
```

## Skills

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/skills` | list (`name, description, status, triggers, files, source`) |
| GET | `/api/skills/{name}` | detail including `body` |
| POST | `/api/skills` | create `{name, description, triggers, status, body}` |
| PUT | `/api/skills/{name}` | update |
| DELETE | `/api/skills/{name}` | delete (user skills only) |
| POST | `/api/skills/{name}/status` | `{status: "active"\|"disabled"}` |
| GET | `/api/skills/{name}/file?path=` | read a bundle file `{path, content, binary}` |
| PUT | `/api/skills/{name}/file` | `{path, content}` — create or overwrite text |
| POST | `/api/skills/{name}/files` | multipart `file` + optional `path` |
| DELETE | `/api/skills/{name}/files` | `{path}` |
| POST | `/api/skills/from-git` | `{url, ref?, path?, name?, force?}` |
| GET | `/api/skills/{name}/update-check` | remote commit vs installed |
| POST | `/api/skills/{name}/update` | reinstall at the recorded ref |
| POST | `/api/skills/upload` | multipart zip bundle |

```bash
curl -s -H "X-Jarvis-Token: $TOKEN" localhost:8080/api/skills/from-git \
  -H 'content-type: application/json' \
  -d '{"url":"https://github.com/org/skill-repo","path":"skills/report"}'
```

## Marketplace

| Method | Path | Body |
|--------|------|------|
| GET | `/api/market` | — → `{sources, skills[]}` with `installed`/`updatable` flags |
| POST | `/api/market/refresh` | `{source}` |
| POST | `/api/market/install` | `{name, source, force?}` |
| POST | `/api/market/update` | `{name}` — refreshes the git source first, then reinstalls |

## Shortcuts

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/shortcuts` | list; `?category=` / `?subcategory=` filter |
| GET | `/api/shortcut-categories` | `{categories[], script_kinds[], tree[]}` for the category nav |
| GET | `/api/shortcuts/{id}` | detail including `script_text` |
| POST | `/api/shortcuts` | create `{id, name, description, category, subcategory, script:{kind,risk,timeout}, script_text, params, triggers, status}` |
| PUT | `/api/shortcuts/{id}` | update (changing `script.kind` renames the script file) |
| DELETE | `/api/shortcuts/{id}` | delete (user shortcuts only) |
| POST | `/api/shortcuts/{id}/status` | `{status: "active"\|"disabled"}` |
| POST | `/api/shortcuts/{id}/run` | `{params, dry}` → `{ok, output, exit_code, duration_ms}` |
| POST | `/api/shortcuts/{id}/fix` | optional `{failing, error}` → `{ok, original, fixed, explanation}` |
| POST | `/api/shortcuts/export` | `{ids?}` — omit `ids` for all → `{format: "jarvis-shortcuts", version, exported_at, shortcuts[]}` (each entry = manifest fields + `script_text`) |
| POST | `/api/shortcuts/import` | `{shortcuts[], mode: "skip"\|"overwrite"}` → `{created[], updated[], skipped[], failed[{id, error}]}`; writes to the user directory, per-item validation, one bad entry doesn't block the rest |

`script.file`, when sent, must be a plain file name inside the shortcut's
directory — anything with a path separator, an absolute path or `..` is
rejected with `400`.

`run` takes the full permission path: a `write` shortcut suspends into the
confirmation queue exactly as it would from chat — the request **blocks** until
approved, rejected, or the confirmation times out. Clients surface this by
polling `GET /api/confirm` (match on `session_id: "shortcut-<id>"`) and calling
`POST /api/confirm`. `dry: true` executes only `readonly` shortcuts and cannot
block.

`fix` (the console's *AI fix*) runs the script line by line to locate the
failure when no `{failing, error}` is supplied. That debug run is a real
execution and takes the same permission path as `run` — each line is judged,
confirmed and audited (`session_id: "shortcut-<id>"`). A line that is denied or
not approved stops the debug run and the endpoint returns `{ok: false, error}`
instead of a fix.

```bash
curl -s -H "X-Jarvis-Token: $TOKEN" localhost:8080/api/shortcuts/disk-usage/run \
  -H 'content-type: application/json' -d '{"params":{"path":"/tmp"}}'
```

### Recording

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/api/shortcuts/record` | `{mode: "browser"\|"ui", url?}` → `{rid, state, ...}` |
| GET | `/api/shortcuts/record/{rid}` | poll → `state: running\|finished\|failed`, plus `script_text`, `params`, `warnings` |
| POST | `/api/shortcuts/record/{rid}/stop` | stop and collect the draft (how `ui` mode ends) |
| POST | `/api/shortcuts/record/{rid}/save` | same body as create → persists the draft |
| DELETE | `/api/shortcuts/record/{rid}` | cancel and discard |

`400` with an actionable message when the optional dependency is missing
(`playwright`, `pyobjc`) or the platform is unsupported. Drafts are discarded
after 6 hours. `warnings` carries the credential-scrub notice and any fragile
coordinate steps.

## Connectors

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/connectors` | list with `online`, discovered `tools`, `error` |
| GET | `/api/connectors/{id}` | detail (same shape) |
| POST | `/api/connectors` | create `{id, name, description, transport, stdio\|url+headers, credentials[], credential_target, tool_filter, timeout, status}` |
| PUT | `/api/connectors/{id}` | update |
| DELETE | `/api/connectors/{id}` | delete (also clears its keychain entries) |
| POST | `/api/connectors/{id}/status` | `{status}` → `{online, error}` |
| POST | `/api/connectors/{id}/test` | connect once → `{ok, tools[]}` or `{ok: false, error}` |
| PUT | `/api/connectors/{id}/credentials` | `{name, value}` → keychain (write-only; the name must be declared) |
| DELETE | `/api/connectors/{id}/credentials` | `{name}` → clear |

Create, update, delete, status change and credential writes all **reconnect all
connectors** and report the resulting `online` / `error` for the one you touched.
Credential values are never returned: listings carry
`credentials: [{name, has_value}]`.

## Workflows

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/workflows` | list |
| GET | `/api/workflows/{id}` | full manifest |
| POST | `/api/workflows` | create as `candidate` |
| PUT | `/api/workflows/{id}` | update (validates; bumps `version`) |
| DELETE | `/api/workflows/{id}` | delete (user workflows only) |
| POST | `/api/workflows/draft-from-nl` | `{prompt, save?}` → graph draft |
| POST | `/api/workflows/{id}/run` | `{mode: "dry"\|"full", params}` → run record |
| GET | `/api/workflows/{id}/runs?limit=20` | history |
| GET | `/api/runs/{run_id}` | one run with per-node results |
| POST | `/api/workflows/export` | `{ids?}` — omit `ids` for all → `{format: "jarvis-workflows", version, exported_at, workflows[]}` (each entry = the normalized manifest: nodes with inline scripts, `on` triggers, status) |
| POST | `/api/workflows/import` | `{workflows[], mode: "skip"\|"overwrite"}` → `{created[], updated[], skipped[], failed[{id, error}]}`; per-entry validation (id may not clash with a skill), one bad entry doesn't block the rest; schedules re-arm via trigger sync — an imported active workflow with `on.schedule` takes effect immediately |

Create body:

```json
{
  "description": "Disk inspection",
  "trigger_examples": ["check disk"],
  "params": {"threshold": {"type": "integer", "default": 85}},
  "on_failure": "notify",
  "on": {"schedule": "0 8 * * *"},
  "start": "start",
  "nodes": [
    {"id": "start", "type": "start", "next": "check"},
    {"id": "check", "type": "script", "next": "end",
     "script": {"kind": "shell", "text": "df / | tail -1 | awk '{print $5}'", "risk": "readonly"}},
    {"id": "end", "type": "end"}
  ]
}
```

`full` mode is refused for `candidate` workflows (the response carries `error`),
so nothing un-reviewed runs unattended.

### Skills/workflow unified list (legacy paths)

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/scripts` | all flows (skills + workflows) |
| POST | `/api/scripts/{id}/status` | `{status}` |
| POST | `/api/scripts/{id}/promote` | enable |

## Candidates

| Method | Path | Body |
|--------|------|------|
| GET | `/api/candidates` | — |
| POST | `/api/candidates/from-session` | `{session_id}` or `{workspace_id}` — mine a successful session |
| POST | `/api/candidates/{id}/promote` | `{}` — write and enable a workflow |
| DELETE | `/api/candidates/{id}` | — |

## Channels

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/channels` | channel types with binding status (wecom includes live connection state) |
| GET | `/api/channels/{type}/messages?limit=` | recent inbound messages incl. rejected + current whitelist |
| POST | `/api/channels/{type}/whitelist` | `{userid}` → append to `allowed_userids` (deduped) |
| PUT | `/api/channels/{type}` | `{enabled, agent_id?, allowed_userids?, notes?}` |
| PUT | `/api/channels/{type}/credentials` | `{name, value}` → keychain (write-only) |
| DELETE | `/api/channels/{type}/credentials` | `{name}` → clear |
| POST | `/api/channels/wecom/test` | opens the WebSocket and subscribes — validates Bot ID + Secret `{ok, error?}` |

## Dev zones

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/devzones` | list with running/total run counts |
| GET | `/api/devzones/{id}` | detail including recent runs |
| POST | `/api/devzones` | create `{id, name, workdir, description}` (workdir must exist) |
| PUT | `/api/devzones/{id}` | update |
| DELETE | `/api/devzones/{id}` | delete (refused while runs are live) |
| GET | `/api/agents` | agent profiles with `installed` flags |
| PUT | `/api/agents/{name}` | save profile (user copy overrides builtin) |
| POST | `/api/devzones/{id}/run` | `{agent, prompt, timeout_min?, launch_id?}` → gated, `{ok, run_id, …}` |
| POST | `/api/term/sessions` | open an interactive terminal (real PTY on POSIX; ConPTY via pywinpty on Windows): `{command?, shell?, cwd?}` or `{zone, agent}` (interactive profile form); gated, `{ok, sid}` |
| GET | `/api/term/sessions` | live terminal sessions |
| POST | `/api/term/sessions/{sid}/kill` | kill the session (process group on POSIX) |
| WS | `/api/term/{sid}/ws?token=` | bidirectional terminal: client sends `{"t":"i","d":<b64>}` (input) / `{"t":"r","c":cols,"w":rows}` (resize); server sends `{"t":"o","d":<b64>}` (output) / `{"t":"e","code"}` (exit) |
| GET | `/api/devzones/{id}/runs` | run history |
| GET | `/api/agent-runs/{run_id}` | status + output tail; `?since=<offset>` → `{chunk, next}` byte-offset delta (CLI live follow) |
| POST | `/api/agent-runs/{run_id}/stop` | kill the process group |

The run endpoint takes the full permission path like the shortcut run does —
a write-level launch confirms inline (console) or in conversation (chat).

## Memory

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/memories` | list; `?workspace_id=&scope=&status=&q=&category=` |
| GET | `/api/memories/preview?workspace_id=` | `{text, injected, active_total, chars}` — what the next prompt injects |
| POST | `/api/memories` | create `{key, value, scope, workspace_id?, category?, pinned?, expires_at?}`; same-key conflict → 409 |
| PUT | `/api/memories/{id}` | patch `{key?, value?, category?, pinned?, status?, expires_at?}` |
| DELETE | `/api/memories/{id}` | hard delete (archiving is `PUT status`) |

The agent-side tools (`save_memory` upsert, `search_memory`) are not REST
endpoints — they run through the agent like any other tool.

## Schedules

| Method | Path | Body |
|--------|------|------|
| GET | `/api/schedules` | — → `{items}` |
| POST | `/api/schedules` | `{cron, kind, payload, push_entrance, name}` |
| POST | `/api/schedules/{id}/toggle` | — |
| POST | `/api/schedules/{id}/run` | — (run now) |
| DELETE | `/api/schedules/{id}` | — |

`kind` and `payload`:

| kind | payload |
|------|---------|
| `llm` | `{"prompt": "..."}` |
| `skill` | `{"skill": "weekly-report", "task": "..."}` |
| `script` | `{"kind": "shell", "text": "...", "risk": "readonly"}` |
| `shortcut` | `{"shortcut": "disk-usage", "params": {}}` |
| `workflow` | `{"workflow": "daily-inspection", "params": {}}` |
| `bot_group` | `{"group_id": "bgrp-…", "message": "..."}` — posts the message into the group as the user; the host dispatches normally |

```bash
curl -s -H "X-Jarvis-Token: $TOKEN" localhost:8080/api/schedules \
  -H 'content-type: application/json' \
  -d '{"cron":"0 8 * * *","kind":"workflow",
       "payload":{"workflow":"daily-inspection","params":{"threshold":90}},
       "push_entrance":"web","name":"morning disk check"}'
```

Protected `wf:<id>` entries mirror workflow `on.schedule` and cannot be toggled
or deleted here.

## Configuration

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/config` | effective config + `key_status` (route, has_key, source) |
| PUT | `/api/config` | partial update of one or more sections |
| POST | `/api/config/test-model` | one-token live call |
| GET | `/api/permissions` | `{yaml}` |
| PUT | `/api/permissions` | `{yaml_text}` — validated before write |
| POST | `/api/reload` | reload permissions, models, scripts, triggers, timeouts |

```bash
curl -s -H "X-Jarvis-Token: $TOKEN" localhost:8080/api/config \
  -H 'content-type: application/json' \
  -d '{"models": {"model": "gpt-4.1"}}'
```

`api_key` inside `models` is written to the OS keyring, never to YAML. An empty
string deletes the keyring entry.

## Audit and status

### `GET /api/audit`

Query: `page` (1-based), `size` (≤ 200), `decision`, `tool_name` (substring),
`entrance`, `session_id`.

```json
{"total": 1284, "items": [{"id": 1284, "ts": "2026-11-30T08:00:00Z",
  "entrance": "web", "session_id": "ws_ab12", "tool_name": "run_command",
  "decision": "confirm", "risk_level": "write", "exit_code": 0,
  "duration_ms": 412, "params": "...", "rule": "categories.write"}]}
```

### `GET /api/status`

```json
{"status": "online", "version": "1.0.0", "authenticated": true, "uptime_s": 5123,
 "pending": 0, "schedules": 3, "scripts_active": 2, "shortcuts_active": 5,
 "connectors_online": 1, "ws_clients": 1}
```

Without an `X-Jarvis-Token` header only `status` / `version` /
`authenticated: false` are returned. With a header the token must be valid
(otherwise `401`) — the console login box relies on this — and the run details
are included. No token fragment is ever echoed.

## WeCom callback

`GET /wecom/callback` verifies the URL signature; `POST /wecom/callback`
receives encrypted messages. Both are public by design and verify the WeCom
signature instead of the JSON token. Disable WeCom if you do not use it.

## Rate and size limits

There is no rate limiting — this is a local, single-user service. Uploads are
capped (zip bundles and bundle files), and audit pages are capped at 500 rows per
request. Each WebSocket connection may have at most 8 agent runs in flight.
