"""Config view displaying ``llama-mcp-config`` settings, INI editor, and integrity lock state."""

from __future__ import annotations

import configparser
import shutil
import subprocess
import sys
import threading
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
RESIDENCY_OPTIONS: tuple[str, ...] = ("stingy", "moderate", "snappy")
PRESET_ACCESS_OPTIONS: tuple[str, ...] = ("explicit_opt_in", "safe_by_default")
SYSTEM_DERIVED_KEYS: frozenset[str] = frozenset(
    {"schema_version", "pdf_renderer", "svg_renderer", "search_backend"}
)
VALID_MODALITIES: tuple[str, ...] = ("text", "image", "audio", "embedding")

SECTION_SCHEMA_KEYS: dict[str, dict[str, tuple[str, ...]]] = {
    "bridge.ini": {
        "bridge": (
            "host",
            "port",
            "models_dir",
            "models_ini",
            "llama_server_bin",
            "server_log",
            "api_key",
            "metrics_port",
            "verify_signatures",
            "auto_spawn",
            "residency",
            "models_max",
            "sleep_idle_seconds",
            "fallback_on_oom",
            "enterprise_mode",
            "integrity_mode",
            "min_integrity_mode",
            "audit_enabled",
            "audit_log",
            "audit_max_bytes",
            "audit_backups",
            "shared_models_dir",
            "tenant",
            "allowed_presets",
            "warmup_presets",
            "startup_timeout_seconds",
            "health_timeout_s",
            "request_timeout_s",
            "max_tokens",
            "timeout",
            "max_images",
            "max_total_chars",
            "embeddings_preset",
            "use_gitignore",
            "include",
            "ignore",
            "gitignore_paths",
            "sandbox_root",
            "max_file_bytes",
            "log_format",
        ),
        "tools": ("custom_tools_enabled",),
    },
    "models.ini": {
        "*": (
            "ctx_size",
            "n_gpu_layers",
            "threads",
            "batch_size",
            "flash_attn",
            "cache_type_k",
            "cache_type_v",
            "modalities_in",
            "modalities_out",
            "embeddings-preset",
            "fallback-preset",
        ),
        "__default__": (
            "model",
            "mmproj",
            "lora",
            "draft_model",
            "ctx_size",
            "n_gpu_layers",
            "threads",
            "batch_size",
            "flash_attn",
            "cache_type_k",
            "cache_type_v",
            "fallback-preset",
            "embeddings-preset",
            "modalities_in",
            "modalities_out",
            "system_prompt",
            "show_thinking",
            "extra_args",
        ),
    },
    "tools.ini": {
        "policy": ("preset_access",),
        "__default__": (
            "command",
            "args_template",
            "description",
            "schema",
            "timeout_sec",
            "max_output_bytes",
            "enabled",
            "allow_write",
            "allowed_presets",
        ),
    },
}


def _schema_keys_for(active_file: str, section: str) -> tuple[str, ...]:
    file_map = SECTION_SCHEMA_KEYS.get(active_file, {})
    return file_map.get(section, file_map.get("__default__", ()))


EXAMPLE_TOOLS_INI: dict[str, dict[str, str]] = {
    "policy": {
        "preset_access": "explicit_opt_in",
    },
    "tool:git_status": {
        "command": "git",
        "args_template": '["status", "--short"]',
        "description": "Show git working tree status",
        "timeout_sec": "10",
        "enabled": "true",
        "allow_write": "false",
    },
}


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
    new_section_name: str = ""
    add_selected_schema: dict[str, str] = field(default_factory=dict)
    add_custom_key: dict[str, str] = field(default_factory=dict)
    add_val: dict[str, str] = field(default_factory=dict)
    pending_tab: str | None = None
    pending_nav_view: str | None = None
    resolved_nav_view: str | None = None
    unsaved_modal_open: bool = False
    browse_thread: threading.Thread | None = None
    browse_target: tuple[str, str, str] | None = None
    browse_result: list[str | None] = field(default_factory=list)
    save_message: str = ""
    save_error: str = ""


