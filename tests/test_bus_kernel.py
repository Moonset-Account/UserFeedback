"""bus_kernel 的单元测试。

覆盖：单帧无竞争、逐位仲裁让出、位填充（含跨填充边界的仲裁）、
帧间隔、迟到节点等待、同标识符不同载荷的错误退避与超限失败、
以及由采样轨迹反查排队原因的接口。
"""

import unittest

from bus_kernel import (
    BusKernel,
    Frame,
    apply_bit_stuffing,
)


class TestBitStuffing(unittest.TestCase):
    def test_no_stuff_when_run_below_five(self):
        stream, stuff_at = apply_bit_stuffing([0, 0, 0, 0, 1, 1, 0, 1])
        self.assertEqual(stream, [0, 0, 0, 0, 1, 1, 0, 1])
        self.assertEqual(stuff_at, [])

    def test_stuff_after_five_equal_bits(self):
        stream, stuff_at = apply_bit_stuffing([1, 1, 1, 1, 1, 1])
        # 5 个 1 后插入 0；第 6 个 1 与填充位 0 不同，重新计数
        self.assertEqual(stream, [1, 1, 1, 1, 1, 0, 1])
        self.assertEqual(stuff_at, [5])

    def test_stuff_bit_counts_toward_next_run(self):
        # 5 个 0 接 5 个 1：填充位 1 作为新游程第 1 位，
        # 其后第 4 个数据 1 使游程达 5，再插入 0
        stream, stuff_at = apply_bit_stuffing([0] * 5 + [1] * 5)
        self.assertEqual(stream, [0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 0, 1])
        self.assertEqual(stuff_at, [5, 10])

    def test_empty_input(self):
        stream, stuff_at = apply_bit_stuffing([])
        self.assertEqual(stream, [])
        self.assertEqual(stuff_at, [])


class TestSingleFrame(unittest.TestCase):
    def test_busy_interval_starts_at_ready_time(self):
        kernel = BusKernel(bit_time=1.0, interframe_gap=3.0)
        frame = Frame(node_id="N1", ready_time=2.0, arbitration="101",
                      data="0110", frame_id="F1")
        result = kernel.simulate([frame])
        iv = result.successful("F1")
        self.assertIsNotNone(iv)
        self.assertEqual((iv.start, iv.end), (2.0, 9.0))  # 7 位无填充
        self.assertEqual(iv.kind, "success")
        self.assertEqual(iv.attempt, 1)
        self.assertEqual(result.yields, [])
        self.assertEqual(result.failures, [])

    def test_stuffing_extends_busy_interval(self):
        kernel = BusKernel(bit_time=0.5, interframe_gap=3.0)
        frame = Frame(node_id="N1", ready_time=0.0, arbitration="0001",
                      data="00000", frame_id="F1")
        result = kernel.simulate([frame])
        iv = result.successful("F1")
        # 9 个原始位 + 1 个填充位 = 10 位，位时长 0.5
        self.assertEqual((iv.start, iv.end), (0.0, 5.0))
        self.assertEqual(iv.stuff_times, (4.5,))  # 填充位为流中第 9 位

    def test_bit_time_scales_interval(self):
        kernel = BusKernel(bit_time=2.0, interframe_gap=1.0)
        frame = Frame(node_id="N1", ready_time=1.0, arbitration="1",
                      data="01", frame_id="F1")
        result = kernel.simulate([frame])
        iv = result.successful("F1")
        self.assertEqual((iv.start, iv.end), (1.0, 7.0))  # 3 位 * 2.0


