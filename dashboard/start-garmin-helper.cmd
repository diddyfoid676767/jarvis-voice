@echo off
rem Starts the Garmin watch helper in the background (no window).
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0garmin-helper.ps1"
