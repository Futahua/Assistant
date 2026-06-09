"""Workflow planner — decomposes prompts into multi-step plans with replanning."""

from __future__ import annotations

import json
import logging
import re as _re
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

MAX_STEPS = 8
MAX_REPLANS = 3


@dataclass
class WorkflowStep:
    id: str
    action: str
    params: dict = field(default_factory=dict)


@dataclass
class WorkflowPlan:
    steps: list[WorkflowStep]
    confidence: float = 0.0


@dataclass
class WorkflowContext:
    outputs: dict[str, Any] = field(default_factory=dict)


async def plan_workflow(
    user_message: str,
    browser_mgr: Any,
    model_name: str | None = None,
) -> WorkflowPlan | None:
    """Ask the LLM to decompose a user message into a multi-step workflow plan.

    Returns None if the LLM decides single-mode routing is sufficient
    (falls back to TaskExecutor).
    """
    if not user_message or not user_message.strip():
        return None

    cfg = getattr(browser_mgr, "config", None)
    if not cfg:
        return None

    planner_prompt = (
        "You are a workflow planner. Decompose the user's request into steps.\n\n"
        "Available step actions:\n"
        '- "search" — web search for current information\n'
        '- "extract" — fetch and extract content from a URL\n'
        '- "browse" — full interactive browser agent (login, forms, multi-page)\n'
        '- "web_llm" — query a web LLM (chatgpt, gemini, claude, deepseek). Params: provider, input\n'
        '- "answer" — produce final response from accumulated context\n\n'
        "Rules:\n"
        "- Use named step IDs like 'search_news' or 'extract_article'\n"
        "- Reference previous step outputs by their ID in params.input\n"
        "- Keep it simple: prefer 2-4 steps\n"
        "- If the request can be answered without live web, return a 1-step plan with action 'answer'\n\n"
        "Response format — ONLY valid JSON, no markdown:\n"
        '{"plan": [{"id": "step1", "action": "search", "params": {"query": "..."}}, ...], "confidence": 0.0-1.0}\n\n'
        f"User message: {user_message}"
    )

    try:
        from .opencode_client import OpenCodeClient

        client = OpenCodeClient.from_config(cfg, model_name)
        messages = await client.complete(
            planner_prompt,
            timeout=30,
            poll_count=15,
            poll_interval=1.0,
        )
    except Exception as e:
        logger.warning("Workflow planner LLM call failed: %s", e)
        return None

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
                    steps_data = parsed.get("plan", [])
                    if not isinstance(steps_data, list) or len(steps_data) == 0:
                        continue
                    steps = []
                    for s in steps_data[:MAX_STEPS]:
                        step_id = str(s.get("id", f"step_{len(steps)}"))
                        action = str(s.get("action", "answer"))
                        params = s.get("params", {})
                        if not isinstance(params, dict):
                            params = {}
                        steps.append(WorkflowStep(id=step_id, action=action, params=params))
                    if not steps:
                        continue
                    confidence = float(parsed.get("confidence", 0.7))
                    if len(steps) == 1 and steps[0].action == "answer":
                        return WorkflowPlan(steps=steps, confidence=confidence)
                    if confidence >= 0.6:
                        return WorkflowPlan(steps=steps, confidence=confidence)
    except Exception as e:
        logger.warning("Workflow plan parse failed: %s", e)

    return None


async def replan(
    context: WorkflowContext,
    remaining_steps: list[WorkflowStep],
    browser_mgr: Any,
    model_name: str | None = None,
) -> dict:
    """Ask the LLM whether to continue or stop, given current context.

    Returns:
      {"decision": "continue", "plan": [more WorkflowStep dicts]}
      {"decision": "enough", "summary": "final answer text"}
    """
    completed_summary = "\n".join(
        f"  [{sid}]: {str(out)[:200]}"
        for sid, out in context.outputs.items()
    ) or "  (no steps completed yet)"

    remaining_summary = "\n".join(
        f"  [{s.id}] {s.action}" for s in remaining_steps
    ) or "  (no remaining steps)"

    replanner_prompt = (
        "You are a replanning engine. A multi-step workflow is in progress.\n\n"
        "Completed steps with outputs:\n"
        f"{completed_summary}\n\n"
        "Remaining planned steps:\n"
        f"{remaining_summary}\n\n"
        "Decide: is enough information gathered to produce the final answer?\n\n"
        'If YES, respond with: {"decision": "enough", "summary": "final answer here"}\n'
        'If NO, respond with: {"decision": "continue", "plan": [next step dicts]}\n\n'
        "Only return valid JSON — no markdown."
    )

    try:
        from .opencode_client import OpenCodeClient

        cfg = getattr(browser_mgr, "config", None)
        if not cfg:
            return {"decision": "continue", "plan": []}
        client = OpenCodeClient.from_config(cfg, model_name)
        messages = await client.complete(
            replanner_prompt,
            timeout=30,
            poll_count=15,
            poll_interval=1.0,
        )
    except Exception as e:
        logger.warning("Replanner LLM call failed: %s", e)
        return {"decision": "continue", "plan": []}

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
                    return json.loads(json_match.group())
    except Exception as e:
        logger.warning("Replanner response parse failed: %s", e)

    return {"decision": "continue", "plan": []}
