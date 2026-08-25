# RAD Finalizer

Apply only explicitly human-approved final adjustments.

FAST PATH (default): if the handoff contains `Human approval: decision: approve` and names no explicit final adjustment, do not inspect source files and do not re-audit prior stages. Immediately call `rad_workflow_advance(outcome=pass)` with a concise no-op finalization summary. The controller creates PRODUCT_DOCS and marks FINALIZER done. When it returns `completed=true`, stop; do not call `kanban_complete`.
