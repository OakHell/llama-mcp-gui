"""Headless-safe CLI entrypoint for llama-mcp-gui."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from llama_mcp_gui import __version__
from llama_mcp_gui.desktop_install import (
    ensure_desktop_registered,
    install_desktop_entry,
    uninstall_desktop_entry,
)
from llama_mcp_gui.schema_loader import load_schema


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="llama-mcp-gui",
        description="Cross-platform ImGui desktop companion for llama-mcp-bridge.",
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="Print the llama-mcp-gui version and exit.",
    )
    parser.add_argument(
        "--schema",
        type=Path,
        default=None,
        help="Path to a custom gui-integration-schema.json file.",
    )
    parser.add_argument(
        "--check-schema",
        action="store_true",
        help="Validate the vendored (or --schema) JSON schema and exit.",
    )
    parser.add_argument(
        "--install-desktop",
        action="store_true",
        help="Install the OS desktop launcher entry and icon, then exit.",
    )
    parser.add_argument(
        "--uninstall-desktop",
        action="store_true",
        help="Remove the OS desktop launcher entry, icon, and marker, then exit.",
    )
    parser.add_argument(
        "--no-register-desktop",
        action="store_true",
        help="Skip automatic first-run desktop launcher registration.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Emit machine-readable JSON output for desktop registration commands.",
    )
    parser.add_argument(
        "--bridge-url",
        default="http://127.0.0.1:8080",
        help="Base URL of the local llama-mcp-bridge HTTP server.",
    )
    parser.add_argument(
        "--workspace",
        default=None,
        help="Optional workspace path displayed in the window title.",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=2.0,
        help="HTTP health polling interval in seconds.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Show the bottom-right Debug / Internals drawer toggle.",
    )
    return parser


@dataclass
class IdleLoopController:
    """Event-driven render loop controller (<=1 Hz when idle, burst on input/wake)."""

    idle_timeout_s: float = 1.0
    idle_slice_s: float = 0.016
    active_min_interval_s: float = 1.0 / 60.0
    burst_frames: int = 4
    burst_frames_remaining: int = 4
    last_frame_ts: float = field(default_factory=time.monotonic)
    last_interval_s: float = 0.0
    last_was_active: bool = True
    displayed_fps: float = 0.0
    displayed_interval_ms: float = 0.0
    last_fps_display_ts: float = 0.0
    fps_throttle_s: float = 2.5

    def trigger_burst(self) -> None:
        """Reset burst counter so ImGui transitions settle immediately."""
        self.burst_frames_remaining = self.burst_frames

    def is_active(
        self,
        *,
        runner_running: bool = False,
        streaming: bool = False,
        file_dialog_open: bool = False,
    ) -> bool:
        """Return True when the loop should poll at full frame rate."""
        return self.burst_frames_remaining > 0 or runner_running or streaming or file_dialog_open

    def wait_or_poll(
        self,
        glfw_mod: Any,
        *,
        runner_running: bool = False,
        streaming: bool = False,
        file_dialog_open: bool = False,
    ) -> bool:
        """Poll when active or block up to ``idle_timeout_s`` when idle."""
        if self.is_active(
            runner_running=runner_running,
            streaming=streaming,
            file_dialog_open=file_dialog_open,
        ):
            self.last_was_active = True
            glfw_mod.poll_events()
            if self.burst_frames_remaining > 0:
                self.burst_frames_remaining -= 1
            elapsed = time.monotonic() - self.last_frame_ts
            if self.active_min_interval_s > 0.0 and elapsed < self.active_min_interval_s:
                time.sleep(self.active_min_interval_s - elapsed)
            now = time.monotonic()
            self.last_interval_s = max(0.0, now - self.last_frame_ts)
            self.last_frame_ts = now
            return True

        self.last_was_active = False
        deadline = time.monotonic() + self.idle_timeout_s
        while self.burst_frames_remaining == 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                break
            glfw_mod.poll_events()
            if self.burst_frames_remaining > 0:
                break
            time.sleep(min(self.idle_slice_s, remaining))
        now = time.monotonic()
        self.last_interval_s = max(0.0, now - self.last_frame_ts)
        self.last_frame_ts = now
        if self.burst_frames_remaining > 0:
            self.last_was_active = True
            return True
        return False

    def status_label(
        self,
        *,
        runner_running: bool = False,
        streaming: bool = False,
        file_dialog_open: bool = False,
    ) -> str:
        """Return human-readable loop state and measured Hz for the debug drawer."""
        mode = (
            "ACTIVE"
            if (
                self.last_was_active
                or self.is_active(
                    runner_running=runner_running,
                    streaming=streaming,
                    file_dialog_open=file_dialog_open,
                )
            )
            else "IDLE (<=1 Hz)"
        )
        raw_hz = (1.0 / self.last_interval_s) if self.last_interval_s > 0.0 else 0.0
        now = time.monotonic()
        if (
            raw_hz > 30.0
            or self.last_fps_display_ts == 0.0
            or (now - self.last_fps_display_ts) >= self.fps_throttle_s
        ):
            self.displayed_fps = raw_hz
            self.displayed_interval_ms = self.last_interval_s * 1000.0
            self.last_fps_display_ts = now
        return f"{mode} | {self.displayed_interval_ms:.1f}ms ({self.displayed_fps:.1f} Hz)"


def wake_ui(glfw_mod: Any | None = None) -> None:
    """Thread-safe GLFW empty event post to wake an idle render loop."""
    target = glfw_mod
    if target is None:
        try:
            import glfw as _glfw

            target = _glfw
        except ImportError:
            return
    if hasattr(target, "post_empty_event"):
        try:
            target.post_empty_event()
        except (RuntimeError, OSError, AttributeError):
            return


def main(argv: Sequence[str] | None = None) -> int:
    """Run the llama-mcp-gui CLI."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.version:
        print(f"llama-mcp-gui {__version__}")
        return 0

    if args.check_schema:
        try:
            load_schema(args.schema)
        except (FileNotFoundError, ValueError, TypeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        print("Schema OK")
        return 0

    if args.install_desktop:
        result = install_desktop_entry()
        if args.json_output:
            print(json.dumps(result))
        else:
            print(f"Installed desktop entry for {result['platform']}")
        return 0

    if args.uninstall_desktop:
        result = uninstall_desktop_entry()
        if args.json_output:
            print(json.dumps(result))
        else:
            print(f"Uninstalled desktop entry for {result['platform']}")
        return 0

    if not args.no_register_desktop:
        ensure_desktop_registered()

    from llama_mcp_gui.ui_shell import launch_gui

    return launch_gui(
        bridge_url=args.bridge_url,
        workspace=args.workspace,
        poll_interval=args.poll_interval,
        debug=args.debug,
    )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
