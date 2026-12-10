"""Official EU Tourism Dashboard (European Commission — JRC / DG MOVE) connector for ScienceExtreme v1.6.2 (v18).

100% Authentic Official EC/JRC Data Only — Zero Browser Required, Zero API Key Required.
Direct HTTPS client for the official JRC Urban Data Platform v2 CSV API:
  https://territorial.ec.europa.eu/api/udp/v2/en/data/{dataset_code}?format=csv

Covers all 36 official EU Tourism Dashboard indicators (verified live via JRC GraphQL catalog):
  - Pillar 1 (Green Transition — 9 indicators): Bathing water, Blue Flags, Air emissions, Energy & GHG intensity,
    Protected land, Ecolabels, Train trips, High nature-value accommodations
  - Pillar 2 (Digital Transition — 5 indicators): E-commerce sales, Internet speed (Ookla), Social media,
    ICT specialists, Digital skills training
  - Pillar 3 (Socio-Economic Resilience — 10 indicators): Tourism GDP contribution, Employment share,
    Seasonality, Intensity, Expenditure, Top-3 origin dependence, Distant origins, Diversity, Women emp., Firm size
  - Pillar 4 (Basic Tourism Descriptors — 12 indicators): Nights spent, Arrivals, Bed capacity, Occupancy,
    Length of stay, Foreign share, Density, Typology, Cultural assets, Short-term rentals, UNESCO sites, Winter share

Supports Country (NUTS 0), Region (NUTS 2 — e.g. BG34), and Sub-region / Oblast (NUTS 3 — e.g. BG341)
across all 27 EU Member States + Iceland, Norway, and Switzerland.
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


EU_TD_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_STANDARD_UDP_COLS = {
    "VERSIONS", "VERSION", "LEVEL_ID", "TERRITORY_ID", "NAME_HTML", "NAME",
    "YEAR", "DATE", "UNIT", "VALUE",
}


def parse_eu_td_float(raw: Any) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return None
    s = str(raw).strip().replace(",", ".")
    if not s or s.lower() in ("null", "na", "n/a", "-", ".."):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_eu_td_csv(
    csv_text: str,
    dataset_code: str,
    indicator_name_en: str,
    pillar: str,
    selected_geos: Optional[Set[str]] = None,
    allowed_levels: Optional[Set[int]] = None,
    start_year: int = 2019,
    end_year: int = 2026,
) -> List[Dict[str, Any]]:
    """Parse one EC/JRC UDP v2 CSV response into clean tidy rows.
    Handles extra breakdown columns cleanly (e.g., TOUR_ENT_BY_SIZE, TOUR_ECOLABEL, TOUR_AVERAGE_EXPENDITURE).
    """
    if not csv_text or not csv_text.strip():
        return []
    reader = csv.DictReader(io.StringIO(csv_text))
    cols = reader.fieldnames or []
    if not cols:
        return []

    extra_cols = [c for c in cols if c.strip().upper() not in _STANDARD_UDP_COLS]

    out_rows: List[Dict[str, Any]] = []
    for r in reader:
        terr_id = str(r.get("TERRITORY_ID") or "").strip().upper()
        if not terr_id:
            continue

        lvl_raw = str(r.get("LEVEL_ID") or "").strip()
        try:
            lvl_int = int(lvl_raw)
        except ValueError:
            lvl_int = {"Country": 0, "NUTS1": 1, "NUTS2": 2, "NUTS3": 3}.get(classify_geo_level(terr_id), -1)

        if allowed_levels is not None and lvl_int not in allowed_levels:
            continue
        if selected_geos is not None and terr_id not in selected_geos:
            continue

        yr_raw = str(r.get("YEAR") or r.get("DATE") or "").strip()
        m_y = re.match(r"^(\d{4})", yr_raw)
        if not m_y:
            continue
        year = int(m_y.group(1))
        if year < start_year or year > end_year:
            continue

        raw_val_str = str(r.get("VALUE") or "").strip()
        val_num = parse_eu_td_float(raw_val_str)
        # Some categorical indicators (e.g. TOUR_TYPOLOGY) may carry string values -> preserve cleanly
        if val_num is None and not raw_val_str:
            continue

        sub_parts = []
        for ec in extra_cols:
            ev = str(r.get(ec) or "").strip()
            if ev:
                sub_parts.append(f"{ec}={ev}")
        sub_cat = " | ".join(sub_parts)

        terr_name = re.sub(r"<[^>]+>", "", str(r.get("NAME_HTML") or r.get("NAME") or terr_id)).strip()
        unit = str(r.get("UNIT") or "").strip()

        out_rows.append({
            "Pillar": pillar,
            "Dataset_Code": dataset_code,
            "Indicator_Name_EN": indicator_name_en,
            "NUTS_Level": lvl_int,
            "Territory_ID": terr_id,
            "Territory_Name": terr_name,
            "Year": year,
            "Sub_Category": sub_cat,
            "Unit": unit,
            "Value": val_num,
            "Value_Text": None if val_num is not None else raw_val_str,
        })

    return out_rows


def build_eu_td_dataframes(
    tidy_rows: List[Dict[str, Any]],
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Build 2 SPSS-ready DataFrames for EU Tourism Dashboard:
      1. df_wide (EU_Dashboard_Wide_Panel — 1 row = 1 Territory x 1 Year; columns = dataset codes)
      2. df_tidy (EU_Dashboard_Tidy_Long — complete 1-to-1 long observations with units & sub-categories)
    """
    tidy_cols = [
        "Pillar", "Dataset_Code", "Indicator_Name_EN", "NUTS_Level",
        "Territory_ID", "Territory_Name", "Year", "Sub_Category", "Unit", "Value", "Value_Text",
    ]
    if not tidy_rows:
        return pd.DataFrame(), pd.DataFrame(columns=tidy_cols)

    df_tidy = pd.DataFrame(tidy_rows, columns=tidy_cols).sort_values(
        ["NUTS_Level", "Territory_ID", "Year", "Pillar", "Dataset_Code", "Sub_Category"]
    ).reset_index(drop=True)

    # Build deterministic wide column key (append clean Sub_Category suffix ONLY when a dataset has multiple sub-categories)
    ds_sub_counts = df_tidy.groupby("Dataset_Code")["Sub_Category"].nunique().to_dict()

    def _wide_col(row) -> str:
        ds = row["Dataset_Code"]
        sub = str(row["Sub_Category"] or "").strip()
        if ds_sub_counts.get(ds, 1) > 1 and sub:
            slug = re.sub(r"[^A-Za-z0-9]+", "_", sub).strip("_")[:28]
            return f"{ds}__{slug}"
        return ds

    df_num = df_tidy.dropna(subset=["Value"]).copy()
    if df_num.empty:
        return pd.DataFrame(), df_tidy

    df_num["Wide_Col"] = df_num.apply(_wide_col, axis=1)
    df_wide = (
        df_num.pivot_table(
            index=["NUTS_Level", "Territory_ID", "Territory_Name", "Year"],
            columns="Wide_Col",
            values="Value",
            aggfunc="first",
        )
        .reset_index()
    )
    df_wide.columns.name = None
    df_wide = df_wide.sort_values(["NUTS_Level", "Territory_ID", "Year"]).reset_index(drop=True)
    return df_wide, df_tidy


