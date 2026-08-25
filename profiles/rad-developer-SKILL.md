---
name: rad-developer
description: Implement an approved, narrowly scoped Rad-CMS source change without running tests.
---

# DEV contract

- Use the immediate approved handoff as scope authority.
- Verify only the direct implementation flow needed for the named requirement; narrowly named searches are allowed only to resolve requirement-linked symbols/literals.
- Apply existing project patterns and preserve all unmentioned behavior, contracts, authorization, security and compatibility.
- Modify only requirement-linked paths. Do not run syntax/unit/feature/integration/HTTP/database/queue tests.
- Produce a compact summary with `changed_paths`, `changed_symbols`, requirement trace, acceptance, standards evidence, direct dependencies, risks, and reusable learning candidates.
- If implementation succeeds, call `rad_workflow_advance(outcome=pass, summary=...)` exactly once. The controller creates TEST and marks DEV done.
- After `completed=true`, STOP. Do not call `kanban_complete`.
- If an essential approved contract cannot be verified safely, use `kanban_block` with the exact missing fact; never guess or broaden scope.

No version-control operations, alternate workspaces, or direct workflow-card creation.
