"""翻拍取证库的合成数据单元测试。

全部数据均为本地构造的整数/浮点灰阶表，不接触真实账户、设备或外部
系统，也不包含任何攻击、漏洞利用或绕过用例。
"""

import unittest

from recapture_forensics import (
    Cell,
    Device,
    DeviceOrdering,
    Explanation,
    ForensicsCase,
    Reading,
    Verdict,
    explain_pixel,
    make_identity_table,
    make_table,
    possible_origins,
    solve,
)


def build_devices():
    """构造一组可复用的合成设备。

    * ``I``：恒等映射；
    * ``H``：亮度减半（浮点表，应用时半数向上取整）；
    * ``D``：亮度压低 10 级（下界夹紧，整数表）；
    * ``L``：亮度抬升 10 级（上界夹紧，整数表）。
    """

    return [
        Device("I", make_identity_table()),
        Device("H", make_table(lambda x: x * 0.5)),
        Device("D", make_table(lambda x: x - 10)),
        Device("L", make_table(lambda x: x + 10)),
    ]


class TestReadingAndDevice(unittest.TestCase):
    def test_reading_exact_and_range(self):
        exact = Reading.exact(40)
        self.assertTrue(exact.is_exact)
        self.assertEqual(exact.as_tuple(), (40, 40))
        rng = Reading.between(38, 42)
        self.assertFalse(rng.is_exact)
        self.assertTrue(rng.contains(38))
        self.assertTrue(rng.contains(42))
        self.assertFalse(rng.contains(37))

    def test_reading_validation(self):
        with self.assertRaises(ValueError):
            Reading(200, 100)
        with self.assertRaises(ValueError):
            Reading(-1, 10)
        with self.assertRaises(ValueError):
            Reading(0, 256)
        with self.assertRaises(TypeError):
            Reading(1.0, 2)  # type: ignore[arg-type]

    def test_device_half_up_rounding_each_step(self):
        h = Device("H", make_table(lambda x: x * 0.5))
        # 半数向上：1.5 -> 2，2.5 -> 3（区别于银行家舍入）
        self.assertEqual(h.apply(3), 2)
        self.assertEqual(h.apply(5), 3)
        self.assertEqual(h.apply(255), 128)
        # 整数表取整为恒等
        d = Device("D", make_table(lambda x: x - 10))
        self.assertEqual(d.apply(100), 90)
        self.assertEqual(d.apply(5), 0)  # 夹紧

    def test_immediate_rounding_per_generation(self):
        # 逐步立即取整：5 -> 3 -> 2；
        # 若先复合再取整，5*0.25=1.25 会得到 1，二者必须区分。
        case = ForensicsCase(
            devices=[Device("H", make_table(lambda x: x * 0.5))],
            cells=[Cell(5, Reading.exact(2))],
            max_recaptures=2,
        )
        result = case.solve()
        self.assertEqual(result.feasible_generations, (2,))
        report = case.explain_pixel(Reading.exact(2), [5], result)
        self.assertEqual(
            report.explanations[0].trajectory, (5, 3, 2)
        )

    def test_device_validation_and_table_helpers(self):
        with self.assertRaises(ValueError):
            Device("bad", (0,) * 10)
        with self.assertRaises(ValueError):
            Device("bad", make_identity_table()[:-1] + (256,))
        with self.assertRaises(ValueError):
            Device("", make_identity_table())
        clamped_high = make_table(lambda x: x + 1000)
        self.assertEqual(clamped_high[0], 255.0)
        clamped_low = make_table(lambda x: x - 1000)
        self.assertEqual(clamped_low[255], 0.0)


