"""Browser automation manager coordinating page lifecycles, queuing, and routing."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from playwright.async_api import async_playwright

from .chatgpt_adapter import ChatGPTAdapter
from .claude_adapter import ClaudeAdapter
from .config import BrowserConfig
from .error_handler import (
    BrowserAutomationError,
    ErrorClassifier,
    RateLimitTracker,
    SessionExpiredError,
)
from .gemini_adapter import GeminiAdapter
from .session_manager import SessionManager
from .stealth import STEALTH_ARGS, apply_stealth

if TYPE_CHECKING:
    from playwright.async_api import Browser, BrowserContext, Page
    from .base_adapter import ChatAdapter

logger = logging.getLogger(__name__)


@dataclass
class BrowserQueryResult:
    """The result of an LLM query executed via browser automation."""

    provider: str
    response: str
    success: bool
    error: str | None = None
    screenshot_path: Path | None = None
    file_paths: list[str] = field(default_factory=list)


class BrowserManager:
    """Orchestrator singleton that manages the Playwright browser and executes queries."""

    _instance: BrowserManager | None = None

    def __new__(cls, *args: Any, **kwargs: Any) -> BrowserManager:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self, config: BrowserConfig | None = None) -> None:
        # Prevent re-initialization if already initialized
        if hasattr(self, "_initialized") and self._initialized:
            return

        self.config = config or BrowserConfig.load_from_env()
        self.session_manager = SessionManager(self.config)
        self.rate_limit_tracker = RateLimitTracker()

        self.playwright: Any = None
        self.browser: Browser | None = None
        self.contexts: dict[str, BrowserContext] = {}
        self.pages: dict[str, Page] = {}
        self.adapters: dict[str, ChatAdapter] = {}
        self.locks: dict[str, asyncio.Lock] = {}

        # Initialize adapters
        self.adapters["chatgpt"] = ChatGPTAdapter("chatgpt", "https://chatgpt.com", self.config)
        self.adapters["claude"] = ClaudeAdapter("claude", "https://claude.ai/new", self.config)
        self.adapters["gemini"] = GeminiAdapter("gemini", "https://gemini.google.com/app", self.config)

        # Initialize query serialization locks
        for provider in self.adapters:
            self.locks[provider] = asyncio.Lock()

        self._initialized = True
        logger.info("BrowserManager initialized successfully")

    async def start(self) -> None:
        """Launch the Playwright browser process or connect to a shared one via CDP."""
        if self.browser is not None:
            logger.warning("BrowserManager is already running")
            return

        logger.info("Starting BrowserManager (headless=%s) ...", self.config.headless)
        self.playwright = await async_playwright().start()

        # Try to connect to an existing debugging port first (CDP sharing)
        try:
            self.browser = await self.playwright.chromium.connect_over_cdp("http://localhost:9223")
            logger.info("Connected to existing browser instance via CDP on port 9223")
            self._is_cdp_client = True
        except Exception:
            logger.info("No existing browser found on port 9223. Launching new Chromium instance...")
            launch_args = list(STEALTH_ARGS)
            if not any(arg.startswith("--remote-debugging-port") for arg in launch_args):
                launch_args.append("--remote-debugging-port=9223")

            self.browser = await self.playwright.chromium.launch(
                headless=self.config.headless,
                slow_mo=self.config.slow_mo,
                args=launch_args,
            )
            self._is_cdp_client = False

        # Pre-initialize contexts for each provider
        for provider in self.adapters:
            try:
                context = await self.session_manager.get_context(self.browser, provider)
                self.contexts[provider] = context
                logger.info("[%s] Browser context created", provider)
            except Exception as e:
                logger.error("Failed to create context for provider %s: %s", provider, e)

    async def stop(self) -> None:
        """Gracefully shut down all open pages, contexts, and clean up browser connections."""
        logger.info("Stopping BrowserManager ...")

        # Close all pages
        for provider, page in list(self.pages.items()):
            try:
                if not page.is_closed():
                    await page.close()
                logger.debug("[%s] Closed page", provider)
            except Exception:
                pass
        self.pages.clear()

        # Close all contexts
        for provider, context in list(self.contexts.items()):
            try:
                await context.close()
                logger.debug("[%s] Closed context", provider)
            except Exception:
                pass
        self.contexts.clear()

        # Close browser (only if we launched it ourselves)
        if self.browser:
            try:
                if not getattr(self, "_is_cdp_client", False):
                    await self.browser.close()
                    logger.info("Browser closed")
                else:
                    logger.info("Disconnected from shared browser instance")
            except Exception:
                pass
            self.browser = None

        # Stop Playwright
        if self.playwright:
            try:
                await self.playwright.stop()
                logger.debug("Playwright stopped")
            except Exception:
                pass
            self.playwright = None

    async def get_page(self, provider: str) -> Page:
        """Get or create the active Page for a provider, applying stealth scripts."""
        # 1. Recover from disconnected browser
        if self.browser is not None and not self.browser.is_connected:
            logger.warning("Browser connection lost. Re-initializing BrowserManager...")
            await self.stop()
            await self.start()

        if self.browser is None:
            raise RuntimeError("BrowserManager has not been started. Call start() first.")

        # If page does not exist or is closed, create a new one
        if provider not in self.pages or self.pages[provider].is_closed():
            context = self.contexts.get(provider)
            if not context:
                # Fallback context creation
                context = await self.session_manager.get_context(self.browser, provider)
                self.contexts[provider] = context

            try:
                page = await context.new_page()
                await apply_stealth(page)
                self.pages[provider] = page
                logger.info("[%s] Opened new page with stealth features", provider)
            except Exception as e:
                # 2. Re-initialize and retry once on closed target/context/browser exceptions
                if "closed" in str(e).lower() or "target" in str(e).lower():
                    logger.warning("Stale browser or context detected: %s. Re-initializing BrowserManager...", e)
                    await self.stop()
                    await self.start()
                    # Re-get the context and retry
                    context = self.contexts.get(provider)
                    if not context:
                        context = await self.session_manager.get_context(self.browser, provider)
                        self.contexts[provider] = context
                    page = await context.new_page()
                    await apply_stealth(page)
                    self.pages[provider] = page
                    logger.info("[%s] Opened new page after re-initialization retry", provider)
                else:
                    raise

        return self.pages[provider]

    async def login(self, provider: str) -> bool:
        """Launch the visible manual login flow for a provider."""
        if self.browser is None or not self.browser.is_connected:
            await self.stop()
            await self.start()

        adapter = self.adapters.get(provider)
        if not adapter:
            raise ValueError(f"Unknown provider: {provider}")

        # Execute login in a visible, separate browser context
        success = await self.session_manager.launch_login(self.browser, provider, adapter)

        # If successful, recreate this provider's context so it loads the new cookies
        if success and provider in self.contexts:
            try:
                if provider in self.pages and not self.pages[provider].is_closed():
                    await self.pages[provider].close()
                    del self.pages[provider]
                await self.contexts[provider].close()
                self.contexts[provider] = await self.session_manager.get_context(self.browser, provider)
                logger.info("[%s] Recreated context after successful login", provider)
            except Exception as e:
                logger.error("[%s] Failed to refresh context after login: %s", provider, e)

        return success

    async def verify_sessions(self) -> dict[str, str]:
        """Verify the health of all sessions and return status map."""
        if self.browser is None or not self.browser.is_connected:
            await self.stop()
            await self.start()

        status = {}
        for provider, adapter in self.adapters.items():
            async with self.locks[provider]:
                try:
                    page = await self.get_page(provider)
                    healthy = await self.session_manager.verify_session(page, adapter)
                    status[provider] = "healthy" if healthy else "expired"
                except Exception as e:
                    logger.error("[%s] Session verification failed: %s", provider, e)
                    status[provider] = "error"
        return status

    def select_best_provider(self) -> str:
        """Select the highest-priority provider that is healthy and not in cooldown."""
        health = self.session_manager.get_health()

        for provider in self.config.provider_priority:
            # Check rate limit status
            if self.rate_limit_tracker.is_rate_limited(provider):
                logger.debug("[%s] Skipped in auto-selection: rate limited", provider)
                continue

            # Check health status (default to healthy if not tracked yet)
            provider_health = health.get(provider, {}).get("status", "healthy")
            if provider_health in ("expired", "error"):
                logger.debug("[%s] Skipped in auto-selection: unhealthy (%s)", provider, provider_health)
                continue

            logger.info("Auto-selected provider: %s", provider)
            return provider

        # Fallback to priority order if all are rate-limited or unhealthy
        fallback = self.config.provider_priority[0]
        logger.warning("All providers are rate-limited/unhealthy. Falling back to default: %s", fallback)
        return fallback

    async def query(
        self,
        provider: str,
        prompt: str,
        timeout: float = 120.0,
        new_conversation: bool = False,
        file_paths: list[str] | None = None,
    ) -> BrowserQueryResult:
        """Send a prompt to the specified provider (or 'auto') and return the response."""
        if provider == "auto":
            target_provider = self.select_best_provider()
        else:
            target_provider = provider

        adapter = self.adapters.get(target_provider)
        if not adapter:
            return BrowserQueryResult(
                provider=target_provider,
                response="",
                success=False,
                error=f"Unknown provider: {target_provider}",
            )

        # Check if the chosen provider is actively rate-limited
        if self.rate_limit_tracker.is_rate_limited(target_provider):
            remaining = self.rate_limit_tracker.get_remaining(target_provider)
            return BrowserQueryResult(
                provider=target_provider,
                response="",
                success=False,
                error=f"Provider {target_provider} is cooling down. {remaining:.0f}s remaining.",
            )

        # Acquire lock to serialize queries for this provider
        async with self.locks[target_provider]:
            logger.info("[%s] Processing query (new_conversation=%s)", target_provider, new_conversation)
            page = await self.get_page(target_provider)

            for attempt in range(1, self.config.max_retries + 2):
                try:
                    # 1. Verify we are authenticated before sending
                    is_auth = await adapter.is_authenticated(page)
                    if not is_auth:
                        logger.warning("[%s] Context is unauthenticated. Attempting verification navigation...", target_provider)
                        is_auth = await self.session_manager.verify_session(page, adapter)
                        if not is_auth:
                            raise SessionExpiredError(f"[{target_provider}] Session has expired. Login required.")

                    # 2. Reset or navigate if new conversation requested
                    if new_conversation or page.url == "about:blank":
                        await adapter.new_conversation(page)
                        await asyncio.sleep(1.0)

                    # 3. Send prompt
                    await adapter.send_prompt(page, prompt, file_paths=file_paths)

                    # 4. Wait for and extract response
                    response_text = await adapter.wait_for_response(page, timeout=timeout)

                    # 4b. Scan for downloads inside the assistant response
                    file_paths = []
                    try:
                        last_container = None
                        selectors = adapter.get_selectors().get("response_container", [])
                        for sel in selectors:
                            loc = page.locator(sel)
                            if await loc.count() > 0:
                                last_container = loc.last
                                break
                        
                        if last_container:
                            all_candidates = await last_container.locator("button, a").all()
                            download_elements = []
                            for el in all_candidates:
                                if not await el.is_visible():
                                    continue
                                text = (await el.inner_text()).strip().lower()
                                title = (await el.get_attribute("title") or "").lower()
                                aria_label = (await el.get_attribute("aria-label") or "").lower()
                                cls = (await el.get_attribute("class") or "").lower()
                                
                                is_dl = (
                                    "download" in text
                                    or "download" in title
                                    or "download" in aria_label
                                    or "behavior-btn" in cls
                                    or "file" in text
                                    or any(ext in text for ext in [".txt", ".docx", ".md", ".pdf", ".csv", ".xlsx", ".zip", ".json", ".pptx"])
                                )
                                if is_dl:
                                    download_elements.append(el)

                            seen_htmls = set()
                            for el in download_elements:
                                html = await el.evaluate("el => el.outerHTML")
                                if html in seen_htmls:
                                    continue
                                seen_htmls.add(html)
                                
                                logger.info("[%s] Found download element: %s. Clicking to download...", target_provider, html[:100])
                                try:
                                    async with page.expect_download(timeout=10000) as download_info:
                                        await el.click()
                                    download = await download_info.value
                                    
                                    self.config.ensure_dirs()
                                    filename = download.suggested_filename
                                    dest_path = self.config.downloads_dir / filename
                                    await download.save_as(str(dest_path))
                                    file_paths.append(str(dest_path))
                                    logger.info("[%s] Downloaded file successfully: %s", target_provider, dest_path)
                                except Exception as dl_err:
                                    logger.warning("[%s] Failed to download from element: %s", target_provider, dl_err)
                    except Exception as scan_err:
                        logger.error("[%s] Error scanning for downloads: %s", target_provider, scan_err)

                    # 5. Check if the output indicates a rate limit or general error
                    rate_limit_msg = await adapter.detect_rate_limit(page)
                    if rate_limit_msg:
                        # Set 1-hour cooldown
                        self.rate_limit_tracker.set_cooldown(target_provider, 3600.0)
                        raise BrowserAutomationError(f"Rate limited: {rate_limit_msg}")

                    error_msg = await adapter.detect_error(page)
                    if error_msg:
                        raise BrowserAutomationError(f"UI Error: {error_msg}")

                    # Refresh exported state upon successful interaction
                    await self.session_manager.export_session(page.context, target_provider)

                    return BrowserQueryResult(
                        provider=target_provider,
                        response=response_text,
                        success=True,
                        file_paths=file_paths,
                    )

                except Exception as e:
                    screenshot_path = await adapter._safe_screenshot(page, f"query_error_attempt_{attempt}")
                    classified_error = await ErrorClassifier.classify(page, e, target_provider)

                    logger.error(
                        "[%s] Query failed (attempt %d/%d): %s (Classified: %s)",
                        target_provider,
                        attempt,
                        self.config.max_retries + 1,
                        e,
                        classified_error.__class__.__name__,
                    )

                    # Handle cooldown if classified as rate limit
                    if isinstance(classified_error, SessionExpiredError):
                        await self.session_manager.invalidate(target_provider)
                        return BrowserQueryResult(
                            provider=target_provider,
                            response="",
                            success=False,
                            error=str(classified_error),
                            screenshot_path=screenshot_path,
                        )

                    # If this was the last attempt, return the error
                    if attempt >= self.config.max_retries + 1:
                        return BrowserQueryResult(
                            provider=target_provider,
                            response="",
                            success=False,
                            error=str(classified_error),
                            screenshot_path=screenshot_path,
                        )

                    # Re-launch page/session and try again
                    logger.info("[%s] Reloading page for retry...", target_provider)
                    try:
                        await page.close()
                        del self.pages[target_provider]
                        page = await self.get_page(target_provider)
                    except Exception as reload_err:
                        logger.error("[%s] Failed to recreate page for retry: %s", target_provider, reload_err)
                    await asyncio.sleep(2.0)
