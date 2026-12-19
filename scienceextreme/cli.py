"""Command-line interface for ScienceExtreme."""

import argparse
import sys
from scienceextreme import (
    __doi__,
    __version__,
    describe_connector,
    launch_gui,
    list_connectors,
)


def _configure_utf8_console() -> None:
    """Ensure UTF-8 output on Windows consoles with legacy codepages (e.g. cp1252)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def launch_gui_entry() -> None:
    """Console script entry point for `scienceextreme-gui`."""
    _configure_utf8_console()
    launch_gui()


def main(argv=None) -> int:
    _configure_utf8_console()
    parser = argparse.ArgumentParser(
        prog="scienceextreme",
        description="ScienceExtreme — Open-Source Scientific Research Platform for Hospitality & Tourism Data",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"ScienceExtreme {__version__} (DOI: {__doi__})",
    )
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("list", help="List all integrated data connectors")
    p_info = sub.add_parser("info", help="Show capabilities, tables, and options for a connector")
    p_info.add_argument("connector_id", help="Connector identifier (e.g. eurostat_tourism, nsi_bulgaria)")
    sub.add_parser("gui", help="Launch the desktop graphical interface")

    args = parser.parse_args(argv)
    if args.command == "list":
        connectors = list_connectors()
        print(f"ScienceExtreme {__version__} — {len(connectors)} integrated connectors:")
        for cid, name in connectors.items():
            print(f"  - {cid:22s} : {name}")
        return 0

    if args.command == "info":
        try:
            info = describe_connector(args.connector_id)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        mode = "Browser (Playwright)" if info["requires_browser"] else "Direct HTTPS API (Zero-Browser)"
        print(f"{info['name']} [{info['id']}]")
        print(f"  Mode            : {mode}")
        print(f"  Supports Dates  : {info['supports_dates']}")
        print(f"  Supports Reviews: {info['supports_reviews']}")
        print(f"  Output Tables   : {', '.join(info['tables'])}")
        if info["datasets"]:
            preview = ", ".join(info["datasets"][:10])
            suffix = f" ... (+{len(info['datasets']) - 10} more)" if len(info["datasets"]) > 10 else ""
            print(f"  Datasets ({len(info['datasets']):2d})  : {preview}{suffix}")
        print(f"  Default Options : {info['default_options']}")
        return 0

    if args.command == "gui":
        launch_gui()
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
