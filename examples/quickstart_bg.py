"""Бърз старт със ScienceExtreme (програмен Python API).

Демонстрира основните операции с директните статистически API конектори
(Eurostat Tourism и Eurostat Aviation), без необходимост от браузър или GUI.

Стартиране:
    python examples/quickstart_bg.py

Бележка:
    Скриптът прави реални HTTPS заявки към публичните API на Eurostat и
    създава изходна папка в `outputs/` (вече включена в `.gitignore`).
"""

import sys

import scienceextreme as se


def main() -> None:
    # Безопасен UTF-8 изход за кирилица в Windows конзолата
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    # 1. Списък на всички 9 интегрирани конектора
    connectors = se.list_connectors()
    print(f"Интегрирани конектори ({len(connectors)}):")
    for cid, name in connectors.items():
        print(f"  - {cid:22s} : {name}")

    # 2. Справка за възможностите, наборите данни и изходните таблици
    info = se.describe_connector("eurostat_tourism")
    print(f"\nКонектор: {info['name']}")
    print(f"  Набори данни ({len(info['datasets'])}): {info['datasets']}")
    print(f"  Изходни таблици: {info['tables']}")

    # 3. Извличане на основната таблица директно в pandas DataFrame
    # Временните файлове се изтриват автоматично след зареждане в паметта
    df = se.fetch(
        "eurostat_tourism",
        destinations=["BG", "BG341"],  # България и област Бургас (NUTS 3)
        start_year=2022,
        end_year=2025,
    )
    print(f"\nОсновна таблица (eurostat_tourism): {df.shape[0]} реда, {df.shape[1]} колони")
    print(df.head())

    # 4. Извличане на всички таблици като речник от pandas DataFrame обекти
    tables = se.fetch(
        "eurostat_tourism",
        destinations=["BG", "BG341"],
        start_year=2022,
        end_year=2025,
        return_all_tables=True,
    )
    print("\nВсички извлечени таблици:")
    for table_name, table_df in tables.items():
        print(f"  - {table_name}: {table_df.shape[0]} реда, {table_df.shape[1]} колони")

    # 5. Експорт на пълния научен пакет на диска
    # Генерира .xlsx (с Codebook и Audit_Log), UTF-8-SIG .csv и Methodology_Summary_*.txt
    exported = se.export_package(
        "eurostat_aviation",
        destinations=["BG_LBBG", "BG_LBWN"],  # Летища Бургас и Варна
        output_dir="outputs",
        start_year=2020,
        end_year=2025,
        language="bg",  # Език на методичното резюме ("bg" или "en")
    )
    print("\nЕкспортиран научен пакет:")
    print(f"  Папка на сесията : {exported.get('session_dir')}")
    for key in ("xlsx", "csv", "methodology"):
        if exported.get(key):
            print(f"  {key:16s} : {exported[key]}")


if __name__ == "__main__":
    main()
