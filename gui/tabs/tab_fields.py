"""Tab 2: Track 1 (Supply-Side variables) + Track 2 (ReviewExtreme Demand-Side reviews)."""

from typing import Any, Dict, List
import customtkinter as ctk


FIELD_GROUPS = [
    ("grp_profile", [
        ("Property_Name", True),
        ("Property_Type", True),
        ("Star_Category", True),
        ("Location_Area", True),
        ("Distance_Center_km", True),
    ]),
    ("grp_metrics", [
        ("Overall_Rating_Raw", True),
        ("Review_Count", True),
        ("ADR_EUR", True),
    ]),
    ("grp_subscores", [
        ("Score_Staff", True),
        ("Score_Cleanliness", True),
        ("Score_Location", True),
        ("Score_Comfort", True),
        ("Score_Facilities", True),
        ("Score_Value", True),
        ("Score_Wifi", True),
    ]),
    ("grp_extra", [
        ("Facilities_List", False),
        ("Checkin_Checkout_Info", False),
        ("Official_Website", True),
        ("Latitude", True),
        ("Longitude", True),
    ]),
]

CORE_DEFAULTS = {
    "Property_Name", "Property_Type", "Star_Category", "Location_Area",
    "Distance_Center_km", "Overall_Rating_Raw", "Review_Count", "ADR_EUR", "Score_Staff"
}


