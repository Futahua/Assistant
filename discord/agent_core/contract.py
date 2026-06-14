"""The unified agent contract — the spine every surface plugs into.

This is the single shared vocabulary that lets ONE agent loop drive the web
browser, the code engine (Hermes), and (later) the native Windows desktop, all
through the same model-agnostic reason() core.

It is intentionally pure: only type definitions, no behavior, no I/O, no imports
of the surfaces themselves. Nothing here can break the running system; it is the
foundation other modules import, not the other way around.

The three real shapes it unifies (verified against the codebase):
  - web:     ToolDefinition{name,description,handler,schema} + accessibility tree
  - code:    Hermes ToolEntry{name,toolset,schema,handler} via registry.dispatch
  - desktop: (future) UIA tree + Win32 tools

See Assistant/UNIFIED_SPINE_DESIGN.md for the full design and build order.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Literal, Protocol, runtime_checkable


# A surface is "where the agent is acting" — one of these three worlds.
Surface = Literal["web", "code", "desktop"]


# ---------------------------------------------------------------------------
# Tool — one thing the agent can DO on a surface.
#
# Every action verb (click a button, edit a file, press a key) is a Tool. The
# same shape works for all surfaces, so the loop dispatches them identically.
# ---------------------------------------------------------------------------
@dataclass
class Tool:
    name: str
    """Stable action name, e.g. "click", "patch", "uia_invoke"."""

    description: str
    """One line the model reads to decide when to use it. Include a params hint."""

    surface: Surface
    """Which world this tool acts in — used for routing and telemetry."""

    handler: Callable[["ToolContext", dict], "Awaitable[ActionResult] | ActionResult"]
    """async (ctx, params) -> ActionResult. May be sync; the loop bridges it."""

    params_schema: dict | None = None
    """Optional JSON-schema of params (validation + a richer prompt hint)."""

    destructive: bool = False
    """True for irreversible/outward actions (buy/send/delete/move money).
    The loop routes these through human approval before dispatching — and only
    these, so routine actions never prompt the owner (zero-friction-security)."""

    terminal: bool = False
    """True if a SUCCESSFUL call of this tool completes the whole objective, so
    the loop should finish rather than re-observe and continue. Used by
    delegated surfaces (e.g. code: one code_task IS the entire job). Incremental
    tools (click, type) leave this False."""


# ---------------------------------------------------------------------------
# ActionResult — the single shape every tool returns.
#
# Whether a web click, a file edit, or a desktop keypress, the result looks the
# same, so retries / logging / memory / approval read ONE structure. This is the
# generalized form of the web agent's existing failure-classification helpers.
# ---------------------------------------------------------------------------
ActionStatus = Literal["ok", "error", "blocked", "cancelled", "needs_approval"]


@dataclass
class ActionResult:
    status: ActionStatus
    summary: str
    """Short human/log line describing what happened."""

    data: dict | None = None
    """Tool-specific payload — extracted text, a diff, a value read, etc."""

    ref: str | None = None
    """The element/file/symbol this acted on, for grounding + memory keys."""

    last_good_state: dict | None = None
    """Optional snapshot for recovery/backtracking."""

    @classmethod
    def ok(cls, summary: str, **kw: Any) -> "ActionResult":
        return cls(status="ok", summary=summary, **kw)

    @classmethod
    def error(cls, summary: str, **kw: Any) -> "ActionResult":
        return cls(status="error", summary=summary, **kw)


# ---------------------------------------------------------------------------
# Observation — what the agent SEES on a surface, as text the model reasons over.
#
# The web agent's accessibility tree is the prototype. A desktop UIA tree and a
# code-workspace summary produce the same shape, so one prompt-builder serves all.
# ---------------------------------------------------------------------------
@dataclass
class Observation:
    surface: Surface
    summary_text: str
    """The textual representation of the current state the model reasons over."""

    elements: dict[str, str] = field(default_factory=dict)
    """ref -> human description. The ref scheme is the unifier: web
    data-agent-ref (e1..eN) == desktop UIA AutomationId == code file/symbol handle."""

    meta: dict = field(default_factory=dict)
    """Context: url/title (web), cwd/file (code), window/app (desktop)."""

    errors: list[str] = field(default_factory=list)
    """Console errors, diagnostics, or blocked-reasons surfaced to the model."""

    image: bytes | None = None
    """OPTIONAL screenshot — only attached when text is insufficient (canvas,
    image-only widgets, native windows). The vision FALLBACK channel, not the
    primary perception path."""


# ---------------------------------------------------------------------------
# SurfaceProvider — what each world (web / code / desktop) implements.
#
# This is the only thing a new surface must provide: how to look, and what it
# can do. Register one of these and the shared loop can drive it — no new agent.
# ---------------------------------------------------------------------------
@runtime_checkable
class SurfaceProvider(Protocol):
    name: Surface

    async def observe(self) -> Observation:
        """Return the current textual observation of this surface."""
        ...

    def tools(self) -> list[Tool]:
        """Return the ToolSet this surface exposes to the agent."""
        ...
