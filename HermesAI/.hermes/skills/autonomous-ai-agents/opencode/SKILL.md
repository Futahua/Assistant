---
name: opencode
description: "Delegate coding to OpenCode CLI (features, PR review). Absorbs opencode-windows-relay and opencode-desktop-relay content. Unified guidance for OpenCode on Windows (relay/sidecar pitfalls, desktop relay, Discord bridge)."
version: 1.4.0
author: Hermes Agent + user
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Coding-Agent, OpenCode, Autonomous, Refactoring, Code-Review, Windows, Zen, relay, sidecar, discord-bridge, desktop-relay]
    related_skills: [claude-code, codex, hermes-agent]
---

# OpenCode CLI

Use [OpenCode](https://opencode.ai) as an autonomous coding worker orchestrated by Hermes terminal/process tools. OpenCode is a provider-agnostic, open-source AI coding agent with a TUI and CLI.

## When to Use

- User explicitly asks to use OpenCode
- You want an external coding agent to implement/refactor/review code
- You need long-running coding sessions with progress checks
- You want parallel task execution in isolated workdirs/worktrees

## Windows Relay, Repair Stack, and Desktop Relay

### § Windows Relay — Sidecar / Relay Issues on Windows

When OpenCode on Windows encounters Desktop sidecar collisions or 422 errors on
free-tier models, consult the **opencode-zen** patches first, then apply the
stable environment-unset pattern below.

**Required provider patches (run once after `opencode-zen` install):**

1. `plugins/model-providers/opencode-zen/__init__.py` — add an exclusion guard
   before `_is_deepseek_thinking_model` so that free-tier names
   (`deepseek-v4-flash-free`, `big-pickle`, etc.) are excluded from the
   "thinking" branch.
2. `hermes_cli/models.py` near `normalize_opencode_model_id` — strip these
   vendor prefixes before slug comparison: `opencode/`, `opencode-zen/`,
   `zen/`, `go/`, `opencode-go/`.

```bash
deepseek-v4-flash-free          → False for thinking ✓
opencode/deepseek-v4-flash-free → deepseek-v4-flash-free ✓
provider opencode-zen registered with alias opencode ✓
api-mode resolves to chat_completions ✓
```

### Stable env-unset pattern (Windows)

Before every manual `opencode run` on Windows, clear the sidecar env vars that
the Windows Desktop sidecar autodiscovery injects:

```bash
unset OPENCODE_CLIENT OPENCODE_SERVER_USERNAME OPENCODE_SERVER_PASSWORD \
      OPENCODE_SERVER_HOST OPENCODE_SERVER_PORT
opencode run '...' --model opencode/deepseek-v4-flash-free
```

Hermes already shortcuts this for terminal-spawned runs, but manual shells
(such as Git Bash) need the full block.

### `opencode run --attach` is fire-and-forget

The CLI sends the prompt and exits without waiting for the model. The response
is stored server-side. For reliable headless capture, use the REST API (see
`references/rest-api-polling-pattern.md`).

### Native binary on Windows

The npm-installed `opencode` bin at `%APPDATA%/npm/opencode` is a POSIX shell
script and **cannot** be run via `asyncio.create_subprocess_exec()` on Windows.
Use the native `.cmd` wrapper or the platform-specific exe:

- Wrapper: `%APPDATA%/npm/opencode.cmd`
- Native exe: `%APPDATA%\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe`

### Discord bridge on Windows (standalone)

A separate `main.py` process in `D:\LapSlop brotherhood\Local\discord-bridge\`
runs OpenCode for each Discord message, independent of Hermes. Common pitfalls:

| Symptom | Cause | Fix |
|---------|-------|-----|
| Silent bot (no reply) | Missing Message Content Intent | Enable in Developer Portal |
| Bot dies after bash session ends | Git-bash bg process | Use PowerShell `Start-Process` |
| `.env` not loaded | `load_dotenv()` CWD-dependent | Pass explicit path |
| `.env` secrets destroyed | Hermes `write_file` mask | Use `sed` or inline Python instead |
| Token rotation needed | Revoked or expired Discord bot token | Reset in Developer Portal |

For full bridge architecture, trigger-modes, slash commands, startup
orchestration, and file-based Hermes-to-channel IPC, see `references/discord-bridge.md`.

### Desktop Relay (OpenCode Desktop)

OpenCode Desktop is controlled **exclusively** through the `opencode_relay_prompt`
tool. Do **not** substitute it with `write_file`, `terminal`, or `patch`.
The relay writes prompts to `opencode_in.json`, `opencode_action_layer.py`
dispatches them to the headless server, and results appear in `opencode_out.json`.

Key constraints:
- The headless server (`opencode serve --port 4099`) and action-layer process
  must already be running on Windows.
- Concurrent requests share one queue — requests overwrite each other.
- Timeout is 300 seconds.

For verification commands and environment requirements, see `references/desktop-relay.md`.

---

## Prerequisites

- OpenCode installed: `npm i -g opencode-ai@latest` or `brew install anomalyco/tap/opencode`
- Auth configured: `opencode auth login` or set provider env vars (OPENROUTER_API_KEY, etc.)
- Either a local relay session or Zen API key available
- Verify: `opencode auth list` should show at least one provider
- Git repository for code tasks (recommended)
- `pty=true` for interactive TUI sessions
- Windows-specific relay setup: see `opencode-windows-relay`

## Binary Resolution (Important)

Shell environments may resolve different OpenCode binaries. If behavior differs between your terminal and Hermes, check:

```
terminal(command="which -a opencode")
terminal(command="opencode --version")
```

If needed, pin an explicit binary path:

```
terminal(command="$HOME/.opencode/bin/opencode run '...'", workdir="~/project")
```

## One-Shot Tasks

Use `opencode run` for bounded, non-interactive tasks:

```
terminal(command="opencode run 'Add retry logic to API calls and update tests'", workdir="~/project")
```

Attach context files with `-f`:

```
terminal(command="opencode run 'Review this config for security issues' -f config.yaml -f .env.example", workdir="~/project")
```

Show model thinking with `--thinking`:

```
terminal(command="opencode run 'Debug why tests fail in CI' --thinking", workdir="~/project")
```

Force a specific model:

```
terminal(command="opencode run 'Refactor auth module' --model openrouter/anthropic/claude-sonnet-4", workdir="~/project")
```

For Zen free models, use the provider prefix:

```
terminal(command="opencode run 'Summarize recent commits' --model opencode/deepseek-v4-flash-free", workdir="~/project")
```

Note: on Windows, sidecar autodiscovery can collide. See
`opencode-windows-relay` for the stable unset pattern.

## Interactive Sessions (Background)

For iterative work requiring multiple exchanges, start the TUI in background:

```
terminal(command="opencode", workdir="~/project", background=true, pty=true)
# Returns session_id

# Send a prompt
process(action="submit", session_id="<id>", data="Implement OAuth refresh flow and add tests")

# Monitor progress
process(action="poll", session_id="<id>")
process(action="log", session_id="<id>")

# Send follow-up input
process(action="submit", session_id="<id>", data="Now add error handling for token expiry")

# Exit cleanly — Ctrl+C
process(action="write", session_id="<id>", data="\x03")
# Or just kill the process
process(action="kill", session_id="<id>")
```

**Important:** Do NOT use `/exit` — it is not a valid OpenCode command and will open an agent selector dialog instead. Use Ctrl+C (`\x03`) or `process(action="kill")` to exit.

### TUI Keybindings

| Key | Action |
|-----|--------|
| `Enter` | Submit message (press twice if needed) |
| `Tab` | Switch between agents (build/plan) |
| `Ctrl+P` | Open command palette |
| `Ctrl+X L` | Switch session |
| `Ctrl+X M` | Switch model |
| `Ctrl+X N` | New session |
| `Ctrl+X E` | Open editor |
| `Ctrl+C` | Exit OpenCode |

### Resuming Sessions

After exiting, OpenCode prints a session ID. Resume with:

```
terminal(command="opencode -c", workdir="~/project", background=true, pty=true)  # Continue last session
terminal(command="opencode -s ses_abc123", workdir="~/project", background=true, pty=true)  # Specific session
```

## Common Flags

| Flag | Use |
|------|-----|
| `run 'prompt'` | One-shot execution and exit |
| `--continue` / `-c` | Continue the last OpenCode session |
| `--session <id>` / `-s` | Continue a specific session |
| `--agent <name>` | Choose OpenCode agent (build or plan) |
| `--model provider/model` | Force specific model |
| `--format json` | Machine-readable output/events |
| `--file <path>` / `-f` | Attach file(s) to the message |
| `--thinking` | Show model thinking blocks |
| `--variant <level>` | Reasoning effort (high, max, minimal) |
| `--title <name>` | Name the session |
| `--attach <url>` | Connect to a running opencode server |

## Zen Provider Routing

Hermes already encodes mapping for `opencode/*` to the `opencode-zen` provider. If model resolution fails, use the padded Zen model names that come through the Zen documentation instead of converting existing model IDs manually.

Zen free models to use directly: `opencode/deepseek-v4-flash-free`, `opencode/big-pickle`, `opencode/OpenCode/MiniMax-M3-Free`.

Append `--model` to `opencode run` as required. Verify rerouting is still configured for `opencode-zen` cloud mode before depending on it.

## Windows Relay and Repair Stack

When OpenCode on Windows encounters Desktop sidecar collisions or 422 errors on free tier models:

1. Load `opencode-windows-relay` for the exact steps.
2. Verify both patches:
   - `_is_deepseek_thinking_model` excludes flash/free names
   - `normalize_opencode_model_id` strips vendor prefixes
3. Use the full `unset OPENCODE_CLIENT OPENCODE_SERVER_*` block before every manual `opencode run` on Windows.
4. Restart the Hermes gateway and verify with Discord test.

This stack is preferred over creating a new relay path because Hermes Discord messaging already forwards directly to the Zen flow.

## Procedure

1. Verify tool readiness:
   - `terminal(command="opencode --version")`
   - `terminal(command="opencode auth list")`
2. For bounded tasks, use `opencode run '...'` (no pty needed).
3. For iterative tasks, start `opencode` with `background=true, pty=true`.
4. Monitor long tasks with `process(action="poll"|"log")`.
5. If OpenCode asks for input, respond via `process(action="submit", ...)`.
6. Exit with `process(action="write", data="\x03")` or `process(action="kill")`.
7. Summarize file changes, test results, and next steps back to user.

## PR Review Workflow

OpenCode has a built-in PR command:

```
terminal(command="opencode pr 42", workdir="~/project", pty=true)
```

Or review in a temporary clone for isolation:

```
terminal(command="REVIEW=$(mktemp -d) && git clone https://github.com/user/repo.git $REVIEW && cd $REVIEW && opencode run 'Review this PR vs main. Report bugs, security risks, test gaps, and style issues.' -f $(git diff origin/main --name-only | head -20 | tr '\n' ' ')", pty=true)
```

## Parallel Work Pattern

Use separate workdirs/worktrees to avoid collisions:

```
terminal(command="opencode run 'Fix issue #101 and commit'", workdir="/tmp/issue-101", background=true, pty=true)
terminal(command="opencode run 'Add parser regression tests and commit'", workdir="/tmp/issue-102", background=true, pty=true)
process(action="list")
```

## Headless Server Mode

For reliable headless/automated use (Discord bridges, CI pipelines, service
integrations), run OpenCode as a **headless REST API server** instead of using
`opencode run`:

```bash
# Server reads password from OPENCODE_SERVER_PASSWORD env var — no --password flag
OPENCODE_SERVER_PASSWORD=your-password opencode serve --port 4099
```

⚠️ **`--password` is a client-only flag.**  `opencode run --password ...`
authenticates the **client** with the server.  `opencode serve` does **not**
have a `--password` flag — the server reads its expected password from the
`OPENCODE_SERVER_PASSWORD` environment variable and validates incoming Basic
Auth against it.  Passing `--password` to `opencode serve` causes it to crash
(unknown option → help output → exit 1).

This starts an HTTP server with both a Web UI (at `http://localhost:4099`) and
REST API endpoints for session management.

### REST API

All authenticated via HTTP Basic Auth using `OPENCODE_SERVER_USERNAME` /
`OPENCODE_SERVER_PASSWORD` (exposed as env var before starting the server).

Known endpoints:

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/session` | Create a new session (`{"model": "..."}`) |
| GET  | `/session` | List all sessions |
| GET  | `/session/{id}` | Get session details |
| GET  | `/session/{id}/message` | Get conversation messages |

### Hybrid Workflow (Why Not Just `opencode run --attach`)

`opencode run --attach <url>` **fires and forgets** — it sends the prompt to the
server and exits without waiting for the model to finish. The response is stored
server-side. To reliably capture it:

1. Create a session via `POST /session`
2. Send the prompt via `opencode run --session {id} --attach {url} --password {pass}`
3. Poll `GET /session/{id}/message` until the assistant message has a
   `"step-finish"` part
4. Extract the text from the assistant message's parts

This pattern is the recommended approach for any automated pipeline that sends
prompts to an OpenCode server and needs the full response text.

**For Hermes → OpenCode delegation**, use `opencode_helper.py` — a thin CLI
wrapper that implements this exact flow.  Call it from terminal:

```bash
cd "D:\LapSlop brotherhood\Local\discord-bridge" && \
  .venv\Scripts\python.exe opencode_helper.py "implement a binary search tree in Rust"
```

Or piped:
```bash
echo "explain closures in 1 sentence" | \
  .venv\Scripts\python.exe D:\LapSlop brotherhood\Local\discord-bridge\opencode_helper.py
```

The helper reads `.env` from the bridge directory (same config as the Discord
bridge — server URL, password, model, exe path), so no extra configuration is
needed.  It creates a session, dispatches the prompt via the native exe, polls
for the response, and prints it to stdout.  No Discord dependency — it's just a
REST API client + subprocess launcher.

This is the recommended approach for Hermes to use OpenCode's model without
running a full `opencode run` subprocess.  The helper and the Discord bridge
share the same `.env`, server, and model, so either can be used independently
for code generation tasks.

### When to Use

- You want a long-lived server that processes prompts asynchronously
- You're building a Discord bot, Slack integration, or CI pipeline around OpenCode
- You need to inspect session history programmatically
- You want to keep the model warm between requests (no cold-start per prompt)

### Windows-Specific Concerns

On Windows, there is a critical additional pitfall: the npm bin at
`%APPDATA%/npm/opencode` is a **shell script**, not a native executable, and
cannot be run via `asyncio.create_subprocess_exec`. Always use the native exe
under the `opencode-windows-x64` platform package. See the `opencode-windows-relay`
skill for full details and the native exe path resolution.

## Session & Cost Management

List past sessions:

```
terminal(command="opencode session list")
```

Check token usage and costs:

```
terminal(command="opencode stats")
terminal(command="opencode stats --days 7 --models anthropic/claude-sonnet-4")
```

## Pitfalls

- Interactive `opencode` (TUI) sessions require `pty=true`. The `opencode run` command does NOT need pty.
- `/exit` is NOT a valid command — it opens an agent selector. Use Ctrl+C to exit the TUI.
- PATH mismatch can select the wrong OpenCode binary/model config.
- If OpenCode appears stuck, inspect logs before killing:
  - `process(action="log", session_id="<id>")`
- Avoid sharing one working directory across parallel OpenCode sessions.
- Enter may need to be pressed twice to submit in the TUI (once to finalize text, once to send).
- Windows Desktop sidecar autodiscovery can collide with relay env vars; see the `opencode-windows-relay` skill.
- Free DeepSeek V4 Flash models reject thinking params; without the packaging fix, requests will 422.
- Assumptions about paid-only paths are wrong until proven — always smoke-test the free endpoint first before reporting a blocker.
- If the bridge runs but the Discord bot is silent, the most likely culprit is the bot token or Message Content Intent, not the model provider.
- On Windows, git-bash background processes die when the shell session ends; use PowerShell `Start-Process` for persistence.
- **Never use `write_file` to update `.env` files** — the tool masks secrets and writes the sanitized placeholder (e.g. `***`) into the file, destroying the real value.  Use `terminal` + Python or PowerShell instead to edit `.env` in place.

## Discord Bridge Architecture

OpenCode can be deployed as a **standalone Discord bot** separate from the
Hermes gateway. This is useful when you want OpenCode-specific commands without
routing through Hermes's model stack.

### Architecture (Dual-Agent)

```
┌──────────────┐     ┌──────────────────────────┐     ┌───────────────────┐
│  DM / @mention│────▶│  main.py (discord.py)     │────▶│  opencode serve   │
│  /opencode    │     │  - Injects Hermes context │     │  (port 4099)      │
└──────────────┘     │  - Creates session (REST) │     │  - Big Pickle     │
                     │  - Dispatches (native exe)│     └───────────────────┘
                     │  - Polls for response     │            ▲
                     └──────────────────────────┘            │
                                                              │
┌──────────────────┐     ┌──────────────────────────┐        │
│ Hermes Agent     │────▶│ opencode_helper.py        │────────┘
│ (Discord DM)     │     │ - Standalone CLI tool     │
│ - Plans/designs  │     │ - Same .env + REST API    │
│ - Researches     │     │ - No Discord dependency   │
│ - Then delegates │     │ - stdout = model response │
│   coding here    │     └──────────────────────────┘
└──────────────────┘
```

Two agents share the same headless server and `.env`.  Hermes orchestrates
(plans, researches, tool-use) and calls `opencode_helper.py` for code
generation.  The bridge bot handles Discord-native interaction.

### Three Trigger Modes

The Discord bridge supports three interaction modes, **plus Discord slash commands**:

| Mode | Detection | When It Fires |
|------|-----------|---------------|
| **DM auto-trigger** | `isinstance(message.channel, discord.DMChannel)` | Any DM to the bot — no prefix, no @mention needed |
| **@mention** | `bot.user in message.mentions` | `@RoketPunchaBluu write a poem` in any channel |
| **Prefix command** | `message.content.startswith("/opencode")` | `/opencode implement X` in any channel |
| **Slash command** | `discord.app_commands.CommandTree` | `/opencode prompt:` with autocomplete |

**User preference:** The DM auto-trigger mode is preferred when the bot is used
privately.  Users who interact with the bridge in DMs should not need prefixes
or commands — every message is a prompt.

### Slash Command Implementation

The bridge registers a proper Discord app command (`/opencode`) using
`discord.app_commands.CommandTree`:

```python
# Attach to the existing client
tree = discord.app_commands.CommandTree(client)

@tree.command(name="opencode", description="Ask OpenCode to do something")
async def slash_opencode(interaction: discord.Interaction, prompt: str):
    await interaction.response.defer()  # OpenCode takes time
    # ... shared processing ...
    await interaction.followup.send(response_text)
```

The tree is synced in `on_ready`:

```python
@client.event
async def on_ready():
    await tree.sync()  # registers with Discord
```

Key design points:
- **Defer immediately** — OpenCode takes 30-120s, so `response.defer()` prevents timeout.
- **`followup.send()`** — sends the final response after the deferral (multiple followups work for long responses).
- **Shared processing** — both slash commands and message triggers route through the same `_process_prompt(sink, prompt, ...)` function using a callable sink pattern:
  ```python
  async def _process_prompt(sink, prompt, ...):
      # sink is called with response text
      await sink(text)
  ```
  - Message handler: `sink = lambda text: message.channel.send(text)`
  - Slash handler: `sink = lambda text: interaction.followup.send(text)`
- **Synced at startup** — commands appear in Discord automatically. Re-sync requires bot restart or tree re-sync.
- **Management commands** — In addition to `/opencode`, register control commands:
  - `/status` — check uptime, session ID, reuse count, ping OpenCode server. Use `ephemeral=True` so only the caller sees it.
  - `/session new` — create a fresh session (reset conversation history). Reset the context cache so the next message gets a fresh Hermes context injection.
  - `/session status` — show current session ID.
  - `/session show` — fetch and display recent messages from the session via the REST API.
  - `/stop` — call `sys.exit(0)` after a 1s deferral so the response sends before the process dies. Pair with a scheduled task or supervisor for auto-restart.
  - `/help` — list all commands with descriptions. Also ephemeral.
  - Track uptime with a `time.time()` start variable and session reuse count with a module-level counter.

### Channel Guard

The bridge can be restricted to a single channel:

```python
CHANNEL_ID = os.getenv("CHANNEL_ID", "")
if CHANNEL_ID and str(message.channel.id) != CHANNEL_ID:
    return  # ignore messages from other channels
```

When `CHANNEL_ID=""` (empty), the guard is skipped — the bot responds anywhere.

### .env Configuration

The bridge reads all config from `.env`.  Full reference:

```ini
# ─ Discord ─
DISCORD_BOT_TOKEN=MTUxMTY4MDczOTU5OTczOTM5Mg.XXXXXX.XXXXXXXX
CHANNEL_ID=                          # empty = respond everywhere

# ─ OpenCode Headless Server ─
OPENSERVER_URL=http://localhost:4099
OPENCODE_SERVER_USERNAME=opencode
OPENCODE_SERVER_PASSWORD=<server-password>

# ─ OpenCode Model ─
OPENCODE_EXE=C:\Users\<user>\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe
OPENCODE_MODEL=opencode/big-pickle

# ─ Hermes Context (optional) ─
HERMES_HOME=D:\Path\To\.hermes          # defaults if unset
```

### Key traits
- The bridge is a standalone Python script (`main.py`) with its own `.env`, venv, and process tree.
- **Full reference documentation** at `D:\LapSlop brotherhood\Local\discord-bridge\SETUP.md` — covers directory layout, prerequisites, install steps, architecture, message routing, REST API reference, all trigger modes, persistent session, context injection, and troubleshooting for every scenario encountered on this machine.
- It runs `opencode run <prompt> --model <name>` as a subprocess for each message.
- The bridge clears `OPENCODE_CLIENT`/`OPENCODE_SERVER_*` env vars before executing to avoid sidecar collision.
- Hermes gateway and the Discord bridge are **independent** — one can be down while the other works.
- The bridge uses a **different Discord bot token** than the Hermes gateway. Both must have Message Content Intent enabled.
- **Context injection**: The bridge reads Hermes' `MEMORY.md`, `USER.md`, and all SKILL.md files at startup and prepends them as system context on the first message. This gives the coding model the same personalization as Hermes (user preferences, environment knowledge, available skills).
- **Persistent session**: The bridge saves its session ID to `.session_id` and reuses it, giving the bot conversational memory across messages. On server restart, a new session is created automatically.
- **Dual-agent collab**: Hermes (via Discord) can also call `opencode_helper.py` to use the same headless server for coding tasks — planning/research stays in Hermes, code generation goes to big-pickle. The opencode_helper.py approach and the Discord bridge share the same `.env`, server, and model.

Diagnosing a silent bridge:
1. Check if the Python process is running (`tasklist | grep python.exe`)
2. If the bridge logs show `Logged in as ...` but then goes silent, the token works but the model call may be failing.
3. If the bridge shows **no output at all**, the token is likely wrong or Message Content Intent is disabled in Discord Developer Portal.
4. Verify the token by running the bridge with `-u` (unbuffered Python) to see early failures.

## Verification

Smoke test:

```
terminal(command="opencode run 'Respond with exactly: OPENCODE_SMOKE_OK'")
```

Success criteria:
- Output includes `OPENCODE_SMOKE_OK`
- Command exits without provider/model errors
- For code tasks: expected files changed and tests pass

Smoke test Zen free model:

```
terminal(command="curl -s https://opencode.ai/zen/v1/chat/completions -H \Authorization: Bearer OPENCO...Y:\ -H 'Content-Type: application/json' -d '{\"model\":\"deepseek-v4-flash-free\",\"messages\":[{\"role\":\"user\",\"content\":\"OK\"}]}'")
```

Success criteria:
- HTTP 200
- Cost 0
- Response body contains assistant message content

## Rules

1. Prefer `opencode run` for one-shot automation — it's simpler and doesn't need pty.
2. For Discord bridge bots: enable DM auto-trigger when the bot is used in DMs.  Do NOT require the user to prefix every message with `/opencode` — every DM message is a prompt.
3. Prefer `opencode_helper.py` (headless server REST API) over `opencode run` when Hermes needs to delegate coding tasks — it's more reliable and shares server state with the Discord bridge.
4. Use interactive background mode only when iteration is needed.
5. **Prefer slash commands over text prefixes for channel interaction.** Register `/opencode` as a proper Discord app command using `discord.app_commands.CommandTree`. Sync in `on_ready` via `tree.sync()`. The text prefix `/opencode` still works as a fallback but slash commands give autocomplete, typing indicators, and better UX.
6. Always scope OpenCode sessions to a single repo/workdir.
7. For long tasks, provide progress updates from `process` logs.
8. Report concrete outcomes (files changed, tests, remaining risks). Avoid lengthy analysis blocks when the user just wants results.
9. Exit interactive sessions with Ctrl+C or kill, never `/exit`.
10. On Windows, prefer Zen cloud mode for OpenCode tasks unless the local sidecar path is explicitly verified working.
11. **Assume free works first.** Before reporting a path as "paid-only," smoke-test the free endpoint. Misdiagnosing a free route as blocked erodes user confidence.
12. **Action over analysis.** When the user says "go" or "do it," execute. Don't explain what you're about to do — do it and report the result.