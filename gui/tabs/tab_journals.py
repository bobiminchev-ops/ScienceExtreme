"""Tab 6: Interactive Used Journals Browser (Ползвани списания — NACID RAS Catalog_Venues)."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Dict, List, Optional

import customtkinter as ctk
import pandas as pd

from core.isbn_utils import extract_copyable_id, repair_isbn_in_dataframe
from core.nacid_catalog_browser import (
    INDEX_PRESET_KEYS,
    SORT_OPTIONS,
    apply_nrs_cache_to_catalog,
    export_filtered_catalog,
    extract_filter_options,
    filter_catalog_venues,
    find_latest_nrs_cache,
    find_latest_ras_catalog,
    format_year_span,
    load_catalog_venues,
    summarize_filtered_catalog,
)
from gui.widgets import PlatformBadgeWidget, THEME_PALETTES


TREE_COLUMNS = (
    ("Primary_ID", "jrn_col_id", 175, "w"),
    ("Venue_Sample_Name", "jrn_col_venue", 460, "w"),
    ("Research_Areas", "jrn_col_areas", 100, "center"),
    ("Records_Count", "jrn_col_records", 72, "e"),
    ("Unique_Profiles_Count", "jrn_col_authors", 76, "e"),
    ("MNI_Recognized_Count", "jrn_col_mni", 68, "e"),
    ("Year_Span", "jrn_col_years", 100, "center"),
    ("Index_Claims", "jrn_col_index", 260, "w"),
    ("In_NRS", "jrn_col_nrs", 110, "center"),
    ("Records_With_Errors", "jrn_col_errors", 74, "e"),
)

_TREE_COL_MAX_WIDTH = {
    "Primary_ID": 230,
    "Venue_Sample_Name": 640,
    "Research_Areas": 150,
    "Records_Count": 90,
    "Unique_Profiles_Count": 95,
    "MNI_Recognized_Count": 85,
    "Year_Span": 120,
    "Index_Claims": 420,
    "In_NRS": 130,
    "Records_With_Errors": 90,
}

_TREE_COL_TO_SORT_FIELD = {
    "Primary_ID": "Primary_ID",
    "Venue_Sample_Name": "Venue_Sample_Name",
    "Research_Areas": "Research_Areas",
    "Records_Count": "Records_Count",
    "Unique_Profiles_Count": "Unique_Profiles_Count",
    "MNI_Recognized_Count": "MNI_Recognized_Count",
    "Year_Span": "Year_Max",
    "Index_Claims": "Index_Claims",
    "In_NRS": "In_NRS",
    "Records_With_Errors": "Records_With_Errors",
}


class JournalsTab(ctk.CTkFrame):
    """Interactive searchable & filterable viewer for NACID RAS Catalog_Venues."""

    MAX_RENDER_ROWS = 2000

    def __init__(
        self,
        parent,
        translator,
        get_output_dir: Optional[Callable[[], str]] = None,
        theme_name: str = "dark",
    ):
        self._theme_name = theme_name if theme_name in THEME_PALETTES else "dark"
        p = THEME_PALETTES[self._theme_name]
        super().__init__(parent, fg_color=p["panel_bg"])
        self.tr = translator
        self._get_output_dir = get_output_dir
        self._platform_id = "nacid_ras"

        self._df_full: pd.DataFrame = pd.DataFrame()
        self._df_filtered: pd.DataFrame = pd.DataFrame()
        self._loaded_path: Optional[Path] = None
        self._row_records: Dict[str, Dict[str, object]] = {}
        self._selected_record: Optional[Dict[str, object]] = None

        self._area_values: List[str] = ["ALL"]
        self._nrs_values: List[str] = ["ALL", "YES", "NO", "NOT_CHECKED"]
        self._index_label_to_key: Dict[str, str] = {}
        self._sort_label_to_col: Dict[str, str] = {}
        self._sort_col = "Records_Count"
        self._sort_asc = False
        self._filter_after_id: Optional[str] = None
        self._tree_style_name = f"SEJournals{id(self)}.Treeview"

        self._build()
        self.apply_theme(self._theme_name)
        self.refresh_texts()

    def _build(self) -> None:
        p = THEME_PALETTES[self._theme_name]

        # Header + active NACID platform badge
        self.hdr_row = ctk.CTkFrame(self, fg_color="transparent")
        self.hdr_row.pack(fill="x", padx=12, pady=(6, 4))

        hdr_left = ctk.CTkFrame(self.hdr_row, fg_color="transparent")
        hdr_left.pack(side="left", fill="x", expand=True)
        self.lbl_title = ctk.CTkLabel(hdr_left, font=ctk.CTkFont(size=14, weight="bold"), anchor="w")
        self.lbl_title.pack(anchor="w")
        self.lbl_source = ctk.CTkLabel(hdr_left, text_color=p["sub_text"], font=ctk.CTkFont(size=11), anchor="w")
        self.lbl_source.pack(anchor="w")

        self.platform_badge = PlatformBadgeWidget(
            self.hdr_row, platform_id=self._platform_id, theme_name=self._theme_name, width=170, height=48
        )
        self.platform_badge.pack(side="right", padx=(10, 0))

        # Action toolbar
        act_row = ctk.CTkFrame(self, fg_color="transparent")
        act_row.pack(fill="x", padx=12, pady=(0, 6))

        self.btn_load = ctk.CTkButton(act_row, width=190, command=self._browse_catalog)
        self.btn_load.pack(side="left", padx=(0, 6))

        self.btn_latest = ctk.CTkButton(
            act_row, width=145, fg_color="#0F766E", hover_color="#115E59", command=self.load_latest_session
        )
        self.btn_latest.pack(side="left", padx=(0, 6))

        self.btn_export = ctk.CTkButton(
            act_row, width=190, state="disabled", command=self._export_filtered
        )
        self.btn_export.pack(side="left", padx=(0, 6))

        self.btn_fix_isbn = ctk.CTkButton(
            act_row,
            width=145,
            fg_color="#B45309",
            hover_color="#92400E",
            text_color="#FFFFFF",
            state="disabled",
            command=self._repair_isbns,
        )
        self.btn_fix_isbn.pack(side="left", padx=(0, 6))

        self.btn_check_nrs = ctk.CTkButton(
            act_row,
            width=165,
            fg_color="#1D4ED8",
            hover_color="#1E40AF",
            text_color="#FFFFFF",
            state="disabled",
            command=self._check_against_nrs_cache,
        )
        self.btn_check_nrs.pack(side="left", padx=(0, 6))

        self.btn_reset = ctk.CTkButton(
            act_row, width=125, fg_color=p["btn_secondary"], hover_color=p["btn_secondary_hover"], command=self._reset_filters
        )
        self.btn_reset.pack(side="right")

        # Filter controls card
        self.filter_card = ctk.CTkFrame(
            self, fg_color=p["card_bg"], border_width=1, border_color=p["card_border"]
        )
        self.filter_card.pack(fill="x", padx=12, pady=(0, 6))

        # Filter Row 1: Free text + ISSN + PN Area
        r1 = ctk.CTkFrame(self.filter_card, fg_color="transparent")
        r1.pack(fill="x", padx=10, pady=(8, 4))

        self.lbl_query = ctk.CTkLabel(r1, anchor="w")
        self.lbl_query.pack(side="left", padx=(0, 6))
        self.ent_query = ctk.CTkEntry(r1, width=240)
        self.ent_query.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.ent_query.bind("<KeyRelease>", self._schedule_filter, add="+")

        self.lbl_issn = ctk.CTkLabel(r1, anchor="w")
        self.lbl_issn.pack(side="left", padx=(0, 6))
        self.ent_issn = ctk.CTkEntry(r1, width=130, placeholder_text="1314-0930")
        self.ent_issn.pack(side="left", padx=(0, 12))
        self.ent_issn.bind("<KeyRelease>", self._schedule_filter, add="+")

        self.lbl_area = ctk.CTkLabel(r1, anchor="w")
        self.lbl_area.pack(side="left", padx=(0, 6))
        self.cmb_area = ctk.CTkOptionMenu(r1, values=["ALL"], width=110, command=lambda _v: self._apply_filters())
        self.cmb_area.pack(side="left")

        # Filter Row 2: Declared Indexing + NRS Status + Min MNI + Min Records
        r2 = ctk.CTkFrame(self.filter_card, fg_color="transparent")
        r2.pack(fill="x", padx=10, pady=4)

        self.lbl_index = ctk.CTkLabel(r2, anchor="w")
        self.lbl_index.pack(side="left", padx=(0, 6))
        self.cmb_index = ctk.CTkOptionMenu(
            r2, values=list(INDEX_PRESET_KEYS), width=165, command=lambda _v: self._apply_filters()
        )
        self.cmb_index.pack(side="left", padx=(0, 12))

        self.lbl_nrs = ctk.CTkLabel(r2, anchor="w")
        self.lbl_nrs.pack(side="left", padx=(0, 6))
        self.cmb_nrs = ctk.CTkOptionMenu(
            r2, values=self._nrs_values, width=128, command=lambda _v: self._apply_filters()
        )
        self.cmb_nrs.pack(side="left", padx=(0, 12))

        self.lbl_min_mni = ctk.CTkLabel(r2, anchor="w")
        self.lbl_min_mni.pack(side="left", padx=(0, 5))
        self.ent_min_mni = ctk.CTkEntry(r2, width=54)
        self.ent_min_mni.insert(0, "0")
        self.ent_min_mni.pack(side="left", padx=(0, 12))
        self.ent_min_mni.bind("<KeyRelease>", self._schedule_filter, add="+")

        self.lbl_min_rec = ctk.CTkLabel(r2, anchor="w")
        self.lbl_min_rec.pack(side="left", padx=(0, 5))
        self.ent_min_rec = ctk.CTkEntry(r2, width=54)
        self.ent_min_rec.insert(0, "0")
        self.ent_min_rec.pack(side="left")
        self.ent_min_rec.bind("<KeyRelease>", self._schedule_filter, add="+")

        # Filter Row 3: Valid ISSN only + Sort + Direction
        r3 = ctk.CTkFrame(self.filter_card, fg_color="transparent")
        r3.pack(fill="x", padx=10, pady=(4, 8))

        self.var_valid_issn = ctk.BooleanVar(value=False)
        self.chk_valid_issn = ctk.CTkCheckBox(r3, variable=self.var_valid_issn, command=self._apply_filters)
        self.chk_valid_issn.pack(side="left", padx=(0, 16))

        self.lbl_sort = ctk.CTkLabel(r3, anchor="w")
        self.lbl_sort.pack(side="left", padx=(0, 6))
        self.cmb_sort = ctk.CTkOptionMenu(
            r3, values=list(SORT_OPTIONS), width=185, command=self._on_sort_combo_changed
        )
        self.cmb_sort.pack(side="left", padx=(0, 6))

        self.btn_sort_dir = ctk.CTkButton(r3, text="↓", width=36, command=self._toggle_sort_dir)
        self.btn_sort_dir.pack(side="left")

        # KPI summary strip
        self.lbl_kpi = ctk.CTkLabel(
            self, font=ctk.CTkFont(size=12, weight="bold"), anchor="w", text_color=p["stat_geo"]
        )
        self.lbl_kpi.pack(fill="x", padx=14, pady=(0, 4))

        # Treeview Table container
        self.table_card = ctk.CTkFrame(
            self, fg_color=p["card_bg"], border_width=1, border_color=p["card_border"]
        )
        self.table_card.pack(fill="both", expand=True, padx=12, pady=(0, 6))

        tree_inner = tk.Frame(self.table_card, bg=p["input_bg"], bd=0, highlightthickness=0)
        tree_inner.pack(fill="both", expand=True, padx=4, pady=4)
        self._tree_inner = tree_inner

        col_ids = [c[0] for c in TREE_COLUMNS]
        self.tree = ttk.Treeview(
            tree_inner,
            columns=col_ids,
            show="headings",
            selectmode="browse",
            style=self._tree_style_name,
        )
        for col_id, _lkey, col_w, anchor in TREE_COLUMNS:
            self.tree.column(col_id, width=col_w, minwidth=60, anchor=anchor, stretch=False)
            self.tree.heading(col_id, text=col_id, command=lambda c=col_id: self._on_column_click(c))

        self._vsb = ttk.Scrollbar(tree_inner, orient="vertical", command=self.tree.yview)
        self._hsb = ttk.Scrollbar(tree_inner, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=self._vsb.set, xscrollcommand=self._hsb.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        self._vsb.grid(row=0, column=1, sticky="ns")
        self._hsb.grid(row=1, column=0, sticky="ew")
        tree_inner.grid_rowconfigure(0, weight=1)
        tree_inner.grid_columnconfigure(0, weight=1)

        self.tree.bind("<<TreeviewSelect>>", self._on_row_select)
        self.tree.bind("<Shift-MouseWheel>", self._on_shift_mousewheel)

        # Bottom Detail Inspector Card
        self.detail_card = ctk.CTkFrame(
            self, fg_color=p["card_bg"], border_width=1, border_color=p["card_border"]
        )
        self.detail_card.pack(fill="x", padx=12, pady=(0, 8))

        det_top = ctk.CTkFrame(self.detail_card, fg_color="transparent")
        det_top.pack(fill="x", padx=10, pady=(6, 2))
        self.lbl_detail_title = ctk.CTkLabel(det_top, font=ctk.CTkFont(size=12, weight="bold"), anchor="w")
        self.lbl_detail_title.pack(side="left")
        self.btn_copy_issn = ctk.CTkButton(
            det_top, width=130, height=24, font=ctk.CTkFont(size=11), state="disabled", command=self._copy_selected_issn
        )
        self.btn_copy_issn.pack(side="right")

        self.lbl_detail_body = ctk.CTkLabel(
            self.detail_card,
            text="",
            justify="left",
            anchor="w",
            wraplength=900,
            font=ctk.CTkFont(size=11),
            text_color=p["sub_text"],
        )
        self.lbl_detail_body.pack(fill="x", padx=10, pady=(0, 6))

    def _configure_tree_style(self, theme_name: str) -> None:
        p = THEME_PALETTES.get(theme_name, THEME_PALETTES["dark"])
        style = ttk.Style()
        try:
            if style.theme_use() in ("vista", "xpnative", "winnative"):
                style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            self._tree_style_name,
            background=p["input_bg"],
            foreground=p["input_text"],
            fieldbackground=p["input_bg"],
            borderwidth=0,
            rowheight=24,
            font=("Segoe UI", 9),
        )
        style.configure(
            f"{self._tree_style_name}.Heading",
            background=p["opt_bg"],
            foreground=p["brand_text"],
            relief="flat",
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            self._tree_style_name,
            background=[("selected", p["opt_btn"])],
            foreground=[("selected", "#FFFFFF")],
        )
        style.map(
            f"{self._tree_style_name}.Heading",
            background=[("active", p["opt_hover"])],
        )

    def apply_theme(self, theme_name: str) -> None:
        self._theme_name = theme_name if theme_name in THEME_PALETTES else "dark"
        p = THEME_PALETTES[self._theme_name]
        self.configure(fg_color=p["panel_bg"])
        self.lbl_title.configure(text_color=p["brand_text"])
        self.lbl_source.configure(text_color=p["sub_text"])
        self.lbl_kpi.configure(text_color=p["stat_geo"])
        self.lbl_detail_title.configure(text_color=p["brand_text"])
        self.lbl_detail_body.configure(text_color=p["sub_text"])

        for card in (self.filter_card, self.table_card, self.detail_card):
            card.configure(fg_color=p["card_bg"], border_color=p["card_border"])
        for ent in (self.ent_query, self.ent_issn, self.ent_min_mni, self.ent_min_rec):
            ent.configure(fg_color=p["input_bg"], border_color=p["input_border"], text_color=p["input_text"])
        for cmb in (self.cmb_area, self.cmb_index, self.cmb_nrs, self.cmb_sort):
            cmb.configure(fg_color=p["opt_bg"], button_color=p["opt_btn"], button_hover_color=p["opt_hover"], text_color=p["input_text"])
        for lbl in (self.lbl_query, self.lbl_issn, self.lbl_area, self.lbl_index, self.lbl_nrs, self.lbl_min_mni, self.lbl_min_rec, self.lbl_sort):
            lbl.configure(text_color=p["brand_text"])
        self.chk_valid_issn.configure(
            border_color=p["chk_border"], fg_color=p["chk_fg"], hover_color=p["chk_hover"], text_color=p["brand_text"]
        )
        for btn in (self.btn_load, self.btn_export, self.btn_sort_dir, self.btn_copy_issn):
            btn.configure(fg_color=p["btn_primary"], hover_color=p["btn_primary_hover"], text_color="#FFFFFF")
        self.btn_reset.configure(fg_color=p["btn_secondary"], hover_color=p["btn_secondary_hover"], text_color="#FFFFFF")

        self._tree_inner.configure(bg=p["input_bg"])
        self._configure_tree_style(self._theme_name)
        self.platform_badge.update_badge(self._platform_id, self._theme_name)

    def set_platform(self, platform_id: str) -> None:
        self._platform_id = platform_id if platform_id in ("nacid_ras", "nacid_nrs") else "nacid_ras"
        self.platform_badge.update_badge(self._platform_id, self._theme_name)

    def _browse_catalog(self) -> None:
        path = filedialog.askopenfilename(
            filetypes=[
                ("NACID Catalog (.csv, .xlsx)", "*.csv *.xlsx"),
                ("CSV files", "*.csv"),
                ("Excel workbooks", "*.xlsx"),
                ("All files", "*.*"),
            ]
        )
        if path:
            self.load_catalog_path(Path(path), silent=False)

    def load_latest_session(self, silent: bool = False) -> bool:
        roots: List[Path] = []
        if callable(self._get_output_dir):
            out_dir = self._get_output_dir()
            if out_dir:
                roots.append(Path(out_dir))
        roots.append(Path("outputs"))
        roots.append(Path.cwd())
        found = find_latest_ras_catalog(roots)
        if found is None:
            if not silent:
                messagebox.showinfo("ScienceExtreme", self.tr.t("jrn_no_latest"))
            return False
        return self.load_catalog_path(found, silent=silent)

    def load_catalog_path(self, path: Path, silent: bool = False) -> bool:
        try:
            df, resolved = load_catalog_venues(path)
        except Exception as exc:
            if not silent:
                messagebox.showerror("ScienceExtreme", f"{self.tr.t('jrn_load_err')}\n{exc}")
            return False

        self._df_full = df
        self._loaded_path = resolved
        opts = extract_filter_options(df)
        self._area_values = ["ALL"] + opts["areas"]
        self._nrs_values = ["ALL"] + opts["nrs_statuses"]
        self._refresh_dropdown_values()
        self.btn_fix_isbn.configure(state="normal" if not self._df_full.empty else "disabled")
        self.btn_check_nrs.configure(state="normal" if not self._df_full.empty else "disabled")
        self._apply_filters()
        self._update_source_label()
        return True

    def _refresh_dropdown_values(self) -> None:
        t = self.tr.t
        all_lbl = t("jrn_opt_all")

        # Research Areas
        cur_area = self._get_selected_area_code()
        area_labels = [all_lbl] + [a for a in self._area_values if a != "ALL"]
        self.cmb_area.configure(values=area_labels)
        self.cmb_area.set(cur_area if cur_area in area_labels else all_lbl)

        # NRS Status
        cur_nrs = self._get_selected_nrs_status()
        nrs_labels = [all_lbl] + [s for s in self._nrs_values if s != "ALL"]
        self.cmb_nrs.configure(values=nrs_labels)
        self.cmb_nrs.set(cur_nrs if cur_nrs in nrs_labels else all_lbl)

        # Declared Indexing presets
        cur_idx_key = self._index_label_to_key.get(self.cmb_index.get(), "ALL")
        self._index_label_to_key = {}
        idx_labels: List[str] = []
        for k in INDEX_PRESET_KEYS:
            if k == "ALL":
                lbl = all_lbl
            elif k == "ANY_CLAIM":
                lbl = t("jrn_idx_any")
            elif k == "NRS":
                lbl = t("jrn_idx_nrs")
            else:
                lbl = k
            self._index_label_to_key[lbl] = k
            idx_labels.append(lbl)
        self.cmb_index.configure(values=idx_labels)
        restored_idx = next((lbl for lbl, k in self._index_label_to_key.items() if k == cur_idx_key), all_lbl)
        self.cmb_index.set(restored_idx)

        # Sort options
        self._sort_label_to_col = {}
        sort_labels: List[str] = []
        for col in SORT_OPTIONS:
            lbl = t(f"jrn_sort_{col}")
            self._sort_label_to_col[lbl] = col
            sort_labels.append(lbl)
        self.cmb_sort.configure(values=sort_labels)
        restored_sort = next((lbl for lbl, c in self._sort_label_to_col.items() if c == self._sort_col), sort_labels[0])
        self.cmb_sort.set(restored_sort)

    def _get_selected_area_code(self) -> str:
        val = (self.cmb_area.get() or "").strip()
        if not val or val in (self.tr.t("jrn_opt_all"), "ALL", "Всички", "All"):
            return ""
        return val

    def _get_selected_nrs_status(self) -> str:
        val = (self.cmb_nrs.get() or "").strip()
        if not val or val in (self.tr.t("jrn_opt_all"), "ALL", "Всички", "All"):
            return ""
        return val

    def _schedule_filter(self, _event=None) -> None:
        if self._filter_after_id is not None:
            try:
                self.after_cancel(self._filter_after_id)
            except Exception:
                pass
        self._filter_after_id = self.after(140, self._apply_filters)

    def _on_sort_combo_changed(self, selected_label: str) -> None:
        col = self._sort_label_to_col.get(selected_label, "Records_Count")
        self._sort_col = col
        self._sort_asc = col == "Venue_Sample_Name"
        self.btn_sort_dir.configure(text="↑" if self._sort_asc else "↓")
        self._apply_filters()

    def _toggle_sort_dir(self) -> None:
        self._sort_asc = not self._sort_asc
        self.btn_sort_dir.configure(text="↑" if self._sort_asc else "↓")
        self._apply_filters()

    def _on_column_click(self, tree_col: str) -> None:
        target_col = _TREE_COL_TO_SORT_FIELD.get(tree_col, "Records_Count")
        if self._sort_col == target_col:
            self._sort_asc = not self._sort_asc
        else:
            self._sort_col = target_col
            self._sort_asc = target_col in ("Venue_Sample_Name", "Primary_ID")
        self.btn_sort_dir.configure(text="↑" if self._sort_asc else "↓")
        if target_col in SORT_OPTIONS:
            lbl = next((k for k, v in self._sort_label_to_col.items() if v == target_col), None)
            if lbl:
                self.cmb_sort.set(lbl)
        self._apply_filters()

    def _reset_filters(self) -> None:
        all_lbl = self.tr.t("jrn_opt_all")
        self.ent_query.delete(0, "end")
        self.ent_issn.delete(0, "end")
        self.ent_min_mni.delete(0, "end")
        self.ent_min_mni.insert(0, "0")
        self.ent_min_rec.delete(0, "end")
        self.ent_min_rec.insert(0, "0")
        self.cmb_area.set(all_lbl)
        self.cmb_index.set(all_lbl)
        self.cmb_nrs.set(all_lbl)
        self.var_valid_issn.set(False)
        self._sort_col = "Records_Count"
        self._sort_asc = False
        self.btn_sort_dir.configure(text="↓")
        self._refresh_dropdown_values()
        self._apply_filters()

    def _apply_filters(self) -> None:
        self._filter_after_id = None
        if self._df_full.empty:
            self._df_filtered = pd.DataFrame()
            self._render_table()
            self._update_kpi_label()
            self.btn_export.configure(state="disabled")
            return

        try:
            min_mni = max(0, int(self.ent_min_mni.get().strip() or "0"))
        except ValueError:
            min_mni = 0
        try:
            min_rec = max(0, int(self.ent_min_rec.get().strip() or "0"))
        except ValueError:
            min_rec = 0

        idx_key = self._index_label_to_key.get(self.cmb_index.get(), "ALL")
        self._df_filtered = filter_catalog_venues(
            self._df_full,
            query=self.ent_query.get(),
            area_code=self._get_selected_area_code(),
            issn_query=self.ent_issn.get(),
            min_mni=min_mni,
            min_records=min_rec,
            index_filter=idx_key,
            nrs_status=self._get_selected_nrs_status(),
            valid_issn_only=bool(self.var_valid_issn.get()),
            sort_by=self._sort_col,
            ascending=self._sort_asc,
        )
        self.btn_export.configure(state="normal" if not self._df_filtered.empty else "disabled")
        self._render_table()
        self._update_kpi_label()

    def _render_table(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self._row_records.clear()
        self._selected_record = None
        self.btn_copy_issn.configure(state="disabled")

        if self._df_filtered.empty:
            self.lbl_detail_body.configure(text=self.tr.t("jrn_detail_empty"))
            return

        view = self._df_filtered.head(self.MAX_RENDER_ROWS)
        for idx, rec in enumerate(view.to_dict(orient="records")):
            iid = f"r_{idx}"
            self._row_records[iid] = rec
            y_span = format_year_span(rec.get("Year_Min"), rec.get("Year_Max"))
            vals = (
                str(rec.get("Primary_ID") or ""),
                str(rec.get("Venue_Sample_Name") or ""),
                str(rec.get("Research_Areas") or ""),
                int(rec.get("Records_Count") or 0),
                int(rec.get("Unique_Profiles_Count") or 0),
                int(rec.get("MNI_Recognized_Count") or 0),
                y_span,
                str(rec.get("Index_Claims") or ""),
                str(rec.get("In_NRS") or "NOT_CHECKED"),
                int(rec.get("Records_With_Errors") or 0),
            )
            self.tree.insert("", "end", iid=iid, values=vals)

        self._autofit_columns(view)
        self.lbl_detail_body.configure(text=self.tr.t("jrn_detail_hint"))

    def _on_shift_mousewheel(self, event) -> str:
        delta = getattr(event, "delta", 0)
        if delta:
            step = -3 if delta > 0 else 3
            self.tree.xview_scroll(step, "units")
        return "break"

    def _autofit_columns(self, view_df: pd.DataFrame) -> None:
        sample = view_df.head(150)
        for col_id, _lkey, base_w, anchor in TREE_COLUMNS:
            max_w = _TREE_COL_MAX_WIDTH.get(col_id, 260)
            est_w = base_w
            if col_id in sample.columns:
                max_chars = 0
                for val in sample[col_id].dropna().tolist():
                    s = str(val).strip()
                    if s:
                        max_chars = max(max_chars, len(s))
                if max_chars > 0:
                    est_w = max(base_w, min(max_w, int(max_chars * 7.6) + 28))
            self.tree.column(col_id, width=est_w, minwidth=60, anchor=anchor, stretch=False)

    def _repair_isbns(self) -> None:
        if self._df_full.empty:
            return
        updated, stats = repair_isbn_in_dataframe(self._df_full, target_columns=["Primary_ID"])
        self._df_full = updated
        self._apply_filters()
        msg = self.tr.t("isbn_fix_report").format(
            fixed=stats["fixed"],
            ok=stats["already_ok"],
            invalid=stats["invalid"],
        )
        if not stats.get("stdnum_available", True):
            msg += f"\n{self.tr.t('isbn_fix_no_stdnum')}"
        self.lbl_detail_title.configure(text=f"{self.tr.t('jrn_detail_title')} — {msg}")
        messagebox.showinfo("ScienceExtreme", msg)

    def _check_against_nrs_cache(self) -> None:
        if self._df_full.empty:
            return
        roots: List[Path] = []
        if callable(self._get_output_dir):
            out_dir = self._get_output_dir()
            if out_dir:
                roots.append(Path(out_dir))
        roots.append(Path("outputs"))
        roots.append(Path.cwd())
        latest_nrs = find_latest_nrs_cache(roots)
        init_dir = str(latest_nrs.parent) if latest_nrs else (str(roots[0]) if roots and roots[0].exists() else "")
        path = filedialog.askopenfilename(
            initialdir=init_dir or None,
            initialfile=latest_nrs.name if latest_nrs else "nrs_cache.json",
            filetypes=[("NACID NRS Cache (nrs_cache.json)", "*.json"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            updated, stats = apply_nrs_cache_to_catalog(self._df_full, Path(path))
        except Exception as exc:
            messagebox.showerror("ScienceExtreme", f"{self.tr.t('jrn_nrs_check_err')}\n{exc}")
            return

        self._df_full = updated
        opts = extract_filter_options(updated)
        self._nrs_values = ["ALL"] + opts["nrs_statuses"]
        self._refresh_dropdown_values()
        self._apply_filters()
        msg = self.tr.t("jrn_nrs_check_report").format(
            active=stats["active"],
            inactive=stats["inactive"],
            not_in_nrs=stats["not_in_nrs"],
        )
        self.lbl_detail_title.configure(text=f"{self.tr.t('jrn_detail_title')} — {msg}")
        messagebox.showinfo("ScienceExtreme", msg)

    def _on_row_select(self, _event=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        rec = self._row_records.get(sel[0])
        if not rec:
            return
        self._selected_record = rec
        code, kind, _valid = extract_copyable_id(
            primary_id=rec.get("Primary_ID", ""),
            issn_all=rec.get("ISSN_All", ""),
        )
        self.btn_copy_issn.configure(state="normal" if code else "disabled")
        if kind == "ISBN":
            self.btn_copy_issn.configure(text=self.tr.t("jrn_btn_copy_isbn"))
        elif kind == "ISSN":
            self.btn_copy_issn.configure(text=self.tr.t("jrn_btn_copy_issn"))
        else:
            self.btn_copy_issn.configure(text=self.tr.t("jrn_btn_copy_id"))
        self.lbl_detail_title.configure(text=self.tr.t("jrn_detail_title"))
        self._render_selected_detail()

    def _render_selected_detail(self) -> None:
        if not self._selected_record:
            self.lbl_detail_body.configure(text=self.tr.t("jrn_detail_hint"))
            return
        r = self._selected_record
        t = self.tr.t
        display_id = str(r.get("ISSN_All") or r.get("Primary_ID") or "—")
        raw_id = str(r.get("Primary_ID_Raw") or "").strip()
        if raw_id and raw_id != str(r.get("Primary_ID") or "").strip():
            display_id = f"{display_id}  ({t('isbn_raw_label')}: {raw_id})"
        detail_txt = t("jrn_detail_template").format(
            venue=r.get("Venue_Sample_Name") or "—",
            publisher=r.get("Publisher_Sample") or "—",
            issn=display_id,
            areas=r.get("Research_Areas") or "—",
            mni_cnt=int(r.get("MNI_Recognized_Count") or 0),
            mni_ind=r.get("MNI_Indicators") or "—",
            index_claims=r.get("Index_Claims") or "—",
            nrs=r.get("In_NRS") or "NOT_CHECKED",
            nrs_title=r.get("NRS_Official_Title") or "—",
        )
        self.lbl_detail_body.configure(text=detail_txt)

    def _copy_selected_issn(self) -> None:
        if not self._selected_record:
            return
        code, _kind, is_valid = extract_copyable_id(
            primary_id=self._selected_record.get("Primary_ID", ""),
            issn_all=self._selected_record.get("ISSN_All", ""),
        )
        if not code:
            return
        self.clipboard_clear()
        self.clipboard_append(code)
        if not is_valid:
            status = self.tr.t("isbn_copied_invalid").format(code=code)
        else:
            status = f"{self.tr.t('cite_copied')} ({code})"
        self.lbl_detail_title.configure(text=f"{self.tr.t('jrn_detail_title')} — {status}")

    def _export_filtered(self) -> None:
        if self._df_filtered.empty:
            return
        out_path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            initialfile="Catalog_Venues_Filtered.xlsx",
            filetypes=[("Excel Workbook (.xlsx)", "*.xlsx"), ("CSV UTF-8-SIG (.csv)", "*.csv")],
        )
        if not out_path:
            return
        try:
            saved = export_filtered_catalog(self._df_filtered, Path(out_path))
            messagebox.showinfo("ScienceExtreme", f"{self.tr.t('jrn_export_ok')}\n{saved}")
        except Exception as exc:
            messagebox.showerror("ScienceExtreme", str(exc))

    def _update_source_label(self) -> None:
        if self._loaded_path:
            self.lbl_source.configure(text=self.tr.t("jrn_source_loaded").format(path=str(self._loaded_path)))
        else:
            self.lbl_source.configure(text=self.tr.t("jrn_source_none"))

    def _update_kpi_label(self) -> None:
        kpi = summarize_filtered_catalog(self._df_filtered)
        total_venues = len(self._df_full)
        self.lbl_kpi.configure(
            text=self.tr.t("jrn_kpi_summary").format(
                shown=kpi["venues_count"],
                total=total_venues,
                records=kpi["total_records"],
                mni=kpi["mni_venues_count"],
                valid_issn=kpi["valid_issn_venues"],
                nrs_yes=kpi["nrs_yes_count"],
            )
        )

    def refresh_texts(self) -> None:
        t = self.tr.t
        self.lbl_title.configure(text=t("jrn_title"))
        self.btn_load.configure(text=t("jrn_btn_load"))
        self.btn_latest.configure(text=t("jrn_btn_latest"))
        self.btn_export.configure(text=t("jrn_btn_export"))
        self.btn_fix_isbn.configure(text=t("isbn_btn_fix"))
        self.btn_check_nrs.configure(text=t("jrn_btn_check_nrs"))
        self.btn_reset.configure(text=t("jrn_btn_reset"))
        self.lbl_query.configure(text=t("jrn_lbl_query"))
        self.lbl_issn.configure(text=t("jrn_lbl_issn"))
        self.lbl_area.configure(text=t("jrn_lbl_area"))
        self.lbl_index.configure(text=t("jrn_lbl_index"))
        self.lbl_nrs.configure(text=t("jrn_lbl_nrs"))
        self.lbl_min_mni.configure(text=t("jrn_lbl_min_mni"))
        self.lbl_min_rec.configure(text=t("jrn_lbl_min_rec"))
        self.chk_valid_issn.configure(text=t("jrn_chk_valid_issn"))
        self.lbl_sort.configure(text=t("jrn_lbl_sort"))
        self.lbl_detail_title.configure(text=t("jrn_detail_title"))
        self.btn_copy_issn.configure(text=t("jrn_btn_copy_issn"))

        for col_id, lkey, _w, _a in TREE_COLUMNS:
            self.tree.heading(col_id, text=t(lkey))

        self._refresh_dropdown_values()
        self._update_source_label()
        self._update_kpi_label()
        if self._selected_record:
            self._render_selected_detail()
        elif self._df_filtered.empty:
            self.lbl_detail_body.configure(text=t("jrn_detail_empty"))
        else:
            self.lbl_detail_body.configure(text=t("jrn_detail_hint"))
