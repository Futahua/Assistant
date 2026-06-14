"""agent_core — the surface-agnostic spine.

One Action/Observation contract + (soon) one agent loop that drives the web
browser, the code engine, and the native desktop through the same reason() core.
"""

from .contract import (
    ActionResult,
    ActionStatus,
    Observation,
    Surface,
    SurfaceProvider,
    Tool,
)

__all__ = [
    "ActionResult",
    "ActionStatus",
    "Observation",
    "Surface",
    "SurfaceProvider",
    "Tool",
]
