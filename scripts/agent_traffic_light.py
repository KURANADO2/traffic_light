#!/usr/bin/env python3
"""Send Claude Code or Codex CLI states to the ESP32 traffic light."""

from __future__ import annotations

import fcntl
import glob
import json
import os
import socket
import subprocess
import sys
import termios
import time
from dataclasses import dataclass
from pathlib import Path


SOCKET_PATH = Path(f"/tmp/agent-traffic-light-{os.getuid()}.sock")
LOCK_PATH = Path(f"/tmp/agent-traffic-light-{os.getuid()}.lock")
LOG_PATH = Path(f"/tmp/agent-traffic-light-{os.getuid()}.log")
VALID_AGENTS = {"auto", "claude", "codex"}
VALID_STATES = {"working", "waiting", "idle", "off", "test", "status"}


@dataclass(frozen=True)
class SessionState:
    """Track the owning Codex process and latest state for one session."""

    owner_pid: int
    state: str


def log(message: str) -> None:
    """Append a diagnostic message without writing to agent hook output."""
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        with LOG_PATH.open("a", encoding="utf-8") as log_file:
            log_file.write(f"{timestamp} {message}\n")
    except OSError:
        pass


def find_serial_port() -> str | None:
    """Return the configured ESP32 port or the first USB modem port."""
    for variable in (
        "TRAFFIC_LIGHT_PORT",
        "CODEX_TRAFFIC_LIGHT_PORT",
        "CLAUDE_TRAFFIC_LIGHT_PORT",
    ):
        configured_port = os.environ.get(variable)
        if configured_port:
            return configured_port if os.path.exists(configured_port) else None

    candidates = sorted(glob.glob("/dev/cu.usbmodem*"))
    return candidates[0] if candidates else None


