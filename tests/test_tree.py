import unittest

from fusion import ClassNode, ClassTree


def sample_tree():
    return ClassTree(
        version="v1",
        nodes=[
            ClassNode("root", "root"),
            ClassNode("animal", "animal", parent="root"),
            ClassNode("cat", "cat", parent="animal"),
            ClassNode("dog", "dog", parent="animal"),
            ClassNode("vehicle", "vehicle", parent="root"),
        ],
    )


class ClassTreeTest(unittest.TestCase):
    def test_leaves_sorted_and_complete(self):
        tree = sample_tree()
        self.assertEqual(tree.leaves, ("cat", "dog", "vehicle"))
        self.assertEqual(tree.version, "v1")
        self.assertEqual(tree.root, "root")

    def test_subtree_leaves(self):
        tree = sample_tree()
        self.assertEqual(tree.subtree_leaves("animal"), ("cat", "dog"))
        self.assertEqual(tree.subtree_leaves("root"), ("cat", "dog", "vehicle"))
        self.assertEqual(tree.subtree_leaves("cat"), ("cat",))

    def test_leaf_index_and_membership(self):
        tree = sample_tree()
        self.assertEqual(tree.leaf_index("dog"), 1)
        self.assertIn("animal", tree)
        self.assertNotIn("ghost", tree)
        self.assertTrue(tree.is_leaf("cat"))
        self.assertFalse(tree.is_leaf("animal"))
        self.assertEqual(tree.name_of("animal"), "animal")

    def test_unknown_node_raises(self):
        tree = sample_tree()
        with self.assertRaises(KeyError):
            tree.subtree_leaves("ghost")

    def test_rejects_duplicate_ids(self):
        with self.assertRaises(ValueError):
            ClassTree("v", [ClassNode("a", "x"), ClassNode("a", "y")])

    def test_rejects_multiple_roots(self):
        with self.assertRaises(ValueError):
            ClassTree("v", [ClassNode("a", "x"), ClassNode("b", "y")])

    def test_rejects_unknown_parent(self):
        with self.assertRaises(ValueError):
            ClassTree("v", [ClassNode("a", "x"), ClassNode("b", "y", parent="zz")])

    def test_rejects_cycle(self):
        with self.assertRaises(ValueError):
            ClassTree(
                "v",
                [
                    ClassNode("a", "x", parent="b"),
                    ClassNode("b", "y", parent="a"),
                    ClassNode("r", "root"),
                ],
            )

    def test_rejects_empty_version_and_empty_tree(self):
        with self.assertRaises(ValueError):
            ClassTree("", [ClassNode("a", "x")])
        with self.assertRaises(ValueError):
            ClassTree("v", [])

    def test_single_node_tree(self):
        tree = ClassTree("v", [ClassNode("only", "only")])
        self.assertEqual(tree.leaves, ("only",))
        self.assertEqual(tree.subtree_leaves("only"), ("only",))


if __name__ == "__main__":
    unittest.main()
