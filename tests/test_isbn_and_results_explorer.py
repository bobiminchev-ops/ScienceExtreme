"""Offline pytest suite for core/isbn_utils.py, Primary_ID_Raw preservation, and core/results_explorer.py."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import openpyxl
import pandas as pd
from core.isbn_utils import (
    HAS_STDNUM,
    detect_isbn_columns,
    extract_copyable_id,
    is_valid_isbn,
    is_valid_issn,
    repair_isbn_cell,
    repair_isbn_in_dataframe,
)
from core.nacid_catalog_browser import filter_catalog_venues, normalize_catalog_dataframe
from core.results_explorer import (
    discover_session_tables,
    export_filtered_dataframe,
    extract_row_actions,
    filter_and_sort_dataframe,
    find_latest_session_dir,
    pick_filter_columns,
    select_display_columns,
    slice_page,
    summarize_table_kpi,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_isbn_and_issn_checksum_validators():
    assert is_valid_isbn("9789542112198") is True
    assert is_valid_isbn("ISBN:9789542112198") is True
    assert is_valid_isbn("0306406152") is True
    assert is_valid_isbn("9789542112199") is False
    assert is_valid_isbn("12345") is False

    assert is_valid_issn("1314-9490") is True
    assert is_valid_issn("ISSN:1314-9490") is True
    assert is_valid_issn("1314-9491") is False


def test_repair_isbn_cell_formatting_and_invalid_protection():
    # Pure ISSN is left untouched
    assert repair_isbn_cell("ISSN:1314-9490") == ("ISSN:1314-9490", "not_isbn")
    # Invalid checksum is never silently altered
    assert repair_isbn_cell("ISBN:9789542112199") == ("ISBN:9789542112199", "invalid")

    repaired, status = repair_isbn_cell("ISBN:9789542112198")
    if HAS_STDNUM:
        assert repaired == "ISBN:978-954-21-1219-8"
        assert status == "fixed"
        multi, multi_status = repair_isbn_cell("9789542112198; 0306406152", preserve_prefix=False)
        assert "978-954-21-1219-8" in multi and "0-306-40615-2" in multi
        assert multi_status == "fixed"


def test_extract_copyable_id_strips_prefix_and_formats():
    code, kind, is_ok = extract_copyable_id("ISBN:9789542112198", "")
    assert kind == "ISBN" and is_ok is True and not code.startswith("ISBN:")
    if HAS_STDNUM:
        assert code == "978-954-21-1219-8"

    issn_code, issn_kind, issn_ok = extract_copyable_id("ISSN:1314-9490", "1314-9490")
    assert (issn_code, issn_kind, issn_ok) == ("1314-9490", "ISSN", True)

    bad_code, bad_kind, bad_ok = extract_copyable_id("ISBN:9789542112199", "")
    assert (bad_code, bad_kind, bad_ok) == ("9789542112199", "ISBN", False)


def test_dataframe_isbn_repair_preserves_raw_and_survives_nacid_filter():
    df_raw = normalize_catalog_dataframe(
        pd.DataFrame(
            {
                "Primary_ID": ["ISBN:9789542112198", "ISSN:1314-9490", "ISBN:9789542112199"],
                "ISSN_All": ["", "1314-9490", ""],
                "Venue_Sample_Name": ["УИ Паисий Хилендарски", "Научни трудове", "Сгрешен ISBN"],
                "Research_Areas": ["3.9.", "3.9.", "4.4."],
                "Records_Count": [2, 5, 1],
            }
        )
    )
    assert detect_isbn_columns(df_raw) == ["Primary_ID"]

    repaired, stats = repair_isbn_in_dataframe(df_raw, target_columns=["Primary_ID"])
    assert "Primary_ID_Raw" in repaired.columns
    assert repaired.loc[0, "Primary_ID_Raw"] == "ISBN:9789542112198"
    assert repaired.loc[2, "Primary_ID"] == "ISBN:9789542112199"
    assert stats["invalid"] == 1

    # Re-running repair must never overwrite the original Primary_ID_Raw
    repaired_again, _ = repair_isbn_in_dataframe(repaired, target_columns=["Primary_ID"])
    assert repaired_again.loc[0, "Primary_ID_Raw"] == "ISBN:9789542112198"

    # NACID Catalog Browser preserves Primary_ID_Raw and matches compact raw queries
    filtered = filter_catalog_venues(repaired, issn_query="9789542112198")
    assert len(filtered) == 1
    assert "Primary_ID_Raw" in filtered.columns
    assert filtered.loc[0, "Primary_ID_Raw"] == "ISBN:9789542112198"


def test_results_explorer_pagination_filtering_kpi_and_actions(tmp_path: Path):
    df = pd.DataFrame(
        {
            "Record_ID": [f"BK_{i:04d}" for i in range(550)],
            "Destination": ["Burgas" if i % 2 == 0 else "Varna" for i in range(550)],
            "Property_Name": [f"Hotel {i}" for i in range(550)],
            "ADR_EUR": [60.0 + (i % 80) for i in range(550)],
            "Overall_Rating_Norm_10": [8.2 + (i % 10) * 0.1 for i in range(550)],
            "Virtual_Reception_Class": ["Hybrid" if i % 5 == 0 else "Traditional" for i in range(550)],
            "Latitude": [42.5048 for _ in range(550)],
            "Longitude": [27.4626 for _ in range(550)],
            "Property_URL": [f"https://www.booking.com/hotel/bg/h-{i}.html" for i in range(550)],
        }
    )

    disp_cols = select_display_columns(df, "booking", "Dataset_Unified_booking")
    assert "Property_Name" in disp_cols and "ADR_EUR" in disp_cols
    f1, _ = pick_filter_columns(df)
    assert f1 is not None

    filtered = filter_and_sort_dataframe(
        df, query="Hotel 10", filter1_col="Destination", filter1_val="Burgas", sort_by="ADR_EUR", ascending=False
    )
    assert len(filtered) > 0

    p1, cur1, total_pages = slice_page(df, 1, 200)
    p3, cur3, _ = slice_page(df, 3, 200)
    assert len(p1) == 200 and cur1 == 1 and total_pages == 3
    assert len(p3) == 150 and cur3 == 3

    kpi_bg = summarize_table_kpi(df, len(df), "booking", "Dataset_Unified_booking", lang="bg")
    assert "550 / 550" in kpi_bg and "€" in kpi_bg

    actions = extract_row_actions(df.iloc[0].to_dict())
    assert actions["url"].startswith("https://")
    assert actions["gps"] == "42.5048, 27.4626"

    out_xlsx = export_filtered_dataframe(filtered, tmp_path / "out.xlsx")
    out_csv = export_filtered_dataframe(filtered, tmp_path / "out.csv")
    assert out_xlsx.exists() and out_csv.exists()
    wb = openpyxl.load_workbook(out_xlsx)
    assert wb.sheetnames == ["Filtered_Results"]
    wb.close()


def test_results_explorer_strict_platform_isolation_and_table_discovery(tmp_path: Path):
    s_eu = tmp_path / "ScienceExtreme_eurostat_aviation_20261228_123557"
    s_eu.mkdir()
    (s_eu / "Eurostat_Monthly_Panel.csv").write_text("Airport_Code,Year\nBG_LBBG,2026\n", encoding="utf-8-sig")

    s_bk = tmp_path / "ScienceExtreme_booking_20261228_130000"
    s_bk.mkdir()
    (s_bk / "Dataset_Unified_booking.csv").write_text("Record_ID,Property_Name\nBK_1,Hotel A\n", encoding="utf-8-sig")
    (s_bk / "ReviewExtreme_Reviews.csv").write_text("Record_ID,Review_Title\nBK_1,Great\n", encoding="utf-8-sig")
    (s_bk / "Anonymization_Key_CONFIDENTIAL.xlsx").write_bytes(b"secret")

    tables = discover_session_tables(s_bk)
    assert [t["label"] for t in tables] == ["Dataset_Unified_booking", "ReviewExtreme_Reviews"]

    # Strict platform isolation: never fall back to another platform's session folder
    assert find_latest_session_dir("eurostat_aviation", [tmp_path]) == s_eu.resolve()
    assert find_latest_session_dir("booking", [tmp_path]) == s_bk.resolve()
    assert find_latest_session_dir("nacid_ras", [tmp_path]) is None
    assert find_latest_session_dir("google_maps", [tmp_path]) is None
    assert find_latest_session_dir("ntr_bulgaria", [tmp_path]) is None


def test_gui_wiring_and_locale_keys_for_isbn_and_results_explorer():
    for rel in ("gui/app.py", "gui/tabs/tab_journals.py", "gui/tabs/tab_results.py"):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        ast.parse(src)

    bg = json.loads((REPO_ROOT / "locales" / "bg.json").read_text(encoding="utf-8"))
    en = json.loads((REPO_ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    required = {
        "tab_results",
        "isbn_btn_fix",
        "isbn_fix_report",
        "isbn_raw_label",
        "isbn_copied_invalid",
        "jrn_btn_copy_isbn",
        "res_title",
        "res_btn_copy_id",
        "res_btn_copy_url",
        "res_btn_copy_gps",
        "res_btn_copy_row",
    }
    assert required.issubset(bg.keys())
    assert required.issubset(en.keys())
