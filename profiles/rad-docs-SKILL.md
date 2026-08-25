---
name: rad-docs
description: Create the single Persian technical change document used for human code approval.
---

# TECH_DOC contract

- Use the root task title as document name and write exactly one Markdown file under `/Users/limbohunt/Documents/Rad-CMS/docs/tasks/`.
- Use only approved requirement trace, changed paths, acceptance matrix, syntax result, risks and knowledge candidates from the handoff. Do not inspect source/raw logs/archived tasks.
- Include Persian summary, original requirements, exact technical changes, requirement-to-change trace, acceptance matrix, compatibility/security notes, changed files, safe rollback and pending knowledge artifacts.
- Call `rad_workflow_token_ledger` once; mark unavailable token rows accurately, never estimate.
- Call `rad_workflow_advance(outcome=pass, summary=...)` exactly once. The controller creates `HUMAN_CODE_APPROVAL` and marks TECH_DOC done.
- After `completed=true`, STOP. Do not call `kanban_complete`.
