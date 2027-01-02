"""Main CustomTkinter application window for ScienceExtreme v2.0.0 (Mission Control UI)."""

import asyncio
import ctypes
import queue
import sys
import threading
import tkinter as tk
from tkinter import messagebox
from typing import Any, List, Optional, Tuple

import customtkinter as ctk

from connectors.registry import list_connectors
from core.engine import ScienceExtremeEngine
from core.geo_scope import expand_destinations_for_scope, parse_allowlist_text
from gui.cite_dialog import CiteDialog
from gui.clipboard_utils import enable_clipboard_for_app
from gui.i18n import Translator
from gui.tabs.tab_classifiers import ClassifiersTab
from gui.tabs.tab_compliance import ComplianceTab
from gui.tabs.tab_fields import FieldsTab
from gui.tabs.tab_journals import JournalsTab
from gui.tabs.tab_results import ResultsExplorerTab
from gui.tabs.tab_run import RunTab
from gui.tabs.tab_scope import API_ONLY_PLATFORMS, ScopeTab
from gui.widgets import (
    GTBMSidebar,
    THEME_PALETTES,
    apply_theme_to_tab,
    enable_tab_mousewheel_scrolling,
    resolve_asset_path,
)


class ScienceExtremeApp(ctk.CTk):
    def __init__(self, initial_lang: str = "bg", initial_theme: str = "dark"):
        super().__init__()
        self.theme_name = initial_theme if initial_theme in THEME_PALETTES else "dark"
        ctk.set_appearance_mode(THEME_PALETTES[self.theme_name]["ctk_mode"])
        ctk.set_default_color_theme("blue")

        self.tr = Translator(initial_lang)
        self.connectors_map = list_connectors()
        self.connector_id = "booking"
        self.engine: Optional[ScienceExtremeEngine] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._paused = False
        self._ui_queue: "queue.Queue[Tuple[Any, ...]]" = queue.Queue()
        self._drain_after_id: Optional[str] = None

        self.geometry("1220x760")
        self.minsize(1060, 660)

        self._build_layout()
        enable_clipboard_for_app(self, self.tr)
        enable_tab_mousewheel_scrolling(
            self,
            [self.tab_scope, self.tab_fields, self.tab_classifiers, self.tab_compliance],
        )
        self._apply_theme(self.theme_name)
        self._apply_translations()
        self._sync_google_controls()
        self._icon_photo = None
        self._apply_window_icon()
        # Re-apply after 260ms so CustomTkinter's built-in 200ms default icon call on Windows does not overwrite it
        self.after(260, self._apply_window_icon)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._schedule_queue_drain()

    def _apply_window_icon(self):
        ico_path = resolve_asset_path("gtbm_icon.ico")
        if sys.platform.startswith("win") and ico_path is not None:
            try:
                self.iconbitmap(default=str(ico_path))
            except Exception:
                try:
                    self.wm_iconbitmap(str(ico_path))
                except Exception:
                    pass
        png_path = resolve_asset_path("gtbm_logo.png")
        if png_path is not None:
            try:
                if self._icon_photo is None:
                    self._icon_photo = tk.PhotoImage(file=str(png_path))
                self.iconphoto(True, self._icon_photo)
            except Exception:
                pass

    def _build_layout(self):
        # Left Mission Control Sidebar: GTBM LABS Logo + Activity-Linked Matrix
        self.sidebar = GTBMSidebar(self, theme_name=self.theme_name, width=204)
        self.sidebar.pack(side="left", fill="y")

        # Right Workspace: Top Bar + 5 Tabs
        self.workspace = ctk.CTkFrame(self, corner_radius=0)
        self.workspace.pack(side="left", fill="both", expand=True)

        self._build_top_bar(self.workspace)
        self._build_tabs(self.workspace)

    def _build_top_bar(self, parent):
        self.top_bar = ctk.CTkFrame(parent, height=62, corner_radius=0)
        self.top_bar.pack(fill="x", side="top")

        # Pack right toolbar FIRST so controls (Platform, Cite, Theme, EN/BG) are NEVER clipped
        right = ctk.CTkFrame(self.top_bar, fg_color="transparent")
        right.pack(side="right", padx=(6, 12), pady=10)

        self.lbl_plat = ctk.CTkLabel(right, font=ctk.CTkFont(size=12, weight="bold"))
        self.lbl_plat.pack(side="left", padx=(0, 5))

        plat_names = list(self.connectors_map.values())
        self.cmb_platform = ctk.CTkOptionMenu(
            right,
            values=plat_names,
            width=195,
            command=self._on_platform_change,
        )
        self.cmb_platform.set(self.connectors_map[self.connector_id])
        self.cmb_platform.pack(side="left", padx=(0, 6))

        self.btn_cite = ctk.CTkButton(right, width=106, command=self._open_cite)
        self.btn_cite.pack(side="left", padx=(0, 6))

        self.btn_theme = ctk.CTkButton(
            right,
            width=92,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._toggle_theme,
        )
        self.btn_theme.pack(side="left", padx=(0, 6))

        self.btn_lang = ctk.CTkButton(
            right,
            width=44,
            font=ctk.CTkFont(weight="bold"),
            command=self._toggle_language,
        )
        self.btn_lang.pack(side="left")

        left = ctk.CTkFrame(self.top_bar, fg_color="transparent")
        left.pack(side="left", fill="x", expand=True, padx=(14, 6), pady=8)

        self.lbl_brand = ctk.CTkLabel(
            left,
            text="ScienceExtreme v2.1.0",
            font=ctk.CTkFont(size=19, weight="bold"),
        )
        self.lbl_brand.pack(anchor="w")
        self.lbl_sub = ctk.CTkLabel(left, font=ctk.CTkFont(size=11), anchor="w")
        self.lbl_sub.pack(anchor="w")

    def _build_tabs(self, parent):
        self.tabview = ctk.CTkTabview(parent, command=self._on_tab_changed)
        self.tabview.pack(fill="both", expand=True, padx=14, pady=(8, 12))

        self._tab_keys = [
            "tab_scope", "tab_fields", "tab_classifiers",
            "tab_compliance", "tab_run", "tab_journals", "tab_results",
        ]
        self._tab_names = [self.tr.t(k) for k in self._tab_keys]
        for name in self._tab_names:
            self.tabview.add(name)

        self.tab_scope = ScopeTab(self.tabview.tab(self._tab_names[0]), self.tr)
        self.tab_scope.pack(fill="both", expand=True)

        self.tab_fields = FieldsTab(self.tabview.tab(self._tab_names[1]), self.tr)
        self.tab_fields.pack(fill="both", expand=True)

        self.tab_classifiers = ClassifiersTab(self.tabview.tab(self._tab_names[2]), self.tr)
        self.tab_classifiers.pack(fill="both", expand=True)

        self.tab_compliance = ComplianceTab(self.tabview.tab(self._tab_names[3]), self.tr)
        self.tab_compliance.pack(fill="both", expand=True)

        self.tab_run = RunTab(
            self.tabview.tab(self._tab_names[4]),
            self.tr,
            on_start=self._start_session,
            on_pause_toggle=self._toggle_pause,
            on_stop=self._stop_session,
            theme_name=self.theme_name,
        )
        self.tab_run.pack(fill="both", expand=True)

        self.tab_journals = JournalsTab(
            self.tabview.tab(self._tab_names[5]),
            self.tr,
            get_output_dir=lambda: self.tab_run.ent_outdir.get().strip(),
            theme_name=self.theme_name,
        )
        self.tab_journals.pack(fill="both", expand=True)

        self.tab_results = ResultsExplorerTab(
            self.tabview.tab(self._tab_names[6]),
            self.tr,
            get_output_dir=lambda: self.tab_run.ent_outdir.get().strip(),
            theme_name=self.theme_name,
        )
        self.tab_results.pack(fill="both", expand=True)

        self.google_login_row = ctk.CTkFrame(self.tab_run, fg_color="transparent")
        self.google_login_button = ctk.CTkButton(
            self.google_login_row,
            width=220,
            command=self._open_google_login,
        )
        self.google_login_button.pack(side="left", padx=(0, 8))
        self.google_profile_checkbox = ctk.CTkCheckBox(
            self.google_login_row,
            variable=self.tab_compliance.var_persistent_profile,
        )
        self.google_profile_checkbox.pack(side="left")

    def _on_tab_changed(self):
        if len(self._tab_names) > 6 and self.tabview.get() == self._tab_names[6]:
            self.tab_results.on_tab_activated()

    def _toggle_theme(self):
        new_theme = "light" if self.theme_name == "dark" else "dark"
        self._apply_theme(new_theme)
        self._update_theme_button_text()

    def _apply_theme(self, theme_name: str):
        self.theme_name = theme_name if theme_name in THEME_PALETTES else "dark"
        p = THEME_PALETTES[self.theme_name]
        ctk.set_appearance_mode(p["ctk_mode"])

        self.configure(fg_color=p["app_bg"])
        self.workspace.configure(fg_color=p["app_bg"])
        self.top_bar.configure(fg_color=p["topbar_bg"])
        self.lbl_brand.configure(text_color=p["brand_text"])
        self.lbl_sub.configure(text_color=p["sub_text"])
        self.lbl_plat.configure(text_color=p["sub_text"])
        self.btn_cite.configure(
            fg_color=p["btn_secondary"],
            hover_color=p["btn_secondary_hover"],
            text_color="#FFFFFF",
        )
        self.btn_theme.configure(
            fg_color=p["btn_theme"],
            hover_color=p["btn_theme_hover"],
            text_color=p["brand_text"],
        )
        self.tabview.configure(
            fg_color=p["tab_bg"],
            segmented_button_fg_color=p["tab_seg_bg"],
            segmented_button_selected_color=p["accent"],
            segmented_button_selected_hover_color=p["accent_hover"],
            segmented_button_unselected_color=p["tab_unselected"],
            segmented_button_unselected_hover_color=p["tab_unselected_hover"],
            text_color=p["brand_text"],
        )
        self.cmb_platform.configure(
            fg_color=p["opt_bg"],
            button_color=p["opt_btn"],
            button_hover_color=p["opt_hover"],
            text_color=p["input_text"],
        )
        self.btn_lang.configure(
            fg_color=p["btn_primary"],
            hover_color=p["btn_primary_hover"],
            text_color="#FFFFFF",
        )
        self.sidebar.apply_theme(self.theme_name)
        for tab_w in (self.tab_scope, self.tab_fields, self.tab_classifiers, self.tab_compliance):
            apply_theme_to_tab(tab_w, self.theme_name)
        self.tab_scope.set_theme(self.theme_name)
        self.tab_run.apply_theme(self.theme_name)
        self.tab_journals.apply_theme(self.theme_name)
        self.tab_results.apply_theme(self.theme_name)

    def _update_theme_button_text(self):
        key = "theme_to_light" if self.theme_name == "dark" else "theme_to_dark"
        self.btn_theme.configure(text=self.tr.t(key))

    def _sync_platform_tabs(self):
        """Show only tabs relevant to the active platform (Used Journals tab is shown for NACID RAS & NRS)."""
        is_api_only = self.connector_id in API_ONLY_PLATFORMS
        is_nacid = self.connector_id in ("nacid_ras", "nacid_nrs")
        if is_nacid:
            hidden_indices = {1, 2, 3}
        elif is_api_only:
            hidden_indices = {1, 2, 3, 5}
        else:
            hidden_indices = {5}
        buttons_dict = getattr(getattr(self.tabview, "_segmented_button", None), "_buttons_dict", {})
        for idx, tab_name in enumerate(self._tab_names):
            btn = buttons_dict.get(tab_name)
            if btn is None:
                continue
            if idx in hidden_indices:
                btn.grid_remove()
            else:
                btn.grid()
        current_active = self.tabview.get()
        if current_active in self._tab_names and self._tab_names.index(current_active) in hidden_indices:
            self.tabview.set(self._tab_names[0])

    def _sync_google_controls(self):
        self.tab_scope.set_platform(self.connector_id)
        apply_theme_to_tab(self.tab_scope, self.theme_name)
        self.tab_compliance.set_platform(self.connector_id)
        self.tab_run.set_platform(self.connector_id)
        self.tab_journals.set_platform(self.connector_id)
        self.tab_results.set_platform(self.connector_id)
        self._sync_platform_tabs()
        if self.connector_id == "google_maps":
            self.google_login_row.pack(fill="x", padx=12, pady=(0, 4), before=self.tab_run.ctrl_row)
        else:
            self.google_login_row.pack_forget()

    def _open_google_login(self):
        if self._worker_thread and self._worker_thread.is_alive():
            return
        try:
            ScienceExtremeEngine.open_google_profile_for_login()
            self.tab_compliance.var_persistent_profile.set(True)
            messagebox.showinfo("ScienceExtreme", self.tr.t("comp_profile_opened_msg"))
        except Exception as exc:
            messagebox.showerror("ScienceExtreme", str(exc))

    def _on_platform_change(self, display_name: str):
        for cid, name in self.connectors_map.items():
            if name == display_name:
                self.connector_id = cid
                self._sync_google_controls()
                break

    def _open_cite(self):
        CiteDialog(self, self.tr)

    def _toggle_language(self):
        self.tr.toggle()
        self._apply_translations()

    def _apply_translations(self):
        t = self.tr.t
        self.title(t("app_title"))
        self.lbl_sub.configure(text=t("subtitle"))
        self.lbl_plat.configure(text=t("platform_label"))
        self.btn_cite.configure(text=t("cite_btn"))
        self.btn_lang.configure(text=t("lang_switch"))
        self._update_theme_button_text()

        new_names = [t(k) for k in self._tab_keys]
        if new_names != self._tab_names:
            current_active = self.tabview.get()
            active_idx = self._tab_names.index(current_active) if current_active in self._tab_names else 0
            for old_name, new_name in zip(self._tab_names, new_names):
                self.tabview.rename(old_name, new_name)
            self._tab_names = new_names
            self.tabview.set(self._tab_names[active_idx])
        self._sync_platform_tabs()

        self.tab_scope.refresh_texts()
        self.tab_fields.refresh_texts()
        self.tab_classifiers.refresh_texts()
        self.tab_compliance.refresh_texts()
        self.tab_run.refresh_texts()
        self.tab_journals.refresh_texts()
        self.tab_results.refresh_texts()
        self.sidebar.set_hud_labels(
            {
                "idle": t("hud_standby"),
                "running": t("hud_live"),
                "paused": t("hud_paused"),
                "done": t("hud_done"),
            }
        )
        self.google_login_button.configure(text=t("google_login_btn"))
        self.google_profile_checkbox.configure(text=t("google_profile_chk"))

    def _schedule_queue_drain(self):
        self._drain_ui_queue()
        self._drain_after_id = self.after(80, self._schedule_queue_drain)

    def _drain_ui_queue(self):
        """Process background worker updates in responsive batches on the Tk main thread."""
        logs: List[str] = []
        latest_progress: Optional[Tuple[int, int, str]] = None
        latest_fraction: Optional[Tuple[float, str]] = None
        latest_stats: Optional[dict] = None
        done_payload: Optional[Tuple[Any, Optional[str]]] = None

        for _ in range(120):
            try:
                item = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            kind = item[0]
            if kind == "log":
                logs.append(item[1])
            elif kind == "progress":
                latest_progress = (item[1], item[2], item[3])
            elif kind == "fraction":
                latest_fraction = (item[1], item[2])
            elif kind == "stats":
                latest_stats = item[1]
            elif kind == "done":
                done_payload = (item[1], item[2])

        if logs:
            self.tab_run.append_logs(logs)
        if latest_progress is not None:
            self.tab_run.update_progress(*latest_progress)
        if latest_fraction is not None:
            self.tab_run.update_fraction(*latest_fraction)
        if latest_stats is not None:
            self.tab_run.update_stats(latest_stats)
        if done_payload is not None:
            self._on_session_complete(done_payload[0], done_payload[1])

    def _start_session(self):
        scope_cfg = self.tab_scope.get_config()
        ntr_cfg_pre = self.tab_scope.get_ntr_config() if self.connector_id == "ntr_bulgaria" else {}
        ntr_has_direct_filter = bool(ntr_cfg_pre.get("keyword") or ntr_cfg_pre.get("settlement"))
        if (
            not scope_cfg["destinations"]
            and self.connector_id not in ("nacid_ras", "nacid_nrs")
            and not ntr_has_direct_filter
        ):
            messagebox.showwarning("ScienceExtreme", self.tr.t("msg_no_dest"))
            return

        direct_urls = [
            (d.get("url") or "").lower()
            for d in scope_cfg["destinations"]
            if d.get("is_direct_url") and d.get("url")
        ]
        if direct_urls and len(direct_urls) == len(scope_cfg["destinations"]):
            if all(("google." in u and ("/maps" in u or "/travel/hotels" in u)) or "goo.gl" in u for u in direct_urls):
                if self.connector_id != "google_maps" and "google_maps" in self.connectors_map:
                    self.connector_id = "google_maps"
                    self.cmb_platform.set(self.connectors_map["google_maps"])
            elif all("booking.com" in u for u in direct_urls):
                if self.connector_id != "booking" and "booking" in self.connectors_map:
                    self.connector_id = "booking"
                    self.cmb_platform.set(self.connectors_map["booking"])

        self._sync_google_controls()
        comp_cfg = self.tab_compliance.get_config()
        if self.connector_id == "google_maps" and comp_cfg["use_persistent_profile"]:
            if not messagebox.askyesno("ScienceExtreme", self.tr.t("google_start_confirm")):
                return
        if self.connector_id not in API_ONLY_PLATFORMS and not comp_cfg["tdm_confirmed"]:
            messagebox.showwarning("ScienceExtreme", self.tr.t("msg_no_tdm"))
            return

        run_cfg = self.tab_run.get_config()
        if not run_cfg["export_xlsx"] and not run_cfg["export_csv"]:
            messagebox.showwarning("ScienceExtreme", self.tr.t("msg_no_format"))
            return

        only_direct_or_named = all(d.get("is_direct_url") or d.get("is_property_search") for d in scope_cfg["destinations"])
        if self.connector_id not in API_ONLY_PLATFORMS and not only_direct_or_named and scope_cfg["filters"].get("geo_scope_mode") == "country":
            planned = expand_destinations_for_scope(
                destinations=scope_cfg["destinations"],
                geo_scope_mode="country",
                manual_allowlist=parse_allowlist_text(scope_cfg["filters"].get("geo_allowlist_text", "")),
                auto_split_subqueries=bool(scope_cfg["filters"].get("auto_split_subqueries", True)),
            )
            confirm_msg = self.tr.t("msg_extreme_body").format(
                queries=len(planned),
                pages=scope_cfg["filters"].get("max_pages", 2),
                jmin=comp_cfg.get("jitter_min", 2.5),
                jmax=comp_cfg.get("jitter_max", 5.5),
            )
            if not messagebox.askyesno(self.tr.t("msg_extreme_title"), confirm_msg):
                return

        ras_cfg = self.tab_scope.get_nacid_ras_config()
        if (
            self.connector_id == "nacid_ras"
            and not ras_cfg.get("reprocess_only")
            and (int(ras_cfg.get("max_profiles") or 0) == 0 or int(ras_cfg.get("max_profiles") or 0) > 25)
        ):
            area_names = ", ".join(d.get("name", "") for d in scope_cfg["destinations"]) or "6 default areas (config/nacid_areas.json)"
            hab_lbl = "Yes" if ras_cfg.get("habilitated_only", True) else "No"
            if self.tr.lang == "bg":
                hab_lbl = "Да" if ras_cfg.get("habilitated_only", True) else "Не"
            ras_msg = self.tr.t("msg_ras_live_body").format(areas=area_names, hab=hab_lbl)
            if not messagebox.askyesno(self.tr.t("msg_ras_live_title"), ras_msg):
                return

        full_config = {
            "destinations": scope_cfg["destinations"],
            "filters": scope_cfg["filters"],
            "eurostat": self.tab_scope.get_eurostat_config(),
            "eurostat_tourism": self.tab_scope.get_eurostat_tourism_config(),
            "eurostat_business": self.tab_scope.get_eurostat_business_config(),
            "ntr": self.tab_scope.get_ntr_config(),
            "nsi": self.tab_scope.get_nsi_config(),
            "oecd_tourism": self.tab_scope.get_oecd_tourism_config(),
            "eu_tourism_dashboard": self.tab_scope.get_eu_tourism_dashboard_config(),
            "nacid_ras": ras_cfg,
            "nacid_nrs": self.tab_scope.get_nacid_nrs_config(),
            "selected_fields": self.tab_fields.get_selected_fields(),
            "review_extreme": self.tab_fields.get_review_config(),
            "classifiers": self.tab_classifiers.get_config(),
            "compliance": comp_cfg,
            "output": {
                **run_cfg,
                "ui_language": self.tr.lang,
            },
        }

        self.tab_run.clear_log()
        self.tab_run.set_running_state(True)
        self.tab_run.update_stats({"ok": 0, "partial": 0, "geo_flag": 0, "excluded": 0, "reviews": 0, "error": 0})
        self.sidebar.start_session()
        self._paused = False

        q = self._ui_queue
        self.engine = ScienceExtremeEngine(
            connector_id=self.connector_id,
            log_callback=lambda m: q.put(("log", m)),
            progress_callback=lambda c, tot, st: q.put(("progress", c, tot, st)),
            stats_callback=lambda st: q.put(("stats", st)),
            fraction_callback=lambda frac, st: q.put(("fraction", frac, st)),
        )

        def worker():
            try:
                exported = asyncio.run(self.engine.run_session(full_config))
                session_dir = exported.get("session_dir")
                q.put(("done", session_dir, None))
            except Exception as exc:
                q.put(("done", None, str(exc)))

        self._worker_thread = threading.Thread(target=worker, daemon=True)
        self._worker_thread.start()

    def _toggle_pause(self):
        if not self.engine:
            return
        self._paused = not self._paused
        if self._paused:
            self.engine.request_pause()
            self.sidebar.pause_session()
        else:
            self.engine.request_resume()
            self.sidebar.resume_session()
        self.tab_run.set_paused_state(self._paused)

    def _stop_session(self):
        if self.engine:
            self.engine.request_stop()

    def _on_session_complete(self, session_dir, error_msg: Optional[str]):
        self.tab_run.set_running_state(False)
        self.sidebar.finish_session()
        if error_msg:
            self.tab_run.append_log(f"[ERROR] {error_msg}")
            messagebox.showerror("ScienceExtreme", error_msg)
        else:
            self.tab_run.set_output_ready(session_dir)
            if self.connector_id == "nacid_ras" and session_dir:
                self.tab_journals.load_catalog_path(session_dir, silent=True)
            if session_dir:
                self.tab_results.mark_session_completed(self.connector_id, session_dir)
                if len(self._tab_names) > 6 and self.tabview.get() == self._tab_names[6]:
                    self.tab_results.on_tab_activated()
            messagebox.showinfo(
                self.tr.t("msg_done_title"),
                f"{self.tr.t('msg_done_body')}{session_dir}",
            )

    def _on_close(self):
        if self._drain_after_id is not None:
            try:
                self.after_cancel(self._drain_after_id)
            except Exception:
                pass
        self.sidebar.reset_session()
        if self.engine:
            self.engine.request_stop()
        self.destroy()


def launch():
    if sys.platform.startswith("win"):
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("GTBMLabs.ScienceExtreme.2.1.0")
        except Exception:
            pass
    app = ScienceExtremeApp(initial_lang="bg", initial_theme="dark")
    app.mainloop()
