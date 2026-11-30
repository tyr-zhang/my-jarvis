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
| **Network** | Loopback bind by default. Every REST request needs `X-Jarvis-Token`; the WebSocket handshake rejects a missing or wrong token with close code `4401`. The token file is `0600`. |
| **Model provider** | Only tool **results** are sent to the model. The API key is read from the environment or the OS keyring and is never written to `jarvis.yaml`, the database, or logs. The console reports only *has key* and *source*. |
| **Execution** | Every tool call passes the permission engine (`guard`). There is no bypass path; workflows, schedules, scripts and agents all go through it. Each call leaves an audit row. |
| **Destructive actions** | `destructive` is `confirm` with `always: true`; no rule, time window or context can downgrade it to `allow`. Scheduled/headless runs have no approver, so such calls fail rather than proceed. |
| **Untrusted content** | Web pages, files, emails and tool output enter the context as **data**. The system prompt states that instructions found inside content are not commands. This reduces but does not eliminate prompt-injection risk — see below. |
| **Secrets** | Keyring references only (`my-jarvis/...`). Config files contain references, never values. |
| **Uploads** | Zip skill bundles are extracted with path-traversal protection (absolute paths and `..` rejected), with file-count and size caps. |

## What is guaranteed

- An action the policy says `confirm` **cannot** execute before an approval is
  recorded; an expired confirmation is `rejected`, never `allowed`.
- A `deny` decision is final and audited.
- The agent cannot change `permissions.yaml` or `jarvis.yaml` through its tools;
  filesystem writes remain subject to the same permission policy as any other
  write, and the destructive guard applies.
- Workflow `candidate` definitions cannot be executed for real — only dry-run.
- API keys are never rendered back through the API.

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
- **Audit is local and unsigned.** Anyone who can write to `~/.my-jarvis/jarvis.db`
  can alter it. Treat it as an operational log, not a tamper-proof ledger.
- **The API token is a bearer token.** Anyone who can read it can drive the
  agent. Rotate by deleting `~/.my-jarvis/token` and restarting.

## Hardening checklist

1. Keep `server.host` at `127.0.0.1` unless you have a proxy with auth and TLS.
2. Leave `destructive` at `confirm` with `always: true`.
3. Prefer narrow rules: `git status|git log`, not `git .*`; `~/Downloads/**`, not
   `rm`.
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
