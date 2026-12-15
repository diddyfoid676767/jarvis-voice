# One-click setup for "Hey Jarvis". Safe to run again any time.
# Needs internet once (to download Python pieces and the speech model). No keys or passwords are asked for.
# Programs like Python print warnings to the error stream; do not treat those as crashes.
# Real problems are caught by the checks and "throw" lines below.
$ErrorActionPreference = "Continue"
$Dest = "C:\Dashboard\jarvis"
function Step($t) { Write-Host "`n== $t" -ForegroundColor Cyan }

Step "1/6 Copying Jarvis to $Dest"
New-Item -ErrorAction Stop -ItemType Directory -Force -Path $Dest | Out-Null
foreach ($f in "jarvis.py","requirements.txt","jarvis-settings.json","start-jarvis.cmd","update-jarvis.ps1","UPDATE-JARVIS-NOW.cmd","VERSION") {
  $src = Join-Path $PSScriptRoot $f
  if (Test-Path $src) {
    if ($f -eq "jarvis-settings.json" -and (Test-Path (Join-Path $Dest $f))) { continue }  # keep your own settings
    Copy-Item -ErrorAction Stop $src $Dest -Force
  }
}
Get-ChildItem $Dest | Unblock-File

Step "2/6 Checking Python"
function Find-Python {
  $paths = @(
    "$env:LocalAppData\Programs\Python\Python312\python.exe",
    "$env:LocalAppData\Programs\Python\Python311\python.exe",
    "$env:LocalAppData\Programs\Python\Python313\python.exe",
    "$env:ProgramFiles\Python312\python.exe", "$env:ProgramFiles\Python311\python.exe")
  foreach ($p in $paths) { if (Test-Path $p) { return $p } }
  foreach ($name in "python", "python3") {
    $c = Get-Command $name -ErrorAction SilentlyContinue
    if ($c -and $c.Source -notlike "*WindowsApps*") {
      $v = & $c.Source --version 2>&1
      if ($v -match "Python 3\.(1[0-3])") { return $c.Source }
    }
  }
  return $null
}
$py = Find-Python
if (-not $py) {
  Write-Host "Installing Python 3.12 (this takes a minute)..."
  winget install -e --id Python.Python.3.12 --source winget --scope user --accept-package-agreements --accept-source-agreements
  $py = Find-Python
}
if (-not $py) {
  Write-Host "winget didn't work, downloading Python directly..."
  $inst = Join-Path $env:TEMP "python-3.12-installer.exe"
  Invoke-WebRequest -ErrorAction Stop "https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe" -OutFile $inst
  Start-Process $inst -ArgumentList "/quiet InstallAllUsers=0 PrependPath=1 Include_test=0" -Wait
  $py = Find-Python
}
if (-not $py) { throw "Couldn't install Python. Please install Python 3.12 from python.org (tick 'Add python.exe to PATH'), then run this setup again." }
Write-Host "Using: $py"

Step "3/6 Installing Jarvis's parts (a few minutes)"
$vpy = "$Dest\venv\Scripts\python.exe"
if (-not (Test-Path $vpy)) { & $py -m venv "$Dest\venv"; if (-not (Test-Path $vpy)) { throw "Couldn't create Jarvis's Python folder." } }
& $vpy -m pip install --upgrade pip --quiet 2>&1 | Out-Null
& $vpy -m pip install -r "$Dest\requirements.txt"
if ($LASTEXITCODE -ne 0) { throw "Installing Jarvis's parts failed. Check your internet and run this setup again." }

# Some Windows laptops are missing Microsoft's Visual C++ runtime, which the wake-word engine needs.
cmd /c "`"$vpy`" -c `"import onnxruntime`" >nul 2>&1"
if ($LASTEXITCODE -ne 0) {
  Write-Host "Installing a Microsoft component Jarvis needs (click Yes if Windows asks)..."
  $vc = Join-Path $env:TEMP "vc_redist.x64.exe"
  Invoke-WebRequest -ErrorAction Stop "https://aka.ms/vs/17/release/vc_redist.x64.exe" -OutFile $vc
  Start-Process $vc -ArgumentList "/install /quiet /norestart" -Wait -Verb RunAs
  cmd /c "`"$vpy`" -c `"import onnxruntime`" >nul 2>&1"
  if ($LASTEXITCODE -ne 0) {
    & $vpy -m pip install --force-reinstall onnxruntime --quiet
    cmd /c "`"$vpy`" -c `"import onnxruntime`" >nul 2>&1"
    if ($LASTEXITCODE -ne 0) { throw "The wake-word engine still won't start. Restart the laptop, then run this setup again. If it keeps failing, send the error text to Claude." }
  }
}

Step "4/6 Downloading the Hey Jarvis wake word"
& $vpy -c "import openwakeword; openwakeword.utils.download_models(['hey_jarvis'])"
if ($LASTEXITCODE -ne 0) { throw "Couldn't download the Hey Jarvis wake word. Check your internet and run this setup again." }

Step "5/6 Downloading the speech model (about 40 MB)"
$mdir = "$Dest\models"; New-Item -ErrorAction Stop -ItemType Directory -Force -Path $mdir | Out-Null
if (-not (Test-Path "$mdir\vosk\am")) {
  $zip = "$mdir\vosk.zip"
  Invoke-WebRequest -ErrorAction Stop "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip" -OutFile $zip
  Expand-Archive -ErrorAction Stop $zip -DestinationPath $mdir -Force
  Move-Item -ErrorAction Stop "$mdir\vosk-model-small-en-us-0.15" "$mdir\vosk" -Force
  Remove-Item $zip
}

Step "6/6 Starting Jarvis whenever the laptop turns on"
$startup = [Environment]::GetFolderPath("Startup")
$lnk = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $startup "Jarvis.lnk"))
$lnk.TargetPath = "$Dest\start-jarvis.cmd"; $lnk.WindowStyle = 7; $lnk.Save()
$d = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "Update Jarvis.lnk"))
$d.TargetPath = "$Dest\UPDATE-JARVIS-NOW.cmd"; $d.WindowStyle = 7; $d.Save()
# Nightly update check at 3:30 am (no admin needed)
schtasks /Create /F /SC DAILY /ST 03:30 /TN "Jarvis update" /TR "powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File C:\Dashboard\jarvis\update-jarvis.ps1" 2>&1 | Out-Null
Get-CimInstance Win32_Process | Where-Object { $_.Name -like "python*.exe" -and $_.CommandLine -like "*jarvis.py*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Process "$Dest\start-jarvis.cmd" -WindowStyle Hidden

# One-time: sign in to Claude in Jarvis's own Chrome window (so Jarvis can open voice mode by itself)
Add-Type -AssemblyName System.Windows.Forms
$r = [Windows.Forms.MessageBox]::Show("Last step: sign in to Claude once, so Jarvis can open Claude's voice mode by itself.`n`nA Chrome window will open. Sign in to claude.ai, then close that window.`n`n(Your login stays in that Chrome window on this laptop only. Jarvis never sees it.)`n`nDo it now?", "Jarvis setup", "YesNo", "Question")
if ($r -eq "Yes") {
  $chrome = @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe","${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe","$env:LocalAppData\Google\Chrome\Application\chrome.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
  Start-Process $chrome "--user-data-dir=C:\Dashboard\jarvis-chrome --use-fake-ui-for-media-stream https://claude.ai/login"
}
Write-Host "`nAll done. Say: 'Hey Jarvis, what time is it?'" -ForegroundColor Green
