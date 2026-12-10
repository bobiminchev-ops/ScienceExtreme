"""ReviewExtreme Module — Demand-Side Guest Reviews & Management Voice Engine for ScienceExtreme v1.3.3.

Provides:
  - GDPR Art. 5(1)(c) privacy-by-design review sanitization (zero guest names/IDs, PII stripping)
  - Multilingual filtering of Booking.com auto-generated score-band titles (e.g., 'Exceptional', 'Very Good', 'Много добър')
    so Has_Text and text_only reflect genuine human commentary
  - Deterministic review deduplication fingerprinting
  - Property-level managerial aggregations for SPSS/R correlation with supply-side metrics
  - Crash-safe JSONL checkpointing (_reviews_checkpoint.jsonl) for pause/resume
"""

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.compliance import strip_pii


REVIEW_EXPORT_COLUMNS = [
    "Record_ID",
    "Review_ID",
    "Platform",
    "Destination_Query",
    "Destination_Category",
    "Property_Name",
    "Property_URL",
    "Review_Date",
    "Stay_Date",
    "Guest_Score",
    "Review_Score_Rooms",
    "Review_Score_Service",
    "Review_Score_Location",
    "Traveler_Type",
    "Room_Type",
    "Nights_Stayed",
    "Guest_Country",
    "Review_Title",
    "Review_Positive",
    "Review_Negative",
    "Review_General",
    "Hotel_Reply",
    "Has_Hotel_Reply",
    "Positive_Word_Count",
    "Negative_Word_Count",
    "Has_Text",
    "Scrape_Timestamp_UTC",
]

PROPERTY_REVIEW_AGG_COLS = [
    "Reviews_Extracted_N",
    "Reviews_With_Text_N",
    "Hotel_Reply_Rate_Pct",
    "Negative_Mention_Rate_Pct",
    "Avg_Positive_Word_Count",
    "Avg_Negative_Word_Count",
    "Avg_Review_Rooms",
    "Avg_Review_Service",
    "Avg_Review_Location",
]

_PLACEHOLDER_COMMENTS = {
    "there are no comments available for this review",
    "there are no comments available for this review.",
    "no comments available",
    "няма коментари за този отзив",
    "няма коментари за този отзив.",
    "няма налични коментари за този отзив",
}

# Booking.com automatically inserts score-band labels as Review_Title when a guest submits a score-only rating.
AUTO_GENERATED_TITLES = {
    # English
    "exceptional", "superb", "wonderful", "fabulous", "excellent", "fantastic",
    "very good", "good", "pleasant", "okay", "ok", "fair", "passable",
    "poor", "disappointing", "bad", "very poor", "review score",
    # Bulgarian
    "изключителен", "изключително", "превъзходен", "превъзходно", "великолепен", "великолепно",
    "фантастичен", "фантастично", "отличен", "отлично", "много добър", "много добро",
    "добър", "добро", "приятен", "приятно", "задоволителен", "задоволително",
    "слаб", "слабо", "разочароващ", "разочароващо", "лош", "лошо", "много лош",
    # German
    "außergewöhnlich", "aussergewöhnlich", "hervorragend", "fabelhaft", "sehr gut",
    "gut", "ansprechend", "akzeptabel", "schlecht", "enttäuschend",
    # Romanian
    "excepțional", "exceptional", "superb", "minunat", "fabulos", "foarte bun", "bun", "plăcut", "acceptabil", "slab",
    # Polish
    "wyjątkowy", "znakomity", "wspaniały", "fantastyczny", "bardzo dobry", "dobry", "przyjemny",
    # Russian
    "превосходно", "великолепно", "потрясающе", "отлично", "очень хорошо", "хорошо", "достаточно хорошо", "плохо", "очень плохо",
    # French / Spanish / Italian
    "exceptionnel", "fabuleux", "très bien", "bien", "agréable", "décevant",
    "excepcional", "fantástico", "fabuloso", "muy bien", "agradable", "pobre",
    "eccezionale", "favoloso", "eccellente", "molto buono", "buono", "piacevole", "scarso",
}

_DATE_PREFIX_RE = re.compile(
    r"^(?:reviewed|stayed\s+in|stayed|отзив\s+от|престой\s+през|престой|дата\s+на\s+отзива)\s*:?\s*",
    re.IGNORECASE,
)

_REPLY_PREFIX_RE = re.compile(
    r"^(?:"
    r"property\s+response|hotel\s+response|"
    r"response\s+from\s+the\s+owner(?:\s+(?:a|an|\d+)\s+(?:minute|hour|day|week|month|year)s?\s+ago)?|"
    r"отговор\s+на\s+мястото\s+за\s+настаняване|отговор\s+от\s+обекта|"
    r"отговор\s+от\s+собственика(?:\s+преди\s+(?:\d+\s+)?(?:минут[аи]|час[а]?|дн[и]?|ден|седмиц[аи]|месец[аи]?|годин[аи]))?"
    r")\s*:?\s*",
    re.IGNORECASE,
)

