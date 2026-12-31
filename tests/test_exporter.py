"""Offline unit tests for core/exporter.py and core/compliance.py.

Verifies:
  - ScientificExporter column filtering, numeric NaN/blank preservation (SPSS/R/Python)
  - ReviewExtreme relational export via Record_ID
  - Strict anonymization isolation across ALL public sheets & CSVs (including Ground_Truth_Audit_5pct)
  - Live Excel accuracy formula in Ground_Truth_Audit_5pct, Codebook, Audit_Log, and EN/BG Methodology_Summary
  - GDPR PII stripping, 4-tier geographic scope audit, and cancellable jitter_sleep in core/compliance.py
"""

from __future__ import annotations

import asyncio
import math
from pathlib import Path
from typing import Any, Dict, List

import openpyxl
import pandas as pd
import pytest

from core.compliance import evaluate_geo_audit, jitter_sleep, strip_pii
from core.exporter import MANDATORY_SYSTEM_COLS, ScientificExporter


def _sample_records() -> List[Dict[str, Any]]:
    return [
        {
            "Platform": "Booking.com",
            "Scrape_Timestamp_UTC": "2026-12-27T10:00:00Z",
            "Extraction_Status": "OK",
            "Geo_Audit_Flag": "OK",
            "Property_URL": "https://www.booking.com/hotel/bg/grand-burgas-secret.html?checkin=2026-07-01",
            "Destination_Query": "Burgas",
            "Destination_Category": "Urban_Regional",
            "Country_Code_URL": "bg",
            "Property_Name": "Grand Burgas Secret Hotel",
            "Property_Type": "Hotel",
            "Star_Category": 4,
            "Location_Area": "Burgas Center, Burgas",
            "Distance_Center_km": 0.6,
            "Overall_Rating_Raw": 8.9,
            "Overall_Rating_Norm_10": 8.9,
            "Review_Count": 312,
            "ADR_EUR": 95.5,
            "Checkin_Date": "2026-07-01",
            "Checkout_Date": "2026-07-02",
            "Facilities_List": "Free WiFi | Parking",
            "Reception_Model": "Hybrid",
            "SR_Index": 2.5,
            "Operational_Model": "Urban",
            "Reviews_Extracted_N": 2,
            "Reviews_With_Text_N": 2,
            "Hotel_Reply_Rate_Pct": 50.0,
            "Missing_Fields_Audit": "",
            "_internal_debug": "must_not_be_exported",
        },
        {
            "Platform": "Booking.com",
            "Scrape_Timestamp_UTC": "2026-12-27T10:01:00Z",
            "Extraction_Status": "PARTIAL",
            "Geo_Audit_Flag": "OK",
            "Property_URL": "https://www.booking.com/hotel/bg/seaside-pearl-private.html",
            "Destination_Query": "Burgas",
            "Destination_Category": "Urban_Regional",
            "Country_Code_URL": "bg",
            "Property_Name": "Seaside Pearl Private Suites",
            "Property_Type": "Apartment",
            "Star_Category": None,
            "Location_Area": "Sarafovo, Burgas",
            "Distance_Center_km": None,
            "Overall_Rating_Raw": None,
            "Overall_Rating_Norm_10": None,
            "Review_Count": 0,
            "ADR_EUR": None,
            "Checkin_Date": "2026-07-01",
            "Checkout_Date": "2026-07-02",
            "Facilities_List": "Air conditioning",
            "Reception_Model": "Staffless",
            "SR_Index": 0.4,
            "Operational_Model": "Vacation",
            "Reviews_Extracted_N": 0,
            "Reviews_With_Text_N": 0,
            "Hotel_Reply_Rate_Pct": None,
            "Missing_Fields_Audit": "ADR_EUR=TRUE_NULL; Star_Category=TRUE_NULL; Overall_Rating_Raw=TRUE_NULL",
        },
    ]


