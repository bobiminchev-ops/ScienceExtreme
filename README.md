# ScienceExtreme v2.0.0 — Scientific Research Platform for Hospitality & Tourism

[![GitHub Downloads](https://img.shields.io/github/downloads/bobiminchev-ops/ScienceExtreme/total?style=for-the-badge&logo=github&logoColor=white&label=DOWNLOADS&color=2ea44f)](https://github.com/bobiminchev-ops/ScienceExtreme/releases/latest)
----------------------------------------------------

[![Download Latest](https://img.shields.io/badge/DOWNLOAD_LATEST-v2.0.0_WINDOWS_.EXE-2ea44f?style=for-the-badge&logo=github&logoColor=white&labelColor=238636)](https://github.com/bobiminchev-ops/ScienceExtreme/releases/latest)

[![DOI](https://zenodo.org/badge/github/1490930952.svg)](https://doi.org/10.5281/zenodo.25038094) [![CI Tests](https://github.com/bobiminchev-ops/ScienceExtreme/actions/workflows/tests.yml/badge.svg)](https://github.com/bobiminchev-ops/ScienceExtreme/actions/workflows/tests.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**ScienceExtreme** is an open-source, bilingual (**English / Bulgarian**) desktop research platform developed by **Boris G. Minchev** (`GTBM LABS`, ORCID: [`0009-0006-5773-6651`](https://orcid.org/0009-0006-5773-6651)). Built on Python, Playwright, and CustomTkinter, it unifies **9 empirical tourism and hospitality data sources** into standardized, SPSS/R/Python-ready Excel (`.xlsx`) and CSV (`UTF-8-SIG`) research packages with automated Codebooks, Audit Logs, and reproducible Methodology Summaries.

## Official Demo Video

Watch the 2.5-minute demonstration of **ScienceExtreme v2.0.0**, featuring a live **Eurostat Tourism** extraction across all 6 Bulgarian NUTS 2 regions (2016–2026): **10/10 API requests completed in 25 seconds, yielding 5,403 observations with 0 errors** and an analysis-ready Excel/CSV export.

[![ScienceExtreme v2.0.0 Official Demo](https://img.youtube.com/vi/70firjZpxfo/hqdefault.jpg)](https://youtu.be/70firjZpxfo)

▶️ **Watch on YouTube:** https://youtu.be/70firjZpxfo

---

## Integrated Data Sources (9 Platforms)

| # | Platform | Access Mode | Core Research Data |
|---|---|---|---|
| 1 | **Booking.com** (+ *ReviewExtreme*) | Playwright (Clean-Room) | Property supply attributes, ADR (EUR), guest subscores, RegEx classifiers (Virtual Reception & Urban/Vacation SR), full-history guest reviews & hotel replies |
| 2 | **Google Maps** (+ *ReviewExtreme*) | Playwright (Dedicated Chrome Profile) | Place profiles, WGS84 GPS coordinates, official websites, guest reviews, hotel subscores (Rooms/Service/Location) & owner replies |
| 3 | **Eurostat Aviation** | Direct REST API (JSON-stat 2.0) | Monthly & annual airport traffic (`avia_tf_apal`, `avia_paoa`), cargo, charter/scheduled split, `SCI_summer` & `SCI_winter` |
| 4 | **Eurostat Tourism** | Direct REST API (JSON-stat 2.0) | Monthly nights, arrivals, ALOS, bed/bedroom occupancy (`tour_occ_*`), NUTS 3/2 regional panels & online platforms triangulation (`tour_ce_*`: Airbnb/Booking/Expedia) |
| 5 | **Eurostat Business & Cities** | Direct REST API (JSON-stat 2.0) | NUTS 3 business demography (`bd_hgnace_r`, `bd_size_r`), regional GDP/GVA/employment (`nama_10r_3*`) & City Statistics (`urb_*`) |
| 6 | **NTR Bulgaria (НТР)** | Direct JSON API + Detail Cards | Official Bulgarian National Tourism Register census (~42,000 properties), rooms, beds, Owner/Operator EIK, `Owner_Equals_Operator` principal-agent indicator |
| 7 | **NSI Bulgaria (НСИ)** | Direct Open Data CSV (`cp1251`) | Monthly & annual accommodation activity across 28 NUTS 3 provinces (`ID=1363`, incl. revenues in BGN & EUR @ 1.95583), wages, enterprises, fixed assets & 265-municipality population |
| 8 | **OECD Tourism (ОИСР)** | Direct SDMX REST API | All 7 `OECD.CFE.TOU` dataflows: Inbound, Domestic, Outbound, TSA GDP/GVA/Employment shares, Receipts, Internal Expenditure & Enterprises |
| 9 | **EU Tourism Dashboard (EC / JRC)** | Direct UDP v2 CSV API | All 36 official indicators across 4 EU policy pillars (*Green*, *Digital*, *Socio-Economic Resilience*, *Basic Descriptors*) at NUTS 0, NUTS 2 & NUTS 3 |

---

## Scientific Validity & Compliance

* **Methodological Framework:** Implements the 3-stage validity protocol of Boegershausen et al. (2022), Han & Anderson (2021), Landers et al. (2016), and Krotov et al. (2020).
* **Privacy by Design (GDPR Art. 5(1)(c)):** Guest personal names are never collected; emails and phone numbers are stripped at parser level; optional property anonymization with separate confidential key (`Anonymization_Key_CONFIDENTIAL.xlsx`).
* **EU Scientific TDM:** Built for non-commercial academic research under Article 3 of Directive (EU) 2019/790.
* **SPSS/R/Python Clean Output:** Missing/confidential numeric values are stored as true blank cells (`NaN`), never string placeholders.

---

## Quick Start

### 1. Run from Python Source
```bash
pip install -r requirements.txt
python main.py
```

### 2. Run Offline Verification Tests
```bash
python test_core.py --dry-run
```

### 3. Build Standalone Windows `.exe`
Double-click `build_exe.bat` or run:
```bash
pip install pyinstaller
python build/build_exe.py
```
The portable executable is generated at `dist/ScienceExtreme.exe` (~55–65 MB; uses native Windows Chrome or Edge without bundling a 300 MB browser).

---

## How to Cite

If you use **ScienceExtreme** in academic research, dissertations, or publications, please cite it using `CITATION.cff` or:

> Minchev, B. G. (2026). *ScienceExtreme (Version 2.0.0)* [Computer software]. Zenodo. https://doi.org/10.5281/zenodo.25038095

* **Version 2.0.0 DOI:** `10.5281/zenodo.25038095`
* **Concept DOI (all versions):** `10.5281/zenodo.25038094`

## License

Released under the **MIT License** — see [`LICENSE`](LICENSE) for details.
