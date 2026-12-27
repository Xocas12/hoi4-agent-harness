@echo off
rem Double-click to install HOI4 vs AI: its own Python environment and a desktop shortcut.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1" %*
if errorlevel 1 echo Installation did not finish. Read the lines above.
if not defined HOI4_INSTALL_NOPAUSE pause
