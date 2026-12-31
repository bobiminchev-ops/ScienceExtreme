"""Offline unit tests for the Used Journals interactive browser engine and GUI wiring."""

from __future__ import annotations

import ast
import json
import os
import re
import time
from pathlib import Path

import openpyxl
import pandas as pd

from core.nacid_catalog_browser import (
    CATALOG_COLUMNS,
    apply_nrs_cache_to_catalog,
    find_latest_nrs_cache,
    export_filtered_catalog,
    extract_filter_options,
    filter_catalog_venues,
    find_latest_ras_catalog,
    format_year_span,
    load_catalog_venues,
    summarize_filtered_catalog,
)


ROOT = Path(__file__).resolve().parent.parent


def _sample_catalog_df() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "Catalog_Key": "ISSN:1314-0930",
                "Primary_ID": "ISSN:1314-0930",
                "ISSN_All": "1314-0930; 2534-8957",
                "Venue_Sample_Name": "Journal of Tourism Studies",
                "Publisher_Sample": "UNWE Publishing Complex",
                "Publication_Types": "Списание",
                "Research_Areas": "3.9.; 3.8.",
                "Records_Count": 14,
                "Unique_Profiles_Count": 6,
                "Year_Min": 2019,
                "Year_Max": 2025,
                "Index_Claims": "Scopus; CEEOL",
                "MNI_Recognized_Count": 9,
                "MNI_Indicators": "Г: Статии в реферирани издания",
                "In_NRS": "YES",
                "NRS_Official_Title": "Journal of Tourism Studies (Official)",
                "Records_With_Errors": 1,
            },
            {
                "Catalog_Key": "ISSN:1310-1331",
                "Primary_ID": "ISSN:1310-1331",
                "ISSN_All": "1310-1331",
                "Venue_Sample_Name": "Geologica Balcanica",
                "Publisher_Sample": "Prof. Marin Drinov Publishing House",
                "Publication_Types": "Списание",
                "Research_Areas": "4.4.",
                "Records_Count": 22,
                "Unique_Profiles_Count": 11,
                "Year_Min": 2015,
                "Year_Max": 2024,
                "Index_Claims": "WoS; Scopus",
                "MNI_Recognized_Count": 18,
                "MNI_Indicators": "В: Монографии; Г: Реферирани",
                "In_NRS": "YES",
                "NRS_Official_Title": "Geologica Balcanica",
                "Records_With_Errors": 0,
            },
            {
                "Catalog_Key": "ISSN:0861-9344",
                "Primary_ID": "ISSN:0861-9344",
                "ISSN_All": "0861-9344",
                "Venue_Sample_Name": "Научни трудове на УНСС",
                "Publisher_Sample": "Издателски комплекс - УНСС",
                "Publication_Types": "Списание",
                "Research_Areas": "3.8.; 3.7.",
                "Records_Count": 8,
                "Unique_Profiles_Count": 5,
                "Year_Min": 2020,
                "Year_Max": 2024,
                "Index_Claims": "НРС; RePEc",
                "MNI_Recognized_Count": 4,
                "MNI_Indicators": "Г: Нереферирани издания",
                "In_NRS": "NO",
                "NRS_Official_Title": "",
                "Records_With_Errors": 2,
            },
            {
                "Catalog_Key": "ISBN:9780306406157",
                "Primary_ID": "ISBN:9780306406157",
                "ISSN_All": "",
                "Venue_Sample_Name": "Transport Logistics Conference Proceedings",
                "Publisher_Sample": "Technical University Press",
                "Publication_Types": "Сборник",
                "Research_Areas": "5.5.; 5.1.",
                "Records_Count": 3,
                "Unique_Profiles_Count": 2,
                "Year_Min": 2023,
                "Year_Max": 2023,
                "Index_Claims": "",
                "MNI_Recognized_Count": 0,
                "MNI_Indicators": "",
                "In_NRS": "NOT_CHECKED",
                "NRS_Official_Title": "",
                "Records_With_Errors": 1,
            },
        ]
    )


