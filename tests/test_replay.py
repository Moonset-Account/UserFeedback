"""独立回放：合法方案通过，篡改方案被逐条检出。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rwa_planner import Lightpath, Network, Request, plan, replay


def build_case():
    net = Network((0, 1))
    for u, v in [("A", "B"), ("B", "C"), ("D", "B"), ("B", "E")]:
        net.add_link(u, v)
    net.add_existing(["A", "B"], 0)
    net.add_existing(["B", "C"], 1)
    net.add_converter("B", [(1, 0)], 1)
    reqs = [
        Request("r1", "A", "C", 5, (("A", "B", "C"),)),
        Request("r2", "D", "E", 3, (("D", "B", "E"),)),
    ]
    return net, reqs


class ReplayValidTest(unittest.TestCase):
    def test_plan_output_replays_ok(self):
        net, reqs = build_case()
        res = plan(net, reqs)
        report = replay(net, reqs, res.admitted)
        self.assertTrue(report.ok, report.violations)
        self.assertEqual(report.violations, ())
        self.assertEqual(report.total_priority, res.total_priority)
        self.assertEqual(report.total_slots, res.total_slots)
        self.assertEqual(dict(report.slot_usage), dict(res.slot_usage))

    def test_replay_accepts_plain_tuples(self):
        net, reqs = build_case()
        report = replay(net, reqs, {"r1": (("A", "B", "C"), (1, 0))})
        self.assertTrue(report.ok, report.violations)
        self.assertEqual(report.total_slots, 1)


class ReplayTamperTest(unittest.TestCase):
    def setUp(self):
        self.net, self.reqs = build_case()

    def violations_of(self, assignment):
        return replay(self.net, self.reqs, assignment).violations

    def test_wavelength_conflicting_with_existing(self):
        # r1 第一段改用波长 0：与已有专线占用冲突
        v = self.violations_of({"r1": Lightpath(("A", "B", "C"), (0, 0))})
        self.assertTrue(any("已有专线冲突" in m for m in v), v)

    def test_wavelength_conflict_between_new_lines(self):
        v = self.violations_of(
            {
                "r1": Lightpath(("A", "B", "C"), (1, 0)),
                "r2": Lightpath(("D", "B", "E"), (1, 0)),  # B 站只有 1 槽
            }
        )
        self.assertTrue(any("转换槽超限" in m for m in v), v)

    def test_continuity_violation_without_converter(self):
        net = Network((0, 1))
        net.add_link("A", "B")
        net.add_link("B", "C")
        reqs = [Request("r1", "A", "C", 5, (("A", "B", "C"),))]
        report = replay(net, reqs, {"r1": Lightpath(("A", "B", "C"), (0, 1))})
        self.assertFalse(report.ok)
        self.assertTrue(any("无转换器" in m for m in report.violations))

    def test_unlisted_conversion_pair(self):
        v = self.violations_of({"r1": Lightpath(("A", "B", "C"), (0, 1))})
        # (0,1) 不在清单 [(1,0)] 内（且波长 0 还与已有占用冲突）
        self.assertTrue(any("不支持有向转换" in m for m in v), v)

    def test_path_not_in_candidates(self):
        v = self.violations_of({"r1": Lightpath(("A", "C"), (1,))})
        self.assertTrue(any("不在候选集" in m for m in v), v)

    def test_unknown_request(self):
        v = self.violations_of({"ghost": Lightpath(("A", "B"), (1,))})
        self.assertTrue(any("不存在的申请" in m for m in v), v)

    def test_wrong_wavelength_count(self):
        v = self.violations_of({"r1": Lightpath(("A", "B", "C"), (1,))})
        self.assertTrue(any("跳数" in m for m in v), v)

    def test_unknown_wavelength(self):
        v = self.violations_of({"r1": Lightpath(("A", "B", "C"), (1, 9))})
        self.assertTrue(any("未知波长" in m for m in v), v)


if __name__ == "__main__":
    unittest.main()
