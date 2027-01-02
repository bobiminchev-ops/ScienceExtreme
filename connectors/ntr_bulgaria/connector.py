"""Official National Tourism Register of Bulgaria (НТР) connector for ScienceExtreme v1.6.2.

Zero-browser HTTPS JSON REST API + Server-Side Detail Card client for:
  https://ntr.tourism.government.bg/CategoryzationAll.nsf/api/data/collections/name/vRegistarMNValid1
  https://ntr.tourism.government.bg/CategoryzationAll.nsf/detail.xsp?id={UNID}&idb={FormDB}

Features:
  - Direct IBM Domino Data Services JSON API pagination (0-based page, ps=100, exact Content-Range count)
  - Official filters: Municipality (TOMunicipality), Settlement (TOCity), Property Type (TOSubType1),
    Star Category (CategoryGiven), Beds Range (TOBedsGiven), and Name/Keyword search
  - Optional full Detail Card enrichment (Owner Name/EIK/Address, Operator Name/EIK/Address,
    Owner_Equals_Operator principal-agent indicator, UIK, Case Number, Subtype, Capacity,
    Operating Season, Territorial Location, Province, Certificate Received Date, Change/Termination Orders)
  - GDPR Art. 5(1)(c) privacy-by-design: Contact Phone & Email omitted by default unless explicitly enabled
  - Clean SPSS/R/Python ready DataFrames: NTR_Accommodations, Summary_By_Municipality, Summary_By_Type_Star.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import random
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
from core.geo_scope import bg_to_latin, find_bg_municipality, find_bg_province, load_bg_geo_directory


def _build_ssl_context() -> ssl.SSLContext:
    """Create verified SSL context with certifi support for PyInstaller .exe builds."""
    try:
        import certifi
        cafile = certifi.where()
        if cafile and Path(cafile).exists():
            return ssl.create_default_context(cafile=cafile)
    except Exception:
        pass
    return ssl.create_default_context()


def _parse_int_safe(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(round(val))
    m = re.search(r"\d+", str(val).replace("\u00a0", "").replace(" ", ""))
    return int(m.group(0)) if m else None


def _format_ntr_date(val: Any) -> Optional[str]:
    """Normalize Domino ISO date strings (e.g. '2030-02-27T00:00:00Z') or BG dates to DD.MM.YYYY."""
    if val is None:
        return None
    s = str(val).strip()
    if not s or s in ("/", "//", "-"):
        return None
    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m_iso:
        return f"{int(m_iso.group(3)):02d}.{int(m_iso.group(2)):02d}.{m_iso.group(1)}"
    m_bg = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})", s)
    if m_bg:
        return f"{int(m_bg.group(1)):02d}.{int(m_bg.group(2)):02d}.{m_bg.group(3)}"
    return s


def _clean_text(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = re.sub(r"\s+", " ", str(val).replace("\u00a0", " ")).strip()
    if not s or s in ("/", "//", "-"):
        return None
    return s



LEGAL_ENTITY_RE = re.compile(
    r'(?:^|[\s"\'„“”«»().,/\-])('
    r"ЕООД|ООД|АД|ЕАД|СД|КД|КДА|ДЗЗД|ЕТ|ОП|ТД|ЕК|НЧ|БТД|"
    r"Е\.О\.О\.Д\.|О\.О\.Д\.|А\.Д\.|Е\.А\.Д\.|Е\.Т\.|"
    r"ОБЩИНА|УНИВЕРСИТЕТ|МИНИСТЕРСТВО|СДРУЖЕНИЕ|ФОНДАЦИЯ|КЛУБ|КООПЕРАЦИЯ|"
    r"ДРУЖЕСТВО|ЦЕНТЪР|БАНКА|ИНСТИТУТ|УЧИЛИЩЕ|СЪЮЗ|АГЕНЦИЯ|ПРЕДПРИЯТИЕ|"
    r"АСОЦИАЦИЯ|КОМИТЕТ|ДИРЕКЦИЯ|АКАДЕМИЯ|ЧИТАЛИЩЕ|БОЛНИЦА|ПРОФИЛАКТОРИУМ|"
    r"LTD|LLC|GMBH|INC|CORP|SRL|S\.R\.L\.|S\.A\.|B\.V\.|EOOD|OOD|EAD|AD"
    r')(?:$|[\s"\'„“”«»().,/\-])',
    re.IGNORECASE | re.UNICODE,
)


def classify_entity_type(name: Optional[str], eik: Optional[str]) -> Optional[str]:
    """Classify an NTR Owner / Operator as 'Legal_Entity' or 'Natural_Person'."""
    if eik and str(eik).strip():
        return "Legal_Entity"
    if not name or not str(name).strip():
        return None
    s = str(name).strip()
    if LEGAL_ENTITY_RE.search(s):
        return "Legal_Entity"
    if any(ch in s for ch in ('"', '„', '“', '«')):
        return "Legal_Entity"
    return "Natural_Person"


def _strip_zero_artifact(val: Optional[str]) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    return None if (not s or s == "0") else s


def apply_ntr_person_anonymization(rec: Dict[str, Any]) -> Dict[str, Any]:
    """GDPR masking of natural-person Owner/Operator names & addresses while preserving legal entities & indicators."""
    out = dict(rec)
    if out.get("Owner_Entity_Type") == "Natural_Person":
        if out.get("Owner_Name"):
            out["Owner_Name"] = "[REDACTED_PERSON]"
        if out.get("Owner_Address"):
            out["Owner_Address"] = "[REDACTED_ADDRESS]"
    if out.get("Operator_Entity_Type") == "Natural_Person":
        if out.get("Operator_Name"):
            out["Operator_Name"] = "[REDACTED_PERSON]"
        if out.get("Operator_Address"):
            out["Operator_Address"] = "[REDACTED_ADDRESS]"
    return out


def _normalize_entity_name(name: Optional[str]) -> str:
    if not name:
        return ""
    s = re.sub(r'["\'„“”«»().,\-]+', " ", str(name).lower())
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _parse_party_lines(lines: List[str]) -> Dict[str, Optional[str]]:
    """Parse Owner / Operator panel lines into Name, EIK, and Address."""
    clean_lines = [re.sub(r"\s+", " ", ln.replace("\u00a0", " ")).strip() for ln in lines if ln and ln.strip()]
    if not clean_lines:
        return {"name": None, "eik": None, "address": None}

    name = None
    eik = None
    addr_parts: List[str] = []

    for ln in clean_lines:
        m_eik = re.search(r"(?:ЕИК|БУЛСТАТ|EIK)\s*[:№#\s]*(\d{9,13})", ln, re.IGNORECASE)
        if m_eik and eik is None:
            eik = m_eik.group(1)
            rem = re.sub(r"(?:ЕИК|БУЛСТАТ|EIK)\s*[:№#\s]*\d{9,13}", "", ln, flags=re.IGNORECASE).strip(" ,;-")
            if rem and name is None:
                name = rem
            continue
        if name is None:
            name = ln
        else:
            addr_parts.append(ln)

    address = ", ".join(addr_parts) if addr_parts else None
    return {"name": name, "eik": eik, "address": address}


def parse_ntr_detail_html(html_content: str, include_contacts: bool = False) -> Dict[str, Any]:
    """Pure offline-testable parser for NTR detail.xsp HTML cards (Owner, Operator, Tab 1, Tab 3)."""
    if not html_content:
        return {}

    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html_content, "html.parser")
        use_bs4 = True
    except ImportError:
        from lxml import html as lxml_html
        doc = lxml_html.fromstring(html_content)
        use_bs4 = False

    def get_by_id_text(el_id: str) -> Optional[str]:
        if use_bs4:
            node = soup.find(id=el_id)
            return _clean_text(node.get_text(" ", strip=True)) if node else None
        nodes = doc.xpath(f"//*[@id='{el_id}']")
        return _clean_text(nodes[0].text_content()) if nodes else None

    def get_by_id_lines(el_id: str) -> List[str]:
        if use_bs4:
            node = soup.find(id=el_id)
            if not node:
                return []
            return [s.strip() for s in node.stripped_strings if s.strip()]
        nodes = doc.xpath(f"//*[@id='{el_id}']")
        if not nodes:
            return []
        return [s.strip() for s in nodes[0].itertext() if s.strip()]

    # Build label -> value lookup from all .rowtbl1 / .rowtbl2 pairs for resilience
    row_kv: Dict[str, str] = {}
    if use_bs4:
        for row in soup.select("div.rowtbl1, div.rowtbl2"):
            lc = row.select_one("div.leftcol")
            rc = row.select_one("div.rightcol")
            if lc and rc:
                k = _clean_text(lc.get_text(" ", strip=True))
                v = _clean_text(rc.get_text(" ", strip=True))
                if k and v and k not in row_kv:
                    row_kv[k] = v
    else:
        for row in doc.xpath("//div[contains(@class,'rowtbl1') or contains(@class,'rowtbl2')]"):
            lcs = row.xpath("./div[contains(@class,'leftcol')]")
            rcs = row.xpath("./div[contains(@class,'rightcol')]")
            if lcs and rcs:
                k = _clean_text(lcs[0].text_content())
                v = _clean_text(rcs[0].text_content())
                if k and v and k not in row_kv:
                    row_kv[k] = v

    # Owner & Operator panels
    owner_lines = get_by_id_lines("view:_id1:computedField30")
    operator_lines = get_by_id_lines("view:_id1:computedField31")

    if not owner_lines or not operator_lines:
        if use_bs4:
            for pnl in soup.select("div.panel"):
                title_el = pnl.select_one(".panel-title")
                body_el = pnl.select_one(".panel-body")
                if not title_el or not body_el:
                    continue
                t_low = title_el.get_text(" ", strip=True).lower()
                lines = [s.strip() for s in body_el.stripped_strings if s.strip()]
                if "собственик" in t_low and not owner_lines:
                    owner_lines = lines
                elif "стопанисващ" in t_low and not operator_lines:
                    operator_lines = lines
        else:
            for pnl in doc.xpath("//div[contains(@class,'panel')]"):
                t_els = pnl.xpath(".//*[contains(@class,'panel-title')]")
                b_els = pnl.xpath(".//*[contains(@class,'panel-body')]")
                if not t_els or not b_els:
                    continue
                t_low = t_els[0].text_content().strip().lower()
                lines = [s.strip() for s in b_els[0].itertext() if s.strip()]
                if "собственик" in t_low and not owner_lines:
                    owner_lines = lines
                elif "стопанисващ" in t_low and not operator_lines:
                    operator_lines = lines

    owner = _parse_party_lines(owner_lines)
    operator = _parse_party_lines(operator_lines)

    # Principal-Agent indicator: Owner_Equals_Operator (1 = same entity, 0 = leased/managed by separate entity)
    owner_eq_op: Optional[int] = None
    if owner["eik"] and operator["eik"]:
        o_base = owner["eik"][:9] if len(owner["eik"]) >= 9 else owner["eik"]
        op_base = operator["eik"][:9] if len(operator["eik"]) >= 9 else operator["eik"]
        owner_eq_op = 1 if o_base == op_base else 0
    elif owner["name"] and operator["name"]:
        owner_eq_op = 1 if _normalize_entity_name(owner["name"]) == _normalize_entity_name(operator["name"]) else 0

    owner_type = classify_entity_type(owner["name"], owner["eik"])
    operator_type = classify_entity_type(operator["name"], operator["eik"])

    # UIK
    uik_raw = get_by_id_text("view:_id1:computedField36")
    if not uik_raw:
        m_uik = re.search(r"УИК\s*:\s*([А-Яа-яA-Za-z0-9\-]+)", html_content)
        uik_raw = m_uik.group(1) if m_uik else None
    uik = re.sub(r"^УИК\s*:\s*", "", uik_raw, flags=re.IGNORECASE).strip() if uik_raw else None

    # Map URL
    map_url = None
    if use_bs4:
        a_map = soup.find("a", id="view:_id1:link2") or soup.find("a", href=re.compile(r"maps\.xsp", re.I))
        if a_map and a_map.get("href"):
            map_url = a_map["href"].strip()
    else:
        a_maps = doc.xpath("//a[@id='view:_id1:link2' or contains(@href,'maps.xsp')]")
        if a_maps and a_maps[0].get("href"):
            map_url = a_maps[0].get("href").strip()
    if map_url and map_url.startswith("maps.xsp"):
        map_url = "https://ntr.tourism.government.bg/CategoryzationAll.nsf/" + map_url

    # Change & Termination orders
    ch_num = get_by_id_text("view:_id1:computedField23")
    ch_dt = _format_ntr_date(get_by_id_text("view:_id1:computedField27"))
    change_order = "/".join(x for x in (ch_num, ch_dt) if x) or None

    term_num = get_by_id_text("view:_id1:StopCategoryNumber")
    term_dt = _format_ntr_date(get_by_id_text("view:_id1:StopCategoryDate"))
    termination_order = "/".join(x for x in (term_num, term_dt) if x) or None

    temp_cert = get_by_id_text("view:_id1:computedField38")
    cert_recv = _format_ntr_date(get_by_id_text("view:_id1:computedField28"))

    out: Dict[str, Any] = {
        "UIK": uik or None,
        "Case_Number": get_by_id_text("view:_id1:computedField17") or row_kv.get("Партидно дело"),
        "Object_Class": get_by_id_text("view:_id1:computedField8") or row_kv.get("Вид"),
        "Property_Subtype": _strip_zero_artifact(get_by_id_text("view:_id1:computedField11") or row_kv.get("Подтип")),
        "Capacity_Total": _parse_int_safe(get_by_id_text("view:_id1:computedField13") or row_kv.get("Капацитет")),
        "Detail_Rooms": _parse_int_safe(row_kv.get("Брой стаи")),
        "Detail_Beds": _parse_int_safe(row_kv.get("Брой легла")),
        "Operating_Season": _strip_zero_artifact(get_by_id_text("view:_id1:computedField15") or row_kv.get("Времетраене на работата")),
        "Territorial_Location": _strip_zero_artifact(get_by_id_text("view:_id1:computedField4") or row_kv.get("Териториално разположение")),
        "Province": get_by_id_text("view:_id1:computedField20") or row_kv.get("Област"),
        "Temp_Certificate_Number": temp_cert,
        "Certificate_Received_Date": cert_recv,
        "Change_Order": change_order,
        "Termination_Order": termination_order,
        "Owner_Name": owner["name"],
        "Owner_EIK": owner["eik"],
        "Owner_Entity_Type": owner_type,
        "Owner_Address": owner["address"],
        "Operator_Name": operator["name"],
        "Operator_EIK": operator["eik"],
        "Operator_Entity_Type": operator_type,
        "Operator_Address": operator["address"],
        "Owner_Equals_Operator": owner_eq_op,
        "Map_URL": map_url,
    }

    if include_contacts:
        out["Contact_Phone"] = get_by_id_text("view:_id1:computedField25") or row_kv.get("Телефон")
        out["Contact_Email"] = get_by_id_text("view:_id1:computedField26") or row_kv.get("E-mail")

    return out


def parse_ntr_api_row(
    item: Dict[str, Any],
    municipality_to_province: Optional[Dict[str, str]] = None,
    detail_url_tpl: str = "https://ntr.tourism.government.bg/CategoryzationAll.nsf/detail.xsp?id={unid}&idb={idb}",
) -> Dict[str, Any]:
    """Normalize one raw JSON item from vRegistarMNValid1 into a clean scientific record."""
    unid = str(item.get("UNID") or item.get("@unid") or "").strip()
    form_db = str(item.get("FormDB") or "").strip()
    form_name = str(item.get("Form") or "").strip()
    status1 = str(item.get("Status1") or "").strip()

    cc_ord_num = _clean_text(item.get("CCOrderNumber"))
    cc_ord_dt = _format_ntr_date(item.get("CCOrderDate"))
    tc_ord_num = _clean_text(item.get("TCOrderNumber"))
    tc_ord_dt = _format_ntr_date(item.get("TCOrderDate"))

    is_temp = (
        (not cc_ord_num and not cc_ord_dt and not _clean_text(item.get("CCNumber"))
         and not _clean_text(item.get("StopCategoryDate")) and not _clean_text(item.get("StopCategoryNumber")))
        or status1 == "С временно удостоверение"
    )

    if is_temp and (tc_ord_num or tc_ord_dt):
        regime = "Временно удостоверение"
        ord_num = tc_ord_num
        ord_dt = tc_ord_dt
    elif form_name == "fRegistration":
        regime = "Регистрация"
        ord_num = cc_ord_num
        ord_dt = cc_ord_dt
    else:
        regime = "Категоризация"
        ord_num = cc_ord_num
        ord_dt = cc_ord_dt

    stop_from = _format_ntr_date(item.get("StopDate"))
    stop_to = _format_ntr_date(item.get("StopTo"))
    susp_parts = []
    if stop_from:
        susp_parts.append(f"от {stop_from}")
    if stop_to:
        susp_parts.append(f"до {stop_to}")
    suspension = " ".join(susp_parts) if susp_parts else None

    mun = _clean_text(item.get("TOMunicipality"))
    prov_map = municipality_to_province or {}
    inferred_prov = prov_map.get(mun) if mun else None

    detail_url = detail_url_tpl.format(unid=unid, idb=form_db) if (unid and form_db) else None
    cat_from = "Министър" if form_db == "1" else ("Кмет" if form_db else None)

    prop_type = _clean_text(item.get("TOSubType1"))
    rooms_val = _parse_int_safe(item.get("TORoomsGiven"))
    if rooms_val == 0 and prop_type and "апартаменти за гости" in prop_type.lower():
        rooms_val = None

    return {
        "Certificate_Number": _clean_text(item.get("CNumber")),
        "UIK": None,
        "Property_Type": prop_type,
        "Property_Subtype": None,
        "Property_Name": _clean_text(item.get("TOName")),
        "Star_Category": _parse_int_safe(item.get("CategoryGiven")),
        "Rooms_Count": rooms_val,
        "Beds_Count": _parse_int_safe(item.get("TOBedsGiven")),
        "Capacity_Total": None,
        "Province": inferred_prov,
        "Municipality": mun,
        "Settlement_Prefix": _clean_text(item.get("Prefix")),
        "Settlement": _clean_text(item.get("TOCity")),
        "Address": _clean_text(item.get("TOAddress")),
        "Operating_Season": None,
        "Territorial_Location": None,
        "Regime_Type": regime,
        "Categorized_By": cat_from,
        "Order_Number": ord_num,
        "Order_Date": ord_dt,
        "Validity_Date": _format_ntr_date(item.get("CValidityDate")),
        "Certificate_Received_Date": None,
        "Suspension_Info": suspension,
        "Temp_Certificate_Number": None,
        "Change_Order": None,
        "Termination_Order": None,
        "Owner_Name": None,
        "Owner_EIK": None,
        "Owner_Entity_Type": None,
        "Owner_Address": None,
        "Operator_Name": None,
        "Operator_EIK": None,
        "Operator_Entity_Type": None,
        "Operator_Address": None,
        "Owner_Equals_Operator": None,
        "Detail_URL": detail_url,
        "Map_URL": None,
        "UNID": unid or None,
        "FormDB": form_db or None,
        "Scrape_Timestamp_UTC": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


NTR_BASE_COLUMNS = [
    "Record_ID",
    "Certificate_Number",
    "UIK",
    "Property_Type",
    "Property_Subtype",
    "Property_Name",
    "Star_Category",
    "Rooms_Count",
    "Beds_Count",
    "Capacity_Total",
    "Province",
    "Municipality",
    "Settlement_Prefix",
    "Settlement",
    "Address",
    "Operating_Season",
    "Territorial_Location",
    "Regime_Type",
    "Categorized_By",
    "Order_Number",
    "Order_Date",
    "Validity_Date",
    "Certificate_Received_Date",
    "Suspension_Info",
    "Temp_Certificate_Number",
    "Change_Order",
    "Termination_Order",
    "Owner_Name",
    "Owner_EIK",
    "Owner_Entity_Type",
    "Owner_Address",
    "Operator_Name",
    "Operator_EIK",
    "Operator_Entity_Type",
    "Operator_Address",
    "Owner_Equals_Operator",
    "Detail_URL",
    "Map_URL",
    "UNID",
    "FormDB",
    "Scrape_Timestamp_UTC",
]


def build_ntr_dataframes(
    records: List[Dict[str, Any]],
    include_contacts: bool = False,
    anonymize_persons: bool = False,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Build 3 SPSS-ready DataFrames: NTR_Accommodations, Summary_By_Municipality, Summary_By_Type_Star."""
    cols = list(NTR_BASE_COLUMNS)
    if include_contacts:
        idx_url = cols.index("Detail_URL")
        cols[idx_url:idx_url] = ["Contact_Phone", "Contact_Email"]

    if not records:
        return pd.DataFrame(columns=cols), pd.DataFrame(), pd.DataFrame()

    pad = max(4, len(str(len(records))))
    rows = []
    for i, r in enumerate(records, start=1):
        rc = dict(r)
        if rc.get("Rooms_Count") == 0 and rc.get("Property_Type") and "апартаменти за гости" in str(rc["Property_Type"]).lower():
            rc["Rooms_Count"] = None
        if rc.get("Owner_Entity_Type") is None and (rc.get("Owner_Name") or rc.get("Owner_EIK")):
            rc["Owner_Entity_Type"] = classify_entity_type(rc.get("Owner_Name"), rc.get("Owner_EIK"))
        if rc.get("Operator_Entity_Type") is None and (rc.get("Operator_Name") or rc.get("Operator_EIK")):
            rc["Operator_Entity_Type"] = classify_entity_type(rc.get("Operator_Name"), rc.get("Operator_EIK"))
        if anonymize_persons:
            rc = apply_ntr_person_anonymization(rc)
        rc["Record_ID"] = f"NTR_{i:0{pad}d}"
        rows.append({c: rc.get(c) for c in cols})

    df_main = pd.DataFrame(rows, columns=cols)

    # Ensure strictly numeric types (blank/NaN for missing — never strings!)
    for num_c in ("Star_Category", "Rooms_Count", "Beds_Count", "Capacity_Total", "Owner_Equals_Operator"):
        if num_c in df_main.columns:
            df_main[num_c] = pd.to_numeric(df_main[num_c], errors="coerce")

    # Summary by Municipality
    mun_rows: List[Dict[str, Any]] = []
    grp_cols = ["Province", "Municipality"]
    df_tmp = df_main.copy()
    df_tmp["Province"] = df_tmp["Province"].fillna("Неуточнена")
    df_tmp["Municipality"] = df_tmp["Municipality"].fillna("Неуточнена")

    for (prov, mun), grp in df_tmp.groupby(grp_cols, sort=True):
        n_props = int(len(grp))
        pt_low = grp["Property_Type"].fillna("").str.lower()
        n_hotels = int((pt_low == "хотел").sum())
        n_fam = int((pt_low == "семеен хотел").sum())
        n_gh_apt = int(pt_low.isin(["къща за гости", "апартаменти за гости", "стаи за гости"]).sum())

        tot_rooms = int(grp["Rooms_Count"].dropna().sum()) if grp["Rooms_Count"].notna().any() else 0
        tot_beds = int(grp["Beds_Count"].dropna().sum()) if grp["Beds_Count"].notna().any() else 0
        avg_rooms = round(float(grp["Rooms_Count"].dropna().mean()), 2) if grp["Rooms_Count"].notna().any() else None
        avg_beds = round(float(grp["Beds_Count"].dropna().mean()), 2) if grp["Beds_Count"].notna().any() else None

        cat_grp = grp[grp["Regime_Type"] == "Категоризация"]
        reg_grp = grp[grp["Regime_Type"] == "Регистрация"]
        avg_rooms_cat = round(float(cat_grp["Rooms_Count"].dropna().mean()), 2) if cat_grp["Rooms_Count"].notna().any() else None
        avg_beds_cat = round(float(cat_grp["Beds_Count"].dropna().mean()), 2) if cat_grp["Beds_Count"].notna().any() else None
        avg_beds_reg = round(float(reg_grp["Beds_Count"].dropna().mean()), 2) if reg_grp["Beds_Count"].notna().any() else None

        stars = grp["Star_Category"]
        eq_valid = grp["Owner_Equals_Operator"].dropna()
        eq_pct = round(float(eq_valid.mean()) * 100.0, 2) if len(eq_valid) > 0 else None

        et_valid = grp[grp["Owner_Entity_Type"].notna() & grp["Operator_Entity_Type"].notna()]
        p2f_pct = (
            round(
                float(((et_valid["Owner_Entity_Type"] == "Natural_Person") & (et_valid["Operator_Entity_Type"] == "Legal_Entity")).mean()) * 100.0,
                2,
            )
            if len(et_valid) > 0 else None
        )

        mun_rows.append({
            "Province": prov,
            "Municipality": mun,
            "Properties_Count": n_props,
            "Categorized_Count": int(len(cat_grp)),
            "Registered_Count": int(len(reg_grp)),
            "Hotels_Count": n_hotels,
            "Family_Hotels_Count": n_fam,
            "Guest_Houses_Apts_Rooms_Count": n_gh_apt,
            "Total_Rooms": tot_rooms,
            "Total_Beds": tot_beds,
            "Avg_Rooms_Per_Property": avg_rooms,
            "Avg_Rooms_Categorized": avg_rooms_cat,
            "Avg_Beds_Per_Property": avg_beds,
            "Avg_Beds_Categorized": avg_beds_cat,
            "Avg_Beds_Registered": avg_beds_reg,
            "Stars_1_Count": int((stars == 1).sum()),
            "Stars_2_Count": int((stars == 2).sum()),
            "Stars_3_Count": int((stars == 3).sum()),
            "Stars_4_Count": int((stars == 4).sum()),
            "Stars_5_Count": int((stars == 5).sum()),
            "Minister_Count": int((grp["Categorized_By"] == "Министър").sum()),
            "Mayor_Count": int((grp["Categorized_By"] == "Кмет").sum()),
            "Owner_Operator_Match_Pct": eq_pct,
            "Person_Owner_Firm_Operator_Pct": p2f_pct,
        })

    df_mun = pd.DataFrame(mun_rows).sort_values(["Total_Beds", "Properties_Count"], ascending=[False, False]).reset_index(drop=True) if mun_rows else pd.DataFrame()

    # Summary by Property_Type x Star_Category
    total_beds_all = float(df_main["Beds_Count"].dropna().sum()) if df_main["Beds_Count"].notna().any() else 0.0
    ts_tmp = df_main.copy()
    ts_tmp["Property_Type"] = ts_tmp["Property_Type"].fillna("Неуточнен")
    ts_tmp["Star_Band"] = ts_tmp["Star_Category"].apply(lambda x: f"{int(x)}*" if pd.notna(x) else "Без категория / Рег.")

    ts_rows: List[Dict[str, Any]] = []
    for (pt, sb), grp in ts_tmp.groupby(["Property_Type", "Star_Band"], sort=True):
        t_rooms = int(grp["Rooms_Count"].dropna().sum()) if grp["Rooms_Count"].notna().any() else 0
        t_beds = int(grp["Beds_Count"].dropna().sum()) if grp["Beds_Count"].notna().any() else 0
        ts_rows.append({
            "Property_Type": pt,
            "Star_Category_Band": sb,
            "Properties_Count": int(len(grp)),
            "Total_Rooms": t_rooms,
            "Total_Beds": t_beds,
            "Share_Of_Beds_Pct": round((t_beds / total_beds_all) * 100.0, 2) if total_beds_all > 0 else None,
        })
    df_ts = pd.DataFrame(ts_rows).sort_values(["Total_Beds", "Properties_Count"], ascending=[False, False]).reset_index(drop=True) if ts_rows else pd.DataFrame()

    return df_main, df_mun, df_ts


