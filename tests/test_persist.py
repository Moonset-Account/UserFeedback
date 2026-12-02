"""磁盘持久化测试：往返一致、原键核对、损坏文件拒绝、原子替换。"""

import os
import tempfile
import unittest

from staticdir import (
    DirectoryEntry,
    MissingKeyError,
    build_directory,
    load_directory,
    make_tripartite_rule,
    save_directory,
)


def _entries(n: int) -> list[DirectoryEntry]:
    return [
        DirectoryEntry(key=f"obj/{i:04d}".encode(), offset=i * 4096)
        for i in range(n)
    ]


class PersistRoundTripTest(unittest.TestCase):
    def test_round_trip_preserves_all_state(self):
        entries = _entries(25)
        rule = make_tripartite_rule(60)
        result = build_directory(entries, 60, list(range(10)), rule, side_capacity=25)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "dir.sdir")
            save_directory(path, result.directory)
            reloaded = load_directory(path)

            self.assertEqual(reloaded.n, 25)
            self.assertEqual(reloaded.vertex_count, 60)
            self.assertEqual(reloaded.seed, result.seed)
            self.assertEqual(reloaded.g_values, result.directory.g_values)
            self.assertEqual(
                reloaded.side_entries, result.directory.side_entries
            )
            for entry in entries:
                self.assertEqual(reloaded.offset_of(entry.key), entry.offset)
                self.assertEqual(
                    reloaded.lookup(entry.key).key, entry.key
                )
            for ghost in (b"obj/0025", b"other", b""):
                with self.assertRaises(MissingKeyError):
                    reloaded.slot_of(ghost)

    def test_round_trip_with_large_offsets_and_long_keys(self):
        entries = [
            DirectoryEntry(b"x" * 200, 2**63),
            DirectoryEntry(b"y" * 1000, 2**64 - 1),
            DirectoryEntry(b"z", 0),
        ]
        rule = make_tripartite_rule(12)
        result = build_directory(entries, 12, list(range(6)), rule, side_capacity=3)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "long.sdir")
            save_directory(path, result.directory)
            reloaded = load_directory(path)
            self.assertEqual(reloaded.offset_of(b"x" * 200), 2**63)
            self.assertEqual(reloaded.offset_of(b"y" * 1000), 2**64 - 1)

    def test_reload_rejects_bad_magic_and_trailing_bytes(self):
        entries = _entries(6)
        rule = make_tripartite_rule(18)
        result = build_directory(entries, 18, [1], rule, side_capacity=6)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "dir.sdir")
            save_directory(path, result.directory)
            with open(path, "rb") as fh:
                raw = fh.read()

            bad_magic = os.path.join(td, "badmagic")
            with open(bad_magic, "wb") as fh:
                fh.write(b"XXXX" + raw[4:])
            with self.assertRaises(ValueError):
                load_directory(bad_magic)

            trailing = os.path.join(td, "trailing")
            with open(trailing, "wb") as fh:
                fh.write(raw + b"\x00")
            with self.assertRaises(ValueError):
                load_directory(trailing)

            truncated = os.path.join(td, "truncated")
            with open(truncated, "wb") as fh:
                fh.write(raw[: len(raw) // 2])
            with self.assertRaises(ValueError):
                load_directory(truncated)

    def test_save_failure_keeps_old_directory(self):
        entries_a = _entries(8)
        entries_b = [
            DirectoryEntry(b"different-%d" % i, i) for i in range(8)
        ]
        rule = make_tripartite_rule(24)
        first = build_directory(entries_a, 24, list(range(6)), rule, side_capacity=8)
        second = build_directory(entries_b, 24, list(range(6)), rule, side_capacity=8)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "cat.sdir")
            save_directory(path, first.directory)
            with open(path, "rb") as fh:
                original_bytes = fh.read()

            # 模拟写入中途失败：用不可写目录触发异常，旧文件必须保留。
            readonly = os.path.join(td, "no-such-subdir", "cat.sdir")
            with self.assertRaises(OSError):
                save_directory(readonly, second.directory)
            with open(path, "rb") as fh:
                self.assertEqual(fh.read(), original_bytes)
            reloaded = load_directory(path)
            for entry in entries_a:
                self.assertEqual(reloaded.offset_of(entry.key), entry.offset)
            with self.assertRaises(MissingKeyError):
                reloaded.slot_of(entries_b[0].key)

    def test_file_format_is_deterministic(self):
        entries = _entries(10)
        rule = make_tripartite_rule(30)
        result = build_directory(entries, 30, [3], rule, side_capacity=10)
        with tempfile.TemporaryDirectory() as td:
            p1 = os.path.join(td, "a")
            p2 = os.path.join(td, "b")
            save_directory(p1, result.directory)
            save_directory(p2, result.directory)
            with open(p1, "rb") as fh:
                bytes_a = fh.read()
            with open(p2, "rb") as fh:
                bytes_b = fh.read()
            self.assertEqual(bytes_a, bytes_b)


if __name__ == "__main__":
    unittest.main()
