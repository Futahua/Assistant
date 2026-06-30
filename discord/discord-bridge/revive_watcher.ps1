<#
.SYNOPSIS
  Standalone "phone revive" watcher - brings the whole bot stack back from the
  dead in response to a Discord message, even when the Bridge / Web UI / OpenClaw
  are all down.

.DESCRIPTION
  This is deliberately the SIMPLEST possible always-on process: it does nothing
  but poll one Discord channel over the REST API (plain HTTPS GET - no gateway,
  no websocket, no Playwright, no heavy deps) for a trigger word, then runs
  start_all.ps1 -Bot All. Because it has almost no moving parts, it is far less
  likely to crash than the full stack it revives. Keep it alive with its OWN
  Task Scheduler entry (see register_autostart.ps1), separate from the stack, so
  the two layers fail independently.

  Trigger from your phone: post  !revive  (or  !boot  /  !revive all) in the
  channel. The watcher reaps any zombie holding :5000/:5001/:4099, relaunches
  everything, and replies with the result.

  Auth: by default any non-bot human in the configured channel may trigger it
  (the private channel IS the access boundary). Set $OWNER_USER_ID below to lock
  it to just you.

.NOTES
  Token + channel are read from discord-openclaw\.env (DISCORD_BOT_TOKEN /
  CHANNEL_ID). Override the env file with -EnvFile if needed.
#>
param(
    [string]$EnvFile = "",
    [int]$PollSeconds = 15,
    # Set to your Discord numeric user ID to restrict !revive to you only.
    # Leave 0 to allow any human in the channel (channel = access boundary).
    [string]$OwnerUserId = "0"
)

$ErrorActionPreference = 'Continue'
$BRIDGE_DIR = $PSScriptRoot
$PARENT_DIR = Split-Path $BRIDGE_DIR -Parent
$LOG = Join-Path $BRIDGE_DIR 'revive_watcher.log'
$START_ALL = Join-Path $BRIDGE_DIR 'start_all.ps1'

# Single-instance guard: if another watcher already holds the mutex, exit now so
# a duplicate (e.g. a manual launch alongside the scheduled task) can't double-
# fire a revive. Exit 0 here is intentional -- this instance was redundant, not
# failed, so the task's RestartOnFailure should not relaunch it.
$script:ReviveMutex = New-Object System.Threading.Mutex($false, 'Global\OpenClawReviveWatcher')
if (-not $script:ReviveMutex.WaitOne(0)) {
    "[{0}] another revive_watcher already running -- exiting (single-instance)" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') |
        Out-File -FilePath (Join-Path $BRIDGE_DIR 'revive_watcher.log') -Append -Encoding utf8
    exit 0
}

# Trigger words (case-insensitive, must be the message content, optionally
# followed by a single bot name to revive just one).
$TRIGGERS = @('!revive', '!boot', '!resurrect')

function Log {
    param([string]$Msg)
    $line = "[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Msg
    Write-Output $line
    try { Add-Content -Path $LOG -Value $line -Encoding utf8 } catch {}
}

# --- Load token + channel from the openclaw .env ---------------------------
if (-not $EnvFile) {
    $candidate = Join-Path $PARENT_DIR 'discord-openclaw\.env'
    if (Test-Path $candidate) { $EnvFile = $candidate }
}
if (-not (Test-Path $EnvFile)) {
    Log "FATAL: env file not found ($EnvFile). Pass -EnvFile <path>."
    exit 1
}

$envMap = @{}
foreach ($l in Get-Content $EnvFile) {
    $t = $l.Trim()
    if (-not $t -or $t.StartsWith('#') -or ($t -notmatch '=')) { continue }
    $k, $v = $t.Split('=', 2)
    $envMap[$k.Trim()] = $v.Trim()
}
$TOKEN = $envMap['DISCORD_BOT_TOKEN']
if (-not $TOKEN) { $TOKEN = $envMap['BOT_TOKEN'] }
$CHANNEL = $envMap['CHANNEL_ID']

if (-not $TOKEN -or -not $CHANNEL) {
    Log "FATAL: DISCORD_BOT_TOKEN / CHANNEL_ID missing in $EnvFile."
    exit 1
}

$Headers = @{
    'Authorization' = "Bot $TOKEN"
    # Distinct UA so this watcher's calls are identifiable and not WAF-blocked.
    'User-Agent'    = 'OpenClawRevive/1.0 (+https://discord.com)'
}
$ApiBase = "https://discord.com/api/v10"