class TestFeasibleGenerations(unittest.TestCase):
    def test_identity_all_generations_feasible(self):
        devices = build_devices()
        case = ForensicsCase(
            devices=devices[:1],
            cells=[Cell(100, Reading.exact(100))],
            max_recaptures=2,
        )
        result = case.solve()
        self.assertEqual(result.feasible_generations, (0, 1, 2))
        self.assertEqual(
            result.feasible_sequences,
            ((), ("I",), ("I", "I")),
        )
        self.assertTrue(result.consistent)
        self.assertIsNone(result.determined_generation)

    def test_deterministic_single_generation_with_shift(self):
        d = Device("D", make_table(lambda x: x - 10))
        case = ForensicsCase(
            devices=[d],
            cells=[Cell(100, Reading.exact(80))],
            max_recaptures=3,
        )
        result = case.solve()
        # 100 -> 90 -> 80，恰好两代；三代得到 70 不再吻合
        self.assertEqual(result.feasible_generations, (2,))
        self.assertEqual(result.feasible_sequences, (("D", "D"),))
        self.assertEqual(result.determined_generation, 2)

    def test_range_reading_card_cell(self):
        h = Device("H", make_table(lambda x: x * 0.5))
        case = ForensicsCase(
            devices=[h],
            cells=[Cell(200, Reading.between(48, 52))],
            max_recaptures=2,
        )
        result = case.solve()
        # 200 -> 100 -> 50，落入区间
        self.assertEqual(result.feasible_generations, (2,))
        # 区间外即不可行，不得放宽
        outside = ForensicsCase(
            devices=[h],
            cells=[Cell(200, Reading.between(51, 52))],
            max_recaptures=2,
        ).solve()
        self.assertEqual(outside.feasible_generations, ())
        self.assertFalse(outside.consistent)

    def test_multiple_cells_share_one_sequence(self):
        devices = build_devices()  # I, H, D, L
        cells = [
            Cell(200, Reading.exact(100)),
            Cell(80, Reading.exact(40)),
        ]
        case = ForensicsCase(devices=devices[:2], cells=cells, max_recaptures=2)
        result = case.solve()
        # 两格共同认可：一代 (H)；二代 (I,H) 与 (H,I)
        self.assertEqual(result.feasible_generations, (1, 2))
        self.assertEqual(
            result.feasible_sequences,
            (("H",), ("H", "I"), ("I", "H")),
        )
        self.assertEqual(
            result.sequences_by_generation[2],
            (("H", "I"), ("I", "H")),
        )
        # 第二格读数改成任何共享序列都达不到的值 -> 整体不符
        bad = ForensicsCase(
            devices=devices[:2],
            cells=[Cell(200, Reading.exact(100)), Cell(80, Reading.exact(41))],
            max_recaptures=2,
        ).solve()
        self.assertEqual(bad.feasible_sequences, ())
        self.assertFalse(bad.consistent)

    def test_all_sequences_enumerated_without_ordering(self):
        case = ForensicsCase(
            devices=build_devices()[:2],
            cells=[Cell(10, Reading.between(0, 255))],  # 任意输出都可行
            max_recaptures=3,
        )
        result = case.solve()
        self.assertEqual(result.feasible_generations, (0, 1, 2, 3))
        # 2 台设备、允许重复：1 + 2 + 4 + 8 = 15 条
        self.assertEqual(len(result.feasible_sequences), 15)


class TestDeviceOrdering(unittest.TestCase):
    def test_partial_order_restricts_sequences(self):
        a = Device("A", make_identity_table())
        b = Device("B", make_identity_table())
        cells = [Cell(10, Reading.exact(10))]
        ordered = ForensicsCase(
            devices=[a, b],
            cells=cells,
            max_recaptures=2,
            ordering=DeviceOrdering([("A", "B")]),
        ).solve()
        # B 出现前 A 必须已出现；A 可单独出现，设备可重复
        self.assertEqual(
            ordered.feasible_sequences,
            ((), ("A",), ("A", "A"), ("A", "B")),
        )
        unordered = ForensicsCase(
            devices=[a, b], cells=cells, max_recaptures=2
        ).solve()
        self.assertEqual(len(unordered.feasible_sequences), 7)

    def test_cyclic_ordering_leaves_only_empty_sequence(self):
        a = Device("A", make_identity_table())
        b = Device("B", make_identity_table())
        result = ForensicsCase(
            devices=[a, b],
            cells=[Cell(10, Reading.exact(10))],
            max_recaptures=2,
            ordering=DeviceOrdering([("A", "B"), ("B", "A")]),
        ).solve()
        self.assertEqual(result.feasible_sequences, ((),))

    def test_ordering_unknown_device_rejected(self):
        a = Device("A", make_identity_table())
        with self.assertRaises(ValueError):
            ForensicsCase(
                devices=[a],
                cells=[Cell(1, Reading.exact(1))],
                max_recaptures=1,
                ordering=DeviceOrdering([("A", "X")]),
            )
        with self.assertRaises(ValueError):
            DeviceOrdering([("A", "A")])


