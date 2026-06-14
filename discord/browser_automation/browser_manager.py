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

        self.on_page_created_callbacks = set()

        self._initialized = True
        logger.info("BrowserManager initialized successfully")

    def _register_context_listeners(self, context) -> None:
        """Register listeners on a BrowserContext (such as 'page' creation) to notify callbacks."""
        if not context:
            return
        try:
            context.on("page", self._handle_page_created)
        except Exception as e:
            logger.error("Failed to register context page listener: %s", e)

    def _handle_page_created(self, page) -> None:
        """Invoke all registered callbacks when a new page is created in any context."""
        logger.debug("BrowserManager: Page created in a context: %s", page)
        for callback in list(self.on_page_created_callbacks):
            try:
                if asyncio.iscoroutinefunction(callback):
                    loop = asyncio.get_running_loop()
                    if not loop.is_closed():
                        loop.create_task(callback(page))
                else:
                    callback(page)
            except Exception as e:
                logger.error("Error in on_page_created callback: %s", e)

    async def start(self) -> None:
        """Launch the Playwright contexts with persistent user data directories."""
        if self.playwright is not None:
            logger.warning("BrowserManager is already running")
            return

        # Clean up ports 9224 to 9229 to avoid conflicts with active Chromium instances
        import subprocess
        for port in [9224, 9225, 9226, 9227, 9228, 9229]:
            try:
                ps_result = subprocess.run(
                    [
                        "powershell", "-NoProfile", "-Command",
                        f"(Get-NetTCPConnection -LocalPort {port} -State Listen "
                        "-ErrorAction SilentlyContinue).OwningProcess",
                    ],
                    capture_output=True, text=True, timeout=2,
                )
                pid_str = ps_result.stdout.strip()
                if pid_str and pid_str.isdigit():
                    subprocess.run(
                        ["taskkill", "/F", "/PID", pid_str],
                        capture_output=True, timeout=2,
                    )
                    logger.info("Killed stale Chromium PID %s on port %s", pid_str, port)
            except Exception:
                pass

        logger.info("Starting BrowserManager (persistent contexts) ...")
        self.playwright = await async_playwright().start()

        # Pre-initialize contexts for each provider if prewarm is enabled
        if self.config.prewarm:
            for provider in self.adapters:
                try:
                    context = await self.session_manager.get_context(self.playwright, provider)
                    self.contexts[provider] = context
                    self._register_context_listeners(context)
                    logger.info("[%s] Persistent browser context created", provider)
                except Exception as e:
                    logger.exception("[%s] Failed to create persistent context: %s", provider, e)
        else:
            logger.info("Skipping browser contexts prewarming (prewarm=False)")

        self._setup_signal_handlers()

    async def stop(self) -> None:
        """Gracefully shut down all open pages, contexts, and clean up Playwright."""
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

        # Close all contexts (automatic persistent save)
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
        if self.playwright is None:
            raise RuntimeError("BrowserManager has not been started. Call start() first.")

        # If page does not exist or is closed, create a new one
        if provider not in self.pages or self.pages[provider].is_closed():
            context = self.contexts.get(provider)
            if not context:
                # Fallback context creation
                context = await self.session_manager.get_context(self.playwright, provider)
                self.contexts[provider] = context
                self._register_context_listeners(context)

            try:
                page = await context.new_page()
                await page.bring_to_front()
                await apply_stealth(page)
                self.pages[provider] = page
                logger.info("[%s] Opened new page with stealth features", provider)
            except Exception as e:
                # 2. Re-initialize and retry once on closed target/context exceptions
                if "closed" in str(e).lower() or "target" in str(e).lower():
                    logger.warning("Stale context detected: %s. Re-initializing BrowserManager...", e)
                    await self.stop()
                    await self.start()
                    # Re-get the context and retry
                    context = self.contexts.get(provider)
                    if not context:
                        context = await self.session_manager.get_context(self.playwright, provider)
                        self.contexts[provider] = context
                        self._register_context_listeners(context)
                    page = await context.new_page()
                    await page.bring_to_front()
                    await apply_stealth(page)
                    self.pages[provider] = page
                    logger.info("[%s] Opened new page after re-initialization retry", provider)
                else:
                    raise

        return self.pages[provider]

    async def save_agent_cookies(self) -> None:
        """No-op for backward compatibility. Cookies are saved automatically by persistent profiles."""
        pass

    async def save_all_provider_cookies(self) -> None:
        """No-op for backward compatibility. Cookies are saved automatically by persistent profiles."""
        pass

    async def get_agent_page(self, objective: str = "") -> Page:
        """Get or create an agent page, reusing an existing provider context
        when the objective references a known provider domain.

        This avoids login walls: ChatGPT/Claude/Gemini/DeepSeek sessions are
        already authenticated in their dedicated contexts.  Unknown domains
        get a clean persistent context.
        """
        if self.playwright is None:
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
            self._agent_page = page
            return page

        # Fall back to the dedicated persistent agent context
        if self._agent_context is None:
            user_data_dir = self.config.profiles_dir / "agent"
            self.config.ensure_dirs()
            user_data_dir.mkdir(parents=True, exist_ok=True)
            self._agent_context = await self.playwright.chromium.launch_persistent_context(
                user_data_dir=str(user_data_dir),
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                viewport={"width": 1920, "height": 1080},
                args=list(STEALTH_ARGS) + ["--remote-debugging-port=9228"],
                ignore_default_args=["--no-startup-window"],
            )
            self._register_context_listeners(self._agent_context)

        if self._agent_page is None or self._agent_page.is_closed():
            self._agent_page = await self._agent_context.new_page()
            from .stealth import apply_stealth
            await apply_stealth(self._agent_page)
            await self._agent_page.bring_to_front()
            logger.info("Agent page created in persistent context")

        return self._agent_page

    async def web_do_login(self, url: str) -> bool:
        """Navigate agent page to url and wait for manual login."""
        if self.playwright is None:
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
                logger.info("web_do_login: login detected — URL changed to %s", current)
                break
        else:
            logger.warning("web_do_login: timed out waiting for login")
            return False

        if self._agent_page and not self._agent_page.is_closed():
            await self._agent_page.close()
        self._agent_page = None
        await self._agent_context.close()
        self._agent_context = None

        return True

    async def web_do_logout(self) -> bool:
        """Delete saved agent session and reset the agent context."""
        import shutil
        user_data_dir = self.config.profiles_dir / "agent"
        removed = False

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

        try:
            if user_data_dir.exists():
                shutil.rmtree(str(user_data_dir))
                removed = True
                logger.info("web_do_logout: deleted persistent agent folder %s", user_data_dir)
        except Exception as e:
            logger.error("web_do_logout: failed to delete persistent folder: %s", e)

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

        adapter = self.adapters.get(provider)
        if not adapter:
            raise ValueError(f"Unknown provider: {provider}")

        # Close existing context for this provider if it exists
        if provider in self.contexts:
            try:
                if provider in self.pages and not self.pages[provider].is_closed():
                    await self.pages[provider].close()
                    del self.pages[provider]
                await self.contexts[provider].close()
                del self.contexts[provider]
            except Exception:
                pass

        logger.info("[%s] Launching manual login in a visible window...", provider)
        user_data_dir = self.config.profiles_dir / provider
        user_data_dir.mkdir(parents=True, exist_ok=True)
        
        launch_args = list(STEALTH_ARGS)
        ports = {"gemini": 9224, "claude": 9225, "chatgpt": 9226, "deepseek": 9227}
        port = ports.get(provider, 9229)
        launch_args.append(f"--remote-debugging-port={port}")
        
        context = await self.playwright.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=False, # visible!
            slow_mo=self.config.slow_mo,
            args=launch_args,
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            viewport={"width": 1920, "height": 1080},
            ignore_default_args=["--no-startup-window"],
        )
        self._register_context_listeners(context)
        
        page = await context.new_page()
        await apply_stealth(page)
        await page.bring_to_front()
        
        success = False
        try:
            await page.goto(adapter.url, wait_until="domcontentloaded", timeout=60000)
            # Poll for successful authentication (up to 5 mins)
            start_time = time.time()
            while time.time() - start_time < 300:
                if page.is_closed():
                    break
                if await adapter.is_authenticated(page):
                    success = True
                    logger.info("[%s] Manual login detected as SUCCESSFUL!", provider)
                    await asyncio.sleep(2.0)
                    break
                await asyncio.sleep(2.0)
        except Exception as e:
            logger.error("[%s] Login helper failed: %s", provider, e)
        finally:
            await context.close()

        # Recreate the normal context in default mode
        if success:
            try:
                self.contexts[provider] = await self.session_manager.get_context(self.playwright, provider)
                self._register_context_listeners(self.contexts[provider])
                logger.info("[%s] Recreated context in default mode after successful login", provider)
            except Exception as e:
                logger.error("[%s] Failed to recreate context after login: %s", provider, e)

        return success

    async def verify_sessions(self) -> dict[str, str]:
        """Verify the health of all sessions and return status map."""
        if self.playwright is None:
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

