# Contributing to ScienceExtreme

Thank you for your interest in contributing to **ScienceExtreme**! Contributions from researchers, data scientists, and software developers are warmly welcome—whether you are reporting a bug, updating DOM selectors, adding a new tourism/hospitality data connector, expanding tests, or improving documentation.

All participants are expected to follow our [Code of Conduct](CODE_OF_CONDUCT.md).

---

## 1. Local Development Setup

ScienceExtreme supports **Python 3.10, 3.11, and 3.12** on both **Linux** and **Windows**.

```bash
git clone https://github.com/bobiminchev-ops/ScienceExtreme.git
cd ScienceExtreme

# Create and activate a virtual environment (recommended)
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows (cmd):
.venv\Scripts\activate

# Install in editable mode with headless API + dev test dependencies
pip install -e ".[all,dev]"
```

Optional extras:
* `pip install -e ".[dev]"` — minimal headless install (direct API connectors + `pytest` and `pytest-cov`)
* `pip install -e ".[docs]"` — adds MkDocs Material and `mkdocstrings` for building documentation locally
* `pip install -e ".[browser]"` — adds Playwright & BeautifulSoup4 for Booking.com and Google Maps
* `pip install -e ".[gui]"` — adds CustomTkinter & Pillow for the desktop GUI
* `pip install -e ".[all,dev]"` — installs all runtime and test dependencies

---

## 2. Running Verification Tests

All pull requests must pass both offline test suites with zero failures and zero `SyntaxWarning`s:

```bash
# 1. Public Python API & CLI unit tests with coverage (pytest)
pytest -v --cov=scienceextreme --cov-report=term-missing tests/

# 2. Core regression & connector offline self-test suite
python test_core.py --dry-run

# 3. CLI smoke checks
scienceextreme --version
scienceextreme list
scienceextreme info eurostat_tourism
```

GitHub Actions automatically runs this full matrix across **Ubuntu Linux** and **Windows** for Python **3.10, 3.11, and 3.12** (see `.github/workflows/tests.yml`).

---

## 3. Architecture & Coding Standards

ScienceExtreme enforces a strict four-layer modular separation:

* `scienceextreme/` — Public Python API (`api.py`, `__init__.py`) and CLI (`cli.py`).
* `core/` — Platform-agnostic scientific engine (`engine.py`), GDPR/TDM compliance (`compliance.py`), RegEx classifiers (`classifiers.py`), checkpointing (`checkpoint.py`), ReviewExtreme (`review_extreme.py`), 4-tier geo-scope (`geo_scope.py`), and Excel/CSV exporter (`exporter.py`).
* `connectors/` — Independent platform plugins inheriting `BaseConnector` (`connectors/base_connector.py`), registered in `connectors/registry.py`.
* `gui/`, `config/`, `locales/` — Optional CustomTkinter desktop UI, JSON configuration dictionaries, and bilingual (`bg.json` / `en.json`) localization files.

Key engineering conventions:
1. **Headless-safe imports:** Keep `playwright`, `bs4`, and `customtkinter` lazy-imported inside execution methods so `import scienceextreme` and offline tests run cleanly on headless Linux environments without browser or display dependencies.
2. **SPSS/R/Python clean numeric exports:** Never write text placeholders such as `"N/A"` or `"TRUE_NULL"` into numeric columns—store missing values as `None`/`NaN` and record reasons in `Missing_Fields_Audit`.
3. **Privacy by Design (GDPR Art. 5(1)(c)):** Never collect guest personal names or private identifiers; strip emails and phone numbers at parser level.
4. **Bilingual locale parity:** Any GUI key added to `locales/en.json` must also be added to `locales/bg.json` (verified automatically by `test_core.py`).
5. **UTF-8 everywhere:** Read and write all text/JSON/CSV files with explicit `encoding="utf-8"` (or `utf-8-sig` for SPSS/Excel CSVs), and avoid unescaped backslashes in regular expressions or JS strings (use raw strings `r"..."`).

---

## 4. Adding a New Data Connector

Start from `connectors/_template/`:

1. Create a new package under `connectors/<platform_id>/` with `connector.py` and externalized `selectors.json` or `catalog.json`.
2. Subclass `BaseConnector` and implement `get_capabilities()`, `get_selectors()`, `discover_urls()`, `extract_property()`, and `extract_country_code()`.
3. Register the new connector in `connectors/registry.py` and add its metadata entry in `scienceextreme/api.py` (`_CONNECTOR_SPECS`).
4. Add deterministic offline unit tests (using synthetic fixtures/mocks—never live network calls in CI) under `tests/`.

---

## 5. Submitting a Pull Request

1. Fork the repository and create a descriptive feature branch (e.g., `feat/oecd-filter-option` or `fix/booking-selector`).
2. Keep pull requests focused on a single feature, bug fix, or documentation update.
3. Update docstrings, `README.md` / `README_BG.md` (if user-facing), and `CHANGELOG.md` under `[Unreleased]`.
4. Confirm that `pytest -v tests/` and `python test_core.py --dry-run` pass locally.
5. Open a pull request describing the motivation, methodology/schema impact, and test coverage.

---

## 6. Reporting Issues

Please open a [GitHub Issue](https://github.com/bobiminchev-ops/ScienceExtreme/issues) and include:
* Operating system and Python version (`python --version`)
* ScienceExtreme version (`scienceextreme --version`)
* Target connector and minimal reproducible steps (or anonymized error traceback)

---

## 7. Use of Generative AI Tools

ScienceExtreme welcomes responsible, transparent use of generative AI tools (LLMs) while upholding human accountability and scientific software quality (aligned with the [pyOpenSci](https://www.pyopensci.org/) and [JOSS](https://joss.theoj.org/) policies):

* **Human review is mandatory:** Any code, tests, or documentation drafted with the assistance of generative AI must be carefully reviewed, understood, and tested locally by a human contributor before opening a pull request. Unreviewed machine-generated submissions will not be accepted.
* **Transparency and disclosure:** Pull requests containing substantial AI-assisted code, tests, or documentation should briefly disclose which parts were AI-assisted, the approximate scope, and how the contributor verified correctness.
* **Human-written communication:** Issue discussions and pull request reviews should be written directly by a human. Using LLMs strictly for translation or grammar checking is welcome, as honest and clear human communication is valued over polished phrasing.
* **Maintainer accountability:** Maintainers retain full responsibility for architectural decisions, scientific validity, GDPR/TDM compliance, and long-term maintenance of the package.
