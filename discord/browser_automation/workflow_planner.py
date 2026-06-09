"""Agent-loop decision engine — decides the next step based on current context."""

from __future__ import annotations

import json
import logging
import re as _re
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

MAX_STEPS = 8


@dataclass
class WorkflowStep:
    action: str
    params: dict = field(default_factory=dict)


@dataclass
class WorkflowContext:
    outputs: list[str] = field(default_factory=list)
    last_result: str = ""
    step_count: int = 0


async def decide_next_step(
    context: WorkflowContext,
    browser_mgr: Any,
    model_name: str | None = None,
) -> WorkflowStep:
    """Decide the next action given the current context.

    Returns a WorkflowStep with action in:
      search | extract | browse | web_llm | answer
    """
    context_summary = f"Steps completed: {context.step_count} of {MAX_STEPS}\n"
    if context.outputs:
        context_summary += "Results from completed steps:\n"
        for i, out in enumerate(context.outputs, 1):
            context_summary += f"  Step {i}: {str(out)[:300]}\n"
    else:
        context_summary += "No steps completed yet.\n"
    context_summary += f"\nOriginal user request: {context.last_result[:500]}\n"

    prompt = (
        "You are a workflow agent.\n\n"
        f"{context_summary}\n"
        "Choose the next action:\n"
        '- "search" — web search for current information. Params: query\n'
        '- "extract" — fetch and extract content from a URL. Params: url\n'
        '- "browse" — interactive browser agent for complex sites. Params: prompt\n'
        '- "web_llm" — ask ChatGPT/Gemini/Claude/DeepSeek. Params: provider, prompt\n'
        '- "answer" — final response to the user.\n\n'
        "Rules:\n"
        "- If steps_completed is 0, you CANNOT use answer. You must search, extract, browse, or web_llm\n"
        "- If steps_completed > 0, carefully read the results to decide if you have enough to answer\n"
        "- Answer in the user's language (Vietnamese, English, etc.)\n"
        "- Provide a complete, natural answer — don't list the steps you took\n\n"
        "Response format — ONLY valid JSON, no markdown:\n"
        '{"action": "search|extract|browse|web_llm|answer", "params": {...}}\n'
    )

    try:
        from .opencode_client import OpenCodeClient

        cfg = getattr(browser_mgr, "config", None)
        if not cfg:
            return WorkflowStep("answer", {"response": "No configuration available."})
        client = OpenCodeClient.from_config(cfg, model_name)
        messages = await client.complete(
            prompt,
            timeout=30,
            poll_count=15,
            poll_interval=1.0,
        )
    except Exception as e:
        logger.warning("Decide next step LLM call failed: %s", e)
        # Force a search with the user's original request as query
        return WorkflowStep("search", {"query": context.last_result})

    try:
        for msg in messages:
            info = msg.get("info", {})
            if info.get("role") != "assistant":
                continue
            for part in msg.get("parts", []):
                if part.get("type") != "text":
                    continue
                text = part.get("text", "").strip()
                json_match = _re.search(r"\{.*\}", text, _re.DOTALL)
                if json_match:
                    parsed = json.loads(json_match.group())
                    action = str(parsed.get("action", "answer"))
                    params = parsed.get("params", {})
                    if not isinstance(params, dict):
                        params = {}
                    return WorkflowStep(action=action, params=params)
    except Exception as e:
        logger.warning("Decision parse failed: %s", e)

    return WorkflowStep("search", {"query": context.last_result})
