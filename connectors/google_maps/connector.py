"""Google Maps scientific connector for ScienceExtreme v1.3.4 (Supply-Side + ReviewExtreme Demand-Side).

Extracts:
  - Track 1 (Supply-Side): Property_Name, Property_Type, Location_Area, Overall_Rating_Raw (1-5),
    Overall_Rating_Norm_10 (0-10 cross-platform normalized), Review_Count, Official_Website,
    Latitude, Longitude, plus body text for RegEx classifiers.
  - Track 2 (ReviewExtreme): Guest text reviews (5-10+ year archive) & owner replies with
    strict GDPR Art. 5(1)(c) guest-name exclusion and infinite-scroll pagination.

v1.3.4 Enhancements:
  - Explicit guard against Google Sign-In (accounts.google.com) & Consent (consent.google.com) redirects
    so banner headings like "Sign in" or "Before you continue" are never recorded as Property_Name.
  - Universal Google hotel URL normalization & resolution: supports canonical /maps/place/ URLs,
    short share links (maps.app.goo.gl, goo.gl/maps), /maps?cid=..., google.com/travel/hotels/...,
    and google.com/search?... hotel Knowledge Panel links.
  - Updated live DOM selectors and resilient scrollable-ancestor detection for ReviewExtreme.
"""

import json
import random
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, unquote_plus, urlencode, urlparse, urlunparse

from connectors.base_connector import BaseConnector
from core.geo_scope import score_property_name_match
from core.review_extreme import sanitize_review_record


GMAPS_TYPE_QUERIES = {
    "hotels": ("hotels", "хотели"),
    "apartments": ("apartments", "апартаменти"),
    "guesthouses": ("guest houses", "къщи за гости"),
    "all": ("accommodations", "места за настаняване"),
}

INVALID_GMAPS_TITLES = {
    "sign in",
    "вход",
    "влезте",
    "before you continue",
    "before you continue to google",
    "преди да продължите",
    "преди да продължите към google",
    "google",
    "google maps",
    "google search",
    "results",
    "резултати",
    "accessibility links",
    "връзки за достъпност",
    "verify it's you",
    "потвърдете, че сте вие",
    "unusual traffic",
    "необичаен трафик",
}

_PLACE_TRACKING_PARAMS = {
    "entry", "g_ep", "coh", "tts", "authuser", "utm_source", "utm_medium", "utm_campaign"
}

_WEBSITE_TRACKING_PARAMS = {
    "gclid", "fbclid", "mc_cid", "mc_eid", "yclid", "msclkid", "_ga", "_gl",
}

PROPERTY_NAME_MATCH_THRESHOLD = 0.45
MAX_REVIEW_EXPAND_RETRIES = 2


def clean_official_website_url(raw_url: Optional[str]) -> Optional[str]:
    """Strip marketing/tracking query parameters (utm_*, gclid, fbclid, etc.) from Official_Website.

    Also unwraps Google outbound redirect links (/url?q=...) while preserving functional
    query parameters (e.g. ?lang=bg or ?id=123).
    """
    if not raw_url:
        return None
    cleaned = str(raw_url).strip()
    if not cleaned:
        return None

    parsed = urlparse(cleaned)
    host = (parsed.netloc or "").lower()

    # Unwrap Google outbound redirect links like https://www.google.com/url?q=https://hotel.bg/?utm_source=...
    if "google." in host and parsed.path == "/url":
        qs_wrap = parse_qs(parsed.query, keep_blank_values=False)
        inner = (qs_wrap.get("q") or qs_wrap.get("url") or [None])[0]
        if inner:
            cleaned = str(inner).strip()
            parsed = urlparse(cleaned)

    if not parsed.scheme or not parsed.netloc:
        return cleaned

    if not parsed.query:
        return cleaned

    qs = parse_qs(parsed.query, keep_blank_values=True)
    kept_qs = {
        k: v
        for k, v in qs.items()
        if not k.lower().startswith("utm_") and k.lower() not in _WEBSITE_TRACKING_PARAMS
    }
    new_query = urlencode(kept_qs, doseq=True)
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, new_query, parsed.fragment))


def select_best_gmaps_candidate(
    query: str,
    candidates: List[Dict[str, Any]],
    threshold: float = PROPERTY_NAME_MATCH_THRESHOLD,
) -> Tuple[Optional[Dict[str, Any]], float, Optional[Dict[str, Any]]]:
    """Select the best matching Google Maps place candidate without blind fallback.

    Returns (matched_candidate_or_None, best_score, top_candidate_or_None).
    """
    valid_cands = [c for c in (candidates or []) if c.get("href")]
    if not valid_cands:
        return None, 0.0, None

    scored = []
    for c_idx, c in enumerate(valid_cands):
        sc = score_property_name_match(
            query=query,
            title_text=c.get("title") or "",
            url_text=c.get("href") or "",
            address_text=c.get("card_text") or "",
        )
        scored.append((sc, -c_idx, c))

    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    best_sc, _, top_c = scored[0]
    if best_sc >= threshold:
        return top_c, best_sc, top_c
    return None, best_sc, top_c


def normalize_google_hotel_url(raw_url: str, hl: Optional[str] = None) -> str:
    """Normalize Google Maps / Search / Travel / Short URLs without destroying essential query params."""
    if not raw_url:
        return ""
    cleaned = str(raw_url).strip().split("#")[0]
    if cleaned.lower().startswith("www."):
        cleaned = "https://" + cleaned

    parsed = urlparse(cleaned)
    host = (parsed.netloc or "").lower()
    path = parsed.path or ""

    if "maps.app.goo.gl" in host or (host.endswith("goo.gl") and path.startswith("/maps")):
        return cleaned

    if "/maps/place/" in path:
        qs = parse_qs(parsed.query, keep_blank_values=False)
        kept_qs = {k: v for k, v in qs.items() if k.lower() not in _PLACE_TRACKING_PARAMS}
        if hl:
            kept_qs["hl"] = [hl]
        new_query = urlencode(kept_qs, doseq=True)
        return urlunparse((parsed.scheme or "https", parsed.netloc, path, "", new_query, ""))

    if "google." in host and path.startswith("/search"):
        qs = parse_qs(parsed.query, keep_blank_values=False)
        q_val = unquote_plus(qs["q"][0]).strip() if qs.get("q") else ""
        if q_val:
            lang_param = f"?hl={hl}" if hl else ""
            return f"https://www.google.com/maps/search/{quote(q_val)}{lang_param}"

    if "google." in host:
        qs = parse_qs(parsed.query, keep_blank_values=False)
        if hl:
            qs["hl"] = [hl]
        new_query = urlencode(qs, doseq=True)
        return urlunparse((parsed.scheme or "https", parsed.netloc, path, "", new_query, ""))

    return cleaned


def classify_google_page_state(current_url: str, h1_text: Optional[str] = None) -> Tuple[str, str]:
    """Detect Google Sign-In walls, Consent interstitials, Captchas, or non-property banner headings."""
    parsed = urlparse(current_url or "")
    host = (parsed.netloc or "").lower()
    path = (parsed.path or "").lower()

    if "accounts.google." in host or "/servicelogin" in path or "/v3/signin" in path or path.endswith("/signin"):
        return "AUTH_WALL", f"Google Sign-In redirect ({host}{path})"
    if "consent.google." in host:
        return "CONSENT_WALL", f"Google Consent wall ({host})"
    if "/sorry/" in path:
        return "CAPTCHA_WALL", "Google automated-traffic verification (/sorry/)"

    if h1_text:
        h1_norm = re.sub(r"\s+", " ", h1_text).strip().lower()
        if h1_norm in INVALID_GMAPS_TITLES:
            return "INVALID_PAGE_TITLE", f"Non-property heading detected: '{h1_text.strip()}'"

    return "OK", ""


def parse_gmaps_coords(url: str) -> Tuple[Optional[float], Optional[float]]:
    """Extract (Latitude, Longitude) from Google Maps URL (!3dLAT!4dLON or @LAT,LON)."""
    if not url:
        return None, None
    m_pin = re.search(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)", url)
    if m_pin:
        return round(float(m_pin.group(1)), 6), round(float(m_pin.group(2)), 6)
    m_at = re.search(r"@(-?\d+\.\d+),(-?\d+\.\d+)", url)
    if m_at:
        return round(float(m_at.group(1)), 6), round(float(m_at.group(2)), 6)
    return None, None


def clean_gmaps_category(raw_text: Optional[str]) -> Optional[str]:
    """Strip Google Maps icon glyphs (Unicode PUA) and separator artifacts from Property_Type."""
    if not raw_text:
        return None
    txt = re.sub(r"[\ue000-\uf8ff]", "", str(raw_text))
    txt = re.sub(r"^[·•\-–—\s]+", "", txt)
    txt = re.sub(r"\s*[·•].*$", "", txt)
    txt = re.sub(r"\s+", " ", txt).strip(" -–—·•")
    return txt or None


