## What this changes

<!-- One or two sentences. Link the issue if there is one: Fixes #12 -->

## Why

<!-- The problem, not the patch. What breaks or is painful today? -->

## How it was verified

<!-- Commands, test names, screenshots for UI changes (include a light theme). -->

```bash
pytest -q
```

## Checklist

- [ ] Behaviour changes have a test, and `pytest -q` passes.
- [ ] Every execution path still goes through `guard()`; nothing bypasses the
      confirmation queue.
- [ ] Skills remain documentation; anything executable lives in a workflow.
- [ ] Docs updated in English **and** Chinese (`docs/*.md`, `docs/*.zh-CN.md`).
- [ ] No secrets, tokens or personal data in code, tests, logs or screenshots.
- [ ] Existing `~/.my-jarvis` data keeps working (migrations handled if not).
- [ ] UI changes checked in at least one light theme (paper/amber/forest).

## Notes for reviewers

<!-- Anything you are unsure about, alternatives you rejected, follow-ups. -->
