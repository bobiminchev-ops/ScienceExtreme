"""Tab 3: Scientific Text Mining / RegEx Classifiers."""

from tkinter import filedialog
from typing import Any, Dict, List
import customtkinter as ctk


class ClassifiersTab(ctk.CTkScrollableFrame):
    def __init__(self, parent, translator):
        super().__init__(parent)
        self.tr = translator
        self.custom_files: List[str] = []
        self._build()

    def _build(self):
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12, pady=(10, 8))

        self.lbl_title = ctk.CTkLabel(top, font=ctk.CTkFont(size=14, weight="bold"))
        self.lbl_title.pack(side="left")

        self.btn_disable_all = ctk.CTkButton(
            top,
            width=120,
            fg_color="#555555",
            hover_color="#444444",
            command=self._disable_all,
        )
        self.btn_disable_all.pack(side="right", padx=(6, 0))

        self.btn_enable_all = ctk.CTkButton(top, width=120, command=self._enable_all)
        self.btn_enable_all.pack(side="right")

        # Built-in 1: Virtual Reception
        vr_frame = ctk.CTkFrame(self)
        vr_frame.pack(fill="x", padx=12, pady=6)
        self.var_vr = ctk.BooleanVar(value=True)
        self.chk_vr = ctk.CTkCheckBox(vr_frame, variable=self.var_vr, font=ctk.CTkFont(size=13, weight="bold"))
        self.chk_vr.pack(anchor="w", padx=12, pady=(10, 2))
        self.lbl_vr_desc = ctk.CTkLabel(vr_frame, text_color="gray", wraplength=760, justify="left")
        self.lbl_vr_desc.pack(anchor="w", padx=38, pady=(0, 10))

        # Built-in 2: Urban vs Vacation SR
        sr_frame = ctk.CTkFrame(self)
        sr_frame.pack(fill="x", padx=12, pady=6)
        self.var_sr = ctk.BooleanVar(value=True)
        self.chk_sr = ctk.CTkCheckBox(sr_frame, variable=self.var_sr, font=ctk.CTkFont(size=13, weight="bold"))
        self.chk_sr.pack(anchor="w", padx=12, pady=(10, 2))
        self.lbl_sr_desc = ctk.CTkLabel(sr_frame, text_color="gray", wraplength=760, justify="left")
        self.lbl_sr_desc.pack(anchor="w", padx=38, pady=(0, 10))

        # Custom dictionaries
        self.lbl_custom_title = ctk.CTkLabel(self, font=ctk.CTkFont(size=14, weight="bold"))
        self.lbl_custom_title.pack(anchor="w", padx=12, pady=(14, 2))
        self.lbl_custom_desc = ctk.CTkLabel(self, text_color="gray", font=ctk.CTkFont(size=12))
        self.lbl_custom_desc.pack(anchor="w", padx=12, pady=(0, 8))

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=12, pady=(0, 8))
        self.btn_add = ctk.CTkButton(btn_row, width=210, command=self._add_file)
        self.btn_add.pack(side="left", padx=(0, 8))
        self.btn_clear = ctk.CTkButton(btn_row, width=160, fg_color="#555555", hover_color="#444444", command=self._clear_files)
        self.btn_clear.pack(side="left")

        self.files_box = ctk.CTkTextbox(self, height=90, state="disabled")
        self.files_box.pack(fill="x", padx=12, pady=(0, 12))

        self.refresh_texts()

    def _enable_all(self):
        self.var_vr.set(True)
        self.var_sr.set(True)

    def _disable_all(self):
        self.var_vr.set(False)
        self.var_sr.set(False)

    def _add_file(self):
        paths = filedialog.askopenfilenames(filetypes=[("Dictionary JSON / TXT", "*.json *.txt"), ("All files", "*.*")])
        for p in paths:
            if p not in self.custom_files:
                self.custom_files.append(p)
        self._render_files()

    def _clear_files(self):
        self.custom_files.clear()
        self._render_files()

    def _render_files(self):
        self.files_box.configure(state="normal")
        self.files_box.delete("1.0", "end")
        if self.custom_files:
            self.files_box.insert("1.0", "\n".join(self.custom_files))
        else:
            self.files_box.insert("1.0", self.tr.t("cls_no_files"))
        self.files_box.configure(state="disabled")

    def refresh_texts(self):
        t = self.tr.t
        self.lbl_title.configure(text=t("cls_title"))
        self.btn_enable_all.configure(text=t("cls_enable_all"))
        self.btn_disable_all.configure(text=t("cls_disable_all"))
        self.chk_vr.configure(text=t("cls_vr_chk"))
        self.lbl_vr_desc.configure(text=t("cls_vr_desc"))
        self.chk_sr.configure(text=t("cls_sr_chk"))
        self.lbl_sr_desc.configure(text=t("cls_sr_desc"))
        self.lbl_custom_title.configure(text=t("cls_custom_title"))
        self.lbl_custom_desc.configure(text=t("cls_custom_desc"))
        self.btn_add.configure(text=t("cls_add_file"))
        self.btn_clear.configure(text=t("cls_clear_files"))
        self._render_files()

    def get_config(self) -> Dict[str, Any]:
        return {
            "virtual_reception": self.var_vr.get(),
            "urban_vacation_sr": self.var_sr.get(),
            "custom_files": list(self.custom_files),
        }
