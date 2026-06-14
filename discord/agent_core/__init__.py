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
from .loop import LoopResult, StepTrace, run_agent
from .router import route_and_run

__all__ = [
    "ActionResult",
    "ActionStatus",
    "Observation",
    "Surface",
    "SurfaceProvider",
    "Tool",
    "LoopResult",
    "StepTrace",
    "run_agent",
    "route_and_run",
]
