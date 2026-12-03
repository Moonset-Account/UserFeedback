"""Three-party replicated secret sharing calculator for flag cross-counting.

Public API:

* :class:`RSSCalculator` -- the calculator engine (circuits, inputs, add/mul
  gates, gate-addressed repeatable delivery, acceptance reconstruction);
* :class:`PrimeField` -- the small prime field;
* :func:`split_secret`, :func:`reconstruct_shares`,
  :func:`node_pair_distribution`, :func:`check_distribution_independent` --
  share layout and exact small-field enumeration;
* :class:`Envelope`, :class:`Mailbox`, :class:`Party`, :class:`GateRun`,
  :class:`OutputReport`, :class:`Analyzer` -- protocol components;
* :func:`cross_count`, :func:`build_cross_circuit`, :func:`synthetic_flags`,
  :class:`CrossCountResult` -- the two-institution flag cross-count application.
"""

from .crosscount import (
    CrossCountResult,
    build_cross_circuit,
    cross_count,
    synthetic_flags,
)
from .engine import Analyzer, Circuit, GateRun, OutputReport, RSSCalculator
from .field import PrimeField, is_prime
from .mailbox import Envelope, Mailbox
from .party import Party, ProtocolError
from .sharing import (
    ShareTriple,
    check_distribution_independent,
    enumerate_input_views,
    node_pair_distribution,
    reconstruct_shares,
    split_secret,
)

__all__ = [
    "RSSCalculator",
    "Analyzer",
    "Circuit",
    "GateRun",
    "OutputReport",
    "PrimeField",
    "is_prime",
    "Mailbox",
    "Envelope",
    "Party",
    "ProtocolError",
    "ShareTriple",
    "split_secret",
    "reconstruct_shares",
    "node_pair_distribution",
    "check_distribution_independent",
    "enumerate_input_views",
    "cross_count",
    "build_cross_circuit",
    "synthetic_flags",
    "CrossCountResult",
]

__version__ = "1.0.0"
