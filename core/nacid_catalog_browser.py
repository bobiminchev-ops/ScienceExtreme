"""Headless search, filtering, KPI summary, and export engine for NACID RAS Catalog_Venues.

Used by the interactive "Used Journals / Ползвани списания" GUI panel (`gui/tabs/tab_journals.py`)
and directly usable from Python scripts and Jupyter Notebooks without launching Tkinter.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
import pandas as pd

from connectors.nacid_ras.connector import excel_safe, is_valid_isbn10, is_valid_isbn13, is_valid_issn, load_nrs_cache
from core.exporter import append_literal_row


CATALOG_COLUMNS: Tuple[str, ...] = (
    "Catalog_Key",
    "Primary_ID",
    "ISSN_All",
    "Venue_Sample_Name",
    "Publisher_Sample",
    "Publication_Types",
    "Research_Areas",
    "Records_Count",
    "Unique_Profiles_Count",
    "Year_Min",
    "Year_Max",
    "Index_Claims",
    "MNI_Recognized_Count",
    "MNI_Indicators",
    "In_NRS",
    "NRS_Official_Title",
    "Records_With_Errors",
)

NUMERIC_COLUMNS: Tuple[str, ...] = (
    "Records_Count",
    "Unique_Profiles_Count",
    "Year_Min",
    "Year_Max",
    "MNI_Recognized_Count",
    "Records_With_Errors",
)

INDEX_PRESET_KEYS: Tuple[str, ...] = (
    "ALL",
    "Scopus",
    "Web of Science",
    "EBSCO",
    "CEEOL",
    "DOAJ",
    "ERIH",
    "RePEc",
    "Google Scholar",
    "NRS",
    "ANY_CLAIM",
)

SORT_OPTIONS: Tuple[str, ...] = (
    "Records_Count",
    "Unique_Profiles_Count",
    "MNI_Recognized_Count",
    "Year_Max",
    "Venue_Sample_Name",
    "In_NRS",
    "Records_With_Errors",
)

_INDEX_SYNONYM_MAP: Dict[str, Tuple[str, ...]] = {
    "scopus": ("scopus", "sjr", "snip"),
    "web of science": ("web of science", "wos", "clarivate", "thomson", "scie", "ssci", "esci", "ahci", "jcr"),
    "ebsco": ("ebsco",),
    "ceeol": ("ceeol",),
    "doaj": ("doaj",),
    "erih": ("erih",),
    "repec": ("repec", "ideas"),
    "google scholar": ("google scholar",),
    "nrs": ("нрс", "nrs", "нацид", "nacid"),
}


def _normalize_area_token(raw: str) -> str:
    s = str(raw or "").strip()
    m = re.match(r"^(\d+\.\d+)\.?$", s)
    return f"{m.group(1)}." if m else s


def _resolve_catalog_file(source_path: Union[str, Path]) -> Path:
    """Resolve a session directory or file path to a concrete Catalog_Venues .csv or .xlsx file."""
    p = Path(source_path)
    if p.is_file():
        return p
    if p.is_dir():
        for name in (
            "NACID_RAS_Catalog_Venues.csv",
            "Dataset_Unified_nacid_ras.xlsx",
            "NACID_Cleaned.xlsx",
        ):
            cand = p / name
            if cand.is_file():
                return cand
        raise FileNotFoundError(
            f"No NACID RAS catalog file (NACID_RAS_Catalog_Venues.csv / Dataset_Unified_nacid_ras.xlsx) found in {p}"
        )
    raise FileNotFoundError(f"Catalog path not found: {p}")


def normalize_catalog_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize loaded Catalog_Venues DataFrame (compatible with v2.1 standalone & ScienceExtreme exports)."""
    if df is None or df.empty:
        return pd.DataFrame(columns=list(CATALOG_COLUMNS))

    out = df.copy()
    for col in CATALOG_COLUMNS:
        if col not in out.columns:
            if col in ("Records_Count", "Unique_Profiles_Count", "MNI_Recognized_Count", "Records_With_Errors"):
                out[col] = 0
            elif col in ("Year_Min", "Year_Max"):
                out[col] = pd.NA
            elif col == "In_NRS":
                out[col] = "NOT_CHECKED"
            else:
                out[col] = ""

    for col in CATALOG_COLUMNS:
        if col in NUMERIC_COLUMNS:
            out[col] = pd.to_numeric(out[col], errors="coerce")
        else:
            out[col] = out[col].fillna("").astype(str).str.strip()

    # Backfill ISSN_All from Primary_ID if loading a legacy standalone NACID_Cleaned.xlsx
    missing_issn_all = (out["ISSN_All"] == "") & out["Primary_ID"].str.startswith("ISSN:")
    if missing_issn_all.any():
        out.loc[missing_issn_all, "ISSN_All"] = out.loc[missing_issn_all, "Primary_ID"].str.replace(
            "^ISSN:", "", regex=True
        )

    out["In_NRS"] = out["In_NRS"].replace("", "NOT_CHECKED")
    extra_raw_cols = [c for c in out.columns if str(c).endswith("_Raw") and c not in CATALOG_COLUMNS]
    for rc in extra_raw_cols:
        out[rc] = out[rc].fillna("").astype(str).str.strip()
    ordered_cols = list(CATALOG_COLUMNS)
    if "Primary_ID_Raw" in extra_raw_cols:
        idx_pid = ordered_cols.index("Primary_ID") + 1
        ordered_cols.insert(idx_pid, "Primary_ID_Raw")
        extra_raw_cols = [c for c in extra_raw_cols if c != "Primary_ID_Raw"]
    return out[ordered_cols + extra_raw_cols].reset_index(drop=True)


