"""Build standalone portable Windows executable (ScienceExtreme.exe) via PyInstaller.

Usage (from ScienceExtreme root folder):
    Double-click build_exe.bat
    OR run manually:
        pip install -r requirements.txt pyinstaller
        python build/build_exe.py

Result:
    dist/ScienceExtreme.exe (or dist/ScienceExtreme/ScienceExtreme.exe in --onedir mode)
Note:
    ScienceExtreme automatically uses native Windows Google Chrome or Microsoft Edge,
    keeping the .exe lightweight (~50-65 MB) without bundling a 300 MB Chromium binary.
"""

import argparse
import importlib
import os
import subprocess
import sys
from pathlib import Path


REQUIRED_MODULES = [
    ("customtkinter", "customtkinter"),
    ("pandas", "pandas"),
    ("openpyxl", "openpyxl"),
    ("bs4", "beautifulsoup4"),
    ("playwright", "playwright"),
    ("certifi", "certifi"),
    ("PIL", "Pillow"),
    ("stdnum", "python-stdnum"),
]


def verify_dependencies() -> None:
    print(f"[INFO] Active Python interpreter: {sys.executable}")
    missing = []
    for mod_name, pkg_name in REQUIRED_MODULES:
        try:
            importlib.import_module(mod_name)
        except ImportError:
            missing.append(pkg_name)
    if missing:
        print(f"[ERROR] Missing required packages in {sys.executable}: {', '.join(missing)}")
        print(f'        Run: "{sys.executable}" -m pip install -r requirements.txt')
        sys.exit(1)
    print("[OK] All required runtime packages verified in active Python environment.")


def build(onefile: bool = True):
    verify_dependencies()
    root = Path(__file__).resolve().parent.parent
    sep = ";" if os.name == "nt" else ":"
    icon_path = root / "assets" / "gtbm_icon.ico"

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--name", "ScienceExtreme",
        "--add-data", f"{root / 'locales'}{sep}locales",
        "--add-data", f"{root / 'config'}{sep}config",
        "--add-data", f"{root / 'assets'}{sep}assets",
        "--add-data", f"{root / 'connectors' / 'booking' / 'selectors.json'}{sep}connectors/booking",
        "--add-data", f"{root / 'connectors' / 'google_maps' / 'selectors.json'}{sep}connectors/google_maps",
        "--add-data", f"{root / 'connectors' / 'eurostat_aviation' / 'airports.json'}{sep}connectors/eurostat_aviation",
        "--add-data", f"{root / 'connectors' / 'eurostat_tourism' / 'catalog.json'}{sep}connectors/eurostat_tourism",
        "--add-data", f"{root / 'connectors' / 'eurostat_business' / 'catalog.json'}{sep}connectors/eurostat_business",
        "--add-data", f"{root / 'connectors' / 'ntr_bulgaria' / 'catalog.json'}{sep}connectors/ntr_bulgaria",
        "--add-data", f"{root / 'connectors' / 'nsi_bulgaria' / 'catalog.json'}{sep}connectors/nsi_bulgaria",
        "--add-data", f"{root / 'connectors' / 'oecd_tourism' / 'catalog.json'}{sep}connectors/oecd_tourism",
        "--add-data", f"{root / 'connectors' / 'eu_tourism_dashboard' / 'catalog.json'}{sep}connectors/eu_tourism_dashboard",
        "--add-data", f"{root / 'connectors' / 'nacid_nrs' / 'catalog.json'}{sep}connectors/nacid_nrs",
        "--add-data", f"{root / 'CITATION.cff'}{sep}.",
        "--add-data", f"{root / 'LICENSE'}{sep}.",
        "--collect-all", "customtkinter",
        "--collect-all", "playwright",
        "--collect-data", "certifi",
        "--collect-data", "stdnum",
        "--hidden-import", "customtkinter",
        "--hidden-import", "certifi",
        "--hidden-import", "openpyxl",
        "--hidden-import", "bs4",
        "--hidden-import", "playwright",
        "--hidden-import", "playwright.async_api",
        "--hidden-import", "PIL",
        "--hidden-import", "PIL.Image",
        "--hidden-import", "PIL.ImageTk",
        "--hidden-import", "stdnum",
        "--hidden-import", "stdnum.isbn",
        "--hidden-import", "stdnum.issn",
    ]

    if icon_path.exists():
        cmd.extend(["--icon", str(icon_path)])

    if onefile:
        cmd.append("--onefile")
    else:
        cmd.append("--onedir")

    cmd.append(str(root / "main.py"))

    print("Running PyInstaller build command:")
    print(" ".join(cmd))
    subprocess.run(cmd, cwd=str(root), check=True)
    target = (root / "dist" / "ScienceExtreme.exe") if onefile else (root / "dist" / "ScienceExtreme" / "ScienceExtreme.exe")
    size_mb = target.stat().st_size / (1024 * 1024) if target.exists() else 0.0
    print(f"\n[OK] Build complete! Executable ready at: {target} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--onedir", action="store_true", help="Build portable folder instead of single .exe")
    args = parser.parse_args()
    build(onefile=not args.onedir)
