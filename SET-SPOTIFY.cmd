@echo off
rem Double-click me once to let Jarvis start songs on Spotify by itself.
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0set-spotify.ps1"
