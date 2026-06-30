param(
    [switch]$Stop,
    [switch]$Monitor,   # Stay running and auto-restart crashed bots
    [ValidateSet('All', 'Gateway', 'Bridge', 'OCServer', 'OpenClaw', 'ActionLayer', 'OCActionLayer')]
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
        Pattern = 'discord-bridge\\main\.py|(?<!openclaw.*)main\.py'
        CmdLine = "`"$VENV`" -u `"$BRIDGE_DIR\main.py`""
        WorkDir = $BRIDGE_DIR
    }
    'OCServer' = @{
        Name    = 'OpenCode Server'
        Pattern = 'opencode.*serve.*4099'
        CmdLine = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$BRIDGE_DIR\start-server.ps1`""
        WorkDir = $BRIDGE_DIR
    }
    'OpenClaw' = @{
        Name    = 'OpenClaw'
        Pattern = 'discord-openclaw\\main\.py'
        CmdLine = "`"$CLAW_VENV`" -u `"$CLAW_DIR\main.py`""
        WorkDir = $CLAW_DIR
    }
    'ActionLayer' = @{
        Name    = 'Desktop Action Layer'
        Pattern = 'desktop_action_layer\.py'
        CmdLine = "`"$VENV`" -u `"$PARENT_DIR\desktop_action_layer.py`""
        WorkDir = $PARENT_DIR
    }
    'OCActionLayer' = @{
        Name    = 'OpenCode Desktop Action Layer'
        Pattern = 'opencode_action_layer\.py'
        CmdLine = "`"$VENV`" -u `"$PARENT_DIR\opencode_action_layer.py`""
        WorkDir = $PARENT_DIR
    }
}

# ---------------------------------------------------------------------------
# Helper: check if a bot is running by matching its CommandLine pattern
# ---------------------------------------------------------------------------
function Test-BotRunning {
    param([string]$Pattern)
    $allProcs = Get-CimInstance -ClassName Win32_Process | Where-Object {
        $_.Name -match 'python\.exe|opencode\.exe' -or $_.CommandLine -match 'opencode.*serve'
    }
    $matched = $allProcs | Where-Object { $_.CommandLine -match $Pattern }
    return ($null -ne $matched)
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
    $procs = Get-CimInstance -ClassName Win32_Process | Where-Object {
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
# OCServer port-level health check helpers
# ---------------------------------------------------------------------------
function Test-PortListening {
    param([int]$Port, [int]$TimeoutMs = 2000)
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $ar = $tcp.BeginConnect('127.0.0.1', $Port, $null, $null)
        $waited = $ar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)
        if ($waited -and $tcp.Connected) {
            $tcp.Close()
            return $true
        }
        $tcp.Close()
        return $false
    } catch {
        return $false
    }
}

function Test-ServerHealthy {
    param([int]$Port, [int]$TimeoutSec = 3)
    if (-not (Test-PortListening -Port $Port)) {
        return 'offline'
    }
    # Port is open — try HTTP to distinguish healthy server from zombie
    try {
        $req = [System.Net.HttpWebRequest]::Create("http://127.0.0.1:$Port/session")
        $req.Timeout = $TimeoutSec * 1000
        $req.Method = 'GET'
        try {
            $resp = $req.GetResponse()
            $resp.Close()
            return 'healthy'
        } catch [System.Net.WebException] {
            $we = $_.Exception
            if ($we.Response) {
                # Any HTTP response (401, 403, 500…) means the server is alive
                $we.Response.Close()
                return 'healthy'
            }
            # No response at all — zombie holding the port
            return 'zombie'
        }
    } catch {
        return 'zombie'
    }
}

