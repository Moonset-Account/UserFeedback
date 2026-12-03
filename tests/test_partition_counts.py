"""Symbolic partition correctness, exact counts, brute-force cross-checks
and the >1-billion-combinations scale requirement."""

import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import flagcompiler as fc  # noqa: E402
from _support import (  # noqa: E402
    all_contexts,
    brute_label_matrix,
    context_count,
    standard_attributes,
    tier_flag,
)


class TestPartitionStructure(unittest.TestCase):
    def test_partition_weights_cover_the_whole_domain(self):
        attrs = standard_attributes()
        version = fc.Version("v", attrs, [tier_flag()], target="tier_flag")
        partitions = fc.build_version_partitions(version)
        for part in partitions:
            self.assertEqual(part.total_size, part.spec.domain_size())
        total_cell_weight = 0
        cell_count = 0
        for cell in fc.iter_cells(partitions):
            total_cell_weight += cell.weight
            cell_count += 1
        self.assertEqual(total_cell_weight, context_count(version))
        # Few boundary points -> few cells (far smaller than 3*121*4=1452).
        self.assertLessEqual(cell_count, 20)

    def test_numeric_atoms_are_exact_closed_ranges(self):
        attrs = [fc.AttributeSpec("age", "int", min_value=0, max_value=20,
                                 missing_allowed=False)]
        flag = fc.FlagSpec("f", [fc.Rule(fc.attr_between("age", 5, 10), "x")])
        version = fc.Version("v", attrs, [flag])
        part = fc.build_version_partitions(version)[0]
        ranges = [(a.lo, a.hi, a.size) for a in part.atoms if a.kind == "range"]
        self.assertEqual(ranges, [(0, 4, 5), (5, 10, 6), (11, 20, 10)])
        # Representatives are the minimal value of each range.
        reps = {a.lo: a.representative for a in part.atoms if a.kind == "range"}
        self.assertEqual(reps[0], 0)
        self.assertEqual(reps[5], 5)
        self.assertEqual(reps[11], 11)

    def test_multiple_intervals_interleave_into_fine_atoms(self):
        attrs = [fc.AttributeSpec("age", "int", min_value=0, max_value=100,
                                 missing_allowed=False)]
        flag = fc.FlagSpec("f", [
            fc.Rule(fc.attr_between("age", 18, 65), "a"),
            fc.Rule(fc.attr_between("age", 30, 40), "b"),
        ])
        version = fc.Version("v", attrs, [flag])
        part = fc.build_version_partitions(version)[0]
        ranges = [(a.lo, a.hi) for a in part.atoms if a.kind == "range"]
        # Cuts from both intervals: 18,66 and 30,41 plus bounds 0,101.
        self.assertIn((18, 29), ranges)
        self.assertIn((30, 40), ranges)
        self.assertIn((41, 65), ranges)
        self.assertIn((66, 100), ranges)
        self.assertIn((0, 17), ranges)
        # Every atom is uniform for both predicates.
        for atom in part.atoms:
            for value in (atom.representative, atom.lo, atom.hi):
                self.assertTrue(atom.contains(value))

    def test_enum_values_grouped_by_predicate_signature(self):
        values = tuple(f"v{i}" for i in range(5))
        attrs = [fc.AttributeSpec("tier", "enum", values=values,
                                  missing_allowed=False)]
        flag = fc.FlagSpec("f", [
            fc.Rule(fc.attr_eq("tier", "v0"), "a"),
            fc.Rule(fc.attr_in("tier", ["v1", "v2"]), "b"),
        ])
        version = fc.Version("v", attrs, [flag])
        part = fc.build_version_partitions(version)[0]
        groups = sorted(
            (tuple(a.values), a.size, a.representative)
            for a in part.atoms if a.kind == "enum_group"
        )
        self.assertEqual(groups, [
            (("v0",), 1, "v0"),
            (("v1", "v2"), 2, "v1"),
            (("v3", "v4"), 2, "v3"),
        ])

    def test_missing_is_singleton_atom_with_weight_one(self):
        attrs = [fc.AttributeSpec("tier", "enum", values=("a", "b"),
                                  missing_allowed=True)]
        version = fc.Version("v", attrs, [fc.FlagSpec("f", [])])
        part = fc.build_version_partitions(version)[0]
        missing_atoms = [a for a in part.atoms if a.kind == "missing"]
        self.assertEqual(len(missing_atoms), 1)
        self.assertEqual(missing_atoms[0].size, 1)
        self.assertIsNone(missing_atoms[0].representative)


