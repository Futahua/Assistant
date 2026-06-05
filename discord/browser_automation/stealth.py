"""Anti-detection helpers for Playwright browser sessions.

Provides stealth Chromium launch arguments, JavaScript patches to evade
common bot-detection techniques, and human-like interaction utilities.
"""

from __future__ import annotations

import asyncio
import logging
import random
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.async_api import Page

    from config import BrowserConfig

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Chromium launch arguments
# ---------------------------------------------------------------------------

STEALTH_ARGS: list[str] = [
    "--disable-blink-features=AutomationControlled",
    "--disable-infobars",
    "--disable-dev-shm-usage",
    "--disable-background-networking",
    "--disable-default-apps",
    "--disable-extensions",
    "--disable-sync",
    "--disable-translate",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-component-update",
    "--disable-domain-reliability",
    "--disable-features=AutofillServerCommunication",
    "--metrics-recording-only",
    "--mute-audio",
    "--hide-scrollbars",
    "--window-size=1920,1080",
    "--start-maximized",
]
"""Chromium flags that suppress automation-related signals."""

# ---------------------------------------------------------------------------
# Stealth JavaScript payload
# ---------------------------------------------------------------------------

STEALTH_JS: str = """
(() => {
    // ---- navigator.webdriver ------------------------------------------------
    Object.defineProperty(navigator, 'webdriver', {
        get: () => undefined,
        configurable: true,
    });

    // ---- navigator.plugins --------------------------------------------------
    const _plugins = [
        { name: 'Chrome PDF Plugin',       filename: 'internal-pdf-viewer',  description: 'Portable Document Format' },
        { name: 'Chrome PDF Viewer',       filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai', description: '' },
        { name: 'Native Client',           filename: 'internal-nacl-plugin', description: '' },
        { name: 'Chromium PDF Viewer',     filename: 'internal-pdf-viewer',  description: 'Portable Document Format' },
        { name: 'Microsoft Edge PDF Viewer', filename: 'internal-pdf-viewer', description: 'Portable Document Format' },
    ];

    const pluginArray = Object.create(PluginArray.prototype);
    _plugins.forEach((p, i) => {
        const plugin = Object.create(Plugin.prototype);
        Object.defineProperties(plugin, {
            name:        { get: () => p.name },
            filename:    { get: () => p.filename },
            description: { get: () => p.description },
            length:      { get: () => 0 },
        });
        Object.defineProperty(pluginArray, i, { value: plugin, enumerable: true });
    });
    Object.defineProperty(pluginArray, 'length', { get: () => _plugins.length });
    Object.defineProperty(navigator, 'plugins', { get: () => pluginArray, configurable: true });

    // ---- navigator.languages ------------------------------------------------
    Object.defineProperty(navigator, 'languages', {
        get: () => ['en-US', 'en'],
        configurable: true,
    });

    // ---- chrome.runtime -----------------------------------------------------
    if (!window.chrome) { window.chrome = {}; }
    if (!window.chrome.runtime) {
        window.chrome.runtime = {
            connect:        () => {},
            sendMessage:    () => {},
            onMessage:      { addListener: () => {}, removeListener: () => {}, hasListeners: () => false },
            onConnect:      { addListener: () => {}, removeListener: () => {}, hasListeners: () => false },
            getManifest:    () => ({}),
            getURL:         (path) => `chrome-extension://placeholder/${path}`,
            id:             'placeholder',
        };
    }

    // ---- Permissions.query (notifications) ----------------------------------
    const _origQuery = Permissions.prototype.query;
    Permissions.prototype.query = function (parameters) {
        if (parameters.name === 'notifications') {
            return Promise.resolve({ state: Notification.permission });
        }
        return _origQuery.call(this, parameters);
    };
})();
"""

# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


async def apply_stealth(page: Page) -> None:
    """Inject the stealth JavaScript into *page* via ``add_init_script``.

    This should be called **before** any navigation so the patches are
    applied to every frame the page loads.
    """
    await page.add_init_script(STEALTH_JS)
    logger.debug("Stealth JS injected into page %s", page.url)


async def random_pause(*args, **kwargs) -> None:
    """Sleep for a random duration, ignoring leading non-numeric arguments (like page) if present."""
    min_ms = kwargs.get("min_ms")
    max_ms = kwargs.get("max_ms")

    # Extract all numeric positional arguments
    num_args = [a for a in args if isinstance(a, (int, float))]

    if min_ms is None:
        min_ms = num_args[0] if len(num_args) > 0 else 200
    if max_ms is None:
        max_ms = num_args[1] if len(num_args) > 1 else 800

    delay = random.randint(int(min_ms), int(max_ms)) / 1000.0
    await asyncio.sleep(delay)


async def human_type(
    page: Page,
    *args,
    config: BrowserConfig | None = None,
    **kwargs,
) -> None:
    """Type text with human-like delays.

    Supports two signatures:
      1. human_type(page, text) -> Types text in currently focused element.
      2. human_type(page, selector, text) -> Clicks/focuses selector, then types.
    """
    selector = None
    text = ""

    if len(args) == 1:
        # human_type(page, text)
        text = args[0]
    elif len(args) >= 2:
        # human_type(page, selector, text)
        selector = args[0]
        text = args[1]
    else:
        selector = kwargs.get("selector")
        text = kwargs.get("text", "")

    if selector is not None:
        if isinstance(selector, str):
            await page.click(selector)
        elif hasattr(selector, "click"):
            await selector.click()
        await random_pause(100, 300)

    delay_min = config.typing_delay_min if config else 30
    delay_max = config.typing_delay_max if config else 80

    for idx, char in enumerate(text):
        await page.keyboard.type(char, delay=0)
        delay_ms = random.randint(delay_min, delay_max)
        await asyncio.sleep(delay_ms / 1000.0)

        # Occasional longer pause to mimic natural typing rhythm
        if idx > 0 and idx % random.randint(8, 15) == 0:
            await asyncio.sleep(random.randint(150, 250) / 1000.0)

    logger.debug("Typed %d chars", len(text))


async def human_click(page: Page, selector: str | object) -> None:
    """Click an element, supporting both CSS selector strings and Playwright Locators/ElementHandles."""
    await random_pause(80, 250)
    if isinstance(selector, str):
        await page.click(selector)
    elif hasattr(selector, "click"):
        await selector.click()
    else:
        logger.warning("human_click called with unknown selector type: %s", type(selector))
        # Fallback
        await page.click(str(selector))
    logger.debug("Clicked '%s'", selector)
