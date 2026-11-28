# Print the proxy log (opened with sharing, the game keeps writing it).
param([int]$Tail = 0)
$path = Join-Path (& "$PSScriptRoot\gamedir.ps1") "pikoagent.log"
$fs = [System.IO.File]::Open($path, 'Open', 'Read', 'ReadWrite')
$sr = New-Object System.IO.StreamReader -ArgumentList $fs
$lines = $sr.ReadToEnd() -split "`n"
$sr.Close()
if ($Tail -gt 0) { $lines | Select-Object -Last $Tail } else { $lines }
