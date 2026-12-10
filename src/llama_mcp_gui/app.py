"""Headless-safe CLI entrypoint for llama-mcp-gui."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from llama_mcp_gui import __version__
from llama_mcp_gui.desktop_install import (
    ensure_desktop_registered,
    install_desktop_entry,
    uninstall_desktop_entry,
)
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
    parser.add_argument(
        "--install-desktop",
        action="store_true",
        help="Install the OS desktop launcher entry and icon, then exit.",
    )
    parser.add_argument(
        "--uninstall-desktop",
        action="store_true",
        help="Remove the OS desktop launcher entry, icon, and marker, then exit.",
    )
    parser.add_argument(
        "--no-register-desktop",
        action="store_true",
        help="Skip automatic first-run desktop launcher registration.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Emit machine-readable JSON output for desktop registration commands.",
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

    if args.install_desktop:
        result = install_desktop_entry()
        if args.json_output:
            print(json.dumps(result))
        else:
            print(f"Installed desktop entry for {result['platform']}")
        return 0

    if args.uninstall_desktop:
        result = uninstall_desktop_entry()
        if args.json_output:
            print(json.dumps(result))
        else:
            print(f"Uninstalled desktop entry for {result['platform']}")
        return 0

    if not args.no_register_desktop:
        ensure_desktop_registered()

    parser.print_help()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
