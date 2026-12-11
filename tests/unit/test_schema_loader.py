"""Unit tests for schema_loader and headless app CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from llama_mcp_gui import __version__, app
from llama_mcp_gui.schema_loader import default_schema_path, load_schema


def test_load_vendored_schema() -> None:
    path = default_schema_path()
    assert path.is_file()
    data = load_schema()
    assert isinstance(data, dict)
    assert data


def test_load_custom_schema(tmp_path: Path) -> None:
    custom = tmp_path / "custom-schema.json"
    custom.write_text(json.dumps({"schema_version": "1.0"}), encoding="utf-8")
    data = load_schema(custom)
    assert data == {"schema_version": "1.0"}


def test_load_missing_schema_raises(tmp_path: Path) -> None:
    missing = tmp_path / "missing.json"
    with pytest.raises(FileNotFoundError):
        load_schema(missing)


def test_load_invalid_json_raises(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid JSON"):
        load_schema(bad)


def test_load_non_object_schema_raises(tmp_path: Path) -> None:
    arr = tmp_path / "arr.json"
    arr.write_text("[]", encoding="utf-8")
    with pytest.raises(TypeError, match="JSON object"):
        load_schema(arr)


def test_app_version(capsys: pytest.CaptureFixture[str]) -> None:
    rc = app.main(["--version"])
    assert rc == 0
    captured = capsys.readouterr()
    assert __version__ in captured.out


def test_app_check_schema_success(capsys: pytest.CaptureFixture[str]) -> None:
    rc = app.main(["--check-schema"])
    assert rc == 0
    captured = capsys.readouterr()
    assert "Schema OK" in captured.out


def test_app_check_schema_failure(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "missing.json"
    rc = app.main(["--schema", str(missing), "--check-schema"])
    assert rc == 1
    captured = capsys.readouterr()
    assert "Error:" in captured.err


def test_app_default_launches_gui(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[dict[str, object]] = []
    monkeypatch.setattr(
        "llama_mcp_gui.ui_shell.launch_gui",
        lambda **kw: called.append(kw) or 0,
    )
    rc = app.main(["--no-register-desktop"])
    assert rc == 0
    assert called == [{"bridge_url": "http://127.0.0.1:8080", "workspace": None, "poll_interval": 2.0, "debug": False}]
