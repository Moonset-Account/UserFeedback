"""输入校验与数据模型测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from attribution.model import DeviceSpec, Mark, PageObservation, Stack  # noqa: E402


class TestModelValidation(unittest.TestCase):
    def test_mark_validation(self):
        Mark(1.0, 0.0)
        Mark(1.0, 0.5)
        with self.assertRaises(ValueError):
            Mark(1.0, -0.1)
        with self.assertRaises(ValueError):
            Mark(float("nan"), 0.0)
        with self.assertRaises(ValueError):
            Mark("x", 0.0)  # type: ignore[arg-type]

    def test_page_interval_validation(self):
        PageObservation("p1", (0.0, 10.0))
        PageObservation("p1", (5.0, 5.0))  # 退化窗口合法
        with self.assertRaises(ValueError):
            PageObservation("p1", (10.0, 0.0))
        with self.assertRaises(ValueError):
            PageObservation("", (0.0, 10.0))
        with self.assertRaises(TypeError):
            PageObservation("p1", (0.0, 10.0), marks=(object(),))  # type: ignore[arg-type]

    def test_stack_requires_pages_and_unique_ids(self):
        p = PageObservation("p1", (0.0, 10.0))
        Stack("S", (p,))
        with self.assertRaises(ValueError):
            Stack("S", ())
        with self.assertRaises(ValueError):
            Stack("S", (p, PageObservation("p1", (0.0, 10.0))))

    def test_device_validation(self):
        DeviceSpec("D", 200.0, (50.0,), (297.0,), feed_direction=1)
        DeviceSpec("D", 200.0, (0.0, 199.9), (1.0,), feed_direction=(1, -1))
        with self.assertRaises(ValueError):
            DeviceSpec("D", 0.0, (50.0,), (10.0,))
        with self.assertRaises(ValueError):
            DeviceSpec("D", 200.0, (200.0,), (10.0,))  # φ 必须 < C
        with self.assertRaises(ValueError):
            DeviceSpec("D", 200.0, (50.0,), ())  # 候选非空
        with self.assertRaises(ValueError):
            DeviceSpec("D", 200.0, (50.0,), (-1.0,))
        with self.assertRaises(ValueError):
            DeviceSpec("D", 200.0, (50.0,), (10.0,), feed_direction=0)
        with self.assertRaises(ValueError):
            DeviceSpec("D", 200.0, (), (10.0,))

    def test_device_direction_normalization(self):
        d = DeviceSpec("D", 200.0, (50.0,), (10.0,), feed_direction=(-1, -1, 1))
        self.assertEqual(d.allowed_directions, (-1, 1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
