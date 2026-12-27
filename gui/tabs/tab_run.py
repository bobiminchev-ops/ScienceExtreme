"""Tab 5: Run controls (Start / Pause / Stop), Export settings, Live Telemetry Timer HUD & Console."""

import os
import subprocess
import sys
from pathlib import Path
from tkinter import filedialog
from typing import Any, Callable, Dict, List, Optional

import customtkinter as ctk

from gui.widgets import PlatformBadgeWidget, THEME_PALETTES


class RunTab(ctk.CTkFrame):
    MAX_CONSOLE_LINES = 2500

    def __init__(
        self,
        parent,
        translator,
        on_start: Callable[[], None],
        on_pause_toggle: Callable[[], None],
        on_stop: Callable[[], None],
        theme_name: str = "dark",
    ):
        self._theme_name = theme_name
        p = THEME_PALETTES.get(theme_name, THEME_PALETTES["dark"])
        super().__init__(parent, fg_color=p["panel_bg"])
        self.tr = translator
        self.on_start = on_start
        self.on_pause_toggle = on_pause_toggle
        self.on_stop = on_stop
        self.last_output_dir: Optional[Path] = None
        self._is_paused = False
        self._current_stage_key = "stage_idle"
        self._platform_id = "booking"
        self._console_line_count = 0
        self._build()

    def _build(self):
        p = THEME_PALETTES[self._theme_name]

        # Export format settings header + Active Platform transparent badge (top-right)
        self.top_hdr = ctk.CTkFrame(self, fg_color="transparent")
        self.top_hdr.pack(fill="x", padx=12, pady=(6, 4))
        self.lbl_export = ctk.CTkLabel(self.top_hdr, font=ctk.CTkFont(size=14, weight="bold"))
        self.lbl_export.pack(side="left", anchor="s", pady=(0, 4))
        self.platform_badge = PlatformBadgeWidget(
            self.top_hdr, platform_id=self._platform_id, theme_name=self._theme_name, width=170, height=48
        )
        self.platform_badge.pack(side="right", padx=(8, 0))

        self.exp_frame = ctk.CTkFrame(
            self,
            fg_color=p["card_bg"],
            border_width=1,
            border_color=p["card_border"],
        )
        self.exp_frame.pack(fill="x", padx=12, pady=(0, 8))

        self.var_xlsx = ctk.BooleanVar(value=True)
        self.chk_xlsx = ctk.CTkCheckBox(self.exp_frame, variable=self.var_xlsx)
        self.chk_xlsx.pack(anchor="w", padx=12, pady=(8, 3))

        self.var_csv = ctk.BooleanVar(value=True)
        self.chk_csv = ctk.CTkCheckBox(self.exp_frame, variable=self.var_csv)
        self.chk_csv.pack(anchor="w", padx=12, pady=(2, 6))

        dir_row = ctk.CTkFrame(self.exp_frame, fg_color="transparent")
        dir_row.pack(fill="x", padx=12, pady=(2, 4))
        self.lbl_outdir = ctk.CTkLabel(dir_row, width=185, anchor="w")
        self.lbl_outdir.pack(side="left")
        self.ent_outdir = ctk.CTkEntry(dir_row)
        self.ent_outdir.insert(0, str(Path("outputs").resolve()))
        self.ent_outdir.pack(side="left", fill="x", expand=True, padx=6)
        self.btn_browse_out = ctk.CTkButton(dir_row, width=92, command=self._browse_out)
        self.btn_browse_out.pack(side="left")

        res_row = ctk.CTkFrame(self.exp_frame, fg_color="transparent")
        res_row.pack(fill="x", padx=12, pady=(2, 8))
        self.lbl_resume = ctk.CTkLabel(res_row, width=185, anchor="w")
        self.lbl_resume.pack(side="left")
        self.ent_resume = ctk.CTkEntry(res_row)
        self.ent_resume.pack(side="left", fill="x", expand=True, padx=6)
        self.btn_browse_res = ctk.CTkButton(
            res_row,
            width=92,
            fg_color=p["btn_secondary"],
            hover_color=p["btn_secondary_hover"],
            command=self._browse_resume,
        )
        self.btn_browse_res.pack(side="left")

        # Action Buttons
        self.ctrl_row = ctk.CTkFrame(self, fg_color="transparent")
        self.ctrl_row.pack(fill="x", padx=12, pady=6)

        self.btn_start = ctk.CTkButton(
            self.ctrl_row,
            width=130,
            height=36,
            fg_color="#10B981",
            hover_color="#059669",
            text_color="#041A12",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self.on_start,
        )
        self.btn_start.pack(side="left", padx=(0, 8))

        self.btn_pause = ctk.CTkButton(
            self.ctrl_row,
            width=130,
            height=36,
            fg_color="#D97706",
            hover_color="#B45309",
            text_color="#FFFFFF",
            font=ctk.CTkFont(size=13, weight="bold"),
            state="disabled",
            command=self.on_pause_toggle,
        )
        self.btn_pause.pack(side="left", padx=(0, 8))

        self.btn_stop = ctk.CTkButton(
            self.ctrl_row,
            width=155,
            height=36,
            fg_color="#DC2626",
            hover_color="#B91C1C",
            text_color="#FFFFFF",
            font=ctk.CTkFont(size=13, weight="bold"),
            state="disabled",
            command=self.on_stop,
        )
        self.btn_stop.pack(side="left", padx=(0, 8))

        self.btn_open = ctk.CTkButton(
            self.ctrl_row,
            width=215,
            height=36,
            state="disabled",
            command=self._open_output_folder,
        )
        self.btn_open.pack(side="right")

        # Progress, Live Counters & Upright 7-Segment Timer HUD
        self.prog_frame = ctk.CTkFrame(
            self,
            fg_color=p["card_bg"],
            border_width=1,
            border_color=p["card_border"],
        )
        self.prog_frame.pack(fill="x", padx=12, pady=(4, 8))

        top_telemetry = ctk.CTkFrame(self.prog_frame, fg_color="transparent")
        top_telemetry.pack(fill="x", padx=12, pady=(8, 4))

        stats_col = ctk.CTkFrame(top_telemetry, fg_color="transparent")
        stats_col.pack(side="left", fill="both", expand=True)

        stats_row1 = ctk.CTkFrame(stats_col, fg_color="transparent")
        stats_row1.pack(fill="x", pady=(4, 6))

        self.lbl_stage = ctk.CTkLabel(stats_row1, text_color=p["stat_stage"], font=ctk.CTkFont(size=13, weight="bold"))
        self.lbl_stage.pack(side="left", padx=(0, 14))
        self.lbl_ok = ctk.CTkLabel(stats_row1, text_color=p["stat_ok"], font=ctk.CTkFont(size=12, weight="bold"))
        self.lbl_ok.pack(side="left", padx=(0, 12))
        self.lbl_partial = ctk.CTkLabel(stats_row1, text_color=p["stat_partial"], font=ctk.CTkFont(size=12, weight="bold"))
        self.lbl_partial.pack(side="left", padx=(0, 12))

        self.stats_row2 = ctk.CTkFrame(stats_col, fg_color="transparent")
        self.stats_row2.pack(fill="x", pady=(2, 4))

        self.lbl_geo = ctk.CTkLabel(self.stats_row2, text_color=p["stat_geo"], font=ctk.CTkFont(size=12, weight="bold"))
        self.lbl_geo.pack(side="left", padx=(0, 12))
        self.lbl_excluded = ctk.CTkLabel(self.stats_row2, text_color=p["stat_excluded"], font=ctk.CTkFont(size=12, weight="bold"))
        self.lbl_excluded.pack(side="left", padx=(0, 12))
        self.lbl_reviews = ctk.CTkLabel(self.stats_row2, text_color=p["stat_reviews"], font=ctk.CTkFont(size=12, weight="bold"))
        self.lbl_reviews.pack(side="left", padx=(0, 12))
        self.lbl_err = ctk.CTkLabel(self.stats_row2, text_color=p["stat_err"], font=ctk.CTkFont(size=12, weight="bold"))
        self.lbl_err.pack(side="left")

        self.progress_bar = ctk.CTkProgressBar(
            self.prog_frame,
            height=10,
            fg_color=p["progress_bg"],
            progress_color=p["progress_fg"],
        )
        self.progress_bar.pack(fill="x", padx=12, pady=(4, 10))
        self.progress_bar.set(0)

        # Live Console Terminal Log
        self.console = ctk.CTkTextbox(
            self,
            font=ctk.CTkFont(family="Consolas", size=12),
            fg_color=p["console_bg"],
            text_color=p["console_fg"],
            border_width=1,
            border_color=p["console_border"],
            state="disabled",
        )
        self.console.pack(fill="both", expand=True, padx=12, pady=(0, 10))

        self._stats = {"ok": 0, "partial": 0, "geo_flag": 0, "excluded": 0, "reviews": 0, "error": 0}
        self.refresh_texts()

    def apply_theme(self, theme_name: str) -> None:
        self._theme_name = theme_name
        p = THEME_PALETTES.get(theme_name, THEME_PALETTES["dark"])
        self.configure(fg_color=p["panel_bg"])
        self.exp_frame.configure(fg_color=p["card_bg"], border_color=p["card_border"])
        self.prog_frame.configure(fg_color=p["card_bg"], border_color=p["card_border"])
        self.btn_browse_res.configure(fg_color=p["btn_secondary"], hover_color=p["btn_secondary_hover"], text_color="#FFFFFF")
        self.btn_browse_out.configure(fg_color=p["btn_primary"], hover_color=p["btn_primary_hover"], text_color="#FFFFFF")
        self.btn_open.configure(fg_color=p["btn_primary"], hover_color=p["btn_primary_hover"], text_color="#FFFFFF")
        for ent in (self.ent_outdir, self.ent_resume):
            ent.configure(fg_color=p["input_bg"], border_color=p["input_border"], text_color=p["input_text"])
        for chk in (self.chk_xlsx, self.chk_csv):
            chk.configure(border_color=p["chk_border"], fg_color=p["chk_fg"], hover_color=p["chk_hover"], text_color=p["brand_text"])
        for lbl in (self.lbl_export, self.lbl_outdir, self.lbl_resume):
            lbl.configure(text_color=p["brand_text"])
        self.progress_bar.configure(fg_color=p["progress_bg"], progress_color=p["progress_fg"])
        self.console.configure(
            fg_color=p["console_bg"],
            text_color=p["console_fg"],
            border_color=p["console_border"],
        )
        self.lbl_stage.configure(text_color=p["stat_stage"])
        self.lbl_ok.configure(text_color=p["stat_ok"])
        self.lbl_partial.configure(text_color=p["stat_partial"])
        self.lbl_geo.configure(text_color=p["stat_geo"])
        self.lbl_excluded.configure(text_color=p["stat_excluded"])
        self.lbl_reviews.configure(text_color=p["stat_reviews"])
        self.lbl_err.configure(text_color=p["stat_err"])
        self.platform_badge.update_badge(self._platform_id, theme_name)

    def _browse_out(self):
        folder = filedialog.askdirectory()
        if folder:
            self.ent_outdir.delete(0, "end")
            self.ent_outdir.insert(0, folder)

    def _browse_resume(self):
        folder = filedialog.askdirectory()
        if folder:
            self.ent_resume.delete(0, "end")
            self.ent_resume.insert(0, folder)

    def _open_output_folder(self):
        target = self.last_output_dir or Path(self.ent_outdir.get().strip() or "outputs")
        if target.exists():
            if sys.platform.startswith("win"):
                os.startfile(str(target))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])

    def append_logs(self, messages: List[str]):
        """Batch-insert buffered log lines so Tkinter stays 100% responsive."""
        if not messages:
            return
        self.console.configure(state="normal")
        self.console.insert("end", "\n".join(messages) + "\n")
        self._console_line_count += len(messages)
        if self._console_line_count > self.MAX_CONSOLE_LINES:
            trim = self._console_line_count - self.MAX_CONSOLE_LINES
            self.console.delete("1.0", f"{trim + 1}.0")
            self._console_line_count = self.MAX_CONSOLE_LINES
        self.console.see("end")
        self.console.configure(state="disabled")

    def append_log(self, msg: str):
        self.append_logs([msg])

    def clear_log(self):
        self.console.configure(state="normal")
        self.console.delete("1.0", "end")
        self.console.configure(state="disabled")
        self._console_line_count = 0

    def set_running_state(self, running: bool):
        if running:
            self._is_paused = False
            self.btn_start.configure(state="disabled")
            self.btn_pause.configure(state="normal", text=self.tr.t("run_pause"))
            self.btn_stop.configure(state="normal")
            self.progress_bar.set(0)
        else:
            self._is_paused = False
            self.btn_start.configure(state="normal")
            self.btn_pause.configure(state="disabled", text=self.tr.t("run_pause"))
            self.btn_stop.configure(state="disabled")

    def set_paused_state(self, paused: bool):
        self._is_paused = paused
        self.btn_pause.configure(text=self.tr.t("run_resume") if paused else self.tr.t("run_pause"))

    def set_output_ready(self, session_dir: Optional[Path]):
        self.last_output_dir = session_dir
        if session_dir and session_dir.exists():
            self.btn_open.configure(state="normal")

    def update_progress(self, current: int, total: int, stage: str):
        self._current_stage_key = f"stage_{stage}"
        ratio = min(1.0, max(0.0, current / max(1, total)))
        if stage in ("done", "export") or ratio > 0:
            self.progress_bar.set(ratio)
        self.lbl_stage.configure(text=f"{self.tr.t('stat_stage')} {self.tr.t(self._current_stage_key)} ({current}/{total})")

    def update_fraction(self, fraction: float, stage: str):
        self._current_stage_key = f"stage_{stage}"
        self.progress_bar.set(min(1.0, max(0.0, float(fraction))))

    def update_stats(self, stats: Dict[str, int]):
        self._stats = dict(stats)
        self._render_stats()

    def set_platform(self, platform_id: str) -> None:
        self._platform_id = platform_id or "booking"
        is_api_only = self._platform_id in ("ntr_bulgaria", "eurostat_aviation", "eurostat_tourism", "eurostat_business", "nsi_bulgaria", "oecd_tourism", "eu_tourism_dashboard", "nacid_ras", "nacid_nrs")
        # Repack stats_row2 cleanly in exact left-to-right order
        for w in (self.lbl_geo, self.lbl_excluded, self.lbl_reviews, self.lbl_err):
            w.pack_forget()
        if not is_api_only:
            self.lbl_geo.pack(side="left", padx=(0, 12))
            self.lbl_excluded.pack(side="left", padx=(0, 12))
        self.lbl_reviews.pack(side="left", padx=(0, 12))
        self.lbl_err.pack(side="left")
        self.platform_badge.update_badge(self._platform_id, self._theme_name)
        self.refresh_texts()

    def _render_stats(self):
        t = self.tr.t
        if self._platform_id == "ntr_bulgaria":
            rev_lbl = t("stat_ntr_dossiers")
        elif self._platform_id == "nacid_ras":
            rev_lbl = t("stat_ras_publications")
        elif self._platform_id == "nacid_nrs":
            rev_lbl = t("stat_nrs_editions")
        elif self._platform_id in ("eurostat_aviation", "eurostat_tourism", "eurostat_business", "nsi_bulgaria", "oecd_tourism", "eu_tourism_dashboard"):
            rev_lbl = t("stat_eu_observations")
        else:
            rev_lbl = t("stat_reviews")
        self.lbl_ok.configure(text=f"{t('stat_ok')} {self._stats.get('ok', 0)}")
        self.lbl_partial.configure(text=f"{t('stat_partial')} {self._stats.get('partial', 0)}")
        self.lbl_geo.configure(text=f"{t('stat_geo')} {self._stats.get('geo_flag', 0)}")
        self.lbl_excluded.configure(text=f"{t('stat_excluded')} {self._stats.get('excluded', 0)}")
        self.lbl_reviews.configure(text=f"{rev_lbl} {self._stats.get('reviews', 0)}")
        self.lbl_err.configure(text=f"{t('stat_err')} {self._stats.get('error', 0)}")

    def refresh_texts(self):
        t = self.tr.t
        self.lbl_export.configure(text=t("run_export_title"))
        if self._platform_id == "ntr_bulgaria":
            self.chk_xlsx.configure(text=t("run_xlsx_chk_ntr"))
            self.chk_csv.configure(text=t("run_csv_chk_ntr"))
        elif self._platform_id == "eurostat_aviation":
            self.chk_xlsx.configure(text=t("run_xlsx_chk_eu"))
            self.chk_csv.configure(text=t("run_csv_chk_eu"))
        elif self._platform_id == "eurostat_tourism":
            self.chk_xlsx.configure(text=t("run_xlsx_chk_et"))
            self.chk_csv.configure(text=t("run_csv_chk_et"))
        elif self._platform_id == "eurostat_business":
            self.chk_xlsx.configure(text=t("run_xlsx_chk_eb"))
            self.chk_csv.configure(text=t("run_csv_chk_eb"))
        elif self._platform_id == "nsi_bulgaria":
            self.chk_xlsx.configure(text=t("run_xlsx_chk_nsi"))
            self.chk_csv.configure(text=t("run_csv_chk_nsi"))
        elif self._platform_id == "oecd_tourism":
            self.chk_xlsx.configure(text=t("run_xlsx_chk_oecd"))
            self.chk_csv.configure(text=t("run_csv_chk_oecd"))
        elif self._platform_id == "eu_tourism_dashboard":
            self.chk_xlsx.configure(text=t("run_xlsx_chk_eutd"))
            self.chk_csv.configure(text=t("run_csv_chk_eutd"))
        elif self._platform_id == "nacid_ras":
            self.chk_xlsx.configure(text=t("run_xlsx_chk_ras"))
            self.chk_csv.configure(text=t("run_csv_chk_ras"))
        elif self._platform_id == "nacid_nrs":
            self.chk_xlsx.configure(text=t("run_xlsx_chk_nrs"))
            self.chk_csv.configure(text=t("run_csv_chk_nrs"))
        else:
            self.chk_xlsx.configure(text=t("run_xlsx_chk"))
            self.chk_csv.configure(text=t("run_csv_chk"))
        self.lbl_outdir.configure(text=t("run_out_dir"))
        self.btn_browse_out.configure(text=t("run_browse"))
        self.lbl_resume.configure(text=t("run_resume_dir"))
        self.btn_browse_res.configure(text=t("run_browse"))
        self.btn_start.configure(text=t("run_start"))
        self.btn_pause.configure(text=t("run_resume") if self._is_paused else t("run_pause"))
        self.btn_stop.configure(text=t("run_stop"))
        self.btn_open.configure(text=t("run_open_folder"))
        self.lbl_stage.configure(text=f"{t('stat_stage')} {t(self._current_stage_key)}")
        self._render_stats()

    def get_config(self) -> Dict[str, Any]:
        return {
            "export_xlsx": self.var_xlsx.get(),
            "export_csv": self.var_csv.get(),
            "base_dir": self.ent_outdir.get().strip() or "outputs",
            "resume_dir": self.ent_resume.get().strip() or None,
        }
