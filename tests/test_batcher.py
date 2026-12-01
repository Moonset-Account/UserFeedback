import unittest

from batchmerge import BatchPaddingError, Batcher, Window


def win(wid: str, slots: int = 1) -> Window:
    return Window(
        window_id=wid,
        request_id="r1",
        version_id="v1",
        index=0,
        start=0,
        end=4,
        is_boundary=False,
        prefix=(1, 2, 3, 4),
        slots=slots,
    )


class BatcherTest(unittest.TestCase):
    def test_exact_fill_seals_without_padding(self):
        batcher = Batcher(capacity=3, max_padding=1)
        sealed = []
        for wid in ("a", "b", "c"):
            out = batcher.add(win(wid))
            if out is not None:
                sealed.append(out)
        self.assertEqual(len(sealed), 1)
        self.assertEqual(sealed[0].window_ids, ["a", "b", "c"])
        self.assertEqual(sealed[0].used_slots, 3)
        self.assertEqual(sealed[0].padding_slots, 0)
        self.assertIsNone(batcher.open_batch)

    def test_tail_batch_allowed_to_pad_beyond_limit(self):
        batcher = Batcher(capacity=4, max_padding=1)
        self.assertIsNone(batcher.add(win("a")))
        self.assertIsNone(batcher.add(win("b")))
        tail = batcher.flush(is_tail=True, now=1.0)
        self.assertTrue(tail.is_tail)
        self.assertEqual(tail.padding_slots, 2)  # 超过 max_padding 但尾批允许
        self.assertEqual(tail.sealed_time, 1.0)

    def test_non_tail_flush_violating_padding_raises(self):
        batcher = Batcher(capacity=4, max_padding=1)
        batcher.add(win("a"))
        batcher.add(win("b"))
        with self.assertRaises(BatchPaddingError):
            batcher.flush(is_tail=False, now=1.0)
        # 失败的 flush 仍然完成了封口，窗口不会丢失，可由调用方按尾批处理。
        self.assertIsNone(batcher.open_batch)

    def test_non_tail_flush_within_padding_ok(self):
        batcher = Batcher(capacity=4, max_padding=2)
        batcher.add(win("a"))
        batcher.add(win("b"))
        batch = batcher.flush(is_tail=False, now=0.0)
        self.assertFalse(batch.is_tail)
        self.assertEqual(batch.padding_slots, 2)

    def test_batch_ids_increment(self):
        batcher = Batcher(capacity=2, max_padding=0)
        first = batcher.add(win("a"))
        self.assertIsNone(first)
        sealed = batcher.add(win("b"))
        self.assertEqual(sealed.batch_id, "b0")
        batcher.add(win("c"))
        sealed2 = batcher.add(win("d"))
        self.assertEqual(sealed2.batch_id, "b1")

    def test_remove_from_open_batch(self):
        batcher = Batcher(capacity=3, max_padding=1)
        batcher.add(win("a"))
        batcher.add(win("b"))
        removed = batcher.remove("a")
        self.assertEqual(removed.window_id, "a")
        self.assertEqual(batcher.open_batch.window_ids, ["b"])
        self.assertIsNone(batcher.remove("missing"))

    def test_window_larger_than_capacity_rejected(self):
        batcher = Batcher(capacity=2, max_padding=0)
        with self.assertRaises(ValueError):
            batcher.can_fit(win("big", slots=3))
        with self.assertRaises(ValueError):
            batcher.add(win("big", slots=3))

    def test_invalid_construction(self):
        with self.assertRaises(ValueError):
            Batcher(capacity=0, max_padding=0)
        with self.assertRaises(ValueError):
            Batcher(capacity=3, max_padding=3)

    def test_mixed_slot_windows(self):
        batcher = Batcher(capacity=5, max_padding=1)
        self.assertIsNone(batcher.add(win("a", slots=2)))
        self.assertIsNone(batcher.add(win("b", slots=2)))
        # 只剩 1 位，放入 2 位窗口前应判定放不下。
        self.assertFalse(batcher.can_fit(win("c", slots=2)))
        self.assertTrue(batcher.can_fit(win("c", slots=1)))


if __name__ == "__main__":
    unittest.main()
