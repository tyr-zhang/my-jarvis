# Skills

**English** · [简体中文](skills.zh-CN.md)

A skill is **documentation the agent consults on demand** — Claude Code Skill
format, not a plugin and not a script runner. It teaches *how* a class of task is
done here: conventions, order of operations, gotchas, which commands to use.
Anything that must execute identically every time belongs in a
[workflow](workflows.md).

![Skills page](images/skills.png)

## Anatomy

```
~/.my-jarvis/skills/weekly-report/
├── SKILL.md              # required: frontmatter + markdown body
├── scripts/collect.sh    # optional: bundle files the body refers to
├── references/template.md
└── assets/logo.png
```

### `SKILL.md`

```markdown
---
name: weekly-report
description: How to write a weekly report — use when the user asks for a
  weekly or daily report
triggers:
  - write weekly report
  - my daily report
---
# Weekly report

1. Gather the week's git log and notes.
2. Structure: progress / risks / next week.
3. Factual, quantified, no filler.

Run scripts/collect.sh for the raw material; format per references/template.md.
```

| Field | Required | Meaning |
|-------|----------|---------|
| `name` | yes | slug, must equal the directory name (`3–64` chars, lowercase letters/digits/`-`) |
| `description` | yes | one line telling the agent *when* to use it |
| `triggers` | no | phrases that hint at relevance |
| `status` | no | `active` (default) / `disabled` |
| `git_url`, `git_ref`, `git_path`, `git_commit` | auto | written for git installs |
| `market_source` | auto | which market source it came from |
| `local_modified` | auto | set when you edit a git-installed bundle |

The body is **markdown instructions**, bounded in size by the loader. It is never
executed; it is read.

## How the agent uses a skill

