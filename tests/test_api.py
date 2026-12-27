"""Offline unit tests for the ScienceExtreme public Python API and CLI."""

from __future__ import annotations

import asyncio
import warnings
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pandas as pd

import scienceextreme as se
from scienceextreme.cli import main as cli_main


ALL_CONNECTOR_IDS = (
    "booking",
    "google_maps",
    "eurostat_aviation",
    "eurostat_tourism",
    "eurostat_business",
    "ntr_bulgaria",
    "nsi_bulgaria",
    "oecd_tourism",
    "eu_tourism_dashboard",
    "nacid_ras",
    "nacid_nrs",
)


def test_package_metadata_and_registry():
    assert se.__version__.startswith("2.1.0")
    assert se.__doi__ == "10.5281/zenodo.25038095"
    assert se.__concept_doi__ == "10.5281/zenodo.25038094"
    connectors = se.list_connectors()
    assert len(connectors) == 11
    for cid in ALL_CONNECTOR_IDS:
        assert cid in connectors


def test_describe_connector_all_eleven():
    for cid in ALL_CONNECTOR_IDS:
        info = se.describe_connector(cid)
        assert info["id"] == cid
        assert isinstance(info["name"], str) and info["name"]
        assert isinstance(info["tables"], list) and len(info["tables"]) >= 2
        assert isinstance(info["default_options"], dict)
        if cid in ("booking", "google_maps"):
            assert info["requires_browser"] is True
        else:
            assert info["requires_browser"] is False

    assert len(se.describe_connector("eu_tourism_dashboard")["datasets"]) == 36
    assert len(se.describe_connector("oecd_tourism")["datasets"]) == 7
    assert "avia_tf_apal" in se.describe_connector("eurostat_aviation")["datasets"]


def test_describe_connector_invalid_raises():
    try:
        se.describe_connector("nonexistent_platform")
        raise AssertionError("Expected ValueError for unknown connector")
    except ValueError as exc:
        assert "Unknown connector" in str(exc)


def test_build_session_config_api_connectors():
    cfg_et = se.build_session_config(
        "eurostat_tourism",
        destinations=["BG", "BG341"],
        start_year=2021,
        end_year=2025,
        include_platforms=False,
        language="bg",
    )
    assert [d["name"] for d in cfg_et["destinations"]] == ["BG", "BG341"]
    assert cfg_et["eurostat_tourism"]["start_year"] == 2021
    assert cfg_et["eurostat_tourism"]["end_year"] == 2025
    assert cfg_et["eurostat_tourism"]["include_platforms"] is False
    assert cfg_et["output"]["ui_language"] == "bg"

    cfg_nsi = se.build_session_config(
        "nsi_bulgaria",
        destinations="BG341",
        start_year=2020,
        end_year=2025,
        custom_ids=["612", 1169],
    )
    assert cfg_nsi["destinations"][0]["name"] == "BG341"
    assert cfg_nsi["nsi"]["custom_ids"] == "612, 1169"

    cfg_ntr = se.build_session_config(
        "ntr_bulgaria",
        destinations=["Бургас"],
        fetch_details=False,
        star_category="4",
    )
    assert cfg_ntr["ntr"]["fetch_details"] is False
    assert cfg_ntr["ntr"]["star_category"] == "4"

    cfg_eu = se.build_session_config(
        "eu_tourism_dashboard",
        destinations=["BG", "BG341"],
        start_year=2020,
        end_year=2024,
        include_green=True,
        include_digital=False,
    )
    assert cfg_eu["eu_tourism_dashboard"]["include_digital"] is False

    cfg_ras = se.build_session_config(
        "nacid_ras",
        destinations=["3.9.", "4.4."],
        habilitated_only=True,
        max_profiles=15,
    )
    assert [d["name"] for d in cfg_ras["destinations"]] == ["3.9.", "4.4."]
    assert cfg_ras["nacid_ras"]["habilitated_only"] is True
    assert cfg_ras["nacid_ras"]["max_profiles"] == 15

    cfg_nrs = se.build_session_config(
        "nacid_nrs",
        destinations=["1314-0930"],
        active_only=True,
        fallback_to_cache_on_unavailable=True,
    )
    assert [d["name"] for d in cfg_nrs["destinations"]] == ["1314-0930"]
    assert cfg_nrs["nacid_nrs"]["active_only"] is True
    assert cfg_nrs["nacid_nrs"]["fallback_to_cache_on_unavailable"] is True


def test_build_session_config_browser_and_validation():
    cfg_bk = se.build_session_config(
        "booking",
        destinations=["https://www.booking.com/hotel/bg/serena-palace.html"],
        no_dates=True,
        max_pages=1,
        headless=True,
        review_extreme=True,
        anonymize=True,
    )
    assert cfg_bk["destinations"][0]["is_direct_url"] is True
    assert cfg_bk["filters"]["no_dates"] is True
    assert cfg_bk["compliance"]["headless"] is True
    assert cfg_bk["compliance"]["anonymize"] is True
    assert cfg_bk["review_extreme"]["enabled"] is True

    # Unknown option raises ValueError (prevents silent typos)
    try:
        se.build_session_config("eurostat_tourism", destinations=["BG"], unknown_flag=True)
        raise AssertionError("Expected ValueError for unknown option")
    except ValueError as exc:
        assert "Unknown option" in str(exc)

    # Year range on non-year-range connector raises ValueError
    try:
        se.build_session_config("ntr_bulgaria", start_year=2020)
        raise AssertionError("Expected ValueError for start_year on ntr_bulgaria")
    except ValueError as exc:
        assert "does not use start_year/end_year" in str(exc)


