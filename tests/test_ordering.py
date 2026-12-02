"""实时先后约束、重叠调用重排、交错执行与最早不可解释前缀。"""

import _bootstrap  # noqa: F401  隔离模式下的 sys.path 引导
import unittest

from history_checker import (
    Explainable,
    Message,
    Operation,
    QueueSpec,
    Recording,
    Unexplainable,
    check_recording,
)

from helpers import verify_plan


class TestOrdering(unittest.TestCase):
    def test_overlapping_calls_may_be_reordered(self):
        # 容量 1 的空队列；两个 enqueue 调用期重叠，各观测成功。
        # 串行系统必须在两者之间插入一次 dequeue（也处于重叠期）。
        q = QueueSpec("Q", capacity=1)
        ops = (
            Operation("e1", "enqueue", 0, 5, True, queue="Q",
                      message=Message("m1", 1)),
            Operation("e2", "enqueue", 1, 4, True, queue="Q",
                      message=Message("m2", 2)),
            Operation("d1", "dequeue", 2, 3, 1, queue="Q"),
        )
        result = check_recording(Recording((q,), ops))
        self.assertIsInstance(result, Explainable)
        self.assertEqual(result.linearization, ("e1", "d1", "e2"))
        self.assertEqual(result.steps[-1].queues_after, {"Q": (2,)})
        verify_plan((q,), ops, result.linearization, result.steps)

    def test_hard_precedence_cannot_be_violated(self):
        # e1 已返回之后 e2 才发起；容量 1，e2 不可能成功。
        q = QueueSpec("Q", capacity=1)
        ops = (
            Operation("e1", "enqueue", 0, 1, True, queue="Q",
                      message=Message("m1", 1)),
            Operation("e2", "enqueue", 2, 3, True, queue="Q",
                      message=Message("m2", 2)),
        )
        result = check_recording(Recording((q,), ops))
        self.assertIsInstance(result, Unexplainable)
        self.assertEqual(result.failed_op_id, "e2")
        # 单看第一个调用的前缀是可解释的
        prefix = Recording((q,), ops[:1])
        self.assertIsInstance(check_recording(prefix), Explainable)

    def test_earliest_bad_prefix_is_reported_not_later_one(self):
        # d1 返回 'empty' 与初始非空矛盾，前缀在第一个返回事件即失败；
        # 后面再放一个本身也矛盾的调用，验证报告的是最早前缀。
        q = QueueSpec("Q", capacity=2, initial=(Message("m0", 9),))
        ops = (
            Operation("d1", "dequeue", 0, 1, "empty", queue="Q"),
            Operation("e1", "enqueue", 2, 3, "full", queue="Q",
                      message=Message("m1", 1)),  # 队列未满，同样矛盾
        )
        result = check_recording(Recording((q,), ops))
        self.assertIsInstance(result, Unexplainable)
        self.assertEqual(result.prefix_size, 1)
        self.assertEqual(result.failed_at_event_position, 1)
        self.assertEqual(result.checked_events, 1)

    def test_interleaved_two_queues_transfer_linearization(self):
        # 两个 enqueue 期重叠；只有把 x 排在 transfer 前面，
        # 随后 dst 上的 dequeue 观测 x 才成立。
        qa = QueueSpec("A", capacity=2)
        qb = QueueSpec("B", capacity=2)
        ops = (
            Operation("ex", "enqueue", 0, 7, True, queue="A",
                      message=Message("mx", "x")),
            Operation("ey", "enqueue", 1, 6, True, queue="A",
                      message=Message("my", "y")),
            Operation("t1", "transfer", 2, 5, True,
                      source="A", destination="B"),
            # t1 返回后发起，实时约束 t1 必须在前；观测值锁定移动的是 x
            Operation("db", "dequeue", 10, 11, "x", queue="B"),
        )
        result = check_recording(Recording((qa, qb), ops))
        self.assertIsInstance(result, Explainable)
        self.assertEqual(result.linearization[0], "ex")
        self.assertEqual(result.linearization[1], "t1")
        self.assertEqual(result.linearization[-1], "db")
        self.assertIn("ey", result.linearization)
        self.assertEqual(
            result.steps[1].queues_after, {"A": (), "B": ("x",)}
        )
        verify_plan((qa, qb), ops, result.linearization, result.steps)

    def test_return_before_next_call_forces_order_across_gap(self):
        q = QueueSpec("Q", capacity=2, initial=(Message("m0", 1),))
        ops = (
            Operation("d1", "dequeue", 0, 1, 1, queue="Q"),
            # 间隔后发起；d1 必须先执行，所以队列已空
            Operation("d2", "dequeue", 5, 6, "empty", queue="Q"),
        )
        result = check_recording(Recording((q,), ops))
        self.assertIsInstance(result, Explainable)
        self.assertEqual(result.linearization, ("d1", "d2"))
        verify_plan((q,), ops, result.linearization, result.steps)

    def test_prefix_grows_feasible_then_breaks(self):
        # 容量 1：e1 成功（可行）；重叠的 e2 也成功（中间无 dequeue，不可行）。
        q = QueueSpec("Q", capacity=1)
        ops = (
            Operation("e1", "enqueue", 0, 3, True, queue="Q",
                      message=Message("m1", 1)),
            Operation("e2", "enqueue", 1, 2, True, queue="Q",
                      message=Message("m2", 2)),
        )
        first = check_recording(Recording((q,), ops[:1]))
        self.assertIsInstance(first, Explainable)
        result = check_recording(Recording((q,), ops))
        self.assertIsInstance(result, Unexplainable)
        self.assertEqual(result.prefix_size, 2)


if __name__ == "__main__":
    unittest.main()
