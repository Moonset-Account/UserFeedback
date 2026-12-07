"""Error types for the block triangular solver executor."""

from __future__ import annotations


class BlockSolveError(Exception):
    """Base class for all errors raised by :mod:`blocksolve`."""


class InvalidSystemError(BlockSolveError):
    """The supplied block system is malformed or violates the contract."""


class SingularDiagonalError(BlockSolveError):
    """A diagonal block claimed to be invertible is singular over the rationals."""

    def __init__(self, block: int, detail: str = "") -> None:
        self.block = block
        message = f"diagonal block {block} is singular (not invertible)"
        if detail:
            message = f"{message}: {detail}"
        super().__init__(message)


class ComponentRequestError(BlockSolveError):
    """A caller requested a component that does not exist."""


class SlotCapacityError(BlockSolveError):
    """No schedule can satisfy the slot limit for the requested components."""

    def __init__(
        self,
        slots: int,
        required_slots: int,
        block: int | None = None,
        detail: str | None = None,
    ) -> None:
        self.slots = slots
        self.required_slots = required_slots
        self.block = block
        if detail is not None:
            message = f"slot limit {slots} is infeasible: {detail}"
        elif block is not None:
            where = f"block {block} alone needs {required_slots} slots"
            message = (
                f"slot limit {slots} is insufficient: {where}; "
                f"raise slots to at least {required_slots}"
            )
        else:
            message = (
                f"slot limit {slots} is insufficient: the tightest block execution "
                f"needs {required_slots} slots; raise slots to at least {required_slots}"
            )
        super().__init__(message)


class PlanSearchLimitError(BlockSolveError):
    """The exact search exceeded its state budget before proving optimality."""

    def __init__(self, max_states: int) -> None:
        self.max_states = max_states
        super().__init__(
            f"exact planner exceeded the state budget of {max_states} states; "
            "increase max_states, reduce the instance, or use the greedy planner"
        )


class PlanExecutionError(BlockSolveError):
    """A plan action violates the slot/dependency contract at execution time."""