class TestMatrixMatchesBruteForce(unittest.TestCase):
    def _pair(self):
        attrs = [
            fc.AttributeSpec("age", "int", min_value=0, max_value=10,
                             missing_allowed=True),
            fc.AttributeSpec("tier", "enum", values=("a", "b", "c"),
                             missing_allowed=True),
        ]

        def version(name, boundary):
            ref = fc.FlagSpec("ref", [
                fc.Rule(fc.attr_eq("tier", "a"), "ra"),
                fc.Rule(fc.attr_in("tier", ["b", "c"]), "rbc"),
            ], default="rnone")
            svc = fc.FlagSpec("svc", [
                fc.Rule(fc.all_of(
                    fc.attr_between("age", 0, boundary),
                    fc.flag_in("ref", ["ra", "rbc"]),
                ), "enabled"),
                fc.Rule(fc.attr_is_missing("age"), "no-age"),
                fc.Rule(fc.c_true(), "disabled"),
            ])
            return fc.Version(name, attrs, [ref, svc], target="svc")

        return version("old", 5), version("new", 7), attrs

    def test_label_matrix_equals_exhaustive_evaluation(self):
        old, new, _ = self._pair()
        report = fc.compare_versions(old, new)
        brute = brute_label_matrix(old, new, "svc")

        symbolic = report.label_matrix
        self.assertEqual(set(symbolic), set(brute))
        for key, count in brute.items():
            self.assertEqual(symbolic[key], count, msg=f"bucket {key}")
        self.assertEqual(sum(symbolic.values()), context_count(old))
        self.assertEqual(report.total_contexts, context_count(old))

    def test_witness_is_the_lexicographically_minimal_changed_context(self):
        old, new, attrs = self._pair()
        report = fc.compare_versions(old, new)
        from _support import brute_outcome_label

        # Independent oracle: exhaustive scan for the minimal changed context.
        order_key = lambda ctx: fc.context.context_order_key(attrs, ctx)  # noqa: E731
        changed_contexts = []
        old_eng = fc.Engine(old)
        new_eng = fc.Engine(new)
        for ctx in all_contexts(old):
            ol = brute_outcome_label(old_eng, "svc", ctx)
            nl = brute_outcome_label(new_eng, "svc", ctx)
            if ol != nl:
                changed_contexts.append((order_key(ctx), ctx, (ol, nl)))
        self.assertTrue(changed_contexts)
        expected_min = min(changed_contexts, key=lambda t: t[0])
        self.assertEqual(report.witness, expected_min[1])
        self.assertEqual(
            (report.witness_transition[0].label, report.witness_transition[1].label),
            expected_min[2],
        )

    def test_every_bucket_representative_is_minimal_in_its_bucket(self):
        old, new, _ = self._pair()
        report = fc.compare_versions(old, new)
        from _support import brute_outcome_label
        old_eng = fc.Engine(old)
        new_eng = fc.Engine(new)
        bucket_min: dict[tuple[str, str], tuple[tuple, dict]] = {}
        for ctx in all_contexts(old):
            key = (
                brute_outcome_label(old_eng, "svc", ctx),
                brute_outcome_label(new_eng, "svc", ctx),
            )
            key_order = fc.context.context_order_key(old.attributes, ctx)
            if key not in bucket_min or key_order < bucket_min[key][0]:
                bucket_min[key] = (key_order, dict(ctx))
        for bucket in report.buckets:
            expected = bucket_min[bucket.key][1]
            self.assertEqual(bucket.representative, expected, msg=bucket.key)


class TestBillionScale(unittest.TestCase):
    def test_more_than_one_billion_contexts_exact_counts(self):
        attrs = [
            fc.AttributeSpec("age", "int", min_value=1, max_value=10_000_000,
                             missing_allowed=False),
            fc.AttributeSpec("tier", "enum",
                             values=tuple(f"t{i}" for i in range(101)),
                             missing_allowed=False),
        ]

        def make(name, upper):
            ref = fc.FlagSpec("ref", [
                fc.Rule(fc.attr_in("tier", ["t0", "t1"]), "gold"),
            ], default="other")
            svc = fc.FlagSpec("svc", [
                fc.Rule(fc.all_of(
                    fc.attr_between("age", 18, upper),
                    fc.flag_eq("ref", "gold"),
                ), "premium"),
                fc.Rule(fc.attr_between("age", 1, 17), "young"),
                fc.Rule(fc.c_true(), "standard"),
            ])
            return fc.Version(name, attrs, [ref, svc], target="svc")

        old = make("old", 65)
        new = make("new", 70)
        report = fc.compare_versions(old, new)

        self.assertGreater(report.total_contexts, 1_000_000_000)
        self.assertEqual(report.total_contexts, 10_000_000 * 101)
        self.assertEqual(sum(report.matrix.values()), report.total_contexts)
        # Only boundary points matter: 4 age atoms x 2 tier signatures = 8 cells.
        self.assertLessEqual(report.cells_scanned, 12)

        m = report.label_matrix
        self.assertEqual(m[("young", "young")], 17 * 101)
        self.assertEqual(m[("premium", "premium")], 48 * 2)          # ages 18..65
        self.assertEqual(m[("standard", "premium")], 5 * 2)         # ages 66..70
        self.assertEqual(m[("standard", "standard")], 1_009_998_177)
        self.assertEqual(report.changed_context_count, 10)
        # Minimal witness of the boundary extension: age 66, first gold tier t0.
        self.assertEqual(report.witness, {"age": 66, "tier": "t0"})
        self.assertEqual(
            (report.witness_transition[0].label, report.witness_transition[1].label),
            ("standard", "premium"),
        )

    def test_arbitrary_precision_weights(self):
        attrs = [fc.AttributeSpec("big", "int", min_value=0, max_value=10**30,
                                  missing_allowed=False)]
        flag = fc.FlagSpec("f", [fc.Rule(fc.attr_between("big", 1, 2), "v")])
        version = fc.Version("v", attrs, [flag], target="f")
        partitions = fc.build_version_partitions(version)
        cells = list(fc.iter_cells(partitions))
        self.assertEqual(sum(c.weight for c in cells), 10**30 + 1)
        report = fc.compare_versions(version, version)
        self.assertEqual(report.total_contexts, 10**30 + 1)
        self.assertEqual(report.changed_context_count, 0)
        self.assertIsNone(report.witness)


if __name__ == "__main__":
    unittest.main(verbosity=2)
