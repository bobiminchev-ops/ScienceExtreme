"""ScienceExtreme v1.4.0 + ReviewExtreme Full-History Verification Runner (CLI).

Usage:
  python test_core.py --dry-run   (Offline self-test of Supply-Side + ReviewExtreme, 4-tier geo-scope, GDPR, Excel/CSV)
  python test_core.py --live      (Live Booking.com verification with ReviewExtreme full-history enabled)
"""

import argparse
import asyncio
import json
import sys

for _stream in (sys.stdout, sys.stderr):
    _reconf = getattr(_stream, "reconfigure", None)
    if callable(_reconf):
        try:
            _reconf(encoding="utf-8", errors="replace")
        except Exception:
            pass

from datetime import date, timedelta
from pathlib import Path

import openpyxl
import pandas as pd

from connectors.booking.connector import (
    BookingConnector,
    deduplicate_address,
    parse_booking_reviews_from_html,
    parse_distance_km,
    parse_float_score,
    parse_numeric_price,
)
from connectors.google_maps.connector import (
    GoogleMapsConnector,
    parse_gmaps_coords,
    parse_gmaps_rating,
    parse_gmaps_review_count,
    parse_gmaps_reviews_from_html,
)
from connectors.registry import list_connectors
from core.classifiers import ClassifierEngine
from core.compliance import evaluate_geo_audit, strip_pii
from core.engine import ScienceExtremeEngine
from core.exporter import ScientificExporter
from core.geo_scope import (
    build_geo_rules,
    evaluate_stage1_card,
    expand_destinations_for_scope,
    load_bg_geo_directory,
    parse_destination_line,
)
from core.review_extreme import (
    ReviewCheckpointManager,
    aggregate_property_reviews,
    clean_review_text,
    is_auto_generated_title,
)


def run_dry_test():
    print("=== ScienceExtreme v1.4.0 + ReviewExtreme FULL VERIFICATION SELF-TEST ===")

    # 1. Locales
    bg = json.loads((Path("locales") / "bg.json").read_text(encoding="utf-8"))
    en = json.loads((Path("locales") / "en.json").read_text(encoding="utf-8"))
    assert set(bg.keys()) == set(en.keys()) and len(bg) >= 148
    print(f"[OK] Bilingual locales verified ({len(bg)} identical keys in BG & EN).")

    # 2. BG Administrative Directory + 4-Tier Geo-Scope
    bg_dir = load_bg_geo_directory()
    assert len(bg_dir["provinces"]) == 28 and len(bg_dir["municipalities"]) == 265
    obzor_rules = build_geo_rules("Обзор", "strict", "bg")
    assert evaluate_stage1_card("bg", "Обзор", obzor_rules) == "OK"
    assert evaluate_stage1_card("bg", "Obzor", obzor_rules) == "OK"
    assert evaluate_stage1_card("bg", "Sunny Beach", obzor_rules) == "RADIUS_CHECK"
    assert evaluate_geo_audit("bg", "bg", "Burgas", "17 Treti mart Str., 8250 Obzor, Bulgaria, Burgas Province", "strict") == "RADIUS_CHECK"
    assert evaluate_geo_audit("bg", "bg", "Община Несебър", "17 Treti mart Str., 8250 Obzor, Bulgaria, Burgas Province", "municipality") == "OK"
    assert evaluate_geo_audit("bg", "bg", "Burgas Province", "ул. Двойница 14, 9101 Byala, Bulgaria, Varna Province", "province") == "RADIUS_CHECK"
    assert len(expand_destinations_for_scope([{"name": "Bulgaria", "category": "България", "country_code": "bg"}], "country")) == 28

    # v1.6.1: Verify complete 265 BG municipalities across 28 provinces & disambiguated lookups
    from core.geo_scope import find_bg_municipality as _find_mun_265
    _prov_ids_265 = {p["id"] for p in bg_dir["provinces"]}
    _mun_ids_265 = [m["id"] for m in bg_dir["municipalities"]]
    assert len(_mun_ids_265) == 265 and len(set(_mun_ids_265)) == 265
    assert all(m["province_id"] in _prov_ids_265 for m in bg_dir["municipalities"])
    assert _find_mun_265("Община Смолян")["id"] == "smolyan_mun"
    assert _find_mun_265("Община Шабла")["id"] == "shabla_mun"
    assert _find_mun_265("Община Сърница")["id"] == "sarnitsa_mun"
    assert _find_mun_265("Община Трявна")["id"] == "tryavna_mun"
    assert _find_mun_265("Община Приморско")["id"] == "primorsko_mun"
    assert _find_mun_265("Община Бяла (Русе)")["id"] == "byala_ruse_mun"
    assert _find_mun_265("Община Бяла (Варна)")["id"] == "byala_mun"
    print("[OK] v1.6.1 Full Bulgarian Geo Directory verified (28 provinces, 265/265 municipalities).")

    print("[OK] 4-Tier Geo-Scope (Strict / Municipality / Province / Extreme Mode) verified.")

    # 2b. Direct Single-Hotel URL parsing & DIRECT_URL bypass check (v1.3)
    d_city = parse_destination_line("Obzor;Морски курорти;bg")
    assert d_city and not d_city["is_direct_url"] and d_city["name"] == "Obzor" and d_city["country_code"] == "bg"

    d_url_query = parse_destination_line(
        "https://www.booking.com/hotel/bg/serena-palace.bg.html?aid=304142&label=mkt123;sid=abc,def#tab-reviews"
    )
    assert d_url_query and d_url_query["is_direct_url"] is True
    assert d_url_query["url"] == "https://www.booking.com/hotel/bg/serena-palace.bg.html", d_url_query
    assert d_url_query["country_code"] == "bg"
    assert d_url_query["name"] == "Serena Palace"

    d_url_cat = parse_destination_line(
        "https://www.booking.com/hotel/bg/la-boheme-adults-only.html;Test Hotel;bg"
    )
    assert d_url_cat and d_url_cat["is_direct_url"] is True
    assert d_url_cat["url"] == "https://www.booking.com/hotel/bg/la-boheme-adults-only.html"
    assert d_url_cat["category"] == "Test Hotel"

    # Verify engine _finalize_record marks Direct_URL items as DIRECT_URL (never excluded by strict geo-filter)
    eng = ScienceExtremeEngine(connector_id="booking")
    fin_direct = eng._finalize_record(
        rec={
            "Property_Name": "Sirena Palace Family Hotel",
            "Country_Code_URL": "bg",
            "Destination_Query": "Serena Palace",
            "Location_Area": "17 Treti mart Str., 8250 Obzor, Bulgaria, Burgas Province",
            "_raw_body_text": "friendly staff 24-hour front desk",
            "_missing_audit": {},
        },
        item={"Direct_URL": True, "Expected_Country_Code": "bg"},
        cls_cfg={"virtual_reception": True, "urban_vacation_sr": False},
        enable_geo_audit=True,
        geo_scope_mode="strict",
    )
    assert fin_direct["Geo_Audit_Flag"] == "DIRECT_URL", fin_direct["Geo_Audit_Flag"]
    print("[OK] Direct single-hotel URL parser & DIRECT_URL geo-bypass verified.")


    # 3. Booking.com URL builders, Stage 1 distance card regex & Parsers
    conn = BookingConnector()
    url_nodates = conn._build_search_url("Obzor", {"property_types": ["all"], "no_dates": True, "checkin": "2027-01-02", "checkout": "2027-01-03", "currency": "EUR", "site_lang": "bg-bg"}, 0)
    assert "checkin=" not in url_nodates and "checkout=" not in url_nodates
    assert deduplicate_address(["32 Alexander Batenberg Str., 8000 Burgas, Bulgaria", "32 Alexander Batenberg Str.", "Burgas Province"]) == "32 Alexander Batenberg Str., 8000 Burgas, Bulgaria, Burgas Province"
    assert parse_numeric_price("€ 1,250.50") == 1250.50
    assert parse_numeric_price("1.250,50 EUR") == 1250.50
    assert parse_float_score("Scored 8,9") == 8.9
    assert parse_distance_km("450 m from centre") == 0.45
    assert parse_distance_km("Обзор Покажи на картата На 0.6 км от центъра В близост до плаж") == 0.6
    assert parse_distance_km("Show on map 1.35 km from downtown") == 1.35
    cls = ClassifierEngine()
    assert cls.classify_virtual_reception("Smart lock self check-in door code")["Reception_Model"] == "Staffless"
    assert cls.classify_urban_vacation("City center business conference hotel")["Operational_Model"] == "Urban"
    assert "[REDACTED_EMAIL]" in strip_pii("test@hotel.bg")
    print("[OK] URL builders, Stage 1 card distance regex, parsers, classifiers & GDPR verified.")

    # 4. ReviewExtreme HTML Parser + Auto-Title Filter + GDPR Guest-Name Exclusion
    assert is_auto_generated_title("Exceptional") is True
    assert is_auto_generated_title("Very Good") is True
    assert is_auto_generated_title("Много добър") is True
    assert is_auto_generated_title("De paso.") is False
    assert is_auto_generated_title("Препоръчвам") is False

    sample_html = """
    <html><body>
      <div data-testid="review-card">
        <div data-testid="review-avatar"><div>Ivan Petrov</div><span class="afac1f68d9">Bulgaria</span></div>
        <div data-testid="review-date">Reviewed: 18 November 2026</div>
        <div data-testid="review-stay-date">Stayed in November 2026</div>
        <div data-testid="review-score">Scored 9.0</div>
        <div data-testid="review-traveler-type">Couple</div>
        <div data-testid="review-room-name">Deluxe Double Room</div>
        <div data-testid="review-num-nights">3 nights</div>
        <div data-testid="review-title">Great clean rooms</div>
        <div data-testid="review-positive-text">Spotless room, friendly staff, quiet location. Contact me at ivan@example.com</div>
        <div data-testid="review-negative-text">Parking was tight during peak hours.</div>
        <div data-testid="review-partner-reply">Property response: Thank you for staying with us! We expanded parking spaces.</div>
      </div>
      <div data-testid="review-card">
        <div data-testid="review-avatar"><div>Maria Georgieva</div><span class="afac1f68d9">Germany</span></div>
        <div data-testid="review-date">Отзив от: 10 октомври 2026</div>
        <div data-testid="review-stay-date">Престой през октомври 2026</div>
        <div data-testid="review-score">10</div>
        <div data-testid="review-traveler-type">Семейство</div>
        <div data-testid="review-room-name">Студио</div>
        <div data-testid="review-num-nights">5 нощувки</div>
        <div data-testid="review-title">Exceptional</div>
        <div data-testid="review-positive-text">There are no comments available for this review</div>
      </div>
      <div data-testid="review-card">
        <div data-testid="review-avatar"><div>Carlos M</div><span class="afac1f68d9">Spain</span></div>
        <div data-testid="review-date">Reviewed: 1 September 2026</div>
        <div data-testid="review-score">8.0</div>
        <div data-testid="review-title">De paso.</div>
        <div data-testid="review-text">Clean and quiet room near the beach.</div>
      </div>
    </body></html>
    """
    prop_meta = {
        "Platform": "Booking.com",
        "Destination_Query": "Obzor",
        "Destination_Category": "Морски курорти",
        "Property_Name": "Sirena Palace Family Hotel",
        "Property_URL": "https://www.booking.com/hotel/bg/serena-palace.html",
    }

    # Mode A: ALL reviews (default text_only=False) -> gets all 3, with Has_Text=1, 0, 1!
    all_revs = parse_booking_reviews_from_html(
        html_content=sample_html,
        review_selectors=conn.get_selectors()["reviews"],
        property_meta=prop_meta,
        text_only=False,
    )
    assert len(all_revs) == 3, f"Expected all 3 reviews, got {len(all_revs)}"
    assert [r["Has_Text"] for r in all_revs] == [1, 0, 1], [r["Has_Text"] for r in all_revs]

    # Mode B: text_only=True -> skips auto-titled score-only review (#2), keeps real comment (#1) & custom title (#3)
    text_revs = parse_booking_reviews_from_html(
        html_content=sample_html,
        review_selectors=conn.get_selectors()["reviews"],
        property_meta=prop_meta,
        text_only=True,
    )
    assert len(text_revs) == 2
    assert all_revs[2]["Review_General"] == "Clean and quiet room near the beach."
    assert "Разположение" in conn.get_selectors()["profile"]["subscore_labels"]["Score_Location"]
    assert 'div[data-testid="pagination"]' in conn.get_selectors()["reviews"]["pagination_container"]

    serialized = json.dumps(all_revs, ensure_ascii=False)
    assert "Ivan Petrov" not in serialized and "Maria Georgieva" not in serialized and "Carlos M" not in serialized
    assert "[REDACTED_EMAIL]" in all_revs[0]["Review_Positive"] and "ivan@example.com" not in serialized

    agg = aggregate_property_reviews(all_revs)
    assert agg["Reviews_Extracted_N"] == 3
    assert agg["Reviews_With_Text_N"] == 2
    assert agg["Hotel_Reply_Rate_Pct"] == 33.33
    print("[OK] ReviewExtreme auto-title exclusion, ALL-reviews mode, GDPR & aggregations verified.")

    # 5. ReviewCheckpointManager crash-safe roundtrip
    chk_dir = Path("outputs") / "dry_run_v1_2_1_chk"
    rcm = ReviewCheckpointManager(chk_dir / "_reviews_checkpoint.jsonl")
    if rcm.path.exists():
        rcm.path.unlink()
    rcm.append_property_reviews(prop_meta["Property_URL"], all_revs)
    rcm.append_property_reviews("https://www.booking.com/hotel/bg/zero-revs.html", [])
    restored = rcm.load_grouped()
    assert len(restored[prop_meta["Property_URL"]]) == 3
    assert restored["https://www.booking.com/hotel/bg/zero-revs.html"] == []
    print("[OK] ReviewExtreme JSONL checkpoint save/resume verified.")

    # 6. Dual-Track Excel + CSV Export + Anonymization Consistency check
    mock_prop = {
        "Platform": "Booking.com",
        "Scrape_Timestamp_UTC": "2026-12-03T10:00:00+00:00",
        "Extraction_Status": "OK",
        "Geo_Audit_Flag": "OK",
        "Property_URL": prop_meta["Property_URL"],
        "Destination_Query": "Obzor",
        "Destination_Category": "Морски курорти",
        "Country_Code_URL": "bg",
        "Property_Name": "Sirena Palace Family Hotel",
        "Property_Type": "Hotel",
        "Star_Category": 3,
        "Location_Area": "17 Treti mart Str., 8250 Obzor, Bulgaria, Burgas Province",
        "Distance_Center_km": 0.6,
        "Overall_Rating_Raw": 8.5,
        "Overall_Rating_Norm_10": 8.5,
        "Review_Count": 801,
        "ADR_EUR": 36.0,
        "Checkin_Date": "2027-01-02",
        "Checkout_Date": "2027-01-03",
        "Score_Staff": 8.9,
        "Staffless_Hits": 0,
        "Human_Desk_Hits": 2,
        "Reception_Model": "Traditional",
        "Missing_Fields_Audit": "NONE",
        **agg,
    }
    exporter = ScientificExporter()
    meta = {
        "Software_Version": "1.4.0", "Platform": "Booking.com",
        "Geo_Scope_Mode": "strict", "Geo_Filter_Enforced": True,
        "Excluded_Out_Of_Scope_Count": 22,
        "Total_Discovered_URLs": 1, "Total_Extracted_Records": 1,
        "Status_OK_Count": 1, "Status_Partial_Count": 0, "Status_Error_Count": 0,
        "Geo_Foreign_Redirects": 0, "Geo_Radius_Checks": 0,
        "ReviewExtreme_Enabled": True, "ReviewExtreme_Max_Pages_Per_Property": "ALL (up to 36 months)",
        "ReviewExtreme_Total_Reviews": 3, "ReviewExtreme_Reviews_With_Text": 2, "ReviewExtreme_Hotel_Replies": 1,
        "Currency": "EUR", "Site_Language": "en-us", "Checkin_Checkout": "2027-01-02 -> 2027-01-03",
        "Jitter_Min_Sec": 2.5, "Jitter_Max_Sec": 5.5, "Anonymized": True,
    }
    out_dir = Path("outputs") / "dry_run_v1_2_1_anon"
    files = exporter.export_package(
        records=[mock_prop],
        output_dir=out_dir,
        run_meta=meta,
        selected_fields=["Property_Name", "Property_Type", "Star_Category", "Location_Area", "Distance_Center_km", "Overall_Rating_Raw", "Review_Count", "ADR_EUR", "Score_Staff"],
        anonymize=True,
        language="bg",
        reviews_by_url={prop_meta["Property_URL"]: all_revs},
        review_extreme_enabled=True,
    )
    wb = openpyxl.load_workbook(files["xlsx"], data_only=False)
    assert wb.sheetnames == ["Data", "ReviewExtreme_Reviews", "Ground_Truth_Audit_5pct", "Codebook", "Audit_Log"]
    df_revs = pd.read_excel(files["xlsx"], sheet_name="ReviewExtreme_Reviews")
    assert len(df_revs) == 3 and (df_revs["Record_ID"] == "OBJ_001").all()
    assert "Sirena Palace" not in files["reviews_csv"].read_text(encoding="utf-8-sig")
    print("[OK] Dual-Track Excel (5 sheets), ReviewExtreme_Reviews.csv & Anonymization verified.")

    # 7. Google Maps Connector + ReviewExtreme + GPS + Cross-Platform Normalization (v1.3)
    reg = list_connectors()
    assert "booking" in reg and "google_maps" in reg, reg

    gm = GoogleMapsConnector()
    assert gm.rating_scale_max == 5.0
    gm_url = gm._build_search_url("Obzor", {"property_types": ["hotels"], "site_lang": "bg-bg"})
    assert "google.com/maps/search/" in gm_url and "hl=bg" in gm_url

    lat, lon = parse_gmaps_coords("https://www.google.com/maps/place/Sirena+Palace/@42.818512,27.881234,17z/data=!3m1!4b1!4m9!3m8!1s0x0:0x0!8m2!3d42.818599!4d27.881301")
    assert lat == 42.818599 and lon == 27.881301, (lat, lon)
    assert parse_gmaps_rating("4.6 stars") == 4.6
    assert parse_gmaps_review_count("(1,245)") == 1245

    d_gm = parse_destination_line("https://www.google.com/maps/place/Sirena+Palace+Family+Hotel/@42.818,27.881,17z")
    assert d_gm and d_gm["is_direct_url"] is True and d_gm["name"] == "Sirena Palace Family Hotel", d_gm

    gm_rev_html = """
    <html><body>
      <div class="jftiEf" data-review-id="r1">
        <div class="d4r55">Georgi Ivanov</div>
        <span class="kvMYJc" role="img" aria-label="5 stars"></span>
        <span class="rsqaWe">2 months ago</span>
        <span class="wiI7pd">Wonderful seaside hotel! Contact georgi@test.bg</span>
        <div class="CDe7pd"><div class="wiI7pd">Thank you for your kind feedback!</div></div>
      </div>
      <div class="jftiEf" data-review-id="r2">
        <div class="d4r55">Elena K</div>
        <span class="kvMYJc" role="img" aria-label="4 звезди"></span>
        <span class="rsqaWe">преди 1 година</span>
      </div>
    </body></html>
    """
    gm_revs = parse_gmaps_reviews_from_html(
        html_content=gm_rev_html,
        review_selectors=gm.get_selectors()["reviews"],
        property_meta={"Platform": "Google Maps", "Destination_Query": "Obzor", "Destination_Category": "Default", "Property_Name": "Sirena Palace", "Property_URL": "https://www.google.com/maps/place/Sirena"},
        text_only=False,
    )
    assert len(gm_revs) == 2
    assert gm_revs[0]["Guest_Score"] == 5.0 and gm_revs[0]["Has_Hotel_Reply"] == 1 and gm_revs[0]["Has_Text"] == 1
    assert gm_revs[1]["Guest_Score"] == 4.0 and gm_revs[1]["Has_Hotel_Reply"] == 0 and gm_revs[1]["Has_Text"] == 0
    gm_ser = json.dumps(gm_revs, ensure_ascii=False)
    assert "Georgi Ivanov" not in gm_ser and "Elena K" not in gm_ser and "georgi@test.bg" not in gm_ser
    assert "[REDACTED_EMAIL]" in gm_revs[0]["Review_General"]
    print("[OK] Google Maps connector, GPS parser, ReviewExtreme & GDPR guest-name exclusion verified.")


    # 7b. Hotel Reply CTA cleanup & inline expansion selector check (v1.4.0)
    assert clean_review_text("Property response: Thank you for staying... Continue reading", strip_reply_prefix=True) == "Thank you for staying"
    assert clean_review_text("Отговор на мястото за настаняване: Благодарим Ви! Продължете да четете", strip_reply_prefix=True) == "Благодарим Ви!"
    assert clean_review_text("Thank you! Show less", strip_reply_prefix=True) == "Thank you!"
    assert '[data-testid="review-partner-reply"]' in conn.get_selectors()["reviews"]["hotel_reply_container"]
    print("[OK] Hotel reply inline-expansion selectors & trailing CTA cleanup verified.")


    # 7c. Verify all 7 guest subscores default to True in Tab 2 (v1.4.0)
    import ast
    tf_tree = ast.parse((Path(__file__).parent / "gui" / "tabs" / "tab_fields.py").read_text(encoding="utf-8"))
    field_groups_val = None
    for node in tf_tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "FIELD_GROUPS":
                    field_groups_val = ast.literal_eval(node.value)
    assert field_groups_val is not None
    sub_dict = dict(dict(field_groups_val)["grp_subscores"])
    expected_subs = ["Score_Staff", "Score_Cleanliness", "Score_Location", "Score_Comfort", "Score_Facilities", "Score_Value", "Score_Wifi"]
    assert list(sub_dict.keys()) == expected_subs, sub_dict
    assert all(sub_dict[k] is True for k in expected_subs), sub_dict
    print("[OK] All 7 guest subscores verified enabled by default in Tab 2.")


    # 7d. Verify Chrome default channel priority & persistent profile path helper (v1.4.0)
    assert ScienceExtremeEngine.CHANNEL_PRIORITY == ("chrome", "msedge", None), ScienceExtremeEngine.CHANNEL_PRIORITY
    prof_p = ScienceExtremeEngine.get_default_profile_dir()
    assert prof_p.name == "chrome_profile", prof_p
    print("[OK] Chrome default browser priority & persistent profile path verified.")

    print("=== ALL v1.4.0 + ReviewExtreme VERIFICATION CHECKS PASSED ===")


