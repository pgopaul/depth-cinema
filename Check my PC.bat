@echo off
cd /d "%~dp0"
"runtime\python.exe" -E -s -B selftest.py
echo.
pause
