"""Offline headless tests for NACID RAS & NRS GUI integration, locales, and transparent badges."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from PIL import Image

from gui.widgets import resolve_platform_badge_path


ROOT = Path(__file__).resolve().parent.parent


def test_nacid_platform_badges_exist_and_are_transparent_hidpi_rgba():
    for pid in ("nacid_ras", "nacid_nrs"):
        for theme in ("dark", "light"):
            badge_path = resolve_platform_badge_path(pid, theme)
            assert badge_path is not None and badge_path.is_file(), f"Missing badge for {pid}/{theme}"
            assert badge_path.name == f"{pid}_{theme}.png"
            with Image.open(badge_path) as im:
                assert im.mode == "RGBA", f"Expected RGBA badge for {badge_path.name}, got {im.mode}"
                assert im.size == (340, 96), f"Expected 340x96 HiDPI badge for {badge_path.name}, got {im.size}"
                assert im.getpixel((0, 0))[3] == 0
                assert im.getpixel((339, 0))[3] == 0
                assert im.getpixel((0, 95))[3] == 0
                assert im.getpixel((339, 95))[3] == 0


def test_nacid_locales_keys_and_placeholders_in_sync():
    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    bg = json.loads((ROOT / "locales" / "bg.json").read_text(encoding="utf-8"))
    assert set(en.keys()) == set(bg.keys())

    required_nacid_keys = (
        "ras_dest_title",
        "ras_dest_hint",
        "ras_params_title",
        "ras_btn_default6",
        "ras_btn_core2",
        "ras_btn_all",
        "ras_habilitated_chk",
        "ras_reprocess_chk",
        "ras_include_raw_chk",
        "ras_max_profiles_lbl",
        "ras_nrs_cache_lbl",
        "ras_note",
        "msg_ras_live_title",
        "msg_ras_live_body",
        "nrs_dest_title",
        "nrs_dest_hint",
        "nrs_params_title",
        "nrs_btn_all",
        "nrs_btn_areas",
        "nrs_probe_btn",
        "nrs_probe_checking",
        "nrs_probe_ok",
        "nrs_probe_err",
        "nrs_active_only_chk",
        "nrs_probe_chk",
        "nrs_fallback_chk",
        "nrs_cache_only_chk",
        "nrs_cache_path_lbl",
        "nrs_note",
        "stat_ras_publications",
        "stat_nrs_editions",
        "run_xlsx_chk_ras",
        "run_csv_chk_ras",
        "run_xlsx_chk_nrs",
        "run_csv_chk_nrs",
    )
    for key in required_nacid_keys:
        assert key in en and isinstance(en[key], str) and en[key].strip()
        assert key in bg and isinstance(bg[key], str) and bg[key].strip()
        ph_en = set(re.findall(r"\{[a-zA-Z0-9_]+\}", en[key]))
        ph_bg = set(re.findall(r"\{[a-zA-Z0-9_]+\}", bg[key]))
        assert ph_en == ph_bg, f"Placeholder mismatch in key {key}: EN={ph_en}, BG={ph_bg}"

    assert "11" in en["app_title"] and "11" in bg["app_title"]


def test_gui_modules_wire_nacid_ras_and_nrs_cleanly():
    app_src = (ROOT / "gui" / "app.py").read_text(encoding="utf-8")
    scope_src = (ROOT / "gui" / "tabs" / "tab_scope.py").read_text(encoding="utf-8")
    run_src = (ROOT / "gui" / "tabs" / "tab_run.py").read_text(encoding="utf-8")

    for src, fname in ((app_src, "gui/app.py"), (scope_src, "gui/tabs/tab_scope.py"), (run_src, "gui/tabs/tab_run.py")):
        ast.parse(src, filename=fname)

    assert '"nacid_ras": ras_cfg' in app_src
    assert '"nacid_nrs": self.tab_scope.get_nacid_nrs_config()' in app_src
    assert "msg_ras_live_title" in app_src

    assert '"nacid_ras"' in scope_src and '"nacid_nrs"' in scope_src
    assert "def get_nacid_ras_config" in scope_src
    assert "def get_nacid_nrs_config" in scope_src
    assert "def _probe_nrs_availability" in scope_src

    assert '"nacid_ras"' in run_src and '"nacid_nrs"' in run_src
    assert "stat_ras_publications" in run_src and "stat_nrs_editions" in run_src
    assert "run_xlsx_chk_ras" in run_src and "run_xlsx_chk_nrs" in run_src