def load_catalog_venues(source_path: Union[str, Path]) -> Tuple[pd.DataFrame, Path]:
    """Load and normalize Catalog_Venues from a .csv file, .xlsx workbook, or session directory."""
    resolved = _resolve_catalog_file(source_path)
    ext = resolved.suffix.lower()
    if ext == ".csv":
        try:
            df = pd.read_csv(resolved, encoding="utf-8-sig")
        except pd.errors.EmptyDataError:
            df = pd.DataFrame(columns=list(CATALOG_COLUMNS))
    elif ext in (".xlsx", ".xlsm"):
        wb = openpyxl.load_workbook(resolved, read_only=True, data_only=True)
        try:
            sheet_name = "Catalog_Venues" if "Catalog_Venues" in wb.sheetnames else wb.sheetnames[0]
        finally:
            wb.close()
        df = pd.read_excel(resolved, sheet_name=sheet_name, engine="openpyxl")
    else:
        raise ValueError(f"Unsupported catalog file format: {resolved.suffix} (expected .csv or .xlsx)")

    return normalize_catalog_dataframe(df), resolved


def find_latest_ras_catalog(search_roots: Sequence[Union[str, Path]]) -> Optional[Path]:
    """Locate the most recently modified NACID RAS Catalog_Venues file across search roots."""
    candidates: List[Tuple[float, Path]] = []
    seen: set = set()

    for root_raw in search_roots:
        if not root_raw:
            continue
        root = Path(root_raw)
        if not root.exists():
            continue

        if root.is_file() and root.suffix.lower() in (".csv", ".xlsx"):
            rp = root.resolve()
            if rp not in seen:
                seen.add(rp)
                candidates.append((rp.stat().st_mtime, rp))
            continue

        if root.is_dir():
            # Direct file inside root
            for direct_name in ("NACID_RAS_Catalog_Venues.csv", "Dataset_Unified_nacid_ras.xlsx", "NACID_Cleaned.xlsx"):
                cand = root / direct_name
                if cand.is_file():
                    rp = cand.resolve()
                    if rp not in seen:
                        seen.add(rp)
                        candidates.append((rp.stat().st_mtime, rp))

            # Session subdirectories
            for pat in ("ScienceExtreme_nacid_ras_*", "NACID_Audit_*"):
                for sub in root.glob(pat):
                    if not sub.is_dir():
                        continue
                    for fname in ("NACID_RAS_Catalog_Venues.csv", "Dataset_Unified_nacid_ras.xlsx", "NACID_Cleaned.xlsx"):
                        cand = sub / fname
                        if cand.is_file():
                            rp = cand.resolve()
                            if rp not in seen:
                                seen.add(rp)
                                candidates.append((rp.stat().st_mtime, rp))
                            break

    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return candidates[0][1]