def _poll_config_future(state: ConfigViewState) -> None:
    if state.pending_future is not None and state.pending_future.done():
        state.last_result = state.pending_future.result()
        state.pending_future = None
    if state.browse_thread is not None and not state.browse_thread.is_alive():
        if state.browse_result and state.browse_result[0] and state.browse_target is not None:
            b_file, b_sec, b_key = state.browse_target
            if b_file == state.active_file and b_sec in state.sections:
                state.sections[b_sec][b_key] = state.browse_result[0]
        state.browse_thread = None
        state.browse_target = None
        state.browse_result.clear()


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


def is_config_dirty(state: ConfigViewState) -> bool:
    """Return True when the active INI buffer has unsaved edits."""
    return state.sections != state.saved_sections


def _load_ini_sections(path: Path) -> dict[str, dict[str, str]]:
    """Parse an INI file into ``{section: {key: value}}`` preserving key case."""
    if not path.is_file():
        return {}
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str  # type: ignore[assignment]  # -- ConfigParser.optionxform stub rejects builtin str
    try:
        cp.read(path, encoding="utf-8")
    except (configparser.Error, OSError):
        return {}
    return {sec: dict(cp.items(sec)) for sec in cp.sections()}


def _write_ini_sections(path: Path, sections: dict[str, dict[str, str]]) -> None:
    """Write ``{section: {key: value}}`` back to an INI file."""
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str  # type: ignore[assignment]  # -- ConfigParser.optionxform stub rejects builtin str
    for sec, items in sections.items():
        cp[sec] = items
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        cp.write(fh)


def pick_filesystem_path(kind: str = "file", initial_dir: Path | None = None) -> str | None:
    """Open a native OS file/directory picker (zenity/kdialog/osascript/PowerShell, tk fallback)."""
    start = str(initial_dir) if initial_dir and initial_dir.exists() else ""

    if sys.platform == "darwin" and shutil.which("osascript"):
        verb = "choose folder" if kind == "dir" else "choose file"
        proc = subprocess.run(
            ["osascript", "-e", f"POSIX path of ({verb})"],
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.stdout.strip() or None if proc.returncode == 0 else None

    if sys.platform.startswith("win") and shutil.which("powershell"):
        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            + (
                "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                "if ($d.ShowDialog() -eq 'OK') { $d.SelectedPath }"
                if kind == "dir"
                else "$d = New-Object System.Windows.Forms.OpenFileDialog; "
                "if ($d.ShowDialog() -eq 'OK') { $d.FileName }"
            )
        )
        proc = subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], capture_output=True, text=True, check=False)
        return proc.stdout.strip() or None if proc.returncode == 0 else None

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
        return None


def _start_async_browse(state: ConfigViewState, section: str, key: str, kind: str, initial_dir: Path) -> None:
    if state.browse_thread is not None and state.browse_thread.is_alive():
        return
    state.browse_target = (state.active_file, section, key)
    state.browse_result = []

    def _worker() -> None:
        state.browse_result.append(pick_filesystem_path(kind=kind, initial_dir=initial_dir))

    t = threading.Thread(target=_worker, daemon=True)
    state.browse_thread = t
    t.start()


def _models_presets(ws: Path, state: ConfigViewState) -> tuple[list[str], list[str]]:
    """Return ``(all_presets, embedding_presets)`` from models.ini."""
    models_sec = state.sections if state.active_file == "models.ini" else _load_ini_sections(ws / "models.ini")
    all_presets = [s for s in models_sec if s != "*"]
    embed_presets = [
        s
        for s in all_presets
        if "embedding" in {m.strip().lower() for m in models_sec[s].get("modalities_out", "").split(",") if m.strip()}
    ]
    return all_presets, embed_presets


