#!/usr/bin/env python3
"""Regression tests for traffic-light state and session handling."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import agent_traffic_light as traffic_light


class CodexStateTest(unittest.TestCase):
    """Verify Codex task completion and process-exit state transitions."""

    def test_stop_becomes_idle(self) -> None:
        """A completed Codex turn must show the idle yellow light."""
        self.assertEqual(
            "idle", traffic_light.state_for_codex_hook({"hook_event_name": "Stop"})
        )

    def test_session_message_preserves_owner(self) -> None:
        """A session-aware update must retain its session and owner identity."""
        payload = json.dumps(
            {"state": "working", "session_id": "session-1", "owner_pid": 123}
        ).encode("ascii")
        self.assertEqual(
            ("working", "session-1", 123),
            traffic_light.decode_state_message(payload),
        )

    def test_full_codex_uuid_message_fits_socket_buffer(self) -> None:
        """A typical Codex UUID update must fit the daemon receive buffer."""
        payload = json.dumps(
            {
                "state": "working",
                "session_id": "019bf123-4567-789a-bcde-f0123456789a",
                "owner_pid": 12345,
            },
            separators=(",", ":"),
        ).encode("ascii")
        self.assertLessEqual(len(payload), 512)

    def test_no_live_sessions_becomes_off(self) -> None:
        """Removing the final Codex session must turn all lights off."""
        self.assertEqual("off", traffic_light.aggregate_session_state({}))

    def test_multiple_sessions_use_highest_priority(self) -> None:
        """A waiting or working session must outrank an idle session."""
        sessions = {
            "idle": traffic_light.SessionState(101, "idle"),
            "working": traffic_light.SessionState(102, "working"),
        }
        self.assertEqual("working", traffic_light.aggregate_session_state(sessions))
        sessions["waiting"] = traffic_light.SessionState(103, "waiting")
        self.assertEqual("waiting", traffic_light.aggregate_session_state(sessions))

    @patch("agent_traffic_light.os.kill", side_effect=ProcessLookupError)
    def test_exited_owner_is_not_live(self, kill: object) -> None:
        """A missing Codex owner process must be treated as an ended session."""
        self.assertFalse(traffic_light.process_exists(123))

    @patch("agent_traffic_light.process_exists", return_value=False)
    def test_exited_final_session_is_removed(self, exists: object) -> None:
        """An exited final owner must leave an aggregate off state."""
        sessions = {"session-1": traffic_light.SessionState(123, "working")}
        self.assertTrue(traffic_light.remove_stale_sessions(sessions))
        self.assertEqual({}, sessions)
        self.assertEqual("off", traffic_light.aggregate_session_state(sessions))


if __name__ == "__main__":
    unittest.main()
