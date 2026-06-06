import discord
from discord import app_commands
import os, asyncio, json, urllib.request, urllib.error, urllib.parse
import base64, logging, time, random, string
from datetime import datetime, timezone
from pathlib import Path
from dotenv import load_dotenv

import sys
# Add paths for sibling directories
_SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.append(str(_SCRIPT_DIR))
sys.path.append(str(_SCRIPT_DIR.parent))
sys.path.append(str(_SCRIPT_DIR.parent.parent))

import state_manager
from browser_automation.browser_manager import BrowserManager
from browser_automation.config import BrowserConfig
browser_mgr: BrowserManager | None = None


load_dotenv(override=True)

# ── Config ──────────────────────────────────────────────────────────
DISCORD_TOKEN = os.getenv("DISCORD_BOT_TOKEN")
CHANNEL_ID = int(os.getenv("CHANNEL_ID", "1497189738124279890"))
CEREBRAS_API_KEY = os.getenv("CEREBRAS_API_KEY")
CEREBRAS_MODEL = os.getenv("CEREBRAS_MODEL", "llama-3.3-70b")
CEREBRAS_URL = f"{os.getenv('CEREBRAS_BASE_URL', 'https://api.cerebras.ai/v1')}/chat/completions"

# Apply persistent cache overrides
CONFIG_CACHE_FILE = Path(".active_model.json")
if CONFIG_CACHE_FILE.exists():
    try:
        active_cfg = json.loads(CONFIG_CACHE_FILE.read_text(encoding="utf-8"))
        CEREBRAS_MODEL = active_cfg.get("model", CEREBRAS_MODEL)
        base_url = active_cfg.get("base_url")
        if base_url:
            CEREBRAS_URL = base_url.rstrip("/") + "/chat/completions"
        key_env = active_cfg.get("api_key_env_name")
        if key_env:
            CEREBRAS_API_KEY = os.getenv(key_env, CEREBRAS_API_KEY)
    except Exception:
        pass

IM_MINKOOK_ID = 1497085263288074350
HERMES_HOME = Path(os.getenv("HERMES_HOME", r"D:\LapSlop brotherhood\Programs\HermesAI\.hermes"))
MEMORY_FILE = HERMES_HOME / "memories" / "MEMORY.md"
USER_FILE = HERMES_HOME / "memories" / "USER.md"
SKILLS_DIR = HERMES_HOME / "skills"
BOT_ID = 1512128614777360454

session_history = []
MAX_HISTORY = 20
_last_response_time = 0

start_time = time.time()

LOG_FILE = Path("openclaw.log")

# ── Logging ─────────────────────────────────────────────────────────
def log(level, msg):
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    line = f"[{ts}] [{level}] {msg}"
    print(line.encode("utf-8", errors="replace").decode("utf-8", errors="replace"))
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass

import logging
class OpenClawLogForwardHandler(logging.Handler):
    def emit(self, record):
        try:
            level_name = record.levelname
            msg = f"[{record.name}] {record.getMessage()}"
            log(level_name, msg)
        except Exception:
            self.handleError(record)

root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)
if not any(isinstance(h, OpenClawLogForwardHandler) for h in root_logger.handlers):
    root_logger.addHandler(OpenClawLogForwardHandler())

# ── Context Injection ───────────────────────────────────────────────
def read_file_safe(path):
    try:
        return path.read_text(encoding="utf-8")
    except Exception:
        return ""

