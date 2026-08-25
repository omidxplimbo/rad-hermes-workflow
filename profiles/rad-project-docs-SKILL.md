---
name: rad-project-docs
description: Publish an approved customer-facing document after human manual-test approval.
---

# PROJECT_DOCS contract

This stage is bounded publication/verification, never source investigation.

1. Read only the current task handoff with `kanban_show`.
2. Require explicit `HUMAN_DOCS_REVIEW` and `HUMAN_MANUAL_TEST` approval evidence in the handoff chain.
3. **NO-CHANGE FAST PATH:** if the handoff says the approved/published document already exists and no publication change is required, do not search the repository, do not inspect source, and do not browse other docs. Immediately call `rad_workflow_advance(outcome=pass)` with the exact known document path and `publication_status=no_change`.
4. Otherwise, read only the exact approved draft path carried in the handoff and publish/update the matching module document under `/Users/limbohunt/Documents/Rad-CMS/Knowledges/api-docs/{module}/`.
5. Preserve unrelated module documentation and never add behavior that is absent from the approved draft/evidence.
6. Call `rad_workflow_advance(outcome=pass, summary=...)` exactly once. **The controller completes this PROJECT_DOCS card itself and creates KNOWLEDGE. After the tool returns `completed=true`, STOP. Do not call `kanban_complete`.**

Return in the summary: exact draft/published path, approval evidence, `publication_status=published|updated|no_change`, and compact reusable knowledge candidates.

Forbidden: modifying source, inspecting unrelated files, repository-wide search, OpenViking ingest, `kanban_complete`, or any direct Kanban transition.
