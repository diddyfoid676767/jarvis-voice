@echo off
rem Copies the end of Jarvis's log so you can paste it into the chat.
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command "Get-Content C:\Dashboard\jarvis\jarvis.log -Tail 60 | clip; Add-Type -AssemblyName System.Windows.Forms; [void][Windows.Forms.MessageBox]::Show('Copied! Now paste it into the chat (Ctrl+V).', 'Jarvis log')"
