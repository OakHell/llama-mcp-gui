"""Modern dark theme, curated + custom accent colors, font discovery, and UI preferences."""

from __future__ import annotations

import importlib.resources
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

RgbTuple = tuple[float, float, float]
RgbaTuple = tuple[float, float, float, float]

DEFAULT_ACCENT_NAME = "Silver"
DEFAULT_ACCENT_RGB: RgbTuple = (0.784, 0.816, 0.863)  # #C8D0DC
DEFAULT_FONT_SIZE_PRESET = "Medium"
FONT_SIZE_PRESETS: dict[str, float] = {
    "Tiny": 14.0,
    "Small": 16.0,
    "Medium": 18.0,
    "Large": 20.0,
    "Huge": 23.0,
}
DEFAULT_FONT_SIZE: float = FONT_SIZE_PRESETS[DEFAULT_FONT_SIZE_PRESET]

CURATED_ACCENTS: dict[str, RgbTuple] = {
    "Silver": (0.784, 0.816, 0.863),
    "Forest Green": (0.157, 0.541, 0.357),
    "Mint": (0.290, 0.780, 0.620),
    "Ice Blue": (0.450, 0.740, 0.940),
    "Cobalt": (0.240, 0.480, 0.920),
    "Amber": (0.920, 0.680, 0.220),
    "Coral": (0.920, 0.420, 0.360),
    "Violet": (0.620, 0.460, 0.920),
    "Rose": (0.880, 0.380, 0.580),
}

# Muted dark charcoal / slate surfaces
CANVAS_BG: RgbaTuple = (0.067, 0.075, 0.090, 1.0)     # #111317
SURFACE_BG: RgbaTuple = (0.090, 0.102, 0.129, 1.0)    # #171A21
INPUT_BG: RgbaTuple = (0.122, 0.141, 0.176, 1.0)      # #1F242D
BORDER_COL: RgbaTuple = (0.200, 0.224, 0.275, 0.65)
TEXT_PRIMARY: RgbaTuple = (0.920, 0.935, 0.960, 1.0)
TEXT_MUTED: RgbaTuple = (0.580, 0.620, 0.690, 1.0)


@dataclass(frozen=True)
class AccentShades:
    """Derived accent shades with contrast-aware foreground text."""

    base: RgbaTuple
    hover: RgbaTuple
    active: RgbaTuple
    subtle: RgbaTuple
    text_on_accent: RgbaTuple


@dataclass(frozen=True)
class LoadedFontSet:
    """Loaded ImGui font handles and their source TTF/OTF paths."""

    sans_font: Any = None
    mono_font: Any = None
    sans_path: Path | None = None
    mono_path: Path | None = None


@dataclass
class UiPreferences:
    """Persisted UI appearance and accent preferences."""

    accent_name: str = DEFAULT_ACCENT_NAME
    accent_rgb: RgbTuple = DEFAULT_ACCENT_RGB
    font_choice: str = "sans"  # "sans" or "mono"
    font_size_preset: str = DEFAULT_FONT_SIZE_PRESET
    font_size: float = DEFAULT_FONT_SIZE
    ligatures: bool = True


def parse_hex_color(value: str) -> RgbTuple:
    """Parse ``#RRGGBB`` or ``RRGGBB`` into normalized ``(r, g, b)`` floats."""
    cleaned = value.strip().lstrip("#")
    if len(cleaned) != 6:
        raise ValueError(f"Expected 6-digit hex color, got {value!r}")
    r = int(cleaned[0:2], 16) / 255.0
    g = int(cleaned[2:4], 16) / 255.0
    b = int(cleaned[4:6], 16) / 255.0
    return (round(r, 3), round(g, 3), round(b, 3))


def format_hex_color(rgb: RgbTuple) -> str:
    """Format normalized ``(r, g, b)`` floats as ``#RRGGBB``."""
    r = max(0, min(255, round(rgb[0] * 255)))
    g = max(0, min(255, round(rgb[1] * 255)))
    b = max(0, min(255, round(rgb[2] * 255)))
    return f"#{r:02X}{g:02X}{b:02X}"


