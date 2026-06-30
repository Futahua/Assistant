"""Standalone script to run headful manual login flow for browser automation providers."""

import asyncio
import sys
from pathlib import Path

# Add paths
_SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.append(str(_SCRIPT_DIR.parent))  # Add discord directory

import logging
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s [%(levelname)s] %(name)s - %(message)s',
    stream=sys.stdout
)

from browser_automation.browser_manager import BrowserManager
from browser_automation.config import BrowserConfig
from browser_automation.stealth import STEALTH_ARGS
from playwright.async_api import async_playwright

async def main():
    if len(sys.argv) < 2:
        print("Usage: python run_login.py <provider>")
        print("Providers: chatgpt, claude, gemini, deepseek")
        sys.exit(1)
        
    provider = sys.argv[1].lower().strip()
    if provider not in ["chatgpt", "claude", "gemini", "deepseek"]:
        print(f"Error: Invalid provider '{provider}'. Choose chatgpt, claude, gemini, or deepseek.")
        sys.exit(1)
        
    cfg = BrowserConfig.load_from_env()
    cfg.headless = False  # Force headful mode
    cfg.ensure_dirs()
    
    mgr = BrowserManager(cfg)
    
    print(f"Starting headful browser process for {provider.upper()}...")
    playwright_instance = await async_playwright().start()
    browser_instance = await playwright_instance.chromium.launch(
        headless=False,
        slow_mo=cfg.slow_mo,
        args=list(STEALTH_ARGS),
    )
    
    print(f"Browser launched. Opening login page for {provider.upper()}...")
    print("Please log in manually. The script will detect your login and close automatically.")
    
    adapter = mgr.adapters[provider]
    success = await mgr.session_manager.launch_login(browser_instance, provider, adapter)
    
    if success:
        print(f"\n[SUCCESS] Logged in and saved session state for {provider.upper()}!")
    else:
        print(f"\n[FAILED] Login failed or timed out for {provider.upper()}.")
        
    await browser_instance.close()
    await playwright_instance.stop()

if __name__ == '__main__':
    asyncio.run(main())
