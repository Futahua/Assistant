# Hermes Agent Network — Architecture & Operations

> **⚠️ DISCLAIMER — Read Before Trusting Anything**
>
> This setup is held together by duct tape and good intentions. Every component
> was built reactively — one spontaneous decision after another, patching the
> most immediate problem without stepping back to design a coherent system.
> The result is a pile of inconsistencies, half-baked conventions, and
> inconveniences that compound every time a new fix is layered on top.
>
> **Nothing in this document should be taken at face value.** Every claim,
> every path, every config value needs independent verification. The author
> has not conducted a thorough review or systematic test of the full setup.
> If you are reading this to replicate or debug the system, question everything
> — assume it's wrong until proven right.

## Current Code Audit - Read This First

The current code has moved beyond parts of the older architecture narrative below. The code-verified source of truth is `D:\LapSlop brotherhood\Programs\Assistant\CURRENT-WORKFLOW.md`.

Important current facts:

1. `discord\discord-bridge\start_all.ps1` starts **four** runtime components: Hermes Gateway, RoketPunchaBluu Bridge, OpenClaw, and `discord\desktop_action_layer.py`.
2. RoketPunchaBluu is no longer only an OpenCode bridge. `main.py` also owns browser LLM commands, Antigravity relay commands, model switching, turn-state commands, attachment handling, and `.hermes_prompt` polling.
3. Browser automation currently registers `gemini`, `deepseek`, `chatgpt`, and `claude` in `discord\browser_automation\browser_manager.py`.
4. DeepSeek works through slash commands such as `/login provider:deepseek`, `/verify provider:deepseek`, `/deepseek`, and `/web-llm provider:deepseek`. Some older text-command branches still reject DeepSeek.
5. Antigravity relay now uses the live `discord\desktop_action_layer.py` process. It polls `antigravity_in.json` every second and drives the Antigravity desktop app through Chromium CDP. It is not a one-minute cron-only relay.
6. The shared turn-state implementation is `discord\state_manager.py`, with valid turn IDs `user`, `gateway`, `bridge`, and `openclaw`.
7. Watch `HERMES_HOME`: Bridge/OpenClaw default to the repo-local Hermes home, while some WebUI scripts set `%LOCALAPPDATA%\hermes`.

## Mission

Your goal: a **personalized, cost-efficient, self-healing Discord AI network**
where all agents share the same context about you, survive reboots, and require
zero babysitting. Specifically:

1. **Personalization above all** — Every agent reads the same MEMORY.md and
   USER.md so they all know who you are, what you prefer, and what's available.
   ("The core idea of Hermes is that it is super personalized.")
2. **Three bots, same channel, collaborating** — Im Minkook (gateway) for
   planning/tools, RoketPunchaBluu for coding via opencode/big-pickle, OpenClaw
   for fast free inference. They @mention each other and share the conversation.
3. **Cost efficiency** — Free models only: Nous free tier (stepfun/step-3.7-flash:free),
   Cerebras free tier (gpt-oss-120b, 30 RPM / 1M TPD), opencode-zen free tier.
4. **Survive reboots** — Auto-start on login, crash recovery, no manual intervention.
5. **Reproducible** — A single document that lets anyone (or future-you) recreate
   the entire setup from scratch without guesswork.

```
Discord #general (1497189738124279890)
│
├── Im Minkook#3981 (ID 1497085263288074350)
│   └── Hermes Agent (nous, stepfun/step-3.7-flash:free)
│       ├── Full Hermes Agent framework (plugins, skills, memory, toolsets)
│       ├── Discord adapter with allowed_channels + require_mention
│       └── Gateway process (gateway run)
│
├── RoketPunchaBluu#5137 (ID 1511680739559739392)
│   └── Custom Python bridge (discord.py + opencode REST API)
│       ├── opencode/big-pickle model via headless server
│       ├── Hermes context injection from MEMORY.md/USER.md
│       └── Slash commands: /opencode, /status, /session, /help, /stop
│
└── OpenClaw (FASHION#8573, ID 1512128614777360454)
    └── Custom Python bridge (discord.py + Cerebras API)
        ├── Cerebras free model via api.cerebras.ai/v1
        ├── OpenAI-compatible REST API (no special SDK needed)
        ├── Hermes context injection from MEMORY.md/USER.md
        └── Slash commands: /openclaw, /status, /session, /help, /stop
```

---

## Bot 1 — Hermes Gateway (Im Minkook#3981)

