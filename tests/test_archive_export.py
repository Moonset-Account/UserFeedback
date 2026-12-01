import json
import tempfile
import unittest
from pathlib import Path

from replay_export import (
    ByteCostTable,
    MODE_DELTA,
    archive_from_json,
    archive_to_json,
    build_archive,
    build_plan,
    compile_publication,
    decode_archive,
    export_publication,
    topological_version_ids,
    verify_archive,
)
from replay_export.costs import DEFAULT_PRICES
from replay_export.scenarios import permission_branch_tree, twelve_version_chain


class ArchiveRoundTripTests(unittest.TestCase):
    def test_json_archive_round_trips_and_verifies_branch_by_branch(self):
        tree, policy = permission_branch_tree()
        result = export_publication(tree, policy)

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "permission-replay.json"
            returned_path = result.write_json(path)
            self.assertEqual(returned_path, path)
            text = path.read_text(encoding="utf-8")

        reloaded = archive_from_json(text)
        report = verify_archive(reloaded, result.compiled)
        self.assertTrue(report.ok, report.failures)
        self.assertEqual(report.paths_checked, len(tree.all_paths()))

        # The optimization report embedded in the archive agrees with the plan.
        self.assertEqual(
            reloaded["optimization"]["minimum_bytes"], result.plan.total_bytes
        )

    def test_source_id_encoding_is_supported_and_still_redacts(self):
        tree, policy = permission_branch_tree()
        compiled = compile_publication(tree, policy)
        costs = ByteCostTable()
        nonroot = topological_version_ids(tree)[1:]
        modes = {version_id: MODE_DELTA for version_id in nonroot}
        plan = build_plan(
            compiled,
            costs,
            modes,
            renumber=False,
            merge_adjacent=True,
        )
        archive = build_archive(plan, compiled, cost_prices=costs.prices)
        decoded = decode_archive(archive)
        report = verify_archive(archive, compiled, decoded)

        self.assertTrue(report.ok, report.failures)
        self.assertTrue(report.privacy_ok, report.privacy_failures)
        self.assertEqual(archive["id_scheme"], "source")
        text = archive_to_json(archive)
        self.assertIn("a-base", text)
        self.assertIn("a-cover", text)
        self.assertNotIn("b-revoked", text)

    def test_cheap_keyframe_plan_renders_and_decodes(self):
        tree = twelve_version_chain()
        costs = ByteCostTable(
            {
                **DEFAULT_PRICES,
                "operation_record": 100,
                "keyframe_header": 1,
                "keyframe_layer": 1,
            }
        )
        result = export_publication(tree, costs=costs)
        self.assertTrue(result.verification.ok, result.verification.failures)
        self.assertTrue(all(mode == "keyframe" for mode in result.plan.modes.values()))
        self.assertEqual(len(result.archive["keyframes"]), 11)
        self.assertEqual(len(result.archive["operations"]), 0)

    def test_archive_is_json_serializable_without_external_dependencies(self):
        tree, policy = permission_branch_tree()
        result = export_publication(tree, policy)
        serialized = json.dumps(result.archive, ensure_ascii=False)
        self.assertIn("whiteboard-replay-export/1", serialized)


if __name__ == "__main__":
    unittest.main()
