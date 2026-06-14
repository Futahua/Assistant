"""The unified agent loop — one brain, any surface.

Given an objective and a SurfaceProvider (web, code, or desktop), this loop runs
the same perceive -> reason -> act -> observe cycle for ALL surfaces, using the
model-agnostic reason() core. A new surface needs NO new loop — just a provider.

This is the keystone of the spine: every cross-cutting concern (approval, memory,
telemetry, cancellation) is written ONCE here and inherited by every surface.

Kept deliberately small and readable. It reuses the proven decision pattern from
the web agent (reason -> parse JSON action -> dispatch), generalized to the
contract's Tool/Observation/ActionResult.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .contract import ActionResult, Observation, SurfaceProvider, Tool

# A reasoner is anything shaped like OpenCodeClient.reason: (system, user) -> text.
Reasoner = Callable[[str, str], "Awaitable[str]"]

# An approver gates destructive actions. Default = auto-approve (owner trust;
# zero-friction-security). A real one can prompt the Web UI / Discord.
Approver = Callable[[Tool, dict], "Awaitable[bool]"]


@dataclass
class StepTrace:
    """One step's observation -> decision -> outcome, as inspectable data.

    This is what makes the agent self-evidencing: every step records what it
    SAW, what it DECIDED, and what ACTUALLY happened — so a human (or a future
    reviewer agent) can verify the run instead of taking a summary on faith.
    """
    step: int
    surface: str
    saw: str                    # short digest of the observation
    decided_tool: str           # the action the model chose
    decided_params: dict        # with what params
    outcome_status: str         # what the action actually returned
    outcome_summary: str        # the real result line

    def to_message(self) -> dict:
        """A plain dict ready to broadcast to the Web UI (type 'agent_step')."""
        return {
            "type": "agent_step",
            "step": self.step,
            "surface": self.surface,
            "saw": self.saw,
            "tool": self.decided_tool,
            "params": self.decided_params,
            "status": self.outcome_status,
            "summary": self.outcome_summary,
        }


@dataclass
class LoopResult:
    status: str                 # "done" | "max_steps" | "error" | "cancelled"
    answer: str                 # final result text
    steps: int
    history: list[str] = field(default_factory=list)
    trace: list[StepTrace] = field(default_factory=list)


async def _auto_approve(tool: Tool, params: dict) -> bool:
    return True


def _parse_action(raw: str) -> dict:
    """Turn the model's raw text into {tool, params}. Same robust pattern the web
    agent uses: strip fences, parse JSON, else find the first object, else done."""
    s = re.sub(r"^```(?:json)?\s*", "", (raw or "").strip())
    s = re.sub(r"\s*```$", "", s).strip()
    for candidate in (s, None):
        try:
            if candidate is None:
                m = re.search(r"\{.*\}", s, re.DOTALL)
                if not m:
                    break
                candidate = m.group()
            parsed = json.loads(candidate)
            if isinstance(parsed, dict) and "tool" in parsed:
                parsed.setdefault("params", {})
                return parsed
        except Exception:
            continue
    return {"tool": "done", "params": {"result": (raw or "")[:300], "confidence": "low"}}


def _build_prompt(objective: str, obs: Observation, tools: list[Tool],
                  history: list[str]) -> tuple[str, str]:
    """One prompt builder for every surface."""
    tool_lines = "\n".join(f'  - {t.name}: {t.description}' for t in tools)
    system = (
        f"You are an agent acting on the '{obs.surface}' surface. Complete the "
        "objective by issuing ONE action at a time as a JSON object.\n"
        "Respond with ONLY a JSON object: {\"tool\": \"<name>\", \"params\": {...}}. "
        "No prose, no markdown.\n\n"
        "Available actions:\n" + tool_lines + "\n\n"
        "Use the 'done' action when the objective is met: "
        '{"tool": "done", "params": {"result": "<answer>"}}.'
    )
    hist = "\n".join(f"{i+1}. {h}" for i, h in enumerate(history[-10:])) or "None yet."
    user = (
        f"Objective: {objective}\n\n"
        f"Current state ({obs.surface}):\n{obs.summary_text[:6000]}\n\n"
        f"Recent actions:\n{hist}\n\n"
        "What is the single next action?"
    )
    return system, user


async def run_agent(
    objective: str,
    surface: SurfaceProvider,
    reason: Reasoner,
    *,
    max_steps: int = 12,
    approve: Approver | None = None,
    on_step: Callable[[str], Any] | None = None,
    on_trace: Callable[["StepTrace"], Any] | None = None,
) -> LoopResult:
    """Drive one surface to complete an objective. Surface-agnostic.

    on_step(str)          — simple progress line (legacy).
    on_trace(StepTrace)   — the RICH per-step record (saw/decided/outcome),
                            fired live as each step completes. The caller wires
                            this to the Web UI to stream the agent's narration.
                            The spine stays UI-agnostic; the caller owns delivery.
    """
    approve = approve or _auto_approve
    tools = {t.name: t for t in surface.tools()}
    history: list[str] = []
    trace: list[StepTrace] = []

    async def _emit(msg: str):
        history.append(msg)
        if on_step:
            try:
                res = on_step(msg)
                if hasattr(res, "__await__"):
                    await res
            except Exception:
                pass

    for step in range(1, max_steps + 1):
        obs = await surface.observe()
        system, user = _build_prompt(objective, obs, list(tools.values()), history)
        try:
            raw = await reason(system, user)
        except Exception as e:
            return LoopResult("error", f"reasoning failed: {e}", step, history, trace)

        action = _parse_action(raw)
        name = action.get("tool", "")
        params = action.get("params", {}) or {}
        saw = (obs.summary_text or "")[:160].replace("\n", " ")

        async def _record(out_status: str, out_summary: str):
            st = StepTrace(
                step=step, surface=obs.surface, saw=saw,
                decided_tool=name, decided_params=params,
                outcome_status=out_status, outcome_summary=out_summary[:160],
            )
            trace.append(st)
            # Stream the rich record live to whoever's watching (e.g. the Web UI).
            if on_trace:
                try:
                    res = on_trace(st)
                    if hasattr(res, "__await__"):
                        await res
                except Exception:
                    pass

        if name == "done":
            answer = params.get("result", "") or "(done, no result text)"
            await _record("done", answer)
            await _emit(f"done: {answer[:80]}")
            return LoopResult("done", answer, step, history, trace)

        tool = tools.get(name)
        if tool is None:
            await _record("invalid", f"unknown tool '{name}'")
            await _emit(f"invalid action '{name}' — retrying")
            continue

        # Cross-cutting safety: destructive actions gated once, here, for ALL surfaces.
        if tool.destructive and not await approve(tool, params):
            await _record("blocked", "not approved")
            await _emit(f"blocked (not approved): {name}")
            return LoopResult("cancelled", f"Action '{name}' was not approved.", step, history, trace)

        result: ActionResult = await tool.handler(None, params)
        await _record(result.status, result.summary)
        await _emit(f"{name} -> {result.status}: {result.summary[:80]}")
        if result.status == "cancelled":
            return LoopResult("cancelled", result.summary, step, history, trace)
        # A terminal tool (e.g. a delegated whole-task) finishes the objective on
        # success — no need to re-observe and keep looping.
        if tool.terminal and result.status == "ok":
            return LoopResult("done", result.summary, step, history, trace)

    return LoopResult("max_steps", "Reached step limit without finishing.", max_steps, history, trace)
