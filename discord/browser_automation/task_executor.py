"""TaskExecutor — routes prompts to search / extract / browse / answer tiers.

Ownership (per spec):
  TaskExecutor owns: routing, dispatch, fallback behavior
  TaskExecutor never directly manipulates Playwright objects (invariant 3).
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)


class TaskExecutor:
    """Peers search / extract / browse / answer as independent methods.

    Usage:
        executor = TaskExecutor(browser_mgr, model_name=MODEL_NAME)
        mode, result = await executor.execute(prompt)
    """

    def __init__(
        self,
        browser_mgr: Any,
        model_name: str | None = None,
    ) -> None:
        self.browser_mgr = browser_mgr
        self.model_name = model_name

    async def execute(self, prompt: str) -> tuple[str, str]:
        """Route ``prompt`` to the best mode and return ``(mode, result)``.

        Returns ``("answer", "")`` if the LLM decides the prompt doesn't need
        live web access, or if all tiers fail and fallback kicks in.
        """
        from .agent_controller import _browse_decision

        decision = await _browse_decision(prompt, self.browser_mgr, self.model_name)

        # "workflow" mode means multi-step agent-loop needed — pass through
        if decision.mode == "workflow":
            logger.info(
                "TaskExecutor mode=workflow confidence=%.2f reason=%s",
                decision.confidence, decision.reason,
            )
            return "workflow", ""

        handler_map = {
            "search": self.search,
            "extract": self.extract,
            "browse": self.browse,
            "answer": self.answer,
        }
        handler = handler_map.get(decision.mode, self.answer)

        logger.info(
            "TaskExecutor mode=%s confidence=%.2f reason=%s",
            decision.mode, decision.confidence, decision.reason,
        )

        if decision.confidence >= 0.85:
            result = await handler(prompt)
            logger.info("TaskExecutor result mode=%s len=%d", decision.mode, len(result))
            return decision.mode, result

        if decision.confidence >= 0.6:
            try:
                result = await handler(prompt)
                logger.info("TaskExecutor result mode=%s len=%d", decision.mode, len(result))
                return decision.mode, result
            except Exception as e:
                logger.warning(
                    "TaskExecutor %s failed (confidence=%.2f), falling back: %s",
                    decision.mode, decision.confidence, e,
                )
                return "answer", ""

        logger.info("TaskExecutor confidence %.2f below 0.6 threshold, falling back to answer", decision.confidence)
        return "answer", ""

    async def search(self, prompt: str) -> str:
        """Perform a web search and format results."""
        from .search_providers import web_search

        config = self.browser_mgr.config
        max_results = getattr(config, "agent_search_max_results", 5)
        results = await web_search(prompt, config, max_results=max_results)
        if not results:
            return "No search results found."

        lines = []
        for i, r in enumerate(results, 1):
            lines.append(f"{i}. **{r.title}**\n   {r.url}\n   {r.snippet}")
        return "\n\n".join(lines)

    async def extract(self, prompt: str) -> str:
        """Extract content from a URL in the prompt."""
        url_match = re.search(r"https?://\S+", prompt)
        if not url_match:
            return "No URL found in prompt to extract."
        url = url_match.group(0).rstrip(".,;:!?)")

        from .extract import extract_url

        config = self.browser_mgr.config
        max_chars = getattr(config, "agent_extract_max_chars", 5000)
        return await extract_url(url, max_chars=max_chars)

    async def browse(self, prompt: str) -> str:
        """Launch a full browser agent session via web_do()."""
        from .agent_controller import web_do

        return await web_do(
            prompt,
            self.browser_mgr,
            model_name=self.model_name,
        )

    async def answer(self, prompt: str) -> str:
        """No-op: return empty to let the normal chat handler respond."""
        return ""
