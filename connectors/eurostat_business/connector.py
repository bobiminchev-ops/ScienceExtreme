"""Official Eurostat Business Environment & Cities REST API connector for ScienceExtreme v1.6.2 (v13).

100% Authentic Official Eurostat Data Only — Zero Guessing, Zero Fabricated Metrics.
Zero-browser HTTPS JSON-stat 2.0 client covering 3 official Eurostat blocks:
  Block 1 — Business Demography by NUTS 3 Oblast (EBS Regulation):
    * bd_hgnace_r (Active enterprises, births, deaths, high-growth firms by NACE Rev. 2 incl. Sector I Hospitality)
    * bd_size_r   (Business demography by enterprise size class & NUTS 3 region)
  Block 2 — Regional Macroeconomy & Employment by NUTS 3 Oblast:
    * nama_10r_3gdp    (GDP at current market prices: MIO_EUR, EUR_HAB, PPS)
    * nama_10r_3gva    (Gross Value Added by NACE branch incl. G-I Trade/Transport/Accommodation/Food)
    * nama_10r_3empers (Employment in thousand persons by NACE branch)
  Block 3 — City Statistics / Urban Audit (18 Bulgarian Cities BG001C-BG018C & EU Cities):
    * urb_cecfi (Economy and finance — cities)
    * urb_clma  (Labour market — cities)
    * urb_ctour (Culture and tourism — official city nights & bed-places)
    * urb_cpop1 (Population by age group & sex — cities)
"""

from __future__ import annotations

import asyncio
import gzip
import json
import re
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
)
from connectors.eurostat_tourism.connector import classify_geo_level, normalize_annual_year
from core.geo_scope import bg_to_latin


