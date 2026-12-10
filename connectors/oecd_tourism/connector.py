"""Official OECD Data Explorer — Tourism Statistics (OECD.CFE.TOU) SDMX REST API connector for ScienceExtreme v1.6.2 (v18).

100% Authentic Official OECD Data Only — Zero Browser Required, Zero API Key Required.
Direct HTTPS SDMX CSV client (`Accept: application/vnd.sdmx.data+csv;charset=utf-8;labels=both`) covering
all 7 verified OECD Tourism dataflows:
  Block 1 (Flows):
    - DSD_TOURISM_INTER@DF_INBOUND  (v1.1) — Inbound tourism (nights, arrivals)
    - DSD_TOURISM_DOM@DF_DOMESTIC   (v1.3) — Domestic tourism (nights, trips)
    - DSD_TOURISM_INTER@DF_OUTBOUND (v1.1) — Outbound tourism (departures)
  Block 2 (Economy / TSA):
    - DSD_TOURISM_KEY@DF_KEY_IND_PC     (v1.0) — Tourism share of GDP, GVA & Employment (TSA)
    - DSD_TOURISM_RECEIPTS@DF_RECEIPTS  (v1.0) — Tourism receipts & expenditure
    - DSD_TOURISM_EXP@DF_EXPENDITURE    (v1.0) — Internal tourism consumption by product
  Block 3 (Enterprises & Employment):
    - DSD_TOURISM_ENT_EMP@DF_ENT_EMP (v1.1) — Tourism enterprises & employment by economic activity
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
from core.geo_scope import bg_to_latin


BGN_PER_EUR_FIXED = 1.95583
OECD_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def split_sdmx_code_label(raw: Any) -> Tuple[str, str]:
    """Split SDMX `CODE: Label` cell (e.g., 'BGR: Bulgaria') into ('BGR', 'Bulgaria')."""
    if raw is None:
        return "", ""
    s = str(raw).strip()
    if not s:
        return "", ""
    if ": " in s:
        code, lbl = s.split(": ", 1)
        return code.strip(), lbl.strip()
    return s, s


def parse_sdmx_float(raw: Any) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return None
    s = str(raw).strip().replace(",", ".")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_oecd_sdmx_csv(
    csv_text: str,
    dataflow_id: str,
    selected_iso3: Optional[Set[str]] = None,
    start_year: int = 2018,
    end_year: int = 2026,
    bgn_per_eur: float = BGN_PER_EUR_FIXED,
) -> List[Dict[str, Any]]:
    """Decode one OECD SDMX CSV-with-labels response into clean tidy observation records."""
    if not csv_text or not csv_text.strip():
        return []
    reader = csv.DictReader(io.StringIO(csv_text))
    cols = reader.fieldnames or []
    if not cols:
        return []

    def _find_col(prefix: str) -> Optional[str]:
        p_up = prefix.upper()
        for c in cols:
            c_up = c.strip().upper()
            if c_up == p_up or c_up.startswith(p_up + ":"):
                return c
        return None

    col_ref = _find_col("REF_AREA")
    col_meas = _find_col("MEASURE")
    col_unit = _find_col("UNIT_MEASURE")
    col_time = _find_col("TIME_PERIOD")
    col_val = _find_col("OBS_VALUE")
    col_mult = _find_col("UNIT_MULT")
    col_stat = _find_col("OBS_STATUS")
    col_act = _find_col("ACTIVITY")
    col_prod = _find_col("PRODUCT")
    col_serv = _find_col("SERVICE")
    col_vis = _find_col("VISITOR_TYPE")
    col_acc = _find_col("ACCOMMODATION_TYPE")
    col_cpart = _find_col("COUNTERPART_AREA")
    col_src = _find_col("SOURCE")

    rows_out: List[Dict[str, Any]] = []
    for r in reader:
        val = parse_sdmx_float(r.get(col_val)) if col_val else None
        if val is None:
            continue

        ref_code, ref_lbl = split_sdmx_code_label(r.get(col_ref)) if col_ref else ("", "")
        ref_code = ref_code.upper()
        if not ref_code:
            continue
        if selected_iso3 and ref_code not in selected_iso3:
            continue

        tp_raw = str(r.get(col_time) or "").strip() if col_time else ""
        m_y = re.match(r"^(\d{4})", tp_raw)
        year = int(m_y.group(1)) if m_y else None
        if year is not None and (year < start_year or year > end_year):
            continue

        m_code, m_lbl = split_sdmx_code_label(r.get(col_meas)) if col_meas else ("", "")
        u_code, u_lbl = split_sdmx_code_label(r.get(col_unit)) if col_unit else ("", "")
        mult_code, mult_lbl = split_sdmx_code_label(r.get(col_mult)) if col_mult else ("0", "Units")
        st_code, st_lbl = split_sdmx_code_label(r.get(col_stat)) if col_stat else ("", "")

        act_code, act_lbl = split_sdmx_code_label(r.get(col_act)) if col_act else ("", "")
        prod_code, prod_lbl = split_sdmx_code_label(r.get(col_prod)) if col_prod else ("", "")
        serv_code, serv_lbl = split_sdmx_code_label(r.get(col_serv)) if col_serv else ("", "")
        vis_code, vis_lbl = split_sdmx_code_label(r.get(col_vis)) if col_vis else ("", "")
        acc_code, acc_lbl = split_sdmx_code_label(r.get(col_acc)) if col_acc else ("", "")
        cp_code, cp_lbl = split_sdmx_code_label(r.get(col_cpart)) if col_cpart else ("", "")
        src_code, _ = split_sdmx_code_label(r.get(col_src)) if col_src else ("", "")

        breakdown_code = act_code or prod_code or serv_code or ""
        breakdown_lbl = act_lbl or prod_lbl or serv_lbl or ""

        # Convert Bulgarian BGN / XDC monetary series to EUR using the official fixed peg 1.95583
        val_eur_bg: Optional[float] = None
        if u_code == "EUR":
            val_eur_bg = round(val, 4)
        elif u_code == "BGN" or (ref_code == "BGR" and u_code == "XDC"):
            val_eur_bg = round(val / bgn_per_eur, 4)

        rows_out.append({
            "Dataflow_ID": dataflow_id,
            "Ref_Area_Code": ref_code,
            "Ref_Area_Name": ref_lbl or ref_code,
            "Year": year,
            "Time_Period": tp_raw,
            "Measure_Code": m_code,
            "Measure_Label": m_lbl,
            "Unit_Code": u_code,
            "Unit_Label": u_lbl,
            "Unit_Multiplier_Code": mult_code,
            "Unit_Multiplier_Label": mult_lbl,
            "Breakdown_Code": breakdown_code,
            "Breakdown_Label": breakdown_lbl,
            "Visitor_Type_Code": vis_code,
            "Visitor_Type_Label": vis_lbl,
            "Accommodation_Type_Code": acc_code,
            "Accommodation_Type_Label": acc_lbl,
            "Counterpart_Area_Code": cp_code,
            "Counterpart_Area_Label": cp_lbl,
            "Source_Code": src_code,
            "Obs_Status": st_code,
            "Value": val,
            "Value_EUR_If_BGN_or_EUR": val_eur_bg,
        })

    return rows_out


def build_oecd_tourism_dataframes(
    tidy_rows: List[Dict[str, Any]],
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Build 3 SPSS-ready DataFrames from OECD Tourism tidy records:
      1. df_summary    (OECD_Country_Summary_Panel — 1 row = 1 Country x 1 Year)
      2. df_ent_emp    (OECD_Enterprises_Activity — pivoted DF_ENT_EMP by economic activity)
      3. df_tidy       (OECD_Tourism_Tidy_Long — full 1-to-1 official SDMX observations)
    """
    tidy_cols = [
        "Dataflow_ID", "Ref_Area_Code", "Ref_Area_Name", "Year", "Time_Period",
        "Measure_Code", "Measure_Label", "Unit_Code", "Unit_Label",
        "Unit_Multiplier_Code", "Unit_Multiplier_Label",
        "Breakdown_Code", "Breakdown_Label",
        "Visitor_Type_Code", "Visitor_Type_Label",
        "Accommodation_Type_Code", "Accommodation_Type_Label",
        "Counterpart_Area_Code", "Counterpart_Area_Label",
        "Source_Code", "Obs_Status", "Value", "Value_EUR_If_BGN_or_EUR",
    ]
    if not tidy_rows:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(columns=tidy_cols)

    df_tidy = pd.DataFrame(tidy_rows, columns=tidy_cols).sort_values(
        ["Ref_Area_Code", "Year", "Dataflow_ID", "Measure_Code", "Breakdown_Code"]
    ).reset_index(drop=True)

    # 1. Country x Year Summary Panel
    summary_map: Dict[Tuple[str, int], Dict[str, Any]] = {}

    def _slot(code: str, name: str, year: int) -> Dict[str, Any]:
        k = (code, year)
        if k not in summary_map:
            summary_map[k] = {
                "Ref_Area_Code": code,
                "Ref_Area_Name": name,
                "Year": year,
                "Inbound_Nights_All_Accom": None,
                "Domestic_Nights_All_Accom": None,
                "Total_Accom_Nights_Derived": None,
                "Inbound_Nights_Share_Pct": None,
                "Outbound_Departures_Total": None,
                "Tourism_GDP_Direct_Share_Pct": None,
                "Tourism_GVA_Direct_Share_Pct": None,
                "Tourism_Emp_Direct_Share_Pct": None,
                "Domestic_Receipts_M_Local": None,
                "Domestic_Receipts_M_EUR": None,
                "Inbound_Receipts_M_Local": None,
                "Internal_Tourism_Exp_Total_M_Local": None,
                "Internal_Tourism_Exp_Accom_M_Local": None,
                "Internal_Tourism_Exp_Accom_M_EUR": None,
                "Tourism_Accom_Enterprises": None,
                "Tourism_Food_Enterprises": None,
                "Tourism_Accom_Employment": None,
                "Tourism_Food_Employment": None,
            }
        return summary_map[k]

    for r in tidy_rows:
        yr = r.get("Year")
        if yr is None:
            continue
        code = r["Ref_Area_Code"]
        name = r["Ref_Area_Name"]
        df_id = r["Dataflow_ID"]
        meas = r["Measure_Code"]
        unit = r["Unit_Code"]
        brk = r["Breakdown_Code"]
        vis = r["Visitor_Type_Code"]
        acc = r["Accommodation_Type_Code"]
        cp = r["Counterpart_Area_Code"]
        val = r["Value"]
        val_eur = r["Value_EUR_If_BGN_or_EUR"]
        mult = r["Unit_Multiplier_Code"]

        sl = _slot(code, name, int(yr))

        if df_id == "DSD_TOURISM_KEY@DF_KEY_IND_PC":
            if meas == "GDP_SH":
                sl["Tourism_GDP_Direct_Share_Pct"] = round(val, 2)
            elif meas == "GVA_SH":
                sl["Tourism_GVA_Direct_Share_Pct"] = round(val, 2)
            elif meas == "EMP_SH":
                sl["Tourism_Emp_Direct_Share_Pct"] = round(val, 2)

        elif df_id == "DSD_TOURISM_INTER@DF_INBOUND":
            if meas == "NIGHTS_ACCOM" and acc in ("_T", "") and cp in ("_Z", "_T", "W", "") and vis in ("OVERNIGHT", "_T", ""):
                scale = 1000.0 if mult == "3" else (1e6 if mult == "6" else 1.0)
                if sl["Inbound_Nights_All_Accom"] is None:
                    sl["Inbound_Nights_All_Accom"] = round(val * scale, 0)

        elif df_id == "DSD_TOURISM_DOM@DF_DOMESTIC":
            if meas == "NIGHTS_ACCOM" and acc in ("_T", "") and vis in ("OVERNIGHT", "_T", ""):
                scale = 1000.0 if mult == "3" else (1e6 if mult == "6" else 1.0)
                if sl["Domestic_Nights_All_Accom"] is None:
                    sl["Domestic_Nights_All_Accom"] = round(val * scale, 0)

        elif df_id == "DSD_TOURISM_INTER@DF_OUTBOUND":
            if meas == "DEPARTURES" and cp in ("_Z", "_T", "W", "") and vis in ("_T", "OVERNIGHT", ""):
                scale = 1000.0 if mult == "3" else (1e6 if mult == "6" else 1.0)
                if sl["Outbound_Departures_Total"] is None or vis == "_T":
                    sl["Outbound_Departures_Total"] = round(val * scale, 0)

        elif df_id == "DSD_TOURISM_RECEIPTS@DF_RECEIPTS":
            if brk in ("_Z", "_T", ""):
                if meas == "REC_DOM":
                    sl["Domestic_Receipts_M_Local"] = round(val, 3)
                    if val_eur is not None:
                        sl["Domestic_Receipts_M_EUR"] = round(val_eur, 2)
                elif meas in ("REC_INB", "REC_INT", "REC"):
                    if sl["Inbound_Receipts_M_Local"] is None:
                        sl["Inbound_Receipts_M_Local"] = round(val, 3)

        elif df_id == "DSD_TOURISM_EXP@DF_EXPENDITURE":
            if meas in ("EXP", "EXP_INT", "CONS"):
                if brk in ("CPC_EX_TOUR", "_T") and sl["Internal_Tourism_Exp_Total_M_Local"] is None:
                    sl["Internal_Tourism_Exp_Total_M_Local"] = round(val, 2)
                elif brk == "CPC_631":
                    sl["Internal_Tourism_Exp_Accom_M_Local"] = round(val, 2)
                    if val_eur is not None:
                        sl["Internal_Tourism_Exp_Accom_M_EUR"] = round(val_eur, 2)

        elif df_id == "DSD_TOURISM_ENT_EMP@DF_ENT_EMP":
            if meas == "ENT":
                if brk in ("TOUR_ACCOM", "I55"):
                    sl["Tourism_Accom_Enterprises"] = round(val, 0)
                elif brk in ("TOUR_FOOD", "I56"):
                    sl["Tourism_Food_Enterprises"] = round(val, 0)
            elif meas == "EMP":
                if brk in ("TOUR_ACCOM", "I55"):
                    sl["Tourism_Accom_Employment"] = round(val, 0)
                elif brk in ("TOUR_FOOD", "I56"):
                    sl["Tourism_Food_Employment"] = round(val, 0)

    sum_rows = sorted(summary_map.values(), key=lambda x: (x["Ref_Area_Code"], x["Year"]))
    for s in sum_rows:
        inb = s["Inbound_Nights_All_Accom"]
        dom = s["Domestic_Nights_All_Accom"]
        if inb is not None and dom is not None:
            tot = inb + dom
            s["Total_Accom_Nights_Derived"] = round(tot, 0)
            s["Inbound_Nights_Share_Pct"] = round(inb / tot * 100.0, 2) if tot > 0 else None
    df_summary = pd.DataFrame(sum_rows)

    # 2. Enterprises & Employment by Activity detail sheet
    df_ee_src = df_tidy[df_tidy["Dataflow_ID"] == "DSD_TOURISM_ENT_EMP@DF_ENT_EMP"].copy()
    if not df_ee_src.empty:
        df_ent_emp = (
            df_ee_src.pivot_table(
                index=["Ref_Area_Code", "Ref_Area_Name", "Year", "Breakdown_Code", "Breakdown_Label"],
                columns="Measure_Code",
                values="Value",
                aggfunc="first",
            )
            .reset_index()
        )
        df_ent_emp.columns.name = None
        df_ent_emp = df_ent_emp.sort_values(["Ref_Area_Code", "Year", "Breakdown_Code"]).reset_index(drop=True)
    else:
        df_ent_emp = pd.DataFrame()

    return df_summary, df_ent_emp, df_tidy


