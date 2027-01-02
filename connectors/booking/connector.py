"""Booking.com scientific connector for ScienceExtreme v1.2.1 (Supply-Side + ReviewExtreme Full-History).

Includes all live-verified refinements:
  1. Stage 1 tag-agnostic card address & distance extraction with multi-selector fallback + text regex.
  2. Stage 1 4-tier Geo-Scope early exclusion (strict / municipality / province / country) with safe pagination
     (stops only after 2 consecutive zero-in-scope pages so star-sorted Page 2 in-scope hotels are never missed).
  3. Optional date-free discovery (no_dates=True) for full inventory of seasonal destinations.
  4. Deduplicates overlapping address segments in Location_Area.
  5. Gentle programmatic scroll before DOM capture to trigger lazy-loaded review subscores.
  6. ReviewExtreme full-history pagination: multi-strategy Next/Page-N clicker with drawer scrolling,
     DOM-change polling (prevents premature Page 1 exit), pause/stop support, and GDPR Art. 5(1)(c) compliance.
"""

import json
import random
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional
from urllib.parse import quote, urlencode

from connectors.base_connector import BaseConnector
from core.geo_scope import (
    COUNTRY_CODE_TO_EN,
    bg_to_latin,
    build_geo_rules,
    evaluate_stage1_card,
    infer_property_search_country_code,
    score_property_name_match,
)
from core.review_extreme import (
    make_review_fingerprint,
    sanitize_review_record,
)


PROPERTY_TYPE_CODES = {
    "hotels": ["204"],
    "apartments": ["201", "220"],
    "guesthouses": ["216", "213", "208"],
    "all": [],
}

VALID_STAR_CATEGORIES = ("1", "2", "3", "4", "5", "0")
PROPERTY_NAME_MATCH_THRESHOLD = 0.45
_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")


def _extract_booking_url_cc(url: str) -> Optional[str]:
    m = re.search(r"/hotel/([a-z]{2})/", (url or "").lower())
    return m.group(1) if m else None


def build_property_search_attempts(
    destination: str,
    site_lang: str = "en-us",
    expected_country_code: Optional[str] = None,
) -> List[tuple]:
    """Build ordered (query, site_lang) attempts for Booking.com Property Name Search.

    For Bulgarian Cyrillic queries under an English UI (e.g. 'Хотел Бургас' with lang=en-us),
    prioritizes native Bulgarian-UI search ('bg-bg') before Latin transliteration fallbacks
    ('Hotel Burgas, Bulgaria' and 'Hotel Burgas') so Booking.com matches local property names
    directly while the country and geo-name guards block foreign homonyms and wrong hotels.
    """
    raw_q = (destination or "").strip()
    lang = (site_lang or "en-us").strip() or "en-us"
    if not raw_q:
        return []

    exp_cc = expected_country_code.strip().lower()[:2] if expected_country_code else None
    country_en = COUNTRY_CODE_TO_EN.get(exp_cc) if exp_cc else None
    norm_raw = bg_to_latin(raw_q)

    def _qualify_latin(base_q: str) -> str:
        if not base_q or not country_en:
            return base_q
        if country_en.lower() in bg_to_latin(base_q):
            return base_q
        return f"{base_q}, {country_en}"

    attempts: List[tuple] = [(raw_q, lang)]
    if _CYRILLIC_RE.search(raw_q):
        latin_q = " ".join(w.capitalize() for w in norm_raw.split()) if norm_raw else ""
        latin_qualified = _qualify_latin(latin_q) if latin_q else ""
        if lang.lower().startswith("bg"):
            if latin_qualified:
                attempts.append((latin_qualified, "en-us"))
            if latin_q and latin_q != latin_qualified:
                attempts.append((latin_q, "en-us"))
        else:
            attempts.append((raw_q, "bg-bg"))
            if latin_qualified:
                attempts.append((latin_qualified, lang))
            if latin_q and latin_q != latin_qualified:
                attempts.append((latin_q, lang))
    elif country_en and country_en.lower() not in norm_raw:
        attempts.append((f"{raw_q}, {country_en}", lang))

    deduped: List[tuple] = []
    seen = set()
    for q_val, l_val in attempts:
        key = (q_val.lower(), l_val.lower())
        if key not in seen:
            seen.add(key)
            deduped.append((q_val, l_val))
    return deduped


def select_best_property_card(
    query: str,
    card_items: List[Dict[str, Any]],
    threshold: float = PROPERTY_NAME_MATCH_THRESHOLD,
    expected_country_code: Optional[str] = None,
) -> tuple:
    """Select the best matching search card for Property Name Search without blind fallback.

    Enforces expected_country_code (if provided) by rejecting cards whose Booking.com URL
    belongs to a different country (e.g. '/hotel/de/burgas.html' when expecting 'bg').

    Returns (matched_card_or_None, best_score, top_candidate_or_None).
    """
    valid_cards = [c for c in card_items if c.get("href")]
    if not valid_cards:
        return None, 0.0, None

    exp_cc = expected_country_code.strip().lower()[:2] if expected_country_code else None
    eligible_cards = []
    for c in valid_cards:
        if exp_cc:
            card_cc = _extract_booking_url_cc(c.get("href") or "")
            if card_cc and card_cc != exp_cc:
                continue
        eligible_cards.append(c)

    if not eligible_cards:
        return None, 0.0, None

    scored = []
    for c_idx, c in enumerate(eligible_cards):
        sc = score_property_name_match(
            query=query,
            title_text=c.get("title_text") or "",
            url_text=c.get("href") or "",
            address_text=c.get("address_text") or "",
        )
        scored.append((sc, -c_idx, c))

    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    best_sc, _, top_card = scored[0]
    if best_sc >= threshold:
        return top_card, best_sc, top_card
    return None, best_sc, top_card


def normalize_star_categories(raw: Any) -> List[str]:
    """Normalize Booking.com star-category filter into canonical ordered codes ('1'..'5', '0').

    Returns an empty list when unfiltered ('all', None, empty).
    Code '0' corresponds to Booking.com's unrated property filter (nflt=class=0).
    """
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        tokens = [t.strip() for t in re.split(r"[,;\s]+", raw) if t.strip()]
    elif isinstance(raw, (list, tuple, set)):
        tokens = [str(t).strip() for t in raw if str(t).strip()]
    else:
        tokens = [str(raw).strip()]

    found = set()
    for tok in tokens:
        low = tok.lower().replace("★", "").replace("*", "").strip()
        if low in ("all", "всички", "any"):
            return []
        if low in ("unrated", "none", "без звезди"):
            found.add("0")
        elif low in VALID_STAR_CATEGORIES:
            found.add(low)
    return [c for c in VALID_STAR_CATEGORIES if c in found]


def matches_star_category_filter(star_value: Any, allowed_stars: Any) -> bool:
    """Return True if an extracted Star_Category satisfies the active star filter."""
    allowed = normalize_star_categories(allowed_stars)
    if not allowed:
        return True
    if star_value is None or str(star_value).strip() == "":
        return "0" in allowed
    try:
        num = int(float(str(star_value).strip()))
    except (ValueError, TypeError):
        return False
    if 0 <= num <= 5:
        return str(num) in allowed
    return False


SORT_ORDER_MAP = {
    "default": "",
    "price_asc": "price",
    "rating_desc": "review_score_and_price",
    "stars_desc": "class",
    "distance_asc": "distance_from_search",
}

_CARD_DISTANCE_RE = re.compile(
    r"(\d+(?:[.,]\d+)?\s*(?:km|m|км|м))\s+(?:from\s+(?:downtown|city\s+cent(?:re|er)|cent(?:re|er))|от\s+центъра)",
    re.IGNORECASE,
)


def parse_numeric_price(raw_text: Optional[str]) -> Optional[float]:
    if not raw_text:
        return None
    cleaned = raw_text.replace("\u00a0", " ").replace(" ", "")
    match = re.search(r"\d+(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+", cleaned)
    if not match:
        return None
    num_str = match.group(0)

    if "," in num_str and "." in num_str:
        if num_str.rfind(",") > num_str.rfind("."):
            num_str = num_str.replace(".", "").replace(",", ".")
        else:
            num_str = num_str.replace(",", "")
    elif "," in num_str:
        parts = num_str.split(",")
        if len(parts[-1]) == 3 and len(parts[0]) <= 3:
            num_str = num_str.replace(",", "")
        else:
            num_str = num_str.replace(",", ".")
    elif "." in num_str:
        parts = num_str.split(".")
        if len(parts[-1]) == 3 and len(parts) > 1:
            num_str = num_str.replace(".", "")

    try:
        val = float(num_str)
        return round(val, 2) if val > 0 else None
    except ValueError:
        return None


