"""Offline unit tests for Booking.com star-category filtering (nflt=class=..., Stage 2/3 guard & GUI wiring)."""

from __future__ import annotations

import ast
import asyncio
import json
import sys
import types
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from connectors.booking.connector import (
    BookingConnector,
    VALID_STAR_CATEGORIES,
    matches_star_category_filter,
    normalize_star_categories,
)
from core.engine import ScienceExtremeEngine


ROOT = Path(__file__).resolve().parent.parent


def test_normalize_star_categories_variants_and_ordering():
    assert VALID_STAR_CATEGORIES == ("1", "2", "3", "4", "5", "0")
    assert normalize_star_categories(None) == []
    assert normalize_star_categories("") == []
    assert normalize_star_categories([]) == []
    assert normalize_star_categories("all") == []
    assert normalize_star_categories(["4", "all"]) == []
    assert normalize_star_categories("всички") == []

    assert normalize_star_categories("5★, 4*, 4") == ["4", "5"]
    assert normalize_star_categories(["3", "1", "5"]) == ["1", "3", "5"]
    assert normalize_star_categories("unrated; 4★") == ["4", "0"]
    assert normalize_star_categories(["0", "2"]) == ["2", "0"]
    assert normalize_star_categories("invalid, 9, -1") == []


def test_matches_star_category_filter():
    # Unfiltered passes everything
    assert matches_star_category_filter(3, []) is True
    assert matches_star_category_filter(None, None) is True

    # Specific star categories
    assert matches_star_category_filter(4, ["4", "5"]) is True
    assert matches_star_category_filter("5", ["4", "5"]) is True
    assert matches_star_category_filter(4.0, ["4", "5"]) is True
    assert matches_star_category_filter(3, ["4", "5"]) is False
    assert matches_star_category_filter(None, ["4", "5"]) is False
    assert matches_star_category_filter("", ["4", "5"]) is False

    # Unrated ('0') accepts None, empty, or 0
    assert matches_star_category_filter(None, ["0"]) is True
    assert matches_star_category_filter(0, ["0"]) is True
    assert matches_star_category_filter(2, ["0"]) is False
    assert matches_star_category_filter(None, ["4", "0"]) is True


def test_booking_build_search_url_nflt_combinations():
    conn = BookingConnector()
    assert conn.get_capabilities()["star_categories"] == list(VALID_STAR_CATEGORIES)

    # 1. Unfiltered hotels -> exact backward-compatible nflt=ht_id=204
    url_plain = conn._build_search_url("Burgas", {"property_types": ["hotels"]}, offset=0)
    qs_plain = parse_qs(urlparse(url_plain).query)
    assert qs_plain["nflt"] == ["ht_id=204"]

    # 2. Hotels + 4★ & 5★ -> combined ht_id and class tokens
    url_45 = conn._build_search_url(
        "Burgas",
        {"property_types": ["hotels"], "star_categories": ["5", "4"]},
        offset=25,
    )
    qs_45 = parse_qs(urlparse(url_45).query)
    assert qs_45["nflt"] == ["ht_id=204;class=4;class=5"]

    # 3. All property types + 3★ only -> nflt=class=3
    url_all3 = conn._build_search_url(
        "Burgas",
        {"property_types": ["all"], "star_categories": ["3"]},
        offset=0,
    )
    qs_all3 = parse_qs(urlparse(url_all3).query)
    assert qs_all3["nflt"] == ["class=3"]

    # 4. Apartments + unrated (0★) -> nflt=ht_id=201;ht_id=220;class=0
    url_apt0 = conn._build_search_url(
        "Burgas",
        {"property_types": ["apartments"], "star_categories": ["0"]},
        offset=0,
    )
    qs_apt0 = parse_qs(urlparse(url_apt0).query)
    assert qs_apt0["nflt"] == ["ht_id=201;ht_id=220;class=0"]

    # 5. Property name search skips nflt even if star_categories is populated
    url_prop = conn._build_search_url(
        "Hotel Aqua Burgas",
        {"property_name_search": True, "property_types": ["hotels"], "star_categories": ["4"]},
        offset=0,
    )
    qs_prop = parse_qs(urlparse(url_prop).query)
    assert "nflt" not in qs_prop


