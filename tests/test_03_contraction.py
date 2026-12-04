"""Tests for the confidential-to-public contraction."""

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import routepublish as rp  # noqa: E402


class ContractionLoopTests(unittest.TestCase):
    def setUp(self):
        self.net = rp.synthetic.build_loop_transfer_network()
        self.conns, self.traces = rp.build_connections(self.net)

    def test_opaque_ids_are_sequential_and_secret_free(self):
        ids = [c.id for c in self.conns]
        self.assertEqual(ids, [f"PC{i:04d}" for i in range(1, len(ids) + 1)])
        pattern = re.compile(r"^PC\d{4}$")
        for cid in ids:
            self.assertTrue(pattern.match(cid), cid)
        # No connection id may echo an internal stop/segment token.
        for c in self.conns:
            for secret in ("I_DEPOT", "E_LOOP", "一号库区", "二号库区"):
                self.assertNotIn(secret, c.id)

    def test_same_public_stop_loop_connection_is_retained(self):
        loops = [
            c
            for c in self.conns
            if c.from_stop == "P_GATE"
            and c.to_stop == "P_GATE"
            and c.first_line == "L_LOOP"
            and c.last_line == "L_LOOP"
        ]
        self.assertEqual(len(loops), 1)
        loop = loops[0]
        self.assertEqual(loop.minutes, 12)  # 3 + 4 + 5
        self.assertEqual(loop.ticket_classes, frozenset({"FULL", "LOOP_ONLY"}))
        trace = self.traces[loop.id]
        self.assertEqual(
            trace.segment_ids, ("E_LOOP_1", "E_LOOP_2", "E_LOOP_3")
        )
        self.assertEqual(trace.internal_transfers, ())

    def test_public_main_connections(self):
        fwd = [c for c in self.conns
               if c.from_stop == "P_GATE" and c.to_stop == "P_CENTRAL"
               and c.first_line == "L_MAIN"]
        self.assertTrue(any(c.minutes == 7 and c.ticket_classes == frozenset({"FULL"})
                            for c in fwd))
        back = [c for c in self.conns
                if c.from_stop == "P_CENTRAL" and c.to_stop == "P_GATE"
                and c.first_line == "L_MAIN"]
        self.assertTrue(any(c.minutes == 8 for c in back))
        # LOOP_ONLY must never tag an L_MAIN connection.
        for c in self.conns:
            if c.first_line == "L_MAIN":
                self.assertNotIn("LOOP_ONLY", c.ticket_classes)

    def test_chain_loop_then_transfer_main_has_expected_cost(self):
        pm = rp.PublishedMap(self.net, self.conns)
        loop = next(c for c in self.conns
                   if c.from_stop == "P_GATE" and c.to_stop == "P_GATE"
                   and c.first_line == "L_LOOP")
        main = next(c for c in self.conns
                    if c.from_stop == "P_GATE" and c.to_stop == "P_CENTRAL"
                    and c.first_line == "L_MAIN" and c.minutes == 7)
        plan = pm.plan_sequence("FULL", [loop.id, main.id])
        # loop 12 + transfer L_LOOP->L_MAIN 2 + main ride 7 = 21
        self.assertEqual(plan.total_minutes, 21)
        self.assertEqual(len(plan.legs), 2)
        self.assertEqual(plan.legs[1].transfer_minutes, 2)
        self.assertEqual(plan.legs[1].transfer_from_line, "L_LOOP")

    def test_plan_sequence_rejects_noncontiguous_and_wrong_ticket(self):
        pm = rp.PublishedMap(self.net, self.conns)
        main_fwd = next(c for c in self.conns
                        if c.from_stop == "P_GATE" and c.to_stop == "P_CENTRAL"
                        and c.minutes == 7)
        main_back = next(c for c in self.conns
                         if c.from_stop == "P_CENTRAL" and c.to_stop == "P_GATE"
                         and c.minutes == 8)
        # Contiguous chain P_GATE->P_CENTRAL then P_CENTRAL->P_GATE works.
        plan = pm.plan_sequence("FULL", [main_fwd.id, main_back.id])
        self.assertEqual(plan.total_minutes, 15)  # 7 + same-line 0 + 8
        # Wrong ticket for the VIP-only... here L_MAIN is FULL only; LOOP_ONLY
        # cannot use it.
        with self.assertRaises(ValueError):
            pm.plan_sequence("LOOP_ONLY", [main_fwd.id])
        # Non-contiguous chain.
        loop = next(c for c in self.conns if c.first_line == "L_LOOP"
                    and c.from_stop == "P_GATE" and c.to_stop == "P_GATE")
        with self.assertRaises(ValueError):
            pm.plan_sequence("FULL", [main_fwd.id, loop.id])