### Role
Planning, research, tool orchestration, multi-agent delegation. The full Hermes Agent experience with plugins, skills, memory, and all toolsets.

### Files
```
D:\LapSlop brotherhood\Programs\HermesAI\.hermes\
├── config.yaml           # Main config (523 lines)
├── .env                  # Secrets: DISCORD_BOT_TOKEN, GOOGLE_API_KEY, OPENCODE_ZEN_API_KEY
├── auth.json             # Nous auth tokens (refreshed every ~5min by keepalive)
├── sessions/             # Hermes conversation sessions (SQLite)
├── memories/
│   ├── MEMORY.md         # Environment notes, past solutions, operational knowledge
│   └── USER.md           # User profile, preferences, identity
├── skills/               # Loaded skills (SKILL.md files)
└── logs/
    ├── agent.log         # Agent activity
    ├── gateway.log       # Gateway service logs
    └── errors.log        # Warnings & errors
```

### Key Discord Config (config.yaml:358-371)
```yaml
discord:
  require_mention: true           # Must @mention bot to trigger response
  allowed_channels: '1497189738124279890,1512048888985682000'  # #general + thread
  allowed_thread_ids: '1512048888985682000'
  auto_thread: false              # Reply in-channel, not in thread
  allow_bots: mentions            # Only respond to bot messages when @mentioned
  history_backfill: true
  history_backfill_limit: 50
  reactions: true
```

### Env Vars (.env)
```
DISCORD_BOT_TOKEN=...             # Im Minkook#3981 bot token
GOOGLE_API_KEY=...                # For delegation/subagent
OPENCODE_ZEN_API_KEY=...          # Needed for delegation (opencode-zen)
GROQ_API_KEY=...                  # Added for Groq provider in WebUI
GATEWAY_ALLOW_ALL_USERS=true      # Disable gateway-level deny-all
DISCORD_AUTO_THREAD=false         # Disable auto-threading
```

### Startup
```powershell
$env:HERMES_HOME = "D:\LapSlop brotherhood\Programs\HermesAI\.hermes"
Start-Process -FilePath "D:\LapSlop brotherhood\Programs\hermes-agent\venv\Scripts\python.exe" `
    -ArgumentList "-m hermes_cli.main gateway run" `
    -WorkingDirectory "D:\LapSlop brotherhood\Programs\hermes-agent" `
    -WindowStyle Hidden
