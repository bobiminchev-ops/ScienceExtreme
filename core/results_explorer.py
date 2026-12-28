"""Headless universal results explorer engine for all 11 ScienceExtreme platforms.

Handles fast CSV/XLSX loading, session auto-discovery, platform-aware presets
(Booking, Google Maps + ReviewExtreme, Eurostat, NTR, NSI, OECD, EU Dashboard, NACID),
filtering, sorting, pagination (keeping GUI memory constant), ISBN repair, and export.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
import pandas as pd

from core.isbn_utils import detect_isbn_columns, extract_copyable_id, repair_isbn_in_dataframe


SESSION_GLOB_BY_PLATFORM: Dict[str, Tuple[str, ...]] = {
    "booking": ("ScienceExtreme_booking_*", "ScienceExtreme_20*"),
    "google_maps": ("ScienceExtreme_google_maps_*",),
    "eurostat_aviation": ("ScienceExtreme_eurostat_aviation_*",),
    "eurostat_tourism": ("ScienceExtreme_eurostat_tourism_*",),
    "eurostat_business": ("ScienceExtreme_eurostat_business_*",),
    "ntr_bulgaria": ("ScienceExtreme_ntr_bulgaria_*",),
    "nsi_bulgaria": ("ScienceExtreme_nsi_bulgaria_*",),
    "oecd_tourism": ("ScienceExtreme_oecd_tourism_*",),
    "eu_tourism_dashboard": ("ScienceExtreme_eu_tourism_dashboard_*",),
    "nacid_ras": ("ScienceExtreme_nacid_ras_*", "NACID_Audit_*"),
    "nacid_nrs": ("ScienceExtreme_nacid_nrs_*",),
}

PREFERRED_COLUMNS: Dict[str, Tuple[str, ...]] = {
    "booking": (
        "Record_ID", "Destination", "Property_Name", "Property_Type", "Star_Category",
        "Overall_Rating_Norm_10", "Review_Count", "ADR_EUR", "Distance_Center_km",
        "Virtual_Reception_Class", "Urban_Vacation_Class", "Geo_Audit_Flag",
    ),
    "google_maps": (
        "Record_ID", "Destination", "Property_Name", "Property_Type",
        "Overall_Rating_Raw", "Overall_Rating_Norm_10", "Review_Count",
        "Official_Website", "Latitude", "Longitude", "Geo_Audit_Flag",
    ),
    "reviews": (
        "Record_ID", "Property_Name", "Review_Date", "Rating_Score", "Has_Text",
        "Reviewer_Country", "Review_Title", "Positive_Text", "Negative_Text", "Has_Owner_Reply",
    ),
    "ntr_bulgaria": (
        "UIK", "Property_Name", "Property_Type", "Star_Category", "Municipality",
        "Settlement", "Rooms", "Beds", "Owner_Equals_Operator", "Status",
    ),
    "nacid_nrs": (
        "Primary_ID", "ISSN", "ISBN", "Title", "Publisher", "Status", "Research_Areas", "Period",
    ),
    "nacid_ras": (
        "Primary_ID", "Venue_Sample_Name", "Title", "Research_Areas", "Year",
        "Records_Count", "MNI_Recognized_Count", "Index_Claims", "In_NRS",
    ),
}

FILTER1_CANDIDATES: Tuple[str, ...] = (
    "Virtual_Reception_Class", "Municipality", "Property_Type", "Destination",
    "Geo_Code", "Country", "Country_Code", "Research_Areas", "Status",
    "Pillar", "Has_Text", "Area", "Province",
)
FILTER2_CANDIDATES: Tuple[str, ...] = (
    "Geo_Audit_Flag", "Star_Category", "Owner_Equals_Operator", "Urban_Vacation_Class",
    "Has_Owner_Reply", "Year", "Indicator", "Indicator_Code", "In_NRS",
    "Extraction_Status", "Dataset", "NUTS_Level",
)


def _excel_safe_cell(val: Any) -> Any:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    if isinstance(val, str):
        cleaned = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F]", "", val)
        if cleaned and cleaned[0] in ("=", "+", "-", "@"):
            return "'" + cleaned
        return cleaned
    return val


def _table_priority(name: str) -> Tuple[int, str]:
    low = name.lower()
    if "dataset_unified" in low or "ntr_accommodations" in low:
        return (0, low)
    if "nrs_editions" in low or "catalog_venues" in low:
        return (1, low)
    if "monthly" in low or "wide_panel" in low or "summary_panel" in low or "macro_business" in low:
        return (2, low)
    if "reviewextreme" in low or "reviews" in low:
        return (3, low)
    if "cleaned_publications" in low or "annual" in low or "regional" in low:
        return (4, low)
    if "summary" in low or "audit" in low:
        return (6, low)
    if "codebook" in low or "audit_log" in low:
        return (9, low)
    return (5, low)


def discover_session_tables(source_path: Union[str, Path]) -> List[Dict[str, Any]]:
    """Return list of loadable tables (`label`, `path`, `sheet`, `kind`) from a session dir or file."""
    p = Path(source_path)
    tables: List[Dict[str, Any]] = []

    if p.is_file():
        ext = p.suffix.lower()
        if ext == ".csv":
            tables.append({"label": p.stem, "path": p, "sheet": None, "kind": "csv"})
            # If user opens a CSV inside a ScienceExtreme session folder, also list sibling CSVs (e.g. ReviewExtreme)
            parent = p.parent
            if parent.is_dir() and (
                parent.name.startswith("ScienceExtreme_") or parent.name.startswith("NACID_Audit_")
            ):
                siblings = [
                    f for f in parent.glob("*.csv")
                    if f.is_file() and f.resolve() != p.resolve() and not f.name.startswith("Anonymization_Key")
                ]
                siblings.sort(key=lambda f: _table_priority(f.name))
                for f in siblings:
                    tables.append({"label": f.stem, "path": f, "sheet": None, "kind": "csv"})
        elif ext in (".xlsx", ".xlsm"):
            wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
            try:
                sheets = list(wb.sheetnames)
            finally:
                wb.close()
            for sh in sheets:
                tables.append({"label": f"{p.stem} :: {sh}", "path": p, "sheet": sh, "kind": "xlsx"})
        return tables

    if not p.is_dir():
        return tables

    csv_files = [
        f for f in p.glob("*.csv")
        if f.is_file() and not f.name.startswith("Anonymization_Key")
    ]
    csv_files.sort(key=lambda f: _table_priority(f.name))
    for f in csv_files:
        tables.append({"label": f.stem, "path": f, "sheet": None, "kind": "csv"})

    if not tables:
        xlsx_files = [
            f for f in p.glob("*.xlsx")
            if f.is_file() and not f.name.startswith("Anonymization_Key")
        ]
        xlsx_files.sort(key=lambda f: _table_priority(f.name))
        for xf in xlsx_files:
            try:
                wb = openpyxl.load_workbook(xf, read_only=True, data_only=True)
                try:
                    sheets = list(wb.sheetnames)
                finally:
                    wb.close()
            except Exception:
                continue
            for sh in sheets:
                tables.append({"label": f"{xf.stem} :: {sh}", "path": xf, "sheet": sh, "kind": "xlsx"})
    return tables


def find_latest_session_dir(
    platform_id: str,
    search_roots: Sequence[Union[str, Path]],
) -> Optional[Path]:
    """Find the most recent session directory strictly matching the active platform_id.

    Never falls back to another platform's session folder so connectors stay cleanly isolated.
    """
    pid = str(platform_id or "").strip()
    patterns = SESSION_GLOB_BY_PLATFORM.get(pid, (f"ScienceExtreme_{pid}_*",) if pid else ())
    candidates: List[Tuple[float, Path]] = []
    seen: set = set()

    for root_raw in search_roots:
        if not root_raw:
            continue
        root = Path(root_raw)
        if not root.is_dir():
            continue
        for pat in patterns:
            for sub in root.glob(pat):
                if not sub.is_dir():
                    continue
                # Guard legacy Booking pattern so it matches only timestamp folders like ScienceExtreme_20261228_120000
                if pat == "ScienceExtreme_20*" and not re.match(r"^ScienceExtreme_20\d{6}_", sub.name):
                    continue
                rp = sub.resolve()
                if rp in seen:
                    continue
                if discover_session_tables(rp):
                    seen.add(rp)
                    candidates.append((rp.stat().st_mtime, rp))

    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return candidates[0][1]


def load_table(table_entry: Dict[str, Any]) -> pd.DataFrame:
    """Load a discovered CSV or Excel sheet into a clean DataFrame."""
    path = Path(table_entry["path"])
    sheet = table_entry.get("sheet")
    if path.suffix.lower() == ".csv":
        try:
            df = pd.read_csv(path, encoding="utf-8-sig", low_memory=False)
        except pd.errors.EmptyDataError:
            return pd.DataFrame()
        except UnicodeDecodeError:
            df = pd.read_csv(path, encoding="utf-8", low_memory=False)
    else:
        df = pd.read_excel(path, sheet_name=sheet or 0, engine="openpyxl")
    df.columns = [str(c).strip() for c in df.columns]
    return df.reset_index(drop=True)


def infer_table_profile(platform_id: str, table_label: str, df: pd.DataFrame) -> str:
    low_lbl = str(table_label or "").lower()
    cols_low = {c.lower() for c in df.columns}
    if "review" in low_lbl or ("positive_text" in cols_low and "negative_text" in cols_low) or "review_text" in cols_low:
        return "reviews"
    return platform_id


def select_display_columns(
    df: pd.DataFrame,
    platform_id: str,
    table_label: str = "",
    max_cols: Optional[int] = None,
) -> List[str]:
    """Order columns with platform-preferred columns first, showing all columns by default.

    Showing all columns (rather than truncating at 11) ensures horizontal scrolling covers
    the full dataset (e.g., all 27 Eurostat columns or 25+ Booking/NTR columns).
    """
    if df is None or df.empty:
        return []
    profile = infer_table_profile(platform_id, table_label, df)
    prefs = PREFERRED_COLUMNS.get(profile, ())
    chosen: List[str] = []
    for c in prefs:
        if c in df.columns and c not in chosen:
            chosen.append(c)
            raw_pair = f"{c}_Raw"
            if raw_pair in df.columns and raw_pair not in chosen:
                chosen.append(raw_pair)
    for c in df.columns:
        if c not in chosen:
            chosen.append(c)
    if max_cols is not None and max_cols > 0:
        return chosen[:max_cols]
    return chosen


def compute_column_widths(
    df: pd.DataFrame,
    columns: Sequence[str],
    *,
    min_width: int = 90,
    max_width: int = 300,
    sample_rows: int = 120,
) -> Dict[str, int]:
    """Estimate readable pixel widths for ttk.Treeview columns (used with stretch=False)."""
    widths: Dict[str, int] = {}
    sample = df.head(sample_rows) if (df is not None and not df.empty) else None
    for col in columns:
        max_chars = len(str(col))
        if sample is not None and col in sample.columns:
            for val in sample[col].dropna().tolist():
                s = str(val).replace("\n", " ").strip()
                if s:
                    max_chars = max(max_chars, min(42, len(s)))
        px = max(min_width, min(max_width, int(max_chars * 8.2) + 28))
        widths[str(col)] = px
    return widths


def pick_filter_columns(df: pd.DataFrame) -> Tuple[Optional[str], Optional[str]]:
    """Auto-select up to 2 categorical/low-cardinality columns for quick dropdown filters."""
    if df is None or df.empty:
        return None, None

    def _is_good_filter_col(col: str) -> bool:
        if col not in df.columns:
            return False
        nunique = int(df[col].dropna().astype(str).str.strip().replace("", pd.NA).dropna().nunique())
        return 1 <= nunique <= 350

    col1: Optional[str] = None
    for cand in FILTER1_CANDIDATES:
        if _is_good_filter_col(cand):
            col1 = cand
            break

    col2: Optional[str] = None
    for cand in FILTER2_CANDIDATES:
        if cand != col1 and _is_good_filter_col(cand):
            col2 = cand
            break

    if col1 is None or col2 is None:
        for col in df.columns:
            if col in (col1, col2) or col.endswith("_Raw"):
                continue
            nunique = int(df[col].dropna().astype(str).str.strip().replace("", pd.NA).dropna().nunique())
            if 2 <= nunique <= 60:
                if col1 is None:
                    col1 = col
                elif col2 is None:
                    col2 = col
                    break
    return col1, col2


def get_unique_filter_values(df: pd.DataFrame, col: Optional[str], limit: int = 300) -> List[str]:
    if df is None or df.empty or not col or col not in df.columns:
        return []
    vals = df[col].dropna().astype(str).str.strip()
    vals = vals[vals != ""].unique().tolist()
    vals.sort(key=lambda s: s.lower())
    return vals[:limit]


def filter_and_sort_dataframe(
    df: pd.DataFrame,
    *,
    query: str = "",
    filter1_col: Optional[str] = None,
    filter1_val: str = "",
    filter2_col: Optional[str] = None,
    filter2_val: str = "",
    sort_by: Optional[str] = None,
    ascending: bool = True,
) -> pd.DataFrame:
    """Fast vectorized filtering and sorting across any ScienceExtreme DataFrame."""
    if df is None or df.empty:
        return pd.DataFrame() if df is None else df.copy()

    mask = pd.Series(True, index=df.index)

    if filter1_col and filter1_col in df.columns and filter1_val:
        mask &= df[filter1_col].fillna("").astype(str).str.strip() == filter1_val

    if filter2_col and filter2_col in df.columns and filter2_val:
        mask &= df[filter2_col].fillna("").astype(str).str.strip() == filter2_val

    q = str(query or "").strip().lower()
    if q:
        q_escaped = re.escape(q)
        q_compact = re.sub(r"[\-\s]", "", q)
        row_hit = pd.Series(False, index=df.index)
        for col in df.columns:
            s = df[col].fillna("").astype(str).str.lower()
            hit = s.str.contains(q_escaped, regex=True)
            if ("isbn" in col.lower() or "issn" in col.lower() or col.lower() == "primary_id") and q_compact:
                hit |= s.str.replace(r"[\-\s]", "", regex=True).str.contains(re.escape(q_compact), regex=True)
            row_hit |= hit
        mask &= row_hit

    filtered = df[mask].copy()
    if filtered.empty:
        return filtered.reset_index(drop=True)

    if sort_by and sort_by in filtered.columns:
        num = pd.to_numeric(filtered[sort_by], errors="coerce")
        if num.notna().sum() >= max(1, int(0.5 * filtered[sort_by].notna().sum())):
            filtered["_sort_num"] = num
            filtered = filtered.sort_values(by="_sort_num", ascending=bool(ascending), na_position="last").drop(
                columns=["_sort_num"]
            )
        else:
            filtered["_sort_txt"] = filtered[sort_by].fillna("").astype(str).str.lower()
            filtered = filtered.sort_values(by="_sort_txt", ascending=bool(ascending), na_position="last").drop(
                columns=["_sort_txt"]
            )
    return filtered.reset_index(drop=True)


def slice_page(df: pd.DataFrame, page: int, page_size: int = 200) -> Tuple[pd.DataFrame, int, int]:
    """Return `(page_df, clamped_page_1based, total_pages)` so Treeview renders at most `page_size` rows."""
    if df is None or df.empty:
        return pd.DataFrame(), 1, 1
    ps = max(10, int(page_size))
    total_pages = max(1, (len(df) + ps - 1) // ps)
    cur_page = max(1, min(int(page), total_pages))
    start = (cur_page - 1) * ps
    end = start + ps
    return df.iloc[start:end], cur_page, total_pages


def summarize_table_kpi(
    df_filtered: pd.DataFrame,
    total_rows: int,
    platform_id: str,
    table_label: str = "",
    lang: str = "bg",
) -> str:
    """Build a concise platform-aware KPI summary line for the filtered subset."""
    shown = len(df_filtered)
    is_bg = lang == "bg"
    if shown == 0:
        return f"Записи: 0 / {total_rows}" if is_bg else f"Rows: 0 / {total_rows}"

    profile = infer_table_profile(platform_id, table_label, df_filtered)
    parts: List[str] = [
        (f"Записи: {shown} / {total_rows}" if is_bg else f"Rows: {shown} / {total_rows}")
    ]

    if profile in ("booking", "google_maps"):
        if "ADR_EUR" in df_filtered.columns:
            adr = pd.to_numeric(df_filtered["ADR_EUR"], errors="coerce").dropna()
            if not adr.empty:
                parts.append(f"{'Среден ADR' if is_bg else 'Avg ADR'}: {adr.mean():.1f} €")
        rating_col = (
            "Overall_Rating_Norm_10" if "Overall_Rating_Norm_10" in df_filtered.columns
            else ("Overall_Rating_Raw" if "Overall_Rating_Raw" in df_filtered.columns else None)
        )
        if rating_col:
            rt = pd.to_numeric(df_filtered[rating_col], errors="coerce").dropna()
            if not rt.empty:
                parts.append(f"{'Средна оценка' if is_bg else 'Avg Rating'}: {rt.mean():.2f}")
        if "Virtual_Reception_Class" in df_filtered.columns:
            vr = df_filtered["Virtual_Reception_Class"].fillna("").astype(str).str.lower()
            vr_cnt = int(vr.isin(["hybrid", "staffless", "хибридна", "виртуална"]).sum())
            parts.append(f"{'Хибридни/Вирт.' if is_bg else 'Hybrid/Staffless'}: {vr_cnt}")
        if "Official_Website" in df_filtered.columns:
            web_cnt = int((df_filtered["Official_Website"].fillna("").astype(str).str.strip() != "").sum())
            parts.append(f"{'С уебсайт' if is_bg else 'With Website'}: {web_cnt}")

    elif profile == "reviews":
        if "Has_Text" in df_filtered.columns:
            txt_cnt = int((pd.to_numeric(df_filtered["Has_Text"], errors="coerce").fillna(0) > 0).sum())
            parts.append(f"{'С текст' if is_bg else 'With Text'}: {txt_cnt}")
        if "Has_Owner_Reply" in df_filtered.columns:
            rep_cnt = int((pd.to_numeric(df_filtered["Has_Owner_Reply"], errors="coerce").fillna(0) > 0).sum())
            parts.append(f"{'С отговор' if is_bg else 'With Reply'}: {rep_cnt}")
        for rcol in ("Rating_Score", "Review_Rating", "Score"):
            if rcol in df_filtered.columns:
                rt = pd.to_numeric(df_filtered[rcol], errors="coerce").dropna()
                if not rt.empty:
                    parts.append(f"{'Средна оценка' if is_bg else 'Avg Score'}: {rt.mean():.2f}")
                break

    elif profile == "ntr_bulgaria":
        if "Rooms" in df_filtered.columns:
            rooms = int(pd.to_numeric(df_filtered["Rooms"], errors="coerce").fillna(0).sum())
            parts.append(f"{'Стаи' if is_bg else 'Rooms'}: {rooms:,}".replace(",", " "))
        if "Beds" in df_filtered.columns:
            beds = int(pd.to_numeric(df_filtered["Beds"], errors="coerce").fillna(0).sum())
            parts.append(f"{'Легла' if is_bg else 'Beds'}: {beds:,}".replace(",", " "))
        if "Owner_Equals_Operator" in df_filtered.columns:
            eq = df_filtered["Owner_Equals_Operator"].fillna("").astype(str).str.upper()
            eq_cnt = int(eq.isin(["YES", "TRUE", "1", "ДА"]).sum())
            parts.append(f"Owner=Operator: {eq_cnt}")

    else:
        parts.append(f"{'Колони' if is_bg else 'Columns'}: {len(df_filtered.columns)}")
        if "Year" in df_filtered.columns:
            yrs = pd.to_numeric(df_filtered["Year"], errors="coerce").dropna()
            if not yrs.empty:
                parts.append(f"{'Период' if is_bg else 'Years'}: {int(yrs.min())}–{int(yrs.max())}")

    return "  |  ".join(parts)


def extract_row_actions(record: Dict[str, Any]) -> Dict[str, Any]:
    """Extract smart copy targets (ISSN/ISBN, URL, GPS) for the selected row."""
    lower_map = {str(k).lower(): v for k, v in record.items()}

    primary_id = record.get("Primary_ID", lower_map.get("primary_id", ""))
    issn_all = (
        record.get("ISSN_All")
        or record.get("ISSN")
        or lower_map.get("issn_all")
        or lower_map.get("issn")
        or lower_map.get("issn_print")
        or lower_map.get("issn_online")
        or ""
    )
    isbn_val = (
        record.get("ISBN")
        or lower_map.get("isbn")
        or lower_map.get("isbn_13")
        or lower_map.get("isbn_10")
        or ""
    )

    id_code, id_kind, id_valid = extract_copyable_id(
        primary_id=primary_id,
        issn_all=issn_all,
        isbn_val=isbn_val,
    )
    if id_kind not in ("ISBN", "ISSN"):
        id_code, id_kind, id_valid = "", "", True

    url_val = ""
    for k in ("Property_URL", "URL", "Official_Website", "Source_URL", "Link"):
        v = str(record.get(k) or "").strip()
        if v.startswith("http://") or v.startswith("https://"):
            url_val = v
            break

    gps_val = ""
    lat = record.get("Latitude")
    lon = record.get("Longitude")
    if lat is not None and lon is not None and not (pd.isna(lat) or pd.isna(lon)):
        lat_s, lon_s = str(lat).strip(), str(lon).strip()
        if lat_s and lon_s:
            gps_val = f"{lat_s}, {lon_s}"

    return {
        "id_code": id_code,
        "id_kind": id_kind,
        "id_valid": id_valid,
        "url": url_val,
        "gps": gps_val,
    }


def export_filtered_dataframe(df: pd.DataFrame, target_path: Union[str, Path]) -> Path:
    """Export filtered results to .xlsx or .csv (UTF-8-SIG; never PDF)."""
    out_path = Path(target_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.suffix.lower() == ".csv":
        df.to_csv(out_path, index=False, encoding="utf-8-sig")
        return out_path

    if out_path.suffix.lower() != ".xlsx":
        out_path = out_path.with_suffix(".xlsx")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Filtered_Results"

    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")

    headers = [str(c) for c in df.columns]
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for row in df.itertuples(index=False, name=None):
        ws.append([_excel_safe_cell(v) for v in row])

    ws.freeze_panes = "A2"
    for col_idx, col_name in enumerate(headers, start=1):
        max_len = len(col_name)
        for row_idx in range(2, min(len(df) + 2, 150)):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, min(52, len(str(val))))
        ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = max(11, min(54, max_len + 3))

    wb.save(out_path)
    return out_path
