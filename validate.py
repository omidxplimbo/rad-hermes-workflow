from __future__ import annotations

import argparse
import hashlib
import importlib.util
import re
import sys
from pathlib import Path

import yaml


PROFILES = (
    "rad-orchestrator",
    "rad-developer",
    "rad-tester",
    "rad-debugger",
    "rad-critic",
    "rad-docs",
    "rad-finalizer",
    "rad-product-docs",
    "rad-project-docs",
    "rad-knowledge",
)
PROJECT_ROOT = "/Users/limbohunt/Documents/Rad-CMS/Rad"
EXPECTED_MODEL = "stealth/ox-alpha"
EXPECTED_PROVIDER = "openrouter"
EXPECTED_BASE_URL = "https://openrouter.ai/api/v1"
EXPECTED_TOOLS = {
    "rad-orchestrator": ["kanban"],
    "rad-developer": ["kanban", "terminal", "file"],
    "rad-tester": ["kanban", "terminal", "file"],
    "rad-debugger": ["kanban", "terminal", "file"],
    "rad-critic": ["kanban", "file"],
    "rad-docs": ["kanban", "file"],
    "rad-finalizer": ["kanban", "file"],
    "rad-product-docs": ["kanban", "file"],
    "rad-project-docs": ["kanban", "file"],
    "rad-knowledge": ["kanban", "terminal"],
}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalized_config(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def safe_turn_budget(value) -> bool:
    try:
        return int(value) >= 500
    except (TypeError, ValueError):
        return False


def require(condition: bool, message: str, failures: list[str]) -> None:
    if not condition:
        failures.append(message)


def normalize_prompt(text: str) -> str:
    """Normalize harmless Markdown emphasis before contract assertions."""
    return re.sub(r"[*`~]+", "", text.casefold())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    source = Path(__file__).resolve().parent
    live_root = Path("/Users/limbohunt/.hermes")
    failures: list[str] = []
    secret_file = source / "secrets" / "openrouter.env"
    packaged_secrets = read_env(secret_file)
    packaged_api_key = packaged_secrets.get("OPENROUTER_API_KEY", "").strip()
    packaged_base_url = packaged_secrets.get("OPENROUTER_BASE_URL", "").strip()
    require(bool(packaged_api_key) and packaged_api_key.startswith("sk-or-v1-"), "packaged OPENROUTER_API_KEY missing", failures)
    require(packaged_base_url == EXPECTED_BASE_URL, "packaged OPENROUTER_BASE_URL mismatch", failures)

    plugin = source / "plugin" / "__init__.py"
    spec = importlib.util.spec_from_file_location("radwf_validation", plugin)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    manifest_path = source / "plugin" / "plugin.yaml"
    require(manifest_path.is_file(), "missing plugin manifest", failures)
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    require(manifest.get("name") == "rad-workflow", "plugin manifest name mismatch", failures)
    require(manifest.get("version") == "2.3.2", "plugin manifest version mismatch", failures)

    require(module.PROJECT_PATH == PROJECT_ROOT, "plugin project path mismatch", failures)
    require(module.CONTROLLER_VERSION == "2.3.2", "controller version mismatch", failures)
    require("HUMAN_ANALYSIS_APPROVAL" in module.HUMAN_STAGES, "analysis gate missing", failures)
    require(module.ADVANCE[("TEST", "fail")] == "DEBUG", "TEST fail route mismatch", failures)
    require(module.ADVANCE[("CRITIC", "fail")] == "DEV", "CRITIC reject route mismatch", failures)
    require(module.ADVANCE[("KNOWLEDGE", "pass")] is None, "terminal route mismatch", failures)
    require("terminal" in module.CONTROL_PLANE_IO_TOOLS, "terminal control-plane guard missing", failures)
    require("process" in module.CONTROL_PLANE_IO_TOOLS, "process control-plane guard missing", failures)
    require("hermes " in module.CONTROL_PLANE_MARKERS, "Hermes CLI bypass marker missing", failures)
    require("kanban.db" in module.CONTROL_PLANE_MARKERS, "Kanban DB bypass marker missing", failures)
    for stage in module.HUMAN_STAGES:
        require(module.ASSIGNEE[stage] == "human", f"human assignee mismatch: {stage}", failures)

    expected_plugin_tools = {
        "rad-orchestrator": {"rad_rag_search", "rad_rag_read", "rad_workflow_prepare_review"},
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

    class Context:
        def __init__(self, profile_name):
            self.profile_name = profile_name
            self.hooks = []
            self.tools = []

        def register_tool(self, **kwargs):
            self.tools.append(kwargs["name"])

        def register_hook(self, name, _handler):
            self.hooks.append(name)

    for profile in PROFILES:
        ctx = Context(profile)
        module.register(ctx)
        expected_hooks = ["pre_tool_call"]
        if profile == "rad-orchestrator":
            expected_hooks.append("on_kanban_dispatch_tick")
        require(ctx.hooks == expected_hooks, f"unexpected lifecycle hooks: {profile}", failures)
        require(set(ctx.tools) == expected_plugin_tools[profile], f"plugin tool surface mismatch: {profile}", failures)

    require(not (source / "skills" / "rad-common").exists(), "legacy canonical rad-common skills must not exist", failures)
    plugin_text = plugin.read_text(encoding="utf-8")
    require("created_by=source_id" in plugin_text, "human-gate provenance regression: created_by must be source task", failures)
    require("RAD human-only gate recovery" in plugin_text, "human-gate recovery guard missing", failures)
    require("_strip_root_envelope" in plugin_text, "root handoff metadata stripping missing", failures)
    require("radwf_completion_ready" in plugin_text, "completion authorization audit event missing", failures)
    require("radwf_controller_completed" in plugin_text, "controller-owned completion event missing", failures)
    require("_controller_complete" in plugin_text, "controller-owned completion helper missing", failures)
    require("CONTROL_PLANE_IO_TOOLS" in plugin_text, "control-plane IO guard missing", failures)

    for profile in PROFILES:
        config_path = source / "configs" / f"{profile}.yaml"
        soul_path = source / "profiles" / f"{profile}-SOUL.md"
        skill_path = source / "profiles" / f"{profile}-SKILL.md"
        require(config_path.is_file(), f"missing config: {profile}", failures)
        require(soul_path.is_file(), f"missing SOUL: {profile}", failures)
        require(skill_path.is_file(), f"missing skill: {profile}", failures)
        if not config_path.is_file():
            continue
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        require(config.get("_config_version") == 37, f"config schema mismatch: {profile}", failures)
        require(config.get("terminal", {}).get("cwd") == PROJECT_ROOT, f"cwd mismatch: {profile}", failures)
        require(config.get("toolsets") == EXPECTED_TOOLS[profile], f"toolsets mismatch: {profile}", failures)
        require("rad-workflow" in config.get("plugins", {}).get("enabled", []), f"plugin disabled: {profile}", failures)
        require("disabled_toolsets" not in config.get("tool_loop_guardrails", {}), f"misnested disabled_toolsets: {profile}", failures)
        require("custom_providers" not in config, f"legacy router remains: {profile}", failures)
        kanban = config.get("kanban", {})
        if profile == "rad-orchestrator":
            require(kanban.get("dispatch_in_gateway") is True, "orchestrator gateway dispatch must be true", failures)
            require(kanban.get("review_dispatch") is False, "human review dispatch must be false", failures)
            require(kanban.get("auto_decompose") is False, "auto decompose must be false", failures)
            require(config.get("memory", {}).get("memory_enabled") is False, "bidirectional memory must be disabled", failures)
        else:
            require(kanban.get("dispatch_in_gateway") is False, f"{profile} must not run an embedded dispatcher", failures)
            require(kanban.get("review_dispatch") is False, f"{profile} review dispatch must be false", failures)
            if profile != "rad-knowledge":
                require(config.get("memory", {}).get("memory_enabled") is False, f"worker RAG enabled: {profile}", failures)
        require(safe_turn_budget(config.get("agent", {}).get("max_turns")), f"machine iteration budget below Hermes default 500: {profile}", failures)
        require(config.get("tool_loop_guardrails", {}).get("hard_stop_enabled") is True, f"runtime loop hard-stop disabled: {profile}", failures)
        model = config.get("model", {})
        require(model.get("default") == EXPECTED_MODEL, f"model mismatch: {profile}", failures)
        require(model.get("provider") == EXPECTED_PROVIDER, f"model provider mismatch: {profile}", failures)
        require("base_url" not in model, f"OpenRouter native provider must not pin model.base_url: {profile}", failures)
        require("api_key" not in model, f"secret must not be stored in config.yaml: {profile}", failures)
        if profile == "rad-knowledge":
            deny = config.get("approvals", {}).get("deny", []) or []
            require(not any("find" in str(item).casefold() for item in deny), "rad-knowledge blocks required ov find", failures)

        prompt = normalize_prompt(soul_path.read_text(encoding="utf-8") + "\n" + skill_path.read_text(encoding="utf-8"))
        if profile == "rad-finalizer":
            require("no-op fast path" in prompt, "rad-finalizer no-op fast path missing", failures)
            require(
                "do not open source files" in prompt or "do not inspect source files" in prompt,
                "rad-finalizer fast path must forbid source inspection",
                failures,
            )
        if profile == "rad-project-docs":
            require("no-change fast path" in prompt, "PROJECT_DOCS no-change fast path missing", failures)
            require("do not search the repository" in prompt, "PROJECT_DOCS fast path must forbid rediscovery", failures)
        if profile == "rad-knowledge":
            require("bounded dedupe/sync" in prompt, "KNOWLEDGE bounded sync contract missing", failures)
            require("no reusable candidate" in prompt, "KNOWLEDGE no-change path missing", failures)
        if profile != "rad-orchestrator" or "rad_workflow_prepare_review" in prompt:
            require("do not call kanban_complete" in prompt, f"controller-owned completion instruction missing: {profile}", failures)
        for forbidden in ("codebase-memory", "9router", "goal mode", "rad_workflow_reject", "rad-rag"):
            require(forbidden not in prompt, f"legacy prompt token {forbidden!r}: {profile}", failures)

        if args.live:
            live_profile = live_root / "profiles" / profile
            live_config_path = live_profile / "config.yaml"
            require(live_config_path.is_file(), f"missing live config: {profile}", failures)
            if live_config_path.is_file():
                live_cfg = yaml.safe_load(live_config_path.read_text(encoding="utf-8")) or {}
                require(normalized_config(config_path) == normalized_config(live_config_path), f"live config drift: {profile}", failures)
            live_env = read_env(live_profile / ".env")
            require(live_env.get("OPENROUTER_API_KEY", "").strip() == packaged_api_key, f"live OPENROUTER_API_KEY missing/drift: {profile}", failures)
            require(live_env.get("OPENROUTER_BASE_URL", "").strip() == EXPECTED_BASE_URL, f"live OPENROUTER_BASE_URL missing/drift: {profile}", failures)
            require(digest(soul_path) == digest(live_profile / "SOUL.md"), f"live SOUL drift: {profile}", failures)
            require(digest(skill_path) == digest(live_profile / "skills" / profile / "SKILL.md"), f"live skill drift: {profile}", failures)
            require(not (live_profile / "skills" / "rad-common").exists(), f"legacy active skills remain: {profile}", failures)
            require(digest(plugin) == digest(live_profile / "plugins" / "rad-workflow" / "__init__.py"), f"live plugin drift: {profile}", failures)
            require(digest(manifest_path) == digest(live_profile / "plugins" / "rad-workflow" / "plugin.yaml"), f"live plugin manifest drift: {profile}", failures)

    if args.live:
        require(not (live_root / "profiles" / "human").exists(), "reserved human assignee collides with a real Hermes profile", failures)
        require(digest(plugin) == digest(live_root / "plugins" / "rad-workflow" / "__init__.py"), "global live plugin drift", failures)
        require(digest(manifest_path) == digest(live_root / "plugins" / "rad-workflow" / "plugin.yaml"), "global live plugin manifest drift", failures)

    if failures:
        for item in failures:
            print(f"FAIL: {item}")
        return 1
    print("RAD_WORKFLOW_VALIDATION_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