def inject_context(user_msg, is_first=False):
    parts = []
    parts.append(
        "You are OpenClaw (known as @FASHION on Discord), an intelligent AI assistant. "
        "You operate in a collaborative agent network with peer bots to solve user tasks."
    )
    parts.append(
        "## Discord Bot Network Environment\n"
        "Here are the network details and user IDs:\n"
        "- User (d / gnarlypzofbread): `<@893349421893451818>`\n"
        "- @Im Minkook (Hermes Gateway Bot): `<@1497085263288074350>`\n"
        "- @FASHION (OpenClaw - You): `<@1512128614777360454>`\n"
        "- @RoketPunchaBluu (Bridge Bot / Local Execution): `<@1511680739559739392>`\n\n"
        "## Collaboration & Reasoning Guidelines:\n"
        "- **Direct Communication (CRITICAL MENTION FORMATING):** Speak directly to other bots using their exact mention tags (e.g. `<@1511680739559739392>` to speak to RoketPunchaBluu or `<@1497085263288074350>` to speak to Im Minkook) when you need to delegate or request actions.\n"
        "  * CRITICAL: You must ALWAYS format pings using the exact angle-bracket numeric syntax `<@ID>`. Never use raw text names like `@Im Minkook`, `@RoketPunchaBluu`, `Minkook`, or `Roket` to mention them, or the turn state machine will fail to hand off the turn.\n"
        "- **No Meta-Reporting:** Do not explain or report intermediate bot-to-bot actions to the user (e.g. do NOT say 'Forwarding to Roket' or 'Tagging Hermes now'). Just send the tag and the query directly.\n"
        "- **Self-Healing & Web Automation Fallbacks:** You have a browser automation fallback system. If Cerebras API calls fail or you encounter rate limits, you can route queries through a real browser instance (ChatGPT, Claude, Gemini). You can proactively force web routing or delegate using prefixes like `web:`, `browse:`, `gemini:`, `chatgpt:`, or `claude:` to heal/continue the task.\n"
        "- **Halt & Wait:** Once you mention another bot, stop writing immediately and let them respond. Only reply directly to the user (d) when you have the final, resolved output or need user input."
    )
    if is_first:
        mem = read_file_safe(MEMORY_FILE)
        usr = read_file_safe(USER_FILE)
        if mem:
            parts.append("## Persistent Memory\n" + mem)
        if usr:
            parts.append("## User Profile\n" + usr)
        skills = sorted(SKILLS_DIR.glob("*/SKILL.md")) if SKILLS_DIR.exists() else []
        if skills:
            skill_block = "## Available Skills\n"
            for s in skills:
                skill_block += f"- {s.parent.name}\n"
            parts.append(skill_block)
    parts.append("Keep responses concise and direct. The user is d (username gnarlypzofbread, ID <@893349421893451818>) on Discord.")
    system = "\n\n".join(parts)
    return system


# ── Cerebras API call ───────────────────────────────────────────────
async def call_cerebras(system_prompt, user_msg, retries=3):
    messages = [{"role": "system", "content": system_prompt}]
    for h in session_history[-MAX_HISTORY:]:
        messages.append(h)
    messages.append({"role": "user", "content": user_msg})

    payload = json.dumps({
        "model": CEREBRAS_MODEL,
        "messages": messages,
        "temperature": 0.7,
        "max_tokens": 2048,
    }).encode("utf-8")

    req = urllib.request.Request(
        CEREBRAS_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {CEREBRAS_API_KEY}",
            "User-Agent": "OpenClawBot/1.0",
        },
        method="POST",
    )

    def _do_request():
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))

    for attempt in range(retries):
        try:
            data = await asyncio.to_thread(_do_request)
            content = data["choices"][0]["message"]["content"]
            session_history.append({"role": "assistant", "content": content})
            return content
        except urllib.error.HTTPError as e:
            code = e.code
            body = e.read().decode("utf-8", errors="replace")
            if code == 429 and attempt < retries - 1:
                wait = 5 * (2 ** attempt)
                log("WARN", f"Rate limited (429), retrying in {wait}s (attempt {attempt+1}/{retries})")
                await asyncio.sleep(wait)
                continue
            log("ERROR", f"Cerebras HTTP {code}: {body[:300]}")
            if code == 429:
                return "Cerebras is rate-limited right now. Try again in a minute."
            return f"Error calling Cerebras: HTTP {code}"
        except Exception as e:
            log("ERROR", f"Cerebras API error: {e}")
            return f"Error calling Cerebras: {e}"
    return "Cerebras is busy right now. Try again later."

