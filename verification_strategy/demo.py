"""Runnable synthetic demonstration (offline, no real data or network).

Run from the workspace root::

    python3 -m verification_strategy.demo
    # or
    python3 -m verification_strategy
"""

from __future__ import annotations

from . import (
    BranchWitness,
    Strategy,
    VerificationProblem,
    solve,
    validate_strategy,
)


def _demo_feasible() -> Strategy:
    candidates = {
        "alice": {"q_device": {"dev-alice"}, "q_pin": {"pin-alice"}, "q_email": {"a@example.test"}},
        "bob": {"q_device": {"dev-bob"}, "q_pin": {"pin-bob"}, "q_email": {"b@example.test"}},
        "carol": {"q_device": {"dev-carol"}, "q_pin": {"pin-carol"}, "q_email": {"c@example.test"}},
        "dave": {"q_device": {"dev-dave"}, "q_pin": {"pin-dave"}, "q_email": {"d@example.test"}},
    }
    challenges = {"q_device": 1, "q_pin": 2, "q_email": 5}
    problem = VerificationProblem(
        candidates=candidates,
        challenges=challenges,
        max_rounds=2,
        unavailable_limit=1,
        name="demo-feasible-outage",
    )
    result = solve(problem)
    assert isinstance(result, Strategy)
    report = validate_strategy(problem, result)
    report.assert_ok()
    print("=" * 78)
    print("SCENARIO 1: four candidates, three splitting challenges, R=2,")
    print("at most one UNAVAILABLE receipt. A first-issue outage must still")
    print("be recoverable with the remaining round.")
    print("=" * 78)
    print(result.describe())
    print()
    print("All allowed transcripts (", report.transcript_count, "leaves):")
    for transcript in sorted(result.iter_transcripts(), key=lambda t: t.cost):
        path = " | ".join(
            "UNAVAILABLE" if step.unavailable else f"{step.challenge}={step.receipt!r}"
            for step in transcript.steps
        ) or "(root confirmation)"
        print(
            f"  cost={transcript.cost:>3} rounds={transcript.rounds} "
            f"confirm={transcript.confirmation!r:>8}  path: {path}"
        )
    print(f"Validator: ok={report.ok}, max_cost={report.max_cost}, "
          f"max_rounds={report.max_rounds}, errors={report.errors}")
    return result


def _demo_infeasible() -> BranchWitness:
    candidates = {
        "alice": {"q_device": {"dev-alice"}, "q_pin": {"pin-alice"}},
        "bob": {"q_device": {"dev-bob"}, "q_pin": {"pin-bob"}},
        "carol": {"q_device": {"dev-carol"}, "q_pin": {"pin-carol"}},
    }
    challenges = {"q_device": 1, "q_pin": 2}
    problem = VerificationProblem(
        candidates=candidates,
        challenges=challenges,
        max_rounds=1,
        unavailable_limit=1,
        name="demo-tight-rounds",
    )
    result = solve(problem)
    assert isinstance(result, BranchWitness)
    print()
    print("=" * 78)
    print("SCENARIO 2: same shape but max_rounds=1. A normal answer resolves")
    print("everyone in one round, yet the UNAVAILABLE receipt consumes the")
    print("only round and excludes nobody -> no robust strategy exists.")
    print("=" * 78)
    print(result.describe())
    return result


def main() -> int:
    _demo_feasible()
    _demo_infeasible()
    print()
    print("Demo finished: all output is synthetic and offline.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
