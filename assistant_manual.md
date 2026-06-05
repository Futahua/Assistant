# Assistant Bot Network: Handoff & User Manual

Welcome to your personal AI development network! This network brings together three specialized AI assistants inside Discord to help write, run, test, and debug code right from your chat workspace.

---

## 1. Meet Your Assistant Team

You have three distinct AI helpers at your disposal. They work side-by-side in your Discord channel:

### 🤖 Im Minkook (Hermes Gateway)
* **Who she is:** Your high-capability orchestrator and project executor.
* **What she does:** Hermes is designed for multi-step programming tasks. She can write complex programs, run terminal commands inside isolated virtual environments, manage local files, search the web, and even coordinate subagents.
* **How to talk to her:** Mention her (`@Im Minkook`) or send her a direct message (DM).

### ⚡ OpenClaw
* **Who he is:** A fast, direct chat companion.
* **What he does:** Powered by Cerebras (super fast) or OpenRouter (flexible), OpenClaw is perfect for quick explanations, syntax queries, and coding ideas.
* **How to talk to him:** Just type directly in the designated channel (no mention needed) or use his slash commands.

### 🔗 RoketPunchaBluu (Bridge Bot)
* **Who she is:** Your interactive bridge to local execution.
* **What she does:** She connects your Discord channel directly to **OpenCode** (a local server running on your computer), allowing you to run code locally and return the results directly to chat.
* **How to talk to her:** Type directly in the designated channel or mention her.

---

## 2. Quick-Start Guide (Running the Bots)

All the control files are stored in `D:\LapSlop brotherhood\Programs\Assistant\`.

### How to Start the Team
1. Open **PowerShell** (search for it in the Windows Start menu).
2. Run this command to start all three bots:
   ```powershell
   powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord-bridge\start_all.ps1"
   ```
3. You will see confirmation text:
   ```text
   === Starting all bots ===
     -> Im Minkook (Gateway) started
     -> RoketPunchaBluu (Bridge) started
     -> OpenClaw started
   ```

### How to Stop the Team
When you are done coding and want to turn off the bots, run:
```powershell
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord-bridge\start_all.ps1" -Stop
```

### How to Reconfigure or Update Keys
If an API key expires, or you want to configure a new Discord bot token, run the setup helper:
```powershell
powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord-bridge\setup_helper.ps1"
```
*Simply follow the on-screen prompts to update keys or check dependencies.*

---

## 3. Interaction & Commands Guide

### OpenClaw Commands
* `/openclaw-model` — Change the AI model OpenClaw is using. If a model starts running slowly or gets deprecated, use this to switch to a different provider.

### Bridge Bot Commands
* `/bridge-model` — Switch the local execution model (defaults to `opencode/big-pickle`).

### Hermes Gateway Features
* **Web UI Access:** Hermes has a visual dashboard. You can access it by opening your browser and visiting `http://127.0.0.1:9119/sessions`.
* **Dynamic Soul:** You can shape Hermes's behavior by modifying the soul file located at `D:\LapSlop brotherhood\Programs\Assistant\HermesAI\.hermes\SOUL.md`.

---

## 4. Troubleshooting Checklist

If something isn't working as expected, here are the most common solutions:

### Problem 1: A bot is showing "Offline" in Discord
* **Fix:** The background process might have crashed or was closed. Run the startup script again to bring them back online:
  ```powershell
  powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord-bridge\start_all.ps1"
  ```

### Problem 2: API Keys failed or "Quota Exceeded" errors
* **Fix:** Open the configuration helper to replace or verify your keys:
  ```powershell
  powershell -File "D:\LapSlop brotherhood\Programs\Assistant\discord-bridge\setup_helper.ps1"
  ```
  Choose **`[4] Configure All 3 Bots`** or select a specific bot to update its credentials.

### Problem 3: A bot is online but not responding to messages
* **Fix:** Ensure **Message Content Intent** is enabled:
  1. Go to the [Discord Developer Portal](https://discord.com/developers/applications).
  2. Select your bot.
  3. Navigate to the **Bot** tab on the left.
  4. Scroll down to **Privileged Gateway Intents** and ensure **Message Content Intent** is toggled **ON** (Blue).
  5. Save changes and restart the bot.
