"""Name resolution: aliases are collapsed onto canonical resource names."""

from __future__ import annotations

from dataclasses import dataclass, field

from .model import EventGraph, EventGraphError, EventNode, NodeType


@dataclass
class ResolvedGraph:
    graph: EventGraph
    # alias/canonical name -> canonical resource name
    canonical: dict[str, str]
    # canonical resource name -> create node
    creator: dict[str, EventNode]
    # canonical resource name -> direct child resource names
    children: dict[str, list[str]] = field(default_factory=dict)
    # registration id -> register node
    registrations: dict[str, EventNode] = field(default_factory=dict)


def resolve(graph: EventGraph) -> ResolvedGraph:
    """Validate references and resolve every resource name to its canonical one."""
    canonical: dict[str, str] = {}
    creator: dict[str, EventNode] = {}
    children: dict[str, list[str]] = {}
    registrations: dict[str, EventNode] = {}

    # ---- create nodes introduce canonical resource names ----------------
    for node in graph.nodes.values():
        if node.type is NodeType.CREATE:
            if not node.resource:
                raise EventGraphError(
                    f"create node {node.id} is missing a resource name"
                )
            if node.resource in canonical:
                raise EventGraphError(
                    f"resource {node.resource!r} created twice "
                    f"(nodes {canonical[node.resource]} and {node.id})"
                )
            canonical[node.resource] = node.resource
            creator[node.resource] = node
            children.setdefault(node.resource, [])

    # ---- parent references must name existing resources ------------------
    for node in graph.nodes.values():
        if node.type is NodeType.CREATE and node.parent is not None:
            if node.parent not in canonical:
                raise EventGraphError(
                    f"create node {node.id} names unknown parent "
                    f"resource {node.parent!r}"
                )
            if node.parent == node.resource:
                raise EventGraphError(
                    f"resource {node.resource!r} cannot be its own parent"
                )
            children[node.parent].append(node.resource)

    # ---- alias nodes introduce more names for existing resources ---------
    # Alias targets may themselves be aliases; resolve iteratively and reject
    # cycles explicitly so a bad input cannot loop forever.
    pending = [
        n
        for n in graph.nodes.values()
        if n.type is NodeType.ALIAS
    ]
    progress = True
    while pending and progress:
        progress = False
        remaining: list[EventNode] = []
        for node in pending:
            if not node.resource:
                raise EventGraphError(
                    f"alias node {node.id} is missing a target resource"
                )
            if not node.aliases:
                raise EventGraphError(
                    f"alias node {node.id} introduces no alias names"
                )
            target = canonical.get(node.resource)
            if target is None:
                remaining.append(node)
                continue
            for name in node.aliases:
                if name in canonical and canonical[name] != target:
                    raise EventGraphError(
                        f"alias {name!r} (node {node.id}) resolves to "
                        f"{target!r} but previously meant "
                        f"{canonical[name]!r}"
                    )
                canonical[name] = target
            progress = True
        pending = remaining
    if pending:
        raise EventGraphError(
            "unresolvable alias chain (unknown target or alias cycle): "
            + ", ".join(n.id for n in pending)
        )

    # ---- registrations ----------------------------------------------------
    def require_resource(node: EventNode) -> str:
        assert node.resource is not None
        target = canonical.get(node.resource)
        if target is None:
            raise EventGraphError(
                f"{node.type.value} node {node.id} references unknown "
                f"resource {node.resource!r}"
            )
        return target

    for node in graph.nodes.values():
        if node.type is NodeType.REGISTER:
            require_resource(node)
            reg_id = node.registration_id or node.id
            if reg_id in registrations:
                raise EventGraphError(
                    f"duplicate registration id {reg_id!r}: nodes "
                    f"{registrations[reg_id].id} and {node.id}"
                )
            object.__setattr__(node, "registration_id", reg_id)
            registrations[reg_id] = node
        elif node.type in (NodeType.BARRIER, NodeType.DESTROY):
            require_resource(node)

    # ---- cancellation traffic must name known registrations --------------
    for node in graph.nodes.values():
        if node.type in (
            NodeType.CANCEL_REQUEST,
            NodeType.CANCEL_ACK,
        ):
            if not node.registration_id:
                raise EventGraphError(
                    f"{node.type.value} node {node.id} is missing a "
                    "registration id"
                )
            if node.registration_id not in registrations:
                raise EventGraphError(
                    f"{node.type.value} node {node.id} references unknown "
                    f"registration {node.registration_id!r}"
                )

    # ---- structural checks ------------------------------------------------
    _require_dag(graph)
    _require_resource_forest(creator)

    return ResolvedGraph(
        graph=graph,
        canonical=canonical,
        creator=creator,
        children=children,
        registrations=registrations,
    )


def _require_dag(graph: EventGraph) -> None:
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {nid: WHITE for nid in graph.nodes}
    adj = graph._adj  # noqa: SLF001 - internal adjacency of same package

    def visit(nid: str, stack: list[str]) -> None:
        color[nid] = GRAY
        stack.append(nid)
        for nxt in adj[nid]:
            if color[nxt] == GRAY:
                cycle = " -> ".join(stack[stack.index(nxt):] + [nxt])
                raise EventGraphError(f"event graph contains a cycle: {cycle}")
            if color[nxt] == WHITE:
                visit(nxt, stack)
        stack.pop()
        color[nid] = BLACK

    for nid in graph.nodes:
        if color[nid] == WHITE:
            visit(nid, [])


def _require_resource_forest(
    creator: dict[str, EventNode],
) -> None:
    """Each resource has at most one parent; walking parents must terminate."""
    for resource, node in creator.items():
        seen: set[str] = {resource}
        current = node.parent
        chain = [resource]
        while current is not None:
            if current not in creator:
                # Already rejected earlier; keep the guard defensive.
                raise EventGraphError(
                    f"resource {resource!r} has unknown parent {current!r}"
                )
            if current in seen:
                raise EventGraphError(
                    "resource parent/child cycle: "
                    + " -> ".join(chain + [current])
                )
            seen.add(current)
            chain.append(current)
            current = creator[current].parent
