"""Dedicated Settings view with Appearance & Accent, Bridge & Desktop, and Runtime Config cards."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from llama_mcp_gui.bridge_client import BridgeCommandRunner, BridgeHttpPoller
from llama_mcp_gui.desktop_install import install_desktop_entry, uninstall_desktop_entry
from llama_mcp_gui.theme import (
    CURATED_ACCENTS,
    FONT_SIZE_PRESETS,
    RgbTuple,
    UiPreferences,
    apply_modern_theme,
    format_hex_color,
    parse_hex_color,
    save_ui_preferences,
)
from llama_mcp_gui.views.config_view import ConfigViewState, render_config_view


@dataclass
class SettingsViewState:
    """Mutable UI state for the Settings view."""

    prefs: UiPreferences
    hex_input: str = ""
    hex_error: str | None = None
    preview_accent_rgb: RgbTuple | None = None
    desktop_status: str = ""
    fonts: dict[str, Path | None] | None = None
    config_state: ConfigViewState | None = None

    def __post_init__(self) -> None:
        if not self.hex_input:
            self.hex_input = format_hex_color(self.prefs.accent_rgb)
        if self.config_state is None:
            self.config_state = ConfigViewState()


def _active_button(imgui_mod: Any, label: str, active: bool, accent_rgb: RgbTuple) -> bool:
    """Render a button with an elevated border/fill when ``active`` (no asterisk markers)."""
    has_style = (
        active
        and hasattr(imgui_mod, "push_style_var")
        and hasattr(imgui_mod, "push_style_color")
        and hasattr(imgui_mod, "StyleVar")
        and hasattr(imgui_mod, "Col")
    )
    if has_style:
        imgui_mod.push_style_var(imgui_mod.StyleVar.FRAME_BORDER_SIZE, 2.0)
        imgui_mod.push_style_color(imgui_mod.Col.BORDER, (*accent_rgb, 1.0))
        imgui_mod.push_style_color(imgui_mod.Col.BUTTON, (*accent_rgb, 0.30))
    clicked = bool(imgui_mod.button(label))
    if has_style:
        imgui_mod.pop_style_color(2)
        imgui_mod.pop_style_var(1)
    return clicked


def render_settings_view(
    imgui_mod: Any,
    poller: BridgeHttpPoller,
    runner: BridgeCommandRunner,
    state: SettingsViewState,
    *,
    bridge_url: str = "http://127.0.0.1:8080",
    workspace: str | None = None,
    poll_interval: float = 2.0,
) -> None:
    """Render the structured Settings view."""
    imgui_mod.text("Settings")
    imgui_mod.separator()

    card_flags = imgui_mod.ChildFlags.BORDERS | getattr(imgui_mod.ChildFlags, "AUTO_RESIZE_Y", 0)
    # Card 1: Appearance & Colour Theme
    if imgui_mod.begin_child("settings_appearance", size=(0.0, 0.0), child_flags=card_flags):
        imgui_mod.text("Appearance & Colour Theme")
        imgui_mod.separator()

        state.preview_accent_rgb = None
        for idx, (name, rgb) in enumerate(CURATED_ACCENTS.items()):
            if idx > 0:
                imgui_mod.same_line()
            if _active_button(imgui_mod, name, state.prefs.accent_name == name, state.prefs.accent_rgb):
                state.prefs.accent_name = name
                state.prefs.accent_rgb = rgb
                state.hex_input = format_hex_color(rgb)
                state.hex_error = None
                save_ui_preferences(state.prefs)
            elif hasattr(imgui_mod, "is_item_hovered") and imgui_mod.is_item_hovered():
                state.preview_accent_rgb = rgb

        effective_rgb = state.preview_accent_rgb or state.prefs.accent_rgb
        apply_modern_theme(imgui_mod, accent_rgb=effective_rgb)

        changed_hex, new_hex = imgui_mod.input_text("Custom Hex (#RRGGBB)", state.hex_input, 16)
        if changed_hex:
            state.hex_input = new_hex
        imgui_mod.same_line()
        if imgui_mod.button("Apply Hex"):
            try:
                rgb = parse_hex_color(state.hex_input)
                state.prefs.accent_name = "Custom"
                state.prefs.accent_rgb = rgb
                state.hex_error = None
                apply_modern_theme(imgui_mod, accent_rgb=rgb)
                save_ui_preferences(state.prefs)
            except ValueError as exc:
                state.hex_error = str(exc)

        if state.hex_error:
            imgui_mod.text_colored((0.90, 0.35, 0.35, 1.0), state.hex_error)

        if state.fonts is not None:
            if _active_button(imgui_mod, "System Sans", state.prefs.font_choice == "sans", effective_rgb):
                state.prefs.font_choice = "sans"
                save_ui_preferences(state.prefs)
            imgui_mod.same_line()
            if _active_button(imgui_mod, "JetBrains Mono", state.prefs.font_choice == "mono", effective_rgb):
                state.prefs.font_choice = "mono"
                save_ui_preferences(state.prefs)
            imgui_mod.text("Font Size:")
            for preset_name in FONT_SIZE_PRESETS:
                imgui_mod.same_line()
                if _active_button(
                    imgui_mod,
                    preset_name,
                    state.prefs.font_size_preset == preset_name,
                    effective_rgb,
                ):
                    state.prefs.font_size_preset = preset_name
                    state.prefs.font_size = FONT_SIZE_PRESETS[preset_name]
                    save_ui_preferences(state.prefs)
            if hasattr(imgui_mod, "checkbox"):
                changed_lig, new_lig = imgui_mod.checkbox("Enable Ligatures", state.prefs.ligatures)
                if changed_lig:
                    state.prefs.ligatures = bool(new_lig)
                    save_ui_preferences(state.prefs)
    imgui_mod.end_child()

    # Card 2: Bridge & Desktop Integration
    if imgui_mod.begin_child("settings_bridge", size=(0.0, 0.0), child_flags=card_flags):
        imgui_mod.text("Bridge & Desktop Integration")
        imgui_mod.separator()
        imgui_mod.text(f"Bridge URL: {bridge_url}   |   Poll: {poll_interval:.1f}s")
        imgui_mod.text(f"Workspace: {workspace or '(default)'}")
        if imgui_mod.button("Install OS Desktop Launcher"):
            res = install_desktop_entry()
            state.desktop_status = f"Installed for {res['platform']}"
        imgui_mod.same_line()
        if imgui_mod.button("Uninstall OS Desktop Launcher"):
            res = uninstall_desktop_entry()
            state.desktop_status = f"Uninstalled for {res['platform']}"
        if state.desktop_status:
            imgui_mod.text(state.desktop_status)
    imgui_mod.end_child()

    # Card 3: Runtime Configuration
    if state.config_state is not None:
        render_config_view(imgui_mod, poller, runner, state.config_state)
