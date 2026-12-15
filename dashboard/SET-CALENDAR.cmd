@echo off
rem Double-click me to connect (or change) your Google Calendar on the dashboard.
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0set-calendar.ps1"