def parse_float_score(raw_text: Optional[str]) -> Optional[float]:
    if raw_text is None:
        return None
    if isinstance(raw_text, (int, float)):
        val = float(raw_text)
        return round(val, 2) if 0.0 <= val <= 10.0 else None
    match = re.search(r"\b(10(?:[.,]0)?|[0-9](?:[.,][0-9]{1,2})?)\b", str(raw_text))
    if not match:
        return None
    try:
        val = float(match.group(1).replace(",", "."))
        return round(val, 2) if 0.0 <= val <= 10.0 else None
    except ValueError:
        return None


def parse_int_count(raw_text: Optional[str]) -> Optional[int]:
    if raw_text is None:
        return None
    if isinstance(raw_text, int):
        return raw_text
    cleaned = str(raw_text).replace("\u00a0", "").replace(" ", "")
    match = re.search(r"(\d[\d.,]*)", cleaned)
    if not match:
        return None
    digits = re.sub(r"[^\d]", "", match.group(1))
    return int(digits) if digits else None


def parse_distance_km(raw_text: Optional[str]) -> Optional[float]:
    if not raw_text:
        return None
    text = str(raw_text).lower().replace("\u00a0", " ").replace(",", ".")
    # Prioritize explicit "from center / from downtown / от центъра" match if full block text was passed
    m_ctx = _CARD_DISTANCE_RE.search(text)
    target = m_ctx.group(1) if m_ctx else text
    m_km = re.search(r"(\d+(?:\.\d+)?)\s*(?:km|км)", target)
    if m_km:
        return round(float(m_km.group(1)), 3)
    m_m = re.search(r"(\d+(?:\.\d+)?)\s*(?:m|м)\b", target)
    if m_m:
        return round(float(m_m.group(1)) / 1000.0, 3)
    return None


def deduplicate_address(parts: List[Optional[str]]) -> Optional[str]:
    """Deduplicate repeated street/city tokens common in Booking.com JSON-LD addresses."""
    raw_segments: List[str] = []
    for p in parts:
        if not p:
            continue
        for seg in str(p).split(","):
            s = seg.strip()
            if s:
                raw_segments.append(s)

    seen_norm = set()
    clean_segments: List[str] = []
    for seg in raw_segments:
        norm = re.sub(r"\s+", " ", seg.lower()).strip(" .")
        if not norm or norm in seen_norm:
            continue
        if any(norm in prev for prev in seen_norm):
            continue
        seen_norm.add(norm)
        clean_segments.append(seg)

    return ", ".join(clean_segments) if clean_segments else None


def _select_first_in_node(node: Any, selector_list: List[str]):
    for sel in selector_list:
        el = node.select_one(sel)
        if el:
            return el
    return None


def _extract_guest_country_gdpr_safe(card: Any, country_selectors: List[str]) -> Optional[str]:
    """Extract ONLY the guest's country of origin — strictly skipping the guest's personal name (GDPR Art. 5(1)(c))."""
    for sel in country_selectors:
        el = card.select_one(sel)
        if not el:
            continue
        if sel.strip() == '[data-testid="review-avatar"]':
            lines = [ln.strip() for ln in el.get_text("\n", strip=True).splitlines() if ln.strip()]
            meaningful = [ln for ln in lines if len(ln) > 1]
            if len(meaningful) >= 2:
                return meaningful[-1]
            return None
        txt = el.get_text(" ", strip=True)
        if txt and len(txt) > 1:
            return txt
    return None


class _LxmlNodeAdapter:
    """Lightweight fallback adapter so offline tests work even without bs4 installed."""
    def __init__(self, el):
        self._el = el

    def select(self, css_sel: str):
        import re as _re
        sel = css_sel.strip()
        parts = [p for p in sel.split() if p]
        xpath_parts = []
        for p in parts:
            m_attr = _re.match(r'^([a-zA-Z0-9*]*)?\[([a-zA-Z0-9_-]+)=["\']([^"\']+)["\']\]$', p)
            if m_attr:
                tag = m_attr.group(1) or "*"
                xpath_parts.append(f".//{tag}[@{m_attr.group(2)}='{m_attr.group(3)}']")
            elif "." in p:
                tag, cls = p.split(".", 1)
                tag = tag or "*"
                xpath_parts.append(f".//{tag}[contains(concat(' ', normalize-space(@class), ' '), ' {cls} ')]")
            else:
                xpath_parts.append(f".//{p}")
        nodes = [self._el]
        for xp in xpath_parts:
            nxt = []
            for n in nodes:
                nxt.extend(n.xpath(xp))
            nodes = nxt
        return [_LxmlNodeAdapter(n) for n in nodes]

    def select_one(self, css_sel: str):
        res = self.select(css_sel)
        return res[0] if res else None

    def get_text(self, sep: str = "", strip: bool = False) -> str:
        parts = [t.strip() if strip else t for t in self._el.itertext()]
        parts = [p for p in parts if p]
        return sep.join(parts)


def parse_booking_reviews_from_html(
    html_content: str,
    review_selectors: Dict[str, Any],
    property_meta: Dict[str, Any],
    text_only: bool = False,
) -> List[Dict[str, Any]]:
    """Pure parser for Booking.com review cards (testable offline and used live by ReviewExtreme)."""
    try:
        from bs4 import BeautifulSoup
        root = BeautifulSoup(html_content, "html.parser")
    except ImportError:
        from lxml import html as lxml_html
        root = _LxmlNodeAdapter(lxml_html.fromstring(html_content))

    cards = []
    for sel in review_selectors.get("review_card", ['[data-testid="review-card"]']):
        cards = root.select(sel)
        if cards:
            break

    now_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
    parsed: List[Dict[str, Any]] = []

    for card in cards:
        el_date = _select_first_in_node(card, review_selectors.get("review_date", []))
        el_stay = _select_first_in_node(card, review_selectors.get("stay_date", []))
        el_score = _select_first_in_node(card, review_selectors.get("guest_score", []))
        el_trav = _select_first_in_node(card, review_selectors.get("traveler_type", []))
        el_room = _select_first_in_node(card, review_selectors.get("room_type", []))
        el_nights = _select_first_in_node(card, review_selectors.get("nights_stayed", []))
        el_title = _select_first_in_node(card, review_selectors.get("title", []))
        el_pos = _select_first_in_node(card, review_selectors.get("positive_text", []))
        el_neg = _select_first_in_node(card, review_selectors.get("negative_text", []))
        el_gen = _select_first_in_node(card, review_selectors.get("general_text", []))
        el_reply = _select_first_in_node(card, review_selectors.get("hotel_reply", []))

        guest_country = _extract_guest_country_gdpr_safe(
            card, review_selectors.get("guest_country", [])
        )

        raw_rec = {
            "Platform": property_meta.get("Platform", "Booking.com"),
            "Destination_Query": property_meta.get("Destination_Query", ""),
            "Destination_Category": property_meta.get("Destination_Category", ""),
            "Property_Name": property_meta.get("Property_Name"),
            "Property_URL": property_meta.get("Property_URL", ""),
            "Review_Date": el_date.get_text(" ", strip=True) if el_date else None,
            "Stay_Date": el_stay.get_text(" ", strip=True) if el_stay else None,
            "Guest_Score": parse_float_score(el_score.get_text(" ", strip=True)) if el_score else None,
            "Traveler_Type": el_trav.get_text(" ", strip=True) if el_trav else None,
            "Room_Type": el_room.get_text(" ", strip=True) if el_room else None,
            "Nights_Stayed": el_nights.get_text(" ", strip=True) if el_nights else None,
            "Guest_Country": guest_country,
            "Review_Title": el_title.get_text(" ", strip=True) if el_title else None,
            "Review_Positive": el_pos.get_text(" ", strip=True) if el_pos else None,
            "Review_Negative": el_neg.get_text(" ", strip=True) if el_neg else None,
            "Review_General": el_gen.get_text(" ", strip=True) if el_gen else None,
            "Hotel_Reply": el_reply.get_text(" ", strip=True) if el_reply else None,
            "Scrape_Timestamp_UTC": now_utc,
        }

        sanitized = sanitize_review_record(raw_rec)
        if text_only and sanitized["Has_Text"] == 0:
            continue
        parsed.append(sanitized)

    return parsed


