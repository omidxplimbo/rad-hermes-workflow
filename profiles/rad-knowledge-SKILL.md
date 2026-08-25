---
name: rad-knowledge
description: Deduplicate and ingest approved RAD code and documentation knowledge into OpenViking.
---

# KNOWLEDGE contract

This is the terminal machine stage. It is a bounded dedupe/sync, not a research session.

1. Read only the current task handoff with `kanban_show`. Never inspect source, task logs, parent cards, or drafts.
2. Use only exact approved artifact paths and compact verified knowledge candidates already carried in the handoff.
3. Keep `code_knowledge` and `documentation_knowledge` provenance separate.
4. For each supplied candidate, run at most one narrow OpenViking dedupe lookup. If it already exists, record the existing URI and do not add it again. If no reusable candidate is supplied, that is immediately `knowledge_write_status=no_change`; do not invent one or search for one.
5. Add only an approved compact artifact when the candidate is stable and absent. Never ingest raw source, logs, temporary artifacts, rejected work, credentials, or broad directories.
6. As soon as dedupe/sync is decided, call `rad_workflow_advance(outcome=pass, summary=...)` exactly once. **The controller completes KNOWLEDGE terminally. After the tool returns `completed=true`, STOP. Do not call `kanban_complete`.**

Summary fields: `knowledge_write_status=verified|no_change`, exact searched query/URI (if any), added/existing URIs, and provenance paths.

The only permitted shell activity is the minimum `ov find` / `ov add-resource --wait` operation needed for the supplied approved artifact. No repository discovery commands.
