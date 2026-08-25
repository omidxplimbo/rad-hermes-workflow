#!/bin/zsh
set -euo pipefail

# rad-workflow v2.3.2 deploys one canonical source, validates it, removes stale
# Python bytecode, validates the live copy, and restarts the real orchestrator
# gateway so a disk/runtime version split cannot survive deployment.
SOURCE_ROOT="${0:A:h}"
HERMES_ROOT="/Users/limbohunt/.hermes"
HERMES_AGENT_ROOT="$HERMES_ROOT/hermes-agent"
HERMES_PY="$HERMES_AGENT_ROOT/venv/bin/python"
PROJECT_ROOT="/Users/limbohunt/Documents/Rad-CMS/Rad"
ORCH_HOME="$HERMES_ROOT/profiles/rad-orchestrator"

if [[ -x "$HERMES_AGENT_ROOT/venv/bin/hermes" ]]; then
  HERMES_BIN="$HERMES_AGENT_ROOT/venv/bin/hermes"
elif command -v hermes >/dev/null 2>&1; then
  HERMES_BIN="$(command -v hermes)"
else
  print -u2 "Hermes CLI not found"
  exit 1
fi

profiles=(
  rad-orchestrator
  rad-developer
  rad-tester
  rad-debugger
  rad-critic
  rad-docs
  rad-finalizer
  rad-product-docs
  rad-project-docs
  rad-knowledge
)

[[ -d "$PROJECT_ROOT" ]] || { print -u2 "Missing project root: $PROJECT_ROOT"; exit 1; }
[[ -x "$HERMES_PY" ]] || { print -u2 "Missing Hermes Python: $HERMES_PY"; exit 1; }
[[ -f "$SOURCE_ROOT/plugin/__init__.py" ]] || { print -u2 "Missing workflow plugin"; exit 1; }

print "[1/6] Validate canonical workflow"
HERMES_HOME="/private/tmp/radwf-validation-home" "$HERMES_PY" "$SOURCE_ROOT/validate.py"
HERMES_HOME="/private/tmp/radwf-validation-home" "$HERMES_PY" "$SOURCE_ROOT/test_workflow.py"

print "[2/6] Install canonical plugin and profiles"
mkdir -p "$HERMES_ROOT/plugins/rad-workflow"
install -m 0644 "$SOURCE_ROOT/plugin/__init__.py" "$HERMES_ROOT/plugins/rad-workflow/__init__.py"
install -m 0644 "$SOURCE_ROOT/plugin/plugin.yaml" "$HERMES_ROOT/plugins/rad-workflow/plugin.yaml"
rm -rf "$HERMES_ROOT/plugins/rad-workflow/__pycache__"

for profile in "${profiles[@]}"; do
  profile_root="$HERMES_ROOT/profiles/$profile"
  quarantine="$profile_root/.rad-workflow-disabled"
  mkdir -p "$profile_root/skills/$profile" "$profile_root/plugins/rad-workflow" "$quarantine"

  if [[ -d "$profile_root/skills/rad-common" ]]; then
    stamp="$(date +%Y%m%d-%H%M%S)"
    mv "$profile_root/skills/rad-common" "$quarantine/rad-common-$stamp"
  fi

  # Non-secret model settings live in config.yaml. Hermes profile secrets are
  # scoped by HERMES_HOME and must live in each profile-local .env.
  install -m 0600 "$SOURCE_ROOT/configs/$profile.yaml" "$profile_root/config.yaml"

  "$HERMES_PY" - "$profile_root/.env" "$SOURCE_ROOT/secrets/openrouter.env" <<'PYENV'
from pathlib import Path
import sys

target = Path(sys.argv[1])
source = Path(sys.argv[2])
wanted = {}
for raw in source.read_text(encoding="utf-8").splitlines():
    line = raw.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, value = line.split("=", 1)
    wanted[key.strip()] = value.strip()

existing = target.read_text(encoding="utf-8").splitlines() if target.exists() else []
out = []
seen = set()
for raw in existing:
    stripped = raw.strip()
    if stripped and not stripped.startswith("#") and "=" in stripped:
        key = stripped.split("=", 1)[0].strip()
        if key in wanted:
            if key not in seen:
                out.append(f"{key}={wanted[key]}")
                seen.add(key)
            continue
    out.append(raw)
for key, value in wanted.items():
    if key not in seen:
        out.append(f"{key}={value}")

target.parent.mkdir(parents=True, exist_ok=True)
target.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
target.chmod(0o600)
PYENV
  install -m 0644 "$SOURCE_ROOT/profiles/$profile-SOUL.md" "$profile_root/SOUL.md"
  install -m 0644 "$SOURCE_ROOT/profiles/$profile-SKILL.md" "$profile_root/skills/$profile/SKILL.md"
  install -m 0644 "$SOURCE_ROOT/plugin/__init__.py" "$profile_root/plugins/rad-workflow/__init__.py"
  install -m 0644 "$SOURCE_ROOT/plugin/plugin.yaml" "$profile_root/plugins/rad-workflow/plugin.yaml"
  rm -rf "$profile_root/plugins/rad-workflow/__pycache__"
done

print "[3/6] Validate hashes/configs of live installation"
HERMES_HOME="$ORCH_HOME" "$HERMES_PY" "$SOURCE_ROOT/validate.py" --live

print "[4/6] Enforce single-dispatcher topology and reload runtime"
# Worker profiles are execution identities, not persistent dispatchers. Multiple
# gateway-embedded dispatchers against the shared Kanban DB create claim races,
# especially for HUMAN_* review cards. Stop/unload every worker profile gateway
# explicitly (important on launchd/KeepAlive), then restart only orchestrator.
for profile in "${profiles[@]}"; do
  [[ "$profile" == "rad-orchestrator" ]] && continue
  profile_home="$HERMES_ROOT/profiles/$profile"
  HERMES_HOME="$profile_home" "$HERMES_BIN" gateway stop >/dev/null 2>&1 || true
done
HERMES_HOME="$ORCH_HOME" "$HERMES_BIN" gateway restart
sleep 2

print "[5/6] Check single dispatcher and plugin discovery"
HERMES_HOME="$ORCH_HOME" "$HERMES_BIN" gateway status
plugin_output="$(HERMES_HOME="$ORCH_HOME" HERMES_PLUGINS_DEBUG=1 "$HERMES_BIN" plugins list 2>&1)"
print -- "$plugin_output"
if ! print -- "$plugin_output" | grep -q 'rad-workflow'; then
  print -u2 "rad-workflow was not discovered under the orchestrator profile after restart"
  exit 1
fi

print "[6/6] Final live validation"
HERMES_HOME="$ORCH_HOME" "$HERMES_PY" "$SOURCE_ROOT/validate.py" --live

print "RAD_WORKFLOW_DEPLOY_OK controller=2.3.2"
print "Next smoke invariant: controller-owned machine completion; max_turns >= 500; HUMAN_* remains human/review; all profiles use native OpenRouter stealth/ox-alpha with profile-local credentials."