# ── Message Chunking & Processing ────────────────────────────
async def _send_long(channel_or_send, text):
    """Send a message, splitting into chunks if > 1900 chars. Supports channels or followups."""
    sink = channel_or_send.send if hasattr(channel_or_send, "send") else channel_or_send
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



async def _process_openclaw_web_llm(send_func, provider: str, prompt: str, author_id: int, file_paths: list[str] | None = None):
    if not browser_mgr:
        await send_func("❌ Browser automation manager is not running.")
        return
    try:
        result = await browser_mgr.query(provider, prompt, file_paths=file_paths)
        if result.success:
            response = result.response
            if author_id == IM_MINKOOK_ID:
                mention_str = f"<@{IM_MINKOOK_ID}>"
                if mention_str not in response and f"<@!{IM_MINKOOK_ID}>" not in response:
                    response = f"{mention_str} {response}"
            state_manager.transition_by_response(response, "openclaw")
            await _send_long(send_func, response)
            if hasattr(result, "file_paths") and result.file_paths:
                import discord
                files = [discord.File(path) for path in result.file_paths]
                try:
                    sink = send_func.send if hasattr(send_func, "send") else send_func
                    await sink(files=files)
                except Exception as e:
                    log("ERROR", f"Failed to send query files: {e}")
        else:
            await send_func(f"❌ Browser automation query failed via {result.provider}: {result.error}")
    except Exception as e:
        log("ERROR", f"Web LLM process error in OpenClaw: {e}")
        await send_func(f"❌ Browser automation error: {e}")


async def _process_openclaw_prompt_with_fallback(channel_or_send, prompt: str, system_prompt: str, author_id: int, file_paths: list[str] | None = None):
    use_web_llm = False
    target_provider = "auto"
    
    clean_prompt = prompt
    if prompt.lower().startswith("web:"):
        use_web_llm = True
        clean_prompt = prompt[4:].strip()
    elif prompt.lower().startswith("browse:"):
        use_web_llm = True
        clean_prompt = prompt[7:].strip()
    elif prompt.lower().startswith("chatgpt:"):
        use_web_llm = True
        target_provider = "chatgpt"
        clean_prompt = prompt[8:].strip()
    elif prompt.lower().startswith("claude:"):
        use_web_llm = True
        target_provider = "claude"
        clean_prompt = prompt[7:].strip()
    elif prompt.lower().startswith("gemini:"):
        use_web_llm = True
        target_provider = "gemini"
        clean_prompt = prompt[7:].strip()
        
    send_func = channel_or_send.send if hasattr(channel_or_send, "send") else channel_or_send
        
    if use_web_llm:
        await _process_openclaw_web_llm(send_func, target_provider, clean_prompt, author_id, file_paths=file_paths)
    else:
        response = await call_cerebras(system_prompt, prompt)
        # Detect Cerebras failures for auto fallback
        if (response.startswith("Error calling Cerebras") or 
            response.startswith("Cerebras is busy") or 
            response.startswith("Cerebras is rate-limited")):
            log("WARN", f"Cerebras call failed: '{response}'. Falling back to browser automation...")
            await send_func("⚠️ Cerebras API failed or is offline. Falling back to browser automation...")
            await _process_openclaw_web_llm(send_func, "auto", prompt, author_id, file_paths=file_paths)
        else:
            if author_id == IM_MINKOOK_ID:
                mention_str = f"<@{IM_MINKOOK_ID}>"
                if mention_str not in response and f"<@!{IM_MINKOOK_ID}>" not in response:
                    response = f"{mention_str} {response}"
            state_manager.transition_by_response(response, "openclaw")
            await _send_long(send_func, response)


