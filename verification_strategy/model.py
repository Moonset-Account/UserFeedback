"""Core domain model for the identity-verification challenge strategy library.

The library solves the following problem (see README.md for the full
specification):

* A finite set of candidate identities is given.
* A finite set of approved challenges may be asked, each at most once per
  session, each with a numeric cost.
* For every candidate and every challenge there is a finite, non-empty set of
  answers that candidate may give.
* At most ``max_rounds`` challenges may be issued in one session.
* A branch may only be closed with a confirmed identity when exactly one
  candidate remains on that answer branch.
* A challenge may come back with the special :data:`UNAVAILABLE` receipt
  ("the challenge is temporarily unavailable").  That receipt must not remove
  anybody from the candidate set, but it consumes one round and the challenge
  cannot be issued again.

All public types are importable from :mod:`verification_strategy`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Hashable, Iterable, Mapping, Sequence

__all__ = [
    "UNAVAILABLE",
    "UnavailableReceipt",
    "Challenge",
    "VerificationProblem",
    "Step",
    "DecisionNode",
    "Strategy",
    "Transcript",
    "BranchWitness",
    "SolveOutcome",
    "VerificationError",
    "ProblemValidationError",
    "UnknownReceiptError",
    "SessionAlreadyFinishedError",
    "InfeasibleVerification",
    "coerce_receipt",
    "is_unavailable",
]


# ---------------------------------------------------------------------------
# Special receipt
# ---------------------------------------------------------------------------


class UnavailableReceipt:
    """Sentinel receipt for a temporarily unavailable challenge.

    Unlike a real answer this receipt filters out no candidate identities.
    The singleton :data:`UNAVAILABLE` is the canonical value used by the
    solver and the executor.
    """

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return "UNAVAILABLE"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return "UNAVAILABLE"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, UnavailableReceipt)

    def __hash__(self) -> int:
        return hash("UnavailableReceipt")

    def __reduce__(self) -> tuple[type["UnavailableReceipt"], tuple[()]]:
        return (UnavailableReceipt, ())


#: The canonical "challenge temporarily unavailable" receipt.
UNAVAILABLE = UnavailableReceipt()

#: String code accepted as an alias for :data:`UNAVAILABLE` (e.g. when loading
#: data from plain mappings / JSON).  Real answer values should avoid it.
UNAVAILABLE_CODE = "@verification/unavailable"


def is_unavailable(receipt: Any) -> bool:
    """Return whether *receipt* denotes the unavailable receipt."""
    return isinstance(receipt, UnavailableReceipt) or receipt == UNAVAILABLE_CODE


def coerce_receipt(receipt: Any) -> Any:
    """Normalise an externally supplied receipt to the in-memory sentinel."""
    if is_unavailable(receipt):
        return UNAVAILABLE
    return receipt


# ---------------------------------------------------------------------------
# Input description
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Challenge:
    """An approved verification challenge.

    Attributes:
        id: Stable challenge identifier (hashable string recommended).
        cost: Non-negative cost incurred when the challenge is issued.
    """

    id: str
    cost: float | int = 1


@dataclass(frozen=True)
class VerificationProblem:
    """Raw, user-supplied description of a verification session.

    Args:
        candidates: Mapping ``candidate_id -> (challenge_id -> answer set)``.
            Each answer-set value may be a single hashable answer (strings are
            treated as one answer, never as a character collection) or any
            finite iterable of hashable answers (``set``/``frozenset``/
            ``list``/``tuple``/...).  Every candidate must provide a non-empty
            answer set for every challenge.
        challenges: Mapping ``challenge_id -> cost`` or
            ``challenge_id -> Challenge``.  Iteration order defines the
            deterministic tie-break order of the solver.
        max_rounds: Maximum number of challenge issues in one session
            (including issues answered with :data:`UNAVAILABLE`).
        unavailable_limit: Maximum number of unavailable receipts allowed in
            one session.  ``1`` (the default) matches the statement's
            "one challenge may be temporarily unavailable"; ``0`` disables
            the receipt entirely; ``None`` means an unavailable receipt may
            occur after every issue.
        charge_unavailable: When ``True`` (default) the cost of an issued
            challenge is counted even if its receipt is unavailable.  Set to
            ``False`` to model an outage as a zero-cost attempt.
        name: Optional human-readable name used in reports.
    """

    candidates: Mapping[Any, Mapping[Any, Any]]
    challenges: Mapping[Any, "int | float | Challenge"]
    max_rounds: int
    unavailable_limit: int | None = 1
    charge_unavailable: bool = True
    name: str | None = None


# ---------------------------------------------------------------------------
# Strategy tree and witness
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Step:
    """One issued challenge together with the receipt that came back."""

    challenge: Any
    receipt: Any

    @property
    def unavailable(self) -> bool:
        return is_unavailable(self.receipt)

    def describe(self) -> str:
        receipt = "UNAVAILABLE" if self.unavailable else repr(self.receipt)
        return f"ask {self.challenge!r} -> {receipt}"


@dataclass
class DecisionNode:
    """A node of the executable strategy tree.

    At an internal node :attr:`challenge` is the challenge the verifier should
    issue next and :attr:`outcomes` maps every allowed receipt to the node the
    session moves to.  At a terminal (confirmation) node :attr:`challenge` is
    ``None`` and :attr:`confirm`` is the unique candidate identity.

    ``candidates`` lists the candidate ids still consistent with the path
    from the root to this node (sorted for determinism).
    """

    candidates: tuple[Any, ...]
    challenge: Any | None = None
    confirm: Any | None = None
    outcomes: dict[Any, "DecisionNode"] = field(default_factory=dict)
    note: str = ""

    @property
    def is_confirmation(self) -> bool:
        return self.challenge is None

    def receipts(self) -> tuple[Any, ...]:
        """All receipts that have a continuation at this node."""
        return tuple(self.outcomes.keys())

    def child(self, receipt: Any) -> "DecisionNode":
        """Return the continuation for *receipt*.

        The string code :data:`UNAVAILABLE_CODE` is accepted as an alias for
        :data:`UNAVAILABLE`.  Raises :class:`UnknownReceiptError` if the
        receipt is not an allowed outcome at this node.
        """
        key = coerce_receipt(receipt)
        try:
            return self.outcomes[key]
        except KeyError:
            allowed = ", ".join(
                "UNAVAILABLE" if is_unavailable(r) else repr(r)
                for r in self.outcomes
            )
            raise UnknownReceiptError(
                f"receipt {receipt!r} is not allowed at node "
                f"candidates={self.candidates!r}; allowed receipts: {allowed}"
            ) from None


@dataclass(frozen=True)
class Transcript:
    """One complete root-to-leaf path through a :class:`Strategy`."""

    steps: tuple[Step, ...]
    confirmation: Any
    cost: int | float
    rounds: int


@dataclass
class Strategy:
    """A feasible, worst-case-cost-minimal executable policy."""

    root: DecisionNode
    worst_case_cost: int | float
    worst_case_rounds: int
    costs: Mapping[Any, int | float]
    unavailable_limit: int | None
    name: str | None = None
    charge_unavailable: bool = True

    @property
    def feasible(self) -> bool:
        return True

    def path_cost(self, steps: Sequence[Step]) -> float:
        total: float = 0
        for step in steps:
            if step.unavailable and not self.charge_unavailable:
                continue
            total += self.costs[step.challenge]
        return total

    def iter_transcripts(self) -> Iterable[Transcript]:
        """Yield every allowed root-to-confirmation transcript."""
        yield from _iter_transcripts(self.root, self.costs, self.charge_unavailable)

    def describe(self, indent: int = 0) -> str:
        """Render the strategy as an indented, human-readable plan."""
        lines: list[str] = []
        _describe_node(self.root, lines, indent, costs=self.costs)
        header = (
            f"Strategy{(' ' + repr(self.name)) if self.name else ''}: "
            f"worst_case_cost={_fmt_num(self.worst_case_cost)}, "
            f"worst_case_rounds={self.worst_case_rounds}, "
            f"unavailable_limit={self.unavailable_limit}"
        )
        return header + "\n" + "\n".join(lines)


@dataclass(frozen=True)
class BranchWitness:
    """A transcript that ends at an indistinguishable branch.

    Returned instead of a :class:`Strategy` when no policy can guarantee
    completion within the remaining rounds.  A reviewer can replay
    :attr:`steps` step by step and inspect :attr:`candidates`.
    """

    steps: tuple[Step, ...]
    candidates: tuple[Any, ...]
    rounds_remaining: int
    challenges_used: tuple[Any, ...]
    reason: str

    @property
    def feasible(self) -> bool:
        return False

    def describe(self) -> str:
        lines = [
            "No feasible verification strategy exists for all allowed "
            "receipts. Review branch:",
        ]
        for i, step in enumerate(self.steps, start=1):
            lines.append(f"  {i}. {step.describe()}")
        lines.append(
            f"  -> remaining candidates ({len(self.candidates)}): "
            f"{tuple(self.candidates)!r}"
        )
        lines.append(f"  -> rounds remaining: {self.rounds_remaining}")
        lines.append(f"  -> challenges used: {tuple(self.challenges_used)!r}")
        lines.append(f"  -> reason: {self.reason}")
        return "\n".join(lines)


#: Union of the two possible :func:`verification_strategy.solve` results.
SolveOutcome = Strategy | BranchWitness


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class VerificationError(Exception):
    """Base class for library errors."""


class ProblemValidationError(VerificationError, ValueError):
    """The supplied problem description is invalid."""


class UnknownReceiptError(VerificationError, KeyError):
    """A receipt was supplied that no strategy branch accepts."""


class SessionAlreadyFinishedError(VerificationError):
    """An answer was supplied after the session already confirmed."""


class InfeasibleVerification(VerificationError):
    """Raised by :func:`build_strategy` when no feasible policy exists."""

    def __init__(self, witness: BranchWitness):
        self.witness = witness
        super().__init__(witness.describe())


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _fmt_num(value: float | int) -> str:
    if isinstance(value, int):
        return str(value)
    if float(value).is_integer():
        return str(int(value))
    return repr(value)


def _answer_sort_key(answer: Any) -> tuple[str, str]:
    # Deterministic ordering across runs; type name first so mixed-type
    # answer alphabets never raise in comparisons.
    return (type(answer).__name__, repr(answer))


def _iter_transcripts(
    node: DecisionNode,
    costs: Mapping[Any, float],
    charge_unavailable: bool,
    prefix: tuple[Step, ...] = (),
    prefix_cost: int | float = 0,
) -> Iterable[Transcript]:
    if node.is_confirmation:
        yield Transcript(
            steps=prefix,
            confirmation=node.confirm,
            cost=prefix_cost,
            rounds=len(prefix),
        )
        return
    assert node.challenge is not None
    for receipt, child in node.outcomes.items():
        step = Step(node.challenge, receipt)
        step_cost = costs[node.challenge]
        if is_unavailable(receipt) and not charge_unavailable:
            step_cost = 0.0
        yield from _iter_transcripts(
            child,
            costs,
            charge_unavailable,
            prefix + (step,),
            prefix_cost + step_cost,
        )


def _describe_node(
    node: DecisionNode,
    lines: list[str],
    indent: int,
    costs: Mapping[Any, float],
) -> None:
    pad = "  " * indent
    if node.is_confirmation:
        lines.append(f"{pad}CONFIRM {node.confirm!r}")
        return
    cost = costs.get(node.challenge, "?")
    lines.append(
        f"{pad}ASK {node.challenge!r} (cost={_fmt_num(cost)}) "
        f"when candidates={tuple(node.candidates)!r}"
    )
    for receipt, child in node.outcomes.items():
        label = "UNAVAILABLE(receipt excludes nobody)" if is_unavailable(receipt) else f"answer {receipt!r}"
        lines.append(f"{pad}  [{label}]")
        _describe_node(child, lines, indent + 2, costs)
