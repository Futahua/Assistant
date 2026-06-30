"""ChatGPT web-UI adapter for browser-based interaction.

Drives https://chatgpt.com through Playwright, translating the
abstract ``ChatAdapter`` interface into concrete CSS-selector look-ups,
human-like input, and streaming-aware response extraction.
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


class ChatGPTAdapter(ChatAdapter):
    """Adapter for interacting with the ChatGPT web interface."""

    provider: str = "chatgpt"
    url: str = "https://chatgpt.com"

    # ------------------------------------------------------------------
    # Selectors
    # ------------------------------------------------------------------

    def get_selectors(self) -> dict[str, list[str]]:
        """Return CSS selectors grouped by UI element.

        Each key maps to a list of candidate selectors tried in order so
        that the adapter stays resilient against markup changes.
        """
        return {
            "input": [
                "#prompt-textarea",
                '[data-testid="chat-input"]',
                "textarea[placeholder]",
                'div[contenteditable="true"][data-placeholder]',
            ],
            "send_button": [
                '[data-testid="send-button"]',
                'button[aria-label="Send prompt"]',
                "button svg polygon",
                "form button:last-child",
            ],
            "response_container": [
                '[data-message-author-role="assistant"]',
                ".agent-turn .markdown",
                '[data-testid*="conversation-turn"] .markdown',
                ".group\\/conversation-turn .markdown",
            ],
            "streaming_indicator": [
                '[data-testid="stop-button"]',
                'button[aria-label="Stop generating"]',
                ".result-streaming",
            ],
            "new_chat": [
                'a[href="/"]',
                '[data-testid="new-chat-button"]',
                "nav a:first-child",
            ],
            "login_indicator": [
                '[data-testid="login-button"]',
                'button:has-text("Log in")',
                ".login-page",
                '[action*="/auth/login"]',
            ],
            "rate_limit": [
                ".rate-limit",
                '[class*="rate-limit"]',
                "div:has-text(\"You've reached the limit\")",
                'div:has-text("Too many requests")',
            ],
            "avatar": [
                '[data-testid="profile-button"]',
                'img[alt*="User"]',
                "button:has(img[referrerpolicy])",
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
        """Try each selector for *key* and return the first matching locator.

        Returns ``None`` when nothing matches within *timeout* ms.
        """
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
            except Exception:  # noqa: BLE001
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
        """Check whether the user is logged in.

        Looks for the chat input *or* the user avatar while confirming
        that no login-page indicators are present.
        """
        if "auth/login" in page.url or "/login" in page.url or "signin" in page.url:
            logger.debug("is_authenticated: URL indicates login screen: %s", page.url)
            return False

        logger.info("Checking authentication status …")
        try:
            has_input = await self._has_any_selector(page, "input", timeout=0)
            has_avatar = await self._has_any_selector(page, "avatar", timeout=0)
            has_login = await self._has_any_selector(
                page, "login_indicator", timeout=0
            )

            authenticated = (has_input or has_avatar) and not has_login
            logger.info(
                "Authentication check: input=%s, avatar=%s, login_indicator=%s → %s",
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
        """Type *prompt* into the chat input and submit it.

        Falls back to pressing ``Enter`` when the send button cannot be
        located.
        """
        logger.info("Sending prompt (%d chars) with %d file uploads …", len(prompt), len(file_paths) if file_paths else 0)

        # 1. Wait for the input field
        input_el = await self._try_selectors(page, "input", timeout=10_000)
        if input_el is None:
            raise RuntimeError("Could not locate the ChatGPT input field")

        # 2. Stage files if provided
        if file_paths:
            logger.info("Uploading %d files to ChatGPT: %s", len(file_paths), file_paths)
            try:
                file_input = page.locator("input#upload-files")
                await file_input.wait_for(state="attached", timeout=5000)
                await file_input.set_input_files(file_paths)
                logger.info("Files staged, waiting for ChatGPT to process uploads...")
                # Give ChatGPT 2.5 seconds to process and render files in the input box
                await asyncio.sleep(2.5)
            except Exception as e:
                logger.exception("Failed to upload files to ChatGPT: %s", e)

        # 3. Focus the input
        try:
            await human_click(page, input_el)
        except Exception:
            logger.warning("human_click on input failed; falling back to .click()")
            await input_el.click()

        await random_pause(300, 600)

        # 4. Type the prompt with human-like cadence
        try:
            await human_type(page, prompt)
        except Exception:
            logger.warning("human_type failed; falling back to page.keyboard.type()")
            await page.keyboard.type(prompt, delay=35)

        await random_pause(200, 400)

        # 5. Click the send button (or press Enter)
        send_btn = await self._try_selectors(page, "send_button", timeout=1000)
        if send_btn is not None:
            try:
                # Wait for send button to be enabled if files are uploading/uploaded
                await send_btn.wait_for(state="visible", timeout=2000)
                await human_click(page, send_btn)
                logger.debug("Clicked the send button")
            except Exception:
                logger.warning("Could not click send button; pressing Enter instead")
                await page.keyboard.press("Enter")
        else:
            logger.debug("Send button not found; pressing Enter")
            await page.keyboard.press("Enter")

        # 6. Let the send register
        await asyncio.sleep(0.5)
        logger.info("Prompt sent")

    # ------------------------------------------------------------------
    # Response extraction
    # ------------------------------------------------------------------

    async def wait_for_response(
        self,
        page: Page,
        timeout: float = 120.0,
    ) -> str:
        """Wait for the model's response to finish streaming, then return it.

        Polls every 200 ms for the streaming indicator to disappear.  If
        *timeout* seconds elapse before streaming finishes, whatever
        partial text is available is returned with a timeout notice
        appended.
        """
        logger.info("Waiting for response (timeout=%.1fs) …", timeout)
        deadline = time.monotonic() + timeout

        # Give the UI a moment to begin streaming
        await asyncio.sleep(1.0)

        response_selectors = self.get_selectors()["response_container"]

        while time.monotonic() < deadline:
            # Check whether the model is still streaming
            still_streaming = await self._has_any_selector(
                page, "streaming_indicator", timeout=0
            )

            if not still_streaming:
                # Streaming finished — grab the last response container
                text = await self._extract_last_response(page, response_selectors)
                if text:
                    logger.info(
                        "Response received (%d chars)",
                        len(text),
                    )
                    return text.strip()

                # The indicator disappeared but no text yet — keep trying
                # briefly in case the DOM is still updating.
                logger.debug("Streaming indicator gone but no text yet; retrying …")

            await asyncio.sleep(0.2)

        # Timed out — return whatever partial text exists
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
        """Return the markdown representation of the last assistant response element."""
        for selector in selectors:
            text = await self._extract_markdown(page, selector)
            if text:
                return text
        return None

    # ------------------------------------------------------------------
    # Rate-limit detection
    # ------------------------------------------------------------------

    async def detect_rate_limit(self, page: Page) -> str | None:
        """Return rate-limit message text if a rate-limit banner is visible."""
        logger.debug("Checking for rate-limit indicators …")
        el = await self._try_selectors(page, "rate_limit", timeout=1_500)
        if el is not None:
            try:
                text = await el.inner_text(timeout=2_000)
                logger.warning("Rate limit detected: %s", text.strip())
                return text.strip() or "Rate limit detected"
            except Exception:
                logger.warning("Rate-limit element found but text extraction failed")
                return "Rate limit detected"
        return None

    # ------------------------------------------------------------------
    # Error detection
    # ------------------------------------------------------------------

    async def detect_error(self, page: Page) -> str | None:
        """Return an error description if the page shows an error state.

        Checks for common ChatGPT error banners, network errors, and the
        generic "Something went wrong" message.
        """
        logger.debug("Checking for error indicators …")

        error_selectors: list[str] = [
            'div:has-text("Something went wrong")',
            'div:has-text("There was an error generating a response")',
            'div:has-text("Network error")',
            '[class*="error-message"]',
            '[data-testid="error-message"]',
            ".text-red-500",
            'div[role="alert"]',
        ]

        for selector in error_selectors:
            try:
                locator = page.locator(selector).first
                await locator.wait_for(timeout=1_000, state="visible")
                text = await locator.inner_text(timeout=2_000)
                if text and text.strip():
                    logger.warning("Error detected on page: %s", text.strip())
                    return text.strip()
            except Exception:  # noqa: BLE001
                continue

        return None

    # ------------------------------------------------------------------
    # New conversation
    # ------------------------------------------------------------------

    async def new_conversation(self, page: Page) -> None:
        """Start a fresh conversation by clicking the new-chat button."""
        logger.info("Starting new conversation …")

        new_chat_btn = await self._try_selectors(page, "new_chat", timeout=5_000)
        if new_chat_btn is None:
            raise RuntimeError("Could not locate the new-chat button")

        try:
            await human_click(page, new_chat_btn)
        except Exception:
            logger.warning("human_click failed on new-chat; falling back to .click()")
            await new_chat_btn.click()

        # Wait for the input field to reappear, signalling the new chat is ready
        input_el = await self._try_selectors(page, "input", timeout=10_000)
        if input_el is None:
            logger.warning("Input field did not reappear after starting new chat")
        else:
            logger.info("New conversation ready")

    async def extract_history(self, page: Page) -> list[dict]:
        """Extract the full conversation history from ChatGPT."""
        logger.info("Extracting conversation history from ChatGPT...")
        locator = page.locator('[data-message-author-role]')
        count = await locator.count()
        history = []
        for i in range(count):
            el = locator.nth(i)
            role = await el.get_attribute("data-message-author-role")
            content = await self._extract_markdown(page, '[data-message-author-role]', target_index=i)
            if role and content:
                history.append({
                    "role": "user" if role == "user" else "assistant",
                    "content": content.strip()
                })
        return history

