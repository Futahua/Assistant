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
    context_summary = (
        f"Steps completed: {context.step_count}\n"
    )
    if context.outputs:
        context_summary += "Previous step results:\n"
        for i, out in enumerate(context.outputs, 1):
            context_summary += f"  Step {i}: {str(out)[:300]}\n"

    prompt = (
        "You are a workflow agent. Decide the next action.\n\n"
        f"{context_summary}\n"
        "Available actions:\n"
        '- "search" — web search. Params: query\n'
        '- "extract" — fetch a URL. Params: url\n'
        '- "browse" — interactive browser agent. Params: prompt\n'
        '- "web_llm" — query a web LLM. Params: provider, prompt\n'
        '- "answer" — final response. Params: response\n\n'
        "When answering:\n"
        "- Read all previous step results carefully\n"
        "- Provide a complete, natural response in the user's language\n"
        "- Don't list the steps themselves — just give the answer\n"
        "- If you need more info, pick a non-answer action\n\n"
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
        if context.last_result:
            return WorkflowStep("answer", {"response": context.last_result})
        return WorkflowStep("answer", {"response": "I encountered an error processing your request."})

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

    if context.last_result:
        return WorkflowStep("answer", {"response": context.last_result})
    return WorkflowStep("answer", {"response": "I couldn't find a good answer."})
