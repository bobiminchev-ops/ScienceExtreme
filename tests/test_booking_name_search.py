"""Offline unit & async tests for Booking.com Property Name Search guard (Variant A)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from connectors.booking.connector import (
    PROPERTY_NAME_MATCH_THRESHOLD,
    BookingConnector,
    build_property_search_attempts,
    select_best_property_card,
)
from core.geo_scope import infer_property_search_country_code, score_property_name_match


ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# 1. score_property_name_match precision & slug-inflation guard
# ---------------------------------------------------------------------------

def test_score_rejects_unrelated_isperikh_property():
    sc = score_property_name_match(
        query="Хотел Бургас",
        title_text="Къщата гр Исперих",
        url_text="https://www.booking.com/hotel/bg/kshchata-gr-isperikh.html",
        address_text="улица Христо Ботев 49, 7400 Isperikh, Bulgaria, Razgrad Province",
    )
    assert sc == 0.0


def test_score_rejects_other_burgas_hotels_despite_city_slug():
    for title, slug in [
        ("Aqua Hotel", "aqua-burgas.html"),
        ("Hotel Mirage", "mirage-burgas.html"),
        ("Hotel Primoretz", "primoretz.html"),
    ]:
        sc = score_property_name_match(
            query="Хотел Бургас",
            title_text=title,
            url_text=f"https://www.booking.com/hotel/bg/{slug}",
            address_text="Burgas, Bulgaria",
        )
        assert sc < PROPERTY_NAME_MATCH_THRESHOLD, f"False match for {title}: {sc}"


def test_score_exact_hotel_burgas_outranks_burgas_beach():
    exact = score_property_name_match(
        query="Хотел Бургас",
        title_text="Hotel Burgas",
        url_text="https://www.booking.com/hotel/bg/burgas.html",
        address_text="Burgas Center, Burgas",
    )
    partial = score_property_name_match(
        query="Хотел Бургас",
        title_text="Burgas Beach Hotel",
        url_text="https://www.booking.com/hotel/bg/burgas-beach.html",
        address_text="Sunny Beach",
    )
    assert exact >= 0.99
    assert exact > partial


def test_score_matches_valid_bilingual_queries():
    valid_pairs = [
        ("Хотел Луксор Бургас", "Hotel Luxor", "luxor-burgas.html", "Burgas"),
        ("Хотел Аква Бургас", "Aqua Hotel", "aqua-burgas.html", "Burgas"),
        ("Семеен Хотел Даф Обзор", "Family Hotel Daf", "daf-obzor.html", "Obzor"),
        ("Гранд Хотел Приморец", "Grand Hotel & SPA Primoretz", "grand-primoretz.html", "Burgas"),
        ("Хотел Авеню Бургас", "Avenue Hotel", "avenue-burgas.html", "Burgas"),
        ("Хотел България Бургас", "Hotel Bulgaria", "bulgaria-burgas.html", "Burgas"),
        ("Хотел Мираж Бургас", "Mirage Hotel", "mirage-burgas.html", "Burgas"),
    ]
    for query, title, slug, addr in valid_pairs:
        sc = score_property_name_match(
            query=query,
            title_text=title,
            url_text=f"https://www.booking.com/hotel/bg/{slug}",
            address_text=addr,
        )
        assert sc >= 0.70, f"Expected match for {query!r} vs {title!r}, got {sc}"


def test_score_falls_back_to_slug_when_title_missing():
    sc = score_property_name_match(
        query="Hotel Luxor",
        title_text="",
        url_text="https://www.booking.com/hotel/bg/luxor-burgas.html",
        address_text="Burgas",
    )
    assert sc >= 0.85


# ---------------------------------------------------------------------------
# 2. Attempt builder & card selector (no blind fallback to valid_cards[0])
# ---------------------------------------------------------------------------

def test_build_property_search_attempts_cyrillic_en_ui():
    attempts = build_property_search_attempts("Хотел Бургас", "en-us")
    assert attempts == [
        ("Хотел Бургас", "en-us"),
        ("Hotel Burgas", "en-us"),
        ("Хотел Бургас", "bg-bg"),
    ]


def test_build_property_search_attempts_cyrillic_bg_ui():
    attempts = build_property_search_attempts("Хотел Бургас", "bg-bg")
    assert attempts == [
        ("Хотел Бургас", "bg-bg"),
        ("Hotel Burgas", "en-us"),
    ]


def test_build_property_search_attempts_latin_single():
    attempts = build_property_search_attempts("Hotel Burgas", "en-us")
    assert attempts == [("Hotel Burgas", "en-us")]


def test_select_best_property_card_never_returns_blind_first_card():
    cards = [
        {
            "href": "https://www.booking.com/hotel/bg/kshchata-gr-isperikh.html",
            "title_text": "Къщата гр Исперих",
            "address_text": "Isperikh",
            "distance_text": None,
        },
        {
            "href": "https://www.booking.com/hotel/bg/aqua-burgas.html",
            "title_text": "Aqua Hotel",
            "address_text": "Burgas",
            "distance_text": "1.2 km from center",
        },
    ]
    matched, best_sc, top_card = select_best_property_card("Хотел Бургас", cards)
    assert matched is None
    assert best_sc < PROPERTY_NAME_MATCH_THRESHOLD
    assert top_card is not None


# ---------------------------------------------------------------------------
# 3. Async BookingConnector.discover_urls tests (mock Playwright page)
# ---------------------------------------------------------------------------

class _FakePage:
    def __init__(self, responses):
        self._responses = list(responses)
        self.visited_urls = []
        self.url = ""
        self._current_idx = -1

    async def goto(self, url, **kwargs):
        self.visited_urls.append(url)
        self._current_idx += 1
        resp = self._responses[min(self._current_idx, len(self._responses) - 1)]
        self.url = resp.get("final_url", url)

    async def wait_for_selector(self, *args, **kwargs):
        return None

    async def wait_for_timeout(self, *args, **kwargs):
        return None

    async def evaluate(self, *args, **kwargs):
        return None

    def current_cards(self):
        resp = self._responses[min(self._current_idx, len(self._responses) - 1)]
        return resp.get("cards", [])


def test_discover_urls_property_search_retries_transliterated_and_matches():
    connector = BookingConnector()
    fake_page = _FakePage([
        {
            "cards": [
                {
                    "href": "https://www.booking.com/hotel/bg/kshchata-gr-isperikh.html",
                    "title_text": "Къщата гр Исперих",
                    "address_text": "Isperikh",
                    "distance_text": None,
                }
            ]
        },
        {
            "cards": [
                {
                    "href": "https://www.booking.com/hotel/bg/burgas.html",
                    "title_text": "Hotel Burgas",
                    "address_text": "Burgas Center, Burgas",
                    "distance_text": "0.5 km from center",
                }
            ]
        },
    ])

    async def _fake_extract(page, *args, **kwargs):
        return page.current_cards()

    connector._extract_search_cards = _fake_extract
    geo_stats = {"excluded_stage1": 0, "excluded_stage2": 0, "excluded_name_mismatch": 0}
    logs = []

    res = asyncio.run(
        connector.discover_urls(
            destination="Хотел Бургас",
            category="Property Name Search",
            filters={
                "property_name_search": True,
                "site_lang": "en-us",
                "geo_enforce": False,
                "_geo_stats": geo_stats,
            },
            page=fake_page,
            log_fn=logs.append,
        )
    )

    assert len(res) == 1
    assert res[0]["Property_URL"] == "https://www.booking.com/hotel/bg/burgas.html"
    assert res[0]["Name_Match_Score"] >= 0.99
    assert geo_stats["excluded_name_mismatch"] == 0
    assert len(fake_page.visited_urls) == 2
    assert "Hotel%20Burgas" in fake_page.visited_urls[1]


def test_discover_urls_property_search_variant_a_skips_all_mismatches():
    connector = BookingConnector()
    wrong_cards = [
        {
            "href": "https://www.booking.com/hotel/bg/kshchata-gr-isperikh.html",
            "title_text": "Къщата гр Исперих",
            "address_text": "Isperikh",
            "distance_text": None,
        }
    ]
    fake_page = _FakePage([{"cards": wrong_cards}, {"cards": wrong_cards}, {"cards": wrong_cards}])

    async def _fake_extract(page, *args, **kwargs):
        return page.current_cards()

    connector._extract_search_cards = _fake_extract
    geo_stats = {"excluded_stage1": 0, "excluded_stage2": 0, "excluded_name_mismatch": 0}
    logs = []

    res = asyncio.run(
        connector.discover_urls(
            destination="Хотел Бургас",
            category="Property Name Search",
            filters={
                "property_name_search": True,
                "site_lang": "en-us",
                "geo_enforce": False,
                "_geo_stats": geo_stats,
            },
            page=fake_page,
            log_fn=logs.append,
        )
    )

    assert res == []
    assert geo_stats["excluded_name_mismatch"] == 1
    assert len(fake_page.visited_urls) == 3
    assert any("NAME_MISMATCH" in ln for ln in logs)


def test_discover_urls_property_search_accepts_direct_redirect():
    connector = BookingConnector()
    fake_page = _FakePage([
        {
            "final_url": "https://www.booking.com/hotel/bg/burgas.html?aid=123",
            "cards": [],
        }
    ])

    async def _fake_extract(page, *args, **kwargs):
        return page.current_cards()

    connector._extract_search_cards = _fake_extract
    geo_stats = {"excluded_stage1": 0, "excluded_stage2": 0, "excluded_name_mismatch": 0}

    res = asyncio.run(
        connector.discover_urls(
            destination="Хотел Бургас",
            category="Property Name Search",
            filters={
                "property_name_search": True,
                "site_lang": "en-us",
                "geo_enforce": False,
                "_geo_stats": geo_stats,
            },
            page=fake_page,
        )
    )

    assert len(res) == 1
    assert res[0]["Property_URL"] == "https://www.booking.com/hotel/bg/burgas.html"
    assert res[0]["Direct_Redirect"] is True
    assert geo_stats["excluded_name_mismatch"] == 0


def test_engine_audit_log_tracks_excluded_name_mismatch():
    eng_path = ROOT / "core" / "engine.py"
    src = eng_path.read_text(encoding="utf-8")
    assert '"excluded_name_mismatch": 0' in src
    assert '"Excluded_Name_Mismatch_Count": geo_stats["excluded_name_mismatch"]' in src


# ---------------------------------------------------------------------------
# 4. Country-code inference & foreign-homonym guard (e.g. /hotel/de/burgas.html)
# ---------------------------------------------------------------------------

def test_infer_property_search_country_code_cases():
    assert infer_property_search_country_code("Хотел Бургас") == "bg"
    assert infer_property_search_country_code("Хотел Бургас", explicit_code="de") == "de"
    assert infer_property_search_country_code("Хотел Бургас, Германия") == "de"
    assert infer_property_search_country_code("Хотел Бургас Германия") == "de"
    assert infer_property_search_country_code("Хотел Атина Гърция") == "gr"
    assert infer_property_search_country_code("Хотел Италия") == "bg"
    assert infer_property_search_country_code("Hotel Burgas") is None
    assert infer_property_search_country_code("Hotel Burgas", explicit_code="bg") == "bg"
    assert infer_property_search_country_code("Hotel Burgas, Bulgaria") == "bg"
    assert infer_property_search_country_code("Hotel Burgas, Germany") == "de"
    assert infer_property_search_country_code("Hotel Sofia, Paris") is None


def test_build_property_search_attempts_country_qualified():
    assert build_property_search_attempts("Хотел Бургас", "en-us", expected_country_code="bg") == [
        ("Хотел Бургас", "en-us"),
        ("Hotel Burgas, Bulgaria", "en-us"),
        ("Хотел Бургас", "bg-bg"),
    ]
    assert build_property_search_attempts("Hotel Burgas", "en-us", expected_country_code="bg") == [
        ("Hotel Burgas", "en-us"),
        ("Hotel Burgas, Bulgaria", "en-us"),
    ]
    assert build_property_search_attempts("Hotel Burgas, Bulgaria", "en-us", expected_country_code="bg") == [
        ("Hotel Burgas, Bulgaria", "en-us"),
    ]


def test_select_best_property_card_rejects_foreign_homonym():
    cards = [
        {
            "href": "https://www.booking.com/hotel/de/burgas.html",
            "title_text": "Hotel Burgas",
            "address_text": "Hohenerxlebener Straße 100, 39418 Staßfurt, Germany",
            "distance_text": None,
        },
        {
            "href": "https://www.booking.com/hotel/bg/burgas.html",
            "title_text": "Hotel Burgas",
            "address_text": "Burgas Center, Burgas, Bulgaria",
            "distance_text": "0.5 km from center",
        },
    ]
    matched, best_sc, _ = select_best_property_card(
        "Хотел Бургас", cards, expected_country_code="bg"
    )
    assert matched is not None
    assert matched["href"] == "https://www.booking.com/hotel/bg/burgas.html"
    assert best_sc >= 0.99

    # When ONLY the German homonym exists, must reject completely
    matched_only_de, sc_only_de, top_only_de = select_best_property_card(
        "Хотел Бургас", [cards[0]], expected_country_code="bg"
    )
    assert matched_only_de is None
    assert sc_only_de == 0.0
    assert top_only_de is None


def test_discover_urls_rejects_german_hotel_burgas_for_cyrillic_query():
    connector = BookingConnector()
    german_card = [
        {
            "href": "https://www.booking.com/hotel/de/burgas.html",
            "title_text": "Hotel Burgas",
            "address_text": "Staßfurt, Germany",
            "distance_text": None,
        }
    ]
    fake_page = _FakePage([{"cards": german_card}, {"cards": german_card}, {"cards": german_card}])

    async def _fake_extract(page, *args, **kwargs):
        return page.current_cards()

    connector._extract_search_cards = _fake_extract
    geo_stats = {"excluded_stage1": 0, "excluded_stage2": 0, "excluded_name_mismatch": 0}
    logs = []

    res = asyncio.run(
        connector.discover_urls(
            destination="Хотел Бургас",
            category="Property Name Search",
            filters={
                "property_name_search": True,
                "site_lang": "en-us",
                "geo_enforce": False,
                "_geo_stats": geo_stats,
            },
            page=fake_page,
            log_fn=logs.append,
        )
    )

    assert res == []
    assert geo_stats["excluded_name_mismatch"] == 1
    assert "Bulgaria" in fake_page.visited_urls[1]
    assert any("foreign-country" in ln for ln in logs)


def test_discover_urls_rejects_foreign_direct_redirect():
    connector = BookingConnector()
    fake_page = _FakePage([
        {"final_url": "https://www.booking.com/hotel/de/burgas.html", "cards": []},
        {"final_url": "https://www.booking.com/hotel/bg/burgas.html", "cards": []},
    ])

    async def _fake_extract(page, *args, **kwargs):
        return page.current_cards()

    connector._extract_search_cards = _fake_extract
    geo_stats = {"excluded_stage1": 0, "excluded_stage2": 0, "excluded_name_mismatch": 0}
    logs = []

    res = asyncio.run(
        connector.discover_urls(
            destination="Хотел Бургас",
            category="Property Name Search",
            filters={
                "property_name_search": True,
                "site_lang": "en-us",
                "geo_enforce": False,
                "_geo_stats": geo_stats,
            },
            page=fake_page,
            log_fn=logs.append,
        )
    )

    assert len(res) == 1
    assert res[0]["Property_URL"] == "https://www.booking.com/hotel/bg/burgas.html"
    assert res[0]["Country_Code_URL"] == "bg"
    assert geo_stats["excluded_name_mismatch"] == 0
    assert any("Direct redirect rejected" in ln for ln in logs)
