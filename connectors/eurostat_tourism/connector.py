"""Official Eurostat Tourism Dissemination REST API connector for ScienceExtreme v1.6.2 (v11).

Zero-browser HTTPS JSON-stat 2.0 client covering all 3 core Eurostat Tourism blocks:
  Block 1 — Monthly Hotel & Accommodation Efficiency (Country level):
    * tour_occ_nim  (Nights spent by NACE type I551/I552/I553 & Domestic/Foreign)
    * tour_occ_arm  (Arrivals -> derives ALOS = Nights / Arrivals)
    * tour_occ_mnor (Net occupancy rate % of BOTH bed-places AND bedrooms in hotels I551)
  Block 2 — Regional Tourism Statistics (NUTS 3 oblasts & NUTS 2 planning regions):
    * tour_occ_nin3  (Official nights spent by all 28 Bulgarian NUTS 3 oblasts, annual)
    * tour_occ_nin2  (Official nights spent by 6 NUTS 2 planning regions, annual)
    * tour_cap_nuts2 (Official establishments, bedrooms & bed-places by NUTS 2, annual)
  Block 3 — Collaborative Economy / Online Platforms (Airbnb, Booking, Expedia, Tripadvisor):
    * tour_ce_oan3  (Platform guest nights by NUTS 3 oblast, annual -> triangulates vs. official)
    * tour_ce_oarc  (Platform guest nights, listing nights & stays by selected cities, annual)
    * tour_ce_omr   (Monthly platform guest nights by country & residence — supports month dim & M freq)
    * tour_ce_omn12 (Monthly platform guest nights by NUTS 1 & NUTS 2 region)
"""

from __future__ import annotations

import asyncio
import gzip
import json
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd

from connectors.base_connector import BaseConnector
from connectors.eurostat_aviation.connector import (
    EUROSTAT_API_BASE,
    _build_ssl_context,
    decode_jsonstat_to_rows,
    normalize_time_period,
)
from core.geo_scope import bg_to_latin


_MONTH_CODE_MAP = {
    "M01": 1, "M1": 1, "01": 1, "1": 1, "JAN": 1,
    "M02": 2, "M2": 2, "02": 2, "2": 2, "FEB": 2,
    "M03": 3, "M3": 3, "03": 3, "3": 3, "MAR": 3,
    "M04": 4, "M4": 4, "04": 4, "4": 4, "APR": 4,
    "M05": 5, "M5": 5, "05": 5, "5": 5, "MAY": 5,
    "M06": 6, "M6": 6, "06": 6, "6": 6, "JUN": 6,
    "M07": 7, "M7": 7, "07": 7, "7": 7, "JUL": 7,
    "M08": 8, "M8": 8, "08": 8, "8": 8, "AUG": 8,
    "M09": 9, "M9": 9, "09": 9, "9": 9, "SEP": 9,
    "M10": 10, "10": 10, "OCT": 10,
    "M11": 11, "11": 11, "NOV": 11,
    "M12": 12, "12": 12, "DEC": 12,
}


def normalize_annual_year(raw_time: str) -> Optional[int]:
    """Parse annual Eurostat time values ('2024', etc.) into integer year."""
    if not raw_time:
        return None
    m = re.match(r"^(\d{4})$", str(raw_time).strip())
    return int(m.group(1)) if m else None


def parse_month_dimension(raw_month: Any) -> Optional[int]:
    """Parse Eurostat separate `month` dimension codes ('M01'..'M12', '01'..'12', 'JAN'..'DEC').
    Returns 1..12, or None for 'TOTAL' / empty / unrecognized.
    """
    if raw_month is None:
        return None
    s = str(raw_month).strip().upper()
    if not s or s in ("TOTAL", "TOT", "ALL", "ANN", "A"):
        return None
    if s in _MONTH_CODE_MAP:
        return _MONTH_CODE_MAP[s]
    m = re.match(r"^M0?(\d{1,2})$", s)
    if m:
        v = int(m.group(1))
        return v if 1 <= v <= 12 else None
    return None


def classify_geo_level(code: str) -> str:
    """Determine Eurostat territory tier from code shape."""
    c = (code or "").strip().upper()
    if c.endswith("C") and re.match(r"^[A-Z]{2}\d{3}C$", c):
        return "City"
    if c in ("EU27_2020", "EU28", "EA20", "EA19") or re.match(r"^[A-Z]{2}$", c):
        return "Country"
    if re.match(r"^[A-Z]{2}[A-Z0-9]{2}$", c):
        return "NUTS2"
    if re.match(r"^[A-Z]{2}[A-Z0-9]{3}$", c):
        return "NUTS3"
    if re.match(r"^[A-Z]{2}[A-Z0-9]$", c):
        return "NUTS1"
    return "Other"


