"""Cross-counting of flag bits for two institutions over one synthetic sample.

Institution A owns flag vector ``flags_a`` and institution B owns ``flags_b``
for the *same* ordered synthetic sample set.  The requested cross-count is the
number of samples flagged by **both** institutions::

    cross_total = sum_j flags_a[j] * flags_b[j]

The circuit evaluates one multiplication (AND over ``F_p``) per sample and
adds the products with local addition gates.  The analysis/acceptance side
only receives the three output shares of the final total and reconstructs the
residue modulo ``p``.  Per-institution flag totals are produced the same way
when requested, so the analysis side never sees individual flags.

Semantics note: reconstruction is exact as an integer when ``p`` is larger
than the maximum possible count (``len(samples)``).  With a smaller field the
reported value is the count modulo ``p``; tests exercise both regimes.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from .engine import OutputReport, RSSCalculator


@dataclass(frozen=True)
class CrossCountResult:
    """Outcome of one cross-count evaluation."""

    circuit_id: str
    p: int
    sample_count: int
    flags_a: Tuple[int, ...]
    flags_b: Tuple[int, ...]
    cross_exact: int          # plaintext integer oracle: sum(a_j*b_j)
    cross_residue: int        # reconstructed field total (cross_exact mod p)
    total_a_exact: int
    total_b_exact: int
    total_a_residue: int
    total_b_residue: int
    report: OutputReport
    total_a_report: Optional[OutputReport] = None
    total_b_report: Optional[OutputReport] = None

    @property
    def shares(self) -> Tuple[int, int, int]:
        return self.report.shares


def synthetic_flags(
    n: int,
    seed: int = 42,
    *,
    mode: str = "random",
) -> Tuple[List[int], List[int]]:
    """Generate deterministic local synthetic flag vectors.

    Modes:

    * ``"random"`` -- independent uniform bits for both institutions;
    * ``"identical"`` -- both institutions flag the same random subset;
    * ``"disjoint"`` -- non-overlapping flag sets (cross count 0);
    * ``"all"`` -- every flag is 1 (cross count ``n``);
    * ``"none"`` -- every flag is 0 (cross count 0).
    """
    if n < 0:
        raise ValueError("n must be >= 0")
    rng = random.Random(seed)
    if mode == "random":
        a = [rng.randrange(2) for _ in range(n)]
        b = [rng.randrange(2) for _ in range(n)]
    elif mode == "identical":
        a = [rng.randrange(2) for _ in range(n)]
        b = list(a)
    elif mode == "disjoint":
        # At each sample the two institutions' flags are complementary, so no
        # sample is flagged by both: the cross-count is exactly 0.
        a = [rng.randrange(2) for _ in range(n)]
        b = [1 - v for v in a]
    elif mode == "all":
        a = [1] * n
        b = [1] * n
    elif mode == "none":
        a = [0] * n
        b = [0] * n
    else:
        raise ValueError(f"unknown synthetic mode {mode!r}")
    return a, b


def build_cross_circuit(
    engine: RSSCalculator,
    circuit_id: str,
    flags_a: Sequence[int],
    flags_b: Sequence[int],
    *,
    compute_side_totals: bool = True,
) -> Tuple[str, Optional[str], Optional[str]]:
    """Build (but do not deliver scheduling for) the cross-count circuit.

    All multiplication gates are *prepared and delivered immediately* via
    :meth:`RSSCalculator.mul` (normal sequential evaluation).  For explicit
    interleaving/redelivery schedules use the lower-level engine API directly
    (see ``tests/test_delivery_interleaving.py``).

    Returns ``(cross_wire, total_a_wire, total_b_wire)``; side-total wires are
    ``None`` when ``compute_side_totals`` is false or the sample set is empty
    for that side.
    """
    n = len(flags_a)
    if len(flags_b) != n:
        raise ValueError("flags_a and flags_b must have the same length")
    engine.create_circuit(circuit_id)

    prod_wires: List[str] = []
    a_wires: List[str] = []
    b_wires: List[str] = []
    for j, (xa, xb) in enumerate(zip(flags_a, flags_b)):
        wa = engine.add_input(circuit_id, f"A_{j}", int(xa))
        wb = engine.add_input(circuit_id, f"B_{j}", int(xb))
        a_wires.append(wa)
        b_wires.append(wb)
        prod = engine.mul(circuit_id, f"AND_{j}", wa, wb)
        prod_wires.append(prod)

    if prod_wires:
        cross_wire = prod_wires[0]
        for j in range(1, n):
            cross_wire = engine.add(
                circuit_id, f"SUM_{j}", cross_wire, prod_wires[j]
            )
    else:
        cross_wire = engine.add_constant(circuit_id, "CROSS_ZERO", 0)

    total_a_wire: Optional[str] = None
    total_b_wire: Optional[str] = None
    if compute_side_totals:
        if a_wires:
            total_a_wire = a_wires[0]
            for j in range(1, n):
                total_a_wire = engine.add(
                    circuit_id, f"TOTA_{j}", total_a_wire, a_wires[j]
                )
        else:
            total_a_wire = engine.add_constant(circuit_id, "TOTAL_A_ZERO", 0)
        if b_wires:
            total_b_wire = b_wires[0]
            for j in range(1, n):
                total_b_wire = engine.add(
                    circuit_id, f"TOTB_{j}", total_b_wire, b_wires[j]
                )
        else:
            total_b_wire = engine.add_constant(circuit_id, "TOTAL_B_ZERO", 0)

    return cross_wire, total_a_wire, total_b_wire


def cross_count(
    flags_a: Sequence[int],
    flags_b: Sequence[int],
    *,
    p: int = 7,
    rng: Optional[object] = None,
    engine: Optional[RSSCalculator] = None,
    circuit_id: str = "cross-count",
    compute_side_totals: bool = True,
) -> CrossCountResult:
    """End-to-end cross-count evaluation with a fresh (or supplied) engine.

    The returned :class:`CrossCountResult` carries the reconstructed residues
    and the exact plaintext oracle values (the oracle is test/demo scaffolding;
    the analysis endpoint itself only sees :attr:`CrossCountResult.report`).
    """
    flags_a = tuple(int(x) for x in flags_a)
    flags_b = tuple(int(x) for x in flags_b)
    if engine is None:
        engine = RSSCalculator(p=p, rng=rng)
    elif engine.p != p:
        raise ValueError(
            f"engine field p={engine.p} does not match requested p={p}"
        )

    cross_wire, ta_wire, tb_wire = build_cross_circuit(
        engine,
        circuit_id,
        flags_a,
        flags_b,
        compute_side_totals=compute_side_totals,
    )

    report = engine.output_report(circuit_id, cross_wire)
    ta_report = (
        engine.output_report(circuit_id, ta_wire) if ta_wire is not None else None
    )
    tb_report = (
        engine.output_report(circuit_id, tb_wire) if tb_wire is not None else None
    )

    cross_exact = sum(a * b for a, b in zip(flags_a, flags_b))
    total_a_exact = sum(flags_a)
    total_b_exact = sum(flags_b)

    return CrossCountResult(
        circuit_id=circuit_id,
        p=p,
        sample_count=len(flags_a),
        flags_a=flags_a,
        flags_b=flags_b,
        cross_exact=cross_exact,
        cross_residue=report.total,
        total_a_exact=total_a_exact,
        total_b_exact=total_b_exact,
        total_a_residue=(ta_report.total if ta_report else 0),
        total_b_residue=(tb_report.total if tb_report else 0),
        report=report,
        total_a_report=ta_report,
        total_b_report=tb_report,
    )