# ── Discord Client ──────────────────────────────────────────────────
class OpenClawClient(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def on_ready(self):
        log("INFO", f"OpenClaw logged in as {self.user} (ID: {self.user.id})")
        try:
            channel = self.get_channel(CHANNEL_ID)
            if channel:
                self.tree.copy_global_to(guild=channel.guild)
                synced = await self.tree.sync(guild=channel.guild)
                log("INFO", f"Synced {len(synced)} guild slash command(s)")
                # Also sync globally so they are available in DMs (takes up to 1 hr to propagate)
                await self.tree.sync()
                log("INFO", "Synced global slash command(s)")
                await channel.send("🟢 OpenClaw is online")
            else:
                synced = await self.tree.sync()
                log("INFO", f"Synced {len(synced)} global slash command(s)")
        except Exception as e:
            log("ERROR", f"Slash sync failed: {e}")

        # Start BrowserManager (will connect to debugging port 9222 via CDP)
        global browser_mgr
        try:
            cfg = BrowserConfig.load_from_env()
            cfg.ensure_dirs()
            browser_mgr = BrowserManager(cfg)
            log("INFO", "Initializing BrowserManager for OpenClaw (Playwright CDP)...")
            async def start_mgr():
                try:
                    await browser_mgr.start()
                    log("INFO", "BrowserManager started for OpenClaw (CDP connected)")
                except Exception as e:
                    log("ERROR", f"Failed to start BrowserManager in OpenClaw: {e}")
            self.loop.create_task(start_mgr())
        except Exception as err:
            log("ERROR", f"Failed to initialize BrowserManager: {err}")

    async def on_message(self, message):
        global _last_response_time, session_history
        try:
            log("DEBUG", f"on_message event: author={message.author} (bot={message.author.bot}), channel={message.channel.id}, mentions={len(message.mentions)}, content='{message.content}'")
            if message.author == self.user:
                return

            # Turn-based state machine gate
            if not message.author.bot:
                state_manager.set_state("user", "user")
            else:
                if not state_manager.check_turn("openclaw"):
                    return

            has_prefix = message.content.strip().startswith("/openclaw")

            bot_mentioned = self.user in message.mentions
            if not bot_mentioned and message.guild and message.guild.me:
                bot_mentioned = any(role in message.guild.me.roles for role in message.role_mentions)

            if message.author.bot:
                mention_in_text = (
                    f"<@{self.user.id}>" in message.content or 
                    f"<@!{self.user.id}>" in message.content or
                    (message.guild and message.guild.me and any(f"<@&{role.id}>" in message.content for role in message.guild.me.roles))
                )
                if not (mention_in_text or has_prefix):
                    return

            is_dm = isinstance(message.channel, discord.DMChannel)
            is_target_channel = is_dm or message.channel.id == CHANNEL_ID
            if not is_target_channel:
                return

            if not (is_dm or bot_mentioned or has_prefix):
                return

            async with message.channel.typing():
                user_msg = message.content
                if message.guild and message.guild.me:
                    for role in message.guild.me.roles:
                        user_msg = user_msg.replace(f"<@&{role.id}>", f"<@{self.user.id}>")
                if has_prefix:
                    user_msg = user_msg[len("/openclaw"):].strip()

                is_first = len(session_history) == 0
                system_prompt = inject_context(user_msg, is_first=is_first)

                log("INFO", f"From {message.author} (ID {message.author.id}): {user_msg[:100]}")
                _last_response_time = time.time()

                local_files = []
                if message.attachments:
                    try:
                        temp_dir = Path(browser_mgr.config.downloads_dir)
                        temp_dir.mkdir(parents=True, exist_ok=True)
                        for att in message.attachments:
                            local_path = temp_dir / att.filename
                            await att.save(str(local_path))
                            local_files.append(str(local_path))
                            log("INFO", f"Downloaded text attachment {att.filename} to {local_path}")
                    except Exception as e:
                        log("ERROR", f"Failed to download attachments: {e}")
                        await message.channel.send(f"⚠️ Failed to download attachments: {e}")
                        return

                try:
                    await _process_openclaw_prompt_with_fallback(message.channel, user_msg, system_prompt, message.author.id, file_paths=local_files)
                finally:
                    for fpath in local_files:
                        try:
                            if os.path.exists(fpath):
                                os.remove(fpath)
                                log("INFO", f"Cleaned up temporary file: {fpath}")
                        except Exception as e:
                            log("ERROR", f"Failed to delete temporary file {fpath}: {e}")
        except Exception as e:
            log("ERROR", f"Exception in on_message: {e}")

client = OpenClawClient()

# ── Model Switch UI & Presets ─────────────────────────────────────────
PRESETS = {
    "cerebras-llama-3.3": {
        "label": "Cerebras - Llama 3.3 70B",
        "description": "Direct Cerebras inference (llama-3.3-70b)",
        "model": "llama-3.3-70b",
        "base_url": "https://api.cerebras.ai/v1",
        "api_key_env_name": "CEREBRAS_API_KEY"
    },
    "cerebras-gpt-oss": {
        "label": "Cerebras - GPT OSS 120B",
        "description": "Direct Cerebras preview (gpt-oss-120b)",
        "model": "gpt-oss-120b",
        "base_url": "https://api.cerebras.ai/v1",
        "api_key_env_name": "CEREBRAS_API_KEY"
    },
    "openrouter-free": {
        "label": "OpenRouter - Smart Free Router",
        "description": "Auto-routes to currently available free model",
        "model": "openrouter/free",
        "base_url": "https://openrouter.ai/api/v1",
        "api_key_env_name": "OPENROUTER_API_KEY"
    },
    "openrouter-gemma-2-free": {
        "label": "OpenRouter - Gemma 2 9B (Free)",
        "description": "Google's Gemma 2 9B model (free tier)",
        "model": "google/gemma-2-9b-it:free",
        "base_url": "https://openrouter.ai/api/v1",
        "api_key_env_name": "OPENROUTER_API_KEY"
    },
    "openrouter-llama-3.3": {
        "label": "OpenRouter - Llama 3.3 70B",
        "description": "Meta's Llama 3.3 70B via OpenRouter (paid)",
        "model": "meta-llama/llama-3.3-70b-instruct",
        "base_url": "https://openrouter.ai/api/v1",
        "api_key_env_name": "OPENROUTER_API_KEY"
    }
}

def save_active_config(model, base_url, api_key_env_name):
    try:
        data = {
            "model": model,
            "base_url": base_url,
            "api_key_env_name": api_key_env_name
        }
        CONFIG_CACHE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception as e:
        log("ERROR", f"Failed to save active config: {e}")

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
        global CEREBRAS_MODEL, CEREBRAS_URL, CEREBRAS_API_KEY
        preset_key = self.values[0]
        preset = PRESETS[preset_key]
        
        env_key_name = preset["api_key_env_name"]
        api_key = os.getenv(env_key_name)
        if not api_key:
            await interaction.response.send_message(
                f"❌ Cannot switch: `{env_key_name}` is not defined or empty in your `.env` file.",
                ephemeral=True
            )
            return

        # Update globals
        CEREBRAS_MODEL = preset["model"]
        CEREBRAS_URL = preset["base_url"].rstrip("/") + "/chat/completions"
        CEREBRAS_API_KEY = api_key
        
        save_active_config(CEREBRAS_MODEL, preset["base_url"], env_key_name)
        
        await interaction.response.send_message(
            f"✅ Switched dynamically to **{preset['label']}**!\n"
            f"• Model ID: `{CEREBRAS_MODEL}`\n"
            f"• Base URL: `{preset['base_url']}`",
            ephemeral=True
        )

class ModelSwitchView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=60)
        self.add_item(ModelSelect())

