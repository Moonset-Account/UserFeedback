"""正常场景与三类操作的语义测试。"""

import _bootstrap  # noqa: F401  隔离模式下的 sys.path 引导
import unittest

from history_checker import (
    Explainable,
    Message,
    Operation,
    QueueSpec,
    Recording,
    check_recording,
)

from helpers import verify_plan


class TestBasicSemantics(unittest.TestCase):
    def test_fifo_enqueue_dequeue_sequence(self):
        q = QueueSpec("Q", capacity=3)
        ops = (
            Operation("e1", "enqueue", 0, 1, True, queue="Q",
                      message=Message("m1", 10)),
            Operation("e2", "enqueue", 2, 3, True, queue="Q",
                      message=Message("m2", 20)),
            Operation("d1", "dequeue", 4, 5, 10, queue="Q"),
        )
        result = check_recording(Recording((q,), ops))
        self.assertIsInstance(result, Explainable)
        self.assertEqual(result.linearization, ("e1", "e2", "d1"))
        self.assertEqual(result.steps[0].queues_after, {"Q": (10,)})
        self.assertEqual(result.steps[1].queues_after, {"Q": (10, 20)})
        self.assertEqual(result.steps[2].queues_after, {"Q": (20,)})
        self.assertEqual(result.steps[2].result, 10)
        verify_plan((q,), ops, result.linearization, result.steps)

    def test_enqueue_full_failure_leaves_queue_unchanged(self):
        q = QueueSpec("Q", capacity=1, initial=(Message("m0", 9),))
        ops = (
            Operation("e1", "enqueue", 0, 1, "full", queue="Q",
                      message=Message("m1", 10)),
        )
        result = check_recording(Recording((q,), ops))
        self.assertIsInstance(result, Explainable)
        self.assertEqual(result.steps[0].result, "full")
        self.assertEqual(result.steps[0].queues_after, {"Q": (9,)})
        verify_plan((q,), ops, result.linearization, result.steps)

    def test_dequeue_empty_failure(self):
        q = QueueSpec("Q", capacity=2)
        ops = (
            Operation("d1", "dequeue", 0, 1, "empty", queue="Q"),
        )
        result = check_recording(Recording((q,), ops))
        self.assertIsInstance(result, Explainable)
        self.assertEqual(result.steps[0].result, "empty")
        self.assertEqual(result.steps[0].queues_after, {"Q": ()})
        verify_plan((q,), ops, result.linearization, result.steps)

    def test_transfer_success_and_two_failure_branches(self):
        q1 = QueueSpec("src", capacity=2,
                       initial=(Message("a", 1), Message("b", 2)))
        q2 = QueueSpec("dst", capacity=2, initial=(Message("c", 3),))
        ops = (
            # 成功：src 队首 1 移到 dst 队尾 => src [2], dst [3,1]（满）
            Operation("t1", "transfer", 0, 1, True,
                      source="src", destination="dst"),
            # t1 已返回后才发起；dst 满 => "full"，两边都不变
            Operation("t2", "transfer", 10, 11, "full",
                      source="src", destination="dst"),
            # 取走 dst 队首腾出空间 => dst [1]
            Operation("dd", "dequeue", 12, 13, 3, queue="dst"),
            # 再把 src 取空：2 移到 dst => src [], dst [1,2]
            Operation("t3", "transfer", 14, 15, True,
                      source="src", destination="dst"),
            # src 已空 => "empty"，两边都不变
            Operation("t4", "transfer", 16, 17, "empty",
                      source="src", destination="dst"),
        )
        result = check_recording(Recording((q1, q2), ops))
        self.assertIsInstance(result, Explainable)
        self.assertEqual(
            result.steps[0].queues_after, {"src": (2,), "dst": (3, 1)}
        )
        self.assertEqual(result.steps[1].result, "full")
        self.assertEqual(
            result.steps[1].queues_after, {"src": (2,), "dst": (3, 1)}
        )
        self.assertEqual(
            result.steps[2].queues_after, {"src": (2,), "dst": (1,)}
        )
        self.assertEqual(
            result.steps[3].queues_after, {"src": (), "dst": (1, 2)}
        )
        self.assertEqual(result.steps[4].result, "empty")
        self.assertEqual(
            result.steps[4].queues_after, {"src": (), "dst": (1, 2)}
        )
        verify_plan((q1, q2), ops, result.linearization, result.steps)

    def test_equal_values_distinct_identities_in_initial_queue(self):
        m_a = Message("id-a", 7)
        m_b = Message("id-b", 7)
        q = QueueSpec("Q", capacity=3, initial=(m_a, m_b))
        ops = (
            Operation("d1", "dequeue", 0, 1, 7, queue="Q"),
            Operation("d2", "dequeue", 2, 3, 7, queue="Q"),
        )
        result = check_recording(Recording((q,), ops))
        self.assertIsInstance(result, Explainable)
        self.assertEqual(result.steps[0].queues_after, {"Q": (7,)})
        self.assertEqual(result.steps[1].queues_after, {"Q": ()})
        verify_plan((q,), ops, result.linearization, result.steps)

    def test_dequeue_observed_value_contradicts_queue_head(self):
        q = QueueSpec("Q", capacity=2, initial=(Message("m0", 5),))
        ops = (
            Operation("d1", "dequeue", 0, 1, 6, queue="Q"),
        )
        result = check_recording(Recording((q,), ops))
        from history_checker import Unexplainable

        self.assertIsInstance(result, Unexplainable)
        self.assertEqual(result.failed_op_id, "d1")
        self.assertEqual(result.prefix_size, 1)


if __name__ == "__main__":
    unittest.main()
