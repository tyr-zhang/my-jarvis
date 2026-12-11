# Notebooks

A NotebookLM-style workbench: collect **sources** into a notebook, **chat with
them**, and generate grounded deliverables — **PPT (.pptx)** and **HTML
slides** — with one click per format. Generation runs through the notebook's
**pre-installed curated skills**, and every artifact is a **resumable
conversation** you can keep chatting with to refine it.

## Layout

The notebook page follows NotebookLM's shape: the **chat window** is the main
area; a toolbar next to it holds the **Sources** and **Artifacts** panels
(switchable). "Add source" opens a modal with three ways in: **link** (the
page's main text is fetched server-side — public http/https only, private/
loopback addresses are rejected, ≤2MB per page), **file upload** (.md/.txt,
≤2MB) or **paste text** (≤200k chars, ≤50 sources per notebook).

## Chatting with your sources

The chat window answers from the notebook's sources only — the model is
instructed to cite what the material covers and say "not in the sources"
rather than invent. The conversation is stored per notebook
(`<data>/notebooks/<id>/chat.json`, last 200 messages) and the recent turns
feed the model's context; clearing the chat is one click.

## Concepts

- **Notebook** — a named container (`<data>/notebooks/<id>/`) holding its
  sources, chat and artifacts.
- **Source** — a piece of text: pasted, uploaded, or fetched from a URL.
  Sources are stored verbatim and fed to the model at generation time
  (per-source truncation at 12k chars, total cap 60k).
- **Artifact** — a generated file registered in the notebook's manifest:
  `deck-*.pptx`, `deck-*.html` (single-file slide deck: arrow keys / click to
  navigate, opens offline in any browser) or `mindmap-*.html` (collapsible
  tree, data embedded in the file).

## Generating

In the **Artifacts** tab, optionally type an instruction (audience, page
count, focus — e.g. "for management, under 10 slides, highlight
conclusions") and press **PPT** or **HTML slides**. Generation is executed by
the product's native agent dispatch: the orchestrator hands the task to
`execute_skill` with the curated skill —

- **PPT** → the `pptx-writer` skill (pluggable-template .pptx authoring; the
  agent follows the skill's pipeline and QA loop) and produces
  `deck-<notebook>.pptx`.
- **HTML slides** → the `html-pptx-writer` skill; the agent writes one
  **self-contained** HTML file (`deck-<notebook>.html`, no external
  http(s) assets, keyboard/click navigation) that opens offline in any
  browser.
- **Diagrams & data** — the deck agent works to a written **deck standard**:
  content slides are preferably converted into diagram or data slides (at
  least one diagram/chart per 3-4 content pages), titles carry conclusions,
  key figures get large type with sources, and missing data is never invented
  (qualitative shapes marked as illustrative). When slides need diagrams, the
  task prompt routes by content type to the pre-installed skills via
  `use_skill` (architecture/deployment/topology → `drawio-skill` /
  `fireworks-tech-graph`; flow/sequence/state → `mermaid-skill`; UML →
  `plantuml-skill`; sketch style → `excalidraw`; **cover hero art / section
  visuals → `canvas-design`** — the philosophy→canvas pipeline producing
  art-grade .png, at most 2-3 per deck), export images to a temp dir and
  embed them in the slides (base64-inlined for the single-file HTML deck).

The full skill playbook is inlined into the task prompt, and the sources are
included (per-source truncation at 12k chars, total cap 60k) — the model is
instructed to use only the sources and leave gaps honest. Submission returns
**immediately**: the artifact entry (with a job status) and its session are
created at once — visible in the sidebar right away — while the agent run
continues as a background task (hard timeout 30 min). Open the session view
to watch **live progress**: it polls the job status plus the audit-log tail
of every tool call the agent makes, and the permission-engine approval
buttons (first-run `npm install`, for example) render in the same view
(confirm surface `notebook-<id>`). If the skill is missing or disabled the
submission fails with an explicit hint; there is no fallback renderer. When
the run finishes the server verifies the artifact file exists, reads the
sidecar `deck-<id>.meta.json` (title / page count) and updates the entry;
failures land in the session as well. Only one job runs per notebook at a
time (artifact filenames are per-artifact, so repeated generations never
overwrite each other).

**Mind map generation is suspended** — the button is gone and mind map
specific generation code is disabled; existing mind map artifacts remain
previewable and downloadable.

## Artifact sessions

Every generated artifact is a **resumable agent conversation** (session key
`nbart-*`, stored per artifact). In the left sidebar each notebook expands
into its artifact sessions (with a running/failed badge); opening one
switches the main area to a session view — the modification chat on the
left, the artifact preview / download on the right. Each message starts one
more background agent turn on the same session (the first turn's skill
playbook and sources stay in context); the agent edits the artifact **in
place**, the view polls live progress until it settles, and the UI history
persists at `<data>/notebooks/<id>/sessions/<key>.json` — including a
failure line when a turn fails. Artifacts generated before this change have
no session and show a hint instead.

## Management

Create/rename/delete notebooks, add/remove/view sources from the console;
artifacts can be previewed (HTML slides and mind maps inline, PPTX via
download) and downloaded.
REST: `GET/POST/DELETE /api/notebooks`, `GET/PUT /api/notebooks/{id}`,
`POST /api/notebooks/{id}/sources[|/upload|/link]`, `GET/DELETE
/api/notebooks/{id}/sources/{sid}`, `GET/POST/DELETE /api/notebooks/{id}/chat`,
`POST /api/notebooks/{id}/generate`,
`GET /api/notebooks/{id}/artifacts/{aid}[/download]`,
`GET/POST /api/notebooks/{id}/artifacts/{aid}/chat`,
`GET /api/notebooks/{id}/artifacts/{aid}/status`.
