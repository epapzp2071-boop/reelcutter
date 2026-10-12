@echo off
rem ReelCutter setup: runs setup.ps1 (installs Python, ffmpeg, Claude Code, packages)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
echo.
pause