def build_business_dataframes(
    raw_rows: List[Dict[str, Any]],
    geo_labels: Dict[str, Dict[str, str]],
    start_year: int = 2018,
    end_year: int = 2026,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, Dict[str, Dict[str, str]]]:
    """Transform decoded Eurostat Business & Cities rows into 4 SPSS-ready DataFrames + dynamic Codebook metadata:
      1. df_macro_panel   (NUTS3_Macro_Business_Panel — GDP, GVA, Employment + headline Total & Sector I enterprises)
      2. df_bd_detail     (Business_Demography_Detail — pivoted by exact official Eurostat indic_sbs codes)
      3. df_cities_panel  (Cities_Urban_Panel — pivoted by exact official Eurostat indic_ur codes)
      4. df_long          (Long_Raw_Eurostat — 1-to-1 transparent audit log of every decoded Eurostat cell)
      5. dynamic_meta     (Exact Eurostat English labels discovered live for every indic_sbs / indic_ur code)
    """
    long_records: List[Dict[str, Any]] = []
    dynamic_meta: Dict[str, Dict[str, str]] = {}

    for r in raw_rows:
        ds = str(r.get("Dataset") or "").strip()
        raw_t = str(r.get("time") or r.get("Time_Period") or "").strip()
        geo_raw = str(r.get("geo") or r.get("cities") or r.get("Geo_Code") or "").strip().upper()
        if not geo_raw or not raw_t:
            continue

        year = normalize_annual_year(raw_t)
        if year is None or year < start_year or year > end_year:
            continue

        dim_labels = r.get("_dim_labels") or {}
        info = geo_labels.get(geo_raw, {})
        geo_name = info.get("name_bg") or info.get("name_en") or dim_labels.get("geo") or dim_labels.get("cities") or geo_raw
        geo_level = info.get("level") or classify_geo_level(geo_raw)

        unit_code = str(r.get("unit") or "").strip().upper()
        nace_code = str(r.get("nace_r2") or "").strip()
        nace_label = str(dim_labels.get("nace_r2") or r.get("NACE_Label") or "").strip()
        size_code = str(r.get("sizeclas") or "").strip()
        size_label = str(dim_labels.get("sizeclas") or r.get("Size_Label") or "").strip()
        wstatus = str(r.get("wstatus") or "").strip().upper()

        # Identify primary official indicator code & label
        if r.get("indic_sbs"):
            ind_code = str(r["indic_sbs"]).strip().upper()
            ind_label = str(dim_labels.get("indic_sbs") or r.get("Indicator_Label") or ind_code).strip()
            ind_dim = "indic_sbs"
        elif r.get("indic_ur"):
            ind_code = str(r["indic_ur"]).strip().upper()
            ind_label = str(dim_labels.get("indic_ur") or r.get("Indicator_Label") or ind_code).strip()
            ind_dim = "indic_ur"
        elif r.get("indic_sb"):
            ind_code = str(r["indic_sb"]).strip().upper()
            ind_label = str(dim_labels.get("indic_sb") or r.get("Indicator_Label") or ind_code).strip()
            ind_dim = "indic_sb"
        else:
            ind_code = unit_code
            ind_label = str(dim_labels.get("unit") or r.get("Indicator_Label") or unit_code).strip()
            ind_dim = "unit"

        if ind_code and ind_code not in dynamic_meta:
            dynamic_meta[ind_code] = {
                "label_en": ind_label,
                "dataset": ds,
                "dimension": ind_dim,
            }

        long_records.append({
            "Geo_Code": geo_raw,
            "Geo_Name": geo_name,
            "Geo_Level": geo_level,
            "Dataset": ds,
            "Year": year,
            "Indicator_Code": ind_code,
            "Indicator_Label": ind_label,
            "NACE_Activity": nace_code,
            "NACE_Label": nace_label,
            "Size_Class": size_code,
            "Size_Label": size_label,
            "Work_Status": wstatus,
            "Unit": unit_code,
            "Value": float(r["Value"]),
        })

    long_cols = [
        "Geo_Code", "Geo_Name", "Geo_Level", "Dataset", "Year",
        "Indicator_Code", "Indicator_Label", "NACE_Activity", "NACE_Label",
        "Size_Class", "Size_Label", "Work_Status", "Unit", "Value",
    ]
    if not long_records:
        return (
            pd.DataFrame(),
            pd.DataFrame(),
            pd.DataFrame(),
            pd.DataFrame(columns=long_cols),
            dynamic_meta,
        )

    df_long = pd.DataFrame(long_records, columns=long_cols).sort_values(
        by=["Geo_Level", "Geo_Code", "Year", "Dataset", "NACE_Activity", "Size_Class", "Indicator_Code"]
    ).reset_index(drop=True)

    # =========================================================================
    # 1. NUTS3_Macro_Business_Panel (1 row = 1 Geo x 1 Year; official macro + headline BD)
    # =========================================================================
    macro_map: Dict[Tuple[str, int], Dict[str, Any]] = {}

    def get_macro_slot(geo: str, name: str, lvl: str, year: int) -> Dict[str, Any]:
        k = (geo, year)
        if k not in macro_map:
            macro_map[k] = {
                "Geo_Code": geo,
                "Geo_Name": name,
                "Geo_Level": lvl,
                "Year": year,
                "GDP_MIO_EUR": None,
                "GDP_EUR_Per_Capita": None,
                "GDP_PPS_Per_Capita": None,
                "GDP_PPS_EU27_Index": None,
                "GVA_Total_MIO_EUR": None,
                "GVA_GI_Trade_Transp_Hosp_MIO_EUR": None,
                "GVA_BE_Industry_MIO_EUR": None,
                "GVA_F_Construction_MIO_EUR": None,
                "GVA_J_ICT_MIO_EUR": None,
                "GVA_L_RealEstate_MIO_EUR": None,
                "Employment_Total_Ths": None,
                "Employment_GI_Trade_Transp_Hosp_Ths": None,
                "BD_Total_Active_Enterprises": None,
                "BD_Total_Enterprise_Births": None,
                "BD_Total_Enterprise_Deaths": None,
                "BD_Total_HighGrowth_Enterprises": None,
                "BD_SectorI_Hosp_Active_Enterprises": None,
                "BD_SectorI_Hosp_Enterprise_Births": None,
                "BD_SectorI_Hosp_Enterprise_Deaths": None,
                "BD_SectorI_Hosp_HighGrowth_Enterprises": None,
            }
        return macro_map[k]

    for rec in long_records:
        ds = rec["Dataset"]
        if ds not in ("nama_10r_3gdp", "nama_10r_3gva", "nama_10r_3empers", "bd_hgnace_r"):
            continue
        geo = rec["Geo_Code"]
        name = rec["Geo_Name"]
        lvl = rec["Geo_Level"]
        year = rec["Year"]
        unit = rec["Unit"]
        nace = rec["NACE_Activity"]
        ws = rec["Work_Status"]
        ind = rec["Indicator_Code"]
        val = rec["Value"]

        slot = get_macro_slot(geo, name, lvl, year)

        if ds == "nama_10r_3gdp":
            if unit == "MIO_EUR":
                slot["GDP_MIO_EUR"] = val
            elif unit == "EUR_HAB":
                slot["GDP_EUR_Per_Capita"] = val
            elif unit == "PPS_EU27_2020_HAB":
                slot["GDP_PPS_Per_Capita"] = val
            elif unit == "PPS_HAB_EU27_2020":
                slot["GDP_PPS_EU27_Index"] = val
        elif ds == "nama_10r_3gva" and unit in ("CP_MEUR", "MIO_EUR"):
            if nace == "TOTAL":
                slot["GVA_Total_MIO_EUR"] = val
            elif nace == "G-I":
                slot["GVA_GI_Trade_Transp_Hosp_MIO_EUR"] = val
            elif nace == "B-E":
                slot["GVA_BE_Industry_MIO_EUR"] = val
            elif nace == "F":
                slot["GVA_F_Construction_MIO_EUR"] = val
            elif nace == "J":
                slot["GVA_J_ICT_MIO_EUR"] = val
            elif nace == "L":
                slot["GVA_L_RealEstate_MIO_EUR"] = val
        elif ds == "nama_10r_3empers" and unit in ("THS", "THS_PER", "THS_P", "") and ws in ("EMP", "TOTAL", ""):
            if nace == "TOTAL":
                slot["Employment_Total_Ths"] = val
            elif nace == "G-I":
                slot["Employment_GI_Trade_Transp_Hosp_Ths"] = val
        elif ds == "bd_hgnace_r":
            if nace in ("B-S_X_O_S94", "B-S_X_K642"):
                if ind in ("ENT_NR", "V11910"):
                    slot["BD_Total_Active_Enterprises"] = val
                elif ind in ("ENT_BRTH_NR", "ENT_BIR_NR", "V11920"):
                    slot["BD_Total_Enterprise_Births"] = val
                elif ind in ("ENT_DTH_NR", "V11930"):
                    slot["BD_Total_Enterprise_Deaths"] = val
                elif ind in ("ENT_HGRW_NR", "ENT_HG_NR", "ENT_HG10_NR", "V11960"):
                    slot["BD_Total_HighGrowth_Enterprises"] = val
            elif nace == "I":
                if ind in ("ENT_NR", "V11910"):
                    slot["BD_SectorI_Hosp_Active_Enterprises"] = val
                elif ind in ("ENT_BRTH_NR", "ENT_BIR_NR", "V11920"):
                    slot["BD_SectorI_Hosp_Enterprise_Births"] = val
                elif ind in ("ENT_DTH_NR", "V11930"):
                    slot["BD_SectorI_Hosp_Enterprise_Deaths"] = val
                elif ind in ("ENT_HGRW_NR", "ENT_HG_NR", "ENT_HG10_NR", "V11960"):
                    slot["BD_SectorI_Hosp_HighGrowth_Enterprises"] = val

    macro_rows = sorted(macro_map.values(), key=lambda x: (x["Geo_Level"], x["Geo_Code"], x["Year"]))
    df_macro = pd.DataFrame(macro_rows)
    if not df_macro.empty:
        # Pure factual ratio: GVA share of Trade/Transport/Hospitality in Total GVA (%)
        df_macro["GVA_GI_Share_Pct"] = df_macro.apply(
            lambda r: round(r["GVA_GI_Trade_Transp_Hosp_MIO_EUR"] / r["GVA_Total_MIO_EUR"] * 100.0, 2)
            if pd.notna(r["GVA_GI_Trade_Transp_Hosp_MIO_EUR"]) and pd.notna(r["GVA_Total_MIO_EUR"]) and r["GVA_Total_MIO_EUR"] > 0
            else None,
            axis=1,
        )
        df_macro["Employment_GI_Share_Pct"] = df_macro.apply(
            lambda r: round(r["Employment_GI_Trade_Transp_Hosp_Ths"] / r["Employment_Total_Ths"] * 100.0, 2)
            if pd.notna(r["Employment_GI_Trade_Transp_Hosp_Ths"]) and pd.notna(r["Employment_Total_Ths"]) and r["Employment_Total_Ths"] > 0
            else None,
            axis=1,
        )

    # =========================================================================
    # 2. Business_Demography_Detail (100% official bd_hgnace_r & bd_size_r pivoted by exact indic_sbs)
    # =========================================================================
    df_bd_src = df_long[df_long["Dataset"].isin(["bd_hgnace_r", "bd_size_r"])].copy()
    if not df_bd_src.empty:
        df_bd_src["Size_Class"] = df_bd_src["Size_Class"].replace("", "ALL")
        df_bd_src["Size_Label"] = df_bd_src["Size_Label"].replace("", "All size classes")
        idx_cols = ["Geo_Code", "Geo_Name", "Geo_Level", "Year", "Dataset", "NACE_Activity", "NACE_Label", "Size_Class", "Size_Label"]
        df_bd_detail = (
            df_bd_src.pivot_table(
                index=idx_cols,
                columns="Indicator_Code",
                values="Value",
                aggfunc="first",
            )
            .reset_index()
        )
        df_bd_detail.columns.name = None
        df_bd_detail = df_bd_detail.sort_values(["Geo_Level", "Geo_Code", "Year", "Dataset", "NACE_Activity", "Size_Class"]).reset_index(drop=True)
    else:
        df_bd_detail = pd.DataFrame()

    # =========================================================================
    # 3. Cities_Urban_Panel (100% official urb_cecfi, urb_clma, urb_ctour, urb_cpop1 pivoted by exact indic_ur)
    # =========================================================================
    df_urb_src = df_long[df_long["Dataset"].isin(["urb_cecfi", "urb_clma", "urb_ctour", "urb_cpop1"])].copy()
    if not df_urb_src.empty:
        idx_u = ["Geo_Code", "Geo_Name", "Geo_Level", "Year"]
        df_cities = (
            df_urb_src.pivot_table(
                index=idx_u,
                columns="Indicator_Code",
                values="Value",
                aggfunc="first",
            )
            .reset_index()
        )
        df_cities.columns.name = None
        df_cities = df_cities.sort_values(["Geo_Code", "Year"]).reset_index(drop=True)
    else:
        df_cities = pd.DataFrame()

    return df_macro, df_bd_detail, df_cities, df_long, dynamic_meta


