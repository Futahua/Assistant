import asyncio
import base64
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import threading
import urllib.parse
import uuid
from http import cookies as http_cookies
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
import time as _time
import random
import tempfile
import shutil
import contextlib

import websockets

logger = logging.getLogger(__name__)

# Bounded root path for file explorer (repo root, derived from this file's location)
WORKSPACE_ROOT = Path(__file__).resolve().parents[3]
STATIC_DIR = Path(__file__).parent / "static"
UPLOAD_DIR = WORKSPACE_ROOT / "discord" / "browser_automation" / "downloads" / "uploads"

# Global lock/state for active query concurrency
active_query_task = None
active_query_lock = asyncio.Lock()
clients = set()
last_state = {"step": "idle", "steps": {}, "logs": []}
shared_browser_mgr = None

# OpenClaw environment helper
def load_openclaw_config() -> dict:
    env_path = WORKSPACE_ROOT / "discord" / "discord-openclaw" / ".env"
    config = {}
    if env_path.exists():
        try:
            with open(env_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "=" in line:
                        k, v = line.split("=", 1)
                        config[k.strip()] = v.strip()
        except Exception as e:
            logger.error(f"Failed to read OpenClaw .env: {e}")
    return config


# ---------------------------------------------------------------------------
# Direct OpenAI-compatible provider presets (Cerebras / OpenRouter / custom).
# The Bot Customization Editor persists overrides into bot_config.json; the
# resolver below falls back to OpenClaw's .env so the legacy path keeps working.
# ---------------------------------------------------------------------------
DIRECT_PROVIDER_PRESETS = {
    "cerebras": {
        "label": "Cerebras",
        "base_url": "https://api.cerebras.ai/v1",
        "env_key": "CEREBRAS_API_KEY",
        "default_model": "gpt-oss-120b",
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "env_key": "OPENROUTER_API_KEY",
        "default_model": "meta-llama/llama-3.1-8b-instruct",
    },
    "custom": {
        "label": "Custom (OpenAI-compatible)",
        "base_url": "",
        "env_key": "CUSTOM_API_KEY",
        "default_model": "",
    },
}


def resolve_direct_provider(provider: str | None = None) -> dict:
    """Resolve the effective direct-inference provider settings.

    Precedence: persisted bot_config.json override (for the openclaw bot) →
    OpenClaw .env → preset defaults. Returns api_key/model/base_url/provider.
    """
    cfg = load_bot_config()
    oc_override = (cfg.get("bots", {}) or {}).get("openclaw", {}) or {}
    env = load_openclaw_config()

    # If no explicit provider, infer it from the selected model's prefix
    # (e.g. "openrouter/…" → openrouter) before falling back to cerebras.
    override_model = (oc_override.get("model") or "").strip()
    inferred = ""
    if "/" in override_model:
        head = override_model.split("/", 1)[0].lower()
        if head in DIRECT_PROVIDER_PRESETS:
            inferred = head

    provider = (provider or oc_override.get("provider") or inferred or "cerebras").strip().lower()
    preset = DIRECT_PROVIDER_PRESETS.get(provider, DIRECT_PROVIDER_PRESETS["cerebras"])

    # API key: explicit override → provider-specific .env key → legacy CEREBRAS key
    api_key = (
        (oc_override.get("apiKey") or "").strip()
        or env.get(preset["env_key"], "").strip()
        or (env.get("CEREBRAS_API_KEY", "").strip() if provider == "cerebras" else "")
    )
    base_url = (
        (oc_override.get("baseUrl") or "").strip()
        or (env.get("CEREBRAS_BASE_URL", "").strip() if provider == "cerebras" else "")
        or preset["base_url"]
    )
    model = (
        (oc_override.get("model") or "").strip()
        or (env.get("CEREBRAS_MODEL", "").strip() if provider == "cerebras" else "")
        or preset["default_model"]
    )
    # Editor stores models with a provider prefix (e.g. "cerebras/gpt-oss-120b");
    # the OpenAI-compatible API wants the bare model id.
    if "/" in model and model.split("/", 1)[0].lower() in DIRECT_PROVIDER_PRESETS:
        model = model.split("/", 1)[1]
    return {
        "provider": provider,
        "api_key": api_key,
        "model": model,
        "base_url": base_url.rstrip("/"),
        "label": preset["label"],
    }


async def query_direct_provider(prompt: str, system_prompt: str = "",
                                provider: str | None = None,
                                model_override: str | None = None) -> str:
    """Call an OpenAI-compatible chat-completions endpoint (Cerebras/OpenRouter)."""
    resolved = resolve_direct_provider(provider)
    api_key = resolved["api_key"]
    model = (model_override or "").strip() or resolved["model"]
    base_url = resolved["base_url"]
    label = resolved["label"]

    if not api_key or api_key.startswith("sk-or-your-key") or api_key.endswith("-here"):
        logger.error("%s API key not configured", label)
        return (f"Error: {label} API key not configured. Open Settings → Bot Network → "
                f"OpenClaw and paste a valid key, or switch the provider preset.")

    payload = {"model": model, "messages": []}
    if system_prompt:
        payload["messages"].append({"role": "system", "content": system_prompt})
    payload["messages"].append({"role": "user", "content": prompt})

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    # OpenRouter recommends (but does not require) attribution headers.
    if resolved["provider"] == "openrouter":
        headers["HTTP-Referer"] = "http://localhost:5000"
        headers["X-Title"] = "Tri-Agent Workspace"

    import urllib.request
    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )

    try:
        resp = await asyncio.to_thread(urllib.request.urlopen, req, timeout=60)
        with resp:
            res_data = json.loads(resp.read().decode("utf-8"))
            return res_data["choices"][0]["message"]["content"].strip()
    except Exception as e:
        logger.exception("%s API call failed", label)
        return f"Error calling {label} API: {e}"


# Backwards-compatible alias: existing call sites use query_cerebras_direct.
async def query_cerebras_direct(prompt: str, system_prompt: str = "") -> str:
    return await query_direct_provider(prompt, system_prompt)

# Patch OpenCodeClient.complete
from ..opencode_client import OpenCodeClient
original_complete = OpenCodeClient.complete

async def patched_complete(self, prompt, **kwargs):
    # Route direct-inference models (cerebras/… or openrouter/…) through the
    # OpenAI-compatible HTTP client instead of the local OpenCode subprocess.
    direct_prefix = None
    if self.model:
        head = self.model.split("/", 1)[0].lower()
        if head in DIRECT_PROVIDER_PRESETS:
            direct_prefix = head
    if direct_prefix:
        logger.info(f"Intercepted OpenCodeClient.complete for {direct_prefix} model {self.model}")
        # Strip the provider prefix to get the bare model id for the API call.
        bare_model = self.model.split("/", 1)[1] if "/" in self.model else self.model
        res = await query_direct_provider(prompt, provider=direct_prefix, model_override=bare_model)
        return [
            {
                "info": {"role": "assistant"},
                "parts": [{"type": "text", "text": res}]
            }
        ]
    else:
        return await original_complete(self, prompt, **kwargs)

OpenCodeClient.complete = patched_complete

HTTP_PORT = int(os.environ.get("WEBUI_HTTP_PORT", 5000))
WS_PORT = int(os.environ.get("WEBUI_WS_PORT", 5001))

# ---------------------------------------------------------------------------
# Hermes Home, Memories, Skills & State Constants
# ---------------------------------------------------------------------------
HERMES_HOME = Path(os.environ.get(
    "HERMES_HOME",
    r"D:\LapSlop brotherhood\Programs\Assistant\HermesAI\.hermes"))
MEMORIES_DIR = HERMES_HOME / "memories"
SKILLS_DIR = HERMES_HOME / "skills"
NETWORK_STATE_FILE = WORKSPACE_ROOT / "discord" / "network_state.json"

# ---------------------------------------------------------------------------
# Hermes model bridge — the picker talks to Hermes's own model engine (provider
# detection, live key validation, model lists, config writes) by shelling out to
# hermes_model_bridge.py INSIDE Hermes's venv (its deps aren't in this venv).
# Same proven oneshot-subprocess pattern as the code/desktop spine surfaces.
# ---------------------------------------------------------------------------
_HERMES_AGENT_ROOT = HERMES_HOME / "hermes-agent"


def _hermes_bridge_python() -> Optional[str]:
    for v in ("venv", ".venv"):
        cand = _HERMES_AGENT_ROOT / v / "Scripts" / "python.exe"
        if cand.exists():
            return str(cand)
    return None


