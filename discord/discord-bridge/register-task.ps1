<#
.SYNOPSIS
  Registers or unregisters the auto-start scheduled task for the Discord Bridge.

.DESCRIPTION
  Creates a Windows Scheduled Task that runs start-bridge.ps1 at user logon.
  The bridge and opencode server will automatically start when you log into Windows.

.PARAMETER Unregister
  If specified, removes the scheduled task instead of creating it.

.PARAMETER Status
  If specified, checks the task status without modifying anything.

.EXAMPLE
  # Register the task (run as Administrator)
  .\register-task.ps1

  # Check status
  .\register-task.ps1 -Status

  # Remove the task
  .\register-task.ps1 -Unregister
#>

param(
    [switch]$Unregister,
    [switch]$Status
)

$TaskName = "HermesAgentNetwork"
$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$StartScript = Join-Path $ScriptRoot "start_all.ps1"
$TaskDescription = "Starts all 3 Hermes bots (Im Minkook Gateway, RoketPunchaBluu Bridge, OpenClaw) at login."

# ----- Status check -----
if ($Status) {
    try {
        $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction Stop
        Write-Output "Task '$TaskName': $($task.State)"
        Write-Output "Trigger: $($task.Triggers[0])"
        Write-Output "Action: $($task.Actions[0].Execute) $($task.Actions[0].Arguments)"
    } catch {
        Write-Output "Task '$TaskName' is NOT registered."
    }
    return
}

# ----- Unregister -----
if ($Unregister) {
    try {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop
        Write-Output "Task '$TaskName' unregistered."
    } catch {
        Write-Output "Task '$TaskName' not found or could not be removed."
    }
    return
}

# ----- Register (default) -----
# Check for admin rights
$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole] "Administrator")
if (-not $isAdmin) {
    Write-Warning "Need Administrator privileges to register a scheduled task."
    Write-Warning "Restarting as Administrator..."
    Start-Process powershell.exe -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    return
}

$action = New-ScheduledTaskAction -Execute "PowerShell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$StartScript`""
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable

Register-ScheduledTask -TaskName $TaskName `
    -Description $TaskDescription `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -RunLevel Limited `
    -Force

Write-Output "=== Task '$TaskName' registered ==="
Write-Output "Trigger: At user logon"
Write-Output "Script: $StartScript"
Write-Output ""
Write-Output "The bridge will start automatically the next time you log in."
Write-Output "To start it now (without logging out), run: .\start-bridge.ps1"
Write-Output "To check status: .\register-task.ps1 -Status"
Write-Output "To remove: .\register-task.ps1 -Unregister"
