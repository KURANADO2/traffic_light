#!/usr/bin/env python3
"""Backward-compatible Claude Code entrypoint for the shared bridge."""

from __future__ import annotations

import sys

from agent_traffic_light import main


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "hook":
        sys.argv.append("claude")
    raise SystemExit(main())
