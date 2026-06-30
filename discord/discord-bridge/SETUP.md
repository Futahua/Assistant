# Discord Bridge + OpenCode — Setup & Reference

## Current Code Note

This file still contains useful OpenCode setup details, but the Bridge has gained more responsibilities than this older setup guide originally described. For the current full workflow, see:

```text
D:\LapSlop brotherhood\Programs\Assistant\CURRENT-WORKFLOW.md
```

Current Bridge responsibilities:

- OpenCode bridge on local port `4099`
- browser automation commands for `gemini`, `deepseek`, `chatgpt`, and `claude`
- Antigravity relay commands through `discord\desktop_action_layer.py`
- model switching through `/bridge-model`
- turn-state commands through `/status-turn` and `/reset-turn`
- `.hermes_prompt` watcher for Hermes-to-Bridge dispatch

The full stack is now started from:

```powershell
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1"
```

## Overview

There are **two agents** sharing the same OpenCode headless server:

| Agent | Channel | Purpose |
|---|---|---|
| **Hermes Agent** (me) | Discord DM / gateway | Planning, research, tools, orchestration |
| **RoketPunchaBluu** (bridge bot) | Discord DM / @mention | Coding chat via OpenCode/big-pickle |

They can work together in a channel — Hermes plans and researches, then
delegates code generation to the same big-pickle model via
`opencode_helper.py`.  Result: one conversation, two complementary strengths.

```
┌──────────────┐     ┌──────────────────────────┐     ┌───────────────────┐
│  You (DM)    │────▶│  main.py (discord.py)     │────▶│  opencode serve   │
│  @mention    │     │  - Parses messages        │     │  (port 4099)      │
│  /opencode   │     │  - Injects Hermes context │     │  - Big Pickle     │
└──────────────┘     │  - Creates session (REST) │     │  - headless       │
                     │  - Dispatches (native exe)│     └───────────────────┘
                     │  - Polls for response     │            ▲
                     └──────────────────────────┘            │
                                                              │
┌──────────────────┐     ┌──────────────────────────┐        │
│ Hermes Agent     │────▶│ opencode_helper.py        │────────┘
│ (Discord)        │     │ - CLI tool, same .env     │
│ - Plans/designs  │     │ - Reads session via REST  │
│ - Researches     │     │ - Dispatches via native   │
│ - Uses tools     │     │   exe                     │
│ - Then delegates │     │ - Polls & prints response │
│   coding here    │     └──────────────────────────┘
└──────────────────┘
```

---

## Directory Layout

```
D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\
├── .env                    # All secrets & config (DON'T COMMIT)
├── .venv/                  # Python virtual environment
├── main.py                 # Discord bot — 340 lines, Hermes context injection
├── opencode_helper.py      # CLI helper — Hermes delegates coding to OpenCode
├── start-bridge.ps1        # PowerShell: start both server + bot
├── stop-bridge.ps1         # PowerShell: stop both
├── register-task.ps1       # PowerShell: register Windows scheduled task
├── SETUP.md                # This file
├── bridge.log              # Runtime log (created on startup)
├── logs/
│   ├── opencode-server_2026-06-03_22-30-00.log
│   └── bridge_2026-06-03_22-30-00.log
└── _test_*.py              # Temporary test scripts (safe to delete)
```

---

## Prerequisites (one-time)

| Dependency | Version | Notes |
|---|---|---|
| Windows 10/11 | — | Tested on build 26200 |
| Node.js + npm | any | `npm install -g opencode-ai` |
| Python 3.11 | 3.11.15 | Installed via `uv` |
| discord.py | latest | In .venv |
| python-dotenv | latest | In .venv |

### 1. Install OpenCode CLI

```powershell
npm install -g opencode-ai
opencode auth
# Follow the browser flow to authenticate
```

### 2. Set up the Python environment

```powershell
cd "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge"
uv venv .venv
.venv\Scripts\activate
pip install discord.py python-dotenv
```

### 3. Configure `.env`

The `.env` file must contain at minimum:

```ini
DISCORD_BOT_TOKEN=MTUxMT...HDJQ
CHANNEL_ID=
OPENSERVER_URL=http://localhost:4099
OPENCODE_EXE=C:\Users\admin\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe
OPENCODE_MODEL=opencode/big-pickle
OPENCODE_SERVER_USERNAME=opencode
OPENCODE_SERVER_PASSWORD=<the-server-password>
```

**CRITICAL WINDOWS PATH QUIRK** — The npm bin `opencode` at
`%APPDATA%\npm\opencode` is a POSIX shell script (`#!/bin/sh`).  Python's
`asyncio.create_subprocess_exec()` on Windows **cannot** execute shell scripts —
it throws `WinError 193 "%1 is not a valid Win32 application"`.  You **must**
point `OPENCODE_EXE` to the native Windows binary:

```
...\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe
```

*(The `.cmd` and `.ps1` wrappers next to the shell script work from PowerShell
but not from `create_subprocess_exec`.)*

---

## How to Start

### Manual (for testing)