def _render_combo(imgui_mod: Any, label: str, current: str, options: list[str]) -> tuple[bool, str]:
    """Render an ImGui combo box if supported, falling back to input_text."""
    if hasattr(imgui_mod, "begin_combo") and hasattr(imgui_mod, "selectable") and hasattr(imgui_mod, "end_combo"):
        changed = False
        new_val = current
        if imgui_mod.begin_combo(label, current or "(none)"):
            for opt in options:
                if imgui_mod.selectable(opt or "(none)", opt == current):
                    new_val = opt
                    changed = opt != current
            imgui_mod.end_combo()
        return changed, new_val
    changed, new_str = imgui_mod.input_text(label, current, 256)
    return bool(changed), str(new_str)


def _render_modalities(imgui_mod: Any, widget_id: str, value: str) -> tuple[bool, str]:
    """Render multi-select checkboxes for VALID_MODALITIES."""
    if not hasattr(imgui_mod, "checkbox"):
        changed, new_str = imgui_mod.input_text(widget_id, value, 256)
        return bool(changed), str(new_str)
    selected = {m.strip().lower() for m in value.split(",") if m.strip()}
    changed = False
    imgui_mod.text(widget_id.split("##")[0] + ":")
    for mod in VALID_MODALITIES:
        imgui_mod.same_line()
        c, checked = imgui_mod.checkbox(f"{mod}##{widget_id}.{mod}", mod in selected)
        if c:
            changed = True
            if checked:
                selected.add(mod)
            else:
                selected.discard(mod)
    ordered = [m for m in VALID_MODALITIES if m in selected]
    return changed, ", ".join(ordered) if ordered else "text"


def _render_ini_field(
    imgui_mod: Any,
    section: str,
    key: str,
    value: str,
    *,
    read_only: bool,
    active_file: str,
    all_presets: list[str],
    embed_presets: list[str],
) -> tuple[bool, str]:
    """Render a single INI key/value widget respecting schema types and read-only locks."""
    if active_file == "bridge.ini" and key in SYSTEM_DERIVED_KEYS:
        imgui_mod.text(f"  {key} = {value} (system-derived)")
        return False, value

    if read_only:
        imgui_mod.text(f"  {key} = {value}")
        return False, value

    widget_id = f"{key}##{section}.{key}"
    if active_file == "bridge.ini" and key == "residency":
        return _render_combo(imgui_mod, widget_id, value, list(RESIDENCY_OPTIONS))
    if active_file == "tools.ini" and key == "preset_access":
        return _render_combo(imgui_mod, widget_id, value, list(PRESET_ACCESS_OPTIONS))
    if key in {"embeddings_preset", "embeddings-preset"}:
        return _render_combo(imgui_mod, widget_id, value, ["", *embed_presets])
    if key == "fallback-preset":
        return _render_combo(imgui_mod, widget_id, value, ["", *all_presets])
    if key in {"modalities_in", "modalities_out"}:
        return _render_modalities(imgui_mod, widget_id, value)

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


def _set_responsive_width(imgui_mod: Any, fraction: float) -> None:
    if hasattr(imgui_mod, "get_content_region_avail") and hasattr(imgui_mod, "set_next_item_width"):
        avail = float(imgui_mod.get_content_region_avail()[0])
        if avail > 0:
            imgui_mod.set_next_item_width(max(80.0, avail * fraction))


def _required_keys_for(active_file: str, section: str) -> frozenset[str]:
    if active_file == "bridge.ini":
        return SYSTEM_DERIVED_KEYS
    if active_file == "models.ini" and section != "*":
        return frozenset({"model"})
    if active_file == "tools.ini":
        if section == "policy":
            return frozenset({"preset_access"})
        return frozenset({"command"})
    return frozenset()


def _fuzzy_filter_keys(query: str, avail_keys: list[str]) -> list[str]:
    q = query.strip().lower()
    if not q:
        return avail_keys[:6]
    return [k for k in avail_keys if q in k.lower()][:6]


