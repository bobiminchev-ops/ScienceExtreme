# Methodology, GDPR & Output Package

## 3-Stage Scientific Validity Framework

ScienceExtreme implements the web-data extraction and reporting protocol synthesized from **Boegershausen et al. (2022)**, **Han & Anderson (2021)**, **Landers et al. (2016)**, and **Krotov et al. (2020)**:

1. **Stage 1 — Pre-Extraction Scoping & Compliance:** Defines the target platform, geographic scope (4-tier geo-scope validation), date window, optional property anonymization, and legal TDM scope.
2. **Stage 2 — Controlled Clean-Room Collection:** Launches isolated browser contexts without cached cookies (`playwright` connectors), applies rate-limiting jitter and retry logic, appends every record incrementally to checkpoint files (`_checkpoint.jsonl`), and records missing-field causes (`TRUE_NULL` vs. `EXTRACTION_ERROR`).
3. **Stage 3 — Post-Collection Auditing & Packaging:** Generates SPSS/R/Python-ready tabular datasets, a random 5% manual verification sample (`Ground_Truth_Audit_5pct`, minimum 50 rows where available), a dynamic `Codebook`, an `Audit_Log`, and a reproducible `Methodology_Summary.txt`.

## Privacy by Design & Legal Basis

* **GDPR Art. 5(1)(c) Data Minimization:** Guest personal names and private identifiers are never collected; email addresses and phone numbers are stripped at parser level; NACID RAS replaces personal researcher identifiers with opaque SHA-256 `Profile_Hash` digests so zero PII is persisted.
* **Confidential Anonymization Mode:** When anonymization is enabled, property names and URLs are replaced with opaque identifiers in the public dataset (including `Ground_Truth_Audit_5pct`) while the mapping is stored separately in `Anonymization_Key_CONFIDENTIAL.xlsx`.
* **EU Scientific TDM:** Designed for non-commercial academic research under Article 3 of Directive (EU) 2019/790.

## Geo-Scope & Numeric Data Hygiene

* **4-Tier Geo-Scope Auditing:** URL country-code and geographic checks flag records as `OK`, `DIRECT_URL`, `FOREIGN_REDIRECT`, or `RADIUS_CHECK` to protect sample validity against OTA radius expansion or redirects.
* **True Blank Missing Values:** Missing or confidential numeric values are stored as empty/`NaN` cells rather than string placeholders such as `"N/A"` or `"TRUE_NULL"`, keeping numeric types clean upon import into SPSS, R, and Python. Audit classifications remain preserved in `Missing_Fields_Audit`.
* **Cross-Platform Rating Normalization:** Native platform ratings are normalized to `Overall_Rating_Norm_10` (0–10 scale) using each connector's `rating_scale_max`.

## Standardized Output Package

Each session writes its artifacts into a timestamped folder (`ScienceExtreme_YYYYMMDD_HHMMSS/`, strictly `.xlsx`, `.csv`, and `.txt`):

| File | Description |
|---|---|
| `Dataset_Unified.xlsx` | Multi-sheet workbook containing `Data`, `ReviewExtreme_Reviews` (when enabled, linked by `Record_ID`), `Ground_Truth_Audit_5pct`, `Codebook`, and `Audit_Log` |
| `Dataset_Unified.csv` | Analysis-ready `UTF-8-SIG` CSV export with clean numeric columns |
| `ReviewExtreme_Reviews.csv` | Relational review-level `UTF-8-SIG` CSV (when ReviewExtreme is active) |
| `Anonymization_Key_CONFIDENTIAL.xlsx` | Generated only when anonymization is enabled; keep separate from public/blind-review files |
| `Methodology_Summary.txt` | Session summary containing exact extraction parameters, counts, and APA 7 references (EN or BG) |

*(API connectors emit tailored domain-specific companions alongside the unified Excel workbook and methodology summary, such as monthly/annual Eurostat panels and the 6-sheet NACID RAS `Catalog_Venues` publication audit package.)*

## Methodological Note on Booking.com Review Streams

Empirical testing on high-volume Booking.com properties shows that Booking.com can serve **session-level A/B variants** on the same property URL: one clean session may receive only written textual reviews (`Has_Text = 100%`) spanning the full multi-year window, whereas another clean session receives the full stream including score-only ratings.

Because written reviews can exhibit self-selection bias relative to score-only ratings, researchers should always inspect and report `Review_Count`, `Reviews_Extracted_N`, and `Reviews_With_Text_N` separately—as well as the chronological date span—before interpreting a gap between header rating count and extracted rows as a pagination failure.