def configure_serial(fd: int) -> None:
    """Configure an open file descriptor for 115200 baud raw serial I/O."""
    attributes = termios.tcgetattr(fd)
    attributes[0] = 0
    attributes[1] = 0
    attributes[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    attributes[3] = 0
    attributes[4] = termios.B115200
    attributes[5] = termios.B115200
    attributes[6][termios.VMIN] = 0
    attributes[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attributes)


def open_serial() -> int | None:
    """Open and configure the ESP32 serial port, returning None if absent."""
    port = find_serial_port()
    if port is None:
        return None

    try:
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        configure_serial(fd)
        os.set_blocking(fd, True)
        return fd
    except OSError as error:
        log(f"Failed to open serial port {port}: {error}")
        return None


def write_state(fd: int, state: str) -> bool:
    """Write one newline-delimited state command to the ESP32."""
    try:
        os.write(fd, f"{state}\n".encode("ascii"))
        termios.tcdrain(fd)
        return True
    except OSError:
        return False


def process_exists(pid: int) -> bool:
    """Return whether a process still exists without sending it a signal."""
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except ProcessLookupError:
        return False


def aggregate_session_state(sessions: dict[str, SessionState]) -> str:
    """Return the highest-priority visible state across live sessions."""
    states = {session.state for session in sessions.values()}
    for state in ("waiting", "working", "idle"):
        if state in states:
            return state
    return "off"


def remove_stale_sessions(sessions: dict[str, SessionState]) -> bool:
    """Remove sessions whose owning Codex process has exited."""
    stale_sessions = [
        session_id
        for session_id, session in sessions.items()
        if not process_exists(session.owner_pid)
    ]
    for session_id in stale_sessions:
        del sessions[session_id]
    return bool(stale_sessions)


def decode_state_message(payload: bytes) -> tuple[str, str | None, int | None] | None:
    """Decode a legacy state command or a session-aware hook update."""
    text = payload.decode("ascii", errors="ignore").strip()
    try:
        message = json.loads(text)
    except json.JSONDecodeError:
        return (text.lower(), None, None) if text.lower() in VALID_STATES else None

    if not isinstance(message, dict):
        return None
    state = str(message.get("state", "")).lower()
    session_id = message.get("session_id")
    owner_pid = message.get("owner_pid")
    if (
        state not in VALID_STATES
        or not isinstance(session_id, str)
        or not session_id
        or not isinstance(owner_pid, int)
        or owner_pid <= 1
    ):
        return None
    return state, session_id, owner_pid


def run_daemon() -> None:
    """Own the serial port and accept state updates over a local socket."""
    lock_file = LOCK_PATH.open("w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        log(f"Another daemon owns the lock: {error}")
        lock_file.close()
        return

    try:
        SOCKET_PATH.unlink(missing_ok=True)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        server.bind(str(SOCKET_PATH))
        SOCKET_PATH.chmod(0o600)
        log("Daemon started")
    except OSError as error:
        log(f"Failed to create local socket: {error}")
        lock_file.close()
        return

    serial_fd: int | None = None
    desired_state = "off"
    sessions: dict[str, SessionState] = {}

    try:
        while True:
            if serial_fd is None:
                serial_fd = open_serial()
                if serial_fd is not None:
                    log(f"Connected to {find_serial_port()}")
                    # Opening a USB serial connection may reset the ESP32.
                    time.sleep(1.0)
                    if not write_state(serial_fd, desired_state):
                        os.close(serial_fd)
                        serial_fd = None

            server.settimeout(1.0)
            try:
                payload = server.recv(512)
            except socket.timeout:
                payload = b""

            message = decode_state_message(payload) if payload else None
            if message is not None:
                state, session_id, owner_pid = message
                if session_id is None or owner_pid is None:
                    desired_state = state
                else:
                    sessions[session_id] = SessionState(owner_pid, state)
                    desired_state = aggregate_session_state(sessions)

            removed_stale_sessions = remove_stale_sessions(sessions)
            if removed_stale_sessions:
                desired_state = aggregate_session_state(sessions)

            state_changed = message is not None or removed_stale_sessions
            if (
                state_changed
                and serial_fd is not None
                and not write_state(serial_fd, desired_state)
            ):
                os.close(serial_fd)
                serial_fd = None
    finally:
        if serial_fd is not None:
            os.close(serial_fd)
        server.close()
        SOCKET_PATH.unlink(missing_ok=True)
        lock_file.close()


def start_daemon() -> None:
    """Start the bridge daemon without blocking an agent hook."""
    subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "daemon"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def send_state(
    state: str, session_id: str | None = None, owner_pid: int | None = None
) -> int:
    """Send a state to the daemon, starting it when necessary."""
    if state not in VALID_STATES:
        print(f"Unknown state: {state}", file=sys.stderr)
        return 2

    payload = state.encode("ascii")
    if session_id is not None and owner_pid is not None:
        payload = json.dumps(
            {"state": state, "session_id": session_id, "owner_pid": owner_pid},
            separators=(",", ":"),
        ).encode("ascii")

    for attempt in range(20):
        client = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            client.sendto(payload, str(SOCKET_PATH))
            return 0
        except OSError:
            if attempt == 0:
                start_daemon()
            time.sleep(0.05)
        finally:
            client.close()

    # Missing hardware must never block Claude Code or Codex CLI.
    return 0


def state_for_claude_hook(payload: dict[str, object]) -> str | None:
    """Translate a Claude Code hook payload into a traffic-light state."""
    event = payload.get("hook_event_name")

    if event == "SessionStart":
        return "idle"
    if event == "UserPromptSubmit":
        return "working"
    if event == "PermissionRequest":
        return "waiting"
    if event == "PreToolUse":
        tool_name = str(payload.get("tool_name", ""))
        if tool_name == "AskUserQuestion" or tool_name.endswith("__AskUserQuestion"):
            return "waiting"
        return "working"
    if event in {"PostToolUse", "PostToolUseFailure", "ElicitationResult"}:
        return "working"
    if event == "Notification":
        notification_type = payload.get("notification_type")
        if notification_type in {"permission_prompt", "elicitation_dialog"}:
            return "waiting"
        return None
    if event == "Elicitation":
        return "waiting"
    if event == "Stop":
        return "idle"
    if event == "StopFailure":
        return "waiting"
    if event == "SessionEnd":
        return "off"
    return None


def state_for_codex_hook(payload: dict[str, object]) -> str | None:
    """Translate a Codex CLI hook payload into a traffic-light state."""
    event = payload.get("hook_event_name")

    if event == "SessionStart":
        return "idle"
    if event == "UserPromptSubmit":
        return "working"
    if event == "PermissionRequest":
        return "waiting"
    if event == "PreToolUse":
        return "working"
    if event == "PostToolUse":
        return "working"
    if event == "Stop":
        return "idle"
    return None


def state_for_hook(payload: dict[str, object], agent: str) -> str | None:
    """Translate a Claude Code or Codex CLI hook payload into a light state."""
    if agent == "claude":
        return state_for_claude_hook(payload)
    if agent == "codex":
        return state_for_codex_hook(payload)

    return state_for_claude_hook(payload) or state_for_codex_hook(payload)


def handle_hook(agent: str) -> int:
    """Read one agent hook payload from stdin and update the light."""
    if agent not in VALID_AGENTS:
        print(f"Unknown agent: {agent}", file=sys.stderr)
        return 2

    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError):
        return 0

    state = state_for_hook(payload, agent)
    if state is None:
        return 0

    session_id = payload.get("session_id")
    if agent == "codex" and isinstance(session_id, str) and session_id:
        return send_state(state, session_id, os.getppid())
    return send_state(state)


def main() -> int:
    """Run the daemon, process an agent hook, or send a state directly."""
    if len(sys.argv) not in {2, 3}:
        commands = "|".join(["hook", *sorted(VALID_STATES)])
        agents = "|".join(sorted(VALID_AGENTS))
        print(f"Usage: {sys.argv[0]} <{commands}> [{agents}]")
        return 2

    if sys.argv[1] == "daemon":
        run_daemon()
        return 0
    if sys.argv[1] == "hook":
        agent = sys.argv[2].lower() if len(sys.argv) == 3 else "auto"
        return handle_hook(agent)

    return send_state(sys.argv[1].lower())


if __name__ == "__main__":
    raise SystemExit(main())
