"""Research reflection — LLM-powered evidence assessor.

After every tool execution cycle, the runtime calls
:meth:`ResearchReflector.assess` to evaluate what is known, what remains
unknown, whether there are conflicts, and whether evidence is sufficient
to answer the user's query.

The ``reflection.sufficient`` flag is the primary finish gate — the
runtime terminates when it is ``True``.  Budget (max steps / time / LLM
calls) is the hard cap that overrides this.
"""

from __future__ import annotations

import json
import logging
import re as _re
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class Reflection:
    """Structured output from the reflector's assess() call."""

    known: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    confidence: float = 0.0
    sufficient: bool = False
    next_directions: list[str] = field(default_factory=list)

    def to_context(self) -> str:
        """Render as compact text for the brain's next propose() call."""
        parts: list[str] = []
        if self.known:
            parts.append("Known: " + "; ".join(self.known[:5]))
        if self.unknown:
            parts.append("Unknown: " + "; ".join(self.unknown[:5]))
        if self.conflicts:
            parts.append("Conflicts: " + "; ".join(self.conflicts[:3]))
        parts.append(f"Confidence: {self.confidence:.2f}")
        parts.append(f"Sufficient: {self.sufficient}")
        if self.next_directions:
            parts.append("Next: " + "; ".join(self.next_directions[:3]))
        return "\n".join(parts)


_REFLECT_PROMPT = """\
You are a research quality assessor. Given the user's original query and
all research evidence gathered so far, assess the current state.

## Original Query
{query}

## Research Evidence
{graph_context}

## Instructions
Evaluate:
1. What facts have been established?
2. What information is still missing to fully answer the query?
3. Are there any contradictions between sources?
4. Is the evidence SUFFICIENT to produce a complete, accurate answer?

Be strict about sufficiency:
- If the user asked for a specific provider analysis (e.g. "ask Gemini"),
  evidence is NOT sufficient until that provider has been called.
- If the user asked for a specific format (CSV, table), the raw data
  must be available to produce it.
- If the user asked in a specific language, that doesn't affect sufficiency
  (synthesis handles translation).

## Response Format — ONLY valid JSON, no markdown fences:
{{
  "known": ["fact 1", "fact 2"],
  "unknown": ["gap 1", "gap 2"],
  "conflicts": [],
  "confidence": 0.7,
  "sufficient": false,
  "next_directions": ["what to do next"]
}}
"""


class ResearchReflector:
    """LLM reflector that assesses research evidence quality."""

    def __init__(self, browser_mgr: Any, model_name: str | None = None) -> None:
        self.browser_mgr = browser_mgr
        self.model_name = model_name
        self._llm_calls = 0

    @property
    def llm_calls_used(self) -> int:
        return self._llm_calls

    async def assess(self, query: str, graph_context: str) -> Reflection:
        """Assess the current research state.

        On LLM failure, returns ``Reflection(sufficient=False)`` so the
        loop keeps running (budget is the hard cap).
        """
        prompt = _REFLECT_PROMPT.format(
            query=query,
            graph_context=graph_context or "(no evidence yet)",
        )

        raw = await self._call_llm(prompt)
        if raw is None:
            logger.warning("Reflection LLM call failed — returning insufficient")
            return Reflection(sufficient=False, confidence=0.0)

        try:
            parsed = self._extract_json(raw)
            return Reflection(
                known=parsed.get("known", []),
                unknown=parsed.get("unknown", []),
                conflicts=parsed.get("conflicts", []),
                confidence=float(parsed.get("confidence", 0.0)),
                sufficient=bool(parsed.get("sufficient", False)),
                next_directions=parsed.get("next_directions", []),
            )
        except Exception as e:
            logger.warning("Reflection parse failed: %s — raw: %s", e, raw[:200])
            return Reflection(sufficient=False, confidence=0.0)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _call_llm(self, prompt: str) -> str | None:
        """Call the LLM via OpenCodeClient.  Returns raw text or None."""
        self._llm_calls += 1
        try:
            from .opencode_client import OpenCodeClient

            cfg = getattr(self.browser_mgr, "config", None)
            if not cfg:
                logger.error("No config on browser_mgr — cannot call LLM")
                return None

            client = OpenCodeClient.from_config(cfg, self.model_name)
            messages = await client.complete(
                prompt,
                timeout=60,
                poll_count=30,
                poll_interval=2.0,
            )

            for msg in messages:
                info = msg.get("info", {})
                if info.get("role") != "assistant":
                    continue
                for part in msg.get("parts", []):
                    if part.get("type") == "text":
                        return part.get("text", "").strip()
            return None

        except Exception as e:
            logger.warning("Reflection LLM call failed: %s", e)
            return None

    @staticmethod
    def _extract_json(text: str) -> dict:
        """Extract the first JSON object from *text*."""
        text = text.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            text = "\n".join(lines)

        match = _re.search(r"\{.*\}", text, _re.DOTALL)
        if match:
            return json.loads(match.group())
        raise ValueError("No JSON object found in reflection response")