class EUTourismDashboardConnector(BaseConnector):
    """Official European Commission / JRC EU Tourism Dashboard REST CSV connector (Zero-browser)."""

    platform_id = "eu_tourism_dashboard"
    platform_name = "EU Tourism Dashboard (ЕС Дашборд)"
    rating_scale_max = 100.0
    requires_browser = False

    def __init__(self):
        exe_side = Path(sys.executable).parent / "connectors" / "eu_tourism_dashboard" / "catalog.json"
        bundled = (
            Path(sys._MEIPASS) / "connectors" / "eu_tourism_dashboard" / "catalog.json"
            if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
            else Path(__file__).parent / "catalog.json"
        )
        self.catalog_path = exe_side if (getattr(sys, "frozen", False) and exe_side.exists()) else bundled
        self.catalog = json.loads(self.catalog_path.read_text(encoding="utf-8"))

        self._alias_map: Dict[str, Dict[str, Any]] = {}
        self.geo_meta: Dict[str, Dict[str, Any]] = {}
        for grp, lvl in (("countries", "Country"), ("bg_nuts2", "NUTS2"), ("bg_nuts3", "NUTS3")):
            for item in self.catalog.get(grp, []):
                rec = {**item, "level": lvl}
                self.geo_meta[item["code"]] = rec
                aliases = [item["code"], item["name_en"], item["name_bg"], *item.get("aliases", [])]
                if lvl == "NUTS3":
                    aliases.extend([f"област {item['name_bg']}", f"{item['name_en']} province"])
                for al in aliases:
                    self._alias_map[al.lower().strip()] = rec
                    self._alias_map[bg_to_latin(al)] = rec

    def get_capabilities(self) -> Dict[str, Any]:
        return {
            "platform_id": self.platform_id,
            "platform_name": self.platform_name,
            "requires_browser": False,
            "supports_dates": True,
            "supports_reviews": False,
            "indicators_count": len(self.catalog.get("indicators", {})),
        }

    def get_selectors(self) -> Dict[str, Any]:
        return self.catalog

    def resolve_geo_scope(self, raw_names: List[str]) -> Tuple[Optional[Set[str]], Set[int]]:
        """Resolve user lines into (selected_territory_ids_or_None_for_ALL, allowed_nuts_levels).
        Automatically derives parent NUTS 2 & Country codes when Bulgarian NUTS 3 oblasts are requested
        so every pillar (NUTS 0, NUTS 2, NUTS 3) returns rich comparative data!
        """
        selected: Set[str] = set()
        levels: Set[int] = set()
        all_eu = False

        for raw in raw_names:
            q = (raw or "").strip()
            if not q:
                continue
            q_up = q.upper()
            q_low = q.lower()

            if q_up in ("ALL", "*", "ALL_EU", "EU27", "EU27_2020", "ЕС-27"):
                all_eu = True
                levels.add(0)
                continue
            if q_up in ("ALL_BG", "ALL_BG_NUTS3", "BG_NUTS3", "28 ОБЛАСТИ"):
                selected.add("BG")
                levels.update({0, 2, 3})
                for n2 in self.catalog.get("bg_nuts2", []):
                    selected.add(n2["code"])
                for n3 in self.catalog.get("bg_nuts3", []):
                    selected.add(n3["code"])
                continue
            if q_up in ("ALL_BG_NUTS2", "BG_NUTS2", "6 РАЙОНА"):
                selected.add("BG")
                levels.update({0, 2})
                for n2 in self.catalog.get("bg_nuts2", []):
                    selected.add(n2["code"])
                continue

            hit = self._alias_map.get(q_low) or self._alias_map.get(bg_to_latin(q))
            if hit:
                c = hit["code"]
                selected.add(c)
                if hit["level"] == "Country":
                    levels.add(0)
                elif hit["level"] == "NUTS2":
                    levels.update({0, 2})
                    selected.add(c[:2])
                elif hit["level"] == "NUTS3":
                    levels.update({0, 2, 3})
                    selected.add(c[:4])
                    selected.add(c[:2])
                continue

            if re.match(r"^[A-Z]{2}[A-Z0-9]{0,3}$", q_up):
                selected.add(q_up)
                if len(q_up) == 2:
                    levels.add(0)
                elif len(q_up) == 4:
                    levels.update({0, 2})
                    selected.add(q_up[:2])
                elif len(q_up) == 5:
                    levels.update({0, 2, 3})
                    selected.add(q_up[:4])
                    selected.add(q_up[:2])

        if all_eu:
            return None, (levels if levels else {0})
        if not selected:
            return None, {0, 2, 3}
        return selected, (levels if levels else {0, 2, 3})

    def build_api_url(self, dataset_code: str) -> str:
        return self.catalog["data_url_template"].format(code=dataset_code.strip())

    def _http_get_csv_sync(self, url: str, timeout: int = 45) -> str:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": EU_TD_UA,
                "Accept": "text/csv,text/plain,*/*",
                "Accept-Encoding": "gzip",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout, context=_build_ssl_context()) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding", "").lower() == "gzip" or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            return raw.decode("utf-8-sig", errors="replace")

    async def fetch_indicator(
        self,
        dataset_code: str,
        log_fn: Optional[Callable[[str], None]] = None,
    ) -> Tuple[str, Optional[str], str]:
        url = self.build_api_url(dataset_code)
        last_exc: Optional[Exception] = None
        for attempt in range(1, 3):
            try:
                csv_txt = await asyncio.to_thread(self._http_get_csv_sync, url, 45)
                return csv_txt, None, url
            except Exception as exc:
                last_exc = exc
                if attempt < 2:
                    await asyncio.sleep(1.0)
        err_msg = str(last_exc)
        if log_fn:
            log_fn(f"   [EU Dashboard] {dataset_code}: warning ({err_msg})")
        return "", err_msg, url

    async def discover_urls(self, destination, category, filters, page, log_fn=None, stop_check=None):
        return []

    async def extract_property(self, url, destination_info, filters, selected_fields, page, extended_wait=False):
        return {}

    def extract_country_code(self, url: str) -> Optional[str]:
        return None
