"""Offline unit tests for Platform #6: NTR Bulgaria multi-hotel name search, match modes & GUI wiring."""

from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

import openpyxl
import pandas as pd

from connectors.ntr_bulgaria.connector import (
    NTR_KEYWORD_MATCH_MODES,
    NTRBulgariaConnector,
    matches_ntr_keyword,
    parse_ntr_keywords,
)
from core.engine import ScienceExtremeEngine


ROOT = Path(__file__).resolve().parent.parent


def test_parse_ntr_keywords_splits_deduplicates_and_cleans():
    assert parse_ntr_keywords(None) == []
    assert parse_ntr_keywords("") == []
    assert parse_ntr_keywords("   ; ;  ") == []
    assert parse_ntr_keywords("Аква") == ["Аква"]
    assert parse_ntr_keywords("Аква; България ; Приморец; аква") == ["Аква", "България", "Приморец"]
    assert parse_ntr_keywords("  Хотел   Луксор \n Приморец ; Мираж ") == [
        "Хотел Луксор",
        "Приморец",
        "Мираж",
    ]


def test_matches_ntr_keyword_all_four_modes():
    assert NTR_KEYWORD_MATCH_MODES == ("name_word", "name_exact", "name_contains", "full_record")

    # 1. name_word (default): whole word in Property_Name; excludes compound words & firm-only hits
    assert matches_ntr_keyword('"Аква"', "Аква", mode="name_word") is True
    assert matches_ntr_keyword('ХОТЕЛ "АКВА"', "Аква", mode="name_word") is True
    assert matches_ntr_keyword("Вила Аква", "Аква", mode="name_word") is True
    assert matches_ntr_keyword("АКВА НЕВИС", "Аква", mode="name_word") is True
    assert matches_ntr_keyword('"АКВАМАРИН"', "Аква", mode="name_word") is False
    assert matches_ntr_keyword('ХОТЕЛ "АКВАЛАЙФ СПОРТ"', "Аква", mode="name_word") is False
    assert matches_ntr_keyword('Къща за гости "РОКА"', "Аква", mode="name_word") is False

    # 2. name_exact: exact property name ignoring quotes & standard accommodation type prefixes
    assert matches_ntr_keyword('"Аква"', "Аква", mode="name_exact") is True
    assert matches_ntr_keyword("АКВА", "Аква", mode="name_exact") is True
    assert matches_ntr_keyword('Хотел "Аква"', "Аква", mode="name_exact") is True
    assert matches_ntr_keyword('"Аква"', "Хотел Аква", mode="name_exact") is True
    assert matches_ntr_keyword('"Вила Аква"', "Аква", mode="name_exact") is False
    assert matches_ntr_keyword('"Вила Аква"', "Вила Аква", mode="name_exact") is True
    assert matches_ntr_keyword("АКВА НЕВИС", "Аква", mode="name_exact") is False

    # 3. name_contains: substring anywhere in Property_Name; still excludes non-name hits
    assert matches_ntr_keyword('"АКВАМАРИН"', "Аква", mode="name_contains") is True
    assert matches_ntr_keyword('"Комплекс Акварел 3"', "Аква", mode="name_contains") is True
    assert matches_ntr_keyword('Къща за гости "РОКА"', "Аква", mode="name_contains") is False

    # 4. full_record: passes every record returned by NTR API
    assert matches_ntr_keyword('Къща за гости "РОКА"', "Аква", mode="full_record") is True
    assert matches_ntr_keyword(None, "Аква", mode="full_record") is True


def test_build_search_expression_single_and_multi_keyword():
    conn = NTRBulgariaConnector()

    # Exact backward-compatible syntax for single keyword & municipality
    expr_single = conn.build_search_expression(municipality="Бургас", keyword="Аква")
    assert expr_single == "(*Аква*) AND [TOMunicipality = Бургас]"

    # Country-wide single keyword without municipality
    expr_nationwide = conn.build_search_expression(keyword="Приморец")
    assert expr_nationwide == "(*Приморец*)"

    # Direct multi-keyword call builds OR group safely
    expr_multi = conn.build_search_expression(municipality="Бургас", keyword="Аква; България")
    assert expr_multi == "((*Аква*) OR (*България*)) AND [TOMunicipality = Бургас]"

    # Empty keyword preserves plain municipality filter
    assert conn.build_search_expression(municipality="Бургас", star_category="4") == (
        "[TOMunicipality = Бургас] AND [CategoryGiven = 4]"
    )


def _fake_ntr_api_item(unid: str, name: str, mun: str = "Бургас", cert: str = "00001") -> Dict[str, Any]:
    return {
        "@unid": unid,
        "FormDB": "1",
        "CNumber": cert,
        "TOName": name,
        "TOSubType1": "Хотел",
        "CategoryGiven": "4",
        "TORoomsGiven": "80",
        "TOBedsGiven": "160",
        "TOMunicipality": mun,
        "Prefix": "гр.",
        "TOCity": mun,
        "TOAddress": "ул. Примерна 1",
    }


