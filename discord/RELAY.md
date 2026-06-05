# Antigravity Command Relay System

The Antigravity Command Relay allows Discord users and other bots in the collaborative agent network to directly run shell commands or queries on the host machine using the Antigravity AI agent.

---

## Architecture Overview

The relay operates asynchronously via a file-based queue to ensure loose coupling between the Discord event loop and the Antigravity execution context.

```
[ Discord Channel ]
       │
       ▼ (User sends "antigravity <command>")
┌──────────────────────────┐
│   discord-bridge bot     │
└──────────┬───────────────┘
           │
           │ 1. Writes request to
           ▼
┌──────────────────────────┐
│   antigravity_in.json    │
└──────────┬───────────────┘
           │
           │ 2. Polled by
           ▼
┌──────────────────────────┐
│    Antigravity Cron      │ (Runs every minute)
└──────────┬───────────────┘
           │
           │ 3. Executes command & writes result to
           ▼
┌──────────────────────────┐
│   antigravity_out.json   │
└──────────┬───────────────┘
           │
           │ 4. Read by polling loop in
           ▼
┌──────────────────────────┐
│   discord-bridge bot     │
└──────────┬───────────────┘
           │
           ▼ (Replies to Discord)
[ Discord Channel ]
```

---

## File System Locations

All relay files are located in the parent `discord/` directory:

1. **Input Queue File**: `D:\LapSlop brotherhood\Programs\Assistant\discord\antigravity_in.json`
   - Written by the Discord bridge.
   - Format:
     ```json
     {
       "id": "1780612345.67",
       "status": "pending",
       "command": "git status",
       "timestamp": 1780612345.67
     }
     ```
   - Updated to `status: "completed"` by Antigravity once done.

2. **Output Response File**: `D:\LapSlop brotherhood\Programs\Assistant\discord\antigravity_out.json`
   - Written by the Antigravity agent.
   - Format:
     ```json
     {
       "id": "1780612345.67",
       "status": "completed",
       "output": "<command stdout, stderr or answer>",
       "timestamp": 1780612350.12
     }
     ```

---

## Bridge Implementation

The relay is triggered inside [main.py](file:///D:/LapSlop%20brotherhood/Programs/Assistant/discord/discord-bridge/main.py) via `check_and_handle_relay(prompt, send_func)`.
- If the incoming message content (or slash command prompt) starts with `antigravity ` (case-insensitive), it intercepts the execution.
- It parses the remaining text as the command, generates a unique timestamp-based request ID, writes it to `antigravity_in.json`, and enters a polling loop checking `antigravity_out.json` every 2 seconds (up to 120 seconds max).
- Once the output is resolved, it posts the response back to Discord.

---

## Antigravity Polling Agent

The Antigravity agent runs a recurring cron task (`*/1 * * * *`) that executes a checklist:
1. Reads `antigravity_in.json`.
2. If `"status": "pending"`, it extracts `"command"`.
3. Evaluates the command:
   - If it looks like a shell command (e.g. `git status`, `pip list`, `dir`), it executes it using system shell tools.
   - If it is a question or prompt, it reasons about it and produces an answer.
4. Writes the output to `antigravity_out.json` with `status: "completed"`.
5. Updates `antigravity_in.json` status to `"completed"`.

---

## How to Trigger the Relay

You can trigger the relay in three ways:

1. **Mentions**: Ping the bridge bot with the command.
   ```
   <@1511680739559739392> antigravity git status
   ```
   *(Ensure you use the exact Discord mention format `<@1511680739559739392>` rather than plain text `@Roket` or `@RoketPunchaBluu` so the turn machine detects the state handoff).*

2. **Slash Command**: Use the `/opencode` slash command:
   ```
   /opencode prompt: antigravity pip list
   ```

3. **Direct Messages (DMs)**: Send a DM directly to the bridge bot:
   ```
   antigravity git log -n 5
   ```
