"""Property-style checks over randomized synthetic documents.

These tests do not replace the hand-computed cases; instead they exercise many
randomly generated (but deterministic) configurations to check invariants that
must hold for every input: permutation of code points, cluster atomicity,
complete provenance and consistent cross-field suspension.
"""

from __future__ import annotations

import random
import unittest

from bidi_review import (
    IsolateSpan,
    ReviewStatus,
    render_visual,
    resolve_selection,
)

from _helpers import make


class TestRandomizedInvariants(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(20261201)

    def _random_document(self):
        n = self.rng.randint(2, 24)
        text = "".join(self.rng.choice("abcdefgh") for _ in range(n))

        # decide cluster boundaries first by a sequential coin flip
        cuts = [0]
        for i in range(1, n):
            if self.rng.random() < 0.5:
                cuts.append(i)
        boundaries = cuts + [n]

        levels = [0] * n
        fields = [""] * n
        for k in range(len(boundaries) - 1):
            s, e = boundaries[k], boundaries[k + 1]
            level = self.rng.randint(0, 3)
            field = self.rng.choice(["payee", "action", "note"])
            levels[s:e] = [level] * (e - s)
            fields[s:e] = [field] * (e - s)

        # build isolates strictly on cluster boundaries; each new isolate is
        # either a sibling after the previous one or nested inside the last
        isolates = []
        cursor = 0
        boundary_set = boundaries[:-1]
        while cursor < n - 1 and self.rng.random() < 0.65:
            remaining = [c for c in boundary_set if c > cursor]
            if not remaining:
                break
            start = cursor
            end_candidates = [c for c in boundaries if c > start]
            end = self.rng.choice(end_candidates)
            isolates.append(
                IsolateSpan(start, end, outer_level=self.rng.randint(0, 2))
            )
            # optionally nest one strictly smaller isolate inside this one
            inner_starts = [c for c in boundary_set if start < c < end]
            if inner_starts and self.rng.random() < 0.5:
                ns = self.rng.choice(inner_starts)
                ne = self.rng.choice([c for c in boundaries if ns < c <= end])
                isolates.append(
                    IsolateSpan(ns, ne, outer_level=self.rng.randint(0, 2))
                )
            cursor = end

        return make(text, levels, fields, cluster_starts=cuts, isolates=isolates)

    def test_visual_line_is_always_a_provenance_preserving_permutation(self):
        for _ in range(200):
            data = self._random_document()
            line = render_visual(data)

            # same multiset of code points
            self.assertEqual(sorted(line.visual_text), sorted(data.text))
            # every logical index appears exactly once and is traceable
            indices = [cell.logical_index for cell in line.cells]
            self.assertEqual(sorted(indices), list(range(len(data.text))))
            for cell in line.cells:
                self.assertEqual(cell.char, data.text[cell.logical_index])
                self.assertEqual(cell.field, data.fields[cell.logical_index])
                self.assertEqual(cell.level, data.levels[cell.logical_index])

    def test_clusters_never_break_apart_in_visual_order(self):
        for _ in range(200):
            data = self._random_document()
            line = render_visual(data)
            starts = list(data.cluster_starts) + [len(data.text)]
            for cid, cs in enumerate(starts[:-1]):
                member_positions = [
                    pos for pos, cell in enumerate(line.cells)
                    if cell.cluster_id == cid
                ]
                # all code points of the cluster occupy one contiguous slot
                self.assertEqual(
                    member_positions,
                    list(range(member_positions[0], member_positions[-1] + 1)),
                )
                # and map back to exactly the original cluster code points
                self.assertEqual(
                    sorted(cell.logical_index for cell in line.cells
                           if cell.cluster_id == cid),
                    list(range(cs, starts[cid + 1])),
                )

    def test_every_full_selection_status_matches_field_boundary_count(self):
        for _ in range(100):
            data = self._random_document()
            line = render_visual(data)
            result = resolve_selection(data, 0, len(line.cells))
            distinct_fields = {cell.field for cell in line.cells}
            if len(distinct_fields) > 1:
                self.assertEqual(
                    result.status, ReviewStatus.SUSPENDED_CROSS_FIELD
                )
                self.assertTrue(result.field_boundaries)
            else:
                self.assertEqual(result.status, ReviewStatus.OK)
                self.assertEqual(result.field_boundaries, ())

    def test_single_cluster_selections_are_never_suspended(self):
        for _ in range(100):
            data = self._random_document()
            line = render_visual(data)
            # pick the visual slot occupied by one random cluster
            cid = self.rng.randrange(len(data.cluster_starts))
            positions = [
                pos for pos, cell in enumerate(line.cells)
                if cell.cluster_id == cid
            ]
            result = resolve_selection(data, positions[0], positions[-1] + 1)
            # a cluster has one field by construction, so it cannot cross one
            self.assertEqual(result.status, ReviewStatus.OK)
            self.assertEqual(len(result.logical_ranges), 1)


if __name__ == "__main__":
    unittest.main()
