"""Config view displaying ``llama-mcp-config`` settings, INI editor, and integrity lock state."""

from __future__ import annotations

import configparser
import shutil
import subprocess
import sys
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

INI_FILES: tuple[str, ...] = ("bridge.ini", "models.ini", "tools.ini")
PATH_KEYS: frozenset[str] = frozenset({"model", "mmproj", "lora", "draft_model", "models_dir", "cache_dir"})
DIR_PATH_KEYS: frozenset[str] = frozenset({"models_dir", "cache_dir"})


@dataclass
class ConfigViewState:
    """Mutable UI state for the Config view."""

    pending_future: Future[CommandResult] | None = None
    last_label: str = ""
    last_result: CommandResult | None = None
    active_file: str = "bridge.ini"
    loaded_path: Path | None = None
    sections: dict[str, dict[str, str]] = field(default_factory=dict)
    saved_sections: dict[str, dict[str, str]] = field(default_factory=dict)
    selected_preset: str = "*"
    adding_preset: bool = False
    new_preset_name: str = ""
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
) -> None:
    if state.pending_future is not None and not state.pending_future.done():
        return
    state.last_label = label
    state.pending_future = runner.run_async("llama-mcp-config", args)


def _copy_sections(sections: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    return {sec: dict(kv) for sec, kv in sections.items()}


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


def pick_filesystem_path(kind: str = "file", initial_dir: Path | None = None) -> str | None:
    """Open a native file/directory picker with tkinter, zenity, kdialog, or osascript."""
    start = str(initial_dir) if initial_dir and initial_dir.exists() else ""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            chosen = (
                filedialog.askdirectory(initialdir=start or None)
                if kind == "dir"
                else filedialog.askopenfilename(initialdir=start or None)
            )
        finally:
            root.destroy()
        return chosen or None
    except (ImportError, RuntimeError, OSError):
        chosen = ""

    if shutil.which("zenity"):
        cmd = ["zenity", "--file-selection"]
        if kind == "dir":
            cmd.append("--directory")
        if start:
            cmd.extend(["--filename", start + "/"])
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        return proc.stdout.strip() or None if proc.returncode == 0 else None

    if shutil.which("kdialog"):
        cmd = ["kdialog", "--getexistingdirectory" if kind == "dir" else "--getopenfilename"]
        if start:
            cmd.append(start)
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        return proc.stdout.strip() or None if proc.returncode == 0 else None

    if sys.platform == "darwin" and shutil.which("osascript"):
        verb = "choose folder" if kind == "dir" else "choose file"
        proc = subprocess.run(
            ["osascript", "-e", f"POSIX path of ({verb})"],
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.stdout.strip() or None if proc.returncode == 0 else None

    return None


def _render_ini_field(
    imgui_mod: Any,
    section: str,
    key: str,
    value: str,
    *,
    read_only: bool,
    active_file: str,
) -> tuple[bool, str]:
    """Render a single INI key/value widget respecting types and read-only lock."""
    if active_file == "bridge.ini" and key == "schema_version":
        imgui_mod.text(f"  schema_version = {value} (managed by system)")
        return False, value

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


def _render_section_fields(
    imgui_mod: Any,
    state: ConfigViewState,
    section: str,
    items: dict[str, str],
    *,
    read_only: bool,
    ws: Path,
) -> None:
    """Render all fields in a section with per-line undo and path pickers."""
    saved_items = state.saved_sections.get(section, {})
    for key, val in list(items.items()):
        changed, new_val = _render_ini_field(
            imgui_mod,
            section,
            key,
            val,
            read_only=read_only,
            active_file=state.active_file,
        )
        if changed:
            items[key] = new_val

        if not read_only and key in PATH_KEYS:
            imgui_mod.same_line()
            if imgui_mod.button(f"Browse##{section}.{key}"):
                kind = "dir" if key in DIR_PATH_KEYS else "file"
                picked = pick_filesystem_path(kind=kind, initial_dir=ws / "models" if (ws / "models").is_dir() else ws)
                if picked:
                    items[key] = picked

        if not read_only and items.get(key) != saved_items.get(key):
            imgui_mod.same_line()
            if imgui_mod.button(f"\uf0e2##undo.{section}.{key}"):
                if key in saved_items:
                    items[key] = saved_items[key]
                else:
                    del items[key]


def _render_models_preset_bar(imgui_mod: Any, state: ConfigViewState, *, read_only: bool) -> str | None:
    """Render horizontal preset pill bar for models.ini and return active section."""
    presets = [s for s in state.sections if s != "*"]
    if "*" in state.sections or not presets:
        if imgui_mod.button("Default"):
            state.selected_preset = "*"
        for sec in presets:
            imgui_mod.same_line()
            if imgui_mod.button(sec):
                state.selected_preset = sec
    else:
        for idx, sec in enumerate(presets):
            if idx > 0:
                imgui_mod.same_line()
            if imgui_mod.button(sec):
                state.selected_preset = sec

    if not read_only:
        imgui_mod.same_line()
        if imgui_mod.button("+"):
            state.adding_preset = not state.adding_preset

        if state.adding_preset:
            changed_name, new_name = imgui_mod.input_text("New Preset", state.new_preset_name, 64)
            if changed_name:
                state.new_preset_name = new_name
            imgui_mod.same_line()
            if imgui_mod.button("Add Preset") and state.new_preset_name.strip():
                sec_name = state.new_preset_name.strip()
                if sec_name not in state.sections:
                    state.sections[sec_name] = {"model": ""}
                state.selected_preset = sec_name
                state.new_preset_name = ""
                state.adding_preset = False

    if state.selected_preset in state.sections:
        return state.selected_preset
    if "*" in state.sections:
        return "*"
    return presets[0] if presets else None


def render_config_view(
    imgui_mod: Any,
    poller: BridgeHttpPoller,
    runner: BridgeCommandRunner,
    state: ConfigViewState,
) -> None:
    """Render the Config view with interactive INI editing, undo, and integrity-mode lock."""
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
    for idx, fname in enumerate(INI_FILES):
        if idx > 0:
            imgui_mod.same_line()
        if imgui_mod.button(fname):
            state.active_file = fname
            state.loaded_path = None

    target_path = ws / state.active_file
    if state.loaded_path != target_path:
        loaded = _load_ini_sections(target_path)
        state.sections = loaded
        state.saved_sections = _copy_sections(loaded)
        state.loaded_path = target_path
        state.selected_preset = "*" if "*" in loaded else (next(iter(loaded), "*"))
        state.adding_preset = False
        state.save_message = ""
        state.save_error = ""

    if state.active_file == "tools.ini" and not target_path.is_file():
        imgui_mod.text_colored((0.65, 0.72, 0.82, 1.0), "tools.ini (new — optional)")

    dirty = state.sections != state.saved_sections

    if not read_only and imgui_mod.button("Save"):
        try:
            _write_ini_sections(target_path, state.sections)
            state.saved_sections = _copy_sections(state.sections)
            state.save_error = ""
            state.save_message = f"Saved {target_path.name}"
            if state.active_file in {"bridge.ini", "models.ini"}:
                _run_config_cmd(state, runner, "Save", ["--log-format", "json", "check", str(target_path)])
        except OSError as exc:
            state.save_error = f"Save failed: {exc}"

    if not read_only and dirty:
        imgui_mod.same_line()
        if imgui_mod.button("\uf0e2 Undo File"):
            state.sections = _copy_sections(state.saved_sections)

    if not read_only:
        imgui_mod.same_line()
    if imgui_mod.button("Reload Config"):
        loaded = _load_ini_sections(target_path)
        state.sections = loaded
        state.saved_sections = _copy_sections(loaded)
        state.loaded_path = target_path
        _run_config_cmd(state, runner, "Reload Config", ["--log-format", "json", "check", str(target_path)])

    if state.save_error:
        imgui_mod.text_colored((0.90, 0.35, 0.35, 1.0), state.save_error)
    elif state.save_message:
        imgui_mod.text_colored((0.35, 0.85, 0.55, 1.0), state.save_message)

    imgui_mod.separator()
    if state.active_file == "models.ini":
        active_sec = _render_models_preset_bar(imgui_mod, state, read_only=read_only)
        if active_sec and active_sec in state.sections:
            label = "Default [*]" if active_sec == "*" else f"[{active_sec}]"
            imgui_mod.text(label)
            _render_section_fields(imgui_mod, state, active_sec, state.sections[active_sec], read_only=read_only, ws=ws)
    elif state.sections:
        for sec, items in state.sections.items():
            imgui_mod.text(f"[{sec}]")
            _render_section_fields(imgui_mod, state, sec, items, read_only=read_only, ws=ws)
    else:
        imgui_mod.text(f"No sections in {target_path.name}.")

    imgui_mod.separator()
    if state.pending_future is not None:
        imgui_mod.text(f"Running: {state.last_label}...")
    elif state.last_result is not None:
        res = state.last_result
        imgui_mod.text(f"{state.last_label} (exit={res.exit_code}, {res.duration_ms:.1f}ms)")
        if res.stderr.strip():
            imgui_mod.text_colored((0.90, 0.35, 0.35, 1.0), res.stderr.strip())
        elif res.stdout_json is not None:
            imgui_mod.text(str(res.stdout_json))
