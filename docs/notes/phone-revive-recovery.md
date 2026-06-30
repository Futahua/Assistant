---
name: phone-revive-recovery
description: "Two-layer auto-recovery for the bot stack — Task Scheduler watchdog + Discord \"!revive\" watcher; how to revive everything from a phone when the stack is down"
metadata: 
  node_type: memory
  type: project
  originSessionId: a276fe74-4710-4763-afde-1c98ff581d9e
---

Set up 2026-06-13 so the owner can revive the whole bot stack from their phone even when everything is dead (the Web UI at tailnet 100.69.79.67:5000 had timed out because the Bridge/Web UI process was down — nothing on :5000/:5001 — while OpenCode :4099 survived; 8 orphaned python workers from a partial launch couldn't be seen by `-Stop` because Win32_Process.CommandLine reads BLANK for detached procs).

**Two independent recovery layers, both as Scheduled Tasks (registered by `discord/discord-bridge/register_autostart.ps1`, run `register_autostart.ps1 -Unregister` to remove):**
1. `OpenClawStack-Watchdog` — runs `start_all.ps1 -Monitor -Bot All`. Monitor loop checks every 60s, restarts dead bots. No input needed.
2. `OpenClawStack-ReviveWatcher` — runs `revive_watcher.ps1`. Polls the Discord channel (OpenClaw's token + CHANNEL_ID from discord-openclaw/.env) over plain REST every 15s for `!revive` / `!boot` / `!resurrect` (optionally `!revive Bridge` to target one), then runs `start_all.ps1` and replies with the result. Minimal process = rarely crashes. Auth: any non-bot human in the channel by default; set `$OwnerUserId` in the script to lock to one user. **To revive from phone: post `!revive` in the bot channel.**

**Launch design (revised after a flashing-window complaint):** Tasks run `wscript.exe launch_hidden.vbs <script> <args>` — the VBS does `WshShell.Run(cmd, 0, False)` (SW_HIDE at creation), the ONLY thing that truly prevents a console flash (`-WindowStyle Hidden` and the task Hidden flag act too late). Triggers = AtLogOn + AtStartup (NO periodic repeat — a 2-min repeat trigger flashed a console every cycle even via IgnoreNew). Revival is via RestartOnFailure (999x/1min): the scripts are written to NEVER exit 0 (terminal `exit 1` after their infinite loops; start_all monitor body wrapped in try/catch log-and-continue) so any death is a non-zero failure the task restarts — no timer, no flash. revive_watcher.ps1 has a `Global\OpenClawReviveWatcher` mutex single-instance guard (duplicate exits 0). Caveat: AtStartup-based boot recovery requires the box to auto-login (interactive-desktop bots can't run on a locked desktop anyway; principal stays Interactive/Highest, NOT SYSTEM/service — Session-0 would break the desktop bots). Proven VBS precedent in repo: scrcpy-noconsole.vbs.

**Hardening done in `start_all.ps1`:** Bridge liveness is now PORT-based (`Test-BridgeHealthy` on :5000) in Monitor mode instead of CommandLine matching — CommandLine-matching falsely reported "crashed" and spawned the duplicate workers. Monitor now also Kill-PortProcess on :5000/:5001 before relaunching the Bridge so it can't stack duplicates. (OCServer :4099 was already port-based from Task 1.)

**Two Windows gotchas hit (avoid re-encountering):**
- PowerShell scripts launched via `powershell -File` under Task Scheduler can be read in a non-UTF8 code page; a non-ASCII char (em-dash, emoji) INSIDE a double-quoted string corrupts the parser ("Missing closing }"). Keep .ps1 strings ASCII-only (comments are fine). `[Parser]::ParseFile` won't catch it because it reads UTF-8.
- `New-ScheduledTaskTrigger -RepetitionDuration ([TimeSpan]::MaxValue)` serializes to `P99999999DT23H59M59S` → "value out of range" (HRESULT 0x80041318). For indefinite repetition, OMIT RepetitionDuration and set `$trigger.Repetition.StopAtDurationEnd = $false` (Duration stays empty = indefinite).

Web UI binds 0.0.0.0 on :5000 (HTTP) + :5001 (WS) so it's reachable over Tailscale. Relates to [[zero-friction-security]] (recovery must never lock out owner) and [[hermes-home-path-bug]].
