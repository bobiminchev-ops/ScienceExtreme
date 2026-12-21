# Integrated Data Platforms (9)

ScienceExtreme unifies **9 empirical tourism and hospitality data sources** behind a common plugin contract (`BaseConnector`). Seven connectors query official public statistical APIs directly (**zero browser required**), while two use Playwright automation for OTA supply and review data.

| # | Platform | `connector_id` | Access Mode | Browser Required |
|---|---|---|---|---|
| 1 | **Booking.com** (+ *ReviewExtreme*) | `booking` | Playwright (Clean-Room) | Yes |
| 2 | **Google Maps** (+ *ReviewExtreme*) | `google_maps` | Playwright (Dedicated Chrome Profile) | Yes |
| 3 | **Eurostat Aviation** | `eurostat_aviation` | Direct REST API (JSON-stat 2.0) | No |
| 4 | **Eurostat Tourism** | `eurostat_tourism` | Direct REST API (JSON-stat 2.0) | No |
| 5 | **Eurostat Business & Cities** | `eurostat_business` | Direct REST API (JSON-stat 2.0) | No |
| 6 | **NTR Bulgaria (НТР)** | `ntr_bulgaria` | Direct JSON API + Detail Cards | No |
| 7 | **NSI Bulgaria (НСИ)** | `nsi_bulgaria` | Direct Open Data CSV (`cp1251`) | No |
| 8 | **OECD Tourism (ОИСР)** | `oecd_tourism` | Direct SDMX REST API | No |
| 9 | **EU Tourism Dashboard (EC / JRC)** | `eu_tourism_dashboard` | Direct UDP v2 CSV API | No |

## OTA & Review Platforms (Playwright)

### 1. Booking.com (`booking`)
* **Scope:** Property supply attributes, ADR (EUR), star category, distance to center (`Distance_Center_km`), 7 guest subscores, bilingual RegEx classifiers (Virtual Reception and Urban/Vacation Semantic Ratio `SR`), plus full-history guest reviews and hotel partner replies via *ReviewExtreme*.
* **Extraction hygiene:** Clean-room browser sessions, URL `offset` pagination, explicit currency/language parameters, Schema.org `application/ld+json` priority, and lazy-scroll subscore capture.

### 2. Google Maps (`google_maps`)
* **Scope:** Place profiles, WGS84 GPS coordinates, official websites, guest reviews, hotel subscores (*Rooms / Service / Location*), and owner replies via *ReviewExtreme*.
* **Setup:** Uses a dedicated Chrome profile and externalized `selectors.json` fallback chains so DOM updates do not require recompiling the executable.

## Official Statistical & Open Data APIs (Zero-Browser)

### 3. Eurostat Aviation (`eurostat_aviation`)
* **Datasets:** `avia_tf_apal` and `avia_paoa` (JSON-stat 2.0).
* **Outputs:** Monthly and annual airport traffic, cargo, charter vs. scheduled split, and derived seasonality indices (`SCI_summer`, `SCI_winter`).

### 4. Eurostat Tourism (`eurostat_tourism`)
* **Datasets:** `tour_occ_*` (monthly nights, arrivals, ALOS, bed and bedroom occupancy across NUTS 2 / NUTS 3) and `tour_ce_*` (collaborative-economy online platform triangulation: Airbnb / Booking / Expedia).

### 5. Eurostat Business & Cities (`eurostat_business`)
* **Datasets:** NUTS 3 business demography (`bd_hgnace_r`, `bd_size_r`), regional GDP/GVA/employment (`nama_10r_3*`), and City Statistics (`urb_*`).

### 6. NTR Bulgaria (`ntr_bulgaria`)
* **Source:** Official Bulgarian National Tourism Register JSON API and detail cards (`detail.xsp`).
* **Outputs:** Statutory accommodation census (~42,000 properties), rooms, beds, owner/operator EIK, UIK, and `Owner_Equals_Operator` principal-agent indicator.

### 7. NSI Bulgaria (`nsi_bulgaria`)
* **Source:** Direct Open Data CSV feeds (`cp1251`).
* **Outputs:** Monthly and annual accommodation activity across 28 NUTS 3 provinces (`ID=1363`, including revenues in BGN and EUR at the fixed rate `1.95583`), wages, enterprises, fixed assets, and 265-municipality population (`ID=1169`).

### 8. OECD Tourism (`oecd_tourism`)
* **Source:** Direct SDMX REST API covering all 7 `OECD.CFE.TOU` dataflows: Inbound, Domestic, Outbound, TSA GDP/GVA/Employment shares, Receipts, Internal Expenditure, and Enterprises.

### 9. EU Tourism Dashboard (`eu_tourism_dashboard`)
* **Source:** European Commission / JRC UDP v2 CSV API.
* **Outputs:** All 36 official indicators across 4 policy pillars (*Green*, *Digital*, *Socio-Economic Resilience*, and *Basic Descriptors*) at NUTS 0, NUTS 2, and NUTS 3 levels.

## Inspecting Connector Capabilities Programmatically

Use `describe_connector()` or the CLI `info` command to inspect exact datasets, output tables, and defaults for any registered connector:

```bash
scienceextreme list
scienceextreme info eurostat_aviation
```
