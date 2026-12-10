"""Scientific compliance, GDPR privacy-by-design, rate-limiting, and 4-tier geo-audit utilities."""

import asyncio
import random
import re
from typing import List, Optional

from core.geo_scope import (
    bg_to_latin,
    build_geo_rules,
    strip_province_phrases,
    token_matches_text,
)


EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")


async def jitter_sleep(
    min_seconds: float = 2.5,
    max_seconds: float = 5.5,
    stop_check=None,
) -> float:
    low = max(0.5, float(min_seconds))
    high = max(low, float(max_seconds))
    delay = random.uniform(low, high)
    remaining = delay
    while remaining > 0:
        if stop_check and stop_check():
            break
        step = min(0.25, remaining)
        await asyncio.sleep(step)
        remaining -= step
    return round(delay, 2)


def strip_pii(text: Optional[str]) -> Optional[str]:
    if not text:
        return text
    cleaned = EMAIL_RE.sub("[REDACTED_EMAIL]", str(text))
    cleaned = re.sub(r"\+\d{2,3}[\s.-]?\d{2,4}[\s.-]?\d{3,4}[\s.-]?\d{2,4}", "[REDACTED_PHONE]", cleaned)
    return cleaned


def evaluate_geo_audit(
    url_country_code: Optional[str],
    expected_country_code: Optional[str],
    destination_query: str,
    location_area: Optional[str],
    geo_scope_mode: str = "strict",
    allowed_locations: Optional[List[str]] = None,
) -> str:
    """Evaluate geographic scope compliance across all 4 modes:
    strict (exact town), municipality (allowlist), province (region), country (Extreme Mode).
    """
    rules = build_geo_rules(
        destination_query=destination_query,
        geo_scope_mode=geo_scope_mode,
        expected_country_code=expected_country_code,
        allowed_locations=allowed_locations,
    )

    exp_cc = rules.get("expected_country_code")
    if exp_cc and url_country_code:
        if url_country_code.lower().strip() != exp_cc.lower().strip():
            return "FOREIGN_REDIRECT"

    mode = rules["mode"]
    if mode == "country":
        return "OK"

    if not location_area or not str(location_area).strip():
        return "OK"

    if mode in ("strict", "municipality"):
        cleaned_loc = strip_province_phrases(location_area)
        if not cleaned_loc:
            cleaned_loc = bg_to_latin(location_area)
        allowed = rules.get("allowed_tokens", set())
        if allowed and not token_matches_text(allowed, cleaned_loc):
            return "RADIUS_CHECK"
        return "OK"

    if mode == "province":
        full_norm = bg_to_latin(location_area)
        prov_tokens = rules.get("province_tokens", set())
        other_provs = rules.get("other_province_tokens", set())
        if other_provs and token_matches_text(other_provs, full_norm):
            return "RADIUS_CHECK"
        if prov_tokens and token_matches_text(prov_tokens, full_norm):
            return "OK"
        allowed = rules.get("allowed_tokens", set())
        if allowed and token_matches_text(allowed, full_norm):
            return "OK"
        return "RADIUS_CHECK"

    return "OK"
