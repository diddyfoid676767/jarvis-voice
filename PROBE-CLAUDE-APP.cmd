@echo off
rem Double-click: tests whether Jarvis can drive the Claude desktop app.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0probe-claude-app.ps1"
