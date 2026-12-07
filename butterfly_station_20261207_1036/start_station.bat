@echo off
cd /d "%~dp0"
set "STATION_PY=C:\Users\asleep\AppData\Local\Python\pythoncore-3.14-64\python.exe"
if not exist "%STATION_PY%" set "STATION_PY=python"
"%STATION_PY%" desktop.py %*
if errorlevel 1 pause
