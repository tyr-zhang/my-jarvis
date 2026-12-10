# Dev zones

**English** · [简体中文](devzones.zh-CN.md)

A dev zone is **a named code directory plus the history of coding-agent runs
in it**. my-jarvis drives the coding CLIs you already have — CodeBuddy,
Claude Code, Codex, opencode, Cursor Agent — as managed subprocesses:
launched through the permission engine, logged to files, pushed back when
they finish.

| | Answers | Where it lives |
|---|---|---|
| **Dev zone** | In which code directory? | `~/.my-jarvis/devzones/<id>/manifest.yaml` |
| **Agent profile** | Which CLI, invoked how? | `~/.my-jarvis/agents/<name>.yaml` |
| **Agent run** | How did it go? | `jarvis.db` (`agent_runs`) + per-run log |

A zone is deliberately lightweight — just a named directory. It is **not** a
workspace subtype: conversations live in workspaces; a zone is where code
lives. You can name a zone from any conversation without switching anything.

## Agent profiles

Profiles are editable command templates, stored as arrays (executed directly,
no shell, no injection surface) with `{prompt}` as the only placeholder:

```yaml
# ~/.my-jarvis/agents/codebuddy.yaml（或随包内置的同名模板）
name: codebuddy
description: 腾讯 CodeBuddy Code（-p 非交互输出）
command: ["codebuddy", "-p", "{prompt}", "--output-format", "text"]
detect: codebuddy          # which() 探测安装
timeout_min: 30
risk: write
```

Builtin templates ship for `codebuddy`, `cursor-agent`, `opencode`, `claude`,
`codex` (verified against each CLI's actual flags). Profiles you edit are
saved to `~/.my-jarvis/agents/` and override the builtin of the same name —
the packaged file is never touched. Installed ones light up automatically in
the console.

## Two ways to run an agent

The zone page is a two-pane layout (zone list on the left, like the workspaces
page); the selected zone has two tabs — agent profiles live behind a page-head
**代理档案** button that opens a drawer (the same pattern as workspaces'
新建项目), including create-new:

- **终端 (Terminal)** — an interactive PTY session in the zone's directory:
  click 启动代理 to start the agent in its TUI form (like running it in your
  own terminal — full colors, keystrokes, window-size sync via xterm.js), or
  **Shell** for a plain shell. Closing the page only detaches; sessions keep
  running and can be re-attached. On **Windows** pywinpty provides a real
  ConPTY (falling back to winpty on older builds), so the same UI and TUI work;
  plain pipes are used only if pywinpty is unavailable.
- **任务 (Task)** — one-shot dispatch: the agent's `-p` command form with a
  task description, running in the background with completion push, full run
  history below.
- **目标 (Goals)** — a background loop in the spirit of Claude Code's
  ralph-loop: fill in just the **goal** and the **max rounds** (default 5);
  the stop token is built in (`DONE`). Each round dispatches the agent
  one-shot with the goal plus the previous round's output tail; after every
  round the log tail is checked for the stop token — found → the goal is
  **done**, otherwise the loop continues until the rounds are exhausted
  (**轮数用尽**). For `claude` agents the goal dispatches as a single
  `/ralph-loop:ralph-loop` command with `--completion-promise DONE
  --max-iterations <n>` — the plugin drives the loop inside the session —
  and a missing plugin is auto-installed first. Each goal card has an 输出
  viewer: the full latest output plus per-round run rows (status, exit,
  tail) linking to the complete run log — it live-polls while the goal is
  running. Round launches go through
  the permission engine with the confirm surface `goal-<id>` rendered right
  on the goal card (an 始终允许 rule learned once frees the later rounds);
  cancel stops the loop and the running round. Goals live in
  `<zone>/runs/goals.json`; a gateway restart marks running goals 中断.

From chat or the CLI:

```bash
jarvis zones list
jarvis zones run my-repo codebuddy "修复登录页在 Safari 下错位的问题，跑通测试"
jarvis zones attach <run_id>     # 附加到进行中的运行
jarvis zones log <run_id>
jarvis zones stop <run_id>
```

`zones run` **streams the agent's output live** — byte-offset deltas from the
run endpoint's `?since=` parameter, printed as they land, with a final
status/exit line. `Ctrl+C` asks whether to stop the run: default **stop** when
you launched it (`run`), default **keep running** when you were only watching
(`attach`) — an interrupted run can always be re-attached.

A run:

1. **Passes the permission engine.** Tasks and terminal sessions alike —
   and *every* interactive terminal is gated as write-level regardless of the
   profile's risk label: a PTY is arbitrary execution by definition (the
   program inside can spawn shells), so "readonly" is meaningless there.
   Approvals surface inline where you launched.
2. **Never block.** A task returns immediately and pushes its summary when
   done; a terminal session streams live in the page. Both run as their own
   process group (stop kills the whole group).
3. **Logs to a file** (`devzones/<zone>/runs/<run_id>.log`) — stdout and
   stderr, direct to disk, so a run survives a gateway restart.
4. **Pushes a summary when done**: status, exit code, duration and the last 20
   lines of output, delivered to the conversation or console that started it.

Interactive agent sessions are recorded in the zone's run history like any
other run (status, exit code, log file); generic shells are not logged — a PTY
echoes what you type, so a log would record your passwords.

In chat, the agent has `run_code_agent(zone, agent, task)` (immediate return,
gated) and `code_agent_status(run_id)` (read-only). The system prompt lists
your zones and the *installed* agent profiles, so the model can route coding
tasks there: "在支付服务里让 codebuddy 看看测试为什么挂" just works.

## Environment: the deliberate contrast with connectors

MCP connector subprocesses get a **minimal** environment — they are arbitrary
third-party servers and must not see the gateway's model key. Coding agents
are the **opposite**: your own CLIs, authenticated with your own credentials
in your shell. Agent runs therefore inherit the full environment, like
`run_command` does. The permission engine gates the *launch*; what the agent
does inside its own process is its own governance (these CLIs have their own
permission systems).

## Recovery

Agent children write logs directly to files and run in their own process
group, so they outlive a gateway crash. On startup, runs marked `running` are
checked by pid: still alive → monitoring re-attached and the record finishes
when the process exits (no push — the originating conversation context is
gone); dead → marked `interrupted`.

## What this is not (yet)

- No workflow node for agent runs yet (a `devagent` node — "run tests, on
  failure have an agent fix it, human reviews the diff" — is the planned next
  step).
- No diff review UI: the agent works, you review in your editor as usual.
