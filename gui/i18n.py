"""Bilingual localization loader (BG / EN) for ScienceExtreme GUI."""

import json
import sys
from pathlib import Path
from typing import Dict


def get_base_dir() -> Path:
    """Resolve resource root cleanly in both Python source and PyInstaller .exe builds."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


class Translator:
    def __init__(self, lang: str = "bg"):
        self.locales_dir = get_base_dir() / "locales"
        self._cache: Dict[str, Dict[str, str]] = {}
        self.lang = lang
        self.load(lang)

    def load(self, lang: str) -> None:
        code = "en" if lang.lower().startswith("en") else "bg"
        self.lang = code
        if code not in self._cache:
            path = self.locales_dir / f"{code}.json"
            with open(path, "r", encoding="utf-8") as f:
                self._cache[code] = json.load(f)

    def toggle(self) -> str:
        next_lang = "en" if self.lang == "bg" else "bg"
        self.load(next_lang)
        return next_lang

    def t(self, key: str) -> str:
        return self._cache.get(self.lang, {}).get(key, key)
