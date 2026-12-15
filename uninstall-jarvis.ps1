# Removes Jarvis from this laptop. Your dashboard and Garmin helper are left alone.
Add-Type -AssemblyName System.Windows.Forms
$ok = [Windows.Forms.MessageBox]::Show("Remove Jarvis from this laptop?`n`nThis stops Jarvis, removes it from startup, and deletes its folders. The dashboard and Garmin helper are not touched.", "Uninstall Jarvis", "YesNo", "Question")
if ($ok -ne "Yes") { exit }
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like "*C:\Dashboard\jarvis\*jarvis.py*" -or $_.CommandLine -like "*C:\Dashboard\jarvis-chrome*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 2
schtasks /Delete /F /TN "Jarvis update" 2>&1 | Out-Null
Remove-Item (Join-Path ([Environment]::GetFolderPath("Startup")) "Jarvis.lnk") -Force -ErrorAction SilentlyContinue
Remove-Item "C:\Dashboard\jarvis" -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item "C:\Dashboard\jarvis-chrome" -Recurse -Force -ErrorAction SilentlyContinue
$left = (Test-Path "C:\Dashboard\jarvis") -or (Test-Path "C:\Dashboard\jarvis-chrome")
if ($left) { [void][Windows.Forms.MessageBox]::Show("Most of Jarvis is removed, but some files are still in use. Restart the laptop and run this again.", "Uninstall Jarvis", "OK", "Warning") }
else { [void][Windows.Forms.MessageBox]::Show("Jarvis has been removed.", "Uninstall Jarvis", "OK", "Information") }
