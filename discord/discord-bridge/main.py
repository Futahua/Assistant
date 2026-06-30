import os
import sys
import time
import asyncio
import json
import urllib.request
import urllib.error
import base64
import discord
from dotenv import load_dotenv
from pathlib import Path

# Force UTF-8 everywhere to prevent unicode chokes on Windows code page 437
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Add parents to path so we can import sibling directories (like browser_automation) and state_manager
_SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.append(str(_SCRIPT_DIR))
sys.path.append(str(_SCRIPT_DIR.parent))
sys.path.append(str(_SCRIPT_DIR.parent.parent))

import state_manager
from browser_automation.browser_manager import BrowserManager
from browser_automation.config import BrowserConfig
from browser_automation.agent_controller import load_experience, load_checkpoint, web_do, browse_mode_decision
from browser_automation.task_executor import TaskExecutor
from browser_automation.workflow_executor import WorkflowExecutor


load_dotenv(override=True)

DISCORD_BOT_TOKEN = os.environ.get("DISCORD_BOT_TOKEN") or os.environ.get("BOT_TOKEN")
CHANNEL_ID = os.environ.get("CHANNEL_ID")

# OpenCode native Windows exe — the shell script at the npm bin path won't work
# from asyncio.create_subprocess_exec on Windows.
OPENCODE_EXE = os.environ.get(
    "OPENCODE_EXE",
    r"C:\Users\admin\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe",
)
OPENSERVER_URL = os.environ.get("OPENSERVER_URL", "http://localhost:4099")
SERVER_USER = os.environ.get("OPENCODE_SERVER_USERNAME", "opencode")
SERVER_PASS = os.environ.get("OPENCODE_SERVER_PASSWORD", "")

from pathlib import Path
CONFIG_CACHE_FILE = Path(".active_model.json")

# Load and merge config from .active_model.json and bot_config.json based on modification time
def resolve_bridge_model() -> str:
    default_model = os.environ.get("OPENCODE_MODEL", "opencode/big-pickle")
    
    script_dir = Path(__file__).resolve().parent
    active_cache = script_dir / ".active_model.json"
    bot_config_path = script_dir.parent / "bot_config.json"
    
    active_mtime = active_cache.stat().st_mtime if active_cache.exists() else 0.0
    bot_config_mtime = bot_config_path.stat().st_mtime if bot_config_path.exists() else 0.0
    
    # 1. If active_model is newer (or bot_config doesn't exist)
    if active_mtime > 0.0 and active_mtime >= bot_config_mtime:
        try:
            cfg = json.loads(active_cache.read_text(encoding="utf-8"))
            return cfg.get("model", default_model)
        except Exception:
            pass
            
    # 2. If bot_config.json is newer (or active_model doesn't exist)
    elif bot_config_mtime > 0.0:
        try:
            cfg = json.loads(bot_config_path.read_text(encoding="utf-8"))
            bridge_cfg = cfg.get("bots", {}).get("bridge", {})
            if bridge_cfg and bridge_cfg.get("model"):
                return bridge_cfg.get("model")
        except Exception:
            pass
            
    # Fallback to active_model if bot_config had issues or didn't exist
    if active_cache.exists():
        try:
            cfg = json.loads(active_cache.read_text(encoding="utf-8"))
            return cfg.get("model", default_model)
        except Exception:
            pass
            
    return default_model

MODEL_NAME = resolve_bridge_model()

POLL_INTERVAL = 3  # seconds between polling for response
MAX_POLLS = 60     # maximum total wait: POLL_INTERVAL * MAX_POLLS = 180s

# ── Antigravity relay settings ──────────────────────────────────────────
RELAY_DIR = Path(__file__).resolve().parents[1]
RELAY_IN = RELAY_DIR / "antigravity_in.json"
RELAY_OUT = RELAY_DIR / "antigravity_out.json"
RELAY_LOCK = RELAY_DIR / ".antigravity.lock"
RELAY_POLL_INTERVAL = 1.5  # seconds between polls (responsive but still gentle)
RELAY_MAX_WAIT = 120       # total seconds before timeout
RELAY_RETRY_BACKOFF = [0.5, 1, 2, 3, 5]  # seconds to wait between re-submit attempts

# ── OpenCode Desktop relay settings ────────────────────────────────────
OC_RELAY_IN = RELAY_DIR / "opencode_in.json"
OC_RELAY_OUT = RELAY_DIR / "opencode_out.json"
OC_RELAY_POLL_INTERVAL = 1.5
OC_RELAY_MAX_WAIT = 300

# Im Minkook#3981 Hermes gateway bot ID — respond when it talks so the bots converse
IM_MINKOOK_ID = 1497085263288074350
_last_response_time = 0  # cooldown to prevent tight loops
browser_mgr: BrowserManager | None = None
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SESSION_FILE = os.path.join(SCRIPT_DIR, ".session_id")
_REUSED_SESSION_COUNT = 0
_cancel_event: asyncio.Event | None = None


def load_persistent_session():
    """Return saved session ID, or None."""
    try:
        with open(SESSION_FILE) as f:
            sid = f.read().strip()
            return sid if sid else None
    except (FileNotFoundError, OSError):
        return None


def save_persistent_session(session_id):
    """Persist session ID to disk so it survives restarts."""
    try:
        with open(SESSION_FILE, "w") as f:
            f.write(session_id.strip())
    except OSError:
        pass  # non-fatal — next message creates a fresh session

# Hermes home — where memories and skills live
HERMES_HOME = os.environ.get(
    "HERMES_HOME",
    r"D:\LapSlop brotherhood\Programs\Assistant\HermesAI\.hermes"
)

if not os.path.isdir(HERMES_HOME):
    print(f"!! HERMES_HOME does not exist: {HERMES_HOME} — context injection DISABLED", file=sys.stderr)

if not DISCORD_BOT_TOKEN:
    print("Error: DISCORD_BOT_TOKEN not set.", file=sys.stderr)
    sys.exit(1)

intents = discord.Intents.default()
intents.message_content = True

client = discord.Client(intents=intents)
tree = discord.app_commands.CommandTree(client)

# ── Relay lock helper ───────────────────────────────────────────────────

class RelayLockError(Exception):
    pass