def derive_surface_palette(accent_rgb: RgbTuple) -> dict[str, RgbaTuple]:
    """Derive muted dark canvas, card, input, and border colors tinted by ``accent_rgb``."""
    ar, ag, ab = (max(0.0, min(1.0, c)) for c in accent_rgb)

    def _blend(base: RgbTuple, amount: float, alpha: float = 1.0) -> RgbaTuple:
        return (
            round(base[0] * (1.0 - amount) + ar * amount, 4),
            round(base[1] * (1.0 - amount) + ag * amount, 4),
            round(base[2] * (1.0 - amount) + ab * amount, 4),
            alpha,
        )

    return {
        "canvas": _blend((0.075, 0.078, 0.082), 0.06),
        "surface": _blend((0.095, 0.100, 0.108), 0.09),
        "input": _blend((0.125, 0.132, 0.142), 0.13),
        "input_hover": _blend((0.155, 0.165, 0.178), 0.15),
        "input_active": _blend((0.185, 0.195, 0.210), 0.18),
        "border": _blend((0.200, 0.210, 0.230), 0.22, alpha=0.75),
    }


def derive_accent_shades(rgb: RgbTuple) -> AccentShades:
    """Derive hover, active, subtle, and contrast-aware text colors from an RGB accent."""
    r, g, b = (max(0.0, min(1.0, c)) for c in rgb)
    luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
    text_on_accent: RgbaTuple = (0.07, 0.08, 0.10, 1.0) if luminance > 0.55 else (0.96, 0.97, 0.99, 1.0)
    hover = (min(1.0, r * 1.10), min(1.0, g * 1.10), min(1.0, b * 1.10), 1.0)
    active = (max(0.0, r * 0.85), max(0.0, g * 0.85), max(0.0, b * 0.85), 1.0)
    subtle = (r, g, b, 0.22)
    return AccentShades(
        base=(r, g, b, 1.0),
        hover=hover,
        active=active,
        subtle=subtle,
        text_on_accent=text_on_accent,
    )


