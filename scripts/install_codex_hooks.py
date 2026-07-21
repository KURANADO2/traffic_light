#!/usr/bin/env python3
"""Install project-level traffic-light hooks for Codex CLI."""

from __future__ import annotations

import json
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOOKS_PATH = PROJECT_ROOT / ".codex" / "hooks.json"
EXAMPLE_PATH = PROJECT_ROOT / "codex-hooks.example.json"
SCRIPT_MARKER = str(PROJECT_ROOT / "scripts" / "agent_traffic_light.py")
PROJECT_ROOT_PLACEHOLDER = "__PROJECT_ROOT__"


def is_traffic_light_group(group: object) -> bool:
    """Return whether a hook group belongs to this project."""
    if not isinstance(group, dict):
        return False

    hooks = group.get("hooks")
    if not isinstance(hooks, list):
        return False

    return any(
        isinstance(hook, dict) and SCRIPT_MARKER in str(hook.get("command", ""))
        for hook in hooks
    )


def replace_project_root(value: object) -> object:
    """Replace template placeholders with this checkout's absolute path."""
    if isinstance(value, str):
        return value.replace(PROJECT_ROOT_PLACEHOLDER, str(PROJECT_ROOT))
    if isinstance(value, list):
        return [replace_project_root(item) for item in value]
    if isinstance(value, dict):
        return {key: replace_project_root(item) for key, item in value.items()}
    return value


def load_existing_hooks() -> dict[str, object]:
    """Load the existing Codex hooks file or return an empty settings object."""
    if not HOOKS_PATH.exists():
        return {}
    return json.loads(HOOKS_PATH.read_text(encoding="utf-8"))


def main() -> None:
    """Merge the example hooks into this repository's Codex hooks file."""
    settings = load_existing_hooks()
    example = replace_project_root(json.loads(EXAMPLE_PATH.read_text(encoding="utf-8")))

    installed_hooks = settings.setdefault("hooks", {})
    for event, new_groups in example["hooks"].items():
        existing_groups = installed_hooks.setdefault(event, [])
        installed_hooks[event] = [
            group for group in existing_groups if not is_traffic_light_group(group)
        ] + new_groups

    HOOKS_PATH.parent.mkdir(parents=True, exist_ok=True)
    if HOOKS_PATH.exists():
        backup_path = HOOKS_PATH.with_suffix(".json.traffic-light-backup")
        backup_path.write_text(HOOKS_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    else:
        backup_path = None

    HOOKS_PATH.write_text(
        json.dumps(settings, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print(f"Installed Codex traffic-light hooks in {HOOKS_PATH}")
    if backup_path is not None:
        print(f"Backup written to {backup_path}")
    print("Restart Codex CLI or open a new session, then approve the new hooks if prompted.")


if __name__ == "__main__":
    main()