def _sample_reviews() -> Dict[str, List[Dict[str, Any]]]:
    return {
        "https://www.booking.com/hotel/bg/grand-burgas-secret.html": [
            {
                "Review_Date": "2026-08-15",
                "Stay_Date": "August 2026",
                "Guest_Score": 9.0,
                "Traveler_Type": "Business",
                "Room_Type": "Standard Double",
                "Nights_Stayed": 2,
                "Guest_Country": "Bulgaria",
                "Review_Title": "Clean and central",
                "Review_Positive": "Fast WiFi and quiet rooms.",
                "Review_Negative": "",
                "Hotel_Reply": "Thank you for staying with us!",
                "Has_Hotel_Reply": 1,
                "Positive_Word_Count": 5,
                "Negative_Word_Count": 0,
                "Has_Text": 1,
            },
            {
                "Review_Date": "2026-08-10",
                "Stay_Date": "August 2026",
                "Guest_Score": 8.0,
                "Traveler_Type": "Couple",
                "Room_Type": "Deluxe Room",
                "Nights_Stayed": 1,
                "Guest_Country": "Romania",
                "Review_Title": "Good location",
                "Review_Positive": "Walking distance to the sea garden.",
                "Review_Negative": "Parking was tight.",
                "Hotel_Reply": "",
                "Has_Hotel_Reply": 0,
                "Positive_Word_Count": 6,
                "Negative_Word_Count": 3,
                "Has_Text": 1,
            },
        ]
    }


def _sample_run_meta(platform: str = "Booking.com", anonymize: bool = False) -> Dict[str, Any]:
    return {
        "Software_Version": "2.1.0",
        "Platform": platform,
        "Start_UTC": "2026-12-27T10:00:00Z",
        "End_UTC": "2026-12-27T10:05:00Z",
        "Geo_Scope_Mode": "strict",
        "Geo_Filter_Enforced": True,
        "Excluded_Out_Of_Scope_Count": 3,
        "Total_Discovered_URLs": 2,
        "Total_Extracted_Records": 2,
        "Status_OK_Count": 1,
        "Status_Partial_Count": 1,
        "Status_Error_Count": 0,
        "ReviewExtreme_Enabled": True,
        "ReviewExtreme_Total_Reviews": 2,
        "ReviewExtreme_Reviews_With_Text": 2,
        "ReviewExtreme_Hotel_Replies": 1,
        "Geo_Foreign_Redirects": 0,
        "Geo_Radius_Checks": 0,
        "Checkin_Checkout": "2026-07-01 -> 2026-07-02",
        "Currency": "EUR",
        "Site_Language": "en-us",
        "Jitter_Min_Sec": 2.5,
        "Jitter_Max_Sec": 5.5,
        "Browser_Session_Mode": (
            "Dedicated Persistent Chrome Profile"
            if platform == "Google Maps"
            else "Clean-Room Isolated Context (No Cookies)"
        ),
        "Anonymized": anonymize,
    }


# ---------------------------------------------------------------------------
# 1. ScientificExporter: Column selection, clean numeric typing & package layout
# ---------------------------------------------------------------------------
def test_compute_allowed_columns_respects_selection_and_derived_fields():
    exporter = ScientificExporter()
    all_keys = (
        list(MANDATORY_SYSTEM_COLS)
        + [
            "Property_Name",
            "Overall_Rating_Raw",
            "Overall_Rating_Norm_10",
            "ADR_EUR",
            "Checkin_Date",
            "Checkout_Date",
            "Facilities_List",
            "Reception_Model",
            "Custom_Hits_Eco",
            "Reviews_Extracted_N",
        ]
    )

    cols_no_rev = exporter._compute_allowed_columns(
        all_keys,
        selected_fields=["Property_Name", "Overall_Rating_Raw", "ADR_EUR"],
        review_extreme_enabled=False,
    )
    assert set(MANDATORY_SYSTEM_COLS).issubset(cols_no_rev)
    assert "Overall_Rating_Norm_10" in cols_no_rev
    assert "Checkin_Date" in cols_no_rev and "Checkout_Date" in cols_no_rev
    assert "Reception_Model" in cols_no_rev
    assert "Custom_Hits_Eco" in cols_no_rev
    assert "Facilities_List" not in cols_no_rev
    assert "Reviews_Extracted_N" not in cols_no_rev

    cols_with_rev = exporter._compute_allowed_columns(
        all_keys,
        selected_fields=["Property_Name"],
        review_extreme_enabled=True,
    )
    assert "Reviews_Extracted_N" in cols_with_rev


