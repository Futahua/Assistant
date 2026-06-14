"""Drive a few web_do() runs to generate Task-8 pain-point telemetry.

Runs standalone against the live OCServer (:4099) with an ISOLATED browser
profile (temp dir + its own debug port) so it never touches OpenClaw's session.
Telemetry is forced on; results land in downloads/agent_telemetry.jsonl.
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

# Make stdout tolerate emoji on the Windows console (cp1252 chokes otherwise).
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# Load the bridge's .env so OpenCode auth (OPENCODE_SERVER_PASSWORD) and the
# agent's OpenCode settings are present -- otherwise Path C returns HTTP 401 and
# the agent falls through to the (expired) browser LLM, producing only failure
# data instead of the real reasoning-latency we want to measure.
try:
    from dotenv import load_dotenv
    _bridge_env = Path(__file__).resolve().parents[1] / "discord-bridge" / ".env"
    if _bridge_env.exists():
        load_dotenv(_bridge_env, override=False)
except Exception:
    pass

# Force telemetry + isolate the browser profile BEFORE importing the agent/config.
os.environ["AGENT_TELEMETRY"] = "1"
_iso = Path(tempfile.gettempdir()) / "webdo_tel_profiles"
os.environ["BROWSER_PROFILES_DIR"] = str(_iso)
os.environ.setdefault("BROWSER_AGENT_MAX_STEPS", "12")
os.environ.setdefault("BROWSER_AGENT_TIME_BUDGET", "150")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # .../discord

from browser_automation.config import BrowserConfig
from browser_automation.browser_manager import BrowserManager
from browser_automation.agent_controller import web_do

# A spread: a simple lookup, a multi-step search, and a vaguer one that tends to
# wander -- so the telemetry covers fast, medium, and struggling runs.
OBJECTIVES = [
    "Go to example.com and tell me the exact heading text on the page.",
    "Search the web for the current population of Iceland and report the number with its source.",
    "Find the price of the cheapest new Raspberry Pi 5 (8GB) and where it's sold.",
]


async def _progress(msg: str) -> None:
    # Keep console quiet but show step ticks.
    line = msg.splitlines()[0]
    if "Step" in line or "Plan" in line or "complete" in line.lower() or "BLOCK" in line:
        print("   ", line[:90])


async def main() -> None:
    cfg = BrowserConfig.load_from_env()
    cfg.ensure_dirs()
    mgr = BrowserManager(cfg)
    print("Starting isolated BrowserManager (profile:", cfg.profiles_dir, ")...")
    await mgr.start()
    try:
        for i, obj in enumerate(OBJECTIVES, 1):
            print(f"\n=== RUN {i}/{len(OBJECTIVES)}: {obj[:70]} ===")
            try:
                result = await web_do(obj, mgr, progress_cb=_progress)
                print("   ->", (result or "").splitlines()[0][:90])
            except Exception as e:
                print("   RUN ERROR:", e)
    finally:
        try:
            await mgr.stop()
        except Exception:
            pass
        print("\nDone. Telemetry at downloads/agent_telemetry.jsonl")


if __name__ == "__main__":
    asyncio.run(main())
