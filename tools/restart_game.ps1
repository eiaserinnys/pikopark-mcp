# Close PICO PARK (if running), install the freshly built proxy DLL, relaunch.
# Default: start the exe directly (SteamAppId in the environment) so Steam does not inject its overlay,
# whose Present hook fights ours. -ViaSteam launches through Steam instead.
# Game folder: see gamedir.ps1 (PIKOPARK_GAME_DIR or the Steam library).
param([int]$WaitSeconds = 15, [switch]$ViaSteam)
$ErrorActionPreference = 'Stop'
$game = & "$PSScriptRoot\gamedir.ps1"
$dll  = Join-Path $PSScriptRoot "..\native\proxy\out\dinput8.dll"
if (-not (Test-Path $dll)) { throw "proxy DLL not built: $dll (run native\proxy\build.bat)" }
$ErrorActionPreference = 'Continue'
foreach ($p in @(Get-Process pico_park -ErrorAction SilentlyContinue)) {
    try { $null = $p.CloseMainWindow() } catch {}
    try { if (-not $p.WaitForExit(5000)) { Stop-Process -Id $p.Id -Force -Confirm:$false } } catch { try { Stop-Process -Id $p.Id -Force -Confirm:$false } catch {} }
}
Start-Sleep -Milliseconds 500
Copy-Item $dll "$game\dinput8.dll" -Force
if ($ViaSteam) {
    Start-Process "steam://rungameid/1509960"
} else {
    $env:SteamAppId = "1509960"; $env:SteamGameId = "1509960"
    Start-Process -FilePath "$game\pico_park.exe" -WorkingDirectory $game
}
$deadline = (Get-Date).AddSeconds(30)
while (-not (Get-Process pico_park -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
Start-Sleep -Seconds $WaitSeconds
Get-Process pico_park -ErrorAction SilentlyContinue | ForEach-Object {
    "{0} title='{1}' overlay={2}" -f $_.Id, $_.MainWindowTitle, [bool]($_.Modules | Where-Object ModuleName -match 'overlay')
}
