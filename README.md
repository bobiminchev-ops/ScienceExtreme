![ScienceExtreme — Scientific Research Platform for Hospitality, Tourisum & Academic Data](assets/banner.jpg)

# ScienceExtreme — Scientific Research Platform for Hospitality, Tourisum & Academic Data

[![Downloads](https://img.shields.io/github/downloads/bobiminchev-ops/ScienceExtreme/total?style=for-the-badge&logo=github&label=DOWNLOADS&color=0891B2)](https://github.com/bobiminchev-ops/ScienceExtreme/releases)

[![Download Latest](https://img.shields.io/github/v/release/bobiminchev-ops/ScienceExtreme?style=for-the-badge&logo=github&logoColor=white&label=DOWNLOAD%20LATEST&labelColor=238636&color=2ea44f)](https://github.com/bobiminchev-ops/ScienceExtreme/releases/latest)


[![DOI](https://img.shields.io/badge/DOI-10.5281%2Fzenodo.25038094-blue)](https://doi.org/10.5281/zenodo.25038094) [![CI Tests](https://github.com/bobiminchev-ops/ScienceExtreme/actions/workflows/tests.yml/badge.svg)](https://github.com/bobiminchev-ops/ScienceExtreme/actions/workflows/tests.yml) [![Docs](https://github.com/bobiminchev-ops/ScienceExtreme/actions/workflows/docs.yml/badge.svg)](https://bobiminchev-ops.github.io/ScienceExtreme/) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

*Българска версия / Bulgarian README:* [`README_BG.md`](README_BG.md) | *Online Documentation:* [`bobiminchev-ops.github.io/ScienceExtreme`](https://bobiminchev-ops.github.io/ScienceExtreme/)

**ScienceExtreme** is an open-source, bilingual (**English / Bulgarian**) Python research package, CLI, and desktop GUI developed by **Boris G. Minchev** (`GTBM LABS`, ORCID: [`0009-0006-5773-6651`](https://orcid.org/0009-0006-5773-6651)). It unifies **11 empirical tourism, hospitality, and academic publishing data sources**—combining direct official statistical APIs with Playwright-based OTA extraction—into standardized, SPSS/R/Python-ready `pandas.DataFrame` objects, multi-sheet Excel (`.xlsx`), and CSV (`UTF-8-SIG`) research packages with automated Codebooks, Audit Logs, and reproducible Methodology Summaries.

## Official Demo Video

Watch the 2.5-minute demonstration of **ScienceExtreme v2.0.0**, featuring a live **Eurostat Tourism** extraction across all 6 Bulgarian NUTS 2 regions (2016–2026): **10/10 API requests completed in 25 seconds, yielding 5,403 observations with 0 errors** and an analysis-ready Excel/CSV export.

[![ScienceExtreme v2.0.0 Official Demo](https://img.youtube.com/vi/70firjZpxfo/hqdefault.jpg)](https://youtu.be/70firjZpxfo)

▶️ **Watch on YouTube:** https://youtu.be/70firjZpxfo

---

## Integrated Data Sources (11 Platforms)

| \# | Platform (`connector_id`) | Access Mode | Core Research Data |
| --- | --- | --- | --- |
| 1 | **Booking.com** (`booking`, + *ReviewExtreme*) | Playwright (Clean-Room) | Property supply attributes, ADR (EUR), guest subscores, RegEx classifiers (Virtual Reception & Urban/Vacation SR), full-history guest reviews & hotel replies |
| 2 | **Google Maps** (`google_maps`, + *ReviewExtreme*) | Playwright (Dedicated Chrome Profile) | Place profiles, WGS84 GPS coordinates, official websites, guest reviews, hotel subscores (Rooms/Service/Location) & owner replies |
| 3 | **Eurostat Aviation** (`eurostat_aviation`) | Direct REST API (JSON-stat 2.0, zero-browser) | Monthly & annual airport traffic (`avia_tf_apal`, `avia_paoa`), cargo, charter/scheduled split, `SCI_summer` & `SCI_winter` |
| 4 | **Eurostat Tourism** (`eurostat_tourism`) | Direct REST API (JSON-stat 2.0, zero-browser) | Monthly nights, arrivals, ALOS, bed/bedroom occupancy (`tour_occ_*`), NUTS 3/2 regional panels & online platforms triangulation (`tour_ce_*`: Airbnb/Booking/Expedia) |
| 5 | **Eurostat Business & Cities** (`eurostat_business`) | Direct REST API (JSON-stat 2.0, zero-browser) | NUTS 3 business demography (`bd_hgnace_r`, `bd_size_r`), regional GDP/GVA/employment (`nama_10r_3*`) & City Statistics (`urb_*`) |
| 6 | **NTR Bulgaria** (`ntr_bulgaria`) | Direct JSON API + Detail Cards (zero-browser) | Official Bulgarian National Tourism Register census (\~42,000 properties), rooms, beds, Owner/Operator EIK, `Owner_Equals_Operator` principal-agent indicator |
| 7 | **NSI Bulgaria** (`nsi_bulgaria`) | Direct Open Data CSV (`cp1251`, zero-browser) | Monthly & annual accommodation activity across 28 NUTS 3 provinces (`ID=1363`, incl. revenues in BGN & EUR @ 1.95583), wages, enterprises, fixed assets & 265-municipality population |
| 8 | **OECD Tourism** (`oecd_tourism`) | Direct SDMX REST API (zero-browser) | All 7 `OECD.CFE.TOU` dataflows: Inbound, Domestic, Outbound, TSA GDP/GVA/Employment shares, Receipts, Internal Expenditure & Enterprises |
| 9 | **EU Tourism Dashboard** (`eu_tourism_dashboard`) | Direct UDP v2 CSV API (zero-browser) | All 36 official indicators across 4 EU policy pillars (*Green*, *Digital*, *Socio-Economic Resilience*, *Basic Descriptors*) at NUTS 0, NUTS 2 & NUTS 3 |
| 10 | **NACID RAS** (`nacid_ras`) | Direct HTTPS JSON API (zero-browser) | Bulgarian Register of Academic Staff publications, v2.1 ISSN/ISBN metadata audit, GDPR SHA-256 profile hashing, `Catalog_Venues` & interactive **Used Journals** GUI browser |
| 11 | **NACID NRS** (`nacid_nrs`) | Direct HTTPS JSON API + 503-Safe Cache (zero-browser) | Bulgarian National Reference List of peer-reviewed journals (`nrs.nacid.bg`), availability probe, atomic `nrs_cache.json` fallback & RAS cross-check bridge |

---

## Installation (`pip` — Linux & Windows)

Requires **Python 3.10–3.12**.

```bash
# Headless installation (all 9 zero-browser API connectors + pandas/openpyxl)
pip install git+https://github.com/bobiminchev-ops/ScienceExtreme.git

# Or from a local clone with optional extras:
git clone https://github.com/bobiminchev-ops/ScienceExtreme.git
cd ScienceExtreme

pip install -e .               # Headless API core only
pip install -e ".[browser]"    # + Playwright & BeautifulSoup4 (Booking.com / Google Maps)
pip install -e ".[gui]"        # + CustomTkinter desktop GUI
pip install -e ".[docs]"       # + MkDocs Material documentation tools
pip install -e ".[all,dev]"    # Full installation + pytest & coverage
```

---

## Quick Start

### 1. Public Python API (Scripts & Jupyter Notebooks)

```python
import scienceextreme as se

# Inspect all 11 registered connectors and platform capabilities
print(se.list_connectors())
info = se.describe_connector("eurostat_tourism")
print(info["datasets"], info["tables"])

# Fetch directly as a pandas DataFrame (zero browser required)
df = se.fetch(
    "eurostat_tourism",
    destinations=["BG", "BG341"],
    start_year=2022,
    end_year=2025,
)

# Retrieve all generated tables (monthly, regional, sci) as a dict of DataFrames
tables = se.fetch(
    "eurostat_tourism",
    destinations=["BG", "BG341"],
    start_year=2022,
    end_year=2025,
    return_all_tables=True,
)

# Export the complete scientific research package (.xlsx, UTF-8-SIG .csv, Methodology_Summary.txt)
exported = se.export_package(
    "eurostat_aviation",
    destinations=["BG_LBBG", "BG_LBWN"],
    output_dir="outputs",
    start_year=2020,
    end_year=2025,
    language="en",
)
```

Run the self-contained example script (offline or live):

```bash
python examples/quickstart_api.py --offline
python examples/quickstart_api.py --live eurostat_tourism
```

### 2. Command-Line Interface (CLI) & Desktop GUI

```bash
scienceextreme --version
scienceextreme list
scienceextreme info eurostat_tourism

# Launch the bilingual CustomTkinter desktop GUI (requires `.[gui]`)
scienceextreme-gui
# or: python main.py
```

### 3. Run Offline Verification Tests

```bash
pytest -v --cov=scienceextreme --cov-report=term-missing tests/
python test_core.py --dry-run
```

### 4. Build Standalone Windows `.exe`

Double-click `build_exe.bat` or run:

```bash
pip install pyinstaller
python build/build_exe.py
```

The portable executable is generated at `dist/ScienceExtreme.exe` (\~55–85 MB; uses native Windows Chrome or Edge without bundling a 300 MB browser).

---

## Scientific Validity & Compliance

* **Methodological Framework:** Implements the 3-stage validity protocol of Boegershausen et al. (2022), Han & Anderson (2021), Landers et al. (2016), and Krotov et al. (2020).
* **Privacy by Design (GDPR Art. 5(1)(c)):** Guest personal names are never collected; emails and phone numbers are stripped at parser level; optional property anonymization with separate confidential key (`Anonymization_Key_CONFIDENTIAL.xlsx`).
* **EU Scientific TDM:** Built for non-commercial academic research under Article 3 of Directive (EU) 2019/790.
* **SPSS/R/Python Clean Output:** Missing/confidential numeric values are stored as true blank cells (`NaN`), never string placeholders.

---

## Community, Contributing & Changelog

* **Contributing Guide:** [`CONTRIBUTING.md`](CONTRIBUTING.md)
* **Code of Conduct:** [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md)
* **Changelog:** [`CHANGELOG.md`](CHANGELOG.md)

---

## How to Cite

If you use **ScienceExtreme** in academic research, dissertations, or publications, please cite it using `CITATION.cff` or:

> Minchev, B. G. (2026). *ScienceExtreme (Version 2.1.0)* \[Computer software\]. Zenodo. https://doi.org/10.5281/zenodo.25038094

* **Concept DOI (all versions):** `10.5281/zenodo.25038094`

## License

Released under the **MIT License** — see [`LICENSE`](LICENSE) for details.