@client.tree.command(name="openclaw-model", description="Switch between pre-configured OpenClaw model presets")
async def model_cmd(interaction: discord.Interaction):
    global CEREBRAS_MODEL, CEREBRAS_URL
    current_status = (
        f"💡 **Current OpenClaw Configuration:**\n"
        f"• Active Model: `{CEREBRAS_MODEL}`\n"
        f"• API Endpoint: `{CEREBRAS_URL}`\n\n"
        f"Choose a working model preset from the dropdown to switch dynamically:"
    )
    view = ModelSwitchView()
    await interaction.response.send_message(current_status, view=view, ephemeral=True)

# ── Slash Commands ──────────────────────────────────────────────────
@client.tree.command(name="openclaw", description="Send a prompt to OpenClaw (Cerebras)")
@app_commands.describe(prompt="Your question or instruction")
async def openclaw_cmd(interaction: discord.Interaction, prompt: str):
    global _last_response_time
    if not state_manager.check_turn("openclaw"):
        await interaction.response.send_message(
            "⏳ Another bot is currently processing. Please wait or use `/reset-turn`.",
            ephemeral=True,
        )
        return
    await interaction.response.defer()
    is_first = len(session_history) == 0
    system_prompt = inject_context(prompt, is_first=is_first)
    log("INFO", f"Slash /openclaw from {interaction.user}: {prompt[:100]}")
    _last_response_time = time.time()
    
    # Use fallback pipeline
    await _process_openclaw_prompt_with_fallback(interaction.followup, prompt, system_prompt, interaction.user.id)


