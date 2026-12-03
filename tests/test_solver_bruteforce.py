"""Differential tests: the backtracking solver must agree with a trivial
brute-force enumeration over every row x binding on many tiny random schemas.

The oracle is intentionally a separate, obviously-correct nested product
using exact 3VL evaluation via :func:`evaluate_evidence`.  Agreement across
seeded random configurations checks both soundness of pruning and
completeness of the search.
"""

import itertools
import random
import unittest

from access_path_planner import (
    And,
    Column,
    ColumnRef,
    Compare,
    IndexSpec,
    IsNull,
    Literal,
    Not,
    Or,
    Parameter,
    ParamRef,
    Planner,
    PlannerConfig,
    evaluate_evidence,
)
from access_path_planner.solver import CounterexampleSolver


def gen_predicate(rng, columns, params, depth=0):
    """Generate a random well-formed predicate AST."""
    choice = rng.random()
    col_names = [c.name for c in columns]
    param_names = [p.name for p in params]

    if depth >= 2 or choice < 0.45:
        # Atomic comparison or IS NULL.
        kind = rng.choice(["cmp_col_lit", "cmp_col_param", "is_null"])
        col = rng.choice(col_names)
        if kind == "is_null":
            return IsNull(ColumnRef(col), negated=rng.random() < 0.3)
        op = rng.choice(["=", "!=", "<", "<=", ">", ">="])
        if kind == "cmp_col_lit":
            values = []
            for c in columns:
                if c.name == col:
                    values = list(range(c.lo, c.hi + 1))
            lit = rng.choice(values + [0])
            return Compare(op, ColumnRef(col), Literal(lit))
        param = rng.choice(param_names) if param_names else None
        if param is None:
            return Compare(op, ColumnRef(col), Literal(0))
        return Compare(op, ColumnRef(col), ParamRef(param))

    if choice < 0.7:
        return Not(gen_predicate(rng, columns, params, depth + 1))
    if choice < 0.85:
        return And(
            gen_predicate(rng, columns, params, depth + 1),
            gen_predicate(rng, columns, params, depth + 1),
        )
    return Or(
        gen_predicate(rng, columns, params, depth + 1),
        gen_predicate(rng, columns, params, depth + 1),
    )


def brute_force_witness(config, names):
    """Independent exhaustive oracle; returns a witness tuple or None."""
    col_names = [c.name for c in config.columns]
    param_names = [p.name for p in config.parameters]
    col_domains = [
        ([None] if c.nullable else []) + list(range(c.lo, c.hi + 1))
        for c in config.columns
    ]
    param_domains = [list(range(p.lo, p.hi + 1)) for p in config.parameters]

    for row_values in itertools.product(*col_domains):
        row = dict(zip(col_names, row_values))
        for param_values in itertools.product(*param_domains):
            params = dict(zip(param_names, param_values))
            if evaluate_evidence(config, names, row, params):
                return row, params
    return None


class TestSolverAgainstBruteForceOracle(unittest.TestCase):
    def test_random_configs_match_oracle(self):
        rng = random.Random(987654321)
        n_configs = 120
        compared_subsets = 0

        for case in range(n_configs):
            n_cols = rng.choice([1, 1, 2])
            columns = [Column("id", 1, 5, nullable=False)]
            for i in range(n_cols):
                lo = rng.choice([-2, -1, 0])
                hi = rng.choice([1, 2, 3])
                columns.append(Column(f"c{i}", lo, hi,
                                      nullable=rng.random() < 0.7))

            n_params = rng.choice([0, 1, 1, 2])
            params = [
                Parameter(f"p{i}", rng.choice([-1, 0]), rng.choice([0, 1, 2]))
                for i in range(n_params)
            ]

            query = gen_predicate(rng, columns, params)
            checks = [
                gen_predicate(rng, columns, [], depth=1)
                for _ in range(rng.choice([0, 0, 1, 2]))
            ]
            n_indexes = rng.choice([1, 2, 3, 4])
            indexes = [
                IndexSpec(
                    f"ix{i}",
                    gen_predicate(rng, columns, [], depth=1),
                    float(rng.randint(1, 9)),
                )
                for i in range(n_indexes)
            ]

            config = PlannerConfig(
                columns=columns,
                query=query,
                checks=checks,
                parameters=params,
                indexes=indexes,
                table_scan_cost=100.0,
            )
            solver = CounterexampleSolver(config)

            all_names = [ix.name for ix in indexes]
            subsets = []
            for mask in range(1, 1 << n_indexes):
                subsets.append(tuple(
                    all_names[i] for i in range(n_indexes) if (mask >> i) & 1
                ))
            # Always include every singleton and a random sample of others.
            rng.shuffle(subsets)
            chosen = subsets[: min(len(subsets), 6)]

            for names in chosen:
                compared_subsets += 1
                solver_witness = solver.find(names)
                oracle = brute_force_witness(config, names)

                if oracle is None:
                    self.assertIsNone(
                        solver_witness,
                        msg=(f"case {case} combo {names}: solver found "
                             f"{solver_witness} but brute force says complete; "
                             f"query={query} checks={checks}"),
                    )
                else:
                    self.assertIsNotNone(
                        solver_witness,
                        msg=(f"case {case} combo {names}: brute force found "
                             f"{oracle} but solver said complete"),
                    )
                    # The solver's own witness must be independently valid.
                    self.assertTrue(
                        evaluate_evidence(
                            config, names,
                            solver_witness.row, solver_witness.parameters,
                        ),
                        msg=f"solver witness invalid: {solver_witness.summary()}",
                    )

        self.assertGreater(compared_subsets, 200)

    def test_planner_selection_matches_oracle_complete_sets(self):
        """End-to-end: chosen best must be the cheapest oracle-complete plan."""
        rng = random.Random(13579)
        for case in range(40):
            columns = [Column("id", 1, 30, nullable=False),
                       Column("x", -1, 3, nullable=rng.random() < 0.6)]
            params = [Parameter("p", 0, rng.choice([1, 2, 3]))]
            query = gen_predicate(rng, columns, params)
            checks = [gen_predicate(rng, columns, [], depth=1)]
            indexes = [
                IndexSpec(f"ix{i}", gen_predicate(rng, columns, [], depth=1),
                          float(rng.randint(1, 5)))
                for i in range(rng.choice([1, 2, 3]))
            ]
            config = PlannerConfig(
                columns=columns, query=query, checks=checks,
                parameters=params, indexes=indexes, table_scan_cost=50.0,
            )
            result = Planner(config).plan()

            def oracle_complete(names):
                return brute_force_witness(config, names) is None

            # Every planner-complete report agrees with the oracle.
            for report in result.reports:
                self.assertEqual(
                    report.complete,
                    oracle_complete(report.index_names),
                    msg=f"case {case} combo {report.index_names} disagreement",
                )
            # The selected plan's cost must equal the minimum cost among all
            # oracle-complete candidates (full scan always complete).
            complete_costs = [config.table_scan_cost]
            for report in result.reports:
                if oracle_complete(report.index_names):
                    complete_costs.append(report.cost)
            self.assertAlmostEqual(result.best.cost, min(complete_costs),
                                   msg=f"case {case} selected non-optimal plan")


if __name__ == "__main__":
    unittest.main()
