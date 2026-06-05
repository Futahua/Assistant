"""
state_manager.py — Hardened shared turn-state for the 3-bot Discord network.

Improvements over the original (informed by cross-model audit from 8 LLMs):
  - Atomic writes via tempfile.mkstemp() + os.fsync() + os.replace()
  - Retry with exponential backoff + jitter on both reads and writes
  - 3-minute inactivity timeout: stale turns auto-expire
  - Compiled regex mention parsing with first-mention-wins ordering
  - Self-mention guard: bots cannot lock themselves in a solo loop
  - Hop counter: force-resets to 'user' after MAX_BOT_HOPS consecutive bot handoffs
  - State validation: rejects unknown active_turn values
  - Structured logging via Python logging module
  - JSON corruption auto-repair
"""

import json
import logging
import os
import random
import re
import tempfile
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

# ── Logging ──────────────────────────────────────────────────────────────────

_log_dir = Path(__file__).resolve().parent
_log_file = _log_dir / "state_manager.log"

log = logging.getLogger("state_manager")
if not log.handlers:
    log.setLevel(logging.DEBUG)
    _fmt = logging.Formatter("%(asctime)s [%(name)s] %(levelname)s — %(message)s")
    _sh = logging.StreamHandler()
    _sh.setLevel(logging.INFO)
    _sh.setFormatter(_fmt)
    log.addHandler(_sh)
    try:
        _fh = RotatingFileHandler(str(_log_file), maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        _fh.setLevel(logging.DEBUG)
        _fh.setFormatter(_fmt)
        log.addHandler(_fh)
    except Exception:
        pass  # Non-fatal if log file can't be created

# ── Configuration ────────────────────────────────────────────────────────────

STATE_FILE = Path(__file__).resolve().parent / "network_state.json"

# Bot Discord IDs
IM_MINKOOK_ID = 1497085263288074350   # Gateway Bot
ROKET_ID      = 1511680739559739392   # Bridge Bot
OPENCLAW_ID   = 1512128614777360454   # OpenClaw Bot

# Turn management
TURN_TIMEOUT_SECONDS = 180  # Auto-expire stale turn after 3 minutes
MAX_BOT_HOPS = 4            # Force-reset to 'user' after N consecutive bot handoffs

# IO resilience
_MAX_RETRIES = 5
_RETRY_BASE_DELAY = 0.02   # 20ms initial delay

# Valid turn states (for schema validation)
_VALID_TURNS = {"user", "gateway", "bridge", "openclaw"}

# Bot ID → name mapping
_ID_TO_BOT = {
    str(IM_MINKOOK_ID): "gateway",
    str(ROKET_ID):      "bridge",
    str(OPENCLAW_ID):   "openclaw",
}

# Bot name → ID mapping (reverse)
_BOT_TO_ID = {v: k for k, v in _ID_TO_BOT.items()}

# Compiled regex: matches <@ID> and <@!ID> (nickname variant), captures the numeric ID
_MENTION_RE = re.compile(r"<@!?(\d+)>")


# ── Internal Helpers ─────────────────────────────────────────────────────────

def _default_state():
    """Return a safe default state dict."""
    return {
        "active_turn": "user",
        "requester": "user",
        "last_updated": time.time(),
        "hop_count": 0,
    }


def _atomic_write(data: dict) -> None:
    """Write JSON to disk atomically via temp file + os.replace().

    1. Write to a temp file in the same directory (same filesystem).
    2. os.fsync() to flush to disk.
    3. os.replace() to atomically swap the file.
    """
    json_bytes = json.dumps(data, indent=2).encode("utf-8")
    fd, tmp_path = tempfile.mkstemp(dir=STATE_FILE.parent, suffix=".tmp", prefix="state_")
    try:
        os.write(fd, json_bytes)
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        os.replace(tmp_path, STATE_FILE)
    except Exception:
        try:
            os.remove(tmp_path)
        except Exception:
            pass
        raise


# ── Public API ───────────────────────────────────────────────────────────────

def get_state() -> dict:
    """Read the current network state with retry and validation.

    On transient PermissionError (Windows sharing violation), retries with
    exponential backoff + jitter. On JSON corruption, auto-repairs the file.
    """
    if not STATE_FILE.exists():
        return _default_state()

    for attempt in range(_MAX_RETRIES):
        try:
            raw = STATE_FILE.read_text(encoding="utf-8")
            state = json.loads(raw)

            # Schema validation: reject unknown active_turn values
            if state.get("active_turn") not in _VALID_TURNS:
                log.error("Invalid active_turn '%s' in state file — resetting", state.get("active_turn"))
                repaired = _default_state()
                try:
                    _atomic_write(repaired)
                except Exception:
                    pass
                return repaired

            # Backfill hop_count for backward compatibility
            state.setdefault("hop_count", 0)
            return state

        except (PermissionError, OSError) as exc:
            delay = _RETRY_BASE_DELAY * (2 ** attempt) + random.uniform(0, 0.01)
            log.debug("Read attempt %d failed (%s) — retrying in %.3fs", attempt + 1, exc, delay)
            time.sleep(delay)

        except (json.JSONDecodeError, ValueError) as exc:
            # File is corrupted — auto-repair
            log.warning("State file corrupted (%s) — auto-repairing", exc)
            repaired = _default_state()
            try:
                _atomic_write(repaired)
            except Exception as write_err:
                log.error("Could not repair state file: %s", write_err)
            return repaired

    log.warning("Could not read state after %d retries — returning default", _MAX_RETRIES)
    return _default_state()


def set_state(active_turn: str, requester: str, hop_increment: bool = False) -> None:
    """Write a new state atomically with retry.

    Args:
        active_turn: The bot name or 'user' that should hold the floor.
        requester: Who requested this transition.
        hop_increment: If True, increment the hop counter (bot-to-bot handoff).
    """
    if active_turn not in _VALID_TURNS:
        log.error("set_state() called with invalid turn: '%s' — ignoring", active_turn)
        return

    # Read current hop_count to preserve/increment it
    current_state = get_state()
    current_hops = current_state.get("hop_count", 0)

    data = {
        "active_turn": active_turn,
        "requester": requester,
        "last_updated": time.time(),
        "hop_count": (current_hops + 1) if hop_increment else (0 if active_turn == "user" else current_hops),
    }

    for attempt in range(_MAX_RETRIES):
        try:
            _atomic_write(data)
            log.debug("State → '%s' (by '%s', hops=%d)", active_turn, requester, data["hop_count"])
            return
        except PermissionError:
            if attempt == _MAX_RETRIES - 1:
                log.critical("CRITICAL — state write failed after %d retries", _MAX_RETRIES)
                return
            delay = _RETRY_BASE_DELAY * (2 ** attempt) + random.uniform(0, 0.01)
            time.sleep(delay)
        except Exception as exc:
            log.critical("CRITICAL — unexpected state write failure: %s", exc)
            return


def check_turn(bot_name: str) -> bool:
    """Check if a bot is allowed to act.

    Returns True if:
    - active_turn is 'user' (any bot may respond to user messages), OR
    - active_turn matches bot_name, OR
    - the turn has expired (stale for > TURN_TIMEOUT_SECONDS), OR
    - the hop counter has exceeded MAX_BOT_HOPS (loop breaker).
    """
    state = get_state()
    active = state.get("active_turn", "user")
    last_updated = state.get("last_updated", 0.0)
    hops = state.get("hop_count", 0)

    # Auto-expire stale turns (handles bot crashes, rate limits, disconnects)
    if active != "user" and (time.time() - last_updated) > TURN_TIMEOUT_SECONDS:
        log.warning("Turn '%s' expired (age=%.0fs) — auto-resetting to 'user'",
                     active, time.time() - last_updated)
        set_state("user", "timeout")
        return True

    # Loop breaker: force-reset after too many consecutive bot-to-bot handoffs
    if hops >= MAX_BOT_HOPS:
        log.warning("Max bot hops (%d) reached — forcing turn to 'user'", MAX_BOT_HOPS)
        set_state("user", "loop_break")
        return True

    return active == "user" or active == bot_name


def transition_by_response(response_text: str, sender_name: str) -> None:
    """Parse response text for bot mentions and transition the turn.

    Uses compiled regex to extract all <@ID> and <@!ID> mentions.
    The FIRST mentioned bot in text order wins (deterministic).
    Self-mentions are skipped to prevent solo loops.
    Falls back to 'user' if no bot is mentioned.
    """
    if not response_text:
        set_state("user", sender_name)
        return

    # Find all mention IDs in order of appearance
    ids_found = _MENTION_RE.findall(response_text)

    for uid_str in ids_found:
        if uid_str in _ID_TO_BOT:
            target_bot = _ID_TO_BOT[uid_str]

            # Self-mention guard: skip if the bot is mentioning itself
            if target_bot == sender_name:
                log.debug("Skipping self-mention by '%s'", sender_name)
                continue

            set_state(target_bot, sender_name, hop_increment=True)
            return

    # No bot mentions found → return floor to user
    set_state("user", sender_name)
