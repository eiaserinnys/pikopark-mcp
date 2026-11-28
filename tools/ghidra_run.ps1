# Run a Ghidra script headless against the analysed pico_park project (read-only: -noanalysis, no save).
# usage: ghidra_run.ps1 Script.java arg1 arg2 ...
# Ghidra: $env:GHIDRA_INSTALL_DIR, else the newest C:\Tools\ghidra_*.
param([Parameter(Mandatory=$true)][string]$Script, [Parameter(ValueFromRemainingArguments=$true)][string[]]$ScriptArgs)
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\re")).Path
$log = "$root\ghidra\last_script.log"
$ghidra = $env:GHIDRA_INSTALL_DIR
if (-not $ghidra) { $ghidra = Get-ChildItem "C:\Tools\ghidra_*" -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1 -ExpandProperty FullName }
$headless = if ($ghidra) { Join-Path $ghidra "support\analyzeHeadless.bat" } else { $null }
if (-not $headless -or -not (Test-Path $headless)) { throw "Ghidra not found: set GHIDRA_INSTALL_DIR (folder with support\analyzeHeadless.bat)" }
& $headless "$root\ghidra" pico_park -process pico_park.exe -noanalysis -readOnly `
    -scriptPath "$root\scripts" -postScript $Script @ScriptArgs *> $log
"exit=$LASTEXITCODE"
Select-String -Path $log -Pattern 'ERROR|Exception|SCRIPT' | Select-Object -First 15 | ForEach-Object { $_.Line }
