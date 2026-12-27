# Changelog

All notable changes to **ScienceExtreme** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## \[2.1.0\] — 2026-12-27

* **Zenodo Concept DOI (resolves to latest version):** `10.5281/zenodo.25038094`

### Added

* **Platform #10 — NACID RAS (`connectors/nacid_ras/`):** Direct HTTPS JSON API connector for the Bulgarian Register of Academic Staff (`ras.nacid.bg`) with externalized `config/nacid_areas.json` (6 default research areas), Parser v2.1 (ISSN/ISBN-10/ISBN-13 modulo checksums, glued ISSN recovery, anomaly flags), GDPR Privacy by Design (SHA-256 `Profile_Hash`, zero PII persisted), `checkpoint_profiles.jsonl` offline reprocessing, and 6-sheet Excel export (`Catalog_Venues`, `Cleaned_Publications`, `Audit_Summary_By_Area`, `Error_Flags_Overview`, `Codebook`, `Audit_Log`).
* **Platform #11 — NACID NRS (`connectors/nacid_nrs/`):** Direct HTTPS JSON API connector for the Bulgarian National Reference List (`nrs.nacid.bg`) with `probe_availability()` protecting existing `nrs_cache.json` byte-for-byte during `HTTP 503` or maintenance HTML outages, atomic cache writes, automatic fallback, and direct cross-check compatibility with `nacid_ras`.
* **Interactive Used Journals Browser (`gui/tabs/tab_journals.py` & `core/nacid_catalog_browser.py`):** Dedicated Tab 6 (**6. Used Journals / 6. Ползвани списания**) with live filtering by Research Area (PN), ISSN/ID, minimum MNI count, minimum publications, declared indexing claims, and NRS status, plus clickable column sorting, KPI strip, selected-journal inspector with one-click ISSN copy, and filtered `.xlsx`/`.csv` export.
* **NACID GUI Panels, HiDPI Badges & UX Enhancements:** Added dedicated NACID RAS and NRS panels in Tab 1 (including live `Probe nrs.nacid.bg` button and confirmation dialog before live RAS runs), 4 transparent RGBA HiDPI badges (`340×96`) in `assets/platforms/`, searchable `ScrollableDropdownCombo` with scrollbar and mousewheel support, multi-select append mode across tabs, and cross-platform tab mousewheel scrolling.
* **Expanded Offline Test Suite (113+ tests):** Added offline unit tests for EN/BG locale synchronization (`tests/test_locales.py`), JSON configs & RegEx classifiers (`tests/test_configs.py`), packaging/citation metadata (`tests/test_metadata.py`), exporter/GDPR anonymization (`tests/test_exporter.py`), NACID RAS (`tests/test_nacid_ras.py`), NACID NRS (`tests/test_nacid_nrs.py`), NACID GUI/badges (`tests/test_gui_nacid.py`), and Used Journals browser (`tests/test_journals_browser.py`).

* **Modern Python Packaging (`pyproject.toml`):** Standard `pip`-installable package layout with SPDX MIT license metadata and optional dependency groups (`[browser]`, `[gui]`, `[docs]`, `[all]`, `[dev]`) enabling lightweight headless Linux installation.
* **Public Python API (`scienceextreme.api`):** Added researcher-friendly programmatic entry points exported at top level (`import scienceextreme as se`):
  * `se.describe_connector()` — returns structured capabilities, dataset/dataflow/indicator codes, output table names, and default options for all 9 connectors.
  * `se.build_session_config()` — validates and builds `ScienceExtremeEngine` session configurations from keyword arguments.
  * `se.fetch()` and `se.async_fetch()` — directly retrieves data as `pandas.DataFrame` (or a dictionary of all exported tables via `return_all_tables=True`), compatible with both Python scripts and Jupyter Notebooks.
  * `se.export_package()` and `se.async_export_package()` — exports the full scientific research package (`.xlsx`, `UTF-8-SIG .csv`, `Methodology_Summary_*.txt`).
* **Command-Line Interface (`scienceextreme/cli.py`):** Added console entry points `scienceextreme --version`, `scienceextreme list`, `scienceextreme info <connector_id>`, and `scienceextreme-gui`.
* **Documentation Site & GitHub Pages (`mkdocs.yml`, `docs/`):** Added MkDocs Material documentation with `mkdocstrings` API reference and automated GitHub Actions deployment workflow (`.github/workflows/docs.yml`).
* **Cross-Platform CI Matrix & `pytest` Coverage Suite:** Expanded `.github/workflows/tests.yml` to run across `ubuntu-latest` and `windows-latest` on Python 3.10, 3.11, and 3.12 with `pytest-cov` coverage reporting and offline API/CLI unit tests (`tests/test_api.py`).
* **Community, Governance & Examples:** Added `CONTRIBUTING.md` (including GenAI usage policy), `CODE_OF_CONDUCT.md`, `CHANGELOG.md`, `examples/quickstart_api.py`, and `examples/quickstart_bg.py`; updated `README.md`, `README_BG.md`, and `docs/installation.md`.

### Fixed

* Prevented anonymization leaks in `Ground_Truth_Audit_5pct` when property anonymization is enabled (`core/exporter.py`).
* Resolved `SyntaxWarning` (`invalid escape sequence '\d'`) in `connectors/booking/connector.py`.
* Added built-in UTF-8 console reconfiguration (`sys.stdout` / `sys.stderr`) in `scienceextreme/cli.py` and `test_core.py` alongside `PYTHONUTF8=1` in CI to prevent `UnicodeEncodeError` on legacy Windows codepages (`cp1252`).
* Polished API docstrings for clean `mkdocstrings` rendering and updated `.gitignore`.
* Replaced intermittent Zenodo SVG badge with a Shields.io Concept DOI badge (`10.5281/zenodo.25038094`) and clarified desktop GUI wording in `README.md` and `README_BG.md`.

---

## \[2.0.0\] — 2026-12-10

* **Zenodo Version DOI:** `10.5281/zenodo.25038095` (Concept DOI: `10.5281/zenodo.25038094`)

### Added

* First full public open-source release unifying **9 tourism and hospitality data platforms**: Booking.com (+ *ReviewExtreme*), Google Maps (+ *ReviewExtreme*), Eurostat Aviation, Eurostat Tourism, Eurostat Business & Cities, NTR Bulgaria (НТР), NSI Bulgaria (НСИ), OECD Tourism (SDMX), and EU Tourism Dashboard (EC / JRC UDP v2).
* Bilingual (EN/BG) CustomTkinter 5-tab desktop GUI with standalone Windows executable build script (`build/build_exe.py`).
* Automated scientific output packages (`.xlsx` with `Codebook` & `Audit_Log`, `UTF-8-SIG .csv`, `Methodology_Summary.txt`), 4-tier geo-scope compliance, GDPR Art. 5(1)(c) data minimization, and `CITATION.cff`.