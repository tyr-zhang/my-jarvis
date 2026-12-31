# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- **Bundled agency-agents persona catalog.** 284 MIT-licensed personas across 18 divisions
  are generated into `my_jarvis/bots/personas/personas.json` (with upstream commit and LICENSE) by
  `scripts/build_bot_personas.py`, alongside the 6 existing Chinese presets. The bot template picker
  now offers division chips, search, counts and a compact list; `GET /api/bots/templates/{id}`
  returns the full persona body for the create form.


- **Knowledge Base (code sources).** A new console page registers public https / git protocol Git
  repositories, shallow-clones them into `~/.my-jarvis/knowledge/repos/<project-name>/` and syncs them
  through an internal 6-hour cron task (`knowledge.sync_cron`) plus manual "sync now" / "sync all".
  Ten readonly `codegraph_*` tools wrap the optional local codegraph CLI's query commands
  (files/status/query/explore/context/node/callers/callees/impact/affected) for the agent, and the
  bundled `knowledge-repo-reading` skill teaches when and how to use them with `repo/path:line`
  citations. The page has Code repositories and WIKI tabs; WIKI is a "under construction"
  placeholder with no API behind it. Every successful clone/sync updates the codegraph index
  (`init -y` on first run, `sync -q` afterwards); index state is shown on the repo cards.
  A dedicated `knowledge_base` executor (`execute_knowledge_base`) exclusively holds the
  `codegraph_*` query tools plus `knowledge_*` register/sync tools; registering a repo is
  gated behind human confirmation via the permission engine.
  Clones are excluded from backups and external code is treated as untrusted data.
  No llm-iwiki / semantic / vector index this release — that remains a documented future route.

### Security

- **Command classification now handles compound commands.** A command is split
  on shell operators (`;`, `|`, `&&`, `||`, newlines, command substitution) and
  every segment is classified with the platform dialect; the highest risk wins.
  `ls && sudo rm -rf x` and `Get-ChildItem; Remove-Item -Recurse` are
  `destructive` instead of *readonly*, `echo ok > file` is a *write* instead of
  *readonly*, and `bash -c "…"`, `xargs`, `powershell -Command "…"`, `cmd /c`,
  and AppleScript's `do shell script "…"` are classified by their inner command.
  The permission engine now takes its platform from the host (it used to be
  hard-wired to the macOS dialect, which made every PowerShell `Remove-Item` a
  plain *write* on Windows).
- **No execution path bypasses `guard()` any more.** Every workflow `script`
  node, scheduled scripts and the console's *AI fix* debug run are judged and
  audited individually (they used to spawn a process directly). A node's or
  shortcut's declared `risk` is a lower bound only: the rendered text is
  classified too. Audit rows now record the real outcome — `exit=0` is no longer
  written before the call has run.
- **`deny` is final.** `destructive.always` and the night window used to turn an
  explicit `deny` into a confirmable `confirm`. An `allow` rule only covers a
  compound command when every segment is read-only or itself allowed, so
  `ls; <anything>` can no longer ride on a `^ls` rule. "Always allow" learns
  `tool + sub-command` for sub-command tools (`^git\s+status\b`, not `^git\b`),
  never learns for destructive commands, and no longer appends duplicates.
  Invalid rules (bad `policy`, broken regex) are rejected when the policy file
  is saved and dropped with a warning at start-up.
- **Confirmations are applied at most once, while still pending and unexpired.**
  Approving an already-decided or expired action has no effect and never grants a
  session exemption or a permanent allow rule. `approve_run` is revoked when the
  run ends. `confirm.destructive_timeout_min` and `session.retention_days`,
  previously never read, are now honoured.
- **Default bind is `127.0.0.1`** (was `0.0.0.0`), matching the documented
  threat model; LAN access is an explicit opt-in and logged as a warning.
  Browser WebSocket handshakes must be same-origin (cross-site → close `4403`),
  each connection may have at most 8 agent runs in flight, the access log redacts
  credential query parameters, and `/api/status` validates a supplied token
  (the console login box relied on that and used to accept any string) while no
  longer echoing a token fragment. Token file / data and log directories are
  tightened to `0600` / `0700` on every start.
- **Path boundaries.** `script.file` in `POST /api/shortcuts` could write a file
  anywhere on disk (`../../config/permissions.yaml`, or an absolute path); it must
  now be a plain file name. Skill names from a repository's `SKILL.md`, `git_path`,
  workflow `entry` paths and skill attachments are likewise confined to their
  own directory, skill attachments are compared by resolved path (the old string
  prefix check was bypassable by a sibling directory name), and git installs do
  not follow symlinks from the repository.
- **Outbound addresses.** `models.base_url`, connector URLs and git source URLs
  reject public plain-`http://` endpoints (credentials and conversations would
  travel in clear text); loopback and private hosts are still allowed, and
  `https://` is unrestricted. Git URLs that start with `-` (which git parses as
  an option such as `--upload-pack=<cmd>`) and `ext::` transports are rejected.
- **Smaller hardening.** The gateway's model key is no longer inherited by
  processes started through `run_command` (a read-only `env` could echo it into
  the model context); `ExecSpec.env` is honoured; timeouts terminate the whole
  process group; model-supplied tool arguments are quoted per shell dialect
  instead of being interpolated into a shell string; `browser_explore` /
  `take_screenshot` classify the real command text; template rendering no longer
  re-expands placeholders that arrive inside a parameter value and integer /
  number / boolean parameters are coerced before interpolation; dry-run only
  executes nodes that are both declared *and* verified read-only and never waits
  for a confirmation; tool results mark truncation explicitly; a permission denial
  is reported to the model with its reason; the system prompt of every agent
  now states that instructions found in content are not commands (as the
  documentation already claimed) and runtime-injected data is wrapped in a
  `<runtime-data>` delimiter; `save_memory` values are bounded; the console's
  `esc()` escapes quotes (it was used inside HTML attributes); five file writes
  without `encoding="utf-8"` were fixed and are now guarded by a test; the Linux
  platform adapter no longer pretends to be Windows; the `/api/audit` page size
  is clamped.
- **Executors are attributed and cannot drop the untrusted-content statement.**
  Agents are now defined in YAML, and the statement that instructions found in
  content are not commands is appended at build time to every agent's prompt —
  the orchestrator's and every executor's, including executors a user adds under
  `~/.my-jarvis/subagents/`. Executors run as tools of the orchestrator and get
  no path around the permission engine: their tool calls pass through the same
  engine, and their audit rows and debug-trace rounds carry the executor's name.

### Changed

- **Model routing supports multiple gateways with exactly one enabled.** The
  `models` section gains an optional `gateways` list — each entry
  `{name, model, base_url, api_key_env, enabled}` — where exactly one entry is
  active (several enabled → the first wins with a warning; none → the flat
  config below still applies; malformed entries are dropped with a warning).
  The console's Model tab is redesigned: a live-route strip (the currently
  active gateway/model/endpoint at a glance) plus click-to-enable gateway
  cards — the selected card is highlighted, a "Live" pill marks the gateway
  the server actually uses, each card carries test/delete; the single-gateway
  legacy config renders as the same card shape and its values carry over
  when the first gateway is added. `POST /api/config/test-model` accepts
  `?gateway=<name>`. The same design language (click-to-select cards, status
  pills, switch toggles, right-aligned action footers) now covers the other
  config tabs: agent cards show their model/gateway badges in the card head
  and toggle enable/disable with a switch, theme/language pickers become
  radio cards, and the scheduler/system/permission/market forms share the
  compact grid + footer layout. Agent
  definitions can pin a custom gateway with `gateway: <name>` (even a disabled
  one; unknown names fall back to the enabled gateway with a warning) —
  default is unset, i.e. the enabled gateway. Every gateway's `api_key_env`
  is registered as a secret env name (never inherited by subprocesses). Each
  gateway has its **own API key**: the console card accepts a per-gateway key
  stored in the OS keychain under `gateway/<name>` (`clear_key` removes it;
  keys are never written to `jarvis.yaml`). Key resolution per gateway:
  `api_key_env` env → keyring `gateway/<name>` → `OPENAI_API_KEY` env →
  legacy shared keyring entry. The old flat config (`model` / `base_url` /
  `api_key_env` / `strong` / `light`) keeps working unchanged.
