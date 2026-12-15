# Garmin watch helper for the bedroom TV dashboard
# -------------------------------------------------
# Runs quietly on the laptop. Reads your Garmin Personal API key from a file
# next to this script (garmin-key.txt), gets today's steps, sleep and resting
# heart rate from Garmin, and hands them to the dashboard at
# http://localhost:8765/health . Nothing is sent anywhere except Garmin.
# It also passes messages from Jarvis (the voice assistant) to the dashboard
# at http://localhost:8765/jarvis so answers show up on the TV.
#
# Your key never goes in the dashboard, in chat, or in shared folders.

$Port     = 8765
$KeyFile  = Join-Path $PSScriptRoot "garmin-key.txt"
$LogFile  = Join-Path $PSScriptRoot "garmin-helper.log"
$Base     = "https://personal.connectapi.garmin.com"
$CacheMin = 10   # ask Garmin at most once every 10 minutes
$CalFile  = Join-Path $PSScriptRoot "calendar-link.txt"   # your secret Google Calendar link lives ONLY here
$script:ics = $null; $script:icsAt = [datetime]::MinValue

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$script:token = $null; $script:tokenAt = [datetime]::MinValue
$script:cache = $null; $script:cacheAt = [datetime]::MinValue
$script:lastError = ""
$script:jarvis = '{"id":0,"state":"idle","timers":[]}'   # latest message from Jarvis, kept as raw JSON

function Log($msg) { "$(Get-Date -Format s)  $msg" | Add-Content -Path $LogFile }

# Windows' built-in secure-connection code (used by PowerShell and curl.exe) gets rejected by Garmin
# ("Could not create SSL/TLS secure channel"). So Garmin calls go through the Python that Jarvis already
# installed, which brings its own. The key is passed on stdin, never on a command line.
function CurlCall([string]$Method, [string]$Url, [string]$Auth) {
  $py = "C:\Dashboard\jarvis\venv\Scripts\python.exe"; $fetch = Join-Path $PSScriptRoot "garmin-fetch.py"
  if (-not (Test-Path $py))    { throw "HTTP 0 Python for Jarvis isn't installed yet (run JARVIS-SETUP first)" }
  if (-not (Test-Path $fetch)) { throw "HTTP 0 garmin-fetch.py is missing (run UPDATE-JARVIS-NOW)" }
  $req = @{ method = $Method; url = $Url; auth = $Auth } | ConvertTo-Json -Compress
  $out = $req | & $py $fetch 2>&1
  $lines = @($out | ForEach-Object { "$_" })
  $code = 0; if ($lines.Count -and $lines[-1] -match '^\d{1,3}$') { $code = [int]$lines[-1]; $lines = if ($lines.Count -gt 1) { $lines[0..($lines.Count - 2)] } else { @() } }
  $body = ($lines -join "`n")
  if ($code -eq 0) { throw "HTTP 0 $($body.Substring(0, [math]::Min(200, $body.Length)))" }
  if ($code -ge 400) { throw "HTTP $code $($body.Substring(0, [math]::Min(200, $body.Length)))" }
  return $body
}

function Explain($err) {
  if ($err.Exception.Message -match '^HTTP \d') { return $err.Exception.Message }
  $code = ""; $body = ""
  try { if ($err.Exception.Response) { $code = "HTTP " + [int]$err.Exception.Response.StatusCode } } catch {}
  try { if ($err.ErrorDetails.Message) { $body = $err.ErrorDetails.Message } } catch {}
  if (-not $body) { try { $sr = New-Object IO.StreamReader($err.Exception.Response.GetResponseStream()); $body = $sr.ReadToEnd() } catch {} }
  if ($body.Length -gt 200) { $body = $body.Substring(0, 200) }
  $msg = $err.Exception.Message
  "($code) $msg $body".Trim()
}

function Retry([scriptblock]$Do) {
  for ($i = 1; $i -le 3; $i++) {
    try { return & $Do } catch {
      $code = 0; if ($_.Exception.Message -match '^HTTP (\d{3})') { $code = [int]$Matches[1] }
      if ($i -eq 3 -or ($code -ne 0 -and $code -lt 500 -and $code -ne 429)) { throw }
      Log "Garmin temporary problem (try $i): $(Explain $_)"; Start-Sleep -Seconds (2 * $i)
    }
  }
}

