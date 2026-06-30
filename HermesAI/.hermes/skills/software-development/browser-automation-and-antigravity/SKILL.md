---
name: browser-automation-and-antigravity
description: "Browser & Antigravity control: interact with web LLMs (ChatGPT, Claude, Gemini, DeepSeek) and send automation instructions to the local Antigravity desktop editor."
version: 1.0.0
author: Antigravity Agent
license: MIT
platforms: [windows]
metadata:
  hermes:
    tags: [Browser, Automation, Playwright, ChatGPT, Claude, Gemini, DeepSeek, Antigravity, Desktop]
---

# Browser Automation & Antigravity Controls

This skill equips the agent with capabilities to route reasoning tasks through web-based LLMs (to leverage frontier intelligence) and to control the local `Antigravity.exe` desktop editor application.

## 🌐 Web LLM Automation (ChatGPT, Claude, Gemini, DeepSeek)

When local execution models lack the reasoning depth for complex architectural planning, debugging, or code generation, you can delegate queries to web-based LLMs via browser automation.

### Available Shorthand Commands
* `/chatgpt <prompt> [file] [session]` — Query ChatGPT.
* `/claude <prompt> [file] [session]` — Query Claude.
* `/gemini <prompt> [file] [session]` — Query Gemini.
* `/deepseek <prompt> [file] [session]` — Query DeepSeek (always automatically enables **DeepThink/R1** reasoning mode).

### Web Session Management (`/web-session`)
Web chat sessions are registered locally. You can reuse, inspect, and manage them:
* `/web-session list <provider>` — List all registered sessions for a provider.
* `/web-session switch <provider> <session_id>` — Switch active tab to a specific session.
* `/web-session rename <provider> <session_id> <new_name>` — Give a friendly name to a session.
* `/web-session delete <provider> <session_id>` — Remove a session from the registry.
* `/web-session new <provider>` — Start a clean chat session.
* `/web-session history <provider> <session_id>` — Extract the complete turn transcript of a session. (Transcripts >1800 chars are sent as a `.md` file attachment).

---

## 🖥️ Antigravity Desktop Application Control

You can delegate complex, long-horizon coding and workspace refactoring tasks directly to the active `Antigravity.exe` workspace editor running on the host system.

### Relay Protocol
Pings prefixed with `antigravity ` are processed by a local daemon (`desktop_action_layer.py`), which connects to the editor's dynamic DevTools debugging port, insert/types the command into the workspace command bar, triggers execution, and relays the response back.

### Available Commands
* `antigravity <instruction>` — Send an instruction to the local Antigravity agent (e.g. `antigravity refactor the websocket manager`).
* `/antigravity-model` — Switch the model preset used by the local Antigravity agent.
* `/antigravity-status` — Retrieve DevTools port, connection status, and health indicators of the Antigravity application.
* `/antigravity-history` — Extract the active workspace conversation transcript.
* `/antigravity-new-chat` — Restart/clear the active Antigravity session context.
