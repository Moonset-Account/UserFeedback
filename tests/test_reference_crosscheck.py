"""Seeded synthetic cross-validation against an independent reference DP.

The library solver uses bitmasks + memoised minimax; ``_helpers
.reference_solve`` is a separately written frozenset recursion.  On hundreds
of small random instances (varying candidate/challenge counts, answer-set
sizes, costs, round limits and outage budgets) the two must agree on
feasibility and on the minimum worst-case cost.  Every feasible delivered
tree is additionally exhaustively validated and replayed from raw data.
"""

import os
import random
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS_DIR)
for path in (ROOT, TESTS_DIR):
    if path not in sys.path:
        sys.path.insert(0, path)

from verification_strategy import (  # noqa: E402
    BranchWitness,
    Strategy,
    VerificationProblem,
    solve,
    validate_strategy,
)
from _helpers import reference_solve, replay_steps  # noqa: E402


def random_instance(rng):
    n = rng.randint(1, 6)
    m = rng.randint(1, 6)
    cids = [f"c{i}" for i in range(n)]
    qids = [f"q{j}" for j in range(m)]
    alphabets = {
        q: [f"{q}-answer-{k}" for k in range(rng.randint(1, 3))]
        for q in qids
    }
    candidates = {}
    for cid in cids:
        row = {}
        for q in qids:
            domain = alphabets[q]
            size = rng.randint(1, len(domain))
            row[q] = set(rng.sample(domain, size))
        candidates[cid] = row
    costs = {q: rng.randint(0, 5) for q in qids}
    max_rounds = rng.randint(0, m + 1)
    budget = rng.choice([0, 1, 1, 2, None])
    return candidates, costs, max_rounds, budget


class TestRandomCrossCheck(unittest.TestCase):
    def test_agreement_with_independent_reference(self):
        rng = random.Random(20261206)
        trials = 800
        feasible_count = 0
        infeasible_count = 0

        for trial in range(trials):
            candidates, costs, max_rounds, budget = random_instance(rng)
            problem = VerificationProblem(
                candidates=candidates,
                challenges=costs,
                max_rounds=max_rounds,
                unavailable_limit=budget,
                name=f"random-{trial}",
            )

            outcome = solve(problem)
            ref_feasible, ref_cost = reference_solve(
                candidates, costs, max_rounds, budget
            )

            lib_feasible = isinstance(outcome, Strategy)
            self.assertEqual(
                lib_feasible,
                ref_feasible,
                msg=(
                    f"trial {trial}: feasibility mismatch "
                    f"n={len(candidates)} m={len(costs)} R={max_rounds} "
                    f"budget={budget} costs={costs} candidates={candidates}"
                ),
            )

            if lib_feasible:
                feasible_count += 1
                strategy = outcome
                self.assertEqual(
                    strategy.worst_case_cost,
                    ref_cost,
                    msg=(
                        f"trial {trial}: cost mismatch lib={strategy.worst_case_cost} "
                        f"ref={ref_cost} R={max_rounds} budget={budget} "
                        f"costs={costs} candidates={candidates}"
                    ),
                )
                report = validate_strategy(problem, strategy)
                report.assert_ok()

                # Every delivered transcript must replay to exactly the
                # confirmed candidate and report consistent cost/rounds.
                for transcript in strategy.iter_transcripts():
                    remaining, rounds_used, outages = replay_steps(
                        candidates, transcript.steps
                    )
                    self.assertEqual(
                        remaining,
                        {transcript.confirmation},
                        msg=f"trial {trial}: bad transcript {transcript.steps}",
                    )
                    self.assertEqual(rounds_used, transcript.rounds)
                    self.assertLessEqual(rounds_used, max_rounds)
                    self.assertEqual(
                        strategy.path_cost(transcript.steps), transcript.cost
                    )
                    challenge_ids = [step.challenge for step in transcript.steps]
                    self.assertEqual(len(challenge_ids), len(set(challenge_ids)))
                    if budget is not None:
                        self.assertLessEqual(outages, min(budget, len(costs)))
            else:
                infeasible_count += 1
                witness = outcome
                self.assertIsInstance(witness, BranchWitness)
                # The witness path must replay to exactly the reported set.
                remaining, rounds_used, _outages = replay_steps(
                    candidates, witness.steps
                )
                self.assertEqual(set(witness.candidates), remaining)
                self.assertGreaterEqual(len(remaining), 2)
                self.assertEqual(
                    witness.rounds_remaining, max(max_rounds - rounds_used, 0)
                )
                used_ids = [step.challenge for step in witness.steps]
                self.assertEqual(len(used_ids), len(set(used_ids)))
                # The review path must be a legal sequence of receipts.
                self.assertTrue(remaining)

        self.assertGreater(feasible_count, 0)
        self.assertGreater(infeasible_count, 0)
        # Report counts for the record when run with -v.
        print(
            f"\n[crosscheck] {trials} random instances: "
            f"{feasible_count} feasible, {infeasible_count} infeasible, "
            "all matched the independent reference and passed validation."
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
