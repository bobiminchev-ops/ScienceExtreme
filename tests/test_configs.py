"""Offline unit tests for ScienceExtreme JSON configs and RegEx classifiers.

Validates:
- All repository JSON files under config/, connectors/, and locales/ parse as
  valid UTF-8 JSON with no duplicate keys and non-empty payloads.
- Expected core config, connector, and locale JSON files are present.
- config/settings.json schema and jitter/currency/language bounds.
- config/bg_geo_directory.json integrity (28 provinces, 265 municipalities, BG/EN names).
- config/classifiers_default.json schema, non-overlapping term lists, and thresholds.
- core/classifiers.py (_compile_terms and ClassifierEngine) EN/BG classification,
  SR formula, word-boundary safety, and custom .json/.txt dictionary loading.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, List, Tuple

import pytest

from core.classifiers import ClassifierEngine, _compile_terms

ROOT = Path(__file__).resolve().parent.parent
JSON_DIRS = ("config", "connectors", "locales")

EXPECTED_JSON_FILES = (
    "config/bg_geo_directory.json",
    "config/classifiers_default.json",
    "config/nacid_areas.json",
    "config/settings.json",
    "connectors/_template/selectors.json",
    "connectors/booking/selectors.json",
    "connectors/eu_tourism_dashboard/catalog.json",
    "connectors/eurostat_aviation/airports.json",
    "connectors/eurostat_business/catalog.json",
    "connectors/eurostat_tourism/catalog.json",
    "connectors/google_maps/selectors.json",
    "connectors/nacid_nrs/catalog.json",
    "connectors/nsi_bulgaria/catalog.json",
    "connectors/ntr_bulgaria/catalog.json",
    "connectors/oecd_tourism/catalog.json",
    "locales/bg.json",
    "locales/en.json",
)


def _discover_repo_json_files() -> List[Path]:
    found: List[Path] = []
    for folder in JSON_DIRS:
        base = ROOT / folder
        if base.exists():
            found.extend(sorted(base.rglob("*.json")))
    return found


def _load_json_strict(path: Path) -> Any:
    """Parse UTF-8 JSON while rejecting duplicate keys at any nesting level."""

    def _reject_duplicates(pairs: List[Tuple[str, Any]]) -> dict:
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise AssertionError(f"Duplicate JSON key {key!r} in {path}")
            obj[key] = value
        return obj

    raw = path.read_text(encoding="utf-8")
    return json.loads(raw, object_pairs_hook=_reject_duplicates)


# ---------------------------------------------------------------------------
# 1. Repository-wide JSON integrity tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rel_path", EXPECTED_JSON_FILES)
def test_expected_json_file_exists(rel_path: str) -> None:
    full_path = ROOT / rel_path
    assert full_path.is_file(), f"Expected JSON file missing: {rel_path}"


@pytest.mark.parametrize(
    "json_path",
    _discover_repo_json_files(),
    ids=lambda p: p.relative_to(ROOT).as_posix(),
)
def test_all_repo_json_files_are_valid_without_duplicate_keys(json_path: Path) -> None:
    data = _load_json_strict(json_path)
    assert isinstance(data, (dict, list)), f"Unexpected JSON root type in {json_path}"
    assert len(data) > 0, f"JSON file is empty: {json_path}"


# ---------------------------------------------------------------------------
# 2. config/settings.json tests
# ---------------------------------------------------------------------------


def test_settings_json_schema_and_bounds() -> None:
    settings = _load_json_strict(ROOT / "config" / "settings.json")
    assert settings["ui_language"] in {"bg", "en"}
    assert isinstance(settings["default_output_dir"], str) and settings["default_output_dir"].strip()
    assert isinstance(settings["default_currency"], str) and re.fullmatch(r"[A-Z]{3}", settings["default_currency"])

    jmin = settings["jitter_min"]
    jmax = settings["jitter_max"]
    assert isinstance(jmin, (int, float)) and isinstance(jmax, (int, float))
    assert 0 < jmin <= jmax


# ---------------------------------------------------------------------------
# 3. config/bg_geo_directory.json tests
# ---------------------------------------------------------------------------


def test_bg_geo_directory_structure_and_counts() -> None:
    geo = _load_json_strict(ROOT / "config" / "bg_geo_directory.json")
    assert isinstance(geo, dict)

    provinces = geo.get("provinces")
    municipalities = geo.get("municipalities")
    assert isinstance(provinces, list) and len(provinces) == 28, (
        f"Expected 28 Bulgarian provinces, found {len(provinces) if isinstance(provinces, list) else type(provinces)}"
    )
    assert isinstance(municipalities, list) and len(municipalities) == 265, (
        f"Expected 265 Bulgarian municipalities, found "
        f"{len(municipalities) if isinstance(municipalities, list) else type(municipalities)}"
    )

    for entry in provinces:
        assert isinstance(entry.get("bg"), str) and entry["bg"].strip()
        assert isinstance(entry.get("en"), str) and entry["en"].strip()

    for entry in municipalities:
        assert isinstance(entry.get("bg"), str) and entry["bg"].strip()
        assert isinstance(entry.get("en"), str) and entry["en"].strip()
        if "query_targets" in entry:
            assert isinstance(entry["query_targets"], list)

    assert any("Бургас" in p["bg"] or "Burgas" in p["en"] for p in provinces)
    assert any("Бургас" in m["bg"] or "Burgas" in m["en"] for m in municipalities)


# ---------------------------------------------------------------------------
# 4. config/classifiers_default.json schema & dictionary hygiene
# ---------------------------------------------------------------------------


def test_classifiers_default_json_schema_and_term_hygiene() -> None:
    cfg = _load_json_strict(ROOT / "config" / "classifiers_default.json")
    assert isinstance(cfg.get("schema_version"), str) and cfg["schema_version"].strip()

    vr = cfg["virtual_reception"]
    pos_terms = vr["positive_terms"]
    neg_terms = vr["negative_terms"]
    assert isinstance(pos_terms, list) and len(pos_terms) > 0
    assert isinstance(neg_terms, list) and len(neg_terms) > 0

    pos_norm = [t.strip().lower() for t in pos_terms]
    neg_norm = [t.strip().lower() for t in neg_terms]
    assert all(pos_norm), "Empty term in virtual_reception.positive_terms"
    assert all(neg_norm), "Empty term in virtual_reception.negative_terms"
    assert len(pos_norm) == len(set(pos_norm)), "Duplicate term in virtual_reception.positive_terms"
    assert len(neg_norm) == len(set(neg_norm)), "Duplicate term in virtual_reception.negative_terms"
    assert set(pos_norm).isdisjoint(set(neg_norm)), "Overlap between VR positive_terms and negative_terms"

    sr = cfg["urban_vacation_sr"]
    urban_terms = sr["urban_terms"]
    vac_terms = sr["vacation_terms"]
    assert isinstance(urban_terms, list) and len(urban_terms) > 0
    assert isinstance(vac_terms, list) and len(vac_terms) > 0

    urban_norm = [t.strip().lower() for t in urban_terms]
    vac_norm = [t.strip().lower() for t in vac_terms]
    assert all(urban_norm), "Empty term in urban_vacation_sr.urban_terms"
    assert all(vac_norm), "Empty term in urban_vacation_sr.vacation_terms"
    assert len(urban_norm) == len(set(urban_norm)), "Duplicate term in urban_vacation_sr.urban_terms"
    assert len(vac_norm) == len(set(vac_norm)), "Duplicate term in urban_vacation_sr.vacation_terms"
    assert set(urban_norm).isdisjoint(set(vac_norm)), "Overlap between SR urban_terms and vacation_terms"

    thresholds = sr["thresholds"]
    urban_min = float(thresholds["urban_min"])
    vac_max = float(thresholds["vacation_max"])
    assert 0.0 < vac_max < 1.0 < urban_min


# ---------------------------------------------------------------------------
# 5. core/classifiers.py unit & regression tests
# ---------------------------------------------------------------------------


def test_compile_terms_empty_and_boundaries() -> None:
    assert _compile_terms([]) is None
    assert _compile_terms(["", "   "]) is None

    pat = _compile_terms(["pin code", "код за достъп", "C++"])
    assert isinstance(pat, re.Pattern)
    assert pat.search("Use your PIN CODE at the door.") is not None
    assert pat.search("spincode should not match") is None
    assert pat.search("Вход с КОД ЗА ДОСТЪП след 14:00.") is not None


def test_classifier_engine_compiles_all_default_patterns() -> None:
    engine = ClassifierEngine()
    assert isinstance(engine.vr_pos_re, re.Pattern)
    assert isinstance(engine.vr_neg_re, re.Pattern)
    assert isinstance(engine.sr_urban_re, re.Pattern)
    assert isinstance(engine.sr_vac_re, re.Pattern)


@pytest.mark.parametrize(
    ("text", "expected_model"),
    [
        ("Contactless check-in via smart lock and door code, no staff on site.", "Staffless"),
        ("Самостоятелно настаняване с код за достъп и смарт ключ, без персонал.", "Staffless"),
        ("Self check-in keypad available alongside 24-hour front desk and friendly staff.", "Hybrid"),
        ("24-hour front desk with helpful staff and receptionist.", "Traditional"),
        ("Денонощна рецепция и любезен персонал.", "Traditional"),
        ("", "Traditional"),
    ],
)
def test_virtual_reception_classification_en_bg(text: str, expected_model: str) -> None:
    engine = ClassifierEngine()
    res = engine.classify_virtual_reception(text)
    assert res["Reception_Model"] == expected_model
    assert isinstance(res["Staffless_Hits"], int) and res["Staffless_Hits"] >= 0
    assert isinstance(res["Human_Desk_Hits"], int) and res["Human_Desk_Hits"] >= 0


def test_virtual_reception_handles_none_input() -> None:
    engine = ClassifierEngine()
    res = engine.classify_virtual_reception(None)  # type: ignore[arg-type]
    assert res == {"Staffless_Hits": 0, "Human_Desk_Hits": 0, "Reception_Model": "Traditional"}


@pytest.mark.parametrize(
    ("text", "expected_model"),
    [
        ("Business hotel in the city center with conference room, work desk, and year-round corporate transit.", "Urban"),
        ("Бизнес и градски хотел в центъра на града с конферентна зала и работно бюро.", "Urban"),
        ("Beachfront resort with sea view, sun loungers, poolside bar, and all-inclusive summer vacation.", "Vacation"),
        ("Ваканционен курорт на първа линия с плаж, морска гледка, шезлонги и басейн.", "Vacation"),
        ("", "Hybrid"),
    ],
)
def test_urban_vacation_sr_classification_and_formula(text: str, expected_model: str) -> None:
    engine = ClassifierEngine()
    res = engine.classify_urban_vacation(text)
    assert res["Operational_Model"] == expected_model
    expected_sr = round((res["Urban_Hits"] + 1) / (res["Vacation_Hits"] + 1), 3)
    assert res["SR_Index"] == expected_sr


def test_apply_respects_flags_and_custom_dictionaries(tmp_path: Path) -> None:
    engine = ClassifierEngine()

    txt_dict = tmp_path / "spa-terms.txt"
    txt_dict.write_text("sauna\nджакузи\n\n", encoding="utf-8")

    json_dict = tmp_path / "eco.json"
    json_dict.write_text(
        json.dumps({"Eco Cert": ["solar panels", "зелен ключ"]}, ensure_ascii=False),
        encoding="utf-8",
    )

    loaded_txt = engine.load_custom_file(txt_dict)
    loaded_json = engine.load_custom_file(json_dict)
    assert loaded_txt == ["spa-terms"]
    assert loaded_json == ["Eco Cert"]

    sample = "Self check-in with smart lock, sauna, джакузи, and solar panels in the city center."
    out_vr_only = engine.apply(sample, enable_virtual_reception=True, enable_urban_vacation=False)
    assert out_vr_only["Reception_Model"] == "Staffless"
    assert "SR_Index" not in out_vr_only
    assert out_vr_only["Custom_Hits_spa_terms"] == 2
    assert out_vr_only["Custom_Match_spa_terms"] is True
    assert out_vr_only["Custom_Hits_Eco_Cert"] == 1
    assert out_vr_only["Custom_Match_Eco_Cert"] is True

    out_both = engine.apply(sample, enable_virtual_reception=True, enable_urban_vacation=True)
    assert "SR_Index" in out_both
    assert out_both["Operational_Model"] == "Urban"


# ---------------------------------------------------------------------------
# 6. config/nacid_areas.json schema & 6 default research areas
# ---------------------------------------------------------------------------


def test_nacid_areas_json_schema_and_defaults() -> None:
    cfg = _load_json_strict(ROOT / "config" / "nacid_areas.json")
    assert isinstance(cfg.get("schema_version"), str) and cfg["schema_version"].strip()

    api = cfg.get("api") or {}
    for key in ("base_url", "areas_url", "search_url", "preview_url_template"):
        assert isinstance(api.get(key), str) and api[key].startswith("https://ras.nacid.bg/")

    default_codes = cfg.get("default_area_codes")
    assert default_codes == ["3.9.", "4.4.", "3.8.", "3.7.", "5.5.", "5.1."]

    default_areas = cfg.get("default_areas")
    assert isinstance(default_areas, list) and len(default_areas) == 6
    assert [a["code"] for a in default_areas] == default_codes
    for area in default_areas:
        assert isinstance(area.get("name_bg"), str) and area["name_bg"].strip()
        assert isinstance(area.get("name_en"), str) and area["name_en"].strip()


# ---------------------------------------------------------------------------
# 7. connectors/nacid_nrs/catalog.json schema
# ---------------------------------------------------------------------------


def test_nacid_nrs_catalog_json_schema() -> None:
    cfg = _load_json_strict(ROOT / "connectors" / "nacid_nrs" / "catalog.json")
    assert isinstance(cfg.get("schema_version"), str) and cfg["schema_version"].strip()

    api = cfg.get("api") or {}
    assert isinstance(api.get("endpoint_url"), str) and api["endpoint_url"].startswith("https://nrs.nacid.bg/")

    defaults = cfg.get("defaults") or {}
    assert defaults.get("probe_before_fetch") is True
    assert defaults.get("fallback_to_cache_on_unavailable") is True
    assert isinstance(defaults.get("page_size"), int) and defaults["page_size"] > 0
