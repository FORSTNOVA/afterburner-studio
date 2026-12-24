@echo off
setlocal
cd /d "%~dp0"
python -c "import sys; sys.exit(sys.version_info[:2] != (3,13))"
if errorlevel 1 (
  echo Python 3.13 is required on PATH.
  pause
  exit /b 1
)
python standalone.py %*
if errorlevel 1 pause
