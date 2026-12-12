# Contributing

Thanks for taking a look. my-jarvis is a small, opinionated project; the fastest
way to get a change merged is to keep it aligned with the invariants below.

## Ground rules

Four invariants hold everywhere. A change that breaks one needs a design
discussion first.

1. **One entrance contract.** CLI, web console and WeCom all produce an
   `InboundMessage`; nothing downstream knows which channel it came from.
2. **One execution primitive.** Every execution reduces to
   `ExecSpec → subprocess → ExecResult` (shell, AppleScript, JXA, browser,
   workflow nodes).
3. **One permission decision point.** `guard()` runs before every execution. No
   tool, workflow node or scheduled job may bypass it.
4. **One audit row per tool call** — including denials and confirmations.

Additional rules:

- **Secrets never touch disk in plain text.** API keys go to the OS keyring;
  config stores references.
- **Skills are documentation, workflows are execution.** Do not make a skill
  executable, and do not turn a workflow into a prose document.
- **Destructive stays confirmable.** Do not add a code path that skips the
  confirmation queue.

## Development setup

```bash
git clone https://github.com/<owner>/my-jarvis
cd my-jarvis
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
export OPENAI_API_KEY=...        # or configure it in the console (keyring)
jarvis                            # start the gateway + CLI
```

Useful entry points:

```bash
jarvis status
jarvis token
pytest -q
pytest tests/test_flows.py -q     # workflow engine
```

Tests use a temporary `JARVIS_HOME` and never call the real API; confirmation
waits are stubbed in fixtures. Keep it that way — a test that depends on a live
model or a human click is not a test.

## Where things live

```
my_jarvis/gateway/    FastAPI app, router, store, scheduler, permission engine
my_jarvis/agent/      Agents SDK wiring, prompt sections, model routing
my_jarvis/tools/      tool implementations (shell, browser, ui, memory, skills)
my_jarvis/workflow/   graph model, engine, NL drafting
my_jarvis/skills/     SKILL.md registry, marketplace, git installs
my_jarvis/entrances/  CLI and WeCom adapters
my_jarvis/webui/      vanilla-JS console (no build step)
tests/                pytest, one file per subsystem
```

The frontend has **no build step** — plain ES modules, hash routing, and an SVG
canvas. Edit a file and reload.

## Making a change

1. Open an issue for anything larger than a bug fix or a small UI tweak. Say what
   you want to change and why.
2. Write the test first when the change is behavioural. Tests live next to the
   subsystem they cover (`tests/test_v3.py` for workspaces/skills/workflows).
3. Keep the diff focused. Do not reformat unrelated files or rename things
   opportunistically.
4. Update documentation in the same PR. Every feature has a page under
   `site/docs/` in English **and** Chinese (`site/en/docs/` mirrors) — plain
   HTML, same style as the marketing pages.
5. Run the full suite: `pytest -q`. It should pass; skips are expected on
   non-macOS hosts.
6. Commit messages: a short imperative subject, then a body explaining *why* when
   it is not obvious. Reference issues (`Fixes #12`).

## Pull requests

A good PR description answers:

- What problem does it solve?
- What did you change, and what did you deliberately not change?
- How did you verify it? (commands, screenshots for UI, test names)
- Any migration concerns for existing `~/.my-jarvis` data?

UI changes should include a screenshot in both the default theme and one light
theme (`paper`) — the console supports four themes and it is easy to break
contrast in one of them.

## Code style

- Python 3.12, type hints where they help readability, no new heavy dependencies
  without discussion.
- Async for I/O; blocking work (git, zip, subprocess) goes through
  `asyncio.to_thread` or the existing helpers.
- Log with the module logger (`log = logging.getLogger("jarvis.<area>")`); never
  log secrets, tokens or full file contents.
- Frontend: no frameworks, no bundler. Reuse the existing `api()` helper and CSS
  variables so themes keep working.
- Comments explain *why*, not *what*. Chinese comments are fine in existing
  files; new files should use English unless the surrounding file is Chinese.

## Contributing a skill

Skills are the easiest contribution. A good one:

- does one job and says when to use it in `description`;
- references portable commands (no personal paths, no company-specific URLs);
- keeps attachments small and text-based;
- includes a short example of a request that should trigger it.

Put it under `skills/<name>/SKILL.md` with a `name` matching the directory. If it
belongs in a separate repository, say so in the issue — the marketplace can host
it, and a link is better than a vendored copy.

## Security

Never open a public issue for a vulnerability. See [SECURITY.md](SECURITY.md).

## License

By contributing you agree that your contribution is licensed under the MIT
License (see [LICENSE](LICENSE)).
