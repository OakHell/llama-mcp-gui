"""Unit tests for 4-OS desktop launcher registration and CLI flags."""

from __future__ import annotations

import json
import os
import plistlib
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from llama_mcp_gui import app
from llama_mcp_gui.desktop_install import (
    desktop_artifact_paths,
    ensure_desktop_registered,
    install_desktop_entry,
    uninstall_desktop_entry,
)


@pytest.mark.parametrize("plat", ["linux", "freebsd"])
def test_linux_and_freebsd_install_and_uninstall(tmp_path: Path, plat: str) -> None:
    res = install_desktop_entry(platform=plat, home=tmp_path, executable="/usr/bin/llama-mcp-gui")
    assert res["action"] == "install"
    assert res["platform"] == plat

    desktop_file = tmp_path / ".local" / "share" / "applications" / "llama-mcp-gui.desktop"
    icon_file = (
        tmp_path / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps" / "llama-mcp-gui.svg"
    )
    marker = tmp_path / ".local" / "state" / "llama-mcp-gui" / "desktop_registered.json"

    assert desktop_file.is_file()
    assert "Exec=/usr/bin/llama-mcp-gui" in desktop_file.read_text(encoding="utf-8")
    assert icon_file.is_file()
    assert "<svg" in icon_file.read_text(encoding="utf-8")
    assert marker.is_file()

    # Idempotent uninstall
    uninstalled = uninstall_desktop_entry(platform=plat, home=tmp_path)
    assert uninstalled["action"] == "uninstall"
    assert not desktop_file.exists()
    assert not icon_file.exists()
    assert not marker.exists()

    # Second uninstall is a clean no-op
    uninstalled_again = uninstall_desktop_entry(platform=plat, home=tmp_path)
    assert uninstalled_again["removed"] == []


def test_macos_install_and_uninstall(tmp_path: Path) -> None:
    res = install_desktop_entry(platform="darwin", home=tmp_path, executable="/opt/bin/llama-mcp-gui")
    assert res["platform"] == "darwin"

    bundle = tmp_path / "Applications" / "llama-mcp-gui.app"
    info_plist = bundle / "Contents" / "Info.plist"
    exec_file = bundle / "Contents" / "MacOS" / "llama-mcp-gui"
    icon_file = bundle / "Contents" / "Resources" / "llama-mcp-gui.icns"

    assert info_plist.is_file()
    plist_data = plistlib.loads(info_plist.read_bytes())
    assert plist_data["CFBundleIdentifier"] == "com.oakhell.llama-mcp-gui"
    assert plist_data["CFBundleName"] == "Llama MCP GUI"
    assert plist_data["CFBundleExecutable"] == "llama-mcp-gui"
    assert plist_data["LSUIElement"] is False

    assert exec_file.is_file()
    mode = exec_file.stat().st_mode
    if os.name != "nt":
        assert mode & stat.S_IXUSR
    assert "/opt/bin/llama-mcp-gui" in exec_file.read_text(encoding="utf-8")
    assert icon_file.is_file()
    assert icon_file.read_bytes().startswith(b"icns")

    uninstall_desktop_entry(platform="darwin", home=tmp_path)
    assert not bundle.exists()


def test_windows_install_and_uninstall(tmp_path: Path) -> None:
    appdata = tmp_path / "Roaming"
    localappdata = tmp_path / "Local"
    env = {"APPDATA": str(appdata), "LOCALAPPDATA": str(localappdata)}

    res = install_desktop_entry(platform="win32", home=tmp_path, env=env)
    assert res["platform"] == "win32"

    lnk = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "llama-mcp-gui.lnk"
    ico = localappdata / "llama-mcp-gui" / "llama-mcp-gui.ico"
    marker = localappdata / "llama-mcp-gui" / "desktop_registered.json"

    assert lnk.is_file()
    assert ico.is_file()
    assert marker.is_file()

    uninstall_desktop_entry(platform="win32", home=tmp_path, env=env)
    assert not lnk.exists()
    assert not ico.exists()
    assert not marker.exists()
    assert not (localappdata / "llama-mcp-gui").exists()


def test_ensure_desktop_registered_runs_once(tmp_path: Path) -> None:
    first = ensure_desktop_registered(platform="linux", home=tmp_path, executable="/usr/bin/llama-mcp-gui")
    assert first is not None
    assert first["action"] == "install"

    second = ensure_desktop_registered(platform="linux", home=tmp_path, executable="/usr/bin/llama-mcp-gui")
    assert second is None


def test_unsupported_platform_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Unsupported platform"):
        desktop_artifact_paths(platform="plan9", home=tmp_path)


def test_app_cli_install_and_uninstall_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))

    rc_install = app.main(["--install-desktop", "--json"])
    assert rc_install == 0
    out_install = json.loads(capsys.readouterr().out)
    assert out_install["action"] == "install"

    rc_uninstall = app.main(["--uninstall-desktop", "--json"])
    assert rc_uninstall == 0
    out_uninstall = json.loads(capsys.readouterr().out)
    assert out_uninstall["action"] == "uninstall"


