# Discord Bridge Implementation (OpenCode + discord.py on Windows)

## Production Architecture

A standalone Discord bot that routes Discord messages through an OpenCode
headless server, returning the model's response as Discord messages. Fully
independent of the Hermes gateway — uses its own bot token and OpenCode
model configuration.

```
┌──────────────┐   DM / @mention    ┌──────────────────┐
│   Discord    │ ◄────────────────► │  bridge (main.py) │
│  (RoketPunch │                    │  discord.py bot   │
│   Bluu#5137) │                    └────────┬─────────┘
└──────────────┘                             │
                                             │ subprocess (fire-and-forget)
                                             ▼
                                    ┌──────────────────┐
                                    │ opencode.exe run │
                                    │  --session S     │
                                    │  --attach :4099  │
                                    │  --password ***  │
                                    └────────┬─────────┘
                                             │ (exits immediately)
                                             │
                                    ┌────────▼─────────┐   Poll GET
                                    │  opencode serve   │ ◄──────┐
                                    │  (headless :4099) │        │
                                    └───────────────────┘        │
                                                                 │
                                    ┌────────────────────────────┘
                                    │ sync polling loop
                                    ▼
                            ┌──────────────────┐
                            │ bridge iterates   │
                            │ GET /session/S/   │
                            │ message until     │
                            │ step-finish found │
                            └──────────────────┘
```

## main.py Structure

The bridge is a single-file discord.py bot (~295 lines) organized in stages:

### 1. Configuration & Logging (top)

```python
import os, json, base64, urllib.request, urllib.error, subprocess, asyncio

from dotenv import load_dotenv
import discord

load_dotenv()  # reads .env from CWD

# Logging — file-based, survives pipe/process death
LOGFILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bridge.log")
def log(msg: str) -> None:
    line = f"[{datetime.datetime.now():%H:%M:%S}] {msg}\n"
    with open(LOGFILE, "a") as f:
        f.write(line)
    print(msg, flush=True)

# Config from .env
DISCORD_TOKEN = os.getenv("DISCORD_BOT_TOKEN")
OPENSERVER_URL = os.getenv("OPENSERVER_URL", "http://localhost:4099")
OPENCODE_EXE = os.getenv("OPENCODE_EXE")
OPENCODE_MODEL = os.getenv("OPENCODE_MODEL", "opencode/big-pickle")
SERVER_USER = os.getenv("OPENCODE_SERVER_USERNAME", "opencode")
SERVER_PASS = os.getenv("OPENCODE_SERVER_PASSWORD", "")
CHANNEL_ID = os.getenv("CHANNEL_ID", "")  # empty = respond everywhere
```

⚠️ **`load_dotenv()` CWD trap**: `load_dotenv()` with no argument looks for
`.env` in the **current working directory**, not the script directory. If the
launcher (Task Scheduler, PowerShell Start-Process) doesn't set the working
directory, the bot silently fails with no config. Fix either:
- Pass explicit path: `load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), ".env"))`
- Ensure launcher sets `-WorkingDirectory` to the script dir

### 2. REST API Helpers

```python
def _api_post(path: str, data: dict) -> dict:
    """POST to OpenCode headless server (JSON in, JSON out)."""
    req = urllib.request.Request(
        f"{OPENSERVER_URL}{path}",
        data=json.dumps(data).encode("utf-8"),
        method="POST",
    )
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json, text/plain, */*")
    if SERVER_PASS:
        encoded = base64.b64encode(f"{SERVER_USER}:{SERVER_PASS}".encode()).decode()
        req.add_header("Authorization", f"Basic {encoded}")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        log(f"HTTP {e.code} on POST {path}: {e.read().decode(errors='replace')}")
        raise
    except Exception as e:
        log(f"Error on POST {path}: {e}")
        raise

def _api_get(path: str) -> dict | list:
    """GET from OpenCode headless server."""
    req = urllib.request.Request(f"{OPENSERVER_URL}{path}", method="GET")
    req.add_header("Accept", "application/json, text/plain, */*")
    if SERVER_PASS:
        encoded = base64.b64encode(f"{SERVER_USER}:{SERVER_PASS}".encode()).decode()
        req.add_header("Authorization", f"Basic {encoded}")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read())
```

### 7. Persistent Session (Conversation Memory)