def acquire_relay_lock(timeout: float = 10.0) -> bool:
    """Try to create the relay lock file. Returns True if acquired."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            fd = os.open(RELAY_LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w") as f:
                f.write(str(os.getpid()))
            return True
        except FileExistsError:
            # Check if the lock is stale (process holding it is dead)
            try:
                lock_pid = int(RELAY_LOCK.read_text().strip())
                if lock_pid > 0:
                    try:
                        os.kill(lock_pid, 0)  # check if alive
                    except OSError:
                        log(f"Stale relay lock from PID {lock_pid} — removing")
                        RELAY_LOCK.unlink(missing_ok=True)
                        continue
            except (ValueError, OSError):
                pass
            time.sleep(0.3)
        except OSError as e:
            log(f"Relay lock error: {e}")
            return False
    return False

def release_relay_lock():
    RELAY_LOCK.unlink(missing_ok=True)

# ---------------------------------------------------------------------------
_SYSTEM_CONTEXT = None
_LAST_MEM_MTIME = 0
_LAST_USER_MTIME = 0
_LAST_SKILLS_MTIME = 0

def build_system_context():
    """Read Hermes memories + skill list to build a system context string.

    Automatically reloads the files if they are modified on disk.
    """
    global _SYSTEM_CONTEXT, _LAST_MEM_MTIME, _LAST_USER_MTIME, _LAST_SKILLS_MTIME

    mem_dir = os.path.join(HERMES_HOME, "memories")
    skills_dir = os.path.join(HERMES_HOME, "skills")
    mem_path = os.path.join(mem_dir, "MEMORY.md")
    user_path = os.path.join(mem_dir, "USER.md")

    # Safely get current modification times
    m_mtime = os.path.getmtime(mem_path) if os.path.exists(mem_path) else 0
    u_mtime = os.path.getmtime(user_path) if os.path.exists(user_path) else 0
    s_mtime = os.path.getmtime(skills_dir) if os.path.exists(skills_dir) else 0

    if (_SYSTEM_CONTEXT is not None and
        m_mtime == _LAST_MEM_MTIME and
        u_mtime == _LAST_USER_MTIME and
        s_mtime == _LAST_SKILLS_MTIME):
        return _SYSTEM_CONTEXT

    # Update cache markers
    _LAST_MEM_MTIME = m_mtime
    _LAST_USER_MTIME = u_mtime
    _LAST_SKILLS_MTIME = s_mtime

    parts = []
    # ---------- MEMORY.md (environment notes, conventions, solutions) ----------
    if os.path.exists(mem_path):
        with open(mem_path, "r", encoding="utf-8") as f:
            content = f.read().strip()
            if content:
                parts.append("## Persistent Memory (Environment & Conventions)\n" + content)

    # ---------- USER.md (user profile & preferences) ----------
    if os.path.exists(user_path):
        with open(user_path, "r", encoding="utf-8") as f:
            content = f.read().strip()
            if content:
                parts.append("## User Profile (Preferences & Identity)\n" + content)

    # ---------- Skills summary (what Hermes can do) ----------
    if os.path.exists(skills_dir):
        skill_lines = []
        for root, dirs, files in os.walk(skills_dir):
            if "SKILL.md" not in files:
                continue
            rel = os.path.relpath(root, skills_dir)
            skill_md = os.path.join(root, "SKILL.md")
            with open(skill_md, "r", encoding="utf-8") as f:
                raw = f.read().strip()
            if raw.startswith("---"):
                end = raw.find("---", 3)
                if end != -1:
                    fm = raw[3:end]
                    desc = ""
                    cat = ""
                    for line in fm.split("\n"):
                        line = line.strip()
                        if line.startswith("description:"):
                            desc = line[len("description:"):].strip().strip('"').strip("'")
                        elif line.startswith("category:"):
                            cat = line[len("category:"):].strip().strip('"').strip("'")
                    tag = f"[{cat}]" if cat else ""
                    if desc:
                        skill_lines.append(f"- {tag} {rel}: {desc}")
        if skill_lines:
            parts.append("## Available Skills (Hermes Agent)\n" + "\n".join(skill_lines))

    _SYSTEM_CONTEXT = "\n\n".join(parts)
    log(f"Hermes context reloaded/built ({len(_SYSTEM_CONTEXT)} chars)")
    return _SYSTEM_CONTEXT


def inject_context(prompt):
    """Prepend Hermes system context to a user prompt."""
    ctx = build_system_context()
    identity = (
        "You are RoketPunchaBluu, a local execution agent. You can run code and scripts on the host machine via the local OpenCode server.\n"
        "You operate in a collaborative agent network. Here are the network details:\n"
        "- User (d / gnarlypzofbread): `<@893349421893451818>`\n"
        "- @Im Minkook (Hermes Gateway Bot): `<@1497085263288074350>`\n"
        "- @FASHION (OpenClaw): `<@1512128614777360454>`\n"
        "- @RoketPunchaBluu (Bridge Bot - You): `<@1511680739559739392>`\n\n"
        "## Collaboration & Reasoning Guidelines:\n"
        "- **Direct Results (CRITICAL MENTION FORMATTING):** When a bot or user pings you to run code or perform an action, execute it, and output the direct execution results.\n"
        "  * CRITICAL: When referencing or pinging another bot, you must ALWAYS use the exact angle-bracket numeric syntax `<@ID>` (e.g. `<@1497085263288074350>` to speak to Im Minkook or `<@1512128614777360454>` to speak to FASHION). Never use literal text names like `@Im Minkook`, `@FASHION`, `Minkook`, or `Fashion` to talk to them, or the turn state machine will fail to hand off the turn.\n"
        "- **Mention Requester:** Address the requester directly using their mention tag.\n"
        "- **No Meta-Reporting:** Do not write status updates or report intermediate bot actions to the user. Just output the code execution result.\n"
        "- **Self-Healing & Web Automation Fallbacks:** You have a browser automation fallback system. If local OpenCode execution fails or you encounter API rate limits, you can route queries through a real browser instance (ChatGPT, Claude, Gemini). You can proactively force web routing or delegate to peer bots using prefixes like `web:`, `browse:`, `gemini:`, `chatgpt:`, or `claude:` to heal/continue the task.\n"
        "- **Halt:** Stop writing after posting the result and wait for the next input.\n\n"
    )
    if not ctx:
        return identity + prompt
    return identity + ctx + "\n\nUser's message: " + prompt

# ---------------------------------------------------------------------------
# REST helpers for the headless OpenCode server
# ---------------------------------------------------------------------------


def _api_get(path):
    """GET a JSON endpoint from the OpenCode server.  Returns parsed JSON or
    raises RuntimeError on transport / HTTP errors."""
    url = f"{OPENSERVER_URL}{path}"
    req = urllib.request.Request(url, method="GET")
    req.add_header("Accept", "application/json, text/plain, */*")
    if SERVER_PASS:
        encoded = base64.b64encode(f"{SERVER_USER}:{SERVER_PASS}".encode()).decode()
        req.add_header("Authorization", f"Basic {encoded}")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"API GET {path} failed: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"API GET {path} failed: {exc.reason}") from exc
    return json.loads(body)


def _api_post(path, data_dict):
    """POST JSON to the OpenCode server.  Returns parsed JSON or raises
    RuntimeError on transport / HTTP errors."""
    url = f"{OPENSERVER_URL}{path}"
    body_bytes = json.dumps(data_dict).encode("utf-8")
    req = urllib.request.Request(url, data=body_bytes, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json, text/plain, */*")
    if SERVER_PASS:
        encoded = base64.b64encode(f"{SERVER_USER}:{SERVER_PASS}".encode()).decode()
        req.add_header("Authorization", f"Basic {encoded}")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp_body = resp.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"API POST {path} failed: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"API POST {path} failed: {exc.reason}") from exc
    # Some endpoints return the SPA HTML on fallback routes; abort if so.
    try:
        return json.loads(resp_body)
    except json.JSONDecodeError:
        if resp_body.startswith(b"<!doctype") or resp_body.startswith(b"<html"):
            raise RuntimeError(f"API POST {path} returned HTML instead of JSON (check URL/auth)")
        raise


def create_session():
    """Create a new OpenCode session via REST API.
    Returns the session ID string."""
    data = _api_post("/session", {"model": MODEL_NAME})
    sid = data.get("id")
    if not sid:
        raise RuntimeError(f"POST /session returned no id: {data}")
    return sid


def get_messages(session_id):
    """Return the list of message dicts for a session."""
    return _api_get(f"/session/{session_id}/message")


def extract_assistant_text(messages):
    """Extract the *last* assistant text from a list of messages.
    Returns (text, is_finished) where is_finished is True if the
    last assistant message has a step-finish part."""
    last_text = ""
    finished = False
    for msg in messages:
        info = msg.get("info", {})
        if info.get("role") != "assistant":
            continue
        for part in msg.get("parts", []):
            if part.get("type") == "text":
                last_text = part.get("text", "")
            if part.get("type") == "step-finish":
                finished = True
    return last_text, finished


# ---------------------------------------------------------------------------
# Shared prompt processing — used by both message events and slash commands
# ---------------------------------------------------------------------------


async def _process_web_llm(sink, provider: str, prompt: str, file_paths: list[str] | None = None):
    if not browser_mgr:
        await sink("❌ Browser automation manager is not running.")
        return
    try:
        result = await browser_mgr.query(provider, prompt, file_paths=file_paths)
        if result.success:
            await _send_long(sink, result.response)
            if hasattr(result, "file_paths") and result.file_paths:
                files = [discord.File(path) for path in result.file_paths]
                try:
                    await sink(files=files)
                except Exception as e:
                    log(f"Failed to send query files: {e}")
                finally:
                    for path in result.file_paths:
                        try:
                            if os.path.exists(path):
                                os.remove(path)
                                log(f"Cleaned up downloaded file: {path}")
                        except Exception as delete_err:
                            log(f"Failed to delete downloaded file {path}: {delete_err}")
        else:
            msg = f"❌ Browser automation query failed via {result.provider}: {result.error}"
            await sink(msg)
    except Exception as e:
        log(f"Web LLM process error: {e}")
        await sink(f"❌ Browser automation error: {e}")


async def _process_prompt_with_fallback(sink, prompt: str, user_label: str, log_prefix: str, file_paths: list[str] | None = None, force_opencode: bool = False):
    use_web_llm = False
    target_provider = "auto"
    
    if file_paths and not force_opencode:
        use_web_llm = True
        
    if prompt.lower().startswith("opencode:"):
        use_web_llm = False
        prompt = prompt[9:].strip()
    elif prompt.lower().startswith("web:"):
        use_web_llm = True
        prompt = prompt[4:].strip()
    elif prompt.lower().startswith("browse:"):
        use_web_llm = True
        prompt = prompt[7:].strip()
    elif prompt.lower().startswith("chatgpt:"):
        use_web_llm = True
        target_provider = "chatgpt"
        prompt = prompt[8:].strip()
    elif prompt.lower().startswith("claude:"):
        use_web_llm = True
        target_provider = "claude"
        prompt = prompt[7:].strip()
    elif prompt.lower().startswith("gemini:"):
        use_web_llm = True
        target_provider = "gemini"
        prompt = prompt[7:].strip()
        
    if use_web_llm:
        await _process_web_llm(sink, target_provider, prompt, file_paths=file_paths)
    else:
        # Task 4: probe the live service registry BEFORE opening an OpenCode
        # session. A fast TCP check (≈1s, TTL-cached) means we never start the
        # 300s OpenCode polling window against a server that is already down —
        # we fall straight through to browser automation instead. Lazy import
        # keeps webui_server's heavy module body off the Bridge startup path
        # (mirrors the lazy import of start_webui_server in start_mgr).
        opencode_online = True
        try:
            from browser_automation.webui.webui_server import service_registry
            opencode_online = await service_registry.is_opencode_online()
        except Exception as e:
            # If the registry itself is unavailable, don't block the user —
            # fall back to the legacy try/except path below.
            log(f"[{log_prefix}] Service registry check failed: {e}; using legacy probe.")
            opencode_online = True

        if not opencode_online:
            log(f"[{log_prefix}] OpenCode server offline (registry); skipping local query, using browser.")
            await sink("⚠️ Local OpenCode server is offline. Routing to browser automation...")
            await _process_web_llm(sink, "auto", prompt, file_paths=file_paths)
            return

        try:
            # OpenCode looked reachable — run the local query. Keep the existing
            # exception fallback as a second safety net (e.g. it dies mid-run).
            await _process_prompt(sink, prompt, user_label, log_prefix, file_paths=file_paths)
        except Exception as e:
            log(f"[{log_prefix}] OpenCode failed: {e}. Falling back to browser...")
            await sink("⚠️ Local OpenCode server failed/offline. Falling back to browser automation...")
            await _process_web_llm(sink, "auto", prompt, file_paths=file_paths)


async def _process_prompt(sink, prompt: str, user_label: str, log_prefix: str, file_paths: list[str] | None = None):
    """Core logic: create/reuse session, send prompt, poll for response, reply.

    *sink* is a callable that sends text: ``await sink(text)``.
    """
    global _REUSED_SESSION_COUNT, _cancel_event
    if _cancel_event is None:
        _cancel_event = asyncio.Event()
    _cancel_event.clear()
    session_id = load_persistent_session()
    is_new_session = False
    if session_id:
        try:
            _ = await asyncio.to_thread(get_messages, session_id)
            log(f"  -> reusing session {session_id}")
            _REUSED_SESSION_COUNT += 1
        except Exception:
            log(f"  -> saved session {session_id} expired, creating new one")
            session_id = await asyncio.to_thread(create_session)
            save_persistent_session(session_id)
            is_new_session = True
    else:
        session_id = await asyncio.to_thread(create_session)
        save_persistent_session(session_id)
        is_new_session = True
        log(f"  -> new session {session_id}")

    if file_paths:
        file_info = "\n".join(f"- {f}" for f in file_paths)
        prompt = f"{prompt}\n\n[System info: The user has attached one or more files. They have been downloaded and saved locally on the host machine. You can read, parse, process, or analyze these files by writing Python scripts that access their absolute file paths directly:\n{file_info}]"

    dispatch_prompt = inject_context(prompt) if is_new_session else prompt
    log(f"  -> dispatching ({len(dispatch_prompt)} chars)")

    env = os.environ.copy()
    if SERVER_PASS:
        env.pop("OPENCODE_SERVER_PASSWORD", None)

    proc_args = [
        OPENCODE_EXE,
        "run",
        dispatch_prompt,
        "--model",
        MODEL_NAME,
        "--session",
        session_id,
        "--attach",
        OPENSERVER_URL,
    ]
    if SERVER_PASS:
        proc_args += ["--password", SERVER_PASS]

    proc = await asyncio.create_subprocess_exec(
        *proc_args,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    async def _run_subprocess():
        return await proc.communicate()

    async def _wait_cancel():
        if _cancel_event:
            await _cancel_event.wait()
        return None, None

    try:
        done, pending = await asyncio.wait(
            [asyncio.create_task(_run_subprocess()), asyncio.create_task(_wait_cancel())],
            timeout=300,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if _cancel_event and _cancel_event.is_set():
            log("  -> subprocess cancelled by user")
            try:
                proc.kill()
            except Exception:
                pass
            log("  -> opencode.exe killed")
            return
        for task in done:
            result = task.result()
            if result is not None:
                stdout, stderr = result
                break
        else:
            raise asyncio.TimeoutError()
    except asyncio.TimeoutError:
        log(f"  -> OpenCode prompt timed out (300s)")
        try:
            proc.kill()
        except Exception:
            pass
        await sink("OpenCode prompt timed out (300s).")
        return
    finally:
        for task in pending:
            task.cancel()

    if proc.returncode != 0:
        err_out = stderr.decode("utf-8", errors="replace").strip()[:500]
        std_out = stdout.decode("utf-8", errors="replace").strip()[:500]
        log(f"  -> OpenCode exe exited code {proc.returncode}")
        if err_out:
            log(f"  -> stderr: {err_out[:200]}")
        msg = f"OpenCode exited with code {proc.returncode}.\n"
        if err_out:
            msg += f"Stderr: {err_out}\n"
        if std_out:
            msg += f"Stdout: {std_out}"
        await sink(msg[:1900])
        return

    try:
        text = ""
        for attempt in range(1, MAX_POLLS + 1):
            await asyncio.sleep(POLL_INTERVAL)
            if _cancel_event and _cancel_event.is_set():
                log("  -> cancelled by user")
                await sink("⏹️ Generation cancelled.")
                return
            msgs = await asyncio.to_thread(get_messages, session_id)
            text, finished = extract_assistant_text(msgs)
            if text and finished:
                log(f"  -> response received after {attempt*POLL_INTERVAL}s: '{text[:100]}'")
                break
            if attempt == MAX_POLLS:
                log(f"  -> polling timed out after {MAX_POLLS*POLL_INTERVAL}s")
                if text:
                    text += "\n\n*(response incomplete — timed out)*"
                else:
                    text = "Response timed out after 3 minutes."
    except Exception as e:
        log(f"  -> poll error: {type(e).__name__}: {e}")
        await sink(f"Error polling for response: {e}")
        return

    if not text:
        await sink("OpenCode returned an empty response.")
        return

    cleaned = text.strip().strip('"').strip("'").strip()
    await _send_long(sink, cleaned)


# ---------------------------------------------------------------------------
# Slash command: /opencode <prompt>
# ---------------------------------------------------------------------------

@tree.command(name="opencode", description="Ask OpenCode to do something")
@discord.app_commands.describe(prompt="Ask OpenCode to do something", file="Optional file to analyze locally")
async def slash_opencode(interaction: discord.Interaction, prompt: str, file: discord.Attachment | None = None):
    # Turn gate: refuse if another bot holds the floor
    if not state_manager.check_turn("bridge"):
        await interaction.response.send_message(
            "⏳ Another bot is currently processing. Please wait or use `/reset-turn`.",
            ephemeral=True,
        )
        return

    # Check if this is an Antigravity relay command
    if prompt.lower().startswith("antigravity "):
        await interaction.response.defer()
        await check_and_handle_relay(prompt, interaction.followup.send, interaction.user.id)
        return

    # Check if this is an OpenCode Desktop relay command
    if prompt.lower().startswith("oc-desktop "):
        await interaction.response.defer()
        await check_and_handle_opencode_relay(prompt, interaction.followup.send, interaction.user.id)
        return

    # Defer immediately — OpenCode takes time
    await interaction.response.defer()
    log(f"Slash from {interaction.user} (ID:{interaction.user.id}): \"{prompt[:100]}\"")

    local_files = []
    if file:
        try:
            temp_dir = Path(browser_mgr.config.downloads_dir)
            temp_dir.mkdir(parents=True, exist_ok=True)
            local_path = temp_dir / file.filename
            await file.save(str(local_path))
            local_files.append(str(local_path))
            log(f"Downloaded attachment {file.filename} to {local_path}")
        except Exception as e:
            log(f"Failed to download attachment: {e}")
            await interaction.followup.send(f"⚠️ Failed to download attachment: {e}")
            return

    async def followup(text=None, **kwargs):
        if text:
            state_manager.transition_by_response(text, "bridge")
            await interaction.followup.send(content=text, **kwargs)
        else:
            await interaction.followup.send(**kwargs)

    try:
        await _process_prompt_with_fallback(followup, prompt, str(interaction.user), "slash", file_paths=local_files, force_opencode=True)
    except Exception as e:
        log(f"Slash handler error: {e}")
        try:
            await interaction.followup.send(f"Error: {e}")
        except Exception:
            pass
    finally:
        for fpath in local_files:
            try:
                if os.path.exists(fpath):
                    os.remove(fpath)
                    log(f"Cleaned up temporary file: {fpath}")
            except Exception as e:
                log(f"Failed to delete temporary file {fpath}: {e}")


# ---------------------------------------------------------------------------
# More slash commands
# ---------------------------------------------------------------------------

import time, subprocess as _subprocess

_START_TIME = time.time()


@tree.command(name="status", description="Check bridge health and stats")
async def slash_status(interaction: discord.Interaction):
    uptime = time.time() - _START_TIME
    hours, rem = divmod(int(uptime), 3600)
    mins, secs = divmod(rem, 60)
    sid = load_persistent_session()

    # Ping OpenCode server
    server_ok = "unknown"
    try:
        req = urllib.request.Request(
            f"{OPENSERVER_URL}/session",
            method="GET",
        )
        if SERVER_PASS:
            auth = base64.b64encode(f"opencode:{SERVER_PASS}".encode()).decode()
            req.add_header("Authorization", f"Basic {auth}")
        await asyncio.to_thread(urllib.request.urlopen, req, timeout=5)
        server_ok = "online"
    except Exception:
        server_ok = "unreachable"

    msg = (
        f"**RoketPunchaBluu**\n"
        f"Uptime: {hours}h {mins:02d}m {secs:02d}s\n"
        f"Session: {sid or 'none'}\n"
        f"Reused: {_REUSED_SESSION_COUNT} times\n"
        f"OpenCode server: {server_ok}\n"
        f"Channel: {CHANNEL_ID or 'all'}"
    )
    await interaction.response.send_message(msg, ephemeral=True)


@tree.command(name="session", description="Manage conversation session")
@discord.app_commands.describe(action="'status', 'new', or 'show'")
async def slash_session(interaction: discord.Interaction, action: str):
    action = action.strip().lower()
    if action == "new":
        sid = await asyncio.to_thread(create_session)
        save_persistent_session(sid)
        global _SYSTEM_CONTEXT
        _SYSTEM_CONTEXT = None  # reset context so next msg gets fresh injection
        await interaction.response.send_message(
            f"🔄 Started a fresh session: `{sid[:16]}...`", ephemeral=True
        )
    elif action == "status":
        sid = load_persistent_session()
        if sid:
            await interaction.response.send_message(
                f"Current session: `{sid[:16]}...`", ephemeral=True
            )
        else:
            await interaction.response.send_message("No active session.", ephemeral=True)
    elif action == "show":
        sid = load_persistent_session()
        if not sid:
            await interaction.response.send_message("No active session.", ephemeral=True)
            return
        try:
            msgs = await asyncio.to_thread(get_messages, sid)
            if not msgs:
                await interaction.response.send_message("Session is empty.", ephemeral=True)
                return
            # Show last 2 exchanges
            text = f"Session `{sid[:16]}...` — message log:\n"
            for m in msgs[-8:]:
                role = m.get("role", "?")
                content = m.get("content", "")
                text += f"\n**{role}:** {content[:200]}"
            await interaction.response.send_message(text[:1900], ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"Error: {e}", ephemeral=True)
    else:
        await interaction.response.send_message(
            "Use `/session new` to reset or `/session status` to check.",
            ephemeral=True,
        )


# ── Model Switch UI & Presets ─────────────────────────────────────────
PRESETS = {
    "opencode-big-pickle": {
        "label": "OpenCode - Big Pickle",
        "description": "Default local code model (opencode/big-pickle)",
        "model": "opencode/big-pickle"
    },
    "openrouter-free": {
        "label": "OpenRouter - Smart Free Router",
        "description": "Auto-routes to currently available free model",
        "model": "openrouter/free"
    },
    "openrouter-gemma-2-free": {
        "label": "OpenRouter - Gemma 2 9B (Free)",
        "description": "Google's Gemma 2 9B model (free tier)",
        "model": "google/gemma-2-9b-it:free"
    },
    "openrouter-llama-3.3": {
        "label": "OpenRouter - Llama 3.3 70B",
        "description": "Meta's Llama 3.3 70B via OpenRouter (paid)",
        "model": "meta-llama/llama-3.3-70b-instruct"
    }
}

def save_active_config(model):
    try:
        data = {
            "model": model
        }
        CONFIG_CACHE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception as e:
        log(f"Failed to save active config: {e}")

class ModelSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(
                label=p["label"],
                value=key,
                description=p["description"][:100]
            ) for key, p in PRESETS.items()
        ]
        super().__init__(
            placeholder="Choose a model preset...",
            min_values=1,
            max_values=1,
            options=options
        )

    async def callback(self, interaction: discord.Interaction):
        global MODEL_NAME
        preset_key = self.values[0]
        preset = PRESETS[preset_key]
        
        # Update globals
        MODEL_NAME = preset["model"]
        save_active_config(MODEL_NAME)
        
        await interaction.response.send_message(
            f"✅ Switched RoketPunchaBluu dynamically to **{preset['label']}**!\n"
            f"• Model ID: `{MODEL_NAME}`",
            ephemeral=True
        )

class ModelSwitchView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=60)
        self.add_item(ModelSelect())

@tree.command(name="bridge-model", description="Switch between pre-configured Bridge model presets")
async def model_cmd(interaction: discord.Interaction):
    global MODEL_NAME
    current_status = (
        f"💡 **Current RoketPunchaBluu Configuration:**\n"
        f"• Active Model: `{MODEL_NAME}`\n\n"
        f"Choose a working model preset from the dropdown to switch dynamically:"
    )
    view = ModelSwitchView()
    await interaction.response.send_message(current_status, view=view, ephemeral=True)


# ── Antigravity Model Switch ──────────────────────────────────────────────
ANTIGRAVITY_MODEL_PRESETS = {
    "gemini-2.5-flash": {
        "label": "Gemini 2.5 Flash",
        "description": "Google Gemini 2.5 Flash (fast, cost-effective)",
        "command": "switch model to gemini-2.5-flash with provider gemini"
    },
    "gemini-2.5-pro": {
        "label": "Gemini 2.5 Pro",
        "description": "Google Gemini 2.5 Pro (heavy reasoning)",
        "command": "switch model to gemini-2.5-pro with provider gemini"
    },
    "nous-default": {
        "label": "Nous (free, current default)",
        "description": "Nous Research free tier (step-3.7-flash)",
        "command": "switch model to stepfun/step-3.7-flash:free with provider nous"
    },
    "deepseek-free": {
        "label": "DeepSeek V4 Flash (free)",
        "description": "DeepSeek V4 Flash via Nous (free)",
        "command": "switch model to deepseek-v4-flash:free with provider nous"
    },
    "openrouter-gemma": {
        "label": "OpenRouter - Gemma 2 9B",
        "description": "Google Gemma 2 9B via OpenRouter",
        "command": "switch model to google/gemma-2-9b-it:free with provider openrouter"
    }
}

class AntigravityModelSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(
                label=p["label"],
                value=key,
                description=p["description"][:100]
            ) for key, p in ANTIGRAVITY_MODEL_PRESETS.items()
        ]
        super().__init__(
            placeholder="Choose an Antigravity model...",
            min_values=1,
            max_values=1,
            options=options
        )

    async def callback(self, interaction: discord.Interaction):
        preset_key = self.values[0]
        preset = ANTIGRAVITY_MODEL_PRESETS[preset_key]
        cmd = f"antigravity {preset['command']}"

        if not state_manager.check_turn("bridge"):
            await interaction.response.send_message("⏳ Another bot is processing. Try again shortly.", ephemeral=True)
            return

        await interaction.response.defer()
        log(f"Antigravity model switch via /antigravity-model: {preset['label']}")
        await check_and_handle_relay(cmd, interaction.followup.send, interaction.user.id)

class AntigravityModelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=60)
        self.add_item(AntigravityModelSelect())

@tree.command(name="antigravity-model", description="Switch Antigravity's model via relay")
async def antigravity_model_cmd(interaction: discord.Interaction):
    view = AntigravityModelView()
    await interaction.response.send_message(
        "🤖 **Switch Antigravity's Model**\nChoose a model preset to send a relay switch command to Antigravity:",
        view=view,
        ephemeral=True
    )


@tree.command(name="antigravity-status", description="Retrieve Antigravity status and health indicators")
async def antigravity_status_cmd(interaction: discord.Interaction):
    if not state_manager.check_turn("bridge"):
        await interaction.response.send_message("⏳ Another bot is processing. Try again shortly.", ephemeral=True)
        return
    await interaction.response.defer()
    log(f"Antigravity status request via /antigravity-status")
    await check_and_handle_relay("antigravity status", interaction.followup.send, interaction.user.id, action="status")


@tree.command(name="antigravity-history", description="Extract active Antigravity conversation history")
async def antigravity_history_cmd(interaction: discord.Interaction):
    if not state_manager.check_turn("bridge"):
        await interaction.response.send_message("⏳ Another bot is processing. Try again shortly.", ephemeral=True)
        return
    await interaction.response.defer()
    log(f"Antigravity history request via /antigravity-history")
    await check_and_handle_relay("antigravity history", interaction.followup.send, interaction.user.id, action="history")


@tree.command(name="antigravity-new-chat", description="Start a fresh conversation/session in Antigravity")
async def antigravity_new_chat_cmd(interaction: discord.Interaction):
    if not state_manager.check_turn("bridge"):
        await interaction.response.send_message("⏳ Another bot is processing. Try again shortly.", ephemeral=True)
        return
    await interaction.response.defer()
    log(f"Antigravity new-chat request via /antigravity-new-chat")
    await check_and_handle_relay("antigravity new-chat", interaction.followup.send, interaction.user.id, action="new-chat")


@tree.command(name="oc-desktop", description="Send a prompt to OpenCode Desktop via relay")
async def oc_desktop_cmd(interaction: discord.Interaction, prompt: str):
    if not state_manager.check_turn("bridge"):
        await interaction.response.send_message("⏳ Another bot is processing. Try again shortly.", ephemeral=True)
        return
    await interaction.response.defer()
    log(f"OpenCode Desktop prompt via /oc-desktop: \"{prompt[:80]}\"")
    await check_and_handle_opencode_relay(f"oc-desktop {prompt}", interaction.followup.send, interaction.user.id)

@tree.command(name="oc-desktop-status", description="Check OpenCode Desktop relay health")
async def oc_desktop_status_cmd(interaction: discord.Interaction):
    if not state_manager.check_turn("bridge"):
        await interaction.response.send_message("⏳ Another bot is processing. Try again shortly.", ephemeral=True)
        return
    await interaction.response.defer()
    log("OpenCode Desktop status request via /oc-desktop-status")
    await check_and_handle_opencode_relay("oc-desktop status", interaction.followup.send, interaction.user.id, action="status")

@tree.command(name="oc-desktop-new-chat", description="Start a fresh conversation in OpenCode Desktop")
async def oc_desktop_new_chat_cmd(interaction: discord.Interaction):
    if not state_manager.check_turn("bridge"):
        await interaction.response.send_message("⏳ Another bot is processing. Try again shortly.", ephemeral=True)
        return
    await interaction.response.defer()
    log("OpenCode Desktop new-chat request via /oc-desktop-new-chat")
    await check_and_handle_opencode_relay("oc-desktop new-chat", interaction.followup.send, interaction.user.id, action="new-chat")


@tree.command(name="help", description="Show all available commands")
async def slash_help(interaction: discord.Interaction):
    help_text = (
        "**Available commands:**\n"
        "`/opencode <prompt>` — Send a prompt to OpenCode\n"
        "`/status` — Check bridge and server health\n"
        "`/session new` — Reset conversation (fresh session)\n"
        "`/session status` — Show current session ID\n"
        "`/session show` — Show recent message history\n"
        "`/bridge-model` — Switch Bridge model presets\n"
        "`/antigravity-model` — Switch Antigravity model via relay\n"
        "`/oc-desktop <prompt>` — Send a prompt to OpenCode Desktop via relay\n"
        "`/oc-desktop-status` — Check OpenCode Desktop relay health\n"
        "`/oc-desktop-new-chat` — Start a fresh conversation in OpenCode Desktop\n"
        "`/web-llm <provider> <prompt>` — Query an LLM web UI via browser automation\n"
        "`/web-llm-status` — Show web LLM session health and rate limits\n"
        "`/web-llm-login <provider>` — Launch manual login flow for a provider\n"
        "`/web-llm-session <provider> <action>` — Manage browser sessions (verify, invalidate, new-chat)\n"
        "`/web-do <objective>` — Autonomous web agent (Wikipedia, Google, Amazon, etc.)\n"
        "`/web-do-login <url>` — Save login cookies for the agent\n"
        "`/web-do-logout` — Clear saved agent session\n"
        "`/web-do-notes <domain>` — Show agent history for a site\n"
        "`/web-do-trace` — Download last run's step trace\n"
        "`/web-do-resume` — Resume a cancelled/crashed task\n"
        "`/reset-turn` — Force-reset the turn state\n"
        "`/status-turn` — Show current turn state\n"
        "`/stop` — Stop the bot\n"
        "`/help` — Show this message\n\n"
        "Also responds to @mentions and DMs."
    )
    await interaction.response.send_message(help_text, ephemeral=True)


@tree.command(name="web-llm", description="Query an LLM web UI via browser automation")
@discord.app_commands.describe(
    provider="Choice of provider: chatgpt, claude, gemini, or auto",
    prompt="Prompt to send to the LLM",
    file="Optional file to upload to the LLM"
)
@discord.app_commands.choices(
    provider=[
        discord.app_commands.Choice(name="auto", value="auto"),
        discord.app_commands.Choice(name="gemini", value="gemini"),
        discord.app_commands.Choice(name="deepseek", value="deepseek"),
        discord.app_commands.Choice(name="chatgpt", value="chatgpt"),
        discord.app_commands.Choice(name="claude", value="claude"),
    ]
)
async def slash_web_llm(
    interaction: discord.Interaction,
    provider: str,
    prompt: str,
    file: discord.Attachment | None = None,
    session: str | None = None,
):
    if not state_manager.check_turn("bridge"):
        await interaction.response.send_message(
            "⏳ Another bot is currently processing. Please wait or use `/reset-turn`.",
            ephemeral=True,
        )
        return

    await interaction.response.defer()
    log(f"Slash /web-llm from {interaction.user} (provider={provider}, session={session}): \"{prompt[:100]}\"")
    
    if not browser_mgr:
        await interaction.followup.send("❌ Browser manager is not running.")
        return
        
    local_files = []
    if file:
        try:
            temp_dir = Path(browser_mgr.config.downloads_dir)
            temp_dir.mkdir(parents=True, exist_ok=True)
            local_path = temp_dir / file.filename
            await file.save(str(local_path))
            local_files.append(str(local_path))
            log(f"Downloaded attachment {file.filename} to {local_path}")
        except Exception as e:
            log(f"Failed to download attachment: {e}")
            await interaction.followup.send(f"⚠️ Failed to download attachment: {e}")
            return

    try:
        result = await browser_mgr.query(provider, prompt, file_paths=local_files, session_id_or_name=session)
        if result.success:
            state_manager.transition_by_response(result.response, "bridge")
            await _send_long(interaction.followup.send, result.response)
            if hasattr(result, "file_paths") and result.file_paths:
                files = [discord.File(path) for path in result.file_paths]
                try:
                    await interaction.followup.send(files=files)
                except Exception as e:
                    log(f"Failed to send query files: {e}")
                finally:
                    for path in result.file_paths:
                        try:
                            if os.path.exists(path):
                                os.remove(path)
                                log(f"Cleaned up downloaded file: {path}")
                        except Exception as delete_err:
                            log(f"Failed to delete downloaded file {path}: {delete_err}")
        else:
            msg = f"❌ **Error executing query via {result.provider}:** {result.error}"
            if result.screenshot_path:
                file_scr = discord.File(result.screenshot_path, filename="error_screenshot.png")
                await interaction.followup.send(content=msg, file=file_scr)
            else:
                await interaction.followup.send(msg)
    except Exception as e:
        log(f"Web LLM handler error: {e}")
        await interaction.followup.send(f"❌ Error: {e}")
    finally:
        for fpath in local_files:
            try:
                if os.path.exists(fpath):
                    os.remove(fpath)
                    log(f"Cleaned up temporary file: {fpath}")
            except Exception as e:
                log(f"Failed to delete temporary file {fpath}: {e}")


@tree.command(name="gemini", description="Query Gemini via browser automation")
@discord.app_commands.describe(prompt="Prompt to send to Gemini", file="Optional file to upload", session="Registry name or index of an existing chat session to resume")
async def slash_gemini(interaction: discord.Interaction, prompt: str, file: discord.Attachment | None = None, session: str | None = None):
    await slash_web_llm.callback(interaction, "gemini", prompt, file, session)


@tree.command(name="chatgpt", description="Query ChatGPT via browser automation")
@discord.app_commands.describe(prompt="Prompt to send to ChatGPT", file="Optional file to upload", session="Registry name or index of an existing chat session to resume")
async def slash_chatgpt(interaction: discord.Interaction, prompt: str, file: discord.Attachment | None = None, session: str | None = None):
    await slash_web_llm.callback(interaction, "chatgpt", prompt, file, session)


@tree.command(name="claude", description="Query Claude via browser automation")
@discord.app_commands.describe(prompt="Prompt to send to Claude", file="Optional file to upload", session="Registry name or index of an existing chat session to resume")
async def slash_claude(interaction: discord.Interaction, prompt: str, file: discord.Attachment | None = None, session: str | None = None):
    await slash_web_llm.callback(interaction, "claude", prompt, file, session)


@tree.command(name="deepseek", description="Query DeepSeek via browser automation")
@discord.app_commands.describe(prompt="Prompt to send to DeepSeek", file="Optional file to upload", session="Registry name or index of an existing chat session to resume")
async def slash_deepseek(interaction: discord.Interaction, prompt: str, file: discord.Attachment | None = None, session: str | None = None):
    await slash_web_llm.callback(interaction, "deepseek", prompt, file, session)


@tree.command(name="web-llm-status", description="Show session health and rate limit status")
async def slash_web_llm_status(interaction: discord.Interaction):
    if not browser_mgr:
        await interaction.response.send_message("❌ Browser manager is not running.", ephemeral=True)
        return
        
    health = browser_mgr.session_manager.get_health()
    rl_status = browser_mgr.rate_limit_tracker.get_status()
    
    lines = ["🤖 **Web LLM Browser Automation Status**"]
    for provider in ["gemini", "chatgpt", "claude"]:
        p_health = health.get(provider, {})
        status = p_health.get("status", "unknown")
        last_ver = p_health.get("last_verified_str", "never")
        
        rl = rl_status.get(provider, {})
        rate_limited = rl.get("rate_limited", False)
        cooldown = rl.get("remaining_seconds", 0.0)
        
        status_emoji = "🟢" if status == "healthy" else ("🟡" if status == "rate_limited" else "🔴")
        rl_str = f"⚠️ Cooldown: {cooldown:.0f}s" if rate_limited else "✅ Ready"
        
        lines.append(
            f"• **{provider.upper()}**: {status_emoji} `{status}` | Last Verified: `{last_ver}` | Rate Limit: {rl_str}"
        )
        
    await interaction.response.send_message("\n".join(lines), ephemeral=True)


@tree.command(name="web-session", description="Manage web browser automation chat sessions")
@discord.app_commands.describe(
    action="Choice of action: list, rename, delete, switch, new, history",
    provider="Choice of provider: chatgpt, claude, or gemini",
    session="The session ID or name (required for rename, delete, switch, new, or history)",
    new_name="The new name (required for rename)"
)
@discord.app_commands.choices(
    action=[
        discord.app_commands.Choice(name="list", value="list"),
        discord.app_commands.Choice(name="rename", value="rename"),
        discord.app_commands.Choice(name="delete", value="delete"),
        discord.app_commands.Choice(name="switch", value="switch"),
        discord.app_commands.Choice(name="new", value="new"),
        discord.app_commands.Choice(name="history", value="history"),
    ],
    provider=[
        discord.app_commands.Choice(name="gemini", value="gemini"),
        discord.app_commands.Choice(name="chatgpt", value="chatgpt"),
        discord.app_commands.Choice(name="claude", value="claude"),
    ]
)
async def slash_web_session(
    interaction: discord.Interaction,
    action: str,
    provider: str,
    session: str | None = None,
    new_name: str | None = None
):
    if not browser_mgr:
        await interaction.response.send_message("❌ Browser manager is not running.", ephemeral=True)
        return

    if action == "list":
        sessions = browser_mgr.session_registry.get_sessions(provider)
        if not sessions:
            await interaction.response.send_message(f"No saved sessions for **{provider.upper()}**.", ephemeral=True)
            return
        msg = f"Saved chat sessions for **{provider.upper()}**:\n"
        for s in sessions:
            msg += f"• **{s['id']}**: {s['title']} — <{s['url']}>\n"
        await interaction.response.send_message(msg[:1900], ephemeral=True)
    elif action == "rename":
        if not session or not new_name:
            await interaction.response.send_message("❌ Both `session` and `new_name` parameters are required for rename.", ephemeral=True)
            return
        success = browser_mgr.session_registry.rename_session(provider, session, new_name)
        if success:
            await interaction.response.send_message(f"✅ Renamed session '{session}' to '{new_name}' for **{provider.upper()}**.", ephemeral=True)
        else:
            await interaction.response.send_message(f"❌ Session '{session}' not found for **{provider.upper()}**.", ephemeral=True)
    elif action == "delete":
        if not session:
            await interaction.response.send_message("❌ `session` parameter is required for delete.", ephemeral=True)
            return
        success = browser_mgr.session_registry.delete_session(provider, session)
        if success:
            await interaction.response.send_message(f"✅ Removed session '{session}' from registry for **{provider.upper()}**.", ephemeral=True)
        else:
            await interaction.response.send_message(f"❌ Session '{session}' not found for **{provider.upper()}**.", ephemeral=True)
    elif action == "switch":
        if not session:
            await interaction.response.send_message("❌ `session` parameter is required for switch.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        result = await browser_mgr.query(provider, "", session_id_or_name=session)
        if result.success:
            await interaction.followup.send(f"✅ Switched active conversation for **{provider.upper()}** to '{session}'.")
        else:
            await interaction.followup.send(f"❌ Failed to switch: {result.error}")
    elif action == "new":
        await interaction.response.defer(ephemeral=True)
        result = await browser_mgr.query(provider, "Hello", new_conversation=True)
        if result.success:
            sessions = browser_mgr.session_registry.get_sessions(provider)
            if sessions and session:
                latest = sessions[-1]
                browser_mgr.session_registry.rename_session(provider, latest["id"], session)
                await interaction.followup.send(f"✅ Started a fresh conversation for **{provider.upper()}** named '{session}'.")
            else:
                await interaction.followup.send(f"✅ Started a fresh conversation for **{provider.upper()}**.")
        else:
            await interaction.followup.send(f"❌ Failed to start new chat: {result.error}")
    elif action == "history":
        if not session:
            await interaction.response.send_message("❌ `session` parameter is required for history.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        result = await browser_mgr.get_history(provider, session)
        if result.success:
            transcript = result.response
            if len(transcript) <= 1800:
                await interaction.followup.send(f"### History for **{provider.upper()}** session '{session}':\n{transcript}")
            else:
                import io
                import discord
                fp = io.BytesIO(transcript.encode('utf-8'))
                file = discord.File(fp, filename=f"{provider}_history_{session}.md")
                await interaction.followup.send(f"✅ History transcript for **{provider.upper()}** session '{session}':", file=file)
        else:
            await interaction.followup.send(f"❌ Failed to fetch history: {result.error}")


@tree.command(name="web-llm-login", description="Launch manual login flow for a provider")
@discord.app_commands.describe(provider="Choice of provider: chatgpt, claude, or gemini")
@discord.app_commands.choices(
    provider=[
        discord.app_commands.Choice(name="gemini", value="gemini"),
        discord.app_commands.Choice(name="deepseek", value="deepseek"),
        discord.app_commands.Choice(name="chatgpt", value="chatgpt"),
        discord.app_commands.Choice(name="claude", value="claude"),
    ]
)
async def slash_web_llm_login(interaction: discord.Interaction, provider: str):
    whitelist = [893349421893451818]
    if interaction.user.id not in whitelist:
        await interaction.response.send_message("❌ Unauthorized: You do not have permission to log in.", ephemeral=True)
        return
        
    await interaction.response.send_message(f"⏳ Launching manual login window for **{provider.upper()}**. Please log in on the host machine. You have 5 minutes...", ephemeral=True)
    
    async def run_login():
        success = await browser_mgr.login(provider)
        if success:
            await interaction.followup.send(f"✅ Successfully logged in and updated session for **{provider.upper()}**!")
        else:
            await interaction.followup.send(f"❌ Login failed or timed out for **{provider.upper()}**.")
            
    client.loop.create_task(run_login())


@tree.command(name="web-llm-session", description="Manage browser automation sessions")
@discord.app_commands.describe(
    provider="Choice of provider: chatgpt, claude, or gemini",
    action="Action: verify, invalidate, new-chat"
)
@discord.app_commands.choices(
    provider=[
        discord.app_commands.Choice(name="gemini", value="gemini"),
        discord.app_commands.Choice(name="deepseek", value="deepseek"),
        discord.app_commands.Choice(name="chatgpt", value="chatgpt"),
        discord.app_commands.Choice(name="claude", value="claude"),
    ],
    action=[
        discord.app_commands.Choice(name="verify", value="verify"),
        discord.app_commands.Choice(name="invalidate", value="invalidate"),
        discord.app_commands.Choice(name="new-chat", value="new-chat"),
    ]
)
async def slash_web_llm_session(interaction: discord.Interaction, provider: str, action: str):
    if not browser_mgr:
        await interaction.response.send_message("❌ Browser manager is not running.", ephemeral=True)
        return
        
    await interaction.response.defer(ephemeral=True)
    
    try:
        if action == "verify":
            page = await browser_mgr.get_page(provider)
            adapter = browser_mgr.adapters[provider]
            success = await browser_mgr.session_manager.verify_session(page, adapter)
            status = "healthy" if success else "expired/unauthenticated"
            await interaction.followup.send(f"Session status for **{provider.upper()}**: `{status}`")
        elif action == "invalidate":
            await browser_mgr.session_manager.invalidate(provider)
            await interaction.followup.send(f"Session invalidated for **{provider.upper()}**.")
        elif action == "new-chat":
            page = await browser_mgr.get_page(provider)
            adapter = browser_mgr.adapters[provider]
            await adapter.new_conversation(page)
            await interaction.followup.send(f"Started fresh conversation for **{provider.upper()}**.")
    except Exception as e:
        await interaction.followup.send(f"Error executing action: {e}")


@tree.command(name="login", description="Launch manual login flow for a provider")
@discord.app_commands.describe(provider="Choice of provider: chatgpt, claude, or gemini")
@discord.app_commands.choices(
    provider=[
        discord.app_commands.Choice(name="gemini", value="gemini"),
        discord.app_commands.Choice(name="deepseek", value="deepseek"),
        discord.app_commands.Choice(name="chatgpt", value="chatgpt"),
        discord.app_commands.Choice(name="claude", value="claude"),
    ]
)
async def slash_login(interaction: discord.Interaction, provider: str):
    await slash_web_llm_login.callback(interaction, provider)


async def _send_long(send_func, text: str) -> None:
    """Send a long message in chunks of ~1900 characters."""
    for i in range(0, len(text), 1900):
        try:
            await send_func(text[i:i+1900])
        except Exception:
            pass


@tree.command(name="web-do", description="Autonomously browse the web to complete a task")
@discord.app_commands.describe(
    objective="What to do (e.g. 'find the price of Logitech MX Master 3S on amazon.com')"
)
async def slash_web_do(interaction: discord.Interaction, objective: str):
    global _cancel_event

    if not state_manager.check_turn("bridge"):
        await interaction.response.send_message(
            "⏳ Another bot is processing. Wait or use `/reset-turn`.",
            ephemeral=True,
        )
        return

    if not browser_mgr:
        await interaction.response.send_message(
            "❌ Browser manager not running.", ephemeral=True
        )
        return

    await interaction.response.defer()

    _cancel_event = asyncio.Event()
    local_cancel = _cancel_event

    status_msg = None

    async def send_progress(msg: str):
        nonlocal status_msg
        try:
            if status_msg is None:
                status_msg = await interaction.followup.send(msg, ephemeral=False)
            else:
                await status_msg.edit(content=msg)
        except discord.errors.NotFound:
            try:
                status_msg = await interaction.followup.send(msg, ephemeral=False)
            except Exception:
                pass
        except Exception:
            pass

    async with browser_mgr._agent_lock:
        try:
            result = await web_do(
                objective,
                browser_mgr,
                cancel_token=local_cancel,
                progress_cb=send_progress,
                model_name=MODEL_NAME,
            )
            state_manager.transition_by_response(result, "bridge")
            await _send_long(interaction.followup.send, result)

            # Save agent context cookies for next run
            if browser_mgr and getattr(browser_mgr.config, "agent_save_cookies", True):
                if browser_mgr._agent_context is not None:
                    try:
                        agent_session_path = browser_mgr.config.sessions_dir / "agent_session.json"
                        browser_mgr.config.sessions_dir.mkdir(parents=True, exist_ok=True)
                        await browser_mgr._agent_context.storage_state(path=str(agent_session_path))
                        log(f"Agent cookies saved to {agent_session_path}")
                    except Exception as cookie_err:
                        log(f"Failed to save agent cookies: {cookie_err}")

            # Forward any files downloaded during the agent run
            try:
                downloads_dir = Path(browser_mgr.config.downloads_dir)
                if downloads_dir.exists():
                    cutoff = time.time() - 300
                    new_files = [
                        f for f in downloads_dir.iterdir()
                        if f.is_file() and f.stat().st_mtime > cutoff
                        and f.suffix.lower() in (".pdf", ".csv", ".xlsx", ".txt", ".json",
                                                 ".png", ".jpg", ".jpeg", ".zip")
                    ]
                    for dl_file in new_files:
                        try:
                            await interaction.followup.send(
                                f"\U0001f4ce Downloaded file: `{dl_file.name}`",
                                file=discord.File(str(dl_file))
                            )
                            log(f"Forwarded downloaded file: {dl_file}")
                        except Exception as dl_err:
                            log(f"Failed to forward file {dl_file.name}: {dl_err}")
            except Exception as dl_scan_err:
                log(f"Download forwarding scan failed: {dl_scan_err}")
        except Exception as e:
            log(f"/web-do slash error: {e}")
            try:
                await interaction.followup.send(f"❌ Web agent crashed: {e}")
            except Exception:
                pass


@tree.command(name="web-do-login", description="Save login cookies for the web agent")
@discord.app_commands.describe(url="The login page URL (e.g. https://reddit.com/login)")
async def slash_web_do_login(interaction: discord.Interaction, url: str):
    whitelist = [893349421893451818]
    if interaction.user.id not in whitelist:
        await interaction.response.send_message("❌ Unauthorized.", ephemeral=True)
        return
    if not browser_mgr:
        await interaction.response.send_message("❌ Browser manager not running.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    await interaction.followup.send(
        f"🔐 Opening login page: {url}\n"
        f"Please log in on the host machine within **5 minutes**.\n"
        f"The bot will detect when you are redirected away from the login page.",
        ephemeral=True,
    )
    try:
        success = await browser_mgr.web_do_login(url)
        if success:
            await interaction.followup.send(
                "✅ Login session saved. Future `/web-do` runs will use these credentials.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "❌ Login timed out or failed. Try again.",
                ephemeral=True,
            )
    except Exception as e:
        log(f"/web-do-login error: {e}")
        try:
            await interaction.followup.send(f"❌ Error: {e}", ephemeral=True)
        except Exception:
            pass


@tree.command(name="web-do-logout", description="Clear saved web agent login session")
async def slash_web_do_logout(interaction: discord.Interaction):
    whitelist = [893349421893451818]
    if interaction.user.id not in whitelist:
        await interaction.response.send_message("❌ Unauthorized.", ephemeral=True)
        return
    if not browser_mgr:
        await interaction.response.send_message("❌ Browser manager not running.", ephemeral=True)
        return
    removed = await browser_mgr.web_do_logout()
    if removed:
        await interaction.response.send_message(
            "✅ Agent session cleared. Future runs will use a clean incognito context.",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            "ℹ️ No saved agent session found. Already clean.",
            ephemeral=True,
        )


@tree.command(name="web-do-notes", description="Show agent experience notes for a domain")
@discord.app_commands.describe(domain="Domain to look up (e.g. amazon.com)")
async def slash_web_do_notes(interaction: discord.Interaction, domain: str):
    if not browser_mgr:
        await interaction.response.send_message("❌ Browser manager not running.", ephemeral=True)
        return
    experience_path = browser_mgr.config.sessions_dir / "agent_experience.json"
    exp = load_experience(experience_path, domain)
    if not exp:
        await interaction.response.send_message(
            f"ℹ️ No experience notes for **{domain}**. "
            f"Notes are collected automatically after each `/web-do` run.",
            ephemeral=True,
        )
        return
    lines = [f"**Agent notes for {domain}:**"]
    lines.append(f"• Successes: {exp.get('success_count', 0)}")
    lines.append(f"• Failures: {exp.get('failure_count', 0)}")
    lines.append(f"• Last outcome: {exp.get('last_outcome', 'unknown')}")
    lines.append(f"• Last seen: {exp.get('last_seen', 'unknown')}")
    blocks = exp.get("block_types", [])
    if blocks:
        lines.append(f"• Known blocks: {', '.join(blocks)}")
    await interaction.response.send_message("\n".join(lines), ephemeral=True)


@tree.command(name="web-do-trace", description="Get the trace file from the last web agent run")
async def slash_web_do_trace(interaction: discord.Interaction):
    if not browser_mgr:
        await interaction.response.send_message("❌ Browser manager not running.", ephemeral=True)
        return
    traces_dir = browser_mgr.config.downloads_dir / "agent_traces"
    if not traces_dir.exists():
        await interaction.response.send_message(
            "ℹ️ No traces found. Traces are created after each `/web-do` run.",
            ephemeral=True,
        )
        return
    trace_files = sorted(traces_dir.glob("agent_trace_*.txt"), reverse=True)
    if not trace_files:
        await interaction.response.send_message("ℹ️ No trace files found.", ephemeral=True)
        return
    latest = trace_files[0]
    await interaction.response.defer(ephemeral=True)
    try:
        await interaction.followup.send(
            f"📋 Last trace: `{latest.name}`",
            file=discord.File(str(latest), filename=latest.name),
            ephemeral=True,
        )
    except Exception as e:
        await interaction.followup.send(f"❌ Failed to send trace: {e}", ephemeral=True)


@tree.command(name="web-do-resume", description="Resume last /web-do task from checkpoint")
async def slash_web_do_resume(interaction: discord.Interaction):
    global _cancel_event

    if not state_manager.check_turn("bridge"):
        await interaction.response.send_message("⏳ Another bot is processing.", ephemeral=True)
        return
    if not browser_mgr:
        await interaction.response.send_message("❌ Browser manager not running.", ephemeral=True)
        return

    checkpoint_path = browser_mgr.config.sessions_dir / "agent_checkpoint.json"
    state = load_checkpoint(checkpoint_path)

    if not state:
        await interaction.response.send_message(
            "ℹ️ No checkpoint found. Run a `/web-do` task first.",
            ephemeral=True,
        )
        return

    objective = state.get("objective", "Unknown objective")
    step = state.get("step", 1)

    await interaction.response.defer()
    await interaction.followup.send(
        f"♻️ **Resuming from step {step}**\n*{objective[:100]}*",
        ephemeral=False,
    )

    _cancel_event = asyncio.Event()
    local_cancel = _cancel_event

    status_msg = None

    async def send_progress(msg: str):
        nonlocal status_msg
        try:
            if status_msg is None:
                status_msg = await interaction.followup.send(msg, ephemeral=False)
            else:
                await status_msg.edit(content=msg)
        except discord.errors.NotFound:
            try:
                status_msg = await interaction.followup.send(msg, ephemeral=False)
            except Exception:
                pass
        except Exception:
            pass

    async with browser_mgr._agent_lock:
        try:
            result = await web_do(
                objective,
                browser_mgr,
                cancel_token=local_cancel,
                progress_cb=send_progress,
                model_name=MODEL_NAME,
                resume=True,
            )
            state_manager.transition_by_response(result, "bridge")
            await _send_long(interaction.followup.send, result)

            if browser_mgr and getattr(browser_mgr.config, "agent_save_cookies", True):
                if browser_mgr._agent_context is not None:
                    try:
                        agent_session_path = browser_mgr.config.sessions_dir / "agent_session.json"
                        browser_mgr.config.sessions_dir.mkdir(parents=True, exist_ok=True)
                        await browser_mgr._agent_context.storage_state(path=str(agent_session_path))
                        log(f"Agent cookies saved to {agent_session_path}")
                    except Exception as cookie_err:
                        log(f"Failed to save agent cookies: {cookie_err}")
        except Exception as e:
            log(f"/web-do-resume error: {e}")
            try:
                await interaction.followup.send(f"❌ Resume failed: {e}")
            except Exception:
                pass


@tree.command(name="verify", description="Verify browser session health for a provider")
@discord.app_commands.describe(provider="Choice of provider: chatgpt, claude, or gemini")
@discord.app_commands.choices(
    provider=[
        discord.app_commands.Choice(name="gemini", value="gemini"),
        discord.app_commands.Choice(name="deepseek", value="deepseek"),
        discord.app_commands.Choice(name="chatgpt", value="chatgpt"),
        discord.app_commands.Choice(name="claude", value="claude"),
    ]
)
async def slash_verify(interaction: discord.Interaction, provider: str):
    await slash_web_llm_session.callback(interaction, provider, "verify")


@tree.command(name="new-chat", description="Start a fresh conversation for a provider")
@discord.app_commands.describe(provider="Choice of provider: chatgpt, claude, or gemini")
@discord.app_commands.choices(
    provider=[
        discord.app_commands.Choice(name="gemini", value="gemini"),
        discord.app_commands.Choice(name="deepseek", value="deepseek"),
        discord.app_commands.Choice(name="chatgpt", value="chatgpt"),
        discord.app_commands.Choice(name="claude", value="claude"),
    ]
)
async def slash_new_chat(interaction: discord.Interaction, provider: str):
    await slash_web_llm_session.callback(interaction, provider, "new-chat")


@tree.command(name="invalidate", description="Invalidate/clear browser session for a provider")
@discord.app_commands.describe(provider="Choice of provider: chatgpt, claude, or gemini")
@discord.app_commands.choices(
    provider=[
        discord.app_commands.Choice(name="gemini", value="gemini"),
        discord.app_commands.Choice(name="deepseek", value="deepseek"),
        discord.app_commands.Choice(name="chatgpt", value="chatgpt"),
        discord.app_commands.Choice(name="claude", value="claude"),
    ]
)
async def slash_invalidate(interaction: discord.Interaction, provider: str):
    await slash_web_llm_session.callback(interaction, provider, "invalidate")


@tree.command(name="web-status", description="Show browser session health and rate limit status")
async def slash_web_status_alias(interaction: discord.Interaction):
    await slash_web_llm_status.callback(interaction)


@tree.command(name="cancel", description="Cancel the current generation in progress")
async def slash_cancel(interaction: discord.Interaction):
    global _cancel_event
    if _cancel_event is None:
        _cancel_event = asyncio.Event()
    _cancel_event.set()
    await interaction.response.send_message("⏹️ Cancelling current generation...", ephemeral=True)
    log(f"CANCEL requested by {interaction.user}")


@tree.command(name="stop", description="Stop the bot")
async def slash_stop(interaction: discord.Interaction):
    await interaction.response.send_message("⏳ Stopping bridge...", ephemeral=True)
    log(f"STOP requested by {interaction.user}")
    if browser_mgr:
        try:
            await browser_mgr.stop()
            log("BrowserManager stopped")
        except Exception as e:
            log(f"Error stopping BrowserManager: {e}")
    # Small delay so the response sends before we die
    await asyncio.sleep(1)
    sys.exit(0)


@tree.command(name="browse-mode", description="Toggle auto-browse on every user message")
@discord.app_commands.describe(enabled="'on' to auto-browse, 'off' to disable")
@discord.app_commands.choices(enabled=[
    discord.app_commands.Choice(name="on", value="on"),
    discord.app_commands.Choice(name="off", value="off"),
])
async def slash_browse_mode(interaction: discord.Interaction, enabled: str):
    if browser_mgr:
        browser_mgr.config.agent_browse_mode_enabled = (enabled == "on")
        status = "enabled" if browser_mgr.config.agent_browse_mode_enabled else "disabled"
        await interaction.response.send_message(f"\U0001f50d Browse-mode **{status}**.")
        log(f"Browse-mode set to {status} by {interaction.user}")
    else:
        await interaction.response.send_message("\u274c Browser manager not running.", ephemeral=True)


@tree.command(name="reset-turn", description="Force reset the state machine's active turn to 'user'")
async def slash_reset_turn(interaction: discord.Interaction):
    state_manager.set_state("user", str(interaction.user))
    await interaction.response.send_message("🔄 The Discord bot network active turn has been reset to **user**.", ephemeral=True)


@tree.command(name="status-turn", description="Show current active turn (read-only)")
async def slash_status_turn(interaction: discord.Interaction):
    state = state_manager.get_state()
    age = time.time() - state.get("last_updated", 0)
    hops = state.get("hop_count", 0)
    timeout = state_manager.TURN_TIMEOUT_SECONDS
    await interaction.response.send_message(
        f"🎙️ **Active turn:** `{state['active_turn']}`\n"
        f"👤 **Set by:** `{state['requester']}`\n"
        f"⏱️ **Age:** `{age:.1f}s`\n"
        f"🔄 **Hop count:** `{hops}` / `{state_manager.MAX_BOT_HOPS}`\n"
        f"⏳ **Expires in:** `{max(0, timeout - age):.0f}s`",
        ephemeral=True,
    )


# ── Phase 4: command whitelist pre-hook + file-based message bus ─────────────
# Safe, non-destructive commands pass straight through; anything else needs an
# explicit `approve` reply in Discord (no reply within the timeout = deny).
COMMAND_WHITELIST_PREFIXES = (
    "git status", "git diff", "git log", "git show", "git branch",
    "pytest", "python -m unittest", "node --check",
    "dir", "ls", "echo", "whoami", "hostname",
)
COMMAND_APPROVAL_TIMEOUT = 120  # seconds

BUS_DIR = Path(HERMES_HOME) / "bus"


def is_command_whitelisted(cmd: str) -> bool:
    c = " ".join(cmd.strip().lower().split())
    return any(c == p or c.startswith(p + " ") for p in COMMAND_WHITELIST_PREFIXES)


def write_bus_message(sender: str, recipient: str, status: str = "idle",
                      task: str = "", output: str = ""):
    """One JSON file per message in .hermes/bus/, written atomically so other
    agents never read a partial file. Mirrors the Web UI's bus writer."""
    try:
        import tempfile as _tempfile
        ts = time.time()
        msg_id = f"{int(ts * 1000)}_{sender}"
        BUS_DIR.mkdir(parents=True, exist_ok=True)
        payload = {"id": msg_id, "sender": sender, "recipient": recipient,
                   "status": status, "task": task, "output": output, "ts": ts}
        tmp_fd, tmp_path = _tempfile.mkstemp(dir=str(BUS_DIR), prefix=".bus_", suffix=".tmp")
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            os.replace(tmp_path, BUS_DIR / f"{msg_id}.json")
        except Exception:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise
        return msg_id
    except Exception as e:
        log(f"[Bus] write failed: {e}")
        return None