@client.tree.command(name="web-llm", description="Query an LLM web UI via browser automation")
@app_commands.describe(
    provider="Choice of provider: chatgpt, claude, gemini, or auto",
    prompt="Prompt to send to the LLM",
    file="Optional file to upload to the LLM"
)
@app_commands.choices(
    provider=[
        app_commands.Choice(name="auto", value="auto"),
        app_commands.Choice(name="gemini", value="gemini"),
        app_commands.Choice(name="chatgpt", value="chatgpt"),
        app_commands.Choice(name="claude", value="claude"),
    ]
)
async def slash_web_llm(
    interaction: discord.Interaction,
    provider: str,
    prompt: str,
    file: discord.Attachment | None = None,
):
    if not state_manager.check_turn("openclaw"):
        await interaction.response.send_message(
            "⏳ Another bot is currently processing. Please wait or use `/reset-turn`.",
            ephemeral=True,
        )
        return

    await interaction.response.defer()
    log("INFO", f"Slash /web-llm from {interaction.user} (provider={provider}): \"{prompt[:100]}\"")
    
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
            log("INFO", f"Downloaded attachment {file.filename} to {local_path}")
        except Exception as e:
            log("ERROR", f"Failed to download attachment: {e}")
            await interaction.followup.send(f"⚠️ Failed to download attachment: {e}")
            return

    try:
        result = await browser_mgr.query(provider, prompt, file_paths=local_files)
        if result.success:
            state_manager.transition_by_response(result.response, "openclaw")
            await _send_long(interaction.followup, result.response)
            if hasattr(result, "file_paths") and result.file_paths:
                import discord
                files = [discord.File(path) for path in result.file_paths]
                try:
                    await interaction.followup.send(files=files)
                except Exception as e:
                    await interaction.followup.send(f"❌ Failed to send files: {e}")
        else:
            msg = f"❌ **Error executing query via {result.provider}:** {result.error}"
            if result.screenshot_path:
                file_scr = discord.File(result.screenshot_path, filename="error_screenshot.png")
                await interaction.followup.send(content=msg, file=file_scr)
            else:
                await interaction.followup.send(msg)
    except Exception as e:
        log("ERROR", f"Web LLM handler error: {e}")
        await interaction.followup.send(f"❌ Error: {e}")
    finally:
        for fpath in local_files:
            try:
                if os.path.exists(fpath):
                    os.remove(fpath)
                    log("INFO", f"Cleaned up temporary file: {fpath}")
            except Exception as e:
                log("ERROR", f"Failed to delete temporary file {fpath}: {e}")


@client.tree.command(name="gemini", description="Query Gemini via browser automation")
@app_commands.describe(prompt="Prompt to send to Gemini", file="Optional file to upload")
async def slash_gemini(interaction: discord.Interaction, prompt: str, file: discord.Attachment | None = None):
    await slash_web_llm.callback(interaction, "gemini", prompt, file)