def ui_prefs_path(
    *,
    platform: str | None = None,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Return the platform-specific path for ``ui_prefs.json``."""
    plat = (platform if platform is not None else sys.platform).lower()
    resolved_home = home if home is not None else Path.home()
    resolved_env = env if env is not None else os.environ
    if plat.startswith("win"):
        local_app_data = Path(resolved_env.get("LOCALAPPDATA") or (resolved_home / "AppData" / "Local"))
        return local_app_data / "llama-mcp-gui" / "ui_prefs.json"
    return resolved_home / ".local" / "state" / "llama-mcp-gui" / "ui_prefs.json"


def load_ui_preferences(
    *,
    platform: str | None = None,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> UiPreferences:
    """Load persisted UI preferences, falling back to Silver defaults."""
    path = ui_prefs_path(platform=platform, home=home, env=env)
    if not path.is_file():
        return UiPreferences()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return UiPreferences()
    if not isinstance(data, dict):
        return UiPreferences()
    name = str(data.get("accent_name") or DEFAULT_ACCENT_NAME)
    raw_rgb = data.get("accent_rgb")
    if isinstance(raw_rgb, list) and len(raw_rgb) == 3 and all(isinstance(v, (int, float)) for v in raw_rgb):
        rgb: RgbTuple = (float(raw_rgb[0]), float(raw_rgb[1]), float(raw_rgb[2]))
    else:
        rgb = CURATED_ACCENTS.get(name, DEFAULT_ACCENT_RGB)
    font_choice = str(data.get("font_choice") or "sans")
    if font_choice not in {"sans", "mono"}:
        font_choice = "sans"
    raw_preset = str(data.get("font_size_preset") or "")
    if raw_preset in FONT_SIZE_PRESETS:
        font_size_preset = raw_preset
        font_size = FONT_SIZE_PRESETS[raw_preset]
    else:
        raw_size = data.get("font_size", DEFAULT_FONT_SIZE)
        num_size = float(raw_size) if isinstance(raw_size, (int, float)) else DEFAULT_FONT_SIZE
        font_size_preset = min(FONT_SIZE_PRESETS, key=lambda k: abs(FONT_SIZE_PRESETS[k] - num_size))
        font_size = FONT_SIZE_PRESETS[font_size_preset]
    ligatures = bool(data.get("ligatures", True))
    return UiPreferences(
        accent_name=name,
        accent_rgb=rgb,
        font_choice=font_choice,
        font_size_preset=font_size_preset,
        font_size=font_size,
        ligatures=ligatures,
    )


def save_ui_preferences(
    prefs: UiPreferences,
    *,
    platform: str | None = None,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Persist UI preferences to ``ui_prefs.json``."""
    path = ui_prefs_path(platform=platform, home=home, env=env)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "accent_name": prefs.accent_name,
        "accent_rgb": [round(prefs.accent_rgb[0], 4), round(prefs.accent_rgb[1], 4), round(prefs.accent_rgb[2], 4)],
        "font_choice": prefs.font_choice,
        "font_size_preset": prefs.font_size_preset if prefs.font_size_preset in FONT_SIZE_PRESETS else DEFAULT_FONT_SIZE_PRESET,
        "ligatures": prefs.ligatures,
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _fc_match_font(pattern: str) -> Path | None:
    fc_match = shutil.which("fc-match")
    if not fc_match:
        return None
    try:
        proc = subprocess.run(
            [fc_match, "-f", "%{file}\n", pattern],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    candidate = proc.stdout.strip().splitlines()[0] if proc.stdout.strip() else ""
    if candidate:
        p = Path(candidate)
        if p.is_file() and p.suffix.lower() in {".ttf", ".otf"}:
            return p
    return None


def bundled_font_paths() -> dict[str, Path | None]:
    """Return paths to the bundled TTF fonts in ``llama_mcp_gui.assets.fonts``."""
    try:
        root = importlib.resources.files("llama_mcp_gui.assets.fonts")
        mono_lig = Path(str(root.joinpath("JetBrainsMonoNerdFont-Regular.ttf")))
        mono_nl = Path(str(root.joinpath("JetBrainsMonoNLNerdFont-Regular.ttf")))
        return {
            "bundled_mono": mono_lig if mono_lig.is_file() else None,
            "bundled_mono_nl": mono_nl if mono_nl.is_file() else None,
        }
    except (ModuleNotFoundError, OSError):  # pragma: no cover
        return {"bundled_mono": None, "bundled_mono_nl": None}


def discover_fonts(
    *,
    platform: str | None = None,
    home: Path | None = None,
    ligatures: bool = True,
) -> dict[str, Path | None]:
    """Discover JetBrainsMono Nerd Font (ligature/NL) and clean system UI sans font."""
    plat = (platform if platform is not None else sys.platform).lower()
    resolved_home = home if home is not None else Path.home()

    if plat.startswith("win"):
        search_dirs = [Path("C:/Windows/Fonts"), resolved_home / "AppData/Local/Microsoft/Windows/Fonts"]
    elif plat == "darwin":
        search_dirs = [
            resolved_home / "Library/Fonts",
            Path("/Library/Fonts"),
            Path("/System/Library/Fonts"),
            Path("/System/Library/Fonts/Supplemental"),
        ]
    else:
        search_dirs = [
            resolved_home / ".local/share/fonts",
            Path("/usr/local/share/fonts"),
            Path("/usr/share/fonts"),
        ]

    mono_names = ("JetBrainsMono-Regular.ttf", "JetBrainsMonoNerdFont-Regular.ttf")
    ui_names = (
        "Inter-Regular.ttf",
        "segoeui.ttf",
        "SFNS.ttf",
        "Cantarell-Regular.ttf",
        "NotoSans-Regular.ttf",
        "LiberationSans-Regular.ttf",
    )

    found_mono: Path | None = None
    found_ui: Path | None = None
    found_nerd: Path | None = None
    for base_dir in search_dirs:
        if not base_dir.is_dir():
            continue
        for name in mono_names:
            if found_mono is None:
                direct = base_dir / name
                if direct.is_file():
                    found_mono = direct
        nerd_direct = base_dir / "JetBrainsMonoNerdFont-Regular.ttf"
        if found_nerd is None and nerd_direct.is_file():
            found_nerd = nerd_direct
        for name in ui_names:
            if found_ui is None:
                direct = base_dir / name
                if direct.is_file():
                    found_ui = direct
        if found_mono is not None and found_ui is not None and found_nerd is not None:
            break

    if found_mono is None:
        found_mono = _fc_match_font("JetBrains Mono")
    if found_nerd is None:
        cand_nerd = _fc_match_font("JetBrainsMono Nerd Font")
        if cand_nerd is not None and any(tok in cand_nerd.stem.lower() for tok in ("nerd", "symbols")):
            found_nerd = cand_nerd
    if found_ui is None:
        found_ui = _fc_match_font("sans")

    bundled = bundled_font_paths()
    preferred_bundled = (
        (bundled["bundled_mono"] or bundled["bundled_mono_nl"])
        if ligatures
        else (bundled["bundled_mono_nl"] or bundled["bundled_mono"])
    )
    return {
        "mono": preferred_bundled or found_mono,
        "ui": found_ui,
        "nerd": preferred_bundled or found_nerd,
        "bundled_mono": bundled["bundled_mono"],
        "bundled_mono_nl": bundled["bundled_mono_nl"],
    }


def apply_modern_theme(
    imgui_mod: Any,
    *,
    accent_rgb: RgbTuple = DEFAULT_ACCENT_RGB,
    scale: float = 1.0,
) -> AccentShades:
    """Apply rounded modern dark geometry and muted slate palette with the given accent."""
    imgui_mod.style_colors_dark()
    style = imgui_mod.get_style()

    for attr, val in (
        ("window_rounding", 10.0),
        ("child_rounding", 10.0),
        ("frame_rounding", 8.0),
        ("popup_rounding", 8.0),
        ("grab_rounding", 6.0),
        ("tab_rounding", 8.0),
        ("window_border_size", 1.0),
        ("child_border_size", 1.0),
        ("frame_border_size", 1.0),
    ):
        if hasattr(style, attr):
            setattr(style, attr, val)

    if scale > 0.0 and scale != 1.0 and hasattr(style, "scale_all_sizes"):
        style.scale_all_sizes(scale)

    shades = derive_accent_shades(accent_rgb)
    surfaces = derive_surface_palette(accent_rgb)
    colors = style.colors
    col_enum = imgui_mod.Col
    for attr, rgba in (
        ("WINDOW_BG", surfaces["canvas"]),
        ("CHILD_BG", surfaces["surface"]),
        ("POPUP_BG", surfaces["surface"]),
        ("FRAME_BG", surfaces["input"]),
        ("FRAME_BG_HOVERED", surfaces["input_hover"]),
        ("FRAME_BG_ACTIVE", surfaces["input_active"]),
        ("BORDER", surfaces["border"]),
        ("TEXT", TEXT_PRIMARY),
        ("TEXT_DISABLED", TEXT_MUTED),
        ("HEADER", shades.subtle),
        ("HEADER_HOVERED", shades.hover),
        ("HEADER_ACTIVE", shades.active),
        ("BUTTON", shades.subtle),
        ("BUTTON_HOVERED", shades.hover),
        ("BUTTON_ACTIVE", shades.active),
        ("TAB", SURFACE_BG),
        ("TAB_HOVERED", shades.hover),
        ("TAB_ACTIVE", shades.base),
        ("CHECK_MARK", shades.base),
        ("SLIDER_GRAB", shades.base),
        ("SLIDER_GRAB_ACTIVE", shades.active),
        ("TEXT_SELECTED_BG", shades.subtle),
    ):
        if hasattr(col_enum, attr):
            colors[getattr(col_enum, attr)] = rgba

    return shades