class EurostatBusinessConnector(BaseConnector):
    """Official Eurostat Business Environment & City Statistics REST API connector (Zero-browser)."""

    platform_id = "eurostat_business"
    platform_name = "Eurostat Business & Cities (Бизнес)"
    rating_scale_max = 10.0
    requires_browser = False

    def __init__(self):
        exe_side = Path(sys.executable).parent / "connectors" / "eurostat_business" / "catalog.json"
        bundled = (
            Path(sys._MEIPASS) / "connectors" / "eurostat_business" / "catalog.json"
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
        """Resolve Countries, NUTS 2, NUTS 3 oblasts, Cities, ALL_BG_NUTS3, ALL_BG_NUTS2, ALL_BG_CITIES."""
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
            if q_up in ("ALL_BG_CITIES", "BG_CITIES", "18 ГРАДА", "ВСИЧКИ ГРАДОВЕ"):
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
        geo_param_name: Optional[str] = None,
        include_freq: bool = True,
    ) -> str:
        base = self.catalog.get("api_base_url", EUROSTAT_API_BASE).rstrip("/")
        ds_meta = self.catalog.get("datasets", {}).get(dataset_code, {})
        g_param = geo_param_name or ds_meta.get("geo_param", "geo")

        params: List[Tuple[str, str]] = [
            ("format", "JSON"),
            ("lang", "EN"),
        ]
        if include_freq:
            params.append(("freq", "A"))
        for g in geo_codes:
            params.append((g_param, g))

        if slim_filters:
            if dataset_code == "nama_10r_3gdp":
                for u in ("MIO_EUR", "EUR_HAB", "PPS_EU27_2020_HAB", "PPS_HAB_EU27_2020"):
                    params.append(("unit", u))
            elif dataset_code == "nama_10r_3gva":
                params.append(("unit", "CP_MEUR"))
                for n in ("TOTAL", "G-I", "B-E", "F", "J", "K", "L", "M_N", "O-Q", "R-U"):
                    params.append(("nace_r2", n))
            elif dataset_code == "nama_10r_3empers":
                params.append(("wstatus", "EMP"))
                for n in ("TOTAL", "G-I", "B-E", "F", "J", "K", "L", "M_N", "O-Q", "R-U"):
                    params.append(("nace_r2", n))
            elif dataset_code == "bd_size_r":
                # Keep bd_size_r concise: Total Business Economy (B-S_X_O_S94) across all size classes
                params.append(("nace_r2", "B-S_X_O_S94"))

        if start_year:
            params.append(("sinceTimePeriod", f"{int(start_year):04d}"))
        if end_year:
            params.append(("untilTimePeriod", f"{int(end_year):04d}"))

        return f"{base}/{dataset_code}?{urllib.parse.urlencode(params)}"

    def _fetch_json_sync(self, url: str, timeout: int = 55) -> Dict[str, Any]:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "ScienceExtreme/1.6.2 (Scientific Research; Eurostat Business & Cities API Client)",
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
        """Fetch one Eurostat Business/City dataset safely (respects cities dim & time bounds to prevent HTTP 413/400)."""
        ds_meta = self.catalog.get("datasets", {}).get(dataset_code, {})
        default_g = ds_meta.get("geo_param", "geo")
        is_urban = dataset_code.startswith("urb_")

        if is_urban:
            # Urban Audit datasets strictly use `cities` and must keep year bounds to avoid HTTP 413
            attempts_cfg = [
                (False, "cities", start_year, end_year, False),
                (False, "cities", start_year, end_year, True),
            ]
        else:
            attempts_cfg = [
                (True, default_g, start_year, end_year, True),
                (False, default_g, start_year, end_year, False),
            ]

        last_exc: Optional[Exception] = None
        last_meta: Dict[str, Any] = {"dataset": dataset_code}
        last_url = ""
        got_clean_empty_200 = False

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
                    payload = await asyncio.to_thread(self._fetch_json_sync, url, 55)
                    rows, meta = decode_jsonstat_to_rows(payload, dataset_code=dataset_code)
                    last_meta = meta
                    if rows:
                        return rows, meta, url
                    got_clean_empty_200 = True
                    break  # Empty HTTP 200 -> try next looser query (or finish cleanly)
                except urllib.error.HTTPError as exc:
                    last_exc = exc
                    if exc.code in (400, 413):
                        break
                    if exc.code == 404:
                        return [], {"dataset": dataset_code, "error": "HTTP 404 (no data for scope)"}, url
                    if retry < 2:
                        await asyncio.sleep(1.2)
                except Exception as exc:
                    last_exc = exc
                    if retry < 2:
                        await asyncio.sleep(1.2)

        # If Eurostat returned a valid HTTP 200 with 0 observations in the requested period, that is NOT an API error!
        if got_clean_empty_200:
            return [], last_meta, last_url
        if last_exc is None:
            return [], last_meta, last_url
        if log_fn:
            log_fn(f"   [Eurostat Business] {dataset_code}: fetch warning ({last_exc})")
        return [], {"dataset": dataset_code, "error": str(last_exc)}, last_url

    # BaseConnector interface stubs
    async def discover_urls(self, destination, category, filters, page, log_fn=None, stop_check=None):
        return []

    async def extract_property(self, url, destination_info, filters, selected_fields, page, extended_wait=False):
        return {}

    def extract_country_code(self, url: str) -> Optional[str]:
        return None
