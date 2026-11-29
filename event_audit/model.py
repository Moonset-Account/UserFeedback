"""Graph model for the asynchronous event-graph auditor.

The graph is a DAG whose nodes describe the lifecycle of resources:

    create          a resource is created; ``resource`` is its canonical name
    alias           a local/alias name is captured for an existing resource
    register        a callback is registered on a resource; each register node
                    owns an independent registration lifecycle
    cancel_request  cancellation of one registration is requested
    cancel_ack      confirmation that one registration's callback has ended
    barrier         a cancellation barrier for one resource; once crossed, no
                    live callback on that resource may remain
    destroy         a resource is destroyed

Edges are control-flow edges. An edge may carry a condition label
``(condition_id, branch)``; labels sharing a condition id are mutually
exclusive. Unlabeled edges are active in every scenario.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class NodeType(str, Enum):
    CREATE = "create"
    ALIAS = "alias"
    REGISTER = "register"
    CANCEL_REQUEST = "cancel_request"
    CANCEL_ACK = "cancel_ack"
    BARRIER = "barrier"
    DESTROY = "destroy"


class EventGraphError(ValueError):
    """Raised when an event graph is malformed."""


@dataclass(frozen=True)
class EventNode:
    """One event-graph node.

    Resource-typed fields:
        resource:  create/register/barrier/destroy target resource name
                   (canonical for create; may be an alias name elsewhere)
        aliases:   alias node only; names introduced for ``resource``
        registration_id: register/cancel_request/cancel_ack only; the
                   registration identity (defaults to the node id)
        parent:    create only; canonical name of the owning parent resource
        note:      free-form description carried into reports
    """

    id: str
    type: NodeType
    resource: Optional[str] = None
    aliases: tuple[str, ...] = ()
    registration_id: Optional[str] = None
    parent: Optional[str] = None
    note: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.type, NodeType):
            object.__setattr__(self, "type", NodeType(self.type))
        if not self.aliases:
            object.__setattr__(self, "aliases", ())
        elif isinstance(self.aliases, str):
            object.__setattr__(self, "aliases", (self.aliases,))
        else:
            object.__setattr__(self, "aliases", tuple(self.aliases))


@dataclass(frozen=True)
class Edge:
    """A directed control-flow edge.

    ``condition`` / ``branch`` are both ``None`` for an unconditional edge.
    Otherwise the edge is active only in scenarios whose assignment for
    ``condition`` equals ``branch``.
    """

    src: str
    dst: str
    condition: Optional[str] = None
    branch: Optional[str] = None

    def __post_init__(self) -> None:
        if (self.condition is None) != (self.branch is None):
            raise EventGraphError(
                f"edge {self.src}->{self.dst}: condition and branch must "
                "be provided together"
            )

    @property
    def labeled(self) -> bool:
        return self.condition is not None


@dataclass
class EventGraph:
    """Mutable builder / container for an event graph."""

    nodes: dict[str, EventNode] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    _adj: dict[str, list[str]] = field(default_factory=dict, repr=False)

    # ------------------------------------------------------------------ nodes
    def add_node(self, node: EventNode) -> EventNode:
        if node.id in self.nodes:
            raise EventGraphError(f"duplicate node id: {node.id}")
        self.nodes[node.id] = node
        self._adj[node.id] = []
        return node

    def create(
        self,
        node_id: str,
        resource: str,
        parent: Optional[str] = None,
        note: str = "",
    ) -> EventNode:
        return self.add_node(
            EventNode(
                id=node_id,
                type=NodeType.CREATE,
                resource=resource,
                parent=parent,
                note=note,
            )
        )

    def alias(
        self, node_id: str, resource: str, *aliases: str, note: str = ""
    ) -> EventNode:
        return self.add_node(
            EventNode(
                id=node_id,
                type=NodeType.ALIAS,
                resource=resource,
                aliases=tuple(aliases),
                note=note,
            )
        )

    def register(
        self,
        node_id: str,
        resource: str,
        registration_id: Optional[str] = None,
        note: str = "",
    ) -> EventNode:
        return self.add_node(
            EventNode(
                id=node_id,
                type=NodeType.REGISTER,
                resource=resource,
                registration_id=registration_id or node_id,
                note=note,
            )
        )

    def cancel_request(
        self, node_id: str, registration_id: str, note: str = ""
    ) -> EventNode:
        return self.add_node(
            EventNode(
                id=node_id,
                type=NodeType.CANCEL_REQUEST,
                registration_id=registration_id,
                note=note,
            )
        )

    def cancel_ack(
        self, node_id: str, registration_id: str, note: str = ""
    ) -> EventNode:
        return self.add_node(
            EventNode(
                id=node_id,
                type=NodeType.CANCEL_ACK,
                registration_id=registration_id,
                note=note,
            )
        )

    def barrier(
        self, node_id: str, resource: str, note: str = ""
    ) -> EventNode:
        return self.add_node(
            EventNode(
                id=node_id,
                type=NodeType.BARRIER,
                resource=resource,
                note=note,
            )
        )

    def destroy(
        self, node_id: str, resource: str, note: str = ""
    ) -> EventNode:
        return self.add_node(
            EventNode(
                id=node_id,
                type=NodeType.DESTROY,
                resource=resource,
                note=note,
            )
        )

    # ------------------------------------------------------------------ edges
    def add_edge(
        self,
        src: str,
        dst: str,
        condition: Optional[str] = None,
        branch: Optional[str] = None,
    ) -> Edge:
        if src not in self.nodes:
            raise EventGraphError(f"edge references unknown node: {src}")
        if dst not in self.nodes:
            raise EventGraphError(f"edge references unknown node: {dst}")
        edge = Edge(src=src, dst=dst, condition=condition, branch=branch)
        if edge in self.edges:
            raise EventGraphError(f"duplicate edge: {src}->{dst}")
        self.edges.append(edge)
        self._adj[src].append(dst)
        return edge

    def link(self, *node_ids: str) -> None:
        """Add unconditional edges between consecutive node ids."""
        for src, dst in zip(node_ids, node_ids[1:]):
            self.add_edge(src, dst)

    def successors(self, node_id: str) -> list[str]:
        return list(self._adj[node_id])

    def predecessors(self) -> dict[str, list[str]]:
        indeg: dict[str, list[str]] = {nid: [] for nid in self.nodes}
        for edge in self.edges:
            indeg[edge.dst].append(edge.src)
        return indeg

    def entries(self) -> list[str]:
        """Nodes with no incoming edges (graph roots)."""
        preds = self.predecessors()
        return [nid for nid, ps in preds.items() if not ps]
