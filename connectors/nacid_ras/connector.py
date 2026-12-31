"""Official Bulgarian NACID Register of Academic Staff (RAS) connector for ScienceExtreme (Platform #10).

Zero-browser HTTPS JSON REST API client and metadata quality auditor (v2.1) for:
  https://ras.nacid.bg/api/reg/Nomenclatures/Person/ResearchArea
  https://ras.nacid.bg/api/reg/Public/Search/Filtered
  https://ras.nacid.bg/api/reg/Public/PersonPreview/{lot_id}

Features:
  - Uses OS certificate store via optional `truststore` (with `certifi` / stdlib SSL fallback)
  - Polite single-threaded pagination with randomized jitter and Pause/Resume/Stop support
  - Externalized target research areas (`config/nacid_areas.json`), defaulting to 6 fields:
    3.9. Tourism, 4.4. Earth Sciences, 3.8. Economics, 3.7. Administration and Management,
    5.5. Transport, Shipping and Aviation, and 5.1. Mechanical Engineering (plus dynamic RAS lookup)
  - Verified v2.1 parser:
      * ISSN / ISBN-10 / ISBN-13 / DOI extraction & modulo-11 / modulo-10 checksum validation
      * Glued label capture (e.g., ISSN1314-0930) and concatenated ISBN-13 splitting
      * Corpus-confirmed bare-ISSN filter (blocks page-range and year-span false positives while
        preserving genuine close-range ISSNs like 1310-1331)
      * Structural & semantic audit flags including FLAG_INVALID_YEAR and FLAG_MISSING_PUB_TYPE
      * Deduplicated Catalog_Venues for researcher journal discovery
  - GDPR Art. 5(1)(c) privacy-by-design: personal names, emails, phones, and UINs are never
    stored in output tables; researcher profiles are keyed exclusively by deterministic Profile_Hash.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import random
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple

import pandas as pd

from connectors.base_connector import BaseConnector


ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
DASHES_RE = re.compile(r"[\u2010-\u2015\u2212\u00ad]")
WS_RE = re.compile(r"\s+")

# Valid scientific database / indexing keywords expected in `publicationIndex`
VALID_INDEX_KEYWORDS = (
    "scopus", "web of science", "wos", "clarivate", "thomson", "scie", "ssci",
    "esci", "ahci", "cpci", "pubmed", "medline", "ebsco", "proquest", "ceeol",
    "doaj", "erih", "repec", "zbmath", "mathscinet", "ieee", "springer",
    "elsevier", "emerald", "wiley", "taylor", "sage", "scielo", "cab", "agris",
    "inspec", "crossref", "google scholar", "нрс", "nrs", "нацид", "nacid",
    "рефериран", "индексиран", "sjr", "impact factor", "sjif", "global if",
    "q1", "q2", "q3", "q4", "ринц", "rsci", "ref", "dblp", "eric", "acm",
    "zentralblatt", "index copernicus", "dimensions", "orcid", "ulrich",
    "sherpa", "openaire", "zenodo", "ideas", "econlit", "abi/inform", "jcr",
    "snip", "ssrn", "worldcat", "base", "road", "elibrary",
)

# Common typos / truncations in `publicationIndex`
DB_TYPO_MAP = {
    "ebsko": "EBSCO",
    "skopus": "Scopus",
    "scopos": "Scopus",
    "web of scince": "Web of Science",
    "indexed in go": "Google Scholar (truncated)",
}

# Broad labeled identifier pattern:
# Uses (?![a-zA-Zа-яА-Я]) so glued forms like ISSN1314-0930 are captured directly.
ID_TOKEN_RE = re.compile(
    r"(?i)(?P<prefix>(?<![a-zA-Zа-яА-Я])[eеpп]?\s*(?:ISSNN|ISSN|ISNN|ISBN|IBSN)(?![a-zA-Zа-яА-Я])"
    r"(?:\s*(?:\([^)]{1,25}\)|(?:10|13)(?=\s*[:\-–—])|print(?:\s+edition)?|"
    r"online(?:\s+edition)?|electronic(?:\s+edition)?|печатно|онлайн|[eе]ISBN|[eе]ISSN))*"
    r"\s*[:\-–—]?\s*)"
    r"(?P<val>\d(?:[\d\-–—]|(?<=[-\d])\s(?=[-–—])|(?<=[\-\s])\s(?=\d)|"
    r"\s(?=[XxХх](?![a-zA-Zа-яА-Я]))){4,38}[\dXxХх])"
)

DOI_RE = re.compile(
    r"(?i)\b(?:doi\s*[:\s]?\s*|https?://(?:dx\.)?doi\.org/)(10\.\d{4,9}/[^\s,;]+)"
)

# Bare ISSN pattern: must not be glued to letters/digits on the left (blocks EGU2013-2050)
BARE_ISSN_RE = re.compile(r"(?<![a-zA-Zа-яА-Я0-9])(\d{4})-(\d{3}[\dXxХх])(?!\d)")

BARE_PAGE_PREFIX_RE = re.compile(
    r"(?i)(?:(?<![a-zA-Zа-яА-Я])(?:p|pp|page|pages|с|стр|сс|vol|volume|no|nr|issue|том|т|бр|кн|№)\s*[:.,]?\s*)$"
)
BARE_PAGE_SUFFIX_RE = re.compile(
    r"(?i)^\s*(?:pp?\.?|стр\.?|с\.|pages)\b"
)
BARE_EDITION_TAG_RE = re.compile(
    r"(?i)^\s*\((?:print|online|electronic|печатно|онлайн|електронно|p|e)\)"
)

LEADING_VENUE_NOISE_RE = re.compile(
    r"^(?:\s*//\s*|\s*(?:19|20)\d{2}\s*[.,:;/-]*\s*|\s*[Вв]\s*:\s*|"
    r"\s*(?:сп|Сп|списание|Списание)\.?\s+)+"
)

PUBLISHER_RE = re.compile(
    r"(?i)(?:(?<![а-яА-Яa-zA-Z])(?:Унив(?:ерситетско)?\.?\s+изд(?:ателство|\.)|"
    r"УИ\b|Акад(?:емично)?\.?\s+изд(?:ателство|\.)|"
    r"Изд(?:ателство|\.)(?:\s+къща|\s+к-с)?|Publisher)\s*[:\-–—]?\s*)"
    r"(?P<pub>(?:[„\"«][^„\"”»]{2,80}[”\"»]|[^,;\n]{2,80}))"
)


def _build_ssl_context(verify_ssl: bool = True) -> ssl.SSLContext:
    """Create SSL context preferring OS truststore (for Bulgarian gov chains), then certifi, then stdlib."""
    if not verify_ssl:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    try:
        import truststore  # type: ignore[import-not-found]
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:
        pass
    try:
        import certifi
        cafile = certifi.where()
        if cafile and Path(cafile).exists():
            return ssl.create_default_context(cafile=cafile)
    except Exception:
        pass
    return ssl.create_default_context()


def _resolve_areas_config_path() -> Path:
    """Resolve config/nacid_areas.json preferring external override next to ScienceExtreme.exe."""
    exe_side = Path(sys.executable).parent / "config" / "nacid_areas.json"
    if getattr(sys, "frozen", False) and exe_side.exists():
        return exe_side
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        bundled = Path(sys._MEIPASS) / "config" / "nacid_areas.json"
        if bundled.exists():
            return bundled
    return Path(__file__).resolve().parent.parent.parent / "config" / "nacid_areas.json"


# ---------------------------------------------------------------------------
# Checksum & Identifier Cleaning Utilities (verified v2.1)
# ---------------------------------------------------------------------------
def is_valid_issn(issn: str) -> bool:
    clean = str(issn or "").replace("-", "").upper()
    if len(clean) != 8 or not clean[:7].isdigit() or clean[7] not in "0123456789X":
        return False
    total = sum((8 - i) * int(clean[i]) for i in range(7))
    check = 10 if clean[7] == "X" else int(clean[7])
    return (total + check) % 11 == 0


def is_valid_isbn10(isbn: str) -> bool:
    clean = re.sub(r"[^0-9X]", "", str(isbn or "").upper())
    if len(clean) != 10 or not clean[:9].isdigit():
        return False
    total = sum((10 - i) * int(clean[i]) for i in range(9))
    check = 10 if clean[9] == "X" else int(clean[9])
    return (total + check) % 11 == 0


def is_valid_isbn13(isbn: str) -> bool:
    clean = re.sub(r"[^0-9]", "", str(isbn or ""))
    if len(clean) != 13:
        return False
    total = sum(int(ch) * (1 if i % 2 == 0 else 3) for i, ch in enumerate(clean[:12]))
    expected = (10 - (total % 10)) % 10
    return expected == int(clean[12])


def is_valid_year(year: Any, max_valid_year: Optional[int] = None) -> bool:
    if year is None or str(year).strip() == "":
        return False
    try:
        y = int(float(str(year).strip()))
    except (ValueError, TypeError):
        return False
    upper = max_valid_year if max_valid_year is not None else (datetime.now().year + 1)
    return 1900 <= y <= upper


def normalize_text(text: Optional[str]) -> str:
    if not text:
        return ""
    s = DASHES_RE.sub("-", str(text))
    s = WS_RE.sub(" ", s).strip()
    return s


def excel_safe(val: Any) -> Any:
    if isinstance(val, str):
        return ILLEGAL_XML_RE.sub("", val)
    return val


def anonymize_lot_id(lot_id: int) -> str:
    """Deterministic GDPR-safe profile pseudonym (no personal names or UINs)."""
    return hashlib.sha256(f"NACID_RAS_LOT_{int(lot_id)}".encode("utf-8")).hexdigest()[:12]


def clean_venue_name(venue_source: str) -> str:
    v = normalize_text(venue_source)
    v = re.sub(r"(?i)\b[eеpп]?\s*(?:ISSNN|ISSN|ISNN|ISBN|IBSN)(?![a-zA-Zа-яА-Я]).*$", "", v)
    v = re.sub(r"(?i)\b(?:doi\s*[:\s]?|https?://\S+).*$", "", v)
    v = re.sub(
        r"(?i)(?:,\s*|\s+)(?:vol\.?|volume|том|т\.|бр\.?|issue|no\.?|№|кн\.?|"
        r"pp\.?|pages\s*:|стр\.?|с\.|сс\.)\s*[\dIVXLCDM\-–—]+.*$",
        "",
        v,
    )
    v = LEADING_VENUE_NOISE_RE.sub("", v)
    v = v.strip(" ,.;:-–—\"'„“”«»/")
    if len(v) > 160:
        v = v[:160].rstrip(" ,.;:")
    return v


def extract_publisher_name(edition_raw: str) -> str:
    if not edition_raw:
        return ""
    m = PUBLISHER_RE.search(edition_raw)
    if not m:
        return ""
    pub = m.group("pub").strip(" ,.;:-–—\"'„“”«»")
    pub = re.sub(
        r"(?i)^(?:Унив(?:ерситетско)?\.?\s+изд(?:ателство|\.)|Акад(?:емично)?\.?\s+изд(?:ателство|\.)|на)\s+",
        "",
        pub,
    ).strip(" ,.;:-–—\"'„“”«»")
    pub = re.sub(r"\s*,?\s*(?:19|20)\d{2}\b.*$", "", pub).strip(" ,.;:-–—\"'„“”«»")
    pub = re.sub(r"(?i)\s*(?:стр\.?|с\.|pp\.?|pages|ISBN|ISSN).*$", "", pub).strip(" ,.;:-–—\"'„“”«»")
    if len(pub) < 3 or pub.lower() in ("на", "от", "за"):
        return ""
    return pub


def collect_known_labeled_issns(
    profiles: List[Tuple[int, List[str], Dict[str, Any]]],
    nrs_lookup: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Set[str]:
    """Pre-pass: collect all valid 8-digit ISSNs explicitly labeled in the corpus or NRS."""
    known: Set[str] = set()
    if nrs_lookup:
        for key in nrs_lookup:
            if re.match(r"^\d{4}-\d{3}[\dX]$", key):
                known.add(key)

    for _, _, profile in profiles:
        for pub in profile.get("publications") or []:
            for field in (pub.get("edition") or "", pub.get("publicationIndex") or ""):
                if not field:
                    continue
                for m in ID_TOKEN_RE.finditer(field):
                    compact = (
                        re.sub(r"[^0-9XxХх]", "", m.group("val"))
                        .replace("Х", "X")
                        .replace("х", "X")
                        .upper()
                    )
                    if len(compact) == 8:
                        fmt = f"{compact[:4]}-{compact[4:]}"
                        if is_valid_issn(fmt):
                            known.add(fmt)
    return known


def extract_and_audit_identifiers(
    edition_raw: str,
    index_raw: str,
    pub_code: str,
    pub_name: str,
    year: Any,
    nrs_pub_id: Any,
    known_labeled_issns: Optional[Set[str]] = None,
    nrs_lookup: Optional[Dict[str, Dict[str, Any]]] = None,
    max_valid_year: Optional[int] = None,
) -> Dict[str, Any]:
    """Extract, clean, and validate ISSN/ISBN/DOI and produce audit flags & corrections."""
    corrections: List[str] = []
    flags: List[str] = []
    known_set = known_labeled_issns or set()

    combined_sources = [("edition", edition_raw or ""), ("publicationIndex", index_raw or "")]
    issns_clean: List[str] = []
    issns_valid: List[str] = []
    isbns_clean: List[str] = []
    isbns_valid: List[str] = []
    dois_clean: List[str] = []

    for src_name, raw_text in combined_sources:
        if not raw_text:
            continue

        # 1. DOI extraction
        for dm in DOI_RE.finditer(raw_text):
            d = dm.group(1).rstrip(".,;)")
            if d not in dois_clean:
                dois_clean.append(d)

        # 2. Labeled ISSN / ISBN extraction
        for m in ID_TOKEN_RE.finditer(raw_text):
            prefix = m.group("prefix")
            val_raw = m.group("val").strip()
            pref_up = prefix.upper()
            declared_issn = ("ISSN" in pref_up) or ("ISNN" in pref_up)
            declared_isbn = ("ISBN" in pref_up) or ("IBSN" in pref_up)

            if "ISNN" in pref_up or "ISSNN" in pref_up:
                flags.append("FLAG_TYPO_ISNN")
                corrections.append("FIX_ISNN_TO_ISSN")
            if "IBSN" in pref_up:
                flags.append("FLAG_TYPO_ISBN")
                corrections.append("FIX_IBSN_TO_ISBN")
            if re.search(r"[еЕпП]", prefix.split("(")[0]) or re.search(r"[Хх]", val_raw):
                flags.append("FLAG_CYRILLIC_IN_ID")
                corrections.append("FIX_CYRILLIC_TO_LATIN")
            if src_name == "publicationIndex":
                flags.append("FLAG_ID_IN_INDEX_COLUMN")
                corrections.append("RECOVERED_ID_FROM_INDEX_COL")

            compact = (
                re.sub(r"[^0-9XxХх]", "", val_raw)
                .replace("Х", "X")
                .replace("х", "X")
                .upper()
            )

            if len(compact) == 26 and compact.startswith(("978", "979")) and compact[13:16] in ("978", "979"):
                candidates = [compact[:13], compact[13:]]
                flags.append("FLAG_CONCATENATED_IDS")
                corrections.append("SPLIT_CONCATENATED_ISBN13")
            else:
                candidates = [compact]

            for cand in candidates:
                if len(cand) == 8:
                    if declared_isbn and not declared_issn:
                        flags.append("FLAG_SWAPPED_ISSN_ISBN_LABEL")
                        corrections.append("RECLASSIFIED_ISBN_LABEL_TO_ISSN")
                    if " " in val_raw or "-" not in DASHES_RE.sub("-", val_raw):
                        flags.append("FLAG_BAD_ID_FORMAT")
                        corrections.append("FIX_ISSN_HYPHEN_SPACING")
                    fmt = f"{cand[:4]}-{cand[4:]}"
                    if fmt not in issns_clean:
                        issns_clean.append(fmt)
                    if is_valid_issn(fmt):
                        if fmt not in issns_valid:
                            issns_valid.append(fmt)
                    else:
                        flags.append("FLAG_INVALID_ISSN_CHECKSUM")

                elif len(cand) == 13:
                    if declared_issn and not declared_isbn:
                        flags.append("FLAG_SWAPPED_ISSN_ISBN_LABEL")
                        corrections.append("RECLASSIFIED_ISSN_LABEL_TO_ISBN")
                    if " " in val_raw:
                        flags.append("FLAG_BAD_ID_FORMAT")
                        corrections.append("FIX_ISBN_SPACING")
                    if cand not in isbns_clean:
                        isbns_clean.append(cand)
                    if is_valid_isbn13(cand):
                        if cand not in isbns_valid:
                            isbns_valid.append(cand)
                    else:
                        flags.append("FLAG_INVALID_ISBN_CHECKSUM")

                elif len(cand) == 10:
                    if declared_issn and not declared_isbn:
                        flags.append("FLAG_SWAPPED_ISSN_ISBN_LABEL")
                        corrections.append("RECLASSIFIED_ISSN_LABEL_TO_ISBN")
                    if " " in val_raw:
                        flags.append("FLAG_BAD_ID_FORMAT")
                        corrections.append("FIX_ISBN_SPACING")
                    if cand not in isbns_clean:
                        isbns_clean.append(cand)
                    if is_valid_isbn10(cand):
                        if cand not in isbns_valid:
                            isbns_valid.append(cand)
                    else:
                        flags.append("FLAG_INVALID_ISBN_CHECKSUM")

                else:
                    flags.append("FLAG_MALFORMED_ID_LENGTH")
                    if declared_issn and not declared_isbn:
                        if cand not in issns_clean:
                            issns_clean.append(cand)
                    else:
                        if cand not in isbns_clean:
                            isbns_clean.append(cand)

        # 3. Fallback: Bare 8-digit ISSN with strict page-range / year-span protection (v2.1)
        norm_for_bare = DASHES_RE.sub("-", raw_text)
        for bm in BARE_ISSN_RE.finditer(norm_for_bare):
            p1, p2 = bm.group(1), bm.group(2).replace("Х", "X").replace("х", "X").upper()
            fmt = f"{p1}-{p2}"
            if fmt in issns_clean or not is_valid_issn(fmt):
                continue

            start, end = bm.span()
            before_short = norm_for_bare[max(0, start - 2):start]
            after_short = norm_for_bare[end:min(len(norm_for_bare), end + 2)]
            if re.search(r"\d-?$", before_short) or re.search(r"^-?\d", after_short):
                continue

            before_ctx = norm_for_bare[max(0, start - 16):start]
            after_ctx = norm_for_bare[end:min(len(norm_for_bare), end + 20)]
            if BARE_PAGE_PREFIX_RE.search(before_ctx) or BARE_PAGE_SUFFIX_RE.search(after_ctx):
                continue

            has_edition_tag = bool(BARE_EDITION_TAG_RE.search(after_ctx))
            is_corpus_known = fmt in known_set

            if p1.isdigit() and p2.isdigit():
                n1, n2 = int(p1), int(p2)
                diff = n2 - n1
                is_year_span = (1900 <= n1 <= 2099 and 1900 <= n2 <= 2099 and 0 <= diff <= 100)
                is_page_like = (0 < diff <= 80)
                if (is_year_span or is_page_like) and not (is_corpus_known or has_edition_tag):
                    continue

            issns_clean.append(fmt)
            issns_valid.append(fmt)
            corrections.append("RECOVERED_BARE_ISSN")

    # 4. Structural / Semantic Audit Flags
    if not is_valid_year(year, max_valid_year=max_valid_year):
        flags.append("FLAG_INVALID_YEAR")

    if not str(pub_name or "").strip() and not str(pub_code or "").strip():
        flags.append("FLAG_MISSING_PUB_TYPE")

    is_journal_type = (pub_code == "С") or ("списан" in (pub_name or "").lower())
    if is_journal_type and isbns_clean and not issns_clean:
        flags.append("FLAG_ISBN_IN_JOURNAL_CATEGORY")

    if not issns_clean and not isbns_clean:
        if dois_clean:
            flags.append("FLAG_DOI_ONLY_NO_ISSN_ISBN")
        else:
            flags.append("FLAG_NO_IDENTIFIER")

    if nrs_pub_id is None:
        flags.append("FLAG_MISSING_NRS_LINK")

    # 5. Audit `publicationIndex` column
    idx_clean = normalize_text(index_raw).strip(" ,;.")
    index_claim_clean = ""
    if idx_clean:
        idx_low = idx_clean.lower()
        if idx_low in DB_TYPO_MAP:
            flags.append("FLAG_TYPO_DATABASE_NAME")
            corrections.append(f"FIX_DB_NAME_TO_{DB_TYPO_MAP[idx_low].split()[0].upper()}")
            index_claim_clean = DB_TYPO_MAP[idx_low]
        elif idx_low.startswith("http://") or idx_low.startswith("https://"):
            flags.append("FLAG_URL_IN_INDEX_COLUMN")
        elif any(kw in idx_low for kw in VALID_INDEX_KEYWORDS):
            index_claim_clean = idx_clean
        else:
            flags.append("FLAG_SHIFTED_INDEX_COLUMN")

    # Known spoof publisher prefix check
    ed_low = (edition_raw or "").lower()
    if "cambridge university press" in ed_low and any(b.startswith("9780875") for b in isbns_clean):
        flags.append("FLAG_KNOWN_SPOOF_PREFIX")

    # 6. Venue & Publisher extraction
    venue_source = normalize_text(edition_raw)
    if (
        idx_clean
        and "FLAG_SHIFTED_INDEX_COLUMN" in flags
        and len(venue_source) < 45
        and re.search(r"(?i)is[sn]{2}", venue_source)
    ):
        venue_source = idx_clean
        corrections.append("RECOVERED_VENUE_FROM_INDEX_COL")

    venue_clean = clean_venue_name(venue_source)
    publisher_clean = extract_publisher_name(edition_raw or "")

    # 7. Optional NRS Cross-Check
    in_nrs = "NOT_CHECKED"
    nrs_title = ""
    if nrs_lookup is not None:
        matched_nrs = None
        for code in issns_valid + isbns_valid:
            if code in nrs_lookup:
                matched_nrs = nrs_lookup[code]
                break
        if matched_nrs:
            in_nrs = "INACTIVE" if matched_nrs.get("active") is False else "YES"
            nrs_title = str(matched_nrs.get("title") or "")
        else:
            in_nrs = "NO"

    flags_unique = list(dict.fromkeys(flags))
    corr_unique = list(dict.fromkeys(corrections))

    primary_id = ""
    if issns_valid:
        primary_id = f"ISSN:{issns_valid[0]}"
    elif isbns_valid:
        primary_id = f"ISBN:{isbns_valid[0]}"
    elif dois_clean:
        primary_id = f"DOI:{dois_clean[0]}"
    elif issns_clean:
        primary_id = f"ISSN_INVALID:{issns_clean[0]}"
    elif isbns_clean:
        primary_id = f"ISBN_INVALID:{isbns_clean[0]}"

    non_nrs_flags = [f for f in flags_unique if f != "FLAG_MISSING_NRS_LINK"]

    return {
        "Primary_ID": primary_id,
        "ISSN_Clean": "; ".join(issns_clean),
        "ISSN_Valid": "; ".join(issns_valid),
        "ISBN_Clean": "; ".join(isbns_clean),
        "ISBN_Valid": "; ".join(isbns_valid),
        "DOI_Clean": "; ".join(dois_clean),
        "Venue_Clean": venue_clean,
        "Publisher_Extracted": publisher_clean,
        "Index_Claim_Clean": index_claim_clean,
        "In_NRS": in_nrs,
        "NRS_Official_Title": nrs_title,
        "Corrections_Applied": "; ".join(corr_unique),
        "Audit_Flags": "; ".join(flags_unique),
        "Has_Any_Error": 1 if non_nrs_flags else 0,
    }


def extract_mni_map(profile: Dict[str, Any]) -> Dict[int, Tuple[str, Optional[float]]]:
    """Map publicationInitialPartId -> (MNI indicator label, score) from degrees & ranks."""
    mni_map: Dict[int, Tuple[str, Optional[float]]] = {}
    for section, group_key, pub_key in (
        ("academicDegrees", "academicDegreeIndicatorGroupNames", "academicDegreeIndicatorPublications"),
        ("academicRanks", "academicRankIndicatorGroupNames", "academicRankIndicatorPublications"),
    ):
        for entry in profile.get(section) or []:
            for grp in entry.get(group_key) or []:
                ind_type = grp.get("scientificIndicatorType") or {}
                grp_letter = ind_type.get("indicatorGroup") or ""
                ind_name = ind_type.get("name") or ""
                label = f"{grp_letter}: {ind_name}".strip(": ")
                for pub_link in grp.get(pub_key) or []:
                    init_id = pub_link.get("publicationInitialPartId")
                    if init_id is not None:
                        mni_map[int(init_id)] = (label, pub_link.get("score"))
    return mni_map


def extract_profile_context(profile: Dict[str, Any], search_areas: List[str]) -> Tuple[str, str, str]:
    """Return (Research_Areas_Codes, Research_Areas_Names, Institutions) strictly without PII."""
    codes: List[str] = list(search_areas)
    names: List[str] = []
    institutions: List[str] = []

    for section in ("academicRanks", "academicDegrees"):
        for entry in profile.get(section) or []:
            ra = entry.get("researchArea") or {}
            code = str(ra.get("code") or "").strip()
            name = str(ra.get("name") or "").strip()
            if code and code not in codes:
                codes.append(code)
            if name and name not in names:
                names.append(name)
            inst = (entry.get("institution") or {}).get("name")
            if inst and inst not in institutions:
                institutions.append(str(inst).strip())

    return "; ".join(codes), "; ".join(names), "; ".join(institutions)


def load_nrs_cache(path_str: Optional[str]) -> Optional[Dict[str, Dict[str, Any]]]:
    """Load optional local NRS JSON cache for accurate ISSN/ISBN cross-checking.

    Reads live nested `registerEntryNumbers` (skipping deleted entries and avoiding
    historical predecessor/successor ISSNs embedded in free-text `note` fields), while
    retaining backward compatibility with flat-field NRS JSON caches.
    When duplicate codes exist across active and inactive NRS entries, active entries win.
    """
    if not path_str:
        return None
    p = Path(path_str)
    if not p.exists():
        return None
    raw = json.loads(p.read_text(encoding="utf-8"))
    items = raw if isinstance(raw, list) else (raw.get("result") or raw.get("items") or [])
    lookup: Dict[str, Dict[str, Any]] = {}

    def _register(code: str, entry_meta: Dict[str, Any]) -> None:
        existing = lookup.get(code)
        # Prefer an active NRS record over an inactive one when both share an ISSN/ISBN
        if existing is not None and existing.get("active") is True and entry_meta.get("active") is not True:
            return
        lookup[code] = entry_meta

    for item in items:
        if not isinstance(item, dict):
            continue
        title = normalize_text(item.get("title") or item.get("name") or "")
        is_active: Optional[bool] = None
        for ak in ("activeInNrs", "isActive", "active"):
            if ak in item and isinstance(item[ak], bool):
                is_active = item[ak]
                break
        meta: Dict[str, Any] = {"title": title, "active": is_active, "nrs_id": item.get("id")}

        reg_nums = item.get("registerEntryNumbers")
        if isinstance(reg_nums, list):
            for num_obj in reg_nums:
                if not isinstance(num_obj, dict) or num_obj.get("delete") is True:
                    continue
                raw_num = str(num_obj.get("number") or "").strip()
                if not raw_num:
                    continue
                clean = (
                    re.sub(r"[^0-9XxХх]", "", raw_num)
                    .replace("Х", "X")
                    .replace("х", "X")
                    .upper()
                )
                if num_obj.get("type") == 1 or len(clean) == 8:
                    if len(clean) == 8:
                        fmt = f"{clean[:4]}-{clean[4:]}"
                        if is_valid_issn(fmt):
                            _register(fmt, meta)
                elif len(clean) == 13 and is_valid_isbn13(clean):
                    _register(clean, meta)
                elif len(clean) == 10 and is_valid_isbn10(clean):
                    _register(clean, meta)
            continue

        # Fallback for legacy flat-field NRS JSON fixtures (strictly excludes `note`)
        flat_blob = " ".join(
            str(item.get(k) or "")
            for k in (
                "issn", "issnPrint", "printIssn", "pIssn", "issnOnline", "onlineIssn",
                "eIssn", "eissn", "issns", "isbn", "isbnPrint", "isbnOnline", "isbns",
                "identifiers", "ISSN_Print", "ISSN_Online", "ISSN_All_Valid", "ISBN_All_Valid",
            )
        )
        for m in re.findall(r"(?<![0-9])(\d{4})[\s\-–—]?(\d{3}[\dXxХх])(?![0-9])", flat_blob):
            fmt = f"{m[0]}-{m[1].replace('Х', 'X').replace('х', 'X').upper()}"
            if is_valid_issn(fmt):
                _register(fmt, meta)
        for m in re.findall(r"(?<![0-9])(97[89](?:[\s\-–—]?\d){10})(?![0-9])", flat_blob):
            compact = re.sub(r"[^0-9]", "", m)
            if is_valid_isbn13(compact):
                _register(compact, meta)
        for m in re.findall(r"(?<![0-9])([0-9][0-9\s\-–—]{8,13}[0-9Xx])(?![0-9])", flat_blob):
            compact = re.sub(r"[^0-9Xx]", "", m).upper()
            if len(compact) == 10 and is_valid_isbn10(compact):
                _register(compact, meta)
    return lookup


def load_ras_checkpoint(checkpoint_path: Path) -> Dict[int, Tuple[List[str], Dict[str, Any]]]:
    """Load crash-safe JSONL checkpoint (100% compatible with standalone nacid_ras_audit.py)."""
    completed: Dict[int, Tuple[List[str], Dict[str, Any]]] = {}
    if checkpoint_path.exists():
        with checkpoint_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    completed[int(rec["lotId"])] = (list(rec.get("searchAreas") or []), rec["profile"])
                except Exception:
                    continue
    return completed


def build_nacid_ras_dataframes(
    profiles: List[Tuple[int, List[str], Dict[str, Any]]],
    nrs_lookup: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Build 5 GDPR-safe, SPSS-ready DataFrames from RAS profile records.

    Returns:
        (df_catalog, df_clean, df_raw, df_area_summary, df_flags)
    """
    known_labeled_issns = collect_known_labeled_issns(profiles, nrs_lookup=nrs_lookup)

    raw_rows: List[Dict[str, Any]] = []
    cleaned_rows: List[Dict[str, Any]] = []

    for lot_id, search_areas, profile in profiles:
        p_hash = anonymize_lot_id(lot_id)
        area_codes, _, institutions = extract_profile_context(profile, search_areas)
        primary_area = search_areas[0] if search_areas else (area_codes.split("; ")[0] if area_codes else "")
        mni_map = extract_mni_map(profile)

        pubs = profile.get("publications") or []
        norm_title_counts = Counter(
            normalize_text(p.get("originalTitle") or p.get("title") or "").lower().rstrip(".")
            for p in pubs
            if (p.get("originalTitle") or p.get("title"))
        )

        for pub in pubs:
            orig_title = pub.get("originalTitle") or ""
            edition_raw = pub.get("edition") or ""
            index_raw = pub.get("publicationIndex") or ""
            year = pub.get("year")
            pub_name = pub.get("publicationName") or ""
            pub_code = pub.get("publicationCode") or ""
            nrs_pub_id = pub.get("nrsPublicationId")
            init_part_id = pub.get("publicationInitialPartId")
            coauthors_raw = pub.get("coAuthors") or ""
            has_coauthors = 1 if str(coauthors_raw).strip() else 0

            mni_label, mni_score = ("", None)
            if init_part_id is not None and int(init_part_id) in mni_map:
                mni_label, mni_score = mni_map[int(init_part_id)]

            raw_rows.append({
                "Profile_Hash": p_hash,
                "Primary_Area_Code": primary_area,
                "All_Area_Codes": area_codes,
                "Institutions": institutions,
                "Publication_ID": pub.get("id"),
                "Publication_Code": pub_code,
                "Publication_Type": pub_name,
                "Year": year,
                "Original_Title_RAW": orig_title,
                "Edition_RAW": edition_raw,
                "Publication_Index_RAW": index_raw,
                "NRS_Publication_ID_RAW": nrs_pub_id,
                "Has_CoAuthors": has_coauthors,
                "MNI_Indicator": mni_label,
                "MNI_Score": mni_score,
            })

            audit = extract_and_audit_identifiers(
                edition_raw=edition_raw,
                index_raw=index_raw,
                pub_code=pub_code,
                pub_name=pub_name,
                year=year,
                nrs_pub_id=nrs_pub_id,
                known_labeled_issns=known_labeled_issns,
                nrs_lookup=nrs_lookup,
            )

            norm_title = normalize_text(orig_title).lower().rstrip(".")
            if norm_title and norm_title_counts[norm_title] > 1:
                existing_flags = [f for f in audit["Audit_Flags"].split("; ") if f]
                existing_flags.append("FLAG_DUPLICATE_TITLE_IN_PROFILE")
                audit["Audit_Flags"] = "; ".join(dict.fromkeys(existing_flags))
                audit["Has_Any_Error"] = 1

            cleaned_rows.append({
                "Profile_Hash": p_hash,
                "Primary_Area_Code": primary_area,
                "All_Area_Codes": area_codes,
                "Institutions": institutions,
                "Publication_ID": pub.get("id"),
                "Publication_Code": pub_code,
                "Publication_Type": pub_name,
                "Year": year,
                "Title_Clean": normalize_text(orig_title),
                "Primary_ID": audit["Primary_ID"],
                "ISSN_Clean": audit["ISSN_Clean"],
                "ISSN_Valid": audit["ISSN_Valid"],
                "ISBN_Clean": audit["ISBN_Clean"],
                "ISBN_Valid": audit["ISBN_Valid"],
                "DOI_Clean": audit["DOI_Clean"],
                "Venue_Clean": audit["Venue_Clean"],
                "Publisher_Extracted": audit["Publisher_Extracted"],
                "Index_Claim_Clean": audit["Index_Claim_Clean"],
                "In_NRS": audit["In_NRS"],
                "NRS_Official_Title": audit["NRS_Official_Title"],
                "MNI_Indicator": mni_label,
                "MNI_Score": mni_score,
                "Corrections_Applied": audit["Corrections_Applied"],
                "Audit_Flags": audit["Audit_Flags"],
                "Has_Any_Error": audit["Has_Any_Error"],
            })

    catalog_cols = [
        "Catalog_Key", "Primary_ID", "ISSN_All", "Venue_Sample_Name", "Publisher_Sample",
        "Publication_Types", "Research_Areas", "Records_Count", "Unique_Profiles_Count",
        "Year_Min", "Year_Max", "Index_Claims", "MNI_Recognized_Count", "MNI_Indicators",
        "In_NRS", "NRS_Official_Title", "Records_With_Errors",
    ]

    df_raw = pd.DataFrame(raw_rows)
    df_clean = pd.DataFrame(cleaned_rows)

    if df_clean.empty:
        return (
            pd.DataFrame(columns=catalog_cols),
            df_clean,
            df_raw,
            pd.DataFrame(),
            pd.DataFrame(),
        )

    for num_c in ("Year", "MNI_Score", "Has_Any_Error"):
        if num_c in df_clean.columns:
            df_clean[num_c] = pd.to_numeric(df_clean[num_c], errors="coerce")
    for num_c in ("Year", "MNI_Score", "Has_CoAuthors"):
        if num_c in df_raw.columns:
            df_raw[num_c] = pd.to_numeric(df_raw[num_c], errors="coerce")

    df_clean["_Group_Key"] = df_clean.apply(
        lambda r: r["Primary_ID"] if r["Primary_ID"] else f"TEXT:{str(r['Venue_Clean']).lower()[:80]}",
        axis=1,
    )

    catalog_rows: List[Dict[str, Any]] = []
    for gkey, grp in df_clean.groupby("_Group_Key", sort=False):
        years_valid = [int(float(y)) for y in grp["Year"].dropna() if is_valid_year(y)]
        venue_counts = grp["Venue_Clean"].replace("", pd.NA).dropna().value_counts()
        pub_counts = grp["Publisher_Extracted"].replace("", pd.NA).dropna().value_counts()
        nrs_titles = grp["NRS_Official_Title"].replace("", pd.NA).dropna().value_counts()

        all_issns: List[str] = []
        for s in grp["ISSN_Valid"].dropna():
            for tok in str(s).split("; "):
                if tok and tok not in all_issns:
                    all_issns.append(tok)

        mni_inds = sorted({str(x).strip() for x in grp["MNI_Indicator"].dropna() if str(x).strip()})
        mni_rec_cnt = int(
            ((grp["MNI_Indicator"].fillna("").str.strip() != "") | grp["MNI_Score"].notna()).sum()
        )
        mode_series = grp["Primary_ID"].mode()

        catalog_rows.append({
            "Catalog_Key": gkey,
            "Primary_ID": mode_series.iloc[0] if not mode_series.empty else "",
            "ISSN_All": "; ".join(all_issns),
            "Venue_Sample_Name": venue_counts.index[0] if not venue_counts.empty else "",
            "Publisher_Sample": pub_counts.index[0] if not pub_counts.empty else "",
            "Publication_Types": "; ".join(sorted({str(x) for x in grp["Publication_Type"].dropna() if str(x).strip()})),
            "Research_Areas": "; ".join(sorted({str(x) for x in grp["Primary_Area_Code"].dropna() if str(x).strip()})),
            "Records_Count": int(len(grp)),
            "Unique_Profiles_Count": int(grp["Profile_Hash"].nunique()),
            "Year_Min": min(years_valid) if years_valid else None,
            "Year_Max": max(years_valid) if years_valid else None,
            "Index_Claims": "; ".join(sorted({str(x) for x in grp["Index_Claim_Clean"].dropna() if str(x).strip()})),
            "MNI_Recognized_Count": mni_rec_cnt,
            "MNI_Indicators": "; ".join(mni_inds),
            "In_NRS": (
                "YES" if (grp["In_NRS"] == "YES").any()
                else ("INACTIVE" if (grp["In_NRS"] == "INACTIVE").any()
                      else ("NO" if (grp["In_NRS"] == "NO").any() else "NOT_CHECKED"))
            ),
            "NRS_Official_Title": nrs_titles.index[0] if not nrs_titles.empty else "",
            "Records_With_Errors": int(grp["Has_Any_Error"].fillna(0).sum()),
        })

    df_catalog = (
        pd.DataFrame(catalog_rows, columns=catalog_cols)
        .sort_values(["Records_Count", "Unique_Profiles_Count"], ascending=[False, False])
        .reset_index(drop=True)
    )
    for num_c in ("Records_Count", "Unique_Profiles_Count", "Year_Min", "Year_Max", "MNI_Recognized_Count", "Records_With_Errors"):
        df_catalog[num_c] = pd.to_numeric(df_catalog[num_c], errors="coerce")

    df_clean = df_clean.drop(columns=["_Group_Key"])

    # Audit Summary by Research Area
    area_summary_rows: List[Dict[str, Any]] = []
    for area_code, grp in df_clean.groupby("Primary_Area_Code", sort=True):
        n_pub = int(len(grp))
        flag_counts: Counter = Counter()
        for fl in grp["Audit_Flags"].fillna(""):
            for item in str(fl).split("; "):
                if item:
                    flag_counts[item] += 1
        err_sum = int(grp["Has_Any_Error"].fillna(0).sum())
        area_summary_rows.append({
            "Research_Area": area_code,
            "Profiles_N": int(grp["Profile_Hash"].nunique()),
            "Publications_N": n_pub,
            "With_Valid_ISSN_N": int((grp["ISSN_Valid"].fillna("") != "").sum()),
            "With_Valid_ISBN_N": int((grp["ISBN_Valid"].fillna("") != "").sum()),
            "With_DOI_N": int((grp["DOI_Clean"].fillna("") != "").sum()),
            "Any_Error_N": err_sum,
            "Any_Error_Pct": round(100.0 * err_sum / n_pub, 2) if n_pub else 0.0,
            "Invalid_Year_N": flag_counts["FLAG_INVALID_YEAR"],
            "Missing_Pub_Type_N": flag_counts["FLAG_MISSING_PUB_TYPE"],
            "Typo_ISNN_N": flag_counts["FLAG_TYPO_ISNN"],
            "Cyrillic_In_ID_N": flag_counts["FLAG_CYRILLIC_IN_ID"],
            "Bad_ID_Format_N": flag_counts["FLAG_BAD_ID_FORMAT"],
            "Swapped_ISSN_ISBN_N": flag_counts["FLAG_SWAPPED_ISSN_ISBN_LABEL"],
            "Concatenated_IDs_N": flag_counts["FLAG_CONCATENATED_IDS"],
            "Malformed_ID_Length_N": flag_counts["FLAG_MALFORMED_ID_LENGTH"],
            "Invalid_ISSN_Checksum_N": flag_counts["FLAG_INVALID_ISSN_CHECKSUM"],
            "Invalid_ISBN_Checksum_N": flag_counts["FLAG_INVALID_ISBN_CHECKSUM"],
            "ISBN_In_Journal_Cat_N": flag_counts["FLAG_ISBN_IN_JOURNAL_CATEGORY"],
            "Typo_DB_Name_N": flag_counts["FLAG_TYPO_DATABASE_NAME"],
            "URL_In_Index_Col_N": flag_counts["FLAG_URL_IN_INDEX_COLUMN"],
            "Shifted_Index_Col_N": flag_counts["FLAG_SHIFTED_INDEX_COLUMN"],
            "DOI_Only_No_ISSN_ISBN_N": flag_counts["FLAG_DOI_ONLY_NO_ISSN_ISBN"],
            "No_Identifier_N": flag_counts["FLAG_NO_IDENTIFIER"],
            "Duplicate_Title_In_Profile_N": flag_counts["FLAG_DUPLICATE_TITLE_IN_PROFILE"],
            "Missing_NRS_Link_N": flag_counts["FLAG_MISSING_NRS_LINK"],
            "Known_Spoof_Prefix_N": flag_counts["FLAG_KNOWN_SPOOF_PREFIX"],
        })
    df_area_summary = pd.DataFrame(area_summary_rows)

    all_flags: Counter = Counter()
    for fl in df_clean["Audit_Flags"].fillna(""):
        for item in str(fl).split("; "):
            if item:
                all_flags[item] += 1
    df_flags = pd.DataFrame(
        [
            {
                "Audit_Flag": k,
                "Count": int(v),
                "Share_of_Publications_Pct": round(100.0 * v / len(df_clean), 2),
            }
            for k, v in all_flags.most_common()
        ],
        columns=["Audit_Flag", "Count", "Share_of_Publications_Pct"],
    )

    return df_catalog, df_clean, df_raw, df_area_summary, df_flags


