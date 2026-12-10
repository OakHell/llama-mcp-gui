"""Load and validate the vendored or user-supplied GUI integration schema."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def default_schema_path() -> Path:
    """Return the path to the vendored ``gui-integration-schema.json``."""
    return Path(__file__).resolve().parent / "data" / "gui-integration-schema.json"


def load_schema(path: Path | None = None) -> dict[str, Any]:
    """Load and validate a GUI integration schema JSON file."""
    target = path if path is not None else default_schema_path()
    if not target.is_file():
        raise FileNotFoundError(f"Schema file not found: {target}")
    try:
        raw = target.read_text(encoding="utf-8")
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in schema file {target}: {exc}") from exc
    if not isinstance(data, dict):
        raise TypeError(f"Schema root must be a JSON object in {target}")
    return data