def test_booking_extract_property_stars_jsonld_and_dom_when_filter_active():
    conn = BookingConnector()

    class _FakeResp:
        status = 200

    class _FakePage:
        def __init__(self, html: str, url: str):
            self._html = html
            self.url = url

        async def goto(self, url: str, **kwargs):
            return _FakeResp()

        async def wait_for_timeout(self, ms: int):
            return None

        async def evaluate(self, script: str, *args):
            return None

        async def content(self) -> str:
            return self._html

        def locator(self, selector: str):
            class _NoopLoc:
                first = property(lambda self: self)
                async def is_visible(self, **kw): return False
                async def count(self): return 0
                async def click(self, **kw): return None
            return _NoopLoc()

    # Case A: JSON-LD starRating (no DOM star spans)
    html_jsonld = """
    <html><head>
      <script type="application/ld+json">
      {"@type": "Hotel", "name": "Grand Hotel Primoretz",
       "starRating": {"@type": "Rating", "ratingValue": "5"},
       "aggregateRating": {"ratingValue": 9.1, "reviewCount": 420},
       "address": {"streetAddress": "2 Knyaz Al. Batenberg", "addressLocality": "Burgas", "addressRegion": "Burgas"}}
      </script>
    </head><body></body></html>
    """
    rec_a = asyncio.run(
        conn.extract_property(
            url="https://www.booking.com/hotel/bg/primoretz.html",
            destination_info={"Destination_Query": "Burgas", "Destination_Category": "Бургас"},
            filters={"no_dates": True, "star_categories": ["5"]},
            selected_fields=["Property_Name"],  # Star_Category omitted intentionally
            page=_FakePage(html_jsonld, "https://www.booking.com/hotel/bg/primoretz.html"),
        )
    )
    assert rec_a["Star_Category"] == 5

    # Case B: DOM rating-stars spans extracted even when Star_Category is not in selected_fields
    html_dom = """
    <html><body>
      <h2 class="pp-header__title">Hotel Bulgaria</h2>
      <span data-testid="rating-stars"><span>*</span><span>*</span><span>*</span><span>*</span></span>
      <span class="hp_address_subtitle">21 Alexandrovska Str., 8000 Burgas, Bulgaria</span>
    </body></html>
    """
    rec_b = asyncio.run(
        conn.extract_property(
            url="https://www.booking.com/hotel/bg/bulgaria.html",
            destination_info={"Destination_Query": "Burgas", "Destination_Category": "Бургас"},
            filters={"no_dates": True, "star_categories": ["4"]},
            selected_fields=["Property_Name"],  # Star_Category omitted intentionally
            page=_FakePage(html_dom, "https://www.booking.com/hotel/bg/bulgaria.html"),
        )
    )
    assert rec_b["Star_Category"] == 4


