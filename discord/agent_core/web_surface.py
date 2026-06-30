"""WebSurface — the browser, expressed in the unified contract.

A thin, additive adapter: it re-presents the EXISTING web agent's tools
(navigate/click/type/...) and its accessibility-tree observation as the shared
Tool/Observation contract, so the unified loop can drive the browser exactly
like any other surface. It does NOT modify the web agent — agent_controller's
TOOLS dict and web_do loop keep working unchanged. This wrapper only *translates*.

Verified shapes it adapts (agent_controller.py):
  - TOOLS: dict[str, ToolDefinition{name, description, handler}], handler is
    async (page, params) -> str.
  - extract_accessibility_tree(page) -> str ; inject_refs(page) stamps refs.
"""

from __future__ import annotations

from typing import Any

from .contract import ActionResult, Observation, Tool

# Web actions that change the world in a hard-to-undo / outward-facing way would
# be marked destructive so the loop can gate them. For the browser, raw nav/click
# aren't inherently destructive — destructiveness is better judged per-target
# later (e.g. a "Buy now" button). Start with none flagged; refine in step 5.
_WEB_DESTRUCTIVE: set[str] = set()


class WebSurface:
    """Wraps a live BrowserManager (+ its agent page) as a SurfaceProvider.

    `name` satisfies the SurfaceProvider protocol. The browser_mgr is the same
    object web_do uses; we read its agent page for observation and pass it to the
    existing tool handlers for action.
    """

    name = "web"

    def __init__(self, browser_mgr: Any) -> None:
        self._mgr = browser_mgr
        self._page = None  # resolved lazily from the manager's agent page

    async def _ensure_page(self):
        if self._page is None or getattr(self._page, "is_closed", lambda: True)():
            # get_agent_page is how web_do obtains its working page.
            self._page = await self._mgr.get_agent_page("")
        return self._page

    async def observe(self) -> Observation:
        # Reuse the web agent's own perception: stamp refs, read the AX tree.
        from browser_automation.agent_controller import (
            extract_accessibility_tree,
            inject_refs,
        )

        page = await self._ensure_page()
        try:
            await inject_refs(page)
            ax = await extract_accessibility_tree(page)
        except Exception as e:
            ax = ""
            return Observation(
                surface="web",
                summary_text="(failed to read page)",
                errors=[f"observe failed: {e}"],
                meta={"url": getattr(page, "url", "")},
            )

        url = getattr(page, "url", "")
        title = ""
        try:
            title = await page.title()
        except Exception:
            pass

        # The AX tree already embeds "ref=e<n>" labels; we keep the full tree as
        # the model's reasoning text and leave fine-grained element extraction to
        # the existing loop (which already parses refs out of the tree).
        return Observation(
            surface="web",
            summary_text=ax,
            elements={},  # refs live inline in summary_text (web convention)
            meta={"url": url, "title": title},
        )

    def tools(self) -> list[Tool]:
        from browser_automation.agent_controller import TOOLS

        out: list[Tool] = []
        for name, td in TOOLS.items():
            out.append(
                Tool(
                    name=name,
                    description=td.description,
                    surface="web",
                    handler=self._make_handler(td.handler),
                    destructive=name in _WEB_DESTRUCTIVE,
                )
            )
        return out

    def _make_handler(self, web_handler):
        """Adapt a web handler `async (page, params) -> str` to the contract
        `async (ctx, params) -> ActionResult`."""

        async def _handler(ctx, params: dict) -> ActionResult:
            page = await self._ensure_page()
            try:
                result = web_handler(page, params or {})
                # web handlers are async; await if needed
                if hasattr(result, "__await__"):
                    result = await result
                text = "" if result is None else str(result)
                if text.startswith("ERROR"):
                    return ActionResult.error(text)
                if text == "CANCELLED":
                    return ActionResult(status="cancelled", summary="cancelled")
                return ActionResult.ok(text)
            except Exception as e:
                return ActionResult.error(f"{type(e).__name__}: {e}")

        return _handler
