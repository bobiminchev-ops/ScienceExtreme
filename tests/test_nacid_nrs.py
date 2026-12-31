"""Offline unit tests for Platform #11: NACID NRS connector (HTTP 503 probe, cache protection, pagination & RAS bridge)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

import openpyxl

import scienceextreme as se
from connectors.nacid_nrs.connector import (
    NACIDNRSConnector,
    build_nacid_nrs_dataframes,
    extract_items_from_envelope,
    load_nrs_cache_items,
    parse_nrs_item,
    save_nrs_cache_atomic,
)
from connectors.nacid_ras.connector import load_nrs_cache as ras_load_nrs_cache


def _mock_nrs_items() -> List[Dict[str, Any]]:
    return [
        {
            "id": 101,
            "title": "Научни трудове на УНСС",
            "titleAlt": "Research Papers of UNWE",
            "issnPrint": "0861-9344",
            "issnOnline": "2534-8957",
            "publisher": "Издателски комплекс - УНСС",
            "country": "България",
            "isActive": True,
            "activeFrom": "2018-07-01T00:00:00Z",
            "researchAreas": [{"code": "3.8.", "name": "Икономика"}, {"code": "3.9.", "name": "Туризъм"}],
            "indexedIn": ["CEEОL", "RePEc"],
            "url": "https://rp.unwe.bg/",
        },
        {
            "id": 102,
            "title": "Geologica Balcanica",
            "titleAlt": "Geologica Balcanica",
            "issn": "1310-1331",
            "publisher": "Акад. изд. Проф. Марин Дринов",
            "country": "България",
            "status": "Активно",
            "activeFrom": "2019-01-15",
            "researchAreas": [{"code": "4.4.", "name": "Науки за земята"}],
            "indexedIn": ["Scopus"],
        },
        {
            "id": 103,
            "title": "Архивно списание по туризъм",
            "issnPrint": "1314-0930",
            "isbn": "978-0-306-40615-7",
            "publisher": "Университетско издателство",
            "country": "България",
            "isActive": False,
            "activeFrom": "2018-01-01",
            "activeTo": "2022-12-31",
            "researchAreas": [{"code": "3.9.", "name": "Туризъм"}],
        },
    ]


# ---------------------------------------------------------------------------
# 1. Envelope Detection & Parsing
# ---------------------------------------------------------------------------
def test_envelope_auto_detection_and_parsing():
    items = _mock_nrs_items()

    out_list, tot_list, env_list = extract_items_from_envelope(items)
    assert len(out_list) == 3 and tot_list == 3 and env_list == "list"

    out_res, tot_res, env_res = extract_items_from_envelope({"totalCount": 250, "result": items})
    assert len(out_res) == 3 and tot_res == 250 and env_res == "dict.result"

    out_items, tot_items, env_items = extract_items_from_envelope({"total": 10, "items": items[:2]})
    assert len(out_items) == 2 and tot_items == 10 and env_items == "dict.items"

    parsed = parse_nrs_item(items[0])
    assert parsed["NRS_ID"] == 101
    assert parsed["Primary_ID"] == "ISSN:0861-9344"
    assert parsed["ISSN_Print"] == "0861-9344"
    assert parsed["ISSN_Online"] == "2534-8957"
    assert parsed["Status"] == "Active"
    assert parsed["Is_Active"] == 1
    assert parsed["Active_From"] == "2018-07-01"

    df_all, df_sum = build_nacid_nrs_dataframes(items)
    assert len(df_all) == 3
    assert set(df_sum["Status"]) == {"Active", "Inactive"}

    df_active_only, _ = build_nacid_nrs_dataframes(items, active_only=True)
    assert len(df_active_only) == 2
    assert set(df_active_only["Status"]) == {"Active"}

    df_filtered, _ = build_nacid_nrs_dataframes(items, queries=["1310-1331"])
    assert len(df_filtered) == 1
    assert df_filtered.loc[0, "Title"] == "Geologica Balcanica"


# ---------------------------------------------------------------------------
# 2. Availability Probe (HTTP 200 JSON vs HTTP 503 vs Maintenance HTML)
# ---------------------------------------------------------------------------
def test_availability_probe_handles_200_503_and_html():
    conn = NACIDNRSConnector()

    with patch.object(
        NACIDNRSConnector,
        "_http_get_sync",
        return_value=(200, "application/json", json.dumps({"totalCount": 3, "result": _mock_nrs_items()[:1]})),
    ):
        res_ok = asyncio.run(conn.probe_availability())
        assert res_ok["available"] is True
        assert res_ok["status_code"] == 200
        assert res_ok["envelope_type"] == "dict.result"

    with patch.object(
        NACIDNRSConnector,
        "_http_get_sync",
        return_value=(503, "text/html", "<html><body>503 Service Unavailable</body></html>"),
    ):
        res_503 = asyncio.run(conn.probe_availability())
        assert res_503["available"] is False
        assert res_503["status_code"] == 503
        assert "503" in res_503["message"]

    with patch.object(
        NACIDNRSConnector,
        "_http_get_sync",
        return_value=(200, "text/html; charset=utf-8", "<!DOCTYPE html><html><body>Maintenance</body></html>"),
    ):
        res_html = asyncio.run(conn.probe_availability())
        assert res_html["available"] is False
        assert res_html["envelope_type"] == "html_error"


# ---------------------------------------------------------------------------
# 3. Atomic Cache Save & Direct Compatibility with NACID RAS Connector
# ---------------------------------------------------------------------------
def test_atomic_cache_and_ras_cross_check_compatibility(tmp_path: Path):
    cache_file = tmp_path / "nrs_cache.json"
    save_nrs_cache_atomic(cache_file, _mock_nrs_items(), source_url="https://nrs.nacid.bg/api/Public/Nrs/GetInactiveAndActive")
    assert cache_file.exists()

    loaded_items, meta = load_nrs_cache_items(cache_file)
    assert len(loaded_items) == 3
    assert meta["total_count"] == 3

    # Verify nacid_ras.connector.load_nrs_cache() directly ingests this cache file
    ras_lookup = ras_load_nrs_cache(str(cache_file))
    assert ras_lookup is not None
    assert "0861-9344" in ras_lookup
    assert "2534-8957" in ras_lookup
    assert "1310-1331" in ras_lookup
    assert "9780306406157" in ras_lookup
    assert "УНСС" in ras_lookup["0861-9344"]["title"]


# ---------------------------------------------------------------------------
# 4. End-to-End HTTP 503 Cache Protection & Live Pagination via Public API
# ---------------------------------------------------------------------------
def test_http_503_preserves_existing_cache_and_falls_back(tmp_path: Path):
    existing_cache = tmp_path / "nrs_cache.json"
    save_nrs_cache_atomic(existing_cache, _mock_nrs_items(), source_url="https://nrs.nacid.bg/api/Public/Nrs/GetInactiveAndActive")
    original_bytes = existing_cache.read_bytes()

    with patch.object(
        NACIDNRSConnector,
        "_http_get_sync",
        return_value=(503, "text/html", "<html>503 Service Unavailable</html>"),
    ):
        exported = se.export_package(
            "nacid_nrs",
            output_dir=tmp_path / "out_503",
            cache_path=str(existing_cache),
            fallback_to_cache_on_unavailable=True,
            language="bg",
        )
        # Existing cache MUST be byte-for-byte untouched!
        assert existing_cache.read_bytes() == original_bytes
        assert exported["xlsx"] is not None and exported["xlsx"].exists()
        assert exported["csv"] is not None and exported["csv"].exists()
        assert exported["methodology"] is not None and exported["methodology"].exists()

        wb = openpyxl.load_workbook(exported["xlsx"])
        assert wb.sheetnames == ["NRS_Editions", "Summary_By_Status", "Codebook", "Audit_Log"]
        meth_txt = exported["methodology"].read_text(encoding="utf-8")
        assert "503" in meth_txt
        assert "LOCAL_CACHE_FALLBACK" in meth_txt

        # se.fetch() also returns fallback DataFrames cleanly
        tables = se.fetch(
            "nacid_nrs",
            destinations=["3.9."],
            cache_path=str(existing_cache),
            return_all_tables=True,
        )
        assert set(tables.keys()) == {"editions", "summary_by_status"}
        assert len(tables["editions"]) == 2


def test_live_fetch_pagination_and_duplicate_page_guard(tmp_path: Path):
    items = _mock_nrs_items()

    def _fake_http(self, url, params=None, timeout=45, verify_ssl=True):
        params = params or {}
        limit = int(params.get("limit", 100))
        offset = int(params.get("offset", 0))
        if limit == 1 and offset == 0:
            return 200, "application/json", json.dumps({"totalCount": 3, "result": items[:1]})
        if offset == 0:
            return 200, "application/json", json.dumps({"totalCount": 3, "result": items[:2]})
        if offset == 2:
            return 200, "application/json", json.dumps({"totalCount": 3, "result": items[2:]})
        return 200, "application/json", json.dumps({"totalCount": 3, "result": []})

    with patch.object(NACIDNRSConnector, "_http_get_sync", new=_fake_http):
        exported = se.export_package(
            "nacid_nrs",
            output_dir=tmp_path / "out_live",
            page_size=2,
            delay_min=0.0,
            delay_max=0.0,
            language="en",
        )
        assert exported["cache"] is not None and exported["cache"].exists()
        cached_items, _ = load_nrs_cache_items(exported["cache"])
        assert len(cached_items) == 3

        df_live = se.fetch(
            "nacid_nrs",
            page_size=2,
            delay_min=0.0,
            delay_max=0.0,
            active_only=True,
        )
        assert len(df_live) == 2
        assert set(df_live["Status"]) == {"Active"}


# ---------------------------------------------------------------------------
# 5. Live Nested nrs.nacid.bg Schema & Predecessor-Note Pollution Guard
# ---------------------------------------------------------------------------
def _live_nested_nrs_items() -> List[Dict[str, Any]]:
    return [
        {
            "id": 5,
            "regNumber": 5,
            "existInNrs": True,
            "activeInNrs": True,
            "title": "АВТОМАТИКА и информатика",
            "titleAlt": None,
            "note": "Заб.: Продължение на Автоматика, изчислителна техника (1985-1990) - ISSN 0205-1745.",
            "registerEntryOrganizations": [],
            "registerEntryPublishmentPlaces": [
                {"id": 5, "itemId": 2, "item": {"id": 2, "name": "София"}, "delete": False}
            ],
            "registerEntryPublishers": [
                {"id": 5, "itemId": 8, "item": {"id": 8, "name": "Съюз по автоматика и информатика"}, "delete": False}
            ],
            "publishmentYear": 1991,
            "publishmentEndYear": None,
            "publisherUrl": "https://sai-bg.com/contents/",
            "category": 1,
            "registerEntryNumbers": [
                {
                    "id": 5,
                    "type": 1,
                    "number": "0861-7562 ",
                    "registerEntryNumberFormatTypes": [{"item": {"name": "print"}, "delete": False}],
                    "delete": False,
                },
                {
                    "id": 6109,
                    "type": 1,
                    "number": " 2683-1279",
                    "registerEntryNumberFormatTypes": [{"item": {"name": "online"}, "delete": False}],
                    "delete": False,
                },
            ],
            "registerEntryReferences": [],
        },
        {
            "id": 4575,
            "regNumber": 4532,
            "existInNrs": True,
            "activeInNrs": False,
            "referencedInRandii": True,
            "activeInRandii": False,
            "title": "АГРАРНИ науки",
            "titleAlt": "Agricultural sciences",
            "note": "Заб.: Продължен от Agricultural sciences - ISSN 2603-4638.",
            "registerEntryOrganizations": [],
            "registerEntryPublishmentPlaces": [
                {"id": 4575, "itemId": 3, "item": {"id": 3, "name": "Пловдив"}, "delete": False}
            ],
            "registerEntryPublishers": [
                {"id": 4575, "itemId": 1489, "item": {"id": 1489, "name": "Акад. изд. на Аграрния университет"}, "delete": False}
            ],
            "publishmentYear": 2009,
            "publishmentEndYear": 2016,
            "publisherUrl": "http://agrarninauki.au-plovdiv.bg/",
            "category": 1,
            "registerEntryNumbers": [
                {
                    "id": 5762,
                    "type": 1,
                    "number": "1313-6577",
                    "registerEntryNumberFormatTypes": [{"item": {"name": "print"}, "delete": False}],
                    "delete": False,
                },
                {
                    "id": 6392,
                    "type": 1,
                    "number": "2367-5772",
                    "registerEntryNumberFormatTypes": [{"item": {"name": "online"}, "delete": False}],
                    "delete": False,
                },
            ],
            "registerEntryReferences": [
                {"id": 459, "startYear": 2009, "endYear": 2016, "internationalDb": 2, "additionalInfo": "CABI", "delete": False}
            ],
        },
        {
            "id": 196,
            "regNumber": 196,
            "existInNrs": True,
            "activeInNrs": True,
            "title": "АЛТЕРНАТИВИ за развитие на съвременния туризъм",
            "registerEntryOrganizations": [
                {"id": 196, "item": {"name": "Икономически университет - Варна"}, "delete": False}
            ],
            "registerEntryPublishmentPlaces": [
                {"id": 196, "item": {"name": "Варна"}, "delete": False}
            ],
            "registerEntryPublishers": [],
            "publishmentYear": 2010,
            "publishmentEndYear": None,
            "publisherUrl": None,
            "category": 2,
            "registerEntryNumbers": [
                {"id": 4228, "type": 2, "number": "978-954-21-0463-6 ", "registerEntryNumberFormatTypes": [], "delete": False}
            ],
            "registerEntryReferences": [],
        },
    ]


def test_parse_live_nested_nrs_schema_and_ignore_note_issns(tmp_path: Path):
    items = _live_nested_nrs_items()

    p0 = parse_nrs_item(items[0])
    assert p0["Status"] == "Active"
    assert p0["Is_Active"] == 1
    assert p0["Edition_Type"] == "Journal / Списание"
    assert p0["ISSN_Print"] == "0861-7562"
    assert p0["ISSN_Online"] == "2683-1279"
    assert p0["ISSN_All_Valid"] == "0861-7562; 2683-1279"
    # Predecessor ISSN from `note` MUST NOT pollute the journal's own ISSNs
    assert "0205-1745" not in p0["ISSN_All_Valid"]
    assert p0["Publisher"] == "Съюз по автоматика и информатика"
    assert p0["City"] == "София"
    assert p0["Country"] == "България"
    assert p0["Active_From"] == "1991"
    assert p0["Web_URL"] == "https://sai-bg.com/contents/"

    p1 = parse_nrs_item(items[1])
    assert p1["Status"] == "Inactive"
    assert p1["Is_Active"] == 0
    assert p1["ISSN_Print"] == "1313-6577"
    assert p1["ISSN_Online"] == "2367-5772"
    assert "2603-4638" not in p1["ISSN_All_Valid"]
    assert p1["Active_From"] == "2009"
    assert p1["Active_To"] == "2016"
    assert "Web of Science [CABI] (2009-2016)" in p1["Indexed_In"]

    p2 = parse_nrs_item(items[2])
    assert p2["Edition_Type"] == "Proceedings / Collection / Сборник"
    assert p2["Primary_ID"] == "ISBN:9789542104636"
    assert p2["ISBN_All_Valid"] == "9789542104636"
    assert p2["Publisher"] == "Икономически университет - Варна"
    assert p2["City"] == "Варна"

    df_all, df_sum = build_nacid_nrs_dataframes(items)
    assert len(df_all) == 3
    assert set(df_sum["Status"]) == {"Active", "Inactive"}
    assert "City" in df_all.columns

    # Verify RAS load_nrs_cache() reads nested registerEntryNumbers cleanly and ignores `note`
    cache_file = tmp_path / "live_nrs_cache.json"
    save_nrs_cache_atomic(cache_file, items, source_url="https://nrs.nacid.bg/api/Public/Nrs/GetInactiveAndActive")
    ras_lookup = ras_load_nrs_cache(str(cache_file))
    assert ras_lookup is not None
    assert "0861-7562" in ras_lookup and ras_lookup["0861-7562"]["active"] is True
    assert "2683-1279" in ras_lookup
    assert "0205-1745" not in ras_lookup  # must not come from `note`
    assert "1313-6577" in ras_lookup and ras_lookup["1313-6577"]["active"] is False
    assert "2603-4638" not in ras_lookup  # must not come from `note`
    assert "9789542104636" in ras_lookup and ras_lookup["9789542104636"]["active"] is True
