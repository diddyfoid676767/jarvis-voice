@echo off
rem Starts Jarvis in the background (no window). Jarvis checks for updates itself a minute after it starts.
cd /d C:\Dashboard\jarvis
start "" /b "C:\Dashboard\jarvis\venv\Scripts\pythonw.exe" "C:\Dashboard\jarvis\jarvis.py"
