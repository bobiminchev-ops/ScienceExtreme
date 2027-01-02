"""Offline unit & async tests for Google Maps connector improvements:
  1. Resilient 'More / Още' expansion with active polling & conditional retry locking
  2. Variant A guard for Property Name Search (no blind fallback to candidates[0])
  3. Clean Official_Website URLs (stripping utm_* and ad tracking params)
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Dict, List

from connectors.google_maps.connector import (
    MAX_REVIEW_EXPAND_RETRIES,
    PROPERTY_NAME_MATCH_THRESHOLD,
    GoogleMapsConnector,
    clean_official_website_url,
    select_best_gmaps_candidate,
)


# ---------------------------------------------------------------------------
# 1. Official_Website tracking parameter stripping
# ---------------------------------------------------------------------------

def test_clean_official_website_url_strips_utm_and_tracking():
    assert (
        clean_official_website_url(
            "https://burgas.aquahotels.com/?utm_source=google&utm_medium=gmb"
            "&utm_campaign=GoogleMyBusiness&utm_id=GoogleMyBusiness"
        )
        == "https://burgas.aquahotels.com/"
    )
    assert (
        clean_official_website_url(
            "https://hotel.bg/rooms?lang=bg&utm_source=maps&gclid=12345&room=2#prices"
        )
        == "https://hotel.bg/rooms?lang=bg&room=2#prices"
    )
    assert (
        clean_official_website_url(
            "https://www.google.com/url?q=https://dafmin.com/?utm_medium=organic&sa=D"
        )
        == "https://dafmin.com/"
    )
    assert clean_official_website_url("https://dafmin.com/") == "https://dafmin.com/"
    assert clean_official_website_url("") is None
    assert clean_official_website_url(None) is None


# ---------------------------------------------------------------------------
# 2. Property Name Search candidate selection (Variant A — no blind fallback)
# ---------------------------------------------------------------------------

def test_select_best_gmaps_candidate_matches_valid_and_rejects_mismatch():
    candidates = [
        {
            "href": "https://www.google.com/maps/place/Marina+Burgas+Hotel/@42.49,27.47,17z",
            "title": "Marina Burgas Hotel",
            "card_text": "Marina Burgas Hotel 4.5 Port Burgas",
        },
        {
            "href": "https://www.google.com/maps/place/Hotel+Burgas/@42.49,27.47,17z",
            "title": "Hotel Burgas",
            "card_text": "Hotel Burgas 4.1 5 Han Krum Str, Burgas",
        },
    ]
    matched, sc, top = select_best_gmaps_candidate("Хотел Бургас", candidates)
    assert matched is not None
    assert matched["title"] == "Hotel Burgas"
    assert sc >= 0.99

    # When ONLY unrelated/wrong hotels are returned, must NOT blindly accept candidates[0]
    wrong_only = [
        {
            "href": "https://www.google.com/maps/place/Marina+Burgas+Hotel/@42.49,27.47,17z",
            "title": "Marina Burgas Hotel",
            "card_text": "Marina Burgas Hotel 4.5 Burgas",
        },
        {
            "href": "https://www.google.com/maps/place/Aqua+Hotel/@42.51,27.46,17z",
            "title": "Aqua Hotel",
            "card_text": "Aqua Hotel 4.0 Lazur, Burgas",
        },
    ]
    matched_none, sc_low, top_wrong = select_best_gmaps_candidate("Хотел Бургас", wrong_only)
    assert matched_none is None
    assert sc_low < PROPERTY_NAME_MATCH_THRESHOLD
    assert top_wrong is not None


def test_discover_urls_gmaps_variant_a_skips_mismatched_and_counts_audit():
    connector = GoogleMapsConnector()

    class _FakeLocator:
        def __init__(self, items):
            self._items = items

        async def evaluate_all(self, script):
            return self._items

    class _FakeDiscoveryPage:
        def __init__(self, cands):
            self.url = "https://www.google.com/maps/search/Хотел%20Бургас?hl=en"
            self._cands = cands

        async def goto(self, url, **kwargs):
            return None

        async def wait_for_timeout(self, ms):
            return None

        async def evaluate(self, script, arg=None):
            if isinstance(arg, dict) and "linkSel" in arg:
                return {"state": "links", "count": len(self._cands), "h1": ""}
            return False

        def locator(self, sel):
            return _FakeLocator(self._cands)

    fake_page = _FakeDiscoveryPage([
        {
            "href": "https://www.google.com/maps/place/Marina+Burgas+Hotel/@42.49,27.47,17z",
            "title": "Marina Burgas Hotel",
            "card_text": "Marina Burgas Hotel 4.5 Burgas",
        }
    ])
    geo_stats = {"excluded_stage1": 0, "excluded_stage2": 0, "excluded_name_mismatch": 0}
    logs: List[str] = []

    res = asyncio.run(
        connector.discover_urls(
            destination="Хотел Бургас",
            category="Property Name Search",
            filters={
                "property_name_search": True,
                "site_lang": "en-us",
                "_geo_stats": geo_stats,
            },
            page=fake_page,
            log_fn=logs.append,
        )
    )

    assert res == []
    assert geo_stats["excluded_name_mismatch"] == 1
    assert any("NAME_MISMATCH" in ln for ln in logs)


# ---------------------------------------------------------------------------
# 3. Async extract_reviews() polling & retry expansion test
# ---------------------------------------------------------------------------

def _make_card_html(rid: str, text: str, expanded: bool, rooms: int | None = None) -> str:
    sub_html = (
        f'<div class="PBK6be">Rooms: {rooms}/5 · Service: 5/5 · Location: 4/5</div>'
        if (expanded and rooms is not None)
        else ""
    )
    more_btn = "" if expanded else '<button class="w8nwRe kyuRq">More</button>'
    return (
        f'<div class="jftiEf" data-review-id="{rid}">'
        f'  <span class="kvMYJc" aria-label="5 stars"></span>'
        f'  <span class="rsqaWe">a month ago on Google</span>'
        f'  <span class="wiI7pd">{text}</span>'
        f'  {more_btn}'
        f'  {sub_html}'
        f'</div>'
    )


class _FakeMouse:
    async def move(self, x, y):
        return None

    async def wheel(self, dx, dy):
        return None

    async def click(self, x, y):
        return None


class _FakeEmptyLocator:
    async def count(self):
        return 0

    @property
    def first(self):
        return self

    async def is_visible(self):
        return False


class _FakeReviewsPage:
    """Simulates a slow-to-expand Google Maps review card (expands only after 3 poll ticks / scroll retry)."""

    def __init__(self):
        self.url = "https://www.google.com/maps/place/Aqua+Hotel/@42.5110762,27.4673877,17z?hl=en"
        self.mouse = _FakeMouse()
        # r1 expands on poll tick #3 (longer than old 260ms sleep);
        # r2 ignores initial click and expands only after scrollIntoView retry!
        self.state = {
            "r1": {"clicked": 0, "poll_checks": 0, "expanded": False},
            "r2": {"clicked": 0, "scroll_retried": False, "expanded": False},
        }
        self.expand_calls = 0
        self.pending_calls = 0

    def locator(self, sel):
        return _FakeEmptyLocator()

    def get_by_role(self, role, **kwargs):
        return _FakeEmptyLocator()

    async def wait_for_timeout(self, ms):
        return None

    async def evaluate(self, script, arg=None):
        # 1. view_active()
        if "reviewTab" in script and "aria-selected" in script:
            return True
        # 2. access_limited()
        if "limited view of google maps" in script:
            return False
        # 3. sort_box fallback
        if "most relevant" in script:
            return None
        # 4. visible_ids()
        if "const ids = [];" in script and "htmlParts" not in script and "isGenuineMore" not in script:
            return ["r1", "r2"]
        # 5. click_expand_controls()
        if "const clicked = [];" in script and "isGenuineMore" in script:
            self.expand_calls += 1
            skip = set((arg or {}).get("skipList") or [])
            targets = set((arg or {}).get("targetList") or []) if (arg or {}).get("targetList") is not None else None
            scroll_first = bool((arg or {}).get("scrollFirst", False))
            clicked = []
            for rid, st in self.state.items():
                if st["expanded"]:
                    continue
                if targets is not None and rid not in targets:
                    continue
                if targets is None and rid in skip:
                    continue
                st["clicked"] += 1
                if rid == "r2" and scroll_first:
                    st["scroll_retried"] = True
                    st["expanded"] = True
                clicked.append(rid)
            return clicked
        # 6. pending_expand_controls()
        if "const pending = [];" in script and "isGenuineMore" in script:
            self.pending_calls += 1
            targets = set((arg or {}).get("targetList") or []) if (arg or {}).get("targetList") is not None else None
            skip = set((arg or {}).get("skipList") or [])
            pending = []
            for rid, st in self.state.items():
                if targets is not None and rid not in targets:
                    continue
                if targets is None and rid in skip:
                    continue
                if rid == "r1" and st["clicked"] > 0 and not st["expanded"]:
                    st["poll_checks"] += 1
                    if st["poll_checks"] >= 3:
                        st["expanded"] = True
                if not st["expanded"]:
                    pending.append(rid)
            return pending
        # 7. snapshot_incremental()
        if "htmlParts" in script:
            skip = set((arg or {}).get("skipList") or [])
            parts = []
            for rid, st in self.state.items():
                if rid in skip:
                    continue
                if rid == "r1":
                    txt = (
                        "Full expanded text for r1 with lots of useful detail about the room and spa."
                        if st["expanded"]
                        else "Truncated text for r1 …"
                    )
                    parts.append(_make_card_html("r1", txt, st["expanded"], rooms=5))
                elif rid == "r2":
                    txt = (
                        "Full expanded text for r2 recovered after scrollIntoView retry."
                        if st["expanded"]
                        else "Truncated text for r2 …"
                    )
                    parts.append(_make_card_html("r2", txt, st["expanded"], rooms=4))
            return {"html": "".join(parts), "ids": ["r1", "r2"], "parsedCount": len(parts)}
        # 8. pane_state()
        if "elementFromPoint" in script:
            return {
                "x": 200, "y": 400, "top": 0, "height": 800, "client": 800,
                "atEnd": True, "count": 2, "tag": "DIV", "cls": "m6QErb",
            }
        return None


def test_extract_reviews_polls_and_retries_stubborn_more_buttons():
    connector = GoogleMapsConnector()
    fake_page = _FakeReviewsPage()
    logs: List[str] = []

    reviews = asyncio.run(
        connector.extract_reviews(
            url=fake_page.url,
            destination_info={"Destination_Query": "Хотел Аква Бургас", "Destination_Category": "Property Name Search"},
            filters={"site_lang": "en-us"},
            review_cfg={"enabled": True, "max_pages": 1, "text_only": False},
            page=fake_page,
            property_name="Aqua Hotel",
            already_on_property_page=True,
            log_fn=logs.append,
        )
    )

    assert len(reviews) == 2
    by_text = {r["Review_General"]: r for r in reviews}
    assert any("Full expanded text for r1" in k for k in by_text)
    assert any("Full expanded text for r2 recovered after scrollIntoView retry" in k for k in by_text)
    assert all(not r["Review_General"].endswith("…") for r in reviews)
    # Hidden subscores revealed after expansion must be captured for BOTH reviews
    rooms_scores = sorted(r["Review_Score_Rooms"] for r in reviews)
    assert rooms_scores == [4.0, 5.0]
    assert fake_page.state["r2"]["scroll_retried"] is True
    assert fake_page.pending_calls >= 3
    assert MAX_REVIEW_EXPAND_RETRIES == 2


def test_gmaps_connector_does_not_block_kyuRq_more_buttons():
    conn_file = Path(__file__).resolve().parent.parent / "connectors" / "google_maps" / "connector.py"
    src = conn_file.read_text(encoding="utf-8")
    assert "classList.contains('kyuRq')" not in src
    assert 'classList.contains("kyuRq")' not in src
