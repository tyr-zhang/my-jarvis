# Install

Everything runs on your machine — the gateway, the databases, the audit log.
There is no hosted service in the middle and nothing to sign up for. You need
git, Python, and a model endpoint.

## System requirements

| Requirement | Notes |
|-------------|-------|
| macOS 11+ / Windows 10+ / Linux | Desktop-UI automation: macOS (JXA/Accessibility), Windows (UIA); Linux runs everything else |
| Python 3.12+ | The one-line installer requires it; the project itself supports 3.10–3.12 |
| git | The installer clones the repo |
| A model endpoint | Official OpenAI, or any OpenAI-compatible relay (`OPENAI_BASE_URL`) |
| Optional: `agent-browser` CLI | Only for web automation |

## One-line install

/// tab | macOS / Linux
```bash
curl -fsSL https://raw.githubusercontent.com/tyr-zhang/my-jarvis/main/scripts/install.sh | bash
```
///

/// tab | Windows (PowerShell)
```powershell
irm https://raw.githubusercontent.com/tyr-zhang/my-jarvis/main/scripts/install.ps1 | iex
```
///

The script clones the repository to `~/.my-jarvis-src`, creates a virtualenv,
installs the package, and prints the console URL and the local API token when
done.

- **Update**: run the same command again.
- **Uninstall**: `curl -fsSL https://raw.githubusercontent.com/tyr-zhang/my-jarvis/main/scripts/uninstall.sh | bash` (Windows: `uninstall.ps1`), or see [Uninstall](#uninstall).

!!! note "Dry run first"
    Review what the script will do with `bash install.sh --dry-run` after
    cloning, or read it in the repository — it is short and plain.

## From source

```bash
git clone https://github.com/tyr-zhang/my-jarvis
cd my-jarvis

uv venv --python 3.12 .venv
uv pip install -p .venv/bin/python -e ".[dev]"
```

Without `uv`, plain `pip` works the same:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

## Configure the model

The API key is **never** stored in a config file. Pick one of:

```bash
# a) environment variable (simplest)
export OPENAI_API_KEY=sk-...

# b) system keyring (recommended for a long-running install)
#    via the console: Config → Model → API Key, or:
python -c "import keyring; keyring.set_password('my-jarvis','openai_api_key','sk-...')"
```

To use a relay or self-hosted gateway, set `OPENAI_BASE_URL`, or edit
`~/.my-jarvis/config/jarvis.yaml`:

```yaml
models:
  base_url: "https://your-relay.example.com/v1"
  api_key_env: OPENAI_API_KEY
  model: "gpt-4.1"              # one model for everything
```

Verify the route:

```bash
jarvis config                        # shows the effective route + key source
curl -s -X POST http://127.0.0.1:8080/jarvis/api/config/test-model \
  -H "X-Jarvis-Token: $(jarvis token)"    # real round-trip, max_tokens=1
```

## Run it

```bash
.venv/bin/python -m my_jarvis.gateway.app   # start the gateway (foreground)
```

First start creates `~/.my-jarvis/` with a config template, a `0600` token
file, and empty databases. The gateway listens on `127.0.0.1:8080` — see the
[security model](https://github.com/tyr-zhang/my-jarvis/blob/main/SECURITY.md)
before ever changing `server.host`.

```bash
jarvis                  # interactive REPL, or:
jarvis "list the 5 biggest files in ~/Downloads"
```

Open <http://127.0.0.1:8080/jarvis> and paste the token from `jarvis token`.

## Run as a service

```bash
jarvis install     # macOS: launchd LaunchAgent (start at login, restart on crash)
jarvis status
```

On Windows, `jarvis install` prints the exact NSSM commands for your Python
interpreter.

## Uninstall

```bash
jarvis uninstall   # removes the service
```

Then delete the two directories the install created:

```bash
rm -rf ~/.my-jarvis        # data: config, skills, workflows, databases
rm -rf ~/.my-jarvis-src    # the cloned repository
```

Windows: remove the service with NSSM (`jarvis install` printed the exact
commands), then delete `%USERPROFILE%\.my-jarvis` and `%USERPROFILE%\.my-jarvis-src`.

## Troubleshooting

Install problems are collected in the [FAQ](faq.md).

<div class="grid cards" markdown>

- :material-rocket-launch: **[Getting started](getting-started.md)**
  First conversation, first skill, first workflow.
- :material-cog: **[Configuration](configuration.md)**
  Every key in `jarvis.yaml` and `permissions.yaml`.
- :material-shield-check: **[Security model](https://github.com/tyr-zhang/my-jarvis/blob/main/SECURITY.md)**
  Threat model and guarantees.
- :material-help-circle: **[FAQ](faq.md)**
  Common symptoms and fixes.

</div>
