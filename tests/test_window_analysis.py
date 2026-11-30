"""window_analysis 模块的单元测试。

覆盖：正常完成、跨周期末连续、睡眠/换频/静默中断、初始相位最坏值、
总漂移预算约束、超帧边界微调生效时机、会话末尾边界、一直错过轨迹的
逐帧相位见证，以及与小规模暴力枚举的交叉验证。
"""

import itertools
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from window_analysis import (
    STATUS_COMPLETED,
    STATUS_MISSED,
    LinkConfig,
    analyze_session,
    boundary_slots,
    reception_band_at,
    simulate_trajectory,
)


def brute_force_latest(cfg):
    """独立暴力枚举所有允许轨迹，返回 (是否存在一直错过轨迹, 最晚首次完成时隙)。"""
    bounds = boundary_slots(cfg)
    m = cfg.max_adjust_per_frame
    missed = False
    worst = None
    for phi0 in range(-cfg.max_initial_phase, cfg.max_initial_phase + 1):
        for adj in itertools.product(range(-m, m + 1), repeat=len(bounds)):
            if sum(abs(a) for a in adj) > cfg.drift_budget:
                continue
            r = simulate_trajectory(cfg, phi0, adj)
            if r is None:
                missed = True
            elif worst is None or r > worst:
                worst = r
    return missed, worst


def count_successes(cfg, witness):
    """沿见证轨迹统计成功接收的时隙数。"""
    bounds = set(boundary_slots(cfg))
    adj = iter(witness.adjustments)
    phase = witness.initial_phase
    hits = 0
    for t in range(cfg.session_slots):
        if t in bounds:
            phase += next(adj)
        if reception_band_at(cfg, t, phase) is not None:
            hits += 1
    return hits


def assert_witness_valid(testcase, cfg, witness):
    """校验见证满足全部轨迹约束且确实一直错过。"""
    testcase.assertLessEqual(abs(witness.initial_phase), cfg.max_initial_phase)
    testcase.assertEqual(len(witness.adjustments), len(boundary_slots(cfg)))
    num_frames = (cfg.session_slots + cfg.superframe_slots - 1) // cfg.superframe_slots
    testcase.assertEqual(len(witness.frame_phases), num_frames)
    testcase.assertEqual(witness.frame_phases[0], witness.initial_phase)
    for i in range(1, num_frames):
        testcase.assertEqual(
            witness.frame_phases[i] - witness.frame_phases[i - 1],
            witness.adjustments[i - 1],
        )
    for d in witness.adjustments:
        testcase.assertLessEqual(abs(d), cfg.max_adjust_per_frame)
    testcase.assertLessEqual(
        sum(abs(d) for d in witness.adjustments), cfg.drift_budget
    )
    # 实际按见证轨迹模拟，确认始终收不到完整前导符
    testcase.assertIsNone(
        simulate_trajectory(cfg, witness.initial_phase, witness.adjustments)
    )


