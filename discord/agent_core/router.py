"""The router — one door to every surface.

Given a plain-English request, decide which surface should handle it (web / code
/ desktop), then run the unified loop on that surface. This is the user-facing
half of the spine: you say what you want once, and it lands on the right hand —
you never specify "use the browser" or "use the code engine".

Decision = a cheap keyword fast-path for obvious cases, falling back to a single
reason() classification call for ambiguous ones. Same model-agnostic core.
"""

from __future__ import annotations

import re
from typing import Any, Awaitable, Callable

from .contract import Surface, SurfaceProvider
from .loop import LoopResult, Reasoner, run_agent

# Obvious-signal keywords. If a request clearly matches one surface, skip the LLM.
_WEB_HINTS = re.compile(
    r"\b(search|google|browse|website|url|http|online|look up|navigate|web|"
    r"download|sign in|log ?in|youtube|amazon|price of)\b", re.I)
_CODE_HINTS = re.compile(
    r"\b(file|folder|directory|read|write|edit|patch|create a file|delete|"
    r"run|command|shell|script|code|function|repo|git|install|grep|search files)\b", re.I)
_DESKTOP_HINTS = re.compile(
    r"\b(open the app|desktop|settings app|window|click on screen|"
    r"native app|taskbar|start menu)\b", re.I)

# A named native app is a DECISIVE desktop signal — it should win even when a
# generic verb like "write"/"open" also trips the web/code hints (e.g. "open
# Notepad and write a haiku" is desktop, not code). Keep this list to apps that
# are unambiguously desktop programs, not browsers (a browser request is web).
_DESKTOP_APPS = re.compile(
    r"\b(notepad|file explorer|windows explorer|paint|calculator|wordpad|"
    r"control panel|task manager|settings app|sticky notes|snipping tool|"
    r"powerpoint|excel|word|outlook|obsidian|notion app)\b", re.I)


def _keyword_route(request: str) -> Surface | None:
    """Fast, model-free routing for obvious requests. None if ambiguous."""
    # A named native app overrides everything else — decisive desktop signal.
    if _DESKTOP_APPS.search(request):
        return "desktop"
    w = bool(_WEB_HINTS.search(request))
    c = bool(_CODE_HINTS.search(request))
    d = bool(_DESKTOP_HINTS.search(request))
    hits = [s for s, flag in (("web", w), ("code", c), ("desktop", d)) if flag]
    return hits[0] if len(hits) == 1 else None


async def _llm_route(request: str, reason: Reasoner, available: list[Surface]) -> Surface:
    """Ask the model which surface fits. Falls back to the first available."""
    system = (
        "Classify which surface should handle the user's request. "
        "Reply with EXACTLY one word: " + " or ".join(available) + ".\n"
        "- web: anything on the internet / a website / search / online accounts.\n"
        "- code: files, folders, editing, running commands, scripts, repos.\n"
        "- desktop: controlling native Windows apps / the desktop UI."
    )
    try:
        raw = (await reason(system, f"Request: {request}")).strip().lower()
        for s in available:
            if s in raw:
                return s
    except Exception:
        pass
    return available[0]


async def route_and_run(
    request: str,
    surfaces: dict[Surface, SurfaceProvider],
    reason: Reasoner,
    *,
    max_steps: int = 12,
    on_step: Callable[[str], Any] | None = None,
    on_trace: Callable[[Any], Any] | None = None,
    approve: Callable | None = None,
) -> tuple[Surface, LoopResult]:
    """Pick the right surface for the request and run the unified loop on it.

    Returns (chosen_surface, result). `surfaces` is the set of live providers
    (e.g. {"web": WebSurface(...), "code": CodeSurface(...)}).
    """
    available = list(surfaces.keys())
    chosen = _keyword_route(request)
    if chosen not in surfaces:
        chosen = await _llm_route(request, reason, available)
    if chosen not in surfaces:
        chosen = available[0]

    if on_step:
        msg = f"routed to '{chosen}' surface"
        res = on_step(msg)
        if hasattr(res, "__await__"):
            await res

    result = await run_agent(
        request, surfaces[chosen], reason,
        max_steps=max_steps, on_step=on_step, on_trace=on_trace, approve=approve,
    )
    return chosen, result
