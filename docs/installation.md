# Installation & Quickstart

ScienceExtreme supports **Python 3.10, 3.11, and 3.12** on both **Linux** and **Windows**.

## Install via `pip`

### Headless API Installation (Recommended for Scripts & Servers)

Installs the core engine, CLI, public Python API, and all 9 zero-browser statistical and academic API connectors (`pandas` / `openpyxl` workflows) without browser or GUI dependencies:

```bash
pip install git+https://github.com/bobiminchev-ops/ScienceExtreme.git
```

### Local Clone & Optional Extras

For development, Playwright-based web connectors, or the desktop GUI:

```bash
git clone https://github.com/bobiminchev-ops/ScienceExtreme.git
cd ScienceExtreme

# Create and activate a virtual environment (recommended)
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows (cmd):
.venv\Scripts\activate
```

Choose the dependency profile that matches your workflow:

=== "Core API only"
    ```bash
    pip install -e .
    ```

=== "Browser connectors (Booking.com & Google Maps)"
    ```bash
    pip install -e ".[browser]"
    ```

=== "Desktop GUI (CustomTkinter)"
    ```bash
    pip install -e ".[gui]"
    ```

=== "Full + dev & tests"
    ```bash
    pip install -e ".[all,dev]"
    ```

## Verify Your Installation

Run the CLI smoke checks and both offline verification suites:

```bash
scienceextreme --version
scienceextreme list
scienceextreme info eurostat_tourism

# Unit tests for public API, CLI, connectors, and GUI helpers
pytest -v tests/

# Core regression & connector offline self-test suite
python test_core.py --dry-run
```

GitHub Actions automatically runs this verification matrix on **Ubuntu Linux** and **Windows** across Python **3.10, 3.11, and 3.12**.

## Run the Reproducible Quickstart Example

The repository includes `examples/quickstart_api.py`, which supports both an offline synthetic fixture mode and live queries against zero-browser APIs:

```bash
# Deterministic offline demo (no internet required)
python examples/quickstart_api.py --offline

# Live query against official Eurostat Tourism API
python examples/quickstart_api.py --live eurostat_tourism
```

## Launch the Desktop GUI

When installed with `.[gui]` (or `.[all,dev]`):

```bash
scienceextreme-gui
# or directly from source:
python main.py
```

## Build a Standalone Windows `.exe`

On Windows, double-click `build_exe.bat` or run:

```bash
pip install pyinstaller
python build/build_exe.py
```

The portable executable is created at `dist/ScienceExtreme.exe` (typically ~80–90 MB). It uses native Windows Edge or Chrome rather than bundling a ~300 MB Chromium binary.
