# ScienceExtreme v2.0.0 — Научна платформа за изследвания в туризма и хотелиерството

[![Изтегли последна версия](https://img.shields.io/badge/ИЗТЕГЛИ_ПОСЛЕДНА_ВЕРСИЯ-v2.0.0_WINDOWS_.EXE-2ea44f?style=for-the-badge&logo=github&logoColor=white&labelColor=238636)](https://github.com/bobiminchev-ops/ScienceExtreme/releases/latest)

[![DOI](https://zenodo.org/badge/github/1490930952.svg)](https://doi.org/10.5281/zenodo.25038094) [![CI Tests](https://github.com/bobiminchev-ops/ScienceExtreme/actions/workflows/tests.yml/badge.svg)](https://github.com/bobiminchev-ops/ScienceExtreme/actions/workflows/tests.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**ScienceExtreme** е двуезична (**Български / Английски**) десктоп научна платформа с отворен код (MIT лиценз), разработена от **Борис Г. Минчев (Boris G. Minchev)** (`GTBM LABS`, ORCID: [`0009-0006-5773-6651`](https://orcid.org/0009-0006-5773-6651)). Обединява **9 емпирични източника на данни** за туризма и хотелиерството и експортира готови за SPSS / R / Python пакети (`.xlsx` + `UTF-8-SIG .csv`), придружени от автоматичен `Codebook`, `Audit_Log` и методологично резюме.

## Официално демо видео

Вижте 2.5-минутната демонстрация на **ScienceExtreme v2.0.0** с реално извличане от **Eurostat Tourism** за всички 6 български NUTS 2 региона (2016–2026 г.): **10/10 API заявки за 25 секунди, 5 403 наблюдения с 0 грешки** и готов за анализ Excel/CSV експорт.

[![ScienceExtreme v2.0.0 Официално демо](https://img.youtube.com/vi/70firjZpxfo/hqdefault.jpg)](https://youtu.be/70firjZpxfo)

▶️ **Гледайте в YouTube:** https://youtu.be/70firjZpxfo


## Вградени 9 платформи

1. **Booking.com (+ ReviewExtreme)** — характеристики на обектите, цени (`ADR_EUR`), 7 подоценки, RegEx класификатори (Виртуална рецепция и Градски vs. Ваканционен индекс `SR`), пълна история на отзиви и отговори на мениджмънта.
2. **Google Maps (+ ReviewExtreme)** — профили, GPS координати, уебсайтове, отзиви, хотелски подоценки (*Стаи / Услуга / Местоположение*) и отговори на собственика.
3. **Eurostat Aviation** *(директен REST API, без браузър)* — месечен и годишен летищен трафик (`avia_tf_apal`, `avia_paoa`), карго, редовни/чартърни полети и сезонни индекси `SCI_summer` / `SCI_winter`.
4. **Eurostat Tourism** *(директен REST API, без браузър)* — месечни нощувки, пристигания, `ALOS`, заетост на стаи/легла, 28 области `NUTS 3` и триангулация с онлайн платформи (`Airbnb / Booking / Expedia`).
5. **Eurostat Business & Cities** *(директен REST API, без браузър)* — бизнес демография по сектори (`bd_hgnace_r`, `bd_size_r`), БВП/БДС/заетост по области (`nama_10r_3*`) и статистика на 18 български града (`urb_*`).
6. **НТР България (Национален туристически регистър)** *(директен JSON API, без браузър)* — официална генерална съвкупност (~42 000 обекта), стаи, легла, собственик/стопанисващ, ЕИК, УИК и индикатор `Owner_Equals_Operator`.
7. **НСИ България (Отворени данни / Инфостат)** *(директен CSV, без браузър)* — месечни и годишни данни по 28 области (`ID=1363`, вкл. приходи в `BGN` и `EUR` @ `1,95583`), заплати, предприятия, ДМА и население по всички 265 общини (`ID=1169`).
8. **OECD Tourism (ОИСР)** *(директен SDMX API, без браузър)* — всички 7 официални масива на `OECD.CFE.TOU` (входящ/вътрешен/изходящ туризъм, сателитни сметки TSA, приходи, потребление, предприятия).
9. **EU Tourism Dashboard (ЕК / JRC)** *(директен UDP v2 API, без браузър)* — всички 36 официални индикатора по 4 стълба (*Зелен*, *Дигитален*, *Социално-икономически*, *Основни дескриптори*) за `NUTS 0`, `NUTS 2` и `NUTS 3`.

## Бърз старт

* **От Python:** `pip install -r requirements.txt` → `python main.py`
* **Офлайн самотест:** `python test_core.py --dry-run`
* **Компилиране на самостоятелен Windows `.exe`:** стартирайте `build_exe.bat` (резултатът е в `dist/ScienceExtreme.exe`).

## Лиценз и цитиране

Софтуерът се разпространява под **MIT лиценз** (`LICENSE`). При използване в дисертации и научни публикации цитирайте чрез `CITATION.cff`, бутона **„Цитирай / Cite“** в приложението или:

> Minchev, B. G. (2026). *ScienceExtreme (Version 2.0.0)* [Computer software]. Zenodo. https://doi.org/10.5281/zenodo.25038095

* **DOI за версия 2.0.0:** `10.5281/zenodo.25038095`
* **Концептуален DOI (всички версии):** `10.5281/zenodo.25038094`
