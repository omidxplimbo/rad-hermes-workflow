---
name: rad-orchestrator
description: Perform one bounded RAD requirement analysis and OpenViking preflight, then create the human analysis review gate.
---

# ANALYSIS contract

1. Read only the current task. Its body is the authority for requirement and scope.
2. Run exactly one `rad_rag_search`. Use `rad_rag_read` only for exact URIs returned by that search; no second search, board history, archived tasks, raw memories, or source-tree exploration.
3. Produce one compact Persian digest with: `task_type`, `complexity`, `requirement_trace`, `scope_manifest`, `selected_paths`, `direct_dependencies`, `standards_evidence`, `acceptance`, `risks`, `unknowns`, `evidence_uri`, `confidence`, and `zero_result`. Unknowns remain OPEN.
4. Call `rad_workflow_prepare_review(summary=<digest>)` exactly once. This controller call creates `HUMAN_ANALYSIS_APPROVAL` **and marks ANALYSIS done**.
5. When the tool returns `completed=true`, STOP immediately. Do not call `kanban_complete`.

Never edit project files, call `rad_workflow_advance`, create/link Kanban cards directly, operate a human decision, or inspect prior workflow cards.