def test_app_cli_no_register_desktop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr("llama_mcp_gui.ui_shell.launch_gui", lambda **_kw: 0)

    rc = app.main(["--no-register-desktop"])
    assert rc == 0
    marker = tmp_path / ".local" / "state" / "llama-mcp-gui" / "desktop_registered.json"
    assert not marker.exists()


def test_windows_env_fallback_and_target_variants(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Omitted APPDATA / LOCALAPPDATA falls back to home / AppData / ...
    res = install_desktop_entry(platform="win32", home=tmp_path, env={})
    assert res["platform"] == "win32"
    lnk = tmp_path / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "llama-mcp-gui.lnk"
    ico = tmp_path / "AppData" / "Local" / "llama-mcp-gui" / "llama-mcp-gui.ico"
    assert lnk.is_file()
    assert ico.is_file()

    # Non-empty icon parent directory is preserved on uninstall
    extra = ico.parent / "keep.txt"
    extra.write_text("keep", encoding="utf-8")
    uninstall_desktop_entry(platform="win32", home=tmp_path, env={})
    assert not lnk.exists()
    assert not ico.exists()
    assert ico.parent.is_dir()

    # Explicit executable on Windows
    res_exec = install_desktop_entry(
        platform="win32",
        home=tmp_path,
        env={},
        executable="C:\\Program Files\\llama-mcp-gui.exe",
    )
    assert res_exec["action"] == "install"

    # pythonw.exe / llama-mcp-gui.exe sibling detection
    fake_bin = tmp_path / "venv"
    fake_bin.mkdir()
    fake_python = fake_bin / "python.exe"
    fake_python.write_text("", encoding="utf-8")
    monkeypatch.setattr("llama_mcp_gui.desktop_install.sys.executable", str(fake_python))

    pythonw = fake_bin / "pythonw.exe"
    pythonw.write_text("", encoding="utf-8")
    install_desktop_entry(platform="win32", home=tmp_path, env={})
    raw_pythonw = lnk.read_bytes()
    assert b"pythonw.exe" in raw_pythonw or "pythonw.exe".encode("utf-16-le") in raw_pythonw

    pythonw.unlink()
    scripts_exe = fake_bin / "llama-mcp-gui.exe"
    scripts_exe.write_text("", encoding="utf-8")
    install_desktop_entry(platform="win32", home=tmp_path, env={})
    raw_exe = lnk.read_bytes()
    assert b"llama-mcp-gui.exe" in raw_exe or "llama-mcp-gui.exe".encode("utf-16-le") in raw_exe

    scripts_exe.unlink()
    install_desktop_entry(platform="win32", home=tmp_path, env={})
    raw_fallback = lnk.read_bytes()
    assert b"pythonw.exe" in raw_fallback or "pythonw.exe".encode("utf-16-le") in raw_fallback


def test_update_desktop_database_and_executable_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def fake_which(name: str) -> str | None:
        if name == "update-desktop-database":
            return "/usr/bin/update-desktop-database"
        return None

    def fake_run(cmd: list[str], **_kwargs: object) -> None:
        calls.append(cmd)
        raise OSError("simulated failure")

    monkeypatch.setattr(shutil, "which", fake_which)
    monkeypatch.setattr(subprocess, "run", fake_run)

    res = install_desktop_entry(platform="linux", home=tmp_path)
    assert res["action"] == "install"
    assert calls and calls[0][0] == "/usr/bin/update-desktop-database"

    # Also test macOS uninstall when bundle does not exist
    mac_res = uninstall_desktop_entry(platform="darwin", home=tmp_path)
    assert all("llama-mcp-gui.app" not in p for p in mac_res["removed"])

    # Also test Windows uninstall when shortcut/icon do not exist
    win_res = uninstall_desktop_entry(platform="win32", home=tmp_path, env={})
    assert all("llama-mcp-gui.lnk" not in p for p in win_res["removed"])

    # Test _resolve_executable when shutil.which("llama-mcp-gui") finds a binary
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/local/bin/llama-mcp-gui" if name == "llama-mcp-gui" else None)
    linux_res = install_desktop_entry(platform="linux", home=tmp_path)
    assert linux_res["action"] == "install"


def test_app_cli_install_uninstall_plain_and_auto_register(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    appdata = tmp_path / "AppData" / "Roaming"
    localappdata = tmp_path / "AppData" / "Local"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("LOCALAPPDATA", str(localappdata))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))

    assert app.main(["--install-desktop"]) == 0
    assert "Installed desktop entry" in capsys.readouterr().out

    assert app.main(["--uninstall-desktop"]) == 0
    assert "Uninstalled desktop entry" in capsys.readouterr().out

    # Default invocation auto-registers once
    monkeypatch.setattr("llama_mcp_gui.ui_shell.launch_gui", lambda **_kw: 0)
    assert app.main([]) == 0
    posix_marker = tmp_path / ".local" / "state" / "llama-mcp-gui" / "desktop_registered.json"
    win_marker = localappdata / "llama-mcp-gui" / "desktop_registered.json"
    assert posix_marker.is_file() or win_marker.is_file()
