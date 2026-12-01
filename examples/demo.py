#!/usr/bin/env python3
"""Runnable local synthetic demo for the type_resolver package.

Run from the workspace root:

    python3 examples/demo.py

It builds the canonical left/right-greedy counterexample from the task brief,
prints the global optimum, and shows the naive subtree greedy failure.  It uses
only in-process synthetic data and the standard library.
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from type_resolver import (  # noqa: E402
    Call,
    ConversionGraph,
    GreedySharedParameterConflict,
    Placeholder,
    ResolutionStatus,
    Scalar,
    Signature,
    TypeResolver,
    TypeSystem,
    greedy_resolve_by_subtrees,
)


def build():
    int_t = Scalar("int")
    float_t = Scalar("float")
    text_t = Scalar("text")

    system = TypeSystem((int_t, float_t, text_t), array_depth=0)
    graph = ConversionGraph([
        (int_t, float_t, 1),   # #1
        (int_t, text_t, 10),   # #2
        (float_t, text_t, 10),  # #3
    ])
    signatures = [
        Signature.parse("as_int", ["int"], "int", var=None, sig_id="as_int:int"),
        Signature.parse("as_float", ["float"], "float", var=None, sig_id="as_float:float"),
        Signature.parse("combine", ["int", "float"], "text", var=None, sig_id="combine:if"),
    ]
    resolver = TypeResolver(system, graph, signatures)

    p = Placeholder("p")  # shared placeholder across both subtrees
    query = Call("combine", [
        Call("as_int", [p]),
        Call("as_float", [p]),
    ])
    return resolver, query


def main() -> int:
    resolver, query = build()

    print("=== Global whole-expression resolution ===")
    result = resolver.resolve(query)
    print("status:", result.status.value, "| best total cost:", result.best_cost,
          "| optimal solutions:", len(result.solutions))
    print(result.solutions[0].render_report())

    print("\n=== Naive per-subtree greedy baseline ===")
    for i, arg in enumerate(query.args):
        sub = resolver.resolve(arg)
        binding = sub.solutions[0].placeholder_types
        print(f"subtree arg{i} local best: cost={sub.best_cost} binding={ {k: str(v) for k, v in binding.items()} }")
    try:
        greedy_resolve_by_subtrees(resolver, query)
    except GreedySharedParameterConflict as exc:
        print("greedy merge failed as expected:")
        for name, detail in exc.bindings.items():
            conflicts = [(i, str(t)) for i, t in detail["conflicting_subtrees"]]
            print(f"  placeholder {name!r}: first binding={detail['first_source_type']}, "
                  f"conflicting={conflicts}")

    print("\n=== Ambiguity vs no-feasible quick check ===")
    amb_sigs = [
        Signature.parse("pair", ["int", "int"], "int", var=None, sig_id="PI"),
        Signature.parse("pair", ["float", "float"], "float", var=None, sig_id="PF"),
    ]
    amb = TypeResolver(resolver.type_system, resolver.graph, amb_sigs).resolve(
        Call("pair", [Placeholder("p"), Placeholder("p")])
    )
    print("equal-cost overloads ->", amb.status.value, "solutions:", len(amb.solutions))

    # Direct no-feasible demonstration: text cannot reach int in this graph.
    f_int = [Signature.parse("only_int", ["int"], "int", var=None, sig_id="only-int")]
    nf = TypeResolver(resolver.type_system, resolver.graph, f_int).resolve(
        Call("only_int", [Placeholder("p", source_type=Scalar("text"))])
    )
    print("text -> int only overload ->", nf.status.value, "| diagnostics:", nf.diagnostics[:1])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