function Test-BridgeHealthy {
    # The Bridge owns the Web UI on :5000. A LISTENING socket there is a
    # definitive liveness signal that does NOT depend on Win32_Process
    # CommandLine (which can read blank for detached processes, causing
    # Test-BotRunning to falsely report 'crashed' and spawn duplicate bots —
    # the exact failure that orphaned 8 workers). Returns $true if up.
    param([int]$Port = 5000)
    return (Test-PortListening -Port $Port -TimeoutMs 1500)
}

function Kill-PortProcess {
    param([int]$Port)
    $lines = netstat -ano | findstr ":$Port"
    foreach ($line in $lines) {
        if ($line -match 'LISTENING') {
            $parts = $line.Trim() -split '\s+'
            $procId = $parts[-1]
            if ($procId -and $procId -ne '0') {
                Write-Output "  -> Killing zombie PID $procId on port $Port"
                $result = & taskkill /F /PID $procId 2>&1
                if ($LASTEXITCODE -ne 0) {
                    Write-Output "  !! taskkill failed: $result"
                    Write-Output "  !! Try running this script as Administrator."
                    return $false
                }
                Start-Sleep -Seconds 1
                return $true
            }
        }
    }
    Write-Output "  -> No LISTENING process found on port $Port"
    return $false
}

function Wait-PortReady {
    param([int]$Port, [int]$MaxWaitSec = 15)
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    for ($i = 0; $i -lt $MaxWaitSec; $i++) {
        if (Test-PortListening -Port $Port -TimeoutMs 1000) {
            $elapsed = [math]::Round($sw.Elapsed.TotalSeconds, 1)
            Write-Output "  -> OCServer ready on :$Port after ${elapsed}s"
            return $true
        }
        Start-Sleep -Seconds 1
    }
    Write-Output "  !! OCServer not ready on :$Port after ${MaxWaitSec}s -- continuing anyway"
    return $false
}

# ---------------------------------------------------------------------------
# Stop mode
# ---------------------------------------------------------------------------
if ($Stop) {
    if ($Bot -eq 'All') {
        Write-Output '=== Stopping all bots ==='
        foreach ($key in 'Gateway', 'Bridge', 'OCServer', 'OpenClaw', 'ActionLayer', 'OCActionLayer') {
            $b = $BotsConfig[$key]
            Stop-Bot $b.Name $b.Pattern
        }
    } else {
        $b = $BotsConfig[$Bot]
        if ($b) { Stop-Bot $b.Name $b.Pattern }
    }
    Write-Output 'Done.'
    return
}

# ---------------------------------------------------------------------------
# Single-instance guard for -Monitor — MUST be before the Start/Restart block.
# The watchdog's repeat trigger fires this script every few minutes. Without
# this early gate, each firing would run the destructive Stop+Start sequence
# below (taking the WHOLE stack down ~30s) BEFORE reaching the monitor loop's
# guard. Acquiring the mutex here means a second monitor exits IMMEDIATELY, with
# no stop+start, so the already-running monitor + stack are never disturbed.
# ---------------------------------------------------------------------------
if ($Monitor) {
    $script:MonitorMutex = New-Object System.Threading.Mutex($false, 'Global\OpenClawStackMonitor')
    if (-not $script:MonitorMutex.WaitOne(0)) {
        Write-Output '=== Monitor already running (single-instance) -- exiting without touching the stack. ==='
        return
    }
    # We hold the mutex now; the Monitor block below will NOT re-acquire it.
}

