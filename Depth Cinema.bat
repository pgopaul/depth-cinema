@echo off
cd /d "%~dp0"
if not exist "runtime\pythonw.exe" (
  echo Please extract the whole zip to a folder first, then open this file again.
  pause
  exit /b
)
start "" "runtime\pythonw.exe" -E -s -B start.py %*