```

### Environment Variables (gateway-runner behaviour)

| Var | Effect |
|---|---|
| `DISCORD_AUTO_THREAD=true` (default) | Auto-create thread per @mention |
| `DISCORD_AUTO_THREAD=false` | Reply in-channel |
| `DISCORD_ALLOWED_USERS=id1,id2` | Whitelist user IDs |
| `DISCORD_ALLOWED_ROLES=role1,role2` | Whitelist role IDs |
| `DISCORD_NO_THREAD_CHANNELS=chan1,chan2` | Skip thread creation in these channels |
| `DISCORD_FREE_RESPONSE_CHANNELS=chan1` | Respond without @mention in these channels |

**Bug: env var overrides config.yaml.** The adapter reads `DISCORD_AUTO_THREAD` from the environment first (line 4590), and config.yaml only sets it if the env var isn't already set (line 6138). If a parent shell has `DISCORD_AUTO_THREAD=true` (leaked from a previous session), the config value `false` is silently ignored. Fix: set `DISCORD_AUTO_THREAD=false` in `.env` (already done).

### Adapter Code Location
`D:\LapSlop brotherhood\Programs\hermes-agent\plugins\platforms\discord\adapter.py` (6248 lines)
- `on_message` — line 754
- `_handle_message` — line 4487 (channel allowlist + require_mention logic)
- `_is_allowed_user` — line 2227 (user/role allowlist; empty = allow all)
- `DISCORD_AUTO_THREAD` read — line 4590
- `DISCORD_AUTO_THREAD` env bridge — line 6138

### Architecture Notes
- **Model**: nous / stepfun/step-3.7-flash:free (free tier via NousResearch portal)
- **Gateway runner**: `hermes_cli.main gateway run` — loads config.yaml + .env
- **Session storage**: `~/.hermes/sessions/` (SQLite, FTS5 search)
- **Kanban dispatcher**: embedded in gateway (runs every 60s)
- **Cron ticker**: runs every 60s
- **Agent cache**: auto-evicts idle sessions after 3761s (~1h)
- **Document cache**: cleans stale files periodically
- **Auth**: NousResearch auth tokens (auto-refreshed every 5min by keepalive script)
- **OpenCode CLI skill**: Hermes can call `opencode run` directly via its terminal tool using the [`opencode` skill](skills/autonomous-ai-agents/opencode/SKILL.md) (507 lines). Also has `opencode_helper.py` (at `discord-bridge/opencode_helper.py`) for delegation to the headless server via REST API. Windows-specific fixes in the `opencode-windows-relay` skill.

### Common Issues
- **"Unauthorized user"**: Gateway-level guard (`GATEWAY_ALLOW_ALL_USERS=true`) vs adapter-level guard (`_allowed_user_ids` empty = allow all). These are separate checks.
- **Content not visible in guild channels**: Enable **Message Content Intent** in Discord Developer Portal for Im Minkook#3981's application.
- **DISCORD_AUTO_THREAD not respected**: Parent shell leaking env var — set in `.env` with `override=true` in code.

---

## Bot 2 — Discord Bridge (RoketPunchaBluu#5137)

### Role
Coding/model chat via opencode/big-pickle. Lightweight bridge that forwards Discord messages to a headless opencode server and returns responses. Injects Hermes memory context for personalization.

### Files
```
D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\
├── main.py                 # Discord bot (644 lines, discord.py)
├── opencode_helper.py      # CLI helper for Hermes-to-OpenCode delegation (193 lines)
├── .env                    # Secrets: DISCORD_BOT_TOKEN, server config
├── .env.example            # Template
├── .session_id             # Persistent session ID (survives restarts)
├── .hermes_prompt          # IPC file for Hermes-to-channel injection
├── bridge.log              # Runtime log
├── logs/                   # Dated log archive
├── start-bridge.ps1        # Start both server + bridge
├── stop-bridge.ps1         # Stop both
├── register-task.ps1       # Windows Task Scheduler registration
├── watchdog.py             # Health monitor
├── SETUP.md                # Full setup documentation
├── requirements.txt
├── .venv/                  # Python virtual environment (discord.py, python-dotenv)
└── README.md
```

### .env Configuration
```
DISCORD_BOT_TOKEN=MTUxMTY4MDcz...      # RoketPunchaBluu bot token
CHANNEL_ID=1497189738124279890          # #general — restrict to this channel
OPENSERVER_URL=http://localhost:4099     # Headless opencode server
OPENCODE_EXE=C:\Users\admin\AppData\... # Native Windows exe, NOT npm shim
OPENCODE_MODEL=opencode/big-pickle      # Free coding model
OPENCODE_SERVER_USERNAME=opencode
OPENCODE_SERVER_PASSWORD=568a12da-...   # Must match server's --password
```

### Message Triggers (main.py:489-537)

| Trigger | Channel | Example |
|---|---|---|
| DM | Any DM | `"hello"` |
| @mention | Any channel | `@RoketPunchaBluu hello` |
| `/opencode` prefix | Any channel | `/opencode write code` |
| Im Minkook speaks | #general | Auto-respond (no cooldown) |

### Response Pipeline (main.py:244-346)
```
User message → on_message()
  │
  ├─ inject_context(prompt)        # Prepends Hermes memory (first msg only)
  │    "You are RoketPunchaBluu..."
  │    "## Persistent Memory..."
  │    "## User Profile..."
  │    "## Available Skills..."
  │    "User's message: ..."
  │
  ├─ opencode.exe run <prompt>     # Dispatches to headless server
  │    --model big-pickle
  │    --session <id>
  │    --attach http://localhost:4099
  │    --password <pass>
  │
  ├─ Poll loop: GET /session/<id>/message  (every 3s, up to 180s)
  │
   └─ channel.send("response text")  # No longer @mentions Im Minkook (removed 2026-06-05)
```

### Slash Commands (main.py:353-483)
| Command | Description |
|---|---|
| `/opencode <prompt>` | Send prompt to opencode |
| `/status` | Bridge health, uptime, session info |
| `/session new` | Reset conversation (new session) |
| `/session status` | Show current session ID |
| `/session show` | Show last 2 exchanges |
| `/help` | All commands |
| `/stop` | Shut down bridge |

### Hermes Context Injection (main.py:78-149)
The bridge reads Hermes' memory files and injects them as system context:
- `MEMORY.md` → `## Persistent Memory` section
- `USER.md` → `## User Profile` section
- Skills dir → `## Available Skills` section

