@echo off
rem ============================================================
rem  HW-75 Studio - build single-file executable (Windows)
rem  Requires: pyinstaller (pip install pyinstaller)
rem  Output:   dist\HW-75 Studio.exe
rem ============================================================
setlocal
cd /d "%~dp0"

rem Use the Python interpreter that has hidapi/pillow/psutil/pyinstaller installed.
rem Override by setting PY before running, e.g.:  set "PY=C:\Python39\python.exe"
if "%PY%"=="" set "PY=python"

"%PY%" -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name "HW-75 Studio" ^
  --icon "assets\app_icon.ico" ^
  --paths . ^
  --exclude-module numpy ^
  --add-data "data;data" ^
  --add-data "assets;assets" ^
  --add-data "settings.ini.example;." ^
  main.py
set "RC=%ERRORLEVEL%"

rem Must check pyinstaller exit code: a stale exe from a previous build
rem would make an "if exist" check report success even on failure.
if not "%RC%"=="0" (
  echo.
  echo BUILD FAILED - pyinstaller exit code %RC%
  exit /b %RC%
)
if exist "dist\HW-75 Studio.exe" (
  echo.
  echo BUILD OK: dist\HW-75 Studio.exe
) else (
  echo.
  echo BUILD FAILED - output exe not found
  exit /b 1
)
