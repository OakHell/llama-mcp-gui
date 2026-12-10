"""Documentation and version-parity guardrail tests for llama-mcp-gui."""

from __future__ import annotations

import tomllib
from pathlib import Path

from llama_mcp_gui import __version__

ROOT = Path(__file__).resolve().parent.parent.parent


def _project_version() -> str:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def test_version_parity_across_pyproject_package_roadmap_and_security() -> None:
    version = _project_version()
    assert __version__ == version

    roadmap = (ROOT / "ROADMAP.md").read_text(encoding="utf-8")
    assert f"### `v{version}`" in roadmap

    major_minor = ".".join(version.split(".")[:2])
    security_doc = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert f"`{major_minor}.x`" in security_doc, f"SECURITY.md missing supported version {major_minor}.x"

    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## [{version}]" in changelog


def test_console_and_gui_scripts_documented_in_readme() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = set(pyproject["project"]["scripts"].keys()) | set(pyproject["project"]["gui-scripts"].keys())
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for script in scripts:
        assert script in readme, f"Script {script!r} not documented in README.md"


def test_docs_index_links_existing_files() -> None:
    index = (ROOT / "docs" / "index.md").read_text(encoding="utf-8")
    assert "gui-integration.md" in index
    assert (ROOT / "docs" / "gui-integration.md").is_file()
