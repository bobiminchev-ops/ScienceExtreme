@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   ScienceExtreme v1.6.2 - Windows .EXE Builder (GTBM LABS)
echo ============================================================
echo.
set "PY_CMD="
where python >nul 2>nul && set "PY_CMD=python"
if "%PY_CMD%"=="" (
    where py >nul 2>nul && set "PY_CMD=py -3"
)
if "%PY_CMD%"=="" (
    echo [ERROR] Python 3 not found in PATH.
    pause
    exit /b 1
)
echo [1/3] Checking dependencies (requirements.txt + PyInstaller)...
%PY_CMD% -c "import customtkinter, pandas, openpyxl, bs4, playwright, certifi, PIL, PyInstaller" >nul 2>nul
if errorlevel 1 (
    echo       Installing missing Python packages on this computer...
    %PY_CMD% -m pip install --upgrade pip
    %PY_CMD% -m pip install -r requirements.txt pyinstaller
    if errorlevel 1 (
        echo [ERROR] Failed to install required packages.
        pause
        exit /b 1
    )
)
echo [2/3] Compiling standalone ScienceExtreme.exe with GTBM LABS icon...
%PY_CMD% build\build_exe.py
if errorlevel 1 (
    echo.
    echo [ERROR] Build failed. See messages above.
    pause
    exit /b 1
)
echo.
echo [3/3] SUCCESS! Your standalone executable is ready:
echo       %~dp0dist\ScienceExtreme.exe
echo.
if exist "%~dp0dist" explorer "%~dp0dist"
pause
