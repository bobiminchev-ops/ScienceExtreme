"""Offline ISBN / ISSN formatting, checksum validation, raw-value preservation, and copy helpers."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd

try:
    from stdnum import isbn as _std_isbn
    from stdnum import issn as _std_issn
    HAS_STDNUM = True
except ImportError:  # pragma: no cover - fallback when python-stdnum is not installed
    _std_isbn = None
    _std_issn = None
    HAS_STDNUM = False


_ISBN_PREFIX_RE = re.compile(r"(?i)^\s*ISBN(?:[-–—\s]*(?:10|13))?\s*[:#]?\s*")
_ISSN_PREFIX_RE = re.compile(r"(?i)^\s*(?:[EP]-?)?ISSN\s*[:#]?\s*")
_TOKEN_SPLIT_RE = re.compile(r"(\s*[;,/\n]\s*)")


def _clean_code_chars(raw: str) -> str:
    s = str(raw or "").strip()
    for ch in ("\u2010", "\u2011", "\u2012", "\u2013", "\u2014"):
        s = s.replace(ch, "-")
    return re.sub(r"[\s\-]", "", s).upper()


def _fallback_is_valid_isbn13(compact: str) -> bool:
    if len(compact) != 13 or not compact.isdigit():
        return False
    if not (compact.startswith("978") or compact.startswith("979")):
        return False
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(compact[:12]))
    check = (10 - (total % 10)) % 10
    return check == int(compact[12])


def _fallback_is_valid_isbn10(compact: str) -> bool:
    if len(compact) != 10:
        return False
    if not compact[:9].isdigit() or compact[9] not in "0123456789X":
        return False
    total = sum(int(compact[i]) * (10 - i) for i in range(9))
    check_val = 10 if compact[9] == "X" else int(compact[9])
    return (total + check_val) % 11 == 0


def _fallback_is_valid_issn(compact: str) -> bool:
    if len(compact) != 8:
        return False
    if not compact[:7].isdigit() or compact[7] not in "0123456789X":
        return False
    total = sum(int(compact[i]) * (8 - i) for i in range(7))
    rem = total % 11
    expected = "0" if rem == 0 else ("X" if (11 - rem) == 10 else str(11 - rem))
    return compact[7] == expected


def is_valid_isbn(raw: str) -> bool:
    stripped = _ISBN_PREFIX_RE.sub("", str(raw or "").strip())
    compact = _clean_code_chars(stripped)
    if len(compact) not in (10, 13):
        return False
    if HAS_STDNUM and _std_isbn is not None:
        try:
            return bool(_std_isbn.is_valid(compact))
        except Exception:
            return False
    return _fallback_is_valid_isbn13(compact) or _fallback_is_valid_isbn10(compact)


def is_valid_issn(raw: str) -> bool:
    stripped = _ISSN_PREFIX_RE.sub("", str(raw or "").strip())
    compact = _clean_code_chars(stripped)
    if len(compact) != 8:
        return False
    if HAS_STDNUM and _std_issn is not None:
        try:
            return bool(_std_issn.is_valid(compact))
        except Exception:
            return False
    return _fallback_is_valid_issn(compact)


def format_single_isbn(raw: str) -> Tuple[str, str]:
    """Format a single ISBN-10 or ISBN-13 with official International ISBN Agency hyphens.

    Returns `(result_str, status)` where status is one of:
        'fixed' | 'already_ok' | 'invalid' | 'not_isbn' | 'no_stdnum'
    """
    original = str(raw or "").strip()
    if not original:
        return original, "not_isbn"

    had_prefix = bool(_ISBN_PREFIX_RE.match(original))
    body = _ISBN_PREFIX_RE.sub("", original).strip()
    compact = _clean_code_chars(body)

    if len(compact) not in (10, 13):
        return original, ("invalid" if had_prefix else "not_isbn")
    if len(compact) == 13 and not compact.isdigit():
        return original, ("invalid" if had_prefix else "not_isbn")
    if len(compact) == 10 and (not compact[:9].isdigit() or compact[9] not in "0123456789X"):
        return original, ("invalid" if had_prefix else "not_isbn")

    if not is_valid_isbn(compact):
        return original, "invalid"

    norm_body = re.sub(r"[\u2010-\u2014]", "-", body).strip().upper()

    if not (HAS_STDNUM and _std_isbn is not None):
        if "-" in norm_body:
            return norm_body, "already_ok"
        return compact, "no_stdnum"

    try:
        formatted = _std_isbn.format(compact)
    except Exception:
        formatted = compact

    if formatted == norm_body:
        return formatted, "already_ok"
    if "-" in formatted:
        return formatted, "fixed"
    return norm_body, "already_ok"


def format_single_issn(raw: str) -> Tuple[str, str]:
    """Format a single valid ISSN into canonical XXXX-XXXX."""
    original = str(raw or "").strip()
    if not original:
        return original, "not_issn"
    body = _ISSN_PREFIX_RE.sub("", original).strip()
    compact = _clean_code_chars(body)
    if not is_valid_issn(compact):
        return original, "invalid"
    formatted = f"{compact[:4]}-{compact[4:]}"
    if formatted == body.upper():
        return formatted, "already_ok"
    return formatted, "fixed"


def repair_isbn_cell(value: Any, *, preserve_prefix: bool = True) -> Tuple[str, str]:
    """Repair ISBN token(s) inside a table cell while leaving invalid checksums untouched.

    Examples:
        'ISBN:9789542112198' -> ('ISBN:978-954-21-1219-8', 'fixed')
        '9789549741766; 9786197768473' -> ('978-954-974-176-6; 978-619-7768-47-3', 'fixed')
        'ISSN:1314-9490' -> ('ISSN:1314-9490', 'not_isbn')
    """
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "", "not_isbn"
    text = str(value).strip()
    if not text:
        return "", "not_isbn"

    if text.upper().startswith("ISSN:") and "ISBN" not in text.upper():
        return text, "not_isbn"

    parts = _TOKEN_SPLIT_RE.split(text)
    new_parts: List[str] = []
    any_fixed = False
    any_ok = False
    any_invalid = False
    any_no_stdnum = False

    for idx, part in enumerate(parts):
        if idx % 2 == 1:
            new_parts.append(part)
            continue
        tok = part.strip()
        if not tok:
            new_parts.append(part)
            continue

        had_prefix = bool(_ISBN_PREFIX_RE.match(tok))
        formatted, status = format_single_isbn(tok)

        if status == "fixed":
            any_fixed = True
            new_parts.append(f"ISBN:{formatted}" if (preserve_prefix and had_prefix) else formatted)
        elif status == "already_ok":
            any_ok = True
            new_parts.append(f"ISBN:{formatted}" if (preserve_prefix and had_prefix) else formatted)
        elif status == "no_stdnum":
            any_no_stdnum = True
            new_parts.append(f"ISBN:{formatted}" if (preserve_prefix and had_prefix) else formatted)
        elif status == "invalid":
            any_invalid = True
            new_parts.append(tok)
        else:
            new_parts.append(tok)

    rebuilt = "".join(new_parts)
    if any_fixed:
        return rebuilt, "fixed"
    if any_invalid:
        return text, "invalid"
    if any_no_stdnum:
        return rebuilt, "no_stdnum"
    if any_ok:
        return rebuilt, "already_ok"
    return text, "not_isbn"


def detect_isbn_columns(df: pd.DataFrame) -> List[str]:
    """Return columns whose names or values contain ISBN identifiers (excluding *_Raw columns)."""
    if df is None or df.empty:
        return []
    found: List[str] = []
    sample = df.head(500)
    for col in df.columns:
        low = str(col).lower()
        if low.endswith("_raw"):
            continue
        if "isbn" in low or low == "primary_id":
            found.append(str(col))
            continue
        if low in ("id", "identifier", "code", "identifiers"):
            series = sample[col].dropna().astype(str)
            if series.str.contains(r"(?i)isbn:|97[89][-\s]?\d", regex=True).any():
                found.append(str(col))
    return found


def repair_isbn_in_dataframe(
    df: pd.DataFrame,
    target_columns: Optional[Sequence[str]] = None,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Repair ISBN values on a copy of df while preserving untouched originals in `<col>_Raw`.

    If `<col>_Raw` already exists, it is NEVER overwritten so true source provenance is retained.
    """
    if df is None or df.empty:
        return pd.DataFrame() if df is None else df.copy(), {
            "fixed": 0,
            "already_ok": 0,
            "invalid": 0,
            "columns": [],
            "stdnum_available": HAS_STDNUM,
        }

    out = df.copy()
    cols = [c for c in (target_columns or detect_isbn_columns(out)) if c in out.columns]
    fixed_cnt = 0
    ok_cnt = 0
    invalid_cnt = 0

    for col in cols:
        raw_col = f"{col}_Raw"
        if raw_col not in out.columns:
            insert_pos = list(out.columns).index(col) + 1
            out.insert(insert_pos, raw_col, out[col].fillna("").astype(str))

        preserve_prefix = str(col).lower() == "primary_id"
        new_vals: List[str] = []
        for val in out[col].tolist():
            repaired, status = repair_isbn_cell(val, preserve_prefix=preserve_prefix)
            new_vals.append(repaired)
            if status == "fixed":
                fixed_cnt += 1
            elif status == "already_ok":
                ok_cnt += 1
            elif status == "invalid":
                invalid_cnt += 1
        out[col] = new_vals

    return out, {
        "fixed": fixed_cnt,
        "already_ok": ok_cnt,
        "invalid": invalid_cnt,
        "columns": cols,
        "stdnum_available": HAS_STDNUM,
    }


