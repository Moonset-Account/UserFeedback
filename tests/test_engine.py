import unittest

from fusion import (
    ClassNode,
    ClassTree,
    DuplicateRegistrationError,
    FusionEngine,
    FusionError,
    FusionRequest,
    ModelObservation,
    ModelSpec,
    UnknownModelError,
    UnknownOutputLabelError,
    UnknownVersionError,
)

V1 = "v1"


def build_engine():
    """Tree: root -> {animal -> {cat, dog}, vehicle}; one leaf-level model
    (weight 2) and one parent-level model (weight 1)."""
    engine = FusionEngine()
    engine.register_tree(
        ClassTree(
            V1,
            [
                ClassNode("root", "root"),
                ClassNode("animal", "animal", parent="root"),
                ClassNode("cat", "cat", parent="animal"),
                ClassNode("dog", "dog", parent="animal"),
                ClassNode("vehicle", "vehicle", parent="root"),
            ],
        )
    )
    engine.register_model(
        ModelSpec(
            model_id="detector",
            version=V1,
            weight=2.0,
            output_map={"0": "cat", "1": "dog", "2": "vehicle"},
        )
    )
    engine.register_model(
        ModelSpec(
            model_id="coarse",
            version=V1,
            weight=1.0,
            output_map={"a": "animal", "v": "vehicle"},
        )
    )
    return engine


class FusionEngineTest(unittest.TestCase):
    def test_mixed_granularity_fusion(self):
        engine = build_engine()
        req = FusionRequest(
            request_id="r1",
            version=V1,
            observations=(
                ModelObservation("detector", {"0": 0.6, "1": 0.1, "2": 0.3}),
                ModelObservation("coarse", {"a": 0.9, "v": 0.1}),
            ),
        )
        res = engine.fuse(req)
        self.assertEqual(res.request_id, "r1")
        self.assertEqual(res.version, V1)
        self.assertEqual(res.leaf_ids, ("cat", "dog", "vehicle"))
        # Hand-derived optimum (KKT on sum=1): cat 0.64, dog 0.14, vehicle 0.22.
        self.assertAlmostEqual(res.distribution["cat"], 0.64, places=7)
        self.assertAlmostEqual(res.distribution["dog"], 0.14, places=7)
        self.assertAlmostEqual(res.distribution["vehicle"], 0.22, places=7)
        self.assertTrue(res.unique)
        for lid in res.leaf_ids:
            r = res.ranges[lid]
            self.assertAlmostEqual(r.low, res.distribution[lid], places=6)
            self.assertAlmostEqual(r.high, res.distribution[lid], places=6)

    def test_distribution_is_normalized_and_non_negative(self):
        engine = build_engine()
        req = FusionRequest(
            request_id="r2",
            version=V1,
            observations=(
                ModelObservation("detector", {"0": 0.9, "1": 0.05, "2": 0.05}),
            ),
        )
        res = engine.fuse(req)
        total = sum(res.distribution.values())
        self.assertAlmostEqual(total, 1.0, places=9)
        self.assertTrue(all(v >= 0.0 for v in res.distribution.values()))

    def test_class_order_difference_between_models(self):
        # Two models emitting the same classes in different output orders.
        engine = FusionEngine()
        engine.register_tree(
            ClassTree(
                V1,
                [
                    ClassNode("root", "root"),
                    ClassNode("x", "x", parent="root"),
                    ClassNode("y", "y", parent="root"),
                    ClassNode("z", "z", parent="root"),
                ],
            )
        )
        engine.register_model(
            ModelSpec("mA", V1, 1.0, {"0": "x", "1": "y", "2": "z"})
        )
        engine.register_model(
            ModelSpec("mB", V1, 1.0, {"0": "z", "1": "x", "2": "y"})
        )
        req = FusionRequest(
            request_id="r3",
            version=V1,
            observations=(
                ModelObservation("mA", {"0": 0.2, "1": 0.5, "2": 0.3}),
                ModelObservation("mB", {"0": 0.4, "1": 0.1, "2": 0.5}),
            ),
        )
        res = engine.fuse(req)
        # x: (0.2+0.1)/2, y: (0.5+0.5)/2, z: (0.3+0.4)/2
        self.assertAlmostEqual(res.distribution["x"], 0.15, places=7)
        self.assertAlmostEqual(res.distribution["y"], 0.50, places=7)
        self.assertAlmostEqual(res.distribution["z"], 0.35, places=7)
        self.assertTrue(res.unique)

    def test_partial_report_is_not_treated_as_zero(self):
        engine = build_engine()
        # detector reports only cat; dog/vehicle of detector are missing data.
        req = FusionRequest(
            request_id="r4",
            version=V1,
            observations=(ModelObservation("detector", {"0": 0.5}),),
        )
        res = engine.fuse(req)
        self.assertFalse(res.unique)
        self.assertAlmostEqual(res.distribution["cat"], 0.5, places=7)
        self.assertAlmostEqual(res.ranges["cat"].low, 0.5, places=6)
        self.assertAlmostEqual(res.ranges["cat"].high, 0.5, places=6)
        # dog and vehicle may each absorb all of the remaining 0.5.
        self.assertAlmostEqual(res.ranges["dog"].low, 0.0, places=6)
        self.assertAlmostEqual(res.ranges["dog"].high, 0.5, places=6)
        self.assertAlmostEqual(res.ranges["vehicle"].low, 0.0, places=6)
        self.assertAlmostEqual(res.ranges["vehicle"].high, 0.5, places=6)

    def test_parent_only_observation_gives_non_unique_ranges(self):
        engine = build_engine()
        req = FusionRequest(
            request_id="r5",
            version=V1,
            observations=(ModelObservation("coarse", {"a": 0.6, "v": 0.4}),),
        )
        res = engine.fuse(req)
        self.assertFalse(res.unique)
        self.assertAlmostEqual(
            res.distribution["cat"] + res.distribution["dog"], 0.6, places=7
        )
        self.assertAlmostEqual(res.ranges["cat"].low, 0.0, places=6)
        self.assertAlmostEqual(res.ranges["cat"].high, 0.6, places=6)
        self.assertAlmostEqual(res.ranges["vehicle"].low, 0.4, places=6)
        self.assertAlmostEqual(res.ranges["vehicle"].high, 0.4, places=6)


