# Hermes Windows Pipeline — Auto-Start + Crash Recovery

## Services

| Service | Process | Function |
|---------|---------|----------|
| **WebUI** | `python server.py` | Web interface at `http://127.0.0.1:8787` |
| **Gateway** | `hermes.exe gateway run` | Discord (and other messaging) bot |
| **Desktop Action Layer** | `desktop_action_layer.py` | Antigravity relay executor driven through Chromium CDP |
| **Nous Keepalive** | `nous_keepalive.py` (scheduled task) | Auto-refresh Nous tokens every 5 min |

Each service spawns 2 Python processes: a bootstrap (venv) -> worker (uv). This is normal.

## Startup Chain

```
Windows Boot
  └─ User Logon
       └─ Startup folder shortcut
            └─ powershell -WindowStyle Hidden start_all.ps1
                 ├─ start.ps1 ──> python server.py      [WebUI window]
                 └─ hermes.exe gateway run               [Gateway window]
                 └─ Monitor loop (every 30s, restarts if crashed)
```

The Discord stack launcher at `Assistant\discord\discord-bridge\start_all.ps1` has its own four-component startup path: Gateway, RoketPunchaBluu Bridge/OpenCode, OpenClaw, and Desktop Action Layer. See `CURRENT-WORKFLOW.md` for the code-verified Discord workflow.

## Files

| File | Purpose |
|------|---------|
| `start_all.ps1` | Launches both services + **auto-restart monitor** (30s loop) |
| `start_all.bat` | Batch wrapper for manual launch |
| `start.ps1` | WebUI launcher (sets env, finds python, runs server.py) |
| `starthermeswebui.bat` | Old entry point, now calls `start_all.ps1` |
| `logs/gateway_out.log` | Gateway stdout |
| `logs/gateway_err.log` | Gateway stderr |

## Hermes Home Caveat

The WebUI launcher sets `HERMES_HOME` to `%LOCALAPPDATA%\hermes`. The Discord Bridge/OpenClaw code defaults to `D:\LapSlop brotherhood\Programs\HermesAI\.hermes` unless overridden, while this repo's local Hermes data is under `D:\LapSlop brotherhood\Programs\Assistant\HermesAI\.hermes`.

The Discord `start_all.ps1` computes a PowerShell `$HERMES_HOME` variable, but current code does not export it as `$env:HERMES_HOME` for child processes. If WebUI/Gateway memory differs from Bridge/OpenClaw memory, check the active `HERMES_HOME` first.

## Scheduled Tasks

| Task | Schedule | What It Does |
|------|----------|-------------|
| `HermesNousKeepalive` | Every 5 min | Resolves Nous credentials; auto-triggers device-code re-auth if refresh token expired |
| Startup folder shortcut | At user logon | Launches `start_all.ps1` (hidden monitor) |

## How to Start/Stop

**Start both:**
- Double-click `starthermeswebui.bat` — or —
- Run `start_all.bat`

**Stop both:** Close the WebUI and Gateway console windows. The monitor will keep restarting them — to fully stop, close the hidden PowerShell monitor (Task Manager > PowerShell > end task).

**Check health:**
- Open `http://127.0.0.1:8787` in browser
- Check Discord bot status
- Gateway logs: `webui\logs\gateway_out.log`

## Known Quirks

- **Path spaces**: `D:\LapSlop brotherhood\` requires manual quoting in `Start-Process -ArgumentList`. Single-string args with embedded quotes (`"..."`) work; array elements do NOT get auto-quoted.
- **Double-spawn**: `hermes.exe` is a Python shim that spawns a uv Python worker. Always 2 processes per service. Starting twice = 4 processes = message loops on Discord. Kill all python.exe before restarting.
- **WebUI NOT starting**: Usually a path-quoting issue in `Start-Process`. Check `start_all.ps1` uses `"..."` around paths with spaces.
