"""Token issuance planner.

Optimization order (lexicographic):

1. minimize the number of node rotations needed to invalidate every
   non-expired token whose subtree contains an unauthorized leaf;
2. subject to that, minimize the number of newly issued tokens.

Safety invariants always enforced by the returned plan:

* every newly issued or reused token's subtree contains only authorized
  leaves (no token opens a single unauthorized leaf);
* every authorized leaf is covered by at least one active token;
* every non-expired out-of-bounds old token is invalidated by a rotation.

Modeling decisions (see README):

* a rotation may only be placed on a node that itself holds a non-expired
  out-of-bounds token — rotating a clean ancestor would invalidate healthy
  tokens without any revocation benefit and is never needed for optimality;
* rotating node ``u`` invalidates old tokens at ``u`` and every descendant
  (the whole subtree depends on that node's key generation);
* expired tokens are simply dead: they neither cover leaves nor require a
  rotation, but they are still reported in the old-token audit;
* old tokens default to key generation 0; a rotation bumps the generation
  path, so a new token at node ``v`` gets generation 1 iff the root-to-``v``
  path contains a rotated node.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .common import PlannerError, to_epoch
from .tree import Tree, build_tree

__all__ = [
    "OldTokenView",
    "Rotation",
    "NewToken",
    "LeafRow",
    "PlanResult",
    "plan",
]


@dataclass(frozen=True)
class OldTokenView:
    """Classification result for one old token."""

    token_id: str
    node: str
    expires_at: float
    expired: bool
    safe: bool
    reusable: bool
    invalidated_by: str | None  # nearest rotated ancestor (or self)
    covered_leaves: tuple[str, ...]
    generation: int = 0

    def to_dict(self, order_index: Mapping[str, int]) -> dict[str, Any]:
        return {
            "token_id": self.token_id,
            "node": self.node,
            "expires_at": self.expires_at,
            "expired": self.expired,
            "safe": self.safe,
            "reusable": self.reusable,
            "invalidated_by": self.invalidated_by,
            "generation": self.generation,
            "covered_leaves": sorted(self.covered_leaves, key=order_index.get),
        }


@dataclass
class Rotation:
    node: str
    from_generation: int
    to_generation: int
    invalidates_tokens: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "node": self.node,
            "from_generation": self.from_generation,
            "to_generation": self.to_generation,
            "invalidates_tokens": sorted(self.invalidates_tokens),
        }


@dataclass
class NewToken:
    token_id: str
    node: str
    generation: int
    covers: tuple[str, ...]

    def to_dict(self, order_index: Mapping[str, int]) -> dict[str, Any]:
        return {
            "token_id": self.token_id,
            "node": self.node,
            "generation": self.generation,
            "covers": sorted(self.covers, key=order_index.get),
        }


@dataclass
class LeafRow:
    leaf: str
    authorized: bool
    covered_by_old: list[str] = field(default_factory=list)
    covered_by_new: list[str] = field(default_factory=list)
    blocked_expired: list[str] = field(default_factory=list)
    blocked_rotated: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "leaf": self.leaf,
            "authorized": self.authorized,
            "covered_by_old": sorted(self.covered_by_old),
            "covered_by_new": sorted(self.covered_by_new),
            "blocked_expired": sorted(self.blocked_expired),
            "blocked_rotated": sorted(self.blocked_rotated),
        }


@dataclass
class PlanResult:
    tree: Tree
    authorized: frozenset[str]
    old_tokens: list[OldTokenView]
    rotations: list[Rotation]
    rotated_nodes: frozenset[str]
    reused: list[OldTokenView]
    new_tokens: list[NewToken]
    leaf_rows: list[LeafRow]

    def to_dict(self) -> dict[str, Any]:
        index = self.tree.index
        return {
            "summary": {
                "rotations": len(self.rotations),
                "new_tokens": len(self.new_tokens),
                "reused_tokens": len(self.reused),
                "authorized_leaf_count": len(self.authorized),
            },
            "rotations": [r.to_dict() for r in self.rotations],
            "new_tokens": [t.to_dict(index) for t in self.new_tokens],
            "reused_tokens": [t.to_dict(index) for t in self.reused],
            "old_token_report": [
                t.to_dict(index) for t in self.old_tokens
            ],
            "leaf_authorization": [row.to_dict() for row in self.leaf_rows],
        }


def _parse_old_tokens(
    spec: Any, tree: Tree, now: float
) -> list[tuple[str, str, float]]:
    if spec is None:
        return []
    if not isinstance(spec, list):
        raise PlannerError("old_tokens must be a list")

    parsed: list[tuple[str, str, float]] = []
    seen_ids: set[str] = set()
    for i, entry in enumerate(spec):
        if not isinstance(entry, Mapping):
            raise PlannerError(f"old_tokens[{i}] must be an object")
        node = entry.get("node")
        if node is None:
            raise PlannerError(f"old_tokens[{i}] is missing 'node'")
        node = str(node)
        if node not in tree.parent:
            raise PlannerError(
                f"old_tokens[{i}] references unknown node {node!r}"
            )
        if "expires_at" not in entry:
            raise PlannerError(
                f"old_tokens[{i}] is missing 'expires_at'"
            )
        expires = to_epoch(entry["expires_at"], f"old_tokens[{i}].expires_at")

        token_id = entry.get("token_id")
        if token_id is None:
            token_id = f"old-{i + 1}"
        token_id = str(token_id)
        if token_id in seen_ids:
            raise PlannerError(f"duplicate old token id {token_id!r}")
        seen_ids.add(token_id)
        parsed.append((token_id, node, expires))
    return parsed


def _parse_authorized(spec: Any, tree: Tree) -> frozenset[str]:
    if spec is None:
        return frozenset()
    if not isinstance(spec, list):
        raise PlannerError("authorized_leaves must be a list")
    authorized: set[str] = set()
    for item in spec:
        leaf = str(item)
        if leaf not in tree.leaf_set:
            raise PlannerError(
                f"authorized entry {leaf!r} is not a leaf of the tree"
            )
        authorized.add(leaf)
    return frozenset(authorized)


def plan(request: Mapping[str, Any]) -> PlanResult:
    """Compute a minimum-rotation, minimum-new-token issuance plan.

    Expected request keys:

    ``tree``          (required) supported layouts see :func:`build_tree`
    ``authorized_leaves`` (list, default empty)
    ``old_tokens``    (list of ``{token_id?, node, expires_at}``)
    ``now``           (numeric epoch or ISO-8601 string; default 0)
    """

    if not isinstance(request, Mapping):
        raise PlannerError("request must be a JSON-like object")
    if "tree" not in request:
        raise PlannerError("request is missing 'tree'")

    tree = build_tree(request["tree"])
    now = to_epoch(request.get("now", 0), "now")
    authorized = _parse_authorized(request.get("authorized_leaves"), tree)
    raw_tokens = _parse_old_tokens(request.get("old_tokens"), tree, now)

    # ------------------------------------------------------------------
    # 1. Classify every old token.
    # ------------------------------------------------------------------
    token_views: dict[str, OldTokenView] = {}
    unsafe_live_nodes: set[str] = set()
    for token_id, node, expires in raw_tokens:
        leaves = tree.subtree_leaves[node]
        expired = expires <= now
        safe = leaves <= authorized
        if not expired and not safe:
            unsafe_live_nodes.add(node)
        token_views[token_id] = OldTokenView(
            token_id=token_id,
            node=node,
            expires_at=expires,
            expired=expired,
            safe=safe,
            reusable=False,  # decided after rotations are known
            invalidated_by=None,
            covered_leaves=tuple(sorted(leaves, key=tree.index.get)),
        )

    # ------------------------------------------------------------------
    # 2. Minimum rotation set.
    #
    # Rotations are only valid on nodes holding a live unsafe token.  Node u
    # invalidates every such token whose node lies in u's subtree, so the
    # minimum hitting set is exactly the set of topmost unsafe nodes.
    # ------------------------------------------------------------------
    topmost = sorted(
        (
            node
            for node in unsafe_live_nodes
            if not (tree.ancestors[node] & unsafe_live_nodes)
        ),
        key=tree.order_key,
    )
    rotated = frozenset(topmost)

    rotations: dict[str, Rotation] = {
        node: Rotation(
            node=node,
            from_generation=0,
            to_generation=1,
        )
        for node in topmost
    }

    def invalidating_rotation(node: str) -> str | None:
        """Nearest rotated node on the root-to-node path (self included)."""

        if node in rotated:
            return node
        hits = tree.ancestors[node] & rotated
        if not hits:
            return None
        return max(hits, key=tree.order_key)

    # ------------------------------------------------------------------
    # 3. Apply rotations: live safe tokens under a rotated subtree die too.
    # ------------------------------------------------------------------
    reusable: list[OldTokenView] = []
    updated_views: dict[str, OldTokenView] = {}
    for token_id, view in token_views.items():
        if view.expired:
            updated_views[token_id] = view
            continue
        killer = invalidating_rotation(view.node)
        if killer is not None:
            rotations[killer].invalidates_tokens.append(token_id)
            updated_views[token_id] = OldTokenView(
                token_id=view.token_id,
                node=view.node,
                expires_at=view.expires_at,
                expired=False,
                safe=view.safe,
                reusable=False,
                invalidated_by=killer,
                covered_leaves=view.covered_leaves,
            )
            continue
        if not view.safe:
            # Defensive: every live unsafe token must have been hit above.
            raise PlannerError(
                f"internal error: unsafe token {token_id!r} left unrotated"
            )
        kept = OldTokenView(
            token_id=view.token_id,
            node=view.node,
            expires_at=view.expires_at,
            expired=False,
            safe=True,
            reusable=True,
            invalidated_by=None,
            covered_leaves=view.covered_leaves,
        )
        updated_views[token_id] = kept
        reusable.append(kept)

    reusable.sort(key=lambda v: (tree.order_key(v.node), v.token_id))
    for rotation in rotations.values():
        rotation.invalidates_tokens.sort()

    # ------------------------------------------------------------------
    # 4. Leaves already covered by reusable old tokens.
    # ------------------------------------------------------------------
    already_covered: set[str] = set()
    for view in reusable:
        already_covered.update(view.covered_leaves)
    # Reusable tokens are safe, so they can never cover unauthorized leaves.
    assert already_covered <= authorized

    # ------------------------------------------------------------------
    # 5. Maximal safe nodes.  A node is safe when its subtree holds only
    # authorized leaves.  Maximal safe nodes partition the authorized
    # region; each one that still has uncovered leaves needs exactly one
    # new token, which is the minimum possible count.
    # ------------------------------------------------------------------
    safe_nodes: set[str] = set()
    for node in tree.preorder:
        if tree.subtree_leaves[node] <= authorized:
            safe_nodes.add(node)

    maximal_safe: list[str] = []
    for node in safe_nodes:
        parent = tree.parent[node]
        if parent is None or parent not in safe_nodes:
            maximal_safe.append(node)
    maximal_safe.sort(key=tree.order_key)

    new_tokens: list[NewToken] = []
    for i, node in enumerate(maximal_safe):
        remaining = tree.subtree_leaves[node] - already_covered
        if not remaining:
            continue
        generation = 1 if invalidating_rotation(node) is not None else 0
        new_tokens.append(
            NewToken(
                token_id=f"new-{i + 1}",
                node=node,
                generation=generation,
                covers=tuple(sorted(remaining, key=tree.index.get)),
            )
        )

    # ------------------------------------------------------------------
    # 6. Per-leaf, independently checkable authorization table.
    # ------------------------------------------------------------------
    rows: list[LeafRow] = []
    for leaf in tree.leaves:
        row = LeafRow(leaf=leaf, authorized=leaf in authorized)
        for token_id, view in updated_views.items():
            if leaf not in view.covered_leaves:
                continue
            if view.expired:
                row.blocked_expired.append(token_id)
            elif view.invalidated_by is not None:
                row.blocked_rotated.append(token_id)
            elif view.reusable:
                row.covered_by_old.append(token_id)
            # Live unsafe tokens are always in the rotated set and hence
            # already classified as blocked_rotated.
        for token in new_tokens:
            if leaf in token.covers:
                row.covered_by_new.append(token.token_id)
        rows.append(row)

    result = PlanResult(
        tree=tree,
        authorized=authorized,
        old_tokens=[updated_views[raw[0]] for raw in raw_tokens],
        rotations=[rotations[node] for node in topmost],
        rotated_nodes=rotated,
        reused=reusable,
        new_tokens=new_tokens,
        leaf_rows=rows,
    )
    _verify(result)
    return result


def _verify(result: PlanResult) -> None:
    """Built-in independent re-check of every security/coverage invariant."""

    tree = result.tree

    # No active token may touch an unauthorized leaf.
    for view in result.reused:
        if not set(view.covered_leaves) <= result.authorized:
            raise PlannerError(
                f"reused token {view.token_id!r} exposes an unauthorized leaf"
            )
    for token in result.new_tokens:
        if not set(token.covers) <= result.authorized:
            raise PlannerError(
                f"new token {token.token_id!r} exposes an unauthorized leaf"
            )
        if not set(token.covers) <= tree.subtree_leaves[token.node]:
            raise PlannerError(
                f"new token {token.token_id!r} covers leaves outside its node"
            )

    # Every authorized leaf must be covered by at least one active token.
    for row in result.leaf_rows:
        if row.authorized and not (row.covered_by_old or row.covered_by_new):
            raise PlannerError(
                f"authorized leaf {row.leaf!r} is left without coverage"
            )
        if not row.authorized and (row.covered_by_old or row.covered_by_new):
            raise PlannerError(
                f"unauthorized leaf {row.leaf!r} receives active coverage"
            )

    # Every non-expired out-of-bounds token must be invalidated.
    for view in result.old_tokens:
        if view.expired:
            if view.invalidated_by is not None:
                raise PlannerError("expired token must not need a rotation")
            continue
        if not view.safe and view.invalidated_by is None:
            raise PlannerError(
                f"live unsafe token {view.token_id!r} was not invalidated"
            )
        if view.safe and view.reusable and view.invalidated_by is not None:
            raise PlannerError(
                f"reused token {view.token_id!r} is also marked invalidated"
            )
