import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dct_redactor.quant import (
    PIXEL_MAX,
    PIXEL_MIN,
    dequantize,
    quantize,
    round_half_away,
    to_pixel,
)


class TestQuant(unittest.TestCase):
    def test_half_away_positive(self):
        self.assertEqual(round_half_away(2.5), 3)
        self.assertEqual(round_half_away(3.5), 4)
        self.assertEqual(round_half_away(0.5), 1)

    def test_half_away_negative(self):
        self.assertEqual(round_half_away(-2.5), -3)
        self.assertEqual(round_half_away(-3.5), -4)
        self.assertEqual(round_half_away(-0.5), -1)

    def test_non_half_rounds_nearest(self):
        self.assertEqual(round_half_away(2.4), 2)
        self.assertEqual(round_half_away(2.6), 3)
        self.assertEqual(round_half_away(-2.4), -2)
        self.assertEqual(round_half_away(-2.6), -3)
        self.assertEqual(round_half_away(0.0), 0)

    def test_quantize_half_away(self):
        # 12 / 8 = 1.5 -> 2；-12 / 8 = -1.5 -> -2
        self.assertEqual(quantize(12.0, 8), 2)
        self.assertEqual(quantize(-12.0, 8), -2)
        # 11.9 / 8 ~ 1.4875 -> 1
        self.assertEqual(quantize(11.9, 8), 1)
        self.assertEqual(quantize(-11.9, 8), -1)

    def test_dequantize_roundtrip(self):
        self.assertEqual(dequantize(3, 8), 24.0)
        self.assertEqual(dequantize(-3, 8), -24.0)

    def test_quantize_rejects_nonpositive_step(self):
        with self.assertRaises(ValueError):
            quantize(1.0, 0)
        with self.assertRaises(ValueError):
            dequantize(1, -1)

    def test_to_pixel_clamps(self):
        self.assertEqual(to_pixel(127.5), 128)
        self.assertEqual(to_pixel(-127.5), 0)   # 取整后再限幅到 [0,255]
        self.assertEqual(to_pixel(300.0), PIXEL_MAX)
        self.assertEqual(to_pixel(-5.0), PIXEL_MIN)
        self.assertEqual(to_pixel(255.4), 255)


if __name__ == "__main__":
    unittest.main()
