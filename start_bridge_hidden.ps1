# start_bridge_hidden.ps1
# Wrapper that launches the bridge bot hidden from the taskbar and system tray.
# Designed to be run at Windows startup via Task Scheduler.

Set-Location -Path $PSScriptRoot

$MaxRestarts = 10
$RestartCount = 0
$RestartDelaySeconds = 30

while ($RestartCount -lt $MaxRestarts) {
    $RestartCount++
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $logLine = "[$timestamp] Bridge start attempt $RestartCount of $MaxRestarts"

    Add-Content -Path "$PSScriptRoot\bridge_autostart.log" -Value $logLine -ErrorAction SilentlyContinue

    try {
        $proc = Start-Process pwsh `
            -ArgumentList "-NoProfile", "-NonInteractive", "-File", "`"$PSScriptRoot\start_bridge.ps1`"" `
            -WindowStyle Hidden `
            -Wait `
            -PassThru

        $exitCode = $proc.ExitCode
        $exitLine = "[$timestamp] Bridge exited with code $exitCode"
        Add-Content -Path "$PSScriptRoot\bridge_autostart.log" -Value $exitLine -ErrorAction SilentlyContinue

        if ($exitCode -eq 0) {
            Add-Content -Path "$PSScriptRoot\bridge_autostart.log" `
                -Value "[$timestamp] Clean exit -- not restarting." -ErrorAction SilentlyContinue
            break
        }
    }
    catch {
        $errLine = "[$timestamp] Exception launching bridge: $_"
        Add-Content -Path "$PSScriptRoot\bridge_autostart.log" -Value $errLine -ErrorAction SilentlyContinue
    }

    if ($RestartCount -lt $MaxRestarts) {
        $delayLine = "[$timestamp] Restarting in $RestartDelaySeconds seconds..."
        Add-Content -Path "$PSScriptRoot\bridge_autostart.log" -Value $delayLine -ErrorAction SilentlyContinue
        Start-Sleep -Seconds $RestartDelaySeconds
    }
}

$finalLine = "[$timestamp] Reached max restarts ($MaxRestarts). Bridge will not restart automatically."
Add-Content -Path "$PSScriptRoot\bridge_autostart.log" -Value $finalLine -ErrorAction SilentlyContinue