Instead of creating a new session per message (which makes the bot "forget
everything"), the bridge saves one session ID to `.session_id` and reuses it:

```python
SESSION_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".session_id")
_CONTEXT_INJECTED: set = set()  # track which sessions got Hermes context

def load_persistent_session() -> str | None:
    """Read saved session ID from file."""
    if os.path.exists(SESSION_FILE):
        with open(SESSION_FILE) as f:
            sid = f.read().strip()
            if sid:
                # Verify the session still exists on server
                try:
                    _api_get(f"/session/{sid}")
                    return sid
                except:
                    log(f"Saved session {sid} not found on server, creating new")
                    os.remove(SESSION_FILE)
    return None

def save_persistent_session(session_id: str):
    with open(SESSION_FILE, "w") as f:
        f.write(session_id)

def get_or_create_session() -> str:
    """Get existing session or create new one. Updates .session_id file."""
    sid = load_persistent_session()
    if not sid:
        sid = create_session()
        save_persistent_session(sid)
    return sid
```

The `load_persistent_session()` function verifies the session still exists on
the server (via `GET /session/{id}`). If the server was restarted and the
session is gone, it returns `None` so a new session is created. This handles
the "bridge restarted" case gracefully.

### 8. Context Injection (Hermes Personalization)

The bridge reads Hermes' `MEMORY.md`, `USER.md`, and skill descriptions and
injects them as system context **on the first message of a session only**:

```python
def build_system_context(hermes_home: str) -> str:
    parts = []
    for name in ("MEMORY.md", "USER.md"):
        path = os.path.join(hermes_home, "memories", name)
        if os.path.exists(path):
            with open(path) as f:
                parts.append(f"--- {name} ---\n{f.read().strip()}")
    # Read skill descriptions
    skills_dir = os.path.join(hermes_home, "skills")
    if os.path.exists(skills_dir):
        skills_found = []
        for root, dirs, files in os.walk(skills_dir):
            if "SKILL.md" in files:
                # parse frontmatter for name + description
                ...
        parts.append(f"--- Available Skills ---\n{chr(10).join(skills_found)}")
    return "\n\n".join(parts)

async def _process_prompt(sink, prompt, author, source):
    enhanced = prompt
    session_id = get_or_create_session()
    if session_id not in _CONTEXT_INJECTED:
        context = build_system_context(HERMES_HOME)
        enhanced = f"You are an AI assistant helping {author}.\n{context}\n\n---\n\n{prompt}"
        _CONTEXT_INJECTED.add(session_id)
    ...
```

Key design:
- Context is built once at startup and cached (minimal I/O).
- `_CONTEXT_INJECTED` is a set tracking which sessions got the context.
- When the user calls `/session new`, the set is cleared so the next message
  gets fresh context.
- Context includes user identity, environment notes, available skills, and
  communication style preferences.

## .env Configuration

```ini
# Discord
DISCORD_BOT_TOKEN=MTUxMTY4MDczOTU1OTczOTM5Mg...
CHANNEL_ID=                              # empty = anywhere

# OpenCode Headless Server
OPENSERVER_URL=http://localhost:4099
OPENCODE_SERVER_USERNAME=opencode
OPENCODE_SERVER_PASSWORD=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx

# OpenCode Model
OPENCODE_EXE=C:\\Users\\admin\\AppData\\Roaming\\npm\\node_modules\\opencode-ai\\node_modules\\opencode-windows-x64\\bin\\opencode.exe
OPENCODE_MODEL=opencode/big-pickle

# Hermes Context (optional — auto-detects via HERMES_HOME)
HERMES_HOME=D:\\LapSlop brotherhood\\Programs\\HermesAI\\.hermes
```

⚠️ **`write_file` destroys .env secrets** — Never use `write_file` to edit a
`.env` file. The tool masks secrets and writes the sanitized placeholder into
the file, destroying real values. Use `sed` in Git Bash or inline Python:
```python
# Safe inline Python for .env edits
with open(".env") as f:
    lines = f.readlines()
for i, line in enumerate(lines):
    if line.startswith("DISCORD_BOT_TOKEN="):
        lines[i] = f"DISCORD_BOT_TOKEN={new_token}\n"
with open(".env", "w") as f:
    f.writelines(lines)
```
### 3. Session Management, Prompt Dispatch & Response Extraction

```python
def create_session() -> str:
    """Create a new OpenCode session, return its ID."""
    data = _api_post("/session", {"model": OPENCODE_MODEL})
    session_id = data["id"]
    log(f"session created: {session_id}")
    return session_id

def send_prompt(session_id: str, prompt: str) -> bool:
    """Send a prompt via native exe (fire-and-forget). Returns True on success."""
    result = subprocess.run(
        [
            OPENCODE_EXE, "run", prompt,
            "--session", session_id,
            "--attach", OPENSERVER_URL,
            "--password", SERVER_PASS,
            "--model", OPENCODE_MODEL,
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        log(f"opencode exe failed (code {result.returncode}): {result.stderr}")
        return False
    return True

def get_messages(session_id: str) -> list:
    """Fetch all messages from a session."""
    return _api_get(f"/session/{session_id}/message")

def extract_assistant_text(messages: list) -> str | None:
    """Extract the assistant's text response, or None if not ready."""
    for msg in messages:
        info = msg.get("info", {})
        if info.get("role") != "assistant":
            continue
        finished = any(p.get("type") == "step-finish" for p in msg.get("parts", []))
        text = "".join(
            p.get("text", "") for p in msg.get("parts", [])
            if p.get("type") == "text"
        )
        if text and finished:
            return text
    return None
```

### 4. Response Polling Loop

```python
async def wait_for_response(session_id: str, timeout: int = 180) -> str | None:
    """Poll GET /session/{id}/message until assistant step-finish appears."""
    poll_interval = 2
    elapsed = 0
    while elapsed < timeout:
        await asyncio.sleep(poll_interval)
        elapsed += poll_interval
        try:
            messages = await asyncio.to_thread(get_messages, session_id)
            text = extract_assistant_text(messages)
            if text:
                return text
        except Exception as e:
            log(f"poll error: {e}")
    log(f"poll timeout after {timeout}s for session {session_id}")
    return None
```

### 5. Discord Client, Trigger Logic & Slash Commands

```python
intents = discord.Intents.default()
intents.message_content = True

# Slash command framework
tree = discord.app_commands.CommandTree(client)

class OpenCodeBridge(discord.Client):
    async def on_ready(self):
        log(f"logged in as {self.user} (ID {self.user.id})")
        await tree.sync()
        log("Slash commands synced")

    async def on_message(self, message: discord.Message):
        if message.author == self.user:
            return
        if CHANNEL_ID and str(message.channel.id) != CHANNEL_ID:
            return

        prompt = None
        if isinstance(message.channel, discord.DMChannel):
            prompt = message.content
        if message.guild and self.user in message.mentions:
            prompt = message.content
            for m in message.mentions:
                prompt = prompt.replace(f"<@{m.id}>", "").replace(f"<@!{m.id}>", "")
            prompt = prompt.strip()
        PREFIX = "/opencode"
        if message.content.startswith(PREFIX):
            prompt = message.content[len(PREFIX):].strip()
        if not prompt:
            return

        async with message.channel.typing():
            await _process_prompt(
                lambda t: message.channel.send(t),
                prompt, message.author, "message"
            )
```

The actual response loop is factored into a shared function so slash commands
and message handlers use the same logic:

```python
async def _process_prompt(sink, prompt, author, source):
    """Process a prompt via OpenCode. 'sink' is an async callable that
    accepts response text (decouples from Discord channel/followup)."""
    session_id = get_or_create_session()
    ok = await asyncio.to_thread(send_prompt, session_id, prompt)
    if not ok:
        await sink("❌ Failed to send prompt.")
        return
    response = await wait_for_response(session_id)
    if response:
        if len(response) <= 2000:
            await sink(response)
        else:
            for i in range(0, len(response), 1900):
                await sink(response[i:i+1900])
    else:
        await sink("⏱️ No response received (timeout).")
```

### 6. Slash Commands (discord.app_commands)

```python
@tree.command(name="opencode", description="Ask OpenCode to do something")
@app_commands.describe(prompt="What you want OpenCode to do")
async def slash_opencode(interaction: discord.Interaction, prompt: str):
    await interaction.response.defer()
    # Channel guard applies here too
    if CHANNEL_ID and str(interaction.channel_id) != CHANNEL_ID:
        await interaction.followup.send("Not available in this channel.", ephemeral=True)
        return
    await _process_prompt(lambda t: interaction.followup.send(t), prompt, interaction.user, "slash")

@tree.command(name="status", description="Check bridge health")
async def slash_status(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    lines = [f"Uptime: {int(time.time() - START_TIME)}s",
             f"Session: {get_current_session_id()}",
             f"Reused: {_REUSED_SESSION_COUNT} times"]
    try:
        _api_get("/session")  # ping server
        lines.append("Server: ✅ alive")
    except Exception:
        lines.append("Server: ❌ unreachable")
    await interaction.followup.send("\n".join(lines), ephemeral=True)

@tree.command(name="session", description="Manage OpenCode session")
@app_commands.describe(action="'status', 'new', or 'show'")
async def slash_session(interaction: discord.Interaction, action: str):
    await interaction.response.defer(ephemeral=True)
    if action == "new":
        sid = create_session()
        save_persistent_session(sid)
        _CONTEXT_INJECTED.clear()  # reset so next msg gets fresh context
        await interaction.followup.send(f"🔄 New session: `{sid}`")
    elif action == "status":
        await interaction.followup.send(f"Session: `{get_current_session_id()}`")
    elif action == "show":
        msgs = get_messages(get_current_session_id())
        snippets = []
        for m in msgs[-6:]:
            role = m.get("info", {}).get("role", "?")
            text = "".join(p.get("text","") for p in m.get("parts",[]) if p.get("type") == "text")
            snippets.append(f"**{role}:** {text[:200]}")
        await interaction.followup.send("\n".join(snippets) or "No messages.")

@tree.command(name="help", description="List all commands")
async def slash_help(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    cmds = [f"/opencode <prompt> — Send a prompt to OpenCode",
            f"/status — Bridge health",
            f"/session new — Reset conversation",
            f"/session status — Show session ID",
            f"/session show — Recent messages",
            f"/help — This list",
            f"/stop — Shut down the bridge"]
    await interaction.followup.send("```\n" + "\n".join(cmds) + "\n```", ephemeral=True)

@tree.command(name="stop", description="Gracefully stop the bridge")
async def slash_stop(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    await interaction.followup.send("🛑 Stopping bridge...", ephemeral=True)
    await asyncio.sleep(1)  # let followup send before process dies
    sys.exit(0)
```

Key design points:
- **Defer immediately** — OpenCode takes 30-120s, so `response.defer()` prevents timeouts.
- **Callable sink pattern** — both slash and message handlers call the same `_process_prompt(sink, prompt, ...)`. The sink abstracts whether the response goes to `message.channel.send(...)` or `interaction.followup.send(...)`.
- **Ephemeral for control commands** — `/status`, `/session`, `/help`, `/stop` use `ephemeral=True` so only the caller sees the response.
- **`/stop` with 1s sleep** — lets the followup send before `sys.exit(0)` kills the process. Pair with a scheduled task or supervisor for auto-restart.

## Startup Orchestration

### start-bridge.ps1

```powershell
param($Action = "start")

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$LogDir = "$ScriptDir\logs"
$null = New-Item -ItemType Directory -Path $LogDir -Force
$Timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$ServerLog = "$LogDir\server-$Timestamp.log"
$BridgeLog = "$LogDir\bridge-$Timestamp.log"
$ServerPidFile = "$ScriptDir\server.pid"
$BridgePidFile = "$ScriptDir\bridge.pid"

# Source .env
Get-Content "$ScriptDir\.env" | ForEach-Object {
    if ($_ -match "^\s*([^#=]+)=(.*)") {
        $name = $matches[1].Trim()
        $value = $matches[2].Trim()
        if ($value -match "^['""](.*)['""]$") { $value = $matches[1] }
        Set-Item -Path "env:$name" -Value $value
    }
}

# Start opencode server
$server = Start-Process -WindowStyle Hidden -FilePath "C:\Users\admin\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe" `
    -ArgumentList "serve", "--port", "4099", "--print-logs" `
    -RedirectStandardOutput $ServerLog -RedirectStandardError $ServerLog -PassThru
$server.Id | Out-File $ServerPidFile
Write-Host "Server started (PID $($server.Id))"

Start-Sleep 3

# Start bridge
$bridge = Start-Process -WindowStyle Hidden -FilePath "$ScriptDir\.venv\Scripts\python.exe" `
    -ArgumentList "-u", "main.py" `
    -WorkingDirectory $ScriptDir `
    -RedirectStandardOutput $BridgeLog -RedirectStandardError $BridgeLog -PassThru
$bridge.Id | Out-File $BridgePidFile
Write-Host "Bridge started (PID $($bridge.Id))"

Write-Host "---"
Write-Host "bridge log:    $BridgeLog"
Write-Host "server log:    $ServerLog"
Write-Host "runtime log:   $ScriptDir\bridge.log"
```

### stop-bridge.ps1

```powershell
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ServerPidFile = "$ScriptDir\server.pid"
$BridgePidFile = "$ScriptDir\bridge.pid"

if (Test-Path $BridgePidFile) {
    $pid = Get-Content $BridgePidFile
    if ($pid -and (Get-Process -Id $pid -ErrorAction SilentlyContinue)) {
        Stop-Process -Id $pid -Force
        Write-Host "Bridge (PID $pid) stopped"
    }
    Remove-Item $BridgePidFile
}
if (Test-Path $ServerPidFile) {
    $pid = Get-Content $ServerPidFile
    if ($pid -and (Get-Process -Id $pid -ErrorAction SilentlyContinue)) {
        Stop-Process -Id $pid -Force
        Write-Host "Server (PID $pid) stopped"
    }
    Remove-Item $ServerPidFile
}
```

### Task Scheduler (persistence across reboots)

```powershell
schtasks /Create /SC ONLOGON /TN "DiscordBridgeBot" /TR "powershell.exe -ExecutionPolicy Bypass -File \"D:\LapSlop brotherhood\Local\discord-bridge\start-bridge.ps1\"" /DELAY 0000:30 /F
```

Runs as the logged-in user 30 seconds after logon. Requires Administrator
elevation to register.

## Diagnostics Checklist

When the bridge is not responding:

| Check | Command / Method |
|-------|-----------------|
| Is the bridge process alive? | `Get-Process python \| Where-Object { $_.CommandLine -match "main.py" }` |
| Is the server alive? | `Invoke-WebRequest -Uri http://localhost:4099 -TimeoutSec 5` |
| Is the server responding with auth? | `curl -u "opencode:password" http://localhost:4099/session` |
| Does the token work? | Run bridge interactively in foreground with `timeout 15` |
| Debug log | `Get-Content D:\...\discord-bridge\bridge.log -Tail 30` |
| Task Scheduler status | `schtasks /Query /TN "DiscordBridgeBot" \| findstr DiscordBridgeBot` |

## Common Failure Patterns

| Symptom | Root Cause | Fix |
|---------|-----------|-----|
| Bot starts but ignores all messages | Missing `message_content` intent in Discord Developer Portal | Enable "Message Content Intent" under Bot → Privileged Gateway Intents |
| Bot produces WinError193 | Pointing at npm shell script instead of native exe | Use `opencode-windows-x64\bin\opencode.exe` or `opencode.cmd` |
| Bot starts then exits silently | `.env` not loaded (wrong CWD) | Pass explicit path to `load_dotenv()` or set launcher `-WorkingDirectory` |
| "LoginFailure" on startup | Invalid/revoked Discord token | Generate new token in Discord Developer Portal |
| Bot sees message but no response | OpenCode server not running or wrong auth | Check server PID, test REST API with curl, verify password |
| Bot responds initially, then goes silent | Server process wedged (port open but not responding) | Kill all procs on port, restart server: `taskkill //F //PID <pid>` then restart |
| Bot works, then dies after shell exits | Git-bash background process lacks persistence | Use PowerShell `Start-Process` instead of `terminal(background=true)` |
| `/stop` kills bridge but Task Scheduler restarts | Missing `/stop` in the command — expected | Pair `/stop` with `restart` action in `start-bridge.ps1` for auto-recovery |
| `.env` has correct password but auth fails | OpenCode server started without `--password` flag (unrecognized) | Server reads pass from `OPENCODE_SERVER_PASSWORD` env var — no flag needed |
| Responses are stale/from previous session | Not creating a new session per message | Always `POST /session` fresh for each incoming message |

## File-Based Hermes-to-Channel Bridge

When Hermes (separate DM session) needs to inject messages into the bridge's
Discord channel, the file-watcher pattern bypasses the "gateway bot not in server"
problem. Write to a file; the bridge polls and dispatches.

### Watcher Implementation

```python
HERMES_PROMPT_FILE = os.path.join(SCRIPT_DIR, ".hermes_prompt")
_LAST_PROMPT_MTIME = 0

async def watch_hermes_prompts():
    \"\"\"Poll .hermes_prompt for prompts from external sources.\"\"\"
    await client.wait_until_ready()
    channel = client.get_channel(int(os.environ["CHANNEL_ID"]))
    if not channel:
        log(f"[Hermes watcher] Channel not found, disabled")
        return
    global _LAST_PROMPT_MTIME
    while not client.is_closed():
        if os.path.exists(HERMES_PROMPT_FILE):
            mtime = os.path.getmtime(HERMES_PROMPT_FILE)
            if mtime > _LAST_PROMPT_MTIME:
                with open(HERMES_PROMPT_FILE) as f:
                    prompt = f.read().strip()
                open(HERMES_PROMPT_FILE, "w").close()
                _LAST_PROMPT_MTIME = time.time()
                if prompt:
                    log(f"[Hermes watcher] Received: {prompt[:60]}...")
                    await _process_prompt(
                        lambda t: channel.send(t),
                        prompt, "Hermes", "hermes"
                    )
        await asyncio.sleep(3)
```

⚠️ **Must be started in `on_ready` or `setup_hook`** — see the discord.py 2.0+
async startup pitfall below. Starting it in `__main__` with `client.loop.create_task()`
raises `AttributeError`.

### Invocation from Hermes

```bash
# Terminal — write prompt, bridge picks it up within 3s
echo "implement a sorting algorithm in Rust" > "D:/path/to/discord-bridge/.hermes_prompt"
```

The prompt flows through the same `_process_prompt()` handler used by slash
commands and message triggers, so context injection, session management, and
response polling all work identically.

### Full Channel Flow

```
User says something in #general → bridge processes via OpenCode → response in #general
User DMs Hermes: "Roket said X, your turn"
Hermes writes to .hermes_prompt from terminal
Bridge watcher detects new mtime → reads → clears → dispatches to OpenCode
OpenCode responds → bridge sends to #general
User sees both agents in the channel
```

## discord.py 2.0+ Async Startup

discord.py 2.0+ removed direct access to `client.loop` from outside async
contexts. Attempting `client.loop.create_task()` in a module-level `if __name__`
block raises:

```
AttributeError: loop attribute cannot be accessed in non-async contexts.
```

### Fix

Start background tasks inside `on_ready` or `setup_hook`:

```python
# Option A: on_ready
@client.event
async def on_ready():
    log(f"Logged in as {client.user}")
    client.loop.create_task(watch_hermes_prompts())  # OK
    await tree.sync()

# Option B: setup_hook (discord.Client subclass)
class BridgeBot(discord.Client):
    async def setup_hook(self):
        self.loop.create_task(watch_hermes_prompts())  # OK
```

### Duplicate `on_ready` Hazard

A single `@client.event` per event type is expected, but **multiple `on_ready`
handlers are allowed** — they all fire. If you refactor startup logic and
accidentally leave the old `on_ready` handler, both run:

- Old handler: does NOT start the watcher
- New handler: starts the watcher
- Result: only one watcher runs (pure luck), tree syncs twice, confusing logs

**Always remove the old handler** when relocating startup logic.

## Channel ID vs Guild ID

`client.get_channel()` returns `None` when passed a **guild ID** instead of a
**text channel ID**, even though both are 18-19 digit snowflakes.

Discord URL format: `https://discord.com/channels/<guild_id>/<channel_id>`
`CHANNEL_ID` in `.env` must be the **second number** (the channel).

### Discovery Script

Add this under `tree.sync()` in `on_ready` to print available channels:

```python
for guild in client.guilds:
    log(f"Guild: {guild.name} (ID: {guild.id})")
    for ch in guild.text_channels:
        log(f"  #{ch.name} (ID: {ch.id})")
```

If the bot is in the guild but `get_channel()` returns None, the ID is almost
certainly the guild ID, not a channel ID.