async def check_and_handle_relay(prompt: str, send_func, author_id: int, action: str = "prompt") -> bool:
    if not prompt.lower().startswith("antigravity "):
        return False

    # Security: Enforce strict whitelist to prevent unauthorized RCE
    whitelist = [893349421893451818]
    if author_id not in whitelist:
        await send_func(f"❌ **Unauthorized:** You (User ID: `{author_id}`) do not have permission to execute Antigravity commands.")
        return True

    cmd = prompt[len("antigravity "):].strip()
    
    # Auto-detect action from command text if action is default "prompt"
    if action == "prompt":
        cmd_l = cmd.lower()
        if cmd_l == "status":
            action = "status"
        elif cmd_l in ["new-chat", "new_chat", "reset"]:
            action = "new-chat"
        elif cmd_l in ["history", "transcript"]:
            action = "history"

    # ── Phase 4 pre-hook: non-whitelisted commands need explicit approval ──
    if action == "prompt" and not is_command_whitelisted(cmd):
        write_bus_message("bridge", "user", status="busy",
                          task=f"approval-request: {cmd[:200]}")
        await send_func(
            f"⚠️ **Command not on the whitelist:**\n```\n{cmd[:500]}\n```\n"
            f"Reply `approve` within {COMMAND_APPROVAL_TIMEOUT}s to execute, or `deny` to cancel. "
            f"(No reply = deny.)"
        )

        def _approval_check(m):
            return m.author.id == author_id and m.content.strip().lower() in ("approve", "deny")

        try:
            reply = await client.wait_for("message", timeout=COMMAND_APPROVAL_TIMEOUT, check=_approval_check)
        except asyncio.TimeoutError:
            write_bus_message("bridge", "user", status="error",
                              task=f"approval-request: {cmd[:200]}", output="denied: timeout")
            await send_func("❌ **Denied** (no approval within the time limit). Command not executed.")
            return True
        if reply.content.strip().lower() != "approve":
            write_bus_message("bridge", "user", status="error",
                              task=f"approval-request: {cmd[:200]}", output="denied: by user")
            await send_func("❌ **Denied.** Command not executed.")
            return True
        write_bus_message("bridge", "user", status="done",
                          task=f"approval-request: {cmd[:200]}", output="approved: executing")
        await send_func("✅ Approved — executing.")

    req_id = str(time.time())
    _last_seen_in_id = None

    log(f"[Relay] Writing request {req_id} ({action}) for command: {cmd[:80]}")

    # ── Write input with lock coordination ──────────────────────────────
    if not await asyncio.to_thread(acquire_relay_lock, timeout=8.0):
        await send_func("⚠️ Relay is busy — another agent holds the lock. Try again shortly.")
        return True

    try:
        import tempfile
        tmp_fd, tmp_path = tempfile.mkstemp(dir=str(RELAY_DIR), prefix="antigravity_in_", suffix=".tmp")
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                json.dump({
                    "id": req_id,
                    "status": "pending",
                    "action": action,
                    "command": cmd,
                    "timestamp": time.time()
                }, f, indent=2)
            os.replace(tmp_path, RELAY_IN)
        except Exception:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise
    except Exception as e:
        await send_func(f"❌ Error writing relay input: {e}")
        return True
    finally:
        release_relay_lock()

    await send_func(f"⏳ Sent command to Antigravity (Request ID: `{req_id}`, Action: `{action}`). Waiting...")

    # ── Poll with contention detection & re-submit ──────────────────────
    deadline = time.monotonic() + RELAY_MAX_WAIT
    retry_idx = 0

    while time.monotonic() < deadline:
        await asyncio.sleep(RELAY_POLL_INTERVAL)

        # Check if our request was overwritten in the input file
        # (another agent may have written a different request)
        try:
            inp = json.loads(RELAY_IN.read_text(encoding="utf-8"))
            if inp.get("id") != req_id and inp.get("status") == "pending":
                _last_seen_in_id = inp.get("id")
                # Our request got bumped — re-submit with backoff
                if retry_idx < len(RELAY_RETRY_BACKOFF):
                    backoff = RELAY_RETRY_BACKOFF[retry_idx]
                    retry_idx += 1
                    log(f"[Relay] Request {req_id} got overwritten by {_last_seen_in_id} — re-submitting in {backoff}s")
                    await asyncio.sleep(backoff)

                    if await asyncio.to_thread(acquire_relay_lock, timeout=5.0):
                        try:
                            tmp_fd2, tmp_path2 = tempfile.mkstemp(dir=str(RELAY_DIR), prefix="antigravity_in_", suffix=".tmp")
                            try:
                                with os.fdopen(tmp_fd2, "w", encoding="utf-8") as f:
                                    json.dump({
                                        "id": req_id,
                                        "status": "pending",
                                        "action": action,
                                        "command": cmd,
                                        "timestamp": time.time(),
                                        "retry": retry_idx
                                    }, f, indent=2)
                                os.replace(tmp_path2, RELAY_IN)
                                log(f"[Relay] Re-submitted request {req_id} (retry {retry_idx})")
                            except Exception:
                                if os.path.exists(tmp_path2):
                                    os.remove(tmp_path2)
                                raise
                        except Exception as e:
                            log(f"[Relay] Re-submit error: {e}")
                        finally:
                            release_relay_lock()
                continue
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            pass

        # Check output file for our response
        exists = await asyncio.to_thread(RELAY_OUT.exists)
        if not exists:
            continue

        try:
            def _read_output():
                return json.loads(RELAY_OUT.read_text(encoding="utf-8"))
            data = await asyncio.to_thread(_read_output)
            if data.get("id") != req_id:
                continue  # output is for a different request

            status = data.get("status", "")
            output = data.get("output", "No output returned.")

            if status == "completed":
                if action == "history" and len(output) > 1800:
                    import io
                    fp = io.BytesIO(output.encode('utf-8'))
                    file = discord.File(fp, filename="antigravity_history.md")
                    await send_func(content="✅ **Antigravity History Transcript:**", file=file)
                else:
                    await _send_long(send_func, f"🤖 **Antigravity Response:**\n{output}")
                state_manager.set_state("user", f"relay_complete_{req_id}")
                return True

            if status == "failed":
                error_msg = data.get("error", output)
                await send_func(f"❌ **Antigravity Error:**\n{error_msg}")
                state_manager.set_state("user", f"relay_failed_{req_id}")
                return True

        except (json.JSONDecodeError, OSError):
            pass

    await send_func(f"❌ Timed out waiting for Antigravity response (Request ID: `{req_id}`).")
    state_manager.set_state("user", f"relay_timeout_{req_id}")
    return True


