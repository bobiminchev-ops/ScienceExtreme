"""Offline unit tests for Tab 1 BG Quick Select city-proper presets & 4-tier geo scope."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from core.compliance import evaluate_geo_audit
from core.geo_scope import (
    build_geo_rules,
    evaluate_stage1_card,
    expand_destinations_for_scope,
    list_bg_city_presets,
    load_bg_geo_directory,
    parse_destination_line,
    resolve_bg_city_proper,
)

ROOT = Path(__file__).resolve().parent.parent


def test_list_bg_city_presets_count_uniqueness_and_rural_exclusions():
    bg_dir = load_bg_geo_directory()
    presets = list_bg_city_presets(bg_dir)

    # 265 municipalities minus 4 rural-only municipalities (Dobrichka, Maritsa, Rodopi, Tundzha)
    assert len(presets) == 261

    ids = [p["id"] for p in presets]
    assert len(ids) == len(set(ids))
    assert len({p["bg"] for p in presets}) == len(presets)
    assert len({p["en"] for p in presets}) == len(presets)
    assert len({p["query"] for p in presets}) == len(presets)

    for rural_id in ("dobrichka_mun", "maritsa_mun", "rodopi_mun", "tundzha_mun"):
        assert rural_id not in ids


def test_city_proper_presets_key_cities_and_disambiguation():
    presets_by_id = {p["id"]: p for p in list_bg_city_presets()}

    # Major urban centers & resort-heavy municipalities resolve strictly to city proper
    assert presets_by_id["burgas_mun"]["destination_line"] == "Burgas;Бургас;bg"
    assert presets_by_id["varna_mun"]["destination_line"] == "Varna;Варна;bg"
    assert presets_by_id["plovdiv_mun"]["destination_line"] == "Plovdiv;Пловдив;bg"
    assert presets_by_id["sofia_mun"]["destination_line"] == "Sofia;София;bg"
    assert presets_by_id["nesebar_mun"]["destination_line"] == "Nesebar;Несебър;bg"
    assert presets_by_id["samokov_mun"]["destination_line"] == "Samokov;Самоков;bg"
    assert presets_by_id["avren_mun"]["destination_line"] == "Avren;Аврен;bg"
    assert presets_by_id["garmen_mun"]["destination_line"] == "Garmen;Гърмен;bg"
    assert presets_by_id["dobrich_mun"]["destination_line"] == "Dobrich;Добрич;bg"

    # Homonymous municipalities get comma-disambiguated search queries
    assert presets_by_id["byala_mun"]["destination_line"] == "Byala, Varna;Бяла (Варна);bg"
    assert presets_by_id["byala_ruse_mun"]["destination_line"] == "Byala, Ruse;Бяла (Русе);bg"
    assert presets_by_id["ivanovo_mun"]["destination_line"] == "Ivanovo, Ruse;Иваново;bg"
    assert presets_by_id["iskar_mun"]["destination_line"] == "Iskar, Pleven;Искър;bg"
    assert presets_by_id["novo_selo_mun"]["destination_line"] == "Novo Selo, Vidin;Ново село;bg"

    # Invalid / rural inputs return None safely
    assert resolve_bg_city_proper({"id": "rodopi_mun", "en": "Rodopi Municipality", "bg": "Община Родопи"}) is None
    assert resolve_bg_city_proper({}) is None


def test_city_proper_destination_lines_roundtrip_strict_mode_and_exclude_resorts():
    presets_by_id = {p["id"]: p for p in list_bg_city_presets()}

    # 1. Burgas city-proper strict mode: 1 single query, empty allowlist, excludes Sarafovo & Obzor
    parsed_burgas = parse_destination_line(presets_by_id["burgas_mun"]["destination_line"])
    assert parsed_burgas is not None
    assert parsed_burgas["name"] == "Burgas"
    assert parsed_burgas["category"] == "Бургас"
    assert parsed_burgas["country_code"] == "bg"

    strict_exp = expand_destinations_for_scope([parsed_burgas], geo_scope_mode="strict")
    assert len(strict_exp) == 1
    assert strict_exp[0]["search_query"] == "Burgas"
    assert strict_exp[0]["allowed_locations"] == []

    rules_burgas = build_geo_rules("Burgas", geo_scope_mode="strict", expected_country_code="bg")
    assert evaluate_stage1_card("bg", "12 Alexandrovska Str., 8000 Burgas, Bulgaria", rules_burgas) == "OK"
    assert evaluate_stage1_card("bg", "Sarafovo, 8016 Sarafovo, Burgas Province, Bulgaria", rules_burgas) == "RADIUS_CHECK"
    assert evaluate_stage1_card("bg", "8250 Obzor, Burgas Province, Bulgaria", rules_burgas) == "RADIUS_CHECK"
    assert evaluate_geo_audit("bg", "bg", "Burgas", "Kraymorie, Burgas Province", geo_scope_mode="strict") == "RADIUS_CHECK"
    assert evaluate_geo_audit("bg", "bg", "Burgas", "Burgas Center, 8000 Burgas", geo_scope_mode="strict") == "OK"

    # Contrast with municipality mode: expands to Burgas + Sarafovo + Kraymorie + Vetren Burgas
    mun_exp = expand_destinations_for_scope(
        [{"name": "Burgas Municipality", "category": "Община Бургас", "country_code": "bg"}],
        geo_scope_mode="municipality",
        auto_split_subqueries=True,
    )
    assert len(mun_exp) == 4
    assert "Sarafovo" in [e["search_query"] for e in mun_exp]

    # 2. Disambiguated comma query ('Byala, Ruse;Бяла (Русе);bg') parses with ';' and audits strictly on 'Byala'
    parsed_byala = parse_destination_line(presets_by_id["byala_ruse_mun"]["destination_line"])
    assert parsed_byala is not None
    assert parsed_byala["name"] == "Byala, Ruse"
    assert parsed_byala["category"] == "Бяла (Русе)"
    assert parsed_byala["country_code"] == "bg"
    assert evaluate_geo_audit("bg", "bg", parsed_byala["name"], "7100 Byala, Ruse Province, Bulgaria", geo_scope_mode="strict") == "OK"
    assert evaluate_geo_audit("bg", "bg", parsed_byala["name"], "7000 Ruse, Ruse Province, Bulgaria", geo_scope_mode="strict") == "RADIUS_CHECK"


def test_tab_scope_city_only_quick_select_wiring_and_locales():
    bg = json.loads((ROOT / "locales" / "bg.json").read_text(encoding="utf-8"))
    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    assert set(bg.keys()) == set(en.keys())
    assert "geo_city_only_chk" in bg and bg["geo_city_only_chk"].strip()
    assert "geo_city_only_chk" in en and en["geo_city_only_chk"].strip()

    scope_src = (ROOT / "gui" / "tabs" / "tab_scope.py").read_text(encoding="utf-8")
    ast.parse(scope_src, filename="gui/tabs/tab_scope.py")
    assert "list_bg_city_presets" in scope_src
    assert "chk_city_only" in scope_src
    assert "def _on_city_only_toggle" in scope_src
    assert 'if etype == "city":' in scope_src


def test_strip_province_phrases_preserves_settlement_in_two_part_addresses():
    from core.geo_scope import strip_province_phrases

    assert strip_province_phrases("Kraymorie, Burgas Province") == "kraymorie"
    assert strip_province_phrases("Obzor, Burgas Province") == "obzor"
    assert strip_province_phrases("Област Бургас, Обзор") == "obzor"
    assert strip_province_phrases("Arbanasi, Veliko Tarnovo Province") == "arbanasi"
    assert strip_province_phrases("Казанлък, Област Стара Загора") == "kazanlak"
    assert strip_province_phrases("Sofia, Sofia-Grad Province") == "sofia"