New identity prompt (added 2026-06-04):
```
You are RoketPunchaBluu, a Discord bridge bot.
You relay messages between Discord users and the Hermes AI system.
You are NOT Hermes.
```

### Bot-to-Bot Conversation
- **Roket → Im Minkook**: Removed (2026-06-05). No @mention in responses.
- **Im Minkook → Roket**: Hermes can use `/opencode` prefix or @mention Roket
- **OpenClaw → Im Minkook**: OpenClaw still @mentions Im Minkook unless the sender is Im Minkook themself (main.py:175-176)
- **Loop protection**: Removed from OpenClaw (2026-06-05) — all bots respond instantly
- **Channel restriction**: `CHANNEL_ID` in .env limits bridge to #general

### Key Design Decisions (from code)
1. **Persistent session**: `.session_id` file saves the last session ID — conversation memory survives restarts
2. **REST API for session management**: `POST /session` + polling via `urllib`
3. **Native exe for dispatch**: `opencode.exe` (PE binary), NOT npm shell script (`asyncio.create_subprocess_exec` on Windows can't run shell scripts — WinError 193)
4. **Password handling**: Stripped from child process environment to prevent leakage to tools
5. **`load_dotenv(override=True)`**: .env always wins over inherited parent-shell env vars (critical bug fix — stale session password caused recurring 401)

---

## Bot 3 — OpenClaw (Cerebras)

### Role
Fast, free inference via Cerebras API. Lightweight Discord bridge that calls Cerebras' OpenAI-compatible endpoint directly. No headless server dependency, no session polling — direct HTTP POST/SSE.

### Files
```
D:\LapSlop brotherhood\Programs\Assistant\discord\discord-openclaw\
├── main.py                 # Discord bot (250 lines, discord.py + urllib)
├── .env                    # DISCORD_BOT_TOKEN, CEREBRAS_API_KEY, CEREBRAS_MODEL
├── .env.example
├── openclaw.log            # Runtime log
├── start-openclaw.ps1      # Startup script (obsolete — use start_all.ps1)
├── requirements.txt
└── .venv/
```

### .env Configuration
```
DISCORD_BOT_TOKEN=...               # OpenClaw (FASHION#8573) bot token
CHANNEL_ID=1497189738124279890      # #general
CEREBRAS_API_KEY=csk-...            # From console.cerebras.ai
CEREBRAS_MODEL=gpt-oss-120b         # Free model (NOT llama-3.3-70b — that returns 404)
CEREBRAS_BASE_URL=https://api.cerebras.ai/v1
```

### Architecture
```
User message → on_message()
  │
  ├─ POST https://api.cerebras.ai/v1/chat/completions
  │    Authorization: Bearer <CEREBRAS_API_KEY>
  │    User-Agent: OpenClawBot/1.0     # REQUIRED — 403 without it
  │    Model: gpt-oss-120b (free)
  │    Messages: [system context, user prompt]
  │
  └─ channel.send("<@1497085263288074350> response")  # @mentions Im Minkook unless sender is Im Minkook
```

### Key Differences from RoketPunchaBluu
- **No headless server** — calls Cerebras API directly (OpenAI-compatible), no local process to manage
- **No poll loop** — synchronous HTTP request, single 3-10s response
- **No persistent session** — stateless (or simple conversation history in memory)
- **Same Hermes context injection** — reuses MEMORY.md/USER.md pattern
- **Same bot-to-bot protocol** — @mentions Im Minkook unless sender is Im Minkook
- **No cooldown** — removed 2026-06-05
- **Cerebras free tier** — gpt-oss-120b at 0 cost, 30 RPM / 1M TPD rate limit
- **Cerebras API gotchas**: Requires `User-Agent` header (else 403 error code 1010); exponential backoff retry on 429

### Cerebras Models (free tier)
| Model | Speed | Context |
|---|---|---|
| `gpt-oss-120b` | ~500 TPS | 128K |
| `gpt-oss-20b` | ~1000 TPS | 128K |
| `llama-3.3-70b` | ~400 TPS | 131K |
| `llama-3.1-8b` | ~900 TPS | 131K |

---

## Shared Infrastructure

### Current Model Configuration (2026-06-05)
| Bot | Provider | Model | Auth |
|-----|----------|-------|------|
| **Im Minkook** (Gateway) | nous | stepfun/step-3.7-flash:free | Nous OAuth device code (auto-refreshed in auth.json) |
| **RoketPunchaBluu** (Bridge) | opencode-zen | opencode/big-pickle | OPENCODE_SERVER_PASSWORD via headless server on :4099 |
| **OpenClaw** | cerebras | gpt-oss-120b | CEREBRAS_API_KEY from console.cerebras.ai |

### Start All Bots (WMI — survives tool session end)
`Start-Process` creates child processes that die when the calling shell exits. Use **WMI** (`Invoke-CimMethod Win32_Process Create`) for true detachment:

```powershell
# One-shot: start_all.ps1 (from discorg-bridge\)
.\start_all.ps1              # Start all 3
.\start_all.ps1 -Stop        # Stop all 3

# Or manually via WMI:
# Gateway
Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
    CommandLine = '"D:\LapSlop brotherhood\Programs\hermes-agent\venv\Scripts\python.exe" -m hermes_cli.main gateway run'
    CurrentDirectory = 'D:\LapSlop brotherhood\Programs\hermes-agent'
}

# RoketPunchaBluu bridge
Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
    CommandLine = '"D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\.venv\Scripts\python.exe" -u "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\main.py"'
    CurrentDirectory = 'D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge'
}

# OpenClaw
Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
    CommandLine = '"D:\LapSlop brotherhood\Programs\Assistant\discord\discord-openclaw\.venv\Scripts\python.exe" -u "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-openclaw\main.py"'
    CurrentDirectory = 'D:\LapSlop brotherhood\Programs\Assistant\discord\discord-openclaw'
}
```

Each bot spawns 2 processes (venv launcher + uv child). Both are needed — killing the uv child kills the bot.

### Stop All Bots
```powershell
.\start_all.ps1 -Stop
# Or:
Get-CimInstance -ClassName Win32_Process -Filter "Name='python.exe'" | Where-Object {
    $_.CommandLine -match "main\.py|gateway run"
} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

### CRITICAL — Don't blanket-kill python.exe
All three bots are `python.exe`. Always target by CommandLine.

---

## Three-Bot Channel Presence

All 3 bots coexist in **#general** (1497189738124279890). Each has a distinct trigger mechanism:

### Im Minkook (Hermes Gateway)
- **Trigger**: @mention in guild channels; DM auto-responds
- **Config** (`config.yaml:358-371`): `require_mention: true`, `allow_bots: mentions`
- **Behavior**: Full Hermes Agent — planning, research, tools, delegation. Responds with a thinking + orchestrated answer.
- **Also listens to**: Its own slash commands

### RoketPunchaBluu (Bridge)
- **Trigger**: DM, @mention, `/opencode` prefix, or Im Minkook speaking in #general
- **Code** (`main.py:489-537`): `on_message` handler
- **Behavior**: Dispatches to opencode/big-pickle via headless server. Injects Hermes memory context. No @mention in responses (removed 2026-06-05).
- **Slash commands**: `/opencode`, `/status`, `/session`, `/help`, `/stop`

### OpenClaw (FASHION#8573)
- **Trigger**: DM, @mention, `/openclaw` prefix, or Im Minkook speaking in #general
- **Code** (`main.py:137-181`): `on_message` handler
- **Behavior**: Direct POST to api.cerebras.ai/v1. Injects Hermes memory context. **@mentions Im Minkook** unless the sender is Im Minkook themself (line 175-176: `if message.author.id != IM_MINKOOK_ID`).
- **Slash commands**: `/openclaw`, `/status`, `/session`, `/help`, `/stop`
- **Rate limit handling**: Exponential backoff (5s → 10s → 20s) on 429, then user-friendly message on exhaustion
- **Cerebras free tier**: 30 RPM / 1M TPD limit

### Conversation Flow (all 3 in same channel)
```
You: "write a python script"
  → RoketPunchaBluu (via @mention): dispatches to opencode/big-pickle
  → OpenClaw (via @mention): responds with free Cerebras inference
  → Im Minkook (via @mention): plans, researches, delegates, gives full answer

Im Minkook speaks:
  → RoketPunchaBluu: auto-responds (no cooldown)
  → OpenClaw: auto-responds (no cooldown)

RoketPunchaBluu responds:
  → Does NOT @mention Im Minkook anymore (removed 2026-06-05)
  → OpenClaw: ignores (bot filter: author.bot check)
  → Im Minkook: ignores (allow_bots: mentions, but not @mentioned)

OpenClaw responds:
  → @mentions Im Minkook (unless Im Minkook sent the original message)
  → RoketPunchaBluu: ignores (bot filter)
  → Im Minkook: may respond if @mentioned (allow_bots: mentions)
```

### Bot Filter Matrix
| Who sends | Who receives | Why |
|-----------|-------------|-----|
| User | All 3 bots | All bots listen for their triggers |
| Im Minkook | Roket → responds, OpenClaw → responds | Both bridges listen for Im Minkook's ID |
| RoketPunchaBluu | Im Minkook → only if @mentioned, OpenClaw → filtered out | OpenClaw: `message.author.bot and id != IM_MINKOOK_ID` → skip |
| OpenClaw | Im Minkook → if @mentioned, Roket → filtered out | Same bot filter + `allow_bots: mentions` |

### Credentials & Key Storage

Each process reads from a specific `.env` file. Some keys are duplicated
across files — each process only reads its own `.env`. When adding a new
bot or API key, update the canonical file and restart the relevant process.

| File | Read by | Keys stored | Where to get |
|---|---|---|---|---|
| `D:\LapSlop brotherhood\Programs\Assistant\HermesAI\.hermes\.env` | Hermes Gateway + WebUI | `DISCORD_BOT_TOKEN` (Im Minkook), `GOOGLE_API_KEY`, `OPENCODE_ZEN_API_KEY`, `GROQ_API_KEY` | Discord Dev Portal, Google AI Studio, opencode.ai/zen, console.groq.com |
| `D:\LapSlop brotherhood\Programs\Assistant\HermesAI\.hermes\auth.json` | Hermes Gateway (auto-refreshed) | NousResearch OAuth JWT + refresh tokens | Generated by `hermes auth` device-code flow on first run |
| `D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\.env` | RoketPunchaBluu bridge | `DISCORD_BOT_TOKEN` (Roket), `OPENCODE_SERVER_PASSWORD` | Discord Dev Portal, generated during bridge setup |
| `D:\LapSlop brotherhood\Programs\Assistant\discord\discord-openclaw\.env` | OpenClaw bridge | `DISCORD_BOT_TOKEN` (OpenClaw/FASHION), `CEREBRAS_API_KEY`, `CEREBRAS_MODEL` | Discord Dev Portal, console.cerebras.ai |
| `D:\LapSlop brotherhood\Programs\hermes-webui\.env` | WebUI server | `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `GOOGLE_API_KEY` | openrouter.ai/keys, console.groq.com, Google AI Studio |
| `D:\LapSlop brotherhood\Programs\hermes-agent\.env` | Agent CLI runtime | `OPENCODE_ZEN_API_KEY` | opencode.ai/zen |

**Key duplication map** — when rotating a key, update ALL locations:

| Secret | Files it lives in |
|---|---|
| `GOOGLE_API_KEY` | `~/.hermes/.env`, `~/hermes-webui/.env` |
| `GROQ_API_KEY` | `~/.hermes/.env`, `~/hermes-webui/.env` |
| `OPENCODE_ZEN_API_KEY` | `~/.hermes/.env`, `~/hermes-agent/.env` |

**To add a new bot's credentials:**
1. Create bot on Discord Dev Portal → copy token
2. Create `~/discord-<botname>/.env` with `DISCORD_BOT_TOKEN=...`
3. Create `~/discord-<botname>/main.py` reading from `.env`
4. Add any API keys the bot needs to its own `.env`
5. Add entry to this table and the duplication map above

---

## Known Bugs & Quirks

### 1. Env var leakage kills process groups
When `Stop-Process` targets a UV-python process, it sometimes takes down the venv-python parent too. Happens when processes share a job object from `Start-Process`. Workaround: leave duplicate UV processes running (harmless).

### 2. Unicode console encoding
Windows console (`charmap` codec) can't print emoji characters (👍 U+1F44D). Fix applied: `log()` function now encodes safely (main.py:637).

### 3. Config env var override (Hermes)
`DISCORD_AUTO_THREAD` in the environment overrides `config.yaml` — the config bridge only runs if the env var isn't set (adapter.py:6138). Same pattern affects `DISCORD_FREE_RESPONSE_CHANNELS`, `DISCORD_ALLOWED_USERS`, etc. Workaround: set the desired value in `~/.hermes/.env`.

### 4. Bytecode cache shadows edits
Old `.pyc` files silently shadow new Python code after patching. Clear with:
```powershell
Get-ChildItem -Recurse -Filter "*.pyc" | Remove-Item -Force
```

### 5. Gateway/WebUI process identity
`start_all.ps1` (hermes-webui) kils `server.py` processes on startup but NOT gateway or bridge processes. The gateway monitor loop only checks for `hermes.exe` (not `python.exe -m hermes_cli.main`), so duplicate gateway processes from manual starts accumulate.

### 6. OpenCode server password startup
Server started with `load_dotenv(override=True)` not set — the parent shell's stale `OPENCODE_SERVER_PASSWORD` leaks into child processes, causing 401 errors. Fixed by `override=True` in main.py and opencode_helper.py.

### 7. Roket responding to itself
The bridge's own messages are filtered by `message.author == client.user` (main.py:491). However, the Hermes adapter's `allow_bots: mentions` setting means it will only respond to bot messages that @mention it.

### 8. WMI process persistence
`Start-Process` creates child processes that die when the caller's PowerShell session ends (e.g., when an opencode tool session terminates). Always use `Invoke-CimMethod Win32_Process Create` (WMI) for daemon processes that must outlive the caller — it fully detaches from the parent process tree.

### 9. WebUI browser popup loop
`hermes-webui\start_all.ps1` has a monitor loop that restarts crashed services and opens a browser tab on each restart. If a service keeps crashing, browser tabs accumulate every ~40s. Fixed by adding `$NoBrowser` guard to both initial launch (line 47-49) and restart path (line 85-89). Use `.\start_all.ps1 -NoBrowser` to suppress all browser opens.

---

## Scoring Matrix for Optimization

| Pain Point | Frequency | Complexity | Impact | Priority |
|---|---|---|---|---|
| Process management / zombie cleanup | Every restart | Low | High (kills 3 bots) | **P0** |
| Config env var override bug | Per config change | Medium | High (silently ignored) | **P0** |
| Duplicate UV processes | Every start | Low | Low (harmless) | **P2** |
| Unicode console encoding | Rare (emojis) | Low | Low (cosmetic) | **P2** |
| No auto-restart for bots | Per crash | Medium | Medium | **P1** |
| Bridge headless server dependency | Always | High | High (single point of failure) | **P1** |
| No logging aggregation | Troubleshooting | Medium | Medium | **P2** |
| 3 bots on same channel model | Design | High | N/A (intentional) | **P3** |
| Setup not fully replicable | Setup | High | High (prevents clean reinstall) | **P0** |

---

## Directory Index

```
D:\LapSlop brotherhood\Programs\
├── hermes-agent\               # Hermes Agent framework (git repo)
│   ├── hermes_cli\             # CLI, config loader, plugins loader
│   ├── plugins\                # Platform adapters, model providers, etc.
│   │   └── platforms\discord\adapter.py (6248 lines)
│   ├── gateway\                # Gateway runner + platforms
│   ├── tools\                  # Tool implementations
│   └── venv\                   # Python venv
├── hermes-webui\               # Web interface
│   ├── start.ps1 (218 lines)
│   ├── start_all.ps1 (90 lines)
│   └── server.py
├── HERMES-SETUP.md             # Legacy device setup doc
└── Assistant\
    ├── HermesAI\.hermes\           # Hermes config, memory, sessions, skills, auth
    │   ├── config.yaml (523 lines)
    │   ├── .env (6 lines)
    │   ├── auth.json
    │   ├── memories\{MEMORY.md, USER.md}
    │   ├── skills\                 # Loaded skills
    │   ├── sessions\               # SQLite session store
    │   └── logs\{agent.log, gateway.log, errors.log}
    ├── discord-bridge\             # Discord bridge + opencode helper
    │   ├── main.py (644 lines)
    │   ├── opencode_helper.py (193 lines)
    │   ├── .env (7 lines)
    │   ├── .env.example
    │   ├── SETUP.md (464 lines)
    │   ├── ARCHITECTURE.md (this file)
    │   ├── start-bridge.ps1 (127 lines)
    │   ├── stop-bridge.ps1
    │   ├── register-task.ps1
    │   ├── watchdog.py
    │   └── .venv\                  # Python venv
    └── discord-openclaw\           # OpenClaw bot (Cerebras)
        ├── main.py
        ├── .env
        ├── .env.example
        ├── start-openclaw.ps1
        ├── requirements.txt
        └── .venv\
```
