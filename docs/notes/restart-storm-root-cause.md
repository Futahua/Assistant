---
name: restart-storm-root-cause
description: THE reason agents felt unreliable — multiple competing auto-restart systems + accumulating immortal start_all -Monitor instances colliding on the single Discord token. How to diagnose and fix.
metadata: 
  node_type: memory
  type: project
  originSessionId: a276fe74-4710-4763-afde-1c98ff581d9e
---

ROOT CAUSE of the bots feeling unreliable / dying (diagnosed 2026-06-14 after a long painful session). It was NEVER one bug — it was MULTIPLE competing auto-restart systems plus a process-accumulation bug, all fighting:

**The collision spiral:** The Discord bridge uses ONE bot token. Discord allows only one gateway connection per token. When multiple bridge instances start, each new login INVALIDATES the others' sessions ("Shard ID None session has been invalidated"), the disconnected ones churn, command-sync hits 429 rate-limits, and launchers relaunch — a death spiral. The bridge's web UI (:5000) NEVER binds because it only starts AFTER browser_mgr.start() succeeds (main.py ~2900), and the constant teardown kills Playwright mid-startup.

**The process-accumulation bug:** `start_all.ps1 -Monitor` runs an immortal `while($true)` loop. Every time it's launched (watchdog repeat-trigger every 3 min, OR any manual start during debugging) a NEW monitor spawns and NEVER exits. Found 16 accumulated powershell -Monitor instances, each doing stop+start of the whole stack on its cycle = 16 launchers fighting. Disabling the scheduled TASK does NOT kill already-running monitor instances.

**The competing keepers (all must be reconciled to ONE):**
- Windows Startup folder: StartHermes.bat (runs discord-bridge\start_all.ps1), "Hermes WebUI + Gateway.lnk" (runs hermes-webui\start_all.ps1 — a SECOND stack), Hermes_Gateway.cmd, OpenClaw Gateway.cmd. (SlopTop.lnk = AutoHotkey window manager, NOT a bot keeper — innocent. scrcpy Launch-Monitor.vbs = phone mirroring, innocent.)
- Scheduled tasks: OpenClawStack-Watchdog + OpenClawStack-ReviveWatcher (mine, the spine-recovery), HermesNousKeepalive (5-min nous token refresh).
- discord-bridge\start_all.ps1 has -Monitor mode; hermes-webui\start_all.ps1 does NOT.

**FIX THAT WORKED (state right now):** Disabled all 3 scheduled tasks (schtasks /Change /DISABLE, needs admin). Killed ALL powershell except the live session + all python/chrome/node/wscript except OpenCode (:4099 is opencode.exe, a separate process — preserve it). Then ONE clean `start_all.ps1 -Bot All` -> web UI bound on first try, HTTP 200, stayed up, 0 rogue monitors. The collision was the whole problem; remove it and the stack starts perfectly.

**RESOLVED (2026-06-14, same session).** Keeper chosen = `start_all.ps1 -Monitor` via OpenClawStack-Watchdog (it monitors all bots with port-based liveness; the better of the two). Fixes applied + verified over three 7-min stability watches:
1. Single-instance mutex `Global\OpenClawStackMonitor` acquired at the TOP of start_all.ps1 (BEFORE the Start/Restart Stop+Start block), so a duplicate monitor exits instantly without tearing down the stack. (Putting the guard only inside the Monitor block was insufficient — the destructive stop+start ran first every 3 min.)
2. Bridge restart now uses a 2-STRIKE debounce (only restart after :5000 down on two consecutive 60s checks) so the bridge's own slow startup isn't interrupted.
Final watch: opencode up 14/14, python flat at 10 (no accumulation), web UI up 13/14 (only initial bind), stable across repeat-trigger cycles, HTTP 200.
OpenClawStack-Watchdog is ENABLED (auto-recovery active). HermesNousKeepalive + OpenClawStack-ReviveWatcher left DISABLED. Startup-folder launchers (StartHermes.bat, "Hermes WebUI + Gateway.lnk") NOT yet removed — they fire once at login and could still cause a brief double-start at boot; consider moving them to a disabled-backup folder so the watchdog is the SOLE keeper. Commits: ba53832, 37ca5d9 on feat/unified-spine.

**DIAGNOSTIC LESSONS (for me):** (1) Read the *error* log not just output log, but CHECK ITS TIMESTAMP — I chased a 10-day-old stale start_err.log. (2) Process parent=WmiPrvSE.exe means launched via Win32_Process.Create (a .ps1 using WMI). (3) Count accumulating processes over time — a steady spawn cadence reveals the trigger interval. (4) Don't thrash a live system; map ALL launchers before killing anything. I churned the owner's machine badly here.

Relates to [[phone-revive-recovery]] (the watchdog/revive design — needs the single-instance fix), [[the-actual-vision]] (reliability is the skeleton; this storm is exactly why "go to sleep" wasn't safe).
