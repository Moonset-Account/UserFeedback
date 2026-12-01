"""四值总线裁决测试。"""

import unittest

from bus_sim import Value, resolve, resolve_bus


class ResolveTest(unittest.TestCase):
    def test_empty_bus_is_high_impedance(self):
        self.assertIs(resolve([]), Value.Z)

    def test_high_impedance_drivers_ignored(self):
        self.assertIs(resolve([Value.Z, Value.Z]), Value.Z)

    def test_single_effective_driver(self):
        self.assertIs(resolve([Value.Z, Value.ONE, Value.Z]), Value.ONE)
        self.assertIs(resolve([Value.ZERO]), Value.ZERO)

    def test_identical_drivers_keep_value(self):
        self.assertIs(resolve([Value.ONE, Value.ONE]), Value.ONE)
        self.assertIs(resolve([Value.ZERO, Value.ZERO, Value.Z]), Value.ZERO)

    def test_zero_one_contention_is_unknown(self):
        self.assertIs(resolve([Value.ZERO, Value.ONE]), Value.X)
        self.assertIs(resolve([Value.ONE, Value.Z, Value.ZERO]), Value.X)
        self.assertIs(resolve([Value.ONE, Value.ONE, Value.ZERO]), Value.X)

    def test_unknown_driver_forces_unknown(self):
        self.assertIs(resolve([Value.ONE, Value.X]), Value.X)
        self.assertIs(resolve([Value.X, Value.Z]), Value.X)
        self.assertIs(resolve([Value.ZERO, Value.ONE, Value.X]), Value.X)

    def test_string_coercion(self):
        self.assertIs(resolve(["0", "z", "1"]), Value.X)
        self.assertIs(resolve(["z", "z"]), Value.Z)
        with self.assertRaises(ValueError):
            resolve(["Q"])

    def test_alias_equivalent(self):
        self.assertIs(resolve_bus([Value.ZERO, Value.Z]), resolve([Value.ZERO, Value.Z]))

    def test_value_properties(self):
        self.assertTrue(Value.Z.is_driven is False)
        self.assertTrue(Value.X.is_known is False)
        self.assertTrue(Value.ZERO.is_known)


if __name__ == "__main__":
    unittest.main()
