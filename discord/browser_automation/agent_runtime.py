"""Deterministic agent runtime — the core research execution loop.

Owns all control-plane logic: state machine, budget, tool dispatch,
checkpointing, and JSONL event logging.  **No LLM prompts in this file.**

The runtime orchestrates:
  1. Brain (propose intents) → validate → execute tools → graph update
  2. Reflector (assess evidence) → check sufficiency
  3. Brain (synthesize answer) when reflection says sufficient or budget exhausted

Each LLM module (brain, reflector) is independently fallible — the
runtime recovers from any single failure.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Coroutine

from .agent_intents import AgentIntent, validate_intents, can_transition
from .research_graph import ResearchGraph, ResearchNode
from .research_agent import ResearchBrain, ResearchProposal
from .research_reflection import ResearchReflector, Reflection

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Budget
# ---------------------------------------------------------------------------

@dataclass
class Budget:
    """Hard limits on research workflow resource usage."""

    max_steps: int = 15
    max_runtime_seconds: float = 300.0
    max_llm_calls: int = 30
    steps_used: int = 0
    llm_calls_used: int = 0
    start_time: float = field(default_factory=time.time)

    def exhausted(self) -> bool:
        """Return True if any budget dimension is exceeded."""
        if self.steps_used >= self.max_steps:
            return True
        if time.time() - self.start_time >= self.max_runtime_seconds:
            return True
        if self.llm_calls_used >= self.max_llm_calls:
            return True
        return False

    def remaining(self) -> dict[str, Any]:
        """Return remaining budget as a dict for LLM prompt context."""
        elapsed = time.time() - self.start_time
        return {
            "steps": max(0, self.max_steps - self.steps_used),
            "time": max(0.0, self.max_runtime_seconds - elapsed),
            "llm_calls": max(0, self.max_llm_calls - self.llm_calls_used),
        }

    def sync_llm_calls(self, brain: ResearchBrain, reflector: ResearchReflector) -> None:
        """Update LLM call count from brain + reflector."""
        self.llm_calls_used = brain.llm_calls_used + reflector.llm_calls_used


# ---------------------------------------------------------------------------
# Event logging
# ---------------------------------------------------------------------------

@dataclass
class WorkflowEvent:
    """Structured event for JSONL observability."""

    workflow_id: str
    timestamp: str
    event_type: str
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "timestamp": self.timestamp,
            "event_type": self.event_type,
            **self.data,
        }


# ---------------------------------------------------------------------------
# Intent → emoji mapping for progress callbacks
# ---------------------------------------------------------------------------

_INTENT_EMOJI: dict[AgentIntent, str] = {
    AgentIntent.SEARCH: "\U0001f50d",     # 🔍
    AgentIntent.EXTRACT: "\U0001f4c4",    # 📄
    AgentIntent.BROWSE: "\U0001f310",     # 🌐
    AgentIntent.CALL_PROVIDER: "\U0001f916",  # 🤖
    AgentIntent.VERIFY: "\u2705",         # ✅
    AgentIntent.COMPARE: "\U0001f4ca",    # 📊
    AgentIntent.SUMMARIZE: "\U0001f4dd",  # 📝
    AgentIntent.REFLECT: "\U0001f914",    # 🤔
    AgentIntent.FINISH: "\U0001f3c1",     # 🏁
}

_INTENT_LABEL: dict[AgentIntent, str] = {
    AgentIntent.SEARCH: "searching",
    AgentIntent.EXTRACT: "extracting content",
    AgentIntent.BROWSE: "browsing",
    AgentIntent.CALL_PROVIDER: "asking provider",
    AgentIntent.VERIFY: "verifying",
    AgentIntent.COMPARE: "comparing sources",
    AgentIntent.SUMMARIZE: "summarizing",
    AgentIntent.REFLECT: "reflecting",
    AgentIntent.FINISH: "finishing",
}


class AgentRuntime:
    """Deterministic research workflow runtime."""

    def __init__(
        self,
        browser_mgr: Any,
        model_name: str | None = None,
        budget: Budget | None = None,
        event_log_path: Path | str | None = None,
        research_mode: bool = True,
        system_prompt: str | None = None,
        hermes_ctx: str | None = None,
    ) -> None:
        self.browser_mgr = browser_mgr
        self.model_name = model_name
        self.research_mode = research_mode
        self.graph = ResearchGraph()

        # Persona + system context, injected ONLY into downstream sub-queries
        # (web-LLM calls and final synthesis) — never into the planner/search
        # terms, which must stay clean of the 14k-char Hermes header. See
        # the "Research Mode context leakage" fix.
        self.system_prompt = (system_prompt or "").strip()
        self.hermes_ctx = (hermes_ctx or "").strip()

        # Budget — use config values if available, otherwise defaults
        if budget:
            self.budget = budget
        else:
            cfg = getattr(browser_mgr, "config", None)
            self.budget = Budget(
                max_steps=getattr(cfg, "research_max_steps", 15),
                max_runtime_seconds=getattr(cfg, "research_max_runtime", 300.0),
                max_llm_calls=getattr(cfg, "research_max_llm_calls", 30),
            )

        # LLM modules
        self.brain = ResearchBrain(browser_mgr, model_name)
        self.reflector = ResearchReflector(browser_mgr, model_name)

        # Event logging
        self.workflow_id = uuid.uuid4().hex[:10]
        if event_log_path:
            self._event_log_path = Path(event_log_path)
        else:
            cfg = getattr(browser_mgr, "config", None)
            default_path = Path(__file__).resolve().parent / "sessions" / "workflow_events.jsonl"
            self._event_log_path = Path(getattr(cfg, "research_event_log", default_path))

        self.progress_callback = None

    async def _call_progress_callback(
        self,
        emoji: str,
        label: str,
        intent: AgentIntent | None = None,
    ) -> None:
        """Call the progress callback safely with signature checking."""
        if not self.progress_callback:
            return
        try:
            import inspect
            sig = inspect.signature(self.progress_callback)
            if len(sig.parameters) >= 3:
                await self.progress_callback(emoji, label, intent)
            else:
                await self.progress_callback(emoji, label)
        except Exception as e:
            logger.error("Failed calling progress callback: %s", e)

    # ------------------------------------------------------------------
    # Context injection (persona + Hermes system context)
    # ------------------------------------------------------------------

    def _context_preamble(self) -> str:
        """Return the persona + Hermes-context header to prepend to downstream
        sub-queries (web-LLM calls, final synthesis). Empty string if neither
        is set. This is deliberately kept OUT of the planner/search loop so
        intent planning and search terms stay clean of the system header."""
        parts = []
        if self.hermes_ctx:
            parts.append(f"[Hermes System Context:\n{self.hermes_ctx}]")
        if self.system_prompt:
            parts.append(f"[System Identity: {self.system_prompt}]")
        return "\n\n".join(parts)

    def _with_context(self, query: str) -> str:
        """Prepend the persona + Hermes-context preamble to a query so a
        downstream LLM can answer local/system-specific questions and respond
        in the active bot's persona."""
        preamble = self._context_preamble()
        if not preamble:
            return query
        return f"{preamble}\n\n{query}"

    # ------------------------------------------------------------------
    # Main execution loop
    # ------------------------------------------------------------------

    async def run(
        self,
        query: str,
        progress_callback: Callable[[str, str], Coroutine] | None = None,
    ) -> str:
        """Execute the full research workflow.

        Returns the final answer string.
        """
        self.progress_callback = progress_callback
        self._emit_event("workflow_start", {"query": query[:500]})

        # Check for simple inputs to bypass the LLM and return instantly when research_mode is off
        query_stripped = query.strip().lower().rstrip(".!?")
        simple_greetings = r"^(hi|hello|hey|yo|ok|okay|thanks|thank\s+you|thx|yes|no|status|help|hi\s+there|hello\s+there)$"
        if not self.research_mode and re.match(simple_greetings, query_stripped):
            if query_stripped in ("hi", "hello", "hey", "yo", "hi there", "hello there"):
                response = "Hello! How can I help you today?"
            elif query_stripped in ("ok", "okay"):
                response = "Got it! Let me know if you need anything else."
            elif query_stripped in ("thanks", "thank you", "thx"):
                response = "You're welcome! Let me know if there's anything else I can help with."
            elif query_stripped in ("yes", "no"):
                response = "Understood."
            elif query_stripped == "help":
                response = "I can help you search the web, extract content, query web LLMs, or browse websites. Try turning on Research Mode for deeper investigations."
            else:
                response = "Acknowledged. How can I help you today?"

            self._emit_event("finishing_direct", {})
            await self._call_progress_callback(
                _INTENT_EMOJI[AgentIntent.FINISH],
                "answering directly...",
                AgentIntent.FINISH,
            )
            self._emit_event("workflow_complete", {
                "answer_length": len(response),
                "total_steps": 0,
                "total_cycles": 1,
                "total_nodes": 1,
            })
            return response

        # Notify UI of planning phase start
        await self._call_progress_callback(
            "\U0001f9e0",
            "planning: thinking about next steps...",
            None,
        )

        # 1. Create root query node
        root = ResearchNode(
            node_type=AgentIntent.SEARCH,  # Conceptual — the query itself
            content=query,
            source="user_query",
            confidence=1.0,
        )
        root_id = self.graph.add_node(root)

        current_intent: AgentIntent | None = None
        last_reflection: Reflection | None = None
        last_node_id = root_id
        cycle_count = 0

        # 2. Main loop
        while not self.budget.exhausted():
            cycle_count += 1
            self._emit_event("cycle_start", {"cycle": cycle_count})

            # Sync LLM call count before checking budget
            self.budget.sync_llm_calls(self.brain, self.reflector)
            if self.budget.exhausted():
                break

            # ── Propose ──────────────────────────────────────────────
            reflection_ctx = last_reflection.to_context() if last_reflection else ""
            proposal = await self.brain.propose(
                query=query,
                graph_context=self.graph.to_context(),
                reflection_context=reflection_ctx,
                budget_remaining=self.budget.remaining(),
            )
            self.budget.sync_llm_calls(self.brain, self.reflector)

            self._emit_event("proposal", {
                "enough_evidence": proposal.enough_evidence,
                "confidence": proposal.confidence,
                "recommended_intents": proposal.recommended_intents,
                "reasoning": proposal.reasoning[:200],
            })

            # ── Validate intents ─────────────────────────────────────
            valid_intents = validate_intents(current_intent, proposal.recommended_intents)

            # If brain says enough evidence but no FINISH in valid intents,
            # check if FINISH is a legal transition and add it
            if proposal.enough_evidence and AgentIntent.FINISH not in valid_intents:
                if can_transition(current_intent, AgentIntent.FINISH):
                    valid_intents.append(AgentIntent.FINISH)

            # If no valid intents at all, force a safe default
            if not valid_intents:
                if current_intent is None:
                    valid_intents = [AgentIntent.SEARCH]
                elif can_transition(current_intent, AgentIntent.SEARCH):
                    valid_intents = [AgentIntent.SEARCH]
                elif can_transition(current_intent, AgentIntent.FINISH):
                    valid_intents = [AgentIntent.FINISH]
                else:
                    # Exhausted all options — reflect and try again
                    if can_transition(current_intent, AgentIntent.REFLECT):
                        valid_intents = [AgentIntent.REFLECT]
                    else:
                        break

            self._emit_event("validated_intents", {
                "intents": [i.value for i in valid_intents],
            })

            # ── Execute each valid intent ────────────────────────────
            for intent in valid_intents:
                if self.budget.exhausted():
                    break

                # FINISH → synthesize and return
                if intent == AgentIntent.FINISH:
                    self._emit_event("finishing", {})
                    await self._call_progress_callback(
                        _INTENT_EMOJI[AgentIntent.FINISH],
                        "synthesizing final answer...",
                        AgentIntent.FINISH,
                    )
                    answer = await self.brain.synthesize_answer(
                        query=self._with_context(query),
                        evidence=self.graph.to_context(max_chars=12000),
                    )
                    self.budget.sync_llm_calls(self.brain, self.reflector)
                    self._emit_event("workflow_complete", {
                        "answer_length": len(answer),
                        "total_steps": self.budget.steps_used,
                        "total_cycles": cycle_count,
                        "total_nodes": self.graph.node_count(),
                    })
                    return answer

                # REFLECT → run reflector (handled at cycle end normally,
                # but can be explicitly requested)
                if intent == AgentIntent.REFLECT:
                    continue  # Reflection happens at end of every cycle

                # Execute tool. Guard: intent_params should be a dict keyed by
                # intent, but a malformed model response can make it a list —
                # coerce so .get() never crashes the whole research run.
                _ip = proposal.intent_params if isinstance(proposal.intent_params, dict) else {}
                params = _ip.get(intent.value, {})
                if not isinstance(params, dict):
                    params = {}
                result = await self._execute_tool(intent, params, query)
                self.budget.steps_used += 1

                # Add result to graph
                node = ResearchNode(
                    node_type=intent,
                    content=result,
                    source=self._tool_source(intent, params),
                    confidence=0.7,
                    parent_ids=[last_node_id],
                )
                node_id = self.graph.add_node(node, parent_id=last_node_id)
                last_node_id = node_id
                current_intent = intent

                # Progress callback
                emoji = _INTENT_EMOJI.get(intent, "\u2753")
                label = self._progress_label(intent, params)
                await self._call_progress_callback(emoji, label, intent)

                self._emit_event("step_complete", {
                    "intent": intent.value,
                    "node_id": node_id,
                    "result_length": len(result),
                    "steps_used": self.budget.steps_used,
                })

            if not self.research_mode:
                self._emit_event("finishing_direct", {})
                await self._call_progress_callback(
                    _INTENT_EMOJI[AgentIntent.FINISH],
                    "synthesizing final answer...",
                    AgentIntent.FINISH,
                )
                answer = await self.brain.synthesize_answer(
                    query=self._with_context(query),
                    evidence=self.graph.to_context(max_chars=12000),
                )
                self.budget.sync_llm_calls(self.brain, self.reflector)
                self._emit_event("workflow_complete", {
                    "answer_length": len(answer),
                    "total_steps": self.budget.steps_used,
                    "total_cycles": cycle_count,
                    "total_nodes": self.graph.node_count(),
                })
                return answer

            # ── Reflect ──────────────────────────────────────────────
            if self.budget.exhausted():
                break

            self.budget.sync_llm_calls(self.brain, self.reflector)
            if self.budget.exhausted():
                break

            reflection = await self.reflector.assess(
                query=query,
                graph_context=self.graph.to_context(),
            )
            self.budget.sync_llm_calls(self.brain, self.reflector)
            last_reflection = reflection

            # Add reflection node to graph
            reflect_node = ResearchNode(
                node_type=AgentIntent.REFLECT,
                content=reflection.to_context(),
                source="reflection",
                confidence=reflection.confidence,
                parent_ids=[last_node_id],
            )
            reflect_id = self.graph.add_node(reflect_node, parent_id=last_node_id)
            last_node_id = reflect_id
            current_intent = AgentIntent.REFLECT

            self._emit_event("reflection", {
                "sufficient": reflection.sufficient,
                "confidence": reflection.confidence,
                "known_count": len(reflection.known),
                "unknown_count": len(reflection.unknown),
            })

            # Sufficiency check
            if reflection.sufficient:
                self._emit_event("sufficient", {})
                await self._call_progress_callback(
                    _INTENT_EMOJI[AgentIntent.FINISH],
                    "evidence sufficient — synthesizing answer...",
                    AgentIntent.FINISH,
                )
                answer = await self.brain.synthesize_answer(
                    query=self._with_context(query),
                    evidence=self.graph.to_context(max_chars=12000),
                )
                self.budget.sync_llm_calls(self.brain, self.reflector)
                self._emit_event("workflow_complete", {
                    "answer_length": len(answer),
                    "total_steps": self.budget.steps_used,
                    "total_cycles": cycle_count,
                    "total_nodes": self.graph.node_count(),
                })
                return answer

        # 3. Budget exhausted — partial answer
        logger.warning(
            "Budget exhausted after %d steps, %d cycles",
            self.budget.steps_used, cycle_count,
        )
        self._emit_event("budget_exhausted", {
            "steps_used": self.budget.steps_used,
            "cycles": cycle_count,
        })

        return self._partial_answer(query)

    # ------------------------------------------------------------------
    # Tool dispatch
    # ------------------------------------------------------------------

    async def _execute_tool(
        self,
        intent: AgentIntent,
        params: dict,
        original_query: str,
    ) -> str:
        """Dispatch an intent to its corresponding tool.

        Returns the tool result as a string.
        """
        try:
            if intent == AgentIntent.SEARCH:
                return await self._tool_search(
                    params.get("query", original_query)
                )
            elif intent == AgentIntent.EXTRACT:
                url = params.get("url", "")
                if not url:
                    # Try to find a URL from the last search results
                    url = self._find_url_in_graph()
                if not url:
                    return "No URL available to extract."
                return await self._tool_extract(url)
            elif intent == AgentIntent.BROWSE:
                return await self._tool_browse(
                    params.get("prompt", original_query)
                )
            elif intent == AgentIntent.CALL_PROVIDER:
                return await self._tool_web_llm(
                    params.get("provider", "auto"),
                    params.get("prompt", original_query),
                )
            elif intent == AgentIntent.VERIFY:
                query = params.get("query", "")
                if not query:
                    # Verify the last finding
                    last = self.graph.last_node()
                    if last and last.content:
                        query = f"verify: {last.content[:100]}"
                    else:
                        query = original_query
                return await self._tool_search(query)
            elif intent == AgentIntent.COMPARE:
                query = params.get("query", "")
                if not query:
                    query = f"alternative sources for: {original_query[:100]}"
                return await self._tool_search(query)
            elif intent == AgentIntent.SUMMARIZE:
                # Summarize is handled by synthesis — return graph context
                return self.graph.to_context(max_chars=4000)
            else:
                return f"Unknown intent: {intent.value}"
        except Exception as e:
            logger.warning("Tool execution failed for %s: %s", intent.value, e)
            self._emit_event("tool_error", {
                "intent": intent.value,
                "error": str(e)[:200],
            })
            return f"Tool error ({intent.value}): {e}"

    async def _tool_search(self, query: str) -> str:
        """Web search tool."""
        from .search_providers import web_search

        config = self.browser_mgr.config
        max_results = getattr(config, "agent_search_max_results", 5)
        results = await web_search(query, config, max_results=max_results)
        if not results:
            return "No search results found."

        lines = []
        for i, r in enumerate(results, 1):
            lines.append(f"{i}. **{r.title}**\n   {r.url}\n   {r.snippet}")
        return "\n\n".join(lines)

    async def _tool_extract(self, url: str) -> str:
        """URL content extraction tool."""
        from .extract import extract_url

        config = self.browser_mgr.config
        max_chars = getattr(config, "agent_extract_max_chars", 5000)
        return await extract_url(url, max_chars=max_chars)

    async def _tool_browse(self, prompt: str) -> str:
        """Interactive browser agent tool."""
        from .agent_controller import web_do

        return await web_do(prompt, self.browser_mgr, model_name=self.model_name)

    async def _tool_web_llm(self, provider: str, prompt: str) -> str:
        """Web LLM provider tool (Gemini, ChatGPT, Claude, DeepSeek)."""
        if not prompt:
            return "No prompt provided for web LLM."

        # Inject persona + Hermes context so the web provider can answer
        # local/system-specific questions and stay in the active bot's voice.
        # The planner's search terms stay clean; only this outbound sub-query
        # carries the system header.
        prompt = self._with_context(prompt)

        # Determine target provider
        target = provider
        if target == "auto":
            try:
                target = self.browser_mgr.select_best_provider()
            except Exception:
                target = "gemini"

        # Determine priority/fallback list
        priority = ["gemini", "deepseek", "chatgpt", "claude"]
        try:
            priority = list(self.browser_mgr.config.provider_priority)
        except Exception:
            pass

        # Build execution chain: target first, then remaining priority providers
        chain = [target]
        for p in priority:
            if p not in chain:
                chain.append(p)

        errors = []
        for current_provider in chain:
            # Check rate limits (avoid unnecessary page loads/failures if cooldown active)
            try:
                if self.browser_mgr.rate_limit_tracker.is_rate_limited(current_provider):
                    errors.append(f"{current_provider} is cooling down")
                    continue
            except Exception:
                pass

            # Warn user if this is a fallback step
            if current_provider != target:
                msg = f"Web LLM ({target}) failed. Falling back to {current_provider}..."
                logger.warning(msg)
                await self._call_progress_callback(
                    "⚠️",
                    f"Web LLM ({target}) failed/expired. Trying {current_provider}...",
                )

            logger.info("Attempting web LLM query on: %s", current_provider)
            try:
                result = await self.browser_mgr.query(current_provider, prompt)
                if result.success:
                    if current_provider != target:
                        # Success with fallback provider
                        last_err = errors[-1] if errors else "unknown error"
                        return f"[System Note: Fallback to {current_provider} because {target} failed: {last_err}]\n\n{result.response}"
                    return result.response
                else:
                    errors.append(f"{current_provider} failed: {result.error}")
            except Exception as e:
                errors.append(f"{current_provider} raised exception: {e}")

        # If we got here, all providers failed
        consolidated_error = "; ".join(errors)
        return f"Web LLM tool execution failed. All attempted providers in chain {chain} failed: {consolidated_error}"

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _find_url_in_graph(self) -> str:
        """Find the first URL in search results for extraction."""
        for nid in reversed(self.graph._creation_order):
            node = self.graph.nodes.get(nid)
            if node and node.node_type == AgentIntent.SEARCH:
                url_match = re.search(r"https?://\S+", node.content)
                if url_match:
                    return url_match.group(0).rstrip(".,;:!?)")
        return ""

    def _tool_source(self, intent: AgentIntent, params: dict) -> str:
        """Generate a source label for graph nodes."""
        if intent == AgentIntent.SEARCH:
            return f"search:{params.get('query', '')[:50]}"
        elif intent == AgentIntent.EXTRACT:
            return params.get("url", "")[:80]
        elif intent == AgentIntent.CALL_PROVIDER:
            return f"provider:{params.get('provider', 'auto')}"
        elif intent in (AgentIntent.VERIFY, AgentIntent.COMPARE):
            return f"{intent.value.lower()}:{params.get('query', '')[:50]}"
        return intent.value.lower()

    def _progress_label(self, intent: AgentIntent, params: dict) -> str:
        """Generate a human-readable progress label."""
        base = _INTENT_LABEL.get(intent, intent.value.lower())
        if intent == AgentIntent.SEARCH:
            q = params.get("query", "")[:50]
            return f"searching: {q}..." if q else f"{base}..."
        elif intent == AgentIntent.EXTRACT:
            u = params.get("url", "")[:50]
            return f"extracting from {u}..." if u else f"{base}..."
        elif intent == AgentIntent.CALL_PROVIDER:
            p = params.get("provider", "auto")
            return f"asking {p}..."
        return f"{base}..."

    def _partial_answer(self, query: str) -> str:
        """Best-effort answer when budget is exhausted."""
        content = self.graph.best_content()
        if content:
            return content
        return "I ran out of time before finding a complete answer. Please try a simpler query."

    # ------------------------------------------------------------------
    # Event logging
    # ------------------------------------------------------------------

    def _emit_event(self, event_type: str, data: dict[str, Any]) -> None:
        """Append a structured event to the JSONL log."""
        event = WorkflowEvent(
            workflow_id=self.workflow_id,
            timestamp=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            event_type=event_type,
            data=data,
        )
        try:
            self._event_log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._event_log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")
        except Exception as e:
            logger.debug("Failed to write event log: %s", e)
