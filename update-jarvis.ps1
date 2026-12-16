# Jarvis auto-updater. Runs at every start and nightly. Safe to run any time.
# Downloads the latest Jarvis from the public GitHub repo, checks it, swaps it in, restarts Jarvis.
# Your settings (jarvis-settings.json) are never touched. No keys or passwords are used.
param([switch]$Interactive)   # -Interactive shows pop-ups (used by the desktop button)
$Repo   = "diddyfoid676767/jarvis-voice"
$Branch = "main"
$Dest   = "C:\Dashboard\jarvis"
$Base   = "https://raw.githubusercontent.com/$Repo/$Branch/"
$Files  = "jarvis.py", "requirements.txt", "start-jarvis.cmd", "update-jarvis.ps1", "UPDATE-JARVIS-NOW.cmd", "COPY-JARVIS-LOG.cmd", "set-spotify.ps1", "SET-SPOTIFY.cmd", "SPOTIFY-LOGIN.cmd", "probe-claude-app.ps1", "PROBE-CLAUDE-APP.cmd"
$Log    = Join-Path $Dest "update.log"
function Log($m) { "$(Get-Date -Format s)  $m" | Add-Content -Path $Log }
function Tell($m) { if ($Interactive) { Add-Type -AssemblyName System.Windows.Forms; [void][Windows.Forms.MessageBox]::Show($m, "Jarvis update", "OK", "Information") } }

