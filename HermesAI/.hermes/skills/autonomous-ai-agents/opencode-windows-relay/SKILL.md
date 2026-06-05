---
name: opencode-windows-relay
description: "Windows-specific OpenCode relay/sidecar pitfalls, env unset patterns, and provider patching."
version: 1.4.0
author: Hermes Agent + user
license: MIT
platforms: [windows]
metadata:
  hermes:
    tags: [OpenCode, Windows, Relay, Sidecar, Debugging]
    related_skills: [opencode, hermes-agent]
---

# OpenCode Windows Relay

Covers Windows-specific Windows Desktop sidecar autodiscovery collision,
unset patterns for `opencode run`, provider-normalization fixes, and the
confirmed cloud path for `/opencode/*` aliases on Windows.

## When to Load

- User mentions "Bridge", "opencode/big-pickle", "opencode not responding"
- OpenCode is being launched from Hermes on Windows
- Desktop sidecar or port 50372 errors appear
- Model slug like `deepseek-v4-flash-free` 422s on thinking params

## Trigger Conditions

1. `gateway.log` shows "no matching session" before port bind
2. `OPENCODE_CLIENT` / `OPENCODE_SERVER_*` env vars present from Windows Desktop
3. `_is_deepseek_thinking_model` returning True for flash/free models
4. `normalize_opencode_model_id` not stripping vendor prefixes (`opencode/`, `zen/`)

## Fixed Issues

- Windows Desktop sidecar autodiscovery overrides `unset` and forces CLI
  into relay mode. Path A killed the relaunched until Desktop restarts.
- The "thinking" flag on DeepSeek flash/free models triggers 422.
- Vendor-prefixed model IDs did not normalize consistently.

## Required Patches

After the first `opencode-zen` install, verify these two are patched:

1. `plugins/model-providers/opencode-zen/__init__.py`
   - Add an exclusion guard before `_is_deepseek_thinking_model`
     for `deepseek-v4-flash-free` and "free" tier names.
2. `hermes_cli/models.py` near `normalize_opencode_model_id`
   - Strip `opencode/`, `opencode-zen/`, `zen/`, `go/`, `opencode-go/`
     before any slug comparison.

Verification:

```bash
deepseek-v4-flash-free → False for thinking ✓
opencode/deepseek-v4-flash-free → deepseek-v4-flash-free ✓
provider opencode-zen registered with alias opencode ✓
api-mode resolves to chat_completions ✓
```

## Stable Unset Pattern (Windows)

Use the full env block before every `opencode run`:

```bash
unset OPENCODE_CLIENT OPENCODE_SERVER_USERNAME OPENCODE_SERVER_PASSWORD OPENCODE_SERVER_HOST OPENCODE_SERVER_PORT
opencode run '...' --model opencode/deepseek-v4-flash-free
```

`hermes-agent` already shortcuts this, but in manual runs the full block
is safer. On Windows, hand that as one cmd.exe command or a here-doc.

## Provider Routing

Hermes → Discord → session → `opencode/*` → `opencode-zen` cloud provider:
no patch required, but Hermes needs `OPENCODE_ZEN_API_KEY` in `.env`.

Cloud auth:

```bash
curl -s https://opencode.ai/zen/v1/chat/completions \
  -H "Authorization: Bearer $OPENCODE_ZEN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"deepseek-v4-flash-free","messages":[{"role":"user","content":"OK"}]}'
```

Expected: HTTP 200 with cost 0.

## Hermes Gateway Restart

On Windows, commands that touch `config.yaml` need an actual gateway reload:

- Preferred: `hermes gateway restart`
- PowerShell backup: `Get-Content .../gateway.pid`, stop old process,
  start via `gateway-service/Hermes_Gateway.cmd`
- After restart: check `logs/gateway.log` for "discord connected" and
  "opencode-zen".

## Hermes Config Sync

`hermes-agent` writes to the source tree; the running gateway reads from
`.hermes/`. Mirror the provider change if they diverge:

```yaml
# live .hermes/config.yaml
model:
  provider: opencode-zen
  base_url: https://opencode.ai/zen/v1
  default: opencode/deepseek-v4-flash-free
```

Same `OPENCODE_ZEN_API_KEY` in `.env` as the one passed to smoke test.

## Recommended Next Steps

1. Patch the two files above; verify with 10/10 checks.
2. Smoke-test `curl` with `OPENCODE_ZEN_API_KEY`.
3. Restart the Hermes gateway; confirm Discord connected.
4. Smoke-test a Discord DM.

