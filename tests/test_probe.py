"""Unit tests for compressed_probe.

Run from the workspace root:
    python3 -m unittest discover -s tests -v
"""

import itertools
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import compressed_probe as cp  # noqa: E402


def brute_chromatic(atoms, adjacency):
    """Exhaustive backtracking colouring, used as an independent oracle."""
    n = len(atoms)
    colours = [-1] * n

    def feasible(k):
        colours[:] = [-1] * n

        def bt(i):
            if i == n:
                return True
            for c in range(k):
                if all(colours[u] != c for u in adjacency[i]):
                    colours[i] = c
                    if bt(i + 1):
                        return True
                    colours[i] = -1
            return False

        return bt(0)

    for k in range(1, n + 1):
        if feasible(k):
            return k
    return n


def _non_conflicting_pair(pattern, ncols, rng):
    """Pick two columns that appear in no common row (or None)."""
    rows_by_column = {c: set() for c in range(ncols)}
    for r, row in enumerate(pattern):
        for c in row:
            rows_by_column[c].add(r)
    cols = sorted(rng.sample(range(ncols), ncols))
    for i, a in enumerate(cols):
        for b in cols[i + 1:]:
            if not (rows_by_column[a] & rows_by_column[b]):
                return (a, b)
    return None


def make_matrix(nrows, ncols, pattern, rng, fill=0.65):
    """Synthetic Jacobian with a value at *every* bound coordinate.

    Values outside the caller's bound are absent (structurally zero); values
    inside it may be zero, which the decoder must report as a real zero.
    """
    matrix = {}
    for (r, c) in sorted({(r, c) for r, row in enumerate(pattern) for c in row}):
        matrix[(r, c)] = rng.choice([1, -2, 3.5, 7, 0]) if rng.random() < fill else 0
    return matrix


def derivative_from(matrix, nrows):
    calls = []

    def derivative(x):
        calls.append(tuple(x))
        out = [0] * nrows
        for (r, c), v in matrix.items():
            if x[c]:
                out[r] += v
        return out

    return derivative, calls


def check_probe_property(test, plan):
    """No probe vector may drive two columns that share a bound row.

    This is checked two ways: per vector/row, and pairwise from the bound
    itself, so a plan that accidentally co-drives a conflicting pair in any
    round fails even if a reply happened to be zero.
    """
    for rnd in plan.rounds:
        for row, entry in enumerate(plan.pattern):
            hit = [c for c in entry if rnd.direction[c]]
            test.assertLessEqual(
                len(hit), 1, f"round {rnd.index} row {row} drives {hit} together"
            )
        test.assertLessEqual(set(rnd.direction), {0, 1})

    rows_by_column = {}
    for r, entry in enumerate(plan.pattern):
        for c in entry:
            rows_by_column.setdefault(c, set()).add(r)
    for c1 in range(plan.ncols):
        for c2 in range(c1 + 1, plan.ncols):
            if not (rows_by_column.get(c1, set()) & rows_by_column.get(c2, set())):
                continue
            for rnd in plan.rounds:
                test.assertFalse(
                    rnd.direction[c1] and rnd.direction[c2],
                    f"columns {c1},{c2} share a row yet are both driven in "
                    f"round {rnd.index}",
                )


def expected_round_trip(test, matrix, pattern, report, nrows):
    test.assertEqual(set(report.values), set(matrix))
    for key, value in matrix.items():
        test.assertEqual(report.values[key], value, f"coordinate {key}")
    test.assertEqual(
        report.zeros, tuple(sorted(k for k, v in matrix.items() if v == 0))
    )


