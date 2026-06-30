# Discord Bridge — Diagnostics & Pitfalls

The bridge is an independent discord.py bot running OpenCode as a subprocess.
It is **not** a Hermes gateway process; it has its own bot token, `.env`, and
process tree.

## Silent-Bot Checklist

1. Wrong `DISCORD_BOT_TOKEN` or **Message Content Intent** not enabled in
   Developer Portal. Fix: enable Privileged Gateway Intents.
2. Git-bash `terminal(background=true)` processes die when the session ends.
   Always use PowerShell `Start-Process` for Windows persistence.
3. `process(action='poll')` may show zero stdout (async event loop swallows
   it). Reliable debug method: write a file-based `log()` function.
4. `.env` not loaded (`load_dotenv()` CWD-dependent). Use explicit
   `load_dotenv(dotenv_path=...)` or launch with `-WorkingDirectory`.
5. Wrong `CHANNEL_ID` (must be the *channel* ID, not the guild ID).

## .env Safety

Never use `write_file` to edit `.env`. The tool masks secrets and writes
sanitized placeholders literally into the file. Use `sed`, PowerShell, or
`os.replace` with explicit Python.

## Startup (PowerShell)

```powershell
$server = Start-Process -WindowStyle Hidden -FilePath "opencode.exe" `
  -ArgumentList "serve","--port","4099" -PassThru
Start-Sleep 3
$bridge = Start-Process -WindowStyle Hidden -FilePath "$ScriptDir\.venv\Scripts\python.exe" `
  -ArgumentList "-u","main.py" -WorkingDirectory $ScriptDir -PassThru
```
For auto-restart, register with Task Scheduler (`schtasks /Create /SC ONLOGON ...`).
