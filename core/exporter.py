"""Scientific output package exporter for ScienceExtreme v1.2 (Supply-Side + ReviewExtreme Demand-Side).

Exports ONLY mandatory system/audit columns + user-selected fields + active classifier/ReviewExtreme columns.
Generates:
  1. Dataset_Unified.xlsx:
       - Data (1 row = 1 property, including ReviewExtreme managerial aggregates when active)
       - ReviewExtreme_Reviews (1 row = 1 guest review + hotel reply, linked via Record_ID, when active)
       - Ground_Truth_Audit_5pct (dynamic audit columns + live Excel accuracy formula)
       - Codebook (bilingual EN/BG documentation for Data and ReviewExtreme_Reviews variables)
       - Audit_Log (full session provenance, geo-scope & ReviewExtreme metrics, EU TDM & GDPR compliance)
  2. Dataset_Unified.csv (UTF-8-SIG, clean numeric columns for SPSS/R/Stata)
  3. ReviewExtreme_Reviews.csv (UTF-8-SIG, relational guest review table, when active)
  4. Anonymization_Key_CONFIDENTIAL.xlsx (only when anonymize=True)
  5. Methodology_Summary.txt (bilingual EN or BG)
"""

import math
import random
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd

from core.review_extreme import PROPERTY_REVIEW_AGG_COLS, REVIEW_EXPORT_COLUMNS


MANDATORY_SYSTEM_COLS = [
    "Record_ID",
    "Platform",
    "Scrape_Timestamp_UTC",
    "Extraction_Status",
    "Geo_Audit_Flag",
    "Property_URL",
    "Destination_Query",
    "Destination_Category",
    "Country_Code_URL",
    "Missing_Fields_Audit",
]

CODEBOOK_META = {
    "Record_ID": ("Unique anonymized or sequential property identifier", "Уникален код на обекта", "String", "ID", "Core Engine"),
    "Platform": ("Source OTA / web platform", "Платформа източник", "String", "Category", "Connector"),
    "Scrape_Timestamp_UTC": ("Exact extraction timestamp (ISO 8601 UTC)", "Точен времеви печат (ISO 8601 UTC)", "Datetime", "UTC", "Core Engine"),
    "Extraction_Status": ("Extraction completeness status (OK / PARTIAL / EXTRACTION_ERROR)", "Статус на извличането", "Category", "Enum", "Core Engine"),
    "Geo_Audit_Flag": ("Geographic scope & redirect audit flag (OK / DIRECT_URL / NAME_SEARCH / RADIUS_CHECK / FOREIGN_REDIRECT)", "Одитен флаг за гео-обхват и редирект", "Category", "Enum", "Core Compliance"),
    "Property_URL": ("Canonical property URL (omitted if anonymized)", "Каноничен URL адрес (скрива се при анонимизация)", "String", "URL", "Discovery"),
    "Destination_Query": ("Queried city, municipality, province, or country", "Търсен град, община, област или държава", "String", "Text", "User Scope"),
    "Destination_Category": ("User-defined destination group", "Категория на дестинацията", "String", "Category", "User Scope"),
    "Country_Code_URL": ("ISO-2 country code parsed from property URL", "Двубуквен код на държавата от URL", "String", "ISO-2", "Connector Regex"),
    "Property_Name": ("Commercial property name (or Record_ID if anonymized)", "Име на обекта (или код при анонимизация)", "String", "Text", "JSON-LD / selectors.json"),
    "Property_Type": ("Accommodation type (Hotel, Apartment, etc.)", "Тип място за настаняване", "String", "Category", "JSON-LD @type"),
    "Star_Category": ("Official star rating category (1-5)", "Звездна категория (1-5)", "Integer", "Stars", "selectors.json: star_rating"),
    "Location_Area": ("Deduplicated street address or district", "Изчистен адрес / квартал / район", "String", "Text", "JSON-LD / selectors.json"),
    "Distance_Center_km": ("Distance from city center in kilometers", "Разстояние от центъра в километри", "Float", "km", "Discovery card: distance"),
    "Overall_Rating_Raw": ("Native platform guest rating score", "Оригинална обща оценка в платформата", "Float", "Platform scale", "JSON-LD / selectors.json"),
    "Overall_Rating_Norm_10": ("Cross-platform normalized rating (0-10 scale)", "Нормализирана оценка към 10-бална скала", "Float", "0-10", "Core Normalization"),
    "Review_Count": ("Total verified guest reviews on platform", "Общ брой отзиви в платформата", "Integer", "Count", "JSON-LD / selectors.json"),
    "ADR_EUR": ("Average Daily Rate in Euros for the fixed date window", "Цена за нощувка в евро (EUR)", "Float", "EUR", "selectors.json: price_eur"),
    "Checkin_Date": ("Fixed check-in date used for pricing", "Фиксирана дата на настаняване", "Date", "YYYY-MM-DD", "User Scope"),
    "Checkout_Date": ("Fixed check-out date used for pricing", "Фиксирана дата на напускане", "Date", "YYYY-MM-DD", "User Scope"),
    "Score_Staff": ("Guest subscore for Staff", "Подоценка Персонал", "Float", "0-10", "selectors.json: subscores"),
    "Score_Cleanliness": ("Guest subscore for Cleanliness", "Подоценка Чистота", "Float", "0-10", "selectors.json: subscores"),
    "Score_Comfort": ("Guest subscore for Comfort", "Подоценка Комфорт", "Float", "0-10", "selectors.json: subscores"),
    "Score_Facilities": ("Guest subscore for Facilities", "Подоценка Удобства", "Float", "0-10", "selectors.json: subscores"),
    "Score_Location": ("Guest subscore for Location", "Подоценка Локация", "Float", "0-10", "selectors.json: subscores"),
    "Score_Value": ("Guest subscore for Value for Money", "Подоценка Съотношение цена/качество", "Float", "0-10", "selectors.json: subscores"),
    "Score_Wifi": ("Guest subscore for Free WiFi", "Подоценка WiFi", "Float", "0-10", "selectors.json: subscores"),
    "Facilities_List": ("Top listed property facilities", "Основни удобства на обекта", "String", "Pipe-delimited", "selectors.json: facilities"),
    "Checkin_Checkout_Info": ("Check-in and check-out policy summary", "Условия за настаняване и напускане", "String", "Text", "selectors.json: checkin_checkout"),
    "Official_Website": ("Property official website URL (Google Maps)", "Официален уебсайт на обекта (Google Maps)", "String", "URL", "Google Maps: authority"),
    "Latitude": ("Geographic latitude coordinate (WGS84)", "Географска ширина (Latitude, WGS84)", "Float", "Degrees", "Google Maps URL"),
    "Longitude": ("Geographic longitude coordinate (WGS84)", "Географска дължина (Longitude, WGS84)", "Float", "Degrees", "Google Maps URL"),
    "Staffless_Hits": ("Count of positive virtual/staffless reception markers (T+)", "Брой попадения за виртуална рецепция (T+)", "Integer", "Count", "RegEx Classifier"),
    "Human_Desk_Hits": ("Count of traditional staffed front-desk markers (T-)", "Брой попадения за традиционна рецепция (T-)", "Integer", "Count", "RegEx Classifier"),
    "Reception_Model": ("Classified front-office model (Traditional / Hybrid / Staffless)", "Модел на рецепция (Традиционна / Хибридна / Виртуална)", "Category", "Enum", "RegEx Classifier"),
    "Urban_Hits": ("Count of urban/business semantic markers (U_hits)", "Брой градски/бизнес маркери (U_hits)", "Integer", "Count", "SR Classifier"),
    "Vacation_Hits": ("Count of vacation/seaside semantic markers (V_hits)", "Брой ваканционни/морски маркери (V_hits)", "Integer", "Count", "SR Classifier"),
    "SR_Index": ("Semantic Profile Ratio SR = (U_hits + 1) / (V_hits + 1)", "Семантичен индекс SR = (U_hits + 1) / (V_hits + 1)", "Float", "Ratio", "SR Classifier"),
    "Operational_Model": ("Classified operational profile (Urban / Hybrid / Vacation)", "Оперативен профил (Градски / Хибриден / Ваканционен)", "Category", "Enum", "SR Classifier"),
    "Reviews_Extracted_N": ("Total guest reviews extracted by ReviewExtreme for this property", "Общ брой извлечени отзиви чрез ReviewExtreme за обекта", "Integer", "Count", "ReviewExtreme Aggregate"),
    "Reviews_With_Text_N": ("Extracted reviews containing textual commentary", "Брой извлечени отзиви с текстов коментар", "Integer", "Count", "ReviewExtreme Aggregate"),
    "Hotel_Reply_Rate_Pct": ("Share of extracted reviews receiving a hotel management reply (%)", "Дял на отзивите с отговор от мениджмънта (%)", "Float", "0-100%", "ReviewExtreme Aggregate"),
    "Negative_Mention_Rate_Pct": ("Share of extracted reviews containing a negative comment (%)", "Дял на отзивите с отрицателен коментар (%)", "Float", "0-100%", "ReviewExtreme Aggregate"),
    "Avg_Positive_Word_Count": ("Average word count of positive guest comments", "Средна дължина на положителния коментар (думи)", "Float", "Words", "ReviewExtreme Aggregate"),
    "Avg_Negative_Word_Count": ("Average word count of negative guest comments", "Средна дължина на отрицателния коментар (думи)", "Float", "Words", "ReviewExtreme Aggregate"),
    "Avg_Review_Rooms": ("Mean guest subscore for Rooms across extracted Google reviews (1-5)", "Средна индивидуална оценка за Стаи от Google отзиви (1-5)", "Float", "1-5", "ReviewExtreme Aggregate"),
    "Avg_Review_Service": ("Mean guest subscore for Service across extracted Google reviews (1-5)", "Средна индивидуална оценка за Услуга от Google отзиви (1-5)", "Float", "1-5", "ReviewExtreme Aggregate"),
    "Avg_Review_Location": ("Mean guest subscore for Location across extracted Google reviews (1-5)", "Средна индивидуална оценка за Местоположение от Google отзиви (1-5)", "Float", "1-5", "ReviewExtreme Aggregate"),
    "Missing_Fields_Audit": ("Explicit TRUE_NULL vs EXTRACTION_ERROR map per record", "Разграничение TRUE_NULL спрямо EXTRACTION_ERROR", "String", "Audit map", "Core Audit"),
}