class TestPlanningMinimality(unittest.TestCase):
    def test_small_instances_match_brute_force(self):
        rng = random.Random(2026)
        for ncols in (3, 4, 5, 6):
            for _ in range(40):
                nrows = rng.randint(1, 4)
                pattern = [[] for _ in range(nrows)]
                for c in range(ncols):
                    for r in rng.sample(range(nrows), rng.randint(1, nrows)):
                        pattern[r].append(c)
                pattern = [tuple(sorted(row)) for row in pattern]
                switches = None
                if rng.random() < 0.3:
                    # Bind two columns that never share a bound row, otherwise
                    # the request is unsatisfiable by design (tested elsewhere).
                    picked = _non_conflicting_pair(pattern, ncols, rng)
                    if picked:
                        switches = {0: list(picked)}
                atoms, adjacency = cp.conflict_graph(ncols, pattern, switches)
                expected = brute_chromatic(atoms, adjacency)
                plan = cp.plan_probes(ncols, pattern, switches)
                self.assertEqual(plan.calls, expected, (pattern, switches))
                self.assertLessEqual(plan.lower_bound, plan.calls)
                self.assertEqual(cp.minimum_rounds(ncols, pattern, switches), expected)

    def test_all_graphs_six_atoms(self):
        """Every graph on six vertices: solver colouring == brute force."""
        pairs = list(itertools.combinations(range(6), 2))
        for mask in range(1 << len(pairs)):
            adjacency = [set() for _ in range(6)]
            for i, (u, v) in enumerate(pairs):
                if mask >> i & 1:
                    adjacency[u].add(v)
                    adjacency[v].add(u)
            k, colours, clique = cp._exact_colouring(6, adjacency)
            self.assertEqual(k, brute_chromatic([()] * 6, adjacency))
            self.assertEqual(clique, exact_max_clique(adjacency))
            self.assertLessEqual(clique, k)
            for u in range(6):
                for v in adjacency[u]:
                    self.assertNotEqual(colours[u], colours[v])

    def test_known_optima(self):
        # one dense row over 14 columns: every column conflicts -> 14 calls
        plan = cp.plan_probes(14, [list(range(14))])
        self.assertEqual(plan.calls, 14)
        self.assertEqual(plan.lower_bound, 14)

        # triangular pattern: rows {0,1}, {1,2}, {0,2} -> 3 calls
        plan = cp.plan_probes(3, [[0, 1], [1, 2], [0, 2]])
        self.assertEqual(plan.calls, 3)

        # odd cycle C5 needs 3 colours, C4 needs 2
        plan5 = cp.plan_probes(5, [[0, 1], [1, 2], [2, 3], [3, 4], [0, 4]])
        self.assertEqual(plan5.calls, 3)
        plan4 = cp.plan_probes(4, [[0, 1], [1, 2], [2, 3], [0, 3]])
        self.assertEqual(plan4.calls, 2)

        # star: column 0 in every row, every other column in exactly one row
        # 0 conflicts with all of 1..13, but 1..13 never conflict -> 2 rounds
        pattern = [[0, i] for i in range(1, 14)]
        plan = cp.plan_probes(14, pattern)
        self.assertEqual(plan.calls, 2)

        # bipartite K_{3,3}: needs only 2 colours although its clique is 2
        pattern = [[a, b] for a in range(3) for b in range(3, 6)]
        plan = cp.plan_probes(6, pattern)
        self.assertEqual(plan.calls, 2)
        self.assertEqual(plan.lower_bound, 2)

    def test_deterministic(self):
        pattern = [[0, 1, 2], [2, 3], [3, 4], [4, 0]]
        first = cp.plan_probes(5, pattern)
        second = cp.plan_probes(5, pattern)
        self.assertEqual(first.directions, second.directions)
        self.assertEqual(first.calls, second.calls)
        self.assertEqual(first.atoms, second.atoms)


def greedy_clique(adjacency, v):
    clique = [v]
    for u in range(v + 1, len(adjacency)):
        if all(u in adjacency[w] for w in clique):
            clique.append(u)
    return clique


def exact_max_clique(adjacency):
    """Brute-force maximum clique, independent of the solver's method."""
    n = len(adjacency)
    best = 0
    for mask in range(1, 1 << n):
        members = [v for v in range(n) if mask >> v & 1]
        if all(
            u in adjacency[w] for u in members for w in members if u != w
        ):
            best = max(best, len(members))
    return best