class TestPixelOrigins(unittest.TestCase):
    def setUp(self):
        self.devices = build_devices()[:2]  # I, H
        self.cells = [
            Cell(200, Reading.exact(100)),
            Cell(80, Reading.exact(40)),
        ]
        self.case = ForensicsCase(
            devices=self.devices, cells=self.cells, max_recaptures=2
        )
        self.result = self.case.solve()
        # 卡格认可序列：(H), (H,I), (I,H)
        self.assertEqual(
            self.result.feasible_sequences,
            (("H",), ("H", "I"), ("I", "H")),
        )

    def test_possible_origins_exact_reading(self):
        # round(x/2) == 40 的原始灰阶恰为 79、80
        self.assertEqual(
            self.case.possible_origins(Reading.exact(40), self.result),
            (79, 80),
        )

    def test_possible_origins_range_reading(self):
        # round(x/2) 落入 [39,41] 的原始灰阶为 77..82
        self.assertEqual(
            self.case.possible_origins(Reading.between(39, 41), self.result),
            tuple(range(77, 83)),
        )

    def test_possible_origins_uses_only_card_validated_sequences(self):
        # 若不经过卡格约束，单台 H 还会允许更多代数；这里结果必须只
        # 建立在三条认可序列之上，与直接传入认可序列逐一反推一致。
        origins = set()
        for seq in self.result.feasible_sequences:
            for x in range(256):
                traj = self.case._trajectory(x, seq)
                if traj[-1] == 40:
                    origins.add(x)
        self.assertEqual(
            self.case.possible_origins(40, self.result),
            tuple(sorted(origins)),
        )

    def test_module_level_possible_origins(self):
        self.assertEqual(
            possible_origins(
                self.devices, self.cells, 2, Reading.exact(40)
            ),
            (79, 80),
        )


class TestExplainPixel(unittest.TestCase):
    def setUp(self):
        self.devices = build_devices()[:2]
        self.cells = [
            Cell(200, Reading.exact(100)),
            Cell(80, Reading.exact(40)),
        ]

    def test_two_primaries_consistent_when_generation_unique(self):
        case = ForensicsCase(
            devices=self.devices, cells=self.cells, max_recaptures=1
        )
        result = case.solve()
        self.assertEqual(result.feasible_sequences, (("H",),))
        report = case.explain_pixel(Reading.exact(40), [79, 80], result)
        self.assertEqual(report.verdict, Verdict.CONSISTENT)
        self.assertTrue(report.generation_determined)
        self.assertTrue(report.sequence_determined)
        self.assertEqual(report.possible_origins, (79, 80))
        self.assertEqual(
            sorted((e.origin, e.trajectory) for e in report.explanations),
            [(79, (79, 40)), (80, (80, 40))],
        )
        self.assertTrue(
            all(isinstance(e, Explanation) for e in report.explanations)
        )

    def test_ambiguous_generation_must_not_be_flagged_as_mismatch(self):
        case = ForensicsCase(
            devices=self.devices, cells=self.cells, max_recaptures=2
        )
        result = case.solve()
        # 两个候选原色在一代、二代序列上都能解释 -> 代数无法确定，
        # 但证物本身并不矛盾，绝不能报 INCONSISTENT。
        report = case.explain_pixel(40, [79, 80], result)
        self.assertEqual(report.verdict, Verdict.GENERATION_AMBIGUOUS)
        self.assertNotEqual(report.verdict, Verdict.INCONSISTENT)
        self.assertEqual(report.feasible_generations, (1, 2))
        self.assertEqual(len(report.explanations), 6)
        for exp in report.explanations:
            self.assertEqual(len(exp.trajectory), exp.generation + 1)
            self.assertEqual(exp.trajectory[0], exp.origin)
            self.assertEqual(exp.trajectory[-1], 40)

    def test_one_primary_unexplained_does_not_force_inconsistent(self):
        case = ForensicsCase(
            devices=self.devices, cells=self.cells, max_recaptures=2
        )
        report = case.explain_pixel(40, [80, 255])
        # 255 在任何认可序列下都到不了 40；80 可以 -> 仍有解释，
        # 且跨一代/二代 => 代数不确定而非不符。
        self.assertEqual(report.possible_origins, (80,))
        self.assertEqual(report.verdict, Verdict.GENERATION_AMBIGUOUS)
        self.assertTrue(all(e.origin == 80 for e in report.explanations))

    def test_true_inconsistent_when_no_primary_explains(self):
        case = ForensicsCase(
            devices=self.devices, cells=self.cells, max_recaptures=1
        )
        report = case.explain_pixel(40, [0, 255])
        self.assertEqual(report.verdict, Verdict.INCONSISTENT)
        self.assertEqual(report.explanations, ())
        self.assertEqual(report.possible_origins, ())
        self.assertEqual(report.feasible_generations, ())

    def test_module_level_explain_and_int_reading_coercion(self):
        report = explain_pixel(
            self.devices, self.cells, 1, 40, [79, 80]
        )
        self.assertEqual(report.reading, Reading.exact(40))
        self.assertEqual(report.verdict, Verdict.CONSISTENT)


