# Web Agent — Requirements & Full Specification

> This document is the single source of truth for the web agent feature.
> Feed this entire file (plus the codebase notes below) to any AI for implementation.

---

## Overview

The bridge bot (RoketPunchaBluu) runs a persistent visible Chromium window for browser automation.
The `/web-do` command spawns an autonomous web agent that browses the web to complete a task.
The agent needs a reliable LLM "brain" to decide what action to take each step.

---

## Codebase Layout (key files)

| File | Purpose |
|------|---------|
| `discord/browser_automation/agent_controller.py` | The agent logic — `web_do()`, skill functions, AX tree, prompt building |
| `discord/browser_automation/browser_manager.py` | Chromium lifecycle, page/context management, `get_agent_page()`, `web_do_login()` |
| `discord/browser_automation/config.py` | `BrowserConfig` dataclass — all env-var-driven settings |
| `discord/discord-bridge/main.py` | Discord bot — slash commands, message handlers, `/web-do` entry point |
| `discord/browser_automation/session_manager.py` | Session persistence, login flow, context creation for providers |
| `discord/browser_automation/stealth.py` | Anti-detection JS, `STEALTH_ARGS`, `apply_stealth()` |

---

## Requirements

### R1 — Auto-start on boot ⭐
- The bridge + Chromium must start automatically when Windows boots
- Must run hidden (no console window visible to the user)
- Must restart automatically if it crashes
- Chromium must launch with a visible window (`headless=false`)
- **Implementation**: Windows scheduled task running `start_bridge.ps1` (or a new wrapper script) at system startup
- The wrapper must ensure `pwsh` runs hidden: `Start-Process pwsh -WindowStyle Hidden -ArgumentList "-File start_bridge.ps1"`

### R2 — Cookie persistence (no daily re-login)
- Agent must not lose cookies on bridge restart or machine reboot
- Save storage state (cookies + localStorage) for the agent context after every `/web-do` run
   - File: `browser_mgr.config.sessions_dir / "agent_session.json"`
   - Use Playwright's `context.storage_state()` to save
- On agent page creation, if the file exists, load it with `browser.new_context(storage_state=path)`
- For the 4 LLM provider contexts (chatgpt, claude, gemini, deepseek), save their storage states on bridge shutdown (`BrowserManager.stop()`) and restore on startup
- This is already partially implemented in `get_agent_page()` — the `agent_session.json` load path exists for the incognito context. What's missing:
  - Auto-save after every `web_do()` completion
  - Auto-save provider context cookies on `stop()`
  - Auto-load provider context cookies in `start()`

### R3 — Reliable LLM brain (agent decision-maker) ⭐
The agent's decision LLM must not depend on browser-based chat sessions.
The fallback chain in `call_llm()` inside `agent_controller.py`:

1. **OpenCode server** (localhost:4099) — PRIMARY
   - The bridge already sends prompts to OpenCode via `create_session()` and polls `get_messages()`
   - Reuse the same pattern: `urllib.request` POST to `{OPENSERVER_URL}/session`, poll until response
   - The agent decision prompt is ~1000 tokens — well within OpenCode's context
   - No browser tabs, no sessions expiring, works immediately

2. **Browser LLMs** (DeepSeek / ChatGPT / Gemini / Claude) — FALLBACK
   - If OpenCode server is unreachable, use `browser_mgr.query("auto", combined)` as before
   - "auto" picks best healthy provider from priority: `["gemini", "deepseek", "chatgpt", "claude"]`

3. **Direct API key** (AGENT_LLM_API_KEY/URL) — TERTIARY
   - Already implemented in `call_llm()` Path A — just needs env vars set

**Current bug**: `call_llm()` only has Path A (direct API) and Path B (browser query).  
**Fix needed**: Add Path C — OpenCode server — between A and B.

