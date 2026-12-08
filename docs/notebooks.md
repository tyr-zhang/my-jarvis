# Notebooks

A NotebookLM-style workbench: collect **sources** into a notebook, **chat with
them**, and generate grounded deliverables — **PPT (.pptx)**, **HTML slides**
and a **mind map** — with one click per format.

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
conclusions") and press one of the three buttons. Generation is a **direct
model call** — not a chat turn through the orchestrator — so it costs tens of
seconds and never touches your tools or permissions. The model is instructed
to use only the sources and to leave gaps honest; output is strict JSON,
validated server-side (page/node caps) before anything is written.

- **PPT** → real `.pptx` via python-pptx (title slide + content slides +
  speaker notes).
- **HTML slides** → one self-contained HTML file (no external assets).
- **Mind map** → collapsible tree; the app renders it live from the structure
  and the downloaded file works offline.

## Management

Create/rename/delete notebooks, add/remove/view sources from the console;
artifacts can be previewed (HTML slides and mind maps inline, PPTX via
download) and downloaded.
REST: `GET/POST/DELETE /api/notebooks`, `GET/PUT /api/notebooks/{id}`,
`POST /api/notebooks/{id}/sources[|/upload|/link]`, `GET/DELETE
/api/notebooks/{id}/sources/{sid}`, `GET/POST/DELETE /api/notebooks/{id}/chat`,
`POST /api/notebooks/{id}/generate`,
`GET /api/notebooks/{id}/artifacts/{aid}[/download]`.
