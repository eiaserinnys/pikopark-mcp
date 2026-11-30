# Ask the running agent\run_coop.py to stop: it finishes like on a clear (recording closed, summary written).
# usage: tools\coop_stop.ps1 [RUN_DIR]     (default: the latest run, agent\logs\coop-latest.txt)
param([string]$RunDir)
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if (-not $RunDir) { $RunDir = (Get-Content (Join-Path $root "agent\logs\coop-latest.txt") -Raw).Trim() }
New-Item -ItemType File -Force (Join-Path $RunDir "STOP") | Out-Null
"stop requested: $RunDir (the run ends within a few seconds; turns in progress get up to 3 minutes)"