def _render_add_setting_bar(
    imgui_mod: Any,
    state: ConfigViewState,
    section: str,
    items: dict[str, str],
) -> None:
    """Render bottom per-section + Add Setting row with strict schema dropdown or fuzzy suggestions."""
    slot = f"{state.active_file}::{section}"
    schema_keys = _schema_keys_for(state.active_file, section)
    avail_keys = [k for k in schema_keys if k not in items]
    strict_schema = state.active_file == "bridge.ini" or (
        state.active_file == "tools.ini" and section == "policy"
    )

    cur_val = state.add_val.get(slot, "")

    if strict_schema:
        if not avail_keys:
            return
        selected = state.add_selected_schema.get(slot, "")
        if selected not in avail_keys:
            selected = avail_keys[0]
            state.add_selected_schema[slot] = selected

        _set_responsive_width(imgui_mod, 0.35)
        ck, nk = _render_combo(imgui_mod, f"##add_key_{slot}", selected, avail_keys)
        if ck and nk in avail_keys:
            state.add_selected_schema[slot] = nk
            selected = nk

        imgui_mod.same_line()
        _set_responsive_width(imgui_mod, 0.45)
        cv, nv = imgui_mod.input_text(f"##add_val_{slot}", cur_val, 128)
        if cv:
            state.add_val[slot] = nv

        imgui_mod.same_line()
        if imgui_mod.button(f"Add##add_btn_{slot}"):
            effective_key = state.add_selected_schema.get(slot, "").strip()
            if effective_key in avail_keys:
                items[effective_key] = state.add_val.get(slot, "")
                state.add_selected_schema.pop(slot, None)
                state.add_val[slot] = ""
                state.save_error = ""
        return

    cur_key = state.add_custom_key.get(slot, "")
    _set_responsive_width(imgui_mod, 0.35)
    ck, nk = imgui_mod.input_text(f"##add_key_{slot}", cur_key, 64)
    if ck:
        state.add_custom_key[slot] = nk
        cur_key = nk

    imgui_mod.same_line()
    _set_responsive_width(imgui_mod, 0.45)
    cv, nv = imgui_mod.input_text(f"##add_val_{slot}", cur_val, 128)
    if cv:
        state.add_val[slot] = nv

    imgui_mod.same_line()
    if imgui_mod.button(f"Add##add_btn_{slot}"):
        effective_key = state.add_custom_key.get(slot, "").strip()
        if effective_key:
            items[effective_key] = state.add_val.get(slot, "")
            state.add_custom_key[slot] = ""
            state.add_val[slot] = ""
            state.save_error = ""

    if avail_keys and cur_key.strip() not in avail_keys:
        matches = _fuzzy_filter_keys(cur_key, avail_keys)
        for idx, cand in enumerate(matches):
            if idx > 0:
                imgui_mod.same_line()
            if imgui_mod.button(f"{cand}##suggest_{slot}_{cand}"):
                state.add_custom_key[slot] = cand


