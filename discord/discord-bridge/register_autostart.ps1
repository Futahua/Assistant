<#
.SYNOPSIS
  Register the two-layer auto-recovery as Windows Scheduled Tasks so the bot
  stack revives itself — and stays revivable from your phone — across crashes,
  logoff, and reboots. Run ONCE (as your normal user; elevation auto-requested).

.DESCRIPTION
  Creates two independent tasks (independent on purpose, so one failing doesn't
  take out the other):

    1. "OpenClawStack-Watchdog"  — runs start_all.ps1 -Monitor at logon.
       The Monitor loop checks every 60s and restarts any dead bot. Port-based
       liveness for OCServer (:4099) and Bridge (:5000) so it never spawns
       duplicates. This recovers the stack with NO input from you.

    2. "OpenClawStack-ReviveWatcher" — runs revive_watcher.ps1 at logon.
       Polls Discord for "!revive" so you can force a rebuild from your phone
       even if the watchdog itself is wedged. Minimal process = rarely dies.

  Both: RestartOnFailure (every 1 min, up to 999x), run whether logged on or
  not, no time limit, hidden window. Re-running this script updates them.

.NOTES
  -Unregister removes both tasks.
#>
param([switch]$Unregister)

$BRIDGE_DIR = $PSScriptRoot
$START_ALL  = Join-Path $BRIDGE_DIR 'start_all.ps1'
$REVIVE     = Join-Path $BRIDGE_DIR 'revive_watcher.ps1'

$WatchdogName = 'OpenClawStack-Watchdog'
$ReviveName   = 'OpenClawStack-ReviveWatcher'

# --- Self-elevate (Task creation for "run whether logged on or not" needs it) ---
$isAdmin = ([Security.Principal.WindowsPrincipal] `
    [Security.Principal.WindowsIdentity]::GetCurrent()
    ).IsInRole([Security.Principal.WindowsBuiltinRole]::Administrator)
if (-not $isAdmin) {
    Write-Host "Requesting administrator rights to (un)register scheduled tasks..."
    $argList = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    if ($Unregister) { $argList += " -Unregister" }
    Start-Process powershell.exe -Verb RunAs -ArgumentList $argList
    return
}

if ($Unregister) {
    foreach ($n in @($WatchdogName, $ReviveName)) {
        try { Unregister-ScheduledTask -TaskName $n -Confirm:$false -ErrorAction Stop; Write-Host "Removed $n" }
        catch { Write-Host "Not present: $n" }
    }
    Write-Host "Done."
    return
}

$user = "$env:USERDOMAIN\$env:USERNAME"

function Register-StackTask {
    param([string]$Name, [string]$ScriptPath, [string]$Args)
    # Launch through wscript.exe + launch_hidden.vbs so PowerShell starts with a
    # truly hidden console (SW_HIDE at creation) -- this is the ONLY way to stop
    # the console-window flash; -WindowStyle Hidden and the task Hidden flag both
    # act too late. The .vbs takes the script LEAF name (it resolves the path
    # relative to itself) followed by passthrough args.
    $scriptLeaf = Split-Path $ScriptPath -Leaf
    $vbs = Join-Path $BRIDGE_DIR 'launch_hidden.vbs'
    $action = New-ScheduledTaskAction -Execute 'wscript.exe' `
        -Argument "`"$vbs`" $scriptLeaf $Args" `
        -WorkingDirectory $BRIDGE_DIR
    # Triggers: AtLogOn (normal case) + AtStartup (so it comes up after a reboot
    # before/without an interactive login, given the box auto-logs-in). NO
    # periodic repeat trigger -- that flashed a window every cycle. Revival is
    # handled by RestartOnFailure below: the watcher/monitor scripts are written
    # to NEVER exit 0 (terminal `exit 1`), so any death is a failure the task
    # restarts -- with no timer, hence no flashing.
    $trigger = @(
        (New-ScheduledTaskTrigger -AtLogOn -User $user),
        (New-ScheduledTaskTrigger -AtStartup)
    )
    $settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable `
        -MultipleInstances IgnoreNew -Hidden
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest

    if (Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $Name -Confirm:$false
    }
    Register-ScheduledTask -TaskName $Name -Action $action -Trigger $trigger `
        -Settings $settings -Principal $principal | Out-Null
    Write-Host "Registered: $Name"
}

Register-StackTask -Name $WatchdogName -ScriptPath $START_ALL -Args '-Monitor -Bot All'
Register-StackTask -Name $ReviveName   -ScriptPath $REVIVE    -Args ''

Write-Host ""
Write-Host "Starting both tasks now..."
Start-ScheduledTask -TaskName $WatchdogName
Start-ScheduledTask -TaskName $ReviveName

Write-Host ""
Write-Host "Done. Recovery is now two-layered:"
Write-Host "  * Watchdog auto-revives dead bots every 60s (no input needed)."
Write-Host "  * From your phone: post  !revive  in the bot channel to force a rebuild."
Write-Host ""
Write-Host "Remove with:  register_autostart.ps1 -Unregister"
