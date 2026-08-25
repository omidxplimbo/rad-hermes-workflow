"""Deterministic RAD workflow controller for Hermes Kanban.

The LLM performs the work. This plugin owns only stage routing, lineage and
idempotency. It never reads or changes application source code.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from pathlib import Path
from dataclasses import dataclass
from typing import Any, Optional

from hermes_cli import kanban_db as kb

LOG = logging.getLogger("rad_workflow")
CONTROLLER_VERSION = "2.3.2"

MARKER = re.compile(
    r"^\[RADWF root=(t_[0-9a-f]+) stage=([A-Z_]+) attempt=(\d+)\]\s*"
)
PROJECT_PATH = "/Users/limbohunt/Documents/Rad-CMS/Rad"
MAX_HANDOFF = 6000
OV_BIN = "/Users/limbohunt/.openviking/venv/bin/ov"
OV_SCOPE = "viking://resources/rad-cms"
MAX_RAG_TEXT = 6000


@dataclass(frozen=True)
class Stage:
    root: str
    name: str
    attempt: int
    base_title: str


ASSIGNEE = {
    "ANALYSIS": "rad-orchestrator",
    "HUMAN_ANALYSIS_APPROVAL": "human",
    "DEV": "rad-developer",
    "TEST": "rad-tester",
    "DEBUG": "rad-debugger",
    "CRITIC": "rad-critic",
    "TECH_DOC": "rad-docs",
    "HUMAN_CODE_APPROVAL": "human",
    "FINALIZER": "rad-finalizer",
    "PRODUCT_DOCS": "rad-product-docs",
    "HUMAN_DOCS_REVIEW": "human",
    "HUMAN_MANUAL_TEST": "human",
    "PROJECT_DOCS": "rad-project-docs",
    "KNOWLEDGE": "rad-knowledge",
}

HUMAN_GATES = {
    "ANALYSIS": "HUMAN_ANALYSIS_APPROVAL",
    "HUMAN_ANALYSIS_APPROVAL": "DEV",
    "HUMAN_CODE_APPROVAL": "FINALIZER",
    "HUMAN_DOCS_REVIEW": "HUMAN_MANUAL_TEST",
    "HUMAN_MANUAL_TEST": "PROJECT_DOCS",
}

HUMAN_STAGES = {
    "HUMAN_ANALYSIS_APPROVAL",
    "HUMAN_CODE_APPROVAL",
    "HUMAN_DOCS_REVIEW",
    "HUMAN_MANUAL_TEST",
}

REJECT_TARGET = {
    "HUMAN_ANALYSIS_APPROVAL": "ANALYSIS",
    "HUMAN_CODE_APPROVAL": "DEV",
    "HUMAN_DOCS_REVIEW": "PRODUCT_DOCS",
    "HUMAN_MANUAL_TEST": "DEV",
}

ADVANCE = {
    ("DEV", "pass"): "TEST",
    ("TEST", "pass"): "CRITIC",
    ("TEST", "fail"): "DEBUG",
    ("DEBUG", "pass"): "TEST",
    ("CRITIC", "pass"): "TECH_DOC",
    ("CRITIC", "fail"): "DEV",
    ("TECH_DOC", "pass"): "HUMAN_CODE_APPROVAL",
    ("FINALIZER", "pass"): "PRODUCT_DOCS",
    ("PRODUCT_DOCS", "pass"): "HUMAN_DOCS_REVIEW",
    ("PROJECT_DOCS", "pass"): "KNOWLEDGE",
    ("KNOWLEDGE", "pass"): None,
}

MACHINE_STAGES = set(ASSIGNEE) - HUMAN_STAGES
WORKFLOW_PROFILES = {assignee for assignee in ASSIGNEE.values() if assignee != "human"}
DIRECT_BYPASS_TOOLS = {
    "kanban_create",
    "kanban_link",
    "kanban_unblock",
    "kanban_request_review",
    "kanban_request_changes",
}
CONTROL_PLANE_IO_TOOLS = {
    "terminal",
    "process",
    "read_file",
    "write_file",
    "patch",
    "apply_patch",
    "search_files",
    "list_files",
}
CONTROL_PLANE_MARKERS = (
    "hermes ",
    "hermes_cli.kanban",
    "hermes_cli/kanban",
    "hermes_kanban",
    "kanban.db",
    "/.hermes/",
    "~/.hermes",
    "rad-workflow-v2",
    "plugins/rad-workflow",
    "profiles/rad-",
)



def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _ov_json(arguments: list[str]) -> dict[str, Any]:
    """Run one bounded OpenViking CLI call without exposing a shell."""
    try:
        completed = subprocess.run(
            [OV_BIN, *arguments, "-o", "json"],
            cwd=PROJECT_PATH,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"OpenViking call failed: {exc}") from exc
    if completed.returncode != 0:
        message = (completed.stderr or completed.stdout or "unknown error").strip()
        raise RuntimeError(f"OpenViking returned {completed.returncode}: {message[:800]}")
    for line in reversed(completed.stdout.splitlines()):
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    raise RuntimeError("OpenViking returned no JSON payload")


def rag_search(params: dict, **_: Any) -> str:
    """Read-only, resource-only semantic retrieval for ANALYSIS."""
    query = str(params.get("query") or "").strip()
    if not query:
        raise ValueError("RAG query is required")
    limit = max(1, min(int(params.get("limit") or 5), 5))
    payload = _ov_json([
        "find", query[:1000], "--uri", OV_SCOPE,
        "--context-type", "resource", "--level", "0,1",
        "--limit", str(limit),
    ])
    standards_payload = _ov_json([
        "find", "backend-development-standards", "--uri", OV_SCOPE,
        "--context-type", "resource", "--level", "0,1", "--limit", "2",
    ])
    result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
    standards_result = (
        standards_payload.get("result")
        if isinstance(standards_payload.get("result"), dict)
        else {}
    )
    resources = result.get("resources") if isinstance(result.get("resources"), list) else []
    standards = (
        standards_result.get("resources")
        if isinstance(standards_result.get("resources"), list)
        else []
    )
    compact = []
    seen: set[str] = set()
    for item in [*standards[:1], *resources]:
        if not isinstance(item, dict):
            continue
        uri = str(item.get("uri") or "")
        if not uri.startswith(OV_SCOPE) or uri in seen:
            continue
        seen.add(uri)
        compact.append({
            "uri": uri,
            "level": item.get("level"),
            "score": item.get("score"),
            "abstract": str(item.get("abstract") or "")[:1200],
        })
        if len(compact) >= limit + 1:
            break
    return _json({
        "ok": True,
        "controller_version": CONTROLLER_VERSION,
        "scope": OV_SCOPE,
        "queries": [query[:1000], "backend-development-standards"],
        "results": compact,
        "zero_result": not compact,
    })


def rag_read(params: dict, **_: Any) -> str:
    """Read one exact RAD resource URI with a strict output ceiling."""
    uri = str(params.get("uri") or "").strip()
    if not uri.startswith(OV_SCOPE):
        raise ValueError(f"RAG reads are restricted to {OV_SCOPE}")
    payload = _ov_json(["read", uri])
    text = json.dumps(payload.get("result", payload), ensure_ascii=False)
    truncated = len(text) > MAX_RAG_TEXT
    return _json({
        "ok": True,
        "controller_version": CONTROLLER_VERSION,
        "uri": uri,
        "content": text[:MAX_RAG_TEXT],
        "truncated": truncated,
    })


def _parse(title: str) -> Optional[Stage]:
    match = MARKER.match(title or "")
    if not match:
        return None
    return Stage(
        root=match.group(1),
        name=match.group(2),
        attempt=int(match.group(3)),
        base_title=MARKER.sub("", title, count=1).strip(),
    )


def _marked(stage: Stage, name: str, attempt: int) -> str:
    return f"[RADWF root={stage.root} stage={name} attempt={attempt}] {stage.base_title}"


def _task(conn, task_id: str):
    task = kb.get_task(conn, task_id)
    if task is None:
        raise ValueError(f"Kanban task not found: {task_id}")
    return task


ROOT_ENVELOPE_KEYS = {
    "workflow_parent_id",
    "task_id",
    "stage_id",
    "workflow_phase",
    "attempt",
    "correlation_id",
    "idempotency_key",
    "execution_mode",
}


def _strip_root_envelope(body: str) -> str:
    """Return only the user's original requirement, never stale workflow metadata.

    The root ANALYSIS envelope is controller metadata. Copying it verbatim into every
    handoff makes downstream cards contain both their real stage_id and the root's
    `stage_id: ANALYSIS`, which can mislead a worker if a routing failure ever occurs.
    """
    lines = (body or "").splitlines()
    idx = 0
    saw_envelope = False
    while idx < len(lines):
        line = lines[idx].strip()
        if not line:
            if saw_envelope:
                idx += 1
                break
            idx += 1
            continue
        key = line.split(":", 1)[0].strip() if ":" in line else ""
        if key in ROOT_ENVELOPE_KEYS:
            saw_envelope = True
            idx += 1
            continue
        break
    cleaned = "\n".join(lines[idx:] if saw_envelope else lines).strip()
    return cleaned


def _root_requirement(conn, stage: Stage, current_body: str) -> str:
    root = kb.get_task(conn, stage.root)
    body = root.body if root and root.body else current_body or ""
    return _strip_root_envelope(body)[:16000]


def _attempt_for(conn, stage: Stage, next_stage: str) -> int:
    """Return a per-stage attempt number, not a workflow step counter."""
    rows = conn.execute(
        "SELECT title FROM tasks WHERE id=? OR title LIKE ?",
        (stage.root, f"[RADWF root={stage.root} stage={next_stage} attempt=%"),
    ).fetchall()
    attempts = []
    for row in rows:
        parsed = _parse(str(row["title"] or ""))
        if parsed is not None and parsed.root == stage.root and parsed.name == next_stage:
            attempts.append(parsed.attempt)
    return (max(attempts) + 1) if attempts else 1


def _existing_child(conn, parent_id: str) -> Optional[str]:
    """Return the immutable successor of a stage, including archived cards.

    A workflow stage is allowed to create exactly one successor for its whole
    lifetime. Archiving that successor is an operator decision and must never
    cause a dispatcher tick or a late worker to recreate it.
    """
    row = conn.execute(
        "SELECT DISTINCT t.id FROM tasks t "
        "LEFT JOIN task_links l ON t.id = l.child_id "
        "WHERE l.parent_id = ? "
        "OR instr(t.body, 'source_task_id: ' || ? || char(10)) > 0 "
        "ORDER BY t.created_at DESC LIMIT 1",
        (parent_id, parent_id),
    ).fetchone()
    return str(row["id"]) if row else None


def _active_idempotency(conn, key: str) -> Optional[str]:
    row = conn.execute(
        "SELECT id FROM tasks WHERE idempotency_key = ? "
        "ORDER BY created_at DESC LIMIT 1",
        (key,),
    ).fetchone()
    return str(row["id"]) if row else None


DECISION = re.compile(r"(?im)^\s*decision\s*:\s*(approve|reject)\s*$")
SOURCE_TASK = re.compile(r"(?m)^source_task_id:\s*(t_[0-9a-f]+)\s*$")


def _source_task_id(body: str) -> Optional[str]:
    match = SOURCE_TASK.search(body or "")
    return match.group(1) if match else None


def _human_decision(conn, task_id: str, result: str = "") -> tuple[Optional[str], str]:
    """Return the latest durable, exact human decision for a review gate."""
    reviewed = conn.execute(
        "SELECT 1 FROM task_events WHERE task_id = ? AND kind = 'review_requested' "
        "LIMIT 1",
        (task_id,),
    ).fetchone()
    if not reviewed:
        return None, ""
    comments = conn.execute(
        "SELECT body FROM task_comments WHERE task_id = ? ORDER BY id DESC",
        (task_id,),
    ).fetchall()
    for row in comments:
        text = str(row["body"] or "").strip()
        match = DECISION.search(text)
        if match:
            return match.group(1).lower(), text
    text = (result or "").strip()
    match = DECISION.search(text)
    return (match.group(1).lower(), text) if match else (None, "")


def _create_next(
    conn,
    *,
    source_id: str,
    stage: Stage,
    next_stage: Optional[str],
    summary: str,
    board: Optional[str],
) -> Optional[str]:
    if next_stage is None:
        return None
    if next_stage not in ASSIGNEE:
        raise ValueError(f"Unknown RAD workflow stage: {next_stage}")
    existing = _existing_child(conn, source_id)
    if existing:
        child = _task(conn, existing)
        child_stage = _parse(child.title)
        if (
            child_stage is None
            or child_stage.root != stage.root
            or child_stage.name != next_stage
            or _source_task_id(child.body or "") != source_id
        ):
            actual = child_stage.name if child_stage is not None else "UNMARKED"
            raise RuntimeError(
                "RAD invariant violation: source "
                f"{source_id} already has immutable successor {existing} ({actual}); "
                f"cannot route it to {next_stage}."
            )
        return existing
    current = _task(conn, source_id)
    attempt = _attempt_for(conn, stage, next_stage)
    requirement = _root_requirement(conn, stage, current.body or "")
    bounded_summary = (summary or "").strip()[:MAX_HANDOFF]
    correlation_id = f"{stage.root}:{next_stage}:{attempt}"
    idempotency_key = f"radwf:{stage.root}:{source_id}:{next_stage}:{attempt}"
    existing_by_key = _active_idempotency(conn, idempotency_key)
    if existing_by_key:
        child = _task(conn, existing_by_key)
        child_stage = _parse(child.title)
        if (
            child_stage is None
            or child_stage.root != stage.root
            or child_stage.name != next_stage
            or _source_task_id(child.body or "") != source_id
        ):
            raise RuntimeError(
                "RAD invariant violation: idempotency key "
                f"{idempotency_key} belongs to incompatible task {existing_by_key}."
            )
        return existing_by_key
    root_task = kb.get_task(conn, stage.root)
    root_body = root_task.body if root_task else ""
    root_is_artifact_only = bool(re.search(
        r"execution_mode\s*[:=]\s*artifact-only", root_body or "", re.IGNORECASE
    ))
    execution_mode = (
        "knowledge-update" if next_stage == "KNOWLEDGE" else
        "artifact-only" if root_is_artifact_only else
        "source-change"
    )
    body = (
        "RAD_WORKFLOW_HANDOFF\n"
        f"controller_version: {CONTROLLER_VERSION}\n"
        f"root_task_id: {stage.root}\n"
        f"source_task_id: {source_id}\n"
        f"workflow_parent_id: {stage.root}\n"
        "task_id: __TASK_ID__\n"
        f"stage_id: {next_stage}\n"
        f"workflow_phase: {next_stage}\n"
        f"attempt: {attempt}\n\n"
        f"correlation_id: {correlation_id}\n"
        f"idempotency_key: {idempotency_key}\n"
        f"execution_mode: {execution_mode}\n\n"
        "نیازمندی اصلی:\n"
        f"{requirement}\n\n"
        "خلاصه ساختاریافته مرحله قبل:\n"
        f"{bounded_summary or 'بدون خلاصه'}"
    )
    child_id = kb.create_task(
        conn,
        title=_marked(stage, next_stage, attempt),
        body=body,
        assignee=(None if next_stage in HUMAN_STAGES else ASSIGNEE[next_stage]),
        # Native Hermes verifies kanban_complete.created_cards.  Human gates
        # deliberately have no dependency edge, so provenance must identify
        # the completing source task or Hermes rejects the claimed successor.
        created_by=source_id,
        workspace_kind="dir",
        workspace_path=PROJECT_PATH,
        priority=current.priority,
        # Human review cards are independent control-plane gates. Linking a
        # newly reopened review card to a still-running machine worker makes
        # Hermes demote it to todo until that worker finishes. Lineage is
        # already durable in source_task_id, root_task_id and idempotency_key;
        # dependency links are therefore reserved for machine successors.
        parents=() if next_stage in HUMAN_STAGES else (source_id,),
        skills=() if next_stage in HUMAN_STAGES else (ASSIGNEE[next_stage],),
        idempotency_key=idempotency_key,
        max_retries=2,
        goal_mode=False,
        initial_status="running",
        board=board,
    )
    # 2.3.2 hard invariant: Human gates must be human before any dispatch can see them.
    # Keep status lifecycle ownership with native Hermes review routing.
    # Only enforce identity fields before request_review; do not mutate status here.
    with kb.write_txn(conn):
        conn.execute(
            "UPDATE tasks SET body = replace(body, '__TASK_ID__', ?) WHERE id = ?",
            (child_id, child_id),
        )
    kb.notify_task_updated(conn, child_id, ("body",))
    if next_stage in HUMAN_STAGES:
        # Keep the gate in native review and deliberately do not add a task
        # dependency edge. See the parents comment above.
        ok = kb.request_review(conn, child_id, summary=summary, reviewer="human")
        if not ok:
            raise RuntimeError(f"Could not route human gate {child_id} to review")
    with kb.write_txn(conn):
        kb._append_event(
            conn,
            child_id,
            "radwf_stage_created",
            {
                "controller_version": CONTROLLER_VERSION,
                "source_task_id": source_id,
                "stage": next_stage,
                "assignee": ("human" if next_stage in HUMAN_STAGES else ASSIGNEE[next_stage]),
            },
        )
    return child_id


def _rename(conn, task_id: str, title: str) -> None:
    with kb.write_txn(conn):
        conn.execute("UPDATE tasks SET title = ? WHERE id = ?", (title, task_id))
    kb.notify_task_updated(conn, task_id, ("title",))


def _ensure_root_envelope(conn, task_id: str, stage: Stage, body: str) -> None:
    execution_mode = (
        "artifact-only"
        if re.search(r"execution_mode\s*[:=]\s*artifact-only", body or "", re.IGNORECASE)
        else "source-change"
    )
    envelope = (
        f"workflow_parent_id: {stage.root}\n"
        f"task_id: {task_id}\n"
        f"stage_id: {stage.name}\n"
        f"workflow_phase: {stage.name}\n"
        f"attempt: {stage.attempt}\n"
        f"correlation_id: {stage.root}:{stage.name}:{stage.attempt}\n"
        f"idempotency_key: radwf:{stage.root}:root:{stage.name}:{stage.attempt}\n"
        f"execution_mode: {execution_mode}\n\n"
    )
    if "workflow_parent_id:" not in (body or ""):
        with kb.write_txn(conn):
            conn.execute(
                "UPDATE tasks SET body = ?, workspace_kind = 'dir', "
                "workspace_path = ? WHERE id = ?",
                (envelope + (body or "").strip(), PROJECT_PATH, task_id),
            )
        kb.notify_task_updated(conn, task_id, ("body", "workspace_kind", "workspace_path"))


def _require_task_id(task_id: str) -> str:
    value = (task_id or "").strip()
    # Hermes passes the per-turn effective id to plugin handlers.  In Kanban
    # workers that value can be a session timestamp; the durable card id is
    # always HERMES_KANBAN_TASK and must be authoritative for routing.
    kanban_task = os.environ.get("HERMES_KANBAN_TASK", "").strip()
    if kanban_task.startswith("t_"):
        value = kanban_task
    if not value:
        raise ValueError("This tool must run inside a Hermes Kanban worker")
    return value


def _record_completion_ready(
    conn,
    *,
    task_id: str,
    stage: str,
    outcome: str,
    next_stage: Optional[str],
    created_card: Optional[str],
) -> None:
    """Persist controller authorization required by the native completion guard."""
    with kb.write_txn(conn):
        kb._append_event(
            conn,
            task_id,
            "radwf_completion_ready",
            {
                "controller_version": CONTROLLER_VERSION,
                "stage": stage,
                "outcome": outcome,
                "next_stage": next_stage,
                "created_card": created_card,
            },
        )


def _controller_complete(
    conn,
    *,
    task_id: str,
    stage: Stage,
    summary: str,
    created_card: Optional[str],
) -> None:
    """Commit a machine-stage completion from the controller itself.

    This removes the fragile second LLM step where the model had to remember a
    native ``kanban_complete`` call after routing.  If creation succeeded but
    completion failed, retry is safe: successor creation is idempotent and the
    same card is reused.
    """
    task = _task(conn, task_id)
    if task.status == "done":
        return
    result = (summary or "").strip() or f"{stage.name} completed by RAD controller"
    cards = [created_card] if created_card else None
    expected_run_id = None
    if os.environ.get("HERMES_KANBAN_TASK") == task_id:
        try:
            expected_run_id = int(os.environ.get("HERMES_KANBAN_RUN_ID") or "")
        except (TypeError, ValueError):
            expected_run_id = None
    ok = kb.complete_task(
        conn,
        task_id,
        result=result[:MAX_HANDOFF],
        summary=result[:MAX_HANDOFF],
        created_cards=cards,
        expected_run_id=expected_run_id,
    )
    if not ok:
        latest = kb.get_task(conn, task_id)
        if latest is None or latest.status != "done":
            raise RuntimeError(
                f"RAD controller could not complete {task_id} ({stage.name}); "
                f"status={getattr(latest, 'status', None)!r}"
            )
    with kb.write_txn(conn):
        kb._append_event(
            conn,
            task_id,
            "radwf_controller_completed",
            {
                "controller_version": CONTROLLER_VERSION,
                "stage": stage.name,
                "created_card": created_card,
            },
        )


def _latest_completion_ready(conn, task_id: str) -> Optional[dict[str, Any]]:
    row = conn.execute(
        "SELECT payload FROM task_events WHERE task_id = ? "
        "AND kind = 'radwf_completion_ready' ORDER BY id DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    if not row:
        return None
    raw = row["payload"]
    if isinstance(raw, dict):
        payload = raw
    else:
        try:
            payload = json.loads(raw or "{}")
        except (TypeError, json.JSONDecodeError):
            return None
    return payload if isinstance(payload, dict) else None


def _expected_successors(stage_name: str) -> set[Optional[str]]:
    if stage_name == "ANALYSIS":
        return {"HUMAN_ANALYSIS_APPROVAL"}
    return {next_stage for (name, _outcome), next_stage in ADVANCE.items() if name == stage_name}


def _completion_authorization(
    conn,
    task_id: str,
    stage: Stage,
) -> tuple[bool, str, Optional[str]]:
    """Verify that the controller, not the model, prepared this completion."""
    if stage.name in HUMAN_STAGES:
        return False, "human review gates are dashboard-only and cannot be completed by a model worker", None
    if stage.name not in MACHINE_STAGES:
        return False, f"unknown or non-machine RAD stage {stage.name}", None

    payload = _latest_completion_ready(conn, task_id)
    if not payload:
        required = (
            "rad_workflow_prepare_review"
            if stage.name == "ANALYSIS"
            else "rad_workflow_advance"
        )
        return False, f"{stage.name} has no controller completion authorization; call {required} first", None
    if str(payload.get("controller_version") or "") != CONTROLLER_VERSION:
        required = (
            "rad_workflow_prepare_review"
            if stage.name == "ANALYSIS"
            else "rad_workflow_advance"
        )
        return False, f"stale controller authorization; call {required} again under controller {CONTROLLER_VERSION}", None
    if str(payload.get("stage") or "") != stage.name:
        return False, "controller authorization belongs to a different stage", None

    next_stage = payload.get("next_stage")
    expected = _expected_successors(stage.name)
    if next_stage not in expected:
        return False, f"controller authorized invalid successor {next_stage!r} for {stage.name}", None

    created_card = payload.get("created_card")
    if next_stage is None:
        if stage.name != "KNOWLEDGE":
            return False, f"only KNOWLEDGE may complete without a successor, got {stage.name}", None
        return True, "", None

    if not isinstance(created_card, str) or not created_card.startswith("t_"):
        return False, f"controller authorization is missing the {next_stage} card id", None
    child = kb.get_task(conn, created_card)
    if child is None:
        return False, f"authorized successor {created_card} no longer exists", None
    child_stage = _parse(child.title)
    if child_stage is None or child_stage.root != stage.root or child_stage.name != next_stage:
        return False, f"authorized successor {created_card} is not {next_stage} for root {stage.root}", None
    if _source_task_id(child.body or "") != task_id:
        return False, f"authorized successor {created_card} is not linked to source {task_id}", None
    return True, "", created_card


def _normalized_created_cards(args: dict[str, Any]) -> list[str]:
    value = args.get("created_cards")
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _effective_worker_task_id(task_id: str = "") -> str:
    env_task = os.environ.get("HERMES_KANBAN_TASK", "").strip()
    if env_task.startswith("t_"):
        return env_task
    value = str(task_id or "").strip()
    return value if value.startswith("t_") else ""


def _flatten_string_values(value: Any) -> list[str]:
    """Collect string tool arguments for control-plane path/command screening."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        items: list[str] = []
        for nested in value.values():
            items.extend(_flatten_string_values(nested))
        return items
    if isinstance(value, (list, tuple, set)):
        items = []
        for nested in value:
            items.extend(_flatten_string_values(nested))
        return items
    return []


