# Discord Bridge Stack

This directory contains RoketPunchaBluu, the local Bridge bot. The current Bridge is not only an OpenCode wrapper; it also owns browser LLM automation commands, Antigravity relay commands, model switching, turn-state commands, and a Hermes prompt file watcher.

For the full current system workflow, see `../../CURRENT-WORKFLOW.md`.

## Main Files

| File | Purpose |
|---|---|
| `main.py` | Discord bot entrypoint for RoketPunchaBluu. |
| `start_all.ps1` | Starts/stops Gateway, Bridge/OpenCode server, OpenClaw, and Desktop Action Layer. |
| `start-bridge.ps1` | Starts the OpenCode server on port `4099` and then starts `main.py`. |
| `stop-bridge.ps1` | Stops Bridge and the OpenCode server. |
| `opencode_helper.py` | Standalone helper for Hermes or scripts to query OpenCode through the headless server. |
| `.env` | Bridge secrets and OpenCode configuration. Do not commit. |
| `.session_id` | Persistent OpenCode session ID used by Bridge. |
| `.hermes_prompt` | File watched by Bridge so Hermes can dispatch prompts to OpenCode. |

## Setup

1. Create a Discord bot and enable Message Content Intent.
2. Create or refresh `.env`.
3. Ensure the Bridge venv has dependencies installed:

```powershell
cd "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge"
.\.venv\Scripts\pip.exe install -r requirements.txt
```

4. Ensure `OPENCODE_EXE` points to the native Windows executable, not the npm shell script:

```text
C:\Users\admin\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe
```

## Start And Stop

Start the full stack:

```powershell
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1"
```

Stop the full stack:

```powershell
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1" -Stop
```

Start only the Bridge/OpenCode server stack:

```powershell
cd "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge"
.\start-bridge.ps1
```

## Current Slash Commands

Bridge commands:

```text
/opencode
/bridge-model
/status
/session
/help
/stop
```

Browser automation commands:

```text
/web-llm
/chatgpt
/claude
/gemini
/deepseek
/web-llm-status
/web-session
/web-llm-login
/web-llm-session
/login
/verify
/new-chat
/invalidate
/web-status
```

Antigravity commands:

```text
/antigravity-model
/antigravity-status
/antigravity-history
/antigravity-new-chat
```

Turn-state commands:

```text
/reset-turn
/status-turn
```

## Message Triggers

Bridge responds to:

- DMs
- direct bot mentions
- `/opencode` text prefix
- slash `/opencode`
- text `/web-llm`, `/chatgpt`, `/claude`, `/gemini`, `/deepseek`
- prompts written to `.hermes_prompt`

When a user message arrives, Bridge resets the shared turn state to `user`. Bot messages only proceed if `state_manager.check_turn("bridge")` allows it.

## OpenCode Flow

```text
Discord prompt
  -> create or reuse `.session_id`
  -> inject Hermes context only when creating a new OpenCode session
  -> run opencode.exe run ... --session <id> --attach http://localhost:4099
  -> poll /session/<id>/message
  -> send the final assistant text to Discord
```

The Bridge can fall back to browser automation when OpenCode fails. Explicit `/opencode` requests force OpenCode.

## Browser Automation Providers

Registered providers are:

```text
gemini
deepseek
chatgpt
claude
```

Use slash `/login provider:deepseek` for DeepSeek. Older text fallback commands still reject DeepSeek in some branches.

## Antigravity Relay

Bridge writes requests to:

```text
D:\LapSlop brotherhood\Programs\Assistant\discord\antigravity_in.json
```

`discord/desktop_action_layer.py` polls that file every second, drives the Antigravity desktop app through Chromium CDP, then writes:

```text
D:\LapSlop brotherhood\Programs\Assistant\discord\antigravity_out.json
```

The relay is protected by a hardcoded Discord user ID whitelist in `main.py`.

## Operational Notes

- Do not blanket-kill `python.exe`; target by command-line pattern or use `start_all.ps1 -Stop`.
- The OpenCode server runs on port `4099`.
- `load_dotenv(override=True)` means the Bridge `.env` wins over inherited process env.
- Browser session state lives under `discord/browser_automation/sessions`.
- `HERMES_HOME` must be checked if memory differs between Gateway/WebUI and Bridge/OpenClaw.