def extract_filter_options(df: pd.DataFrame) -> Dict[str, List[str]]:
    """Extract sorted unique Research Areas and NRS statuses present in the loaded catalog."""
    areas_set: set = set()
    nrs_set: set = set()

    if df is not None and not df.empty:
        if "Research_Areas" in df.columns:
            for val in df["Research_Areas"].dropna().astype(str):
                for tok in re.split(r"[;,]+", val):
                    norm = _normalize_area_token(tok)
                    if norm:
                        areas_set.add(norm)
        if "In_NRS" in df.columns:
            for val in df["In_NRS"].dropna().astype(str):
                s = val.strip().upper()
                if s:
                    nrs_set.add(s)

    def _area_sort_key(code: str) -> Tuple[int, int, str]:
        m = re.match(r"^(\d+)\.(\d+)\.?$", code)
        if m:
            return (int(m.group(1)), int(m.group(2)), code)
        return (999, 999, code)

    ordered_nrs = [s for s in ("YES", "INACTIVE", "NO", "NOT_CHECKED") if s in nrs_set]
    for extra in sorted(nrs_set):
        if extra not in ordered_nrs:
            ordered_nrs.append(extra)

    return {
        "areas": sorted(areas_set, key=_area_sort_key),
        "nrs_statuses": ordered_nrs or ["YES", "NO", "NOT_CHECKED"],
        "index_presets": list(INDEX_PRESET_KEYS),
    }


def _match_index_claim(claims_text: str, index_filter: str) -> bool:
    filt = str(index_filter or "").strip()
    if not filt or filt.upper() == "ALL":
        return True
    low = str(claims_text or "").strip().lower()
    if filt.upper() == "ANY_CLAIM":
        return bool(low)
    key = filt.lower()
    synonyms = _INDEX_SYNONYM_MAP.get(key)
    if synonyms:
        return any(tok in low for tok in synonyms)
    return key in low


def filter_catalog_venues(
    df: pd.DataFrame,
    *,
    query: str = "",
    area_code: str = "",
    issn_query: str = "",
    min_mni: int = 0,
    min_records: int = 0,
    index_filter: str = "",
    nrs_status: str = "",
    valid_issn_only: bool = False,
    sort_by: str = "Records_Count",
    ascending: bool = False,
) -> pd.DataFrame:
    """Filter and sort a normalized Catalog_Venues DataFrame across all researcher criteria."""
    if df is None or df.empty:
        return pd.DataFrame(columns=list(CATALOG_COLUMNS))

    work = normalize_catalog_dataframe(df)
    mask = pd.Series(True, index=work.index)

    # 1. Research Area exact token match
    area_clean = str(area_code or "").strip()
    if area_clean and area_clean.upper() not in ("ALL", "ВСИЧКИ"):
        target_area = _normalize_area_token(area_clean).lower()

        def _has_area(val: str) -> bool:
            tokens = {_normalize_area_token(t).lower() for t in re.split(r"[;,]+", str(val or "")) if t.strip()}
            return target_area in tokens

        mask &= work["Research_Areas"].apply(_has_area)

    # 2. ISSN / Primary ID match (hyphen-insensitive)
    issn_clean = str(issn_query or "").strip().lower()
    if issn_clean:
        issn_compact = re.sub(r"[\-\s]", "", issn_clean)

        def _has_issn(row: pd.Series) -> bool:
            raw_id = row["Primary_ID_Raw"] if "Primary_ID_Raw" in row.index else ""
            blob = f"{row['Primary_ID']} {row['ISSN_All']} {raw_id}".lower()
            blob_compact = re.sub(r"[\-\s]", "", blob)
            return (issn_clean in blob) or (bool(issn_compact) and issn_compact in blob_compact)

        mask &= work.apply(_has_issn, axis=1)

    # 3. Minimum MNI recognized count
    if int(min_mni or 0) > 0:
        mask &= work["MNI_Recognized_Count"].fillna(0) >= int(min_mni)

    # 4. Minimum total records count
    if int(min_records or 0) > 0:
        mask &= work["Records_Count"].fillna(0) >= int(min_records)

    # 5. Declared Indexing claim filter
    idx_clean = str(index_filter or "").strip()
    if idx_clean and idx_clean.upper() != "ALL":
        mask &= work["Index_Claims"].apply(lambda txt: _match_index_claim(txt, idx_clean))

    # 6. NRS inclusion status filter
    nrs_clean = str(nrs_status or "").strip().upper()
    if nrs_clean and nrs_clean not in ("ALL", "ВСИЧКИ"):
        mask &= work["In_NRS"].str.upper() == nrs_clean

    # 7. Valid ISSN only
    if valid_issn_only:
        mask &= work["Primary_ID"].str.startswith("ISSN:") | (work["ISSN_All"].str.strip() != "")

    # 8. General free-text query across venue, publisher, IDs, claims, NRS title & MNI
    q_clean = str(query or "").strip().lower()
    if q_clean:
        search_blob = (
            work["Venue_Sample_Name"]
            + " "
            + work["Publisher_Sample"]
            + " "
            + work["Primary_ID"]
            + " "
            + work["ISSN_All"]
            + " "
            + work["Index_Claims"]
            + " "
            + work["NRS_Official_Title"]
            + " "
            + work["MNI_Indicators"]
            + " "
            + work["Publication_Types"]
        ).str.lower()
        mask &= search_blob.str.contains(re.escape(q_clean), regex=True)

    filtered = work[mask].copy()
    if filtered.empty:
        return filtered.reset_index(drop=True)

    col_sort = sort_by if sort_by in filtered.columns else "Records_Count"
    if col_sort in NUMERIC_COLUMNS:
        filtered = filtered.sort_values(
            by=[col_sort, "Records_Count", "Venue_Sample_Name"],
            ascending=[bool(ascending), False, True],
            na_position="last",
        )
    else:
        filtered["_sort_key"] = filtered[col_sort].fillna("").astype(str).str.lower()
        filtered = filtered.sort_values(
            by=["_sort_key", "Records_Count"],
            ascending=[bool(ascending), False],
            na_position="last",
        ).drop(columns=["_sort_key"])

    return filtered.reset_index(drop=True)