def test_load_catalog_from_csv_xlsx_legacy_and_session_dir(tmp_path: Path):
    df_src = _sample_catalog_df()

    # 1. Load directly from CSV
    csv_path = tmp_path / "NACID_RAS_Catalog_Venues.csv"
    df_src.to_csv(csv_path, index=False, encoding="utf-8-sig")
    loaded_csv, resolved_csv = load_catalog_venues(csv_path)
    assert resolved_csv == csv_path
    assert len(loaded_csv) == 4
    assert list(loaded_csv.columns) == list(CATALOG_COLUMNS)

    # 2. Load from multi-sheet Excel workbook (Catalog_Venues sheet)
    xlsx_path = tmp_path / "Dataset_Unified_nacid_ras.xlsx"
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        df_src.to_excel(writer, index=False, sheet_name="Catalog_Venues")
        pd.DataFrame([{"Audit_Parameter": "Software", "Value": "ScienceExtreme"}]).to_excel(
            writer, index=False, sheet_name="Audit_Log"
        )
    loaded_xlsx, _ = load_catalog_venues(xlsx_path)
    assert len(loaded_xlsx) == 4

    # 3. Load from session directory
    loaded_dir, resolved_dir = load_catalog_venues(tmp_path)
    assert resolved_dir == csv_path
    assert len(loaded_dir) == 4

    # 4. Backward compatibility with legacy v2.1 NACID_Cleaned.xlsx (lacking ISSN_All / MNI columns)
    legacy_path = tmp_path / "NACID_Cleaned.xlsx"
    legacy_df = df_src.drop(columns=["ISSN_All", "MNI_Recognized_Count", "MNI_Indicators", "NRS_Official_Title"])
    with pd.ExcelWriter(legacy_path, engine="openpyxl") as writer:
        legacy_df.to_excel(writer, index=False, sheet_name="Catalog_Venues")
    loaded_legacy, _ = load_catalog_venues(legacy_path)
    assert list(loaded_legacy.columns) == list(CATALOG_COLUMNS)
    assert loaded_legacy.loc[0, "ISSN_All"] == "1314-0930"
    assert int(loaded_legacy.loc[0, "MNI_Recognized_Count"]) == 0


def test_find_latest_ras_catalog_picks_newest_session(tmp_path: Path):
    old_dir = tmp_path / "ScienceExtreme_nacid_ras_20261201_100000"
    new_dir = tmp_path / "ScienceExtreme_nacid_ras_20261227_180000"
    old_dir.mkdir()
    new_dir.mkdir()

    old_file = old_dir / "NACID_RAS_Catalog_Venues.csv"
    new_file = new_dir / "NACID_RAS_Catalog_Venues.csv"
    _sample_catalog_df().to_csv(old_file, index=False, encoding="utf-8-sig")
    _sample_catalog_df().to_csv(new_file, index=False, encoding="utf-8-sig")

    now = time.time()
    os.utime(old_file, (now - 3600, now - 3600))
    os.utime(new_file, (now, now))

    latest = find_latest_ras_catalog([tmp_path])
    assert latest is not None and latest.resolve() == new_file.resolve()


def test_filter_catalog_by_area_issn_mni_indexing_nrs_and_sort():
    df = _sample_catalog_df()
    opts = extract_filter_options(df)
    assert opts["areas"] == ["3.7.", "3.8.", "3.9.", "4.4.", "5.1.", "5.5."]
    assert opts["nrs_statuses"] == ["YES", "NO", "NOT_CHECKED"]

    # Area filter (supports both "3.9" and "3.9.")
    res_area = filter_catalog_venues(df, area_code="3.9")
    assert list(res_area["Primary_ID"]) == ["ISSN:1314-0930"]

    # ISSN filter without hyphen (matches secondary ISSN in ISSN_All too)
    res_issn = filter_catalog_venues(df, issn_query="25348957")
    assert list(res_issn["Primary_ID"]) == ["ISSN:1314-0930"]

    # Min MNI filter
    res_mni = filter_catalog_venues(df, min_mni=10)
    assert list(res_mni["Primary_ID"]) == ["ISSN:1310-1331"]

    # Declared indexing synonym matching ("Web of Science" matches "WoS", "NRS" matches "НРС")
    res_wos = filter_catalog_venues(df, index_filter="Web of Science")
    assert list(res_wos["Primary_ID"]) == ["ISSN:1310-1331"]

    res_nrs_idx = filter_catalog_venues(df, index_filter="NRS")
    assert list(res_nrs_idx["Primary_ID"]) == ["ISSN:0861-9344"]

    res_any_idx = filter_catalog_venues(df, index_filter="ANY_CLAIM")
    assert len(res_any_idx) == 3

    # NRS status filter + valid ISSN only
    res_nrs_yes = filter_catalog_venues(df, nrs_status="YES", valid_issn_only=True, sort_by="MNI_Recognized_Count", ascending=False)
    assert list(res_nrs_yes["Primary_ID"]) == ["ISSN:1310-1331", "ISSN:1314-0930"]

    # Free text search (Cyrillic)
    res_text = filter_catalog_venues(df, query="унсс")
    assert list(res_text["Primary_ID"]) == ["ISSN:0861-9344"]

    # KPI summary & year span helper
    kpi = summarize_filtered_catalog(df)
    assert kpi == {
        "venues_count": 4,
        "total_records": 47,
        "mni_venues_count": 3,
        "valid_issn_venues": 3,
        "nrs_yes_count": 2,
    }
    assert format_year_span(2019, 2025) == "2019–2025"
    assert format_year_span(2023, 2023) == "2023"
    assert format_year_span(None, None) == "—"