class OECDTourismConnector(BaseConnector):
    """Official OECD Data Explorer (OECD.CFE.TOU) SDMX REST API connector (Zero-browser)."""

    platform_id = "oecd_tourism"
    platform_name = "OECD Tourism (ОИСР)"
    rating_scale_max = 10.0
    requires_browser = False

    def __init__(self):
        exe_side = Path(sys.executable).parent / "connectors" / "oecd_tourism" / "catalog.json"
        bundled = (
            Path(sys._MEIPASS) / "connectors" / "oecd_tourism" / "catalog.json"
            if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
            else Path(__file__).parent / "catalog.json"
        )
        self.catalog_path = exe_side if (getattr(sys, "frozen", False) and exe_side.exists()) else bundled
        self.catalog = json.loads(self.catalog_path.read_text(encoding="utf-8"))

        self._alias_map: Dict[str, Dict[str, Any]] = {}
        self.country_meta: Dict[str, Dict[str, Any]] = {}
        for item in self.catalog.get("countries", []):
            self.country_meta[item["iso3"]] = item
            for al in [item["iso3"], item["iso2"], item["name_en"], item["name_bg"], *item.get("aliases", [])]:
                self._alias_map[al.lower().strip()] = item
                self._alias_map[bg_to_latin(al)] = item

    def get_capabilities(self) -> Dict[str, Any]:
        return {
            "platform_id": self.platform_id,
            "platform_name": self.platform_name,
            "requires_browser": False,
            "supports_dates": True,
            "supports_reviews": False,
            "dataflows": list(self.catalog.get("dataflows", {}).keys()),
        }

    def get_selectors(self) -> Dict[str, Any]:
        return self.catalog

    def resolve_countries(self, raw_names: List[str]) -> Optional[Set[str]]:
        """Resolve ISO-3, ISO-2, BG/EN country names into a set of ISO-3 codes; None means ALL countries."""
        resolved: Set[str] = set()
        for raw in raw_names:
            q = (raw or "").strip()
            if not q:
                continue
            q_up = q.upper()
            q_low = q.lower()
            if q_up in ("ALL", "*", "ALL_OECD", "OECD", "ВСИЧКИ"):
                return None
            hit = self._alias_map.get(q_low) or self._alias_map.get(bg_to_latin(q))
            if hit:
                resolved.add(hit["iso3"])
                continue
            if re.match(r"^[A-Z]{3}$", q_up):
                resolved.add(q_up)
        return resolved if resolved else None

    def build_api_url(self, dataflow_id: str, start_year: int, end_year: int) -> str:
        meta = self.catalog["dataflows"][dataflow_id]
        return self.catalog["api_url_template"].format(
            dataflow=dataflow_id,
            version=meta["version"],
            start_year=int(start_year),
            end_year=int(end_year),
        )

    def _http_get_csv_sync(self, url: str, timeout: int = 60) -> str:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": OECD_BROWSER_UA,
                "Accept": "application/vnd.sdmx.data+csv;charset=utf-8;labels=both",
                "Accept-Encoding": "gzip",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout, context=_build_ssl_context()) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding", "").lower() == "gzip" or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            return raw.decode("utf-8-sig", errors="replace")

    async def fetch_dataflow(
        self,
        dataflow_id: str,
        start_year: int,
        end_year: int,
        log_fn: Optional[Callable[[str], None]] = None,
    ) -> Tuple[str, Optional[str], str]:
        url = self.build_api_url(dataflow_id, start_year, end_year)
        last_exc: Optional[Exception] = None
        for attempt in range(1, 3):
            try:
                csv_txt = await asyncio.to_thread(self._http_get_csv_sync, url, 65)
                return csv_txt, None, url
            except Exception as exc:
                last_exc = exc
                if attempt < 2:
                    await asyncio.sleep(2.5)
        err_msg = str(last_exc)
        if log_fn:
            log_fn(f"   [OECD] {dataflow_id}: warning ({err_msg})")
        return "", err_msg, url

    async def discover_urls(self, destination, category, filters, page, log_fn=None, stop_check=None):
        return []

    async def extract_property(self, url, destination_info, filters, selected_fields, page, extended_wait=False):
        return {}

    def extract_country_code(self, url: str) -> Optional[str]:
        return None
