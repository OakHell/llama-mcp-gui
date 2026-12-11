"""Unit tests for theme.py: Silver default, accents, contrast, preferences, and fonts."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from llama_mcp_gui.theme import (
    CURATED_ACCENTS,
    DEFAULT_ACCENT_NAME,
    DEFAULT_ACCENT_RGB,
    UiPreferences,
    apply_modern_theme,
    derive_accent_shades,
    discover_fonts,
    format_hex_color,
    load_ui_preferences,
    parse_hex_color,
    save_ui_preferences,
)


def test_silver_default_and_curated_accents() -> None:
    assert DEFAULT_ACCENT_NAME == "Silver"
    assert CURATED_ACCENTS["Silver"] == DEFAULT_ACCENT_RGB
    assert "Forest Green" in CURATED_ACCENTS
    assert format_hex_color(DEFAULT_ACCENT_RGB) == "#C8D0DC"
    assert parse_hex_color("#C8D0DC") == DEFAULT_ACCENT_RGB

    with pytest.raises(ValueError, match="6-digit hex"):
        parse_hex_color("#123")


def test_contrast_aware_shades() -> None:
    light_shades = derive_accent_shades(DEFAULT_ACCENT_RGB)
    assert light_shades.text_on_accent[0] < 0.2  # dark text on light Silver

    dark_shades = derive_accent_shades((0.10, 0.20, 0.40))
    assert dark_shades.text_on_accent[0] > 0.9  # light text on dark Cobalt


def test_preferences_roundtrip_posix_and_windows(tmp_path: Path) -> None:
    # Missing file returns Silver default + Medium (18.0px) font_size
    default_prefs = load_ui_preferences(platform="linux", home=tmp_path)
    assert default_prefs.accent_name == "Silver"
    assert default_prefs.font_size_preset == "Medium"
    assert default_prefs.font_size == 18.0

    custom = UiPreferences(
        accent_name="Custom",
        accent_rgb=(0.2, 0.5, 0.8),
        font_size_preset="Large",
        font_size=20.0,
    )
    saved = save_ui_preferences(custom, platform="linux", home=tmp_path)
    assert saved.is_file()
    loaded = load_ui_preferences(platform="linux", home=tmp_path)
    assert loaded.accent_name == "Custom"
    assert loaded.accent_rgb == (0.2, 0.5, 0.8)
    assert loaded.font_size_preset == "Large"
    assert loaded.font_size == 20.0

    # Windows path
    win_saved = save_ui_preferences(
        UiPreferences(accent_name="Amber", accent_rgb=CURATED_ACCENTS["Amber"]),
        platform="win32",
        home=tmp_path,
        env={"LOCALAPPDATA": str(tmp_path / "Local")},
    )
    assert "Local" in str(win_saved)


def test_discover_fonts_across_platforms(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "llama_mcp_gui.theme.bundled_font_paths",
        lambda: {"bundled_mono": None, "bundled_mono_nl": None},
    )
    font_dir = tmp_path / ".local" / "share" / "fonts"
    font_dir.mkdir(parents=True)
    mono = font_dir / "JetBrainsMono-Regular.ttf"
    ui = font_dir / "Inter-Regular.ttf"
    mono.write_text("", encoding="utf-8")
    ui.write_text("", encoding="utf-8")

    found = discover_fonts(platform="linux", home=tmp_path)
    assert found["mono"] == mono
    assert found["ui"] == ui

    # Windows/macOS empty dirs return None cleanly
    win_found = discover_fonts(platform="win32", home=tmp_path)
    assert "mono" in win_found
    mac_found = discover_fonts(platform="darwin", home=tmp_path)
    assert "ui" in mac_found


def test_apply_modern_theme_sets_rounding_and_colors() -> None:
    class _Col:
        WINDOW_BG = "WINDOW_BG"
        BUTTON = "BUTTON"
        TAB_ACTIVE = "TAB_ACTIVE"

    style = SimpleNamespace(
        colors={},
        window_rounding=0.0,
        scale_all_sizes=lambda _s: None,
    )
    imgui_stub = SimpleNamespace(
        Col=_Col,
        style_colors_dark=lambda: None,
        get_style=lambda: style,
    )
    shades = apply_modern_theme(imgui_stub, accent_rgb=DEFAULT_ACCENT_RGB, scale=1.5)
    assert style.window_rounding == 10.0
    assert style.colors["TAB_ACTIVE"] == shades.base


def test_surface_palette_tints_with_colour_theme() -> None:
    from llama_mcp_gui.theme import derive_surface_palette

    silver_surf = derive_surface_palette(DEFAULT_ACCENT_RGB)
    green_surf = derive_surface_palette(CURATED_ACCENTS["Forest Green"])
    assert silver_surf["canvas"] != green_surf["canvas"]
    assert green_surf["surface"][1] > green_surf["surface"][0]


def test_bundled_font_paths_and_tar_xz_extraction(tmp_path: Path) -> None:
    import importlib.util
    import io
    import tarfile

    script_path = Path(__file__).resolve().parent.parent.parent / "scripts" / "fetch_wheel_fonts.py"
    spec = importlib.util.spec_from_file_location("fetch_wheel_fonts", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    extract_fonts_from_tar_xz = mod.extract_fonts_from_tar_xz

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz") as tf:
        for name, payload in (
            ("JetBrainsMonoNerdFont-Regular.ttf", b"lig-ttf"),
            ("JetBrainsMonoNLNerdFont-Regular.ttf", b"nl-ttf"),
        ):
            info = tarfile.TarInfo(name=name)
            info.size = len(payload)
            tf.addfile(info, io.BytesIO(payload))

    out = extract_fonts_from_tar_xz(buf.getvalue(), target_dir=tmp_path)
    assert len(out) == 2
    assert (tmp_path / "JetBrainsMonoNerdFont-Regular.ttf").read_bytes() == b"lig-ttf"
    assert (tmp_path / "JetBrainsMonoNLNerdFont-Regular.ttf").read_bytes() == b"nl-ttf"

    # discover_fonts(ligatures=True/False) and strict fc-match filtering
    lig_fonts = discover_fonts(ligatures=True)
    nl_fonts = discover_fonts(ligatures=False)
    assert lig_fonts["mono"] != nl_fonts["mono"] or lig_fonts["bundled_mono"] is None
