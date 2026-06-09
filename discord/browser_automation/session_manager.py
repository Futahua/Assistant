"""Session persistence and verification layer for browser automation."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.async_api import Browser, BrowserContext, Page
    from .base_adapter import ChatAdapter
    from .config import BrowserConfig

logger = logging.getLogger(__name__)


class SessionManager:
    """Manages cookies, localStorage snapshots, and manual login flows."""

    def __init__(self, config: BrowserConfig) -> None:
        self.config = config
        self.health_file = config.sessions_dir.parent / "session_health.json"
        self.config.ensure_dirs()

    async def get_context(self, browser: Browser, provider: str) -> BrowserContext:
        """Create a new BrowserContext for a provider, loading saved session state if it exists.

        Also uses provider-specific profile directory if one exists.
        """
        session_file = self.config.sessions_dir / f"{provider}.json"
        storage_state = None
        if session_file.exists():
            try:
                # Validate JSON before loading it
                with open(session_file, "r", encoding="utf-8") as f:
                    json.load(f)
                storage_state = str(session_file)
                logger.info("[%s] Found saved session state: %s", provider, session_file)
            except Exception as e:
                logger.error("[%s] Saved session state JSON is invalid: %s. Ignoring.", provider, e)
                try:
                    session_file.unlink()
                except Exception:
                    pass

        # We create a new context with custom viewport, user-agent, and state
        user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        context = await browser.new_context(
            storage_state=storage_state,
            user_agent=user_agent,
        )
        return context

    async def verify_session(self, page: Page, adapter: ChatAdapter) -> bool:
        """Navigate to the adapter's URL and check if the session is currently authenticated."""
        provider = adapter.provider
        logger.info("[%s] Verifying session health on %s ...", provider, adapter.url)
        try:
            # Avoid redundant navigation if already on the correct host and authenticated
            from urllib.parse import urlparse
            current_host = urlparse(page.url).netloc
            target_host = urlparse(adapter.url).netloc

            needs_navigation = True
            if page.url != "about:blank" and current_host == target_host:
                authenticated = await adapter.is_authenticated(page)
                if authenticated:
                    needs_navigation = False
                    logger.info("[%s] Already on domain and authenticated. Skipping verification navigation.", provider)

            if needs_navigation:
                # Navigate to the adapter URL
                await page.goto(adapter.url, wait_until="domcontentloaded", timeout=30_000)
                await asyncio.sleep(3.0)  # Wait for scripts to execute and auth state to resolve

            # Detect rate limits first
            rate_limit = await adapter.detect_rate_limit(page)
            if rate_limit:
                logger.warning("[%s] Session health verification blocked by rate limit: %s", provider, rate_limit)
                self._update_health(provider, "rate_limited")
                return False

            # Check if authenticated
            authenticated = await adapter.is_authenticated(page)
            status = "healthy" if authenticated else "expired"
            self._update_health(provider, status)

            if authenticated:
                logger.info("[%s] Session verified as HEALTHY", provider)
                # Export the current state to refresh tokens/cookies
                await self.export_session(page.context, provider)
            else:
                logger.warning("[%s] Session verified as EXPIRED / UNAUTHENTICATED", provider)

            return authenticated
        except Exception as e:
            logger.exception("[%s] Exception while verifying session health: %s", provider, e)
            self._update_health(provider, "error")
            return False

    async def launch_login(self, browser: Browser, provider: str, adapter: ChatAdapter) -> bool:
        """Open a visible browser window to let the user log in manually.

        Blocks up to 5 minutes, polling for successful authentication.
        """
        logger.warning("[%s] Launching manual login window ...", provider)

        # Create a completely clean context (no storage state) so user can see clean login page
        user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        context = await browser.new_context(
            user_agent=user_agent,
        )
        page = await context.new_page()
        await page.bring_to_front()

        try:
            await page.goto(adapter.url, wait_until="domcontentloaded", timeout=60_000)
            logger.info("[%s] Please log in manually in the browser window now.", provider)

            # Wait 5 seconds for initial redirects (e.g. /new -> /login) to settle
            await asyncio.sleep(5.0)

            # Poll for up to 5 minutes (300 seconds)
            start_time = time.time()
            timeout_seconds = 300.0

            while time.time() - start_time < timeout_seconds:
                # Check if page is closed
                if page.is_closed():
                    logger.warning("[%s] Login browser window was closed by the user.", provider)
                    break

                # Check if authenticated
                if await adapter.is_authenticated(page):
                    logger.info("[%s] Manual login detected as SUCCESSFUL!", provider)
                    await asyncio.sleep(2.0)  # Let cookies settle
                    # Save the successful session state
                    await self.export_session(context, provider)
                    self._update_health(provider, "healthy")
                    await context.close()
                    return True

                await asyncio.sleep(2.0)

            logger.error("[%s] Manual login timed out after %d seconds.", provider, timeout_seconds)
            self._update_health(provider, "expired")
        except Exception as e:
            logger.exception("[%s] Exception during manual login: %s", provider, e)
        finally:
            if not page.is_closed():
                await context.close()

        return False

    async def export_session(self, context: BrowserContext, provider: str) -> Path:
        """Save the browser context's current storage state (cookies + localStorage) to a JSON file."""
        session_file = self.config.sessions_dir / f"{provider}.json"
        self.config.ensure_dirs()
        await context.storage_state(path=str(session_file))
        logger.info("[%s] Session state exported to %s", provider, session_file)
        return session_file

    async def import_session(self, context: BrowserContext, provider: str) -> bool:
        """Load and apply a storage state to the context (usually done at context creation, but here for utility)."""
        session_file = self.config.sessions_dir / f"{provider}.json"
        if not session_file.exists():
            logger.warning("[%s] Session state file not found for import: %s", provider, session_file)
            return False

        try:
            # Playwright doesn't have context.add_storage_state after creation.
            # Usually, you must supply storage_state in browser.new_context().
            # As a utility fallback, we log that it should be passed during context creation.
            logger.warning("[%s] import_session called: cookies should be loaded during get_context initialization", provider)
            return True
        except Exception as e:
            logger.error("[%s] Failed to import session: %s", provider, e)
            return False

    async def invalidate(self, provider: str) -> None:
        """Delete the saved session state file and update the health database to 'expired'."""
        session_file = self.config.sessions_dir / f"{provider}.json"
        if session_file.exists():
            try:
                session_file.unlink()
                logger.info("[%s] Deleted session state file: %s", provider, session_file)
            except Exception as e:
                logger.error("[%s] Failed to delete session state file: %s", provider, e)

        self._update_health(provider, "expired")

    def get_health(self) -> dict[str, dict]:
        """Read the session health status database."""
        if not self.health_file.exists():
            return {}
        try:
            with open(self.health_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error("Failed to read session health file: %s", e)
            return {}

    def _update_health(self, provider: str, status: str) -> None:
        """Write session health status to the health file."""
        health = self.get_health()
        health[provider] = {
            "status": status,
            "last_verified": time.time(),
            "last_verified_str": datetime.now().isoformat(),
        }
        try:
            self.config.sessions_dir.mkdir(parents=True, exist_ok=True)
            with open(self.health_file, "w", encoding="utf-8") as f:
                json.dump(health, f, indent=2)
            logger.debug("[%s] Updated health database status to '%s'", provider, status)
        except Exception as e:
            logger.error("Failed to update health file: %s", e)
