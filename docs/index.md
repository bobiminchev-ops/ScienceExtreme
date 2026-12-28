![ScienceExtreme — Scientific Research Platform for Hospitality, Tourism & Academic Data](https://raw.githubusercontent.com/bobiminchev-ops/ScienceExtreme/main/assets/banner.jpg)

# ScienceExtreme

[![DOI](https://img.shields.io/badge/DOI-10.5281%2Fzenodo.25038094-blue)](https://doi.org/10.5281/zenodo.25038094) [![CI Tests](https://github.com/bobiminchev-ops/ScienceExtreme/actions/workflows/tests.yml/badge.svg)](https://github.com/bobiminchev-ops/ScienceExtreme/actions/workflows/tests.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/bobiminchev-ops/ScienceExtreme/blob/main/LICENSE)

**ScienceExtreme** is an open-source, bilingual (**English / Bulgarian**) Python research package, command-line interface (CLI), and desktop GUI developed by **Boris G. Minchev** (`GTBM LABS`, ORCID: [`0009-0006-5773-6651`](https://orcid.org/0009-0006-5773-6651)).

It unifies **11 empirical tourism, hospitality, and academic publishing data sources**—combining 9 zero-browser official statistical and academic APIs with 2 Playwright-based OTA connectors—into standardized, SPSS/R/Python-ready `pandas.DataFrame` objects, multi-sheet Excel (`.xlsx`), and CSV (`UTF-8-SIG`) research packages with automated Codebooks, Audit Logs, and reproducible Methodology Summaries.

!!! info "Release Status"
    The latest archived release is **v2.1.0** (Zenodo Version DOI: [`10.5281/zenodo.25697637`](https://doi.org/10.5281/zenodo.25697637) | Concept DOI: [`10.5281/zenodo.25038094`](https://doi.org/10.5281/zenodo.25038094), released 2026-12-27), expanding ScienceExtreme to **11 empirical data platforms** (adding NACID RAS, NACID NRS, and the interactive Used Journals browser), `pyproject.toml` packaging, the public Python API (`scienceextreme.api`), CLI commands, cross-platform CI, and 113+ offline tests.

## Key Capabilities

* **Unified Research Pipeline:** One consistent programmatic interface (`fetch()`, `export_package()`, `describe_connector()`) and optional 6-tab CustomTkinter desktop GUI (including the interactive Used Journals browser) across all 11 platforms.
* **Zero-Browser Headless Execution:** Eurostat Aviation, Eurostat Tourism, Eurostat Business & Cities, NTR Bulgaria, NSI Bulgaria, OECD Tourism, EU Tourism Dashboard, NACID RAS, and NACID NRS run directly over HTTP APIs with no browser required.
* **Scientific Output Integrity:** Missing or confidential numeric values are written as true blanks (`NaN`), never text placeholders, with audit reasons logged separately in `Missing_Fields_Audit`.
* **Privacy & Compliance by Design:** GDPR Art. 5(1)(c) data minimization (no guest names collected; email/phone stripping at parser level; SHA-256 `Profile_Hash` for NACID RAS), optional property anonymization, and EU Directive 2019/790 Art. 3 scientific TDM framing.

## Where to Start

* **[Installation & Quickstart](installation.md)** — `pip` installation options (headless, browser, GUI, dev), CLI checks, tests, and standalone Windows `.exe` builds.
* **[Data Platforms](platforms.md)** — overview of all 11 integrated tourism, aviation, hospitality, official statistical, and academic publishing connectors.
* **[Python API & CLI](api.md)** — code examples, CLI commands, and auto-generated API reference for `scienceextreme.api`.
* **[Methodology & GDPR](methodology.md)** — 3-stage validity protocol, output package schema, clean-room controls, and review stream notes.
* **[Community & Citation](community.md)** — contributing guidelines, Code of Conduct, changelog, and citation formats.

## Official Demo Video

Watch the 2.5-minute demonstration of **ScienceExtreme v2.0.0** performing a live **Eurostat Tourism** extraction across all 6 Bulgarian NUTS 2 regions (2016–2026): **10/10 API requests completed in 25 seconds, yielding 5,403 observations with 0 errors**.

* **Watch on YouTube:** <https://youtu.be/70firjZpxfo>
* **Bulgarian Overview:** [`README_BG.md` on GitHub](https://github.com/bobiminchev-ops/ScienceExtreme/blob/main/README_BG.md)

## Quick Citation

> Minchev, B. G. (2026). *ScienceExtreme (Version 2.1.0)* \[Computer software\]. Zenodo. https://doi.org/10.5281/zenodo.25697637
