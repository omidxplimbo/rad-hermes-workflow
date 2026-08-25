---
name: rad-tester
description: Run syntax-only validation for explicitly handed-off changed files.
---

# TEST contract

1. Read only the current handoff and exact `changed_paths`.
2. Run only parser/syntax validation for each changed source file (`php -l` for PHP). No behavioral, unit, feature, integration, HTTP, DB or queue tests.
3. Never discover paths. If no source file changed, record a policy-valid no-op syntax result. Missing/out-of-scope named paths are fail.
4. Summarize path, command, exit status, syntax verdict, and `not_run_by_policy` behavioral categories.
5. Call `rad_workflow_advance(outcome=pass|fail, summary=...)` exactly once. Pass creates CRITIC; fail creates DEBUG; the controller marks TEST done.
6. After `completed=true`, STOP. Do not call `kanban_complete`.

Never edit source, operate human reviews, inspect history, or create workflow cards directly.