REVIEW_CODEBOOK_META = {
    "Record_ID": ("Foreign key linking review to property in Data sheet", "Релационен ключ към обекта в лист Data", "String", "ID", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Review_ID": ("Unique sequential review identifier", "Уникален пореден идентификатор на отзива", "String", "ID", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Review_Date": ("Date when the guest published the review (up to 36-month window)", "Дата на публикуване на отзива (до 36 месеца назад)", "String", "Date text", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Stay_Date": ("Month and year of guest stay", "Месец и година на престоя", "String", "Month/Year", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Guest_Score": ("Individual guest review rating score", "Индивидуална оценка от госта", "Float", "0-10 / 1-5", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Review_Score_Rooms": ("Individual guest subscore for Rooms (Google Maps, 1-5)", "Индивидуална подоценка за Стаи (Google Maps, 1-5)", "Float", "1-5", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Review_Score_Service": ("Individual guest subscore for Service (Google Maps, 1-5)", "Индивидуална подоценка за Услуга (Google Maps, 1-5)", "Float", "1-5", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Review_Score_Location": ("Individual guest subscore for Location (Google Maps, 1-5)", "Индивидуална подоценка за Местоположение (Google Maps, 1-5)", "Float", "1-5", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Traveler_Type": ("Traveler segment (Couple, Family, Solo, Group, Business)", "Тип пътуващ (Двойка, Семейство, Самостоятелен и др.)", "Category", "Text", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Room_Type": ("Booked room or accommodation unit type", "Тип резервирана стая / помещение", "String", "Text", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Nights_Stayed": ("Length of stay in nights", "Брой нощувки", "Integer", "Nights", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Guest_Country": ("Guest country of origin (personal names excluded per GDPR)", "Държава на произход на госта (без лични имена по GDPR)", "Category", "Country", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Review_Title": ("Short guest review headline (PII stripped)", "Заглавие на клиентския отзив (без PII)", "String", "Text", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Review_Positive": ("Positive guest feedback text ('Liked', PII stripped)", "Положителен отзив на госта („Хареса ми“, без PII)", "String", "Text", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Review_Negative": ("Negative guest feedback text ('Disliked', PII stripped)", "Отрицателен отзив на госта („Не ми хареса“, без PII)", "String", "Text", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Review_General": ("General unsplit guest review commentary (PII stripped)", "Общ неразделен текстов отзив на госта (без PII)", "String", "Text", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Hotel_Reply": ("Official hotel management response text (PII stripped)", "Официален отговор на хотелския мениджмънт (без PII)", "String", "Text", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Has_Hotel_Reply": ("Binary indicator: 1 = hotel replied, 0 = no reply", "Бинарен индикатор: 1 = има отговор от хотела, 0 = няма", "Integer", "0/1", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Positive_Word_Count": ("Word count of positive comment", "Брой думи в положителния коментар", "Integer", "Words", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Negative_Word_Count": ("Word count of negative comment", "Брой думи в отрицателния коментар", "Integer", "Words", "ReviewExtreme [ReviewExtreme_Reviews]"),
    "Has_Text": ("Binary indicator: 1 = contains textual comment, 0 = score-only", "Бинарен индикатор: 1 = съдържа текст, 0 = само оценка", "Integer", "0/1", "ReviewExtreme [ReviewExtreme_Reviews]"),
}


HEADER_FILL = PatternFill("solid", fgColor="1F3864")
REV_HEADER_FILL = PatternFill("solid", fgColor="0F4C5C")
ZEBRA_FILL = PatternFill("solid", fgColor="F5F7FA")
HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
BOLD_FONT = Font(name="Calibri", size=10, bold=True, color="1F3864")
BODY_FONT = Font(name="Calibri", size=10, color="222222")
THIN_BORDER = Border(
    left=Side(style="thin", color="D0D7DE"),
    right=Side(style="thin", color="D0D7DE"),
    top=Side(style="thin", color="D0D7DE"),
    bottom=Side(style="thin", color="D0D7DE"),
)


_EXCEL_ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_EXCEL_MAX_CELL_CHARS = 32767


def _sanitize_excel_scalar(val: Any) -> Any:
    """Convert missing scalars to None, strip illegal XML control chars, and cap at Excel's 32,767 char limit."""
    if val is None or val is pd.NA or val is pd.NaT:
        return None
    if isinstance(val, float):
        return None if math.isnan(val) else val
    if isinstance(val, str):
        cleaned = _EXCEL_ILLEGAL_XML_RE.sub("", val)
        if len(cleaned) > _EXCEL_MAX_CELL_CHARS:
            cleaned = cleaned[:_EXCEL_MAX_CELL_CHARS]
        return cleaned
    if isinstance(val, (int, bool)):
        return val
    try:
        if pd.isna(val) is True:
            return None
    except Exception:
        pass
    return val


def set_cell_literal(cell, val: Any) -> None:
    """Assign a value to an openpyxl cell while forcing leading '=' text to string literal (never a formula)."""
    clean_val = _sanitize_excel_scalar(val)
    cell.value = clean_val
    if isinstance(clean_val, str) and clean_val.startswith("="):
        cell.data_type = "s"


def append_literal_row(ws, values: List[Any]) -> None:
    """Append a row to an openpyxl worksheet treating all string values (including leading '=') as literal text."""
    sanitized = [_sanitize_excel_scalar(v) for v in values]
    ws.append(sanitized)
    row_idx = ws.max_row
    for col_idx, val in enumerate(sanitized, start=1):
        if isinstance(val, str) and val.startswith("="):
            ws.cell(row=row_idx, column=col_idx).data_type = "s"


def _style_sheet(ws, freeze_cell: str = "A2", header_row: int = 1, header_fill=HEADER_FILL):
    ws.freeze_panes = freeze_cell
    ws.auto_filter.ref = ws.dimensions
    for cell in ws[header_row]:
        cell.fill = header_fill
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = THIN_BORDER
    ws.row_dimensions[header_row].height = 24

    for r_idx in range(header_row + 1, ws.max_row + 1):
        fill = ZEBRA_FILL if r_idx % 2 == 0 else None
        for cell in ws[r_idx]:
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            if fill:
                cell.fill = fill

    for col_idx in range(1, ws.max_column + 1):
        col_letter = get_column_letter(col_idx)
        max_len = 12
        for r_idx in range(header_row, min(ws.max_row + 1, header_row + 80)):
            val = ws.cell(row=r_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, min(len(str(val)) + 3, 52))
        ws.column_dimensions[col_letter].width = max_len






NTR_CODEBOOK_META = {
    "Record_ID": ("Unique sequential NTR record identifier", "Уникален пореден код на записа от НТР", "String", "ID", "Core Engine"),
    "Certificate_Number": ("Official categorization / registration certificate number", "Номер на удостоверение за категоризация / регистрация", "String", "Code", "NTR CNumber"),
    "UIK": ("Unique Identification Code in the National Tourism Register", "Уникален идентификационен код (УИК) в НТР", "String", "Code", "NTR detail.xsp"),
    "Property_Type": ("Official accommodation type under the Bulgarian Tourism Act", "Официален вид място за настаняване по Закона за туризма", "Category", "Text", "NTR TOSubType1"),
    "Property_Subtype": ("Official accommodation subtype (e.g., city, seaside, balneo)", "Официален подтип на обекта", "Category", "Text", "NTR detail.xsp"),
    "Property_Name": ("Registered commercial name of the accommodation property", "Официално регистрирано име на обекта", "String", "Text", "NTR TOName"),
    "Star_Category": ("Official star rating category (1-5 stars)", "Официална звездна категория (1-5 звезди)", "Integer", "1-5", "NTR CategoryGiven"),
    "Rooms_Count": ("Official number of categorized/registered rooms", "Официален брой стаи", "Integer", "Rooms", "NTR TORoomsGiven"),
    "Beds_Count": ("Official number of categorized/registered beds", "Официален брой легла", "Integer", "Beds", "NTR TOBedsGiven"),
    "Capacity_Total": ("Official total bed/guest capacity from detail card", "Официален капацитет от подробния картон", "Integer", "Capacity", "NTR detail.xsp"),
    "Province": ("Administrative province (Oblast) in Bulgaria", "Административна област", "Category", "Text", "NTR detail.xsp / Geo Directory"),
    "Municipality": ("Administrative municipality (Obshtina) in Bulgaria", "Административна община", "Category", "Text", "NTR TOMunicipality"),
    "Settlement_Prefix": ("Settlement type prefix (gr. = town/city, s. = village)", "Префикс на населеното място (гр. / с.)", "Category", "Text", "NTR Prefix"),
    "Settlement": ("Settlement / city / village name", "Населено място", "String", "Text", "NTR TOCity"),
    "Address": ("Official street address or resort zone", "Официален адрес на обекта", "String", "Text", "NTR TOAddress"),
    "Operating_Season": ("Operating period (year-round / seasonal)", "Времетраене на работата (целогодишно / сезонно)", "Category", "Text", "NTR detail.xsp"),
    "Territorial_Location": ("Territorial location classification (urban, seaside, mountain, etc.)", "Териториално разположение", "Category", "Text", "NTR detail.xsp"),
    "Regime_Type": ("Administrative regime (Categorization / Registration / Temporary Certificate)", "Административен режим (Категоризация / Регистрация / ВУ)", "Category", "Enum", "NTR Form / Status1"),
    "Categorized_By": ("Categorizing authority (Minister of Tourism or Municipal Mayor)", "Категоризиращ орган (Министър на туризма или Кмет)", "Category", "Enum", "NTR FormDB"),
    "Order_Number": ("Official categorization / registration order number", "Номер на заповед за категоризация / регистрация", "String", "Code", "NTR CCOrderNumber"),
    "Order_Date": ("Date of the categorization / registration order (DD.MM.YYYY)", "Дата на заповедта за издаване", "Date", "DD.MM.YYYY", "NTR CCOrderDate"),
    "Validity_Date": ("Certificate validity expiration date (DD.MM.YYYY)", "Срок на валидност на удостоверението", "Date", "DD.MM.YYYY", "NTR CValidityDate"),
    "Certificate_Received_Date": ("Date when the certificate was received (DD.MM.YYYY)", "Дата на получаване на удостоверението", "Date", "DD.MM.YYYY", "NTR detail.xsp"),
    "Suspension_Info": ("Temporary suspension period, if any", "Спиране на дейността — дата и срок (ако има)", "String", "Text", "NTR StopDate / StopTo"),
    "Temp_Certificate_Number": ("Temporary certificate number, if applicable", "Номер на временно удостоверение (ако има)", "String", "Code", "NTR detail.xsp"),
    "Change_Order": ("Order for change in circumstances (number/date)", "Заповед за промяна в обстоятелствата", "String", "Text", "NTR detail.xsp"),
    "Termination_Order": ("Order for termination of categorization (number/date)", "Заповед за прекратяване", "String", "Text", "NTR detail.xsp"),
    "Owner_Name": ("Registered legal owner of the property", "Собственик на обекта (фирма / лице по НТР)", "String", "Text", "NTR detail.xsp"),
    "Owner_EIK": ("Unified Identification Code (EIK/BULSTAT) of the owner", "ЕИК / БУЛСТАТ на собственика", "String", "9-13 digits", "NTR detail.xsp"),
    "Owner_Entity_Type": ("Legal status of owner (Legal_Entity vs. Natural_Person)", "Правна форма на собственика (Юридическо лице / Физическо лице)", "Category", "Enum", "Derived Scientific Metric"),
    "Owner_Address": ("Registered headquarters address of the owner (redacted for natural persons if GDPR mask active)", "Адрес на собственика (маскира се за физически лица при GDPR анонимизация)", "String", "Text", "NTR detail.xsp"),
    "Operator_Name": ("Registered operating entity (tenant / manager) of the property", "Стопанисващ обекта (оператор / наемател)", "String", "Text", "NTR detail.xsp"),
    "Operator_EIK": ("Unified Identification Code (EIK/BULSTAT) of the operator", "ЕИК / БУЛСТАТ на стопанисващия", "String", "9-13 digits", "NTR detail.xsp"),
    "Operator_Entity_Type": ("Legal status of operator (Legal_Entity vs. Natural_Person)", "Правна форма на стопанисващия (Юридическо лице / Физическо лице)", "Category", "Enum", "Derived Scientific Metric"),
    "Operator_Address": ("Registered headquarters address of the operator (redacted for natural persons if GDPR mask active)", "Адрес на стопанисващия (маскира се за физически лица при GDPR анонимизация)", "String", "Text", "NTR detail.xsp"),
    "Owner_Equals_Operator": ("Binary Principal-Agent indicator: 1 = owner operates directly (incl. 13-digit branches); 0 = separate operator/lessee", "Бинарен индикатор Собственик = Стопанисващ (1 = пряко управление, вкл. клонове; 0 = отделен оператор/наемател)", "Binary", "0/1", "Derived Scientific Metric"),
    "Contact_Phone": ("Optional public registry telephone (excluded by default per GDPR)", "Опционален публичен телефон от НТР (изключен по подразбиране по GDPR)", "String", "Text", "NTR detail.xsp"),
    "Contact_Email": ("Optional public registry e-mail (excluded by default per GDPR)", "Опционален публичен e-mail от НТР (изключен по подразбиране по GDPR)", "String", "Text", "NTR detail.xsp"),
    "Detail_URL": ("Direct canonical URL to the official NTR property dossier", "Директен URL адрес към официалния картон в НТР", "String", "URL", "NTR detail.xsp"),
    "Map_URL": ("Direct URL to the official NTR map view for the property", "URL към картата на обекта в НТР", "String", "URL", "NTR maps.xsp"),
    "UNID": ("IBM Domino Universal Document ID in NTR", "Системен идентификатор UNID в базата на НТР", "String", "Hex ID", "NTR API"),
    "FormDB": ("NTR database partition (1 = Ministry of Tourism, 2 = Municipal)", "Дял на базата в НТР (1 = Министерство, 2 = Община)", "String", "Code", "NTR API"),
    "Scrape_Timestamp_UTC": ("Exact UTC retrieval timestamp (ISO 8601)", "Точен времеви печат на извличането (ISO 8601 UTC)", "Datetime", "UTC", "Core Engine"),
    "Properties_Count": ("Total active accommodations in group", "Общ брой активни места за настаняване в групата", "Integer", "Count", "Derived"),
    "Hotels_Count": ("Number of categorized Hotels (excluding Family Hotels)", "Брой категоризирани хотели (без семейни хотели)", "Integer", "Count", "Derived"),
    "Family_Hotels_Count": ("Number of categorized Family Hotels", "Брой семейни хотели", "Integer", "Count", "Derived"),
    "Guest_Houses_Apts_Rooms_Count": ("Number of Guest Houses, Guest Apartments, and Guest Rooms", "Брой къщи за гости, апартаменти за гости и стаи за гости", "Integer", "Count", "Derived"),
    "Total_Rooms": ("Sum of official rooms", "Общ брой стаи", "Integer", "Rooms", "Derived"),
    "Total_Beds": ("Sum of official beds", "Общ брой легла", "Integer", "Beds", "Derived"),
    "Avg_Rooms_Per_Property": ("Mean rooms per accommodation property", "Среден брой стаи на обект", "Float", "Rooms", "Derived"),
    "Avg_Beds_Per_Property": ("Mean beds per accommodation property", "Среден брой легла на обект", "Float", "Beds", "Derived"),
    "Categorized_Count": ("Number of categorized Class A & B properties (with star ratings)", "Брой категоризирани обекти (Клас А и Б, със звезди)", "Integer", "Count", "Derived"),
    "Registered_Count": ("Number of registered Class C properties (apartments & guest rooms)", "Брой регистрирани обекти (Клас В — апартаменти и стаи за гости)", "Integer", "Count", "Derived"),
    "Avg_Rooms_Categorized": ("Mean rooms per categorized Class A & B property", "Среден брой стаи при категоризираните обекти (Клас А и Б)", "Float", "Rooms", "Derived"),
    "Avg_Beds_Categorized": ("Mean beds per categorized Class A & B property", "Среден брой легла при категоризираните обекти (Клас А и Б)", "Float", "Beds", "Derived"),
    "Avg_Beds_Registered": ("Mean beds per registered Class C property", "Среден брой легла при регистрираните обекти (Клас В)", "Float", "Beds", "Derived"),
    "Owner_Operator_Match_Pct": ("Share of properties operated directly by their legal owner (%)", "Дял на обектите, стопанисвани пряко от собственика (%)", "Float", "%", "Derived Scientific Metric"),
    "Person_Owner_Firm_Operator_Pct": ("Share of properties owned by a natural person and managed by a legal-entity operator (%)", "Дял на обектите с физическо лице собственик и фирма-оператор (агентски модел, %)", "Float", "%", "Derived Scientific Metric"),
    "Share_Of_Beds_Pct": ("Percentage share of total bed capacity in the extracted scope (%)", "Дял от общата леглова база в извадката (%)", "Float", "%", "Derived"),
}










OECD_CODEBOOK_META = {
    "Ref_Area_Code": ("Official ISO-3 country code (e.g., BGR, GRC, HRV, ROU)", "Официален ISO-3 код на държавата (напр. BGR, GRC, HRV)", "String", "ISO-3", "OECD SDMX"),
    "Ref_Area_Name": ("Official English country name in OECD", "Официално име на държавата в ОИСР", "String", "Text", "OECD SDMX"),
    "Year": ("Reference calendar year", "Отчетна календарна година", "Integer", "YYYY", "OECD TIME_PERIOD"),
    "Inbound_Nights_All_Accom": ("Inbound tourist nights across all accommodation establishments", "Нощувки на чуждестранни туристи (всички места за настаняване)", "Float", "Nights", "DF_INBOUND"),
    "Domestic_Nights_All_Accom": ("Domestic tourist nights across all accommodation establishments", "Нощувки на местни туристи (всички места за настаняване)", "Float", "Nights", "DF_DOMESTIC"),
    "Total_Accom_Nights_Derived": ("Sum of Inbound + Domestic nights in accommodation establishments", "Общо нощувки (Входящи + Вътрешни)", "Float", "Nights", "Derived"),
    "Inbound_Nights_Share_Pct": ("Share of inbound tourists in total accommodation nights (%)", "Дял на чужденците в общите нощувки (%)", "Float", "%", "Derived"),
    "Outbound_Departures_Total": ("Total outbound resident departures abroad", "Общо пътувания на местни граждани в чужбина", "Float", "Persons", "DF_OUTBOUND"),
    "Tourism_GDP_Direct_Share_Pct": ("Direct tourism share of GDP (Tourism Satellite Account %)", "Директен дял на туризма в БВП (по сателитна сметка TSA, %)", "Float", "% GDP", "DF_KEY_IND_PC"),
    "Tourism_GVA_Direct_Share_Pct": ("Direct tourism share of GVA (TSA %)", "Директен дял на туризма в БДС (TSA, %)", "Float", "% GVA", "DF_KEY_IND_PC"),
    "Tourism_Emp_Direct_Share_Pct": ("Direct tourism share of total employment (TSA %)", "Директен дял на туризма в общата заетост (TSA, %)", "Float", "% Emp", "DF_KEY_IND_PC"),
    "Domestic_Receipts_M_Local": ("Domestic tourism receipts in national currency (millions)", "Приходи от вътрешен туризъм в национална валута (млн.)", "Float", "Millions local", "DF_RECEIPTS"),
    "Domestic_Receipts_M_EUR": ("Domestic tourism receipts in EUR (millions; BGR converted @ 1.95583)", "Приходи от вътрешен туризъм в млн. EUR (за BGR по курс 1.95583)", "Float", "Million EUR", "Derived / EUR"),
    "Inbound_Receipts_M_Local": ("Inbound tourism receipts in national currency (millions)", "Приходи от входящ туризъм (млн. нац. валута)", "Float", "Millions local", "DF_RECEIPTS"),
    "Internal_Tourism_Exp_Total_M_Local": ("Total internal tourism consumption across all tourism products (millions)", "Общо вътрешно туристическо потребление (млн. нац. валута)", "Float", "Millions local", "DF_EXPENDITURE"),
    "Internal_Tourism_Exp_Accom_M_Local": ("Internal tourism expenditure on accommodation services CPC_631 (millions)", "Вътрешно туристическо потребление за настаняване CPC_631 (млн.)", "Float", "Millions local", "DF_EXPENDITURE"),
    "Internal_Tourism_Exp_Accom_M_EUR": ("Internal tourism expenditure on accommodation services in million EUR", "Разходи за настаняване в млн. EUR (за BGR по курс 1.95583)", "Float", "Million EUR", "Derived / EUR"),
    "Tourism_Accom_Enterprises": ("Number of enterprises in accommodation services", "Брой предприятия в сектор Настаняване", "Float", "Enterprises", "DF_ENT_EMP"),
    "Tourism_Food_Enterprises": ("Number of enterprises in food & beverage serving activities", "Брой предприятия в Ресторантьорство и хранене", "Float", "Enterprises", "DF_ENT_EMP"),
    "Tourism_Accom_Employment": ("Persons employed in accommodation services", "Заети лица в сектор Настаняване", "Float", "Persons", "DF_ENT_EMP"),
    "Tourism_Food_Employment": ("Persons employed in food & beverage serving activities", "Заети лица в Ресторантьорство и хранене", "Float", "Persons", "DF_ENT_EMP"),
    "Dataflow_ID": ("Official OECD SDMX dataflow identifier", "Официален OECD SDMX код на масива", "String", "Code", "OECD.CFE.TOU"),
    "Measure_Code": ("SDMX measure code", "SDMX код на показателя", "String", "Code", "OECD SDMX"),
    "Measure_Label": ("Official OECD indicator label", "Официално наименование на показателя в ОИСР", "String", "Text", "OECD SDMX"),
    "Unit_Code": ("SDMX unit of measure code", "Код на мерната единица", "String", "Code", "OECD SDMX"),
    "Unit_Label": ("Unit of measure label", "Мерна единица", "String", "Text", "OECD SDMX"),
    "Breakdown_Code": ("Activity / Product / Service breakdown code", "Код на дейност / продукт / услуга", "String", "Code", "OECD SDMX"),
    "Breakdown_Label": ("Activity / Product / Service breakdown label", "Наименование на дейност / продукт / услуга", "String", "Text", "OECD SDMX"),
    "Value": ("Verbatim official OECD statistical observation", "Оригинална официална стойност от ОИСР", "Float", "Native unit", "OECD SDMX"),
    "Value_EUR_If_BGN_or_EUR": ("EUR value (exact if EUR; converted @ 1.95583 for BGR BGN/XDC)", "Стойност в EUR (оригинална или преизчислена за BGR @ 1.95583)", "Float", "EUR", "Converted"),
}



NACID_NRS_CODEBOOK_META = {
    "NRS_ID": ("Official NACID NRS record identifier", "Официален идентификатор на записа в НРС на НАЦИД", "String", "ID", "NRS API"),
    "Primary_ID": ("Primary validated identifier (ISSN, ISBN, or NRS ID)", "Основен валидиран идентификатор (ISSN, ISBN или NRS ID)", "String", "ID", "NACID NRS"),
    "Title": ("Official journal / edition title in NRS", "Официално заглавие на изданието в НРС", "String", "Text", "NRS API"),
    "Title_Alt": ("Alternative / English title in NRS", "Алтернативно / английско заглавие в НРС", "String", "Text", "NRS API"),
    "Edition_Type": ("Publication / edition type in NRS", "Вид на изданието в НРС", "Category", "Text", "NRS API"),
    "ISSN_Print": ("Checksum-validated Print ISSN", "Валидиран печатен ISSN (модул 11)", "String", "ISSN", "NACID NRS"),
    "ISSN_Online": ("Checksum-validated Online/Electronic ISSN", "Валидиран електронен e-ISSN (модул 11)", "String", "ISSN", "NACID NRS"),
    "ISSN_All_Valid": ("All checksum-validated ISSNs associated with the edition", "Всички валидни ISSN номера на изданието", "String", "Semicolon-delimited", "NACID NRS"),
    "ISBN_All_Valid": ("All checksum-validated ISBN-10/ISBN-13 codes associated with the edition", "Всички валидни ISBN-10/ISBN-13 кодове на изданието", "String", "Semicolon-delimited", "NACID NRS"),
    "Publisher": ("Publisher or organization listed in NRS", "Издател / организация по данни на НРС", "String", "Text", "NRS API"),
    "City": ("City / place of publication listed in NRS", "Град / място на издаване по данни на НРС", "String", "Text", "NRS API"),
    "Country": ("Country of publication", "Държава на издаване", "String", "Text", "NRS API"),
    "Status": ("Normalized NRS inclusion status (Active / Inactive / Unknown)", "Нормализиран статус в НРС (Active / Inactive / Unknown)", "Category", "Enum", "NRS API"),
    "Is_Active": ("Binary active indicator (1 = Active, 0 = Inactive, blank = Unknown)", "Бинарен индикатор за активност (1 = Активно, 0 = Неактивно)", "Binary", "0/1", "Derived"),
    "Active_From": ("Start year or date of publication / NRS inclusion (YYYY or YYYY-MM-DD)", "Начална година / дата на издаване в НРС (YYYY или YYYY-MM-DD)", "String", "YYYY / Date", "NRS API"),
    "Active_To": ("End year or date for inactive editions (YYYY or YYYY-MM-DD)", "Крайна година / дата за неактивни издания (YYYY или YYYY-MM-DD)", "String", "YYYY / Date", "NRS API"),
    "Research_Areas": ("Associated Bulgarian professional fields / scientific areas", "Свързани професионални направления / научни области", "String", "Semicolon-delimited", "NRS API"),
    "Indexed_In": ("Reference databases listed in NRS", "Референтни бази данни по НРС", "String", "Semicolon-delimited", "NRS API"),
    "Web_URL": ("Official edition URL listed in NRS", "Официален уеб адрес на изданието в НРС", "String", "URL", "NRS API"),
    "Editions_Count": ("Number of NRS editions in this status group", "Брой издания в НРС за този статус", "Integer", "Count", "Summary"),
    "Share_Pct": ("Percentage share of total filtered editions (%)", "Относителен дял от общия брой издания (%)", "Float", "%", "Summary"),
    "With_Valid_ISSN_Count": ("Editions with at least one checksum-valid ISSN", "Издания с поне един валиден ISSN", "Integer", "Count", "Summary"),
    "With_Valid_ISBN_Count": ("Editions with at least one checksum-valid ISBN", "Издания с поне един валиден ISBN", "Integer", "Count", "Summary"),
}

NACID_RAS_CODEBOOK_META = {
    "Catalog_Key": ("Normalized venue grouping key (Primary_ID or normalized venue text)", "Ключ за групиране на изданието (Primary_ID или нормализирано име)", "String", "Key", "NACID RAS v2.1"),
    "Primary_ID": ("Primary validated identifier (ISSN, ISBN, or DOI)", "Основен валидиран идентификатор (ISSN, ISBN или DOI)", "String", "ID", "NACID RAS v2.1"),
    "ISSN_All": ("All valid print/online ISSNs observed for the venue", "Всички валидни печатни/електронни ISSN за изданието", "String", "Semicolon-delimited", "NACID RAS v2.1"),
    "Venue_Sample_Name": ("Most frequent cleaned journal / proceedings title in RAS", "Най-често срещано изчистено име на списанието / сборника в РАС", "String", "Text", "NACID RAS v2.1"),
    "Publisher_Sample": ("Most frequent extracted publisher name", "Най-често срещан издател", "String", "Text", "NACID RAS v2.1"),
    "Publication_Types": ("RAS publication types observed for this venue", "Типове публикации в РАС за това издание", "Category", "Semicolon-delimited", "RAS API"),
    "Research_Areas": ("Bulgarian professional field codes (PN) where this venue appears", "Професионални направления (ПН), в които е ползвано изданието", "Category", "PN Codes", "RAS API"),
    "Records_Count": ("Total publication records in RAS for this venue", "Общ брой публикации в РАС за това издание", "Integer", "Count", "Derived"),
    "Unique_Profiles_Count": ("Number of distinct anonymized habilitated researchers using this venue", "Брой уникални анонимизирани автори, публикували в изданието", "Integer", "Count", "Derived"),
    "Year_Min": ("Earliest valid publication year observed in RAS", "Най-ранна валидна година на публикация в РАС", "Integer", "YYYY", "Derived"),
    "Year_Max": ("Most recent valid publication year observed in RAS", "Най-късна валидна година на публикация в РАС", "Integer", "YYYY", "Derived"),
    "Index_Claims": ("Author-declared indexing databases in RAS (requires independent Scopus/WoS verification)", "Декларирани от авторите бази за индексиране в РАС (изисква проверка в Scopus/WoS)", "String", "Semicolon-delimited", "RAS publicationIndex"),
    "MNI_Recognized_Count": ("Count of records linked to Minimum National Requirements (MNI) indicators", "Брой публикации, признати по Минимални национални изисквания (МНИ)", "Integer", "Count", "RAS MNI"),
    "MNI_Indicators": ("Distinct MNI indicator groups linked to this venue", "Групи показатели по МНИ, по които е отчетено изданието", "String", "Semicolon-delimited", "RAS MNI"),
    "In_NRS": ("Presence in local NRS cache (YES / INACTIVE / NO / NOT_CHECKED)", "Наличие в локалния кеш на НРС (YES / INACTIVE / NO / NOT_CHECKED)", "Category", "Enum", "NRS Cross-Check"),
    "NRS_Official_Title": ("Official edition title matched from NRS cache", "Официално заглавие от кеша на НРС", "String", "Text", "NRS Cross-Check"),
    "Records_With_Errors": ("Count of publication records carrying non-NRS metadata audit flags", "Брой записи с метаданни флагове за грешка (извън липсваща НРС връзка)", "Integer", "Count", "NACID RAS Auditor"),
    "Profile_Hash": ("Deterministic SHA-256 pseudonym of RAS lotId (GDPR Art. 5(1)(c))", "Детерминистичен SHA-256 псевдоним на профила (GDPR чл. 5(1)(c))", "String", "12-char Hex", "GDPR Privacy by Design"),
    "Primary_Area_Code": ("Primary queried professional field code", "Основно търсено професионално направление", "String", "PN Code", "RAS API"),
    "All_Area_Codes": ("All professional field codes associated with the anonymized profile", "Всички професионални направления на анонимизирания профил", "String", "PN Codes", "RAS API"),
    "Institutions": ("Institutional affiliations from ranks/degrees (no personal names)", "Институции по степени и длъжности (без лични имена)", "String", "Semicolon-delimited", "RAS API"),
    "Publication_ID": ("RAS publication record ID", "Идентификатор на публикацията в РАС", "Integer", "ID", "RAS API"),
    "Publication_Code": ("RAS publication type code", "Код на вида публикация в РАС", "String", "Code", "RAS API"),
    "Publication_Type": ("RAS publication type name", "Вид публикация в РАС", "Category", "Text", "RAS API"),
    "Year": ("Publication year", "Година на публикацията", "Integer", "YYYY", "RAS API"),
    "Title_Clean": ("Normalized publication title", "Нормализирано заглавие на публикацията", "String", "Text", "NACID RAS v2.1"),
    "ISSN_Clean": ("All extracted ISSNs before checksum filtering", "Всички извлечени ISSN преди проверка на контролна цифра", "String", "ISSN", "NACID RAS v2.1"),
    "ISSN_Valid": ("Checksum-validated ISSNs", "ISSN с валидна контролна цифра (модул 11)", "String", "ISSN", "NACID RAS v2.1"),
    "ISBN_Clean": ("All extracted ISBNs before checksum filtering", "Всички извлечени ISBN преди проверка на контролна цифра", "String", "ISBN", "NACID RAS v2.1"),
    "ISBN_Valid": ("Checksum-validated ISBN-10 / ISBN-13 codes", "ISBN-10 / ISBN-13 с валидна контролна цифра", "String", "ISBN", "NACID RAS v2.1"),
    "DOI_Clean": ("Extracted DOI identifiers", "Извлечени DOI идентификатори", "String", "DOI", "NACID RAS v2.1"),
    "Venue_Clean": ("Cleaned journal / proceedings name", "Изчистено име на списанието / сборника", "String", "Text", "NACID RAS v2.1"),
    "Publisher_Extracted": ("Extracted publisher name from edition text", "Извлечен издател от описанието на изданието", "String", "Text", "NACID RAS v2.1"),
    "Index_Claim_Clean": ("Normalized author-declared database indexing claim", "Нормализирано декларирано индексиране", "String", "Text", "NACID RAS v2.1"),
    "MNI_Indicator": ("Minimum National Requirements (MNI) indicator group", "Показател по МНИ", "String", "Text", "RAS MNI"),
    "MNI_Score": ("MNI points awarded in RAS", "Точки по МНИ в РАС", "Float", "Points", "RAS MNI"),
    "Corrections_Applied": ("Automated normalization fixes applied by v2.1 parser", "Приложени автоматични корекции от парсер v2.1", "String", "Semicolon-delimited", "NACID RAS Auditor"),
    "Audit_Flags": ("Metadata quality audit flags triggered on this record", "Флагове за качество на метаданните", "String", "Semicolon-delimited", "NACID RAS Auditor"),
    "Has_Any_Error": ("Binary indicator (1 = non-NRS audit flag present, 0 = clean)", "Бинарен индикатор (1 = наличие на флаг за грешка извън НРС, 0 = чист)", "Binary", "0/1", "NACID RAS Auditor"),
    "Research_Area": ("Professional field code", "Код на професионално направление", "String", "PN Code", "Audit Summary"),
    "Profiles_N": ("Unique anonymized profiles in area", "Брой уникални анонимизирани профили в направлението", "Integer", "Count", "Audit Summary"),
    "Publications_N": ("Total publications in area", "Общ брой публикации в направлението", "Integer", "Count", "Audit Summary"),
    "With_Valid_ISSN_N": ("Publications with at least one valid ISSN", "Публикации с поне един валиден ISSN", "Integer", "Count", "Audit Summary"),
    "With_Valid_ISBN_N": ("Publications with at least one valid ISBN", "Публикации с поне един валиден ISBN", "Integer", "Count", "Audit Summary"),
    "With_DOI_N": ("Publications with an extracted DOI", "Публикации с извлечен DOI", "Integer", "Count", "Audit Summary"),
    "Any_Error_N": ("Publications with at least one non-NRS metadata error flag", "Публикации с поне един флаг за грешка (извън НРС)", "Integer", "Count", "Audit Summary"),
    "Any_Error_Pct": ("Share of publications with non-NRS metadata error flags (%)", "Дял на публикациите с грешки в метаданните (%)", "Float", "%", "Audit Summary"),
    "Audit_Flag": ("Metadata quality audit flag name", "Наименование на одитния флаг", "String", "Enum", "Audit Summary"),
    "Count": ("Number of publications triggering the flag", "Брой публикации с този флаг", "Integer", "Count", "Audit Summary"),
    "Share_of_Publications_Pct": ("Percentage of total publications triggering the flag (%)", "Дял от всички публикации (%)", "Float", "%", "Audit Summary"),
}

EU_TD_BASE_CODEBOOK = {
    "NUTS_Level": ("Territorial NUTS tier (0=Country, 2=Region NUTS2, 3=Sub-region NUTS3)", "Териториално ниво по NUTS (0=Държава, 2=Район NUTS2, 3=Област NUTS3)", "Integer", "0/2/3", "EC / JRC UDP v2"),
    "Territory_ID": ("Official NUTS territorial code (e.g., BG, BG34, BG341)", "Официален NUTS код (напр. BG, BG34, BG341)", "String", "NUTS Code", "EC / JRC UDP v2"),
    "Territory_Name": ("Official territory name in EU Tourism Dashboard", "Официално име на територията в EU Tourism Dashboard", "String", "Text", "EC / JRC UDP v2"),
    "Year": ("Reference calendar year", "Отчетна календарна година", "Integer", "YYYY", "EC / JRC UDP v2"),
    "Pillar": ("EU Tourism Dashboard policy pillar (green / digital / socio_economic / descriptors)", "Стълб на политиката (Зелен / Дигитален / Социално-икономически / Основни дескриптори)", "Category", "Enum", "EC / JRC"),
    "Dataset_Code": ("Official EC/JRC dataset internalId", "Официален internalId код на индикатора в ЕК/JRC", "String", "Code", "EC / JRC GraphQL"),
    "Indicator_Name_EN": ("Official English indicator name", "Официално наименование на индикатора", "String", "Text", "EC / JRC GraphQL"),
    "Sub_Category": ("Additional dimension breakdown (if any, e.g., firm size or ecolabel type)", "Допълнителна разбивка (ако има, напр. размер на фирмата)", "String", "Text", "EC / JRC CSV"),
    "Unit": ("Official measurement unit", "Официална мерна единица", "String", "Unit", "EC / JRC CSV"),
    "Value": ("Verbatim official numeric value from EU Tourism Dashboard", "Оригинална официална числова стойност от EU Tourism Dashboard", "Float", "Native unit", "EC / JRC UDP v2"),
    "Value_Text": ("Categorical text value (for non-numeric indicators such as TOUR_TYPOLOGY)", "Категорийна текстова стойност (за нечислови индикатори като TOUR_TYPOLOGY)", "String", "Category", "EC / JRC UDP v2"),
}


NSI_CODEBOOK_META = {
    "Geo_Code": ("Official NSI / Eurostat NUTS or EKATTE territorial code", "Официален териториален код по НСИ / NUTS / ЕКАТТЕ", "String", "Code", "NSI Open Data"),
    "Geo_Name_BG": ("Official Bulgarian territory name from NSI codelist", "Официално име на територията на български (НСИ)", "String", "Text", "NSI codelists.csv"),
    "Geo_Name_EN": ("Official English territory name from NSI codelist", "Официално име на територията на английски (НСИ)", "String", "Text", "NSI codelists.csv"),
    "Geo_Level": ("Territorial tier (Country / NUTS1 / NUTS2 / NUTS3 / LAU)", "Териториално ниво (Country / NUTS1 / NUTS2 / NUTS3 / LAU)", "Category", "Enum", "Derived"),
    "Year": ("Reference calendar year", "Отчетна календарна година", "Integer", "YYYY", "NSI periods"),
    "Month": ("Calendar month (1-12, decoded from Roman numerals I-XII)", "Календарен месец (1-12, декодиран от римски I-XII)", "Integer", "1-12", "NSI periods"),
    "Time_Period": ("Standardized period (YYYY, YYYY-MM, or YYYY-Q#)", "Стандартизиран период (YYYY, YYYY-MM или YYYY-Q#)", "String", "Period", "NSI periods"),
    "Date": ("ISO date (YYYY-MM-01) for SPSS / plotting", "ISO дата (YYYY-MM-01) за SPSS и графики", "Date", "YYYY-MM-DD", "Derived"),
    "Establishments": ("Operating tourist accommodation establishments (10+ beds)", "Функционирали места за настаняване (с 10+ легла)", "Float", "Count", "NSI ID=1363 (3.5.2.5)"),
    "Bed_Places": ("Official bed-places in operating accommodations", "Легла във функциониралите места за настаняване", "Float", "Beds", "NSI ID=1363 (3.5.2.4)"),
    "Available_Bed_Nights": ("Total available bed-nights capacity", "Общо леглоденонощия в местата за настаняване", "Float", "Bed-nights", "NSI ID=1363 (3.5.2.6)"),
    "Arrivals_Total": ("Total guest arrivals (persons accommodated)", "Общо пренощували лица в местата за настаняване", "Float", "Persons", "NSI ID=1363 (3.5.2.1)"),
    "Arrivals_Domestic": ("Bulgarian resident guest arrivals", "Пренощували български граждани", "Float", "Persons", "NSI ID=1363 (3.5.2.1.1)"),
    "Arrivals_Foreign": ("Foreign guest arrivals", "Пренощували чужди граждани", "Float", "Persons", "NSI ID=1363 (3.5.2.1.2)"),
    "Nights_Total": ("Total nights spent in accommodation establishments", "Общо реализирани нощувки", "Float", "Nights", "NSI ID=1363 (3.5.2.2)"),
    "Nights_Domestic": ("Nights spent by Bulgarian residents", "Реализирани нощувки от български граждани", "Float", "Nights", "NSI ID=1363 (3.5.2.2.1)"),
    "Nights_Foreign": ("Nights spent by foreign guests", "Реализирани нощувки от чужди граждани", "Float", "Nights", "NSI ID=1363 (3.5.2.2.2)"),
    "Revenue_Total_BGN": ("Total revenue from nights spent in BGN (verbatim NSI)", "Общо приходи от нощувки в левове (оригинална стойност НСИ)", "Float", "BGN", "NSI ID=1363 (3.5.2.3)"),
    "Revenue_Domestic_BGN": ("Revenue from nights spent by Bulgarians in BGN", "Приходи от нощувки на български граждани (лв.)", "Float", "BGN", "NSI ID=1363 (3.5.2.3.1)"),
    "Revenue_Foreign_BGN": ("Revenue from nights spent by foreigners in BGN", "Приходи от нощувки на чужди граждани (лв.)", "Float", "BGN", "NSI ID=1363 (3.5.2.3.2)"),
    "Revenue_Total_EUR": ("Total revenue from nights spent in EUR (fixed peg 1.95583)", "Общо приходи от нощувки в евро (фиксиран курс 1.95583)", "Float", "EUR", "Converted from NSI BGN"),
    "Revenue_Domestic_EUR": ("Revenue from nights spent by Bulgarians in EUR", "Приходи от нощувки на българи в евро", "Float", "EUR", "Converted from NSI BGN"),
    "Revenue_Foreign_EUR": ("Revenue from nights spent by foreigners in EUR", "Приходи от нощувки на чужденци в евро", "Float", "EUR", "Converted from NSI BGN"),
    "Bed_Occupancy_Pct": ("Net bed-place occupancy rate: Nights_Total / Available_Bed_Nights * 100%", "Заетост на легловата база: Нощувки / Леглоденонощия * 100%", "Float", "%", "Derived from NSI ID=1363"),
    "ALOS_Total_Nights": ("Average Length of Stay (Nights_Total / Arrivals_Total)", "Среден престой ALOS (нощувки)", "Float", "Nights", "Derived from NSI ID=1363"),
    "ALOS_Foreign_Nights": ("Average Length of Stay for foreign tourists", "Среден престой на чужденците (нощувки)", "Float", "Nights", "Derived from NSI ID=1363"),
    "Foreign_Nights_Share_Pct": ("Share of foreign tourists in total nights spent (%)", "Дял на чужденците в общите нощувки (%)", "Float", "%", "Derived from NSI ID=1363"),
    "Rev_Per_Night_BGN": ("Average revenue per realized night in BGN", "Среден приход на реализирана нощувка (лв.)", "Float", "BGN / night", "Derived from NSI ID=1363"),
    "Rev_Per_Night_EUR": ("Average revenue per realized night in EUR", "Среден приход на реализирана нощувка (EUR)", "Float", "EUR / night", "Derived from NSI ID=1363"),
    "Rev_Per_Night_Foreign_EUR": ("Average revenue per foreign tourist night in EUR", "Среден приход на нощувка от чужденци (EUR)", "Float", "EUR / night", "Derived from NSI ID=1363"),
    "Data_Source_Scope": ("Official_Annual (NSI annual row) vs YTD_Monthly_Sum (ongoing partial year)", "Official_Annual (официален годишен ред на НСИ) или YTD_Monthly_Sum (текуща непълна година)", "Category", "Enum", "Audit"),
    "Months_Reported": ("Number of months reported in year (max 12)", "Брой отчетени месеци в годината (макс. 12)", "Integer", "Months", "Derived"),
    "Complete_Year": ("1 = full 12-month year; 0 = partial/ongoing year", "1 = пълна 12-месечна година; 0 = непълна година", "Binary", "0/1", "Derived"),
    "SCI_Summer_Pct": ("Summer Concentration Index: (Jun+Jul+Aug) / Annual Nights * 100%", "Индекс на лятна концентрация SCI_summer (%)", "Float", "%", "Minchev Seasonality Formula"),
    "SCI_Winter_Pct": ("Winter Concentration Index: (Dec+Jan+Feb) / Annual Nights * 100%", "Индекс на зимна концентрация SCI_winter (%)", "Float", "%", "Minchev Seasonality Formula"),
    "Peak_Month": ("Month number (1-12) with highest nights volume", "Пиков месец (1-12) по брой нощувки", "Integer", "1-12", "Derived"),
    "Peak_Month_Share_Pct": ("Share of peak month in annual nights (%)", "Дял на пиковия месец в годишните нощувки (%)", "Float", "%", "Derived"),
    "Peak_Monthly_Occupancy_Pct": ("Peak monthly bed-place occupancy rate in the year (%)", "Пикова месечна заетост на леглата през годината (%)", "Float", "%", "Derived"),
    "Beds_Aug_To_Jan_Ratio": ("Seasonal capacity amplitude: August Bed_Places / January Bed_Places", "Сезонна амплитуда на легловата база: Легла Август / Легла Януари", "Float", "Ratio (x)", "Derived"),
    "YoY_Nights_Pct": ("Year-over-year percentage change in total nights (%)", "Годишно изменение на нощувките (%)", "Float", "%", "Derived"),
    "YoY_Revenue_EUR_Pct": ("Year-over-year percentage change in accommodation revenue (%)", "Годишно изменение на приходите от нощувки (%)", "Float", "%", "Derived"),
    "Dataset_ID": ("Official NSI Open Data dataset identifier", "Официален идентификатор на набора в НСИ Отворени данни", "String", "ID", "NSI Open Data"),
    "Dataset_Title_BG": ("Official Bulgarian dataset title in NSI", "Официално заглавие на набора в НСИ", "String", "Text", "NSI Open Data"),
    "Dimension_Codes": ("Official NSI dimension code pairs (e.g., NACE=I | Ownership=Private)", "Официални кодове на измеренията от НСИ", "String", "Pipe-delimited", "NSI data.csv"),
    "Dimension_Labels_BG": ("Decoded Bulgarian dimension labels from NSI codelists", "Декодирани български етикети от кодовите списъци на НСИ", "String", "Pipe-delimited", "NSI codelists.csv"),
    "Dimension_Labels_EN": ("Decoded English dimension labels from NSI codelists", "Декодирани английски етикети от кодовите списъци на НСИ", "String", "Pipe-delimited", "NSI codelists.csv"),
    "Unit_Code": ("Official NSI unit code", "Код на мерната единица в НСИ", "String", "Code", "NSI Units"),
    "Unit_BG": ("Official Bulgarian unit name", "Наименование на мерната единица", "String", "Text", "NSI codelists.csv"),
    "Value": ("Verbatim official NSI statistical value", "Оригинална официална статистическа стойност от НСИ", "Float", "Native unit", "NSI Open Data"),
}


BUSINESS_CODEBOOK_META = {
    "Geo_Code": ("Official Eurostat geographic code (Country / NUTS 2 / NUTS 3 / City)", "Официален географски код в Евростат (Държава / NUTS 2 / NUTS 3 / Град)", "String", "Code", "Eurostat geo/cities"),
    "Geo_Name": ("Official territory / oblast / city name", "Име на територията / областта / града", "String", "Text", "catalog.json"),
    "Geo_Level": ("Territorial level (Country / NUTS2 / NUTS3 / City)", "Териториално ниво (Country / NUTS2 / NUTS3 / City)", "Category", "Enum", "Eurostat"),
    "Year": ("Reference calendar year", "Отчетна календарна година", "Integer", "YYYY", "Eurostat time"),
    "GDP_MIO_EUR": ("Gross domestic product at current market prices (million EUR)", "Брутен вътрешен продукт (БВП) по текущи цени (млн. EUR)", "Float", "Million EUR", "nama_10r_3gdp"),
    "GDP_EUR_Per_Capita": ("GDP per inhabitant at current market prices (EUR)", "БВП на глава от населението по текущи цени (EUR)", "Float", "EUR / capita", "nama_10r_3gdp"),
    "GDP_PPS_Per_Capita": ("GDP per inhabitant in Purchasing Power Standards (PPS, EU27=2020)", "БВП на глава от населението в стандарт на покупателна способност (PPS)", "Float", "PPS / capita", "nama_10r_3gdp"),
    "GDP_PPS_EU27_Index": ("GDP per inhabitant in PPS as percentage of EU-27 average (EU27=100)", "БВП на глава от населението в PPS като % от средното за ЕС-27 (ЕС-27=100)", "Float", "Index (EU27=100)", "nama_10r_3gdp"),
    "GVA_Total_MIO_EUR": ("Total Gross Value Added (GVA) at basic prices (million EUR)", "Обща брутна добавена стойност (БДС) по базисни цени (млн. EUR)", "Float", "Million EUR", "nama_10r_3gva"),
    "GVA_GI_Trade_Transp_Hosp_MIO_EUR": ("GVA in Trade, Transport, Accommodation & Food Service Activities (NACE G-I, million EUR)", "БДС в търговия, транспорт, хотелиерство и ресторантьорство (NACE G-I, млн. EUR)", "Float", "Million EUR", "nama_10r_3gva"),
    "GVA_BE_Industry_MIO_EUR": ("GVA in Industry except construction (NACE B-E, million EUR)", "БДС в индустрия без строителство (NACE B-E, млн. EUR)", "Float", "Million EUR", "nama_10r_3gva"),
    "GVA_F_Construction_MIO_EUR": ("GVA in Construction (NACE F, million EUR)", "БДС в строителство (NACE F, млн. EUR)", "Float", "Million EUR", "nama_10r_3gva"),
    "GVA_J_ICT_MIO_EUR": ("GVA in Information and Communication (NACE J, million EUR)", "БДС в информация и комуникации (NACE J, млн. EUR)", "Float", "Million EUR", "nama_10r_3gva"),
    "GVA_L_RealEstate_MIO_EUR": ("GVA in Real Estate Activities (NACE L, million EUR)", "БДС в операции с недвижими имоти (NACE L, млн. EUR)", "Float", "Million EUR", "nama_10r_3gva"),
    "GVA_GI_Share_Pct": ("Share of Trade, Transport, Accommodation & Food (G-I) in Total GVA (%)", "Дял на търговията, транспорта, хотелиерството и ресторантьорството (G-I) в общата БДС (%)", "Float", "%", "Derived from nama_10r_3gva"),
    "Employment_Total_Ths": ("Total regional employment (thousand persons)", "Общо заети лица в областта (хил. души)", "Float", "Thousand persons", "nama_10r_3empers"),
    "Employment_GI_Trade_Transp_Hosp_Ths": ("Employment in Trade, Transport, Accommodation & Food Service (NACE G-I, thousand persons)", "Заети в търговия, транспорт, хотелиерство и ресторантьорство (NACE G-I, хил. души)", "Float", "Thousand persons", "nama_10r_3empers"),
    "Employment_GI_Share_Pct": ("Share of NACE G-I in total regional employment (%)", "Дял на заетите в сектор G-I от общата заетост (%)", "Float", "%", "Derived from nama_10r_3empers"),
    "BD_Total_Active_Enterprises": ("Active enterprises in Total Business Economy (NACE B-S_X_O_S94)", "Активни предприятия общо в бизнес икономиката (NACE B-S_X_O_S94)", "Float", "Enterprises", "bd_hgnace_r"),
    "BD_Total_Enterprise_Births": ("Newly born enterprises in Total Business Economy", "Новосъздадени предприятия общо в бизнес икономиката", "Float", "Enterprises", "bd_hgnace_r"),
    "BD_Total_Enterprise_Deaths": ("Enterprise deaths in Total Business Economy", "Закрити предприятия общо в бизнес икономиката", "Float", "Enterprises", "bd_hgnace_r"),
    "BD_Total_HighGrowth_Enterprises": ("High-growth enterprises (10%+ employment growth) in Total Business Economy", "Бързорастящи предприятия в бизнес икономиката", "Float", "Enterprises", "bd_hgnace_r"),
    "BD_SectorI_Hosp_Active_Enterprises": ("Active enterprises in Accommodation & Food Service (NACE Sector I)", "Активни предприятия в Хотелиерство и ресторантьорство (Сектор I)", "Float", "Enterprises", "bd_hgnace_r"),
    "BD_SectorI_Hosp_Enterprise_Births": ("Newly born enterprises in Accommodation & Food Service (NACE Sector I)", "Новосъздадени предприятия в Хотелиерство и ресторантьорство (Сектор I)", "Float", "Enterprises", "bd_hgnace_r"),
    "BD_SectorI_Hosp_Enterprise_Deaths": ("Enterprise deaths in Accommodation & Food Service (NACE Sector I)", "Закрити предприятия в Хотелиерство и ресторантьорство (Сектор I)", "Float", "Enterprises", "bd_hgnace_r"),
    "BD_SectorI_Hosp_HighGrowth_Enterprises": ("High-growth enterprises in Accommodation & Food Service (NACE Sector I)", "Бързорастящи предприятия в Хотелиерство и ресторантьорство (Сектор I)", "Float", "Enterprises", "bd_hgnace_r"),
    "Dataset": ("Official Eurostat dataset code", "Официален код на масива в Евростат", "String", "Code", "Eurostat"),
    "NACE_Activity": ("NACE Rev. 2 economic sector code", "Код на икономическата дейност (NACE Rev. 2 / КИД)", "String", "Code", "Eurostat nace_r2"),
    "NACE_Label": ("Official Eurostat NACE Rev. 2 sector label", "Официално наименование на икономическия сектор в Евростат", "String", "Text", "Eurostat"),
    "Size_Class": ("Enterprise size class by number of employees", "Категория размер на предприятието по брой заети", "String", "Code", "Eurostat sizeclas"),
    "Size_Label": ("Official Eurostat size class description", "Официално описание на размера на предприятието", "String", "Text", "Eurostat"),
}


TOURISM_CODEBOOK_META = {
    "Geo_Code": ("Official Eurostat geographic code (Country / NUTS 2 / NUTS 3 / City)", "Официален географски код в Евростат (Държава / NUTS 2 / NUTS 3 / Град)", "String", "Code", "Eurostat geo/cities"),
    "Geo_Name": ("Standardized territory name", "Име на територията / областта / града", "String", "Text", "catalog.json"),
    "Geo_Level": ("Territorial hierarchy level (Country / NUTS2 / NUTS3 / City)", "Териториално ниво (Country / NUTS2 / NUTS3 / City)", "Category", "Enum", "Derived"),
    "Year": ("Calendar year", "Календарна година", "Integer", "YYYY", "Eurostat time"),
    "Month": ("Calendar month (1-12)", "Календарен месец (1-12)", "Integer", "1-12", "Eurostat time"),
    "Time_Period": ("Eurostat period (YYYY-MM or YYYY)", "Период в Евростат (YYYY-MM или YYYY)", "String", "Period", "Eurostat time"),
    "Date": ("ISO date (YYYY-MM-01) for time-series plotting", "ISO дата (YYYY-MM-01) за графики и SPSS", "Date", "YYYY-MM-DD", "Derived"),
    "Nights_Total": ("Total nights spent in all tourist accommodations (I551-I553)", "Общо нощувки във всички места за настаняване (I551-I553)", "Float", "Nights", "tour_occ_nim"),
    "Nights_Domestic": ("Nights spent by domestic residents (DOM)", "Нощувки на български / местни граждани (DOM)", "Float", "Nights", "tour_occ_nim"),
    "Nights_Foreign": ("Nights spent by non-residents / foreign tourists (FOR)", "Нощувки на чуждестранни туристи (FOR)", "Float", "Nights", "tour_occ_nim"),
    "Nights_Hotels_I551": ("Nights spent in hotels and similar accommodation (NACE I551)", "Нощувки в хотели и подобни места за настаняване (I551)", "Float", "Nights", "tour_occ_nim"),
    "Nights_ShortStay_I552": ("Nights spent in holiday and short-stay accommodation (I552)", "Нощувки в почивни и краткосрочни места за настаняване (I552)", "Float", "Nights", "tour_occ_nim"),
    "Nights_Camping_I553": ("Nights spent in camping grounds and RV parks (I553)", "Нощувки в къмпинги (I553)", "Float", "Nights", "tour_occ_nim"),
    "Arrivals_Total": ("Total guest arrivals (I551-I553)", "Общо пренощували лица / пристигания (I551-I553)", "Float", "Arrivals", "tour_occ_arm"),
    "Arrivals_Domestic": ("Domestic guest arrivals (DOM)", "Пренощували местни граждани (DOM)", "Float", "Arrivals", "tour_occ_arm"),
    "Arrivals_Foreign": ("Foreign guest arrivals (FOR)", "Пренощували чуждестранни граждани (FOR)", "Float", "Arrivals", "tour_occ_arm"),
    "Arrivals_Hotels_I551": ("Arrivals in hotels and similar accommodation (I551)", "Пренощували лица в хотели (I551)", "Float", "Arrivals", "tour_occ_arm"),
    "ALOS_Total_Nights": ("Average Length of Stay (Total Nights / Total Arrivals)", "Среден престой ALOS (Общо нощувки / Общо пристигания)", "Float", "Nights", "Derived"),
    "ALOS_Domestic_Nights": ("Average Length of Stay for domestic guests", "Среден престой на местни туристи (нощувки)", "Float", "Nights", "Derived"),
    "ALOS_Foreign_Nights": ("Average Length of Stay for foreign guests", "Среден престой на чуждестранни туристи (нощувки)", "Float", "Nights", "Derived"),
    "Foreign_Nights_Share_Pct": ("Share of foreign tourists in total nights spent (%)", "Дял на чужденците в общите нощувки (%)", "Float", "%", "Derived"),
    "Hotel_Bed_Occupancy_Pct": ("Net occupancy rate of bed-places in hotels I551 (%)", "Нетна заетост на леглата в хотели I551 (%)", "Float", "%", "tour_occ_mnor"),
    "Hotel_Bedroom_Occupancy_Pct": ("Net occupancy rate of bedrooms in hotels I551 (%)", "Нетна заетост на стаите в хотели I551 (%)", "Float", "%", "tour_occ_mnor"),
    "Platform_Nights_Monthly": ("Guest nights booked via online platforms — Airbnb, Booking, Expedia (monthly)", "Нощувки през онлайн платформи — Airbnb, Booking, Expedia (месечно)", "Float", "Nights", "tour_ce_omr / tour_ce_omn12"),
    "Platform_Nights_Domestic": ("Monthly platform guest nights by domestic residents", "Месечни платформени нощувки на местни граждани", "Float", "Nights", "tour_ce_omr"),
    "Platform_Nights_Foreign": ("Monthly platform guest nights by foreign residents", "Месечни платформени нощувки на чужденци", "Float", "Nights", "tour_ce_omr"),
    "Platform_Share_Of_Nights_Pct": ("Monthly ratio of online platform nights to official accommodation nights (%)", "Месечно съотношение платформени спрямо официални нощувки (%)", "Float", "%", "Derived Triangulation"),
    "Official_Nights_Total": ("Annual official nights spent across all accommodations (NUTS 2 / NUTS 3)", "Годишни официални нощувки общо (NUTS 2 / NUTS 3)", "Float", "Nights", "tour_occ_nin3 / tour_occ_nin2"),
    "Official_Nights_Domestic": ("Annual official domestic nights", "Годишни официални нощувки на българи / местни", "Float", "Nights", "tour_occ_nin3 / tour_occ_nin2"),
    "Official_Nights_Foreign": ("Annual official foreign nights", "Годишни официални нощувки на чужденци", "Float", "Nights", "tour_occ_nin3 / tour_occ_nin2"),
    "Official_Nights_Hotels_I551": ("Annual official nights in hotels I551", "Годишни официални нощувки в хотели I551", "Float", "Nights", "tour_occ_nin3 / tour_occ_nin2"),
    "Official_Nights_ShortStay_I552": ("Annual official nights in short-stay accommodations I552", "Годишни официални нощувки в краткосрочни места I552", "Float", "Nights", "tour_occ_nin3 / tour_occ_nin2"),
    "Official_Foreign_Share_Pct": ("Share of foreign nights in official regional statistics (%)", "Дял на чужденците в официалната регионална статистика (%)", "Float", "%", "Derived"),
    "Platform_Nights_Total": ("Annual guest-nights via online platforms (Airbnb, Booking, Expedia, Tripadvisor)", "Годишни нощувки на гости през онлайн платформи (Airbnb, Booking, Expedia)", "Float", "Guest nights", "tour_ce_oan3 / tour_ce_oarc"),
    "Platform_Listing_Nights_Total": ("Annual booked listing-nights via online platforms (selected cities)", "Годишни резервирани нощувки на имоти през платформи (избрани градове)", "Float", "Listing nights", "tour_ce_oarc"),
    "Platform_Stays_Total": ("Annual number of stays / bookings via online platforms (selected cities)", "Годишен брой престои / резервации през платформи (избрани градове)", "Float", "Stays", "tour_ce_oarc"),
    "Platform_Foreign_Share_Pct": ("Share of foreign guests in online platform nights (%)", "Дял на чужденците в платформените нощувки (%)", "Float", "%", "Derived"),
    "Platform_To_Official_Ratio_Pct": ("Triangulation ratio: Platform_Nights / Official_Nights * 100%", "Триангулация: Платформени / Официални нощувки (%)", "Float", "%", "Derived Triangulation"),
    "Platform_To_Hotels_Ratio_Pct": ("Triangulation ratio: Platform_Nights / Official_Hotel_Nights * 100%", "Триангулация: Платформени / Официални хотелски нощувки (%)", "Float", "%", "Derived Triangulation"),
    "Official_Establishments": ("Official count of tourist accommodation establishments (NUTS 2)", "Официален брой места за настаняване (NUTS 2)", "Float", "Count", "tour_cap_nuts2"),
    "Official_Bedrooms": ("Official count of bedrooms (NUTS 2)", "Официален брой стаи (NUTS 2)", "Float", "Rooms", "tour_cap_nuts2"),
    "Official_Bed_Places": ("Official count of bed-places (NUTS 2)", "Официален брой легла (NUTS 2)", "Float", "Beds", "tour_cap_nuts2"),
    "YoY_Official_Nights_Pct": ("Year-over-year percentage change in official regional nights (%)", "Годишно изменение на официалните нощувки (%)", "Float", "%", "Derived"),
    "YoY_Platform_Nights_Pct": ("Year-over-year percentage change in online platform nights (%)", "Годишно изменение на платформените нощувки (%)", "Float", "%", "Derived"),
    "Months_Reported": ("Number of months reported in calendar year (max 12)", "Брой отчетени месеци в годината (макс. 12)", "Integer", "Months", "Derived"),
    "Complete_Year": ("1 = full 12-month year; 0 = partial/ongoing year", "1 = пълна 12-месечна година; 0 = непълна година", "Binary", "0/1", "Derived"),
    "Annual_Nights": ("Total annual official nights from monthly panel", "Годишни официални нощувки (сума от месечния панел)", "Float", "Nights", "Derived"),
    "Summer_Nights_JJA": ("Peak summer nights (June + July + August)", "Летни нощувки (юни + юли + август)", "Float", "Nights", "Derived"),
    "Winter_Nights_DJF": ("Winter nights (December + January + February)", "Зимни нощувки (декември + януари + февруари)", "Float", "Nights", "Derived"),
    "SCI_Summer_Pct": ("Summer Concentration Index: (Jun+Jul+Aug) / Annual * 100%", "Индекс на лятна концентрация SCI_summer (%)", "Float", "%", "Minchev Seasonality Formula"),
    "SCI_Winter_Pct": ("Winter Concentration Index: (Dec+Jan+Feb) / Annual * 100%", "Индекс на зимна концентрация SCI_winter (%)", "Float", "%", "Minchev Seasonality Formula"),
    "Peak_Month": ("Month number (1-12) with highest nights volume", "Пиков месец (1-12) по нощувки", "Integer", "1-12", "Derived"),
    "Peak_Month_Share_Pct": ("Share of peak month in annual nights (%)", "Дял на пиковия месец в годишните нощувки (%)", "Float", "%", "Derived"),
    "Annual_Foreign_Share_Pct": ("Annual share of foreign nights (%)", "Годишен дял на чуждестранните нощувки (%)", "Float", "%", "Derived"),
    "Annual_ALOS_Nights": ("Annual Average Length of Stay (Annual Nights / Annual Arrivals)", "Годишен среден престой ALOS (нощувки)", "Float", "Nights", "Derived"),
    "Avg_Hotel_Bed_Occupancy_Pct": ("Mean monthly net bed-place occupancy in hotels (%)", "Средногодишна нетна заетост на леглата в хотели (%)", "Float", "%", "Derived"),
    "Peak_Hotel_Bed_Occupancy_Pct": ("Peak monthly net bed-place occupancy in hotels (%)", "Пикова месечна нетна заетост на леглата в хотели (%)", "Float", "%", "Derived"),
    "Avg_Hotel_Bedroom_Occupancy_Pct": ("Mean monthly net bedroom occupancy in hotels (%)", "Средногодишна нетна заетост на стаите в хотели (%)", "Float", "%", "Derived"),
    "Annual_Platform_Nights": ("Annual sum of monthly online platform nights", "Годишен обем на платформените нощувки (от месечния панел)", "Float", "Nights", "Derived"),
    "Platform_SCI_Summer_Pct": ("Summer Concentration Index for online platforms (JJA %)", "Индекс на лятна концентрация SCI_summer за онлайн платформи (%)", "Float", "%", "Minchev Seasonality Formula"),
    "Platform_SCI_Winter_Pct": ("Winter Concentration Index for online platforms (DJF %)", "Индекс на зимна концентрация SCI_winter за онлайн платформи (%)", "Float", "%", "Minchev Seasonality Formula"),
    "YoY_Annual_Nights_Pct": ("Year-over-year percentage change in complete-year annual nights (%)", "Годишен темп на изменение на нощувките (%)", "Float", "%", "Derived"),
}


AVIATION_CODEBOOK_META = {
    "Airport_Code": ("Official Eurostat reporting airport code (e.g. BG_LBBG, BG_LBWN)", "Официален код на летището в Евростат (напр. BG_LBBG, BG_LBWN)", "String", "Code", "Eurostat rep_airp"),
    "Airport_Name": ("Standardized airport name", "Стандартизирано име на летището", "String", "Text", "airports.json"),
    "Country_Code": ("ISO-2 country code", "Двубуквен код на държавата", "String", "ISO-2", "Eurostat"),
    "Year": ("Calendar year", "Календарна година", "Integer", "YYYY", "Eurostat time"),
    "Month": ("Calendar month (1-12)", "Календарен месец (1-12)", "Integer", "1-12", "Eurostat time"),
    "Time_Period": ("Eurostat monthly period (YYYY-MM)", "Месечен период (YYYY-MM)", "String", "YYYY-MM", "Eurostat time"),
    "Date": ("First day of month ISO date (YYYY-MM-01) for time-series plotting", "Дата на месеца (YYYY-MM-01) за графики и SPSS", "Date", "YYYY-MM-DD", "Derived"),
    "Passengers_Total": ("Total passengers carried — arrivals + departures (PAS_CRD, airline=TOTAL)", "Общо превозени пътници (пристигащи + заминаващи, PAS_CRD)", "Float", "Passengers", "avia_tf_apal"),
    "Transit_Passengers": ("Direct transit passengers (PAS_TRS, airline=TOTAL)", "Директни транзитни пътници (PAS_TRS)", "Float", "Passengers", "avia_tf_apal"),
    "Commercial_Flights": ("Commercial air transport movements (CACM, airline=TOTAL)", "Търговски полети — излитания и кацания (CACM)", "Float", "Movements", "avia_tf_apal"),
    "Total_Movements": ("Total aircraft movements including non-commercial (ACM, airline=TOTAL)", "Всички движения на въздухоплавателни средства (ACM)", "Float", "Movements", "avia_tf_apal"),
    "Cargo_Tons": ("Freight and mail loaded and unloaded in tonnes (FRM_LD_NLD, airline=TOTAL)", "Натоварен и разтоварен товар и поща в тонове (FRM_LD_NLD)", "Float", "Tonnes", "avia_tf_apal"),
    "Passengers_EU_Carrier": ("Passengers carried by EU-licensed air carriers (LIC_EU)", "Пътници с авиопревозвачи, лицензирани в ЕС (LIC_EU)", "Float", "Passengers", "avia_tf_apal"),
    "Passengers_NonEU_Carrier": ("Passengers carried by non-EU air carriers (LIC_NEU)", "Пътници с авиопревозвачи извън ЕС (LIC_NEU)", "Float", "Passengers", "avia_tf_apal"),
    "Passengers_Unknown_Carrier": ("Passengers with unspecified carrier licence (UNK)", "Пътници с неуточнен лиценз на превозвача (UNK)", "Float", "Passengers", "avia_tf_apal"),
    "Flights_EU_Carrier": ("Commercial flights operated by EU-licensed carriers (CACM, LIC_EU)", "Търговски полети на превозвачи от ЕС (LIC_EU)", "Float", "Movements", "avia_tf_apal"),
    "Flights_NonEU_Carrier": ("Commercial flights operated by non-EU carriers (CACM, LIC_NEU)", "Търговски полети на превозвачи извън ЕС (LIC_NEU)", "Float", "Movements", "avia_tf_apal"),
    "Cargo_EU_Carrier_Tons": ("Freight and mail carried by EU-licensed carriers (tonnes)", "Карго с превозвачи от ЕС (тонове)", "Float", "Tonnes", "avia_tf_apal"),
    "Cargo_NonEU_Carrier_Tons": ("Freight and mail carried by non-EU carriers (tonnes)", "Карго с превозвачи извън ЕС (тонове)", "Float", "Tonnes", "avia_tf_apal"),
    "Passengers_Scheduled": ("Scheduled air transport passengers (schedule=SCHED)", "Пътници по редовни линии (SCHED)", "Float", "Passengers", "avia_paoa"),
    "Passengers_Charter": ("Non-scheduled / charter air transport passengers (schedule=NSCHED)", "Пътници по чартърни полети (NSCHED)", "Float", "Passengers", "avia_paoa"),
    "Passengers_Domestic": ("National / domestic passengers (tra_cov=NAT)", "Вътрешни пътници (NAT)", "Float", "Passengers", "avia_paoa"),
    "Passengers_IntraEU": ("International Intra-EU27 passengers (INTL_IEU27_2020)", "Международни пътници в рамките на ЕС (Intra-EU)", "Float", "Passengers", "avia_paoa"),
    "Passengers_ExtraEU": ("International Extra-EU27 passengers (INTL_XEU27_2020)", "Международни пътници извън ЕС (Extra-EU)", "Float", "Passengers", "avia_paoa"),
    "Share_NonEU_Carrier_Pct": ("Share of non-EU licensed carriers in monthly passengers (%)", "Дял на авиопревозвачите извън ЕС (%)", "Float", "%", "Derived"),
    "Share_Charter_Pct": ("Share of charter (non-scheduled) passengers (%)", "Дял на чартърните пътници (%)", "Float", "%", "Derived"),
    "Share_ExtraEU_Pct": ("Share of Extra-EU international passengers (%)", "Дял на пътниците извън ЕС (%)", "Float", "%", "Derived"),
    "Months_Reported": ("Number of months with reported passenger totals in the year (max 12)", "Брой отчетени месеци за годината (макс. 12)", "Integer", "Months", "Derived"),
    "Complete_Year": ("1 if all 12 months are reported; 0 for partial/ongoing year", "1 при пълна 12-месечна година; 0 при непълна година", "Binary", "0/1", "Derived"),
    "Annual_Passengers": ("Sum of monthly Passengers_Total for the calendar year", "Годишен брой превозени пътници", "Float", "Passengers", "Derived"),
    "Summer_Passengers_JJA": ("Peak summer passenger volume (June + July + August)", "Летен пътникопоток (юни + юли + август)", "Float", "Passengers", "Derived"),
    "Winter_Passengers_DJF": ("Winter passenger volume (December + January + February)", "Зимен пътникопоток (декември + януари + февруари)", "Float", "Passengers", "Derived"),
    "SCI_Summer_Pct": ("Summer Concentration Index: (Jun+Jul+Aug) / Annual * 100% (full years only)", "Индекс на лятна концентрация SCI_summer = (VI+VII+VIII) / Годишен * 100%", "Float", "%", "Minchev Seasonality Formula"),
    "SCI_Winter_Pct": ("Winter Concentration Index: (Dec+Jan+Feb) / Annual * 100% (full years only)", "Индекс на зимна концентрация SCI_winter = (XII+I+II) / Годишен * 100%", "Float", "%", "Minchev Seasonality Formula"),
    "Peak_Month": ("Month number (1-12) with highest passenger traffic", "Пиков месец (1-12) с най-голям пътникопоток", "Integer", "1-12", "Derived"),
    "Peak_Month_Passengers": ("Passenger volume in the peak month", "Пътници в пиковия месец", "Float", "Passengers", "Derived"),
    "Peak_Month_Share_Pct": ("Share of the single peak month in annual passenger volume (%)", "Дял на пиковия месец в годишния трафик (%)", "Float", "%", "Derived"),
    "Annual_Commercial_Flights": ("Annual commercial aircraft movements (CACM)", "Годишен брой търговски полети (CACM)", "Float", "Movements", "Derived"),
    "Annual_Total_Movements": ("Annual total aircraft movements (ACM)", "Годишен брой всички движения (ACM)", "Float", "Movements", "Derived"),
    "Annual_Cargo_Tons": ("Annual air freight and mail volume (tonnes)", "Годишно въздушно карго и поща (тонове)", "Float", "Tonnes", "Derived"),
    "YoY_Passengers_Pct": ("Year-over-year percentage change in annual passengers (complete consecutive years)", "Годишен темп на изменение на пътниците (%)", "Float", "%", "Derived"),
    "NonEU_Carrier_Share_Pct": ("Annual share of non-EU carriers among classified EU+Non-EU passengers (%)", "Годишен дял на превозвачи извън ЕС (%)", "Float", "%", "Derived"),
    "Charter_Share_Pct": ("Annual share of charter passengers among Scheduled+Charter (%)", "Годишен дял на чартърните пътници (%)", "Float", "%", "Derived"),
    "ExtraEU_Share_Pct": ("Annual share of Extra-EU passengers among Intra-EU+Extra-EU (%)", "Годишен дял на пазарите извън ЕС (%)", "Float", "%", "Derived"),
}


class ScientificExporter:
    """Exports the complete ScienceExtreme + ReviewExtreme empirical package."""

    def _compute_allowed_columns(
        self,
        all_keys: List[str],
        selected_fields: Optional[List[str]],
        review_extreme_enabled: bool = False,
    ) -> List[str]:
        """Keep only mandatory system cols + selected fields + active classifiers + ReviewExtreme aggregates."""
        if not selected_fields:
            preferred = list(CODEBOOK_META.keys())
            return [c for c in preferred if c in all_keys] + [c for c in all_keys if c not in preferred]

        allowed: Set[str] = set(MANDATORY_SYSTEM_COLS) | set(selected_fields)
        if "Overall_Rating_Raw" in allowed:
            allowed.add("Overall_Rating_Norm_10")
        if "ADR_EUR" in allowed:
            allowed.add("Checkin_Date")
            allowed.add("Checkout_Date")

        classifier_cols = {
            "Staffless_Hits", "Human_Desk_Hits", "Reception_Model",
            "Urban_Hits", "Vacation_Hits", "SR_Index", "Operational_Model",
        }
        review_agg_set = set(PROPERTY_REVIEW_AGG_COLS)

        for k in all_keys:
            if k in classifier_cols or k.startswith("Custom_Hits_") or k.startswith("Custom_Match_"):
                allowed.add(k)
            if review_extreme_enabled and k in review_agg_set:
                allowed.add(k)

        preferred = list(CODEBOOK_META.keys())
        ordered = [c for c in preferred if c in all_keys and c in allowed]
        extra = [c for c in all_keys if c in allowed and c not in ordered]
        return ordered + extra

    def export_package(
        self,
        records: List[Dict[str, Any]],
        output_dir: Path,
        run_meta: Dict[str, Any],
        selected_fields: Optional[List[str]] = None,
        anonymize: bool = False,
        anon_prefix: str = "OBJ_",
        export_xlsx: bool = True,
        export_csv: bool = True,
        language: str = "en",
        include_ground_truth: bool = True,
        reviews_by_url: Optional[Dict[str, List[Dict[str, Any]]]] = None,
        review_extreme_enabled: bool = False,
        platform_slug: str = "",
    ) -> Dict[str, Optional[Path]]:
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        anon_key_rows = []
        public_rows = []
        url_to_record_id: Dict[str, str] = {}
        pad_width = max(3, len(str(max(1, len(records)))))

        for idx, rec in enumerate(records, start=1):
            rec_copy = {k: v for k, v in rec.items() if not k.startswith("_")}
            rec_id = f"{anon_prefix}{idx:0{pad_width}d}"
            rec_copy["Record_ID"] = rec_id
            orig_url = str(rec_copy.get("Property_URL") or "").split("?")[0]
            if orig_url:
                url_to_record_id[orig_url] = rec_id

            if anonymize:
                anon_key_rows.append({
                    "Record_ID": rec_id,
                    "Destination_Query": rec_copy.get("Destination_Query"),
                    "Original_Property_Name": rec_copy.get("Property_Name"),
                    "Original_Property_URL": rec_copy.get("Property_URL"),
                })
                rec_copy["Property_Name"] = rec_id
                rec_copy["Property_URL"] = "[ANONYMIZED]"

            public_rows.append(rec_copy)

        # Build relational ReviewExtreme_Reviews rows with exact Record_ID & anonymization consistency
        raw_reviews_map = reviews_by_url or {}
        reviews_map: Dict[str, List[Dict[str, Any]]] = {}
        for k_url, k_revs in raw_reviews_map.items():
            full_k = str(k_url or "").strip()
            base_k = full_k.split("?")[0]
            if full_k:
                reviews_map.setdefault(full_k, []).extend(k_revs)
            if base_k and base_k != full_k:
                reviews_map.setdefault(base_k, []).extend(k_revs)

        has_reviews_module = bool(review_extreme_enabled or any(reviews_map.values()))
        public_review_rows: List[Dict[str, Any]] = []
        if has_reviews_module:
            flat_reviews = []
            for rec in records:
                full_url = str(rec.get("Property_URL") or "").strip()
                orig_url = full_url.split("?")[0]
                rec_id = url_to_record_id.get(orig_url, "")
                matched_revs = reviews_map.get(full_url) if full_url in reviews_map else reviews_map.get(orig_url, [])
                for rv in matched_revs:
                    flat_reviews.append((rec_id, rec, rv))

            rev_pad = max(5, len(str(max(1, len(flat_reviews)))))
            for r_idx, (rec_id, prop_rec, rv) in enumerate(flat_reviews, start=1):
                rv_copy = dict(rv)
                rv_copy["Record_ID"] = rec_id
                rv_copy["Review_ID"] = f"REV_{r_idx:0{rev_pad}d}"
                if not rv_copy.get("Property_Name"):
                    rv_copy["Property_Name"] = prop_rec.get("Property_Name")
                if anonymize:
                    rv_copy["Property_Name"] = rec_id
                    rv_copy["Property_URL"] = "[ANONYMIZED]"
                public_review_rows.append({c: rv_copy.get(c) for c in REVIEW_EXPORT_COLUMNS})

        all_keys = list(dict.fromkeys(k for r in public_rows for k in r.keys()))
        ordered_cols = self._compute_allowed_columns(
            all_keys,
            selected_fields,
            review_extreme_enabled=has_reviews_module,
        )

        df = pd.DataFrame(public_rows, columns=ordered_cols)
        df_reviews = pd.DataFrame(public_review_rows, columns=REVIEW_EXPORT_COLUMNS) if has_reviews_module else None

        out_files: Dict[str, Optional[Path]] = {
            "xlsx": None,
            "csv": None,
            "reviews_csv": None,
            "anonymization_key": None,
            "methodology": None,
        }

        slug_clean = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in (platform_slug or "").strip().lower()).strip("_")
        suffix = f"_{slug_clean}" if slug_clean else ""

        if export_csv:
            csv_path = output_dir / f"Dataset_Unified{suffix}.csv"
            df.to_csv(csv_path, index=False, encoding="utf-8-sig")
            out_files["csv"] = csv_path

            if has_reviews_module and df_reviews is not None:
                rev_csv_path = output_dir / f"ReviewExtreme_Reviews{suffix}.csv"
                df_reviews.to_csv(rev_csv_path, index=False, encoding="utf-8-sig")
                out_files["reviews_csv"] = rev_csv_path

        if anonymize and anon_key_rows:
            key_path = output_dir / f"Anonymization_Key{suffix}_CONFIDENTIAL.xlsx"
            wb_key = openpyxl.Workbook()
            ws_key = wb_key.active
            ws_key.title = "Anonymization_Key"
            headers = list(anon_key_rows[0].keys())
            ws_key.append(headers)
            for row in anon_key_rows:
                append_literal_row(ws_key, [row[h] for h in headers])
            _style_sheet(ws_key)
            wb_key.save(key_path)
            out_files["anonymization_key"] = key_path

        if export_xlsx:
            xlsx_path = output_dir / f"Dataset_Unified{suffix}.xlsx"
            wb = openpyxl.Workbook()

            # Sheet 1: Data (Supply-Side + ReviewExtreme Managerial Aggregates)
            ws_data = wb.active
            ws_data.title = "Data"
            ws_data.append(ordered_cols)
            for _, row in df.iterrows():
                append_literal_row(ws_data, [row[c] for c in ordered_cols])
            _style_sheet(ws_data)

            # Sheet 2: ReviewExtreme_Reviews (Demand-Side Guest Text Reviews & Hotel Replies)
            if has_reviews_module and df_reviews is not None:
                ws_rev = wb.create_sheet("ReviewExtreme_Reviews")
                ws_rev.append(REVIEW_EXPORT_COLUMNS)
                for _, row in df_reviews.iterrows():
                    append_literal_row(ws_rev, [row[c] for c in REVIEW_EXPORT_COLUMNS])
                _style_sheet(ws_rev, header_fill=REV_HEADER_FILL)

            # Sheet 3: Ground_Truth_Audit_5pct (Dynamic columns matching active dataset)
            if include_ground_truth:
                ws_gt = wb.create_sheet("Ground_Truth_Audit_5pct")
                n_total = len(records)
                sample_size = min(n_total, max(50, math.ceil(n_total * 0.05))) if n_total > 0 else 0
                rng = random.Random(42)
                sample_indices = sorted(rng.sample(range(n_total), sample_size)) if sample_size > 0 else []

                gt_headers = ["Record_ID", "Destination_Query", "Property_Name", "Property_URL"]
                for opt_col in ("Overall_Rating_Norm_10", "ADR_EUR", "Reception_Model"):
                    if opt_col in ordered_cols:
                        gt_headers.append(opt_col)
                gt_headers.extend(["Manual_Verified_OK_1_or_0", "Auditor_Notes"])

                verify_col_idx = gt_headers.index("Manual_Verified_OK_1_or_0") + 1
                verify_col_letter = get_column_letter(verify_col_idx)
                last_row = 3 + max(1, sample_size)

                ws_gt.append(["ScienceExtreme Ground-Truth Verification Audit (5% Subsample, target >99% accuracy)"])
                ws_gt["A1"].font = BOLD_FONT
                ws_gt.append([
                    "Empirical Parser Accuracy (%):",
                    f'=IF(COUNTA({verify_col_letter}4:{verify_col_letter}{last_row})=0, "Pending audit", ROUND(AVERAGE({verify_col_letter}4:{verify_col_letter}{last_row})*100, 2))'
                ])
                ws_gt["A2"].font = BOLD_FONT
                ws_gt["B2"].font = BOLD_FONT

                ws_gt.append(gt_headers)
                for idx in sample_indices:
                    r = public_rows[idx]
                    rec_id = f"{anon_prefix}{idx + 1:0{pad_width}d}"
                    row_out = []
                    for col in gt_headers:
                        if col == "Record_ID":
                            row_out.append(rec_id)
                        elif col in ("Manual_Verified_OK_1_or_0", "Auditor_Notes"):
                            row_out.append(None)
                        else:
                            row_out.append(r.get(col))
                    append_literal_row(ws_gt, row_out)
                _style_sheet(ws_gt, freeze_cell="A4", header_row=3)

            # Sheet 4: Codebook
            ws_cb = wb.create_sheet("Codebook")
            ws_cb.append(["Variable_Name", "Description_EN", "Description_BG", "Data_Type", "Unit_Scale", "Technical_Source"])
            for col in ordered_cols:
                meta = CODEBOOK_META.get(
                    col,
                    (f"Custom classifier variable ({col})", f"Потребителска класификаторна променлива ({col})", "Auto", "Custom", "Custom RegEx")
                )
                ws_cb.append([col, meta[0], meta[1], meta[2], meta[3], meta[4]])
            if has_reviews_module:
                for rcol in REVIEW_EXPORT_COLUMNS:
                    if rcol in REVIEW_CODEBOOK_META:
                        rmeta = REVIEW_CODEBOOK_META[rcol]
                        ws_cb.append([f"ReviewExtreme.{rcol}", rmeta[0], rmeta[1], rmeta[2], rmeta[3], rmeta[4]])
            _style_sheet(ws_cb)

            # Sheet 5: Audit_Log
            ws_log = wb.create_sheet("Audit_Log")
            ws_log.append(["Audit_Parameter", "Value"])
            for k, v in run_meta.items():
                append_literal_row(ws_log, [str(k), str(v)])
            ws_log.append(["Legal_Compliance_EU", "Article 3 of Directive (EU) 2019/790 (Scientific Text and Data Mining Exception)"])
            ws_log.append(["Privacy_Compliance_GDPR", "GDPR Art. 5(1)(c) Data Minimization - Guest names never collected; PII stripped at parser level"])
            ws_log.append(["Methodological_Framework", "Boegershausen et al. (2022); Han & Anderson (2021); Landers et al. (2016); Krotov et al. (2020)"])
            _style_sheet(ws_log)

            wb.save(xlsx_path)
            out_files["xlsx"] = xlsx_path

        meth_path = output_dir / f"Methodology_Summary{suffix}.txt"
        meth_path.write_text(self._render_methodology_summary(run_meta, language=language), encoding="utf-8")
        out_files["methodology"] = meth_path

        return out_files

    def _render_methodology_summary(self, meta: Dict[str, Any], language: str = "en") -> str:
        ver = meta.get("Software_Version", "1.3.3")
        google = meta.get("Platform") == "Google Maps"
        history_bg = "от достъпната секция Google Reviews (без потвърден пълен обхват или фиксиран период)" if google else "за период до 36 месеца"
        history_en = "from the available Google Reviews view (no verified completeness or fixed date cutoff)" if google else "covering up to a 36-month retention window"
        persistent = "persistent" in str(meta.get("Browser_Session_Mode", "")).lower()
        context_bg = "в отделен постоянен браузърен профил (възможни cookies и кеш; входът не е удостоверен от програмата)" if persistent else "в изолиран Clean-Room браузърен контекст без предварително съхранени cookies и кеш"
        context_en = "in a dedicated persistent browser profile (cookies and cache may be retained; sign-in not verified by the software)" if persistent else "in isolated Clean-Room browser contexts without pre-existing cookies or cache"
        legal_bg = "при заявена научна цел; правното основание и разрешеният обхват се оценяват отделно" if google else "в съответствие с чл. 3 от Директива (ЕС) 2019/790 (TDM за научни изследвания)"
        legal_en = "with declared research purpose; legal basis and permitted scope require independent assessment" if google else "compliance with Article 3 of Directive (EU) 2019/790 (scientific TDM exception)"
        if language.lower().startswith("bg"):
            return f"""ПРОТОКОЛ ЗА АВТОМАТИЗИРАНО ИЗВЛИЧАНЕ НА УЕБ ДАННИ (ScienceExtreme v{ver} + ReviewExtreme)
========================================================================
Платформа източник: {meta.get('Platform')}
Времеви прозорец (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Режим на гео-обхват (Geo Scope): {meta.get('Geo_Scope_Mode', 'strict')} (Строго изключване: {meta.get('Geo_Filter_Enforced', True)})
Отфилтрирани обекти извън обхват (Excluded_Out_Of_Scope_Count): {meta.get('Excluded_Out_Of_Scope_Count', 0)}
Общо открити в обхват уникални URL адреси: {meta.get('Total_Discovered_URLs')}
Общо извлечени обекти — Направление 1 (N): {meta.get('Total_Extracted_Records')}
Успешни (OK / PARTIAL): {meta.get('Status_OK_Count')} / {meta.get('Status_Partial_Count')}
Останали грешки след автоматичен Retry (EXTRACTION_ERROR): {meta.get('Status_Error_Count')}
Модул ReviewExtreme — Направление 2 (Клиентски отзиви): {meta.get('ReviewExtreme_Enabled', False)}
Извлечени отзиви (ReviewExtreme_Total_Reviews): {meta.get('ReviewExtreme_Total_Reviews', 0)} (с текст: {meta.get('ReviewExtreme_Reviews_With_Text', 0)}, отговори от мениджмънта: {meta.get('ReviewExtreme_Hotel_Replies', 0)})
Маркирани чужди гео-редиректи (FOREIGN_REDIRECT): {meta.get('Geo_Foreign_Redirects')}
Маркирани за проверка на радиуса (RADIUS_CHECK): {meta.get('Geo_Radius_Checks')}
Времеви параметри / Дати: {meta.get('Checkin_Checkout', 'N/A')}
Фиксирана валута / език: {meta.get('Currency')} / {meta.get('Site_Language')}
Диапазон на паузите (Jitter): {meta.get('Jitter_Min_Sec')} - {meta.get('Jitter_Max_Sec')} сек.
Режим на браузърна сесия: {meta.get('Browser_Session_Mode', 'Clean-Room Isolated Context (No Cookies)')}
Анонимизация: {meta.get('Anonymized')}

МЕТОДОЛОГИЧНО ОПИСАНИЕ (ГОТОВО ЗА СЕКЦИЯ „МЕТОДОЛОГИЯ“):
Емпиричните данни са събрани чрез двупосочната архитектура на отворения научен софтуер ScienceExtreme v{ver} (Python / Playwright), съчетаваща Направление 1 (структурирани системни и продуктови характеристики на местата за настаняване) и Направление 2 — модул ReviewExtreme (релационно свързани текстови клиентски отзиви {history_bg} и официални отговори на хотелския мениджмънт). Протоколът следва трифазната рамка за валидност на Boegershausen et al. (2022), Han & Anderson (2021), Landers et al. (2016) и Krotov et al. (2020) {context_bg}, с четиристепенен географски контрол, рандомизирани паузи и програмно изключване на лични имена на гости и контактни данни (GDPR чл. 5(1)(c)) {legal_bg}.

ЛИТЕРАТУРА (APA 7):
- Boegershausen, J., Datta, H., Borah, A., & Stephen, A. T. (2022). Fields of gold: Scraping web data for marketing insights. Journal of Marketing, 86(5), 1-20. https://doi.org/10.1177/00222429221100750
- Han, S., & Anderson, C. K. (2021). Web scraping for hospitality research: Overview, opportunities, and implications. Cornell Hospitality Quarterly, 62(1), 89-104. https://doi.org/10.1177/1938965520973587
- Krotov, V., Johnson, L., & Silva, L. (2020). Tutorial: Legality and ethics of web scraping. Communications of the Association for Information Systems, 47(1), 539-563. https://doi.org/10.17705/1CAIS.04724
- Landers, R. N., Brusso, R. C., Cavanaugh, K. J., & Collmus, A. B. (2016). A primer on theory-driven web scraping. Psychological Methods, 21(4), 475-492. https://doi.org/10.1037/met0000081
"""
        return f"""AUTOMATED WEB DATA EXTRACTION PROTOCOL (ScienceExtreme v{ver} + ReviewExtreme)
========================================================================
Source Platform: {meta.get('Platform')}
Collection Window (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Geographic Scope Mode: {meta.get('Geo_Scope_Mode', 'strict')} (Strict Exclusion: {meta.get('Geo_Filter_Enforced', True)})
Excluded Out-of-Scope Properties: {meta.get('Excluded_Out_Of_Scope_Count', 0)}
Unique In-Scope Discovered URLs: {meta.get('Total_Discovered_URLs')}
Total Extracted Properties — Track 1 (N): {meta.get('Total_Extracted_Records')}
Complete / Partial Records: {meta.get('Status_OK_Count')} / {meta.get('Status_Partial_Count')}
Remaining Extraction Errors After Auto-Retry: {meta.get('Status_Error_Count')}
ReviewExtreme Module — Track 2 (Guest Reviews): {meta.get('ReviewExtreme_Enabled', False)}
Extracted Reviews (ReviewExtreme_Total_Reviews): {meta.get('ReviewExtreme_Total_Reviews', 0)} (with text: {meta.get('ReviewExtreme_Reviews_With_Text', 0)}, hotel replies: {meta.get('ReviewExtreme_Hotel_Replies', 0)})
Flagged Foreign Geo-Redirects (FOREIGN_REDIRECT): {meta.get('Geo_Foreign_Redirects')}
Flagged Radius Checks (RADIUS_CHECK): {meta.get('Geo_Radius_Checks')}
Date Window: {meta.get('Checkin_Checkout', 'N/A')}
Fixed Currency / Interface Language: {meta.get('Currency')} / {meta.get('Site_Language')}
Rate-Limiting Jitter: {meta.get('Jitter_Min_Sec')} - {meta.get('Jitter_Max_Sec')} sec
Browser Session Mode: {meta.get('Browser_Session_Mode', 'Clean-Room Isolated Context (No Cookies)')}
Anonymization Enabled: {meta.get('Anonymized')}

READY-TO-ADAPT METHODOLOGY STATEMENT:
Empirical data were harvested using the dual-track architecture of ScienceExtreme v{ver} (Python / Playwright), integrating Track 1 (structured platform supply-side property attributes) and Track 2 — the ReviewExtreme module (relationally linked guest textual reviews {history_en} and official hotel management responses). Extraction adhered to the three-stage validity framework of Boegershausen et al. (2022), Han and Anderson (2021), Landers et al. (2016), and Krotov et al. (2020) {context_en}, with four-tier geographic scope enforcement, randomized rate-limiting delays, GDPR Art. 5(1)(c) exclusion of guest names and PII, and {legal_en}.

REFERENCES (APA 7):
- Boegershausen, J., Datta, H., Borah, A., & Stephen, A. T. (2022). Fields of gold: Scraping web data for marketing insights. Journal of Marketing, 86(5), 1-20. https://doi.org/10.1177/00222429221100750
- Han, S., & Anderson, C. K. (2021). Web scraping for hospitality research: Overview, opportunities, and implications. Cornell Hospitality Quarterly, 62(1), 89-104. https://doi.org/10.1177/1938965520973587
- Krotov, V., Johnson, L., & Silva, L. (2020). Tutorial: Legality and ethics of web scraping. Communications of the Association for Information Systems, 47(1), 539-563. https://doi.org/10.17705/1CAIS.04724
- Landers, R. N., Brusso, R. C., Cavanaugh, K. J., & Collmus, A. B. (2016). A primer on theory-driven web scraping. Psychological Methods, 21(4), 475-492. https://doi.org/10.1037/met0000081
"""


    def export_aviation_package(
        self,
        df_monthly: pd.DataFrame,
        df_annual: pd.DataFrame,
        df_long: pd.DataFrame,
        output_dir: Path,
        run_meta: Dict[str, Any],
        export_xlsx: bool = True,
        export_csv: bool = True,
        language: str = "bg",
        platform_slug: str = "eurostat_aviation",
    ) -> Dict[str, Optional[Path]]:
        """Export Eurostat Aviation scientific package (5-sheet XLSX + UTF-8-SIG CSVs + Methodology)."""
        output_dir.mkdir(parents=True, exist_ok=True)
        out_files: Dict[str, Optional[Path]] = {
            "xlsx": None,
            "csv": None,
            "annual_csv": None,
            "long_csv": None,
            "methodology": None,
        }

        if export_csv:
            m_csv = output_dir / "Eurostat_Monthly_Panel.csv"
            a_csv = output_dir / "Eurostat_Annual_Seasonality_SCI.csv"
            l_csv = output_dir / "Eurostat_Long_Raw.csv"
            df_monthly.to_csv(m_csv, index=False, encoding="utf-8-sig")
            df_annual.to_csv(a_csv, index=False, encoding="utf-8-sig")
            df_long.to_csv(l_csv, index=False, encoding="utf-8-sig")
            out_files["csv"] = m_csv
            out_files["annual_csv"] = a_csv
            out_files["long_csv"] = l_csv

        if export_xlsx:
            xlsx_path = output_dir / f"Dataset_Unified_{platform_slug}.xlsx"
            wb = openpyxl.Workbook()
            ws_monthly = wb.active
            ws_monthly.title = "Monthly_Panel"
            self._write_df_to_sheet(ws_monthly, df_monthly)

            ws_annual = wb.create_sheet("Annual_Seasonality_SCI")
            self._write_df_to_sheet(ws_annual, df_annual)

            ws_long = wb.create_sheet("Long_Raw_Eurostat")
            self._write_df_to_sheet(ws_long, df_long)

            ws_cb = wb.create_sheet("Codebook")
            cb_rows = []
            seen_cb = set()
            for sheet_lbl, frame in (
                ("Monthly_Panel", df_monthly),
                ("Annual_Seasonality_SCI", df_annual),
            ):
                for col in frame.columns:
                    if col in seen_cb:
                        continue
                    seen_cb.add(col)
                    en_d, bg_d, dtype, unit, src = AVIATION_CODEBOOK_META.get(
                        col, (col, col, "String", "-", "Eurostat API")
                    )
                    cb_rows.append({
                        "Sheet": sheet_lbl,
                        "Variable_Name": col,
                        "Description_EN": en_d,
                        "Description_BG": bg_d,
                        "Data_Type": dtype,
                        "Scale_or_Unit": unit,
                        "Source": src,
                    })
            if not cb_rows:
                for col, (en_d, bg_d, dtype, unit, src) in AVIATION_CODEBOOK_META.items():
                    cb_rows.append({
                        "Sheet": "Monthly_Panel / Annual_Seasonality_SCI",
                        "Variable_Name": col,
                        "Description_EN": en_d,
                        "Description_BG": bg_d,
                        "Data_Type": dtype,
                        "Scale_or_Unit": unit,
                        "Source": src,
                    })
            self._write_df_to_sheet(ws_cb, pd.DataFrame(cb_rows))

            ws_audit = wb.create_sheet("Audit_Log")
            audit_rows = [{"Audit_Parameter": k, "Value": str(v)} for k, v in run_meta.items()]
            self._write_df_to_sheet(ws_audit, pd.DataFrame(audit_rows))

            wb.save(xlsx_path)
            out_files["xlsx"] = xlsx_path

        meth_path = output_dir / f"Methodology_Summary_{platform_slug}.txt"
        meth_path.write_text(
            self._render_aviation_methodology(run_meta, language=language),
            encoding="utf-8",
        )
        out_files["methodology"] = meth_path
        return out_files

    def _write_df_to_sheet(self, ws, df: pd.DataFrame) -> None:
        header_fill = PatternFill(start_color="0E2F44", end_color="0E2F44", fill_type="solid")
        header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        cell_font = Font(name="Calibri", size=10)
        thin = Side(border_style="thin", color="D0D7DE")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)

        cols = list(df.columns)
        if not cols:
            ws.cell(row=1, column=1, value="No records retrieved.")
            return

        for c_idx, col_name in enumerate(cols, start=1):
            cell = ws.cell(row=1, column=c_idx, value=col_name)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border

        for r_idx, row in enumerate(df.itertuples(index=False, name=None), start=2):
            for c_idx, val in enumerate(row, start=1):
                cell = ws.cell(row=r_idx, column=c_idx)
                set_cell_literal(cell, val)
                cell.font = cell_font
                cell.border = border

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{max(1, len(df) + 1)}"
        for c_idx, col_name in enumerate(cols, start=1):
            sample_lens = [len(str(col_name))] + [
                len(str(v)) for v in df[col_name].head(40).tolist() if pd.notna(v)
            ]
            width = min(42, max(12, max(sample_lens) + 3))
            ws.column_dimensions[get_column_letter(c_idx)].width = width

    def _render_aviation_methodology(self, meta: Dict[str, Any], language: str = "bg") -> str:
        ver = meta.get("Software_Version", "2.1.0")
        if language.lower().startswith("bg"):
            return f"""ПРОТОКОЛ ЗА АВТОМАТИЗИРАНО ИЗВЛИЧАНЕ НА АВИАЦИОННИ ДАННИ ОТ ЕВРОСТАТ (ScienceExtreme v{ver})
========================================================================================
Източник: Официален REST API на Евростат (Dissemination Statistics API v1.0, JSON-stat 2.0)
Извлечени масиви: {meta.get('Datasets_Fetched')}
Времеви обхват: {meta.get('Period_Range')}
Изследвани летища: {meta.get('Airports_Resolved')}
Времеви печат на извличането (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Месечни панелни наблюдения (Monthly_Panel): {meta.get('Monthly_Panel_Rows')}
Годишни записи за сезонност (Annual_Seasonality_SCI): {meta.get('Annual_SCI_Rows')}
Сурови нормализирани наблюдения (Long_Raw_Eurostat): {meta.get('Long_Raw_Rows')}
Последна актуализация в Евростат: {meta.get('Eurostat_Last_Updated')}

ФОРМУЛИ ЗА СЕЗОННА КОНЦЕНТРАЦИЯ:
- SCI_summer = (Пътници_Юни + Пътници_Юли + Пътници_Август) / Годишни_Пътници * 100%
- SCI_winter = (Пътници_Декември + Пътници_Януари + Пътници_Февруари) / Годишни_Пътници * 100%
(Индексите се изчисляват единствено за пълни 12-месечни календарни години, за да се избегне изкривяване при текуща непълна година; всички агрегации по пътници, полети и карго използват строго airline=TOTAL без двойно броене.)

ЦИТИРАНЕ НА ИЗТОЧНИЦИТЕ (APA 7):
- Eurostat. (2026). Air transport measurement by reporting airport and airline licence [Dataset avia_tf_apal]. https://doi.org/10.2908/avia_tf_apal
- Eurostat. (2026). Air passenger transport by reporting airport [Dataset avia_paoa]. https://doi.org/10.2908/avia_paoa
"""
        return f"""AUTOMATED EUROSTAT AVIATION DATA EXTRACTION PROTOCOL (ScienceExtreme v{ver})
========================================================================================
Source: Official Eurostat Dissemination Statistics REST API v1.0 (JSON-stat 2.0)
Datasets Fetched: {meta.get('Datasets_Fetched')}
Period Range: {meta.get('Period_Range')}
Resolved Airports: {meta.get('Airports_Resolved')}
Retrieval Window (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Monthly Panel Rows: {meta.get('Monthly_Panel_Rows')}
Annual Seasonality SCI Rows: {meta.get('Annual_SCI_Rows')}
Long Normalized Rows: {meta.get('Long_Raw_Rows')}
Eurostat Last Updated: {meta.get('Eurostat_Last_Updated')}

SEASONALITY CONCENTRATION FORMULAS:
- SCI_summer = (Passengers_Jun + Passengers_Jul + Passengers_Aug) / Annual_Passengers * 100%
- SCI_winter = (Passengers_Dec + Passengers_Jan + Passengers_Feb) / Annual_Passengers * 100%
(Computed strictly for complete 12-month calendar years; total metrics strictly filter airline=TOTAL to prevent double-counting.)

DATA CITATIONS (APA 7):
- Eurostat. (2026). Air transport measurement by reporting airport and airline licence [Dataset avia_tf_apal]. https://doi.org/10.2908/avia_tf_apal
- Eurostat. (2026). Air passenger transport by reporting airport [Dataset avia_paoa]. https://doi.org/10.2908/avia_paoa
"""


    def export_ntr_package(
        self,
        df_main: pd.DataFrame,
        df_mun: pd.DataFrame,
        df_type_star: pd.DataFrame,
        output_dir: Path,
        run_meta: Dict[str, Any],
        export_xlsx: bool = True,
        export_csv: bool = True,
        language: str = "bg",
        platform_slug: str = "ntr_bulgaria",
    ) -> Dict[str, Optional[Path]]:
        """Export National Tourism Register (НТР) 5-sheet XLSX + 3 UTF-8-SIG CSVs + Methodology."""
        output_dir.mkdir(parents=True, exist_ok=True)
        out_files: Dict[str, Optional[Path]] = {
            "xlsx": None,
            "csv": None,
            "mun_csv": None,
            "type_star_csv": None,
            "methodology": None,
        }

        if export_csv:
            c1 = output_dir / "NTR_Accommodations.csv"
            c2 = output_dir / "NTR_Summary_By_Municipality.csv"
            c3 = output_dir / "NTR_Summary_By_Type_Star.csv"
            df_main.to_csv(c1, index=False, encoding="utf-8-sig")
            df_mun.to_csv(c2, index=False, encoding="utf-8-sig")
            df_type_star.to_csv(c3, index=False, encoding="utf-8-sig")
            out_files["csv"] = c1
            out_files["mun_csv"] = c2
            out_files["type_star_csv"] = c3

        if export_xlsx:
            xlsx_path = output_dir / f"Dataset_Unified_{platform_slug}.xlsx"
            wb = openpyxl.Workbook()

            ws_main = wb.active
            ws_main.title = "NTR_Accommodations"
            self._write_df_to_sheet(ws_main, df_main)

            ws_mun = wb.create_sheet("Summary_By_Municipality")
            self._write_df_to_sheet(ws_mun, df_mun)

            ws_ts = wb.create_sheet("Summary_By_Type_Star")
            self._write_df_to_sheet(ws_ts, df_type_star)

            ws_cb = wb.create_sheet("Codebook")
            cb_rows = []
            seen_cb = set()
            for sheet_lbl, frame in (
                ("NTR_Accommodations", df_main),
                ("Summary_By_Municipality", df_mun),
                ("Summary_By_Type_Star", df_type_star),
            ):
                for col in frame.columns:
                    if col in seen_cb:
                        continue
                    seen_cb.add(col)
                    en_d, bg_d, dtype, unit, src = NTR_CODEBOOK_META.get(
                        col, (col, col, "String", "-", "NTR Official Registry")
                    )
                    cb_rows.append({
                        "Sheet": sheet_lbl,
                        "Variable_Name": col,
                        "Description_EN": en_d,
                        "Description_BG": bg_d,
                        "Data_Type": dtype,
                        "Scale_or_Unit": unit,
                        "Source": src,
                    })
            self._write_df_to_sheet(ws_cb, pd.DataFrame(cb_rows))

            ws_audit = wb.create_sheet("Audit_Log")
            audit_rows = [{"Audit_Parameter": k, "Value": str(v)} for k, v in run_meta.items()]
            self._write_df_to_sheet(ws_audit, pd.DataFrame(audit_rows))

            wb.save(xlsx_path)
            out_files["xlsx"] = xlsx_path

        meth_path = output_dir / f"Methodology_Summary_{platform_slug}.txt"
        meth_path.write_text(self._render_ntr_methodology(run_meta, language=language), encoding="utf-8")
        out_files["methodology"] = meth_path
        return out_files

    def _render_ntr_methodology(self, meta: Dict[str, Any], language: str = "bg") -> str:
        ver = meta.get("Software_Version", "2.1.0")
        if language.lower().startswith("bg"):
            return f"""ПРОТОКОЛ ЗА АВТОМАТИЗИРАНО ИЗВЛИЧАНЕ ОТ НАЦИОНАЛНИЯ ТУРИСТИЧЕСКИ РЕГИСТЪР (ScienceExtreme v{ver})
========================================================================================================
Официален източник: Национален туристически регистър (НТР) — Министерство на туризма на Република България
Регистър: Места за настаняване с валидна категоризация / регистрация (vRegistarMNValid1)
Времеви печат на извличането (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Обхват / Заявки: {meta.get('Scope_Queries')}
Приложени филтри: {meta.get('Filters_Applied')}
Извлечени подробни картони (detail.xsp): {meta.get('Details_Enriched')} (успешни: {meta.get('Details_Enriched_Count')})
Анонимизация на физически лица (GDPR): {meta.get('Anonymize_Natural_Persons')}
Включени публични контакти (GDPR): {meta.get('Contacts_Included')}
Общ брой извлечени места за настаняване (N): {meta.get('Total_Records')}
Общ брой официални стаи: {meta.get('Total_Rooms')}
Общ брой официални легла: {meta.get('Total_Beds')}
Обхванати общини: {meta.get('Municipalities_Count')}

МЕТОДОЛОГИЧНО ОПИСАНИЕ:
Официалните данни за генералната съвкупност на категоризираните и регистрирани места за настаняване са извлечени директно от публичния JSON интерфейс на Националния туристически регистър (ntr.tourism.government.bg) чрез ScienceExtreme v{ver}, без ръчно преписване и с автоматична верификация на уникалните системни идентификатори (UNID). При активирано обогатяване на подробния картон (detail.xsp) се извличат данни за собственик, стопанисващ, ЕИК, УИК, времетраене на работата, териториално разположение и бинарен индикатор за пряко управление спрямо отдаване под наем/оператор (Owner_Equals_Operator), позволяващ емпиричен анализ на агентската динамика и триангулация с ОТА платформите (Booking.com / Google Maps).

ЦИТИРАНЕ НА ИЗТОЧНИКА (APA 7):
- Министерство на туризма на Република България. (2026). Национален туристически регистър — Места за настаняване с валидна категоризация / регистрация [Публичен регистър]. https://ntr.tourism.government.bg/CategoryzationAll.nsf/mn.xsp
"""
        return f"""AUTOMATED EXTRACTION PROTOCOL — BULGARIAN NATIONAL TOURISM REGISTER (ScienceExtreme v{ver})
========================================================================================================
Official Source: National Tourism Register (NTR) — Ministry of Tourism of the Republic of Bulgaria
Registry View: Active Categorized & Registered Accommodations (vRegistarMNValid1)
Retrieval Window (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Scope Queries: {meta.get('Scope_Queries')}
Applied Filters: {meta.get('Filters_Applied')}
Detail Cards Enriched (detail.xsp): {meta.get('Details_Enriched')} (count: {meta.get('Details_Enriched_Count')})
Natural Persons Anonymized (GDPR): {meta.get('Anonymize_Natural_Persons')}
Public Contacts Included (GDPR): {meta.get('Contacts_Included')}
Total Extracted Accommodations (N): {meta.get('Total_Records')}
Total Official Rooms: {meta.get('Total_Rooms')}
Total Official Beds: {meta.get('Total_Beds')}
Municipalities Covered: {meta.get('Municipalities_Count')}

METHODOLOGY STATEMENT:
Official statutory supply-side census data on active categorized and registered accommodation establishments were retrieved directly from the public JSON API of the National Tourism Register of Bulgaria (ntr.tourism.government.bg) using ScienceExtreme v{ver}, eliminating manual transcription error and deduplicating records by Domino UNID. When detail-card enrichment is enabled, legal owner, operator, EIK, UIK, seasonality, territorial classification, and the derived Owner_Equals_Operator principal-agent indicator are appended to support empirical triangulation with OTA platforms (Booking.com / Google Maps).

SOURCE CITATION (APA 7):
- Ministry of Tourism of the Republic of Bulgaria. (2026). National Tourism Register — Active Categorized and Registered Accommodations [Public register]. https://ntr.tourism.government.bg/CategoryzationAll.nsf/mn.xsp
"""


    def export_tourism_package(
        self,
        df_monthly: pd.DataFrame,
        df_regional: pd.DataFrame,
        df_sci: pd.DataFrame,
        df_long: pd.DataFrame,
        output_dir: Path,
        run_meta: Dict[str, Any],
        export_xlsx: bool = True,
        export_csv: bool = True,
        language: str = "bg",
        platform_slug: str = "eurostat_tourism",
    ) -> Dict[str, Optional[Path]]:
        """Export Eurostat Tourism 6-sheet XLSX + 3 UTF-8-SIG CSVs + Methodology."""
        output_dir.mkdir(parents=True, exist_ok=True)
        out_files: Dict[str, Optional[Path]] = {
            "xlsx": None,
            "csv": None,
            "regional_csv": None,
            "sci_csv": None,
            "methodology": None,
        }

        if export_csv:
            c1 = output_dir / "Eurostat_Tourism_Monthly_Panel.csv"
            c2 = output_dir / "Eurostat_Tourism_Regional_Annual.csv"
            c3 = output_dir / "Eurostat_Tourism_Seasonality_SCI.csv"
            df_monthly.to_csv(c1, index=False, encoding="utf-8-sig")
            df_regional.to_csv(c2, index=False, encoding="utf-8-sig")
            df_sci.to_csv(c3, index=False, encoding="utf-8-sig")
            out_files["csv"] = c1
            out_files["regional_csv"] = c2
            out_files["sci_csv"] = c3

        if export_xlsx:
            xlsx_path = output_dir / f"Dataset_Unified_{platform_slug}.xlsx"
            wb = openpyxl.Workbook()

            ws_m = wb.active
            ws_m.title = "Monthly_Tourism_Panel"
            self._write_df_to_sheet(ws_m, df_monthly)

            ws_r = wb.create_sheet("Regional_Annual_Panel")
            self._write_df_to_sheet(ws_r, df_regional)

            ws_s = wb.create_sheet("Annual_Seasonality_SCI")
            self._write_df_to_sheet(ws_s, df_sci)

            ws_l = wb.create_sheet("Long_Raw_Eurostat")
            self._write_df_to_sheet(ws_l, df_long)

            ws_cb = wb.create_sheet("Codebook")
            cb_rows = []
            seen_cb = set()
            for sheet_lbl, frame in (
                ("Monthly_Tourism_Panel", df_monthly),
                ("Regional_Annual_Panel", df_regional),
                ("Annual_Seasonality_SCI", df_sci),
            ):
                for col in frame.columns:
                    if col in seen_cb:
                        continue
                    seen_cb.add(col)
                    en_d, bg_d, dtype, unit, src = TOURISM_CODEBOOK_META.get(
                        col, (col, col, "String", "-", "Eurostat Tourism API")
                    )
                    cb_rows.append({
                        "Sheet": sheet_lbl,
                        "Variable_Name": col,
                        "Description_EN": en_d,
                        "Description_BG": bg_d,
                        "Data_Type": dtype,
                        "Scale_or_Unit": unit,
                        "Source": src,
                    })
            if not cb_rows:
                for col, (en_d, bg_d, dtype, unit, src) in TOURISM_CODEBOOK_META.items():
                    cb_rows.append({
                        "Sheet": "Tourism Panels",
                        "Variable_Name": col,
                        "Description_EN": en_d,
                        "Description_BG": bg_d,
                        "Data_Type": dtype,
                        "Scale_or_Unit": unit,
                        "Source": src,
                    })
            self._write_df_to_sheet(ws_cb, pd.DataFrame(cb_rows))

            ws_audit = wb.create_sheet("Audit_Log")
            audit_rows = [{"Audit_Parameter": k, "Value": str(v)} for k, v in run_meta.items()]
            self._write_df_to_sheet(ws_audit, pd.DataFrame(audit_rows))

            wb.save(xlsx_path)
            out_files["xlsx"] = xlsx_path

        meth_path = output_dir / f"Methodology_Summary_{platform_slug}.txt"
        meth_path.write_text(self._render_tourism_methodology(run_meta, language=language), encoding="utf-8")
        out_files["methodology"] = meth_path
        return out_files

    def _render_tourism_methodology(self, meta: Dict[str, Any], language: str = "bg") -> str:
        ver = meta.get("Software_Version", "2.1.0")
        if language.lower().startswith("bg"):
            return f"""ПРОТОКОЛ ЗА АВТОМАТИЗИРАНО ИЗВЛИЧАНЕ НА ТУРИСТИЧЕСКИ ДАННИ ОТ ЕВРОСТАТ (ScienceExtreme v{ver})
====================================================================================================
Източник: Официален REST API на Евростат (Dissemination Statistics API v1.0, JSON-stat 2.0)
Извлечени масиви: {meta.get('Datasets_Fetched')}
Времеви обхват: {meta.get('Period_Range')}
Обхванати територии (Държави / NUTS 2 / NUTS 3 / Градове): {meta.get('Geos_Resolved')}
Времеви печат на извличането (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Месечен панел (Monthly_Tourism_Panel): {meta.get('Monthly_Rows')} реда
Регионален годишен панел (Regional_Annual_Panel): {meta.get('Regional_Rows')} реда
Годишна сезонност и заетост (Annual_Seasonality_SCI): {meta.get('Annual_SCI_Rows')} реда
Сурови наблюдения (Long_Raw_Eurostat): {meta.get('Long_Raw_Rows')} реда
Последна актуализация в Евростат: {meta.get('Eurostat_Last_Updated')}

НАУЧНИ ИНДЕКСИ И ТРИАНГУЛАЦИЯ:
- ALOS (Среден престой) = Общо нощувки / Общо пренощували лица (tour_occ_nim / tour_occ_arm)
- SCI_summer = (Нощувки VI+VII+VIII) / Годишни нощувки * 100%; SCI_winter = (Нощувки XII+I+II) / Годишни нощувки * 100%
- Триангулация „Официална статистика vs. Онлайн платформи (Airbnb, Booking, Expedia)“ по области (NUTS 3):
  Platform_To_Official_Ratio_Pct = tour_ce_oan3 / tour_occ_nin3 * 100%

ЦИТИРАНЕ (APA 7):
- Eurostat. (2026). Tourism statistics: Nights spent, arrivals, net occupancy rates and short-stay accommodation offered via online collaborative economy platforms [Datasets tour_occ_nim, tour_occ_arm, tour_occ_mnor, tour_occ_nin3, tour_occ_nin2, tour_cap_nuts2, tour_ce_oan3, tour_ce_oarc, tour_ce_omr, tour_ce_omn12]. European Commission.
"""
        return f"""AUTOMATED EUROSTAT TOURISM DATA EXTRACTION PROTOCOL (ScienceExtreme v{ver})
====================================================================================================
Source: Official Eurostat Dissemination Statistics REST API v1.0 (JSON-stat 2.0)
Datasets Fetched: {meta.get('Datasets_Fetched')}
Period Range: {meta.get('Period_Range')}
Resolved Territories (Country / NUTS 2 / NUTS 3 / Cities): {meta.get('Geos_Resolved')}
Retrieval Window (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Monthly Panel Rows: {meta.get('Monthly_Rows')}
Regional Annual Panel Rows: {meta.get('Regional_Rows')}
Annual Seasonality SCI Rows: {meta.get('Annual_SCI_Rows')}
Long Normalized Rows: {meta.get('Long_Raw_Rows')}
Eurostat Last Updated: {meta.get('Eurostat_Last_Updated')}

DERIVED SCIENTIFIC INDICATORS:
- ALOS (Average Length of Stay) = Nights_Total / Arrivals_Total
- SCI_summer = (Nights Jun+Jul+Aug) / Annual_Nights * 100%; SCI_winter = (Nights Dec+Jan+Feb) / Annual_Nights * 100%
- Official vs. Online Platform Triangulation (NUTS 3): Platform_To_Official_Ratio_Pct = tour_ce_oan3 / tour_occ_nin3 * 100%
"""


    def export_business_package(
        self,
        df_macro: pd.DataFrame,
        df_bd_detail: pd.DataFrame,
        df_cities: pd.DataFrame,
        df_long: pd.DataFrame,
        dynamic_meta: Dict[str, Dict[str, str]],
        output_dir: Path,
        run_meta: Dict[str, Any],
        export_xlsx: bool = True,
        export_csv: bool = True,
        language: str = "bg",
        platform_slug: str = "eurostat_business",
    ) -> Dict[str, Optional[Path]]:
        """Export Eurostat Business & Cities 6-sheet XLSX + 3 UTF-8-SIG CSVs + Methodology."""
        output_dir.mkdir(parents=True, exist_ok=True)
        out_files: Dict[str, Optional[Path]] = {
            "xlsx": None,
            "csv": None,
            "bd_csv": None,
            "cities_csv": None,
            "methodology": None,
        }

        if export_csv:
            c1 = output_dir / "Eurostat_NUTS3_Macro_Business.csv"
            c2 = output_dir / "Eurostat_Business_Demography_Detail.csv"
            c3 = output_dir / "Eurostat_Cities_Urban_Panel.csv"
            df_macro.to_csv(c1, index=False, encoding="utf-8-sig")
            df_bd_detail.to_csv(c2, index=False, encoding="utf-8-sig")
            df_cities.to_csv(c3, index=False, encoding="utf-8-sig")
            out_files["csv"] = c1
            out_files["bd_csv"] = c2
            out_files["cities_csv"] = c3

        if export_xlsx:
            xlsx_path = output_dir / f"Dataset_Unified_{platform_slug}.xlsx"
            wb = openpyxl.Workbook()

            ws_m = wb.active
            ws_m.title = "NUTS3_Macro_Business_Panel"
            self._write_df_to_sheet(ws_m, df_macro)

            ws_bd = wb.create_sheet("Business_Demography_Detail")
            self._write_df_to_sheet(ws_bd, df_bd_detail)

            ws_c = wb.create_sheet("Cities_Urban_Panel")
            self._write_df_to_sheet(ws_c, df_cities)

            ws_l = wb.create_sheet("Long_Raw_Eurostat")
            self._write_df_to_sheet(ws_l, df_long)

            ws_cb = wb.create_sheet("Codebook")
            cb_rows = []
            seen_cb = set()
            for sheet_lbl, frame in (
                ("NUTS3_Macro_Business_Panel", df_macro),
                ("Business_Demography_Detail", df_bd_detail),
                ("Cities_Urban_Panel", df_cities),
            ):
                for col in frame.columns:
                    key = (sheet_lbl, col)
                    if key in seen_cb:
                        continue
                    seen_cb.add(key)
                    if col in BUSINESS_CODEBOOK_META:
                        en_d, bg_d, dtype, unit, src = BUSINESS_CODEBOOK_META[col]
                    elif col in dynamic_meta:
                        dm = dynamic_meta[col]
                        en_d = dm.get("label_en") or col
                        bg_d = f"Официален индикатор на Евростат ({dm.get('dataset', '')}: {en_d})"
                        dtype = "Float"
                        unit = dm.get("dimension", "Eurostat")
                        src = dm.get("dataset", "Eurostat API")
                    else:
                        en_d, bg_d, dtype, unit, src = (col, col, "Float", "-", "Eurostat API")
                    cb_rows.append({
                        "Sheet": sheet_lbl,
                        "Variable_Name": col,
                        "Description_EN": en_d,
                        "Description_BG": bg_d,
                        "Data_Type": dtype,
                        "Scale_or_Unit": unit,
                        "Source": src,
                    })
            if not cb_rows:
                for col, (en_d, bg_d, dtype, unit, src) in BUSINESS_CODEBOOK_META.items():
                    cb_rows.append({
                        "Sheet": "Business & Cities Panels",
                        "Variable_Name": col,
                        "Description_EN": en_d,
                        "Description_BG": bg_d,
                        "Data_Type": dtype,
                        "Scale_or_Unit": unit,
                        "Source": src,
                    })
            self._write_df_to_sheet(ws_cb, pd.DataFrame(cb_rows))

            ws_audit = wb.create_sheet("Audit_Log")
            audit_rows = [{"Audit_Parameter": k, "Value": str(v)} for k, v in run_meta.items()]
            self._write_df_to_sheet(ws_audit, pd.DataFrame(audit_rows))

            wb.save(xlsx_path)
            out_files["xlsx"] = xlsx_path

        meth_path = output_dir / f"Methodology_Summary_{platform_slug}.txt"
        meth_path.write_text(self._render_business_methodology(run_meta, language=language), encoding="utf-8")
        out_files["methodology"] = meth_path
        return out_files

    def _render_business_methodology(self, meta: Dict[str, Any], language: str = "bg") -> str:
        ver = meta.get("Software_Version", "2.1.0")
        if language.lower().startswith("bg"):
            return f"""ПРОТОКОЛ ЗА АВТОМАТИЗИРАНО ИЗВЛИЧАНЕ НА БИЗНЕС И ГРАДСКИ ДАННИ ОТ ЕВРОСТАТ (ScienceExtreme v{ver})
=========================================================================================================
Източник: Официален REST API на Евростат (Dissemination Statistics API v1.0, JSON-stat 2.0)
Извлечени масиви: {meta.get('Datasets_Fetched')}
Времеви обхват: {meta.get('Period_Range')}
Обхванати територии (Държави / NUTS 3 области / Градове): {meta.get('Geos_Resolved')}
Времеви печат на извличането (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Макроикономика и бизнес (NUTS3_Macro_Business_Panel): {meta.get('Macro_Rows')} реда
Бизнес демография детайли (Business_Demography_Detail): {meta.get('BD_Detail_Rows')} реда
Градска статистика (Cities_Urban_Panel): {meta.get('Cities_Rows')} реда
Сурови наблюдения (Long_Raw_Eurostat): {meta.get('Long_Raw_Rows')} реда
Последна актуализация в Евростат: {meta.get('Eurostat_Last_Updated')}

ПРИНЦИП НА АВТЕНТИЧНОСТ:
Всички числови стойности в пакета са извлечени директно от официалните бази на Евростат без импутация или оценки. Всеки код на индикатор (indic_sbs / indic_ur / unit) е документиран в лист Codebook с точния си официален етикет от Евростат, а суровите наблюдения са налични 1 към 1 в Long_Raw_Eurostat.

ЦИТИРАНЕ (APA 7):
- Eurostat. (2026). Regional business demography, regional economic accounts (NUTS 3) and City Statistics [Datasets bd_hgnace_r, bd_size_r, nama_10r_3gdp, nama_10r_3gva, nama_10r_3empers, urb_cecfi, urb_clma, urb_ctour, urb_cpop1]. European Commission.
"""
        return f"""AUTOMATED EUROSTAT BUSINESS & CITIES DATA EXTRACTION PROTOCOL (ScienceExtreme v{ver})
=========================================================================================================
Source: Official Eurostat Dissemination Statistics REST API v1.0 (JSON-stat 2.0)
Datasets Fetched: {meta.get('Datasets_Fetched')}
Period Range: {meta.get('Period_Range')}
Resolved Territories (Countries / NUTS 3 / Cities): {meta.get('Geos_Resolved')}
Retrieval Window (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Macro & Business Panel Rows: {meta.get('Macro_Rows')}
Business Demography Detail Rows: {meta.get('BD_Detail_Rows')}
City Statistics Rows: {meta.get('Cities_Rows')}
Long Normalized Raw Rows: {meta.get('Long_Raw_Rows')}
Eurostat Last Updated: {meta.get('Eurostat_Last_Updated')}

DATA INTEGRITY STATEMENT:
All figures are retrieved verbatim from official Eurostat JSON-stat 2.0 feeds with zero synthetic estimation or imputation. Every official indicator code (indic_sbs / indic_ur) is automatically documented in the Codebook sheet using Eurostat's live category labels.
"""


    def export_nsi_package(
        self,
        df_monthly: pd.DataFrame,
        df_annual: pd.DataFrame,
        df_multi: pd.DataFrame,
        df_long: pd.DataFrame,
        output_dir: Path,
        run_meta: Dict[str, Any],
        export_xlsx: bool = True,
        export_csv: bool = True,
        language: str = "bg",
        platform_slug: str = "nsi_bulgaria",
    ) -> Dict[str, Optional[Path]]:
        """Export NSI Bulgaria Open Data 6-sheet XLSX + 3 UTF-8-SIG CSVs + Methodology."""
        output_dir.mkdir(parents=True, exist_ok=True)
        out_files: Dict[str, Optional[Path]] = {
            "xlsx": None,
            "csv": None,
            "annual_csv": None,
            "multi_csv": None,
            "methodology": None,
        }

        if export_csv:
            c1 = output_dir / "NSI_Tourism_Monthly_Panel.csv"
            c2 = output_dir / "NSI_Tourism_Annual_SCI.csv"
            c3 = output_dir / "NSI_MultiDataset_Tidy.csv"
            df_monthly.to_csv(c1, index=False, encoding="utf-8-sig")
            df_annual.to_csv(c2, index=False, encoding="utf-8-sig")
            df_multi.to_csv(c3, index=False, encoding="utf-8-sig")
            out_files["csv"] = c1
            out_files["annual_csv"] = c2
            out_files["multi_csv"] = c3

        if export_xlsx:
            xlsx_path = output_dir / f"Dataset_Unified_{platform_slug}.xlsx"
            wb = openpyxl.Workbook()

            ws_m = wb.active
            ws_m.title = "Tourism_Monthly_Panel"
            self._write_df_to_sheet(ws_m, df_monthly)

            ws_a = wb.create_sheet("Tourism_Annual_SCI_Panel")
            self._write_df_to_sheet(ws_a, df_annual)

            ws_multi = wb.create_sheet("NSI_MultiDataset_Tidy")
            # Keep Excel responsive if user downloads huge national tables (>250k rows go to full CSV)
            if len(df_multi) > 250000:
                self._write_df_to_sheet(ws_multi, df_multi.head(250000))
            else:
                self._write_df_to_sheet(ws_multi, df_multi)

            ws_l = wb.create_sheet("Long_Raw_NSI_Tourism")
            self._write_df_to_sheet(ws_l, df_long)

            ws_cb = wb.create_sheet("Codebook")
            cb_rows = []
            seen_cb = set()
            for sheet_lbl, frame in (
                ("Tourism_Monthly_Panel", df_monthly),
                ("Tourism_Annual_SCI_Panel", df_annual),
                ("NSI_MultiDataset_Tidy", df_multi),
            ):
                for col in frame.columns:
                    key = (sheet_lbl, col)
                    if key in seen_cb:
                        continue
                    seen_cb.add(key)
                    en_d, bg_d, dtype, unit, src = NSI_CODEBOOK_META.get(
                        col, (col, col, "String", "-", "NSI Open Data")
                    )
                    cb_rows.append({
                        "Sheet": sheet_lbl,
                        "Variable_Name": col,
                        "Description_EN": en_d,
                        "Description_BG": bg_d,
                        "Data_Type": dtype,
                        "Scale_or_Unit": unit,
                        "Source": src,
                    })
            if not cb_rows:
                for col, (en_d, bg_d, dtype, unit, src) in NSI_CODEBOOK_META.items():
                    cb_rows.append({
                        "Sheet": "NSI Panels",
                        "Variable_Name": col,
                        "Description_EN": en_d,
                        "Description_BG": bg_d,
                        "Data_Type": dtype,
                        "Scale_or_Unit": unit,
                        "Source": src,
                    })
            self._write_df_to_sheet(ws_cb, pd.DataFrame(cb_rows))

            ws_audit = wb.create_sheet("Audit_Log")
            audit_rows = [{"Audit_Parameter": k, "Value": str(v)} for k, v in run_meta.items()]
            self._write_df_to_sheet(ws_audit, pd.DataFrame(audit_rows))

            wb.save(xlsx_path)
            out_files["xlsx"] = xlsx_path

        meth_path = output_dir / f"Methodology_Summary_{platform_slug}.txt"
        meth_path.write_text(self._render_nsi_methodology(run_meta, language=language), encoding="utf-8")
        out_files["methodology"] = meth_path
        return out_files

    def _render_nsi_methodology(self, meta: Dict[str, Any], language: str = "bg") -> str:
        ver = meta.get("Software_Version", "2.1.0")
        if language.lower().startswith("bg"):
            return f"""ПРОТОКОЛ ЗА АВТОМАТИЗИРАНО ИЗВЛИЧАНЕ ОТ НСИ — ОТВОРЕНИ ДАННИ (ScienceExtreme v{ver})
====================================================================================================
Източник: Национален статистически институт (НСИ) — Портал за отворени данни / Инфостат (nsi.bg/opendata)
Извлечени набори (IDs): {meta.get('Datasets_Fetched')}
Времеви обхват: {meta.get('Period_Range')}
Обхванати територии (NUTS): {meta.get('Geos_Resolved')}
Времеви печат на извличането (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Месечен туристически панел (ID=1363): {meta.get('Tourism_Monthly_Rows')} реда
Годишен панел и сезонност SCI (ID=1363): {meta.get('Tourism_Annual_Rows')} реда
Допълнителни масиви НСИ (NSI_MultiDataset_Tidy): {meta.get('Multi_Tidy_Rows')} реда
Сурови наблюдения туризъм (Long_Raw_NSI_Tourism): {meta.get('Tourism_Long_Rows')} реда

ВАЛУТНА И МЕТОДОЛОГИЧНА БЕЛЕЖКА:
- Оригиналните приходи от нощувки (3.5.2.3) от НСИ в левове (BGN) са запазени без промяна и паралелно преизчислени в евро (EUR) по официалния фиксиран курс 1 EUR = 1.95583 BGN.
- Конфиденциалните и липсващи стойности на НСИ ('..', '-') са конвертирани в празни числови клетки (NaN) за директна обработка в SPSS / R / Python.
- Индексите SCI_summer (VI-VIII), SCI_winter (XII-II) и заетостта на леглата (Нощувки / Леглоденонощия * 100%) са изчислени директно от официалните месечни данни на НСИ.

ЦИТИРАНЕ (APA 7):
- Национален статистически институт. (2026). Отворени данни — ИС „Инфостат“ [Набори {meta.get('Datasets_Fetched')}]. Република България. https://www.nsi.bg/opendata/?l=bg
"""
        return f"""AUTOMATED EXTRACTION PROTOCOL — BULGARIAN NSI OPEN DATA (ScienceExtreme v{ver})
====================================================================================================
Source: National Statistical Institute of Bulgaria (NSI) — Open Data / Infostat (nsi.bg/opendata)
Dataset IDs Fetched: {meta.get('Datasets_Fetched')}
Period Range: {meta.get('Period_Range')}
Resolved Territories (NUTS): {meta.get('Geos_Resolved')}
Retrieval Window (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Tourism Monthly Panel (ID=1363): {meta.get('Tourism_Monthly_Rows')} rows
Tourism Annual & SCI Panel (ID=1363): {meta.get('Tourism_Annual_Rows')} rows
Multi-Dataset Tidy Panel: {meta.get('Multi_Tidy_Rows')} rows
Tourism Long Raw Rows: {meta.get('Tourism_Long_Rows')} rows

CURRENCY & INTEGRITY NOTE:
- Verbatim NSI revenues in BGN are preserved alongside EUR conversions using the official fixed exchange rate 1 EUR = 1.95583 BGN.
- Confidential / missing markers ('..', '-') are stored as blank numeric cells (NaN) for SPSS/R/Python compatibility.
"""


    def export_oecd_package(
        self,
        df_summary: pd.DataFrame,
        df_ent_emp: pd.DataFrame,
        df_tidy: pd.DataFrame,
        output_dir: Path,
        run_meta: Dict[str, Any],
        export_xlsx: bool = True,
        export_csv: bool = True,
        language: str = "bg",
        platform_slug: str = "oecd_tourism",
    ) -> Dict[str, Optional[Path]]:
        """Export OECD Tourism 5-sheet XLSX + 2 UTF-8-SIG CSVs + Methodology."""
        output_dir.mkdir(parents=True, exist_ok=True)
        out_files: Dict[str, Optional[Path]] = {
            "xlsx": None,
            "csv": None,
            "tidy_csv": None,
            "methodology": None,
        }

        if export_csv:
            c1 = output_dir / "OECD_Country_Summary_Panel.csv"
            c2 = output_dir / "OECD_Tourism_Tidy_Long.csv"
            df_summary.to_csv(c1, index=False, encoding="utf-8-sig")
            df_tidy.to_csv(c2, index=False, encoding="utf-8-sig")
            out_files["csv"] = c1
            out_files["tidy_csv"] = c2

        if export_xlsx:
            xlsx_path = output_dir / f"Dataset_Unified_{platform_slug}.xlsx"
            wb = openpyxl.Workbook()

            ws_s = wb.active
            ws_s.title = "OECD_Country_Summary_Panel"
            self._write_df_to_sheet(ws_s, df_summary)

            ws_ee = wb.create_sheet("OECD_Enterprises_Activity")
            self._write_df_to_sheet(ws_ee, df_ent_emp)

            ws_t = wb.create_sheet("OECD_Tourism_Tidy_Long")
            self._write_df_to_sheet(ws_t, df_tidy.head(250000) if len(df_tidy) > 250000 else df_tidy)

            ws_cb = wb.create_sheet("Codebook")
            cb_rows = []
            seen_cb = set()
            for sheet_lbl, frame in (
                ("OECD_Country_Summary_Panel", df_summary),
                ("OECD_Tourism_Tidy_Long", df_tidy),
            ):
                for col in frame.columns:
                    key = (sheet_lbl, col)
                    if key in seen_cb:
                        continue
                    seen_cb.add(key)
                    en_d, bg_d, dtype, unit, src = OECD_CODEBOOK_META.get(
                        col, (col, col, "String", "-", "OECD SDMX")
                    )
                    cb_rows.append({
                        "Sheet": sheet_lbl,
                        "Variable_Name": col,
                        "Description_EN": en_d,
                        "Description_BG": bg_d,
                        "Data_Type": dtype,
                        "Scale_or_Unit": unit,
                        "Source": src,
                    })
            self._write_df_to_sheet(ws_cb, pd.DataFrame(cb_rows))

            ws_audit = wb.create_sheet("Audit_Log")
            self._write_df_to_sheet(
                ws_audit,
                pd.DataFrame([{"Audit_Parameter": k, "Value": str(v)} for k, v in run_meta.items()]),
            )
            wb.save(xlsx_path)
            out_files["xlsx"] = xlsx_path

        meth_path = output_dir / f"Methodology_Summary_{platform_slug}.txt"
        meth_path.write_text(self._render_oecd_methodology(run_meta, language=language), encoding="utf-8")
        out_files["methodology"] = meth_path
        return out_files

    def _render_oecd_methodology(self, meta: Dict[str, Any], language: str = "bg") -> str:
        ver = meta.get("Software_Version", "2.1.0")
        if language.lower().startswith("bg"):
            return f"""ПРОТОКОЛ ЗА АВТОМАТИЗИРАНО ИЗВЛИЧАНЕ ОТ OECD DATA EXPLORER (ScienceExtreme v{ver})
====================================================================================================
Източник: OECD Data Explorer — SDMX REST API (Агенция OECD.CFE.TOU, sdmx.oecd.org)
Извлечени масиви (Dataflows): {meta.get('Dataflows_Fetched')}
Времеви обхват: {meta.get('Period_Range')}
Обхванати държави (ISO-3): {meta.get('Countries_Scope')}
Времеви печат (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Редове в панела по държави (OECD_Country_Summary_Panel): {meta.get('Summary_Rows')}
Редове по дейности (OECD_Enterprises_Activity): {meta.get('Ent_Emp_Rows')}
Общо официални SDMX наблюдения (OECD_Tourism_Tidy_Long): {meta.get('Tidy_Rows')}

ЦИТИРАНЕ (APA 7):
- OECD. (2026). OECD Tourism Statistics Database [SDMX Dataflows {meta.get('Dataflows_Fetched')}]. OECD Data Explorer. https://data-explorer.oecd.org/
"""
        return f"""AUTOMATED EXTRACTION PROTOCOL — OECD DATA EXPLORER TOURISM (ScienceExtreme v{ver})
====================================================================================================
Source: OECD Data Explorer — SDMX REST API (Agency OECD.CFE.TOU, sdmx.oecd.org)
Dataflows Fetched: {meta.get('Dataflows_Fetched')}
Period Range: {meta.get('Period_Range')}
Countries Scope (ISO-3): {meta.get('Countries_Scope')}
Retrieval Window (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Country Summary Panel Rows: {meta.get('Summary_Rows')}
Enterprises & Employment Rows: {meta.get('Ent_Emp_Rows')}
Total Official SDMX Observations: {meta.get('Tidy_Rows')}
"""

    def export_eu_td_package(
        self,
        df_wide: pd.DataFrame,
        df_tidy: pd.DataFrame,
        indicators_catalog: Dict[str, Dict[str, str]],
        output_dir: Path,
        run_meta: Dict[str, Any],
        export_xlsx: bool = True,
        export_csv: bool = True,
        language: str = "bg",
        platform_slug: str = "eu_tourism_dashboard",
    ) -> Dict[str, Optional[Path]]:
        """Export EU Tourism Dashboard 4-sheet XLSX + 2 UTF-8-SIG CSVs + Methodology."""
        output_dir.mkdir(parents=True, exist_ok=True)
        out_files: Dict[str, Optional[Path]] = {
            "xlsx": None,
            "csv": None,
            "tidy_csv": None,
            "methodology": None,
        }

        if export_csv:
            c1 = output_dir / "EU_Tourism_Dashboard_Wide_Panel.csv"
            c2 = output_dir / "EU_Tourism_Dashboard_Tidy_Long.csv"
            df_wide.to_csv(c1, index=False, encoding="utf-8-sig")
            df_tidy.to_csv(c2, index=False, encoding="utf-8-sig")
            out_files["csv"] = c1
            out_files["tidy_csv"] = c2

        if export_xlsx:
            xlsx_path = output_dir / f"Dataset_Unified_{platform_slug}.xlsx"
            wb = openpyxl.Workbook()

            ws_w = wb.active
            ws_w.title = "EU_Dashboard_Wide_Panel"
            self._write_df_to_sheet(ws_w, df_wide)

            ws_t = wb.create_sheet("EU_Dashboard_Tidy_Long")
            self._write_df_to_sheet(ws_t, df_tidy.head(250000) if len(df_tidy) > 250000 else df_tidy)

            ws_cb = wb.create_sheet("Codebook")
            cb_rows = []
            seen_cb = set()
            for col in df_wide.columns:
                if col in seen_cb:
                    continue
                seen_cb.add(col)
                if col in EU_TD_BASE_CODEBOOK:
                    en_d, bg_d, dtype, unit, src = EU_TD_BASE_CODEBOOK[col]
                else:
                    base_code = col.split("__")[0]
                    info = indicators_catalog.get(base_code, {})
                    en_d = info.get("name_en") or col
                    bg_d = info.get("name_bg") or en_d
                    if "__" in col:
                        sub_s = col.split("__", 1)[1]
                        en_d = f"{en_d} [{sub_s}]"
                        bg_d = f"{bg_d} [{sub_s}]"
                    dtype = "Float"
                    unit = info.get("pillar", "EU Dashboard")
                    src = f"EC/JRC ({base_code})"
                cb_rows.append({
                    "Sheet": "EU_Dashboard_Wide_Panel",
                    "Variable_Name": col,
                    "Description_EN": en_d,
                    "Description_BG": bg_d,
                    "Data_Type": dtype,
                    "Scale_or_Unit": unit,
                    "Source": src,
                })
            for col in df_tidy.columns:
                if col in EU_TD_BASE_CODEBOOK:
                    en_d, bg_d, dtype, unit, src = EU_TD_BASE_CODEBOOK[col]
                    cb_rows.append({
                        "Sheet": "EU_Dashboard_Tidy_Long",
                        "Variable_Name": col,
                        "Description_EN": en_d,
                        "Description_BG": bg_d,
                        "Data_Type": dtype,
                        "Scale_or_Unit": unit,
                        "Source": src,
                    })
            self._write_df_to_sheet(ws_cb, pd.DataFrame(cb_rows))

            ws_audit = wb.create_sheet("Audit_Log")
            self._write_df_to_sheet(
                ws_audit,
                pd.DataFrame([{"Audit_Parameter": k, "Value": str(v)} for k, v in run_meta.items()]),
            )
            wb.save(xlsx_path)
            out_files["xlsx"] = xlsx_path

        meth_path = output_dir / f"Methodology_Summary_{platform_slug}.txt"
        meth_path.write_text(self._render_eu_td_methodology(run_meta, language=language), encoding="utf-8")
        out_files["methodology"] = meth_path
        return out_files

    def _render_eu_td_methodology(self, meta: Dict[str, Any], language: str = "bg") -> str:
        ver = meta.get("Software_Version", "2.1.0")
        if language.lower().startswith("bg"):
            return f"""ПРОТОКОЛ ЗА АВТОМАТИЗИРАНО ИЗВЛИЧАНЕ ОТ EU TOURISM DASHBOARD (ScienceExtreme v{ver})
====================================================================================================
Източник: Европейска комисия — Joint Research Centre (JRC) & DG MOVE, UDP v2 API
Извлечени индикатори ({meta.get('Indicators_Count')}): {meta.get('Indicators_Fetched')}
Времеви обхват: {meta.get('Period_Range')}
Обхванати територии (NUTS 0 / 2 / 3): {meta.get('Scope_Summary')}
Времеви печат (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Редове в широкия панел (EU_Dashboard_Wide_Panel): {meta.get('Wide_Rows')}
Общо официални наблюдения (EU_Dashboard_Tidy_Long): {meta.get('Tidy_Rows')}

ЦИТИРАНЕ (APA 7):
- European Commission, Joint Research Centre (JRC) & DG MOVE. (2026). EU Tourism Dashboard [UDP v2 API Datasets]. https://tourism-dashboard.ec.europa.eu/
"""
        return f"""AUTOMATED EXTRACTION PROTOCOL — EU TOURISM DASHBOARD (ScienceExtreme v{ver})
====================================================================================================
Source: European Commission — Joint Research Centre (JRC) & DG MOVE, UDP v2 API
Indicators Fetched ({meta.get('Indicators_Count')}): {meta.get('Indicators_Fetched')}
Period Range: {meta.get('Period_Range')}
Territorial Scope (NUTS 0 / 2 / 3): {meta.get('Scope_Summary')}
Retrieval Window (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Wide Panel Rows: {meta.get('Wide_Rows')}
Total Official Observations: {meta.get('Tidy_Rows')}
"""

    def export_nacid_ras_package(
        self,
        df_catalog: pd.DataFrame,
        df_cleaned: pd.DataFrame,
        df_raw: pd.DataFrame,
        df_area_summary: pd.DataFrame,
        df_flags: pd.DataFrame,
        output_dir: Path,
        run_meta: Dict[str, Any],
        export_xlsx: bool = True,
        export_csv: bool = True,
        include_raw: bool = True,
        language: str = "bg",
        platform_slug: str = "nacid_ras",
    ) -> Dict[str, Optional[Path]]:
        """Export NACID RAS scientific package (6-sheet XLSX + UTF-8-SIG CSVs + Methodology)."""
        from connectors.nacid_ras.connector import excel_safe

        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        out_files: Dict[str, Optional[Path]] = {
            "xlsx": None,
            "csv": None,
            "publications_csv": None,
            "area_summary_csv": None,
            "flags_csv": None,
            "raw_csv": None,
            "methodology": None,
        }

        def _sanitize_frame(frame: pd.DataFrame) -> pd.DataFrame:
            if frame.empty:
                return frame
            return frame.map(excel_safe) if hasattr(frame, "map") else frame.applymap(excel_safe)

        if export_csv:
            c1 = output_dir / "NACID_RAS_Catalog_Venues.csv"
            c2 = output_dir / "NACID_RAS_Cleaned_Publications.csv"
            c3 = output_dir / "NACID_RAS_Audit_Summary_By_Area.csv"
            c4 = output_dir / "NACID_RAS_Error_Flags.csv"
            df_catalog.to_csv(c1, index=False, encoding="utf-8-sig")
            df_cleaned.to_csv(c2, index=False, encoding="utf-8-sig")
            df_area_summary.to_csv(c3, index=False, encoding="utf-8-sig")
            df_flags.to_csv(c4, index=False, encoding="utf-8-sig")
            out_files["csv"] = c1
            out_files["publications_csv"] = c2
            out_files["area_summary_csv"] = c3
            out_files["flags_csv"] = c4
            if include_raw:
                c5 = output_dir / "NACID_RAS_Raw_Publications.csv"
                df_raw.to_csv(c5, index=False, encoding="utf-8-sig")
                out_files["raw_csv"] = c5

        if export_xlsx:
            xlsx_path = output_dir / f"Dataset_Unified_{platform_slug}.xlsx"
            wb = openpyxl.Workbook()

            ws_cat = wb.active
            ws_cat.title = "Catalog_Venues"
            self._write_df_to_sheet(ws_cat, _sanitize_frame(df_catalog))

            ws_pub = wb.create_sheet("Cleaned_Publications")
            pub_frame = df_cleaned.head(250000) if len(df_cleaned) > 250000 else df_cleaned
            self._write_df_to_sheet(ws_pub, _sanitize_frame(pub_frame))

            ws_area = wb.create_sheet("Audit_Summary_By_Area")
            self._write_df_to_sheet(ws_area, _sanitize_frame(df_area_summary))

            ws_fl = wb.create_sheet("Error_Flags_Overview")
            self._write_df_to_sheet(ws_fl, _sanitize_frame(df_flags))

            ws_cb = wb.create_sheet("Codebook")
            cb_rows = []
            seen_cb = set()
            for sheet_lbl, frame in (
                ("Catalog_Venues", df_catalog),
                ("Cleaned_Publications", df_cleaned),
                ("Audit_Summary_By_Area", df_area_summary),
                ("Error_Flags_Overview", df_flags),
            ):
                for col in frame.columns:
                    key = (sheet_lbl, col)
                    if key in seen_cb:
                        continue
                    seen_cb.add(key)
                    en_d, bg_d, dtype, unit, src = NACID_RAS_CODEBOOK_META.get(
                        col, (col, col, "String", "-", "NACID RAS")
                    )
                    cb_rows.append({
                        "Sheet": sheet_lbl,
                        "Variable_Name": col,
                        "Description_EN": en_d,
                        "Description_BG": bg_d,
                        "Data_Type": dtype,
                        "Scale_or_Unit": unit,
                        "Source": src,
                    })
            self._write_df_to_sheet(ws_cb, pd.DataFrame(cb_rows))

            ws_audit = wb.create_sheet("Audit_Log")
            self._write_df_to_sheet(
                ws_audit,
                pd.DataFrame([{"Audit_Parameter": k, "Value": str(v)} for k, v in run_meta.items()]),
            )
            wb.save(xlsx_path)
            out_files["xlsx"] = xlsx_path

        meth_path = output_dir / f"Methodology_Summary_{platform_slug}.txt"
        meth_path.write_text(self._render_nacid_ras_methodology(run_meta, language=language), encoding="utf-8")
        out_files["methodology"] = meth_path
        return out_files

    def _render_nacid_ras_methodology(self, meta: Dict[str, Any], language: str = "bg") -> str:
        ver = meta.get("Software_Version", "2.1.0")
        if language.lower().startswith("bg"):
            return f"""ПРОТОКОЛ ЗА АВТОМАТИЗИРАНО ИЗВЛИЧАНЕ И ОДИТ ОТ НАЦИД РАС (ScienceExtreme v{ver})
====================================================================================================
Официален източник: Регистър за академични длъжности и дисертации (РАС) — НАЦИД (ras.nacid.bg)
Времеви печат на извличането (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Избрани професионални направления (ПН): {meta.get('Research_Areas_Scope')}
Само хабилитирани лица (професори и доценти): {meta.get('Habilitated_Only')}
Режим на повторна обработка от кеш: {meta.get('Reprocess_Only')}
Обработени уникални анонимизирани профили: {meta.get('Profiles_Processed')}
Извлечени публикации (Cleaned_Publications): {meta.get('Publications_Total')}
Уникални издания в каталога (Catalog_Venues): {meta.get('Catalog_Venues_Count')}
Кръстосана проверка с локален НРС кеш: {meta.get('NRS_Cache_Used')}

ЗАЩИТА НА ЛИЧНИТЕ ДАННИ (GDPR) И ВАЛИДАЦИЯ (ПАРСЕР v2.1):
- В съответствие с чл. 5(1)(c) от GDPR лични имена, имейли, телефони и ЕГН/идентификатори на лица не се записват в изходните файлове; профилите се индексират единствено чрез детерминистичен SHA-256 псевдоним (Profile_Hash).
- Всички ISSN и ISBN идентификатори се валидират по контролна цифра (модул 11 / модул 10), прилага се корпусен филтър срещу фалшиви диапазони страници и години и се отчитат флагове за качество на метаданните (вкл. FLAG_INVALID_YEAR и FLAG_MISSING_PUB_TYPE).
- ВАЖНО ЗА ИЗСЛЕДОВАТЕЛИТЕ: Колоната Index_Claims отразява декларираните от авторите бази данни в РАС и изисква независима финална проверка в Scopus / Web of Science / НРС преди подаване на ръкопис.

ЦИТИРАНЕ (APA 7):
- Национален център за информация и документация (НАЦИД). (2026). Регистър за академични длъжности и дисертации (РАС) [Публичен регистър]. https://ras.nacid.bg/
"""
        return f"""AUTOMATED EXTRACTION & METADATA AUDIT PROTOCOL — NACID RAS (ScienceExtreme v{ver})
====================================================================================================
Official Source: Bulgarian Register of Academic Staff (RAS) — NACID (ras.nacid.bg)
Retrieval Window (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Selected Research Areas (PN): {meta.get('Research_Areas_Scope')}
Habilitated Staff Only (Professors & Docents): {meta.get('Habilitated_Only')}
Offline Reprocess Mode: {meta.get('Reprocess_Only')}
Anonymized Profiles Processed: {meta.get('Profiles_Processed')}
Total Publications (Cleaned_Publications): {meta.get('Publications_Total')}
Unique Venues Cataloged (Catalog_Venues): {meta.get('Catalog_Venues_Count')}
Local NRS Cache Cross-Check: {meta.get('NRS_Cache_Used')}

GDPR PRIVACY-BY-DESIGN & PARSER v2.1 VALIDATION:
- Per GDPR Art. 5(1)(c), personal names, emails, telephone numbers, and UINs are never persisted in output tables; researcher profiles are keyed strictly by a deterministic SHA-256 pseudonym (Profile_Hash).
- Extracted ISSN/ISBN codes undergo checksum verification (modulo-11 / modulo-10) alongside a corpus-confirmed bare-ISSN filter preventing page-range and year-span false positives, plus structural audit flags (including FLAG_INVALID_YEAR and FLAG_MISSING_PUB_TYPE).
- RESEARCHER NOTICE: Index_Claims reflects author-declared indexing entries in RAS and requires independent verification in Scopus / Web of Science / NRS prior to manuscript submission.

SOURCE CITATION (APA 7):
- National Centre for Information and Documentation (NACID). (2026). Register of Academic Staff (RAS) [Public register]. https://ras.nacid.bg/
"""

    def export_nacid_nrs_package(
        self,
        df_editions: pd.DataFrame,
        df_summary: pd.DataFrame,
        output_dir: Path,
        run_meta: Dict[str, Any],
        export_xlsx: bool = True,
        export_csv: bool = True,
        language: str = "bg",
        platform_slug: str = "nacid_nrs",
    ) -> Dict[str, Optional[Path]]:
        """Export NACID NRS scientific package (4-sheet XLSX + UTF-8-SIG CSVs + Methodology)."""
        from connectors.nacid_ras.connector import excel_safe

        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        out_files: Dict[str, Optional[Path]] = {
            "xlsx": None,
            "csv": None,
            "summary_csv": None,
            "methodology": None,
        }

        def _sanitize_frame(frame: pd.DataFrame) -> pd.DataFrame:
            if frame.empty:
                return frame
            return frame.map(excel_safe) if hasattr(frame, "map") else frame.applymap(excel_safe)

        if export_csv:
            c1 = output_dir / "NACID_NRS_Editions.csv"
            c2 = output_dir / "NACID_NRS_Summary_By_Status.csv"
            df_editions.to_csv(c1, index=False, encoding="utf-8-sig")
            df_summary.to_csv(c2, index=False, encoding="utf-8-sig")
            out_files["csv"] = c1
            out_files["summary_csv"] = c2

        if export_xlsx:
            xlsx_path = output_dir / f"Dataset_Unified_{platform_slug}.xlsx"
            wb = openpyxl.Workbook()

            ws_ed = wb.active
            ws_ed.title = "NRS_Editions"
            self._write_df_to_sheet(ws_ed, _sanitize_frame(df_editions))

            ws_sum = wb.create_sheet("Summary_By_Status")
            self._write_df_to_sheet(ws_sum, _sanitize_frame(df_summary))

            ws_cb = wb.create_sheet("Codebook")
            cb_rows = []
            seen_cb = set()
            for sheet_lbl, frame in (
                ("NRS_Editions", df_editions),
                ("Summary_By_Status", df_summary),
            ):
                for col in frame.columns:
                    key = (sheet_lbl, col)
                    if key in seen_cb:
                        continue
                    seen_cb.add(key)
                    en_d, bg_d, dtype, unit, src = NACID_NRS_CODEBOOK_META.get(
                        col, (col, col, "String", "-", "NACID NRS")
                    )
                    cb_rows.append({
                        "Sheet": sheet_lbl,
                        "Variable_Name": col,
                        "Description_EN": en_d,
                        "Description_BG": bg_d,
                        "Data_Type": dtype,
                        "Scale_or_Unit": unit,
                        "Source": src,
                    })
            self._write_df_to_sheet(ws_cb, pd.DataFrame(cb_rows))

            ws_audit = wb.create_sheet("Audit_Log")
            self._write_df_to_sheet(
                ws_audit,
                pd.DataFrame([{"Audit_Parameter": k, "Value": str(v)} for k, v in run_meta.items()]),
            )
            wb.save(xlsx_path)
            out_files["xlsx"] = xlsx_path

        meth_path = output_dir / f"Methodology_Summary_{platform_slug}.txt"
        meth_path.write_text(self._render_nacid_nrs_methodology(run_meta, language=language), encoding="utf-8")
        out_files["methodology"] = meth_path
        return out_files

    def _render_nacid_nrs_methodology(self, meta: Dict[str, Any], language: str = "bg") -> str:
        ver = meta.get("Software_Version", "2.1.0")
        if language.lower().startswith("bg"):
            return f"""ПРОТОКОЛ ЗА ИЗВЛИЧАНЕ И ПРОВЕРКА ОТ НАЦИОНАЛНИЯ РЕФЕРЕНТЕН СПИСЪК — НАЦИД НРС (ScienceExtreme v{ver})
====================================================================================================
Официален източник: Национален референтен списък на съвременни български научни издания с научно рецензиране (nrs.nacid.bg)
Времеви печат (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Статус на наличност на сървъра (Probe): {meta.get('Availability_Status')}
Произход на данните: {meta.get('Data_Origin')}
Филтър (заглавие / ISSN / ISBN / издател): {meta.get('Filter_Queries')}
Само активни издания: {meta.get('Active_Only')}
Общо записи в регистъра (преди филтър): {meta.get('Total_Raw_Items')}
Експортирани издания (NRS_Editions): {meta.get('Editions_Exported')}
Път до локален кеш (nrs_cache.json): {meta.get('Cache_Path')}

ЗАЩИТА НА КЕША ПРИ HTTP 503 И ИНТЕГРАЦИЯ С НАЦИД РАС:
- Преди пълно изтегляне конекторът проверява достъпността на крайната точка. При HTTP 503 или HTML страница за профилактика наличният локален кеш (nrs_cache.json) не се презаписва и при разрешение се използва автоматично като резервен източник.
- При успешно обновяване кешът се записва атомарно и може да се подаде директно към модула nacid_ras (параметър nrs_cache_path) за автоматична кръстосана проверка по ISSN/ISBN.

ЦИТИРАНЕ (APA 7):
- Национален център за информация и документация (НАЦИД). (2026). Национален референтен списък на съвременни български научни издания с научно рецензиране (НРС) [Публичен регистър]. https://nrs.nacid.bg/
"""
        return f"""EXTRACTION & AVAILABILITY PROTOCOL — NACID NATIONAL REFERENCE LIST / NRS (ScienceExtreme v{ver})
====================================================================================================
Official Source: Bulgarian National Reference List of Contemporary Peer-Reviewed Scientific Publications (nrs.nacid.bg)
Retrieval Window (UTC): {meta.get('Start_UTC')} -> {meta.get('End_UTC')}
Server Availability Probe: {meta.get('Availability_Status')}
Data Origin: {meta.get('Data_Origin')}
Filter Queries (Title / ISSN / ISBN / Publisher): {meta.get('Filter_Queries')}
Active Editions Only: {meta.get('Active_Only')}
Total Registry Items (Unfiltered): {meta.get('Total_Raw_Items')}
Exported Editions (NRS_Editions): {meta.get('Editions_Exported')}
Local Cache Path (nrs_cache.json): {meta.get('Cache_Path')}

HTTP 503 CACHE PROTECTION & NACID RAS INTEGRATION:
- Prior to full extraction, the connector probes endpoint availability. On HTTP 503 or maintenance HTML responses, any existing local nrs_cache.json is preserved untouched and optionally loaded as a seamless fallback.
- Successful refreshes write nrs_cache.json atomically in a schema directly consumable by the nacid_ras connector (`nrs_cache_path`) for automated ISSN/ISBN cross-checking.

SOURCE CITATION (APA 7):
- National Centre for Information and Documentation (NACID). (2026). National Reference List of Contemporary Bulgarian Scientific Publications with Scientific Review (NRS) [Public register]. https://nrs.nacid.bg/
"""
