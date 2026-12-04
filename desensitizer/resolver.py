"""Lexical-scope resolution.

The resolver walks the parsed tree with a scope stack and:

* assigns a unique binding id to every ``let`` definition and function
  parameter;
* links every variable occurrence to the binding it refers to (or marks it
  free);
* records *coexistence edges*: a binding gets an edge to every binding that is
  already live when it is introduced, i.e. bindings whose scopes overlap;
* records shadowing pairs (an inner definition of a name that hides an outer
  definition of the same name).
"""

from __future__ import annotations

from typing import Dict, List, Set, Tuple

from . import ast


class ResolveError(ValueError):
    pass


class Resolver:
    def __init__(self) -> None:
        self.bindings: Dict[int, ast.Binding] = {}
        self.refs: List[ast.VarRef] = []
        self.edges: Set[frozenset] = set()
        self.free: List[Tuple[ast.Variable, str]] = []
        self.shadow_pairs: List[Tuple[int, int]] = []
        self._next_id = 0
        # Each entry is one scope: dict from name to binding id.
        self._scopes: List[Dict[str, int]] = []

    # -- scope helpers -----------------------------------------------------
    def _live_binding_ids(self) -> List[int]:
        return [bid for scope in self._scopes for bid in scope.values()]

    def _lookup(self, name: str):
        for scope in reversed(self._scopes):
            if name in scope:
                return scope[name]
        return None

    def _new_binding(self, name: str, kind: str, pos: int,
                     name_pos: int, path: Tuple) -> int:
        bid = self._next_id
        self._next_id += 1
        # Coexistence: the new binding overlaps with everything currently live
        # except an outer same-name binding (that one is shadowed; same-name
        # bindings form one equivalence class at coloring time anyway).
        for other in self._live_binding_ids():
            if self.bindings[other].name != name:
                self.edges.add(frozenset((bid, other)))
            else:
                self.shadow_pairs.append((bid, other))
        self.bindings[bid] = ast.Binding(
            bid=bid, name=name, kind=kind, pos=pos,
            name_pos=name_pos, path=path,
        )
        return bid

    # -- traversal ---------------------------------------------------------
    def resolve(self, root: ast.Node) -> None:
        self._visit(root, ())

    def _visit(self, node: ast.Node, path: Tuple) -> None:
        if isinstance(node, ast.Number) or isinstance(node, ast.String):
            return

        if isinstance(node, ast.Variable):
            bid = self._lookup(node.name)
            node.binding = bid
            self.refs.append(
                ast.VarRef(node=node, binding=bid, pos=node.pos)
            )
            if bid is None:
                self.free.append((node, node.name))
            return

        if isinstance(node, ast.Let):
            bid = self._new_binding(
                node.name, "let", node.pos, node.name_pos, path
            )
            node.binding_id = bid
            # The right-hand side is evaluated *outside* the new scope.
            self._visit(node.rhs, path + (0,))
            self._scopes.append({node.name: bid})
            self._visit(node.body, path + (1,))
            self._scopes.pop()
            return

        if isinstance(node, ast.Fun):
            bid = self._new_binding(
                node.param, "param", node.pos, node.name_pos, path
            )
            node.binding_id = bid
            self._scopes.append({node.param: bid})
            self._visit(node.body, path + (0,))
            self._scopes.pop()
            return

        if isinstance(node, ast.Call):
            self._visit(node.callee, path + (0,))
            self._visit(node.arg, path + (1,))
            return

        if isinstance(node, ast.Add):
            self._visit(node.left, path + (0,))
            self._visit(node.right, path + (1,))
            return

        raise ResolveError(f"unknown node type {type(node)!r}")  # pragma: no cover


def resolve(root: ast.Node) -> Resolver:
    resolver = Resolver()
    resolver.resolve(root)
    return resolver
