"""DeepSeek web UI adapter for browser automation.

Drives https://chat.deepseek.com through Playwright, handling reasoning mode (DeepThink),
streaming responses, and rate-limit / error detection.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

from .base_adapter import ChatAdapter
from .stealth import human_click, human_type, random_pause

if TYPE_CHECKING:
    from playwright.async_api import Page

logger = logging.getLogger(__name__)


class DeepSeekAdapter(ChatAdapter):
    """Adapter for interacting with DeepSeek's web interface."""

    provider: str = "deepseek"
    url: str = "https://chat.deepseek.com/"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)

    # ------------------------------------------------------------------
    # Selectors
    # ------------------------------------------------------------------

    def get_selectors(self) -> dict[str, list[str]]:
        """Return CSS / Playwright selectors for DeepSeek elements."""
        return {
            "input": [
                "textarea#chat-input",
                "textarea[placeholder*='Ask me anything']",
                "textarea[placeholder*='Send a message']",
                "textarea",
            ],
            "send_button": [
                "div#chat-input-send-button",
                "button[class*='send']",
                "div[class*='send-button']",
                "div[class*='submit']",
                "button[type='submit']",
            ],
            "response_container": [
                ".ds-markdown",
                "div[class*='markdown']",
                ".ds-markdown--block",
                "div.leading-relaxed",
            ],
            "streaming_indicator": [
                "div.ds-icon-stop",
                "div[class*='stop']",
                "button[class*='stop']",
                "svg[class*='stop']",
            ],
            "new_chat": [
                "div[class*='new-chat']",
                "button:has-text('New Chat')",
                "a[href='/']",
            ],
            "login_indicator": [
                "button:has-text('Log in')",
                "a[href*='sign_in']",
                "input[placeholder*='Phone']",
                "input[placeholder*='email']",
                "button:has-text('Sign in')",
            ],
            "avatar": [
                "div[class*='avatar']",
                ".ds-avatar",
                "div[class*='user-menu']",
                "img[src*='avatar']",
            ],
            "rate_limit": [
                "div:has-text('rate limit')",
                "div:has-text('too many requests')",
                "div:has-text('try again later')",
            ],
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    async def _try_selectors(
        self,
        page: Page,
        key: str,
        *,
        timeout: float = 3_000,
        state: str = "visible",
    ):
        """Try each selector for *key* and return the first matching locator."""
        selectors = self.get_selectors().get(key, [])
        for selector in selectors:
            try:
                locator = page.locator(selector).first
                if timeout == 0:
                    if await locator.is_visible():
                        logger.debug("Matched selector for '%s' (immediate): %s", key, selector)
                        return locator
                else:
                    await locator.wait_for(timeout=timeout, state=state)
                    logger.debug("Matched selector for '%s': %s", key, selector)
                    return locator
            except Exception:
                continue
        logger.debug("No selector matched for '%s'", key)
        return None

    async def _has_any_selector(
        self,
        page: Page,
        key: str,
        *,
        timeout: float = 1_500,
    ) -> bool:
        """Return ``True`` if *any* selector for *key* is visible."""
        return await self._try_selectors(page, key, timeout=timeout) is not None

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    async def is_authenticated(self, page: Page) -> bool:
        """Return ``True`` if logged into DeepSeek."""
        if "sign_in" in page.url or "login" in page.url:
            logger.debug("is_authenticated: URL indicates login screen: %s", page.url)
            return False

        try:
            has_input = await self._has_any_selector(page, "input", timeout=0)
            has_avatar = await self._has_any_selector(page, "avatar", timeout=0)
            has_login = await self._has_any_selector(page, "login_indicator", timeout=0)

            authenticated = (has_input or has_avatar) and not has_login
            logger.info(
                "[%s] Auth check: input=%s, avatar=%s, login_indicator=%s → %s",
                self.provider,
                has_input,
                has_avatar,
                has_login,
                "authenticated" if authenticated else "not authenticated",
            )
            return authenticated
        except Exception:
            logger.exception("Error during authentication check")
            return False

    # ------------------------------------------------------------------
    # Sending prompts
    # ------------------------------------------------------------------

    async def send_prompt(
        self,
        page: Page,
        prompt: str,
        file_paths: list[str] | None = None,
    ) -> None:
        """Type prompt and submit to DeepSeek, ensuring DeepThink/R1 mode is active."""
        logger.info("Sending prompt to DeepSeek (%d chars) ...", len(prompt))

        # 1. Wait for input field
        input_el = await self._try_selectors(page, "input", timeout=10_000)
        if input_el is None:
            raise RuntimeError("Could not locate the DeepSeek input field")

        # 2. Stage files if provided
        if file_paths:
            logger.info("Uploading files to DeepSeek: %s", file_paths)
            try:
                file_input = page.locator('input[type="file"]').first
                if await file_input.count() > 0:
                    await file_input.set_input_files(file_paths)
                    logger.info("Files staged, waiting for upload to complete...")
                    await asyncio.sleep(2.5)
                else:
                    logger.warning("No file input found on DeepSeek page")
            except Exception as e:
                logger.exception("Failed to upload files to DeepSeek: %s", e)

        # 3. Always enable "expert mode" (DeepThink / R1 reasoning model)
        await self._ensure_deepthink_enabled(page)

        # 4. Focus the input
        try:
            await human_click(page, input_el)
        except Exception:
            await input_el.click()

        await random_pause(300, 600)

        # 5. Type the prompt
        try:
            await human_type(page, prompt)
        except Exception:
            await page.keyboard.type(prompt, delay=35)

        await random_pause(200, 400)

        # 6. Click send
        send_btn = await self._try_selectors(page, "send_button", timeout=1000)
        if send_btn is not None:
            try:
                await send_btn.wait_for(state="visible", timeout=2000)
                await human_click(page, send_btn)
                logger.debug("Clicked the send button")
            except Exception:
                logger.warning("Could not click send button; pressing Enter instead")
                await page.keyboard.press("Enter")
        else:
            logger.debug("Send button not found; pressing Enter")
            await page.keyboard.press("Enter")

        # Let the send register
        await asyncio.sleep(1.0)
        logger.info("Prompt sent to DeepSeek")

    async def _ensure_deepthink_enabled(self, page: Page) -> None:
        """Find the DeepThink toggle button and click it if not already active."""
        logger.info("Checking if DeepThink toggle is enabled...")
        btn = None
        selectors = [
            "button:has-text('DeepThink')",
            "div:has-text('DeepThink')",
            "span:has-text('DeepThink')",
            "button:has-text('DeepThink (r1)')",
            "div:has-text('DeepThink (r1)')",
            "span:has-text('DeepThink (r1)')",
        ]
        
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=1000):
                    btn = loc
                    # Check if we should use the parent button if this is a div/span
                    role = await loc.get_attribute("role")
                    if role != "button":
                        parent_btn = page.locator(f"button:has({sel})").first
                        if await parent_btn.is_visible(timeout=500):
                            btn = parent_btn
                    break
            except Exception:
                continue

        if btn is None:
            try:
                btn = page.get_by_role("button", name="DeepThink").first
                if not await btn.is_visible(timeout=1000):
                    btn = None
            except Exception:
                btn = None

        if btn is not None:
            try:
                classes = await btn.get_attribute("class") or ""
                aria_checked = await btn.get_attribute("aria-checked")
                aria_pressed = await btn.get_attribute("aria-pressed")
                
                is_active = (
                    "active" in classes.lower() or 
                    "checked" in classes.lower() or 
                    "selected" in classes.lower() or
                    "primary" in classes.lower() or
                    aria_checked == "true" or
                    aria_pressed == "true"
                )
                
                if not is_active:
                    logger.info("DeepThink toggle is not active. Clicking to enable...")
                    await btn.click()
                    await asyncio.sleep(0.5)
                else:
                    logger.info("DeepThink toggle is already active.")
            except Exception as e:
                logger.warning("Error interacting with DeepThink button: %s", e)
        else:
            logger.warning("Could not find DeepThink button on the page.")

    # ------------------------------------------------------------------
    # Response waiting & extraction
    # ------------------------------------------------------------------

    async def wait_for_response(
        self,
        page: Page,
        timeout: float = 120.0,
    ) -> str:
        """Wait for DeepSeek response to finish streaming and return it."""
        logger.info("Waiting for DeepSeek response (timeout=%.1fs) ...", timeout)
        deadline = time.monotonic() + timeout

        # Give the UI a moment to start streaming
        await asyncio.sleep(2.0)

        response_selectors = self.get_selectors()["response_container"]
        last_text = ""
        stable_count = 0

        while time.monotonic() < deadline:
            still_streaming = await self._has_any_selector(page, "streaming_indicator", timeout=0)
            
            # Extract the current text from the last response
            text = await self._extract_last_response(page, response_selectors) or ""
            
            if still_streaming:
                stable_count = 0
            else:
                # If streaming indicator is gone, check if text has stabilized
                if text == last_text and len(text) > 0:
                    stable_count += 1
                    # If text stays identical for 3 ticks (600ms), we are done
                    if stable_count >= 3:
                        logger.info("Response received (%d chars)", len(text))
                        return text.strip()
                else:
                    stable_count = 0
            
            last_text = text
            await asyncio.sleep(0.2)

        logger.warning("Response timed out after %.1fs", timeout)
        partial = await self._extract_last_response(page, response_selectors)
        if partial:
            return f"{partial.strip()}\n\n(response incomplete — timed out)"
        return ""

    async def _extract_last_response(
        self,
        page: Page,
        selectors: list[str],
    ) -> str | None:
        """Return the markdown representation of the last response element."""
        for selector in selectors:
            text = await self._extract_markdown(page, selector)
            if text:
                return text
        return None

    # ------------------------------------------------------------------
    # History extraction
    # ------------------------------------------------------------------

    async def extract_history(self, page: Page) -> list[dict]:
        """Extract the full conversation history from DeepSeek."""
        logger.info("Extracting conversation history from DeepSeek...")
        
        js_code = """
        () => {
            function deepQueryAll(root, s) {
                const results = [];
                root.querySelectorAll(s).forEach(el => results.push(el));
                root.querySelectorAll('*').forEach(h => {
                    if (h.shadowRoot) results.push(...deepQueryAll(h.shadowRoot, s));
                });
                return results;
            }
            
            const userSelectors = ['.ds-user-message', '[class*="user-message"]', '.chat-turn-user'];
            const assistantSelectors = ['.ds-markdown', '[class*="ds-markdown"]'];
            
            const items = [];
            
            userSelectors.forEach(sel => {
                const els = deepQueryAll(document, sel);
                els.forEach((el, idx) => {
                    items.push({ type: 'user', element: el, testIndex: idx });
                });
            });
            
            assistantSelectors.forEach(sel => {
                const els = deepQueryAll(document, sel);
                els.forEach((el, idx) => {
                    items.push({ type: 'assistant', element: el, testIndex: idx });
                });
            });
            
            items.sort((a, b) => {
                const pos = a.element.compareDocumentPosition(b.element);
                if (pos & Node.DOCUMENT_POSITION_FOLLOWING) return -1;
                if (pos & Node.DOCUMENT_POSITION_PRECEDING) return 1;
                return 0;
            });
            
            const seen = new Set();
            const uniqueItems = [];
            
            items.forEach(item => {
                if (!seen.has(item.element)) {
                    seen.add(item.element);
                    uniqueItems.push(item);
                }
            });
            
            let assistantCount = 0;
            const result = [];
            
            uniqueItems.forEach(item => {
                if (item.type === 'user') {
                    result.push({
                        role: 'user',
                        text: item.element.textContent
                    });
                } else {
                    result.push({
                        role: 'assistant',
                        index: assistantCount
                    });
                    assistantCount++;
                }
            });
            
            return result;
        }
        """
        try:
            items = await page.evaluate(js_code)
            history = []
            for item in items:
                if item["role"] == "user":
                    text = item["text"] or ""
                    history.append({"role": "user", "content": text.strip()})
                else:
                    content = await self._extract_markdown(
                        page, 
                        '.ds-markdown, [class*="ds-markdown"]', 
                        target_index=item["index"]
                    )
                    if content:
                        history.append({"role": "assistant", "content": content.strip()})
            return history
        except Exception as e:
            logger.warning("Failed to extract DeepSeek history: %s", e)
            return []

    # ------------------------------------------------------------------
    # New conversation
    # ------------------------------------------------------------------

    async def new_conversation(self, page: Page) -> None:
        """Start a fresh conversation by navigating to the base URL."""
        logger.info("Starting new conversation on DeepSeek...")
        try:
            await page.goto(self.url, wait_until="domcontentloaded")
            await random_pause(page, 500, 1200)
            logger.info("new_conversation: navigated to %s", self.url)
        except Exception:
            logger.exception("new_conversation: failed to start new conversation")
            raise
