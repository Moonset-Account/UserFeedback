"""Tests for hierarchy parsing and walk-distance derivation."""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from grid_privacy import (  # noqa: E402
    InputError,
    build_dataset,
    published_cell_distance,
)


def base_hierarchy():
    return {
        "nodes": [
            {"id": "R", "parent": None},
            {"id": "A", "parent": "R"},
            {"id": "B", "parent": "R"},
            {"id": "a1", "parent": "A"},
            {"id": "a2", "parent": "A"},
            {"id": "b1", "parent": "B"},
            {"id": "b2", "parent": "B"},
        ]
    }


class HierarchyTests(unittest.TestCase):
    def test_default_levels_are_depths(self):
        ds = build_dataset(
            {
                "hierarchy": base_hierarchy(),
                "walk_edges": [{"u": "a1", "v": "a2", "w": 1}],
                "trajectories": [
                    {"trip_id": "t", "participant": "p", "cells": ["a1", "a2"]}
                ],
            }
        )
        h = ds.hierarchy
        self.assertEqual(h.root, "R")
        self.assertEqual(h.nodes["R"].level, 0)
        self.assertEqual(h.nodes["A"].level, 1)
        self.assertEqual(h.nodes["a1"].level, 2)
        # Mapping a1 -> A drops one layer; a1 -> R drops two.
        self.assertEqual(h.dropped_levels("a1", "A"), 1)
        self.assertEqual(h.dropped_levels("a1", "R"), 2)
        self.assertEqual(h.chain("a1"), ("a1", "A", "R"))
        self.assertEqual(h.leaf_set("A"), frozenset({"a1", "a2"}))
        self.assertEqual(h.leaf_set("R"), frozenset({"a1", "a2", "b1", "b2"}))

    def test_explicit_levels_used_for_cost(self):
        hier = {
            "nodes": [
                {"id": "R", "parent": None, "level": 0},
                {"id": "A", "parent": "R", "level": 2},
                {"id": "a1", "parent": "A", "level": 5},
            ]
        }
        ds = build_dataset(
            {
                "hierarchy": hier,
                "walk_edges": [{"u": "a1", "v": "a1", "w": 0}],
                "trajectories": [
                    {"trip_id": "t", "participant": "p", "cells": ["a1"]}
                ],
            }
        )
        self.assertEqual(ds.hierarchy.dropped_levels("a1", "A"), 3)
        self.assertEqual(ds.hierarchy.dropped_levels("a1", "R"), 5)

    def test_bad_hierarchy_rejected(self):
        with self.assertRaises(InputError):
            build_dataset(
                {
                    "hierarchy": {"nodes": [{"id": "a", "parent": "ghost"}]},
                    "walk_edges": [],
                    "trajectories": [
                        {"trip_id": "t", "participant": "p", "cells": ["a"]}
                    ],
                }
            )
        with self.assertRaises(InputError):
            build_dataset(
                {
                    "hierarchy": {"nodes": [
                        {"id": "a", "parent": None, "level": 1},
                        {"id": "b", "parent": "a", "level": 1},
                    ]},
                    "walk_edges": [],
                    "trajectories": [
                        {"trip_id": "t", "participant": "p", "cells": ["b"]}
                    ],
                }
            )

    def test_trajectory_cell_must_exist(self):
        with self.assertRaises(InputError):
            build_dataset(
                {
                    "hierarchy": base_hierarchy(),
                    "walk_edges": [{"u": "a1", "v": "a2", "w": 1}],
                    "trajectories": [
                        {"trip_id": "t", "participant": "p", "cells": ["a1", "zzz"]}
                    ],
                }
            )


class DistanceTests(unittest.TestCase):
    def test_graph_shortest_paths(self):
        ds = build_dataset(
            {
                "hierarchy": base_hierarchy(),
                # Path a1-a2-b1-b2 with a shortcut a2-b2.
                "walk_edges": [
                    {"u": "a1", "v": "a2", "w": 1.0},
                    {"u": "a2", "v": "b1", "w": 1.0},
                    {"u": "b1", "v": "b2", "w": 1.0},
                    {"u": "a2", "v": "b2", "w": 0.5},
                ],
                "trajectories": [
                    {"trip_id": "t", "participant": "p", "cells": ["a1", "a2"]}
                ],
            }
        )
        d = ds.distances
        self.assertAlmostEqual(d.dist("a1", "a2"), 1.0)
        self.assertAlmostEqual(d.dist("a1", "b1"), 2.0)
        # Shortest a1 -> b2 is a1-a2-b2 = 1.5, not the long path 3.
        self.assertAlmostEqual(d.dist("a1", "b2"), 1.5)
        self.assertEqual(d.dist("a1", "a1"), 0.0)

    def test_matrix_table_accepted(self):
        ds = build_dataset(
            {
                "hierarchy": {"nodes": [
                    {"id": "o", "parent": None},
                    {"id": "c1", "parent": "o"},
                    {"id": "c2", "parent": "o"},
                ]},
                "original_distances": {
                    "cell_order": ["c1", "c2"],
                    "matrix": [[0, 7.5], [7.5, 0]],
                },
                "trajectories": [
                    {"trip_id": "t", "participant": "p", "cells": ["c1", "c2"]}
                ],
            }
        )
        self.assertAlmostEqual(ds.distances.dist("c1", "c2"), 7.5)

    def test_published_cell_distance_is_min_leaf_shortest(self):
        ds = build_dataset(
            {
                "hierarchy": base_hierarchy(),
                "walk_edges": [
                    {"u": "a1", "v": "a2", "w": 1},
                    {"u": "a2", "v": "b1", "w": 1},
                    {"u": "b1", "v": "b2", "w": 1},
                ],
                "trajectories": [
                    {"trip_id": "t", "participant": "p", "cells": ["a1", "b2"]}
                ],
            }
        )
        # A = {a1,a2}, B = {b1,b2}; closest leaf pair is a2-b1 = 1.
        self.assertAlmostEqual(published_cell_distance(ds, "A", "B"), 1.0)
        # A coarse cell containing the query cell reaches itself at zero.
        self.assertEqual(published_cell_distance(ds, "A", "A"), 0.0)
        # Root overlaps every region -> distance 0 under the region-min rule.
        self.assertEqual(published_cell_distance(ds, "R", "A"), 0.0)
        # Identity published cells are original points.
        self.assertAlmostEqual(published_cell_distance(ds, "a1", "b2"), 3.0)

    def test_published_distance_override(self):
        ds = build_dataset(
            {
                "hierarchy": base_hierarchy(),
                "walk_edges": [{"u": "a1", "v": "a2", "w": 1}],
                "published_distances": [{"a": "A", "b": "B", "d": 42.0}],
                "trajectories": [
                    {"trip_id": "t", "participant": "p", "cells": ["a1", "a2"]}
                ],
            }
        )
        self.assertAlmostEqual(published_cell_distance(ds, "B", "A"), 42.0)

    def test_disconnected_graph_is_infinite(self):
        ds = build_dataset(
            {
                "hierarchy": base_hierarchy(),
                "walk_edges": [{"u": "a1", "v": "a2", "w": 1}],
                "trajectories": [
                    {"trip_id": "t", "participant": "p", "cells": ["a1", "a2"]}
                ],
            }
        )
        self.assertFalse(math.isfinite(ds.distances.dist("a1", "b1")))


if __name__ == "__main__":
    unittest.main()
