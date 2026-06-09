"""Workflow executor — agent-loop: decide → dispatch → observe → repeat."""

from __future__ import annotations

import logging
import re
from typing import Any

from .workflow_planner import WorkflowStep, WorkflowContext, decide_next_step, MAX_STEPS

logger = logging.getLogger(__name__)


class WorkflowExecutor:
    """Agent-loop executor: after each step, decide the next action."""

    def __init__(
        self,
        browser_mgr: Any,
        model_name: str | None = None,
    ) -> None:
        self.browser_mgr = browser_mgr
        self.model_name = model_name

    async def execute(self, initial_prompt: str) -> str:
        """Run the agent loop until answer or MAX_STEPS reached."""
        context = WorkflowContext()
        context.last_result = initial_prompt

        while context.step_count < MAX_STEPS:
            decision = await decide_next_step(context, self.browser_mgr, self.model_name)
            context.step_count += 1

            logger.info(
                "Agent step %d/%d: action=%s",
                context.step_count, MAX_STEPS, decision.action,
            )

            if decision.action == "answer":
                return decision.params.get("response", decision.params.get("prompt", ""))

            result = await self._dispatch(decision, context)
            context.outputs.append(result)
            context.last_result = result

        return context.last_result or "I reached the step limit without finding an answer."

    async def _dispatch(self, step: WorkflowStep, context: WorkflowContext) -> str:
        handler_map = {
            "search": self._search,
            "extract": self._extract,
            "browse": self._browse,
            "web_llm": self._web_llm,
        }
        handler = handler_map.get(step.action)
        if not handler:
            return f"Unknown action: {step.action}"
        try:
            return await handler(step, context)
        except Exception as e:
            logger.warning("Step %s failed: %s", step.action, e)
            return f"Step failed: {e}"

    async def _search(self, step: WorkflowStep, context: WorkflowContext) -> str:
        from .search_providers import web_search

        query = step.params.get("query", step.params.get("input", ""))
        if not query:
            query = context.last_result
        config = self.browser_mgr.config
        max_results = getattr(config, "agent_search_max_results", 5)
        results = await web_search(query, config, max_results=max_results)
        if not results:
            return "No search results found."

        lines = []
        for i, r in enumerate(results, 1):
            lines.append(f"{i}. **{r.title}**\n   {r.url}\n   {r.snippet}")
        return "\n\n".join(lines)

    async def _extract(self, step: WorkflowStep, context: WorkflowContext) -> str:
        from .extract import extract_url

        url = step.params.get("url", step.params.get("input", ""))
        if not url:
            url_match = re.search(r"https?://\S+", str(step.params))
            if url_match:
                url = url_match.group(0).rstrip(".,;:!?)")
        if not url:
            return "No URL found to extract."
        config = self.browser_mgr.config
        max_chars = getattr(config, "agent_extract_max_chars", 5000)
        return await extract_url(url, max_chars=max_chars)

    async def _browse(self, step: WorkflowStep, context: WorkflowContext) -> str:
        from .agent_controller import web_do

        prompt = step.params.get("prompt", step.params.get("input", "browse the web"))
        return await web_do(prompt, self.browser_mgr, model_name=self.model_name)

    async def _web_llm(self, step: WorkflowStep, context: WorkflowContext) -> str:
        provider = step.params.get("provider", "auto")
        prompt = step.params.get("prompt", step.params.get("input", ""))
        if not prompt:
            return "No prompt provided for web LLM."
        result = await self.browser_mgr.query(provider, prompt)
        if result.success:
            return result.response
        return f"Web LLM ({provider}) failed: {result.error}"