class TestRoundTrip(unittest.TestCase):
    def test_random_fourteen_columns(self):
        rng = random.Random(7)
        for seed in range(30):
            rng_seed = random.Random(seed)
            ncols = 14
            nrows = rng_seed.randint(1, 10)
            pattern = [[] for _ in range(nrows)]
            for c in range(ncols):
                for r in rng_seed.sample(range(nrows), rng_seed.randint(1, min(3, nrows))):
                    pattern[r].append(c)
            pattern = [tuple(sorted(row)) for row in pattern]
            matrix = make_matrix(nrows, ncols, pattern, random.Random(seed + 1000))
            derivative, calls = derivative_from(matrix, nrows)
            plan, report = cp.compress(ncols, pattern, derivative)
            self.assertEqual(len(calls), plan.calls)
            check_probe_property(self, plan)
            expected_round_trip(self, matrix, pattern, report, nrows)
            # structural zeros (bound holes) stay zeros and are not invented
            for r, row in enumerate(pattern):
                for c in row:
                    self.assertIn((r, c), report.values)

    def test_switch_batches_share_bits(self):
        ncols = 12
        # Column 0 and 1 never share a row, likewise 6 and 7.
        pattern = [
            [0, 2],
            [2, 3],
            [3, 4],
            [4, 5],
            [5, 1],
            [6, 8],
            [8, 9],
            [9, 10],
            [10, 11],
            [11, 7],
        ]
        switches = {10: [0, 1], 11: [6, 7]}
        plan = cp.plan_probes(ncols, pattern, switches)
        for column in (0, 1):
            atom = plan.atom_for(column)
            self.assertEqual(atom.columns, (0, 1))
            self.assertEqual(atom.switch_id, 10)
        for rnd in plan.rounds:
            for sid, members in switches.items():
                bits = {rnd.direction[c] for c in members}
                self.assertEqual(len(bits), 1, f"switch {sid} split in round {rnd.index}")

        matrix = make_matrix(len(pattern), ncols, pattern, random.Random(11))
        derivative, calls = derivative_from(matrix, len(pattern))
        replies = cp.run_probes(plan, derivative)
        report = cp.decode_replies(plan, replies)
        for (r, c), v in matrix.items():
            self.assertEqual(report.values[(r, c)], v)
        self.assertEqual(len(calls), plan.calls)

    def test_fourteen_columns_with_switches(self):
        """14 columns, four switch pairs, cross-checked against brute force.

        The base structure is the cycle C14 (each row joins two neighbours);
        a few chords make it non-bipartite so the optimum is not just 2.
        Switch pairs join non-adjacent columns, hence never share a row.
        """
        ncols = 14
        pattern = [[i, (i + 1) % ncols] for i in range(ncols)]
        pattern.extend([[0, 2, 4], [6, 8, 10], [0, 7], [1, 8]])
        switches = {100: [3, 5], 101: [7, 9], 102: [11, 13], 103: [2, 8]}
        for sid, members in switches.items():
            for r, row in enumerate(pattern):
                hit = [c for c in members if c in row]
                self.assertLessEqual(
                    len(hit), 1, f"(row {r}, switch {sid}) is a collision"
                )
        atoms, adjacency = cp.conflict_graph(14, pattern, switches)
        self.assertEqual(len(atoms), 10)
        expected = brute_chromatic(atoms, adjacency)
        plan = cp.plan_probes(14, pattern, switches)
        self.assertEqual(plan.calls, expected)
        self.assertLessEqual(plan.lower_bound, plan.calls)
        check_probe_property(self, plan)
        for rnd in plan.rounds:
            for members in switches.values():
                self.assertEqual(len({rnd.direction[c] for c in members}), 1)

        matrix = make_matrix(len(pattern), 14, pattern, random.Random(5))
        report = cp.decode_replies(
            plan, cp.run_probes(plan, derivative_from(matrix, len(pattern))[0])
        )
        expected_round_trip(self, matrix, pattern, report, len(pattern))

    def test_true_zero_is_not_absence(self):
        pattern = [[0, 1], [1, 2]]
        matrix = {(0, 0): 0, (0, 1): 5, (1, 1): 5, (1, 2): 0}
        plan, report = cp.compress(3, pattern, derivative_from(matrix, 2)[0])
        self.assertEqual(report.values[(0, 0)], 0)
        self.assertEqual(report.values[(1, 2)], 0)
        self.assertEqual(report.zeros, ((0, 0), (1, 2)))

    def test_all_zero_rows_flagged(self):
        pattern = [[0, 1], [2]]
        matrix = {(0, 0): 3, (0, 1): 0}
        plan, report = cp.compress(3, pattern, derivative_from(matrix, 2)[0])
        self.assertEqual(report.all_zero_rows, (1,))
        self.assertEqual(report.values[(1, 2)], 0)

    def test_declared_zero_column_never_probed(self):
        pattern = [[0, 1], [1, 2]]
        plan = cp.plan_probes(4, pattern)  # column 3 in no row
        self.assertEqual(plan.declared_zero_columns, (3,))
        for rnd in plan.rounds:
            self.assertEqual(rnd.direction[3], 0)

    def test_switch_with_rowless_member_stays_bound(self):
        """A switch column absent from the bound still rides with its switch."""
        pattern = [[0, 1], [1, 2]]
        plan = cp.plan_probes(3, pattern, {5: [0, 2]})
        self.assertEqual(plan.declared_zero_columns, ())
        atom = plan.atom_for(0)
        self.assertEqual(atom.columns, (0, 2))
        for rnd in plan.rounds:
            self.assertEqual(rnd.direction[0], rnd.direction[2])
        report = cp.decode_replies(plan, cp.run_probes(plan, lambda x: [2, 3]))
        # Column 2 appears in no row, so it decodes no coordinates.
        self.assertEqual(dict(report.values), {(0, 0): 2, (1, 2): 3, (0, 1): 2, (1, 1): 3})

    def test_empty_row_and_single_column(self):
        self.assertEqual(cp.plan_probes(1, [[0]]).calls, 1)
        plan = cp.plan_probes(3, [[0], [], [1, 2]])
        self.assertEqual(plan.calls, 2)
        report = cp.decode_replies(plan, cp.run_probes(plan, lambda x: [1, 0, 0]))
        self.assertEqual(report.all_zero_rows, (1, 2))
        self.assertEqual(dict(report.values), {(0, 0): 1, (2, 1): 0, (2, 2): 0})

    def test_switch_wholly_outside_bound_drives_zero_bit(self):
        """An unbounded switch can never change a reply; all its bits are 0."""
        plan = cp.plan_probes(3, [[0], [1]], {9: [2]})
        self.assertEqual(plan.declared_zero_columns, (2,))
        self.assertEqual(len(plan.rounds), 1)
        for rnd in plan.rounds:
            self.assertEqual(rnd.direction[2], 0)

    def test_atom_cap_is_explicit(self):
        with self.assertRaises(cp.ProbePlanError) as ctx:
            cp.plan_probes(cp.MAX_ATOMS + 1, [[i] for i in range(cp.MAX_ATOMS + 1)])
        self.assertIn("MAX_ATOMS", str(ctx.exception))


