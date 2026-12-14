@echo off
setlocal
cd /d "%~dp0"

echo ==========================================
echo Smart Business Insights - Windows Setup
echo ==========================================

set "VENV_PY=.venv\Scripts\python.exe"
set "VENV_PYW=.venv\Scripts\pythonw.exe"

if exist "%VENV_PY%" (
    "%VENV_PY%" -c "import streamlit, pandas, numpy, sklearn, joblib, plotly, openpyxl, xlrd" >nul 2>nul
    if not errorlevel 1 (
        echo Existing virtual environment verified.
        goto :launch
    )
    echo Existing .venv is not usable on this machine ^(likely copied from another PC^). Rebuilding...
    rmdir /s /q ".venv"
    if exist ".venv" goto :error
)

set "SYS_PY="
where py >nul 2>nul
if not errorlevel 1 (
    py -3 -c "import sys; assert sys.version_info >= (3, 11)" >nul 2>nul
    if not errorlevel 1 set "SYS_PY=py -3"
)
if not defined SYS_PY (
    where python >nul 2>nul
    if not errorlevel 1 (
        python -c "import sys; assert sys.version_info >= (3, 11)" >nul 2>nul
        if not errorlevel 1 set "SYS_PY=python"
    )
)

if not defined SYS_PY (
    echo ERROR: Python 3.11 or newer was not found.
    echo Install Python 3.11+ from https://www.python.org/downloads/
    echo Enable "Add Python to PATH" and the Python Launcher during setup.
    pause
    exit /b 1
)

echo Creating fresh virtual environment...
%SYS_PY% -m venv .venv
if errorlevel 1 goto :error

echo Upgrading pip and installing project dependencies...
"%VENV_PY%" -m pip install --upgrade pip
if errorlevel 1 goto :error
"%VENV_PY%" -m pip install -r requirements.txt
if errorlevel 1 goto :error

:launch
echo.
if /I "%~1"=="--desktop" (
    echo Launching Smart Business Insights desktop window...
    if exist "%VENV_PYW%" (
        start "" "%VENV_PYW%" "desktop_app.py"
    ) else (
        "%VENV_PY%" "desktop_app.py"
    )
    goto :end
)

echo Starting Smart Business Insights in browser...
"%VENV_PY%" -m streamlit run index.py
if errorlevel 1 goto :error
goto :end

:error
echo.
echo SETUP OR STARTUP FAILED.
echo Check the error above. If installing dependencies, verify your internet connection.
pause
exit /b 1

:end
endlocal
