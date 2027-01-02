"""4-Tier Geographic Scope & Bilingual Geo-Matching Engine for ScienceExtreme v1.3.4.

Supports four scientific geographic enforcement levels:
  1. strict       - Exact settlement / city only (blocks Booking.com radius expansion)
  2. municipality - Municipality allowlist (with built-in BG administrative directory + custom allowlist)
  3. province     - Province / region level (validates addressRegion / province & rejects out-of-province)
  4. country      - Extreme Mode: whole country (strict ISO-2 URL country code + batch sub-queries)
"""

import json
import difflib
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set
from urllib.parse import parse_qs, unquote, unquote_plus, urlencode, urlparse, urlunparse


GEO_SCOPE_MODES = ("strict", "municipality", "province", "country")

_BG_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n",
    "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f",
    "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sht", "ъ": "a", "ь": "y",
    "ю": "yu", "я": "ya",
}

_ALIAS_GROUPS = [
    {"burgas", "bourgas"},
    {"nesebar", "nessebar"},
    {"sunny beach", "slanchev bryag", "slanchev briag"},
    {"golden sands", "zlatni pyasatsi", "zlatni piasatsi"},
    {"sveti vlas", "saint vlas", "st vlas"},
    {"st st constantine and helena", "sveti konstantin i elena", "sv sv konstantin i elena", "saints constantine and helena"},
    {"sofia", "sofiya"},
    {"ruse", "rousse"},
    {"kraymorie", "kraimorie"},
    {"aheloy", "aheloi"},
    {"duni", "dyuni"},
    {"bulgaria", "balgariya", "bulgarien"},
    {"greece", "gartsiya", "ellada"},
    {"romania", "rumaniya"},
    {"turkey", "turtsiya", "turkiye"},
    {"serbia", "sarbiya"},
    {"germany", "germaniya", "deutschland"},
    {"austria", "avstriya", "osterreich"},
    {"italy", "italiya", "italia"},
    {"spain", "ispaniya", "espana"},
    {"france", "frantsiya"},
    {"poland", "polsha", "polska"},
    {"croatia", "harvatiya", "hrvatska"},
    {"czechia", "czech republic", "chehiya"},
    {"hungary", "ungariya", "magyarorszag"},
    {"netherlands", "niderlandiya", "holland"},
]

COUNTRY_NAME_TO_CODE = {
    "bulgaria": "bg", "balgariya": "bg", "bulgarien": "bg", "bg": "bg",
    "greece": "gr", "gartsiya": "gr", "gr": "gr",
    "romania": "ro", "rumaniya": "ro", "ro": "ro",
    "turkey": "tr", "turtsiya": "tr", "turkiye": "tr", "tr": "tr",
    "serbia": "rs", "sarbiya": "rs", "rs": "rs",
    "north macedonia": "mk", "macedonia": "mk", "mk": "mk",
    "germany": "de", "germaniya": "de", "deutschland": "de", "de": "de",
    "austria": "at", "avstriya": "at", "at": "at",
    "italy": "it", "italiya": "it", "it": "it",
    "spain": "es", "ispaniya": "es", "es": "es",
    "france": "fr", "frantsiya": "fr", "fr": "fr",
    "poland": "pl", "polsha": "pl", "pl": "pl",
    "croatia": "hr", "harvatiya": "hr", "hr": "hr",
    "czechia": "cz", "czech republic": "cz", "chehiya": "cz", "cz": "cz",
    "hungary": "hu", "ungariya": "hu", "hu": "hu",
    "netherlands": "nl", "niderlandiya": "nl", "nl": "nl",
    "belgium": "be", "belgiya": "be", "be": "be",
    "portugal": "pt", "portugaliya": "pt", "pt": "pt",
    "switzerland": "ch", "shveytsariya": "ch", "ch": "ch",
    "united kingdom": "gb", "uk": "gb", "gb": "gb",
}

_DIRECTORY_CACHE: Optional[Dict[str, Any]] = None


def _get_directory_path() -> Path:
    exe_side = Path(sys.executable).parent / "config" / "bg_geo_directory.json"
    if getattr(sys, "frozen", False) and exe_side.exists():
        return exe_side
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "config" / "bg_geo_directory.json"
    return Path(__file__).resolve().parent.parent / "config" / "bg_geo_directory.json"


