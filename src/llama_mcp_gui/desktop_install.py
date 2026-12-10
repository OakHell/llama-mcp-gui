"""Cross-platform desktop launcher registration and uninstallation."""

from __future__ import annotations

import json
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_SVG_ICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <rect width="64" height="64" rx="14" fill="#18181b"/>
  <path d="M18 44V20h8l6 11 6-11h8v24h-6V30l-6 10h-4l-6-10v14z" fill="#f4f4f5"/>
</svg>
"""

# Minimal valid 1x1 32-bit RGBA ICO header + DIB + XOR/AND mask
_ICO_BYTES = (
    b"\x00\x00\x01\x00\x01\x00\x01\x01\x00\x00\x01\x00 \x008\x00\x00\x00\x16\x00\x00\x00"
    b"(\x00\x00\x00\x01\x00\x00\x00\x02\x00\x00\x00\x01\x00 \x00\x00\x00\x00\x00\x08\x00\x00\x00"
    b"\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
    b"\xf4\xf4\xf5\xff\x00\x00\x00\x00"
)

# Minimal valid ICNS container with a 1x1 ic07-like header
_ICNS_BYTES = b"icns\x00\x00\x00\x10it32\x00\x00\x00\x08"


def _normalize_platform(platform: str | None) -> str:
    raw = (platform if platform is not None else sys.platform).lower()
    if raw.startswith("freebsd"):
        return "freebsd"
    if raw.startswith("linux"):
        return "linux"
    if raw == "darwin":
        return "darwin"
    if raw.startswith("win"):
        return "win32"
    return raw


def _resolve_home(home: Path | None) -> Path:
    return home if home is not None else Path.home()


def _resolve_env(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return env if env is not None else os.environ


def _resolve_executable(executable: str | None) -> str:
    if executable:
        return executable
    found = shutil.which("llama-mcp-gui")
    if found:
        return found
    return f"{sys.executable} -m llama_mcp_gui"


def _state_marker_path(
    platform: str,
    home: Path,
    env: Mapping[str, str],
) -> Path:
    if platform == "win32":
        local_app_data = Path(env.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        return local_app_data / "llama-mcp-gui" / "desktop_registered.json"
    return home / ".local" / "state" / "llama-mcp-gui" / "desktop_registered.json"


def desktop_artifact_paths(
    *,
    platform: str | None = None,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Path]:
    """Return the platform-specific desktop launcher and icon paths."""
    plat = _normalize_platform(platform)
    resolved_home = _resolve_home(home)
    resolved_env = _resolve_env(env)

    if plat in {"linux", "freebsd"}:
        return {
            "desktop_file": resolved_home / ".local" / "share" / "applications" / "llama-mcp-gui.desktop",
            "icon_file": resolved_home
            / ".local"
            / "share"
            / "icons"
            / "hicolor"
            / "scalable"
            / "apps"
            / "llama-mcp-gui.svg",
        }
    if plat == "darwin":
        app_bundle = resolved_home / "Applications" / "llama-mcp-gui.app"
        return {
            "app_bundle": app_bundle,
            "info_plist": app_bundle / "Contents" / "Info.plist",
            "executable_file": app_bundle / "Contents" / "MacOS" / "llama-mcp-gui",
            "icon_file": app_bundle / "Contents" / "Resources" / "llama-mcp-gui.icns",
        }
    if plat == "win32":
        app_data = Path(resolved_env.get("APPDATA") or (resolved_home / "AppData" / "Roaming"))
        local_app_data = Path(resolved_env.get("LOCALAPPDATA") or (resolved_home / "AppData" / "Local"))
        return {
            "shortcut_file": app_data / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "llama-mcp-gui.lnk",
            "icon_file": local_app_data / "llama-mcp-gui" / "llama-mcp-gui.ico",
        }
    raise ValueError(f"Unsupported platform for desktop integration: {plat}")


def _run_update_desktop_database(apps_dir: Path) -> None:
    tool = shutil.which("update-desktop-database")
    if not tool:
        return
    try:
        subprocess.run([tool, str(apps_dir)], check=False, capture_output=True)
    except OSError:
        pass


def _create_windows_shortcut(
    shortcut_path: Path,
    target_exe: str,
    arguments: str,
    icon_path: Path,
) -> None:
    shortcut_path.parent.mkdir(parents=True, exist_ok=True)
    ps = shutil.which("powershell") or shutil.which("pwsh")
    if sys.platform == "win32" and ps:  # pragma: no cover - Windows-only COM path
        escaped_lnk = str(shortcut_path).replace("'", "''")
        escaped_target = target_exe.replace("'", "''")
        escaped_args = arguments.replace("'", "''")
        escaped_icon = str(icon_path).replace("'", "''")
        script = (
            "$ws = New-Object -ComObject WScript.Shell; "
            f"$sc = $ws.CreateShortcut('{escaped_lnk}'); "
            f"$sc.TargetPath = '{escaped_target}'; "
            f"$sc.Arguments = '{escaped_args}'; "
            f"$sc.IconLocation = '{escaped_icon}'; "
            "$sc.Save()"
        )
        subprocess.run([ps, "-NoProfile", "-Command", script], check=False, capture_output=True)
        if shortcut_path.is_file():
            return
    shortcut_path.write_text(
        f"[InternetShortcut]\nURL=file:///{target_exe}\nIconFile={icon_path}\n",
        encoding="utf-8",
    )


def _resolve_windows_target(executable: str | None) -> tuple[str, str]:
    if executable:
        return executable, ""
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if pythonw.is_file():
        return str(pythonw), "-m llama_mcp_gui"
    scripts_exe = Path(sys.executable).with_name("llama-mcp-gui.exe")
    if scripts_exe.is_file():
        return str(scripts_exe), ""
    return "pythonw.exe", "-m llama_mcp_gui"


def _write_state_marker(marker_path: Path, platform: str, paths: list[Path]) -> None:
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "registered": True,
        "platform": platform,
        "paths": [str(p) for p in paths],
    }
    marker_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def install_desktop_entry(
    *,
    platform: str | None = None,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
    executable: str | None = None,
) -> dict[str, Any]:
    """Install the desktop launcher entry and icon for the target platform."""
    plat = _normalize_platform(platform)
    resolved_home = _resolve_home(home)
    resolved_env = _resolve_env(env)
    artifacts = desktop_artifact_paths(platform=plat, home=resolved_home, env=resolved_env)
    marker = _state_marker_path(plat, resolved_home, resolved_env)

    created_paths: list[Path] = []
    if plat in {"linux", "freebsd"}:
        exec_cmd = _resolve_executable(executable)
        desktop_file = artifacts["desktop_file"]
        icon_file = artifacts["icon_file"]
        desktop_file.parent.mkdir(parents=True, exist_ok=True)
        icon_file.parent.mkdir(parents=True, exist_ok=True)
        desktop_file.write_text(
            "\n".join(
                [
                    "[Desktop Entry]",
                    "Type=Application",
                    "Name=Llama MCP GUI",
                    "Comment=Desktop control plane for llama-mcp-bridge",
                    f"Exec={exec_cmd}",
                    "Icon=llama-mcp-gui",
                    "Terminal=false",
                    "Categories=Development;Utility;",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        icon_file.write_text(_SVG_ICON, encoding="utf-8")
        _run_update_desktop_database(desktop_file.parent)
        created_paths = [desktop_file, icon_file]
    elif plat == "darwin":
        exec_cmd = _resolve_executable(executable)
        info_plist = artifacts["info_plist"]
        exec_file = artifacts["executable_file"]
        icon_file = artifacts["icon_file"]
        info_plist.parent.mkdir(parents=True, exist_ok=True)
        exec_file.parent.mkdir(parents=True, exist_ok=True)
        icon_file.parent.mkdir(parents=True, exist_ok=True)
        plist_data = {
            "CFBundleIdentifier": "com.oakhell.llama-mcp-gui",
            "CFBundleName": "Llama MCP GUI",
            "CFBundleExecutable": "llama-mcp-gui",
            "CFBundleIconFile": "llama-mcp-gui.icns",
            "LSUIElement": False,
        }
        info_plist.write_bytes(plistlib.dumps(plist_data))
        quoted_cmd = " ".join(shlex.quote(part) for part in shlex.split(exec_cmd))
        exec_file.write_text(f"#!/bin/sh\nexec {quoted_cmd} \"$@\"\n", encoding="utf-8")
        exec_file.chmod(0o755)
        icon_file.write_bytes(_ICNS_BYTES)
        created_paths = [artifacts["app_bundle"], info_plist, exec_file, icon_file]
    else:
        shortcut_file = artifacts["shortcut_file"]
        icon_file = artifacts["icon_file"]
        icon_file.parent.mkdir(parents=True, exist_ok=True)
        icon_file.write_bytes(_ICO_BYTES)
        target_exe, arguments = _resolve_windows_target(executable)
        _create_windows_shortcut(shortcut_file, target_exe, arguments, icon_file)
        created_paths = [shortcut_file, icon_file]

    _write_state_marker(marker, plat, created_paths)
    return {
        "action": "install",
        "platform": plat,
        "paths": [str(p) for p in created_paths],
        "marker": str(marker),
    }


def uninstall_desktop_entry(
    *,
    platform: str | None = None,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Remove the desktop launcher entry, icon, and registration marker."""
    plat = _normalize_platform(platform)
    resolved_home = _resolve_home(home)
    resolved_env = _resolve_env(env)
    artifacts = desktop_artifact_paths(platform=plat, home=resolved_home, env=resolved_env)
    marker = _state_marker_path(plat, resolved_home, resolved_env)

    removed_paths: list[str] = []
    if plat in {"linux", "freebsd"}:
        for key in ("desktop_file", "icon_file"):
            p = artifacts[key]
            if p.is_file():
                p.unlink()
                removed_paths.append(str(p))
        _run_update_desktop_database(artifacts["desktop_file"].parent)
    elif plat == "darwin":
        bundle = artifacts["app_bundle"]
        if bundle.exists():
            shutil.rmtree(bundle)
            removed_paths.append(str(bundle))
    else:
        for key in ("shortcut_file", "icon_file"):
            p = artifacts[key]
            if p.is_file():
                p.unlink()
                removed_paths.append(str(p))
        icon_parent = artifacts["icon_file"].parent
        if icon_parent.is_dir() and not any(icon_parent.iterdir()):
            icon_parent.rmdir()

    if marker.is_file():
        marker.unlink()
        removed_paths.append(str(marker))
        if marker.parent.is_dir() and not any(marker.parent.iterdir()):
            marker.parent.rmdir()

    return {
        "action": "uninstall",
        "platform": plat,
        "removed": removed_paths,
        "marker": str(marker),
    }


def ensure_desktop_registered(
    *,
    platform: str | None = None,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
    executable: str | None = None,
) -> dict[str, Any] | None:
    """Register the desktop entry once if the first-run marker does not exist."""
    plat = _normalize_platform(platform)
    resolved_home = _resolve_home(home)
    resolved_env = _resolve_env(env)
    marker = _state_marker_path(plat, resolved_home, resolved_env)
    if marker.is_file():
        return None
    return install_desktop_entry(
        platform=plat,
        home=resolved_home,
        env=resolved_env,
        executable=executable,
    )
