"""End-to-end compiler: per-context inputs, shared-table merging, deterministic
row ordering under interleaving, input forms, validation and the
unrepresentable-before-table guarantee."""

import os
import sys
import time
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TESTS = os.path.dirname(os.path.abspath(__file__))
for _p in (_TESTS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import freqcompiler.core as core  # noqa: E402
from freqcompiler import (  # noqa: E402
    CompiledFrequencyTables,
    FrequencyRow,
    Interval,
    SpecError,
    UnrepresentableError,
    compile_frequency_tables,
    compile_spec,
    is_representable,
)
from oracle import brute_force_lex_min  # noqa: E402


VOCAB = ["a", "b", "c"]


class TestBasicCompilation(unittest.TestCase):
    def test_single_mapping_context(self):
        result = compile_frequency_tables({"ctx1": {"a": 2, "b": 1}}, ["a", "b"], 6)
        self.assertIsInstance(result, CompiledFrequencyTables)
        self.assertEqual(len(result), 1)
        row = result.rows[0]
        self.assertIsInstance(row, FrequencyRow)
        self.assertEqual(row.context_ids, ("ctx1",))
        self.assertEqual(row.table_id, "ctx1")  # standalone table id == context id
        self.assertIs(result.row_for("ctx1"), row)
        self.assertIs(result["ctx1"], row)
        self.assertEqual(row.frequencies, brute_force_lex_min((2, 1), 6))
        self.assertEqual(row.total, 6)

    def test_sequence_contexts_get_integer_ids(self):
        result = compile_frequency_tables(
            [{"a": 1}, {"b": 1}, {"c": 1}], VOCAB, 5
        )
        self.assertEqual([r.context_ids for r in result.rows], [(0,), (1,), (2,)])
        self.assertIs(result.row_for(0), result.rows[0])
        self.assertEqual(result.row_for(1).interval("b"), result.rows[1].interval("b"))

    def test_aligned_integer_count_vectors(self):
        by_mapping = compile_frequency_tables({"c": {"a": 3, "b": 1}}, ["a", "b"], 8)
        by_sequence = compile_frequency_tables({"c": [3, 1]}, ["a", "b"], 8)
        self.assertEqual(
            by_mapping.row_for("c").frequencies,
            by_sequence.row_for("c").frequencies,
        )
        self.assertEqual(by_mapping.row_for("c").frequencies, (6, 2))

    def test_bare_single_count_vector_is_accepted(self):
        result = compile_frequency_tables([1, 1, 1], VOCAB, 5)
        self.assertEqual(len(result), 1)
        self.assertEqual(result.rows[0].frequencies, (1, 2, 2))


class TestSharedTableMerging(unittest.TestCase):
    def test_interleaved_groups_merge_counts_and_share_row(self):
        # Group G1 members appear at context positions 0 and 2 (interleaved
        # with G2 at positions 1 and 3).
        contexts = {
            "c0": {"a": 1},
            "c1": {"b": 1},
            "c2": {"b": 2},  # merged into G1: (a=1, b=2, c=0)
            "c3": {"c": 1},  # merged into G2: (b=1, c=1, a=0)
        }
        sharing = [["c0", "c2"], ["c1", "c3"]]
        result = compile_frequency_tables(contexts, VOCAB, 6, sharing=sharing)

        # Rows emitted by first-appearance order of their member contexts.
        self.assertEqual(len(result), 2)
        g1 = result.rows[0]
        g2 = result.rows[1]
        self.assertEqual(g1.context_ids, ("c0", "c2"))
        self.assertEqual(g2.context_ids, ("c1", "c3"))
        self.assertEqual(g1.table_id, 0)
        self.assertEqual(g2.table_id, 1)

        # Identity sharing: both contexts resolve to the exact same row object.
        self.assertIs(result.row_for("c0"), g1)
        self.assertIs(result.row_for("c2"), g1)
        self.assertIs(result.row_for("c1"), g2)
        self.assertIs(result.row_for("c3"), g2)

        # Merged counts drive exact optimal vectors.
        self.assertEqual(g1.merged_counts, (1, 2, 0))
        self.assertEqual(g1.frequencies, brute_force_lex_min((1, 2, 0), 6))
        self.assertEqual(g1.frequencies, (2, 4, 0))
        self.assertEqual(g2.merged_counts, (0, 1, 1))
        self.assertEqual(g2.frequencies, brute_force_lex_min((0, 1, 1), 6))
        self.assertEqual(g2.frequencies, (0, 3, 3))

        # Shared rows carry the same interval/reverse interface for both users.
        self.assertEqual(g1.interval("b"), Interval("b", 2, 6))
        self.assertEqual(
            [g1.symbol_at(p) for p in range(6)], list(g1.reverse_table())
        )
        self.assertEqual(g1.reverse_table(), ("a", "a", "b", "b", "b", "b"))

    def test_interleaved_private_context_between_shared_members(self):
        contexts = {
            "c0": {"a": 5},
            "c1": {"b": 1},       # private
            "c2": {"a": 5},       # joins G with c0
            "c3": {"c": 1},       # private
        }
        result = compile_frequency_tables(
            contexts, VOCAB, 10, sharing=[["c0", "c2"]]
        )
        # First appearance order: shared G (c0), private c1, private c3.
        self.assertEqual([r.context_ids for r in result.rows],
                         [("c0", "c2"), ("c1",), ("c3",)])
        shared = result.rows[0]
        # Merged (a=10) vs budget 10: a is the only appeared token -> (10,0,0).
        self.assertEqual(shared.merged_counts, (10, 0, 0))
        self.assertEqual(shared.frequencies, (10, 0, 0))
        self.assertIs(result.row_for("c0"), result.row_for("c2"))
        self.assertIs(result.row_for("c1"), result.rows[1])
        self.assertIs(result.row_for("c3"), result.rows[2])

    def test_merging_changes_the_table_vs_separate_rows(self):
        contexts = {"left": {"a": 5}, "right": {"b": 5}}
        shared = compile_frequency_tables(
            contexts, ["a", "b"], 10, sharing=[["left", "right"]]
        )
        self.assertEqual(shared.rows[0].frequencies, (5, 5))

        separate = compile_frequency_tables(contexts, ["a", "b"], 10)
        self.assertEqual([r.frequencies for r in separate.rows], [(10, 0), (0, 10)])

    def test_sharing_mapping_forms_equivalent(self):
        contexts = {"c0": {"a": 1}, "c1": {"b": 1}, "c2": {"a": 1}}
        groups_seq = compile_frequency_tables(
            contexts, ["a", "b"], 4, sharing=[["c0", "c2"]]
        )
        groups_by_table = compile_frequency_tables(
            contexts, ["a", "b"], 4, sharing={"G": ["c0", "c2"]}
        )
        ctx_to_table = compile_frequency_tables(
            contexts, ["a", "b"], 4,
            sharing={"c0": "G", "c2": "G", "c1": "c1"},
        )
        self.assertEqual(
            groups_seq.row_for("c0").frequencies,
            groups_by_table.row_for("c0").frequencies,
        )
        self.assertEqual(
            ctx_to_table.table_for("G").frequencies,
            groups_by_table.table_for("G").frequencies,
        )
        # In the ctx->table form, c1 is explicitly mapped to its own table id.
        self.assertEqual(ctx_to_table.row_for("c1").table_id, "c1")

    def test_compile_spec_dict_entry(self):
        spec = {
            "contexts": {"c0": {"a": 1}, "c1": {"b": 1}},
            "vocab": ["a", "b"],
            "total": 4,
            "sharing": {"G": ["c0", "c1"]},
        }
        result = compile_spec(spec)
        self.assertEqual(len(result), 1)
        self.assertEqual(result.rows[0].context_ids, ("c0", "c1"))
        # "counts" is accepted as an alias for "contexts".
        result2 = compile_spec(
            {"counts": {"c0": {"a": 1}}, "vocab": ["a"], "total": 2}
        )
        self.assertEqual(len(result2), 1)


class TestUnrepresentableAndValidation(unittest.TestCase):
    def test_more_appeared_tokens_than_budget_raises(self):
        contexts = {"c": {"a": 1, "b": 1, "c": 1}}
        with self.assertRaises(UnrepresentableError) as cm:
            compile_frequency_tables(contexts, VOCAB, 2)
        message = str(cm.exception)
        self.assertIn("3", message)
        self.assertIn("2", message)
        self.assertIn("exceed", message)

    def test_unrepresentable_reported_before_any_row_constructed(self):
        contexts = {"bad": {"a": 1, "b": 1, "c": 1}}
        constructed = []
        original = core.FrequencyRow

        class SpyRow(original):
            def __init__(self, *args, **kwargs):
                constructed.append(1)
                super().__init__(*args, **kwargs)

        with mock.patch.object(core, "FrequencyRow", SpyRow):
            with self.assertRaises(UnrepresentableError):
                compile_frequency_tables(contexts, VOCAB, 2)
        self.assertEqual(constructed, [])

    def test_bad_second_group_still_blocks_all_tables(self):
        contexts = {
            "ok": {"a": 1},
            "bad": {"a": 1, "b": 1, "c": 1},
        }
        constructed = []
        original = core.FrequencyRow

        class SpyRow(original):
            def __init__(self, *args, **kwargs):
                constructed.append(1)
                super().__init__(*args, **kwargs)

        with mock.patch.object(core, "FrequencyRow", SpyRow):
            with self.assertRaises(UnrepresentableError):
                compile_frequency_tables(contexts, VOCAB, 2)
        self.assertEqual(constructed, [])

    def test_representability_helpers(self):
        self.assertTrue(is_representable((1, 1, 1), 3, frozenset()))
        self.assertFalse(is_representable((1, 1, 1), 2, frozenset()))
        self.assertFalse(is_representable((1, 0), 5, frozenset({0})))

    def test_appeared_and_disabled_conflict(self):
        with self.assertRaises(UnrepresentableError):
            compile_frequency_tables(
                {"c": {"a": 1, "b": 1}}, VOCAB, 5, disabled=["a"]
            )

    def test_disabled_symbol_must_exist(self):
        with self.assertRaises(SpecError):
            compile_frequency_tables({"c": {"a": 1}}, VOCAB, 5, disabled=["zzz"])

    def test_duplicate_vocab_rejected(self):
        with self.assertRaises(SpecError):
            compile_frequency_tables({"c": {"a": 1}}, ["a", "a", "b"], 5)

    def test_unknown_count_symbol_rejected(self):
        with self.assertRaises(SpecError):
            compile_frequency_tables({"c": {"a": 1, "ghost": 2}}, VOCAB, 5)

    def test_count_vector_length_mismatch(self):
        with self.assertRaises(SpecError):
            compile_frequency_tables({"c": [1, 2]}, VOCAB, 5)

    def test_total_must_be_positive_integer(self):
        with self.assertRaises(SpecError):
            compile_frequency_tables({"c": {"a": 1}}, ["a"], 0)
        with self.assertRaises(SpecError):
            compile_frequency_tables({"c": {"a": 1}}, ["a"], -3)
        with self.assertRaises(SpecError):
            compile_frequency_tables({"c": {"a": 1}}, ["a"], 1.5)
        with self.assertRaises(SpecError):
            compile_frequency_tables({"c": {"a": 1}}, ["a"], "8")

    def test_sharing_references_unknown_context(self):
        with self.assertRaises(SpecError):
            compile_frequency_tables(
                {"c0": {"a": 1}}, ["a"], 4, sharing=[["c0", "nope"]]
            )

    def test_context_in_two_groups_rejected(self):
        with self.assertRaises(SpecError):
            compile_frequency_tables(
                {"c0": {"a": 1}, "c1": {"b": 1}},
                ["a", "b"],
                4,
                sharing=[["c0", "c1"], ["c0"]],
            )

    def test_empty_group_rejected(self):
        with self.assertRaises(SpecError):
            compile_frequency_tables(
                {"c0": {"a": 1}}, ["a"], 4, sharing=[[]]
            )

    def test_unknown_context_lookup(self):
        result = compile_frequency_tables({"c0": {"a": 1}}, ["a"], 4)
        with self.assertRaises(KeyError):
            result.row_for("missing")
        with self.assertRaises(KeyError):
            result.table_for("missing-table")


class TestLargerSyntheticSmoke(unittest.TestCase):
    def test_moderate_budget_table_is_consistent_and_fast(self):
        import random

        rng = random.Random(42)
        vocab = [f"tok_{i:03d}" for i in range(48)]
        counts = {f"ctx_{j}": {v: rng.randint(0, 12) for v in vocab} for j in range(3)}
        start = time.perf_counter()
        result = compile_frequency_tables(
            counts, vocab, 1024, sharing=[["ctx_0", "ctx_1"]]
        )
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 10.0, f"compilation took {elapsed:.2f}s")
        self.assertEqual(len(result), 2)  # shared ctx0+ctx1, private ctx2
        for row in result.rows:
            self.assertEqual(sum(row.frequencies), 1024)
            self.assertEqual(row.boundaries[-1], 1024)
            rev = row.reverse_table()
            self.assertEqual(len(rev), 1024)
            # Every reverse-lookup code agrees with the expanded table and
            # lands inside the reported interval.
            for p in range(0, 1024, 7):
                sym = row.symbol_at(p)
                self.assertEqual(sym, rev[p])
                iv = row.interval(sym)
                self.assertTrue(iv.contains(p))


if __name__ == "__main__":
    unittest.main(verbosity=2)
