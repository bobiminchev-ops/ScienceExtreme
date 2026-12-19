"""ScienceExtreme Public Python API — Reproducible Quickstart Example.

Demonstrates programmatic discovery, metadata inspection, DataFrame fetching,
and scientific package export using ``import scienceextreme as se``.

Usage:
    # Run offline with a synthetic Eurostat fixture (no internet required):
    python examples/quickstart_api.py --offline

    # Run a live zero-browser Eurostat Tourism query (Bulgaria & Burgas NUTS 3):
    python examples/quickstart_api.py --live eurostat_tourism

    # Run a live zero-browser Eurostat Aviation query (Burgas & Varna airports):
    python examples/quickstart_api.py --live eurostat_aviation
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import scienceextreme as se


def _configure_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def run_offline_demo() -> None:
    """Run a deterministic offline demonstration using mocked Eurostat data."""
    print(f"=== ScienceExtreme {se.__version__} — Public Python API Offline Demo ===")
    print(f"Registered connectors ({len(se.list_connectors())}):")
    for cid, name in se.list_connectors().items():
        print(f"  - {cid:22s}: {name}")

    info = se.describe_connector("eurostat_aviation")
    print("\nConnector metadata (`eurostat_aviation`):")
    print(f"  Requires browser : {info['requires_browser']}")
    print(f"  Datasets         : {info['datasets']}")
    print(f"  Output tables    : {info['tables']}")

    mock_rows = [
        {"Dataset": "avia_tf_apal", "freq": "M", "unit": "PAS", "tra_meas": "PAS_CRD", "airline": "TOTAL", "rep_airp": "BG_LBBG", "time": f"2024-{m:02d}", "Value": val}
        for m, val in enumerate(
            [2000, 1500, 5000, 20000, 90000, 350000, 520000, 510000, 280000, 40000, 3000, 3500],
            start=1,
        )
    ]

    with patch(
        "connectors.eurostat_aviation.connector.EurostatAviationConnector.fetch_airport_dataset",
        new=AsyncMock(return_value=(mock_rows, {"updated": "2026-12-01"}, "https://mock.eurostat/avia_tf_apal")),
    ):
        tables = se.fetch(
            "eurostat_aviation",
            destinations=["BG_LBBG"],
            start_year=2024,
            end_year=2024,
            include_avia_paoa=False,
            return_all_tables=True,
        )
        print("\nMonthly panel preview (top 5 rows):")
        print(tables["monthly"][["Airport_Code", "Time_Period", "Passengers_Total"]].head(5).to_string(index=False))

        print("\nAnnual seasonality (SCI_summer / SCI_winter):")
        print(
            tables["annual"][
                ["Airport_Code", "Year", "Annual_Passengers", "SCI_Summer_Pct", "SCI_Winter_Pct"]
            ].to_string(index=False)
        )

        with tempfile.TemporaryDirectory(prefix="se_quickstart_") as td:
            exported = se.export_package(
                "eurostat_aviation",
                destinations=["BG_LBBG"],
                output_dir=Path(td),
                start_year=2024,
                end_year=2024,
                include_avia_paoa=False,
                language="en",
            )
            print("\nExported scientific package artifacts:")
            for key, path in exported.items():
                if path is not None:
                    print(f"  - {key:14s}: {Path(path).name}")


def run_live_demo(connector_id: str, output_dir: Path | None) -> None:
    """Run a live zero-browser API query for a selected connector."""
    print(f"=== ScienceExtreme {se.__version__} — Live API Query ({connector_id}) ===")
    if connector_id == "eurostat_tourism":
        destinations = ["BG", "BG341"]
        kwargs = {"start_year": 2023, "end_year": 2025}
    elif connector_id == "eurostat_aviation":
        destinations = ["BG_LBBG", "BG_LBWN"]
        kwargs = {"start_year": 2023, "end_year": 2025}
    elif connector_id == "nsi_bulgaria":
        destinations = ["BG", "BG341"]
        kwargs = {"start_year": 2023, "end_year": 2025, "include_tourism": True}
    elif connector_id == "eu_tourism_dashboard":
        destinations = ["BG", "BG34", "BG341"]
        kwargs = {
            "start_year": 2022,
            "end_year": 2025,
            "include_green": True,
            "include_digital": False,
            "include_socio_economic": False,
            "include_descriptors": False,
        }
    else:
        raise ValueError(
            f"Live quickstart preset not configured for '{connector_id}'. "
            "Try: eurostat_tourism, eurostat_aviation, nsi_bulgaria, or eu_tourism_dashboard."
        )

    if output_dir is not None:
        exported = se.export_package(
            connector_id,
            destinations=destinations,
            output_dir=output_dir,
            language="en",
            log_callback=print,
            **kwargs,
        )
        print("\nSaved package to:", exported["session_dir"])
    else:
        df = se.fetch(
            connector_id,
            destinations=destinations,
            log_callback=print,
            **kwargs,
        )
        print(f"\nFetched DataFrame shape: {df.shape}")
        print(df.head(8).to_string(index=False))


def main() -> int:
    _configure_utf8_console()
    parser = argparse.ArgumentParser(description="ScienceExtreme Public Python API Quickstart")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Run offline demonstration with mocked Eurostat data (default when --live is not given)",
    )
    parser.add_argument(
        "--live",
        metavar="CONNECTOR_ID",
        help="Run live API query (eurostat_tourism, eurostat_aviation, nsi_bulgaria, eu_tourism_dashboard)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Optional directory to persist full XLSX/CSV/Methodology export in --live mode",
    )
    args = parser.parse_args()

    if args.live:
        run_live_demo(args.live, args.output_dir)
    else:
        run_offline_demo()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