# ---------------------------------------------------------------------------
# Start/Restart mode
# ---------------------------------------------------------------------------
if ($Bot -eq 'All') {
    Write-Output '=== Stopping all bots ==='
    foreach ($key in 'Gateway', 'Bridge', 'OCServer', 'OpenClaw', 'ActionLayer', 'OCActionLayer') {
        $b = $BotsConfig[$key]
        Stop-Bot $b.Name $b.Pattern
    }
    Start-Sleep -Seconds 2

    Write-Output '=== Starting all bots ==='

    # 1. OpenCode server first (with health probing)
    $s = $BotsConfig['OCServer']
    $health = Test-ServerHealthy -Port 4099
    if ($health -eq 'healthy') {
        Write-Output "  -> OCServer already healthy on :4099 -- skipping launch"
    } else {
        if ($health -eq 'zombie') {
            Write-Output "  -> Zombie process on :4099 -- killing..."
            Kill-PortProcess -Port 4099
        }
        Start-Bot $s.Name $s.CmdLine $s.WorkDir
        Wait-PortReady -Port 4099 -MaxWaitSec 15
    }

    # 2. Gateway
    $g = $BotsConfig['Gateway']
    Start-Bot $g.Name $g.CmdLine $g.WorkDir
    Start-Sleep -Seconds 2

    # 3. Bridge (main.py directly)
    $r = $BotsConfig['Bridge']
    Start-Bot $r.Name $r.CmdLine $r.WorkDir
    Start-Sleep -Seconds 2

    # 4. OpenClaw
    $o = $BotsConfig['OpenClaw']
    Start-Bot $o.Name $o.CmdLine $o.WorkDir
    Start-Sleep -Seconds 2

    # 5. ActionLayer
    $a = $BotsConfig['ActionLayer']
    Start-Bot $a.Name $a.CmdLine $a.WorkDir
    Start-Sleep -Seconds 1

    # 6. OpenCode ActionLayer
    $oc = $BotsConfig['OCActionLayer']
    Start-Bot $oc.Name $oc.CmdLine $oc.WorkDir
    Start-Sleep -Seconds 1
} else {
    $b = $BotsConfig[$Bot]
    Write-Output "=== Restarting $($b.Name) ==="
    if ($Bot -eq 'OCServer') {
        # Use port-level stop for OCServer
        $health = Test-ServerHealthy -Port 4099
        if ($health -ne 'offline') {
            Kill-PortProcess -Port 4099
        }
        Stop-Bot $b.Name $b.Pattern  # also try WMI cleanup
        Start-Sleep -Seconds 1
        Start-Bot $b.Name $b.CmdLine $b.WorkDir
        Wait-PortReady -Port 4099 -MaxWaitSec 15
    } else {
        Stop-Bot $b.Name $b.Pattern
        Start-Sleep -Seconds 1
        Start-Bot $b.Name $b.CmdLine $b.WorkDir
        Start-Sleep -Seconds 2
    }
}

# ---------------------------------------------------------------------------
# Show status
# ---------------------------------------------------------------------------
function Show-Status {
    Write-Output ''
    Write-Output '=== Running ==='
    Get-CimInstance -ClassName Win32_Process | Where-Object {
        $_.CommandLine -match 'main\.py|gateway run|desktop_action_layer|opencode_action_layer|opencode.*serve'
    } | Select-Object ProcessId, @{N='Bot';E={
        if ($_.CommandLine -match 'gateway') { 'Im Minkook (Gateway)' }
        elseif ($_.CommandLine -match 'openclaw') { 'OpenClaw' }
        elseif ($_.CommandLine -match 'desktop_action_layer') { 'Desktop Action Layer' }
        elseif ($_.CommandLine -match 'opencode_action_layer') { 'OpenCode Action Layer' }
        elseif ($_.CommandLine -match 'main\.py') { 'RoketPunchaBluu (Bridge)' }
        elseif ($_.CommandLine -match 'opencode.*serve') { 'OpenCode Server' }
        else { $_.CommandLine }
    }} | Sort-Object Bot | Format-Table -AutoSize
}
Show-Status