class TestArbitration(unittest.TestCase):
    def test_dominant_zero_wins_and_loser_retries_next_round(self):
        kernel = BusKernel(bit_time=1.0, interframe_gap=3.0)
        a = Frame(node_id="A", ready_time=0.0, arbitration="001", data="10",
                  frame_id="FA")
        b = Frame(node_id="B", ready_time=0.0, arbitration="010", data="01",
                  frame_id="FB")
        result = kernel.simulate([a, b])

        # B 在第 1 位发 1 被 A 的 0 覆盖，让出
        self.assertEqual(len(result.yields), 1)
        y = result.yields[0]
        self.assertEqual((y.frame_id, y.bit_index, y.time), ("FB", 1, 1.0))

        # A 先占线 [0,5)，B 保留原帧，等 A 结束 + 帧间隔 3 后再发
        self.assertEqual(
            [(iv.frame_id, iv.start, iv.end) for iv in result.busy_intervals()],
            [("FA", 0.0, 5.0), ("FB", 8.0, 13.0)],
        )
        self.assertEqual(result.failures, [])

    def test_multiple_losers_yield_at_distinct_bits(self):
        kernel = BusKernel(bit_time=1.0, interframe_gap=1.0)
        frames = [
            Frame(node_id="A", ready_time=0.0, arbitration="0001", data="0",
                  frame_id="FA"),
            Frame(node_id="B", ready_time=0.0, arbitration="0011", data="0",
                  frame_id="FB"),
            Frame(node_id="C", ready_time=0.0, arbitration="0111", data="0",
                  frame_id="FC"),
        ]
        result = kernel.simulate(frames)
        # 第 1 轮：C 在第 1 位让出，B 在第 2 位让出，A 获胜；
        # 第 2 轮：C 再次在第 1 位让出，B 获胜；第 3 轮 C 独占成功
        self.assertEqual(
            [(y.frame_id, y.bit_index) for y in result.yields],
            [("FC", 1), ("FB", 2), ("FC", 1)],
        )
        order = [iv.frame_id for iv in result.busy_intervals()]
        self.assertEqual(order, ["FA", "FB", "FC"])

    def test_arbitration_spans_stuff_boundary(self):
        # 两个标识符前 5 位均为 0，触发填充；决胜位被推到填充位之后
        kernel = BusKernel(bit_time=1.0, interframe_gap=3.0)
        a = Frame(node_id="A", ready_time=0.0, arbitration="000001",
                  frame_id="FA")
        b = Frame(node_id="B", ready_time=0.0, arbitration="000000",
                  frame_id="FB")
        result = kernel.simulate([a, b])
        # 流：A=00000 1(填) 1，B=00000 1(填) 0；A 在下标 6 让出
        self.assertEqual(len(result.yields), 1)
        y = result.yields[0]
        self.assertEqual((y.frame_id, y.bit_index, y.time), ("FA", 6, 6.0))
        winner = result.successful("FB")
        self.assertEqual((winner.start, winner.end), (0.0, 7.0))
        # A 保留原帧，下一轮完整发出
        retry = result.successful("FA")
        self.assertEqual((retry.start, retry.end), (10.0, 17.0))

    def test_late_ready_node_waits_even_with_dominant_id(self):
        kernel = BusKernel(bit_time=1.0, interframe_gap=3.0)
        a = Frame(node_id="A", ready_time=0.0, arbitration="1", data="11",
                  frame_id="FA")
        b = Frame(node_id="B", ready_time=1.0, arbitration="0", data="0",
                  frame_id="FB")
        result = kernel.simulate([a, b])
        # B 标识符更优先，但就绪时 A 已在发，只能等下一轮
        self.assertEqual(result.yields, [])
        self.assertEqual(
            [(iv.frame_id, iv.start, iv.end) for iv in result.busy_intervals()],
            [("FA", 0.0, 3.0), ("FB", 6.0, 8.0)],
        )


class TestCollisionAndBackoff(unittest.TestCase):
    def _colliding_pair(self):
        a = Frame(node_id="A", ready_time=0.0, arbitration="01", data="00",
                  frame_id="FA")
        b = Frame(node_id="B", ready_time=0.0, arbitration="01", data="01",
                  frame_id="FB")
        return a, b

    def test_identical_arbitration_different_payload_retries_then_succeeds(self):
        # 按给定退避规则：A 退避 10，B 退避 20，错开后各自成功
        kernel = BusKernel(
            bit_time=1.0,
            interframe_gap=3.0,
            max_retries=3,
            backoff_rule=lambda attempt, node: 10.0 if node == "A" else 20.0,
        )
        a, b = self._colliding_pair()
        result = kernel.simulate([a, b])

        errors = [iv for iv in result.intervals if iv.kind == "error"]
        # 数据段第 3 位（下标 3）发散，错误区间 [0,4)
        self.assertEqual(len(errors), 2)
        self.assertTrue(all((iv.start, iv.end) == (0.0, 4.0) for iv in errors))
        self.assertEqual({iv.frame_id for iv in errors}, {"FA", "FB"})
        self.assertEqual(result.yields, [])  # 仲裁区完全一致，无让出

        success = {iv.frame_id: iv for iv in result.intervals
                   if iv.kind == "success"}
        # A 于 4+10=14 重试成功；B 于 4+20=24 重试成功
        self.assertEqual((success["FA"].start, success["FA"].end), (14.0, 18.0))
        self.assertEqual((success["FB"].start, success["FB"].end), (24.0, 28.0))
        self.assertEqual(success["FA"].attempt, 2)
        self.assertEqual(result.failures, [])

    def test_exceeding_max_retries_returns_failure(self):
        kernel = BusKernel(bit_time=1.0, interframe_gap=3.0, max_retries=0)
        a, b = self._colliding_pair()
        result = kernel.simulate([a, b])

        self.assertEqual({f.frame_id for f in result.failures}, {"FA", "FB"})
        self.assertTrue(all(f.attempts == 1 for f in result.failures))
        self.assertIsNone(result.successful("FA"))
        self.assertIsNone(result.successful("FB"))
        # 失败尝试仍真实占线，区间需保留
        self.assertEqual(len(result.busy_intervals()), 2)
        self.assertTrue(all(iv.kind == "error"
                            for iv in result.busy_intervals()))

    def test_default_backoff_is_binary_exponential_in_bit_times(self):
        kernel = BusKernel(bit_time=2.0, interframe_gap=0.0, max_retries=5)
        a, b = self._colliding_pair()
        # 双方退避相同 -> 每轮同时重试、持续冲突，直到超过重试上限
        result = kernel.simulate([a, b])
        errors = [iv for iv in result.intervals
                  if iv.kind == "error" and iv.frame_id == "FA"]
        # 第 n 次错误结束于前一次错误结束 + 2**(n-1) 个比特时间（=2*(...)）
        ends = [iv.end for iv in errors]
        self.assertEqual(len(ends), 6)  # max_retries=5 -> 第 6 次出错后失败
        deltas = [ends[i + 1] - ends[i] for i in range(len(ends) - 1)]
        # 间隔 = 退避 2**(n-1) 个比特时间（bit_time=2）+ 新一轮 4 位传输（8.0）
        self.assertEqual(deltas, [10.0, 12.0, 16.0, 24.0, 40.0])
        self.assertEqual(len(result.failures), 2)