class TestBasicCompletion(unittest.TestCase):
    def test_basic_completion_at_expected_slot(self):
        cfg = LinkConfig(
            tx_bands=(1, 1, 1, 1),
            rx_bands=(1, 1, 1, 1),
            preamble_slots=3,
            superframe_slots=10,
            session_slots=10,
        )
        res = analyze_session(cfg)
        self.assertEqual(res.status, STATUS_COMPLETED)
        self.assertEqual(res.latest_completion_slot, 2)
        self.assertIsNone(res.witness)

    def test_reception_spans_period_wrap(self):
        # 接收跨越发送/接收表周期末尾仍可连续累计
        cfg = LinkConfig(
            tx_bands=(1, 1),
            rx_bands=(1, 1),
            preamble_slots=3,
            superframe_slots=5,
            session_slots=5,
        )
        res = analyze_session(cfg)
        self.assertEqual(res.status, STATUS_COMPLETED)
        self.assertEqual(res.latest_completion_slot, 2)  # 时隙 2 已绕回表头

        # 两端周期不同，接收端表在时隙 3 处环绕，累计不中断
        cfg2 = LinkConfig(
            tx_bands=(1, 1),
            rx_bands=(1, 1, 1),
            preamble_slots=4,
            superframe_slots=6,
            session_slots=6,
        )
        res2 = analyze_session(cfg2)
        self.assertEqual(res2.status, STATUS_COMPLETED)
        self.assertEqual(res2.latest_completion_slot, 3)

    def test_completion_at_last_slot_and_beyond(self):
        # 前导符恰好在会话最后一个时隙收齐
        cfg = LinkConfig(
            tx_bands=(1,),
            rx_bands=(1,),
            preamble_slots=3,
            superframe_slots=3,
            session_slots=3,
        )
        res = analyze_session(cfg)
        self.assertEqual(res.status, STATUS_COMPLETED)
        self.assertEqual(res.latest_completion_slot, 2)

        # 所需时隙数超过会话长度：一直错过
        cfg2 = LinkConfig(
            tx_bands=(1,),
            rx_bands=(1,),
            preamble_slots=4,
            superframe_slots=3,
            session_slots=3,
        )
        res2 = analyze_session(cfg2)
        self.assertEqual(res2.status, STATUS_MISSED)
        assert_witness_valid(self, cfg2, res2.witness)


class TestInterruptions(unittest.TestCase):
    def test_listen_sleep_interrupts_accumulation(self):
        # 验收场景：频段常常重合一拍，但完整前导符始终收不到
        cfg = LinkConfig(
            tx_bands=(1, 1),
            rx_bands=(1, None),  # 隔一拍监听一次
            max_initial_phase=1,
            preamble_slots=2,
            superframe_slots=3,
            max_adjust_per_frame=1,
            drift_budget=2,
            session_slots=12,
        )
        res = analyze_session(cfg)
        self.assertEqual(res.status, STATUS_MISSED)
        self.assertIsNone(res.latest_completion_slot)
        assert_witness_valid(self, cfg, res.witness)
        # 见证轨迹上频段确实频繁重合一拍（约每两拍一次）
        self.assertGreaterEqual(count_successes(cfg, res.witness), 5)

    def test_band_switch_interrupts_accumulation(self):
        # 每拍都频段匹配，但每拍都在换频，累计被反复中断
        cfg = LinkConfig(
            tx_bands=(1, 2),
            rx_bands=(1, 2),
            preamble_slots=2,
            superframe_slots=6,
            session_slots=6,
        )
        res = analyze_session(cfg)
        self.assertEqual(res.status, STATUS_MISSED)
        assert_witness_valid(self, cfg, res.witness)

        # 对照：同频段停留两拍即可收齐
        cfg2 = LinkConfig(
            tx_bands=(1, 1, 2, 2),
            rx_bands=(1, 1, 2, 2),
            preamble_slots=2,
            superframe_slots=6,
            session_slots=6,
        )
        res2 = analyze_session(cfg2)
        self.assertEqual(res2.status, STATUS_COMPLETED)
        self.assertEqual(res2.latest_completion_slot, 1)

    def test_switch_silence_blocks_and_resets(self):
        # 无静默：换频后同频段停留两拍，时隙 2 收齐
        base = dict(
            tx_bands=(1, 2, 2),
            rx_bands=(1, 2, 2),
            preamble_slots=2,
            superframe_slots=8,
            session_slots=8,
        )
        res0 = analyze_session(LinkConfig(switch_silence=0, **base))
        self.assertEqual(res0.status, STATUS_COMPLETED)
        self.assertEqual(res0.latest_completion_slot, 2)

        # 静默 1 拍：换频时隙（含周期环绕点）无有效发送，
        # 成功时隙只剩 t≡2 (mod 3)，彼此孤立，永远收不到两连拍
        res1 = analyze_session(LinkConfig(switch_silence=1, **base))
        self.assertEqual(res1.status, STATUS_MISSED)
        assert_witness_valid(self, LinkConfig(switch_silence=1, **base), res1.witness)


