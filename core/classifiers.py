"""Bilingual & custom RegEx Text Mining classifiers for ScienceExtreme."""

import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


def _compile_terms(terms: List[str]) -> Optional[re.Pattern]:
    cleaned = [re.escape(t.strip().lower()) for t in terms if t and t.strip()]
    if not cleaned:
        return None
    pattern = r"(?<!\w)(?:" + "|".join(cleaned) + r")(?!\w)"
    return re.compile(pattern, re.IGNORECASE | re.UNICODE)


class ClassifierEngine:
    def __init__(self, default_config_path: Optional[Path] = None):
        if default_config_path:
            cfg_path = Path(default_config_path)
        elif getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
            exe_side = Path(sys.executable).parent / "config" / "classifiers_default.json"
            cfg_path = exe_side if exe_side.exists() else (Path(sys._MEIPASS) / "config" / "classifiers_default.json")
        else:
            cfg_path = Path(__file__).resolve().parent.parent / "config" / "classifiers_default.json"
        with open(cfg_path, "r", encoding="utf-8") as f:
            self.config = json.load(f)

        vr = self.config["virtual_reception"]
        self.vr_pos_re = _compile_terms(vr["positive_terms"])
        self.vr_neg_re = _compile_terms(vr["negative_terms"])

        sr = self.config["urban_vacation_sr"]
        self.sr_urban_re = _compile_terms(sr["urban_terms"])
        self.sr_vac_re = _compile_terms(sr["vacation_terms"])
        self.sr_urban_min = float(sr["thresholds"]["urban_min"])
        self.sr_vac_max = float(sr["thresholds"]["vacation_max"])

        self.custom_dictionaries: Dict[str, re.Pattern] = {}
        self.custom_terms_meta: Dict[str, List[str]] = {}

    def load_custom_dictionary(self, name: str, terms: List[str]) -> None:
        safe_name = re.sub(r"[^A-Za-z0-9_]", "_", name.strip()) or "Custom"
        compiled = _compile_terms(terms)
        if compiled:
            self.custom_dictionaries[safe_name] = compiled
            self.custom_terms_meta[safe_name] = terms

    def load_custom_file(self, file_path: Path) -> List[str]:
        path = Path(file_path)
        loaded = []
        if path.suffix.lower() == ".json":
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for dict_name, terms in data.items():
                    if isinstance(terms, list):
                        self.load_custom_dictionary(dict_name, terms)
                        loaded.append(dict_name)
        else:
            terms = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
            dict_name = path.stem
            self.load_custom_dictionary(dict_name, terms)
            loaded.append(dict_name)
        return loaded

    def classify_virtual_reception(self, body_text: str) -> Dict[str, Any]:
        text = (body_text or "").lower()
        t_plus = len(self.vr_pos_re.findall(text)) if self.vr_pos_re else 0
        t_minus = len(self.vr_neg_re.findall(text)) if self.vr_neg_re else 0

        if t_plus > 0 and t_minus == 0:
            model = "Staffless"
        elif t_plus > 0 and t_minus > 0:
            model = "Hybrid"
        else:
            model = "Traditional"

        return {
            "Staffless_Hits": t_plus,
            "Human_Desk_Hits": t_minus,
            "Reception_Model": model,
        }

    def classify_urban_vacation(self, body_text: str) -> Dict[str, Any]:
        text = (body_text or "").lower()
        u_hits = len(self.sr_urban_re.findall(text)) if self.sr_urban_re else 0
        v_hits = len(self.sr_vac_re.findall(text)) if self.sr_vac_re else 0
        sr_index = round((u_hits + 1) / (v_hits + 1), 3)

        if sr_index >= self.sr_urban_min:
            model = "Urban"
        elif sr_index <= self.sr_vac_max:
            model = "Vacation"
        else:
            model = "Hybrid"

        return {
            "Urban_Hits": u_hits,
            "Vacation_Hits": v_hits,
            "SR_Index": sr_index,
            "Operational_Model": model,
        }

    def apply(
        self,
        body_text: str,
        enable_virtual_reception: bool = True,
        enable_urban_vacation: bool = False,
    ) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        if enable_virtual_reception:
            out.update(self.classify_virtual_reception(body_text))
        if enable_urban_vacation:
            out.update(self.classify_urban_vacation(body_text))
        text = (body_text or "").lower()
        for name, pattern in self.custom_dictionaries.items():
            hits = len(pattern.findall(text))
            out[f"Custom_Hits_{name}"] = hits
            out[f"Custom_Match_{name}"] = hits > 0
        return out