class TestTraceAndQuery(unittest.TestCase):
    def test_bus_state_at_samples(self):
        kernel = BusKernel(bit_time=1.0, interframe_gap=3.0)
        a = Frame(node_id="A", ready_time=0.0, arbitration="001", data="10",
                  frame_id="FA")
        b = Frame(node_id="B", ready_time=0.0, arbitration="010", data="01",
                  frame_id="FB")
        result = kernel.simulate([a, b])
        self.assertEqual(result.bus_state_at(0.5), ("busy", "FA"))
        self.assertEqual(result.bus_state_at(6.0), ("idle", None))  # 帧间隔
        self.assertEqual(result.bus_state_at(9.0), ("busy", "FB"))
        self.assertEqual(result.bus_state_at(100.0), ("idle", None))

    def test_queue_reasons_explain_delay(self):
        kernel = BusKernel(bit_time=1.0, interframe_gap=3.0)
        a = Frame(node_id="A", ready_time=0.0, arbitration="001", data="10",
                  frame_id="FA")
        b = Frame(node_id="B", ready_time=0.0, arbitration="010", data="01",
                  frame_id="FB")
        result = kernel.simulate([a, b])
        reasons = result.queue_reasons("FB")
        self.assertEqual(len(reasons), 2)
        self.assertIn("占用", reasons[0])       # 总线被 FA 占用
        self.assertIn("让出总线", reasons[1])   # 仲裁第 1 位让出
        self.assertEqual(result.queue_reasons("FA"), [])

    def test_queue_reasons_report_failure(self):
        kernel = BusKernel(bit_time=1.0, interframe_gap=3.0, max_retries=0)
        a = Frame(node_id="A", ready_time=0.0, arbitration="01", data="00",
                  frame_id="FA")
        b = Frame(node_id="B", ready_time=0.0, arbitration="01", data="01",
                  frame_id="FB")
        result = kernel.simulate([a, b])
        reasons = result.queue_reasons("FA")
        self.assertTrue(any("出错" in r for r in reasons))
        self.assertTrue(any("发送失败" in r for r in reasons))


class TestValidation(unittest.TestCase):
    def test_mismatched_arbitration_length_rejected(self):
        kernel = BusKernel()
        a = Frame(node_id="A", ready_time=0.0, arbitration="01")
        b = Frame(node_id="B", ready_time=0.0, arbitration="010")
        with self.assertRaises(ValueError):
            kernel.simulate([a, b])

    def test_invalid_bit_rejected(self):
        with self.assertRaises(ValueError):
            Frame(node_id="A", ready_time=0.0, arbitration="012")
        with self.assertRaises(ValueError):
            Frame(node_id="A", ready_time=0.0, arbitration=[0, 2])

    def test_empty_arbitration_rejected(self):
        with self.assertRaises(ValueError):
            Frame(node_id="A", ready_time=0.0, arbitration="")

    def test_bad_kernel_parameters_rejected(self):
        with self.assertRaises(ValueError):
            BusKernel(bit_time=0.0)
        with self.assertRaises(ValueError):
            BusKernel(interframe_gap=-1.0)
        with self.assertRaises(ValueError):
            BusKernel(max_retries=-1)


if __name__ == "__main__":
    unittest.main()