def _control_plane_violation(tool_name: str, args: dict[str, Any]) -> Optional[str]:
    """Block worker-side escape hatches into Hermes' own control plane.

    The workflow controller must be the only writer of Kanban lineage.  A
    terminal/file tool calling the Hermes CLI or touching ~/.hermes would
    bypass pre_tool_call checks on the native Kanban tool itself.
    """
    if tool_name == "process":
        return "process is disabled for RAD workers; background/interactive subprocesses can bypass workflow guards"
    if tool_name == "terminal":
        if bool(args.get("background")) or bool(args.get("pty")):
            return "background or PTY terminal sessions are disabled for RAD workers"
    haystack = "\n".join(_flatten_string_values(args)).lower().replace("\\", "/")
    for marker in CONTROL_PLANE_MARKERS:
        if marker.lower() in haystack:
            return f"tool arguments reference protected Hermes control-plane marker {marker!r}"
    return None


def workflow_pre_tool_guard(
    tool_name: str,
    args: Optional[dict] = None,
    task_id: str = "",
    *,
    profile_name: str = "",
    **_: Any,
) -> Optional[dict[str, str]]:
    """Fail closed on any tool call that can bypass the RAD controller.

    Prompts describe the desired order, but this hook enforces it at runtime.
    Hermes supports blocking from ``pre_tool_call``; a blocked native tool does
    not mutate the Kanban task and the model receives the corrective message.
    """
    args = args if isinstance(args, dict) else {}
    current_id = _effective_worker_task_id(task_id)
    if not current_id:
        return None

    guarded = (
        tool_name == "kanban_complete"
        or tool_name == "kanban_list"
        or tool_name in DIRECT_BYPASS_TOOLS
        or tool_name.startswith("rad_workflow_")
        or tool_name in {"rad_rag_search", "rad_rag_read"}
        or tool_name in {"kanban_show", "kanban_comment", "kanban_block"}
        or tool_name in CONTROL_PLANE_IO_TOOLS
    )
    if not guarded:
        return None

    try:
        with kb.connect_closing(board=args.get("board")) as conn:
            task = kb.get_task(conn, current_id)
            if task is None:
                # A destructive lifecycle call must fail closed if the card
                # cannot be resolved; read-only unrelated tools may continue.
                if (
                    tool_name in {"kanban_complete", "kanban_block"}
                    or tool_name in DIRECT_BYPASS_TOOLS
                    or tool_name in CONTROL_PLANE_IO_TOOLS
                ):
                    return {
                        "action": "block",
                        "message": f"RAD guard cannot resolve current task {current_id}",
                    }
                return None

            stage = _parse(task.title)
            is_unmarked_analysis = (
                stage is None
                and str(getattr(task, "assignee", "") or "") == "rad-orchestrator"
                and profile_name in {"", "rad-orchestrator"}
            )
            if stage is None and is_unmarked_analysis:
                stage = Stage(current_id, "ANALYSIS", 1, task.title.strip())
            if stage is None:
                return None

            if str(getattr(task, "status", "") or "") == "done":
                return {
                    "action": "block",
                    "message": (
                        f"RAD task {current_id} ({stage.name}) is already done under controller "
                        f"{CONTROLLER_VERSION}. STOP immediately; no further tools are allowed from this worker."
                    ),
                }

            expected_profile = ASSIGNEE.get(stage.name)
            if stage.name in HUMAN_STAGES:
                if tool_name in {"kanban_show", "kanban_heartbeat"}:
                    return None
                return {
                    "action": "block",
                    "message": (
                        f"{stage.name} is a human-only review gate. No model lifecycle or workflow tool "
                        "may operate it; use the dashboard decision flow."
                    ),
                }

            if expected_profile and profile_name and profile_name != expected_profile:
                if tool_name == "kanban_block":
                    return None
                return {
                    "action": "block",
                    "message": (
                        f"RAD stage/profile mismatch: {stage.name} must run as {expected_profile}, "
                        f"not {profile_name}. Do not continue work; block the card as a capability mismatch."
                    ),
                }

            if tool_name in CONTROL_PLANE_IO_TOOLS:
                violation = _control_plane_violation(tool_name, args)
                if violation:
                    return {
                        "action": "block",
                        "message": f"RAD control-plane protection blocked {tool_name}: {violation}.",
                    }

            explicit_target = str(args.get("task_id") or "").strip()
            if tool_name in {"kanban_show", "kanban_comment"} and explicit_target and explicit_target != current_id:
                return {
                    "action": "block",
                    "message": "RAD workers may read/comment only their current Kanban card; use the handoff for lineage evidence.",
                }

            if tool_name == "kanban_list":
                return {
                    "action": "block",
                    "message": "RAD workers may not browse the board or prior tasks; use only the current card handoff.",
                }

            if tool_name in DIRECT_BYPASS_TOOLS:
                return {
                    "action": "block",
                    "message": f"{tool_name} bypasses the RAD controller and is forbidden for {stage.name}.",
                }

            if tool_name == "rad_workflow_prepare_review":
                if stage.name != "ANALYSIS" or profile_name != "rad-orchestrator":
                    return {"action": "block", "message": "rad_workflow_prepare_review is valid only for rad-orchestrator ANALYSIS."}
                return None

            if tool_name == "rad_workflow_advance":
                if stage.name == "ANALYSIS" or stage.name in HUMAN_STAGES or stage.name not in MACHINE_STAGES:
                    return {"action": "block", "message": f"rad_workflow_advance is not valid for {stage.name}."}
                return None

            if tool_name == "rad_workflow_token_ledger":
                if stage.name != "TECH_DOC" or profile_name != "rad-docs":
                    return {"action": "block", "message": "rad_workflow_token_ledger is valid only for TECH_DOC/rad-docs."}
                return None

            if tool_name in {"rad_rag_search", "rad_rag_read"}:
                if stage.name != "ANALYSIS" or profile_name != "rad-orchestrator":
                    return {"action": "block", "message": f"{tool_name} is restricted to rad-orchestrator ANALYSIS."}
                return None

            if tool_name == "kanban_complete":
                return {
                    "action": "block",
                    "message": (
                        "RAD machine-card completion is controller-owned in v2.3.2. "
                        "Call rad_workflow_prepare_review for ANALYSIS or rad_workflow_advance "
                        "for other machine stages. Those tools route and complete the current "
                        "card themselves. If the controller tool already returned completed=true, STOP."
                    ),
                }

            return None
    except Exception as exc:
        LOG.exception("RAD pre-tool guard failed for %s", tool_name)
        if (
            tool_name in {"kanban_complete", "kanban_block"}
            or tool_name in DIRECT_BYPASS_TOOLS
            or tool_name in CONTROL_PLANE_IO_TOOLS
        ):
            return {
                "action": "block",
                "message": f"RAD safety guard could not verify {tool_name}: {type(exc).__name__}. No lifecycle/control-plane mutation was allowed.",
            }
        return None


