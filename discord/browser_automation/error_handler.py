"""Error classification, custom exceptions, and rate limit tracking for browser automation."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.async_api import Page

logger = logging.getLogger(__name__)


class BrowserAutomationError(Exception):
    """Base exception for all browser automation errors."""


class SessionExpiredError(BrowserAutomationError):
    """Raised when the session is expired or not authenticated."""


class RateLimitError(BrowserAutomationError):
    """Raised when a rate limit is detected."""


class CaptchaDetectedError(BrowserAutomationError):
    """Raised when a CAPTCHA or Cloudflare challenge is encountered."""


class SelectorNotFoundError(BrowserAutomationError):
    """Raised when expected page elements cannot be found."""


class BrowserCrashError(BrowserAutomationError):
    """Raised when the browser crashes or disconnects."""


class RateLimitTracker:
    """Tracks provider cooldowns and rate limit state."""

    def __init__(self) -> None:
        self.cooldowns: dict[str, float] = {}  # provider -> timestamp when cooldown ends

    def set_cooldown(self, provider: str, duration_seconds: float) -> None:
        """Mark a provider as rate-limited/cooldown for a specific duration."""
        until = time.time() + duration_seconds
        self.cooldowns[provider] = until
        logger.warning(
            "[%s] Rate limit cooldown set for %.1f seconds (ends at %f)",
            provider,
            duration_seconds,
            until,
        )

    def is_rate_limited(self, provider: str) -> bool:
        """Return True if the provider is currently in cooldown."""
        until = self.cooldowns.get(provider, 0.0)
        return time.time() < until

    def get_remaining(self, provider: str) -> float:
        """Return remaining cooldown seconds, or 0.0 if not rate limited."""
        until = self.cooldowns.get(provider, 0.0)
        remaining = until - time.time()
        return max(0.0, remaining)

    def clear_cooldown(self, provider: str) -> None:
        """Clear the cooldown for a provider."""
        if provider in self.cooldowns:
            del self.cooldowns[provider]
            logger.info("[%s] Cooldown cleared", provider)

    def get_status(self) -> dict[str, dict[str, float | bool]]:
        """Return a status dictionary for all providers."""
        status = {}
        for provider in ["gemini", "chatgpt", "claude"]:
            remaining = self.get_remaining(provider)
            status[provider] = {
                "rate_limited": remaining > 0,
                "remaining_seconds": remaining,
            }
        return status


class ErrorClassifier:
    """Scans pages to classify automation errors into specific exceptions."""

    def __init__(self) -> None:
        pass

    @staticmethod
    async def classify(page: Page, base_error: Exception, provider: str) -> BrowserAutomationError:
        """Classify the error based on the current page DOM state.

        Args:
            page: The Playwright page instance.
            base_error: The original exception caught.
            provider: The provider name ('chatgpt', 'claude', 'gemini').

        Returns:
            A subclass of :class:`BrowserAutomationError`.
        """
        try:
            url = page.url
            title = await page.title()
            logger.debug("[%s] Classifying error on %s (Title: %s)", provider, url, title)

            # 1. Check for Cloudflare / Captcha challenges
            # Look for common Cloudflare wrappers or CAPTCHA text
            cf_selectors = [
                "#challenge-running",
                "#challenge-stage",
                "iframe[src*='challenges.cloudflare.com']",
                "text=Verify you are human",
                "text=Checking if the site connection is secure",
                "text=Attention Required! | Cloudflare",
            ]
            for sel in cf_selectors:
                try:
                    if await page.locator(sel).count() > 0:
                        logger.warning("[%s] Cloudflare or CAPTCHA detected via: %s", provider, sel)
                        return CaptchaDetectedError(f"[{provider}] CAPTCHA or Cloudflare challenge detected.")
                except Exception:
                    continue

            # 2. Check for login requirements (session expired)
            # Use basic login checks if page url redirected to signin/login
            if "login" in url or "signin" in url or "auth" in url or "accounts.google.com" in url:
                return SessionExpiredError(f"[{provider}] Redirected to login page: {url}")

            # 3. Check for specific provider rate limits
            if provider == "chatgpt":
                # ChatGPT specific check
                limit_indicators = ["You've reached our limit", "Too many requests", "Please try again later"]
                for ind in limit_indicators:
                    if ind.lower() in (await page.content()).lower():
                        return RateLimitError(f"[{provider}] Rate limit encountered: {ind}")

            elif provider == "claude":
                # Claude specific check
                limit_indicators = ["usage limit", "too many messages", "try again after"]
                for ind in limit_indicators:
                    if ind.lower() in (await page.content()).lower():
                        return RateLimitError(f"[{provider}] Rate limit encountered: {ind}")

            elif provider == "gemini":
                # Gemini specific check
                limit_indicators = ["try again later", "quota exceeded", "rate limit"]
                for ind in limit_indicators:
                    if ind.lower() in (await page.content()).lower():
                        return RateLimitError(f"[{provider}] Rate limit encountered: {ind}")

        except Exception as e:
            logger.error("[%s] Error while classifying page state: %s", provider, e)

        # Fallback classifications based on exception type/message
        err_msg = str(base_error).lower()
        if "timeout" in err_msg:
            return SelectorNotFoundError(f"[{provider}] Operation timed out. Expected element not found: {base_error}")
        if "crash" in err_msg or "closed" in err_msg or "detached" in err_msg:
            return BrowserCrashError(f"[{provider}] Browser connection lost: {base_error}")

        return BrowserAutomationError(f"[{provider}] Unclassified error: {base_error}")
