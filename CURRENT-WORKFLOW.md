# Assistant Network - Current Code-Verified Workflow

This is the code-verified **operational reference** (how to start/stop/run the live stack, message + relay flow). For *project state and what's current/next*, the single source of truth is **[STATUS.md](STATUS.md)** — read that first.

> **Desktop control note:** this doc describes desktop actuation via the Antigravity-over-CDP relay (`desktop_action_layer.py`). As of 2026-06-15 there is a newer, preferred path — Hermes's native `computer_use` Windows backend drives the desktop directly (screenshot + click + type, self-verifying). See STATUS.md → "Desktop control BUILT & PROVEN". Treat the Antigravity-CDP relay below as the legacy path.

## Source Files Checked

- `discord/discord-bridge/start_all.ps1`
- `discord/discord-bridge/main.py`
- `discord/discord-openclaw/main.py`
- `discord/browser_automation/browser_manager.py`
- `discord/browser_automation/config.py`
- `discord/browser_automation/session_manager.py`
- `discord/browser_automation/deepseek_adapter.py`
- `discord/state_manager.py`
- `discord/desktop_action_layer.py`
- `hermes-agent/plugins/platforms/discord/adapter.py`
- `HermesAI/.hermes/config.yaml`

## Active Runtime Components

The current Discord stack has four runtime components:

| Component | Code entrypoint | Role |
|---|---|---|
| Hermes Gateway / Im Minkook | `hermes_cli.main gateway run` | Main Hermes orchestrator for planning, tools, memory, and Discord gateway routing. |
| RoketPunchaBluu Bridge | `discord/discord-bridge/main.py` | OpenCode bridge, browser automation bridge, Antigravity relay owner, and Hermes prompt file watcher. |
| OpenClaw / FASHION | `discord/discord-openclaw/main.py` | Cerebras/OpenRouter-style fast model bot with browser automation fallback. |
| Desktop Action Layer | `discord/desktop_action_layer.py` | Polls Antigravity relay files and drives the Antigravity desktop app through Chromium CDP. |

`discord/discord-bridge/start_all.ps1` starts all four via WMI (`Invoke-CimMethod Win32_Process Create`) so they are detached from the launching shell.

## Start And Stop

From PowerShell:

```powershell
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1"
```

Stop all:

```powershell
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1" -Stop
```

Restart one component:

```powershell
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1" -Bot Bridge
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1" -Bot OpenClaw
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1" -Bot Gateway
```

Monitor mode:

```powershell
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1" -Monitor
```

Do not blanket-kill `python.exe`. These services often appear as a venv Python process plus a spawned worker Python process. Target by command line (`gateway run`, `discord-bridge\main.py`, `discord-openclaw\main.py`, `desktop_action_layer.py`, or port `4099` for OpenCode).

## Message And Command Flow

### Hermes Gateway

Hermes uses the Discord adapter in `hermes-agent/plugins/platforms/discord/adapter.py`.

Important behavior:

- In guild channels, Hermes normally requires an exact mention.
- Allowed channel filtering is controlled by Discord env vars generated from `HermesAI/.hermes/config.yaml`.
- `DISCORD_*` env vars take precedence over YAML values.
- `DISCORD_AUTO_THREAD=false` must be present in the active Hermes environment if in-channel replies are desired and inherited env vars might otherwise force thread creation.

Current checked YAML has:

```yaml
discord:
  require_mention: true
  allowed_channels: '1497189738124279890,1512048888985682000'
  allowed_thread_ids: '1512048888985682000'
  auto_thread: false
  thread_require_mention: false
  history_backfill: true
  allow_bots: mentions
  history_backfill_limit: 50
```

### RoketPunchaBluu Bridge

Bridge has several routes:

- Slash `/opencode` sends to local OpenCode.
- Mention or DM can send to OpenCode unless a browser prefix is used.
- `/web-llm`, `/chatgpt`, `/claude`, `/gemini`, and `/deepseek` use browser automation.
- `/bridge-model` changes the OpenCode model and persists it in `.active_model.json`.
- Antigravity commands write relay files and wait for `desktop_action_layer.py`.
- `.hermes_prompt` is polled every 3 seconds so Hermes can drop prompts into the Bridge.
- **Web UI Server**: Runs an HTTP server on port 5000 and a WebSocket server on port 5001. Provides a dashboard for submitting queries with a **Research Mode** toggle:
  - **Research Mode ON**: Runs the full multi-cycle `AgentRuntime.run()` engine (planning, tool execution, and reflection).
  - **Research Mode OFF**: Short-circuits the runtime execution loop:
    - Trivial inputs (like `hi`, `ok`, `thanks`, `help`) are detected via regex and answered directly inside the runtime in under 1ms.
    - Complex task inputs run the local planning phase exactly once to launch the browser action (e.g. `BROWSE`) and immediately exit to synthesize the response, bypassing reflection.


OpenCode flow:

```text
Discord prompt
  -> Bridge builds or reuses `.session_id`
  -> if new OpenCode session, inject Hermes memory/user/skills context
  -> opencode.exe run <prompt> --model <MODEL_NAME> --session <id> --attach http://localhost:4099
  -> poll GET /session/<id>/message
  -> extract last assistant text after `step-finish`
  -> send result to Discord
```

