"""Official National Statistical Institute of Bulgaria (NSI Open Data / Infostat) connector for ScienceExtreme v1.6.2 (v16).

100% Authentic Official NSI Open Data Only — Zero Browser Required, Zero Guessing.
Direct HTTPS client for:
  - Data CSV:      https://www.nsi.bg/opendata/getopendata.php?l=bg&id={id}
  - Fields CSV:    https://www.nsi.bg/opendata/getfields.php?l=bg&id={id}
  - Codelists CSV: https://www.nsi.bg/opendata/getcodelists.php?l=bg&id={id}

Features:
  - Automatic cp1251 / UTF-8-SIG decoding (NSI serves codelists/fields in Windows-1251 and data in ASCII/cp1251)
  - Exact NSI period parser supporting annual ('2025'), Roman-numeral monthly ('2025I'..'2025XII'),
    and quarterly ('2025Q1'..'2025Q4' / '2025-Q1') periods
  - Clean handling of NSI confidential / missing markers ('..', '-', 'c', 'с') -> NaN (never text in numeric cols)
  - Specialized SPSS-ready Tourism panels for ID=1363 (MN_ACTIVITY, all 28 NUTS 3 oblasts, monthly & annual):
      * Tourism_Monthly_Panel: Establishments, Beds, Bed-nights, Arrivals, Nights, Revenue (BGN + EUR @ 1.95583),
        Bed_Occupancy_Pct, ALOS, Foreign_Nights_Share_Pct, Rev_Per_Night_BGN & Rev_Per_Night_EUR
      * Tourism_Annual_SCI_Panel: Official annual totals + SCI_Summer_Pct, SCI_Winter_Pct, Peak_Month,
        Summer_To_Winter_Beds_Ratio, YoY_Nights_Pct, YoY_Revenue_EUR_Pct
  - Universal Multi-Dataset Tidy decoder (NSI_MultiDataset_Tidy) for Business/Wages/DMA, Regional Investments/Labor,
    265-Municipality Population (ID=1169), Museums (ID=844), and ANY custom NSI Open Data ID (1..3000+).
"""

from __future__ import annotations

import asyncio
import csv
import gzip
import io
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import pandas as pd

from connectors.base_connector import BaseConnector
from connectors.eurostat_aviation.connector import _build_ssl_context
from connectors.eurostat_tourism.connector import classify_geo_level
from core.geo_scope import bg_to_latin


BGN_PER_EUR_FIXED = 1.95583

# Order-safe Roman numeral month map for NSI Open Data periods ('2025I' .. '2025XII')
_ROMAN_MONTHS: Dict[str, int] = {
    "XII": 12, "XI": 11, "X": 10, "IX": 9, "VIII": 8, "VII": 7,
    "VI": 6, "V": 5, "IV": 4, "III": 3, "II": 2, "I": 1,
}

_ROMAN_RE = re.compile(r"^(\d{4})\s*(XII|XI|IX|VIII|VII|VI|IV|III|II|X|V|I)$")
_ANNUAL_RE = re.compile(r"^(\d{4})$")
_QUARTER_RE = re.compile(r"^(\d{4})\s*[-_/]?\s*(?:Q|Т|TR|K)?\s*([1-4])$", re.IGNORECASE)
_ISO_MONTH_RE = re.compile(r"^(\d{4})[-M](\d{2})$", re.IGNORECASE)
_NSI_MISSING_MARKERS = {"", "..", "...", "-", "—", "–", ".", "c", "с", "x", "х", "null", "n/a", "na"}


def decode_nsi_bytes(raw: bytes) -> str:
    """Decode NSI Open Data CSV bytes cleanly (UTF-8-SIG/UTF-8 first, then Windows-1251 cp1251)."""
    if not raw:
        return ""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1251", errors="replace")


