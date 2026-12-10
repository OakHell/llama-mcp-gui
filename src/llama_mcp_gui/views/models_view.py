"""Models view displaying ``llama-mcp-models`` inventory and hardware profiler."""

from __future__ import annotations

from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any

from llama_mcp_gui.bridge_client import BridgeCommandRunner, CommandResult


@dataclass
class ModelsViewState:
    """Mutable UI state for the Models view."""

    pending_future: Future[CommandResult] | None = None
    last_label: str = ""
    last_result: CommandResult | None = None


def _poll_models_future(state: ModelsViewState) -> None:
    if state.pending_future is not None and state.pending_future.done():
        state.last_result = state.pending_future.result()
        state.pending_future = None


def _run_models_cmd(
    state: ModelsViewState,
    runner: BridgeCommandRunner,
    label: str,
    args: list[str],
) -> None:
    if state.pending_future is not None and not state.pending_future.done():
        return
    state.last_label = label
    state.pending_future = runner.run_async("llama-mcp-models", args)


def render_models_view(
    imgui_mod: Any,
    runner: BridgeCommandRunner,
    state: ModelsViewState,
) -> None:
    """Render the Models inventory and hardware profiler view."""
    _poll_models_future(state)

    imgui_mod.text("Models & Hardware Profile")
    imgui_mod.separator()

    if imgui_mod.button("Refresh Inventory"):
        _run_models_cmd(state, runner, "Refresh Inventory", ["list", "--json", "--no-prompt"])

    imgui_mod.same_line()
    if imgui_mod.button("Run Hardware Profiler"):
        _run_models_cmd(state, runner, "Run Hardware Profiler", ["--profile", "--json", "--no-prompt"])

    imgui_mod.same_line()
    if imgui_mod.button("Import Ollama"):
        _run_models_cmd(state, runner, "Import Ollama", ["--import-ollama", "--json", "--no-prompt"])

    imgui_mod.same_line()
    if imgui_mod.button("Import LM Studio"):
        _run_models_cmd(state, runner, "Import LM Studio", ["--import-lmstudio", "--json", "--no-prompt"])

    imgui_mod.separator()
    if state.pending_future is not None:
        imgui_mod.text(f"Running: {state.last_label}...")
    elif state.last_result is None:
        imgui_mod.text("Click 'Refresh Inventory' or 'Run Hardware Profiler' to load model data.")
    else:
        res = state.last_result
        imgui_mod.text(f"{state.last_label} (exit={res.exit_code}, {res.duration_ms:.1f}ms)")
        if res.stderr.strip():
            imgui_mod.text_colored((0.90, 0.35, 0.35, 1.0), res.stderr.strip())
        elif res.stdout_json is not None:
            imgui_mod.text(str(res.stdout_json))
        elif res.raw_stdout.strip():
            imgui_mod.text(res.raw_stdout.strip())