def prepare_review(params: dict, **kwargs) -> str:
    """Create HUMAN_ANALYSIS_APPROVAL and commit ANALYSIS in one controller call."""
    task_id = _require_task_id(kwargs.get("task_id", ""))
    summary = str(params.get("summary") or "").strip()
    board = kwargs.get("board")
    with kb.connect_closing(board=board) as conn:
        task = _task(conn, task_id)
        if task.status == "archived":
            raise ValueError("Archived tasks cannot create workflow successors")
        if bool(getattr(task, "goal_mode", False)):
            raise ValueError("RAD workflow forbids goal_mode; create the task with goal_mode=false")
        stage = _parse(task.title)
        if stage is None:
            stage = Stage(task_id, "ANALYSIS", 1, task.title.strip())
            _rename(conn, task_id, _marked(stage, "ANALYSIS", 1))
        _ensure_root_envelope(conn, task_id, stage, task.body or "")
        if stage.name != "ANALYSIS":
            raise ValueError(f"prepare_review only accepts ANALYSIS, got {stage.name}")
        gate = _create_next(
            conn,
            source_id=task_id,
            stage=stage,
            next_stage="HUMAN_ANALYSIS_APPROVAL",
            summary=summary,
            board=board,
        )
        _record_completion_ready(
            conn,
            task_id=task_id,
            stage=stage.name,
            outcome="review",
            next_stage="HUMAN_ANALYSIS_APPROVAL",
            created_card=gate,
        )
        _controller_complete(
            conn, task_id=task_id, stage=stage, summary=summary, created_card=gate
        )
    return _json({
        "ok": True,
        "completed": True,
        "controller_version": CONTROLLER_VERSION,
        "task_id": task_id,
        "stage": stage.name,
        "gate_task_id": gate,
        "next_action": "STOP. ANALYSIS is done; human review is on the independent gate.",
        "summary": summary[:MAX_HANDOFF],
    })


