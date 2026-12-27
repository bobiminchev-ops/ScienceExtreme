![ScienceExtreme — Научна платформа за изследвания в туризма и хотелиерството](assets/banner.jpg)

# ScienceExtreme — Научна платформа за изследвания в туризма и хотелиерството

[![Downloads](https://img.shields.io/github/downloads/bobiminchev-ops/ScienceExtreme/total?style=for-the-badge&logo=github&label=DOWNLOADS&color=0891B2)](https://github.com/bobiminchev-ops/ScienceExtreme/releases)

[![Изтегли последна версия](https://img.shields.io/badge/%D0%98%D0%97%D0%A2%D0%95%D0%93%D0%9B%D0%98_%D0%9F%D0%9E%D0%A1%D0%9B%D0%95%D0%94%D0%9D%D0%90_%D0%92%D0%95%D0%A0%D0%A1%D0%98%D0%AF-v2.1.0_WINDOWS_.EXE-2ea44f?style=for-the-badge&logo=github&logoColor=white&labelColor=238636)](https://github.com/bobiminchev-ops/ScienceExtreme/releases/latest)

[![DOI](https://img.shields.io/badge/DOI-10.5281%2Fzenodo.25038094-blue)](https://doi.org/10.5281/zenodo.25038094) [![CI Tests](https://github.com/bobiminchev-ops/ScienceExtreme/actions/workflows/tests.yml/badge.svg)](https://github.com/bobiminchev-ops/ScienceExtreme/actions/workflows/tests.yml) [![Docs](https://github.com/bobiminchev-ops/ScienceExtreme/actions/workflows/docs.yml/badge.svg)](https://bobiminchev-ops.github.io/ScienceExtreme/) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

*English documentation:* [`README.md`](README.md) | *Онлайн документация:* [`bobiminchev-ops.github.io/ScienceExtreme`](https://bobiminchev-ops.github.io/ScienceExtreme/)

**ScienceExtreme** е двуезичен (**Български / Английски**) Python научен пакет, команден интерфейс (CLI) и десктоп графичен интерфейс (GUI) с отворен код (MIT лиценз), разработен от **Борис Г. Минчев (Boris G. Minchev)** (`GTBM LABS`, ORCID: [`0009-0006-5773-6651`](https://orcid.org/0009-0006-5773-6651)). Обединява **11 емпирични източника на данни** за туризма и хотелиерството и експортира готови за SPSS / R / Python таблици (`pandas.DataFrame`, `.xlsx` и `UTF-8-SIG .csv`), придружени от автоматичен `Codebook`, `Audit_Log` и методологично резюме.

## Официално демо видео

Вижте 2.5-минутната демонстрация на **ScienceExtreme v2.0.0** с реално извличане от **Eurostat Tourism** за всички 6 български NUTS 2 региона (2016–2026 г.): **10/10 API заявки за 25 секунди, 5 403 наблюдения с 0 грешки** и готов за анализ Excel/CSV експорт.

[![ScienceExtreme v2.0.0 Официално демо](https://img.youtube.com/vi/70firjZpxfo/hqdefault.jpg)](https://youtu.be/70firjZpxfo)

▶️ **Гледайте в YouTube:** https://youtu.be/70firjZpxfo

---

## Вградени 11 платформи

1. **Booking.com (`booking`, + ReviewExtreme)** — характеристики на обектите, цени (`ADR_EUR`), 7 подоценки, RegEx класификатори (Виртуална рецепция и Градски vs. Ваканционен индекс `SR`), пълна история на отзиви и отговори на мениджмънта.
2. **Google Maps (`google_maps`, + ReviewExtreme)** — профили, GPS координати, уебсайтове, отзиви, хотелски подоценки (*Стаи / Услуга / Местоположение*) и отговори на собственика.
3. **Eurostat Aviation (`eurostat_aviation`)** *(директен REST API, без браузър)* — месечен и годишен летищен трафик (`avia_tf_apal`, `avia_paoa`), карго, редовни/чартърни полети и сезонни индекси `SCI_summer` / `SCI_winter`.
4. **Eurostat Tourism (`eurostat_tourism`)** *(директен REST API, без браузър)* — месечни нощувки, пристигания, `ALOS`, заетост на стаи/легла, 28 области `NUTS 3` и триангулация с онлайн платформи (`Airbnb / Booking / Expedia`).
5. **Eurostat Business & Cities (`eurostat_business`)** *(директен REST API, без браузър)* — бизнес демография по сектори (`bd_hgnace_r`, `bd_size_r`), БВП/БДС/заетост по области (`nama_10r_3*`) и статистика на 18 български града (`urb_*`).
6. **НТР България (`ntr_bulgaria`)** *(директен JSON API, без браузър)* — официална генерална съвкупност (\~42 000 обекта), стаи, легла, собственик/стопанисващ, ЕИК, УИК и индикатор `Owner_Equals_Operator`.
7. **НСИ България (`nsi_bulgaria`)** *(директен CSV, без браузър)* — месечни и годишни данни по 28 области (`ID=1363`, вкл. приходи в `BGN` и `EUR` @ `1,95583`), заплати, предприятия, ДМА и население по всички 265 общини (`ID=1169`).
8. **OECD Tourism (`oecd_tourism`)** *(директен SDMX API, без браузър)* — всички 7 официални масива на `OECD.CFE.TOU` (входящ/вътрешен/изходящ туризъм, сателитни сметки TSA, приходи, потребление, предприятия).
9. **EU Tourism Dashboard (`eu_tourism_dashboard`)** *(директен UDP v2 API, без браузър)* — всички 36 официални индикатора по 4 стълба (*Зелен*, *Дигитален*, *Социално-икономически*, *Основни дескриптори*) за `NUTS 0`, `NUTS 2` и `NUTS 3`.
10. **НАЦИД РАС (`nacid_ras`)** *(директен HTTPS JSON API, без браузър)* — публикации от Регистъра за академични длъжности и дисертации (`ras.nacid.bg`), парсер v2.1 с ISSN/ISBN одит, GDPR хеширане (`SHA-256`), каталог `Catalog_Venues` и интерактивен таб **„6. Ползвани списания“** в GUI.
11. **НАЦИД НРС (`nacid_nrs`)** *(директен HTTPS JSON API + кеш, без браузър)* — Национален референтен списък на българските научни издания (`nrs.nacid.bg`) с проверка на достъпност при `HTTP 503`, атомарен `nrs_cache.json` и директна кръстосана проверка с РАС.

---

## Инсталация и бърз старт (Linux и Windows)

Изисква **Python 3.10–3.12**.

```bash
git clone https://github.com/bobiminchev-ops/ScienceExtreme.git
cd ScienceExtreme

pip install -e .               # Минимална headless инсталация (9-те API конектора)
pip install -e ".[docs]"       # Инструменти за MkDocs документация
pip install -e ".[all,dev]"    # Пълна инсталация (Playwright, GUI, pytest и coverage)
```

### 1. Публичен Python API (скриптове и Jupyter Notebooks)

```python
import scienceextreme as se

# Преглед на конекторите и поддържаните масиви
print(se.list_connectors())
info = se.describe_connector("eurostat_tourism")

# Директно извличане като pandas DataFrame (без браузър)
df = se.fetch(
    "eurostat_tourism",
    destinations=["BG", "BG341"],
    start_year=2022,
    end_year=2025,
)

# Експорт на пълния научен пакет (.xlsx, UTF-8-SIG .csv, Methodology_Summary.txt)
exported = se.export_package(
    "nsi_bulgaria",
    destinations=["BG", "BG341"],
    output_dir="outputs",
    start_year=2022,
    end_year=2025,
    language="bg",
)
```

Готови примери за изпълнение (офлайн или с реални данни):

```bash
python examples/quickstart_bg.py
python examples/quickstart_api.py --offline
python examples/quickstart_api.py --live eurostat_tourism
```

### 2. Команден интерфейс (CLI), GUI и тестове

* **CLI справка:** `scienceextreme --version`, `scienceextreme list`, `scienceextreme info eurostat_tourism`
* **Графичен интерфейс (GUI):** `scienceextreme-gui` или `python main.py`
* **Офлайн тестове:** `pytest -v --cov=scienceextreme --cov-report=term-missing tests/` и `python test_core.py --dry-run`
* **Компилиране на самостоятелен Windows `.exe`:** стартирайте `build_exe.bat` (резултатът е в `dist/ScienceExtreme.exe`).

---

## Общност и документация за сътрудници

* **Ръководство за сътрудници:** [`CONTRIBUTING.md`](CONTRIBUTING.md)
* **Етичен кодекс (Code of Conduct):** [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md)
* **История на промените:** [`CHANGELOG.md`](CHANGELOG.md)

## Лиценз и цитиране

Софтуерът се разпространява под **MIT лиценз** (`LICENSE`). При използване в дисертации и научни публикации цитирайте чрез `CITATION.cff`, бутона **„Цитирай / Cite“** в приложението или:

> Minchev, B. G. (2026). *ScienceExtreme (Version 2.1.0)* \[Computer software\]. Zenodo. https://doi.org/10.5281/zenodo.25038094

* **Концептуален DOI (всички версии):** `10.5281/zenodo.25038094`
