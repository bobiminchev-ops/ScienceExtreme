"""Offline unit tests verifying EN/BG locale synchronization and integrity.

These tests run cleanly in headless CI environments (Linux and Windows)
without importing tkinter or CustomTkinter.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCALES_DIR = REPO_ROOT / "locales"
LOCALE_FILES = {
    "en": LOCALES_DIR / "en.json",
    "bg": LOCALES_DIR / "bg.json",
}

# Match standard Python str.format() identifier placeholders such as {queries},
# while ignoring illustrative JSON snippets like {'DictName': ['term1']}.
PLACEHOLDER_PATTERN = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _load_locale_strict(path: Path) -> dict[str, str]:
    """Load a UTF-8 JSON locale file and fail immediately on duplicate keys."""

    def _reject_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        duplicates: list[str] = []
        for key, value in pairs:
            if key in result:
                duplicates.append(key)
            result[key] = value
        if duplicates:
            raise AssertionError(
                f"Duplicate locale keys found in {path.name}: {sorted(set(duplicates))}"
            )
        return result

    raw_text = path.read_text(encoding="utf-8")
    data = json.loads(raw_text, object_pairs_hook=_reject_duplicates)
    assert isinstance(data, dict), f"{path.name} must contain a top-level JSON object."
    return data


@pytest.mark.parametrize("lang", sorted(LOCALE_FILES))
def test_locale_file_exists_and_has_no_duplicate_keys(lang: str) -> None:
    """Each locale file must exist, be valid UTF-8 JSON, and have unique keys."""
    path = LOCALE_FILES[lang]
    assert path.is_file(), f"Missing locale file: {path}"
    data = _load_locale_strict(path)
    assert len(data) > 0, f"Locale file {path.name} must not be empty."


def test_en_and_bg_locales_have_identical_keys() -> None:
    """English and Bulgarian locale dictionaries must define identical key sets."""
    en_data = _load_locale_strict(LOCALE_FILES["en"])
    bg_data = _load_locale_strict(LOCALE_FILES["bg"])

    en_keys = set(en_data.keys())
    bg_keys = set(bg_data.keys())

    missing_in_bg = sorted(en_keys - bg_keys)
    missing_in_en = sorted(bg_keys - en_keys)

    assert not missing_in_bg, f"Keys present in en.json but missing in bg.json: {missing_in_bg}"
    assert not missing_in_en, f"Keys present in bg.json but missing in en.json: {missing_in_en}"


@pytest.mark.parametrize("lang", sorted(LOCALE_FILES))
def test_all_locale_values_are_non_empty_strings(lang: str) -> None:
    """Every locale value must be a non-empty string."""
    data = _load_locale_strict(LOCALE_FILES[lang])
    invalid = [
        key
        for key, value in data.items()
        if not isinstance(value, str) or not value.strip()
    ]
    assert not invalid, f"Empty or non-string values in {lang}.json: {invalid}"


def test_format_placeholders_match_between_en_and_bg() -> None:
    """Named format placeholders (e.g. {queries}) must match across EN and BG."""
    en_data = _load_locale_strict(LOCALE_FILES["en"])
    bg_data = _load_locale_strict(LOCALE_FILES["bg"])

    mismatches: dict[str, tuple[set[str], set[str]]] = {}
    for key in sorted(set(en_data) & set(bg_data)):
        en_placeholders = set(PLACEHOLDER_PATTERN.findall(en_data[key]))
        bg_placeholders = set(PLACEHOLDER_PATTERN.findall(bg_data[key]))
        if en_placeholders != bg_placeholders:
            mismatches[key] = (en_placeholders, bg_placeholders)

    assert not mismatches, f"Placeholder mismatch between en.json and bg.json: {mismatches}"


def test_lang_switch_button_labels() -> None:
    """The language toggle label must point to the opposite interface language."""
    en_data = _load_locale_strict(LOCALE_FILES["en"])
    bg_data = _load_locale_strict(LOCALE_FILES["bg"])

    assert en_data.get("lang_switch") == "BG"
    assert bg_data.get("lang_switch") == "EN"