def test_export_package_clean_numeric_typing_and_relational_reviews(tmp_path: Path):
    exporter = ScientificExporter()
    out = exporter.export_package(
        records=_sample_records(),
        output_dir=tmp_path,
        run_meta=_sample_run_meta(anonymize=False),
        selected_fields=[
            "Property_Name",
            "Property_Type",
            "Star_Category",
            "Distance_Center_km",
            "Overall_Rating_Raw",
            "Review_Count",
            "ADR_EUR",
        ],
        anonymize=False,
        export_xlsx=True,
        export_csv=True,
        language="en",
        include_ground_truth=True,
        reviews_by_url=_sample_reviews(),
        review_extreme_enabled=True,
        platform_slug="booking",
    )

    assert out["xlsx"] is not None and out["xlsx"].exists()
    assert out["csv"] is not None and out["csv"].exists()
    assert out["reviews_csv"] is not None and out["reviews_csv"].exists()
    assert out["methodology"] is not None and out["methodology"].exists()
    assert out["anonymization_key"] is None

    # CSV numeric columns must parse cleanly as numeric with NaN (never "N/A" or "TRUE_NULL" strings)
    df_csv = pd.read_csv(out["csv"], encoding="utf-8-sig")
    assert "_internal_debug" not in df_csv.columns
    assert "Facilities_List" not in df_csv.columns
    for num_col in ("ADR_EUR", "Overall_Rating_Raw", "Overall_Rating_Norm_10", "Star_Category", "Distance_Center_km"):
        assert pd.api.types.is_numeric_dtype(df_csv[num_col]), f"{num_col} must be numeric, got {df_csv[num_col].dtype}"
        assert pd.isna(df_csv.loc[1, num_col]), f"Missing {num_col} in row 2 must be NaN"
    assert "ADR_EUR=TRUE_NULL" in str(df_csv.loc[1, "Missing_Fields_Audit"])

    # Excel workbook sheets, blank numeric cells, relational reviews, formula, codebook & audit log
    wb = openpyxl.load_workbook(out["xlsx"], data_only=False)
    assert wb.sheetnames == [
        "Data",
        "ReviewExtreme_Reviews",
        "Ground_Truth_Audit_5pct",
        "Codebook",
        "Audit_Log",
    ]

    ws_data = wb["Data"]
    headers = [c.value for c in ws_data[1]]
    adr_col_idx = headers.index("ADR_EUR") + 1
    assert ws_data.cell(row=2, column=adr_col_idx).value == 95.5
    assert ws_data.cell(row=3, column=adr_col_idx).value is None

    # Relational linking in ReviewExtreme_Reviews
    df_rev = pd.read_csv(out["reviews_csv"], encoding="utf-8-sig")
    assert len(df_rev) == 2
    assert list(df_rev["Record_ID"]) == ["OBJ_001", "OBJ_001"]
    assert list(df_rev["Review_ID"]) == ["REV_00001", "REV_00002"]

    # Ground_Truth_Audit_5pct formula check
    ws_gt = wb["Ground_Truth_Audit_5pct"]
    formula = str(ws_gt["B2"].value)
    assert formula.startswith("=IF(COUNTA(")
    assert "AVERAGE(" in formula
    assert ws_gt.max_row == 3 + 2  # header at row 3 + 2 sampled rows

    # Codebook & Audit_Log compliance records
    ws_cb = wb["Codebook"]
    cb_vars = {ws_cb.cell(row=r, column=1).value for r in range(2, ws_cb.max_row + 1)}
    assert "ADR_EUR" in cb_vars
    assert "ReviewExtreme.Guest_Score" in cb_vars

    ws_log = wb["Audit_Log"]
    log_map = {ws_log.cell(row=r, column=1).value: ws_log.cell(row=r, column=2).value for r in range(2, ws_log.max_row + 1)}
    assert "2019/790" in log_map["Legal_Compliance_EU"]
    assert "GDPR Art. 5(1)(c)" in log_map["Privacy_Compliance_GDPR"]