class FieldsTab(ctk.CTkScrollableFrame):
    def __init__(self, parent, translator):
        super().__init__(parent)
        self.tr = translator
        self.vars: Dict[str, ctk.BooleanVar] = {}
        self.chks: Dict[str, ctk.CTkCheckBox] = {}
        self.group_labels: Dict[str, ctk.CTkLabel] = {}
        self.group_btn_all: Dict[str, ctk.CTkButton] = {}
        self.group_btn_none: Dict[str, ctk.CTkButton] = {}
        self._group_fields: Dict[str, List[str]] = {
            grp_key: [fld_name for fld_name, _ in fields]
            for grp_key, fields in FIELD_GROUPS
        }
        self._build()

    def _build(self):
        self.lbl_title = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"), anchor="w")
        self.lbl_title.pack(fill="x", padx=12, pady=(8, 4))

        btn_bar = ctk.CTkFrame(self, fg_color="transparent")
        btn_bar.pack(fill="x", padx=12, pady=(0, 8))

        self.btn_all = ctk.CTkButton(btn_bar, width=130, command=self._select_all)
        self.btn_all.pack(side="left", padx=(0, 6))
        self.btn_core = ctk.CTkButton(
            btn_bar, width=125, fg_color="#555555", hover_color="#444444", command=self._select_core
        )
        self.btn_core.pack(side="left", padx=(0, 6))
        self.btn_minimal = ctk.CTkButton(
            btn_bar, width=125, fg_color="#555555", hover_color="#444444", command=self._select_minimal
        )
        self.btn_minimal.pack(side="left")

        for grp_key, fields in FIELD_GROUPS:
            grp_hdr = ctk.CTkFrame(self, fg_color="transparent")
            grp_hdr.pack(fill="x", padx=12, pady=(8, 3))

            lbl = ctk.CTkLabel(grp_hdr, font=ctk.CTkFont(size=13, weight="bold"), text_color="#1F6AA5")
            lbl.pack(side="left")
            self.group_labels[grp_key] = lbl

            btn_none = ctk.CTkButton(
                grp_hdr,
                width=68,
                height=24,
                font=ctk.CTkFont(size=11),
                fg_color="#555555",
                hover_color="#444444",
                command=lambda k=grp_key: self._set_group_selection(k, False),
            )
            btn_none.pack(side="right", padx=(4, 0))
            self.group_btn_none[grp_key] = btn_none

            btn_all = ctk.CTkButton(
                grp_hdr,
                width=68,
                height=24,
                font=ctk.CTkFont(size=11),
                command=lambda k=grp_key: self._set_group_selection(k, True),
            )
            btn_all.pack(side="right")
            self.group_btn_all[grp_key] = btn_all

            frame = ctk.CTkFrame(self)
            frame.pack(fill="x", padx=12, pady=(0, 6))

            for idx, (fld_name, default_val) in enumerate(fields):
                var = ctk.BooleanVar(value=default_val)
                chk = ctk.CTkCheckBox(frame, variable=var)
                chk.grid(row=idx // 2, column=idx % 2, sticky="w", padx=14, pady=6)
                self.vars[fld_name] = var
                self.chks[fld_name] = chk

        # Track 2: ReviewExtreme Module Panel
        self.lbl_rev_grp = ctk.CTkLabel(self, font=ctk.CTkFont(size=13, weight="bold"), text_color="#0F766E")
        self.lbl_rev_grp.pack(anchor="w", padx=12, pady=(12, 3))

        rev_frame = ctk.CTkFrame(self, border_width=1, border_color="#0F766E")
        rev_frame.pack(fill="x", padx=12, pady=(0, 8))

        self.var_rev_enabled = ctk.BooleanVar(value=True)
        self.chk_rev_enabled = ctk.CTkCheckBox(
            rev_frame,
            variable=self.var_rev_enabled,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._on_rev_toggle,
        )
        self.chk_rev_enabled.pack(anchor="w", padx=14, pady=(10, 2))

        self.lbl_rev_desc = ctk.CTkLabel(rev_frame, text_color="gray", wraplength=780, justify="left", font=ctk.CTkFont(size=12))
        self.lbl_rev_desc.pack(anchor="w", padx=38, pady=(0, 8))

        rev_opts = ctk.CTkFrame(rev_frame, fg_color="transparent")
        rev_opts.pack(fill="x", padx=38, pady=(0, 6))
        self.lbl_rev_pages = ctk.CTkLabel(rev_opts)
        self.lbl_rev_pages.pack(side="left", padx=(0, 8))
        self.ent_rev_pages = ctk.CTkEntry(rev_opts, width=80)
        self.ent_rev_pages.insert(0, "0")
        self.ent_rev_pages.pack(side="left")

        self.var_rev_text_only = ctk.BooleanVar(value=False)
        self.chk_rev_text_only = ctk.CTkCheckBox(rev_frame, variable=self.var_rev_text_only)
        self.chk_rev_text_only.pack(anchor="w", padx=38, pady=(2, 10))

        # Mandatory UTC timestamp (locked ON)
        self.var_utc = ctk.BooleanVar(value=True)
        self.chk_utc = ctk.CTkCheckBox(self, variable=self.var_utc, state="disabled")
        self.chk_utc.pack(anchor="w", padx=24, pady=(6, 12))

        self.refresh_texts()

    def _on_rev_toggle(self):
        state = "normal" if self.var_rev_enabled.get() else "disabled"
        self.ent_rev_pages.configure(state=state)
        self.chk_rev_text_only.configure(state=state)

    def _select_all(self):
        for var in self.vars.values():
            var.set(True)

    def _select_core(self):
        for name, var in self.vars.items():
            var.set(name in CORE_DEFAULTS)

    def _select_minimal(self):
        for name, var in self.vars.items():
            var.set(name == "Property_Name")

    def _set_group_selection(self, grp_key: str, selected: bool):
        for fld_name in self._group_fields.get(grp_key, []):
            var = self.vars.get(fld_name)
            if var is None:
                continue
            if not selected and fld_name == "Property_Name":
                var.set(True)
            else:
                var.set(selected)

    def refresh_texts(self):
        t = self.tr.t
        self.lbl_title.configure(text=t("fields_title"))
        self.btn_all.configure(text=t("fields_select_all"))
        self.btn_core.configure(text=t("fields_select_core"))
        self.btn_minimal.configure(text=t("fields_select_minimal"))
        for grp_key, lbl in self.group_labels.items():
            lbl.configure(text=t(grp_key))
        for btn in self.group_btn_all.values():
            btn.configure(text=t("grp_select_all"))
        for btn in self.group_btn_none.values():
            btn.configure(text=t("grp_select_none"))
        for fld_name, chk in self.chks.items():
            chk.configure(text=t(f"fld_{fld_name}"))
        self.lbl_rev_grp.configure(text=t("grp_review_extreme"))
        self.chk_rev_enabled.configure(text=t("rev_enable_chk"))
        self.lbl_rev_desc.configure(text=t("rev_desc"))
        self.lbl_rev_pages.configure(text=t("rev_max_pages_label"))
        self.chk_rev_text_only.configure(text=t("rev_text_only_chk"))
        self.chk_utc.configure(text=t("fld_UTC_Mandatory"))

    def get_selected_fields(self) -> List[str]:
        selected = [name for name, var in self.vars.items() if var.get()]
        if "Property_Name" not in selected:
            selected.insert(0, "Property_Name")
        return selected

    def get_review_config(self) -> Dict[str, Any]:
        try:
            max_pages = max(0, min(500, int(self.ent_rev_pages.get().strip())))
        except ValueError:
            max_pages = 0
        return {
            "enabled": self.var_rev_enabled.get(),
            "max_pages": max_pages,
            "text_only": self.var_rev_text_only.get(),
        }
