"""Offline unit tests for Platform #10: NACID RAS connector (v2.1 parser, GDPR, API & checkpoint)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest.mock import AsyncMock, patch

import openpyxl

import scienceextreme as se
from connectors.nacid_ras.connector import (
    NACIDRASConnector,
    anonymize_lot_id,
    build_nacid_ras_dataframes,
    collect_known_labeled_issns,
    extract_and_audit_identifiers,
    is_valid_isbn10,
    is_valid_isbn13,
    is_valid_issn,
    is_valid_year,
)


def _mock_profiles() -> List[Tuple[int, List[str], Dict[str, Any]]]:
    """Synthetic RAS PersonPreview fixtures containing PII that MUST be stripped by GDPR design."""
    return [
        (
            1001,
            ["3.9."],
            {
                "firstName": "Иван",
                "middleName": "Петров",
                "lastName": "Секретов",
                "email": "ivan.sekretov@secret-uni.bg",
                "phone": "+359888999000",
                "uin": "7501011234",
                "academicRanks": [
                    {
                        "researchArea": {"id": 19, "code": "3.9.", "name": "Туризъм"},
                        "institution": {"name": "Софийски университет"},
                        "academicRankIndicatorGroupNames": [
                            {
                                "scientificIndicatorType": {
                                    "indicatorGroup": "Г",
                                    "name": "Статии в реферирани издания",
                                },
                                "academicRankIndicatorPublications": [
                                    {"publicationInitialPartId": 501, "score": 30.0},
                                ],
                            }
                        ],
                    }
                ],
                "publications": [
                    {
                        "id": 9001,
                        "publicationInitialPartId": 501,
                        "publicationCode": "С",
                        "publicationName": "Списание",
                        "year": 2024,
                        "originalTitle": "Urban Hospitality Efficiency in Burgas",
                        "edition": "Journal of Tourism Studies, ISSN1314-0930, vol. 12, pp. 10-25",
                        "publicationIndex": "Scopus, Web of Science",
                        "nrsPublicationId": 42,
                        "coAuthors": "",
                    },
                    {
                        "id": 9002,
                        "publicationInitialPartId": 502,
                        "publicationCode": "С",
                        "publicationName": "Списание",
                        "year": 2023,
                        "originalTitle": "Coastal Hotel Seasonality",
                        "edition": "Journal of Tourism Studies, 1314-0930, pp. 1310-1331",
                        "publicationIndex": "ebsko",
                        "nrsPublicationId": None,
                        "coAuthors": "Coauthor Name",
                    },
                    {
                        "id": 9003,
                        "publicationInitialPartId": 503,
                        "publicationCode": "",
                        "publicationName": "",
                        "year": 2099,
                        "originalTitle": "Bad Year And Missing Type Record",
                        "edition": "Proceedings of EGU2013-2050, 2015-2020, doi: 10.1016/j.tourman.2024.01.001",
                        "publicationIndex": "https://example.org/journal",
                        "nrsPublicationId": None,
                        "coAuthors": "",
                    },
                ],
            },
        ),
        (
            1002,
            ["4.4."],
            {
                "firstName": "Мария",
                "lastName": "Георгиева",
                "email": "maria.g@hidden.bg",
                "academicRanks": [
                    {
                        "researchArea": {"id": 24, "code": "4.4.", "name": "Науки за земята"},
                        "institution": {"name": "БАН"},
                    }
                ],
                "publications": [
                    {
                        "id": 9004,
                        "publicationInitialPartId": 601,
                        "publicationCode": "С",
                        "publicationName": "Списание",
                        "year": 2022,
                        "originalTitle": "Geomorphology of the Black Sea Coast",
                        "edition": "Geologica Balcanica, ISSN: 1310-1331, Изд. Акад. изд. Проф. Марин Дринов",
                        "publicationIndex": "Scopus",
                        "nrsPublicationId": 77,
                        "coAuthors": "",
                    },
                    {
                        "id": 9005,
                        "publicationInitialPartId": 602,
                        "publicationCode": "К",
                        "publicationName": "Монография",
                        "year": 2021,
                        "originalTitle": "Concatenated ISBN Test Monograph",
                        "edition": "ISBN 978-954-07-4812-2 978-954-07-4813-9",
                        "publicationIndex": "",
                        "nrsPublicationId": None,
                        "coAuthors": "",
                    },
                ],
            },
        ),
    ]


# ---------------------------------------------------------------------------
# 1. Checksum & Year Validators
# ---------------------------------------------------------------------------
def test_checksum_and_year_validators():
    assert is_valid_issn("1314-0930") is True
    assert is_valid_issn("1310-1331") is True
    assert is_valid_issn("0317-8471") is True
    assert is_valid_issn("1314-0939") is False
    assert is_valid_issn("1234567") is False

    assert is_valid_isbn10("0-306-40615-2") is True
    assert is_valid_isbn10("0-306-40615-9") is False

    assert is_valid_isbn13("978-0-306-40615-7") is True
    assert is_valid_isbn13("978-0-306-40615-0") is False

    assert is_valid_year(2024, max_valid_year=2027) is True
    assert is_valid_year("1998", max_valid_year=2027) is True
    assert is_valid_year(1899, max_valid_year=2027) is False
    assert is_valid_year(2099, max_valid_year=2027) is False
    assert is_valid_year(None, max_valid_year=2027) is False


# ---------------------------------------------------------------------------
# 2. v2.1 Parser: Glued ISSN, Bare-ISSN Filter & Audit Flags
# ---------------------------------------------------------------------------
def test_v21_glued_issn_and_bare_issn_filter():
    # Glued label ISSN1314-0930 is captured directly without space
    res_glued = extract_and_audit_identifiers(
        edition_raw="Tourism Review, ISSN1314-0930, vol. 5",
        index_raw="Scopus",
        pub_code="С",
        pub_name="Списание",
        year=2024,
        nrs_pub_id=10,
    )
    assert res_glued["ISSN_Valid"] == "1314-0930"
    assert res_glued["Primary_ID"] == "ISSN:1314-0930"
    assert res_glued["Has_Any_Error"] == 0

    # Page range "pp. 1310-1331" and "EGU2013-2050" and year span "2015-2020" must NOT be captured
    res_blocked = extract_and_audit_identifiers(
        edition_raw="EGU2013-2050, 2015-2020, pp. 1310-1331",
        index_raw="",
        pub_code="С",
        pub_name="Списание",
        year=2020,
        nrs_pub_id=None,
        known_labeled_issns=set(),
    )
    assert res_blocked["ISSN_Valid"] == ""
    assert "FLAG_NO_IDENTIFIER" in res_blocked["Audit_Flags"]

    # Genuine close-range ISSN 1310-1331 IS recovered when corpus-confirmed (without pp. prefix)
    res_corpus = extract_and_audit_identifiers(
        edition_raw="Geologica Balcanica, 1310-1331, vol. 50",
        index_raw="Scopus",
        pub_code="С",
        pub_name="Списание",
        year=2022,
        nrs_pub_id=5,
        known_labeled_issns={"1310-1331"},
    )
    assert res_corpus["ISSN_Valid"] == "1310-1331"
    assert "RECOVERED_BARE_ISSN" in res_corpus["Corrections_Applied"]


def test_v21_new_audit_flags_and_typo_fixes():
    res = extract_and_audit_identifiers(
        edition_raw="ISNN: 1314-0930",
        index_raw="ebsko",
        pub_code="",
        pub_name="",
        year=2099,
        nrs_pub_id=None,
        max_valid_year=2027,
    )
    flags = set(res["Audit_Flags"].split("; "))
    assert "FLAG_TYPO_ISNN" in flags
    assert "FLAG_TYPO_DATABASE_NAME" in flags
    assert "FLAG_INVALID_YEAR" in flags
    assert "FLAG_MISSING_PUB_TYPE" in flags
    assert res["Index_Claim_Clean"] == "EBSCO"
    assert res["Has_Any_Error"] == 1


# ---------------------------------------------------------------------------
# 3. Connector Area Resolution & GDPR Privacy by Design
# ---------------------------------------------------------------------------
def test_connector_resolve_target_areas_defaults_and_aliases():
    conn = NACIDRASConnector()
    assert conn.requires_browser is False
    assert conn.default_area_codes == ["3.9.", "4.4.", "3.8.", "3.7.", "5.5.", "5.1."]

    mock_nomenclature = [
        {"id": 19, "code": "3.9.", "name": "Туризъм", "nameAlt": "Tourism"},
        {"id": 24, "code": "4.4.", "name": "Науки за земята", "nameAlt": "Sciences about the Earth"},
        {"id": 18, "code": "3.8.", "name": "Икономика", "nameAlt": "Economics"},
        {"id": 17, "code": "3.7.", "name": "Администрация и управление", "nameAlt": "Administration and Management"},
        {"id": 31, "code": "5.5.", "name": "Транспорт, корабоплаване и авиация", "nameAlt": "Transport, Shipping and Aviation"},
        {"id": 27, "code": "5.1.", "name": "Машинно инженерство", "nameAlt": "Mechanical Engineering"},
        {"id": 99, "code": "1.2.", "name": "Педагогика", "nameAlt": "Pedagogy"},
    ]

    # Empty input resolves all 6 default areas
    defaults_resolved = conn.resolve_target_areas([], available_areas=mock_nomenclature)
    assert [a["code"] for a in defaults_resolved] == ["3.9.", "4.4.", "3.8.", "3.7.", "5.5.", "5.1."]

    # Flexible inputs (no trailing dot, BG name, EN name)
    custom_resolved = conn.resolve_target_areas(["3.9", "Машинно инженерство", "Economics"], available_areas=mock_nomenclature)
    assert [a["code"] for a in custom_resolved] == ["3.9.", "5.1.", "3.8."]

    # ALL resolves entire nomenclature
    all_resolved = conn.resolve_target_areas(["ALL"], available_areas=mock_nomenclature)
    assert len(all_resolved) == 7


def test_build_dataframes_gdpr_and_catalog_aggregation():
    profiles = _mock_profiles()
    known = collect_known_labeled_issns(profiles)
    assert "1314-0930" in known
    assert "1310-1331" in known

    nrs_lookup = {"1314-0930": {"title": "Journal of Tourism Studies (Official NRS)"}}
    df_cat, df_clean, df_raw, df_area, df_flags = build_nacid_ras_dataframes(profiles, nrs_lookup=nrs_lookup)

    assert len(df_clean) == 5
    assert len(df_raw) == 5
    assert len(df_area) == 2
    assert not df_flags.empty

    # GDPR check: zero PII tokens anywhere in any DataFrame
    pii_tokens = ["Иван", "Секретов", "ivan.sekretov@secret-uni.bg", "+359888999000", "7501011234", "Мария", "Георгиева", "maria.g@hidden.bg"]
    for df_obj in (df_cat, df_clean, df_raw, df_area, df_flags):
        blob = df_obj.to_csv(index=False)
        for token in pii_tokens:
            assert token not in blob, f"GDPR violation: leaked PII token {token!r}"

    # Verify deterministic Profile_Hash
    assert anonymize_lot_id(1001) in set(df_clean["Profile_Hash"])

    # Verify Catalog_Venues merged the 2 records for ISSN:1314-0930 and kept MNI + NRS status
    row_jts = df_cat[df_cat["Primary_ID"] == "ISSN:1314-0930"].iloc[0]
    assert int(row_jts["Records_Count"]) == 2
    assert int(row_jts["Unique_Profiles_Count"]) == 1
    assert int(row_jts["Year_Min"]) == 2023
    assert int(row_jts["Year_Max"]) == 2024
    assert int(row_jts["MNI_Recognized_Count"]) == 1
    assert row_jts["In_NRS"] == "YES"
    assert "Official NRS" in row_jts["NRS_Official_Title"]


# ---------------------------------------------------------------------------
# 4. End-to-End Offline Public API & Checkpoint Reprocess Tests
# ---------------------------------------------------------------------------
def test_public_api_fetch_and_export_package_offline(tmp_path: Path):
    profiles = _mock_profiles()
    profile_by_id = {lid: prof for lid, _, prof in profiles}

    mock_areas = [
        {"id": 19, "code": "3.9.", "name": "Туризъм", "nameAlt": "Tourism"},
        {"id": 24, "code": "4.4.", "name": "Науки за земята", "nameAlt": "Sciences about the Earth"},
    ]

    async def _mock_search(self, area, **kwargs):
        if area["code"] == "3.9.":
            return 1, [1001]
        return 1, [1002]

    async def _mock_preview(self, lot_id, **kwargs):
        return profile_by_id[int(lot_id)]

    with (
        patch("connectors.nacid_ras.connector.NACIDRASConnector.fetch_research_areas", new=AsyncMock(return_value=mock_areas)),
        patch("connectors.nacid_ras.connector.NACIDRASConnector.search_lot_ids_by_area", new=_mock_search),
        patch("connectors.nacid_ras.connector.NACIDRASConnector.fetch_person_preview", new=_mock_preview),
    ):
        # 1. se.export_package() writes XLSX, CSVs, Methodology, and checkpoint_profiles.jsonl
        exported = se.export_package(
            "nacid_ras",
            destinations=["3.9.", "4.4."],
            output_dir=tmp_path,
            delay_min=0.0,
            delay_max=0.0,
            language="bg",
        )
        assert exported["xlsx"] is not None and exported["xlsx"].exists()
        assert exported["csv"] is not None and exported["csv"].exists()
        assert exported["publications_csv"] is not None and exported["publications_csv"].exists()
        assert exported["methodology"] is not None and exported["methodology"].exists()
        assert exported["checkpoint"] is not None and exported["checkpoint"].exists()

        wb = openpyxl.load_workbook(exported["xlsx"])
        assert wb.sheetnames == [
            "Catalog_Venues",
            "Cleaned_Publications",
            "Audit_Summary_By_Area",
            "Error_Flags_Overview",
            "Codebook",
            "Audit_Log",
        ]
        meth_txt = exported["methodology"].read_text(encoding="utf-8")
        assert "GDPR" in meth_txt
        assert "Scopus / Web of Science" in meth_txt

        # 2. se.fetch(..., return_all_tables=True) returns all 4 DataFrames cleanly
        tables = se.fetch(
            "nacid_ras",
            destinations=["3.9.", "4.4."],
            delay_min=0.0,
            delay_max=0.0,
            return_all_tables=True,
        )
        assert set(tables.keys()) == {"catalog_venues", "publications", "area_summary", "error_flags"}
        assert len(tables["publications"]) == 5

    # 3. Offline reprocess_only=True rebuilds from checkpoint_profiles.jsonl with ZERO network calls
    session_dir = exported["session_dir"]
    reprocessed = se.export_package(
        "nacid_ras",
        output_dir=tmp_path,
        resume_dir=session_dir,
        reprocess_only=True,
        language="en",
    )
    assert reprocessed["xlsx"] is not None and reprocessed["xlsx"].exists()
    en_meth = reprocessed["methodology"].read_text(encoding="utf-8")
    assert "AUTOMATED EXTRACTION & METADATA AUDIT PROTOCOL" in en_meth
    assert "Index_Claims reflects author-declared" in en_meth