def parse_ntr_keywords(raw_keyword: Optional[str]) -> List[str]:
    """Split a semicolon- or newline-delimited NTR hotel name query into deduplicated terms."""
    if not raw_keyword:
        return []
    out: List[str] = []
    seen = set()
    for chunk in re.split(r"[;\r\n]+", str(raw_keyword)):
        term = re.sub(r"\s+", " ", chunk).strip()
        if not term:
            continue
        key = term.lower()
        if key not in seen:
            seen.add(key)
            out.append(term)
    return out


NTR_KEYWORD_MATCH_MODES = ("name_word", "name_exact", "name_contains", "full_record")

_NTR_QUOTES_RE = re.compile(r"""[„“"'«»`]""")
_NTR_TYPE_PREFIX_RE = re.compile(
    r"^(?:"
    r"апартаментен\s+туристически\s+комплекс|"
    r"апартаменти\s+за\s+гости|"
    r"апартамент\s+за\s+гости|"
    r"къща\s+за\s+гости|"
    r"стаи\s+за\s+гости|"
    r"стая\s+за\s+гости|"
    r"семеен\s+хотел|"
    r"почивна\s+станция|"
    r"туристическа\s+спалня|"
    r"хотел|хостел|мотел|бунгала|бунгало|къмпинг|хижа"
    r")\s+",
    re.IGNORECASE,
)


