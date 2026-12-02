"""输入模型的防御性校验。"""

import _bootstrap  # noqa: F401  隔离模式下的 sys.path 引导
import unittest

from history_checker import Message, Operation, QueueSpec, Recording


class TestValidation(unittest.TestCase):
    def test_capacity_must_be_positive(self):
        with self.assertRaises(ValueError):
            QueueSpec("Q", capacity=0)

    def test_initial_cannot_exceed_capacity(self):
        with self.assertRaises(ValueError):
            QueueSpec(
                "Q", capacity=1,
                initial=(Message("a", 1), Message("b", 2)),
            )

    def test_queue_names_unique(self):
        with self.assertRaises(ValueError):
            Recording(
                (QueueSpec("Q", 1), QueueSpec("Q", 1)),
                (Operation("d", "dequeue", 0, 1, "empty", queue="Q"),),
            )

    def test_unknown_queue_reference(self):
        with self.assertRaises(ValueError):
            Recording(
                (QueueSpec("Q", 1),),
                (Operation("e", "enqueue", 0, 1, True, queue="X",
                           message=Message("m", 1)),),
            )

    def test_transfer_same_source_and_destination_rejected(self):
        q = QueueSpec("Q", 1)
        with self.assertRaises(ValueError):
            Recording(
                (q,),
                (Operation("t", "transfer", 0, 1, True,
                           source="Q", destination="Q"),),
            )

    def test_return_before_call_rejected(self):
        q = QueueSpec("Q", 1)
        with self.assertRaises(ValueError):
            Recording(
                (q,),
                (Operation("d", "dequeue", 2, 1, "empty", queue="Q"),),
            )

    def test_duplicate_event_positions_rejected(self):
        q = QueueSpec("Q", 1)
        with self.assertRaises(ValueError):
            Recording(
                (q,),
                (
                    Operation("d1", "dequeue", 0, 1, "empty", queue="Q"),
                    Operation("d2", "dequeue", 1, 2, "empty", queue="Q"),
                ),
            )

    def test_pending_cannot_carry_observation(self):
        q = QueueSpec("Q", 1)
        with self.assertRaises(ValueError):
            Recording(
                (q,),
                (Operation("e", "enqueue", 0, None, True, queue="Q",
                           message=Message("m", 1)),),
            )

    def test_bad_observed_token(self):
        q = QueueSpec("Q", 1)
        with self.assertRaises(ValueError):
            Recording(
                (q,),
                (Operation("e", "enqueue", 0, 1, "full-ish",
                           queue="Q", message=Message("m", 1)),),
            )

    def test_duplicate_op_ids_rejected(self):
        q = QueueSpec("Q", 1)
        with self.assertRaises(ValueError):
            Recording(
                (q,),
                (
                    Operation("x", "dequeue", 0, 1, "empty", queue="Q"),
                    Operation("x", "dequeue", 2, 3, "empty", queue="Q"),
                ),
            )


if __name__ == "__main__":
    unittest.main()
