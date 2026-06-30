"""Intent-based state machine for the research agent.

Defines the AgentIntent enum and the transition table that governs which
intents are legal successors of each other.  The runtime validates every
LLM-proposed intent against this table — invalid intents are silently
dropped, preventing the LLM from derailing the workflow.

No LLM calls live in this module.
"""

from __future__ import annotations

from enum import Enum


class AgentIntent(Enum):
    """Actions the research agent can propose or execute."""

    SEARCH = "SEARCH"
    EXTRACT = "EXTRACT"
    BROWSE = "BROWSE"
    CALL_PROVIDER = "CALL_PROVIDER"
    VERIFY = "VERIFY"
    COMPARE = "COMPARE"
    SUMMARIZE = "SUMMARIZE"
    REFLECT = "REFLECT"
    FINISH = "FINISH"


# ---------------------------------------------------------------------------
# Transition table
# ---------------------------------------------------------------------------
# Key   = current node type (last executed intent)
# Value = set of intents that are legal next steps
#
# Source: revised_architecture_plan.txt §8, Layer 4
# ---------------------------------------------------------------------------

TRANSITION_TABLE: dict[AgentIntent, set[AgentIntent]] = {
    AgentIntent.SEARCH: {
        AgentIntent.EXTRACT,
        AgentIntent.SEARCH,
        AgentIntent.REFLECT,
        AgentIntent.FINISH,
    },
    AgentIntent.EXTRACT: {
        AgentIntent.SEARCH,
        AgentIntent.SUMMARIZE,
        AgentIntent.VERIFY,
        AgentIntent.COMPARE,
        AgentIntent.REFLECT,
        AgentIntent.FINISH,
    },
    AgentIntent.BROWSE: {
        AgentIntent.SEARCH,
        AgentIntent.EXTRACT,
        AgentIntent.SUMMARIZE,
        AgentIntent.REFLECT,
        AgentIntent.FINISH,
    },
    AgentIntent.CALL_PROVIDER: {
        AgentIntent.SEARCH,
        AgentIntent.SUMMARIZE,
        AgentIntent.REFLECT,
        AgentIntent.FINISH,
    },
    AgentIntent.VERIFY: {
        AgentIntent.SEARCH,
        AgentIntent.EXTRACT,
        AgentIntent.REFLECT,
        AgentIntent.FINISH,
    },
    AgentIntent.COMPARE: {
        AgentIntent.SEARCH,
        AgentIntent.EXTRACT,
        AgentIntent.SUMMARIZE,
        AgentIntent.REFLECT,
        AgentIntent.FINISH,
    },
    AgentIntent.SUMMARIZE: {
        AgentIntent.FINISH,
        AgentIntent.SEARCH,
        AgentIntent.VERIFY,
    },
    AgentIntent.REFLECT: {
        AgentIntent.SEARCH,
        AgentIntent.EXTRACT,
        AgentIntent.CALL_PROVIDER,
        AgentIntent.VERIFY,
        AgentIntent.COMPARE,
        AgentIntent.FINISH,
    },
    AgentIntent.FINISH: set(),  # terminal — no transitions out
}

# First-cycle whitelist: intents allowed when there is no prior node.
_INITIAL_INTENTS: set[AgentIntent] = {
    AgentIntent.SEARCH,
    AgentIntent.BROWSE,
    AgentIntent.CALL_PROVIDER,
    AgentIntent.FINISH,
}


def can_transition(current: AgentIntent | None, proposed: AgentIntent) -> bool:
    """Return True if *proposed* is a legal successor of *current*.

    If *current* is ``None`` (first cycle), only ``SEARCH``, ``BROWSE``,
    and ``CALL_PROVIDER`` are allowed.
    """
    if current is None:
        return proposed in _INITIAL_INTENTS
    return proposed in TRANSITION_TABLE.get(current, set())


def validate_intents(
    current: AgentIntent | None,
    proposals: list[str],
) -> list[AgentIntent]:
    """Filter a list of raw intent strings against the transition table.

    Returns only the valid ``AgentIntent`` values that are legal successors
    of *current*.  Unknown strings are silently dropped.
    """
    valid: list[AgentIntent] = []
    seen: set[AgentIntent] = set()
    for raw in proposals:
        raw_upper = raw.strip().upper()
        try:
            intent = AgentIntent(raw_upper)
        except ValueError:
            continue
        if intent in seen:
            continue
        if can_transition(current, intent):
            valid.append(intent)
            seen.add(intent)
    return valid
