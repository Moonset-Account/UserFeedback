import unittest

from batchmerge import (
    Merger,
    OverlapRule,
    ScoreChunk,
    Window,
)


def win(wid: str, start: int, end: int) -> Window:
    return Window(
        window_id=wid,
        request_id="r1",
        version_id="v1",
        index=0,
        start=start,
        end=end,
        is_boundary=(start == 0),
        prefix=tuple(range(start, end)),
    )


def chunk(w: Window, scores, attempt: int = 1) -> ScoreChunk:
    return ScoreChunk(
        window_id=w.window_id,
        request_id="r1",
        positions=tuple(range(w.start, w.end)),
        scores=tuple(scores),
        attempt=attempt,
        prefix_reused=False,
    )


def build_merger(rule: OverlapRule) -> Merger:
    # 三个窗口覆盖 0..7：w0=[0,4), w1=[2,6), w2=[4,8)
    windows = [win("w0", 0, 4), win("w1", 2, 6), win("w2", 4, 8)]
    return Merger("r1", token_count=8, windows=windows, rule=rule)


class MergerAggregationTest(unittest.TestCase):
    def _run_rule(self, rule, expected_overlap):
        merger = build_merger(rule)
        merger.receive(chunk(win("w0", 0, 4), [1, 1, 2, 2]))
        merger.receive(chunk(win("w1", 2, 6), [10, 10, 10, 10]))
        merger.receive(chunk(win("w2", 4, 8), [20, 20, 20, 20]))
        emitted = merger.drain()
        self.assertEqual([p for p, _ in emitted], list(range(8)))
        self.assertTrue(merger.complete)
        # 重叠位置：2,3 来自 w0/w1；4,5 来自 w1/w2。
        scores = dict(emitted)
        for pos, value in expected_overlap.items():
            self.assertEqual(scores[pos], value, f"位置 {pos} 聚合错误")
        # 非重叠位置保持原值。
        self.assertEqual(scores[0], 1)
        self.assertEqual(scores[1], 1)
        self.assertEqual(scores[6], 20)
        self.assertEqual(scores[7], 20)

    def test_first_rule(self):
        self._run_rule(OverlapRule.FIRST, {2: 2, 3: 2, 4: 10, 5: 10})

    def test_last_rule(self):
        self._run_rule(OverlapRule.LAST, {2: 10, 3: 10, 4: 20, 5: 20})

    def test_mean_rule(self):
        self._run_rule(OverlapRule.MEAN,
                       {2: 6.0, 3: 6.0, 4: 15.0, 5: 15.0})

    def test_max_rule(self):
        self._run_rule(OverlapRule.MAX,
                       {2: 10, 3: 10, 4: 20, 5: 20})

    def test_sum_rule(self):
        self._run_rule(OverlapRule.SUM,
                       {2: 12, 3: 12, 4: 30, 5: 30})


class MergerOrderingTest(unittest.TestCase):
    def test_position_waits_for_all_declared_dependencies(self):
        merger = build_merger(OverlapRule.FIRST)
        # 先给中间窗口：位置 2..5 仍被其它窗口依赖，一个都不能流出。
        merger.receive(chunk(win("w1", 2, 6), [9, 9, 9, 9]))
        self.assertEqual(merger.drain(), [])
        self.assertFalse(merger.complete)

        # w0 到达后位置 0,1 就绪；2,3 此刻依赖齐备可流出；4,5 继续等待。
        merger.receive(chunk(win("w0", 0, 4), [1, 1, 2, 2]))
        first = merger.drain()
        self.assertEqual([p for p, _ in first], [0, 1, 2, 3])
        second = merger.drain()
        self.assertEqual(second, [])

        # 最后窗口到达，剩余位置严格按序流出。
        merger.receive(chunk(win("w2", 4, 8), [5, 5, 6, 6]))
        tail = merger.drain()
        self.assertEqual([p for p, _ in tail], [4, 5, 6, 7])
        self.assertTrue(merger.complete)
        self.assertEqual(merger.emitted_count, 8)

    def test_duplicate_window_rejected(self):
        merger = build_merger(OverlapRule.FIRST)
        merger.receive(chunk(win("w0", 0, 4), [1, 1, 2, 2]))
        with self.assertRaises(AssertionError):
            merger.receive(chunk(win("w0", 0, 4), [1, 1, 2, 2], attempt=2))

    def test_out_of_range_position_rejected(self):
        merger = build_merger(OverlapRule.FIRST)
        bad = ScoreChunk("w0", "r1", (8,), (1.0,), 1, False)
        with self.assertRaises(ValueError):
            merger.receive(bad)

    def test_foreign_request_rejected(self):
        merger = build_merger(OverlapRule.FIRST)
        foreign = ScoreChunk("w0", "other", (0,), (1.0,), 1, False)
        with self.assertRaises(ValueError):
            merger.receive(foreign)

    def test_empty_merger_is_complete_immediately(self):
        merger = Merger("r0", token_count=0, windows=[],
                        rule=OverlapRule.FIRST)
        self.assertTrue(merger.complete)
        self.assertEqual(merger.drain(), [])


if __name__ == "__main__":
    unittest.main()
