# Shortcuts

**English** · [简体中文](shortcuts.zh-CN.md)

A shortcut is **one script you saved and gave a name** — the small, one-step
thing you want to run again: check a disk, append a note, query a site you had
to log into. You invoke it by talking ("check my disk"), from the console, from a
workflow node, or on a cron schedule.

The artifact on disk is a script. my-jarvis adds a manifest around it: a name,
a two-level category, typed parameters, and a risk level the permission engine
reads. Multi-step procedures with human gates belong in a
[workflow](workflows.md); methodology the agent should read belongs in a
[skill](skills.md).

![Shortcuts page](images/shortcuts.png)

## Anatomy

```
~/.my-jarvis/shortcuts/disk-usage/
├── manifest.yaml
└── script.sh            # .sh | .applescript | .js (JXA) | .py
```

```yaml
id: disk-usage
kind: shortcut
version: 1
name: Disk usage
description: List the ten largest entries in a directory
category: 系统            # one of the six preset top-level categories
subcategory: 巡检         # free text, you invent these
script:
  kind: shell             # shell | applescript | jxa | python | playwright
  file: script.sh
  risk: readonly          # readonly | write | destructive | network
  timeout: 30
params:
  path:
    type: string
    default: ~/Downloads
    description: Target directory
triggers:
  - check my disk
status: active            # active | disabled
recorded_from: manual     # manual | browser | ui
```

### Categories

Top level is a fixed set — `办公` `文件` `系统` `网页` `开发` `其他` (office,
files, system, web, dev, other). Second level is free text; the console groups
whatever values exist into a tree. A fixed top level keeps the list navigable;
a free second level means you never have to ask permission to invent a grouping.

### Parameters

Text kinds (`shell`, `applescript`, `jxa`) get `{{params.x}}` interpolated into
the script body before execution. File kinds (`python`, `playwright`) receive
the parameters as JSON in the `JARVIS_PARAMS` environment variable:

```python
import json, os
PARAMS = json.loads(os.environ.get("JARVIS_PARAMS") or "{}")
```

File kinds also honor `{{params.x}}` placeholders (the recording scrubber emits
exactly these): the script is rendered before execution into a temp file that is
deleted after the run — the stored script is never rewritten with values.

A parameter with `required: true` and no default blocks execution until supplied;
the agent is told to ask you for it rather than guess.

## Permissions

Every run goes through the same three-layer engine as any other tool call. The
`risk` in the manifest *is* the risk the engine judges, so a `readonly` shortcut
runs without interruption while a `destructive` one always asks.

To exempt a specific shortcut, add a rule in `~/.my-jarvis/config/permissions.yaml`
(the id supports globs):

```yaml
rules:
  - match: { type: shortcut, id: "disk-*" }
    policy: allow
```

Every run lands in the audit log under tool name `run_shortcut`, with the
shortcut id, decision, matched rule, exit code and duration.

## Recording a manual operation

You do not have to write the script. Record yourself doing the thing once.

### Browser recording

Opens a real browser via `playwright codegen`. Log in, click, query — close the
window and the generated Python becomes your draft.

```bash
uv pip install -p .venv/bin/python -e ".[record]"
playwright install chromium
```

**Credentials you type are scrubbed before saving.** codegen writes what you
typed verbatim, including passwords. my-jarvis rewrites any value filled into a
password-ish field (selector or label containing `password`, `pwd`, `密码`, …)
into a `{{params.secretN}}` placeholder and tells you which ones it replaced.
Fill those in as parameters, or have a [connector](connectors.md) supply them
from the system keychain. Do not paste the password back into the script — the
shortcuts directory is plain text on disk.

### LLM post-processing after recording

Once a draft exists, an **✨ Smart Clean** button sends the recorded script to
the LLM, which returns a step-by-step description, a cleaned script (redundant
waits and debug lines removed), extracted parameters, and a suggested id —
all pre-filled into the form for you to review and save. Clicks record
**window-relative** coordinates (plus the absolute ones) so moving the window
no longer breaks the replay, and backspace corrections are folded into the
final text rather than producing delete-then-retype noise.

### AI fix

Failed entries in run history carry a **🔧 AI Fix** button that opens an
**interactive fix session**: the failure scene (page screenshot, URL,
interactive elements) is injected into the conversation and the LLM proposes a
fix, which is then **verified automatically** — the proposed script runs for
real through the permission engine, and on failure the new scene (screenshot +
error output) is fed back into the same conversation for a revised proposal,
up to 2 rounds by default with a per-round pass/fail badge in the drawer.

You can interject **manual hints** at any time (what's wrong, how to change
it); the AI re-proposes and re-verifies on the same conversation history. Each
validation round is recorded in run history, and a failed round can be re-fixed
independently. Applying the fix writes the script back (the failure-capture
instrumentation is kept automatically, so the next failure still has a scene).

### Desktop recording (macOS / Windows)

Records your clicks and keystrokes and emits a script that replays them: **JXA
(System Events) on macOS**, a **python script (uiautomation) on Windows** — the
same path the `ui_click` / `ui_type` tools use on each platform.