class TestBindingFailures(unittest.TestCase):
    def test_switch_collision_reports_row_and_switch(self):
        pattern = [[0, 1], [1, 2]]
        switches = {7: [0, 1]}
        with self.assertRaises(cp.ProbePlanError) as ctx:
            cp.plan_probes(3, pattern, switches)
        err = ctx.exception
        self.assertEqual(len(err.conflicts), 1)
        conflict = err.conflicts[0]
        self.assertEqual(conflict.row, 0)
        self.assertEqual(conflict.switch_id, 7)
        self.assertEqual(conflict.columns, (0, 1))
        self.assertIn("row 0", str(err))
        self.assertIn("switch 7", str(err))

    def test_collision_detected_across_multiple_switches(self):
        pattern = [[0, 1, 2], [2, 3]]
        switches = {1: [0, 1], 2: [2, 4]}
        with self.assertRaises(cp.ProbePlanError) as ctx:
            cp.plan_probes(5, pattern, switches)
        pairs = {(c.row, c.switch_id) for c in ctx.exception.conflicts}
        self.assertEqual(pairs, {(0, 1)})

    def test_callback_never_invoked_on_conflict(self):
        calls = []

        def derivative(x):
            calls.append(tuple(x))
            return [0, 0]

        with self.assertRaises(cp.ProbePlanError):
            cp.compress(3, [[0, 1], [1, 2]], derivative, {9: [0, 1]})
        self.assertEqual(calls, [])

    def test_single_switch_cluster_is_one_atom(self):
        """A switch merging three one-per-row columns is one atom: 2 calls."""
        pattern = [[0, 3], [1, 3], [2, 3]]
        plan = cp.plan_probes(4, pattern, {7: [0, 1, 2]})
        self.assertEqual(plan.calls, 2)
        self.assertEqual(len(plan.atoms), 2)
        self.assertEqual(plan.atom_for(0).columns, (0, 1, 2))
        for rnd in plan.rounds:
            bits = {rnd.direction[c] for c in (0, 1, 2)}
            self.assertEqual(len(bits), 1)

    def test_multiple_collisions_all_reported(self):
        # Collision A: switch 1 columns 0,1 both in row 0.
        # Collision B: switch 2 columns 2,3 both in row 2.
        # Switch 3 (cols 4,5) and switch 4 (cols 6,7) never collide.
        pattern = [[0, 1, 4], [4, 6], [2, 3, 5], [5, 7]]
        switches = {1: [0, 1], 2: [2, 3], 3: [4, 5], 4: [6, 7]}
        with self.assertRaises(cp.ProbePlanError) as ctx:
            cp.plan_probes(8, pattern, switches)
        found = {(c.row, c.switch_id) for c in ctx.exception.conflicts}
        self.assertEqual(found, {(0, 1), (2, 2)})
        text = str(ctx.exception)
        self.assertIn("switch 1", text)
        self.assertIn("switch 2", text)
        self.assertNotIn("switch 3", text)
        self.assertNotIn("switch 4", text)

    def test_colour_binding_conflict(self):
        with self.assertRaises(cp.ProbePlanError) as ctx:
            cp.plan_probes(4, [[0, 1], [2, 3]], {1: [0, 2], 2: [2, 3]})
        b = ctx.exception.binding_conflicts
        self.assertEqual(len(b), 1)
        self.assertEqual(b[0].column, 2)
        self.assertEqual({b[0].switch_a, b[0].switch_b}, {1, 2})

    def test_invalid_switch_members(self):
        with self.assertRaises(cp.ProbePlanError):
            cp.plan_probes(3, [[0, 1], [1, 2]], {1: [0, 9]})
        with self.assertRaises(cp.ProbePlanError):
            cp.plan_probes(3, [[0, 1], [1, 2]], {1: []})
        with self.assertRaises(cp.ProbePlanError):
            cp.plan_probes(3, [[0, 1], [1, 2]], {1: [0, 0]})