def _extract_indicator_info(raw_row: Dict[str, Any]) -> Tuple[str, str, str]:
    """Extract (accom_unit_code, indic_code, combined_label_lower) resiliently across Eurostat dimension renames."""
    dim_labels = raw_row.get("_dim_labels") or {}
    accom = str(
        raw_row.get("accomunit")
        or raw_row.get("accommod")
        or raw_row.get("Accommod_Unit")
        or ""
    ).strip().upper()
    indic = str(
        raw_row.get("indic_to")
        or raw_row.get("indicator")
        or raw_row.get("tourism")
        or raw_row.get("Indicator_Code")
        or ""
    ).strip().upper()

    # Collect human-readable labels for unit/accom/indicator dimensions
    lbl_parts: List[str] = []
    for k in ("accomunit", "accommod", "indic_to", "indicator", "tourism", "unit"):
        if k in dim_labels and dim_labels[k]:
            lbl_parts.append(str(dim_labels[k]))
    if raw_row.get("Indicator_Label"):
        lbl_parts.append(str(raw_row["Indicator_Label"]))
    combined_lbl = " | ".join(lbl_parts)
    return accom, indic, combined_lbl


def _classify_ce_indicator(indic_code: str, unit_code: str, label_text: str) -> str:
    """Strictly classify official Eurostat Collaborative Economy (tour_ce_*) codes first, never guessing.
      - NGT_SP (Nights spent / Guest nights)         -> 'guest_nights'
      - LSTY   (Length of stay / nights rented out)  -> 'listing_nights'
      - STY    (Stays)                               -> 'stays'
    """
    code_up = (indic_code or "").strip().upper()
    unit_up = (unit_code or "").strip().upper()
    lbl_low = (label_text or "").lower()

    # 1. Official Eurostat indicator codes take strict priority
    if code_up in ("NGT_SP", "GST_NGT", "GNGT", "NGT_GST", "GNIG", "B_GNGT", "PNIG", "GUEST_NIGHTS"):
        return "guest_nights"
    if code_up in ("LSTY", "NGT", "NIG", "NIGHTS", "NIGHT", "B_NGT", "NGT_LST"):
        return "listing_nights"
    if code_up in ("STY", "STAYS", "STAY", "B_STY", "BOOK", "ARR"):
        return "stays"
    if unit_up in ("NGT_SP", "GST_NGT", "GNGT"):
        return "guest_nights"
    if unit_up in ("STY", "STAYS"):
        return "stays"

    # 2. Label fallback only when indicator code is absent
    if any(k in lbl_low for k in ("nights spent", "guest night", "guest-night", "person-night")):
        return "guest_nights"
    if any(k in lbl_low for k in ("nights rented out", "length of stay")):
        return "listing_nights"
    if re.search(r"\bstays?\b", lbl_low) and "short-stay" not in lbl_low and "short stay" not in lbl_low:
        return "stays"

    return "guest_nights" if not code_up else "other"


def _classify_accom_unit(accom_code: str, indic_code: str, unit_code: str, label_text: str) -> str:
    """Classify accommodation unit for tour_occ_mnor and tour_cap_nuts2 into 'ESTBL' | 'BEDRM' | 'BEDPL' | ''."""
    codes = " ".join(x.upper() for x in (accom_code, indic_code, unit_code) if x)
    lbl = (label_text or "").lower()

    if "BEDRM" in codes or "bedroom" in lbl or "rooms" in lbl:
        return "BEDRM"
    if "BEDPL" in codes or "bed-place" in lbl or "bed place" in lbl or "bedplace" in lbl:
        return "BEDPL"
    if "ESTBL" in codes or "establishment" in lbl:
        return "ESTBL"
    return ""