def _render_section_fields(
    imgui_mod: Any,
    state: ConfigViewState,
    section: str,
    items: dict[str, str],
    *,
    read_only: bool,
    ws: Path,
    all_presets: list[str],
    embed_presets: list[str],
) -> None:
    """Render all fields in a section with per-line undo, async path pickers, and + Add Setting."""
    saved_items = state.saved_sections.get(section, {})
    for key, val in list(items.items()):
        changed, new_val = _render_ini_field(
            imgui_mod,
            section,
            key,
            val,
            read_only=read_only,
            active_file=state.active_file,
            all_presets=all_presets,
            embed_presets=embed_presets,
        )
        if changed:
            items[key] = new_val

        if not read_only and key in PATH_KEYS:
            imgui_mod.same_line()
            browsing = state.browse_thread is not None and state.browse_thread.is_alive()
            btn_label = f"Opening...##{section}.{key}" if browsing else f"Browse##{section}.{key}"
            if imgui_mod.button(btn_label) and not browsing:
                kind = "dir" if key in DIR_PATH_KEYS else "file"
                initial = ws / "models" if (ws / "models").is_dir() else ws
                _start_async_browse(state, section, key, kind, initial)

        if not read_only and items.get(key) != saved_items.get(key):
            imgui_mod.same_line()
            if imgui_mod.button(f"\uf0e2##undo.{section}.{key}"):
                if key in saved_items:
                    items[key] = saved_items[key]
                else:
                    del items[key]

        if not read_only and key in items and key not in _required_keys_for(state.active_file, section):
            imgui_mod.same_line()
            if imgui_mod.button(f"×##del_{state.active_file}::{section}_{key}"):
                del items[key]

    if not read_only:
        _render_add_setting_bar(imgui_mod, state, section, items)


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
            _set_responsive_width(imgui_mod, 0.45)
            changed_name, new_name = imgui_mod.input_text("##new_preset_name", state.new_preset_name, 64)
            if changed_name:
                state.new_preset_name = new_name
            imgui_mod.same_line()
            if imgui_mod.button("Create##create_preset"):
                sec_name = state.new_preset_name.strip()
                if not sec_name:
                    state.save_error = "Preset name cannot be empty."
                elif sec_name in state.sections:
                    state.save_error = f"Preset '{sec_name}' already exists."
                else:
                    state.sections[sec_name] = {"model": ""}
                    state.selected_preset = sec_name
                    state.new_preset_name = ""
                    state.adding_preset = False
                    state.save_error = ""
            imgui_mod.same_line()
            if imgui_mod.button("Cancel##cancel_preset"):
                state.new_preset_name = ""
                state.adding_preset = False
                state.save_error = ""

    if state.selected_preset in state.sections:
        return state.selected_preset
    if "*" in state.sections:
        return "*"
    return presets[0] if presets else None


def _save_active_ini(state: ConfigViewState, runner: BridgeCommandRunner, target_path: Path) -> bool:
    """Write active INI to disk and trigger validation for bridge.ini / models.ini."""
    try:
        _write_ini_sections(target_path, state.sections)
    except OSError as exc:
        state.save_error = f"Save failed: {exc}"
        return False
    state.saved_sections = _copy_sections(state.sections)
    state.save_error = ""
    state.save_message = f"Saved {target_path.name}"
    if state.active_file in {"bridge.ini", "models.ini"}:
        _run_config_cmd(state, runner, "Save", ["--log-format", "json", "check", str(target_path)])
    return True


def _apply_pending_switch(state: ConfigViewState) -> None:
    if state.pending_tab is not None:
        state.active_file = state.pending_tab
        state.loaded_path = None
        state.pending_tab = None
    if state.pending_nav_view is not None:
        state.resolved_nav_view = state.pending_nav_view
        state.pending_nav_view = None
    state.unsaved_modal_open = False