def call_hermes_model_bridge(args: list, *, stdin_text: str = "",
                             timeout: int = 30) -> dict:
    """Run the bridge with `args`, return parsed JSON (or {'error':...}).

    args e.g. ["providers"], ["models","openrouter"], ["set_model","openrouter","X"].
    stdin_text feeds set_key the secret without putting it on the command line.
    """
    py = _hermes_bridge_python()
    if not py:
        return {"error": f"Hermes venv python not found under {_HERMES_AGENT_ROOT}"}
    bridge = _HERMES_AGENT_ROOT / "hermes_model_bridge.py"
    if not bridge.exists():
        return {"error": "hermes_model_bridge.py missing in Hermes tree"}
    env = os.environ.copy()
    env["PYTHONPATH"] = str(_HERMES_AGENT_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    try:
        proc = subprocess.run(
            [py, str(bridge)] + list(args),
            cwd=str(_HERMES_AGENT_ROOT), env=env,
            input=stdin_text if stdin_text else None,
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"error": f"bridge timed out after {timeout}s"}
    except Exception as e:
        return {"error": f"bridge launch failed: {e}"}
    out = (proc.stdout or "").strip()
    if not out:
        return {"error": f"bridge no output (rc={proc.returncode}): {(proc.stderr or '')[:200]}"}
    try:
        return json.loads(out)
    except Exception:
        return {"error": f"bridge bad json: {out[:200]}"}


# Prompt wrapper that makes Hermes emit its REAL reasoning + actions taken,
# separable from the user-facing answer. `-z` is deliberately quiet (no tool
# previews), so we ask Hermes itself to summarize what it did. Simple line
# markers (not angle-bracket tokens, which the model sometimes mangles).
_HERMES_REASON_MARK = "===HERMES_REASONING==="
_HERMES_ANSWER_MARK = "===HERMES_ANSWER==="


def _wrap_hermes_prompt(user_prompt: str) -> str:
    return (
        f"{user_prompt}\n\n"
        "----\n"
        "After doing the task, reply in EXACTLY this format and nothing else:\n"
        f"{_HERMES_REASON_MARK}\n"
        "(2-5 short lines: your reasoning and the concrete actions/tools you "
        "used — e.g. 'ran ls', 'read file X', 'searched web for Y'. If you used "
        "no tools, say what you reasoned.)\n"
        f"{_HERMES_ANSWER_MARK}\n"
        "(the final answer for the user)"
    )


def _split_hermes_output(out: str):
    """Return (reasoning, answer). Falls back gracefully if markers are absent."""
    if _HERMES_ANSWER_MARK in out:
        before, answer = out.split(_HERMES_ANSWER_MARK, 1)
        reasoning = ""
        if _HERMES_REASON_MARK in before:
            reasoning = before.split(_HERMES_REASON_MARK, 1)[1]
        # Strip any stray repeated marker lines the model may echo.
        reasoning = "\n".join(
            ln for ln in reasoning.splitlines()
            if ln.strip() not in (_HERMES_REASON_MARK, _HERMES_ANSWER_MARK)
        ).strip()
        answer = answer.replace(_HERMES_REASON_MARK, "").replace(_HERMES_ANSWER_MARK, "").strip()
        return reasoning, answer
    # No markers — treat the whole thing as the answer, no reasoning.
    return "", out.strip()


async def ask_hermes(prompt: str, *, timeout: int = 180):
    """Ask the REAL Hermes agent. Returns (reasoning, answer).

    The Gateway bot === Hermes. Runs `hermes -m ... -z` in Hermes's own venv
    (its deps, config, tools, memory). Async so the ~tens-of-seconds call never
    blocks the web server's event loop. The prompt is wrapped so Hermes emits
    its real reasoning + actions taken, which we split out for the thinking panel.

    Proven (Step 0, 2026-06-15): plain question → correct answer in ~19s (free model).
    """
    py = _hermes_bridge_python()
    if not py:
        return "", f"[Hermes unavailable: venv python not found under {_HERMES_AGENT_ROOT}]"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(_HERMES_AGENT_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    try:
        proc = await asyncio.create_subprocess_exec(
            py, "-m", "hermes_cli.main", "-z", _wrap_hermes_prompt(prompt),
            cwd=str(_HERMES_AGENT_ROOT), env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        return "", f"[Hermes timed out after {timeout}s]"
    except Exception as e:
        return "", f"[Hermes launch failed: {e}]"
    out = (stdout or b"").decode("utf-8", errors="replace").strip()
    if proc.returncode != 0:
        err = (stderr or b"").decode("utf-8", errors="replace").strip()[:300]
        return "", f"[Hermes error (rc={proc.returncode}): {err or out[:300]}]"
    if not out:
        return "", "[Hermes returned no output]"
    return _split_hermes_output(out)


# ── Approval bridge (Web UI ↔ Hermes subprocess) ──────────────────────────
# A dangerous command inside a streaming Hermes run blocks the agent thread and
# emits {"ev":"pending_approval",...} on stdout. We relay that to the browser as
# a WS approval card; the owner's tap arrives at the SYNC POST handler, which must
# write the response back to THIS subprocess's stdin (resolve runs inside the
# child — see APPROVAL_FLOW_DESIGN.md). This registry bridges the two: it maps a
# per-run session_key to the subprocess's stdin + the event loop, so the sync
# handler can schedule a thread-safe stdin write onto the async loop.
_approval_runs: dict = {}            # session_key → {"stdin": StreamWriter, "loop": AbstractEventLoop}
_approval_runs_lock = threading.Lock()


def submit_approval_decision(session_key: str, decision: str) -> dict:
    """Called by the POST handler (sync thread) when the owner taps a card.

    Schedules a one-line {"approval_response":{choice}} write onto the matching
    subprocess's stdin via the loop it was spawned on. The child's stdin-reader
    then calls resolve_gateway_approval LOCALLY, unblocking the agent.
    """
    with _approval_runs_lock:
        rec = _approval_runs.get(session_key)
    if not rec:
        return {"ok": False, "error": "no active run for that session"}
    decision = (decision or "deny").strip().lower()
    if decision not in ("once", "session", "always", "deny"):
        decision = "deny"
    stdin = rec.get("stdin")
    loop = rec.get("loop")
    if stdin is None or loop is None:
        return {"ok": False, "error": "run has no writable stdin"}
    line = json.dumps({"approval_response": {"choice": decision}}) + "\n"

    def _write():
        try:
            stdin.write(line.encode("utf-8"))
        except Exception:
            pass

    try:
        loop.call_soon_threadsafe(_write)
    except Exception as e:
        return {"ok": False, "error": f"could not deliver decision: {e}"}
    return {"ok": True, "decision": decision}


async def stream_hermes(prompt: str, *, timeout: int = 240):
    """Async generator: spawn hermes_stream_runner.py and YIELD each live event
    (NDJSON line) the moment it arrives — Hermes's real reasoning, tool actions,
    and answer deltas, streamed token-by-token. Stage 2 of real streaming.

    Yields dicts: {"ev": "reasoning"|"thinking"|"tool_start"|"tool_done"|
                   "answer_delta"|"answer"|"done"|"error"|"pending_approval", ...}.
    Proven (Stage 1, 2026-06-15): events arrive incrementally, not at the end.
    """
    py = _hermes_bridge_python()
    if not py:
        yield {"ev": "error", "text": "Hermes venv python not found"}
        return
    runner = _HERMES_AGENT_ROOT / "hermes_stream_runner.py"
    if not runner.exists():
        yield {"ev": "error", "text": "hermes_stream_runner.py missing"}
        return
    # A per-run gateway session key turns this run into an interactive approval
    # context (the runner reads HERMES_GATEWAY_SESSION and routes dangerous
    # commands to the owner via a card instead of denying outright).
    session_key = "webui-" + uuid.uuid4().hex
    env = os.environ.copy()
    env["PYTHONPATH"] = str(_HERMES_AGENT_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONUNBUFFERED"] = "1"
    env["HERMES_GATEWAY_SESSION"] = session_key
    try:
        proc = await asyncio.create_subprocess_exec(
            py, str(runner),
            cwd=str(_HERMES_AGENT_ROOT), env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except Exception as e:
        yield {"ev": "error", "text": f"stream launch failed: {e}"}
        return

    # Register the run so the POST handler can deliver an approval decision to
    # THIS subprocess's stdin.
    loop = asyncio.get_running_loop()
    with _approval_runs_lock:
        _approval_runs[session_key] = {"stdin": proc.stdin, "loop": loop}

    # Feed the prompt as ONE json line — and KEEP stdin OPEN so the parent can
    # later write approval-response lines to it.
    try:
        proc.stdin.write((json.dumps({"prompt": prompt}) + "\n").encode("utf-8"))
        await proc.stdin.drain()
    except Exception:
        pass

    # While the run is parked on an approval, the agent emits no events — so we
    # must NOT apply the normal idle timeout (it would kill a run that's legitimately
    # waiting for the owner's tap). Track that state and use a generous wait while
    # waiting for approval; the engine itself owns the 300s approval timeout (→deny).
    awaiting_approval = False
    try:
        while True:
            read_timeout = None if awaiting_approval else timeout
            try:
                if read_timeout is None:
                    line = await proc.stdout.readline()
                else:
                    line = await asyncio.wait_for(proc.stdout.readline(), timeout=read_timeout)
            except asyncio.TimeoutError:
                yield {"ev": "error", "text": f"stream timed out after {timeout}s"}
                try:
                    proc.kill()
                except Exception:
                    pass
                return
            if not line:
                break
            s = line.decode("utf-8", errors="replace").strip()
            if not s:
                continue
            try:
                ev = json.loads(s)
            except Exception:
                # Non-JSON line (stray hermes log) — ignore.
                continue
            kind = ev.get("ev")
            if kind == "pending_approval":
                # Park the idle timeout and tag the event with the session key so
                # the card can echo it back on the POST.
                awaiting_approval = True
                ev["session_key"] = session_key
            elif awaiting_approval and kind in ("tool_start", "tool_done", "answer_delta",
                                                "answer", "reasoning", "done", "error"):
                # The run resumed after a decision — restore the idle timeout.
                awaiting_approval = False
            yield ev
    finally:
        # On any exit (including the browser disconnecting mid-wait), tell the
        # child to DENY anything still pending so it can't hang to the 300s timeout,
        # then unregister and reap.
        try:
            if proc.stdin and not proc.stdin.is_closing():
                proc.stdin.write(
                    (json.dumps({"approval_response": {"choice": "deny", "resolve_all": True}}) + "\n").encode("utf-8")
                )
                await proc.stdin.drain()
                proc.stdin.close()
        except Exception:
            pass
        with _approval_runs_lock:
            _approval_runs.pop(session_key, None)
        try:
            await proc.wait()
        except Exception:
            pass

# Live bot-console log sources. Bots are launched detached (WMI Win32_Process),
# so we cannot attach to their stdout pipes — instead we tail their log files
# and stream new lines over the WebSocket. Each entry maps a bot key to the
# candidate log paths, newest-mtime wins.
BOT_LOG_SOURCES = {
    "gateway": [
        HERMES_HOME / "logs" / "gateway.log",
        HERMES_HOME / "logs" / "gateway-stdio.log",
    ],
    "bridge": [
        WORKSPACE_ROOT / "discord" / "discord-bridge" / "logs" / "server.log",
        WORKSPACE_ROOT / "discord" / "discord-bridge" / "start_out.log",
    ],
    "openclaw": [
        WORKSPACE_ROOT / "discord" / "discord-openclaw" / "openclaw.log",
    ],
}

# Where browser-automation viewer frames are written before broadcast.
BROWSER_FRAMES_DIR = (WORKSPACE_ROOT / "discord" / "browser_automation"
                      / "downloads" / "automation_frames")
MEMORY_FILES = {"MEMORY": MEMORIES_DIR / "MEMORY.md", "USER": MEMORIES_DIR / "USER.md"}
MAX_MEMORY_FILE_BYTES = 512 * 1024

# Persisted per-bot model/provider overrides for the Bot Customization Editor.
BOT_CONFIG_FILE = WORKSPACE_ROOT / "discord" / "bot_config.json"
BOT_CONFIG_KEYS = {"gateway", "openclaw", "bridge"}

# Models the editor exposes per bot. Each entry: {id, label}. The id is what the
# runtime actually dispatches (provider-prefixed where the backend keys on it).
BOT_MODEL_CATALOG = {
    "gateway": [
        {"id": "opencode/big-pickle", "label": "OpenCode · Big Pickle (local)"},
        {"id": "opencode/grok-code", "label": "OpenCode · Grok Code (local)"},
        {"id": "cerebras/gpt-oss-120b", "label": "Cerebras · GPT-OSS 120B"},
        {"id": "openrouter/anthropic/claude-3.5-sonnet", "label": "OpenRouter · Claude 3.5 Sonnet"},
        {"id": "openrouter/openai/gpt-4o", "label": "OpenRouter · GPT-4o"},
        {"id": "openrouter/meta-llama/llama-3.1-70b-instruct", "label": "OpenRouter · Llama 3.1 70B"},
    ],
    "openclaw": [
        {"id": "cerebras/gpt-oss-120b", "label": "Cerebras · GPT-OSS 120B"},
        {"id": "cerebras/llama3.1-8b", "label": "Cerebras · Llama 3.1 8B"},
        {"id": "openrouter/meta-llama/llama-3.1-8b-instruct", "label": "OpenRouter · Llama 3.1 8B"},
        {"id": "openrouter/anthropic/claude-3.5-sonnet", "label": "OpenRouter · Claude 3.5 Sonnet"},
        {"id": "openrouter/openai/gpt-4o", "label": "OpenRouter · GPT-4o"},
    ],
    "bridge": [
        {"id": "opencode/big-pickle", "label": "OpenCode · Big Pickle (local)"},
        {"id": "opencode/grok-code", "label": "OpenCode · Grok Code (local)"},
        {"id": "cerebras/gpt-oss-120b", "label": "Cerebras · GPT-OSS 120B"},
        {"id": "openrouter/anthropic/claude-3.5-sonnet", "label": "OpenRouter · Claude 3.5 Sonnet"},
    ],
}

# Providers selectable for OpenClaw's direct-inference path (drives API key/base URL).
BOT_PROVIDER_CATALOG = [
    {"id": "cerebras", "label": "Cerebras (direct)"},
    {"id": "openrouter", "label": "OpenRouter (direct)"},
    {"id": "custom", "label": "Custom API (OpenAI-compatible)"},
]

# Default display name + monogram fallback used when the user hasn't customized.
BOT_DEFAULTS = {
    "gateway": {"name": "Im Minkook", "initial": "M"},
    "openclaw": {"name": "Fashion", "initial": "F"},
    "bridge": {"name": "RoketPunchaBluu", "initial": "R"},
}

# Uploaded bot avatars live alongside the other webui state under HERMES_HOME.
AVATARS_DIR = HERMES_HOME / "webui" / "avatars"
MAX_AVATAR_BYTES = 4 * 1024 * 1024  # 4 MB cap
AVATAR_EXTS = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
               "gif": "image/gif", "webp": "image/webp"}

_BOT_CONFIG_CACHE = {"data": None, "mtime": 0.0}


def find_avatar_file(bot_key: str):
    """Return the stored avatar Path for a bot (any supported ext), or None."""
    bot_key = (bot_key or "").lower()
    if bot_key not in BOT_CONFIG_KEYS:
        return None
    for ext in AVATAR_EXTS:
        p = AVATARS_DIR / f"{bot_key}.{ext}"
        if p.exists():
            return p
    return None


def load_bot_config() -> dict:
    """Read bot_config.json (cached on mtime). Shape: {"bots": {bot: {...}}}."""
    try:
        mt = BOT_CONFIG_FILE.stat().st_mtime if BOT_CONFIG_FILE.exists() else 0.0
    except OSError:
        mt = 0.0
    if _BOT_CONFIG_CACHE["data"] is not None and _BOT_CONFIG_CACHE["mtime"] == mt:
        return _BOT_CONFIG_CACHE["data"]
    data = {"bots": {}}
    if BOT_CONFIG_FILE.exists():
        try:
            loaded = json.loads(BOT_CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("bots"), dict):
                data = loaded
        except Exception as e:
            logger.warning("Failed to read bot_config.json: %s", e)
    _BOT_CONFIG_CACHE.update(data=data, mtime=mt)
    return data


def save_bot_config(bots: dict) -> None:
    """Atomically persist the bots map and invalidate the cache."""
    payload = json.dumps({"bots": bots}, indent=2)
    with hermes_file_lock(BOT_CONFIG_FILE):
        atomic_write_text(BOT_CONFIG_FILE, payload)
    _BOT_CONFIG_CACHE.update(data=None, mtime=0.0)


def get_bot_override(bot_key: str) -> dict:
    """Return the persisted override dict for one bot (empty if none)."""
    return (load_bot_config().get("bots", {}) or {}).get((bot_key or "").lower(), {}) or {}


def bot_config_public_view() -> dict:
    """Build the /api/botconfig GET payload. API keys are masked, never echoed raw."""
    cfg = load_bot_config()
    bots = cfg.get("bots", {}) or {}
    out = {}
    for bot in BOT_CONFIG_KEYS:
        ov = bots.get(bot, {}) or {}
        key = (ov.get("apiKey") or "").strip()
        defaults = BOT_DEFAULTS.get(bot, {"name": bot.title(), "initial": bot[:1].upper()})
        display_name = (ov.get("displayName") or "").strip()
        avatar = find_avatar_file(bot)
        pfp_url = None
        if avatar:
            try:
                pfp_url = f"/api/botconfig/avatar?bot={bot}&v={int(avatar.stat().st_mtime)}"
            except OSError:
                pfp_url = f"/api/botconfig/avatar?bot={bot}"
        out[bot] = {
            "model": ov.get("model") or "",
            "provider": ov.get("provider") or "",
            "baseUrl": ov.get("baseUrl") or "",
            "hasApiKey": bool(key),
            "apiKeyMasked": ("•" * 8 + key[-4:]) if len(key) >= 4 else ("•" * len(key)),
            "displayName": display_name,
            "defaultName": defaults["name"],
            "effectiveName": display_name or defaults["name"],
            "initial": (display_name or defaults["name"])[:1].upper(),
            "pfpUrl": pfp_url,
        }
    return {
        "bots": out,
        "modelCatalog": BOT_MODEL_CATALOG,
        "providerCatalog": BOT_PROVIDER_CATALOG,
    }

# ---------------------------------------------------------------------------
# Cross-process Locking & Atomic Write Helpers
# ---------------------------------------------------------------------------
try:
    import msvcrt
except ImportError:
    msvcrt = None

@contextlib.contextmanager
def hermes_file_lock(target: Path, timeout: float = 5.0):
    """Sidecar .lock (e.g. USER.md.lock) with msvcrt byte-lock.
    Mirrors hermes-agent/hermes_cli/auth.py:945-1018. Windows quirk:
    msvcrt.locking needs a non-empty file (auth.py:985-988)."""
    lock_path = target.with_suffix(target.suffix + ".lock")
    if msvcrt and (not lock_path.exists() or lock_path.stat().st_size == 0):
        try:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            lock_path.write_text("L", encoding="utf-8")
        except Exception:
            pass
    try:
        f = open(lock_path, "r+" if msvcrt else "a+", encoding="utf-8")
    except Exception:
        f = None
    acquired = False
    try:
        if f:
            deadline = _time.time() + timeout
            while True:
                try:
                    if msvcrt:
                        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    acquired = True
                    break
                except OSError:
                    if _time.time() > deadline:
                        raise TimeoutError(f"Could not lock {target.name} within {timeout}s")
                    _time.sleep(0.05 + random.uniform(0, 0.05))
        yield
    finally:
        if acquired and msvcrt and f:
            try:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        if f:
            f.close()

def atomic_write_text(path: Path, text: str):
    """state_manager.py:93-114 pattern: mkstemp + fsync + os.replace, retried."""
    data = text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp_", suffix=".swp")
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            _time.sleep(0.02 * (2 ** attempt) + random.uniform(0, 0.01))
    try:
        os.remove(tmp)
    except Exception:
        pass
    raise PermissionError(f"Could not replace {path} after retries")

# ---------------------------------------------------------------------------
# Authentication & Lockout Settings
# ---------------------------------------------------------------------------
WEBUI_PIN = os.environ.get("WEBUI_PIN", "")
AUTH_COOKIE_NAME = "webui_auth"
AUTH_COOKIE_MAX_AGE = 31536000  # 365 days
AUTH_TOKENS_FILE = HERMES_HOME / "webui" / "auth_tokens.json"

def _load_auth_tokens() -> dict:
    """token -> created_ts; prunes tokens older than the cookie lifetime."""
    try:
        data = json.loads(AUTH_TOKENS_FILE.read_text(encoding="utf-8"))
        now = _time.time()
        return {t: ts for t, ts in data.items() if now - ts < AUTH_COOKIE_MAX_AGE}
    except Exception:
        return {}

AUTH_TOKENS = _load_auth_tokens()

def _save_auth_tokens():
    try:
        _save_tokens_under_lock()
    except Exception as e:
        logger.warning("Could not persist auth tokens: %s", e)

def _save_tokens_under_lock():
    with hermes_file_lock(AUTH_TOKENS_FILE):
        atomic_write_text(AUTH_TOKENS_FILE, json.dumps(AUTH_TOKENS))

# Lockout tracking
LOGIN_FAILURES = {}           # ip -> [fail_timestamps]
LOGIN_LOCKOUT_THRESHOLD = 10  # fails within window...
LOGIN_LOCKOUT_WINDOW = 600    # ...of 10 minutes
LOGIN_LOCKOUT_SECONDS = 300   # locks that ip for 5 minutes

def _client_ip(handler):
    return (handler.headers.get("CF-Connecting-IP")
            or handler.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            or handler.client_address[0])

def _login_locked(ip):
    now = _time.time()
    fails = [t for t in LOGIN_FAILURES.get(ip, []) if now - t < max(LOGIN_LOCKOUT_WINDOW, LOGIN_LOCKOUT_SECONDS)]
    LOGIN_FAILURES[ip] = fails
    recent = [t for t in fails if now - t < LOGIN_LOCKOUT_WINDOW]
    return len(recent) >= LOGIN_LOCKOUT_THRESHOLD and (now - max(fails)) < LOGIN_LOCKOUT_SECONDS

# ---------------------------------------------------------------------------
# Shared Memory Parsing & Skills Scanning Helpers
# ---------------------------------------------------------------------------
import re as _re
_SECTION_SPLIT = _re.compile(r"\r?\n\s*§\s*\r?\n")

def parse_memory_blocks(raw: str) -> list:
    blocks = [b.strip() for b in _SECTION_SPLIT.split(raw)]
    return [b for b in blocks if b]

def serialize_memory_blocks(blocks: list) -> str:
    clean = [b.strip().replace("\r\n", "\n") for b in blocks if b and b.strip()]
    return "\n§\n".join(clean) + "\n"

_SKILLS_CACHE = {"ts": 0.0, "data": None}

def scan_skills_catalog():
    if _SKILLS_CACHE["data"] is not None and _time.time() - _SKILLS_CACHE["ts"] < 30:
        return _SKILLS_CACHE["data"]
    catalog = []
    if SKILLS_DIR.is_dir():
        for root, dirs, files in os.walk(SKILLS_DIR):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            if "SKILL.md" not in files:
                continue
            try:
                rel = Path(root).relative_to(SKILLS_DIR)
                parts = rel.parts
                entry = {
                    "path": str(rel).replace("\\", "/"),
                    "category": parts[0] if parts else "uncategorized",
                    "name": parts[-1],
                    "description": "",
                    "tags": [],
                    "version": ""
                }
                try:
                    raw = (Path(root) / "SKILL.md").read_text(encoding="utf-8-sig")
                except OSError:
                    continue
                if raw.startswith("---"):
                    end = raw.find("---", 3)
                    if end != -1:
                        for line in raw[3:end].splitlines():
                            s = line.strip()
                            if s.startswith("description:"):
                                entry["description"] = s[12:].strip().strip('"\'')
                            elif s.startswith("name:"):
                                entry["name"] = s[5:].strip().strip('"\'')
                            elif s.startswith("version:"):
                                entry["version"] = s[8:].strip()
                            elif s.startswith("tags:"):
                                entry["tags"] = [t.strip() for t in s[5:].strip(" []").split(",") if t.strip()]
                catalog.append(entry)
            except Exception:
                continue
    catalog.sort(key=lambda e: (e["category"], e["name"]))
    _SKILLS_CACHE.update(ts=_time.time(), data=catalog)
    return catalog


# ---------------------------------------------------------------------------
# Owner consent gate — pending-skill review surface.
# A skill the agent just LEARNED is held with a `.pending` marker file in its
# dir (written by hermes-agent/tools/skill_manager_tool when
# skills.require_owner_approval is on). The Web UI reads those markers directly
# off disk (same SKILLS_DIR it already scans) so the owner can Approve (delete
# the marker -> permanent) or Reject (remove the skill dir) with one tap — the
# "approve a new capability once, then sleep" gate, made a glance-and-button.
# ---------------------------------------------------------------------------
def scan_pending_skills() -> list:
    """Skills awaiting the owner's approval (dirs containing a .pending marker)."""
    out = []
    if not SKILLS_DIR.is_dir():
        return out
    for root, dirs, files in os.walk(SKILLS_DIR):
        if ".pending" not in files:
            continue
        sdir = Path(root)
        name = sdir.name
        desc = ""
        try:
            md = sdir / "SKILL.md"
            if md.exists():
                raw = md.read_text(encoding="utf-8-sig")
                if raw.startswith("---"):
                    end = raw.find("---", 3)
                    body = raw[3:end] if end != -1 else raw
                    for line in body.splitlines():
                        s = line.strip()
                        if s.startswith("description:"):
                            desc = s[12:].strip().strip('"\''); break
        except Exception:
            pass
        out.append({
            "name": name,
            "path": str(sdir.relative_to(SKILLS_DIR)).replace("\\", "/"),
            "description": desc,
        })
    out.sort(key=lambda e: e["name"])
    return out


def _resolve_pending_skill_dir(rel_path: str) -> Path | None:
    """Safely resolve a pending skill's dir under SKILLS_DIR (no path escape)."""
    if not rel_path:
        return None
    try:
        target = (SKILLS_DIR / rel_path).resolve()
        target.relative_to(SKILLS_DIR.resolve())  # raises if outside
        if (target / ".pending").exists():
            return target
    except Exception:
        return None
    return None


def approve_pending_skill_ui(rel_path: str) -> dict:
    """Owner approves: delete the .pending marker -> skill becomes permanent."""
    d = _resolve_pending_skill_dir(rel_path)
    if d is None:
        return {"ok": False, "error": "Not a pending skill (or already resolved)."}
    try:
        (d / ".pending").unlink()
        _SKILLS_CACHE.update(ts=0.0, data=None)  # invalidate so it re-scans
        return {"ok": True, "message": f"Approved '{d.name}' — now permanent."}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def reject_pending_skill_ui(rel_path: str) -> dict:
    """Owner rejects: remove the skill dir entirely (never ingrained)."""
    d = _resolve_pending_skill_dir(rel_path)
    if d is None:
        return {"ok": False, "error": "Not a pending skill (or already resolved)."}
    try:
        shutil.rmtree(d, ignore_errors=True)
        _SKILLS_CACHE.update(ts=0.0, data=None)
        return {"ok": True, "message": f"Rejected '{d.name}' — removed."}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def get_bot_network_status():
    status = {"turn": None, "bots": {}, "opencode": {"online": False}}
    try:
        if NETWORK_STATE_FILE.exists():
            status["turn"] = json.loads(NETWORK_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    
    # Gateway: pid file + liveness
    pid_file = HERMES_HOME / "gateway.pid"
    gw = {"online": False, "pid": None}
    try:
        if pid_file.exists():
            pid = int(pid_file.read_text().strip())
            gw["pid"] = pid
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if h:
                gw["online"] = True
                ctypes.windll.kernel32.CloseHandle(h)
    except Exception:
        pass
    status["bots"]["gateway"] = gw
    
    # Bridge: it hosts this very server — report own pid
    status["bots"]["bridge"] = {"online": True, "pid": os.getpid()}
    
    # OpenClaw: heuristic — log freshness (<5 min)
    oc_log = WORKSPACE_ROOT / "discord" / "discord-openclaw" / "openclaw.log"
    oc = {"online": False, "log_age_s": None}
    try:
        if oc_log.exists():
            age = _time.time() - oc_log.stat().st_mtime
            oc = {"online": age < 300, "log_age_s": round(age)}
    except Exception:
        pass
    status["bots"]["openclaw"] = oc
    
    # OpenCode server (port 4099)
    try:
        import urllib.request as _rq
        openserver_url = os.environ.get("OPENSERVER_URL", "http://127.0.0.1:4099")
        req = _rq.Request(openserver_url, method="HEAD")
        try:
            with _rq.urlopen(req, timeout=1.5) as response:
                status["opencode"]["online"] = True
        except _rq.HTTPError:
            status["opencode"]["online"] = True
        except Exception:
            pass
    except Exception:
        pass
    return status


BOT_RESTART_MAPPING = {
    "gateway": "Gateway",
    "bridge": "Bridge",
    "openclaw": "OpenClaw",
    "ocserver": "OCServer",
    "all": "All",
}


def trigger_bot_restart(bot: str) -> tuple:
    """Launch start_all.ps1 to (re)start a bot. Returns (ok, message).

    Shared by the HTTP /api/bots/restart endpoint and the WS action trigger.
    """
    if not bot or not isinstance(bot, str):
        return False, "Missing bot parameter"
    mapped_bot = BOT_RESTART_MAPPING.get(bot.lower())
    if not mapped_bot:
        return False, (f"Invalid bot '{bot}'. Must be one of: "
                       f"{list(BOT_RESTART_MAPPING.keys())}")
    try:
        import subprocess
        script_path = str(WORKSPACE_ROOT / "discord" / "discord-bridge" / "start_all.ps1")
        cmd = [
            "powershell.exe", "-NoProfile",
            "-ExecutionPolicy", "Bypass",
            "-File", script_path,
            "-Bot", mapped_bot,
        ]
        # DETACHED_PROCESS = 0x00000008, CREATE_NO_WINDOW = 0x08000000
        subprocess.Popen(cmd, creationflags=0x00000008 | 0x08000000, close_fds=True)
        return True, f"Restart initiated for {mapped_bot}"
    except Exception as e:
        logger.exception("Failed to restart bot")
        return False, f"Failed to initiate restart: {e}"


# ---------------------------------------------------------------------------
# Bot Network Consolidation (Task 7)
#   1. Live bot consoles  — tail each bot's log file, stream new lines over WS.
#   2. Automation viewer  — capture the active Playwright page, push as base64.
#   3. Action triggers    — restart a bot / capture a frame on demand.
# ---------------------------------------------------------------------------

# Per-bot read offsets for the tailer + a small ring buffer so freshly connected
# clients get the recent backlog without re-reading entire log files.
_bot_log_offsets: dict[str, int] = {}
_bot_console_ring: dict[str, list] = {}
_CONSOLE_RING_MAX = 200


def _resolve_bot_log(bot: str) -> Path | None:
    """Pick the most recently modified existing log file for a bot."""
    best, best_mtime = None, -1.0
    for cand in BOT_LOG_SOURCES.get(bot, []):
        try:
            if cand.is_file():
                mt = cand.stat().st_mtime
                if mt > best_mtime:
                    best, best_mtime = cand, mt
        except OSError:
            continue
    return best


def _read_new_log_lines(bot: str, max_bytes: int = 64 * 1024) -> list:
    """Return new lines appended to a bot's log since the last read.

    Handles truncation/rotation (offset reset) gracefully. Returns at most a
    bounded slice so a huge first read can't flood the socket.
    """
    path = _resolve_bot_log(bot)
    if not path:
        return []
    key = str(path)
    try:
        size = path.stat().st_size
    except OSError:
        return []

    prev = _bot_log_offsets.get(key)
    partial_first = False
    if prev is None:
        # First sight of this file: start near the tail so we don't replay
        # the whole history, but show a little recent context.
        prev = max(0, size - max_bytes)
        # When we seek into the middle of the file, the first line (and possibly
        # the first multi-byte char) is likely a fragment — drop it.
        partial_first = prev > 0
    elif size < prev:
        # File was truncated/rotated — restart from the beginning.
        prev = 0

    if size <= prev:
        _bot_log_offsets[key] = size
        return []

    try:
        with open(path, "rb") as f:
            f.seek(prev)
            chunk = f.read(size - prev)
    except OSError:
        return []
    _bot_log_offsets[key] = size

    # Drop a leading partial line/char fragment from a mid-file first read.
    if partial_first:
        nl = chunk.find(b"\n")
        chunk = chunk[nl + 1:] if nl != -1 else b""

    text = chunk.decode("utf-8", errors="replace")
    lines = [ln.rstrip("\r") for ln in text.split("\n") if ln.strip()]
    return lines[-_CONSOLE_RING_MAX:]


def _push_console_ring(bot: str, lines: list) -> None:
    ring = _bot_console_ring.setdefault(bot, [])
    ring.extend(lines)
    if len(ring) > _CONSOLE_RING_MAX:
        del ring[:-_CONSOLE_RING_MAX]


def console_snapshot() -> dict:
    """Recent buffered console lines per bot, for newly connected clients."""
    return {bot: list(lines) for bot, lines in _bot_console_ring.items()}


# ── Agent event stream (watch panel) ──────────────────────────────────────
# The Hermes runtime's webui_relay observer plugin appends execution events
# (sessions, turns, api calls, tool calls, sub-agents) as JSON lines to a shared
# file under HERMES_HOME. We tail it and broadcast each event over WS as
# `agent_event` for the watch panel. (Cross-process bridge: the Web UI venv does
# not import the Hermes package — same pattern as the bot-console tailer.)
AGENT_EVENTS_FILE = HERMES_HOME / "webui" / "agent_events.jsonl"
_agent_events_offset = 0


def _read_new_agent_events() -> list:
    """Return newly appended event dicts since the last read (handles truncation)."""
    global _agent_events_offset
    try:
        if not AGENT_EVENTS_FILE.exists():
            return []
        size = AGENT_EVENTS_FILE.stat().st_size
        if size < _agent_events_offset:
            # File was truncated/rotated — restart from the top.
            _agent_events_offset = 0
        if size == _agent_events_offset:
            return []
        with AGENT_EVENTS_FILE.open("r", encoding="utf-8", errors="replace") as fh:
            fh.seek(_agent_events_offset)
            chunk = fh.read()
            _agent_events_offset = fh.tell()
        events = []
        for line in chunk.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # partial line; will be re-read once complete
        return events
    except Exception as e:
        logger.debug("agent-events read failed: %s", e)
        return []


async def agent_events_tail_loop(poll_interval: float = 0.5) -> None:
    """Background task: tail the agent-events JSONL and broadcast each event."""
    global _agent_events_offset
    # Prime the offset to end-of-file so we only stream NEW events on connect
    # (the panel backfills recent history via a separate request if it wants it).
    try:
        if AGENT_EVENTS_FILE.exists():
            _agent_events_offset = AGENT_EVENTS_FILE.stat().st_size
    except Exception:
        _agent_events_offset = 0
    while True:
        try:
            events = _read_new_agent_events()
            for ev in events:
                await broadcast({"type": "agent_event", "event": ev})
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.debug("agent-events tail iteration failed: %s", e)
        await asyncio.sleep(poll_interval)


async def bot_console_tail_loop(poll_interval: float = 1.5) -> None:
    """Background task: poll bot log files and broadcast newly appended lines."""
    # Prime offsets so the first iteration only emits a small recent tail.
    while True:
        try:
            for bot in BOT_LOG_SOURCES:
                lines = _read_new_log_lines(bot)
                if lines:
                    _push_console_ring(bot, lines)
                    await broadcast({
                        "type": "bot_console",
                        "bot": bot,
                        "lines": lines,
                    })
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.debug("console tail iteration failed: %s", e)
        await asyncio.sleep(poll_interval)


def _select_active_page(provider: str | None = None):
    """Pick the live automation page to mirror. Returns (page, chosen_label) or
    (None, None). Selection order: explicit provider → the /web-do agent page →
    any open provider page."""
    mgr = shared_browser_mgr
    if mgr is None:
        return None, None
    try:
        pages = getattr(mgr, "pages", {}) or {}
        if provider and provider in pages and not pages[provider].is_closed():
            return pages[provider], provider
        agent_page = getattr(mgr, "_agent_page", None)
        if agent_page is not None and not agent_page.is_closed():
            return agent_page, "agent"
        for prov, pg in pages.items():
            try:
                if not pg.is_closed():
                    return pg, prov
            except Exception:
                continue
    except Exception:
        return None, None
    return None, None


async def capture_browser_frame(provider: str | None = None) -> dict:
    """Screenshot the active automation page and return a base64 data URL.

    Best-effort: returns {"ok": False, "error": ...} if no live page exists.
    """
    if shared_browser_mgr is None:
        return {"ok": False, "error": "Browser manager not running."}

    page, chosen = _select_active_page(provider)
    if page is None:
        return {"ok": False, "error": "No active browser page to capture."}

    try:
        png = await page.screenshot(type="png", full_page=False)
    except Exception as e:
        return {"ok": False, "error": f"Screenshot failed: {e}"}

    # Persist a copy for debugging, then return inline base64.
    try:
        BROWSER_FRAMES_DIR.mkdir(parents=True, exist_ok=True)
        frame_path = BROWSER_FRAMES_DIR / f"frame_{chosen}_{int(_time.time())}.png"
        frame_path.write_bytes(png)
    except OSError:
        pass

    b64 = base64.b64encode(png).decode("ascii")
    url = ""
    try:
        url = page.url
    except Exception:
        pass
    return {
        "ok": True,
        "provider": chosen,
        "dataUrl": f"data:image/png;base64,{b64}",
        "url": url,
        "ts": _time.time(),
    }


async def broadcast_browser_frame(provider: str | None = None) -> dict:
    """Capture a frame and broadcast it to all clients. Returns the result."""
    result = await capture_browser_frame(provider)
    if result.get("ok"):
        await broadcast({
            "type": "browser_frame",
            "provider": result.get("provider"),
            "dataUrl": result["dataUrl"],
            "url": result.get("url", ""),
            "ts": result.get("ts"),
        })
    else:
        await broadcast({
            "type": "browser_frame_error",
            "message": result.get("error", "Capture failed."),
        })
    return result


# ---------------------------------------------------------------------------
# Live CDP video screencast (Issue F).
#
# Playwright launches the persistent contexts on this same event loop, so we
# can open a CDP session on the active page, call Page.startScreencast, and
# forward each Page.screencastFrame (base64 JPEG) over the WebSocket. CDP
# requires acking every frame or the stream stalls.
# ---------------------------------------------------------------------------

class ScreencastManager:
    """Owns at most one active CDP screencast and forwards frames over WS."""

    def __init__(self) -> None:
        self._session = None          # CDPSession
        self._page = None             # Page being mirrored
        self._provider = None         # label of the mirrored page
        self._lock = asyncio.Lock()
        self._loop = None             # event loop the page/session live on
        self._frames_sent = 0
        # Follow mode: when the user starts the stream without pinning a
        # provider, a background watcher re-attaches the screencast to whatever
        # page the agent is actively driving (e.g. a freshly opened /web-do page).
        self._follow = False
        self._pinned_provider = None  # explicit provider, if pinned
        self._follow_task = None
        # Screencast params, reused when the watcher re-attaches to a new page.
        self._params = {"format": "jpeg", "quality": 60,
                        "maxWidth": 1280, "maxHeight": 900, "everyNthFrame": 1}

    @property
    def active(self) -> bool:
        return self._session is not None

    def status(self) -> dict:
        return {
            "active": self.active,
            "provider": self._provider,
            "frames": self._frames_sent,
            "following": self._follow,
        }

    def _on_frame(self, params: dict) -> None:
        """Sync CDP event callback — schedule ack + broadcast on the loop.

        Playwright dispatches CDP events on this same event loop, so capturing
        the session/provider here (rather than re-reading self.* inside the
        coroutine, which a concurrent stop() could have nulled) keeps the ack
        targeting the session the frame actually came from.
        """
        data = params.get("data")
        session = self._session
        loop = self._loop
        if not data or session is None or loop is None:
            return
        # CDP requires acking the frame's sessionId (a small int) or it stalls.
        session_id = params.get("sessionId")
        if not isinstance(session_id, int):
            session_id = None
        loop.create_task(self._ack_and_broadcast(
            session, self._provider, data, session_id, params.get("metadata", {})
        ))

    async def _ack_and_broadcast(self, session, provider, data: str,
                                 session_id, metadata: dict) -> None:
        # Ack first (best-effort) — a missing/late ack halts the screencast.
        # Use the captured session, not self._session, so a stop() racing in
        # between can't make us ack/forward through a torn-down session.
        if session_id is not None:
            try:
                await session.send("Page.screencastFrameAck", {"sessionId": session_id})
            except Exception:
                # Session is tearing down — drop this frame.
                return
        # If the manager moved on to a different session, don't forward stale frames.
        if session is not self._session:
            return
        self._frames_sent += 1
        await broadcast({
            "type": "screencast_frame",
            "data": f"data:image/jpeg;base64,{data}",
            "provider": provider,
            "ts": _time.time(),
            "meta": {
                "deviceWidth": metadata.get("deviceWidth"),
                "deviceHeight": metadata.get("deviceHeight"),
            } if metadata else {},
        })

    async def start(self, provider: str | None = None,
                    max_width: int = 1280, max_height: int = 900,
                    quality: int = 60, every_nth: int = 1) -> dict:
        """Begin (or restart) the screencast on the active page.

        Without an explicit ``provider``, the stream enters *follow mode*: a
        background watcher keeps it attached to whichever page the agent is
        actively driving, re-attaching when the agent opens a new page.
        """
        # Cancel any prior follow watcher before re-arming (outside the lock —
        # the watcher may be awaiting it).
        await self._cancel_follow_watcher()
        if shared_browser_mgr is not None:
            shared_browser_mgr.on_page_created_callbacks.discard(self._on_new_page_event)

        async with self._lock:
            # Tear down any existing session first (e.g. switching pages).
            await self._teardown_session_locked()

            self._params = {"format": "jpeg", "quality": quality,
                            "maxWidth": max_width, "maxHeight": max_height,
                            "everyNthFrame": every_nth}
            self._pinned_provider = provider
            self._follow = provider is None

            page, chosen = _select_active_page(provider)
            if page is None:
                return {"ok": False, "error": "No active browser page to mirror."}

            ok, err = await self._attach_locked(page, chosen)
            if not ok:
                self._follow = False
                return {"ok": False, "error": err}

            self._frames_sent = 0
            if self._follow:
                self._ensure_follow_watcher()
                if shared_browser_mgr is not None:
                    shared_browser_mgr.on_page_created_callbacks.add(self._on_new_page_event)

            await broadcast({"type": "screencast_started", "provider": chosen,
                             "following": self._follow})
            return {"ok": True, "provider": chosen}

    async def _attach_locked(self, page, chosen) -> tuple:
        """Open a CDP session on ``page`` and start the screencast. Caller holds
        the lock. Returns (ok, error_or_None). Assumes any prior session was
        already torn down via _stop_locked()."""
        if shared_browser_mgr is None:
            return False, "Browser manager not running."
        try:
            session = await page.context.new_cdp_session(page)
        except Exception as e:
            return False, f"Could not open CDP session: {e}"

        self._session = session
        self._page = page
        self._provider = chosen
        self._loop = asyncio.get_running_loop()

        session.on("Page.screencastFrame", self._on_frame)
        # When the mirrored page closes: in follow mode let the watcher pick up
        # the next page; otherwise stop the stream. Guard create_task so a close
        # during loop shutdown can't raise "loop is closed".
        def _on_page_close(*_):
            try:
                loop = self._loop
                if loop is None or loop.is_closed():
                    return
                if self._follow:
                    loop.create_task(self._reattach_if_needed())
                else:
                    loop.create_task(self.stop())
            except Exception:
                pass
        try:
            page.once("close", _on_page_close)
        except Exception:
            pass

        try:
            await session.send("Page.startScreencast", self._params)
        except Exception as e:
            await self._stop_locked()
            return False, f"startScreencast failed: {e}"
        return True, None

    async def _on_new_page_event(self, page) -> None:
        """Called when a new page is created in any context. Trigger instant recheck."""
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.create_task(self._reattach_if_needed())

    def _ensure_follow_watcher(self) -> None:
        """Start the follow watcher task if not already running."""
        if self._follow_task is None or self._follow_task.done():
            self._follow_task = asyncio.get_running_loop().create_task(self._follow_loop())

    async def _follow_loop(self, poll_interval: float = 10.0) -> None:
        """Re-attach the screencast to the agent's active page as it changes."""
        while self._follow and self._session is not None:
            try:
                await self._reattach_if_needed()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.debug("screencast follow iteration failed: %s", e)
            await asyncio.sleep(poll_interval)

    async def _reattach_if_needed(self) -> None:
        """Switch the screencast to a newly-active page when appropriate.

        Re-attach when (a) the mirrored page has closed, or (b) the agent page
        (the page /web-do drives) is live and differs from what we're mirroring.
        We deliberately only chase the *agent* page — not idle provider tabs —
        so the stream doesn't flap between equally-valid background pages.
        """
        async with self._lock:
            if not self._follow or self._session is None:
                return

            current = self._page
            current_closed = True
            try:
                current_closed = current is None or current.is_closed()
            except Exception:
                current_closed = True

            target, chosen = self._pick_follow_target()
            if target is None:
                # Nothing live to mirror right now; keep the last session unless
                # it's dead, in which case tear down.
                if current_closed:
                    await self._stop_locked()
                    self._follow = False
                    await broadcast({"type": "screencast_stopped"})
                return

            # Only switch when the current page died or the agent moved to a new page.
            if not current_closed and target is current:
                return

            await self._stop_locked_keep_follow()
            ok, _ = await self._attach_locked(target, chosen)
            if ok:
                await broadcast({"type": "screencast_started", "provider": chosen,
                                 "following": True})

    def _pick_follow_target(self):
        """Choose the page to follow: the live agent page if present, else any
        live provider page. Returns (page, label) or (None, None)."""
        mgr = shared_browser_mgr
        if mgr is None:
            return None, None
        try:
            agent_page = getattr(mgr, "_agent_page", None)
            if agent_page is not None and not agent_page.is_closed():
                return agent_page, "agent"
        except Exception:
            pass
        # Fall back to the standard selector (any live provider page).
        return _select_active_page(None)

    async def stop(self) -> dict:
        async with self._lock:
            self._follow = False
            was_active = self._session is not None
            await self._stop_locked()
        # Cancel the watcher outside the lock (it may be awaiting the lock).
        await self._cancel_follow_watcher()
        if was_active:
            await broadcast({"type": "screencast_stopped"})
        return {"ok": True}

    async def _cancel_follow_watcher(self) -> None:
        task = self._follow_task
        self._follow_task = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    async def _stop_locked(self) -> None:
        """Tear down the session AND exit follow mode. Caller holds the lock."""
        self._follow = False
        if shared_browser_mgr is not None:
            shared_browser_mgr.on_page_created_callbacks.discard(self._on_new_page_event)
        await self._teardown_session_locked()

    async def _stop_locked_keep_follow(self) -> None:
        """Tear down the current session but stay in follow mode (used when the
        watcher hops to a new page). Caller holds the lock."""
        await self._teardown_session_locked()

    async def _teardown_session_locked(self) -> None:
        session = self._session
        self._session = None
        self._page = None
        self._provider = None
        if session is not None:
            try:
                await session.send("Page.stopScreencast")
            except Exception:
                pass
            try:
                await session.detach()
            except Exception as e:
                logger.debug("CDP screencast session detach failed: %s", e)


screencast_manager = ScreencastManager()


# ---------------------------------------------------------------------------
# Human-in-the-loop steering (Task 3): inject the user's clicks on the live
# screencast back into the mirrored Playwright page.
#
# The frontend sends normalized coordinates (x_ratio / y_ratio in [0, 1]) so we
# don't have to reason about the screencast's downscaling — Playwright's
# page.mouse.click() works in CSS/viewport pixels, so we scale the ratios by the
# page's own viewport_size. We deliberately drive whatever page the screencast
# is *currently mirroring* (screencast_manager._page) rather than re-selecting,
# so the click lands on exactly the surface the user is looking at.
# ---------------------------------------------------------------------------
DEFAULT_VIEWPORT = {"width": 1920, "height": 1080}


async def handle_user_action(data: dict) -> None:
    """Dispatch a manual user_action from the screencast to the live page."""
    action = (data.get("action") or "").lower()
    if action != "click":
        # Only click steering is supported today; ignore unknown actions quietly
        # (forward-compat for future scroll/type/key actions).
        await broadcast({
            "type": "user_action_result",
            "action": action or "unknown",
            "ok": False,
            "message": f"Unsupported user action: {action or '(none)'}",
        })
        return

    page = screencast_manager._page
    if page is None or page.is_closed():
        await broadcast({
            "type": "user_action_result",
            "action": "click",
            "ok": False,
            "message": "No live page is being mirrored — start the stream first.",
        })
        return

    # Normalized ratios from the viewer; clamp defensively to the page bounds.
    try:
        x_ratio = float(data.get("x_ratio"))
        y_ratio = float(data.get("y_ratio"))
    except (TypeError, ValueError):
        await broadcast({
            "type": "user_action_result",
            "action": "click",
            "ok": False,
            "message": "Click coordinates missing or invalid.",
        })
        return
    x_ratio = min(max(x_ratio, 0.0), 1.0)
    y_ratio = min(max(y_ratio, 0.0), 1.0)

    # Real CSS viewport of the mirrored page (None for headless-without-viewport;
    # our persistent contexts always set 1920x1080, but fall back regardless).
    try:
        viewport = page.viewport_size or DEFAULT_VIEWPORT
    except Exception:
        viewport = DEFAULT_VIEWPORT
    vw = viewport.get("width") or DEFAULT_VIEWPORT["width"]
    vh = viewport.get("height") or DEFAULT_VIEWPORT["height"]

    x = round(x_ratio * vw, 1)
    y = round(y_ratio * vh, 1)

    try:
        await page.mouse.click(x, y)
    except Exception as e:
        logger.warning("Manual click injection failed at (%s, %s): %s", x, y, e)
        await broadcast({
            "type": "user_action_result",
            "action": "click",
            "ok": False,
            "message": f"Click failed: {e}",
        })
        return

    logger.info("Manual user click injected at viewport (%s, %s) "
                "[ratio %.3f, %.3f] on %s", x, y, x_ratio, y_ratio,
                screencast_manager._provider or "page")
    await broadcast({
        "type": "user_action_result",
        "action": "click",
        "ok": True,
        "x": x,
        "y": y,
        "provider": screencast_manager._provider,
    })


# ---------------------------------------------------------------------------
# Dynamic Capability & Service Registry (Task 4).
#
# Replaces the old "try OpenCode, catch the exception, then fall back" routing
# with a live capability check, so the Bridge never opens a 300s OpenCode window
# against a server that is already down. The registry exposes:
#   - a SYNC, TTL-cached TCP probe of the OpenCode server (safe to call from the
#     HTTP worker thread, which has NO event loop);
#   - an ASYNC wrapper (is_opencode_online) for the Bridge's event-loop caller,
#     which offloads the blocking connect() via asyncio.to_thread;
#   - cheap, structural status for the web LLM providers (live page present?) +
#     a last-known auth cache (the heavy adapter.is_authenticated only ever runs
#     in the existing query/login flow and feeds this cache);
#   - the live screencast socket state.
# A single GET /api/services/status surfaces all of it to the Web UI.
# ---------------------------------------------------------------------------
_PROVIDER_LABELS = {
    "gemini": "Gemini",
    "chatgpt": "ChatGPT",
    "claude": "Claude",
    "deepseek": "DeepSeek",
}


class ServiceRegistry:
    """Live online/latency/auth status for OpenCode + web LLM providers."""

    def __init__(self, opencode_url: str | None = None,
                 tcp_timeout: float = 1.0, cache_ttl: float = 2.5):
        # Honour OPENSERVER_URL so we probe whatever host/port the Bridge uses
        # (default matches the existing HEAD probe in get_bot_network_status).
        url = opencode_url or os.environ.get("OPENSERVER_URL", "http://127.0.0.1:4099")
        parsed = urllib.parse.urlparse(url)
        # Pass the hostname (e.g. "localhost") to create_connection, which
        # iterates getaddrinfo across IPv4/IPv6 — avoids the Windows "localhost
        # resolves to ::1 but we forced 127.0.0.1" false-offline trap.
        self.opencode_host = parsed.hostname or "127.0.0.1"
        self.opencode_port = parsed.port or 4099
        self.tcp_timeout = tcp_timeout
        self.cache_ttl = cache_ttl

        self._lock = threading.Lock()          # guards the cache fields only
        self._oc_cached: bool | None = None
        self._oc_latency_ms: float | None = None
        self._oc_cache_expiry: float = 0.0     # time.monotonic() deadline
        self._provider_auth: dict[str, bool] = {}

    # ---- OpenCode TCP probe (sync core) ------------------------------------
    def _probe_opencode_sync(self) -> tuple[bool, float | None]:
        """Raw blocking TCP connect. (online, latency_ms). Never raises."""
        start = _time.monotonic()
        try:
            with socket.create_connection(
                    (self.opencode_host, self.opencode_port),
                    timeout=self.tcp_timeout):
                return True, round((_time.monotonic() - start) * 1000.0, 1)
        except OSError as e:
            # ConnectionRefused (server down) / timeout (unreachable) / DNS.
            logger.debug("OpenCode TCP probe failed (%s:%s): %s",
                         self.opencode_host, self.opencode_port, e)
            return False, None

    def opencode_status_cached(self) -> tuple[bool, float | None]:
        """SYNC, TTL-cached. Safe from the HTTP thread AND inside to_thread.
        The blocking probe runs OUTSIDE the lock so concurrent callers never
        serialize on a 1s connect()."""
        now = _time.monotonic()
        with self._lock:
            if self._oc_cached is not None and now < self._oc_cache_expiry:
                return self._oc_cached, self._oc_latency_ms
        online, latency = self._probe_opencode_sync()
        with self._lock:
            self._oc_cached, self._oc_latency_ms = online, latency
            self._oc_cache_expiry = _time.monotonic() + self.cache_ttl
        return online, latency

    async def is_opencode_online(self) -> bool:
        """ASYNC entry point for the Bridge. Offloads the blocking connect so
        the event loop never stalls."""
        online, _ = await asyncio.to_thread(self.opencode_status_cached)
        return online

    # ---- Web LLM providers (cheap, no live auth probe) ---------------------
    def set_provider_auth(self, provider: str, authed: bool) -> None:
        """Update the last-known auth cache (called by the query/login flow that
        already ran the heavy adapter.is_authenticated)."""
        with self._lock:
            self._provider_auth[(provider or "").lower()] = bool(authed)

    def provider_status(self, provider: str, browser_mgr) -> dict:
        """SYNC, cheap. online = a live, non-closed page exists; authenticated =
        last cached value or None. browser_mgr may be None."""
        provider = (provider or "").lower()
        page = None
        if browser_mgr is not None:
            try:
                page = (getattr(browser_mgr, "pages", {}) or {}).get(provider)
            except Exception:
                page = None
        online = False
        if page is not None:
            try:
                online = not page.is_closed()
            except Exception:
                online = page is not None
        with self._lock:
            authed = self._provider_auth.get(provider)
        return {
            "name": _PROVIDER_LABELS.get(provider, provider.title()),
            "online": online,
            "authenticated": authed,
            "latency_ms": None,
        }

    @staticmethod
    def screencast_status(screencast_mgr) -> dict:
        return {
            "name": "Screencast socket",
            "online": bool(getattr(screencast_mgr, "active", False)),
            "authenticated": None,
            "latency_ms": None,
        }

    # ---- Aggregate for the endpoint (SYNC, fast, no event loop) ------------
    @staticmethod
    def guardian_status() -> dict:
        """Is the auto-recovery guardian alive and watching? Reported so the owner
        can SEE the safety net is up, instead of trusting that it is. The watchdog
        runs start_all.ps1 -Monitor, which touches guardian_heartbeat.txt every 60s
        cycle; a fresh heartbeat means the keeper is alive and watching. Stale (or
        missing) = it may have lapsed."""
        hb = (WORKSPACE_ROOT / "discord" / "discord-bridge" / "guardian_heartbeat.txt")
        alive = False
        age_s = None
        try:
            if hb.exists():
                age_s = round(_time.time() - hb.stat().st_mtime)
                # Monitor writes every 60s; healthy if seen within ~2.5 cycles.
                alive = age_s < 150
        except Exception:
            pass
        return {
            "name": "Guardian (auto-recovery)",
            "online": alive,
            "latency_ms": None,
            "authenticated": None,
            "heartbeat_age_s": age_s,
        }

    def status_snapshot(self, browser_mgr, screencast_mgr) -> dict:
        online, latency = self.opencode_status_cached()
        snap = {
            "opencode_server": {
                "name": "OpenCode Server",
                "online": online,
                "latency_ms": latency,
                "authenticated": None,
            },
            "guardian": self.guardian_status(),
        }
        # Iterate the live adapter registry so newly-registered providers (e.g.
        # deepseek) appear automatically; fall back to the core three if the
        # manager isn't up yet.
        providers = ("gemini", "chatgpt", "claude")
        if browser_mgr is not None:
            try:
                live = list((getattr(browser_mgr, "adapters", {}) or {}).keys())
                if live:
                    providers = tuple(live)
            except Exception:
                pass
        for prov in providers:
            snap[prov] = self.provider_status(prov, browser_mgr)
        snap["screencast"] = self.screencast_status(screencast_mgr)
        snap["checked_at"] = _time.time()
        return snap


# Global instance — imported lazily by the Bridge for routing decisions.
service_registry = ServiceRegistry()


# Context caching
_HERMES_CTX = {"text": None, "mem_mtime": 0, "user_mtime": 0, "ts": 0}
MAX_CONTEXT_CHARS = 24000  # defensive cap

def build_hermes_context() -> str:
    mem, usr = MEMORY_FILES["MEMORY"], MEMORY_FILES["USER"]
    m_mt = mem.stat().st_mtime if mem.exists() else 0
    u_mt = usr.stat().st_mtime if usr.exists() else 0
    if (_HERMES_CTX["text"] is not None and _HERMES_CTX["mem_mtime"] == m_mt
            and _HERMES_CTX["user_mtime"] == u_mt and _time.time() - _HERMES_CTX["ts"] < 60):
        return _HERMES_CTX["text"]
    parts = []
    if mem.exists():
        c = mem.read_text(encoding="utf-8-sig").strip()
        if c:
            parts.append("## Persistent Memory (Environment & Conventions)\n" + c)
    if usr.exists():
        c = usr.read_text(encoding="utf-8-sig").strip()
        if c:
            parts.append("## User Profile (Preferences & Identity)\n" + c)
    skills = scan_skills_catalog()
    if skills:
        lines = [f"- [{s['category']}] {s['path']}: {s['description']}" for s in skills if s["description"]]
        if lines:
            parts.append("## Available Skills (Hermes Agent)\n" + "\n".join(lines))
    text = "\n\n".join(parts)[:MAX_CONTEXT_CHARS]
    _HERMES_CTX.update(text=text, mem_mtime=m_mt, user_mtime=u_mt, ts=_time.time())
    return text

MAX_UPLOAD_BYTES = 50 * 1024 * 1024

COMMAND_RE = re.compile(r"^/(login|verify|invalidate|new-chat|skill-save)(?:\s+(\S+))?(?:\s+(\S+))?\s*$", re.IGNORECASE)

# ---------------------------------------------------------------------------
# File-Based Message Bus (HermesAI/.hermes/bus/) — one JSON file per message,
# written atomically so other bots never read a partial file.
# ---------------------------------------------------------------------------
BUS_DIR = HERMES_HOME / "bus"
BUS_ARCHIVE_DIR = BUS_DIR / ".archive"
SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")


def write_bus_message(sender: str, recipient: str, status: str = "idle",
                      task: str = "", output: str = "") -> str:
    ts = _time.time()
    msg_id = f"{int(ts * 1000)}_{sender}"
    payload = {
        "id": msg_id,
        "sender": sender,
        "recipient": recipient,
        "status": status,
        "task": task,
        "output": output,
        "ts": ts,
    }
    BUS_DIR.mkdir(parents=True, exist_ok=True)
    atomic_write_text(BUS_DIR / f"{msg_id}.json", json.dumps(payload, indent=2))
    return msg_id


def list_bus_messages(limit: int = 30) -> dict:
    def read_dir(d: Path) -> list:
        out = []
        if not d.is_dir():
            return out
        # Filenames start with unix-ms, so name order == time order
        for f in sorted(d.glob("*.json"), key=lambda p: p.name, reverse=True)[:limit]:
            try:
                out.append(json.loads(f.read_text(encoding="utf-8")))
            except Exception:
                continue  # tolerate partial/corrupt files from other writers
        return out
    return {"active": read_dir(BUS_DIR), "archived": read_dir(BUS_ARCHIVE_DIR)}


def _build_allowed_origins():
    origins = set()
    for port in (HTTP_PORT, WS_PORT):
        for host in ("localhost", "127.0.0.1"):
            origins.add(f"http://{host}:{port}")
            origins.add(f"https://{host}:{port}")
    for origin in os.environ.get("WEBUI_ALLOWED_ORIGINS", "").split(","):
        origin = origin.strip().rstrip("/")
        if origin:
            origins.add(origin)
    return origins


ALLOWED_ORIGINS = _build_allowed_origins()


def extract_auth_token(cookie_header: str):
    try:
        jar = http_cookies.SimpleCookie(cookie_header or "")
    except http_cookies.CookieError:
        return None
    morsel = jar.get(AUTH_COOKIE_NAME)
    return morsel.value if morsel else None


def is_authorized(cookie_header: str) -> bool:
    if not WEBUI_PIN:
        return True
    token = extract_auth_token(cookie_header)
    return bool(token) and token in AUTH_TOKENS


LOGIN_PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
<title>RESEARCH_ASSISTANT — Login</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Playfair+Display:ital,wght@0,700;0,900;1,700&family=Lora:ital@0;1&family=Space+Grotesk:wght@500;700&display=swap" rel="stylesheet">
<script>
(function() {
  try {
    const settings = JSON.parse(localStorage.getItem('webui_settings') || '{}');
    if (settings.theme === 'dark' || (!settings.theme && settings.lightTheme === false)) {
      document.documentElement.classList.add('dark-mode');
    }
    const name = settings.appDisplayName || 'RESEARCH_ASSISTANT';
    document.title = name + ' — Login';
  } catch (e) {}
})();
</script>
<style>
  :root {
    --canvas-bg: #f0ead8;
    --ink-black: #1a1a18;
    --dusty-rose: #c97b8a;
    --aged-cream: #e8e0cc;
    --input-bg: #fffcef;
    --font-serif: 'Playfair Display', 'Lora', Georgia, serif;
    --font-grotesque: 'Space Grotesk', sans-serif;
  }
  .dark-mode {
    --canvas-bg: #1c1c1e;
    --ink-black: #eee5cf;
    --dusty-rose: #d68d9c;
    --aged-cream: #28292d;
    --input-bg: #151516;
  }
  * { box-sizing: border-box; margin:0; padding:0; border-radius: 0px !important; }
  body {
    height: 100vh; height: 100dvh; display: flex; align-items: center; justify-content: center;
    background-color: var(--canvas-bg); color: var(--ink-black); font-family: var(--font-grotesque);
  }
  .login-card {
    background-color: var(--aged-cream); border: 2.5px solid var(--ink-black); padding: 2rem;
    width: min(340px, calc(100vw - 2rem)); text-align: center; box-shadow: 5px 5px 0px var(--ink-black);
  }
  h1 { font-family: var(--font-serif); font-weight: 900; font-size: 1.4rem; margin: 0 0 1.5rem; letter-spacing: -0.02em; }
  input {
    width: 100%; background: var(--input-bg); border: 2px solid var(--ink-black);
    color: var(--ink-black); font-size: 1.4rem; letter-spacing: .4em; text-align: center; padding: .75rem;
    outline: none; min-height: 44px; font-family: monospace;
  }
  input:focus { border-color: var(--dusty-rose); }
  button {
    width: 100%; margin-top: 1.2rem; background: var(--ink-black); color: var(--canvas-bg);
    border: none; padding: .9rem; font-family: var(--font-serif); font-style: italic;
    font-size: 1.1rem; font-weight: 700; cursor: pointer; min-height: 44px;
    transition: transform 0.1s ease, box-shadow 0.1s ease;
  }
  button:hover {
    transform: translate(-1px, -1px);
    box-shadow: -2px 2px 0px var(--dusty-rose);
  }
  .error { color: var(--dusty-rose); font-size: .85rem; font-weight: bold; min-height: 1.2em; margin-top: .75rem; }
  .shake { animation: shake .4s; }
  @keyframes shake { 0%,100%{transform:translateX(0)} 25%{transform:translateX(-8px)} 75%{transform:translateX(8px)} }
</style>
</head>
<body>
<form class="login-card" id="login-form">
  <h1 id="login-title">🔒 RESEARCH_ASSISTANT</h1>
  <input type="password" id="pin" inputmode="numeric" autocomplete="current-password" placeholder="PIN" autofocus>
  <button type="submit">Unlock</button>
  <div class="error" id="error"></div>
</form>
<script>
document.addEventListener('DOMContentLoaded', () => {
  try {
    const settings = JSON.parse(localStorage.getItem('webui_settings') || '{}');
    const name = settings.appDisplayName || 'RESEARCH_ASSISTANT';
    const titleEl = document.getElementById('login-title');
    if (titleEl) {
      titleEl.textContent = '🔒 ' + name;
    }
  } catch (e) {}
});

document.getElementById('login-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const card = e.target, errorEl = document.getElementById('error');
  errorEl.textContent = '';
  try {
    const res = await fetch('/api/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pin: document.getElementById('pin').value })
    });
    const data = await res.json();
    if (res.ok) { window.location.href = '/'; return; }
    errorEl.textContent = data.error || 'Wrong PIN';
  } catch (err) {
    errorEl.textContent = 'Connection error';
  }
  card.classList.remove('shake');
  void card.offsetWidth;
  card.classList.add('shake');
  document.getElementById('pin').value = '';
});
</script>
</body>
</html>
"""


def is_valid_path(path_str: str) -> bool:
    """Verify that the path exists on the filesystem."""
    try:
        return Path(path_str).exists()
    except Exception:
        return False


# ---------------------------------------------------------------------------
# HTTP Server: Serves static files and safe file explorer APIs
# ---------------------------------------------------------------------------

class WebUIHTTPHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        # Serve static files from the static directory
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def _apply_cors(self):
        """Echo the request origin only when it is on the allowlist or same-host."""
        origin = self.headers.get("Origin", "")
        if not origin:
            return
        host = self.headers.get("Host", "")
        same_host = "://" in origin and bool(host) and origin.split("://", 1)[1] == host
        if origin.rstrip("/") in ALLOWED_ORIGINS or same_host:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Vary", "Origin")

    def _check_auth(self) -> bool:
        return is_authorized(self.headers.get("Cookie", ""))

    def _send_json(self, status: int, obj, extra_headers=None):
        payload = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self._apply_cors()
        for key, value in (extra_headers or []):
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(payload)

    def _serve_login_page(self):
        payload = LOGIN_PAGE_HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path in ("/login", "/login.html"):
            self._serve_login_page()
            return

        if not self._check_auth():
            if path.startswith("/api/"):
                self._send_json(401, {"error": "Unauthorized"})
            else:
                self.send_response(302)
                self.send_header("Location", "/login")
                self.end_headers()
            return

        # 1. API: List Files
        if path == "/api/files":
            subpath = query.get("path", [""])[0]
            if not subpath:
                # Top-level: list all active Windows drive letters
                import string
                entries = []
                for letter in string.ascii_uppercase:
                    drive_path = f"{letter}:/"
                    if os.path.exists(drive_path):
                        entries.append({
                            "name": f"Drive ({letter}:)",
                            "path": drive_path,
                            "isDir": True,
                            "size": None
                        })
                self._send_json(200, entries)
                return

            # Treat subpath as an absolute path
            if not is_valid_path(subpath):
                self.send_error(404, "Path Not Found")
                return

            target_dir = Path(subpath).resolve()
            if not target_dir.is_dir():
                self.send_error(404, "Directory Not Found")
                return

            entries = []
            try:
                for entry in os.scandir(target_dir):
                    # Skip hidden files
                    if entry.name.startswith("."):
                        continue

                    # On Windows, skip hidden and system files/folders (starts with $, or has system/hidden attributes)
                    if os.name == "nt":
                        if entry.name.startswith("$"):
                            continue
                        try:
                            import ctypes
                            attrs = ctypes.windll.kernel32.GetFileAttributesW(entry.path)
                            if attrs != -1 and (attrs & 2 or attrs & 4):  # HIDDEN = 2, SYSTEM = 4
                                continue
                        except Exception:
                            pass

                    # Path is absolute, replace backslashes for JS front-end consistency
                    full_path = entry.path.replace("\\", "/")
                    entries.append({
                        "name": entry.name,
                        "path": full_path,
                        "isDir": entry.is_dir(),
                        "size": entry.stat().st_size if entry.is_file() else None
                    })
                # Sort: directories first, then alphabetically
                entries.sort(key=lambda x: (not x["isDir"], x["name"].lower()))

                self._send_json(200, entries)
            except Exception as e:
                self.send_error(500, f"Server Error: {e}")
            return

        # 2. API: Download / Preview File
        elif path == "/api/download":
            filepath_str = query.get("path", [""])[0]
            if not filepath_str or not is_valid_path(filepath_str):
                self.send_error(404, "File Not Found")
                return

            filepath = Path(filepath_str).resolve()
            if not filepath.is_file():
                self.send_error(404, "File Not Found")
                return

            try:
                self.send_response(200)
                # Determine Content-Type
                ext = filepath.suffix.lower()
                if ext in (".txt", ".log", ".md"):
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                elif ext == ".csv":
                    self.send_header("Content-Type", "text/csv; charset=utf-8")
                elif ext == ".json":
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                else:
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Disposition", f'attachment; filename="{filepath.name}"')

                self._apply_cors()
                self.end_headers()

                with open(filepath, "rb") as f:
                    self.wfile.write(f.read())
            except Exception as e:
                self.send_error(500, f"Server Error: {e}")
            return

        # 3. API: GET Memories
        elif path == "/api/memories":
            result = {}
            for key, fpath in MEMORY_FILES.items():
                if fpath.exists():
                    try:
                        raw = fpath.read_text(encoding="utf-8-sig")
                        result[key] = {
                            "blocks": parse_memory_blocks(raw),
                            "mtime": fpath.stat().st_mtime
                        }
                    except Exception as e:
                        result[key] = {"blocks": [], "mtime": 0, "error": str(e)}
                else:
                    result[key] = {"blocks": [], "mtime": 0}
            self._send_json(200, result)
            return

        # 4. API: GET Skills Catalog
        elif path == "/api/skills":
            full_path_str = query.get("full", [""])[0]
            if full_path_str:
                try:
                    resolved = (SKILLS_DIR / full_path_str).resolve()
                    if resolved.is_file() and SKILLS_DIR.resolve() in resolved.parents and resolved.name == "SKILL.md":
                        body = resolved.read_text(encoding="utf-8-sig")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/plain; charset=utf-8")
                        self._apply_cors()
                        self.end_headers()
                        self.wfile.write(body.encode("utf-8"))
                        return
                    else:
                        self.send_error(403, "Access Denied")
                        return
                except Exception as e:
                    self.send_error(500, f"Server Error: {e}")
                    return

            try:
                skills_list = scan_skills_catalog()
                self._send_json(200, {"skills": skills_list, "count": len(skills_list)})
            except Exception as e:
                self.send_error(500, f"Server Error: {e}")
            return

        # API: GET skills the agent learned that await the owner's approval
        elif path == "/api/skills/pending":
            try:
                self._send_json(200, {"pending": scan_pending_skills()})
            except Exception as e:
                self.send_error(500, f"Server Error: {e}")
            return

        # 5. API: GET Bots Network Status
        elif path == "/api/bots":
            try:
                status = get_bot_network_status()
                self._send_json(200, status)
            except Exception as e:
                self.send_error(500, f"Server Error: {e}")
            return

        # 6. API: GET Message Bus transactions (read-only view)
        elif path == "/api/bus":
            try:
                self._send_json(200, list_bus_messages())
            except Exception as e:
                self.send_error(500, f"Server Error: {e}")
            return

        # 7. API: GET Bot Customization config (model/provider per bot + catalogs)
        elif path == "/api/botconfig":
            try:
                self._send_json(200, bot_config_public_view())
            except Exception as e:
                self.send_error(500, f"Server Error: {e}")
            return

        # --- Hermes model picker (provider-agnostic, credential-aware) ---
        # GET /api/hermes/active     -> {provider, model, base_url}
        # GET /api/hermes/providers  -> [{id,label,has_key,status,env_vars}]
        # GET /api/hermes/validate?provider=X -> {provider,status,detail}
        # GET /api/hermes/models?provider=X   -> {provider, models:[{id,label,tag}]}
        elif path == "/api/hermes/active":
            self._send_json(200, call_hermes_model_bridge(["active"]))
            return
        elif path == "/api/hermes/providers":
            self._send_json(200, call_hermes_model_bridge(["providers"]))
            return
        elif path == "/api/hermes/validate":
            prov = (query.get("provider", [""])[0] or "").strip()
            if not prov:
                self.send_error(400, "provider required"); return
            self._send_json(200, call_hermes_model_bridge(["validate", prov], timeout=15))
            return
        elif path == "/api/hermes/models":
            prov = (query.get("provider", [""])[0] or "").strip()
            if not prov:
                self.send_error(400, "provider required"); return
            self._send_json(200, call_hermes_model_bridge(["models", prov], timeout=20))
            return

        # 8. API: Serve a bot's uploaded avatar image
        elif path == "/api/botconfig/avatar":
            bot = (query.get("bot", [""])[0] or "").lower()
            avatar = find_avatar_file(bot)
            if not avatar:
                self.send_error(404, "No avatar")
                return
            try:
                ctype = AVATAR_EXTS.get(avatar.suffix.lstrip(".").lower(), "application/octet-stream")
                data = avatar.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self._apply_cors()
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self.send_error(500, f"Server Error: {e}")
            return

        # 9. API: GET live service capability registry (Task 4)
        elif path == "/api/services/status":
            try:
                self._send_json(200, service_registry.status_snapshot(
                    shared_browser_mgr, screencast_manager))
            except Exception as e:
                self.send_error(500, f"Server Error: {e}")
            return

        # Serve static frontend files
        else:
            return super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/login":
            self._handle_login()
            return

        if not self._check_auth():
            self._send_json(401, {"error": "Unauthorized"})
            return

        if path == "/api/upload":
            self._handle_upload()
            return

        if path == "/api/memories":
            self._handle_memories_post()
            return

        if path == "/api/bots/restart":
            self._handle_bots_restart()
            return

        # Owner approval for a dangerous command in a running Hermes turn. The
        # card sent {session_key, decision}; we deliver the decision to that
        # subprocess's stdin (resolve runs inside the child — see APPROVAL_FLOW_DESIGN.md).
        if path == "/api/gateway/approval":
            try:
                clen = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(clen) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error": "Invalid request body"})
                return
            sk = (body.get("session_key") or "").strip()
            decision = (body.get("decision") or "").strip().lower()
            if not sk:
                self._send_json(400, {"ok": False, "error": "session_key required"})
                return
            self._send_json(200, submit_approval_decision(sk, decision))
            return

        # Owner consent gate: approve/reject a pending (newly-learned) skill.
        if path == "/api/skills/pending":
            try:
                clen = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(clen) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error": "Invalid request body"})
                return
            rel = (body.get("path") or "").strip()
            decision = (body.get("decision") or "").strip().lower()
            if decision == "approve":
                self._send_json(200, approve_pending_skill_ui(rel))
            elif decision == "reject":
                self._send_json(200, reject_pending_skill_ui(rel))
            else:
                self._send_json(400, {"ok": False, "error": "decision must be 'approve' or 'reject'"})
            return

        if path == "/api/botconfig":
            self._handle_botconfig_post()
            return

        if path == "/api/botconfig/test":
            self._handle_botconfig_test()
            return

        # --- Hermes model picker writes (auth-gated above) ---
        # POST /api/hermes/model  {provider, model} -> switch Hermes's active model
        if path == "/api/hermes/model":
            try:
                clen = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(clen) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error": "Invalid request body"}); return
            prov = (body.get("provider") or "").strip()
            model = (body.get("model") or "").strip()
            if not prov or not model:
                self._send_json(400, {"ok": False, "error": "provider and model required"}); return
            self._send_json(200, call_hermes_model_bridge(["set_model", prov, model]))
            return

        # POST /api/hermes/overlay  (multipart image) -> replace the rosy overlay.
        if path == "/api/hermes/overlay":
            self._handle_hermes_overlay_upload()
            return

        # POST /api/hermes/key  {provider, key} -> store a provider API key + revalidate.
        # The key is passed to the bridge via STDIN, never on the command line.
        if path == "/api/hermes/key":
            try:
                clen = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(clen) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error": "Invalid request body"}); return
            prov = (body.get("provider") or "").strip()
            key = (body.get("key") or "").strip()
            if not prov or not key:
                self._send_json(400, {"ok": False, "error": "provider and key required"}); return
            self._send_json(200, call_hermes_model_bridge(
                ["set_key", prov], stdin_text=key, timeout=20))
            return

        if path == "/api/botconfig/avatar":
            self._handle_avatar_upload()
            return

        self.send_error(404, "Not Found")

    def _handle_avatar_upload(self):
        """Accept a multipart image upload and store it as <bot>.<ext> under AVATARS_DIR.
        The bot key arrives as a query param (?bot=openclaw)."""
        parsed = urllib.parse.urlparse(self.path)
        bot = (urllib.parse.parse_qs(parsed.query).get("bot", [""])[0] or "").lower()
        if bot not in BOT_CONFIG_KEYS:
            self._send_json(400, {"error": "Invalid bot"})
            return

        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type:
            self._send_json(400, {"error": "Expected multipart/form-data"})
            return
        boundary_match = re.search(r'boundary="?([^";]+)"?', content_type)
        if not boundary_match:
            self._send_json(400, {"error": "Missing multipart boundary"})
            return
        try:
            content_length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            content_length = 0
        if content_length <= 0:
            self._send_json(400, {"error": "Empty upload"})
            return
        if content_length > MAX_AVATAR_BYTES:
            self._send_json(413, {"error": "Image too large (4MB max)"})
            return

        body = self.rfile.read(content_length)
        boundary = boundary_match.group(1).encode("utf-8")
        filename, content = None, None
        for raw_part in body.split(b"--" + boundary):
            part = raw_part
            if part.startswith(b"\r\n"):
                part = part[2:]
            if part.endswith(b"\r\n"):
                part = part[:-2]
            if part in (b"", b"--") or b"\r\n\r\n" not in part:
                continue
            raw_headers, payload = part.split(b"\r\n\r\n", 1)
            header_text = raw_headers.decode("utf-8", "replace")
            m = re.search(r'filename="([^"]*)"', header_text)
            if m and m.group(1):
                filename, content = m.group(1), payload
                break

        if not filename or content is None:
            self._send_json(400, {"error": "No image file in upload"})
            return
        ext = Path(filename).suffix.lstrip(".").lower()
        if ext == "jpe":
            ext = "jpg"
        if ext not in AVATAR_EXTS:
            self._send_json(400, {"error": f"Unsupported type .{ext}. Use {sorted(AVATAR_EXTS)}"})
            return

        try:
            AVATARS_DIR.mkdir(parents=True, exist_ok=True)
            # Remove any previous avatar (possibly a different extension) for this bot.
            for old in AVATARS_DIR.glob(f"{bot}.*"):
                try:
                    old.unlink()
                except OSError:
                    pass
            with open(AVATARS_DIR / f"{bot}.{ext}", "wb") as f:
                f.write(content)
        except Exception as e:
            logger.exception("Avatar save failed")
            self._send_json(500, {"error": f"Failed to save image: {e}"})
            return

        # Touch the config so the cache invalidates and the new pfpUrl is emitted.
        _BOT_CONFIG_CACHE.update(data=None, mtime=0.0)
        self._send_json(200, bot_config_public_view())

    def _handle_hermes_overlay_upload(self):
        """Replace the Hermes rosy overlay image (static/assets/rosy-overlay.png)."""
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type:
            self._send_json(400, {"ok": False, "error": "Expected multipart/form-data"}); return
        boundary_match = re.search(r'boundary="?([^";]+)"?', content_type)
        if not boundary_match:
            self._send_json(400, {"ok": False, "error": "Missing multipart boundary"}); return
        try:
            content_length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            content_length = 0
        if content_length <= 0:
            self._send_json(400, {"ok": False, "error": "Empty upload"}); return
        if content_length > 8 * 1024 * 1024:  # 8MB cap for the overlay
            self._send_json(413, {"ok": False, "error": "Image too large (8MB max)"}); return
        body = self.rfile.read(content_length)
        boundary = boundary_match.group(1).encode("utf-8")
        content = None
        for raw_part in body.split(b"--" + boundary):
            part = raw_part
            if part.startswith(b"\r\n"):
                part = part[2:]
            if part.endswith(b"\r\n"):
                part = part[:-2]
            if part in (b"", b"--") or b"\r\n\r\n" not in part:
                continue
            raw_headers, payload = part.split(b"\r\n\r\n", 1)
            if 'filename="' in raw_headers.decode("utf-8", "replace"):
                content = payload
                break
        if content is None:
            self._send_json(400, {"ok": False, "error": "No image file in upload"}); return
        try:
            assets_dir = Path(__file__).resolve().parent / "static" / "assets"
            assets_dir.mkdir(parents=True, exist_ok=True)
            # Always store as the canonical rosy-overlay.png the CSS var points at.
            with open(assets_dir / "rosy-overlay.png", "wb") as f:
                f.write(content)
        except Exception as e:
            logger.exception("Overlay save failed")
            self._send_json(500, {"ok": False, "error": f"Failed to save: {e}"}); return
        self._send_json(200, {"ok": True})

    def _handle_botconfig_test(self):
        import urllib.request
        try:
            content_length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(content_length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error": "Invalid request body"})
            return

        provider = (body.get("provider") or "").strip().lower()
        if provider and provider not in DIRECT_PROVIDER_PRESETS:
            self._send_json(400, {"ok": False, "error": f"Unknown provider '{provider}'"})
            return

        base_url = (body.get("baseUrl") or "").strip()
        if provider == "custom" and not base_url:
            self._send_json(400, {"ok": False, "error": "baseUrl is required for custom API provider"})
            return
        if base_url and not base_url.startswith(("http://", "https://")):
            self._send_json(400, {"ok": False, "error": "baseUrl must start with http:// or https://"})
            return

        model = (body.get("model") or "").strip()
        if not model:
            self._send_json(400, {"ok": False, "error": "model is required"})
            return

        # Resolve api_key
        api_key = (body.get("apiKey") or "").strip()
        bot = (body.get("bot") or "openclaw").strip().lower()
        if not api_key:
            cfg = load_bot_config()
            bot_cfg = (cfg.get("bots", {}) or {}).get(bot, {}) or {}
            api_key = (bot_cfg.get("apiKey") or "").strip()
            if not api_key:
                env = load_openclaw_config()
                preset = DIRECT_PROVIDER_PRESETS.get(provider, DIRECT_PROVIDER_PRESETS["cerebras"])
                env_key = preset.get("env_key")
                if env_key:
                    api_key = env.get(env_key, "").strip()
                if not api_key and provider == "cerebras":
                    api_key = env.get("CEREBRAS_API_KEY", "").strip()

        if not api_key:
            self._send_json(400, {"ok": False, "error": "API Key is required to test connection"})
            return

        if not base_url:
            preset = DIRECT_PROVIDER_PRESETS.get(provider, DIRECT_PROVIDER_PRESETS["cerebras"])
            base_url = preset.get("base_url", "")

        # Prepare request
        endpoint = base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": "Hello! Respond with exactly 'pong'"}],
            "max_tokens": 10
        }
        
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "OpenClawBot/1.0"
        }

        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST"
        )

        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if "choices" in data and len(data["choices"]) > 0:
                    msg = data["choices"][0].get("message", {})
                    content = msg.get("content") or msg.get("reasoning") or "Empty response"
                    self._send_json(200, {"ok": True, "message": f"Connection verified successfully! Response: {content.strip()}"})
                else:
                    self._send_json(200, {"ok": False, "error": f"Invalid API response structure: {data}"})
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            try:
                err_json = json.loads(body)
                msg = err_json.get("error", {}).get("message") or err_json.get("message") or body
            except Exception:
                msg = body
            self._send_json(200, {"ok": False, "error": f"API Error {e.code}: {msg[:200]}"})
        except Exception as e:
            self._send_json(200, {"ok": False, "error": f"Connection failed: {e}"})

    def _handle_botconfig_post(self):
        try:
            content_length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(content_length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            self._send_json(400, {"error": "Invalid request body"})
            return

        bot = (body.get("bot") or "").strip().lower()
        if bot not in BOT_CONFIG_KEYS:
            self._send_json(400, {"error": f"bot must be one of {sorted(BOT_CONFIG_KEYS)}"})
            return

        provider = (body.get("provider") or "").strip().lower()
        if provider and provider not in DIRECT_PROVIDER_PRESETS:
            self._send_json(400, {"error": f"Unknown provider '{provider}'"})
            return

        # Validate the chosen model against the catalog for this bot (unless it's custom).
        model = (body.get("model") or "").strip()
        if model and provider != "custom":
            valid_models = {m["id"] for m in BOT_MODEL_CATALOG.get(bot, [])}
            if model not in valid_models:
                self._send_json(400, {"error": f"Unknown model '{model}' for {bot}"})
                return

        base_url = (body.get("baseUrl") or "").strip()
        if provider == "custom" and not base_url:
            self._send_json(400, {"error": "baseUrl is required for custom API provider"})
            return
        if base_url and not base_url.startswith(("http://", "https://")):
            self._send_json(400, {"error": "baseUrl must start with http:// or https://"})
            return

        # Display name: trimmed, length-capped; blank = revert to default.
        display_name = (body.get("displayName") or "").strip()[:48]

        cfg = load_bot_config()
        bots = dict(cfg.get("bots", {}) or {})
        existing = dict(bots.get(bot, {}) or {})

        existing["model"] = model
        existing["provider"] = provider
        existing["baseUrl"] = base_url
        existing["displayName"] = display_name
        # API key: only overwrite when a non-blank value is supplied; an empty
        # string in the request means "leave the stored key untouched", while an
        # explicit clearKey flag wipes it.
        api_key = body.get("apiKey")
        if body.get("clearKey"):
            existing["apiKey"] = ""
        elif isinstance(api_key, str) and api_key.strip():
            existing["apiKey"] = api_key.strip()

        bots[bot] = existing
        try:
            save_bot_config(bots)
        except Exception as e:
            logger.exception("Failed to persist bot config")
            self._send_json(500, {"error": f"Failed to save: {e}"})
            return

        write_bus_message(
            "webui", bot, status="done",
            task=f"botconfig update ({bot})",
            output=f"model={model or 'default'} provider={provider or 'default'} name={display_name or 'default'}",
        )
        self._send_json(200, bot_config_public_view())

    def _handle_bots_restart(self):
        try:
            content_length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(content_length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            self._send_json(400, {"error": "Invalid request body"})
            return

        bot = body.get("bot")
        if not bot or not isinstance(bot, str):
            self._send_json(400, {"error": "Missing bot parameter"})
            return

        ok, detail = trigger_bot_restart(bot)
        if ok:
            self._send_json(200, {"status": "ok", "message": detail})
        else:
            self._send_json(400, {"error": detail})

    def _handle_memories_post(self):
        try:
            content_length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(content_length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            self._send_json(400, {"error": "Invalid request body"})
            return

        key = body.get("file")
        if key not in MEMORY_FILES:
            self._send_json(400, {"error": "file must be USER or MEMORY"})
            return

        blocks = body.get("blocks")
        if not isinstance(blocks, list) or not all(isinstance(b, str) for b in blocks):
            self._send_json(400, {"error": "blocks must be a list of strings"})
            return

        if any(re.search(r"(^|\n)\s*§\s*(\n|$)", b) for b in blocks):
            self._send_json(400, {"error": "Blocks cannot contain sections separated by a lone '§' character."})
            return

        text = serialize_memory_blocks(blocks)
        if len(text.encode("utf-8")) > MAX_MEMORY_FILE_BYTES:
            self._send_json(413, {"error": "Memory file too large"})
            return

        fpath = MEMORY_FILES[key]
        try:
            with hermes_file_lock(fpath):
                current_mtime = fpath.stat().st_mtime if fpath.exists() else 0
                expected = body.get("expected_mtime")
                if expected is not None and abs(current_mtime - float(expected)) > 1e-6:
                    self._send_json(409, {
                        "error": "File changed on disk since you loaded it. Reload and re-apply.",
                        "mtime": current_mtime
                    })
                    return
                if fpath.exists():
                    try:
                        shutil.copy2(fpath, fpath.with_suffix(fpath.suffix + ".bak"))
                    except Exception:
                        pass
                atomic_write_text(fpath, text)
                
                # Invalidate the context cache
                global _HERMES_CTX
                _HERMES_CTX["text"] = None
                
            self._send_json(200, {"ok": True, "mtime": fpath.stat().st_mtime})
        except Exception as e:
            self.send_error(500, f"Server Error: {e}")

    def _handle_login(self):
        ip = _client_ip(self)
        if _login_locked(ip):
            self._send_json(429, {"ok": False, "error": "Too many attempts. Try again in a few minutes."})
            return

        try:
            content_length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(content_length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error": "Invalid request body"})
            return

        pin = str(body.get("pin", ""))
        if not WEBUI_PIN or secrets.compare_digest(pin, WEBUI_PIN):
            token = secrets.token_hex(32)
            AUTH_TOKENS[token] = _time.time()
            _save_auth_tokens()
            LOGIN_FAILURES.pop(ip, None)
            cookie = (
                f"{AUTH_COOKIE_NAME}={token}; HttpOnly; Path=/; "
                f"SameSite=Strict; Max-Age={AUTH_COOKIE_MAX_AGE}"
            )
            self._send_json(200, {"ok": True}, extra_headers=[("Set-Cookie", cookie)])
        else:
            LOGIN_FAILURES.setdefault(ip, []).append(_time.time())
            self._send_json(401, {"ok": False, "error": "Wrong PIN"})

    def _handle_upload(self):
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type:
            self._send_json(400, {"error": "Expected multipart/form-data"})
            return

        boundary_match = re.search(r'boundary="?([^";]+)"?', content_type)
        if not boundary_match:
            self._send_json(400, {"error": "Missing multipart boundary"})
            return

        try:
            content_length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            content_length = 0
        if content_length <= 0:
            self._send_json(400, {"error": "Empty upload"})
            return
        if content_length > MAX_UPLOAD_BYTES:
            self._send_json(413, {"error": "Upload too large (50MB max)"})
            return

        body = self.rfile.read(content_length)
        boundary = boundary_match.group(1).encode("utf-8")
        saved = []
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

        # Manual multipart parse: cgi.FieldStorage is deprecated and removed in Python 3.13
        for raw_part in body.split(b"--" + boundary):
            part = raw_part
            if part.startswith(b"\r\n"):
                part = part[2:]
            if part.endswith(b"\r\n"):
                part = part[:-2]
            if part in (b"", b"--"):
                continue
            if b"\r\n\r\n" not in part:
                continue
            raw_headers, content = part.split(b"\r\n\r\n", 1)
            header_text = raw_headers.decode("utf-8", "replace")
            name_match = re.search(r'filename="([^"]*)"', header_text)
            if not name_match or not name_match.group(1):
                continue
            safe_name = re.sub(r"[^\w.\- ()\[\]]", "_", Path(name_match.group(1)).name).strip()
            if not safe_name or safe_name.startswith("."):
                continue
            dest = UPLOAD_DIR / safe_name
            counter = 1
            while dest.exists():
                dest = UPLOAD_DIR / f"{Path(safe_name).stem}_{counter}{Path(safe_name).suffix}"
                counter += 1
            try:
                with open(dest, "wb") as f:
                    f.write(content)
            except OSError as e:
                logger.error("Failed saving upload %s: %s", safe_name, e)
                continue
            saved.append({"name": dest.name, "path": str(dest)})

        self._send_json(200, {"files": saved})


def run_http_server():
    server = ThreadingHTTPServer(("0.0.0.0", HTTP_PORT), WebUIHTTPHandler)
    logger.info(f"Web UI HTTP Server running on http://0.0.0.0:{HTTP_PORT}")
    server.serve_forever()

# ---------------------------------------------------------------------------
# WebSocket Server: Handles queries, cancellation, and real-time streams
# ---------------------------------------------------------------------------

async def broadcast(message_dict):
    """Send a message to all connected WebSocket clients."""
    if not clients:
        return
    payload = json.dumps(message_dict)
    # Iterate over a copy: ws_handler mutates `clients` concurrently
    await asyncio.gather(*[client.send(payload) for client in list(clients)], return_exceptions=True)


def _ws_request_headers(websocket):
    """Headers of the WS upgrade request (compatible with old and new websockets APIs)."""
    request = getattr(websocket, "request", None)
    if request is not None and hasattr(request, "headers"):
        return request.headers
    return getattr(websocket, "request_headers", {})


async def ws_handler(websocket):
    global active_query_task, last_state

    headers = _ws_request_headers(websocket)
    cookie_header = headers.get("Cookie", "") if headers else ""
    if not is_authorized(cookie_header):
        logger.warning("Rejected unauthenticated WebSocket connection")
        await websocket.close(4001, "Unauthorized")
        return

    clients.add(websocket)
    logger.info(f"WebSocket client connected. Total clients: {len(clients)}")

    # Sync current state + recent bot-console backlog to the new client.
    try:
        await websocket.send(json.dumps({
            "type": "sync",
            "state": last_state,
            "consoles": console_snapshot(),
            "screencast": screencast_manager.status(),
        }))

        async for message in websocket:
            try:
                data = json.loads(message)
            except json.JSONDecodeError:
                continue
            msg_type = data.get("type")

            if msg_type == "query":
                prompt = data.get("prompt", "")
                research_mode = data.get("researchMode", True)
                history = data.get("history") or []
                file_paths = data.get("filePaths") or []
                inject_context = data.get("injectContext", True)
                channel = data.get("channel", "common")
                await handle_query_request(prompt, research_mode, history, file_paths, inject_context, channel)

            elif msg_type == "command":
                await handle_command_request(
                    data.get("command"), data.get("provider"),
                    category=data.get("category"), name=data.get("name"),
                    history=data.get("history") or [],
                )

            elif msg_type == "spine":
                # Unified-spine route: one request -> router picks web/code ->
                # the unified loop runs it, streaming each step live to the UI.
                await handle_spine_request(data.get("prompt", ""))

            elif msg_type == "stop":
                await handle_stop_request()

            # ── Bot Network Consolidation action triggers (Task 7) ──────────
            elif msg_type == "capture_browser":
                # Snapshot the active automation page and broadcast the frame.
                await broadcast_browser_frame(data.get("provider"))

            elif msg_type == "start_screencast":
                # Begin the live CDP video screencast of the active page (Issue F).
                result = await screencast_manager.start(data.get("provider"))
                if not result.get("ok"):
                    await broadcast({
                        "type": "screencast_error",
                        "message": result.get("error", "Could not start screencast."),
                    })

            elif msg_type == "stop_screencast":
                await screencast_manager.stop()

            elif msg_type == "user_action":
                # Human-in-the-loop steering (Task 3): map a normalized click on
                # the screencast viewport to an absolute click on the mirrored page.
                await handle_user_action(data)

            elif msg_type == "restart_bot":
                # Reuse the existing restart pathway (validates the bot key).
                bot = (data.get("bot") or "").lower()
                ok, detail = trigger_bot_restart(bot)
                await broadcast({
                    "type": "action_result",
                    "action": "restart_bot",
                    "bot": bot,
                    "ok": ok,
                    "message": detail,
                })

            elif msg_type == "get_consoles":
                # Re-send the buffered console backlog on demand.
                await websocket.send(json.dumps({
                    "type": "consoles_snapshot",
                    "consoles": console_snapshot(),
                }))

    except websockets.exceptions.ConnectionClosed:
        pass
    finally:
        clients.discard(websocket)
        logger.info(f"WebSocket client disconnected. Remaining: {len(clients)}")


def build_context_prompt(prompt: str, history: list) -> str:
    """Prepend recent conversation history so the agent has memory."""
    if not history:
        return prompt
    # Drop the duplicate tail if the client included the current prompt in history
    history_to_format = history[:-1] if (
        history[-1].get("sender") == "user" and history[-1].get("text") == prompt
    ) else history
    if not history_to_format:
        return prompt
    formatted_lines = []
    for msg in history_to_format[-12:]:  # last 12 turns: keep provider context manageable
        role = "User" if msg.get("sender") == "user" else "Assistant"
        formatted_lines.append(f"{role}: {msg.get('text', '')}")
    formatted_history = "\n".join(formatted_lines)
    return f"[Recent Channel History:\n{formatted_history}]\n\nUser's prompt: {prompt}"


def validate_upload_paths(file_paths) -> list:
    """Only accept attachment paths that actually live inside the uploads directory."""
    safe = []
    try:
        upload_root = UPLOAD_DIR.resolve()
    except OSError:
        return safe
    for p in file_paths or []:
        try:
            resolved = Path(p).resolve()
            if resolved.is_file() and upload_root in resolved.parents:
                safe.append(str(resolved))
        except (OSError, ValueError):
            continue
    return safe


def extract_file_outputs(answer: str, extra_paths=None) -> list:
    """Collect files referenced in the answer (or produced by the query) that exist
    inside the workspace, for inline download cards in the chat."""
    files, seen = [], set()
    candidates = list(extra_paths or [])
    if answer:
        # Windows paths may contain spaces (this workspace does), so match greedily
        # within the line and trim trailing words until an existing file is found.
        for m in re.finditer(r"[A-Za-z]:[\\/][^\r\n'\"`<>|*?]+", answer):
            raw = m.group(0).rstrip(".,;:!?)`*")
            while raw:
                if Path(raw).is_file():
                    candidates.append(raw)
                    break
                trimmed = raw.rstrip()
                idx = trimmed.rfind(" ")
                if idx == -1:
                    break
                raw = trimmed[:idx].rstrip(".,;:!?)`*")
    for cand in candidates:
        try:
            p = Path(cand).resolve()
            if not p.is_file():
                continue
            try:
                # Prefer a workspace-relative path when the file lives inside it.
                rel = p.relative_to(WORKSPACE_ROOT)
                path_str = str(rel).replace("\\", "/")
            except ValueError:
                # File is on a different drive / outside WORKSPACE_ROOT (e.g.
                # C:/ while the workspace is on D:/). /api/download accepts
                # absolute paths, so fall back to the absolute path instead of
                # dropping the file entirely.
                path_str = str(p).replace("\\", "/")
        except (OSError, ValueError):
            continue
        if path_str in seen:
            continue
        seen.add(path_str)
        files.append({"name": p.name, "path": path_str})
    return files


async def handle_spine_request(prompt: str):
    """Unified-spine entry point from the Web UI.

    Routes one plain-English request to the right surface (web/code) and runs the
    unified loop, streaming each step's narration live to the chat bubble via
    broadcast(type='agent_step'). Additive and isolated — the existing 'query'
    path is untouched, so this can fail without affecting the normal assistant.
    """
    prompt = (prompt or "").strip()
    if not prompt:
        return
    try:
        import sys as _sys
        from pathlib import Path as _Path
        _disc = _Path(__file__).resolve().parents[2]  # …/discord
        if str(_disc) not in _sys.path:
            _sys.path.insert(0, str(_disc))
        from agent_core.router import route_and_run
        from agent_core.web_surface import WebSurface
        from agent_core.code_surface import CodeSurface
        from agent_core.desktop_surface import DesktopSurface
        from ..opencode_client import OpenCodeClient
    except Exception as e:
        await broadcast({"type": "error", "message": f"Spine unavailable: {e}"})
        return

    # The model-agnostic reasoning core (same fast HTTP-direct path the web agent
    # uses). Resolve the OpenCode server password robustly: env first, else read
    # the bridge .env directly — so the spine works regardless of which process
    # hosts the Web UI (the audit harness, for instance, doesn't load that .env).
    _server_pass = os.environ.get("OPENCODE_SERVER_PASSWORD", "")
    if not _server_pass:
        try:
            _bridge_env = WORKSPACE_ROOT / "discord" / "discord-bridge" / ".env"
            if _bridge_env.exists():
                for _line in _bridge_env.read_text(encoding="utf-8").splitlines():
                    _line = _line.strip()
                    if _line.startswith("OPENCODE_SERVER_PASSWORD="):
                        _server_pass = _line.split("=", 1)[1].strip()
                        break
        except Exception:
            pass
    _cfg = getattr(shared_browser_mgr, "config", None) or _DummyCfg()
    _client = OpenCodeClient.from_config(_cfg)
    if _server_pass:
        _client.server_pass = _server_pass

    async def reason(system: str, user: str) -> str:
        return await _client.reason(system, user)

    # Surfaces available right now. Web needs the live browser manager.
    surfaces = {}
    if shared_browser_mgr is not None:
        surfaces["web"] = WebSurface(shared_browser_mgr)
    surfaces["code"] = CodeSurface(cwd=str(WORKSPACE_ROOT))
    # Desktop = the third hand: Hermes's proven computer_use Windows backend,
    # delegated as a oneshot (same pattern as code). Needs no browser/server,
    # only Hermes's venv — so it's always offered; it self-reports readiness.
    surfaces["desktop"] = DesktopSurface()

    # Stream each step's narration live into the chat bubble.
    async def on_trace(step_trace):
        await broadcast(step_trace.to_message())

    await broadcast({"type": "agent_step_begin", "prompt": prompt})
    try:
        chosen, result = await route_and_run(
            prompt, surfaces, reason, max_steps=10, on_trace=on_trace,
        )
        await broadcast({
            "type": "agent_answer",
            "surface": chosen,
            "status": result.status,
            "answer": result.answer,
            "steps": result.steps,
        })
    except Exception as e:
        logger.exception("Spine request failed")
        await broadcast({"type": "error", "message": f"Spine run failed: {e}"})


class _DummyCfg:
    """Fallback config if the browser manager isn't up — OpenCodeClient reads
    agent_opencode_url / agent_opencode_model off it with safe defaults."""
    agent_opencode_url = "http://localhost:4099"
    agent_opencode_model = "opencode/big-pickle"


async def handle_query_request(prompt: str, research_mode: bool = True,
                               history: list = None, file_paths: list = None,
                               inject_context: bool = True, channel: str = "common"):
    global active_query_task, last_state
    if not prompt:
        return

    # Fallback slash-command routing (the frontend normally pre-parses these)
    cmd_match = COMMAND_RE.match(prompt.strip())
    if cmd_match:
        cmd = cmd_match.group(1).lower()
        if cmd == "skill-save":
            # Fallback path has the client's history available — pass it through
            await handle_command_request(cmd, None, category=cmd_match.group(2),
                                         name=cmd_match.group(3), history=history or [])
        else:
            await handle_command_request(cmd, cmd_match.group(2))
        return

    async with active_query_lock:
        if active_query_task and not active_query_task.done():
            # Query is already running
            await broadcast({
                "type": "error",
                "message": "An agent is already running a query. Please wait."
            })
            return

        context_prompt = build_context_prompt(prompt, history or [])
        safe_files = validate_upload_paths(file_paths)

        # Reset state cache
        last_state = {
            "step": "starting",
            "steps": {},
            "logs": []
        }
        await broadcast({"type": "state", "state": last_state})

        # Spawn AgentRuntime in background task
        loop = asyncio.get_running_loop()
        active_query_task = loop.create_task(
            run_collaborative_turn_loop(prompt, research_mode, history or [], safe_files, inject_context, channel)
        )


async def handle_command_request(cmd_type: str, provider: str = None,
                                 category: str = None, name: str = None,
                                 history: list = None):
    global active_query_task, last_state
    if cmd_type not in ("login", "verify", "invalidate", "new-chat", "skill-save"):
        await broadcast({"type": "error", "message": f"Unknown command: {cmd_type}"})
        return

    async with active_query_lock:
        if active_query_task and not active_query_task.done():
            await broadcast({
                "type": "error",
                "message": "An agent is already running a query. Please wait."
            })
            return

        last_state = {
            "step": "starting",
            "steps": {},
            "logs": []
        }
        await broadcast({"type": "state", "state": last_state})

        loop = asyncio.get_running_loop()
        if cmd_type == "skill-save":
            active_query_task = loop.create_task(run_skill_save_workflow(category, name, history or []))
        else:
            active_query_task = loop.create_task(run_command_workflow(cmd_type, provider))


async def handle_stop_request():
    global active_query_task, last_state
    async with active_query_lock:
        if active_query_task and not active_query_task.done():
            logger.info("Cancelling active query task...")
            active_query_task.cancel()

            last_state["step"] = "cancelled"
            last_state["logs"].append("Query cancelled by user.")
            await broadcast({
                "type": "state",
                "state": last_state
            })
            active_query_task = None
        else:
            await broadcast({
                "type": "error",
                "message": "No query is currently running."
            })

async def run_collaborative_turn_loop(prompt: str, research_mode: bool,
                                     history: list, file_paths: list,
                                     inject_context: bool, channel: str):
    global active_query_task, last_state
    
    if channel != "common":
        await run_single_bot_turn(prompt, research_mode, build_context_prompt(prompt, history), file_paths, inject_context, bot=channel)
        return

    # Collaborative Mode (Common Room)
    lower_prompt = prompt.lower()
    active_bot = "gateway"  # default
    if any(m in lower_prompt for m in ("@minkook", "@gateway")):
        active_bot = "gateway"
    elif any(m in lower_prompt for m in ("@fashion", "@openclaw")):
        active_bot = "openclaw"
    elif any(m in lower_prompt for m in ("@bridge", "@roket")):
        active_bot = "bridge"

    visited_bots = set()
    current_prompt = prompt
    current_history = list(history or [])
    
    for hop in range(1, 5):
        visited_bots.add(active_bot)
        
        # Build context prompt with the updated history
        context_prompt = build_context_prompt(current_prompt, current_history)
        
        try:
            answer = await run_single_bot_turn(
                current_prompt, research_mode, context_prompt,
                file_paths if hop == 1 else [],  # only pass uploaded files on first hop
                inject_context, active_bot
            )
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception(f"Error in collaborative turn for {active_bot}")
            await broadcast({
                "type": "error",
                "message": f"Turn execution for {active_bot} failed: {e}"
            })
            break
            
        if not answer:
            break

        # Append this bot's response to current_history so the next bot sees it
        current_history.append({"sender": "agent", "text": answer, "bot": active_bot})
        
        # Scan the response for mentions of other bots
        lower_answer = answer.lower()
        next_bot = None
        if any(m in lower_answer for m in ("@minkook", "@gateway")):
            next_bot = "gateway"
        elif any(m in lower_answer for m in ("@fashion", "@openclaw")):
            next_bot = "openclaw"
        elif any(m in lower_answer for m in ("@bridge", "@roket")):
            next_bot = "bridge"
            
        if next_bot and next_bot not in visited_bots:
            active_bot = next_bot
            current_prompt = answer  # the next bot responds to this bot's output
            await asyncio.sleep(2.0)
        else:
            break


async def run_single_bot_turn(prompt: str, research_mode: bool = True,
                             context_prompt: str = None, file_paths: list = None,
                             inject_context: bool = True, bot: str = None) -> str:
    global last_state, shared_browser_mgr
    from ..agent_runtime import AgentRuntime

    bot_key = (bot or "gateway").lower()

    # GATEWAY === the real Hermes agent (full toolset + the approval gate). It must
    # ALWAYS run via stream_hermes, never the browser research-planner path — that
    # path only reasons/reports and never executes Hermes's tools, so the approval
    # card could never fire and "do real work" prompts only got described, not done.
    # Forcing research_mode off for gateway routes it down the stream_hermes branch
    # below. (Browsing still works — Hermes has its own browser tools; and the
    # web-research path remains available to the other bots / explicit research.)
    if bot_key == "gateway":
        research_mode = False
    bot_configs = {
        "gateway": {
            "name": "gateway",
            "model": None,
            "system": "You are Im Minkook, the Gateway orchestrator of this bot network. Be concise, authoritative, and direct. You coordinate between the user and other agents."
        },
        "openclaw": {
            "name": "openclaw",
            "model": "cerebras/gpt-oss-120b",
            "system": "You are FASHION, the OpenClaw agent in this network. You specialize in web research, Cerebras LLM integration, and automation. Style: analytical, modern, and precise."
        },
        "bridge": {
            "name": "bridge",
            "model": "opencode/big-pickle",
            "system": "You are Bridge (RoketPunchaBluu), the bridge executor bot in this network. You specialize in direct execution, software engineering, local files access, and local research. Style: helpful, direct, and technically precise."
        }
    }

    bot_cfg = bot_configs.get(bot_key, bot_configs["gateway"])
    model_name = bot_cfg["model"]
    system_prompt = bot_cfg["system"]

    # Apply persisted model override from the Bot Customization Editor.
    override = get_bot_override(bot_key)
    override_model = (override.get("model") or "").strip()
    if override_model:
        model_name = override_model
        last_state.setdefault("logs", []).append(
            f"Model override active for {bot_cfg['name'].upper()}: {override_model}"
        )

    if shared_browser_mgr:
        browser_mgr = shared_browser_mgr
    else:
        from ..browser_manager import BrowserManager
        browser_mgr = BrowserManager()

    # clean_prompt = conversation context + the user's question, WITHOUT the
    # system identity or the 14k-char Hermes header. The research planner,
    # search terms, and interactive browsing run on this so they stay focused
    # on the user's actual question (see "Research Mode context leakage" fix).
    clean_prompt = context_prompt or prompt

    # effective_prompt = clean_prompt with the persona + Hermes context baked
    # in. The direct/non-research paths (greeting, file query, research-off)
    # query providers without a planner, so they use this prepended form.
    hermes_ctx = ""
    effective_prompt = clean_prompt
    if system_prompt:
        effective_prompt = f"[System Identity: {system_prompt}]\n\n{effective_prompt}"

    if inject_context:
        hermes_ctx = build_hermes_context()
        if hermes_ctx:
            effective_prompt = f"[Hermes System Context:\n{hermes_ctx}]\n\n{effective_prompt}"
            last_state["logs"].append(f"Hermes context injected ({len(hermes_ctx)} chars)")

    last_state["bot"] = bot_cfg["name"]

    if not research_mode:
        from ..opencode_client import OpenCodeClient
        try:
            last_state["logs"].append(f"Starting task (Research Mode: OFF, Bot: {bot_cfg['name'].upper()}) for: '{prompt}'")
            await broadcast({"type": "state", "state": last_state})

            # Task Board active step
            now = asyncio.get_running_loop().time()
            last_state["steps"]["LOCAL_AGENT"] = {
                "status": "active",
                "emoji": "🤖",
                "message": f"querying agent {bot_cfg['name'].upper()}...",
                "duration": 0.0
            }
            last_state["step"] = "running"
            await broadcast({"type": "state", "state": last_state})

            local_prompt = effective_prompt
            if file_paths:
                attached = "\n".join(file_paths)
                local_prompt = f"{effective_prompt}\n\n[Attached files on disk:\n{attached}]"

            if bot_key == "openclaw":
                answer = await query_cerebras_direct(local_prompt)
            elif bot_key == "gateway":
                # GATEWAY === Hermes. Stream the REAL Hermes agent LIVE — its
                # reasoning, tool actions, and answer arrive token-by-token via
                # hermes_stream_runner and are broadcast as they happen. Bridge +
                # OpenClaw stay as companions on their existing backends below.
                last_state["logs"] = []          # clear the old fake log lines
                last_state["steps"]["LOCAL_AGENT"]["message"] = "Hermes is thinking…"
                await broadcast({"type": "state", "state": last_state})

                reasoning_buf = []   # streamed reasoning tokens
                answer_buf = []      # streamed answer tokens
                _loop = asyncio.get_running_loop()
                _last_state_bcast = 0.0
                STATE_THROTTLE = 0.15   # ≥150ms between panel updates (no strobe)
                has_error = False

                async def _maybe_bcast_state(force=False):
                    nonlocal _last_state_bcast
                    now_t = _loop.time()
                    if force or (now_t - _last_state_bcast) >= STATE_THROTTLE:
                        _last_state_bcast = now_t
                        await broadcast({"type": "state", "state": last_state})

                async for ev in stream_hermes(local_prompt, timeout=240):
                    kind = ev.get("ev")
                    if kind == "reasoning":
                        reasoning_buf.append(ev.get("text", ""))
                        last_state["logs"] = ["".join(reasoning_buf)]
                        await _maybe_bcast_state()           # throttled — no flash
                    elif kind == "thinking":
                        last_state["steps"]["LOCAL_AGENT"]["message"] = ev.get("text", "thinking…")[:80]
                        await _maybe_bcast_state()
                    elif kind == "tool_start":
                        last_state["logs"].append(f"→ {ev.get('name','tool')}({ev.get('args','')[:60]})")
                        await _maybe_bcast_state(force=True)  # actions: show immediately
                    elif kind == "tool_done":
                        last_state["logs"].append(f"✓ {ev.get('name','tool')}")
                        await _maybe_bcast_state(force=True)
                    elif kind == "pending_approval":
                        # Hermes wants the owner's go-ahead for a dangerous command.
                        # Surface it as an approval card. The card echoes session_key
                        # + decision back to POST /api/gateway/approval.
                        _cmd = ev.get("command", "")
                        _desc = ev.get("description", "dangerous command")
                        _always_scope = (
                            f"Always allow: {_desc} — applies to every matching command, "
                            "this run and all future runs (persisted)."
                        )
                        await broadcast({
                            "type": "approval_request",
                            "session_key": ev.get("session_key", ""),
                            "action": _cmd,
                            "target": "",
                            "reason": f"Hermes wants to run this to continue the task ({_desc}).",
                            "consequence": "Denying blocks this command; the run continues without it (or stops if it can't).",
                            "scope_note": _always_scope,
                            "choices": ev.get("choices", ["once", "session", "always", "deny"]),
                        })
                        last_state["logs"].append(f"⏸ awaiting approval: {_cmd[:60]}")
                        await _maybe_bcast_state(force=True)
                    elif kind == "answer_delta":
                        answer_buf.append(ev.get("text", ""))
                        await broadcast({"type": "answer_delta", "text": ev.get("text", ""),
                                         "bot": bot_cfg["name"]})
                    elif kind == "answer":
                        if not answer_buf:
                            answer_buf.append(ev.get("text", ""))
                    elif kind == "error":
                        has_error = True
                        last_state["logs"].append(f"error: {ev.get('text','')[:120]}")
                        await _maybe_bcast_state(force=True)
                answer = "".join(answer_buf).strip() or "(no answer)"
                # Mark complete + send ONE final 'answer' to finalize the streamed
                # card (freeze timer, collapse panel, persist). Then RETURN so we
                # do NOT fall through to the shared completion broadcast below —
                # that double-send was rendering the answer twice (duplicate card).
                last_state["steps"]["LOCAL_AGENT"]["status"] = "error" if has_error else "success"
                last_state["steps"]["LOCAL_AGENT"]["duration"] = round(
                    asyncio.get_running_loop().time() - now, 1)
                last_state["step"] = "error" if has_error else "complete"
                await broadcast({
                    "type": "answer",
                    "answer": answer,
                    "bot": bot_cfg["name"],
                    "files": extract_file_outputs(answer),
                    "state": last_state,
                })
                return answer
            else:
                client = OpenCodeClient.from_config(browser_mgr.config, model_name=model_name)
                messages = await client.complete(
                    local_prompt,
                    timeout=120,
                    poll_count=60,
                    poll_interval=2.0,
                )

                answer = ""
                for msg in messages:
                    info = msg.get("info", {})
                    if info.get("role") != "assistant":
                        continue
                    for part in msg.get("parts", []):
                        if part.get("type") == "text":
                            answer = part.get("text", "").strip()
                            break
                    if answer:
                        break

            if not answer:
                answer = "Agent returned an empty response."

            last_state["steps"]["LOCAL_AGENT"]["status"] = "success"
            last_state["steps"]["LOCAL_AGENT"]["duration"] = round(asyncio.get_running_loop().time() - now, 1)
            last_state["step"] = "complete"

            await broadcast({
                "type": "answer",
                "answer": answer,
                "bot": bot_cfg["name"],
                "files": extract_file_outputs(answer),
                "state": last_state
            })
            return answer
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception("Agent query failed")
            error_msg = f"Agent error: {e}"
            last_state["step"] = "error"
            last_state["logs"].append(error_msg)
            await broadcast({
                "type": "error",
                "message": error_msg,
                "state": last_state
            })
            return ""

    if file_paths:
        try:
            last_state["logs"].append(
                f"Starting task (Research Mode: ON, Bot: {bot_cfg['name'].upper()}, {len(file_paths)} attached file(s)) for: '{prompt}'"
            )
            await broadcast({"type": "state", "state": last_state})

            now = asyncio.get_running_loop().time()
            last_state["steps"]["FILE_QUERY"] = {
                "status": "active",
                "emoji": "📎",
                "message": "querying provider with attached files...",
                "duration": 0.0
            }
            last_state["step"] = "running"
            await broadcast({"type": "state", "state": last_state})

            if bot_key == "openclaw":
                answer = await query_cerebras_direct(f"{effective_prompt}\n\n[Attached files: {', '.join(file_paths)}]")
            else:
                await browser_mgr.start()
                provider = browser_mgr.select_best_provider()
                result = await browser_mgr.query(provider, effective_prompt, file_paths=file_paths)
                if not result.success:
                    raise RuntimeError(result.error or "Provider query failed")
                answer = result.response

            duration = round(asyncio.get_running_loop().time() - now, 1)
            last_state["steps"]["FILE_QUERY"]["status"] = "success"
            last_state["steps"]["FILE_QUERY"]["duration"] = duration
            last_state["step"] = "complete"
            await broadcast({
                "type": "answer",
                "answer": answer,
                "bot": bot_cfg["name"],
                "files": extract_file_outputs(answer, file_paths),
                "state": last_state
            })
            return answer
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception("File query failed")
            error_msg = f"File query error: {e}"
            last_state["step"] = "error"
            if "FILE_QUERY" in last_state["steps"]:
                last_state["steps"]["FILE_QUERY"]["status"] = "error"
            last_state["logs"].append(error_msg)
            await broadcast({
                "type": "error",
                "message": error_msg,
                "state": last_state
            })
            return ""

    # Pass persona + Hermes context to the runtime so it injects them ONLY into
    # downstream sub-queries (web-LLM calls + final synthesis) — keeping the
    # planner/search loop clean. The runtime itself runs on clean_prompt below.
    runtime = AgentRuntime(
        browser_mgr,
        model_name=model_name,
        research_mode=research_mode,
        system_prompt=system_prompt,
        hermes_ctx=hermes_ctx,
    )

    step_start_times = {}

    async def progress_callback(emoji: str, message: str, intent=None):
        if intent:
            intent_label = intent.value if hasattr(intent, "value") else str(intent).upper()
        else:
            intent_match = re.match(r"^([a-z_ ]+):", message.lower())
            intent_label = intent_match.group(1).upper() if intent_match else "REFLECT"
        if "switch" in message.lower() or "fail" in message.lower():
            intent_label = "SYSTEM"

        now = asyncio.get_running_loop().time()

        active_step = None
        for step_name, step_data in list(last_state["steps"].items()):
            if step_data.get("status") == "active":
                active_step = step_name
                break

        if active_step:
            prev_start = step_start_times.get(active_step, now)
            last_state["steps"][active_step]["status"] = "success"
            last_state["steps"][active_step]["duration"] = round(now - prev_start, 1)

        step_start_times[intent_label] = now
        last_state["steps"][intent_label] = {
            "status": "active",
            "emoji": emoji,
            "message": message,
            "duration": 0.0
        }

        log_line = f"{emoji} [{intent_label}] {message}"
        last_state["logs"].append(log_line)
        last_state["step"] = "running"
        last_state["bot"] = bot_cfg["name"]

        await broadcast({
            "type": "state",
            "state": last_state
        })

        # Auto-push a browser-automation frame when a browser-touching step runs,
        # so the Automation Viewer updates live without a manual capture.
        if intent_label in ("BROWSE", "CALL_PROVIDER"):
            try:
                await broadcast_browser_frame()
            except Exception:
                pass

    try:
        last_state["logs"].append(f"Starting task (Research Mode: {'ON' if research_mode else 'OFF'}, Bot: {bot_cfg['name'].upper()}) for: '{prompt}'")
        await broadcast({"type": "state", "state": last_state})

        answer = await runtime.run(clean_prompt, progress_callback=progress_callback)

        now = asyncio.get_running_loop().time()
        for step_name, step_data in list(last_state["steps"].items()):
            if step_data.get("status") == "active":
                prev_start = step_start_times.get(step_name, now)
                last_state["steps"][step_name]["status"] = "success"
                last_state["steps"][step_name]["duration"] = round(now - prev_start, 1)

        last_state["step"] = "complete"
        await broadcast({
            "type": "answer",
            "answer": answer,
            "bot": bot_cfg["name"],
            "files": extract_file_outputs(answer),
            "state": last_state
        })
        return answer
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.exception("AgentRuntime execution failed")
        error_msg = f"Crash: {e}"
        last_state["step"] = "error"
        last_state["logs"].append(error_msg)
        await broadcast({
            "type": "error",
            "message": error_msg,
            "state": last_state
        })
        return ""


async def run_agent_workflow(prompt: str, research_mode: bool = True,
                             context_prompt: str = None, file_paths: list = None,
                             inject_context: bool = True, bot: str = None):
    await run_single_bot_turn(prompt, research_mode, context_prompt, file_paths, inject_context, bot)


async def run_command_workflow(cmd_type: str, provider: str = None):
    global last_state, shared_browser_mgr

    last_state = {
        "step": "running",
        "steps": {
            "COMMAND": {
                "status": "active",
                "emoji": "⚙️",
                "message": f"Executing {cmd_type} command...",
                "duration": 0.0
            }
        },
        "logs": [f"Executing inline command: {cmd_type} (provider: {provider or 'auto'})"]
    }
    await broadcast({"type": "state", "state": last_state})

    now = asyncio.get_running_loop().time()
    try:
        if shared_browser_mgr is None:
            from ..browser_manager import BrowserManager
            shared_browser_mgr = BrowserManager()
        await shared_browser_mgr.start()  # no-op if already running

        # Validate against the live adapter registry, not a hardcoded list
        valid_providers = list(shared_browser_mgr.adapters.keys())
        provider_list = ", ".join(f"`{p}`" for p in valid_providers)

        if cmd_type == "login":
            if not provider or provider.lower() not in valid_providers:
                answer = f"❌ Please specify a valid provider: {provider_list} (e.g. `/login gemini`)."
            else:
                prov = provider.lower()
                last_state["logs"].append(
                    f"⏳ Launching manual login window for {prov.upper()}. "
                    "Log in on the host machine — you have 5 minutes..."
                )
                await broadcast({"type": "state", "state": last_state})

                success = await shared_browser_mgr.login(prov)
                # Task 7: feed the live auth result into the service registry so
                # the dashboard reflects the real session state.
                service_registry.set_provider_auth(prov, bool(success))
                if success:
                    answer = f"✅ Successfully logged in and updated session for **{prov.upper()}**!"
                else:
                    answer = f"❌ Login failed or timed out for **{prov.upper()}**."

        elif cmd_type == "verify":
            last_state["logs"].append("⏳ Checking browser session health...")
            await broadcast({"type": "state", "state": last_state})

            status = await shared_browser_mgr.verify_sessions()
            # Task 7: mirror every verified session's health into the registry
            # ("healthy" => authenticated). Covers all providers, not just the
            # queried one, so the dashboard updates in one pass.
            for _prov, _state in (status or {}).items():
                service_registry.set_provider_auth(_prov, _state == "healthy")
            if provider:
                prov = provider.lower()
                prov_status = status.get(prov, "unknown")
                answer = f"### Session status for **{prov.upper()}**:\n- **Status**: `{prov_status}`"
            else:
                lines = [f"- **{k.upper()}**: `{v}`" for k, v in status.items()]
                answer = "### Browser Session Health Status:\n" + "\n".join(lines)

        elif cmd_type == "invalidate":
            if not provider or provider.lower() not in valid_providers:
                answer = f"❌ Please specify a valid provider: {provider_list} (e.g. `/invalidate gemini`)."
            else:
                prov = provider.lower()
                await shared_browser_mgr.session_manager.invalidate(prov)
                # Task 7: an invalidated session is no longer authenticated.
                service_registry.set_provider_auth(prov, False)
                answer = f"✅ Session invalidated for **{prov.upper()}**."

        elif cmd_type == "new-chat":
            if not provider or provider.lower() not in valid_providers:
                provider = shared_browser_mgr.select_best_provider()

            if not provider:
                answer = "❌ No healthy browser provider available to start a new chat."
            else:
                prov = provider.lower()
                last_state["logs"].append(f"⏳ Starting fresh conversation for {prov.upper()}...")
                await broadcast({"type": "state", "state": last_state})

                result = await shared_browser_mgr.query(prov, "Hello", new_conversation=True)
                if result.success:
                    answer = f"✅ Started a fresh conversation for **{prov.upper()}**."
                else:
                    answer = f"❌ Failed to start new chat: {result.error}"
        else:
            answer = f"Unknown command type: {cmd_type}"

        last_state["steps"]["COMMAND"]["status"] = "success"
        last_state["steps"]["COMMAND"]["duration"] = round(asyncio.get_running_loop().time() - now, 1)
        last_state["step"] = "complete"
        await broadcast({
            "type": "answer",
            "answer": answer,
            "state": last_state
        })

    except asyncio.CancelledError:
        # Broadcast the cancelled state, then re-raise so the task is marked cancelled
        last_state["step"] = "cancelled"
        last_state["steps"]["COMMAND"]["status"] = "error"
        await broadcast({"type": "state", "state": last_state})
        raise
    except Exception as e:
        logger.exception(f"Command {cmd_type} execution failed")
        error_msg = f"Command error: {e}"
        last_state["step"] = "error"
        last_state["steps"]["COMMAND"]["status"] = "error"
        last_state["steps"]["COMMAND"]["duration"] = round(asyncio.get_running_loop().time() - now, 1)
        last_state["logs"].append(error_msg)
        await broadcast({
            "type": "error",
            "message": error_msg,
            "state": last_state
        })

async def run_skill_save_workflow(category: str, name: str, history: list):
    """/skill-save <category> <name>: distill the active conversation into a
    SKILL.md via the local OpenCode agent and write it into the shared catalog."""
    global last_state, shared_browser_mgr

    last_state = {
        "step": "running",
        "steps": {
            "SKILL_SAVE": {
                "status": "active",
                "emoji": "📚",
                "message": f"Distilling conversation into skill '{name or '?'}'...",
                "duration": 0.0
            }
        },
        "logs": [f"Executing inline command: skill-save (category: {category}, name: {name})"]
    }
    await broadcast({"type": "state", "state": last_state})

    now = asyncio.get_running_loop().time()
    try:
        category_clean = (category or "").strip().lower()
        name_clean = (name or "").strip().lower()

        if not SKILL_NAME_RE.match(category_clean) or not SKILL_NAME_RE.match(name_clean):
            answer = ("❌ Usage: `/skill-save <category> <name>` — lowercase letters, digits, "
                      "hyphens/underscores only (e.g. `/skill-save devops port-debugging`).")
        elif not history:
            answer = "❌ No conversation context to distill — run `/skill-save` inside a conversation with messages."
        else:
            # Containment: names are already charset-restricted, but verify anyway
            dest_dir = (SKILLS_DIR / category_clean / name_clean).resolve()
            if SKILLS_DIR.resolve() not in dest_dir.parents:
                raise PermissionError("Skill path escapes the skills directory")

            transcript = "\n\n".join(
                f"{'User' if m.get('sender') == 'user' else 'Assistant'}: {m.get('text', '')}"
                for m in history if m.get("text")
            )
            distill_prompt = (
                "Distill the following conversation into a reusable agent skill document.\n"
                "Output ONLY the raw contents of a SKILL.md file — no commentary, no code fences.\n"
                "It MUST start with YAML frontmatter delimited by --- lines containing exactly these keys:\n"
                f"name: {name_clean}\n"
                "description: \"<one concise sentence describing what the skill does>\"\n"
                "version: 1.0.0\n"
                "author: Hermes Agent\n"
                f"tags: [{category_clean}]\n"
                "After the frontmatter, write the skill body: purpose, step-by-step procedure, "
                "commands/snippets that worked, and pitfalls to avoid — distilled from what actually "
                "succeeded in the conversation, not a summary of the chat.\n\n"
                f"Conversation transcript:\n{transcript}"
            )

            from ..opencode_client import OpenCodeClient
            if shared_browser_mgr:
                browser_mgr = shared_browser_mgr
            else:
                from ..browser_manager import BrowserManager
                browser_mgr = BrowserManager()

            last_state["logs"].append("⏳ Asking the local agent to distill the conversation...")
            await broadcast({"type": "state", "state": last_state})

            client = OpenCodeClient.from_config(browser_mgr.config)
            messages = await client.complete(distill_prompt, timeout=90, poll_count=45, poll_interval=2.0)

            skill_md = ""
            for msg in messages:
                if msg.get("info", {}).get("role") != "assistant":
                    continue
                for part in msg.get("parts", []):
                    if part.get("type") == "text":
                        skill_md = part.get("text", "").strip()
                        break
                if skill_md:
                    break

            # Strip code fences if the model wrapped the document anyway
            if skill_md.startswith("```"):
                skill_md = re.sub(r"^```[a-zA-Z]*\r?\n", "", skill_md)
                skill_md = re.sub(r"\r?\n```\s*$", "", skill_md)
                skill_md = skill_md.strip()

            if not skill_md:
                answer = "❌ Local agent returned an empty skill document. Try again."
            else:
                if not skill_md.startswith("---"):
                    skill_md = (
                        f"---\nname: {name_clean}\n"
                        f"description: \"Distilled from a Web UI conversation\"\n"
                        f"version: 1.0.0\nauthor: Hermes Agent\ntags: [{category_clean}]\n---\n\n"
                    ) + skill_md
                dest_dir.mkdir(parents=True, exist_ok=True)
                if not skill_md.endswith("\n"):
                    skill_md += "\n"
                atomic_write_text(dest_dir / "SKILL.md", skill_md)
                _SKILLS_CACHE["data"] = None  # next /api/skills scan picks up the new skill
                write_bus_message(
                    "webui", "gateway", status="done",
                    task=f"skill-save {category_clean}/{name_clean}",
                    output=f"New skill written to skills/{category_clean}/{name_clean}/SKILL.md",
                )
                rel = f"{category_clean}/{name_clean}/SKILL.md"
                answer = (
                    f"✅ Skill saved to `skills/{rel}` — all three bots share this catalog and will "
                    f"pick it up automatically.\n\nPreview:\n```markdown\n{skill_md[:600]}\n```"
                )

        last_state["steps"]["SKILL_SAVE"]["status"] = "success"
        last_state["steps"]["SKILL_SAVE"]["duration"] = round(asyncio.get_running_loop().time() - now, 1)
        last_state["step"] = "complete"
        await broadcast({"type": "answer", "answer": answer, "state": last_state})

    except asyncio.CancelledError:
        last_state["step"] = "cancelled"
        last_state["steps"]["SKILL_SAVE"]["status"] = "error"
        await broadcast({"type": "state", "state": last_state})
        raise
    except Exception as e:
        logger.exception("skill-save failed")
        error_msg = f"Skill save error: {e}"
        last_state["step"] = "error"
        last_state["steps"]["SKILL_SAVE"]["status"] = "error"
        last_state["steps"]["SKILL_SAVE"]["duration"] = round(asyncio.get_running_loop().time() - now, 1)
        last_state["logs"].append(error_msg)
        await broadcast({"type": "error", "message": error_msg, "state": last_state})

# ---------------------------------------------------------------------------
# Main startup orchestration
# ---------------------------------------------------------------------------

async def start_webui_server(browser_mgr_instance=None):
    """Main Web UI entry point to be queued into the asyncio loop."""
    global shared_browser_mgr
    shared_browser_mgr = browser_mgr_instance
    logger.info("Initializing Web UI server...")
    if WEBUI_PIN:
        logger.info("PIN authentication ENABLED (WEBUI_PIN is set)")
    else:
        logger.warning("PIN authentication DISABLED — set WEBUI_PIN before exposing to the internet")

    # 1. Start HTTP Server thread
    http_thread = threading.Thread(target=run_http_server, daemon=True)
    http_thread.start()

    # 2. Start the live bot-console tailer (streams bot log lines over WS).
    console_task = asyncio.create_task(bot_console_tail_loop())

    # 2b. Start the agent-event tailer (streams Hermes execution events for the
    #     watch panel: sessions, turns, api/tool calls, sub-agents).
    agent_events_task = asyncio.create_task(agent_events_tail_loop())

    # 3. Start WebSocket Server
    try:
        async with websockets.serve(ws_handler, "0.0.0.0", WS_PORT):
            logger.info(f"Web UI WebSocket Server running on ws://0.0.0.0:{WS_PORT}")
            # Keep running
            await asyncio.Future()
    finally:
        console_task.cancel()
        agent_events_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await console_task
        with contextlib.suppress(asyncio.CancelledError):
            await agent_events_task
        with contextlib.suppress(Exception):
            await screencast_manager.stop()
