"""verification_strategy — generate cost-optimal adaptive identity-verification
challenge strategies under round and one-use constraints, including the
temporary-unavailable receipt that excludes nobody.

Public API overview (see README.md for the full guide):

* :func:`solve` / :func:`solve_verification` — generate a :class:`Strategy`
  or a :class:`BranchWitness`.
* :func:`generate_strategy` — convenience entry point from plain mappings.
* :func:`build_strategy` — like :func:`solve` but raises
  :class:`InfeasibleVerification` on impossibility.
* :class:`VerificationProblem`, :class:`Challenge` — input description.
* :class:`Strategy`, :class:`DecisionNode`, :class:`BranchWitness`,
  :class:`Step`, :class:`Transcript`, :data:`UNAVAILABLE`.
* :class:`VerificationSession`, :func:`execute` — step-by-step execution.
* :func:`validate_strategy` — exhaustive independent tree/path checker.
* :func:`strategy_to_json` / :func:`strategy_from_json` — persistence.
"""

from .model import (
    UNAVAILABLE,
    UNAVAILABLE_CODE,
    BranchWitness,
    Challenge,
    DecisionNode,
    InfeasibleVerification,
    ProblemValidationError,
    SessionAlreadyFinishedError,
    Step,
    Strategy,
    Transcript,
    UnknownReceiptError,
    UnavailableReceipt,
    VerificationError,
    VerificationProblem,
    coerce_receipt,
    is_unavailable,
)
from .executor import ExecutionOutcome, VerificationSession, execute, run_receipts
from .solver import build_strategy, compile_problem, generate_strategy, solve, solve_verification
from .validate import ValidationReport, validate_strategy
from .serialize import (
    strategy_from_dict,
    strategy_from_json,
    strategy_to_dict,
    strategy_to_json,
)

__version__ = "1.0.0"

__all__ = [
    # entry points
    "solve",
    "solve_verification",
    "generate_strategy",
    "build_strategy",
    "compile_problem",
    # input
    "VerificationProblem",
    "Challenge",
    # output model
    "Strategy",
    "DecisionNode",
    "BranchWitness",
    "Step",
    "Transcript",
    "UNAVAILABLE",
    "UNAVAILABLE_CODE",
    "UnavailableReceipt",
    "is_unavailable",
    "coerce_receipt",
    # execution
    "VerificationSession",
    "ExecutionOutcome",
    "execute",
    "run_receipts",
    # validation / serialization
    "validate_strategy",
    "ValidationReport",
    "strategy_to_dict",
    "strategy_from_dict",
    "strategy_to_json",
    "strategy_from_json",
    # errors
    "VerificationError",
    "ProblemValidationError",
    "UnknownReceiptError",
    "SessionAlreadyFinishedError",
    "InfeasibleVerification",
    "__version__",
]
