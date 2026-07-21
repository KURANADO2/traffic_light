#!/usr/bin/env python3
"""Install traffic-light hooks for Codex CLI."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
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


def codex_home() -> Path:
    """Return the Codex home directory used for global configuration."""
    return Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser()


def hooks_path(global_install: bool) -> Path:
    """Return the Codex hooks file path for the selected install scope."""
    if global_install:
        return codex_home() / "hooks.json"
    return PROJECT_ROOT / ".codex" / "hooks.json"


def load_existing_hooks(path: Path) -> dict[str, object]:
    """Load the existing Codex hooks file or return an empty settings object."""
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def parse_args() -> argparse.Namespace:
    """Parse the requested Codex hook installation scope."""
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument(
        "--global",
        dest="global_install",
        action="store_true",
        help="install hooks in $CODEX_HOME/hooks.json for all Codex projects",
    )
    scope.add_argument(
        "--project",
        dest="global_install",
        action="store_false",
        help="install hooks in this repository's .codex/hooks.json",
    )
    parser.set_defaults(global_install=False)
    return parser.parse_args()


def main() -> None:
    """Merge the example hooks into the selected Codex hooks file."""
    args = parse_args()
    path = hooks_path(args.global_install)
    settings = load_existing_hooks(path)
    example = replace_project_root(json.loads(EXAMPLE_PATH.read_text(encoding="utf-8")))

    installed_hooks = settings.setdefault("hooks", {})
    for event, new_groups in example["hooks"].items():
        existing_groups = installed_hooks.setdefault(event, [])
        installed_hooks[event] = [
            group for group in existing_groups if not is_traffic_light_group(group)
        ] + new_groups

    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup_path = path.with_suffix(".json.traffic-light-backup")
        backup_path.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    else:
        backup_path = None

    path.write_text(
        json.dumps(settings, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    scope_name = "global" if args.global_install else "project"
    print(f"Installed {scope_name} Codex traffic-light hooks in {path}")
    if backup_path is not None:
        print(f"Backup written to {backup_path}")
    print("Restart Codex CLI or open a new session, then approve the new hooks if prompted.")


if __name__ == "__main__":
    main()
