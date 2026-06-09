"""Workflow executor — runs multi-step plans with replanning."""

from __future__ import annotations

import logging
import re
from typing import Any

from .workflow_planner import WorkflowPlan, WorkflowContext, WorkflowStep, replan, MAX_STEPS, MAX_REPLANS

logger = logging.getLogger(__name__)


class WorkflowExecutor:
    """Executes a WorkflowPlan step by step, with periodic replanning.

    Ownership:
      - WorkflowExecutor owns: step dispatch, context management, replan loop
      - Never directly manipulates Playwright objects
      - web_llm steps are text-only (no tools, no planning, no recursion)
    """

    def __init__(
        self,
        browser_mgr: Any,
        model_name: str | None = None,
    ) -> None:
        self.browser_mgr = browser_mgr
        self.model_name = model_name

    async def execute(self, plan: WorkflowPlan) -> str:
        """Execute a workflow plan, returning the final response string."""
        context = WorkflowContext()
        total_steps = 0
        replan_count = 0
        remaining = list(plan.steps)
        checkpoint_interval = 2

        while remaining and total_steps < MAX_STEPS:
            step = remaining.pop(0)
            total_steps += 1
            logger.info(
                "Workflow step %d/%d: id=%s action=%s",
                total_steps, MAX_STEPS, step.id, step.action,
            )

            result = await self._dispatch(step, context)
            context.outputs[step.id] = result

            if step.action in ("answer",):
                return result

            if total_steps % checkpoint_interval == 0 and remaining:
                if replan_count >= MAX_REPLANS:
                    logger.info("Max replans (%d) reached, continuing with remaining steps", MAX_REPLANS)
                    continue
                replan_count += 1
                decision = await replan(context, remaining, self.browser_mgr, self.model_name)
                if decision.get("decision") == "enough":
                    summary = decision.get("summary", "").strip()
                    if summary:
                        return summary
                    return result
                elif decision.get("decision") == "continue":
                    new_steps = decision.get("plan", [])
                    if new_steps:
                        logger.info("Replan added %d new steps", len(new_steps))
                        for s in new_steps[: MAX_STEPS - total_steps]:
                            remaining.append(
                                WorkflowStep(
                                    id=str(s.get("id", f"replan_{replan_count}_{len(remaining)}")),
                                    action=str(s.get("action", "search")),
                                    params=s.get("params", {}),
                                )
                            )

        # Produce final answer from accumulated context
        if context.outputs:
            lines = []
            for sid, out in context.outputs.items():
                lines.append(f"[{sid}]: {str(out)[:500]}")
            return "\n\n".join(lines)

        return "I couldn't find an answer."

    async def _dispatch(self, step: WorkflowStep, context: WorkflowContext) -> str:
        """Route a single step to its handler."""
        handler_map = {
            "search": self._search,
            "extract": self._extract,
            "browse": self._browse,
            "web_llm": self._web_llm,
            "answer": self._answer,
        }
        handler = handler_map.get(step.action, self._answer)
        try:
            return await handler(step, context)
        except Exception as e:
            logger.warning("Workflow step %s (%s) failed: %s", step.id, step.action, e)
            return f"Step {step.id} failed: {e}"

    def _resolve_input(self, step: WorkflowStep, context: WorkflowContext) -> dict:
        """Resolve named references in params.input using context.outputs."""
        resolved = dict(step.params)
        input_ref = resolved.get("input")
        if isinstance(input_ref, str) and input_ref in context.outputs:
            resolved["input"] = context.outputs[input_ref]
        return resolved

    async def _search(self, step: WorkflowStep, context: WorkflowContext) -> str:
        """Perform a web search and return formatted results."""
        from .search_providers import web_search

        params = self._resolve_input(step, context)
        query = params.get("query", params.get("input", ""))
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
        """Extract content from a URL."""
        from .extract import extract_url

        params = self._resolve_input(step, context)
        url = params.get("url", params.get("input", ""))
        if not url:
            url_match = re.search(r"https?://\S+", str(params))
            if url_match:
                url = url_match.group(0).rstrip(".,;:!?)")
        if not url:
            return "No URL found to extract."
        config = self.browser_mgr.config
        max_chars = getattr(config, "agent_extract_max_chars", 5000)
        return await extract_url(url, max_chars=max_chars)

    async def _browse(self, step: WorkflowStep, context: WorkflowContext) -> str:
        """Launch a full browser agent session via web_do()."""
        from .agent_controller import web_do

        params = self._resolve_input(step, context)
        prompt = params.get("prompt", params.get("input", "browse the web"))
        return await web_do(
            prompt,
            self.browser_mgr,
            model_name=self.model_name,
        )

    async def _web_llm(self, step: WorkflowStep, context: WorkflowContext) -> str:
        """Query a web LLM (chatgpt/gemini/claude/deepseek).

        Constraint: text-only, no tools, no planning, no recursion.
        """
        params = self._resolve_input(step, context)
        provider = params.get("provider", "auto")
        prompt = params.get("prompt", params.get("input", ""))
        if not prompt:
            return "No prompt provided for web LLM."

        result = await self.browser_mgr.query(provider, prompt)
        if result.success:
            return result.response
        return f"Web LLM ({provider}) failed: {result.error}"

    async def _answer(self, step: WorkflowStep, context: WorkflowContext) -> str:
        """Return the final answer, using context if available."""
        params = self._resolve_input(step, context)
        prompt = params.get("prompt", params.get("input", ""))
        if prompt:
            return prompt
        if context.outputs:
            last_key = list(context.outputs.keys())[-1]
            return str(context.outputs[last_key])
        return ""
