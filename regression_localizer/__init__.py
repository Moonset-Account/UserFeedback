"""Regression fault localisation over a small commit (merge) graph.

Public API
----------
``CommitGraph``, ``FAIL``, ``PASS`` -- build and query the commit graph.
``plan_next(graph, rerunnable, observations)`` -> ``Plan`` -- next rerun.
``apply(graph, rerunnable, observations, commit, outcome)`` -> ``Plan``.
"""

from .graph import FAIL, MAX_COMMITS, PASS, CommitGraph
from .model import MAX_FLIPS, State, implied_outcome
from .planner import Plan, apply, plan_next

__all__ = [
    "CommitGraph",
    "FAIL",
    "PASS",
    "MAX_COMMITS",
    "MAX_FLIPS",
    "State",
    "implied_outcome",
    "Plan",
    "plan_next",
    "apply",
]