Each click is resolved to a UI element (`role:name` — accessibility role on
macOS, UIA ControlType on Windows) so replay survives window moves. When no
element can be read, it falls back to screen coordinates and **marks that step
as fragile** — coordinate steps break when the resolution or window position
changes. That is the ceiling of the method, not a bug: prefer re-recording such
a step, or hand-edit it to an element selector. Typed text is replayed via the
clipboard on Windows (paste), which handles CJK input that per-key simulation
cannot.

Requires the `record` extra. On macOS you also need two permissions:
**Accessibility** (read the element tree) and **Input Monitoring** (observe
events), both under System Settings → Privacy & Security. On Windows no special
permission is needed; stopping the recorder is a hard kill, so keystrokes are
flushed after ~1.2s of idle typing — only the last unfinished word could be
lost.

The click that stops the recording is not kept as a step (it is part of the
recording UI, not your flow), and special keys — delete, escape, arrows — are
recorded as key presses, not pasted into the typed text.

Both recorders produce a **draft**. Nothing lands on disk until you review it,
name it, pick a category and risk level, and save.

### Surviving restarts

Recording sessions survive a gateway restart. Each session writes a descriptor
to `recordings/<rid>/session.json`; on startup the gateway re-attaches to a
recorder that is still running (your browser window stays usable), or collects
the draft if the process has exited — the recorder never dies with the gateway,
so before this existed a restart would orphan it and "stop" would 404. The
record drawer lists existing sessions, so a **page refresh** mid-recording
recovers the same way. Stopping a browser recording closes the browser window
as well (the recorder runs in its own process group).

## Managing shortcuts

Console → **Shortcuts**: create, edit (script editor in-page with AI fix),
enable/disable, delete, run, and the two record buttons. Or from the CLI:

```bash
jarvis shortcuts list
jarvis shortcuts list --category 系统
jarvis shortcuts run disk-usage --params '{"path": "/tmp"}'
jarvis shortcuts run disk-usage --dry            # readonly only (CLI keeps it)
jarvis shortcuts record browser --url https://example.com/login
jarvis shortcuts record ui                       # press Enter to stop
```

`--dry` executes only `readonly` shortcuts — same semantics as a workflow
rehearsal, and never triggers a confirmation.

A run that needs confirmation doesn't send you hunting elsewhere: **running a
shortcut opens a conversational session popup** (the workspace temp-session
experience). While the run is in flight the confirmation queue is polled in
place and **approve / reject buttons render right in the popup**; the run
result lands in the same conversation thread (human-in-the-loop: wait for
confirmation, ask follow-ups, or have the AI re-run it — all in one window).
Params collapse after a run; 重新执行 and 展开参数 stay available.

## Export & import

The **Export / Import** buttons on the page header handle backups and
machine-to-machine migration:

- **Export**: tick the entries in the drawer (all checked by default = full
  export; untick to export a subset) to get a
  `my-jarvis-shortcuts-<date>.json`. The file holds `{format, version,
  exported_at, shortcuts[]}` where each entry is the full manifest plus the
  script body — self-contained and portable.
- **Import**: pick an export file; the drawer previews each entry as
  **new** or **already exists**, then you choose the conflict policy (skip /
  overwrite). Entries are validated one by one — an invalid entry is listed
  with its error and doesn't block the rest.

Imports always land in the user directory (`~/.my-jarvis/shortcuts/`):
bundled shortcuts, once imported, become user copies you can freely edit or
delete. At the API level these are `POST /api/shortcuts/export` and
`POST /api/shortcuts/import` (see [api.md](api.md)).

## Using shortcuts elsewhere

**In conversation.** Active shortcuts are listed in the system prompt, grouped
by category. On a match the orchestrator hands the id and parameters to the
shortcuts executor, which calls `run_shortcut(id, params_json)`.
Hit a shortcut and a workflow at once and the shortcut wins — one step is
cheaper than a graph.

**As a workflow node.** Add a `shortcut` node, pick the shortcut, pass
parameters (values may reference `{{params.x}}` or
`{{steps.<nodeId>.output}}`). Unlike a raw `script` node, a shortcut node is
judged by the permission engine on its own risk level, so it can still ask for
confirmation mid-flow.

**On a schedule.** `kind: shortcut` with payload `{shortcut, params}`. Nobody is
watching a cron job, so the confirmation window is one minute — a shortcut that
needs approval and does not get it is recorded as failed rather than hanging.

```bash
jarvis schedule add "0 8 * * *" shortcut disk-usage --name "Morning check"
```

## Relationship to the other concepts

| | Skill | Shortcut | Workflow |
|---|---|---|---|
| Form | markdown + attachments | one script + manifest | node graph |
| Answers | *how* is this done | *do this one thing* | *do these, in order, with gates* |
| Execution | agent's judgement | engine runs the script | engine walks the graph |
| Permissions | via ordinary guarded tools | own risk level, one check | once at entry, plus per-node for shortcut/connector |
| Best for | judgement, variable inputs | repeatable one-steppers | multi-step SOPs, approvals, branching |