def advance(params: dict, **kwargs) -> str:
    """Route and commit one machine stage idempotently through the controller."""
    task_id = _require_task_id(kwargs.get("task_id", ""))
    outcome = str(params.get("outcome") or "pass").strip().lower()
    summary = str(params.get("summary") or "").strip()
    board = kwargs.get("board")
    with kb.connect_closing(board=board) as conn:
        task = _task(conn, task_id)
        if task.status == "archived":
            raise ValueError("Archived tasks cannot create workflow successors")
        stage = _parse(task.title)
        if stage is None:
            raise ValueError("Task has no RADWF stage marker")
        if stage.name == "ANALYSIS":
            raise ValueError("ANALYSIS must use rad_workflow_prepare_review")
        if stage.name in HUMAN_STAGES:
            raise ValueError("Human gates advance only from an explicit dashboard decision")
        key = (stage.name, outcome)
        if key not in ADVANCE:
            allowed = sorted(o for s, o in ADVANCE if s == stage.name)
            raise ValueError(
                f"Outcome {outcome!r} is invalid for {stage.name}; allowed={allowed}"
            )
        next_stage = ADVANCE[key]
        child = _create_next(
            conn,
            source_id=task_id,
            stage=stage,
            next_stage=next_stage,
            summary=summary,
            board=board,
        )
        _record_completion_ready(
            conn,
            task_id=task_id,
            stage=stage.name,
            outcome=outcome,
            next_stage=next_stage,
            created_card=child,
        )
        _controller_complete(
            conn, task_id=task_id, stage=stage, summary=summary, created_card=child
        )
    return _json({
        "ok": True,
        "completed": True,
        "controller_version": CONTROLLER_VERSION,
        "task_id": task_id,
        "stage": stage.name,
        "outcome": outcome,
        "next_stage": next_stage,
        "created_card": child,
        "next_action": "STOP. The controller routed and completed this machine card.",
    })


