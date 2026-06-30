<#
.SYNOPSIS
  Stops the Discord Bridge and OpenCode headless server.

.DESCRIPTION
  Reads PID files from logs\ directory and kills the processes.
  Also force-kills any process holding port 4099.
#>

$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$LogDir     = Join-Path $ScriptRoot "logs"
$ServerPidFile = Join-Path $LogDir "opencode-server.pid"
$BridgePidFile = Join-Path $LogDir "bridge.pid"

Write-Output "=== Stopping Discord Bridge Stack ==="

# Stop bridge
if (Test-Path $BridgePidFile) {
    $TargetPid = Get-Content $BridgePidFile
    try {
        Stop-Process -Id $TargetPid -Force -ErrorAction Stop
        Write-Output "Bridge (PID $TargetPid) stopped."
    } catch {
        Write-Output "Bridge (PID $TargetPid) not running."
    }
    Remove-Item $BridgePidFile -Force -ErrorAction SilentlyContinue
}

# Stop opencode server
if (Test-Path $ServerPidFile) {
    $TargetPid = Get-Content $ServerPidFile
    try {
        Stop-Process -Id $TargetPid -Force -ErrorAction Stop
        Write-Output "OpenCode server (PID $TargetPid) stopped."
    } catch {
        Write-Output "OpenCode server (PID $TargetPid) not running."
    }
    Remove-Item $ServerPidFile -Force -ErrorAction SilentlyContinue
}

# Also kill anything on port 4099 just in case
$portProc = Get-NetTCPConnection -LocalPort 4099 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess
if ($portProc) {
    Stop-Process -Id $portProc -Force -ErrorAction SilentlyContinue
    Write-Output "Cleaned up residual process on port 4099 (PID $portProc)."
}

Write-Output "=== Stack stopped ==="
