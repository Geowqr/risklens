@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
"%~dp0.venv\Scripts\python.exe" -X utf8 "%~dp0scripts\start_local.py" --stop
if errorlevel 1 pause