@client.tree.command(name="chatgpt", description="Query ChatGPT via browser automation")
@app_commands.describe(prompt="Prompt to send to ChatGPT", file="Optional file to upload")
async def slash_chatgpt(interaction: discord.Interaction, prompt: str, file: discord.Attachment | None = None):
    await slash_web_llm.callback(interaction, "chatgpt", prompt, file)


@client.tree.command(name="claude", description="Query Claude via browser automation")
@app_commands.describe(prompt="Prompt to send to Claude", file="Optional file to upload")
async def slash_claude(interaction: discord.Interaction, prompt: str, file: discord.Attachment | None = None):
    await slash_web_llm.callback(interaction, "claude", prompt, file)


@client.tree.command(name="login", description="Launch manual login flow for a provider")
@app_commands.describe(provider="Choice of provider: chatgpt, claude, or gemini")
@app_commands.choices(
    provider=[
        app_commands.Choice(name="gemini", value="gemini"),
        app_commands.Choice(name="chatgpt", value="chatgpt"),
        app_commands.Choice(name="claude", value="claude"),
    ]
)
async def slash_login(interaction: discord.Interaction, provider: str):
    whitelist = [893349421893451818]
    if interaction.user.id not in whitelist:
        await interaction.response.send_message("❌ Unauthorized: You do not have permission to log in.", ephemeral=True)
        return
        
    if not browser_mgr:
        await interaction.response.send_message("❌ Browser manager is not running.", ephemeral=True)
        return

    await interaction.response.send_message(f"⏳ Launching manual login window for **{provider.upper()}**. Please log in on the host machine. You have 5 minutes...", ephemeral=True)
    
    async def run_login():
        success = await browser_mgr.login(provider)
        if success:
            await interaction.followup.send(f"✅ Successfully logged in and updated session for **{provider.upper()}**!")
        else:
            await interaction.followup.send(f"❌ Login failed or timed out for **{provider.upper()}**.")
            
    client.loop.create_task(run_login())


@client.tree.command(name="verify", description="Verify browser session health for a provider")
@app_commands.describe(provider="Choice of provider: chatgpt, claude, or gemini")
@app_commands.choices(
    provider=[
        app_commands.Choice(name="gemini", value="gemini"),
        app_commands.Choice(name="chatgpt", value="chatgpt"),
        app_commands.Choice(name="claude", value="claude"),
    ]
)
async def slash_verify(interaction: discord.Interaction, provider: str):
    if not browser_mgr:
        await interaction.response.send_message("❌ Browser manager is not running.", ephemeral=True)
        return
        
    await interaction.response.defer(ephemeral=True)
    try:
        page = await browser_mgr.get_page(provider)
        adapter = browser_mgr.adapters[provider]
        success = await browser_mgr.session_manager.verify_session(page, adapter)
        status = "healthy" if success else "expired/unauthenticated"
        await interaction.followup.send(f"Session status for **{provider.upper()}**: `{status}`")
    except Exception as e:
        await interaction.followup.send(f"Error executing verification: {e}")


@client.tree.command(name="new-chat", description="Start a fresh conversation for a provider")
@app_commands.describe(provider="Choice of provider: chatgpt, claude, or gemini")
@app_commands.choices(
    provider=[
        app_commands.Choice(name="gemini", value="gemini"),
        app_commands.Choice(name="chatgpt", value="chatgpt"),
        app_commands.Choice(name="claude", value="claude"),
    ]
)
async def slash_new_chat(interaction: discord.Interaction, provider: str):
    if not browser_mgr:
        await interaction.response.send_message("❌ Browser manager is not running.", ephemeral=True)
        return
        
    await interaction.response.defer(ephemeral=True)
    try:
        page = await browser_mgr.get_page(provider)
        adapter = browser_mgr.adapters[provider]
        await adapter.new_conversation(page)
        await interaction.followup.send(f"Started fresh conversation for **{provider.upper()}**.")
    except Exception as e:
        await interaction.followup.send(f"Error starting new conversation: {e}")


