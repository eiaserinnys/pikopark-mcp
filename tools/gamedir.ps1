# Print the PICO PARK game folder (the one holding pico_park.exe).
# Order: $env:PIKOPARK_GAME_DIR, then every Steam library in libraryfolders.vdf that has appmanifest_1509960.acf.
# Other scripts call it: $game = & "$PSScriptRoot\gamedir.ps1"
$ErrorActionPreference = 'Stop'
$appId = '1509960'

if ($env:PIKOPARK_GAME_DIR) {
    if (-not (Test-Path (Join-Path $env:PIKOPARK_GAME_DIR 'pico_park.exe'))) {
        throw "PIKOPARK_GAME_DIR='$env:PIKOPARK_GAME_DIR' has no pico_park.exe"
    }
    return (Resolve-Path $env:PIKOPARK_GAME_DIR).Path
}

$steam = $null
foreach ($k in @(@('HKCU:\Software\Valve\Steam', 'SteamPath'), @('HKLM:\SOFTWARE\WOW6432Node\Valve\Steam', 'InstallPath'))) {
    $v = (Get-ItemProperty $k[0] -ErrorAction SilentlyContinue).($k[1])
    if ($v -and (Test-Path $v)) { $steam = $v; break }
}
if (-not $steam) { $steam = Join-Path ${env:ProgramFiles(x86)} 'Steam' }

$libs = @($steam)
$vdf = Join-Path $steam 'steamapps\libraryfolders.vdf'
if (Test-Path $vdf) {
    foreach ($m in [regex]::Matches((Get-Content $vdf -Raw), '"path"\s+"([^"]+)"')) { $libs += $m.Groups[1].Value -replace '\\\\', '\' }
}

$libs = $libs | ForEach-Object { [System.IO.Path]::GetFullPath($_).TrimEnd('\') } | Sort-Object -Unique
foreach ($lib in $libs) {
    $acf = Join-Path $lib "steamapps\appmanifest_$appId.acf"
    if (-not (Test-Path $acf)) { continue }
    $m = [regex]::Match((Get-Content $acf -Raw), '"installdir"\s+"([^"]+)"')
    if (-not $m.Success) { continue }
    $dir = Join-Path $lib ("steamapps\common\" + $m.Groups[1].Value)
    if (Test-Path (Join-Path $dir 'pico_park.exe')) { return (Resolve-Path $dir).Path }
}
throw "PICO PARK (app $appId) not found in Steam libraries ($($libs -join '; ')). Install it or set PIKOPARK_GAME_DIR."
