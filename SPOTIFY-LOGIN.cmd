@echo off
rem Double-click once: signs Jarvis in to your Spotify (Premium) so it can skip, queue and set the volume.
cd /d C:\Dashboard\jarvis
"C:\Dashboard\jarvis\venv\Scripts\python.exe" "C:\Dashboard\jarvis\jarvis.py" --spotify-login
pause
