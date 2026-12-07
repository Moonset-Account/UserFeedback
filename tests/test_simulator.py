"""逐步空间账、边界条件、字典依赖与目录校验的测试。

所有期望值都来自题面规则的手工算术（见各注释），并由实际断言执行。
"""

from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from packing_planner.model import (  # noqa: E402
    DICT_COMPRESSED,
    ORIGINAL,
    CatalogError,
    Dictionary,
    InstanceValidationError,
    LayerCatalog,
    Machine,
    Variant,
    Instance,
)
from packing_planner.simulator import (  # noqa: E402
    FAILURE_DOWNLOAD,
    FAILURE_EXISTING,
    FAILURE_SPACE,
    simulate_machine,
)
from packing_planner.synthetic import (  # noqa: E402
    build_standard_catalog,
    scenario_interleave_ledger,
    scenario_interleave_pressure,
)


def tiny_catalog() -> LayerCatalog:
    """一个既有层 B(output=90) + 待装层 L(output=100) 的最小目录。

    L 原版输入 10；字典版输入 10、字典 D 驻留 25。
    """
    dicts = {"D": Dictionary("D", size=25)}
    variants = {
        "B": (Variant("B-orig", "B", ORIGINAL, stored=1, output=90),),
        "L": (
            Variant("L-orig", "L", ORIGINAL, stored=10, output=100),
            Variant("L-d", "L", DICT_COMPRESSED, stored=10, output=100, dictionary="D"),
        ),
    }
    return LayerCatalog(variants, dicts)


class HandComputedLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.inst = scenario_interleave_ledger()
        self.cat = self.inst.catalog
        self.machine = self.inst.machines[0]
        self.choices = {
            "L1": self.cat.get_variant("L1-dA"),
            "L2": self.cat.get_variant("L2-dB"),
            "L3": self.cat.get_variant("L3-dB"),
        }
        self.res = simulate_machine(self.machine, self.cat, self.choices)

    def test_overall_verdict_and_totals(self) -> None:
        self.assertTrue(self.res.feasible)
        self.assertTrue(self.res.space_fits)
        self.assertTrue(self.res.download_fits)
        self.assertIsNone(self.res.first_failure)
        # 输入 40+60+70=170；字典闭包 DA50+DB90=140；合计 310。
        self.assertEqual(self.res.total_download, 310)
        # 峰值序列 390 / 1000 / 1410。
        self.assertEqual([s.peak for s in self.res.steps], [390, 1000, 1410])
        self.assertEqual(self.res.max_peak, 1410)
        self.assertEqual(self.res.min_headroom, 5000 - 1410)
        self.assertEqual(self.res.used_dictionaries, frozenset({"DA", "DB"}))

    def test_step0_first_dictionary_stage(self) -> None:
        s = self.res.steps[0]
        self.assertEqual(s.layer_id, "L1")
        self.assertEqual(s.variant_id, "L1-dA")
        # peak = 持续 0 + 驻留 DA 50 + 输入 40 + 输出 300 = 390
        self.assertEqual(s.persistent_before, 0)
        self.assertEqual(s.resident_dicts, ("DA",))
        self.assertEqual(s.resident_dict_bytes, 50)
        self.assertEqual(s.peak, 390)
        self.assertTrue(s.space_fits)
        self.assertEqual(s.loaded_dicts, ("DA",))
        self.assertEqual(s.released_dicts, ())  # DA 后面第 2、3 步还要用
        # 本步下载 = 输入 40 + 新暂存字典 DA 50 = 90。
        self.assertEqual(s.download_step_bytes, 90)
        self.assertEqual(s.download_cumulative, 90)
        # 装完后输出 300 转为持续占用；DA 仍有后续用途，继续驻留。
        self.assertEqual(s.persistent_after, 300)
        self.assertEqual(s.settled_occupancy, 300 + 50)

    def test_step1_interleaved_two_dictionaries(self) -> None:
        s = self.res.steps[1]
        # L2-dB 的闭包是 {DA, DB}；DA 已驻留，本步只新加载 DB。
        self.assertEqual(s.dict_closure, ("DA", "DB"))
        self.assertEqual(s.resident_dicts, ("DA", "DB"))
        self.assertEqual(s.resident_dict_bytes, 140)
        self.assertEqual(s.loaded_dicts, ("DB",))
        self.assertEqual(s.released_dicts, ())  # 两个字典最后使用都在第 3 步
        # peak = 之前输出 300 + 字典 140 + 输入 60 + 输出 500 = 1000
        self.assertEqual(s.persistent_before, 300)
        self.assertEqual(s.peak, 1000)
        # 下载累计 90 + (输入 60 + DB 90) = 240。
        self.assertEqual(s.download_step_bytes, 150)
        self.assertEqual(s.download_cumulative, 240)
        self.assertEqual(s.persistent_after, 800)
        self.assertEqual(s.settled_occupancy, 800 + 140)

    def test_step2_last_use_release(self) -> None:
        s = self.res.steps[2]
        self.assertEqual(s.resident_dicts, ("DA", "DB"))
        self.assertEqual(s.loaded_dicts, ())
        self.assertEqual(s.released_dicts, ("DA", "DB"))
        # peak = 之前输出 800 + 字典 140 + 输入 70 + 输出 400 = 1410
        self.assertEqual(s.persistent_before, 800)
        self.assertEqual(s.peak, 1410)
        self.assertEqual(s.download_cumulative, 310)
        self.assertEqual(s.persistent_after, 1200)
        # 字典全部释放后，账面只剩三层累计输出 1200。
        self.assertEqual(s.settled_occupancy, 1200)

    def test_string_variant_ids_accepted(self) -> None:
        res2 = simulate_machine(
            self.machine,
            self.cat,
            {"L1": "L1-dA", "L2": "L2-dB", "L3": "L3-dB"},
        )
        self.assertEqual(
            [s.variant_id for s in res2.steps],
            ["L1-dA", "L2-dB", "L3-dB"],
        )
        self.assertEqual(res2.total_download, self.res.total_download)