function Get-Token([switch]$Force) {
  if (-not $Force -and $script:token -and ((Get-Date) - $script:tokenAt).TotalHours -lt 20) { return $script:token }
  if (-not (Test-Path $KeyFile)) { throw "No key file. Put your Garmin key in $KeyFile" }
  $key = (Get-Content $KeyFile -Raw).Trim().Trim('"', "'")
  $key = $key -replace '^(?i)apikey\s+', '' -replace '\s', ''
  if (-not $key) { throw "Key file is empty" }
  try {
    $c = Retry { CurlCall "POST" "$Base/personalapitoken-service/personal-api/personal-api-key/token" "ApiKey $key" }
  } catch { throw "Garmin did not accept the key. $(Explain $_)" }
  $script:token = ([string]$c).Trim('"', ' ', "`r", "`n")
  if ($script:token -notlike "eyJ*") { throw "Garmin's answer didn't look like a token (it started with '$($script:token.Substring(0, [math]::Min(12, $script:token.Length)))')" }
  $script:tokenAt = Get-Date
  Log "Got a new Garmin token"
  return $script:token
}

function Garmin($path) {
  try {
    $tk = Get-Token
    return (Retry { CurlCall "GET" "$Base$path" "Bearer $tk" }) | ConvertFrom-Json
  } catch {
    if ($_.Exception.Message -match '^HTTP 401') {
      return (CurlCall "GET" "$Base$path" "Bearer $(Get-Token -Force)") | ConvertFrom-Json
    }
    throw
  }
}

# Look through Garmin's reply for the first field with one of these names
function Find($obj, [string[]]$names) {
  if ($null -eq $obj) { return $null }
  if ($obj -is [array]) { for ($k = $obj.Count - 1; $k -ge 0; $k--) { $v = Find $obj[$k] $names; if ($null -ne $v) { return $v } }; return $null }   # newest entry first
  if ($obj -is [Management.Automation.PSCustomObject]) {
    foreach ($n in $names) { $p = $obj.PSObject.Properties[$n]; if ($p -and $null -ne $p.Value -and -not ($p.Value -is [Management.Automation.PSCustomObject]) -and -not ($p.Value -is [array])) { return $p.Value } }
    foreach ($p in $obj.PSObject.Properties) { if ($p.Value -is [Management.Automation.PSCustomObject] -or $p.Value -is [array]) { $v = Find $p.Value $names; if ($null -ne $v) { return $v } } }
  }
  return $null
}

# List field names only (no values), to help fix things if Garmin changes names
function Keys($obj, $prefix = "") {
  $out = @()
  if ($obj -is [array]) { $out += "$prefix(items: $($obj.Count))"; if ($obj.Count) { $out += Keys $obj[0] "$prefix[]" }; return $out }
  if ($obj -is [Management.Automation.PSCustomObject]) {
    foreach ($p in $obj.PSObject.Properties) {
      $out += "$prefix$($p.Name)"
      if ($p.Value -is [Management.Automation.PSCustomObject] -or $p.Value -is [array]) { $out += Keys $p.Value "$prefix$($p.Name)." }
    }
  }
  return $out
}

function Get-Health {
  if ($script:cache -and ((Get-Date) - $script:cacheAt).TotalMinutes -lt $CacheMin) { return $script:cache }
  $today = Get-Date -Format "yyyy-MM-dd"
  $from  = (Get-Date).AddDays(-2).ToString("yyyy-MM-dd")   # a few days, so a late watch sync still shows the latest day
  Get-Token | Out-Null   # a rejected key stops here with a clear message
  $problems = @(); $sum = $null; $sleep = $null
  try { $sum = Garmin "/usersummary-service/v2/dailysummaries?startDate=$from&endDate=$today" } catch { $problems += "steps/heart: $(Explain $_)"; Log "Summary: $(Explain $_)" }
  try { $sleep = Garmin "/sleep-service/sleep/dailySleepSummariesByDate?startDate=$from&endDate=$today" } catch { $problems += "sleep: $(Explain $_)"; Log "Sleep: $(Explain $_)" }

  # Garmin's daily summary: data[] newest day first, with movement.steps.value and heartRate.restingValue
  $days = @(); if ($sum -and $sum.data) { $days = @($sum.data | Sort-Object { [string]$_.calendarDate } -Descending) }
  $steps = $null; $rhr = $null
  foreach ($d in $days) { if ($null -eq $steps -and $d.movement -and $d.movement.steps -and $null -ne $d.movement.steps.value) { $steps = $d.movement.steps.value } }
  foreach ($d in $days) { if ($null -eq $rhr -and $d.heartRate -and $null -ne $d.heartRate.restingValue) { $rhr = $d.heartRate.restingValue } }
  if ($null -eq $steps) { $steps = Find $sum @("totalSteps", "stepCount") }
  if ($null -eq $rhr)   { $rhr   = Find $sum @("restingHeartRate", "restingHeartRateValue", "restingHR") }
  $secs  = Find $sleep @("sleepTimeSeconds", "totalSleepSeconds", "sleepDurationSeconds", "durationInSeconds")
  if ($null -eq $secs) {
    $parts = @("deepSleepSeconds", "lightSleepSeconds", "remSleepSeconds") | ForEach-Object { Find $sleep @($_) } | Where-Object { $null -ne $_ }
    if ($parts) { $secs = ($parts | Measure-Object -Sum).Sum }
  }
  $script:cache = [ordered]@{
    steps        = $steps
    sleepMinutes = $(if ($null -ne $secs) { [int][math]::Round($secs / 60) } else { $null })
    restingHr    = $rhr
    updated      = (Get-Date -Format s)
    problems     = $problems
  }
  if (-not $problems.Count) { $script:cacheAt = Get-Date }   # don't cache failures: retry next time
  $script:lastFields = @{ dailySummary = @(Keys $sum); sleep = @(Keys $sleep) }
  return $script:cache
}