## Discord Bridge Diagnosis

A standalone Discord bridge (`D:\LapSlop brotherhood\Local\discord-bridge\`) runs OpenCode as a
subprocess for each Discord message. It is independent of the Hermes gateway.

### Silent Bridge Checklist

If the bridge Python process is running but Discord never sees a reply:

1. **Token validity** — The bridge `.env` has `DISCORD_BOT_TOKEN`. If the bot starts but
   produces no output at all (not even "Logged in as ..."), the token is wrong or
   **Message Content Intent** is disabled in Discord Developer Portal.
   Fix: enable `MESSAGE CONTENT INTENT` under Bot → Privileged Gateway Intents.
2. **Process isolation** — Git-bash background processes (`terminal(background=true)`)
   die when the bash session ends. Use PowerShell `Start-Process` for persistence:
   ```powershell
   Start-Process -FilePath "<venv>/Scripts/python.exe" -ArgumentList "-u","main.py" -WorkingDirectory "<bridge-dir>"
   ```
3. **Unbuffered check** — Run with `python -u main.py` so startup errors print immediately
   instead of getting lost in buffered stdout.
4. **Separate bot, separate token** — The bridge uses a *different* Discord bot token
   than the Hermes gateway. Both bots must have Message Content Intent enabled.
5. **Two separate process trees** — The Hermes gateway and Discord bridge are independent.
   Check each separately:
   - Gateway: look for `python.exe -m hermes_cli.main gateway run`
   - Bridge: look for `python.exe main.py` under the bridge directory
6. **Output-buffering false negative** — A running async Discord bot may show zero
   stdout through the terminal() tool's pipe even when the bot is healthy and connected.
   The event loop consumes startup output (e.g. `print("Logged in as...")`) then goes
   quiet. If a synchronous `timeout 15` test confirms login, the background process is
   likely working. DM the bot on Discord to verify — don't treat empty
   `process(action='poll')` output as evidence of failure.

7. **`load_dotenv()` CWD dependency** — `load_dotenv()` with no path argument looks
   for `.env` in the **current working directory**, not the script's directory. If a
   service manager, scheduler, or terminal background launcher starts the script from
   a different CWD, the env vars will be silently missing and the bot may fail or exit
   with a generic error.
   Fix: either pass an explicit path (`load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), ".env"))`) or
   ensure the launcher sets the working directory to the script dir. In PowerShell:
   `Start-Process ... -WorkingDirectory "<bridge-dir>"`.

8. **File logging (definitive debug method)** — When background process stdout
   capture returns 0 lines or inconsistent output (item 6), add a file-based
   logging function that writes to a known path. This bypasses all pipe/buffer/stderr
   capture issues and survives crashes:
   ```python
   import datetime
   LOGFILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bridge.log")
   def log(msg):
       line = f"[{datetime.datetime.now():%H:%M:%S}] {msg}\n"
       with open(LOGFILE, "a") as f:
           f.write(line)
       print(msg, flush=True)  # also print in case pipe is working

   log("bridge starting")  # use log() instead of print()
   ```
   Add `log()` calls at every decision point (on_ready, on_message entry, prompt
   detection, API errors, response received). Then monitor the file:
   ```bash
   tail -f D:/path/to/bridge/bridge.log
   ```
   On Windows, `tail` is available in Git Bash. The log file survives process
   crashes because `write()` flushes each line immediately.

9. **`.env` token corruption via `write_file`** — The Hermes `write_file` tool
   masks secrets before displaying output AND sometimes writes the masked
   placeholder string (e.g. `***` or `MTUxMT...HDJQ`) literally into the file,
   destroying the real token.  **Never use `write_file` to create or edit any
   `.env` file.**  Always use terminal with sed, echo, or PowerShell:
   ```bash
   # Git Bash — safe
   sed -i 's/^DISCORD_BOT_TOKEN=.**             "DISCORD_BOT_TOKEN=/ .env
   ```
   ```powershell
   # PowerShell — safe
   (Get-Content .env) -replace '^DISCORD_BOT_TOKEN=.*', 'DISCORD_BOT_TOKEN=<real-token>' | Set-Content .env
   ```
   **Recovery:** Regenerate the Discord bot token from the Developer Portal
   (https://discord.com/developers/applications → Bot → Reset Token).

### Native Binary Resolution (npm shell-script trap)

The npm-installed `opencode` at the npm bin root is a **POSIX shell script** (`#!/bin/sh`):

```
C:\Users\<user>\AppData\Roaming\npm\opencode  →  POSIX shell script, ASCII text executable
```