class BoundaryTests(unittest.TestCase):
    def test_original_peak_exact_capacity_is_feasible(self) -> None:
        cat = tiny_catalog()
        # 原版峰值 = 输入 10 + 输出 100 = 110；容量恰好 110 时可行（<= 边界）。
        m_exact = Machine(id="b", order=("L",), temp_space=110, download_cap=10)
        res_exact = simulate_machine(m_exact, cat, {"L": "L-orig"})
        self.assertEqual(res_exact.steps[0].peak, 110)
        self.assertTrue(res_exact.feasible)
        self.assertIsNone(res_exact.first_failure)

    def test_one_byte_less_temp_fails_at_expansion(self) -> None:
        cat = tiny_catalog()
        m = Machine(id="b", order=("L",), temp_space=109, download_cap=10_000)
        res = simulate_machine(m, cat, {"L": "L-orig"})
        self.assertFalse(res.feasible)
        self.assertEqual(res.first_failure.code, FAILURE_SPACE)
        self.assertEqual(res.first_failure.step, 0)
        self.assertEqual(res.first_failure.excess, 1)
        self.assertEqual(res.steps[0].excess, 1)

    def test_dict_triple_peak_boundary(self) -> None:
        cat = tiny_catalog()
        choice = {"L": "L-d"}
        # peak = 输入 10 + 输出 100 + 字典 25 = 135。
        for temp, ok in ((135, True), (134, False)):
            m = Machine(id="d", order=("L",), temp_space=temp, download_cap=10_000)
            res = simulate_machine(m, cat, choice)
            self.assertEqual(res.feasible, ok, msg=f"temp={temp}")
            self.assertEqual(res.steps[0].peak, 135)
            if not ok:
                self.assertEqual(res.first_failure.code, FAILURE_SPACE)
                self.assertEqual(res.first_failure.excess, 1)

    def test_download_cap_boundary(self) -> None:
        cat = tiny_catalog()
        # 原版只下载 stored=10。
        m_ok = Machine(id="dl", order=("L",), temp_space=10_000, download_cap=10)
        res_ok = simulate_machine(m_ok, cat, {"L": "L-orig"})
        self.assertTrue(res_ok.feasible)
        m_bad = Machine(id="dl", order=("L",), temp_space=10_000, download_cap=9)
        res_bad = simulate_machine(m_bad, cat, {"L": "L-orig"})
        self.assertFalse(res_bad.feasible)
        self.assertTrue(res_bad.space_fits)
        self.assertFalse(res_bad.download_fits)
        self.assertEqual(res_bad.first_failure.code, FAILURE_DOWNLOAD)
        self.assertEqual(res_bad.first_failure.excess, 1)

    def test_existing_layers_form_baseline_and_are_undeletable(self) -> None:
        cat = tiny_catalog()  # B output=90
        # 既有 B 占 90；装 L-orig 峰值 = 90 + 10 + 100 = 200。
        m = Machine(id="e", order=("L",), existing=("B",), temp_space=200, download_cap=10_000)
        res = simulate_machine(m, cat, {"L": "L-orig"})
        self.assertTrue(res.feasible)
        self.assertEqual(res.base_existing_bytes, 90)
        self.assertEqual(res.steps[0].persistent_before, 90)
        self.assertEqual(res.steps[0].peak, 200)
        # 容量只够期初基线时直接判不可行，且没有安装步骤账本。
        m2 = Machine(id="e2", order=("L",), existing=("B",), temp_space=89, download_cap=10_000)
        res2 = simulate_machine(m2, cat, {"L": "L-orig"})
        self.assertFalse(res2.feasible)
        self.assertEqual(res2.first_failure.code, FAILURE_EXISTING)
        self.assertEqual(res2.steps, ())
        self.assertEqual(res2.first_failure.excess, 1)

    def test_download_includes_dictionary_once(self) -> None:
        cat = tiny_catalog()
        m = Machine(id="d", order=("L",), temp_space=10_000, download_cap=10_000)
        res = simulate_machine(m, cat, {"L": "L-d"})
        # 版本输入 10 + 字典 25 = 35（字典只计一次）。
        self.assertEqual(res.total_download, 35)
        self.assertEqual(res.steps[0].download_cumulative, 35)


