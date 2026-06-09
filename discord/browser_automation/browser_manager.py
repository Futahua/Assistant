"""Browser automation manager coordinating page lifecycles, queuing, and routing."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import subprocess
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
from .deepseek_adapter import DeepSeekAdapter
from .session_manager import SessionManager
from .stealth import STEALTH_ARGS, apply_stealth

if TYPE_CHECKING:
    from playwright.async_api import Browser, BrowserContext, Page
    from .base_adapter import ChatAdapter

logger = logging.getLogger(__name__)


class SessionRegistry:
    """Manages friendly names, URLs, and indices for browser automation chat sessions."""

    def __init__(self, filepath: Path) -> None:
        self.filepath = filepath
        self.data = {}
        self.load()

    def load(self) -> None:
        if self.filepath.exists():
            try:
                with open(self.filepath, "r", encoding="utf-8") as f:
                    self.data = json.load(f)
            except Exception:
                self.data = {}
        else:
            self.data = {}

    def save(self) -> None:
        self.filepath.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(self.filepath, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
        except Exception:
            pass

    def get_sessions(self, provider: str) -> list[dict]:
        return self.data.setdefault(provider, [])

    def add_session(self, provider: str, url: str, title: str) -> dict:
        sessions = self.get_sessions(provider)
        # Check if URL already exists
        for s in sessions:
            if s["url"] == url:
                if title and s["title"] != title:
                    s["title"] = title
                    self.save()
                return s
        
        # Determine next ID/index
        idx = 1
        if sessions:
            numeric_ids = []
            for s in sessions:
                try:
                    numeric_ids.append(int(s["id"]))
                except ValueError:
                    pass
            if numeric_ids:
                idx = max(numeric_ids) + 1
        
        entry = {
            "id": str(idx),
            "url": url,
            "title": title or f"Conversation {idx}",
            "last_used": time.time()
        }
        sessions.append(entry)
        self.save()
        return entry

    def find_session(self, provider: str, id_or_name: str) -> dict | None:
        sessions = self.get_sessions(provider)
        id_or_name = id_or_name.strip().lower()
        # First match exact ID
        for s in sessions:
            if s["id"].lower() == id_or_name:
                return s
        # Next match title (case insensitive substring)
        for s in sessions:
            if id_or_name in s["title"].lower():
                return s
        return None

    def rename_session(self, provider: str, id_or_name: str, new_name: str) -> bool:
        s = self.find_session(provider, id_or_name)
        if s:
            s["title"] = new_name
            self.save()
            return True
        return False

    def delete_session(self, provider: str, id_or_name: str) -> bool:
        s = self.find_session(provider, id_or_name)
        if s:
            self.get_sessions(provider).remove(s)
            self.save()
            return True
        return False


@dataclass
class BrowserQueryResult:
    """The result of an LLM query executed via browser automation."""

    provider: str
    response: str
    success: bool
    error: str | None = None
    screenshot_path: Path | None = None
    file_paths: list[str] = field(default_factory=list)
    conversation_url: str | None = None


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
        self.session_registry = SessionRegistry(self.config.sessions_dir / "sessions_registry.json")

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
        self.adapters["deepseek"] = DeepSeekAdapter("deepseek", "https://chat.deepseek.com/", self.config)

        # Initialize query serialization locks
        for provider in self.adapters:
            self.locks[provider] = asyncio.Lock()

        # Agent page state (used by /web-do)
        self._agent_page = None
        self._agent_context = None
        self._agent_lock = asyncio.Lock()

        self._initialized = True
        logger.info("BrowserManager initialized successfully")

    async def start(self) -> None:
        """Launch the Playwright browser process or connect to a shared one via CDP."""
        if self.browser is not None:
            logger.warning("BrowserManager is already running")
            return

        # Stale Chromium cleanup: kill any process holding port 9223
        try:
            ps_result = subprocess.run(
                [
                    "powershell", "-NoProfile", "-Command",
                    "(Get-NetTCPConnection -LocalPort 9223 -State Listen "
                    "-ErrorAction SilentlyContinue).OwningProcess",
                ],
                capture_output=True, text=True, timeout=5,
            )
            pid_str = ps_result.stdout.strip()
            if pid_str and pid_str.isdigit():
                subprocess.run(
                    ["taskkill", "/F", "/PID", pid_str],
                    capture_output=True, timeout=5,
                )
                logger.info("Killed stale Chromium PID %s on port 9223", pid_str)
                await asyncio.sleep(1.5)
        except Exception as cleanup_err:
            logger.warning("Stale Chromium cleanup failed (non-fatal): %s", cleanup_err)

        logger.info("Starting BrowserManager (headless=%s) ...", self.config.headless)
        self.playwright = await async_playwright().start()

        # Always launch a fresh Chromium instance (skip CDP reuse) to ensure visible window
        logger.info("Launching fresh Chromium instance (headless=%s) ...", self.config.headless)
        launch_args = list(STEALTH_ARGS)
        if not any(arg.startswith("--remote-debugging-port") for arg in launch_args):
            launch_args.append("--remote-debugging-port=9223")

        self.browser = await self.playwright.chromium.launch(
            headless=self.config.headless,
            slow_mo=self.config.slow_mo,
            args=launch_args,
            ignore_default_args=["--no-startup-window"],
        )
        self._is_cdp_client = False

        # Pre-initialize contexts for each provider
        for provider in self.adapters:
            try:
                context = await self.session_manager.get_context(self.browser, provider)
                self.contexts[provider] = context
                logger.info("[%s] Browser context created", provider)
            except Exception as e:
                logger.exception("[%s] Failed to create context, continuing: %s", provider, e)

        self._setup_signal_handlers()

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

        # Save provider context cookies before closing contexts
        if getattr(self.config, "agent_save_cookies", True):
            for provider, context in list(self.contexts.items()):
                try:
                    state_path = self.config.sessions_dir / f"{provider}_session.json"
                    self.config.sessions_dir.mkdir(parents=True, exist_ok=True)
                    await context.storage_state(path=str(state_path))
                    logger.info("[%s] Session cookies saved to %s", provider, state_path)
                except Exception as save_err:
                    logger.warning("[%s] Failed to save session cookies: %s", provider, save_err)

        # Close all contexts
        for provider, context in list(self.contexts.items()):
            try:
                await context.close()
                logger.debug("[%s] Closed context", provider)
            except Exception:
                pass
        self.contexts.clear()

        # Close agent page and context
        if self._agent_page and not self._agent_page.is_closed():
            try:
                await self._agent_page.close()
            except Exception:
                pass
        self._agent_page = None

        if self._agent_context:
            try:
                await self._agent_context.close()
            except Exception:
                pass
        self._agent_context = None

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
                await page.bring_to_front()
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
                    await page.bring_to_front()
                    await apply_stealth(page)
                    self.pages[provider] = page
                    logger.info("[%s] Opened new page after re-initialization retry", provider)
                else:
                    raise

        return self.pages[provider]

    async def save_agent_cookies(self) -> None:
        """Save the current agent context cookies to disk for persistence across restarts."""
        context = self._agent_context
        if context is None:
            return
        try:
            state_path = self.config.sessions_dir / "agent_session.json"
            self.config.ensure_dirs()
            await context.storage_state(path=str(state_path))
            logger.info("Agent context cookies saved to %s", state_path)
        except Exception as e:
            logger.warning("Failed to save agent cookies: %s", e)

    async def save_all_provider_cookies(self) -> None:
        """Save cookies for all provider contexts to disk."""
        for provider, context in self.contexts.items():
            try:
                state_path = self.config.sessions_dir / f"{provider}.json"
                self.config.ensure_dirs()
                await context.storage_state(path=str(state_path))
                logger.debug("[%s] Provider cookies saved", provider)
            except Exception as e:
                logger.warning("[%s] Failed to save provider cookies: %s", provider, e)

    async def get_agent_page(self, objective: str = "") -> Page:
        """Get or create an agent page, reusing an existing provider context
        when the objective references a known provider domain.

        This avoids login walls: ChatGPT/Claude/Gemini/DeepSeek sessions are
        already authenticated in their dedicated contexts.  Unknown domains
        get a clean incognito context (or a saved agent session if available).
        """
        if self.browser is None or not self.browser.is_connected:
            await self.stop()
            await self.start()

        # Map provider domains to their existing contexts
        provider_map = {
            "chatgpt.com": "chatgpt",
            "chat.openai.com": "chatgpt",
            "claude.ai": "claude",
            "gemini.google.com": "gemini",
            "chat.deepseek.com": "deepseek",
        }

        # Check if the objective mentions a known provider domain
        objective_lower = objective.lower()
        reuse_provider = None
        for domain, provider in provider_map.items():
            if domain in objective_lower:
                reuse_provider = provider
                break

        if reuse_provider and reuse_provider in self.contexts:
            context = self.contexts[reuse_provider]
            page = await context.new_page()
            from .stealth import apply_stealth
            await apply_stealth(page)
            await page.bring_to_front()
            logger.info("Agent page created in %s context (reuse)", reuse_provider)
            return page

        # Fall back to the dedicated incognito / saved-session agent context
        if self._agent_context is None:
            storage_state_path = self.config.sessions_dir / "agent_session.json"
            storage_kwargs = {}
            if storage_state_path.exists():
                storage_kwargs["storage_state"] = str(storage_state_path)
                logger.info("Agent context: loading saved session from %s", storage_state_path)

            self._agent_context = await self.browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
                viewport={"width": 1920, "height": 1080},
                **storage_kwargs,
            )

        if self._agent_page is None or self._agent_page.is_closed():
            self._agent_page = await self._agent_context.new_page()
            from .stealth import apply_stealth
            await apply_stealth(self._agent_page)
            await self._agent_page.bring_to_front()
            logger.info("Agent page created in incognito context")

        return self._agent_page

    async def web_do_login(self, url: str) -> bool:
        """Navigate agent page to url and wait for manual login, then save cookies."""
        if self.browser is None or not self.browser.is_connected:
            await self.stop()
            await self.start()

        page = await self.get_agent_page(url)

        try:
            logger.info("web_do_login: navigating to %s", url)
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            logger.error("web_do_login: navigation failed: %s", e)
            return False

        logger.info("web_do_login: waiting up to 5 minutes for manual login...")

        deadline = time.time() + 300
        initial_url = page.url

        while time.time() < deadline:
            await asyncio.sleep(3)
            current = page.url
            if current != initial_url and "login" not in current.lower() and "signin" not in current.lower():
                logger.info("web_do_login: login detected \u2014 URL changed to %s", current)
                break
        else:
            logger.warning("web_do_login: timed out waiting for login")
            return False

        try:
            self.config.ensure_dirs()
            storage_path = self.config.sessions_dir / "agent_session.json"
            await self._agent_context.storage_state(path=str(storage_path))
            logger.info("web_do_login: session saved to %s", storage_path)

            if self._agent_page and not self._agent_page.is_closed():
                await self._agent_page.close()
            self._agent_page = None
            await self._agent_context.close()
            self._agent_context = None

            return True
        except Exception as e:
            logger.error("web_do_login: failed to save session: %s", e)
            return False

    async def web_do_logout(self) -> bool:
        """Delete saved agent session cookies and reset the agent context."""
        storage_path = self.config.sessions_dir / "agent_session.json"
        removed = False

        try:
            if storage_path.exists():
                storage_path.unlink()
                removed = True
                logger.info("web_do_logout: deleted %s", storage_path)
        except Exception as e:
            logger.error("web_do_logout: failed to delete session file: %s", e)

        if self._agent_page and not self._agent_page.is_closed():
            try:
                await self._agent_page.close()
            except Exception:
                pass
        self._agent_page = None

        if self._agent_context:
            try:
                await self._agent_context.close()
            except Exception:
                pass
        self._agent_context = None

        return removed

    def _setup_signal_handlers(self) -> None:
        import signal as _signal
        import sys as _sys

        def _cleanup(signum, frame):
            try:
                subprocess.run(
                    ["taskkill", "/F", "/IM", "chrome.exe", "/T"],
                    capture_output=True, timeout=5,
                )
            except Exception:
                pass
            _sys.exit(0)

        for sig in (_signal.SIGTERM, _signal.SIGINT):
            try:
                _signal.signal(sig, _cleanup)
            except (OSError, ValueError):
                pass

    async def logout(self, provider: str) -> bool:
        """Navigate to the provider's logout URL to clear session."""
        logout_urls = {
            "chatgpt": "https://chatgpt.com/logout",
            "claude": "https://claude.ai/logout",
            "gemini": "https://accounts.google.com/Logout",
            "deepseek": "https://chat.deepseek.com/logout",
        }
        url = logout_urls.get(provider)
        if not url:
            raise ValueError(f"No logout URL for provider: {provider}")
        try:
            page = await self.get_page(provider)
            await page.goto(url, wait_until="domcontentloaded", timeout=15000)
            await asyncio.sleep(2)
            logger.info("[%s] Logged out via %s", provider, url)
            return True
        except Exception as e:
            logger.error("[%s] Logout failed: %s", provider, e)
            return False

    async def login(self, provider: str) -> bool:
        """Launch the visible manual login flow for a provider."""
        if self.playwright is None:
            from playwright.async_api import async_playwright
            self.playwright = await async_playwright().start()

        if self.browser is None or not self.browser.is_connected:
            await self.stop()
            await self.start()

        adapter = self.adapters.get(provider)
        if not adapter:
            raise ValueError(f"Unknown provider: {provider}")

        logger.info("[%s] Launching manual login in the main browser...", provider)
        success = await self.session_manager.launch_login(self.browser, provider, adapter)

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
        session_id_or_name: str | None = None,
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

        # Parse session URL or registry name if present
        import re
        target_url = None
        remaining_prompt = prompt

        if session_id_or_name:
            reg_entry = self.session_registry.find_session(target_provider, session_id_or_name)
            if reg_entry:
                target_url = reg_entry["url"]
            else:
                if re.match(r"^\s*https?://\S+", session_id_or_name):
                    target_url = session_id_or_name.strip()
                else:
                    return BrowserQueryResult(
                        provider=target_provider,
                        response="",
                        success=False,
                        error=f"Session '{session_id_or_name}' not found in registry.",
                    )
        else:
            url_match = re.match(r"^\s*(https?://\S+)(.*)", prompt, re.DOTALL)
            if url_match:
                url = url_match.group(1).strip()
                rem = url_match.group(2).strip()
                
                is_valid_url = False
                if target_provider == "claude" and "claude.ai" in url:
                    is_valid_url = True
                elif target_provider == "chatgpt" and ("chatgpt.com" in url or "chat.openai.com" in url):
                    is_valid_url = True
                elif target_provider == "gemini" and "gemini.google.com" in url:
                    is_valid_url = True
                    
                if is_valid_url:
                    target_url = url
                    remaining_prompt = rem

        # Acquire lock to serialize queries for this provider
        async with self.locks[target_provider]:
            logger.info("[%s] Processing query (new_conversation=%s)", target_provider, new_conversation)
            page = await self.get_page(target_provider)

            for attempt in range(1, self.config.max_retries + 2):
                try:
                    # If target URL is specified, navigate to it first
                    if target_url:
                        logger.info("[%s] Navigating to session URL: %s", target_provider, target_url)
                        if page.url != target_url:
                            await page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
                            await asyncio.sleep(2.0)
                        
                        if not remaining_prompt:
                            # Verify auth and return
                            is_auth = await adapter.is_authenticated(page)
                            if not is_auth:
                                is_auth = await self.session_manager.verify_session(page, adapter)
                                if not is_auth:
                                    raise SessionExpiredError(f"[{target_provider}] Session has expired. Login required.")
                            return BrowserQueryResult(
                                provider=target_provider,
                                response=f"Switched active chat session to: <{target_url}>",
                                success=True,
                                conversation_url=target_url,
                            )

                    # 1. Verify we are authenticated before sending
                    is_auth = await adapter.is_authenticated(page)
                    if not is_auth:
                        logger.warning("[%s] Context is unauthenticated. Attempting verification navigation...", target_provider)
                        is_auth = await self.session_manager.verify_session(page, adapter)
                        if not is_auth:
                            raise SessionExpiredError(f"[{target_provider}] Session has expired. Login required.")

                    # 2. Reset or navigate if new conversation requested and no specific target_url was specified
                    if not target_url and (new_conversation or page.url == "about:blank"):
                        await adapter.new_conversation(page)
                        await asyncio.sleep(1.0)

                    # 3. Send prompt
                    await adapter.send_prompt(page, remaining_prompt, file_paths=file_paths)

                    # 4. Wait for and extract response
                    response_text = await adapter.wait_for_response(page, timeout=timeout)

                    # 4b. Scan for downloads inside the assistant response
                    file_paths = []
                    try:
                        last_container = None
                        selectors = adapter.get_selectors().get("response_container", [])
                        for sel in selectors:
                            if "streaming" in sel:
                                continue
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
                                
                                # Skip overlay elements and wrapper cards
                                if "absolute" in cls or "inset-0" in cls:
                                    continue
                                
                                # Skip status logs and code execution expand buttons
                                if any(word in text for word in ["viewed", "presented", "ran commands", "created a file", "show code"]):
                                    continue
                                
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
                                    async with page.expect_download(timeout=30000) as download_info:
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

                    conv_url = page.url
                    session_title = ""
                    try:
                        session_title = await page.title()
                        if target_provider == "claude" and " | Claude" in session_title:
                            session_title = session_title.replace(" | Claude", "").strip()
                        elif target_provider == "chatgpt" and "ChatGPT - " in session_title:
                            session_title = session_title.replace("ChatGPT - ", "").strip()
                        elif target_provider == "gemini" and "Gemini - " in session_title:
                            session_title = session_title.replace("Gemini - ", "").strip()
                        if session_title.lower() in ("claude", "chatgpt", "gemini", "gemini - google", "google gemini", "new chat"):
                            session_title = ""
                    except Exception:
                        pass

                    if conv_url and conv_url != "about:blank" and ("/chat" in conv_url or "/c/" in conv_url):
                        reg_entry = self.session_registry.add_session(target_provider, conv_url, session_title)
                        session_info = f"\n\n*Session: {reg_entry['title']} (ID: {reg_entry['id']}) — <{conv_url}>*"
                    else:
                        session_info = f"\n\n*Session URL: <{conv_url}>*"

                    response_text_with_url = response_text + session_info

                    return BrowserQueryResult(
                        provider=target_provider,
                        response=response_text_with_url,
                        success=True,
                        file_paths=file_paths,
                        conversation_url=conv_url,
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

    async def get_history(
        self,
        provider: str,
        session_id_or_name: str,
    ) -> BrowserQueryResult:
        """Navigate to a session and extract its full conversation history."""
        adapter = self.adapters.get(provider)
        if not adapter:
            return BrowserQueryResult(
                provider=provider,
                response="",
                success=False,
                error=f"Unknown provider: {provider}",
            )

        reg_entry = self.session_registry.find_session(provider, session_id_or_name)
        if not reg_entry:
            import re
            if re.match(r"^\s*https?://\S+", session_id_or_name):
                target_url = session_id_or_name.strip()
            else:
                return BrowserQueryResult(
                    provider=provider,
                    response="",
                    success=False,
                    error=f"Session '{session_id_or_name}' not found in registry.",
                )
        else:
            target_url = reg_entry["url"]

        async with self.locks[provider]:
            logger.info("[%s] Fetching history for session: %s", provider, target_url)
            page = await self.get_page(provider)
            try:
                if page.url != target_url:
                    await page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
                    await asyncio.sleep(2.0)

                # Verify authentication
                is_auth = await adapter.is_authenticated(page)
                if not is_auth:
                    is_auth = await self.session_manager.verify_session(page, adapter)
                    if not is_auth:
                        raise SessionExpiredError(f"[{provider}] Session has expired. Login required.")

                history_items = await adapter.extract_history(page)
                
                # Format into a clean transcript
                lines = []
                for item in history_items:
                    role_label = "**User**" if item["role"] == "user" else f"**{provider.upper()}**"
                    lines.append(f"{role_label}:\n{item['content']}\n")
                transcript = "\n".join(lines)

                return BrowserQueryResult(
                    provider=provider,
                    response=transcript,
                    success=True,
                    conversation_url=target_url,
                )

            except Exception as e:
                classified_error = await ErrorClassifier.classify(page, e, provider)
                return BrowserQueryResult(
                    provider=provider,
                    response="",
                    success=False,
                    error=str(classified_error),
                )

