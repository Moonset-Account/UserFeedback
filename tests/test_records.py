"""记录模型与序列化测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recovery_kernel.records import (  # noqa: E402
    ABORT,
    CLR,
    COMMIT,
    UPDATE,
    make_abort,
    make_clr,
    make_commit,
    make_update,
    log_from_dicts,
    log_to_dicts,
    record_from_dict,
    record_to_dict,
)


class TestRecords(unittest.TestCase):
    def test_factory_fields_match_spec(self):
        u = make_update(
            lsn=1, txn_id="T1", prev_lsn=None,
            page_id=1, slot_id=2, before=100, after=101,
        )
        self.assertEqual(u.kind, UPDATE)
        self.assertEqual(u.lsn, 1)
        self.assertEqual((u.page_id, u.slot_id), (1, 2))
        self.assertEqual((u.before, u.after), (100, 101))
        self.assertIsNone(u.prev_lsn)

        c = make_commit(lsn=3, txn_id="T1", prev_lsn=1)
        self.assertEqual(c.kind, COMMIT)
        a = make_abort(lsn=8, txn_id="T3", prev_lsn=7)
        self.assertEqual(a.kind, ABORT)

        target = make_update(9, "T4", 10, 1, 3, 400, 404)
        clr = make_clr(lsn=11, txn_id="T4", prev_lsn=10,
                       target=target, undo_next_lsn=target.prev_lsn)
        self.assertEqual(clr.kind, CLR)
        self.assertEqual(clr.redo_value, 400)          # 自带重做值 = 前值
        self.assertEqual(clr.undo_next_lsn, 10)         # 下一条要撤销的序号
        self.assertEqual(clr.target_lsn, 9)
        self.assertEqual(clr.prev_lsn, 10)             # 事务前链接上当前链尾

    def test_records_are_immutable(self):
        u = make_update(1, "T1", None, 1, 0, 1, 2)
        with self.assertRaises(Exception):
            u.after = 99  # type: ignore[misc]

    def test_dict_round_trip_all_kinds(self):
        records = [
            make_update(1, "T1", None, 1, 0, 100, 101),
            make_update(2, "T2", 1, 1, 1, 200, 202),
            make_commit(3, "T1", 1),
            make_clr(7, "T3", 6,
                     make_update(6, "T3", None, 1, 2, 300, 303), None),
            make_abort(8, "T3", 7),
        ]
        dicts = log_to_dicts(records)
        restored = log_from_dicts(dicts)
        self.assertEqual([r.lsn for r in restored], [1, 2, 3, 7, 8])
        self.assertEqual([r.kind for r in restored],
                         [UPDATE, UPDATE, COMMIT, CLR, ABORT])
        clr = restored[3]
        self.assertEqual(clr.redo_value, 300)
        self.assertEqual(clr.target_lsn, 6)
        self.assertIsNone(clr.undo_next_lsn)
        # 单条字典入口
        again = record_from_dict(record_to_dict(records[0]))
        self.assertEqual(again, records[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
