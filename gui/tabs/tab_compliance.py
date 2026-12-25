"""Tab 4: Scientific Protocol, GDPR, Anonymization, and Network Controls."""

from typing import Any, Dict
import customtkinter as ctk
from core.engine import ScienceExtremeEngine


class ComplianceTab(ctk.CTkScrollableFrame):
    def __init__(self, parent, translator):
        super().__init__(parent)
        self.tr = translator
        self._platform = "booking"
        self._profile_choices = {"booking": False, "google_maps": True}
        self._build()

    def _build(self):
        # Privacy & Anonymization
        self.lbl_priv = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.lbl_priv.pack(anchor="w", padx=12, pady=(10, 4))

        priv_frame = ctk.CTkFrame(self)
        priv_frame.pack(fill="x", padx=12, pady=(0, 10))

        self.var_gdpr = ctk.BooleanVar(value=True)
        self.chk_gdpr = ctk.CTkCheckBox(priv_frame, variable=self.var_gdpr, state="disabled")
        self.chk_gdpr.pack(anchor="w", padx=12, pady=(8, 4))

        self.var_anon = ctk.BooleanVar(value=False)
        self.chk_anon = ctk.CTkCheckBox(priv_frame, variable=self.var_anon)
        self.chk_anon.pack(anchor="w", padx=12, pady=4)

        pref_row = ctk.CTkFrame(priv_frame, fg_color="transparent")
        pref_row.pack(fill="x", padx=36, pady=(2, 10))
        self.lbl_prefix = ctk.CTkLabel(pref_row)
        self.lbl_prefix.pack(side="left", padx=(0, 8))
        self.ent_prefix = ctk.CTkEntry(pref_row, width=120)
        self.ent_prefix.insert(0, "OBJ_")
        self.ent_prefix.pack(side="left")

        # Audit controls
        audit_hdr = ctk.CTkFrame(self, fg_color="transparent")
        audit_hdr.pack(fill="x", padx=12, pady=(6, 4))

        self.lbl_audit = ctk.CTkLabel(audit_hdr, font=ctk.CTkFont(size=14, weight="bold"))
        self.lbl_audit.pack(side="left")

        self.btn_audit_none = ctk.CTkButton(
            audit_hdr,
            width=68,
            height=24,
            font=ctk.CTkFont(size=11),
            fg_color="#555555",
            hover_color="#444444",
            command=lambda: self._set_audit_controls(False),
        )
        self.btn_audit_none.pack(side="right", padx=(4, 0))

        self.btn_audit_all = ctk.CTkButton(
            audit_hdr,
            width=68,
            height=24,
            font=ctk.CTkFont(size=11),
            command=lambda: self._set_audit_controls(True),
        )
        self.btn_audit_all.pack(side="right")

        audit_frame = ctk.CTkFrame(self)
        audit_frame.pack(fill="x", padx=12, pady=(0, 10))

        self.var_geo = ctk.BooleanVar(value=True)
        self.chk_geo = ctk.CTkCheckBox(audit_frame, variable=self.var_geo)
        self.chk_geo.pack(anchor="w", padx=12, pady=(8, 4))

        self.var_retry = ctk.BooleanVar(value=True)
        self.chk_retry = ctk.CTkCheckBox(audit_frame, variable=self.var_retry)
        self.chk_retry.pack(anchor="w", padx=12, pady=4)

        self.var_gt = ctk.BooleanVar(value=True)
        self.chk_gt = ctk.CTkCheckBox(audit_frame, variable=self.var_gt)
        self.chk_gt.pack(anchor="w", padx=12, pady=(4, 10))

        # Network & Legal
        self.lbl_net = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.lbl_net.pack(anchor="w", padx=12, pady=(6, 4))

        net_frame = ctk.CTkFrame(self)
        net_frame.pack(fill="x", padx=12, pady=(0, 12))

        j_row = ctk.CTkFrame(net_frame, fg_color="transparent")
        j_row.pack(fill="x", padx=12, pady=(8, 4))
        self.lbl_jmin = ctk.CTkLabel(j_row)
        self.lbl_jmin.pack(side="left", padx=(0, 6))
        self.ent_jmin = ctk.CTkEntry(j_row, width=70)
        self.ent_jmin.insert(0, "2.5")
        self.ent_jmin.pack(side="left", padx=(0, 20))

        self.lbl_jmax = ctk.CTkLabel(j_row)
        self.lbl_jmax.pack(side="left", padx=(0, 6))
        self.ent_jmax = ctk.CTkEntry(j_row, width=70)
        self.ent_jmax.insert(0, "5.5")
        self.ent_jmax.pack(side="left")

        self.var_headless = ctk.BooleanVar(value=False)
        self.chk_headless = ctk.CTkCheckBox(net_frame, variable=self.var_headless)
        self.chk_headless.pack(anchor="w", padx=12, pady=6)

        self.var_persistent_profile = ctk.BooleanVar(value=False)
        self.chk_persistent_profile = ctk.CTkCheckBox(net_frame, variable=self.var_persistent_profile)
        self.chk_persistent_profile.pack(anchor="w", padx=12, pady=(4, 4))

        prof_row = ctk.CTkFrame(net_frame, fg_color="transparent")
        prof_row.pack(fill="x", padx=36, pady=(0, 6))
        self.btn_open_profile = ctk.CTkButton(
            prof_row,
            width=260,
            fg_color="#1F6AA5",
            hover_color="#144870",
            command=self._on_open_profile,
        )
        self.btn_open_profile.pack(side="left")
        self.lbl_profile_status = ctk.CTkLabel(prof_row, text="", text_color="#0F766E", font=ctk.CTkFont(size=12))
        self.lbl_profile_status.pack(side="left", padx=(10, 0))

        self.lbl_proxy = ctk.CTkLabel(net_frame)
        self.lbl_proxy.pack(anchor="w", padx=12, pady=(4, 2))
        self.ent_proxy = ctk.CTkEntry(net_frame, width=380)
        self.ent_proxy.pack(anchor="w", padx=12, pady=(0, 8))

        self.var_tdm = ctk.BooleanVar(value=True)
        self.chk_tdm = ctk.CTkCheckBox(net_frame, variable=self.var_tdm, font=ctk.CTkFont(weight="bold"))
        self.chk_tdm.pack(anchor="w", padx=12, pady=(4, 10))

        self.refresh_texts()

    def refresh_texts(self):
        t = self.tr.t
        self.lbl_priv.configure(text=t("comp_privacy_title"))
        self.chk_gdpr.configure(text=t("comp_gdpr_chk"))
        self.chk_anon.configure(text=t("comp_anon_chk"))
        self.lbl_prefix.configure(text=t("comp_anon_prefix"))
        self.lbl_audit.configure(text=t("comp_audit_title"))
        self.btn_audit_all.configure(text=t("grp_select_all"))
        self.btn_audit_none.configure(text=t("grp_select_none"))
        self.chk_geo.configure(text=t("comp_geo_chk"))
        self.chk_retry.configure(text=t("comp_retry_chk"))
        self.chk_gt.configure(text=t("comp_gt_chk"))
        self.lbl_net.configure(text=t("comp_net_title"))
        self.lbl_jmin.configure(text=t("comp_jitter_min"))
        self.lbl_jmax.configure(text=t("comp_jitter_max"))
        self.chk_headless.configure(text=t("comp_headless_chk"))
        self.chk_persistent_profile.configure(text=t("google_profile_chk" if self._platform == "google_maps" else "comp_persistent_profile_chk"))
        self.btn_open_profile.configure(text=t("comp_open_profile_btn"))
        self.lbl_proxy.configure(text=t("comp_proxy_label"))
        self.chk_tdm.configure(text=t("comp_tdm_chk"))

    def _set_audit_controls(self, enabled: bool):
        self.var_geo.set(enabled)
        self.var_retry.set(enabled)
        self.var_gt.set(enabled)

    def set_platform(self, platform):
        if platform != self._platform:
            self._profile_choices[self._platform] = self.var_persistent_profile.get()
            self._platform = platform
            self.var_persistent_profile.set(self._profile_choices.get(platform, False))
        self.refresh_texts()

    def _on_open_profile(self):
        try:
            if self._platform == "google_maps":
                ScienceExtremeEngine.open_google_profile_for_login()
                self.var_persistent_profile.set(True)
            else:
                ScienceExtremeEngine.open_profile_for_login()
            self.lbl_profile_status.configure(
                text=self.tr.t("comp_profile_opened_msg"),
                text_color="#0F766E",
            )
        except Exception as exc:
            self.lbl_profile_status.configure(
                text=f"{self.tr.t('comp_profile_err_msg')} ({exc})",
                text_color="#B91C1C",
            )

    def get_config(self) -> Dict[str, Any]:
        try:
            jmin = float(self.ent_jmin.get().strip().replace(",", "."))
        except ValueError:
            jmin = 2.5
        try:
            jmax = float(self.ent_jmax.get().strip().replace(",", "."))
        except ValueError:
            jmax = 5.5

        return {
            "anonymize": self.var_anon.get(),
            "anon_prefix": self.ent_prefix.get().strip() or "OBJ_",
            "geo_audit": self.var_geo.get(),
            "auto_retry": self.var_retry.get(),
            "include_ground_truth": self.var_gt.get(),
            "jitter_min": max(0.5, jmin),
            "jitter_max": max(jmin, jmax),
            "headless": self.var_headless.get(),
            "use_persistent_profile": self.var_persistent_profile.get(),
            "proxy_server": self.ent_proxy.get().strip(),
            "tdm_confirmed": self.var_tdm.get(),
        }