class TestEndToEndWithOrderingAndRanges(unittest.TestCase):
    def test_combined_scenario_unique_sequence_and_primaries(self):
        a = Device("A", make_table(lambda x: x - 10))
        b = Device("B", make_table(lambda x: x * 0.5))
        cells = [
            Cell(100, Reading.between(38, 42)),
            Cell(80, Reading.between(28, 32)),
        ]
        case = ForensicsCase(
            devices=[a, b],
            cells=cells,
            max_recaptures=3,
            ordering=DeviceOrdering([("A", "B")]),
        )
        result = case.solve()
        # 唯一共享序列 A,A,B：100->90->80->40；80->70->60->30
        self.assertEqual(result.feasible_generations, (3,))
        self.assertEqual(result.feasible_sequences, (("A", "A", "B"),))
        report = case.explain_pixel(30, [79, 80], result)
        self.assertEqual(report.verdict, Verdict.CONSISTENT)
        trajectories = {e.origin: e.trajectory for e in report.explanations}
        self.assertEqual(trajectories[79], (79, 69, 59, 30))
        self.assertEqual(trajectories[80], (80, 70, 60, 30))
        self.assertEqual(case.possible_origins(30, result), (79, 80))


class TestBoundariesAndValidation(unittest.TestCase):
    def test_zero_recapture_generation(self):
        case = ForensicsCase(
            devices=build_devices()[:1],
            cells=[Cell(123, Reading.exact(123))],
            max_recaptures=0,
        )
        self.assertEqual(case.solve().feasible_generations, (0,))
        mismatch = ForensicsCase(
            devices=build_devices()[:1],
            cells=[Cell(123, Reading.exact(124))],
            max_recaptures=0,
        ).solve()
        self.assertFalse(mismatch.consistent)

    def test_constructor_validation(self):
        good = [Cell(1, Reading.exact(1))]
        with self.assertRaises(ValueError):
            ForensicsCase([], good, 1)
        with self.assertRaises(ValueError):
            ForensicsCase(build_devices()[:1], [], 1)
        with self.assertRaises(ValueError):
            ForensicsCase(build_devices()[:1], good, -1)
        with self.assertRaises(TypeError):
            ForensicsCase(build_devices()[:1], good, True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            Cell(256, Reading.exact(1))
        with self.assertRaises(TypeError):
            Cell(1, (1, 2))  # type: ignore[arg-type]
        dup = [
            Device("X", make_identity_table()),
            Device("X", make_identity_table()),
        ]
        with self.assertRaises(ValueError):
            ForensicsCase(dup, good, 1)

    def test_explain_pixel_input_validation(self):
        case = ForensicsCase(
            devices=build_devices()[:1],
            cells=[Cell(1, Reading.exact(1))],
            max_recaptures=1,
        )
        with self.assertRaises(ValueError):
            case.explain_pixel(1, [10, 10])
        with self.assertRaises(ValueError):
            case.explain_pixel(1, [256])
        with self.assertRaises(TypeError):
            case.explain_pixel("1", [10])  # type: ignore[arg-type]

    def test_module_level_solve_equivalent(self):
        devices = build_devices()[:2]
        cells = [Cell(200, Reading.exact(100)), Cell(80, Reading.exact(40))]
        result = solve(devices, cells, 1)
        self.assertEqual(result.feasible_sequences, (("H",),))


if __name__ == "__main__":
    unittest.main()