def parse_gmaps_rating(raw_text: Optional[str]) -> Optional[float]:
    if raw_text is None:
        return None
    if isinstance(raw_text, (int, float)):
        val = float(raw_text)
        return round(val, 2) if 0.0 <= val <= 5.0 else None
    s = str(raw_text).strip()
    m_slash = re.search(r"\b([0-5](?:[.,][0-9])?)\s*/\s*5\b", s)
    if m_slash:
        try:
            val = float(m_slash.group(1).replace(",", "."))
            return round(val, 2) if 0.0 <= val <= 5.0 else None
        except ValueError:
            pass
    m = re.search(r"\b([0-5](?:[.,][0-9])?)\b", s)
    if not m:
        return None
    try:
        val = float(m.group(1).replace(",", "."))
        return round(val, 2) if 0.0 <= val <= 5.0 else None
    except ValueError:
        return None


def parse_gmaps_review_count(raw_text: Optional[str]) -> Optional[int]:
    if raw_text is None:
        return None
    if isinstance(raw_text, int):
        return raw_text
    cleaned = str(raw_text).replace("\u00a0", " ")
    m_paren = re.search(r"\(([\d,.\s]+)\)", cleaned)
    target = m_paren.group(1) if m_paren else cleaned
    m_num = re.search(r"(\d[\d,.\s]*)", target)
    if not m_num:
        return None
    digits = re.sub(r"[^\d]", "", m_num.group(1))
    return int(digits) if digits else None


def _select_first_node(node: Any, selector_list: List[str]):
    for sel in selector_list:
        el = node.select_one(sel)
        if el:
            return el
    return None


class _LxmlNodeAdapter:
    """Lightweight fallback adapter so offline tests work even without bs4 installed."""
    def __init__(self, el):
        self._el = el

    def select(self, css_sel: str):
        sel = css_sel.strip()
        # Split descendant tokens by whitespace ONLY outside [...] attribute selectors
        parts = [p for p in re.split(r"\s+(?![^\[]*\])", sel) if p]
        xpath_parts = []
        for p in parts:
            attrs = re.findall(r'\[([a-zA-Z0-9_-]+)(?:[*^$]?=["\']([^"\']+)["\'](?:\s+i)?)?\]', p)
            base_part = re.sub(r'\[[^\]]+\]', '', p)
            segs = base_part.split(".") if base_part else [""]
            tag = segs[0] or "*"
            conds = [f"contains(concat(' ', normalize-space(@class), ' '), ' {c} ')" for c in segs[1:] if c]
            for k, v in attrs:
                if v:
                    conds.append(f"contains(@{k}, '{v}')")
                else:
                    conds.append(f"@{k}")
            if conds:
                xpath_parts.append(f".//{tag}[{' and '.join(conds)}]")
            else:
                xpath_parts.append(f".//{tag}")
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

    def get(self, attr: str, default=None):
        return self._el.attrib.get(attr, default)

    def get_text(self, sep: str = "", strip: bool = False) -> str:
        parts = [t.strip() if strip else t for t in self._el.itertext()]
        parts = [p for p in parts if p]
        return sep.join(parts)



_GMAPS_SUBSCORE_PATTERNS = {
    "Review_Score_Rooms": re.compile(
        r"(?:^|[\s·•|,/])(?:rooms|стаи)\s*[:：]?\s*([1-5](?:[.,][0-9])?)(?:\s*/\s*5)?(?:$|[\s·•|,;])",
        re.IGNORECASE | re.UNICODE,
    ),
    "Review_Score_Service": re.compile(
        r"(?:^|[\s·•|,/])(?:service|услуга|обслужване)\s*[:：]?\s*([1-5](?:[.,][0-9])?)(?:\s*/\s*5)?(?:$|[\s·•|,;])",
        re.IGNORECASE | re.UNICODE,
    ),
    "Review_Score_Location": re.compile(
        r"(?:^|[\s·•|,/])(?:location|местоположение|локация)\s*[:：]?\s*([1-5](?:[.,][0-9])?)(?:\s*/\s*5)?(?:$|[\s·•|,;])",
        re.IGNORECASE | re.UNICODE,
    ),
}


def parse_gmaps_review_subscores(card: Any) -> Dict[str, Optional[float]]:
    """Extract optional individual hotel review subscores (Rooms / Service / Location, 1-5) from a Google Maps card."""
    out: Dict[str, Optional[float]] = {
        "Review_Score_Rooms": None,
        "Review_Score_Service": None,
        "Review_Score_Location": None,
    }
    # Check structured subscore blocks first (div.PBK6be, span.RfDO5c), then fallback to card text
    chunks: List[str] = []
    for sel in ("div.PBK6be", "span.RfDO5c", "div.MyEned"):
        try:
            for node in card.select(sel):
                t = node.get_text(" ", strip=True)
                if t:
                    chunks.append(t)
        except Exception:
            pass
    if not chunks:
        try:
            chunks.append(card.get_text(" ", strip=True))
        except Exception:
            pass
    joined = " | ".join(chunks)
    for col, pat in _GMAPS_SUBSCORE_PATTERNS.items():
        m = pat.search(joined)
        if m:
            try:
                val = round(float(m.group(1).replace(",", ".")), 2)
                if 1.0 <= val <= 5.0:
                    out[col] = val
            except ValueError:
                pass
    return out


def parse_gmaps_reviews_from_html(
    html_content: str,
    review_selectors: Dict[str, Any],
    property_meta: Dict[str, Any],
    text_only: bool = False,
    include_internal_key: bool = False,
    diagnostics: Optional[Dict[str, int]] = None,
) -> List[Dict[str, Any]]:
    """Pure offline-testable parser for Google Maps review cards (strict GDPR guest-name exclusion)."""
    try:
        from bs4 import BeautifulSoup
        root = BeautifulSoup(html_content, "html.parser")
    except ImportError:
        from lxml import html as lxml_html
        root = _LxmlNodeAdapter(lxml_html.fromstring(f"<html><body>{html_content}</body></html>"))

    if hasattr(root, "find_all"):
        raw_cards = root.select(", ".join(review_selectors.get("review_card", ["div.jftiEf", "div[data-review-id]"])))
        card_set = set(raw_cards)
        cards = [c for c in raw_cards if not any(p in card_set for p in c.parents)]
    else:
        raw_cards = []
        seen_raw_nodes = set()
        for sel in review_selectors.get("review_card", ["div.jftiEf", "div[data-review-id]"]):
            for matched in root.select(sel):
                raw_node = getattr(matched, "_el", matched)
                if raw_node not in seen_raw_nodes:
                    seen_raw_nodes.add(raw_node)
                    raw_cards.append(matched)
        cards = []
        for c in raw_cards:
            anc = c._el.getparent() if hasattr(c, "_el") else None
            nested = False
            while anc is not None:
                if anc in seen_raw_nodes:
                    nested = True
                    break
                anc = anc.getparent()
            if not nested:
                cards.append(c)

    now_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
    parsed: List[Dict[str, Any]] = []

    def note(reason):
        if diagnostics is not None:
            diagnostics[reason] = diagnostics.get(reason, 0) + 1

    for card in cards:
        el_score = _select_first_node(card, review_selectors.get("guest_score", []))
        raw_score = None
        if el_score is not None:
            aria = el_score.get("aria-label") if hasattr(el_score, "get") else None
            raw_score = parse_gmaps_rating(aria or el_score.get_text(" ", strip=True))
        if raw_score is None:
            # Hotel review cards on Google Maps often display "2/5" or "4/5" in text without star aria-labels
            card_head_txt = card.get_text(" ", strip=True)[:220]
            m_ratio = re.search(r"\b([1-5](?:[.,][0-9])?)\s*/\s*5\b", card_head_txt)
            if m_ratio:
                raw_score = parse_gmaps_rating(m_ratio.group(0))

        el_date = _select_first_node(card, review_selectors.get("review_date", []))
        rev_date = el_date.get_text(" ", strip=True) if el_date else None

        # A hotel summary can include reviews syndicated from other platforms.
        # Never use the guest's text to guess the source.
        source_meta = " ".join([rev_date or "", str(card.get("data-source") or ""),
                                str(card.get("data-review-source") or "")])
        if re.search(r"trip\s*advisor|trip\.com|booking(?:\.com)?|expedia|agoda|hotels\.com|travelocity|trivago|priceline|kayak|orbitz|vrbo", source_meta, re.I):
            note("external_source")
            continue
        if re.search(r"\bago\s+on\s+(?!google\b)\S+", rev_date or "", re.I):
            note("external_source")
            continue
        if re.search(r"(?:^|\s)преди\s+.+?\s+(?:на|в)\s+(?!google\b)\S+", rev_date or "", re.I | re.UNICODE):
            note("external_source")
            continue
        if not rev_date:
            note("missing_date")
            continue
        if raw_score is None or not 1 <= raw_score <= 5:
            note("missing_or_invalid_score")
            # Hotel panels can explicitly label native Google text reviews without stars.
            # Never infer the individual rating from the hotel's aggregate or another review.
            if not re.search(r"(?:\bago\s+on\s+google\b|\bв\s+google\b)", rev_date, re.I):
                continue
            raw_score = None

        el_reply = _select_first_node(card, review_selectors.get("hotel_reply", []))
        reply_text = el_reply.get_text(" ", strip=True) if el_reply else None

        el_text = _select_first_node(card, review_selectors.get("review_text", []))
        gen_text = el_text.get_text(" ", strip=True) if el_text else None
        if gen_text and reply_text and gen_text == reply_text:
            gen_text = None

        if raw_score is None and not gen_text:
            note("no_text_or_score")
            continue
        sub_scores = parse_gmaps_review_subscores(card)
        raw_rec = {
            "Platform": property_meta.get("Platform", "Google Maps"),
            "Destination_Query": property_meta.get("Destination_Query", ""),
            "Destination_Category": property_meta.get("Destination_Category", ""),
            "Property_Name": property_meta.get("Property_Name"),
            "Property_URL": property_meta.get("Property_URL", ""),
            "Review_Date": rev_date,
            "Stay_Date": None,
            "Guest_Score": raw_score,
            "Review_Score_Rooms": sub_scores["Review_Score_Rooms"],
            "Review_Score_Service": sub_scores["Review_Score_Service"],
            "Review_Score_Location": sub_scores["Review_Score_Location"],
            "Traveler_Type": None,
            "Room_Type": None,
            "Nights_Stayed": None,
            "Guest_Country": None,
            "Review_Title": None,
            "Review_Positive": None,
            "Review_Negative": None,
            "Review_General": gen_text,
            "Hotel_Reply": reply_text,
            "Scrape_Timestamp_UTC": now_utc,
        }

        sanitized = sanitize_review_record(raw_rec)
        if text_only and sanitized["Has_Text"] == 0:
            note("text_only_filter")
            continue
        if include_internal_key:
            native_id = card.get("data-review-id")
            if not native_id:
                # No stable review identifier: avoid false counts/duplicate records.
                note("missing_id")
                continue
            sanitized["_review_key"] = str(native_id)
        parsed.append(sanitized)

    return parsed


