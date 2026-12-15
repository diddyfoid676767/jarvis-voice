# Lets Jarvis start songs on Spotify by itself. Your Spotify developer app keys are saved ONLY on this laptop
# (C:\Dashboard\jarvis\spotify-keys.json, readable only by your Windows account). Never paste them in chat.
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$Title = "Jarvis Spotify"; $Dest = "C:\Dashboard\jarvis"
function Tell($t, $icon = "Information") { [void][Windows.Forms.MessageBox]::Show($t, $Title, "OK", $icon) }
function Ask($label, $hidden) {
  $form = New-Object Windows.Forms.Form -Property @{ Text = $Title; Width = 520; Height = 200; StartPosition = "CenterScreen"; TopMost = $true; FormBorderStyle = "FixedDialog"; MaximizeBox = $false }
  $lbl = New-Object Windows.Forms.Label -Property @{ Text = $label; Left = 15; Top = 15; Width = 480; Height = 40 }
  $box = New-Object Windows.Forms.TextBox -Property @{ Left = 15; Top = 60; Width = 475; UseSystemPasswordChar = $hidden }
  $ok = New-Object Windows.Forms.Button -Property @{ Text = "Save"; Left = 300; Top = 105; Width = 90; DialogResult = "OK" }
  $no = New-Object Windows.Forms.Button -Property @{ Text = "Cancel"; Left = 400; Top = 105; Width = 90; DialogResult = "Cancel" }
  $form.Controls.AddRange(@($lbl, $box, $ok, $no)); $form.AcceptButton = $ok; $form.CancelButton = $no
  if ($form.ShowDialog() -ne "OK") { return $null }
  return $box.Text.Trim().Trim('"', "'")
}
try {
  [void][Windows.Forms.MessageBox]::Show("One-time setup (free):`n`n1. Go to developer.spotify.com/dashboard and log in`n2. Create app: any name, any description, Redirect URI: http://127.0.0.1:8888/callback, tick Web API`n3. Open the app > Settings and copy the Client ID and the Client secret`n`nClick OK, then paste each into the next two boxes.", $Title, "OK", "Information")
  $id = Ask "Paste the Client ID (saved only on this laptop)." $false
  if (-not $id) { exit 0 }
  $secret = Ask "Paste the Client secret (saved only on this laptop)." $true
  if (-not $secret) { exit 0 }
  # check they work before saving
  $cred = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("${id}:${secret}"))
  try {
    $r = Invoke-RestMethod -Method Post -Uri "https://accounts.spotify.com/api/token" -Headers @{ Authorization = "Basic $cred" } -Body "grant_type=client_credentials" -ContentType "application/x-www-form-urlencoded" -TimeoutSec 20
    if (-not $r.access_token) { throw "No token came back." }
  } catch { Tell "Spotify didn't accept those keys, so nothing was saved. Check you copied the Client ID and the Client secret and run SET-SPOTIFY again." "Warning"; exit 1 }
  $File = Join-Path $Dest "spotify-keys.json"
  @{ clientId = $id; clientSecret = $secret } | ConvertTo-Json | Set-Content -Path $File -Encoding ASCII
  icacls $File /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
  Tell "Spotify connected. Now 'Hey Jarvis, play Blinding Lights on Spotify' starts the song by itself.`n`n(The Spotify app must be installed and logged in on this laptop.)"
} catch { Tell ("Something went wrong:`n`n" + $_.Exception.Message) "Error" }
