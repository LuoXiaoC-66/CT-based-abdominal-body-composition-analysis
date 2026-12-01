@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem Select a Python environment that already contains the GUI dependencies.
set "PY="
set "PYARGS="
set "CHECK_IMPORTS=import PySide6, numpy, pandas, openpyxl, SimpleITK, pydicom"

if exist "D:\Install\Anaconda\python.exe" (
    "D:\Install\Anaconda\python.exe" -c "%CHECK_IMPORTS%" >nul 2>nul
    if not errorlevel 1 set "PY=D:\Install\Anaconda\python.exe"
)

if not defined PY (
    python -c "%CHECK_IMPORTS%" >nul 2>nul
    if not errorlevel 1 set "PY=python"
)

if not defined PY (
    py -3.13 -c "%CHECK_IMPORTS%" >nul 2>nul
    if not errorlevel 1 (
        set "PY=py"
        set "PYARGS=-3.13"
    )
)

if not defined PY (
    py -3.12 -c "%CHECK_IMPORTS%" >nul 2>nul
    if not errorlevel 1 (
        set "PY=py"
        set "PYARGS=-3.12"
    )
)

if not defined PY (
    py -3.11 -c "%CHECK_IMPORTS%" >nul 2>nul
    if not errorlevel 1 (
        set "PY=py"
        set "PYARGS=-3.11"
    )
)

if not defined PY (
    py -3.10 -c "%CHECK_IMPORTS%" >nul 2>nul
    if not errorlevel 1 (
        set "PY=py"
        set "PYARGS=-3.10"
    )
)

if not defined PY (
    echo.
    echo No Python environment with the required packages was found.
    echo Expected environment: D:\Install\Anaconda\python.exe
    echo.
    echo Install the dependencies with:
    echo     pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

echo Using Python: %PY% %PYARGS%
if defined AUTOSEG_CHECK_ONLY exit /b 0
"%PY%" %PYARGS% main.py
if errorlevel 1 pause
