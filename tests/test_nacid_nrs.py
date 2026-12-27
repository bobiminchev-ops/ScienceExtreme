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