def token_ledger(params: dict, **kwargs) -> str:
    """Return a verified token ledger for the current workflow tree."""
    task_id = _require_task_id(kwargs.get("task_id", ""))
    board = kwargs.get("board")
    with kb.connect_closing(board=board) as conn:
        task = _task(conn, task_id)
        stage = _parse(task.title)
        root_id = stage.root if stage else task_id
        # Human gates are deliberately independent review cards (no blocking
        # parent link), so a pure link-tree query silently omitted their runs.
        # Include every RADWF card carrying this root marker, while retaining
        # the root itself for legacy/unmarked records.
        rows = conn.execute(
            "SELECT r.*, t.title FROM task_runs r JOIN tasks t ON t.id = r.task_id "
            "WHERE t.id = ? OR t.title LIKE ? ORDER BY r.id",
            (root_id, f"[RADWF root={root_id} %"),
        ).fetchall()
    ledger = []
    verified = True
    log_cache: dict[str, list[str]] = {}
    for row in rows:
        try:
            metadata = json.loads(row["metadata"] or "{}")
        except Exception:
            metadata = {}
        session = str(metadata.get("worker_session_id") or "").strip()
        profile = str(row["profile"] or "").strip()
        total = 0
        calls = 0
        if session and profile:
            log_path = Path(os.path.expanduser("~")) / ".hermes" / "profiles" / profile / "logs" / "agent.log"
            key = str(log_path)
            if key not in log_cache:
                try:
                    with log_path.open("r", encoding="utf-8", errors="replace") as stream:
                        log_cache[key] = stream.readlines()
                except OSError:
                    log_cache[key] = []
            pattern = re.compile(
                rf"\[{re.escape(session)}\].*agent\.conversation_loop: API call #[^:]+:.*"
                rf"\bin=(\d+)\s+out=(\d+)\s+total=(\d+)"
            )
            for line in log_cache[key]:
                match = pattern.search(line)
                if match:
                    calls += 1
                    total += int(match.group(3))
        row_verified = bool(session and profile and calls > 0)
        verified = verified and row_verified
        ledger.append({
            "run_id": int(row["id"]),
            "task_id": row["task_id"],
            "profile": profile,
            "worker_session_id": session or None,
            "api_calls": calls,
            "total_tokens": total,
            "token_status": "verified" if row_verified else "unavailable",
        })
    return _json({
        "ok": True,
        "workflow_parent_id": root_id,
        "token_status": "verified" if verified else "unavailable",
        "rows": ledger,
        "total_tokens": sum(item["total_tokens"] for item in ledger),
    })


