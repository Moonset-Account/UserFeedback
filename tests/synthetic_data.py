"""Local synthetic fixtures for the type-resolver test suite.

Everything here is small, hand-built in-process data (no network, no files
from outside the workspace).  The headline fixture is the canonical
left/right-greedy counterexample from the task brief:

    combine( as_int(?p), as_float(?p) )

* the left subtree alone greedily fixes ``?p = int`` at cost 0;
* the right subtree alone greedily fixes ``?p = float`` at cost 0;
* merging those local choices makes the shared placeholder untypable;
* the global whole-expression optimum keeps ``?p = int`` and inserts one
  ``int -> float`` conversion (cost 1) at the right subtree boundary.
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from type_resolver import (  # noqa: E402
    Array,
    Call,
    ConversionGraph,
    Placeholder,
    Scalar,
    Signature,
    TypeResolver,
    TypeSystem,
)

# --------------------------------------------------------------------------- #
# Shared concrete types
# --------------------------------------------------------------------------- #

INT = Scalar("int")
FLT = Scalar("float")
TXT = Scalar("text")
BOOL = Scalar("bool")

ARR_INT = Array(INT)
ARR_FLT = Array(FLT)
ARR_BOOL = Array(BOOL)
ARR_ARR_INT = Array(ARR_INT)
ARR_ARR_FLT = Array(ARR_FLT)

SCALAR_TYPES = (INT, FLT, TXT)
SCALAR_AND_BOOL = (INT, FLT, TXT, BOOL)


# --------------------------------------------------------------------------- #
# Canonical greedy-counterexample graph
# --------------------------------------------------------------------------- #

# Numbers are the 1-based declaration order when no explicit number is given.
CANONICAL_EDGES = [
    (INT, FLT, 1),    # edge #1: the conversion the global optimum inserts
    (INT, TXT, 10),    # edge #2
    (FLT, TXT, 10),    # edge #3
    (BOOL, INT, 1),    # edge #4
]


def canonical_graph() -> ConversionGraph:
    return ConversionGraph(CANONICAL_EDGES)


def canonical_system(*, array_depth: int = 0) -> TypeSystem:
    return TypeSystem(SCALAR_TYPES, array_depth=array_depth)


# --------------------------------------------------------------------------- #
# Canonical signatures and query
# --------------------------------------------------------------------------- #

SIG_AS_INT = Signature.parse(
    "as_int", ["int"], "int", var=None, sig_id="as_int:int"
)
SIG_AS_FLOAT = Signature.parse(
    "as_float", ["float"], "float", var=None, sig_id="as_float:float"
)
SIG_COMBINE = Signature.parse(
    "combine", ["int", "float"], "text", var=None, sig_id="combine:int-float"
)

CANONICAL_SIGNATURES = [SIG_AS_INT, SIG_AS_FLOAT, SIG_COMBINE]


def shared_placeholder() -> Placeholder:
    """The single shared ``?p`` node reused in both subtrees."""
    return Placeholder("p")


def canonical_query(p: Placeholder | None = None) -> Call:
    """Build ``combine(as_int(?p), as_float(?p))``."""
    p = p if p is not None else shared_placeholder()
    return Call(
        "combine",
        [Call("as_int", [p]), Call("as_float", [p])],
    )


def canonical_resolver(
    *,
    system: TypeSystem | None = None,
    graph: ConversionGraph | None = None,
    signatures=CANONICAL_SIGNATURES,
) -> TypeResolver:
    return TypeResolver(
        system if system is not None else canonical_system(),
        graph if graph is not None else canonical_graph(),
        signatures,
    )


# --------------------------------------------------------------------------- #
# Reusable assertion helpers
# --------------------------------------------------------------------------- #


def calls_by_key(resolution):
    return {cr.key: cr for cr in resolution.calls}


def conversions_by_key(resolution):
    return {cv.key: cv for cv in resolution.conversions}
