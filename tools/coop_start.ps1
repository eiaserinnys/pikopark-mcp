# Start agent\run_coop.py as its own process: created through WMI, so it is not part of the console, job or
# tool that started it and keeps running when they end. Output: agent\logs\coop-console.log; the run's folder
# is written to agent\logs\coop-latest.txt. Stop it with tools\coop_stop.ps1.
# usage: tools\coop_start.ps1 --until-clears 1 --retry-first      (arguments go to run_coop.py)
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$py = Join-Path $root ".venv\Scripts\python.exe"
$log = Join-Path $root "agent\logs\coop-console.log"
New-Item -ItemType Directory -Force (Join-Path $root "agent\logs") | Out-Null
$runArgs = ($args | ForEach-Object { "`"$_`"" }) -join " "
$cmd = "cmd.exe /c set PYTHONIOENCODING=utf-8&& `"$py`" -u `"$root\agent\run_coop.py`" $runArgs > `"$log`" 2>&1"
$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmd; CurrentDirectory = $root }
if ($r.ReturnValue -ne 0) { throw "could not start run_coop.py (Win32_Process.Create returned $($r.ReturnValue))" }
"started run_coop.py (cmd pid $($r.ProcessId)); console: $log"
