"""谱系构造与边界校验测试。"""

import unittest

from custody_state import CustodyLedger, InvalidLineageError, OperationError
from custody_state.model import BagNode, WitnessSlideNode


class TestLineage(unittest.TestCase):
    def test_three_layer_lineage_initial_state(self):
        ledger = CustodyLedger(
            [
                {"node_id": "outer", "parent_id": None},
                {"node_id": "inner", "parent_id": "outer"},
                {"node_id": "slide", "parent_id": "inner", "kind": "witness_slide"},
            ],
            ["alice"],
        )
        snap = ledger.snapshot()
        self.assertIsInstance(ledger._nodes["outer"], BagNode)
        self.assertIsInstance(ledger._nodes["slide"], WitnessSlideNode)
        self.assertTrue(snap["nodes"]["outer"]["sealed"])
        self.assertEqual(snap["nodes"]["outer"]["current_seal"], "init:outer")
        self.assertEqual(snap["nodes"]["outer"]["depth"], 0)
        self.assertEqual(snap["nodes"]["inner"]["depth"], 1)
        self.assertEqual(snap["nodes"]["slide"]["depth"], 2)
        self.assertTrue(snap["nodes"]["slide"]["in_place"])
        # 见证片没有可打开矩阵条目，袋层才有。
        self.assertIn("outer", snap["openable"])
        self.assertNotIn("slide", snap["openable"])

    def test_empty_lineage_rejected(self):
        with self.assertRaises(InvalidLineageError):
            CustodyLedger([])

    def test_duplicate_node_rejected(self):
        with self.assertRaises(InvalidLineageError):
            CustodyLedger([
                {"node_id": "a", "parent_id": None},
                {"node_id": "a", "parent_id": "a"},
            ])

    def test_missing_parent_rejected(self):
        with self.assertRaises(InvalidLineageError):
            CustodyLedger([
                {"node_id": "a", "parent_id": None},
                {"node_id": "b", "parent_id": "ghost"},
            ])

    def test_multiple_roots_rejected(self):
        with self.assertRaises(InvalidLineageError):
            CustodyLedger([
                {"node_id": "a", "parent_id": None},
                {"node_id": "b", "parent_id": None},
            ])

    def test_cycle_rejected(self):
        # a -> b -> a 的环，且无根。
        with self.assertRaises(InvalidLineageError):
            CustodyLedger([
                {"node_id": "a", "parent_id": "b"},
                {"node_id": "b", "parent_id": "a"},
            ])

    def test_slide_cannot_be_root(self):
        with self.assertRaises(InvalidLineageError):
            CustodyLedger([
                {"node_id": "slide", "parent_id": None, "kind": "witness_slide"},
            ])

    def test_slide_cannot_have_children(self):
        with self.assertRaises(InvalidLineageError):
            CustodyLedger([
                {"node_id": "outer", "parent_id": None},
                {"node_id": "slide", "parent_id": "outer", "kind": "witness_slide"},
                {"node_id": "inner", "parent_id": "slide"},
            ])

    def test_unknown_node_kind_rejected(self):
        with self.assertRaises(InvalidLineageError):
            CustodyLedger([{"node_id": "a", "parent_id": None, "kind": "box"}])

    def test_grant_validation(self):
        ledger = CustodyLedger([{"node_id": "a", "parent_id": None}], ["alice"])
        with self.assertRaises(OperationError):
            ledger.grant("g1", "stranger", "a", 1)
        with self.assertRaises(OperationError):
            ledger.grant("g2", "alice", "a", 0)
        with self.assertRaises(OperationError):
            ledger.grant("g3", "alice", "a", True)  # type: ignore[arg-type]
        with self.assertRaises(OperationError):
            ledger.grant("g4", "alice", "missing", 1)
        ledger.grant("g5", "alice", "a", 1)
        with self.assertRaises(OperationError):
            ledger.grant("g5", "alice", "a", 1)

    def test_from_spec_constructor(self):
        ledger = CustodyLedger.from_spec({
            "lineage": [{"node_id": "a", "parent_id": None}],
            "persons": ["alice"],
            "grants": [{"grant_id": "g1", "subject": "alice", "node_id": "a", "limit": 2}],
        })
        self.assertEqual(ledger.snapshot()["grants"]["g1"]["remaining"], 2)


if __name__ == "__main__":
    unittest.main()