def extract_copyable_id(
    primary_id: Any = "",
    issn_all: Any = "",
    isbn_val: Any = "",
) -> Tuple[str, str, bool]:
    """Return `(clean_code_for_clipboard, kind, is_valid)` without `ISBN:` / `ISSN:` prefixes.

    Valid ISBNs are automatically formatted with official hyphens even before bulk repair.
    kind is one of: 'ISSN' | 'ISBN' | 'ID' | ''
    """
    issn_str = str(issn_all or "").strip() if not (isinstance(issn_all, float) and pd.isna(issn_all)) else ""
    isbn_str = str(isbn_val or "").strip() if not (isinstance(isbn_val, float) and pd.isna(isbn_val)) else ""
    prim_str = str(primary_id or "").strip() if not (isinstance(primary_id, float) and pd.isna(primary_id)) else ""

    if issn_str:
        tokens = [t.strip() for t in re.split(r"[;,/\n]+", issn_str) if t.strip()]
        formatted_tokens: List[str] = []
        all_valid = True
        for tok in tokens:
            f_issn, st = format_single_issn(tok)
            if st in ("fixed", "already_ok"):
                formatted_tokens.append(f_issn)
            else:
                all_valid = False
                formatted_tokens.append(_ISSN_PREFIX_RE.sub("", tok).strip())
        return "; ".join(formatted_tokens), "ISSN", all_valid

    candidate = isbn_str or prim_str
    if not candidate:
        return "", "", False

    upper = candidate.upper()
    if upper.startswith("ISSN:"):
        body = _ISSN_PREFIX_RE.sub("", candidate).strip()
        f_issn, st = format_single_issn(body)
        if st in ("fixed", "already_ok"):
            return f_issn, "ISSN", True
        return body, "ISSN", False

    if upper.startswith("ISBN:") or bool(isbn_str) or is_valid_isbn(candidate):
        repaired, st = repair_isbn_cell(candidate, preserve_prefix=False)
        clean = _ISBN_PREFIX_RE.sub("", repaired).strip()
        if st in ("fixed", "already_ok", "no_stdnum"):
            return clean, "ISBN", True
        return clean, "ISBN", False

    if is_valid_issn(candidate):
        f_issn, _ = format_single_issn(candidate)
        return f_issn, "ISSN", True

    return candidate, "ID", True