class TestPhaseAndDrift(unittest.TestCase):
    def test_initial_phase_selects_worst(self):
        # 初始相位 φ0 ∈ {-1, 0, 1}，最坏情况 φ0=0 在时隙 1 才首次收齐
        cfg = LinkConfig(
            tx_bands=(1, 1),
            rx_bands=(None, 1),
            max_initial_phase=1,
            preamble_slots=1,
            superframe_slots=10,
            session_slots=10,
        )
        res = analyze_session(cfg)
        self.assertEqual(res.status, STATUS_COMPLETED)
        self.assertEqual(res.latest_completion_slot, 1)

    def test_drift_budget_limits_evasion(self):
        # 接收端每 4 拍只在相位对齐的一拍监听；发送端恒定同频段。
        # 每超帧（F=1）可微调 ±1，但每次躲避消耗 1 点总漂移预算。
        base = dict(
            tx_bands=(1, 1, 1, 1),
            rx_bands=(None, None, None, 1),
            preamble_slots=1,
            superframe_slots=1,
            max_adjust_per_frame=1,
            session_slots=12,
        )
        # 预算 0：无法躲避，时隙 3 收齐
        res0 = analyze_session(LinkConfig(drift_budget=0, **base))
        self.assertEqual(res0.status, STATUS_COMPLETED)
        self.assertEqual(res0.latest_completion_slot, 3)

        # 预算 2：最多躲避两次（时隙 3、6 各 +1），最晚时隙 9 收齐；
        # 若每帧都能独立取最坏偏移（无总预算约束）本会一直错过
        res2 = analyze_session(LinkConfig(drift_budget=2, **base))
        self.assertEqual(res2.status, STATUS_COMPLETED)
        self.assertEqual(res2.latest_completion_slot, 9)

        # 预算充足：存在一直错过的轨迹，给出逐帧相位见证
        cfg_big = LinkConfig(drift_budget=20, **base)
        res_big = analyze_session(cfg_big)
        self.assertEqual(res_big.status, STATUS_MISSED)
        assert_witness_valid(self, cfg_big, res_big.witness)

    def test_adjustment_only_at_superframe_boundaries(self):
        # 接收表周期 8 > F=4：相位 0 下首次监听拍为 t=5，落在边界 t=4 之后。
        # 只能在 t=4 微调一次（δ=±1 或 0），分别使监听拍移到 t=4/6 或保持 5，
        # 最晚时隙 6 收齐；若允许逐拍微调（对照上例 F=1）则可一直错过。
        cfg = LinkConfig(
            tx_bands=(1, 1, 1, 1),
            rx_bands=(None, None, None, None, None, 1, None, None),
            preamble_slots=1,
            superframe_slots=4,
            max_adjust_per_frame=1,
            drift_budget=100,
            session_slots=8,
        )
        res = analyze_session(cfg)
        self.assertEqual(res.status, STATUS_COMPLETED)
        self.assertEqual(res.latest_completion_slot, 6)


class TestWitnessStructure(unittest.TestCase):
    def test_witness_frame_phases(self):
        cfg = LinkConfig(
            tx_bands=(1, 1, 1, 1),
            rx_bands=(None, None, None, 1),
            preamble_slots=1,
            superframe_slots=1,
            max_adjust_per_frame=1,
            drift_budget=20,
            session_slots=12,
        )
        res = analyze_session(cfg)
        self.assertEqual(res.status, STATUS_MISSED)
        w = res.witness
        self.assertEqual(len(w.adjustments), 11)  # 边界 t=1..11
        self.assertEqual(len(w.frame_phases), 12)  # 12 个超帧
        assert_witness_valid(self, cfg, w)


