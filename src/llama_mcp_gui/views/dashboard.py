"""Dashboard view rendering live bridge health, Prometheus gauges, and quick actions."""

from __future__ import annotations

from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any

from llama_mcp_gui.bridge_client import BridgeCommandRunner, BridgeHttpPoller, CommandResult
from llama_mcp_gui.desktop_install import install_desktop_entry


@dataclass
class DashboardState:
    """Mutable UI state for the Dashboard view."""

    preset_name: str = "coder"
    pending_future: Future[CommandResult] | None = None
    last_command_label: str = ""
    last_result: CommandResult | None = None
    history: list[str] = field(default_factory=list)


def _poll_pending(state: DashboardState) -> None:
    if state.pending_future is not None and state.pending_future.done():
        result = state.pending_future.result()
        state.last_result = result
        status = "OK" if result.ok else f"ERR({result.exit_code})"
        state.history.append(f"{state.last_command_label}: {status}")
        if len(state.history) > 10:
            state.history = state.history[-10:]
        state.pending_future = None


def _dispatch(
    state: DashboardState,
    runner: BridgeCommandRunner,
    label: str,
    binary: str,
    args: list[str],
) -> None:
    if state.pending_future is not None and not state.pending_future.done():
        return
    state.last_command_label = label
    state.pending_future = runner.run_async(binary, args)


def render_dashboard(
    imgui_mod: Any,
    poller: BridgeHttpPoller,
    runner: BridgeCommandRunner,
    state: DashboardState,
) -> None:
    """Render the Dashboard view into the current ImGui window."""
    _poll_pending(state)
    snap = poller.snapshot()

    imgui_mod.text("Bridge Health")
    imgui_mod.separator()

    if snap.live and snap.ready:
        imgui_mod.text_colored((0.16, 0.72, 0.45, 1.0), "STATUS: READY")
    elif snap.live:
        imgui_mod.text_colored((0.92, 0.72, 0.18, 1.0), f"STATUS: STANDBY ({snap.ready_reason})")
    else:
        detail = snap.error or snap.ready_reason
        imgui_mod.text_colored((0.90, 0.28, 0.28, 1.0), f"STATUS: OFFLINE ({detail})")

    imgui_mod.text(f"Integrity Mode: {snap.integrity_mode or 'unknown'}")
    if snap.chain_head_info:
        head_str = ", ".join(f"{k}={v}" for k, v in sorted(snap.chain_head_info.items()))
        imgui_mod.text(f"Chain Head: {head_str}")

    if snap.presets:
        imgui_mod.separator()
        imgui_mod.text("Preset Residency")
        ordered = sorted(snap.presets.items(), key=lambda kv: (0 if kv[0] == "embed" else 1, kv[0]))
        for name, status in ordered:
            prefix = "[embed] " if name == "embed" else "  "
            imgui_mod.text(f"{prefix}{name}: {status}")

    if snap.tenant_metrics:
        imgui_mod.separator()
        imgui_mod.text("Tenant / Residency Metrics")
        for key, val in sorted(snap.tenant_metrics.items()):
            imgui_mod.text(f"  {key}: {val:g}")

    imgui_mod.separator()
    imgui_mod.text("Quick Actions")

    if imgui_mod.button("Refresh Health"):
        poller.poll_once()

    imgui_mod.same_line()
    if imgui_mod.button("Warmup Model"):
        _dispatch(state, runner, "Warmup Model", "llama-mcp-bridge", ["--warmup", state.preset_name])

    imgui_mod.same_line()
    if imgui_mod.button("Unload Model"):
        _dispatch(state, runner, "Unload Model", "llama-mcp-bridge", ["--stop"])

    imgui_mod.same_line()
    if imgui_mod.button("Install Desktop Entry"):
        install_desktop_entry()
        state.history.append("Install Desktop Entry: OK")

    imgui_mod.same_line()
    if imgui_mod.button("Run Doctor"):
        _dispatch(state, runner, "Run Doctor", "llama-mcp-install", ["--doctor"])

    if state.pending_future is not None:
        imgui_mod.text(f"Running: {state.last_command_label}...")
    elif state.last_result is not None:
        res = state.last_result
        imgui_mod.text(f"Last Command: {state.last_command_label} (exit={res.exit_code}, {res.duration_ms:.1f}ms)")
        if res.stderr.strip():
            imgui_mod.text_colored((0.90, 0.35, 0.35, 1.0), res.stderr.strip())
        elif res.stdout_json is not None:
            imgui_mod.text(str(res.stdout_json))
