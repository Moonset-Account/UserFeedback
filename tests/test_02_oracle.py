"""Tests for the authoritative original-network router (the oracle)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import routepublish as rp  # noqa: E402


class OracleHandComputedTests(unittest.TestCase):
    def setUp(self):
        self.loop = rp.synthetic.build_loop_transfer_network()
        self.ticket = rp.synthetic.build_ticket_network()
        self.internal = rp.synthetic.build_internal_transfer_network()
        self.perm = rp.synthetic.build_permission_network()

    def test_loop_fixture_fresh_times(self):
        o = rp.OriginalNetwork(self.loop)
        full = o.shortest_times("FULL", "P_GATE")
        self.assertEqual(full["P_CENTRAL"], 7)  # direct L_MAIN
        back = o.shortest_times("FULL", "P_CENTRAL")
        self.assertEqual(back["P_GATE"], 8)
        self.assertEqual(full["P_GATE"], 0)

    def test_loop_ticket_isolation(self):
        o = rp.OriginalNetwork(self.loop)
        only = o.shortest_times("LOOP_ONLY", "P_GATE")
        # LOOP_ONLY cannot ride L_MAIN, so the other public stop is unreachable.
        self.assertIsNone(only["P_CENTRAL"])
        # The loop itself returns to the same public stop (distance zero at source
        # anyway); the internal loop duration is exercised via seeded queries.
        seeded = o.shortest_times("LOOP_ONLY", "P_GATE", initial_line="L_LOOP")
        self.assertEqual(seeded["P_GATE"], 0)
        self.assertIsNone(seeded["P_CENTRAL"])

    def test_seeded_continuation_charges_transfer_once(self):
        o = rp.OriginalNetwork(self.loop)
        # Already at P_GATE after L_LOOP; continuing on L_MAIN costs
        # tau(L_LOOP,L_MAIN)=2 + ride 7 = 9 (the loop detour is not taken).
        times = o.shortest_times("FULL", "P_GATE", initial_line="L_LOOP")
        self.assertEqual(times["P_CENTRAL"], 9)
        # Seeded on L_MAIN at P_CENTRAL, the reverse segment costs 8 with
        # tau(L_MAIN,L_MAIN)=0.
        times2 = o.shortest_times("FULL", "P_CENTRAL", initial_line="L_MAIN")
        self.assertEqual(times2["P_GATE"], 8)

    def test_internal_transfer_total_includes_table_time(self):
        o = rp.OriginalNetwork(self.internal)
        times = o.shortest_times("STD", "P_A")
        # 2 (P_A->I_Y) + 5 (I_Y->I_X) + 6 (transfer L1->L2) + 4 (I_X->P_B)
        self.assertEqual(times["P_B"], 17)
        events = o.shortest_path_events("STD", "P_A", "P_B")
        evidences = [e[0] for e in events]
        # The internal L1->L2 change is fused with boarding E_B1 and carries
        # the 6-minute transfer fee.
        board_rides = [ev for ev in evidences if ev[0] == "board_ride"]
        second_board = [ev for ev in board_rides if ev[1] == "E_B1"]
        self.assertEqual(len(second_board), 1)
        self.assertEqual(second_board[0][2], 6)
        self.assertIn("ride", [ev[0] for ev in evidences])

    def test_ticket_filtering_and_public_transfer_wins_for_vip(self):
        o = rp.OriginalNetwork(self.ticket)
        vip = o.shortest_times("VIP", "PA")
        # L1 fold 5 + public transfer L1->L2 at PB = 1 + L2 ride 1 => 7,
        # beating the direct L3 at 20.
        self.assertEqual(vip["PC"], 7)
        std = o.shortest_times("STD", "PA")
        self.assertEqual(std["PC"], 20)  # L2 is VIP-only
        self.assertEqual(std["PB"], 5)
        self.assertIsNone(o.shortest_times("STD", "PB")["PC"])

    def test_transfer_fee_cannot_be_evaded_by_phantom_line_hops(self):
        # Regression for the board/alight cycle bug: with a table entry
        # L1->L2=1 and no entries through L3, the oracle must still charge
        # the L1->L2 fee on a real L1->L2 journey.  (This is the exact
        # discrepancy the automatic recheck caught during development.)
        o = rp.OriginalNetwork(self.ticket)
        seeded = o.shortest_times("VIP", "PB", initial_line="L1")
        self.assertEqual(seeded["PC"], 2)  # 1 transfer + 1 ride, not 1

    def test_permission_alighting_blocks_target(self):
        o = rp.OriginalNetwork(self.perm)
        # L1 passes P2 onboard but alighting at P2 is forbidden; no route
        # can end at P2 via L1, and L2 boarding at P2 is forbidden.
        from_p2 = o.shortest_times("STD", "P2")
        self.assertEqual(from_p2["P3"], 2)  # L3 fast line
        # P1 -> P3 via L1 through-ride: 3+4+2 = 9 (no exchange at P2).
        from_p1 = o.shortest_times("STD", "P1")
        self.assertEqual(from_p1["P3"], 9)
        # P1 cannot reach P2 as a destination because L1 alight is denied and
        # no other line serves P1.
        self.assertIsNone(from_p1["P2"])

    def test_all_public_times_shape(self):
        o = rp.OriginalNetwork(self.loop)
        matrix = o.all_public_times("FULL")
        self.assertEqual(set(matrix), {"P_GATE", "P_CENTRAL"})
        self.assertEqual(matrix["P_GATE"]["P_GATE"], 0)
        self.assertEqual(matrix["P_CENTRAL"]["P_CENTRAL"], 0)

    def test_unknown_source_raises(self):
        o = rp.OriginalNetwork(self.loop)
        with self.assertRaises(KeyError):
            o.shortest_times("FULL", "NO_SUCH_STOP")


if __name__ == "__main__":
    unittest.main(verbosity=2)
