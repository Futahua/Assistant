# Collaborative Bot Network, Turn State, And Antigravity Relay

This document describes the current shared turn-state machine and Antigravity relay implementation.

## 1. Network Participants

The Discord network uses three bot turn IDs plus a separate desktop action process:

| Runtime | Turn ID | Code | Role |
|---|---|---|---|
| Im Minkook / Hermes Gateway | `gateway` | `hermes_cli.main gateway run` | Main orchestrator and Hermes Discord gateway. |
| RoketPunchaBluu / Bridge | `bridge` | `discord-bridge/main.py` | OpenCode, browser LLM automation, Antigravity relay owner. |
| OpenClaw / FASHION | `openclaw` | `discord-openclaw/main.py` | Cerebras model bot with browser automation fallback. |
| Desktop Action Layer | none | `desktop_action_layer.py` | Polls relay files and drives Antigravity desktop UI through CDP. |

## 2. Turn State Machine

Turn state is implemented in `discord/state_manager.py` and persisted to:

```text
discord/network_state.json
```

State schema:

```json
{
  "active_turn": "user",
  "requester": "user",
  "last_updated": 1780630069.8042717,
  "hop_count": 0
}
```

Valid `active_turn` values:

```text
user
gateway
bridge
openclaw
```

Rules:

- `user` means any bot may respond to a human-triggered prompt.
- A bot may respond when `active_turn` equals its own turn ID.
- Stale non-user turns expire after 180 seconds.
- Bot-to-bot handoffs increment `hop_count`.
- After 4 bot-to-bot hops, the state resets to `user`.
- State writes use temp-file plus `os.fsync()` plus `os.replace()`.
- Reads/writes retry on transient Windows file sharing errors.
- Corrupt JSON is auto-repaired back to a default state.

## 3. Mention-Based Handoff

`state_manager.transition_by_response(response_text, sender_name)` scans the bot response for exact Discord numeric mentions:

```text
<@1511680739559739392>
<@!1511680739559739392>
```

The first recognized bot mention wins. Literal names such as `@FASHION`, `@RoketPunchaBluu`, or `Im Minkook` do not cause a handoff.

Known IDs:

| Bot | Discord ID | Turn ID |
|---|---:|---|
| Im Minkook | `1497085263288074350` | `gateway` |
| RoketPunchaBluu | `1511680739559739392` | `bridge` |
| OpenClaw / FASHION | `1512128614777360454` | `openclaw` |

Useful Discord commands:

```text
/status-turn
/reset-turn
```

## 4. Antigravity Relay

The Antigravity relay currently uses two JSON files plus a live desktop action process.

Relay files:

```text
discord/antigravity_in.json
discord/antigravity_out.json
discord/.antigravity.lock
```

Bridge relay handler:

```text
discord/discord-bridge/main.py
```

Desktop executor:

```text
discord/desktop_action_layer.py
```

### Current Flow

```text
Discord user
  -> sends "antigravity <command>" or Bridge Antigravity slash command
  -> Bridge checks hardcoded user whitelist
  -> Bridge writes antigravity_in.json with id/status/action/command
  -> Desktop Action Layer polls every 1 second
  -> Desktop Action Layer reads Antigravity DevToolsActivePort
  -> connects to Antigravity through Chromium CDP
  -> drives the desktop app UI
  -> writes antigravity_out.json
  -> Bridge polls output and posts result to Discord
```

### Input Schema

```json
{
  "id": "1780630358.979185",
  "status": "pending",
  "action": "prompt",
  "command": "explain this code",
  "timestamp": 1780630358.9797928
}
```

Supported `action` values:

```text
prompt
status
new-chat
history
```

### Output Schema

Success:

```json
{
  "id": "1780630358.979185",
  "status": "completed",
  "output": "Antigravity response text",
  "timestamp": 1780630412.35
}
```

Failure:

```json
{
  "id": "1780630358.979185",
  "status": "failed",
  "error": "Error message",
  "timestamp": 1780630412.35
}
```

## 5. Relay Commands

Text command:

```text
antigravity <command>
```

Slash commands:

```text
/antigravity-status
/antigravity-history
/antigravity-new-chat
/antigravity-model
```

The Bridge auto-detects special text commands:

```text
antigravity status
antigravity history
antigravity transcript
antigravity new-chat
antigravity reset
```

## 6. Current Risks And Limits

### Single Active Request File

The relay still uses one input file and one output file. Bridge has a lock file plus retry/re-submit logic if another request overwrites the pending request, but this is not a durable multi-item queue.

Better future design: one file per request in a `requests/` directory, or a real queue/database.

### Desktop UI Dependency

`desktop_action_layer.py` depends on the Antigravity desktop app exposing a Chromium DevTools port at:

```text
C:\Users\admin\AppData\Roaming\Antigravity\DevToolsActivePort
```

If Antigravity is closed or changes its DOM selectors, relay actions fail.

### Security Boundary

Antigravity commands can drive a local desktop coding assistant. Bridge currently protects this path with a hardcoded Discord user ID whitelist. If Discord access or the bot token is compromised, this is a sensitive local automation surface.

### Timeout Behavior

Bridge waits up to `RELAY_MAX_WAIT` seconds for a response. The desktop action layer may wait longer internally for Antigravity generation. Long-running or blocked UI actions can still stall practical execution.
