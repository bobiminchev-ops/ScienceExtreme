"""Official Bulgarian NACID National Reference List (NRS) connector for ScienceExtreme (Platform #11).

Zero-browser HTTPS JSON REST API client, availability probe, and local cache manager for:
  https://nrs.nacid.bg/api/Public/Nrs/GetInactiveAndActive

Features:
  - Uses OS certificate store via optional `truststore` (with `certifi` / stdlib SSL fallback)
  - Built-in availability probe: detects HTTP 503, non-200 errors, and HTML maintenance pages
    without ever overwriting or corrupting an existing local `nrs_cache.json`
  - Automatic JSON envelope detection (`list` vs `dict` with `result`/`items`/`data`/`records`)
    and resilient pagination (`offset`/`skip`/`page` + duplicate-page guard)
  - Atomic cache writes (`nrs_cache.json`) directly compatible with `connectors/nacid_ras/`
    cross-checking (`load_nrs_cache`)
  - ISSN / ISBN-10 / ISBN-13 extraction and modulo-11 / modulo-10 checksum validation
  - Polite single-threaded fetching with jitter and Pause/Resume/Stop support
  - Clean SPSS/R/Python ready DataFrames: `NRS_Editions` and `Summary_By_Status`.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import os
import random
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Set, Tuple

import pandas as pd

from connectors.base_connector import BaseConnector
from connectors.nacid_ras.connector import (
    _build_ssl_context,
    excel_safe,
    is_valid_isbn10,
    is_valid_isbn13,
    is_valid_issn,
    normalize_text,
)

ISSN_EXTRACT_RE = re.compile(r"(?<![0-9])(\d{4})[\s\-–—]?(\d{3}[\dXxХх])(?![0-9])")
ISBN13_EXTRACT_RE = re.compile(r"(?<![0-9])(97[89](?:[\s\-–—]?\d){10})(?![0-9])")
ISBN10_EXTRACT_RE = re.compile(r"(?i)\bISBN(?:-?10)?\s*[:\-]?\s*([0-9][0-9\s\-–—]{8,14}[0-9Xx])")
HTML_SNIFF_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b|<title\b)", re.IGNORECASE)


def _resolve_nrs_catalog_path() -> Path:
    """Resolve connectors/nacid_nrs/catalog.json preferring external override next to ScienceExtreme.exe."""
    exe_side = Path(sys.executable).parent / "connectors" / "nacid_nrs" / "catalog.json"
    if getattr(sys, "frozen", False) and exe_side.exists():
        return exe_side
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        bundled = Path(sys._MEIPASS) / "connectors" / "nacid_nrs" / "catalog.json"
        if bundled.exists():
            return bundled
    return Path(__file__).resolve().parent / "catalog.json"


# ---------------------------------------------------------------------------
# JSON Envelope, Cache & Parsing Utilities (100% offline-testable)
# ---------------------------------------------------------------------------
def extract_items_from_envelope(payload: Any) -> Tuple[List[Dict[str, Any]], Optional[int], str]:
    """Auto-detect NRS JSON response envelope and return (items, total_count, envelope_type)."""
    if isinstance(payload, list):
        items = [x for x in payload if isinstance(x, dict)]
        return items, len(items), "list"

    if isinstance(payload, dict):
        total_raw = None
        for tk in ("totalCount", "total", "count", "recordsTotal", "totalItems"):
            if payload.get(tk) is not None:
                try:
                    total_raw = int(payload[tk])
                    break
                except (ValueError, TypeError):
                    pass

        for key in ("result", "items", "data", "records", "value", "editions", "publications"):
            val = payload.get(key)
            if isinstance(val, list):
                items = [x for x in val if isinstance(x, dict)]
                return items, total_raw, f"dict.{key}"

    return [], None, "unknown"


def _normalize_issn_token(raw: str) -> Optional[str]:
    clean = re.sub(r"[^0-9XxХх]", "", str(raw or "")).replace("Х", "X").replace("х", "X").upper()
    if len(clean) != 8:
        return None
    fmt = f"{clean[:4]}-{clean[4:]}"
    return fmt if is_valid_issn(fmt) else None


def _extract_valid_issns(text: str) -> List[str]:
    found: List[str] = []
    if not text:
        return found
    for m in ISSN_EXTRACT_RE.finditer(str(text)):
        fmt = f"{m.group(1)}-{m.group(2).replace('Х', 'X').replace('х', 'X').upper()}"
        if is_valid_issn(fmt) and fmt not in found:
            found.append(fmt)
    return found


def _extract_valid_isbns(text: str) -> List[str]:
    found: List[str] = []
    if not text:
        return found
    s = str(text)
    for m in ISBN13_EXTRACT_RE.finditer(s):
        compact = re.sub(r"[^0-9]", "", m.group(1))
        if len(compact) == 13 and is_valid_isbn13(compact) and compact not in found:
            found.append(compact)
    for m in ISBN10_EXTRACT_RE.finditer(s):
        compact = re.sub(r"[^0-9Xx]", "", m.group(1)).upper()
        if len(compact) == 10 and is_valid_isbn10(compact) and compact not in found:
            found.append(compact)
    return found


def _format_date_iso_or_bg(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s in ("-", "/", "null", "None"):
        return None
    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m_iso:
        return f"{m_iso.group(1)}-{m_iso.group(2)}-{m_iso.group(3)}"
    m_bg = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})", s)
    if m_bg:
        return f"{m_bg.group(3)}-{int(m_bg.group(2)):02d}-{int(m_bg.group(1)):02d}"
    return s


def _extract_list_labels(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        return normalize_text(val)
    if isinstance(val, dict):
        # Support NACID NRS nested wrapper objects like {"item": {"name": "..."}}
        if isinstance(val.get("item"), dict):
            if val.get("delete") is True:
                return ""
            return _extract_list_labels(val["item"])
        code = str(val.get("code") or "").strip()
        name = str(val.get("name") or val.get("title") or val.get("label") or "").strip()
        return f"{code} {name}".strip() if code and name else (code or name)
    if isinstance(val, list):
        parts: List[str] = []
        for el in val:
            if isinstance(el, dict) and el.get("delete") is True:
                continue
            lbl = _extract_list_labels(el)
            if lbl and lbl not in parts:
                parts.append(lbl)
        return "; ".join(parts)
    return str(val).strip()


def _normalize_isbn_token(raw: str) -> Optional[str]:
    clean = re.sub(r"[^0-9XxХх]", "", str(raw or "")).replace("Х", "X").replace("х", "X").upper()
    if len(clean) == 13 and is_valid_isbn13(clean):
        return clean
    if len(clean) == 10 and is_valid_isbn10(clean):
        return clean
    return None


def _extract_register_entry_numbers(
    item: Dict[str, Any],
) -> Tuple[Optional[str], Optional[str], List[str], List[str]]:
    """Extract validated print/online ISSNs and ISBNs from live NRS `registerEntryNumbers`."""
    entries = item.get("registerEntryNumbers")
    if not isinstance(entries, list):
        return None, None, [], []

    issn_print: Optional[str] = None
    issn_online: Optional[str] = None
    issn_pdf_fallback: Optional[str] = None
    issns_all: List[str] = []
    isbns_all: List[str] = []

    for entry in entries:
        if not isinstance(entry, dict) or entry.get("delete") is True:
            continue
        raw_num = str(entry.get("number") or "").strip()
        if not raw_num:
            continue
        num_type = entry.get("type")

        fmt_names: Set[str] = set()
        for ft in (entry.get("registerEntryNumberFormatTypes") or []):
            if not isinstance(ft, dict) or ft.get("delete") is True:
                continue
            nm = str((ft.get("item") or {}).get("name") or ft.get("name") or "").strip().lower()
            if nm:
                fmt_names.add(nm)

        if num_type == 1:
            tok = _normalize_issn_token(raw_num)
            if tok:
                if tok not in issns_all:
                    issns_all.append(tok)
                if "print" in fmt_names and not issn_print:
                    issn_print = tok
                if "online" in fmt_names and not issn_online:
                    issn_online = tok
                elif "pdf" in fmt_names and not issn_pdf_fallback:
                    issn_pdf_fallback = tok
        elif num_type == 2:
            tok = _normalize_isbn_token(raw_num)
            if tok and tok not in isbns_all:
                isbns_all.append(tok)
        else:
            # Fallback if type is unspecified: classify by checksum validity
            tok_issn = _normalize_issn_token(raw_num)
            if tok_issn:
                if tok_issn not in issns_all:
                    issns_all.append(tok_issn)
            else:
                tok_isbn = _normalize_isbn_token(raw_num)
                if tok_isbn and tok_isbn not in isbns_all:
                    isbns_all.append(tok_isbn)

    if not issn_online and issn_pdf_fallback:
        issn_online = issn_pdf_fallback
    return issn_print, issn_online, issns_all, isbns_all


def _parse_nrs_category(item: Dict[str, Any]) -> str:
    """Map live NRS numeric `category` (1=Journal, 2=Proceedings/Collection) or flat type label."""
    cat = item.get("category")
    if isinstance(cat, int) and not isinstance(cat, bool):
        if cat == 1:
            return "Journal / Списание"
        if cat == 2:
            return "Proceedings / Collection / Сборник"
        return str(cat)
    return _extract_list_labels(
        item.get("editionType") or item.get("publicationType") or item.get("type") or cat
    )


def _format_nrs_references(item: Dict[str, Any]) -> str:
    """Format live NRS `registerEntryReferences` (1=Scopus, 2=Web of Science) or flat `indexedIn`."""
    flat = _extract_list_labels(
        item.get("indexedIn") or item.get("databases") or item.get("referenceDatabases") or item.get("indexing")
    )
    refs = item.get("registerEntryReferences")
    if not isinstance(refs, list) or not refs:
        return flat

    db_map = {1: "Scopus", 2: "Web of Science"}
    parts: List[str] = [p.strip() for p in flat.split(";") if p.strip()] if flat else []
    for ref in refs:
        if not isinstance(ref, dict) or ref.get("delete") is True:
            continue
        db_code = ref.get("internationalDb")
        db_name = db_map.get(db_code, f"DB_{db_code}" if db_code is not None else "")
        add_info = normalize_text(ref.get("additionalInfo") or "")
        sy = ref.get("startYear")
        ey = ref.get("endYear")
        label = db_name
        if add_info:
            label = f"{label} [{add_info}]" if label else add_info
        if sy is not None:
            span = f"{sy}-{ey}" if ey is not None else f"{sy}-"
            label = f"{label} ({span})" if label else span
        if label and label not in parts:
            parts.append(label)
    return "; ".join(parts)


def _format_year_or_date(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, int) and not isinstance(val, bool):
        return str(val)
    return _format_date_iso_or_bg(val)


def _parse_active_flag(item: Dict[str, Any]) -> Tuple[Optional[int], str]:
    """Determine normalized active status from live `activeInNrs` or boolean/textual status fields."""
    for key in ("activeInNrs", "isActive", "active", "isValid", "isCurrent"):
        if key in item and item[key] is not None:
            v = item[key]
            if isinstance(v, bool):
                return (1, "Active") if v else (0, "Inactive")
            sv = str(v).strip().lower()
            if sv in ("true", "1", "yes", "active", "активен", "активно"):
                return 1, "Active"
            if sv in ("false", "0", "no", "inactive", "неактивен", "неактивно"):
                return 0, "Inactive"

    status_raw = item.get("status") or item.get("state") or item.get("nrsStatus")
    if isinstance(status_raw, dict):
        status_raw = status_raw.get("name") or status_raw.get("alias") or status_raw.get("code")
    if status_raw is not None:
        st = str(status_raw).strip().lower()
        if any(tok in st for tok in ("inactive", "неактив", "заличен", "archived", "expired", "изключен")):
            return 0, "Inactive"
        if any(tok in st for tok in ("active", "актив", "включен", "действащ", "valid")):
            return 1, "Active"

    # If an explicit end date in the past is set, treat as Inactive
    end_dt = _format_date_iso_or_bg(item.get("activeTo") or item.get("toDate") or item.get("endDate") or item.get("dateTo"))
    if end_dt and re.match(r"^\d{4}-\d{2}-\d{2}$", end_dt):
        today_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if end_dt < today_iso:
            return 0, "Inactive"

    return None, "Unknown"


def parse_nrs_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize one raw NRS JSON record into a clean scientific record (GDPR-safe).

    Supports both the live nested `nrs.nacid.bg` schema (`registerEntryNumbers`, `activeInNrs`,
    `category`, `registerEntryPublishers`, `registerEntryPublishmentPlaces`, `publishmentYear`,
    `registerEntryReferences`, `publisherUrl`) and legacy flat-field schemas.
    Never extracts ISSN/ISBN from free-text `note` fields to prevent predecessor/successor pollution.
    """
    nrs_id = (
        item.get("id")
        or item.get("nrsId")
        or item.get("nrsPublicationId")
        or item.get("editionId")
        or item.get("lotId")
    )
    title = normalize_text(
        item.get("title")
        or item.get("name")
        or item.get("originalTitle")
        or item.get("editionTitle")
        or ""
    )
    title_alt = normalize_text(
        item.get("titleAlt")
        or item.get("nameAlt")
        or item.get("englishTitle")
        or item.get("titleEn")
        or ""
    )

    # 1. Extract ISSN / ISBN strictly from structured `registerEntryNumbers` + dedicated flat ID fields
    reg_print, reg_online, reg_issns, reg_isbns = _extract_register_entry_numbers(item)

    issn_print = reg_print or _normalize_issn_token(
        item.get("issnPrint") or item.get("printIssn") or item.get("pIssn") or item.get("issn") or ""
    )
    issn_online = reg_online or _normalize_issn_token(
        item.get("issnOnline") or item.get("onlineIssn") or item.get("eIssn") or item.get("eissn") or ""
    )

    # Deliberately excludes `note` (which in live NRS contains historical predecessor/successor ISSNs)
    blob_for_ids = " ".join(
        str(item.get(k) or "")
        for k in (
            "issn", "issnPrint", "printIssn", "pIssn", "issnOnline", "onlineIssn",
            "eIssn", "eissn", "issns", "isbn", "isbnPrint", "isbnOnline", "isbns",
            "identifiers", "code",
        )
    )
    issns_all: List[str] = list(reg_issns)
    for candidate in (issn_print, issn_online):
        if candidate and candidate not in issns_all:
            issns_all.append(candidate)
    for tok in _extract_valid_issns(blob_for_ids):
        if tok not in issns_all:
            issns_all.append(tok)

    isbns_all: List[str] = list(reg_isbns)
    for tok in _extract_valid_isbns(blob_for_ids):
        if tok not in isbns_all:
            isbns_all.append(tok)

    # 2. Publisher, City, Country, Edition Type, Indexing & URL
    publisher = (
        _extract_list_labels(item.get("registerEntryPublishers"))
        or _extract_list_labels(item.get("publishers"))
        or normalize_text(item.get("newPublisherName") or "")
        or _extract_list_labels(item.get("publisher") or item.get("publisherName") or item.get("publishingHouse"))
        or _extract_list_labels(item.get("registerEntryOrganizations"))
        or _extract_list_labels(item.get("organizations"))
        or normalize_text(item.get("newOrganizationName") or "")
    )
    city = (
        _extract_list_labels(item.get("registerEntryPublishmentPlaces"))
        or _extract_list_labels(item.get("publishmentPlaces"))
        or normalize_text(item.get("newPublishmentPlaceName") or "")
        or _extract_list_labels(item.get("city") or item.get("place"))
    )
    country = _extract_list_labels(item.get("country") or item.get("countryName"))
    if not country and item.get("existInNrs") is True:
        country = "България"

    research_areas = _extract_list_labels(
        item.get("researchAreas") or item.get("researchArea") or item.get("scientificAreas")
    )
    indexed_in = _format_nrs_references(item)
    edition_type = _parse_nrs_category(item)
    web_url = normalize_text(
        item.get("publisherUrl") or item.get("url") or item.get("webUrl") or item.get("website") or ""
    )

    is_active, status_lbl = _parse_active_flag(item)
    active_from = _format_year_or_date(
        item.get("activeFrom")
        or item.get("fromDate")
        or item.get("startDate")
        or item.get("dateFrom")
        or item.get("includeDate")
        or item.get("publishmentYear")
    )
    active_to = _format_year_or_date(
        item.get("activeTo")
        or item.get("toDate")
        or item.get("endDate")
        or item.get("dateTo")
        or item.get("excludeDate")
        or item.get("publishmentEndYear")
    )

    primary_id = ""
    if issns_all:
        primary_id = f"ISSN:{issns_all[0]}"
    elif isbns_all:
        primary_id = f"ISBN:{isbns_all[0]}"
    elif nrs_id is not None:
        primary_id = f"NRS:{nrs_id}"

    return {
        "NRS_ID": nrs_id,
        "Primary_ID": primary_id,
        "Title": title,
        "Title_Alt": title_alt,
        "Edition_Type": edition_type,
        "ISSN_Print": issn_print or "",
        "ISSN_Online": issn_online or "",
        "ISSN_All_Valid": "; ".join(issns_all),
        "ISBN_All_Valid": "; ".join(isbns_all),
        "Publisher": publisher,
        "City": city,
        "Country": country,
        "Status": status_lbl,
        "Is_Active": is_active,
        "Active_From": active_from or "",
        "Active_To": active_to or "",
        "Research_Areas": research_areas,
        "Indexed_In": indexed_in,
        "Web_URL": web_url,
    }


