# Configuration

**English** · [简体中文](configuration.zh-CN.md)

Everything configurable lives in two YAML files:

| File | Controls |
|------|----------|
| `~/.my-jarvis/config/jarvis.yaml` | server, models, confirmations, heartbeat, WeCom, skill market, sessions, logging |
| `~/.my-jarvis/config/permissions.yaml` | what the agent may do without asking |

Both are created from the templates in the repository's `config/` directory on
first start. `JARVIS_HOME` relocates the whole data directory.

The console's **Config** page edits the same files through the API. Changes to
`server.port` and `heartbeat` need a gateway restart; everything else takes
effect immediately (`POST /api/reload` forces a full reload).

## `jarvis.yaml`

```yaml
server:
  host: 127.0.0.1
  port: 8080

models:
  base_url: ""                 # optional relay; empty = official / OPENAI_BASE_URL
  api_key_env: OPENAI_API_KEY
  model: "gpt-4.1"             # one model for everything

confirm:
  default_timeout_min: 10
  destructive_timeout_min: 30
  broadcast: false             # send confirmation requests to every entrance

heartbeat:
  enabled: false
  cron: "0 8 * * *"
  prompt: "Daily brief: date, Desktop and Downloads state, log highlights"
  entrance: web                # web | cli | wecom

wecom:
  enabled: false
  corp_id_ref: "my-jarvis/wecom/corp_id"
  secret_ref: "my-jarvis/wecom/secret"
  token_ref: "my-jarvis/wecom/callback_token"
  aes_key_ref: "my-jarvis/wecom/aes_key"
  agent_id: ""
  allowed_userids: []

skill_market:
  # 9 curated git sources (anthropic-skills / agent-browser / diagram-design / design / drawio-skill / fireworks-tech-graph / mermaid-skill / plantuml-skill / excalidraw) are
  # built in; 14 curated skills are seeded into the user skills dir at startup.
  seed_on_start: true
  sources: []          # optional extra sources; same-name curated entries are ignored

session:
  idle_timeout_min: 30
  retention_days: 30

log:
  dir: "~/.my-jarvis/logs"
```

### `server`

| Key | Default | Notes |
|-----|---------|-------|
| `host` | `127.0.0.1` | do not expose without a reverse proxy and TLS |
| `port` | `8080` | `JARVIS_PORT` overrides it for the CLI; restart required |

### `models`

Model definitions live in `models.items` — each entry is one OpenAI-compatible
provider endpoint with five fields:

```yaml
models:
  items:
    - id: deepseek-chat          # auto-generated (provider-model) when omitted
      provider: deepseek         # built-in provider key (see below)
      base_url: "https://api.deepseek.com/v1"
      model: "deepseek-chat"
      is_default: true           # exactly one entry is the active model
    - id: kimi
      provider: moonshot
      base_url: "https://api.moonshot.cn/v1"
      model: "moonshot-v1-8k"
      is_default: false
```

- **Provider** — a dropdown of built-in mainstream providers
  (`GET /api/config/providers`): OpenAI, DeepSeek, Moonshot Kimi, 智谱 GLM,
  阿里通义 Qwen, 字节豆包（方舟）, OpenRouter, SiliconFlow, Ollama (local),
  LM Studio (local), and a generic OpenAI-compatible **custom** entry.
  Selecting one prefills `base_url` (editable — self-hosted endpoints work).
- **API key** — stored per model in the OS keychain (`model/<id>`), entered in
  the console card; never written to `jarvis.yaml`. Legacy fallbacks:
  `api_key_env` env var → `OPENAI_API_KEY` env → keyring
  `my-jarvis/openai_api_key`.
- **Model** — fill `base_url` + key, then click 获取模型列表 in the console:
  the gateway proxies `GET {base_url}/models` and the field becomes a
  dropdown (free text still works).
- **is_default** — exactly one entry is active; the console enforces it
  (click a card to make it default). Agent definitions can pin a model with
  `model_id: <id>` (legacy field name `gateway:` still accepted); without it
  they run on the default model.