def summarize_filtered_catalog(df: pd.DataFrame) -> Dict[str, int]:
    """Return summary KPI metrics for a Catalog_Venues DataFrame."""
    if df is None or df.empty:
        return {
            "venues_count": 0,
            "total_records": 0,
            "mni_venues_count": 0,
            "valid_issn_venues": 0,
            "nrs_yes_count": 0,
        }
    return {
        "venues_count": int(len(df)),
        "total_records": int(pd.to_numeric(df["Records_Count"], errors="coerce").fillna(0).sum()),
        "mni_venues_count": int((pd.to_numeric(df["MNI_Recognized_Count"], errors="coerce").fillna(0) > 0).sum()),
        "valid_issn_venues": int(
            (df["Primary_ID"].fillna("").astype(str).str.startswith("ISSN:") | (df["ISSN_All"].fillna("").astype(str).str.strip() != "")).sum()
        ),
        "nrs_yes_count": int((df["In_NRS"].fillna("").astype(str).str.upper() == "YES").sum()),
    }


def format_year_span(year_min: Any, year_max: Any) -> str:
    """Format Year_Min and Year_Max into a compact display string."""
    y1 = int(float(year_min)) if pd.notna(year_min) and str(year_min).strip() != "" else None
    y2 = int(float(year_max)) if pd.notna(year_max) and str(year_max).strip() != "" else None
    if y1 is not None and y2 is not None:
        return f"{y1}" if y1 == y2 else f"{y1}–{y2}"
    if y1 is not None:
        return str(y1)
    if y2 is not None:
        return str(y2)
    return "—"



def find_latest_nrs_cache(search_roots: Sequence[Union[str, Path]]) -> Optional[Path]:
    """Locate the most recently modified `nrs_cache.json` across search roots."""
    candidates: List[Tuple[float, Path]] = []
    seen: set = set()

    for root_raw in search_roots:
        if not root_raw:
            continue
        root = Path(root_raw)
        if not root.exists():
            continue
        if root.is_file() and root.suffix.lower() == ".json":
            rp = root.resolve()
            if rp not in seen:
                seen.add(rp)
                candidates.append((rp.stat().st_mtime, rp))
            continue
        if root.is_dir():
            direct = root / "nrs_cache.json"
            if direct.is_file():
                rp = direct.resolve()
                if rp not in seen:
                    seen.add(rp)
                    candidates.append((rp.stat().st_mtime, rp))
            for sub in root.glob("ScienceExtreme_nacid_nrs_*"):
                if not sub.is_dir():
                    continue
                cand = sub / "nrs_cache.json"
                if cand.is_file():
                    rp = cand.resolve()
                    if rp not in seen:
                        seen.add(rp)
                        candidates.append((rp.stat().st_mtime, rp))

    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return candidates[0][1]


