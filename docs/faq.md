# FAQ

Symptoms, causes, and fixes — and an honest list of things jarvis cannot do
(yet). For setup walkthroughs see [Install](install.md) and
[Getting started](getting-started.md).

## Setup and install

### `401 invalid token` in the console

The local token rotates on restart? Re-copy it with `jarvis token` and paste it
again. The console stores the token in `localStorage`, so an old browser tab
keeps the stale one.

### Port 8080 is already in use

Set `JARVIS_PORT=8888` in the environment, or change `server.port` in
`~/.my-jarvis/config/jarvis.yaml` (restart required). See
[Configuration](configuration.md).

### A reply says "Missing credentials"

No API key was found in the environment or the keyring. `jarvis config` shows
the effective route and where the key came from. Set `OPENAI_API_KEY` or store
the key in the system keyring (console: *Config → Model → API Key*).

### `agent-browser CLI not installed`

Web automation needs the external `agent-browser` CLI on `PATH`. Everything
else works without it.

### `ui_click` returns an accessibility hint

The gateway needs *System Settings → Privacy & Security → Accessibility*
granted to the terminal (or service) that runs it. Desktop recording also
needs **Input Monitoring**.

## Running

### A scheduled job didn't run

Check, in order:

1. Is the gateway actually running? (`jarvis status`) A schedule only fires
   while the gateway is up — use `jarvis install` to keep it resident.
2. Open **Audit** in the console and look for the run record.
3. Read `~/.my-jarvis/logs/gateway.log` (rotating, 14 days) for the window in
   question.

### The workflow asks for confirmation but nobody can click

A scheduled or headless run has no approver: a `human` node waits, times out,
and the run follows its `on_failure` policy. Don't put human nodes on
unattended flows — or give them a small timeout and a `notify` fallback.

### Console shows a stale UI

Static assets are served with `no-cache`, so a hard refresh should not be
needed. If it persists, check the gateway log.

## Limits, stated plainly

### Hot reload disconnects every connector

Configuration reload restarts **all** connectors; stdio children restart and
in-flight calls fail. Reload when no long connector calls are running.

### Workflows are acyclic

There is no loop node yet. A `human` node also holds the run in-process while
waiting, so unattended runs cannot approve themselves.

### No worker sandbox

Browser and desktop-UI automation run as in-process subprocesses. Treat the
gateway as privileged — it is on your machine on purpose.

### MCP prompts and resources are not surfaced

Connectors expose **tools** only today; MCP prompts and resources are not
shown in the UI.

### Windows text input is clipboard-based

Desktop-UI automation on Windows pastes text via the clipboard (it overwrites
your clipboard). macOS uses JXA/Accessibility directly.

### WeCom needs a public tunnel and only accepts text

The WeCom channel requires a tunnel (frp / cloudflared) so the platform can
reach your callback, plus keyring credentials. Card buttons are not
implemented — interactions are text messages (including replying `确认` to a
confirmation card).

### Single user, loopback only

There is no multi-user auth. The gateway binds `127.0.0.1:8080` on purpose —
if you change `server.host`, put it behind a TLS + authentication proxy.

<div class="grid cards" markdown>

- :material-book-open: **[Getting started](getting-started.md)**
  The 5-minute walkthrough.
- :material-cog: **[Configuration](configuration.md)**
  Every knob, in one reference.
- :material-shield-check: **[Security model](https://github.com/tyr-zhang/my-jarvis/blob/main/SECURITY.md)**
  What is guaranteed, what is not.
- :material-github: **[Issues](https://github.com/tyr-zhang/my-jarvis/issues)**
  Still stuck? Open an issue with the log excerpt.

</div>
