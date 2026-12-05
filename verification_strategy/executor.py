"""Step-by-step execution of a generated :class:`Strategy`.

The library itself never contacts any caller or external system; this module
only replays receipts supplied by the caller/test harness against the tree.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Sequence

from .model import (
    DecisionNode,
    SessionAlreadyFinishedError,
    Step,
    Strategy,
    UnknownReceiptError,
    coerce_receipt,
)

__all__ = ["VerificationSession", "ExecutionOutcome", "execute", "run_receipts"]


@dataclass
class ExecutionOutcome:
    """Result of replaying a fixed receipt sequence through a strategy."""

    confirmed_identity: Any | None
    history: tuple[Step, ...]
    node: DecisionNode
    complete: bool

    @property
    def ok(self) -> bool:
        return self.complete and self.confirmed_identity is not None


class VerificationSession:
    """Interactive, step-by-step driver for a :class:`Strategy`.

    Typical usage::

        session = VerificationSession(strategy)
        while not session.finished:
            challenge_id = session.current_challenge()
            receipt = obtain_receipt(challenge_id)   # local/synthetic source
            session.respond(receipt)
        print(session.confirmed_identity)
    """

    def __init__(self, strategy: Strategy):
        if not isinstance(strategy, Strategy):
            raise TypeError(
                f"VerificationSession expects a Strategy, got {type(strategy).__name__}"
            )
        self.strategy = strategy
        self.node: DecisionNode = strategy.root
        self.history: list[Step] = []

    @property
    def finished(self) -> bool:
        return self.node.is_confirmation

    @property
    def confirmed_identity(self) -> Any | None:
        return self.node.confirm if self.finished else None

    def current_challenge(self) -> Any | None:
        """The challenge id to issue next, or ``None`` at confirmation."""
        return self.node.challenge

    def current_candidates(self) -> tuple[Any, ...]:
        """Candidate ids consistent with the receipts observed so far."""
        return self.node.candidates

    def allowed_receipts(self) -> tuple[Any, ...]:
        """Receipts accepted at the current node."""
        return self.node.receipts()

    def respond(self, receipt: Any) -> DecisionNode:
        """Feed one receipt for the current challenge and advance one node."""
        if self.finished:
            raise SessionAlreadyFinishedError(
                f"session already confirmed identity {self.node.confirm!r}; "
                "no further challenge can be issued"
            )
        challenge_id = self.node.challenge
        key = coerce_receipt(receipt)
        child = self.node.child(key)  # raises UnknownReceiptError
        self.history.append(Step(challenge_id, receipt))
        self.node = child
        return child

    def run_with(self, responder: Callable[[Any, tuple[Step, ...]], Any]) -> ExecutionOutcome:
        """Drive the session using *responder*.

        ``responder(challenge_id, history)`` returns the receipt for the
        challenge about to be issued.  The session stops at confirmation.
        """
        while not self.finished:
            receipt = responder(self.current_challenge(), tuple(self.history))
            self.respond(receipt)
        return ExecutionOutcome(
            confirmed_identity=self.confirmed_identity,
            history=tuple(self.history),
            node=self.node,
            complete=True,
        )


def execute(strategy: Strategy, receipts: Sequence[Any]) -> ExecutionOutcome:
    """Replay a complete ordered list of receipts.

    The receipts correspond to the challenges the strategy asks along the
    resulting path.  If the sequence ends before a confirmation leaf is
    reached, :attr:`ExecutionOutcome.complete` is ``False``; an unknown
    receipt raises :class:`UnknownReceiptError`.
    """
    session = VerificationSession(strategy)
    for receipt in receipts:
        session.respond(receipt)
    return ExecutionOutcome(
        confirmed_identity=session.confirmed_identity,
        history=tuple(session.history),
        node=session.node,
        complete=session.finished,
    )


#: Alias matching the naming in the task statement ("沿分支复查").
run_receipts = execute
