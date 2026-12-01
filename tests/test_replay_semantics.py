import unittest

from replay_export import (
    BranchPlayer,
    PublicationPolicy,
    apply_public_step,
    compile_publication,
    export_publication,
    replay_tree,
)
from replay_export.scenarios import permission_branch_tree, same_picture_branch_tree


class EraserHitResolutionTests(unittest.TestCase):
    def test_eraser_hits_are_resolved_from_current_occupancy(self):
        tree, policy = permission_branch_tree()
        replay = replay_tree(tree)

        main_hit = replay.erase_hits["v4"]
        self.assertEqual(
            main_hit.hit_stroke_ids,
            ("a-base", "b-revoked", "a-cover"),
        )
        self.assertEqual(main_hit.hits_by_cell[0], ((1, 1), ("a-base", "b-revoked", "a-cover")))
        self.assertEqual(main_hit.hits_by_cell[1], ((2, 1), ("b-revoked", "a-cover")))

        branch_hit = replay.erase_hits["v5"]
        self.assertEqual(branch_hit.hit_stroke_ids, ("a-base",))
        self.assertEqual(branch_hit.hits_by_cell[0], ((1, 1), ("a-base",)))

    def test_permission_projection_uses_source_binding(self):
        tree, policy = permission_branch_tree()
        compiled = compile_publication(tree, policy)

        self.assertEqual(compiled.allowed_ids, ("a-base", "a-cover"))
        self.assertNotIn("b-revoked", compiled.public_states["v2"].masks)
        self.assertNotIn("b-revoked", compiled.public_states["v3"].masks)

        self.assertEqual(
            compiled.matrices["v2"].visual_key(),
            ((0, 1, "#1f77b4"), (1, 1, "#1f77b4")),
        )
        self.assertEqual(
            compiled.matrices["v3"].visual_key(),
            (
                (0, 1, "#1f77b4"),
                (1, 1, "#2ca02c"),
                (2, 1, "#2ca02c"),
            ),
        )
        self.assertEqual(
            compiled.matrices["v4"].visual_key(),
            ((0, 1, "#1f77b4"),),
        )

        erase_step = compiled.public_steps["v4"]
        self.assertEqual(
            [target.stroke_id for target in erase_step.targets],
            ["a-base", "a-cover"],
        )
        self.assertEqual(erase_step.targets[0].cells, ((1, 1),))
        self.assertEqual(erase_step.targets[1].cells, ((1, 1), (2, 1)))

    def test_compiled_public_steps_replay_to_same_states(self):
        tree, policy = permission_branch_tree()
        compiled = compile_publication(tree, policy)
        state = compiled.public_states["v0"]

        for version_id in tree.path_to("v4")[1:]:
            state = apply_public_step(state, compiled.public_steps[version_id])

        def nonempty_masks(current):
            return {sid: set(cells) for sid, cells in current.masks.items() if cells}

        self.assertEqual(nonempty_masks(state), nonempty_masks(compiled.public_states["v4"]))


class BranchNavigationAndHistoryTests(unittest.TestCase):
    def test_public_cover_remains_undoable_above_revoked_stroke(self):
        tree, policy = permission_branch_tree()
        result = export_publication(tree, policy)

        self.assertTrue(result.verification.ok, result.verification.failures)
        self.assertTrue(result.verification.privacy_ok)
        self.assertNotIn("b-revoked", result.json_text)

        player = BranchPlayer.for_path(result.decoded, tree.path_to("v3"))
        player.seek_version("v3")
        self.assertEqual(
            player.matrix.visual_key(),
            (
                (0, 1, "#1f77b4"),
                (1, 1, "#2ca02c"),
                (2, 1, "#2ca02c"),
            ),
        )

        self.assertTrue(player.previous())
        self.assertEqual(player.version_id, "v2")
        # Undoing the permitted upper cover returns the permitted base layer;
        # the revoked lower stroke is neither decoded nor required.
        self.assertEqual(
            player.matrix.visual_key(),
            ((0, 1, "#1f77b4"), (1, 1, "#1f77b4")),
        )

        self.assertTrue(player.next())
        self.assertEqual(player.version_id, "v3")
        self.assertEqual(
            player.matrix.visual_key(),
            ((0, 1, "#1f77b4"), (1, 1, "#2ca02c"), (2, 1, "#2ca02c")),
        )

    def test_same_tip_picture_keeps_branch_specific_undo_layers(self):
        tree = same_picture_branch_tree()
        result = export_publication(tree)
        self.assertTrue(result.verification.ok, result.verification.failures)

        left_tip = result.decoded.matrices["left-tip"].visual_key()
        right_tip = result.decoded.matrices["right-tip"].visual_key()
        expected_tip = ((2, 0, "#000000"),)
        self.assertEqual(left_tip, expected_tip)
        self.assertEqual(right_tip, expected_tip)

        left_player = BranchPlayer.for_path(result.decoded, tree.path_to("left-tip"))
        left_player.seek_version("left-tip")
        self.assertTrue(left_player.previous())
        self.assertEqual(left_player.version_id, "left-lower")
        left_masks = [set(mask) for mask in left_player.state.masks.values() if mask]
        self.assertIn({(0, 0), (1, 0)}, left_masks)
        self.assertEqual(
            left_player.matrix.visual_key(),
            (
                (0, 0, "#1f77b4"),
                (1, 0, "#1f77b4"),
                (2, 0, "#000000"),
            ),
        )

        right_player = BranchPlayer.for_path(result.decoded, tree.path_to("right-tip"))
        right_player.seek_version("right-tip")
        self.assertTrue(right_player.previous())
        self.assertEqual(right_player.version_id, "right-lower")
        right_masks = [set(mask) for mask in right_player.state.masks.values() if mask]
        self.assertIn({(4, 0), (5, 0)}, right_masks)
        self.assertEqual(
            right_player.matrix.visual_key(),
            (
                (2, 0, "#000000"),
                (4, 0, "#ff7f0e"),
                (5, 0, "#ff7f0e"),
            ),
        )

        self.assertEqual(result.verification.paths_checked, len(tree.all_paths()))
        self.assertEqual(result.verification.stops_checked, 17)


if __name__ == "__main__":
    unittest.main()