class ContractionInternalTransferTests(unittest.TestCase):
    def test_internal_transfer_folded_with_labels_and_cost(self):
        net = rp.synthetic.build_internal_transfer_network()
        conns, traces = rp.build_connections(net)
        self.assertEqual(len(conns), 1)
        c = conns[0]
        self.assertEqual((c.from_stop, c.to_stop), ("P_A", "P_B"))
        self.assertEqual((c.first_line, c.last_line), ("L1", "L2"))
        self.assertEqual(c.minutes, 17)  # 2+5+6 transfer+4
        self.assertEqual(c.ticket_classes, frozenset({"STD"}))
        trace = traces[c.id]
        self.assertEqual(trace.segment_ids, ("E_A1", "E_A2", "E_B1"))
        self.assertEqual(
            trace.internal_transfers, (("I_X", "L1", "L2", 6.0),)
        )

    def test_trace_audit_dict_contains_internal_ids_but_public_dict_does_not(self):
        net = rp.synthetic.build_internal_transfer_network()
        conns, traces = rp.build_connections(net)
        c = conns[0]
        pub = c.to_public_dict(net)
        pub_text = repr(pub)
        self.assertNotIn("I_X", pub_text)
        self.assertNotIn("E_A2", pub_text)
        audit = traces[c.id].to_audit_dict()
        self.assertIn("I_X", repr(audit))  # audit is intentionally internal


class ContractionPermissionTests(unittest.TestCase):
    def test_permissions_shape_the_catalogue(self):
        net = rp.synthetic.build_permission_network()
        conns, _ = rp.build_connections(net)
        keys = {(c.from_stop, c.to_stop, c.first_line, c.last_line): c
                for c in conns}
        # L1 through-ride P1 -> P3 despite no exchange permission at P2.
        through = keys.get(("P1", "P3", "L1", "L1"))
        self.assertIsNotNone(through)
        self.assertEqual(through.minutes, 9)
        # No P1 -> P2 connection: L1 alighting at P2 is forbidden.
        self.assertFalse(any(
            c.from_stop == "P1" and c.to_stop == "P2" for c in conns))
        # L2 P2 -> P3 must be absent: boarding L2 at P2 is forbidden.
        self.assertFalse(any(c.first_line == "L2" for c in conns))
        # L3 P2 -> P3 exists with 2 minutes.
        fast = keys.get(("P2", "P3", "L3", "L3"))
        self.assertIsNotNone(fast)
        self.assertEqual(fast.minutes, 2)


class ContractionTicketTaggingTests(unittest.TestCase):
    def test_ticket_variants_and_tags(self):
        net = rp.synthetic.build_ticket_network()
        conns, _ = rp.build_connections(net)
        by_key = {(c.from_stop, c.to_stop, c.first_line, c.last_line): c
                  for c in conns}
        folded = by_key[("PA", "PB", "L1", "L1")]
        self.assertEqual(folded.minutes, 5)
        self.assertEqual(folded.ticket_classes, frozenset({"STD", "VIP"}))
        vip_only = by_key[("PB", "PC", "L2", "L2")]
        self.assertEqual(vip_only.ticket_classes, frozenset({"VIP"}))
        direct = by_key[("PA", "PC", "L3", "L3")]
        self.assertEqual(direct.minutes, 20)
        self.assertEqual(direct.ticket_classes, frozenset({"STD", "VIP"}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
