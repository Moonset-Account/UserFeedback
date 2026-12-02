"""记录结束时尚未返回的调用：可忽略，也可能已影响已返回的观测。"""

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


class TestPendingCalls(unittest.TestCase):
    def test_pending_enqueue_can_be_ignored(self):
        # 容量 1 且初始已满；pending enqueue 被忽略，已返回的 full 成立。
        q = QueueSpec("Q", capacity=1, initial=(Message("m0", 0),))
        ops = (
            Operation("e1", "enqueue", 0, None, None, queue="Q",
                      message=Message("m1", 1)),
            Operation("e2", "enqueue", 1, 2, "full", queue="Q",
                      message=Message("m2", 2)),
        )
        result = check_recording(Recording((q,), ops))
        self.assertIsInstance(result, Explainable)
        self.assertEqual(result.ignored_pending, ("e1",))
        self.assertEqual(
            [s.op_id for s in result.steps], ["e2"]
        )
        verify_plan((q,), ops, result.linearization, result.steps,
                    result.ignored_pending)

    def test_pending_call_may_have_taken_effect(self):
        # 空队列上的 dequeue 观测到值 5：只能是 pending enqueue 已生效。
        q = QueueSpec("Q", capacity=2)
        ops = (
            Operation("e1", "enqueue", 0, None, None, queue="Q",
                      message=Message("m1", 5)),
            Operation("d1", "dequeue", 1, 2, 5, queue="Q"),
        )
        result = check_recording(Recording((q,), ops))
        self.assertIsInstance(result, Explainable)
        self.assertEqual(result.linearization, ("e1", "d1"))
        self.assertEqual(result.ignored_pending, ())
        self.assertEqual(result.steps[1].queues_after, {"Q": ()})
        verify_plan((q,), ops, result.linearization, result.steps,
                    result.ignored_pending)

    def test_pending_transfer_may_have_moved_message(self):
        qa = QueueSpec("A", capacity=2, initial=(Message("m", 9),))
        qb = QueueSpec("B", capacity=2)
        ops = (
            Operation("t1", "transfer", 0, None, None,
                      source="A", destination="B"),
            Operation("da", "dequeue", 1, 2, "empty", queue="A"),
            Operation("db", "dequeue", 3, 4, 9, queue="B"),
        )
        result = check_recording(Recording((qa, qb), ops))
        self.assertIsInstance(result, Explainable)
        self.assertEqual(result.linearization, ("t1", "da", "db"))
        verify_plan((qa, qb), ops, result.linearization, result.steps,
                    result.ignored_pending)

    def test_pending_cannot_circumvent_hard_precedence(self):
        # 容量 1 且初始已满。
        # 1) e2 已返回 "full"：它执行时队列必然满，因此此前没有出队；
        # 2) e1 在 e2 返回之后才发起，pending；
        # 3) d2 在更晚返回并观测到 e1 的值 3 —— 不可能：
        #    e1 必须排在 e2 之后，而 e2 之后队列仍满（持有的是初始消息 0），
        #    e1 入队只能失败，d2 取到的只会是 0。
        q = QueueSpec("Q", capacity=1, initial=(Message("m0", 0),))
        ops = (
            Operation("e2", "enqueue", 0, 1, "full", queue="Q",
                      message=Message("m2", 2)),
            Operation("e1", "enqueue", 2, None, None, queue="Q",
                      message=Message("m1", 3)),
            Operation("d2", "dequeue", 3, 4, 3, queue="Q"),
        )
        result = check_recording(Recording((q,), ops))
        self.assertIsInstance(result, Unexplainable)
        self.assertEqual(result.failed_op_id, "d2")
        # 截至 e2 返回的前缀本身可解释
        prefix = Recording(
            (q,),
            tuple(op for op in ops if op.call_position <= 1),
        )
        self.assertIsInstance(check_recording(prefix), Explainable)

    def test_all_pending_recording_is_trivially_explainable(self):
        q = QueueSpec("Q", capacity=1)
        ops = (
            Operation("e1", "enqueue", 0, None, None, queue="Q",
                      message=Message("m1", 1)),
            Operation("d1", "dequeue", 1, None, None, queue="Q"),
        )
        result = check_recording(Recording((q,), ops))
        self.assertIsInstance(result, Explainable)
        self.assertEqual(result.steps, ())
        self.assertEqual(set(result.ignored_pending), {"e1", "d1"})


if __name__ == "__main__":
    unittest.main()