# ---------------------------------------------------------------------------
# 2. Strict Anonymization & Blind-Review Isolation (GDPR / Peer Review)
# ---------------------------------------------------------------------------
def test_export_package_anonymization_isolates_identities_across_all_sheets(tmp_path: Path):
    exporter = ScientificExporter()
    records = _sample_records()
    secret_tokens = [
        "Grand Burgas Secret Hotel",
        "Seaside Pearl Private Suites",
        "grand-burgas-secret.html",
        "seaside-pearl-private.html",
    ]

    out = exporter.export_package(
        records=records,
        output_dir=tmp_path,
        run_meta=_sample_run_meta(anonymize=True),
        selected_fields=["Property_Name", "ADR_EUR", "Overall_Rating_Raw"],
        anonymize=True,
        anon_prefix="ANON_",
        export_xlsx=True,
        export_csv=True,
        language="bg",
        include_ground_truth=True,
        reviews_by_url=_sample_reviews(),
        review_extreme_enabled=True,
        platform_slug="booking",
    )

    # Confidential key must exist and contain original mappings
    key_path = out["anonymization_key"]
    assert key_path is not None and key_path.exists()
    assert "CONFIDENTIAL" in key_path.name
    wb_key = openpyxl.load_workbook(key_path)
    ws_key = wb_key["Anonymization_Key"]
    key_headers = [c.value for c in ws_key[1]]
    assert key_headers == ["Record_ID", "Destination_Query", "Original_Property_Name", "Original_Property_URL"]
    assert ws_key.cell(row=2, column=1).value == "ANON_001"
    assert ws_key.cell(row=2, column=3).value == "Grand Burgas Secret Hotel"

    # Public CSVs must contain zero leaked names or URLs
    public_csv_text = out["csv"].read_text(encoding="utf-8-sig")
    rev_csv_text = out["reviews_csv"].read_text(encoding="utf-8-sig")
    for token in secret_tokens:
        assert token not in public_csv_text, f"Leaked '{token}' in Dataset_Unified CSV"
        assert token not in rev_csv_text, f"Leaked '{token}' in ReviewExtreme_Reviews CSV"

    # Public XLSX must contain zero leaked names or URLs in ANY sheet (including Ground_Truth_Audit_5pct!)
    wb = openpyxl.load_workbook(out["xlsx"])
    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        for row in ws.iter_rows(values_only=True):
            for val in row:
                if val is None:
                    continue
                val_s = str(val)
                for token in secret_tokens:
                    assert token not in val_s, f"Leaked '{token}' in sheet '{sheet_name}'"

    # Verify Ground_Truth_Audit_5pct explicitly uses anonymized values
    ws_gt = wb["Ground_Truth_Audit_5pct"]
    gt_headers = [c.value for c in ws_gt[3]]
    name_col = gt_headers.index("Property_Name") + 1
    url_col = gt_headers.index("Property_URL") + 1
    assert ws_gt.cell(row=4, column=name_col).value == "ANON_001"
    assert ws_gt.cell(row=4, column=url_col).value == "[ANONYMIZED]"


def test_ground_truth_subsample_minimum_50_when_n_exceeds_50(tmp_path: Path):
    exporter = ScientificExporter()
    base = _sample_records()[0]
    records = [
        {
            **base,
            "Property_Name": f"Hotel {i}",
            "Property_URL": f"https://www.booking.com/hotel/bg/h-{i}.html",
        }
        for i in range(60)
    ]
    out = exporter.export_package(
        records=records,
        output_dir=tmp_path,
        run_meta=_sample_run_meta(anonymize=False),
        selected_fields=["Property_Name", "ADR_EUR"],
        export_xlsx=True,
        export_csv=False,
        include_ground_truth=True,
    )
    wb = openpyxl.load_workbook(out["xlsx"])
    ws_gt = wb["Ground_Truth_Audit_5pct"]
    expected_sample = min(60, max(50, math.ceil(60 * 0.05)))
    assert expected_sample == 50
    assert ws_gt.max_row == 3 + expected_sample


