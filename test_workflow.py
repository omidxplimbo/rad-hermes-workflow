from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_cli import kanban_db as kb


PLUGIN = Path(__file__).parent / "plugin" / "__init__.py"
SPEC = importlib.util.spec_from_file_location("rad_workflow_test", PLUGIN)
radwf = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
sys.modules[SPEC.name] = radwf
SPEC.loader.exec_module(radwf)


class WorkflowContractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "kanban.db"
        self.previous_home = os.environ.get("HERMES_HOME")
        os.environ["HERMES_HOME"] = self.tmp.name
        os.environ["HERMES_KANBAN_DB"] = str(self.db)
        os.environ.pop("HERMES_KANBAN_TASK", None)
        kb._INITIALIZED_PATHS.discard(str(self.db.resolve()))

    def tearDown(self):
        os.environ.pop("HERMES_KANBAN_DB", None)
        os.environ.pop("HERMES_KANBAN_TASK", None)
        if self.previous_home is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = self.previous_home
        self.tmp.cleanup()

    def _create(self, title="Workflow smoke", assignee="rad-orchestrator"):
        with kb.connect_closing() as conn:
            return kb.create_task(
                conn,
                title=title,
                body="requirement",
                assignee=assignee,
                workspace_kind="dir",
                workspace_path=radwf.PROJECT_PATH,
            )

    def _task(self, task_id):
        with kb.connect_closing() as conn:
            return kb.get_task(conn, task_id)

    def _children(self, task_id):
        with kb.connect_closing() as conn:
            return conn.execute(
                "SELECT DISTINCT t.* FROM tasks t "
                "LEFT JOIN task_links l ON l.child_id=t.id "
                "WHERE l.parent_id=? OR t.body LIKE ? "
                "ORDER BY t.created_at, t.id",
                (task_id, f"%source_task_id: {task_id}%"),
            ).fetchall()

    def _only_child(self, task_id, stage):
        children = self._children(task_id)
        self.assertEqual(1, len(children), (task_id, [c["title"] for c in children]))
        self.assertIn(f"stage={stage}", children[0]["title"])
        if stage.startswith("HUMAN_"):
            self.assertEqual("[]", children[0]["skills"])
        else:
            self.assertEqual(json.dumps([radwf.ASSIGNEE[stage]]), children[0]["skills"])
        return children[0]["id"]

    def _complete(self, task_id, result="ok", created_cards=None):
        with kb.connect_closing() as conn:
            self.assertTrue(
                kb.complete_task(
                    conn,
                    task_id,
                    result=result,
                    summary=result,
                    created_cards=created_cards,
                    fire_lifecycle_hook=False,
                ),
                (task_id, kb.get_task(conn, task_id).status),
            )

    def _advance(self, task_id, outcome, expected_stage):
        payload = json.loads(
            radwf.advance(
                {"outcome": outcome, "summary": f"{outcome} handoff"},
                task_id=task_id,
            )
        )
        self.assertTrue(payload["completed"])
        self.assertEqual("done", self._task(task_id).status)
        self.assertEqual(expected_stage, payload["next_stage"])
        child = payload["created_card"]
        if expected_stage is not None:
            self.assertEqual(child, self._only_child(task_id, expected_stage))
        if child:
            child_task = self._task(child)
            expected_status = (
                "review" if expected_stage in radwf.HUMAN_STAGES else "ready"
            )
            self.assertEqual(expected_status, child_task.status)
        return child

    def _decide(self, gate_id, decision):
        with kb.connect_closing() as conn:
            self.assertEqual("review", kb.get_task(conn, gate_id).status)
            kb.add_comment(conn, gate_id, "human", f"decision: {decision}")
            self.assertTrue(kb.reopen_review_task(conn, gate_id))
            reopened = kb.get_task(conn, gate_id)
            self.assertEqual("ready", reopened.status)
            self.assertEqual("human", reopened.assignee)
        self._complete(gate_id, f"decision: {decision}")
        radwf.on_dispatch_tick()
        radwf.on_dispatch_tick()
        for child in self._children(gate_id):
            parsed = radwf._parse(child["title"])
            if parsed is None:
                continue
            expected_status = (
                "review" if parsed.name in radwf.HUMAN_STAGES else "ready"
            )
            self.assertEqual(expected_status, self._task(child["id"]).status)

    def _guard(self, task_id, tool_name, args=None, profile="rad-orchestrator"):
        old = os.environ.get("HERMES_KANBAN_TASK")
        os.environ["HERMES_KANBAN_TASK"] = task_id
        try:
            return radwf.workflow_pre_tool_guard(
                tool_name, args or {}, task_id, profile_name=profile
            )
        finally:
            if old is None:
                os.environ.pop("HERMES_KANBAN_TASK", None)
            else:
                os.environ["HERMES_KANBAN_TASK"] = old

    def _analysis_gate(self):
        root = self._create()
        payload = json.loads(radwf.prepare_review({"summary": "analysis"}, task_id=root))
        gate = payload["gate_task_id"]
        self.assertTrue(payload["completed"])
        self.assertEqual("done", self._task(root).status)
        self.assertEqual(gate, self._only_child(root, "HUMAN_ANALYSIS_APPROVAL"))
        self.assertEqual("review", self._task(gate).status)
        self.assertEqual("human", self._task(gate).assignee)
        return root, gate

    def _workflow_tasks(self, root):
        with kb.connect_closing() as conn:
            return conn.execute(
                "SELECT * FROM tasks WHERE id=? OR title LIKE ? ORDER BY created_at, id",
                (root, f"[RADWF root={root} %"),
            ).fetchall()

    def test_full_happy_path_and_debug_loop(self):
        root, analysis_gate = self._analysis_gate()
        self._decide(analysis_gate, "approve")
        dev1 = self._only_child(analysis_gate, "DEV")
        test1 = self._advance(dev1, "pass", "TEST")
        debug = self._advance(test1, "fail", "DEBUG")
        test2 = self._advance(debug, "pass", "TEST")
        critic = self._advance(test2, "pass", "CRITIC")
        tech_doc = self._advance(critic, "pass", "TECH_DOC")
        code_gate = self._advance(tech_doc, "pass", "HUMAN_CODE_APPROVAL")
        self.assertEqual("review", self._task(code_gate).status)
        self._decide(code_gate, "approve")
        finalizer = self._only_child(code_gate, "FINALIZER")
        product_docs = self._advance(finalizer, "pass", "PRODUCT_DOCS")
        docs_gate = self._advance(product_docs, "pass", "HUMAN_DOCS_REVIEW")
        self._decide(docs_gate, "approve")
        manual_gate = self._only_child(docs_gate, "HUMAN_MANUAL_TEST")
        self.assertEqual("review", self._task(manual_gate).status)
        self._decide(manual_gate, "approve")
        project_docs = self._only_child(manual_gate, "PROJECT_DOCS")
        knowledge = self._advance(project_docs, "pass", "KNOWLEDGE")
        terminal = self._advance(knowledge, "pass", None)
        self.assertIsNone(terminal)
        self.assertEqual("done", self._task(knowledge).status)
        self.assertEqual(15, len(self._workflow_tasks(root)))

    def test_prepare_review_completes_analysis_before_human_decision(self):
        root = self._create()
        payload = json.loads(radwf.prepare_review({"summary": "analysis"}, task_id=root))
        gate = payload["gate_task_id"]
        self.assertTrue(payload["completed"])
        self.assertEqual("done", self._task(root).status)
        self.assertEqual("review", self._task(gate).status)
        self._decide(gate, "approve")
        self._only_child(gate, "DEV")


    def test_dispatch_tick_recovers_running_human_gate_to_review(self):
        root = self._create(title="root human recovery")
        self._complete(root, "source done")
        with kb.connect_closing() as conn:
            gate = kb.create_task(
                conn,
                title=f"[RADWF root={root} stage=HUMAN_MANUAL_TEST attempt=1] recovery",
                body=(
                    "RAD_WORKFLOW_HANDOFF\n"
                    f"root_task_id: {root}\n"
                    f"source_task_id: {root}\n"
                    "stage_id: HUMAN_MANUAL_TEST\n"
                ),
                assignee="human",
                workspace_kind="dir",
                workspace_path=radwf.PROJECT_PATH,
                skills=(),
                initial_status="running",
            )
            with kb.write_txn(conn):
                conn.execute(
                    "UPDATE tasks SET claim_lock='legacy-claim', worker_pid=999999, skills=? WHERE id=?",
                    (json.dumps(["rad-orchestrator"]), gate),
                )
        radwf.on_dispatch_tick()
        repaired = self._task(gate)
        self.assertEqual("review", repaired.status)
        self.assertEqual("human", repaired.assignee)
        self.assertEqual([], repaired.skills)

    def test_downstream_handoff_strips_root_analysis_envelope(self):
        root = self._create(title="root envelope strip")
        payload = json.loads(radwf.prepare_review({"summary": "analysis"}, task_id=root))
        gate = payload["gate_task_id"]
        self.assertEqual("done", self._task(root).status)
        self._decide(gate, "approve")
        dev = self._only_child(gate, "DEV")
        body = self._task(dev).body or ""
        self.assertIn("stage_id: DEV", body)
        self.assertNotIn("stage_id: ANALYSIS", body)
        self.assertEqual(1, body.count("stage_id:"))

    def test_dispatch_tick_repairs_legacy_human_gate_assignee(self):
        root = self._create()
        self._complete(root, "source complete")
        gate = self._create(
            title=f"[RADWF root={root} stage=HUMAN_MANUAL_TEST attempt=1] legacy",
            assignee="rad-orchestrator",
        )
        with kb.connect_closing() as conn:
            conn.execute(
                "UPDATE tasks SET status='review', skills=? WHERE id=?",
                (json.dumps(["rad-orchestrator"]), gate),
            )
        radwf.on_dispatch_tick()
        repaired = self._task(gate)
        self.assertEqual("review", repaired.status)
        self.assertEqual("human", repaired.assignee)
        self.assertEqual([], repaired.skills)

    def test_all_human_reject_routes(self):
        cases = {
            "HUMAN_ANALYSIS_APPROVAL": "ANALYSIS",
            "HUMAN_CODE_APPROVAL": "DEV",
            "HUMAN_DOCS_REVIEW": "PRODUCT_DOCS",
            "HUMAN_MANUAL_TEST": "DEV",
        }
        for gate_stage, target in cases.items():
            with self.subTest(gate_stage=gate_stage):
                root = self._create(title=f"root {gate_stage}")
                self._complete(root, "root ready")
                gate = self._create(
                    title=f"[RADWF root={root} stage={gate_stage} attempt=1] reject",
                    assignee="human",
                )
                with kb.connect_closing() as conn:
                    self.assertTrue(kb.request_review(conn, gate, summary="review", reviewer="human"))
                    kb.add_comment(conn, gate, "human", "decision: reject")
                self._complete(gate, "decision: reject")
                radwf.on_dispatch_tick()
                self._only_child(gate, target)

    def test_ambiguous_approval_never_advances(self):
        _, gate = self._analysis_gate()
        with kb.connect_closing() as conn:
            kb.add_comment(conn, gate, "human", "awaiting approval from owner")
        self._complete(gate, "approval is pending")
        radwf.on_dispatch_tick()
        self.assertEqual([], self._children(gate))
        with kb.connect_closing() as conn:
            kb.add_comment(conn, gate, "human", "decision: approve")
        radwf.on_dispatch_tick()
        self._only_child(gate, "DEV")

    def test_archived_workflow_never_resurrects(self):
        root, gate = self._analysis_gate()
        with kb.connect_closing() as conn:
            kb.add_comment(conn, gate, "human", "decision: approve")
        self._complete(gate, "decision: approve")
        with kb.connect_closing() as conn:
            self.assertTrue(kb.archive_task(conn, root))
        radwf.on_dispatch_tick()
        self.assertEqual([], self._children(gate))

    def test_archived_successor_is_not_recreated(self):
        _, gate = self._analysis_gate()
        self._decide(gate, "approve")
        dev = self._only_child(gate, "DEV")
        with kb.connect_closing() as conn:
            self.assertTrue(kb.archive_task(conn, dev))
        radwf.on_dispatch_tick()
        self.assertEqual([dev], [row["id"] for row in self._children(gate)])

    def test_machine_transition_is_idempotent(self):
        root = self._create()
        with kb.connect_closing() as conn:
            task = kb.get_task(conn, root)
            stage = radwf.Stage(root, "DEV", 1, task.title)
            radwf._rename(conn, root, radwf._marked(stage, "DEV", 1))
        first = json.loads(radwf.advance({"outcome": "pass", "summary": "one"}, task_id=root))
        second = json.loads(radwf.advance({"outcome": "pass", "summary": "two"}, task_id=root))
        self.assertEqual(first["created_card"], second["created_card"])

    def test_human_gate_transition_is_idempotent_without_dependency_link(self):
        root = self._create()
        first = json.loads(radwf.prepare_review({"summary": "one"}, task_id=root))
        second = json.loads(radwf.prepare_review({"summary": "two"}, task_id=root))
        self.assertEqual(first["gate_task_id"], second["gate_task_id"])
        gate = self._task(first["gate_task_id"])
        self.assertEqual("review", gate.status)
        self.assertEqual("human", gate.assignee)

    def test_attempt_is_per_stage_and_increments_only_on_retry(self):
        root, analysis_gate = self._analysis_gate()
        self._decide(analysis_gate, "approve")
        dev1 = self._only_child(analysis_gate, "DEV")
        self.assertIn("stage=DEV attempt=1", self._task(dev1).title)
        test1 = self._advance(dev1, "pass", "TEST")
        self.assertIn("stage=TEST attempt=1", self._task(test1).title)
        debug1 = self._advance(test1, "fail", "DEBUG")
        self.assertIn("stage=DEBUG attempt=1", self._task(debug1).title)
        test2 = self._advance(debug1, "pass", "TEST")
        self.assertIn("stage=TEST attempt=2", self._task(test2).title)

    def test_illegal_stage_advance_is_rejected(self):
        root, gate = self._analysis_gate()
        with self.assertRaisesRegex(ValueError, "ANALYSIS must use"):
            radwf.advance({"outcome": "pass", "summary": "illegal"}, task_id=root)
        with self.assertRaisesRegex(ValueError, "Human gates advance only"):
            radwf.advance({"outcome": "pass", "summary": "illegal"}, task_id=gate)

    def test_archived_worker_cannot_create_a_successor(self):
        root = self._create()
        with kb.connect_closing() as conn:
            task = kb.get_task(conn, root)
            stage = radwf.Stage(root, "DEV", 1, task.title)
            radwf._rename(conn, root, radwf._marked(stage, "DEV", 1))
            self.assertTrue(kb.archive_task(conn, root))
        with self.assertRaisesRegex(ValueError, "Archived tasks"):
            radwf.advance({"outcome": "pass", "summary": "late worker"}, task_id=root)

    def test_profile_specific_tools_and_hooks_are_registered(self):
        class Context:
            def __init__(self, profile_name):
                self.profile_name = profile_name
                self.tools = []
                self.hooks = []

            def register_tool(self, **kwargs):
                self.tools.append(kwargs["name"])

            def register_hook(self, name, handler):
                self.hooks.append(name)

        expected = {
            "rad-orchestrator": {
                "rad_rag_search",
                "rad_rag_read",
                "rad_workflow_prepare_review",
            },
            "rad-developer": {"rad_workflow_advance"},
            "rad-tester": {"rad_workflow_advance"},
            "rad-debugger": {"rad_workflow_advance"},
            "rad-critic": {"rad_workflow_advance"},
            "rad-docs": {"rad_workflow_advance", "rad_workflow_token_ledger"},
            "rad-finalizer": {"rad_workflow_advance"},
            "rad-product-docs": {"rad_workflow_advance"},
            "rad-project-docs": {"rad_workflow_advance"},
            "rad-knowledge": {"rad_workflow_advance"},
        }
        for profile, tools in expected.items():
            with self.subTest(profile=profile):
                ctx = Context(profile)
                radwf.register(ctx)
                self.assertEqual(tools, set(ctx.tools))
                hooks = ["pre_tool_call"]
                if profile == "rad-orchestrator":
                    hooks.append("on_kanban_dispatch_tick")
                self.assertEqual(hooks, ctx.hooks)

    def test_native_completion_is_always_blocked_for_rad_machine_cards(self):
        root = self._create()
        blocked = self._guard(
            root, "kanban_complete", {"summary": "premature"}, profile="rad-orchestrator"
        )
        self.assertEqual("block", blocked["action"])
        self.assertIn("controller-owned", blocked["message"])
        payload = json.loads(radwf.prepare_review({"summary": "analysis"}, task_id=root))
        self.assertTrue(payload["completed"])
        blocked_after = self._guard(
            root, "kanban_complete", {"summary": "duplicate"}, profile="rad-orchestrator"
        )
        self.assertEqual("block", blocked_after["action"])
        self.assertIn("STOP", blocked_after["message"])

    def test_machine_advance_routes_and_completes_in_one_call(self):
        root = self._create(assignee="rad-developer")
        with kb.connect_closing() as conn:
            task = kb.get_task(conn, root)
            stage = radwf.Stage(root, "DEV", 1, task.title)
            radwf._rename(conn, root, radwf._marked(stage, "DEV", 1))
        payload = json.loads(
            radwf.advance({"outcome": "pass", "summary": "dev done"}, task_id=root)
        )
        self.assertTrue(payload["completed"])
        self.assertEqual("done", self._task(root).status)
        self.assertEqual("TEST", payload["next_stage"])
        self.assertEqual(payload["created_card"], self._only_child(root, "TEST"))

    def test_terminal_knowledge_advance_completes_without_successor(self):
        root = self._create(assignee="rad-knowledge")
        with kb.connect_closing() as conn:
            task = kb.get_task(conn, root)
            stage = radwf.Stage(root, "KNOWLEDGE", 1, task.title)
            radwf._rename(conn, root, radwf._marked(stage, "KNOWLEDGE", 1))
        payload = json.loads(
            radwf.advance({"outcome": "pass", "summary": "knowledge no_change"}, task_id=root)
        )
        self.assertTrue(payload["completed"])
        self.assertIsNone(payload["created_card"])
        self.assertIsNone(payload["next_stage"])
        self.assertEqual("done", self._task(root).status)


    def test_direct_kanban_bypass_tools_are_blocked(self):
        root = self._create()
        for tool in ("kanban_create", "kanban_request_review", "kanban_link"):
            with self.subTest(tool=tool):
                blocked = self._guard(root, tool, {}, profile="rad-orchestrator")
                self.assertEqual("block", blocked["action"])
                self.assertIn("bypasses", blocked["message"])

    def test_human_gate_cannot_be_completed_by_model_profile(self):
        root = self._create()
        payload = json.loads(radwf.prepare_review({"summary": "analysis"}, task_id=root))
        gate = payload["gate_task_id"]
        blocked = self._guard(
            gate,
            "kanban_complete",
            {"summary": "model should not do this"},
            profile="rad-orchestrator",
        )
        self.assertEqual("block", blocked["action"])
        self.assertIn("human-only", blocked["message"])

    def test_wrong_profile_cannot_advance_stage(self):
        root = self._create(assignee="rad-developer")
        with kb.connect_closing() as conn:
            task = kb.get_task(conn, root)
            stage = radwf.Stage(root, "DEV", 1, task.title)
            radwf._rename(conn, root, radwf._marked(stage, "DEV", 1))
        blocked = self._guard(
            root,
            "rad_workflow_advance",
            {"outcome": "pass", "summary": "wrong owner"},
            profile="rad-tester",
        )
        self.assertEqual("block", blocked["action"])
        self.assertIn("stage/profile mismatch", blocked["message"])

    def test_human_gate_successor_is_claimable_by_native_hermes_completion(self):
        root = self._create()
        payload = json.loads(radwf.prepare_review({"summary": "analysis"}, task_id=root))
        gate = payload["gate_task_id"]
        gate_task = self._task(gate)
        # Human gates have no dependency link by design, so created_by must
        # identify the source card for Hermes created_cards verification.
        self.assertEqual(root, gate_task.created_by)
        self.assertEqual("done", self._task(root).status)

    def test_idempotency_key_collision_with_incompatible_task_is_rejected(self):
        root = self._create(assignee="rad-developer")
        with kb.connect_closing() as conn:
            task = kb.get_task(conn, root)
            stage = radwf.Stage(root, "DEV", 1, task.title)
            radwf._rename(conn, root, radwf._marked(stage, "DEV", 1))
            collision_key = f"radwf:{root}:{root}:TEST:1"
            kb.create_task(
                conn,
                title="unrelated collision",
                body="not a workflow successor",
                assignee="rad-tester",
                idempotency_key=collision_key,
                workspace_kind="dir",
                workspace_path=radwf.PROJECT_PATH,
            )
        with self.assertRaisesRegex(RuntimeError, "idempotency key"):
            radwf.advance({"outcome": "pass", "summary": "must fail closed"}, task_id=root)

    def test_conflicting_second_transition_is_rejected(self):
        root = self._create(assignee="rad-tester")
        with kb.connect_closing() as conn:
            task = kb.get_task(conn, root)
            stage = radwf.Stage(root, "TEST", 1, task.title)
            radwf._rename(conn, root, radwf._marked(stage, "TEST", 1))
        first = json.loads(radwf.advance({"outcome": "pass", "summary": "pass"}, task_id=root))
        self.assertEqual("CRITIC", first["next_stage"])
        with self.assertRaisesRegex(RuntimeError, "immutable successor"):
            radwf.advance({"outcome": "fail", "summary": "conflict"}, task_id=root)

    def test_created_cards_must_be_exactly_the_controller_successor(self):
        root = self._create()
        payload = json.loads(radwf.prepare_review({"summary": "analysis"}, task_id=root))
        gate = payload["gate_task_id"]
        extra = self._create(title="unrelated", assignee="rad-developer")
        blocked = self._guard(
            root,
            "kanban_complete",
            {"summary": "bad claim", "created_cards": [gate, extra]},
            profile="rad-orchestrator",
        )
        self.assertEqual("block", blocked["action"])
        self.assertIn("already done under controller", blocked["message"])

    def test_unmarked_orchestrator_root_is_guarded_without_profile_name(self):
        root = self._create()
        blocked = self._guard(
            root,
            "kanban_complete",
            {"summary": "premature"},
            profile="",
        )
        self.assertEqual("block", blocked["action"])
        self.assertIn("rad_workflow_prepare_review", blocked["message"])

    def test_terminal_cannot_call_hermes_kanban_cli(self):
        root = self._create(assignee="rad-developer")
        with kb.connect_closing() as conn:
            task = kb.get_task(conn, root)
            stage = radwf.Stage(root, "DEV", 1, task.title)
            radwf._rename(conn, root, radwf._marked(stage, "DEV", 1))
        blocked = self._guard(
            root,
            "terminal",
            {"command": f"hermes kanban complete {root}"},
            profile="rad-developer",
        )
        self.assertEqual("block", blocked["action"])
        self.assertIn("control-plane", blocked["message"])

    def test_terminal_cannot_import_kanban_db_directly(self):
        root = self._create(assignee="rad-tester")
        with kb.connect_closing() as conn:
            task = kb.get_task(conn, root)
            stage = radwf.Stage(root, "TEST", 1, task.title)
            radwf._rename(conn, root, radwf._marked(stage, "TEST", 1))
        blocked = self._guard(
            root,
            "terminal",
            {"command": "python -c 'from hermes_cli.kanban_db import complete_task'"},
            profile="rad-tester",
        )
        self.assertEqual("block", blocked["action"])

    def test_background_terminal_and_process_are_blocked(self):
        root = self._create(assignee="rad-debugger")
        with kb.connect_closing() as conn:
            task = kb.get_task(conn, root)
            stage = radwf.Stage(root, "DEBUG", 1, task.title)
            radwf._rename(conn, root, radwf._marked(stage, "DEBUG", 1))
        background = self._guard(
            root,
            "terminal",
            {"command": "php -l app/Foo.php", "background": True},
            profile="rad-debugger",
        )
        self.assertEqual("block", background["action"])
        process = self._guard(
            root,
            "process",
            {"action": "write", "data": "hermes kanban complete"},
            profile="rad-debugger",
        )
        self.assertEqual("block", process["action"])

    def test_legitimate_project_terminal_command_is_allowed(self):
        root = self._create(assignee="rad-tester")
        with kb.connect_closing() as conn:
            task = kb.get_task(conn, root)
            stage = radwf.Stage(root, "TEST", 1, task.title)
            radwf._rename(conn, root, radwf._marked(stage, "TEST", 1))
        allowed = self._guard(
            root,
            "terminal",
            {"command": "php -l app/Http/Controllers/ExampleController.php"},
            profile="rad-tester",
        )
        self.assertIsNone(allowed)

    def test_file_tools_cannot_touch_hermes_control_plane(self):
        root = self._create(assignee="rad-developer")
        with kb.connect_closing() as conn:
            task = kb.get_task(conn, root)
            stage = radwf.Stage(root, "DEV", 1, task.title)
            radwf._rename(conn, root, radwf._marked(stage, "DEV", 1))
        blocked = self._guard(
            root,
            "write_file",
            {"path": "~/.hermes/profiles/rad-orchestrator/config.yaml", "content": "x"},
            profile="rad-developer",
        )
        self.assertEqual("block", blocked["action"])
        allowed = self._guard(
            root,
            "read_file",
            {"path": "/Users/limbohunt/Documents/Rad-CMS/Rad/app/Http/Kernel.php"},
            profile="rad-developer",
        )
        self.assertIsNone(allowed)


    def test_all_profiles_use_safe_hermes_iteration_budget(self):
        import yaml
        root = Path(__file__).parent
        for config_path in (root / "configs").glob("rad-*.yaml"):
            config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
            value = config.get("agent", {}).get("max_turns")
            self.assertGreaterEqual(int(value), 500, config_path.name)
            self.assertTrue(config.get("tool_loop_guardrails", {}).get("hard_stop_enabled"), config_path.name)

    def test_finalizer_noop_fast_path_regression(self):
        root = Path(__file__).parent
        contract = (
            (root / "profiles" / "rad-finalizer-SOUL.md").read_text(encoding="utf-8")
            + "\n"
            + (root / "profiles" / "rad-finalizer-SKILL.md").read_text(encoding="utf-8")
        ).casefold()
        for marker in ("**", "__", "`", "~"):
            contract = contract.replace(marker, "")
        self.assertIn("no-op fast path", contract)
        self.assertTrue(
            "do not open source files" in contract or "do not inspect source files" in contract
        )
        self.assertIn("rad_workflow_advance", contract)
        self.assertIn("do not call kanban_complete", contract)

    def test_project_docs_and_knowledge_have_bounded_fast_paths(self):
        root = Path(__file__).parent
        project = (root / "profiles" / "rad-project-docs-SKILL.md").read_text(encoding="utf-8").casefold()
        knowledge = (root / "profiles" / "rad-knowledge-SKILL.md").read_text(encoding="utf-8").casefold()
        self.assertIn("no-change fast path", project)
        self.assertIn("do not search the repository", project)
        self.assertIn("completed=true", project)
        self.assertIn("bounded dedupe/sync", knowledge)
        self.assertIn("no reusable candidate", knowledge)
        self.assertIn("completed=true", knowledge)

    def test_human_repair_is_quiet_when_gate_is_already_correct(self):
        root = self._create()
        payload = json.loads(radwf.prepare_review({"summary": "analysis"}, task_id=root))
        gate = payload["gate_task_id"]
        with kb.connect_closing() as conn:
            before = conn.execute(
                "SELECT count(*) AS n FROM task_events WHERE task_id=? AND kind='radwf_human_gate_repaired'",
                (gate,),
            ).fetchone()["n"]
        radwf.on_dispatch_tick()
        radwf.on_dispatch_tick()
        with kb.connect_closing() as conn:
            after = conn.execute(
                "SELECT count(*) AS n FROM task_events WHERE task_id=? AND kind='radwf_human_gate_repaired'",
                (gate,),
            ).fetchone()["n"]
        self.assertEqual(before, after)

    def test_dashboard_decision_ready_gate_is_not_forced_back_to_review(self):
        root, gate = self._analysis_gate()
        with kb.connect_closing() as conn:
            kb.add_comment(conn, gate, "human", "decision: approve")
            self.assertTrue(kb.reopen_review_task(conn, gate))
        self.assertEqual("ready", self._task(gate).status)
        radwf.on_dispatch_tick()
        self.assertEqual("ready", self._task(gate).status)

    def test_completed_machine_card_blocks_post_completion_tools(self):
        root = self._create(assignee="rad-developer")
        with kb.connect_closing() as conn:
            task = kb.get_task(conn, root)
            stage = radwf.Stage(root, "DEV", 1, task.title)
            radwf._rename(conn, root, radwf._marked(stage, "DEV", 1))
        radwf.advance({"outcome": "pass", "summary": "done"}, task_id=root)
        blocked = self._guard(
            root,
            "write_file",
            {"path": "/Users/limbohunt/Documents/Rad-CMS/Rad/after-done.txt", "content": "no"},
            profile="rad-developer",
        )
        self.assertEqual("block", blocked["action"])
        self.assertIn("already done", blocked["message"])

    def test_controller_completion_event_is_recorded(self):
        root = self._create(assignee="rad-developer")
        with kb.connect_closing() as conn:
            task = kb.get_task(conn, root)
            stage = radwf.Stage(root, "DEV", 1, task.title)
            radwf._rename(conn, root, radwf._marked(stage, "DEV", 1))
        radwf.advance({"outcome": "pass", "summary": "done"}, task_id=root)
        with kb.connect_closing() as conn:
            event = conn.execute(
                "SELECT payload FROM task_events WHERE task_id=? AND kind='radwf_controller_completed' ORDER BY id DESC LIMIT 1",
                (root,),
            ).fetchone()
        self.assertIsNotNone(event)

    def test_rag_search_returns_only_scoped_resources(self):
        response = {
            "result": {
                "resources": [
                    {
                        "uri": "viking://resources/rad-cms/standards/.overview.md",
                        "level": 1,
                        "score": 0.9,
                        "abstract": "approved",
                    },
                    {
                        "uri": "viking://user/default/memories/cases/old-task.md",
                        "level": 2,
                        "score": 0.99,
                        "abstract": "must be filtered",
                    },
                ]
            }
        }
        with patch.object(radwf, "_ov_json", return_value=response) as call:
            result = json.loads(radwf.rag_search({"query": "standards", "limit": 5}))
        self.assertEqual(2, call.call_count)
        self.assertEqual(1, len(result["results"]))
        self.assertTrue(result["results"][0]["uri"].startswith(radwf.OV_SCOPE))

    def test_rag_read_rejects_memory_and_foreign_uris(self):
        for uri in (
            "viking://user/default/memories/cases/old-task.md",
            "viking://resources/other-project/file.md",
        ):
            with self.subTest(uri=uri), self.assertRaisesRegex(ValueError, "restricted"):
                radwf.rag_read({"uri": uri})


if __name__ == "__main__":
    unittest.main(verbosity=1)