def load_bg_geo_directory() -> Dict[str, Any]:
    global _DIRECTORY_CACHE
    if _DIRECTORY_CACHE is not None:
        return _DIRECTORY_CACHE
    path = _get_directory_path()
    if path.exists():
        _DIRECTORY_CACHE = json.loads(path.read_text(encoding="utf-8"))
    else:
        _DIRECTORY_CACHE = {
            "country": {"code": "bg", "en": "Bulgaria", "bg": "България"},
            "provinces": [],
            "municipalities": [],
        }
    return _DIRECTORY_CACHE


def bg_to_latin(text: str) -> str:
    """Transliterate Bulgarian Cyrillic to lowercase ASCII Latin and normalize spacing/punctuation."""
    if not text:
        return ""
    s = str(text).lower().strip()
    joined = "".join(_BG_TRANSLIT.get(ch, ch) for ch in s)
    joined = re.sub(r"[\"'`„“”()\[\].,;:/\\|–—-]+", " ", joined)
    joined = re.sub(r"\s+", " ", joined).strip()
    return joined


def expand_geo_aliases(token: str) -> Set[str]:
    """Return normalized token plus known bilingual / spelling variants."""
    norm = bg_to_latin(token)
    if not norm:
        return set()
    stripped = re.sub(r"\b(obshtina|oblast|municipality|province|region|grad|gr|selo|city)\b", " ", norm)
    stripped = re.sub(r"\s+", " ", stripped).strip()

    variants = {norm}
    if stripped and len(stripped) >= 2:
        variants.add(stripped)

    expanded = set(variants)
    for v in list(variants):
        for grp in _ALIAS_GROUPS:
            if v in grp:
                expanded.update(grp)
    return {x for x in expanded if len(x) >= 2}


_MULTI_WORD_PROVINCES_RE = re.compile(
    r"\b(?:veliko\s+tarnovo|stara\s+zagora|sofiy?a\s+grad|sofiy?a\s+city|sofiy?a\s+capital)\s+(?:province|region)\b"
    r"|\b(?:oblast|provintsiya)\s+(?:veliko\s+tarnovo|stara\s+zagora|sofiy?a\s+grad|sofiy?a\s+city|sofiy?a\s+capital)\b"
)