1. Active skills appear in the system prompt as `name — description`
   (plus the project's pinned skills, if any).
2. On a matching task the agent calls `use_skill("weekly-report")`; the body is
   loaded into its context.
3. It then acts with ordinary tools (`run_command`, browser, UI, …). Every one
   still passes the permission engine and is audited.
4. Bundle files are read with `read_skill_file("weekly-report", "scripts/collect.sh")`.

Because the body is just instructions, a skill can describe behaviour that no
fixed script could: "if the repo has a `CHANGELOG.md`, prepend to it; otherwise
create one."

## Managing skills

Console → **Skills**:

| Action | What happens |
|--------|--------------|
| **New** | write `SKILL.md` in a form (name, description, triggers, body) |
| **Edit** | change frontmatter and body — validated on save |
| **Files** | browse the bundle, read/edit text files, upload or delete attachments |
| **Install from git** | whole-repo (or subdirectory) install; records ref + commit |
| **Upload zip** | bundle package; installed to the user directory |
| **Marketplace** | browse sources, install a skill, update later |
| **Enable / Disable** | `status: active` / `disabled` |
| **Delete** | user skills only; builtin ones are disabled instead |

### From git, with updates

```
POST /api/skills/from-git
{"url": "https://github.com/org/skill-repo", "ref": "main", "path": "skills/report"}
```

The repo is cloned to a staging directory, a `SKILL.md` is located (at the path,
at the root, or nested — shallowest match wins), and the bundle is copied into
`~/.my-jarvis/skills/<name>`. The frontmatter stores `git_url`, `git_ref`,
`git_path`, `git_commit`.

Later:

- `GET /api/skills/<name>/update-check` runs `git ls-remote` and reports whether
  the remote ref moved;
- `POST /api/skills/<name>/update` re-installs at the recorded ref and updates
  `git_commit`.

If you edited files locally (`local_modified: true`), updates still overwrite —
copy your change elsewhere or fork the skill under a new name.

### Zip bundles

```
POST /api/skills/upload        multipart file=@weekly-report.zip
```

The archive may contain `SKILL.md` at the root or inside a single top-level
directory. Extraction is path-traversal safe (absolute paths and `..` are
rejected), file count and size are capped, and frontmatter is parsed out of the
body rather than kept as markdown.

### Bundle files

```
GET    /api/skills/<name>/file?path=scripts/collect.sh
PUT    /api/skills/<name>/file   {"path": "...", "content": "..."}   # create or edit
POST   /api/skills/<name>/files  multipart file + path
DELETE /api/skills/<name>/files  {"path": "..."}
```

Editing `SKILL.md` through the file API re-validates the frontmatter. Text
extensions are editable in the browser; binaries are upload-only.

## Precedence and locations

| Location | Contents | Writable |
|----------|----------|----------|
| `~/.my-jarvis/skills/` | user skills (created, installed, uploaded, **seeded**) | yes |
| `<package>/skills/` | builtin slot kept for compatibility — current releases ship it empty; curated skills come from the market instead | no (disable instead) |

A user skill with the same `name` shadows the builtin. The agent sees one entry
per name.

## Marketplace

Nine **curated sources** are built in and need no configuration —
`anthropic-skills`, `agent-browser`, `diagram-design`, `design`
(github.com/tyr-zhang/skills, `skills/design` subtree), `drawio-skill`,
`fireworks-tech-graph` and `mermaid-skill` / `plantuml-skill` / `excalidraw`
(all three from github.com/Agents365-ai/365-skills, whose plugins share one
clone via the optional `cache` field) — git sources accept optional `path`
(only that in-repo subtree is scanned) and `cache` (sources sharing one
clone) fields. On
gateway startup the fifteen curated skills (`pptx`, `pdf`, `xlsx`, `docx`,
`frontend-design`, `canvas-design`, `agent-browser`, `diagram-design`,
`html-pptx-writer`, `pptx-writer`, `drawio-skill`, `fireworks-tech-graph`,
`mermaid-skill`, `plantuml-skill`, `excalidraw`) are installed
automatically into the user skills dir (`seed_on_start: true` in
`config/jarvis.yaml`); first run needs network, failures are retried on the
next start, and a skill you deliberately uninstalled is never reinstalled.

Additional sources are configured in `config/jarvis.yaml`:

```yaml
skill_market:
  seed_on_start: true
  sources:
    - {name: awesome-claude-skills, type: git, url: "https://github.com/ComposioHQ/awesome-claude-skills"}
    - {name: local-dir, type: local, path: "~/my-skills"}
```

Config entries whose `name` collides with a curated source are ignored.

| type | behaviour |
|------|-----------|
| `builtin` | the package's own `skills/` directory (empty in current releases) |
| `git` | shallow clone (depth 1) into `~/.my-jarvis/market/<source>/`; refreshed on demand |
| `local` | any directory you point at |

```
GET  /api/market                     # sources + scanned skills (+ installed/updatable flags)
POST /api/market/refresh {"source": "anthropic-skills"}
POST /api/market/install {"name": "pdf", "source": "anthropic-skills"}
POST /api/market/update  {"name": "pdf"}   # refreshes the git source first, then reinstalls
```

Scanning is recursive and prefers the shallowest `SKILL.md` per directory, so
both `skill/SKILL.md` and `skills/<name>/SKILL.md` layouts work. Install copies
the bundle (not a link), so later market refreshes don't silently change an
installed skill — update explicitly. Update detection compares a content
fingerprint of the installed bundle against the source copy (provenance keys
like `market_source` are ignored); the UI shows **有更新 / has update** when
they differ. A failed source refresh refuses the update rather than
reinstalling from a stale cache.

## Writing a good skill

- **One job per skill.** "Weekly report" beats "all reporting".
- **Put the *when* in `description`.** The agent selects by description; make it
  a sentence about the user's intent, not a feature list.
- **Say what to check first**, what to avoid, and what "done" looks like.
- **Reference bundle files by relative path** and explain when to read them.
- **Do not paste secrets** into the bundle; it is plain text on disk.
- **Anything with side effects that must be repeatable** → make it a workflow,
  and let the skill point at the workflow.

## Relationship to workflows

| | Skill | Workflow |
|---|---|---|
| Form | markdown + attachments | node graph |
| Execution | agent's judgement | engine, deterministic order |
| Side effects | via ordinary guarded tools | typed nodes with risk levels |
| Scheduling | `kind: skill` (agent-led) | `on.schedule` (graph) |
| Best for | judgement, variable inputs | repeatability, gates, auditing |