# ---------------------------------------------------------------------------
# NACID RAS BaseConnector Plugin
# ---------------------------------------------------------------------------
class NACIDRASConnector(BaseConnector):
    """Official Bulgarian NACID Register of Academic Staff (RAS) direct HTTPS JSON API connector."""

    platform_id = "nacid_ras"
    platform_name = "NACID RAS (НАЦИД РАС)"
    rating_scale_max = 10.0
    requires_browser = False

    def __init__(self) -> None:
        self.config_path = _resolve_areas_config_path()
        self.areas_config: Dict[str, Any] = json.loads(self.config_path.read_text(encoding="utf-8"))
        api_cfg = self.areas_config.get("api", {})
        self.base_url: str = api_cfg.get("base_url", "https://ras.nacid.bg/api/reg")
        self.areas_url: str = api_cfg.get("areas_url", f"{self.base_url}/Nomenclatures/Person/ResearchArea")
        self.search_url: str = api_cfg.get("search_url", f"{self.base_url}/Public/Search/Filtered")
        self.preview_url_template: str = api_cfg.get(
            "preview_url_template",
            f"{self.base_url}/Public/PersonPreview/{{lot_id}}",
        )
        self.default_area_codes: List[str] = list(
            self.areas_config.get("default_area_codes", ["3.9.", "4.4.", "3.8.", "3.7.", "5.5.", "5.1."])
        )
        self.default_areas: List[Dict[str, Any]] = list(self.areas_config.get("default_areas", []))
        self.fallback_areas_by_code: Dict[str, Dict[str, Any]] = {}
        for item in self.default_areas:
            code = self.normalize_area_code(item.get("code", ""))
            if code and item.get("fallback_id") is not None:
                self.fallback_areas_by_code[code] = {
                    "id": int(item["fallback_id"]),
                    "code": code,
                    "name": item.get("name_bg", ""),
                    "nameAlt": item.get("name_en", ""),
                }

    @staticmethod
    def normalize_area_code(raw: str) -> str:
        s = str(raw or "").strip()
        m = re.match(r"^(\d+\.\d+)\.?$", s)
        return f"{m.group(1)}." if m else s

    def get_capabilities(self) -> Dict[str, Any]:
        return {
            "platform_id": self.platform_id,
            "platform_name": self.platform_name,
            "requires_browser": False,
            "supports_dates": False,
            "supports_reviews": False,
            "default_area_codes": list(self.default_area_codes),
            "datasets": [
                "Catalog_Venues",
                "Cleaned_Publications",
                "Raw_Publications",
                "Audit_Summary_By_Area",
                "Error_Flags_Overview",
            ],
        }

    def get_selectors(self) -> Dict[str, Any]:
        return self.areas_config

    def _build_headers(self) -> Dict[str, str]:
        api_cfg = self.areas_config.get("api", {})
        return {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "bg,en-US;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip",
            "Content-Type": "application/json",
            "Origin": api_cfg.get("origin", "https://ras.nacid.bg"),
            "Referer": api_cfg.get("referer", "https://ras.nacid.bg/dissertations-search"),
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
        }

    def _http_request_json_sync(
        self,
        method: str,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        timeout: int = 60,
        verify_ssl: bool = True,
    ) -> Tuple[int, Any]:
        full_url = f"{url}?{urllib.parse.urlencode(params)}" if params else url
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8") if json_body is not None else None
        req = urllib.request.Request(full_url, data=data, headers=self._build_headers(), method=method.upper())
        ctx = _build_ssl_context(verify_ssl=verify_ssl)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                raw = resp.read()
                enc = (resp.headers.get("Content-Encoding") or "").lower()
                if enc == "gzip" or raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
                return int(resp.status), json.loads(raw.decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            return int(exc.code), None

    async def request_json(
        self,
        method: str,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        timeout: int = 60,
        verify_ssl: bool = True,
        max_retries: int = 5,
        log_fn: Optional[Callable[[str], None]] = None,
        stop_check: Optional[Callable[[], bool]] = None,
    ) -> Any:
        last_err: Optional[Exception] = None
        for attempt in range(1, max_retries + 1):
            if stop_check and stop_check():
                raise asyncio.CancelledError("Stopped by user")
            try:
                status, payload = await asyncio.to_thread(
                    self._http_request_json_sync,
                    method,
                    url,
                    params,
                    json_body,
                    timeout,
                    verify_ssl,
                )
                if status == 200:
                    return payload
                if status in (429, 500, 502, 503, 504):
                    wait = min(60.0, (2 ** attempt) + random.uniform(0.5, 2.0))
                    if log_fn:
                        log_fn(f"[NACID RAS] HTTP {status} retry {attempt}/{max_retries} in {wait:.1f}s -> {url}")
                    await asyncio.sleep(wait)
                    continue
                raise RuntimeError(f"HTTP {status} for {url}")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                last_err = exc
                wait = min(60.0, (2 ** attempt) + random.uniform(0.5, 2.0))
                if log_fn:
                    log_fn(f"[NACID RAS] Network/JSON retry {attempt}/{max_retries} in {wait:.1f}s: {exc}")
                if attempt < max_retries:
                    await asyncio.sleep(wait)
        raise RuntimeError(f"NACID RAS request failed after {max_retries} attempts for {url}: {last_err}")

    async def fetch_research_areas(
        self,
        timeout: int = 60,
        verify_ssl: bool = True,
        delay_min: float = 0.7,
        delay_max: float = 1.5,
        log_fn: Optional[Callable[[str], None]] = None,
        stop_check: Optional[Callable[[], bool]] = None,
    ) -> List[Dict[str, Any]]:
        """Fetch all active professional fields (ПН, e.g., 3.9., 4.4.) dynamically from RAS."""
        areas: List[Dict[str, Any]] = []
        offset = 0
        limit = 50
        while True:
            if stop_check and stop_check():
                break
            data = await self.request_json(
                "GET",
                self.areas_url,
                params={"limit": limit, "offset": offset},
                timeout=timeout,
                verify_ssl=verify_ssl,
                log_fn=log_fn,
                stop_check=stop_check,
            )
            if isinstance(data, list):
                batch = data
            elif isinstance(data, dict):
                batch = data.get("result") or data.get("items") or []
            else:
                batch = []
            if not batch:
                break
            areas.extend(batch)
            if len(batch) < limit:
                break
            offset += limit
            await asyncio.sleep(random.uniform(delay_min, delay_max))

        filtered: List[Dict[str, Any]] = []
        seen_ids: Set[int] = set()
        for a in areas:
            aid = a.get("id")
            code = str(a.get("code") or "").strip()
            if aid in seen_ids:
                continue
            if re.match(r"^\d+\.\d+\.?$", code):
                seen_ids.add(int(aid))
                filtered.append(a)
        return filtered

    def resolve_target_areas(
        self,
        raw_inputs: List[str],
        available_areas: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """Resolve user-supplied area codes/names (or 'ALL') against live RAS nomenclature or fallbacks."""
        pool = list(available_areas) if available_areas else list(self.fallback_areas_by_code.values())
        cleaned = [str(x).strip() for x in raw_inputs if str(x).strip()]

        if any(c.lower() in ("all", "*", "всички") for c in cleaned):
            return pool

        if not cleaned:
            cleaned = list(self.default_area_codes)

        by_code: Dict[str, Dict[str, Any]] = {}
        by_name: Dict[str, Dict[str, Any]] = {}
        for a in pool:
            norm_c = self.normalize_area_code(a.get("code", ""))
            if norm_c:
                by_code[norm_c] = a
            for nk in ("name", "nameAlt", "name_bg", "name_en"):
                nv = str(a.get(nk) or "").strip().lower()
                if nv:
                    by_name[nv] = a

        alias_to_code: Dict[str, str] = {}
        for item in self.default_areas:
            c = self.normalize_area_code(item.get("code", ""))
            for nk in ("name_bg", "name_en"):
                nv = str(item.get(nk) or "").strip().lower()
                if nv and c:
                    alias_to_code[nv] = c

        resolved: List[Dict[str, Any]] = []
        seen_codes: Set[str] = set()
        for raw in cleaned:
            m_lead = re.match(r"^(\d+\.\d+)\.?", raw)
            cand_code = f"{m_lead.group(1)}." if m_lead else alias_to_code.get(raw.lower(), "")
            hit = None
            if cand_code and cand_code in by_code:
                hit = by_code[cand_code]
            elif raw.lower() in by_name:
                hit = by_name[raw.lower()]
            elif cand_code and cand_code in self.fallback_areas_by_code:
                hit = self.fallback_areas_by_code[cand_code]

            if hit is not None:
                hc = self.normalize_area_code(hit.get("code", ""))
                if hc not in seen_codes:
                    seen_codes.add(hc)
                    resolved.append(hit)
        return resolved

    async def search_lot_ids_by_area(
        self,
        area: Dict[str, Any],
        habilitated_only: bool = True,
        page_size: int = 25,
        timeout: int = 60,
        verify_ssl: bool = True,
        delay_min: float = 0.7,
        delay_max: float = 1.5,
        log_fn: Optional[Callable[[str], None]] = None,
        stop_check: Optional[Callable[[], bool]] = None,
        pause_check: Optional[Callable[[], Awaitable[bool]]] = None,
    ) -> Tuple[int, List[int]]:
        """Paginate POST /Public/Search/Filtered for one research area and return unique lotIds."""
        lot_ids: List[int] = []
        seen: Set[int] = set()
        offset = 0
        total_count = 0

        while True:
            if pause_check and await pause_check():
                break
            if stop_check and stop_check():
                break

            payload: Dict[str, Any] = {
                "limit": page_size,
                "offset": offset,
                "isCurrentAcademicRank": False,
                "isNotCurrentAcademicRank": False,
                "researchArea": area,
                "researchAreaId": area["id"],
            }
            if habilitated_only:
                payload["isHabilitated"] = True
                payload["academicRankTypeIds"] = [1, 2]
                payload["academicRankTypes"] = [
                    {"name": "Професор", "nameAlt": "Professor", "id": 1},
                    {"name": "Доцент", "nameAlt": "Docent", "id": 2},
                ]

            data = await self.request_json(
                "POST",
                self.search_url,
                json_body=payload,
                timeout=timeout,
                verify_ssl=verify_ssl,
                log_fn=log_fn,
                stop_check=stop_check,
            )
            total_count = int((data or {}).get("totalCount") or 0)
            batch = (data or {}).get("result") or []
            if not batch:
                break

            for item in batch:
                lid = item.get("lotId")
                if lid is not None and int(lid) not in seen:
                    seen.add(int(lid))
                    lot_ids.append(int(lid))

            offset += page_size
            if offset >= total_count or len(batch) < page_size:
                break
            await asyncio.sleep(random.uniform(delay_min, delay_max))

        return total_count, lot_ids

    async def fetch_person_preview(
        self,
        lot_id: int,
        timeout: int = 60,
        verify_ssl: bool = True,
        log_fn: Optional[Callable[[str], None]] = None,
        stop_check: Optional[Callable[[], bool]] = None,
    ) -> Dict[str, Any]:
        url = self.preview_url_template.format(lot_id=int(lot_id))
        return await self.request_json(
            "GET",
            url,
            timeout=timeout,
            verify_ssl=verify_ssl,
            log_fn=log_fn,
            stop_check=stop_check,
        )

    # BaseConnector interface stubs (API connector runs directly through ScienceExtremeEngine)
    async def discover_urls(self, destination, category, filters, page, log_fn=None, stop_check=None):
        return []

    async def extract_property(self, url, destination_info, filters, selected_fields, page, extended_wait=False):
        return {}

    def extract_country_code(self, url: str) -> Optional[str]:
        return "bg"
