@echo off
setlocal
cd /d "%~dp0"
title Nox - Installation
if exist ".venv\Scripts\python.exe" goto install
where py >nul 2>nul
if errorlevel 1 goto python
py -3.12 -m venv .venv
if not errorlevel 1 goto install
py -3.11 -m venv .venv
if not errorlevel 1 goto install
:python
where python >nul 2>nul
if errorlevel 1 goto missing
python -c "import sys,struct; assert (3,10) <= sys.version_info[:2] <= (3,13) and struct.calcsize('P')==8" >nul 2>nul
if errorlevel 1 goto missing
python -m venv .venv
if errorlevel 1 goto fail
:install
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail
".venv\Scripts\python.exe" setup_model.py
if errorlevel 1 goto fail
".venv\Scripts\python.exe" setup_voice.py --install
if errorlevel 1 goto fail
if not exist "assets\orb-atlas.png" ".venv\Scripts\python.exe" build_orb.py
if errorlevel 1 goto fail
echo.
echo Installation complete. Start Nox with start.cmd.
pause
exit /b 0
:missing
echo Install 64-bit Python 3.12 from https://www.python.org/downloads/ and rerun install.cmd.
pause
exit /b 1
:fail
echo Installation failed. Read the error above. No administrator access is required.
pause
exit /b 1
