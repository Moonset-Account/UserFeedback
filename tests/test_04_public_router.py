"""Tests for the published-graph router and safe route plans."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import routepublish as rp  # noqa: E402


class PublicRouterTests(unittest.TestCase):
    def setUp(self):
        self.net = rp.synthetic.build_ticket_network()
        self.conns, _ = rp.build_connections(self.net)
        self.pm = rp.PublishedMap(self.net, self.conns)

    def test_times_match_hand_computed(self):
        vip = self.pm.shortest_times("VIP", "PA")
        self.assertEqual(vip["PB"], 5)
        self.assertEqual(vip["PC"], 7)  # 5 + transfer 1 + ride 1
        std = self.pm.shortest_times("STD", "PA")
        self.assertEqual(std["PC"], 20)
        self.assertIsNone(self.pm.shortest_times("STD", "PB")["PC"])

    def test_source_must_be_public(self):
        with self.assertRaises(KeyError):
            self.pm.shortest_times("VIP", "IX")

    def test_plan_structure_and_total(self):
        plan = self.pm.plan("VIP", "PA", "PC")
        self.assertIsNotNone(plan)
        self.assertEqual(plan.total_minutes, 7)
        self.assertEqual(len(plan.legs), 2)
        by_key = {
            (c.from_stop, c.to_stop, c.first_line, c.last_line): c
            for c in self.conns
        }
        first_conn = by_key[("PA", "PB", "L1", "L1")]
        second_conn = by_key[("PB", "PC", "L2", "L2")]
        first, second = plan.legs
        self.assertEqual(first.connection_id, first_conn.id)  # PA->PB L1
        self.assertEqual(first.transfer_minutes, 0)  # fresh start
        self.assertEqual(second.connection_id, second_conn.id)  # PB->PC L2
        self.assertEqual(second.transfer_minutes, 1)
        self.assertEqual(second.transfer_from_line, "L1")
        # The plan chooses the transfer path (7), not the 20-minute direct L3.
        self.assertEqual([l.first_line for l in plan.legs], ["L1", "L2"])

    def test_plan_unreachable_returns_none(self):
        self.assertIsNone(self.pm.plan("STD", "PB", "PC"))

    def test_plan_description_uses_public_names_and_opaque_ids(self):
        net = rp.synthetic.build_internal_transfer_network()
        conns, _ = rp.build_connections(net)
        pm = rp.PublishedMap(net, conns)
        plan = pm.plan("STD", "P_A", "P_B")
        text = plan.description
        self.assertIn("东门", text)
        self.assertIn("西门", text)
        self.assertIn("PC0001", text)
        # Multi-line folded connection labels both public lines.
        self.assertIn("东库接驳线", text)
        self.assertIn("西库接驳线", text)
        # No confidential location may appear.
        for secret in ("I_X", "I_Y", "内部换乘场", "甲号库区", "E_A"):
            self.assertNotIn(secret, text)

    def test_plan_public_dict_is_json_safe(self):
        import json

        plan = self.pm.plan("VIP", "PA", "PC")
        doc = plan.to_public_dict(self.net)
        encoded = json.dumps(doc, ensure_ascii=False)
        self.assertIn("description", doc)
        self.assertEqual(doc["total_minutes"], 7)
        # Round-trip keeps the structure.
        again = json.loads(encoded)
        self.assertEqual(len(again["legs"]), 2)

    def test_all_public_times_matrix(self):
        matrix = self.pm.all_public_times("VIP")
        self.assertEqual(set(matrix), {"PA", "PB", "PC"})
        self.assertEqual(matrix["PA"]["PA"], 0)

    def test_connections_for_ticket_filtering(self):
        vip_ids = {c.id for c in self.pm.connections_for("VIP")}
        std_ids = {c.id for c in self.pm.connections_for("STD")}
        l2 = next(c for c in self.conns if c.first_line == "L2")
        self.assertIn(l2.id, vip_ids)
        self.assertNotIn(l2.id, std_ids)


class PublicDocumentTests(unittest.TestCase):
    def test_document_schema_and_content(self):
        net = rp.synthetic.build_loop_transfer_network()
        conns, _ = rp.build_connections(net)
        pm = rp.PublishedMap(net, conns)
        doc = pm.public_document()
        self.assertEqual(doc["schema"], "route-publish/public-map/v1")
        self.assertEqual({s["id"] for s in doc["stops"]}, {"P_GATE", "P_CENTRAL"})
        # Internal stops are absent from the stop list.
        stop_ids = {s["id"] for s in doc["stops"]}
        self.assertNotIn("I_DEPOT1", stop_ids)
        self.assertNotIn("I_DEPOT2", stop_ids)
        # Only referenced lines are published.
        line_ids = {l["id"] for l in doc["lines"]}
        self.assertEqual(line_ids, {"L_LOOP", "L_MAIN"})
        self.assertIn("L_LOOP->L_MAIN", doc["transfer_times"])
        self.assertEqual(len(doc["connections"]), len(conns))


if __name__ == "__main__":
    unittest.main(verbosity=2)