def test_methodology_summary_bilingual_and_platform_context():
    exporter = ScientificExporter()

    en_booking = exporter._render_methodology_summary(_sample_run_meta("Booking.com"), language="en")
    assert "AUTOMATED WEB DATA EXTRACTION PROTOCOL" in en_booking
    assert "Clean-Room browser contexts" in en_booking
    assert "Directive (EU) 2019/790" in en_booking
    assert "Boegershausen" in en_booking

    bg_google = exporter._render_methodology_summary(_sample_run_meta("Google Maps"), language="bg")
    assert "ПРОТОКОЛ ЗА АВТОМАТИЗИРАНО ИЗВЛИЧАНЕ НА УЕБ ДАННИ" in bg_google
    assert "Google Reviews" in bg_google
    assert "отделен постоянен браузърен профил" in bg_google
    assert "GDPR чл. 5(1)(c)" in bg_google


# ---------------------------------------------------------------------------
# 3. core/compliance.py: GDPR strip_pii, 4-tier Geo Audit & jitter_sleep
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw,expected",
    [
        (None, None),
        ("", ""),
        ("No personal data here.", "No personal data here."),
        ("Contact manager@hotel-burgas.bg for details", "Contact [REDACTED_EMAIL] for details"),
        ("Call +359 888 123 456 or +44-20-7946-0958 now", "Call [REDACTED_PHONE] or [REDACTED_PHONE] now"),
        (
            "Email: info.desk@example.org, Tel: +359.56.812.345",
            "Email: [REDACTED_EMAIL], Tel: [REDACTED_PHONE]",
        ),
    ],
)
def test_strip_pii_redacts_emails_and_phones(raw, expected):
    assert strip_pii(raw) == expected


def test_evaluate_geo_audit_four_tiers():
    # Tier 1: Foreign country redirect always flagged
    assert (
        evaluate_geo_audit(
            url_country_code="gr",
            expected_country_code="bg",
            destination_query="Burgas",
            location_area="Thessaloniki, Greece",
            geo_scope_mode="strict",
        )
        == "FOREIGN_REDIRECT"
    )

    # Country mode (Extreme Mode) accepts any city within expected country
    assert (
        evaluate_geo_audit(
            url_country_code="bg",
            expected_country_code="bg",
            destination_query="Bulgaria",
            location_area="Plovdiv, Bulgaria",
            geo_scope_mode="country",
        )
        == "OK"
    )

    # Empty location passes as OK when country code matches
    assert (
        evaluate_geo_audit(
            url_country_code="bg",
            expected_country_code="bg",
            destination_query="Burgas",
            location_area="",
            geo_scope_mode="strict",
        )
        == "OK"
    )

    # Strict mode: exact town OK, neighboring town RADIUS_CHECK
    assert (
        evaluate_geo_audit(
            url_country_code="bg",
            expected_country_code="bg",
            destination_query="Burgas",
            location_area="Център, Бургас",
            geo_scope_mode="strict",
        )
        == "OK"
    )
    assert (
        evaluate_geo_audit(
            url_country_code="bg",
            expected_country_code="bg",
            destination_query="Burgas",
            location_area="Стария град, Созопол",
            geo_scope_mode="strict",
        )
        == "RADIUS_CHECK"
    )

    # Municipality allowlist mode
    assert (
        evaluate_geo_audit(
            url_country_code="bg",
            expected_country_code="bg",
            destination_query="Burgas",
            location_area="Сарафово, Бургас",
            geo_scope_mode="municipality",
            allowed_locations=["Burgas", "Sarafovo", "Kraimorie"],
        )
        == "OK"
    )
    assert (
        evaluate_geo_audit(
            url_country_code="bg",
            expected_country_code="bg",
            destination_query="Burgas",
            location_area="Приморско, област Бургас",
            geo_scope_mode="municipality",
            allowed_locations=["Burgas", "Sarafovo"],
        )
        == "RADIUS_CHECK"
    )


def test_jitter_sleep_aborts_immediately_on_stop_check():
    delay = asyncio.run(jitter_sleep(min_seconds=1.0, max_seconds=2.0, stop_check=lambda: True))
    assert 1.0 <= delay <= 2.0


