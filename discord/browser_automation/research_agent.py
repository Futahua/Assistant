"""Research brain — LLM-powered intent proposer and answer synthesiser.

The brain is called by the runtime with the full research context and returns
*proposals* (assessment + recommended intents), **not actions**.  The runtime
validates every proposed intent against the transition table before execution.

Two entry points:
  - :meth:`ResearchBrain.propose` — assess evidence, recommend next intents
  - :meth:`ResearchBrain.synthesize_answer` — produce the final user-facing answer
"""

from __future__ import annotations

import json
import logging
import re as _re
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class ResearchProposal:
    """Structured output from the brain's propose() call."""

    enough_evidence: bool = False
    confidence: float = 0.0
    conflicts_found: bool = False
    gaps: list[str] = field(default_factory=list)
    research_directions: list[str] = field(default_factory=list)
    recommended_intents: list[str] = field(default_factory=list)
    intent_params: dict[str, dict] = field(default_factory=dict)
    reasoning: str = ""


# ---------------------------------------------------------------------------
# Prompt templates
# ---------------------------------------------------------------------------

_PROPOSE_PROMPT = """\
You are a research planning agent. Given the user's query, the current
research graph, the latest reflection, and remaining budget, decide what
to do next.

## User Query
{query}

## Research Graph (evidence gathered so far)
{graph_context}

## Latest Reflection
{reflection_context}

## Budget Remaining
Steps: {steps_remaining} | Time: {time_remaining}s | LLM calls: {llm_remaining}

## Available Intents
- SEARCH — web search for new information
- EXTRACT — fetch and parse a URL
- BROWSE — interactive browser agent for complex web tasks
- CALL_PROVIDER — query a web LLM (gemini, chatgpt, claude, deepseek)
- VERIFY — re-search to confirm a fact
- COMPARE — search for alternative sources to compare
- SUMMARIZE — synthesize gathered information
- REFLECT — assess what is known/unknown (done automatically)
- FINISH — produce final answer (only when evidence is sufficient)

## Instructions
1. Assess whether evidence is sufficient to answer the query.
2. If NOT sufficient, recommend 1-3 intents to gather more evidence.
3. For each intent, provide parameters (e.g. search query, URL, provider).
4. If the user explicitly asked to use a specific provider (gemini, chatgpt, etc.),\
 include CALL_PROVIDER in your recommendation.

## Response Format — ONLY valid JSON, no markdown fences:
{{
  "enough_evidence": false,
  "confidence": 0.3,
  "conflicts_found": false,
  "gaps": ["what is still unknown"],
  "research_directions": ["what to look into next"],
  "recommended_intents": ["SEARCH"],
  "intent_params": {{
    "SEARCH": {{"query": "search query here"}},
    "EXTRACT": {{"url": "https://..."}},
    "CALL_PROVIDER": {{"provider": "gemini", "prompt": "analysis prompt"}}
  }},
  "reasoning": "brief explanation"
}}
"""

_SYNTHESIZE_PROMPT = """\
You are a research synthesis agent. Using ALL the evidence gathered below,
produce a complete, natural, user-facing answer to the original query.

## Original Query
{query}

## Research Evidence
{evidence}

## Instructions
- Write the answer in the SAME LANGUAGE as the original query.
- If the user asked for a specific format (CSV, table, list), use it.
- Do NOT list your research steps — just give the final answer.
- Include relevant data, facts, and sources from the evidence.
- If evidence is contradictory, acknowledge it briefly.
- Be thorough but concise.
"""


