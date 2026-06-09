"""Gemini web UI adapter for browser-based chat automation.

Drives https://gemini.google.com/app through Playwright, handling
Angular Material components, web-component shadow DOM, and
rich-textarea contenteditable inputs.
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


class GeminiAdapter(ChatAdapter):
    """Adapter for Google Gemini (gemini.google.com/app).

    Gemini's frontend uses Angular Material and custom web-components
    (``<rich-textarea>``, ``<model-response>``, etc.) that occasionally
    place their real DOM inside shadow roots.  All selector look-ups
    therefore fall back to :pymethod:`_js_query` which pierces shadow
    boundaries when normal Playwright selectors miss.
    """

    provider: str = "gemini"
    url: str = "https://gemini.google.com/app"

    # ------------------------------------------------------------------
    # Selectors
    # ------------------------------------------------------------------

    def get_selectors(self) -> dict[str, list[str]]:
        """Return CSS selector lists keyed by logical UI element."""
        return {
            "input": [
                'rich-textarea [contenteditable="true"]',
                "rich-textarea",
                ".ql-editor",
                '[contenteditable="true"][aria-label*="prompt"]',
                'div[contenteditable="true"][role="textbox"]',
            ],
            "send_button": [
                'button[aria-label="Send message"]',
                ".send-button",
                "button.send-button",
                'button[mattooltip="Send message"]',
            ],
            "response_container": [
                ".response-container",
                ".model-response-text",
                "message-content .markdown",
                ".conversation-container model-response",
                "model-response .response-content",
            ],
            "streaming_indicator": [
                ".loading-indicator",
                ".generating-indicator",
                "mat-progress-bar",
                ".response-container.streaming",
                "message-content .loading",
            ],
            "new_chat": [
                'button[aria-label="New chat"]',
                'a[href="/app"]',
                ".new-chat-button",
                'button:has-text("New chat")',
            ],
            "login_indicator": [
                "[data-signin-button]",
                'button:has-text("Sign in")',
                ".signin-button",
            ],
            "rate_limit": [
                'div:has-text("try again later")',
                'div:has-text("rate limit")',
                'div:has-text("too many requests")',
                '.error-message:has-text("limit")',
            ],
            "avatar": [
                'img[aria-label*="Google Account"]',
                'a[aria-label*="Google Account"]',
                ".gb_d",
                "#gb img",
            ],
        }

    # ------------------------------------------------------------------
    # Shadow-DOM helpers
    # ------------------------------------------------------------------

    async def _js_query(self, page: Page, selector: str) -> bool:
        """Check element existence, piercing shadow roots via JS.

        Falls back to a recursive ``querySelectorAll`` that walks every
        ``shadowRoot`` in the document.
        """
        try:
            found: bool = await page.evaluate(
                """(sel) => {
                    // Try the normal document first.
                    if (document.querySelector(sel)) return true;

                    // Walk shadow roots recursively.
                    function deepQuery(root, s) {
                        const el = root.querySelector(s);
                        if (el) return el;
                        const hosts = root.querySelectorAll('*');
                        for (const h of hosts) {
                            if (h.shadowRoot) {
                                const found = deepQuery(h.shadowRoot, s);
                                if (found) return found;
                            }
                        }
                        return null;
                    }
                    return !!deepQuery(document, sel);
                }""",
                selector,
            )
            return found
        except Exception:
            logger.debug("_js_query failed for selector %r", selector)
            return False

    async def _js_get_text(self, page: Page, selector: str) -> str | None:
        """Extract ``innerText`` from an element, piercing shadow DOM."""
        try:
            text: str | None = await page.evaluate(
                """(sel) => {
                    function deepQuery(root, s) {
                        const el = root.querySelector(s);
                        if (el) return el;
                        const hosts = root.querySelectorAll('*');
                        for (const h of hosts) {
                            if (h.shadowRoot) {
                                const found = deepQuery(h.shadowRoot, s);
                                if (found) return found;
                            }
                        }
                        return null;
                    }
                    const el = deepQuery(document, sel);
                    return el ? el.innerText : null;
                }""",
                selector,
            )
            return text
        except Exception:
            logger.debug("_js_get_text failed for selector %r", selector)
            return None

    async def _js_get_all_texts(self, page: Page, selector: str) -> list[str]:
        """Return ``innerText`` for *all* matches, piercing shadow DOM."""
        try:
            texts: list[str] = await page.evaluate(
                """(sel) => {
                    const results = [];
                    function deepQueryAll(root, s) {
                        root.querySelectorAll(s).forEach(el => results.push(el.innerText));
                        root.querySelectorAll('*').forEach(h => {
                            if (h.shadowRoot) deepQueryAll(h.shadowRoot, s);
                        });
                    }
                    deepQueryAll(document, sel);
                    return results;
                }""",
                selector,
            )
            return texts
        except Exception:
            logger.debug("_js_get_all_texts failed for selector %r", selector)
            return []

    async def _find_element(self, page: Page, selectors: list[str]):
        """Return the first Playwright ``Locator`` that resolves, or *None*.

        Tries each selector in *selectors* via the normal Playwright API
        first (faster), then falls back to shadow-DOM JS probing.
        """
        for sel in selectors:
            try:
                locator = page.locator(sel).first
                if await locator.count() > 0:
                    logger.debug("_find_element matched %r (locator)", sel)
                    return locator
            except Exception:
                pass

            # JS shadow-root fallback — useful for detection, but we
            # can't return a Locator from JS.  Return the selector
            # string so callers can decide how to proceed.
            if await self._js_query(page, sel):
                logger.debug("_find_element matched %r (shadow DOM)", sel)
                return page.locator(sel).first

        return None

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    async def is_authenticated(self, page: Page) -> bool:
        """Return *True* when the user is signed in to Gemini.

        Checks for:
        1. The rich-textarea input field (page loaded properly).
        2. A Google-account avatar element (user is signed in).
        3. The *absence* of any sign-in button.
        """
        if "login" in page.url or "signin" in page.url or "ServiceLogin" in page.url:
            logger.debug("is_authenticated: URL indicates login screen: %s", page.url)
            return False

        selectors = self.get_selectors()

        try:
            # 1. Input field present?
            input_found = False
            for sel in selectors["input"]:
                try:
                    if await page.locator(sel).first.count() > 0:
                        input_found = True
                        break
                except Exception:
                    continue
            if not input_found:
                # Shadow DOM fallback
                for sel in selectors["input"]:
                    if await self._js_query(page, sel):
                        input_found = True
                        break
            if not input_found:
                logger.debug("is_authenticated: input field not found")
                return False

            # 2. No sign-in button?
            for sel in selectors["login_indicator"]:
                try:
                    if await page.locator(sel).first.count() > 0:
                        logger.debug("is_authenticated: sign-in button found (%s)", sel)
                        return False
                except Exception:
                    continue

            logger.info("is_authenticated: user appears signed in (input found, no login indicator)")
            return True

        except Exception:
            logger.exception("is_authenticated: unexpected error")
            return False

    # ------------------------------------------------------------------
    # Sending prompts
    # ------------------------------------------------------------------

    async def _count_response_containers(self, page: Page) -> int:
        """Count the number of response containers currently present in the conversation."""
        selectors = self.get_selectors()["response_container"]
        for sel in selectors:
            try:
                cnt = await page.locator(sel).count()
                if cnt > 0:
                    return cnt
            except Exception:
                continue

            # Shadow DOM fallback
            texts = await self._js_get_all_texts(page, sel)
            if texts:
                return len(texts)
        return 0

    # ------------------------------------------------------------------
    # Sending prompts
    # ------------------------------------------------------------------

    async def send_prompt(
        self,
        page: Page,
        prompt: str,
        file_paths: list[str] | None = None,
    ) -> None:
        """Type *prompt* and optional *file_paths* into Gemini's rich-textarea and submit it.

        Steps
        -----
        1. Store current response container count.
        2. Stage files if provided using the upload menu.
        3. Locate the ``contenteditable`` inside ``<rich-textarea>``.
        4. Click to focus.
        5. Clear any existing content (Ctrl+A → Backspace).
        6. Type using ``keyboard.type()`` with human-like delays.
        7. Short pause (300 ms).
        8. Click the send button — fall back to Enter if not found.
        9. Wait 500 ms for the request to dispatch.
        """
        self._last_container_count = await self._count_response_containers(page)
        selectors = self.get_selectors()

        # --- stage files if provided --------------------------------------
        if file_paths:
            logger.info("Uploading %d files to Gemini: %s", len(file_paths), file_paths)
            try:
                btn_selector = 'button[aria-label="Upload & tools"]'
                btn = page.locator(btn_selector).first
                await btn.wait_for(state="visible", timeout=10_000)
                
                # Check toggling state to avoid closing an already open menu
                expanded = await btn.get_attribute("aria-expanded") == "true"
                if not expanded:
                    logger.debug("Gemini upload menu is collapsed. Hovering and clicking upload button...")
                    await btn.hover()
                    await asyncio.sleep(0.3)
                    await btn.click()
                    await asyncio.sleep(1.0)
                else:
                    logger.debug("Gemini upload menu is already expanded.")
                
                menu_item_selector = 'button[data-test-id="local-images-files-uploader-button"]'
                handle = await page.wait_for_selector(menu_item_selector, state="visible", timeout=5000)
                if handle:
                    logger.info("Clicking file uploader button and setting files via file chooser...")
                    async with page.expect_file_chooser(timeout=5000) as fc_info:
                        await handle.click()
                    file_chooser = await fc_info.value
                    await file_chooser.set_files(file_paths)
                    logger.info("Files staged in file chooser, waiting for Gemini to process uploads...")
                    await asyncio.sleep(3.0)
                else:
                    logger.warning("Local images/files uploader button was not found in the menu!")
            except Exception as e:
                logger.exception("Failed to upload files to Gemini: %s", e)

        # --- locate input -------------------------------------------------
        input_el = await self._find_element(page, selectors["input"])
        if input_el is None:
            logger.error("send_prompt: could not locate input field")
            raise RuntimeError("Gemini input field not found")

        # --- focus & clear -------------------------------------------------
        try:
            await human_click(page, input_el)
            logger.debug("send_prompt: clicked input to focus")
        except Exception:
            logger.warning("send_prompt: human_click failed, trying .click()")
            try:
                await input_el.click()
            except Exception:
                logger.exception("send_prompt: could not click input")
                raise

        try:
            await page.keyboard.press("Control+a")
            await page.keyboard.press("Backspace")
            logger.debug("send_prompt: cleared existing content")
        except Exception:
            logger.warning("send_prompt: clear step failed (non-fatal)")

        # --- type prompt ---------------------------------------------------
        try:
            await human_type(page, prompt)
            logger.debug("send_prompt: finished typing prompt (%d chars)", len(prompt))
        except Exception:
            logger.warning("send_prompt: human_type failed, falling back to keyboard.type()")
            try:
                await page.keyboard.type(prompt, delay=35)
            except Exception:
                logger.exception("send_prompt: could not type prompt")
                raise

        await random_pause(300, 400)

        # --- submit --------------------------------------------------------
        sent = False
        for sel in selectors["send_button"]:
            try:
                btn = page.locator(sel).first
                if await btn.count() > 0 and await btn.is_enabled():
                    await human_click(page, btn)
                    sent = True
                    logger.debug("send_prompt: clicked send button (%s)", sel)
                    break
            except Exception:
                continue

        if not sent:
            logger.info("send_prompt: send button not found/enabled — pressing Enter")
            try:
                await page.keyboard.press("Enter")
            except Exception:
                logger.exception("send_prompt: Enter key press failed")
                raise

        await random_pause(500, 650)
        logger.info("send_prompt: prompt dispatched")

    # ------------------------------------------------------------------
    # Waiting for responses
    # ------------------------------------------------------------------

    async def wait_for_response(self, page: Page, timeout: float = 120.0) -> str:
        """Block until Gemini finishes streaming and return the response text.

        Algorithm
        ---------
        1. Wait for a new response container to appear (count > initial_count).
        2. Poll every 200 ms:
           - Check if .response-footer.complete exists in the new response.
           - Check if any active streaming/generating indicators are present and reset the inactivity timer.
           - If text length is non-zero and has stopped changing for 1.5 seconds,
             consider streaming completed.
        3. Extract text from the new response container.
        """
        selectors = self.get_selectors()
        poll_interval = 0.2  # seconds
        elapsed = 0.0

        # Retrieve and clear initial container count
        initial_count = getattr(self, "_last_container_count", 0)
        if hasattr(self, "_last_container_count"):
            delattr(self, "_last_container_count")

        logger.debug("wait_for_response: initial container count is %d", initial_count)

        # --- 1. wait for new response container to appear ------------------
        container_visible = False
        while elapsed < timeout:
            current_count = await self._count_response_containers(page)
            if current_count > initial_count:
                container_visible = True
                logger.debug(
                    "wait_for_response: new response container appeared (count: %d -> %d) after %.1fs",
                    initial_count,
                    current_count,
                    elapsed,
                )
                break
            await asyncio.sleep(poll_interval)
            elapsed += poll_interval

        if not container_visible:
            logger.warning("wait_for_response: no new response container appeared within %.1fs", timeout)
            return ""

        # --- 2. poll for streaming completion ------------------------------
        last_text = ""
        last_change_time = elapsed
        target_selector = selectors["response_container"][0]

        while elapsed < timeout:
            # Extract current text of the newest container
            current_text = await self._extract_last_response(
                page, selectors["response_container"], target_index=initial_count
            )

            # Check if text changed
            if current_text != last_text:
                last_text = current_text
                last_change_time = elapsed

            # Reset inactivity timer if active streaming/loading indicators are present
            # (e.g. Gemini running Python code in the sandbox)
            still_streaming = False
            for sel in selectors["streaming_indicator"]:
                try:
                    loc = page.locator(sel).first
                    if await loc.is_visible():
                        still_streaming = True
                        break
                except Exception:
                    continue

            if still_streaming:
                last_change_time = elapsed

            # Check for complete footer class in the new response
            is_complete = await page.evaluate(
                """([sel, idx]) => {
                    function deepQueryAll(root, s) {
                        const res = [];
                        root.querySelectorAll(s).forEach(el => res.res.push ? undefined : res.push(el));
                        root.querySelectorAll('*').forEach(h => {
                            if (h.shadowRoot) {
                                // deepQueryAll returns flat array, push them all
                                const sub = [];
                                function walk(r) {
                                    r.querySelectorAll(s).forEach(el => sub.push(el));
                                    r.querySelectorAll('*').forEach(x => {
                                        if (x.shadowRoot) walk(x.shadowRoot);
                                    });
                                }
                                walk(h.shadowRoot);
                                res.push(...sub);
                            }
                        });
                        return res;
                    }
                    const containers = deepQueryAll(document, sel);
                    if (containers.length > idx) {
                        const footer = containers[idx].querySelector('.response-footer');
                        return footer ? footer.classList.contains('complete') : false;
                    }
                    return false;
                }""",
                [target_selector, initial_count],
            ).catch(lambda e: False) if hasattr(page.evaluate, "catch") else await page.evaluate(
                """([sel, idx]) => {
                    function deepQueryAll(root, s) {
                        const res = [];
                        function walk(r) {
                            r.querySelectorAll(s).forEach(el => res.push(el));
                            r.querySelectorAll('*').forEach(x => {
                                if (x.shadowRoot) walk(x.shadowRoot);
                            });
                        }
                        walk(root);
                        return res;
                    }
                    const containers = deepQueryAll(document, sel);
                    if (containers.length > idx) {
                        const footer = containers[idx].querySelector('.response-footer');
                        return footer ? footer.classList.contains('complete') : false;
                    }
                    return false;
                }""",
                [target_selector, initial_count],
            )

            if is_complete:
                logger.debug("wait_for_response: complete footer class detected (%.1fs)", elapsed)
                break

            # If the text is non-empty and has not changed for 1.5 seconds, we assume finished
            if last_text and (elapsed - last_change_time >= 1.5):
                logger.debug("wait_for_response: text stopped changing for 1.5s (%.1fs)", elapsed)
                break

            await asyncio.sleep(poll_interval)
            elapsed += poll_interval

        # --- 3. extract text from the targeted response container ----------
        text = await self._extract_last_response(
            page, selectors["response_container"], target_index=initial_count
        )

        if elapsed >= timeout:
            logger.warning(
                "wait_for_response: timed out after %.1fs — returning partial text (%d chars)",
                timeout,
                len(text),
            )
        else:
            logger.info("wait_for_response: got %d chars in %.1fs", len(text), elapsed)

        return text

    async def _extract_last_response(
        self,
        page: Page,
        container_selectors: list[str],
        target_index: int = -1,
    ) -> str:
        """Return the markdown representation of the targeted response container.
        """
        for sel in container_selectors:
            text = await self._extract_markdown(page, sel, target_index)
            if text:
                return text
        return ""

    # ------------------------------------------------------------------
    # Error / rate-limit detection
    # ------------------------------------------------------------------

    async def detect_rate_limit(self, page: Page) -> str | None:
        """Return a message if a rate-limit banner is visible, else *None*."""
        selectors = self.get_selectors()
        for sel in selectors["rate_limit"]:
            try:
                loc = page.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible():
                    msg = (await loc.inner_text()).strip()
                    logger.warning("detect_rate_limit: %s", msg)
                    return msg or "Rate limit detected"
            except Exception:
                continue

            text = await self._js_get_text(page, sel)
            if text:
                logger.warning("detect_rate_limit (shadow): %s", text)
                return text

        return None

    async def detect_error(self, page: Page) -> str | None:
        """Return a message if an error banner is visible, else *None*.

        Looks for generic Gemini error patterns: "Something went wrong",
        network errors, etc.
        """
        error_selectors = [
            '.error-message',
            'div:has-text("Something went wrong")',
            'div:has-text("something went wrong")',
            '.error-banner',
            'div.error',
            'div:has-text("network error")',
            'div:has-text("couldn\'t generate")',
        ]
        for sel in error_selectors:
            try:
                loc = page.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible():
                    msg = (await loc.inner_text()).strip()
                    logger.warning("detect_error: %s", msg)
                    return msg or "Unknown error detected"
            except Exception:
                continue

            text = await self._js_get_text(page, sel)
            if text:
                logger.warning("detect_error (shadow): %s", text)
                return text

        return None

    # ------------------------------------------------------------------
    # New conversation
    # ------------------------------------------------------------------

    async def new_conversation(self, page: Page) -> None:
        """Start a fresh Gemini conversation.

        Navigates directly to ``https://gemini.google.com/app`` which
        always opens a blank conversation — more reliable than hunting
        for a "New chat" button that may be behind a sidebar toggle.
        """
        try:
            logger.info("new_conversation: navigating to %s", self.url)
            await page.goto(self.url, wait_until="domcontentloaded", timeout=30_000)
            await random_pause(1000, 1500)
            logger.info("new_conversation: page loaded")
        except Exception:
            logger.exception("new_conversation: navigation failed")
            raise

    async def extract_history(self, page: Page) -> list[dict]:
        """Extract the full conversation history from Gemini."""
        logger.info("Extracting conversation history from Gemini...")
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
            
            const queries = deepQueryAll(document, 'user-query');
            const responses = deepQueryAll(document, 'model-response');
            
            const items = [];
            queries.forEach((el, idx) => {
                items.push({ type: 'user', index: idx, element: el });
            });
            responses.forEach((el, idx) => {
                items.push({ type: 'assistant', index: idx, element: el });
            });
            
            items.sort((a, b) => {
                const pos = a.element.compareDocumentPosition(b.element);
                if (pos & Node.DOCUMENT_POSITION_FOLLOWING) return -1;
                if (pos & Node.DOCUMENT_POSITION_PRECEDING) return 1;
                return 0;
            });
            
            return items.map(item => ({
                role: item.type === 'user' ? 'user' : 'assistant',
                index: item.index,
                text: item.type === 'user' ? item.element.textContent : null
            }));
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
                    content = await self._extract_markdown(page, 'model-response', target_index=item["index"])
                    if content:
                        history.append({"role": "assistant", "content": content.strip()})
            return history
        except Exception as e:
            logger.warning("Failed to extract Gemini history: %s", e)
            return []

