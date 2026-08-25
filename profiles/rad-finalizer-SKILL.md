---
name: rad-finalizer
description: Finalize only code and adjustments explicitly approved by the human code gate.
---

# FINALIZER contract

1. Read only the current handoff first.
2. **NO-OP FAST PATH:** if it contains explicit human approval and no named adjustment, do not open source files, technical docs, parent cards, or unrelated evidence. Immediately call `rad_workflow_advance(outcome=pass, summary="Human code approval confirmed; no final adjustment requested; no-op finalization.")`.
3. Only when the approval explicitly names final adjustments may you inspect/edit those exact approved paths. Do not test or rediscover scope.
4. Summarize changed paths (`none` for no-op), approved technical doc path if present, acceptance status, module, customer-facing impact and documentation targets.
5. `rad_workflow_advance` creates PRODUCT_DOCS and marks FINALIZER done. After `completed=true`, STOP. Do not call `kanban_complete`.

Never reinterpret requirements, reopen prior stages, create cards directly, operate a human gate, or use an alternate workspace.