def test_export_filtered_catalog_xlsx_and_csv(tmp_path: Path):
    df = filter_catalog_venues(_sample_catalog_df(), nrs_status="YES")

    xlsx_out = export_filtered_catalog(df, tmp_path / "filtered.xlsx")
    assert xlsx_out.is_file()
    wb = openpyxl.load_workbook(xlsx_out)
    assert wb.sheetnames == ["Catalog_Venues_Filtered"]
    assert wb["Catalog_Venues_Filtered"].max_row == 3  # 1 header + 2 rows

    csv_out = export_filtered_catalog(df, tmp_path / "filtered.csv")
    assert csv_out.is_file()
    reloaded = pd.read_csv(csv_out, encoding="utf-8-sig")
    assert len(reloaded) == 2


def test_journals_tab_wiring_and_locales_parity():
    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    bg = json.loads((ROOT / "locales" / "bg.json").read_text(encoding="utf-8"))
    assert set(en.keys()) == set(bg.keys())

    for key in ("tab_journals", "jrn_title", "jrn_kpi_summary", "jrn_detail_template", "jrn_source_loaded"):
        assert key in en and en[key].strip()
        assert key in bg and bg[key].strip()
        assert set(re.findall(r"\{[a-zA-Z0-9_]+\}", en[key])) == set(re.findall(r"\{[a-zA-Z0-9_]+\}", bg[key]))

    app_src = (ROOT / "gui" / "app.py").read_text(encoding="utf-8")
    jrn_src = (ROOT / "gui" / "tabs" / "tab_journals.py").read_text(encoding="utf-8")
    ast.parse(app_src, filename="gui/app.py")
    ast.parse(jrn_src, filename="gui/tabs/tab_journals.py")

    assert "JournalsTab" in app_src
    assert '"tab_journals"' in app_src
    assert "self.tab_journals.load_catalog_path" in app_src


def test_apply_nrs_cache_to_catalog_and_find_latest_nrs_cache(tmp_path: Path):
    nrs_dir = tmp_path / "ScienceExtreme_nacid_nrs_20261231_142320"
    nrs_dir.mkdir()
    cache_path = nrs_dir / "nrs_cache.json"
    cache_payload = {
        "schema_version": "1.0.0",
        "total_count": 3,
        "result": [
            {
                "id": 10,
                "activeInNrs": True,
                "title": "Journal of Tourism Studies (NRS Active)",
                "registerEntryNumbers": [{"type": 1, "number": "1314-0930 ", "delete": False}],
            },
            {
                "id": 11,
                "activeInNrs": False,
                "title": "Научни трудове на УНСС (Архив)",
                "registerEntryNumbers": [{"type": 1, "number": "0861-9344", "delete": False}],
            },
            {
                "id": 12,
                "activeInNrs": True,
                "title": "Transport Logistics Conference Proceedings (NRS)",
                "registerEntryNumbers": [{"type": 2, "number": "978-0-306-40615-7", "delete": False}],
            },
        ],
    }
    cache_path.write_text(json.dumps(cache_payload, ensure_ascii=False), encoding="utf-8")

    found = find_latest_nrs_cache([tmp_path])
    assert found is not None and found.resolve() == cache_path.resolve()

    df_src = _sample_catalog_df().copy()
    df_src["In_NRS"] = "NOT_CHECKED"
    df_src["NRS_Official_Title"] = ""

    updated, stats = apply_nrs_cache_to_catalog(df_src, cache_path)
    assert stats == {"total": 4, "active": 2, "inactive": 1, "not_in_nrs": 1}

    by_id = updated.set_index("Primary_ID")
    assert by_id.loc["ISSN:1314-0930", "In_NRS"] == "YES"
    assert "NRS Active" in by_id.loc["ISSN:1314-0930", "NRS_Official_Title"]
    assert by_id.loc["ISSN:0861-9344", "In_NRS"] == "INACTIVE"
    assert by_id.loc["ISBN:9780306406157", "In_NRS"] == "YES"
    assert by_id.loc["ISSN:1310-1331", "In_NRS"] == "NO"

    opts = extract_filter_options(updated)
    assert opts["nrs_statuses"] == ["YES", "INACTIVE", "NO"]


def test_export_filtered_catalog_escapes_leading_equals_as_literal_text(tmp_path: Path):
    import zipfile

    df = _sample_catalog_df().head(1).copy()
    df.loc[0, "Venue_Sample_Name"] = "=Special Journal (2025"
    out_xlsx = export_filtered_catalog(df, tmp_path / "eq_test.xlsx")

    with zipfile.ZipFile(out_xlsx) as zf:
        xml_txt = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert "<f>" not in xml_txt and "<f " not in xml_txt

    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    ws = wb["Catalog_Venues_Filtered"]
    headers = [c.value for c in ws[1]]
    cell = ws.cell(row=2, column=headers.index("Venue_Sample_Name") + 1)
    assert cell.value == "=Special Journal (2025"
    assert cell.data_type == "s"
    wb.close()
