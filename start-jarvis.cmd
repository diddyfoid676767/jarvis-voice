@echo off
rem Starts Jarvis in the background (no window). Checks for updates first.
if exist "C:\Dashboard\jarvis\update-jarvis.ps1" if not exist "C:\Dashboard\jarvis\.no-update" (
  powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "C:\Dashboard\jarvis\update-jarvis.ps1"
)
cd /d C:\Dashboard\jarvis
start "" /b "C:\Dashboard\jarvis\venv\Scripts\pythonw.exe" "C:\Dashboard\jarvis\jarvis.py"
