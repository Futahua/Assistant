---
name: opencode-desktop-relay
description: "Route prompts through OpenCode Desktop via the dedicated tool."
version: 2.0.0
author: Hermes Agent + user
license: MIT
platforms: [windows]
metadata:
  hermes:
    tags: [OpenCode, Desktop, Relay, Windows, Automation]
    related_skills: [opencode, opencode-windows-relay]
    depends_on: []
---

# OpenCode Desktop Relay

Controls the OpenCode desktop app through a relay file system. An always-running
`opencode_action_layer.py` process monitors `opencode_in.json`, executes prompts
via the OpenCode headless server, and writes results to `opencode_out.json`.

## CRITICAL RULE — DO NOT BYPASS

When the user asks you to run something on OpenCode Desktop, you **MUST** use
the `opencode_relay_prompt` tool. **DO NOT** use `write_file`, `terminal`,
`patch`, or any other tool as a substitute. The relay exists to isolate work
on the remote OpenCode instance. Writing files or running commands locally
defeats the purpose.

The `opencode_relay_prompt` tool accepts one parameter:
- `prompt` (string, required) — the prompt to send to OpenCode Desktop

It returns the full text response from OpenCode. If it fails, report the
error to the user — do not fall back to local tooling.

## When to Use

- The user explicitly says "OpenCode", "OpenCode Desktop", or "use the relay"
- The user asks you to write code that should be isolated from the local environment
- You need to chain multiple prompts through OpenCode Desktop

## Procedure

1. Call `opencode_relay_prompt` with the user's prompt text
2. Return the response verbatim to the user
3. For multi-step tasks, call the tool again for each step

## Pitfalls

- The OpenCode headless server (`opencode serve`) must be running on port 4099
- The Action Layer process must be running. Verify with:
  ```powershell
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like '*opencode_action_layer.py*' }
  ```
- If the action layer is down, start it:
  ```powershell
  Start-Process -FilePath "D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge\.venv\Scripts\python.exe" -ArgumentList "opencode_action_layer.py" -WorkingDirectory "D:\LapSlop brotherhood\Programs\Assistant\discord"
  ```
- The relay is a single-request queue — concurrent requests overwrite each other
- Timeout is 300 seconds. If it fires, the model took too long or the action layer is dead.
