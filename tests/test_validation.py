"""输入校验：不合法的网络与申请数据应快速失败。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rwa_planner import Converter, Network, NetworkError, Request, plan


class NetworkValidationTest(unittest.TestCase):
    def test_empty_wavelength_set(self):
        with self.assertRaises(NetworkError):
            Network(())

    def test_duplicate_wavelengths(self):
        with self.assertRaises(NetworkError):
            Network((0, 0))

    def test_self_loop_link(self):
        with self.assertRaises(NetworkError):
            Network((0,)).add_link("A", "A")

    def test_existing_on_unknown_link(self):
        net = Network((0,))
        net.add_link("A", "B")
        with self.assertRaises(NetworkError):
            net.add_existing(["A", "C"], 0)

    def test_existing_with_unknown_wavelength(self):
        net = Network((0,))
        net.add_link("A", "B")
        with self.assertRaises(NetworkError):
            net.add_existing(["A", "B"], 7)

    def test_existing_double_occupation(self):
        net = Network((0,))
        net.add_link("A", "B")
        net.add_existing(["A", "B"], 0)
        with self.assertRaises(NetworkError):
            net.add_existing(["A", "B"], 0)

    def test_converter_bad_slots(self):
        with self.assertRaises(NetworkError):
            Converter(frozenset({(0, 1)}), slots=-1)
        with self.assertRaises(NetworkError):
            Converter(frozenset({(0, 1)}), slots=1, used_slots=2)

    def test_converter_identity_pair(self):
        with self.assertRaises(NetworkError):
            Converter(frozenset({(1, 1)}), slots=1)


class RequestValidationTest(unittest.TestCase):
    def setUp(self):
        self.net = Network((0, 1))
        self.net.add_link("A", "B")
        self.net.add_link("B", "C")

    def test_duplicate_rid(self):
        reqs = [
            Request("r1", "A", "B", 1, (("A", "B"),)),
            Request("r1", "A", "B", 2, (("A", "B"),)),
        ]
        with self.assertRaises(NetworkError):
            plan(self.net, reqs)

    def test_negative_priority(self):
        with self.assertRaises(NetworkError):
            plan(self.net, [Request("r1", "A", "B", -1, (("A", "B"),))])

    def test_path_endpoints_mismatch(self):
        with self.assertRaises(NetworkError):
            plan(self.net, [Request("r1", "A", "C", 1, (("A", "B"),))])

    def test_path_not_simple(self):
        with self.assertRaises(NetworkError):
            plan(
                self.net,
                [Request("r1", "A", "C", 1, (("A", "B", "A", "B", "C"),))],
            )

    def test_path_with_unknown_link(self):
        with self.assertRaises(NetworkError):
            plan(self.net, [Request("r1", "A", "C", 1, (("A", "C"),))])

    def test_empty_path(self):
        with self.assertRaises(NetworkError):
            plan(self.net, [Request("r1", "A", "C", 1, ((),))])


if __name__ == "__main__":
    unittest.main()