def strip_province_phrases(text: str) -> str:
    """Remove province/region suffixes (e.g. 'Burgas Province', 'Област Бургас') before strict town matching.

    Processes comma/semicolon-separated address clauses independently so 'Kraymorie, Burgas Province'
    strips only 'Burgas Province' and preserves 'kraymorie', preventing false strict matches on 'Burgas'.
    """
    if not text:
        return ""
    kept_parts: List[str] = []
    for raw_clause in re.split(r"[,;|/\n]+", str(text)):
        norm = bg_to_latin(raw_clause)
        if not norm:
            continue
        cleaned = _MULTI_WORD_PROVINCES_RE.sub(" ", norm)
        cleaned = re.sub(r"\bsofiy?ska\s+oblast\b", " ", cleaned)
        cleaned = re.sub(r"\b[a-z]+\s+(?:province|region)\b", " ", cleaned)
        cleaned = re.sub(r"\b(?:oblast|provintsiya)\s+[a-z]+\b", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if cleaned:
            kept_parts.append(cleaned)
    return " ".join(kept_parts)


def token_matches_text(tokens: Set[str], normalized_text: str) -> bool:
    if not tokens or not normalized_text:
        return False
    for tok in tokens:
        if not tok:
            continue
        pattern = r"(?:^|\s)" + re.escape(tok) + r"(?:$|\s)"
        if re.search(pattern, normalized_text):
            return True
    return False


def infer_country_code(name: str, explicit_code: Optional[str] = None) -> Optional[str]:
    if explicit_code and explicit_code.strip():
        return explicit_code.strip().lower()[:2]
    norm = bg_to_latin(name)
    if norm in COUNTRY_NAME_TO_CODE:
        return COUNTRY_NAME_TO_CODE[norm]
    directory = load_bg_geo_directory()
    for p in directory.get("provinces", []):
        p_tokens = expand_geo_aliases(p["en"]) | expand_geo_aliases(p["bg"])
        if norm in p_tokens or bg_to_latin(p["en"]) == norm or bg_to_latin(p["bg"]) == norm:
            return "bg"
    for m in directory.get("municipalities", []):
        m_tokens = expand_geo_aliases(m["en"]) | expand_geo_aliases(m["bg"])
        if norm in m_tokens or bg_to_latin(m["en"]) == norm or bg_to_latin(m["bg"]) == norm:
            return "bg"
        for s in m.get("settlements", []):
            if bg_to_latin(s) == norm:
                return "bg"
    return None


def find_bg_municipality(query: str) -> Optional[Dict[str, Any]]:
    norm = bg_to_latin(query)
    if not norm:
        return None
    directory = load_bg_geo_directory()
    for m in directory.get("municipalities", []):
        candidates = {
            bg_to_latin(m["en"]),
            bg_to_latin(m["bg"]),
            m["id"].lower(),
        }
        candidates |= expand_geo_aliases(m["en"]) | expand_geo_aliases(m["bg"])
        if norm in candidates:
            return m
    return None


def find_bg_province(query: str) -> Optional[Dict[str, Any]]:
    norm = bg_to_latin(query)
    if not norm:
        return None
    directory = load_bg_geo_directory()
    for p in directory.get("provinces", []):
        candidates = {bg_to_latin(p["en"]), bg_to_latin(p["bg"]), p["id"].lower()}
        for a in p.get("aliases", []):
            candidates.add(bg_to_latin(a))
        candidates |= expand_geo_aliases(p["en"]) | expand_geo_aliases(p["bg"])
        if norm in candidates:
            return p
    return None


_RURAL_ONLY_MUNICIPALITY_IDS = frozenset({
    "dobrichka_mun",
    "maritsa_mun",
    "rodopi_mun",
    "tundzha_mun",
})


def resolve_bg_city_proper(municipality: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Derive a city-proper (no resorts/villages) Quick Select preset from a BG municipality entry.

    Returns None for rural-only municipalities that have no homonymous city center
    (Dobrichka, Maritsa, Rodopi, Tundzha). For disambiguated towns (e.g., Byala in Varna vs Ruse),
    returns a comma-qualified search query ('Byala, Ruse') whose primary token ('Byala') stays
    compatible with strict mode geo-auditing.
    """
    if not isinstance(municipality, dict):
        return None
    mun_id = str(municipality.get("id") or "").strip()
    if mun_id in _RURAL_ONLY_MUNICIPALITY_IDS:
        return None

    en_raw = str(municipality.get("en") or "").strip()
    bg_raw = str(municipality.get("bg") or "").strip()
    if not en_raw or not bg_raw:
        return None

    cc = str(municipality.get("country_code") or "bg").strip().lower()[:2] or "bg"
    prov_id = municipality.get("province_id")

    if mun_id == "sofia_mun" or bg_raw == "Столична община":
        return {
            "id": mun_id or "sofia_mun",
            "en": "Sofia",
            "bg": "София",
            "query": "Sofia",
            "country_code": cc,
            "province_id": prov_id,
            "destination_line": f"Sofia;София;{cc}",
        }

    paren_en_m = re.search(r"\(([^)]+)\)", en_raw)
    paren_bg_m = re.search(r"\(([^)]+)\)", bg_raw)
    paren_en = paren_en_m.group(1).strip() if paren_en_m else ""
    paren_bg = paren_bg_m.group(1).strip() if paren_bg_m else ""

    en_base = re.sub(r"\s+City\s+Municipality\b.*$", "", en_raw).strip()
    en_base = re.sub(r"\s+Municipality\b.*$", "", en_base).strip()
    bg_base = re.sub(r"^Община\s+", "", bg_raw).strip()
    bg_base = re.sub(r"\s*\([^)]*\)\s*$", "", bg_base).strip()

    en_display = f"{en_base} ({paren_en})" if (paren_en and paren_en.lower() != "city") else en_base
    bg_display = f"{bg_base} ({paren_bg})" if (paren_bg and paren_bg.lower() != "град") else bg_base

    query = ""
    if paren_en and paren_en.lower() != "city":
        query = f"{en_base}, {paren_en}"
    else:
        targets = [str(t).strip() for t in municipality.get("query_targets", []) if str(t).strip()]
        for t in targets:
            if t.lower() == en_base.lower():
                query = t
                break
        if not query:
            prefix = en_base.lower() + " "
            for t in targets:
                if t.lower().startswith(prefix):
                    qualifier = t[len(en_base):].strip()
                    query = f"{en_base}, {qualifier}" if qualifier else en_base
                    break
        if not query:
            query = en_base

    return {
        "id": mun_id,
        "en": en_display,
        "bg": bg_display,
        "query": query,
        "country_code": cc,
        "province_id": prov_id,
        "destination_line": f"{query};{bg_display};{cc}",
    }


def list_bg_city_presets(directory: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Return all city-proper Bulgarian Quick Select presets (excludes rural-only municipalities)."""
    bg_dir = directory if directory is not None else load_bg_geo_directory()
    presets: List[Dict[str, Any]] = []
    for mun in bg_dir.get("municipalities", []):
        city = resolve_bg_city_proper(mun)
        if city is not None:
            presets.append(city)
    return presets


def parse_allowlist_text(raw: Optional[str]) -> List[str]:
    if not raw:
        return []
    parts = re.split(r"[,;\n]+", str(raw))
    return [p.strip() for p in parts if p.strip()]


def build_geo_rules(
    destination_query: str,
    geo_scope_mode: str = "strict",
    expected_country_code: Optional[str] = None,
    allowed_locations: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Compile normalized matching tokens for a destination under the chosen 4-tier geo scope."""
    mode = geo_scope_mode if geo_scope_mode in GEO_SCOPE_MODES else "strict"
    cc = infer_country_code(destination_query, expected_country_code)
    allowed_tokens: Set[str] = set()
    province_tokens: Set[str] = set()
    other_province_tokens: Set[str] = set()

    for loc in (allowed_locations or []):
        allowed_tokens |= expand_geo_aliases(loc)

    if mode == "strict":
        primary = destination_query.split(",")[0].strip() if destination_query else ""
        allowed_tokens |= expand_geo_aliases(primary)

    elif mode == "municipality":
        mun = find_bg_municipality(destination_query)
        if mun:
            cc = cc or mun.get("country_code", "bg")
            for s in mun.get("settlements", []):
                allowed_tokens |= expand_geo_aliases(s)
        if not allowed_tokens and destination_query:
            allowed_tokens |= expand_geo_aliases(destination_query.split(",")[0].strip())

    elif mode == "province":
        prov = find_bg_province(destination_query)
        directory = load_bg_geo_directory()
        if prov:
            cc = cc or "bg"
            province_tokens.add(bg_to_latin(prov["en"]))
            province_tokens.add(bg_to_latin(prov["bg"]))
            for a in prov.get("aliases", []):
                province_tokens.add(bg_to_latin(a))
            for h in prov.get("hubs", []):
                allowed_tokens |= expand_geo_aliases(h)
            for m in directory.get("municipalities", []):
                if m.get("province_id") == prov["id"]:
                    for s in m.get("settlements", []):
                        allowed_tokens |= expand_geo_aliases(s)
            for op in directory.get("provinces", []):
                if op["id"] != prov["id"]:
                    other_province_tokens.add(bg_to_latin(op["en"]))
                    other_province_tokens.add(bg_to_latin(op["bg"]))
                    for a in op.get("aliases", []):
                        other_province_tokens.add(bg_to_latin(a))
        else:
            if destination_query:
                province_tokens.add(bg_to_latin(destination_query))
                province_tokens |= expand_geo_aliases(destination_query)

    return {
        "mode": mode,
        "expected_country_code": cc,
        "allowed_tokens": allowed_tokens,
        "province_tokens": province_tokens,
        "other_province_tokens": other_province_tokens,
    }


def evaluate_stage1_card(
    url_country_code: Optional[str],
    card_address_text: Optional[str],
    geo_rules: Dict[str, Any],
) -> str:
    """Fast Stage 1 filter on search result cards before opening the property profile.

    Returns 'OK', 'FOREIGN_REDIRECT', or 'RADIUS_CHECK'.
    """
    mode = geo_rules.get("mode", "strict")
    expected_cc = geo_rules.get("expected_country_code")

    if expected_cc and url_country_code:
        if url_country_code.lower().strip() != expected_cc.lower().strip():
            return "FOREIGN_REDIRECT"

    if mode == "country":
        return "OK"

    if not card_address_text or not card_address_text.strip():
        return "OK"

    if mode in ("strict", "municipality"):
        cleaned = strip_province_phrases(card_address_text)
        if not cleaned:
            cleaned = bg_to_latin(card_address_text)
        allowed = geo_rules.get("allowed_tokens", set())
        if allowed and not token_matches_text(allowed, cleaned):
            return "RADIUS_CHECK"
        return "OK"

    if mode == "province":
        norm_full = bg_to_latin(card_address_text)
        other_provs = geo_rules.get("other_province_tokens", set())
        if other_provs and token_matches_text(other_provs, norm_full):
            return "RADIUS_CHECK"
        return "OK"

    return "OK"


def expand_destinations_for_scope(
    destinations: List[Dict[str, Any]],
    geo_scope_mode: str = "strict",
    manual_allowlist: Optional[List[str]] = None,
    auto_split_subqueries: bool = True,
) -> List[Dict[str, Any]]:
    """Expand high-level destinations (Municipality / Province / Country Extreme Mode) into Stage 1 queries."""
    mode = geo_scope_mode if geo_scope_mode in GEO_SCOPE_MODES else "strict"
    manual = manual_allowlist or []
    expanded: List[Dict[str, Any]] = []
    directory = load_bg_geo_directory()

    for dest in destinations:
        raw_name = dest["name"].strip()
        cat = dest.get("category", "Default")
        cc = infer_country_code(raw_name, dest.get("country_code"))

        if dest.get("is_property_search"):
            expanded.append({
                "name": raw_name,
                "search_query": raw_name,
                "category": cat,
                "country_code": cc,
                "allowed_locations": [],
                "is_property_search": True,
            })
            continue

        if mode == "strict":
            expanded.append({
                "name": raw_name,
                "search_query": raw_name,
                "category": cat,
                "country_code": cc,
                "allowed_locations": manual,
            })

        elif mode == "municipality":
            mun = find_bg_municipality(raw_name)
            if mun:
                combined_allow = list(dict.fromkeys(mun.get("settlements", []) + manual))
                targets = mun.get("query_targets", [raw_name]) if auto_split_subqueries else [mun["query_targets"][0]]
                for q in targets:
                    expanded.append({
                        "name": mun["en"],
                        "search_query": q,
                        "category": cat if cat != "Default" else mun["bg"],
                        "country_code": cc or "bg",
                        "allowed_locations": combined_allow,
                    })
            else:
                combined_allow = list(dict.fromkeys([raw_name] + manual))
                targets = combined_allow if (auto_split_subqueries and manual) else [raw_name]
                for q in targets:
                    expanded.append({
                        "name": raw_name,
                        "search_query": q,
                        "category": cat,
                        "country_code": cc,
                        "allowed_locations": combined_allow,
                    })

        elif mode == "province":
            prov = find_bg_province(raw_name)
            if prov and auto_split_subqueries and prov.get("hubs"):
                for hub in prov["hubs"]:
                    expanded.append({
                        "name": prov["en"],
                        "search_query": hub,
                        "category": cat if cat != "Default" else prov["bg"],
                        "country_code": cc or "bg",
                        "allowed_locations": manual,
                    })
            else:
                expanded.append({
                    "name": prov["en"] if prov else raw_name,
                    "search_query": prov["query"] if prov else raw_name,
                    "category": cat,
                    "country_code": cc,
                    "allowed_locations": manual,
                })

        elif mode == "country":
            norm = bg_to_latin(raw_name)
            is_bg = norm in ("bulgaria", "balgariya", "bulgarien", "bg") or cc == "bg"
            if is_bg and auto_split_subqueries and directory.get("provinces"):
                for prov in directory["provinces"]:
                    expanded.append({
                        "name": prov["en"],
                        "search_query": prov["query"],
                        "category": cat if cat != "Default" else prov["bg"],
                        "country_code": "bg",
                        "allowed_locations": [],
                    })
            else:
                expanded.append({
                    "name": raw_name,
                    "search_query": raw_name,
                    "category": cat,
                    "country_code": cc,
                    "allowed_locations": manual,
                })

    return expanded


_GMAPS_PLACE_TRACKING = {"entry", "g_ep", "coh", "tts", "authuser", "utm_source", "utm_medium", "utm_campaign"}


def canonicalize_direct_url(raw_url: str) -> str:
    """Normalize pasted direct property URLs while preserving essential Google Search/Maps query parameters."""
    url_clean = (raw_url or "").strip().split("#")[0]
    if url_clean.lower().startswith("www."):
        url_clean = "https://" + url_clean
    parsed = urlparse(url_clean)
    host = (parsed.netloc or "").lower()
    path = parsed.path or ""
    if "google." in host or "goo.gl" in host:
        if path.startswith("/search"):
            qs = parse_qs(parsed.query, keep_blank_values=False)
            q_val = unquote_plus(qs["q"][0]).strip() if qs.get("q") else ""
            if q_val:
                from urllib.parse import quote as _quote
                return f"https://www.google.com/maps/search/{_quote(q_val)}"
        if "/maps/place/" in path:
            qs = parse_qs(parsed.query, keep_blank_values=False)
            kept = {k: v for k, v in qs.items() if k.lower() not in _GMAPS_PLACE_TRACKING}
            return urlunparse((parsed.scheme or "https", parsed.netloc, path, "", urlencode(kept, doseq=True), ""))
        return url_clean
    return url_clean.split("?")[0]


_DIRECT_URL_RE = re.compile(r"^(https?://\S+|www\.\S+)", re.IGNORECASE)


def parse_destination_line(raw_line: str) -> Optional[Dict[str, Any]]:
    """Parse one line from Tab 1 destinations box.

    Supports BOTH:
      1. Standard geographic queries: 'Obzor;Морски курорти;bg'
      2. Direct property URLs (single-hotel mode):
         'https://www.booking.com/hotel/bg/serena-palace.html?aid=...'
         or 'https://www.booking.com/hotel/bg/serena-palace.html ; Direct Hotel ; bg'
    """
    ln = (raw_line or "").strip()
    if not ln:
        return None

    m_url = _DIRECT_URL_RE.match(ln)
    if m_url:
        raw_url_part = m_url.group(1)
        rest = ln[m_url.end():].strip()

        # If user wrote 'https://.../serena-palace.html;Category;bg' with NO space before ';',
        # separate ';' only when it appears AFTER '.html' (outside query params or after clean path)
        if "?" not in raw_url_part and ";" in raw_url_part:
            url_segs = raw_url_part.split(";")
            raw_url_part = url_segs[0].strip()
            rest = ";" + ";".join(url_segs[1:]) + (" " + rest if rest else "")

        url_clean = raw_url_part.strip().rstrip(";,")
        canonical_url = canonicalize_direct_url(url_clean)

        category = "Direct URL"
        cc = None
        if rest:
            rest_clean = rest.lstrip(";, ").strip()
            if rest_clean:
                delim = ";" if ";" in rest_clean else ","
                parts = [p.strip() for p in rest_clean.split(delim)]
                if parts and parts[0]:
                    category = parts[0]
                if len(parts) > 1 and parts[1]:
                    cc = parts[1].lower()[:2]

        # Extract human-readable label from URL slug (Booking.com /hotel/cc/slug OR Google Maps /maps/place/Name)
        from urllib.parse import parse_qs, unquote, unquote_plus, urlencode, urlparse, urlunparse
        slug_match = re.search(r"/hotel/([a-z]{2})/([^/.]+)", canonical_url.lower())
        gmaps_match = re.search(r"/maps/(?:place|search)/([^/?]+)", canonical_url, re.IGNORECASE)
        if slug_match:
            cc = cc or slug_match.group(1)
            label = slug_match.group(2).replace("-", " ").title()
        elif gmaps_match:
            label = unquote(gmaps_match.group(1)).replace("+", " ").strip()
        else:
            qs_u = parse_qs(urlparse(canonical_url).query)
            label = unquote_plus(qs_u["q"][0]).strip() if qs_u.get("q") else "Direct URL"

        return {
            "name": label,
            "category": category,
            "country_code": cc,
            "is_direct_url": True,
            "url": canonical_url,
        }

    # Standard city / municipality / province / country line
    delim = ";" if ";" in ln else ","
    parts = [p.strip() for p in ln.split(delim)]
    name = parts[0]
    if not name:
        return None
    category = parts[1] if len(parts) > 1 and parts[1] else "Default"
    cc = parts[2].lower() if len(parts) > 2 and parts[2] else None
    return {
        "name": name,
        "category": category,
        "country_code": cc,
        "is_direct_url": False,
        "url": None,
    }


_PROPERTY_STOPWORDS = {
    "hotel", "hoteli", "motel", "semeen", "semeini", "family", "apart",
    "aparthotel", "villa", "vila", "guest", "house", "kashta", "za", "gosti",
    "resort", "spa", "complex", "kompleks", "studio", "apartment", "apartament",
    "hostel", "boutique", "butik", "boutik", "rooms", "stai", "suites", "suite",
    "the", "and", "of", "in", "by", "at", "na", "v", "s", "i", "ot", "do",
    "star", "stars", "zvezdi", "b", "bnb", "bed", "breakfast",
}


def _phonetic_latin(text: str) -> str:
    """Normalize Bulgarian/English text into a phonetic Latin form for cross-script hotel matching."""
    s = bg_to_latin(text)
    if not s:
        return ""
    s = re.sub(r"que\b", "k", s)
    s = s.replace("qu", "kv")
    s = s.replace("x", "ks")
    s = s.replace("ph", "f")
    s = s.replace("ck", "k")
    s = re.sub(r"c(?=[eiy])", "s", s)
    s = s.replace("c", "k")
    s = s.replace("y", "i").replace("w", "v")
    words = []
    for w in s.split():
        if len(w) >= 4 and w.endswith("e"):
            w = w[:-1]
        w = re.sub(r"(.)\1+", r"\1", w)
        if w:
            words.append(w)
    return " ".join(words)


def _best_token_sim(qt: str, cand_tokens: List[str]) -> float:
    if not qt or not cand_tokens:
        return 0.0
    best = 0.0
    for ct in cand_tokens:
        if not ct:
            continue
        if qt == ct:
            return 1.0
        if len(qt) >= 4 and len(ct) >= 4 and (qt in ct or ct in qt):
            best = max(best, 0.94)
            continue
        ratio = difflib.SequenceMatcher(None, qt, ct).ratio()
        if ratio >= 0.72:
            best = max(best, ratio)
    return best


_GEO_PHONETIC_TOKENS: Optional[Set[str]] = None


def _get_geo_phonetic_tokens() -> Set[str]:
    """Return cached phonetic Latin forms of known country/city/resort aliases."""
    global _GEO_PHONETIC_TOKENS
    if _GEO_PHONETIC_TOKENS is None:
        toks: Set[str] = set()
        for cname in COUNTRY_NAME_TO_CODE:
            p = _phonetic_latin(cname)
            if p:
                toks.add(p)
        for grp in _ALIAS_GROUPS:
            for alias in grp:
                p = _phonetic_latin(alias)
                if p:
                    toks.add(p)
        _GEO_PHONETIC_TOKENS = toks
    return _GEO_PHONETIC_TOKENS


def _is_geo_query_token(tok: str, addr_tokens: List[str]) -> bool:
    """Return True if a phonetic query token represents a geographic place (city/province/country)."""
    if not tok:
        return False
    if addr_tokens and _best_token_sim(tok, addr_tokens) >= 0.85:
        return True
    if tok in _get_geo_phonetic_tokens():
        return True
    if infer_country_code(tok) is not None:
        return True
    return False


def score_property_name_match(
    query: str,
    title_text: str,
    url_text: str = "",
    address_text: str = "",
) -> float:
    """Score how closely a search-result card matches a named accommodation query (0.0 to 1.0).

    Bridges Bulgarian Cyrillic and English spellings (e.g., 'Хотел Луксор Бургас' <-> 'Hotel Luxor',
    'Хотел Аква' <-> 'Aqua Hotel', 'Сирена Палас' <-> 'Sirena Palace'), evaluates title_text
    separately from URL slugs (preventing false 1.0 matches on city suffixes like '-burgas.html'),
    and rewards title precision so exact names outrank partial matches.
    """
    q_words = [w for w in _phonetic_latin(query).split() if len(w) >= 2]
    if not q_words:
        return 0.0
    norm_sw = {_phonetic_latin(sw) for sw in _PROPERTY_STOPWORDS}
    distinct = [w for w in q_words if w not in norm_sw]
    if not distinct:
        distinct = q_words

    # Extract URL slug text (Booking /hotel/bg/slug.html or Google Maps /maps/place/Name/)
    slug_raw = ""
    if url_text:
        m_bk = re.search(r"/hotel/[a-z]{2}/([^/.?]+)", url_text.lower())
        m_gm = re.search(r"/maps/place/([^/?@]+)", url_text, re.IGNORECASE)
        if m_bk:
            slug_raw = m_bk.group(1).replace("-", " ")
        elif m_gm:
            slug_raw = unquote_plus(m_gm.group(1)).replace("+", " ")

    raw_title_tokens = [w for w in _phonetic_latin(title_text).split() if len(w) >= 2]
    slug_tokens = [w for w in _phonetic_latin(slug_raw).split() if len(w) >= 2]
    addr_tokens = [w for w in _phonetic_latin(address_text).split() if len(w) >= 2]

    # Use title_text as primary identity signal; fall back to URL slug only when title_text is absent.
    title_tokens = raw_title_tokens if raw_title_tokens else slug_tokens
    support_tokens = addr_tokens + (slug_tokens if raw_title_tokens else [])
    all_tokens = title_tokens + support_tokens

    if not all_tokens:
        return 0.0

    title_scores = [_best_token_sim(qt, title_tokens) for qt in distinct]
    support_scores = [_best_token_sim(qt, support_tokens) for qt in distinct]
    all_scores = [max(t_sc, s_sc) for t_sc, s_sc in zip(title_scores, support_scores)]

    # Tokens that only match address (city qualifiers) vs tokens that must match the property title
    non_addr_only = [
        t_sc for t_sc, qt in zip(title_scores, distinct)
        if not (t_sc == 0.0 and _best_token_sim(qt, addr_tokens) >= 0.85)
    ]
    if non_addr_only:
        name_score = sum(non_addr_only) / len(non_addr_only)
    else:
        name_score = 0.0

    coverage_score = sum(all_scores) / len(all_scores)

    # Title precision: reward exact property titles over titles with extra distinctive words
    title_distinct = [w for w in title_tokens if w not in norm_sw] or title_tokens
    if title_distinct and name_score > 0.0:
        prec_scores = [_best_token_sim(tt, distinct) for tt in title_distinct]
        precision_score = sum(prec_scores) / len(prec_scores)
    else:
        precision_score = 0.0

    base_score = 0.65 * name_score + 0.20 * coverage_score + 0.15 * precision_score

    # Guard for geographic-name-only queries (e.g. 'Хотел Бургас', 'Хотел България', 'Хотел София'):
    # When every distinctive query word is a geographic/city/country name, any extra unmatched
    # distinctive word in the candidate's title (e.g. 'Marina', 'Beach', 'Aqua', 'Balkan') signals
    # a DIFFERENT hotel in that city/country rather than the exact queried property.
    if title_distinct and name_score > 0.0:
        if all(_is_geo_query_token(qt, addr_tokens) for qt in distinct):
            extra_title_tokens = [
                tt for tt in title_distinct
                if _best_token_sim(tt, distinct) < 0.72
            ]
            if extra_title_tokens:
                base_score *= 0.35

    return round(base_score, 4)
_CYRILLIC_CHAR_RE = re.compile(r"[А-Яа-яЁё]")

COUNTRY_CODE_TO_EN = {
    "bg": "Bulgaria",
    "gr": "Greece",
    "ro": "Romania",
    "tr": "Turkey",
    "rs": "Serbia",
    "mk": "North Macedonia",
    "de": "Germany",
    "at": "Austria",
    "it": "Italy",
    "es": "Spain",
    "fr": "France",
    "pl": "Poland",
    "hr": "Croatia",
    "cz": "Czechia",
    "hu": "Hungary",
    "nl": "Netherlands",
    "be": "Belgium",
    "pt": "Portugal",
    "ch": "Switzerland",
    "gb": "United Kingdom",
}


def infer_property_search_country_code(
    query: str,
    explicit_code: Optional[str] = None,
) -> Optional[str]:
    """Infer target ISO-2 country code for Property Name Search to prevent foreign homonyms.

    Priority:
      1. Explicit country code from user scope (e.g. ';bg' or ';de').
      2. Trailing comma-separated location qualifiers (e.g. 'Hotel Burgas, Germany' -> 'de',
         'Hotel Italia, Burgas' -> 'bg').
      3. Direct full-query match via infer_country_code().
      4. Bulgarian Cyrillic queries: detect explicit trailing country mentions (e.g.
         'Хотел Бургас Германия' -> 'de') when preceded by a non-stopword token; otherwise
         default to 'bg' so Bulgarian queries never match foreign hotels like '/hotel/de/burgas.html'.
    """
    if explicit_code and str(explicit_code).strip():
        return str(explicit_code).strip().lower()[:2]

    raw = (query or "").strip()
    if not raw:
        return None

    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if len(parts) >= 2:
        for seg in reversed(parts[1:]):
            seg_cc = infer_country_code(seg)
            if seg_cc:
                return seg_cc
        if not _CYRILLIC_CHAR_RE.search(raw):
            return None

    direct_cc = infer_country_code(raw)
    if direct_cc:
        return direct_cc

    if _CYRILLIC_CHAR_RE.search(raw):
        norm_words = bg_to_latin(raw).split()
        norm_sw = {bg_to_latin(sw) for sw in _PROPERTY_STOPWORDS}
        for n_tok in (2, 1):
            if len(norm_words) >= n_tok + 1:
                tail = " ".join(norm_words[-n_tok:])
                prev_word = norm_words[-(n_tok + 1)]
                if tail in COUNTRY_NAME_TO_CODE and prev_word not in norm_sw:
                    return COUNTRY_NAME_TO_CODE[tail]
        return "bg"

    return None
