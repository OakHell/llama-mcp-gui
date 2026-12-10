"""Config view displaying ``llama-mcp-config`` settings and integrity lock state."""

from __future__ import annotations

from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any

from llama_mcp_gui.bridge_client import (
    BridgeCommandRunner,
    BridgeHttpPoller,
    CommandResult,
    resolve_bridge_workspace,
)


@dataclass
class ConfigViewState:
    """Mutable UI state for the Config view."""

    pending_future: Future[CommandResult] | None = None
    last_label: str = ""
    last_result: CommandResult | None = None


def _poll_config_future(state: ConfigViewState) -> None:
    if state.pending_future is not None and state.pending_future.done():
        state.last_result = state.pending_future.result()
        state.pending_future = None


def _run_config_cmd(
    state: ConfigViewState,
    runner: BridgeCommandRunner,
    label: str,
    args: list[str],
) -> None:
    if state.pending_future is not None and not state.pending_future.done():
        return
    state.last_label = label
    state.pending_future = runner.run_async("llama-mcp-config", args)


def render_config_view(
    imgui_mod: Any,
    poller: BridgeHttpPoller,
    runner: BridgeCommandRunner,
    state: ConfigViewState,
) -> None:
    """Render the Config view with integrity-mode lock awareness."""
    _poll_config_future(state)
    snap = poller.snapshot()

    imgui_mod.text("Configuration (bridge.ini / models.ini / tools.ini)")
    imgui_mod.separator()

    if snap.integrity_mode in {"static", "chained"}:
        imgui_mod.text_colored(
            (0.92, 0.72, 0.18, 1.0),
            f"READ-ONLY LOCK: Enterprise integrity_mode={snap.integrity_mode} is active.",
        )

    ws = resolve_bridge_workspace()
    bridge_ini = ws / "bridge.ini"
    models_ini = ws / "models.ini"
    imgui_mod.text(
        f"Workspace: {ws}  "
        f"[bridge.ini: {'OK' if bridge_ini.is_file() else 'missing'}, "
        f"models.ini: {'OK' if models_ini.is_file() else 'missing'}]"
    )
    if imgui_mod.button("Reload Config"):
        _run_config_cmd(state, runner, "Reload Config", ["--log-format", "json", "check", str(bridge_ini)])

    imgui_mod.same_line()
    if imgui_mod.button("Validate Config"):
        _run_config_cmd(state, runner, "Validate Config", ["--log-format", "json", "check", str(models_ini)])

    imgui_mod.separator()
    if state.pending_future is not None:
        imgui_mod.text(f"Running: {state.last_label}...")
    elif state.last_result is None:
        imgui_mod.text("Click 'Reload Config' to inspect parsed INI settings.")
    else:
        res = state.last_result
        imgui_mod.text(f"{state.last_label} (exit={res.exit_code}, {res.duration_ms:.1f}ms)")
        if res.stderr.strip():
            imgui_mod.text_colored((0.90, 0.35, 0.35, 1.0), res.stderr.strip())
        elif res.stdout_json is not None:
            imgui_mod.text(str(res.stdout_json))