def _normalize_ntr_property_name(name: Optional[str]) -> str:
    if not name:
        return ""
    cleaned = _NTR_QUOTES_RE.sub(" ", str(name))
    return re.sub(r"\s+", " ", cleaned).strip().lower()


def _strip_ntr_type_prefix(norm_name: str) -> str:
    stripped = _NTR_TYPE_PREFIX_RE.sub("", norm_name).strip()
    return stripped or norm_name


def matches_ntr_keyword(
    property_name: Optional[str],
    keyword: Optional[str],
    mode: str = "name_word",
) -> bool:
    """Evaluate whether an NTR Property_Name matches a single keyword under the chosen match mode."""
    norm_mode = (mode or "name_word").strip().lower()
    if norm_mode == "full_record":
        return True
    norm_kw = _normalize_ntr_property_name(keyword)
    if not norm_kw:
        return True
    norm_name = _normalize_ntr_property_name(property_name)
    if not norm_name:
        return False

    if norm_mode == "name_contains":
        return norm_kw in norm_name
    if norm_mode == "name_word":
        pat = rf"(?<![А-Яа-яЁёA-Za-z0-9]){re.escape(norm_kw)}(?![А-Яа-яЁёA-Za-z0-9])"
        return bool(re.search(pat, norm_name))
    if norm_mode == "name_exact":
        if norm_name == norm_kw:
            return True
        stripped_name = _strip_ntr_type_prefix(norm_name)
        stripped_kw = _strip_ntr_type_prefix(norm_kw)
        return stripped_name == norm_kw or stripped_name == stripped_kw
    return True


