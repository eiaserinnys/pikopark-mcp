# Sign the play agent's own Claude Code config folder in (interactive: browser approval, then paste the code).
# Same folder agent\run_agent.py uses; the user's own Claude Code login is not touched.
# Run it in a visible console: powershell -NoExit -File tools\agent_login.ps1
$env:CLAUDE_CONFIG_DIR = Join-Path $env:LOCALAPPDATA "pikopark-agent\claude-config"
New-Item -ItemType Directory -Force $env:CLAUDE_CONFIG_DIR | Out-Null
$claude = Join-Path $env:USERPROFILE ".local\bin\claude.exe"
if (-not (Test-Path $claude)) { $claude = (Get-Command claude -ErrorAction Stop).Source }
"CLAUDE_CONFIG_DIR = $env:CLAUDE_CONFIG_DIR"
"claude = $claude ($(& $claude --version))"
$opts = @()
if ((& $claude auth login --help | Out-String) -match '--claudeai') { $opts += '--claudeai' }   # older CLIs lack it
& $claude auth login @opts
& $claude auth status
