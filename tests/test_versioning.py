import unittest

from fusion import (
    ClassNode,
    ClassTree,
    FusionEngine,
    FusionRequest,
    ModelObservation,
    ModelSpec,
)


def build_two_version_engine():
    """v1 and v2 reuse the same node ids with *different meanings*.

    v1: root -> {n1: "cat", n2: "dog"}
    v2: root -> {n1: "dog", n2: "puppy", n3: "cat"}   (ids n1/n2 reused!)
    """
    engine = FusionEngine()
    engine.register_tree(
        ClassTree(
            "v1",
            [
                ClassNode("root", "root"),
                ClassNode("n1", "cat", parent="root"),
                ClassNode("n2", "dog", parent="root"),
            ],
        )
    )
    engine.register_model(
        ModelSpec("m", "v1", 1.0, {"a": "n1", "b": "n2"})
    )
    return engine


def add_v2(engine):
    engine.register_tree(
        ClassTree(
            "v2",
            [
                ClassNode("root", "root"),
                ClassNode("n1", "dog", parent="root"),
                ClassNode("n2", "puppy", parent="root"),
                ClassNode("n3", "cat", parent="root"),
            ],
        )
    )
    engine.register_model(
        ModelSpec("m", "v2", 1.0, {"a": "n1", "b": "n2", "c": "n3"})
    )


class VersionPinningTest(unittest.TestCase):
    def test_late_old_request_uses_old_tree(self):
        engine = build_two_version_engine()
        old_req = FusionRequest(
            "old-1", "v1", (ModelObservation("m", {"a": 0.4, "b": 0.6}),)
        )
        before = engine.fuse(old_req)

        add_v2(engine)  # version change happens here

        # The old request arrives (again) after the version change.
        after = engine.fuse(old_req)
        self.assertEqual(after.leaf_ids, ("n1", "n2"))
        self.assertEqual(after.version, "v1")
        self.assertEqual(dict(after.distribution), dict(before.distribution))
        self.assertAlmostEqual(after.distribution["n1"], 0.4, places=7)
        self.assertAlmostEqual(after.distribution["n2"], 0.6, places=7)

    def test_interleaved_batch_versions(self):
        engine = build_two_version_engine()
        add_v2(engine)
        reqs = [
            FusionRequest(
                "new-1", "v2", (ModelObservation("m", {"a": 0.1, "b": 0.2, "c": 0.7}),)
            ),
            # Old request arrives late, in the middle of the batch.
            FusionRequest("old-1", "v1", (ModelObservation("m", {"a": 0.4, "b": 0.6}),)),
            FusionRequest(
                "new-2", "v2", (ModelObservation("m", {"a": 0.8, "b": 0.1, "c": 0.1}),)
            ),
        ]
        results = engine.fuse_batch(reqs)
        self.assertEqual(set(results), {"new-1", "old-1", "new-2"})

        old = results["old-1"]
        self.assertEqual(old.version, "v1")
        self.assertEqual(old.leaf_ids, ("n1", "n2"))  # no "n3" leaks in
        self.assertAlmostEqual(old.distribution["n1"], 0.4, places=7)
        self.assertAlmostEqual(old.distribution["n2"], 0.6, places=7)

        new1 = results["new-1"]
        self.assertEqual(new1.leaf_ids, ("n1", "n2", "n3"))
        self.assertAlmostEqual(new1.distribution["n1"], 0.1, places=7)
        self.assertAlmostEqual(new1.distribution["n2"], 0.2, places=7)
        self.assertAlmostEqual(new1.distribution["n3"], 0.7, places=7)

        new2 = results["new-2"]
        self.assertAlmostEqual(new2.distribution["n1"], 0.8, places=7)

    def test_same_id_different_semantics_not_confused(self):
        # Node id "n1" means "cat" in v1 and "dog" in v2.  The engine must
        # resolve ids strictly inside the request's own version.
        engine = build_two_version_engine()
        add_v2(engine)
        v1_tree_names = {"n1": "cat", "n2": "dog"}
        res_v1 = engine.fuse(
            FusionRequest("r-v1", "v1", (ModelObservation("m", {"a": 1.0, "b": 0.0}),))
        )
        res_v2 = engine.fuse(
            FusionRequest(
                "r-v2", "v2", (ModelObservation("m", {"a": 1.0, "b": 0.0, "c": 0.0}),)
            )
        )
        # Same output label "a" -> same node id "n1", but the fused result is
        # expressed on each version's own leaf set.
        self.assertAlmostEqual(res_v1.distribution["n1"], 1.0, places=7)
        self.assertEqual(v1_tree_names["n1"], "cat")
        self.assertAlmostEqual(res_v2.distribution["n1"], 1.0, places=7)
        self.assertNotIn("n3", res_v1.leaf_ids)
        self.assertIn("n3", res_v2.leaf_ids)

    def test_duplicate_request_id_in_batch_rejected(self):
        engine = build_two_version_engine()
        req = FusionRequest("dup", "v1", (ModelObservation("m", {"a": 0.5, "b": 0.5}),))
        with self.assertRaises(ValueError):
            engine.fuse_batch([req, req])


if __name__ == "__main__":
    unittest.main()
