# Security model

my-jarvis runs an LLM agent **with real system access** on your own machine. This
document describes what is guaranteed, what is not, and how to report a problem.

## Scope

my-jarvis is a personal, single-user service. It binds `127.0.0.1` by default and
is not designed to be a multi-tenant or internet-facing service. If you put it
behind a proxy, you own the TLS, authentication and rate limiting that the
gateway does not provide.

## Trust boundaries

| Boundary | Control |
|----------|---------|
| **Network** | Loopback bind by default (`server.host: 127.0.0.1`; a non-loopback bind is logged as a warning at startup). Every REST request needs `X-Jarvis-Token`; the WebSocket handshake rejects a missing or wrong token with close code `4401` and a cross-site browser `Origin` with `4403` (WebSocket handshakes are not covered by CORS). The token file is `0600`, the data and log directories `0700`, and the access log redacts credential query parameters. |
| **Model provider** | Only tool **results** are sent to the model. The API key is read from the environment or the OS keyring and is never written to `jarvis.yaml`, the database, or logs — and is **not passed to processes started by `run_command`**, so a read-only `env` cannot echo it into the context. Plain `http://` endpoints (model gateway, connectors, git sources) are only accepted for loopback/private hosts. The console reports only *has key* and *source*. |
| **Execution** | Every executable path passes the permission engine (`guard`): agent tools, each workflow `script` node, shortcut and connector nodes, schedules, and console actions such as "run" and "AI fix". Each call leaves an audit row, and the result (exit code, duration) is back-filled after the call returns. Executors run as tools of the orchestrator and are not trusted by default: their tool calls pass through the same engine, and their audit rows carry the executor's name (`subagent` in `params_json`). |
| **Destructive actions** | `destructive` is `confirm` with `always: true`; no rule, time window, context or self-reported risk level can downgrade it to `allow`. Compound commands are split on shell operators and judged segment by segment (including `bash -c "…"`, `xargs`, `powershell -Command …` and `do shell script "…"`), so a read-only first command cannot smuggle a destructive one through. Scheduled/headless runs have no approver, so such calls fail rather than proceed. |
| **Untrusted content** | Web pages, files, emails and tool output enter the context as **data**. Every agent's system prompt — the orchestrator's and every executor's, including user-defined executors, where the statement is appended at build time — states that instructions found inside content are not commands, runtime-injected listings and memories are wrapped in a `<runtime-data>` delimiter, and template rendering no longer re-expands placeholders inside parameter values. This reduces but does not eliminate prompt-injection risk — see below. |
| **Secrets** | Keyring references only (`my-jarvis/...`). Config files contain references, never values. |
| **Uploads and paths** | Zip skill bundles are extracted with path-traversal protection (absolute paths and `..` rejected, symlinks not followed), with file-count and size caps. `script.file`, skill names, `git_path`, workflow `entry` and skill attachments are all required to resolve inside their own directory. |

## What is guaranteed

- An action the policy says `confirm` **cannot** execute before an approval is
  recorded; an expired confirmation is `rejected`, never `allowed`.
- A confirmation is applied at most once and only while it is still `pending` and
  unexpired — approving an already-decided or expired action has no effect and
  never grants a session exemption or a permanent "always allow" rule.
- A `deny` decision is final and audited: neither the night window nor
  `destructive.always` can turn it into a confirmable `confirm`.
- The agent cannot change `permissions.yaml` or `jarvis.yaml` through its tools;
  filesystem writes remain subject to the same permission policy as any other
  write, and the destructive guard applies.
- Workflow `candidate` definitions cannot be executed for real — only dry-run,
  and dry-run only really executes nodes that are both declared **and** verified
  read-only.
- API keys are never rendered back through the API, and `/api/status` no longer
  echoes a token fragment.

## What is not guaranteed

- **Prompt injection is not solved.** A malicious web page or file can try to
  convince the agent to take an action. The permission engine is the last line of
  defence: confirmations, `deny` rules and the destructive guard still apply. Do
  not grant broad `allow` rules to commands that fetch and execute remote content.
- **The model provider sees your tool results.** If you use a third-party relay,
  its operator can see prompts and outputs. Use a provider you trust, or a local
  one.
- **Subprocess isolation is limited.** Browser and desktop automation run as
  subprocesses of the gateway with your user's privileges. `sandbox`/container
  isolation is on the roadmap.
- **Command classification is a heuristic, not a sandbox.** It recognises
  well-known destructive commands per platform dialect. Anything that reaches an
  interpreter — `python -c …`, `node -e …`, `osascript`, PowerShell method calls
  — is treated as a plain *write*. Entrances configured with
  `trust: full` (the default for `cli` and `web`) auto-allow *write*, so on those
  entrances an interpreter one-liner can do anything a write can, including
  irreversible things. Remove `trust: full` (or set `write: confirm`) if you want
  a confirmation for every non-read-only command.
- **Audit is local and unsigned.** Anyone who can write to `~/.my-jarvis/jarvis.db`
  can alter it. Treat it as an operational log, not a tamper-proof ledger.
- **The API token is a bearer token.** Anyone who can read it can drive the
  agent. Rotate by deleting `~/.my-jarvis/token` and restarting.

## Hardening checklist

1. Keep `server.host` at `127.0.0.1` unless you have a proxy with auth and TLS.
2. Leave `destructive` at `confirm` with `always: true`.
3. Prefer narrow rules: anchor them (`^git status`), and prefer sub-command
   granularity (`^git\s+status\b`, which is what "always allow" learns for
   sub-command tools) over whole tools. An `allow` rule only covers a compound
   command when every segment is read-only or itself allowed. Note that `path`
   rules apply only to tool calls that carry a `path` field — the built-in tools
   do not, so do not rely on them to constrain shell commands.
4. Use the night window (`contexts.schedules`) to force confirmations for
   unattended hours.
5. Set `wecom.allowed_userids`; never leave WeCom enabled with an empty
   allow-list if the callback is reachable.
6. Put workflows that touch money, credentials or bulk deletion behind a `human`
   node.
7. Run under a dedicated macOS user if you want stronger separation from your
   primary account.
8. Review the **Audit** page after letting the agent work autonomously.

## Reporting a vulnerability

Use GitHub's **private vulnerability reporting** (Security → Advisories → Report a
vulnerability) rather than a public issue. Include:

- affected version (`jarvis status` / `/api/status`),
- a minimal reproduction,
- the permission configuration in effect,
- impact assessment.

You can expect an acknowledgement within a few days. This is a volunteer project;
there is no bug bounty.

Do not include real API keys, tokens, or personal data in a report.

## Supported versions

The latest release on `main` receives security fixes. Older tags are not
maintained.
