"""Acceptance-proof trimmer.

Public API::

    from proof_trimmer import load_graph, trim, verify_result, TrimmingError

    graph = load_graph("graph.json")
    result = trim(graph, version_id="v1", ceiling="partner")
    if result.feasible:
        verify_result(graph, "v1", result)
        print(result.selection, result.total_size)
    else:
        for gap in result.gaps:
            print(gap.check, gap.reason)
"""

from .disclosure import DISCLOSURE_ORDER, DISCLOSURE_RANK
from .loader import load_graph, loads_graph
from .model import Graph, Package, TrimmingError, Version, parse_graph
from .solver import (
    BlockedCandidate,
    Gap,
    TrimResult,
    Witness,
    trim,
    verify_result,
)

__all__ = [
    "BlockedCandidate",
    "DISCLOSURE_ORDER",
    "DISCLOSURE_RANK",
    "Gap",
    "Graph",
    "Package",
    "TrimResult",
    "TrimmingError",
    "Version",
    "Witness",
    "load_graph",
    "loads_graph",
    "parse_graph",
    "trim",
    "verify_result",
]

__version__ = "1.0.0"