def test_fetch_offline_single_and_all_tables():
    """Verify fetch() returns DataFrames cleanly with mocked Eurostat JSON-stat API."""
    mock_rows = [
        {"Dataset": "avia_tf_apal", "freq": "M", "unit": "PAS", "tra_meas": "PAS_CRD", "airline": "TOTAL", "rep_airp": "BG_LBBG", "time": "2024-07", "Value": 500000.0},
        {"Dataset": "avia_tf_apal", "freq": "M", "unit": "PAS", "tra_meas": "PAS_CRD", "airline": "TOTAL", "rep_airp": "BG_LBBG", "time": "2024-08", "Value": 520000.0},
    ]

    with patch(
        "connectors.eurostat_aviation.connector.EurostatAviationConnector.fetch_airport_dataset",
        new=AsyncMock(return_value=(mock_rows, {"updated": "2026-12-01"}, "https://mock.eurostat/avia")),
    ):
        df = se.fetch(
            "eurostat_aviation",
            destinations=["BG_LBBG"],
            start_year=2024,
            end_year=2024,
            include_avia_paoa=False,
        )
        assert isinstance(df, pd.DataFrame)
        assert len(df) == 2
        assert list(df["Airport_Code"]) == ["BG_LBBG", "BG_LBBG"]
        assert float(df["Passengers_Total"].sum()) == 1020000.0

        tables = se.fetch(
            "eurostat_aviation",
            destinations=["BG_LBBG"],
            start_year=2024,
            end_year=2024,
            include_avia_paoa=False,
            return_all_tables=True,
        )
        assert isinstance(tables, dict)
        assert set(tables.keys()) == {"monthly", "annual", "long"}
        assert len(tables["monthly"]) == 2
        assert len(tables["annual"]) == 1
        assert len(tables["long"]) == 2


def test_fetch_fallback_when_primary_csv_is_empty():
    """When primary block is disabled (empty CSV), fetch() returns the first populated table."""
    mock_rows = [
        {"Dataset": "tour_occ_nin3", "freq": "A", "unit": "NR", "nace_r2": "I551-I553", "c_resid": "TOTAL", "geo": "BG341", "time": "2024", "Value": 8800000.0},
    ]

    with patch(
        "connectors.eurostat_tourism.connector.EurostatTourismConnector.fetch_dataset_batch",
        new=AsyncMock(return_value=(mock_rows, {"updated": "2026-12-01"}, "https://mock.eurostat/tour")),
    ):
        df = se.fetch(
            "eurostat_tourism",
            destinations=["BG341"],
            start_year=2024,
            end_year=2024,
            include_monthly=False,
            include_regional=True,
            include_platforms=False,
        )
        assert isinstance(df, pd.DataFrame)
        assert len(df) == 1
        assert df.loc[0, "Geo_Code"] == "BG341"
        assert float(df.loc[0, "Official_Nights_Total"]) == 8800000.0


def test_export_package_and_running_event_loop(tmp_path=None):
    """Verify export_package() writes XLSX/CSV/Methodology and fetch() works inside an active event loop."""
    import tempfile

    mock_csv = (
        '"VERSIONS","LEVEL_ID","TERRITORY_ID","NAME_HTML","YEAR","DATE","UNIT","VALUE"\n'
        '"2016","2","BG34","Yugoiztochen","2025","2025","perc","97.96"\n'
    )

    with tempfile.TemporaryDirectory() as td:
        out_root = Path(tmp_path) if tmp_path is not None else Path(td)
        with patch(
            "connectors.eu_tourism_dashboard.connector.EUTourismDashboardConnector.fetch_indicator",
            new=AsyncMock(return_value=(mock_csv, None, "https://mock.jrc/data")),
        ):
            exported = se.export_package(
                "eu_tourism_dashboard",
                destinations=["BG34"],
                output_dir=out_root,
                start_year=2024,
                end_year=2025,
                include_green=True,
                include_digital=False,
                include_socio_economic=False,
                include_descriptors=False,
                language="en",
            )
            assert exported["xlsx"] is not None and exported["xlsx"].exists()
            assert exported["csv"] is not None and exported["csv"].exists()
            assert exported["methodology"] is not None and exported["methodology"].exists()
            assert exported["session_dir"] is not None and exported["session_dir"].exists()

            # Simulate Jupyter Notebook (calling sync fetch() while an asyncio loop is already running)
            async def _call_from_running_loop():
                return se.fetch(
                    "eu_tourism_dashboard",
                    destinations=["BG34"],
                    start_year=2024,
                    end_year=2025,
                    include_green=True,
                    include_digital=False,
                    include_socio_economic=False,
                    include_descriptors=False,
                )

            df_jupyter = asyncio.run(_call_from_running_loop())
            assert isinstance(df_jupyter, pd.DataFrame)
            assert len(df_jupyter) == 1
            assert df_jupyter.loc[0, "Territory_ID"] == "BG34"


def test_cli_list_and_info(capsys=None):
    assert cli_main(["list"]) == 0
    assert cli_main(["info", "eurostat_tourism"]) == 0
    assert cli_main(["info", "unknown_connector_xyz"]) == 2


def test_zero_syntax_warnings_in_core_and_connectors():
    repo_root = Path(__file__).resolve().parent.parent
    found = []
    for folder in ("scienceextreme", "core", "connectors"):
        root = repo_root / folder
        if not root.exists():
            continue
        for py_file in sorted(root.rglob("*.py")):
            src = py_file.read_text(encoding="utf-8")
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                compile(src, str(py_file), "exec")
            for w in caught:
                if issubclass(w.category, (SyntaxWarning, DeprecationWarning)) and "invalid escape sequence" in str(w.message):
                    found.append(f"{py_file.relative_to(repo_root)}:{w.lineno}: {w.message}")
    assert found == [], f"Unexpected escape sequence warnings: {found}"