def extract_reviews_from_gmaps_json_payload(
    raw_body: str,
    property_meta: Dict[str, Any],
    seen_keys: Optional[set] = None,
) -> List[Dict[str, Any]]:
    """Legacy synthetic-fixture parser. NOT used by live extraction: RPC schema is unverified."""
    if not raw_body:
        return []
    txt = raw_body.strip()
    if txt.startswith(")]}'"):
        txt = txt.split("\n", 1)[1] if "\n" in txt else ""
    if not txt:
        return []
    try:
        data = json.loads(txt)
    except Exception:
        return []

    seen = seen_keys if seen_keys is not None else set()
    now_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
    extracted: List[Dict[str, Any]] = []

    def _walk(node: Any):
        if isinstance(node, list):
            score_val = None
            strings_in_list: List[str] = []
            for item in node:
                if isinstance(item, (int, float)) and not isinstance(item, bool):
                    if 1.0 <= float(item) <= 5.0 and score_val is None:
                        score_val = round(float(item), 1)
                elif isinstance(item, str):
                    st = re.sub(r"\s+", " ", item).strip()
                    if st:
                        strings_in_list.append(st)
                elif isinstance(item, (list, dict)):
                    _walk(item)

            long_texts = [
                s for s in strings_in_list
                if len(s) >= 12
                and not s.startswith("http")
                and not s.startswith("/g/")
                and not s.startswith("0x")
            ]
            date_hints = [
                s for s in strings_in_list
                if re.search(
                    r"\b(?:ago|преди|days?|weeks?|months?|years?|дни|седмиц|месец|годин)\b",
                    s,
                    re.IGNORECASE,
                )
                and len(s) <= 45
            ]

            if long_texts and (score_val is not None or date_hints):
                rev_txt = re.sub(r"\s+", " ", long_texts[0]).strip()
                reply_txt = re.sub(r"\s+", " ", long_texts[1]).strip() if len(long_texts) > 1 else None
                rev_dt = date_hints[0] if date_hints else None
                dedup_key = f"{rev_dt or ''}|{rev_txt[:80].lower()}"
                if dedup_key not in seen:
                    seen.add(dedup_key)
                    sanitized = sanitize_review_record({
                        "Platform": property_meta.get("Platform", "Google Maps"),
                        "Destination_Query": property_meta.get("Destination_Query", ""),
                        "Destination_Category": property_meta.get("Destination_Category", ""),
                        "Property_Name": property_meta.get("Property_Name"),
                        "Property_URL": str(property_meta.get("Property_URL") or "").split("?")[0],
                        "Review_Date": rev_dt,
                        "Stay_Date": None,
                        "Guest_Score": score_val,
                        "Traveler_Type": None,
                        "Room_Type": None,
                        "Nights_Stayed": None,
                        "Guest_Country": None,
                        "Review_Title": None,
                        "Review_Positive": None,
                        "Review_Negative": None,
                        "Review_General": rev_txt,
                        "Hotel_Reply": reply_txt,
                        "Scrape_Timestamp_UTC": now_utc,
                    })
                    extracted.append(sanitized)
        elif isinstance(node, dict):
            for v in node.values():
                _walk(v)

    _walk(data)
    return extracted


