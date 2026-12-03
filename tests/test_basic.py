"""基本接入与空网边界。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rwa_planner import (
    NO_FEASIBLE_PATH,
    Network,
    Request,
    plan,
    replay,
)


def chain_network(wavelengths, nodes):
    net = Network(wavelengths)
    for a, b in zip(nodes, nodes[1:]):
        net.add_link(a, b)
    return net


class BasicAdmissionTest(unittest.TestCase):
    def test_single_request_admitted(self):
        net = chain_network((0, 1), ["A", "B", "C"])
        res = plan(net, [Request("r1", "A", "C", 5, (("A", "B", "C"),))])
        self.assertEqual(set(res.admitted), {"r1"})
        lp = res.admitted["r1"]
        self.assertEqual(lp.path, ("A", "B", "C"))
        self.assertEqual(lp.wavelengths, (0, 0))  # 无转换，沿用入波长
        self.assertEqual(lp.conversions, {})
        self.assertEqual(res.rejected, {})
        self.assertEqual(res.total_priority, 5)
        self.assertEqual(res.total_slots, 0)
        self.assertEqual(res.slot_usage, {})

    def test_disjoint_requests_all_admitted(self):
        net = Network((0,))
        net.add_link("A", "B")
        net.add_link("C", "D")
        reqs = [
            Request("r1", "A", "B", 3, (("A", "B"),)),
            Request("r2", "C", "D", 4, (("C", "D"),)),
        ]
        res = plan(net, reqs)
        self.assertEqual(set(res.admitted), {"r1", "r2"})
        self.assertEqual(res.total_priority, 7)

    def test_zero_hop_request(self):
        net = chain_network((0, 1), ["A", "B"])
        res = plan(net, [Request("r1", "A", "A", 2, (("A",),))])
        self.assertEqual(res.admitted["r1"].wavelengths, ())
        self.assertEqual(res.total_priority, 2)


class EmptyAndEdgeTest(unittest.TestCase):
    def test_empty_request_list(self):
        net = chain_network((0, 1), ["A", "B"])
        res = plan(net, [])
        self.assertEqual(dict(res.admitted), {})
        self.assertEqual(dict(res.rejected), {})
        self.assertEqual(res.total_priority, 0)
        self.assertEqual(res.total_slots, 0)

    def test_request_without_candidate_paths(self):
        net = chain_network((0, 1), ["A", "B"])
        res = plan(net, [Request("r1", "A", "B", 5, ())])
        self.assertEqual(dict(res.admitted), {})
        self.assertEqual(dict(res.rejected), {"r1": NO_FEASIBLE_PATH})
        self.assertEqual(res.total_priority, 0)

    def test_fully_occupied_network(self):
        # 全部冲突：所有波长在所有段上被已有专线占满
        net = chain_network((0, 1), ["A", "B", "C"])
        net.add_existing(["A", "B", "C"], 0)
        net.add_existing(["A", "B", "C"], 1)
        res = plan(net, [Request("r1", "A", "C", 9, (("A", "B", "C"),))])
        self.assertEqual(dict(res.admitted), {})
        self.assertEqual(dict(res.rejected), {"r1": NO_FEASIBLE_PATH})
        self.assertEqual(res.total_priority, 0)
        self.assertEqual(res.total_slots, 0)
        # 空方案回放仍然合法
        self.assertTrue(replay(net, [], {}).ok)


if __name__ == "__main__":
    unittest.main()