def _previous_handoff_summary(body: str) -> str:
    marker = "خلاصه ساختاریافته مرحله قبل:"
    text = str(body or "")
    if marker not in text:
        return ""
    return text.rsplit(marker, 1)[-1].strip()[:3000]


def on_dispatch_tick(board: Optional[str] = None, **_: Any) -> None:
    """Advance approved human gates from one serialized dispatcher path."""
    try:
        with kb.connect_closing(board=board) as conn:
            # Human gates are control-plane cards, never model work. Repair
            # stale/legacy rows before the dispatcher enumerates ready work so
            # they cannot fall back to rad-orchestrator (or any real profile).
            human_rows = conn.execute(
                "SELECT id, title, body, status, assignee, skills FROM tasks "
                "WHERE status IN ('todo','ready','running','review','blocked') "
                "AND title LIKE '[RADWF %'"
            ).fetchall()
            for human_row in human_rows:
                human_stage = _parse(human_row["title"])
                if human_stage is None or human_stage.name not in HUMAN_STAGES:
                    continue
                human_id = str(human_row["id"])
                status = str(human_row["status"] or "")
                source_id = _source_task_id(human_row["body"] or "")
                if source_id:
                    source = kb.get_task(conn, source_id)
                    if source is None or source.status != "done":
                        # Never let a human gate outrun the producer that created it.
                        continue

                # A HUMAN_* card is control-plane state, never model work.  If any
                # stale/multi-dispatcher race moved it out of review, recover it
                # before normal ready-task enumeration. `force=True` safely clears
                # an accidental live claim; the model guard prevents that stale
                # worker from mutating the gate afterwards.
                decision, _decision_evidence = _human_decision(conn, human_id, "")
                # Dashboard approval briefly reopens review -> ready before completing it.
                # Never fight that legitimate human transition by forcing it back to review.
                if decision is not None and status == "ready":
                    continue

                original_status = status
                original_assignee = str(human_row["assignee"] or "")
                original_skills = str(human_row["skills"] or "")
                changed = original_assignee != "human" or original_skills not in {"", "[]"}

                if status in {"todo", "blocked"}:
                    with kb.write_txn(conn):
                        conn.execute(
                            "UPDATE tasks SET status='ready', assignee='human', skills='[]', "
                            "claim_lock=NULL, claim_expires=NULL, worker_pid=NULL WHERE id=?",
                            (human_id,),
                        )
                    status = "ready"
                    changed = True

                if status in {"ready", "running"}:
                    review_result = kb.request_review(
                        conn,
                        human_id,
                        summary="RAD human-only gate recovery",
                        reviewer="human",
                        force=True,
                        with_reason=True,
                    )
                    if isinstance(review_result, tuple):
                        ok, reason = review_result
                    else:
                        ok, reason = bool(review_result), None
                    if not ok:
                        LOG.error("Could not recover human gate %s to review: %s", human_id, reason)
                        continue
                    changed = True

                if changed:
                    with kb.write_txn(conn):
                        conn.execute(
                            "UPDATE tasks SET assignee='human', skills='[]' WHERE id=?",
                            (human_id,),
                        )
                        kb._append_event(
                            conn,
                            human_id,
                            "radwf_human_gate_repaired",
                            {
                                "controller_version": CONTROLLER_VERSION,
                                "from_status": original_status,
                                "recovered_to_review": original_status != "review",
                            },
                        )
            rows = conn.execute(
                "SELECT id, title, body, result FROM tasks "
                "WHERE status='done' AND title LIKE '[RADWF %'"
            ).fetchall()
            for row in rows:
                try:
                    stage = _parse(row["title"])
                    if stage is None or stage.name not in HUMAN_STAGES:
                        continue
                    root = kb.get_task(conn, stage.root)
                    if root is None or root.status == "archived":
                        continue
                    routed = conn.execute(
                        "SELECT 1 FROM task_events WHERE task_id = ? "
                        "AND kind = 'radwf_decision_routed' LIMIT 1",
                        (row["id"],),
                    ).fetchone()
                    if routed:
                        continue
                    decision, evidence = _human_decision(
                        conn, row["id"], row["result"] or ""
                    )
                    if decision is None:
                        continue
                    source_id = _source_task_id(row["body"] or "")
                    if source_id:
                        source = kb.get_task(conn, source_id)
                        if source is None or source.status != "done":
                            # Human decisions may arrive while the producer is
                            # still closing. Release only after durable source
                            # completion so a gate can never outrun its worker.
                            continue
                    next_stage = (
                        HUMAN_GATES[stage.name]
                        if decision == "approve"
                        else REJECT_TARGET[stage.name]
                    )
                    LOG.warning(
    "RADWF DEBUG route: stage=%s decision=%s next_stage=%s human_stage=%s assignee=%s HUMAN_STAGES=%s",
    stage.name,
    decision,
    next_stage,
    next_stage in HUMAN_STAGES,
    ("human" if next_stage in HUMAN_STAGES else ASSIGNEE[next_stage]),
    sorted(HUMAN_STAGES),
)
                    prior = _previous_handoff_summary(row["body"] or "")
                    routed_summary = f"Human decision: {decision}. {evidence}"
                    if prior:
                        routed_summary += f"\nApproved handoff context:\n{prior}"
                    child = _create_next(
                        conn,
                        source_id=row["id"],
                        stage=stage,
                        next_stage=next_stage,
                        summary=routed_summary[:MAX_HANDOFF],
                        board=board,
                    )
                    with kb.write_txn(conn):
                        kb._append_event(
                            conn,
                            row["id"],
                            "radwf_decision_routed",
                            {
                                "controller_version": CONTROLLER_VERSION,
                                "decision": decision,
                                "created_card": child,
                            },
                        )
                except Exception:
                    # One malformed/legacy gate must not prevent the dispatcher
                    # from routing every other valid human decision on the board.
                    LOG.exception(
                        "Failed to route RAD human gate %s", row["id"]
                    )
    except Exception:
        LOG.exception("Failed to promote approved RAD review gates")


