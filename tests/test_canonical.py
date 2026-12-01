"""规范形、折叠与序列化的单元测试。"""

import json
import unittest

from causal_clock import CausalClock
from causal_clock.core import (
    _valid_event,
    _valid_identity,
    event_add_owned,
    event_max,
    identity_fork,
    identity_intersection,
    identity_union,
)


class CanonicalFormTests(unittest.TestCase):
    def test_identity_sibling_fold(self):
        # (1,1) 折叠为 1，(0,0) 折叠为 0。
        self.assertEqual(identity_fork(1), ((1, 0), (0, 1)))
        self.assertEqual(identity_union((1, 0), (0, 1)), 1)
        self.assertEqual(identity_union(0, 0), 0)
        self.assertEqual(identity_intersection((1, 0), (0, 1)), 0)
        self.assertEqual(identity_intersection(1, 1), 1)
        # 非规范输入经过逐点运算并回规范形：(1,1) 与 (1,1) 相交折叠为 1。
        self.assertEqual(identity_intersection((1, 1), (1, 1)), 1)
        # 反序列化路径也会强制折叠（见 SerializationTests）。

    def test_event_sibling_fold_on_uniform_tick(self):
        # 整块可写、事件本就是标量 5：+1 后仍是标量 6。
        self.assertEqual(event_add_owned(5, 1), 6)
        # 子树值不同则保持细分，逐子树 +1。
        self.assertEqual(event_add_owned((1, 2), 1), (2, 3))

    def test_equal_composite_siblings_must_not_fold(self):
        # 回归：两个结构相等的*复合*子树不能因为相等就折叠，否则会改变
        # 叶子覆盖。身份 ((1,0),(1,0)) 覆盖叶子 0、2，绝不能折叠成 (1,0)。
        composite = ((1, 0), (1, 0))
        self.assertEqual(identity_union(composite, 0), composite)
        # 事件树同理：((1,0),(1,0)) 表示叶子序列 [1,0,1,0]。
        ev = ((1, 0), (1, 0))
        self.assertEqual(event_max(ev, 0), ev)
        self.assertEqual(event_add_owned(ev, 0), ev)

    def test_union_of_disjoint_deep_blocks_does_not_invent_identity(self):
        # 回归：左-左块与右-左块会合，不得凭空获得中间未拥有的叶子。
        left_left = ((1, 0), 0)     # 叶子 0
        right_left = (0, (1, 0))    # 叶子 2
        merged = identity_union(left_left, right_left)
        # 两块都保留为复合结构，而不是被错误折叠成 (1,0)。
        self.assertEqual(merged, ((1, 0), (1, 0)))
        self.assertNotEqual(merged, (1, 0))

    def test_event_max_folds_equal_scalar_siblings(self):
        # 标量子树取 max 后两侧相等可折叠为标量。
        self.assertEqual(event_max((1, 1), 0), 1)
        self.assertEqual(event_max((2, 2), 2), 2)
        # 复合结构即使两侧相等也保持复合。
        self.assertEqual(event_max((1, 2), (1, 2)), (1, 2))
        self.assertEqual(event_max((1, 2), (3, 0)), (3, 2))

    def test_partial_identity_subdivides_uniform_event(self):
        # 均匀计数上对部分身份 +1，需要按需细分。
        self.assertEqual(event_add_owned(3, (1, 0)), (4, 3))
        self.assertEqual(event_add_owned(0, (0, 1)), (0, 1))
        self.assertEqual(event_add_owned(0, 0), 0)

    def test_validators_reject_bools_and_negatives(self):
        self.assertFalse(_valid_identity(True))
        self.assertFalse(_valid_identity(False))
        self.assertTrue(_valid_identity(0))
        self.assertTrue(_valid_identity(1))
        self.assertFalse(_valid_identity(2))
        self.assertFalse(_valid_event(True))
        self.assertTrue(_valid_event(0))
        self.assertFalse(_valid_event(-1))
        self.assertTrue(_valid_event((1, (0, 2))))

    def test_constructor_rejects_bad_nodes(self):
        with self.assertRaises(ValueError):
            CausalClock(identity=True)
        with self.assertRaises(ValueError):
            CausalClock(identity=2)
        with self.assertRaises(ValueError):
            CausalClock(event=-1)
        with self.assertRaises(ValueError):
            CausalClock(event=(1, -1))


class SerializationTests(unittest.TestCase):
    def test_canonical_json_stable(self):
        clock = CausalClock((1, 0), (1, (0, 2)))
        text = clock.to_json()
        # 键序固定、无空白。
        self.assertEqual(text, '{"event":[1,[0,2]],"identity":[1,0]}')
        # 同一逻辑状态的多种等价输入，序列化结果必须相同。
        again = CausalClock((1, 0), (1, (0, 2)))
        self.assertEqual(again.to_json(), text)

    def test_roundtrip_preserves_value_and_canonical_shape(self):
        clock = CausalClock(((1, 0), (0, 1)), ((3, 0), (0, 2)))
        restored = CausalClock.from_json(clock.to_json())
        self.assertEqual(restored, clock)
        self.assertEqual(restored.to_json(), clock.to_json())

    def test_from_dict_recollapses_noncanonical_input(self):
        # 输入里出现 (1,1) / (2,2) 这种可折叠结构，加载后必须回规范形。
        data = {"identity": [[1, 1], 0], "event": [2, 2]}
        clock = CausalClock.from_dict(data)
        self.assertEqual(clock.identity, (1, 0))
        self.assertEqual(clock.event, 2)
        self.assertEqual(
            clock.to_json(), '{"event":2,"identity":[1,0]}'
        )

    def test_from_dict_rejects_malformed(self):
        with self.assertRaises(ValueError):
            CausalClock.from_dict({"identity": 1})
        with self.assertRaises(ValueError):
            CausalClock.from_dict(
                {"identity": 1, "event": 0, "extra": 1}
            )
        with self.assertRaises(ValueError):
            CausalClock.from_dict({"identity": "x", "event": 0})
        with self.assertRaises(ValueError):
            CausalClock.from_dict({"identity": 1, "event": [0]})
        with self.assertRaises(ValueError):
            CausalClock.from_dict(
                {"identity": 1, "event": True}
            )

    def test_json_is_parseable_standard_json(self):
        clock = CausalClock((1, (0, 1)), (0, (1, 1)))
        parsed = json.loads(clock.to_json())
        self.assertEqual(set(parsed.keys()), {"identity", "event"})


if __name__ == "__main__":
    unittest.main()
