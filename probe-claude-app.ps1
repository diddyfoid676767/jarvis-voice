# Tests whether Jarvis can drive the Claude desktop app. It restarts the app once with a debugging door open
# on this laptop only (127.0.0.1:9334), then checks that the door answers. Nothing is sent anywhere.
Add-Type -AssemblyName System.Windows.Forms
$Title = "Jarvis: Claude app test"; $Port = 9334; $Log = "C:\Dashboard\jarvis\probe-claude-app.txt"
function Say($m) { $m | Add-Content -Path $Log; Write-Host $m }
"" | Set-Content $Log
try {
  $procs = Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match '^claude' -and $_.Path -and $_.Path -notmatch '\\\.local\\bin\\' }
  if (-not $procs) { [void][Windows.Forms.MessageBox]::Show("Open the Claude desktop app first (so I can find where it lives), then run this again.", $Title); exit 1 }
  $exe = ($procs | Where-Object { $_.MainWindowTitle } | Select-Object -First 1).Path
  if (-not $exe) { $exe = $procs[0].Path }
  Say "Claude app found: $exe"
  $ok = [Windows.Forms.MessageBox]::Show("This closes the Claude desktop app and opens it again for a moment with a test door open. Save anything you're typing in it first.`n`nContinue?", $Title, "OKCancel", "Question")
  if ($ok -ne "OK") { exit 0 }
  $procs | ForEach-Object { try { Stop-Process -Id $_.Id -Force } catch {} }
  Start-Sleep -Seconds 3
  Start-Process -FilePath $exe -ArgumentList "--remote-debugging-port=$Port"
  $res = $null
  for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 1
    try { $res = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/json/version" -TimeoutSec 2; break } catch {}
  }
  if ($res) {
    Say "RESULT: WORKS. The Claude app answered ($($res.Browser))."
    try { (Invoke-RestMethod -Uri "http://127.0.0.1:$Port/json/list" -TimeoutSec 3) | ForEach-Object { Say ("page: " + $_.title + " | " + ($_.url -replace '\?.*$','')) } } catch {}
    [void][Windows.Forms.MessageBox]::Show("Good news: the Claude app can be driven. Tell Jarvis's chat: 'the test worked'.", $Title)
  } else {
    Say "RESULT: DOES NOT WORK. The app didn't open the test door."
    Start-Process -FilePath $exe
    [void][Windows.Forms.MessageBox]::Show("The Claude app didn't open the test door, so Jarvis can't drive it that way. I've reopened it normally. Tell Jarvis's chat: 'the test failed'.", $Title)
  }
} catch { Say ("Problem: " + $_.Exception.Message); [void][Windows.Forms.MessageBox]::Show("Something went wrong: " + $_.Exception.Message, $Title) }