```powershell
# 1. Start the headless OpenCode server
Start-Process -FilePath "C:\Users\admin\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe" `
    -ArgumentList "serve","--port","4099" `
    -WindowStyle Hidden

# 2. Start the Discord bridge
cd "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge"
.venv\Scripts\python.exe -u main.py
```

### Using the scripts

```powershell
# Start both (opens no windows)
.\start-bridge.ps1

# Stop both
.\stop-bridge.ps1
```

### Auto-start on login (Windows Task Scheduler)

Run **one time** from an **Administrator** PowerShell:

```powershell
cd "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge"
.\register-task.ps1
```

This creates a scheduled task `DiscordBridgeBot` that runs `start-bridge.ps1`
at every user logon.  The bot and server will start automatically after reboot.

To check or remove:

```powershell
.\register-task.ps1 -Status
.\register-task.ps1 -Unregister
```

---

## How the Bridge Works (main.py)

### Message routing

| Context | Trigger | Example |
|---|---|---|
| **DM** | Any message | `"hello"` → sends to OpenCode |
| **Server channel** | `/opencode` prefix | `/opencode write a poem` |
| **Server channel** | @mention | `@RoketPunchaBluu write a poem` |

### Response pipeline (step by step)

```
User sends: "hello"
  │
  ▼
on_message() fires
  ├─ DETECT: DM? any text → prompt="hello"
  │
  ├─ create_session()
  │    POST /session {"model":"opencode/big-pickle"}
  │    ← session_id = "ses_xxx"
  │
  ├─ opencode.exe run "hello" --model big-pickle
  │    --session ses_xxx --attach http://localhost:4099
  │    --password <pass>
  │    ← exit code 0 (prompt dispatched, response pending)
  │
  ├─ Poll loop: GET /session/ses_xxx/message
  │    (every 3s, up to 180s)
  │    ← Returns: [{role:"assistant", parts:[{type:"text",...}]}]
  │
  ├─ extract_assistant_text()
  │    Finds last `role=assistant` + `type=text` part
  │    Checks for `type=step-finish` (response complete)
  │
  └─ channel.send("Hello! How can I help you?")
```

### Key design decisions

1. **Persistent session for conversation memory** — The bridge saves its last
   session ID to `.session_id` and reuses it across messages.  This gives the
   bot conversational memory — it remembers what you said before.  On server
   restart or session expiry, a new session is created automatically.

2. **REST API for session management, native exe for dispatch**
   - `POST /session` via `urllib` (reliable, synchronous)
   - `opencode.exe run` via `asyncio.create_subprocess_exec` (native Win32,
     not the npm shell script)
   - `GET /session/{id}/message` via `urllib` (polling loop)

3. **Why not `opencode run --attach` alone?**
   `--attach` is fire-and-forget — it dispatches the prompt to the headless
   server and exits immediately without waiting for the response.  The response
   must be retrieved separately via the REST API.

4. **Why the native exe and not the npm shell script?**
   Python's `asyncio.create_subprocess_exec()` on Windows calls
   `CreateProcess()` which can only run PE executables (`.exe`), not shell
   scripts.  The npm bin `opencode` is a `#!/bin/sh` script.  The `.cmd`
   wrapper also doesn't work because `CreateProcess` can't chain to `cmd.exe`
   for spaced arguments properly.  Only the real `.exe` works reliably.

5. **Password handling**
   - Server password is read from `OPENCODE_SERVER_PASSWORD` env var or `.env`
   - Passed to `opencode.exe` via `--password` flag
   - Used for HTTP Basic auth on REST calls
   - Stripped from child process environment (prevent leakage to tools)

6. **Channel restriction**
   - `CHANNEL_ID=""` (empty) = unrestricted
   - Set `CHANNEL_ID=123456789` to restrict to a single channel
   - DMs are always unrestricted (bypass channel guard)

---

## OpenCode Server Reference

### Starting

```powershell
# Using native exe directly (recommended for reliability)
& "C:\Users\admin\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe" serve --port 4099
```

### REST API

All requests use HTTP Basic auth with `opencode:<password>`.

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/session` | Create session `{"model":"opencode/big-pickle"}` → `{"id":"ses_xxx"}` |
| `GET` | `/session/{id}/message` | Get message history for a session |

### Message format

```json
[
  {
    "id": "msg_xxx",
    "info": { "role": "assistant" },
    "parts": [
      { "type": "text", "text": "Hello!" },
      { "type": "step-finish", ... }
    ]
  }
]
```

- `role: "assistant"` identifies AI responses
- `type: "text"` contains the actual text content
- `type: "step-finish"` marks the response as complete
- Without `step-finish`, the response may still be streaming or incomplete

### Configuration file

Global config: `%USERPROFILE%\.config\opencode\opencode.jsonc`

```jsonc
{
  "$schema": "https://opencode.ai/config.json"
}
```

Auth tokens: `%USERPROFILE%\.local\share\opencode\auth.json`

---

## Troubleshooting

### "Error: [WinError 193] %1 is not a valid Win32 application"

**Cause:** `OPENCODE_EXE` points to the npm shell script instead of the native
Windows `.exe`.

**Fix:**
```ini
OPENCODE_EXE=C:\Users\admin\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe
```

### "HTTP 401" from API

**Cause:** Server password mismatch or not set.

**Fix:** Ensure `OPENCODE_SERVER_PASSWORD` is set in `.env` and matches the
password used when starting `opencode serve`.  If starting with `--password`,
the same password must be in `.env`.

### Bridge connects but doesn't respond

**Check:**
1. Is the OpenCode server running on port 4099?
   ```powershell
   Get-NetTCPConnection -LocalPort 4099
   ```
2. Is the bridge connected to Discord?
   Check `bridge.log` for `Logged in as RoketPunchaBluu#5137`
