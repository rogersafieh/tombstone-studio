@echo off
rem Old name, kept so existing shortcuts keep working. Same as "Start Tombstone Studio.bat".
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start.ps1"
pause
