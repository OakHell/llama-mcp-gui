"""Config view displaying ``llama-mcp-config`` settings and integrity lock state."""

from __future__ import annotations

import configparser
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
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
    active_file: str = "bridge.ini"
    loaded_path: Path | None = None
    sections: dict[str, dict[str, str]] = field(default_factory=dict)
    dirty: bool = False
    save_message: str = ""
    save_error: str = ""


def _poll_config_future(state: ConfigViewState) -> None:
    if state.pending_future is not None and state.pending_future.done():
        state.last_result = state.pending_future.result()
        state.pending_future = None


def _run_config_cmd(
    state: ConfigViewState,
    runner: BridgeCommandRunner,
    label: str,
    args: list[str],
    *,
    executable: str = "llama-mcp-config",
) -> None:
    if state.pending_future is not None and not state.pending_future.done():
        return
    state.last_label = label
    state.pending_future = runner.run_async(executable, args)


def _load_ini_sections(path: Path) -> dict[str, dict[str, str]]:
    """Parse an INI file into ``{section: {key: value}}`` preserving key case."""
    if not path.is_file():
        return {}
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str  # type: ignore[assignment]
    try:
        cp.read(path, encoding="utf-8")
    except (configparser.Error, OSError):
        return {}
    return {sec: dict(cp.items(sec)) for sec in cp.sections()}


def _write_ini_sections(path: Path, sections: dict[str, dict[str, str]]) -> None:
    """Write ``{section: {key: value}}`` back to an INI file."""
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str  # type: ignore[assignment]
    for sec, items in sections.items():
        cp[sec] = items
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        cp.write(fh)


def _render_ini_field(
    imgui_mod: Any,
    section: str,
    key: str,
    value: str,
    *,
    read_only: bool,
) -> tuple[bool, str]:
    """Render a single INI key/value widget respecting types and read-only lock."""
    if read_only:
        imgui_mod.text(f"  {key} = {value}")
        return False, value

    widget_id = f"{key}##{section}.{key}"
    lower = value.strip().lower()
    if lower in {"true", "false"} and hasattr(imgui_mod, "checkbox"):
        changed, new_bool = imgui_mod.checkbox(widget_id, lower == "true")
        return bool(changed), "true" if new_bool else "false"

    stripped = value.strip()
    if stripped and (stripped.isdigit() or (stripped.startswith("-") and stripped[1:].isdigit())) and hasattr(imgui_mod, "input_int"):
        changed, new_int = imgui_mod.input_int(widget_id, int(stripped))
        return bool(changed), str(new_int)

    changed, new_str = imgui_mod.input_text(widget_id, value, 256)
    return bool(changed), str(new_str)


def render_config_view(
    imgui_mod: Any,
    poller: BridgeHttpPoller,
    runner: BridgeCommandRunner,
    state: ConfigViewState,
) -> None:
    """Render the Config view with interactive INI editing and integrity-mode lock."""
    _poll_config_future(state)
    snap = poller.snapshot()
    read_only = snap.integrity_mode in {"static", "chained"}

    imgui_mod.text("Configuration (bridge.ini / models.ini / tools.ini)")
    imgui_mod.separator()

    if read_only:
        imgui_mod.text_colored(
            (0.92, 0.72, 0.18, 1.0),
            f"READ-ONLY LOCK: Enterprise integrity_mode={snap.integrity_mode} is active. Editing is disabled.",
        )

    ws = resolve_bridge_workspace()
    bridge_ini = ws / "bridge.ini"
    models_ini = ws / "models.ini"
    imgui_mod.text(
        f"Workspace: {ws}  "
        f"[bridge.ini: {'OK' if bridge_ini.is_file() else 'missing'}, "
        f"models.ini: {'OK' if models_ini.is_file() else 'missing'}]"
    )

    if imgui_mod.button("Edit bridge.ini"):
        state.active_file = "bridge.ini"
        state.loaded_path = None
    imgui_mod.same_line()
    if imgui_mod.button("Edit models.ini"):
        state.active_file = "models.ini"
        state.loaded_path = None

    target_path = bridge_ini if state.active_file == "bridge.ini" else models_ini
    if state.loaded_path != target_path:
        state.sections = _load_ini_sections(target_path)
        state.loaded_path = target_path
        state.dirty = False
        state.save_message = ""
        state.save_error = ""

    if not read_only and imgui_mod.button("Save & Validate"):
        try:
            if state.sections:
                _write_ini_sections(target_path, state.sections)
            state.dirty = False
            state.save_error = ""
            state.save_message = f"Saved {target_path.name}"
            _run_config_cmd(state, runner, "Save & Validate", ["--log-format", "json", "check", str(target_path)])
        except OSError as exc:
            state.save_error = f"Save failed: {exc}"

    if not read_only:
        imgui_mod.same_line()
    if imgui_mod.button("Reload Config"):
        state.sections = _load_ini_sections(target_path)
        state.loaded_path = target_path
        state.dirty = False
        _run_config_cmd(state, runner, "Reload Config", ["--log-format", "json", "check", str(bridge_ini)])

    imgui_mod.same_line()
    if imgui_mod.button("Validate Config"):
        _run_config_cmd(state, runner, "Validate Config", ["--log-format", "json", "check", str(models_ini)])

    imgui_mod.same_line()
    if imgui_mod.button("Run Doctor"):
        _run_config_cmd(state, runner, "Run Doctor", ["--doctor"], executable="llama-mcp-install")

    if state.save_error:
        imgui_mod.text_colored((0.90, 0.35, 0.35, 1.0), state.save_error)
    elif state.save_message:
        imgui_mod.text_colored((0.35, 0.85, 0.55, 1.0), state.save_message)

    imgui_mod.separator()
    if state.sections:
        for sec, items in state.sections.items():
            imgui_mod.text(f"[{sec}]")
            for key, val in list(items.items()):
                changed, new_val = _render_ini_field(imgui_mod, sec, key, val, read_only=read_only)
                if changed:
                    items[key] = new_val
                    state.dirty = True
    else:
        imgui_mod.text(f"No sections loaded from {target_path.name}.")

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
