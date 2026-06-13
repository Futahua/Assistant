"""Typed research graph — replaces flat ``outputs[]`` with linked nodes.

Each tool execution, search result, extraction, reflection, or provider call
is stored as a :class:`ResearchNode`.  Nodes are linked via parent/child IDs,
enabling backtracking, branching, and context-aware summarisation.

The graph is the single source of truth passed to the LLM brain and reflector.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from .agent_intents import AgentIntent


@dataclass
class ResearchNode:
    """A single unit of research evidence or action."""

    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    node_type: AgentIntent = AgentIntent.SEARCH
    content: str = ""
    source: str = ""
    confidence: float = 0.5
    parent_ids: list[str] = field(default_factory=list)
    children_ids: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)

    # ------------------------------------------------------------------
    # Serialisation
    # ------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Serialise to a plain dict (for JSONL / checkpointing)."""
        return {
            "id": self.id,
            "node_type": self.node_type.value,
            "content": self.content,
            "source": self.source,
            "confidence": self.confidence,
            "parent_ids": self.parent_ids,
            "children_ids": self.children_ids,
            "metadata": self.metadata,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ResearchNode:
        """Reconstruct from a dict produced by :meth:`to_dict`."""
        return cls(
            id=data["id"],
            node_type=AgentIntent(data["node_type"]),
            content=data.get("content", ""),
            source=data.get("source", ""),
            confidence=data.get("confidence", 0.5),
            parent_ids=data.get("parent_ids", []),
            children_ids=data.get("children_ids", []),
            metadata=data.get("metadata", {}),
            created_at=data.get("created_at", 0.0),
        )

    def summary(self, max_chars: int = 200) -> str:
        """One-line summary for compact context rendering."""
        text = self.content[:max_chars].replace("\n", " ")
        if len(self.content) > max_chars:
            text += "…"
        return f"[{self.node_type.value}] ({self.source}) {text}"


class ResearchGraph:
    """A directed acyclic graph of :class:`ResearchNode` objects."""

    def __init__(self) -> None:
        self.nodes: dict[str, ResearchNode] = {}
        self.root_id: str | None = None
        self._creation_order: list[str] = []

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def add_node(
        self,
        node: ResearchNode,
        parent_id: str | None = None,
    ) -> str:
        """Add *node* to the graph, optionally linking to a parent.

        Returns the node ID.
        """
        if parent_id and parent_id in self.nodes:
            if parent_id not in node.parent_ids:
                node.parent_ids.append(parent_id)
            parent = self.nodes[parent_id]
            if node.id not in parent.children_ids:
                parent.children_ids.append(node.id)

        self.nodes[node.id] = node
        self._creation_order.append(node.id)

        if self.root_id is None:
            self.root_id = node.id

        return node.id

    def get_node(self, node_id: str) -> ResearchNode | None:
        """Return a node by ID, or ``None``."""
        return self.nodes.get(node_id)

    def get_children(self, node_id: str) -> list[ResearchNode]:
        """Return direct children of *node_id*."""
        node = self.nodes.get(node_id)
        if not node:
            return []
        return [self.nodes[cid] for cid in node.children_ids if cid in self.nodes]

    def get_leaves(self) -> list[ResearchNode]:
        """Return all leaf nodes (nodes with no children)."""
        return [n for n in self.nodes.values() if not n.children_ids]

    def last_node(self) -> ResearchNode | None:
        """Return the most recently added node."""
        if not self._creation_order:
            return None
        return self.nodes.get(self._creation_order[-1])

    def last_reflection(self) -> ResearchNode | None:
        """Return the most recent REFLECT node, or ``None``."""
        for nid in reversed(self._creation_order):
            node = self.nodes.get(nid)
            if node and node.node_type == AgentIntent.REFLECT:
                return node
        return None

    def node_count(self) -> int:
        """Total number of nodes in the graph."""
        return len(self.nodes)

    # ------------------------------------------------------------------
    # Context rendering for LLM prompts
    # ------------------------------------------------------------------

    def to_context(self, max_chars: int = 8000) -> str:
        """Render the graph into a compact text block for LLM consumption.

        Prioritises recent nodes and high-confidence content.  Truncates
        old/low-confidence branches to stay within *max_chars*.
        """
        if not self._creation_order:
            return "(empty research graph)"

        parts: list[str] = []
        budget = max_chars

        # Walk in reverse creation order (most recent first).
        for nid in reversed(self._creation_order):
            node = self.nodes.get(nid)
            if not node:
                continue

            # Skip reflections in context (they're fed separately)
            if node.node_type == AgentIntent.REFLECT:
                continue

            line = node.summary(max_chars=400)
            if len(line) + 2 > budget:
                # Out of budget — add truncation marker and stop
                parts.append("... (earlier nodes truncated)")
                break
            parts.append(line)
            budget -= len(line) + 2  # +2 for newline

        parts.reverse()  # chronological order
        return "\n".join(parts)

    # ------------------------------------------------------------------
    # Best-effort answer extraction
    # ------------------------------------------------------------------

    def best_content(self) -> str:
        """Return the best available content for a partial answer.

        Prefers CALL_PROVIDER and EXTRACT nodes with high confidence,
        falling back to SEARCH results.
        """
        # Priority: provider calls > extractions > searches > anything
        priority_order = [
            AgentIntent.CALL_PROVIDER,
            AgentIntent.EXTRACT,
            AgentIntent.SUMMARIZE,
            AgentIntent.SEARCH,
        ]
        for intent in priority_order:
            candidates = [
                n for n in self.nodes.values()
                if n.node_type == intent and n.content.strip()
            ]
            if candidates:
                best = max(candidates, key=lambda n: n.confidence)
                return best.content
        # Fallback: any node with content
        for nid in reversed(self._creation_order):
            node = self.nodes.get(nid)
            if node and node.content.strip() and node.node_type != AgentIntent.REFLECT and node.source != "user_query":
                return node.content
        return ""

    # ------------------------------------------------------------------
    # Serialisation
    # ------------------------------------------------------------------

    def to_jsonl(self) -> list[dict[str, Any]]:
        """Serialise all nodes as a list of dicts (for checkpointing)."""
        return [self.nodes[nid].to_dict() for nid in self._creation_order if nid in self.nodes]

    @classmethod
    def from_jsonl(cls, records: list[dict[str, Any]]) -> ResearchGraph:
        """Reconstruct a graph from serialised node records."""
        graph = cls()
        for rec in records:
            node = ResearchNode.from_dict(rec)
            graph.nodes[node.id] = node
            graph._creation_order.append(node.id)
        if graph._creation_order:
            graph.root_id = graph._creation_order[0]
        return graph
