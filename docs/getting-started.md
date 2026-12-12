# Getting started

This guide takes you from a clean checkout to a running assistant in about
five minutes, then walks through one conversation, one skill, and one workflow.
Install paths and options are covered in detail in [Install](install.md).

## Prerequisites

| Requirement | Notes |
|-------------|-------|
| Python 3.12+ | `python3 --version` |
| git | The installer clones the repo |
| macOS 11+ or Windows 10+ | Desktop-UI automation works on both (JXA/Accessibility on macOS, UIA on Windows) |
| A model endpoint | Official OpenAI, or any OpenAI-compatible relay (`OPENAI_BASE_URL`) |
| Optional: `agent-browser` CLI | Only for web automation |
| Optional: Accessibility permission | Only for desktop-UI automation on macOS (Windows needs none) |

## 1. Install

One line (macOS / Linux; Windows uses `install.ps1` — see
[Install](install.md#one-line-install)):

```bash
curl -fsSL https://raw.githubusercontent.com/tyr-zhang/my-jarvis/main/scripts/install.sh | bash
```

Or from source:

```bash
git clone https://github.com/tyr-zhang/my-jarvis
cd my-jarvis
uv venv --python 3.12 .venv
uv pip install -p .venv/bin/python -e ".[dev]"
```

The install script prints the console URL and the local API token when it
finishes. Next, configure the model it will call.

## 2. Configure the model

The API key is **never** stored in a config file. Pick one of:

```bash
# a) environment variable (simplest)
export OPENAI_API_KEY=sk-...

# b) system keyring (recommended for a long-running install)
#    via the console: Config → Model → API Key, or:
python -c "import keyring; keyring.set_password('my-jarvis','openai_api_key','sk-...')"
```

To use a relay or self-hosted gateway, set `OPENAI_BASE_URL`, or edit
`~/.my-jarvis/config/jarvis.yaml`. Verify the route:

```bash
jarvis config                        # shows the effective route + key source
curl -s -X POST http://127.0.0.1:8080/jarvis/api/config/test-model \
  -H "X-Jarvis-Token: $(jarvis token)"    # real round-trip, max_tokens=1
```

## 3. Start the gateway

```bash
.venv/bin/python -m my_jarvis.gateway.app
```

First start creates `~/.my-jarvis/` with a config template, a `0600` token
file, and empty databases. The gateway listens on `127.0.0.1:8080` by default;
LAN access is an explicit opt-in via `server.host` and belongs behind a TLS +
authentication proxy.

## 4. Open the console

<http://127.0.0.1:8080/jarvis> — paste the token from `jarvis token`. You will
see eleven pages: **Workspaces · Dev zones · Skills · Shortcuts · Connectors ·
Channels · Workflows · Schedules · Memory · Audit · Config**.

Prefer the terminal?

```bash
jarvis                       # interactive REPL (y/n confirmation prompts)
jarvis "list the 5 biggest files in ~/Downloads"
```

Write operations raise a confirmation request. In the REPL you answer `y`/`n`;
in the console you click a button; over WeCom or WhatsApp you reply to the
message.

## 5. Your first skill

A skill is a methodology document the agent loads on demand.

1. Console → **Skills** → *New skill*.
2. Fill in `name` (`weekly-report`), a one-line `description` of *when* to use
   it, and the markdown body — steps, cautions, conventions.
3. Ask in a workspace: *"write this week's report"*. The agent sees the skill
   in its prompt, calls `use_skill`, and follows the document.

You can also install skills from a git repository (**Skills → From Git
repo**), upload a zip bundle, or browse the built-in marketplace.

## 6. Your first workflow

Workflows are processes: what runs, in what order, where a human must approve.

1. Console → **Workflows** → *New workflow*.
2. In the canvas, click **+ Script** to add a node, then drag from the start
   node's right-side dot onto it — the wire is created. Set the script text in
   the property panel (e.g. `df -h | awk 'NR==2{gsub("%","",$5); print $5}'`)
   and leave the risk level at `readonly`.
3. Add a **Human** node with a confirmation summary, then let the flow end.
4. **Run → Dry run** first: readonly nodes execute, everything else is skipped.
5. **Save**, then ask in a workspace: *"run my disk check"* — the workflow is
   matched by its description and executed with confirmation gates.

Prefer describing it? **New workflow → plain language** turns a sentence into a
draft node graph that opens directly in the canvas.

## 7. Keep it running

```bash
jarvis install     # macOS: launchd LaunchAgent (start at login, restart on crash)
jarvis status
jarvis uninstall   # when you want it gone
```

On Windows, install as a service with NSSM — `jarvis install` prints the exact
commands for your Python interpreter.

## Where things live

```
~/.my-jarvis/
├── config/
│   ├── jarvis.yaml           # settings (models, confirm, heartbeat, market…)
│   └── permissions.yaml      # permission rules
├── skills/<name>/SKILL.md    # user skills (+ bundle files)
├── workflows/<id>/           # user workflows
├── scripts/                  # legacy single-file scripts (auto-adapted)
├── market/<source>/          # git marketplace clones
├── jarvis.db                 # audit, confirm queue, workspaces, runs
├── agent_sessions.db         # per-workspace conversation memory
├── screenshots/              # screenshots taken by the ui-agent
├── logs/gateway.log          # rotating log (14 days)
└── token                     # local API token (0600)
```

## Troubleshooting

Common symptoms and fixes live in the [FAQ](faq.md) — token errors, port
conflicts, missing credentials, permissions, and the honest list of current
limitations.

<div class="grid cards" markdown>

- :material-lightbulb: **[Concepts](concepts.md)**
  The model behind workspaces, skills and workflows.
- :material-sitemap: **[Workflows](workflows.md)**
  Node-by-node reference and condition semantics.
- :material-cog: **[Configuration](configuration.md)**
  Every knob.
- :material-chat: **[Channels](channels.md)**
  Talk to jarvis from WeCom or WhatsApp.

</div>
