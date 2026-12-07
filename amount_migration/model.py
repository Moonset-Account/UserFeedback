"""Data model and rounding primitives for the layered amount migration.

All amounts are expressed as non-negative integers in the *minimum unit* of the
new table.  A level scale ``s`` is a positive integer: recorded totals at that
level are multiples of ``s``.  Three midpoint rounding rules are supported.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import FrozenSet, Optional, Tuple

#: The three fixed reconciliation levels, in declaration order.
LEVELS: Tuple[str, str, str] = ("category", "month", "ledger")

#: Conventional key for the single ledger (general-ledger) group.
LEDGER_KEY = "*"


class MidpointRule(str, Enum):
    """Midpoint tie-breaking rule used when rounding to a multiple of ``s``."""

    #: exact midpoint rounds towards positive infinity.
    HALF_UP = "half_up"
    #: exact midpoint rounds towards negative infinity.
    HALF_DOWN = "half_down"
    #: exact midpoint rounds to the multiple with an even quotient (banker's).
    HALF_EVEN = "half_even"


def round_to_scale(x: int, s: int, rule: MidpointRule) -> int:
    """Round integer ``x`` to a multiple of ``s``.

    The convention is continuous on the integer line:

    * ``half_up``   -> midpoint rounds towards ``+inf``
    * ``half_down`` -> midpoint rounds towards ``-inf``
    * ``half_even`` -> midpoint rounds to the multiple whose quotient ``x/s``
      is even.

    The migration itself only handles non-negative amounts, but the helper is
    total for every integer ``x`` so it can be reused in tests.
    """
    if not isinstance(s, int) or s <= 0:
        raise ValueError("scale must be a positive integer")
    rule = MidpointRule(rule)
    n, r = divmod(x, s)  # n = floor(x / s), 0 <= r < s
    twice = 2 * r
    if twice < s:
        return n * s
    if twice > s:
        return (n + 1) * s
    # Exact midpoint: r == s / 2 (only possible when s is even).  The two
    # candidates are n*s (lower) and (n+1)*s (upper).
    if rule is MidpointRule.HALF_UP:
        return (n + 1) * s
    if rule is MidpointRule.HALF_DOWN:
        return n * s
    # half-even: pick the candidate whose multiple *count* is even.
    lower_even = n % 2 == 0
    upper_even = (n + 1) % 2 == 0
    if upper_even and not lower_even:
        return (n + 1) * s
    if lower_even and not upper_even:
        return n * s
    raise RuntimeError("unreachable half-even parity state")


def feasible_sum_bounds(
    recorded: int, s: int, rule: MidpointRule
) -> Tuple[int, int, FrozenSet[int]]:
    """Return the integer set of raw sums consistent with ``recorded``.

    Returns ``(low, high, excluded)``: an integer raw sum ``S`` is consistent
    with the recorded total iff ``low <= S <= high`` and ``S not in excluded``.

    The envelope spans the Voronoi cell of ``recorded`` plus its two
    neighbouring cells' midpoint rows; each midpoint rule removes exactly the
    ties that round to an adjacent multiple.  ``recorded`` must itself be a
    multiple of ``s``.
    """
    if not isinstance(s, int) or s <= 0:
        raise ValueError("scale must be a positive integer")
    rule = MidpointRule(rule)
    q, rem = divmod(recorded, s)
    if rem != 0:
        raise ValueError("recorded total must be a multiple of the level scale")

    if rule is MidpointRule.HALF_UP:
        # Every midpoint rounds to the multiple above it, so T *gains* its
        # left tie and *loses* its right tie to the next multiple.  When s is
        # odd there is no integer midpoint at all.
        if s % 2 == 1:
            d = s // 2
            return recorded - d, recorded + d, frozenset()
        return (
            recorded - (s - s // 2),
            recorded + s // 2,
            frozenset((recorded + s // 2,)),
        )

    if rule is MidpointRule.HALF_DOWN:
        # Every midpoint rounds to the multiple below it: T's left tie
        # belongs to the cell below, while T's right tie rounds into T
        # itself.  When s is odd there is no integer midpoint.
        if s % 2 == 1:
            d = s // 2
            return recorded - d, recorded + d, frozenset()
        return (
            recorded - s // 2,
            recorded + (s - s // 2),
            frozenset((recorded - s // 2,)),
        )

    # HALF_EVEN
    if s % 2 == 1:
        # No integer can sit exactly on a half-step when s is odd.
        d = s // 2
        return recorded - d, recorded + d, frozenset()

    d = s // 2
    excluded = set()
    # Left tie between (q-1)*s and q*s: it belongs to the multiple with the
    # even multiple count.  T keeps it when q is even; otherwise the even
    # neighbour below wins it.
    if q % 2 != 0:
        excluded.add(recorded - d)
    # Right tie between q*s and (q+1)*s: T keeps it when (q+1) is odd;
    # when (q+1) is even, the even neighbour above wins it.
    if (q + 1) % 2 != 1:
        excluded.add(recorded + d)
    return recorded - d, recorded + d, frozenset(excluded)


def sum_is_consistent(
    raw_sum: int, recorded: int, s: int, rule: MidpointRule
) -> bool:
    """Whether rounding ``raw_sum`` to scale ``s`` yields ``recorded``."""
    low, high, excluded = feasible_sum_bounds(recorded, s, rule)
    return low <= raw_sum <= high and raw_sum not in excluded


@dataclass(frozen=True)
class DetailRow:
    """One candidate detail line of the old ledger.

    ``reference`` is the old per-entry reference amount, ``candidate_low`` /
    ``candidate_high`` the inclusive integer range the migrated value may take.
    ``category`` and ``month`` are the group keys on the two finer levels.
    """

    row_id: int
    reference: int
    candidate_low: int
    candidate_high: int
    category: str
    month: str


@dataclass(frozen=True)
class LevelConfig:
    """Rounding configuration of one reconciliation level."""

    scale: int
    rule: MidpointRule


@dataclass(frozen=True)
class GroupTotal:
    """One recorded layered total from the old table."""

    level: str
    key: str
    recorded: int


@dataclass(frozen=True)
class GroupSpec:
    """Solver-facing group constraint: the sum over ``members`` must round to
    the recorded total, i.e. fall into ``(low, high) \\ excluded``."""

    level: str
    key: str
    members: Tuple[int, ...]
    low: int
    high: int
    excluded: FrozenSet[int]


@dataclass(frozen=True)
class DetailResult:
    """One migrated integer detail line."""

    row_id: int
    value: int
    reference: int

    @property
    def deviation(self) -> int:
        return abs(self.value - self.reference)


@dataclass(frozen=True)
class RecomputedTotal:
    """A layered total recomputed from the migrated details using old rules."""

    level: str
    key: str
    raw_sum: int
    recorded: int
    scale: int
    rule: MidpointRule

    @property
    def matches(self) -> bool:
        return round_to_scale(self.raw_sum, self.scale, self.rule) == self.recorded


@dataclass(frozen=True)
class ConflictConstraint:
    """One constraint participating in an irreducible infeasible subset."""

    kind: str  # "candidate_range" | "group_total"
    row_id: Optional[int]
    level: Optional[str]
    key: Optional[str]
    low: Optional[int]
    high: Optional[int]
    recorded: Optional[int]
    description: str


@dataclass(frozen=True)
class MigrationResult:
    """Outcome of :func:`amount_migration.migrate`."""

    feasible: bool
    details: Tuple[DetailResult, ...]
    totals: Tuple[RecomputedTotal, ...]
    objective: Optional[int]
    conflicts: Tuple[ConflictConstraint, ...]


def parse_decimal_amount(text: object, decimals: int) -> int:
    """Parse a fixed-point decimal string into integer minimum units.

    ``decimals`` is the number of fractional digits carried by the minimum
    unit.  Exponent notation and inputs with more fractional digits than
    ``decimals`` are rejected so that no silent rounding happens.
    """
    if not isinstance(decimals, int) or decimals < 0:
        raise ValueError("decimals must be a non-negative integer")
    s = str(text).strip()
    if not s:
        raise ValueError("empty amount")
    sign = 1
    if s[0] in "+-":
        sign = -1 if s[0] == "-" else 1
        s = s[1:]
    if "." in s:
        whole, frac = s.split(".")
    else:
        whole, frac = s, ""
    if whole == "":
        whole = "0"
    if not whole.isdigit() or not (frac == "" or frac.isdigit()):
        raise ValueError(f"invalid fixed-point amount: {text!r}")
    if len(frac) > decimals:
        raise ValueError(
            f"amount {text!r} has more than {decimals} fractional digits"
        )
    frac = frac.ljust(decimals, "0")
    return sign * (int(whole) * 10**decimals + (int(frac) if frac else 0))