class RegistrationErrorTest(unittest.TestCase):
    def test_duplicate_tree_version(self):
        engine = build_engine()
        with self.assertRaises(DuplicateRegistrationError):
            engine.register_tree(ClassTree(V1, [ClassNode("r", "r")]))

    def test_model_for_unknown_version(self):
        engine = build_engine()
        with self.assertRaises(UnknownVersionError):
            engine.register_model(ModelSpec("m", "vX", 1.0, {"0": "cat"}))

    def test_model_with_unknown_node(self):
        engine = build_engine()
        with self.assertRaises(FusionError):
            engine.register_model(ModelSpec("m", V1, 1.0, {"0": "ghost"}))

    def test_model_with_non_positive_weight(self):
        engine = build_engine()
        with self.assertRaises(ValueError):
            engine.register_model(ModelSpec("m", V1, 0.0, {"0": "cat"}))

    def test_duplicate_model_registration(self):
        engine = build_engine()
        with self.assertRaises(DuplicateRegistrationError):
            engine.register_model(
                ModelSpec("detector", V1, 1.0, {"0": "cat"})
            )


class RequestErrorTest(unittest.TestCase):
    def test_unknown_version(self):
        engine = build_engine()
        req = FusionRequest("q", "vX", (ModelObservation("detector", {"0": 1.0}),))
        with self.assertRaises(UnknownVersionError):
            engine.fuse(req)

    def test_unknown_model(self):
        engine = build_engine()
        req = FusionRequest("q", V1, (ModelObservation("ghost", {"0": 1.0}),))
        with self.assertRaises(UnknownModelError):
            engine.fuse(req)

    def test_unknown_output_label(self):
        engine = build_engine()
        req = FusionRequest("q", V1, (ModelObservation("detector", {"9": 1.0}),))
        with self.assertRaises(UnknownOutputLabelError):
            engine.fuse(req)

    def test_probability_out_of_range(self):
        engine = build_engine()
        for bad in (-0.1, 1.1):
            req = FusionRequest(
                "q", V1, (ModelObservation("detector", {"0": bad}),)
            )
            with self.assertRaises(ValueError):
                engine.fuse(req)


if __name__ == "__main__":
    unittest.main()
