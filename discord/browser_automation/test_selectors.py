import asyncio
import sys
from pathlib import Path
from playwright.async_api import async_playwright

_SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.append(str(_SCRIPT_DIR.parent))

from browser_automation.config import BrowserConfig
from browser_automation.claude_adapter import ClaudeAdapter

async def main():
    cfg = BrowserConfig.load_from_env()
    
    from browser_automation.stealth import STEALTH_ARGS, apply_stealth
    playwright_instance = await async_playwright().start()
    browser_instance = await playwright_instance.chromium.launch(
        headless=False,
        args=list(STEALTH_ARGS)
    )
    page = await browser_instance.new_page()
    await apply_stealth(page)
    
    print("Navigating to https://claude.ai/ ...")
    await page.goto("https://claude.ai/", wait_until="domcontentloaded")
    print("Sleeping 15 seconds to let Cloudflare/redirection resolve...")
    await asyncio.sleep(15)
    
    print(f"Current URL: {page.url}")
    
    print("\n--- Visible Buttons ---")
    buttons = await page.locator("button").all()
    for btn in buttons:
        if await btn.is_visible():
            text = (await btn.inner_text()).strip()
            print(f"Button: text='{text}', HTML: {await btn.evaluate('el => el.outerHTML.substring(0, 200)')}")
            
    print("\n--- Visible Links ---")
    links = await page.locator("a").all()
    for link in links:
        if await link.is_visible():
            text = (await link.inner_text()).strip()
            href = await link.get_attribute("href")
            print(f"Link: text='{text}', href='{href}'")
            
    print("\n--- Visible Inputs & Textareas ---")
    inputs = await page.locator("input, textarea, [contenteditable]").all()
    for inp in inputs:
        if await inp.is_visible():
            tag = await inp.evaluate("el => el.tagName.toLowerCase()")
            ce = await inp.get_attribute("contenteditable")
            ph = await inp.get_attribute("placeholder")
            cls = await inp.get_attribute("class") or ""
            print(f"Input: tag='{tag}', contenteditable='{ce}', placeholder='{ph}', classes='{cls}', HTML: {await inp.evaluate('el => el.outerHTML.substring(0, 200)')}")
            
    await browser_instance.close()
    await playwright_instance.stop()

if __name__ == '__main__':
    asyncio.run(main())
