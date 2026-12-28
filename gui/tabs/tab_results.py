"""Tab 7: Universal Interactive Results Explorer for all 11 ScienceExtreme platforms."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Dict, List, Optional

import customtkinter as ctk
import pandas as pd

from core.isbn_utils import detect_isbn_columns, repair_isbn_in_dataframe
from core.results_explorer import (
    compute_column_widths,
    discover_session_tables,
    export_filtered_dataframe,
    extract_row_actions,
    filter_and_sort_dataframe,
    find_latest_session_dir,
    get_unique_filter_values,
    load_table,
    pick_filter_columns,
    select_display_columns,
    slice_page,
    summarize_table_kpi,
)
from gui.widgets import PlatformBadgeWidget, THEME_PALETTES


class ResultsExplorerTab(ctk.CTkFrame):
    """Lightweight paginated results viewer supporting all 11 ScienceExtreme platforms."""

    PAGE_SIZE = 200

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
        self._platform_id = "booking"

        self._tables: List[Dict[str, Any]] = []
        self._table_label_to_entry: Dict[str, Dict[str, Any]] = {}
        self._active_table_label: str = ""
        self._loaded_source: Optional[Path] = None
        self._loaded_platform_id: Optional[str] = None
        self._pending_sessions: Dict[str, Path] = {}

        self._df_full: pd.DataFrame = pd.DataFrame()
        self._df_filtered: pd.DataFrame = pd.DataFrame()
        self._display_cols: List[str] = []
        self._filter1_col: Optional[str] = None
        self._filter2_col: Optional[str] = None
        self._sort_col: Optional[str] = None
        self._sort_asc: bool = True
        self._current_page: int = 1
        self._total_pages: int = 1
        self._filter_after_id: Optional[str] = None

        self._row_records: Dict[str, Dict[str, Any]] = {}
        self._selected_record: Optional[Dict[str, Any]] = None
        self._selected_actions: Dict[str, Any] = {}
        self._tree_style_name = f"SEResults{id(self)}.Treeview"

        self._build()
        self.apply_theme(self._theme_name)
        self.refresh_texts()

    def _build(self) -> None:
        p = THEME_PALETTES[self._theme_name]

        # Header + Active Platform Badge
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.pack(fill="x", padx=12, pady=(6, 4))

        hdr_left = ctk.CTkFrame(hdr, fg_color="transparent")
        hdr_left.pack(side="left", fill="x", expand=True)
        self.lbl_title = ctk.CTkLabel(hdr_left, font=ctk.CTkFont(size=14, weight="bold"), anchor="w")
        self.lbl_title.pack(anchor="w")
        self.lbl_source = ctk.CTkLabel(hdr_left, text_color=p["sub_text"], font=ctk.CTkFont(size=11), anchor="w")
        self.lbl_source.pack(anchor="w")

        self.platform_badge = PlatformBadgeWidget(
            hdr, platform_id=self._platform_id, theme_name=self._theme_name, width=170, height=48
        )
        self.platform_badge.pack(side="right", padx=(10, 0))

        # Action toolbar
        act = ctk.CTkFrame(self, fg_color="transparent")
        act.pack(fill="x", padx=12, pady=(0, 6))

        self.btn_load = ctk.CTkButton(act, width=180, command=self._browse_file)
        self.btn_load.pack(side="left", padx=(0, 6))

        self.btn_latest = ctk.CTkButton(
            act,
            width=140,
            fg_color="#0F766E",
            hover_color="#115E59",
            text_color="#FFFFFF",
            command=self.load_latest_session,
        )
        self.btn_latest.pack(side="left", padx=(0, 8))

        self.lbl_table = ctk.CTkLabel(act, anchor="w")
        self.lbl_table.pack(side="left", padx=(0, 4))
        self.cmb_table = ctk.CTkOptionMenu(act, values=["—"], width=220, command=self._on_table_selected)
        self.cmb_table.pack(side="left", padx=(0, 8))

        self.btn_fix_isbn = ctk.CTkButton(
            act,
            width=145,
            fg_color="#B45309",
            hover_color="#92400E",
            text_color="#FFFFFF",
            state="disabled",
            command=self._repair_isbns,
        )
        self.btn_fix_isbn.pack(side="left", padx=(0, 6))

        self.btn_export = ctk.CTkButton(act, width=175, state="disabled", command=self._export_filtered)
        self.btn_export.pack(side="left", padx=(0, 6))

        self.btn_reset = ctk.CTkButton(
            act,
            width=120,
            fg_color=p["btn_secondary"],
            hover_color=p["btn_secondary_hover"],
            command=self._reset_filters,
        )
        self.btn_reset.pack(side="right")

        # Filter card
        self.filter_card = ctk.CTkFrame(
            self, fg_color=p["card_bg"], border_width=1, border_color=p["card_border"]
        )
        self.filter_card.pack(fill="x", padx=12, pady=(0, 6))

        r1 = ctk.CTkFrame(self.filter_card, fg_color="transparent")
        r1.pack(fill="x", padx=10, pady=(8, 4))

        self.lbl_query = ctk.CTkLabel(r1, anchor="w")
        self.lbl_query.pack(side="left", padx=(0, 6))
        self.ent_query = ctk.CTkEntry(r1, width=240)
        self.ent_query.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.ent_query.bind("<KeyRelease>", self._schedule_filter, add="+")

        self.lbl_f1 = ctk.CTkLabel(r1, text="—:", anchor="w")
        self.lbl_f1.pack(side="left", padx=(0, 5))
        self.cmb_f1 = ctk.CTkOptionMenu(
            r1, values=["ALL"], width=155, command=lambda _v: self._apply_filters(reset_page=True)
        )
        self.cmb_f1.pack(side="left", padx=(0, 12))

        self.lbl_f2 = ctk.CTkLabel(r1, text="—:", anchor="w")
        self.lbl_f2.pack(side="left", padx=(0, 5))
        self.cmb_f2 = ctk.CTkOptionMenu(
            r1, values=["ALL"], width=145, command=lambda _v: self._apply_filters(reset_page=True)
        )
        self.cmb_f2.pack(side="left")

        r2 = ctk.CTkFrame(self.filter_card, fg_color="transparent")
        r2.pack(fill="x", padx=10, pady=(4, 8))

        self.lbl_sort = ctk.CTkLabel(r2, anchor="w")
        self.lbl_sort.pack(side="left", padx=(0, 6))
        self.cmb_sort = ctk.CTkOptionMenu(r2, values=["—"], width=190, command=self._on_sort_selected)
        self.cmb_sort.pack(side="left", padx=(0, 6))
        self.btn_sort_dir = ctk.CTkButton(r2, text="↓", width=36, command=self._toggle_sort_dir)
        self.btn_sort_dir.pack(side="left")

        # Pagination controls on the right of Row 2
        pag = ctk.CTkFrame(r2, fg_color="transparent")
        pag.pack(side="right")
        self.btn_first = ctk.CTkButton(pag, text="|<", width=34, height=26, command=lambda: self._go_page(1))
        self.btn_first.pack(side="left", padx=2)
        self.btn_prev = ctk.CTkButton(
            pag, text="<", width=34, height=26, command=lambda: self._go_page(self._current_page - 1)
        )
        self.btn_prev.pack(side="left", padx=2)
        self.lbl_page = ctk.CTkLabel(pag, text="1 / 1", width=95, anchor="center", font=ctk.CTkFont(size=12, weight="bold"))
        self.lbl_page.pack(side="left", padx=4)
        self.btn_next = ctk.CTkButton(
            pag, text=">", width=34, height=26, command=lambda: self._go_page(self._current_page + 1)
        )
        self.btn_next.pack(side="left", padx=2)
        self.btn_last = ctk.CTkButton(
            pag, text=">|", width=34, height=26, command=lambda: self._go_page(self._total_pages)
        )
        self.btn_last.pack(side="left", padx=2)

        # KPI strip
        self.lbl_kpi = ctk.CTkLabel(
            self, font=ctk.CTkFont(size=12, weight="bold"), anchor="w", text_color=p["stat_geo"]
        )
        self.lbl_kpi.pack(fill="x", padx=14, pady=(0, 4))

        # Treeview table container
        self.table_card = ctk.CTkFrame(
            self, fg_color=p["card_bg"], border_width=1, border_color=p["card_border"]
        )
        self.table_card.pack(fill="both", expand=True, padx=12, pady=(0, 6))

        self._tree_inner = tk.Frame(self.table_card, bg=p["input_bg"], bd=0, highlightthickness=0)
        self._tree_inner.pack(fill="both", expand=True, padx=4, pady=4)

        self.tree = ttk.Treeview(
            self._tree_inner,
            columns=(),
            show="headings",
            selectmode="browse",
            style=self._tree_style_name,
        )
        self._vsb = ttk.Scrollbar(self._tree_inner, orient="vertical", command=self.tree.yview)
        self._hsb = ttk.Scrollbar(self._tree_inner, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=self._vsb.set, xscrollcommand=self._hsb.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        self._vsb.grid(row=0, column=1, sticky="ns")
        self._hsb.grid(row=1, column=0, sticky="ew")
        self._tree_inner.grid_rowconfigure(0, weight=1)
        self._tree_inner.grid_columnconfigure(0, weight=1)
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

        self.btn_copy_row = ctk.CTkButton(
            det_top, width=115, height=24, font=ctk.CTkFont(size=11), state="disabled", command=self._copy_selected_row
        )
        self.btn_copy_row.pack(side="right", padx=(6, 0))

        self.btn_copy_gps = ctk.CTkButton(
            det_top, width=110, height=24, font=ctk.CTkFont(size=11), state="disabled", command=self._copy_selected_gps
        )
        self.btn_copy_gps.pack(side="right", padx=(6, 0))

        self.btn_copy_url = ctk.CTkButton(
            det_top, width=110, height=24, font=ctk.CTkFont(size=11), state="disabled", command=self._copy_selected_url
        )
        self.btn_copy_url.pack(side="right", padx=(6, 0))

        self.btn_copy_id = ctk.CTkButton(
            det_top, width=145, height=24, font=ctk.CTkFont(size=11), state="disabled", command=self._copy_selected_id
        )
        self.btn_copy_id.pack(side="right", padx=(6, 0))

        self.txt_detail = ctk.CTkTextbox(
            self.detail_card,
            height=78,
            font=ctk.CTkFont(size=11),
            fg_color=p["input_bg"],
            text_color=p["input_text"],
            border_width=0,
            state="disabled",
            wrap="word",
        )
        self.txt_detail.pack(fill="x", padx=10, pady=(2, 8))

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
        self.lbl_page.configure(text_color=p["brand_text"])
        self.txt_detail.configure(fg_color=p["input_bg"], text_color=p["input_text"])

        for card in (self.filter_card, self.table_card, self.detail_card):
            card.configure(fg_color=p["card_bg"], border_color=p["card_border"])
        self.ent_query.configure(fg_color=p["input_bg"], border_color=p["input_border"], text_color=p["input_text"])
        for cmb in (self.cmb_table, self.cmb_f1, self.cmb_f2, self.cmb_sort):
            cmb.configure(fg_color=p["opt_bg"], button_color=p["opt_btn"], button_hover_color=p["opt_hover"], text_color=p["input_text"])
        for lbl in (self.lbl_table, self.lbl_query, self.lbl_f1, self.lbl_f2, self.lbl_sort):
            lbl.configure(text_color=p["brand_text"])
        for btn in (
            self.btn_load, self.btn_export, self.btn_sort_dir,
            self.btn_first, self.btn_prev, self.btn_next, self.btn_last,
            self.btn_copy_id, self.btn_copy_url, self.btn_copy_gps, self.btn_copy_row,
        ):
            btn.configure(fg_color=p["btn_primary"], hover_color=p["btn_primary_hover"], text_color="#FFFFFF")
        self.btn_reset.configure(fg_color=p["btn_secondary"], hover_color=p["btn_secondary_hover"], text_color="#FFFFFF")
        self._update_isbn_button_state()

        self._tree_inner.configure(bg=p["input_bg"])
        self._configure_tree_style(self._theme_name)
        self.platform_badge.update_badge(self._platform_id, self._theme_name)

    def _clear_loaded_view(self) -> None:
        """Reset table, filters, and memory when switching to another platform."""
        if self._filter_after_id is not None:
            try:
                self.after_cancel(self._filter_after_id)
            except Exception:
                pass
            self._filter_after_id = None

        self._tables = []
        self._table_label_to_entry = {}
        self._active_table_label = ""
        self._loaded_source = None
        self._loaded_platform_id = None
        self._df_full = pd.DataFrame()
        self._df_filtered = pd.DataFrame()
        self._display_cols = []
        self._filter1_col = None
        self._filter2_col = None
        self._sort_col = None
        self._sort_asc = True
        self._current_page = 1
        self._total_pages = 1
        self._row_records.clear()
        self._selected_record = None
        self._selected_actions = {}

        all_lbl = self.tr.t("jrn_opt_all")
        self.cmb_table.configure(values=["—"])
        self.cmb_table.set("—")
        self.ent_query.delete(0, "end")
        self.lbl_f1.configure(text="—:")
        self.cmb_f1.configure(values=[all_lbl], state="disabled")
        self.cmb_f1.set(all_lbl)
        self.lbl_f2.configure(text="—:")
        self.cmb_f2.configure(values=[all_lbl], state="disabled")
        self.cmb_f2.set(all_lbl)
        self.cmb_sort.configure(values=["—"])
        self.cmb_sort.set("—")
        self.btn_sort_dir.configure(text="↓")
        self.btn_export.configure(state="disabled")
        self._update_isbn_button_state()

        self.tree.delete(*self.tree.get_children())
        self.tree.configure(columns=())
        self.lbl_page.configure(text="1 / 1")
        for btn in (
            self.btn_first, self.btn_prev, self.btn_next, self.btn_last,
            self.btn_copy_id, self.btn_copy_url, self.btn_copy_gps, self.btn_copy_row,
        ):
            btn.configure(state="disabled")

        self.lbl_detail_title.configure(text=self.tr.t("res_detail_title"))
        self._set_detail_text(self.tr.t("res_detail_empty"))
        self._update_source_label()
        self._update_kpi_label()

    def set_platform(self, platform_id: str) -> None:
        new_id = platform_id or "booking"
        changed = new_id != self._platform_id
        self._platform_id = new_id
        self.platform_badge.update_badge(self._platform_id, self._theme_name)
        if changed and self._loaded_platform_id is not None and self._loaded_platform_id != self._platform_id:
            self._clear_loaded_view()
        if changed and self._platform_id in self._pending_sessions:
            try:
                if self.winfo_ismapped():
                    self.on_tab_activated()
            except Exception:
                pass

    def mark_session_completed(self, platform_id: str, session_dir: Optional[Path]) -> None:
        """Store completed session path per platform for zero-overhead lazy loading."""
        pid = platform_id or self._platform_id
        if session_dir:
            self._pending_sessions[pid] = Path(session_dir)

    def on_tab_activated(self) -> None:
        """Called when the user switches to this tab; loads pending finished session for active platform."""
        pending = self._pending_sessions.pop(self._platform_id, None)
        if pending is not None and pending.exists():
            self.load_source(pending, silent=True)

    def _browse_file(self) -> None:
        path = filedialog.askopenfilename(
            filetypes=[
                ("ScienceExtreme Datasets (.csv, .xlsx)", "*.csv *.xlsx"),
                ("CSV files", "*.csv"),
                ("Excel workbooks", "*.xlsx"),
                ("All files", "*.*"),
            ]
        )
        if path:
            self.load_source(Path(path), silent=False)

    def load_latest_session(self, silent: bool = False) -> bool:
        roots: List[Path] = []
        if callable(self._get_output_dir):
            out_dir = self._get_output_dir()
            if out_dir:
                roots.append(Path(out_dir))
        roots.append(Path("outputs"))
        roots.append(Path.cwd())
        found = find_latest_session_dir(self._platform_id, roots)
        if found is None:
            if not silent:
                messagebox.showinfo("ScienceExtreme", self.tr.t("res_no_latest"))
            return False
        return self.load_source(found, silent=silent)

    def load_source(self, source_path: Path, silent: bool = False) -> bool:
        tables = discover_session_tables(source_path)
        if not tables:
            if not silent:
                messagebox.showerror("ScienceExtreme", f"{self.tr.t('res_load_err')}\n{source_path}")
            return False

        self._loaded_source = Path(source_path)
        self._loaded_platform_id = self._platform_id
        self._tables = tables
        self._table_label_to_entry = {entry["label"]: entry for entry in tables}
        labels = [entry["label"] for entry in tables]
        self.cmb_table.configure(values=labels)
        self.cmb_table.set(labels[0])
        self._active_table_label = labels[0]
        return self._load_active_table(silent=silent)

    def _on_table_selected(self, label: str) -> None:
        self._active_table_label = label
        self._load_active_table(silent=False)

    def _load_active_table(self, silent: bool = False) -> bool:
        entry = self._table_label_to_entry.get(self._active_table_label)
        if not entry:
            return False
        try:
            df = load_table(entry)
        except Exception as exc:
            if not silent:
                messagebox.showerror("ScienceExtreme", f"{self.tr.t('res_load_err')}\n{exc}")
            return False

        self._df_full = df
        self._display_cols = select_display_columns(df, self._platform_id, self._active_table_label)
        self._filter1_col, self._filter2_col = pick_filter_columns(df)
        self._sort_col = self._display_cols[0] if self._display_cols else None
        self._sort_asc = True
        self._current_page = 1

        self._rebuild_tree_columns()
        self._refresh_filter_controls()
        self._update_isbn_button_state()
        self._update_source_label()
        self._apply_filters(reset_page=True)
        return True

    def _on_shift_mousewheel(self, event) -> str:
        delta = getattr(event, "delta", 0)
        if delta:
            step = -3 if delta > 0 else 3
            self.tree.xview_scroll(step, "units")
        return "break"

    def _rebuild_tree_columns(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self.tree.configure(columns=self._display_cols)
        widths = compute_column_widths(self._df_full, self._display_cols, min_width=95, max_width=300)
        for col in self._display_cols:
            w = widths.get(col, 130)
            self.tree.column(col, width=w, minwidth=70, anchor="w", stretch=False)
            self.tree.heading(col, text=col, command=lambda c=col: self._on_column_click(c))

    def _refresh_filter_controls(self) -> None:
        all_lbl = self.tr.t("jrn_opt_all")

        if self._filter1_col:
            vals1 = [all_lbl] + get_unique_filter_values(self._df_full, self._filter1_col)
            self.lbl_f1.configure(text=f"{self._filter1_col}:")
            self.cmb_f1.configure(values=vals1, state="normal")
            self.cmb_f1.set(all_lbl)
        else:
            self.lbl_f1.configure(text="—:")
            self.cmb_f1.configure(values=[all_lbl], state="disabled")
            self.cmb_f1.set(all_lbl)

        if self._filter2_col:
            vals2 = [all_lbl] + get_unique_filter_values(self._df_full, self._filter2_col)
            self.lbl_f2.configure(text=f"{self._filter2_col}:")
            self.cmb_f2.configure(values=vals2, state="normal")
            self.cmb_f2.set(all_lbl)
        else:
            self.lbl_f2.configure(text="—:")
            self.cmb_f2.configure(values=[all_lbl], state="disabled")
            self.cmb_f2.set(all_lbl)

        sort_cols = list(self._df_full.columns) if not self._df_full.empty else ["—"]
        self.cmb_sort.configure(values=sort_cols)
        if self._sort_col and self._sort_col in sort_cols:
            self.cmb_sort.set(self._sort_col)
        else:
            self.cmb_sort.set(sort_cols[0])
        self.btn_sort_dir.configure(text="↑" if self._sort_asc else "↓")

    def _update_isbn_button_state(self) -> None:
        p = THEME_PALETTES[self._theme_name]
        has_isbn = bool(detect_isbn_columns(self._df_full))
        if has_isbn:
            self.btn_fix_isbn.configure(
                state="normal",
                fg_color="#B45309",
                hover_color="#92400E",
                text_color="#FFFFFF",
            )
        else:
            self.btn_fix_isbn.configure(
                state="disabled",
                fg_color=p["btn_secondary"],
                hover_color=p["btn_secondary_hover"],
                text_color=p["sub_text"],
            )

    def _repair_isbns(self) -> None:
        if self._df_full.empty:
            return
        updated, stats = repair_isbn_in_dataframe(self._df_full)
        self._df_full = updated
        new_cols = select_display_columns(self._df_full, self._platform_id, self._active_table_label)
        if new_cols != self._display_cols:
            self._display_cols = new_cols
            self._rebuild_tree_columns()
            sort_cols = list(self._df_full.columns)
            self.cmb_sort.configure(values=sort_cols)
        self._apply_filters(reset_page=False)
        msg = self.tr.t("isbn_fix_report").format(
            fixed=stats["fixed"],
            ok=stats["already_ok"],
            invalid=stats["invalid"],
        )
        if not stats.get("stdnum_available", True):
            msg += f"\n{self.tr.t('isbn_fix_no_stdnum')}"
        self.lbl_detail_title.configure(text=f"{self.tr.t('res_detail_title')} — {msg}")
        messagebox.showinfo("ScienceExtreme", msg)

    def _schedule_filter(self, _event=None) -> None:
        if self._filter_after_id is not None:
            try:
                self.after_cancel(self._filter_after_id)
            except Exception:
                pass
        self._filter_after_id = self.after(220, lambda: self._apply_filters(reset_page=True))

    def _on_sort_selected(self, col: str) -> None:
        if col and col in self._df_full.columns:
            self._sort_col = col
            self._apply_filters(reset_page=True)

    def _toggle_sort_dir(self) -> None:
        self._sort_asc = not self._sort_asc
        self.btn_sort_dir.configure(text="↑" if self._sort_asc else "↓")
        self._apply_filters(reset_page=True)

    def _on_column_click(self, col: str) -> None:
        if self._sort_col == col:
            self._sort_asc = not self._sort_asc
        else:
            self._sort_col = col
            self._sort_asc = True
        self.btn_sort_dir.configure(text="↑" if self._sort_asc else "↓")
        if col in self._df_full.columns:
            self.cmb_sort.set(col)
        self._apply_filters(reset_page=True)

    def _reset_filters(self) -> None:
        all_lbl = self.tr.t("jrn_opt_all")
        self.ent_query.delete(0, "end")
        self.cmb_f1.set(all_lbl)
        self.cmb_f2.set(all_lbl)
        self._apply_filters(reset_page=True)

    def _get_dropdown_val(self, cmb: ctk.CTkOptionMenu) -> str:
        val = (cmb.get() or "").strip()
        if not val or val in (self.tr.t("jrn_opt_all"), "ALL", "Всички", "All", "—"):
            return ""
        return val

    def _apply_filters(self, reset_page: bool = True) -> None:
        self._filter_after_id = None
        if self._df_full.empty:
            self._df_filtered = pd.DataFrame()
            self._current_page = 1
            self._total_pages = 1
            self._render_current_page()
            self._update_kpi_label()
            self.btn_export.configure(state="disabled")
            return

        self._df_filtered = filter_and_sort_dataframe(
            self._df_full,
            query=self.ent_query.get(),
            filter1_col=self._filter1_col,
            filter1_val=self._get_dropdown_val(self.cmb_f1),
            filter2_col=self._filter2_col,
            filter2_val=self._get_dropdown_val(self.cmb_f2),
            sort_by=self._sort_col,
            ascending=self._sort_asc,
        )
        if reset_page:
            self._current_page = 1
        self.btn_export.configure(state="normal" if not self._df_filtered.empty else "disabled")
        self._render_current_page()
        self._update_kpi_label()

    def _go_page(self, page: int) -> None:
        target = max(1, min(page, self._total_pages))
        if target != self._current_page:
            self._current_page = target
            self._render_current_page()

    def _render_current_page(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self._row_records.clear()
        self._selected_record = None
        self._selected_actions = {}
        for btn in (self.btn_copy_id, self.btn_copy_url, self.btn_copy_gps, self.btn_copy_row):
            btn.configure(state="disabled")

        page_df, cur_page, total_pages = slice_page(self._df_filtered, self._current_page, self.PAGE_SIZE)
        self._current_page = cur_page
        self._total_pages = total_pages
        self.lbl_page.configure(text=f"{cur_page} / {total_pages}")

        prev_state = "normal" if cur_page > 1 else "disabled"
        next_state = "normal" if cur_page < total_pages else "disabled"
        self.btn_first.configure(state=prev_state)
        self.btn_prev.configure(state=prev_state)
        self.btn_next.configure(state=next_state)
        self.btn_last.configure(state=next_state)

        if page_df.empty:
            self._set_detail_text(self.tr.t("res_detail_empty"))
            return

        for idx, rec in enumerate(page_df.to_dict(orient="records")):
            iid = f"p_{idx}"
            self._row_records[iid] = rec
            vals = []
            for col in self._display_cols:
                v = rec.get(col, "")
                if v is None or (isinstance(v, float) and pd.isna(v)):
                    vals.append("")
                else:
                    s = str(v).replace("\n", " ").strip()
                    vals.append(s[:140] + "…" if len(s) > 140 else s)
            self.tree.insert("", "end", iid=iid, values=vals)

        self._set_detail_text(self.tr.t("res_detail_hint"))

    def _set_detail_text(self, text: str) -> None:
        self.txt_detail.configure(state="normal")
        self.txt_detail.delete("1.0", "end")
        self.txt_detail.insert("1.0", text)
        self.txt_detail.configure(state="disabled")

    def _on_row_select(self, _event=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        rec = self._row_records.get(sel[0])
        if not rec:
            return
        self._selected_record = rec
        actions = extract_row_actions(rec)
        self._selected_actions = actions

        self.btn_copy_row.configure(state="normal")
        self.btn_copy_url.configure(state="normal" if actions["url"] else "disabled")
        self.btn_copy_gps.configure(state="normal" if actions["gps"] else "disabled")
        self.btn_copy_id.configure(state="normal" if actions["id_code"] else "disabled")

        if actions["id_kind"] == "ISBN":
            self.btn_copy_id.configure(text=self.tr.t("jrn_btn_copy_isbn"))
        elif actions["id_kind"] == "ISSN":
            self.btn_copy_id.configure(text=self.tr.t("jrn_btn_copy_issn"))
        else:
            self.btn_copy_id.configure(text=self.tr.t("res_btn_copy_id"))

        self.lbl_detail_title.configure(text=self.tr.t("res_detail_title"))
        lines: List[str] = []
        for k, v in rec.items():
            if v is None or (isinstance(v, float) and pd.isna(v)):
                continue
            s = str(v).strip()
            if s:
                lines.append(f"{k}: {s}")
        self._set_detail_text("  |  ".join(lines[:6]) + ("\n" + "\n".join(lines[6:]) if len(lines) > 6 else ""))

    def _copy_to_clipboard(self, text: str, note: Optional[str] = None) -> None:
        if not text:
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        msg = note or f"{self.tr.t('cite_copied')} ({text[:60]})"
        self.lbl_detail_title.configure(text=f"{self.tr.t('res_detail_title')} — {msg}")

    def _copy_selected_id(self) -> None:
        code = self._selected_actions.get("id_code", "")
        if not code:
            return
        if not self._selected_actions.get("id_valid", True):
            note = self.tr.t("isbn_copied_invalid").format(code=code)
            self._copy_to_clipboard(code, note=note)
        else:
            self._copy_to_clipboard(code)

    def _copy_selected_url(self) -> None:
        self._copy_to_clipboard(self._selected_actions.get("url", ""))

    def _copy_selected_gps(self) -> None:
        self._copy_to_clipboard(self._selected_actions.get("gps", ""))

    def _copy_selected_row(self) -> None:
        if not self._selected_record:
            return
        tsv = "\t".join(
            "" if (v is None or (isinstance(v, float) and pd.isna(v))) else str(v).replace("\n", " ")
            for v in self._selected_record.values()
        )
        self._copy_to_clipboard(tsv, note=self.tr.t("cite_copied"))

    def _export_filtered(self) -> None:
        if self._df_filtered.empty:
            return
        safe_name = (self._active_table_label or "Results").replace(" :: ", "_").replace(" ", "_")
        out_path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            initialfile=f"{safe_name}_Filtered.xlsx",
            filetypes=[("Excel Workbook (.xlsx)", "*.xlsx"), ("CSV UTF-8-SIG (.csv)", "*.csv")],
        )
        if not out_path:
            return
        try:
            saved = export_filtered_dataframe(self._df_filtered, Path(out_path))
            messagebox.showinfo("ScienceExtreme", f"{self.tr.t('jrn_export_ok')}\n{saved}")
        except Exception as exc:
            messagebox.showerror("ScienceExtreme", str(exc))

    def _update_source_label(self) -> None:
        if self._loaded_source:
            self.lbl_source.configure(text=self.tr.t("res_source_loaded").format(path=str(self._loaded_source)))
        else:
            self.lbl_source.configure(text=self.tr.t("res_source_none"))

    def _update_kpi_label(self) -> None:
        txt = summarize_table_kpi(
            self._df_filtered,
            total_rows=len(self._df_full),
            platform_id=self._platform_id,
            table_label=self._active_table_label,
            lang=self.tr.lang,
        )
        self.lbl_kpi.configure(text=txt)

    def refresh_texts(self) -> None:
        t = self.tr.t
        self.lbl_title.configure(text=t("res_title"))
        self.btn_load.configure(text=t("res_btn_load"))
        self.btn_latest.configure(text=t("jrn_btn_latest"))
        self.lbl_table.configure(text=t("res_lbl_table"))
        self.btn_fix_isbn.configure(text=t("isbn_btn_fix"))
        self.btn_export.configure(text=t("jrn_btn_export"))
        self.btn_reset.configure(text=t("jrn_btn_reset"))
        self.lbl_query.configure(text=t("jrn_lbl_query"))
        self.lbl_sort.configure(text=t("jrn_lbl_sort"))
        self.lbl_detail_title.configure(text=t("res_detail_title"))
        self.btn_copy_id.configure(text=t("res_btn_copy_id"))
        self.btn_copy_url.configure(text=t("res_btn_copy_url"))
        self.btn_copy_gps.configure(text=t("res_btn_copy_gps"))
        self.btn_copy_row.configure(text=t("res_btn_copy_row"))
        self._update_source_label()
        self._update_kpi_label()
        if not self._selected_record:
            self._set_detail_text(t("res_detail_empty") if self._df_filtered.empty else t("res_detail_hint"))