class TestInputValidation(unittest.TestCase):
    def test_bad_patterns(self):
        bad = [
            (0, [[0]]),
            (-1, [[0]]),
            (2, []),
            (2, [(-1,)]),
            (2, [(3,)]),
            (2, [(0, 0)]),
            (2, [(True,)]),
            (2, [None]),
        ]
        for ncols, pattern in bad:
            with self.assertRaises(cp.ProbePlanError):
                cp.plan_probes(ncols, pattern)

    def test_bad_replies(self):
        pattern = [[0, 1], [1, 2]]
        plan = cp.plan_probes(3, pattern)
        with self.assertRaises(cp.ProbePlanError):
            cp.run_probes(plan, lambda x: [0])  # wrong length
        with self.assertRaises(cp.ProbePlanError):
            cp.run_probes(plan, lambda x: ["a", "b"])  # non-number
        valid = [0, 0]
        with self.assertRaises(cp.ProbePlanError):
            cp.decode_replies(plan, [valid])  # too few replies

    def test_direction_width_and_values(self):
        plan = cp.plan_probes(6, [[0, 1], [2, 3], [4, 5]])
        for rnd in plan.rounds:
            self.assertEqual(len(rnd.direction), 6)
            self.assertLessEqual(set(rnd.direction), {0, 1})
            self.assertEqual(list(cp.apply_direction(plan, rnd.index)), list(rnd.direction))
        with self.assertRaises(cp.ProbePlanError):
            cp.apply_direction(plan, 99)


class TestRendering(unittest.TestCase):
    def test_render_contains_rounds_and_rule(self):
        plan = cp.plan_probes(4, [[0, 1], [1, 2], [3]])
        text = cp.render_plan(plan)
        self.assertIn("calls=", text)
        self.assertIn("round 0", text)
        self.assertIn("decode:", text)
        for rnd in plan.rounds:
            self.assertEqual(len(rnd.direction), 4)


if __name__ == "__main__":
    unittest.main()
