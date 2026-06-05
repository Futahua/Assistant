<#
.SYNOPSIS
  Starts the Discord Bridge and OpenCode headless server persistently.

.DESCRIPTION
  Launches two background processes:
  1. OpenCode headless server (opencode serve on port 4099)
  2. Discord bridge bot (main.py)

  Designed to run via Windows Task Scheduler at user logon.
  Logs are written to <ScriptRoot>\logs\ directory with timestamps.

.NOTES
  All secrets are read from .env file in the same directory —
  no hardcoded credentials.
#>

$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$DateTag    = Get-Date -Format "yyyy-MM-dd_HH-mm-ss"
$LogDir     = Join-Path $ScriptRoot "logs"

# Ensure log directory exists
if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }

$ServerOutLog = Join-Path $LogDir "opencode-server-out_$DateTag.log"
$ServerErrLog = Join-Path $LogDir "opencode-server-err_$DateTag.log"
$BridgeOutLog = Join-Path $LogDir "bridge-out_$DateTag.log"
$BridgeErrLog = Join-Path $LogDir "bridge-err_$DateTag.log"
$ServerPidFile = Join-Path $LogDir "opencode-server.pid"
$BridgePidFile = Join-Path $LogDir "bridge.pid"

# ---------- Paths ----------
$NativeExe = "C:\Users\admin\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe"
$BridgePython = Join-Path $ScriptRoot ".venv\Scripts\python.exe"
$BridgeMain   = Join-Path $ScriptRoot "main.py"
$EnvFile      = Join-Path $ScriptRoot ".env"

# ---------- Load .env into process environment ----------
if (Test-Path $EnvFile) {
    Get-Content $EnvFile | ForEach-Object {
        if ($_ -match "^\s*([^#=]+)=(.*)$") {
            $key = $matches[1].Trim()
            $val = $matches[2].Trim()
            # Strip surrounding quotes if present
            if ($val -match '^"(.*)"$' -or $val -match "^'(.*)'$") {
                $val = $matches[1]
            }
            # Only set if not already set (don't override system env)
            if (-not (Test-Path "env:$key")) {
                Set-Item -Path "env:$key" -Value $val
            }
        }
    }
}

$ServerPass = $env:OPENCODE_SERVER_PASSWORD
$Model      = $env:OPENCODE_MODEL

Write-Output "=== Starting Discord Bridge Stack ==="
Write-Output "Timestamp: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
Write-Output "Log directory: $LogDir"

# ----- 1. Kill any existing opencode server on port 4099 -----
Write-Output "`n[1/3] Cleaning up any previous server instance..."
$existing = Get-NetTCPConnection -LocalPort 4099 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess
if ($existing) {
    Stop-Process -Id $existing -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    Write-Output "  -> Killed old PID $existing"
} else {
    Write-Output "  -> Port 4099 is free"
}

# ----- 2. OpenCode headless server -----
Write-Output "`n[2/3] Starting OpenCode server on port 4099..."
$serverProcess = Start-Process -FilePath $NativeExe `
    -ArgumentList "serve", "--port", "4099" `
    -WindowStyle Hidden `
    -PassThru `
    -RedirectStandardOutput $ServerOutLog `
    -RedirectStandardError $ServerErrLog

$serverProcess.Id | Out-File -FilePath $ServerPidFile -Force
Write-Output "  -> PID: $($serverProcess.Id)  (log: $ServerOutLog)"

# Wait for server to be ready (poll up to 30s)
Write-Output "  -> Waiting for server to accept connections..."
$serverReady = $false
$sessionUrl = "http://127.0.0.1:4099/session"
$authHeader = "Basic $([Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("opencode:$ServerPass")))"
$headers = @{ "Authorization" = $authHeader; "Content-Type" = "application/json" }
$body    = "{`"model`":`"$Model`"}"

for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 1
    try {
        $resp = Invoke-WebRequest -Uri $sessionUrl -Method POST `
            -Headers $headers -Body $body -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
        $serverReady = $true
        Write-Output "  -> Server READY (session created: $($resp.Content | ConvertFrom-Json | Select -Expand id))"
        break
    } catch {
        # still starting — keep waiting
    }
}

if (-not $serverReady) {
    Write-Error "ERROR: OpenCode server failed to start within 30s. Check $ServerErrLog"
    exit 1
}

# ----- 3. Discord bridge -----
Write-Output "`n[3/3] Starting Discord bridge..."
$bridgeProcess = Start-Process -FilePath $BridgePython `
    -ArgumentList "-u", "`"$BridgeMain`"" `
    -WorkingDirectory $ScriptRoot `
    -WindowStyle Hidden `
    -PassThru `
    -RedirectStandardOutput $BridgeOutLog `
    -RedirectStandardError $BridgeErrLog

$bridgeProcess.Id | Out-File -FilePath $BridgePidFile -Force
Write-Output "  -> PID: $($bridgeProcess.Id)  (log: $BridgeOutLog)"

Write-Output "`n=== Stack started successfully ==="
Write-Output "Server PID: $($serverProcess.Id) | Bridge PID: $($bridgeProcess.Id)"
Write-Output "Server log: $ServerOutLog / $ServerErrLog"
Write-Output "Bridge log: $BridgeOutLog / $BridgeErrLog"
Write-Output "To stop manually: .\stop-bridge.ps1"
