@echo off
chcp 65001 >nul
cd /d "%~dp0"
".venv\Scripts\python.exe" run.py >> artifacts\task.log 2>&1