On Windows, `asyncio.create_subprocess_exec()` cannot execute this — it raises
`OSError [WinError 193] "%1 is not a valid Win32 application"`. The actual
native Windows executable lives under the **platform-specific package** inside
`opencode-ai`:

```
C:\Users\<user>\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe
```

To find it programmatically from a script:

```python
import subprocess, json
# Check which platform package is installed
result = subprocess.run(["npm", "ls", "opencode-ai", "--json"], capture_output=True, text=True)
tree = json.loads(result.stdout)
# The optionalDependencies key tells you the platform-specific package
```

When using `create_subprocess_exec()` from Python, pass the **native exe path** or the `opencode.cmd` wrapper.

**ALTERNATIVE — the `.cmd` wrapper works too:** The npm bin directory also contains
`opencode.cmd` (Windows CMD wrapper), which `create_subprocess_exec` CAN execute
natively — `.cmd` files are a valid Win32 executable format. Use this if the full
platform-specific exe path is cumbersome to resolve:

```python
OPENCODE_CMD = os.path.expandvars(r"%APPDATA%\npm\opencode.cmd")
```

The `.cmd` wrapper internally resolves to the same native exe. It avoids the
WinError 193 trap while being easier to locate programmatically.

**Never** pass the npm bin shell script (`opencode` without extension) — that's
the one that raises WinError 193.

### `opencode run --attach` Is Fire-and-Forget

When you send a prompt with `--attach`, the OpenCode exe connects to the
headless server, submits the message, then **exits immediately** — it does NOT
block waiting for the model to finish generating. The response is stored
server-side and accessible via the REST API.

This matters for Discord bridges, service integrations, or any code that runs
`opencode run --attach` and expects the stdout to contain the model's reply.

### REST API Polling Workaround

For reliable headless use, bypass `opencode run` entirely and use the
headless server's HTTP API:

1. **Start the server** (if not already running):
   ```
   opencode serve --port 4099
   ```

2. **Create a session** via REST:
   ```python
   POST /session
   {"model": "opencode/big-pickle"}
   # → {"id": "ses_abc123", ...}
   ```

3. **Send the prompt** via the native exe with `--session` and `--attach`:
   ```
   opencode.exe run "your prompt" \
     --model opencode/big-pickle \
     --session ses_abc123 \
     --attach http://localhost:4099 \
     --password <OPENCODE_SERVER_PASSWORD>
   ```
   (The exe sends the message and exits — the server processes it.)

4. **Poll for the response** via REST:
   ```python
   GET /session/{sessionID}/message
   # → [{"info": {"role": "assistant"}, "parts": [{"type": "text", "text": "..."}, {"type": "step-finish"}]}]
   ```

5. **Authentication**: The server requires HTTP Basic Auth for REST endpoints.
   Pass the `Authorization: Basic <base64>` header for REST calls and
   `--password <pass>` (or env `OPENCODE_SERVER_PASSWORD`) for the exe.

