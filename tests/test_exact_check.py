"""Tests for the exact branch-weighted probability verification entry."""

import os
import subprocess
import sys
import unittest
from fractions import Fraction

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from block_decoder import (  # noqa: E402
    assert_distribution_matches,
    exact_decoder_distribution,
    target_autoregressive_distribution,
    verify_small_tree,
)
from block_decoder.synthetic import paired_synthetic_trees  # noqa: E402
from support import E, F, grid2_trees, zero_heavy_pair  # noqa: E402


class TestExactCheckHandFixtures(unittest.TestCase):
    def test_grid2_exact_distribution_and_target_equality(self):
        target, draft = grid2_trees()
        report = verify_small_tree(target, draft, draft_len=1, terminator=E, max_len=2)
        self.assertTrue(report.matches, msg=report.summary())
        # Auditable hand-derived law (matches the exhaustive grid tally).
        expected = {
            (0, 1): F(1, 4),
            (0, 2): F(1, 4),
            (2,): F(1, 2),
        }
        self.assertEqual(report.decoder_distribution, expected)
        self.assertEqual(report.target_distribution, expected)
        self.assertEqual(report.total_decoder_mass, F(1))
        self.assertEqual(report.total_target_mass, F(1))
        # The fixture contains explicit zero entries in both trees.
        self.assertGreaterEqual(report.zero_target_entries, 1)
        self.assertGreaterEqual(report.zero_draft_entries, 1)

    def test_zero_heavy_pair_matches_target_for_many_lengths(self):
        target, draft = zero_heavy_pair(max_depth=10)
        # Root target has token B(1) at zero mass; root draft has END(2) zero.
        self.assertEqual(target.prob((), 1), F(0))
        self.assertEqual(draft.prob((), E), F(0))
        for k in (1, 2, 3):
            for max_len in (1, 2, 3, 5, 6):
                report = assert_distribution_matches(
                    target, draft, draft_len=k, terminator=E, max_len=max_len
                )
                self.assertEqual(report.total_decoder_mass, F(1))
                self.assertEqual(report.total_target_mass, F(1))
                # The target-zero root token B can never start an output
                # sequence in the exact law (its acceptance weight is 0 and
                # the residual never gives it positive mass at the root).
                for seq in report.decoder_distribution:
                    self.assertNotEqual(seq[0], 1, msg=f"zero-root token emitted in {seq}")
                # Every recorded weight is strictly positive.
                self.assertTrue(all(w > 0 for w in report.decoder_distribution.values()))

    def test_length_one_is_root_marginal_for_any_block_len(self):
        target, draft = zero_heavy_pair(max_depth=6)
        root_target = target.distribution(())
        for k in (1, 2, 4):
            dec_dist = exact_decoder_distribution(target, draft, k, E, max_len=1)
            self.assertEqual(dec_dist, {
                (int(t),): F(p) for t, p in root_target.items() if F(p) > 0
            })
            tgt_dist = target_autoregressive_distribution(target, E, 1)
            self.assertEqual(tgt_dist, dec_dist)

    def test_early_termination_sequences_present_and_terminal(self):
        target, draft = paired_synthetic_trees(vocab_size=3, max_depth=8)
        report = verify_small_tree(target, draft, draft_len=2, terminator=E, max_len=5)
        self.assertTrue(report.matches, msg=report.summary())
        # Early-stopped sequences ending in the terminator exist and carry
        # positive mass; no sequence continues after the terminator.
        term_seqs = [s for s in report.decoder_distribution if E in s]
        self.assertGreater(len(term_seqs), 0)
        for seq in term_seqs:
            self.assertEqual(seq[-1], E)
        # The one-token terminator outcome equals the target root END prob.
        self.assertIn((E,), report.decoder_distribution)
        self.assertEqual(
            report.decoder_distribution[(E,)], target.prob(() , E)
        )
        # Mass of early-terminated outputs is positive and the cap also
        # produces length-5 prefixes without END.
        early_mass = sum(w for s, w in report.decoder_distribution.items() if s[-1] == E)
        self.assertGreater(early_mass, F(0))
        capped = [s for s in report.decoder_distribution if len(s) == 5 and s[-1] != E]
        # At least some capped prefixes exist for this fixture.
        self.assertGreater(len(capped), 0)

    def test_uniform_trees_analytically_known(self):
        # Uniform vocab-3 trees: every token probability 1/3 everywhere.
        from block_decoder.synthetic import complete_tree, uniform_weight_fn

        target = complete_tree("u-t", 3, 6, uniform_weight_fn)
        draft = complete_tree("u-d", 3, 6, uniform_weight_fn)
        for k in (1, 2, 3):
            for max_len in (1, 2, 4):
                report = verify_small_tree(target, draft, k, E, max_len)
                self.assertTrue(report.matches, msg=report.summary())
                # With p == q the ratio is 1 everywhere: every draft is
                # accepted and blocks are K drafts + one bonus; the resulting
                # law is plainly the uniform target autoregressive law.
                self.assertEqual(report.total_decoder_mass, F(1))


class TestExactCheckEntrypoints(unittest.TestCase):
    def test_report_reports_mismatch_fields_when_forced(self):
        # The comparison machinery must expose diffs if distributions differ;
        # exercise it with two deliberately different dicts via the report
        # dataclass path used by verify_small_tree internals.
        from block_decoder.exact_check import DistributionReport

        report = DistributionReport(
            max_len=1,
            terminator=E,
            decoder_distribution={(0,): F(1)},
            target_distribution={(0,): F(1, 2), (1,): F(1, 2)},
            matches=False,
            total_decoder_mass=F(1),
            total_target_mass=F(1),
            only_in_target={(1,): F(1, 2)},
        )
        self.assertFalse(report.matches)
        text = report.summary()
        self.assertIn("only target", text)

    def test_cli_entry_runs_and_reports_match(self):
        proc = subprocess.run(
            [sys.executable, "-m", "block_decoder", "--max-len", "3", "--draft-len", "2"],
            cwd=_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("exact match: True", proc.stdout)
        self.assertIn("Decoder exact distribution", proc.stdout)

    def test_cli_module_entry_also_works(self):
        proc = subprocess.run(
            [sys.executable, "-m", "block_decoder.exact_check", "--max-len", "2"],
            cwd=_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("exact match: True", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