def register(ctx):
    """Register the minimum tool surface for the active RAD profile."""
    profile_name = str(getattr(ctx, "profile_name", "") or "").strip()

    def pre_tool_call(tool_name: str, args: dict, task_id: str, **kwargs: Any):
        return workflow_pre_tool_guard(
            tool_name,
            args,
            task_id,
            profile_name=profile_name,
            **kwargs,
        )

    # The runtime guard is load-bearing. Prompts can guide ordering, but only a
    # pre_tool_call veto can stop native kanban_complete before it mutates DB.
    ctx.register_hook("pre_tool_call", pre_tool_call)

    if profile_name == "rad-orchestrator":
        ctx.register_tool(
            name="rad_rag_search",
            # Custom toolset names are validated before plugins register in the
            # current Hermes startup order. Keep workflow tools in kanban.
            toolset="kanban",
            schema={
                "name": "rad_rag_search",
                "description": "ANALYSIS-only read-only search of approved RAD OpenViking resources. Call once before rad_workflow_prepare_review.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 5},
                    },
                    "required": ["query"],
                },
            },
            handler=rag_search,
        )
        ctx.register_tool(
            name="rad_rag_read",
            toolset="kanban",
            schema={
                "name": "rad_rag_read",
                "description": "ANALYSIS-only exact read of a URI returned by rad_rag_search.",
                "parameters": {
                    "type": "object",
                    "properties": {"uri": {"type": "string"}},
                    "required": ["uri"],
                },
            },
            handler=rag_read,
        )
        ctx.register_tool(
            name="rad_workflow_prepare_review",
            toolset="kanban",
            schema={
                "name": "rad_workflow_prepare_review",
                "description": (
                    "MANDATORY ANALYSIS commit. Creates the single HUMAN_ANALYSIS_APPROVAL review card and completes ANALYSIS in the same controller call. After completed=true, stop; do not call kanban_complete."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"summary": {"type": "string"}},
                    "required": ["summary"],
                },
            },
            handler=prepare_review,
        )
        # Only the gateway/orchestrator dispatcher promotes human decisions.
        ctx.register_hook("on_kanban_dispatch_tick", on_dispatch_tick)
        return

    if profile_name in WORKFLOW_PROFILES:
        ctx.register_tool(
            name="rad_workflow_advance",
            toolset="kanban",
            schema={
                "name": "rad_workflow_advance",
                "description": (
                    "MANDATORY machine-stage commit. Creates/validates the single allowed successor (or no successor for terminal KNOWLEDGE) and completes the current machine card in the same controller call. After completed=true, stop; do not call kanban_complete."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "outcome": {"type": "string", "enum": ["pass", "fail"]},
                        "summary": {"type": "string"},
                    },
                    "required": ["outcome", "summary"],
                },
            },
            handler=advance,
        )
        if profile_name == "rad-docs":
            ctx.register_tool(
                name="rad_workflow_token_ledger",
                toolset="kanban",
                schema={
                    "name": "rad_workflow_token_ledger",
                    "description": "TECH_DOC-only verified token ledger for this workflow root.",
                    "parameters": {"type": "object", "properties": {}},
                },
                handler=token_ledger,
            )