### R4 — Autonomous research (brain decides when to browse)
- When a user asks a question in Discord, the bot should decide: "I know this" → answer directly, or "I need to look this up" → trigger `/web-do`
- This decision happens in OpenCode (the brain) — the user's prompt goes to OpenCode first
- If the agent gets stuck (blocked by CAPTCHA, can't find info, login wall), it asks the user a clarifying question
  - The agent should NOT silently fail — it should say "I found X but Y was blocked. What should I do?"
  - The user responds, and the agent continues from where it left off

### R5 — Persistent context (multi-task memory) ⭐ CRUCIAL
The agent must remember what it did across runs. Key behaviors:
- "Find the price again" should reuse the last session / URL instead of starting from scratch
- Maintain a persistent "notebook" per domain/objective
- Extend the existing `agent_experience.json` (used for block tracking) to store:
  - Last successful answer per domain/query
  - URLs that worked (skip search navigation next time)
  - Failed approaches to avoid repeating
- Checkpoints already exist for crash recovery (`agent_checkpoint.json`) — a "session memory" file should persist across *completed* runs too
- On subsequent runs for similar objectives, the agent should check its notebook first before navigating anywhere

### R6 — Live status message (edited in-place in Discord)
- Single Discord message that gets edited with each progress update — NOT one message per step
- The message should feel like streaming output

Example:
```
🤖 Step 3/20 — Searching Google for "best python library"...
   ⏱️ 12s elapsed
```
Then the same message gets edited:
```
🤖 Step 4/20 — Clicking search result #1...
   ⏱️ 18s elapsed
```
Then finally:
```
✅ Done — Found: httpx is the best library...
   ⏱️ 22s elapsed | Confidence: high
```

**Implementation**: In `main.py`, store the initial `followup.send()` message object, then call `edit_original_response()` per progress update (or `edit()` on the stored message for followups).

### R7 — Screenshots on error
- When the agent hits an error, CAPTCHA, or unexpected page state, `page.screenshot()` and save to `config.screenshots_dir`
- Include the screenshot path in the final report
- The user can open the screenshot to see what the browser was looking at

### R8 — Download forwarding
- If the agent triggers a file download (PDF, CSV, image), auto-detect it and upload to Discord
- The existing download tracking in `browser_manager.py` (via `session_manager.browser_download_handler`) already watches the downloads directory
- Forward the downloaded file alongside the agent's answer

---

## Implementation Order

| # | Req | Why first |
|---|-----|-----------|
| 1 | **R3** — OpenCode brain | Unblocks everything — agent can't do multi-step tasks without a reliable LLM |
| 2 | **R5** — Persistent memory | Most impactful for daily use — remembers past results |
| 3 | **R6** — Live status updates | User experience — no more staring at silence |
| 4 | **R2** — Cookie persistence | Sessions survive restarts without manual re-login |
| 5 | **R1** — Auto-start on boot | Machine reboots don't break the setup |
| 6 | **R7** — Screenshots on error | Debugging aid for when things go wrong |
| 7 | **R8** — Download forwarding | File downloads are useful but not critical |

---

## Key Technical Details (for external AI implementors)

### How `call_llm()` currently works
File: `discord/browser_automation/agent_controller.py`

```python
async def call_llm(messages, browser_mgr, cancel_token=None) -> dict:
    # Path A: Direct API (requires AGENT_LLM_API_KEY + AGENT_LLM_API_URL)
    if cfg.agent_llm_api_key and cfg.agent_llm_api_url:
        try:
            # POST to OpenAI-compatible endpoint, return parsed response
        except:
            pass

    # Path B: Browser LLM fallback (currently used)
    from .browser_manager import BrowserManager
    combined = messages[0]["content"] + "\n\n---\n\n" + messages[1]["content"]
    result = await browser_mgr.query("auto", combined)
    # Returns {"tool": "...", "params": {...}}
```

**Fix needed**: Add Path C between A and B that sends the decision prompt to the OpenCode server.

### How OpenCode server communication works (from `main.py`)
```python
# Create a session
def create_session():
    req = urllib.request.Request(
        f"{OPENSERVER_URL}/session",
        data=json.dumps({"model": MODEL_NAME}).encode(),
        headers={"Content-Type": "application/json", ...auth...},
        method="POST",
    )
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read())["session_id"]

# Get messages (poll for response)
def get_messages(session_id):
    req = urllib.request.Request(f"{OPENSERVER_URL}/session/{session_id}/messages", ...)
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read())
```

The response format is `[{"role": "user"|"assistant", "content": "..."}]`.
The assistant's last message content is the LLM response.

### How `get_agent_page()` currently works
File: `discord/browser_automation/browser_manager.py`

```python
async def get_agent_page(self, objective: str = "") -> Page:
    # 1. Check if objective mentions chatgpt.com / claude.ai / gemini.google.com / chat.deepseek.com
    #    If yes → reuse that provider's context (already logged in)
    # 2. Otherwise → create/use dedicated incognito context
    #    If agent_session.json exists → load storage state from it
```

### How `progress_cb` works
In `main.py` slash handler:
```python
status_msg = None  # store reference for editing

async def send_progress(msg: str):
    nonlocal status_msg
    if status_msg is None:
        status_msg = await interaction.followup.send(msg, ephemeral=False)
    else:
        await status_msg.edit(content=msg)
```

Passed to `web_do(objective, browser_mgr, cancel_token=..., progress_cb=send_progress)`.

### Key config values
```python
agent_max_steps: int = 20        # BROWSER_AGENT_MAX_STEPS
agent_time_budget: float = 300.0  # BROWSER_AGENT_TIME_BUDGET (seconds)
```

### Key anti-patterns (must NOT do)
1. Never use `wait_until="networkidle"` — Amazon/Google never reach it
2. Never let `inject_refs()` and `extract_accessibility_tree()` succeed independently — always pair them in one try/except
3. Never import `browser_manager` at module level in `agent_controller.py` — circular import
4. Always use `params.get("key", default)` not `params["key"]`
5. Never call `taskkill /IM chrome.exe` during startup — only in shutdown signal handlers

---

## Current Branch & Commit
- Branch: `feat/web-agent`
- Latest commit: `7433778` — implemented all Branched.txt spec (agent_controller.py, browser_manager.py changes, main.py commands, config.py fields)
- Provider reuse fix applied on top (working tree, not committed)

## Files Already Modified (baseline)
- `discord/browser_automation/agent_controller.py` — full file (~1060 lines)
- `discord/browser_automation/browser_manager.py` — +199 lines (get_agent_page, web_do_login/logout, stale cleanup, signal handlers)
- `discord/browser_automation/config.py` — +26 lines (5 agent fields)
- `discord/discord-bridge/main.py` — +284 lines (7 slash commands, text command, help text)
