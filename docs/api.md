# Python API & CLI Reference

The public programmatic interface is exported at the top level (`import scienceextreme as se`) and implemented in `scienceextreme.api`.

## Quickstart Example

```python
import scienceextreme as se

# List all 11 registered connectors
print(se.list_connectors())

# Inspect platform metadata, datasets, and output table names
info = se.describe_connector("eurostat_tourism")
print(info["datasets"], info["tables"])

# Fetch primary panel directly as a pandas DataFrame (zero browser required)
df = se.fetch(
    "eurostat_tourism",
    destinations=["BG", "BG341"],
    start_year=2022,
    end_year=2025,
)

# Fetch all generated tables as a dictionary of DataFrames
tables = se.fetch(
    "eurostat_tourism",
    destinations=["BG", "BG341"],
    start_year=2022,
    end_year=2025,
    return_all_tables=True,
)

# Export the complete scientific research package (.xlsx, UTF-8-SIG .csv, Methodology_Summary_*.txt)
exported = se.export_package(
    "eurostat_aviation",
    destinations=["BG_LBBG", "BG_LBWN"],
    output_dir="outputs",
    start_year=2020,
    end_year=2025,
    language="en",
)
```

!!! tip "Offline & Live Example Script"
    Run `python examples/quickstart_api.py --offline` for a deterministic fixture-based demonstration (no internet required), or pass `--live eurostat_tourism`, `--live eurostat_aviation`, `--live nsi_bulgaria`, or `--live eu_tourism_dashboard` for live API queries.

## Command-Line Interface (CLI)

| Command | Purpose |
|---|---|
| `scienceextreme --version` | Print installed package version |
| `scienceextreme list` | Display all 11 registered connectors and display names |
| `scienceextreme info <connector_id>` | Print browser requirement, dataset codes, output tables, and defaults |
| `scienceextreme-gui` | Launch the bilingual (EN/BG) CustomTkinter desktop GUI (requires `.[gui]`) |

## `scienceextreme.api` Reference

::: scienceextreme.api
    options:
      members:
        - describe_connector
        - build_session_config
        - fetch
        - async_fetch
        - export_package
        - async_export_package
