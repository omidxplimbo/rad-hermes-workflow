RAD Workflow v2.3.2 Release Notes

Release Title

Human Gate Lifecycle Fix & Production Readiness Release

Version

RAD Workflow v2.3.2

Summary

This release fixes the Human Gate lifecycle race condition in RAD
Workflow.

The goal of this release is to ensure that human-only workflow stages
are managed through the native review lifecycle and are not dispatched
to machine agents.

Changes

1. Human Gate Lifecycle Fix

Previous issue:

HUMAN_DOCS_REVIEW
        ↓ approve
HUMAN_MANUAL_TEST

could result in:

HUMAN_MANUAL_TEST
assignee = rad-orchestrator

Impact: - Human stages could be claimed by machine agents. - Recovery
flow could be triggered unexpectedly. - Protocol violations could occur.

Solution:

Human stages now enter the native review lifecycle before human
execution.

Validated:

HUMAN_ANALYSIS_APPROVAL → human
HUMAN_CODE_APPROVAL     → human
HUMAN_DOCS_REVIEW       → human
HUMAN_MANUAL_TEST       → human

2. rad-project-docs Configuration Fix

Problem:

reasoning_effort: none

was incompatible with:

model:
  default: stealth/ox-alpha
  provider: openrouter

causing:

Reasoning is mandatory for this endpoint and cannot be disabled.

Solution:

Removed the reasoning override and aligned configuration with other RAD
workflow profiles.

Validation

Smoke test:

t_1a49b6e8

Validated full workflow:

ANALYSIS
→ HUMAN_ANALYSIS_APPROVAL
→ DEV
→ TEST
→ CRITIC
→ TECH_DOC
→ HUMAN_CODE_APPROVAL
→ FINALIZER
→ PRODUCT_DOCS
→ HUMAN_DOCS_REVIEW
→ HUMAN_MANUAL_TEST
→ PROJECT_DOCS
→ KNOWLEDGE
→ DONE

Result:

PASS

Validated: - Human stage ownership - Machine stage routing - Native
review lifecycle - No recovery events - No protocol violations - Full
workflow completion

Production Deployment

Checkout Release

git fetch --tags
git checkout v2.3.2

Deploy

From workflow root:

./deploy.sh

Expected:

RAD_WORKFLOW_VALIDATION_OK
RAD_WORKFLOW_DEPLOY_OK controller=2.3.2

Verify Plugin

hermes plugins list --plain --no-bundled | grep rad-workflow

Expected:

enabled user 2.3.2 rad-workflow

Rollback

git checkout <previous-version>
./deploy.sh

Release Status

Version: 2.3.2
Status: Production Ready
Validation: Passed
