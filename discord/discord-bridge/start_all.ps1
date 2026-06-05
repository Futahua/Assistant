param(
    [switch]$Stop,
    [switch]$Monitor,   # Stay running and auto-restart crashed bots
    [ValidateSet('All', 'Gateway', 'Bridge', 'OpenClaw')]
    [string]$Bot = 'All'
)

$BRIDGE_DIR = $PSScriptRoot
$PARENT_DIR = Split-Path $BRIDGE_DIR -Parent
$GRANDPARENT_DIR = Split-Path $PARENT_DIR -Parent

# Detect discord-openclaw path
if (Test-Path "$PARENT_DIR\discord-openclaw") {
    $CLAW_DIR = "$PARENT_DIR\discord-openclaw"
} else {
    $CLAW_DIR = 'D:\LapSlop brotherhood\Local\discord-openclaw'
}

# Detect hermes-agent path
if (Test-Path "$PARENT_DIR\hermes-agent") {
    $HERMES_AGENT = "$PARENT_DIR\hermes-agent"
} elseif (Test-Path "$GRANDPARENT_DIR\hermes-agent") {
    $HERMES_AGENT = "$GRANDPARENT_DIR\hermes-agent"
} else {
    $HERMES_AGENT = 'D:\LapSlop brotherhood\Programs\hermes-agent'
}

# Detect Hermes configuration home path
if (Test-Path "$PARENT_DIR\HermesAI\.hermes") {
    $HERMES_HOME = "$PARENT_DIR\HermesAI\.hermes"
} elseif (Test-Path "$GRANDPARENT_DIR\HermesAI\.hermes") {
    $HERMES_HOME = "$GRANDPARENT_DIR\HermesAI\.hermes"
} else {
    $HERMES_HOME = 'D:\LapSlop brotherhood\Programs\HermesAI\.hermes'
}

$VENV = "$BRIDGE_DIR\.venv\Scripts\python.exe"
$CLAW_VENV = "$CLAW_DIR\.venv\Scripts\python.exe"
$GATEWAY_VENV = "$HERMES_AGENT\venv\Scripts\python.exe"

# ---------------------------------------------------------------------------
# Config definitions for each bot
# ---------------------------------------------------------------------------
$BotsConfig = @{
    'Gateway'  = @{
        Name    = 'Im Minkook (Gateway)'
        Pattern = 'gateway run'
        CmdLine = "`"$GATEWAY_VENV`" -m hermes_cli.main gateway run"
        WorkDir = $HERMES_AGENT
    }
    'Bridge'   = @{
        Name    = 'RoketPunchaBluu (Bridge)'
        Pattern = 'discord-bridge\\main\.py'
        CmdLine = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$BRIDGE_DIR\start-bridge.ps1`""
        WorkDir = $BRIDGE_DIR
    }
    'OpenClaw' = @{
        Name    = 'OpenClaw'
        Pattern = 'discord-openclaw\\main\.py'
        CmdLine = "`"$CLAW_VENV`" -u `"$CLAW_DIR\main.py`""
        WorkDir = $CLAW_DIR
    }
}

# ---------------------------------------------------------------------------
# Helper: check if a bot is running by matching its CommandLine pattern
# ---------------------------------------------------------------------------
function Test-BotRunning {
    param([string]$Pattern)
    $procs = Get-CimInstance -ClassName Win32_Process -Filter "Name='python.exe'" | Where-Object {
        $_.CommandLine -match $Pattern
    }
    return ($null -ne $procs)
}

# ---------------------------------------------------------------------------
# Helper: start a single bot via WMI (fully detached)
# ---------------------------------------------------------------------------
function Start-Bot {
    param([string]$Name, [string]$CmdLine, [string]$WorkDir)
    Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
        CommandLine = $CmdLine
        CurrentDirectory = $WorkDir
    } | Out-Null
    Write-Output "  -> $Name started"
}

# ---------------------------------------------------------------------------
# Helper: stop a single bot process
# ---------------------------------------------------------------------------
function Stop-Bot {
    param([string]$Name, [string]$Pattern)
    $procs = Get-CimInstance -ClassName Win32_Process -Filter "Name='python.exe'" | Where-Object {
        $_.CommandLine -match $Pattern
    }
    if ($procs) {
        $procs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Write-Output "Stopped $Name"
    } else {
        Write-Output "$Name is not running"
    }
}

