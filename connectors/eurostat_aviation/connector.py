"""Official Eurostat Aviation Dissemination REST API connector for ScienceExtreme v1.6.2.

Zero-dependency HTTPS JSON-stat 2.0 client (uses Python stdlib urllib + gzip) retrieving:
  - avia_tf_apal (DOI 10.2908/avia_tf_apal): Total Movements (ACM), Commercial Flights (CACM),
    Passengers Carried (PAS_CRD), Transit Passengers (PAS_TRS), Freight & Mail Tons (FRM_LD_NLD),
    broken down by Airline Licence (TOTAL, LIC_EU, LIC_NEU, UNK).
  - avia_paoa (DOI 10.2908/avia_paoa): Monthly passengers by Schedule (TOTAL, SCHED, NSCHED)
    and Traffic Coverage (TOTAL, NAT, INTL_IEU27_2020, INTL_XEU27_2020).

Automatically computes:
  - Clean wide Monthly_Panel (zero mixed units, zero double counting across airline/schedule tiers)
  - Annual_Seasonality_SCI with SCI_Summer_Pct (JJA), SCI_Winter_Pct (DJF), Peak Month share,
    YoY growth, Non-EU Carrier share, Charter share, and Extra-EU share
  - Normalized Long_Raw_Eurostat tidy dataset ready for SPSS / R / Python.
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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd

from connectors.base_connector import BaseConnector


def _build_ssl_context() -> ssl.SSLContext:
    """Create a verified SSL context that works inside PyInstaller .exe builds."""
    try:
        import certifi
        cafile = certifi.where()
        if cafile and Path(cafile).exists():
            return ssl.create_default_context(cafile=cafile)
    except Exception:
        pass
    return ssl.create_default_context()


EUROSTAT_API_BASE = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data"


def decode_jsonstat_to_rows(payload: Dict[str, Any], dataset_code: str = "") -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Decode any valid Eurostat JSON-stat 2.0 response into tidy observation dicts.

    Supports both sparse dict-encoded and dense list-encoded `value` arrays, as well as
    dict-encoded and list-encoded `category.index` maps.
    """
    dim_ids: List[str] = list(payload.get("id") or [])
    sizes: List[int] = [int(s) for s in (payload.get("size") or [])]
    dimensions: Dict[str, Any] = payload.get("dimension") or {}
    raw_values = payload.get("value")

    meta = {
        "dataset": dataset_code,
        "label": payload.get("label", ""),
        "updated": payload.get("updated", ""),
        "source": payload.get("source", "Eurostat"),
    }

    if not dim_ids or not sizes or raw_values is None:
        return [], meta

    # Build position -> code and code -> label mappings for every dimension
    pos_to_code: List[List[str]] = []
    code_to_label: List[Dict[str, str]] = []
    for d_idx, dim_name in enumerate(dim_ids):
        cat = (dimensions.get(dim_name) or {}).get("category") or {}
        cat_index = cat.get("index")
        cat_label = cat.get("label") or {}
        size_d = sizes[d_idx]
        mapping = [""] * size_d
        if isinstance(cat_index, dict):
            for code, pos in cat_index.items():
                p_int = int(pos)
                if 0 <= p_int < size_d:
                    mapping[p_int] = str(code)
        elif isinstance(cat_index, list):
            for p_int, code in enumerate(cat_index[:size_d]):
                mapping[p_int] = str(code)
        pos_to_code.append(mapping)
        code_to_label.append({str(k): str(v) for k, v in cat_label.items()} if isinstance(cat_label, dict) else {})

    # Compute row-major strides (last dimension varies fastest)
    strides: List[int] = [1] * len(sizes)
    for i in range(len(sizes) - 2, -1, -1):
        strides[i] = strides[i + 1] * sizes[i + 1]

    if isinstance(raw_values, dict):
        items_iter = ((int(k), v) for k, v in raw_values.items() if v is not None)
    elif isinstance(raw_values, list):
        items_iter = ((idx, v) for idx, v in enumerate(raw_values) if v is not None)
    else:
        return [], meta

    rows: List[Dict[str, Any]] = []
    for flat_idx, val in items_iter:
        try:
            num_val = float(val)
        except (TypeError, ValueError):
            continue
        row: Dict[str, Any] = {"Dataset": dataset_code}
        dim_labels: Dict[str, str] = {}
        for d_idx, dim_name in enumerate(dim_ids):
            pos = (flat_idx // strides[d_idx]) % sizes[d_idx]
            code_val = pos_to_code[d_idx][pos]
            row[dim_name] = code_val
            lbl_val = code_to_label[d_idx].get(code_val)
            if lbl_val:
                dim_labels[dim_name] = lbl_val
        if dim_labels:
            row["_dim_labels"] = dim_labels
        row["Value"] = num_val
        rows.append(row)

    return rows, meta


def normalize_time_period(raw_time: str) -> Optional[Tuple[str, int, int, str]]:
    """Parse Eurostat monthly time strings ('2025-01' or '2025-M01' or '2025M01').

    Returns (time_period 'YYYY-MM', year int, month int, iso_date 'YYYY-MM-01') or None.
    """
    if not raw_time:
        return None
    s = str(raw_time).strip().replace("-M", "-").replace("M", "-")
    m = re.match(r"^(\d{4})-(\d{2})$", s)
    if not m:
        return None
    year = int(m.group(1))
    month = int(m.group(2))
    if not (1 <= month <= 12):
        return None
    ym = f"{year:04d}-{month:02d}"
    return ym, year, month, f"{ym}-01"


def build_aviation_dataframes(
    raw_rows: List[Dict[str, Any]],
    airport_labels: Dict[str, Dict[str, str]],
    start_year: int = 2015,
    end_year: int = 2026,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Transform decoded Eurostat rows (avia_tf_apal + optional avia_paoa) into 3 scientific tables:
      1. df_monthly_panel: 1 row per (Airport_Code, Year, Month), separated clean columns, zero double counting.
      2. df_annual_sci: 1 row per (Airport_Code, Year) with SCI_Summer_Pct, SCI_Winter_Pct, YoY & shares.
      3. df_long_raw: Normalized tidy long format for SPSS / R / Python.
    """
    long_records: List[Dict[str, Any]] = []
    for r in raw_rows:
        parsed_t = normalize_time_period(r.get("time") or r.get("Time_Period") or "")
        if not parsed_t:
            continue
        ym, year, month, iso_date = parsed_t
        if year < start_year or year > end_year:
            continue

        airp_code = str(r.get("rep_airp") or r.get("Airport_Code") or "").strip().upper()
        if not airp_code:
            continue
        info = airport_labels.get(airp_code, {})
        airp_name = info.get("name_en") or airp_code
        cc = info.get("country_code") or (airp_code[:2] if "_" in airp_code else "")

        long_records.append({
            "Airport_Code": airp_code,
            "Airport_Name": airp_name,
            "Country_Code": cc,
            "Dataset": r.get("Dataset", "avia_tf_apal"),
            "Freq": r.get("freq", "M"),
            "Unit": r.get("unit", ""),
            "Traffic_Measure": r.get("tra_meas", ""),
            "Airline_License": r.get("airline", ""),
            "Schedule": r.get("schedule", ""),
            "Coverage": r.get("tra_cov", ""),
            "Time_Period": ym,
            "Year": year,
            "Month": month,
            "Date": iso_date,
            "Value": float(r["Value"]),
        })

    long_cols = [
        "Airport_Code", "Airport_Name", "Country_Code", "Dataset", "Freq",
        "Unit", "Traffic_Measure", "Airline_License", "Schedule", "Coverage",
        "Time_Period", "Year", "Month", "Date", "Value",
    ]
    if not long_records:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(columns=long_cols)

    df_long = pd.DataFrame(long_records, columns=long_cols)
    df_long = df_long.sort_values(
        by=["Airport_Code", "Date", "Dataset", "Traffic_Measure", "Airline_License", "Schedule", "Coverage"]
    ).reset_index(drop=True)

    # --- Build clean wide Monthly_Panel (1 row = 1 Airport x 1 Month) ---
    panel_map: Dict[Tuple[str, int, int], Dict[str, Any]] = {}

    def get_slot(code: str, name: str, cc: str, year: int, month: int, ym: str, iso_date: str) -> Dict[str, Any]:
        key = (code, year, month)
        if key not in panel_map:
            panel_map[key] = {
                "Airport_Code": code,
                "Airport_Name": name,
                "Country_Code": cc,
                "Year": year,
                "Month": month,
                "Time_Period": ym,
                "Date": iso_date,
                "Passengers_Total": None,
                "Transit_Passengers": None,
                "Commercial_Flights": None,
                "Total_Movements": None,
                "Cargo_Tons": None,
                "Passengers_EU_Carrier": None,
                "Passengers_NonEU_Carrier": None,
                "Passengers_Unknown_Carrier": None,
                "Flights_EU_Carrier": None,
                "Flights_NonEU_Carrier": None,
                "Cargo_EU_Carrier_Tons": None,
                "Cargo_NonEU_Carrier_Tons": None,
                "Passengers_Scheduled": None,
                "Passengers_Charter": None,
                "Passengers_Domestic": None,
                "Passengers_IntraEU": None,
                "Passengers_ExtraEU": None,
            }
        return panel_map[key]

    for rec in long_records:
        slot = get_slot(
            rec["Airport_Code"], rec["Airport_Name"], rec["Country_Code"],
            rec["Year"], rec["Month"], rec["Time_Period"], rec["Date"],
        )
        ds = rec["Dataset"]
        tm = rec["Traffic_Measure"]
        al = rec["Airline_License"]
        sch = rec["Schedule"]
        cov = rec["Coverage"]
        unit = rec["Unit"]
        val = rec["Value"]

        if ds == "avia_tf_apal":
            if al == "TOTAL":
                if tm == "PAS_CRD" and unit in ("PAS", ""):
                    slot["Passengers_Total"] = val
                elif tm == "PAS_TRS" and unit in ("PAS", ""):
                    slot["Transit_Passengers"] = val
                elif tm == "CACM" and unit in ("MOVE", ""):
                    slot["Commercial_Flights"] = val
                elif tm == "ACM" and unit in ("MOVE", ""):
                    slot["Total_Movements"] = val
                elif tm == "FRM_LD_NLD" and unit in ("T", ""):
                    slot["Cargo_Tons"] = val
            elif al == "LIC_EU":
                if tm == "PAS_CRD":
                    slot["Passengers_EU_Carrier"] = val
                elif tm == "CACM":
                    slot["Flights_EU_Carrier"] = val
                elif tm == "FRM_LD_NLD":
                    slot["Cargo_EU_Carrier_Tons"] = val
            elif al == "LIC_NEU":
                if tm == "PAS_CRD":
                    slot["Passengers_NonEU_Carrier"] = val
                elif tm == "CACM":
                    slot["Flights_NonEU_Carrier"] = val
                elif tm == "FRM_LD_NLD":
                    slot["Cargo_NonEU_Carrier_Tons"] = val
            elif al == "UNK":
                if tm == "PAS_CRD":
                    slot["Passengers_Unknown_Carrier"] = val

        elif ds == "avia_paoa":
            # Strictly use PAS_CRD + unit=PAS to avoid mixing arrivals/departures/flights
            if tm == "PAS_CRD" and unit in ("PAS", ""):
                is_total_sch = sch in ("TOTAL", "TOT")
                if cov == "TOTAL":
                    if is_total_sch and slot["Passengers_Total"] is None:
                        slot["Passengers_Total"] = val
                    elif sch == "SCHED":
                        slot["Passengers_Scheduled"] = val
                    elif sch in ("NSCHED", "N_SCHED"):
                        slot["Passengers_Charter"] = val
                if is_total_sch:
                    if cov == "NAT":
                        slot["Passengers_Domestic"] = val
                    elif cov == "INTL_IEU27_2020":
                        slot["Passengers_IntraEU"] = val
                        slot["_ieu27_locked"] = True
                    elif cov in ("INTL_IEU28", "INTL_IEU") and not slot.get("_ieu27_locked"):
                        if slot["Passengers_IntraEU"] is None:
                            slot["Passengers_IntraEU"] = val
                    elif cov == "INTL_XEU27_2020":
                        slot["Passengers_ExtraEU"] = val
                        slot["_xeu27_locked"] = True
                    elif cov in ("INTL_XEU28", "INTL_XEU") and not slot.get("_xeu27_locked"):
                        if slot["Passengers_ExtraEU"] is None:
                            slot["Passengers_ExtraEU"] = val

    panel_rows = sorted(panel_map.values(), key=lambda x: (x["Airport_Code"], x["Year"], x["Month"]))
    for row in panel_rows:
        row.pop("_ieu27_locked", None)
        row.pop("_xeu27_locked", None)
        p_tot = row["Passengers_Total"]
        if p_tot and p_tot > 0:
            row["Share_NonEU_Carrier_Pct"] = (
                round(row["Passengers_NonEU_Carrier"] / p_tot * 100.0, 2)
                if row["Passengers_NonEU_Carrier"] is not None else None
            )
            row["Share_Charter_Pct"] = (
                round(row["Passengers_Charter"] / p_tot * 100.0, 2)
                if row["Passengers_Charter"] is not None else None
            )
            row["Share_ExtraEU_Pct"] = (
                round(row["Passengers_ExtraEU"] / p_tot * 100.0, 2)
                if row["Passengers_ExtraEU"] is not None else None
            )
        else:
            row["Share_NonEU_Carrier_Pct"] = None
            row["Share_Charter_Pct"] = None
            row["Share_ExtraEU_Pct"] = None

    df_monthly = pd.DataFrame(panel_rows)

    # --- Build Annual_Seasonality_SCI summary ---
    annual_rows: List[Dict[str, Any]] = []
    if not df_monthly.empty:
        for (airp_code, year), grp in df_monthly.groupby(["Airport_Code", "Year"], sort=True):
            airp_name = grp["Airport_Name"].iloc[0]
            cc = grp["Country_Code"].iloc[0]
            pas_valid = grp.dropna(subset=["Passengers_Total"])
            months_reported = int(pas_valid["Month"].nunique())
            complete_year = 1 if months_reported == 12 else 0

            ann_pas = float(pas_valid["Passengers_Total"].sum()) if not pas_valid.empty else None
            jja_pas = float(pas_valid[pas_valid["Month"].isin([6, 7, 8])]["Passengers_Total"].sum()) if not pas_valid.empty else None
            djf_pas = float(pas_valid[pas_valid["Month"].isin([12, 1, 2])]["Passengers_Total"].sum()) if not pas_valid.empty else None

            if complete_year and ann_pas and ann_pas > 0:
                sci_summer = round(jja_pas / ann_pas * 100.0, 2)
                sci_winter = round(djf_pas / ann_pas * 100.0, 2)
            else:
                sci_summer = None
                sci_winter = None

            if not pas_valid.empty and ann_pas and ann_pas > 0:
                peak_row = pas_valid.loc[pas_valid["Passengers_Total"].idxmax()]
                peak_month = int(peak_row["Month"])
                peak_pas = float(peak_row["Passengers_Total"])
                peak_share = round(peak_pas / ann_pas * 100.0, 2) if complete_year else None
            else:
                peak_month, peak_pas, peak_share = None, None, None

            def sum_or_none(col: str) -> Optional[float]:
                s = grp[col].dropna()
                return round(float(s.sum()), 2) if not s.empty else None

            ann_cacm = sum_or_none("Commercial_Flights")
            ann_acm = sum_or_none("Total_Movements")
            ann_cargo = sum_or_none("Cargo_Tons")
            ann_eu_c = sum_or_none("Passengers_EU_Carrier")
            ann_neu_c = sum_or_none("Passengers_NonEU_Carrier")
            ann_sched = sum_or_none("Passengers_Scheduled")
            ann_charter = sum_or_none("Passengers_Charter")
            ann_extra = sum_or_none("Passengers_ExtraEU")
            ann_intra = sum_or_none("Passengers_IntraEU")

            # Compute carrier / charter / extra-EU shares only when denominator > 0
            neu_denom = (ann_eu_c or 0.0) + (ann_neu_c or 0.0)
            neu_share = round(ann_neu_c / neu_denom * 100.0, 2) if (ann_neu_c is not None and neu_denom > 0) else None
            ch_denom = (ann_sched or 0.0) + (ann_charter or 0.0)
            ch_share = round(ann_charter / ch_denom * 100.0, 2) if (ann_charter is not None and ch_denom > 0) else None
            ex_denom = (ann_intra or 0.0) + (ann_extra or 0.0)
            ex_share = round(ann_extra / ex_denom * 100.0, 2) if (ann_extra is not None and ex_denom > 0) else None

            annual_rows.append({
                "Airport_Code": airp_code,
                "Airport_Name": airp_name,
                "Country_Code": cc,
                "Year": int(year),
                "Months_Reported": months_reported,
                "Complete_Year": complete_year,
                "Annual_Passengers": round(ann_pas, 0) if ann_pas is not None else None,
                "Summer_Passengers_JJA": round(jja_pas, 0) if jja_pas is not None else None,
                "Winter_Passengers_DJF": round(djf_pas, 0) if djf_pas is not None else None,
                "SCI_Summer_Pct": sci_summer,
                "SCI_Winter_Pct": sci_winter,
                "Peak_Month": peak_month,
                "Peak_Month_Passengers": round(peak_pas, 0) if peak_pas is not None else None,
                "Peak_Month_Share_Pct": peak_share,
                "Annual_Commercial_Flights": ann_cacm,
                "Annual_Total_Movements": ann_acm,
                "Annual_Cargo_Tons": ann_cargo,
                "YoY_Passengers_Pct": None,
                "NonEU_Carrier_Share_Pct": neu_share,
                "Charter_Share_Pct": ch_share,
                "ExtraEU_Share_Pct": ex_share,
            })

    df_annual = pd.DataFrame(annual_rows)
    if not df_annual.empty:
        df_annual = df_annual.sort_values(["Airport_Code", "Year"]).reset_index(drop=True)
        for airp_code, idxs in df_annual.groupby("Airport_Code").groups.items():
            idx_list = list(idxs)
            for pos in range(1, len(idx_list)):
                prev_i = idx_list[pos - 1]
                cur_i = idx_list[pos]
                if (
                    df_annual.at[cur_i, "Year"] == df_annual.at[prev_i, "Year"] + 1
                    and df_annual.at[cur_i, "Complete_Year"] == 1
                    and df_annual.at[prev_i, "Complete_Year"] == 1
                ):
                    p_prev = df_annual.at[prev_i, "Annual_Passengers"]
                    p_cur = df_annual.at[cur_i, "Annual_Passengers"]
                    if pd.notna(p_prev) and pd.notna(p_cur) and float(p_prev) > 0:
                        df_annual.at[cur_i, "YoY_Passengers_Pct"] = round(
                            (float(p_cur) - float(p_prev)) / float(p_prev) * 100.0, 2
                        )

    return df_monthly, df_annual, df_long


class EurostatAviationConnector(BaseConnector):
    """Official Eurostat Aviation Dissemination REST API connector (no browser required)."""

    platform_id = "eurostat_aviation"
    platform_name = "Eurostat Aviation"
    rating_scale_max = 10.0
    requires_browser = False

    def __init__(self):
        exe_side = Path(sys.executable).parent / "connectors" / "eurostat_aviation" / "airports.json"
        bundled = (
            Path(sys._MEIPASS) / "connectors" / "eurostat_aviation" / "airports.json"
            if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
            else Path(__file__).parent / "airports.json"
        )
        self.catalog_path = exe_side if (getattr(sys, "frozen", False) and exe_side.exists()) else bundled
        self.catalog = json.loads(self.catalog_path.read_text(encoding="utf-8"))
        self._alias_map: Dict[str, Dict[str, Any]] = {}
        self._by_code: Dict[str, Dict[str, Any]] = {}
        for ap in self.catalog.get("airports", []):
            code = ap["rep_airp"].upper()
            self._by_code[code] = ap
            self._alias_map[code.lower()] = ap
            for al in ap.get("aliases", []):
                self._alias_map[al.lower().strip()] = ap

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

    def resolve_airport(self, raw_query: str, country_hint: Optional[str] = None) -> Optional[Dict[str, str]]:
        """Resolve city name, IATA, ICAO, or Eurostat rep_airp code to official Eurostat code."""
        q = (raw_query or "").strip()
        if not q:
            return None
        low = q.lower().strip()
        if low in self._alias_map:
            ap = self._alias_map[low]
            return {
                "rep_airp": ap["rep_airp"],
                "name_en": ap["name_en"],
                "name_bg": ap["name_bg"],
                "country_code": ap["country_code"],
            }
        # Match explicit Eurostat code e.g. BG_LBBG, AT_LOWW, DE_EDDF
        m_full = re.match(r"^([A-Za-z]{2})_([A-Za-z0-9]{4})$", q)
        if m_full:
            cc = m_full.group(1).upper()
            icao = m_full.group(2).upper()
            code = f"{cc}_{icao}"
            return {
                "rep_airp": code,
                "name_en": code,
                "name_bg": code,
                "country_code": cc,
            }
        # Match 4-letter ICAO code if country_hint provided (or LBxx -> BG)
        m_icao = re.match(r"^([A-Za-z]{4})$", q)
        if m_icao:
            icao = m_icao.group(1).upper()
            cc = (country_hint or ("BG" if icao.startswith("LB") else "")).upper()
            if cc:
                code = f"{cc}_{icao}"
                return {
                    "rep_airp": code,
                    "name_en": code,
                    "name_bg": code,
                    "country_code": cc,
                }
        # Substring fallback against known aliases (e.g. "Burgas Municipality" -> Burgas Airport)
        for alias, ap in self._alias_map.items():
            if len(alias) >= 4 and alias in low:
                return {
                    "rep_airp": ap["rep_airp"],
                    "name_en": ap["name_en"],
                    "name_bg": ap["name_bg"],
                    "country_code": ap["country_code"],
                }
        return None

    def build_api_url(
        self,
        dataset_code: str,
        rep_airp: str,
        start_year: Optional[int] = None,
        end_year: Optional[int] = None,
        slim_paoa: bool = True,
    ) -> str:
        base = self.catalog.get("api_base_url", EUROSTAT_API_BASE).rstrip("/")
        params = [
            ("format", "JSON"),
            ("lang", "EN"),
            ("freq", "M"),
            ("rep_airp", rep_airp),
        ]
        if dataset_code == "avia_paoa" and slim_paoa:
            params.append(("tra_meas", "PAS_CRD"))
            params.append(("unit", "PAS"))
        if start_year:
            params.append(("sinceTimePeriod", f"{int(start_year):04d}-01"))
        if end_year:
            params.append(("untilTimePeriod", f"{int(end_year):04d}-12"))
        return f"{base}/{dataset_code}?{urllib.parse.urlencode(params)}"

    def _fetch_json_sync(self, url: str, timeout: int = 45) -> Dict[str, Any]:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "ScienceExtreme/1.6.2 (Scientific Research; Eurostat REST API Client)",
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout, context=_build_ssl_context()) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding", "").lower() == "gzip" or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            return json.loads(raw.decode("utf-8"))

    async def fetch_airport_dataset(
        self,
        dataset_code: str,
        rep_airp: str,
        start_year: int,
        end_year: int,
        log_fn: Optional[Callable[[str], None]] = None,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any], str]:
        """Fetch one Eurostat dataset for one airport with automatic fallback and retries."""
        url = self.build_api_url(dataset_code, rep_airp, start_year, end_year)
        last_exc: Optional[Exception] = None

        for attempt in range(1, 4):
            try:
                payload = await asyncio.to_thread(self._fetch_json_sync, url, 45)
                rows, meta = decode_jsonstat_to_rows(payload, dataset_code=dataset_code)
                return rows, meta, url
            except urllib.error.HTTPError as exc:
                last_exc = exc
                if exc.code == 400 and ("sinceTimePeriod" in url or "untilTimePeriod" in url or "tra_meas=PAS_CRD" in url):
                    # Retry without optional filters and filter locally
                    url = self.build_api_url(dataset_code, rep_airp, None, None, slim_paoa=False)
                    if log_fn:
                        log_fn(f"   [Eurostat] {dataset_code}/{rep_airp}: retrying full time span (local filter)...")
                    continue
                if exc.code == 404:
                    if log_fn:
                        log_fn(f"   [Eurostat] {dataset_code}/{rep_airp}: no data returned (HTTP 404).")
                    return [], {"dataset": dataset_code, "error": "HTTP 404"}, url
                if attempt < 3:
                    await asyncio.sleep(1.2 * attempt)
            except Exception as exc:
                last_exc = exc
                if attempt < 3:
                    await asyncio.sleep(1.2 * attempt)

        if log_fn:
            log_fn(f"   [Eurostat] {dataset_code}/{rep_airp}: fetch failed ({last_exc}).")
        return [], {"dataset": dataset_code, "error": str(last_exc)}, url

    # BaseConnector interface stubs (API connector runs directly through ScienceExtremeEngine)
    async def discover_urls(
        self,
        destination: str,
        category: str,
        filters: Dict[str, Any],
        page: Any,
        log_fn: Optional[Callable[[str], None]] = None,
        stop_check: Optional[Callable[[], bool]] = None,
    ) -> List[Dict[str, Any]]:
        ap = self.resolve_airport(destination, filters.get("geo_expected_country_code"))
        if not ap:
            return []
        return [{
            "Destination_Query": destination,
            "Destination_Category": category,
            "Property_URL": self.build_api_url("avia_tf_apal", ap["rep_airp"]),
            "Airport_Info": ap,
        }]

    async def extract_property(
        self,
        url: str,
        destination_info: Dict[str, Any],
        filters: Dict[str, Any],
        selected_fields: List[str],
        page: Any,
        extended_wait: bool = False,
    ) -> Dict[str, Any]:
        return {}

    def extract_country_code(self, url: str) -> Optional[str]:
        m = re.search(r"rep_airp=([A-Za-z]{2})_", url or "")
        return m.group(1).lower() if m else None
