param([switch]$NoBrowser)

$RepoRoot = Split-Path -Parent $PSCommandPath
$AgentRoot = "D:\LapSlop brotherhood\Programs\hermes-agent"
$LogDir = Join-Path $RepoRoot "logs"
$null = New-Item -ItemType Directory -Force -Path $LogDir

function Start-WebUI {
    Write-Host "[$(Get-Date -Format HH:mm:ss)] Starting WebUI..."
    $scriptPath = Join-Path $RepoRoot 'start.ps1'
    Start-Process -FilePath "powershell" -ArgumentList "-NoExit -ExecutionPolicy Bypass -File `"$scriptPath`"" -PassThru -WindowStyle Normal
}

function Start-Gateway {
    Write-Host "[$(Get-Date -Format HH:mm:ss)] Starting Hermes Gateway (Discord)..."
    $env:HERMES_HOME = "$env:LOCALAPPDATA\hermes"
    $hermesExe = "$AgentRoot\venv\Scripts\hermes.exe"
    Start-Process -FilePath $hermesExe -ArgumentList "gateway run" -PassThru -WindowStyle Normal `
        -RedirectStandardOutput (Join-Path $LogDir "gateway_out.log") `
        -RedirectStandardError (Join-Path $LogDir "gateway_err.log")
}

function Get-GatewayPid {
    $procs = Get-CimInstance Win32_Process -Filter "Name='hermes.exe'" | Where-Object { $_.CommandLine -match "gateway run" }
    if ($procs) { return $procs[0].ProcessId }
    return $null
}

function Get-WebuiPid {
    $procs = Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object { $_.CommandLine -match "start.ps1" }
    if ($procs) { return $procs[0].ProcessId }
    return $null
}

# Kill leftover processes
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match "server.py" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 2

$w = Start-WebUI
$g = Start-Gateway
Start-Sleep -Seconds 1
$wpid = $w.Id
# Gateway might be a child of hermes.exe -> python.exe, so use CIM
$gpid = Get-GatewayPid
if (-not $gpid) { $gpid = $g.Id }

if (-not $NoBrowser) {
    Start-Sleep -Seconds 8
    Start-Process "http://127.0.0.1:8787"
}

Write-Host "[$(Get-Date -Format HH:mm:ss)] Both services started."
Write-Host "  WebUI PID: $wpid"
Write-Host "  Gateway PID: $gpid"
Write-Host "  Logs: $LogDir"
Write-Host "  Monitoring every 30s for crashes..."

# Monitor loop
while ($true) {
    Start-Sleep -Seconds 30
    $restarted = $false

    $alive = Get-WebuiPid
    if (-not $alive) {
        Write-Host "[$(Get-Date -Format HH:mm:ss)] WebUI crashed! Restarting..."
        $w = Start-WebUI
        $wpid = $w.Id
        $restarted = $true
    } else {
        $wpid = $alive
    }

    $alive = Get-GatewayPid
    if (-not $alive) {
        Write-Host "[$(Get-Date -Format HH:mm:ss)] Gateway crashed! Restarting..."
        $g = Start-Gateway
        Start-Sleep -Seconds 3
        $gpid = Get-GatewayPid
        if (-not $gpid) { $gpid = $g.Id }
        $restarted = $true
    } else {
        $gpid = $alive
    }

    if ($restarted) {
        Write-Host "[$(Get-Date -Format HH:mm:ss)] Restarted."
        if (-not $NoBrowser) {
            Start-Sleep -Seconds 10
            Start-Process "http://127.0.0.1:8787"
        }
    }
}