def test_engine_enforces_star_filter_before_review_extreme_and_logs_audit(tmp_path: Path):
    """Out-of-category properties are excluded BEFORE ReviewExtreme; Direct URLs bypass star filtering."""
    reviewed_urls: List[str] = []
    exported_payload: Dict[str, Any] = {}

    u_5star = "https://www.booking.com/hotel/bg/five-star.html"
    u_3star = "https://www.booking.com/hotel/bg/three-star.html"
    u_unrated = "https://www.booking.com/hotel/bg/unrated-apt.html"
    u_direct_2star = "https://www.booking.com/hotel/bg/direct-two-star.html"

    star_by_url = {
        u_5star: 5,
        u_3star: 3,
        u_unrated: None,
        u_direct_2star: 2,
    }
    name_by_url = {
        u_5star: "Grand 5* Hotel",
        u_3star: "Mid 3* Hotel",
        u_unrated: "Unrated Studio",
        u_direct_2star: "Direct 2* Hotel",
    }

    async def _fake_discover_urls(self, destination, category, filters, page, log_fn=None, stop_check=None):
        return [
            {
                "Destination_Query": destination,
                "Search_Subquery": destination,
                "Destination_Category": category,
                "Property_URL": u,
                "Country_Code_URL": "bg",
                "Card_Distance_km": 0.5,
                "Card_Address_Text": "8000 Burgas, Bulgaria",
            }
            for u in (u_5star, u_3star, u_unrated)
        ]

    async def _fake_extract_property(self, url, destination_info, filters, selected_fields, page, extended_wait=False):
        return {
            "Platform": "Booking.com",
            "Destination_Query": destination_info.get("Destination_Query", "Burgas"),
            "Destination_Category": destination_info.get("Destination_Category", "Бургас"),
            "Property_Name": name_by_url[url],
            "Property_URL": url,
            "Property_Type": "Hotel",
            "Star_Category": star_by_url[url],
            "Location_Area": "8000 Burgas, Bulgaria",
            "Distance_Center_km": 0.5,
            "Overall_Rating_Raw": 8.8,
            "Overall_Rating_Norm_10": 8.8,
            "Review_Count": 120,
            "Extraction_Status": "OK",
            "Country_Code_URL": "bg",
            "Raw_Description_Text": "Business hotel in Burgas.",
        }

    async def _fake_extract_reviews(
        self, url, destination_info, filters, review_cfg, page, property_name=None, **kwargs
    ):
        reviewed_urls.append(url)
        return [{"Property_URL": url, "Property_Name": property_name, "Review_Score": 9.0}]

    class _DummyAsyncPW:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, exc_type, exc, tb):
            return False

    fake_pw_mod = types.ModuleType("playwright")
    fake_pw_async = types.ModuleType("playwright.async_api")
    fake_pw_async.async_playwright = lambda: _DummyAsyncPW()

    async def _fake_open_browser(self, *args, **kwargs):
        return {"browser": None, "persistent_ctx": None, "channel": "mock"}

    async def _fake_acquire_page(self, *args, **kwargs):
        return None, object()

    async def _fake_release_page(self, *args, **kwargs):
        return None

    async def _fake_close_browser(self, *args, **kwargs):
        return None

    def _fake_export_package(self, records, output_dir, run_meta, **kwargs):
        exported_payload["records"] = list(records)
        exported_payload["run_meta"] = dict(run_meta)
        exported_payload["reviews"] = list(kwargs.get("reviews") or [])
        return {"xlsx": None, "csv": None}

    config: Dict[str, Any] = {
        "destinations": [
            {"name": "Burgas", "category": "Бургас", "country_code": "bg", "is_direct_url": False, "url": None},
            {
                "name": "Direct Two Star",
                "category": "Direct URL",
                "country_code": "bg",
                "is_direct_url": True,
                "url": u_direct_2star,
            },
        ],
        "filters": {
            "property_types": ["hotels"],
            "star_categories": ["4", "5"],
            "no_dates": True,
            "geo_scope_mode": "strict",
            "geo_enforce": True,
            "auto_split_subqueries": False,
        },
        "selected_fields": ["Property_Name", "Star_Category", "Location_Area", "Review_Count"],
        "review_extreme": {"enabled": True, "max_pages": 1, "text_only": False},
        "compliance": {"jitter_min": 0.01, "jitter_max": 0.01, "geo_audit": True, "auto_retry": False},
        "output": {"base_dir": str(tmp_path), "export_xlsx": False, "export_csv": False, "ui_language": "bg"},
    }

    with patch.dict(sys.modules, {"playwright": fake_pw_mod, "playwright.async_api": fake_pw_async}),          patch.object(BookingConnector, "discover_urls", new=_fake_discover_urls),          patch.object(BookingConnector, "extract_property", new=_fake_extract_property),          patch.object(BookingConnector, "extract_reviews", new=_fake_extract_reviews),          patch.object(ScienceExtremeEngine, "_open_session_browser", new=_fake_open_browser),          patch.object(ScienceExtremeEngine, "_acquire_page", new=_fake_acquire_page),          patch.object(ScienceExtremeEngine, "_release_page", new=_fake_release_page),          patch.object(ScienceExtremeEngine, "_close_session_browser", new=_fake_close_browser),          patch("core.engine.jitter_sleep", new=lambda *a, **kw: asyncio.sleep(0)):
        engine = ScienceExtremeEngine(connector_id="booking", log_callback=lambda _m: None)
        with patch.object(engine.exporter, "export_package", new=types.MethodType(_fake_export_package, engine.exporter)):
            asyncio.run(engine.run_session(config))

    # ReviewExtreme MUST run ONLY for the 5★ hotel and the Direct URL (NOT 3★ or Unrated!)
    assert set(reviewed_urls) == {u_5star, u_direct_2star}
    assert u_3star not in reviewed_urls
    assert u_unrated not in reviewed_urls

    # Exported dataset keeps only 5★ + Direct URL
    exported_urls = {r["Property_URL"] for r in exported_payload["records"]}
    assert exported_urls == {u_5star, u_direct_2star}

    # Audit log captures filter & exclusion counts
    meta = exported_payload["run_meta"]
    assert meta["Star_Category_Filter"] == "4★, 5★"
    assert meta["Excluded_Star_Category_Count"] == 2
    assert meta["Excluded_Out_Of_Scope_Count"] == 2


def test_booking_stars_gui_wiring_and_locales_parity():
    bg = json.loads((ROOT / "locales" / "bg.json").read_text(encoding="utf-8"))
    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    assert set(bg.keys()) == set(en.keys())
    for key in (
        "scope_stars_title",
        "star_all",
        "star_5",
        "star_4",
        "star_3",
        "star_2",
        "star_1",
        "star_0",
        "scope_stars_hint",
    ):
        assert key in bg and bg[key].strip()
        assert key in en and en[key].strip()

    scope_src = (ROOT / "gui" / "tabs" / "tab_scope.py").read_text(encoding="utf-8")
    ast.parse(scope_src, filename="gui/tabs/tab_scope.py")
    assert "self.stars_frame" in scope_src
    assert 'if platform_id == "booking":' in scope_src
    assert '"star_categories"' in scope_src
    assert "def _on_all_stars" in scope_src
    assert "def _on_specific_star" in scope_src