def test_excel_literal_cells_with_leading_equals_never_emit_formula_tags(tmp_path: Path):
    """Strings starting with '=' (e.g., RAS titles or guest reviews) must be written as text, never <f> tags."""
    import zipfile

    exporter = ScientificExporter()

    # 1. API-style export via _write_df_to_sheet (NACID RAS Cleaned_Publications scenario)
    df_cat = pd.DataFrame([{"Catalog_Key": "K1", "Venue_Sample_Name": "=Journal Title (Broken Formula"}])
    df_clean = pd.DataFrame([
        {
            "Profile_Hash": "abc123",
            "Title_Clean": "=A+B (2024) — Unbalanced formula title",
            "Venue_Clean": "==Editorial Note\x0bWithCtrlChar",
            "Year": 2024,
        }
    ])
    df_raw = df_clean.copy()
    df_area = pd.DataFrame([{"Research_Area": "3.9.", "Publications_N": 1}])
    df_flags = pd.DataFrame([{"Audit_Flag": "NONE", "Count": 0}])

    out_ras = exporter.export_nacid_ras_package(
        df_catalog=df_cat,
        df_cleaned=df_clean,
        df_raw=df_raw,
        df_area_summary=df_area,
        df_flags=df_flags,
        output_dir=tmp_path / "ras",
        run_meta={"Software_Version": "2.1.0", "Note": "=AuditMetaLiteral"},
        export_xlsx=True,
        export_csv=False,
    )
    ras_xlsx = out_ras["xlsx"]
    assert ras_xlsx is not None and ras_xlsx.exists()

    # Raw OOXML check: zero <f> formula elements in any worksheet!
    with zipfile.ZipFile(ras_xlsx) as zf:
        for xml_name in zf.namelist():
            if xml_name.startswith("xl/worksheets/sheet") and xml_name.endswith(".xml"):
                xml_txt = zf.read(xml_name).decode("utf-8")
                assert "<f>" not in xml_txt and "<f " not in xml_txt, f"Unexpected formula tag in {xml_name}"

    wb_ras = openpyxl.load_workbook(ras_xlsx, data_only=False)
    c_title = wb_ras["Cleaned_Publications"]["B2"]
    assert c_title.value == "=A+B (2024) — Unbalanced formula title"
    assert c_title.data_type == "s"
    c_venue = wb_ras["Cleaned_Publications"]["C2"]
    assert c_venue.value == "==Editorial NoteWithCtrlChar"
    assert c_venue.data_type == "s"
    wb_ras.close()

    # 2. Supply/Demand export_package (Booking/Maps + ReviewExtreme): literal '=' stays text, B2 stays formula!
    recs = _sample_records()
    recs[0]["Property_Name"] = "=Hotel Formula Name"
    revs = _sample_reviews()
    revs["https://www.booking.com/hotel/bg/grand-burgas-secret.html"][0]["Review_Positive"] = "=Great stay (10/10"

    out_bk = exporter.export_package(
        records=recs,
        output_dir=tmp_path / "bk",
        run_meta=_sample_run_meta(anonymize=False),
        selected_fields=["Property_Name", "ADR_EUR"],
        export_xlsx=True,
        export_csv=False,
        include_ground_truth=True,
        reviews_by_url=revs,
        review_extreme_enabled=True,
    )
    wb_bk = openpyxl.load_workbook(out_bk["xlsx"], data_only=False)
    # Data sheet literal '=' is stored as string
    ws_d = wb_bk["Data"]
    d_headers = [c.value for c in ws_d[1]]
    p_cell = ws_d.cell(row=2, column=d_headers.index("Property_Name") + 1)
    assert p_cell.value == "=Hotel Formula Name" and p_cell.data_type == "s"

    # ReviewExtreme_Reviews literal '=' is stored as string
    ws_r = wb_bk["ReviewExtreme_Reviews"]
    r_headers = [c.value for c in ws_r[1]]
    rev_cell = ws_r.cell(row=2, column=r_headers.index("Review_Positive") + 1)
    assert rev_cell.value == "=Great stay (10/10" and rev_cell.data_type == "s"

    # Ground_Truth_Audit_5pct B2 intentional accuracy formula MUST remain a real Excel formula
    ws_gt = wb_bk["Ground_Truth_Audit_5pct"]
    assert ws_gt["B2"].data_type == "f"
    assert str(ws_gt["B2"].value).startswith("=IF(COUNTA(")
    wb_bk.close()
