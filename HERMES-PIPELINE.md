# Hermes Windows Pipeline — Auto-Start + Crash Recovery

## Services

| Service | Process | Function |
|---------|---------|----------|
| **WebUI** | `python server.py` | Web interface at `http://127.0.0.1:8787` |
| **Gateway** | `hermes.exe gateway run` | Discord (and other messaging) bot |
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

## Files

| File | Purpose |
|------|---------|
| `start_all.ps1` | Launches both services + **auto-restart monitor** (30s loop) |
| `start_all.bat` | Batch wrapper for manual launch |
| `start.ps1` | WebUI launcher (sets env, finds python, runs server.py) |
| `starthermeswebui.bat` | Old entry point, now calls `start_all.ps1` |
| `logs/gateway_out.log` | Gateway stdout |
| `logs/gateway_err.log` | Gateway stderr |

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