**Route resolution**: the `is_default` item (or the agent's pinned one)
supplies model / `base_url` / key; `OPENAI_BASE_URL` is the base-url fallback.
Old configs keep working without migration — `models.gateways` entries and
the flat `models.model` / `base_url` config are synthesized into items at
load time (the flat config becomes a `default` item).

**Keys are never written to `jarvis.yaml`, the database or the logs.** The
console shows only *has key* and *key source* per model;
`POST /api/config/test-model?id=<id>` makes a real one-token call;
`POST /api/config/list-models` proxies the model listing.

### `system`

```yaml
system:
  debug: false     # chat shows a trace line per tool call (verdict + result)
  devzones: true   # dev zones: off hides the console menu and disables the API
  lang: zh-CN      # UI + agent system-prompt language: zh-CN | zh-TW | en
```

`lang` drives two things at once: the console UI (a `t()`-wrapped dictionary
over ~650 strings; the Appearance tab also stores it in the browser) and the
agent **system prompts** (the orchestrator's and every executor's prompts ship
in all three languages). Agents are assembled anew on every run, so a language
change applies to the next message. Under a legacy dual-alias config an
executor can opt into the `light` model with `model: light` in its definition
(see [Sub-agents](subagents.md)).

`debug: true` makes workspace chats verbose: every tool call emits its summary,
permission verdict and result as a dim trace message — for troubleshooting.
Hot-applied (no restart).

Debug mode writes **two logs** in `~/.my-jarvis/logs/` (rotating 20MB×3):

- `ai-debug.log` — JSONL: every OpenAI request/response with the full payload,
  byte sizes, message/tool counts, latency and `usage` tokens
  (`prompt_tokens` / `completion_tokens` / `total_tokens` = context size).
- `ai-react.log` — human-readable **ReAct trace**: every LLM round expanded as
  `[system]` context, `[user]` prompt, `[assistant] 💭 Thought` + `🔧 Action`,
  `[tool] 👁 Observation`, and the response's `💭 Thought` / `🔧 Action` /
  `💬 Final`, annotated with model, message count, context characters and
  token usage.

Turn debug off and both stop logging; existing clients pick the change up
per-request.

**Debug views.** With `debug: true` the workspace header gains a *Debug*
button (hidden otherwise, hot-applied) that opens a drawer with **model
calls** — every request/response line of this session with model, attributed
agent, session, status, latency and token usage — and the **reasoning
trace**, the ReAct rounds rendered step by step, both filtered to the
current conversation (each workspace conversation is one session; every
record carries its session id). The data comes from
`ai-debug.log`. The list stays light (no payloads); the *Detail* view of a
record fetches the full payload on demand via `GET /api/debug/detail?id=` —
the real messages and tool definitions, rendered per message with the raw
JSON collapsible. That endpoint is still token-authenticated and
debug-gated; records rotate out of the log's tail window eventually.

`devzones: false` hides the console's *Dev Zones* menu and the dev-zone API
answers `404`; the dev-zone listing is no longer injected into agent prompts
either. It does not touch existing zone directories.

`POST /api/config/test-model` performs a real one-token call and reports
latency or the error — use it before blaming the agent.

### `confirm`

| Key | Default | Meaning |
|-----|---------|---------|
| `default_timeout_min` | 10 | pending confirmations expire after this |
| `destructive_timeout_min` | 30 | longer window for destructive actions |
| `broadcast` | false | ask all entrances instead of only the originating one |

Expired confirmations become `rejected`, never silently `allowed`.

### `agent`

| Key | Default | Meaning |
|-----|---------|---------|
| `auto_compact_tokens` | 50000 | estimated-token threshold for workspace auto-compact: a workspace with its 自动压缩 toggle on has its session history replaced by one LLM summary before dispatch when the estimate exceeds this |
| `context_window_tokens` | 200000 | reference context window for the 已用百分比 display in the chat-area head — set it to your configured model's real window |

### `heartbeat`

A single built-in recurring agent task. Equivalent to creating a schedule with
`kind: llm`, but declared in config so a fresh install has one exemplar. Results
are pushed to `entrance`.

### `wecom`

References, not secrets: `*_ref` values are keyring service/account names. Leave
`allowed_userids` empty to accept nobody, or list the user ids allowed to talk to
the agent. The callback endpoint verifies the WeCom signature.

### `skill_market`

See [Skills → Marketplace](skills.md#marketplace). Source types: `builtin`,
`git`, `local`.

### `session`

Ephemeral workspaces idle longer than `idle_timeout_min` are marked inactive;
records older than `retention_days` are cleaned up. Project workspaces are never
removed automatically.

## `permissions.yaml`

```yaml
version: 1
default_policy: confirm          # allow | confirm | deny

categories:
  script:      {policy: allow}
  readonly:    {policy: allow}
  write:       {policy: confirm}
  destructive: {policy: confirm, always: true}
  network:     {policy: confirm}

rules:
  - match: {type: command, pattern: "git status|git log|git diff"}
    policy: allow
  - match: {type: path, pattern: "~/Downloads/**"}
    policy: allow
    action: move_organize
  - match: {type: script, id: "cleanup_downloads"}
    policy: allow
    # expires: "2026-12-31"
  - match: {type: shortcut, id: "disk-*"}          # shortcut id, globbable
    policy: allow
  - match: {type: mcp, server: "jira", tool: "search_*"}   # connector tool
    policy: allow

contexts:
  entrances:
    cli:   {trust: full}
    web:   {trust: full}
    wecom: {trust: partial}
  schedules:
    - {range: "23:00-07:00", override: {default_policy: confirm}}
```

### Evaluation order

```
classify ─► rules (first match wins) ─► categories ─► default_policy
         ─► time window override ─► always:true guard ─► decision
```

1. **Classify** the call: `readonly`, `write`, `destructive`, `network` or
   `script` (a registered script/workflow entry point).
2. **Rules**, in file order. `match.type` is one of:

   | type | matches on | form |
   |------|-----------|------|
   | `command` | command text | regex |
   | `path` | file path | glob |
   | `script` | workflow id | exact |
   | `shortcut` | shortcut id | glob |
   | `mcp` | connector tool | `server` + `tool`, both globbable, omitted side = all |

   `policy` is `allow`/`confirm`/`deny`. Optional `action` labels the grant for
   auditing; `expires` expires it.
3. **Categories** apply when no rule matches.
4. **`default_policy`** applies if the category is absent.
5. **Context overrides**: a schedule time window can force `confirm` at night
   (default: `23:00–07:00`). An entrance with `trust: full` (cli, web by
   default) downgrades a **category-level** `confirm` for `write` calls to
   `allow` — explicit `confirm` rules, `network` (MCP) calls, the night window
   and the destructive `always` guard are never downgraded.
   The night window does not apply to workflow `script` / `shortcut` nodes whose
   effective risk is read-only (declared `readonly` **and** verified read-only by
   content), so a scheduled flow keeps running unattended at night for its
   read-only steps; write and destructive steps still require a confirmation.
6. **`always: true`** on a category (destructive) means no rule, time window or
   context can downgrade it to `allow`. It can still be denied.

#### How a command is classified

A command is never judged by its first word alone. It is split on shell
operators (`;`, `|`, `&&`, `||`, newlines, command substitution, sub-shells) and
every segment is classified with the platform dialect (zsh on macOS,
PowerShell on Windows); the highest risk wins:

- `ls && sudo rm -rf /tmp/x` → `destructive`, not `readonly`.
- `echo ok > ~/.ssh/authorized_keys` → `write` (an output redirect is a write).
- `bash -c "… sudo tee …"`, `xargs …`, `powershell -Command "…"`, `cmd /c …`
  and AppleScript's `do shell script "…"` are unwrapped and the inner command
  is classified.
- A command that cannot be split reliably (unbalanced quotes) is treated as
  *unrecognized* = `write`, never as read-only.
- Unrecognized commands are `write`. Interpreters (`python -c …`, `node -e …`,
  `osascript`) therefore count as `write` — which `trust: full` entrances
  auto-allow. Remove `trust: full` if you want a confirmation for those.

An `allow` rule only covers a **single-segment** command as written. For a
compound command every segment must be read-only or itself covered by an `allow`
rule, so `^ls` cannot let `ls; python evil.py` through.

`deny` is final: neither the night window nor `destructive.always` can turn a
`deny` rule into a confirmable `confirm`.

The file is validated by constructing a fresh permission engine before it is
written; a malformed YAML, an unknown `policy`, a broken `command` regex or an
invalid category policy is rejected and the old file is kept. At start-up an
invalid rule is dropped with a warning instead of failing every tool call.

### Approval decisions and `permissions.auto.yaml`

A confirmation can be answered five ways — in chat (buttons, or the words
「本次允许」/「始终允许」), in the run drawer, or via `POST /api/confirm`:

| decision | effect |
|----------|--------|
| `approve` | run this call once |
| `approve_session` | also allow calls with the same fingerprint (command head / shortcut id / MCP server+tool) for the rest of this session |
| `approve_run` | also allow every remaining call of the current agent run |
| `approve_always` | also append an `allow` rule to `permissions.auto.yaml` (persistent). For commands the rule is anchored to the command's first token; for sub-command tools (`git`, `brew`, `pip`, `docker`, …) it is narrowed to tool + sub-command (`^git\s+status\b`), so it does not cover `git push` or `git clean`. `destructive` commands cannot be learned at all. |
| `reject` | cancel |

Session/run grants live in memory and die with the gateway; `approve_run` is
revoked as soon as that agent run ends; `approve_always` writes to
`permissions.auto.yaml` next to `permissions.yaml` — your hand-written file
(and its comments) is never rewritten. Rules in the main file come first, so a
`deny` there overrides anything learned. Delete lines from the auto file to
revoke learned grants. None of these bypass a destructive `always: true`, and
none of them can be applied to an action that was already decided or has expired.

### Writing rules that stay safe

- Prefer **specific**, **anchored** commands (`^git status`) over `git .*`.
- `path` rules only apply to tool calls that carry a `path` field — the
  built-in shell tools do not, so they do not scope `run_command`. There is no
  path-scoped allowance for shell commands; keep destructive at `confirm`.
- Put exceptions **above** broad rules — first match wins.
- Leave destructive at `confirm` with `always: true`. If a flow needs
  unattended destructive work, gate it with a `human` node in a workflow instead
  of weakening the policy.
- `expires` is your friend for temporary grants.
- **Connector tools reach outside your machine.** They are classified as
  `network`, which ships as `confirm` — that is the intended default. Open up
  one tool at a time with a `type: mcp` rule, and prefer `deny` on anything
  destructive (`delete_*`, `drop_*`) so a careless approval can't do damage.

## Environment variables

| Variable | Effect |
|----------|--------|
| `JARVIS_HOME` | data directory (default `~/.my-jarvis`) |
| `JARVIS_PORT` | port used by the CLI to reach the gateway |
| `OPENAI_API_KEY` | API key (fallback after `api_key_env`) |
| `OPENAI_BASE_URL` | endpoint (fallback after `models.base_url`) |
| `<api_key_env>` | any variable named by config (e.g. `DEEPSEEK_KEY`) |
| `OPENAI_AGENTS_DISABLE_TRACING` | set to `1` by the gateway at import |

## Theme

Four themes — **night** (default), **paper**, **amber**, **forest** — are chosen
in **Config → UI**. The choice is stored in the browser; there is no toggle in
the top bar.

![Paper theme](images/theme-paper.png)

## Files and permissions

| Path | Mode | Contents |
|------|------|----------|
| `~/.my-jarvis/token` | `0600` | gateway API token |
| `~/.my-jarvis/config/jarvis.yaml` | user | configuration (no secrets) |
| `~/.my-jarvis/config/permissions.yaml` | user | permission policy |
| `~/.my-jarvis/jarvis.db` | user | workspaces, audit, schedules, runs, candidates |
| `~/.my-jarvis/skills/`, `workflows/`, `shortcuts/`, `connectors/` | user | definitions |
| `~/.my-jarvis/recordings/` | user | recording drafts (cleared after 6h) |
| `~/.my-jarvis/logs/` | user | rotating logs |

The token authenticates every HTTP request (`X-Jarvis-Token`) and the WebSocket
handshake (`?token=`). Rotate it by deleting the file and restarting.

**Secrets never land in these files.** Model keys come from the environment or
the keychain; connector credentials live in the keychain under
`connector/<id>/<NAME>` (service `my-jarvis`) and are write-only through the API.
Shortcut scripts, on the other hand, *are* plain text on disk — keep passwords
out of them and pass them as parameters or let a connector supply them.

## CLI helpers

```bash
jarvis status                 # gateway health, token, model route
jarvis token                  # print the API token
jarvis config                 # print the effective config (routes, key status, heartbeat)
jarvis install | uninstall    # launchd service (macOS)

jarvis shortcuts list [--category 系统]
jarvis shortcuts run <id> [--params '{"k":"v"}'] [--dry]
jarvis shortcuts record browser [--url URL] | record ui
jarvis connectors list        # online state + discovered tools
jarvis connectors test <id>   # connect once and list tools
```

## Reloading

| Change | Action |
|--------|--------|
| skills, workflows, shortcuts, schedules, permissions | saved through the console — effective immediately |
| connectors, connector credentials | saved through the console — **reconnects all connectors** (stdio children restart) |
| `models`, `confirm` | saved then `POST /api/reload` (console does this for you) |
| `server.port`, `heartbeat` | restart the gateway (`jarvis restart` / stop-start the service) |