3. Is the message reaching the bot?
   Check `bridge.log` for `MSG from ...` entries
4. Can the REST API create a session?
   ```powershell
   $auth = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("opencode:your-password"))
   curl -X POST -H "Content-Type: application/json" -H "Authorization: Basic $auth" -d '{"model":"opencode/big-pickle"}' http://localhost:4099/session
   ```

### Process won't stay running

**Check:** Are you using `&` or background job syntax?  Only use the provided
`start-bridge.ps1` or scheduled task.  If running manually via `Start-Process`,
the process persists even after the PowerShell window closes.

### "discord.py: Shard ID None has connected"

This is a normal log message — the bot connected successfully to Discord's
gateway.  The bot will appear online in Discord within seconds.

---

## Hermes Context Injection

The bridge reads Hermes' persistent memory and injects it into every prompt
sent to OpenCode.  This gives the coding bot the same personalization that
Hermes has — it knows who you are, what you prefer, and what's available.

### What's injected

| Source | Contents | 
|---|---|
| `MEMORY.md` | Environment notes, path quirks, past solutions, operational knowledge |
| `USER.md` | Discord identity, preferences, communication style, skill level |
| Skills dir (`SKILL.md` files) | Every available skill with description and category (80+ total) |

The context is pre-warmed at bot startup and cached — no file I/O on each
message.  Current total: **~3500 chars / 3 sections**.

### Config

```ini
# Path to Hermes home (defaults to the standard location)
HERMES_HOME=D:\LapSlop brotherhood\Programs\HermesAI\.hermes
```

On each Discord message, the bridge wraps the user's prompt like this:

```
You are an AI assistant helping user 'd' (Discord).
The following is all the context Hermes has about them —
preferences, environment, and available skills.

## Persistent Memory (Environment & Conventions)
... MEMORY.md content ...

## User Profile (Preferences & Identity)
... USER.md content ...

## Available Skills (Hermes Agent)
- skill1: description
- skill2: description
...

---

User's message: <what the user actually said>
```

---

## Dual-Agent Collaboration (Hermes ↔ OpenCode)

The real power: Hermes (me) can delegate coding tasks to OpenCode's big-pickle
model directly, without the Discord bridge being involved.

### How it works

```
1. You ask a question that needs coding
         │
         ▼
2. Hermes plans the approach, researches, designs
         │
         ▼
3. Hermes calls:  python opencode_helper.py "implement X"
         │
         ▼
4. opencode_helper.py creates a session on the headless server,
   dispatches the prompt to big-pickle, polls for the response
         │
         ▼
5. Hermes receives the code, assembles the full answer,
   and responds to you
```

### Usage from Hermes (terminal)

```bash
cd "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge" && \
  .venv\Scripts\python.exe opencode_helper.py "write a Python function to sort a list of dicts by a nested key"
```

Or piped:

```bash
echo "explain the Rust borrow checker in 3 sentences" | \
  .venv\Scripts\python.exe D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\opencode_helper.py
```

### opencode_helper.py reference

This is a standalone CLI tool (no Discord dependency).  It:

- Reads the same `.env` as the bridge (server URL, password, model, exe path)
- Accepts a prompt as argument or via stdin
- Creates a session via REST API
- Dispatches to big-pickle via the native exe
- Polls for the complete response
- Prints the response to stdout
- Exits 0 on success, 1 on error, with diagnostics on stderr

Designed to be called from Hermes Agent's `terminal` tool, from PowerShell,
or from any script that needs to tap into OpenCode for code generation.

### Example workflow

```
You:  "create a Python CLI tool that fetches weather data"
Hermes:  <plans the tool, designs the API, then types>
Hermes:  python opencode_helper.py "write the weather CLI tool..."
OpenCode: <returns full code>
Hermes:  <packages it up, explains, sends to you>
```

This keeps Hermes focused on orchestration (planning, research, tool use,
answering questions) while the heavier coding model handles implementation.

```powershell
Write-Output "=== Bridge Status ==="
Get-Process -Name python -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match "main.py" } | Select-Object Id, StartTime
Write-Output "=== Server Status ==="
Get-NetTCPConnection -LocalPort 4099 -ErrorAction SilentlyContinue | Select-Object OwningProcess, State
Write-Output "=== Scheduled Task ==="
Get-ScheduledTask -TaskName DiscordBridgeBot -ErrorAction SilentlyContinue | Select-Object TaskName, State
```
