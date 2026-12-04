"""Abstract syntax tree for the small expression language.

Grammar (informal)::

    expr := primary ('+' primary)*
    primary := number | string | variable
             | 'let' ident '=' expr 'in' expr
             | 'fun' ident '->' expr
             | ident '(' expr ')'
             | '(' expr ')'

Every node carries an ordered list of children used both for traversal and
for stable structural comparison after re-parsing the sanitized output.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass
class Node:
    # Position of the node's leading token in the source it was parsed from.
    pos: int = field(default=-1, compare=False)
    # Filled in by the resolver: unique id of the binding this node refers to.
    binding: Optional[int] = field(default=None, compare=False)


@dataclass
class Number(Node):
    value: str = ""

    @property
    def children(self) -> List["Node"]:
        return []


@dataclass
class String(Node):
    # Raw, *un-escaped* content (the secret for a literal lives here in clear).
    raw: str = ""

    @property
    def children(self) -> List["Node"]:
        return []


@dataclass
class Variable(Node):
    name: str = ""

    @property
    def children(self) -> List["Node"]:
        return []


@dataclass
class Let(Node):
    name: str = ""
    rhs: Optional[Node] = None
    body: Optional[Node] = None
    # Unique id of the binding introduced by this let.
    binding_id: Optional[int] = field(default=None, compare=False)
    # Position of the identifier token that introduces the name.
    name_pos: int = -1

    @property
    def children(self) -> List["Node"]:
        assert self.rhs is not None and self.body is not None
        return [self.rhs, self.body]


@dataclass
class Fun(Node):
    param: str = ""
    body: Optional[Node] = None
    binding_id: Optional[int] = field(default=None, compare=False)
    name_pos: int = -1

    @property
    def children(self) -> List["Node"]:
        assert self.body is not None
        return [self.body]


@dataclass
class Call(Node):
    callee: Optional[Node] = None
    arg: Optional[Node] = None

    @property
    def children(self) -> List["Node"]:
        assert self.callee is not None and self.arg is not None
        return [self.callee, self.arg]


@dataclass
class Add(Node):
    left: Optional[Node] = None
    right: Optional[Node] = None

    @property
    def children(self) -> List["Node"]:
        assert self.left is not None and self.right is not None
        return [self.left, self.right]


# ---------------------------------------------------------------------------
# Binding bookkeeping (produced by the resolver)
# ---------------------------------------------------------------------------

@dataclass
class Binding:
    """A single definition site: a let-bound name or a function parameter."""

    bid: int
    name: str
    kind: str          # "let" or "param"
    pos: int           # position of the defining keyword/fun token
    name_pos: int      # position of the identifier token itself
    path: Tuple        # structural path (child indices) of the owning node


@dataclass
class VarRef:
    node: Variable
    binding: Optional[int]  # None means free variable
    pos: int


def walk(node: Node):
    """Depth-first pre-order traversal yielding every node."""
    yield node
    for child in node.children:
        yield from walk(child)