Bridge falls back to browser automation if OpenCode fails unless the call was explicitly forced through `/opencode`.

Browser prefixes recognized by Bridge:

```text
web:
browse:
chatgpt:
claude:
gemini:
```

DeepSeek is supported by slash/text browser commands, but it is not currently wired into every older status/help/text-login branch.

### OpenClaw

OpenClaw defaults to a direct API call to Cerebras:

```text
Discord prompt
  -> inject OpenClaw system/context prompt
  -> POST /chat/completions
  -> append response to in-memory session_history
  -> send Discord response
```

OpenClaw falls back to browser automation if the Cerebras call fails or if the prompt is explicitly browser-routed.

OpenClaw browser prefixes:

```text
web:
browse:
chatgpt:
claude:
gemini:
```

OpenClaw has slash commands for `deepseek`, but its browser-prefix fallback does not currently include `deepseek:`.

## Browser Automation

Provider registration is in `discord/browser_automation/browser_manager.py`.

Current providers:

```text
gemini
deepseek
chatgpt
claude
```

Default auto priority is in `discord/browser_automation/config.py`:

```text
gemini, deepseek, chatgpt, claude
```

Manual login:

```text
/login provider: deepseek
/login provider: gemini
/login provider: chatgpt
/login provider: claude
```

Verification:

```text
/verify provider: deepseek
```

Query:

```text
/deepseek prompt: your prompt
/web-llm provider: deepseek prompt: your prompt
```

Local login script:

```powershell
cd "D:\LapSlop brotherhood\Programs\Assistant\discord"
.\discord-openclaw\.venv\Scripts\python.exe .\browser_automation\run_login.py deepseek
```

Sessions are exported to `discord/browser_automation/sessions/<provider>.json`. Conversation registry data is stored in `discord/browser_automation/sessions/sessions_registry.json`.

Known browser-command drift:

- Slash `/login provider: deepseek` works.
- Text `/login deepseek` and text `/web-llm-login deepseek` currently reject DeepSeek because those older text-command branches still only allow `chatgpt`, `claude`, and `gemini`.
- Some `/web-status` loops still omit DeepSeek.

## Antigravity Relay

Antigravity relay is now handled by a live process, not a one-minute cron.

Flow:

```text
Discord command: antigravity <command>
  -> Bridge checks user whitelist
  -> Bridge writes discord/antigravity_in.json with id/status/action/command
  -> desktop_action_layer.py polls every 1 second
  -> desktop_action_layer.py connects to Antigravity DevTools CDP port
  -> it drives the desktop UI
  -> writes discord/antigravity_out.json
  -> Bridge polls output and posts result to Discord
```

Supported actions:

- `prompt`
- `status`
- `new-chat`
- `history`

The relay is still a single active request file. Bridge uses a lock file and retry/re-submit logic, but this is not a real durable multi-item queue.

## Turn State Machine

Shared turn state lives in `discord/network_state.json` and is managed by `discord/state_manager.py`.

Valid turn IDs:

```text
user
gateway
bridge
openclaw
```

Rules:

- `user` means any bot can respond to a user-triggered prompt.
- A bot can respond when the active turn equals its own ID.
- Stale turns expire after 180 seconds.
- Bot-to-bot handoffs are detected only from exact Discord numeric mentions, for example `<@1511680739559739392>`.
- Literal names such as `@RoketPunchaBluu` do not update the turn state.
- After 4 bot-to-bot hops, the state resets to `user`.

Useful commands:

```text
/status-turn
/reset-turn
```

## Hermes Home Caveat

There are two Hermes home paths visible in current code/scripts:

- Bridge/OpenClaw default: `D:\LapSlop brotherhood\Programs\HermesAI\.hermes`
- WebUI `start_all.ps1` sets: `%LOCALAPPDATA%\hermes`

The checked Discord stack `start_all.ps1` computes a PowerShell variable named `$HERMES_HOME`, but it does not export that value as `$env:HERMES_HOME` or inject it into the child command lines. Bridge and OpenClaw therefore rely on their process environment or their Python defaults unless their own `.env` files define `HERMES_HOME`.

In this repo, the local Hermes data directory is `D:\LapSlop brotherhood\Programs\Assistant\HermesAI\.hermes`, while the Python defaults in Bridge/OpenClaw point at `D:\LapSlop brotherhood\Programs\HermesAI\.hermes`.

If Gateway/WebUI behavior does not match Bridge/OpenClaw memory, check `HERMES_HOME` first.

## High-Risk Operational Notes

- Avoid blanket `Stop-Process python.exe`.
- Keep `.env` values synchronized; each component reads its own `.env`.
- Env vars override Hermes Discord YAML.
- Browser UI selectors are brittle by nature. DeepSeek, Gemini, ChatGPT, and Claude can break after web UI updates.
- The Antigravity relay exposes a local automation/RCE surface. It is currently protected by a hardcoded user ID whitelist in Bridge.
- OpenCode must use the native Windows `opencode.exe`, not the npm shell script.
