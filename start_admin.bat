@echo off
setlocal
set "STUDIO_START=%~dp0start.bat"
powershell.exe -NoProfile -Command "Start-Process -FilePath $env:STUDIO_START -Verb RunAs -ErrorAction Stop"
if errorlevel 1 pause