def build_tourism_dataframes(
    raw_rows: List[Dict[str, Any]],
    geo_labels: Dict[str, Dict[str, str]],
    start_year: int = 2015,
    end_year: int = 2026,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Transform decoded Eurostat Tourism rows into 4 SPSS-ready DataFrames:
      1. df_monthly  (Monthly_Tourism_Panel — nights, arrivals, ALOS, bed & bedroom occupancy %, monthly platforms)
      2. df_regional (Regional_Annual_Panel — NUTS3/NUTS2/Country/City triangulation official vs platforms)
      3. df_sci      (Annual_Seasonality_SCI — SCI_summer, SCI_winter, bed/bedroom occupancy, platform SCI)
      4. df_long     (Long_Raw_Eurostat — normalized tidy observations with full indicator transparency)
    """
    long_records: List[Dict[str, Any]] = []

    for r in raw_rows:
        ds = str(r.get("Dataset") or "").strip()
        raw_t = str(r.get("time") or r.get("Time_Period") or "").strip()
        geo_raw = str(r.get("geo") or r.get("cities") or r.get("Geo_Code") or "").strip().upper()
        if not geo_raw or not raw_t:
            continue

        # Support BOTH standard monthly time ('2024-01') AND annual time + separate `month` dimension ('2024' + 'M01')
        raw_month_dim = r.get("month")
        parsed_m = normalize_time_period(raw_t)
        ann_y = normalize_annual_year(raw_t) if parsed_m is None else None
        if parsed_m is not None:
            ym, year, month, iso_date = parsed_m
            freq = "M"
        elif ann_y is not None:
            m_from_dim = parse_month_dimension(raw_month_dim)
            if m_from_dim is not None:
                year = ann_y
                month = m_from_dim
                ym = f"{year:04d}-{month:02d}"
                iso_date = f"{ym}-01"
                freq = "M"
            else:
                ym, year, month, iso_date = str(ann_y), ann_y, None, f"{ann_y:04d}-01-01"
                freq = "A"
        else:
            continue

        if year < start_year or year > end_year:
            continue

        info = geo_labels.get(geo_raw, {})
        geo_name = info.get("name_bg") or info.get("name_en") or geo_raw
        geo_level = info.get("level") or classify_geo_level(geo_raw)

        accom_code, indic_code, indic_label = _extract_indicator_info(r)
        unit_val = str(r.get("unit") or "").strip().upper()

        # Normalize Accommod_Unit for transparent audit in Long_Raw_Eurostat
        norm_accom = _classify_accom_unit(accom_code, indic_code, unit_val, indic_label) or accom_code

        long_records.append({
            "Geo_Code": geo_raw,
            "Geo_Name": geo_name,
            "Geo_Level": geo_level,
            "Dataset": ds,
            "Freq": freq,
            "Unit": unit_val,
            "NACE_Activity": str(r.get("nace_r2") or "").strip(),
            "Residence": str(r.get("c_resid") or "").strip(),
            "Accommod_Unit": norm_accom,
            "Indicator_Code": indic_code,
            "Indicator_Label": indic_label,
            "Month_Dim": str(raw_month_dim or "").strip(),
            "Time_Period": ym,
            "Year": year,
            "Month": month,
            "Date": iso_date,
            "Value": float(r["Value"]),
        })

    long_cols = [
        "Geo_Code", "Geo_Name", "Geo_Level", "Dataset", "Freq", "Unit",
        "NACE_Activity", "Residence", "Accommod_Unit", "Indicator_Code",
        "Indicator_Label", "Time_Period", "Year", "Month", "Date", "Value",
    ]
    if not long_records:
        return (
            pd.DataFrame(),
            pd.DataFrame(),
            pd.DataFrame(),
            pd.DataFrame(columns=long_cols),
        )

    df_long = pd.DataFrame(long_records)[long_cols].sort_values(
        by=["Geo_Level", "Geo_Code", "Date", "Dataset", "NACE_Activity", "Residence", "Accommod_Unit", "Indicator_Code"]
    ).reset_index(drop=True)

    # =========================================================================
    # 1. MONTHLY PANEL (tour_occ_nim, tour_occ_arm, tour_occ_mnor, tour_ce_omr, tour_ce_omn12)
    # =========================================================================
    monthly_map: Dict[Tuple[str, int, int], Dict[str, Any]] = {}

    def get_m_slot(geo: str, name: str, lvl: str, year: int, month: int, ym: str, iso_dt: str) -> Dict[str, Any]:
        k = (geo, year, month)
        if k not in monthly_map:
            monthly_map[k] = {
                "Geo_Code": geo,
                "Geo_Name": name,
                "Geo_Level": lvl,
                "Year": year,
                "Month": month,
                "Time_Period": ym,
                "Date": iso_dt,
                "Nights_Total": None,
                "Nights_Domestic": None,
                "Nights_Foreign": None,
                "Nights_Hotels_I551": None,
                "Nights_ShortStay_I552": None,
                "Nights_Camping_I553": None,
                "Arrivals_Total": None,
                "Arrivals_Domestic": None,
                "Arrivals_Foreign": None,
                "Arrivals_Hotels_I551": None,
                "Hotel_Bed_Occupancy_Pct": None,
                "Hotel_Bedroom_Occupancy_Pct": None,
                "Platform_Nights_Monthly": None,
                "Platform_Nights_Domestic": None,
                "Platform_Nights_Foreign": None,
            }
        return monthly_map[k]

    # =========================================================================
    # 2. REGIONAL / ANNUAL PANEL (tour_occ_nin3, tour_occ_nin2, tour_cap_nuts2, tour_ce_oan3, tour_ce_oarc)
    # =========================================================================
    regional_map: Dict[Tuple[str, int], Dict[str, Any]] = {}

    def get_r_slot(geo: str, name: str, lvl: str, year: int) -> Dict[str, Any]:
        k = (geo, year)
        if k not in regional_map:
            regional_map[k] = {
                "Geo_Code": geo,
                "Geo_Name": name,
                "Geo_Level": lvl,
                "Year": year,
                "Official_Nights_Total": None,
                "Official_Nights_Domestic": None,
                "Official_Nights_Foreign": None,
                "Official_Nights_Hotels_I551": None,
                "Official_Nights_ShortStay_I552": None,
                "Platform_Nights_Total": None,
                "Platform_Nights_Domestic": None,
                "Platform_Nights_Foreign": None,
                "Platform_Listing_Nights_Total": None,
                "Platform_Stays_Total": None,
                "Official_Establishments": None,
                "Official_Bedrooms": None,
                "Official_Bed_Places": None,
            }
        return regional_map[k]



    for rec in long_records:
        ds = rec["Dataset"]
        geo = rec["Geo_Code"]
        name = rec["Geo_Name"]
        lvl = rec["Geo_Level"]
        year = rec["Year"]
        month = rec["Month"]
        unit = rec["Unit"]
        nace = rec["NACE_Activity"]
        resid = rec["Residence"]
        accom = rec["Accommod_Unit"]
        indic = rec["Indicator_Code"]
        ilbl = rec["Indicator_Label"]
        val = rec["Value"]

        # --- Monthly datasets ---
        if month is not None:
            ms = get_m_slot(geo, name, lvl, year, month, rec["Time_Period"], rec["Date"])
            if ds == "tour_occ_nim" and unit in ("NR", ""):
                if nace == "I551-I553":
                    if resid == "TOTAL":
                        ms["Nights_Total"] = val
                    elif resid == "DOM":
                        ms["Nights_Domestic"] = val
                    elif resid == "FOR":
                        ms["Nights_Foreign"] = val
                elif resid == "TOTAL":
                    if nace == "I551":
                        ms["Nights_Hotels_I551"] = val
                    elif nace == "I552":
                        ms["Nights_ShortStay_I552"] = val
                    elif nace == "I553":
                        ms["Nights_Camping_I553"] = val
            elif ds == "tour_occ_arm" and unit in ("NR", ""):
                if nace == "I551-I553":
                    if resid == "TOTAL":
                        ms["Arrivals_Total"] = val
                    elif resid == "DOM":
                        ms["Arrivals_Domestic"] = val
                    elif resid == "FOR":
                        ms["Arrivals_Foreign"] = val
                elif resid == "TOTAL" and nace == "I551":
                    ms["Arrivals_Hotels_I551"] = val
            elif ds == "tour_occ_mnor" and nace in ("I551", ""):
                au = _classify_accom_unit(accom, indic, unit, ilbl)
                if au == "BEDPL":
                    ms["Hotel_Bed_Occupancy_Pct"] = round(val, 2)
                elif au == "BEDRM":
                    ms["Hotel_Bedroom_Occupancy_Pct"] = round(val, 2)
            elif ds in ("tour_ce_omr", "tour_ce_omn12") and unit in ("NR", "", "GST_NGT", "GNGT"):
                ce_kind = _classify_ce_indicator(indic, unit, ilbl)
                if ce_kind == "guest_nights":
                    if resid in ("TOTAL", ""):
                        ms["Platform_Nights_Monthly"] = val
                    elif resid == "DOM":
                        ms["Platform_Nights_Domestic"] = val
                    elif resid == "FOR":
                        ms["Platform_Nights_Foreign"] = val

        # --- Annual / Regional datasets ---
        else:
            # Country-level annual TOTAL of tour_ce_omr belongs to Country SCI sheet, not Regional sheet;
            # NUTS2 annual TOTAL of tour_ce_omn12 is an official Eurostat NUTS2 figure -> map into Regional_Annual_Panel!
            if ds == "tour_ce_omr":
                continue

            rs = get_r_slot(geo, name, lvl, year)
            if ds in ("tour_occ_nin3", "tour_occ_nin2") and unit in ("NR", ""):
                if nace == "I551-I553":
                    if resid == "TOTAL":
                        rs["Official_Nights_Total"] = val
                    elif resid == "DOM":
                        rs["Official_Nights_Domestic"] = val
                    elif resid == "FOR":
                        rs["Official_Nights_Foreign"] = val
                elif resid == "TOTAL":
                    if nace == "I551":
                        rs["Official_Nights_Hotels_I551"] = val
                    elif nace == "I552":
                        rs["Official_Nights_ShortStay_I552"] = val
            elif ds == "tour_cap_nuts2" and unit in ("NR", ""):
                au = _classify_accom_unit(accom, indic, unit, ilbl)
                if au == "ESTBL":
                    if nace in ("I551-I553", "") or rs["Official_Establishments"] is None:
                        rs["Official_Establishments"] = val
                elif au == "BEDPL":
                    if nace in ("I551-I553", "") or rs["Official_Bed_Places"] is None:
                        rs["Official_Bed_Places"] = val
                elif au == "BEDRM":
                    if nace in ("I551-I553", "I551", "") or rs["Official_Bedrooms"] is None:
                        rs["Official_Bedrooms"] = val
            elif ds in ("tour_ce_oan3", "tour_ce_oarc", "tour_ce_omn12") and unit in ("NR", "", "NGT_SP", "GST_NGT", "GNGT"):
                ce_kind = _classify_ce_indicator(indic, unit, ilbl)
                if ce_kind == "guest_nights":
                    if resid in ("TOTAL", ""):
                        rs["Platform_Nights_Total"] = val
                    elif resid == "DOM":
                        rs["Platform_Nights_Domestic"] = val
                    elif resid == "FOR":
                        rs["Platform_Nights_Foreign"] = val
                elif ce_kind == "listing_nights" and resid in ("TOTAL", ""):
                    rs["Platform_Listing_Nights_Total"] = val
                elif ce_kind == "stays" and resid in ("TOTAL", ""):
                    rs["Platform_Stays_Total"] = val

    # Finalize Monthly Panel derived metrics
    monthly_rows = sorted(monthly_map.values(), key=lambda x: (x["Geo_Level"], x["Geo_Code"], x["Year"], x["Month"]))
    for row in monthly_rows:
        nt, at = row["Nights_Total"], row["Arrivals_Total"]
        nd, ad = row["Nights_Domestic"], row["Arrivals_Domestic"]
        nf, af = row["Nights_Foreign"], row["Arrivals_Foreign"]
        pm = row["Platform_Nights_Monthly"]

        row["ALOS_Total_Nights"] = round(nt / at, 2) if (nt is not None and at and at > 0) else None
        row["ALOS_Domestic_Nights"] = round(nd / ad, 2) if (nd is not None and ad and ad > 0) else None
        row["ALOS_Foreign_Nights"] = round(nf / af, 2) if (nf is not None and af and af > 0) else None
        row["Foreign_Nights_Share_Pct"] = round(nf / nt * 100.0, 2) if (nf is not None and nt and nt > 0) else None
        row["Platform_Share_Of_Nights_Pct"] = round(pm / nt * 100.0, 2) if (pm is not None and nt and nt > 0) else None

    df_monthly = pd.DataFrame(monthly_rows)

    # Finalize Regional Annual Panel derived triangulation metrics + YoY
    regional_rows = sorted(regional_map.values(), key=lambda x: (x["Geo_Level"], x["Geo_Code"], x["Year"]))
    for row in regional_rows:
        ot = row["Official_Nights_Total"]
        of = row["Official_Nights_Foreign"]
        oh = row["Official_Nights_Hotels_I551"]
        pt = row["Platform_Nights_Total"]
        pf = row["Platform_Nights_Foreign"]

        row["Official_Foreign_Share_Pct"] = round(of / ot * 100.0, 2) if (of is not None and ot and ot > 0) else None
        row["Platform_Foreign_Share_Pct"] = round(pf / pt * 100.0, 2) if (pf is not None and pt and pt > 0) else None
        row["Platform_To_Official_Ratio_Pct"] = round(pt / ot * 100.0, 2) if (pt is not None and ot and ot > 0) else None
        row["Platform_To_Hotels_Ratio_Pct"] = round(pt / oh * 100.0, 2) if (pt is not None and oh and oh > 0) else None
        row["YoY_Official_Nights_Pct"] = None
        row["YoY_Platform_Nights_Pct"] = None

    df_regional = pd.DataFrame(regional_rows)
    if not df_regional.empty:
        for _, idxs in df_regional.groupby("Geo_Code").groups.items():
            idx_list = list(idxs)
            for pos in range(1, len(idx_list)):
                prev_i, cur_i = idx_list[pos - 1], idx_list[pos]
                if df_regional.at[cur_i, "Year"] == df_regional.at[prev_i, "Year"] + 1:
                    for src_c, dst_c in (
                        ("Official_Nights_Total", "YoY_Official_Nights_Pct"),
                        ("Platform_Nights_Total", "YoY_Platform_Nights_Pct"),
                    ):
                        pv, cv = df_regional.at[prev_i, src_c], df_regional.at[cur_i, src_c]
                        if pd.notna(pv) and pd.notna(cv) and float(pv) > 0:
                            df_regional.at[cur_i, dst_c] = round((float(cv) - float(pv)) / float(pv) * 100.0, 2)

    # =========================================================================
    # 3. ANNUAL SEASONALITY SCI PANEL (derived from Monthly Panel)
    # =========================================================================
    sci_rows: List[Dict[str, Any]] = []
    if not df_monthly.empty:
        for (geo, year), grp in df_monthly.groupby(["Geo_Code", "Year"], sort=True):
            name = grp["Geo_Name"].iloc[0]
            lvl = grp["Geo_Level"].iloc[0]

            nt_valid = grp.dropna(subset=["Nights_Total"])
            months_rep = int(nt_valid["Month"].nunique())
            complete = 1 if months_rep == 12 else 0

            ann_n = float(nt_valid["Nights_Total"].sum()) if not nt_valid.empty else None
            jja_n = float(nt_valid[nt_valid["Month"].isin([6, 7, 8])]["Nights_Total"].sum()) if not nt_valid.empty else None
            djf_n = float(nt_valid[nt_valid["Month"].isin([12, 1, 2])]["Nights_Total"].sum()) if not nt_valid.empty else None

            sci_s = round(jja_n / ann_n * 100.0, 2) if (complete and ann_n and ann_n > 0) else None
            sci_w = round(djf_n / ann_n * 100.0, 2) if (complete and ann_n and ann_n > 0) else None

            if not nt_valid.empty and ann_n and ann_n > 0:
                pk_r = nt_valid.loc[nt_valid["Nights_Total"].idxmax()]
                pk_m = int(pk_r["Month"])
                pk_sh = round(float(pk_r["Nights_Total"]) / ann_n * 100.0, 2) if complete else None
            else:
                pk_m, pk_sh = None, None

            for_s = grp["Nights_Foreign"].dropna()
            ann_for = float(for_s.sum()) if not for_s.empty else None
            for_share = round(ann_for / ann_n * 100.0, 2) if (ann_for is not None and ann_n and ann_n > 0) else None

            arr_s = grp["Arrivals_Total"].dropna()
            ann_arr = float(arr_s.sum()) if not arr_s.empty else None
            ann_alos = round(ann_n / ann_arr, 2) if (ann_n is not None and ann_arr and ann_arr > 0) else None

            occ_bed = grp["Hotel_Bed_Occupancy_Pct"].dropna()
            occ_rm = grp["Hotel_Bedroom_Occupancy_Pct"].dropna()
            avg_occ_bed = round(float(occ_bed.mean()), 2) if not occ_bed.empty else None
            pk_occ_bed = round(float(occ_bed.max()), 2) if not occ_bed.empty else None
            avg_occ_rm = round(float(occ_rm.mean()), 2) if not occ_rm.empty else None

            pm_valid = grp.dropna(subset=["Platform_Nights_Monthly"])
            pm_months = int(pm_valid["Month"].nunique())
            ann_pm = float(pm_valid["Platform_Nights_Monthly"].sum()) if not pm_valid.empty else None
            if pm_months == 12 and ann_pm and ann_pm > 0:
                pm_jja = float(pm_valid[pm_valid["Month"].isin([6, 7, 8])]["Platform_Nights_Monthly"].sum())
                pm_djf = float(pm_valid[pm_valid["Month"].isin([12, 1, 2])]["Platform_Nights_Monthly"].sum())
                pm_sci_s = round(pm_jja / ann_pm * 100.0, 2)
                pm_sci_w = round(pm_djf / ann_pm * 100.0, 2)
            else:
                pm_sci_s, pm_sci_w = None, None

            sci_rows.append({
                "Geo_Code": geo,
                "Geo_Name": name,
                "Geo_Level": lvl,
                "Year": int(year),
                "Months_Reported": max(months_rep, pm_months),
                "Complete_Year": 1 if (months_rep == 12 or pm_months == 12) else 0,
                "Annual_Nights": round(ann_n, 0) if ann_n is not None else None,
                "Summer_Nights_JJA": round(jja_n, 0) if jja_n is not None else None,
                "Winter_Nights_DJF": round(djf_n, 0) if djf_n is not None else None,
                "SCI_Summer_Pct": sci_s,
                "SCI_Winter_Pct": sci_w,
                "Peak_Month": pk_m,
                "Peak_Month_Share_Pct": pk_sh,
                "Annual_Foreign_Share_Pct": for_share,
                "Annual_ALOS_Nights": ann_alos,
                "Avg_Hotel_Bed_Occupancy_Pct": avg_occ_bed,
                "Peak_Hotel_Bed_Occupancy_Pct": pk_occ_bed,
                "Avg_Hotel_Bedroom_Occupancy_Pct": avg_occ_rm,
                "Annual_Platform_Nights": round(ann_pm, 0) if ann_pm is not None else None,
                "Platform_SCI_Summer_Pct": pm_sci_s,
                "Platform_SCI_Winter_Pct": pm_sci_w,
                "YoY_Annual_Nights_Pct": None,
            })

    df_sci = pd.DataFrame(sci_rows)
    if not df_sci.empty:
        df_sci = df_sci.sort_values(["Geo_Level", "Geo_Code", "Year"]).reset_index(drop=True)
        for _, idxs in df_sci.groupby("Geo_Code").groups.items():
            idx_list = list(idxs)
            for pos in range(1, len(idx_list)):
                prev_i, cur_i = idx_list[pos - 1], idx_list[pos]
                if (
                    df_sci.at[cur_i, "Year"] == df_sci.at[prev_i, "Year"] + 1
                    and df_sci.at[cur_i, "Complete_Year"] == 1
                    and df_sci.at[prev_i, "Complete_Year"] == 1
                ):
                    pv, cv = df_sci.at[prev_i, "Annual_Nights"], df_sci.at[cur_i, "Annual_Nights"]
                    if pd.notna(pv) and pd.notna(cv) and float(pv) > 0:
                        df_sci.at[cur_i, "YoY_Annual_Nights_Pct"] = round((float(cv) - float(pv)) / float(pv) * 100.0, 2)

    return df_monthly, df_regional, df_sci, df_long


class EurostatTourismConnector(BaseConnector):
    """Official Eurostat Tourism REST API connector (Zero-browser, 3 scientific blocks)."""

    platform_id = "eurostat_tourism"
    platform_name = "Eurostat Tourism (Евростат)"
    rating_scale_max = 10.0
    requires_browser = False

    def __init__(self):
        exe_side = Path(sys.executable).parent / "connectors" / "eurostat_tourism" / "catalog.json"
        bundled = (
            Path(sys._MEIPASS) / "connectors" / "eurostat_tourism" / "catalog.json"
            if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
            else Path(__file__).parent / "catalog.json"
        )
        self.catalog_path = exe_side if (getattr(sys, "frozen", False) and exe_side.exists()) else bundled
        self.catalog = json.loads(self.catalog_path.read_text(encoding="utf-8"))

        self._alias_map: Dict[str, Dict[str, Any]] = {}
        self.geo_meta: Dict[str, Dict[str, Any]] = {}

        for item in self.catalog.get("countries", []):
            rec = {**item, "level": "Country"}
            self.geo_meta[item["code"]] = rec
            for al in [item["code"], item["name_en"], item["name_bg"], *item.get("aliases", [])]:
                self._alias_map[al.lower().strip()] = rec
                self._alias_map[bg_to_latin(al)] = rec

        for item in self.catalog.get("bg_nuts2", []):
            rec = {**item, "level": "NUTS2"}
            self.geo_meta[item["code"]] = rec
            for al in [item["code"], item["name_en"], item["name_bg"], *item.get("aliases", [])]:
                self._alias_map[al.lower().strip()] = rec
                self._alias_map[bg_to_latin(al)] = rec

        for item in self.catalog.get("bg_nuts3", []):
            rec = {**item, "level": "NUTS3"}
            self.geo_meta[item["code"]] = rec
            for al in [item["code"], item["name_en"], item["name_bg"], f"област {item['name_bg']}", f"{item['name_en']} province"]:
                self._alias_map[al.lower().strip()] = rec
                self._alias_map[bg_to_latin(al)] = rec

        for item in self.catalog.get("bg_cities", []):
            rec = {**item, "level": "City"}
            self.geo_meta[item["code"]] = rec
            for al in [item["code"], item["name_en"], item["name_bg"]]:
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
        """Resolve user lines (codes, Bulgarian oblast names, 'ALL_BG_NUTS3', 'ALL_BG_NUTS2', countries, cities)."""
        resolved: Dict[str, Dict[str, Any]] = {}

        for raw in raw_names:
            q = (raw or "").strip()
            if not q:
                continue
            q_up = q.upper()
            q_low = q.lower()

            if q_up in ("ALL_BG_NUTS3", "BG_NUTS3", "ВСИЧКИ ОБЛАСТИ", "28 ОБЛАСТИ"):
                for item in self.catalog.get("bg_nuts3", []):
                    resolved[item["code"]] = {**item, "level": "NUTS3"}
                continue
            if q_up in ("ALL_BG_NUTS2", "BG_NUTS2", "6 РАЙОНА"):
                for item in self.catalog.get("bg_nuts2", []):
                    resolved[item["code"]] = {**item, "level": "NUTS2"}
                continue
            if q_up in ("ALL_BG_CITIES", "BG_CITIES"):
                for item in self.catalog.get("bg_cities", []):
                    resolved[item["code"]] = {**item, "level": "City"}
                continue

            hit = self._alias_map.get(q_low) or self._alias_map.get(bg_to_latin(q))
            if hit:
                resolved[hit["code"]] = dict(hit)
                continue

            if re.match(r"^[A-Z]{2}[A-Z0-9_]{0,8}$", q_up):
                resolved[q_up] = {
                    "code": q_up,
                    "name_en": q_up,
                    "name_bg": q_up,
                    "level": classify_geo_level(q_up),
                }

        return resolved

    def build_api_url(
        self,
        dataset_code: str,
        geo_codes: List[str],
        start_year: Optional[int] = None,
        end_year: Optional[int] = None,
        slim_filters: bool = True,
        geo_param_name: str = "geo",
        include_freq: bool = True,
    ) -> str:
        base = self.catalog.get("api_base_url", EUROSTAT_API_BASE).rstrip("/")
        ds_meta = self.catalog.get("datasets", {}).get(dataset_code, {})
        freq = ds_meta.get("freq", "A")
        # tour_ce_omr & tour_ce_omn12 use annual time + `month` dimension in Eurostat (not freq=M!)
        if dataset_code in ("tour_ce_omr", "tour_ce_omn12"):
            freq = "A"

        params: List[Tuple[str, str]] = [
            ("format", "JSON"),
            ("lang", "EN"),
        ]
        if include_freq and freq in ("M", "A"):
            params.append(("freq", freq))
        for g in geo_codes:
            params.append((geo_param_name, g))

        if slim_filters:
            if dataset_code in ("tour_occ_nim", "tour_occ_arm", "tour_occ_nin3", "tour_occ_nin2"):
                params.append(("unit", "NR"))
                for n_code in ("I551-I553", "I551", "I552", "I553"):
                    params.append(("nace_r2", n_code))
                for r_code in ("TOTAL", "DOM", "FOR"):
                    params.append(("c_resid", r_code))
            elif dataset_code == "tour_occ_mnor":
                # tour_occ_mnor is already hotels I551; omit nace_r2 so Attempt 1 succeeds cleanly
                params.append(("unit", "PC"))
            elif dataset_code == "tour_cap_nuts2":
                params.append(("unit", "NR"))
                # Include BOTH I551-I553 (Establishments & Bed-places) and I551 (Bedrooms)
                params.append(("nace_r2", "I551-I553"))
                params.append(("nace_r2", "I551"))
            elif dataset_code in ("tour_ce_oan3", "tour_ce_oarc", "tour_ce_omr"):
                params.append(("unit", "NR"))
                for r_code in ("TOTAL", "DOM", "FOR"):
                    params.append(("c_resid", r_code))
            elif dataset_code == "tour_ce_omn12":
                params.append(("unit", "NR"))

        if start_year:
            t_start = f"{int(start_year):04d}-01" if (include_freq and freq == "M") else f"{int(start_year):04d}"
            params.append(("sinceTimePeriod", t_start))
        if end_year:
            t_end = f"{int(end_year):04d}-12" if (include_freq and freq == "M") else f"{int(end_year):04d}"
            params.append(("untilTimePeriod", t_end))

        return f"{base}/{dataset_code}?{urllib.parse.urlencode(params)}"

    def _fetch_json_sync(self, url: str, timeout: int = 50) -> Dict[str, Any]:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "ScienceExtreme/1.6.2 (Scientific Research; Eurostat Tourism REST API Client)",
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout, context=_build_ssl_context()) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding", "").lower() == "gzip" or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            return json.loads(raw.decode("utf-8"))

    async def fetch_dataset_batch(
        self,
        dataset_code: str,
        geo_codes: List[str],
        start_year: int,
        end_year: int,
        log_fn: Optional[Callable[[str], None]] = None,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any], str]:
        """Fetch one Eurostat Tourism dataset for a batch of geo/city codes.
        Automatically falls back to looser queries BOTH on HTTP 400 AND on empty HTTP 200 (0 rows)!
        """
        geo_param = "cities" if dataset_code == "tour_ce_oarc" else "geo"
        # (slim_filters, geo_param, start_year, end_year, include_freq)
        attempts_cfg = [
            (True, geo_param, start_year, end_year, True),
            (False, geo_param, start_year, end_year, False),
            (False, "geo" if geo_param == "cities" else geo_param, None, None, False),
        ]
        last_exc: Optional[Exception] = None
        last_meta: Dict[str, Any] = {"dataset": dataset_code}
        last_url = ""

        for slim, g_param, sy, ey, inc_freq in attempts_cfg:
            url = self.build_api_url(
                dataset_code,
                geo_codes,
                sy,
                ey,
                slim_filters=slim,
                geo_param_name=g_param,
                include_freq=inc_freq,
            )
            last_url = url
            for retry in range(1, 3):
                try:
                    payload = await asyncio.to_thread(self._fetch_json_sync, url, 50)
                    rows, meta = decode_jsonstat_to_rows(payload, dataset_code=dataset_code)
                    last_meta = meta
                    if rows:
                        return rows, meta, url
                    # HTTP 200 with 0 observations -> try next looser parameter combination!
                    break
                except urllib.error.HTTPError as exc:
                    last_exc = exc
                    if exc.code == 400:
                        break
                    if exc.code == 404:
                        return [], {"dataset": dataset_code, "error": "HTTP 404 (no data for scope)"}, url
                    if retry < 2:
                        await asyncio.sleep(1.2)
                except Exception as exc:
                    last_exc = exc
                    if retry < 2:
                        await asyncio.sleep(1.2)

        if last_exc is None:
            return [], last_meta, last_url
        if log_fn:
            log_fn(f"   [Eurostat Tourism] {dataset_code}: fetch warning ({last_exc})")
        return [], {"dataset": dataset_code, "error": str(last_exc)}, last_url

    # BaseConnector interface stubs (API connector runs directly through ScienceExtremeEngine)
    async def discover_urls(self, destination, category, filters, page, log_fn=None, stop_check=None):
        return []

    async def extract_property(self, url, destination_info, filters, selected_fields, page, extended_wait=False):
        return {}

    def extract_country_code(self, url: str) -> Optional[str]:
        return None