The REST endpoints known to work:
| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/session` | POST | Create a new session |
| `/session` | GET | List sessions |
| `/session/{id}` | GET | Get session details |
| `/session/{id}/message` | GET | Get conversation messages |

Use this pattern instead of `opencode run --attach` whenever you need to
reliably capture the model's full response from an automated pipeline.

### Config Location Sync

Hermes source edits (in the git repo) and the running gateway's config (in `.hermes/`)
can diverge. If a provider/model change doesn't take effect after restart:

1. Find the live config path from `logs/gateway.log` — look for "Session storage: ..."
2. Verify the live `config.yaml` has the expected provider/model/API key
3. Sync any mismatches before restarting

On this machine:
- Source code: `D:\LapSlop brotherhood\Programs\HermesAI\hermes-agent\`
- Live config: `D:\LapSlop brotherhood\Programs\HermesAI\.hermes\`
- Gateway service: `D:\LapSlop brotherhood\Programs\HermesAI\.hermes\gateway-service\Hermes_Gateway.cmd`
- Auth state: `D:\LapSlop brotherhood\Programs\HermesAI\.hermes\gateway_state.json`

### Windows Process Persistence

| Launch method | Survives session exit? |
|--------------|----------------------|
| Git-bash `terminal(background=true)` | No — dies when bash exits |
| `Start-Process` from PowerShell | Yes — fully detached |
| `Hermes_Gateway.cmd` via `Start-Process` | Yes — fully detached |
| `pythonw.exe` (windowless Python) | Yes — no console dependency |

Rule: on Windows, use `Start-Process` or `pythonw.exe` for any service that
needs to outlive the current shell session.

### Discord Bridge Bot Trigger Modes

A Discord bridge that routes messages through OpenCode can support three
trigger modes. The choice depends on whether the bot interacts in guild
channels, DMs, or both.

| Mode | Detection | Best For |
|------|-----------|----------|
| **@mention** | `message.mentions.any()` or `message.content.startswith(bot_mention)` | Public channels — user mentions the bot explicitly |
| **Prefix command** | `message.content.startswith("/opencode ")` | Channels with other traffic — scoped opt-in |
| **DM auto-trigger** | `isinstance(message.channel, discord.DMChannel)` | Private DMs — no prefix needed, every message is a prompt |

The three modes can be combined with an OR check. Prefix + @mention are the
most common pair. DM auto-trigger is usually standalone (if you're in a DM
with the bot, you're already opting in).

Implementation sketch:

```python
async def trigger_check(message: discord.Message) -> str | None:
    """Return the extracted prompt text if triggered, else None."""

    # 1) DM auto-trigger — no prefix needed
    if isinstance(message.channel, discord.DMChannel):
        return message.content  # the whole DM is the prompt

    # 2) @mention — e.g. "<@1511680739559739392> write a poem"
    if message.guild and bot_user in message.mentions:
        prompt = message.content
        for mention in message.mentions:
            prompt = prompt.replace(f"<@{mention.id}>", "").strip()
            prompt = prompt.replace(f"<@!{mention.id}>", "").strip()
        return prompt if prompt else None

    # 3) Prefix — e.g. "/opencode write a poem"
    PREFIX = "/opencode"
    if message.content.startswith(PREFIX):
        return message.content[len(PREFIX):].strip() or None

    return None
```

⚠️ **Channel/user guard**: If the bridge is meant for a specific guild channel,
add a guard early:

```python
CHANNEL_ID = os.environ.get("CHANNEL_ID", "")
if CHANNEL_ID and str(message.channel.id) != CHANNEL_ID:
    return  # wrong channel, ignore
```

When `CHANNEL_ID` is empty/unset, the guard is skipped and the bot responds
to any matching trigger in any context.

### Server Password Credential Hygiene

When the bridge launches an `opencode.exe` subprocess, the server password
(`OPENCODE_SERVER_PASSWORD`) authenticates the child with the headless server.

**Do NOT** pass the password through the child's environment variables to
avoid leaking secrets to forked processes, log scraping, or crash dumps.
Instead, pass it explicitly as a CLI argument that the exe consumes and
discards:

```python
# OK — password passed as argument, not inherited by children
subprocess.run([
    OPENCODE_EXE, "run", prompt,
    "--session", session_id,
    "--attach", SERVER_URL,
    "--password", SERVER_PASS,       # ← explicit, not env
    "--model", model,
], ...)

# NOT OK — leaks to all subprocess descendants and log dumps
env = os.environ.copy()
env["OPENCODE_SERVER_PASSWORD"] = SERVER_PASS   # ← avoid this
subprocess.run([...], env=env)
```

If you must set env for the child (e.g. the exe requires it), strip it
after the subprocess returns. The `--password` flag is preferred because
OpenCode's native exe accepts it cleanly.

### Bridge Startup Orchestration (Windows)

For a production Discord bridge, orchestrate the two processes (headless
server + bridge bot) together:

**Directory structure:**
```
discord-bridge/
├── main.py              # Discord bridge bot
├── .env                 # All configuration (token, server URL, model, passwords)
├── start-bridge.ps1     # Launches server + bridge, waits for readiness
├── stop-bridge.ps1      # Kills both processes via PID files
├── register-task.ps1    # Registers Windows Scheduled Task for auto-start
├── SETUP.md             # Full documentation
├── bridge.log           # Runtime log (file-based, survives crashes)
└── .venv/               # Python virtualenv (discord.py, python-dotenv)
```

**`start-bridge.ps1` pattern** (PowerShell required for process persistence):
```powershell
# read .env, launch opencode serve in background, wait for port, launch main.py
$env:OPENCODE_SERVER_PASSWORD = ...
$server = Start-Process -WindowStyle Hidden -FilePath "opencode.exe" `
  -ArgumentList "serve --port 4099" -PassThru
$server.Id | Out-File "$PSScriptRoot\server.pid"

# wait for port to be ready
Start-Sleep 3

$bridge = Start-Process -WindowStyle Hidden -FilePath "$PSScriptRoot\.venv\Scripts\python.exe" `
  -ArgumentList "-u", "main.py" -WorkingDirectory $PSScriptRoot -PassThru