async def check_and_handle_opencode_relay(prompt: str, send_func, author_id: int, action: str = "prompt") -> bool:
    if not prompt.lower().startswith("oc-desktop ") and not prompt.lower().startswith("/oc-desktop ") and not prompt.lower().startswith("oc-desktop:"):
        return False

    cmd = prompt.split(" ", 1)[1].strip() if " " in prompt else ""

    if action == "prompt":
        cmd_l = cmd.lower()
        if cmd_l in ("status",):
            action = "status"
        elif cmd_l in ("new-chat", "new_chat", "reset"):
            action = "new-chat"
        elif cmd_l in ("history", "transcript"):
            action = "history"

    req_id = str(time.time())
    log(f"[OCRelay] Writing request {req_id} ({action}) for: {cmd[:80]}")

    try:
        import tempfile
        tmp_fd, tmp_path = tempfile.mkstemp(dir=str(RELAY_DIR), prefix="opencode_in_", suffix=".tmp")
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                json.dump({
                    "id": req_id, "status": "pending",
                    "action": action, "command": cmd,
                    "timestamp": time.time()
                }, f, indent=2)
            os.replace(tmp_path, OC_RELAY_IN)
        except Exception:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise
    except Exception as e:
        await send_func(f"❌ Error writing OpenCode relay input: {e}")
        return True

    initial_msg = await send_func(f"⏳ OpenCode Desktop: sent `{action}` command, waiting...")

    deadline = time.monotonic() + OC_RELAY_MAX_WAIT
    last_streamed = ""
    last_edit = 0.0
    while time.monotonic() < deadline:
        await asyncio.sleep(OC_RELAY_POLL_INTERVAL)
        try:
            data = json.loads(OC_RELAY_OUT.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            continue
        if data.get("id") != req_id:
            continue
        status = data.get("status", "")
        output = data.get("output", "No output returned.")
        if status == "streaming" and output != last_streamed:
            last_streamed = output
            now = time.monotonic()
            if now - last_edit >= 3.0:
                last_edit = now
                try:
                    truncated = output[:1900] + "\n…" if len(output) > 1900 else output
                    await initial_msg.edit(content=f"💻 **OpenCode Desktop** (streaming…)\n{truncated}")
                except:
                    pass
            continue
        if status == "completed":
            try:
                if action == "history" and len(output) > 1800:
                    import io
                    fp = io.BytesIO(output.encode("utf-8"))
                    file = discord.File(fp, filename="opencode_history.md")
                    await initial_msg.edit(content="✅ **OpenCode Desktop History:**", attachments=[])
                    await send_func(content="✅ **OpenCode Desktop History:**", file=file)
                elif len(output) > 1900:
                    await initial_msg.edit(content="✅ **OpenCode Desktop Response:** (full output below)")
                    await _send_long(send_func, f"💻 **OpenCode Desktop Response:**\n{output}")
                else:
                    await initial_msg.edit(content=f"💻 **OpenCode Desktop Response:**\n{output}")
            except:
                await _send_long(send_func, f"💻 **OpenCode Desktop Response:**\n{output}")
            return True
        if status == "failed":
            try:
                await initial_msg.edit(content=f"❌ **OpenCode Desktop Error:**\n{data.get('error', output)[:1900]}")
            except:
                await send_func(f"❌ **OpenCode Desktop Error:**\n{data.get('error', output)}")
            return True

    try:
        await initial_msg.edit(content=f"❌ Timed out waiting for OpenCode Desktop response (ID: `{req_id}`).")
    except:
        await send_func(f"❌ Timed out waiting for OpenCode Desktop response (Request ID: `{req_id}`).")
    return True


@client.event
async def on_message(message):
    global _last_response_time
    if message.author == client.user:
        return

    # Turn-based state machine gate
    if not message.author.bot:
        state_manager.set_state("user", "user")
        
        # Intercept and execute text-based slash commands in DMs or channels
        content_strip = message.content.strip()
        if content_strip.startswith("/"):
            parts = content_strip.split()
            cmd = parts[0].lower()
            args = parts[1:]
            
            # 1. /web-llm-login
            if cmd == "/web-llm-login":
                provider = ""
                for arg in args:
                    if arg.lower().startswith("provider:"):
                        provider = arg.split(":", 1)[1].strip().lower()
                    elif arg.lower() in ["gemini", "chatgpt", "claude"]:
                        provider = arg.lower()
                if not provider and args:
                    provider = args[0].lower()
                    
                whitelist = [893349421893451818]
                if message.author.id not in whitelist:
                    await message.channel.send("❌ Unauthorized: You do not have permission to log in.")
                    return
                if provider not in ["chatgpt", "claude", "gemini"]:
                    await message.channel.send("❌ Invalid provider. Choose chatgpt, claude, or gemini.")
                    return
                    
                await message.channel.send(f"⏳ Launching manual login window for **{provider.upper()}**. Please log in on the host machine. You have 5 minutes...")
                
                async def run_login():
                    success = await browser_mgr.login(provider)
                    if success:
                        await message.channel.send(f"✅ Successfully logged in and updated session for **{provider.upper()}**!")
                    else:
                        await message.channel.send(f"❌ Login failed or timed out for **{provider.upper()}**.")
                client.loop.create_task(run_login())
                return
                
            # 1.1 /web-session text command
            elif cmd == "/web-session":
                if len(args) < 2:
                    await message.channel.send("❌ Usage: `/web-session <action> <provider> [session] [new_name]`")
                    return
                action = args[0].lower()
                provider = args[1].lower()
                if provider not in ["chatgpt", "claude", "gemini"]:
                    await message.channel.send("❌ Invalid provider. Choose chatgpt, claude, or gemini.")
                    return
                    
                if action == "list":
                    sessions = browser_mgr.session_registry.get_sessions(provider)
                    if not sessions:
                        await message.channel.send(f"No saved sessions for **{provider.upper()}**.")
                        return
                    msg = f"Saved chat sessions for **{provider.upper()}**:\n"
                    for s in sessions:
                        msg += f"• **{s['id']}**: {s['title']} — <{s['url']}>\n"
                    await message.channel.send(msg[:1900])
                elif action == "rename":
                    if len(args) < 4:
                        await message.channel.send("❌ Usage: `/web-session rename <provider> <session> <new_name>`")
                        return
                    session = args[2]
                    new_name = " ".join(args[3:])
                    success = browser_mgr.session_registry.rename_session(provider, session, new_name)
                    if success:
                        await message.channel.send(f"✅ Renamed session '{session}' to '{new_name}' for **{provider.upper()}**.")
                    else:
                        await message.channel.send(f"❌ Session '{session}' not found for **{provider.upper()}**.")
                elif action == "delete":
                    if len(args) < 3:
                        await message.channel.send("❌ Usage: `/web-session delete <provider> <session>`")
                        return
                    session = args[2]
                    success = browser_mgr.session_registry.delete_session(provider, session)
                    if success:
                        await message.channel.send(f"✅ Removed session '{session}' from registry for **{provider.upper()}**.")
                    else:
                        await message.channel.send(f"❌ Session '{session}' not found for **{provider.upper()}**.")
                elif action == "switch":
                    if len(args) < 3:
                        await message.channel.send("❌ Usage: `/web-session switch <provider> <session>`")
                        return
                    session = args[2]
                    await message.channel.send(f"⏳ Switching active conversation to '{session}'...")
                    result = await browser_mgr.query(provider, "", session_id_or_name=session)
                    if result.success:
                        await message.channel.send(f"✅ Switched active conversation for **{provider.upper()}** to '{session}'.")
                    else:
                        await message.channel.send(f"❌ Failed to switch: {result.error}")
                elif action == "new":
                    session_name = args[2] if len(args) > 2 else None
                    await message.channel.send(f"⏳ Starting new conversation for **{provider.upper()}**...")
                    result = await browser_mgr.query(provider, "Hello", new_conversation=True)
                    if result.success:
                        sessions = browser_mgr.session_registry.get_sessions(provider)
                        if sessions and session_name:
                            latest = sessions[-1]
                            browser_mgr.session_registry.rename_session(provider, latest["id"], session_name)
                            await message.channel.send(f"✅ Started a fresh conversation for **{provider.upper()}** named '{session_name}'.")
                        else:
                            await message.channel.send(f"✅ Started a fresh conversation for **{provider.upper()}**.")
                    else:
                        await message.channel.send(f"❌ Failed to start new chat: {result.error}")
                elif action == "history":
                    if len(args) < 3:
                        await message.channel.send("❌ Usage: `/web-session history <provider> <session>`")
                        return
                    session = args[2]
                    await message.channel.send(f"⏳ Fetching history for '{session}'...")
                    result = await browser_mgr.get_history(provider, session)
                    if result.success:
                        transcript = result.response
                        if len(transcript) <= 1800:
                            await message.channel.send(f"### History for **{provider.upper()}** session '{session}':\n{transcript}")
                        else:
                            import io
                            fp = io.BytesIO(transcript.encode('utf-8'))
                            file = discord.File(fp, filename=f"{provider}_history_{session}.md")
                            await message.channel.send(f"✅ History transcript for **{provider.upper()}** session '{session}':", file=file)
                    else:
                        await message.channel.send(f"❌ Failed to fetch history: {result.error}")
                return

            # 2. /web-llm, /chatgpt, /claude, /gemini, /deepseek fallback
            elif cmd in ["/web-llm", "/chatgpt", "/claude", "/gemini", "/deepseek"]:
                provider = "auto"
                prompt_str = ""
                if cmd == "/chatgpt":
                    provider = "chatgpt"
                    prompt_str = " ".join(args)
                elif cmd == "/claude":
                    provider = "claude"
                    prompt_str = " ".join(args)
                elif cmd == "/gemini":
                    provider = "gemini"
                    prompt_str = " ".join(args)
                elif cmd == "/deepseek":
                    provider = "deepseek"
                    prompt_str = " ".join(args)
                else:
                    if len(args) >= 2:
                        first_arg = args[0].lower()
                        if first_arg.startswith("provider:"):
                            provider = first_arg.split(":", 1)[1].strip()
                            prompt_str = " ".join(args[1:])
                        elif first_arg in ["gemini", "deepseek", "chatgpt", "claude", "auto"]:
                            provider = first_arg
                            prompt_str = " ".join(args[1:])
                        else:
                            prompt_str = " ".join(args)
                    elif args:
                        prompt_str = " ".join(args)
                    
                if prompt_str.startswith("prompt:"):
                    prompt_str = prompt_str[7:].strip()
                    
                session_name = None
                # Parse session name/ID if prompt_str starts with s:<name> or session:<name>
                import re
                session_match = re.match(r"^\s*(?:session|s):(\S+)(.*)", prompt_str, re.IGNORECASE | re.DOTALL)
                if session_match:
                    session_name = session_match.group(1).strip()
                    prompt_str = session_match.group(2).strip()

                if not prompt_str and not session_name:
                    await message.channel.send("❌ Prompt cannot be empty.")
                    return
                if not browser_mgr:
                    await message.channel.send("❌ Browser manager is not running.")
                    return
                    
                local_files = []
                if message.attachments:
                    try:
                        temp_dir = Path(browser_mgr.config.downloads_dir)
                        temp_dir.mkdir(parents=True, exist_ok=True)
                        for att in message.attachments:
                            local_path = temp_dir / att.filename
                            await att.save(str(local_path))
                            local_files.append(str(local_path))
                            log(f"Downloaded text attachment {att.filename} to {local_path}")
                    except Exception as e:
                        log(f"Failed to download attachments: {e}")
                        await message.channel.send(f"⚠️ Failed to download attachments: {e}")
                        return

                async with message.channel.typing():
                    try:
                        result = await browser_mgr.query(provider, prompt_str, file_paths=local_files, session_id_or_name=session_name)
                        if result.success:
                            state_manager.transition_by_response(result.response, "bridge")
                            await _send_long(message.channel.send, result.response)
                            if hasattr(result, "file_paths") and result.file_paths:
                                files = [discord.File(path) for path in result.file_paths]
                                try:
                                    await message.channel.send(files=files)
                                except Exception as e:
                                    await message.channel.send(f"❌ Failed to send files: {e}")
                        else:
                            msg = f"❌ **Error executing query via {result.provider}:** {result.error}"
                            if result.screenshot_path:
                                file_scr = discord.File(result.screenshot_path, filename="error_screenshot.png")
                                await message.channel.send(content=msg, file=file_scr)
                            else:
                                await message.channel.send(msg)
                    except Exception as e:
                        await message.channel.send(f"❌ Error: {e}")
                    finally:
                        for fpath in local_files:
                            try:
                                if os.path.exists(fpath):
                                    os.remove(fpath)
                                    log(f"Cleaned up temporary file: {fpath}")
                            except Exception as e:
                                log(f"Failed to delete temporary file {fpath}: {e}")
                return
                
            # 3. /web-llm-status
            elif cmd == "/web-llm-status":
                if not browser_mgr:
                    await message.channel.send("❌ Browser manager is not running.")
                    return
                health = browser_mgr.session_manager.get_health()
                rl_status = browser_mgr.rate_limit_tracker.get_status()
                lines = ["🤖 **Web LLM Browser Automation Status**"]
                for p in ["gemini", "chatgpt", "claude"]:
                    p_health = health.get(p, {})
                    status = p_health.get("status", "unknown")
                    last_ver = p_health.get("last_verified_str", "never")
                    rl = rl_status.get(p, {})
                    rate_limited = rl.get("rate_limited", False)
                    cooldown = rl.get("remaining_seconds", 0.0)
                    status_emoji = "🟢" if status == "healthy" else ("🟡" if status == "rate_limited" else "🔴")
                    rl_str = f"⚠️ Cooldown: {cooldown:.0f}s" if rate_limited else "✅ Ready"
                    lines.append(f"• **{p.upper()}**: {status_emoji} `{status}` | Last Verified: `{last_ver}` | Rate Limit: {rl_str}")
                await message.channel.send("\n".join(lines))
                return
                
            # 4. /web-llm-session
            elif cmd == "/web-llm-session":
                provider = "gemini"
                action = "verify"
                for arg in args:
                    arg_l = arg.lower()
                    if arg_l.startswith("provider:"):
                        provider = arg_l.split(":", 1)[1].strip()
                    elif arg_l.startswith("action:"):
                        action = arg_l.split(":", 1)[1].strip()
                    elif arg_l in ["gemini", "chatgpt", "claude"]:
                        provider = arg_l
                    elif arg_l in ["verify", "invalidate", "new-chat"]:
                        action = arg_l
                if not browser_mgr:
                    await message.channel.send("❌ Browser manager is not running.")
                    return
                try:
                    if action == "verify":
                        page = await browser_mgr.get_page(provider)
                        adapter = browser_mgr.adapters[provider]
                        success = await browser_mgr.session_manager.verify_session(page, adapter)
                        status = "healthy" if success else "expired/unauthenticated"
                        await message.channel.send(f"Session status for **{provider.upper()}**: `{status}`")
                    elif action == "invalidate":
                        await browser_mgr.session_manager.invalidate(provider)
                        await message.channel.send(f"Session invalidated for **{provider.upper()}**.")
                    elif action == "new-chat":
                        page = await browser_mgr.get_page(provider)
                        adapter = browser_mgr.adapters[provider]
                        await adapter.new_conversation(page)
                        await message.channel.send(f"Started fresh conversation for **{provider.upper()}**.")
                except Exception as e:
                    await message.channel.send(f"Error executing action: {e}")
                return
                
            # 5. /opencode
            elif cmd == "/opencode":
                prompt_str = " ".join(args)
                if not prompt_str:
                    await message.channel.send("❌ Prompt cannot be empty.")
                    return
                
                local_files = []
                if message.attachments:
                    try:
                        temp_dir = Path(browser_mgr.config.downloads_dir)
                        temp_dir.mkdir(parents=True, exist_ok=True)
                        for att in message.attachments:
                            local_path = temp_dir / att.filename
                            await att.save(str(local_path))
                            local_files.append(str(local_path))
                            log(f"Downloaded text attachment {att.filename} to {local_path}")
                    except Exception as e:
                        log(f"Failed to download attachments: {e}")
                        await message.channel.send(f"⚠️ Failed to download attachments: {e}")
                        return

                async with message.channel.typing():
                    async def send_fn(text=None, **kwargs):
                        if text:
                            state_manager.transition_by_response(text, "bridge")
                            await message.channel.send(content=text, **kwargs)
                        else:
                            await message.channel.send(**kwargs)
                    try:
                        # Fetch recent channel messages as context!
                        history_context = await get_channel_context_history(message.channel, client, limit=15)
                        if history_context:
                            formatted_history = ""
                            for h in history_context:
                                if h['role'] == 'assistant':
                                    formatted_history += f"- RoketPunchaBluu: {h['content']}\n"
                                else:
                                    formatted_history += f"- {h['content']}\n"
                            context_prompt = f"[Recent Channel History:\n{formatted_history}]\n\nUser's prompt: {prompt_str}"
                        else:
                            context_prompt = prompt_str
                        await _process_prompt_with_fallback(send_fn, context_prompt, str(message.author), "msg", file_paths=local_files, force_opencode=True)
                    finally:
                        for fpath in local_files:
                            try:
                                if os.path.exists(fpath):
                                    os.remove(fpath)
                                    log(f"Cleaned up temporary file: {fpath}")
                            except Exception as e:
                                log(f"Failed to delete temporary file {fpath}: {e}")
                return
                
            # 6. /status
            elif cmd == "/status":
                uptime = time.time() - _START_TIME
                hours, rem = divmod(int(uptime), 3600)
                mins, secs = divmod(rem, 60)
                sid = load_persistent_session()
                server_ok = "unknown"
                try:
                    req = urllib.request.Request(f"{OPENSERVER_URL}/session", method="GET")
                    if SERVER_PASS:
                        auth = base64.b64encode(f"opencode:{SERVER_PASS}".encode()).decode()
                        req.add_header("Authorization", f"Basic {auth}")
                    await asyncio.to_thread(urllib.request.urlopen, req, timeout=5)
                    server_ok = "online"
                except Exception:
                    server_ok = "unreachable"
                msg_text = (
                    f"**RoketPunchaBluu**\n"
                    f"Uptime: {hours}h {mins:02d}m {secs:02d}s\n"
                    f"Session: {sid or 'none'}\n"
                    f"Reused: {_REUSED_SESSION_COUNT} times\n"
                    f"OpenCode server: {server_ok}\n"
                    f"Channel: {CHANNEL_ID or 'all'}"
                )
                await message.channel.send(msg_text)
                return
                
            # 7. /session
            elif cmd == "/session":
                action = "status"
                if args:
                    action = args[0].lower()
                    if action.startswith("action:"):
                        action = action.split(":", 1)[1].strip()
                if action == "new":
                    sid = await asyncio.to_thread(create_session)
                    save_persistent_session(sid)
                    global _SYSTEM_CONTEXT
                    _SYSTEM_CONTEXT = None
                    await message.channel.send(f"🔄 Started a fresh session: `{sid[:16]}...`")
                elif action == "status":
                    sid = load_persistent_session()
                    if sid:
                        await message.channel.send(f"Current session: `{sid[:16]}...`")
                    else:
                        await message.channel.send("No active session.")
                elif action == "show":
                    sid = load_persistent_session()
                    if not sid:
                        await message.channel.send("No active session.")
                        return
                    try:
                        msgs = await asyncio.to_thread(get_messages, sid)
                        if not msgs:
                            await message.channel.send("Session is empty.")
                            return
                        text = f"Session `{sid[:16]}...` — message log:\n"
                        for m in msgs[-8:]:
                            role = m.get("role", "?")
                            content = m.get("content", "")
                            text += f"\n**{role}:** {content[:200]}"
                        await message.channel.send(text[:1900])
                    except Exception as e:
                        await message.channel.send(f"Error: {e}")
                else:
                    await message.channel.send("Use `/session new` to reset or `/session status` to check.")
                return
                
            # 8. /reset-turn
            elif cmd == "/reset-turn":
                state_manager.set_state("user", str(message.author))
                await message.channel.send("🔄 The Discord bot network active turn has been reset to **user**.")
                return
                
            # 9. /status-turn
            elif cmd == "/status-turn":
                state = state_manager.get_state()
                age = time.time() - state.get("last_updated", 0)
                hops = state.get("hop_count", 0)
                timeout = state_manager.TURN_TIMEOUT_SECONDS
                await message.channel.send(
                    f"🎙️ **Active turn:** `{state['active_turn']}`\n"
                    f"👤 **Set by:** `{state['requester']}`\n"
                    f"⏱️ **Age:** `{age:.1f}s`\n"
                    f"🔄 **Hop count:** `{hops}` / `{state_manager.MAX_BOT_HOPS}`\n"
                    f"⏳ **Expires in:** `{max(0, timeout - age):.0f}s`"
                )
                return
                
            # 10. /web-do
            elif cmd == "/web-do":
                if not args:
                    await message.channel.send("❌ Usage: `/web-do <objective>`")
                    return
                if not browser_mgr:
                    await message.channel.send("❌ Browser manager not running.")
                    return

                global _cancel_event
                _cancel_event = asyncio.Event()
                local_cancel = _cancel_event
                objective_str = " ".join(args)

                status_msg = None

                async def send_progress_msg(msg: str):
                    nonlocal status_msg
                    try:
                        if status_msg is None:
                            status_msg = await message.channel.send(msg)
                        else:
                            await status_msg.edit(content=msg)
                    except Exception:
                        pass

                await message.channel.send(
                    f"🌐 **Starting web agent**\n*{objective_str[:100]}*\nThis may take 1\u20135 minutes..."
                )

                async with browser_mgr._agent_lock:
                    async with message.channel.typing():
                        try:
                            result = await web_do(
                                objective_str,
                                browser_mgr,
                                cancel_token=local_cancel,
                                progress_cb=send_progress_msg,
                                model_name=MODEL_NAME,
                            )
                            state_manager.transition_by_response(result, "bridge")
                            await _send_long(message.channel.send, result)

                            if browser_mgr and getattr(browser_mgr.config, "agent_save_cookies", True):
                                if browser_mgr._agent_context is not None:
                                    try:
                                        agent_session_path = browser_mgr.config.sessions_dir / "agent_session.json"
                                        browser_mgr.config.sessions_dir.mkdir(parents=True, exist_ok=True)
                                        await browser_mgr._agent_context.storage_state(path=str(agent_session_path))
                                        log(f"Agent cookies saved to {agent_session_path}")
                                    except Exception as cookie_err:
                                        log(f"Failed to save agent cookies: {cookie_err}")
                        except Exception as e:
                            log(f"/web-do msg error: {e}")
                            await message.channel.send(f"❌ Web agent error: {e}")
                return

            # 11. /help
            elif cmd == "/help":
                help_text = (
                    "**Available text commands in DMs:**\n"
                    "`/opencode <prompt>` — Send a prompt to OpenCode\n"
                    "`/status` — Check bridge and server health\n"
                    "`/session new` — Reset conversation (fresh session)\n"
                    "`/session status` — Show current session ID\n"
                    "`/session show` — Show recent message history\n"
                    "`/web-llm <provider> <prompt>` — Query an LLM web UI via browser automation\n"
                    "`/web-llm-status` — Show web LLM session health and rate limits\n"
                    "`/web-llm-login <provider>` — Launch manual login flow for a provider\n"
                    "`/web-llm-session <provider> <action>` — Manage browser sessions (verify, invalidate, new-chat)\n"
                    "`/web-do <objective>` — Autonomous web agent (Wikipedia, Google, Amazon, etc.)\n"
                    "`/web-do-login <url>` — Save login cookies for the agent\n"
                    "`/web-do-logout` — Clear saved agent session\n"
                    "`/web-do-notes <domain>` — Show agent history for a site\n"
                    "`/web-do-trace` — Download last run's step trace\n"
                    "`/web-do-resume` — Resume a cancelled/crashed task\n"
                    "`/reset-turn` — Force-reset the turn state\n"
                    "`/status-turn` — Show current turn state\n"
                    "`/help` — Show this message"
                )
                await message.channel.send(help_text)
                return
    else:
        if not state_manager.check_turn("bridge"):
            return

    prompt = None

    # Auto-respond in DMs (no slash cmd needed, no channel restriction)
    if isinstance(message.channel, discord.DMChannel):
        prompt = message.content.strip()
        log(f"DM from {message.author} (ID:{message.author.id}): \"{message.content[:100]}\"")

    # Check if bot is mentioned directly or by role
    bot_mentioned = (client.user in message.mentions)
    if not bot_mentioned and message.guild and message.guild.me:
        bot_mentioned = any(role in message.guild.me.roles for role in message.role_mentions)

    # @mentions work in any channel (bridge can be summoned anywhere)
    if not prompt and bot_mentioned:
        # Check if the mention is in the text if sender is a bot (exclude reply pings)
        if message.author.bot:
            mention_in_text = (
                f"<@{client.user.id}>" in message.content or 
                f"<@!{client.user.id}>" in message.content or
                (message.guild and message.guild.me and any(f"<@&{role.id}>" in message.content for role in message.guild.me.roles))
            )
            if not mention_in_text:
                return

        content = message.content
        # Only strip the bot's own mentions
        content = content.replace(f"<@{client.user.id}>", "").replace(f"<@!{client.user.id}>", "")
        if message.guild and message.guild.me:
            for role in message.guild.me.roles:
                content = content.replace(f"<@&{role.id}>", "")
        prompt = content.strip()
        log(f"@mention from {message.author} in {message.channel}: \"{prompt[:100]}\"")

    # /opencode prefix works in any channel
    if not prompt and message.content.startswith("/opencode"):
        prompt = message.content[len("/opencode"):].strip()
        log(f"/opencode from {message.author} in {message.channel}: \"{prompt[:100]}\"")



    if not prompt:
        return

    # ── Browse-mode decision ──────────────────────────────────
    if browser_mgr and getattr(browser_mgr.config, "agent_browse_mode_enabled", True):
        if not message.content.startswith("/"):
            try:
                executor = TaskExecutor(browser_mgr, model_name=MODEL_NAME)
                mode, result = await executor.execute(prompt)

                if mode == "workflow":
                    try:
                        log(f"Workflow triggered for: {prompt[:60]}")
                        thinking = await message.channel.send(
                            "\U0001f9e0 **Researching...**"
                        )

                        async def on_progress(emoji: str, status: str):
                            try:
                                await thinking.edit(
                                    content=f"{emoji} **{status.capitalize()}**"
                                )
                            except Exception:
                                pass

                        wf_executor = WorkflowExecutor(browser_mgr, model_name=MODEL_NAME)
                        result = await wf_executor.execute(prompt, progress_callback=on_progress)
                        if result:
                            await thinking.edit(content=result)
                            return
                    except Exception as wf_err:
                        log(f"Workflow failed, falling back: {wf_err}")

                if mode == "search":
                    if result:
                        log(f"Search triggered for: {prompt[:60]}")
                        await message.channel.send(
                            f"\U0001f50d **Search results:**\n\n{result}"
                        )
                        return
                elif mode == "extract":
                    if result:
                        log(f"Extract triggered for: {prompt[:60]}")
                        await message.channel.send(
                            f"\U0001f4c4 **Extracted content:**\n\n{result}"
                        )
                        return
                elif mode == "browse":
                    log(f"Browse triggered for: {prompt[:60]}")
                    thinking = await message.channel.send(
                        "\U0001f50d **Researching...** Let me look that up for you."
                    )
                    await thinking.edit(content=result)
                    if browser_mgr and browser_mgr._agent_context is not None:
                        try:
                            sp = browser_mgr.config.sessions_dir / "agent_session.json"
                            browser_mgr.config.sessions_dir.mkdir(parents=True, exist_ok=True)
                            await browser_mgr._agent_context.storage_state(path=str(sp))
                        except Exception:
                            pass
                    return
                # mode == "answer" -> fall through to normal chat
            except Exception as auto_err:
                log(f"Browse-mode failed, falling back to normal response: {auto_err}")

    # Check if this is an Antigravity relay command
    if await check_and_handle_relay(prompt, message.channel.send, message.author.id):
        return

    # Check if this is an OpenCode Desktop relay command
    if await check_and_handle_opencode_relay(prompt, message.channel.send, message.author.id):
        return

    local_files = []
    if message.attachments:
        try:
            temp_dir = Path(browser_mgr.config.downloads_dir)
            temp_dir.mkdir(parents=True, exist_ok=True)
            for att in message.attachments:
                local_path = temp_dir / att.filename
                await att.save(str(local_path))
                local_files.append(str(local_path))
                log(f"Downloaded text attachment {att.filename} to {local_path}")
        except Exception as e:
            log(f"Failed to download attachments: {e}")
            await message.channel.send(f"⚠️ Failed to download attachments: {e}")
            return

    async with message.channel.typing():
        async def send(text=None, **kwargs):
            if text:
                final_text = text
                if message.author.id == IM_MINKOOK_ID:
                    mention_str = f"<@{IM_MINKOOK_ID}>"
                    if mention_str not in text and f"<@!{IM_MINKOOK_ID}>" not in text:
                        final_text = f"{mention_str} {text}"
                state_manager.transition_by_response(final_text, "bridge")
                await message.channel.send(content=final_text, **kwargs)
            else:
                await message.channel.send(**kwargs)
        try:
            _last_response_time = time.time()
            # Fetch recent channel messages as context!
            history_context = await get_channel_context_history(message.channel, client, limit=15)
            if history_context:
                formatted_history = ""
                for h in history_context:
                    if h['role'] == 'assistant':
                        formatted_history += f"- RoketPunchaBluu: {h['content']}\n"
                    else:
                        formatted_history += f"- {h['content']}\n"
                context_prompt = f"[Recent Channel History:\n{formatted_history}]\n\nUser's prompt: {prompt}"
            else:
                context_prompt = prompt
            await _process_prompt_with_fallback(send, context_prompt, str(message.author), "msg", file_paths=local_files)
        except Exception as e:
            log(f"  -> msg handler error: {e}")
            await message.channel.send(f"Error: {e}")
        finally:
            for fpath in local_files:
                try:
                    if os.path.exists(fpath):
                        os.remove(fpath)
                        log(f"Cleaned up temporary file: {fpath}")
                except Exception as e:
                    log(f"Failed to delete temporary file {fpath}: {e}")


async def get_channel_context_history(channel, bot_client, limit=15):
    history = []
    try:
        async for msg in channel.history(limit=limit):
            content = msg.content.strip()
            if not content and not msg.attachments:
                continue
            if msg.attachments:
                files_str = ", ".join([att.filename for att in msg.attachments])
                content = f"{content}\n[Attachments: {files_str}]".strip()
            if msg.author.id == bot_client.user.id:
                history.append({"role": "assistant", "content": content})
            else:
                author_name = msg.author.display_name
                history.append({"role": "user", "content": f"{author_name}: {content}"})
    except Exception as e:
        log(f"Failed to fetch channel history: {e}")
    history.reverse()
    return history


async def _send_long(sink, text):
    if len(text) <= 1900:
        await sink(text)
        return
        
    parts = []
    current_part = []
    current_length = 0
    in_code_block = False
    code_block_lang = "html"  # Default fallback
    
    lines = []
    for line in text.split("\n"):
        if len(line) > 1800:
            for i in range(0, len(line), 1800):
                lines.append(line[i:i+1800])
        else:
            lines.append(line)
    for line in lines:
        if line.strip().startswith("```"):
            in_code_block = not in_code_block
            if in_code_block:
                lang = line.strip()[3:].strip()
                if lang:
                    code_block_lang = lang

        # If adding this line exceeds 1900 chars (allocating extra space to close code blocks)
        extra_space = 10 if in_code_block else 0
        if current_length + len(line) + 1 + extra_space > 1900:
            if in_code_block:
                current_part.append("```")
            
            parts.append("\n".join(current_part))
            
            # Start the new part
            current_part = []
            if in_code_block:
                current_part.append(f"```{code_block_lang}")
            current_part.append(line)
            current_length = sum(len(l) + 1 for l in current_part)
        else:
            current_part.append(line)
            current_length += len(line) + 1

    if current_part:
        parts.append("\n".join(current_part))

    for part in parts:
        if part.strip():
            await sink(part)


# ---------------------------------------------------------------------------
# File-watcher: bridges Hermes prompts into the Discord channel via OpenCode
# ---------------------------------------------------------------------------
HERMES_PROMPT_FILE = os.path.join(SCRIPT_DIR, ".hermes_prompt")
_LAST_PROMPT_MTIME = 0

async def watch_hermes_prompts():
    """Poll .hermes_prompt file for prompts from Hermes."""
    await client.wait_until_ready()
    # Resolve the target channel
    target_id = os.environ.get("CHANNEL_ID", "")
    if not target_id:
        log("[Hermes watcher] No CHANNEL_ID set, disabled")
        return
    try:
        channel = client.get_channel(int(target_id))
        if not channel:
            log(f"[Hermes watcher] Channel {target_id} not found, disabled")
            return
    except ValueError:
        return

    global _LAST_PROMPT_MTIME
    log(f"[Hermes watcher] Watching {HERMES_PROMPT_FILE} for commands...")

    while not client.is_closed():
        try:
            if os.path.exists(HERMES_PROMPT_FILE):
                mtime = os.path.getmtime(HERMES_PROMPT_FILE)
                if mtime > _LAST_PROMPT_MTIME:
                    with open(HERMES_PROMPT_FILE, "r", encoding="utf-8") as f:
                        prompt = f.read().strip()
                    # Clear file immediately to prevent re-read
                    with open(HERMES_PROMPT_FILE, "w") as f:
                        f.write("")
                    _LAST_PROMPT_MTIME = time.time()

                    if prompt:
                        log(f"[Hermes watcher] Received: \"{prompt[:80]}\"")
                        # Turn gate: only process if it's Bridge's turn
                        if not state_manager.check_turn("bridge"):
                            log(f"[Hermes watcher] Not bridge's turn, deferring prompt")
                            await asyncio.sleep(1)
                            continue
                        # Dispatch through OpenCode and send to channel
                        async def send_to_channel(text):
                            state_manager.transition_by_response(text, "bridge")
                            await channel.send(text)
                        try:
                            await _process_prompt_with_fallback(send_to_channel, prompt, "Hermes", "hermes")
                        except Exception as e:
                            log(f"[Hermes watcher] Error: {e}")
                            await channel.send(f"Error: {e}")
        except Exception as e:
            log(f"[Hermes watcher] Poll error: {e}")
        await asyncio.sleep(3)


background_tasks = set()

# Start the Hermes prompt watcher after the client is ready
@client.event
async def on_ready():
    log(f"Logged in as {client.user} (ID: {client.user.id})")
    # Pre-warm the context cache on connect
    ctx = build_system_context()
    ctx_len = len(ctx)
    ctx_lines = len(ctx.split(chr(10)))
    log(f"Hermes context loaded ({ctx_len} chars, {ctx_lines} sections)")
    # Sync slash commands with Discord
    try:
        if CHANNEL_ID:
            channel = client.get_channel(int(CHANNEL_ID))
            if channel:
                tree.copy_global_to(guild=channel.guild)
                synced = await tree.sync(guild=channel.guild)
                log(f"Guild slash commands synced ({len(synced)})")
                # Also sync globally so they are available in DMs (takes up to 1 hr to propagate)
                await tree.sync()
                log("Global slash commands synced (propagating...)")
                await channel.send("🟢 RoketPunchaBluu is online")
            else:
                await tree.sync()
                log("Global slash commands synced")
        else:
            await tree.sync()
            log("Global slash commands synced")
    except Exception as e:
        log(f"Slash sync error: {e}")
    # Start the Hermes watcher task (runs in background listening for file prompts)
    t1 = client.loop.create_task(watch_hermes_prompts())
    background_tasks.add(t1)
    t1.add_done_callback(background_tasks.discard)
    log(f"Hermes prompt watcher started")

    # Start BrowserManager in background
    global browser_mgr
    try:
        cfg = BrowserConfig.load_from_env()
        cfg.ensure_dirs()
        browser_mgr = BrowserManager(cfg)
        log("Initializing BrowserManager (Playwright)...")
        async def start_mgr():
            try:
                await browser_mgr.start()
                log("BrowserManager started successfully (Playwright online)")
                # Start the Web UI server in background sharing this browser_mgr instance
                try:
                    from browser_automation.webui.webui_server import start_webui_server
                    t2 = client.loop.create_task(start_webui_server(browser_mgr))
                    background_tasks.add(t2)
                    t2.add_done_callback(background_tasks.discard)
                    log("Web UI server task started on port 5000")
                except Exception as webui_err:
                    log(f"Failed to start Web UI server: {webui_err}")
            except Exception as e:
                log(f"Failed to start BrowserManager in task: {e}")
        t3 = client.loop.create_task(start_mgr())
        background_tasks.add(t3)
        t3.add_done_callback(background_tasks.discard)
    except Exception as err:
        log(f"Failed to initialize BrowserManager: {err}")



if __name__ == "__main__":
    import datetime
    LOGFILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bridge.log")
    def log(msg):
        line = f"[{datetime.datetime.now():%H:%M:%S}] {msg}\n"
        with open(LOGFILE, "a", encoding="utf-8") as f:
            f.write(line)
        safe = msg.encode("utf-8", errors="replace").decode("utf-8", errors="replace")
        try:
            print(safe, flush=True)
        except (UnicodeEncodeError, OSError):
            try:
                sys.stdout.buffer.write((safe + "\n").encode(sys.stdout.encoding, errors="replace"))
                sys.stdout.buffer.flush()
            except OSError:
                pass

    import logging
    class LogForwardHandler(logging.Handler):
        def emit(self, record):
            try:
                msg = self.format(record)
                log(msg)
            except Exception:
                self.handleError(record)

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    # Avoid duplicate handlers if re-initialized
    if not any(isinstance(h, LogForwardHandler) for h in root_logger.handlers):
        handler = LogForwardHandler()
        handler.setFormatter(logging.Formatter("[%(name)s] %(message)s"))
        root_logger.addHandler(handler)

    log(f"Starting bridge. PASS={'yes' if SERVER_PASS else 'no'}, EXE={OPENCODE_EXE}, HERMES_HOME={HERMES_HOME}")
    try:
        client.run(DISCORD_BOT_TOKEN)
    except Exception as e:
        log(f"CRASHED: {e}")
        raise