_REPLY_TRAILING_CTA_RE = re.compile(
    r"(?:\.{2,3}|…)?\s*(?:continue\s+reading|read\s+more|show\s+less|see\s+less|"
    r"продължете\s+да\s+четете|прочетете\s+повече|вижте\s+повече|покажи\s+по-малко)\s*$",
    re.IGNORECASE,
)


def is_auto_generated_title(title: Optional[str]) -> bool:
    if not title:
        return True
    norm = re.sub(r"[\s.!?,:;]+", " ", str(title).lower()).strip()
    return not norm or norm in AUTO_GENERATED_TITLES


def clean_review_date(raw_text: Optional[str]) -> Optional[str]:
    if not raw_text:
        return None
    cleaned = re.sub(r"\s+", " ", str(raw_text)).strip()
    cleaned = _DATE_PREFIX_RE.sub("", cleaned).strip(" :·•-")
    return cleaned or None


def parse_nights_stayed(raw_text: Optional[str]) -> Optional[int]:
    if raw_text is None:
        return None
    if isinstance(raw_text, int):
        return raw_text if raw_text > 0 else None
    m = re.search(r"(\d+)", str(raw_text))
    if not m:
        return None
    val = int(m.group(1))
    return val if 1 <= val <= 365 else None


def clean_review_text(raw_text: Optional[str], strip_reply_prefix: bool = False) -> Optional[str]:
    if not raw_text:
        return None
    txt = re.sub(r"\s+", " ", str(raw_text)).strip()
    if strip_reply_prefix:
        txt = _REPLY_PREFIX_RE.sub("", txt).strip()
        txt = _REPLY_TRAILING_CTA_RE.sub("", txt).strip()
    if not txt or txt.lower() in _PLACEHOLDER_COMMENTS:
        return None
    return strip_pii(txt)


def count_words(text: Optional[str]) -> int:
    if not text:
        return 0
    return len(re.findall(r"\b\w+\b", str(text), re.UNICODE))


def make_review_fingerprint(rec: Dict[str, Any]) -> str:
    parts = [
        str(rec.get("Review_Date") or ""),
        str(rec.get("Stay_Date") or ""),
        str(rec.get("Guest_Score") if rec.get("Guest_Score") is not None else ""),
        str(rec.get("Guest_Country") or ""),
        str(rec.get("Room_Type") or "")[:40].lower(),
        str(rec.get("Nights_Stayed") or ""),
        str(rec.get("Review_Title") or "")[:60].lower(),
        str(rec.get("Review_Positive") or "")[:80].lower(),
        str(rec.get("Review_Negative") or "")[:80].lower(),
        str(rec.get("Review_General") or "")[:80].lower(),
    ]
    return "|".join(parts)