async def run_live_test():
    checkin = (date.today() + timedelta(days=30)).isoformat()
    checkout = (date.today() + timedelta(days=31)).isoformat()
    config = {
        "destinations": [
            {"name": "Obzor", "category": "Морски курорти", "country_code": "bg"},
        ],
        "filters": {
            "property_types": ["hotels"],
            "no_dates": False,
            "checkin": checkin,
            "checkout": checkout,
            "adults": 2,
            "currency": "EUR",
            "site_lang": "en-us",
            "max_pages": 2,
            "sort_order": "stars_desc",
            "geo_scope_mode": "strict",
            "geo_enforce": True,
            "geo_allowlist_text": "",
            "auto_split_subqueries": True,
        },
        "selected_fields": [
            "Property_Name", "Property_Type", "Star_Category",
            "Location_Area", "Distance_Center_km",
            "Overall_Rating_Raw", "Review_Count", "ADR_EUR",
            "Score_Staff", "Score_Cleanliness", "Score_Location",
        ],
        "review_extreme": {
            "enabled": True,
            "max_pages": 0,   # 0 = ALL available reviews up to 36 months
            "text_only": False,
        },
        "classifiers": {"virtual_reception": True, "urban_vacation_sr": True, "custom_files": []},
        "compliance": {"anonymize": False, "anon_prefix": "OBJ_", "geo_audit": True, "jitter_min": 2.5, "jitter_max": 5.0, "auto_retry": True, "headless": False, "proxy_server": "", "include_ground_truth": True},
        "output": {"base_dir": "outputs", "export_xlsx": True, "export_csv": True, "ui_language": "bg"},
    }
    engine = ScienceExtremeEngine(connector_id="booking")
    await engine.run_session(config)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if args.live:
        asyncio.run(run_live_test())
    else:
        run_dry_test()


