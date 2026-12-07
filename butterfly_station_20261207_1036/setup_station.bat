@echo off
cd /d "%~dp0"
set "STATION_PY=C:\Users\asleep\AppData\Local\Python\pythoncore-3.14-64\python.exe"
if not exist "%STATION_PY%" set "STATION_PY=python"
if not exist ".pip-tmp" mkdir ".pip-tmp"
set "TEMP=%CD%\.pip-tmp"
set "TMP=%CD%\.pip-tmp"
"%STATION_PY%" -m pip install --target "%CD%\.vendor" --upgrade --no-cache-dir --no-warn-script-location -r requirements.txt
if errorlevel 1 pause