$bridge.Id | Out-File "$PSScriptRoot\bridge.pid"
```

**Persistence via Task Scheduler:**
```powershell
# Register: starts at user logon, runs as current user (needs Admin elevation, UAC)
schtasks /Create /SC ONLOGON /TN "DiscordBridgeBot" /TR "powershell.exe -ExecutionPolicy Bypass -File \"%CD%\start-bridge.ps1\"" /DELAY 0000:30

# Check status
schtasks /Query /TN "DiscordBridgeBot"

# Unregister
schtasks /Delete /TN "DiscordBridgeBot" /F
```

Registration requires **Administrator elevation** (UAC dialog). The task
does not need to run as admin — it runs as the logged-in user's session.

**Verification:** After startup, DM the bot. If no response:
1. Check `bridge.log` for startup errors, token validity, API call traces
2. Check if `opencode serve` is listening: `curl http://localhost:4099/session` with Basic auth
3. Verify `.env` is in the script's CWD (the `load_dotenv()` CWD dependency mentioned above)
4. Check Task Scheduler event logs for launch failures

### discord.py 2.0+ Async Startup (Background Tasks)

discord.py 2.0+ deprecates accessing `client.loop` in non-async contexts.
Starting background tasks via `client.loop.create_task()` in the module-level
`__main__` block raises:

```
AttributeError: loop attribute cannot be accessed in non-async contexts.
```

**Fix:** Start background tasks inside `on_ready`:

```python
@client.event
async def on_ready():
    await tree.sync()
    client.loop.create_task(my_background_watcher())  # OK here
```

Or via `setup_hook` (the newer approach):

```python
class MyBot(discord.Client):
    async def setup_hook(self):
        self.loop.create_task(my_background_watcher())  # OK here
```

⚠️ **Duplicate `on_ready` hazard:** Having multiple `@client.event` handlers for
`on_ready` causes ALL of them to fire, not just the last one. If you refactor
and accidentally leave the old one, your startup logic (sync, watcher creation)
runs twice. Remove the old handler when moving to the new one.

### Channel ID vs Guild ID

The `.env` variable `CHANNEL_ID` must be a **text channel ID**, not a guild
(server) ID. The two IDs look identical (both 18-19 digit snowflakes) but
`client.get_channel()` returns `None` when passed a guild ID.

**How to find the channel ID:** Enable "Developer Mode" in Discord → right-click
the channel → "Copy ID". Or use the bot to enumerate channels on startup:

```python
@client.event
async def on_ready():
    for guild in client.guilds:
        print(f"Guild: {guild.name} (ID: {guild.id})")
        for channel in guild.text_channels:
            print(f"  #{channel.name} (ID: {channel.id})")
```

**Common mistake:** Setting `CHANNEL_ID` to the guild ID because that's the
number visible in the Discord URL format `https://discord.com/channels/<guild>/<channel>`.
Always verify it's the second number (the channel ID).

### File-Based Hermes-to-Channel Bridge (`.hermes_prompt` Watcher)

When Hermes (separate bot/DM) needs to push messages into the Discord bridge's
channel, a file-based IPC pattern avoids threading complications with
discord.py's async event loop:

```python
HERMES_PROMPT_FILE = os.path.join(SCRIPT_DIR, ".hermes_prompt")
_LAST_PROMPT_MTIME = 0

async def watch_hermes_prompts():
    \"\"\"Poll .hermes_prompt file for prompts from external sources.\"\"\"
    await client.wait_until_ready()
    channel = client.get_channel(int(os.environ["CHANNEL_ID"]))
    if not channel:
        log(f"[Hermes watcher] Channel {os.environ.get('CHANNEL_ID')} not found, disabled")
        return
    global _LAST_PROMPT_MTIME
    while not client.is_closed():
        if os.path.exists(HERMES_PROMPT_FILE):
            mtime = os.path.getmtime(HERMES_PROMPT_FILE)
            if mtime > _LAST_PROMPT_MTIME:
                with open(HERMES_PROMPT_FILE, "r") as f:
                    prompt = f.read().strip()
                # Clear immediately to prevent re-read
                open(HERMES_PROMPT_FILE, "w").close()
                _LAST_PROMPT_MTIME = time.time()
                if prompt:
                    log(f"[Hermes watcher] Received: {prompt[:60]}...")
                    await _process_prompt(
                        lambda t: channel.send(t),
                        prompt, "Hermes", "hermes"
                    )
        await asyncio.sleep(3)

# Start in on_ready
@client.event
async def on_ready():
    client.loop.create_task(watch_hermes_prompts())
```

