"""Abstract base class for chat-UI adapters.

Each AI provider (ChatGPT, Claude, Gemini, etc.) gets a concrete subclass
that knows how to interact with its web interface.  The base class provides
shared utilities for selector fallback, error screenshots, and default
implementations for rate-limit / error detection.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.async_api import ElementHandle, Page

    from config import BrowserConfig

logger = logging.getLogger(__name__)


class ChatAdapter(ABC):
    """Base contract that every provider adapter must implement.

    Attributes:
        provider: Short identifier such as ``'chatgpt'``, ``'claude'``,
            or ``'gemini'``.
        url: The landing / conversation URL for this provider.
        config: Shared :class:`BrowserConfig` instance.
    """

    provider: str
    url: str

    def __init__(self, provider: str, url: str, config: BrowserConfig) -> None:
        self.provider = provider
        self.url = url
        self.config = config

    # ------------------------------------------------------------------
    # Abstract interface — subclasses MUST implement these
    # ------------------------------------------------------------------

    @abstractmethod
    async def is_authenticated(self, page: Page) -> bool:
        """Return ``True`` if the page shows a logged-in session."""

    @abstractmethod
    async def send_prompt(self, page: Page, prompt: str) -> None:
        """Type and submit *prompt* to the chat interface."""

    @abstractmethod
    async def wait_for_response(
        self,
        page: Page,
        timeout: float = 120.0,
    ) -> str:
        """Block until the assistant finishes responding, then return
        the response text.

        Args:
            page: The active Playwright page.
            timeout: Maximum seconds to wait.

        Returns:
            The full text of the assistant's response.

        Raises:
            TimeoutError: If no response appears within *timeout*.
        """

    @abstractmethod
    def get_selectors(self) -> dict[str, list[str]]:
        """Return a mapping of logical element names to a prioritised list
        of CSS / text selectors.

        Example return value::

            {
                "prompt_textarea": ["textarea#prompt", "div[contenteditable]"],
                "send_button":     ["button[data-testid='send']", "button:has-text('Send')"],
                "response_block":  ["div.response", "div[data-message-author='assistant']"],
            }
        """

    # ------------------------------------------------------------------
    # Default implementations — override in subclasses when needed
    # ------------------------------------------------------------------

    async def detect_rate_limit(self, page: Page) -> str | None:
        """Scan the page for a rate-limit banner or message.

        Returns:
            A human-readable description of the rate limit if detected,
            or ``None`` if the page looks normal.
        """
        rate_limit_indicators = [
            "text=rate limit",
            "text=too many requests",
            "text=try again later",
            "text=usage limit",
            "text=slow down",
            "text=you've reached",
            "text=limit reached",
        ]
        for selector in rate_limit_indicators:
            try:
                element = await page.query_selector(selector)
                if element and await element.is_visible():
                    text = (await element.text_content() or "").strip()
                    logger.warning(
                        "[%s] Rate-limit indicator found: %s", self.provider, text,
                    )
                    return text or "Rate limit detected"
            except Exception:  # noqa: BLE001
                continue
        return None

    async def detect_error(self, page: Page) -> str | None:
        """Scan the page for a generic error banner.

        Returns:
            Error description if found, otherwise ``None``.
        """
        error_indicators = [
            "text=something went wrong",
            "text=an error occurred",
            "text=network error",
            "text=unable to",
            "text=please try again",
            "text=server error",
        ]
        for selector in error_indicators:
            try:
                element = await page.query_selector(selector)
                if element and await element.is_visible():
                    text = (await element.text_content() or "").strip()
                    logger.warning(
                        "[%s] Error indicator found: %s", self.provider, text,
                    )
                    return text or "Unknown error detected"
            except Exception:  # noqa: BLE001
                continue
        return None

    async def new_conversation(self, page: Page) -> None:
        """Start a fresh conversation in the chat UI.

        The default implementation simply navigates to :attr:`url`.
        Subclasses may click a "new chat" button instead.
        """
        logger.info("[%s] Starting new conversation via navigation", self.provider)
        await page.goto(self.url, wait_until="domcontentloaded")

    # ------------------------------------------------------------------
    # Shared utilities
    # ------------------------------------------------------------------

    async def _try_selectors(
        self,
        page: Page,
        selectors: list[str],
        timeout: float = 5000,
    ) -> ElementHandle | None:
        """Try each *selector* in order and return the first visible match.

        Args:
            page: The Playwright page to query.
            selectors: Ordered list of CSS / text selectors.
            timeout: Per-selector timeout in **milliseconds**.

        Returns:
            The first :class:`ElementHandle` found, or ``None`` if every
            selector times out.
        """
        for selector in selectors:
            try:
                handle = await page.wait_for_selector(
                    selector,
                    timeout=timeout,
                    state="visible",
                )
                if handle is not None:
                    logger.debug(
                        "[%s] Selector matched: %s", self.provider, selector,
                    )
                    return handle
            except Exception:  # noqa: BLE001
                logger.debug(
                    "[%s] Selector missed: %s", self.provider, selector,
                )
                continue
        return None

    async def _safe_screenshot(
        self,
        page: Page,
        name: str,
    ) -> Path | None:
        """Capture a screenshot and save it under ``screenshots_dir``.

        Args:
            page: The Playwright page to screenshot.
            name: A short descriptive name (without extension).

        Returns:
            The :class:`Path` to the saved PNG, or ``None`` if the
            screenshot could not be taken.
        """
        if not self.config.screenshot_on_error:
            return None

        self.config.ensure_dirs()
        timestamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
        filename = f"{self.provider}_{name}_{timestamp}.png"
        filepath = self.config.screenshots_dir / filename

        try:
            await page.screenshot(path=str(filepath), full_page=True)
            logger.info("Screenshot saved: %s", filepath)
            return filepath
        except Exception:
            logger.exception("Failed to save screenshot to %s", filepath)
            return None