NRS_EDITION_COLUMNS = [
    "NRS_ID",
    "Primary_ID",
    "Title",
    "Title_Alt",
    "Edition_Type",
    "ISSN_Print",
    "ISSN_Online",
    "ISSN_All_Valid",
    "ISBN_All_Valid",
    "Publisher",
    "City",
    "Country",
    "Status",
    "Is_Active",
    "Active_From",
    "Active_To",
    "Research_Areas",
    "Indexed_In",
    "Web_URL",
]


def filter_nrs_records(
    records: List[Dict[str, Any]],
    queries: Optional[Sequence[str]] = None,
    active_only: bool = False,
) -> List[Dict[str, Any]]:
    """Filter parsed NRS records by active status and optional ISSN/ISBN/title/area queries."""
    cleaned_queries = [str(q).strip() for q in (queries or []) if str(q).strip()]
    use_all = (not cleaned_queries) or any(q.lower() in ("all", "*", "всички") for q in cleaned_queries)

    out: List[Dict[str, Any]] = []
    for rec in records:
        if active_only and rec.get("Is_Active") != 1:
            continue
        if use_all:
            out.append(rec)
            continue

        haystack = " ".join(
            str(rec.get(k) or "")
            for k in ("NRS_ID", "Title", "Title_Alt", "Edition_Type", "ISSN_Print", "ISSN_Online", "ISSN_All_Valid", "ISBN_All_Valid", "Publisher", "City", "Research_Areas", "Indexed_In")
        ).lower()
        haystack_compact = re.sub(r"[\-\s]", "", haystack)

        matched = False
        for q in cleaned_queries:
            ql = q.lower()
            qc = re.sub(r"[\-\s]", "", ql)
            if ql in haystack or (len(qc) >= 7 and qc in haystack_compact):
                matched = True
                break
        if matched:
            out.append(rec)
    return out


