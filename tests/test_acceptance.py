"""题面验收场景的逐字断言。

验收面板：单组，状态 甲白/乙白/黑；甲白与乙白颜色读数同为“白”。
快擦耗时 1（两种白不变，黑->乙白）；深刷耗时 3（一律->甲白）；
唯一翻页键令甲白不变、乙白与黑->黑。
关键结论：单次快擦后按一次翻页即区分甲白/乙白；安全交接最低耗时为 3
（深刷）。
"""

import json
import os
import sys
import unittest
from pathlib import Path

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS_DIR)
for path in (ROOT, TESTS_DIR):
    if path not in sys.path:
        sys.path.insert(0, path)

import eink_clear as ec  # noqa: E402
from eink_clear.scenarios import acceptance_problem  # noqa: E402
from helpers import oracle_shortest_distinction, words_with_cost_cap  # noqa: E402


class TestAcceptancePanel(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.problem = acceptance_problem()

    def test_01_tables_match_the_statement(self) -> None:
        group = self.problem.groups[0]
        self.assertEqual(group.name, "验收单组面板")
        self.assertEqual(group.states, ("甲白", "乙白", "黑"))
        self.assertEqual(
            group.colors,
            {"甲白": "白", "乙白": "白", "黑": "黑"},
        )
        self.assertEqual(group.white_color, "白")

        self.assertEqual(
            [(c.name, c.cost) for c in self.problem.commands],
            [("快擦", 1), ("深刷", 3)],
        )
        self.assertEqual(self.problem.page_keys, ("翻页",))
        self.assertEqual(self.problem.initial_states, (("甲白",), ("乙白",)))

        # 快擦：两种白各自不变，黑转乙白。
        self.assertEqual(
            group.erase["快擦"],
            {"甲白": "甲白", "乙白": "乙白", "黑": "乙白"},
        )
        # 深刷：一律转甲白。
        self.assertEqual(
            group.erase["深刷"],
            {"甲白": "甲白", "乙白": "甲白", "黑": "甲白"},
        )
        # 翻页：甲白不变，乙白和黑都转黑。
        self.assertEqual(
            group.page["翻页"],
            {"甲白": "甲白", "乙白": "黑", "黑": "黑"},
        )

    def test_02_minimum_safe_handover_cost_is_three(self) -> None:
        result = ec.find_clearance(self.problem)
        self.assertTrue(result.ok, msg=result.reason)
        self.assertEqual(result.cost, 3)
        self.assertEqual(result.actions, ("深刷",))

        # 独立复核：求解结果确实满足全部安全条件。
        report = ec.evaluate_sequence(self.problem, result.actions)
        self.assertTrue(report.safe, msg=report.reasons)
        self.assertEqual(report.cost, 3)
        self.assertEqual(report.final_states, (("甲白",), ("甲白",)))

    def test_03_every_sequence_costing_less_than_three_is_unsafe(self) -> None:
        # 代价上界 2 内枚举全部擦屏词（快擦 cost1；深刷 cost3 不会进入）。
        cheaper = list(words_with_cost_cap(self.problem.commands, cap=2))
        # 空序列 + 单个/多个快擦：cost<=2 的词为 (), (快擦), (快擦,快擦)。
        self.assertEqual(
            set(cheaper),
            {(), ("快擦",), ("快擦", "快擦")},
        )
        for word in cheaper:
            with self.subTest(word=word):
                self.assertFalse(
                    ec.is_safe_sequence(self.problem, word),
                    msg=f"{word} 不应安全",
                )

        # 所有纯快擦次数（即使超过代价上界）都不能消除甲白/乙白的差异。
        for repeats in range(0, 8):
            word = ("快擦",) * repeats
            self.assertFalse(ec.is_safe_sequence(self.problem, word), word)

    def test_04_after_deep_brush_arbitrary_page_keys_keep_white(self) -> None:
        # 显式枚举翻页键序列（0..4 次），逐初态模拟深刷后的颜色轨迹。
        from helpers import key_words_by_length

        group = self.problem.groups[0]
        deep_post = {"甲白": "甲白", "乙白": "甲白"}
        for keys in key_words_by_length(self.problem.page_keys, max_length=4):
            for initial, post in deep_post.items():
                trace = ec.color_trace(group, keys, post)
                self.assertTrue(
                    all(color == "白" for color in trace),
                    msg=f"初态 {initial} 按键 {keys} 轨迹 {trace}",
                )

    def test_05_diagnose_quick_erase_returns_two_whites_and_one_page(self) -> None:
        distinction = ec.diagnose(self.problem, ("快擦",))
        self.assertIsNotNone(distinction)
        assert distinction is not None

        self.assertEqual(
            {distinction.initial_a, distinction.initial_b},
            {("甲白",), ("乙白",)},
        )
        self.assertEqual(distinction.group_name, "验收单组面板")
        self.assertEqual(distinction.keys, ("翻页",))
        self.assertEqual(distinction.key_count, 1)

        # 交接当下两种初态都读白；一次翻页后一白一黑。
        self.assertEqual(distinction.trace_a[0], "白")
        self.assertEqual(distinction.trace_b[0], "白")
        final_colors = {distinction.trace_a[-1], distinction.trace_b[-1]}
        self.assertEqual(final_colors, {"白", "黑"})
        self.assertEqual(distinction.first_diff_step(), 1)

        # 独立预言机（整屏颜色向量 BFS）给出同样的最短长度 1。
        from helpers import oracle_shortest_distinction

        self.assertEqual(
            oracle_shortest_distinction(self.problem, ("快擦",)), 1
        )

    def test_06_quick_erase_then_any_repeats_still_distinguishable_in_one_page(
        self,
    ) -> None:
        for repeats in range(0, 5):
            word = ("快擦",) * repeats
            distinction = ec.diagnose(self.problem, word)
            self.assertIsNotNone(distinction, repeats)
            assert distinction is not None
            self.assertEqual(distinction.keys, ("翻页",), repeats)
            self.assertEqual(distinction.key_count, 1)

    def test_07_deep_brush_sequence_is_undistinguishable(self) -> None:
        for word in (("深刷",), ("深刷", "快擦"), ("快擦", "深刷")):
            self.assertIsNone(ec.diagnose(self.problem, word), word)
            # 独立整屏向量 BFS 预言机同样判定不可区分。
            self.assertIsNone(oracle_shortest_distinction(self.problem, word), word)

    def test_08_json_example_file_matches_factory(self) -> None:
        spec_path = Path(ROOT) / "examples" / "acceptance_spec.json"
        with spec_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        from eink_clear import problem_from_dict

        from_json = problem_from_dict(data)
        result_json = ec.find_clearance(from_json)
        self.assertTrue(result_json.ok)
        self.assertEqual((result_json.cost, result_json.actions), (3, ("深刷",)))
        distinction = ec.diagnose(from_json, ("快擦",))
        self.assertIsNotNone(distinction)
        self.assertEqual(distinction.keys, ("翻页",))


if __name__ == "__main__":
    unittest.main(verbosity=2)
