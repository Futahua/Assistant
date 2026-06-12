"""Workflow executor — thin orchestrator over AgentRuntime.

This module preserves the public interface expected by ``main.py``:
    WorkflowExecutor(browser_mgr, model_name).execute(prompt, progress_callback)

Internally it delegates entirely to :class:`AgentRuntime`.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Coroutine

from .agent_runtime import AgentRuntime

logger = logging.getLogger(__name__)


class WorkflowExecutor:
    """Thin wrapper that wires AgentRuntime to the existing main.py interface."""

    def __init__(
        self,
        browser_mgr: Any,
        model_name: str | None = None,
    ) -> None:
        self.browser_mgr = browser_mgr
        self.model_name = model_name

    async def execute(
        self,
        initial_prompt: str,
        progress_callback: Callable[[str, str], Coroutine] | None = None,
    ) -> str:
        """Run the research workflow and return the final answer.

        ``progress_callback`` receives ``(emoji, status_text)`` before
        each tool execution step, matching the interface used by main.py's
        ``on_progress`` handler.
        """
        runtime = AgentRuntime(
            browser_mgr=self.browser_mgr,
            model_name=self.model_name,
        )
        logger.info(
            "WorkflowExecutor starting research workflow %s for: %s",
            runtime.workflow_id,
            initial_prompt[:80],
        )
        result = await runtime.run(initial_prompt, progress_callback)
        logger.info(
            "WorkflowExecutor finished workflow %s — %d steps, %d nodes, answer=%d chars",
            runtime.workflow_id,
            runtime.budget.steps_used,
            runtime.graph.node_count(),
            len(result),
        )
        return result
