# Changelog

All notable changes to **ScienceExtreme** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## \[Unreleased\] — `2.1.0.dev0`

### Added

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