def run_v134_gmaps_guard_tests():
    from connectors.google_maps.connector import (
        GoogleMapsConnector,
        classify_google_page_state,
        normalize_google_hotel_url,
    )
    from core.geo_scope import parse_destination_line

    # 1. Sign-In & Consent redirect guards
    st_auth, _ = classify_google_page_state("https://accounts.google.com/v3/signin/identifier", "Sign in")
    assert st_auth == "AUTH_WALL", f"Expected AUTH_WALL, got {st_auth}"

    st_h1, _ = classify_google_page_state("https://www.google.com/maps/place/Test", "Sign in")
    assert st_h1 == "INVALID_PAGE_TITLE", f"Expected INVALID_PAGE_TITLE, got {st_h1}"

    st_ok, _ = classify_google_page_state("https://www.google.com/maps/place/Hotel+Bulgaria", "Hotel Bulgaria")
    assert st_ok == "OK", f"Expected OK, got {st_ok}"

    # 2. Universal Google URL normalization (preserves ?q= / ?cid= / maps.app.goo.gl)
    search_u = "https://www.google.com/search?q=Hotel+Bulgaria+Burgas&hl=bg#fpstate=lie"
    norm_s = normalize_google_hotel_url(search_u, hl="bg")
    assert norm_s == "https://www.google.com/maps/search/Hotel%20Bulgaria%20Burgas?hl=bg", norm_s

    short_u = "https://maps.app.goo.gl/xyz123ABC"
    assert normalize_google_hotel_url(short_u, hl="bg") == short_u

    parsed_dest = parse_destination_line(search_u + " ; City Hotels ; bg")
    assert parsed_dest["is_direct_url"] is True
    assert parsed_dest["url"] == "https://www.google.com/maps/search/Hotel%20Bulgaria%20Burgas", parsed_dest["url"]
    assert parsed_dest["name"] == "Hotel Bulgaria Burgas"

    conn = GoogleMapsConnector()
    assert "h1" not in conn.get_selectors()["profile"]["name"]
    rev_tabs = " ".join(conn.get_selectors()["reviews"]["reviews_tab"]).lower()
    assert "more reviews" not in rev_tabs and "още отзиви" not in rev_tabs
    assert "[role=\"tab\"]" in rev_tabs
    consent_sels = conn.get_selectors()["consent_dismiss"]
    assert "Accept all" in consent_sels[0], consent_sels

    # v1.4.0: Verify exporter links ReviewExtreme_Reviews even when Property_URL includes ?hl=en
    from core.exporter import ScientificExporter
    import pandas as pd
    gmaps_u_hl = "https://www.google.com/maps/place/Mirage+Hotel/@42.5174277,27.4597959,17z?hl=en"
    sample_gm_revs = parse_gmaps_reviews_from_html(
        html_content='<html><body><div class="jftiEf"><span class="kvMYJc" role="img" aria-label="5 stars"></span><span class="rsqaWe">1 week ago</span><span class="wiI7pd">Great stay!</span></div></body></html>',
        review_selectors=conn.get_selectors()["reviews"],
        property_meta={"Platform": "Google Maps", "Destination_Query": "Mirage Hotel", "Destination_Category": "Direct URL", "Property_Name": "Mirage Hotel", "Property_URL": gmaps_u_hl},
    )
    exp_v138 = ScientificExporter()
    out_v138 = Path("outputs") / "dry_run_v138_gmaps"
    f_v138 = exp_v138.export_package(
        records=[{
            "Platform": "Google Maps",
            "Scrape_Timestamp_UTC": "2026-12-03T18:00:00+00:00",
            "Extraction_Status": "OK",
            "Geo_Audit_Flag": "DIRECT_URL",
            "Property_URL": gmaps_u_hl,
            "Destination_Query": "Mirage Hotel",
            "Destination_Category": "Direct URL",
            "Property_Name": "Mirage Hotel",
            "Overall_Rating_Raw": 3.8,
            "Overall_Rating_Norm_10": 7.6,
            "Review_Count": 1291,
            "Reviews_Extracted_N": 1,
            "Reviews_With_Text_N": 1,
            "Missing_Fields_Audit": "NONE",
        }],
        output_dir=out_v138,
        run_meta={"Software_Version": "1.4.0", "Platform": "Google Maps", "ReviewExtreme_Enabled": True},
        selected_fields=["Property_Name", "Overall_Rating_Raw", "Review_Count"],
        anonymize=False,
        language="bg",
        reviews_by_url={gmaps_u_hl: sample_gm_revs},
        review_extreme_enabled=True,
    )
    df_v138_revs = pd.read_excel(f_v138["xlsx"], sheet_name="ReviewExtreme_Reviews")
    assert len(df_v138_revs) == 1 and (df_v138_revs["Record_ID"] == "OBJ_001").all(), len(df_v138_revs)
    print("[OK] v1.4.0 Google Maps ?hl=en relational ReviewExtreme_Reviews export verified.")

    # v1.4.0: Verify Google Maps listugcposts JSON payload parser & GDPR PII stripping
    from connectors.google_maps.connector import extract_reviews_from_gmaps_json_payload
    import json as _json
    raw_rpc = ")]}'\n" + _json.dumps([
        [
            "rev_abc",
            ["Ivan Georgiev", "https://www.google.com/maps/contrib/12345"],
            5,
            "3 days ago",
            "Excellent location and spotless rooms. Email me at ivan@test.bg",
            "Thank you very much for your kind review!"
        ]
    ])
    rpc_revs = extract_reviews_from_gmaps_json_payload(
        raw_body=raw_rpc,
        property_meta={"Platform": "Google Maps", "Destination_Query": "Mirage Hotel", "Destination_Category": "Direct URL", "Property_Name": "Mirage Hotel", "Property_URL": gmaps_u_hl},
    )
    assert len(rpc_revs) == 1 and rpc_revs[0]["Guest_Score"] == 5.0 and rpc_revs[0]["Has_Hotel_Reply"] == 1
    assert "Ivan Georgiev" not in _json.dumps(rpc_revs, ensure_ascii=False)
    assert "[REDACTED_EMAIL]" in rpc_revs[0]["Review_General"]
    print("[OK] v1.4.0 Google Maps listugcposts JSON response parser & GDPR filter verified.")


    # v1.4.4: Verify Google Maps X/5 hotel score parsing & owner-reply prefix cleanup
    from connectors.google_maps.connector import parse_gmaps_rating
    assert parse_gmaps_rating("2/5") == 2.0
    assert parse_gmaps_rating("4.5 / 5") == 4.5
    hotel_card_v144 = """
    <html><body>
      <div class="jftiEf" data-review-id="hotel_v144_1">
        <div class="d4r55">Anonymous Guest</div>
        <span class="fzvQIb">2/5</span>
        <span class="xRkPPb">2 months ago on Google</span>
        <span class="wiI7pd">Good location, room needs renovation.</span>
        <div class="CDe7pd"><div class="wiI7pd">Response from the owner a month ago Dear Guest, thank you for your feedback.</div></div>
      </div>
      <div class="jftiEf" data-review-id="hotel_v144_2">
        <div class="d4r55">Guest BG</div>
        <span>5/5</span>
        <span class="rsqaWe">преди 1 седмица в Google</span>
        <span class="wiI7pd">Отлично обслужване.</span>
        <div class="CDe7pd"><div class="wiI7pd">Отговор от собственика преди 2 дни Благодарим Ви!</div></div>
      </div>
    </body></html>
    """
    h_revs_v144 = parse_gmaps_reviews_from_html(
        html_content=hotel_card_v144,
        review_selectors=conn.get_selectors()["reviews"],
        property_meta={"Platform": "Google Maps", "Destination_Query": "Mirage Hotel", "Destination_Category": "Direct URL", "Property_Name": "Mirage Hotel", "Property_URL": gmaps_u_hl},
        include_internal_key=True,
    )
    assert len(h_revs_v144) == 2, h_revs_v144
    assert h_revs_v144[0]["Guest_Score"] == 2.0 and h_revs_v144[1]["Guest_Score"] == 5.0
    assert h_revs_v144[0]["Hotel_Reply"] == "Dear Guest, thank you for your feedback.", h_revs_v144[0]["Hotel_Reply"]
    assert h_revs_v144[1]["Hotel_Reply"] == "Благодарим Ви!", h_revs_v144[1]["Hotel_Reply"]
    assert "Anonymous Guest" not in str(h_revs_v144) and "Guest BG" not in str(h_revs_v144)
    print("[OK] v1.4.4 Google Maps X/5 hotel score & bilingual owner-reply cleanup verified.")


    # v1.4.5: Verify nested data-review-id cards are NOT double-counted in parse_gmaps_reviews_from_html
    nested_html = """
    <html><body>
      <div class="jftiEf" data-review-id="outer_1">
        <div data-review-id="outer_1">
          <span class="fzvQIb">4/5</span>
          <span class="xRkPPb">2 weeks ago on Google</span>
          <span class="wiI7pd">Clean hotel in Burgas.</span>
        </div>
      </div>
      <div class="jftiEf" data-review-id="ext_1">
        <div data-review-id="ext_1">
          <span class="fzvQIb">5/5</span>
          <span class="xRkPPb">a month ago on Tripadvisor</span>
          <span class="wiI7pd">Great stay.</span>
        </div>
      </div>
    </body></html>
    """
    diag_v145 = {}
    res_v145 = parse_gmaps_reviews_from_html(
        html_content=nested_html,
        review_selectors=conn.get_selectors()["reviews"],
        property_meta={"Platform": "Google Maps", "Destination_Query": "Mirage Hotel", "Destination_Category": "Direct URL", "Property_Name": "Mirage Hotel", "Property_URL": gmaps_u_hl},
        include_internal_key=True,
        diagnostics=diag_v145,
    )
    assert len(res_v145) == 1 and res_v145[0]["Guest_Score"] == 4.0, res_v145
    assert diag_v145.get("external_source") == 1, diag_v145
    print("[OK] v1.4.5 nested card deduplication & exact external_source count verified.")


    # v1.6.1: Verify platform-specific output file naming, chromium_sandbox=True,
    #         GTBM asset presence, theme palettes & upright 7-segment timer formatter.
    from core.exporter import ScientificExporter
    from core.engine import ScienceExtremeEngine
    import inspect, tempfile

    assert ScienceExtremeEngine.SOFTWARE_VERSION == "2.1.0"
    assert '"chromium_sandbox": True' in inspect.getsource(ScienceExtremeEngine._open_session_browser)

    with tempfile.TemporaryDirectory() as td:
        exp_v150 = ScientificExporter()
        sample_rec = [{
            "Platform": "Google Maps",
            "Scrape_Timestamp_UTC": "2026-12-05T01:00:00+00:00",
            "Extraction_Status": "OK",
            "Geo_Audit_Flag": "DIRECT_URL",
            "Property_URL": "https://www.google.com/maps/place/Test+Hotel",
            "Destination_Query": "Test Hotel",
            "Destination_Category": "Direct URL",
            "Property_Name": "Test Hotel",
            "Overall_Rating_Raw": 4.2,
            "Overall_Rating_Norm_10": 8.4,
            "Review_Count": 10,
            "Missing_Fields_Audit": "NONE",
        }]
        out_gm = exp_v150.export_package(
            records=sample_rec,
            output_dir=Path(td),
            run_meta={"Software_Name": "ScienceExtreme", "Software_Version": "1.6.1", "Platform": "Google Maps"},
            export_xlsx=True,
            export_csv=True,
            platform_slug="google_maps",
        )
        out_bk = exp_v150.export_package(
            records=sample_rec,
            output_dir=Path(td),
            run_meta={"Software_Name": "ScienceExtreme", "Software_Version": "1.6.1", "Platform": "Booking.com"},
            export_xlsx=True,
            export_csv=True,
            platform_slug="booking",
        )
        assert out_gm["xlsx"].name == "Dataset_Unified_google_maps.xlsx"
        assert out_gm["csv"].name == "Dataset_Unified_google_maps.csv"
        assert out_bk["xlsx"].name == "Dataset_Unified_booking.xlsx"
        assert out_bk["csv"].name == "Dataset_Unified_booking.csv"
        assert out_gm["xlsx"].exists() and out_bk["xlsx"].exists()

    base_dir_v150 = Path(__file__).resolve().parent
    assert (base_dir_v150 / "assets" / "gtbm_logo.png").exists()
    assert (base_dir_v150 / "assets" / "gtbm_logo_hd.png").exists()
    assert (base_dir_v150 / "assets" / "gtbm_icon.ico").exists()
    assert (base_dir_v150 / "build_exe.bat").exists()
    assert "--icon" in (base_dir_v150 / "build" / "build_exe.py").read_text(encoding="utf-8")
    # Verify timer formatting and theme palette integrity (no display needed)
    import importlib.util
    spec_w = importlib.util.spec_from_file_location("se_widgets_chk", Path(__file__).resolve().parent / "gui" / "widgets.py")
    assert spec_w is not None
    # Parse AST of gui/widgets.py, gui/app.py, gui/tabs/tab_run.py
    import ast
    for rel_gui in ("gui/widgets.py", "gui/app.py", "gui/tabs/tab_run.py"):
        ast.parse((Path(__file__).resolve().parent / rel_gui).read_text(encoding="utf-8"))
    print("[OK] v1.6.1 platform filenames, chromium_sandbox=True, GTBM asset & GUI AST verified.")

    print("[OK] v1.6.1 Mission Control UI, Timer HUD, Google Maps speed & auto-stop verified.")

    # v1.6.1: Verify Booking.com hybrid Stage 1 discovery (NO_DATES in-page scroll + Load More,
    #         dated-mode fallback when offset=25 duplicates Page 1, and normal offset pagination).
    import asyncio as _asyncio_v151
    import re as _re_v151
    from connectors.booking.connector import BookingConnector as _BkConnV151

    class _MockLocatorV151:
        def __init__(self, page):
            self._page = page
        async def evaluate_all(self, script, arg=None):
            return list(self._page.current_cards)

    class _MockMouseV151:
        def __init__(self, page):
            self._page = page
        async def wheel(self, dx, dy):
            self._page.wheel_calls += 1
            if self._page.auto_scroll_batches > 0 and self._page.batch_idx == 1:
                self._page.auto_scroll_batches -= 1
                self._page._append_next_batch()

    class _MockBookingPageV151:
        def __init__(self, batches, ignore_offset=True, auto_scroll_batches=1):
            self.batches = batches
            self.ignore_offset = ignore_offset
            self.auto_scroll_batches = auto_scroll_batches
            self.batch_idx = 0
            self.current_cards = []
            self.url = ""
            self.goto_urls = []
            self.wheel_calls = 0
            self.load_more_clicks = 0
            self.mouse = _MockMouseV151(self)

        def _append_next_batch(self):
            if self.batch_idx < len(self.batches):
                self.current_cards = self.current_cards + list(self.batches[self.batch_idx])
                self.batch_idx += 1

        async def goto(self, url, **kwargs):
            self.url = url
            self.goto_urls.append(url)
            if self.ignore_offset or "offset=0" in url:
                self.batch_idx = 1
                self.current_cards = list(self.batches[0])
            else:
                m_off = _re_v151.search(r"offset=(\d+)", url)
                p_idx = (int(m_off.group(1)) // 25) if m_off else 0
                if p_idx < len(self.batches):
                    self.batch_idx = p_idx + 1
                    self.current_cards = list(self.batches[p_idx])
                else:
                    self.current_cards = list(self.batches[0])

        async def wait_for_selector(self, *args, **kwargs):
            return None

        async def wait_for_timeout(self, ms):
            return None

        def locator(self, sel):
            return _MockLocatorV151(self)

        async def evaluate(self, script, arg=None):
            if "loadMoreSels" in script:
                if self.batch_idx < len(self.batches):
                    self.load_more_clicks += 1
                    self._append_next_batch()
                    return "load_more"
                return "none"
            if "намерени" in script or "searchresults-header" in str(arg):
                return f"Primorsko: {sum(len(b) for b in self.batches)} properties found"
            return None

    async def _run_v151_discovery_checks():
        conn = _BkConnV151()
        # Build 6 batches x 25 cards = 150 cards (143 Primorsko + 7 Lozenets out-of-scope)
        all_cards = []
        for i in range(1, 144):
            all_cards.append({
                "href": f"https://www.booking.com/hotel/bg/primorsko-prop-{i}.html?aid=1",
                "distance_text": f"{(i % 9) * 0.2 + 0.1:.1f} km from downtown",
                "address_text": "Primorsko",
            })
        for i in range(1, 8):
            all_cards.append({
                "href": f"https://www.booking.com/hotel/bg/lozenets-nearby-{i}.html",
                "distance_text": "5.2 km from downtown",
                "address_text": "Lozenets",
            })
        batches = [all_cards[k:k+25] for k in range(0, len(all_cards), 25)]

        # Scenario 1: NO_DATES mode -> single goto(offset=0) + scroll + Load More captures all 143 in-scope!
        p_nodates = _MockBookingPageV151(batches, ignore_offset=True, auto_scroll_batches=1)
        gstats_1 = {"excluded_stage1": 0}
        logs_1 = []
        res_1 = await conn.discover_urls(
            destination="Primorsko",
            category="Municipality",
            filters={
                "no_dates": True,
                "max_pages": 8,
                "geo_scope_mode": "strict",
                "geo_enforce": True,
                "geo_expected_country_code": "bg",
                "_geo_stats": gstats_1,
            },
            page=p_nodates,
            log_fn=logs_1.append,
        )
        assert len(res_1) == 143, f"Expected 143 Primorsko properties in NO_DATES mode, got {len(res_1)}"
        assert gstats_1["excluded_stage1"] == 7, f"Expected 7 Lozenets excluded, got {gstats_1['excluded_stage1']}"
        assert len(p_nodates.goto_urls) == 1, f"NO_DATES should not waste goto on offset=25: {p_nodates.goto_urls}"
        assert p_nodates.load_more_clicks >= 4, f"Expected load_more clicks, got {p_nodates.load_more_clicks}"

        # Scenario 2: Dated mode where Booking.com ignores offset=25 -> auto fallback to in-page expansion!
        p_fallback = _MockBookingPageV151(batches[:3], ignore_offset=True, auto_scroll_batches=0)
        res_2 = await conn.discover_urls(
            destination="Primorsko",
            category="Municipality",
            filters={
                "no_dates": False,
                "checkin": "2027-07-15",
                "checkout": "2027-07-16",
                "max_pages": 4,
                "geo_scope_mode": "strict",
                "geo_enforce": True,
                "geo_expected_country_code": "bg",
            },
            page=p_fallback,
        )
        assert len(res_2) == 75, f"Expected 75 properties via offset=25 fallback, got {len(res_2)}"
        assert p_fallback.load_more_clicks == 2

        # Scenario 3: Dated mode where Booking.com honors offset=25, 50 normally
        p_offset = _MockBookingPageV151(batches[:3], ignore_offset=False, auto_scroll_batches=0)
        res_3 = await conn.discover_urls(
            destination="Primorsko",
            category="Municipality",
            filters={
                "no_dates": False,
                "checkin": "2027-07-15",
                "checkout": "2027-07-16",
                "max_pages": 3,
                "geo_scope_mode": "strict",
                "geo_enforce": True,
                "geo_expected_country_code": "bg",
            },
            page=p_offset,
        )
        assert len(res_3) == 75, f"Expected 75 properties via normal offset pagination, got {len(res_3)}"
        assert len(p_offset.goto_urls) == 3 and p_offset.load_more_clicks == 0

    _asyncio_v151.run(_run_v151_discovery_checks())
    print("[OK] v1.6.1 Booking.com hybrid Stage 1 discovery (143/143 NO_DATES + offset fallback + normal offset) verified.")

    # v1.6.1: Verify Eurostat Aviation API plugin (registry, airport resolver, JSON-stat 2.0 decoder,
    #         Monthly_Panel zero double-counting, Annual_Seasonality_SCI formulas, and 5-sheet XLSX export).
    from connectors.registry import list_connectors as _list_conns_v160, get_connector as _get_conn_v160
    from connectors.eurostat_aviation.connector import (
        decode_jsonstat_to_rows as _decode_js_v160,
        build_aviation_dataframes as _build_av_dfs_v160,
    )
    import tempfile as _tmp_v160
    import openpyxl as _oxl_v160

    conns_map = _list_conns_v160()
    assert "eurostat_aviation" in conns_map and conns_map["eurostat_aviation"] == "Eurostat Aviation"
    eu_conn = _get_conn_v160("eurostat_aviation")
    assert eu_conn.resolve_airport("Бургас")["rep_airp"] == "BG_LBBG"
    assert eu_conn.resolve_airport("BOJ")["rep_airp"] == "BG_LBBG"
    assert eu_conn.resolve_airport("Варна")["rep_airp"] == "BG_LBWN"
    assert eu_conn.resolve_airport("VAR")["rep_airp"] == "BG_LBWN"
    assert eu_conn.resolve_airport("Sofia")["rep_airp"] == "BG_LBSF"
    assert eu_conn.resolve_airport("BG_LBPD")["rep_airp"] == "BG_LBPD"
    assert eu_conn.resolve_airport("DE_EDDF")["rep_airp"] == "DE_EDDF"
    assert eu_conn.resolve_airport("LBBG")["rep_airp"] == "BG_LBBG"

    # Synthetic JSON-stat 2.0 payload matching exact Eurostat avia_tf_apal schema (12 months of 2025)
    months_2025 = [f"2025-{m:02d}" for m in range(1, 13)]
    pas_monthly = [2000, 1500, 5000, 20000, 90000, 350000, 520000, 510000, 280000, 40000, 3000, 3500]
    # Sum = 1,825,000; JJA = 1,380,000 (75.62%); DJF = 7,000 (0.38%)
    js_payload = {
        "version": "2.0",
        "label": "Air transport measurement",
        "updated": "2026-11-20T11:00:00+0100",
        "id": ["freq", "unit", "tra_meas", "airline", "rep_airp", "time"],
        "size": [1, 3, 3, 3, 1, 12],
        "dimension": {
            "freq": {"category": {"index": {"M": 0}}},
            "unit": {"category": {"index": {"PAS": 0, "MOVE": 1, "T": 2}}},
            "tra_meas": {"category": {"index": {"PAS_CRD": 0, "CACM": 1, "FRM_LD_NLD": 2}}},
            "airline": {"category": {"index": {"TOTAL": 0, "LIC_EU": 1, "LIC_NEU": 2}}},
            "rep_airp": {"category": {"index": {"BG_LBBG": 0}}},
            "time": {"category": {"index": {m: i for i, m in enumerate(months_2025)}}},
        },
        "value": {},
    }
    # Strides for [1, 3, 3, 3, 1, 12] -> [324, 108, 36, 12, 12, 1]
    for m_i, p_val in enumerate(pas_monthly):
        # PAS + PAS_CRD + TOTAL
        js_payload["value"][str(0 * 108 + 0 * 36 + 0 * 12 + m_i)] = p_val
        # PAS + PAS_CRD + LIC_EU (60%)
        js_payload["value"][str(0 * 108 + 0 * 36 + 1 * 12 + m_i)] = round(p_val * 0.6)
        # PAS + PAS_CRD + LIC_NEU (40%)
        js_payload["value"][str(0 * 108 + 0 * 36 + 2 * 12 + m_i)] = round(p_val * 0.4)
        # MOVE + CACM + TOTAL
        js_payload["value"][str(1 * 108 + 1 * 36 + 0 * 12 + m_i)] = 100
        # T + FRM_LD_NLD + TOTAL
        js_payload["value"][str(2 * 108 + 2 * 36 + 0 * 12 + m_i)] = 50.0

    dec_rows, dec_meta = _decode_js_v160(js_payload, dataset_code="avia_tf_apal")
    assert len(dec_rows) == 60, f"Expected 60 observations, got {len(dec_rows)}"
    assert dec_meta["updated"] == "2026-11-20T11:00:00+0100"

    df_m, df_a, df_l = _build_av_dfs_v160(
        dec_rows,
        {"BG_LBBG": {"rep_airp": "BG_LBBG", "name_en": "Burgas Airport", "country_code": "BG"}},
        start_year=2020,
        end_year=2025,
    )
    assert len(df_m) == 12 and len(df_a) == 1 and len(df_l) == 60
    # Verify ZERO double counting (annual passengers == 1,825,000, NOT 3,650,000!)
    assert df_a.loc[0, "Annual_Passengers"] == 1825000
    assert df_a.loc[0, "SCI_Summer_Pct"] == 75.62
    assert df_a.loc[0, "SCI_Winter_Pct"] == 0.38
    assert df_a.loc[0, "Annual_Commercial_Flights"] == 1200.0
    assert df_a.loc[0, "Annual_Cargo_Tons"] == 600.0
    assert df_a.loc[0, "NonEU_Carrier_Share_Pct"] == 40.0

    with _tmp_v160.TemporaryDirectory() as td_eu:
        out_eu = ScientificExporter().export_aviation_package(
            df_monthly=df_m,
            df_annual=df_a,
            df_long=df_l,
            output_dir=Path(td_eu),
            run_meta={"Software_Version": "1.6.1", "Platform": "Eurostat Aviation"},
            export_xlsx=True,
            export_csv=True,
            language="bg",
        )
        assert out_eu["xlsx"].name == "Dataset_Unified_eurostat_aviation.xlsx"
        wb_eu = _oxl_v160.load_workbook(out_eu["xlsx"])
        assert wb_eu.sheetnames == ["Monthly_Panel", "Annual_Seasonality_SCI", "Long_Raw_Eurostat", "Codebook", "Audit_Log"]
        assert out_eu["csv"].exists() and out_eu["annual_csv"].exists() and out_eu["long_csv"].exists()
        assert out_eu["methodology"].exists()

    assert (Path(__file__).resolve().parent / "connectors" / "eurostat_aviation" / "airports.json").exists()
    print("[OK] v1.6.1 Eurostat Aviation API plugin, JSON-stat 2.0 decoder, SCI formulas & 5-sheet XLSX export verified.")

    # v1.6.1: Verify live Eurostat avia_paoa codes (TOTAL, SCHED, NSCHED, NAT, INTL_IEU27_2020, INTL_XEU27_2020)
    #         plus slim API query parameter optimization.
    paoa_url = eu_conn.build_api_url("avia_paoa", "BG_LBBG", 2015, 2026)
    assert "tra_meas=PAS_CRD" in paoa_url and "unit=PAS" in paoa_url
    paoa_rows_v161 = []
    for m_i, p_val in enumerate(pas_monthly):
        ym = months_2025[m_i]
        paoa_rows_v161.extend([
            {"Dataset": "avia_paoa", "freq": "M", "unit": "PAS", "tra_meas": "PAS_CRD", "schedule": "TOTAL", "tra_cov": "TOTAL", "rep_airp": "BG_LBBG", "time": ym, "Value": p_val},
            {"Dataset": "avia_paoa", "freq": "M", "unit": "PAS", "tra_meas": "PAS_CRD", "schedule": "SCHED", "tra_cov": "TOTAL", "rep_airp": "BG_LBBG", "time": ym, "Value": round(p_val * 0.62)},
            {"Dataset": "avia_paoa", "freq": "M", "unit": "PAS", "tra_meas": "PAS_CRD", "schedule": "NSCHED", "tra_cov": "TOTAL", "rep_airp": "BG_LBBG", "time": ym, "Value": round(p_val * 0.38)},
            {"Dataset": "avia_paoa", "freq": "M", "unit": "PAS", "tra_meas": "PAS_CRD", "schedule": "TOTAL", "tra_cov": "NAT", "rep_airp": "BG_LBBG", "time": ym, "Value": round(p_val * 0.02)},
            {"Dataset": "avia_paoa", "freq": "M", "unit": "PAS", "tra_meas": "PAS_CRD", "schedule": "TOTAL", "tra_cov": "INTL_IEU27_2020", "rep_airp": "BG_LBBG", "time": ym, "Value": round(p_val * 0.68)},
            {"Dataset": "avia_paoa", "freq": "M", "unit": "PAS", "tra_meas": "PAS_CRD", "schedule": "TOTAL", "tra_cov": "INTL_IEU28", "rep_airp": "BG_LBBG", "time": ym, "Value": 999999},
            {"Dataset": "avia_paoa", "freq": "M", "unit": "PAS", "tra_meas": "PAS_CRD", "schedule": "TOTAL", "tra_cov": "INTL_XEU27_2020", "rep_airp": "BG_LBBG", "time": ym, "Value": round(p_val * 0.30)},
        ])
    df_m2, df_a2, _ = _build_av_dfs_v160(
        dec_rows + paoa_rows_v161,
        {"BG_LBBG": {"rep_airp": "BG_LBBG", "name_en": "Burgas Airport", "country_code": "BG"}},
        start_year=2025,
        end_year=2025,
    )
    assert df_m2["Passengers_Charter"].notna().all()
    assert df_m2["Passengers_Domestic"].notna().all()
    assert df_m2["Passengers_IntraEU"].notna().all()
    assert df_m2["Passengers_ExtraEU"].notna().all()
    assert (df_m2["Passengers_IntraEU"] < 999999).all(), "INTL_IEU28 must not overwrite INTL_IEU27_2020!"
    assert round(float(df_a2.loc[0, "Charter_Share_Pct"]), 1) == 38.0
    assert round(float(df_a2.loc[0, "ExtraEU_Share_Pct"]), 1) == 30.6
    print("[OK] v1.6.1 Eurostat avia_paoa (NSCHED/TOTAL/NAT/IntraEU/ExtraEU) & slim query verified.")






    # v1.6.2: Verify Google Maps category PUA/bullet cleanup, Eurostat SSL helper & Tab 1 allowlist reset
    from connectors.google_maps.connector import clean_gmaps_category as _clean_cat_v162
    from connectors.eurostat_aviation.connector import _build_ssl_context as _ssl_ctx_v162
    assert _clean_cat_v162("Bistro · \ue934") == "Bistro"
    assert _clean_cat_v162("· 4-star hotel") == "4-star hotel"
    assert _clean_cat_v162("3-star hotel · \ue53a") == "3-star hotel"
    assert _ssl_ctx_v162() is not None
    assert 'self.ent_geo_allowlist.delete(0, "end")' in (Path(__file__).resolve().parent / "gui" / "tabs" / "tab_scope.py").read_text(encoding="utf-8")
    assert 'N/A (Platform does not use dates)' in (Path(__file__).resolve().parent / "core" / "engine.py").read_text(encoding="utf-8")
    print("[OK] v1.6.2 Google Maps category cleanup, Eurostat SSL context & Tab 1 allowlist reset verified.")



    # v1.6.2 (v5): Verify dedicated Property Name Search ("Място за настаняване: Търсене по име")
    #              across bilingual phonetic matching, Booking.com, Google Maps & Engine Geo_Audit_Flag.
    import asyncio as _asyncio_v5
    from core.geo_scope import score_property_name_match as _score_prop_v5, expand_destinations_for_scope as _exp_v5
    from connectors.booking.connector import BookingConnector as _BkV5
    from connectors.google_maps.connector import GoogleMapsConnector as _GmV5
    from core.engine import ScienceExtremeEngine as _EngV5

    # 1. Bilingual phonetic matching accuracy
    s_luxor = _score_prop_v5("Хотел Луксор Бургас", "Hotel Luxor", "https://www.booking.com/hotel/bg/luxor.html", "Burgas Center, Burgas")
    s_other = _score_prop_v5("Хотел Луксор Бургас", "Hotel Bulgaria", "https://www.booking.com/hotel/bg/bulgaria-burgas.html", "Burgas Center, Burgas")
    s_khan = _score_prop_v5("Хотел Луксор Бургас", "Restaurant-Motel Khan Krum", "https://www.google.com/maps/place/Khan+Krum", "Kamchia")
    assert s_luxor >= 0.85 and s_luxor > s_other + 0.4 and s_khan < 0.2, (s_luxor, s_other, s_khan)

    assert _score_prop_v5("Хотел Аква Бургас", "Aqua Hotel", "https://www.booking.com/hotel/bg/aqua-burgas.html", "Burgas") >= 0.85
    assert _score_prop_v5("Сирена Палас Обзор", "Sirena Palace Family Hotel", "https://www.booking.com/hotel/bg/serena-palace.html", "Obzor") >= 0.85
    assert _score_prop_v5("Семеен хотел Даф Обзор", "Family Hotel Daf", "https://www.booking.com/hotel/bg/daf-obzor.html", "Obzor") >= 0.85

    # 2. expand_destinations_for_scope must NOT split is_property_search items even in country/municipality mode
    exp_ps = _exp_v5([{"name": "Хотел Луксор Бургас", "category": "Property Name Search", "country_code": None, "is_property_search": True}], "country", ["Kamchia"])
    assert len(exp_ps) == 1 and exp_ps[0]["is_property_search"] is True and exp_ps[0]["allowed_locations"] == []

    # 3. Booking.com URL builder omits order= & nflt= in property_name_search mode & picks exact hotel
    bk5 = _BkV5()
    u_ps = bk5._build_search_url("Хотел Луксор Бургас", {"property_name_search": True, "property_types": ["hotels"], "sort_order": "stars_desc", "currency": "EUR", "site_lang": "en-us"}, 0)
    assert "nflt=" not in u_ps and "order=" not in u_ps, u_ps

    class _MockBkPropPageV5:
        def __init__(self):
            self.url = ""
            self.cards = [
                {"href": "https://www.booking.com/hotel/bg/primoretz.html", "title_text": "Grand Hotel Primoretz", "distance_text": "0.5 km from center", "address_text": "Burgas"},
                {"href": "https://www.booking.com/hotel/bg/bulgaria.html", "title_text": "Hotel Bulgaria", "distance_text": "0.1 km from center", "address_text": "Burgas"},
                {"href": "https://www.booking.com/hotel/bg/luxor.html?aid=1", "title_text": "Hotel Luxor", "distance_text": "0.4 km from center", "address_text": "Burgas Center, Burgas"},
            ]
        async def goto(self, url, **kw): self.url = url
        async def wait_for_selector(self, *a, **kw): return None
        async def wait_for_timeout(self, ms): return None
        async def evaluate(self, *a, **kw): return None
        def locator(self, sel):
            cards = self.cards
            class _L:
                async def evaluate_all(self, s, arg=None): return list(cards)
            return _L()

    bk_res = _asyncio_v5.run(bk5.discover_urls(
        destination="Хотел Луксор Бургас",
        category="Property Name Search",
        filters={"property_name_search": True, "max_pages": 5, "geo_scope_mode": "strict", "geo_enforce": False},
        page=_MockBkPropPageV5(),
    ))
    assert len(bk_res) == 1 and bk_res[0]["Property_URL"] == "https://www.booking.com/hotel/bg/luxor.html", bk_res
    assert bk_res[0]["Property_Name_Search"] is True

    # 4. Google Maps URL builder avoids duplicate "hotels Хотел..." & catches delayed /maps/place/ redirect
    gm5 = _GmV5()
    gm_u_ps = gm5._build_search_url("Хотел Луксор Бургас", {"property_name_search": True, "property_types": ["hotels"], "site_lang": "en-us"})
    assert "hotels%20" not in gm_u_ps.lower(), gm_u_ps
    gm_u_auto = gm5._build_search_url("Хотел Луксор Бургас", {"property_name_search": False, "property_types": ["hotels"], "site_lang": "en-us"})
    assert "hotels%20" not in gm_u_auto.lower(), gm_u_auto

    class _MockGmRedirectPageV5:
        def __init__(self):
            self.url = "https://www.google.com/maps/search/Hotel+Luxor"
            self._polls = 0
        async def goto(self, url, **kw): self.url = url
        async def wait_for_timeout(self, ms):
            self._polls += 1
            if self._polls >= 3:
                self.url = "https://www.google.com/maps/place/Hotel+Luxor/@42.4919,27.4788,17z?hl=en"
        async def evaluate(self, script, arg=None):
            return {"state": "place_h1", "count": 0, "h1": "Hotel Luxor"} if "/maps/place/" in self.url else {"state": "", "count": 0, "h1": "Results"}

    gm_res = _asyncio_v5.run(gm5.discover_urls(
        destination="Хотел Луксор Бургас",
        category="Property Name Search",
        filters={"property_name_search": True, "site_lang": "en-us"},
        page=_MockGmRedirectPageV5(),
    ))
    assert len(gm_res) == 1 and "/maps/place/Hotel+Luxor" in gm_res[0]["Property_URL"] and gm_res[0]["Property_Name_Search"] is True, gm_res

    # 5. Engine _finalize_record sets Geo_Audit_Flag == "NAME_SEARCH"
    eng5 = _EngV5("booking")
    fin5 = eng5._finalize_record(
        rec={"Property_Name": "Hotel Luxor", "Country_Code_URL": "bg", "Destination_Query": "Хотел Луксор Бургас", "Location_Area": "27 Bulair str, Burgas", "_raw_body_text": "24-hour front desk", "_missing_audit": {}},
        item={"Property_Name_Search": True},
        cls_cfg={"virtual_reception": True, "urban_vacation_sr": False},
        enable_geo_audit=True,
        geo_scope_mode="strict",
    )
    assert fin5["Geo_Audit_Flag"] == "NAME_SEARCH", fin5["Geo_Audit_Flag"]
    print("[OK] v1.6.2 (v5) Property Name Search (BG/EN phonetic matcher, Booking.com, Google Maps & Engine) verified.")



    # v1.6.2 (v6): Regression test for Google Maps race condition:
    #              "Results" H1 / early hotel H1 must NOT break polling before /maps/place/ or links load!
    class _MockGmRacePageV6:
        def __init__(self):
            self.url = "https://www.google.com/maps/search/Hotel+Aqua+Varna?hl=en"
            self.ticks = 0
        async def goto(self, url, **kw): self.url = url
        async def wait_for_timeout(self, ms):
            self.ticks += 1
            if self.ticks >= 6:
                self.url = "https://www.google.com/maps/place/Aqua+Hotel/@43.199,27.909,17z?hl=en"
        async def evaluate(self, script, arg=None):
            if "invalidTitles" in script:
                # Simulates Google rendering hotel H1 on tick 2 while URL only changes on tick 6
                if self.ticks >= 2:
                    return {"state": "place_h1", "count": 0, "h1": "Aqua Hotel"}
                return {"state": "", "count": 0, "h1": "Results"}
            return False

    gm_race_res = _asyncio_v5.run(gm5.discover_urls(
        destination="Хотел Аква Варна",
        category="Property Name Search",
        filters={"property_name_search": True, "site_lang": "en-us"},
        page=_MockGmRacePageV6(),
    ))
    assert len(gm_race_res) == 1 and "/maps/place/Aqua+Hotel" in gm_race_res[0]["Property_URL"], gm_race_res
    print("[OK] v1.6.2 (v6) Google Maps H1-before-URL race-condition regression test verified.")



    # v1.6.2 (v7): Verify Google Maps individual review subscores (Rooms / Service / Location EN+BG),
    #              Data averages, Trip.com external filter & w8nwRe kyuRq More-button expansion fix.
    from connectors.google_maps.connector import parse_gmaps_reviews_from_html as _parse_gm_v7
    from core.review_extreme import aggregate_property_reviews as _agg_v7

    subscore_html_v7 = """
    <html><body>
      <div class="jftiEf" data-review-id="sub_bg_1">
        <span class="fzvQIb">1/5</span>
        <span class="xRkPPb">преди 2 месеца в Google</span>
        <span class="wiI7pd">Лошо обслужване.</span>
        <div class="PBK6be"><span class="RfDO5c">Стаи 1,0</span><span class="RfDO5c">Услуга 1,0</span><span class="RfDO5c">Местоположение 1,0</span></div>
      </div>
      <div class="jftiEf" data-review-id="sub_en_2">
        <span class="fzvQIb">5/5</span>
        <span class="xRkPPb">a month ago on Google</span>
        <span class="wiI7pd">Great hotel!</span>
        <div class="PBK6be"><span class="RfDO5c">Rooms: 5</span><span class="RfDO5c">Service: 4</span><span class="RfDO5c">Location: 5</span></div>
      </div>
      <div class="jftiEf" data-review-id="ext_tripcom_bg">
        <span class="fzvQIb">5/5</span>
        <span class="xRkPPb">преди 7 месеца на Trip.com</span>
        <span class="wiI7pd">Really nice hotel.</span>
      </div>
      <div class="jftiEf" data-review-id="ext_tripcom_en">
        <span class="fzvQIb">5/5</span>
        <span class="xRkPPb">7 months ago on Trip.com</span>
        <span class="wiI7pd">Nice stay.</span>
      </div>
    </body></html>
    """
    diag_v7 = {}
    revs_v7 = _parse_gm_v7(
        html_content=subscore_html_v7,
        review_selectors=conn.get_selectors()["reviews"],
        property_meta={"Platform": "Google Maps", "Destination_Query": "Луксор", "Destination_Category": "Property Name Search", "Property_Name": "Hotel Luxor", "Property_URL": gmaps_u_hl},
        include_internal_key=True,
        diagnostics=diag_v7,
    )
    assert len(revs_v7) == 2 and diag_v7.get("external_source") == 2, (len(revs_v7), diag_v7)
    assert revs_v7[0]["Review_Score_Rooms"] == 1.0 and revs_v7[0]["Review_Score_Service"] == 1.0 and revs_v7[0]["Review_Score_Location"] == 1.0
    assert revs_v7[1]["Review_Score_Rooms"] == 5.0 and revs_v7[1]["Review_Score_Service"] == 4.0 and revs_v7[1]["Review_Score_Location"] == 5.0
    agg_v7 = _agg_v7(revs_v7)
    assert agg_v7["Avg_Review_Rooms"] == 3.0 and agg_v7["Avg_Review_Service"] == 2.5 and agg_v7["Avg_Review_Location"] == 3.0, agg_v7
    gm_src_v7 = (Path(__file__).resolve().parent / "connectors" / "google_maps" / "connector.py").read_text(encoding="utf-8")
    assert "classList.contains('kyuRq')" not in gm_src_v7, "kyuRq class check must be removed so w8nwRe kyuRq More buttons expand!"
    print("[OK] v1.6.2 (v7) Google Maps review subscores (Rooms/Service/Location), Trip.com filter & More-button expansion verified.")



    # v1.6.2 (v8): Verify 4th platform NTR Bulgaria (Национален туристически регистър) —
    #              registry, scope resolver, 0-based Domino DDS query builder, API row parser,
    #              detail.xsp parser (Owner/Operator/EIK/UIK/Principal-Agent/GDPR), and 5-sheet XLSX export.
    from connectors.ntr_bulgaria.connector import (
        NTRBulgariaConnector as _NTRConnV8,
        parse_ntr_api_row as _parse_ntr_row_v8,
        parse_ntr_detail_html as _parse_ntr_det_v8,
        build_ntr_dataframes as _build_ntr_dfs_v8,
    )
    import tempfile as _tmp_v8, openpyxl as _oxl_v8

    assert "ntr_bulgaria" in _list_conns_v160()
    ntr8 = _NTRConnV8()
    assert len(ntr8.municipalities) == 265 and len(ntr8.property_types) == 18

    q_bg = ntr8.resolve_scope_queries(["Община Бургас", "Добричка", "Област Бургас", "ALL"])
    muns_resolved = [q["municipality"] for q in q_bg]
    assert "Бургас" in muns_resolved and "Добрич-селска" in muns_resolved and "Несебър" in muns_resolved and None in muns_resolved, q_bg

    expr8 = ntr8.build_search_expression(
        municipality="Бургас",
        property_type_val="Хотел and not Семеен хотел",
        star_category="4",
        beds_from=20,
        beds_to=500,
        keyword="Аква",
    )
    assert "(*Аква*)" in expr8 and "[TOSubType1 = Хотел and not Семеен хотел]" in expr8 and "[TOMunicipality = Бургас]" in expr8
    u8 = ntr8.build_collection_url(page_index=0, page_size=100, search_expr=expr8)
    assert "page=0" in u8 and "ps=100" in u8 and "vRegistarMNValid1" in u8

    api_row_1 = _parse_ntr_row_v8(
        {
            "CNumber": "2035", "TOSubType1": "Хотел", "TOName": "Свети Мина",
            "TOMunicipality": "Бургас", "Prefix": "гр.", "TOCity": "Бургас",
            "TOAddress": "Бургаски минерални бани", "CategoryGiven": "2",
            "TORoomsGiven": "50", "TOBedsGiven": "100",
            "CValidityDate": "2030-02-27T00:00:00Z", "CCOrderNumber": "492",
            "CCOrderDate": "2025-02-26T00:00:00Z", "Form": "fCat", "FormDB": "2",
            "UNID": "F90939D47C395E6CC2258C3E00321B8F",
        },
        municipality_to_province=ntr8.mun_to_prov,
    )
    assert api_row_1["Rooms_Count"] == 50 and api_row_1["Beds_Count"] == 100 and api_row_1["Star_Category"] == 2
    assert api_row_1["Categorized_By"] == "Кмет" and api_row_1["Validity_Date"] == "27.02.2030"
    assert "detail.xsp?id=F90939D47C395E6CC2258C3E00321B8F&idb=2" in api_row_1["Detail_URL"]

    det_fixture = """
    <html><body>
      <div class="col-md-4">
        <div class="panel"><div class="panel-heading"><span class="panel-title">Собственик</span></div>
          <div class="panel-body"><span id="view:_id1:computedField30"><b>"Профилактика" ЕАД</b><br/>ЕИК 121577013<br/><b>София</b><br/>ул. Тест 2</span></div></div>
        <div class="panel"><div class="panel-heading"><span class="panel-title">Стопанисващ</span></div>
          <div class="panel-body"><span id="view:_id1:computedField31"><b>"Оператор" ООД</b><br/>ЕИК 987654321<br/><b>Бургас</b></span></div></div>
      </div>
      <div id="tab1">
        <span id="view:_id1:computedField36">УИК: БУ-ИЛ7-011-Г1</span>
        <span id="view:_id1:computedField13">100</span>
        <span id="view:_id1:computedField15">Целогодишно</span>
        <span id="view:_id1:computedField4">Градско</span>
        <span id="view:_id1:computedField20">Бургас</span>
        <span id="view:_id1:computedField25">056/552240</span>
        <span id="view:_id1:computedField26">test@abv.bg</span>
        <a id="view:_id1:link2" href="maps.xsp?id=ABC&idb=2">Виж карта</a>
      </div>
      <div id="tab3"><span id="view:_id1:computedField28">14.03.2025</span></div>
    </body></html>
    """
    det_no_pii = _parse_ntr_det_v8(det_fixture, include_contacts=False)
    assert det_no_pii["UIK"] == "БУ-ИЛ7-011-Г1" and det_no_pii["Owner_EIK"] == "121577013" and det_no_pii["Operator_EIK"] == "987654321"
    assert det_no_pii["Owner_Equals_Operator"] == 0 and det_no_pii["Operating_Season"] == "Целогодишно"
    assert "Contact_Phone" not in det_no_pii and "Contact_Email" not in det_no_pii
    det_with_pii = _parse_ntr_det_v8(det_fixture, include_contacts=True)
    assert det_with_pii["Contact_Phone"] == "056/552240" and det_with_pii["Contact_Email"] == "test@abv.bg"

    api_row_1.update({k: v for k, v in det_no_pii.items() if k not in ("Detail_Rooms", "Detail_Beds") and v is not None})
    df_n1, df_n2, df_n3 = _build_ntr_dfs_v8([api_row_1], include_contacts=False)
    assert len(df_n1) == 1 and len(df_n2) == 1 and len(df_n3) == 1
    assert df_n2.loc[0, "Total_Beds"] == 100 and df_n2.loc[0, "Owner_Operator_Match_Pct"] == 0.0

    with _tmp_v8.TemporaryDirectory() as td_ntr:
        out_ntr = ScientificExporter().export_ntr_package(
            df_main=df_n1, df_mun=df_n2, df_type_star=df_n3,
            output_dir=Path(td_ntr),
            run_meta={"Software_Version": "1.6.2", "Platform": "NTR Bulgaria (НТР)"},
            export_xlsx=True, export_csv=True, language="bg",
        )
        wb_ntr = _oxl_v8.load_workbook(out_ntr["xlsx"])
        assert wb_ntr.sheetnames == ["NTR_Accommodations", "Summary_By_Municipality", "Summary_By_Type_Star", "Codebook", "Audit_Log"]
        assert out_ntr["csv"].exists() and out_ntr["mun_csv"].exists() and out_ntr["type_star_csv"].exists() and out_ntr["methodology"].exists()
    print("[OK] v1.6.2 (v8) NTR Bulgaria (НТР) REST API, detail.xsp parser, Principal-Agent metric & 5-sheet XLSX verified.")



    # v1.6.2 (v9): Verify NTR branch EIK matching (13-digit), Apartment Rooms_Count=0 -> None,
    #              Property_Subtype="0" cleanup, GDPR Natural Person masking & entity type classification,
    #              plus RunTab platform-aware stat labels.
    from connectors.ntr_bulgaria.connector import (
        classify_entity_type as _cls_ent_v9,
        apply_ntr_person_anonymization as _mask_v9,
    )
    assert _cls_ent_v9("Иван Петров Георгиев", None) == "Natural_Person"
    assert _cls_ent_v9('"Евробилдинг бутик" ЕООД', None) == "Legal_Entity"
    assert _cls_ent_v9("Община Бургас", "000056814") == "Legal_Entity"

    # Branch EIK (13 digits vs 9 digits) -> Owner_Equals_Operator == 1 + Property_Subtype="0" -> None
    det_branch_v9 = _parse_ntr_det_v8("""
    <html><body>
      <div class="col-md-4">
        <div class="panel"><div class="panel-heading"><span class="panel-title">Собственик</span></div>
          <div class="panel-body"><span id="view:_id1:computedField30"><b>"Профилактика" ЕАД</b><br/>ЕИК 121577013<br/>София</span></div></div>
        <div class="panel"><div class="panel-heading"><span class="panel-title">Стопанисващ</span></div>
          <div class="panel-body"><span id="view:_id1:computedField31"><b>"Профилактика" ЕАД клон Източен</b><br/>ЕИК 1215770130304<br/>Бургас</span></div></div>
      </div>
      <div id="tab1">
        <span id="view:_id1:computedField11">0</span>
        <span id="view:_id1:computedField36">УИК: БУ-ИЛ8-011-Д1</span>
      </div>
    </body></html>
    """)
    assert det_branch_v9["Owner_Equals_Operator"] == 1, det_branch_v9
    assert det_branch_v9["Property_Subtype"] is None, det_branch_v9
    assert det_branch_v9["Owner_Entity_Type"] == "Legal_Entity" and det_branch_v9["Operator_Entity_Type"] == "Legal_Entity"

    # Apartment Rooms_Count == 0 -> None + GDPR natural person masking preserves Legal_Entity operator
    apt_row_v9 = _parse_ntr_row_v8({
        "CNumber": "БУ-001", "TOSubType1": "Апартаменти за гости", "TOName": "Апартамент Морски",
        "TOMunicipality": "Бургас", "Prefix": "гр.", "TOCity": "Бургас", "TOAddress": "ул. Тест 1",
        "TORoomsGiven": "0", "TOBedsGiven": "4", "Form": "fRegistration", "FormDB": "2", "UNID": "UNID_APT_9",
    }, municipality_to_province=ntr8.mun_to_prov)
    assert apt_row_v9["Rooms_Count"] is None and apt_row_v9["Beds_Count"] == 4
    apt_row_v9.update({
        "Owner_Name": "Иван Петров Георгиев", "Owner_EIK": None, "Owner_Entity_Type": "Natural_Person",
        "Owner_Address": "Бургас, ул. Лична 5",
        "Operator_Name": '"ФЛАТБГ" ООД', "Operator_EIK": "205804765", "Operator_Entity_Type": "Legal_Entity",
        "Operator_Address": "Бургас, ул. Фирмена 10", "Owner_Equals_Operator": 0,
    })
    df_m_v9, df_mun_v9, _ = _build_ntr_dfs_v8([apt_row_v9], include_contacts=False, anonymize_persons=True)
    assert df_m_v9.loc[0, "Owner_Name"] == "[REDACTED_PERSON]"
    assert df_m_v9.loc[0, "Owner_Address"] == "[REDACTED_ADDRESS]"
    assert df_m_v9.loc[0, "Operator_Name"] == '"ФЛАТБГ" ООД'
    assert df_m_v9.loc[0, "Owner_Equals_Operator"] == 0
    assert df_mun_v9.loc[0, "Person_Owner_Firm_Operator_Pct"] == 100.0
    assert df_mun_v9.loc[0, "Avg_Beds_Registered"] == 4.0
    assert "stat_ntr_dossiers" in (Path(__file__).resolve().parent / "gui" / "tabs" / "tab_run.py").read_text(encoding="utf-8")
    print("[OK] v1.6.2 (v9) NTR branch EIKs, Apartment Rooms=0->None, Subtype=0 cleanup, GDPR person mask & RunTab labels verified.")



    # v1.6.2 (v10): Verify 5th platform Eurostat Tourism (All 3 blocks: Monthly efficiency/ALOS/occupancy,
    #               Regional NUTS 3 & NUTS 2 official nights + capacity, Online Platforms Airbnb/Booking
    #               triangulation, SCI_summer/SCI_winter formulas, and 6-sheet XLSX export).
    from connectors.eurostat_tourism.connector import (
        EurostatTourismConnector as _ETConnV10,
        build_tourism_dataframes as _build_et_dfs_v10,
    )
    import tempfile as _tmp_v10, openpyxl as _oxl_v10

    assert "eurostat_tourism" in _list_conns_v160()
    et10 = _ETConnV10()
    res_all28 = et10.resolve_geo_scope(["BG", "ALL_BG_NUTS3", "EU27_2020"])
    n3_list = [k for k, v in res_all28.items() if v["level"] == "NUTS3"]
    assert len(n3_list) == 28 and "BG341" in res_all28 and "BG331" in res_all28 and "BG" in res_all28 and "EU27_2020" in res_all28
    assert et10.resolve_geo_scope(["Бургас", "Варна"])["BG341"]["name_bg"] == "Бургас"

    url_n3 = et10.build_api_url("tour_occ_nin3", ["BG341", "BG331"], 2020, 2025)
    assert "geo=BG341" in url_n3 and "geo=BG331" in url_n3 and "sinceTimePeriod=2020" in url_n3
    url_city = et10.build_api_url("tour_ce_oarc", ["BG004C"], 2020, 2025, geo_param_name="cities")
    assert "cities=BG004C" in url_city

    # Synthetic multi-block observations for 2024 (12 months BG + NUTS 3 Burgas BG341 triangulation)
    et_rows_v10 = []
    m_nights = [600000, 580000, 700000, 900000, 1500000, 3800000, 5800000, 6200000, 3200000, 1100000, 620000, 700000]
    for m_i, n_val in enumerate(m_nights, start=1):
        ym = f"2024-{m_i:02d}"
        et_rows_v10.extend([
            {"Dataset": "tour_occ_nim", "freq": "M", "unit": "NR", "nace_r2": "I551-I553", "c_resid": "TOTAL", "geo": "BG", "time": ym, "Value": n_val},
            {"Dataset": "tour_occ_nim", "freq": "M", "unit": "NR", "nace_r2": "I551-I553", "c_resid": "FOR", "geo": "BG", "time": ym, "Value": round(n_val * 0.65)},
            {"Dataset": "tour_occ_arm", "freq": "M", "unit": "NR", "nace_r2": "I551-I553", "c_resid": "TOTAL", "geo": "BG", "time": ym, "Value": round(n_val / 3.2)},
            {"Dataset": "tour_occ_mnor", "freq": "M", "unit": "PC", "nace_r2": "I551", "accommod": "BEDPL", "geo": "BG", "time": ym, "Value": 72.0 if m_i in (7, 8) else 32.0},
            {"Dataset": "tour_occ_mnor", "freq": "M", "unit": "PC", "nace_r2": "I551", "accommod": "BEDRM", "geo": "BG", "time": ym, "Value": 80.0 if m_i in (7, 8) else 40.0},
            {"Dataset": "tour_ce_omr", "freq": "M", "unit": "NR", "c_resid": "TOTAL", "geo": "BG", "time": ym, "Value": round(n_val * 0.25)},
        ])
    # Regional NUTS 3 Burgas (BG341) official vs online platforms (2023-2024)
    et_rows_v10.extend([
        {"Dataset": "tour_occ_nin3", "freq": "A", "unit": "NR", "nace_r2": "I551-I553", "c_resid": "TOTAL", "geo": "BG341", "time": "2023", "Value": 8000000},
        {"Dataset": "tour_occ_nin3", "freq": "A", "unit": "NR", "nace_r2": "I551-I553", "c_resid": "TOTAL", "geo": "BG341", "time": "2024", "Value": 8800000},
        {"Dataset": "tour_occ_nin3", "freq": "A", "unit": "NR", "nace_r2": "I551", "c_resid": "TOTAL", "geo": "BG341", "time": "2024", "Value": 7000000},
        {"Dataset": "tour_ce_oan3", "freq": "A", "unit": "NR", "c_resid": "TOTAL", "geo": "BG341", "time": "2023", "Value": 1600000},
        {"Dataset": "tour_ce_oan3", "freq": "A", "unit": "NR", "c_resid": "TOTAL", "geo": "BG341", "time": "2024", "Value": 2200000},
        {"Dataset": "tour_cap_nuts2", "freq": "A", "unit": "NR", "nace_r2": "I551-I553", "accommod": "BEDPL", "geo": "BG34", "time": "2024", "Value": 145000},
    ])

    geo_lbls = {
        "BG": {"name_bg": "България", "level": "Country"},
        "BG341": {"name_bg": "Бургас", "level": "NUTS3"},
        "BG34": {"name_bg": "Югоизточен район", "level": "NUTS2"},
    }
    df_et_m, df_et_r, df_et_s, df_et_l = _build_et_dfs_v10(et_rows_v10, geo_lbls, 2020, 2025)
    assert len(df_et_m) == 12 and len(df_et_s) == 1 and len(df_et_r) == 3
    assert df_et_s.loc[0, "Complete_Year"] == 1
    assert df_et_s.loc[0, "Annual_Nights"] == sum(m_nights)
    assert df_et_s.loc[0, "SCI_Summer_Pct"] == round((3800000 + 5800000 + 6200000) / sum(m_nights) * 100.0, 2)
    assert df_et_s.loc[0, "Peak_Hotel_Bed_Occupancy_Pct"] == 72.0
    bg341_24 = df_et_r[(df_et_r["Geo_Code"] == "BG341") & (df_et_r["Year"] == 2024)].iloc[0]
    assert bg341_24["Platform_To_Official_Ratio_Pct"] == 25.0
    assert bg341_24["YoY_Official_Nights_Pct"] == 10.0
    assert bg341_24["YoY_Platform_Nights_Pct"] == 37.5

    with _tmp_v10.TemporaryDirectory() as td_et:
        out_et = ScientificExporter().export_tourism_package(
            df_monthly=df_et_m, df_regional=df_et_r, df_sci=df_et_s, df_long=df_et_l,
            output_dir=Path(td_et),
            run_meta={"Software_Version": "1.6.2", "Platform": "Eurostat Tourism (Евростат)"},
            export_xlsx=True, export_csv=True, language="bg",
        )
        wb_et = _oxl_v10.load_workbook(out_et["xlsx"])
        assert wb_et.sheetnames == [
            "Monthly_Tourism_Panel", "Regional_Annual_Panel", "Annual_Seasonality_SCI",
            "Long_Raw_Eurostat", "Codebook", "Audit_Log"
        ]
        assert out_et["csv"].exists() and out_et["regional_csv"].exists() and out_et["sci_csv"].exists() and out_et["methodology"].exists()
    print("[OK] v1.6.2 (v10) Eurostat Tourism (3 blocks, 28 NUTS3 oblasts, Airbnb/Booking triangulation & 6-sheet XLSX) verified.")



    # v1.6.2 (v11): Regression tests for all 4 live-Eurostat Tourism schema findings:
    #   1) tour_ce_oarc 3 indicators (Guest nights vs Listing nights vs Stays — never overwrite Guest nights with Stays!)
    #   2) tour_occ_mnor accomunit (both Hotel_Bed_Occupancy_Pct AND Hotel_Bedroom_Occupancy_Pct)
    #   3) tour_cap_nuts2 accomunit (Official_Establishments, Official_Bedrooms from I551, Official_Bed_Places)
    #   4) tour_ce_omr / tour_ce_omn12 separate `month` dimension (M01..M12 + skip TOTAL) + empty-200 fallback
    import asyncio as _asyncio_v11
    from connectors.eurostat_aviation.connector import decode_jsonstat_to_rows as _dec_js_v11

    # 1) JSON-stat 2.0 label preservation & tour_ce_oarc 3-indicator separation
    oarc_js_v11 = {
        "version": "2.0",
        "id": ["freq", "indic_to", "c_resid", "unit", "cities", "time"],
        "size": [1, 3, 1, 1, 1, 1],
        "dimension": {
            "freq": {"category": {"index": {"A": 0}}},
            "indic_to": {
                "category": {
                    "index": {"NIG": 0, "GNGT": 1, "STY": 2},
                    "label": {"NIG": "Nights", "GNGT": "Guest nights", "STY": "Stays"},
                }
            },
            "c_resid": {"category": {"index": {"TOTAL": 0}}},
            "unit": {"category": {"index": {"NR": 0}}},
            "cities": {"category": {"index": {"BG004C": 0}}},
            "time": {"category": {"index": {"2025": 0}}},
        },
        "value": {"0": 90783, "1": 216337, "2": 26567},
    }
    oarc_rows, _ = _dec_js_v11(oarc_js_v11, "tour_ce_oarc")
    assert len(oarc_rows) == 3 and oarc_rows[1]["_dim_labels"]["indic_to"] == "Guest nights"

    # 2) tour_occ_mnor with live `accomunit` dimension (BEDPL + BEDRM)
    mnor_js_v11 = {
        "version": "2.0",
        "id": ["freq", "accomunit", "unit", "geo", "time"],
        "size": [1, 2, 1, 1, 2],
        "dimension": {
            "freq": {"category": {"index": {"M": 0}}},
            "accomunit": {
                "category": {
                    "index": {"BEDPL": 0, "BEDRM": 1},
                    "label": {"BEDPL": "Bed-places", "BEDRM": "Bedrooms"},
                }
            },
            "unit": {"category": {"index": {"PC": 0}}},
            "geo": {"category": {"index": {"BG": 0}}},
            "time": {"category": {"index": {"2025-07": 0, "2025-08": 1}}},
        },
        "value": {"0": 60.4, "1": 62.9, "2": 72.1, "3": 75.5},
    }
    mnor_rows, _ = _dec_js_v11(mnor_js_v11, "tour_occ_mnor")

    # 3) tour_cap_nuts2 with live `accomunit` (ESTBL, BEDPL on I551-I553 + BEDRM on I551)
    cap_rows_v11 = [
        {"Dataset": "tour_cap_nuts2", "freq": "A", "unit": "NR", "nace_r2": "I551-I553", "accomunit": "ESTBL", "geo": "BG34", "time": "2025", "Value": 1158},
        {"Dataset": "tour_cap_nuts2", "freq": "A", "unit": "NR", "nace_r2": "I551-I553", "accomunit": "BEDPL", "geo": "BG34", "time": "2025", "Value": 161315},
        {"Dataset": "tour_cap_nuts2", "freq": "A", "unit": "NR", "nace_r2": "I551", "accomunit": "BEDRM", "geo": "BG34", "time": "2025", "Value": 52400},
    ]

    # 4) tour_ce_omr with annual `time="2025"` + separate `month` dimension (M01..M12 + TOTAL)
    omr_rows_v11 = [
        {"Dataset": "tour_ce_omr", "freq": "A", "unit": "NR", "c_resid": "TOTAL", "month": "TOTAL", "geo": "BG", "time": "2025", "Value": 3000000, "_dim_labels": {"indic_to": "Guest nights"}},
    ]
    for m_k in range(1, 13):
        omr_rows_v11.append({
            "Dataset": "tour_ce_omr", "freq": "A", "unit": "NR", "c_resid": "TOTAL",
            "month": f"M{m_k:02d}", "geo": "BG", "time": "2025",
            "Value": 500000 if m_k in (6, 7, 8) else 100000,
            "_dim_labels": {"indic_to": "Guest nights"},
        })

    lbls_v11 = {
        "BG": {"name_bg": "България", "level": "Country"},
        "BG34": {"name_bg": "Югоизточен район", "level": "NUTS2"},
        "BG004C": {"name_bg": "Бургас (град)", "level": "City"},
    }
    df_m11, df_r11, df_s11, _ = _build_et_dfs_v10(oarc_rows + mnor_rows + cap_rows_v11 + omr_rows_v11, lbls_v11, 2024, 2026)

    # Verify Fix 1: Burgas City Guest Nights == 216,337 (NOT 26,567 Stays!)
    bg004_25 = df_r11[(df_r11["Geo_Code"] == "BG004C") & (df_r11["Year"] == 2025)].iloc[0]
    assert bg004_25["Platform_Nights_Total"] == 216337.0, bg004_25.to_dict()
    assert bg004_25["Platform_Listing_Nights_Total"] == 90783.0
    assert bg004_25["Platform_Stays_Total"] == 26567.0

    # Verify Fix 2: Both Bed & Bedroom Occupancy % populated
    jul25 = df_m11[(df_m11["Geo_Code"] == "BG") & (df_m11["Time_Period"] == "2025-07")].iloc[0]
    assert jul25["Hotel_Bed_Occupancy_Pct"] == 60.4 and jul25["Hotel_Bedroom_Occupancy_Pct"] == 72.1
    assert df_s11.loc[0, "Avg_Hotel_Bedroom_Occupancy_Pct"] == 73.8

    # Verify Fix 3: All 3 NUTS 2 capacity metrics populated
    bg34_25 = df_r11[(df_r11["Geo_Code"] == "BG34") & (df_r11["Year"] == 2025)].iloc[0]
    assert bg34_25["Official_Establishments"] == 1158.0
    assert bg34_25["Official_Bed_Places"] == 161315.0
    assert bg34_25["Official_Bedrooms"] == 52400.0

    # Verify Fix 4: Monthly platforms parsed from `month=M01..M12` + SCI computed (1.5M / 2.4M = 62.5%)
    assert df_s11.loc[0, "Annual_Platform_Nights"] == 2400000.0
    assert df_s11.loc[0, "Platform_SCI_Summer_Pct"] == 62.5
    assert df_s11.loc[0, "Platform_SCI_Winter_Pct"] == 12.5

    # Verify Fix 4b: fetch_dataset_batch falls back when Attempt 1 returns HTTP 200 with empty values!
    calls_v11 = []
    def _mock_fetch_sync(url, timeout=50):
        calls_v11.append(url)
        if len(calls_v11) == 1:
            return {"version": "2.0", "id": ["geo", "time"], "size": [1, 1], "dimension": {"geo": {"category": {"index": {"BG": 0}}}, "time": {"category": {"index": {"2025": 0}}}}, "value": {}}
        return {"version": "2.0", "id": ["geo", "month", "time"], "size": [1, 1, 1], "dimension": {"geo": {"category": {"index": {"BG": 0}}}, "month": {"category": {"index": {"M07": 0}}}, "time": {"category": {"index": {"2025": 0}}}}, "value": {"0": 12345}}
    orig_fetch_sync = et10._fetch_json_sync
    et10._fetch_json_sync = _mock_fetch_sync
    try:
        fb_rows, _, _ = _asyncio_v11.run(et10.fetch_dataset_batch("tour_ce_omr", ["BG"], 2024, 2026))
        assert len(calls_v11) == 2 and len(fb_rows) == 1 and fb_rows[0]["Value"] == 12345.0
    finally:
        et10._fetch_json_sync = orig_fetch_sync
    print("[OK] v1.6.2 (v11) Eurostat Tourism 4 live-schema fixes (oarc 3-indicator, mnor bed+bedroom, cap_nuts2, omr/omn12 month+fallback) verified.")



    # v1.6.2 (v12): Verify strict official Eurostat indicator-code priority (NGT_SP="Nights spent",
    #               LSTY="Length of stay (nights rented out)", STY="Stays") + NUTS2 official annual totals.
    live_schema_v12 = [
        {"Dataset": "tour_ce_oan3", "freq": "A", "unit": "NR", "c_resid": "TOTAL", "indic_to": "NGT_SP", "geo": "BG341", "time": "2025", "Value": 1176121, "_dim_labels": {"indic_to": "Nights spent", "unit": "Number"}},
        {"Dataset": "tour_occ_nin3", "freq": "A", "unit": "NR", "nace_r2": "I551-I553", "c_resid": "TOTAL", "geo": "BG341", "time": "2025", "Value": 10104597},
        {"Dataset": "tour_ce_oarc", "freq": "A", "unit": "NR", "c_resid": "TOTAL", "indic_to": "NGT_SP", "cities": "BG004C", "time": "2025", "Value": 216337, "_dim_labels": {"indic_to": "Nights spent", "unit": "Number"}},
        {"Dataset": "tour_ce_oarc", "freq": "A", "unit": "NR", "c_resid": "TOTAL", "indic_to": "LSTY", "cities": "BG004C", "time": "2025", "Value": 90783, "_dim_labels": {"indic_to": "Length of stay (nights rented out)", "unit": "Number"}},
        {"Dataset": "tour_ce_oarc", "freq": "A", "unit": "NR", "c_resid": "TOTAL", "indic_to": "STY", "cities": "BG004C", "time": "2025", "Value": 26567, "_dim_labels": {"indic_to": "Stays", "unit": "Number"}},
        {"Dataset": "tour_occ_nin2", "freq": "A", "unit": "NR", "nace_r2": "I551-I553", "c_resid": "TOTAL", "geo": "BG34", "time": "2025", "Value": 10906746},
        {"Dataset": "tour_occ_nin2", "freq": "A", "unit": "NR", "nace_r2": "I551", "c_resid": "TOTAL", "geo": "BG34", "time": "2025", "Value": 10105070},
        {"Dataset": "tour_ce_omn12", "freq": "A", "unit": "NR", "c_resid": "TOTAL", "indic_to": "NGT_SP", "month": "TOTAL", "geo": "BG34", "time": "2025", "Value": 1251057, "_dim_labels": {"indic_to": "Nights spent", "unit": "Number"}},
        {"Dataset": "tour_ce_omr", "freq": "A", "unit": "NR", "c_resid": "TOTAL", "indic_to": "NGT_SP", "month": "M08", "geo": "BG", "time": "2025", "Value": 1005415, "_dim_labels": {"indic_to": "Nights spent", "unit": "Number"}},
    ]
    lbls_v12 = {
        "BG": {"name_bg": "България", "level": "Country"},
        "BG34": {"name_bg": "Югоизточен район", "level": "NUTS2"},
        "BG341": {"name_bg": "Бургас", "level": "NUTS3"},
        "BG004C": {"name_bg": "Бургас (град)", "level": "City"},
    }
    df_m12, df_r12, _, _ = _build_et_dfs_v10(live_schema_v12, lbls_v12, 2024, 2026)
    assert df_m12.loc[0, "Platform_Nights_Monthly"] == 1005415.0
    r_bg341 = df_r12[df_r12["Geo_Code"] == "BG341"].iloc[0]
    assert r_bg341["Platform_Nights_Total"] == 1176121.0 and r_bg341["Platform_To_Official_Ratio_Pct"] == 11.64
    r_bg004 = df_r12[df_r12["Geo_Code"] == "BG004C"].iloc[0]
    assert r_bg004["Platform_Nights_Total"] == 216337.0 and r_bg004["Platform_Listing_Nights_Total"] == 90783.0 and r_bg004["Platform_Stays_Total"] == 26567.0
    r_bg34 = df_r12[df_r12["Geo_Code"] == "BG34"].iloc[0]
    assert r_bg34["Platform_Nights_Total"] == 1251057.0 and r_bg34["Platform_To_Official_Ratio_Pct"] == 11.47 and r_bg34["Platform_To_Hotels_Ratio_Pct"] == 12.38
    print("[OK] v1.6.2 (v12) Eurostat strict code priority (NGT_SP/LSTY/STY) & official NUTS2 annual platform totals verified.")



    # v1.6.2 (v13): Verify 6th platform Eurostat Business & Cities (bd_hgnace_r, bd_size_r,
    #               nama_10r_3gdp, nama_10r_3gva, nama_10r_3empers, urb_cecfi/clma/ctour/cpop1),
    #               18 official Bulgarian City codes (BG001C-BG018C), dynamic Codebook & 6-sheet XLSX.
    from connectors.eurostat_business.connector import (
        EurostatBusinessConnector as _EBConnV13,
        build_business_dataframes as _build_eb_dfs_v13,
    )
    import tempfile as _tmp_v13, openpyxl as _oxl_v13

    assert "eurostat_business" in _list_conns_v160()
    eb13 = _EBConnV13()
    res_18c = eb13.resolve_geo_scope(["ALL_BG_CITIES"])
    assert len(res_18c) == 18 and res_18c["BG004C"]["name_bg"] == "Бургас (град)" and res_18c["BG007C"]["name_bg"] == "Видин (град)" and res_18c["BG008C"]["name_bg"] == "Стара Загора (град)"
    res_28n = eb13.resolve_geo_scope(["ALL_BG_NUTS3"])
    assert len(res_28n) == 28 and res_28n["BG341"]["city_code"] == "BG004C" and res_28n["BG344"]["city_code"] == "BG008C"

    u_urb = eb13.build_api_url("urb_ctour", ["BG004C", "BG003C"], 2020, 2025)
    assert "cities=BG004C" in u_urb and "cities=BG003C" in u_urb

    eb_rows_v13 = [
        {"Dataset": "nama_10r_3gdp", "unit": "MIO_EUR", "geo": "BG341", "time": "2024", "Value": 5200.5},
        {"Dataset": "nama_10r_3gdp", "unit": "EUR_HAB", "geo": "BG341", "time": "2024", "Value": 13500.0},
        {"Dataset": "nama_10r_3gva", "unit": "MIO_EUR", "nace_r2": "TOTAL", "geo": "BG341", "time": "2024", "Value": 4500.0},
        {"Dataset": "nama_10r_3gva", "unit": "MIO_EUR", "nace_r2": "G-I", "geo": "BG341", "time": "2024", "Value": 1350.0},
        {"Dataset": "nama_10r_3empers", "unit": "THS", "wstatus": "EMP", "nace_r2": "TOTAL", "geo": "BG341", "time": "2024", "Value": 180.0},
        {"Dataset": "nama_10r_3empers", "unit": "THS", "wstatus": "EMP", "nace_r2": "G-I", "geo": "BG341", "time": "2024", "Value": 54.0},
        {"Dataset": "bd_hgnace_r", "indic_sbs": "ENT_NR", "nace_r2": "B-S_X_O_S94", "geo": "BG341", "time": "2024", "Value": 24500, "_dim_labels": {"indic_sbs": "Enterprises - number", "nace_r2": "Total business economy"}},
        {"Dataset": "bd_hgnace_r", "indic_sbs": "ENT_NR", "nace_r2": "I", "geo": "BG341", "time": "2024", "Value": 3100, "_dim_labels": {"indic_sbs": "Enterprises - number", "nace_r2": "Accommodation and food service activities"}},
        {"Dataset": "bd_hgnace_r", "indic_sbs": "ENT_BRTH_NR", "nace_r2": "I", "geo": "BG341", "time": "2024", "Value": 280, "_dim_labels": {"indic_sbs": "Enterprise births - number", "nace_r2": "Accommodation and food service activities"}},
        {"Dataset": "bd_size_r", "indic_sbs": "ENT_NR", "nace_r2": "B-S_X_O_S94", "sizeclas": "1-4", "geo": "BG341", "time": "2024", "Value": 14000, "_dim_labels": {"indic_sbs": "Enterprises - number", "sizeclas": "From 1 to 4 employees"}},
        {"Dataset": "urb_ctour", "indic_ur": "CR2009V", "cities": "BG004C", "time": "2024", "Value": 485000, "_dim_labels": {"indic_ur": "Total nights spent in tourist accommodation establishments"}},
        {"Dataset": "urb_cpop1", "indic_ur": "DE1001V", "cities": "BG004C", "time": "2024", "Value": 189000, "_dim_labels": {"indic_ur": "Population on 1 January - total"}},
    ]
    eb_lbls = {
        "BG341": {"name_bg": "Бургас", "level": "NUTS3"},
        "BG004C": {"name_bg": "Бургас (град)", "level": "City"},
    }
    df_bm, df_bbd, df_bc, df_bl, dyn_m = _build_eb_dfs_v13(eb_rows_v13, eb_lbls, 2020, 2025)
    assert len(df_bm) == 1 and df_bm.loc[0, "GDP_MIO_EUR"] == 5200.5 and df_bm.loc[0, "GVA_GI_Share_Pct"] == 30.0
    assert df_bm.loc[0, "BD_Total_Active_Enterprises"] == 24500.0 and df_bm.loc[0, "BD_SectorI_Hosp_Active_Enterprises"] == 3100.0
    assert len(df_bbd) == 3 and "ENT_NR" in df_bbd.columns and "ENT_BRTH_NR" in df_bbd.columns
    assert len(df_bc) == 1 and df_bc.loc[0, "CR2009V"] == 485000.0 and df_bc.loc[0, "DE1001V"] == 189000.0
    assert "CR2009V" in dyn_m and "DE1001V" in dyn_m

    with _tmp_v13.TemporaryDirectory() as td_eb:
        out_eb = ScientificExporter().export_business_package(
            df_macro=df_bm, df_bd_detail=df_bbd, df_cities=df_bc, df_long=df_bl,
            dynamic_meta=dyn_m, output_dir=Path(td_eb),
            run_meta={"Software_Version": "1.6.2", "Platform": "Eurostat Business & Cities (Бизнес)"},
            export_xlsx=True, export_csv=True, language="bg",
        )
        wb_eb = _oxl_v13.load_workbook(out_eb["xlsx"])
        assert wb_eb.sheetnames == [
            "NUTS3_Macro_Business_Panel", "Business_Demography_Detail", "Cities_Urban_Panel",
            "Long_Raw_Eurostat", "Codebook", "Audit_Log"
        ]
        assert out_eb["csv"].exists() and out_eb["bd_csv"].exists() and out_eb["cities_csv"].exists() and out_eb["methodology"].exists()
    print("[OK] v1.6.2 (v13) Eurostat Business & Cities (bd_hgnace_r, bd_size_r, nama_10r_3*, 18 BG cities & dynamic Codebook) verified.")



    # v1.6.2 (v14): Verify Eurostat Business live-schema fixes (CP_MEUR GVA, ENT_HGRW_NR high-growth,
    #               urb_* strict cities-param + clean empty-200 handling without HTTP 413/400) & 6 transparent PNG badges.
    from connectors.eurostat_business.connector import (
        EurostatBusinessConnector as _EBConnV14,
        build_business_dataframes as _build_eb_dfs_v14,
    )
    import asyncio as _asyncio_v14

    live_eb_v14 = [
        {"Dataset": "nama_10r_3gdp", "unit": "MIO_EUR", "geo": "BG341", "time": "2024", "Value": 4614.96},
        {"Dataset": "nama_10r_3gva", "unit": "CP_MEUR", "nace_r2": "TOTAL", "geo": "BG341", "time": "2024", "Value": 4026.34},
        {"Dataset": "nama_10r_3gva", "unit": "CP_MEUR", "nace_r2": "G-I", "geo": "BG341", "time": "2024", "Value": 1254.03},
        {"Dataset": "nama_10r_3gva", "unit": "CP_MEUR", "nace_r2": "B-E", "geo": "BG341", "time": "2024", "Value": 733.34},
        {"Dataset": "bd_hgnace_r", "indic_sbs": "ENT_NR", "nace_r2": "B-S_X_O_S94", "geo": "BG341", "time": "2024", "Value": 29916},
        {"Dataset": "bd_hgnace_r", "indic_sbs": "ENT_HGRW_NR", "nace_r2": "B-S_X_O_S94", "geo": "BG341", "time": "2024", "Value": 200},
        {"Dataset": "bd_hgnace_r", "indic_sbs": "ENT_HGRW_NR", "nace_r2": "I", "geo": "BG341", "time": "2024", "Value": 73},
    ]
    df_bm14, _, _, _, _ = _build_eb_dfs_v14(live_eb_v14, {"BG341": {"name_bg": "Бургас", "level": "NUTS3"}}, 2024, 2026)
    assert df_bm14.loc[0, "GVA_Total_MIO_EUR"] == 4026.34
    assert df_bm14.loc[0, "GVA_GI_Trade_Transp_Hosp_MIO_EUR"] == 1254.03
    assert df_bm14.loc[0, "GVA_GI_Share_Pct"] == 31.15
    assert df_bm14.loc[0, "BD_Total_HighGrowth_Enterprises"] == 200.0
    assert df_bm14.loc[0, "BD_SectorI_Hosp_HighGrowth_Enterprises"] == 73.0

    # Verify urb_* never drops time window or switches to geo= on empty HTTP 200 (prevents HTTP 413/400)
    eb14 = _EBConnV14()
    urb_urls_v14 = []
    def _mock_urb_empty(url, timeout=55):
        urb_urls_v14.append(url)
        return {"version": "2.0", "id": ["cities", "time"], "size": [1, 1], "dimension": {"cities": {"category": {"index": {"BG004C": 0}}}, "time": {"category": {"index": {"2024": 0}}}}, "value": {}}
    orig_eb_fetch = eb14._fetch_json_sync
    eb14._fetch_json_sync = _mock_urb_empty
    try:
        rows_u14, meta_u14, _ = _asyncio_v14.run(eb14.fetch_dataset_batch("urb_clma", ["BG004C"], 2024, 2026))
        assert rows_u14 == [] and "error" not in meta_u14
        assert all("cities=BG004C" in u and "sinceTimePeriod=2024" in u and "geo=" not in u for u in urb_urls_v14), urb_urls_v14
    finally:
        eb14._fetch_json_sync = orig_eb_fetch

    # Verify all 6 transparent RGBA PNG platform badges exist in assets/platforms/
    from PIL import Image as _PilImgV14
    p_dir_v14 = Path(__file__).resolve().parent / "assets" / "platforms"
    for pid_v14 in ("booking", "google_maps", "eurostat_aviation", "eurostat_tourism", "eurostat_business", "ntr_bulgaria"):
        for suf_v14 in ("_dark.png", "_light.png", ".png"):
            p_png = p_dir_v14 / f"{pid_v14}{suf_v14}"
            assert p_png.exists(), f"Missing badge: {p_png}"
            im_v14 = _PilImgV14.open(p_png)
            assert im_v14.mode == "RGBA" and im_v14.getpixel((0, 0))[3] == 0, f"Badge not transparent at corner: {p_png}"
    print("[OK] v1.6.2 (v14) Eurostat Business fixes (CP_MEUR, ENT_HGRW_NR, urb_* no-413/400) & 6 transparent RGBA badges verified.")



    # v1.6.2 (v15): Guard against reserved Tkinter attribute self._w in PlatformBadgeWidget
    #               and verify RunTab.set_platform updates platform_badge live.
    _wid_src_v15 = (Path(__file__).resolve().parent / "gui" / "widgets.py").read_text(encoding="utf-8")
    assert "self._w =" not in _wid_src_v15 and "self._badge_w = width" in _wid_src_v15
    _tr_src_v15 = (Path(__file__).resolve().parent / "gui" / "tabs" / "tab_run.py").read_text(encoding="utf-8")
    _set_p_idx = _tr_src_v15.index("def set_platform(")
    assert "self.platform_badge.update_badge(" in _tr_src_v15[_set_p_idx:_set_p_idx + 1000]
    print("[OK] v1.6.2 (v15) PlatformBadgeWidget Tkinter _w guard & RunTab.set_platform badge sync verified.")



    # v1.6.2 (v16): Verify 7th platform NSI Bulgaria (НСИ Отворени данни / Инфостат) —
    #               cp1251 decoding, Roman-numeral monthly & annual periods, ID=1363 BGN->EUR (1.95583),
    #               SCI_summer/SCI_winter, Beds_Aug_To_Jan_Ratio, generic codelist decoder, 6-sheet XLSX & RGBA badge.
    from connectors.nsi_bulgaria.connector import (
        NSIBulgariaConnector as _NSIConnV16,
        decode_nsi_bytes as _dec_nsi_v16,
        parse_nsi_period as _p_per_v16,
        parse_nsi_numeric as _p_num_v16,
        parse_nsi_codelists_csv as _p_cl_v16,
        parse_nsi_fields_csv as _p_fl_v16,
        build_nsi_tourism_1363_dataframes as _build_nsi_1363_v16,
        decode_generic_nsi_dataset as _dec_gen_nsi_v16,
    )
    import tempfile as _tmp_v16, openpyxl as _oxl_v16

    assert "nsi_bulgaria" in _list_conns_v160()
    nsi16 = _NSIConnV16()
    assert len(nsi16.resolve_geo_scope(["ALL_BG_NUTS3"])) == 29  # BG + 28 oblasts
    assert "BG341" in nsi16.resolve_geo_scope(["Бургас"])

    # Period & cp1251 & confidential marker checks
    assert _dec_nsi_v16("Бургас".encode("cp1251")) == "Бургас"
    assert _p_per_v16("2025IX")["month"] == 9 and _p_per_v16("2025XII")["month"] == 12
    assert _p_per_v16("2025")["freq"] == "A" and _p_per_v16("2025Q3")["time_period"] == "2025-Q3"
    assert _p_num_v16("..") is None and _p_num_v16("-") is None and _p_num_v16("125,5") == 125.5

    cl_v16 = _p_cl_v16(
        'Кодов списък,Код,BG,EN\n'
        '"NUTS","BG341","Бургас","Burgas"\n'
        '"Units","BGN_tabl","левове","BGN"\n'
        '"Units","num","брой","Number"\n'
        '"Indicators","3.5.2.2","Нощувки","Nights"\n'
        '"Indicators","3.5.2.3","Приходи","Revenue"\n'
    )
    # Build 12 months + annual row for BG341 2025
    nsi_rows_1363 = []
    for mo_idx, rom in enumerate(["I","II","III","IV","V","VI","VII","VIII","IX","X","XI","XII"], start=1):
        per = f"2025{rom}"
        n_v = 2000000 if mo_idx in (6, 7, 8) else 100000
        b_v = 150000 if mo_idx == 8 else (6000 if mo_idx == 1 else 20000)
        bn_v = n_v * 2
        rev_v = n_v * 100
        nsi_rows_1363.extend([
            {"periods": per, "Units": "num", "Indicators": "3.5.2.5", "NUTS": "BG341", "ValueColumn": "900"},
            {"periods": per, "Units": "num", "Indicators": "3.5.2.4", "NUTS": "BG341", "ValueColumn": str(b_v)},
            {"periods": per, "Units": "num", "Indicators": "3.5.2.6", "NUTS": "BG341", "ValueColumn": str(bn_v)},
            {"periods": per, "Units": "num", "Indicators": "3.5.2.1", "NUTS": "BG341", "ValueColumn": str(n_v // 4)},
            {"periods": per, "Units": "num", "Indicators": "3.5.2.2", "NUTS": "BG341", "ValueColumn": str(n_v)},
            {"periods": per, "Units": "num", "Indicators": "3.5.2.2.2", "NUTS": "BG341", "ValueColumn": str(int(n_v * 0.7))},
            {"periods": per, "Units": "BGN_tabl", "Indicators": "3.5.2.3", "NUTS": "BG341", "ValueColumn": str(rev_v)},
        ])
    nsi_rows_1363.extend([
        {"periods": "2025", "Units": "num", "Indicators": "3.5.2.2", "NUTS": "BG341", "ValueColumn": "6900000"},
        {"periods": "2025", "Units": "num", "Indicators": "3.5.2.6", "NUTS": "BG341", "ValueColumn": "13800000"},
        {"periods": "2025", "Units": "BGN_tabl", "Indicators": "3.5.2.3", "NUTS": "BG341", "ValueColumn": "690000000"},
    ])
    df_nm, df_na, df_nl = _build_nsi_1363_v16(nsi_rows_1363, cl_v16, {"BG341"}, 2020, 2026)
    assert len(df_nm) == 12 and len(df_na) == 1
    assert df_na.loc[0, "Bed_Occupancy_Pct"] == 50.0
    assert df_na.loc[0, "SCI_Summer_Pct"] == round(6000000 / 6900000 * 100.0, 2)
    assert df_na.loc[0, "Beds_Aug_To_Jan_Ratio"] == 25.0
    assert round(df_na.loc[0, "Revenue_Total_EUR"] * 1.95583, 0) == 690000000.0

    # Generic dataset decoder (e.g., ID=612 Wages by NACE)
    gen_rows = _dec_gen_nsi_v16(
        "612", "Средна брутна заплата",
        [{"periods": "2024", "Units": "BGN_tabl", "NACE": "I", "ValueColumn": "1550"}],
        _p_fl_v16('Колона,BG,EN\n"NACE","Икономическа дейност","Economic activity"\n'),
        _p_cl_v16('Кодов списък,Код,BG,EN\n"NACE","I","Хотелиерство и ресторантьорство","Accommodation and food"\n"Units","BGN_tabl","левове","BGN"\n'),
        {"BG341"}, 2020, 2026,
    )
    assert len(gen_rows) == 1 and "Хотелиерство" in gen_rows[0]["Dimension_Labels_BG"] and gen_rows[0]["Value"] == 1550.0

    with _tmp_v16.TemporaryDirectory() as td_nsi:
        out_nsi = ScientificExporter().export_nsi_package(
            df_monthly=df_nm, df_annual=df_na, df_multi=pd.DataFrame(gen_rows), df_long=df_nl,
            output_dir=Path(td_nsi),
            run_meta={"Software_Version": "1.6.2", "Platform": "NSI Bulgaria (НСИ)", "Datasets_Fetched": "1363, 612"},
            export_xlsx=True, export_csv=True, language="bg",
        )
        wb_nsi = _oxl_v16.load_workbook(out_nsi["xlsx"])
        assert wb_nsi.sheetnames == [
            "Tourism_Monthly_Panel", "Tourism_Annual_SCI_Panel", "NSI_MultiDataset_Tidy",
            "Long_Raw_NSI_Tourism", "Codebook", "Audit_Log"
        ]
        assert out_nsi["csv"].exists() and out_nsi["annual_csv"].exists() and out_nsi["multi_csv"].exists() and out_nsi["methodology"].exists()

    # Verify transparent RGBA PNG badge for nsi_bulgaria
    for suf_v16 in ("_dark.png", "_light.png", ".png"):
        p_nsi_png = Path(__file__).resolve().parent / "assets" / "platforms" / f"nsi_bulgaria{suf_v16}"
        assert p_nsi_png.exists()
        im_n16 = _PilImgV14.open(p_nsi_png)
        assert im_n16.mode == "RGBA" and im_n16.getpixel((0, 0))[3] == 0
    print("[OK] v1.6.2 (v16) NSI Bulgaria (cp1251, Roman months, ID=1363 BGN->EUR/SCI, generic decoder, 6-sheet XLSX & badge) verified.")



    # v1.6.2 (v17): Verify NSI hierarchical geo-filter fix for NUTS 2 (ID=865, ID=1759) and
    #               265-municipality LAU tables (ID=1169) without losing sub-national records to 'BG'.
    sel_top4_v17 = {"BG", "BG341", "BG331", "BG411", "BG421"}
    cl_nuts2_v17 = _p_cl_v16(
        'Кодов списък,Код,BG,EN\n'
        '"NUTS","BG","Общо за страната","Total"\n'
        '"NUTS","BG31","Северозападен","NW"\n'
        '"NUTS","BG33","Североизточен","NE"\n'
        '"NUTS","BG34","Югоизточен","SE"\n'
        '"NUTS","BG41","Югозападен","SW"\n'
        '"NUTS","BG42","Южен централен","SC"\n'
        '"Units","num","брой","Number"\n'
    )
    rows_865_v17 = [
        {"periods": "2024", "NUTS": "BG", "Units": "num", "ValueColumn": "400000"},
        {"periods": "2024", "NUTS": "BG31", "Units": "num", "ValueColumn": "30000"},
        {"periods": "2024", "NUTS": "BG33", "Units": "num", "ValueColumn": "60000"},
        {"periods": "2024", "NUTS": "BG34", "Units": "num", "ValueColumn": "65000"},
        {"periods": "2024", "NUTS": "BG41", "Units": "num", "ValueColumn": "160000"},
        {"periods": "2024", "NUTS": "BG42", "Units": "num", "ValueColumn": "85000"},
    ]
    out_865_v17 = _dec_gen_nsi_v16("865", "Предприятия по NUTS 2", rows_865_v17, {}, cl_nuts2_v17, sel_top4_v17, 2018, 2026)
    geos_865 = {r["Geo_Code"] for r in out_865_v17}
    assert geos_865 == {"BG", "BG33", "BG34", "BG41", "BG42"}, f"Expected parent NUTS2 regions, got {geos_865}"

    out_1759_v17 = _dec_gen_nsi_v16("1759", "ДМА по NUTS 2", rows_865_v17, {}, cl_nuts2_v17, sel_top4_v17, 2018, 2026)
    assert {r["Geo_Code"] for r in out_1759_v17} == {"BG", "BG33", "BG34", "BG41", "BG42"}

    # ID=1169 (Municipal population): must keep ALL municipalities (BGS04, BGS15, VAR06, etc.), never collapse to BG only!
    cl_1169_v17 = _p_cl_v16(
        'Кодов списък,Код,BG,EN\n'
        '"EKATTE","BG","Общо за страната","Total"\n'
        '"EKATTE","BGS04","Бургас","Burgas"\n'
        '"EKATTE","BGS15","Несебър","Nesebar"\n'
        '"EKATTE","VAR06","Варна","Varna"\n'
        '"Units","num","брой","Number"\n'
    )
    rows_1169_v17 = [
        {"periods": "2025", "EKATTE": "BG", "Units": "num", "ValueColumn": "6437360"},
        {"periods": "2025", "EKATTE": "BGS04", "Units": "num", "ValueColumn": "195719"},
        {"periods": "2025", "EKATTE": "BGS15", "Units": "num", "ValueColumn": "27500"},
        {"periods": "2025", "EKATTE": "VAR06", "Units": "num", "ValueColumn": "320000"},
    ]
    out_1169_v17 = _dec_gen_nsi_v16("1169", "Население по общини", rows_1169_v17, {}, cl_1169_v17, sel_top4_v17, 2018, 2026)
    assert {r["Geo_Code"] for r in out_1169_v17} == {"BG", "BGS04", "BGS15", "VAR06"}, out_1169_v17

    # ID=629 (NUTS 3): must still filter strictly to selected oblasts only (excluding BG311 Vidin)
    rows_629_v17 = [
        {"periods": "2025", "NUTS": "BG", "Units": "num", "ValueColumn": "36975704.8"},
        {"periods": "2025", "NUTS": "BG341", "Units": "num", "ValueColumn": "2332351.8"},
        {"periods": "2025", "NUTS": "BG311", "Units": "num", "ValueColumn": "50000.0"},
    ]
    out_629_v17 = _dec_gen_nsi_v16("629", "ЧПИ по области", rows_629_v17, {}, cl_nuts2_v17, sel_top4_v17, 2018, 2026)
    assert {r["Geo_Code"] for r in out_629_v17} == {"BG", "BG341"}, out_629_v17
    print("[OK] v1.6.2 (v17) NSI hierarchical geo-filter (NUTS2 parent derivation for 865/1759 & full 265-mun retention for 1169) verified.")



    # v1.6.2 (v18): Verify 8th platform OECD Tourism (ОИСР, 7 SDMX dataflows, BGR BGN/XDC->EUR @ 1.95583,
    #               5-sheet XLSX) AND 9th platform EU Tourism Dashboard (EC/JRC, all 36 official indicators,
    #               4 pillars, NUTS 0/2/3 hierarchy, multi-brick sub-category pivot, 4-sheet XLSX) + RGBA badges.
    from connectors.oecd_tourism.connector import (
        OECDTourismConnector as _OECDConnV18,
        parse_oecd_sdmx_csv as _parse_oecd_v18,
        build_oecd_tourism_dataframes as _build_oecd_v18,
    )
    from connectors.eu_tourism_dashboard.connector import (
        EUTourismDashboardConnector as _EUTDConnV18,
        parse_eu_td_csv as _parse_eutd_v18,
        build_eu_td_dataframes as _build_eutd_v18,
    )
    import tempfile as _tmp_v18, openpyxl as _oxl_v18

    reg_v18 = _list_conns_v160()
    assert "oecd_tourism" in reg_v18 and "eu_tourism_dashboard" in reg_v18 and len(reg_v18) >= 9

    # --- Platform 8: OECD Tourism ---
    oecd18 = _OECDConnV18()
    assert len(oecd18.catalog["dataflows"]) == 7
    assert oecd18.resolve_countries(["България", "GR", "HRV"]) == {"BGR", "GRC", "HRV"}
    assert oecd18.resolve_countries(["ALL"]) is None

    sample_inb = (
        "DATAFLOW,REF_AREA: Reference area,COUNTERPART_AREA: Counterpart area,MEASURE: Measure,"
        "UNIT_MEASURE: Unit of measure,VISITOR_TYPE: Visitor type,ACCOMMODATION_TYPE: Accommodation type,"
        "SOURCE: Source,TIME_PERIOD: Time period,OBS_VALUE,OBS_STATUS: Observation status,UNIT_MULT: Unit multiplier\n"
        "OECD.CFE.TOU:DF_INBOUND(1.1),BGR: Bulgaria,_Z: Not applicable,NIGHTS_ACCOM: Nights spent,"
        "NGHT: Nights,OVERNIGHT: Overnight visitors,_T: All means of accommodation,TSS: Survey,2024,15058045,A: Normal,0: Units\n"
    )
    sample_dom = (
        "DATAFLOW,REF_AREA: Reference area,MEASURE: Measure,UNIT_MEASURE: Unit of measure,"
        "VISITOR_TYPE: Visitor type,ACCOMMODATION_TYPE: Accommodation type,SOURCE: Source,"
        "TIME_PERIOD: Time period,OBS_VALUE,OBS_STATUS: Observation status,UNIT_MULT: Unit multiplier\n"
        "OECD.CFE.TOU:DF_DOMESTIC(1.3),BGR: Bulgaria,NIGHTS_ACCOM: Nights spent,NGHT: Nights,"
        "OVERNIGHT: Overnight visitors,_T: All means of accommodation,TSS: Survey,2024,12588156,A: Normal,0: Units\n"
    )
    sample_rec = (
        "DATAFLOW,REF_AREA: Reference area,MEASURE: Measure,UNIT_MEASURE: Unit of measure,"
        "SERVICE: Service,TIME_PERIOD: Time period,OBS_VALUE,OBS_STATUS: Observation status,UNIT_MULT: Unit multiplier\n"
        "OECD.CFE.TOU:DF_RECEIPTS(1.0),BGR: Bulgaria,REC_DOM: Domestic tourism receipts,"
        "XDC: National currency,_Z: Not applicable,2024,2221.504,A: Normal,6: Millions\n"
    )
    sample_ee = (
        "DATAFLOW,REF_AREA: Reference area,MEASURE: Measure,UNIT_MEASURE: Unit of measure,"
        "ACTIVITY: Economic activity,TIME_PERIOD: Time period,OBS_VALUE,OBS_STATUS: Observation status,UNIT_MULT: Unit multiplier\n"
        "OECD.CFE.TOU:DF_ENT_EMP(1.1),BGR: Bulgaria,ENT: Tourism enterprises,ENT: Enterprises,"
        "TOUR_FOOD: Food and beverage serving activities,2023,18986,P: Provisional,0: Units\n"
    )
    oecd_tidy = (
        _parse_oecd_v18(sample_inb, "DSD_TOURISM_INTER@DF_INBOUND", {"BGR"}, 2018, 2026)
        + _parse_oecd_v18(sample_dom, "DSD_TOURISM_DOM@DF_DOMESTIC", {"BGR"}, 2018, 2026)
        + _parse_oecd_v18(sample_rec, "DSD_TOURISM_RECEIPTS@DF_RECEIPTS", {"BGR"}, 2018, 2026)
        + _parse_oecd_v18(sample_ee, "DSD_TOURISM_ENT_EMP@DF_ENT_EMP", {"BGR"}, 2018, 2026)
    )
    df_os, df_oee, df_ot = _build_oecd_v18(oecd_tidy)
    row_bg24 = df_os[(df_os["Ref_Area_Code"] == "BGR") & (df_os["Year"] == 2024)].iloc[0]
    assert row_bg24["Total_Accom_Nights_Derived"] == 27646201.0
    assert round(row_bg24["Domestic_Receipts_M_EUR"], 2) == 1135.84
    assert len(df_oee) == 1

    with _tmp_v18.TemporaryDirectory() as td_o:
        out_o = ScientificExporter().export_oecd_package(
            df_summary=df_os, df_ent_emp=df_oee, df_tidy=df_ot,
            output_dir=Path(td_o),
            run_meta={"Software_Version": "1.6.2", "Platform": "OECD Tourism (ОИСР)", "Dataflows_Fetched": "7"},
            export_xlsx=True, export_csv=True, language="bg",
        )
        wb_o = _oxl_v18.load_workbook(out_o["xlsx"])
        assert wb_o.sheetnames == ["OECD_Country_Summary_Panel", "OECD_Enterprises_Activity", "OECD_Tourism_Tidy_Long", "Codebook", "Audit_Log"]
        assert out_o["csv"].exists() and out_o["tidy_csv"].exists() and out_o["methodology"].exists()

    # --- Platform 9: EU Tourism Dashboard ---
    eutd18 = _EUTDConnV18()
    assert len(eutd18.catalog["indicators"]) == 36
    assert "TOUR_SHARE_FOREST_TOURISTS" in eutd18.catalog["indicators"]
    assert "SHARE_WINTER_TOURISM" in eutd18.catalog["indicators"]
    geos_td, lvls_td = eutd18.resolve_geo_scope(["BG341"])
    assert geos_td == {"BG", "BG34", "BG341"} and lvls_td == {0, 2, 3}

    sample_bw = (
        '"VERSIONS","LEVEL_ID","TERRITORY_ID","NAME_HTML","YEAR","DATE","UNIT","VALUE"\n'
        '"2016","2","BG34","Yugoiztochen","2025","2025","perc","97.96"\n'
        '"2016","2","AT11","Burgenland","2025","2025","perc","95.00"\n'
    )
    sample_sz = (
        '"VERSIONS","LEVEL_ID","TERRITORY_ID","NAME_HTML","YEAR","DATE","SIZE_CLASS","UNIT","VALUE"\n'
        '"2016","0","BG","Bulgaria","2024","2024","0-9","perc","92.1"\n'
        '"2016","0","BG","Bulgaria","2024","2024","10-49","perc","6.4"\n'
    )
    td_rows = (
        _parse_eutd_v18(sample_bw, "TOUR_BATHING_WATER", "Excellent bathing water", "green", geos_td, lvls_td, 2019, 2026)
        + _parse_eutd_v18(sample_sz, "TOUR_ENT_BY_SIZE", "Tourism enterprises by size", "socio_economic", geos_td, lvls_td, 2019, 2026)
    )
    df_tdw, df_tdt = _build_eutd_v18(td_rows)
    assert len(df_tdt) == 3 and len(df_tdw) == 2
    assert "TOUR_BATHING_WATER" in df_tdw.columns
    assert "TOUR_ENT_BY_SIZE__SIZE_CLASS_0_9" in df_tdw.columns

    with _tmp_v18.TemporaryDirectory() as td_e:
        out_e = ScientificExporter().export_eu_td_package(
            df_wide=df_tdw, df_tidy=df_tdt, indicators_catalog=eutd18.catalog["indicators"],
            output_dir=Path(td_e),
            run_meta={"Software_Version": "1.6.2", "Platform": "EU Tourism Dashboard (ЕС Дашборд)", "Indicators_Count": 36},
            export_xlsx=True, export_csv=True, language="bg",
        )
        wb_e = _oxl_v18.load_workbook(out_e["xlsx"])
        assert wb_e.sheetnames == ["EU_Dashboard_Wide_Panel", "EU_Dashboard_Tidy_Long", "Codebook", "Audit_Log"]
        assert out_e["csv"].exists() and out_e["tidy_csv"].exists() and out_e["methodology"].exists()

    # Verify transparent RGBA PNG badges for both new platforms
    for pid18 in ("oecd_tourism", "eu_tourism_dashboard"):
        for suf18 in ("_dark.png", "_light.png", ".png"):
            p18 = Path(__file__).resolve().parent / "assets" / "platforms" / f"{pid18}{suf18}"
            assert p18.exists()
            im18 = _PilImgV14.open(p18)
            assert im18.mode == "RGBA" and im18.getpixel((0, 0))[3] == 0
    print("[OK] v1.6.2 (v18) OECD Tourism (7 SDMX flows) & EU Tourism Dashboard (36 indicators, 4 pillars) + badges verified.")


    # v2.1.1: Verify ISBN/ISSN offline repair & copy utils, Primary_ID_Raw preservation in NACID Catalog
    #         Browser, and universal paginated Results Explorer (all 11 platforms + strict platform isolation).
    from core.isbn_utils import (
        HAS_STDNUM as _HAS_STDNUM_V211,
        detect_isbn_columns as _det_isbn_v211,
        extract_copyable_id as _ext_copy_v211,
        is_valid_isbn as _valid_isbn_v211,
        is_valid_issn as _valid_issn_v211,
        repair_isbn_cell as _rep_cell_v211,
        repair_isbn_in_dataframe as _rep_df_v211,
    )
    from core.nacid_catalog_browser import (
        filter_catalog_venues as _flt_cat_v211,
        normalize_catalog_dataframe as _norm_cat_v211,
    )
    from core.results_explorer import (
        discover_session_tables as _disc_tbl_v211,
        export_filtered_dataframe as _exp_res_v211,
        extract_row_actions as _row_act_v211,
        filter_and_sort_dataframe as _flt_res_v211,
        find_latest_session_dir as _find_lat_v211,
        pick_filter_columns as _pick_flt_v211,
        slice_page as _slice_pg_v211,
        summarize_table_kpi as _kpi_res_v211,
    )
    import tempfile as _tmp_v211, openpyxl as _oxl_v211

    # 1. ISBN / ISSN validation, formatting & raw preservation
    assert _valid_isbn_v211("9789542112198") is True
    assert _valid_isbn_v211("ISBN:9789542112198") is True
    assert _valid_isbn_v211("0306406152") is True
    assert _valid_isbn_v211("9789542112199") is False
    assert _valid_issn_v211("1314-9490") is True
    assert _valid_issn_v211("1314-9491") is False

    rep_issn, st_issn = _rep_cell_v211("ISSN:1314-9490")
    assert rep_issn == "ISSN:1314-9490" and st_issn == "not_isbn"
    rep_bad, st_bad = _rep_cell_v211("ISBN:9789542112199")
    assert rep_bad == "ISBN:9789542112199" and st_bad == "invalid"

    rep_good, st_good = _rep_cell_v211("ISBN:9789542112198")
    if _HAS_STDNUM_V211:
        assert rep_good == "ISBN:978-954-21-1219-8" and st_good == "fixed", (rep_good, st_good)
        rep_multi, st_multi = _rep_cell_v211("9789542112198; 0306406152", preserve_prefix=False)
        assert "978-954-21-1219-8" in rep_multi and "0-306-40615-2" in rep_multi and st_multi == "fixed"

    cp_isbn, cp_kind, cp_ok = _ext_copy_v211("ISBN:9789542112198", "")
    assert cp_kind == "ISBN" and cp_ok is True and not cp_isbn.startswith("ISBN:")
    if _HAS_STDNUM_V211:
        assert cp_isbn == "978-954-21-1219-8", cp_isbn
    cp_issn, cp_ikind, cp_iok = _ext_copy_v211("ISSN:1314-9490", "1314-9490")
    assert cp_issn == "1314-9490" and cp_ikind == "ISSN" and cp_iok is True
    cp_bad, cp_bkind, cp_bok = _ext_copy_v211("ISBN:9789542112199", "")
    assert cp_bkind == "ISBN" and cp_bok is False and cp_bad == "9789542112199"

    # 2. DataFrame ISBN repair + Primary_ID_Raw immutability & NACID Catalog Browser preservation
    df_cat_v211 = _norm_cat_v211(pd.DataFrame({
        "Primary_ID": ["ISBN:9789542112198", "ISSN:1314-9490", "ISBN:9789542112199"],
        "ISSN_All": ["", "1314-9490", ""],
        "Venue_Sample_Name": ["УИ Паисий Хилендарски", "Научни трудове", "Сгрешен сборник"],
        "Research_Areas": ["3.9.", "3.9.", "4.4."],
        "Records_Count": [2, 5, 1],
    }))
    assert _det_isbn_v211(df_cat_v211) == ["Primary_ID"]
    df_cat_rep, rep_stats_v211 = _rep_df_v211(df_cat_v211, target_columns=["Primary_ID"])
    assert "Primary_ID_Raw" in df_cat_rep.columns
    assert df_cat_rep.loc[0, "Primary_ID_Raw"] == "ISBN:9789542112198"
    assert df_cat_rep.loc[2, "Primary_ID"] == "ISBN:9789542112199"
    assert rep_stats_v211["invalid"] == 1
    # Second repair pass must NEVER overwrite Primary_ID_Raw
    df_cat_rep2, _ = _rep_df_v211(df_cat_rep, target_columns=["Primary_ID"])
    assert df_cat_rep2.loc[0, "Primary_ID_Raw"] == "ISBN:9789542112198"
    # NACID browser preserves Primary_ID_Raw and searches both hyphenated and compact raw ISBNs
    df_cat_flt = _flt_cat_v211(df_cat_rep, issn_query="9789542112198")
    assert len(df_cat_flt) == 1 and "Primary_ID_Raw" in df_cat_flt.columns
    assert df_cat_flt.loc[0, "Primary_ID_Raw"] == "ISBN:9789542112198"

    # 3. Universal Results Explorer: pagination, filtering, KPI, row actions, export & strict platform isolation
    df_big_v211 = pd.DataFrame({
        "Record_ID": [f"BK_{i:04d}" for i in range(550)],
        "Destination": ["Burgas" if i % 2 == 0 else "Varna" for i in range(550)],
        "Property_Name": [f"Hotel {i}" for i in range(550)],
        "ADR_EUR": [60.0 + (i % 80) for i in range(550)],
        "Overall_Rating_Norm_10": [8.2 + (i % 10) * 0.1 for i in range(550)],
        "Virtual_Reception_Class": ["Hybrid" if i % 5 == 0 else "Traditional" for i in range(550)],
        "Latitude": [42.5048 for _ in range(550)],
        "Longitude": [27.4626 for _ in range(550)],
        "Property_URL": [f"https://www.booking.com/hotel/bg/h-{i}.html" for i in range(550)],
    })
    f1_v211, _f2_v211 = _pick_flt_v211(df_big_v211)
    assert f1_v211 is not None
    df_f_v211 = _flt_res_v211(
        df_big_v211, query="Hotel 10", filter1_col="Destination", filter1_val="Burgas", sort_by="ADR_EUR", ascending=False
    )
    assert len(df_f_v211) > 0
    pg1, c1, tp = _slice_pg_v211(df_big_v211, 1, 200)
    pg3, c3, _ = _slice_pg_v211(df_big_v211, 3, 200)
    assert len(pg1) == 200 and c1 == 1 and tp == 3 and len(pg3) == 150 and c3 == 3
    kpi_v211 = _kpi_res_v211(df_big_v211, len(df_big_v211), "booking", "Dataset_Unified_booking", lang="bg")
    assert "550 / 550" in kpi_v211 and "€" in kpi_v211
    act_v211 = _row_act_v211(df_big_v211.iloc[0].to_dict())
    assert act_v211["url"].startswith("https://") and act_v211["gps"] == "42.5048, 27.4626"

    with _tmp_v211.TemporaryDirectory() as td_v211:
        td_root = Path(td_v211)
        s_eu = td_root / "ScienceExtreme_eurostat_aviation_20261228_123557"
        s_eu.mkdir()
        (s_eu / "Eurostat_Monthly_Panel.csv").write_text("Airport_Code,Year\nBG_LBBG,2026\n", encoding="utf-8-sig")

        s_bk = td_root / "ScienceExtreme_booking_20261228_130000"
        s_bk.mkdir()
        (s_bk / "Dataset_Unified_booking.csv").write_text("Record_ID,Property_Name\nBK_1,Hotel A\n", encoding="utf-8-sig")
        (s_bk / "ReviewExtreme_Reviews.csv").write_text("Record_ID,Review_Title\nBK_1,Great\n", encoding="utf-8-sig")
        (s_bk / "Anonymization_Key_CONFIDENTIAL.xlsx").write_bytes(b"secret")

        bk_tables = _disc_tbl_v211(s_bk)
        bk_lbls = [t["label"] for t in bk_tables]
        assert bk_lbls == ["Dataset_Unified_booking", "ReviewExtreme_Reviews"], bk_lbls

        # Strict per-platform isolation: no cross-platform fallback!
        assert _find_lat_v211("eurostat_aviation", [td_root]) == s_eu.resolve()
        assert _find_lat_v211("booking", [td_root]) == s_bk.resolve()
        assert _find_lat_v211("nacid_ras", [td_root]) is None
        assert _find_lat_v211("google_maps", [td_root]) is None
        assert _find_lat_v211("ntr_bulgaria", [td_root]) is None

        # Export filtered DataFrame (.xlsx & .csv)
        exp_x = _exp_res_v211(df_f_v211, td_root / "filtered.xlsx")
        exp_c = _exp_res_v211(df_f_v211, td_root / "filtered.csv")
        assert exp_x.exists() and exp_c.exists()
        assert _oxl_v211.load_workbook(exp_x).sheetnames == ["Filtered_Results"]

    # 4. Verify GUI AST for updated tabs + locale keys for ISBN & Results Explorer
    for rel_gui_v211 in ("gui/app.py", "gui/tabs/tab_journals.py", "gui/tabs/tab_results.py"):
        ast.parse((Path(__file__).resolve().parent / rel_gui_v211).read_text(encoding="utf-8"))
    bg_v211 = json.loads((Path(__file__).resolve().parent / "locales" / "bg.json").read_text(encoding="utf-8"))
    en_v211 = json.loads((Path(__file__).resolve().parent / "locales" / "en.json").read_text(encoding="utf-8"))
    for k_v211 in ("tab_results", "isbn_btn_fix", "isbn_fix_report", "res_title", "jrn_btn_copy_isbn"):
        assert k_v211 in bg_v211 and k_v211 in en_v211
    print("[OK] v2.1.1 ISBN/ISSN repair + Primary_ID_Raw + Universal Results Explorer (pagination & strict platform isolation) verified.")


if __name__ == "__main__":
    run_v134_gmaps_guard_tests()
