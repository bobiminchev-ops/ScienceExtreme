"""Tab 1: Scope, Destinations, 4-Tier Geographic Filter & Temporal Window."""

import asyncio
import csv
import re
import threading
from datetime import date, timedelta
from pathlib import Path
from tkinter import filedialog
from typing import Any, Dict, List

import customtkinter as ctk

from core.geo_scope import (
    GEO_SCOPE_MODES,
    list_bg_city_presets,
    load_bg_geo_directory,
    parse_destination_line,
)
from gui.widgets import PlatformBadgeWidget, ScrollableDropdownCombo, reset_scroll_position
from connectors.nacid_nrs.connector import NACIDNRSConnector
from connectors.nacid_ras.connector import NACIDRASConnector
from connectors.ntr_bulgaria.connector import NTRBulgariaConnector

API_ONLY_PLATFORMS = (
    "eurostat_aviation",
    "eurostat_tourism",
    "eurostat_business",
    "ntr_bulgaria",
    "nsi_bulgaria",
    "oecd_tourism",
    "eu_tourism_dashboard",
    "nacid_ras",
    "nacid_nrs",
)


SORT_KEYS = ["stars_desc", "price_asc", "rating_desc", "distance_asc", "default"]


class ScopeTab(ctk.CTkScrollableFrame):
    def __init__(self, parent, translator):
        super().__init__(parent)
        self.tr = translator
        self.bg_dir = load_bg_geo_directory()
        self.geo_mode_var = "strict"
        self.sort_key_var = "stars_desc"
        self._preset_map: Dict[str, Dict[str, Any]] = {}
        self._all_preset_labels: List[str] = []
        self._ntr_conn = NTRBulgariaConnector()
        self._ras_conn = NACIDRASConnector()
        self._nrs_conn = NACIDNRSConnector()
        self._ntr_type_label_to_val: Dict[str, str] = {}
        self._ntr_kw_mode_label_to_val: Dict[str, str] = {}
        self._platform_id = "booking"
        self._theme_name = "dark"
        self._build()

    def _build(self):
        # Destinations header + Active Platform transparent badge (top-right)
        self.dest_hdr = ctk.CTkFrame(self, fg_color="transparent")
        self.dest_hdr.pack(fill="x", padx=12, pady=(6, 4))
        dest_hdr_left = ctk.CTkFrame(self.dest_hdr, fg_color="transparent")
        dest_hdr_left.pack(side="left", fill="x", expand=True)
        self.lbl_dest_title = ctk.CTkLabel(dest_hdr_left, font=ctk.CTkFont(size=14, weight="bold"), anchor="w")
        self.lbl_dest_title.pack(anchor="w", pady=(2, 2))
        self.lbl_dest_hint = ctk.CTkLabel(dest_hdr_left, text_color="gray", font=ctk.CTkFont(size=12), anchor="w")
        self.lbl_dest_hint.pack(anchor="w", pady=(0, 2))
        self.platform_badge = PlatformBadgeWidget(
            self.dest_hdr, platform_id=self._platform_id, theme_name=self._theme_name, width=170, height=48
        )
        self.platform_badge.pack(side="right", padx=(10, 0))

        self.dest_text = ctk.CTkTextbox(self, height=110)
        self.dest_text.pack(fill="x", padx=12, pady=(0, 6))
        self.dest_text.insert("1.0", "Burgas;Големи градски центрове;bg\nStara Zagora;Големи градски центрове;bg")

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=12, pady=(0, 10))
        self.btn_load = ctk.CTkButton(btn_row, width=160, command=self._load_destinations_file)
        self.btn_load.pack(side="left", padx=(0, 8))
        self.btn_paste = ctk.CTkButton(btn_row, width=150, fg_color="#0F766E", hover_color="#115E59", command=self._paste_destinations)
        self.btn_paste.pack(side="left", padx=(0, 8))
        self.btn_clear = ctk.CTkButton(btn_row, width=100, fg_color="#555555", hover_color="#444444", command=self._clear_destinations)
        self.btn_clear.pack(side="left")

        # Dedicated Accommodation: Search by Name section (Booking.com / Google Maps)
        self.lbl_prop_search = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"), text_color="#0F766E")
        self.lbl_prop_search.pack(anchor="w", padx=12, pady=(4, 4))

        self.prop_search_frame = ctk.CTkFrame(self, border_width=1, border_color="#0F766E")
        self.prop_search_frame.pack(fill="x", padx=12, pady=(0, 10))

        prop_row = ctk.CTkFrame(self.prop_search_frame, fg_color="transparent")
        prop_row.pack(fill="x", padx=12, pady=(8, 4))
        self.ent_prop_search = ctk.CTkEntry(prop_row)
        self.ent_prop_search.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.btn_clear_prop = ctk.CTkButton(
            prop_row,
            width=96,
            fg_color="#555555",
            hover_color="#444444",
            command=self._clear_prop_search,
        )
        self.btn_clear_prop.pack(side="left")

        self.lbl_prop_search_hint = ctk.CTkLabel(
            self.prop_search_frame,
            text_color="gray",
            wraplength=760,
            justify="left",
            font=ctk.CTkFont(size=12),
        )
        self.lbl_prop_search_hint.pack(anchor="w", padx=12, pady=(0, 8))

        # 4-Tier Geographic Scope & Filter section
        self.lbl_geo_title = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.lbl_geo_title.pack(anchor="w", padx=12, pady=(4, 4))

        self.geo_frame = ctk.CTkFrame(self)
        self.geo_frame.pack(fill="x", padx=12, pady=(0, 10))

        mode_row = ctk.CTkFrame(self.geo_frame, fg_color="transparent")
        mode_row.pack(fill="x", padx=12, pady=(8, 4))
        self.lbl_geo_mode = ctk.CTkLabel(mode_row, width=170, anchor="w")
        self.lbl_geo_mode.pack(side="left")
        self.cmb_geo_mode = ctk.CTkOptionMenu(mode_row, values=list(GEO_SCOPE_MODES), width=330, command=self._on_geo_mode_selected)
        self.cmb_geo_mode.pack(side="left", padx=(6, 0))

        preset_row = ctk.CTkFrame(self.geo_frame, fg_color="transparent")
        preset_row.pack(fill="x", padx=12, pady=4)
        self.lbl_geo_preset = ctk.CTkLabel(preset_row, width=170, anchor="w")
        self.lbl_geo_preset.pack(side="left")
        self.cmb_bg_preset = ScrollableDropdownCombo(
            preset_row,
            values=["—"],
            width=310,
            theme_name=self._theme_name,
            on_submit=lambda _val: self._apply_bg_preset(append=False),
        )
        self.cmb_bg_preset.pack(side="left", padx=(6, 8))
        self.btn_apply_preset = ctk.CTkButton(preset_row, width=135, command=lambda: self._apply_bg_preset(append=False))
        self.btn_apply_preset.pack(side="left", padx=(0, 6))
        self.btn_append_preset = ctk.CTkButton(
            preset_row,
            width=96,
            fg_color="#0F766E",
            hover_color="#115E59",
            command=lambda: self._apply_bg_preset(append=True),
        )
        self.btn_append_preset.pack(side="left")

        self.var_city_only = ctk.BooleanVar(value=True)
        self.chk_city_only = ctk.CTkCheckBox(
            self.geo_frame,
            variable=self.var_city_only,
            command=self._on_city_only_toggle,
        )
        self.chk_city_only.pack(anchor="w", padx=12, pady=(2, 4))

        allow_row = ctk.CTkFrame(self.geo_frame, fg_color="transparent")
        allow_row.pack(fill="x", padx=12, pady=4)
        self.lbl_geo_allow = ctk.CTkLabel(allow_row, width=290, anchor="w")
        self.lbl_geo_allow.pack(side="left")
        self.ent_geo_allowlist = ctk.CTkEntry(allow_row)
        self.ent_geo_allowlist.pack(side="left", fill="x", expand=True, padx=(6, 0))

        self.var_geo_enforce = ctk.BooleanVar(value=True)
        self.chk_geo_enforce = ctk.CTkCheckBox(self.geo_frame, variable=self.var_geo_enforce)
        self.chk_geo_enforce.pack(anchor="w", padx=12, pady=(4, 2))

        self.var_auto_split = ctk.BooleanVar(value=True)
        self.chk_auto_split = ctk.CTkCheckBox(self.geo_frame, variable=self.var_auto_split)
        self.chk_auto_split.pack(anchor="w", padx=12, pady=(2, 8))

        # Property Types section
        self.lbl_types_title = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.lbl_types_title.pack(anchor="w", padx=12, pady=(4, 4))

        self.types_frame = ctk.CTkFrame(self)
        self.types_frame.pack(fill="x", padx=12, pady=(0, 10))

        self.var_hotels = ctk.BooleanVar(value=True)
        self.var_apartments = ctk.BooleanVar(value=False)
        self.var_guesthouses = ctk.BooleanVar(value=False)
        self.var_all = ctk.BooleanVar(value=False)

        self.chk_hotels = ctk.CTkCheckBox(self.types_frame, variable=self.var_hotels, command=self._on_specific_type)
        self.chk_hotels.grid(row=0, column=0, sticky="w", padx=12, pady=6)
        self.chk_apartments = ctk.CTkCheckBox(self.types_frame, variable=self.var_apartments, command=self._on_specific_type)
        self.chk_apartments.grid(row=0, column=1, sticky="w", padx=12, pady=6)
        self.chk_guesthouses = ctk.CTkCheckBox(self.types_frame, variable=self.var_guesthouses, command=self._on_specific_type)
        self.chk_guesthouses.grid(row=1, column=0, sticky="w", padx=12, pady=6)
        self.chk_all = ctk.CTkCheckBox(self.types_frame, variable=self.var_all, command=self._on_all_types)
        self.chk_all.grid(row=1, column=1, sticky="w", padx=12, pady=6)

        # Booking.com Star Category Filter section (shown ONLY when platform == booking)
        self.lbl_stars_title = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.lbl_stars_title.pack(anchor="w", padx=12, pady=(4, 4))

        self.stars_frame = ctk.CTkFrame(self)
        self.stars_frame.pack(fill="x", padx=12, pady=(0, 10))

        stars_row = ctk.CTkFrame(self.stars_frame, fg_color="transparent")
        stars_row.pack(fill="x", padx=12, pady=(8, 2))

        self.var_stars_all = ctk.BooleanVar(value=True)
        self.chk_stars_all = ctk.CTkCheckBox(
            stars_row, variable=self.var_stars_all, command=self._on_all_stars
        )
        self.chk_stars_all.pack(side="left", padx=(0, 14))

        self._star_vars: Dict[str, ctk.BooleanVar] = {}
        self._star_chks: Dict[str, ctk.CTkCheckBox] = {}
        for star_code in ("5", "4", "3", "2", "1", "0"):
            var = ctk.BooleanVar(value=False)
            chk = ctk.CTkCheckBox(
                stars_row,
                variable=var,
                width=72 if star_code != "0" else 135,
                command=self._on_specific_star,
            )
            chk.pack(side="left", padx=(0, 10))
            self._star_vars[star_code] = var
            self._star_chks[star_code] = chk

        self.lbl_stars_hint = ctk.CTkLabel(
            self.stars_frame,
            text_color="gray",
            wraplength=760,
            justify="left",
            font=ctk.CTkFont(size=11),
        )
        self.lbl_stars_hint.pack(anchor="w", padx=12, pady=(2, 8))

        # Temporal window, currency, pagination
        self.lbl_params_title = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.lbl_params_title.pack(anchor="w", padx=12, pady=(4, 4))

        self.grid_frame = ctk.CTkFrame(self)
        self.grid_frame.pack(fill="x", padx=12, pady=(0, 12))

        self.var_no_dates = ctk.BooleanVar(value=False)
        self.chk_no_dates = ctk.CTkCheckBox(self.grid_frame, variable=self.var_no_dates, command=self._on_no_dates_toggle)
        self.chk_no_dates.grid(row=0, column=0, columnspan=4, sticky="w", padx=12, pady=(8, 4))

        default_in = (date.today() + timedelta(days=30)).isoformat()
        default_out = (date.today() + timedelta(days=31)).isoformat()

        self.lbl_checkin = ctk.CTkLabel(self.grid_frame)
        self.lbl_checkin.grid(row=1, column=0, sticky="w", padx=12, pady=6)
        self.ent_checkin = ctk.CTkEntry(self.grid_frame, width=140)
        self.ent_checkin.insert(0, default_in)
        self.ent_checkin.grid(row=1, column=1, sticky="w", padx=8, pady=6)

        self.lbl_checkout = ctk.CTkLabel(self.grid_frame)
        self.lbl_checkout.grid(row=1, column=2, sticky="w", padx=12, pady=6)
        self.ent_checkout = ctk.CTkEntry(self.grid_frame, width=140)
        self.ent_checkout.insert(0, default_out)
        self.ent_checkout.grid(row=1, column=3, sticky="w", padx=8, pady=6)

        self.lbl_currency = ctk.CTkLabel(self.grid_frame)
        self.lbl_currency.grid(row=2, column=0, sticky="w", padx=12, pady=6)
        self.cmb_currency = ctk.CTkOptionMenu(self.grid_frame, values=["EUR", "USD", "GBP", "CHF"], width=140)
        self.cmb_currency.set("EUR")
        self.cmb_currency.grid(row=2, column=1, sticky="w", padx=8, pady=6)

        self.lbl_site_lang = ctk.CTkLabel(self.grid_frame)
        self.lbl_site_lang.grid(row=2, column=2, sticky="w", padx=12, pady=6)
        self.cmb_site_lang = ctk.CTkOptionMenu(self.grid_frame, values=["en-us", "bg-bg"], width=140)
        self.cmb_site_lang.set("en-us")
        self.cmb_site_lang.grid(row=2, column=3, sticky="w", padx=8, pady=6)

        self.lbl_max_pages = ctk.CTkLabel(self.grid_frame)
        self.lbl_max_pages.grid(row=3, column=0, sticky="w", padx=12, pady=6)
        self.ent_max_pages = ctk.CTkEntry(self.grid_frame, width=140)
        self.ent_max_pages.insert(0, "2")
        self.ent_max_pages.grid(row=3, column=1, sticky="w", padx=8, pady=6)

        self.lbl_sort = ctk.CTkLabel(self.grid_frame)
        self.lbl_sort.grid(row=3, column=2, sticky="w", padx=12, pady=6)
        self.cmb_sort = ctk.CTkOptionMenu(self.grid_frame, values=SORT_KEYS, width=180, command=self._on_sort_selected)
        self.cmb_sort.grid(row=3, column=3, sticky="w", padx=8, pady=6)


        # Dedicated Eurostat Aviation controls card (shown ONLY when platform == eurostat_aviation)
        self.lbl_eu_title = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.eu_frame = ctk.CTkFrame(self)

        eu_presets = ctk.CTkFrame(self.eu_frame, fg_color="transparent")
        eu_presets.pack(fill="x", padx=12, pady=(10, 6))
        self.btn_eu_boj_var = ctk.CTkButton(
            eu_presets,
            width=250,
            fg_color="#0F766E",
            hover_color="#115E59",
            command=self._load_eu_boj_var,
        )
        self.btn_eu_boj_var.pack(side="left", padx=(0, 8))
        self.btn_eu_all_bg = ctk.CTkButton(
            eu_presets,
            width=270,
            command=self._load_eu_all_bg,
        )
        self.btn_eu_all_bg.pack(side="left")

        eu_years = ctk.CTkFrame(self.eu_frame, fg_color="transparent")
        eu_years.pack(fill="x", padx=12, pady=6)
        self.lbl_eu_start = ctk.CTkLabel(eu_years, width=120, anchor="w")
        self.lbl_eu_start.pack(side="left")
        self.ent_eu_start = ctk.CTkEntry(eu_years, width=90)
        self.ent_eu_start.insert(0, "2015")
        self.ent_eu_start.pack(side="left", padx=(0, 18))

        self.lbl_eu_end = ctk.CTkLabel(eu_years, width=120, anchor="w")
        self.lbl_eu_end.pack(side="left")
        self.ent_eu_end = ctk.CTkEntry(eu_years, width=90)
        self.ent_eu_end.insert(0, "2026")
        self.ent_eu_end.pack(side="left")

        self.var_eu_apal = ctk.BooleanVar(value=True)
        self.chk_eu_apal = ctk.CTkCheckBox(self.eu_frame, variable=self.var_eu_apal)
        self.chk_eu_apal.pack(anchor="w", padx=12, pady=(6, 3))

        self.var_eu_paoa = ctk.BooleanVar(value=True)
        self.chk_eu_paoa = ctk.CTkCheckBox(self.eu_frame, variable=self.var_eu_paoa)
        self.chk_eu_paoa.pack(anchor="w", padx=12, pady=(2, 6))

        self.lbl_eu_note = ctk.CTkLabel(
            self.eu_frame,
            text_color="gray",
            wraplength=760,
            justify="left",
            font=ctk.CTkFont(size=12),
        )
        self.lbl_eu_note.pack(anchor="w", padx=12, pady=(2, 10))

        # Dedicated NTR Bulgaria (Национален туристически регистър) controls card
        self.lbl_ntr_title = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.ntr_frame = ctk.CTkFrame(self)

        ntr_presets = ctk.CTkFrame(self.ntr_frame, fg_color="transparent")
        ntr_presets.pack(fill="x", padx=12, pady=(10, 6))
        self.btn_ntr_burgas = ctk.CTkButton(
            ntr_presets, width=165, fg_color="#0F766E", hover_color="#115E59", command=self._load_ntr_burgas_mun
        )
        self.btn_ntr_burgas.pack(side="left", padx=(0, 8))
        self.btn_ntr_burgas_prov = ctk.CTkButton(
            ntr_presets, width=230, command=self._load_ntr_burgas_prov
        )
        self.btn_ntr_burgas_prov.pack(side="left", padx=(0, 8))
        self.btn_ntr_all_bg = ctk.CTkButton(
            ntr_presets, width=190, fg_color="#555555", hover_color="#444444", command=self._load_ntr_all_bg
        )
        self.btn_ntr_all_bg.pack(side="left")

        ntr_mun_row = ctk.CTkFrame(self.ntr_frame, fg_color="transparent")
        ntr_mun_row.pack(fill="x", padx=12, pady=4)
        self.lbl_ntr_mun = ctk.CTkLabel(ntr_mun_row, width=195, anchor="w")
        self.lbl_ntr_mun.pack(side="left")
        self.cmb_ntr_mun = ScrollableDropdownCombo(
            ntr_mun_row,
            values=self._ntr_conn.municipalities,
            width=240,
            theme_name=self._theme_name,
            on_submit=lambda _val: self._apply_ntr_mun(append=False),
        )
        self.cmb_ntr_mun.set("Бургас" if "Бургас" in self._ntr_conn.municipalities else self._ntr_conn.municipalities[0])
        self.cmb_ntr_mun.pack(side="left", padx=(6, 8))
        self.btn_ntr_add_mun = ctk.CTkButton(ntr_mun_row, width=145, command=lambda: self._apply_ntr_mun(append=False))
        self.btn_ntr_add_mun.pack(side="left", padx=(0, 6))
        self.btn_ntr_append_mun = ctk.CTkButton(
            ntr_mun_row,
            width=96,
            fg_color="#0F766E",
            hover_color="#115E59",
            command=lambda: self._apply_ntr_mun(append=True),
        )
        self.btn_ntr_append_mun.pack(side="left")

        ntr_grid = ctk.CTkFrame(self.ntr_frame, fg_color="transparent")
        ntr_grid.pack(fill="x", padx=12, pady=4)

        self.lbl_ntr_type = ctk.CTkLabel(ntr_grid, width=140, anchor="w")
        self.lbl_ntr_type.grid(row=0, column=0, sticky="w", pady=4)
        self.cmb_ntr_type = ctk.CTkOptionMenu(ntr_grid, values=["ALL"], width=270)
        self.cmb_ntr_type.grid(row=0, column=1, sticky="w", padx=(6, 16), pady=4)

        self.lbl_ntr_star = ctk.CTkLabel(ntr_grid, width=140, anchor="w")
        self.lbl_ntr_star.grid(row=0, column=2, sticky="w", pady=4)
        self.cmb_ntr_star = ctk.CTkOptionMenu(ntr_grid, values=["ALL", "1", "2", "3", "4", "5"], width=110)
        self.cmb_ntr_star.grid(row=0, column=3, sticky="w", padx=(6, 0), pady=4)

        self.lbl_ntr_city = ctk.CTkLabel(ntr_grid, width=140, anchor="w")
        self.lbl_ntr_city.grid(row=1, column=0, sticky="w", pady=4)
        self.ent_ntr_city = ctk.CTkEntry(ntr_grid, width=270)
        self.ent_ntr_city.grid(row=1, column=1, sticky="w", padx=(6, 16), pady=4)

        ntr_kw_row = ctk.CTkFrame(self.ntr_frame, fg_color="transparent")
        ntr_kw_row.pack(fill="x", padx=12, pady=(4, 2))
        self.lbl_ntr_kw = ctk.CTkLabel(ntr_kw_row, width=195, anchor="w")
        self.lbl_ntr_kw.pack(side="left")
        self.ent_ntr_kw = ctk.CTkEntry(ntr_kw_row)
        self.ent_ntr_kw.pack(side="left", fill="x", expand=True, padx=(6, 8))
        self.btn_ntr_clear_kw = ctk.CTkButton(
            ntr_kw_row,
            width=84,
            fg_color="#555555",
            hover_color="#444444",
            command=self._clear_ntr_kw,
        )
        self.btn_ntr_clear_kw.pack(side="left")

        ntr_kw_mode_row = ctk.CTkFrame(self.ntr_frame, fg_color="transparent")
        ntr_kw_mode_row.pack(fill="x", padx=12, pady=(2, 2))
        self.lbl_ntr_kw_mode = ctk.CTkLabel(ntr_kw_mode_row, width=195, anchor="w")
        self.lbl_ntr_kw_mode.pack(side="left")
        self.cmb_ntr_kw_mode = ctk.CTkOptionMenu(ntr_kw_mode_row, values=["name_word"], width=250)
        self.cmb_ntr_kw_mode.pack(side="left", padx=(6, 0))

        self.lbl_ntr_kw_hint = ctk.CTkLabel(
            self.ntr_frame,
            text_color="gray",
            wraplength=760,
            justify="left",
            font=ctk.CTkFont(size=11),
        )
        self.lbl_ntr_kw_hint.pack(anchor="w", padx=12, pady=(0, 4))

        beds_row = ctk.CTkFrame(self.ntr_frame, fg_color="transparent")
        beds_row.pack(fill="x", padx=12, pady=4)
        self.lbl_ntr_beds = ctk.CTkLabel(beds_row, width=195, anchor="w")
        self.lbl_ntr_beds.pack(side="left")
        self.ent_ntr_beds_from = ctk.CTkEntry(beds_row, width=75)
        self.ent_ntr_beds_from.pack(side="left", padx=(6, 6))
        ctk.CTkLabel(beds_row, text="–").pack(side="left")
        self.ent_ntr_beds_to = ctk.CTkEntry(beds_row, width=75)
        self.ent_ntr_beds_to.pack(side="left", padx=(6, 0))

        self.var_ntr_details = ctk.BooleanVar(value=True)
        self.chk_ntr_details = ctk.CTkCheckBox(self.ntr_frame, variable=self.var_ntr_details)
        self.chk_ntr_details.pack(anchor="w", padx=12, pady=(6, 3))

        self.var_ntr_anon_persons = ctk.BooleanVar(value=True)
        self.chk_ntr_anon_persons = ctk.CTkCheckBox(self.ntr_frame, variable=self.var_ntr_anon_persons)
        self.chk_ntr_anon_persons.pack(anchor="w", padx=12, pady=(2, 3))

        self.var_ntr_contacts = ctk.BooleanVar(value=False)
        self.chk_ntr_contacts = ctk.CTkCheckBox(self.ntr_frame, variable=self.var_ntr_contacts)
        self.chk_ntr_contacts.pack(anchor="w", padx=12, pady=(2, 6))

        self.lbl_ntr_note = ctk.CTkLabel(
            self.ntr_frame, text_color="gray", wraplength=760, justify="left", font=ctk.CTkFont(size=12)
        )
        self.lbl_ntr_note.pack(anchor="w", padx=12, pady=(2, 10))


        # Dedicated Eurostat Tourism controls card (shown ONLY when platform == eurostat_tourism)
        self.lbl_et_title = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.et_frame = ctk.CTkFrame(self)

        et_presets = ctk.CTkFrame(self.et_frame, fg_color="transparent")
        et_presets.pack(fill="x", padx=12, pady=(10, 4))
        self.btn_et_top4 = ctk.CTkButton(
            et_presets, width=370, fg_color="#0F766E", hover_color="#115E59", command=self._load_et_bg_top4
        )
        self.btn_et_top4.pack(side="left", padx=(0, 8))

        et_presets2 = ctk.CTkFrame(self.et_frame, fg_color="transparent")
        et_presets2.pack(fill="x", padx=12, pady=(2, 6))
        self.btn_et_28 = ctk.CTkButton(et_presets2, width=285, command=self._load_et_bg_28)
        self.btn_et_28.pack(side="left", padx=(0, 8))
        self.btn_et_eu = ctk.CTkButton(
            et_presets2, width=325, fg_color="#555555", hover_color="#444444", command=self._load_et_bg_eu
        )
        self.btn_et_eu.pack(side="left")

        et_years = ctk.CTkFrame(self.et_frame, fg_color="transparent")
        et_years.pack(fill="x", padx=12, pady=6)
        self.lbl_et_start = ctk.CTkLabel(et_years, width=120, anchor="w")
        self.lbl_et_start.pack(side="left")
        self.ent_et_start = ctk.CTkEntry(et_years, width=90)
        self.ent_et_start.insert(0, "2018")
        self.ent_et_start.pack(side="left", padx=(0, 18))

        self.lbl_et_end = ctk.CTkLabel(et_years, width=120, anchor="w")
        self.lbl_et_end.pack(side="left")
        self.ent_et_end = ctk.CTkEntry(et_years, width=90)
        self.ent_et_end.insert(0, "2026")
        self.ent_et_end.pack(side="left")

        self.var_et_monthly = ctk.BooleanVar(value=True)
        self.chk_et_monthly = ctk.CTkCheckBox(self.et_frame, variable=self.var_et_monthly)
        self.chk_et_monthly.pack(anchor="w", padx=12, pady=(6, 3))

        self.var_et_regional = ctk.BooleanVar(value=True)
        self.chk_et_regional = ctk.CTkCheckBox(self.et_frame, variable=self.var_et_regional)
        self.chk_et_regional.pack(anchor="w", padx=12, pady=(2, 3))

        self.var_et_platforms = ctk.BooleanVar(value=True)
        self.chk_et_platforms = ctk.CTkCheckBox(self.et_frame, variable=self.var_et_platforms)
        self.chk_et_platforms.pack(anchor="w", padx=12, pady=(2, 6))

        self.lbl_et_note = ctk.CTkLabel(
            self.et_frame, text_color="gray", wraplength=760, justify="left", font=ctk.CTkFont(size=12)
        )
        self.lbl_et_note.pack(anchor="w", padx=12, pady=(2, 10))


        # Dedicated Eurostat Business & Cities controls card (shown ONLY when platform == eurostat_business)
        self.lbl_eb_title = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.eb_frame = ctk.CTkFrame(self)

        eb_presets = ctk.CTkFrame(self.eb_frame, fg_color="transparent")
        eb_presets.pack(fill="x", padx=12, pady=(10, 4))
        self.btn_eb_top4 = ctk.CTkButton(
            eb_presets, width=420, fg_color="#0F766E", hover_color="#115E59", command=self._load_eb_top4
        )
        self.btn_eb_top4.pack(side="left", padx=(0, 8))

        eb_presets2 = ctk.CTkFrame(self.eb_frame, fg_color="transparent")
        eb_presets2.pack(fill="x", padx=12, pady=(2, 6))
        self.btn_eb_all28 = ctk.CTkButton(eb_presets2, width=320, command=self._load_eb_all28)
        self.btn_eb_all28.pack(side="left", padx=(0, 8))
        self.btn_eb_cities18 = ctk.CTkButton(
            eb_presets2, width=340, fg_color="#555555", hover_color="#444444", command=self._load_eb_cities18
        )
        self.btn_eb_cities18.pack(side="left")

        eb_years = ctk.CTkFrame(self.eb_frame, fg_color="transparent")
        eb_years.pack(fill="x", padx=12, pady=6)
        self.lbl_eb_start = ctk.CTkLabel(eb_years, width=120, anchor="w")
        self.lbl_eb_start.pack(side="left")
        self.ent_eb_start = ctk.CTkEntry(eb_years, width=90)
        self.ent_eb_start.insert(0, "2018")
        self.ent_eb_start.pack(side="left", padx=(0, 18))

        self.lbl_eb_end = ctk.CTkLabel(eb_years, width=120, anchor="w")
        self.lbl_eb_end.pack(side="left")
        self.ent_eb_end = ctk.CTkEntry(eb_years, width=90)
        self.ent_eb_end.insert(0, "2026")
        self.ent_eb_end.pack(side="left")

        self.var_eb_bd = ctk.BooleanVar(value=True)
        self.chk_eb_bd = ctk.CTkCheckBox(self.eb_frame, variable=self.var_eb_bd)
        self.chk_eb_bd.pack(anchor="w", padx=12, pady=(6, 3))

        self.var_eb_macro = ctk.BooleanVar(value=True)
        self.chk_eb_macro = ctk.CTkCheckBox(self.eb_frame, variable=self.var_eb_macro)
        self.chk_eb_macro.pack(anchor="w", padx=12, pady=(2, 3))

        self.var_eb_cities = ctk.BooleanVar(value=True)
        self.chk_eb_cities = ctk.CTkCheckBox(self.eb_frame, variable=self.var_eb_cities)
        self.chk_eb_cities.pack(anchor="w", padx=12, pady=(2, 6))

        self.lbl_eb_note = ctk.CTkLabel(
            self.eb_frame, text_color="gray", wraplength=760, justify="left", font=ctk.CTkFont(size=12)
        )
        self.lbl_eb_note.pack(anchor="w", padx=12, pady=(2, 10))


        # Dedicated NSI Bulgaria (НСИ Отворени данни) controls card (shown ONLY when platform == nsi_bulgaria)
        self.lbl_nsi_title = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.nsi_frame = ctk.CTkFrame(self)

        nsi_presets = ctk.CTkFrame(self.nsi_frame, fg_color="transparent")
        nsi_presets.pack(fill="x", padx=12, pady=(10, 4))
        self.btn_nsi_top4 = ctk.CTkButton(
            nsi_presets, width=400, fg_color="#0F766E", hover_color="#115E59", command=self._load_nsi_top4
        )
        self.btn_nsi_top4.pack(side="left", padx=(0, 8))

        nsi_presets2 = ctk.CTkFrame(self.nsi_frame, fg_color="transparent")
        nsi_presets2.pack(fill="x", padx=12, pady=(2, 6))
        self.btn_nsi_all28 = ctk.CTkButton(nsi_presets2, width=295, command=self._load_nsi_all28)
        self.btn_nsi_all28.pack(side="left", padx=(0, 8))
        self.btn_nsi_burgas = ctk.CTkButton(
            nsi_presets2, width=335, fg_color="#555555", hover_color="#444444", command=self._load_nsi_burgas
        )
        self.btn_nsi_burgas.pack(side="left")

        nsi_years = ctk.CTkFrame(self.nsi_frame, fg_color="transparent")
        nsi_years.pack(fill="x", padx=12, pady=6)
        self.lbl_nsi_start = ctk.CTkLabel(nsi_years, width=120, anchor="w")
        self.lbl_nsi_start.pack(side="left")
        self.ent_nsi_start = ctk.CTkEntry(nsi_years, width=90)
        self.ent_nsi_start.insert(0, "2018")
        self.ent_nsi_start.pack(side="left", padx=(0, 18))

        self.lbl_nsi_end = ctk.CTkLabel(nsi_years, width=120, anchor="w")
        self.lbl_nsi_end.pack(side="left")
        self.ent_nsi_end = ctk.CTkEntry(nsi_years, width=90)
        self.ent_nsi_end.insert(0, "2026")
        self.ent_nsi_end.pack(side="left")

        self.var_nsi_tourism = ctk.BooleanVar(value=True)
        self.chk_nsi_tourism = ctk.CTkCheckBox(self.nsi_frame, variable=self.var_nsi_tourism)
        self.chk_nsi_tourism.pack(anchor="w", padx=12, pady=(6, 3))

        self.var_nsi_business = ctk.BooleanVar(value=False)
        self.chk_nsi_business = ctk.CTkCheckBox(self.nsi_frame, variable=self.var_nsi_business)
        self.chk_nsi_business.pack(anchor="w", padx=12, pady=(2, 3))

        self.var_nsi_regional = ctk.BooleanVar(value=False)
        self.chk_nsi_regional = ctk.CTkCheckBox(self.nsi_frame, variable=self.var_nsi_regional)
        self.chk_nsi_regional.pack(anchor="w", padx=12, pady=(2, 6))

        nsi_cust_row = ctk.CTkFrame(self.nsi_frame, fg_color="transparent")
        nsi_cust_row.pack(fill="x", padx=12, pady=(2, 6))
        self.lbl_nsi_custom = ctk.CTkLabel(nsi_cust_row, width=290, anchor="w")
        self.lbl_nsi_custom.pack(side="left")
        self.ent_nsi_custom = ctk.CTkEntry(nsi_cust_row, placeholder_text="напр. 1227, 240, 860")
        self.ent_nsi_custom.pack(side="left", fill="x", expand=True, padx=(6, 0))

        self.lbl_nsi_note = ctk.CTkLabel(
            self.nsi_frame, text_color="gray", wraplength=760, justify="left", font=ctk.CTkFont(size=12)
        )
        self.lbl_nsi_note.pack(anchor="w", padx=12, pady=(2, 10))


        # Dedicated OECD Tourism (ОИСР) controls card (shown ONLY when platform == oecd_tourism)
        self.lbl_oecd_title = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.oecd_frame = ctk.CTkFrame(self)

        oecd_p1 = ctk.CTkFrame(self.oecd_frame, fg_color="transparent")
        oecd_p1.pack(fill="x", padx=12, pady=(10, 4))
        self.btn_oecd_comp = ctk.CTkButton(
            oecd_p1, width=430, fg_color="#0F766E", hover_color="#115E59", command=self._load_oecd_comp
        )
        self.btn_oecd_comp.pack(side="left", padx=(0, 8))

        oecd_p2 = ctk.CTkFrame(self.oecd_frame, fg_color="transparent")
        oecd_p2.pack(fill="x", padx=12, pady=(2, 6))
        self.btn_oecd_all = ctk.CTkButton(oecd_p2, width=320, command=self._load_oecd_all)
        self.btn_oecd_all.pack(side="left", padx=(0, 8))
        self.btn_oecd_bgr = ctk.CTkButton(
            oecd_p2, width=210, fg_color="#555555", hover_color="#444444", command=self._load_oecd_bgr
        )
        self.btn_oecd_bgr.pack(side="left")

        oecd_years = ctk.CTkFrame(self.oecd_frame, fg_color="transparent")
        oecd_years.pack(fill="x", padx=12, pady=6)
        self.lbl_oecd_start = ctk.CTkLabel(oecd_years, width=120, anchor="w")
        self.lbl_oecd_start.pack(side="left")
        self.ent_oecd_start = ctk.CTkEntry(oecd_years, width=90)
        self.ent_oecd_start.insert(0, "2018")
        self.ent_oecd_start.pack(side="left", padx=(0, 18))

        self.lbl_oecd_end = ctk.CTkLabel(oecd_years, width=120, anchor="w")
        self.lbl_oecd_end.pack(side="left")
        self.ent_oecd_end = ctk.CTkEntry(oecd_years, width=90)
        self.ent_oecd_end.insert(0, "2026")
        self.ent_oecd_end.pack(side="left")

        self.var_oecd_flows = ctk.BooleanVar(value=True)
        self.chk_oecd_flows = ctk.CTkCheckBox(self.oecd_frame, variable=self.var_oecd_flows)
        self.chk_oecd_flows.pack(anchor="w", padx=12, pady=(6, 3))

        self.var_oecd_econ = ctk.BooleanVar(value=True)
        self.chk_oecd_econ = ctk.CTkCheckBox(self.oecd_frame, variable=self.var_oecd_econ)
        self.chk_oecd_econ.pack(anchor="w", padx=12, pady=(2, 3))

        self.var_oecd_ent = ctk.BooleanVar(value=True)
        self.chk_oecd_ent = ctk.CTkCheckBox(self.oecd_frame, variable=self.var_oecd_ent)
        self.chk_oecd_ent.pack(anchor="w", padx=12, pady=(2, 6))

        self.lbl_oecd_note = ctk.CTkLabel(
            self.oecd_frame, text_color="gray", wraplength=760, justify="left", font=ctk.CTkFont(size=12)
        )
        self.lbl_oecd_note.pack(anchor="w", padx=12, pady=(2, 10))

        # Dedicated EU Tourism Dashboard (ЕК / JRC) controls card (shown ONLY when platform == eu_tourism_dashboard)
        self.lbl_eutd_title = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.eutd_frame = ctk.CTkFrame(self)

        eutd_p1 = ctk.CTkFrame(self.eutd_frame, fg_color="transparent")
        eutd_p1.pack(fill="x", padx=12, pady=(10, 4))
        self.btn_eutd_top4 = ctk.CTkButton(
            eutd_p1, width=490, fg_color="#0F766E", hover_color="#115E59", command=self._load_eutd_top4
        )
        self.btn_eutd_top4.pack(side="left", padx=(0, 8))

        eutd_p2 = ctk.CTkFrame(self.eutd_frame, fg_color="transparent")
        eutd_p2.pack(fill="x", padx=12, pady=(2, 6))
        self.btn_eutd_bg_all = ctk.CTkButton(eutd_p2, width=360, command=self._load_eutd_bg_all)
        self.btn_eutd_bg_all.pack(side="left", padx=(0, 8))
        self.btn_eutd_eu_all = ctk.CTkButton(
            eutd_p2, width=340, fg_color="#555555", hover_color="#444444", command=self._load_eutd_eu_all
        )
        self.btn_eutd_eu_all.pack(side="left")

        eutd_years = ctk.CTkFrame(self.eutd_frame, fg_color="transparent")
        eutd_years.pack(fill="x", padx=12, pady=6)
        self.lbl_eutd_start = ctk.CTkLabel(eutd_years, width=120, anchor="w")
        self.lbl_eutd_start.pack(side="left")
        self.ent_eutd_start = ctk.CTkEntry(eutd_years, width=90)
        self.ent_eutd_start.insert(0, "2019")
        self.ent_eutd_start.pack(side="left", padx=(0, 18))

        self.lbl_eutd_end = ctk.CTkLabel(eutd_years, width=120, anchor="w")
        self.lbl_eutd_end.pack(side="left")
        self.ent_eutd_end = ctk.CTkEntry(eutd_years, width=90)
        self.ent_eutd_end.insert(0, "2026")
        self.ent_eutd_end.pack(side="left")

        self.var_eutd_green = ctk.BooleanVar(value=True)
        self.chk_eutd_green = ctk.CTkCheckBox(self.eutd_frame, variable=self.var_eutd_green)
        self.chk_eutd_green.pack(anchor="w", padx=12, pady=(6, 3))

        self.var_eutd_digital = ctk.BooleanVar(value=True)
        self.chk_eutd_digital = ctk.CTkCheckBox(self.eutd_frame, variable=self.var_eutd_digital)
        self.chk_eutd_digital.pack(anchor="w", padx=12, pady=(2, 3))

        self.var_eutd_soe = ctk.BooleanVar(value=True)
        self.chk_eutd_soe = ctk.CTkCheckBox(self.eutd_frame, variable=self.var_eutd_soe)
        self.chk_eutd_soe.pack(anchor="w", padx=12, pady=(2, 3))

        self.var_eutd_desc = ctk.BooleanVar(value=True)
        self.chk_eutd_desc = ctk.CTkCheckBox(self.eutd_frame, variable=self.var_eutd_desc)
        self.chk_eutd_desc.pack(anchor="w", padx=12, pady=(2, 6))

        self.lbl_eutd_note = ctk.CTkLabel(
            self.eutd_frame, text_color="gray", wraplength=760, justify="left", font=ctk.CTkFont(size=12)
        )
        self.lbl_eutd_note.pack(anchor="w", padx=12, pady=(2, 10))

        # Dedicated NACID RAS (НАЦИД РАС — Ползвани списания) controls card (Platform #10)
        self.lbl_ras_title = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.ras_frame = ctk.CTkFrame(self)

        ras_p1 = ctk.CTkFrame(self.ras_frame, fg_color="transparent")
        ras_p1.pack(fill="x", padx=12, pady=(10, 4))
        self.btn_ras_default6 = ctk.CTkButton(
            ras_p1, width=450, fg_color="#0F766E", hover_color="#115E59", command=self._load_ras_default6
        )
        self.btn_ras_default6.pack(side="left", padx=(0, 8))

        ras_p2 = ctk.CTkFrame(self.ras_frame, fg_color="transparent")
        ras_p2.pack(fill="x", padx=12, pady=(2, 6))
        self.btn_ras_core2 = ctk.CTkButton(ras_p2, width=290, command=self._load_ras_core2)
        self.btn_ras_core2.pack(side="left", padx=(0, 8))
        self.btn_ras_all = ctk.CTkButton(
            ras_p2, width=250, fg_color="#555555", hover_color="#444444", command=self._load_ras_all
        )
        self.btn_ras_all.pack(side="left")

        self.var_ras_habilitated = ctk.BooleanVar(value=True)
        self.chk_ras_habilitated = ctk.CTkCheckBox(self.ras_frame, variable=self.var_ras_habilitated)
        self.chk_ras_habilitated.pack(anchor="w", padx=12, pady=(6, 3))

        self.var_ras_reprocess = ctk.BooleanVar(value=False)
        self.chk_ras_reprocess = ctk.CTkCheckBox(self.ras_frame, variable=self.var_ras_reprocess)
        self.chk_ras_reprocess.pack(anchor="w", padx=12, pady=(2, 3))

        self.var_ras_include_raw = ctk.BooleanVar(value=True)
        self.chk_ras_include_raw = ctk.CTkCheckBox(self.ras_frame, variable=self.var_ras_include_raw)
        self.chk_ras_include_raw.pack(anchor="w", padx=12, pady=(2, 6))

        ras_cap_row = ctk.CTkFrame(self.ras_frame, fg_color="transparent")
        ras_cap_row.pack(fill="x", padx=12, pady=4)
        self.lbl_ras_max_profiles = ctk.CTkLabel(ras_cap_row, width=240, anchor="w")
        self.lbl_ras_max_profiles.pack(side="left")
        self.ent_ras_max_profiles = ctk.CTkEntry(ras_cap_row, width=90)
        self.ent_ras_max_profiles.insert(0, "0")
        self.ent_ras_max_profiles.pack(side="left", padx=(6, 0))

        ras_nrs_row = ctk.CTkFrame(self.ras_frame, fg_color="transparent")
        ras_nrs_row.pack(fill="x", padx=12, pady=(2, 6))
        self.lbl_ras_nrs_cache = ctk.CTkLabel(ras_nrs_row, width=240, anchor="w")
        self.lbl_ras_nrs_cache.pack(side="left")
        self.ent_ras_nrs_cache = ctk.CTkEntry(ras_nrs_row, placeholder_text="nrs_cache.json")
        self.ent_ras_nrs_cache.pack(side="left", fill="x", expand=True, padx=(6, 8))
        self.btn_ras_browse_nrs = ctk.CTkButton(ras_nrs_row, width=92, command=self._browse_ras_nrs_cache)
        self.btn_ras_browse_nrs.pack(side="left")

        self.lbl_ras_note = ctk.CTkLabel(
            self.ras_frame, text_color="gray", wraplength=760, justify="left", font=ctk.CTkFont(size=12)
        )
        self.lbl_ras_note.pack(anchor="w", padx=12, pady=(2, 10))

        # Dedicated NACID NRS (НАЦИД НРС — Национален референтен списък) controls card (Platform #11)
        self.lbl_nrs_title = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.nrs_frame = ctk.CTkFrame(self)

        nrs_p1 = ctk.CTkFrame(self.nrs_frame, fg_color="transparent")
        nrs_p1.pack(fill="x", padx=12, pady=(10, 4))
        self.btn_nrs_all = ctk.CTkButton(
            nrs_p1, width=230, fg_color="#0F766E", hover_color="#115E59", command=self._load_nrs_all
        )
        self.btn_nrs_all.pack(side="left", padx=(0, 8))
        self.btn_nrs_areas = ctk.CTkButton(nrs_p1, width=320, command=self._load_nrs_areas)
        self.btn_nrs_areas.pack(side="left", padx=(0, 8))
        self.btn_nrs_probe = ctk.CTkButton(
            nrs_p1, width=185, fg_color="#1D4ED8", hover_color="#1E40AF", command=self._probe_nrs_availability
        )
        self.btn_nrs_probe.pack(side="left")

        self.lbl_nrs_probe_status = ctk.CTkLabel(
            self.nrs_frame, text="", text_color="#38BDF8", wraplength=760, justify="left", font=ctk.CTkFont(size=12, weight="bold")
        )
        self.lbl_nrs_probe_status.pack(anchor="w", padx=12, pady=(2, 4))

        self.var_nrs_active_only = ctk.BooleanVar(value=False)
        self.chk_nrs_active_only = ctk.CTkCheckBox(self.nrs_frame, variable=self.var_nrs_active_only)
        self.chk_nrs_active_only.pack(anchor="w", padx=12, pady=(4, 3))

        self.var_nrs_probe = ctk.BooleanVar(value=True)
        self.chk_nrs_probe = ctk.CTkCheckBox(self.nrs_frame, variable=self.var_nrs_probe)
        self.chk_nrs_probe.pack(anchor="w", padx=12, pady=(2, 3))

        self.var_nrs_fallback = ctk.BooleanVar(value=True)
        self.chk_nrs_fallback = ctk.CTkCheckBox(self.nrs_frame, variable=self.var_nrs_fallback)
        self.chk_nrs_fallback.pack(anchor="w", padx=12, pady=(2, 3))

        self.var_nrs_cache_only = ctk.BooleanVar(value=False)
        self.chk_nrs_cache_only = ctk.CTkCheckBox(self.nrs_frame, variable=self.var_nrs_cache_only)
        self.chk_nrs_cache_only.pack(anchor="w", padx=12, pady=(2, 6))

        nrs_cache_row = ctk.CTkFrame(self.nrs_frame, fg_color="transparent")
        nrs_cache_row.pack(fill="x", padx=12, pady=(2, 6))
        self.lbl_nrs_cache_path = ctk.CTkLabel(nrs_cache_row, width=240, anchor="w")
        self.lbl_nrs_cache_path.pack(side="left")
        self.ent_nrs_cache_path = ctk.CTkEntry(nrs_cache_row, placeholder_text="nrs_cache.json")
        self.ent_nrs_cache_path.pack(side="left", fill="x", expand=True, padx=(6, 8))
        self.btn_nrs_browse_cache = ctk.CTkButton(nrs_cache_row, width=92, command=self._browse_nrs_cache_path)
        self.btn_nrs_browse_cache.pack(side="left")

        self.lbl_nrs_note = ctk.CTkLabel(
            self.nrs_frame, text_color="gray", wraplength=760, justify="left", font=ctk.CTkFont(size=12)
        )
        self.lbl_nrs_note.pack(anchor="w", padx=12, pady=(2, 10))

        self.refresh_texts()


    def _load_eu_boj_var(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert(
            "1.0",
            "BG_LBBG;Летище Бургас (BOJ);bg\nBG_LBWN;Летище Варна (VAR);bg",
        )

    def _load_eu_all_bg(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert(
            "1.0",
            "BG_LBBG;Летище Бургас (BOJ);bg\n"
            "BG_LBWN;Летище Варна (VAR);bg\n"
            "BG_LBSF;Летище София (SOF);bg\n"
            "BG_LBPD;Летище Пловдив (PDV);bg",
        )

    def _load_ntr_burgas_mun(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert("1.0", "Бургас;Община Бургас;bg")

    def _load_ntr_burgas_prov(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert("1.0", "Област Бургас;Област Бургас;bg")

    def _load_ntr_all_bg(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert("1.0", "ALL;Цяла България;bg")

    def _on_ntr_mun_filter(self, _event=None):
        typed = (self.cmb_ntr_mun.get() or "").strip().lower()
        all_m = self._ntr_conn.municipalities
        if not typed:
            self.cmb_ntr_mun.configure(values=all_m)
            return
        matches = [m for m in all_m if typed in m.lower()]
        self.cmb_ntr_mun.configure(values=matches if matches else all_m)

    def _append_destination_line(self, line: str) -> None:
        clean = (line or "").strip()
        if not clean:
            return
        existing = [ln.strip() for ln in self.dest_text.get("1.0", "end").splitlines() if ln.strip()]
        if any(ln.lower() == clean.lower() for ln in existing):
            return
        existing.append(clean)
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert("1.0", "\n".join(existing))

    def _merge_allowlist_items(self, items: List[str]) -> None:
        current_raw = self.ent_geo_allowlist.get().strip()
        merged: List[str] = [x.strip() for x in current_raw.split(",") if x.strip()] if current_raw else []
        seen = {x.lower() for x in merged}
        for item in items:
            s = (item or "").strip()
            if s and s.lower() not in seen:
                merged.append(s)
                seen.add(s.lower())
        self.ent_geo_allowlist.delete(0, "end")
        if merged:
            self.ent_geo_allowlist.insert(0, ", ".join(merged))

    def _apply_ntr_mun(self, append: bool = False):
        sel = (self.cmb_ntr_mun.get() or "").strip()
        if not sel:
            return
        line = f"{sel};Община {sel};bg"
        if append:
            self._append_destination_line(line)
        else:
            self.dest_text.delete("1.0", "end")
            self.dest_text.insert("1.0", line)

    def get_ntr_config(self) -> Dict[str, Any]:
        sel_type_lbl = (self.cmb_ntr_type.get() or "").strip()
        type_val = self._ntr_type_label_to_val.get(sel_type_lbl, "")
        sel_star = (self.cmb_ntr_star.get() or "").strip()
        star_val = sel_star if sel_star in ("1", "2", "3", "4", "5") else ""
        try:
            bf = int(self.ent_ntr_beds_from.get().strip())
        except ValueError:
            bf = None
        try:
            bt = int(self.ent_ntr_beds_to.get().strip())
        except ValueError:
            bt = None
        sel_kw_mode_lbl = (self.cmb_ntr_kw_mode.get() or "").strip()
        kw_mode_val = self._ntr_kw_mode_label_to_val.get(sel_kw_mode_lbl, "name_word")
        return {
            "property_type_val": type_val,
            "property_type_label": sel_type_lbl,
            "star_category": star_val,
            "settlement": self.ent_ntr_city.get().strip(),
            "keyword": self.ent_ntr_kw.get().strip(),
            "keyword_match_mode": kw_mode_val,
            "beds_from": bf,
            "beds_to": bt,
            "fetch_details": bool(self.var_ntr_details.get()),
            "anonymize_persons": bool(self.var_ntr_anon_persons.get()),
            "include_contacts": bool(self.var_ntr_contacts.get()),
        }

    def _load_et_bg_top4(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert(
            "1.0",
            "BG;България;bg\n"
            "BG341;Област Бургас (NUTS 3);bg\n"
            "BG331;Област Варна (NUTS 3);bg\n"
            "BG411;Област София-град (NUTS 3);bg\n"
            "BG421;Област Пловдив (NUTS 3);bg",
        )

    def _load_et_bg_28(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert(
            "1.0",
            "BG;България;bg\nALL_BG_NUTS3;Всички 28 области (NUTS 3);bg",
        )

    def _load_et_bg_eu(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert(
            "1.0",
            "BG;България;bg\n"
            "EU27_2020;ЕС-27;eu\n"
            "EL;Гърция;el\n"
            "HR;Хърватия;hr\n"
            "RO;Румъния;ro",
        )

    def get_eurostat_tourism_config(self) -> Dict[str, Any]:
        try:
            sy = max(2000, min(2035, int(self.ent_et_start.get().strip())))
        except ValueError:
            sy = 2018
        try:
            ey = max(2000, min(2035, int(self.ent_et_end.get().strip())))
        except ValueError:
            ey = 2026
        return {
            "start_year": min(sy, ey),
            "end_year": max(sy, ey),
            "include_monthly": bool(self.var_et_monthly.get()),
            "include_regional": bool(self.var_et_regional.get()),
            "include_platforms": bool(self.var_et_platforms.get()),
        }

    def _load_eb_top4(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert(
            "1.0",
            "BG;България;bg\n"
            "BG341;Област Бургас (NUTS 3);bg\n"
            "BG331;Област Варна (NUTS 3);bg\n"
            "BG411;Област София-град (NUTS 3);bg\n"
            "BG421;Област Пловдив (NUTS 3);bg",
        )

    def _load_eb_all28(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert(
            "1.0",
            "BG;България;bg\n"
            "ALL_BG_NUTS3;Всички 28 области (NUTS 3);bg\n"
            "ALL_BG_CITIES;Всички 18 български града;bg",
        )

    def _load_eb_cities18(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert("1.0", "ALL_BG_CITIES;Всички 18 български града (BG001C-BG018C);bg")

    def get_eurostat_business_config(self) -> Dict[str, Any]:
        try:
            sy = max(2000, min(2035, int(self.ent_eb_start.get().strip())))
        except ValueError:
            sy = 2018
        try:
            ey = max(2000, min(2035, int(self.ent_eb_end.get().strip())))
        except ValueError:
            ey = 2026
        return {
            "start_year": min(sy, ey),
            "end_year": max(sy, ey),
            "include_bd": bool(self.var_eb_bd.get()),
            "include_macro": bool(self.var_eb_macro.get()),
            "include_cities": bool(self.var_eb_cities.get()),
        }

    def _load_nsi_top4(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert(
            "1.0",
            "BG;България;bg\n"
            "BG341;Област Бургас (NUTS 3);bg\n"
            "BG331;Област Варна (NUTS 3);bg\n"
            "BG411;Област София-град (NUTS 3);bg\n"
            "BG421;Област Пловдив (NUTS 3);bg",
        )

    def _load_nsi_all28(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert("1.0", "BG;България;bg\nALL_BG_NUTS3;Всички 28 области (NUTS 3);bg")

    def _load_nsi_burgas(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert(
            "1.0",
            "BG;България;bg\n"
            "BG34;Югоизточен район (NUTS 2);bg\n"
            "BG341;Област Бургас (NUTS 3);bg",
        )

    def get_nsi_config(self) -> Dict[str, Any]:
        try:
            sy = max(2000, min(2035, int(self.ent_nsi_start.get().strip())))
        except ValueError:
            sy = 2018
        try:
            ey = max(2000, min(2035, int(self.ent_nsi_end.get().strip())))
        except ValueError:
            ey = 2026
        return {
            "start_year": min(sy, ey),
            "end_year": max(sy, ey),
            "include_tourism": bool(self.var_nsi_tourism.get()),
            "include_business": bool(self.var_nsi_business.get()),
            "include_regional": bool(self.var_nsi_regional.get()),
            "custom_ids": self.ent_nsi_custom.get().strip(),
        }

    def _load_oecd_comp(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert(
            "1.0",
            "BGR;България;bg\n"
            "GRC;Гърция;gr\n"
            "HRV;Хърватия;hr\n"
            "ROU;Румъния;ro\n"
            "ITA;Италия;it\n"
            "ESP;Испания;es\n"
            "TUR;Турция;tr",
        )

    def _load_oecd_all(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert("1.0", "ALL;Всички ОИСР и партньорски държави;all")

    def _load_oecd_bgr(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert("1.0", "BGR;България;bg")

    def get_oecd_tourism_config(self) -> Dict[str, Any]:
        try:
            sy = max(1995, min(2035, int(self.ent_oecd_start.get().strip())))
        except ValueError:
            sy = 2018
        try:
            ey = max(1995, min(2035, int(self.ent_oecd_end.get().strip())))
        except ValueError:
            ey = 2026
        return {
            "start_year": min(sy, ey),
            "end_year": max(sy, ey),
            "include_flows": bool(self.var_oecd_flows.get()),
            "include_economy": bool(self.var_oecd_econ.get()),
            "include_enterprises": bool(self.var_oecd_ent.get()),
        }

    def _load_eutd_top4(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert(
            "1.0",
            "BG;България;bg\n"
            "BG341;Област Бургас (NUTS 3);bg\n"
            "BG331;Област Варна (NUTS 3);bg\n"
            "BG411;Област София-град (NUTS 3);bg\n"
            "BG421;Област Пловдив (NUTS 3);bg",
        )

    def _load_eutd_bg_all(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert("1.0", "ALL_BG_NUTS3;Цяла България (Страна + 6 NUTS 2 + 28 NUTS 3);bg")

    def _load_eutd_eu_all(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert("1.0", "ALL_EU;Всички държави ЕС-27 + EFTA;eu")

    def get_eu_tourism_dashboard_config(self) -> Dict[str, Any]:
        try:
            sy = max(2015, min(2035, int(self.ent_eutd_start.get().strip())))
        except ValueError:
            sy = 2019
        try:
            ey = max(2015, min(2035, int(self.ent_eutd_end.get().strip())))
        except ValueError:
            ey = 2026
        return {
            "start_year": min(sy, ey),
            "end_year": max(sy, ey),
            "include_green": bool(self.var_eutd_green.get()),
            "include_digital": bool(self.var_eutd_digital.get()),
            "include_socio_economic": bool(self.var_eutd_soe.get()),
            "include_descriptors": bool(self.var_eutd_desc.get()),
        }

    def _load_ras_default6(self):
        lines = []
        for item in self._ras_conn.default_areas:
            code = item.get("code", "")
            lbl = item.get("name_bg") if self.tr.lang == "bg" else item.get("name_en", "")
            if code:
                lines.append(f"{code};{lbl};bg")
        if not lines:
            lines = [
                "3.9.;Туризъм;bg",
                "4.4.;Науки за земята;bg",
                "3.8.;Икономика;bg",
                "3.7.;Администрация и управление;bg",
                "5.5.;Транспорт, корабоплаване и авиация;bg",
                "5.1.;Машинно инженерство;bg",
            ]
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert("1.0", "\n".join(lines))

    def _load_ras_core2(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert(
            "1.0",
            "3.9.;Туризъм;bg\n4.4.;Науки за земята;bg",
        )

    def _load_ras_all(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert("1.0", "ALL;Всички професионални направления (РАС);bg")

    def _browse_ras_nrs_cache(self):
        path = filedialog.askopenfilename(filetypes=[("JSON cache", "*.json"), ("All files", "*.*")])
        if path:
            self.ent_ras_nrs_cache.delete(0, "end")
            self.ent_ras_nrs_cache.insert(0, path)

    def get_nacid_ras_config(self) -> Dict[str, Any]:
        try:
            max_p = max(0, int(self.ent_ras_max_profiles.get().strip()))
        except ValueError:
            max_p = 0
        return {
            "habilitated_only": bool(self.var_ras_habilitated.get()),
            "reprocess_only": bool(self.var_ras_reprocess.get()),
            "include_raw": bool(self.var_ras_include_raw.get()),
            "max_profiles": max_p,
            "nrs_cache_path": self.ent_ras_nrs_cache.get().strip(),
        }

    def _load_nrs_all(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert("1.0", "ALL;Всички издания в НРС;bg")

    def _load_nrs_areas(self):
        self.dest_text.delete("1.0", "end")
        self.dest_text.insert(
            "1.0",
            "туриз;Туризъм (по заглавие);bg\n"
            "икономик;Икономика (по заглавие);bg\n"
            "географ;География (по заглавие);bg",
        )

    def _browse_nrs_cache_path(self):
        path = filedialog.askopenfilename(filetypes=[("JSON cache", "*.json"), ("All files", "*.*")])
        if path:
            self.ent_nrs_cache_path.delete(0, "end")
            self.ent_nrs_cache_path.insert(0, path)

    def _probe_nrs_availability(self):
        self.btn_nrs_probe.configure(state="disabled")
        self.lbl_nrs_probe_status.configure(text=self.tr.t("nrs_probe_checking"), text_color="#38BDF8")

        def _worker():
            try:
                res = asyncio.run(self._nrs_conn.probe_availability(timeout=15))
            except Exception as exc:
                res = {"available": False, "message": str(exc)}

            def _apply():
                self.btn_nrs_probe.configure(state="normal")
                msg = res.get("message") or ""
                if res.get("available"):
                    self.lbl_nrs_probe_status.configure(
                        text=self.tr.t("nrs_probe_ok").format(msg=msg),
                        text_color="#2E7D32",
                    )
                else:
                    self.lbl_nrs_probe_status.configure(
                        text=self.tr.t("nrs_probe_err").format(msg=msg),
                        text_color="#F87171",
                    )

            try:
                self.after(0, _apply)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def get_nacid_nrs_config(self) -> Dict[str, Any]:
        return {
            "active_only": bool(self.var_nrs_active_only.get()),
            "probe_before_fetch": bool(self.var_nrs_probe.get()),
            "fallback_to_cache_on_unavailable": bool(self.var_nrs_fallback.get()),
            "use_cache_only": bool(self.var_nrs_cache_only.get()),
            "cache_path": self.ent_nrs_cache_path.get().strip(),
        }

    def set_platform(self, platform_id: str):
        prev = self._platform_id
        self._platform_id = platform_id

        # Hide all platform-specific panels cleanly first
        for w in (
            self.lbl_prop_search, self.prop_search_frame,
            self.lbl_geo_title, self.geo_frame,
            self.lbl_types_title, self.types_frame,
            self.lbl_stars_title, self.stars_frame,
            self.lbl_params_title, self.grid_frame,
            self.lbl_eu_title, self.eu_frame,
            self.lbl_ntr_title, self.ntr_frame,
            self.lbl_et_title, self.et_frame,
            self.lbl_eb_title, self.eb_frame,
            self.lbl_nsi_title, self.nsi_frame,
            self.lbl_oecd_title, self.oecd_frame,
            self.lbl_eutd_title, self.eutd_frame,
            self.lbl_ras_title, self.ras_frame,
            self.lbl_nrs_title, self.nrs_frame,
        ):
            w.pack_forget()

        cur_txt = self.dest_text.get("1.0", "end").strip()
        is_default_text = (
            (not cur_txt)
            or ("Stara Zagora" in cur_txt and "Burgas" in cur_txt)
            or ("BG_LBBG" in cur_txt and "BG_LBWN" in cur_txt)
            or ("BG341;" in cur_txt and "BG331;" in cur_txt)
            or ("ALL_BG_NUTS3;" in cur_txt)
            or ("ALL_BG_CITIES;" in cur_txt)
            or ("BG34;" in cur_txt and "BG341;" in cur_txt)
            or ("BGR;" in cur_txt)
            or ("ALL_EU;" in cur_txt)
            or ("ALL;Всички ОИСР" in cur_txt)
            or ("EU27_2020;" in cur_txt and "BG;" in cur_txt)
            or ("3.9.;" in cur_txt and "4.4.;" in cur_txt)
            or ("ALL;Всички професионални направления (РАС)" in cur_txt)
            or ("ALL;Всички издания в НРС" in cur_txt)
            or ("туриз;Туризъм (по заглавие);bg" in cur_txt)
            or cur_txt in ("Бургас;Община Бургас;bg", "Област Бургас;Област Бургас;bg", "ALL;Цяла България;bg")
        )

        if platform_id == "eurostat_aviation":
            self.lbl_eu_title.pack(anchor="w", padx=12, pady=(4, 4))
            self.eu_frame.pack(fill="x", padx=12, pady=(0, 12))
            if is_default_text:
                self._load_eu_boj_var()
        elif platform_id == "eurostat_tourism":
            self.lbl_et_title.pack(anchor="w", padx=12, pady=(4, 4))
            self.et_frame.pack(fill="x", padx=12, pady=(0, 12))
            if is_default_text:
                self._load_et_bg_top4()
        elif platform_id == "eurostat_business":
            self.lbl_eb_title.pack(anchor="w", padx=12, pady=(4, 4))
            self.eb_frame.pack(fill="x", padx=12, pady=(0, 12))
            if is_default_text:
                self._load_eb_top4()
        elif platform_id == "nsi_bulgaria":
            self.lbl_nsi_title.pack(anchor="w", padx=12, pady=(4, 4))
            self.nsi_frame.pack(fill="x", padx=12, pady=(0, 12))
            if is_default_text:
                self._load_nsi_top4()
        elif platform_id == "oecd_tourism":
            self.lbl_oecd_title.pack(anchor="w", padx=12, pady=(4, 4))
            self.oecd_frame.pack(fill="x", padx=12, pady=(0, 12))
            if is_default_text:
                self._load_oecd_comp()
        elif platform_id == "eu_tourism_dashboard":
            self.lbl_eutd_title.pack(anchor="w", padx=12, pady=(4, 4))
            self.eutd_frame.pack(fill="x", padx=12, pady=(0, 12))
            if is_default_text:
                self._load_eutd_top4()
        elif platform_id == "ntr_bulgaria":
            self.lbl_ntr_title.pack(anchor="w", padx=12, pady=(4, 4))
            self.ntr_frame.pack(fill="x", padx=12, pady=(0, 12))
            if is_default_text:
                self._load_ntr_burgas_mun()
        elif platform_id == "nacid_ras":
            self.lbl_ras_title.pack(anchor="w", padx=12, pady=(4, 4))
            self.ras_frame.pack(fill="x", padx=12, pady=(0, 12))
            if is_default_text:
                self._load_ras_default6()
        elif platform_id == "nacid_nrs":
            self.lbl_nrs_title.pack(anchor="w", padx=12, pady=(4, 4))
            self.nrs_frame.pack(fill="x", padx=12, pady=(0, 12))
            # Live nrs.nacid.bg has no professional-field (PN) column: never carry over PN codes like "3.9." from RAS
            cur_lines = [ln.strip() for ln in cur_txt.splitlines() if ln.strip()]
            only_pn_codes = bool(cur_lines) and all(
                re.match(r"^\d+\.\d+\.?(?:;|$)", ln) for ln in cur_lines
            )
            if is_default_text or prev == "nacid_ras" or only_pn_codes:
                self._load_nrs_all()
        else:
            self.lbl_prop_search.pack(anchor="w", padx=12, pady=(4, 4))
            self.prop_search_frame.pack(fill="x", padx=12, pady=(0, 10))
            self.lbl_geo_title.pack(anchor="w", padx=12, pady=(4, 4))
            self.geo_frame.pack(fill="x", padx=12, pady=(0, 10))
            self.lbl_types_title.pack(anchor="w", padx=12, pady=(4, 4))
            self.types_frame.pack(fill="x", padx=12, pady=(0, 10))
            if platform_id == "booking":
                self.lbl_stars_title.pack(anchor="w", padx=12, pady=(4, 4))
                self.stars_frame.pack(fill="x", padx=12, pady=(0, 10))
            self.lbl_params_title.pack(anchor="w", padx=12, pady=(4, 4))
            self.grid_frame.pack(fill="x", padx=12, pady=(0, 12))
            if prev in API_ONLY_PLATFORMS and is_default_text:
                self.dest_text.delete("1.0", "end")
                self.dest_text.insert("1.0", "Burgas;Големи градски центрове;bg\nStara Zagora;Големи градски центрове;bg")
        self.cmb_bg_preset.close_dropdown()
        self.cmb_ntr_mun.close_dropdown()
        self.platform_badge.update_badge(self._platform_id, self._theme_name)
        self.refresh_texts()
        reset_scroll_position(self)

    def set_theme(self, theme_name: str):
        self._theme_name = theme_name
        self.platform_badge.update_badge(self._platform_id, theme_name)
        self.cmb_bg_preset.apply_theme(theme_name)
        self.cmb_ntr_mun.apply_theme(theme_name)

    def get_eurostat_config(self) -> Dict[str, Any]:
        try:
            sy = max(1993, min(2035, int(self.ent_eu_start.get().strip())))
        except ValueError:
            sy = 2015
        try:
            ey = max(1993, min(2035, int(self.ent_eu_end.get().strip())))
        except ValueError:
            ey = 2026
        return {
            "start_year": min(sy, ey),
            "end_year": max(sy, ey),
            "include_avia_tf_apal": bool(self.var_eu_apal.get()),
            "include_avia_paoa": bool(self.var_eu_paoa.get()),
        }

    def _on_no_dates_toggle(self):
        state = "disabled" if self.var_no_dates.get() else "normal"
        self.ent_checkin.configure(state=state)
        self.ent_checkout.configure(state=state)

    def _current_preset_id(self):
        sel = (self.cmb_bg_preset.get() or "").strip()
        entry = self._preset_map.get(sel)
        if entry and isinstance(entry.get("data"), dict):
            return entry["data"].get("id")
        return None

    def _on_city_only_toggle(self):
        cur_id = self._current_preset_id()
        target_mode = "strict" if self.var_city_only.get() else "municipality"
        self.geo_mode_var = target_mode
        self.cmb_geo_mode.set(self.tr.t(f"geo_mode_{target_mode}"))
        if target_mode == "strict":
            self.ent_geo_allowlist.delete(0, "end")
        self._refresh_bg_presets(preferred_id=cur_id)

    def _on_geo_mode_selected(self, label: str):
        cur_id = self._current_preset_id()
        for mode in GEO_SCOPE_MODES:
            if self.tr.t(f"geo_mode_{mode}") == label:
                self.geo_mode_var = mode
                break
        if self.geo_mode_var in ("strict", "country"):
            self.ent_geo_allowlist.delete(0, "end")
        self._refresh_bg_presets(preferred_id=cur_id)

    def _refresh_bg_presets(self, preferred_id=None):
        self._preset_map.clear()
        self._all_preset_labels = []
        is_bg = self.tr.lang == "bg"
        mode = self.geo_mode_var

        if mode == "strict":
            self.var_city_only.set(True)
            self.chk_city_only.configure(state="normal")
            labels = []
            for c in list_bg_city_presets(self.bg_dir):
                lbl = f"{c['bg']} ({c['en']})" if is_bg else f"{c['en']} ({c['bg']})"
                labels.append(lbl)
                self._preset_map[lbl] = {"type": "city", "data": c}
            self._all_preset_labels = list(labels)
            self.cmb_bg_preset.configure(values=labels or ["—"], state="normal")
            if labels:
                picked = None
                if preferred_id:
                    picked = next(
                        (lbl for lbl, meta in self._preset_map.items() if meta["data"].get("id") == preferred_id),
                        None,
                    )
                if not picked:
                    picked = next((x for x in labels if "Бургас" in x or "Burgas" in x), labels[0])
                self.cmb_bg_preset.set(picked)
            self.btn_apply_preset.configure(state="normal")
            self.btn_append_preset.configure(state="normal")
        elif mode == "municipality":
            self.var_city_only.set(False)
            self.chk_city_only.configure(state="normal")
            labels = []
            for m in self.bg_dir.get("municipalities", []):
                lbl = f"{m['bg']} ({m['en']})" if is_bg else f"{m['en']} ({m['bg']})"
                labels.append(lbl)
                self._preset_map[lbl] = {"type": "municipality", "data": m}
            self._all_preset_labels = list(labels)
            self.cmb_bg_preset.configure(values=labels or ["—"], state="normal")
            if labels:
                picked = None
                if preferred_id:
                    picked = next(
                        (lbl for lbl, meta in self._preset_map.items() if meta["data"].get("id") == preferred_id),
                        None,
                    )
                if not picked:
                    picked = next((x for x in labels if "Бургас" in x or "Burgas" in x), labels[0])
                self.cmb_bg_preset.set(picked)
            self.btn_apply_preset.configure(state="normal")
            self.btn_append_preset.configure(state="normal")
        elif mode == "province":
            self.var_city_only.set(False)
            self.chk_city_only.configure(state="disabled")
            labels = []
            for p in self.bg_dir.get("provinces", []):
                lbl = f"{p['bg']} ({p['en']})" if is_bg else f"{p['en']} ({p['bg']})"
                labels.append(lbl)
                self._preset_map[lbl] = {"type": "province", "data": p}
            self._all_preset_labels = list(labels)
            self.cmb_bg_preset.configure(values=labels or ["—"], state="normal")
            if labels:
                picked = None
                if preferred_id:
                    picked = next(
                        (lbl for lbl, meta in self._preset_map.items() if meta["data"].get("id") == preferred_id),
                        None,
                    )
                self.cmb_bg_preset.set(picked or labels[0])
            self.btn_apply_preset.configure(state="normal")
            self.btn_append_preset.configure(state="normal")
        elif mode == "country":
            self.var_city_only.set(False)
            self.chk_city_only.configure(state="disabled")
            lbl = "България — 28 области (Extreme Mode)" if is_bg else "Bulgaria — 28 provinces (Extreme Mode)"
            self._preset_map[lbl] = {"type": "country", "data": self.bg_dir.get("country", {})}
            self._all_preset_labels = [lbl]
            self.cmb_bg_preset.configure(values=[lbl], state="normal")
            self.cmb_bg_preset.set(lbl)
            self.btn_apply_preset.configure(state="normal")
            self.btn_append_preset.configure(state="normal")
        else:
            self.var_city_only.set(False)
            self.chk_city_only.configure(state="disabled")
            none_lbl = self.tr.t("geo_preset_none")
            self._all_preset_labels = []
            self.cmb_bg_preset.configure(values=[none_lbl], state="disabled")
            self.cmb_bg_preset.set(none_lbl)
            self.btn_apply_preset.configure(state="disabled")
            self.btn_append_preset.configure(state="disabled")

    def _on_preset_filter(self, _event=None):
        """Live-filter the BG Quick Select dropdown as the user types BG or EN text."""
        if not self._all_preset_labels:
            return
        typed = (self.cmb_bg_preset.get() or "").strip().lower()
        if not typed:
            self.cmb_bg_preset.configure(values=self._all_preset_labels)
            return
        matches = [lbl for lbl in self._all_preset_labels if typed in lbl.lower()]
        self.cmb_bg_preset.configure(values=matches if matches else self._all_preset_labels)

    def _apply_bg_preset(self, append: bool = False):
        sel = (self.cmb_bg_preset.get() or "").strip()
        entry = self._preset_map.get(sel)
        if not entry and sel:
            low = sel.lower()
            best = next((lbl for lbl in self._all_preset_labels if low in lbl.lower()), None)
            if best:
                self.cmb_bg_preset.set(best)
                entry = self._preset_map.get(best)
        if not entry:
            return
        etype = entry["type"]
        data = entry["data"]
        if etype == "city":
            line = data["destination_line"]
            if append:
                self._append_destination_line(line)
            else:
                self.dest_text.delete("1.0", "end")
                self.dest_text.insert("1.0", line)
                self.ent_geo_allowlist.delete(0, "end")
        elif etype == "municipality":
            line = f"{data['en']};{data['bg']};bg"
            if append:
                self._append_destination_line(line)
                self._merge_allowlist_items(data.get("query_targets", []))
            else:
                self.dest_text.delete("1.0", "end")
                self.dest_text.insert("1.0", line)
                self.ent_geo_allowlist.delete(0, "end")
                self.ent_geo_allowlist.insert(0, ", ".join(data.get("query_targets", [])))
        elif etype == "province":
            line = f"{data['en']};{data['bg']};bg"
            if append:
                self._append_destination_line(line)
            else:
                self.dest_text.delete("1.0", "end")
                self.dest_text.insert("1.0", line)
                self.ent_geo_allowlist.delete(0, "end")
        elif etype == "country":
            line = "Bulgaria;България;bg"
            if append:
                self._append_destination_line(line)
            else:
                self.dest_text.delete("1.0", "end")
                self.dest_text.insert("1.0", line)
                self.ent_geo_allowlist.delete(0, "end")

    def _on_all_types(self):
        if self.var_all.get():
            self.var_hotels.set(False)
            self.var_apartments.set(False)
            self.var_guesthouses.set(False)

    def _on_specific_type(self):
        if self.var_hotels.get() or self.var_apartments.get() or self.var_guesthouses.get():
            self.var_all.set(False)

    def _on_all_stars(self):
        if self.var_stars_all.get():
            for var in self._star_vars.values():
                var.set(False)
        elif not any(var.get() for var in self._star_vars.values()):
            self.var_stars_all.set(True)

    def _on_specific_star(self):
        if any(var.get() for var in self._star_vars.values()):
            self.var_stars_all.set(False)
        else:
            self.var_stars_all.set(True)

    def _on_sort_selected(self, label: str):
        for k in SORT_KEYS:
            if self.tr.t(f"sort_{k}") == label:
                self.sort_key_var = k
                break

    def _paste_destinations(self):
        try:
            clip = self.clipboard_get()
        except Exception:
            return
        if not clip or not clip.strip():
            return
        existing = self.dest_text.get("1.0", "end").strip()
        if existing:
            self.dest_text.insert("end", "\n" + clip.strip())
        else:
            self.dest_text.insert("1.0", clip.strip())

    def _clear_destinations(self):
        self.dest_text.delete("1.0", "end")
        self.ent_geo_allowlist.delete(0, "end")

    def _clear_prop_search(self):
        self.ent_prop_search.delete(0, "end")

    def _clear_ntr_kw(self):
        self.ent_ntr_kw.delete(0, "end")

    def _load_destinations_file(self):
        path = filedialog.askopenfilename(filetypes=[("CSV / TXT", "*.csv *.txt"), ("All files", "*.*")])
        if not path:
            return
        lines = []
        p = Path(path)
        if p.suffix.lower() == ".csv":
            with open(p, "r", encoding="utf-8-sig") as f:
                sample = f.read(1024)
                f.seek(0)
                delim = ";" if ";" in sample else ","
                reader = csv.reader(f, delimiter=delim)
                for idx, row in enumerate(reader):
                    if not row:
                        continue
                    if idx == 0 and row[0].strip().lower() in ("city", "destination", "name", "град", "дестинация"):
                        continue
                    lines.append(";".join(c.strip() for c in row[:3] if c.strip()))
        else:
            lines = [ln.strip() for ln in p.read_text(encoding="utf-8-sig").splitlines() if ln.strip()]

        if lines:
            self.dest_text.delete("1.0", "end")
            self.dest_text.insert("1.0", "\n".join(lines))

    def refresh_texts(self):
        t = self.tr.t
        if self._platform_id == "eurostat_aviation":
            self.lbl_dest_title.configure(text=t("eu_dest_title"))
            self.lbl_dest_hint.configure(text=t("eu_dest_hint"))
        elif self._platform_id == "eurostat_tourism":
            self.lbl_dest_title.configure(text=t("et_dest_title"))
            self.lbl_dest_hint.configure(text=t("et_dest_hint"))
        elif self._platform_id == "eurostat_business":
            self.lbl_dest_title.configure(text=t("eb_dest_title"))
            self.lbl_dest_hint.configure(text=t("eb_dest_hint"))
        elif self._platform_id == "nsi_bulgaria":
            self.lbl_dest_title.configure(text=t("nsi_dest_title"))
            self.lbl_dest_hint.configure(text=t("nsi_dest_hint"))
        elif self._platform_id == "oecd_tourism":
            self.lbl_dest_title.configure(text=t("oecd_dest_title"))
            self.lbl_dest_hint.configure(text=t("oecd_dest_hint"))
        elif self._platform_id == "eu_tourism_dashboard":
            self.lbl_dest_title.configure(text=t("eutd_dest_title"))
            self.lbl_dest_hint.configure(text=t("eutd_dest_hint"))
        elif self._platform_id == "ntr_bulgaria":
            self.lbl_dest_title.configure(text=t("ntr_dest_title"))
            self.lbl_dest_hint.configure(text=t("ntr_dest_hint"))
        elif self._platform_id == "nacid_ras":
            self.lbl_dest_title.configure(text=t("ras_dest_title"))
            self.lbl_dest_hint.configure(text=t("ras_dest_hint"))
        elif self._platform_id == "nacid_nrs":
            self.lbl_dest_title.configure(text=t("nrs_dest_title"))
            self.lbl_dest_hint.configure(text=t("nrs_dest_hint"))
        else:
            self.lbl_dest_title.configure(text=t("scope_dest_title"))
            self.lbl_dest_hint.configure(text=t("scope_dest_hint"))
        self.lbl_eu_title.configure(text=t("eu_params_title"))
        self.btn_eu_boj_var.configure(text=t("eu_btn_boj_var"))
        self.btn_eu_all_bg.configure(text=t("eu_btn_all_bg"))
        self.lbl_eu_start.configure(text=t("eu_start_year"))
        self.lbl_eu_end.configure(text=t("eu_end_year"))
        self.chk_eu_apal.configure(text=t("eu_ds_apal"))
        self.chk_eu_paoa.configure(text=t("eu_ds_paoa"))
        self.lbl_eu_note.configure(text=t("eu_note"))
        self.lbl_et_title.configure(text=t("et_params_title"))
        self.btn_et_top4.configure(text=t("et_btn_bg_top4"))
        self.btn_et_28.configure(text=t("et_btn_bg_28"))
        self.btn_et_eu.configure(text=t("et_btn_bg_eu"))
        self.lbl_et_start.configure(text=t("et_start_year"))
        self.lbl_et_end.configure(text=t("et_end_year"))
        self.chk_et_monthly.configure(text=t("et_blk_monthly"))
        self.chk_et_regional.configure(text=t("et_blk_regional"))
        self.chk_et_platforms.configure(text=t("et_blk_platforms"))
        self.lbl_et_note.configure(text=t("et_note"))
        self.lbl_eb_title.configure(text=t("eb_params_title"))
        self.btn_eb_top4.configure(text=t("eb_btn_top4"))
        self.btn_eb_all28.configure(text=t("eb_btn_all28"))
        self.btn_eb_cities18.configure(text=t("eb_btn_cities18"))
        self.lbl_eb_start.configure(text=t("eb_start_year"))
        self.lbl_eb_end.configure(text=t("eb_end_year"))
        self.chk_eb_bd.configure(text=t("eb_blk_bd"))
        self.chk_eb_macro.configure(text=t("eb_blk_macro"))
        self.chk_eb_cities.configure(text=t("eb_blk_cities"))
        self.lbl_eb_note.configure(text=t("eb_note"))
        self.lbl_nsi_title.configure(text=t("nsi_params_title"))
        self.btn_nsi_top4.configure(text=t("nsi_btn_top4"))
        self.btn_nsi_all28.configure(text=t("nsi_btn_all28"))
        self.btn_nsi_burgas.configure(text=t("nsi_btn_burgas"))
        self.lbl_nsi_start.configure(text=t("nsi_start_year"))
        self.lbl_nsi_end.configure(text=t("nsi_end_year"))
        self.chk_nsi_tourism.configure(text=t("nsi_blk_tourism"))
        self.chk_nsi_business.configure(text=t("nsi_blk_business"))
        self.chk_nsi_regional.configure(text=t("nsi_blk_regional"))
        self.lbl_nsi_custom.configure(text=t("nsi_custom_ids_lbl"))
        self.lbl_nsi_note.configure(text=t("nsi_note"))
        self.lbl_oecd_title.configure(text=t("oecd_params_title"))
        self.btn_oecd_comp.configure(text=t("oecd_btn_comp"))
        self.btn_oecd_all.configure(text=t("oecd_btn_all"))
        self.btn_oecd_bgr.configure(text=t("oecd_btn_bgr"))
        self.lbl_oecd_start.configure(text=t("oecd_start_year"))
        self.lbl_oecd_end.configure(text=t("oecd_end_year"))
        self.chk_oecd_flows.configure(text=t("oecd_blk_flows"))
        self.chk_oecd_econ.configure(text=t("oecd_blk_econ"))
        self.chk_oecd_ent.configure(text=t("oecd_blk_ent"))
        self.lbl_oecd_note.configure(text=t("oecd_note"))
        self.lbl_eutd_title.configure(text=t("eutd_params_title"))
        self.btn_eutd_top4.configure(text=t("eutd_btn_bg_top4"))
        self.btn_eutd_bg_all.configure(text=t("eutd_btn_bg_all"))
        self.btn_eutd_eu_all.configure(text=t("eutd_btn_eu_all"))
        self.lbl_eutd_start.configure(text=t("eutd_start_year"))
        self.lbl_eutd_end.configure(text=t("eutd_end_year"))
        self.chk_eutd_green.configure(text=t("eutd_blk_green"))
        self.chk_eutd_digital.configure(text=t("eutd_blk_digital"))
        self.chk_eutd_soe.configure(text=t("eutd_blk_soe"))
        self.chk_eutd_desc.configure(text=t("eutd_blk_desc"))
        self.lbl_eutd_note.configure(text=t("eutd_note"))
        self.lbl_ras_title.configure(text=t("ras_params_title"))
        self.btn_ras_default6.configure(text=t("ras_btn_default6"))
        self.btn_ras_core2.configure(text=t("ras_btn_core2"))
        self.btn_ras_all.configure(text=t("ras_btn_all"))
        self.chk_ras_habilitated.configure(text=t("ras_habilitated_chk"))
        self.chk_ras_reprocess.configure(text=t("ras_reprocess_chk"))
        self.chk_ras_include_raw.configure(text=t("ras_include_raw_chk"))
        self.lbl_ras_max_profiles.configure(text=t("ras_max_profiles_lbl"))
        self.lbl_ras_nrs_cache.configure(text=t("ras_nrs_cache_lbl"))
        self.btn_ras_browse_nrs.configure(text=t("run_browse"))
        self.lbl_ras_note.configure(text=t("ras_note"))
        self.lbl_nrs_title.configure(text=t("nrs_params_title"))
        self.btn_nrs_all.configure(text=t("nrs_btn_all"))
        self.btn_nrs_areas.configure(text=t("nrs_btn_areas"))
        self.btn_nrs_probe.configure(text=t("nrs_probe_btn"))
        self.chk_nrs_active_only.configure(text=t("nrs_active_only_chk"))
        self.chk_nrs_probe.configure(text=t("nrs_probe_chk"))
        self.chk_nrs_fallback.configure(text=t("nrs_fallback_chk"))
        self.chk_nrs_cache_only.configure(text=t("nrs_cache_only_chk"))
        self.lbl_nrs_cache_path.configure(text=t("nrs_cache_path_lbl"))
        self.btn_nrs_browse_cache.configure(text=t("run_browse"))
        self.lbl_nrs_note.configure(text=t("nrs_note"))
        self.lbl_ntr_title.configure(text=t("ntr_params_title"))
        self.btn_ntr_burgas.configure(text=t("ntr_btn_burgas_mun"))
        self.btn_ntr_burgas_prov.configure(text=t("ntr_btn_burgas_prov"))
        self.btn_ntr_all_bg.configure(text=t("ntr_btn_all_bg"))
        self.lbl_ntr_mun.configure(text=t("ntr_mun_pick_label"))
        self.btn_ntr_add_mun.configure(text=t("ntr_mun_add_btn"))
        self.btn_ntr_append_mun.configure(text=t("ntr_mun_append_btn"))
        self.lbl_ntr_type.configure(text=t("ntr_type_label"))
        self.lbl_ntr_star.configure(text=t("ntr_star_label"))
        self.lbl_ntr_city.configure(text=t("ntr_city_label"))
        self.lbl_ntr_kw.configure(text=t("ntr_kw_label"))
        self.ent_ntr_kw.configure(placeholder_text=t("ntr_kw_placeholder"))
        self.btn_ntr_clear_kw.configure(text=t("scope_clear_btn"))
        self.lbl_ntr_kw_hint.configure(text=t("ntr_kw_hint"))
        self.lbl_ntr_beds.configure(text=t("ntr_beds_label"))
        self.chk_ntr_details.configure(text=t("ntr_details_chk"))
        self.chk_ntr_anon_persons.configure(text=t("ntr_anon_persons_chk"))
        self.chk_ntr_contacts.configure(text=t("ntr_contacts_chk"))
        self.lbl_ntr_note.configure(text=t("ntr_note"))

        is_bg = self.tr.lang == "bg"
        prev_type_val = self._ntr_type_label_to_val.get((self.cmb_ntr_type.get() or "").strip(), "")
        all_t_lbl = t("ntr_type_all")
        self._ntr_type_label_to_val = {all_t_lbl: ""}
        type_labels = [all_t_lbl]
        for pt in self._ntr_conn.property_types:
            lbl = pt["label_bg"] if is_bg else f"{pt['label_en']} ({pt['label_bg']})"
            self._ntr_type_label_to_val[lbl] = pt["value"]
            type_labels.append(lbl)
        self.cmb_ntr_type.configure(values=type_labels)
        restored_t = next((k for k, v in self._ntr_type_label_to_val.items() if v == prev_type_val), all_t_lbl)
        self.cmb_ntr_type.set(restored_t)

        prev_star = (self.cmb_ntr_star.get() or "").strip()
        all_s_lbl = t("ntr_star_all")
        star_vals = [all_s_lbl, "1", "2", "3", "4", "5"]
        self.cmb_ntr_star.configure(values=star_vals)
        self.cmb_ntr_star.set(prev_star if prev_star in ("1", "2", "3", "4", "5") else all_s_lbl)

        self.lbl_ntr_kw_mode.configure(text=t("ntr_kw_mode_label"))
        prev_kw_mode = self._ntr_kw_mode_label_to_val.get((self.cmb_ntr_kw_mode.get() or "").strip(), "name_word")
        kw_mode_pairs = [
            (t("ntr_kw_mode_word"), "name_word"),
            (t("ntr_kw_mode_exact"), "name_exact"),
            (t("ntr_kw_mode_contains"), "name_contains"),
            (t("ntr_kw_mode_full"), "full_record"),
        ]
        self._ntr_kw_mode_label_to_val = {lbl: val for lbl, val in kw_mode_pairs}
        self.cmb_ntr_kw_mode.configure(values=[lbl for lbl, _ in kw_mode_pairs])
        restored_kw_mode = next((lbl for lbl, val in kw_mode_pairs if val == prev_kw_mode), kw_mode_pairs[0][0])
        self.cmb_ntr_kw_mode.set(restored_kw_mode)
        self.btn_load.configure(text=t("scope_load_btn"))
        self.btn_paste.configure(text=t("scope_paste_btn"))
        self.btn_clear.configure(text=t("scope_clear_btn"))

        self.lbl_prop_search.configure(text=t("scope_prop_search_title"))
        self.lbl_prop_search_hint.configure(text=t("scope_prop_search_hint"))
        self.ent_prop_search.configure(placeholder_text=t("scope_prop_search_placeholder"))
        self.btn_clear_prop.configure(text=t("scope_clear_btn"))

        self.lbl_geo_title.configure(text=t("scope_geo_title"))
        self.lbl_geo_mode.configure(text=t("geo_mode_label"))
        mode_labels = [t(f"geo_mode_{m}") for m in GEO_SCOPE_MODES]
        self.cmb_geo_mode.configure(values=mode_labels)
        self.cmb_geo_mode.set(t(f"geo_mode_{self.geo_mode_var}"))
        prev_preset_id = self._current_preset_id()
        self.lbl_geo_preset.configure(text=t("geo_preset_label"))
        self.btn_apply_preset.configure(text=t("geo_preset_apply"))
        self.btn_append_preset.configure(text=t("geo_preset_append"))
        self.chk_city_only.configure(text=t("geo_city_only_chk"))
        self.lbl_geo_allow.configure(text=t("geo_allowlist_label"))
        self.chk_geo_enforce.configure(text=t("geo_enforce_chk"))
        self.chk_auto_split.configure(text=t("geo_autosplit_chk"))
        self._refresh_bg_presets(preferred_id=prev_preset_id)

        self.lbl_types_title.configure(text=t("scope_types_title"))
        self.chk_hotels.configure(text=t("type_hotels"))
        self.chk_apartments.configure(text=t("type_apartments"))
        self.chk_guesthouses.configure(text=t("type_guesthouses"))
        self.chk_all.configure(text=t("type_all"))
        self.lbl_stars_title.configure(text=t("scope_stars_title"))
        self.chk_stars_all.configure(text=t("star_all"))
        for star_code, chk in self._star_chks.items():
            chk.configure(text=t(f"star_{star_code}"))
        self.lbl_stars_hint.configure(text=t("scope_stars_hint"))
        self.lbl_params_title.configure(text=t("scope_params_title"))
        self.chk_no_dates.configure(text=t("no_dates_chk"))
        self.lbl_checkin.configure(text=t("checkin_label"))
        self.lbl_checkout.configure(text=t("checkout_label"))
        self.lbl_currency.configure(text=t("currency_label"))
        self.lbl_site_lang.configure(text=t("site_lang_label"))
        self.lbl_max_pages.configure(text=t("max_pages_label"))
        self.lbl_sort.configure(text=t("sort_label"))

        sort_labels = [t(f"sort_{k}") for k in SORT_KEYS]
        self.cmb_sort.configure(values=sort_labels)
        self.cmb_sort.set(t(f"sort_{self.sort_key_var}"))

    def get_config(self) -> Dict[str, Any]:
        destinations: List[Dict[str, Any]] = []
        raw_prop_search = (
            self.ent_prop_search.get().strip()
            if self._platform_id not in API_ONLY_PLATFORMS
            else ""
        )
        if raw_prop_search:
            for chunk in re.split(r"[;\n]+", raw_prop_search):
                q = chunk.strip()
                if not q:
                    continue
                if re.match(r"^(https?://|www\.)", q, re.IGNORECASE):
                    parsed = parse_destination_line(q)
                    if parsed:
                        destinations.append(parsed)
                else:
                    destinations.append({
                        "name": q,
                        "category": "Property Name Search",
                        "country_code": None,
                        "is_direct_url": False,
                        "is_property_search": True,
                        "url": None,
                    })
        else:
            raw_lines = self.dest_text.get("1.0", "end").splitlines()
            for line in raw_lines:
                parsed = parse_destination_line(line)
                if parsed:
                    destinations.append(parsed)

        ptypes = []
        if self.var_all.get():
            ptypes = ["all"]
        else:
            if self.var_hotels.get():
                ptypes.append("hotels")
            if self.var_apartments.get():
                ptypes.append("apartments")
            if self.var_guesthouses.get():
                ptypes.append("guesthouses")
            if not ptypes:
                ptypes = ["hotels"]

        try:
            max_pages = max(1, min(40, int(self.ent_max_pages.get().strip())))
        except ValueError:
            max_pages = 2

        no_dates = self.var_no_dates.get()

        return {
            "destinations": destinations,
            "filters": {
                "property_types": ptypes,
                "star_categories": (
                    []
                    if (self._platform_id != "booking" or self.var_stars_all.get())
                    else [c for c in ("1", "2", "3", "4", "5", "0") if self._star_vars[c].get()]
                ),
                "no_dates": no_dates,
                "checkin": "" if no_dates else self.ent_checkin.get().strip(),
                "checkout": "" if no_dates else self.ent_checkout.get().strip(),
                "adults": 2,
                "currency": self.cmb_currency.get(),
                "site_lang": self.cmb_site_lang.get(),
                "max_pages": max_pages,
                "sort_order": self.sort_key_var,
                "geo_scope_mode": self.geo_mode_var,
                "geo_enforce": self.var_geo_enforce.get(),
                "geo_allowlist_text": self.ent_geo_allowlist.get().strip(),
                "auto_split_subqueries": self.var_auto_split.get(),
            },
        }