**How it works:**
1. Hermes (or any external system) writes a prompt to `.hermes_prompt`
2. The bridge's watcher task polls the file every 3s
3. On detecting a new mtime, it reads the prompt and clears the file
4. The prompt is dispatched through `_process_prompt()` (same as slash/message)
5. The response is sent to the configured `CHANNEL_ID`

**Key design choices:**
- **mtime comparison** avoids re-processing stale prompts after a restart
- **File clearing** happens before dispatching so a crash during dispatch doesn't
  cause infinite re-processing on restart
- **3-second poll** is a reasonable balance between latency and CPU usage
- **Same processing function** as slash/message handlers — reuse the same
  context injection, session management, and response polling
- **Started in `on_ready`** (not `__main__` block) because it needs
  `client.wait_until_ready()` and the channel object to be resolved

**Flow (dual-agent conversation in a channel):**

```
User says something in #general → bridge responds via OpenCode
User DMs Hermes: "Roket said X, your turn"
Hermes writes prompt to .hermes_prompt via terminal
Bridge watcher picks it up → dispatches to OpenCode → sends response to channel
User sees both agents conversing in the channel
```

### Context Injection (Hermes Personalization)

The Discord bridge reads Hermes' persistent memory and injects it into every
prompt sent to OpenCode.  This gives the coding model the same personalization
that Hermes has — user preferences, environment knowledge, available skill
descriptions.

**Injected at startup and cached (no per-message I/O):**

| Source | Contents | Estimated size |
|--------|----------|---------------|
| `MEMORY.md` | Environment notes, path quirks, operational knowledge | ~2KB |
| `USER.md` | User identity, preferences, communication style | ~1KB |
| Skills dir | All SKILL.md descriptions (80+) with category tags | ~1KB |

**Implementation sketch:**

```python
def build_system_context(hermes_home: str) -> str:
    parts = []
    for name in ("MEMORY.md", "USER.md"):
        path = os.path.join(hermes_home, "memories", name)
        if os.path.exists(path):
            with open(path) as f:
                parts.append(f"--- {name} ---\n{f.read().strip()}")
    skills_dir = os.path.join(hermes_home, "skills")
    # ... read skill SKILL.md frontmatter for descriptions ...
    return "\n\n".join(parts)
```

The context is wrapped around each user prompt:

```
You are an AI assistant helping user '<name>'.
The following is context Hermes has about them...

--- MEMORY.md ---
... environment notes ...

--- USER.md ---
... preferences ...

--- Available Skills ---
...

---

User's message: <raw input>
```

This enables `HERMES_HOME` config in `.env`:

```ini
HERMES_HOME=D:\LapSlop brotherhood\Programs\HermesAI\.hermes
```

### opencode_helper.py (Hermes-to-OpenCode CLI)

A thin CLI wrapper that lets Hermes delegate code generation to the same
headless OpenCode server used by the Discord bridge.  No Discord dependency.

Usage from Hermes terminal:

```bash
cd "D:\LapSlop brotherhood\Local\discord-bridge" && \
  .venv\Scripts\python.exe opencode_helper.py "implement a binary search tree"
```

Or piped:

```bash
echo "write a Python CLI weather tool" | \
  .venv\Scripts\python.exe D:\LapSlop brotherhood\Local\discord-bridge\opencode_helper.py
```

The helper reads `.env` (same config as the Discord bridge), creates a session
via REST API, dispatches via the native exe, polls for the response, and prints
to stdout.  Exit 0 = success, 1 = error (diagnostics on stderr).

This is the preferred Hermes-to-OpenCode path as of June 2026 — it avoids the
`opencode run` shell script trap and shares server state with the Discord
bridge (warm model, existing session infrastructure).

## Related Skills

- `opencode` — default OpenCode CLI usage
- `hermes-agent` — provider config, gateway control

## Reference Files

- `references/machine-config-paths.md` — exact paths for Hermes, OpenCode,
  and the Discord bridge on this specific machine
- `references/rest-api-polling-pattern.md` — full reproduction recipe, Python
  code, and troubleshooting for the REST API + native exe hybrid workflow
- `references/discord-bridge-implementation.md` — complete production bridge
  architecture, `main.py` structure, all trigger modes, startup/stop scripts,
  diagnostics checklist, and end-to-end verification flow