class ResearchBrain:
    """LLM brain that proposes intents and synthesises answers."""

    def __init__(self, browser_mgr: Any, model_name: str | None = None) -> None:
        self.browser_mgr = browser_mgr
        self.model_name = model_name
        self._llm_calls = 0

    @property
    def llm_calls_used(self) -> int:
        return self._llm_calls

    async def propose(
        self,
        query: str,
        graph_context: str,
        reflection_context: str,
        budget_remaining: dict[str, Any],
    ) -> ResearchProposal:
        """Ask the LLM to assess evidence and recommend next intents.

        On parse failure, returns a safe default:
        - If early (few steps used): force SEARCH with the original query
        - If late (many steps used): force FINISH
        """
        prompt = _PROPOSE_PROMPT.format(
            query=query,
            graph_context=graph_context or "(no evidence yet)",
            reflection_context=reflection_context or "(no reflection yet)",
            steps_remaining=budget_remaining.get("steps", 0),
            time_remaining=int(budget_remaining.get("time", 0)),
            llm_remaining=budget_remaining.get("llm_calls", 0),
        )

        raw = await self._call_llm(prompt)
        if raw is None:
            return self._default_proposal(query, budget_remaining)

        try:
            parsed = self._extract_json(raw)
            return ResearchProposal(
                enough_evidence=bool(parsed.get("enough_evidence", False)),
                confidence=float(parsed.get("confidence", 0.0)),
                conflicts_found=bool(parsed.get("conflicts_found", False)),
                gaps=parsed.get("gaps", []),
                research_directions=parsed.get("research_directions", []),
                recommended_intents=parsed.get("recommended_intents", []),
                # The model sometimes returns intent_params as a LIST (or other
                # non-dict) instead of the expected {INTENT: {...}} map. Coerce to
                # a dict so downstream `.get()` never crashes ('list' object has
                # no attribute 'get'). Non-dict → empty map → tools use defaults.
                intent_params=(parsed.get("intent_params") if isinstance(parsed.get("intent_params"), dict) else {}),
                reasoning=parsed.get("reasoning", ""),
            )
        except Exception as e:
            logger.warning("Proposal parse failed: %s — raw: %s", e, raw[:200])
            return self._default_proposal(query, budget_remaining)

    async def synthesize_answer(self, query: str, evidence: str) -> str:
        """Produce the final user-facing answer from all gathered evidence.

        On failure, returns the best raw evidence available.
        """
        # NB: avoid str.format() — both `query` (which may carry the injected
        # Hermes/persona context) and `evidence` (extracted web content) can
        # contain literal { } braces that would make .format() raise. Use a
        # single-pass regex substitution so substituted content is never
        # re-scanned (chained .replace() would let a "{evidence}" literal inside
        # the query collide with the second replacement).
        _fields = {"{query}": query, "{evidence}": evidence}
        prompt = _re.sub(
            r"\{query\}|\{evidence\}",
            lambda m: _fields[m.group(0)],
            _SYNTHESIZE_PROMPT,
        )
        raw = await self._call_llm(prompt)
        if raw:
            return raw.strip()
        return evidence[:4000] if evidence else "I was unable to produce an answer."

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

            # Extract assistant text from OpenCode message format
            for msg in messages:
                info = msg.get("info", {})
                if info.get("role") != "assistant":
                    continue
                for part in msg.get("parts", []):
                    if part.get("type") == "text":
                        return part.get("text", "").strip()
            return None

        except Exception as e:
            logger.warning("LLM call failed: %s", e)
            return None

    @staticmethod
    def _extract_json(text: str) -> dict:
        """Extract the first JSON object from *text*."""
        # Strip markdown code fences if present
        text = text.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            # Remove first and last lines (fences)
            lines = [l for l in lines if not l.strip().startswith("```")]
            text = "\n".join(lines)

        match = _re.search(r"\{.*\}", text, _re.DOTALL)
        if match:
            return json.loads(match.group())
        raise ValueError("No JSON object found in LLM response")

    @staticmethod
    def _default_proposal(query: str, budget: dict) -> ResearchProposal:
        """Safe fallback when LLM fails or returns garbage."""
        steps_remaining = budget.get("steps", 0)
        if steps_remaining <= 2:
            # Low budget — force finish
            return ResearchProposal(
                enough_evidence=True,
                confidence=0.5,
                recommended_intents=["FINISH"],
                reasoning="LLM call failed with low budget — forcing finish",
            )
        # Still have budget — force search
        return ResearchProposal(
            enough_evidence=False,
            confidence=0.1,
            recommended_intents=["SEARCH"],
            intent_params={"SEARCH": {"query": query}},
            reasoning="LLM call failed — defaulting to search",
        )