# Calendar: fetches your private iCal link (from calendar-link.txt) at most every 10 minutes and hands the
# calendar text to the dashboard. The link itself is never sent to the page or written to the log.
function Get-Calendar {
  if (-not (Test-Path $CalFile)) { return @{ ok = $false; error = "no-link" } }
  if ($script:ics -and ((Get-Date) - $script:icsAt).TotalMinutes -lt 10) { return @{ ok = $true; ics = $script:ics } }
  $link = (Get-Content $CalFile -Raw).Trim()
  if ($link -notmatch '^https://') { return @{ ok = $false; error = "no-link" } }
  try {
    $r = Invoke-WebRequest -UseBasicParsing -Uri $link -TimeoutSec 15
    $txt = $r.Content; if ($txt -is [byte[]]) { $txt = [Text.Encoding]::UTF8.GetString($txt) }
    if ($txt -notmatch 'BEGIN:VCALENDAR') { Log "Calendar link didn't return a calendar"; return @{ ok = $false; error = "not-a-calendar" } }
    $script:ics = $txt; $script:icsAt = Get-Date
    return @{ ok = $true; ics = $txt }
  } catch {
    $code = ""; try { $code = "HTTP " + [int]$_.Exception.Response.StatusCode } catch {}
    Log "Calendar fetch failed $code"   # no link or details logged
    if ($script:ics) { return @{ ok = $true; ics = $script:ics; stale = $true } }
    return @{ ok = $false; error = "fetch-failed $code" }
  }
}

function Reply($ctx, $code, $obj, [string]$raw) {
  if (-not $raw) { $raw = ($obj | ConvertTo-Json -Depth 5) }
  $bytes = [Text.Encoding]::UTF8.GetBytes($raw)
  $res = $ctx.Response
  $res.StatusCode = $code
  $res.ContentType = "application/json"
  $res.Headers.Add("Access-Control-Allow-Origin", "*")
  $res.Headers.Add("Access-Control-Allow-Private-Network", "true")
  $res.Headers.Add("Cache-Control", "no-store")
  $res.OutputStream.Write($bytes, 0, $bytes.Length)
  $res.Close()
}

$listener = New-Object Net.HttpListener
$listener.Prefixes.Add("http://localhost:$Port/")
$listener.Start()
Log "Helper started on http://localhost:$Port"

while ($listener.IsListening) {
  $ctx = $listener.GetContext()
  try {
    switch ($ctx.Request.Url.AbsolutePath) {
      "/health" { Reply $ctx 200 (Get-Health) }
      "/jarvis" {
        # Jarvis (voice assistant) posts what the TV should show; the dashboard reads it back.
        if ($ctx.Request.HttpMethod -eq "POST") {
          $body = (New-Object IO.StreamReader($ctx.Request.InputStream, [Text.Encoding]::UTF8)).ReadToEnd()
          [void]($body | ConvertFrom-Json)   # throws if it isn't valid JSON
          $script:jarvis = $body
          Reply $ctx 200 @{ ok = $true }
        } else { Reply $ctx 200 $null $script:jarvis }
      }
      "/calendar" { Reply $ctx 200 (Get-Calendar) }
      "/fields" { [void](Get-Health); Reply $ctx 200 $script:lastFields }
      "/"       { Reply $ctx 200 @{ ok = $true; lastError = $script:lastError; try = "/health" } }
      default   { Reply $ctx 404 @{ error = "not found" } }
    }
    $script:lastError = ""
  } catch {
    $script:lastError = $_.Exception.Message
    Log "Error: $($script:lastError)"
    try { Reply $ctx 502 @{ error = $script:lastError } } catch {}
  }
}
