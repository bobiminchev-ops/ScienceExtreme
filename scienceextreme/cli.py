"""Command-line interface for ScienceExtreme."""

import argparse
import sys
from scienceextreme import __doi__, __version__, list_connectors, launch_gui


def launch_gui_entry() -> None:
    """Console script entry point for `scienceextreme-gui`."""
    launch_gui()


def main(argv=None) -> int:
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
    sub.add_parser("gui", help="Launch the desktop graphical interface")

    args = parser.parse_args(argv)
    if args.command == "list":
        connectors = list_connectors()
        print(f"ScienceExtreme {__version__} — {len(connectors)} integrated connectors:")
        for cid, name in connectors.items():
            print(f"  - {cid:22s} : {name}")
        return 0
    if args.command == "gui":
        launch_gui()
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