class InterleavingPressureTests(unittest.TestCase):
    def test_double_dict_interleaving_peak(self) -> None:
        inst = scenario_interleave_pressure()
        cat = inst.catalog
        choices = {
            "la": cat.get_variant("la-CA"),
            "lb": cat.get_variant("lb-CB"),
            "lc": cat.get_variant("lc-CC"),
        }
        # 905 为第 1 步双字典交错峰值（见 synthetic 中的手工算式）。
        m_ok = Machine(id="press", order=("la", "lb", "lc"), temp_space=905, download_cap=10_000)
        res_ok = simulate_machine(m_ok, cat, choices)
        self.assertTrue(res_ok.feasible, res_ok.first_failure)
        self.assertEqual(res_ok.steps[1].peak, 905)
        self.assertEqual(res_ok.steps[1].resident_dicts, ("DA", "DB"))
        self.assertEqual(res_ok.steps[1].resident_dict_bytes, 500)
        # DA 在第 0 步后不能释放（第 2 步还要用），因此第 1 步与 DB 同时驻留。
        self.assertEqual(res_ok.steps[0].released_dicts, ())
        self.assertEqual(res_ok.steps[2].released_dicts, ("DA",))

        m_bad = Machine(id="press", order=("la", "lb", "lc"), temp_space=904, download_cap=10_000)
        res_bad = simulate_machine(m_bad, cat, choices)
        self.assertFalse(res_bad.feasible)
        self.assertEqual(res_bad.first_failure.code, FAILURE_SPACE)
        self.assertEqual(res_bad.first_failure.step, 1)
        self.assertEqual(res_bad.first_failure.excess, 1)


class DictionaryDependencyTests(unittest.TestCase):
    def test_closure_and_load_order(self) -> None:
        cat = build_standard_catalog()
        self.assertEqual(cat.dictionary_closure("DB"), frozenset({"DA", "DB"}))
        self.assertEqual(cat.closure_load_order("DB"), ("DA", "DB"))
        self.assertEqual(cat.dictionary_closure("DA"), frozenset({"DA"}))

    def test_dependency_chain_counts_in_peak_and_download(self) -> None:
        cat = build_standard_catalog()
        m = Machine(id="chain", order=("L2",), temp_space=10_000, download_cap=10_000)
        res = simulate_machine(m, cat, {"L2": "L2-dB"})
        s = res.steps[0]
        # peak = 0 + (DA50+DB90)=140 + 输入60 + 输出500 = 700。
        self.assertEqual(s.resident_dicts, ("DA", "DB"))
        self.assertEqual(s.resident_dict_bytes, 140)
        self.assertEqual(s.peak, 700)
        # 下载 = 60 + 140 = 200。
        self.assertEqual(res.total_download, 200)
        self.assertEqual(s.loaded_dicts, ("DA", "DB"))


class ValidationTests(unittest.TestCase):
    def test_cycle_rejected(self) -> None:
        dicts = {
            "D1": Dictionary("D1", 10, requires=("D2",)),
            "D2": Dictionary("D2", 10, requires=("D1",)),
        }
        with self.assertRaises(CatalogError):
            LayerCatalog({"L": (Variant("L-o", "L", ORIGINAL, 1, 10),)}, dicts)

    def test_missing_dictionary_reference_rejected(self) -> None:
        with self.assertRaises(CatalogError):
            LayerCatalog(
                {"L": (Variant("L-d", "L", DICT_COMPRESSED, 1, 10, dictionary="NOPE"),)},
                {},
            )

    def test_inconsistent_output_rejected(self) -> None:
        with self.assertRaises(CatalogError):
            LayerCatalog(
                {
                    "L": (
                        Variant("L-o", "L", ORIGINAL, 10, 100),
                        Variant("L-d", "L", DICT_COMPRESSED, 5, 120, dictionary="D"),
                    )
                },
                {"D": Dictionary("D", 5)},
            )

    def test_unknown_layer_in_machine_rejected(self) -> None:
        cat = tiny_catalog()
        m = Machine(id="m", order=("GHOST",), temp_space=10, download_cap=10)
        with self.assertRaises(InstanceValidationError):
            Instance(catalog=cat, machines=(m,))

    def test_order_existing_overlap_rejected(self) -> None:
        cat = tiny_catalog()
        with self.assertRaises(InstanceValidationError):
            Machine(id="m", order=("L",), existing=("L",), temp_space=10, download_cap=10)
        m = Machine(id="m", order=("L",), existing=("B",), temp_space=10, download_cap=10)
        Instance(catalog=cat, machines=(m,))  # 不重叠时合法


if __name__ == "__main__":
    unittest.main(verbosity=2)
