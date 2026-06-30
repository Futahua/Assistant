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
    async def send_prompt(
        self,
        page: Page,
        prompt: str,
        file_paths: list[str] | None = None,
    ) -> None:
        """Type and submit *prompt* and optional file attachments to the chat interface."""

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

    @abstractmethod
    async def extract_history(self, page: Page) -> list[dict]:
        """Extract the full conversation history currently loaded in the chat UI.

        Returns:
            A list of dicts: [{"role": "user" | "assistant", "content": str}]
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

    async def _extract_markdown(
        self,
        page: Page,
        selector: str,
        target_index: int = -1,
    ) -> str:
        """Extract response element and convert its HTML to Markdown.

        Pierces shadow DOM and handles links, tables, lists, and code blocks.
        """
        js_code = """
        ([selector, targetIndex]) => {
            function deepQueryAll(root, s) {
                const results = [];
                root.querySelectorAll(s).forEach(el => results.push(el));
                root.querySelectorAll('*').forEach(h => {
                    if (h.shadowRoot) results.push(...deepQueryAll(h.shadowRoot, s));
                });
                return results;
            }

            const containers = deepQueryAll(document, selector);
            if (!containers || containers.length === 0) return null;
            
            let container = null;
            if (targetIndex >= 0 && targetIndex < containers.length) {
                container = containers[targetIndex];
            } else {
                container = containers[containers.length - 1];
            }
            
            if (!container) return null;
            
            function nodeToMarkdown(node, indentLevel = 0) {
                if (!node) return "";
                
                if (node.nodeType === Node.TEXT_NODE) {
                    const parentEl = node.parentElement;
                    const inCode = parentEl && (parentEl.closest('pre') || parentEl.closest('code'));
                    if (inCode) {
                        return node.textContent;
                    }
                    return node.textContent.replace(/\\s+/g, ' ');
                }
                
                if (node.nodeType !== Node.ELEMENT_NODE) {
                    return "";
                }
                
                const tag = node.tagName.toLowerCase();
                const indent = "  ".repeat(indentLevel);
                
                function processChildren(innerNode, childIndent = indentLevel) {
                    let text = "";
                    for (let child of innerNode.childNodes) {
                        text += nodeToMarkdown(child, childIndent);
                    }
                    if (innerNode.shadowRoot) {
                        for (let child of innerNode.shadowRoot.childNodes) {
                            text += nodeToMarkdown(child, childIndent);
                        }
                    }
                    return text;
                }
                
                switch (tag) {
                    case 'p':
                        return processChildren(node) + "\\n\\n";
                        
                    case 'strong':
                    case 'b':
                        return "**" + processChildren(node) + "**";
                        
                    case 'em':
                    case 'i':
                        return "*" + processChildren(node) + "*";
                        
                    case 'code':
                        const isBlock = node.parentNode && node.parentNode.tagName.toLowerCase() === 'pre';
                        if (isBlock) {
                            return processChildren(node);
                        }
                        return "`" + processChildren(node) + "`";
                        
                    case 'pre':
                        const codeNode = node.querySelector('code');
                        const codeText = codeNode ? codeNode.textContent : node.textContent;
                        let lang = "";
                        if (codeNode) {
                            for (let cls of codeNode.classList) {
                                if (cls.startsWith('language-')) {
                                    lang = cls.replace('language-', '');
                                    break;
                                }
                            }
                        }
                        return "\\n```" + lang + "\\n" + codeText.trim() + "\\n```\\n\\n";
                        
                    case 'h1':
                    case 'h2':
                    case 'h3':
                    case 'h4':
                    case 'h5':
                    case 'h6':
                        const lvl = parseInt(tag[1]);
                        return "\\n" + "#".repeat(lvl) + " " + processChildren(node).trim() + "\\n\\n";
                        
                    case 'a':
                        let href = node.getAttribute('href');
                        let text = processChildren(node).trim();
                        if (href) {
                            if (href.startsWith('/')) {
                                href = window.location.origin + href;
                            }
                            return "[" + text + "](" + href + ")";
                        }
                        return text;
                        
                    case 'ul':
                        let ulContent = "";
                        for (let child of node.childNodes) {
                            if (child.nodeType === Node.ELEMENT_NODE && child.tagName.toLowerCase() === 'li') {
                                ulContent += indent + "- " + nodeToMarkdown(child, indentLevel + 1).trim() + "\\n";
                            } else if (child.nodeType === Node.ELEMENT_NODE) {
                                ulContent += nodeToMarkdown(child, indentLevel);
                            }
                        }
                        return ulContent + (indentLevel === 0 ? "\\n" : "");
                        
                    case 'ol':
                        let olContent = "";
                        let index = 1;
                        for (let child of node.childNodes) {
                            if (child.nodeType === Node.ELEMENT_NODE && child.tagName.toLowerCase() === 'li') {
                                olContent += indent + index + ". " + nodeToMarkdown(child, indentLevel + 1).trim() + "\\n";
                                index++;
                            } else if (child.nodeType === Node.ELEMENT_NODE) {
                                olContent += nodeToMarkdown(child, indentLevel);
                            }
                        }
                        return olContent + (indentLevel === 0 ? "\\n" : "");
                        
                    case 'li':
                        return processChildren(node, indentLevel).trim();
                        
                    case 'blockquote':
                        const quoteText = processChildren(node).trim();
                        return "\\n" + quoteText.split('\\n').map(l => "> " + l).join('\\n') + "\\n\\n";
                        
                    case 'br':
                        return "\\n";
                        
                    case 'img':
                        const src = node.getAttribute('src');
                        if (src) {
                            let fullSrc = src;
                            if (src.startsWith('/')) {
                                fullSrc = window.location.origin + src;
                            }
                            return "\\n" + fullSrc + "\\n";
                        }
                        return "";
                        
                    case 'table':
                        let tableContent = "\\n";
                        const rows = Array.from(node.querySelectorAll('tr'));
                        let hasHeader = false;
                        
                        for (let i = 0; i < rows.length; i++) {
                            const row = rows[i];
                            const cells = Array.from(row.querySelectorAll('th, td'));
                            if (cells.length === 0) continue;
                            
                            const isHeader = cells.some(c => c.tagName.toLowerCase() === 'th') || i === 0;
                            const cellTexts = cells.map(cell => {
                                return nodeToMarkdown(cell).replace(/\\n/g, ' ').trim();
                            });
                            
                            tableContent += "| " + cellTexts.join(" | ") + " |\\n";
                            
                            if (isHeader && !hasHeader) {
                                tableContent += "| " + cells.map(() => "---").join(" | ") + " |\\n";
                                hasHeader = true;
                            }
                        }
                        return tableContent + "\\n";
                        
                    default:
                        return processChildren(node);
                }
            }
            
            return nodeToMarkdown(container).trim();
        }
        """
        try:
            markdown = await page.evaluate(js_code, [selector, target_index])
            return markdown or ""
        except Exception as e:
            logger.warning("[%s] _extract_markdown failed: %s", self.provider, e)
            return ""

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