# Make sure the "Jarvis notes" desktop shortcut exists (opens memory.txt in Notepad)
function Ensure-NotesShortcut {
  try {
    $mem = Join-Path $Dest "memory.txt"
    if (-not (Test-Path $mem)) { "# Jarvis notes. One fact per line. Lines starting with # are ignored. Keep it short." | Set-Content -Path $mem }
    $lnkPath = Join-Path ([Environment]::GetFolderPath("Desktop")) "Jarvis notes.lnk"
    if (-not (Test-Path $lnkPath)) {
      $l = (New-Object -ComObject WScript.Shell).CreateShortcut($lnkPath)
      $l.TargetPath = "notepad.exe"; $l.Arguments = "`"$mem`""; $l.Save()
    }
    $cp = Join-Path $Dest "COPY-JARVIS-LOG.cmd"
    $lp = Join-Path ([Environment]::GetFolderPath("Desktop")) "Copy Jarvis log.lnk"
    if ((Test-Path $cp) -and -not (Test-Path $lp)) {
      $l2 = (New-Object -ComObject WScript.Shell).CreateShortcut($lp)
      $l2.TargetPath = $cp; $l2.WindowStyle = 7; $l2.Save()
    }
    $sp = Join-Path $Dest "SET-SPOTIFY.cmd"
    $sl = Join-Path ([Environment]::GetFolderPath("Desktop")) "Set up Jarvis Spotify.lnk"
    if ((Test-Path $sp) -and -not (Test-Path $sl) -and -not (Test-Path (Join-Path $Dest "spotify-keys.json"))) {
      $l3 = (New-Object -ComObject WScript.Shell).CreateShortcut($sl)
      $l3.TargetPath = $sp; $l3.WindowStyle = 7; $l3.Save()
    }
    $lg = Join-Path $Dest "SPOTIFY-LOGIN.cmd"
    $ll = Join-Path ([Environment]::GetFolderPath("Desktop")) "Jarvis Spotify sign-in.lnk"
    $kf = Join-Path $Dest "spotify-keys.json"
    if ((Test-Path $lg) -and -not (Test-Path $ll) -and (Test-Path $kf) -and -not ((Get-Content $kf -Raw) -match "refreshToken")) {
      $l4 = (New-Object -ComObject WScript.Shell).CreateShortcut($ll)
      $l4.TargetPath = $lg; $l4.Save()
    }
  } catch {}
}

# Keeps the dashboard page and watch/calendar helper up to date too (C:\Dashboard). Never touches
# your private files (calendar-link.txt, garmin-key.txt). Runs every time, even when Jarvis itself is current.
function Sync-Dashboard($hdr, $base) {
  try {
    $dd = "C:\Dashboard"; if (-not (Test-Path $dd)) { return }
    $dfiles = "dashboard.html", "garmin-helper.ps1", "start-garmin-helper.cmd", "set-calendar.ps1", "SET-CALENDAR.cmd", "garmin-fetch.py"
    $t = Join-Path $env:TEMP ("dash-update-" + [guid]::NewGuid()); New-Item -ItemType Directory -Path $t | Out-Null
    foreach ($f in $dfiles) { Invoke-WebRequest -UseBasicParsing -Headers $hdr -Uri ($base + "dashboard/" + $f + "?t=" + [guid]::NewGuid()) -OutFile (Join-Path $t $f) -TimeoutSec 60 }
    $helperChanged = $false; $changed = @()
    foreach ($f in $dfiles) {
      $dst = Join-Path $dd $f
      if ((-not (Test-Path $dst)) -or ((Get-FileHash $dst).Hash -ne (Get-FileHash (Join-Path $t $f)).Hash)) {
        Copy-Item (Join-Path $t $f) $dst -Force; $changed += $f
        if ($f -eq "garmin-helper.ps1") { $helperChanged = $true }
      }
    }
    Remove-Item $t -Recurse -Force -ErrorAction SilentlyContinue
    if ($changed.Count) {
      Log ("Dashboard files updated: " + ($changed -join ", "))
      Get-ChildItem $dd | Unblock-File
      if ($helperChanged) {
        Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object { $_.CommandLine -like "*garmin-helper.ps1*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
        Start-Sleep -Seconds 1
        Start-Process powershell -WindowStyle Hidden -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$dd\garmin-helper.ps1`""
      }
    }
  } catch { Log "Dashboard update skipped: $($_.Exception.Message)" }
}
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
try {
  # Ask GitHub for the newest commit (more reliable than a cached file), with caching switched off.
  $hdr = @{ "Cache-Control" = "no-cache"; "Pragma" = "no-cache"; "User-Agent" = "JarvisUpdater" }
  $remote = $null
  try {
    $api = Invoke-RestMethod -Headers $hdr -Uri ("https://api.github.com/repos/$Repo/commits/$Branch" + "?t=" + [guid]::NewGuid()) -TimeoutSec 20
    $remote = ([string]$api.sha).Substring(0, 12)
    $Base = "https://raw.githubusercontent.com/$Repo/$([string]$api.sha)/"   # files at this exact commit: never stale
  } catch {
    Log "GitHub API check failed ($($_.Exception.Message)); using the VERSION file instead"
    $v = (Invoke-WebRequest -UseBasicParsing -Headers $hdr -Uri ($Base + "VERSION?t=" + [guid]::NewGuid()) -TimeoutSec 20).Content
    $remote = ([string]$v).Trim()
  }
  $localFile = Join-Path $Dest "VERSION"
  $local = if (Test-Path $localFile) { (Get-Content $localFile -Raw).Trim() } else { "" }
  Ensure-NotesShortcut
  Sync-Dashboard $hdr $Base
  $missing = @($Files | Where-Object { -not (Test-Path (Join-Path $Dest $_)) })   # a new helper file added to the list: fetch it even if the version matches
  if (($remote -eq $local) -and ($missing.Count -eq 0)) { Log "Already up to date ($local)"; Tell "Jarvis is already up to date ($local)."; exit 0 }
  if ($missing.Count -gt 0) { Log ("Missing files: " + ($missing -join ", ")) }
  # Never restart Jarvis in the middle of a conversation (the desktop button can still force it)
  $busy = Join-Path $Dest ".busy"
  if ((-not $Interactive) -and (Test-Path $busy) -and (((Get-Date) - (Get-Item $busy).LastWriteTime).TotalSeconds -lt 20)) {
    Log "Jarvis is busy talking; will update $local -> $remote next time"; exit 0
  }
  Log "Updating $local -> $remote"
  $tmp = Join-Path $env:TEMP ("jarvis-update-" + [guid]::NewGuid())
  New-Item -ItemType Directory -Path $tmp | Out-Null
  foreach ($f in $Files) { Invoke-WebRequest -UseBasicParsing -Headers $hdr -Uri ($Base + $f + "?t=" + [guid]::NewGuid()) -OutFile (Join-Path $tmp $f) -TimeoutSec 60 }
  $vpy = Join-Path $Dest "venv\Scripts\python.exe"
  & cmd /c "`"$vpy`" -m py_compile `"$tmp\jarvis.py`" >nul 2>&1"
  if ($LASTEXITCODE -ne 0) { Log "New jarvis.py didn't pass the check; keeping the old version."; Tell "The new version didn't pass its safety check, so I kept your current one."; exit 1 }
  $reqChanged = (Get-FileHash "$tmp\requirements.txt").Hash -ne (Get-FileHash (Join-Path $Dest "requirements.txt")).Hash
  # Stop the running copy, swap files, start again
  Get-CimInstance Win32_Process | Where-Object { $_.Name -like "python*.exe" -and $_.CommandLine -like "*jarvis.py*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  Start-Sleep -Seconds 2
  $bak = Join-Path $Dest "backup"; New-Item -ItemType Directory -Force -Path $bak | Out-Null
  foreach ($f in $Files) {
    $t = Join-Path $Dest $f
    if (($f -ne "update-jarvis.ps1") -and (Test-Path $t)) { Copy-Item $t (Join-Path $bak $f) -Force }
    Copy-Item (Join-Path $tmp $f) $t -Force
  }
  if ($reqChanged) { & $vpy -m pip install -r (Join-Path $Dest "requirements.txt") --quiet 2>&1 | Out-Null }
  Set-Content -Path $localFile -Value $remote
  Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
  Start-Process (Join-Path $Dest "start-jarvis.cmd") -WindowStyle Hidden
  Ensure-NotesShortcut
  Log "Updated to $remote"
  Tell "Jarvis updated and restarted."
} catch {
  Log "Update check failed (will try again later): $($_.Exception.Message)"
  Tell "Couldn't check for updates right now. Check the internet and try again."
}