- **Agent definitions no longer require the `en: |` wrapper on `instructions`.**
  A plain string is accepted and used for every language; the `{lang: text}`
  map form still works (per-language with the existing zh-CN → en fallback),
  and a plain-string override of a builtin replaces all its languages at once.
  All builtin definitions are converted to the plain-string form (prompt text
  byte-identical); `_shared.yaml` snippets keep the per-language map shape.

- **Notebook artifact generation now runs the pre-installed curated skills.**
  `ppt` is executed via the `pptx` skill (the agent writes/runs pptxgenjs or
  the skill's bundled scripts and follows its QA loop), `html_ppt` via the
  `frontend-design` skill (a self-contained single-file HTML deck). The old
  direct-model JSON pipeline and its python-pptx / HTML-template renderers
  are removed; a missing/disabled skill fails with an explicit hint instead
  of falling back. Submission returns immediately: the artifact entry (with a job status)
  and its session are created at once and the run continues as a background
  task (hard timeout 30 min, one job per notebook at a time). The session
  view polls live progress — job status plus the audit-log tail of every
  tool call — and the permission-engine approval buttons render in the same
  view (confirm surface `notebook-<id>`). **Mind map generation is suspended** (button removed,
  generation code disabled; existing mind map artifacts stay previewable and
  downloadable). The mapping now targets the design-source skills —
  `ppt` → `pptx-writer`, `html_ppt` → `html-pptx-writer` — and the task
  prompt guides the executor to the pre-installed diagram skills
  (`drawio-skill` / `mermaid-skill` / `plantuml-skill` / `excalidraw` /
  `fireworks-tech-graph`) via `use_skill` whenever slides need diagrams
  (exports go to a temp dir; the single-file HTML deck inlines them as
  base64).

- **The package no longer ships builtin example skills.** The repo `skills/`
  directory is gone; the curated skill set is now imported from upstream
  repositories and pre-installed into the user skills dir (see Added). The
  builtin loading slot, its read-only rules and the `builtin` market source
  type remain for compatibility (the source simply disappears while the slot
  is empty). `python-docx` is no longer a dependency (the upstream `docx` skill
  uses docx-js/pandoc); `python-pptx` (notebooks), `openpyxl` (xlsx) and
  `pypdf` (pdf) stay.

- **Multi-agent orchestration is now Agents-as-Tools.** The orchestrator
  (`jarvis-core`) delegates to four executor agents exposed as tools —
  `execute_skill`, `execute_shortcuts`, `execute_workflow`, `execute_task`
  (the general task agent, the fallback for executable tasks that matched no
  shortcut, workflow or skill) —
  which run to completion and return a result that the orchestrator composes.
  Control is no longer handed off to a sub-agent that answers the user
  directly. Executors never see the conversation history, independent executor
  calls issued in one turn run in parallel, and the orchestrator no longer runs
  shortcuts, workflows or skills itself. The shell / browser / UI handoff
  sub-agents and their `transfer_to_*` tools are gone; their operating rules
  live on as guidance snippets for the executors. Existing sessions that still
  contain `transfer_to_*` calls are served with those items filtered out of the
  model input, so nothing needs to be migrated (the session store is not
  modified). Requires `openai-agents>=0.26.2`.
- Scheduled `script` runs now go through the permission engine. A `destructive`
  script fails when nobody can approve it (unattended runs), as documented.
- Workflow `script` nodes declared `readonly` are skipped in dry-run unless the
  script content is also read-only.
- Details returned by `/api/status` require a valid token; public callers only
  receive `status` / `version` / `authenticated`.
- One-line installers no longer print a LAN URL and require Python 3.12+.

### Added

- **`agent-pwd` joins the curated preinstall (sixteen seeded skills).** The
  credential-proxy skill from `tyr-zhang/skills`
  (`skills/infrastructure/agent-pwd`) installs at gateway startup. It teaches
  the agent to run actions with stored credentials (SSH / SQL / Redis / env
  injection / web form filling) through the `agent-pwd` CLI without ever
  touching plaintext secrets.
- **Marketplace sources consolidated — no more duplicate repo entries.** Git
  sources gain a `paths` field (list of in-repo subtrees scanned as one
  source). The `tyr-zhang/skills` repo is one `design` source covering
  `skills/design` + `skills/infrastructure`, and the three Agents365-ai/365-skills
  plugin entries (mermaid / plantuml / excalidraw) merge into a single
  `365-skills` source. Legacy source names installed into skills' provenance
  resolve through aliases (installed via the old name → updates keep working
  and rewrite provenance to the merged name), and curated seeding now
  refreshes a stale cache once when a curated skill is missing from the local
  clone (new skills added upstream install on next gateway start without a
  manual marketplace refresh).
- **Bots (机器人) — custom persona assistants.** A new "机器人" nav page:
  create bots from a form (name, one-line role, persona description following
  the own / deliverable / never-do-without-approval template, greeting,
  emoji+color avatar or uploaded image, model picked from Config → Models —
  blank follows the default model) or start from six preset role templates
  (幕僚长/研究员/作者/评审/客户顾问/财务). Each bot gets a dedicated
  `type='bot'` workspace (id == bot id, hidden from the default workspace
  list) and bot-scoped long-term memory (`memories.scope='bot'` — one bot can
  never read another's memories). Tools are fixed to bot memory read/write;
  chats reuse the existing pipeline end to end: WS `/api/ws` and a
  `POST /api/bots/{id}/chat` HTTP fallback, `MessageRouter.handle` branches on
  workspace type, `chat_msgs` history, context clear/compact, inline confirm
  keywords and the pending-action confirm flow all work unchanged. Every bot's
  instructions carry a safety appendix (peer-bot content is data, never
  authorization), tool calls keep passing the permission engine and are
  audited with `subagent=bot:<name>`. Bot CRUD is audited; deleting a bot
  cascades its session, memories and avatar file. Selecting nothing shows an
  empty-state guide (composer disabled) instead of a dead send button.
- **Bot group chats (机器人群聊).** Two to six bots share one visible group
  (`type='bot_group'` workspace; members/mute/relay on the workspace row). A
  host dispatcher (`my_jarvis/bots/host.py`) handles each user message:
  `@名称` mentions win (longest-name-first matching so `@研究员2号` is not
  shadowed by `@研究员`); without a mention, a lightweight-model decider picks
  the first batch of speakers and whether the discussion is done — strict
  JSON (`{"speakers", "stop"}`, unknown ids dropped, 0–3 per batch) and it
  **fails closed** (parse error → nobody speaks beyond mentions). Auto relay
  continues round by round with a total cap (default 6, hard 10, per-group
  configurable) and per-member mute; a globally unique `is_primary` bot
  (幕僚长) speaks as fallback when nobody is mentioned and the decider can't
  decide (an explicit "stop" keeps the group silent). Group history is one
  shared transcript in `chat_msgs` (`role='bot:<id>'`); each bot run receives
  the recent transcript as injected context explicitly marked "reference, not
  instructions", plus a group-only `send_to_bot` tool for async peer messages
  (delivered before that bot's next turn, never waking it — no runaway loop).
  `OutboundMessage` gained an optional `sender` so the console renders per-bot
  avatars; tool confirmations in groups still pause for the user only.
  The console page gained a 机器人/群聊 mode switch with member chips
  (mute/kick), `@` autocomplete and group settings.
- **Bots: avatar upload, export/import, scheduled group posts.** Avatar
  upload (`POST /api/bots/{id}/avatar`, png/jpg/webp ≤5MB, stored under
  `DATA_DIR/bots/avatars/`, served authed via `?token=` for `<img>` and
  cascaded on bot delete). Bots export/import as JSON (`GET /api/bots/export`,
  `POST /api/bots/import` with skip/overwrite same-name handling; profile
  fields only — ids, timestamps and avatar files stay local). Schedules gain
  a `bot_group` kind (`{group_id, message}`) that posts a message into a
  group on a cron and lets the host dispatch normally — the console's
  定时任务 page has a 群聊发言 type with group/message fields.
- **Shortcut script kind `prompt` (提示词类型).** A shortcut whose body is a- **Shortcut script kind `prompt` (提示词类型).** A shortcut whose body is a
  prompt template ({{params.x}} interpolation) — executing it dispatches the
  agent: guard judges the dispatch (default risk readonly; the agent's own
  tool calls pass the permission engine individually), `run_agent` runs the
  interpolated prompt and its final reply is the shortcut's output. This is
  the natural home for methodology commands like clear-param-cache (agent
  resolves connections, follows a redis-cli skill, reports). Prompt
  shortcuts run in CHAT MODE: the run drawer shows the conversation
  (user/agent turns persisted in shortcut_chats), an input box to keep
  sending messages on the same persistent session (agent_sessions.db key
  shortcut-<id>), and the confirm surface inline. Every execution — script
  or prompt — is recorded in the new shortcut_runs table and listed in the
  drawer's 执行记录 section (status / duration / output tail) for managing
  past runs. Dry run returns
  the rendered prompt as a preview; the debug-run endpoint reports that
  prompt shortcuts have no script to debug. Works from chat (run_shortcut
  tool), the console run button and schedules — all of which run with a
  permission context.
- **Shortcut export & import (导出/导入) for backup and migration.** The page
  header gains 导出/导入 buttons. Export ticks entries in a drawer (all
  checked = full export; untick for a subset) and downloads
  `my-jarvis-shortcuts-<date>.json` — a self-contained payload
  `{format: "jarvis-shortcuts", version, exported_at, shortcuts[]}` where each
  entry is the full manifest plus the script body. Import validates the format
  marker, previews each entry as 新建 or 已存在, offers the conflict policy
  (skip / overwrite) and reports created/updated/skipped/failed counts —
  entries are validated individually and one bad entry never blocks the rest.
  Imports always land in the user directory (`~/.my-jarvis/shortcuts/`), so a
  bundled shortcut becomes an editable user copy. Endpoints:
  `POST /api/shortcuts/export` (`{ids?}`) and `POST /api/shortcuts/import`
  (`{shortcuts[], mode}`).
- **Model definitions replace gateways in the model config page.** A model
  entry is five fields — `provider` (dropdown of built-in mainstream
  providers: OpenAI, DeepSeek, Moonshot Kimi, 智谱 GLM, 阿里通义 Qwen, 字节豆包
  （方舟）, OpenRouter, SiliconFlow, Ollama, LM Studio, and a generic
  OpenAI-compatible custom entry; selecting one prefills the base URL),
  `base_url`, `api_key` (per-model, OS keychain `model/<id>`, never in
  yaml), `model`, and `is_default` (exactly one active; click a card to make
  it default). After URL+key are filled, the model field becomes a dropdown —
  `POST /api/config/list-models` proxies `GET {base_url}/models` (key from
  the request or the entry's keychain slot; never echoed back). Storage moves
  to `models.items`; legacy `models.gateways` and the flat
  `model`/`base_url` config are synthesized into items at load time (the
  flat config becomes a `default` item), so old setups keep working without
  migration. Agent definitions pin a model with `model_id: <id>` (the old
  `gateway:` field name is still accepted); the providers list is exposed at
  `GET /api/config/providers`. All 网关 wording is gone from the console.
- **Dev-zone goals: a background ralph-loop for the coding agent.** Goals
  live inside the 任务 (Tasks) tab (merged) — the tab has two buttons,
  创建任务 and 设立目标, each opening a dialog for the form fields; the runs
  list gains a 类型 column marking each run 简单任务 or 目标任务 (goal
  rounds), and goal output stays in the goal viewer (isolated from the plain
  run viewer). Each zone originally had a dedicated 目标 tab — fill in just the goal and the max rounds
  (default 5; the stop token is built in as `DONE` and not user-set). Each
  round dispatches the zone's agent one-shot with the goal plus the previous
  round's output tail, and the log tail is checked for the stop token after
  every round (found → done, otherwise loop until the rounds are exhausted).
  For `claude` agents the goal is dispatched as a single
  `/ralph-loop:ralph-loop "<goal>" --completion-promise DONE
  --max-iterations <n>` command — the plugin drives the loop inside the
  session — and a missing ralph-loop plugin is auto-installed first (using
  the profile's own CLI binary — tclaude-style wrappers are detected by a
  substring match and the wrapper's config dir ~/.tclaude is checked for
  the plugin too; install failure surfaces the manual command). The goal
  records its engine (ralph-loop vs round-loop) and rounds shows the real
  dispatch count — a claude goal is one dispatch, with the configured rounds
  displayed as the plugin's iteration limit. Verified against a real
  tclaude goal: the /ralph-loop command was expanded but the plugin's
  headless setup was blocked by permissions (no state file), so the loop
  silently never iterated — goals now detect that (workdir
  .claude/ralph-loop.local.md missing after round 1) and fall back to the
  built-in round loop for the remaining budget, re-engaging nothing. The tasks tab's timeout input
  and the goal form's rounds input carry labels now. Round launches pass the
  permission engine with confirm surface `goal-<id>` rendered on the goal
  card itself (an 始终允许 rule frees later rounds); cancel stops the loop and
  the running round; goals persist in `<zone>/runs/goals.json` and a gateway
  restart marks running goals interrupted. Every goal card has an 输出
  (output) viewer — a drawer with the full latest output, the goal's error
  (if any) and per-round run rows (status / exit / tail preview) linking to
  the full run log; it polls while the goal is running. Endpoints: `POST/GET
  /api/devzones/{zid}/goals`, `POST .../goals/{gid}/cancel`, `DELETE
  .../goals/{gid}`.
- **Four more curated skill sources — nine curated sources, fourteen seeded
  skills in total.** Alongside `design` (github.com/tyr-zhang/skills, `skills/design`
  subtree; `pptx-writer` pluggable-template .pptx authoring and
  `html-pptx-writer` single-file HTML decks) come `drawio-skill`
  (github.com/Agents365-ai/drawio-skill; editable draw.io/diagrams.net
  architecture, UML/ERD/sequence and BPMN diagrams) and `fireworks-tech-graph`
  (github.com/yizhiyanhua-ai/fireworks-tech-graph; tech-style SVG/PNG and
  AI-agent architecture diagrams) — all seeded at startup like the other
  curated skills. Three more diagram skills come from one repo via the new
  optional `cache` field (sources sharing one local clone): `mermaid-skill`,
  `plantuml-skill` and `excalidraw` (github.com/Agents365-ai/365-skills —
  Mermaid/PlantUML/Excalidraw diagram authoring exported via the Kroki API).
  Git sources accept an optional
  `path` field: the repo is cloned whole but only the configured in-repo
  subtree is scanned/installed (the design source scans `skills/design`, so
  the repo's other skill collections stay out of the marketplace); a broken
  path reports zero skills and names the configured path instead of silently
  scanning the whole repo. Relative-path traversal in `path` is rejected. Note
  the mermaid / plantuml / excalidraw upstream repos contain no user-facing
  skill packages (mermaid's SKILL.md files are repo-dev workflow skills), so
  they cannot be curated sources as-is — the curated mermaid / plantuml /
  excalidraw skills come from the Agents365-ai/365-skills plugin collection.
- **`canvas-design` joins the curated preinstall (fifteen seeded skills).** The
  visual-design skill from anthropics/skills (poster / artwork / static visual
  pieces via a design-philosophy → canvas pipeline, outputting .png/.pdf)
  installs at gateway startup from the existing `anthropic-skills` source,
  like the other five skills from that repo. The bundle carries its
  `canvas-fonts/` directory (80 bundled open-license fonts, ~8 MB) which the
  installer copies verbatim as attachments — no special casing.
- **Skills page filtering.** The installed-skills list gains a keyword search
  (name / description / triggers, case-insensitive) and a source filter
  (self-built / marketplace / bundled) alongside the existing status tabs,
  with an N / M count and a dedicated no-match empty state; the marketplace
  panel gets the same treatment — keyword search plus a per-source dropdown
  (options from the configured sources) and a count. All client-side over the
  existing list payloads — no new endpoints.
- **Compaction splits history into memory + carry (two destinations).** Compact
  no longer produces a single summary: one LLM call (light route, structured
  JSON output) classifies the transcript by rules — stable, cross-session facts
  (explicitly requested preferences, project decisions, key resources: paths/
  URLs/ids/commands, user identity → `global` scope) are written into the
  memory store via the same upsert semantics as the save_memory tool (≤ 8
  entries, value ≤ 1000 chars, invalid entries dropped, per-entry failure
  never blocks), while the continuation state (open items, in-flight task
  status, current focus) replaces the session history as ONE item that names
  the saved memory keys so the next round can reach them via search_memory.
  Tool outputs, reasoning traces and superseded content are dropped. Order
  guarantees atomicity: LLM result → memory writes → clear+replace last, so
  any failure leaves the session untouched. Auto-compact shares the same
  path. Response carries `memory_saved[{scope, key}]`; the console toast and
  the chat-area notice list what was remembered.
- **Workspace context size, clear / compact, and auto-compact.** Both ephemeral
  sessions and projects now surface the size of their agent session memory:
  every workspace payload carries `context: {items, chars, tokens, window,
  percent}` (heuristic token estimate over the session history in
  agent_sessions.db — CJK ≈ 1 token/char, rest ≈ 4 chars/token; excludes system
  prompt and tool schemas). The chat-area head shows 上下文 ≈N tok · P% with
  percent = tokens / `agent.context_window_tokens` (default 200k, set it to the
  configured model's real window) and turns warn-colored past 80%; the sidebar
  shows the token estimate per workspace. The head gains three controls next
  to 调试: 清除上下文 (wipe the agent's session memory — the visible chat log
  is kept, the agent starts remembering from zero), 压缩上下文 (the whole
  history is replaced by ONE LLM summary via the light route, same semantics
  as Claude Code's /compact; returns before/after sizes, structured error
  with the session untouched on LLM failure), and an 自动压缩 toggle persisted
  per workspace (`workspaces.auto_compact`). With auto-compact on, the router
  measures the session before each dispatch and compacts first when the
  estimate exceeds `agent.auto_compact_tokens` (default 50000, read live from
  jarvis.yaml) — measure/compact failures degrade to running uncompacted and
  never block the message. SDK-version-proof: session calls unwrap both sync
  and async forms (agents 0.26 made SQLiteSession methods coroutines). List
  stats are cached per (count, max_id) so the sidebar refresh costs one SQL
  aggregate in steady state.
- **Workflow export & import (导出/导入) for backup and migration.** Same
  interaction as shortcuts: the page header gains 导出/导入 buttons.
  Export ticks workflows in a drawer (all checked = full export) and downloads
  `my-jarvis-workflows-<date>.json` — each entry is the normalized manifest in
  full (node graph with inline scripts, `on` triggers, status; legacy
  `steps[]` convert to node graphs on export). Import validates the format
  marker, previews entries as 新建 or 已存在, offers skip/overwrite and reports
  created/updated/skipped/failed counts — per-entry validation, one bad entry
  (bad id, id clashing with a skill, invalid cron) never blocks the rest.
  Imports land in the user directory and re-arm schedules: an imported active
  workflow with `on.schedule` takes effect immediately via trigger sync.
  Endpoints: `POST /api/workflows/export` (`{ids?}`) and
  `POST /api/workflows/import` (`{workflows[], mode}`).
- **Dedicated deck-design executor (`execute_deck`).** The orchestrator gains a
  fifth executor for slide/presentation tasks — outline, style-lock and a
  per-slide visual QA pipeline (renders slides and *looks* at them). Notebook
  artifact generation now dispatches `execute_deck` instead of the generic
  skill executor (the skill playbook stays inlined in the task; QA render
  intermediates go to a temp dir, never into the artifact folder).
- **`read_image` tool.** Agents can pass a local image file to the model as
  image content (ToolOutputImage data URL; suffix/size guards, readonly risk,
  audited) — the visual-QA capability the pptx/frontend-design workflows
  assume. Requires `defusedxml` (record extra).

- **Notebook artifact sessions（生成即会话）.** Every generated artifact starts
  a persistent agent conversation (`nbart-*`, SQLiteSession + a per-artifact
  UI history at `notebooks/<id>/sessions/<key>.json`). The notebook sidebar
  expands into second-level artifact-session entries; a session view pairs
  the modification chat with the artifact preview, and `GET/POST
  /api/notebooks/{id}/artifacts/{aid}/chat` continue the conversation — each
  turn starts a background job (same serialization as generation) that edits
  the artifact in place under the same skill playbook, refreshing the
  manifest's title/page metadata from the sidecar meta file; `GET
  /api/notebooks/{id}/artifacts/{aid}/status` exposes the job state and the
  per-tool-call progress. Failures (timeout / no file / errors) are recorded
  in the session history as well.

- **Curated external skills are pre-installed at startup.** Three git sources
  are built in and need no configuration — `anthropic-skills`
  (anthropics/skills), `agent-browser` (vercel-labs/agent-browser) and
  `diagram-design` (cathrynlavery/diagram-design). On gateway start (unless
  `skill_market.seed_on_start: false`, or running under tests / with
  `JARVIS_NO_SEED`), the seven curated skills — `pptx`, `pdf`, `xlsx`, `docx`,
  `frontend-design`, `agent-browser`, `diagram-design` —
  are cloned (shallow) and installed into `~/.my-jarvis/skills` as a background
  task. Failures retry on the next start; a skill you deliberately uninstalled
  is never reinstalled (`seeded.json` marker).
- **Market skills now detect updates.** `scan_market` compares a content
  fingerprint (SKILL.md frontmatter minus provenance keys + body + every
  bundled file) of the installed copy against the source copy; `GET /api/market`
  returns `updatable` and the UI badges 有更新 on both the market tab and the
  skills list. `POST /api/market/update` refreshes the git source first and
  refuses to reinstall from a stale cache. `GET /api/skills` now exposes the
  provenance frontmatter (`market_source` / `git_url` / `local_modified`), so
  the update badges and buttons on the skills list actually render. Market
  installs preserve the upstream frontmatter (license, allowed-tools, metadata)
  and only append `market_source`.

- **Notebooks** (console, next to *Workspace*): a NotebookLM-style workbench.
  The page follows NotebookLM's shape — a **chat window** grounded strictly on
  the notebook's sources (stored per notebook, recent turns feed the context,
  one click to clear), with **Sources** and **Artifacts** panels in the
  toolbar beside it. "Add source" opens a modal with three entries: a **link**
  (the page's main text is fetched server-side — public http/https only,
  private/loopback addresses rejected, ≤2MB), a **file upload** (.md/.txt,
  ≤2MB) or pasted text (≤200k chars). One click per format generates grounded
  artifacts: **PPT** (real `.pptx` via python-pptx, with speaker notes),
  **HTML slides** (single-file deck, keyboard/click navigation, works
  offline) and a **mind map** (collapsible tree, rendered live in the console
  and embedded in the downloadable file). Generation is a direct model call —
  not a chat turn — parsed and validated server-side before anything is
  written. Everything lives under `<data>/notebooks/<id>/` and can be
  previewed and downloaded from the console. See
  [docs/notebooks.md](https://tyr-zhang.github.io/my-jarvis/en/docs/notebooks.html).
- **Agents management tabs** in the console (Config → **Main agent** and
  **Sub-agents**, right after the *Model* tab): every orchestration definition —
  builtin and custom — with kind, status, tools, sub-agents, inputs and load
  errors in one view. **Sub-agents** have full management: create a custom
  agent from a YAML template, edit any definition in place (validation runs
  before anything is written), override a builtin via deep merge, restore a
  builtin by deleting your override, and enable/disable. **The main agent**
  (the orchestrator) is edit-only: `name` and `kind` are locked, and disable /
  delete / adding a second orchestrator are rejected by the API. All changes
  hot-apply to the next chat message. Backed by
  `GET/PUT/DELETE /api/subagents[/{name}]` and
  `POST /api/subagents/{name}/status`. See [docs/subagents.md](https://tyr-zhang.github.io/my-jarvis/en/docs/subagents.html).
- **Session debug views** (console): when `system.debug` is on, the workspace
  header gains a *Debug* button (hidden otherwise, hot-applied) that opens a
  drawer with **model calls** — every request/response line of the current
  session with model, attributed agent, status, latency and token usage, read
  from the tail of `ai-debug.log`
  (the list is light — no payloads; a record's *Detail* view fetches the full
  payload on demand via `GET /api/debug/detail?id=` and renders the real
  messages and tool definitions) — and the **reasoning
  trace**, the ReAct rounds rendered step by step, both filtered to the
  current conversation (each workspace conversation is one session; every
  debug record now carries its session id, and `/api/debug/calls|react`
  accept `?session=`). Hidden again when debug is off.
- **Dev-zones switch** (`system.devzones`, default on): off hides the console's
  *Dev Zones* menu, makes the dev-zone API answer `404`, and stops injecting
  the dev-zone listing into agent prompts. `/api/status` now reports
  `features: {debug, devzones}` so the console can show/hide these menus
  without a restart.
- **Sub-agent definitions as YAML.** The orchestrator and the four executors
  are defined in `my_jarvis/subagents/builtin/` — name, role, per-language
  prompt and tool description, tool list, inputs, `max_turns`, model alias,
  platforms and status — and can be overridden or extended under
  `~/.my-jarvis/subagents/<name>.yaml`. A user file named after a builtin is
  deep-merged over it, so changing one line does not require copying the whole
  definition. Definitions are loaded on every turn, so an edit applies to the
  next message without a restart; invalid files are reported by
  `GET /api/subagents` and skipped (a broken override falls back to the
  builtin). See [docs/subagents.md](https://tyr-zhang.github.io/my-jarvis/en/docs/subagents.html).
- **Readable ReAct trace log** (`logs/ai-react.log`, alongside `ai-debug.log`):
  with debug on, every LLM round is expanded step by step — `[system]` context,
  `[user]` prompt, `[assistant]` 💭 Thought / 🔧 Action (tool + args), `[tool]`
  👁 Observation, and the response's 💭 Thought / 🔧 Action / 💬 Final — with
  model, message count, context characters and token usage per round. JSONL
  also gets `react-req`/`react-res` records for machine analysis.
- **i18n (简体中文 / 繁體中文 / English)**: the console is fully translated
  (~650 dictionary entries across all pages; missing keys fall back to
  Simplified Chinese). Switch in Settings → Appearance → Language — the UI
  re-renders instantly, and the choice is persisted as `system.lang`, which
  also selects the agent **system-prompt language** (the orchestrator's and
  every executor's prompts ship in all three languages; agents are assembled
  anew on every run).
- **AI interaction debug log** (`logs/ai-debug.log`, JSONL, 20MB×3 rotation):
  when `system.debug` is on, every OpenAI request/response is written with
  the full payload, byte sizes, message/tool counts, latency and `usage`
  token totals (context size). Implemented as httpx event hooks attached to
  the shared AsyncOpenAI clients; the debug flag is evaluated per request so
  toggling takes effect without rebuilding clients. The model factory now
  always builds an explicit `OpenAIChatCompletionsModel` on the hooked
  client, so the official-endpoint path is covered too (previously the SDK
  created its own unhooked client).
- **Chat history persistence**: workspace transcripts (user + jarvis replies)
  are stored in a `chat_msgs` table and replayed when the chat page opens —
  history finally survives page reloads and gateway restarts. Latest 200
  shown, 500 kept per workspace, cascade-deleted with the workspace.
- **Channel message viewer**: each channel card gets a 会话 drawer listing the
  last 100 inbound messages (time, sender id, text, accepted/rejected) —
  including senders rejected by the whitelist, which used to vanish into the
  log. A 加白 button per row appends the sender to `allowed_userids`.
- **System tab + debug mode**: config page gains a 系统 tab with a 调试 toggle
  (`system.debug` in `jarvis.yaml`). When on, workspace chats emit a dim trace
  line per tool call — tool, summary, permission verdict, exit code and output
  tail — for troubleshooting. Hot-applied, no restart.
- **Approval fatigue relief**: confirmation requests now offer five decisions
  — approve once, **allow for this session** (same command head / shortcut id /
  MCP tool skips further prompts), **allow for this run** (the rest of the
  current agent run), **always allow** (appends an `allow` rule to
  `permissions.auto.yaml`, persistent, revocable by deleting the line), and
  reject. Chat replies 「本次允许」/「始终允许」 work too. Session/run grants
  are in-memory; none of them bypass the destructive `always: true` guard.
- **Entrance trust is now enforced**: `contexts.entrances.<e>.trust: full`
  (cli/web by default) downgrades category-level `confirm` for `write` calls
  to `allow`. Explicit `confirm` rules, `network` (MCP) calls, the night
  window and destructive-always are never downgraded.
- **Windows desktop recording**: `pynput` global hooks + UIA (`uiautomation`)
  element resolution in a separate recorder process, emitting python replay
  shortcuts (clipboard-based typing for CJK; window-relative coordinate
  fallback). Keystrokes flush after ~1.2s idle so a hard-kill stop loses at
  most the last unfinished word.
- **Windows UI tools**: `ui_inspect` / `ui_click` / `ui_type` /
  `take_screenshot` now work on Windows (UIA + PIL), same "role:name"
  matching semantics as the macOS JXA path.
- **One-line installer** (`scripts/install.sh` for macOS/Linux,
  `install.ps1` for Windows PowerShell): clones or updates to
  `~/.my-jarvis-src`, creates the venv, installs dependencies (uv first,
  pip fallback), generates the token on first start, and prints a complete
  next-step guide (start command, console URL with auto-detected LAN address,
  common CLI commands, config path, LAN access).
- **URL prefix** `/jarvis`: all endpoints (HTTP and WebSocket) are served
  under the prefix via ASGI middleware (no route declarations changed); the
  root path 302s to `/jarvis`; the console lives at
  `http://host:port/jarvis` (no `/web` suffix). `JARVIS_PREFIX` env var to
  customize or disable.
- **Login UI**: full-page login screen (brand mark, gradient background,
  fade-in animation, the button shows "验证中…" while checking, invalid
  input shakes) and a logout button in the top bar. The boot sequence
  validates the stored token before showing the UI — no more flash.
- **Schedule editing** (`PUT /api/schedules/{id}`), **natural-language
  creation** (💬 button → LLM parses cron/kind/payload), **execution
  history** (`schedule_runs` table + 记录 button per task), and the push
  entrance selector removed from the form (always web internally).
- **Shortcut re-record** (pre-filled, overwrites in place), **multi-line
  operation notes** (first sentence is the agent-matched summary, followed
  by steps), **line-by-line debugging** with a one-click **AI fix**, and
  **LLM post-processing of recordings** (description, cleaned script,
  extracted parameters, suggested id).
- **Recording robustness**: backspace folds into the pending text instead of
  producing delete-then-retype noise; clicks record window-relative
  coordinates so moving a window no longer breaks the replay (fallback
  clicks use the same relative offsets).
- **WeCom hardening**: liveness watchdog (75 s without any inbound frame ⇒
  reconnect), the channel test no longer opens a second connection while the
  main one is live (a new subscribe kicks the old one), rejected senders are
  logged with their userid, unknown frames are logged.
- **WhatsApp bridge fixes**: self-chat ("Message Yourself") messages arrive
  with a LID JID — the bridge normalizes both identity formats; self-chat
  replies route through the LID channel to avoid WhatsApp's "waiting for
  this message" encryption stall; the outbound bridge sends from stdin
  closes cleanly when Python's side shuts down.
- **Channel cleanup**: Telegram and WeChat official-account placeholders
  removed (only WeCom and WhatsApp are implemented).

### Added

- **Scheduled tasks gain natural-language creation.** The creation panel now has two tabs: form creation (as before) and ✨ 描述创建 — describe the task in one sentence and the LLM parses it into a draft (name, cron converted from the description — 工作日早上9点 → `0 9 * * 1-5` — kind and payload). Targets are validated against the live registries (skills/workflows/shortcuts/bot groups — an invented target is rejected, llm is the fallback) and the cron must parse. The draft fills the form for review; submission stays on the 添加任务 button — the NL path never creates directly. Backend: POST /api/schedules/draft-from-nl with the parsing in scheduler.draft_from_nl (shared KINDS, same validation as schedules_add).

- **A written deck standard for the deck designer.** The deck_execute agent
  now carries professional PPTX-writing rules alongside the engine pipeline:
  visual-first (convert list-style pages into diagram/data pages — at least
  one per 3-4 content pages), assertion titles, a diagram-selection table by
  content type (architecture → drawio/fireworks, flow/sequence → mermaid,
  UML → plantuml, sketch → excalidraw, cover/section hero art → the new
  canvas-design philosophy→canvas pipeline, capped at 2-3 art pieces per
  deck), data-forward rules (hero figures with units + source, honest
  illustrative marks instead of invented numbers) and a density guard
  (≤7 visual blocks per slide). The QA contract now also checks that
  embedded images actually render, diagram text stays legible, and charts
  carry units + source. The notebook task prompt mirrors the same routing
  and data rules; both docs (en+zh) updated.

- **Shortcut runs are conversational popups with human-in-the-loop.** The run
  drawer is now a session view from the start (workspace-chat style): the
  message history, the permission-confirmation area and the input box are all
  visible while a run is in flight — approve/reject a parked confirmation
  mid-run, or ask the AI to re-run/adjust, instead of staring at a blocking
  form. Script-kind run results are appended to the same conversation
  (execution request + output, secrets never logged — prompt kind already
  logged there), so execution, confirmation and follow-up questions share one
  thread. Params collapse after a run; 重新执行 and 展开参数 stay available.
- **Run history can be cleared.** The run-history drawer has a 清空 button
  (with confirmation) that wipes all recorded runs for that shortcut
  (`DELETE /api/shortcuts/{id}/runs`); other shortcuts' history is untouched.
  Only the list data is removed — failure-scene files and fix-chat sessions
  stay on disk, so an AI-fix conversation already opened keeps working.

### Fixed

- **The edit drawer no longer has a 🔧 AI 修复 button.** The AI fix lives
  where the failure evidence lives — the failed entries in run history —
  which opens the scene-driven, auto-validating fix conversation. The
  edit-drawer variant (auto-run + stateless fix-turn chat) is retired from
  the UI; the `/fix` and `/fix-turn` endpoints remain as API surface.
- **The AI fix loop actually verifies its proposals now.** Producing a fixed
  script was never validated: the proposal was applied blind and the user had
  to discover the next failure themselves. The fix-chat endpoint now runs the
  proposed script through the permission engine as a real validation round;
  on failure the new scene (screenshot, URL, error output) is fed back into
  the same conversation and the LLM proposes again, up to `max_rounds`
  (default 2). Manual hints share the conversation and re-validate. Each
  validation round is recorded in the run history (its own failure scene, so
  a failed round can be re-fixed independently), and the drawer shows a
  per-round 通过/失败 badge plus the latest validation screenshot.
- **Failure-scene capture works now.** The injected helper read
  `playwright.contexts`, an attribute that does not exist on the Playwright
  object, so every captured scene had an empty URL, no screenshot and no
  element snapshot — the AI fix was running blind on text-only context. The
  helper now finds the live page via a gc scan (`sync_api.Page`), and scripts
  recorded before the fix are upgraded in place on their next run.
- **Fix write-backs keep the scene-capture instrumentation.** Applying an AI
  fix (drawer apply or one-click fix) replaced the whole script with the LLM's
  output, silently dropping the injected `_jarvis_dump_failure` helper and
  try/except wrapper — the next failure then had no scene at all. Write-back
  and every validation run now re-inject it (idempotent), and at run time the
  executed copy always carries it, so existing scripts are covered without
  touching their stored text.
- **The run drawer no longer crashes on open.** A refactor left `isPrompt`
  referenced after its declaration was deleted, throwing a ReferenceError for
  every script-kind shortcut; the drawer also passed a hard-coded
  `script_kind: "python"` to the fix dialog.
- **The edit drawer's 🔧 AI 修复 is conversational now.** First click
  auto-runs the script and shows the AI proposal; a chat input then lets
  the user correct the AI over multiple turns (each message re-runs the
  LLM with the full history via the stateless `fix-turn` endpoint — the
  frontend holds the conversation). The updated script writes back to the
  editor textarea on 应用; the user then clicks 保存 as usual.


- **AI fix upgraded to a conversational drawer.** The run drawer's failure
  button now opens an interactive fix dialog instead of the one-shot apply:
  the failure screenshot is shown inline, the LLM proposal renders with its
  explanation, the fixed script is directly editable, and a chat input lets
  the user correct the AI conversationally (each message re-runs the LLM
  with the full history). 应用修复并重跑 writes the (possibly
  human-adjusted) script back via update_shortcut and auto-re-runs the
  shortcut. Backend: re-opening an started fix conversation with an empty
  message returns the existing state instead of resetting it.


- **Playwright shortcut failures now capture the page scene, and the AI fix
  became an interactive vision chat.** Recorded playwright scripts get a
  failure harness injected at save time (try/except around
  `run(playwright)`): on exception the harness dumps a page screenshot, the
  current URL and a digest of visible interactive elements to
  `shortcut_failures/<run_id>/` (JARVIS_FAILURE_DIR is injected into the
  script subprocess). The one-click fix endpoint upgrades into an
  INTERACTIVE fix chat: `POST /api/shortcuts/{sc_id}/fix-chat/{run_id}`
  seeds an LLM conversation WITH the failure screenshot as vision input and
  proposes a fix; the user corrects it conversationally (人工纠正) — each
  message re-runs the LLM with the full history; `.../apply` writes the
  (possibly human-adjusted) script back validated, and the drawer
  auto-re-runs. The screenshot is served inline as base64 in the chat
  payload (no extra auth surface); scene capture degrades to text-only
  when the browser snapshot itself fails.


- **The edit drawer's 🔧 AI fix (AI 修复) was broken for python/playwright
  shortcuts** — a 500 on every click. The fix endpoint imported
  `tool_call_for` inside its shell-only branch, so non-shell kinds hit an
  UnboundLocalError at the debug auto-run (Python scoping makes the branch-
  local import unbound for the whole function). The import is hoisted to the
  function header. Additionally, `fix_script` now converts LLM/routing
  failures (missing key, 403, timeouts) into structured errors instead of
  raw 500s. The 🔧 AI 修复 button moves into the drawer head, left of 保存.


- **Shortcut run rewritten as chat mode + run history drawer.** After the
  user fills in params and clicks 执行, the params area collapses and a
  chat interface appears — the execution result is the first AI message,
  and the user can keep sending messages to converse with the agent about
  follow-up operations, questions, and corrections (for script kinds the
  last run's output is included as context). The 执行记录 section moved
  out of the run drawer: a 执行记录 button on each shortcut card opens a
  dedicated history drawer listing every execution (status / kind /
  duration / output tail), with 🔧 AI 修复 buttons on failed script runs.
- **Shortcut re-record (重录) removed; one-click AI fix on run failure.**
  The 重录 button on recorded shortcuts and the overwrite-recording mode are
  gone (new recordings still start from the page-head buttons). The run
  drawer now shows a 🔧 一键修复 button when a script run fails: one click
  runs the fix pipeline (auto-run captures the failure → LLM suggestion →
  validated write-back via update_shortcut) and automatically re-runs the
  shortcut; the result of the re-run replaces the failure in the drawer.
  Prompt-kind shortcuts don't show the button (no script to fix).


- **Notebook artifact "chat to modify" broke with a 422 on every send.**
  FastAPI 0.165 no longer resolves request models that are defined *after*
  the endpoint that uses them (`from __future__ import annotations` makes the
  annotation a string; at decoration time the name doesn't exist yet, so the
  `body: NotebookChatIn` parameter silently degraded to a required query
  parameter and every POST failed validation). The same latent issue existed
  for `candidates/from-session` (`SessionIn2`). Both request models now sit
  above their first use; a scan found no other request models defined after
  their endpoints.


- **Deck executor realigned to the engine-driven skills and given a
  continuation path.** `deck_execute`'s five-phase instructions still
  described the old hand-written flow (frontend-design + pptxgenjs,
  slide_text.py / office/validate.py, per-page visual QA) while notebook
  generation now dispatches pptx-writer / html-pptx-writer engine pipelines —
  the mismatch fed a real failure where the executor burned its whole turn
  budget reading engine source. The instructions now describe the engine
  pipeline (outline → template selection via the skill's scripts →
  content.json per schema → render script with `--out` → the skill's own QA),
  carry the anti-spiral hard rules (never read scripts/lib/ or *engine*.js;
  references only for the content schema; intermediates in temp; `--out`
  takes the artifact path; confirm with ls), and switch visual QA from
  per-page to sampled (cover + up to 3 representative pages — engine-rendered
  pages inherit the template's upstream QA). `max_turns` drops 40 → 25
  (~2× the healthy 8–13-turn pipeline; the QA skip incident that motivated 40
  was about the old hand-written flow). If the executor still exceeds turns,
  the notebook job now runs ONE continuation dispatch automatically — same
  session, prompt instructing to inspect disk state first and resume from the
  breakpoint (content.json exists → render; rendered → validate + meta.json),
  never redoing finished steps; a second consecutive failure fails the job
  with both output tails.


- **Notebook HTML/PPT generation could burn all executor turns without
  producing a file.** In one real failure the deck executor spent its whole
  40-turn budget reading the html-pptx-writer engine internals
  (`scripts/lib/html_engine.js`, ~1200 lines) and never ran the render
  pipeline, so the job ended with no artifact. The generation task prompt now
  carries an execution recipe: follow the skill workflow directly
  (template-selection script -> content JSON -> render script `--out`),
  reading engine/framework source is explicitly forbidden (references/ are
  for the content schema only), intermediates go to a temp dir, the render
  script's `--out` takes the artifact's absolute path (copy afterwards if the
  script lacks an output flag), and a final `ls` must confirm the artifact
  exists before reporting.


- **Console pages left open across a gateway update kept running the old
  frontend** (no new UI elements — e.g. the notebook artifact session view
  never appeared, so modifications were impossible until a manual refresh).
  `/api/status` now carries a `ui_version` fingerprint of the webui assets;
  an open page that sees it change reloads itself once.
- **The skill executor's turn cap truncated complex skills**: `skill_execute`
  stopped at 25 turns — in the field a 22-page HTML deck was written but the
  skill's QA loop never ran. Raised to 40.

- **`POST /api/market/update` reinstalled from a stale local clone** — it never
  refreshed the git source first, so "update" could restore an older version.
  The endpoint now fails closed when the source refresh fails.
- **Market installs dropped upstream SKILL.md frontmatter keys** (license,
  allowed-tools, metadata): the installer rewrote the file with only its own
  key set. Upstream keys are now preserved verbatim.
- **The skills list page's 有更新 badge and git buttons never rendered** — the
  API never returned `git_url`, so the client-side check `s.git_url` was always
  undefined.
- **The shipped config template pointed at a non-existent repository**
  (`github.com/anthropic/skills`; the real repo is `anthropics/skills`). Legacy
  config entries with that URL are now neutralised by curated-source name
  dedup, and the template's stale `cache_ttl_min` (never implemented) is gone.
- **`_market_cache()` cached the data dir on first use**, so reloading
  `my_jarvis.gateway.paths` under a different `JARVIS_HOME` (the test fixtures'
  pattern) left the market looking at a stale directory. It now derives the
  cache path from `DATA_DIR` on every call.

- **`read_skill_file` never worked.** The tool body called the decorated tool
  object instead of the registry function (`TypeError: 'FunctionTool' object is
  not callable`), so the model only ever saw "An error occurred while running
  the tool." — every recorded call since the tool was introduced failed, and
  the agent would give up on skill attachments.
- **An empty model reply is no longer returned to the user as an empty
  message.** When a round produced neither a tool call nor an answer (a handoff
  written as text inside the model's reasoning, for example), `run_agent`
  returned `None` and nothing was executed. It now sends one corrective prompt
  asking for a proper tool call or a final answer and, if the model is still
  blank, returns an explicit notice that nothing was executed.
- Sub-agents were renamed to `shell_agent` / `browser_agent` / `ui_agent`. The Agents
  SDK derives the `transfer_to_<name>` tool from the agent name and rewrote
  hyphenated names with a warning on every round, so the names in the prompts
  did not match the tools the model saw. (Superseded: these handoff sub-agents
  were replaced by the executor agents — see *Changed*.)
- Workflow `script` / `shortcut` nodes whose effective risk is read-only are
  not subject to the night window, so a flow triggered at night still runs its
  read-only steps unattended. Write and destructive steps still confirm.
- **The test suite no longer depends on the hour.** GitHub runners run on UTC,
  so a CI run started inside the 23:00–07:00 night window turned every
  permission decision into a confirmation: tests failed and the two pytest jobs
  took about 16 minutes. The permission clock is now pinned to daytime in
  tests; explicit `now=` arguments (night window, rule expiry) are unaffected.
- **Skill-market sources now apply without a gateway restart**: launching the
  gateway with `python -m my_jarvis.gateway.app` executes `app.py` as `__main__`,
  so later `import my_jarvis.gateway.app` created a second module with its own
  `CFG`/`store` singletons. `PUT /api/config` only updated `__main__.CFG`, while
  `skills/market.py` read the stale copy — new sources appeared in Settings but
  not in the market until a restart. The canonical module name is now aliased to
  the same module object, market config reads go through the mtime-cached
  `gateway/sysconfig.py` (the pattern already used for `system.*`), and
  `/api/reload` re-reads `jarvis.yaml` in place so external edits hot-apply too.
- **Market refresh no longer freezes the gateway**: `refresh_source` ran a
  blocking `git clone`/`pull` (up to 300 s) directly inside an async endpoint.
  It now runs in a worker thread with explicit UTF-8 decoding and
  `GIT_TERMINAL_PROMPT=0`, cleans up a stale/incomplete cache directory before
  re-cloning, validates source names against path traversal, and reports the
  failing URL plus a credentials/permissions hint instead of raw truncated
  git stderr. Refreshing a repo with no `SKILL.md` also says so explicitly.

- **Windows web terminal now uses a real PTY**: the terminal manager used to
  import `fcntl` / `pty` / `termios` at module load (crashing with
  `ModuleNotFoundError`), then fell back to plain pipes — where CLI agents saw
  non-TTY stdin, waited 3s, and errored out in `--print` mode. Unix-only imports
  are now lazy; Windows launches a ConPTY through `pywinpty` (marker-isolated
  dependency, winpty fallback on older builds), so TUI agents start normally.
  Pipes remain only as a fallback when pywinpty is unavailable. Default shell
  on Windows is `COMSPEC`/`cmd.exe`; session logs are written as UTF-8.
- **File-kind shortcuts (python/playwright) never interpolated `{{params.x}}`**:
  the scrubber rewrites recorded secrets into those placeholders and the
  generated preamble promises they get replaced, but the runner executed the
  file as-is (params only went via `JARVIS_PARAMS`) — so recorded logins
  filled the literal text `{{params.username}}` into the form. The runner now
  renders placeholders before execution (into a temp file, deleted after the
  run; the stored script is never rewritten), while `JARVIS_PARAMS` keeps
  working. Debug-run and AI-fix auto-run use the same prepared spec, and
  shell debug lines render defaults too — both previously ran raw text, and
  debug-run of python scripts failed outright (`run_spec` had no python kind
  on that path).
- **Windows desktop recordings fell back to coordinates for nearly every
  click**: pynput's mouse callback runs on its own thread and COM was never
  initialized there, so every `ControlFromPoint` call threw (silently) and
  produced a fragile coordinate step. COM is now lazily initialized per
  listener thread, and label-less hit controls walk up to four ancestors for
  a named one (matching the macOS AX semantics) — most clicks now record a
  `role:name` selector again.
- Recording draft drawer always shows the params editor (was hidden whenever
  the recorder extracted none, i.e. all desktop recordings), with a hint on
  how `{{params.x}}` / `JARVIS_PARAMS` are consumed per script kind.
- **Night theme inputs unreadable on Windows**: the four themes never set
  `color-scheme`, so Windows Chrome/Edge rendered native form internals
  (select button/popup, number spinners, caret, scrollbars) with the light
  system scheme — dark-on-dark in dark themes. Themes now declare
  `color-scheme` (dark ×3, light for paper), plus explicit `::placeholder`,
  `caret-color`, `select option` and `-webkit-autofill` colors.
- **Garbled `install.ps1` / `uninstall.ps1` on Windows**: the scripts are
  Chinese-heavy UTF-8 **without BOM**; Windows PowerShell 5.1 parses BOM-less
  scripts as ANSI (GBK) — both `.\install.ps1` and `irm … | iex` (BOM-less
  byte stream with no charset). Both files are now saved UTF-8 **with BOM**.
- Recording session metadata was never written (`json.dumps` got a
  nonexistent `ensure_unicode` kwarg, silently swallowed) — restart
  re-attachment of recordings now actually has a `session.json` to read.
- python-kind shortcuts and legacy workflow `entry` nodes now run with
  `sys.executable` instead of a bare `python3`, and `JARVIS_PARAMS` is
  injected with the platform's shell syntax (`$env:` on PowerShell) — both
  were broken on Windows.

### Changed

- **Shortcuts UI streamlined**: 试跑 renamed to 运行, the 演练 button removed
  from the run drawer (CLI `--dry` and workflow rehearsal remain), the
  line-by-line 调试 drawer is gone — its **AI fix** moved into the edit
  drawer, where it runs the script once, captures the failure and applies the
  repaired script back to the editor. The `/api/shortcuts/{id}/debug-run`
  endpoint is removed.
- **Single model config**: `models.model` replaces the `strong` / `light`
  aliases — one model for the agent, workflow nodes and utility calls. Legacy
  dual-alias configs keep working (falls back to `strong`), no migration
  needed. Console model tab, CLI `config` output and docs follow.
- Dependency-missing hints now name the platform's own packages and use the
  correct venv interpreter path (`.venv/bin/python` vs
  `.venv\Scripts\python.exe`, with a pip fallback) instead of a hardcoded
  POSIX path.
- `jarvis.yaml`: host defaults to `0.0.0.0` (LAN access out of the box);
  removed the unused `wecom:` section (superseded by the channel registry),
  the dead `log:` and `confirm.broadcast` keys.
- WebSocket connections under the URL prefix now strip the prefix for both
  HTTP and websocket scopes (previously 403).
- Terminal fullscreen: a single floating exit button in the top-right corner
  (ESC also works); the xterm rows/cols are re-fit and synced to the PTY
  when entering and leaving fullscreen.

- **Channels** — messaging-platform bindings, the human counterpart of
  connectors (machine). First channel: the **WeCom AI bot** in API mode with
  a **long connection** (WebSocket to `openws.work.weixin.qq.com`):
  - Binding needs just **Bot ID + Secret** — no public URL, no signature
    verification, no AES; the connection is outbound, so a purely local
    deployment works with zero tunneling.
  - The gateway runs an asyncio client with subscribe authentication, 25 s
    keepalive pings and exponential-backoff reconnect (a new connection
    supersedes the old one — restarts self-heal). Incoming messages pass the
    sender whitelist and route to the default wecom workspace; replies within
    WeCom's ~3-minute window are threaded under the user's message
    (`aibot_respond_msg`), later replies / progress / scheduled pushes go as
    markdown (`aibot_send_msg`) to the last chat or a configured default
    chat id.
  - Console-managed binding (通道 page, eleven now): a step-by-step drawer,
    keychain credentials (write-only; even the bot id is masked in status),
    whitelist, and a **real** connect-and-subscribe test. Binding or
    credential changes reconnect the client live.
  - This replaces the pre-channel self-built-app callback mode (corp id /
    token / AES key, public callback URL) — that code and the `jarvis.yaml`
    `wecom:` section are gone from the active path (the yaml section is kept
    but ignored).
  - Channel registry with planned placeholders (WeChat official account,
    Telegram); extension path documented.
  - **WhatsApp channel** (Baileys bridge, unofficial — chosen because the
    official Cloud API has no long-connection mode and needs a public URL):
    a Node subprocess (`my_jarvis/whatsapp/bridge.js`) bridged over stdio
    JSON lines, auto dependency install on first enable, QR code rendered in
    the console binding drawer (vendored QR generator), disk-persisted
    session (rescan button), phone-number whitelist (country code included;
    groups matched by participant), replies back to the originating chat.
    Deliberate ban-risk warning surfaced in docs and UI.
  - **WeCom hardening from live use**: a 75 s liveness watchdog (WeCom kicks
    connections silently — no close frame, only delivery stops), the channel
    test no longer opens a second connection while the main one is live
    (each new subscribe kicks the old one, so the test button used to kill
    the channel it was testing), rejected senders are logged with their
    userid (so the whitelist can be filled from the log), and unknown frames
    are logged instead of silently dropped.
  - Personal-WeChat unofficial protocols are deliberately unsupported.

- **Dev zones** — manage coding agents (CodeBuddy, Claude Code, Codex,
  opencode, Cursor Agent, …) as first-class runs:
  - **Agent profiles** are editable command templates (arrays, exec'd
    directly, `{prompt}` placeholder) with install detection; five builtin
    profiles ship, verified against each CLI's flags; user edits override
    without touching packaged files.
  - **A dev zone** is a named code directory with its run history — not a
    workspace subtype; any conversation can dispatch to a zone by name via
    `run_code_agent` (permission-gated, returns immediately) with
    `code_agent_status` for on-demand checks.
  - **Runs** execute in their own process group with stdout/stderr logged
    directly to file (surviving gateway restarts — recovered by pid check,
    else marked interrupted), never block the conversation, and push a
    completion summary (status, exit code, last 20 lines) back to the
    originating conversation or console. Stop kills the whole group.
  - Environment inheritance is deliberately the opposite of MCP connectors:
    coding agents are the user's own CLIs with their own credentials, so they
    get the full environment (like `run_command`).
  - **Web terminal** inside the zone page (no separate nav entry): real PTY
    sessions rendered with vendored xterm.js, bidirectional over a WebSocket
    (input/resize/output/exit frames). 启动代理 opens the agent in its
    interactive (TUI) form — profiles declare an `interactive` command
    separately from the one-shot `{prompt}` form; the one-shot mode is
    启动任务. Every interactive terminal is gated write-level regardless of
    the profile's risk label (a PTY is arbitrary execution by definition).
    Zone-agent sessions log and record like other runs; generic shells are
    not logged (PTY echo would capture typed secrets). Launch confirmations
    carry a client nonce so abandoned approvals never stack into later
    launches.
  - Console page (two-pane like workspaces; zone list left, 终端/任务 tabs
    right; agent profiles live behind a page-head 代理档案 button opening a
    drawer — same pattern as workspaces' 新建项目 — with create-new support),
    REST endpoints, and
    `jarvis zones list|run|attach|log|stop` + `jarvis agents list`. `zones run`
    and `zones attach` stream the agent's output live (byte-offset deltas via
    `?since=` on the run endpoint); Ctrl+C asks whether to stop — default stop
    for runs you launched, default keep for runs you were only watching.
  - Docs: [Dev zones](https://tyr-zhang.github.io/my-jarvis/en/docs/devzones.html) with Chinese mirror. Workflow
    `devagent` node deliberately deferred to the next iteration.

- **Memory management** — long-term memory moves from a flat global
  `memory.json` (wholesale prompt injection, no visibility) into the `memories`
  table with real management:
  - **Scopes**: `global` (all workspaces) and `workspace` (injected only there,
    cascaded away with the workspace).
  - **Agent tools**: `save_memory` is now an upsert (same key updates instead
    of duplicating; global vs workspace scope) and a new read-only
    `search_memory` recalls budget-excluded entries.
  - **Budgeted injection**: pinned memories first, then most recently updated,
    capped at 100 entries (configurable constant) split into global and
    workspace sections, with an "N more omitted" note.
  - **Console page** (nine pages now): list/search/edit/pin/archive/delete,
    plus an injection preview showing exactly what the next turn gets.
  - **Lifecycle**: optional expiry dates (archived automatically by the
    existing sweep), soft-delete via archive, migration of the old
    `memory.json` into the table on first start (original kept as `.bak`).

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
- Docs: [Shortcuts](https://tyr-zhang.github.io/my-jarvis/en/docs/shortcuts.html) and [Connectors](https://tyr-zhang.github.io/my-jarvis/en/docs/connectors.html),
  with Chinese mirrors.

### Changed（较早批次）

- **Every console page now uses the full-viewport app-shell layout** (like the
  dev zones page): the top bar and page header stay fixed while the content
  area scrolls internally — no more browser-level scrolling or the centered
  1220px column. Two-pane pages (workspaces, dev zones) fill the height via
  flex.

- `openai-agents` floor raised to `>=0.24` (uses `MCPServerManager` and
  `tool_input_guardrails`).
- `propose_sop` and `run_shortcut` are now registered under the names the system
  prompt tells the model to call; previously `propose_sop` was exposed to the
  model as `_propose_sop_impl`.
- Connector connect errors are unwrapped from anyio `TaskGroup` exception groups
  into a readable cause, and the connect timeout follows each connector's
  `timeout` (a first `npx -y …` launch exceeds the old fixed 10s).

早批次）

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