class NTRBulgariaConnector(BaseConnector):
    """Official Bulgarian National Tourism Register (НТР) direct HTTPS REST API + Detail Card connector."""

    platform_id = "ntr_bulgaria"
    platform_name = "NTR Bulgaria (НТР)"
    rating_scale_max = 5.0
    requires_browser = False

    def __init__(self):
        exe_side = Path(sys.executable).parent / "connectors" / "ntr_bulgaria" / "catalog.json"
        bundled = (
            Path(sys._MEIPASS) / "connectors" / "ntr_bulgaria" / "catalog.json"
            if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
            else Path(__file__).parent / "catalog.json"
        )
        self.catalog_path = exe_side if (getattr(sys, "frozen", False) and exe_side.exists()) else bundled
        self.catalog = json.loads(self.catalog_path.read_text(encoding="utf-8"))
        self.municipalities: List[str] = list(self.catalog.get("municipalities", []))
        self.property_types: List[Dict[str, str]] = list(self.catalog.get("property_types", []))
        self.mun_to_prov: Dict[str, str] = dict(self.catalog.get("municipality_to_province_bg", {}))
        self._mun_norm_map: Dict[str, str] = {}
        for m in self.municipalities:
            self._mun_norm_map[m.lower()] = m
            self._mun_norm_map[bg_to_latin(m)] = m
        self._mun_norm_map["sofia"] = "Столична"
        self._mun_norm_map["софия"] = "Столична"
        self._mun_norm_map["столична община"] = "Столична"
        self._mun_norm_map["добричка"] = "Добрич-селска"
        self._mun_norm_map["dobrichka"] = "Добрич-селска"
        self._mun_norm_map["добрич град"] = "Добрич"
        self._mun_norm_map["dobrich city"] = "Добрич"

    def get_capabilities(self) -> Dict[str, Any]:
        return {
            "platform_id": self.platform_id,
            "platform_name": self.platform_name,
            "requires_browser": False,
            "supports_dates": False,
            "supports_reviews": False,
            "supports_detail_cards": True,
        }

    def get_selectors(self) -> Dict[str, Any]:
        return self.catalog

    def resolve_scope_queries(self, raw_names: List[str]) -> List[Dict[str, Optional[str]]]:
        """Resolve user lines (Municipality, Province, 'ALL'/'България', or Settlement) into NTR API filters."""
        bg_dir = load_bg_geo_directory()
        queries: List[Dict[str, Optional[str]]] = []
        seen = set()

        for raw in raw_names:
            q = (raw or "").strip()
            if not q:
                continue
            q_low = q.lower()
            q_lat = bg_to_latin(q)

            if q_low in ("all", "*", "българия", "bulgaria", "цяла българия", "bg", "всички"):
                if ("ALL", None) not in seen:
                    seen.add(("ALL", None))
                    queries.append({"label": "Цяла България", "municipality": None, "city": None})
                continue

            # Explicit province check (e.g. "Област Бургас", "Burgas Province")
            is_explicit_prov = any(tok in q_low for tok in ("област", "province", "region"))
            if is_explicit_prov:
                prov = find_bg_province(q)
                if prov:
                    for m in bg_dir.get("municipalities", []):
                        if m.get("province_id") == prov["id"]:
                            m_bg = m["bg"].replace("Община ", "").replace("Столична община", "Столична").split("(")[0].strip()
                            resolved_m = self._mun_norm_map.get(m_bg.lower()) or self._mun_norm_map.get(bg_to_latin(m_bg)) or m_bg
                            if (resolved_m, None) not in seen:
                                seen.add((resolved_m, None))
                                queries.append({"label": f"Община {resolved_m}", "municipality": resolved_m, "city": None})
                    continue

            # Direct municipality lookup (stripped of "Община " / "Municipality")
            stripped = re.sub(r"^(?:община|гр\.|с\.)\s+", "", q, flags=re.IGNORECASE).strip()
            stripped = re.sub(r"\s+(?:municipality|city)$", "", stripped, flags=re.IGNORECASE).strip()
            stripped = re.sub(r"\s*\([^)]*\)\s*$", "", stripped).strip()

            mun_hit = self._mun_norm_map.get(stripped.lower()) or self._mun_norm_map.get(bg_to_latin(stripped))
            if not mun_hit:
                m_obj = find_bg_municipality(q)
                if m_obj:
                    m_bg = m_obj["bg"].replace("Община ", "").replace("Столична община", "Столична").split("(")[0].strip()
                    mun_hit = self._mun_norm_map.get(m_bg.lower()) or self._mun_norm_map.get(bg_to_latin(m_bg))

            if mun_hit:
                if (mun_hit, None) not in seen:
                    seen.add((mun_hit, None))
                    queries.append({"label": f"Община {mun_hit}", "municipality": mun_hit, "city": None})
            else:
                # Treat as settlement/city filter (e.g., "Обзор", "Слънчев бряг")
                if (None, stripped) not in seen:
                    seen.add((None, stripped))
                    queries.append({"label": stripped, "municipality": None, "city": stripped})

        return queries

    def build_search_expression(
        self,
        municipality: Optional[str] = None,
        city: Optional[str] = None,
        property_type_val: Optional[str] = None,
        star_category: Optional[str] = None,
        beds_from: Optional[int] = None,
        beds_to: Optional[int] = None,
        keyword: Optional[str] = None,
    ) -> str:
        """Build exact IBM Domino Full-Text query expression matching datatablesMNact.js."""
        filters: List[str] = []
        if property_type_val and property_type_val.lower() not in ("null", "all", ""):
            filters.append(f"[TOSubType1 = {property_type_val}]")
        if municipality and municipality.lower() not in ("null", "all", ""):
            filters.append(f"[TOMunicipality = {municipality}]")
        if city and city.lower() not in ("null", "all", ""):
            filters.append(f"[TOCity = {city}]")
        if star_category and str(star_category).strip() in ("1", "2", "3", "4", "5"):
            filters.append(f"[CategoryGiven = {str(star_category).strip()}]")
        if beds_from is not None and beds_to is not None:
            filters.append(f"[TOBedsGiven > {int(beds_from)}] AND [TOBedsGiven < {int(beds_to)}]")
        elif beds_from is not None:
            filters.append(f"[TOBedsGiven > {int(beds_from)}]")
        elif beds_to is not None:
            filters.append(f"[TOBedsGiven < {int(beds_to)}]")

        kws = parse_ntr_keywords(keyword)
        if len(kws) == 1:
            prefix = f"(*{kws[0]}*)"
        elif len(kws) > 1:
            prefix = "(" + " OR ".join(f"(*{k}*)" for k in kws) + ")"
        else:
            prefix = ""
        if prefix and filters:
            return f"{prefix} AND " + " AND ".join(filters)
        if filters:
            return " AND ".join(filters)
        return prefix

    def build_collection_url(
        self,
        page_index: int = 0,
        page_size: int = 100,
        search_expr: str = "",
        sort_column: str = "CNumber",
        sort_order: str = "ascending",
    ) -> str:
        base = self.catalog.get(
            "api_collection_url",
            "https://ntr.tourism.government.bg/CategoryzationAll.nsf/api/data/collections/name/vRegistarMNValid1",
        )
        params: List[Tuple[str, str]] = [
            ("sortcolumn", sort_column),
            ("sortorder", sort_order),
            ("ps", str(page_size)),
            ("page", str(max(0, int(page_index)))),
        ]
        if search_expr:
            params.append(("search", search_expr))
        return f"{base}?{urllib.parse.urlencode(params)}"

    def _http_get_sync(self, url: str, accept: str = "application/json", timeout: int = 45) -> Tuple[bytes, Dict[str, str]]:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "ScienceExtreme/1.6.2 (Academic Research; Bulgarian National Tourism Register Client)",
                "Accept": accept,
                "Accept-Encoding": "gzip",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout, context=_build_ssl_context()) as resp:
            raw = resp.read()
            headers = {k.lower(): v for k, v in resp.headers.items()}
            if headers.get("content-encoding", "").lower() == "gzip" or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            return raw, headers

    async def fetch_collection_page(
        self,
        page_index: int,
        page_size: int,
        search_expr: str = "",
    ) -> Tuple[List[Dict[str, Any]], Optional[int], str]:
        """Fetch one JSON page from vRegistarMNValid1. Returns (items, total_filtered_count, url)."""
        url = self.build_collection_url(page_index=page_index, page_size=page_size, search_expr=search_expr)
        last_exc: Optional[Exception] = None
        for attempt in range(1, 4):
            try:
                raw, headers = await asyncio.to_thread(self._http_get_sync, url, "application/json", 45)
                text = raw.decode("utf-8", errors="replace").strip()
                items = json.loads(text) if text else []
                if not isinstance(items, list):
                    items = []
                total_filtered = None
                c_range = headers.get("content-range", "")
                if "/" in c_range:
                    try:
                        total_filtered = int(c_range.split("/")[-1].strip())
                    except ValueError:
                        pass
                return items, total_filtered, url
            except Exception as exc:
                last_exc = exc
                if attempt < 3:
                    await asyncio.sleep(1.0 * attempt)
        raise RuntimeError(f"NTR API request failed after 3 attempts ({last_exc})")

    async def fetch_detail_card(
        self,
        unid: str,
        form_db: str,
        include_contacts: bool = False,
    ) -> Dict[str, Any]:
        tpl = self.catalog.get(
            "detail_url_template",
            "https://ntr.tourism.government.bg/CategoryzationAll.nsf/detail.xsp?id={unid}&idb={idb}",
        )
        url = tpl.format(unid=unid, idb=form_db)
        for attempt in range(1, 3):
            try:
                raw, _ = await asyncio.to_thread(self._http_get_sync, url, "text/html,application/xhtml+xml", 30)
                html_text = raw.decode("utf-8", errors="replace")
                return await asyncio.to_thread(parse_ntr_detail_html, html_text, include_contacts)
            except Exception:
                if attempt < 2:
                    await asyncio.sleep(0.8)
        return {}

    # BaseConnector interface stubs (API connector runs directly through ScienceExtremeEngine)
    async def discover_urls(self, destination, category, filters, page, log_fn=None, stop_check=None):
        return []

    async def extract_property(self, url, destination_info, filters, selected_fields, page, extended_wait=False):
        return {}

    def extract_country_code(self, url: str) -> Optional[str]:
        return "bg"
