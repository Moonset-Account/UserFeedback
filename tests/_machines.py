"""Synthetic in-memory machines shared by the test suite.

Everything here is locally fabricated; no external resources are used.
"""

from __future__ import annotations

import os
import sys

# ``python3 -m unittest discover -s tests`` loads test modules as top-level
# modules, so make sure the workspace root (containing the release_gate
# package) is importable without requiring installation.
_WORKSPACE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _WORKSPACE_ROOT not in sys.path:
    sys.path.insert(0, _WORKSPACE_ROOT)

from release_gate import Classification, StateMachine  # noqa: E402


def headline_machine() -> StateMachine:
    """Two branches whose first-query output is hidden for both branches.

    s0 --q1--> u0 --q2--> tA ("A-ok")
    s1 --q1--> u1 --q2--> tB ("B-ok")
    """
    states = {"s0", "s1", "u0", "u1", "tA", "tB"}
    transitions = {
        ("s0", "q1"): ("u0",),
        ("s1", "q1"): ("u1",),
        ("u0", "q2"): ("tA",),
        ("u1", "q2"): ("tB",),
    }
    return StateMachine(
        states=states,
        initial_states={"s0", "s1"},
        query_labels={"q1", "q2"},
        internal_events=set(),
        transitions=transitions,
        terminal_results={"tA": "A-ok", "tB": "B-ok"},
    )


def headline_classifications() -> tuple[Classification, Classification]:
    return (
        Classification("restricted", {"s0"}),
        Classification("wider", {"s0", "s1"}),
    )


def three_query_machine() -> StateMachine:
    """Divergence is pushed to the third query; steps 1 and 2 stay hidden."""
    states = {"s0", "s1", "a0", "a1", "b0", "b1", "tA", "tB"}
    transitions = {
        ("s0", "q1"): ("a0",),
        ("s1", "q1"): ("a1",),
        ("a0", "q2"): ("b0",),
        ("a1", "q2"): ("b1",),
        ("b0", "q3"): ("tA",),
        ("b1", "q3"): ("tB",),
    }
    return StateMachine(
        states=states,
        initial_states={"s0", "s1"},
        query_labels={"q1", "q2", "q3"},
        internal_events=set(),
        transitions=transitions,
        terminal_results={"tA": "A", "tB": "B"},
    )


def nondeterministic_machine() -> StateMachine:
    """One query has two successors; one state is a dead end."""
    transitions = {
        ("s0", "q1"): ("m",),
        ("m", "q2"): ("tA", "tB"),
    }
    return StateMachine(
        states={"s0", "m", "tA", "tB", "dead"},
        initial_states={"s0"},
        query_labels={"q1", "q2", "q3"},
        internal_events=set(),
        transitions=transitions,
        terminal_results={"tA": "A", "tB": "B"},
    )


def interleaving_machine() -> StateMachine:
    """Two concurrent internal events plus a cycle, resolved before one query."""
    transitions = {
        ("s0", "e_a"): ("s1",),
        ("s0", "e_b"): ("s2",),
        ("s1", "e_b"): ("s2",),
        ("s2", "e_a"): ("s0",),  # cycle: closure must still terminate
        ("s0", "q"): ("early",),
        ("s1", "q"): ("middle",),
        ("s2", "q"): ("late",),
    }
    return StateMachine(
        states={"s0", "s1", "s2", "early", "middle", "late"},
        initial_states={"s0"},
        query_labels={"q"},
        internal_events={"e_a", "e_b"},
        transitions=transitions,
        terminal_results={
            "early": "early-result",
            "middle": "middle-result",
            "late": "late-result",
        },
    )


def converging_machine() -> StateMachine:
    """Different beliefs converge, so visible returns stay identical."""
    transitions = {
        ("s0", "q1"): ("u",),
        ("s1", "q1"): ("u",),
        ("u", "q2"): ("t",),
    }
    return StateMachine(
        states={"s0", "s1", "u", "t"},
        initial_states={"s0", "s1"},
        query_labels={"q1", "q2"},
        internal_events=set(),
        transitions=transitions,
        terminal_results={"t": "ok"},
    )


def chain_machine(state_count: int) -> StateMachine:
    """Linear chain s0 -> s1 -> ... reused query label ``q``."""
    states = {f"s{i}" for i in range(state_count)}
    transitions = {
        (f"s{i}", "q"): (f"s{i + 1}",) for i in range(state_count - 1)
    }
    return StateMachine(
        states=states,
        initial_states={"s0"},
        query_labels={"q"},
        internal_events=set(),
        transitions=transitions,
        terminal_results={f"s{state_count - 1}": "done"},
    )
