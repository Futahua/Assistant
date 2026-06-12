# Assistant Bot Network: Handoff & User Manual

This is the user-facing manual for the local Discord assistant network.

For the code-verified technical workflow, see `CURRENT-WORKFLOW.md`. If this manual and `CURRENT-WORKFLOW.md` ever disagree, trust `CURRENT-WORKFLOW.md` first and then re-check the code.

## 1. Runtime Components

The current stack has four local runtime components:

| Component | What it does | Primary entrypoint |
|---|---|---|
| Im Minkook / Hermes Gateway | Planning, orchestration, tools, memory, and Discord gateway routing. | `hermes_cli.main gateway run` |
| RoketPunchaBluu / Bridge | Local OpenCode execution, browser LLM automation, Antigravity relay, and Hermes prompt file watcher. | `discord/discord-bridge/main.py` |
| OpenClaw / FASHION | Fast Cerebras-backed assistant with browser automation fallback. | `discord/discord-openclaw/main.py` |
| Desktop Action Layer | Drives the Antigravity desktop app through Chromium DevTools CDP. | `discord/desktop_action_layer.py` |

## 2. Start And Stop

Run from PowerShell:

```powershell
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1"
```

Stop everything:

```powershell
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1" -Stop
```

Restart one component:

```powershell
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1" -Bot Bridge
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1" -Bot OpenClaw
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1" -Bot Gateway
```

Keep watch and restart crashed components:

```powershell
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1" -Monitor
```

## 3. How To Use The Bots

### Hermes Gateway

Use Im Minkook for planning, research, multi-step work, and tool orchestration.

Typical trigger:

```text
@Im Minkook explain/fix/build ...
```

Hermes normally requires a mention in server channels. DMs are handled by the gateway directly.

### RoketPunchaBluu Bridge

Use RoketPunchaBluu for local execution, OpenCode, browser LLM automation, and Antigravity relay.

Useful commands:

```text
/opencode prompt: write or modify code
/bridge-model
/status
/session action:new
/session action:status
/session action:show
/web-llm provider:deepseek prompt: your prompt
/chatgpt prompt: your prompt
/claude prompt: your prompt
/gemini prompt: your prompt
/deepseek prompt: your prompt
/login provider:deepseek
/verify provider:deepseek
/new-chat provider:deepseek
/invalidate provider:deepseek
/web-session action:list provider:deepseek
/web-status
/antigravity-status
/antigravity-history
/antigravity-new-chat
/antigravity-model
/status-turn
/reset-turn
```

Bridge also responds to DMs, direct mentions, and `/opencode` text prefixes.

### OpenClaw

Use OpenClaw for fast model responses through Cerebras, with browser automation fallback.

Useful commands:

```text
/openclaw prompt: your prompt
/openclaw-model
/web-llm provider:auto prompt: your prompt
/deepseek prompt: your prompt
/login provider:deepseek
/verify provider:deepseek
/status
/session action:new
/status-turn
/reset-turn
```

## 4. Browser LLM Automation

Current browser providers:

```text
gemini
deepseek
chatgpt
claude
```

Manual login opens a visible Chromium window on the host machine and saves session state to:

```text
D:\LapSlop brotherhood\Programs\Assistant\discord\browser_automation\sessions
```

DeepSeek login:

```text
/login provider:deepseek
```

Then verify:

```text
/verify provider:deepseek
```

Then query:

```text
/deepseek prompt: your prompt
```

Known caveat: use slash `/login provider:deepseek`. Older text-command fallbacks such as `/web-llm-login deepseek` still reject DeepSeek in current code.

## 5. Antigravity Relay

Bridge accepts Antigravity requests and writes them to relay files under `D:\LapSlop brotherhood\Programs\Assistant\discord`.

The Desktop Action Layer polls the relay once per second and controls the Antigravity desktop app through its DevTools port.

Use:

```text
antigravity your command here
/antigravity-status
/antigravity-history
/antigravity-new-chat
/antigravity-model
```

Only the hardcoded whitelisted Discord user ID in Bridge can run Antigravity relay commands.

## 6. Troubleshooting

### Bot Offline

Restart the stack:

```powershell
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\start_all.ps1"
```

### Bot Online But Silent

Check:

- Discord Message Content Intent is enabled.
- The message is in an allowed channel.
- The bot was mentioned if the bot requires mentions.
- The shared turn state is not stuck.

Reset turn state:

```text
/reset-turn
```

Check turn state:

```text
/status-turn
```

### Browser LLM Says Login Required

Run:

```text
/login provider:deepseek
/verify provider:deepseek
```

Replace `deepseek` with `gemini`, `chatgpt`, or `claude` as needed.

### OpenCode Fails

Check that the OpenCode server is running on port `4099`. The Bridge startup script starts it and verifies `POST /session`.

Do not point `OPENCODE_EXE` at the npm shell script. It must point at the native Windows `opencode.exe`.

### Do Not Kill All Python

The stack uses several `python.exe` processes, often paired as a venv launcher and spawned worker. Stop by command-line pattern or use `start_all.ps1 -Stop`.

### Memory Looks Wrong

Check `HERMES_HOME`. Bridge/OpenClaw default to:

```text
D:\LapSlop brotherhood\Programs\HermesAI\.hermes
```

Some WebUI scripts set:

```text
%LOCALAPPDATA%\hermes
```

If Gateway/WebUI and Bridge/OpenClaw disagree about memory, this is the first thing to verify.

## 7. Web UI Dashboard & Research Mode

The Bridge service hosts a local Web UI dashboard for submitting tasks and visualizing the agent's progress in real-time.

*   **URL**: `http://localhost:5000` (or `http://<lan-ip>:5000` on your local network/Tailscale)
*   **WebSocket Port**: `5001` (used for real-time streaming)

### Research Mode Toggle
*   **Research Mode ON** (Default): The agent performs complete multi-step deep research, planning search queries, extracting web pages, reflecting on gathered evidence, and resolving conflicts before compiling a final answer.
*   **Research Mode OFF**: Useful for quick questions or direct browser automation tasks.
    *   **Simple Phrases**: Inputs like `hi`, `ok`, `thanks`, `help` bypass the planning engine and respond instantly in under 1 millisecond with direct synthesized responses.
    *   **Browser Tasks**: Tasks like `go to github` run the planning phase exactly once, execute the browser action (e.g., BROWSE), and exit immediately, skipping further search or reflection cycles.

