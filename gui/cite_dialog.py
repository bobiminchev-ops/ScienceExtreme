"""Cite ScienceExtreme modal dialog with one-click APA 7 & BibTeX copy."""

import customtkinter as ctk


APA7_TEXT = (
    "Minchev, B. G. (2026). ScienceExtreme (Version 2.0.0) [Computer software]. "
    "Zenodo. https://doi.org/10.5281/zenodo.25038095"
)

BIBTEX_TEXT = """@software{minchev_2026_scienceextreme,
  author       = {Minchev, Boris G.},
  title        = {{ScienceExtreme: Open-Source Scientific Research Platform for Hospitality and Tourism Data}},
  month        = dec,
  year         = 2026,
  publisher    = {Zenodo},
  version      = {2.0.0},
  doi          = {10.5281/zenodo.25038095},
  url          = {https://doi.org/10.5281/zenodo.25038095},
  license      = {MIT}
}"""


class CiteDialog(ctk.CTkToplevel):
    def __init__(self, parent, translator):
        super().__init__(parent)
        self.tr = translator
        self.title(self.tr.t("cite_title"))
        self.geometry("680x440")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        container = ctk.CTkFrame(self, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=20, pady=16)

        ctk.CTkLabel(
            container,
            text=self.tr.t("cite_intro"),
            wraplength=620,
            justify="left",
            font=ctk.CTkFont(size=13),
        ).pack(anchor="w", pady=(0, 12))

        ctk.CTkLabel(
            container,
            text=self.tr.t("cite_apa_label"),
            font=ctk.CTkFont(size=13, weight="bold"),
        ).pack(anchor="w")

        self.apa_box = ctk.CTkTextbox(container, height=80, wrap="word")
        self.apa_box.pack(fill="x", pady=(4, 6))
        self.apa_box.insert("1.0", APA7_TEXT)
        self.apa_box.configure(state="disabled")

        ctk.CTkButton(
            container,
            text=self.tr.t("cite_copy_apa"),
            width=160,
            command=lambda: self._copy(APA7_TEXT),
        ).pack(anchor="e", pady=(0, 12))

        ctk.CTkLabel(
            container,
            text=self.tr.t("cite_bib_label"),
            font=ctk.CTkFont(size=13, weight="bold"),
        ).pack(anchor="w")

        self.bib_box = ctk.CTkTextbox(container, height=130, wrap="none", font=ctk.CTkFont(family="Consolas", size=12))
        self.bib_box.pack(fill="x", pady=(4, 6))
        self.bib_box.insert("1.0", BIBTEX_TEXT)
        self.bib_box.configure(state="disabled")

        bottom = ctk.CTkFrame(container, fg_color="transparent")
        bottom.pack(fill="x", pady=(4, 0))

        self.status_lbl = ctk.CTkLabel(bottom, text="", text_color="#2E7D32", font=ctk.CTkFont(size=12, weight="bold"))
        self.status_lbl.pack(side="left")

        ctk.CTkButton(
            bottom,
            text=self.tr.t("cite_copy_bib"),
            width=160,
            command=lambda: self._copy(BIBTEX_TEXT),
        ).pack(side="right")

    def _copy(self, text: str):
        self.clipboard_clear()
        self.clipboard_append(text)
        self.status_lbl.configure(text=self.tr.t("cite_copied"))