# ---------------------------------------------------------------------------
# Monitor mode
# ---------------------------------------------------------------------------
if ($Monitor) {
    # Single-instance already enforced at the top (we hold the mutex). A second
    # monitor exited before the stop+start, so reaching here means we are THE one.
    Write-Output "=== Monitor mode ($Bot): checking every 60s, Ctrl+C to stop ==="
    # Debounce: only restart the Bridge after it's been down TWO consecutive
    # checks. A single transient miss -- or the bridge still binding :5000 during
    # its own legitimate startup (Discord login + Playwright take time) -- must
    # NOT trigger a restart, or the monitor interrupts the very startup in
    # progress (the ~90s flicker). Two-strikes = real down, not mid-startup.
    $bridgeDownStrikes = 0
    # Heartbeat: the monitor touches this file every cycle so the Web UI can SHOW
    # the owner the guardian is alive (a fresh heartbeat = the keeper is watching).
    $heartbeatFile = Join-Path $BRIDGE_DIR 'guardian_heartbeat.txt'
    try { (Get-Date -Format o) | Set-Content -LiteralPath $heartbeatFile -Encoding ascii } catch {}
    while ($true) {
        try { (Get-Date -Format o) | Set-Content -LiteralPath $heartbeatFile -Encoding ascii } catch {}
        Start-Sleep -Seconds 60

        # Wrap each iteration so a transient CIM/WMI/port-probe error logs and
        # continues rather than terminating the loop (which would drop us out of
        # Monitor mode and leave the stack unwatched).
        try {
        if ($Bot -eq 'All') {
            foreach ($key in 'Gateway', 'Bridge', 'OCServer', 'OpenClaw', 'ActionLayer', 'OCActionLayer') {
                $b = $BotsConfig[$key]
                if ($key -eq 'OCServer') {
                    # Use port-level liveness for OCServer
                    $health = Test-ServerHealthy -Port 4099
                    if ($health -ne 'healthy') {
                        $ts = Get-Date -Format 'HH:mm:ss'
                        Write-Output "[$ts] $($b.Name) unhealthy ($health) - restarting..."
                        if ($health -eq 'zombie') { Kill-PortProcess -Port 4099 }
                        Start-Bot $b.Name $b.CmdLine $b.WorkDir
                        Wait-PortReady -Port 4099 -MaxWaitSec 15
                    }
                } elseif ($key -eq 'Bridge') {
                    # Port-based liveness (:5000) with a TWO-STRIKE debounce so a
                    # still-starting or briefly-blipping bridge isn't needlessly
                    # restarted (the ~90s flicker). Only restart after 2 in a row.
                    if (Test-BridgeHealthy -Port 5000) {
                        $bridgeDownStrikes = 0
                    } else {
                        $bridgeDownStrikes++
                        $ts = Get-Date -Format 'HH:mm:ss'
                        if ($bridgeDownStrikes -lt 2) {
                            Write-Output "[$ts] $($b.Name) :5000 not listening (strike $bridgeDownStrikes/2) - waiting one more check before restart..."
                        } else {
                            Write-Output "[$ts] $($b.Name) down 2 checks in a row - restarting..."
                            # Reap any half-dead worker holding :5000/:5001 so the
                            # fresh Bridge can bind cleanly (no duplicate stack).
                            if (Test-PortListening -Port 5000 -TimeoutMs 800) { Kill-PortProcess -Port 5000 }
                            if (Test-PortListening -Port 5001 -TimeoutMs 800) { Kill-PortProcess -Port 5001 }
                            Stop-Bot $b.Name $b.Pattern
                            Start-Bot $b.Name $b.CmdLine $b.WorkDir
                            $bridgeDownStrikes = 0
                        }
                    }
                } elseif (-not (Test-BotRunning $b.Pattern)) {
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
        } catch {
            $ts = Get-Date -Format 'HH:mm:ss'
            Write-Output "[$ts] monitor iteration error (continuing): $($_.Exception.Message)"
        }
    }
    # Unreachable while healthy. If the loop ever exits, fail NON-ZERO so the
    # task's RestartOnFailure relaunches us (a clean exit 0 would leave the
    # watchdog silently dead).
    Write-Output "Monitor loop exited unexpectedly - exiting non-zero for auto-restart"
    exit 1
}
