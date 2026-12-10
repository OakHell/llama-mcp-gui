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


def test_pyproject_does_not_declare_numpy() -> None:
    import tomllib
    from pathlib import Path

    pyproject = Path(__file__).resolve().parent.parent.parent / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    deps = [str(d).lower() for d in data.get("project", {}).get("dependencies", [])]
    assert all("numpy" not in d for d in deps), f"Unexpected numpy dependency in {deps}"
