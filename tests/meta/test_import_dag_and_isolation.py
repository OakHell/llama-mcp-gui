"""Import-order safety, DAG, and headless isolation tests for llama-mcp-gui."""

from __future__ import annotations

import subprocess
import sys

import pytest

HEADLESS_MODULES = (
    "llama_mcp_gui",
    "llama_mcp_gui.schema_loader",
    "llama_mcp_gui.desktop_install",
    "llama_mcp_gui.bridge_client",
    "llama_mcp_gui.ipc_client",
    "llama_mcp_gui.theme",
    "llama_mcp_gui.app",
)

GUI_MODULES = ("slimgui", "glfw", "OpenGL")


@pytest.mark.parametrize("module_name", HEADLESS_MODULES)
def test_module_imports_cleanly_in_isolation(module_name: str) -> None:
    proc = subprocess.run(
        [sys.executable, "-c", f"import {module_name}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Failed importing {module_name}: {proc.stderr}"


@pytest.mark.parametrize("module_name", HEADLESS_MODULES)
def test_headless_modules_do_not_import_gui_stack(module_name: str) -> None:
    code = (
        f"import sys, {module_name}; "
        f"loaded = [m for m in {GUI_MODULES!r} if m in sys.modules]; "
        "assert not loaded, f'Unexpected GUI imports: {loaded}'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


@pytest.mark.parametrize(
    "module_name",
    (
        "llama_mcp_gui.ui_shell",
        "llama_mcp_gui.views.dashboard",
        "llama_mcp_gui.views.chat_view",
        "llama_mcp_gui.views.models_view",
        "llama_mcp_gui.views.config_view",
        "llama_mcp_gui.views.enterprise_view",
        "llama_mcp_gui.views.settings_view",
    ),
)
def test_ui_modules_import_cleanly_in_isolation(module_name: str) -> None:
    proc = subprocess.run(
        [sys.executable, "-c", f"import {module_name}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Failed importing {module_name}: {proc.stderr}"


@pytest.mark.parametrize("module_name", HEADLESS_MODULES)
def test_headless_modules_do_not_import_numpy(module_name: str) -> None:
    code = (
        f"import sys, {module_name}; "
        "assert 'numpy' not in sys.modules, f'Unexpected numpy import in {module_name}'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_no_ttf_files_tracked_in_git() -> None:
    import shutil
    from pathlib import Path

    git_bin = shutil.which("git")
    if git_bin is not None:
        proc = subprocess.run(
            [git_bin, "ls-files", "*.ttf"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0
        assert proc.stdout.strip() == "", f"Tracked .ttf files found: {proc.stdout}"
    else:
        root = Path(__file__).resolve().parent.parent.parent
        allowed = root / "src" / "llama_mcp_gui" / "assets" / "fonts"
        bad = [
            p
            for p in root.rglob("*.ttf")
            if allowed not in p.parents and ".venv" not in p.parts and ".git" not in p.parts
        ]
        assert not bad, f"Unexpected .ttf files found: {bad}"
