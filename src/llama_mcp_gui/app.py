"""Headless-safe CLI entrypoint for llama-mcp-gui."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from llama_mcp_gui import __version__
from llama_mcp_gui.schema_loader import load_schema


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="llama-mcp-gui",
        description="Cross-platform ImGui desktop companion for llama-mcp-bridge.",
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="Print the llama-mcp-gui version and exit.",
    )
    parser.add_argument(
        "--schema",
        type=Path,
        default=None,
        help="Path to a custom gui-integration-schema.json file.",
    )
    parser.add_argument(
        "--check-schema",
        action="store_true",
        help="Validate the vendored (or --schema) JSON schema and exit.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the llama-mcp-gui CLI."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.version:
        print(f"llama-mcp-gui {__version__}")
        return 0

    if args.check_schema:
        try:
            load_schema(args.schema)
        except (FileNotFoundError, ValueError, TypeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        print("Schema OK")
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