# ---------------------------------------------------------------------------
# Stop mode
# ---------------------------------------------------------------------------
if ($Stop) {
    if ($Bot -eq 'All') {
        Write-Output '=== Stopping all bots ==='
        # Stop Bridge and OpenCode server
        powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$BRIDGE_DIR\stop-bridge.ps1" | Out-Null
        # Stop other bots
        foreach ($key in 'Gateway', 'OpenClaw') {
            $b = $BotsConfig[$key]
            Stop-Bot $b.Name $b.Pattern
        }
    } else {
        if ($Bot -eq 'Bridge') {
            powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$BRIDGE_DIR\stop-bridge.ps1" | Out-Null
        } else {
            $b = $BotsConfig[$Bot]
            Stop-Bot $b.Name $b.Pattern
        }
    }
    Write-Output 'Done.'
    return
}

# ---------------------------------------------------------------------------
# Start/Restart mode
# ---------------------------------------------------------------------------
if ($Bot -eq 'All') {
    Write-Output '=== Stopping all bots ==='
    # Stop Bridge and OpenCode server
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$BRIDGE_DIR\stop-bridge.ps1" | Out-Null
    # Stop other bots
    foreach ($key in 'Gateway', 'OpenClaw') {
        $b = $BotsConfig[$key]
        Stop-Bot $b.Name $b.Pattern
    }
    Start-Sleep -Seconds 1

    Write-Output '=== Starting all bots ==='
    # Start Gateway
    $g = $BotsConfig['Gateway']
    Start-Bot $g.Name $g.CmdLine $g.WorkDir
    Start-Sleep -Seconds 2

    # Start Bridge (spawns both OpenCode server and Bridge bot)
    $r = $BotsConfig['Bridge']
    Start-Bot $r.Name $r.CmdLine $r.WorkDir
    Start-Sleep -Seconds 1

    # Start OpenClaw
    $o = $BotsConfig['OpenClaw']
    Start-Bot $o.Name $o.CmdLine $o.WorkDir
    Start-Sleep -Seconds 2
} else {
    $b = $BotsConfig[$Bot]
    Write-Output "=== Restarting $($b.Name) ==="
    if ($Bot -eq 'Bridge') {
        powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$BRIDGE_DIR\stop-bridge.ps1" | Out-Null
    } else {
        Stop-Bot $b.Name $b.Pattern
    }
    Start-Sleep -Seconds 1
    Start-Bot $b.Name $b.CmdLine $b.WorkDir
    Start-Sleep -Seconds 2
}

# ---------------------------------------------------------------------------
# Show status
# ---------------------------------------------------------------------------
function Show-Status {
    Write-Output ''
    Write-Output '=== Running ==='
    Get-CimInstance -ClassName Win32_Process -Filter "Name='python.exe'" | Where-Object {
        $_.CommandLine -match 'main\.py|gateway run'
    } | Select-Object ProcessId, @{N='Bot';E={
        if ($_.CommandLine -match 'gateway') { 'Im Minkook (Gateway)' }
        elseif ($_.CommandLine -match 'openclaw') { 'OpenClaw' }
        elseif ($_.CommandLine -match 'main.py') { 'RoketPunchaBluu (Bridge)' }
        else { $_.CommandLine }
    }} | Sort-Object Bot | Format-Table -AutoSize
}
Show-Status

# ---------------------------------------------------------------------------
# Monitor mode
# ---------------------------------------------------------------------------
if ($Monitor) {
    Write-Output "=== Monitor mode ($Bot): checking every 60s, Ctrl+C to stop ==="
    while ($true) {
        Start-Sleep -Seconds 60

        if ($Bot -eq 'All') {
            foreach ($key in 'Gateway', 'Bridge', 'OpenClaw') {
                $b = $BotsConfig[$key]
                if (-not (Test-BotRunning $b.Pattern)) {
                    $ts = Get-Date -Format 'HH:mm:ss'
                    Write-Output "[$ts] $($b.Name) crashed - restarting..."
                    Start-Bot $b.Name $b.CmdLine $b.WorkDir
                }
            }
        } else {
            $b = $BotsConfig[$Bot]
            if (-not (Test-BotRunning $b.Pattern)) {
                $ts = Get-Date -Format 'HH:mm:ss'
                Write-Output "[$ts] $($b.Name) crashed - restarting..."
                Start-Bot $b.Name $b.CmdLine $b.WorkDir
            }
        }
    }
}