def test_ntr_session_multi_hotel_empty_scope_deduplicates_by_unid(tmp_path: Path):
    """Empty destinations + semicolon-separated hotel list queries each name nationwide and deduplicates UNIDs."""
    called_exprs: List[str] = []
    logs: List[str] = []

    async def _fake_fetch_page(self, page_index: int = 0, page_size: int = 100, search_expr: str = ""):
        called_exprs.append(search_expr)
        if page_index > 0:
            return [], 0, "https://mock.ntr"
        if "Аква" in search_expr:
            return [
                _fake_ntr_api_item("UNID_AQUA_1", "ХОТЕЛ АКВА", "Бургас", "РК-19-1001"),
                _fake_ntr_api_item("UNID_SHARED", "АКВА БЪЛГАРИЯ", "Варна", "РК-19-1002"),
            ], 2, "https://mock.ntr"
        if "България" in search_expr:
            return [
                _fake_ntr_api_item("UNID_SHARED", "АКВА БЪЛГАРИЯ", "Варна", "РК-19-1002"),
                _fake_ntr_api_item("UNID_BG_1", "ХОТЕЛ БЪЛГАРИЯ", "Бургас", "РК-19-1003"),
            ], 2, "https://mock.ntr"
        if "Приморец" in search_expr:
            return [
                _fake_ntr_api_item("UNID_PRIM_1", "ГРАНД ХОТЕЛ И СПА ПРИМОРЕЦ", "Бургас", "РК-19-1004"),
            ], 1, "https://mock.ntr"
        return [], 0, "https://mock.ntr"

    config: Dict[str, Any] = {
        "destinations": [],
        "ntr": {
            "property_type_val": "",
            "property_type_label": "Всички",
            "star_category": "",
            "settlement": "",
            "keyword": "Аква; България; Приморец",
            "keyword_match_mode": "name_word",
            "beds_from": None,
            "beds_to": None,
            "fetch_details": False,
            "anonymize_persons": True,
            "include_contacts": False,
        },
        "output": {
            "base_dir": str(tmp_path),
            "export_xlsx": True,
            "export_csv": True,
            "ui_language": "bg",
        },
    }

    with patch.object(NTRBulgariaConnector, "fetch_collection_page", new=_fake_fetch_page):
        engine = ScienceExtremeEngine(connector_id="ntr_bulgaria", log_callback=logs.append)
        exported = asyncio.run(engine.run_session(config))

    assert called_exprs == ["(*Аква*)", "(*България*)", "(*Приморец*)"]
    assert exported["csv"] is not None and exported["csv"].exists()
    assert exported["xlsx"] is not None and exported["xlsx"].exists()

    df = pd.read_csv(exported["csv"], encoding="utf-8-sig")
    # 4 unique properties (UNID_SHARED appeared in 2 queries and was deduplicated)
    assert len(df) == 4
    assert set(df["UNID"]) == {"UNID_AQUA_1", "UNID_SHARED", "UNID_BG_1", "UNID_PRIM_1"}

    wb = openpyxl.load_workbook(exported["xlsx"])
    assert wb.sheetnames == [
        "NTR_Accommodations",
        "Summary_By_Municipality",
        "Summary_By_Type_Star",
        "Codebook",
        "Audit_Log",
    ]
    wb.close()