def parse_nsi_numeric(raw_val: Any) -> Optional[float]:
    """Parse NSI ValueColumn cleanly; convert confidential/missing markers ('..', '-', 'с') to None."""
    if raw_val is None or isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, (int, float)):
        return None if pd.isna(raw_val) else float(raw_val)
    s = str(raw_val).replace("\u00a0", "").strip()
    if s.lower() in _NSI_MISSING_MARKERS:
        return None
    s = s.replace(" ", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def parse_nsi_period(raw_period: Any) -> Optional[Dict[str, Any]]:
    """Parse NSI `periods` string into structured dict:
      {year, month, quarter, freq ('A'|'M'|'Q'), time_period, date}
    Supports '2025', '2025I'..'2025XII', '2025Q1'..'2025Q4', '2025-01', '2025M01'.
    """
    if raw_period is None:
        return None
    s = str(raw_period).strip()
    if not s:
        return None

    m_ann = _ANNUAL_RE.match(s)
    if m_ann:
        y = int(m_ann.group(1))
        return {"year": y, "month": None, "quarter": None, "freq": "A", "time_period": f"{y:04d}", "date": f"{y:04d}-01-01"}

    m_rom = _ROMAN_RE.match(s.upper())
    if m_rom:
        y = int(m_rom.group(1))
        mo = _ROMAN_MONTHS[m_rom.group(2)]
        return {"year": y, "month": mo, "quarter": (mo - 1) // 3 + 1, "freq": "M", "time_period": f"{y:04d}-{mo:02d}", "date": f"{y:04d}-{mo:02d}-01"}

    m_iso = _ISO_MONTH_RE.match(s)
    if m_iso:
        y, mo = int(m_iso.group(1)), int(m_iso.group(2))
        if 1 <= mo <= 12:
            return {"year": y, "month": mo, "quarter": (mo - 1) // 3 + 1, "freq": "M", "time_period": f"{y:04d}-{mo:02d}", "date": f"{y:04d}-{mo:02d}-01"}

    m_q = _QUARTER_RE.match(s)
    if m_q:
        y, q = int(m_q.group(1)), int(m_q.group(2))
        mo_start = (q - 1) * 3 + 1
        return {"year": y, "month": None, "quarter": q, "freq": "Q", "time_period": f"{y:04d}-Q{q}", "date": f"{y:04d}-{mo_start:02d}-01"}

    # Fallback: extract leading 4-digit year (e.g. "2024 г.")
    m_y = re.match(r"^(\d{4})\b", s)
    if m_y:
        y = int(m_y.group(1))
        return {"year": y, "month": None, "quarter": None, "freq": "A", "time_period": s, "date": f"{y:04d}-01-01"}

    return None


def parse_nsi_fields_csv(text: str) -> Dict[str, Dict[str, str]]:
    """Parse getfields.php CSV into {col_name: {bg, en}}."""
    out: Dict[str, Dict[str, str]] = {}
    if not text or not text.strip():
        return out
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    for row in rows[1:]:
        if len(row) >= 2 and row[0].strip():
            col = row[0].strip()
            out[col] = {
                "bg": row[1].strip() if len(row) > 1 else col,
                "en": row[2].strip() if len(row) > 2 else (row[1].strip() if len(row) > 1 else col),
            }
    return out


def parse_nsi_codelists_csv(text: str) -> Dict[str, Dict[str, Dict[str, str]]]:
    """Parse getcodelists.php CSV into {codelist_name: {code: {bg, en}}}."""
    out: Dict[str, Dict[str, Dict[str, str]]] = {}
    if not text or not text.strip():
        return out
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    for row in rows[1:]:
        if len(row) < 3:
            continue
        cl_name = row[0].strip()
        code = row[1].strip()
        bg_lbl = row[2].strip() if len(row) > 2 else code
        en_lbl = row[3].strip() if len(row) > 3 else bg_lbl
        if not cl_name or not code:
            continue
        out.setdefault(cl_name, {})[code] = {"bg": bg_lbl, "en": en_lbl}
    return out


def parse_nsi_data_csv(text: str) -> List[Dict[str, str]]:
    """Parse getopendata.php CSV into list of dicts."""
    if not text or not text.strip():
        return []
    reader = csv.DictReader(io.StringIO(text))
    return [dict(r) for r in reader if r]


# Official Indicator code mapping for NSI ID=1363 (MN_ACTIVITY)
_MN_IND_MAP = {
    "3.5.2.5": "Establishments",
    "3.5.2.4": "Bed_Places",
    "3.5.2.6": "Available_Bed_Nights",
    "3.5.2.1": "Arrivals_Total",
    "3.5.2.1.1": "Arrivals_Domestic",
    "3.5.2.1.2": "Arrivals_Foreign",
    "3.5.2.2": "Nights_Total",
    "3.5.2.2.1": "Nights_Domestic",
    "3.5.2.2.2": "Nights_Foreign",
    "3.5.2.3": "Revenue_Total_BGN",
    "3.5.2.3.1": "Revenue_Domestic_BGN",
    "3.5.2.3.2": "Revenue_Foreign_BGN",
}


def build_nsi_tourism_1363_dataframes(
    data_rows: List[Dict[str, str]],
    codelists: Dict[str, Dict[str, Dict[str, str]]],
    selected_geos: Optional[Set[str]] = None,
    start_year: int = 2015,
    end_year: int = 2026,
    bgn_per_eur: float = BGN_PER_EUR_FIXED,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Transform NSI ID=1363 (MN_ACTIVITY) into 3 SPSS-ready DataFrames:
      1. df_monthly  (Tourism_Monthly_Panel — monthly by NUTS 3/2/1/Country + BGN/EUR revenue + occupancy + ALOS)
      2. df_annual   (Tourism_Annual_SCI_Panel — official annual totals + SCI_summer, SCI_winter, bed ratios, YoY)
      3. df_long     (Long_Raw_NSI_Tourism — 1-to-1 transparent audit rows)
    """
    nuts_cl = codelists.get("NUTS", {})
    ind_cl = codelists.get("Indicators", {})
    unit_cl = codelists.get("Units", {})

    long_records: List[Dict[str, Any]] = []
    monthly_map: Dict[Tuple[str, int, int], Dict[str, Any]] = {}
    annual_official_map: Dict[Tuple[str, int], Dict[str, Any]] = {}

    def _geo_info(code: str) -> Tuple[str, str, str]:
        c = (code or "").strip().upper()
        info = nuts_cl.get(c, {})
        bg = info.get("bg") or c
        en = info.get("en") or bg
        lvl = classify_geo_level(c)
        return bg, en, lvl

    def _empty_slot(geo: str, bg_name: str, en_name: str, lvl: str, year: int, month: Optional[int], tp: str, iso_dt: str) -> Dict[str, Any]:
        slot: Dict[str, Any] = {
            "Geo_Code": geo,
            "Geo_Name_BG": bg_name,
            "Geo_Name_EN": en_name,
            "Geo_Level": lvl,
            "Year": year,
        }
        if month is not None:
            slot["Month"] = month
            slot["Time_Period"] = tp
            slot["Date"] = iso_dt
        for col in (
            "Establishments", "Bed_Places", "Available_Bed_Nights",
            "Arrivals_Total", "Arrivals_Domestic", "Arrivals_Foreign",
            "Nights_Total", "Nights_Domestic", "Nights_Foreign",
            "Revenue_Total_BGN", "Revenue_Domestic_BGN", "Revenue_Foreign_BGN",
        ):
            slot[col] = None
        return slot

    for r in data_rows:
        geo = str(r.get("NUTS") or "").strip().upper()
        if not geo:
            continue
        if selected_geos and geo not in selected_geos:
            continue

        p_info = parse_nsi_period(r.get("periods"))
        if not p_info:
            continue
        year = p_info["year"]
        if year < start_year or year > end_year:
            continue

        ind_code = str(r.get("Indicators") or "").strip()
        unit_code = str(r.get("Units") or "").strip()
        val = parse_nsi_numeric(r.get("ValueColumn"))
        bg_name, en_name, lvl = _geo_info(geo)

        ind_meta = ind_cl.get(ind_code, {})
        unit_meta = unit_cl.get(unit_code, {})

        long_records.append({
            "Geo_Code": geo,
            "Geo_Name_BG": bg_name,
            "Geo_Level": lvl,
            "Freq": p_info["freq"],
            "Time_Period": p_info["time_period"],
            "Year": year,
            "Month": p_info["month"],
            "Date": p_info["date"],
            "Indicator_Code": ind_code,
            "Indicator_BG": ind_meta.get("bg") or ind_code,
            "Indicator_EN": ind_meta.get("en") or ind_code,
            "Unit_Code": unit_code,
            "Unit_BG": unit_meta.get("bg") or unit_code,
            "Raw_Period": str(r.get("periods") or ""),
            "Value": val,
        })

        col_target = _MN_IND_MAP.get(ind_code)
        if not col_target or val is None:
            continue

        if p_info["freq"] == "M" and p_info["month"] is not None:
            mk = (geo, year, p_info["month"])
            if mk not in monthly_map:
                monthly_map[mk] = _empty_slot(geo, bg_name, en_name, lvl, year, p_info["month"], p_info["time_period"], p_info["date"])
            monthly_map[mk][col_target] = val
        elif p_info["freq"] == "A":
            ak = (geo, year)
            if ak not in annual_official_map:
                annual_official_map[ak] = _empty_slot(geo, bg_name, en_name, lvl, year, None, p_info["time_period"], p_info["date"])
            annual_official_map[ak][col_target] = val

    long_cols = [
        "Geo_Code", "Geo_Name_BG", "Geo_Level", "Freq", "Time_Period", "Year", "Month", "Date",
        "Indicator_Code", "Indicator_BG", "Indicator_EN", "Unit_Code", "Unit_BG", "Raw_Period", "Value",
    ]
    if not long_records:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(columns=long_cols)

    df_long = pd.DataFrame(long_records, columns=long_cols).sort_values(
        by=["Geo_Level", "Geo_Code", "Date", "Freq", "Indicator_Code"]
    ).reset_index(drop=True)

    # Helper to enrich EUR + occupancy + ALOS + rev/night on both monthly and annual rows
    def _enrich_tourism_metrics(row: Dict[str, Any]) -> None:
        rb = row["Revenue_Total_BGN"]
        rd = row["Revenue_Domestic_BGN"]
        rf = row["Revenue_Foreign_BGN"]
        row["Revenue_Total_EUR"] = round(rb / bgn_per_eur, 2) if rb is not None else None
        row["Revenue_Domestic_EUR"] = round(rd / bgn_per_eur, 2) if rd is not None else None
        row["Revenue_Foreign_EUR"] = round(rf / bgn_per_eur, 2) if rf is not None else None

        nt, bn = row["Nights_Total"], row["Available_Bed_Nights"]
        at, af = row["Arrivals_Total"], row["Arrivals_Foreign"]
        nf = row["Nights_Foreign"]

        row["Bed_Occupancy_Pct"] = round(nt / bn * 100.0, 2) if (nt is not None and bn and bn > 0) else None
        row["ALOS_Total_Nights"] = round(nt / at, 2) if (nt is not None and at and at > 0) else None
        row["ALOS_Foreign_Nights"] = round(nf / af, 2) if (nf is not None and af and af > 0) else None
        row["Foreign_Nights_Share_Pct"] = round(nf / nt * 100.0, 2) if (nf is not None and nt and nt > 0) else None
        row["Rev_Per_Night_BGN"] = round(rb / nt, 2) if (rb is not None and nt and nt > 0) else None
        row["Rev_Per_Night_EUR"] = round(row["Revenue_Total_EUR"] / nt, 2) if (row["Revenue_Total_EUR"] is not None and nt and nt > 0) else None
        row["Rev_Per_Night_Foreign_EUR"] = round(row["Revenue_Foreign_EUR"] / nf, 2) if (row["Revenue_Foreign_EUR"] is not None and nf and nf > 0) else None

    monthly_rows = sorted(monthly_map.values(), key=lambda x: (x["Geo_Level"], x["Geo_Code"], x["Year"], x["Month"]))
    for row in monthly_rows:
        _enrich_tourism_metrics(row)
    df_monthly = pd.DataFrame(monthly_rows)

    # Build Annual + Seasonality SCI Panel (combining official annual rows with monthly SCI metrics)
    all_annual_keys = sorted(
        set(annual_official_map.keys()) | {(r["Geo_Code"], r["Year"]) for r in monthly_rows},
        key=lambda x: (classify_geo_level(x[0]), x[0], x[1]),
    )

    monthly_by_gy: Dict[Tuple[str, int], List[Dict[str, Any]]] = {}
    for mr in monthly_rows:
        monthly_by_gy.setdefault((mr["Geo_Code"], mr["Year"]), []).append(mr)

    annual_rows: List[Dict[str, Any]] = []
    for geo, year in all_annual_keys:
        m_list = monthly_by_gy.get((geo, year), [])
        if (geo, year) in annual_official_map:
            row = dict(annual_official_map[(geo, year)])
            row["Data_Source_Scope"] = "Official_Annual"
        else:
            bg_name, en_name, lvl = _geo_info(geo)
            row = _empty_slot(geo, bg_name, en_name, lvl, year, None, str(year), f"{year:04d}-01-01")
            row["Data_Source_Scope"] = "YTD_Monthly_Sum"
            # For ongoing/partial years without an official annual row (e.g., 2026 Jan-Sep), sum additive flows only
            for flow_c in (
                "Available_Bed_Nights", "Arrivals_Total", "Arrivals_Domestic", "Arrivals_Foreign",
                "Nights_Total", "Nights_Domestic", "Nights_Foreign",
                "Revenue_Total_BGN", "Revenue_Domestic_BGN", "Revenue_Foreign_BGN",
            ):
                vals = [m[flow_c] for m in m_list if m.get(flow_c) is not None]
                row[flow_c] = sum(vals) if vals else None
            # Establishments & Bed_Places are stocks -> take peak month in YTD
            for stock_c in ("Establishments", "Bed_Places"):
                vals = [m[stock_c] for m in m_list if m.get(stock_c) is not None]
                row[stock_c] = max(vals) if vals else None

        _enrich_tourism_metrics(row)

        # Monthly seasonality metrics (SCI_summer, SCI_winter, Peak Month, Summer/Winter Bed Ratio)
        m_nights = [m for m in m_list if m.get("Nights_Total") is not None]
        months_rep = len({m["Month"] for m in m_nights})
        complete = 1 if months_rep == 12 else 0
        row["Months_Reported"] = months_rep
        row["Complete_Year"] = complete

        if m_nights:
            tot_m_n = sum(float(m["Nights_Total"]) for m in m_nights)
            jja_n = sum(float(m["Nights_Total"]) for m in m_nights if m["Month"] in (6, 7, 8))
            djf_n = sum(float(m["Nights_Total"]) for m in m_nights if m["Month"] in (12, 1, 2))
            row["SCI_Summer_Pct"] = round(jja_n / tot_m_n * 100.0, 2) if (complete and tot_m_n > 0) else None
            row["SCI_Winter_Pct"] = round(djf_n / tot_m_n * 100.0, 2) if (complete and tot_m_n > 0) else None
            pk = max(m_nights, key=lambda x: float(x["Nights_Total"]))
            row["Peak_Month"] = int(pk["Month"])
            row["Peak_Month_Share_Pct"] = round(float(pk["Nights_Total"]) / tot_m_n * 100.0, 2) if (complete and tot_m_n > 0) else None
        else:
            row["SCI_Summer_Pct"] = None
            row["SCI_Winter_Pct"] = None
            row["Peak_Month"] = None
            row["Peak_Month_Share_Pct"] = None

        occs = [float(m["Bed_Occupancy_Pct"]) for m in m_list if m.get("Bed_Occupancy_Pct") is not None]
        row["Peak_Monthly_Occupancy_Pct"] = round(max(occs), 2) if occs else None

        beds_aug = [float(m["Bed_Places"]) for m in m_list if m["Month"] == 8 and m.get("Bed_Places")]
        beds_jan = [float(m["Bed_Places"]) for m in m_list if m["Month"] == 1 and m.get("Bed_Places")]
        row["Beds_Aug_To_Jan_Ratio"] = (
            round(beds_aug[0] / beds_jan[0], 2)
            if (beds_aug and beds_jan and beds_jan[0] > 0)
            else None
        )
        row["YoY_Nights_Pct"] = None
        row["YoY_Revenue_EUR_Pct"] = None
        annual_rows.append(row)

    df_annual = pd.DataFrame(annual_rows)
    if not df_annual.empty:
        df_annual = df_annual.sort_values(["Geo_Level", "Geo_Code", "Year"]).reset_index(drop=True)
        for _, idxs in df_annual.groupby("Geo_Code").groups.items():
            idx_list = list(idxs)
            for pos in range(1, len(idx_list)):
                prev_i, cur_i = idx_list[pos - 1], idx_list[pos]
                if (
                    df_annual.at[cur_i, "Year"] == df_annual.at[prev_i, "Year"] + 1
                    and df_annual.at[cur_i, "Complete_Year"] == 1
                    and df_annual.at[prev_i, "Complete_Year"] == 1
                ):
                    for src_c, dst_c in (
                        ("Nights_Total", "YoY_Nights_Pct"),
                        ("Revenue_Total_EUR", "YoY_Revenue_EUR_Pct"),
                    ):
                        pv, cv = df_annual.at[prev_i, src_c], df_annual.at[cur_i, src_c]
                        if pd.notna(pv) and pd.notna(cv) and float(pv) > 0:
                            df_annual.at[cur_i, dst_c] = round((float(cv) - float(pv)) / float(pv) * 100.0, 2)

    return df_monthly, df_annual, df_long


def decode_generic_nsi_dataset(
    dataset_id: str,
    dataset_title_bg: str,
    data_rows: List[Dict[str, str]],
    fields: Dict[str, Dict[str, str]],
    codelists: Dict[str, Dict[str, Dict[str, str]]],
    selected_geos: Optional[Set[str]] = None,
    start_year: int = 2015,
    end_year: int = 2026,
) -> List[Dict[str, Any]]:
    """Decode any NSI Open Data CSV dataset (612, 365, 868, 865, 1759, 629, 654, 844, 908, 1011, 1133, 1169, or custom)
    into clean tidy records using the dataset's official codelists and fields metadata.
    """
    if not data_rows:
        return []

    sample_cols = list(data_rows[0].keys())
    period_col = next((c for c in sample_cols if c.lower() in ("periods", "year", "period", "time")), None)
    val_col = next((c for c in sample_cols if c.lower() in ("valuecolumn", "value")), None)
    unit_col = next((c for c in sample_cols if c.lower() in ("units", "unit")), None)
    geo_col = next(
        (c for c in sample_cols if c.upper() in ("NUTS", "EKATTE", "REGIONS", "DISTRICTS", "MUNICIPALITIES") or "nuts" in c.lower() or "ekatte" in c.lower()),
        None,
    )
    skip_cols = {c for c in ("RevisionColumn", period_col, val_col, unit_col, geo_col) if c}
    dim_cols = [c for c in sample_cols if c not in skip_cols]

    # Smart hierarchical geo-filter:
    #  1) Municipal / LAU datasets (ID=1169 or >50 geo codes or EKATTE codes): keep ALL municipalities unless
    #     user explicitly provided matching non-BG LAU codes (never drop 265 municipalities just because 'BG' matched!).
    #  2) NUTS 2-only datasets (e.g., ID=865, ID=1759): automatically derive parent NUTS 2 codes (BG341 -> BG34).
    #  3) NUTS 3 datasets (e.g., ID=629, 844, 908, 1011): filter cleanly by selected_geos.
    apply_geo_filter = False
    effective_geos: Set[str] = set(selected_geos) if selected_geos else set()
    if geo_col and selected_geos:
        all_present_codes = {
            str(r.get(geo_col) or "").strip().upper()
            for r in data_rows
            if r.get(geo_col) is not None and str(r.get(geo_col)).strip()
        }
        has_nuts3 = any(re.match(r"^BG\d{3}$", c) for c in all_present_codes)
        has_nuts2 = any(re.match(r"^BG\d{2}$", c) for c in all_present_codes)
        has_lau = (
            str(dataset_id).strip() == "1169"
            or len(all_present_codes) > 50
            or any(re.match(r"^[A-Z]{3}\d{2}$", c) or re.match(r"^\d{5}$", c) for c in all_present_codes)
        )

        if has_lau:
            # Preserve all 265 municipalities unless user explicitly passed matching non-BG LAU codes
            non_bg_overlap = (all_present_codes & effective_geos) - {"BG"}
            if non_bg_overlap and not any(re.match(r"^BG\d{2,3}$", c) for c in effective_geos):
                apply_geo_filter = True
            else:
                apply_geo_filter = False
        elif has_nuts2 and not has_nuts3:
            # Automatically add parent NUTS 2 planning regions for any selected NUTS 3 oblasts (e.g., BG341 -> BG34)
            for g in list(effective_geos):
                if re.match(r"^BG\d{3}$", g):
                    effective_geos.add(g[:4])
            non_bg_overlap = (all_present_codes & effective_geos) - {"BG"}
            if non_bg_overlap or effective_geos == {"BG"}:
                apply_geo_filter = True
        elif has_nuts3:
            non_bg_overlap = (all_present_codes & effective_geos) - {"BG"}
            if non_bg_overlap or effective_geos == {"BG"}:
                apply_geo_filter = True
        else:
            non_bg_overlap = (all_present_codes & effective_geos) - {"BG"}
            if non_bg_overlap or effective_geos == {"BG"}:
                apply_geo_filter = True

    unit_cl = codelists.get(unit_col, {}) if unit_col else {}
    geo_cl = codelists.get(geo_col, {}) if geo_col else {}

    out_rows: List[Dict[str, Any]] = []
    for r in data_rows:
        geo_code = str(r.get(geo_col) or "").strip().upper() if geo_col else "BG"
        if apply_geo_filter and geo_code not in effective_geos:
            continue

        p_info = parse_nsi_period(r.get(period_col)) if period_col else None
        if p_info:
            year = p_info["year"]
            if year < start_year or year > end_year:
                continue
            tp = p_info["time_period"]
            freq = p_info["freq"]
        else:
            year = None
            tp = str(r.get(period_col) or "").strip() if period_col else ""
            freq = "A"

        val = parse_nsi_numeric(r.get(val_col)) if val_col else None
        if val is None:
            continue

        g_meta = geo_cl.get(geo_code) or geo_cl.get(str(r.get(geo_col) or "").strip()) or {}
        geo_name_bg = g_meta.get("bg") or geo_code
        geo_name_en = g_meta.get("en") or geo_name_bg

        u_code = str(r.get(unit_col) or "").strip() if unit_col else ""
        u_meta = unit_cl.get(u_code, {})
        u_bg = u_meta.get("bg") or u_code

        # Combine remaining dimensions cleanly into Dimension_Codes & Dimension_Labels_BG / EN
        d_codes: List[str] = []
        d_bg: List[str] = []
        d_en: List[str] = []
        for dc in dim_cols:
            raw_c = str(r.get(dc) or "").strip()
            if not raw_c:
                continue
            d_cl = codelists.get(dc, {})
            d_meta = d_cl.get(raw_c, {})
            f_bg = (fields.get(dc) or {}).get("bg") or dc
            d_codes.append(f"{dc}={raw_c}")
            d_bg.append(f"{f_bg}: {d_meta.get('bg') or raw_c}")
            d_en.append(f"{dc}: {d_meta.get('en') or raw_c}")

        out_rows.append({
            "Dataset_ID": str(dataset_id),
            "Dataset_Title_BG": dataset_title_bg,
            "Geo_Code": geo_code,
            "Geo_Name_BG": geo_name_bg,
            "Geo_Name_EN": geo_name_en,
            "Freq": freq,
            "Year": year,
            "Time_Period": tp,
            "Dimension_Codes": " | ".join(d_codes),
            "Dimension_Labels_BG": " | ".join(d_bg),
            "Dimension_Labels_EN": " | ".join(d_en),
            "Unit_Code": u_code,
            "Unit_BG": u_bg,
            "Value": val,
        })

    return out_rows


class NSIBulgariaConnector(BaseConnector):
    """Official Bulgarian NSI Open Data (Infostat) direct HTTPS CSV connector (Zero-browser)."""

    platform_id = "nsi_bulgaria"
    platform_name = "NSI Bulgaria (НСИ)"
    rating_scale_max = 10.0
    requires_browser = False

    def __init__(self):
        exe_side = Path(sys.executable).parent / "connectors" / "nsi_bulgaria" / "catalog.json"
        bundled = (
            Path(sys._MEIPASS) / "connectors" / "nsi_bulgaria" / "catalog.json"
            if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
            else Path(__file__).parent / "catalog.json"
        )
        self.catalog_path = exe_side if (getattr(sys, "frozen", False) and exe_side.exists()) else bundled
        self.catalog = json.loads(self.catalog_path.read_text(encoding="utf-8"))

        self._alias_map: Dict[str, Dict[str, Any]] = {}
        self.geo_meta: Dict[str, Dict[str, Any]] = {}

        for grp_key, lvl_default in (("bg_zones", "Country"), ("bg_nuts2", "NUTS2"), ("bg_nuts3", "NUTS3")):
            for item in self.catalog.get(grp_key, []):
                rec = {**item, "level": item.get("level") or lvl_default}
                self.geo_meta[item["code"]] = rec
                aliases = [item["code"], item.get("name_en", ""), item.get("name_bg", ""), *item.get("aliases", [])]
                if lvl_default == "NUTS3":
                    aliases.extend([f"област {item.get('name_bg', '')}", f"{item.get('name_en', '')} province"])
                for al in aliases:
                    if al:
                        self._alias_map[al.lower().strip()] = rec
                        self._alias_map[bg_to_latin(al)] = rec

    def get_capabilities(self) -> Dict[str, Any]:
        return {
            "platform_id": self.platform_id,
            "platform_name": self.platform_name,
            "requires_browser": False,
            "supports_dates": True,
            "supports_reviews": False,
            "datasets": list(self.catalog.get("datasets", {}).keys()),
        }

    def get_selectors(self) -> Dict[str, Any]:
        return self.catalog

    def resolve_geo_scope(self, raw_names: List[str]) -> Dict[str, Dict[str, Any]]:
        """Resolve BG, BG3/BG4, NUTS 2, NUTS 3 oblast names/codes, or ALL_BG_NUTS3 / ALL."""
        resolved: Dict[str, Dict[str, Any]] = {}
        for raw in raw_names:
            q = (raw or "").strip()
            if not q:
                continue
            q_up = q.upper()
            q_low = q.lower()
            if q_up in ("ALL", "*", "ALL_BG_NUTS3", "BG_NUTS3", "28 ОБЛАСТИ", "ВСИЧКИ ОБЛАСТИ"):
                resolved["BG"] = dict(self.geo_meta["BG"])
                for item in self.catalog.get("bg_nuts3", []):
                    resolved[item["code"]] = {**item, "level": "NUTS3"}
                continue
            if q_up in ("ALL_BG_NUTS2", "BG_NUTS2", "6 РАЙОНА"):
                for item in self.catalog.get("bg_nuts2", []):
                    resolved[item["code"]] = {**item, "level": "NUTS2"}
                continue
            hit = self._alias_map.get(q_low) or self._alias_map.get(bg_to_latin(q))
            if hit:
                resolved[hit["code"]] = dict(hit)
                continue
            if re.match(r"^BG[0-9]{0,3}$", q_up):
                resolved[q_up] = {"code": q_up, "name_bg": q_up, "name_en": q_up, "level": classify_geo_level(q_up)}
        return resolved

    def build_urls(self, dataset_id: str) -> Dict[str, str]:
        did = str(dataset_id).strip()
        return {
            "data": self.catalog["data_url_template"].format(id=did),
            "fields": self.catalog["fields_url_template"].format(id=did),
            "codelists": self.catalog["codelists_url_template"].format(id=did),
        }

    def _http_get_text_sync(self, url: str, timeout: int = 60) -> str:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "ScienceExtreme/1.6.2 (Scientific Research; NSI Bulgaria Open Data Client)",
                "Accept": "text/csv,text/plain,*/*",
                "Accept-Encoding": "gzip",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout, context=_build_ssl_context()) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding", "").lower() == "gzip" or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            return decode_nsi_bytes(raw)

    async def fetch_dataset_bundle(
        self,
        dataset_id: str,
        log_fn: Optional[Callable[[str], None]] = None,
    ) -> Tuple[List[Dict[str, str]], Dict[str, Dict[str, str]], Dict[str, Dict[str, Dict[str, str]]], Optional[str]]:
        """Download data, fields, and codelists CSVs for one NSI Open Data dataset ID."""
        urls = self.build_urls(dataset_id)
        last_exc: Optional[Exception] = None
        for attempt in range(1, 3):
            try:
                data_txt, fields_txt, cl_txt = await asyncio.gather(
                    asyncio.to_thread(self._http_get_text_sync, urls["data"], 65),
                    asyncio.to_thread(self._http_get_text_sync, urls["fields"], 35),
                    asyncio.to_thread(self._http_get_text_sync, urls["codelists"], 35),
                )
                data_rows = await asyncio.to_thread(parse_nsi_data_csv, data_txt)
                fields_map = parse_nsi_fields_csv(fields_txt)
                cl_map = parse_nsi_codelists_csv(cl_txt)
                return data_rows, fields_map, cl_map, None
            except Exception as exc:
                last_exc = exc
                if attempt < 2:
                    await asyncio.sleep(1.2)
        err_msg = str(last_exc)
        if log_fn:
            log_fn(f"   [NSI] ID={dataset_id}: fetch warning ({err_msg})")
        return [], {}, {}, err_msg

    # BaseConnector stubs
    async def discover_urls(self, destination, category, filters, page, log_fn=None, stop_check=None):
        return []

    async def extract_property(self, url, destination_info, filters, selected_fields, page, extended_wait=False):
        return {}

    def extract_country_code(self, url: str) -> Optional[str]:
        return "bg"
