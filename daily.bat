@echo off
rem Daily job: collect news, write scripts and deliver 10 of them to the Google Sheet.
rem Started every morning by Windows Task Scheduler (see setup_daily_task.ps1).
rem Output is appended to output\logs\daily.log.
cd /d "%~dp0"
if not exist output\logs mkdir output\logs
echo ===== %date% %time% >> output\logs\daily.log
.venv\Scripts\python run.py daily %* >> output\logs\daily.log 2>&1
