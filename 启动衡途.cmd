@echo off
cd /d "%~dp0"
where py >nul 2>&1
if not errorlevel 1 (
  py -3 -B -X utf8 server.py --open
) else (
  python -B -X utf8 server.py --open
)
pause