def build_nacid_nrs_dataframes(
    raw_items: List[Dict[str, Any]],
    queries: Optional[Sequence[str]] = None,
    active_only: bool = False,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Build 2 SPSS-ready DataFrames: NRS_Editions and Summary_By_Status."""
    parsed = [parse_nrs_item(it) for it in raw_items if isinstance(it, dict)]
    filtered = filter_nrs_records(parsed, queries=queries, active_only=active_only)

    summary_cols = [
        "Status",
        "Editions_Count",
        "Share_Pct",
        "With_Valid_ISSN_Count",
        "With_Valid_ISBN_Count",
    ]
    if not filtered:
        return pd.DataFrame(columns=NRS_EDITION_COLUMNS), pd.DataFrame(columns=summary_cols)

    df_editions = pd.DataFrame(filtered, columns=NRS_EDITION_COLUMNS)
    df_editions["Is_Active"] = pd.to_numeric(df_editions["Is_Active"], errors="coerce")

    total_n = len(df_editions)
    sum_rows: List[Dict[str, Any]] = []
    for status_lbl, grp in df_editions.groupby("Status", sort=True):
        cnt = int(len(grp))
        sum_rows.append({
            "Status": status_lbl,
            "Editions_Count": cnt,
            "Share_Pct": round(100.0 * cnt / total_n, 2) if total_n else 0.0,
            "With_Valid_ISSN_Count": int((grp["ISSN_All_Valid"].fillna("") != "").sum()),
            "With_Valid_ISBN_Count": int((grp["ISBN_All_Valid"].fillna("") != "").sum()),
        })
    df_summary = (
        pd.DataFrame(sum_rows, columns=summary_cols)
        .sort_values("Editions_Count", ascending=False)
        .reset_index(drop=True)
    )
    return df_editions, df_summary


def save_nrs_cache_atomic(
    cache_path: Path,
    items: List[Dict[str, Any]],
    source_url: str,
) -> Path:
    """Atomically write `nrs_cache.json` (never writes empty lists over an existing cache)."""
    if not items:
        raise ValueError("Refusing to overwrite NRS cache with an empty item list.")
    cache_path = Path(cache_path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": "1.0.0",
        "fetched_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_url": source_url,
        "total_count": len(items),
        "result": items,
    }
    tmp_path = cache_path.with_suffix(cache_path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, cache_path)
    return cache_path


def load_nrs_cache_items(cache_path: Path) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Load raw NRS items and metadata from a local `nrs_cache.json` file."""
    p = Path(cache_path)
    if not p.exists():
        return [], {}
    raw = json.loads(p.read_text(encoding="utf-8"))
    items, total_cnt, env_type = extract_items_from_envelope(raw)
    meta: Dict[str, Any] = {
        "cache_path": str(p.resolve()),
        "envelope_type": env_type,
        "total_count": total_cnt if total_cnt is not None else len(items),
        "fetched_utc": raw.get("fetched_utc") if isinstance(raw, dict) else None,
        "source_url": raw.get("source_url") if isinstance(raw, dict) else None,
    }
    return items, meta


def _page_fingerprint(items: List[Dict[str, Any]]) -> str:
    sample = items[:3] + items[-2:] if len(items) > 5 else items
    blob = json.dumps(sample, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _item_dedup_key(item: Dict[str, Any]) -> str:
    for k in ("id", "nrsId", "nrsPublicationId", "editionId", "lotId"):
        if item.get(k) is not None:
            return f"{k}:{item[k]}"
    return hashlib.sha256(json.dumps(item, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# NACID NRS BaseConnector Plugin (Platform #11)
# ---------------------------------------------------------------------------
class NACIDNRSConnector(BaseConnector):
    """Official Bulgarian NACID National Reference List (NRS) API + 503-safe Cache connector."""

    platform_id = "nacid_nrs"
    platform_name = "NACID NRS (НАЦИД НРС)"
    rating_scale_max = 10.0
    requires_browser = False

    def __init__(self) -> None:
        self.catalog_path = _resolve_nrs_catalog_path()
        self.catalog: Dict[str, Any] = json.loads(self.catalog_path.read_text(encoding="utf-8"))
        api_cfg = self.catalog.get("api", {})
        self.base_url: str = api_cfg.get("base_url", "https://nrs.nacid.bg/api/Public/Nrs")
        self.endpoint_url: str = api_cfg.get(
            "endpoint_url",
            "https://nrs.nacid.bg/api/Public/Nrs/GetInactiveAndActive",
        )
        self.defaults: Dict[str, Any] = dict(self.catalog.get("defaults", {}))

    def get_capabilities(self) -> Dict[str, Any]:
        return {
            "platform_id": self.platform_id,
            "platform_name": self.platform_name,
            "requires_browser": False,
            "supports_dates": False,
            "supports_reviews": False,
            "supports_availability_probe": True,
            "supports_cache_fallback": True,
            "datasets": ["NRS_Editions", "Summary_By_Status"],
        }

    def get_selectors(self) -> Dict[str, Any]:
        return self.catalog

    def _build_headers(self) -> Dict[str, str]:
        api_cfg = self.catalog.get("api", {})
        return {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "bg,en-US;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip",
            "Origin": api_cfg.get("origin", "https://nrs.nacid.bg"),
            "Referer": api_cfg.get("referer", "https://nrs.nacid.bg/register/search"),
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
        }

    def _http_get_sync(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        timeout: int = 45,
        verify_ssl: bool = True,
    ) -> Tuple[int, str, str]:
        """Execute one HTTPS GET and return (status_code, content_type, decoded_text)."""
        full_url = f"{url}?{urllib.parse.urlencode(params)}" if params else url
        req = urllib.request.Request(full_url, headers=self._build_headers(), method="GET")
        ctx = _build_ssl_context(verify_ssl=verify_ssl)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                raw = resp.read()
                enc = (resp.headers.get("Content-Encoding") or "").lower()
                if enc == "gzip" or raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
                ctype = (resp.headers.get("Content-Type") or "").lower()
                return int(resp.status), ctype, raw.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            ctype = (exc.headers.get("Content-Type") or "").lower() if exc.headers else ""
            try:
                body = exc.read().decode("utf-8", errors="replace")[:500]
            except Exception:
                body = str(exc)
            return int(exc.code), ctype, body

    async def probe_availability(
        self,
        timeout: int = 20,
        verify_ssl: bool = True,
    ) -> Dict[str, Any]:
        """Probe nrs.nacid.bg for HTTP 503 / maintenance HTML / JSON validity before full fetch."""
        try:
            status, ctype, text = await asyncio.to_thread(
                self._http_get_sync,
                self.endpoint_url,
                {"limit": 1, "offset": 0},
                timeout,
                verify_ssl,
            )
        except Exception as exc:
            return {
                "available": False,
                "status_code": None,
                "content_type": "",
                "envelope_type": "none",
                "sample_count": 0,
                "message": f"Network/SSL error probing NRS endpoint: {exc}",
            }

        if status == 503:
            return {
                "available": False,
                "status_code": 503,
                "content_type": ctype,
                "envelope_type": "none",
                "sample_count": 0,
                "message": "HTTP 503 Service Unavailable (nrs.nacid.bg maintenance/downtime); existing cache preserved.",
            }
        if status != 200:
            return {
                "available": False,
                "status_code": status,
                "content_type": ctype,
                "envelope_type": "none",
                "sample_count": 0,
                "message": f"HTTP {status} returned by NRS endpoint; existing cache preserved.",
            }

        if HTML_SNIFF_RE.search(text) or "text/html" in ctype:
            return {
                "available": False,
                "status_code": status,
                "content_type": ctype,
                "envelope_type": "html_error",
                "sample_count": 0,
                "message": "NRS endpoint returned an HTML error/maintenance page instead of JSON.",
            }

        try:
            payload = json.loads(text)
        except ValueError as exc:
            return {
                "available": False,
                "status_code": status,
                "content_type": ctype,
                "envelope_type": "invalid_json",
                "sample_count": 0,
                "message": f"Invalid JSON payload from NRS endpoint: {exc}",
            }

        items, total_cnt, env_type = extract_items_from_envelope(payload)
        if env_type == "unknown":
            return {
                "available": False,
                "status_code": status,
                "content_type": ctype,
                "envelope_type": "unknown",
                "sample_count": 0,
                "message": "Unrecognized JSON structure returned by NRS endpoint.",
            }

        return {
            "available": True,
            "status_code": 200,
            "content_type": ctype,
            "envelope_type": env_type,
            "sample_count": len(items),
            "total_reported": total_cnt,
            "message": f"HTTP 200 OK ({env_type}, sample={len(items)}, reported_total={total_cnt})",
        }

    async def _fetch_page_with_retry(
        self,
        params: Optional[Dict[str, Any]],
        timeout: int,
        verify_ssl: bool,
        max_retries: int = 4,
        log_fn: Optional[Callable[[str], None]] = None,
        stop_check: Optional[Callable[[], bool]] = None,
    ) -> Tuple[List[Dict[str, Any]], Optional[int], str]:
        last_err: Optional[str] = None
        for attempt in range(1, max_retries + 1):
            if stop_check and stop_check():
                raise asyncio.CancelledError("Stopped by user")
            try:
                status, ctype, text = await asyncio.to_thread(
                    self._http_get_sync,
                    self.endpoint_url,
                    params,
                    timeout,
                    verify_ssl,
                )
                if status == 200 and not HTML_SNIFF_RE.search(text) and "text/html" not in ctype:
                    payload = json.loads(text)
                    return extract_items_from_envelope(payload)
                if status in (429, 500, 502, 503, 504):
                    last_err = f"HTTP {status}"
                    if attempt < max_retries:
                        wait = min(30.0, (2 ** attempt) + random.uniform(0.4, 1.5))
                        if log_fn:
                            log_fn(f"[NACID NRS] {last_err} retry {attempt}/{max_retries} in {wait:.1f}s...")
                        await asyncio.sleep(wait)
                        continue
                    raise RuntimeError(f"NRS endpoint returned {last_err} after {max_retries} attempts")
                raise RuntimeError(f"Unexpected NRS response (HTTP {status}, content-type={ctype})")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                last_err = str(exc)
                if attempt < max_retries:
                    wait = min(30.0, (2 ** attempt) + random.uniform(0.4, 1.5))
                    if log_fn:
                        log_fn(f"[NACID NRS] Network/JSON retry {attempt}/{max_retries} in {wait:.1f}s: {exc}")
                    await asyncio.sleep(wait)
                else:
                    raise RuntimeError(f"NRS fetch failed after {max_retries} attempts: {last_err}") from exc
        raise RuntimeError(f"NRS fetch failed: {last_err}")

    async def fetch_all_records(
        self,
        page_size: int = 100,
        delay_min: float = 0.7,
        delay_max: float = 1.5,
        timeout: int = 45,
        verify_ssl: bool = True,
        max_pages: int = 500,
        log_fn: Optional[Callable[[str], None]] = None,
        stop_check: Optional[Callable[[], bool]] = None,
        pause_check: Optional[Callable[[], Awaitable[bool]]] = None,
    ) -> Tuple[List[Dict[str, Any]], str]:
        """Download full NRS catalog using auto-detected pagination with duplicate-page protection."""
        all_items: List[Dict[str, Any]] = []
        seen_keys: Set[str] = set()
        seen_fingerprints: Set[str] = set()

        # First page with offset=0 & limit=page_size
        first_items, total_cnt, env_type = await self._fetch_page_with_retry(
            params={"limit": page_size, "offset": 0},
            timeout=timeout,
            verify_ssl=verify_ssl,
            log_fn=log_fn,
            stop_check=stop_check,
        )
        if not first_items:
            return [], env_type

        seen_fingerprints.add(_page_fingerprint(first_items))
        for it in first_items:
            k = _item_dedup_key(it)
            if k not in seen_keys:
                seen_keys.add(k)
                all_items.append(it)

        # If endpoint already returned the entire catalog in one response (e.g., len > page_size or < page_size)
        if len(first_items) < page_size or (total_cnt is not None and len(all_items) >= total_cnt):
            return all_items, env_type

        # Paginate politely with offset; guard against servers that ignore offset and repeat page 0
        offset = len(first_items)
        for _ in range(1, max_pages):
            if pause_check and await pause_check():
                break
            if stop_check and stop_check():
                break
            if delay_max > 0:
                await asyncio.sleep(random.uniform(delay_min, max(delay_min, delay_max)))

            batch, batch_total, _ = await self._fetch_page_with_retry(
                params={"limit": page_size, "offset": offset},
                timeout=timeout,
                verify_ssl=verify_ssl,
                log_fn=log_fn,
                stop_check=stop_check,
            )
            if not batch:
                break

            fp = _page_fingerprint(batch)
            if fp in seen_fingerprints:
                if log_fn:
                    log_fn("[NACID NRS] Repeated page detected (server returned full/unpaginated slice); stopping pagination.")
                break
            seen_fingerprints.add(fp)

            added_new = 0
            for it in batch:
                k = _item_dedup_key(it)
                if k not in seen_keys:
                    seen_keys.add(k)
                    all_items.append(it)
                    added_new += 1

            if added_new == 0 or len(batch) < page_size:
                break
            effective_total = batch_total if batch_total is not None else total_cnt
            offset += len(batch)
            if effective_total is not None and offset >= effective_total:
                break

        return all_items, env_type

    # BaseConnector interface stubs (API connector runs directly through ScienceExtremeEngine)
    async def discover_urls(self, destination, category, filters, page, log_fn=None, stop_check=None):
        return []

    async def extract_property(self, url, destination_info, filters, selected_fields, page, extended_wait=False):
        return {}

    def extract_country_code(self, url: str) -> Optional[str]:
        return "bg"