def _extract_catalog_row_codes(row: pd.Series) -> List[str]:
    """Extract normalized ISSN (XXXX-XXXX) and compact ISBN-10/13 lookup codes from a Catalog_Venues row."""
    codes: List[str] = []
    fields = [row.get("ISSN_All", ""), row.get("Primary_ID", "")]
    if "Primary_ID_Raw" in row.index:
        fields.append(row.get("Primary_ID_Raw", ""))
    for raw_field in fields:
        s = str(raw_field or "").strip()
        if not s:
            continue
        for tok in re.split(r"[;,/\n]+", s):
            t = re.sub(r"(?i)^\s*(?:ISSN_INVALID|ISBN_INVALID|ISSN|ISBN|DOI|NRS)\s*:\s*", "", tok.strip())
            clean = re.sub(r"[^0-9XxХх]", "", t).replace("Х", "X").replace("х", "X").upper()
            if len(clean) == 8:
                fmt = f"{clean[:4]}-{clean[4:]}"
                if is_valid_issn(fmt) and fmt not in codes:
                    codes.append(fmt)
            elif len(clean) == 13 and is_valid_isbn13(clean) and clean not in codes:
                codes.append(clean)
            elif len(clean) == 10 and is_valid_isbn10(clean) and clean not in codes:
                codes.append(clean)
    return codes


def apply_nrs_cache_to_catalog(
    df: pd.DataFrame,
    cache_path: Union[str, Path],
) -> Tuple[pd.DataFrame, Dict[str, int]]:
    """Cross-check a loaded Catalog_Venues DataFrame directly against a local `nrs_cache.json`.

    Updates `In_NRS` (`YES` for active NRS, `INACTIVE` for inactive NRS, `NO` if absent)
    and `NRS_Official_Title` on a normalized copy without re-fetching NACID RAS.
    """
    nrs_lookup = load_nrs_cache(str(cache_path))
    if nrs_lookup is None:
        raise FileNotFoundError(f"NRS cache file not found: {cache_path}")
    if not nrs_lookup:
        raise ValueError(f"NRS cache contains 0 valid ISSN/ISBN entries: {cache_path}")

    out = normalize_catalog_dataframe(df)
    if out.empty:
        return out, {"total": 0, "active": 0, "inactive": 0, "not_in_nrs": 0}

    statuses: List[str] = []
    titles: List[str] = []
    active_cnt = 0
    inactive_cnt = 0
    no_cnt = 0

    for _, row in out.iterrows():
        matched: Optional[Dict[str, Any]] = None
        for code in _extract_catalog_row_codes(row):
            hit = nrs_lookup.get(code)
            if hit is not None:
                # Prefer an active hit if multiple ISSNs exist on the same venue row
                if matched is None or (matched.get("active") is False and hit.get("active") is not False):
                    matched = hit
                if hit.get("active") is True:
                    break
        if matched is not None:
            if matched.get("active") is False:
                statuses.append("INACTIVE")
                inactive_cnt += 1
            else:
                statuses.append("YES")
                active_cnt += 1
            titles.append(str(matched.get("title") or ""))
        else:
            statuses.append("NO")
            titles.append("")
            no_cnt += 1

    out["In_NRS"] = statuses
    out["NRS_Official_Title"] = titles
    return out, {
        "total": int(len(out)),
        "active": active_cnt,
        "inactive": inactive_cnt,
        "not_in_nrs": no_cnt,
    }


def export_filtered_catalog(df: pd.DataFrame, target_path: Union[str, Path]) -> Path:
    """Export filtered Catalog_Venues DataFrame to .xlsx or .csv (UTF-8-SIG; never PDF)."""
    out_path = Path(target_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ext = out_path.suffix.lower()

    if ext == ".csv":
        df.to_csv(out_path, index=False, encoding="utf-8-sig")
        return out_path

    if ext != ".xlsx":
        out_path = out_path.with_suffix(".xlsx")

    sanitized = df.map(excel_safe) if hasattr(df, "map") else df.applymap(excel_safe)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Catalog_Venues_Filtered"

    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")

    headers = list(sanitized.columns)
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for row in sanitized.itertuples(index=False, name=None):
        append_literal_row(ws, list(row))

    ws.freeze_panes = "A2"
    for col_idx, col_name in enumerate(headers, start=1):
        max_len = len(str(col_name))
        for row_idx in range(2, min(len(sanitized) + 2, 200)):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, min(55, len(str(val))))
        col_letter = openpyxl.utils.get_column_letter(col_idx)
        ws.column_dimensions[col_letter].width = max(12, min(56, max_len + 3))

    wb.save(out_path)
    return out_path
