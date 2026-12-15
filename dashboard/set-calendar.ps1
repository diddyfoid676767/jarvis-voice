# Connects your Google Calendar to the dashboard. The secret link is saved ONLY on this laptop
# (C:\Dashboard\calendar-link.txt, readable only by your Windows account). Never paste it in chat.
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Dest = "C:\Dashboard"; $Title = "Dashboard calendar"
function Tell($t, $icon = "Information") { [void][Windows.Forms.MessageBox]::Show($t, $Title, "OK", $icon) }
try {
  New-Item -ItemType Directory -Force -Path $Dest | Out-Null
  $File = Join-Path $Dest "calendar-link.txt"
  [void][Windows.Forms.MessageBox]::Show("In Google Calendar on a computer:`n`n1. Click the gear > Settings`n2. Pick your calendar on the left (under 'Settings for my calendars')`n3. Scroll to 'Integrate calendar'`n4. Copy 'Secret address in iCal format' (the long link ending in .ics)`n`nThen click OK here and paste it into the next box.", $Title, "OK", "Information")
  $form = New-Object Windows.Forms.Form -Property @{ Text = $Title; Width = 520; Height = 210; StartPosition = "CenterScreen"; TopMost = $true; FormBorderStyle = "FixedDialog"; MaximizeBox = $false }
  $lbl  = New-Object Windows.Forms.Label   -Property @{ Text = "Paste your secret iCal link here (Ctrl+V). It is saved only on this laptop."; Left = 15; Top = 15; Width = 480; Height = 40 }
  $box  = New-Object Windows.Forms.TextBox -Property @{ Left = 15; Top = 60; Width = 475; UseSystemPasswordChar = $true }
  $ok   = New-Object Windows.Forms.Button  -Property @{ Text = "Save"; Left = 300; Top = 110; Width = 90; DialogResult = "OK" }
  $no   = New-Object Windows.Forms.Button  -Property @{ Text = "Cancel"; Left = 400; Top = 110; Width = 90; DialogResult = "Cancel" }
  $form.Controls.AddRange(@($lbl, $box, $ok, $no)); $form.AcceptButton = $ok; $form.CancelButton = $no
  if ($form.ShowDialog() -ne "OK" -or -not $box.Text.Trim()) { exit 0 }
  $link = $box.Text.Trim().Trim('"', "'") -replace '\s', ''
  if ($link -notmatch '^https://') { Tell "That doesn't look like a link (it should start with https://). Nothing was saved. Run SET-CALENDAR again." "Warning"; exit 1 }
  try {
    $r = Invoke-WebRequest -UseBasicParsing -Uri $link -TimeoutSec 30
    $txt = $r.Content; if ($txt -is [byte[]]) { $txt = [Text.Encoding]::UTF8.GetString($txt) }
    if ($txt -notmatch 'BEGIN:VCALENDAR') { throw "That link didn't return a calendar. Make sure you copied the 'Secret address in iCal format'." }
    $n = ([regex]::Matches($txt, 'BEGIN:VEVENT')).Count
  } catch { Tell ("Couldn't read the calendar from that link, so nothing was saved.`n`n" + $_.Exception.Message) "Warning"; exit 1 }
  Set-Content -Path $File -Value $link -NoNewline -Encoding ASCII
  icacls $File /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
  # Restart the helper so it picks up the new version, if it's installed
  Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object { $_.CommandLine -like "*garmin-helper.ps1*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  if (Test-Path (Join-Path $Dest "garmin-helper.ps1")) { Start-Process powershell -WindowStyle Hidden -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$Dest\garmin-helper.ps1`"" }
  Tell "Calendar connected! Found $n events.`n`nThey'll show in the Today panel within a minute or so (refresh the dashboard with F5 if you like)."
} catch { Tell ("Something went wrong:`n`n" + $_.Exception.Message) "Error" }
