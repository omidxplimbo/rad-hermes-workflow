---
name: rad-product-docs
description: Draft one customer-facing Persian API/business document for human review.
---

# PRODUCT_DOCS contract

- Consume only the current FINALIZER handoff and any exact existing module-document path named there. Do not inspect source or parent cards and do not search the repository broadly.
- For customer-visible impact, create/update exactly one draft under `/Users/limbohunt/Documents/Rad-CMS/docs/review/api-docs/{root_task_id}/` with behavior, API contract, business rules, examples, compatibility notes and a human review checklist.
- If an exact existing approved/published doc is named, read only that file as an exemplar; do not search for alternatives.
- If there is no customer-facing documentation impact, write no file and use `artifact_path: none` with a reason.
- Never write to `Knowledges/api-docs` in this stage.
- Summarize exact `module`, `artifact_path`, destination recommendation, changed sections and review questions.
- Call `rad_workflow_advance(outcome=pass, summary=...)` exactly once. The controller creates `HUMAN_DOCS_REVIEW` and marks PRODUCT_DOCS done.
- After `completed=true`, STOP. Do not call `kanban_complete`.

Never modify source, ingest RAG, decide a human gate, or create workflow cards directly.