def test_ntr_session_match_mode_filters_before_detail_enrichment_and_paginates(tmp_path: Path):
    """Exact mode filters non-matches BEFORE detail.xsp, keeps paginating past empty-match pages, and preserves cross-keyword hits."""
    detail_calls: List[str] = []

    async def _fake_fetch_page(self, page_index: int = 0, page_size: int = 100, search_expr: str = ""):
        if "Аква" in search_expr:
            if page_index == 0:
                # Full page of 100 non-exact matches (e.g. Аквамарин + firm hit Рока)
                rows = [
                    _fake_ntr_api_item("UNID_ROKA", 'Къща за гости "РОКА"', "Минерални бани", "00029"),
                    _fake_ntr_api_item("UNID_MARINE", '"АКВАМАРИН"', "Бургас", "00030"),
                ] + [
                    _fake_ntr_api_item(f"UNID_FILL_{i}", f'"АКВАЛАЙФ {i}"', "Балчик", f"10{i:03d}")
                    for i in range(98)
                ]
                return rows, 102, "https://mock.ntr"
            if page_index == 1:
                return [
                    _fake_ntr_api_item("UNID_AQUA_EXACT", '"Аква"', "Бургас", "БУ-ИЛС-А77-Г1"),
                    _fake_ntr_api_item("UNID_VILA_AQUA", '"Вила Аква"', "Бургас", "БУ-ИКЦ-1УС-1Н"),
                ], 102, "https://mock.ntr"
            return [], 102, "https://mock.ntr"
        if "Рока" in search_expr and page_index == 0:
            # UNID_ROKA was rejected under "Аква" but MUST be accepted here under "Рока"
            return [
                _fake_ntr_api_item("UNID_ROKA", 'Къща за гости "РОКА"', "Минерални бани", "00029"),
            ], 1, "https://mock.ntr"
        return [], 0, "https://mock.ntr"

    async def _fake_fetch_detail(self, unid: str, form_db: str = "1", include_contacts: bool = False):
        detail_calls.append(unid)
        return {"Owner_Name": "Тест ООД", "Operator_Name": "Тест ООД"}

    config: Dict[str, Any] = {
        "destinations": [],
        "ntr": {
            "keyword": "Аква; Рока",
            "keyword_match_mode": "name_exact",
            "fetch_details": True,
        },
        "output": {
            "base_dir": str(tmp_path),
            "export_xlsx": False,
            "export_csv": True,
            "ui_language": "bg",
        },
    }

    with patch.object(NTRBulgariaConnector, "fetch_collection_page", new=_fake_fetch_page),          patch.object(NTRBulgariaConnector, "fetch_detail_card", new=_fake_fetch_detail):
        engine = ScienceExtremeEngine(connector_id="ntr_bulgaria", log_callback=lambda _m: None)
        exported = asyncio.run(engine.run_session(config))

    df = pd.read_csv(exported["csv"], encoding="utf-8-sig")
    # Only the 2 exact matches survive (one from page 1 of "Аква", one from "Рока")
    assert set(df["UNID"]) == {"UNID_AQUA_EXACT", "UNID_ROKA"}
    # Detail enrichment MUST only run on the 2 matched records, never on the 101 filtered-out records!
    assert len(detail_calls) == 2


def test_ntr_session_multi_hotel_scoped_to_municipality(tmp_path: Path):
    """When both a municipality and a semicolon hotel list are given, every hotel query keeps the municipality filter."""
    called_exprs: List[str] = []

    async def _fake_fetch_page(self, page_index: int = 0, page_size: int = 100, search_expr: str = ""):
        called_exprs.append(search_expr)
        return [], 0, "https://mock.ntr"

    config: Dict[str, Any] = {
        "destinations": [{"name": "Бургас", "category": "Община Бургас", "country_code": "bg"}],
        "ntr": {
            "keyword": "Аква; Приморец",
            "keyword_match_mode": "name_word",
            "fetch_details": False,
        },
        "output": {
            "base_dir": str(tmp_path),
            "export_xlsx": False,
            "export_csv": True,
            "ui_language": "en",
        },
    }

    with patch.object(NTRBulgariaConnector, "fetch_collection_page", new=_fake_fetch_page):
        engine = ScienceExtremeEngine(connector_id="ntr_bulgaria", log_callback=lambda _m: None)
        asyncio.run(engine.run_session(config))

    assert called_exprs == [
        "(*Аква*) AND [TOMunicipality = Бургас]",
        "(*Приморец*) AND [TOMunicipality = Бургас]",
    ]


def test_ntr_multi_hotel_gui_wiring_and_locales_parity():
    bg = json.loads((ROOT / "locales" / "bg.json").read_text(encoding="utf-8"))
    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    assert set(bg.keys()) == set(en.keys())
    for key in (
        "ntr_kw_label",
        "ntr_kw_placeholder",
        "ntr_kw_hint",
        "ntr_dest_title",
        "ntr_kw_mode_label",
        "ntr_kw_mode_word",
        "ntr_kw_mode_exact",
        "ntr_kw_mode_contains",
        "ntr_kw_mode_full",
    ):
        assert key in bg and bg[key].strip()
        assert key in en and en[key].strip()
    assert "кирилица" in bg["ntr_kw_hint"].lower()
    assert "cyrillic" in en["ntr_kw_hint"].lower()

    app_src = (ROOT / "gui" / "app.py").read_text(encoding="utf-8")
    scope_src = (ROOT / "gui" / "tabs" / "tab_scope.py").read_text(encoding="utf-8")
    ast.parse(app_src, filename="gui/app.py")
    ast.parse(scope_src, filename="gui/tabs/tab_scope.py")

    assert "ntr_has_direct_filter" in app_src
    assert "lbl_ntr_kw_hint" in scope_src
    assert "btn_ntr_clear_kw" in scope_src
    assert "cmb_ntr_kw_mode" in scope_src
    assert '"keyword_match_mode"' in scope_src
