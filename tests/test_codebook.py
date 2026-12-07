"""Deterministic spec tests for the offline codebook generator.

Covers:
* the normal encoding/reconstruction flow;
* every boundary called out by the brief (K=1, K=n, M=1, N tight,
  zero counts / empty input, parameter validation);
* interleaved multi-category sharing structures (cyclic templates and a
  sharing-chain obstruction);
* exact hand-computed optima, audited through ``CodebookResult.verify``.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS_DIR)
for path in (ROOT, TESTS_DIR):
    if path not in sys.path:
        sys.path.insert(0, path)

import codebook  # noqa: E402
from codebook import CodebookError, generate_codebook  # noqa: E402


# Hand-designed instances.  Expected optima are derived in the module
# docstring / README and independently re-checked by tests/test_oracle*.


BRIDGE = {
    # Two axis-aligned heavy words and two mixed words that bridge the
    # shared fragment vectors.  At B=2 every fragment is a single-axis pair.
    "wA": (4, 0),
    "wB": (0, 4),
    "wC": (2, 2),
    "wD": (2, 2),
}

SCALAR_TRADEOFF = {
    # Single category: more codewords buy a smaller bottleneck.
    "a": (4,),
    "b": (4,),
    "c": (2,),
    "d": (2,),
}

AXIS_SPLIT = {"a": (6, 0), "b": (0, 6)}

M1_GROUPS = {
    "a": (1, 1),
    "b": (1, 1),
    "c": (2, 0),
    "d": (2, 0),
}

K_ALL_PROPORTIONAL = {"p": (2, 2), "q": (4, 4)}
K_ALL_MISMATCHED = {"p": (3, 1), "q": (1, 3)}

CYCLIC_INTERLEAVING = {
    # Four words built as sums of four shared 3-category templates, each
    # template used by exactly two words (K=2, M=2).  Every word totals 6,
    # so the M=2 lower bound B>=3 is attained.
    "w1": (2, 3, 1),  # t1=(2,1,0) + t2=(0,2,1)
    "w2": (1, 2, 3),  # t2=(0,2,1) + t3=(1,0,2)
    "w3": (2, 1, 3),  # t3=(1,0,2) + t4=(1,1,1)
    "w4": (3, 2, 1),  # t4=(1,1,1) + t1=(2,1,0)
}

CHAIN_OBSTRUCTION = {
    # The K=2 support requirements propagate around a three-category cycle;
    # the final axis unit can only be supported by one word.
    "a": (0, 2, 0),
    "b": (1, 0, 1),
    "c": (1, 1, 0),
}

BUDGET_INTERACTION = {"x": (7,), "y": (5,)}


def assert_encoding_valid(testcase: unittest.TestCase, result, word_vectors):
    """Run the built-in auditor and check per-word exact decoding."""
    report = result.verify()
    testcase.assertTrue(
        report.ok,
        msg="verification errors: " + "; ".join(report.errors),
    )
    for word, original in word_vectors.items():
        testcase.assertEqual(
            result.decode(word),
            tuple(original),
            msg=f"decode mismatch for {word!r}",
        )
    return report


class TestNormalFlow(unittest.TestCase):
    def test_bridge_interleaving_optimum_and_reconstruction(self):
        result = generate_codebook(BRIDGE, codeword_count=8, max_expansion=2,
                                   min_words_per_vector=2)
        self.assertEqual(result.status, "optimal", result.message)
        self.assertEqual(result.bottleneck, 2)
        self.assertEqual(result.used_codewords, 8)
        self.assertLessEqual(result.used_codewords, 8)

        report = assert_encoding_valid(self, result, BRIDGE)
        self.assertTrue(report.checks["reconstruction_exact_per_category"])
        self.assertTrue(report.checks["every_used_vector_shared_by_k_words"])
        self.assertTrue(report.checks["codewords_partitioned_exactly_once"])

        # Every issued codeword has total frequency exactly 2 at the optimum.
        self.assertEqual(
            {sum(vector) for vector in result.codeword_vectors.values()}, {2}
        )
        # Only the two axis-pair vector values are used, each by 3 words.
        self.assertEqual(set(result.vector_support), {(2, 0), (0, 2)})
        self.assertEqual(
            set(result.vector_support[(2, 0)]), {"wA", "wC", "wD"}
        )
        self.assertEqual(
            set(result.vector_support[(0, 2)]), {"wB", "wC", "wD"}
        )

        # Codeword ids are unique labels drawn from the pool and the reverse
        # table partitions them exactly once.
        all_ids = [
            cid for ids in result.reverse_query_table.values() for cid in ids
        ]
        self.assertEqual(sorted(all_ids), list(range(8)))
        for ids in result.reverse_query_table.values():
            self.assertLessEqual(len(ids), 2)
            self.assertEqual(len(ids), len(set(ids)))

    def test_bridge_pool_too_small_is_infeasible(self):
        result = generate_codebook(BRIDGE, 7, 2, 2)
        self.assertEqual(result.status, "infeasible")
        self.assertIsNone(result.bottleneck)
        self.assertEqual(result.codeword_vectors, {})

    def test_cyclic_three_category_interleaving(self):
        result = generate_codebook(
            CYCLIC_INTERLEAVING, 8, 2, 2
        )
        self.assertEqual(result.status, "optimal", result.message)
        self.assertEqual(result.bottleneck, 3)
        self.assertEqual(result.used_codewords, 8)
        assert_encoding_valid(self, result, CYCLIC_INTERLEAVING)

        # The four shared template values each have exactly two supporters.
        for vector, words in result.vector_support.items():
            self.assertGreaterEqual(len(words), 2, vector)

        tight = generate_codebook(CYCLIC_INTERLEAVING, 7, 2, 2)
        self.assertEqual(tight.status, "infeasible")

    def test_chain_obstruction_is_infeasible(self):
        result = generate_codebook(CHAIN_OBSTRUCTION, 9, 3, 2)
        self.assertEqual(result.status, "infeasible")
        # A larger expansion limit does not rescue the support-chain gap.
        result_m = generate_codebook(CHAIN_OBSTRUCTION, 12, 4, 2)
        self.assertEqual(result_m.status, "infeasible")

    def test_scalar_count_tradeoff_between_codeword_budget_and_bottleneck(self):
        rich = generate_codebook(SCALAR_TRADEOFF, 6, 2, 2)
        self.assertEqual(rich.status, "optimal")
        self.assertEqual(rich.bottleneck, 2)
        self.assertEqual(rich.used_codewords, 6)
        assert_encoding_valid(self, rich, SCALAR_TRADEOFF)
        self.assertEqual(
            set(rich.vector_support[(2,)]), {"a", "b", "c", "d"}
        )

        tight_pool = generate_codebook(SCALAR_TRADEOFF, 5, 2, 2)
        self.assertEqual(tight_pool.status, "optimal", tight_pool.message)
        # With only 5 codewords the two count-4 words must each stay whole
        # (4 pieces minimum for a B<4 split would force 6 total pieces).
        self.assertEqual(tight_pool.bottleneck, 4)
        self.assertEqual(tight_pool.used_codewords, 4)
        assert_encoding_valid(self, tight_pool, SCALAR_TRADEOFF)
        self.assertEqual(set(tight_pool.vector_support[(4,)]), {"a", "b"})
        self.assertEqual(set(tight_pool.vector_support[(2,)]), {"c", "d"})

    def test_codeword_pool_interacts_with_expansion_limit(self):
        # M=3 would allow B=3 for word x=(7,) in isolation, but N=4 forces
        # y=(5,) to take >=2 pieces at B=4 and x to take 2 pieces as well.
        result = generate_codebook(BUDGET_INTERACTION, 4, 3, 1)
        self.assertEqual(result.status, "optimal", result.message)
        self.assertEqual(result.bottleneck, 4)
        self.assertEqual(result.used_codewords, 4)
        assert_encoding_valid(self, result, BUDGET_INTERACTION)

    def test_single_category_k1_no_sharing_requirement(self):
        result = generate_codebook({"x": (5,), "y": (3,)}, 2, 1, 1)
        self.assertEqual(result.status, "optimal")
        self.assertEqual(result.bottleneck, 5)
        assert_encoding_valid(self, result, {"x": (5,), "y": (3,)})


class TestBoundaryParameters(unittest.TestCase):
    def test_k1_allows_private_fragments_and_optimal_splitting(self):
        result = generate_codebook(AXIS_SPLIT, 4, 2, 1)
        self.assertEqual(result.status, "optimal", result.message)
        self.assertEqual(result.bottleneck, 3)
        self.assertEqual(result.used_codewords, 4)
        assert_encoding_valid(self, result, AXIS_SPLIT)
        self.assertEqual(
            {v for v in result.codeword_vectors.values()}, {(3, 0), (0, 3)}
        )

        # Pool of exactly one codeword per word -> no splitting possible.
        whole = generate_codebook(AXIS_SPLIT, 2, 2, 1)
        self.assertEqual(whole.status, "optimal")
        self.assertEqual(whole.bottleneck, 6)
        self.assertEqual(whole.used_codewords, 2)
        assert_encoding_valid(self, whole, AXIS_SPLIT)

    def test_m1_forces_identical_word_vectors_for_shared_vectors(self):
        infeasible = generate_codebook(
            {"a": (1, 1), "b": (1, 1), "c": (2, 0)}, 3, 1, 2
        )
        self.assertEqual(infeasible.status, "infeasible")

        feasible = generate_codebook(M1_GROUPS, 4, 1, 2)
        self.assertEqual(feasible.status, "optimal", feasible.message)
        self.assertEqual(feasible.bottleneck, 2)
        self.assertEqual(feasible.used_codewords, 4)
        assert_encoding_valid(self, feasible, M1_GROUPS)

    def test_k_equals_number_of_words(self):
        proportional = generate_codebook(K_ALL_PROPORTIONAL, 3, 2, 2)
        self.assertEqual(proportional.status, "optimal", proportional.message)
        self.assertEqual(proportional.bottleneck, 4)
        self.assertEqual(proportional.used_codewords, 3)
        assert_encoding_valid(self, proportional, K_ALL_PROPORTIONAL)
        # One shared vector value must be supported by both words.
        self.assertEqual(set(proportional.vector_support[(2, 2)]), {"p", "q"})

        mismatched = generate_codebook(K_ALL_MISMATCHED, 4, 2, 2)
        self.assertEqual(mismatched.status, "infeasible")

    def test_k_larger_than_positive_word_count_is_infeasible(self):
        result = generate_codebook({"a": (1, 1), "zero": (0, 0)}, 2, 1, 2)
        self.assertEqual(result.status, "infeasible")
        self.assertIn("min_words_per_vector", result.message)

    def test_pool_smaller_than_positive_word_count_is_infeasible(self):
        result = generate_codebook({"a": (1, 0), "b": (0, 1)}, 1, 1, 1)
        self.assertEqual(result.status, "infeasible")
        self.assertIn("codeword_count", result.message)

    def test_all_zero_and_empty_inputs(self):
        zero_words = {"z": (0, 0), "q": (0, 0)}
        result = generate_codebook(zero_words, 5, 2, 3)
        self.assertEqual(result.status, "optimal")
        self.assertEqual(result.bottleneck, 0)
        self.assertEqual(result.used_codewords, 0)
        self.assertEqual(result.reverse_query_table, {"z": [], "q": []})
        report = result.verify()
        self.assertTrue(report.ok, report.errors)
        self.assertEqual(result.decode("z"), (0, 0))

        empty = generate_codebook({}, 5, 2, 1)
        self.assertEqual(empty.status, "optimal")
        self.assertEqual(empty.bottleneck, 0)
        self.assertTrue(empty.verify().ok)

    def test_sequence_input_gets_generated_names(self):
        result = generate_codebook([[1, 0], [0, 1]], 2, 1, 1)
        self.assertEqual(result.status, "optimal")
        self.assertEqual(set(result.reverse_query_table), {"word-0", "word-1"})
        assert_encoding_valid(self, result, {"word-0": (1, 0), "word-1": (0, 1)})

    def test_node_limit_returns_limit_status(self):
        result = generate_codebook(BRIDGE, 8, 2, 2, node_limit=1)
        self.assertEqual(result.status, "limit")
        self.assertIsNone(result.bottleneck)
        self.assertEqual(result.codeword_vectors, {})
        self.assertGreater(result.search_nodes, 0)


class TestInputValidation(unittest.TestCase):
    def test_invalid_parameters(self):
        with self.assertRaises(CodebookError):
            generate_codebook({"a": [1]}, 0, 1, 1)
        with self.assertRaises(CodebookError):
            generate_codebook({"a": [1]}, 2, 0, 1)
        with self.assertRaises(CodebookError):
            generate_codebook({"a": [1]}, 2, 1, 0)
        with self.assertRaises(CodebookError):
            generate_codebook({"a": [1]}, "two", 1, 1)
        with self.assertRaises(CodebookError):
            generate_codebook({"a": [1]}, 2, 1, 1.5)

    def test_invalid_vectors(self):
        with self.assertRaises(CodebookError):
            generate_codebook({"a": [1, -1]}, 2, 1, 1)
        with self.assertRaises(CodebookError):
            generate_codebook({"a": [1, "x"]}, 2, 1, 1)
        with self.assertRaises(CodebookError):
            generate_codebook({"a": []}, 2, 1, 1)
        with self.assertRaises(CodebookError):
            generate_codebook({"a": [1], "b": [1, 2]}, 2, 1, 1)
        with self.assertRaises(CodebookError):
            generate_codebook([1, 2, 3], 2, 1, 1)

    def test_decode_unknown_word_raises(self):
        result = generate_codebook({"a": [1]}, 1, 1, 1)
        with self.assertRaises(CodebookError):
            result.decode("ghost")


class TestSerializationAndCli(unittest.TestCase):
    def test_to_dict_is_json_roundtripable(self):
        result = generate_codebook(BRIDGE, 8, 2, 2)
        payload = result.to_dict()
        text = json.dumps(payload, ensure_ascii=False)
        restored = json.loads(text)
        self.assertEqual(restored["status"], "optimal")
        self.assertEqual(restored["bottleneck"], 2)
        self.assertEqual(restored["encoded_category_counts"]["0"], [2, 0])
        self.assertIn("reverse_query_table", restored)
        self.assertIsInstance(restored["vector_support"], list)
        for entry in restored["vector_support"]:
            self.assertIn("vector", entry)
            self.assertIn("words", entry)

    def test_cli_main_writes_json_file(self):
        spec = {
            "word_vectors": CYCLIC_INTERLEAVING,
            "codeword_count": 8,
            "max_expansion": 2,
            "min_words_per_vector": 2,
        }
        with tempfile.TemporaryDirectory() as tmp:
            input_path = os.path.join(tmp, "spec.json")
            output_path = os.path.join(tmp, "out.json")
            with open(input_path, "w", encoding="utf-8") as handle:
                json.dump(spec, handle)
            return_code = codebook.main(["--input", input_path, "--output", output_path])
            self.assertEqual(return_code, 0)
            with open(output_path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            self.assertEqual(payload["status"], "optimal")
            self.assertEqual(payload["bottleneck"], 3)
            self.assertEqual(payload["used_codewords"], 8)

    def test_cli_subprocess_smoke(self):
        import subprocess
        import sys

        spec = {
            "word_vectors": SCALAR_TRADEOFF,
            "codeword_count": 6,
            "max_expansion": 2,
            "min_words_per_vector": 2,
        }
        with tempfile.TemporaryDirectory() as tmp:
            input_path = os.path.join(tmp, "spec.json")
            output_path = os.path.join(tmp, "out.json")
            with open(input_path, "w", encoding="utf-8") as handle:
                json.dump(spec, handle)
            proc = subprocess.run(
                [sys.executable, os.path.join(ROOT, "codebook.py"),
                 "--input", input_path, "--output", output_path],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            with open(output_path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            self.assertEqual(payload["bottleneck"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