class GoogleMapsConnector(BaseConnector):
    platform_id = "google_maps"
    platform_name = "Google Maps"
    rating_scale_max = 5.0

    def __init__(self, selectors_path: Optional[Path] = None):
        if selectors_path:
            self.selectors_path = Path(selectors_path)
        else:
            exe_side = Path(sys.executable).parent / "connectors" / "google_maps" / "selectors.json"
            bundled = (
                Path(sys._MEIPASS) / "connectors" / "google_maps" / "selectors.json"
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
            "property_types": list(GMAPS_TYPE_QUERIES.keys()),
            "sort_orders": ["default"],
            "supports_dates": False,
            "supports_no_dates": True,
            "supports_currency": False,
            "supports_geo_scope": True,
            "supports_reviews": True,
            "supports_website": True,
            "supports_gps": True,
        }

    def get_selectors(self) -> Dict[str, Any]:
        return self.selectors

    def extract_country_code(self, url: str) -> Optional[str]:
        return None

    _PROPERTY_TYPE_HINT_RE = re.compile(
        r"(?:^|\s)(?:hotel|hotels|motel|villa|resort|hostel|apartment|apartments|guest\s+house|guesthouse|studio|b&b|"
        r"хотел|хотели|мотел|вила|вили|курорт|хостел|апартамент|апартаменти|къща\s+за\s+гости|студио|комплекс)(?:$|\s)",
        re.IGNORECASE | re.UNICODE,
    )

    def _build_search_url(self, destination: str, filters: Dict[str, Any]) -> str:
        site_lang = (filters.get("site_lang") or "en-us").lower()
        hl = "bg" if site_lang.startswith("bg") else "en"
        dest_clean = (destination or "").strip()
        is_prop_search = bool(filters.get("property_name_search", False))
        if is_prop_search or self._PROPERTY_TYPE_HINT_RE.search(dest_clean):
            query = dest_clean
        else:
            ptypes = filters.get("property_types", ["hotels"])
            primary_type = ptypes[0] if ptypes else "hotels"
            en_kw, bg_kw = GMAPS_TYPE_QUERIES.get(primary_type, ("hotels", "хотели"))
            kw = bg_kw if hl == "bg" else en_kw
            query = f"{kw} {dest_clean}".strip()
        return f"https://www.google.com/maps/search/{quote(query)}?hl={hl}"

    async def _dismiss_consent(self, page: Any) -> bool:
        sels = self.selectors.get("consent_dismiss", [])
        try:
            clicked = await page.evaluate(
                """(selectors) => {
                    for (const s of selectors) {
                        const el = document.querySelector(s);
                        if (el && el.offsetParent !== null) {
                            try { el.click(); return true; } catch (e) {}
                        }
                    }
                    const acceptLabels = [
                        'accept all', 'приемане на всички', 'i agree', 'съгласен съм',
                        'reject all', 'отхвърляне на всички'
                    ];
                    const btns = Array.from(document.querySelectorAll('button, input[type="submit"]'));
                    for (const target of acceptLabels) {
                        for (const b of btns) {
                            const t = ((b.innerText || b.value || '')).trim().toLowerCase();
                            if (t === target && b.offsetParent !== null) {
                                try { b.click(); return true; } catch (e) {}
                            }
                        }
                    }
                    return false;
                }""",
                sels,
            )
            if clicked:
                # Wait actively until consent.google.* finishes POST redirect back to google.com/maps
                for _ in range(25):
                    await page.wait_for_timeout(400)
                    cur_u = (page.url or "").lower()
                    if "consent.google." not in cur_u:
                        break
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=10000)
                except Exception:
                    pass
                await page.wait_for_timeout(1500)
            return bool(clicked)
        except Exception:
            return False

    async def _navigate_and_resolve_place(
        self,
        raw_url: str,
        hl: str,
        page: Any,
        wait_ms: int = 3000,
    ) -> Tuple[Optional[int], str, str]:
        """Navigate to any Google hotel URL and resolve it to a canonical /maps/place/ profile."""
        target_url = normalize_google_hotel_url(raw_url, hl=hl)
        response = await page.goto(target_url, timeout=60000, wait_until="domcontentloaded")
        http_status = response.status if response else None
        await page.wait_for_timeout(wait_ms)

        state, reason = classify_google_page_state(page.url or target_url)
        if state == "CONSENT_WALL":
            await self._dismiss_consent(page)
            await page.wait_for_timeout(2000)
            state, reason = classify_google_page_state(page.url or target_url)
        else:
            await self._dismiss_consent(page)

        if state in ("AUTH_WALL", "CONSENT_WALL", "CAPTCHA_WALL"):
            return http_status, state, reason

        current_url = page.url or target_url
        if "/maps/place/" in current_url:
            return http_status, "OK", ""

        # Step 1: Look for an embedded direct /maps/place/ link on the page (Knowledge Panel / Travel card)
        try:
            direct_place_href = await page.evaluate(
                """() => {
                    const anchors = Array.from(document.querySelectorAll('a[href*="/maps/place/"], a[data-url*="/maps/place/"]'));
                    for (const a of anchors) {
                        const h = a.href || a.getAttribute('data-url') || '';
                        if (h.includes('/maps/place/')) return h;
                    }
                    return null;
                }"""
            )
        except Exception:
            direct_place_href = None

        if direct_place_href:
            resolved_target = normalize_google_hotel_url(direct_place_href, hl=hl)
            response = await page.goto(resolved_target, timeout=60000, wait_until="domcontentloaded")
            http_status = response.status if response else http_status
            await page.wait_for_timeout(wait_ms)
            await self._dismiss_consent(page)
            state, reason = classify_google_page_state(page.url or resolved_target)
            if state != "OK":
                return http_status, state, reason
            if "/maps/place/" in (page.url or ""):
                return http_status, "OK", ""

        # Step 2: Extract hotel name + address from Google Search / Travel Knowledge Panel or URL query
        try:
            kp_query = await page.evaluate(
                """() => {
                    const titleSels = [
                        'div[data-attrid="title"]',
                        'h2[data-attrid="title"]',
                        'div.SPZz6b h2',
                        'h1[data-attrid="title"]',
                        'div[role="main"] h1'
                    ];
                    let title = '';
                    for (const s of titleSels) {
                        const el = document.querySelector(s);
                        if (el && el.innerText && el.innerText.trim()) {
                            title = el.innerText.trim();
                            break;
                        }
                    }
                    const addrEl = document.querySelector('div[data-attrid*="address"] span:last-child, span.LrzXr');
                    const addr = addrEl ? addrEl.innerText.trim() : '';
                    return (title + ' ' + addr).trim();
                }"""
            )
        except Exception:
            kp_query = ""

        if not kp_query:
            qs = parse_qs(urlparse(current_url).query)
            if qs.get("q"):
                kp_query = unquote_plus(qs["q"][0]).strip()

        if kp_query:
            kp_norm = kp_query.lower()
            if kp_norm not in INVALID_GMAPS_TITLES:
                maps_search_url = f"https://www.google.com/maps/search/{quote(kp_query)}?hl={hl}"
                response = await page.goto(maps_search_url, timeout=60000, wait_until="domcontentloaded")
                http_status = response.status if response else http_status
                await page.wait_for_timeout(wait_ms)
                await self._dismiss_consent(page)

                state, reason = classify_google_page_state(page.url or maps_search_url)
                if state != "OK":
                    return http_status, state, reason

                if "/maps/place/" not in (page.url or ""):
                    try:
                        first_place_href = await page.evaluate(
                            """() => {
                                const a = document.querySelector('a.hfpxzc, a[href*="/maps/place/"]');
                                return a ? a.href : null;
                            }"""
                        )
                        if first_place_href:
                            resolved_target = normalize_google_hotel_url(first_place_href, hl=hl)
                            response = await page.goto(resolved_target, timeout=60000, wait_until="domcontentloaded")
                            http_status = response.status if response else http_status
                            await page.wait_for_timeout(wait_ms)
                    except Exception:
                        pass

        state, reason = classify_google_page_state(page.url or "")
        return http_status, state, reason

    async def discover_urls(
        self,
        destination: str,
        category: str,
        filters: Dict[str, Any],
        page: Any,
        log_fn: Optional[Callable[[str], None]] = None,
        stop_check: Optional[Callable[[], bool]] = None,
    ) -> List[Dict[str, Any]]:
        """Stage 1 discovery on Google Maps via scrollable results feed."""
        max_scrolls = max(1, int(filters.get("max_pages", 3))) * 3
        disc_sel = self.selectors["discovery"]
        feed_sel = disc_sel["feed_container"][0]
        link_union = ", ".join(disc_sel["place_link"])
        logical_dest = filters.get("_logical_destination") or destination

        search_url = self._build_search_url(destination, filters)
        if log_fn:
            log_fn(f"[Google Maps | {destination}] Opening search: {search_url}")

        discovered: List[Dict[str, Any]] = []
        seen_urls = set()

        try:
            await page.goto(search_url, timeout=60000, wait_until="domcontentloaded")
            await page.wait_for_timeout(2500)
            await self._dismiss_consent(page)
            await page.wait_for_timeout(1500)

            state, reason = classify_google_page_state(page.url or search_url)
            if state != "OK":
                if log_fn:
                    log_fn(f"[Google Maps | {destination}] Blocked during discovery: {reason}")
                return discovered

            is_prop_search = bool(filters.get("property_name_search", False))

            # Poll actively until EITHER Google Maps redirects to /maps/place/
            # OR real clickable /maps/place/ feed links render (never break early on 'Results' H1!).
            place_h1_ticks = 0
            last_probe_info = {}
            for _ in range(40):
                if stop_check and stop_check():
                    return discovered
                if "/maps/place/" in (page.url or ""):
                    break
                try:
                    probe = await page.evaluate(
                        """({linkSel, invalidTitles}) => {
                            const links = Array.from(document.querySelectorAll(linkSel))
                                .filter(e => e.href && e.href.includes('/maps/place/'));
                            if (links.length > 0) return {state: 'links', count: links.length, h1: ''};
                            const h1El = document.querySelector('h1.DUwDvf');
                            const h1Txt = h1El ? (h1El.innerText || '').trim() : '';
                            if (h1Txt && !invalidTitles.includes(h1Txt.toLowerCase())) {
                                return {state: 'place_h1', count: 0, h1: h1Txt};
                            }
                            return {state: '', count: 0, h1: h1Txt};
                        }""",
                        {"linkSel": link_union, "invalidTitles": sorted(INVALID_GMAPS_TITLES)},
                    )
                    if isinstance(probe, dict):
                        last_probe_info = probe
                        st = probe.get("state", "")
                        if st == "links":
                            break
                        if st == "place_h1":
                            # Hotel H1 mounted before URL history.replaceState -> wait up to ~6s for /maps/place/
                            place_h1_ticks += 1
                            if place_h1_ticks >= 15:
                                break
                except Exception:
                    pass
                await page.wait_for_timeout(400)

            await page.wait_for_timeout(800)

            if "/maps/place/" in (page.url or ""):
                clean_u = normalize_google_hotel_url(page.url)
                discovered.append({
                    "Destination_Query": logical_dest,
                    "Search_Subquery": destination,
                    "Destination_Category": category,
                    "Property_URL": clean_u,
                    "Country_Code_URL": None,
                    "Card_Distance_km": None,
                    "Direct_Redirect": True,
                    "Property_Name_Search": is_prop_search,
                })
                if log_fn:
                    log_fn(f"[Google Maps | {destination}] Direct place redirect detected: {clean_u}")
                return discovered

            if is_prop_search:
                geo_stats = filters.get("_geo_stats")
                candidates = await page.locator(link_union).evaluate_all(
                    """els => els
                        .filter(e => e.href && e.href.includes('/maps/place/'))
                        .map(e => ({
                            href: e.href,
                            title: (e.getAttribute('aria-label') || e.innerText || '').trim(),
                            card_text: (e.parentElement ? (e.parentElement.innerText || '') : '').slice(0, 240)
                        }))"""
                )
                matched_c, best_sc, top_c = select_best_gmaps_candidate(
                    query=destination,
                    candidates=candidates,
                    threshold=PROPERTY_NAME_MATCH_THRESHOLD,
                )
                if matched_c is not None:
                    clean_u = normalize_google_hotel_url(matched_c["href"])
                    discovered.append({
                        "Destination_Query": logical_dest,
                        "Search_Subquery": destination,
                        "Destination_Category": category,
                        "Property_URL": clean_u,
                        "Country_Code_URL": None,
                        "Card_Distance_km": None,
                        "Property_Name_Search": True,
                        "Name_Match_Score": best_sc,
                    })
                    if log_fn:
                        log_fn(
                            f"[Google Maps | {destination}] Property Name Search matched: "
                            f"'{matched_c.get('title') or clean_u}' (score={best_sc:.2f}) -> {clean_u}"
                        )
                else:
                    # Variant A: Reject mismatched candidates instead of blindly accepting candidates[0]
                    if isinstance(geo_stats, dict):
                        geo_stats["excluded_name_mismatch"] = geo_stats.get("excluded_name_mismatch", 0) + 1
                    if log_fn:
                        if top_c is not None:
                            top_lbl = top_c.get("title") or top_c.get("href")
                            log_fn(
                                f"[Google Maps | {destination}] [NAME_MISMATCH — SKIPPED] No place matched query "
                                f"(best candidate: '{top_lbl}', score={best_sc:.2f} < "
                                f"{PROPERTY_NAME_MATCH_THRESHOLD:.2f})."
                            )
                        else:
                            h1_dbg = last_probe_info.get("h1", "") if isinstance(last_probe_info, dict) else ""
                            log_fn(
                                f"[Google Maps | {destination}] [NAME_MISMATCH — SKIPPED] No matching place found "
                                f"(url={page.url or ''}, h1='{h1_dbg}')."
                            )
                return discovered

            prev_count = 0
            stagnant = 0
            for s_idx in range(1, max_scrolls + 1):
                if stop_check and stop_check():
                    break

                hrefs = await page.locator(link_union).evaluate_all(
                    "els => els.map(e => e.href).filter(h => h && h.includes('/maps/place/'))"
                )
                for h in hrefs:
                    clean_u = normalize_google_hotel_url(h)
                    if clean_u not in seen_urls:
                        seen_urls.add(clean_u)
                        discovered.append({
                            "Destination_Query": logical_dest,
                            "Search_Subquery": destination,
                            "Destination_Category": category,
                            "Property_URL": clean_u,
                            "Country_Code_URL": None,
                            "Card_Distance_km": None,
                        })

                if log_fn and (s_idx == 1 or s_idx % 3 == 0 or len(discovered) != prev_count):
                    log_fn(f"[Google Maps | {destination}] Scroll {s_idx}/{max_scrolls}: {len(discovered)} unique places.")

                if len(discovered) == prev_count:
                    stagnant += 1
                    if stagnant >= 2:
                        break
                else:
                    stagnant = 0
                prev_count = len(discovered)

                scrolled_box = await page.evaluate(
                    """(sel) => {
                        const feed = document.querySelector(sel);
                        if (feed) {
                            feed.scrollTop = feed.scrollHeight;
                            feed.dispatchEvent(new Event('scroll', { bubbles: true }));
                            const r = feed.getBoundingClientRect();
                            return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
                        }
                        return null;
                    }""",
                    feed_sel,
                )
                if scrolled_box and scrolled_box.get("x") and scrolled_box.get("y"):
                    try:
                        await page.mouse.move(scrolled_box["x"], scrolled_box["y"])
                        await page.mouse.wheel(0, 2200)
                    except Exception:
                        pass
                await page.wait_for_timeout(random.randint(1400, 2200))

        except Exception as exc:
            if log_fn:
                log_fn(f"[Google Maps | {destination}] Discovery error: {exc}")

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
        site_lang = (filters.get("site_lang") or "en-us").lower()
        hl = "bg" if site_lang.startswith("bg") else "en"
        canonical_in = normalize_google_hotel_url(url)
        missing_audit: Dict[str, str] = {}

        record: Dict[str, Any] = {
            "Platform": self.platform_name,
            "Destination_Query": destination_info.get("Destination_Query", ""),
            "Destination_Category": destination_info.get("Destination_Category", ""),
            "Property_URL": canonical_in,
            "Country_Code_URL": None,
            "Checkin_Date": None,
            "Checkout_Date": None,
            "Property_Name": None,
            "Property_Type": None,
            "Star_Category": None,
            "Location_Area": None,
            "Distance_Center_km": None,
            "Overall_Rating_Raw": None,
            "Overall_Rating_Norm_10": None,
            "Review_Count": None,
            "ADR_EUR": None,
            "Official_Website": None,
            "Latitude": None,
            "Longitude": None,
            "Extraction_Status": "OK",
            "_raw_body_text": "",
            "_missing_audit": missing_audit,
        }

        wait_ms = 5000 if extended_wait else 3000
        try:
            http_status, state, reason = await self._navigate_and_resolve_place(
                raw_url=url,
                hl=hl,
                page=page,
                wait_ms=wait_ms,
            )

            if state != "OK":
                record["Extraction_Status"] = "EXTRACTION_ERROR"
                missing_audit["Page_Redirect"] = f"EXTRACTION_ERROR ({reason})"
                return record

            try:
                await page.wait_for_selector("h1.DUwDvf, h1[class*='fontHeadlineLarge'], div[role='main'] h1", timeout=10000)
            except Exception:
                pass
            await page.wait_for_timeout(800)

            if http_status and http_status >= 400:
                record["Extraction_Status"] = "EXTRACTION_ERROR"
                missing_audit["HTTP"] = f"EXTRACTION_ERROR (HTTP {http_status})"
                return record

            final_url = page.url or canonical_in
            if "/maps/place/" in final_url:
                resolved_clean = normalize_google_hotel_url(final_url)
                record["Property_URL"] = resolved_clean
                destination_info["Property_URL"] = resolved_clean

            lat, lon = parse_gmaps_coords(final_url)
            record["Latitude"] = lat
            record["Longitude"] = lon

            html_content = await page.content()
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html_content, "html.parser")

            el_name = _select_first_node(soup, profile_sel["name"])
            candidate_name = el_name.get_text(" ", strip=True) if el_name else None
            if not candidate_name:
                og_title = soup.find("meta", property="og:title") or soup.find("meta", attrs={"name": "og:title"})
                if og_title and og_title.get("content"):
                    raw_og = re.sub(r"\s*[-–—|]\s*Google\s+(?:Maps|Карти).*$", "", og_title["content"], flags=re.IGNORECASE).strip()
                    if raw_og and raw_og.lower() not in INVALID_GMAPS_TITLES:
                        candidate_name = raw_og

            title_state, title_reason = classify_google_page_state(final_url, candidate_name)
            if title_state != "OK":
                record["Property_Name"] = None
                record["Extraction_Status"] = "EXTRACTION_ERROR"
                missing_audit["Property_Name"] = f"EXTRACTION_ERROR ({title_reason})"
                return record

            record["Property_Name"] = candidate_name

            el_cat = _select_first_node(soup, profile_sel["category"])
            if el_cat:
                cat_txt = clean_gmaps_category(el_cat.get_text(" ", strip=True))
                if cat_txt:
                    record["Property_Type"] = cat_txt

            # Fallback for Google Maps star-rated hotels where category is rendered as a non-button span ("4-star hotel" / "Хотел с 4 звезди")
            if not record["Property_Type"] or record["Star_Category"] is None:
                header_root = soup.select_one('div[role="main"]') or soup
                header_txt = header_root.get_text(" ", strip=True)[:800]
                m_star_en = re.search(r"\b([1-5])\s*-\s*star\s+(hotel|resort|hostel|guesthouse|apartment)\b", header_txt, re.IGNORECASE)
                m_star_bg = re.search(r"\b(хотел|курорт|къща за гости|апартхотел)\s+с\s+([1-5])\s+звезд", header_txt, re.IGNORECASE)
                if m_star_en:
                    if record["Star_Category"] is None:
                        record["Star_Category"] = int(m_star_en.group(1))
                    if not record["Property_Type"]:
                        record["Property_Type"] = m_star_en.group(0).strip()
                elif m_star_bg:
                    if record["Star_Category"] is None:
                        record["Star_Category"] = int(m_star_bg.group(2))
                    if not record["Property_Type"]:
                        record["Property_Type"] = m_star_bg.group(0).strip()

            el_rat = _select_first_node(soup, profile_sel["overall_rating"])
            if el_rat:
                aria = el_rat.get("aria-label")
                record["Overall_Rating_Raw"] = parse_gmaps_rating(aria or el_rat.get_text(" ", strip=True))
                if record["Overall_Rating_Raw"] is not None:
                    record["Overall_Rating_Norm_10"] = round(
                        (record["Overall_Rating_Raw"] / self.rating_scale_max) * 10.0, 2
                    )

            el_rc = _select_first_node(soup, profile_sel["review_count"])
            if el_rc:
                aria = el_rc.get("aria-label")
                record["Review_Count"] = parse_gmaps_review_count(aria or el_rc.get_text(" ", strip=True))

            el_addr = _select_first_node(soup, profile_sel["address"])
            if el_addr:
                addr_txt = el_addr.get("aria-label") or el_addr.get_text(" ", strip=True)
                addr_txt = re.sub(r"^(?:Address|Адрес)\s*:\s*", "", addr_txt, flags=re.IGNORECASE).strip()
                record["Location_Area"] = addr_txt or None

            el_web = _select_first_node(soup, profile_sel["website"])
            if el_web:
                href = el_web.get("href")
                raw_web = href.strip() if href else el_web.get_text(" ", strip=True)
                record["Official_Website"] = clean_official_website_url(raw_web)

            try:
                record["_raw_body_text"] = (await page.inner_text("body")).lower()
            except Exception:
                record["_raw_body_text"] = soup.get_text(" ", strip=True).lower()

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
        """Read only rendered Google review cards; fail closed on ambiguous views."""
        import asyncio
        rev_sel = self.selectors.get("reviews", {})
        card_union = ", ".join(rev_sel.get("review_card", ["div.jftiEf"]))
        max_batches = int(review_cfg.get("max_pages", 0))
        text_only = bool(review_cfg.get("text_only", False))
        hl = "bg" if (filters.get("site_lang") or "en-us").lower().startswith("bg") else "en"
        collected = {}
        reason = "NOT_STARTED"
        prefix = f"[ReviewExtreme | Google Maps] {property_name or 'Property'}"

        def log(message):
            if log_fn:
                log_fn(f"   {prefix}: {message}")

        async def stopped():
            return bool(await pause_check()) if pause_check else bool(stop_check and stop_check())

        async def access_limited():
            return await page.evaluate(r"""() => {
                const visible = e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
                const labels = [...document.querySelectorAll('button,a,[role=button]')].filter(visible).map(e => (e.innerText || e.getAttribute('aria-label') || '').trim());
                if (labels.some(s => /^(see more reviews|вижте още отзиви|още отзиви)\s*\([\d.,\s]+\)$/i.test(s))) return true;
                const text = document.body?.innerText || '';
                return /you're seeing a limited view of google maps|you’re seeing a limited view of google maps|sign-in to get the best of google maps|виждате ограничен изглед/i.test(text);
            }""")

        async def view_active():
            return await page.evaluate(r"""() => {
                const visible = e => !!e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
                const tabs = [...document.querySelectorAll('[role=tab]')].filter(visible);
                const reviewTab = tabs.some(t => {
                    const label = (t.getAttribute('aria-label') || t.innerText || '').trim();
                    return t.getAttribute('aria-selected') === 'true' && /^(reviews|отзиви)(\s|$)/i.test(label)
                        && !/tripadvisor|booking|expedia|agoda|hotels\.com/i.test(label);
                });
                const sort = [...document.querySelectorAll('button[data-value="Sort"],button[aria-label="Sort reviews" i],button[aria-label="Сортиране на отзивите" i]')].some(visible);
                return (reviewTab || (!tabs.length && sort));
            }""")

        async def interruptible_wait(total_ms: int) -> bool:
            """Sleep in responsive 200 ms slices so Pause/Stop reacts immediately."""
            remaining = max(0, int(total_ms))
            while remaining > 0:
                if await stopped():
                    return True
                step = min(200, remaining)
                await page.wait_for_timeout(step)
                remaining -= step
            return await stopped()

        async def visible_ids() -> List[str]:
            # Fast ID-only scan (zero getComputedStyle / outerHTML serialization).
            return await page.evaluate(r"""sel => {
                let nodes = document.querySelectorAll('div.jftiEf[data-review-id]');
                if (!nodes.length) nodes = document.querySelectorAll(sel);
                const seen = new Set();
                const ids = [];
                for (let i = 0; i < nodes.length; i++) {
                    const el = nodes[i];
                    if (el.offsetParent === null) continue;
                    const id = el.getAttribute('data-review-id');
                    if (!id || seen.has(id)) continue;
                    seen.add(id);
                    ids.push(id);
                }
                return ids;
            }""", card_union)

        async def snapshot_incremental(skip_ids: set) -> Dict[str, Any]:
            # Serialize outerHTML ONLY for visible outer cards not yet finalized in skip_ids.
            return await page.evaluate(r"""({sel, skipList}) => {
                const skip = new Set(skipList);
                let fast = document.querySelectorAll('div.jftiEf[data-review-id]');
                const outer = [];
                const seen = new Set();
                if (fast.length) {
                    for (let i = 0; i < fast.length; i++) {
                        const c = fast[i];
                        if (c.offsetParent === null) continue;
                        const id = c.getAttribute('data-review-id');
                        if (!id || seen.has(id)) continue;
                        seen.add(id);
                        outer.push(c);
                    }
                } else {
                    const cards = [...document.querySelectorAll(sel)].filter(
                        e => e.offsetParent !== null && e.hasAttribute('data-review-id')
                    );
                    const cardSet = new Set(cards);
                    for (const c of cards) {
                        const id = c.getAttribute('data-review-id');
                        if (!id || seen.has(id)) continue;
                        let p = c.parentElement;
                        let nested = false;
                        while (p) {
                            if (cardSet.has(p)) { nested = true; break; }
                            p = p.parentElement;
                        }
                        if (!nested) {
                            seen.add(id);
                            outer.push(c);
                        }
                    }
                }
                const ids = [];
                const htmlParts = [];
                for (let i = 0; i < outer.length; i++) {
                    const c = outer[i];
                    const id = c.getAttribute('data-review-id');
                    ids.push(id);
                    if (!skip.has(id)) htmlParts.push(c.outerHTML);
                }
                return {html: htmlParts.join(''), ids, parsedCount: htmlParts.length};
            }""", {"sel": card_union, "skipList": list(skip_ids)})

        async def pane_state():
            # Fast scrollable container probe using only the latest 20 visible cards.
            return await page.evaluate(r"""sel => {
                let nodes = document.querySelectorAll('div.jftiEf[data-review-id]');
                if (!nodes.length) nodes = document.querySelectorAll(sel);
                const visibleCards = [];
                for (let i = 0; i < nodes.length; i++) {
                    const c = nodes[i];
                    if (c.offsetParent !== null && c.hasAttribute('data-review-id')) visibleCards.push(c);
                }
                const totalCards = visibleCards.length;
                const sample = totalCards > 20 ? visibleCards.slice(-20) : visibleCards;
                const candidates = new Map();
                for (const card of sample) {
                    let depth = 0;
                    for (let p = card.parentElement; p && p !== document.body; p = p.parentElement, depth++) {
                        const ov = getComputedStyle(p).overflowY;
                        if (ov !== 'auto' && ov !== 'scroll' && ov !== 'overlay') continue;
                        const item = candidates.get(p) || {p, count: 0, depth: 0};
                        item.count++;
                        item.depth += depth;
                        candidates.set(p, item);
                    }
                }
                const sorted = [...candidates.values()].sort(
                    (a, b) => b.count - a.count
                        || Number(b.p.scrollHeight > b.p.clientHeight + 3) - Number(a.p.scrollHeight > a.p.clientHeight + 3)
                        || (a.depth / a.count) - (b.depth / b.count)
                );
                for (const {p} of sorted) {
                    const r = p.getBoundingClientRect();
                    const l = Math.max(0, r.left), t = Math.max(0, r.top);
                    const right = Math.min(innerWidth, r.right), bottom = Math.min(innerHeight, r.bottom);
                    if (right - l < 15 || bottom - t < 15) continue;
                    for (const fy of [0.75, 0.5, 0.9, 0.25]) {
                        for (const fx of [0.5, 0.3, 0.7]) {
                            const x = l + (right - l) * fx;
                            const y = t + (bottom - t) * fy;
                            const hit = document.elementFromPoint(x, y);
                            if (!hit || !p.contains(hit)) continue;
                            let nested = false;
                            for (let q = hit; q && q !== p; q = q.parentElement) {
                                const qov = getComputedStyle(q).overflowY;
                                if ((qov === 'auto' || qov === 'scroll' || qov === 'overlay') && q.scrollHeight > q.clientHeight + 3) {
                                    nested = true;
                                    break;
                                }
                            }
                            if (nested) continue;
                            return {
                                x, y,
                                top: p.scrollTop,
                                height: p.scrollHeight,
                                client: p.clientHeight,
                                atEnd: p.scrollTop + p.clientHeight >= p.scrollHeight - 6,
                                count: totalCards,
                                tag: p.tagName,
                                cls: String(p.className).slice(0, 80),
                            };
                        }
                    }
                }
                return null;
            }""", card_union)

        try:
            if not already_on_property_page or "/maps/place/" not in (page.url or ""):
                _, state, detail = await self._navigate_and_resolve_place(url, hl, page, wait_ms=2500)
                if state != "OK":
                    reason = state
                    log(detail)
                    return []
            state, detail = classify_google_page_state(page.url or "")
            if state != "OK" or "/maps/place/" not in (page.url or ""):
                reason = state if state != "OK" else "NOT_PLACE_PAGE"
                return []
            place_path = urlparse(page.url).path.split('/data=')[0].split('/@')[0]
            property_meta = {
                "Platform": self.platform_name,
                "Destination_Query": destination_info.get("Destination_Query", ""),
                "Destination_Category": destination_info.get("Destination_Category", ""),
                "Property_Name": property_name,
                "Property_URL": normalize_google_hotel_url(page.url or url),
            }
            if not await view_active():
                for selector in rev_sel.get("reviews_tab", []):
                    if await stopped():
                        reason = "STOP_REQUESTED"
                        return []
                    for i in range(await page.locator(selector).count()):
                        loc = page.locator(selector).nth(i)
                        try:
                            if not await loc.is_visible():
                                continue
                            label = ((await loc.get_attribute('aria-label') or '') + ' ' + (await loc.inner_text() or '')).lower()
                            if re.search(r'tripadvisor|booking|expedia|agoda|hotels\.com', label):
                                continue
                            await loc.click(timeout=4000)
                            for _ in range(12):
                                if await view_active():
                                    break
                                if await interruptible_wait(400):
                                    reason = "STOP_REQUESTED"
                                    return []
                            if await view_active():
                                break
                        except Exception as exc:
                            log(f"Tab attempt failed ({type(exc).__name__})")
                    if await view_active():
                        break
            if not await view_active():
                reason = "REVIEWS_VIEW_NOT_CONFIRMED"
                counts = await page.evaluate(r"""() => ({tabs: document.querySelectorAll('[role=tab]').length, cards: document.querySelectorAll('div.jftiEf').length, idCards: document.querySelectorAll('div[data-review-id]').length})""")
                log(f"Layout counts: {counts}")
                log("Open the Google Reviews tab manually to inspect the available layout; overview cards will not be exported.")
                return []
            log("Reviews view confirmed")
            if await interruptible_wait(random.randint(800, 1300)):
                reason = "STOP_REQUESTED"
                return []

            for label in ("Google", "Google reviews", "Google отзиви", "Отзиви от Google"):
                loc = page.get_by_role("button", name=label, exact=True)
                if await loc.count() == 1 and await loc.first.is_visible():
                    try:
                        if await loc.first.get_attribute("aria-pressed") != "true":
                            await loc.first.click(timeout=3000)
                            if await interruptible_wait(random.randint(900, 1400)):
                                reason = "STOP_REQUESTED"
                                return []
                        log("Google source control selected")
                    except Exception as exc:
                        log(f"Google source selection failed ({type(exc).__name__})")
                    break

            sorted_newest = False
            sort_clicked = False
            for selector in rev_sel.get("sort_button", []):
                loc = page.locator(selector).first
                if await loc.count() and await loc.is_visible():
                    try:
                        await loc.click(timeout=3500)
                        sort_clicked = True
                        break
                    except Exception as exc:
                        log(f"Sort unavailable ({type(exc).__name__})")
                        break

            if not sort_clicked:
                try:
                    sort_box = await page.evaluate(
                        r"""() => {
                            const btns = [...document.querySelectorAll('button')];
                            for (const b of btns) {
                                const r = b.getBoundingClientRect();
                                if (r.width < 10 || r.height < 10) continue;
                                const t = ((b.getAttribute('aria-label') || '') + ' ' + (b.innerText || '')).trim().toLowerCase();
                                if (/^(sort|сортиране|most relevant|най-подходящи)(\s|$)/i.test(t)) {
                                    return {x: r.left + r.width / 2, y: r.top + r.height / 2};
                                }
                            }
                            return null;
                        }"""
                    )
                    if sort_box:
                        await page.mouse.click(sort_box["x"], sort_box["y"])
                        sort_clicked = True
                except Exception:
                    pass

            if sort_clicked:
                try:
                    if await interruptible_wait(random.randint(500, 850)):
                        reason = "STOP_REQUESTED"
                        return []
                    for label in ("Newest", "Most recent", "Най-нови", "Най-новите"):
                        item = page.get_by_role("menuitemradio", name=label, exact=True)
                        if await item.count() == 1 and await item.first.is_visible():
                            await item.first.click(timeout=3000)
                            sorted_newest = True
                            break
                    if not sorted_newest:
                        await page.keyboard.press("Escape")
                    if await interruptible_wait(random.randint(1000, 1500)):
                        reason = "STOP_REQUESTED"
                        return []
                except Exception as exc:
                    log(f"Sort menu failed ({type(exc).__name__})")
            log("Sort: newest" if sorted_newest else "Sort: default/unconfirmed; no chronological cutoff")

            for _ in range(20):
                if await stopped():
                    reason = "STOP_REQUESTED"
                    return []
                if await visible_ids():
                    break
                if await interruptible_wait(400):
                    reason = "STOP_REQUESTED"
                    return []
            if not await visible_ids():
                reason = "NO_IDENTIFIABLE_REVIEW_CARDS"
                counts = await page.evaluate(r"""() => ({cards: document.querySelectorAll('div.jftiEf').length, idCards: document.querySelectorAll('div[data-review-id]').length})""")
                log(f"Layout counts: {counts}")
                return []

            async def click_expand_controls(skip_ids: set, target_ids: Optional[List[str]] = None, scroll_first: bool = False) -> List[str]:
                """Click ONLY genuine 'More / Още' controls inside review cards (excluding translation/action buttons)."""
                return await page.evaluate(r"""({sel, skipList, targetList, scrollFirst}) => {
                    const skip = new Set(skipList || []);
                    const targets = targetList ? new Set(targetList) : null;
                    const excludeRe = /see translation|see original|translate|оригинал|превод|tripadvisor|trip\.com|booking|expedia|agoda|hotels\.com|read more on|like|share|report|useful|helpful|харесвам|споделяне|подаване на сигнал|полезно/i;
                    const exactMoreRe = /^(?:…|\.\.\.)?\s*(?:more|see more|read more|още|вижте още|прочетете още)$/i;
                    const isGenuineMore = (b) => {
                        if (!b || b.offsetParent === null) return false;
                        if (b.classList.contains('kyuRq')) return false;
                        const label = (b.getAttribute('aria-label') || b.innerText || '').replace(/\s+/g, ' ').trim();
                        if (excludeRe.test(label)) return false;
                        if (b.classList.contains('w8nwRe')) return true;
                        if (exactMoreRe.test(label)) return true;
                        if (b.getAttribute('aria-expanded') === 'false' && /(?:more|още)/i.test(label)) return true;
                        return false;
                    };

                    let cards = document.querySelectorAll('div.jftiEf[data-review-id]');
                    if (!cards.length) cards = document.querySelectorAll(sel);
                    const clicked = [];
                    for (let i = 0; i < cards.length; i++) {
                        const card = cards[i];
                        const rid = card.getAttribute('data-review-id');
                        if (!rid || card.offsetParent === null) continue;
                        if (targets !== null) {
                            if (!targets.has(rid)) continue;
                        } else if (skip.has(rid)) {
                            continue;
                        }
                        let clickedAny = false;
                        const btns = card.querySelectorAll('button, [role="button"]');
                        for (let j = 0; j < btns.length; j++) {
                            const b = btns[j];
                            if (!isGenuineMore(b)) continue;
                            if (scrollFirst) {
                                try { b.scrollIntoView({ behavior: 'instant', block: 'nearest' }); } catch (e) {}
                            }
                            try {
                                b.click();
                                clickedAny = true;
                            } catch (e) {}
                        }
                        if (clickedAny) clicked.push(rid);
                    }
                    return clicked;
                }""", {"sel": card_union, "skipList": list(skip_ids), "targetList": target_ids, "scrollFirst": scroll_first})

            async def pending_expand_controls(target_ids: Optional[List[str]] = None, skip_ids: Optional[set] = None) -> List[str]:
                """Return review IDs among target_ids (or unparsed visible cards) that STILL show a 'More / Още' control."""
                return await page.evaluate(r"""({sel, targetList, skipList}) => {
                    const targets = targetList ? new Set(targetList) : null;
                    const skip = new Set(skipList || []);
                    const excludeRe = /see translation|see original|translate|оригинал|превод|tripadvisor|trip\.com|booking|expedia|agoda|hotels\.com|read more on|like|share|report|useful|helpful|харесвам|споделяне|подаване на сигнал|полезно/i;
                    const exactMoreRe = /^(?:…|\.\.\.)?\s*(?:more|see more|read more|още|вижте още|прочетете още)$/i;
                    const isGenuineMore = (b) => {
                        if (!b || b.offsetParent === null) return false;
                        if (b.classList.contains('kyuRq')) return false;
                        const label = (b.getAttribute('aria-label') || b.innerText || '').replace(/\s+/g, ' ').trim();
                        if (excludeRe.test(label)) return false;
                        if (b.classList.contains('w8nwRe')) return true;
                        if (exactMoreRe.test(label)) return true;
                        if (b.getAttribute('aria-expanded') === 'false' && /(?:more|още)/i.test(label)) return true;
                        return false;
                    };

                    let cards = document.querySelectorAll('div.jftiEf[data-review-id]');
                    if (!cards.length) cards = document.querySelectorAll(sel);
                    const pending = [];
                    for (let i = 0; i < cards.length; i++) {
                        const card = cards[i];
                        const rid = card.getAttribute('data-review-id');
                        if (!rid || card.offsetParent === null) continue;
                        if (targets !== null) {
                            if (!targets.has(rid)) continue;
                        } else if (skip.has(rid)) {
                            continue;
                        }
                        const btns = card.querySelectorAll('button, [role="button"]');
                        for (let j = 0; j < btns.length; j++) {
                            if (isGenuineMore(btns[j])) {
                                pending.push(rid);
                                break;
                            }
                        }
                    }
                    return pending;
                }""", {"sel": card_union, "targetList": target_ids, "skipList": list(skip_ids or ())})

            batch = 0
            no_growth = 0
            no_new_at_end = 0
            seen_card_ids = set()
            parsed_card_ids = set()
            expand_retries: Dict[str, int] = {}
            cumulative_rejected: Dict[str, int] = {}
            while True:
                if await stopped():
                    reason = "STOP_REQUESTED"
                    break
                state, _ = classify_google_page_state(page.url or "")
                current_path = urlparse(page.url).path.split('/data=')[0].split('/@')[0]
                if state != "OK" or current_path != place_path or not await view_active():
                    reason = state if state != "OK" else "REVIEW_VIEW_LOST"
                    break
                batch += 1

                # Expand ONLY genuine "More / Още" controls inside NOT-YET-PARSED cards,
                # then actively poll until expanded (up to ~1.5s) instead of a fixed 260ms sleep.
                retry_targets = [
                    cid for cid, cnt in expand_retries.items()
                    if cid not in parsed_card_ids and 0 < cnt < MAX_REVIEW_EXPAND_RETRIES
                ]
                expanded_ids = await click_expand_controls(parsed_card_ids, scroll_first=bool(retry_targets))
                if expanded_ids:
                    parsed_card_ids.difference_update(expanded_ids)
                    still_pending = list(expanded_ids)
                    for _ in range(10):
                        if await interruptible_wait(150):
                            reason = "STOP_REQUESTED"
                            break
                        still_pending = await pending_expand_controls(target_ids=still_pending)
                        if not still_pending:
                            break
                    if reason == "STOP_REQUESTED":
                        break

                    # One immediate in-batch scrollIntoView retry for stubborn cards before scrolling away
                    if still_pending:
                        retry_clicked = await click_expand_controls(
                            parsed_card_ids, target_ids=still_pending, scroll_first=True
                        )
                        if retry_clicked:
                            for _ in range(6):
                                if await interruptible_wait(150):
                                    reason = "STOP_REQUESTED"
                                    break
                                still_pending = await pending_expand_controls(target_ids=retry_clicked)
                                if not still_pending:
                                    break
                    if reason == "STOP_REQUESTED":
                        break

                snap = await snapshot_incremental(parsed_card_ids)
                new_card_ids = set(snap['ids']) - seen_card_ids
                seen_card_ids.update(snap['ids'])
                rejected: Dict[str, int] = {}
                if snap['html']:
                    rows = await asyncio.to_thread(
                        parse_gmaps_reviews_from_html,
                        snap['html'],
                        rev_sel,
                        property_meta,
                        text_only,
                        True,
                        rejected,
                    )
                else:
                    rows = []
                for rk, rv in rejected.items():
                    cumulative_rejected[rk] = cumulative_rejected.get(rk, 0) + rv

                # Hold back cards that still show a visible 'More / Още' control (up to MAX_REVIEW_EXPAND_RETRIES)
                # so the next batch can re-attempt expansion and merge longer text + hidden subscores.
                unexpanded_visible = set(await pending_expand_controls(skip_ids=parsed_card_ids))
                deferred_ids = set()
                for cid in unexpanded_visible:
                    attempts_so_far = expand_retries.get(cid, 0) + 1
                    expand_retries[cid] = attempts_so_far
                    if attempts_so_far < MAX_REVIEW_EXPAND_RETRIES:
                        deferred_ids.add(cid)
                parsed_card_ids.update(set(snap['ids']) - deferred_ids)

                added = 0
                for row in rows:
                    key = row.pop('_review_key')
                    if key not in collected:
                        collected[key] = row
                        added += 1
                    else:
                        old = collected[key]
                        for field in ('Review_General', 'Hotel_Reply'):
                            if len(row.get(field) or '') > len(old.get(field) or ''):
                                old[field] = row[field]
                        for s_fld in ('Guest_Score', 'Review_Score_Rooms', 'Review_Score_Service', 'Review_Score_Location'):
                            if old.get(s_fld) is None and row.get(s_fld) is not None:
                                old[s_fld] = row[s_fld]
                        old['Has_Text'] = max(old['Has_Text'], row['Has_Text'])
                        old['Has_Hotel_Reply'] = max(old['Has_Hotel_Reply'], row['Has_Hotel_Reply'])
                if added and on_page_progress:
                    on_page_progress(added)

                ext_cnt = cumulative_rejected.get("external_source", 0)
                if added or batch == 1 or batch % 5 == 0:
                    log(
                        f"Batch {batch}: cards={len(snap['ids'])}, parsed={snap['parsedCount']}, "
                        f"new={added}, total={len(collected)} (ext_filtered={ext_cnt})"
                    )
                if max_batches > 0 and batch >= max_batches:
                    reason = "USER_BATCH_LIMIT"
                    break
                if not snap['ids']:
                    reason = "NO_IDENTIFIABLE_REVIEW_CARDS"
                    break

                before = await pane_state()
                if await access_limited():
                    reason = "GOOGLE_LIMITED_PREVIEW_AUTH_REQUIRED"
                    log("Google is showing a limited preview. Full access requires a permitted signed-in session; preview results are partial.")
                    break
                if not before:
                    reason = "NO_REVIEW_SCROLL_CONTAINER"
                    break

                await page.mouse.move(before['x'], before['y'])

                # Human-like multi-step mouse wheel scrolling sized to cross one ~10-card block smoothly
                step_count = random.choice((3, 4, 5))
                step_px = max(360, int(before['client'] * 0.65))
                for _ in range(step_count):
                    if await stopped():
                        reason = "STOP_REQUESTED"
                        break
                    await page.mouse.wheel(0, step_px + random.randint(-40, 110))
                    if await interruptible_wait(random.randint(95, 175)):
                        reason = "STOP_REQUESTED"
                        break
                if reason == "STOP_REQUESTED":
                    break

                mid = await pane_state()
                if mid and (mid['top'] - before['top']) <= 2 and not (set(await visible_ids()) - seen_card_ids):
                    await page.evaluate(r"""sel => {
                        let cards = document.querySelectorAll('div.jftiEf[data-review-id]');
                        if (!cards.length) cards = document.querySelectorAll(sel);
                        const last = cards.length ? cards[cards.length - 1] : null;
                        if (last) {
                            try { last.scrollIntoView({ behavior: 'instant', block: 'end' }); } catch (e) {}
                            for (let p = last.parentElement; p && p !== document.body; p = p.parentElement) {
                                const ov = getComputedStyle(p).overflowY;
                                if ((ov === 'auto' || ov === 'scroll' || ov === 'overlay') && p.scrollHeight > p.clientHeight + 3) {
                                    p.scrollTop = p.scrollHeight;
                                    p.dispatchEvent(new Event('scroll', { bubbles: true }));
                                    break;
                                }
                            }
                        }
                    }""", card_union)
                    await page.mouse.wheel(0, max(260, int(before['client'] * 0.75)))

                changed = False
                after = before
                for tick in range(24):
                    if await interruptible_wait(250):
                        reason = "STOP_REQUESTED"
                        break
                    current_ids = await visible_ids()
                    if set(current_ids) - seen_card_ids:
                        changed = True
                        after = await pane_state()
                        break
                    after = await pane_state()
                    if after and ((after['top'] - before['top']) > 2 or (after['height'] - before['height']) > 5) and not after['atEnd'] and tick >= 2:
                        break
                if reason == "STOP_REQUESTED":
                    break
                if not after:
                    reason = "REVIEW_SCROLL_CONTAINER_LOST"
                    break

                moved = (after['top'] - before['top']) > 2
                grew = (after['height'] - before['height']) > 5
                no_growth = 0 if (changed or moved or grew or new_card_ids) else no_growth + 1

                if after['atEnd'] and not changed and not new_card_ids:
                    no_new_at_end += 1
                    log(
                        f"Bottom check {no_new_at_end}/4: top={after['top']:.0f}/{after['height']}, "
                        f"total={len(collected)}, new_ids=False"
                    )
                else:
                    no_new_at_end = 0

                if no_new_at_end >= 4:
                    reason = "STABLE_PANEL_END_VERIFIED"
                    break
                if no_growth >= 5:
                    reason = "STABLE_PANEL_END_VERIFIED" if after['atEnd'] else "SCROLL_STALLED_BEFORE_END"
                    break

                if batch % 12 == 0:
                    breather_ms = random.randint(3000, 4800)
                    log(f"Human pace breather ({breather_ms / 1000:.1f}s) after batch {batch}")
                    if await interruptible_wait(breather_ms):
                        reason = "STOP_REQUESTED"
                        break
                else:
                    jitter_ms = random.randint(1500, 2400) if no_growth > 0 else random.randint(1100, 2100)
                    if await interruptible_wait(jitter_ms):
                        reason = "STOP_REQUESTED"
                        break
            return list(collected.values())
        except asyncio.CancelledError:
            reason = "CANCELLED"
            raise
        except Exception as exc:
            reason = f"ERROR_{type(exc).__name__}"
            log(f"Extraction error: {type(exc).__name__}")
            return list(collected.values())
        finally:
            log(f"END reason={reason}; exported={len(collected)}; completeness not guaranteed")