def render_config_view(
    imgui_mod: Any,
    poller: BridgeHttpPoller,
    runner: BridgeCommandRunner,
    state: ConfigViewState,
) -> None:
    """Render the Config view with schema-guided pickers, undo, and unsaved-changes guard."""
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
    dirty = is_config_dirty(state)

    for idx, fname in enumerate(INI_FILES):
        if idx > 0:
            imgui_mod.same_line()
        if imgui_mod.button(fname) and fname != state.active_file:
            if dirty and not read_only:
                state.pending_tab = fname
                state.unsaved_modal_open = True
            else:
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
        state.new_preset_name = ""
        state.new_section_name = ""
        state.save_message = ""
        state.save_error = ""
        dirty = False

    if state.active_file == "tools.ini" and not target_path.is_file():
        imgui_mod.text_colored((0.65, 0.72, 0.82, 1.0), "tools.ini (new — optional)")

    if not read_only and imgui_mod.button("Save"):
        _save_active_ini(state, runner, target_path)

    if not read_only:
        imgui_mod.same_line()
    if not read_only and dirty:
        if imgui_mod.button("\uf0e2 Undo File"):
            state.sections = _copy_sections(state.saved_sections)
    elif imgui_mod.button("Reload"):
        loaded = _load_ini_sections(target_path)
        state.sections = loaded
        state.saved_sections = _copy_sections(loaded)
        state.loaded_path = target_path
        _run_config_cmd(state, runner, "Reload", ["--log-format", "json", "check", str(target_path)])

    if state.save_error:
        imgui_mod.text_colored((0.90, 0.35, 0.35, 1.0), state.save_error)
    elif state.save_message:
        imgui_mod.text_colored((0.35, 0.85, 0.55, 1.0), state.save_message)

    all_presets, embed_presets = _models_presets(ws, state)

    imgui_mod.separator()
    if state.active_file == "models.ini":
        active_sec = _render_models_preset_bar(imgui_mod, state, read_only=read_only)
        if active_sec and active_sec in state.sections:
            label = "Default [*]" if active_sec == "*" else f"[{active_sec}]"
            imgui_mod.text(label)
            if not read_only and active_sec != "*":
                imgui_mod.same_line()
                if imgui_mod.button("Delete Preset"):
                    del state.sections[active_sec]
                    state.selected_preset = "*" if "*" in state.sections else next(iter(state.sections), "*")
                    active_sec = None
            if active_sec and active_sec in state.sections:
                _render_section_fields(
                    imgui_mod,
                    state,
                    active_sec,
                    state.sections[active_sec],
                    read_only=read_only,
                    ws=ws,
                    all_presets=all_presets,
                    embed_presets=embed_presets,
                )
    else:
        if state.active_file == "tools.ini" and not read_only:
            _set_responsive_width(imgui_mod, 0.45)
            c_s, n_s = imgui_mod.input_text("##new_tools_section", state.new_section_name, 64)
            if c_s:
                state.new_section_name = n_s
            imgui_mod.same_line()
            if imgui_mod.button("Add Section##add_tools_sec"):
                raw_sec = state.new_section_name.strip()
                if not raw_sec:
                    state.save_error = "Section name cannot be empty."
                else:
                    sec_name = raw_sec if raw_sec.startswith("tool:") else f"tool:{raw_sec}"
                    if sec_name in state.sections:
                        state.save_error = f"Section '{sec_name}' already exists."
                    else:
                        if "policy" not in state.sections:
                            state.sections["policy"] = {"preset_access": "explicit_opt_in"}
                        state.sections[sec_name] = {"command": "", "description": ""}
                        state.new_section_name = ""
                        state.save_error = ""
            if not state.sections:
                imgui_mod.same_line()
                if imgui_mod.button("Create Example tools.ini"):
                    state.sections = _copy_sections(EXAMPLE_TOOLS_INI)
        for sec in list(state.sections):
            items = state.sections[sec]
            imgui_mod.text(f"[{sec}]")
            if state.active_file == "tools.ini" and sec != "policy" and not read_only:
                imgui_mod.same_line()
                if imgui_mod.button(f"Delete Section##del_sec_{sec}"):
                    del state.sections[sec]
                    continue
            _render_section_fields(
                imgui_mod,
                state,
                sec,
                items,
                read_only=read_only,
                ws=ws,
                all_presets=all_presets,
                embed_presets=embed_presets,
            )

    if state.unsaved_modal_open or state.pending_nav_view is not None:
        state.unsaved_modal_open = True
        imgui_mod.separator()
        imgui_mod.text_colored((0.92, 0.72, 0.18, 1.0), "Unsaved Changes: Save, Discard, or Cancel?")
        if imgui_mod.button("Save##modal"):
            if _save_active_ini(state, runner, target_path):
                _apply_pending_switch(state)
            else:
                state.unsaved_modal_open = False
                state.pending_tab = None
                state.pending_nav_view = None
        imgui_mod.same_line()
        if imgui_mod.button("Discard##modal"):
            state.sections = _copy_sections(state.saved_sections)
            _apply_pending_switch(state)
        imgui_mod.same_line()
        if imgui_mod.button("Cancel##modal"):
            state.unsaved_modal_open = False
            state.pending_tab = None
            state.pending_nav_view = None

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
