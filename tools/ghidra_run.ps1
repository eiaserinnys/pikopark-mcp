# Run a Ghidra script headless against the analysed pico_park project (read-only: -noanalysis, no save).
# usage: ghidra_run.ps1 Script.java arg1 arg2 ...
param([Parameter(Mandatory=$true)][string]$Script, [Parameter(ValueFromRemainingArguments=$true)][string[]]$ScriptArgs)
$root = "C:\WorkSpace\pikopark-mcp\re"
$log = "$root\ghidra\last_script.log"
& "C:\Tools\ghidra_12.2_PUBLIC\support\analyzeHeadless.bat" "$root\ghidra" pico_park -process pico_park.exe -noanalysis -readOnly `
    -scriptPath "$root\scripts" -postScript $Script @ScriptArgs *> $log
"exit=$LASTEXITCODE"
Select-String -Path $log -Pattern 'ERROR|Exception|SCRIPT' | Select-Object -First 15 | ForEach-Object { $_.Line }