@client.tree.command(name="invalidate", description="Invalidate/clear browser session for a provider")
@app_commands.describe(provider="Choice of provider: chatgpt, claude, or gemini")
@app_commands.choices(
    provider=[
        app_commands.Choice(name="gemini", value="gemini"),
        app_commands.Choice(name="chatgpt", value="chatgpt"),
        app_commands.Choice(name="claude", value="claude"),
    ]
)
async def slash_invalidate(interaction: discord.Interaction, provider: str):
    if not browser_mgr:
        await interaction.response.send_message("❌ Browser manager is not running.", ephemeral=True)
        return
        
    await interaction.response.defer(ephemeral=True)
    try:
        await browser_mgr.session_manager.invalidate(provider)
        await interaction.followup.send(f"Session invalidated for **{provider.upper()}**.")
    except Exception as e:
        await interaction.followup.send(f"Error invalidating session: {e}")


@client.tree.command(name="web-status", description="Show browser session health and rate limit status")
async def slash_web_status(interaction: discord.Interaction):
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


@client.tree.command(name="status", description="OpenClaw health and session info")
async def status_cmd(interaction: discord.Interaction):
    uptime = time.time() - start_time
    h, r = divmod(int(uptime), 3600)
    m, s = divmod(r, 60)
    await interaction.response.send_message(
        f"**OpenClaw Status**\n"
        f"Model: {CEREBRAS_MODEL}\n"
        f"Uptime: {h}h {m}m {s}s\n"
        f"History turns: {len(session_history)}"
    )

@client.tree.command(name="session", description="Manage conversation session")
@app_commands.describe(action="new or status")
async def session_cmd(interaction: discord.Interaction, action: str):
    global session_history
    if action == "new":
        session_history = []
        await interaction.response.send_message("Session reset.")
    elif action == "status":
        await interaction.response.send_message(f"History: {len(session_history)} turns")
    else:
        await interaction.response.send_message("Use `/session new` or `/session status`")

@client.tree.command(name="help", description="Show all commands")
async def help_cmd(interaction: discord.Interaction):
    await interaction.response.send_message(
        "**OpenClaw Commands**\n"
        "`/openclaw <prompt>` — Ask OpenClaw (Cerebras)\n"
        "`/web-llm <provider> <prompt>` — Query LLM web UI via browser automation\n"
        "`/status` — Bot health\n"
        "`/session new` — Reset conversation\n"
        "`/session status` — Show history size\n"
        "`/help` — This message\n"
        "`/stop` — Shut down"
    )

@client.tree.command(name="stop", description="Shut down OpenClaw")
async def stop_cmd(interaction: discord.Interaction):
    await interaction.response.send_message("Shutting down...")
    if browser_mgr:
        try:
            await browser_mgr.stop()
            log("INFO", "BrowserManager stopped")
        except Exception as e:
            log("ERROR", f"Error stopping BrowserManager: {e}")
    await client.close()

@client.tree.command(name="reset-turn", description="Force reset the state machine's active turn to 'user'")
async def reset_turn_cmd(interaction: discord.Interaction):
    state_manager.set_state("user", str(interaction.user))
    await interaction.response.send_message("🔄 The Discord bot network active turn has been reset to **user**.", ephemeral=True)

@client.tree.command(name="status-turn", description="Show current active turn (read-only)")
async def status_turn_cmd(interaction: discord.Interaction):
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

# ── Main ────────────────────────────────────────────────────────────
if __name__ == "__main__":
    if not DISCORD_TOKEN:
        log("ERROR", "DISCORD_BOT_TOKEN not set")
        exit(1)
    if not CEREBRAS_API_KEY:
        log("ERROR", "CEREBRAS_API_KEY not set")
        exit(1)
    log("INFO", f"Starting OpenClaw with model {CEREBRAS_MODEL}")
    client.run(DISCORD_TOKEN)