class BookingConnector(BaseConnector):
    platform_id = "booking"
    platform_name = "Booking.com"
    rating_scale_max = 10.0

    def __init__(self, selectors_path: Optional[Path] = None):
        if selectors_path:
            self.selectors_path = Path(selectors_path)
        else:
            exe_side = Path(sys.executable).parent / "connectors" / "booking" / "selectors.json"
            bundled = (
                Path(sys._MEIPASS) / "connectors" / "booking" / "selectors.json"
                if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
                else Path(__file__).parent / "selectors.json"
            )
            self.selectors_path = exe_side if (getattr(sys, "frozen", False) and exe_side.exists()) else bundled
        with open(self.selectors_path, "r", encoding="utf-8") as f:
            self.selectors = json.load(f)

    def get_capabilities(self) -> Dict[str, Any]:
        return {
            "platform_id": self.platform_id,
            "platform_name": self.platform_name,
            "rating_scale_max": self.rating_scale_max,
            "property_types": list(PROPERTY_TYPE_CODES.keys()),
            "star_categories": list(VALID_STAR_CATEGORIES),
            "sort_orders": list(SORT_ORDER_MAP.keys()),
            "supports_dates": True,
            "supports_no_dates": True,
            "supports_currency": True,
            "supports_geo_scope": True,
            "supports_reviews": True,
            "default_currency": "EUR",
        }

    def get_selectors(self) -> Dict[str, Any]:
        return self.selectors

    def extract_country_code(self, url: str) -> Optional[str]:
        match = re.search(r"/hotel/([a-z]{2})/", url.lower())
        return match.group(1) if match else None

    def _build_search_url(self, destination: str, filters: Dict[str, Any], offset: int) -> str:
        params: List[tuple] = [
            ("ss", destination),
            ("selected_currency", filters.get("currency", "EUR")),
            ("offset", str(offset)),
        ]

        is_prop_search = bool(filters.get("property_name_search", False))
        if not is_prop_search:
            nflt_parts: List[str] = []
            selected_types = filters.get("property_types", ["hotels"])
            ht_ids: List[str] = []
            if "all" not in selected_types:
                for t in selected_types:
                    ht_ids.extend(PROPERTY_TYPE_CODES.get(t, []))
            for cid in dict.fromkeys(ht_ids):
                nflt_parts.append(f"ht_id={cid}")
            for sc in normalize_star_categories(filters.get("star_categories")):
                nflt_parts.append(f"class={sc}")
            if nflt_parts:
                params.append(("nflt", ";".join(nflt_parts)))

        if not filters.get("no_dates") and filters.get("checkin") and filters.get("checkout"):
            params.append(("checkin", filters["checkin"]))
            params.append(("checkout", filters["checkout"]))
            params.append(("group_adults", str(filters.get("adults", 2))))
            params.append(("no_rooms", "1"))

        if not is_prop_search:
            sort_key = SORT_ORDER_MAP.get(filters.get("sort_order", "stars_desc"), "")
            if sort_key:
                params.append(("order", sort_key))

        lang = filters.get("site_lang", "en-us")
        if lang:
            params.append(("lang", lang))

        return f"https://www.booking.com/searchresults.html?{urlencode(params, quote_via=quote)}"

    def _build_profile_url(self, base_url: str, filters: Dict[str, Any]) -> str:
        clean_base = base_url.split("?")[0]
        params: Dict[str, str] = {
            "selected_currency": filters.get("currency", "EUR"),
        }
        if not filters.get("no_dates") and filters.get("checkin") and filters.get("checkout"):
            params["checkin"] = filters["checkin"]
            params["checkout"] = filters["checkout"]
            params["group_adults"] = str(filters.get("adults", 2))
            params["no_rooms"] = "1"
        if filters.get("site_lang"):
            params["lang"] = filters["site_lang"]
        return f"{clean_base}?{urlencode(params)}"

    def _select_first(self, soup: Any, selector_list: List[str]):
        for sel in selector_list:
            el = soup.select_one(sel)
            if el:
                return el
        return None

    async def _dismiss_search_overlays(self, page: Any, overlay_sels: List[str]) -> None:
        """Non-blocking dismissal of Booking.com sign-in dialogs and OneTrust cookie banners."""
        if not overlay_sels:
            return
        try:
            await page.evaluate(
                """(sels) => {
                    for (const s of sels) {
                        const btns = document.querySelectorAll(s);
                        for (const b of btns) {
                            if (b && b.offsetParent !== null) {
                                try { b.click(); } catch (e) {}
                            }
                        }
                    }
                }""",
                overlay_sels,
            )
        except Exception:
            pass

    async def _extract_search_cards(
        self,
        page: Any,
        card_union: str,
        link_sels: List[str],
        dist_sels: List[str],
        addr_sels: List[str],
    ) -> List[Dict[str, Any]]:
        """Extract all currently rendered search result property cards from the DOM."""
        card_items = await page.locator(card_union).evaluate_all(
            r"""(cards, sels) => {
                const firstMatch = (root, list) => {
                    for (const s of list) {
                        const el = root.querySelector(s);
                        if (el) return el;
                    }
                    return null;
                };
                return cards.map(card => {
                    const a = firstMatch(card, sels.links);
                    const d = firstMatch(card, sels.dists);
                    const addr = firstMatch(card, sels.addrs);
                    let distText = d ? (d.innerText || d.textContent || '').trim() : null;
                    if (!distText) {
                        const fullText = (card.innerText || '');
                        const m = fullText.match(/(\d+(?:[.,]\d+)?\s*(?:km|m|км|м))\s+(?:from\s+(?:downtown|city\s+cent(?:re|er)|cent(?:re|er))|от\s+центъра)/i);
                        if (m) distText = m[0];
                    }
                    const titleEl = card.querySelector('[data-testid="title"]');
                    let titleText = titleEl ? (titleEl.innerText || titleEl.textContent || '').trim() : (a ? (a.innerText || a.textContent || '').trim() : '');
                    let addrText = addr ? (addr.innerText || addr.textContent || '').trim() : null;
                    return {
                        href: a ? a.href : null,
                        title_text: titleText,
                        distance_text: distText,
                        address_text: addrText
                    };
                });
            }""",
            {"links": link_sels, "dists": dist_sels, "addrs": addr_sels},
        )
        if not card_items:
            hrefs = await page.locator(", ".join(link_sels)).evaluate_all(
                "elements => elements.map(el => el.href)"
            )
            card_items = [{"href": h, "distance_text": None, "address_text": None} for h in hrefs]
        return card_items

    async def _read_results_header_count(self, page: Any, header_sels: List[str]) -> Optional[int]:
        """Best-effort parser for Booking.com search header count (e.g. '143 properties found')."""
        try:
            txt = await page.evaluate(
                """(sels) => {
                    for (const s of sels) {
                        const el = document.querySelector(s);
                        if (el) {
                            const t = (el.innerText || el.textContent || '').trim();
                            if (t && /\\d/.test(t)) return t;
                        }
                    }
                    return '';
                }""",
                header_sels,
            )
            if not txt:
                return None
            m = re.search(r"(\d[\d\s,.]*)\s*(?:propert|places|места|обект|резултат)", txt, re.IGNORECASE)
            if not m:
                m = re.search(r"намерени\s+са\s+(\d[\d\s,.]*)", txt, re.IGNORECASE)
            if m:
                digits = re.sub(r"[^\d]", "", m.group(1))
                if digits:
                    return int(digits)
        except Exception:
            pass
        return None

    async def _trigger_in_page_load_more(
        self,
        page: Any,
        load_more_sels: List[str],
        next_page_sels: List[str],
    ) -> str:
        """Click visible 'Load more results' (EN/BG) or search pagination 'Next page' button via JS.
        Returns 'load_more', 'next_page', or 'none'.
        """
        try:
            action = await page.evaluate(
                """({loadMoreSels, nextPageSels}) => {
                    const isVisibleEnabled = (el) => {
                        if (!el) return false;
                        if (el.disabled || el.getAttribute('aria-disabled') === 'true') return false;
                        const rect = el.getBoundingClientRect();
                        if (rect.width < 10 || rect.height < 10) return false;
                        const style = window.getComputedStyle(el);
                        return style.display !== 'none' && style.visibility !== 'hidden';
                    };
                    const loadMoreRe = /^(load more results|show more results|load more|зареди още резултати|зареждане на още резултати|покажи още резултати|още резултати)$/i;

                    // 1. Explicit data-testid selectors for Load More button
                    for (const s of loadMoreSels) {
                        if (s.includes('property-card-list')) continue;
                        const el = document.querySelector(s);
                        if (isVisibleEnabled(el)) {
                            el.scrollIntoView({ behavior: 'instant', block: 'center' });
                            el.click();
                            return 'load_more';
                        }
                    }

                    // 2. Bilingual text match on any visible button (e.g. "Load more results" / "Зареди още резултати")
                    const allBtns = document.querySelectorAll('button, [role="button"]');
                    for (const b of allBtns) {
                        if (!isVisibleEnabled(b)) continue;
                        const t = (b.innerText || b.textContent || b.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim();
                        if (loadMoreRe.test(t) || /load more results|зареди още резултати|зареждане на още резултати|покажи още резултати/i.test(t)) {
                            b.scrollIntoView({ behavior: 'instant', block: 'center' });
                            b.click();
                            return 'load_more';
                        }
                    }

                    // 3. Fallback: Search results numbered pagination Next Page button
                    for (const s of nextPageSels) {
                        const el = document.querySelector(s);
                        if (isVisibleEnabled(el)) {
                            el.scrollIntoView({ behavior: 'instant', block: 'center' });
                            el.click();
                            return 'next_page';
                        }
                    }
                    return 'none';
                }""",
                {"loadMoreSels": load_more_sels, "nextPageSels": next_page_sels},
            )
            return str(action or "none")
        except Exception:
            return "none"

    async def discover_urls(
        self,
        destination: str,
        category: str,
        filters: Dict[str, Any],
        page: Any,
        log_fn: Optional[Callable[[str], None]] = None,
        stop_check: Optional[Callable[[], bool]] = None,
    ) -> List[Dict[str, Any]]:
        """Stage 1 hybrid discovery (v1.5.1):
        - Extracts multi-selector Distance_Center_km & Address with 4-tier geo-filtering.
        - Automatically handles Booking.com's modern infinite-scroll / 'Load more results'
          pagination (always active in NO_DATES mode and as automatic fallback whenever
          URL &offset=25 returns duplicate Page 1 listings).
        """
        max_pages = max(1, int(filters.get("max_pages", 4)))
        max_raw_cards = max_pages * 25
        no_dates = bool(filters.get("no_dates", False))

        disc_sel = self.selectors["discovery"]
        card_sels = disc_sel.get("property_card", ['[data-testid="property-card"]'])
        card_union = ", ".join(card_sels)
        link_sels = disc_sel.get("title_link", ['a[data-testid="title-link"]'])
        dist_sels = disc_sel.get("distance", ['[data-testid="distance"]'])
        addr_sels = disc_sel.get("address", ['[data-testid="address"]'])
        header_sels = disc_sel.get("results_header", ['h1[aria-live="assertive"]', "h1"])
        load_more_sels = disc_sel.get("load_more_btn", ['button[data-testid="load-more-results-button"]'])
        next_page_sels = disc_sel.get("search_next_page_btn", ['button[aria-label="Next page"]'])
        overlay_sels = disc_sel.get(
            "overlay_dismiss",
            ['button[aria-label="Dismiss sign-in info."]', "#onetrust-reject-all-handler"],
        )

        geo_mode = filters.get("geo_scope_mode", "strict")
        geo_enforce = bool(filters.get("geo_enforce", True))
        logical_dest = filters.get("_logical_destination") or destination
        allowed_locations = filters.get("geo_allowed_locations") or []
        expected_cc = filters.get("geo_expected_country_code")
        geo_stats = filters.get("_geo_stats")

        geo_rules = build_geo_rules(
            destination_query=logical_dest,
            geo_scope_mode=geo_mode,
            expected_country_code=expected_cc,
            allowed_locations=allowed_locations,
        )

        discovered: List[Dict[str, Any]] = []
        seen_in_city = set()
        seen_any_url = set()
        consecutive_zero_in_scope = 0

        def ingest_cards(card_items: List[Dict[str, Any]]) -> Dict[str, int]:
            new_in_scope = 0
            new_raw_urls = 0
            skipped_geo = 0
            dist_found = 0

            for ci in card_items:
                href = ci.get("href")
                if not href:
                    continue
                clean_url = href.split("?")[0]
                if clean_url in seen_any_url:
                    continue
                seen_any_url.add(clean_url)
                new_raw_urls += 1

                url_cc = self.extract_country_code(clean_url)
                addr_txt = ci.get("address_text")
                dist_km = parse_distance_km(ci.get("distance_text"))
                if dist_km is not None:
                    dist_found += 1

                stage1_flag = evaluate_stage1_card(url_cc, addr_txt, geo_rules)
                if geo_enforce and stage1_flag != "OK":
                    skipped_geo += 1
                    if isinstance(geo_stats, dict):
                        geo_stats["excluded_stage1"] = geo_stats.get("excluded_stage1", 0) + 1
                    continue

                if clean_url not in seen_in_city:
                    seen_in_city.add(clean_url)
                    discovered.append({
                        "Destination_Query": logical_dest,
                        "Search_Subquery": destination,
                        "Destination_Category": category,
                        "Property_URL": clean_url,
                        "Country_Code_URL": url_cc,
                        "Card_Distance_km": dist_km,
                        "Card_Address_Text": addr_txt,
                    })
                    new_in_scope += 1

            return {
                "new_in_scope": new_in_scope,
                "new_raw_urls": new_raw_urls,
                "skipped_geo": skipped_geo,
                "dist_found": dist_found,
            }

        async def run_in_page_expansion(start_zero_in_scope: int = 0) -> None:
            """Scroll & click 'Load more results' / 'Next page' on the active search results page."""
            nonlocal consecutive_zero_in_scope
            consecutive_zero_in_scope = start_zero_in_scope
            stale_rounds = 0
            max_rounds = max(max_pages * 3, 24)
            step_num = 0

            while len(seen_any_url) < max_raw_cards and step_num < max_rounds:
                if stop_check and stop_check():
                    break
                step_num += 1
                prev_raw_total = len(seen_any_url)

                await self._dismiss_search_overlays(page, overlay_sels)

                # Scroll down to trigger lazy-load / reveal 'Load more results' button
                try:
                    await page.evaluate(
                        """(nudgeUp) => {
                            if (nudgeUp) {
                                window.scrollBy(0, -450);
                            }
                            window.scrollTo(0, document.body.scrollHeight);
                        }""",
                        stale_rounds > 0,
                    )
                except Exception:
                    pass
                try:
                    await page.mouse.wheel(0, 900)
                except Exception:
                    pass

                # Brief wait to see if infinite-scroll auto-loaded new cards
                mode_used = "scroll"
                loaded_cards: List[Dict[str, Any]] = []
                got_new_raw = False

                for _ in range(4):
                    if stop_check and stop_check():
                        break
                    await page.wait_for_timeout(300)
                    loaded_cards = await self._extract_search_cards(page, card_union, link_sels, dist_sels, addr_sels)
                    if any((c.get("href") or "").split("?")[0] not in seen_any_url for c in loaded_cards if c.get("href")):
                        got_new_raw = True
                        break

                # If scroll alone did not append new cards, click 'Load more results' or 'Next page'
                if not got_new_raw and not (stop_check and stop_check()):
                    click_action = await self._trigger_in_page_load_more(page, load_more_sels, next_page_sels)
                    if click_action != "none":
                        mode_used = click_action
                        for _ in range(15):
                            if stop_check and stop_check():
                                break
                            await page.wait_for_timeout(300)
                            loaded_cards = await self._extract_search_cards(
                                page, card_union, link_sels, dist_sels, addr_sels
                            )
                            if any(
                                (c.get("href") or "").split("?")[0] not in seen_any_url
                                for c in loaded_cards
                                if c.get("href")
                            ):
                                got_new_raw = True
                                break

                stats = ingest_cards(loaded_cards)
                new_raw = stats["new_raw_urls"]
                new_in = stats["new_in_scope"]

                if new_raw > 0:
                    stale_rounds = 0
                    if log_fn:
                        log_fn(
                            f"[{destination}] In-page {mode_used} #{step_num}: +{new_in} in-scope URLs "
                            f"(+{new_raw} raw, total in-scope={len(discovered)}, raw={len(seen_any_url)}/{max_raw_cards}, "
                            f"excluded={stats['skipped_geo']})."
                        )
                    if new_in == 0:
                        consecutive_zero_in_scope += 1
                        if consecutive_zero_in_scope >= 2:
                            if log_fn:
                                log_fn(
                                    f"[{destination}] 2 consecutive expansion batches with 0 in-scope listings. "
                                    f"Stopping pagination."
                                )
                            break
                    else:
                        consecutive_zero_in_scope = 0
                    await page.wait_for_timeout(random.randint(700, 1250))
                else:
                    stale_rounds += 1
                    if stale_rounds >= 2:
                        if log_fn:
                            log_fn(
                                f"[{destination}] End of in-page search results reached "
                                f"(in-scope={len(discovered)}, total raw={len(seen_any_url)})."
                            )
                        break
                    await page.wait_for_timeout(900)

        is_prop_search = bool(filters.get("property_name_search", False))
        if is_prop_search:
            target_cc = infer_property_search_country_code(destination, expected_cc)
            base_attempts = build_property_search_attempts(
                destination,
                filters.get("site_lang", "en-us"),
                expected_country_code=target_cc,
            )
            # Build (query, lang, stage1_no_dates) schedule:
            # If user requested specific dates and all dated attempts miss the exact hotel
            # (e.g. sold-out / closed on those dates), fall back to date-free Stage 1 URL
            # discovery so Stage 2 can still open the exact property profile with the user's dates.
            scheduled_attempts: List[tuple] = [
                (q_val, l_val, no_dates) for q_val, l_val in base_attempts
            ]
            if not no_dates and base_attempts:
                fallback_pairs: List[tuple] = []
                if _CYRILLIC_RE.search(destination):
                    for q_val, l_val in base_attempts:
                        if l_val.lower().startswith("bg"):
                            fallback_pairs.append((q_val, l_val))
                            break
                    for q_val, l_val in base_attempts:
                        if not _CYRILLIC_RE.search(q_val):
                            fallback_pairs.append((q_val, l_val))
                            break
                if not fallback_pairs:
                    fallback_pairs.append(base_attempts[0])
                for q_val, l_val in fallback_pairs:
                    scheduled_attempts.append((q_val, l_val, True))

            best_rejected_sc = -1.0
            best_rejected_card: Optional[Dict[str, Any]] = None
            foreign_rejected_count = 0

            for att_idx, (attempt_query, attempt_lang, attempt_no_dates) in enumerate(scheduled_attempts, start=1):
                if stop_check and stop_check():
                    break
                attempt_filters = dict(filters)
                attempt_filters["site_lang"] = attempt_lang
                attempt_filters["no_dates"] = attempt_no_dates
                search_url = self._build_search_url(attempt_query, attempt_filters, 0)
                if log_fn:
                    cc_tag = f", country={target_cc}" if target_cc else ""
                    date_tag = ", date-free fallback" if (attempt_no_dates and not no_dates) else ""
                    suffix = (
                        f" [retry {att_idx}/{len(scheduled_attempts)}: '{attempt_query}', lang={attempt_lang}{cc_tag}{date_tag}]"
                        if att_idx > 1
                        else (f" [country={target_cc}]" if target_cc else "")
                    )
                    log_fn(f"[{destination}] Property Name Search discovery{suffix}...")

                try:
                    await page.goto(search_url, timeout=60000, wait_until="domcontentloaded")
                    try:
                        await page.wait_for_selector(card_union, timeout=12000)
                    except Exception:
                        pass
                    await page.wait_for_timeout(2200)
                    await self._dismiss_search_overlays(page, overlay_sels)

                    card_items = await self._extract_search_cards(page, card_union, link_sels, dist_sels, addr_sels)

                    if not card_items:
                        current_url = (page.url or "").split("?")[0].split("#")[0]
                        if re.search(r"/hotel/[a-z]{2}/", current_url.lower()):
                            redir_cc = self.extract_country_code(current_url)
                            if target_cc and redir_cc and redir_cc != target_cc:
                                foreign_rejected_count += 1
                                if log_fn:
                                    log_fn(
                                        f"[{destination}] Direct redirect rejected (country '{redir_cc}' != "
                                        f"expected '{target_cc}'): {current_url}"
                                    )
                                continue
                            if current_url not in seen_in_city:
                                seen_in_city.add(current_url)
                                discovered.append({
                                    "Destination_Query": logical_dest,
                                    "Search_Subquery": attempt_query,
                                    "Destination_Category": category,
                                    "Property_URL": current_url,
                                    "Country_Code_URL": redir_cc,
                                    "Card_Distance_km": None,
                                    "Card_Address_Text": None,
                                    "Direct_Redirect": True,
                                    "Property_Name_Search": True,
                                })
                                if log_fn:
                                    log_fn(f"[{destination}] Direct redirect to property page detected: {current_url}")
                            return discovered
                        continue

                    if target_cc:
                        foreign_rejected_count += sum(
                            1 for c in card_items
                            if c.get("href")
                            and (self.extract_country_code(c["href"]) not in (None, target_cc))
                        )

                    matched_card, best_sc, top_card = select_best_property_card(
                        query=destination,
                        card_items=card_items,
                        threshold=PROPERTY_NAME_MATCH_THRESHOLD,
                        expected_country_code=target_cc,
                    )
                    if matched_card is not None:
                        clean_url = matched_card["href"].split("?")[0]
                        discovered.append({
                            "Destination_Query": logical_dest,
                            "Search_Subquery": attempt_query,
                            "Destination_Category": category,
                            "Property_URL": clean_url,
                            "Country_Code_URL": self.extract_country_code(clean_url),
                            "Card_Distance_km": parse_distance_km(matched_card.get("distance_text")),
                            "Card_Address_Text": matched_card.get("address_text"),
                            "Property_Name_Search": True,
                            "Name_Match_Score": best_sc,
                        })
                        if log_fn:
                            log_fn(
                                f"[{destination}] Property Name Search matched: "
                                f"'{matched_card.get('title_text') or clean_url}' "
                                f"(score={best_sc:.2f}) -> {clean_url}"
                            )
                        return discovered

                    if top_card is not None and best_sc > best_rejected_sc:
                        best_rejected_sc = best_sc
                        best_rejected_card = top_card

                    if log_fn and att_idx < len(scheduled_attempts):
                        nxt_q, nxt_lang, nxt_nd = scheduled_attempts[att_idx]
                        nxt_nd_tag = ", date-free" if (nxt_nd and not no_dates) else ""
                        top_lbl = (top_card.get("title_text") or top_card.get("href")) if top_card else "none (or foreign country)"
                        log_fn(
                            f"[{destination}] No card matched threshold {PROPERTY_NAME_MATCH_THRESHOLD:.2f} "
                            f"(top: '{top_lbl}', score={best_sc:.2f}). Retrying with '{nxt_q}' (lang={nxt_lang}{nxt_nd_tag})..."
                        )
                except Exception as exc:
                    if log_fn:
                        log_fn(f"[{destination}] Network/timeout issue on Property Name Search attempt {att_idx}: {exc}")

            # Variant A: Reject mismatched cards instead of blindly accepting valid_cards[0]
            if isinstance(geo_stats, dict):
                geo_stats["excluded_name_mismatch"] = geo_stats.get("excluded_name_mismatch", 0) + 1
            if log_fn:
                foreign_note = (
                    f"; rejected {foreign_rejected_count} foreign-country candidate(s) for expected country='{target_cc}'"
                    if foreign_rejected_count and target_cc
                    else ""
                )
                if best_rejected_card is not None:
                    top_lbl = best_rejected_card.get("title_text") or best_rejected_card.get("href")
                    log_fn(
                        f"[{destination}] [NAME_MISMATCH — SKIPPED] No Booking.com card matched query "
                        f"(best candidate: '{top_lbl}', score={best_rejected_sc:.2f} < "
                        f"{PROPERTY_NAME_MATCH_THRESHOLD:.2f}{foreign_note})."
                    )
                else:
                    log_fn(
                        f"[{destination}] [NAME_MISMATCH — SKIPPED] No eligible Booking.com listings returned "
                        f"for query{foreign_note}."
                    )
            return discovered

        # --- MAIN DISCOVERY FLOW ---
        for page_idx in range(max_pages):
            if stop_check and stop_check():
                break

            offset = page_idx * 25
            search_url = self._build_search_url(destination, filters, offset)
            if log_fn:
                log_fn(f"[{destination}] Discovery page {page_idx + 1}/{max_pages} (offset={offset}, scope={geo_mode})...")

            try:
                await page.goto(search_url, timeout=60000, wait_until="domcontentloaded")
                try:
                    await page.wait_for_selector(card_union, timeout=12000)
                except Exception:
                    pass
                await page.wait_for_timeout(2200)
                await self._dismiss_search_overlays(page, overlay_sels)

                card_items = await self._extract_search_cards(page, card_union, link_sels, dist_sels, addr_sels)

                if not card_items:
                    current_url = (page.url or "").split("?")[0].split("#")[0]
                    if re.search(r"/hotel/[a-z]{2}/", current_url.lower()):
                        if current_url not in seen_in_city:
                            seen_in_city.add(current_url)
                            discovered.append({
                                "Destination_Query": logical_dest,
                                "Search_Subquery": destination,
                                "Destination_Category": category,
                                "Property_URL": current_url,
                                "Country_Code_URL": self.extract_country_code(current_url),
                                "Card_Distance_km": None,
                                "Card_Address_Text": None,
                                "Direct_Redirect": True,
                            })
                            if log_fn:
                                log_fn(f"[{destination}] Direct redirect to property page detected: {current_url}")
                        break
                    if log_fn:
                        log_fn(f"[{destination}] No more listings found at page {page_idx + 1}.")
                    break

                if page_idx == 0:
                    reported_n = await self._read_results_header_count(page, header_sels)
                    if reported_n and log_fn:
                        log_fn(f"[{destination}] Booking.com header reports ~{reported_n} total listings.")

                stats = ingest_cards(card_items)
                new_in_scope = stats["new_in_scope"]
                new_raw_urls = stats["new_raw_urls"]

                if log_fn:
                    log_fn(
                        f"[{destination}] Page {page_idx + 1}: +{new_in_scope} in-scope URLs "
                        f"(excluded {stats['skipped_geo']} out-of-scope cards, "
                        f"distance parsed on {stats['dist_found']}/{len(card_items)})."
                    )

                if new_in_scope == 0:
                    consecutive_zero_in_scope += 1
                else:
                    consecutive_zero_in_scope = 0

                # In NO_DATES mode, Booking.com ignores URL &offset=25+ and loads remaining cards
                # via in-page scroll / 'Load more results'. Expand directly on Page 1!
                if page_idx == 0 and no_dates and max_pages > 1:
                    if log_fn:
                        log_fn(
                            f"[{destination}] Date-free mode active: using in-page Scroll / 'Load more results' "
                            f"up to {max_raw_cards} listings ({max_pages} pages)..."
                        )
                    await run_in_page_expansion(start_zero_in_scope=consecutive_zero_in_scope)
                    break

                # If URL &offset=25 returned Page 1 duplicates in dated mode, automatically fall back
                # to in-page Scroll / 'Load more results' on the loaded Page 1 DOM!
                if new_raw_urls == 0:
                    if page_idx == 1 and max_pages > 1 and len(seen_any_url) > 0:
                        if log_fn:
                            log_fn(
                                f"[{destination}] Booking.com ignored offset={offset} (duplicate Page 1). "
                                f"Switching to in-page Scroll / 'Load more results'..."
                            )
                        await run_in_page_expansion(start_zero_in_scope=0)
                    elif log_fn:
                        log_fn(f"[{destination}] Duplicate page detected at offset={offset}. Stopping pagination.")
                    break

                if consecutive_zero_in_scope >= 2:
                    if log_fn:
                        log_fn(f"[{destination}] 2 consecutive pages with 0 in-scope listings. Stopping pagination.")
                    break

            except Exception as exc:
                if log_fn:
                    log_fn(f"[{destination}] Network/timeout issue on page {page_idx + 1}: {exc}")

        return discovered

    async def extract_property(
        self,
        url: str,
        destination_info: Dict[str, Any],
        filters: Dict[str, Any],
        selected_fields: List[str],
        page: Any,
        extended_wait: bool = False,
    ) -> Dict[str, Any]:
        profile_sel = self.selectors["profile"]
        target_url = self._build_profile_url(url, filters)
        missing_audit: Dict[str, str] = {}

        card_dist = destination_info.get("Card_Distance_km")
        no_dates = bool(filters.get("no_dates", False))

        record: Dict[str, Any] = {
            "Platform": self.platform_name,
            "Destination_Query": destination_info.get("Destination_Query", ""),
            "Destination_Category": destination_info.get("Destination_Category", ""),
            "Property_URL": url.split("?")[0],
            "Country_Code_URL": self.extract_country_code(url),
            "Checkin_Date": None if no_dates else (filters.get("checkin") or None),
            "Checkout_Date": None if no_dates else (filters.get("checkout") or None),
            "Property_Name": None,
            "Property_Type": None,
            "Star_Category": None,
            "Location_Area": None,
            "Distance_Center_km": card_dist,
            "Overall_Rating_Raw": None,
            "Overall_Rating_Norm_10": None,
            "Review_Count": None,
            "ADR_EUR": None,
            "Score_Staff": None,
            "Score_Cleanliness": None,
            "Score_Comfort": None,
            "Score_Facilities": None,
            "Score_Location": None,
            "Score_Value": None,
            "Score_Wifi": None,
            "Facilities_List": None,
            "Checkin_Checkout_Info": None,
            "Extraction_Status": "OK",
            "_raw_body_text": "",
            "_missing_audit": missing_audit,
        }

        wait_ms = 5500 if extended_wait else 3000
        try:
            response = await page.goto(target_url, timeout=60000, wait_until="domcontentloaded")
            http_status = response.status if response else None
            await page.wait_for_timeout(wait_ms)
            await self._dismiss_overlays(page)

            subscore_keys = list(profile_sel.get("subscore_labels", {}).keys())
            if any(k in selected_fields for k in subscore_keys):
                try:
                    await page.evaluate(
                        """async () => {
                            window.scrollTo(0, document.body.scrollHeight * 0.45);
                            await new Promise(r => setTimeout(r, 450));
                            window.scrollTo(0, document.body.scrollHeight * 0.75);
                            await new Promise(r => setTimeout(r, 450));
                        }"""
                    )
                    await page.wait_for_timeout(600)
                except Exception:
                    pass

            try:
                html_content = await page.content()
            except Exception:
                await page.wait_for_load_state("load", timeout=15000)
                await page.wait_for_timeout(2000)
                html_content = await page.content()

            if http_status and http_status >= 400:
                record["Extraction_Status"] = "EXTRACTION_ERROR"
                missing_audit["HTTP"] = f"EXTRACTION_ERROR (HTTP {http_status})"
                return record

            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html_content, "html.parser")

            if profile_sel.get("use_json_ld_first", True):
                valid_types = set(profile_sel.get("json_ld_types", ["Hotel", "LodgingBusiness"]))
                for script in soup.find_all("script", type="application/ld+json"):
                    raw_json = script.string or script.get_text()
                    if not raw_json:
                        continue
                    try:
                        schema = json.loads(raw_json)
                    except Exception:
                        continue
                    candidates = schema if isinstance(schema, list) else [schema]
                    for item in candidates:
                        if not isinstance(item, dict):
                            continue
                        item_type = item.get("@type")
                        if item_type in valid_types:
                            if not record["Property_Name"] and item.get("name"):
                                record["Property_Name"] = str(item["name"]).strip()
                            if not record["Property_Type"] and item_type:
                                record["Property_Type"] = str(item_type)
                            agg = item.get("aggregateRating")
                            if isinstance(agg, dict):
                                if record["Overall_Rating_Raw"] is None:
                                    record["Overall_Rating_Raw"] = parse_float_score(agg.get("ratingValue"))
                                if record["Review_Count"] is None:
                                    record["Review_Count"] = parse_int_count(agg.get("reviewCount"))
                            addr = item.get("address")
                            if isinstance(addr, dict) and not record["Location_Area"]:
                                record["Location_Area"] = deduplicate_address([
                                    addr.get("streetAddress"),
                                    addr.get("addressLocality"),
                                    addr.get("addressRegion"),
                                ])
                            star_obj = item.get("starRating")
                            if isinstance(star_obj, dict) and record["Star_Category"] is None:
                                rv = star_obj.get("ratingValue")
                                try:
                                    rv_int = int(float(str(rv).strip()))
                                    if 1 <= rv_int <= 5:
                                        record["Star_Category"] = rv_int
                                except (ValueError, TypeError):
                                    pass

            if not record["Property_Name"]:
                el = self._select_first(soup, profile_sel["name"])
                if el:
                    record["Property_Name"] = el.get_text(strip=True)

            if record["Overall_Rating_Raw"] is None:
                el = self._select_first(soup, profile_sel["overall_rating"])
                if el:
                    record["Overall_Rating_Raw"] = parse_float_score(el.get_text(strip=True))

            if record["Overall_Rating_Raw"] is not None:
                record["Overall_Rating_Norm_10"] = round(
                    (record["Overall_Rating_Raw"] / self.rating_scale_max) * 10.0, 2
                )

            if record["Review_Count"] is None:
                el = self._select_first(soup, profile_sel.get("review_count", []))
                if el:
                    txt = el.get_text(" ", strip=True)
                    m = re.search(r"([\d,.\s]+)\s*(?:reviews|отзива|отзиви)", txt, re.IGNORECASE)
                    if m:
                        record["Review_Count"] = parse_int_count(m.group(1))

            if "Star_Category" in selected_fields or normalize_star_categories(filters.get("star_categories")):
                for sel in profile_sel.get("star_rating", []):
                    stars = soup.select(sel)
                    if stars and 1 <= len(stars) <= 5:
                        record["Star_Category"] = len(stars)
                        break

            if not record["Location_Area"]:
                el = self._select_first(soup, profile_sel.get("address", []))
                if el:
                    record["Location_Area"] = deduplicate_address([el.get_text(strip=True)])

            if "Distance_Center_km" in selected_fields and record["Distance_Center_km"] is None:
                el = self._select_first(soup, profile_sel.get("distance", []))
                if el:
                    record["Distance_Center_km"] = parse_distance_km(el.get_text(" ", strip=True))

            if "ADR_EUR" in selected_fields and not no_dates:
                el = self._select_first(soup, profile_sel.get("price_eur", []))
                if el:
                    record["ADR_EUR"] = parse_numeric_price(el.get_text(" ", strip=True))

            subscore_labels = profile_sel.get("subscore_labels", {})
            requested_subscores = [k for k in subscore_labels if k in selected_fields]
            if requested_subscores:
                subscore_blocks = []
                for sel in profile_sel.get("subscores_container", []):
                    subscore_blocks.extend(soup.select(sel))

                for col_key in requested_subscores:
                    labels = [lbl.lower() for lbl in subscore_labels[col_key]]
                    found_val = None
                    for blk in subscore_blocks:
                        blk_txt = blk.get_text(" ", strip=True)
                        if any(lbl in blk_txt.lower() for lbl in labels):
                            found_val = parse_float_score(blk_txt)
                            if found_val is not None:
                                break
                    if found_val is None:
                        span_el = soup.find(
                            lambda tag: tag.name == "span"
                            and tag.get_text(strip=True)
                            and any(lbl in tag.get_text(strip=True).lower() for lbl in labels)
                        )
                        if span_el:
                            nxt = span_el.find_next("div")
                            if nxt:
                                found_val = parse_float_score(nxt.get_text(strip=True))
                    record[col_key] = found_val

            if "Facilities_List" in selected_fields:
                facs = []
                for sel in profile_sel.get("facilities", []):
                    for el in soup.select(sel):
                        t = el.get_text(" ", strip=True)
                        if t and t not in facs:
                            facs.append(t)
                    if facs:
                        break
                if facs:
                    record["Facilities_List"] = " | ".join(facs[:15])

            if "Checkin_Checkout_Info" in selected_fields:
                policy_chunks = []
                for sel in profile_sel.get("checkin_checkout", []):
                    el = soup.select_one(sel)
                    if el:
                        txt = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
                        if txt:
                            policy_chunks.append(txt[:250])
                if policy_chunks:
                    record["Checkin_Checkout_Info"] = " | ".join(policy_chunks)

            try:
                record["_raw_body_text"] = (await page.inner_text("body")).lower()
            except Exception:
                record["_raw_body_text"] = soup.get_text(" ", strip=True).lower()

            # Stage 2 fallback for Distance_Center_km from body text if Stage 1 missed it
            if "Distance_Center_km" in selected_fields and record["Distance_Center_km"] is None:
                m_dist = _CARD_DISTANCE_RE.search(record["_raw_body_text"])
                if m_dist:
                    record["Distance_Center_km"] = parse_distance_km(m_dist.group(0))

            if not record["Property_Name"]:
                record["Extraction_Status"] = "EXTRACTION_ERROR"
                missing_audit["Property_Name"] = "EXTRACTION_ERROR"
            else:
                for fld in selected_fields:
                    if fld in record and record[fld] is None:
                        missing_audit[fld] = "TRUE_NULL"
                if missing_audit and record["Extraction_Status"] == "OK":
                    record["Extraction_Status"] = "PARTIAL"

        except Exception as exc:
            record["Extraction_Status"] = "EXTRACTION_ERROR"
            missing_audit["Page_Load"] = f"EXTRACTION_ERROR ({type(exc).__name__})"

        return record

    async def _dismiss_overlays(self, page: Any) -> None:
        """Dismiss OneTrust cookie banner and close any stray modal overlays cleanly via JS."""
        rev_sel = self.selectors.get("reviews", {})
        cookie_sels = rev_sel.get("cookie_dismiss", [
            "#onetrust-reject-all-handler",
            "#onetrust-accept-btn-handler",
        ])
        try:
            await page.evaluate(
                """(sels) => {
                    // 1. Dismiss cookie consent banner (prefer Decline / Reject)
                    for (const s of sels) {
                        const el = document.querySelector(s);
                        if (el && el.offsetParent !== null) {
                            try { el.click(); return true; } catch (e) {}
                        }
                    }
                    // Fallback: visible Decline / Отхвърляне button inside cookie dialog
                    const btns = Array.from(document.querySelectorAll('button'));
                    for (const b of btns) {
                        const txt = (b.innerText || '').trim().toLowerCase();
                        if ((txt === 'decline' || txt === 'reject all' || txt === 'отхвърляне') && b.offsetParent !== null) {
                            try { b.click(); return true; } catch (e) {}
                        }
                    }
                    return false;
                }""",
                cookie_sels,
            )
            await page.wait_for_timeout(250)
        except Exception:
            pass

    async def _advance_review_page(
        self,
        page: Any,
        next_page_num: int,
        card_union: str,
        rev_sel: Dict[str, Any],
    ) -> bool:
        """Fast, non-blocking JS-click pagination engine for Booking.com reviews.

        Priority order (verified against live Booking.com DOM):
          1. Explicit Next Page button: button[aria-label="Next page" | "Следваща страница"]
          2. Proven last button inside div[data-testid="pagination"] / [data-testid="review-pagination"]
          3. Exact next page number button ("2", "3", ...) or sibling right after aria-current="page"
        All clicks execute directly via JS el.click() so overlays/banners never freeze Playwright.
        """
        pagination_containers = rev_sel.get("pagination_container", [
            'div[data-testid="pagination"]',
            '[data-testid="pagination"]',
            '[data-testid="review-pagination"]',
        ])
        next_selectors = rev_sel.get("next_page_btn", [
            'button[aria-label="Next page"]',
            'button[aria-label="Следваща страница"]',
        ])

        try:
            clicked = await page.evaluate(
                """({ cardSelector, paginationContainers, nextSelectors, nextPageNum }) => {
                    const isDisabled = (el) => {
                        if (!el) return true;
                        if (el.disabled) return true;
                        if (el.hasAttribute('disabled')) return true;
                        const ad = (el.getAttribute('aria-disabled') || '').toLowerCase();
                        if (ad === 'true') return true;
                        const cls = (el.className || '').toString().toLowerCase();
                        if (cls.includes('disabled')) return true;
                        return false;
                    };

                    const isVisible = (el) => {
                        if (!el) return false;
                        const r = el.getBoundingClientRect();
                        return r.width > 0 && r.height > 0;
                    };

                    // Scroll last review card into view first so pagination bar renders
                    const cards = document.querySelectorAll(cardSelector);
                    if (cards.length > 0) {
                        try { cards[cards.length - 1].scrollIntoView({ block: 'end' }); } catch (e) {}
                    }

                    // Strategy 1: Explicit Next Page selectors via direct JS click
                    for (const sel of nextSelectors) {
                        let matches = [];
                        try { matches = Array.from(document.querySelectorAll(sel)); } catch (e) { continue; }
                        for (let i = matches.length - 1; i >= 0; i--) {
                            const btn = matches[i];
                            if (isVisible(btn) && !isDisabled(btn)) {
                                try { btn.scrollIntoView({ block: 'center' }); } catch (e) {}
                                btn.click();
                                return 'next_selector:' + sel;
                            }
                        }
                    }

                    // Strategy 2: Proven Booking.com container div[data-testid="pagination"] -> last button
                    for (const contSel of paginationContainers) {
                        let conts = [];
                        try { conts = Array.from(document.querySelectorAll(contSel)); } catch (e) { continue; }
                        for (let cIdx = conts.length - 1; cIdx >= 0; cIdx--) {
                            const cont = conts[cIdx];
                            if (!isVisible(cont)) continue;
                            const btns = Array.from(cont.querySelectorAll('button, a')).filter(isVisible);
                            if (!btns.length) continue;

                            // 2a: Exact next page number inside pagination container
                            const targetStr = String(nextPageNum);
                            for (const b of btns) {
                                const txt = (b.innerText || b.textContent || '').trim();
                                const al = (b.getAttribute('aria-label') || '').trim().toLowerCase();
                                if ((txt === targetStr || al === 'page ' + targetStr || al === 'страница ' + targetStr) && !isDisabled(b)) {
                                    b.scrollIntoView({ block: 'center' });
                                    b.click();
                                    return 'page_num:' + targetStr;
                                }
                            }

                            // 2b: Last button in div[data-testid="pagination"] (Next arrow button)
                            const lastBtn = btns[btns.length - 1];
                            const lastText = (lastBtn.innerText || lastBtn.textContent || '').trim();
                            // Ensure last button is not already the current active page number
                            if (!isDisabled(lastBtn) && lastBtn.getAttribute('aria-current') !== 'page' && lastText !== String(nextPageNum - 1)) {
                                lastBtn.scrollIntoView({ block: 'center' });
                                lastBtn.click();
                                return 'last_btn:' + contSel;
                            }
                        }
                    }

                    // Strategy 3: Ancestor walk from last review card -> sibling after aria-current="page"
                    if (cards.length > 0) {
                        let container = cards[cards.length - 1].parentElement;
                        for (let depth = 0; depth < 8 && container; depth++) {
                            const cur = container.querySelector('[aria-current="page"]');
                            if (cur) {
                                const btns = Array.from(container.querySelectorAll('button, a')).filter(isVisible);
                                const idx = btns.indexOf(cur);
                                if (idx >= 0 && idx + 1 < btns.length && !isDisabled(btns[idx + 1])) {
                                    btns[idx + 1].scrollIntoView({ block: 'center' });
                                    btns[idx + 1].click();
                                    return 'sibling_after_current';
                                }
                            }
                            container = container.parentElement;
                        }
                    }

                    return '';
                }""",
                {
                    "cardSelector": card_union,
                    "paginationContainers": pagination_containers,
                    "nextSelectors": next_selectors,
                    "nextPageNum": next_page_num,
                },
            )
            return bool(clicked)
        except Exception:
            return False

    async def _expand_hotel_replies(self, page: Any, rev_sel: Dict[str, Any]) -> int:
        """Expand truncated 'Continue reading' buttons strictly INSIDE hotel reply blocks (inline, no modal)."""
        reply_containers = rev_sel.get("hotel_reply_container", [
            '[data-testid="review-partner-reply"]',
            '.c-review-block__response',
            '.c-review-block__response__body',
        ])
        try:
            clicked_count = await page.evaluate(
                """(containerSels) => {
                    const triggers = [
                        'continue reading',
                        'read more',
                        'продължете да четете',
                        'прочетете повече',
                        'вижте повече'
                    ];
                    let count = 0;
                    const seen = new Set();
                    for (const sel of containerSels) {
                        let nodes = [];
                        try { nodes = Array.from(document.querySelectorAll(sel)); } catch (e) { continue; }
                        for (const node of nodes) {
                            const btns = node.querySelectorAll('button, a, span[role="button"]');
                            for (const b of btns) {
                                if (seen.has(b)) continue;
                                const txt = (b.innerText || b.textContent || '').trim().toLowerCase();
                                if (triggers.some(tr => txt === tr || txt.endsWith(tr))) {
                                    seen.add(b);
                                    try {
                                        b.click();
                                        count += 1;
                                    } catch (e) {}
                                }
                            }
                        }
                    }
                    return count;
                }""",
                reply_containers,
            )
            if clicked_count:
                await page.wait_for_timeout(300)
            return int(clicked_count or 0)
        except Exception:
            return 0

    async def _get_visible_cards_signature(self, page: Any, card_union: str) -> str:
        """Return compact signature of currently rendered review cards to detect when next page finished loading."""
        try:
            texts = await page.locator(card_union).evaluate_all(
                "cards => cards.slice(0, 5).map(c => (c.innerText || '').trim().slice(0, 120))"
            )
            return "||".join(texts)
        except Exception:
            return ""

    async def extract_reviews(
        self,
        url: str,
        destination_info: Dict[str, Any],
        filters: Dict[str, Any],
        review_cfg: Dict[str, Any],
        page: Any,
        property_name: Optional[str] = None,
        already_on_property_page: bool = False,
        log_fn: Optional[Callable[[str], None]] = None,
        stop_check: Optional[Callable[[], bool]] = None,
        pause_check: Optional[Callable[[], Awaitable[bool]]] = None,
        on_page_progress: Optional[Callable[[int], None]] = None,
    ) -> List[Dict[str, Any]]:
        """ReviewExtreme full-history extractor for Booking.com guest reviews & hotel replies (up to 36 months)."""
        rev_sel = self.selectors.get("reviews", {})
        card_selectors = rev_sel.get("review_card", ['[data-testid="review-card"]'])
        card_union = ", ".join(card_selectors)
        max_pages_raw = int(review_cfg.get("max_pages", 0))
        # 0 = ALL available reviews (Booking.com 3-year window; high safety cap = 500 pages ≈ 5,000 reviews)
        max_pages = 500 if max_pages_raw <= 0 else min(500, max_pages_raw)
        text_only = bool(review_cfg.get("text_only", False))

        property_meta = {
            "Platform": self.platform_name,
            "Destination_Query": destination_info.get("Destination_Query", ""),
            "Destination_Category": destination_info.get("Destination_Category", ""),
            "Property_Name": property_name,
            "Property_URL": url.split("?")[0],
        }

        try:
            if not already_on_property_page:
                target_url = self._build_profile_url(url, filters) + "#tab-reviews"
                await page.goto(target_url, timeout=60000, wait_until="domcontentloaded")
                await page.wait_for_timeout(2500)

            await self._dismiss_overlays(page)

            visible_cards = await page.locator(card_union).count()
            if visible_cards == 0:
                for trig in rev_sel.get("open_tab_triggers", []):
                    try:
                        loc = page.locator(trig).first
                        if await loc.count() > 0 and await loc.is_visible():
                            await loc.scroll_into_view_if_needed(timeout=3000)
                            await loc.click(timeout=5000)
                            await page.wait_for_timeout(2000)
                            if await page.locator(card_union).count() > 0:
                                break
                    except Exception:
                        continue

            if await page.locator(card_union).count() == 0:
                try:
                    await page.goto(
                        self._build_profile_url(url, filters) + "#tab-reviews",
                        timeout=45000,
                        wait_until="domcontentloaded",
                    )
                    await page.wait_for_selector(card_union, timeout=10000)
                    await self._dismiss_overlays(page)
                except Exception:
                    return []

            # Sort by newest first so full-history extraction walks chronologically from latest to oldest
            for sort_sel in rev_sel.get("sort_select", []):
                try:
                    sloc = page.locator(sort_sel).first
                    if await sloc.count() > 0 and await sloc.is_visible():
                        before_sort_sig = await self._get_visible_cards_signature(page, card_union)
                        for val in rev_sel.get("sort_newest_values", ["NEWEST_FIRST", "newest_first"]):
                            try:
                                await sloc.select_option(value=val, timeout=2500)
                                for _ in range(10):
                                    await page.wait_for_timeout(350)
                                    cur_sig = await self._get_visible_cards_signature(page, card_union)
                                    if cur_sig and cur_sig != before_sort_sig:
                                        break
                                break
                            except Exception:
                                continue
                        break
                except Exception:
                    continue

            collected: List[Dict[str, Any]] = []
            seen_fps = set()
            stalled_pages = 0

            for r_page in range(1, max_pages + 1):
                if pause_check:
                    if await pause_check():
                        break
                elif stop_check and stop_check():
                    break

                # Expand truncated hotel replies inline (strictly inside partner-reply containers — never guest modals)
                prev_sig = await self._get_visible_cards_signature(page, card_union)
                await self._expand_hotel_replies(page, rev_sel)
                html_snapshot = await page.content()
                page_reviews = parse_booking_reviews_from_html(
                    html_content=html_snapshot,
                    review_selectors=rev_sel,
                    property_meta=property_meta,
                    text_only=text_only,
                )

                added = 0
                for rv in page_reviews:
                    fp = make_review_fingerprint(rv)
                    if fp not in seen_fps:
                        seen_fps.add(fp)
                        collected.append(rv)
                        added += 1

                if added > 0:
                    stalled_pages = 0
                    if on_page_progress:
                        on_page_progress(added)
                    if log_fn:
                        log_fn(
                            f"   [ReviewExtreme] {property_name or url} | Page {r_page}: "
                            f"+{added} reviews (subtotal: {len(collected)})"
                        )
                elif r_page > 1:
                    stalled_pages += 1
                    if not text_only or stalled_pages >= 3:
                        break

                if r_page >= max_pages:
                    break

                # Advance to next page via direct JS click & poll until review cards update
                advanced = await self._advance_review_page(page, r_page + 1, card_union, rev_sel)
                if not advanced:
                    break

                dom_changed = False
                for _ in range(20):  # up to ~7.0 seconds polling
                    await page.wait_for_timeout(350)
                    new_sig = await self._get_visible_cards_signature(page, card_union)
                    if new_sig and new_sig != prev_sig:
                        dom_changed = True
                        break

                if not dom_changed:
                    # Dismiss any unexpected popup/overlay and retry once
                    await self._dismiss_overlays(page)
                    retry_adv = await self._advance_review_page(page, r_page + 1, card_union, rev_sel)
                    if retry_adv:
                        for _ in range(12):
                            await page.wait_for_timeout(350)
                            new_sig = await self._get_visible_cards_signature(page, card_union)
                            if new_sig and new_sig != prev_sig:
                                dom_changed = True
                                break
                if not dom_changed:
                    break

                # Polite micro-jitter between review pages
                await page.wait_for_timeout(random.randint(600, 1200))

            if log_fn and collected:
                replies = sum(1 for r in collected if r.get("Has_Hotel_Reply") == 1)
                with_txt = sum(1 for r in collected if r.get("Has_Text") == 1)
                log_fn(
                    f"   [ReviewExtreme DONE] {property_name or url}: {len(collected)} reviews "
                    f"(with text: {with_txt}, hotel replies: {replies})."
                )
            return collected

        except Exception as exc:
            if log_fn:
                log_fn(f"   [ReviewExtreme] Error extracting reviews for {property_name or url}: {exc}")
            return []