class TestValidation(unittest.TestCase):
    def test_invalid_configs_raise(self):
        with self.assertRaises(ValueError):
            LinkConfig(tx_bands=(), rx_bands=(1,))
        with self.assertRaises(ValueError):
            LinkConfig(tx_bands=(1,), rx_bands=())
        with self.assertRaises(ValueError):
            LinkConfig(tx_bands=(1, None), rx_bands=(1,))
        with self.assertRaises(ValueError):
            LinkConfig(tx_bands=(1,), rx_bands=(1,), preamble_slots=0)
        with self.assertRaises(ValueError):
            LinkConfig(tx_bands=(1,), rx_bands=(1,), superframe_slots=0)
        with self.assertRaises(ValueError):
            LinkConfig(tx_bands=(1,), rx_bands=(1,), session_slots=0)
        with self.assertRaises(ValueError):
            LinkConfig(tx_bands=(1,), rx_bands=(1,), drift_budget=-1)
        with self.assertRaises(ValueError):
            LinkConfig(tx_bands=(1,), rx_bands=(1,), max_adjust_per_frame=-1)
        with self.assertRaises(ValueError):
            LinkConfig(tx_bands=(1,), rx_bands=(1,), max_initial_phase=-1)
        with self.assertRaises(ValueError):
            LinkConfig(tx_bands=(1,), rx_bands=(1,), switch_silence=-1)

    def test_simulate_adjustments_length_checked(self):
        cfg = LinkConfig(
            tx_bands=(1,), rx_bands=(1,), superframe_slots=2, session_slots=5
        )
        with self.assertRaises(ValueError):
            simulate_trajectory(cfg, 0, (0, 0, 0))  # 边界只有 t=2,4 两个


class TestBruteForceCrossCheck(unittest.TestCase):
    def _check(self, cfg):
        res = analyze_session(cfg)
        missed, worst = brute_force_latest(cfg)
        if missed:
            self.assertEqual(res.status, STATUS_MISSED)
            assert_witness_valid(self, cfg, res.witness)
        else:
            self.assertEqual(res.status, STATUS_COMPLETED)
            self.assertEqual(res.latest_completion_slot, worst)

    def test_handcrafted_configs(self):
        self._check(LinkConfig(
            tx_bands=(1, 1, 1, 1), rx_bands=(None, None, None, 1),
            preamble_slots=1, superframe_slots=1, max_adjust_per_frame=1,
            drift_budget=0, session_slots=12,
        ))
        self._check(LinkConfig(
            tx_bands=(1, 1, 1, 1), rx_bands=(None, None, None, 1),
            preamble_slots=1, superframe_slots=1, max_adjust_per_frame=1,
            drift_budget=2, session_slots=12,
        ))
        self._check(LinkConfig(
            tx_bands=(1, 2, 2), rx_bands=(1, 2, 2), switch_silence=1,
            preamble_slots=2, superframe_slots=8, session_slots=8,
        ))
        self._check(LinkConfig(
            tx_bands=(1, 1), rx_bands=(None, 1), max_initial_phase=1,
            preamble_slots=1, superframe_slots=10, session_slots=10,
        ))
        self._check(LinkConfig(
            tx_bands=(1, 1, 1, 1),
            rx_bands=(None, None, None, None, None, 1, None, None),
            preamble_slots=1, superframe_slots=4, max_adjust_per_frame=1,
            drift_budget=100, session_slots=8,
        ))

    def test_seeded_random_configs(self):
        rng = random.Random(20261201)
        for _ in range(40):
            p = rng.randint(1, 4)
            q = rng.randint(1, 4)
            cfg = LinkConfig(
                tx_bands=tuple(rng.randint(0, 2) for _ in range(p)),
                rx_bands=tuple(rng.choice([None, 0, 1, 2]) for _ in range(q)),
                max_initial_phase=rng.randint(0, 2),
                switch_silence=rng.randint(0, 2),
                preamble_slots=rng.randint(1, 3),
                superframe_slots=rng.randint(2, 4),
                max_adjust_per_frame=rng.randint(0, 2),
                drift_budget=rng.randint(0, 3),
                session_slots=rng.randint(1, 8),
            )
            with self.subTest(cfg=cfg):
                self._check(cfg)


if __name__ == "__main__":
    unittest.main()