def sanitize_review_record(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Enforce GDPR Art. 5(1)(c) (no guest names/profiles, PII stripped) and compute text metrics."""
    pos = clean_review_text(raw.get("Review_Positive"))
    neg = clean_review_text(raw.get("Review_Negative"))
    gen = clean_review_text(raw.get("Review_General"))
    title = clean_review_text(raw.get("Review_Title"))
    reply = clean_review_text(raw.get("Hotel_Reply"), strip_reply_prefix=True)

    pos_wc = count_words(pos)
    neg_wc = count_words(neg)
    has_custom_title = bool(title and not is_auto_generated_title(title))
    has_text = 1 if (pos or neg or gen or has_custom_title) else 0
    has_reply = 1 if reply else 0

    def _norm_sub(val):
        if val is None:
            return None
        try:
            v = round(float(val), 2)
            return v if 0.0 <= v <= 10.0 else None
        except (TypeError, ValueError):
            return None

    guest_score = _norm_sub(raw.get("Guest_Score"))
    score_rooms = _norm_sub(raw.get("Review_Score_Rooms"))
    score_service = _norm_sub(raw.get("Review_Score_Service"))
    score_location = _norm_sub(raw.get("Review_Score_Location"))

    return {
        "Platform": raw.get("Platform", "Booking.com"),
        "Destination_Query": raw.get("Destination_Query", ""),
        "Destination_Category": raw.get("Destination_Category", ""),
        "Property_Name": raw.get("Property_Name"),
        "Property_URL": str(raw.get("Property_URL") or "").split("?")[0],
        "Review_Date": clean_review_date(raw.get("Review_Date")),
        "Stay_Date": clean_review_date(raw.get("Stay_Date")),
        "Guest_Score": guest_score,
        "Review_Score_Rooms": score_rooms,
        "Review_Score_Service": score_service,
        "Review_Score_Location": score_location,
        "Traveler_Type": clean_review_text(raw.get("Traveler_Type")),
        "Room_Type": clean_review_text(raw.get("Room_Type")),
        "Nights_Stayed": parse_nights_stayed(raw.get("Nights_Stayed")),
        "Guest_Country": clean_review_text(raw.get("Guest_Country")),
        "Review_Title": title,
        "Review_Positive": pos,
        "Review_Negative": neg,
        "Review_General": gen,
        "Hotel_Reply": reply,
        "Has_Hotel_Reply": has_reply,
        "Positive_Word_Count": pos_wc,
        "Negative_Word_Count": neg_wc,
        "Has_Text": has_text,
        "Scrape_Timestamp_UTC": raw.get("Scrape_Timestamp_UTC"),
    }


def aggregate_property_reviews(reviews: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute property-level ReviewExtreme managerial indicators for Sheet 1 (Data)."""
    n = len(reviews)
    if n == 0:
        return {
            "Reviews_Extracted_N": 0,
            "Reviews_With_Text_N": 0,
            "Hotel_Reply_Rate_Pct": None,
            "Negative_Mention_Rate_Pct": None,
            "Avg_Positive_Word_Count": None,
            "Avg_Negative_Word_Count": None,
            "Avg_Review_Rooms": None,
            "Avg_Review_Service": None,
            "Avg_Review_Location": None,
        }

    with_text = sum(1 for r in reviews if r.get("Has_Text") == 1)
    with_reply = sum(1 for r in reviews if r.get("Has_Hotel_Reply") == 1)
    with_neg = sum(1 for r in reviews if r.get("Review_Negative"))

    pos_wcs = [int(r.get("Positive_Word_Count") or 0) for r in reviews if r.get("Review_Positive")]
    neg_wcs = [int(r.get("Negative_Word_Count") or 0) for r in reviews if r.get("Review_Negative")]

    def _mean_col(col_name: str):
        vals = [float(r[col_name]) for r in reviews if r.get(col_name) is not None]
        return round(sum(vals) / len(vals), 2) if vals else None

    return {
        "Reviews_Extracted_N": n,
        "Reviews_With_Text_N": with_text,
        "Hotel_Reply_Rate_Pct": round((with_reply / n) * 100.0, 2),
        "Negative_Mention_Rate_Pct": None if any(r.get("Platform") == "Google Maps" for r in reviews) else round((with_neg / n) * 100.0, 2),
        "Avg_Positive_Word_Count": round(sum(pos_wcs) / len(pos_wcs), 2) if pos_wcs else None,
        "Avg_Negative_Word_Count": round(sum(neg_wcs) / len(neg_wcs), 2) if neg_wcs else None,
        "Avg_Review_Rooms": _mean_col("Review_Score_Rooms"),
        "Avg_Review_Service": _mean_col("Review_Score_Service"),
        "Avg_Review_Location": _mean_col("Review_Score_Location"),
    }


class ReviewCheckpointManager:
    """Crash-safe line-by-line JSONL checkpoint for ReviewExtreme guest reviews."""

    def __init__(self, checkpoint_path: Path):
        self.path = Path(checkpoint_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load_grouped(self) -> Dict[str, List[Dict[str, Any]]]:
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        seen_per_url: Dict[str, set] = {}
        if not self.path.exists():
            return grouped
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                url = rec.get("Property_URL")
                if not url:
                    continue
                if rec.get("_zero_reviews_marker"):
                    grouped.setdefault(url, [])
                    continue
                fp = make_review_fingerprint(rec)
                seen = seen_per_url.setdefault(url, set())
                if fp not in seen:
                    seen.add(fp)
                    grouped.setdefault(url, []).append(rec)
        return grouped

    def append_property_reviews(self, property_url: str, reviews: List[Dict[str, Any]]) -> None:
        clean_url = property_url.split("?")[0]
        with open(self.path, "a", encoding="utf-8") as f:
            if not reviews:
                f.write(json.dumps({"Property_URL": clean_url, "_zero_reviews_marker": True}, ensure_ascii=False) + "\n")
                return
            for rec in reviews:
                clean_rec = {k: v for k, v in rec.items() if not k.startswith("_")}
                clean_rec["Property_URL"] = clean_url
                f.write(json.dumps(clean_rec, ensure_ascii=False) + "\n")

    def save_all(self, reviews_by_url: Dict[str, List[Dict[str, Any]]]) -> None:
        with open(self.path, "w", encoding="utf-8") as f:
            for url, reviews in reviews_by_url.items():
                clean_url = url.split("?")[0]
                if not reviews:
                    f.write(json.dumps({"Property_URL": clean_url, "_zero_reviews_marker": True}, ensure_ascii=False) + "\n")
                    continue
                for rec in reviews:
                    clean_rec = {k: v for k, v in rec.items() if not k.startswith("_")}
                    clean_rec["Property_URL"] = clean_url
                    f.write(json.dumps(clean_rec, ensure_ascii=False) + "\n")