function Send-Reply {
    param([string]$Content)
    try {
        $body = @{ content = $Content } | ConvertTo-Json -Compress
        Invoke-RestMethod -Method Post -Uri "$ApiBase/channels/$CHANNEL/messages" `
            -Headers $Headers -ContentType 'application/json' -Body $body -TimeoutSec 15 | Out-Null
    } catch {
        Log "reply failed: $($_.Exception.Message)"
    }
}

function Invoke-Revive {
    param([string]$BotArg = 'All')
    if ($BotArg -notmatch '^(All|Gateway|Bridge|OCServer|OpenClaw|ActionLayer|OCActionLayer)$') {
        $BotArg = 'All'
    }
    Log "REVIVE requested (Bot=$BotArg) - running start_all.ps1..."
    Send-Reply ":satellite: Reviving **$BotArg**... (this takes ~20s)"
    try {
        $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $START_ALL -Bot $BotArg 2>&1 | Out-String
        Log "start_all output:`n$out"
    } catch {
        Log "start_all threw: $($_.Exception.Message)"
        Send-Reply ":x: Revive errored: $($_.Exception.Message)"
        return
    }
    # Confirm the Web UI actually came back.
    Start-Sleep -Seconds 6
    $up = $false
    for ($i = 0; $i -lt 8; $i++) {
        try {
            $tcp = New-Object System.Net.Sockets.TcpClient
            $ar = $tcp.BeginConnect('127.0.0.1', 5000, $null, $null)
            if ($ar.AsyncWaitHandle.WaitOne(1500) -and $tcp.Connected) { $up = $true; $tcp.Close(); break }
            $tcp.Close()
        } catch {}
        Start-Sleep -Seconds 2
    }
    if ($up) {
        Send-Reply ":white_check_mark: Stack revived - Web UI is up on :5000."
        Log "REVIVE success - :5000 listening."
    } else {
        Send-Reply ":warning: Ran revive, but :5000 isn't listening yet. Check revive_watcher.log."
        Log "REVIVE ran but :5000 not listening."
    }
}

# --- Prime: start from the latest message so we don't replay history --------
$lastSeenId = $null
try {
    $msgs = Invoke-RestMethod -Method Get -Uri "$ApiBase/channels/$CHANNEL/messages?limit=1" `
        -Headers $Headers -TimeoutSec 15
    if ($msgs -and $msgs.Count -ge 1) { $lastSeenId = $msgs[0].id }
} catch {
    Log "prime fetch failed (will retry in loop): $($_.Exception.Message)"
}

Log "revive_watcher online. channel=$CHANNEL poll=${PollSeconds}s owner=$OwnerUserId triggers=$($TRIGGERS -join ',')"

# --- Poll loop --------------------------------------------------------------
while ($true) {
    Start-Sleep -Seconds $PollSeconds
    try {
        $uri = "$ApiBase/channels/$CHANNEL/messages?limit=10"
        if ($lastSeenId) { $uri += "&after=$lastSeenId" }
        $msgs = Invoke-RestMethod -Method Get -Uri $uri -Headers $Headers -TimeoutSec 15
        if (-not $msgs -or $msgs.Count -eq 0) { continue }

        # API returns newest-first; process oldest-first and advance the cursor.
        $ordered = @($msgs) | Sort-Object { [UInt64]$_.id }
        foreach ($m in $ordered) {
            $lastSeenId = $m.id
            if ($m.author.bot) { continue }                      # ignore bots
            if ($OwnerUserId -ne "0" -and $m.author.id -ne $OwnerUserId) { continue }
            $content = ($m.content).Trim()
            $low = $content.ToLower()
            $hit = $false
            $botArg = 'All'
            foreach ($trg in $TRIGGERS) {
                if ($low -eq $trg) { $hit = $true; break }
                if ($low.StartsWith("$trg ")) {
                    $hit = $true
                    $botArg = $content.Substring($trg.Length).Trim()
                    break
                }
            }
            if ($hit) {
                Log "trigger from user $($m.author.id): '$content'"
                Invoke-Revive -BotArg $botArg
            }
        }
    } catch {
        Log "poll error: $($_.Exception.Message)"
        Start-Sleep -Seconds 5
    }
}

# Unreachable while healthy: the poll loop above never ends on its own. If we
# ever fall through here, the watcher has died -- exit NON-ZERO so the task's
# RestartOnFailure relaunches us (a clean exit 0 would NOT trigger a restart and
# the watcher would silently stay dead).
Log "poll loop exited unexpectedly -- exiting non-zero for auto-restart"
exit 1
