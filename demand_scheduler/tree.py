"""Scenario information tree.

At decision boundary ``t`` (before planning segment ``t``), the duty system has
received exactly the notices with ``arrive_at <= t``.  Scenarios that share the
same received-notice signature at ``t`` are the *same information state* and
must be served by one identical charge/discharge action for segment ``t``
(common-prefix / non-anticipativity constraint).

The tree is a forest: at ``t=0`` there may already be several distinct notice
histories (notices published at the starting boundary), each a root node.
Nodes at depth ``t`` are the information states for segment ``t``; parent
links connect a state at ``t`` to the state at ``t-1`` it evolved from.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Sequence

from .model import Problem, Notice


@dataclass
class InfoNode:
    node_id: int
    depth: int  # segment decided at this node
    signature: tuple[tuple, ...]
    member_indices: tuple[int, ...]
    parent_id: int | None
    child_ids: list[int] = field(default_factory=list)
    label: str = ""
    new_notice_ids: tuple[str, ...] = ()
    # Tightest grid cap physically active at segment depth across all member
    # scenarios.  The shared action must satisfy every member world.
    group_cap: Fraction | None = None
    # Maintenance minimum SOC required at the end of this segment (attached to
    # the node that contains the normal scenario at maintenance_end).
    floor_soc_end: int | None = None


@dataclass
class InfoTree:
    nodes: list[InfoNode]
    roots: list[int]
    # node_at[t][scenario_index] -> node id deciding segment t for scenario
    node_at: list[list[int]]
    # signatures[t][scenario_index]
    signatures: list[list[tuple[tuple, ...]]]
    normal_index: int | None

    def node(self, node_id: int) -> InfoNode:
        return self.nodes[node_id]

    def path_ids(self, scenario_index: int) -> list[int]:
        return [self.node_at[t][scenario_index] for t in range(len(self.node_at))]


def _received_signature(scenario_notices: tuple[Notice, ...], t: int) -> tuple[tuple, ...]:
    received = [n for n in scenario_notices if n.arrive_at <= t]
    received.sort(key=lambda n: (n.arrive_at, n.start, n.end, n.notice_id))
    return tuple(n.fingerprint() for n in received)


def build_tree(problem: Problem) -> InfoTree:
    T = problem.T
    S = len(problem.scenarios)

    signatures: list[list[tuple[tuple, ...]]] = []
    for t in range(T):
        signatures.append(
            [_received_signature(sc.notices, t) for sc in problem.scenarios]
        )

    nodes: list[InfoNode] = []
    key_to_id: dict[tuple[int, tuple[tuple, ...]], int] = {}
    node_at: list[list[int]] = [[-1] * S for _ in range(T)]

    for t in range(T):
        # Preserve a stable, readable ordering: first appearance among the
        # scenarios in scenario order.
        for i in range(S):
            sig = signatures[t][i]
            key = (t, sig)
            if key not in key_to_id:
                nid = len(nodes)
                key_to_id[key] = nid
                members = tuple(
                    j for j in range(S) if signatures[t][j] == sig
                )
                node = InfoNode(
                    node_id=nid,
                    depth=t,
                    signature=sig,
                    member_indices=members,
                    parent_id=None,
                )
                nodes.append(node)
            node_at[t][i] = key_to_id[key]

    # Parent links + human labels + group caps.
    for t in range(T):
        seen_nodes: set[int] = set()
        for i in range(S):
            nid = node_at[t][i]
            if nid in seen_nodes:
                continue
            seen_nodes.add(nid)
            node = nodes[nid]

            caps: list[Fraction] = []
            for j in node.member_indices:
                cap = problem.scenarios[j].active_cap(t)
                if cap is not None:
                    caps.append(cap)
            node.group_cap = min(caps) if caps else None

            if t == 0:
                node.parent_id = None
                node.new_notice_ids = tuple(
                    fp[0] for fp in node.signature
                )
                if node.signature:
                    ids = ", ".join(node.new_notice_ids)
                    node.label = f"规划起点已知通知[{ids}]"
                else:
                    node.label = "规划起点：尚未收到任何限电通知"
            else:
                parent_sig = signatures[t - 1][node.member_indices[0]]
                parent_id = key_to_id[(t - 1, parent_sig)]
                node.parent_id = parent_id
                nodes[parent_id].child_ids.append(nid)

                parent_fps = set(parent_sig)
                new_fps = [fp for fp in node.signature if fp not in parent_fps]
                node.new_notice_ids = tuple(fp[0] for fp in new_fps)
                if new_fps:
                    ids = ", ".join(node.new_notice_ids)
                    node.label = f"边界{t}公布通知[{ids}]（限电时段/上限见动作表）"
                else:
                    node.label = f"边界{t}：无新通知，沿用既有信息"

    roots = [n.node_id for n in nodes if n.parent_id is None]

    normal_index: int | None = None
    for i, sc in enumerate(problem.scenarios):
        if sc.kind == "normal":
            normal_index = i
            break

    if problem.maintenance_end is not None:
        m = problem.maintenance_end
        floor = problem.maintenance_min_soc
        if normal_index is not None:
            target = nodes[node_at[m][normal_index]]
            target.floor_soc_end = floor
        else:
            # No explicitly normal scenario: apply the maintenance floor at
            # every information state of that boundary (conservative).
            for n in nodes:
                if n.depth == m:
                    n.floor_soc_end = floor

    return InfoTree(
        nodes=nodes,
        roots=roots,
        node_at=node_at,
        signatures=signatures,
        normal_index=normal_index,
    )


def shared_node_at(tree: InfoTree, t: int, scenario_indices: Sequence[int]) -> int | None:
    """Return the common node id at depth t if all indices share one."""
    ids = {tree.node_at[t][i] for i in scenario_indices}
    return next(iter(ids)) if len(ids) == 1 else None
