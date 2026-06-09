"""Claude web UI adapter for browser automation.

Drives https://claude.ai through Playwright, handling the ProseMirror
contenteditable editor, streaming responses, artifact panels, and
rate-limit / error detection.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from .base_adapter import ChatAdapter
from .stealth import human_click, human_type, random_pause

if TYPE_CHECKING:
    from playwright.async_api import Page

logger = logging.getLogger(__name__)


class ClaudeAdapter(ChatAdapter):
    """Adapter for interacting with Claude's web interface."""

    provider: str = "claude"
    url: str = "https://claude.ai/new"

    # ------------------------------------------------------------------
    # Selectors
    # ------------------------------------------------------------------

    def get_selectors(self) -> dict[str, list[str]]:
        """Return CSS / Playwright selectors for every interactive element.

        Each key maps to a prioritised list of selectors – the first one
        that matches on the live page wins.
        """
        return {
            "input": [
                'div[contenteditable="true"].ProseMirror',
                '[contenteditable="true"][data-placeholder]',
                "div.ProseMirror",
                "fieldset [contenteditable]",
            ],
            "send_button": [
                'button[aria-label="Send message" i]',
                'button[aria-label="Send Message" i]',
                'button[aria-label*="Send" i]',
                'button[type="submit"]',
                "fieldset button:last-of-type",
            ],
            "response_container": [
                ".font-claude-response",
                ".font-claude-message",
                "[data-is-streaming]",
                ".contents .grid-cols-1 > div:last-child",
                'div[class*="claude"] .prose',
            ],
            "streaming_indicator": [
                '[data-is-streaming="true"]',
                'button[aria-label="Stop Response"]',
                ".animate-pulse",
                'div[class*="streaming"]',
            ],
            "new_chat": [
                'a[href="/new"]',
                'button:has-text("New chat")',
                'a:has-text("New chat")',
                'nav a[href="/new"]',
            ],
            "login_indicator": [
                'button:has-text("Sign in")',
                '[href*="/login"]',
                ".login",
                'button:has-text("Log in")',
                'input[id="email"]',
                'input[placeholder*="email"]',
                'button:has-text("Continue")',
                'button:has-text("Try Claude")',
            ],
            "rate_limit": [
                'div:has-text("usage limit")',
                'div:has-text("rate limit")',
                ".rate-limit-banner",
                'div:has-text("too many messages")',
            ],
            "avatar": [
                'button:has(img[src*="avatar"])',
                ".user-avatar",
                'button[aria-label*="menu"]',
            ],
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    async def _find_first(self, page: Page, selectors: list[str], *, timeout: float = 3000) -> object | None:
        """Return the first visible element matching any selector in *selectors*.

        Returns ``None`` when nothing matches within *timeout* ms.
        """
        for selector in selectors:
            try:
                handle = page.locator(selector).first
                if await handle.is_visible(timeout=timeout):
                    return handle
            except Exception:  # noqa: BLE001
                continue
        return None

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    async def is_authenticated(self, page: Page) -> bool:
        """Return ``True`` when the ProseMirror editor is visible and no login buttons are present."""
        if "login" in page.url or "signin" in page.url:
            logger.debug("is_authenticated: URL indicates login screen: %s", page.url)
            return False

        selectors = self.get_selectors()
        try:
            editor = await self._find_first(page, selectors["input"], timeout=5000)
            if editor is None:
                logger.debug("is_authenticated: ProseMirror editor not found")
                return False

            login_btn = await self._find_first(page, selectors["login_indicator"], timeout=1500)
            if login_btn is not None:
                logger.debug("is_authenticated: login button detected")
                return False

            logger.info("is_authenticated: user appears to be logged in")
            return True
        except Exception:
            logger.exception("is_authenticated: unexpected error")
            return False

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._last_container_count = 0

    async def _count_response_containers(self, page: Page) -> int:
        """Count the current response containers on the page."""
        selectors = self.get_selectors()["response_container"]
        for sel in selectors:
            try:
                count = await page.locator(sel).count()
                if count > 0:
                    return count
            except Exception:
                continue
        return 0

    # ------------------------------------------------------------------
    # Sending a prompt
    # ------------------------------------------------------------------

    async def send_prompt(
        self,
        page: Page,
        prompt: str,
        file_paths: list[str] | None = None,
    ) -> None:
        """Type *prompt* and optional *file_paths* into Claude's ProseMirror editor and submit it.

        ProseMirror uses a ``contenteditable`` div – ``page.fill()`` does
        **not** trigger the framework's internal event listeners, so we
        drive the keyboard directly.
        """
        selectors = self.get_selectors()

        try:
            # 1. Locate the contenteditable div
            editor = await self._find_first(page, selectors["input"], timeout=10_000)
            if editor is None:
                raise RuntimeError("Could not locate the ProseMirror input element")

            # 2. Stage files if provided
            if file_paths:
                logger.info("Uploading %d files to Claude: %s", len(file_paths), file_paths)
                try:
                    file_input = page.locator('input[data-testid="file-upload"]').first
                    await file_input.wait_for(state="attached", timeout=5000)
                    await file_input.set_input_files(file_paths)
                    logger.info("Files staged, waiting for Claude to process uploads...")
                    # Give Claude 2.5 seconds to process and render files in the input box
                    await asyncio.sleep(2.5)
                except Exception as e:
                    logger.exception("Failed to upload files to Claude: %s", e)

            # 3. Focus the editor
            await human_click(page, editor)
            logger.debug("send_prompt: editor focused")

            # 4. Clear any pre-existing content
            await page.keyboard.press("Control+A")
            await page.keyboard.press("Backspace")
            await random_pause(page, 100, 250)
            logger.debug("send_prompt: editor cleared")

            # 5. Type the prompt with human-like delays
            await human_type(page, prompt)
            logger.debug("send_prompt: prompt typed (%d chars)", len(prompt))

            # 6. Brief pause before sending
            await asyncio.sleep(0.3)

            # Close any open autocompletes or popovers by pressing Escape
            await page.keyboard.press("Escape")
            await asyncio.sleep(0.2)

            # Record container count before sending prompt (to wait for it to increase in wait_for_response)
            self._last_container_count = await self._count_response_containers(page)
            logger.info("Claude container count before prompt: %d", self._last_container_count)

            # 7. Click the send button (fall back to Enter)
            send_btn = await self._find_first(page, selectors["send_button"], timeout=3000)
            if send_btn is not None:
                await human_click(page, send_btn)
                logger.debug("send_prompt: send button clicked")
            else:
                await page.keyboard.press("Enter")
                logger.debug("send_prompt: send via Enter key")

            # 8. Short wait to let the request fire
            await asyncio.sleep(0.5)

        except Exception:
            logger.exception("send_prompt: failed to send prompt")
            raise

    # ------------------------------------------------------------------
    # Reading the response
    # ------------------------------------------------------------------

    async def wait_for_response(self, page: Page, timeout: float = 120.0) -> str:
        """Wait for Claude to finish streaming and return the full response text.

        1. Wait for a new response container to appear (count increases).
        2. Poll every 200 ms until streaming stops.
        3. Extract text from the last Claude response container.
        4. If an artifact panel is open, append its content.
        5. On timeout, return whatever partial text is available.
        """
        selectors = self.get_selectors()
        combined_wait = ",".join(
            selectors["response_container"] + selectors["streaming_indicator"]
        )

        try:
            # --- step 1: wait for the container count to increase ---
            expected_count = self._last_container_count + 1
            logger.info("Waiting for response container count to exceed %d...", expected_count - 1)

            container_appeared = False
            for _ in range(50):  # 50 * 200ms = 10s
                current_count = await self._count_response_containers(page)
                if current_count >= expected_count:
                    container_appeared = True
                    logger.debug("New response container detected (count: %d)", current_count)
                    break
                await asyncio.sleep(0.2)

            if not container_appeared:
                logger.warning("No new response container appeared within 10s, checking for generic containers...")
                try:
                    await page.wait_for_selector(combined_wait, timeout=5000)
                    logger.debug("wait_for_response: response region detected via wait_for_selector")
                except Exception:
                    logger.warning("wait_for_response: no response container appeared within 5 s fallback")

            # --- step 2: poll until streaming finishes ---
            elapsed = 0.0
            poll_interval = 0.2  # seconds

            while elapsed < timeout:
                still_streaming = False
                for sel in selectors["streaming_indicator"]:
                    try:
                        loc = page.locator(sel).first
                        if await loc.is_visible():
                            still_streaming = True
                            break
                    except Exception:  # noqa: BLE001
                        continue

                if not still_streaming:
                    logger.debug("wait_for_response: streaming finished after %.1f s", elapsed)
                    break

                await asyncio.sleep(poll_interval)
                elapsed += poll_interval
            else:
                logger.warning("wait_for_response: timed out after %.1f s", timeout)

            # Small settling delay
            await asyncio.sleep(0.3)

            # --- step 3: extract text from the last response container ---
            response_text = ""
            for sel in selectors["response_container"]:
                response_text = await self._extract_markdown(page, sel)
                if response_text:
                    logger.debug(
                        "wait_for_response: captured %d chars from selector %r",
                        len(response_text),
                        sel,
                    )
                    break

            # --- step 4: append artifact content if present ---
            artifact_text = await self._extract_artifact(page)
            if artifact_text:
                response_text = f"{response_text}\n\n---\n[Artifact]\n{artifact_text}"
                logger.debug("wait_for_response: appended artifact (%d chars)", len(artifact_text))

            # --- step 5: handle timeout partial text ---
            if elapsed >= timeout and response_text:
                response_text += "\n\n[⚠ Response may be incomplete – timed out]"

            return response_text

        except Exception:
            logger.exception("wait_for_response: unexpected error")
            raise

    async def _extract_artifact(self, page: Page) -> str:
        """Try to read text from an open artifact / code panel.

        Returns an empty string when no artifact is detected.
        """
        artifact_selectors = [
            '[data-testid="artifact-panel"]',
            ".artifact-content",
            'div[class*="artifact"] pre',
            'div[class*="artifact"] code',
        ]
        for sel in artifact_selectors:
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=1000):
                    text = (await loc.inner_text()).strip()
                    if text:
                        return text
            except Exception:  # noqa: BLE001
                continue
        return ""

    # ------------------------------------------------------------------
    # Rate-limit & error detection
    # ------------------------------------------------------------------

    async def detect_rate_limit(self, page: Page) -> str | None:
        """Return the rate-limit message text, or ``None`` if no limit is active."""
        selectors = self.get_selectors()
        try:
            for sel in selectors["rate_limit"]:
                try:
                    loc = page.locator(sel).first
                    if await loc.is_visible(timeout=1500):
                        msg = (await loc.inner_text()).strip()
                        logger.warning("detect_rate_limit: rate limit detected – %s", msg)
                        return msg
                except Exception:  # noqa: BLE001
                    continue
        except Exception:
            logger.exception("detect_rate_limit: unexpected error")
        return None

    async def detect_error(self, page: Page) -> str | None:
        """Detect generic error states (network issues, server errors, etc.)."""
        error_selectors = [
            'div:has-text("Something went wrong")',
            'div:has-text("network error")',
            'div:has-text("overloaded")',
            'div[role="alert"]',
            ".error-message",
            'div:has-text("try again")',
        ]
        try:
            for sel in error_selectors:
                try:
                    loc = page.locator(sel).first
                    if await loc.is_visible(timeout=1500):
                        msg = (await loc.inner_text()).strip()
                        logger.warning("detect_error: error state detected – %s", msg)
                        return msg
                except Exception:  # noqa: BLE001
                    continue
        except Exception:
            logger.exception("detect_error: unexpected error")
        return None

    # ------------------------------------------------------------------
    # New conversation
    # ------------------------------------------------------------------

    async def new_conversation(self, page: Page) -> None:
        """Start a fresh conversation by navigating directly to ``/new``.

        Direct navigation is more reliable than hunting for a UI button
        that may be hidden or absent.
        """
        try:
            await page.goto("https://claude.ai/new", wait_until="domcontentloaded")
            await random_pause(page, 500, 1200)
            logger.info("new_conversation: navigated to https://claude.ai/new")
        except Exception:
            logger.exception("new_conversation: failed to start a new conversation")
            raise

    async def extract_history(self, page: Page) -> list[dict]:
        """Extract the full conversation history from Claude."""
        logger.info("Extracting conversation history from Claude...")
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
            
            const userSelectors = ['.font-user-message', '[data-testid="user-message"]'];
            const assistantSelectors = ['.font-claude-response', '.font-claude-message', 'div[class*="claude"] .prose'];
            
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
                        '.font-claude-response, .font-claude-message, div[class*="claude"] .prose', 
                        target_index=item["index"]
                    )
                    if content:
                        history.append({"role": "assistant", "content": content.strip()})
            return history
        except Exception as e:
            logger.warning("Failed to extract Claude history: %s", e)
            return []


